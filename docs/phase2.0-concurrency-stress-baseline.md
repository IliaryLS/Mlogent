# Mlogent Phase 2.0 Concurrency Stress Baseline

Date: 2026-11-29. This stage measured the existing scheduler only; it did not change the scheduler, lock boundaries, or task-state storage.

## How to run

Repeatable command:

```powershell
python -X utf8 tests/performance/run_phase2_load.py --rounds 3
```

The script starts the real `mlog_mcp_http` handler and sends MCP requests through the loopback `/mcp` endpoint using `tools/call`. Simulation tasks use the local Java 21 and Mindustry v160.7 executor. Each concurrency level runs for 3 rounds; the single-client static baseline runs 5 times. Static files and raw JSON reports are written under the ignored directory `out/_phase2load/`; the default report path is `out/_phase2load/baseline.json`.

Simulation tasks run for 240 ticks with `rt=0.5`. The mixed workload includes `mlog_check`, `mlog_ir`, `mlog_values`, `mlog_gen`, and `mlog_sim`. Artifact integrity is checked by decoding the blueprint returned by `mlog_gen` and reading its logic processor back with `msch.parse_bytes()`. Maximum wait time directly measures acquisition of the current `mlog_mcp_http._LOCK`; simulation requests bypass that lock and are instead controlled by a single-slot semaphore.

The test uses 16 concurrent request streams to simulate 16 clients. This entry point does not enable user authentication, so it measures scheduler fairness across client streams, not an actual account-quota policy. Jain's index is calculated from the number of successfully completed requests per stream during the same test window.

## Environment

- Source baseline: `d2383901efe04e0803925a1206d31d22fb9dfecf`.
- Python 3.11.4, 64-bit; 32 logical CPUs at report time.
- Java 21.0.5, Mindustry server JAR SHA-256: `f7b899a4038b95b14a824d5f8993984f79d73baa3254c385b6538327f9c0befd`.
- Across two complete runs, throughput at concurrency 4 and 8 differed by about 1%; at 16 it was about 1.24–1.29 requests/s after correcting the rejection count. The single-task and two-task samples contain only 5 and 6 requests, so their throughput is affected by the very short measurement window and is primarily a latency reference.

## Baseline results

Throughput is the number of successful requests divided by the total time for that concurrency level. Latency includes the end-to-end MCP round trip for all requests, including simulation and blueprint generation; simulation completion time counts only simulations that actually started and completed. At 16-way concurrency, the 3 single-slot rejections are included in the failure rate and are also listed separately.

| Concurrency | Workload / requests | Success / failure | Throughput req/s | Latency P50 / P95 / P99 | Maximum request latency | Maximum MCP lock wait | Simulation completion P50 / P95 | Valid artifacts | Jain fairness index |
| ---: | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Single-task static analysis, 5 | 5 / 0 | 91.57 | 0.006 / 0.022 / 0.023 s | 0.023 s | <0.001 s | — | — | 1.000 |
| 2 | Two-way static analysis, 6 | 6 / 0 | 160.37 | 0.005 / 0.021 / 0.025 s | 0.026 s | 0.001 s | — | — | 1.000 |
| 4 | Static analysis, blueprint generation, and simulation, 12 | 12 / 0 | 0.34 | 0.311 / 11.796 / 11.909 s | 11.938 s | 0.338 s | 11.681 / 11.912 s | 3/3 | 1.000 |
| 8 | Mixed MCP requests, 24 | 24 / 0 | 0.68 | 0.615 / 11.674 / 11.834 s | 11.879 s | 0.660 s | 11.682 / 11.859 s | 6/6 | 1.000 |
| 16 | Multi-client mixed workload, 48 | 45 / 3 | 1.24 | 0.715 / 8.272 / 12.202 s | 12.391 s | 1.436 s | 11.989 / 12.350 s | 11/11 | 0.966 |

All 3 failures at 16-way concurrency were the expected `simulation_busy: one simulation is already running`; there were no transport errors, JSON errors, or other tool failures. At most one simulation runs at a time; rejections return in about 0.01–0.02 seconds instead of waiting in a queue.

## Observations

1. **Long simulations do not hold the global tool lock.** Simulations at concurrency 4/8/16 took about 11.6–12.4 seconds to complete; the maximum latency of lightweight requests at those same levels was about 0.34, 0.67, and 1.46 seconds. Lightweight requests returned before simulation finished and were not blocked for the entire duration of a single simulation. This matches the current implementation: `mlog_mcp_http.dispatch()` routes simulations through `_SIM_SLOT` and other tool calls through `_LOCK`.
2. **Lightweight tools are still serialized by the global lock.** Maximum lock wait rose from 0.338 seconds at concurrency 4 to 0.660 seconds at 8 and 1.436 seconds at 16; P50 latency for lightweight requests rose from about 0.31 seconds at 4-way concurrency to about 0.72 seconds at 16. To test whether parallel static analysis improves throughput, repeat this script after resource-level scheduling is implemented in Phase 2.1.
3. **Simulation has bounded concurrency and rejects immediately; it does not queue.** In the 16-way scenario, 3 of 6 simulation requests were rejected. This policy protects the local Java executor, but callers need to retry or use a future scheduling queue.
4. **Artifacts round-trip intact.** All 20 blueprints returned by `mlog_gen` passed Base64 decoding and structural parsing. Raw requests, response summaries, per-request latency, and error details are in `out/_phase2load/baseline.json`.
5. **The fairness metric is currently a synthetic-workload baseline.** The 16-way Jain index is 0.966, below 1 because single-slot rejections were concentrated in one client stream. The HTTP entry point currently has no real user identity or quota, so this value does not represent multi-tenant identity fairness.

## Resource-boundary inputs for Phase 2.1

| Resource | Evidence from current behavior | Scheduling direction after the baseline |
| --- | --- | --- |
| Static analysis / IR / value-domain analysis | Synchronous execution under shared `_LOCK`; lock wait increases with concurrency | Use a bounded worker pool for pure reads and CPU analysis; retain queue limits and cancellation |
| Simulator | Separate worker, but `_SIM_SLOT` allows only 1 concurrent task and immediately returns busy when full | Keep it bounded; evaluate a limited wait queue, timeout, cancellation, and caller quotas |
| Artifact | `mlog_mcp` has `_ARTIFACT_LOCK`; blueprint output in this run is an inline response artifact | Use fine-grained synchronization by artifact ID / file path; prohibit global serialization |
| Knowledge base | `mlog_kb` was not measured in this run | First measure concurrent read-only retrieval; serialize first model load and index rebuild separately |
| Real-world service | No world-write endpoint was called in this run | Isolate by world identifier; make mutations to the same world mutually exclusive and cancellable / time-limited |
| Task state | No concurrent updates to the same job were made in this run | Test two-process contention and CAS separately in Phase 2.2; then evaluate SQLite WAL migration |

## Boundaries

This was a local, single-process, loopback baseline in one workspace. It did not measure cross-host networking, real multi-user identity policy, knowledge-base cold starts, or real-world writes. The simulation scenario uses a single slot, so there is no simulation-queue wait time to report. Per-request raw records are local generated output and are not checked in; the committed script and this document provide the repeatable method and the summary of this run.
