"""Offline publisher contract tests: no credentials or network required."""
import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research-wiki-tools'))
import publish_site as p

SOURCE = 'a' * 40
FRONTEND = 'b' * 40
NEW = 'c' * 40
REQUEST = 'bdf35868-f891-4b58-859c-f5e516ff0112'


def run_record(**changes):
    value = dict(id=123, run_attempt=1, workflow_id=p.WORKFLOW_ID,
                 repository={'full_name': p.FRONTEND_REPOSITORY},
                 head_branch='main', head_sha=FRONTEND, event='workflow_dispatch',
                 status='completed', conclusion='success',
                 display_title=f'Publish {REQUEST}')
    value.update(changes)
    return value


def receipt(**changes):
    value = dict(schema_version=1, source_repository=p.SOURCE_REPOSITORY,
                 source_sha=SOURCE, frontend_repository=p.FRONTEND_REPOSITORY,
                 frontend_sha=FRONTEND, run_id='123', run_attempt='1',
                 generated_at='2026-12-09T20:00:00Z')
    value.update(changes)
    return value


class Fake:
    def __init__(self):
        self.heads = {p.SOURCE_REPOSITORY: SOURCE, p.FRONTEND_REPOSITORY: FRONTEND}
        self.public = None
        self.records = []
        self.record = run_record()
        self.workflow_state = 'active'
        self.posts = []
        self.enables = 0
        self.after_dispatch = None
        self.error = None
        self.active = []

    def head(self, repository):
        if self.error:
            raise self.error
        return self.heads[repository]

    def workflow(self):
        return {'id': p.WORKFLOW_ID, 'state': self.workflow_state}

    def enable(self):
        self.enables += 1
        self.workflow_state = 'active'

    def active_runs(self):
        return self.active

    def correlated_runs(self, created_at):
        return self.records

    def dispatch(self, body):
        self.posts.append(copy.deepcopy(body))
        if self.after_dispatch:
            self.after_dispatch(self)
        else:
            self.records = [self.record]
            self.public = receipt()

    def run(self, run_id, attempt=None):
        assert str(run_id) == '123'
        return self.record

    def receipt(self):
        return copy.deepcopy(self.public)


@pytest.fixture
def harness(tmp_path):
    fake = Fake()
    store = p.Store(tmp_path / 'publisher')
    pub = p.Publisher(fake, store, poll_interval=0, discover_timeout=0,
                      run_timeout=0, receipt_timeout=0, request_id=lambda: REQUEST)
    return fake, store, pub


def pending(store, **changes):
    value = dict(request_id=REQUEST, source_sha=SOURCE, frontend_sha=FRONTEND,
                 created_at='2026-12-09T20:00:00Z', run_id='123')
    value.update(changes)
    store.prepare()
    store.save({'schema_version': 1, 'pending': value})


def test_bootstrap_dispatch_persists_before_post_and_verifies(harness):
    fake, store, pub = harness
    def after(fake):
        saved = store.load()['pending']
        assert saved['request_id'] == REQUEST
        assert saved['source_sha'] == SOURCE
        assert saved['frontend_sha'] == FRONTEND
        fake.records = [fake.record]
        fake.public = receipt()
    fake.after_dispatch = after
    assert pub.tick() == 'published'
    assert fake.posts == [{'ref': 'main', 'inputs': {
        'source_sha': SOURCE, 'publication_request_id': REQUEST}}]
    assert store.load()['pending'] is None
    assert store.load()['published'] == receipt()
    assert (store.directory.stat().st_mode & 0o777) == 0o700
    for name in ('state.json', 'publisher.lock'):
        assert ((store.directory / name).stat().st_mode & 0o777) == 0o600


def test_unchanged_requires_successful_associated_run(harness):
    fake, store, pub = harness
    fake.public = receipt()
    assert pub.tick() == 'unchanged'
    assert fake.posts == []
    fake.record['conclusion'] = 'failure'
    with pytest.raises(p.PublishError, match='successful'):
        pub.tick()
    assert fake.posts == []


