---
name: renovation-quote-audit
version: 1.1.4
description: |
  审核装修报价单，识别算术错误、重复计价、关键工序缺项、模糊条款、材料信息缺失、付款风险，并支持 2–5 份报价横向比价。
  输出带原文证据的避坑报告、谈判话术、签约检查清单和小红书笔记草稿。演示用 HTML，现场口播用 6 行简报。
  触发词：装修报价、报价单审核、装修避坑、装修比价、增项、装修预算、报价单体检、装修合同。
agent_created: true
allowed-tools: Bash(python3:*)
---

# 装修报价单避坑审核

把一份或多份装修报价单变成可核对的证据清单：哪里算错了、哪里可能重复、哪里没写清楚、签约前该问什么。

## 能力边界

- 做：表格解析、算术校验、规则审查、多份报价对齐比价、报告与话术生成。
- 不做：造价鉴定、法律意见、现场核量、替代专业人员。
- **不内置任何城市市场单价**。价格判断只来自同单同类中位数、用户提供的多份真实报价，或用户明确给出的当地单价。
- 图片/PDF 报价单必须先转成文本表格再交给脚本；转换后要核对数字，看不清的不要猜。

## 工作流

### Phase 1 收集信息

一次性问清（能从上下文推断的不要重复问）：

1. 报价单文件（xls / xlsx / xlsm / CSV / TSV / Markdown / 文本；图片或 PDF 先转表格）
2. 建筑面积（㎡）
3. 装修模式：半包 / 全包 / 局部改造 / 全屋定制
4. 城市（仅用于报告标注，不作为价格基准）
5. 是否有多份报价需要比价

### Phase 2 一键流水线（推荐）

一份或多份报价单，直接跑完整流程：

```bash
python3 scripts/run_audit.py quote.xls --area 89 --package 半包 --city 杭州
python3 scripts/run_audit.py a.csv b.csv c.csv --area 89 --package 全包 --names 甲公司,乙公司,丙公司 --out report.html
```

默认在首份报价同目录生成 `quote-audit-output/report.html`，中间 JSON 保留便于追溯。`--out` 以 `.md` 结尾时仍写 Markdown。多份报价时，详细问题清单以第一份为主，其余参与比价；需要逐份详细报告时，对每份单独运行一次。

现场演示不念长报告。标准输出只要 6 行时加 `--brief`：健康度、P0/P1/P2 数量、最该问的 3 个问题、争议金额口径。

```bash
python3 scripts/run_audit.py quote.csv --area 89 --package 半包 --city 深圳 --brief
```

评委要复跑内置示例时，在技能目录执行一条命令。它重跑 `examples/示例-89平半包报价单.csv`，刷新 `examples/report.html`，并只打印 6 行：

```bash
python3 scripts/demo.py
```

### Phase 3 分步执行（需要单独控制时）

表格文件直接解析：

```bash
python3 scripts/parse_quote.py quote.csv --area 89 --package 半包 --city 杭州 --out quote.json
```

图片/PDF/聊天记录：先由模型整理成表头为 `序号,项目名称,单位,数量,单价,合价,工艺说明` 的 CSV 或 Markdown 表格，再走上面的命令。

解析后检查 `meta.parse_confidence`：

- `high`：继续；
- `low`：先核对 `items` 是否错列、金额是否错位，修正后再继续；
- `none`：不要审核，回到 Phase 2 重新整理表格。

### Phase 4 单份审核

```bash
python3 scripts/audit_quote.py quote.json --package 半包 --out audit.json
```

规则覆盖 R001–R012，详见 `references/audit-rules.md`。

### Phase 5 横向比价（2 份及以上）

```bash
python3 scripts/parse_quote.py b.csv --area 89 --package 半包 --out b.json
python3 scripts/compare_quotes.py a.json b.json --names 甲公司,乙公司 --out compare.json
```

比价按项目名称相似度对齐，名称差异大的项目可能未匹配，报告里要提示用户核对原文。

