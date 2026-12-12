# Issue #7 PR #25: evidence integrity and Sparse Top-3 evaluation

Updated: 2026-12-06

## Scope and source snapshot

This is a local, offline evaluation of the PR changes. It did not call the
production MCP endpoint, modify production configuration or indexes, publish a
database, or restart a service. Frozen Calibration and Validation data were not
edited; Validation was not evaluated.

The temporary staging index was built from the frozen 130-file B2 corpus with
`kb-chunker-v4` and `record-content-v2`:

| Property | Value |
| --- | --- |
| Source revision | `299ce545d9a7dfecfeeb64f88808b6cc8925d4a8` |
| Source worktree | clean |
| Corpus SHA-256 | `6319a0a6bb8a73068c811074a972de7d37cb3182b7b4fa70a1b715b5aeb41e99` |
| Source files | 130 |
| Chunks | 3,065 |
| Frozen C2 slice SHA-256 | `4c3557cef88d1c97999fa4f3a77db674d019e4827bf682a0786ad4ecb90e3d1e` |

The temporary index contains one-dimensional sentinel vector payloads only to
build the shared SQLite schema. Sparse FTS5 does not read those payloads. This
report makes no Dense or Hybrid availability or quality claim.

## Task A: Search → Read integrity

Search now returns independent Chunk hits even when `KB_DEDUPE_FILE=1` is set.
Each hit retains its own physical source-line range and receives its own
Evidence Reference. The previous file-level merge that widened a range across
separate chunks has been removed. Markdown chunk generation also preserves
original headings and blank lines so indexed text and physical source ranges
stay aligned; the builder metadata is now `kb-chunker-v4`.

The C2 Runner follows each Read response's `next_start_line`. It checks every
page's Evidence Reference, path, source hash, contiguous line range, returned
line count, and truncation state. When one frozen range spans multiple Search
chunks, the runner reads every overlapping chunk under its independent
reference and calculates coverage from the union of the successfully read
ranges. It never creates a combined reference or a synthetic continuous range.

Results on the local v4 index:

| Sample | Search → Read | References read | Frozen evidence |
| --- | --- | ---: | --- |
| `BENCH.0002` | Complete | 1 | Covered at E01 line 98 |
| `BENCH.0003` | Complete | 1 | Covered at E01 line 98 |
| `BENCH.0009` | Complete | 1 | Covered at M03 line 89 |
| `BENCH.0010` | Complete | 2 | E04 lines 23–26 and 29–50 cover 17/19 frozen lines (89.5%) |
| `BENCH.0100` | Complete | 1 | M06 line 90 partial context read |
| `AMB-V1-002` | Complete | 1 | W09 lines 65–74 cover the reviewed range |

Across these six local samples, all 7 Search-issued references and all 7 Read
pages passed identity and continuity checks; full-read rate was 100%. The local
regression for a large Chinese chunk also reads the exact target markers on
lines 78, 89, and 98 across multiple pages, checking each page hash, reference,
and contiguous range.

## Task B: Sparse Top-3 recall

The evaluator now reports the rank, path, and physical range of every Top-3
candidate for all 15 frozen C2 samples, plus an ablation for the three reviewed
targets. It compares (1) no new controlled aliases, (2) aliases only, and
(3) aliases plus narrow BM25 conjunction boosts. Search remains Sparse and
`k=3` throughout.

### Calibration metrics

There are 132 raw Calibration rows; the frozen metric eligibility rule leaves
131 scored rows, of which 129 have target paths. Values below are calculated
from the same v4 SQLite index and candidate budget.

| Metric | No reviewed aliases | Aliases only | Aliases + BM25 |
| --- | ---: | ---: | ---: |
| Hit@1 | 41.86% | 44.19% | 44.96% |
| Hit@3 | 64.34% | 68.22% | 68.22% |
| Recall@3 | 57.24% | 61.11% | 61.11% |
| Hit@6 | 76.74% | 80.62% | 80.62% |
| Recall@6 | 69.64% | 73.51% | 73.51% |
| MRR | 0.5468 | 0.5765 | 0.5817 |
| Unmatched candidate rate@6 | 64.82% | 63.51% | 63.37% |

Controlled aliases improve Hit@3 by 3.88 percentage points and Hit@6 by 3.88
points. The BM25 conjunction boost leaves aggregate Hit@3 unchanged, raises
MRR by a further 0.0052, and recovers `BENCH.0010` within the unchanged Top-3
budget. Unmatched candidates fall slightly in both comparisons; path mismatch
is a retrieval diagnostic, not proof of semantic falsehood.

### Historical PR #25 metric comparison

The earlier PR description recorded Calibration Hit@6 86.05%, Recall@6
80.36%, and MRR 0.5979, plus Golden Benchmark Hit@6 64% and MRR 0.3933. It
identified a 2,160-chunk index at source revision
`71d55dc8e99f46422a0f05974f6ba55dcaa11cf5`. This report's v4 staging index has
3,065 chunks, because the index and physical chunk boundaries changed. The
frozen corpus SHA is unchanged, but this is not a controlled same-index
comparison.

Against those recorded figures, this v4 run is lower on Calibration Hit@6 by
5.43 points, Recall@6 by 6.85 points, and MRR by 0.0162. Golden Hit@6 is lower
by 4 points while MRR is higher by 0.0300. These differences are material
enough that the PR does **not** claim “no regression.” The index/chunker change
needs a like-for-like replay or further ranking work before production
acceptance; the local target-query wins do not waive that gate.

### Focused Top-3 candidates

The complete ablation, including every candidate from all 15 C2 slice queries,
is in the machine-readable evaluation JSON. The final combined strategy returns
these candidates:

