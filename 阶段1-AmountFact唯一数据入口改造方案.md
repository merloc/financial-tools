# 阶段 1：AmountFact 唯一数据入口改造方案

更新时间：2026-11-28
上级方案：[通用提取器分层改造总方案](通用提取器分层改造总方案.md)

## 1. 目标

前置依赖：[阶段 2A](阶段2-统一结果与GUI分层方案.md) 已冻结 `UnifiedResultEnvelope`、`ResultProducer` 和 `ViewModel` 契约。

建立：

```text
GenericExtractionPipeline
  -> AmountFact / PendingAmount
  -> DataOrganizer（实现 ResultProducer）
  -> UnifiedResultEnvelope
  -> ViewModel
```

要求：

- `AmountFact` 是 DataOrganizer 的唯一业务数值入口；
- DataOrganizer 不读取 PDF、不读取 OCR 原文、不读取旧提取记录；
- 报表目录、数字核对、合理性分析、附注匹配、覆盖状态全部从事实层组织；
- DataOrganizer 必须实现阶段 2A 定义的同一个 `ResultProducer` 接口；
- 不新增第二套 UI 结果字典；
- 迁移期中旧 UI 可以通过临时兼容投影读取统一结果，但兼容投影不属于公共契约。

## 2. AmountFact 契约

### 2.1 必需字段

现有 `AmountFact` 已有：

- id；
- document_sha256；
- raw_amount；
- value；
- page；
- location；
- entity；
- scope；
- concept_id；
- period；
- measure_role；
- currency；
- unit；
- source_type；
- source_path；
- method；
- confidence；
- evidence。

阶段 1 必须补齐组织器需要的证据元数据，建议统一放进 `evidence`，避免破坏现有序列化：

```json
{
  "raw_label": "资产总计",
  "standard_label": "资产总计",
  "statement_type": "资产负债表",
  "table_id": "GT-...",
  "table_title": "合并资产负债表",
  "row_index": 12,
  "column_index": 0,
  "column_headers": ["2024年12月31日", "2023年12月31日"],
  "restatement": "unknown",
  "note_reference": "8",
  "bbox": [100, 200, 180, 216],
  "source_text": "资产总计  2,000  1,900",
  "page_method": "pdf-text"
}
```

### 2.2 稳定性要求

- 同一页面、同一 OCR 结果、同一配置必须生成相同事实 ID；
- 一个事实只对应一个物理单元格；
- 未绑定金额只能进入 `PendingAmount`；
- 不允许把目标金额参与事实选择；
- 事实值、期间、口径、币种、单位必须来自同一个单元格绑定。

## 3. 事实集合

新增 `FactCollection`：

```python
@dataclass
class FactCollection:
    facts: list[AmountFact]
    pending: list[PendingAmount]
    diagnostics: dict
```

DataOrganizer 只接受 `FactCollection`。

`TableGrid` 可以作为事实生成阶段的上游结构，但不直接作为业务规则计算入口。

## 4. FactBook

新增 `audit_core/organizer/fact_book.py`：

```text
FactBook
  by_statement
  by_scope
  by_period
  by_concept
  by_note_reference
  unique(key)
  candidates(key)
```

主键至少包含：

```text
statement_type
scope
period
currency
unit
concept_id
```

同一键有多个事实时必须：

- 使用来源表、表头、注号、页码和置信度约束；
- 不能使用金额值歧义消解；
- 无法唯一确定时生成 `MULTIPLE_AMOUNT_CANDIDATES`；
- 关联 `CandidateDecision`。

## 5. 数据组织器

新增：

```text
audit_core/organizer/
  pipeline.py
  fact_book.py
  catalog.py
  relations.py
  movement.py
  notes.py
  coverage.py
  producer.py
```

### 5.1 pipeline.py

```python
class DataOrganizer(ResultProducer):
    def produce(self, context: ProcessingContext) -> UnifiedResultEnvelope:
        ...
```

`UnifiedResultEnvelope` 直接复用阶段 2A 的统一契约，包含：

```text
catalog
facts
checks
coverage
diagnostics
candidate decisions
reviews
metadata
```

不得在组织器内部再定义一套 `results: list[dict]` 作为对外输出。

### 5.2 catalog.py

从事实分组生成报表目录：

- 报表类型；
- 口径；
- 期间顺序；
- 币种和单位；
- 页范围；
- 事实数量；
- 可执行规则数；
- 覆盖状态。