@pytest.mark.parametrize('event', ['push', 'schedule'])
def test_retained_trigger_receipt_is_unchanged_without_post(harness, event):
    fake, _, pub = harness
    fake.public = receipt()
    fake.record = run_record(event=event, display_title='Publish website')
    assert pub.tick() == 'unchanged'
    assert fake.posts == []


@pytest.mark.parametrize('event', ['push', 'schedule'])
def test_force_after_retained_trigger_receipt_dispatches(harness, event):
    fake, store, pub = harness
    fake.public = receipt()
    fake.record = run_record(event=event, display_title='Publish website')
    def after(fake):
        fake.record = run_record()
        fake.records = [fake.record]
        fake.public = receipt()
    fake.after_dispatch = after
    assert pub.tick(force=True) == 'published'
    assert len(fake.posts) == 1
    assert store.load()['published'] == receipt()


@pytest.mark.parametrize('event', ['pull_request', 'repository_dispatch', 'workflow_run'])
def test_receipt_from_unrelated_event_fails_closed(harness, event):
    fake, _, pub = harness
    fake.public = receipt()
    fake.record['event'] = event
    with pytest.raises(p.PublishError, match='unrelated workflow run'):
        pub.tick()
    assert fake.posts == []


@pytest.mark.parametrize('event', ['push', 'schedule'])
@pytest.mark.parametrize('run_id', [None, '123'], ids=['discovery', 'persisted-run'])
def test_pending_refuses_retained_trigger_even_with_matching_uuid(harness, event, run_id):
    fake, store, pub = harness
    pending(store, run_id=run_id)
    fake.record['event'] = event
    fake.records = [fake.record]
    fake.public = receipt()
    with pytest.raises(p.PublishError, match='unrelated workflow run'):
        pub.tick()
    assert fake.posts == []
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()


@pytest.mark.parametrize('repository', [p.SOURCE_REPOSITORY, p.FRONTEND_REPOSITORY])
def test_changed_head_dispatches(harness, repository):
    fake, store, pub = harness
    fake.public = receipt()
    fake.heads[repository] = NEW
    fake.record['head_sha'] = fake.heads[p.FRONTEND_REPOSITORY]
    def after(fake):
        fake.records = [fake.record]
        fake.public = receipt(source_sha=fake.heads[p.SOURCE_REPOSITORY],
                              frontend_sha=fake.heads[p.FRONTEND_REPOSITORY])
    fake.after_dispatch = after
    assert pub.tick() == 'published'
    assert len(fake.posts) == 1


@pytest.mark.parametrize('changes', [
    {'schema_version': True}, {'schema_version': '1'}, {'source_sha': 'main'},
    {'source_sha': 'A' * 40}, {'frontend_sha': 'b' * 39}, {'run_id': 123},
    {'run_attempt': '0'}, {'source_repository': 'wrong/repo'},
    {'frontend_repository': 'wrong/repo'}, {'token': 'secret'},
    {'generated_at': 'yesterday'}, {'generated_at': '2026-12-09T12:00:00-08:00'},
])
def test_strict_receipt_rejects_invalid(changes):
    with pytest.raises(p.PublishError, match='receipt'):
        p.validate_receipt(receipt(**changes))


def test_bad_receipt_does_not_bootstrap(harness):
    fake, _, pub = harness
    fake.public = {'schema_version': 1}
    with pytest.raises(p.PublishError, match='receipt'):
        pub.tick()
    assert fake.posts == []


def test_invalid_credentials_fail_without_dispatch(harness):
    fake, _, pub = harness
    fake.error = p.PublishError('GitHub authentication failed (HTTP 401)')
    with pytest.raises(p.PublishError, match='authentication'):
        pub.tick()
    assert fake.posts == []


def test_active_workflow_blocks_new_dispatch(harness):
    fake, _, pub = harness
    fake.active = [run_record(status='waiting', conclusion=None)]
    assert pub.tick() == 'busy'
    assert fake.posts == []


def test_nonblocking_lock(harness):
    fake, store, pub = harness
    with store.lock() as held:
        assert held
        assert pub.tick() == 'locked'
    assert fake.posts == []


