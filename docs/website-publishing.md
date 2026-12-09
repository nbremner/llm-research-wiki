# Server-driven website publishing

The canonical content remains `nbremner/llm-research-wiki` → `main`. The website frontend remains `nbremner/ai-workforce-transformation-wiki` → `main`; its Pages workflow **322702497** builds and deploys. The server's deterministic `scripts/research-wiki-tools/publish_site.py` checks hourly and dispatches that workflow only when publication is needed. This is a transport change, not content approval: public-only sources, owner-approved synthesis, and visible unreviewed-source notices remain governed by `wiki/schema.md`.

## Contract and decision

1. Resolve both **remote** `main` SHAs through GitHub, never the server clone's HEAD. Fetch the public `https://nbremner.github.io/ai-workforce-transformation-wiki/publication.json` without authentication, redirects, or caches. Only HTTP 404 means an absent receipt/bootstrap; malformed JSON (including JSON null), unknown/duplicate fields, authentication errors, other HTTP errors, and network failures fail closed.
2. An exact source/frontend match is a no-op only after verifying the receipt's **specific run attempt** succeeded in the expected frontend workflow on `main`, with the matching actual frontend checkout. A frontend-only change also requires publication.
3. Before dispatch, require an active workflow and no active run of that workflow on any branch. Never automatically enable `disabled_manually` or another disabled state. Optional `--enable-inactivity` permits only `disabled_inactivity` → enable → read-back verification. The supplied timer does **not** opt in.
4. Persist a UUID request ID, intended source/frontend SHAs, UTC creation time, and initially null run ID **before** the POST. Dispatch exactly `{"ref":"main","inputs":{"source_sha":"<40 lowercase hex>","publication_request_id":"<uuid>"}}`. The frontend workflow's run-name/display title must contain that UUID as a separate token.
5. Discover the **unique UUID-correlated run**, not the newest run. Persist its run ID, wait for success, then wait for the matching public receipt. The successful receipt must name that run and attempt, the pinned source SHA, and the expected frontend SHA. Frontend `main` can race between resolution and checkout: a different actual checkout is never mislabeled as the intended version. Once that run is terminal, the next tick reconciles the actual receipt and current heads.
6. Write the verified receipt into local `published` state and clear pending. If either main moved while the old request was pending, exact completion records **only the older request's actual versions**; the following tick handles newer heads. A successful request whose receipt has already been replaced may instead take the narrowly verified **superseded-success** path below; it never claims that the competing receipt completed the original request.

The strict public receipt has **only** these fields:

```json
{
  "schema_version": 1,
  "source_repository": "nbremner/llm-research-wiki",
  "source_sha": "<40 lowercase hex>",
  "frontend_repository": "nbremner/ai-workforce-transformation-wiki",
  "frontend_sha": "<actual checkout, 40 lowercase hex>",
  "run_id": "<positive decimal string>",
  "run_attempt": "<positive decimal string>",
  "generated_at": "<UTC ISO timestamp>"
}
```

`schema_version` is an integer, not a string or boolean. No tokens, request headers, upstream errors, or private state go into the public receipt. The frontend workflow must pin the source checkout to `source_sha` and emit `frontend_sha` from its actual checkout, not from an input or a later branch lookup.

## State, credentials, and failures

- Runtime state and a nonblocking `flock` live under `/var/lib/research-wiki-publisher` (0700); `state.json` and `publisher.lock` are 0600. State uses same-directory atomic replace with file and directory fsync. No runtime state belongs in git.
- Credential reuse is `git credential fill` for **github.com**, with `HOME=/root`, `GIT_TERMINAL_PROMPT=0`, and interactive credential prompting disabled. The helper must supply a token with canonical/frontend repository read and frontend Actions write permissions. No token is printed, saved in state, placed in a URL, or sent to Pages. HTTP origins are fixed in code; redirects are rejected. Error messages omit upstream bodies, URLs, reason strings, and raw exceptions.
- There is no autonomous blind redispatch. An uncertain POST, a crash after intent persistence but before POST, discovery delay, run timeout, unverified receipt mismatch, or CDN delay leaves pending intact for the next tick. A persisted intent is never POSTed twice, even if the first POST was never sent. A missing correlated run therefore deliberately requires attended resolution rather than risking a duplicate.
- A failed/cancelled/timed-out workflow conclusion clears pending, returns nonzero, and permits a fresh request on a later tick. A successful run with a changed frontend checkout is also terminal and reconciled on the next tick. No unverified receipt is marked published.
- Discovery waits up to 120 seconds, workflow completion 900 seconds, receipt propagation 300 seconds; HTTP requests time out at 30 seconds each and listings are capped at ten 100-result pages. A systemd 30-minute timeout bounds the complete oneshot, including slow HTTP calls. Timeout means **failure**, not success. The next tick resumes saved work.
- Another local lock holder or a remotely active workflow returns a successful `locked`/`busy` decision without dispatch. The local lock cannot exclude another machine or a human starting a run after the active-run check; frontend deployment concurrency remains the frontend workflow's responsibility. A competing receipt never counts as the original request's receipt; only the distinct superseded-success transition can retire that obsolete pending request.

### Successful-but-superseded recovery

A later push, schedule, or manual workflow deployment can replace the single live receipt before the publisher observes its own successful deployment, including across a process restart. Automatic recovery requires **all** of the following:

