#!/usr/bin/env python3
"""Compare 2-5 normalized renovation quotes and align their line items.

Usage:
  python3 compare_quotes.py a.json b.json c.json --out compare.json
  python3 compare_quotes.py a.json b.json --names 甲公司,乙公司
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path

MATCH_THRESHOLD = 0.62
PRICE_GAP_THRESHOLD = 0.3


def normalize(value: str) -> str:
    return re.sub(r"[\s\u3000()（）:：/\\\-_.·、,，]", "", str(value or "")).lower()


def canonical_name(value: str) -> str:
    key = normalize(value)
    for word in ["新做", "安装", "工程", "项目", "制作", "定制", "施工", "处理"]:
        key = key.replace(word, "")
    return key


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right).ratio()


def vendor_name(path: str, index: int) -> str:
    return f"报价{chr(65 + index)}"


def match_item(item: dict, groups: list[dict]) -> dict | None:
    best, best_ratio = None, 0.0
    key = canonical_name(item.get("name", ""))
    if not key:
        return None
    for group in groups:
        if not group["key"]:
            continue
        ratio = 1.0 if group["key"] == key else similarity(key, group["key"])
        if ratio > best_ratio:
            best, best_ratio = group, ratio
    if best is not None and best_ratio >= MATCH_THRESHOLD:
        return best
    return None


def build_groups(quotes: list[dict], names: list[str]) -> list[dict]:
    groups: list[dict] = []
    for vendor_index, quote in enumerate(quotes):
        name = names[vendor_index]
        used: set[int] = set()
        for item in quote.get("items", []):
            key = canonical_name(item.get("name", ""))
            if not key:
                continue
            group = None
            for candidate in groups:
                if id(candidate) in used:
                    continue
                ratio = 1.0 if candidate["key"] == key else similarity(key, candidate["key"])
                if ratio >= MATCH_THRESHOLD:
                    group = candidate
                    break
            if group is None:
                group = {"key": key, "name": item.get("name", ""), "cells": {}}
                groups.append(group)
            used.add(id(group))
            group["cells"][name] = {
                "item_id": item.get("id"),
                "unit": item.get("unit", ""),
                "qty": item.get("qty"),
                "unit_price": item.get("unit_price"),
                "amount": item.get("amount"),
            }
    return groups


def mark_flags(groups: list[dict], names: list[str]) -> list[dict]:
    rows = []
    for group in groups:
        cells = group["cells"]
        flags: list[str] = []
        for name in names:
            if name not in cells:
                flags.append(f"missing:{name}")
        units = {cells[name]["unit"] for name in names if name in cells and cells[name].get("unit")}
        if len(units) > 1:
            flags.append("unit_mismatch")
        prices = [cells[name]["unit_price"] for name in names
                  if name in cells and cells[name].get("unit_price") is not None]
        if len(units) <= 1 and len(prices) >= 2:
            low, high = min(prices), max(prices)
            if low > 0 and high / low >= 1 + PRICE_GAP_THRESHOLD:
                flags.append("price_gap")
        rows.append({
            "key": group["key"],
            "name": group["name"],
            "cells": cells,
            "flags": flags,
            "price_spread": round(max(prices) - min(prices), 2) if len(prices) >= 2 else None,
        })
    return rows


def estimate_missing(rows: list[dict], names: list[str]) -> dict:
    totals = {name: 0.0 for name in names}
    counts = {name: 0 for name in names}
    for row in rows:
        available = [cell["amount"] for cell in row["cells"].values() if cell.get("amount") is not None]
        if not available:
            continue
        reference = statistics.median(available)
        for name in names:
            if name not in row["cells"]:
                totals[name] += reference
                counts[name] += 1
    return {
        name: {"missing_amount": round(totals[name], 2), "missing_count": counts[name]}
        for name in names
    }


def compare(quotes: list[dict], names: list[str]) -> dict:
    groups = build_groups(quotes, names)
    rows = mark_flags(groups, names)
    vendors = []
    for index, quote in enumerate(quotes):
        meta = quote.get("meta", {})
        stats = quote.get("stats", {})
        vendors.append({
            "name": names[index],
            "total": meta.get("total"),
            "item_count": len(quote.get("items", [])),
            "line_total": stats.get("line_items_total"),
            "other_fees_total": stats.get("other_fees_total"),
        })
    missing = estimate_missing(rows, names)
    notes = []
    priced = [vendor for vendor in vendors if vendor.get("total") is not None]
    for vendor in vendors:
        info = missing[vendor["name"]]
        if info["missing_count"] > 0 and vendor.get("total"):
            ratio = info["missing_amount"] / vendor["total"] if vendor["total"] else 0
            if ratio >= 0.1:
                if info["missing_amount"] > vendor["total"] * 1.05:
                    notes.append(
                        f"{vendor['name']} 有 {info['missing_count']} 项未报价，按其他报价中位数估算约 "
                        f"{info['missing_amount']:.2f} 元，补全后总价很可能超过当前报价 "
                        f"{vendor['total']:.2f} 元；低价主要来自缺项。"
                    )
                else:
                    notes.append(
                        f"{vendor['name']} 有 {info['missing_count']} 项未报价，按其他报价中位数估算约 "
                        f"{info['missing_amount']:.2f} 元，占其总价的 {ratio:.0%}；低价可能来自缺项而非真便宜。"
                    )
    if priced:
        lowest = min(priced, key=lambda item: item["total"])
        highest = max(priced, key=lambda item: item["total"])
        notes.append(
            f"总价最低为 {lowest['name']}（{lowest['total']:.2f} 元），最高为 "
            f"{highest['name']}（{highest['total']:.2f} 元），差额 {highest['total'] - lowest['total']:.2f} 元。"
        )
    return {
        "vendors": vendors,
        "rows": rows,
        "missing": missing,
        "notes": notes,
        "meta": {
            "vendor_count": len(quotes),
            "matched_rows": sum(1 for row in rows if len(row["cells"]) > 1),
            "total_rows": len(rows),
            "disclaimer": "比价按项目名称相似度对齐，名称差异较大的项目可能未匹配；请结合原文核对。",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="多份装修报价横向比价")
    parser.add_argument("quotes", nargs="+", help="至少 2 份 parse_quote.py 生成的 JSON")
    parser.add_argument("--names", default="", help="逗号分隔的报价方名称，默认按 A/B/C 命名")
    parser.add_argument("--out", default="", help="输出 JSON 路径，默认打印到标准输出")
    args = parser.parse_args()

    if len(args.quotes) < 2:
        print("错误：至少需要 2 份报价单", file=sys.stderr)
        return 2

    quotes = []
    for path in args.quotes:
        try:
            quotes.append(json.loads(Path(path).read_text(encoding="utf-8")))
        except FileNotFoundError:
            print(f"错误：找不到文件 {path}", file=sys.stderr)
            return 2
        except json.JSONDecodeError as exc:
            print(f"错误：{path} 不是有效 JSON（{exc}）", file=sys.stderr)
            return 1

    names = [name.strip() for name in args.names.split(",") if name.strip()]
    if not names:
        names = [vendor_name(path, index) for index, path in enumerate(args.quotes)]
    if len(names) != len(quotes):
        print(f"错误：--names 提供 {len(names)} 个名称，但报价有 {len(quotes)} 份", file=sys.stderr)
        return 2

    result = compare(quotes, names)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"已写入 {args.out}（对齐 {result['meta']['matched_rows']}/{result['meta']['total_rows']} 项）")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())