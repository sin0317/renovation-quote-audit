#!/usr/bin/env python3
"""Parse a renovation quote table into normalized JSON.

Supported input: .csv, .tsv, .xls, .xlsx, .xlsm, .md, .txt, or stdin ("-").
.xls is the old Excel format and needs xlrd. .xlsx is read directly.

Usage:
  python3 parse_quote.py quote.csv --area 89 --city 杭州 --package 半包 --out quote.json
  python3 parse_quote.py quote.md --area 120 --package 全包
  cat quote.txt | python3 parse_quote.py - --area 89
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

COLUMN_ALIASES = {
    "seq": ["序号", "编号", "no", "no.", "序"],
    "category": ["分类", "类别", "工程项目", "分部", "分部工程", "章节", "区域", "空间"],
    "name": [
        "项目名称", "项目", "名称", "施工项目", "工序", "内容", "项目内容",
        "材料及工艺", "施工内容", "工程内容", "清单名称", "子项",
    ],
    "unit": ["单位", "计量单位", "单位（元）", "单位(元)"],
    "qty": ["数量", "工程量", "数量（㎡）", "数量(㎡)", "工程量（㎡）", "工程量(㎡)"],
    "price": ["单价", "综合单价", "材料单价", "人工单价", "单价（元）", "单价(元)"],
    "amount": [
        "合价", "金额", "小计", "总价", "合计", "合计金额", "金额（元）", "金额(元)",
        "合价（元）", "合价(元)", "小计（元）", "小计(元)",
    ],
    "spec": ["工艺", "说明", "备注", "材料说明", "工艺说明", "品牌", "规格", "施工工艺", "材料品牌"],
}

ALIAS_TO_FIELD: dict[str, str] = {}
for _field, _aliases in COLUMN_ALIASES.items():
    for _alias in _aliases:
        ALIAS_TO_FIELD[re.sub(r"[\s\u3000()（）:：/\\\-_.·]", "", _alias).lower()] = _field

SUMMARY_TOTAL_KEYWORDS = ["合计", "总计", "总价", "总金额", "报价合计", "工程总价"]
SUMMARY_DISCOUNT_KEYWORDS = ["优惠", "折扣", "减免", "让利"]
OTHER_FEE_KEYWORDS = [
    "管理费", "工程管理费", "设计费", "税金", "税费", "垃圾清运", "垃圾搬运",
    "垃圾外运", "成品保护", "材料搬运", "搬运费", "远程费", "远程施工费",
    "清洁费", "保洁费", "开荒保洁", "措施费", "配合费", "上楼费",
]
FUZZY_WORDS = [
    "优质", "高档", "高级", "进口", "一线品牌", "知名品牌", "同档次", "同等品牌",
    "按实结算", "按实际", "以实际发生", "暂估", "另计", "据实", "现场确定",
]

UNIT_PATTERN = re.compile(
    r"(平方米|平米|㎡|m²|m2|延米|厘米|cm|毫米|mm|米|m|项|套|个|樘|扇|张|桶|卷|处|位|次|组|台|件|块|根)",
    re.IGNORECASE,
)
NUMBER_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")


def normalize_key(value: object) -> str:
    return re.sub(r"[\s\u3000()（）:：/\\\-_.·、,，]", "", str(value or "")).lower()


def to_number(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in {"", "-", "—", "/", "\\", "无", "none", "null", "n/a"}:
        return None
    text = text.replace(",", "").replace("，", "").replace("¥", "").replace("￥", "")
    match = NUMBER_PATTERN.search(text)
    if not match:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


def clean_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def detect_unit(*values: object) -> str:
    for value in values:
        text = clean_text(value)
        if not text:
            continue
        match = UNIT_PATTERN.search(text)
        if match:
            return match.group(1)
    return ""


def split_line(line: str, delimiter: str | None) -> list[str]:
    if delimiter:
        return [cell.strip() for cell in next(csv.reader([line], delimiter=delimiter))]
    stripped = line.strip().strip("|").strip()
    if "|" in stripped:
        return [cell.strip() for cell in stripped.split("|")]
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")]
    if re.search(r"\s{2,}", stripped):
        return [cell.strip() for cell in re.split(r"\s{2,}", stripped)]
    return [stripped]


def is_markdown_separator(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells if cell)


def load_text(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_delimiter(text: str) -> str | None:
    lines = [line for line in text.splitlines() if line.strip()]
    sample = "\n".join(lines)[:4000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        return dialect.delimiter
    except csv.Error:
        pass
    # A title row can have no delimiter at all. Look for a delimiter that
    # repeats across several lines instead of trusting the first line.
    for delimiter in ("\t", ",", ";"):
        if sum(1 for line in lines[:20] if line.count(delimiter) >= 2) >= 2:
            return delimiter
    return None


def map_header(cells: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for index, cell in enumerate(cells):
        key = normalize_key(cell)
        if not key:
            continue
        if key in ALIAS_TO_FIELD:
            mapping[index] = ALIAS_TO_FIELD[key]
            continue
        best_field, best_len = None, 0
        for alias, field in ALIAS_TO_FIELD.items():
            if len(alias) >= 2 and alias in key and len(alias) > best_len:
                best_field, best_len = field, len(alias)
        if best_field:
            mapping[index] = best_field
    return mapping


def heuristic_mapping(row: list[str]) -> dict[int, str]:
    cells = list(row)
    if cells and normalize_key(cells[0]) in {"序号", "no", "编号"}:
        cells = cells[1:]
        offset = 1
    else:
        offset = 0
    width = len(cells)
    mapping: dict[int, str] = {}
    if width >= 6:
        order = ["name", "unit", "qty", "price", "amount", "spec"]
    elif width == 5:
        order = ["name", "unit", "qty", "price", "amount"]
    elif width == 4:
        order = ["name", "qty", "price", "amount"]
    elif width == 3:
        order = ["name", "unit", "amount"]
    else:
        return mapping
    for index, field in enumerate(order):
        if index + offset < len(row):
            mapping[index + offset] = field
    return mapping


def is_summary_row(name: str) -> bool:
    key = normalize_key(name)
    return any(word in key for word in SUMMARY_TOTAL_KEYWORDS + SUMMARY_DISCOUNT_KEYWORDS)


def is_other_fee_row(name: str) -> bool:
    key = normalize_key(name)
    return any(word in key for word in OTHER_FEE_KEYWORDS)


def build_item(row: list[str], mapping: dict[int, str], current_category: str, index: int) -> dict:
    fields: dict[str, str] = {}
    for column, field in mapping.items():
        if field in fields or column >= len(row):
            continue
        fields[field] = clean_text(row[column])
    name = fields.get("name", "")
    unit = fields.get("unit", "")
    if not unit:
        unit = detect_unit(fields.get("spec", ""), name)
    qty = to_number(fields.get("qty"))
    price = to_number(fields.get("price"))
    amount = to_number(fields.get("amount"))
    derived = False
    if amount is None and qty is not None and price is not None:
        amount = round(qty * price, 2)
        derived = True
    return {
        "id": f"Q{index:03d}",
        "category": fields.get("category") or current_category,
        "name": name,
        "unit": unit,
        "qty": qty,
        "unit_price": price,
        "amount": amount,
        "spec": fields.get("spec", ""),
        "raw": " | ".join(clean_text(cell) for cell in row if clean_text(cell)),
        "derived_amount": derived,
    }


def excel_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.10f}".rstrip("0").rstrip(".")
    return clean_text(value)


def trim_row(row: list[str]) -> list[str]:
    cells = list(row)
    while cells and not cells[-1]:
        cells.pop()
    return cells


def rows_to_csv(rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        cells = trim_row(row)
        if any(cells):
            writer.writerow(cells)
    return buffer.getvalue()


def column_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + ord(char.upper()) - 64
    return index - 1


def xlsx_sheets_stdlib(path: Path) -> list[list[list[str]]]:
    import zipfile
    from xml.etree import ElementTree as ET

    main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    pkg = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with zipfile.ZipFile(path) as book:
        names = set(book.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            for item in root.findall(f"{main}si"):
                shared.append("".join(node.text or "" for node in item.iter(f"{main}t")))
        sheet_paths = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            workbook = ET.fromstring(book.read("xl/workbook.xml"))
            rels = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
            targets = {node.get("Id"): node.get("Target") for node in rels.findall(f"{pkg}Relationship")}
            for sheet in workbook.findall(f"{main}sheets/{main}sheet"):
                target = targets.get(sheet.get(f"{rel}id"), "")
                if not target:
                    continue
                target = target.lstrip("/")
                if not target.startswith("xl/"):
                    target = "xl/" + target
                sheet_paths.append(target)
        if not sheet_paths:
            sheet_paths = ["xl/worksheets/sheet1.xml"]
        sheets: list[list[list[str]]] = []
        for sheet_path in sheet_paths:
            if sheet_path not in names:
                continue
            root = ET.fromstring(book.read(sheet_path))
            rows: list[list[str]] = []
            for row in root.findall(f"{main}sheetData/{main}row"):
                values: dict[int, str] = {}
                for cell in row.findall(f"{main}c"):
                    ref = cell.get("r") or ""
                    match = re.match(r"[A-Z]+", ref)
                    index = column_index(match.group()) if match else len(values)
                    kind = cell.get("t")
                    value_node = cell.find(f"{main}v")
                    if kind == "s" and value_node is not None and value_node.text:
                        pointer = int(value_node.text)
                        text = shared[pointer] if pointer < len(shared) else ""
                    elif kind == "inlineStr":
                        text = "".join(node.text or "" for node in cell.iter(f"{main}t"))
                    elif value_node is not None and value_node.text:
                        text = excel_text(to_number(value_node.text) if re.fullmatch(r"-?\d+(?:\.\d+)?", value_node.text) else value_node.text)
                    else:
                        text = ""
                    values[index] = text
                if values:
                    width = max(values) + 1
                    rows.append([values.get(i, "") for i in range(width)])
            sheets.append(rows)
    return sheets


def xlsx_sheets(path: Path) -> list[list[list[str]]]:
    try:
        import openpyxl
    except ImportError:
        return xlsx_sheets_stdlib(path)
    book = openpyxl.load_workbook(path, data_only=False, read_only=True)
    sheets: list[list[list[str]]] = []
    try:
        for sheet in book.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                rows.append([excel_text(value) for value in row])
            sheets.append(rows)
    finally:
        book.close()
    return sheets


def xls_sheets(path: Path) -> list[list[list[str]]]:
    try:
        import xlrd
    except ImportError as exc:
        raise RuntimeError("旧版 .xls 需要 xlrd。请另存为 .xlsx，或执行 pip install xlrd。") from exc
    book = xlrd.open_workbook(str(path))
    sheets: list[list[list[str]]] = []
    for sheet in book.sheets():
        rows = []
        for row_index in range(sheet.nrows):
            rows.append([excel_text(sheet.cell_value(row_index, col)) for col in range(sheet.ncols)])
        sheets.append(rows)
    return sheets


def load_excel_csv(path: Path) -> str:
    signature = path.read_bytes()[:8]
    if signature.startswith(b"PK"):
        sheets = xlsx_sheets(path)
    elif signature.startswith(b"\xd0\xcf\x11\xe0"):
        sheets = xls_sheets(path)
    else:
        raise RuntimeError("文件扩展名是 Excel，但内容不是 xls 或 xlsx。")
    best: list[list[str]] | None = None
    best_score = -1
    for rows in sheets:
        for row in rows[:20]:
            score = len(set(map_header([excel_text(cell) for cell in row]).values()))
            if score > best_score:
                best, best_score = rows, score
    if best is None:
        best = sheets[0] if sheets else []
    return rows_to_csv(best)


def parse_quote(path: str, area: float | None = None, city: str = "", package_type: str = "", total: float | None = None) -> dict:
    suffix = "" if path == "-" else Path(path).suffix.lower()
    if suffix in {".xls", ".xlsx", ".xlsm"}:
        text = load_excel_csv(Path(path))
    else:
        text = load_text(path)
    delimiter = detect_delimiter(text)
    lines = [line for line in text.splitlines() if line.strip()]
    warnings: list[str] = []

    rows: list[list[str]] = []
    for line in lines:
        cells = split_line(line, delimiter)
        if is_markdown_separator(cells):
            continue
        rows.append(cells)

    header_index = -1
    mapping: dict[int, str] = {}
    for index, row in enumerate(rows[:15]):
        candidate = map_header(row)
        if len({field for field in candidate.values()}) >= 3:
            header_index, mapping = index, candidate
            break

    parse_mode = "header"
    confidence = "high"
    if header_index < 0:
        parse_mode = "heuristic"
        confidence = "low"
        start = rows[0] if rows else []
        mapping = heuristic_mapping(start)
        header_index = -1 if mapping else 0
        if mapping:
            header_index = -1
        warnings.append("未识别到标准表头，已按列位置推断字段，建议人工核对解析结果。")

    items: list[dict] = []
    other_fees: list[dict] = []
    summary_total: float | None = None
    discount_total: float = 0.0
    current_category = ""
    item_index = 1

    for row in rows[header_index + 1:]:
        if not any(clean_text(cell) for cell in row):
            continue
        fields: dict[str, str] = {}
        for column, field in mapping.items():
            if column < len(row) and field not in fields:
                fields[field] = clean_text(row[column])
        name = fields.get("name", "")
        qty = to_number(fields.get("qty"))
        price = to_number(fields.get("price"))
        amount = to_number(fields.get("amount"))

        if fields.get("category"):
            current_category = fields["category"]

        if not name:
            if amount is not None:
                other_fees.append({"name": "未命名费用", "amount": amount, "raw": " | ".join(row)})
            continue

        if is_summary_row(name):
            if any(word in normalize_key(name) for word in SUMMARY_DISCOUNT_KEYWORDS):
                if amount is not None:
                    discount_total += abs(amount)
            elif amount is not None:
                summary_total = amount
            continue

        if is_other_fee_row(name):
            if amount is not None:
                other_fees.append({"name": name, "amount": amount, "raw": " | ".join(row)})
            continue

        if qty is None and price is None and amount is None:
            current_category = re.sub(r"^[一二三四五六七八九十]+[、.．]|^\d+[、.．]", "", name).strip()
            continue

        item = build_item(row, mapping, current_category, item_index)
        if not item["name"]:
            continue
        items.append(item)
        item_index += 1

    if not items:
        parse_mode = "needs_manual_structuring"
        confidence = "none"
        warnings.append("未能从文件中解析出报价明细行，请提供表头清晰的 CSV/Markdown 表格，或由模型先整理为表格。")

    line_items_total = round(sum(item["amount"] or 0 for item in items), 2)
    fees_total = round(sum(fee["amount"] for fee in other_fees), 2)
    computed_total = round(line_items_total + fees_total - discount_total, 2)
    final_total = total if total is not None else (summary_total if summary_total is not None else computed_total)

    if summary_total is not None and abs(summary_total - computed_total) > 1:
        warnings.append(f"报价单标注合计 {summary_total:.2f} 与明细推算 {computed_total:.2f} 不一致。")

    stats = {
        "item_count": len(items),
        "line_items_total": line_items_total,
        "other_fees_total": fees_total,
        "discount_total": round(discount_total, 2),
        "computed_total": computed_total,
        "declared_total": summary_total,
        "unit_price_per_area": round(final_total / area, 2) if area and area > 0 else None,
    }

    return {
        "meta": {
            "source": path,
            "city": city,
            "area": area,
            "package_type": package_type,
            "total": round(final_total, 2),
            "parse_mode": parse_mode,
            "parse_confidence": confidence,
            "warnings": warnings,
        },
        "items": items,
        "other_fees": other_fees,
        "stats": stats,
        "raw_text": text,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="解析装修报价单为标准化 JSON")
    parser.add_argument("input", help="报价单文件路径，或 - 表示从标准输入读取")
    parser.add_argument("--area", type=float, default=None, help="建筑面积（㎡），用于计算单方造价")
    parser.add_argument("--city", default="", help="城市，用于报告中标注价格参考范围")
    parser.add_argument("--package", default="", help="装修模式：半包/全包/局部改造/全屋定制")
    parser.add_argument("--total", type=float, default=None, help="报价单总价（当文件中无合计行时使用）")
    parser.add_argument("--out", default="", help="输出 JSON 路径，默认打印到标准输出")
    args = parser.parse_args()

    try:
        result = parse_quote(args.input, args.area, args.city, args.package, args.total)
    except FileNotFoundError:
        print(f"错误：找不到文件 {args.input}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"错误：解析失败 {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(f"已写入 {args.out}（{result['stats']['item_count']} 条明细，解析置信度 {result['meta']['parse_confidence']}）")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())