- The pending run has already been found by its **exact UUID**, validated as `workflow_dispatch` in the expected repository/workflow on `main`, and definitively completed successfully with the intended frontend checkout. Unknown, ambiguous, running, or incorrectly correlated intents cannot use this path.
- The live receipt passes the strict schema, names a **different run ID**, and its **specific run attempt** independently verifies as successful with matching frontend checkout in the same expected repository/workflow on `main`. Only `push`, `schedule`, and `workflow_dispatch` events are supported.
- Trusted GitHub run timestamps establish nonoverlapping ordering: **pending `updated_at` < replacement attempt `run_started_at` ≤ receipt `generated_at` ≤ replacement attempt `updated_at`**. All timestamps must be valid UTC. Larger run IDs, matching refs, or receipt generation time alone are not ordering evidence. This also prevents a still-visible old matching receipt from prematurely satisfying `--force`.
- Both receipt SHAs equal fresh reads of the **current canonical and frontend remote `main` heads**, after the associated attempt and ordering have been verified.

The publisher atomically stores **only the replacement's actual verified receipt**, clears obsolete pending, and returns **`superseded`**, not `published`. It does not dispatch again in that tick; later source/frontend changes are handled on a later tick. Missing metadata, overlapping/equal timestamps, a receipt that no longer matches either current head, or otherwise unproven ordering keeps pending intact and times out rather than guessing. Invalid schema, unrelated/failed runs, and authentication/network errors also fail closed. Such conservative cases may still require attended recovery; this is not a general pending-reset mechanism.

## Commands

Run from the deployed clone using its existing interpreter:

```bash
HOME=/root GIT_TERMINAL_PROMPT=0 /usr/local/lib/hermes-agent/.venv/bin/python /root/research-wiki-tools/publish_site.py --status
HOME=/root GIT_TERMINAL_PROMPT=0 /usr/local/lib/hermes-agent/.venv/bin/python /root/research-wiki-tools/publish_site.py --dry-run
```

Both are read-only: no state-directory/lock creation, API writes, workflow enable, dispatch, or state update. With saved pending work they report `pending` without waiting or changing it; otherwise they evaluate current remote versions and the receipt. Output is a JSON decision (`unchanged`, `would-publish`, `pending`, `busy`, `locked`, `published`, or `superseded`); errors go to stderr and exit 1. `published` confirms the pending request; `superseded` records the independently verified later deployment instead. Neither promises that heads cannot move after verification.

An **attended**, explicitly authorized production verification may use `--force` to dispatch even when the current versions already match. It never overrides a pending request, a lock, an active remote run, disabled-workflow protection, or receipt validation. Do not use force in the timer. A normal invocation performs the publishing tick; it is mutating.

## Installation and operations

Templates are `config/systemd/research-wiki-publish.service`, `.timer`, and `research-wiki-publish-fail.service`. Review and install only after frontend support has landed and its strict receipt/run-name contract is available. These are templates, not evidence of a live installation.

The service uses the existing `/root/research-wiki-tools` symlink, a restricted state directory, read-only home, strict filesystem protection, root's existing git credential helper, and a bounded oneshot. The timer is hourly, persistent across downtime, with up to five minutes of randomized delay. `OnFailure` invokes the existing deterministic alert pattern: `/usr/local/bin/hermes send --to discord:#logs ...`. There is **no new LLM cron** and no gateway restart or gateway dependency.

The operator installs the three reviewed templates under `/etc/systemd/system/`, reloads systemd, and enables/starts **only** `research-wiki-publish.timer`. Check `systemctl list-timers research-wiki-publish.timer` and `journalctl -u research-wiki-publish.service`. Disable the timer to pause scheduling; this does not cancel an existing GitHub run. Keep the saved pending request for safe resume. Removing the units does not require touching Hermes or the research sync/scan units.

### Attended ambiguous-intent recovery

Stop the timer and wait for any running oneshot to exit. Inspect the saved request UUID and intended refs; find its exact display title in the frontend workflow's complete run history (the automated search is time-bounded and pagination-capped). If a run exists, preserve pending and let the publisher resume; repair clock/history visibility or a malformed local state only under owner supervision. If there is definitive evidence that no dispatch was accepted and no run is active, the owner may archive the private state outside git and clear **only** that pending intent while no lock holder exists. A new tick then creates a fresh UUID. If acceptance cannot be ruled out, do not clear it or issue a second POST. Never delete state as a routine retry strategy.

## Offline verification

No credential lookup, HTTP access, workflow dispatch, corpus download, or deployment is needed for the test suite:

```bash
/usr/local/lib/hermes-agent/.venv/bin/python -m pytest tests/test_publish_site.py -q
/usr/local/lib/hermes-agent/.venv/bin/python -m pytest tests/ -q
```

The publisher accepts an injected client, opener, clock, sleep, and request-ID generator for offline cases. Tests cover no-op/bootstrap/source/frontend changes, schema failures, authentication and sanitized errors, active work and locks, correlation, ambiguous POST/restart, CDN propagation, changing heads, terminal failures/timeouts, disabled workflows/read-back, safe supersession/restart/subsequent-source progress, and nonmutating status/force safety. Offline success does not verify production token permissions, Pages availability, Discord delivery, installed interpreter paths, or live scheduling; those require the owner's attended rollout.
