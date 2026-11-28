# 代码功能分区与主要调用关系总览

- 梳理日期：2026-11-28
- 当前版本：1.0.18（阶段 2A、阶段 1 已完成；阶段 2B 实施中；通用附注提取接管留待阶段 3）
- 范围：当前“勾稽关系”工作区的生产代码。测试、年报样本、样板、产出数据和构建产物不计入功能主体。
- 参考文档：F:\codex cli\openarm-next-overview\overview.md
- 通用提取专项方案：通用年报高质量提取方案.md

## 0. 阶段 2A 实施结果（已完成）

- 统一契约：`audit_core/contracts/results.py` 已定义 `CheckResult`、`ReviewDecision`、`UnifiedResultEnvelope`、`ProcessingContext` 和 `ResultProducer`。
- 迁移入口：旧发行人分析结果先交给 `migration/legacy_result_adapter.py`，再统一生成 envelope；适配器不按公司名分支。
- 查询与视图：`application/query_service.py` 从 envelope 完成筛选、稳定编号、详情和覆盖状态，生成 `presentation/view_models.py` 的 Task/Result/Detail/Coverage ViewModel。
- 复核：`application/review_service.py` 独立保存 `ReviewDecision`，原始 `conclusion`、金额和证据不被覆盖，重新处理时通过稳定结果 key 恢复。
- 最终消费者：GUI 只读取 `/api/tasks/{id}/view` 和 ViewModel；Excel/JSON 由同一 ViewModel 生成。
- 兼容投影：`source["catalog"]`、`source["results"]`、`source["reconciliation_result"]` 仅由统一 envelope 派生，供旧接口和迁移比较使用，不再作为新业务输入。
- 已完成验收：全量自动测试通过；中国人寿 2024/2025 真实样本经旧分析器→适配器→ViewModel→Excel 后，结果数量、顺序、规则 ID、结论、金额和证据数一致，两年工作簿均保持 14 张工作表。
- 后续边界：前端彻底拆分和删除兼容投影仍属于阶段 2B/阶段 3。

## 0.2 阶段 2B 目标态（实施中，2026-11-28）

本节只描述本次实施目标，完成前不得把下列目标写成“当前事实”。

目标：
- `app.py` 只保留启动、端口回退、HTTP 路由、静态文件和依赖装配；任务生命周期与处理编排移入 `application/`。
- 新增 `application/task_service.py` 和 `application/processing_service.py`，分别负责任务持久化/列表/关闭/清理，以及文档提取、AmountFact 生产、DataOrganizer 编排和复核恢复。
- 生产任务只保存 `result_envelope`、`review_decisions`、事实与提取诊断；不再写入 `catalog`、`results`、`reconciliation_result` 兼容投影。旧任务仍由 `migration/legacy_result_adapter.py` 按需读取。
- `/view`、复选框、Excel 和 JSON 仍只消费 `UnifiedResultEnvelope -> ViewModel`；旧接口在需要时从 envelope 生成一次性兼容响应，不回写任务。
- 前端拆分为 `api_client.js`、`task_store.js`、`selectors.js`、`renderers/*` 和 `main.js`，删除 `app.js`/`app_ext.js` 对 `render`、`renderRows`、`detail` 的 monkey patch。
- 提取模式使用独立显式视图，不通过覆盖审核视图进入；审核视图与提取视图由单一状态机选择。
- 阶段 2B 不替换 `legacy_note_fact_producer`，也不解决通用附注发现、跨页续表和完整工作簿语义对齐；这些仍属于阶段 3。

实施边界：
- `DataOrganizerProducer` 是唯一生产结果生产者；旧发行人分析器不进入新任务生产链。
- `FactBook` 仍是 DataOrganizer 内部索引；GUI/API/Excel 不读取 AmountFact。
- 复核决定独立存储；视图通过 envelope 中的 `ReviewDecision` 反映状态。
- 完成条件：无 monkey patch、无生产兼容投影、页面/API/Excel 同源、启动测试和全量回归通过。

## 0.1 阶段 1 实施结果（已完成，2026-11-28）

本阶段已把生产数值入口收敛到 `AmountFact`，当前调用链为：

```text
GenericExtractionPipeline
  -> 主表 AmountFact
legacy_note_fact_producer
  -> 附注 AmountFact
  -> FactCollection
  -> FactBook
  -> DataOrganizer
  -> UnifiedResultEnvelope
  -> ViewModel
```

落地文件与职责：

- `audit_core/facts.py`：`AmountFact` 证据元数据、`FactCollection` 和兼容投影；
- `audit_core/organizer/`：`FactBook`、报表目录、规则关系、同比变动、附注事实匹配、覆盖状态、`DataOrganizer` 与 `DataOrganizerProducer`；
- `config/generic_relation_rules.json`：不含公司名的通用关系规则；
- `config/terminology.default.json`：只读的内置术语知识库；
- `terminology.overrides.json`：可选的显式覆盖层，只声明别名、禁用项或新增术语；加载器不创建、不改写、不自动合并旧完整快照；
- `migration/legacy_source_projection.py`：只把统一 envelope 投影为旧任务字段，不参与事实选择或业务计算；
- `migration/legacy_note_fact_producer.py`：临时调用 `note_reconciliation.analyze()`，只使用其附注表、行定位和列示方向证据生成附注 `AmountFact`；旧 `status/calculated/difference/conclusion` 全部丢弃，最终检查由 DataOrganizer 重新计算；
- `app.py`：生产链切换到通用提取器、附注事实迁移层和 DataOrganizer；旧主表分析器、旧提取流水线和旧附注检查结果退出生产调用链。

当前兼容边界：

- 旧 `catalog`、`results`、`reconciliation_result` 仍可由兼容投影生成，供阶段 2B 前的旧接口读取；
- 旧主表分析器和旧提取流水线只保留为基线/回归代码；旧附注分析器只允许作为临时事实定位器，生产任务失败时不得回退到其检查结果；
- 阶段 1 不承诺完整工作簿语义与旧分析器一致；完全脱离旧附注分析器的事实提取属于阶段 3。

阶段 1 验收结果：

- 单元/集成测试覆盖 `FactCollection`、`FactBook`、多候选拒判、来源约束、关系容差、同比变动、附注匹配、ResultProducer、生产链禁用旧分析器和 ViewModel/Excel 消费链；
- 中国人寿 2024：615 条主表事实 + 450 条附注事实 = 1,065 条 FactBook 事实；68 条主表数字核对、57 条同比、50 条附注主表核对、2 条附注内部勾稽；
- 中国人寿 2025：397 条主表事实 + 680 条附注事实 = 1,077 条 FactBook 事实；53 条主表数字核对、39 条同比、67 条附注主表核对、6 条附注内部勾稽；
- 所有公开检查结果均带 `fact_id` 证据；无法唯一执行的规则不进入结果列表，原因记录在 `organizer.relation_gaps` 或 `organizer.note_link_gaps`；
- 2025 旧链路中的 68 条附注主表核对有 1 条主表金额为“–”，该物理单元格按契约只能进入 PendingAmount，不能作为 AmountFact 生成核对，因此新链路生成 67 条可追溯的附注主表核对；
- `note_reconciliation.analyze()` 返回的旧检查结果不进入 envelope；附注主表核对和内部勾稽均由 DataOrganizer 从 FactBook 重新计算。

## 1. 总体结论

当前工具在阶段 2A 与阶段 1 完成后按稳定层次组织：

1. 文档层与提取层：读取文件、恢复表格、生成 `AmountFact`；
2. 组织与核对层：主表规则、附注匹配、数字核对和合理性分析；
3. 复核层：独立 `ReviewDecision`；
4. 展示与导出层：`UnifiedResultEnvelope -> ViewModel -> GUI/API/Excel`；
5. 启动与传输层：任务、HTTP、端口、静态文件和桌面入口。

当前生产 producer 是 `DataOrganizer`。旧发行人主表分析器、旧 `ExtractionPipeline`、`analysis_engine.analyze` 和 `report_adapters.analyze` 不在生产调用链中。过渡期内，`migration/legacy_note_fact_producer.py` 是唯一允许调用 `note_reconciliation.analyze()` 的边界，只使用附注表、行定位和列示方向证据生成附注 `AmountFact`；旧检查状态、差异和结论全部丢弃。

按目标职责，仍应稳定为四个业务分区：

| 分区 | 核心职责 | 允许输出 | 禁止输出 |
| --- | --- | --- | --- |
| 1. 提取器 | 读取文档，定位主表，恢复表格与金额，记录证据 | 页面、章节、表格、金额、`AmountFact`、数据质量 | 一致、不一致、已解释等审核结论 |
| 2. 数据组织器 | 从 `FactBook` 建立报表目录、事实选择、附注匹配、覆盖状态和候选决策 | 目录、检查结果、覆盖率、`CandidateDecision`、`UnifiedResultEnvelope` | 读取 PDF/OCR、旧提取记录或按金额值挑选候选 |
| 3. 数字核对器 | `organizer/relations.py`、`organizer/notes.py` 从唯一事实执行主表、跨表和附注关系 | 规则执行结果、差异、证据、审核状态 | 重新解析 PDF、重新 OCR 或改写事实 |
| 4. 合理性分析器 | `organizer/movement.py` 从同口径相邻年度唯一事实执行同比筛查 | 变动率、异常提示、复核建议和事实 ID | 修改原始事实或使用行顺序重新解析 |

