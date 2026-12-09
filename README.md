# llm-research-wiki

A public research wiki about how AI is changing work — jobs, tasks, skills, teams, organizations,
and how any of those changes can actually be measured — through the lens of
**industrial–organizational (I-O) psychology**, the science of people at work.

The central question:

> How does AI change work, workers, jobs, organizations, and measurement — and what does I-O
> psychology help us understand, evaluate, and design better?

The wiki holds two kinds of pages: **topics** (synthesis pages, each built around one question —
what the evidence says, where studies agree or contradict, and what remains unresolved) and
**sources** (one page per paper or report: citation, summary, key claims, and limitations). Every
claim on a topic page links back to the sources behind it. Read it live at
**[nbremner.github.io/ai-workforce-transformation-wiki](https://nbremner.github.io/ai-workforce-transformation-wiki/)**.

Pages are drafted with the help of a large language model. Every topic page is reviewed by the
maintainer before it becomes part of the wiki; source records are published as soon as they are
written, and the ones not yet reviewed live under `sources/unreviewed/` and carry a visible notice.
Treat the wiki as a map of the literature, not a substitute for it — verify claims against the
original sources before citing them.

## How it runs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wiki-architecture-dark.svg">
  <img alt="Architecture: Discover, Acquire, Triage, Synthesize, The wiki, Publish — with a report-only Maintain stage inside a flywheel loop that feeds the wiki's open questions back into discovery. Deterministic code selects and moves, the LLM agent judges, and the human owner is the only gate to canon." src="docs/assets/wiki-architecture-light.svg" width="100%">
</picture>

<sub>Diagram source lives in `docs/assets/`; interactive HTML versions in `docs/`.</sub>

Website publication is checked by a deterministic hourly server timer, not an LLM cron. The
publisher compares both remote repository versions with a public deployment receipt and dispatches
the frontend workflow only when needed. See [website publishing](docs/website-publishing.md) for
the receipt contract, safe resume, systemd templates, and attended rollout instructions. Content
governance and owner approval are unchanged.

## The repo

This repo is the **single source of truth**: it holds both the wiki content (`wiki/`: topics,
sources, and the `schema.md` contract) and the machinery that operates it (skills, scripts, tests,
operating docs). The only thing kept outside git is the raw-PDF corpus in Google Drive.

For agents working in this repo: read `OPERATING_MODEL.md` for the architecture and `AGENTS.md` for
the contribution rules and hard boundary. The live contract read at action time is `wiki/schema.md`.

## What belongs here

- The wiki itself under `wiki/` (`schema.md`, `overview.md`, `topics/`, `sources/`)
- Hermes skill markdown files for the research-wiki workflows
- Durable Python scripts used to triage or prepare research-wiki inputs
- Operating-layer documentation and the architecture model
- Non-secret configuration examples and lightweight guardrail tests

## What does not belong here

- Research PDFs or document corpora (those live in Google Drive)
- Google Drive inventories, generated backlog CSVs, JSONL run outputs, downloads, or caches
- Hermes sessions, memories, state databases, auth files, logs, or credentials
- API tokens, OAuth refresh tokens, `.env` files, or private runtime state

The raw-PDF corpus lives in Google Drive; everything else — content and machinery — lives here.

## Current contents

```text
wiki/                       # the wiki: schema.md (contract), overview.md, topics/, sources/ (+ sources/unreviewed/)
OPERATING_MODEL.md          # canonical architecture — substrate, roles, loop, deployment, cron
AGENTS.md                   # repo contribution rules + hard boundary

skills/
  research-wiki-ingest/
  research-wiki-graph-lint/
  research-scan-triage/
  research-wiki-query/

scripts/
  research-wiki-tools/
    graph_lint.py              # graph lint + contradiction-pair shortlist (report-only)
    research_scan.py           # deterministic scan harness (discovery -> acquisition -> rank -> venue tier)
    scan_triage_apply.py       # applies triage dispositions over the open set (Drive moves, manifests, digest, --amend)
    scan_common.py             # shared scan machinery (ids, ranking, venue tiers, Drive helpers)
    scan_config.py             # editable scan rubric/config (queries, journal roster, concept enrichment, folder ids)
    drain_queue.py             # daily drain order: owner-dropped files first
    drive_review_sync.py       # keeps Drive artifact folders in step with record review status
    synthesis_pr.py            # weekly batch: one-open-batch rule, PR open/close/prune (GitHub API; prune also drops stale local synthesis/* branches)
    publish_site.py            # server-driven website publication: remote refs, receipt, correlated dispatch + resume
    claim_audit.py             # monthly claim-fidelity audit: sample + record
    acquisition_queue.py       # wiki-judged-but-unacquired ledger (Drive _triage/needs-acquisition.md)

docs/
  wiki-redesign-plan.md        # the active build plan (ingest automation) + build log; the 2026-06 redesign is its appendix
  research-scrape-plan.md      # the build plan for the research-scan front end
  synthesis-pr-review.md       # owner's checklist for reviewing/approving the weekly synthesis PR
  wiki-architecture-visual.html       # architecture diagram (horizontal strip, embeddable)
  wiki-architecture-visual-full.html  # architecture explainer (long form)
  assets/                      # README diagram SVGs (light + dark)

config/
  example.env

tests/
  test_graph_lint.py
  test_research_scan.py
  test_scan_triage_apply.py
  test_drain_queue.py
  test_drive_review_sync.py
  test_synthesis_pr.py
  test_claim_audit.py
  test_acquisition_queue.py
  test_spine_guardrails.py
```

## Basic usage

The scripts run from a configured agent machine with Google Drive OAuth already available. They do not contain credentials.

```bash
python scripts/research-wiki-tools/graph_lint.py                       # lint the wiki graph
uv run scripts/research-wiki-tools/research_scan.py --queries 3 --no-acquire   # scan smoke (query + journal lanes, local)
uv run scripts/research-wiki-tools/research_scan.py --no-journals --queries 3 --no-acquire  # query-only smoke
uv run scripts/research-wiki-tools/research_scan.py --drive                    # full scan to Drive _triage
uv run scripts/research-wiki-tools/scan_triage_apply.py --show-open                     # triage judging set (7-day carryover)
uv run scripts/research-wiki-tools/scan_triage_apply.py --latest --dispositions d.json  # triage dry run over the open set
uv run scripts/research-wiki-tools/scan_triage_apply.py --amend --drive-file-id <id> --to discard --reason "..."  # ingest-rejection writeback
uv run scripts/research-wiki-tools/drive_review_sync.py [--execute]      # Drive artifact folders <- record review status
uv run scripts/research-wiki-tools/synthesis_pr.py status               # weekly batch: one-open-batch decision, PR/branch state
uv run scripts/research-wiki-tools/claim_audit.py --sample              # monthly fidelity audit: draw this month's claim sample
uv run scripts/research-wiki-tools/acquisition_queue.py [--execute]     # wiki-judged-but-unacquired ledger (Drive _triage/needs-acquisition.md)
uv run scripts/research-wiki-tools/drain_queue.py --limit 5             # daily drain order: owner-dropped files first, then oldest scan candidates
uv run scripts/research-wiki-tools/claim_audit.py --record grades.json  # ... validate the judge's grades, trend, record
python -m pytest tests/ -q                                             # run the test suite before committing
```

## Boundary

This repo holds the wiki content and its machinery. If a file is an artifact of a specific research scan, a PDF processing run, or a Drive state snapshot, it does not belong here.