def test_unique_correlation_not_latest(harness):
    fake, _, pub = harness
    def after(fake):
        fake.records = [run_record(id=999, display_title='some other request'), fake.record]
        fake.public = receipt()
    fake.after_dispatch = after
    assert pub.tick() == 'published'


def test_duplicate_correlation_fails_closed(harness):
    fake, store, pub = harness
    fake.after_dispatch = lambda f: setattr(f, 'records', [f.record, f.record])
    with pytest.raises(p.PublishError, match='multiple'):
        pub.tick()
    assert store.load()['pending'] is not None


def test_ambiguous_post_never_retried(harness):
    fake, store, pub = harness
    def after(fake):
        raise p.PublishError('GitHub network failure')
    fake.after_dispatch = after
    with pytest.raises(p.PublishError, match='ambiguous'):
        pub.tick()
    with pytest.raises(p.PublishError, match='discovery'):
        pub.tick()
    assert len(fake.posts) == 1
    assert store.load()['pending']['request_id'] == REQUEST
    fake.records = [fake.record]
    fake.public = receipt()
    assert pub.tick() == 'published'
    assert len(fake.posts) == 1


def test_restart_resumes_cdn_propagation(harness):
    fake, store, pub = harness
    pending(store)
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None
    fake.public = receipt()
    assert pub.tick() == 'published'
    assert fake.posts == []


def test_pending_does_not_mark_newer_heads_published(harness):
    fake, store, pub = harness
    pending(store)
    fake.heads[p.SOURCE_REPOSITORY] = NEW
    fake.public = receipt()
    assert pub.tick() == 'published'
    assert store.load()['published']['source_sha'] == SOURCE
    def after(fake):
        fake.records = [fake.record]
        fake.public = receipt(source_sha=NEW)
    fake.after_dispatch = after
    assert pub.tick() == 'published'
    assert store.load()['published']['source_sha'] == NEW


def test_failed_run_is_terminal_next_tick_retries(harness):
    fake, store, pub = harness
    pending(store)
    fake.record['conclusion'] = 'failure'
    with pytest.raises(p.PublishError, match='workflow failed'):
        pub.tick()
    assert store.load()['pending'] is None
    fake.record['conclusion'] = 'success'
    assert pub.tick() == 'published'
    assert len(fake.posts) == 1


def test_run_timeout_keeps_pending(harness):
    fake, store, pub = harness
    pending(store)
    fake.record.update(status='in_progress', conclusion=None)
    with pytest.raises(p.PublishError, match='run.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None
    assert fake.posts == []


def test_concurrent_frontend_movement_not_falsely_published(harness):
    fake, store, pub = harness
    pending(store)
    fake.record['head_sha'] = NEW
    fake.public = receipt(frontend_sha=NEW)
    with pytest.raises(p.PublishError, match='frontend.*moved'):
        pub.tick()
    assert store.load()['pending'] is None
    assert 'published' not in store.load()


@pytest.mark.parametrize('state', ['disabled_manually', 'disabled_inactivity', 'disabled_fork', 'deleted', 'unknown'])
def test_disabled_workflow_not_enabled_by_default(harness, state):
    fake, _, pub = harness
    fake.workflow_state = state
    with pytest.raises(p.PublishError, match='disabled'):
        pub.tick()
    assert fake.posts == []
    assert fake.enables == 0


def test_only_opted_in_inactivity_can_be_enabled(harness):
    fake, _, pub = harness
    fake.workflow_state = 'disabled_inactivity'
    pub.enable_inactivity = True
    assert pub.tick() == 'published'
    assert fake.enables == 1


def test_readonly_does_not_create_state_or_post(harness):
    fake, store, pub = harness
    assert pub.tick(readonly=True) == 'would-publish'
    assert not store.directory.exists()
    assert fake.posts == []
    fake.public = receipt()
    assert pub.tick(readonly=True) == 'unchanged'


def test_force_does_not_bypass_pending_or_manual_disable(harness):
    fake, store, pub = harness
    fake.public = receipt()
    assert pub.tick(force=True) == 'published'
    fake.workflow_state = 'disabled_manually'
    with pytest.raises(p.PublishError, match='disabled'):
        pub.tick(force=True)


def test_receipt_wrong_run_or_attempt_never_accepted(harness):
    fake, store, pub = harness
    pending(store)
    fake.public = receipt(run_id='999')
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    fake.public = receipt(run_attempt='2')
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None


def test_missing_receipt_field():
    value = receipt()
    del value['generated_at']
    with pytest.raises(p.PublishError):
        p.validate_receipt(value)


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, count):
        return self.body[:count]


