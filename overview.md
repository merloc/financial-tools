# 代码功能分区与主要调用关系总览

- 梳理日期：2026-11-30
- 当前版本：1.0.18（阶段 2A、阶段 1、阶段 2B、阶段 3 已完成）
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
- 后续边界：前端拆分和生产兼容投影删除已在阶段 2B 完成；阶段 3 已完成通用提取器生产接管。

## 0.2 阶段 2B 实施结果（已完成，2026-11-30 更新）

阶段 2B 已完成统一结果生产、应用编排、API、Excel 和 GUI 的最终分层：

- `app.py` 已收敛为 492 行 HTTP 组合根：只保留启动、端口回退、路由、静态资产、依赖装配、后台线程兜底和旧字段的请求时兼容投影；任务生命周期、处理、查询、复核、导出和诊断均移入 `application/` 或 `presentation/`。
- `application/task_service.py` 负责任务 JSON、索引/视图 sidecar、关闭/重开、清理、上传后建任务和 rerun/reextract 建任务。
- `application/processing_service.py` 负责统一文档预处理、主表/附注 AmountFact、FactCollection、DataOrganizer、失败 envelope 和处理统计。
- `application/extraction_service.py` 负责显式提取视图、记录筛选/详情和独立提取确认记录；`presentation/extraction_view.py` 是其稳定 ViewModel。
- `application/export_service.py` 统一主表 Excel 与 JSON 导出；`presentation/extraction_export.py` 统一显式提取模式的 Excel/JSON 导出；两者均不读取生产兼容投影。
- `application/diagnostic_service.py` 从 envelope/ViewModel 生成诊断日志，不读取年报全文。
- 生产任务不再写入 `catalog`、`results`、`reconciliation_result`；旧 `/api/tasks/{id}` 在请求时由 `project_legacy_task()` 从 envelope 生成一次性兼容响应，不回写任务。
- 事实和候选决策只存于 `result_envelope`，不再同时写入 `source["facts"]`、`source["amount_facts"]` 或 `source["candidate_decisions"]`；通用表格几何、单元格和诊断仍单独保留，供高级提取视图使用。
- 前端已拆分为 `api_client.js`、`task_store.js`、`selectors.js`、`utils.js`、`renderers/*` 和 `main.js`；删除 `app.js`、`app_ext.js`、`config_status.js`，不再覆盖 `render`、`renderRows`、`detail` 或全局 `fetch`。
- 普通审核任务和显式提取任务由 `main.js` 的单一状态机选择；两者都只调用稳定 API/ViewModel，不再读取完整任务 JSON。
- 复核决定独立保存：审核结果写 `review_decisions`，提取确认写 `extraction_reviews`；原结论和证据不被覆盖。
- PDF 页读取避免重复 PyMuPDF 文本遍历：单页仅执行一次 `dict`、一次原始文本流和一次词坐标读取；同一图片签名只在第一次出现时尝试区域 OCR，后续重复背景图不再重复 OCR。
- `ProcessingService` 在 `source["diagnostics"]["timings"]` 记录文档读取、主表提取、附注事实生产、DataOrganizer/落盘和来源总耗时，诊断日志直接输出这些分阶段数据。
- 阶段 2B 性能样本：中国人寿 2024 分阶段总耗时约从 `42.85s` 降到 `25.05s`；2025 从 `16.22s` 降到 `13.36s`。阶段 3 接管通用附注后，2025 端到端生产任务实测约 `23.36s`（文档读取 `12.93s`、主表提取 `6.10s`、附注事实 `1.34s`、组织与落盘 `0.40s`）。
- 修复后台线程启动错误：`runtime_diagnostics(APP_VERSION)` 现在通过无参数适配器注入，避免任务永久停在 `queued`；后台处理在预处理阶段异常时也会强制写入 `failed/partial`，不再留下“等待中”僵尸任务。
- `QueryService` 使用任务 JSON 中的当前来源状态、错误和进度覆盖 envelope 内可能过期的 `source.status`，避免结果已完成但界面仍显示处理中或等待中。
- 每个来源保存 `progress {percent, stage, label, updated}`。PDF 读取按页回调进度，阶段权重为文档读取 `5–65%`、主表 `75%`、附注 `88%`、组织与落盘 `100%`；普通审核和显式提取任务共用该进度。
- GUI 的文件状态标签后显示 `百分比 + 进度条`。完成后固定为 `100%`；失败也显示 `100%` 并以红色标识。任务列表同步显示处理中的平均进度。
- 后台任务由 `_launch_processing()` 启动，实际入口是带有异常兜底的 `_run_processing()`；任何未捕获的预处理异常都会收敛为终态，不再产生永久 queued 任务。
- 阶段 3 已用 `audit_core/extractor/notes.py` 替换 `legacy_note_fact_producer`，通用附注发现、跨页续表和 14 张工作表语义均已完成。

## 0.1 阶段 1 实施结果（已完成，2026-11-28）

本阶段已把生产数值入口收敛到 `AmountFact`，当前调用链为：

