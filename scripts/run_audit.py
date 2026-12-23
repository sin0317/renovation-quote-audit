#!/usr/bin/env python3
"""One-shot pipeline: parse -> audit -> compare -> report.

Usage:
  python3 scripts/run_audit.py quote.csv --area 89 --package 半包 --city 杭州
  python3 scripts/run_audit.py quote.csv --area 89 --package 半包 --brief
  python3 scripts/run_audit.py a.csv b.csv --area 89 --package 全包 --names 甲公司,乙公司 --out report.html
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from render_report import brief_lines, configure_stdio  # noqa: E402

DEFAULT_VENDOR_NAMES = ["甲公司", "乙公司", "丙公司", "丁公司", "戊公司"]


def call(script: str, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "未知错误"
        raise RuntimeError(f"{script} 执行失败：{detail}")
    return result.stdout.strip()


def build_parse_args(path: Path, area: float | None, city: str, package_type: str, dest: Path) -> list[str]:
    args = [str(path), "--out", str(dest)]
    if area is not None:
        args += ["--area", str(area)]
    if city:
        args += ["--city", city]
    if package_type:
        args += ["--package", package_type]
    return args


def decide_format(out: Path, explicit: str) -> str:
    if explicit:
        return explicit
    if out.suffix.lower() == ".md":
        return "md"
    return "html"


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="装修报价单一键审核：解析 → 审核 → 比价 → 报告")
    parser.add_argument("inputs", nargs="+", help="1–5 份报价单文件")
    parser.add_argument("--area", type=float, default=None, help="建筑面积（㎡）")
    parser.add_argument("--city", default="", help="城市，只标注，不作为价格基准")
    parser.add_argument("--package", default="", help="半包/全包/局部改造/全屋定制")
    parser.add_argument("--names", default="", help="逗号分隔的报价方名称")
    parser.add_argument("--title", default="装修报价单避坑报告")
    parser.add_argument("--out", default="", help="报告输出路径，默认 report.html")
    parser.add_argument("--format", choices=["html", "md"], default="", help="报告格式，默认按输出后缀；无后缀时用 html")
    parser.add_argument("--brief", action="store_true", help="标准输出只打 6 行：健康度、问题数量、3 个问题、争议金额口径")
    parser.add_argument("--workdir", default="", help="中间 JSON 目录，默认在首份报价同目录下创建 quote-audit-output")
    args = parser.parse_args()

    if len(args.inputs) > 5:
        print("错误：一次最多比较 5 份报价，请分批处理。", file=sys.stderr)
        return 2

    paths = [Path(item).expanduser() for item in args.inputs]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        print(f"错误：找不到文件 {', '.join(missing)}", file=sys.stderr)
        return 2

    workdir = Path(args.workdir) if args.workdir else paths[0].resolve().parent / "quote-audit-output"
    workdir.mkdir(parents=True, exist_ok=True)
    report_path = Path(args.out) if args.out else workdir / "report.html"
    report_format = decide_format(report_path, args.format)
    if report_path.suffix.lower() not in {".html", ".md"}:
        report_path = report_path.with_suffix(".html" if report_format == "html" else ".md")

    try:
        parsed: list[Path] = []
        for index, path in enumerate(paths, 1):
            dest = workdir / f"quote_{index}.json"
            call("parse_quote.py", *build_parse_args(path, args.area, args.city, args.package, dest))
            meta = json.loads(dest.read_text(encoding="utf-8"))["meta"]
            if meta.get("parse_confidence") == "none":
                print(f"错误：{path.name} 未能解析出明细行，请先整理成标准表格。", file=sys.stderr)
                return 1
            parsed.append(dest)

        audit_path = workdir / "audit_1.json"
        call("audit_quote.py", str(parsed[0]), "--package", args.package, "--out", str(audit_path))

        compare_path = None
        if len(parsed) >= 2:
            compare_path = workdir / "compare.json"
            names = [name.strip() for name in args.names.split(",") if name.strip()]
            if not names:
                names = DEFAULT_VENDOR_NAMES[: len(parsed)]
            if len(names) != len(parsed):
                print(f"错误：--names 提供 {len(names)} 个名称，但报价有 {len(parsed)} 份。", file=sys.stderr)
                return 2
            compare_args = [str(path) for path in parsed] + ["--names", ",".join(names), "--out", str(compare_path)]
            call("compare_quotes.py", *compare_args)

        render_args = [
            "--quote", str(parsed[0]),
            "--audit", str(audit_path),
            "--title", args.title,
            "--format", report_format,
            "--out", str(report_path),
        ]
        if compare_path:
            render_args += ["--compare", str(compare_path)]
        call("render_report.py", *render_args)

        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if args.brief:
            print("\n".join(brief_lines(audit)))
            return 0
        summary = audit["summary"]
        print(f"报告：{report_path}")
        print(f"健康度：{summary['score']}/100（{summary['level']}）")
        print(f"问题：P0 {summary['counts']['P0']} / P1 {summary['counts']['P1']} / P2 {summary['counts']['P2']}")
        if len(parsed) >= 2:
            compare = json.loads(compare_path.read_text(encoding="utf-8"))
            print(f"比价：对齐 {compare['meta']['matched_rows']}/{compare['meta']['total_rows']} 项")
        return 0
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())