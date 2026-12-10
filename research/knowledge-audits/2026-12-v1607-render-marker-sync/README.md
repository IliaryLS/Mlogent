# Mlogent independent knowledge audit — v160.7

**Status:** research evidence only; not promoted to `knowledge/` and not an engine or MCP change.
**Related:** #31, #37, #40, #41, #53; read-only review of PRs #44, #46, #48–#52.
**Selected areas:** display command encoding/queueing, marker lifecycle/text buffer consumption, multiplayer processor execution and `sync` RPC.

## Result summary

| ID | Proposition | Result | Evidence obtained |
|---|---|---|---|
| KVA-001 | Display command fields, color units, stroke argument, queue transfer and headless behavior | **REFUTED** two M05 statements; **SOURCE_SUPPORTED** queue rules; **VERIFIED** headless buffer behavior for the tested micro-processor condition | Fixed v159.3/v160.7 source, Arc source, v160.7 real LExecutor run; no client pixels |
| KVA-002 | Marker ID replacement/removal and target-type-dependent `flushText` behavior | **VERIFIED** for tested v160.7 world-processor cases; default no-op on other marker subclasses is **SOURCE_SUPPORTED**; save/transfer and client visuals remain **SOURCE_SUPPORTED / BLOCKED** | Fixed v160.7 source and real LExecutor state probes; marker PNG is only **APPROXIMATE** |
| KVA-003 | World-processor execution side and `sync` delivery semantics | **REFUTED** the blanket “server-only” note; corrected `sync` path is **SOURCE_SUPPORTED**; live multiplayer outcome **BLOCKED** | Fixed v160.7 source call chain; no real multiplayer client run |

No status below means “all versions” or “all runtime conditions.” `SOURCE_SUPPORTED` is not presented as runtime, network, or visual proof.

Detailed records: [KVA-001](KVA-001-render-encoding-and-queues.md), [KVA-002](KVA-002-marker-lifecycle-and-text-buffer.md), and [KVA-003](KVA-003-local-world-processors-and-sync-rpc.md).

## Repository and source provenance

| Input | Fixed identity |
|---|---|
| Mlogent research base | `research/experimental-kb` at `28e85027b639d4ec5f689521d6389bce012ebbe3` |
| Mlogent formal knowledge version note | `knowledge/VERSION.md`: current numeric baseline `v160.7_rt`; semantic source tree `v159.3_src` at `58118440b981e4f96f75491ba776ca19e6c7ff18` |
| Mindustry v160.7 source | tag `v160.7`, commit `17012d61d9e4c3cbd9820d87e81c24495486ac53` |
| Official v160.7 server runtime | `server-release.jar`, SHA-256 `f7b899a4038b95b14a824d5f8993984f79d73baa3254c385b6538327f9c0befd` |
| Arc source used by Mindustry v160.7 | commit `7445105cd2683daf5b9ac7033ebb07265d3e814d`; `Color.java` SHA-256 `58c8c1cc91ca0d90e20d32ecdde99887f3153daf5d2fc4df08944b0a8c824a26` |
| Arc dependency recorded by v159.3 | `archash=c039e0f325`; its `Color.toFloatBits(int, int, int, int)` overload also documents 0–255 channels and packs the integer components directly |
| MDTlink research baseline | `c1ff0f52fdead465636e216260b56bd9c6fdd4d9` |

The user workspace checkout at `/workspace/Mlogent` was on `codex/issue-12-modelscope-playground`, commit `54f8d2ae204a84946a589231ed1b2adfe8dbe2fb`, 23 commits behind its recorded `origin/main`. To avoid that stale checkout and all open PR branches, this audit uses a separate clone from the current research base. The experimental branch was at the same commit as the research base when this work began.

At audit time Issues #31, #37, #39, #40, #41 and #53 were open. PRs #44, #46, #48, #49, #50, #51 and #52 were open Drafts based on `research/experimental-kb`. Their Windows, Ubuntu gates and MCP SDK v2 spike checks were passing when queried. None of those branches was changed.

## Reproduction artifacts

- `probes/headless-draw.mlog` and `results/headless-draw-v160.7.json`
- `probes/marker-lifecycle.mlog` and `results/marker-lifecycle-v160.7.json`
- `probes/marker-text-consumers.mlog` and `results/marker-text-consumers-v160.7.json`
- `probes/draw-color-stroke.mlog` is a future graphical-client input; it was **not** treated as a successful visual test.
- `probes/verify-runtime.py` reruns and asserts the dynamic probes for KVA-001, KVA-002, and KVA-004–007. KVA-003 is source-only; visual, multiplayer, persistence, and AI-rule behavior are explicitly outside this runtime gate.