class Opener:
    def __init__(self, body=b'{}', error=None):
        self.body, self.error = body, error
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:
            raise self.error
        return Response(self.body)


@pytest.mark.parametrize('body', [b'null', b'', b'not json', b'{"schema_version":1}',
                                   b'{"schema_version":1,"schema_version":1}'])
def test_public_http_200_malformed_never_becomes_bootstrap(body):
    client = p.GitHub('never-print-this-secret', opener=Opener(body))
    with pytest.raises(p.PublishError):
        client.receipt()


@pytest.mark.parametrize('code', [401, 403, 429, 500, 302])
def test_transport_errors_sanitized_and_no_credential_on_public_origin(code):
    import io
    import urllib.error
    secret = 'never-print-this-secret'
    error = urllib.error.HTTPError('https://evil.invalid/' + secret, code, secret, {}, io.BytesIO(secret.encode()))
    opener = Opener(error=error)
    client = p.GitHub(secret, opener=opener)
    for public in (False, True):
        with pytest.raises(p.PublishError) as raised:
            client._request('GET', '/repos/nbremner/llm-research-wiki', public=public)
        assert secret not in str(raised.value)
        assert 'evil.invalid' not in str(raised.value)
        request = opener.requests[-1]
        if public:
            assert request.get_header('Authorization') is None
            assert request.full_url.startswith(p.RECEIPT_URL + '?')
        else:
            assert request.get_header('Authorization') == f'Bearer {secret}'
            assert request.full_url.startswith(p.API + '/')


def test_only_public_404_is_bootstrap():
    import urllib.error
    error = urllib.error.HTTPError('https://example.invalid', 404, 'missing', {}, None)
    client = p.GitHub('secret', opener=Opener(error=error))
    assert client.receipt() is None
    with pytest.raises(p.PublishError, match='404'):
        client.head(p.SOURCE_REPOSITORY)


def test_transport_does_not_follow_redirects():
    handler = p.NoRedirect()
    assert handler.redirect_request(None, None, 302, '', {}, 'https://evil.invalid') is None


def test_credential_fill_environment_and_failure_sanitization(monkeypatch):
    import subprocess
    secret = 'never-print-this-secret'
    def invoke(command, **kwargs):
        assert command[-2:] == ['credential', 'fill']
        assert kwargs['env']['HOME'] == '/root'
        assert kwargs['env']['GIT_TERMINAL_PROMPT'] == '0'
        assert kwargs['input'] == 'protocol=https\nhost=github.com\n\n'
        return subprocess.CompletedProcess(command, 0, 'username=owner\npassword=' + secret + '\n', secret)
    monkeypatch.setattr(p.subprocess, 'run', invoke)
    assert p.get_token() == secret
    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired(secret, 20, stderr=secret)
    monkeypatch.setattr(p.subprocess, 'run', fail)
    with pytest.raises(p.PublishError) as raised:
        p.get_token()
    assert secret not in str(raised.value)


def test_disabled_enable_requires_readback(harness):
    fake, _, pub = harness
    fake.workflow_state = 'disabled_inactivity'
    pub.enable_inactivity = True
    fake.enable = lambda: None
    with pytest.raises(p.PublishError, match='disabled'):
        pub.tick()
    assert fake.posts == []


def test_manual_disable_not_bypassed_by_enable_flag(harness):
    fake, _, pub = harness
    fake.workflow_state = 'disabled_manually'
    pub.enable_inactivity = True
    with pytest.raises(p.PublishError, match='disabled'):
        pub.tick()
    assert fake.posts == []
    assert fake.enables == 0


def test_pending_status_does_not_change_state(harness):
    fake, store, pub = harness
    pending(store)
    before = store.path.read_bytes()
    assert pub.tick(readonly=True) == 'pending'
    assert store.path.read_bytes() == before
    assert fake.posts == []


