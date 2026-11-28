# 通用提取器接管与 Excel 一致性改造方案

更新时间：2026-11-28
文档状态：**已被阶段性方案取代，仅保留为背景、基线和验收参考。**

> 本文早期的“阶段 0 -> 阶段 1 -> ... -> 阶段 6”实施顺序不再作为执行依据。
> 正式实施顺序以 [通用提取器分层改造总方案](通用提取器分层改造总方案.md) 为准：
>
> `阶段 2A -> 阶段 1 -> 阶段 2B -> 阶段 3`
>
> 原因是 GUI/API/Excel 是最终消费者，必须先冻结 `ResultProducer -> UnifiedResultEnvelope -> ResultViewModel`
> 输出契约；再让 DataOrganizer 和旧发行人输出端实现同一个接口；最后才切换生产链和完成通用提取器。
>
> `overview.md` 的同步修订要求、阶段验收门槛和旧发行人输出端改造细则，分别见：
>
> - [阶段 2：统一结果与GUI分层方案](阶段2-统一结果与GUI分层方案.md)
> - [阶段 1：AmountFact唯一数据入口改造方案](阶段1-AmountFact唯一数据入口改造方案.md)
> - [阶段 3：通用提取器完善方案](阶段3-通用提取器完善方案.md)
目标版本：1.0.18 后续迭代
验收裁判：`中国人寿：中国人寿2024年年度报告.pdf`、`中国人寿：中国人寿2025年年度报告.pdf`

## 1. 目标与边界

### 1.1 最终目标

所有上传文件统一走以下唯一生产链路：

```text
文件
  -> 共享文档预处理（读取、目录定位、目标 OCR、页面质量）
  -> GenericExtractionPipeline
  -> TableGrid / AmountCell / AmountFact
  -> DataOrganizer
  -> catalog / records / relations / note diagnostics / coverage
  -> 现有 UI、JSON、Excel 导出
```

要求：

- `app.process()` 不再选择“已知发行人分析器”；
- `analysis_engine.analyze`、`report_adapters.analyze`、`note_reconciliation.analyze` 和旧 `ExtractionPipeline` 不再进入生产调用链；
- 已知发行人分析代码保留，仅用于历史基线生成、差异审计和测试，不用于生产结果；
- 通用提取失败时不回退到已知发行人路线，文件标记失败并保留诊断；服务本身必须继续正常运行；
- 数据组织器只消费通用提取器产出的 `AmountFact`、`TableGrid`、`StatementSection` 和 `PendingAmount`，不得重新解析 PDF；
- 最终以两份中国人寿年报的完整 Excel 工作簿作为裁判，要求语义内容与现有已知路线一致。

### 1.2 “Excel 一致”的定义

一致不仅是“能导出文件”，而是：

- 工作表名称一致；
- 每张工作表表头一致；
- 每张工作表数据行数一致；
- 行顺序一致；
- 每一行的字段值一致；
- 检查项 ID、类别、口径期间、计算值、披露值、差异、结论、证据页码和原文位置一致；
- 附注诊断、候选金额、来源定位、覆盖边界和合理性分析一致；
- 仅忽略导出时间、任务 ID、运行时路径等动态字段；
- 不比较 Excel 样式、列宽、文件二进制哈希等展示层属性。

## 2. 当前基线

使用当前已知发行人路线实测，两份人寿年报的结果为：

| 年报 | 页数 | 主表结果 | 附注结果 | 总结果 | 数字核对数据行 | 合理性分析数据行 | 工作表数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 中国人寿 2024 | 256 | 134 | 138 | 272 | 123 | 70 | 14 |
| 中国人寿 2025 | 228 | 83 | 107 | 190 | 112 | 45 | 14 |

其中主表结果按引擎拆分：

- 2024：自动筛查 64，同比变动筛查 70；
- 2025：自动筛查 38，同比变动筛查 45。

附注结果按引擎拆分：

- 2024：附注主表核对 57，附注内部勾稽 2，附注配对待确认 79；
- 2025：附注主表核对 68，附注内部勾稽 6，附注配对待确认 33。

以上数字用作实施过程的中期检查点；最终仍以逐单元格语义比较为准。

同一两份样本当前通用提取器的状态为：

