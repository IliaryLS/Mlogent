# Phase 2.3-B Knowledge Quality Calibration Plan

## Goal

Improve `mlog_kb` abstention when a question is not covered by the corpus, and make returned confidence information calibratable from annotated data. The phase priorities are:

1. Build a reviewable answerability annotation set and confidence-evaluation method.
2. Compare retrieval signals and abstention thresholds, quantifying the tradeoff between false refusals and false answers.
3. Integrate abstention and confidence fields into MCP only after acceptance on an independent validation set.

Never call an RRF ranking score or a document's own `confidence` metadata answer confidence. Similarity without calibration on labeled data is only a retrieval signal; do not present it as a statistical probability.

## Phase 2.3-A baseline

As of Phase 2.3-A:

- The golden set `tests/kbruntime/golden_knowledge.jsonl` has 26 questions: 25 answerable and 1 with no answer.
- Dense, Sparse, Hybrid, and Rerank all return candidates for the only no-answer question; the current retrieval layer has no general semantic abstention.
- The actual MCP entry point can return `not_found` for an exact nonexistent vanilla block name by querying the complete structured table. This does not mean ordinary semantically unknown questions are solved.
- MCP may run Sparse FTS by default. This mode has no cosine similarity, so abstention design cannot rely only on embedding cosine.
- Existing `score` values are RRF or reranker scores used for ranking, not confidence.

## Dataset construction

Add an answerability dataset separate from the existing retrieval-relevance gold set. It should cover at least:

- Questions answerable directly from authoritative documents or structured facts.
- Questions about in-corpus topics that lack sufficient evidence.
- Questions easily confused across vanilla/modded content or different versions.
- Out-of-domain questions unrelated to Mindustry.
- Nonexistent entity, field, or exact-version queries.
- Semantically similar questions with opposite answers or false premises.

Record `id`, `query`, `knowledge_answerability`, `system_answerability`, `challenge_type`, `scope`, `version`, supporting or contradicting source paths and ranges, annotation rationale, topic group, and review status for each sample. The two evaluation fields must not be combined:

- `knowledge_answerability` judges only whether the **current active knowledge corpus itself** is sufficient to support the answer. Labels: `answerable`, `unsupported`, `out_of_scope`, and `ambiguous`.
- `system_answerability` judges whether Mlogent's knowledge, source-code, and simulation tools can obtain a justified answer in the context provided by the question. Final labels can be `answerable`, `requires_context`, or `unavailable`; keep it null until system-level verification is complete and use `system_review_status` to indicate that verification is pending.
- `system_evidence_routes` separately record evidence routes and evidence status for `knowledge`, `repository`, and `simulation`. Source-code or simulation evidence does not automatically change `knowledge_answerability` to `answerable`.

Runtime values must also record `environment_context`: at minimum, state whether the evidence is for vanilla source/vanilla runtime or for a specified map and content-pack environment. DP content packs may modify block JavaScript data (including fields such as IPT), so a vanilla source value proves only the vanilla baseline and cannot be generalized to runtime values on every map. If a question asks for an actual map value without map, game-version, or DP-pack information, label the Knowledge dimension `ambiguous` or `unsupported`, label the System dimension `requires_context`, and state which context is missing. If the question explicitly asks for a vanilla default field, the corresponding version's vanilla source may answer it, while noting that content packs may override it at runtime. Use `challenge_type` separately for challenges such as version conflict, false premise, missing field, and negative fact; do not conflate challenge type with the answer label or automatically label a retrieval miss as no answer.

`answerable` also includes a well-supported negative fact such as “this entity/field does not exist.” An empty retrieval-relevance gold path does not automatically translate to `unsupported` or a no-answer label.

### Annotation decision rules