def test_invalid_local_state_fails_closed_without_dispatch(harness):
    fake, store, pub = harness
    store.prepare()
    store.save({'schema_version': 1, 'pending': {'token': 'never-print-this-secret'}})
    with pytest.raises(p.PublishError) as raised:
        pub.tick()
    assert 'never-print-this-secret' not in str(raised.value)
    assert fake.posts == []


def test_api_run_listing_paginates_and_active_checks_all_branches(monkeypatch):
    client = p.GitHub('secret', opener=Opener())
    paths = []
    def request(method, path, *args, **kwargs):
        paths.append(path)
        from urllib.parse import urlsplit, parse_qs
        first = parse_qs(urlsplit(path).query)['page'] == ['1']
        return {'workflow_runs': [run_record()] * 100 if first else []}
    monkeypatch.setattr(client, '_request', request)
    assert len(client.active_runs()) == 100 * len(p.ACTIVE_STATUSES)
    assert len(paths) == 2 * len(p.ACTIVE_STATUSES)
    assert all('branch=' not in path for path in paths)


def test_cli_unexpected_errors_do_not_leak(monkeypatch, capsys):
    secret = 'never-print-this-secret'
    monkeypatch.setattr(p, 'get_token', lambda: (_ for _ in ()).throw(ValueError(secret)))
    assert p.main(['--status']) == 1
    assert secret not in capsys.readouterr().err


def test_polling_has_injected_clock_and_bounded_wait(harness):
    fake, store, pub = harness
    pending(store)
    fake.public = None
    clock = [0]
    pub.monotonic = lambda: clock[0]
    def sleep(seconds):
        clock[0] += seconds
    pub.sleep = sleep
    pub.poll_interval = 3
    pub.receipt_timeout = 5
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert clock[0] == 5


def test_correlation_is_exact_uuid_not_prefix(harness):
    fake, store, pub = harness
    fake.after_dispatch = lambda f: setattr(f, 'records', [run_record(display_title=REQUEST + '-extra')])
    with pytest.raises(p.PublishError, match='discovery'):
        pub.tick()
    assert store.load()['pending']['run_id'] is None


@pytest.mark.parametrize('other_request', [
    REQUEST + '.extra', REQUEST + '_extra', 'extra.' + REQUEST, 'extra_' + REQUEST,
])
@pytest.mark.parametrize('run_id', [None, '123'], ids=['discovery', 'persisted-run'])
def test_safe_identifier_neighbors_never_match_pending_request(harness, other_request, run_id):
    fake, store, pub = harness
    pending(store, run_id=run_id)
    fake.record['display_title'] = f'Publish ({other_request})'
    fake.records = [fake.record]
    fake.public = receipt()
    with pytest.raises(p.PublishError, match='discovery|correlation'):
        pub.tick()
    assert fake.posts == []
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()


@pytest.mark.parametrize('character', ['a', 'Z', '0', '-', '.', '_'])
@pytest.mark.parametrize('side', ['prefix', 'suffix'])
def test_request_match_rejects_safe_identifier_neighbors(character, side):
    title = character + REQUEST if side == 'prefix' else REQUEST + character
    assert not p.request_matches(REQUEST, f'Publish ({title})')


@pytest.mark.parametrize('title', [REQUEST, f'Publish ({REQUEST})', f'Publish {REQUEST}'])
def test_exact_request_title_matches(title):
    assert p.request_matches(REQUEST, title)


def test_duplicate_keys_rejected_even_when_schema_looks_valid():
    body = json.dumps(receipt()).replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1')
    client = p.GitHub('secret', opener=Opener(body.encode()))
    with pytest.raises(p.PublishError):
        client.receipt()


def test_pending_resume_requires_exact_request_title(harness):
    fake, store, pub = harness
    pending(store)
    fake.record['display_title'] = REQUEST + '-unrelated'
    fake.public = receipt()
    with pytest.raises(p.PublishError, match='correlation'):
        pub.tick()
    assert store.load()['pending'] is not None