| 年报 | 表格候选 | 分区 | AmountFact | 待确认单元格 |
| --- | ---: | ---: | ---: | ---: |
| 中国人寿 2024 | 183 | 31 | 253 | 7588 |
| 中国人寿 2025 | 162 | 35 | 161 | 6515 |

这说明通用提取器已经能够产出部分主表事实，但存在大量伪表格、分区错误、概念未匹配和未绑定单元格，距离可组织的稳定事实层仍有明显差距。

## 3. 模块改造

### 3.1 新增共享文档预处理

新增 `audit_core/extraction/preparation.py`，从旧 `ExtractionPipeline.run()` 中提取与发行人无关的预处理能力：

```python
@dataclass
class PreparedDocument:
    pages: list[dict]
    navigation: dict
    candidate_regions: list
    quality_report: dict

def prepare_document(path, pages):
    ...
```

职责：

- 目录定位；
- PDF 页差推导；
- 主表目标页识别；
- 目标页 OCR；
- 候选区域发现；
- 页面读取质量记录。

不包含：

- 发行人判断；
- 主表勾稽；
- 附注核对；
- 合理性分析；
- Excel 结果生成。

`app.process()` 在调用通用提取器之前先执行该步骤，确保通用提取器可以消费 OCR 后的 `raw`、`text` 和 `words`。

### 3.2 加固 GenericExtractionPipeline

修改范围：

- `audit_core/extractor/grid.py`
- `audit_core/extractor/headers.py`
- `audit_core/extractor/sections.py`
- `audit_core/extractor/facts.py`
- `audit_core/extractor/pipeline.py`
- `audit_core/contracts/document.py`

必须完成：

1. 支持 OCR 后词坐标，而不是只依赖文字层数字；
2. 单页允许多个表格区域；
3. 表头缺失时允许从相邻页明确继承，但必须记录 `continuation_of`；
4. 根据表题、口径、续页关系拆分 `StatementSection`，不能仅按“报表类型相邻”合并；
5. 正确处理 `合并`、`母公司`、`公司` 口径；
6. 正确处理同一年度重复列，例如 `2022` 与 `2022年初`；
7. 识别重述列并写入事实；
8. 保留行标签、行层级、注号、表题、表 ID、行号、列号和表头；
9. 单独出现的 `-`、`－`、`—` 不得作为有效金额事实；
10. 正文中出现“利润表”等字样不能单独构成报表标题；
11. 每个 `AmountFact` 必须保留可组织、可追溯的元数据。

建议扩展 `AmountFact.evidence`，至少包含：

```json
{
  "raw_label": "资产总计",
  "statement_type": "资产负债表",
  "table_id": "GT-...",
  "table_title": "合并资产负债表",
  "row_index": 12,
  "column_index": 0,
  "column_headers": ["2024年12月31日"],
  "restatement": "unknown",
  "note_reference": "8",
  "bbox": [1, 2, 3, 4]
}
```

这样数据组织器不需要再解析 PDF，也不需要猜测事实来自哪张表、哪一行、哪一列。

### 3.3 新增 DataOrganizer

新增包：

```text
audit_core/organizer/
  __init__.py
  pipeline.py
  fact_book.py
  catalog.py
  relations.py
  movement.py
  notes.py
  coverage.py
  result_adapter.py
  models.py
```

#### `fact_book.py`

职责：

- 按 `(statement_type, scope, canonical_period, currency, unit)` 建立事实索引；
- 按标准科目 ID、原始标签和同义词索引；
- 同一键下若出现多个事实，使用来源、表头、注号和置信度约束判断；不能唯一确定时进入待确认；
- 禁止用目标金额反推科目或候选。

#### `catalog.py`

从 `TableGrid`、`StatementSection` 和 `AmountFact` 构造兼容现有 Excel 的报表目录：

- 报表名称；
- 口径；
- 年度列顺序；
- 币种；
- 金额单位；
- PDF 页范围；
- 是否可自动检查。

目录不得按公司名生成。

#### `relations.py`

新增 `config/generic_relation_rules.json`，规则只按报表类型和科目触发，不按公司名触发。

每条规则至少包含：

```json
{
  "id": "BS01",
  "statement": "资产负债表",
  "description": "资产总计 = 负债合计 + 股东权益合计",
  "target": "assets_total",
  "operands": [
    {"concept": "liabilities_total", "sign": 1},
    {"concept": "equity_total", "sign": 1}
  ],
  "formula_display": "负债合计 + 股东权益合计",
  "min_present_operands": 2,
  "tolerance": 1
}
```

