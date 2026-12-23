#!/usr/bin/env python3
"""Audit a normalized renovation quote and emit findings as JSON.

Input is the JSON produced by parse_quote.py.

Usage:
  python3 audit_quote.py quote.json --out audit.json
  python3 audit_quote.py quote.json --package 全包 --area 89
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path

LEVEL_WEIGHT = {"P0": 15, "P1": 6, "P2": 2}

FUZZY_HIGH_RISK = ["按实结算", "按实际", "以实际发生", "暂估", "另计", "据实", "现场确定"]
FUZZY_MEDIUM_RISK = ["优质", "高档", "高级", "进口", "一线品牌", "知名品牌", "同档次", "同等品牌"]

MATERIAL_WORDS = [
    "瓷砖", "地板", "木门", "柜", "橱柜", "衣柜", "洁具", "马桶", "龙头", "花洒",
    "涂料", "乳胶漆", "板材", "石材", "五金", "开关", "插座", "灯具", "门窗",
    "铝扣板", "石膏板", "壁纸", "窗帘", "台面", "水槽", "地漏", "美缝",
]
SPEC_KEYWORDS = ["品牌", "型号", "规格", "厚", "mm", "毫米", "等级", "enf", "e0", "e1", "系列"]

COMPLETENESS_CHECKLIST = {
    "base": [
        ("拆改与铲墙", ["拆墙", "砌墙", "铲墙", "拆旧", "砸墙", "拆除"]),
        ("水电改造", ["水电", "强电", "弱电", "水路", "布线", "开槽", "电路", "水管"]),
        ("防水与闭水", ["防水", "闭水", "沉箱"]),
        ("泥瓦与找平", ["贴砖", "铺砖", "找平", "抹灰", "过门石", "门槛石", "地砖", "墙砖"]),
        ("木工与吊顶", ["吊顶", "石膏板", "柜", "门套", "窗帘盒", "木工"]),
        ("墙顶面油漆", ["腻子", "乳胶漆", "墙固", "底漆", "面漆", "油漆", "涂料"]),
        ("安装收尾", ["灯具", "开关", "插座", "五金", "洁具", "龙头", "马桶", "安装"]),
        ("保洁与垃圾清运", ["保洁", "垃圾清运", "垃圾外运", "开荒"]),
    ],
    "main_material": [
        ("瓷砖与地板", ["瓷砖", "地板", "地砖", "墙砖"]),
        ("门与门窗", ["木门", "门套", "移门", "门窗", "铝合金"]),
        ("橱柜与柜体", ["橱柜", "衣柜", "柜体", "定制柜"]),
        ("卫浴洁具", ["马桶", "花洒", "龙头", "浴室柜", "淋浴房"]),
        ("灯具与开关插座", ["灯具", "开关", "插座"]),
        ("涂料与辅材", ["乳胶漆", "涂料", "腻子", "美缝", "胶"]),
    ],
    "custom": [
        ("上门测量", ["测量", "量尺", "复尺"]),
        ("方案设计", ["设计", "方案", "效果图"]),
        ("板材与环保等级", ["板材", "颗粒板", "多层板", "生态板", "enf", "e0"]),
        ("五金配件", ["五金", "铰链", "滑轨", "拉手"]),
        ("台面与收口", ["台面", "石英石", "收口", "封边"]),
        ("安装与售后", ["安装", "售后", "质保", "保修"]),
    ],
}


def normalize(value: str) -> str:
    return re.sub(r"[\s\u3000()（）:：/\\\-_.·、,，]", "", str(value or "")).lower()


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right).ratio()


def item_text(item: dict) -> str:
    return f"{item.get('category', '')} {item.get('name', '')} {item.get('spec', '')}"


def push(findings: list[dict], rule_id: str, level: str, title: str, detail: str,
         evidence: list[dict], action: str, talk_track: str, amount: float | None = None) -> None:
    findings.append({
        "id": f"F{len(findings) + 1:03d}",
        "rule_id": rule_id,
        "level": level,
        "title": title,
        "detail": detail,
        "evidence": evidence,
        "amount_at_risk": round(amount, 2) if amount is not None else None,
        "action": action,
        "talk_track": talk_track,
    })


def evidence_of(item: dict) -> dict:
    return {"item_id": item.get("id"), "raw": item.get("raw", "")}


def check_arithmetic(items: list[dict], findings: list[dict]) -> None:
    for item in items:
        if item.get("derived_amount"):
            continue
        qty, price, amount = item.get("qty"), item.get("unit_price"), item.get("amount")
        if qty is None or price is None or amount is None:
            continue
        expected = round(qty * price, 2)
        tolerance = max(1.0, expected * 0.01)
        if abs(expected - amount) > tolerance:
            push(
                findings, "R001", "P0", f"合价计算不一致：{item['name']}",
                f"数量 {qty} × 单价 {price} = {expected:.2f}，报价单写 {amount:.2f}，差额 {amount - expected:.2f}。",
                [evidence_of(item)],
                "要求按数量×单价重新核算该行合价，并同步修正总价。",
                f"这项 {item['name']} 的数量×单价应该是 {expected:.2f} 元，报价单写的是 {amount:.2f} 元，麻烦按实际核算改一下。",
                abs(amount - expected),
            )


def check_total(quote: dict, findings: list[dict]) -> None:
    stats = quote.get("stats", {})
    declared = stats.get("declared_total")
    computed = stats.get("computed_total")
    if declared is None or computed is None:
        return
    if abs(declared - computed) > 1:
        push(
            findings, "R002", "P0", "明细合计与报价总价不一致",
            f"明细加其他费用推算为 {computed:.2f} 元，报价单合计为 {declared:.2f} 元，差额 {declared - computed:.2f} 元。",
            [{"item_id": None, "raw": f"明细合计 {computed:.2f} / 报价合计 {declared:.2f}"}],
            "要求对方提供逐项汇总表，说明差额来源。",
            "总价和明细加起来对不上，差了 {:.2f} 元，麻烦给一份逐项汇总，说明差额是怎么来的。".format(abs(declared - computed)),
            abs(declared - computed),
        )


def check_completeness(items: list[dict], package_type: str, findings: list[dict]) -> None:
    package = package_type or quote_package_hint(items)
    groups = list(COMPLETENESS_CHECKLIST["base"])
    if "全包" in package or "整装" in package:
        groups += COMPLETENESS_CHECKLIST["main_material"]
    if "定制" in package:
        groups = list(COMPLETENESS_CHECKLIST["custom"])
    corpus = " ".join(item_text(item) for item in items)
    for label, keywords in groups:
        if not any(keyword in corpus for keyword in keywords):
            push(
                findings, "R003", "P1", f"未识别到关键工序：{label}",
                f"报价明细中没有找到与「{label}」相关的项目。可能是漏项，也可能由业主自购或不在本次范围内。",
                [{"item_id": None, "raw": f"检索关键词：{'/'.join(keywords)}"}],
                f"书面确认「{label}」是否包含在本报价内；若不包含，要求补充报价或注明由谁承担。",
                f"这份报价里没看到{label}，麻烦确认是包含在总价里、还是需要另外算？如果要另算，请把项目和单价补进来。",
            )


def quote_package_hint(items: list[dict]) -> str:
    corpus = " ".join(item_text(item) for item in items)
    if any(word in corpus for word in ["橱柜", "衣柜", "定制柜"]):
        return "全包"
    return "半包"


def check_duplicates(items: list[dict], findings: list[dict]) -> None:
    normalized = []
    for item in items:
        key = normalize(item.get("name", ""))
        for word in ["新做", "安装", "工程", "项目", "制作", "定制", "施工", "处理"]:
            key = key.replace(word, "")
        normalized.append(key)

    seen: set[tuple[int, int]] = set()
    for i, left in enumerate(items):
        if not normalized[i] or (left.get("amount") or 0) <= 0:
            continue
        for j in range(i + 1, len(items)):
            right = items[j]
            if not normalized[j] or (right.get("amount") or 0) <= 0:
                continue
            if (left.get("unit") or "") != (right.get("unit") or ""):
                continue
            ratio = similarity(normalized[i], normalized[j])
            if normalized[i] in normalized[j] or normalized[j] in normalized[i]:
                ratio = max(ratio, 0.85)
            if ratio < 0.78:
                continue
            if len(normalized[i]) < 3 or len(normalized[j]) < 3:
                continue
            level = "P0" if ratio >= 0.95 else "P2"
            title = "疑似重复计价" if level == "P0" else "项目名称高度相似，需确认是否重复"
            amount = min(left.get("amount") or 0, right.get("amount") or 0)
            push(
                findings, "R004", level, f"{title}：{left['name']} / {right['name']}",
                f"两项名称相似度 {ratio:.0%}，单位同为「{left.get('unit')}」，金额分别为 {left.get('amount')} 和 {right.get('amount')}。",
                [evidence_of(left), evidence_of(right)],
                "要求对方说明两项的工作内容差异；无法区分时合并计价或删除重复项。",
                f"{left['name']} 和 {right['name']} 看起来是同一件事，麻烦说明两者的具体区别；如果重复了，请合并计价。",
                amount if level == "P0" else None,
            )


def check_units_and_quantities(items: list[dict], findings: list[dict]) -> None:
    for item in items:
        qty, unit, amount = item.get("qty"), item.get("unit"), item.get("amount")
        if qty is None:
            push(
                findings, "R005", "P1", f"缺少工程量：{item['name']}",
                "该行只有单价或金额，没有可核对的工程量。",
                [evidence_of(item)],
                "要求补充工程量及计量方式，否则无法核量。",
                f"{item['name']} 这项没有写工程量，麻烦补上数量和计量方式，方便后期核量。",
            )
        if qty == 0:
            push(
                findings, "R005", "P1", f"工程量为 0：{item['name']}",
                "工程量为 0 但仍出现在报价中，可能是占位或漏填。",
                [evidence_of(item)],
                "确认该行是否真实发生；若为占位项，要求删除。",
                f"{item['name']} 的数量写的是 0，这项是还没算还是不需要做？",
            )
        if not unit:
            push(
                findings, "R005", "P2", f"缺少计量单位：{item['name']}",
                "该行未标注单位，无法判断是面积、长度还是包干价。",
                [evidence_of(item)],
                "补充单位（㎡/米/项/套）。",
                f"{item['name']} 这项麻烦补一下单位，是平方米、米还是按项包干？",
            )
        if unit in {"项", "套"} and (amount or 0) >= 3000:
            push(
                findings, "R005", "P1", f"大额包干项：{item['name']}",
                f"该项按「{unit}」包干计价，金额 {amount:.2f} 元，无法核量，后期容易产生争议。",
                [evidence_of(item)],
                "要求拆分为可计量项目，或写明包干范围和不变价承诺。",
                f"{item['name']} 是按{unit}包干的，金额 {amount:.2f} 元，能不能拆成具体项目和数量？至少要写清楚包干范围，后期不加价。",
                amount,
            )


def check_invalid_numbers(items: list[dict], findings: list[dict]) -> None:
    for item in items:
        for field, label in (("qty", "工程量"), ("unit_price", "单价"), ("amount", "金额")):
            value = item.get(field)
            if value is not None and value < 0:
                push(
                    findings, "R012", "P1", f"{label}为负数：{item['name']}",
                    f"该行{label}为 {value}，可能是录入错误或把优惠写成负数。",
                    [evidence_of(item)],
                    "要求改为正数；如为优惠，单独列入优惠行并说明计算方式。",
                    f"{item['name']} 这项的{label}写成了负数（{value}），是录入错了还是优惠？麻烦单独列清楚。",
                )


def check_fuzzy_language(items: list[dict], findings: list[dict]) -> None:
    for item in items:
        text = f"{item.get('name', '')} {item.get('spec', '')}"
        for word in FUZZY_HIGH_RISK:
            if word in text:
                push(
                    findings, "R006", "P0", f"开口条款：{item['name']}",
                    f"描述中出现「{word}」，最终金额不确定，存在增项空间。",
                    [evidence_of(item)],
                    "要求改为固定单价或写明结算上限、计量规则和变更确认流程。",
                    f"{item['name']} 写的是「{word}」，这样最后多少钱说不准。请改成固定单价，或者写明上限和计量方式，超出部分要我先签字确认。",
                )
                break
        else:
            for word in FUZZY_MEDIUM_RISK:
                if word in text:
                    push(
                        findings, "R006", "P1", f"描述模糊：{item['name']}",
                        f"描述中出现「{word}」，但没有可验证的品牌、型号或规格。",
                        [evidence_of(item)],
                        "要求补充品牌、型号、规格、环保等级和验收标准。",
                        f"{item['name']} 只写了「{word}」，麻烦把品牌、型号、规格和环保等级写清楚，验收按这个标准来。",
                    )
                    break


def check_material_spec(items: list[dict], findings: list[dict]) -> None:
    for item in items:
        text = f"{item.get('category', '')} {item.get('name', '')}"
        if not any(word in text for word in MATERIAL_WORDS):
            continue
        if "安装" in text and not any(word in text for word in ["材料", "主材", "供货", "含"]):
            continue
        spec = item.get("spec", "")
        if not spec:
            push(
                findings, "R007", "P1", f"材料信息缺失：{item['name']}",
                "该行涉及材料，但没有任何品牌、型号或规格说明。",
                [evidence_of(item)],
                "补充品牌、型号、规格、厚度/环保等级，并写入合同附件。",
                f"{item['name']} 只写了项目名，没有品牌型号。请补充具体品牌、型号和规格，并写进合同附件。",
            )
        elif not any(word in spec.lower() for word in SPEC_KEYWORDS):
            push(
                findings, "R007", "P2", f"材料规格不完整：{item['name']}",
                f"材料说明为「{spec}」，但未包含可验证的品牌、型号或规格参数。",
                [evidence_of(item)],
                "补充可验收的参数，避免以次充好。",
                f"{item['name']} 的说明里还是没有具体品牌型号，麻烦补全，验收时按这个对。",
            )


def check_payment(quote: dict, findings: list[dict]) -> None:
    text = quote.get("raw_text", "")
    matches = []
    for match in re.finditer(r"(\d{1,3})\s*%", text):
        percent = float(match.group(1))
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        if line_end == -1:
            line_end = len(text)
        raw_line = text[line_start:line_end]
        cells = [cell.strip().strip('"').strip() for cell in raw_line.split(",")]
        snippet = next((cell for cell in cells if "%" in cell), raw_line.strip())
        snippet = snippet.strip(' ,"').strip()
        if any(word in snippet for word in ["管理费", "税", "优惠", "折扣"]):
            continue
        matches.append((percent, snippet[:80]))
    if not matches:
        push(
            findings, "R008", "P2", "未写明付款节点",
            "报价单中没有识别到明确的付款比例与节点。",
            [{"item_id": None, "raw": "未检索到付款比例"}],
            "补充付款节点，建议按 3:3:3:1 或更有利于业主的方式约定。",
            "报价里没写付款节点，我们按开工 30%、水电验收 30%、泥木油漆验收 30%、竣工 10% 来约定可以吗？",
        )
        return
    lead = matches[0]
    if lead[0] > 50 and any(word in lead[1] for word in ["首付", "预付", "签约", "签订", "开工", "定金"]):
        push(
            findings, "R008", "P0", "首付比例过高",
            f"首个付款节点为 {lead[0]:.0f}%，高于常见的 30%–50%。",
            [{"item_id": None, "raw": lead[1]}],
            "把首付压到 30% 左右，按施工节点分批付款。",
            f"首付 {lead[0]:.0f}% 太高了，我们改成开工付 30%，水电验收付 30%，泥木油漆验收付 30%，竣工付 10%，这样双方都稳妥。",
            (quote.get("meta", {}).get("total") or 0) * max(0.0, lead[0] - 50) / 100,
        )
    cumulative = sum(percent for percent, _ in matches)
    if cumulative > 100:
        push(
            findings, "R008", "P1", "付款比例合计超过 100%",
            f"识别到的付款比例合计为 {cumulative:.0f}%，请核对是否重复计算。",
            [{"item_id": None, "raw": " / ".join(f"{p:.0f}%:{c}" for p, c in matches)}],
            "要求重新列明各节点比例，合计应为 100%。",
            "付款比例加起来超过 100% 了，麻烦按节点重新列一下，总计 100%。",
        )


def check_price_outliers(items: list[dict], findings: list[dict]) -> None:
    groups: dict[tuple[str, str], list[dict]] = {}
    for item in items:
        price = item.get("unit_price")
        if price is None or price <= 0:
            continue
        key = (normalize(item.get("category", "")), item.get("unit", ""))
        groups.setdefault(key, []).append(item)
    for group in groups.values():
        if len(group) < 3:
            continue
        prices = [item["unit_price"] for item in group]
        median = statistics.median(prices)
        if median <= 0:
            continue
        for item in group:
            peer_prices = [
                peer["unit_price"] for peer in group
                if peer is not item
                and similarity(normalize(item["name"]), normalize(peer["name"])) >= 0.5
            ]
            if not peer_prices:
                continue
            peer_median = statistics.median(peer_prices)
            if peer_median <= 0:
                continue
            ratio = item["unit_price"] / peer_median
            if ratio >= 2 or ratio <= 0.5:
                direction = "明显偏高" if ratio >= 2 else "明显偏低"
                push(
                    findings, "R009", "P2", f"同类单价{direction}：{item['name']}",
                    f"该行单价 {item['unit_price']}，相近项目中位数为 {peer_median}，偏离 {abs(ratio - 1):.0%}。",
                    [evidence_of(item)],
                    "要求说明单价差异原因（材料档次、工艺、损耗），或提供同档材料对比。",
                    f"{item['name']} 的单价是 {item['unit_price']}，相近项目大多在 {peer_median} 左右，麻烦说明一下差异在哪里。",
                )


def check_other_fees(quote: dict, findings: list[dict]) -> None:
    items_total = sum(item.get("amount") or 0 for item in quote.get("items", []))
    fees = quote.get("other_fees", [])
    management = sum(fee["amount"] for fee in fees if "管理" in fee.get("name", ""))
    if items_total > 0 and management / items_total > 0.12:
        push(
            findings, "R011", "P1", "管理费比例偏高",
            f"管理费 {management:.2f} 元，占明细合计 {management / items_total:.1%}，高于常见的 5%–10%。",
            [{"item_id": None, "raw": f"管理费 {management:.2f} / 明细 {items_total:.2f}"}],
            "要求说明管理费包含的服务内容，或按行业惯例下调。",
            f"管理费占了 {management / items_total:.0%}，比常见的 5%–10% 高，能否说明具体包含哪些服务？",
            management,
        )
    if not fees:
        push(
            findings, "R011", "P2", "未列明其他费用",
            "报价单中没有单列管理费、垃圾清运、成品保护、税金等费用，可能后期追加。",
            [{"item_id": None, "raw": "未检索到其他费用行"}],
            "要求书面确认这些费用是否已包含在总价内。",
            "报价里没有单列管理费、垃圾清运和成品保护，这些是已经包含在总价里，还是后期另外收？麻烦写进合同。",
        )


def build_summary(findings: list[dict], quote: dict) -> dict:
    counts = {"P0": 0, "P1": 0, "P2": 0}
    for finding in findings:
        counts[finding["level"]] += 1
    score = max(0, 100 - sum(LEVEL_WEIGHT[finding["level"]] for finding in findings))
    at_risk = sum(finding["amount_at_risk"] or 0 for finding in findings)
    return {
        "score": score,
        "level": "高风险" if score < 60 else ("中风险" if score < 80 else "低风险"),
        "counts": counts,
        "amount_at_risk": round(at_risk, 2),
        "item_count": len(quote.get("items", [])),
        "total": quote.get("meta", {}).get("total"),
        "unit_price_per_area": quote.get("stats", {}).get("unit_price_per_area"),
    }


def audit(quote: dict, package_type: str = "") -> dict:
    findings: list[dict] = []
    items = quote.get("items", [])
    check_arithmetic(items, findings)
    check_total(quote, findings)
    check_completeness(items, package_type, findings)
    check_duplicates(items, findings)
    check_units_and_quantities(items, findings)
    check_invalid_numbers(items, findings)
    check_fuzzy_language(items, findings)
    check_material_spec(items, findings)
    check_payment(quote, findings)
    check_price_outliers(items, findings)
    check_other_fees(quote, findings)
    order = {"P0": 0, "P1": 1, "P2": 2}
    findings.sort(key=lambda item: (order[item["level"]], -(item["amount_at_risk"] or 0)))
    for index, finding in enumerate(findings, 1):
        finding["id"] = f"F{index:03d}"
    findings.sort(key=lambda item: (order[item["level"]], -(item["amount_at_risk"] or 0)))
    return {
        "summary": build_summary(findings, quote),
        "findings": findings,
        "meta": {
            "source": quote.get("meta", {}).get("source"),
            "package_type": package_type or quote.get("meta", {}).get("package_type", ""),
            "disclaimer": "本报告基于用户提供的报价单文本做结构与条款审查，不构成造价鉴定或法律意见；工程量与现场实际情况请以实测为准。",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="审核装修报价单并输出问题清单 JSON")
    parser.add_argument("quote", help="parse_quote.py 生成的 JSON")
    parser.add_argument("--package", default="", help="装修模式：半包/全包/局部改造/全屋定制")
    parser.add_argument("--out", default="", help="输出 JSON 路径，默认打印到标准输出")
    args = parser.parse_args()

    try:
        quote = json.loads(Path(args.quote).read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"错误：找不到文件 {args.quote}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"错误：JSON 格式不正确 {exc}", file=sys.stderr)
        return 1

    result = audit(quote, args.package)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        summary = result["summary"]
        print(f"已写入 {args.out}（健康度 {summary['score']}，P0 {summary['counts']['P0']} / P1 {summary['counts']['P1']} / P2 {summary['counts']['P2']}）")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())