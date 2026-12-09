#!/usr/bin/env python3
"""Deterministic server-driven Pages publisher. See docs/website-publishing.md.

The public receipt is the publication truth; local state only remembers an
in-flight dispatch. A persisted intent is NEVER blindly POSTed a second time.
Only the GitHub and public Pages origins below are contacted, without redirects.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SOURCE_REPOSITORY = 'nbremner/llm-research-wiki'
FRONTEND_REPOSITORY = 'nbremner/ai-workforce-transformation-wiki'
WORKFLOW_ID = 322702497
API = 'https://api.github.com'
RECEIPT_URL = 'https://nbremner.github.io/ai-workforce-transformation-wiki/publication.json'
STATE_DIRECTORY = Path('/var/lib/research-wiki-publisher')
ABSENT = object()
ACTIVE_STATUSES = ('queued', 'in_progress', 'waiting', 'requested', 'pending')
SHA = re.compile(r'[0-9a-f]{40}\Z')
NUMBER = re.compile(r'[1-9][0-9]*\Z')
UTC_TIMESTAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)\Z')
RECEIPT_FIELDS = {'schema_version', 'source_repository', 'source_sha',
                  'frontend_repository', 'frontend_sha', 'run_id', 'run_attempt', 'generated_at'}


class PublishError(Exception):
    """Only locally authored, credential-free diagnostics may cross this boundary."""


def valid_sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def valid_number(value):
    return isinstance(value, str) and NUMBER.fullmatch(value) is not None


def request_matches(request_id, title):
    return isinstance(title, str) and re.search(
        r'(?<![0-9A-Za-z._-])' + re.escape(request_id) + r'(?![0-9A-Za-z._-])', title) is not None


def unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def valid_timestamp(value):
    try:
        return (isinstance(value, str) and UTC_TIMESTAMP.fullmatch(value) is not None
                and dt.datetime.fromisoformat(value.replace('Z', '+00:00')).utcoffset() == dt.timedelta(0))
    except ValueError:
        return False


def validate_receipt(value):
    if (not isinstance(value, dict) or set(value) != RECEIPT_FIELDS
            or type(value.get('schema_version')) is not int or value['schema_version'] != 1
            or value.get('source_repository') != SOURCE_REPOSITORY
            or value.get('frontend_repository') != FRONTEND_REPOSITORY
            or not valid_sha(value.get('source_sha')) or not valid_sha(value.get('frontend_sha'))
            or not valid_number(value.get('run_id')) or not valid_number(value.get('run_attempt'))
            or not valid_timestamp(value.get('generated_at'))):
        raise PublishError('invalid public receipt schema')
    return value


def validate_run(value, *, allowed_events=('workflow_dispatch',)):
    if (not isinstance(value, dict) or type(value.get('id')) is not int or value['id'] < 1
            or type(value.get('run_attempt')) is not int or value['run_attempt'] < 1
            or value.get('workflow_id') != WORKFLOW_ID
            or not isinstance(value.get('repository'), dict)
            or value['repository'].get('full_name') != FRONTEND_REPOSITORY
            or value.get('head_branch') != 'main' or not valid_sha(value.get('head_sha'))
            or value.get('event') not in allowed_events
            or value.get('status') not in (*ACTIVE_STATUSES, 'completed')
            or not isinstance(value.get('display_title'), str)):
        raise PublishError('invalid or unrelated workflow run')
    return value


def associated_run(client, public):
    # Receipts also cover retained frontend triggers; pending dispatch checks stay strict.
    run = validate_run(client.run(public['run_id'], public['run_attempt']),
                       allowed_events=('push', 'schedule', 'workflow_dispatch'))
    if (str(run['id']) != public['run_id'] or str(run['run_attempt']) != public['run_attempt']
            or run['head_sha'] != public['frontend_sha']
            or run['status'] != 'completed' or run.get('conclusion') != 'success'):
        raise PublishError('receipt has no matching successful associated workflow run')
    return run


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_token():
    env = dict(os.environ, HOME='/root', GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never')
    try:
        result = subprocess.run(['git', '-c', 'credential.interactive=false', 'credential', 'fill'],
                                input='protocol=https\nhost=github.com\n\n',
                                text=True, capture_output=True, timeout=20, env=env, check=False)
    except (OSError, subprocess.SubprocessError):
        raise PublishError('GitHub credential lookup failed') from None
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            if line.startswith('password=') and line[9:].strip():
                return line[9:].strip()
    raise PublishError('GitHub credential unavailable; check root git credential helper')


class GitHub:
    """Fixed-origin HTTP transport; injectable opener permits fully offline tests."""
    def __init__(self, token, opener=None):
        self._token = token
        self._opener = opener or urllib.request.build_opener(NoRedirect())

    def _request(self, method, path=None, body=None, *, public=False):
        if public:
            url = RECEIPT_URL + '?publisher_check=' + str(time.time_ns())
            headers = {'Accept': 'application/json', 'Cache-Control': 'no-cache'}
        else:
            # Internal API paths only; never accept an upstream URL or follow Link headers.
            if not isinstance(path, str) or not path.startswith('/repos/') or '://' in path:
                raise PublishError('invalid internal API path')
            url = API + path
            headers = {'Authorization': f'Bearer {self._token}',
                       'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
        headers.update({'User-Agent': 'research-wiki-publisher', 'Content-Type': 'application/json'})
        data = None if body is None else json.dumps(body).encode('utf-8')
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=30) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise PublishError('upstream response exceeds size limit')
        except urllib.error.HTTPError as error:
            if public and error.code == 404:
                return ABSENT
            # Never read/format upstream bodies, reason strings, URLs, or exceptions.
            code = error.code if type(error.code) is int else 0
            where = 'public receipt' if public else 'GitHub'
            kind = 'authentication/authorization failed' if code in (401, 403) else 'request failed'
            raise PublishError(f'{where} {kind} (HTTP {code})') from None
        except (OSError, urllib.error.URLError, TimeoutError):
            raise PublishError('public receipt network failure' if public else 'GitHub network failure') from None
        if not raw:
            if method in ('POST', 'PUT'):
                return None
            raise PublishError('empty upstream JSON response')
        try:
            return json.loads(raw, object_pairs_hook=unique_json_object)
        except (ValueError, UnicodeError):
            raise PublishError('invalid public receipt JSON' if public else 'invalid GitHub JSON') from None

    def head(self, repository):
        if repository not in (SOURCE_REPOSITORY, FRONTEND_REPOSITORY):
            raise PublishError('invalid repository')
        result = self._request('GET', f'/repos/{repository}/git/ref/heads/main')
        value = (result.get('object') or {}).get('sha') if isinstance(result, dict) else None
        if not valid_sha(value):
            raise PublishError('invalid remote main SHA')
        return value

    def workflow(self):
        return self._request('GET', f'/repos/{FRONTEND_REPOSITORY}/actions/workflows/{WORKFLOW_ID}')

    def enable(self):
        self._request('PUT', f'/repos/{FRONTEND_REPOSITORY}/actions/workflows/{WORKFLOW_ID}/enable')

    def _runs(self, query):
        output = []
        for page in range(1, 11):
            path = (f'/repos/{FRONTEND_REPOSITORY}/actions/workflows/{WORKFLOW_ID}/runs?'
                    + urllib.parse.urlencode(dict(query, per_page=100, page=page)))
            value = self._request('GET', path)
            batch = value.get('workflow_runs') if isinstance(value, dict) else None
            if not isinstance(batch, list):
                raise PublishError('invalid workflow run listing')
            output.extend(batch)
            if len(batch) < 100:
                return output
        raise PublishError('workflow run listing exceeds safety bound')

    def active_runs(self):
        output = []
        for status in ACTIVE_STATUSES:
            output.extend(self._runs({'status': status}))
        return output

    def correlated_runs(self, created_at):
        # One minute overlap tolerates second rounding / minor host clock skew.
        since = dt.datetime.fromisoformat(created_at.replace('Z', '+00:00')) - dt.timedelta(minutes=1)
        return self._runs({'event': 'workflow_dispatch', 'branch': 'main',
                           'created': '>=' + since.isoformat().replace('+00:00', 'Z')})

    def dispatch(self, body):
        self._request('POST', f'/repos/{FRONTEND_REPOSITORY}/actions/workflows/{WORKFLOW_ID}/dispatches', body)

    def run(self, run_id, attempt=None):
        if not valid_number(str(run_id)) or (attempt is not None and not valid_number(str(attempt))):
            raise PublishError('invalid run identifier')
        path = f'/repos/{FRONTEND_REPOSITORY}/actions/runs/{run_id}'
        if attempt is not None:
            path += f'/attempts/{attempt}'
        return self._request('GET', path)

    def receipt(self):
        result = self._request('GET', public=True)
        return None if result is ABSENT else validate_receipt(result)


class Store:
    def __init__(self, directory=STATE_DIRECTORY):
        self.directory = Path(directory)
        self.path = self.directory / 'state.json'

    def prepare(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or not self.directory.is_dir():
            raise PublishError('unsafe publisher state directory')
        os.chmod(self.directory, 0o700)

    def load(self):
        if self.path.is_symlink():
            raise PublishError('unsafe publisher state symlink; attended recovery required')
        if not self.path.exists():
            return {'schema_version': 1, 'pending': None}
        try:
            state = json.loads(self.path.read_text(), object_pairs_hook=unique_json_object)
            if (not isinstance(state, dict) or type(state.get('schema_version')) is not int
                    or state['schema_version'] != 1):
                raise ValueError()
            pending = state.get('pending')
            if pending is not None:
                if (not isinstance(pending, dict) or set(pending) != {
                        'request_id', 'source_sha', 'frontend_sha', 'created_at', 'run_id'}
                        or str(uuid.UUID(pending['request_id'])) != pending['request_id']
                        or not valid_sha(pending['source_sha']) or not valid_sha(pending['frontend_sha'])
                        or not valid_timestamp(pending['created_at'])
                        or (pending['run_id'] is not None and not valid_number(pending['run_id']))):
                    raise ValueError()
            if 'published' in state:
                validate_receipt(state['published'])
            return state
        except (OSError, ValueError, KeyError, TypeError, AttributeError, PublishError):
            raise PublishError('invalid or unreadable publisher state; attended recovery required') from None

    def save(self, state):
        # Same-directory temporary + replace + fsync makes intent durable before POST.
        fd, name = tempfile.mkstemp(prefix='.state-', dir=self.directory)
        try:
            with os.fdopen(fd, 'w') as output:
                os.fchmod(output.fileno(), 0o600)
                json.dump(state, output, sort_keys=True)
                output.write('\n')
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.path)
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    @contextmanager
    def lock(self):
        self.prepare()
        fd = os.open(self.directory / 'publisher.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            yield True
        finally:
            os.close(fd)


class Publisher:
    def __init__(self, client, store, *, poll_interval=10, discover_timeout=120,
                 run_timeout=900, receipt_timeout=300, enable_inactivity=False,
                 request_id=lambda: str(uuid.uuid4()), monotonic=time.monotonic, sleep=time.sleep):
        self.client, self.store = client, store
        self.poll_interval = poll_interval
        self.discover_timeout, self.run_timeout, self.receipt_timeout = discover_timeout, run_timeout, receipt_timeout
        self.enable_inactivity = enable_inactivity
        self.request_id, self.monotonic, self.sleep = request_id, monotonic, sleep

    def _poll(self, check, timeout, message):
        deadline = self.monotonic() + timeout
        while True:
            result = check()
            if result is not None:
                return result
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise PublishError(message)
            self.sleep(min(self.poll_interval, remaining))

    def _workflow(self, allow_enable=False):
        workflow = self.client.workflow()
        if not isinstance(workflow, dict) or workflow.get('id') != WORKFLOW_ID:
            raise PublishError('invalid workflow identity')
        if workflow.get('state') == 'disabled_inactivity' and allow_enable and self.enable_inactivity:
            self.client.enable()
            workflow = self.client.workflow()  # Required read-back before dispatch.
            if not isinstance(workflow, dict) or workflow.get('id') != WORKFLOW_ID:
                raise PublishError('invalid workflow identity after enable')
        if workflow.get('state') != 'active':
            raise PublishError('workflow is disabled; owner action required')

    def tick(self, *, readonly=False, force=False):
        if readonly:
            return self._tick(readonly=True, force=force)
        with self.store.lock() as held:
            if not held:
                return 'locked'
            return self._tick(readonly=False, force=force)

    def _tick(self, *, readonly, force):
        state = self.store.load()
        # Pending work always wins over newly observed heads and --force.
        if state.get('pending'):
            if readonly:
                return 'pending'  # No polling or mutation in status/dry-run.
            return self._resume(state)
        source = self.client.head(SOURCE_REPOSITORY)
        frontend = self.client.head(FRONTEND_REPOSITORY)
        if not valid_sha(source) or not valid_sha(frontend):
            raise PublishError('invalid remote main SHA')
        public = self.client.receipt()
        if public is not None:
            validate_receipt(public)
            if public['source_sha'] == source and public['frontend_sha'] == frontend:
                associated_run(self.client, public)
                if not force:
                    return 'unchanged'
        self._workflow(allow_enable=not readonly)
        if self.client.active_runs():
            return 'busy'
        if readonly:
            return 'would-publish'
        request = self.request_id()
        if not isinstance(request, str) or str(uuid.UUID(request)) != request:
            raise PublishError('invalid publication request identifier')
        state['pending'] = {'request_id': request, 'source_sha': source, 'frontend_sha': frontend,
                            'created_at': dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
                            'run_id': None}
        self.store.save(state)
        try:
            self.client.dispatch({'ref': 'main', 'inputs': {
                'source_sha': source, 'publication_request_id': request}})
        except PublishError:
            # Even 4xx may be a proxy response: preserve intent, never resubmit it.
            raise PublishError('dispatch outcome ambiguous; saved request requires discovery, never blind retry') from None
        return self._resume(state)

    def _terminal(self, state, message):
        state['pending'] = None
        # Store only a locally generated fixed diagnostic, never upstream values.
        state['last_failure'] = message
        self.store.save(state)
        raise PublishError(message)

    def _supersedes(self, public, completed):
        # Called only after the exact UUID-correlated pending run succeeded.
        # A newer-looking receipt or larger run ID alone proves no ordering.
        if public['run_id'] == str(completed['id']) or not valid_timestamp(completed.get('updated_at')):
            return False
        replacement = associated_run(self.client, public)
        timestamps = (completed['updated_at'], replacement.get('run_started_at'),
                      public['generated_at'], replacement.get('updated_at'))
        if not all(valid_timestamp(value) for value in timestamps):
            return False
        finished, started, generated, ended = (
            dt.datetime.fromisoformat(value.replace('Z', '+00:00')) for value in timestamps)
        # Require nonoverlapping API run times and generation within the verified
        # replacement attempt. This cannot mistake a pre-force receipt for new work.
        if not finished < started <= generated <= ended:
            return False
        source = self.client.head(SOURCE_REPOSITORY)
        frontend = self.client.head(FRONTEND_REPOSITORY)
        return public['source_sha'] == source and public['frontend_sha'] == frontend

    def _resume(self, state):
        pending = state['pending']
        if pending['run_id'] is None:
            def discover():
                runs = self.client.correlated_runs(pending['created_at'])
                matches = [r for r in runs if isinstance(r, dict)
                           and request_matches(pending['request_id'], r.get('display_title'))]
                if len(matches) > 1:
                    raise PublishError('multiple request-correlated runs; attended recovery required')
                return validate_run(matches[0]) if matches else None
            run = self._poll(discover, self.discover_timeout, 'request-correlated run discovery timeout; pending preserved')
            pending['run_id'] = str(run['id'])
            self.store.save(state)
        def completed():
            run = validate_run(self.client.run(pending['run_id']))
            if str(run['id']) != pending['run_id'] or not request_matches(pending['request_id'], run['display_title']):
                raise PublishError('pending workflow run correlation mismatch')
            return run if run['status'] == 'completed' else None
        run = self._poll(completed, self.run_timeout, 'workflow run timeout; pending preserved')
        if run.get('conclusion') != 'success':
            self._terminal(state, 'publication workflow failed; next tick may retry')
        if run['head_sha'] != pending['frontend_sha']:
            self._terminal(state, 'frontend main moved during dispatch; next tick must reconcile actual receipt')
        def propagated():
            public = self.client.receipt()
            if public is None:
                return None
            validate_receipt(public)
            if (public['source_sha'] != pending['source_sha'] or public['frontend_sha'] != pending['frontend_sha']
                    or public['run_id'] != pending['run_id'] or public['run_attempt'] != str(run['run_attempt'])):
                return public if self._supersedes(public, run) else None
            associated_run(self.client, public)
            return public
        public = self._poll(propagated, self.receipt_timeout, 'public receipt propagation timeout/mismatch; pending preserved')
        state['published'] = public
        state['pending'] = None
        state.pop('last_failure', None)
        self.store.save(state)
        return 'published' if public['run_id'] == pending['run_id'] else 'superseded'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='read-only remote decision; no local writes')
    mode.add_argument('--status', action='store_true', help='read-only decision / pending status')
    mode.add_argument('--force', action='store_true', help='attended verification: publish even when unchanged; never bypass safety gates')
    parser.add_argument('--enable-inactivity', action='store_true', help='opt in to re-enabling only disabled_inactivity')
    args = parser.parse_args(argv)
    try:
        client = GitHub(get_token())
        result = Publisher(client, Store(), enable_inactivity=args.enable_inactivity).tick(
            readonly=args.dry_run or args.status, force=args.force)
        print(json.dumps({'result': result}))
        return 0
    except PublishError as error:
        print(f'publisher: {error}', file=sys.stderr)
        return 1
    except Exception:
        # Unexpected exceptions must not leak request headers, tokens or upstream text.
        print('publisher: unexpected local failure; inspect configuration and state permissions', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
