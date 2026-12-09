# Blueprint audit ledger (bootstrap)

Research-only draft under issue #31. This is a historical audit inventory, not accepted or published KB material. Do not expose through Reader retrieval, release corpus, structured query or evaluation inputs until isolation gates in #31 are verified.

## Record format
`audit-ledger.jsonl`: one JSON record per blueprint source snapshot. v0 is a proposal, not a public MCP contract. Identity is repository + blueprint_id + source commit/path/blob. Source names and instruction counts are matched to the frozen index at a3e6f9f3b7e118f6a90010439e7c0a8051133dfa. Most blob SHAs are transcribed from historical review evidence, marked accordingly; verify before claiming exact source reuse. `logic_hash: null` means no canonical digest computed; extraction_artifact_ref is a historical artifact reference, not a canonical hash or guarantee of persistent artifact availability. The two poly entries share an observed extraction artifact but have different layouts. Never reuse integration/runtime results solely by code identity. Author and review timestamps not reverified remain unknown. The date backfilled_on is not the original review date.

`stage: reviewed` means sampled static review, not full semantic certification. Static/integration coverage is conservative; runtime partial means a selected numerical/instruction or isolated scene test, not an end-to-end pass; pending means not run/confirmed; blocked means a known test impediment (unit preflight failure for the poly samples). Performance and full blueprint runtime remain pending. Related issues may be contextual rather than a finding specific to that sample. Follow issue evidence for exact scope.

## Selection and update workflow
1. Read the current source index and this ledger; identify new IDs, changed blob SHAs, and not-yet-covered dimensions. Resolve exact path and blob before using prior evidence.
2. Reuse only reviewed claims with matching code hash, extraction/hash algorithm version, engine version, and relevant inputs. Layout/link-dependent analysis is per deployment. Compute a versioned canonical digest from original instruction streams (including order, address-sensitive instructions, processor boundaries); do not equate label-converted artifacts with canonical code hash.
3. Choose previously unseen or changed high-value samples. If reviewing an existing sample, state the reason and missing coverage; do not inflate unique reviewed counts.
4. Record source and evidence, exact scope, status, version, issue links and blockers after review. Reconcile concurrent changes, preserve previous evidence and source snapshots, avoid duplicates. Use a short-lived branch/PR or existing approved research workflow, no permanent branch.
5. Keep research isolated from official corpus; implement #31 gates and independent acceptance before merging/publishing. No runtime/public API or production changes in this bootstrap.

## Frozen baseline
34 of 456 logic blueprints (7.46%), 7,599 original instructions including repeats; 669 total blueprints in frozen index. 24 partial runtime records, 8 pending, 2 blocked. No full-blueprint runtime or performance certification. Unique algorithm coverage is unknown until canonical hashes are computed. Entries #1–#31 are backfilled from historical review conversations and linked issues; entries #32–#34 were refetched and partially verified on v160.7 against the frozen index.