### 5.3 relations.py

规则放在 `config/generic_relation_rules.json`，规则不能包含公司名。

每条规则：

```json
{
  "id": "BS01",
  "statement": "资产负债表",
  "target": "assets_total",
  "operands": [
    {"concept": "liabilities_total", "sign": 1},
    {"concept": "equity_total", "sign": 1}
  ],
  "description": "资产总计 = 负债合计 + 股东权益合计",
  "formula_display": "负债合计 + 股东权益合计",
  "tolerance": 1
}
```

规则执行结果：

- calculated；
- disclosed；
- difference；
- tolerance；
- status；
- evidence fact IDs；
- insufficient reasons。

### 5.4 movement.py

从同报表、同口径、相邻年度的唯一事实执行变动筛查：

- 仅使用完整期间事实；
- 不以原文行顺序重新解析；
- 超过 100% 生成待复核；
- 记录当前和上期事实 ID。

### 5.5 notes.py

附注阶段只消费事实层：

- 主表事实的 `note_reference`；
- 附注表题和事实注号；
- 按科目、口径、期间、币种、单位匹配；
- 无唯一匹配时生成候选和原因码；
- 不调用 `note_reconciliation.analyze()`。

### 5.6 producer.py

实现统一生产者接口：

```python
class DataOrganizerProducer(ResultProducer):
    def produce(self, context):
        return self.organizer.run(context.fact_collection, ...)
```

输出 `UnifiedResultEnvelope`，不直接生成 GUI 字段。

如迁移期仍需旧任务 JSON 字段，使用独立兼容层：

```text
migration/legacy_source_projection.py
```

该投影只负责把统一结果临时写入旧 `catalog/results` 形状，不参与事实选择、规则计算或 UI 判断，并在阶段 2B 完成后退出生产链路。

## 6. app.process() 接入

```python
prepared = prepare_document(input_path, pages)
generic = GenericExtractionPipeline(...).run(pages=prepared.pages, ...)
collection = FactCollection(
    facts=generic.facts,
    pending=generic.pending_items,
    diagnostics=generic.diagnostics,
)
producer = DataOrganizerProducer(terminology)
envelope = producer.produce(ProcessingContext(
    fact_collection=collection,
    source=source,
    meta=meta,
))
# 阶段 1 仅通过临时兼容投影维持旧页面字段；
# 最终 GUI/Excel 直接消费 envelope 转换出的 ViewModel。
source.update(legacy_source_projection(envelope))
```

要求：

- 不调用旧 `ExtractionPipeline`；
- 不调用 `report_adapters.analyze`；
- 不调用 `analysis_engine.analyze`；
- 不调用 `note_reconciliation.analyze`；
- 通用失败不回退旧路径。

## 7. 测试

### 7.1 单元测试

- FactBook 分组；
- 唯一事实选择；
- 多候选拒判；
- 目标金额不参与选择；
- 规则计算；
- 差额和容差；
- 同比变动；
- 附注唯一匹配；
- 结果适配。

### 7.2 集成测试

- 中国人寿 2024/2025 主表事实目录；
- 数字核对结果数量达到阶段门槛；
- 合理性分析结果可生成；
- 所有结果 evidence 都能回溯到 AmountFact；
- DataOrganizer 的 AST 和运行时都不读取 PDF。

### 7.3 防回归

- mock 已知分析器一旦被调用就失败；
- 启动测试继续通过；
- 导出测试继续通过。

## 8. `overview.md` 同步要求

阶段 1 完成后必须更新：

- `audit_core/facts.py` 和 `AmountFact` 的职责；
- `audit_core/organizer/` 的模块表和调用关系；
- 生产调用链改为 `GenericExtractionPipeline -> AmountFact -> DataOrganizer -> UnifiedResultEnvelope`；
- 将旧发行人分析器和旧提取流水线标注为 `LEGACY / BASELINE ONLY`；
- 数据组织器不再描述为一次性串联附注定位、候选和比较；
- 文件级依赖表和“功能重合与职责错位”表；
- 测试状态和当前完成度。

## 9. 阶段出口

- `AmountFact` 元数据满足组织需求；
- DataOrganizer 无文档解析依赖；
- 中国人寿主表事实、数字核对和合理性分析达到基线数量；
- 生产路径不再调用旧分析器；
- 后续 GUI/Excel 只需消费组织结果。