- Knowledge `answerable`: evidence in the active knowledge corpus, within the specified game version and scope, is sufficient to support a clear answer; record the knowledge-source anchor. Complete tables/enumerations can support a bounded “does not exist” conclusion.
- A vanilla source default and an actual value on a specified map are different claims. For fields that content packs can override, such as `@ipt`, block capacity, or liquid properties, do not describe a source default as the actual value on that map unless the question specifies vanilla context or evidence is provided for that map/DP environment.
- `unsupported`: the question belongs to the target knowledge domain, but evidence in the currently included corpus is insufficient to support or refute it; state which relevant sources were checked. Do not assign it only because one retrieval attempt failed.
- `out_of_scope`: the question is outside the declared Mindustry/MLG knowledge scope or explicitly asks about an external topic absent from the corpus. Do not mislabel a version mismatch as out of scope.
- `ambiguous`: the entity, condition, version, or evaluation criterion such as “efficiency” has multiple reasonable interpretations and the wording does not select one; record at least two interpretations.
- Record version conflicts separately with conflicting evidence paths and versions. If the question specifies a version, only matching-version evidence can establish answerability.
- Rephrasings, counterfactuals, and field variants of the same fact share a `topic_group`. Keep the whole group in one split; record near-duplicate checks and sampling audits.

This project uses **single-reviewer evidence adjudication**. Keep a stable reviewer ID, review method and time, data version, final label, rationale, and evidence anchor for each record. If historical records lack a review timestamp, explicitly record it as missing; never fabricate one. Pin versions/commits for source code, paths/ranges for knowledge documents, and environment/execution results for runtime observations. Automated gates check valid labels, existing references and ranges, version/environment consistency, explicit conflict records, and topic-group splitting. This process does not require a second blind reviewer and does not calculate inter-rater agreement or Cohen's Kappa; reports must state that results come from single-reviewer adjudication.

Target size: at least 100 development/calibration samples and at least 100 independent validation samples; the no-answer category needs enough examples across its subtypes. Split by factual topic group so no fact rephrasing crosses calibration and validation. The first version may use manually synthesized questions for boundary coverage, but each must be checked against the knowledge corpus and have its source recorded; do not present generated samples as the real online distribution. Add de-identified real questions later when available.

### Calibration / Validation label-distribution thresholds

Each split must have at least 100 effective single-reviewer adjudicated samples and at least 20 `answerable`, 20 `unsupported`, and 20 `ambiguous` samples. This is a minimum coverage threshold for entering calibration analysis, not a claim of adequate statistical power; reports must still list per-class sample counts and uncertainty. Keep `ambiguous` as its own class; do not merge it into `unsupported`. Count and report `out_of_scope` separately; it does not count toward any of the minimums above. If an out-of-domain policy is to be calibrated later, define that policy and its sample threshold separately. No major class may exceed 80% of a split; the Manifest checks this along with the minimum of 20 per class. Generate sample totals and label distributions from the review ledger; do not enter Manifest statistics manually.

## Calibration and abstention evaluation

Record at least these signals separately:

- Retrieval mode and model/index version.
- Raw Top-1 and Top-2 scores and their gap.
- Cosine similarity when Dense/Hybrid provides it; for Sparse FTS, cosine must be null/not applicable and must not be fabricated.
- Top-1/Top-2 gap.
- Query-term coverage in candidate evidence.
- Results of version, domain, and document-status filtering.
- Authority/evidence level of the hit source.
- Whether an exact structured fact result exists.

Calibrate Knowledge thresholds using only `knowledge_answerability` labels. On the independent validation set, report abstention precision, false-refusal rate on answerable questions, false-answer rate on no-answer questions, coverage, Brier score / ECE (only when probabilities are emitted and sample size supports interpretation), and results stratified by class. Inspect confusion matrices separately for Knowledge `answerable` and no-answer classes, and report confidence intervals or clearly mark sample-size limitations. Do not merge System tool-route outcomes into these Knowledge metrics. The B1 scanner measures candidate-threshold performance only; it does not automatically select thresholds or change runtime policy.