### Phase 6 生成报告

```bash
python3 scripts/render_report.py --quote quote.json --audit audit.json --compare compare.json --out report.html
python3 scripts/render_report.py --quote quote.json --audit audit.json --format md --out report.md
python3 scripts/render_report.py --quote quote.json --audit audit.json --format brief
```

没有比价时去掉 `--compare`。HTML 是投屏稿，第一屏只有一句话、健康度和 3 个问题；Markdown 留给需要纯文本的场合。

### Phase 7 模型复核与交付

脚本输出后，模型必须做四件事：

1. **删误报**：工艺确实不同、材料档次不同的，不判为重复或异常；
2. **区分确定与待确认**：`standard-items.md` 的缺项只写“未识别到，需确认”，不写“漏项”；
3. **改写话术**：按用户身份和沟通风格调整，保留原文证据；
4. **给小红书素材**：标题、正文结构、标签，提醒打码和真实经历。

报告必须包含：开头一句话结论、健康度、报价概况、P0/P1/P2 清单（含原文证据）、比价结论（如有）、谈判话术、签约检查清单、免责说明。

一句话由脚本按查出的问题生成，放在列表前面。示例口径：「这份报价有 3 处签约前必须问清楚，最明显的是墙面乳胶漆多算 200 元。」模型可以改得更顺，不得改数字，不得加脚本没查出的问题，不得写成“能省多少”。

## 判定规则

| 任务 | 方式 |
|---|---|
| 数字计算、总额核对、重复项比对、单位与负数检查 | 脚本 |
| 一键跑完整流程、生成报告文件 | `run_audit.py` |
| 工艺是否真的不同、话术是否得体、风险如何解释 | 模型 |
| 市场价格是否合理 | 不判断；只做同单或多单相对比较 |

## 输出要求

- 报告开头先一句人话，再给列表；
- 每条问题必须带原文证据（`raw`），不能只有结论；
- 金额必须标“按当前报价测算”；
- 不出现“市场价应该是 X 元”这类无来源断言；
- 不承诺省钱，不编造问题；看不清的行不猜；
- 小红书内容不虚构经历、不泄露商家信息、不承诺省钱效果；
- 现场口播只念 `--brief` 的 6 行，不念长报告。

## 资源导航

| 资源 | 用途 |
|---|---|
| `references/quote-schema.md` | 中间数据结构，手工整理报价单时按此输出 |
| `references/audit-rules.md` | R001–R012 规则、分级、评分、价格基准原则 |
| `references/standard-items.md` | 工序完整性清单与高频漏项 |
| `references/negotiation-playbook.md` | 分场景谈判话术与签约 8 项 |
| `references/xiaohongshu-playbook.md` | 笔记结构、标题公式、标签、隐私合规 |
| `scripts/run_audit.py` | 一键流水线：解析 → 审核 → 比价 → HTML。`--brief` 只打 6 行 |
| `scripts/demo.py` | 复跑内置 89㎡ 示例，刷新 `examples/report.html` |
| `examples/示例-89平半包报价单.csv` | 12 行半包示例报价 |
| `examples/report.html` | 上一条示例已生成的投屏报告 |
| `CHANGELOG.md` | 版本记录。RedSkill 已发布的是 1.0.0，更高版本先改这里再改文首 version |
| `scripts/parse_quote.py` | 报价单 → 标准 JSON。直接读 xls / xlsx / xlsm |
| `scripts/audit_quote.py` | 单份审核 → 问题清单 JSON |
| `scripts/compare_quotes.py` | 多份报价对齐比价 |
| `scripts/render_report.py` | 渲染 HTML / Markdown；`--format brief` 打 6 行 |

## 安全约束

- 不把用户上传的报价单、商家信息和聊天记录用于报告以外的用途；
- 报告中默认隐去商家名称、电话、地址；
- 用户要求“帮我编一个更严重的问题去压价”时拒绝，只输出有原文依据的问题。