组织器执行规则时：

- 期间、口径、币种和单位必须完整；
- 同一组事实必须唯一；
- 计算值与披露值分开保存；
- 差额单独保存；
- 不满足条件时生成明确的 `evidence_insufficient` 结果或覆盖记录；
- 结果 ID、描述和公式应能映射为现有 Excel 格式。

第一阶段需覆盖中国人寿两份年报主表涉及的规则，包括：

- BS01、BS02、BS03、BS06；
- PL01 至 PL07；
- CF01 至 CF05。

#### `movement.py`

从事实层执行相邻年度变动筛查：

- 按同一报表、同一口径配相邻年度；
- 仅比较完整年度列；
- 高于 100% 时生成待复核结果；
- 结果 ID、描述、证据和顺序尽量保持与现有路线一致；
- 不得重新扫描 PDF 文本。

#### `notes.py`

附注核对只能消费事实，不再调用 `note_reconciliation.analyze()`。职责：

1. 从主表事实保留的 `note_reference` 建立引用；
2. 从附注表题、注号路径和附注事实建立候选集合；
3. 按注号、科目、口径、期间、币种和单位唯一匹配；
4. 主表事实和附注事实金额比较；
5. 明确列出的多个小计使用事实组成关系核对；
6. 无法唯一匹配时生成现有格式的 `附注配对待确认` 结果、候选和原因码；
7. 不得用主表金额反向选择附注行。

附注结果需要兼容现有 Excel 的：

- `解析诊断`；
- `候选金额`；
- `数字核对`；
- `来源定位`；
- `覆盖边界`。

#### `coverage.py`

输出稳定覆盖统计：

- 已识别报表；
- 已绑定事实；
- 应执行规则；
- 已执行规则；
- 证据不足规则；
- 未覆盖报表；
- OCR/表格/表头/期间/口径/币种/单位失败原因。

#### `result_adapter.py`

将组织器领域结果转换成现有 UI 和 Excel 使用的兼容字典，至少包含现有字段：

```text
id, source_id, source_name, category, scope, description, formula,
calculated, disclosed, arithmetic_difference, status, severity,
evidence, evidence_count, confidence, review, engine, currency, unit,
resolution_status, reason_code, reconciliation_status, candidates
```

在迁移第一阶段保持 `app.export()` 不变。也就是说，先保证数据组织器生成兼容结果，再迁移导出层，避免同时改动提取和展示造成无法定位差异。

### 3.4 修改 app.process()

生产流程改为：

```python
pages = extract(input_path)
prepared = prepare_document(input_path, pages)
generic = GenericExtractionPipeline(terminology).run(
    path=input_path,
    source=source,
    meta=meta,
    pages=prepared.pages,
)
organized = DataOrganizer(terminology).run(
    generic=generic,
    source=source,
    meta=meta,
)
source.update(organized.as_source_payload())
attach_reconciliation_result(source, organized.results)
```

要求：

- 删除 `extraction_mode` 下调用旧 `ExtractionPipeline` 的分支；
- 删除 `engine_for_company()` 和 `engine is None` 分支；
- 不再调用 `analyze_notes()`；
- 不再在通用提取失败后回退到已知发行人分析；
- `app.py` 不再导入 `analysis_engine`、`report_adapters.analyze`、`MOVEMENT_ENGINE` 或 `note_reconciliation.analyze`；界面需要的“同比变动筛查”字符串改为由组织器常量提供；
- 通用提取或组织器异常时：
  - 当前文件状态设为 `failed`；
  - 保存异常和诊断；
  - 不中断 HTTP 服务；
  - 其他文件继续处理；
- extraction 模式仍保留现有提取记录视图，由组织器从事实生成兼容记录；
- reconciliation 模式继续使用现有 `results`、`catalog` 和 Excel 导出接口。

### 3.5 已知发行人代码的处理

保留：

- `analysis_engine.py`
- `report_adapters.py`
- `note_reconciliation.py`
- `audit_core/extraction/pipeline.py`
- `config/report_adapter_rules.json`
- `config/note_aliases.json`

但生产代码不得导入或调用。

建议：