def test_dangling_state_symlink_fails_closed(harness):
    fake, store, pub = harness
    store.prepare()
    store.path.symlink_to(store.directory / 'absent-state')
    with pytest.raises(p.PublishError, match='state'):
        pub.tick()
    assert fake.posts == []


@pytest.fixture
def supersession(harness):
    fake, store, pub = harness
    fake.record.update(run_started_at='2026-12-09T20:00:00Z', updated_at='2026-12-09T20:02:00Z')
    later = run_record(id=124, event='push', head_sha=NEW, display_title='Publish website',
                       run_started_at='2026-12-09T20:03:00Z', updated_at='2026-12-09T20:05:00Z')
    records = {'123': fake.record, '124': later}
    calls = []
    def lookup(run_id, attempt=None):
        calls.append((str(run_id), attempt))
        return records[str(run_id)]
    fake.run = lookup
    fake.heads[p.FRONTEND_REPOSITORY] = NEW
    fake.public = receipt(run_id='124', frontend_sha=NEW, generated_at='2026-12-09T20:04:00Z')
    return fake, store, pub, later, records, calls


@pytest.mark.parametrize('event', ['push', 'schedule', 'workflow_dispatch'])
def test_later_current_deployment_supersedes_success_before_its_receipt_is_observed(supersession, event):
    fake, store, pub, later, _, calls = supersession
    later['event'] = event
    fake.heads[p.FRONTEND_REPOSITORY] = FRONTEND
    def after(fake):
        fake.records = [fake.record]
        fake.heads[p.FRONTEND_REPOSITORY] = NEW
        # The competing receipt is already visible; the pending receipt never is.
    fake.after_dispatch = after
    expected = fake.receipt()
    assert pub.tick() == 'superseded'
    assert store.load()['pending'] is None
    assert store.load()['published'] == expected
    assert store.load()['published']['run_id'] == '124'
    assert ('124', '1') in calls  # Verify the receipt's specific attempt.
    assert len(fake.posts) == 1


def test_restart_recovers_successful_but_superseded_pending(supersession):
    fake, store, pub, _, _, _ = supersession
    pending(store)
    expected = fake.public
    fake.public = None
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    fake.public = expected
    restarted = p.Publisher(fake, p.Store(store.directory), poll_interval=0,
                            discover_timeout=0, run_timeout=0, receipt_timeout=0)
    assert restarted.tick() == 'superseded'
    assert store.load()['pending'] is None
    assert store.load()['published'] == expected
    assert fake.posts == []


def test_source_change_after_supersession_publishes_on_next_tick(supersession):
    fake, store, pub, _, records, _ = supersession
    pending(store)
    assert pub.tick() == 'superseded'
    assert store.load()['published']['source_sha'] == SOURCE
    fake.heads[p.SOURCE_REPOSITORY] = NEW
    next_request = '04da7f0b-c275-4087-ab61-43afc4efae52'
    pub.request_id = lambda: next_request
    next_run = run_record(id=125, head_sha=NEW, display_title=f'Publish {next_request}')
    records['125'] = next_run
    def after(fake):
        fake.records = [next_run]
        fake.public = receipt(run_id='125', source_sha=NEW, frontend_sha=NEW)
    fake.after_dispatch = after
    assert pub.tick() == 'published'
    assert store.load()['published'] == fake.public
    assert store.load()['pending'] is None
    assert len(fake.posts) == 1
    assert fake.posts[0]['inputs']['source_sha'] == NEW


@pytest.mark.parametrize('changes', [
    {'token': 'secret'}, {'source_repository': 'wrong/repo'},
    {'frontend_repository': 'wrong/repo'}, {'frontend_sha': FRONTEND}, {'run_attempt': '2'},
])
def test_supersession_rejects_malformed_or_mismatched_receipt(supersession, changes):
    fake, store, pub, _, _, _ = supersession
    pending(store)
    fake.public.update(changes)
    with pytest.raises(p.PublishError):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()
    assert fake.posts == []