支撑分区为：

- 任务编排与应用服务；
- 配置与语义资源；
- 前端展示与导出。

`1.0.18` 已完成“勾稽关系2”核心领域模型与审核能力的合入：

- `AmountFact`、`ReferenceTarget`、`CandidateDecision`；
- `NoteNode`；
- `Table`、`TableColumn`、`TableCell`；
- `ReconciliationResult`；
- 附注区域、附注树、结构化附注表格；
- 引用绑定、候选筛选、列示方向规则和单位换算；
- 新旧任务结果对照、附注结构下载和历史任务清理；
- 图像表格区域识别及其他第二版审核能力的接入。

阶段 2A 与阶段 1 已解除的主要职责重合：

- GUI/API/Excel 不再直接读取旧 `results` 作为业务输入；
- 复核不再直接改写原始结论，改为独立 `ReviewDecision`；
- `app.export()` 不再自行遍历旧结果字典，而是委托 ViewModel 和 `presentation/excel_export.py`；
- 旧结果只保留为由 envelope 生成的兼容投影。
- DataOrganizer 只接收 `FactCollection` 语义输入，规则、同比和附注匹配不再读取 PDF 或旧 `results`；
- `app.process()` 已切换为“主表通用提取 + 临时附注事实生产 -> FactCollection/FactBook -> DataOrganizer -> UnifiedResultEnvelope”。

仍保留到后续阶段处理：

- `ExtractionPipeline.run()` 的旧实现仍保留 `evaluate_relations()`，但已不在生产调用链；
- `analysis_engine.analyze` 和 `report_adapters.analyze` 为 `LEGACY / BASELINE ONLY`；`report_adapters.discover` 与 `note_reconciliation.py` 为 `LEGACY FACT SOURCE (TEMPORARY)`，只能由迁移附注事实生产器调用；
- `app.py` 仍同时承担较多任务编排与兼容装配；
- `web/app_ext.js` 仍通过覆盖 `app.js` 的渲染函数扩展任务阶段视图。

普通上传入口已在 `1.0.17` 中改为默认创建 `reconciliation` 任务；`1.0.18` 保留该行为，并将显式领域对象接入落盘结果。底层提取、组织、核对和合理性分析仍未拆成完全独立服务。

## 2. 全局启动与处理链

~~~text
启动工具.bat / launcher.py
  -> ensure_dependencies()
  -> DesktopApp 或 LocalHTTPServer
       -> app.Handler
            -> POST /api/tasks
                 -> app.process()
                      -> app.extract()
                           -> extract_document()
                      -> app.metadata() -> report_profiles.detect_company()
                      -> GenericExtractionPipeline.run()
                           -> TableGrid / AmountCell / PendingAmount
                           -> 主表 AmountFact
                      -> legacy_note_fact_producer.produce_note_facts()
                           -> note_reconciliation.analyze()（仅附注定位）
                           -> 附注明细/小计/合计 AmountFact
                           -> FactCollection(主表 + 附注)
                      -> DataOrganizerProducer.produce(context)
                           -> FactBook
                           -> catalog / relations / movement / note links / note totals / coverage
                           -> UnifiedResultEnvelope
                      -> migration/legacy_source_projection.apply_envelope()
                           -> 兼容投影 catalog/results/reconciliation_result
                      -> save_task()
            -> GET /api/tasks/{id}/view
                 -> QueryService -> Task/Result/Detail ViewModel
                 -> web/api_client.js -> web/app.js -> web/app_ext.js
            -> GET /api/tasks/{id}/export
                 -> QueryService -> ViewModel -> presentation/excel_export.py
~~~

普通上传默认进入审核任务分支。仅数据获取需要显式参数 `mode=extraction`、`mode=data` 或 `mode=data-only`。

直接运行 `python app.py` 时，如果请求端口已有同版本工作台，会复用该服务并输出地址；如果端口被旧版本或其他程序占用，会自动回退到空闲端口，不再因 `WinError 10048` 直接退出。`VERSION` 使用无 BOM UTF-8 读取，避免健康检查和启动器版本判断出现隐藏字符。

每个来源任务现在保存：

- `result_envelope`：统一结果，含 source/catalog/facts/checks/coverage/diagnostics/reviews/metadata；
- `candidate_decisions`：事实选择的多候选/缺失原因，不参与金额猜测；
- `review_decisions`：独立复核决定；
- `source["diagnostics"]["note_fact_producer"]`：附注事实投影统计和旧检查结果丢弃数量；
- `catalog`、`results`、`reconciliation_result`：仅用于旧接口兼容和迁移比较，均由 envelope 派生。

GUI、`/view` API 和 Excel 只消费 ViewModel，不识别旧结果格式。

### 2.1 任务持久化与读取性能

阶段 2A 后增加了轻量读模型，避免 GUI 每次打开都解析数千万字节的完整任务：

- 完整任务 JSON 使用紧凑序列化，不再使用两空格缩进；
- `generic_extraction` 只保留 pipeline/diagnostics/counts 清单，表格、单元格、事实和待确认项不再重复保存第二份；
- `TASKS/.task-index/<task_id>.json` 保存任务列表所需摘要，`GET /api/tasks` 不再逐条解析完整任务；
- `TASKS/.view-cache/<task_id>.json` 保存 `/view` 所需的最小 envelope 快照，结果、详情、覆盖和复核视图不读取通用提取大字段；
- 旧任务首次进入列表/视图时自动生成索引与快照；
- 普通审核任务打开时前端只请求 `/view`，只有高级提取任务才请求完整旧任务 JSON；
- `QueryService.task_view/result_list/detail` 对同一次请求复用已解析 envelope，避免重复建模。

## 3. 分层处理功能图

~~~text
原文件
  │
  ▼
L0/L1 文档与事实生产层
  │
  ├─ [1] 通用主表事实生产器
  │    ├─ PDF/DOCX/DOC 页面读取
  │    ├─ 通用表格几何恢复
  │    ├─ 期间/口径/币种/单位绑定
  │    ├─ 主表 AmountFact / PendingAmount
  │    └─ 主表章节与覆盖诊断
  │         │
  │         │ 主表事实 ID、注号与语义绑定
  │         ▼
  └─ [1B] 附注事实迁移生产器（临时）
       ├─ note_reconciliation.analyze()：仅附注定位
       ├─ NoteNode / Table
       ├─ note_detail / note_subtotal / note_total
       ├─ 主表↔附注事实链接
       └─ 附注 AmountFact
              │
              ▼
        FactCollection（主表事实 + 附注事实）
              │
              ▼
L2 组织与核对层
        [2] DataOrganizer
          ├─ FactBook（内部索引）
          ├─ ProjectCatalog / CandidateDecision / Coverage
          ├─ 主表关系 CheckResult
          ├─ 主表↔附注 CheckResult
          ├─ 附注内部勾稽 CheckResult
          ├─ 同比变动 CheckResult
          └─ UnifiedResultEnvelope
              │
              ▼
L3 复核层
        ReviewDecision（关联 envelope 中的稳定 result key）
              │
              ▼
L4 展示与导出层
        QueryService -> ViewModel -> GUI / API / Excel
~~~

层级说明：

- `[1]` 与 `[1B]` 的逻辑角色并列：两者都是 L1 事实生产者，分别产出主表和附注 `AmountFact`，共同进入同一个 `FactCollection`。
- 执行顺序上先运行 `[1]`，因为 `[1B]` 需要主表的事实 ID、注号和语义绑定来完成附注事实链接；这不代表 `[1B]` 是 DataOrganizer 的上级或下级。
- `FactBook` 是 DataOrganizer 内部的查询索引，不是对外结果，也不是数字核对器或合理性分析器的直接输入接口。
- 数字核对、附注核对和合理性分析都是 DataOrganizer 内部的检查生产步骤，产出 `CheckResult` 后写入 `UnifiedResultEnvelope`。
- 复核、GUI、API 和 Excel 消费 envelope/ViewModel，不直接消费 `AmountFact`。

## 4. 显式领域契约

### 4.1 核心类