```text
prepare_document
  -> PreparedDocument
GenericExtractionPipeline
  -> 主表 AmountFact
extract_note_facts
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
- `migration/legacy_note_fact_producer.py`：`LEGACY / BASELINE ONLY` 历史迁移入口；生产链使用 `audit_core/extractor/notes.py`；
- `application/processing_service.py`：生产链使用统一预处理、通用主表/附注提取器和 DataOrganizer；旧主表分析器、旧提取流水线和旧附注分析器全部退出生产调用链。

当前兼容边界：

- 新任务只保存 `result_envelope` 和 `review_decisions`；旧 `catalog`、`results`、`reconciliation_result` 只由旧 API 在请求时投影，不回写任务；
- 旧主表分析器、旧提取流水线和旧附注分析器只保留为基线/回归代码；生产任务失败时不得回退到旧链；
- 阶段 1 的附注生产已由阶段 3 的通用附注提取器替换；当前生产输出不承诺与旧分析器计数相同。

阶段 1 历史验收结果（阶段 3 中附注源已被替换）：

- 单元/集成测试覆盖 `FactCollection`、`FactBook`、多候选拒判、来源约束、关系容差、同比变动、附注匹配、ResultProducer、生产链禁用旧分析器和 ViewModel/Excel 消费链；
- 中国人寿 2024：615 条主表事实 + 450 条附注事实 = 1,065 条 FactBook 事实；68 条主表数字核对、57 条同比、50 条附注主表核对、2 条附注内部勾稽；
- 中国人寿 2025：397 条主表事实 + 680 条附注事实 = 1,077 条 FactBook 事实；53 条主表数字核对、39 条同比、67 条附注主表核对、6 条附注内部勾稽；
- 所有公开检查结果均带 `fact_id` 证据；无法唯一执行的规则不进入结果列表，原因记录在 `organizer.relation_gaps` 或 `organizer.note_link_gaps`；
- 2025 旧链路中的 68 条附注主表核对有 1 条主表金额为“–”，该物理单元格按契约只能进入 PendingAmount，不能作为 AmountFact 生成核对，因此新链路生成 67 条可追溯的附注主表核对；
- `note_reconciliation.analyze()` 返回的旧检查结果不进入 envelope；附注主表核对和内部勾稽均由 DataOrganizer 从 FactBook 重新计算。

## 0.3 阶段 3 实施结果（已完成，2026-11-30 更新）

阶段 3 已完成通用提取器生产接管，生产链不再按公司选择分析器：

- 新增 `audit_core/extraction/preparation.py`，统一返回 `PreparedDocument(pages, navigation, candidate_regions, quality_report)`；目录/印刷页映射、目标页 OCR、OCR 原文替代证据和页面质量均在事实提取前完成。
- `GenericExtractionPipeline` 直接消费 `PreparedDocument`；OCR 不可用、目录不可用和无效 PDF 均退化为全文扫描或显式待确认，不影响服务启动。
- `audit_core/extractor/grid.py` 已支持同页多表、拆分年份/月日多行表头、附注列、行层级、续表链接和续表表头继承；低数字密度正文不再误判为表格。
- `audit_core/extractor/headers.py` 已支持期间、口径、币种、单位、重述列和注号列的显式绑定；缺失证据仍输出 `PendingAmount`。
- `audit_core/extractor/facts.py` 已实现报表上下文、标准术语、别名、显式 profile hint 的匹配顺序；多候选拒判，不使用金额值辅助匹配，并保留层级、坐标、期间、口径、重述和注号证据。
- 新增 `audit_core/extractor/notes.py`，通用附注提取器按附注标题、注号、口径和期间恢复表格；总计/明细事实通过 `note_links` 和 `component_fact_ids` 建立关系，不调用 `note_reconciliation.analyze()`。
- `application/processing_service.py` 默认注入 `extract_note_facts`；`application/` 与 `audit_core/extractor/` 不再导入旧发行人分析器、旧提取流水线或旧附注分析器。
- Excel 全量导出固定保留 14 张工作表；即使没有候选金额或解析诊断行，也不缩减工作表契约。
- 真实样本结果：中国人寿 2024 完整生产任务生成 `1,934` 条事实（`631` 主表 + `1,303` 附注）和 `289` 条检查；中国人寿 2025 完整生产任务生成 `1,584` 条事实（`409` 主表 + `1,175` 附注）和 `257` 条检查；中国人保 2025 经目录定位和 12 页目标 OCR 后提取 `150` 条主表事实、生成 `24` 条检查且无崩溃。
- 阶段 2A 旧分析器工作簿快照（2024/2025 为 272/190 条、14 张工作表）继续保留为回归基线，但不再作为生产输出形状或生产调用路径。


## 1. 总体结论

当前工具在阶段 2A、阶段 1、阶段 2B 和阶段 3 完成后按稳定层次组织：

1. 文档层与提取层：读取文件、恢复表格、生成 `AmountFact`；
2. 组织与核对层：主表规则、附注匹配、数字核对和合理性分析；
3. 复核层：独立 `ReviewDecision`；
4. 展示与导出层：`UnifiedResultEnvelope -> ViewModel -> GUI/API/Excel`；
5. 启动与传输层：任务、HTTP、端口、静态文件和桌面入口。

当前生产事实链为“文档预处理 -> 通用主表提取 + 通用附注提取 -> AmountFact -> FactCollection -> DataOrganizer -> UnifiedResultEnvelope -> ViewModel”。旧发行人主表分析器、旧 `ExtractionPipeline`、`analysis_engine.analyze`、`report_adapters.analyze`、`note_reconciliation.analyze()` 和 `migration/legacy_note_fact_producer.py` 都位于生产链外，只保留为回归基线或迁移测试入口。

按目标职责，仍应稳定为四个业务分区：

| 分区 | 核心职责 | 允许输出 | 禁止输出 |
| --- | --- | --- | --- |
| 1. 提取器 | 读取文档，定位主表，恢复表格与金额，记录证据 | 页面、章节、表格、金额、`AmountFact`、数据质量 | 一致、不一致、已解释等审核结论 |
| 2. 数据组织器 | 从 `FactBook` 建立报表目录、事实选择、附注匹配、覆盖状态和候选决策 | 目录、检查结果、覆盖率、`CandidateDecision`、`UnifiedResultEnvelope` | 读取 PDF/OCR、旧提取记录或按金额值挑选候选 |
| 3. 数字核对器 | `organizer/relations.py`、`organizer/notes.py` 从唯一事实执行主表、跨表和附注关系 | 规则执行结果、差异、证据、审核状态 | 重新解析 PDF、重新 OCR 或改写事实 |
| 4. 合理性分析器 | `organizer/movement.py` 从同口径相邻年度唯一事实执行同比筛查 | 变动率、异常提示、复核建议和事实 ID | 修改原始事实或使用行顺序重新解析 |

支撑分区为：

- `application/`：任务、处理、查询、复核、提取和导出应用服务；
- `presentation/`：ViewModel、API JSON、Excel/JSON 导出；
- 配置与语义资源；
- 前端模块化展示；HTTP 组合根只负责启动、路由和依赖装配。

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
- `ExportService` 不再自行遍历旧结果字典，而是委托 ViewModel 和 `presentation/excel_export.py`；
- 旧结果只在旧接口请求时由 envelope 生成兼容投影。
- DataOrganizer 只接收 `FactCollection` 语义输入，规则、同比和附注匹配不再读取 PDF 或旧 `results`；
- `ProcessingService` 已切换为“统一文档预处理 + 通用主表/附注提取 -> FactCollection/FactBook -> DataOrganizer -> UnifiedResultEnvelope”；
- `TaskService` 负责任务生命周期，`app.py` 只保留 HTTP 组合根职责；
- 前端模块不再使用 monkey patch，普通审核与提取视图由单一状态机选择。

生产链外的兼容与基线代码：

- `ExtractionPipeline.run()`、`analysis_engine.analyze`、`report_adapters.analyze`、`note_reconciliation.analyze()` 均为 `LEGACY / BASELINE ONLY`；
- `migration/legacy_note_fact_producer.py` 仅用于迁移测试和历史对照，不再由 `ProcessingService` 注入；
- `migration/legacy_baseline.py` 只保留旧规则、旧分析器和旧结果迁移回归入口；
- 阶段 3 的通用附注发现、跨页续表、列绑定、注号绑定和 14 张工作表契约已完成。

普通上传入口默认创建 `reconciliation` 任务；`mode=extraction|data|data-only` 是显式高级模式。生产事实、目录和检查均由 DataOrganizer 组织；GUI/API/Excel 不感知事实来自哪一种文件或发行人。

## 2. 全局启动与处理链

~~~text
启动工具.bat / launcher.py
  -> ensure_dependencies()
  -> DesktopApp 或 LocalHTTPServer
       -> app.Handler（只负责路由/静态资产/依赖装配）
            -> POST /api/tasks
                 -> TaskService.create()
                 -> _launch_processing() -> _run_processing()
                      -> ProcessingService.process()
                           -> progress: preparing 3%
                           -> prepare_document(extract_fn, progress_callback)
                                -> PDF pages 5–65%
                                -> TOC navigation + targeted OCR
                                -> PreparedDocument
                           -> metadata() -> report_profiles.detect_company()
                           -> GenericExtractionPipeline.run(prepared=prepared)
                                -> 主表 AmountFact
                                -> progress: 75%
                           -> extract_note_facts()
                                -> audit_core/extractor/notes.py
                                -> 附注 AmountFact + note_links/component_fact_ids
                                -> FactCollection(主表 + 附注)
                                -> progress: 88%
                           -> DataOrganizerProducer.produce(context)
                                -> FactBook -> catalog / checks / coverage
                                -> UnifiedResultEnvelope
                           -> ProcessingService.persist_envelope()
                                -> result_envelope + review_decisions
                                -> TaskService.save()
                                -> progress: 100%
            -> GET /api/tasks/{id}/view
                 -> QueryService -> Task/Result/Detail ViewModel
                 -> web/api_client.js -> web/task_store.js -> web/main.js
                 -> web/selectors.js + web/renderers/*
            -> GET /api/tasks/{id}/view/extractions
                 -> ExtractionService -> ExtractionTaskView
            -> GET /api/tasks/{id}/export
                 -> ExportService -> QueryService ViewModel -> presentation/excel_export.py
            -> GET /api/tasks/{id}
                 -> project_legacy_task()（请求时投影，不回写）
~~~

普通上传默认进入审核任务分支。仅数据获取需要显式参数 `mode=extraction`、`mode=data` 或 `mode=data-only`。

直接运行 `python app.py` 时，如果请求端口已有同版本工作台，会复用该服务并输出地址；如果端口被旧版本或其他程序占用，会自动回退到空闲端口，不再因 `WinError 10048` 直接退出。`VERSION` 使用无 BOM UTF-8 读取，避免健康检查和启动器版本判断出现隐藏字符。

“单个任务 JSON”是 `TASKS/<任务ID>.json`，即一次上传或一次 rerun 生成的完整任务快照。其结构为：

```text
task
  id / created / updated / status / stage
  generated_version / terminology metadata / parent_task_id
  files[]
    source identity / stored path / sha256 / company / year / pages
    status / progress {percent, stage, label, updated}
    result_envelope         // 唯一结果与事实来源
    review_decisions        // 独立审核复核决定
    extraction_reviews      // 仅高级提取模式的独立确认记录
    generic_tables / generic_amount_cells / generic_statement_sections
    diagnostics / navigation / quality_report
