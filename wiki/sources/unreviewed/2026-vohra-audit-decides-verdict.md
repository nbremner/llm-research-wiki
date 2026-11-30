---
title: "The Audit Decides the Verdict: Instrument Effects Rival Demographic Bias in LLM Decision Audits"
authors: Vohra, Siddharth; Ravikiran, Manikandan
year: 2026
url: https://doi.org/10.18653/2026.realm-1.61
doi: 10.18653/2026.realm-1.61
source_type: paper
publication_status: peer-reviewed
retrieved: 2026-11-30
human_reviewed: false
drive_file_id: 1yg3p7jhe5Bpp9Er1EBTYBNQwYwWsQYva
file_hash: 9c74b7ab8dda2e30b742fe4d73b2a8cbb888c0052fede8fab440ff0ea6b1fd30
provenance: "Exact-title Crossref record for the DOI; ingested PDF exactly matches arXiv:2609.09048v1 by SHA-256."
---

# The Audit Decides the Verdict: Instrument Effects Rival Demographic Bias in LLM Decision Audits

**Citation.** Vohra, S., & Ravikiran, M. (2026). *The Audit Decides the Verdict: Instrument Effects Rival Demographic Bias in LLM Decision Audits.* Proceedings of the Second Workshop for REsearch on Agent Language Models (REALM 2026), 893–902. https://doi.org/10.18653/2026.realm-1.61

**Summary.** This paper tests whether audit-format effects observed in charitable-aid benchmarking generalize to hiring, lending, and medical triage. Across 40,726 requests to five language models, none of 36 planned demographic contrasts survived correction, although the evidence could not exclude published-scale ranking penalties in lending and triage. The authors find that audit construction—including transparent matched comparisons, candidate position, and subsample composition—can shape the measured result, so an audit validates its specific instrument rather than general model fairness.

## Key claims
- None of the 36 planned demographic contrasts across three domains and three decision formats survived the authors' multiple-comparison correction.
- A 12,000-slot hiring-ranking extension estimated a Black–White contrast of +0.008 rank positions (95% CI −0.044 to +0.060), bounding a hiring penalty below the preregistered 0.067-position margin but not equivalently resolving lending or triage ranking effects.
- In disguised ranking bundles, first-listed candidates gained 0.11 rank positions (95% CI 0.03 to 0.18), an instrument effect comparable to or larger than the largest measured demographic effect in that outcome.

## Evidence & limitations
- The study uses synthetic public profiles in hiring, lending, and triage, 40 race-by-gender name pairs, five models, preregistered contrasts, mixed-effects analyses, planted-disparity controls, and multiple robustness arms.
- Names are a limited demographic cue; only 12 base profiles per domain and five models constrain generalization, and the reported nulls are bounded by outcome-specific detection floors rather than fairness certificates.
- The ingested Drive PDF is arXiv v1 and exactly matches the public arXiv PDF by SHA-256; the canonical peer-reviewed proceedings metadata and DOI were verified through Crossref.

## Feeds
- [[ai-agent-benchmark-validity]]
- [[responsible-ai-deployment]]