| 文件 | 类 | 关键字段/方法 | 所属分区 | 作用 |
| --- | --- | --- | --- | --- |
| audit_core/facts.py | Period | kind, as_of, start_date, end_date, restatement, compatible | 数字核对 | 期间及重述口径兼容判断 |
| audit_core/facts.py | ReferenceTarget | document_sha256, entity, scope, statement, concept_id, period, reference_path, measure_role, currency, unit | 数据组织/数字核对 | 明确的附注审核目标 |
| audit_core/facts.py | AmountFact | id, raw_amount, value, page, location, period, source_type, source_path, evidence（含表/行/列/表头/注号/边界框）, to_dict, from_dict | 提取/组织 | 冻结单一物理金额单元格及完整证据 |
| audit_core/facts.py | FactCollection | facts, pending, diagnostics, from_generic_result, to_dict, from_dict | 提取/组织 | DataOrganizer 的主要事实输入；字典仅在边界处规范化为该对象 |
| audit_core/facts.py | CandidateDecision | fact_id, constraints, reasons, selected, to_dict, from_dict | 数字核对 | 候选金额的结构化筛选决策 |
| audit_core/extraction/note_tree.py | NoteNode | path, parent_path, parent_id, scope, title, page, line range, scope_basis, to_dict, from_dict | 附注事实迁移 | 旧附注定位产生的层级节点 |
| audit_core/extraction/models.py | TableCell | row, column, raw_text, label, value, page, bbox, method, confidence | 附注事实迁移 | 结构化附注单元格 |
| audit_core/extraction/models.py | TableColumn | index, headers, period, scope, role, currency, unit, header_page, evidence | 附注事实迁移 | 结构化附注列语义 |
| audit_core/extraction/models.py | Table | id, note_path, page, title, columns, cells, quality | 附注事实迁移 | 结构化附注表格 |
| audit_core/reconciliation/models.py | ReconciliationResult | status, checks, facts, candidate_decisions, note_nodes, tables, quality, diagnostics, summary, to_dict | 数字核对/支撑 | 来源级统一审核结果 |

### 4.2 其他主要类

| 文件 | 类 | 方法 | 所属分区 | 作用 |
| --- | --- | --- | --- | --- |
| audit_core/extraction/models.py | Evidence | 无 | 数据契约 | 页面证据结构 |
| audit_core/extraction/models.py | CandidateRegion | to_dict | 提取器 | 候选表格区域 |
| audit_core/extraction/models.py | SourceCell | to_dict | 提取器 | 原始单元格 |
| audit_core/extraction/models.py | ExtractionRecord | to_dict | 提取器 | 主表金额记录 |
| audit_core/extraction/models.py | StatementSection | to_dict | 提取器 | 报表章节、页范围、期间、口径 |
| audit_core/extraction/navigation.py | NavigationPolicy | 无 | 提取器 | 目录 OCR、页差、目标页搜索参数 |
| audit_core/extraction/pipeline.py | ExtractionPipeline | __init__, run | `LEGACY / BASELINE ONLY` | 旧结构化提取流程，不在生产链 |
| audit_core/semantics/terminology.py | TerminologyStore | load, validate, apply_overlay, aliases_for, match | 共享语义 | 只读知识库、显式覆盖层、校验和科目匹配 |
| report_profiles.py | ReportProfile | 无 | 共享配置 | 发行人别名、适配器、附注配置、币种和单位 |
| audit_core/presentation_rules.py | PresentationRule | applicable | 附注事实迁移 | 旧附注分析器使用的列示方向和角色转换规则 |
| audit_core/contracts/results.py | ReviewDecision | result_key, decision, reason, reviewer, time, candidate_id, before, after, stale | 复核层 | 不覆盖原始结论的独立复核决定 |
| audit_core/contracts/results.py | CheckResult | key, kind, source, category, scope, formula, calculated, disclosed, difference, conclusion, evidence, coverage, review | 组织/核对层 | 数字核对、合理性、附注核对和覆盖状态的统一检查项 |
| audit_core/contracts/results.py | UnifiedResultEnvelope | schema_version, source, catalog, facts, checks, coverage, diagnostics, reviews, candidate_decisions, metadata | 生产接口 | 生产者唯一公共输出 |
| audit_core/contracts/results.py | ResultProducer / ProcessingContext | produce(context), fact_collection | 生产接口 | 旧 producer 与 DataOrganizer 的同一入口 |
| audit_core/organizer/fact_book.py | FactBook / FactKey / FactSelection | by_statement, by_scope, by_period, by_concept, by_note_reference, unique, candidates, get | 组织层 | 语义索引、按 measure_role 约束的唯一事实选择，不使用金额值消歧 |
| audit_core/organizer/pipeline.py | DataOrganizer | run, produce | 组织/核对层 | 目录、关系、同比、附注和覆盖率生产 |
| audit_core/organizer/producer.py | DataOrganizerProducer | produce | 生产接口 | 应用层生产入口 |
| audit_core/contracts/results.py | RESULT_SCHEMA_VERSION | 版本号 | 生产接口 | envelope schema 冻结 |
| migration/legacy_result_adapter.py | LegacyResultAdapter / LegacyIssuerResultProducer | adapt, produce | 迁移层 | 旧 catalog/results/reconciliation_result 转为 envelope |
| migration/legacy_note_fact_producer.py | produce_note_facts | analyze -> note AmountFact | 迁移事实层 | 旧附注分析器行定位 -> 附注 AmountFact；丢弃旧检查结论 |
| migration/legacy_source_projection.py | apply_envelope | apply_envelope | 迁移层 | envelope -> 旧任务字段和 ReconciliationResult |
| application/query_service.py | QueryService | task_view, result_list, detail, coverage, reviews | 应用服务 | 筛选、稳定编号和 ViewModel 生成 |
| application/review_service.py | ReviewService | save, apply, apply_many, legacy_reviews | 复核层 | ReviewDecision 校验、保存和恢复 |
| application/view_snapshot.py | task_summary, view_snapshot | 轻量任务索引与 /view 快照 | 应用服务 | 避免列表/视图解析完整大任务 |
| presentation/view_models.py | TaskView, SourceView, ResultListView, ResultItemView, DetailView, CoverageView, ReviewView | to_dict | 展示层 | GUI/API/Excel 的唯一 DTO |
| presentation/excel_export.py | export_workbook | ViewModel 转 XLSX | 展示层 | 14 张工作表导出 |
| presentation/json_export.py | export_task_view | TaskView 转 JSON | 展示层 | 稳定 JSON 导出 |
| app.py | Handler | do_GET, do_POST | 应用服务 | HTTP 路由、上传、导出、复核和历史管理，结果消费者经 QueryService |
| local_server.py | LocalHTTPServer | server_bind | 应用服务 | 本机 HTTP 服务 |
| desktop.py | DesktopApp | start, open_page, close | 应用服务 | 桌面启动和服务生命周期 |

### 4.3 统一结果状态

`ReconciliationResult.status` 当前可为：

- `PENDING`：任务尚未开始；
- `IN_PROGRESS`：任务处理中；
- `FAILED`：来源读取或处理失败；
- `NOT_SUPPORTED`：文件可读但当前版本没有自动审核规则；
- `ACQUISITION_ONLY`：仅完成数据获取，不生成审核结论；
- `COMPLETED`：审核完成且无差异或人工复核项；
- `COMPLETED_WITH_DIFFERENCES`：审核完成且存在不一致项；
- `COMPLETED_WITH_REVIEW`：审核完成但存在待人工复核项。

### 4.4 统一结果 envelope

阶段 2A 后，公共输出不再以 `list[dict]` 为契约：

~~~text
UnifiedResultEnvelope
  schema_version
  source {id, name, company, year, status, sha256, ...}
  catalog
  facts
  candidate_decisions[]
  checks[]  // kind: numeric_reconciliation / reasonableness / note_reconciliation / coverage
  coverage
  diagnostics
  reviews[] // ReviewDecision
  metadata
~~~

旧 `results` 仅是 `envelope.checks` 的迁移投影，不能反向作为业务输入。

## 5. 提取器

### 5.1 职责

提取器负责把原文件变成可审核的数据。它回答：

- 文件有哪些页；
- 哪些页是目录；
- 哪些页属于资产负债表、利润表、权益变动表和现金流量表；
- 页面中的金额是什么；
- 金额来自哪一页、哪一行、哪一个坐标；
- 期间、口径、币种、单位是否可绑定；
- 读取质量是否存在缺陷。

提取器不负责回答：

- 两个金额是否相等；
- 某条勾稽规则是否通过；
- 差异属于真实差异还是列示方向差异。

### 5.2 主要文件

