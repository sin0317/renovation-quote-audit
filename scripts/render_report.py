#!/usr/bin/env python3
"""Render an audit report as Markdown or a projection-friendly HTML page.

Usage:
  python3 render_report.py --quote quote.json --audit audit.json --out report.html
  python3 render_report.py --quote quote.json --audit audit.json --format md --out report.md
  python3 render_report.py --quote quote.json --audit audit.json --format brief
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

LEVEL_LABEL = {"P0": "必须处理", "P1": "需要确认", "P2": "可以优化"}
BOUNDARY = "不报市场价，不承诺能省多少，不编造问题。"


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def money(value) -> str:
    if value is None:
        return "未提供"
    return f"{value:,.2f}"


def spoken_num(value) -> str:
    number = float(value)
    if abs(number - round(number)) < 0.001:
        return str(int(round(number)))
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text


def cell(value) -> str:
    return str(value if value is not None else "—").replace("|", "/").replace("\n", " ")


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def finding_name(finding: dict) -> str:
    title = finding.get("title") or ""
    if "：" in title:
        return title.split("：", 1)[1].strip()
    return title.strip()


def quoted_word(finding: dict) -> str:
    match = re.search(r"「(.+?)」", finding.get("detail") or "")
    return match.group(1) if match else ""


def arithmetic_parts(finding: dict) -> dict | None:
    detail = finding.get("detail") or ""
    match = re.search(
        r"数量\s*([0-9.]+)\s*×\s*单价\s*([0-9.]+)\s*=\s*([0-9.]+)[，,]\s*报价单写\s*([0-9.]+)",
        detail,
    )
    if not match:
        return None
    qty, price, expected, written = (float(item) for item in match.groups())
    return {
        "qty": qty,
        "price": price,
        "expected": expected,
        "written": written,
        "delta": abs(written - expected),
        "over": written > expected,
    }


def obvious_clause(finding: dict) -> str:
    name = finding_name(finding)
    parts = arithmetic_parts(finding)
    if parts:
        verb = "多算" if parts["over"] else "少写"
        return f"{name}{verb} {spoken_num(parts['delta'])} 元"
    word = quoted_word(finding)
    if word:
        return f"{name}写了「{word}」"
    amount = finding.get("amount_at_risk")
    if amount:
        return f"{name}涉及 {spoken_num(amount)} 元"
    return name or "一处没写清楚的条款"


def first_of_level(findings: list[dict], level: str) -> dict | None:
    for finding in findings:
        if finding.get("level") == level:
            return finding
    return None


def lead_model(audit: dict) -> dict:
    summary = audit.get("summary", {})
    counts = summary.get("counts", {})
    findings = audit.get("findings") or []
    p0 = int(counts.get("P0", 0) or 0)
    p1 = int(counts.get("P1", 0) or 0)
    p2 = int(counts.get("P2", 0) or 0)
    if p0:
        obvious = obvious_clause(first_of_level(findings, "P0") or findings[0])
        sentence = f"这份报价有 {p0} 处签约前必须问清楚，最明显的是{obvious}。"
        return {"sentence": sentence, "obvious": obvious, "count": p0, "label": "签约前必须问清楚"}
    if p1:
        obvious = obvious_clause(first_of_level(findings, "P1") or findings[0])
        sentence = f"这份报价没有必须当场改数字的硬伤，有 {p1} 处签约前要确认，最明显的是{obvious}。"
        return {"sentence": sentence, "obvious": obvious, "count": p1, "label": "签约前要确认"}
    if p2:
        sentence = f"这份报价没有签约前必须卡住的硬伤，有 {p2} 处可以写得更清楚。"
        return {"sentence": sentence, "obvious": "", "count": p2, "label": "可以写得更清楚"}
    sentence = "这份报价按现有规则没有查出问题。这只说明没看到算术错误和开口条款，不代表价格合理。"
    return {"sentence": sentence, "obvious": "", "count": 0, "label": ""}


def ask_text(finding: dict) -> str:
    name = finding_name(finding)
    rule = finding.get("rule_id")
    parts = arithmetic_parts(finding)
    if rule == "R001" and parts:
        verb = "多了" if parts["over"] else "少了"
        return (
            f"{name}：{spoken_num(parts['qty'])}×{spoken_num(parts['price'])} 应为 {spoken_num(parts['expected'])}，"
            f"表上写成 {spoken_num(parts['written'])}，{verb} {spoken_num(parts['delta'])} 元。先改这一行？"
        )
    word = quoted_word(finding)
    if rule == "R006" and word in {"按实结算", "按实际", "以实际发生", "暂估", "据实"}:
        return f"{name}写了「{word}」。按什么计量，上限是多少？"
    if rule == "R006" and word == "另计":
        return f"{name}写了「另计」。这行金额还算不算数？"
    if rule == "R006" and word == "现场确定":
        return f"{name}写了「现场确定」。规格和单价现在能不能写死？"
    if rule == "R006" and word:
        return f"{name}写了「{word}」。能不能改成可以验收的写法？"
    if rule == "R008":
        return "报价里没写付款节点。能不能按开工、水电验收、泥木油漆验收、竣工分成四次付？"
    action = (finding.get("action") or "请补充书面说明").rstrip("。")
    return f"{name}：{action}？"


def top_questions(audit: dict, limit: int = 3) -> list[str]:
    findings = audit.get("findings") or []
    questions = [ask_text(finding) for finding in findings[:limit]]
    if not findings:
        return [
            "算术、开口条款和付款节点，按现有规则都没有查出问题。",
            "现场工程量是否和报价一致，这份表回答不了。",
            "没有更多必须当场问的问题。",
        ]
    while len(questions) < limit:
        questions.append("没有更多必须当场问的问题。")
    return questions


def stake_line(audit: dict) -> str:
    amount = (audit.get("summary") or {}).get("amount_at_risk") or 0
    if amount:
        head = f"争议金额：按当前报价能算清的只有 {spoken_num(amount)} 元；开口项没有上限，不算进这个数。"
    else:
        head = "争议金额：按当前报价没有能算清的差额；开口项金额不确定。"
    return head + BOUNDARY


def brief_lines(audit: dict) -> list[str]:
    summary = audit.get("summary", {})
    counts = summary.get("counts", {})
    questions = top_questions(audit, 3)
    return [
        f"健康度：{summary.get('score', '—')}/100（{summary.get('level', '—')}）",
        f"P0 {counts.get('P0', 0)} / P1 {counts.get('P1', 0)} / P2 {counts.get('P2', 0)}",
        f"问：{questions[0]}",
        f"问：{questions[1]}",
        f"问：{questions[2]}",
        stake_line(audit),
    ]


def render_summary(audit: dict, quote: dict) -> list[str]:
    summary = audit.get("summary", {})
    meta = quote.get("meta", {})
    lead = lead_model(audit)
    lines = [lead["sentence"], "", "## 一、结论", ""]
    lines.append(f"- **报价健康度：{summary.get('score', '—')}/100（{summary.get('level', '—')}）**")
    lines.append(
        f"- 高风险 P0：{summary.get('counts', {}).get('P0', 0)} 项；"
        f"待确认 P1：{summary.get('counts', {}).get('P1', 0)} 项；"
        f"优化项 P2：{summary.get('counts', {}).get('P2', 0)} 项"
    )
    lines.append(f"- 报价总价：{money(meta.get('total'))} 元")
    if summary.get("unit_price_per_area"):
        lines.append(f"- 单方造价：{money(summary['unit_price_per_area'])} 元/㎡")
    lines.append(f"- {stake_line(audit)}")
    if meta.get("parse_confidence") in {"low", "none"}:
        lines.append("- **注意：报价单解析置信度较低，请先核对明细表是否完整、列是否错位。**")
    lines.append("")
    return lines


def source_label(quote: dict) -> str:
    source = (quote.get("meta") or {}).get("source") or ""
    if not source:
        return "用户提供的报价单"
    return Path(source).name


def render_overview(quote: dict) -> list[str]:
    meta = quote.get("meta", {})
    stats = quote.get("stats", {})
    lines = ["## 二、报价概况", "", "| 项目 | 数值 |", "|---|---|"]
    lines.append(f"| 文件 | {cell(source_label(quote))} |")
    lines.append(f"| 装修模式 | {cell(meta.get('package_type') or '未提供')} |")
    lines.append(f"| 城市 | {cell(meta.get('city') or '未提供')} |")
    lines.append(f"| 建筑面积 | {cell(str(meta.get('area')) + ' ㎡' if meta.get('area') else '未提供')} |")
    lines.append(f"| 明细条数 | {stats.get('item_count', 0)} |")
    lines.append(f"| 明细合计 | {money(stats.get('line_items_total'))} 元 |")
    lines.append(f"| 其他费用 | {money(stats.get('other_fees_total'))} 元 |")
    lines.append(f"| 报价合计 | {money(meta.get('total'))} 元 |")
    lines.append("")
    warnings = meta.get("warnings") or []
    if warnings:
        lines.append("**解析提示**")
        for warning in warnings:
            lines.append(f"- {warning}")
        lines.append("")
    return lines


def render_finding_detail(finding: dict) -> list[str]:
    lines = [f"### {finding['id']} {finding['title']}", ""]
    lines.append(f"- 等级：{finding['level']}（{LEVEL_LABEL.get(finding['level'], '')}）")
    if finding.get("amount_at_risk") is not None:
        lines.append(f"- 涉及金额：约 {money(finding['amount_at_risk'])} 元（按当前报价测算）")
    for evidence in finding.get("evidence", []):
        if evidence.get("raw"):
            lines.append(f"- 原文：`{cell(evidence['raw'])}`")
    lines.append(f"- 问题：{finding['detail']}")
    lines.append(f"- 处理建议：{finding['action']}")
    if finding.get("talk_track"):
        lines.append(f"- 怎么问：{finding['talk_track']}")
    lines.append("")
    return lines


def render_findings_table(findings: list[dict]) -> list[str]:
    lines = ["| 编号 | 问题 | 原文证据 | 建议 |", "|---|---|---|---|"]
    for finding in findings:
        raw = " / ".join(cell(item.get("raw", "")) for item in finding.get("evidence", [])[:2])
        lines.append(
            f"| {finding['id']} | {cell(finding['title'])}<br>{cell(finding['detail'])} | {raw or '—'} | {cell(finding['action'])} |"
        )
    lines.append("")
    return lines


def render_findings(audit: dict) -> list[str]:
    findings = audit.get("findings", [])
    lines = ["## 三、必须处理（P0）", ""]
    critical = [item for item in findings if item["level"] == "P0"]
    if critical:
        for finding in critical:
            lines += render_finding_detail(finding)
    else:
        lines += ["未发现 P0 级问题。仍需核对工程量与现场实际情况。", ""]

    for level in ("P1", "P2"):
        group = [item for item in findings if item["level"] == level]
        lines += [f"## {'四' if level == 'P1' else '五'}、{LEVEL_LABEL[level]}（{level}）", ""]
        if group:
            lines += render_findings_table(group)
        else:
            lines += [f"未发现 {level} 级问题。", ""]
    return lines


def render_compare(compare: dict) -> list[str]:
    vendors = compare.get("vendors", [])
    rows = compare.get("rows", [])
    names = [vendor["name"] for vendor in vendors]
    lines = ["## 六、多份报价横向比价", "", "### 总价对比", "", "| 报价方 | 总价 | 明细项数 | 单方（若已填写面积） |", "|---|---|---|---|"]
    for vendor in vendors:
        lines.append(f"| {cell(vendor['name'])} | {money(vendor.get('total'))} 元 | {vendor.get('item_count', 0)} | — |")
    lines.append("")

    flagged = [row for row in rows if row.get("flags")]
    lines += ["### 差异项（缺项 / 单位不一致 / 单价差异 ≥30%）", ""]
    if flagged:
        header = "| 项目 | " + " | ".join(names) + " | 提示 |"
        divider = "|---" * (len(names) + 2) + "|"
        lines += [header, divider]
        for row in flagged[:40]:
            cells = []
            for name in names:
                data = row["cells"].get(name)
                if not data:
                    cells.append("未报价")
                else:
                    cells.append(f"{cell(data.get('unit_price'))} × {cell(data.get('qty'))} = {money(data.get('amount'))}")
            hint = "、".join(
                flag.replace("missing:", "缺项：").replace("unit_mismatch", "单位不一致").replace("price_gap", "单价差异大")
                for flag in row["flags"]
            )
            lines.append(f"| {cell(row['name'])} | " + " | ".join(cells) + f" | {hint} |")
        if len(flagged) > 40:
            lines.append(f"| 其余 {len(flagged) - 40} 项略 | | | |")
    else:
        lines.append("未发现明显差异项。")
    lines.append("")

    notes = compare.get("notes") or []
    if notes:
        lines += ["### 比价结论", ""]
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")
    return lines


def render_talk_tracks(audit: dict) -> list[str]:
    tracks = [item for item in audit.get("findings", []) if item.get("talk_track")]
    lines = ["## 七、谈判话术汇总", ""]
    if not tracks:
        lines += ["暂无。", ""]
        return lines
    lines += ["**开场**：这份报价我逐项看过了，有几个地方想先写清楚再定。", ""]
    for finding in tracks:
        lines.append(f"- **{finding['title']}**：{finding['talk_track']}")
    lines += ["", "**收尾**：以上确认的内容，麻烦写进合同附件或补充协议。写完再签约。", ""]
    return lines


def checklist_items() -> list[str]:
    return [
        "每个项目都有名称、单位、数量、单价、合价，且合价 = 数量 × 单价",
        "报价范围写清楚：哪些包含、哪些不含、哪些由业主自购",
        "材料写清品牌、型号、规格、环保等级，并作为合同附件",
        "工艺写清施工标准和验收标准，避免“优质”“高档”等模糊表述",
        "增项规则：单价锁定、变更需业主书面确认、无确认不付款",
        "付款节点按施工进度分配，竣工尾款不低于 5%–10%",
        "工期、延期违约金、质保期限和售后响应写进合同",
        "垃圾清运、成品保护、材料搬运、管理费、税金是否包含",
        "保留报价单原件、聊天记录和现场照片，作为后续核量依据",
    ]


def render_checklist() -> list[str]:
    lines = ["## 八、签约前检查清单", ""]
    for item in checklist_items():
        lines.append(f"- [ ] {item}")
    lines.append("")
    return lines


def render_xhs(audit: dict, quote: dict) -> list[str]:
    summary = audit.get("summary", {})
    counts = summary.get("counts", {})
    findings = [item for item in audit.get("findings", []) if item["level"] in {"P0", "P1"}][:5]
    must_ask = counts.get("P0", 0) + counts.get("P1", 0)
    lines = ["## 九、小红书笔记草稿", ""]
    lines.append("**标题候选**")
    lines.append("")
    lines.append(f"1. 装修报价单里这 {must_ask} 个地方，签字前先问清楚")
    lines.append("2. 报价单逐项看完，这几处签约前要问清楚")
    lines.append("3. 第一次看装修报价？先看有没有算错、有没有开口条款")
    lines.append("")
    lines.append("**正文结构**")
    lines.append("")
    lines.append("- 开头：拿到报价单先别看总价，逐行对一下数量乘单价。")
    lines.append("- 中间：每条都带原文，只讲报价单上写了的，不补市场价。")
    for finding in findings:
        lines.append(f"  - {finding['title']}：{finding['action']}")
    lines.append("- 结尾：附上签约前检查清单。开口项金额不确定，不写能省多少。")
    lines.append("- 互动：你家水电是包干，还是按实结算？评论区聊聊。")
    lines.append("")
    lines.append("**标签**：`#装修避坑` `#装修报价` `#装修干货` `#小红书Skill创新赛` `#2026华为开发者大赛`")
    lines.append("")
    lines.append("> 发布前换成自己的真实报价并打码。不要虚构经历，不要写“一定能省”。")
    lines.append("")
    return lines


def render(quote: dict, audit: dict, compare: dict | None = None, title: str = "装修报价单避坑报告") -> str:
    lines = [f"# {title}", ""]
    meta = audit.get("meta", {})
    lines += render_summary(audit, quote)
    lines.append(f"> {BOUNDARY}审查对象：{source_label(quote)}；装修模式：{meta.get('package_type') or '未提供'}。")
    lines.append("")
    lines += render_overview(quote)
    lines += render_findings(audit)
    if compare:
        lines += render_compare(compare)
    lines += render_talk_tracks(audit)
    lines += render_checklist()
    lines += render_xhs(audit, quote)
    lines += ["## 十、说明", "", f">{meta.get('disclaimer', '')}", "", f"> {BOUNDARY}", ""]
    return "\n".join(lines)


def render_html(quote: dict, audit: dict, compare: dict | None = None, title: str = "装修报价单避坑报告") -> str:
    summary = audit.get("summary", {})
    counts = summary.get("counts", {})
    findings = audit.get("findings") or []
    lead = lead_model(audit)
    meta = quote.get("meta") or {}
    stats = quote.get("stats") or {}
    amount = summary.get("amount_at_risk") or 0
    obvious = lead.get("obvious") or ""
    obvious_words = re.sub(r"\s*\d+(?:\.\d+)?\s*元$", "", obvious).strip() or obvious
    if lead.get("count") and "必须问清楚" in lead.get("label", ""):
        headline = f"这份报价有 {lead['count']} 处<br>签约前必须问清楚"
    else:
        headline = esc(lead.get("sentence") or "")

    asked = [item for item in findings if item.get("level") == "P0"] or findings[:3]
    seen_raw = set()
    questions = []
    for index, finding in enumerate(asked, 1):
        raws = [item.get("raw") for item in finding.get("evidence", []) if item.get("raw")]
        if raws:
            seen_raw.add(raws[0])
        raw_html = f"<p class=\"raw\"><span>原文</span>{esc(raws[0])}</p>" if raws else ""
        mark = " hot" if index == 1 and amount else ""
        questions.append(
            f"<article class=\"{mark.strip()}\">"
            f"<span class=\"num\">{index:02d}</span>"
            "<div>"
            f"<h2>{esc(ask_text(finding))}</h2>"
            f"{raw_html}"
            "</div></article>"
        )

    rest = []
    for finding in findings:
        if finding in asked:
            continue
        raws = [item.get("raw") for item in finding.get("evidence", []) if item.get("raw")]
        # Skip the repeated raw line, not the finding itself: the count at the top must match.
        if raws and raws[0] in seen_raw:
            raws = []
        raw_html = f"<p class=\"raw\"><span>原文</span>{esc(raws[0])}</p>" if raws else ""
        rest.append(
            "<article class=\"minor\">"
            f"<span class=\"num\">{esc(finding.get('level') or '')}</span>"
            "<div>"
            f"<h2>{esc(finding_name(finding))}</h2>"
            f"<p>{esc(finding.get('detail') or '')}</p>"
            f"{raw_html}"
            "</div></article>"
        )
    rest_html = ""
    if rest:
        rest_html = "<section class=\"later\"><h2 class=\"sec\">另外写上</h2>" + "".join(rest) + "</section>"

    checks = "".join(f"<li>{esc(item)}</li>" for item in checklist_items())
    compare_html = ""
    if compare:
        rows = "".join(
            f"<p><b>{esc(vendor.get('name'))}</b> {esc(money(vendor.get('total')))} 元</p>"
            for vendor in (compare.get("vendors") or [])
        )
        compare_html = f"<section class=\"later\"><h2 class=\"sec\">几份放在一起</h2>{rows}</section>"

    bits = []
    if meta.get("area"):
        bits.append(f"{spoken_num(meta['area'])}㎡")
    if meta.get("package_type"):
        bits.append(str(meta["package_type"]))
    if meta.get("city"):
        bits.append(str(meta["city"]))
    bits.append(source_label(quote))
    facts = " · ".join(bits)
    disclaimer = (audit.get("meta") or {}).get("disclaimer") or ""
    hero = ""
    if amount:
        hero = (
            f"<p class=\"hero\"><span>{esc(spoken_num(amount))}</span><small>元</small></p>"
            f"<p class=\"caption\">{esc(obvious_words)}。这是按当前报价能算清的差额，开口项另算。</p>"
        )
    elif obvious_words:
        hero = f"<p class=\"caption\">{esc(obvious_words)}</p>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<style>
:root {{
  --ink: #111111;
  --paper: #f6f6f4;
  --muted: #5c5c5c;
  --line: #e4e4e1;
  --hot: #c81e1e;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 18px;
  line-height: 1.55;
}}
.inner {{ width: min(1040px, calc(100% - 96px)); margin: 0 auto; }}
.open {{
  background: #0e0e0e;
  color: #f5f5f2;
  padding: 64px 0 48px;
}}
.brand {{
  margin: 0;
  font-size: 15px;
  letter-spacing: 0.14em;
}}
.where {{
  margin: 10px 0 0;
  color: #bdbdb8;
  font-size: 16px;
}}
h1 {{
  margin: 48px 0 0;
  max-width: 12em;
  font-family: "Songti SC", "Noto Serif SC", "Source Han Serif SC", "STSong", serif;
  font-size: 60px;
  font-weight: 600;
  line-height: 1.22;
}}
.hero {{
  margin: 28px 0 0;
  font-family: "Songti SC", "Noto Serif SC", "Source Han Serif SC", "STSong", serif;
  line-height: 0.85;
}}
.hero span {{
  font-size: 168px;
  font-weight: 600;
  letter-spacing: -0.05em;
  color: var(--hot);
}}
.hero small {{
  margin-left: 8px;
  font-size: 32px;
  color: #f5f5f2;
}}
.caption {{
  margin: 18px 0 0;
  max-width: 28em;
  font-size: 20px;
  color: #d9d9d4;
}}
.scoreline {{
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px 36px;
  margin: 48px 0 0;
  padding-top: 28px;
  border-top: 1px solid #2a2a2a;
}}
.scoreline b {{
  font-family: "Songti SC", "Noto Serif SC", "Source Han Serif SC", serif;
  font-size: 40px;
  font-weight: 600;
}}
.scoreline span, .scoreline p {{ margin: 0 0 6px; color: #bdbdb8; font-size: 16px; }}
.bound {{
  margin: 36px 0 0;
  color: #8f8f8a;
  font-size: 16px;
}}
main {{ padding: 8px 0 80px; }}
article {{
  display: grid;
  grid-template-columns: 84px 1fr;
  gap: 12px;
  padding: 32px 0;
  border-bottom: 1px solid var(--line);
}}
.num {{
  font-family: "Songti SC", "Noto Serif SC", "Source Han Serif SC", serif;
  font-size: 28px;
  line-height: 1.2;
  color: #9a9a96;
}}
article.hot .num {{ color: var(--hot); }}
article h2 {{
  margin: 0;
  font-size: 26px;
  line-height: 1.4;
  font-weight: 650;
}}
.raw {{
  margin: 14px 0 0;
  padding: 12px 16px;
  background: #efefec;
  color: #3a3a3a;
  font-family: Consolas, "Sarasa Mono SC", monospace;
  font-size: 16px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}}
.raw span {{
  display: inline-block;
  margin-right: 12px;
  color: #8a8a86;
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
}}
.sec {{
  margin: 56px 0 0;
  font-size: 15px;
  letter-spacing: 0.12em;
  font-weight: 650;
  color: var(--muted);
}}
.minor h2 {{ font-size: 22px; }}
.totals {{ margin-top: 16px; }}
.totals b {{
  display: block;
  font-family: "Songti SC", "Noto Serif SC", "Source Han Serif SC", serif;
  font-size: 40px;
  font-weight: 600;
}}
.totals span, .totals p {{ margin: 6px 0 0; color: var(--muted); font-size: 16px; }}
.checks {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px 40px;
  margin: 18px 0 0;
  padding: 0;
  list-style: none;
}}
.checks li {{
  margin: 0;
  padding-left: 18px;
  position: relative;
  font-size: 17px;
}}
.checks li::before {{
  content: "";
  position: absolute;
  left: 0;
  top: 0.65em;
  width: 7px;
  height: 1px;
  background: var(--hot);
}}
footer {{
  margin-top: 48px;
  color: var(--muted);
  font-size: 16px;
}}
@media (max-width: 720px) {{
  body {{ font-size: 16px; }}
  .inner {{ width: 100%; padding: 0 20px; }}
  .open {{ padding: 32px 0 24px; }}
  h1 {{
    margin-top: 28px;
    max-width: none;
    font-size: 32px;
    line-height: 1.25;
  }}
  .hero {{ margin-top: 12px; }}
  .hero span {{ font-size: 88px; }}
  .hero small {{ font-size: 22px; }}
  .caption {{
    margin-top: 12px;
    max-width: none;
    font-size: 16px;
  }}
  .scoreline {{
    display: block;
    margin-top: 24px;
    padding-top: 16px;
  }}
  .scoreline p {{ margin-top: 8px; }}
  .bound {{ margin-top: 20px; font-size: 15px; }}
  main {{ padding-bottom: 36px; }}
  article {{
    grid-template-columns: 1fr;
    gap: 4px;
    padding: 22px 0;
  }}
  .num {{ font-size: 16px; color: #4a4a4a; }}
  article h2 {{ font-size: 18px; line-height: 1.45; }}
  .minor h2 {{ font-size: 18px; }}
  .raw span {{ display: block; margin: 0 0 6px; }}
  .sec {{ margin-top: 28px; }}
  .totals b {{ font-size: 32px; }}
  .checks {{ grid-template-columns: 1fr; gap: 12px; }}
  footer {{ margin-top: 28px; font-size: 15px; }}
}}
</style>
</head>
<body>
<header class="open">
  <div class="inner">
    <p class="brand">装修报价体检</p>
    <p class="where">{esc(facts)}</p>
    <h1>{headline}</h1>
    {hero}
    <div class="scoreline">
      <div><b>{esc(summary.get("score", "—"))}</b><span>/100 {esc(summary.get("level", ""))}</span></div>
      <p>必须问 {esc(counts.get("P0", 0))} · 待确认 {esc(counts.get("P1", 0))} · 可写清楚 {esc(counts.get("P2", 0))}</p>
    </div>
    <p class="bound">{esc(BOUNDARY)}</p>
  </div>
</header>
<main>
  <div class="inner">
    {''.join(questions)}
    {rest_html}
    {compare_html}
    <h2 class="sec">报价</h2>
    <div class="totals">
      <div><b>{esc(money(meta.get("total")))}</b><span>合计，元</span></div>
      <p>施工明细 {esc(money(stats.get("line_items_total")))} 元 · 其他费用 {esc(money(stats.get("other_fees_total")))} 元</p>
    </div>
    <h2 class="sec">签约前核对</h2>
    <ul class="checks">{checks}</ul>
    <footer><p>{esc(disclaimer)}</p></footer>
  </div>
</main>
</body>
</html>
"""


