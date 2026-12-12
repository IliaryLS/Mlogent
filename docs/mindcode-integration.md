# Mindcode integration

[Mindcode](https://github.com/cardillan/mindcode) is a third-party compiler that translates the high-level `.mnd` language into Mindustry logic (`.mlog`). This repository does not embed it; it runs it as an **external tool**. `tools/mindcode.py` locates the JAR and JRE, runs the compiler, parses diagnostics from `stderr` into structured `{file, line, col, kind, message}` records, and the MCP layer wraps the result in the common evaluation envelope.

The compiler belongs to another project and its versions change over time. Keeping discovery and failure handling inside a thin wrapper lets the rest of the toolchain depend on one stable function signature.

## Interface

```python
import sys; sys.path.insert(0, "tools")
import mindcode

mindcode.locate()                       # {"jar","java","version","ok","notes"}
mindcode.compile_source(src, *, target="7.0", optimize=True, timeout=60, workdir=None)
mindcode.compile_file(path, **kw)       # 诊断里带调用者的路径，而不是 "<source>"
mindcode.doctor(smoke=True)             # 候选表 + 兼容性 + 真编译冒烟
```

`compile_source()` returns:

```json
{"ok": true,
 "mlog": "print \"total=15\"\nprintflush message1",
 "diagnostics": [],
 "stats": {"ast_nodes": 29, "instructions": 10, "optimized_instructions": 2,
           "timings_ms": {"parsed": 103, "compiled": 280, "optimized": 161},
           "raw": "Mindcode: 29 AST nodes, ...", "exit_code": 0, "timed_out": false},
 "tool": {"name": "mindcode", "version": "3.19.3", "jar": "...", "java": "..."},
 "elapsed_ms": 992,
 "source_sha256": "...",
 "notes": []}
```

`ok` means that code was produced and there are no error-level diagnostics; it does **not** depend on the exit code. The compiler can return a nonzero code when it cannot write output or is interrupted by an environment problem. That is different from a source-code syntax error.

CLI:

```bash
python tools/mindcode.py version
python tools/mindcode.py doctor --json
python tools/mindcode.py compile demo.mnd -o demo.mlog --target 7.0 [--no-optimize] [--json]
python tools/mindcode.py decompile demo.mlog -o draft.mnd
python tools/mlog.py extract-logic demo.msch --format mindcode --all --out-dir drafts
python tests/mindcode/run_mindcode_tests.py      # 退出码 3 = 这台机器上没有可用编译器
```

Decompilation reuses Mindcode's `dm` command. Without `-o`, the draft is written to the terminal. `extract-logic --format mindcode` also accepts a pasted blueprint code or mlog, restores label names first, then decompiles. Labels and `goto` statements in the output must be manually rewritten as loops, conditionals, and other structures before recompilation; the original source cannot be recovered.

MCP tool: `mindcode_compile` (`source` or `path`, `target`, `optimize`, `out`, `level`). Compilation failures return `failure_type="compilation_error"`, with `line` and `col` on each diagnostic. When no compiler is available, the result is `unsupported_environment`—that is not a problem with the user's source.

## Why the default is 3.19.3 instead of the latest version

**v3.21.0 deadlocks on this workstation.** Any subcommand that does real work (`cm`, `pm`) hangs indefinitely, while `--version` and `cm --help` return immediately. That can make a JAR appear healthy when it is not.

Main-thread stack from `jcmd <pid> Thread.print`, abbreviated to the relevant frames:

```
java.io.FileInputStream.readBytes
 <- java.lang.Process$PipeInputStream.read
 <- java.io.BufferedReader.readLine
 <- dev.dirs.Util.runCommands(Util.java:203)
 <- runWinCommands:233 <- getWinDirs:164
 <- ProjectDirectories.fromPath:255 <- ProjectDirectories.from:309
 <- UpdateChecker.checkForUpdates(UpdateChecker.java:26)
 <- ToolAppAction.handle(ToolAppAction.java:42)
 <- Main.handleCommandLine(Main.java:61)
```

Root cause, confirmed against the source: `Main.java:40` registers `--no-update-check` only on the **top-level parser**, while `ToolAppAction.java:41` reads `arguments.getBoolean("no-update-check")` from the **subcommand namespace**, where it is always `null`. The update check therefore runs unconditionally. It uses dev.dirs to locate the user directory; on Windows, dev.dirs runs inline C# through `powershell -NoProfile -EncodedCommand` (`Add-Type` + `SHGetKnownFolderPath`). Java reads stdout without draining stderr, so a full pipe deadlocks.

The issue persisted when `--no-update-check` was placed before or after the subcommand, when stdin was connected to NUL, when a copy of the JAR was used, and when proxy environment variables were removed. Manually running the PowerShell command returned normally in 4.7 seconds, which isolates the hang to Java's pipe handling.

The integration baseline is therefore **v3.19.3** (`out/_mindcode/mindcode-3.19.3.jar`, or a same-version JAR selected through `MINDCODE_JAR`). `doctor` performs a real compilation as a probe; that is the only way to detect the 3.21 deadlock. `--version` alone cannot detect it.

## Discovery order

JAR (the first usable candidate wins; when `MINDCODE_JAR` is set, it is the **only** candidate):

1. `$MINDCODE_JAR`
2. `out/_mindcode/mindcode-3.19.3.jar` (the repository's expected location)
3. `out/_mindcode/mindcode.jar`
4. `C:\Users\<user>\src\mindcode-dist\mindcode.jar` (upstream download)

Java (likewise, when `MINDCODE_JAVA` is set, it is the only candidate):

1. `$MINDCODE_JAVA`
2. `out/jre21/.../java.exe` (bundled with the repository; it **cannot load 3.19.3** and is skipped by the probe)
3. `out/_mindcode/jdk-25.0.5+8-jre/bin/java.exe` (the one that is actually selected)

Java 8 on `PATH` is **intentionally ignored**: Mindcode requires Java 22+, and that runtime would produce a misleading error.

**Mindcode 3.19.3 requires Java 22+** (class file 66.0). The bundled JRE 21 cannot load it and reports:

```
java.lang.UnsupportedClassVersionError: ... class file version 66.0,
this version of the Java Runtime only recognizes class file versions up to 65.0
```

`doctor` skips this incompatible combination and records it in `notes`. Having a JRE does not necessarily mean compilation will work.

## Four observed pitfalls handled by this module

| Symptom | Cause | Handling |
|---|---|---|
| Valid-looking source reports `1:1 Parse error: extraneous input '?'` | The source has a UTF-8 BOM | Write temporary source as `utf-8` (without BOM); read it as `utf-8-sig`; `source_sha256` excludes the BOM |
| Chinese diagnostics are garbled | The compiler writes using the ANSI code page (cp936), while mlog itself is UTF-8 | Decode in three steps: `utf-8` → `locale.getpreferredencoding(False)` → `utf-8 replace` |
| A timeout still returns complete stats and `exit_code=0` | On this workstation, `taskkill /F /T` returns 255 for a live process and takes 5–10 seconds | Call `proc.kill()` first (observed to work in 0.3 seconds); use `taskkill` only to clean up grandchildren, with a 2-second limit |
| Compilation "succeeds" but produces no output file | When the target directory cannot be written through `-o`, the compiler exits with code 1 but emits no error diagnostic | If there is no file and no error diagnostic, rerun with `-o -`, recover the code from stdout, and record the fallback in `notes` |

Error format (stderr, one per line):

```
D:\...\bad.mnd:1:11 Parse error: missing semicolon after '1'
D:\...\bad.mnd:2:7  Parse error: unexpected '"'
```

## Relationship to other components

- **Static checks** (`tools/mlogcheck.py`) inspect compiled mlog, not `.mnd`.
- **Simulation** (`tools/mlogsim.py`) accepts only mlog. The validation chain for Mindcode is `.mnd → compile → mlog → check → sim → assertions`.
- **Unified envelope** (`tools/mlog_eval.py`) connects these steps in one call: `mlog_validate` and `mindcode_compile` return the same `mlog-eval/v1` structure and use the same failure vocabulary.

## Not implemented yet

- Source mapping from `.mnd` to mlog has only compile-time `line/col` data; the runtime mapping from mlog lines back to `.mnd` lines has not been built.
- The knowledge base (`knowledge/`) does not yet contain Mindcode syntax articles; only this document covers the integration.
- Including `mindcode.py` in the mirror set for `tools/mlogagent.py` (skill distribution) has not been done. It depends on a 33 MB JAR, so including it in the skill distribution has little value; reconsider this if needed.