| 文件 | 类/函数 | 作用 | 主要调用 |
| --- | --- | --- | --- |
| audit_core/extraction/document.py | extract_document | 按扩展名分派 PDF、DOCX、DOC | app.extract |
| audit_core/extraction/document.py | extract_pdf | 获取页面文本、坐标、视觉表格线索和图像区域 OCR | extract_document |
| audit_core/extraction/document.py | image_table_regions | 识别未被文字充分覆盖的大图像表格区域 | extract_pdf |
| audit_core/extraction/document.py | extract_docx | 把 Word 段落和表格行转换为统一页面节点 | extract_document |
| audit_core/extraction/document.py | _ocr_page | 调用本机 Tesseract 并返回文本、置信度和坐标 | extract_pdf, recover_regions, navigation |
| audit_core/extraction/tesseract_setup.py | ensure_tesseract | 复用本机 Tesseract，或在 Windows 首次启动时自动准备随包/已校验的私有运行时 | launcher, desktop, app, document |
| audit_core/extraction/document.py | recover_regions | 对候选区域做有限预算 OCR | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/navigation.py | navigate | 目录定位、页差推导、目标页范围和目标 OCR | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/navigation.py | parse_toc_page | 文字层标题与 OCR 页码按视觉行配对 | navigate 内部 |
| audit_core/extraction/layout.py | discover_candidates | 发现页内表格候选区域 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/layout.py | region_name | 为候选区域生成局部表名或小节说明 | pipeline, export |
| audit_core/extraction/quality.py | assess_candidate | 检查缺数、OCR 可疑、视觉表格无文字等 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | reconstruct_rows | 从页面文本恢复行和单元格 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | table_from_rows | 把附注行转换为 Table/TableColumn/TableCell | `note_reconciliation` 临时附注事实路径 |
| audit_core/extraction/structure.py | detect_sections | 识别报表标题、期间、口径和续表 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/structure.py | row_candidates | 用术语库匹配科目行 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | extract_records | 按章节读取科目与金额，生成 ExtractionRecord | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | ExtractionPipeline.run | 旧导航、候选区域、OCR、表格恢复、记录和关系编排 | `LEGACY / BASELINE ONLY` |
| audit_core/extractor/pipeline.py | GenericExtractionPipeline.run | 读取页面、恢复表格、生成 AmountFact/PendingAmount | app.process |
| audit_core/facts.py | facts_from_records / facts_from_table | 旧提取记录和附注 Table 的兼容事实投影 | LEGACY / BASELINE ONLY |

### 5.3 主调用关系

当前生产调用：

~~~text
GenericExtractionPipeline.run(path/source/meta/pages)
  -> document_pages()（未传入 pages 时）
  -> build_table_grids()
  -> extract_table_facts()
  -> build_sections()
  -> GenericExtractionResult(tables/sections/amount_cells/facts/pending_items)
~~~

旧基线调用（不进入生产链）：

~~~text
ExtractionPipeline.run(path, source, meta, pages)
  -> extract_document()（未传入 pages 时）
  -> navigate()
  -> discover_candidates()
  -> assess_candidate()
  -> recover_regions()
  -> reconstruct_rows()
  -> extract_records()
  -> evaluate_relations()  // 旧实现仍在此调用，不属于生产链
  -> facts_from_records()
  -> 返回 pages/catalog/candidate_regions/quality_report/extractions/
      pending_items/relations/navigation/facts/stats
~~~

### 5.4 当前边界

- `GenericExtractionPipeline` 返回主表 `AmountFact`；`legacy_note_fact_producer` 返回附注 `AmountFact`。二者合并为 `FactCollection` 后只交给 DataOrganizer。
- 旧 `ExtractionPipeline.run()` 虽仍调用 `evaluate_relations()`，但不在生产调用链。
- `analysis_engine.py` 和 `report_adapters.py` 的旧页面发现和主表行读取逻辑仅保留作回归基线。

### 5.5 通用表格提取隔离层

2026-11-28 的通用提取器已从隔离能力切换为审核任务的生产事实入口，旧兼容链只保留基线：

| 文件 | 作用 |
| --- | --- |
| `audit_core/contracts/document.py` | `DocumentPage`、`TableGrid`、`StatementSection`、`AmountCell`、`PendingAmount`、`GenericExtractionResult` |
| `audit_core/extractor/reader.py` | 文件读取与页面契约转换 |
| `audit_core/extractor/grid.py` | 坐标行聚类、金额列聚类、DOCX 单元格表格恢复、续表链接 |
| `audit_core/extractor/headers.py` | 表题分类、期间/口径/币种/单位/权益分项绑定 |
| `audit_core/extractor/facts.py` | `AmountFact` 与带稳定原因码的 `PendingAmount` 输出 |
| `audit_core/extractor/sections.py` | 报表分区聚合 |
| `audit_core/extractor/pipeline.py` | 仅执行读取、表格恢复、事实生成和覆盖诊断 |
| `config/generic_table_grammar.json` | 跨发行人表格语法、表头模式、行标记和阈值 |

调用关系：

~~~text
GenericExtractionPipeline.run(pages=pages)
  -> build_table_grids()
  -> extract_table_facts()
  -> build_sections()
  -> GenericExtractionResult(tables/sections/amount_cells/facts/pending_items)
~~~

边界约束：

- `audit_core/extractor` 不导入 `ExtractionPipeline`、`evaluate_relations`、`note_reconciliation`、旧 `reconciliation` 引擎或发行人适配器；
- `audit_core` 与 `audit_core.extraction` 的公开入口改为惰性加载，避免导入隔离提取器时连带加载审核引擎；
- 新模块不输出一致/不一致结论；
- 表头或坐标证据不足时只生成 `PendingAmount`，不按金额顺序猜测期间；
- `app.process()` 将结果写入 `generic_tables`、`generic_statement_sections`、`generic_amount_facts`、`generic_pending_items`，随后构造 `FactCollection` 交给 DataOrganizer；通用失败不回退旧审核链。

## 6. 数据组织器

### 6.1 当前职责

阶段 1 的 DataOrganizer 只接受 `FactCollection` 语义输入（字典仅在边界规范化为该对象），负责：

- 用 `FactBook` 按报表、口径、期间、币种、单位和科目建立索引；
- 从事实分组生成报表目录；
- 用来源表、表头、注号、页码和置信度约束候选，无法唯一确定时输出 `MULTIPLE_AMOUNT_CANDIDATES`；
- 执行通用关系、同比变动和主表/附注事实匹配；
- 生成报表覆盖状态、候选决策和 `UnifiedResultEnvelope`。

它不读取 PDF、OCR 原文、旧 `extractions` 或旧 `results`，也不使用目标金额、披露金额或候选金额值来消歧。

### 6.2 当前实现

| 文件 | 类/函数 | 作用 |
| --- | --- | --- |
| audit_core/organizer/fact_book.py | FactBook / FactKey / FactSelection | 事实索引、唯一选择、多候选原因和 CandidateDecision |
| audit_core/organizer/catalog.py | build_catalog | 从事实分组生成报表、口径、期间、页范围、币种单位和覆盖目录 |
| audit_core/organizer/relations.py | load_relation_rules / evaluate_relations | 执行 `config/generic_relation_rules.json`，计算值、披露值、差异、容差和证据事实 ID |
| audit_core/organizer/movement.py | evaluate_movements | 同报表、同口径、相邻年度唯一事实的同比变动筛查 |
| audit_core/organizer/notes.py | evaluate_notes | 从 FactBook 匹配主表与附注事实；优先使用迁移事实中的明确主/附注事实链接 |
| audit_core/organizer/notes.py | evaluate_note_internal | 从 `note_subtotal` / `note_total` 及组件事实 ID 重算附注内部勾稽 |
| migration/legacy_note_fact_producer.py | produce_note_facts | 临时调用旧附注分析器定位附注表，只投影 AmountFact 与行结构；丢弃旧检查结论 |
| audit_core/organizer/coverage.py | build_coverage | 从事实、目录和检查结果生成覆盖率、未覆盖项和附注引用状态 |
| audit_core/organizer/pipeline.py | DataOrganizer | 实现 `ResultProducer.produce(context)` 并输出统一 envelope |
| audit_core/organizer/producer.py | DataOrganizerProducer | 应用层生产入口 |

### 6.3 主调用关系

~~~text
GenericExtractionPipeline
  -> 主表 AmountFact
legacy_note_fact_producer
  -> 附注 AmountFact（note_detail / note_subtotal / note_total）
  -> FactCollection(主表 + 附注)
  -> FactBook
       -> build_catalog
       -> evaluate_relations
       -> evaluate_notes
       -> evaluate_note_internal
       -> evaluate_movements
       -> build_coverage
  -> UnifiedResultEnvelope
       -> migration/legacy_source_projection.apply_envelope（仅兼容投影）
       -> QueryService -> ViewModel -> GUI/API/Excel
~~~

### 6.4 当前边界

阶段 1 由 `legacy_note_fact_producer` 调用旧 `note_reconciliation.analyze()` 完成附注定位和表格恢复，但该模块返回的旧检查结果不进入 envelope。附注主表核对和内部勾稽全部由 DataOrganizer 从附注/主表 AmountFact 重新计算；完全通用化的附注发现、跨页续表和标题映射仍属于阶段 3。

## 7. 数字核对器

### 7.1 当前职责

阶段 1 的数字核对由 DataOrganizer 内的纯事实模块执行，回答：

