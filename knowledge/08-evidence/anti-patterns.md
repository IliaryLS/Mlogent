---
id: PATTERN.ANTI.001
title: Anti-pattern checklist — 20 mistakes found in real blueprints
domain: evidence
status: active
ver: [v159.3_src, v160.7_rt]
conf: E
src:
  - "mindustry-blueprint/PATTERNS.md:1900-2170"
  - "logic-corpus/_procs/*.mlog (1078 files scanned)"
  - "Mindustry-Source/core/src/mindustry/logic/LExecutor.java:761-763"
  - "Mindustry-Source/core/src/mindustry/unit/UnitComp.java:296,307,319"
data: []
depends: [PATTERN.PERF.001, PATTERN.STATE.001]
tags: [anti-patterns, bug, corpus statistics, detection methods]
tokens: 1400
---

## One line

In the corpus, 83.6% of statements are drawing commands, 67.7% of unary operations have too many operands, and 17.8% of files contain a self-jump infinite loop. These three patterns account for most bugs in real blueprints, and each can be found in bulk with a one-line regex. [src: logic-corpus/_procs/*.mlog]

## Rules / formulas

There are two counting conventions; do not mix them:

- **[Measured] This corpus scan**: `logic-corpus/_procs/*.mlog`: 1078 files, 389,341 lines, and 9,195,463 characters, counted with regular expressions on 2026-11-08.
- **[Documented] PATTERNS scan**: Section 11 of `mindustry-blueprint/PATTERNS.md`, using `tools/corpus/check_ops.py` to scan 1081 real logic blocks (pixel art excluded).

The two scans give different counts for the same phenomenon (see AP-01) because their corpus sets differ (`.mlog` decompiled text versus the statement arrays in `blocks.json`). Always state which scope a count uses.

## Numbers

| Metric | Count | Share of scan | src |
|---|---:|---|---|
| `draw` statements | 325,586 | 83.6% of 389,341 lines | logic-corpus/_procs/*.mlog |
| `@counter` references | 3,207 | In 160/1078 files (14.8%) | logic-corpus/_procs/*.mlog |
| Unary operations with too many operands | 677 | In 142/1078 files | logic-corpus/_procs/*.mlog |
| Self-jump infinite loops (`jump 0`) | 192 | In 113/1078 files | logic-corpus/_procs/*.mlog |
| `control` statements | 9,901 | — | logic-corpus/_procs/*.mlog |
| `sensor` statements | 5,685 | In 597 files | logic-corpus/_procs/*.mlog |
| `ucontrol` statements | 4,007 | In 357 files | logic-corpus/_procs/*.mlog |
| `ubind` statements | 1,561 | In 376 files | logic-corpus/_procs/*.mlog |
| `read` / `write` | 1,340 / 1,086 | In 172 / 115 files | logic-corpus/_procs/*.mlog |
| `radar` / `uradar` | 96 / 65 | In 62 / 40 files | logic-corpus/_procs/*.mlog |
| `op len` (correct distance calculation) | 20 | In 14 files only | logic-corpus/_procs/*.mlog |
| `wait` | 22 | In 13 files only | logic-corpus/_procs/*.mlog |

## Source anchors

- `LExecutor.java:761-763` — sensor/radar results refresh every 30 ticks; this is the quantitative root cause of reading stale values. [src: Mindustry-Source/core/src/mindustry/logic/LExecutor.java:761-763]
- `UnitComp.java:296` — `@controlled` always returns 1 under logic control; it cannot distinguish processors.
- `UnitComp.java:307` — fields related to `@pingX` can be NaN.

## Measurements and counterexamples

### AP-01 Unary operations with too many operands (677 occurrences / 142 files)

- **Symptom:** `op rand 1 5 0` and `op floor x 0 0` — `rand`, `floor`, `ceil`, `cos`, `sin`, `abs`, `log10`, `round`, `not`, `atan`, `sqrt`, `log`, and `tan` need only one input, but are written in the two-input form. The instruction still runs, but its semantics are easy to misread and cross-version compatibility suffers.
- **Root cause:** Copy-pasting a template based on the idea that "all `op` instructions have three operands."
- **Correct form:** Write a unary operation as `op rand 5 result` (one input + one output).
- **Detection:** `^op\s+(rand|floor|ceil|cos|sin|abs|log10|round|not|atan|sqrt|log|tan)\s+\S+\s+\S+\s+\S+\s*$`.
- **Conflicting counts:** `PATTERNS.md:1931-1945` records 567 occurrences (the 1081-logic-block scope: `rand` 199 / `floor` 88 / `ceil` 65 / `cos` 50 / `sin` 50 / `abs` 35 / `log10` 24 / `round` 24 / `not` 13 / `atan` 7 / `sqrt` 6 / `log` 5 / `tan` 1). The `.mlog` text scan in this corpus records 677. The counts do not conflict; they cover different corpora.

### AP-02 Self-jump infinite loop `jump 0 ...` (192 occurrences / 113 files)

- **Symptom:** If binding fails, `jump 0 equal @unit null` spins in place, exhausts the per-tick budget, and blocks other logic on the same processor.
- **Root cause:** Implementing "wait" as a spin loop, even though mlog has no yield semantics for a spin (`wait` is what yields).
- **Correct form:** Add a retry limit and return to an idle state when it is exceeded, or use `wait` to yield.
- **Detection:** `^jump\s+0\s` (self-jump) + check whether a try counter exists.

### AP-03 `@counter` magic dispatch (3,207 occurrences / 160 files)

- **Symptom:** `op add @counter @counter state` followed by equal-length branches makes every slot misalign when one instruction is inserted; the pattern also has no comments.
- **Root cause:** Pursuing O(1) dispatch at the cost of maintainability.
- **Correct form:** For up to 20 states, use a jump chain (form A in `PATTERN.STATE.001`). If magic dispatch is necessary, write the stride as a constant and add a comment.
- **Detection:** `@counter` followed by a sequence of `jump <constant>` instructions; check that all branch bodies have the same length.

### AP-04 Full scan every tick (count not measured)

- **Symptom:** A 2-ipt micro scans 100 turrets every tick, taking 50 ticks per round and slowing their firing rate. [src: Mindustry-Source/core/src/mindustry/content/Blocks.java:6846-6869; 100 turrets is the example input]
- **Root cause:** Treating "refresh every frame" as a correctness requirement.
- **Correct form:** Rotate through targets (one per tick). The comparison set has 95 logic blocks in this corpus that already use rotation (`PATTERNS.md:496-517`).
- **Detection:** Check whether the `getlink`/`control` loop body uses `@links` modulo arithmetic.

### AP-05 False distance from `dx + dy` (count not measured)

- **Symptom:** Using `op add d dx dy` as a distance makes firing start too early or miss at an angle.
- **Root cause:** Not knowing about `op len`.
- **Correct form:** `op len d dx dy`. The corpus has only 20 `op len` occurrences in 14 files, compared with 5,685 `sensor` occurrences; distance calculation is severely underused.
- **Detection:** The two source variables of `op add` contain `dx`/`dy` and the result variable contains `dist`/`range`.

### AP-06 Misusing `@controlled` (count not measured)

- **Symptom:** Using `@controlled` to identify the controller always returns 1 under logic control.
- **Root cause:** Not knowing that `UnitComp.java:296` only has four states: 0/1/2/3.
- **Correct form:** Compare `@controller` with `@this`.
- **Detection:** `sensor .* @controlled` followed by `jump equal ... 1`.

### AP-07 Comparing `null` with 0 (count not measured)

- **Symptom:** Using `jump equal target 0` as a null check never succeeds.
- **Root cause:** `equal` treats `null` and 0 as unequal (`PATTERNS.md:2082-2098`).
- **Correct form:** Explicitly use `equal target null`.
- **Detection:** Look for the number 0 in a null check.

### AP-08 Redrawing the entire display (325,586 `draw` statements)

- **Symptom:** Drawing every pixel every frame takes about 2.73 s per frame for a full 64×64 image (4,096 statements) on a hyper processor.
- **Root cause:** Treating a display as a frame buffer instead of outputting color blocks.
- **Correct form:** Batch-draw color blocks (`PATTERN.DATA.001`). The data layer shows 18 pixel-art blueprints using about 1.4 million statements (`PATTERNS.md:1774`); the single file `intel corei3.msch` has 126,759 `draw` statements (`PATTERNS.md:1786`).
- **Detection:** Look for repeated `draw rect .* 1 1` statements.

### AP-09 Treating the radar cache as live (96 `radar` + 65 `uradar`)

- **Symptom:** A turret continues firing at a dead target, or a target change within 0.5 s is detected late.
- **Root cause:** Radar results are recomputed only every 30 ticks (`LExecutor.java:761-763`); they are not a fresh scan each tick.
- **Correct form:** Check for `null` and whether the target is dead before each use.
- **Detection:** The code block has no `jump .* null` after `radar`.

### AP-10 `uradar` does not refresh control, causing loss of control (`uradar` occurs 65 times)

- **Symptom:** After 10 s of logic control, the unit returns to AI control.
- **Root cause:** `uradar` does not refresh `controlTimer` (`LogicAI.java:18` = 600 frames).
- **Correct form:** Add a `ucontrol` action that refreshes control inside the loop, or periodically bind again.
- **Detection:** There is no `ucontrol` outside the branch containing `uradar`.

### AP-11 Storing object references in memory cells (`read` 1,340 / `write` 1,086)

- **Symptom:** Processor A writes a unit reference to a cell, and processor B reads the wrong value.
- **Root cause:** Memory cells reliably hold numeric values only; reference semantics are not guaranteed across processors.
- **Correct form:** `write 引用 proc \"变量名\"` (variable space).
- **Detection:** The source variable for `write` comes from a result such as `ubind`/`sensor @unit` and the target address is numeric.

### AP-12 Multiple writers overwrite each other (count not measured)

- **Symptom:** A blackboard cell changes unpredictably or occasionally stalls.
- **Root cause:** Two processors write the same cell, so the reader cannot tell which one owns its value.
- **Correct form:** One writer per cell + a writer ID column.
- **Detection:** List every numeric address used by `write` and find duplicates.

### AP-13 Reversing the `order` parameter (96 `radar` occurrences)

- **Symptom:** Targeting always selects the farthest target.
- **Root cause:** `order` 1 means nearest; 0 means farthest.
- **Correct form:** Use 1 to select the nearest target.
- **Detection:** If `radar ... distance <source> 0 <out>` is immediately followed by `op len` for a range check, failure rates are likely high.

### AP-14 Falling through a label (count not measured)

- **Symptom:** After a jump, behavior is random; execution actually jumps back to the start.
- **Root cause:** The label is on the last line and its line number equals the statement count, so an out-of-range `@counter` resets to 0.
- **Correct form:** Put at least one instruction after each label; end each branch with `end`.
- **Detection:** The last nonempty line in the file is `name:`.

### AP-15 Relative jump offsets (count not measured)

- **Symptom:** Inserting one line misaligns the entire jump table.
- **Root cause:** Using `jump` with relative offsets instead of labels.
- **Correct form:** Preserve labels when exporting again (the two-pass `LParser` resolves them); change source code rather than changing numeric offsets.
- **Detection:** Many `jump <small number>` instructions appear without comments.

### AP-16 Unbounded retries (count not measured)

- **Symptom:** If no unit can be bound, execution remains forever in the rebind branch.
- **Root cause:** Retries have no exit condition.
- **Correct form:** After `try <= 3`, return to idle (the correct form in `PATTERNS.md:777-804`).
- **Detection:** The try counter before `ubind` has no `greaterThan` limit.

### AP-17 Treating `wait` as a delay that restores the budget (`wait` occurs only 22 times)

- **Symptom:** Expecting `wait` only to delay; in reality, the remaining budget for the current tick is discarded.
- **Root cause:** `wait` takes the yield branch, so the accumulator is not replenished (`LogicBlock.java:560-580`).
- **Correct form:** Throttle with an `@second`/`@time` gate (`PATTERN.PERF.001`).
- **Detection:** Frequent `wait` statements suggest the author is using delays to patch timing.

### AP-18 Display coordinates out of range (count not measured)

- **Symptom:** Pixels on the right/bottom do not appear.
- **Root cause:** `displaySize = 64` (tileable 32), while coordinates are calculated as 65 or 128.
- **Correct form:** Read the actual dimensions with `sensor w display1 @displayWidth`.
- **Detection:** Look for constant `draw` coordinates greater than or equal to 64.

### AP-19 `@pingX` returns NaN (count not measured)

- **Symptom:** Network latency display/calculations all become NaN; all later comparisons are false.
- **Root cause:** Fields related to `UnitComp.java:307` can be NaN outside a network session; comparisons with NaN are always false.
- **Correct form:** First use `op not` or compare the value with itself using `equal v v` (NaN != NaN).
- **Detection:** The `@ping` property family is used without a self-comparison check.

### AP-20 Redundant arguments and dead code (count not measured)

- **Symptom:** `draw clear r g b 0 0 0` is followed by a branch that can never execute.
- **Root cause:** Copying from another blueprint and changing only one part.
- **Correct form:** Standardize argument tables and use one entry point; use `end` to stop explicitly.
- **Detection:** Count how many distinct argument-vector forms for the same instruction appear in the corpus (`PATTERNS.md:2151-2157` lists these as frequent noise).

## Common misconceptions

1. "Bugs are all intermittent." No. AP-01/02/03 are deterministic errors detectable statically, and account for most of the corpus.
2. "Corpus statistics can be used as the total bug count." No. The two scopes (`.mlog` text 677 vs `blocks.json` 567) differ by 110; every count needs its scan scope.
3. "Many `draw` statements mean the blueprint is complex." Not necessarily: pixel-art blueprints account for 83.6% of `draw`; exclude `is_art` before counting logic.

## Related

- `PATTERN.PERF.001` — Performance and robustness
- `PATTERN.STATE.001` — State machines
- `idioms.json` — 30 correct-pattern comparisons