```

`result_envelope` 内含 source/catalog/facts/checks/coverage/diagnostics/reviews/candidate_decisions/metadata。生产任务不再把事实、候选决策或旧结果写第二份；旧任务仍可被迁移适配器读取。

GUI、`/view` API、提取视图和 Excel/JSON 只消费 ViewModel，不识别旧结果格式。旧 `/api/tasks/{id}` 是兼容接口，不代表生产任务存储形状。

来源状态与进度以任务 JSON 为准。envelope 中的 `source.status` 只描述生产当时的快照；`QueryService.task_view()` 必须用任务 JSON 中的当前 `status/error/progress` 覆盖它。

### 2.1 任务持久化与读取性能

阶段 2A/2B 使用轻量读模型，避免 GUI 每次打开都解析完整任务：

- 完整任务 JSON 使用紧凑序列化；
- 事实只在 `result_envelope` 中保存一次，`source["facts"]`、`source["amount_facts"]`、`source["candidate_decisions"]` 不重复落盘；
- 通用提取的 `generic_amount_facts` / `generic_pending_items` 不再重复保存；只保留表格几何、单元格和诊断供高级提取视图；
- `TASKS/.task-index/<task_id>.json` 保存任务列表摘要，`GET /api/tasks` 不逐条解析完整任务；
- `TASKS/.view-cache/<task_id>.json` 保存 `/view` 所需的最小 envelope 快照；
- 旧任务首次进入列表/视图时自动生成索引与快照；
- 普通审核和高级提取任务都只请求 ViewModel 接口，不请求完整任务 JSON；
- `QueryService` / `ExtractionService` 在边界处复用 envelope，避免展示层重新计算。
- 每个来源的诊断中保存 `timings`，用于定位后续变慢是发生在页面读取、通用提取、附注事实生产还是组织核对。
- 每个来源的任务 JSON 和 `/view` 快照保存 `progress`；列表索引也带进度，前端轮询 `/view` 后原地更新进度条。
- PDF 读取按页回调进度；进度落盘按 `5` 个百分点或约 `3` 秒节流，避免每页都重写任务 JSON。
- 完成任务的来源进度统一写为 `100%/done`；失败任务也写 `100%/failed`，使 UI 进度条能明确结束。

## 3. 分层处理功能图

~~~text
原文件
  │
  ▼
L0/L1 文档与事实生产层
  │
  ├─ [0] 共享文档预处理
  │    ├─ PDF/DOCX/DOC 页面读取
  │    ├─ 目录识别、印刷页/PDF 页映射
  │    ├─ 缺数目标页 OCR 与原文证据保留
  │    └─ PreparedDocument + 页面质量报告
  │
  ├─ [1] 通用主表事实生产器
  │    ├─ 通用表格几何恢复
  │    ├─ 多行表头、口径、重述列、注号列绑定
  │    ├─ 主表 AmountFact / PendingAmount
  │    └─ 主表章节与覆盖诊断
  │         │
  │         │ 主表事实 ID、注号与语义绑定
  │         ▼
  └─ [1B] 通用附注事实生产器
       ├─ 附注标题/注号/口径/期间分区
       ├─ note_detail / note_subtotal / note_total
       ├─ 主表↔附注 note_links
       ├─ 附注内部 component_fact_ids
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
| audit_core/extractor/notes.py | extract_note_facts | 通用附注表 -> 附注 AmountFact | 提取层 | 生产附注事实入口 |
| migration/legacy_source_projection.py | project_legacy_task | 请求时兼容投影 | 迁移层 | envelope -> 旧接口字段和 ReconciliationResult，不回写任务 |
| application/query_service.py | QueryService | task_view, result_list, detail, coverage, reviews | 应用服务 | 筛选、稳定编号和 ViewModel 生成 |
| application/review_service.py | ReviewService | save, apply, apply_many, legacy_reviews | 复核层 | ReviewDecision 校验、保存和恢复 |
| application/task_service.py | TaskService | save, get, get_view, list_summaries, create, create_rerun, delete | 应用服务 | 任务生命周期、索引/视图 sidecar、清理和 rerun/reextract |
| application/task_service.py | default_progress | percent, stage, label, updated | 应用服务 | 统一的来源进度结构，缺省为 `0%/queued/等待解析` |
| application/processing_service.py | ProcessingService | process, persist_envelope | 应用编排 | 文档 -> AmountFact -> DataOrganizer -> envelope |
| application/extraction_service.py | ExtractionService | task_view, records, detail, save_confirmation | 应用服务 | 高级提取 ViewModel 与独立确认记录 |
| application/export_service.py | ExportService | export_xlsx, export_json | 应用服务 | 从 ViewModel 统一导出 |
| application/diagnostic_service.py | diagnostic_log | 诊断日志 | 应用服务 | 从 envelope/ViewModel 生成无原文日志 |
| application/view_snapshot.py | task_summary, view_snapshot | 轻量任务索引与 /view 快照 | 应用服务 | 避免列表/视图解析完整大任务 |
| presentation/view_models.py | TaskView, SourceView, ResultListView, ResultItemView, DetailView, CoverageView, ReviewView | to_dict | 展示层 | GUI/API/Excel 的唯一 DTO |
| presentation/view_models.py | SourceView.progress | percent, stage, label, updated | 展示层 | `/view` 中的实时解析进度；任务列表和文件条共用 |
| presentation/excel_export.py | export_workbook | ViewModel 转 XLSX | 展示层 | 14 张工作表导出 |
| presentation/json_export.py | export_task_view | TaskView 转 JSON | 展示层 | 稳定 JSON 导出 |
| presentation/extraction_view.py | ExtractionTaskView | to_dict | 展示层 | 高级提取稳定 DTO |
| presentation/extraction_export.py | export_task_extraction | 高级提取 Excel/JSON | 展示层 | 从 ExtractionTaskView 导出 |
| presentation/rule_catalog.py | load_rules | 加载范表规则 | 展示层 | API 元数据和 Excel 规则 |
| app.py | Handler | do_GET, do_POST | HTTP 组合根 | 启动、路由、静态资产、依赖装配和请求时兼容投影 |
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
| audit_core/extraction/document.py | extract_document | 按扩展名分派 PDF、DOCX、DOC | ProcessingService |
| audit_core/extraction/document.py | extract_pdf | 按页读取文本/坐标，回调页码进度并执行受控的重复图片 OCR | ProcessingService 经 extract_document |
| audit_core/extraction/document.py | image_table_regions / _unique_image_regions | 识别未被文字覆盖的大图像区域；同图签名只 OCR 首次出现 | extract_pdf |
| audit_core/extraction/document.py | extract_docx | 把 Word 段落和表格行转换为统一页面节点 | extract_document |
| audit_core/extraction/document.py | _ocr_page | 调用本机 Tesseract 并返回文本、置信度和坐标 | extract_pdf, recover_regions, navigation |
| audit_core/extraction/tesseract_setup.py | ensure_tesseract | 复用本机 Tesseract，或在 Windows 首次启动时自动准备随包/已校验的私有运行时 | launcher, desktop, app, document |
| audit_core/extraction/document.py | recover_regions | 对候选区域做有限预算 OCR | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/preparation.py | prepare_document | 统一读取、目录导航、目标页 OCR、候选区域和页面质量 | ProcessingService |
| audit_core/extraction/navigation.py | locate_report / recover_target_pages | 目录定位、页差推导、目标页范围和目标 OCR | preparation |
| audit_core/extraction/navigation.py | parse_toc_page | 文字层标题与 OCR 页码按视觉行配对 | locate_report 内部 |
| audit_core/extraction/layout.py | discover_candidates | 发现页内表格候选区域 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/layout.py | region_name | 为候选区域生成局部表名或小节说明 | pipeline, export |
| audit_core/extraction/quality.py | assess_candidate | 检查缺数、OCR 可疑、视觉表格无文字等 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | reconstruct_rows | 从页面文本恢复行和单元格 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | table_from_rows | 把附注行转换为 Table/TableColumn/TableCell | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/structure.py | detect_sections | 识别报表标题、期间、口径和续表 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/structure.py | row_candidates | 用术语库匹配科目行 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | extract_records | 按章节读取科目与金额，生成 ExtractionRecord | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | ExtractionPipeline.run | 旧导航、候选区域、OCR、表格恢复、记录和关系编排 | `LEGACY / BASELINE ONLY` |
| audit_core/extractor/pipeline.py | GenericExtractionPipeline.run | 消费 PreparedDocument，恢复表格并生成主表 AmountFact/PendingAmount | ProcessingService |
| audit_core/extractor/notes.py | extract_note_facts | 通用附注分区、注号绑定和附注 AmountFact | ProcessingService |
| audit_core/extractor/notes.py | discover_note_heads / extract_note_tables | 附注标题、子标题、口径、期间与续表恢复 | extract_note_facts |
| audit_core/facts.py | facts_from_records / facts_from_table | 旧提取记录和附注 Table 的兼容事实投影 | LEGACY / BASELINE ONLY |

### 5.3 主调用关系

当前生产调用：

~~~text
ProcessingService
  -> prepare_document(path, extract_fn, progress_callback)
       -> extract_document() 按页读取 dict / raw text / words
       -> locate_report() + recover_target_pages()
       -> PreparedDocument(pages/navigation/candidate_regions/quality_report)
  -> GenericExtractionPipeline.run(prepared=prepared)
       -> grids_from_page() / docx_table_grids()
       -> amount_cells_from_table()
       -> facts_from_cells()
       -> build_sections()
  -> extract_note_facts()
       -> discover_note_heads()
       -> extract_note_tables()
       -> facts_from_note_tables()
       -> Generic Note AmountFact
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

- `GenericExtractionPipeline` 返回主表 `AmountFact`；`extract_note_facts` 返回附注 `AmountFact`。二者合并为 `FactCollection` 后只交给 DataOrganizer。
- 旧 `ExtractionPipeline.run()`、`note_reconciliation.analyze()` 和 `migration/legacy_note_fact_producer.py` 均不在生产调用链。
- `analysis_engine.py` 和 `report_adapters.py` 的旧页面发现和主表行读取逻辑仅保留作回归基线。

### 5.5 通用表格提取隔离层

2026-11-30 更新后的通用提取器已是审核任务的生产事实入口，旧兼容链只保留基线：

| 文件 | 作用 |
| --- | --- |
| `audit_core/contracts/document.py` | `DocumentPage`、`TableGrid`、`StatementSection`、`AmountCell`、`PendingAmount`、`GenericExtractionResult`；保留 OCR 原文/替代证据 |
| `audit_core/extraction/preparation.py` | `PreparedDocument`、目录导航、目标页 OCR、候选区域和页面质量 |
| `audit_core/extractor/reader.py` | 文件读取与页面契约转换 |
| `audit_core/extractor/grid.py` | 坐标行聚类、同页多表、金额列聚类、DOCX 单元格、续表与表头继承 |
| `audit_core/extractor/headers.py` | 表题分类、多行表头、期间/口径/币种/单位/重述/注号绑定 |
| `audit_core/extractor/facts.py` | `AmountFact` 与带稳定原因码的 `PendingAmount` 输出；显式 profile hint |
| `audit_core/extractor/notes.py` | 通用附注标题/注号/期间/口径恢复、附注事实与内部关系 |
| `audit_core/extractor/sections.py` | 报表分区聚合 |
| `audit_core/extractor/pipeline.py` | 消费 PreparedDocument，执行表格恢复、事实生成和覆盖诊断 |
| `config/generic_table_grammar.json` | 跨发行人表格语法、表头模式、行标记和阈值 |

调用关系：

~~~text
prepare_document(path)
  -> PreparedDocument
GenericExtractionPipeline.run(prepared=prepared)
  -> build_table_grids()
  -> extract_table_facts()
  -> build_sections()
  -> GenericExtractionResult(tables/sections/amount_cells/facts/pending_items)
extract_note_facts(pages, main_facts)
  -> note tables + note AmountFacts
~~~

边界约束：

- `audit_core/extractor` 和生产 `application/` 不导入 `ExtractionPipeline`、`evaluate_relations`、`note_reconciliation`、旧 `reconciliation` 引擎或发行人适配器；
- `audit_core` 与 `audit_core.extraction` 的公开入口改为惰性加载，避免导入隔离提取器时连带加载审核引擎；
- 新模块不输出一致/不一致结论；
- 表头或坐标证据不足时只生成 `PendingAmount`，不按金额顺序猜测期间；
- 多候选科目明确拒判，显式 profile hint 只在无唯一术语命中时使用；
- `ProcessingService` 将表格几何和单元格写入 `generic_tables`、`generic_statement_sections`、`generic_amount_cells`，构造 `FactCollection` 交给 DataOrganizer；事实只在 envelope 保存，通用失败不回退旧审核链。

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
| audit_core/organizer/notes.py | evaluate_notes | 从 FactBook 匹配主表与附注事实；优先使用通用附注事实中的 `note_links` |
| audit_core/organizer/notes.py | evaluate_note_internal | 从 `note_subtotal` / `note_total` 及组件事实 ID 重算附注内部勾稽 |
| migration/legacy_note_fact_producer.py | produce_note_facts | `LEGACY / BASELINE ONLY`：旧附注迁移测试入口，不进入生产 |
| audit_core/organizer/coverage.py | build_coverage | 从事实、目录和检查结果生成覆盖率、未覆盖项和附注引用状态 |
| audit_core/organizer/pipeline.py | DataOrganizer | 实现 `ResultProducer.produce(context)` 并输出统一 envelope |
| audit_core/organizer/producer.py | DataOrganizerProducer | 应用层生产入口 |

### 6.3 主调用关系

~~~text
prepare_document
  -> PreparedDocument
GenericExtractionPipeline
  -> 主表 AmountFact
extract_note_facts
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
       -> ProcessingService.persist_envelope（仅 canonical envelope/reviews）
       -> QueryService -> ViewModel -> GUI/API/Excel
       -> project_legacy_task（仅旧接口请求时投影，不回写）
~~~

### 6.4 当前边界

阶段 3 由 `audit_core/extractor/notes.py` 完成附注标题、注号、期间和口径恢复，并生成附注主表链接与内部组件关系。旧 `legacy_note_fact_producer` 和 `note_reconciliation.analyze()` 仅保留为迁移测试/历史对照；附注主表核对和内部勾稽全部由 DataOrganizer 从附注/主表 AmountFact 重新计算。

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
| migration/legacy_source_projection.py | project_legacy_task | 旧接口请求时从 envelope 投影，不回写 | app.Handler |
| migration/legacy_note_fact_producer.py | produce_note_facts | `LEGACY / BASELINE ONLY` 迁移测试入口 | 测试/历史对照 |

`analysis_engine.analyze`、`report_adapters.analyze`、`audit_core/extraction/relations.py`、`audit_core/note_resolution.py`、`report_adapters.discover`、`note_reconciliation.py` 和 `app.generic_relation_result` 均为 `LEGACY / BASELINE ONLY`，不参与生产输出。

### 7.3 主调用关系

~~~text
ProcessingService.process(task_id)
  -> prepare_document(path)
  -> GenericExtractionPipeline.run(prepared=prepared)
  -> extract_note_facts(pages/source/meta/main_facts)
  -> FactCollection(主表 + 附注)
  -> DataOrganizerProducer.produce(ProcessingContext(fact_collection=...))
       -> FactBook
       -> evaluate_relations(book, generic_relation_rules)
       -> evaluate_notes(book)
       -> evaluate_note_internal(book)
       -> evaluate_movements(book)
       -> build_catalog / build_coverage
       -> UnifiedResultEnvelope
  -> ProcessingService.persist_envelope(source, envelope)
       -> result_envelope + review_decisions
  -> TaskService.save()
~~~

### 7.4 规则分层现状

当前生产规则与兼容基线分开：

1. `config/generic_relation_rules.json`：生产通用关系，只使用术语概念 ID、符号和容差；
2. `config/terminology.default.json`：生产事实科目匹配；
3. `config/generic_table_grammar.json`：生产表格、表头和期间/口径绑定；
4. `config/report_adapter_rules.json`：`LEGACY / BASELINE ONLY` 的已知发行人规则；
5. `config/note_aliases.json`、`config/presentation_rules.json`：保留为附注/列示方向证据和旧基线配置；生产附注发现由通用提取器按标题、注号和表头完成。

已改善之处：

- DataOrganizer 只消费 `FactCollection` / `FactBook`；
- 所有检查结果都必须携带事实 ID 证据；
- 多候选时不使用金额值猜测；
- 规则、同比和附注比较均为纯事实函数；
- 统一 envelope 直接进入 ViewModel，不再产生第二套 UI 字典。

仍需持续优化之处：

- 通用关系规则覆盖面仍小于旧发行人规则库；
- 不同披露格式仍会产生 `PendingAmount`，需通过显式术语/规则补充；
- 旧 272/190 项工作簿语义快照仅作为回归裁判，不作为生产结果形状。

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

合理性分析已不再依赖旧主表分析器发现行和列，当前生产实现为通用同比变动筛查。占比、趋势和更细的阈值配置仍可作为后续独立规则扩展；阶段 3 的提取器完善不改变这一事实驱动边界。

## 9. 支撑分区

### 9.1 任务编排与应用服务

| 文件 | 类/函数 | 作用 |
| --- | --- | --- |
| app.py | upload_task_stage | 默认审核模式与显式数据获取模式判定 |
| app.py | existing_workbench | 检测端口上是否为指定版本的现有工作台 |
| app.py | create_local_server | 启动服务；同版本复用，端口冲突时回退到空闲端口 |
| app.py | _launch_processing / _run_processing | 启动后台任务；捕获预处理异常并把来源收敛为 `failed/100%`，任务收敛为 `partial` |
| application/processing_service.py | ProcessingService.process | 文档提取、AmountFact、DataOrganizer 和 canonical envelope |
| application/processing_service.py | update_progress / document_progress | 写入来源阶段进度，PDF 按页推进并节流落盘 |
| application/task_service.py | TaskService | 任务持久化、索引/视图 sidecar、创建、关闭和清理 |
| application/export_service.py | ExportService | ViewModel -> 主表 Excel/JSON |
| migration/legacy_baseline.py | legacy baseline | 旧规则、旧分析器和旧结果迁移回归入口 |
| application/diagnostic_service.py | diagnostic_log | 从 envelope/ViewModel 生成无原文诊断日志 |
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
| GET | `/api/tasks` | 轻量任务列表；读取 `.task-index` 摘要，包含来源状态和平均进度 |
| GET | `/api/tasks/{id}` | 旧接口兼容；返回 envelope 派生的迁移投影 |
| GET | `/api/tasks/{id}/view` | 稳定 TaskView，GUI 的主数据入口；读取 `.view-cache` 快照 |
| GET | `/api/tasks/{id}/view/results` | ResultListView，支持 section/status/category/source/q/排序/分页 |
| GET | `/api/tasks/{id}/view/results/{key}` | DetailView |
| GET | `/api/tasks/{id}/view/coverage` | CoverageView 列表 |
| GET | `/api/tasks/{id}/view/reviews` | 独立 ReviewDecision 列表 |
| GET | `/api/tasks/{id}/view/extractions` | 高级提取 ExtractionTaskView |
| GET | `/api/tasks/{id}/view/extractions/{key}` | 高级提取记录详情 |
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
| report_adapters.py | `LEGACY / BASELINE ONLY`：主表分析和旧 discovery |
| report_profiles.py | 加载、校验和查询发行人配置 |
| config/terminology.default.json | 只读内置术语知识库 |
| config/terminology.overrides.example.json | 显式用户覆盖层示例（别名/停用/新增术语） |
| audit_core/semantics/terminology.py | 只读知识库加载、覆盖层校验、别名扩展和匹配 |
| config/note_aliases.json | 旧附注基线/历史迁移使用的标题、行和等价标签配置 |
| config/presentation_rules.json | 旧附注基线和列示方向证据配置 |
| audit_core/presentation_rules.py | 旧附注流程的列示规则加载、选择和事实比较 |
| config/generic_table_grammar.json | 通用表格几何、表头、期间/口径绑定语法 |
| config/generic_relation_rules.json | 生产通用关系规则 |
| audit_core/facts.py | 金额事实、目标、候选决策与期间契约 |
| audit_core/units.py | 币种与金额单位换算族 |

### 9.4 展示与导出

| 文件 | 作用 |
| --- | --- |
| web/index.html | 页面骨架，仅加载 `type=module` 的 `main.js` |
| web/api_client.js | HTTP 请求与统一错误处理 |
| web/task_store.js | 状态、任务列表、View/详情加载、上传、复核和清理 API |
| web/selectors.js | 结果/提取筛选、状态和稳定编号选择器 |
| web/utils.js | DOM/HTML/状态标签辅助函数 |
| web/main.js | 单一阶段状态机、事件装配和 renderer 调度 |
| web/main.js | renderReconciliation/renderExtractionView | 汇总当前来源状态、解析百分比和文件进度条 |
| web/renderers/task_list.js | 任务列表、处理中平均进度和关闭/重开按钮 |
| web/renderers/result_table.js | 数字核对/合理性结果表与目录摘要 |
| web/renderers/detail_panel.js | 审核结果详情与附注证据 |
| web/renderers/review_form.js | ReviewDecision 表单和候选选择 |
| web/renderers/extraction_view.js | 高级提取列表、质量和确认表单 |
| presentation/excel_export.py | 审核结果、附注诊断、候选金额、合理性和来源定位 XLSX |
| presentation/json_export.py | 稳定 TaskView JSON |
| presentation/extraction_export.py | 高级提取 Excel/JSON，统一消费 ExtractionTaskView |
| application/export_service.py | 委托 QueryService + presentation/excel_export.py |
| application/extraction_service.py | 高级提取 ViewModel 查询与确认记录 |

前端当前调用关系：

~~~text
web/index.html
  -> web/main.js

main.js
  -> api_client.js / task_store.js / selectors.js / utils.js
  -> renderers/task_list.js
  -> renderers/result_table.js
  -> renderers/detail_panel.js
  -> renderers/review_form.js
  -> renderers/extraction_view.js

task_store.js
  -> GET /api/tasks/{id}/view（TaskView）
  -> extraction 阶段：GET /api/tasks/{id}/view/extractions（ExtractionTaskView）
  -> GET /api/tasks/{id}/view/results/{key}（DetailView）
  -> GET /api/tasks/{id}/view/extractions/{key}（提取详情）
  -> POST /api/tasks/{id}/results/{key}/review（ReviewDecision）
  -> POST /api/tasks/{id}/extractions/{record_id}/confirm（提取确认）

main.js 状态机
  -> stage == extraction ? renderExtraction() : renderReconciliation()
  -> processing 时每 2 秒重新 GET /view
  -> SourceView.status + progress -> 文件状态、百分比和进度条
  -> task_summary.files[].progress -> 任务列表平均进度
  -> 附注结构 / 任务对照 / 历史版本 / 清理入口
~~~

## 10. 文件级依赖关系

| 文件 | 主要依赖 | 被谁调用 |
| --- | --- | --- |
| app.py | 标准库、application、presentation、migration、audit_core.extractor/task_diff | launcher、desktop、浏览器 API |
| audit_core/contracts/results.py | 无 | migration, application, presentation, app |
| audit_core/contracts/document.py | 无 | extractor, extraction 基线, organizer tests |
| audit_core/extractor/reader.py | extraction.document, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/grid.py | contracts.document, grammar | GenericExtractionPipeline |
| audit_core/extractor/headers.py | extraction.amounts, grammar, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/sections.py | contracts.document | GenericExtractionPipeline |
| audit_core/extractor/facts.py | facts, contracts.document | GenericExtractionPipeline |
| audit_core/extractor/pipeline.py | reader, grid, headers, sections, facts | ProcessingService |
| migration/legacy_result_adapter.py | audit_core.contracts.results | app, application |
| application/query_service.py | contracts.results, migration, presentation.view_models | app `/view`, app export |
| application/review_service.py | contracts.results, migration | app review API |
| application/task_service.py | TaskService、view_snapshot、review_service | ProcessingService、app.Handler |
| application/processing_service.py | extractor、organizer、migration、report_profiles | app._processing_service |
| application/extraction_service.py | query_service、presentation.extraction_view | app.Handler、extraction_export |
| application/export_service.py | query_service、presentation.excel_export/json_export | app.Handler、tests |
| application/diagnostic_service.py | query_service、contracts.results | app.Handler、tests |
| application/view_snapshot.py | task/source/envelope 字段白名单 | app.save_task, task list/v API |
| presentation/view_models.py | contracts.results | query_service, excel_export, json_export |
| presentation/excel_export.py | view_models, openpyxl | ExportService |
| presentation/json_export.py | view_models, api_serializer | ExportService |
| analysis_engine.py | report_adapters.PROFILES, report_adapters.movement_checks, audit_core.extraction.amounts | `LEGACY / BASELINE ONLY` |
| report_adapters.py | report_profiles, config/report_adapter_rules.json | `LEGACY / BASELINE ONLY` |
| note_reconciliation.py | analysis_engine, report_adapters, note_resolution, reference_binding, presentation_rules, candidate_search, regions, note_tree, tables, facts | `LEGACY / BASELINE ONLY`，仅用于迁移测试/历史对照 |
| report_profiles.py | config/report_profiles.json | ProcessingService.metadata, report_adapters, note_reconciliation |
| audit_core/facts.py | contracts.document, units | extractor, organizer, ProcessingService, migration, 旧基线 |
| audit_core/organizer/fact_book.py | facts | organizer, tests |
| audit_core/organizer/catalog.py | facts, fact_book | DataOrganizer |
| audit_core/organizer/relations.py | contracts.results, facts, fact_book, config/generic_relation_rules.json | DataOrganizer |
| audit_core/organizer/movement.py | contracts.results, facts, fact_book | DataOrganizer |
| audit_core/organizer/notes.py | contracts.results, facts, fact_book | DataOrganizer |
| audit_core/organizer/coverage.py | contracts.results, facts | DataOrganizer |
| audit_core/organizer/pipeline.py | contracts.results, facts, organizer 子模块 | ProcessingService |
| migration/legacy_source_projection.py | contracts.results, facts, reconciliation.engine | app.Handler（仅旧接口） |
| migration/legacy_note_fact_producer.py | note_reconciliation, extraction.models, facts | 测试/历史对照 |
| audit_core/reconciliation/engine.py | facts, models, note_tree, extraction.models | app |
| audit_core/task_diff.py | 无 | app comparison API |
| audit_core/extraction/pipeline.py | document, navigation, layout, quality, tables, structure, semantics, relations, models, facts | `LEGACY / BASELINE ONLY`, 测试 |
| audit_core/extraction/navigation.py | document, amounts, structure | pipeline |
| audit_core/extraction/document.py | amounts, methods, tesseract_setup | ProcessingService, navigation, pipeline |
| audit_core/extraction/tesseract_setup.py | 标准库 | launcher, desktop, app, document |
| audit_core/extraction/layout.py | amounts, models, structure | pipeline |
| audit_core/extraction/relations.py | methods | pipeline |
| audit_core/extraction/structure.py | amounts, models, methods | pipeline, layout |
| audit_core/extraction/tables.py | amounts, models | 旧 pipeline / 旧 note_reconciliation |
| audit_core/extraction/regions.py | 无 | note_reconciliation |
| audit_core/extraction/note_tree.py | 无 | note_reconciliation, tests |
| audit_core/note_resolution.py | presentation_rules.UNIT_FACTORS, units | note_reconciliation, ProcessingService |
| audit_core/presentation_rules.py | facts, units | ProcessingService, note_reconciliation |
| audit_core/reference_binding.py | 无 | note_reconciliation |
| audit_core/candidate_search.py | facts, units | note_reconciliation |
| audit_core/semantics/relations.py | facts | 显式事实路径, tests |
| audit_core/semantics/terminology.py | 配置 JSON | app 装配, ProcessingService, report_adapters, note_reconciliation |
| web/main.js | 调用 ViewModel API 并编排 renderers | index.html |
| web/renderers/* | 只读 ViewModel/DetailView/ExtractionTaskView | main.js |

## 11. 功能重合与职责错位

| 模块 | 当前实际职责 | 与四分区的关系 | 后续建议 |
| --- | --- | --- | --- |
| audit_core/extraction/pipeline.py | 旧提取 + evaluate_relations | `LEGACY / BASELINE ONLY` | 不作为生产事实入口 |
| analysis_engine.py | 页面发现 + 行读取 + 主表计算 + 合理性 | `LEGACY / BASELINE ONLY` | 仅保留回归基线 |
| report_adapters.py | 页面发现 + 行读取 + 主表计算 + 合理性 | `LEGACY / BASELINE ONLY` | 仅回归基线，不进入生产 |
| note_reconciliation.py | 附注定位 + 表格恢复 + 候选定位 + 旧比较 | `LEGACY / BASELINE ONLY` | 已退出生产，仅迁移测试/历史对照 |
| audit_core/organizer/pipeline.py | 事实目录 + 关系 + 同比 + 附注 + 覆盖 | 2、3、4 的当前生产实现 | 后续可继续拆成独立服务 |
| application/processing_service.py | 统一预处理 + 通用主表/附注事实 + DataOrganizer + canonical envelope | 应用编排 | 已由通用提取器完成接管 |
| migration/legacy_baseline.py | 旧规则、旧分析器和旧结果迁移回归 | `LEGACY / BASELINE ONLY` | 不新增生产依赖 |
| migration/legacy_note_fact_producer.py | 旧附注表 -> AmountFact 的迁移测试入口 | `LEGACY / BASELINE ONLY` | 生产默认使用 `audit_core.extractor.notes` |
| web/main.js | 按 stage 选择审核/提取 renderer | 展示层状态机 | 不再覆盖核心函数 |
| migration/legacy_baseline.py | 旧范表和证据辅助函数 | 当前主流程未使用 | 仅保留回归基线 |

## 12. 目标文件分区与当前完成度

~~~text
audit_core/
  contracts/
    document.py          // 页面、表格、AmountCell、PendingAmount
    results.py           // CheckResult、ReviewDecision、UnifiedResultEnvelope、ResultProducer
  extraction/
    preparation.py       // PreparedDocument、导航、目标 OCR、页面质量
  extractor/
    reader.py            // 页面读取
    grid.py              // 多表/多行表头/续表恢复
    headers.py           // 表头、期间、口径、币种、单位、重述、注号绑定
    sections.py          // 报表分区
    facts.py             // AmountFact / PendingAmount / profile hint
    notes.py             // 通用附注标题、注号、事实和内部关系
    pipeline.py          // GenericExtractionPipeline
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
  legacy_note_fact_producer.py // 旧附注迁移测试入口，不进入生产链
  legacy_source_projection.py  // envelope -> 旧任务字段
  legacy_result_adapter.py     // 旧结果 -> envelope

application/
  task_service.py        // 任务生命周期、索引/视图 sidecar
  processing_service.py  // 文档 -> AmountFact -> DataOrganizer
  extraction_service.py  // 高级提取 ViewModel 与确认记录
  export_service.py      // ViewModel Excel/JSON 导出
  diagnostic_service.py  // 无原文诊断日志
  query_service.py       // envelope -> ViewModel
  review_service.py      // ReviewDecision 生命周期
  view_snapshot.py       // 任务索引与 /view 快照

presentation/
  view_models.py         // GUI/API/Excel 唯一 DTO
  excel_export.py        // XLSX
  json_export.py         // JSON
  api_serializer.py      // API DTO 序列化
  extraction_view.py     // 高级提取 DTO
  extraction_export.py   // 高级提取 Excel/JSON
  rule_catalog.py        // 范表规则只读加载
~~~

阶段 3 已完成统一文档预处理、通用主表/附注提取、OCR 证据保留、跨页续表、列绑定和 14 张工作表契约。旧分析器与旧提取流水线只保留在 `migration/`、顶层兼容模块和回归测试中，不进入生产链。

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

生产附注事实路径：
- `audit_core/extractor/notes.py`
旧附注基线路径：
- `audit_core/extraction/tables.py` 的 `table_from_rows`
- `audit_core/extraction/models.py` 中的 `Table` / `TableColumn` / `TableCell`
- `note_reconciliation.py`
- `report_adapters.py` 的 `discover`
- `analysis_engine.py` 的 `discover`

`LEGACY / BASELINE ONLY`：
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
- `audit_core/extractor/notes.py`（生产通用附注事实生产器）
- `migration/legacy_note_fact_producer.py`（旧附注迁移测试入口，不进入生产）

说明：`note_reconciliation.py`、`audit_core/extraction/regions.py`、`note_tree.py`、`reference_binding.py` 和旧附注表转换逻辑属于 `LEGACY / BASELINE ONLY`，只用于迁移测试与历史对照。

### 数字核对器

生产链路：
- `audit_core/organizer/relations.py`
- `audit_core/organizer/notes.py`
- `audit_core/organizer/fact_book.py`
- `audit_core/organizer/coverage.py`
- `audit_core/contracts/results.py`

兼容依赖：
- `audit_core/reconciliation/engine.py` / `models.py`：compatibility projection
- `audit_core/candidate_search.py`、`audit_core/note_resolution.py`、`audit_core/presentation_rules.py`：旧附注基线依赖
- `audit_core/extraction/relations.py`、`analysis_engine.py`、`report_adapters.py` 的旧计算：`LEGACY / BASELINE ONLY`

### 合理性分析器

- 生产：`audit_core/organizer/movement.py`
- 展示：`web/main.js` 状态机、`web/renderers/result_table.js` 合理性视图和统一 `CheckResult.section`
- 旧基线：`report_adapters.py movement_checks`、`analysis_engine.py` 的调用、`migration/legacy_baseline.py analysis_section`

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
| app.py | 492 | HTTP 组合根：启动、路由、静态资产、依赖装配、后台异常兜底和请求时兼容投影 |
| application/task_service.py | 294 | 任务持久化、列表/视图 sidecar、进度缺省、创建、关闭、清理和 rerun |
| application/processing_service.py | 549 | 统一预处理 -> 通用主表/附注 AmountFact -> DataOrganizer -> canonical envelope，并维护实时阶段进度 |
| application/extraction_service.py | 271 | 高级提取 ViewModel、筛选/详情和确认记录 |
| application/export_service.py | 62 | 主表 Excel/JSON 导出编排 |
| application/diagnostic_service.py | 79 | 从 ViewModel 生成无原文诊断日志 |
| migration/legacy_baseline.py | 305 | 旧规则/旧分析器回归入口，不在生产链 |
| audit_core/contracts/document.py | 403 | `DocumentPage`、`TableGrid`、`AmountCell`、`PendingAmount`、`GenericExtractionResult`，含 OCR 原文证据字段 |
| audit_core/contracts/results.py | 378 | `CheckResult`、`ReviewDecision`、`UnifiedResultEnvelope`、`ProcessingContext`、`ResultProducer` |
| audit_core/extractor/reader.py | 26 | 文件页面读取与契约转换 |
| audit_core/extractor/grammar.py | 83 | 通用表格语法加载与校验 |
| audit_core/extractor/grid.py | 682 | 同页多表、坐标行/列聚类、多行表头、DOCX 表格、续表与表头继承 |
| audit_core/extractor/headers.py | 311 | 表题、期间、口径、币种、单位、重述和注号绑定 |
| audit_core/extractor/sections.py | 73 | 报表分区聚合 |
| audit_core/extractor/facts.py | 262 | 主表 `AmountFact` / `PendingAmount` 投影、层级证据和显式 profile hint |
| audit_core/extractor/pipeline.py | 97 | `GenericExtractionPipeline`，消费 `PreparedDocument` |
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
| application/query_service.py | 266 | envelope -> ViewModel；当前任务状态/错误/进度覆盖 envelope 快照 |
| application/review_service.py | 150 | ReviewDecision 保存、校验和恢复 |
| application/view_snapshot.py | 73 | 任务索引与 `/view` 快照 |
| presentation/view_models.py | 327 | GUI/API/Excel 的唯一 DTO，SourceView 含实时 progress |
| presentation/excel_export.py | 184 | ViewModel -> XLSX，固定 14 张工作表契约 |
| presentation/json_export.py | 11 | TaskView JSON 导出入口 |
| presentation/api_serializer.py | 17 | API DTO 序列化辅助 |
| presentation/extraction_view.py | 126 | 高级提取稳定 DTO |
| presentation/extraction_export.py | 166 | 高级提取 Excel/JSON |
| presentation/rule_catalog.py | 31 | 范表规则只读加载 |
| migration/legacy_note_fact_producer.py | 378 | `LEGACY / BASELINE ONLY`：旧附注迁移测试入口，不进入生产 |
| migration/legacy_source_projection.py | 72 | envelope -> 旧接口请求时投影 |
| migration/legacy_result_adapter.py | 196 | 旧结果 -> UnifiedResultEnvelope |
| report_profiles.py | 108 | 发行人配置加载与查询；用于 `ProcessingService.metadata()` |
| note_reconciliation.py | 1029 | `LEGACY / BASELINE ONLY`：附注定位/表格恢复/旧比较 |
| report_adapters.py | 360 | 主表 `LEGACY / BASELINE ONLY`，不进入生产链 |
| analysis_engine.py | 156 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/document.py | 331 | 文件页提取、按页进度回调、重复图片 OCR 抑制和图像区域 OCR |
| audit_core/extraction/tesseract_setup.py | 481 | Tesseract 运行时准备与语言包校验 |
| audit_core/extraction/amounts.py | 50 | 金额与单位识别 |
| audit_core/extraction/methods.py | 15 | 提取方法常量 |
| audit_core/extraction/models.py | 200 | 旧提取与附注结构模型 |
| audit_core/extraction/navigation.py | 661 | 生产预处理复用：目录定位、页差映射和目标页 OCR |
| audit_core/extraction/layout.py | 105 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/quality.py | 34 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/tables.py | 90 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/structure.py | 181 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/pipeline.py | 294 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/relations.py | 135 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/semantics.py | 38 | `LEGACY / BASELINE ONLY`：科目匹配包装 |
| audit_core/extraction/regions.py | 43 | `LEGACY / BASELINE ONLY` |
| audit_core/extraction/note_tree.py | 95 | `LEGACY / BASELINE ONLY` |
| audit_core/note_resolution.py | 183 | `LEGACY / BASELINE ONLY` |
| audit_core/presentation_rules.py | 121 | `LEGACY / BASELINE ONLY` |
| audit_core/reference_binding.py | 26 | `LEGACY / BASELINE ONLY` |
| audit_core/candidate_search.py | 38 | `LEGACY / BASELINE ONLY` |
| audit_core/semantics/relations.py | 46 | 显式派生金额路径 |
| desktop.py | 106 | 桌面应用 |
| launcher.py | 113 | 启动与依赖检查 |
| local_server.py | 48 | 本地 HTTP 服务 |

### 前端

| 文件 | 主要职责 |
| --- | --- |
| web/index.html | 页面骨架、附注结构/新旧对照/清理入口 |
| web/api_client.js | HTTP 请求与统一错误处理 |
| web/task_store.js | 状态、任务列表、View/详情加载、上传、复核和清理 API |
| web/selectors.js | 结果/提取筛选、状态和稳定编号选择器 |
| web/utils.js | DOM、HTML 转义和状态标签 |
| web/main.js | 单一阶段状态机、事件装配和 renderer 调度 |
| web/renderers/task_list.js | 任务列表和关闭/重开 |
| web/renderers/result_table.js | 审核结果表和目录摘要 |
| web/renderers/detail_panel.js | 审核详情与附注证据 |
| web/renderers/review_form.js | ReviewDecision 表单 |
| web/renderers/extraction_view.js | 高级提取列表、质量和确认表单 |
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
| config/note_aliases.json | `LEGACY / BASELINE ONLY`：旧附注标题、行和等价标签 |
| config/presentation_rules.json | `LEGACY / BASELINE ONLY`：旧列示方向和比较证据 |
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
- GUI 模块不读取旧结果，不覆盖 `render`/`renderRows`/`detail`/全局 `fetch`；
- app 组合根、Task/Processing/Extraction/Export/Diagnostic 服务和前端模块边界静态测试；
- 前端 ES module 语法、`api_client` 可调用导出及真实 Chromium 页面加载冒烟；
- PDF 逐页进度回调、重复图片 OCR 抑制、后台启动异常终态收敛和 100% 进度条渲染；
- `/view` 当前任务状态/进度覆盖旧 envelope 快照的回归测试；
- Excel 从 ViewModel 生成并保持 14 张工作表；
- 阶段 3 统一 `PreparedDocument`、目录 OCR 证据保留、无效 PDF 全文回退；
- 阶段 3 同页多表、拆分年份/月日多行表头、低数字密度正文拒判、续表表头继承；
- 阶段 3 口径/重述列、注号列、行层级、显式 profile hint 和多候选拒判；
- 阶段 3 通用附注标题/注号/期间恢复、主表事实唯一链接和附注内部事实关系；
- 阶段 1 `FactCollection`、`FactBook`、多候选拒判、来源约束、关系容差、同比、附注匹配和 ResultProducer 接口；
- 迁移附注测试确认旧检查结果被丢弃、只生成 `AmountFact`，主表↔附注和附注内部勾稽由 DataOrganizer 重算；
- `ProcessingService` 集成测试确认旧主表分析器、旧提取流水线、旧附注分析器和发行人适配器未被调用；
- 阶段 1 结果经 QueryService ViewModel 与 Excel 消费链闭环；
- 中国人寿 2024/2025 真实样本的主表、附注和合理性结果全部可回溯到 `fact_id`；
- 术语只读知识库、显式覆盖层、拒绝旧完整快照自动合并；
- 阶段 2A 基线仍保留：旧分析器经适配器生成的 2024/2025 工作簿语义快照为 272/190 条、14 张工作表，仅用于旧路线回归。

最近完整回归结果：`155` 项测试通过，耗时 `327.748` 秒。

阶段 3 生产真实样本输出：中国人寿 2024 完整任务 `1,934` 条事实、`289` 条检查、14 张工作表，端到端约 `31.74s`；中国人寿 2025 完整任务 `1,584` 条事实、`257` 条检查、14 张工作表，端到端约 `23.36s`；中国人保 2025 未适配样本经 OCR 后提取 `150` 条主表事实、`24` 条检查，并导出 14 张工作表，工作簿可由 openpyxl 正常打开。所有公开检查均通过 `evidence_fact_ids` 可回溯到 `AmountFact`。

阶段 1 的历史对照输出（不再代表当前生产计数）：2024 年 1,065 条事实、177 条检查；2025 年 1,077 条事实、165 条检查。阶段 2A 旧工作簿快照的 272/190 条仅作为兼容基线，不作为当前通用提取器的语义等价验收数字。

常用检查命令：

~~~powershell
python -m unittest tests.test_startup -v
python -m unittest discover -s tests -q
python -m compileall -q app.py audit_core application migration presentation tests
for file in web/*.js web/renderers/*.js; do node --input-type=module --check < "$file"; done
git diff --check
~~~

## 16. 一句话调用关系总结

~~~text
launcher/desktop/local_server
  -> app.Handler（HTTP 组合根）
       -> TaskService.create/save/get
       -> _run_processing（异常兜底）-> ProcessingService.process
            -> prepare_document（文档读取、目录导航、目标 OCR、质量报告）
            -> GenericExtractionPipeline（通用主表表格/AmountFact）
            -> extract_note_facts（通用附注标题/注号/AmountFact）
            -> 主表 + 附注 AmountFact -> FactCollection
            -> DataOrganizer -> UnifiedResultEnvelope
            -> persist_envelope（仅 canonical envelope/reviews）
            -> progress 100% / done
       -> QueryService -> Task/Result/Detail ViewModel（覆盖当前来源状态/进度）
       -> ExtractionService -> ExtractionTaskView
       -> ExportService -> presentation/excel_export.py / json_export.py（固定 14 张工作表）
       -> project_legacy_task（仅旧 `/api/tasks/{id}` 请求时投影）
       -> web/main.js -> task_store/selectors/renderers -> 进度百分比和进度条
~~~

阶段 2A 冻结统一结果与 ViewModel 契约；阶段 1 让 DataOrganizer 成为生产 producer 并保证结果可追溯到 AmountFact；阶段 2B 完成 Task/Processing/Extraction/Export/Diagnostic 服务拆分、前端模块化、生产兼容投影删除、后台异常终态收敛和逐页解析进度；阶段 3 完成统一文档预处理、OCR 证据、通用主表/附注提取、跨页续表、列绑定、注号绑定和 14 张工作表契约，生产链不再按公司选择分析器。
