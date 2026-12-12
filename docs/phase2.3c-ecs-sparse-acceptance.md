# Phase 2.3-C: ECS Sparse Retrieval Acceptance

Date: 2026-12-04

## Reported ECS state

The operator reports that the deployed ECS instance now returns valid knowledge
results from mlog_kb and is using SQLite FTS5 sparse retrieval.

The SQLite index's vector data is reported as prepared, but the ECS runtime does
not currently have FastEmbed or the embedding model cache. It therefore cannot
embed incoming queries and cannot execute Dense or Hybrid retrieval. The
expected indexed retrieval mode on this deployment is sparse, with the
runtime explaining the degradation as embedding_runtime_unavailable.

This is an operator-provided runtime observation. It has not yet been
independently re-queried by this checkout. Do not describe the ECS deployment as
Dense/Hybrid-capable merely because vector data or a positive embedding
dimension is present in the index metadata.

## Remote C2 runner

tests/kbruntime/run_mcp_remote_acceptance.py performs a read-only remote MCP
acceptance run against the deployed HTTP /mcp endpoint.

It uses the frozen 15-row Calibration development slice and performs, for each
row:

1. One legacy full mlog_kb call.
2. One compact mlog_kb Search call.
3. One evidence Read when Search returns an evidence reference. Rows adjudicated
   as unsupported with no evidence are expected to have no hits and do not need
   a Read call.

The report records the server/protocol version, slice hash and sample IDs,
retrieval mode, degradation reason, active index metadata, response byte
counts, client-side latency, and three separate result groups: expected-evidence
coverage, expected no-evidence handling, and Search → Read integrity. Coverage
requires a readable result with an adjudicated path and overlapping source
range (or matching selector); direct and interpretation references must cover
at least 80% of a reviewed range, while explicitly partial/context references
need a range overlap. An unexpected hit for a no-evidence row is classified as
`unadjudicated_hit`; it cannot count as relevance PASS.
It does not record query text, evidence bodies, generated answers, or
credentials. It does not call a model and does not evaluate final-answer
correctness.

Candidate C2 runs use the separately versioned v2.1 evidence manifest. It
dispositions every B2 reference, including alternatives, and binds the B2
source revision. The v1 and v2 manifests and reports remain preserved and
hash-bound by v2.1. The v2.1 source review took place after v1 retrieval results
were available; it is a source-based correction preserving prior evidence,
not a blind ranking experiment. The runner enforces candidate roles against the
original answerability labels. Context-only retrieval diagnostics are reported
apart from semantic coverage and no-evidence controls.

The reader profile defaults to 30 requests/minute for mlog_kb. The runner
therefore enforces a minimum 2-second interval between tool calls; the default
is 2.1 seconds. A full run makes up to 45 mlog_kb calls and takes approximately
95 seconds, excluding server latency; correctly abstained no-evidence rows do
not make a Read call.

### Run

Set the endpoint and reader-profile OAuth/bearer token in the environment.
Do not place credentials in command-line arguments or commit them.

PowerShell:

    $env:MLOG_MCP_URL = "https://your-host.example/mcp"
    $env:MLOG_MCP_TOKEN = "<reader-profile-token>"
    python tests/kbruntime/run_mcp_remote_acceptance.py --expected-mode sparse --output out/ecs-sparse-c2.json

A short smoke run can use --max-samples 3. The complete acceptance uses the
default 15 samples. The output path is optional; without --output, the report
is written to stdout. HTTPS is required for remote endpoints. Plain HTTP is
available only for loopback addresses when explicitly enabled with
--allow-loopback-http for a local test. The runner rejects redirects so its
bearer token cannot be forwarded to another origin.

The runner checks that the remote server advertises the mlog_kb Search/Read
schema, that legacy and compact calls agree on retrieval mode, that indexed
retrieval reports an available index, that the source snapshot matches its
selected reviewed corpus pin and remains unchanged during the run, that the source
worktree is clean, that the complete index metadata stays unchanged, and that
vector metadata includes a model and positive dimension. It checks that
expected-evidence rows return a readable match for their adjudicated path and
range/selector, that expected-no-evidence rows abstain, and that each attempted
Read preserves Search identity and payload integrity. The default `--corpus-version`
is `b2-v1`. A candidate run may select another already reviewed version in
`tools/knowledge_corpus.py`; it never accepts a user-supplied corpus digest.
The Calibration slice itself always remains bound to frozen B2. Before making
requests, the runner validates the custom or default slice against the frozen
manifest's raw JSONL hash, parent B2 corpus hash, 15-row count, and ordered
sample-ID hash, then resolves the tested source digest from the local pin registry.
For candidate versions, the registry checkout must be clean and its Git revision
must equal the source revision observed from the MCP server.
Sparse is the
required expected mode and is the default; structured exact-fact results are
allowed, but at least one of the 15 rows must exercise sparse retrieval and
all non-structured results must be sparse. A successful run with fewer than
15 samples is marked PARTIAL rather than PASS.

Read accounting separates requested pages, received response pages, and
validated pages. Candidate Reads are bound to the adjudicated source file digest
and exact source lines; legitimate blank physical lines are accepted when
their range and contents match. A single source line larger than the server's
`max_bytes` cannot be split and returns `line_exceeds_budget`, which is a failed
Read. The C2 sample's single-page Reads do not establish general pagination
behavior. A separate loopback HTTP MCP regression covers multi-page and
selector Reads using server-issued fixture references with a patched fixture
snapshot. This is real HTTP Read coverage, not an end-to-end live-index Search
demonstration.

## Interpretation and limits

A successful run establishes the real ECS HTTP MCP Sparse/FTS5 evidence
coverage, expected-abstention, and Search → Read integrity checks for the
Calibration development slice. It does not establish:

- Dense or Hybrid query execution.
- Completeness or validity of every stored vector blob; the current HTTP tool
  exposes embedding metadata but not vector-row counts.
- Full retrieval quality or answer relevance beyond the adjudicated path/range
  checks recorded by this C2 runner, or retrieval quality against Validation.
- General pagination behavior beyond the dedicated loopback HTTP MCP regression.
- Final-answer correctness, citation faithfulness, or unsupported-claim rate.
- Production index publication or rollback acceptance.

If all 15 rows pass, record the result as a real ECS Sparse C2 acceptance, not
as Dense/Hybrid acceptance or final-answer quality PASS. Keep final-answer
quality NOT_RUN until a real answer-generation run is bound to the frozen
slice, model/revision, prompt hash, corpus hash, and answer-file hash, then
reviewed under the existing single-reviewer evidence procedure.

No index is built, published, replaced, or rolled back by this runner.
