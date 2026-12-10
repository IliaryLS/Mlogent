from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools"))
import mlogsim  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--java", required=True)
    parser.add_argument("--jar", required=True)
    args = parser.parse_args()

    source = Path(__file__).with_name("unit-death-retained-reference.mlog")
    code = source.read_text(encoding="utf-8")
    server = mlogsim.Server(args.java, args.jar, 64)
    server._core_spec = "copper:400"
    server._unit_spec = [["flare", 1]]
    server._unit_pos = (6 * 8 + 4, 4 * 8 + 4)
    try:
        server.prepare()
        result = mlogsim.run_mlog(
            server,
            "unit-death-retained-reference",
            code,
            20,
            ticks=True,
            update="all",
            power=1.0,
            processor="micro",
            preflight=False,
            setup_js=(
                "var deadCandidate = SPAWNED[0]; "
                "b.executor.unit.setconst(deadCandidate); "
                "deadCandidate.kill();"
            ),
        )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