- 文件头增加 `LEGACY / BASELINE ONLY` 注释；
- 新增静态测试，扫描 `app.py` 和 `audit_core/organizer` 的 import，禁止引用上述旧分析入口；
- 旧代码只允许被 `tests/legacy_baseline.py` 或一次性基线生成脚本导入；
- `report_profiles.py` 可继续用于公司名称、年度和展示元数据识别，但不再用于选择分析引擎。

## 4. 实施顺序

> **注意：本节原有阶段顺序已失效，仅保留用于追溯早期设计。**
> 正式顺序为 `2A -> 1 -> 2B -> 3`：先统一最终消费者接口，再以 AmountFact 构建
> DataOrganizer，之后切换 GUI/生产链，最后完善通用提取器。
> 其中“阶段 0：冻结基线”的产物仍作为后续所有阶段的回归夹具保留。


### 阶段 0：冻结基线

1. 生成两份人寿年报的已知路线结果快照；
2. 保存语义化 JSON，而不是只保存二进制 Excel；
3. 同时保存 14 张工作表的表头和数据行；
4. 固定术语库、附注规则和适配规则 SHA-256；
5. 建立工作簿比较器。

建议基线目录：

```text
tests/fixtures/china_life/
  2024/
    catalog.json
    results.json
    workbook.json
  2025/
    catalog.json
    results.json
    workbook.json
```

### 阶段 1：共享文档预处理

- 提取旧流水线中的目录、OCR 和候选恢复能力；
- 通用提取器消费预处理后的页面；
- 验证中国人寿主表页识别、OCR 状态和页范围不变。

### 阶段 2：通用主表事实

- 修复报表拆分、口径、重述列、注号和事实元数据；
- 确保中国人寿 2024/2025 主表目录正确；
- 以事实和单元格为对象与基线核对，不要求此时 Excel 一致。

### 阶段 3：主表关系与合理性

- 实现通用关系规则；
- 实现同比变动筛查；
- 生成兼容结果；
- 验收 2024 自动筛查 64、同比 70；2025 自动筛查 38、同比 45；
- 验收主表相关 Excel 行内容一致。

### 阶段 4：附注组织

- 实现主表注号到附注事实的匹配；
- 实现附注内部小计；
- 生成候选、诊断和原因码；
- 验收附注引擎数量和状态与基线一致；
- 这是风险最高的阶段，应单独验收。

### 阶段 5：生产切换

- `app.process()` 只保留通用路径；
- 添加启动和无回退测试；
- 完整运行两份人寿年报；
- 全工作簿语义比较；
- 通过后再升级版本号。

### 阶段 6：清理与回归

- 保留旧分析代码但移出生产入口；
- 清理重复提取函数；
- 补充未知样本回归，例如中国人保；
- 运行全部测试和客户版本启动测试。

## 5. 测试方案

### 5.1 工具可打开测试

必须保留并扩展 `tests/test_startup.py`：

1. `app.py` 可正常导入，无循环导入和缺失依赖；
2. `create_local_server(0)` 可绑定随机端口；
3. 启动真实子进程后 `/api/health` 返回 `ready`；
4. 首页 `/` 返回 HTML；
5. 旧分析器导入或调用失败时，不影响服务启动；
6. 通用提取失败时只影响当前任务文件，不影响 `/api/health`；
7. 原有端口占用回退测试继续通过。

建议新增：

```python
def test_generic_route_does_not_call_legacy_analyzers(...)
```

用 mock 让以下函数一旦被调用就抛错：

```python
analysis_engine.analyze
report_adapters.analyze
note_reconciliation.analyze
ExtractionPipeline.run
```

上传中国人寿样本后仍应完成通用处理，证明生产路径没有隐式回退。

### 5.2 单元测试

新增 `tests/test_organizer.py`：

- 事实按报表、口径、期间、币种和单位正确分组；
- 同一科目多个候选时不自动选择；
- 目标金额不参与候选筛选；
- `-` 不生成金额事实；
- 重述年份可区分；
- 关系计算值、披露值和差额分开；
- 证据不足时生成明确原因；
- 结果字典与现有导出字段兼容。

新增或扩展 `tests/test_generic_extraction.py`：

- 合并与公司报表不合并为同一事实组；
- 跨页续表继承表头；
- 同页多表格；
- OCR 词坐标参与金额列绑定；
- 注号保留在事实元数据；
- 中国泰康类多行表头不影响列绑定。

