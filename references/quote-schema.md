# 报价单中间数据结构（quote JSON）

`parse_quote.py` 输出、`audit_quote.py` 和 `compare_quotes.py` 消费的统一结构。模型在手工整理报价单时也应输出同样结构，保证脚本可直接处理。

## 顶层结构

```json
{
  "meta": {
    "source": "quote.csv",
    "city": "杭州",
    "area": 89,
    "package_type": "半包",
    "total": 128600.0,
    "parse_mode": "header",
    "parse_confidence": "high",
    "warnings": []
  },
  "items": [],
  "other_fees": [],
  "stats": {},
  "raw_text": "..."
}
```

## items 明细行

```json
{
  "id": "Q001",
  "category": "水电工程",
  "name": "强电改造",
  "unit": "㎡",
  "qty": 89.0,
  "unit_price": 68.0,
  "amount": 6052.0,
  "spec": "2.5平方线，品牌待定",
  "raw": "1 | 强电改造 | ㎡ | 89 | 68 | 6052 | 2.5平方线",
  "derived_amount": false
}
```

| 字段 | 说明 |
|---|---|
| id | 解析时自动生成，用于报告引用证据 |
| category | 分类行继承；没有则为空 |
| name | 项目名称，不能为空 |
| unit | 计量单位；缺失时从名称/说明推断 |
| qty / unit_price / amount | 数值型，缺失为 null；`amount` 缺失时由 qty×unit_price 推算并置 `derived_amount=true` |
| spec | 工艺、材料、品牌、备注 |
| raw | 原始行文本，报告中作为证据 |
| derived_amount | true 表示金额是推算的，审计时跳过算术校验 |

## other_fees 其他费用

管理费、设计费、税金、垃圾清运、成品保护、材料搬运等不进入明细但计入总价的费用。

```json
{"name": "工程管理费", "amount": 5800.0, "raw": "工程管理费 8% 5800"}
```

## stats 统计

| 字段 | 说明 |
|---|---|
| item_count | 明细条数 |
| line_items_total | 明细合价之和 |
| other_fees_total | 其他费用之和 |
| discount_total | 优惠/折扣绝对值之和 |
| computed_total | 明细 + 其他费用 − 优惠 |
| declared_total | 报价单自带合计行；没有则为 null |
| unit_price_per_area | 总价 ÷ 面积 |

## raw_text

报价单全文。用于提取付款比例、合同条款等表格外的信息。

## 解析失败时

若无法识别表格，`meta.parse_mode = "needs_manual_structuring"`，`meta.parse_confidence = "none"`。此时不要直接调用审核脚本，应先把报价单整理成包含以下表头的 CSV/Markdown 表格：

```
序号,项目名称,单位,数量,单价,合价,工艺说明
```

## 手工整理要求

- 一行一个可计价项目，不要把多个工序塞进一行
- 分类标题单独成行，单位/数量/单价/合价留空
- 合计、优惠、管理费单独成行
- 金额保留原始数字，不要先做四舍五入
- 图片/PDF 中看不清的数字标注为“模糊”，不要猜