def write_report(text: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="把审核结果渲染为 HTML 或 Markdown 报告")
    parser.add_argument("--quote", required=True, help="parse_quote.py 生成的 JSON")
    parser.add_argument("--audit", required=True, help="audit_quote.py 生成的 JSON")
    parser.add_argument("--compare", default="", help="compare_quotes.py 生成的 JSON（可选）")
    parser.add_argument("--title", default="装修报价单避坑报告")
    parser.add_argument("--format", choices=["html", "md", "brief"], default="html")
    parser.add_argument("--out", default="", help="输出路径。brief 只打印 6 行")
    args = parser.parse_args()

    try:
        quote = load(args.quote)
        audit = load(args.audit)
        compare = load(args.compare) if args.compare else None
    except FileNotFoundError as exc:
        print(f"错误：找不到文件 {exc.filename}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"错误：JSON 格式不正确 {exc}", file=sys.stderr)
        return 1

    if args.format == "brief":
        print("\n".join(brief_lines(audit)))
        return 0

    if args.format == "md":
        report = render(quote, audit, compare, args.title)
    else:
        report = render_html(quote, audit, compare, args.title)

    if args.out:
        write_report(report, Path(args.out))
        print(f"已写入 {args.out}（{len(report)} 字符）", file=sys.stderr)
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
