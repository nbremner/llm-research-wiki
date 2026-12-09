# Server-driven website publication implementation plan

> **For Hermes:** Use subagent-driven-development for implementation, then independent spec and quality reviews. Parent alone deploys, pushes, or changes external state.

**Goal:** Replace the frontend repository's inactivity-sensitive GitHub schedule with an hourly deterministic VPS publisher that pins canonical content, waits for real deployment, verifies live provenance, and alerts on failure without touching research approval state.

**Architecture:** Keep GitHub Actions/Pages as builder/host. A stdlib Python systemd oneshot compares remote canonical main and frontend main with the public deployment receipt. It dispatches the existing workflow only when needed, resumes a persisted pending run after interruption, and succeeds only after the exact published revisions and run are verified. Install/test the VPS path before removing GitHub cron.

**Tech stack:** Python stdlib, git credential helper, GitHub Actions REST API, Node built-in test runner, existing Quartz publisher, systemd.

## Shared contract

- Canonical repository: `nbremner/llm-research-wiki`, main only. Frontend repository: `nbremner/ai-workforce-transformation-wiki`, main. Workflow: `.github/workflows/deploy.yml` / ID `322702497`.
- Workflow dispatch inputs: `source_sha` (empty means canonical main for existing push/manual/scheduled callers; otherwise exactly 40 lowercase hexadecimal characters) and `publication_request_id` (safe unique correlation string, rendered in workflow run-name, not interpolated into shell code).
- Workflow must reject a requested source revision not reachable from canonical origin/main; never publish a synthesis branch merely because its SHA is supplied.
- Public receipt path: `publication.json` at the site root. Schema v1, allowlisted fields only: `schema_version` (1), `source_repository`, `source_sha`, `frontend_repository`, `frontend_sha`, `run_id` (string), `run_attempt` (string), `generated_at` (UTC ISO timestamp). Full source/frontend SHA values, repository strings exactly as above. No credentials, private metadata, paths or raw corpus.
- Receipt is generated from actual checkout revisions in CI after existing publication gates pass and is included in the uploaded Pages artifact. Dispatch input is not trusted as evidence of checkout identity.
- Public site base URL: `https://nbremner.github.io/ai-workforce-transformation-wiki/`.
- GitHub authentication: existing `git credential fill` under HOME=/root, GIT_TERMINAL_PROMPT=0. Never print/save token, put it into a URL, forward it on cross-origin redirects, or store it in code/systemd configuration.
- Runtime state/lock: `/var/lib/research-wiki-publisher/`, mode 0700, state files 0600 and atomic writes. Everything stays outside Git.
- Keep existing content allowlist, stripped private provenance, visible unreviewed-source notices, graph lint, frontend tests, and Pages permissions/concurrency.

## Task 1 — Pinned workflow and receipt (frontend implementation)

Files in `/root/work/ai-workforce-transformation-wiki`:
- Modify `.github/workflows/deploy.yml`: add inputs and a run-name correlation token, pin and validate canonical checkout, generate/validate provenance receipt; KEEP existing cron for staged rollout.
- Create `scripts/write-publication-receipt.mjs` and `tests/publication-receipt.test.mjs`; adjust publication verifier/test only as necessary for receipt safety.
- Update README publishing description, explicitly documenting staged cron removal and server ownership.

TDD: add failing tests for valid checkout-derived receipt, malformed SHA/CI metadata rejection, noncanonical/dirty checkout handling, allowlisted receipt fields, and unchanged publication boundary. Existing `npm run test:publication` and `npm run check` must pass. Use `npm ci` with the existing lockfile; do not upgrade dependencies. Do not alter topic/source files or push anything. Independent spec review, then quality review.

## Task 2 — Publisher, systemd units, tests, operating instructions

Files in `/root/work/llm-research-wiki-publisher`:
- Create `scripts/research-wiki-tools/publish_site.py` (stdlib only).
- Create `tests/test_publish_site.py` with offline fakes and no live writes.
- Create `config/systemd/research-wiki-publish.service`, `.timer`, and `research-wiki-publish-fail.service`.
- Create `docs/website-publishing.md`; update OPERATING_MODEL/README only for this publication path (do not change research governance).

