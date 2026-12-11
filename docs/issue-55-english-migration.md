# Canonical English migration contract

Stage A proposal for [Issue #55](https://github.com/IliaryLS/Mlogent/issues/55). GitHub main was verified at `28e85027b639d4ec5f689521d6389bce012ebbe3` on 2026-12-10. The issue had no comments at inspection. This contract requires independent review before any translation batch.

## Baseline inventory

[File inventory](issue-55-language-inventory.tsv) contains one row per tracked baseline path, with a primary disposition and reason. The UTF-8 Han-character scan is a review aid. It can find identifiers, aliases, fixture values, and comments in the same file and can miss escaped, non-Han, or encoded text. Before assigning a batch, inspect the affected fields and consumers. Mixed-file dispositions apply only to eligible spans.

| Disposition | Files | Policy |
| --- | ---: | --- |
| TRANSLATE | 245 | Review maintained article text, technical docs, comments/docstrings, diagnostic and description fields. Preserve code blocks, signatures, game symbols, numeric values, examples, type and unit information. |
| PRESERVE | 566 | Retain frozen evidence, test payloads, legal and historical material, official sources, and files with no migration candidate identified. |
| LOCALIZE | 20 | Retain language-specific guides, official game bundles, OAuth and Apps presentation, in-game language and their regressions. Preserve user-provided input and multilingual output selection. |
| GENERATED | 54 | Trace to owning input before regeneration. Keep raw exports and historical snapshots immutable. |
| DEFER | 68 | Resolve active runtime or downstream ownership and legacy status before changing these files. |
| Total | 953 | Scope is the pinned baseline tree. Reconcile additions after reviewed upstream changes. |

## Dependency map and batch boundaries

| Area | Authoritative inputs and consumers | Batch action |
| --- | --- | --- |
| Article routing and cross-links | Article frontmatter, `knowledge/00-data/en_titles.json`, `knowledge/tools/build_index.py`, `gen_index_en.py`, `INDEX_CONTRACT.md`, `check_kb.py`; navigation via `knowledge/index.json` and `INDEX.en.md`; references also appear in docs, examples and benchmark fixtures | Move current article paths with source links, metadata, generators and current tests in the same batch. Preserve v1 field names. Audit Markdown links, frontmatter, JSON citations, shell tooling and relative anchors. |
| Retrieval | `tools/kb.py` builds SQLite chunks, FTS5 and vectors. `tools/cjken.py` contains cross-language query handling. `knowledge/tools/publish_db.py` publishes the built index. Navigation JSON and the runtime index serve different consumers. | Build from the exact language snapshot in an isolated directory. Version tokenizer, embedding model and normalization, chunking settings and source digest with the artifact. |
| Evidence | `tools/mlogent/mcp/queries.py` issues and reads bounded evidence references. `tests/kbruntime/test_mcp_knowledge_access.py`, remote acceptance and release corpus tests cover the interface. | Preserve public reference fields, scope checks, pagination and stale handling. Verify current-generation Search→Read byte fidelity including bounded reads and old-token invalidation. |
| Terminology | Official bundle pair and game tables under `data/game/`, `data/game/aliases.json`, `knowledge/tools/gen_game_aliases.py`, `gen_glossary.py`, `knowledge/GLOSSARY.md`, `knowledge/00-data/en_titles.json`, and name documents | Trace locale and alias entries to upstream version or attributed community provenance. Verify what generators consume before editing derived files. |
| Corpus and releases | `tools/build_release.py` enumerates tracked inputs and writes knowledge manifest and release metadata. `tools/verify_knowledge_corpus.py`, `tools/check_manifest.py`, `gate.py` and Windows/Ubuntu workflows check different layers. | Package source and index metadata from a clean revision. Exercise UTF-8 ZIP/TAR round trips and archive unpacked snapshot verification. Preserve deployment configuration and explicit release controls. |
| Benchmark | `tests/kbruntime/knowledge_quality_b2_manifest.json`, B2 runner and gate tests, review ledger, Sparse calibration evaluator and final-answer slice/runner; historical evidence in `knowledge/08-evidence/` and docs | Pin the original snapshot and evaluator inputs before any moves. Add a separately versioned English manifest and evidence rows. Retain frozen tests against their own checkout. |
| UI and public interfaces | `tools/mlog_auth_i18n.py`, OAuth login modules, MCP Apps UI, World/in-game output, ModelScope README pair and metadata, `README.zh-CN.md` | Preserve localized flows and locale selection. Translate eligible developer prose after ownership review. Compare public CLI flags, enums, HTTP/RPC codes, schemas, OAuth roles and ACL, scheduler behavior, blueprint bytes, signatures and revisions. |

## Document identity and evidence

Use the existing article frontmatter ID as the stable document identity after uniqueness checks. Assign explicit registry IDs to canonical sources without article IDs before their first move. For a split, retain historical identity and record successor IDs and reviewed section correspondence. Treat physical path and line range as coordinates within one snapshot. Bind a revision to its corpus snapshot and exact file digest using the existing hashing contract. Record language separately. A translated file has a new revision and independently verified physical ranges even when it retains the same document ID.

[Proposed path map](issue-55-english-paths.tsv) originally enumerates all 15 indexed articles with Han characters in their baseline path. Batch 05 adds the non-indexed maintained developer document `DOC.REPO.STRUCTURE.001`. Assign a stable document ID and add each further approved canonical source before moving it. Existing English paths stay in place by default. Use the registry for navigation and link migration only. A historical hash-bound reference resolves against its exact authorized snapshot when available. Otherwise it follows the stale-reference contract and requires a new Search. Never use a path alias or translated line mapping to resolve a historical evidence token. Record old and new snapshot, path, file digest and reviewed anchor/range in any benchmark evidence pairing. Verify case-folded and Unicode-normalized path uniqueness before packaging.

## Stage C retrieval and terminology

Resolve recognized terms to official English labels and game content IDs while retaining localized names and community aliases with locale, upstream revision, source and ambiguity. Prefer exact identifiers and protect code tokens, quoted strings, negative numbers, decimals and units before lexical normalization. Expand queries using curated local mappings and surface expansion in existing diagnostics where compatible. Keep the multilingual query path independent of external LLM services. Evaluate the current FTS5 configuration against English lexical normalization, then controlled bilingual expansion and an explicitly selected multilingual embedding model. Hold corpus, chunking, sample IDs, K and resource budget fixed within each comparison and isolate each parameter change. Sparse remains lexical; Hybrid experiments use an explicit configuration and separate results. Choose settings on Calibration and lock before held-out evaluation.

## Stage D versioning and quality

Use separate proposed versions `canonical-en-v1` and `quality-en-v1`. The corpus manifest records source commit, ordered path/digest records, snapshot digest, and builder settings. The benchmark manifest records corpus digest, evaluator revision, sample IDs, split, locale, paired query group, reviewed evidence, expected no-evidence outcomes and historical provenance. Preserve frozen B2, Calibration, Validation and C2 labels, bytes, SHA-256 values and findings. Archive the exact Git revision or artifact reference from each historical manifest and verify retrievability and hashes before a dependent batch. Record any missing historical artifact as BLOCKED. Keep English native, translated-language pairs, aliases, code symbols, ambiguity, and unsupported questions represented. Hold Validation blind and report per-language and per-slice denominators.

For each paired article, have an independent reviewer compare assertions, caveats, negation, scope, confidence, version constraints and source citations. Compare structured numeric values, signs, units, formulas, public IDs, code blocks and source anchors automatically where parsable. Record exceptions and unresolved terms in batch review records. Require zero unreviewed semantic discrepancies before acceptance.

## Parallel ownership and merge order

Observed open heads and file lists on 2026-12-10. Recheck before opening subsequent batches.

| PR | Observed head | Boundary |
| --- | --- | --- |
| [#57](https://github.com/IliaryLS/Mlogent/pull/57) | `18d6d88038e6874e7eddfa0f2063481adbdfb307` | Repository Boundary · docs-only audit, source retention decisions pending |
| [#54](https://github.com/IliaryLS/Mlogent/pull/54) | `07d03ae7ede17ce4ee89b8ab4e4422719db7cfcc` | Rendering research · separate knowledge-audits tree, future canonical intake |
| [#52](https://github.com/IliaryLS/Mlogent/pull/52) | `a3329f932208e5563b7c34d8c76a8dcfbc356498` | Blueprint research · original ledger or batch evidence |
| [#51](https://github.com/IliaryLS/Mlogent/pull/51) | `8c2535b763024a58cbb7b4ab3fd606212424bc4d` | Blueprint research · original ledger or batch evidence |
| [#50](https://github.com/IliaryLS/Mlogent/pull/50) | `37e51a7ff24ee93ef51f09224a84aafd60afa133` | Blueprint research · original ledger or batch evidence |
| [#49](https://github.com/IliaryLS/Mlogent/pull/49) | `0ee8197444bcae1ba21a6afdf52daed8aada12b0` | Blueprint research · original ledger or batch evidence |
| [#48](https://github.com/IliaryLS/Mlogent/pull/48) | `ce0c8c1fcad594b937a5f9790c17768a155a2d9c` | Blueprint research · original ledger or batch evidence |
| [#47](https://github.com/IliaryLS/Mlogent/pull/47) | `3ec4c95b55bca68cb232779d6a0f21672294be1a` | Knowledge correctness · E03, M07, P05 and P08 |
| [#46](https://github.com/IliaryLS/Mlogent/pull/46) | `2e51e36a40b608df5f125cd672619bc464bc5442` | Blueprint research · original ledger or batch evidence |
| [#45](https://github.com/IliaryLS/Mlogent/pull/45) | `18cd36293d09bed8910177a8638d0ad28f392800` | Blueprint research · deduplication tooling and tests |
| [#44](https://github.com/IliaryLS/Mlogent/pull/44) | `1e7ceb69a1b8e9c1e376e6b20c47171913858738` | Blueprint research · original ledger or batch evidence |
| [#28](https://github.com/IliaryLS/Mlogent/pull/28) | `f84a9f951b2733e43870d9ddb61afb6bf4982f4a` | MCP V2 · router, ACL, scheduler, gate, ModelScope docs and manifest |
| [#25](https://github.com/IliaryLS/Mlogent/pull/25) | `f134a9cc78f18036e9036bed13fb7ab23b5e0e39` | Knowledge Runtime · tools/kb.py, tools/cjken.py, Sparse tests, manifest |

1. Review Stage A independently. While the contract is under review, the existing owners continue their own PRs.
2. For Stage B, merge reviewed non-overlapping technical prose and isolated article batches first. Wait for the Knowledge Runtime owner to land or identify a reviewed extraction of #25 correctness work before moving evidence-linked paths or changing runtime-facing manifests. Keep old-corpus ranking experiments on their existing workstream and preserve failed historical C2 results. Resolve #47 before translating its four articles. Consult #56/#57 retention decisions before migrating downstream-sensitive paths.
3. Land #28-owned surfaces in their own workstream before editing overlapping diagnostics or distribution prose. Coordinate #12/#15/#16 release descriptions with their owners. Preserve research originals in whatever form the research reviewer accepts them. Apply the English policy to future accepted canonical prose after research admission and provenance review.
4. Integrate Stage C experiments and Stage D benchmark as separately reviewed changes. Finish Stage E compatibility and paired-release validation before requesting production approval.

## Rollback and acceptance

Build each batch from a pinned source revision into immutable staging artifacts. Record prior and candidate source/release revisions, index artifact and digest, corpus snapshot, configuration and build lineage. Rehearse a paired switch and rollback in an isolated environment. Roll back the source/release and the corresponding index as one generation, and verify corpus hash, index integrity, ACL and Search→Read after each switch. If either artifact is missing or mismatched, stop the switch. Keep both generations available until approved acceptance. Keep deploy, service restart and index publication subject to separate approval.

| Gate | Required evidence |
| --- | --- |
| Stage A | Every baseline path appears once, proposed targets are unique and do not collide with baseline paths, open PR heads and ownership are recorded, and the PR contains documentation only. Independent review is pending. |
| Stage B | All changed assertions reviewed, zero unresolved blocking ambiguities, zero unauthorized changes to protected values or snippets, zero broken active links, successful current index and corpus checks, and proof the historical artifacts in scope retain their hashes. |
| Stages C/D | Fixed K and evidence criteria. Report Hit@K, Recall@K, Precision@K, MRR, evidence path/range coverage, verified Search→Read completeness, expected no-evidence outcomes, response bytes and latency (include p50/p95). Report final-answer quality separately. Require 100% valid/reproducible cited ranges and complete reads for all valid expected references in the contract suite. Lock ranking quality thresholds and resource budgets after Calibration and before opening Validation. Explicitly mark incomparable snapshots and retain failures, unsupported cases and hard samples. |
| Stage E | Verify clean source/release/index identity, SQLite integrity and FTS integrity, invalidation and reissuance, UTF-8 archives, V1/V2 schemas, OAuth and Reader boundaries, scheduler, Apps and blueprint compatibility, Windows and Ubuntu CI, and a paired rollback rehearsal. Regenerate via `python tools/check_manifest.py --write`, verify and run existing repository/knowledge/MCP gates. Report commands, exact revisions, artifact hashes and PASS/FAIL/SKIP/NOT_RUN. |

| Risk | Mitigation and owner |
| --- | --- |
| Old evidence served from translated bytes | Snapshot binding and stale-reference negative tests with Knowledge Runtime owner. |
| Alias collision or changed game terminology | Versioned official labels, attributed aliases and ambiguity tests with corpus reviewers. |
| Semantic drift or inadvertent historical edits | Assertion-level review, deterministic field comparisons and pre/post hash ledger with independent reviewer. |
| Benchmark leakage or misleading C2 claims | Immutable originals, pre-registered split/metrics and separate English results with benchmark reviewer. |
| Path corruption or omitted archive source | Cross-platform link, path and archive round-trip suite with release owner. |
| Concurrent runtime or downstream changes | Recheck open heads and re-inventory impacted paths before each batch. Hold overlapping changes until owner decisions are recorded. |
| Mismatched release/index or rollback generation | Immutable paired artifacts and isolated rehearsal before production approval. |

Verified in Stage A are the baseline, tracked path inventory, indexed old paths and open PR overlap. The language dispositions, English slugs, artifact registry, thresholds and implementation sequence are proposals. Runtime suites, release builds, benchmark runs and rollback rehearsals are NOT_RUN for this documentation-only stage.

## Review status

The Stage A architecture and migration sequence were accepted in PR #58 review before any corpus translation. Stage B Batches 01, 02, 03, and 04 are recorded separately in [issue-55-batch-01.md](issue-55-batch-01.md), [issue-55-batch-02.md](issue-55-batch-02.md), [issue-55-batch-03.md](issue-55-batch-03.md), and [issue-55-batch-04.md](issue-55-batch-04.md). [Batch 05](issue-55-batch-05.md) translates and moves one maintained developer guide outside the indexed KB corpus and provides the reconciled [residual inventory](issue-55-residual-inventory.md). The English source edits and current `canonical-en-v1` pin remain subject to independent review. The inventory above remains the point-in-time Stage A baseline, not a current-tree inventory; each batch report records the reconciled delta after upstream merges.