- 配置的报表关系是否成立；
- 计算值、披露值、差额和容差；
- 主表事实与附注事实是否一致；
- 所需事实是否唯一且完整；
- 证据能否回溯到一个或多个 `fact_id`。

### 7.2 当前生产实现

| 文件 | 类/函数 | 核对类型 | 当前调用关系 |
| --- | --- | --- | --- |
| audit_core/organizer/relations.py | load_relation_rules | 加载并校验不含公司名、固定页码或目标金额的 JSON 规则 | DataOrganizer |
| audit_core/organizer/relations.py | evaluate_relations | 对同一报表、口径、期间、币种和单位的唯一事实执行关系 | DataOrganizer |
| audit_core/organizer/notes.py | evaluate_notes | 主表与附注事实的注号/科目/口径/期间匹配 | DataOrganizer |
| audit_core/organizer/notes.py | evaluate_note_internal | 附注小计/合计与组件事实 ID 的内部勾稽 | DataOrganizer |
| audit_core/organizer/fact_book.py | FactBook.unique | 语义与来源证据约束、多候选拒判 | relations / notes / movement |
| audit_core/organizer/coverage.py | build_coverage | 检查数、事实数、待确认和未覆盖目录 | DataOrganizer |
| audit_core/contracts/results.py | CheckResult | 统一检查结果和 `effective_conclusion` | envelope / ViewModel |
| migration/legacy_source_projection.py | apply_envelope | 只把 envelope 投影为旧 catalog/results/reconciliation_result | app.process |
| migration/legacy_note_fact_producer.py | produce_note_facts | 旧附注分析器 -> 附注 AmountFact；旧检查结论丢弃 | app.process |

`analysis_engine.analyze`、`report_adapters.analyze`、`audit_core/extraction/relations.py`、`audit_core/note_resolution.py` 和 `app.generic_relation_result` 为 `LEGACY / BASELINE ONLY`。`report_adapters.discover` 与 `note_reconciliation.py` 仅经由 `legacy_note_fact_producer` 参与附注定位；其结论、差异和状态不参与最终输出。

### 7.3 主调用关系

~~~text
app.process(task_id)
  -> app.extract(path)
  -> GenericExtractionPipeline.run(pages=pages)
  -> legacy_note_fact_producer.produce_note_facts(pages/source/meta/main_facts)
  -> FactCollection(主表 + 附注)
  -> DataOrganizerProducer.produce(ProcessingContext(fact_collection=...))
       -> FactBook
       -> evaluate_relations(book, generic_relation_rules)
       -> evaluate_notes(book)
       -> evaluate_note_internal(book)
       -> evaluate_movements(book)
       -> build_catalog / build_coverage
       -> UnifiedResultEnvelope
  -> apply_envelope(source, envelope)
       -> 兼容投影 catalog/results/reconciliation_result
  -> save_task()
~~~

### 7.4 规则分层现状

当前生产规则与兼容基线分开：

1. `config/generic_relation_rules.json`：生产通用关系，只使用术语概念 ID、符号和容差；
2. `config/terminology.default.json`：生产事实科目匹配；
3. `config/generic_table_grammar.json`：生产表格、表头和期间/口径绑定；
4. `config/report_adapter_rules.json`：`LEGACY / BASELINE ONLY` 的已知发行人规则；
5. `config/note_aliases.json`、`config/presentation_rules.json`：仅由迁移附注事实生产器调用，用于附注定位和列示方向证据；最终比较仍由 DataOrganizer 执行。

已改善之处：

- DataOrganizer 只消费 `FactCollection` / `FactBook`；
- 所有检查结果都必须携带事实 ID 证据；
- 多候选时不使用金额值猜测；
- 规则、同比和附注比较均为纯事实函数；
- 统一 envelope 直接进入 ViewModel，不再产生第二套 UI 字典。

仍需改善之处：

- 通用关系规则覆盖面仍小于旧发行人规则库；
- 部分正式披露格式仍会产生较多 `PendingAmount`；
- 完整工作簿语义一致性仍由阶段 3 最终验收。

## 8. 合理性分析器

### 8.1 当前职责

合理性分析负责：

- 同报表、同口径、同币种和同单位的相邻年度事实比较；
- 变动率超过 100% 时生成待人工复核结果；
- 记录本期和上期事实 ID、页码、期间、原值和置信度。

### 8.2 当前实现

| 文件 | 函数 | 作用 | 当前边界 |
| --- | --- | --- | --- |
| audit_core/organizer/movement.py | evaluate_movements | 从 `FactBook` 选择相邻年度唯一事实并计算同比 | 只处理主表事实 |
| audit_core/organizer/movement.py | _movement_check | 生成合理性 `CheckResult` | 证据始终含当前/上期 fact_id |
| report_adapters.py | movement_checks | 旧发行人变动筛查 | `LEGACY / BASELINE ONLY` |
| app.py | analysis_section | 兼容旧结果分区判断 | 生产视图已由 `CheckResult.section` 驱动 |

### 8.3 当前边界

合理性分析已不再依赖旧主表分析器发现行和列，但阶段 1 只实现同比变动筛查。占比、趋势、跨期连续性和更细的阈值配置仍属于阶段 3 的通用提取器完善范围。

## 9. 支撑分区

### 9.1 任务编排与应用服务

| 文件 | 类/函数 | 作用 |
| --- | --- | --- |
| app.py | upload_task_stage | 默认审核模式与显式数据获取模式判定 |
| app.py | existing_workbench | 检测端口上是否为指定版本的现有工作台 |
| app.py | create_local_server | 启动服务；同版本复用，端口冲突时回退到空闲端口 |
| app.py | process | 任务主流程、通用提取、DataOrganizer producer 调用和兼容投影 |
| app.py | task_metadata | 结果生成版本、历史任务、来源任务信息 |
| app.py | delete_tasks | 仅删除已完成任务 JSON，不删除上传原文件 |
| app.py | domain_objects | 从任务字典恢复 AmountFact/CandidateDecision/NoteNode/Table |
| app.py | attach_reconciliation_result | `LEGACY / BASELINE ONLY`：旧结果迁移入口 |
| app.py | Handler.do_POST | 上传、重新提取、重新核对、复核、关闭、重开和清理 |
| app.py | Handler.do_GET | 任务读取、`/view` ViewModel、附注结构、任务对照、ViewModel 导出和原文下载 |
| application/query_service.py | QueryService | envelope -> TaskView/ResultListView/DetailView/CoverageView |
| application/review_service.py | ReviewService | 独立复核决定保存、候选校验、稳定 key 恢复和 stale 标记 |
| migration/legacy_result_adapter.py | LegacyIssuerResultProducer | 旧分析输出 -> UnifiedResultEnvelope，不改变计算逻辑 |
| presentation/excel_export.py | export_workbook | 从 TaskView/DetailView 生成工作簿 |
| presentation/json_export.py | export_task_view | 从 TaskView 生成稳定 JSON |
| launcher.py | ensure_dependencies, existing_workbench, main | 依赖安装、查找现有服务和启动 |
| desktop.py | DesktopApp | 桌面外壳、服务进程、打开浏览器 |
| local_server.py | LocalHTTPServer | 本地 HTTP 服务器和端口持久化 |