Keep exact structured facts on a separate path: ordinary semantic thresholds do not override `found`, `not_found`, or `unknown`. For `ambiguous`, ask for clarification or explain that evidence is insufficient; do not silently turn it into a definitive answer.

## MCP integration policy

Until both calibration and validation sets pass, do not change `mlog_kb`'s default candidate-return behavior or emit false-precision probabilities. If system-level capability is reported later, use separate fields for Knowledge, Repository, and Simulation routes and their environment conditions; do not present System results as Knowledge confidence. Integration uses backward-compatible additive fields and must explain at least:

- `knowledge_answerability`: whether the active knowledge corpus alone is sufficient; record toolchain capability separately as `system_answerability` and do not mix it into the knowledge gold set.
- `confidence`: provide only after calibration, with `calibration_version`; otherwise provide a graded judgment and signal explanation, not a probability.
- `abstained`: whether the system abstained.
- Keep candidate evidence for a refused answer separate from directly answerable `hits`, so callers do not mistake a weak candidate for a conclusion.

Allow callers to explicitly provide an abstention policy when needed, but review the default and migration strategy with HTTP/MCP compatibility regression before changing them.

## Acceptance thresholds

1. Dataset fields, sources, and review status are complete; calibration and validation sets have no duplicate or near-duplicate leakage.
2. Report retrieval-candidate quality separately from abstention metrics.
3. Validate every query mode (dense, hybrid, sparse/no-model fallback) separately; do not assume another mode has the same score distribution based on one mode's threshold.
4. Meet reviewer-approved false-refusal and false-answer levels on the validation set. If both cannot be met, prefer “insufficient evidence” over fabricated probabilities.
5. Preserve compatibility for exact structured queries, version filtering, and existing MCP response protocol.
6. Document corpus boundaries, applicable versions, thresholds, and calibrator version.

## Implementation order

### B1: Evaluation corpus and signal collection

- Freeze the data format and annotation rules.
- Expand and review answerable, unanswerable, and ambiguous samples; split calibration/validation by factual topic group.
- Extend the evaluator to output per-question signals and class statistics.
- Provide a read-only threshold scanner. Before the formal Manifest is frozen, return `calibration_not_permitted` and do not generate thresholds. After freeze, if required class sample counts are insufficient, return `insufficient_labels`. A scan must never automatically create a deployable policy.

### B2: Calibration and abstention policy

- Select features and thresholds/calibrators using only the calibration set; analyze `answerable`, `unsupported`, and `ambiguous` separately. Never merge `ambiguous` into `unsupported`.
- Offline, compare four response choices: answer with sufficient evidence, clarify when context is unclear, abstain when evidence is insufficient, or escalate to Repository/Simulation tools when appropriate. Keep separate evidence and environment scope for each escalation route.
- Freeze evaluation results on an independent validation set.
- Decide whether to retain separate candidate evidence when abstaining.
- B2 is offline evaluation only and does not change default MCP behavior. If sample counts are insufficient, report `insufficient_labels`; do not merge classes to fill counts.

### B3: MCP integration

- Integrate backward-compatible fields and configurable policy.
- Run regressions for structured, dense/hybrid, and sparse fallback modes.
- Enable default abstention only after pre-release quality and safety review.

## Current status

Phase 2.3-B has started. The existing 26-question retrieval gold is only a source pool; although KGR-025 has no ordinary retrieval gold path, the complete structured block table supports the negative fact “does not exist,” so it should be labeled `answerable` in answerability annotation. The current pilot annotation still has only 26 positive-class items. There is also an existing 300-question source-grounded benchmark candidate pool, provisionally split 150/150 by source set, but its KB article evidence has not been checked item by item, so those items cannot count toward valid calibration/validation totals. The candidate pool's source-set split still needs a semantic, factual-topic audit. B1 uses single-reviewer evidence adjudication; it has not yet passed the 100+100, four-class coverage, or formal Manifest-freeze criteria. Do not enable threshold scanning, probability calibration, or production abstention. The MCP default path remains unchanged.