| Sample | Rank 1 | Rank 2 | Rank 3 | Frozen range covered |
| --- | --- | --- | --- | --- |
| `BENCH.0010` | E04 `[29,50]` | E04 `[95,104]` | E04 `[23,26]` | `[23,41]`; union covers 17/19 lines |
| `BENCH.0100` | P02 `[57,65]` | M06 `[83,95]` | `claims.jsonl` `[54,54]` | M06 line 90 partial context |
| `AMB-V1-002` | W09 `[65,74]` | W09 `[130,138]` | W09 `[117,127]` | `[65,73]` |

`参数单位 → seconds` alone retrieves E04 but puts the `seconds` conversion
section at rank 3; the direct sentence at lines 23–26 and the supporting
WaitI implementation at lines 29–50 do not jointly fit in the Top-3. The
`wait AND argument` and `WaitI AND curTime` BM25 queries are scoped to the
reviewed `参数单位` phrase and only activate when the original query also names
`wait`. With the same 2× BM25 boost used for identifier queries, both
independent E04 chunks enter the Top-3. The line union then covers 89.5% of the
reviewed range without widening either reference.

`同步 / 其他玩家 → clientdata` puts M06 lines 83–95 at rank 2, covering the
reviewed line 90. That row is adjudicated as partial context and unsupported
for the requested answer, so the hit is a reason to clarify or abstain rather
than answer as if M06 documented network replication.

`撞碎 → unitMoveBreakable / smashed` brings W09 lines 65–74 to rank 1. It
contains the reviewed range and distinguishes smashable props from walls. The
additional W09 candidates are visible in the JSON for inspection; aliases were
not broadened to general terrain terms.

### Golden Benchmark and remaining C2 slice rows

The existing 26-question Golden Benchmark is unchanged across all three
retrieval strategies: 25 questions have gold paths and one has no retrieval
gold path; Hit@1 is 32%, Hit@6 and Recall@6 are 60%, P@6 is 10%, and MRR is
0.4233. Wrong-version and out-of-corpus hits remain zero. The no-gold-path row
still returns candidates and remains unadjudicated.

Local Top-3 path/range union coverage for the full frozen C2 slice is:

| Strategy | Expected-evidence rows covered |
| --- | ---: |
| No reviewed aliases | 7/14 |
| Aliases only | 10/14 |
| Aliases plus BM25 | 11/14 |

The combined strategy correctly returns no hit for expected-no-evidence sample
`BENCH.0084`. Three other expected-evidence rows remain outside the local
Top-3: `BENCH.0035`, `BENCH.0102`, and `AMB-V1-003`. They remain visible in the
report and are not counted as passes. `BENCH.0010`, `BENCH.0100`, and
`AMB-V1-002` all match their frozen evidence under the combined strategy.

This is a local Sparse Search and Read regression report, not real ECS C2
acceptance. Production deployment and remote C2 remain separate follow-up work.
The full-slice Top-3 result is 11/14 expected-evidence rows, below the earlier
14/14 path/range result; `BENCH.0035`, `BENCH.0102`, and `AMB-V1-003` remain
uncovered. This is recorded as an open acceptance gap, not counted as a pass.

## Reproduction

Build or select a local staging database bound to the frozen B2 corpus, then
run:

```powershell
python tests/kbruntime/evaluate_sparse_calibration_recall.py `
  --database <path-to-local-staging-kb.sqlite3> `
  --output out/issue7-sparse-recall-eval.json
```

The checked-in machine-readable report is
[`phase2.3c-sparse-recall-evaluation.json`](phase2.3c-sparse-recall-evaluation.json).
The six-sample local MCP Search → Read results (including page identity checks,
without raw Evidence Reference strings or source contents) are in
[`phase2.3c-local-search-read-regression.json`](phase2.3c-local-search-read-regression.json).

## Independent re-review after main synchronization — 2026-12-12

After merging current `main` into this PR branch at clean source revision
`fb1ae65a238ec534c787f2eb8e4ba1ff76ece452`, I rebuilt the old frozen B2 corpus
into an isolated 3,065-chunk SQLite FTS5 trigram index. The index has zero
vector rows; all three strategies below ran against the same index, frozen
queries, B2 digest, Sparse mode, Top-K, and candidate limit. No embedding model
was loaded, and the report identifies this as FTS-only. The source revision is
bound in the regenerated machine-readable report.

| Calibration metric | No aliases | Aliases | Aliases + BM25 |
| --- | ---: | ---: | ---: |
| Hit@1 | 41.86% | 44.19% | 44.96% |
| Hit@3 | 64.34% | 68.22% | 68.22% |
| Hit@6 | 76.74% | 80.62% | 80.62% |
| MRR | 0.5468 | 0.5765 | 0.5817 |
| Unmatched candidate rate@6 | 64.82% | 63.51% | 63.23% |

The controlled aliases improve Calibration path recall. The phrase-scoped BM25
boost adds no Hit@3/6 change, but improves MRR by 0.0052 and slightly lowers
the unmatched-candidate rate. The unchanged Golden Benchmark remains Hit@6
60%, MRR 0.4233 across all strategies, with zero wrong-version/out-of-corpus
hits. Its one no-gold-path question still returns candidates, so semantic
precision is not established. These path metrics support retaining the
candidate ranking change for review; they do not establish answer correctness.

The same FTS-only run covers 7/14, 10/14, and 11/14 frozen C2 expected-evidence
rows respectively. `BENCH.0035`, `BENCH.0102`, and `AMB-V1-003` remain missing;
`BENCH.0084` still has no hit. Full MCP Read pagination and identity were not
run for this re-evaluation, and the result is not a C2 pass. The previously
reported 2,160-vs-3,065-chunk comparison is still uncontrolled and is not used
as evidence here. The regenerated JSON is tied to the current merged source
revision and explicitly records the FTS-only index profile.