Runtime command (Linux cloud; exact jar and Java are supplied explicitly):

```sh
MLOGSIM_JAR=/tmp/mlogent-audit-v1607/server-release.jar \
MLOGSIM_JAVA=/usr/bin/java \
MLOG_SIM_BASEDIR=/tmp/mlogent-audit-v1607/sim \
python tools/mlogsim.py --java /usr/bin/java \
  --jar /tmp/mlogent-audit-v1607/server-release.jar \
  --ticks 5 --json probes/headless-draw.mlog
```

The marker run uses the same command with `--ticks 15 --marker-preview /tmp/marker.png probes/marker-lifecycle.mlog`. The JSON marker records are read from the live v160.7 `GameState.markers` objects. `marker_preview.py` paints a separate AWT approximation; its `preview` field and PNG do **not** establish Arc font, glyph, color, scaling, or client-pixel parity.

Run the research-only assertion gate from the repository root (it creates isolated temporary Mlogsim workspaces and reruns each included probe):

```sh
python research/knowledge-audits/2026-12-v1607-render-marker-sync/probes/verify-runtime.py \
  --java /usr/bin/java --jar /tmp/mlogent-audit-v1607/server-release.jar
```

The gate checks the exact headless `micro-processor` fixture, marker replacement and buffer-consumption outcomes, unit coordinate/speed distinctions, retained unit references, `ubind` rotation, and fractional unit flags. It does not turn source analysis into runtime evidence or claim visual/network verification.

Fixture hashes:

| Artifact | SHA-256 |
|---|---|
| `probes/headless-draw.mlog` | `f1a5f393be742b75f78d9e8a58aa041fdf1f24c734ac4f19878096990cc3acd1` |
| `probes/marker-lifecycle.mlog` | `0c8cdd7e512cef718f353ca4262137befc864c4b666eec4e7a382da4f3f4d9b5` |
| `probes/marker-text-consumers.mlog` | `a4c2d72c7b361dde82cad22e3ad2912a81bb00cec40442049de9f5087b0b4f64` |
| `probes/verify-runtime.py` | `eba69516e7f9ebf1fca02fa43a7c1d64f237c6ed6e6d11ff4ee6e0d34c34ca9f` |
| `probes/draw-color-stroke.mlog` (graphical follow-up; not run) | `e2590f338c0f43027706effaa3824bae4d60352d628ea726de67665bdee660b7` |
| `results/headless-draw-v160.7.json` | `2c0aeaa030fb59b6fa2f12d790409367d004c92721fb95eb0c0af1f7f6f6d78e` |
| `results/marker-lifecycle-v160.7.json` | `df22f189b9c18b4a2d47d77371aea3d42f65ee4c35c5be92dccb6ef2e7c380b3` |
| `results/marker-text-consumers-v160.7.json` | `5edf095ea05a3ef9bcc6498eafdad2d1ba39fe74b68305c6d0f9ab3dcff76298` |

## Evidence gaps kept open

- No graphical Mindustry client was run. This chat did not expose the desktop-control tool; the shell had no `DISPLAY` and no `Xvfb`. The server-side AWT marker preview is approximate only.
- No Host + two-client network run was performed. Therefore no claim is made about client-to-client business-state agreement, marker/display recovery for late join or reconnect, network freshness, or rendered-pixel parity.
- Draw queue saturation/partial acceptance, real framebuffer dimensions, `draw image` source initialization, font/Unicode/rich-text rendering, and display queue presentation were traced in source only or not selected; they are not reported as dynamic visual results.
- Marker serialization was inspected in source, but save/load and world-transfer behavior was not executed.
- No edits were made to formal `knowledge/`, `main`, original blueprints, open PR branches, MDTlink, or public MCP APIs.

## Follow-up: unit semantics

A second evidence bundle was added in [2026-12-v1607-unit-semantics](../2026-12-v1607-unit-semantics/README.md). It audits unit coordinate/rate units, retained @unit references after unbind and death, per-executor ubind round-robin behavior, and numeric unit-flag collisions with RTS/prebuild AI. It adds v160.7 source and real-LExecutor runtime probes. No multiplayer unit-control result is claimed.