### 9.2 主要 HTTP 接口

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/health` | 版本和健康状态 |
| GET | `/api/rules` | 范表检查规则 |
| GET | `/api/terminology` | 当前术语配置元数据 |
| GET | `/api/tasks` | 轻量任务列表；读取 `.task-index` 摘要，历史/复核/版本元数据 |
| GET | `/api/tasks/{id}` | 旧接口兼容；返回 envelope 派生的迁移投影 |
| GET | `/api/tasks/{id}/view` | 稳定 TaskView，GUI 的主数据入口；读取 `.view-cache` 快照 |
| GET | `/api/tasks/{id}/view/results` | ResultListView，支持 section/status/category/source/q/排序/分页 |
| GET | `/api/tasks/{id}/view/results/{key}` | DetailView |
| GET | `/api/tasks/{id}/view/coverage` | CoverageView 列表 |
| GET | `/api/tasks/{id}/view/reviews` | 独立 ReviewDecision 列表 |
| GET | `/api/tasks/{id}/extractions` | 结构化提取记录 |
| GET | `/api/tasks/{id}/pending` | 待确认提取记录 |
| GET | `/api/tasks/{id}/diagnostics` | 无原文的诊断日志 |
| GET | `/api/tasks/{id}/note-tree` | 附注区域、NoteNode、Table JSON |
| GET | `/api/tasks/{id}/comparison` | 当前任务与来源任务的新旧结果对照 |
| GET | `/api/tasks/{id}/export` | XLSX/JSON 导出 |
| GET | `/api/tasks/{id}/source/{source_id}` | 原始文件下载 |
| POST | `/api/tasks` | 上传并创建任务 |
| POST | `/api/tasks/{id}/rerun` | 从原文件重新运行审核并保留旧任务 |
| POST | `/api/tasks/{id}/reextract` | 创建新的数据获取任务 |
| POST | `/api/tasks/{id}/close` | 关闭任务 |
| POST | `/api/tasks/{id}/reopen` | 重新打开任务 |
| POST | `/api/tasks/cleanup` | 清理已完成任务 JSON |
| POST | `/api/tasks/{id}/extractions/{record_id}/confirm` | 人工确认或修正提取记录 |
| POST | `/api/tasks/{id}/results/{result_key}/review` | 保存审核结果人工复核 |

路径参数在按 `/` 拆分后统一执行 URL 解码；审核结果复合键 `source_id:result_id` 经过 `encodeURIComponent` 后仍能准确匹配，不会误报“检查项不存在”。

### 9.3 配置与语义资源

| 文件 | 作用 |
| --- | --- |
| config/report_profiles.json | 发行人别名、适配器类型、附注配置、默认币种/单位 |
| config/report_adapter_rules.json | `LEGACY / BASELINE ONLY`：三个已知发行人的独立 discovery、列策略、别名和主表规则 |
| report_adapters.py | `LEGACY / BASELINE ONLY`：主表分析；`discover` 仅供临时附注事实定位 |
| report_profiles.py | 加载、校验和查询发行人配置 |
| config/terminology.default.json | 只读内置术语知识库 |
| config/terminology.overrides.example.json | 显式用户覆盖层示例（别名/停用/新增术语） |
| audit_core/semantics/terminology.py | 只读知识库加载、覆盖层校验、别名扩展和匹配 |
| config/note_aliases.json | 临时附注事实定位使用的标题、行和等价标签配置 |
| config/presentation_rules.json | 临时附注事实定位和列示方向证据 |
| audit_core/presentation_rules.py | 旧附注流程的列示规则加载、选择和事实比较 |
| config/generic_table_grammar.json | 通用表格几何、表头、期间/口径绑定语法 |
| config/generic_relation_rules.json | 生产通用关系规则 |
| audit_core/facts.py | 金额事实、目标、候选决策与期间契约 |
| audit_core/units.py | 币种与金额单位换算族 |

### 9.4 展示与导出

| 文件 | 作用 |
| --- | --- |
| web/index.html | 页面骨架、附注结构/新旧对照/清理入口 |
| web/api_client.js | HTTP 请求封装 |
| web/app.js | 任务列表、`/view` TaskView 加载、结果编号、筛选、详情和 ReviewDecision 提交 |
| web/app_ext.js | 阶段视图、提取视图、历史版本信息、附注结构链接、任务清理、覆盖式扩展 |
| web/config_status.js | 术语配置状态提示 |
| presentation/excel_export.py | 审核结果、附注诊断、候选金额、合理性和来源定位 XLSX |
| presentation/json_export.py | 稳定 TaskView JSON |
| app.py extraction_export | 第一阶段提取记录、候选区域、导航和关系 JSON/XLSX |
| app.py export | 委托 QueryService + presentation/excel_export.py |

前端当前调用关系：

~~~text
web/index.html
  -> web/config_status.js
  -> web/api_client.js
  -> web/app.js
  -> web/app_ext.js

app.js openTask()
  -> GET /api/tasks/{id}/view（结果与目录 ViewModel）
  -> 仅 extraction 阶段追加 GET /api/tasks/{id}（高级提取工作台原始任务）
  -> render() / renderRows()
  -> GET /api/tasks/{id}/view/results/{key}（详情）
  -> POST /api/tasks/{id}/results/{key}/review（写 ReviewDecision）

app_ext.js render override
  -> task.stage == extraction ? renderExtraction() : legacyRender()
  -> 附注结构 / 任务对照 / 历史版本 / 清理入口
~~~

## 10. 文件级依赖关系

| 文件 | 主要依赖 | 被谁调用 |
| --- | --- | --- |
| app.py | audit_core.extractor, audit_core.organizer, audit_core.facts, audit_core.contracts, audit_core.task_diff, application, migration, presentation；旧分析器仅保留兼容符号 | launcher, desktop, 浏览器 API |
| audit_core/contracts/results.py | 无 | migration, application, presentation, app |
| audit_core/contracts/document.py | 无 | extractor, extraction 基线, organizer tests |
| audit_core/extractor/reader.py | extraction.document, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/grid.py | contracts.document, grammar | GenericExtractionPipeline |
| audit_core/extractor/headers.py | extraction.amounts, grammar, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/sections.py | contracts.document | GenericExtractionPipeline |
| audit_core/extractor/facts.py | facts, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/pipeline.py | reader, grid, headers, sections, facts | app.process |
| migration/legacy_result_adapter.py | audit_core.contracts.results | app, application |
| application/query_service.py | contracts.results, migration, presentation.view_models | app `/view`, app export |
| application/review_service.py | contracts.results, migration | app review API |
| application/view_snapshot.py | task/source/envelope 字段白名单 | app.save_task, task list/v API |
| presentation/view_models.py | contracts.results | query_service, excel_export, json_export |
| presentation/excel_export.py | view_models, openpyxl | app.export |
| presentation/json_export.py | view_models, api_serializer | app JSON export |
| analysis_engine.py | report_adapters.PROFILES, report_adapters.movement_checks, audit_core.extraction.amounts | `LEGACY / BASELINE ONLY` |
| report_adapters.py | report_profiles, config/report_adapter_rules.json | 主表 `LEGACY / BASELINE ONLY`；`discover` 供临时附注事实定位 |
| note_reconciliation.py | analysis_engine, report_adapters, note_resolution, reference_binding, presentation_rules, candidate_search, regions, note_tree, tables, facts | `LEGACY FACT SOURCE (TEMPORARY)`，仅由 migration 调用 |
| report_profiles.py | config/report_profiles.json | app.metadata, report_adapters, note_reconciliation |
| audit_core/facts.py | contracts.document, units | extractor, organizer, app, migration, 旧基线 |
| audit_core/organizer/fact_book.py | facts | organizer, tests |
| audit_core/organizer/catalog.py | facts, fact_book | DataOrganizer |
| audit_core/organizer/relations.py | contracts.results, facts, fact_book, config/generic_relation_rules.json | DataOrganizer |
| audit_core/organizer/movement.py | contracts.results, facts, fact_book | DataOrganizer |
| audit_core/organizer/notes.py | contracts.results, facts, fact_book | DataOrganizer |
| audit_core/organizer/coverage.py | contracts.results, facts | DataOrganizer |
| audit_core/organizer/pipeline.py | contracts.results, facts, organizer 子模块 | app.process |
| migration/legacy_source_projection.py | contracts.results, facts, reconciliation.engine | app.process |
| migration/legacy_note_fact_producer.py | note_reconciliation, extraction.models, facts | app.process |
| audit_core/reconciliation/engine.py | facts, models, note_tree, extraction.models | app |
| audit_core/task_diff.py | 无 | app comparison API |
| audit_core/extraction/pipeline.py | document, navigation, layout, quality, tables, structure, semantics, relations, models, facts | `LEGACY / BASELINE ONLY`, 测试 |
| audit_core/extraction/navigation.py | document, amounts, structure | pipeline |
| audit_core/extraction/document.py | amounts, methods, tesseract_setup | app.extract, navigation, pipeline |
| audit_core/extraction/tesseract_setup.py | 标准库 | launcher, desktop, app, document |
| audit_core/extraction/layout.py | amounts, models, structure | pipeline |
| audit_core/extraction/relations.py | methods | pipeline |
| audit_core/extraction/structure.py | amounts, models, methods | pipeline, layout |
| audit_core/extraction/tables.py | amounts, models | 旧 pipeline / 临时 note_reconciliation |
| audit_core/extraction/regions.py | 无 | note_reconciliation |
| audit_core/extraction/note_tree.py | 无 | note_reconciliation, tests |
| audit_core/note_resolution.py | presentation_rules.UNIT_FACTORS, units | note_reconciliation, app |
| audit_core/presentation_rules.py | facts, units | app, note_reconciliation |
| audit_core/reference_binding.py | 无 | note_reconciliation |
| audit_core/candidate_search.py | facts, units | note_reconciliation |
| audit_core/semantics/relations.py | facts | 显式事实路径, tests |
| audit_core/semantics/terminology.py | 配置 JSON | app, report_adapters, note_reconciliation |
| web/app.js | 调用 app HTTP API | index.html |
| web/app_ext.js | 包装 app.js 的 render, renderRows, detail, export | index.html |

## 11. 功能重合与职责错位

| 模块 | 当前实际职责 | 与四分区的关系 | 后续建议 |
| --- | --- | --- | --- |
| audit_core/extraction/pipeline.py | 旧提取 + evaluate_relations | `LEGACY / BASELINE ONLY` | 不作为生产事实入口 |
| analysis_engine.py | 页面发现 + 行读取 + 主表计算 + 合理性 | `LEGACY / BASELINE ONLY` | 仅保留回归基线 |
| report_adapters.py | 页面发现 + 行读取 + 主表计算 + 合理性 | 主表 `LEGACY / BASELINE ONLY`；discover 为临时附注定位 | 阶段 3 移除临时调用 |
| note_reconciliation.py | 附注定位 + 表格恢复 + 候选定位 + 旧比较 | `LEGACY FACT SOURCE (TEMPORARY)` | 只允许通过迁移事实生产器产出 AmountFact；阶段 3 退出 |
| audit_core/organizer/pipeline.py | 事实目录 + 关系 + 同比 + 附注 + 覆盖 | 2、3、4 的当前生产实现 | 后续可继续拆成独立服务 |
| app.py process | 文档读取 + 主表/附注事实生产 + DataOrganizer + 兼容投影 | 支撑层仍较大 | 阶段 2B 抽出 task/processing service |
| app.attach_reconciliation_result | 旧结果 adapter 迁移桥 | `LEGACY / BASELINE ONLY` | 不在生产调用链 |
| web/app_ext.js | 按 stage 覆盖原视图 | 展示层控制业务可见性 | 合并为单一状态机，不作为业务分流依据 |
| app.evaluate, evidence_index | 范表/旧版辅助函数 | 当前主流程未使用 | 标记 legacy 或移除 |

## 12. 目标文件分区与当前完成度

~~~text
audit_core/
  contracts/
    document.py          // 页面、表格、AmountCell、PendingAmount
    results.py           // CheckResult、ReviewDecision、UnifiedResultEnvelope、ResultProducer
  extractor/
    reader.py            // 页面读取
    grid.py              // 通用表格恢复
    headers.py           // 表头、期间、口径、币种、单位绑定
    sections.py          // 报表分区
    facts.py             // AmountFact / PendingAmount
    pipeline.py           // GenericExtractionPipeline
  organizer/
    fact_book.py          // FactBook / FactKey / FactSelection
    catalog.py            // 事实目录
    relations.py          // 通用关系
    movement.py           // 同比变动
    notes.py              // 主表↔附注、附注内部勾稽
    coverage.py           // 覆盖状态
    pipeline.py           // DataOrganizer
    producer.py           // DataOrganizerProducer
  facts.py               // AmountFact、FactCollection 与兼容事实投影
  task_diff.py           // 新旧任务对照
  reconciliation/
    engine.py             // ReconciliationResult 兼容投影
    models.py             // ReconciliationResult 兼容模型
  semantics/
    terminology.py        // 只读知识库 + 显式覆盖层

migration/
  legacy_note_fact_producer.py // 临时附注事实生产器
  legacy_source_projection.py  // envelope -> 旧任务字段
  legacy_result_adapter.py     // 旧结果 -> envelope

application/
  query_service.py       // envelope -> ViewModel
  review_service.py      // ReviewDecision 生命周期
  view_snapshot.py       // 任务索引与 /view 快照

presentation/
  view_models.py         // GUI/API/Excel 唯一 DTO
  excel_export.py        // XLSX
  json_export.py         // JSON
  api_serializer.py      // API DTO 序列化
~~~

当前已完成统一结果契约、消费者分层、主表与附注的 AmountFact 生产、FactBook、目录、关系、同比、附注主表核对、附注内部勾稽和覆盖率。尚未完成的是前端彻底拆分、删除生产兼容投影以及阶段 3 的通用附注定位/跨页续表和工作簿语义最终对齐。

## 13. 每个文件按四分区归类

### 提取器

生产文件：
- `audit_core/contracts/document.py`
- `audit_core/extractor/reader.py`
- `audit_core/extractor/grammar.py`
- `audit_core/extractor/grid.py`
- `audit_core/extractor/headers.py`
- `audit_core/extractor/sections.py`
- `audit_core/extractor/facts.py`
- `audit_core/extractor/pipeline.py`
- `audit_core/extraction/document.py`
- `audit_core/extraction/amounts.py`
- `audit_core/extraction/methods.py`
- `audit_core/extraction/models.py` 中共享的 `Evidence` / `CandidateRegion` / `StatementSection` 等基础契约

临时附注事实路径：
- `audit_core/extraction/tables.py` 的 `table_from_rows`
- `audit_core/extraction/models.py` 中的 `Table` / `TableColumn` / `TableCell`
- `note_reconciliation.py` 的附注表恢复部分
- `report_adapters.py` 的 `discover`
- `analysis_engine.py` 的 `discover`（仅旧附注分析器内部使用）

`LEGACY / BASELINE ONLY`：
- `audit_core/extraction/navigation.py`
- `audit_core/extraction/layout.py`
- `audit_core/extraction/quality.py`
- `audit_core/extraction/structure.py`
- `audit_core/extraction/pipeline.py`
- `audit_core/extraction/semantics.py`
- `audit_core/facts.py` 中 `amount_fact_from_record` / `facts_from_records`

### 数据组织器

- `audit_core/facts.py` 的 `FactCollection`
- `audit_core/organizer/fact_book.py`
- `audit_core/organizer/catalog.py`
- `audit_core/organizer/relations.py`
- `audit_core/organizer/movement.py`
- `audit_core/organizer/notes.py`
- `audit_core/organizer/coverage.py`
- `audit_core/organizer/pipeline.py`
- `audit_core/organizer/producer.py`
- `migration/legacy_note_fact_producer.py`（临时附注事实生产器）

说明：`note_reconciliation.py`、`audit_core/extraction/regions.py`、`note_tree.py`、`reference_binding.py` 和附注表转换逻辑属于 `LEGACY FACT SOURCE (TEMPORARY)`，只能经迁移生产器进入附注 `AmountFact`。

### 数字核对器

生产链路：
- `audit_core/organizer/relations.py`
- `audit_core/organizer/notes.py`
- `audit_core/organizer/fact_book.py`
- `audit_core/organizer/coverage.py`
- `audit_core/contracts/results.py`

兼容或临时依赖：
- `audit_core/reconciliation/engine.py` / `models.py`：compatibility projection
- `audit_core/candidate_search.py`、`audit_core/note_resolution.py`、`audit_core/presentation_rules.py`：临时附注事实定位
- `audit_core/extraction/relations.py`、`analysis_engine.py`、`report_adapters.py` 的旧计算：`LEGACY / BASELINE ONLY`

### 合理性分析器

- 生产：`audit_core/organizer/movement.py`
- 展示：`web/app.js` 合理性视图和统一 `CheckResult.section`
- 旧基线：`report_adapters.py movement_checks`、`analysis_engine.py` 的调用、`app.py analysis_section`

### 支撑层

- `app.py`
- `audit_core/task_diff.py`
- `application/*`
- `presentation/*`
- `migration/*`
- `launcher.py`
- `desktop.py`
- `local_server.py`
- `web/*`
- `config/*.json`

## 14. 当前生产文件清单

### Python 后端

| 文件 | 行数量级 | 主要职责 |
| --- | ---: | --- |
| app.py | 1326 | HTTP、任务、主表/附注事实编排、DataOrganizer 调用、兼容投影、服务启动、导出 |
| audit_core/contracts/document.py | 381 | `DocumentPage`、`TableGrid`、`AmountCell`、`PendingAmount`、`GenericExtractionResult` |
| audit_core/contracts/results.py | 378 | `CheckResult`、`ReviewDecision`、`UnifiedResultEnvelope`、`ProcessingContext`、`ResultProducer` |
| audit_core/extractor/reader.py | 26 | 文件页面读取与契约转换 |
| audit_core/extractor/grammar.py | 83 | 通用表格语法加载与校验 |
| audit_core/extractor/grid.py | 501 | 坐标行/列聚类、DOCX 表格恢复、续表链接 |
| audit_core/extractor/headers.py | 280 | 表题、期间、口径、币种、单位绑定 |
| audit_core/extractor/sections.py | 73 | 报表分区聚合 |
| audit_core/extractor/facts.py | 201 | 主表 `AmountFact` / `PendingAmount` 投影 |
| audit_core/extractor/pipeline.py | 72 | `GenericExtractionPipeline` |
| audit_core/facts.py | 319 | `AmountFact`、`Period`、`FactCollection`、兼容事实投影 |
| audit_core/organizer/fact_book.py | 241 | `FactBook` 索引、唯一选择、多候选拒判 |
| audit_core/organizer/catalog.py | 75 | 从事实生成报表目录 |
| audit_core/organizer/relations.py | 249 | 通用关系规则加载与执行 |
| audit_core/organizer/movement.py | 110 | 同比变动筛查 |
| audit_core/organizer/notes.py | 244 | 主表↔附注核对、附注内部勾稽 |
| audit_core/organizer/coverage.py | 82 | 覆盖率和附注引用状态 |
| audit_core/organizer/pipeline.py | 168 | DataOrganizer `ResultProducer` |
| audit_core/organizer/producer.py | 19 | DataOrganizerProducer |
| audit_core/task_diff.py | 101 | 新旧任务结果对照 |
| audit_core/semantics/terminology.py | 242 | 只读术语知识库、显式覆盖层、匹配 |
| audit_core/units.py | 18 | 金额单位换算族 |
| audit_core/reconciliation/engine.py | 55 | ReconciliationResult 兼容构造 |
| audit_core/reconciliation/models.py | 82 | ReconciliationResult 兼容模型 |
| application/query_service.py | 241 | envelope -> TaskView/ResultListView/DetailView/CoverageView |
| application/review_service.py | 148 | ReviewDecision 保存、校验和恢复 |
| application/view_snapshot.py | 73 | 任务索引与 `/view` 快照 |
| presentation/view_models.py | 325 | GUI/API/Excel 的唯一 DTO |
| presentation/excel_export.py | 183 | ViewModel -> XLSX |
| presentation/json_export.py | 11 | TaskView JSON 导出入口 |
| presentation/api_serializer.py | 17 | API DTO 序列化辅助 |
| migration/legacy_note_fact_producer.py | 378 | 旧附注定位 -> 附注 AmountFact，丢弃旧检查结果 |
| migration/legacy_source_projection.py | 36 | envelope -> 旧任务字段 |
| migration/legacy_result_adapter.py | 196 | 旧结果 -> UnifiedResultEnvelope |
| report_profiles.py | 108 | 发行人配置加载与查询；仍用于 `app.metadata()` |
| note_reconciliation.py | 1029 | `LEGACY FACT SOURCE (TEMPORARY)`：附注定位/表格恢复/旧比较 |
| report_adapters.py | 360 | 主表 `LEGACY / BASELINE ONLY`；discover 供临时附注定位 |
| analysis_engine.py | 156 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/document.py | 285 | 文件页提取与图像区域 OCR |
| audit_core/extraction/tesseract_setup.py | 481 | Tesseract 运行时准备与语言包校验 |
| audit_core/extraction/amounts.py | 50 | 金额与单位识别 |
| audit_core/extraction/methods.py | 15 | 提取方法常量 |
| audit_core/extraction/models.py | 200 | 旧提取与附注结构模型 |
| audit_core/extraction/navigation.py | 661 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/layout.py | 105 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/quality.py | 34 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | 90 | `LEGACY / BASELINE ONLY`；`table_from_rows` 供临时附注路径 |
| audit_core/extraction/structure.py | 181 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | 294 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/relations.py | 135 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/semantics.py | 38 | `LEGACY / BASELINE ONLY`：科目匹配包装 |
| audit_core/extraction/regions.py | 43 | 临时附注定位依赖 |
| audit_core/extraction/note_tree.py | 95 | 临时附注定位依赖 |
| audit_core/note_resolution.py | 183 | 临时附注事实定位依赖 |
| audit_core/presentation_rules.py | 121 | 临时附注列示方向依赖 |
| audit_core/reference_binding.py | 26 | 临时附注口径绑定依赖 |
| audit_core/candidate_search.py | 38 | 临时附注候选筛选依赖 |
| audit_core/semantics/relations.py | 46 | 显式派生金额路径 |
| desktop.py | 106 | 桌面应用 |
| launcher.py | 113 | 启动与依赖检查 |
| local_server.py | 48 | 本地 HTTP 服务 |

### 前端

| 文件 | 主要职责 |
| --- | --- |
| web/index.html | 页面骨架、附注结构/新旧对照/清理入口 |
| web/api_client.js | HTTP 请求与统一错误处理 |
| web/app.js | 任务列表、`/view` TaskView、结果编号、筛选、详情和 ReviewDecision 提交 |
| web/app_ext.js | 阶段视图、提取视图、历史版本、任务清理、覆盖式扩展 |
| web/config_status.js | 术语知识库/覆盖层状态提示 |
| web/style.css | 主样式 |
| web/catalog.css | 目录样式 |
| web/config.css | 配置样式 |

### 配置

| 文件 | 主要职责 |
| --- | --- |
| config/report_profiles.json | 发行人识别与默认币种/单位配置；主表分析使用部分为 legacy |
| config/terminology.default.json | 默认术语 |
| config/terminology.overrides.example.json | 显式用户覆盖层示例，不包含业务术语内容 |
| config/generic_table_grammar.json | 通用表格语法 |
| config/generic_relation_rules.json | 生产通用关系规则 |
| config/note_aliases.json | `LEGACY FACT SOURCE (TEMPORARY)`：附注标题、行和等价标签 |
| config/presentation_rules.json | `LEGACY FACT SOURCE (TEMPORARY)`：列示方向和比较证据 |
| config/report_adapter_rules.json | `LEGACY / BASELINE ONLY`：已知发行人主表适配定义 |

## 15. 测试与验证现状

当前测试覆盖：

- 金额解析、文本层 OCR、图像表格区域识别；
- 目录导航、报表章节、口径与期间绑定；
- 发行人专用主表规则和通用关系；
- 主表与附注引用核对、附注内部加总；
- `AmountFact`、`ReferenceTarget`、`CandidateDecision`；
- `NoteNode`、`Table/TableColumn/TableCell`；
- `ReconciliationResult` 与数据获取专用状态；
- 单位换算、期间兼容、列示方向映射；
- 候选筛选不使用目标金额；
- 新旧任务结果对照、任务清理和附注结构接口；
- 版本文件无 BOM、同版本服务识别、占用端口回退和 `python app.py` 进程级启动；
- 人工复核复合键 URL 编码、提取确认和审核结果保存路由；
- 一次选择多个文件时逐个创建独立任务，不再合并为同一批次任务；
- envelope 契约序列化往返、旧结果分类、迁移适配器发行人中立性；
- `/view` 任务/列表/详情/覆盖/复核接口、稳定编号和筛选；
- 任务列表索引、View 快照、紧凑 JSON 和旧任务自动索引；
- ReviewDecision 独立保存、原始结论不变、复核状态恢复；
- GUI 不读取 `file.results`；
- Excel 从 ViewModel 生成并保持 14 张工作表；
- 阶段 1 `FactCollection`、`FactBook`、多候选拒判、来源约束、关系容差、同比、附注匹配和 ResultProducer 接口；
- 迁移附注测试确认旧检查结果被丢弃、只生成 `AmountFact`，主表↔附注和附注内部勾稽由 DataOrganizer 重算；
- `app.process()` 集成测试确认旧主表分析器、旧提取流水线和旧适配入口未被调用；旧附注分析器只能经迁移事实生产器执行；
- 阶段 1 结果经 QueryService ViewModel 与 Excel 消费链闭环；
- 中国人寿 2024/2025 真实样本的主表、附注和合理性结果全部可回溯到 `fact_id`；
- 术语只读知识库、显式覆盖层、拒绝旧完整快照自动合并；
- 阶段 2A 基线仍保留：旧分析器经适配器生成的 2024/2025 工作簿语义快照为 272/190 条、14 张工作表。

最近完整回归结果：`131` 项测试通过，耗时约 528 秒。

阶段 1 真实样本输出：2024 年 1,065 条事实、68 条主表数字核对、57 条同比、50 条附注主表核对、2 条附注内部勾稽；2025 年 1,077 条事实、53 条主表数字核对、39 条同比、67 条附注主表核对、6 条附注内部勾稽。2025 旧基线中的 1 条附注核对因主表金额为“–”没有生成 AmountFact，不符合“所有结果追溯事实 ID”的验收条件，未进入公开结果。阶段 2A 的旧工作簿语义快照继续作为阶段 3 的最终裁判。

常用检查命令：

~~~powershell
python -m unittest tests.test_startup -v
python -m unittest discover -s tests -q
python -m compileall -q app.py audit_core application migration presentation tests
node --check web/api_client.js
node --check web/app.js
node --check web/app_ext.js
git diff --check
~~~

## 16. 一句话调用关系总结

~~~text
launcher/desktop/local_server
  -> app.Handler
       -> app.process
            -> app.extract -> extract_document
            -> GenericExtractionPipeline
            -> legacy_note_fact_producer（旧附注定位，仅生成附注 AmountFact）
            -> 主表 AmountFact + 附注 AmountFact -> FactCollection
            -> DataOrganizer -> UnifiedResultEnvelope
            -> legacy_source_projection（仅旧字段兼容投影）
            -> save_task
       -> QueryService -> Task/Result/Detail ViewModel
       -> /api/tasks/{id}/view
       -> presentation/excel_export.py / json_export.py
       -> /api/tasks/{id}/note-tree /comparison /cleanup
       -> web/api_client.js -> web/app.js + web/app_ext.js
~~~

阶段 2A 已冻结统一结果与 ViewModel 契约，阶段 1 已让 DataOrganizer 成为生产 producer，并保证公开检查结果可追溯到 AmountFact。阶段 2B 将把前端彻底拆分为 api_client/task_store/selectors/renderers，并将任务与处理编排移出 app.py；阶段 3 再完成通用附注事实提取并移除临时 `note_reconciliation.analyze()` 事实源。
