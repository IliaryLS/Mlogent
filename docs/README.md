# Documentation index

The repository has two documentation layers. The **knowledge/** directory is the authoritative source for mechanics, numerical values, and source anchors. The **docs/** directory explains how to use and verify the project and records historical results. Where these layers disagree, use `knowledge/` as the authority. The exceptions are `docs/断言表.md` and `docs/验证记录.md`, which own the assertion ID namespace and original verification evidence respectively.

| Document | When to read it |
| --- | --- |
| [Repository structure and data flow](repository-structure-and-data-flow.md) | Start here for the repository layout, data flow, and commands. |
| [Internal tool package layout](tool-package-layout.md) | Review the internal Python module boundaries, preserved CLI/MCP entry points, and focused validation coverage. |
| [Database architecture and data boundaries](database-architecture-and-data-boundary-design.md) | Review database authority, proposed schemas, ownership boundaries, migration rules, fencing, and recovery constraints. |
| [Persistent World Backend Refactor](world-backend-refactor-plan.md) | Review World module boundaries, lifecycle behavior, verification evidence, and the remaining acceptance items. |
| [Simulation VM Spike design and validation plan](simulation-vm-spike-design-and-validation-plan.md) | Review execution boundaries, isolation options, benchmark scenarios, and security gates before simulation-worker sandbox work. |
| [Phase 2.0 concurrency stress baseline](phase2.0-concurrency-stress-baseline.md) | Reproduce the original concurrency measurement and review its scope, metrics, and limitations. |
| [Phase 2.1 resource boundaries and scheduling design](phase2.1-resource-boundaries-and-scheduling-design.md) | Review resource classification, scheduling guarantees, constraints, and the recorded acceptance results. |
| [Phase 2.2 persistence implementation plan](phase2.2-persistence-implementation-plan.md) | Review the staged Workflow DB, Job/Task/Chat, Artifact, experiment, and retrieval migration plan. |
| [Phase 2.3-A Knowledge Runtime architecture and implementation plan](phase2.3a-knowledge-runtime-architecture-and-implementation-plan.md) | Review Knowledge/Code index boundaries, staged publication, MCP routing, and the separate work still required before an active index is published. |
| [Phase 2.3-B active corpus 59-question answer-hit review checklist](phase2.3b-active-corpus-59-answer-hit-review-checklist.md) | Inspect manual-review candidates while retaining their original query and answer text as multilingual evaluation data. |
| [Phase 2.3-B Knowledge Quality calibration plan](phase2.3b-knowledge-quality-calibration-plan.md) | Review answerability labels, single-reviewer calibration gates, abstention policy, and the current not-ready status. |
| [Backend refactor acceptance](后端重构验收.md) | Review the Sidecar module boundaries, release wrap-up, acceptance results, and environment limitations (2026-11-19). |
| [Quick reference](速查卡.md) | Find the right document from a one-page guide. |
| [Assertion table](断言表.md) | Cite a conclusion by an ID such as `L1-03`, which is shared by claims, docsig, and probes. The table contains only IDs and acceptance criteria and leaves mechanism explanations to the knowledge articles. |
| [Verification records](验证记录.md) | Trace an assertion to its original evidence, command, and output. The `src` field in `knowledge/08-evidence/claims.jsonl` points to lines here. Deleting lines can break those references. |
| [Implementation records](实施记录.md) | Find a tool's rationale, contract, and verification status. The numbered table resolves references such as `实施记录 §N` in the code. |
| [Observation and differential comparison contract](观察与差分-契约.md) | Review envelope fields, comparison rules, and the shape of `mlog-observation/v1` before changing observation or differential comparison. |
| [Mindcode integration](mindcode-integration.md) | Review compiler discovery order, returned fields, and the reason for pinning 3.19.3 before integrating or changing the compiler frontend. |
| [MCP server deployment](mcp-server-deployment.md) | Run MCP on a server. Covers HTTP transport, authentication, systemd and Docker, reverse proxies, and behavior when the JVM is unavailable. |
| [RELEASE-1.4.0](RELEASE-1.4.0.md) | Review blueprint extraction and injection, debugging, version rollback, and upgrade considerations. |

The following documents live in the local workspace: `联机调试世界.md`, `群控接收台-架构-v2.md`, `地图-大肥鱼的调试世界.md`, `Mlog辅助-*.md`, and `N动态-方案-v1.md`. Per `knowledge/CONVENTIONS.md`, private notes and product documentation stay outside the public repository.

For tool usage, see `tools/README.md`. For model behavior conventions, see `mindustry-blueprint/SKILL.md`. For facts and numerical values in `knowledge/`, start at `knowledge/KB.md`.