Required behavior:
1. Discover remote source/frontend main SHAs with authenticated API GETs; never pull/modify research clone or trigger model work.
2. Read public receipt with cache-busting and strict schema/repository/SHA validation. Treat an initial missing receipt as a need to publish; network/auth/malformed receipt errors must not become silent success.
3. If live receipt matches both heads and its corresponding run is successful, no-op without a dispatch.
4. Respect workflow disabled_manually/other disabled states: fail and alert, do not override owner intent. Recovery of disabled_inactivity may re-enable/read back before dispatch; normal final setup has no GitHub cron.
5. Acquire nonblocking lock. Check for existing active workflow before dispatch. Persist a unique request ID and intended versions before POST; correlate the new workflow_dispatch run using unique run-name and event, not merely the latest run. Never blindly retry an ambiguous POST or create duplicates after interruption.
6. Resume pending run across process restart, including a successful deployment awaiting CDN propagation. If canonical main changed while an old pending run completed, do not incorrectly mark the newer SHA published; subsequent tick catches up.
7. Wait with finite timeouts for build/deploy terminal success and live receipt matching source SHA, actual frontend SHA and run ID/attempt. Fail on unsuccessful run, wrong/malformed receipt, authentication failure or timeout. Preserve enough pending state to resume a legitimately active run, but allow a bounded retry of terminal failures on later ticks.
8. Sanitize errors: no token or signed log URL in diagnostics. Write a compact structured status/state; exit nonzero for failures. Support a nonmutating dry-run/status invocation and an explicit attended force-deploy verification if needed.
9. Timer hourly with Persistent=true and small randomized delay. Service is a bounded oneshot, HOME=/root, noninteractive Git auth, restrictive state permissions, proper executable paths, no broad gateway restart dependencies. OnFailure uses the existing Hermes CLI Discord #logs alerting pattern; no LLM calls.
10. Document credential prerequisites, unit installation, no-op behavior, state recovery, disabled-owner-intent behavior, failure alerts, rollout and rollback.

TDD cases: unchanged receipt (zero POST), new canonical source, changed frontend, invalid/expired credentials, malformed/incorrect receipt, failed workflow, polling/propagation timeouts, concurrent invocation/active GitHub run, correlated run discovery, ambiguous dispatch, resumed pending run, changed canonical head during pending work, intentionally disabled workflow, sanitized errors. Run full source repo suite with `/usr/local/lib/hermes-agent/.venv/bin/python -m pytest tests/ -q`. No real API writes, unit installation, git commits or pushes by implementers. Independent spec review then quality review.

## Task 3 — Parent-controlled deployment

1. Review diffs; prove no research topic/source edits. Run tests locally and inspect credential permissions. Commit reviewed changes with explicit path staging.
2. Push frontend enhancement while retaining old cron; verify remote commit and its real CI publication/receipt.
3. Push source machinery and fast-forward the production source clone; verify main clean and matches remote. Do not rebase over other work or touch live bind mounts/skills.
4. Install unit templates; systemd-analyze verify and daemon-reload (no gateway restart). Do not enable timer until code paths and state paths are correct.
5. Run actual publisher service using production credentials and state; require a real correlated deployment (force verification only if idempotency would correctly no-op). Read back build/deploy status and live receipt/exact newest source.
6. Enable hourly timer; run actual no-op service again and prove no extra dispatch; read next firing and OnFailure wiring. Send one clearly labeled failure-alert transport test through existing Discord path and read back exact message.
7. Only now remove frontend GitHub cron in a small reviewed commit, retain push/manual triggers, push and verify its deployment. Run publisher service once more to reconcile final frontend SHA and prove no-op/catch-up.
8. Verify live provenance, all expected source URLs in public index, source/front repos synchronized, timer enabled/next firing, no pending failed run. Save production receipts outside Git.

Rollback: stop/disable ONLY the new publication timer; retain last successful website; restore the prior GitHub cron stanza in the frontend and re-enable workflow as needed. Never reset or edit research content or merge a synthesis PR as part of rollback.