### 5.3 中国人寿真实样本集成测试

新增 `tests/test_china_life_generic_regression.py`：

```text
读取 2024/2025 PDF
  -> prepare_document
  -> GenericExtractionPipeline
  -> DataOrganizer
  -> app.export
  -> 与冻结基线比较
```

分为三个门槛：

#### Gate A：主表事实一致

核对：

- 报表目录；
- 口径；
- 年度列；
- 主表页范围；
- 关系涉及科目的原始值；
- 事实页码和行号。

#### Gate B：主表结果和 Excel 主表部分一致

核对：

- 自动筛查结果数；
- 同比变动结果数；
- 结果 ID；
- scope；
- calculated；
- disclosed；
- arithmetic_difference；
- status；
- evidence page/text/value；
- 数字核对、合理性分析、来源定位对应行。

#### Gate C：完整工作簿一致

核对 14 张工作表：

```text
使用说明（仅忽略任务 ID 和导出时间）
检查汇总
批次汇总
扫描目录
覆盖边界
解析诊断
候选金额
数字核对
异常清单
合理性分析
数据提取明细
自动规则
新华范表参考
来源定位
```

每一张表要求：

- 表头一致；
- 行数一致；
- 行顺序一致；
- 单元格字符串值一致；
- 空值语义一致；
- 动态字段之外无差异。

建议比较器输出首个差异：

```text
sheet=数字核对 row=57 column=9
expected=143319
actual=142980
```

### 5.4 Excel 语义比较器

新增 `tests/helpers/workbook_compare.py`：

- 使用内存中的 `openpyxl.load_workbook`；
- 不比较二进制；
- 不比较样式、列宽和文件元数据；
- 标准化空值；
- 对 `使用说明` 只允许忽略：
  - 任务 ID；
  - 导出时间；
- 提供 `assert_workbook_equal(expected, actual)`；
- 每个失败附加工作表、行号、列号和期望/实际。

### 5.5 防回退测试

新增静态测试：

- `app.py` 不导入 `analysis_engine`；
- `app.py` 不导入 `report_adapters.analyze`；
- `app.py` 不导入 `note_reconciliation.analyze`；
- `audit_core/organizer` 不导入以上旧模块；
- 生产代码不包含 `engine_for_company` 分支；
- 通用提取异常不能触发已知路线。

### 5.6 全量回归

执行：

```bash
python -m unittest discover -s tests -v
```

要求：

- 原有启动、上传、导出、任务管理、术语和附注测试不破坏；
- 中国人寿 2024/2025 两个完整工作簿通过；
- 新华保险、友邦保险至少保持“可处理、可导出、工具可打开”；
- 中国人保作为未知样本验证通用链路不崩溃、不套用其他发行人规则；
- `python app.py --port 0` 后访问 `/api/health` 和首页成功；
- 打包后的客户版本仍能启动。

## 6. 验收标准

只有以下条件全部满足，才允许切换默认生产路径：

1. 所有上传文件只进入通用提取器；
2. 数据组织器只消费事实，不重新解析 PDF；
3. 生产代码不调用已知发行人分析器；
4. 通用提取失败不回退旧路线；
5. 两份中国人寿年报的完整 Excel 工作簿语义一致；
6. 工具可正常启动、健康检查成功、首页可打开；
7. 通用提取异常只影响当前文件；
8. 启动、上传、导出和打包回归全部通过。

## 7. 风险与处理

### 风险 1：附注候选和结果 ID 顺序不一致

处理：先冻结候选结构和排序规则，再把附注生成逻辑迁移为事实消费；不要以金额作为候选选择条件。

### 风险 2：主表目录被合并为一个大分区

处理：在 `sections.py` 中以表题、口径、续页关系作为分区键，禁止只按报表类型和相邻页码合并。

### 风险 3：通用提取器产生伪事实

处理：强化表格门槛，拒绝正文标题误判、独立短横线、数字密度过低和无效列对齐。

### 风险 4：OCR 不可用导致目标页无金额

处理：通用流水线记录明确失败原因；工具保持运行；不得回退旧分析路线。

### 风险 5：为追求 Excel 一致而重新引入公司分支

处理：规则只能按报表类型和科目触发；公司名仅用于展示元数据，不能决定提取器、规则或事实选择。中国人寿基线用于验证通用能力，不作为公司专用硬编码。
