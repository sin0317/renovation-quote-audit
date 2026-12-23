#!/usr/bin/env python3
"""Re-run the bundled 89㎡ example.

Prints exactly 6 lines on success. Writes examples/report.html.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "示例-89平半包报价单.csv"
REPORT = ROOT / "examples" / "report.html"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if not EXAMPLE.is_file():
        print(f"错误：找不到示例报价 {EXAMPLE}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="renovation-quote-audit-") as work:
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "run_audit.py"),
                str(EXAMPLE),
                "--area", "89",
                "--package", "半包",
                "--city", "深圳",
                "--brief",
                "--out", str(REPORT),
                "--workdir", work,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    output = result.stdout or ""
    sys.stdout.write(output)
    if output and not output.endswith("\n"):
        sys.stdout.write("\n")
    if result.returncode != 0 and result.stderr:
        sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