@pytest.mark.parametrize('changes', [
    {'conclusion': 'failure'}, {'status': 'in_progress', 'conclusion': None},
    {'event': 'pull_request'}, {'workflow_id': 99}, {'repository': {'full_name': 'wrong/repo'}},
    {'head_branch': 'other'}, {'head_sha': FRONTEND}, {'id': 999}, {'run_attempt': 2},
])
def test_supersession_requires_matching_successful_supported_specific_run(supersession, changes):
    fake, store, pub, later, _, _ = supersession
    pending(store)
    later.update(changes)
    with pytest.raises(p.PublishError):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()
    assert fake.posts == []


@pytest.mark.parametrize('repository', [p.SOURCE_REPOSITORY, p.FRONTEND_REPOSITORY])
def test_supersession_requires_both_current_remote_heads(supersession, repository):
    fake, store, pub, _, _, _ = supersession
    pending(store)
    fake.heads[repository] = 'd' * 40
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()


@pytest.mark.parametrize('changes', [
    {'run_started_at': '2026-12-09T20:01:00Z'},
    {'run_started_at': '2026-12-09T20:02:00Z'},
    {'run_started_at': None}, {'updated_at': 'not a timestamp'},
    {'updated_at': '2026-12-09T20:03:30Z'},
])
def test_supersession_requires_trustworthy_nonoverlapping_run_ordering(supersession, changes):
    fake, store, pub, later, _, _ = supersession
    pending(store)
    later.update(changes)
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()


def test_supersession_requires_pending_completion_timestamp(supersession):
    fake, store, pub, _, _, _ = supersession
    pending(store)
    fake.record.pop('updated_at')
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()


@pytest.mark.parametrize('problem', ['unknown', 'running', 'wrong-uuid'])
def test_competing_receipt_never_clears_unproven_pending_intent(supersession, problem):
    fake, store, pub, _, _, _ = supersession
    pending(store, run_id=None if problem == 'unknown' else '123')
    if problem == 'running':
        fake.record.update(status='in_progress', conclusion=None)
    elif problem == 'wrong-uuid':
        fake.record['display_title'] = 'Publish unrelated request'
    with pytest.raises(p.PublishError):
        pub.tick()
    assert store.load()['pending'] is not None
    assert 'published' not in store.load()
    assert fake.posts == []


@pytest.mark.parametrize('forged_new_generation_time', [False, True])
def test_old_matching_receipt_never_satisfies_force(supersession, forged_new_generation_time):
    fake, store, pub, _, records, _ = supersession
    fake.heads[p.FRONTEND_REPOSITORY] = FRONTEND
    old = run_record(id=122, event='push', display_title='Previous deployment',
                     run_started_at='2026-12-09T19:58:00Z', updated_at='2026-12-09T19:59:00Z')
    records['122'] = old
    fake.public = receipt(run_id='122', generated_at='2026-12-09T19:58:30Z')
    def after(fake):
        fake.records = [fake.record]
        if forged_new_generation_time:
            fake.public['generated_at'] = '2026-12-09T20:04:00Z'
    fake.after_dispatch = after
    with pytest.raises(p.PublishError, match='receipt.*timeout'):
        pub.tick(force=True)
    assert store.load()['pending']['run_id'] == '123'
    assert 'published' not in store.load()
    assert len(fake.posts) == 1


def test_unit_templates_have_bounded_isolated_deterministic_contract():
    directory = ROOT / 'config/systemd'
    service = (directory / 'research-wiki-publish.service').read_text()
    timer = (directory / 'research-wiki-publish.timer').read_text()
    failure = (directory / 'research-wiki-publish-fail.service').read_text()
    for text in ['OnFailure=research-wiki-publish-fail.service', 'Type=oneshot',
                 'HOME=/root', 'GIT_TERMINAL_PROMPT=0', 'StateDirectoryMode=0700',
                 'UMask=0077', 'TimeoutStartSec=30min', 'ProtectSystem=strict',
                 '/root/research-wiki-tools/publish_site.py']:
        assert text in service
    assert 'OnCalendar=hourly' in timer
    assert 'Persistent=true' in timer
    assert 'RandomizedDelaySec=5min' in timer
    assert '/usr/local/bin/hermes send --to discord:#logs' in failure
    assert 'gateway' not in service + timer + failure
