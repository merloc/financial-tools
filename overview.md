# Overview

这是当前生产代码的功能分区和架构边界说明。本文按 2026-12-05 工作区更新，
覆盖 R0、R1.1-R1.8、OCR 波次、文档结构树、页面角色、TableContext、规则台账和运行诊断。
`tests/`、构建产物、验收输出和运行日志不纳入功能类清单。

名词约定：

- “入口文件”表示主要包含自由函数、命令行解析或进程启动逻辑的文件，这类文件可以
  没有业务类。
- “契约”表示跨模块传递的数据结构、协议或冻结接口；“实现”表示当前实际运行的
  派生类或具体服务。
- 纯数据结构、枚举、协议和函数式编解码器不逐项展开，只在其所属文件中说明用途。
- 一个类只在本节出现一次；跨层依赖统一列在“功能有交叉的部分”。
- 本文描述当前代码事实；`observability/` 已是运行日志子系统。

当前至少有两条生产调用链：Web 工作台链路和批量验收链路。它们共享同一套任务
处理装配、抽取、组织和 canonical 结果契约。

```text
Web 工作台
  app.py 模块装配 -> application/bootstrap.assemble_web() -> WebServices
  launcher.py / desktop.py -> LocalHTTPServer(app.Handler)
    -> TaskService / QueryService / ReviewService / ExtractionService / ExportService
    -> 后台 _run_processing() -> application/task_runner.run_task()
         -> ProcessingService.process() -> ProcessingCoordinator
              -> DocumentExtractionStage
                   -> prepare_document()
                        -> 目录 OCR / 页码锚点
                        -> 稀疏预扫 / ScanRun
                        -> OCR 四波次 / 批次执行
                        -> provisional DocumentStructure
                   -> GenericExtractionPipeline
                        -> build_table_grids()
                        -> apply_table_contexts()
                        -> extract_table_facts()
                        -> build_sections()
              -> FactAssemblyStage
                   -> extract_note_facts()
                   -> apply_table_contexts()
                   -> final DocumentStructure
              -> AnalysisStage
                   -> DataOrganizerProducer
                        -> DataOrganizer
                             -> FactBook context gate
                             -> RuleExecutor / note links
                             -> relations / notes / movement / coverage / catalog
              -> UnifiedResultEnvelope
                   -> TaskService
                        -> QueryService -> ViewModel -> Web

批量验收
  tools/batch_eval.py
    -> application/audit_api.py
       -> BatchService
            -> runtime_factory.build_runtime() -> bootstrap.assemble_runtime()
                 -> ProcessingService.process() -> ProcessingCoordinator
                      -> 同上生产链
            -> MetricEvaluator
            -> AcceptanceEvaluator
            -> BatchExporter
                 -> batch_summary.json / xlsx / markdown
```

## 入口与传输

入口层负责进程启动、依赖检查、端口管理、桌面窗口、HTTP 请求分发和静态资源。
它不负责表格恢复、事实生成或勾稽规则。

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `launcher.py` | 无类入口 | `main()` 负责依赖检查、OCR 运行准备、已有工作台探测、本地服务启动和浏览器打开。 |
| `desktop.py` | `DesktopApp` | 提供桌面启动窗口，读取服务状态并负责关闭由当前窗口启动的本地服务。 |
| `local_server.py` | `LocalHTTPServer` | 提供可复用端口和版本化服务记录；`launcher.py`、`desktop.py` 直接创建服务，`app.create_local_server()` 也提供创建入口。 |
| `app.py` | `Handler` | 处理本地 HTTP 请求、上传、任务操作、视图读取、复核、导出和诊断下载；大部分业务计算委托给 application 服务。 |
| `app.py` | 无业务类 | 提供 `create_local_server()`、任务存取适配和后台线程启动；业务服务由 `application/bootstrap.py` 装配。 |

当前路由主要分为任务列表、任务视图、结果详情、提取视图、复核写入、诊断下载、
术语规则和导出接口。GUI 只通过本地 HTTP JSON 与后端交互。

## 应用与公共 API

应用层负责一次任务或一次批次的编排、持久化、查询、验收和导出。公共 API 对批量工具
保持稳定，内部服务可以重构但不能改变五个入口语义。

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `application/audit_api.py` | 无类公共门面 | 暴露 `run_reconciliation`、`load_reconciliation_result`、`compare_reconciliation_results`、`export_reconciliation_result` 和 `inspect_capabilities`，由 `tools/batch_eval.py` 调用。 |
| `application/bootstrap.py` | `AuditRuntime`、`WebServices` | 当前唯一应用组合根：`assemble_task_processing()` 装配共享任务处理链，`assemble_web()` 装配 Web 服务，`assemble_runtime()` 装配批次运行时，`assemble_batch()` 装配批次服务。 |
| `application/runtime_factory.py` | 无类兼容入口 | `build_runtime()` 委托 `bootstrap.assemble_runtime()`，保持既有批次调用。 |
| `application/batch_service.py` | `InventoryFile` | 保存单个输入文件的哈希、相对路径、扩展名、支持状态和重复路径，供批次清单和结果构建使用。 |
| `application/batch_service.py` | `BatchService` | 扫描或接收输入、复用完成产物、逐文件调用生产处理链、隔离失败、计算指标、执行验收并写出批次运行产物。 |
| `application/task_service.py` | `TaskService` | 管理任务 ID、工作文件、任务 JSON、索引和视图侧缓存，以及关闭、重跑、清理和子任务创建。 |
| `application/processing_service.py` | `ProcessingService` | 兼容门面和依赖注入入口；接收 `prepare_fn`、`generic_pipeline_factory`、`note_fact_producer`、`producer_factory` 等可替换组件，`process()` 委托 `ProcessingCoordinator`。 |
| `application/processing/coordinator.py` | `ProcessingCoordinator` | 按任务和文件固定编排抽取、事实、分析、持久化和失败 envelope，不直接实现解析或规则。 |
| `application/processing/extraction_stage.py` | `DocumentExtractionStage` | 调用准备函数、记录 OCR 计划诊断、运行 `GenericExtractionPipeline`，并把 provisional/final 结构快照写回 source。 |
| `application/processing/note_stage.py` | `FactAssemblyStage` | 选择附注页码范围，调用附注事实 producer，合并主表/附注事实和 pending，并回写 final 结构树。 |
| `application/processing/analysis_stage.py` | `AnalysisStage` | 通过注入的 producer factory 生成 canonical envelope，并只记录分析摘要。 |
| `application/processing/persistence.py` | `ResultPersistenceStage`、`persist_envelope` | 保存任务 envelope、诊断和文件状态；不参与事实或规则计算。 |
| `application/processing/progress.py` | `ProgressRecorder` | 统一更新任务进度、日志和保存边界。 |
| `application/query_service.py` | `QueryService` | 从 `result_envelope` 构建任务、结果列表、详情、覆盖和复核视图；处理中任务可生成只读占位 envelope。 |
| `application/review_service.py` | `ReviewService` | 校验并保存独立复核决定，把决定同步回 envelope，但不覆盖原始事实、证据或结论。 |
| `application/extraction_service.py` | `ExtractionService` | 从 canonical 提取任务数据构建高级提取目录、记录列表、详情和人工确认视图。 |
| `application/export_service.py` | `ExportService` | 从任务和 ViewModel 生成审核 Excel/JSON，不参与事实计算；当前 Web JSON 导出路由直接调用 `presentation/json_export.py`，Excel 导出使用此服务。 |
| `application/evaluation_metrics.py` | `MetricEvaluator` | 从文件结果、envelope 和诊断生成文件级与批次级指标，并投影事实绑定工作单、OCR 必需目标执行率和接受率；由 `BatchService` 调用。 |
| `application/evaluation_rules.py` | `AcceptanceRule` | 保存一条验收规则的 ID、作用域、指标、操作符、阈值、严重级别和消息。 |
| `application/evaluation_rules.py` | `AcceptanceConfig` | 保存验收 profile、规则集合、来源路径和配置哈希。 |
| `application/evaluation_rules.py` | `AcceptanceEvaluator` | 按 run、file、file group 和 baseline delta 作用域执行规则，并返回批次验收与逐文件验收结果。 |
| `application/diagnostic_service.py` | 无类适配器 | `diagnostic_log()` 从任务、canonical envelope、日志索引和质量快照组装隐私受限的文本诊断摘要，由 `app.Handler` 的诊断接口调用。 |
| `application/iteration_api.py` | 稳定迭代门面 | 冻结事实重放和迭代结果读取的唯一 application 入口；工具不得直接导入内部 evaluator、MetricEvaluator 或 organizer producer。 |
| `application/task_runner.py` | 无类应用服务 | 后台任务处理、资源采样、异常落盘和会话关闭；由 `app._run_processing()` 触发。 |
| `application/task_actions.py` | 无类应用服务 | 处理确认、复核、来源查找和导出区域显示名，Handler 只转交请求数据。 |
| `application/extraction_export_service.py` | 无类应用服务 | 准备提取视图和记录，再调用 presentation 的 JSON/Excel 序列化函数。 |
| `application/view_snapshot.py` | 无类投影器 | `task_summary()` 和 `view_snapshot()` 生成任务索引及最小视图快照，由 `TaskService` 调用。 |

### 公共 API 与内部服务的边界

```text
tools/batch_eval.py
  -> application/audit_api.py（冻结门面）
       -> BatchService
       -> MetricEvaluator
       -> AcceptanceEvaluator
       -> BatchExporter

app.py 加载 -> bootstrap.assemble_web() -> WebServices
LocalHTTPServer(app.Handler)
  -> TaskService / QueryService / ReviewService / ExtractionService / ExportService
  -> task_runner.run_task() -> ProcessingService -> ProcessingCoordinator
```

批量工具不能直接导入 `TaskService`、`ProcessingService`、`MetricEvaluator`、
抽取器、组织器或展示导出实现。当前公共 API 不暴露内部服务实例。

## 契约与领域模型

契约层负责跨进程、跨任务、跨工具传递的数据结构和稳定结果边界。所有最终结果以
`UnifiedResultEnvelope` 为准，查询、复核、导出和验收不建立第二套结果来源。

| 文件 | 数据结构 | 功能与调用关系 |
|---|---|---|
| `audit_core/contracts/audit_api.py` | `ReconciliationRunRequest`、`ExecutionOptions`、`AcceptanceOptions` | 定义批次运行的输入、执行选项和验收选项。 |
| `audit_core/contracts/audit_api.py` | `ProgressEvent`、`MetricValue`、`AcceptanceResult`、`ReconciliationFileResult`、`ReconciliationRunResult` | 定义进度、指标、验收和批次结果；由 `BatchService`、公共 API 和 `BatchExporter` 共用。 |
| `audit_core/contracts/audit_api.py` | `FileComparison`、`ReconciliationComparison` | 定义基线与候选的文件级和批次级比较结果。 |
| `audit_core/contracts/audit_api.py` | `ExportRequest`、`ExportArtifact`、`AuditCapabilities`、`AuditApiError` | 定义导出、能力查询和稳定错误边界。 |
| `audit_core/contracts/document.py` | `DocumentPage`、`GridLine`、`TableGridCell`、`TableGridRow`、`TableGridColumn`、`TableRegion`、`TableGrid` | 定义页面、视觉网格和表格区域；`DocumentPage` 带文本/标签/数字/结构来源分层，`TableGrid` 带节点、父节点、上下文路径和候选字段。 |
| `audit_core/contracts/document.py` | `StatementSection`、`AmountCell`、`PendingAmount`、`GenericExtractionResult` | 定义报表章节、金额单元格、未解决金额和通用提取结果。 |
| `audit_core/contracts/structure.py` | `DocumentStructure`、`StructureNode`、`TableContext`、`ScanRun` | 定义章节、主表、附注、续表、表格、扫描段和上下文的稳定契约；支持 provisional/final 状态和父子一致性校验。 |
| `audit_core/contracts/results.py` | `UnifiedResultEnvelope` | 保存来源、报表目录、事实、检查、覆盖、诊断、复核和候选决定，是 canonical 结果唯一入口。 |
| `audit_core/contracts/results.py` | `CheckResult`、`ReviewDecision` | 定义不可覆盖的检查结论和独立人工复核决定。 |
| `audit_core/contracts/results.py` | `ProcessingContext`、`ResultProducer` | 定义结果生产者输入和 `produce()` 输出边界；`DataOrganizerProducer` 实现该协议。 |

## 数据抽取器

数据抽取器负责把文档转换成页面、表格、金额单元格和事实。它不生成“一致/不一致”
结论，也不依赖 application、presentation、web 或任务存储。

```text
document path / prepared pages
  -> extract_document()
  -> PreparedDocument
       -> pages / navigation / candidate regions / coverage
       -> TOC anchors / sparse probes / scan runs
       -> OCR task graphs / wave budget / result cache
       -> provisional DocumentStructure
  -> GenericExtractionPipeline
       -> build_table_grids()
       -> apply_table_contexts()
       -> extract_table_facts()
       -> build_sections()
  -> tables / amount cells / facts / pending / final structure snapshot
```

### 文档读取、准备与 OCR

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extraction/document.py` | 无类读取实现 | 解析 PDF、DOCX 和 DOC，提取文本、词坐标、图片区域、视觉表格线索和页面方法，并处理基础 OCR 调用；由 `extract_document()` 和运行时准备调用。 |
| `audit_core/extraction/preparation.py` | `PreparedDocument` | 保存页面、导航、候选区域、覆盖率、OCR 计划、页面几何、质量报告、扫描段、结构树和阶段耗时；负责 R1 目录/锚点/稀疏探测/波次/R1 开关编排。 |
| `audit_core/extractor/context_rules.py` | `ContextRuleEngine` | 从 `context_rules.json` 解释报表推断、局部角色和非概念标签；抽取代码不再维护标签专用上下文分支。 |
| `audit_core/config.py` | 无类配置网关 | 通过 `config_manifest.json` 校验配置路径、schema 和 digest；生产 loader 拒绝未登记或 candidate 配置。 |
| `audit_core/extraction/coverage.py` | `PageCoverage` | 保存页面字符、金额、数字行、表格区域、图片占比、状态和证据，用于判断是否需要 OCR。 |
| `audit_core/extraction/navigation.py` | `NavigationPolicy` | 定义目录页识别和 OCR 导航策略；正文发现只从合格页面角色生成目标，重复起点或反序范围进入 `range_issues` 并安全降级。 |
| `audit_core/extraction/page_roles.py` | `classify_page_role()` | 使用结构化标题、数字行和章节标记区分财务报表索引、管理层讨论、主表、附注、补充资料和叙述页。 |
| `audit_core/extraction/evidence.py` | 无类融合器 | 融合原生文字和 OCR 证据，按 OCR 新增数字、头部证据和置信度接受区域结果；由 OCR 执行和准备阶段调用。 |
| `audit_core/extraction/regions.py` | `RegionProvider` | 定义候选区域提供接口。 |
| `audit_core/extraction/regions.py` | `DeterministicRegionProvider` | 根据文本行、坐标和表格结构生成确定性的候选区域，供抽取准备和诊断使用。 |
| `audit_core/extraction/tesseract_setup.py` | `ProvisionError`、`Asset` | 表示 OCR 运行准备失败并描述受校验的语言资产；由安装、探测和启动检查调用。 |
| `audit_core/extraction/tesseract_setup.py` | 无类函数集合 | 提供可执行文件查找、tessdata 校验、运行时探测、语言包准备和状态报告。 |

### OCR 目标规划与批次执行

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extraction/ocr_tasks.py` | `PageGeometry` | 保存页面词、行、数字列、文本列、表区域和几何指纹，供候选分类、区域规划和抽取复用。 |
| `audit_core/extraction/ocr_tasks.py` | `PageGeometryCache`、`PageGeometryBuilder` | 复用页面几何并构建行列、列中心、表格区域和稳定指纹。 |
| `audit_core/extraction/ocr_tasks.py` | `OcrTarget` | 描述一个 OCR 目标页、区域、来源、优先级、语言、PSM、缩放和预估成本。 |
| `audit_core/extraction/ocr_tasks.py` | `OcrBatch`、`OcrResult` | 保存多目标批次计划以及逐目标 OCR 文本、词、置信度、耗时和错误。 |
| `audit_core/extraction/ocr_tasks.py` | `TableAmountCandidateClassifier` | 根据覆盖率、表头、金额行、数字列、视觉证据和说明文本判断页面是否需要 OCR。 |
| `audit_core/extraction/ocr_tasks.py` | `OcrTargetPlanner` | 合并导航、覆盖率和图片目标，选择表带、金额列或表头带区域，标记 P0/P1/P2 优先级并规划有限扩围；原生文字充分页保留明确跳过原因。 |
| `audit_core/extraction/ocr_tasks.py` | `OcrBatchScheduler` | 按成本拆分批次、去重目标并保持目标 ID 与结果一一映射。 |
| `audit_core/extraction/ocr_probe_planner.py` | 无类规划器 | 从目录目标范围生成 `1/2/3/5/8` 稀疏探测页，受最大间隔和章节目标上限约束。 |
| `audit_core/extraction/scan_runs.py` | `detect_scan_runs()` | 仅依据页级覆盖率识别连续扫描段，保留章节、前后原生边界和页面证据，不启动 OCR。 |
| `audit_core/extraction/ocr_waves.py` | `OcrWaveBudget` | 约束 `toc / bootstrap / scan_run / numeric` 四个常规逻辑波次，并给任务图和批次打波次标记。 |
| `audit_core/extraction/ocr_planner.py` | `OcrRequest` | 保留旧 OCR 请求契约，作为统一任务图的兼容入口。 |
| `audit_core/extraction/ocr_executor.py` | 无类执行器 | 把多个 OCR 目标渲染成 TIFF 批次，调用 Tesseract TSV，解析结果并隔离批次失败；按文件指纹和目标参数缓存成功结果，跨波次整页覆盖后跳过重复区域 OCR。 |
| `audit_core/extraction/r1_acceptance.py` | `compare_r1_runs()` | 对比旧链和 R1 链的事实数、检查数、附注事实数、OCR 启动数、结构状态、非法范围、索引误命中、附注截断、伪表、期间绑定率和高置信错误门。 |

### 通用表格与事实抽取

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extractor/pipeline.py` | `GenericExtractionPipeline` | 串联表格网格、金额事实和报表章节，输出 `GenericExtractionResult` 和诊断；不生成勾稽结论。 |
| `audit_core/extractor/structure_tree.py` | `build_provisional_structure()` | 将目录目标和扫描段投影为 provisional 文档树，不生成事实。 |
| `audit_core/extractor/table_context.py` | `apply_table_contexts()` | 将主表、附注、续表和未知表绑定到 final 结构节点；续表继承父表 scope/currency/unit/period 和 context_path。 |
| `audit_core/extractor/grid.py` | `GridBuildDiagnostics` | 保存网格构建的诊断信息；附注模式按连续短标签行块拆表，拒绝叙述正文、法规编号和弱数字行伪表。 |
| `audit_core/extractor/notes.py` | `NoteHead` | 保存附注标题、编号、范围、页和候选表格信息，由附注事实生产调用。 |
| `audit_core/extractor/grammar.py` | `GrammarError` | 表示通用表头语法无效；由 `load_grammar()`、表头识别和测试使用。 |
| `audit_core/extractor/facts.py` | 无类实现 | 从表格金额单元格生成绑定事实和 pending 项；按标签、金额、概念、期间、口径、币种和单位分别记录绑定状态；上下文缺失时只从重复精确行推断报表类型，附注行使用稳定的文档内局部概念和显式原始标签回退。 |
| `audit_core/extractor/headers.py` | 无类实现 | 识别表题、报表类型、期间、口径、币种和单位，并绑定到列。 |
| `audit_core/extractor/sections.py` | 无类实现 | 根据表头、期间和页面延续关系构建报表章节。 |
| `audit_core/extractor/reader.py` | 无类实现 | 把原始页面、准备结果或文档输入统一转换为页面对象。 |
| `audit_core/extractor/notes.py` | 无类实现 | 发现附注标题、同页多个表格块和附注事实；继承页内期间与同注号表头，相邻页行标签重合时建立保守续表，输出未解决证据和链接诊断。 |

### 抽取 Provider

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extraction/providers.py` | `LayoutProvider`、`TableStructureProvider`、`LabelResolverProvider` | 定义布局、表格结构和标签解析的可替换接口。 |
| `audit_core/extraction/providers.py` | `DeterministicLayoutProvider`、`DeterministicTableStructureProvider` | 提供当前默认的确定性布局和表格结构实现。 |
| `audit_core/extraction/providers.py` | `TerminologyLabelResolver` | 通过术语库解析标签。 |
| `audit_core/extraction/providers.py` | `ProviderRegistry` | 保存已装配的 provider，并向运行时输出 provider 诊断。 |

## 数据组织器与合理性分析

数据组织器只消费事实和规则，不读取 PDF、不调用 OCR。它负责事实唯一选择、报表目录、
主表关系、附注关系、附注内部关系、同比合理性、覆盖率和最终 envelope。

```text
FactCollection
  -> FactBook
       -> 唯一事实选择 / 候选决策
  -> build_catalog()
  -> evaluate_relations()
  -> evaluate_notes()
  -> evaluate_note_internal()
  -> evaluate_movements()
  -> build_rule_ledger()
  -> build_coverage()
  -> UnifiedResultEnvelope
```

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/facts.py` | `Period`、`ReferenceTarget` | 定义期间和附注引用目标。 |
| `audit_core/facts.py` | `AmountFact` | 统一表达主表和附注金额事实，携带来源、口径、期间、单位、方法和证据。 |
| `audit_core/facts.py` | `FactCollection` | 汇总事实、pending 项和抽取诊断，供组织器消费。 |
| `audit_core/facts.py` | `CandidateDecision` | 记录事实候选选择、拒绝和约束证据。 |
| `audit_core/organizer/fact_book.py` | `FactKey` | 定义事实唯一键。 |
| `audit_core/organizer/fact_book.py` | `FactSelection` | 保存一次事实选择及候选集合。 |
| `audit_core/organizer/fact_book.py` | `FactBook` | 建立事实索引、唯一事实选择、冲突和候选决策；对携带 R1 字段的未知/不完整上下文事实执行可配置 gate，旧事实保持兼容。 |
| `audit_core/organizer/note_links.py` | `build_note_link_ledger()` | 按注号、科目、口径、期间、币种和单位生成 linked/conflict/data_missing 台账，不使用金额筛选。 |
| `audit_core/organizer/pipeline.py` | `DataOrganizer` | 固定编排目录、关系、附注、内部加总、同比、范表规则台账、覆盖和 envelope 构建；记录上下文阻断和注号链接状态。 |
| `audit_core/organizer/producer.py` | `DataOrganizerProducer` | 实现 `ResultProducer`，把事实集合交给 `DataOrganizer` 并返回 canonical envelope。 |
| `audit_core/organizer/relations.py` | 无类规则执行器 | 加载通用关系规则，解析操作数、计算差异、生成证据和候选决策。 |
| `audit_core/organizer/notes.py` | 无类规则执行器 | 核对主表与附注金额以及附注内部小计关系。 |
| `audit_core/organizer/movement.py` | 无类规则执行器 | 基于同口径相邻年度事实生成同比合理性检查。 |
| `audit_core/organizer/coverage.py` | 无类汇总器 | 生成报表、检查、附注和关系缺口覆盖状态。 |
| `audit_core/organizer/catalog.py` | 无类汇总器 | 从事实和报表章节生成报表目录。 |
| `audit_core/organizer/rules/registry.py` | `load_reconciliation_items` | 校验 161 项范表注册表、legacy 规则单一执行所有者，并输出目录哈希和版本。 |
| `audit_core/organizer/rules/executor.py` | `RuleExecutor`、`RuleRunResult` | 唯一规则族执行入口，把关系、附注、附注内部和同比转换成 `RuleOutcome`，再统一投影 checks、gaps 和 ledger。 |
| `audit_core/organizer/rules/ledger.py` | `build_rule_ledger`、`summarize_rule_ledger` | 按范表项生成 executed/data_missing/not_applicable 与证据、缺失原因汇总；planned 不计通过。 |
| `audit_core/semantics/terminology.py` | `TerminologyStore` | 加载默认术语、覆盖层、别名和摘要哈希，提供标签解析。 |
| `audit_core/semantics/relations.py` | `Derivation` | 定义可推导金额关系并被关系规则使用。 |
| `audit_core/presentation_rules.py` | `PresentationRule` | 定义展示方向、单位换算和舍入规则，用于事实对照。 |
| `audit_core/note_resolution.py` | 无类规则工具 | 提供附注规则加载、候选记录、期间解析和金额比较。 |
| `audit_core/units.py` | 无类工具 | 提供单位族和可换算判断。 |

## 展示、前端与导出

展示层只消费 canonical envelope 或 ViewModel，不重新解析文档。前端通过本地 HTTP
读取任务视图、结果列表、详情、提取视图和复核状态。

| 文件 | 类/函数 | 功能与调用关系 |
|---|---|---|
| `presentation/view_models.py` | `ReviewView`、`ResultItemView`、`DetailView`、`SourceView`、`CoverageView`、`ResultListView`、`TaskView` | 定义 GUI、API 和 Excel 的稳定 ViewModel，由 `QueryService` 构建。 |
| `presentation/batch_view.py` | `BatchMetricView`、`BatchCheckView`、`BatchFactView`、`BatchPendingView`、`BatchFileView`、`BatchWarningView`、`BatchReportView` | 定义批次报告专用展示结构，由 `build_report_view()` 构建。 |
| `presentation/batch_export.py` | `BatchExporter` | 把 `ReconciliationRunResult` 导出为 JSON、CSV、XLSX 和 Markdown；除既有指标/检查/事实外，还投影提取质量、勾稽质量、规则缺口和负向用例。 |
| `presentation/extraction_view.py` | `ExtractionRecordView`、`ExtractionSourceView`、`ExtractionTaskView` | 定义高级提取工作台视图，由 `ExtractionService` 构建。 |
| `presentation/excel_export.py` | 无类导出器 | 生成审核结果的 14 张工作表，由 `ExportService` 调用。 |
| `presentation/json_export.py` | 无类导出器 | 输出任务 ViewModel JSON，由 `ExportService` 调用。 |
| `presentation/extraction_export.py` | 无类导出器 | 只接收 application 准备的视图和记录并序列化高级提取 JSON/Excel。 |
| `presentation/api_serializer.py` | 无类序列化器 | 把 ViewModel 序列化为 API JSON 字节。 |
| `presentation/rule_catalog.py` | 无类加载器 | 读取范表规则目录供界面查看，不参与自动结论。 |
| `web/api_client.js` | 无类模块 | 封装 HTTP 请求和错误处理。 |
| `web/task_store.js` | 无类状态模块 | 维护任务状态并调用上传、视图、复核、重跑、重新提取和清理接口。 |
| `web/selectors.js` | 无类函数集合 | 过滤和编号结果、提取记录并提供状态显示映射。 |
| `web/main.js` | 无类前端编排 | 维护页面状态、查询参数、按钮、当前视图和事件绑定。 |
| `web/renderers/task_list.js` | 无类渲染器 | 渲染任务列表和选择状态。 |
| `web/renderers/result_table.js` | 无类渲染器 | 渲染核对结果表和报表目录。 |
| `web/renderers/detail_panel.js` | 无类渲染器 | 渲染事实证据、附注证据和复核详情。 |
| `web/renderers/review_form.js` | 无类渲染器 | 生成并绑定复核表单。 |
| `web/renderers/extraction_view.js` | 无类渲染器 | 渲染高级提取视图、候选区域和确认界面。 |

## 配置与工具

| 路径 | 角色 |
|---|---|
| `config/generic_table_grammar.json` | 通用表头、表题和列语法。 |
| `config/config_manifest.json` | 运行时配置白名单、schema 和必填状态。 |
| `config/context_rules.json` | 报表推断、非概念过滤、附注局部角色和 FactBook 上下文门声明。 |
| `config/generic_relation_rules.json` | 主表和附注通用关系规则。 |
| `config/reconciliation_items.json` | 161 项机器可读范表参考目录；不含样本金额、固定页码和发行人分支。 |
| `config/iteration_policy.json` | 迭代预算、停滞阈值、风险等级和必需指标。 |
| `config/iteration_backlog.json` | 下一轮候选队列和阻塞状态。 |
| `config/note_aliases.json` | 附注标签等价和行映射。 |
| `config/presentation_rules.json` | 展示方向、单位和舍入规则。 |
| `config/terminology.default.json` | 只读默认术语知识库。 |
| `config/terminology.overrides.example.json` | 用户术语覆盖层示例。 |
| `config/report_profiles.json` | 发行人别名、币种和金额单位默认值。 |
| `config/extraction_policy.json` | OCR、候选分类、扫描段探测、四波次预算、批次档位、缓存和 R1 功能开关。 |
| `config/batch_acceptance.example.json` | 批次验收规则示例。 |
| `config/reconciliation_acceptance.json` | 六文件黄金集 SHA-256、最低检查数、必备概念和负向用例阈值。 |
| `report_profiles.py` | 加载发行人 profile，执行公司和年度检测并提供金额默认值。 |
| `tools/batch_eval.py` | 无类命令行入口，只调用 `application/audit_api.py` 的五个公共入口和导出能力。 |
| `tools/organizer_regression.py` | 无类入口 | 流式读取冻结任务事实，重新运行组织器并生成提取质量、勾稽质量、负向用例和全量对比报告。 |

## 当前日志与诊断

顶层 `observability/` 是独立运行日志子系统；Web 任务和批次分别创建会话。

| 路径/模块 | 当前能力 | 边界问题 |
|---|---|---|
| `application/diagnostic_service.py` | 从日志索引、质量快照、任务诊断和 envelope 组装隐私受限的文本诊断摘要。 | 日志缺失时回退到既有任务诊断和 envelope。 |
| `application/batch_service.py` | inventory 前创建日志会话，连续写运行、文件、阶段、异常、资源和质量事件。 | `SIGKILL` 无法捕获，已刷新日志仍保留。 |
| `artifacts/<sha>/diagnostics.json` | 保存文档、通用抽取、OCR、质量和组织器诊断。 | 这是结果产物，不是连续事件流。 |
| `artifacts/<sha>/summary.json` | 保存运行指纹和完整文件结果，用于复用和持久化。 | 包含完整 envelope，体积大，不适合作为运行日志。 |
| `app.py` | 后台任务拥有独立日志会话；异常堆栈写入 `errors.jsonl`。 | 任务删除时删除对应日志目录。 |
| `tools/batch_eval.py` | 命令行输出进度、错误摘要和报告路径，并启用进程故障文件。 | 结构化日志由应用层批次服务写入。 |

独立日志系统位于顶层 `observability/`，由工厂创建有界会话及 JSONL、文本、错误和指标接收器。

## 功能分区审计

当前功能分区整体清晰，推荐评级为 **8.5 / 10**。

清晰的部分：

1. `audit_core/contracts` 只定义数据结构和协议，不读取文件、不装配服务；
2. `audit_core/extraction` 负责读取、目录、扫描段、OCR 和页面证据；
3. `audit_core/extractor` 负责表格、结构树、TableContext 和事实投影；
4. `audit_core/organizer` 只消费事实、规则和上下文，不读取 PDF；
5. `application/processing` 固定阶段顺序，不实现 OCR 或勾稽规则；
6. `presentation`、`web` 和 `observability` 与领域抽取层保持单向依赖；
7. 架构测试已经覆盖禁止依赖、公共 API、浏览器模块和规则单一入口。

仍需关注的边界问题：

| 优先级 | 问题 | 当前表现 | 建议 |
| --- | --- | --- | --- |
| 中 | R1 功能开关在多个层分别读取 | preparation、pipeline、notes、organizer 各自读取 extraction/context 配置 | 组合根一次性生成 `RuntimeFeaturePolicy` 快照并向下注入 |
| 中 | `ProcessingCoordinator` 依赖动态服务对象 | 构造参数为 `Any`，大量属性通过 `__getattr__` 转发 | 定义只读 `ProcessingComponents` 协议，缩小动态属性面 |
| 中低 | `ProcessingService` 职责偏宽 | 兼容门面、运行时诊断、文件诊断、元数据和投影函数同文件 | 拆出 runtime probe、file metadata、projection 三个模块 |
| 低 | `app.py` 使用模块级全局服务 | `WEB_SERVICES`、`TERMINOLOGY`、路径和锁在导入时装配 | 提供 `create_app_services(paths)`，HTTP 模块只持有实例 |

## 工厂化评估

当前工厂化程度为 **中高，推荐评级 7 / 10**。

已经具备：

1. `application/bootstrap.py` 是 Web、批次和共享任务处理的唯一组合根；
2. `assemble_web()`、`assemble_runtime()`、`assemble_task_processing()` 和
   `assemble_batch()` 明确区分不同运行形态；
3. `ProcessingService` 允许注入准备函数、通用抽取 pipeline、附注 producer 和
   organizer producer；
4. `ProviderRegistry` 和 `LoggingFactory` 已有独立构建入口；
5. `runtime_factory.build_runtime()` 保持批量兼容，不复制装配逻辑；
6. 规则执行和上下文规则分别有单一执行入口。

尚未达到完整工厂化的部分：

1. `ProcessingService` 构造函数仍默认直接实例化具体 pipeline、producer 和阶段对象；
2. `bootstrap.assemble_web()` 直接创建全部应用服务，没有按服务拆成小型 builder；
3. `app.py` 在模块导入时创建全局 `WEB_SERVICES`，多工作区和进程内测试依赖重新装配；
4. `DataOrganizer` 自行加载上下文与 R1 特征开关，没有接收组合根统一的配置快照；
5. 没有统一的服务生命周期对象，Web、批量和诊断路径通过不同对象形状复用服务。

推荐演进顺序：

```text
RuntimeFeaturePolicy 快照
  -> ProcessingComponents dataclass/factory
  -> ProcessingCoordinator 只依赖显式协议
  -> WebServices / AuditRuntime 复用同一组件工厂
  -> app.py 改为实例化应用上下文
```

不建议引入通用容器或自动依赖注入框架。当前规模下，显式 dataclass 工厂比隐式容器
更容易测试和审计。

## 功能有交叉的部分

以下是需要特别关注归属和调用边界的交叉点：

| 交叉组件 | 涉及文件 | 当前关系 |
|---|---|---|
| 稳定公共门面 | `application/audit_api.py`、`tools/batch_eval.py` | 批量工具只依赖五个稳定入口；内部服务不作为公共契约。 |
| 批次编排与生产链 | `application/batch_service.py`、`application/runtime_factory.py`、`application/processing_service.py` | `BatchService` 通过运行时工厂复用与 Web 相同的处理服务，不复制抽取逻辑。 |
| canonical 结果 | `application/processing_service.py`、`audit_core/organizer/producer.py`、`audit_core/contracts/results.py` | `ProcessingService` 只保存 `UnifiedResultEnvelope`；查询、复核、导出和验收都从 envelope 读取。 |
| 文档到事实 | `audit_core/extraction/document.py`、`audit_core/extraction/preparation.py`、`audit_core/extractor/pipeline.py` | 读取层生成页面和准备结果，通用抽取器生成表格、金额单元格和事实。 |
| OCR 规划与抽取 | `audit_core/extraction/coverage.py`、`ocr_tasks.py`、`ocr_executor.py`、`evidence.py`、`preparation.py` | 覆盖率判断目标需求，规划器限定区域并标记 P0/P1，执行器批量运行 Tesseract，融合器回填证据，组合计划分别统计尝试、执行、接受和失败。 |
| R1 目录到结构树 | `navigation.py`、`page_roles.py`、`ocr_probe_planner.py`、`scan_runs.py`、`structure_tree.py`、`table_context.py` | 页面角色先排除索引页和管理层标题，目录/页码/锚点恢复合法主表范围；稀疏探测与覆盖率识别扫描段，随后建立 provisional/final 结构树并绑定 TableContext。 |
| OCR 波次与开关 | `ocr_probe_planner.py`、`ocr_waves.py`、`ocr_tasks.py`、`ocr_executor.py`、`preparation.py` | 目录、bootstrap、扫描段补全和数字复核最多四个常规逻辑波次；同波先规划、去重和拆批，跨波复用缓存，不逐页即时启动。 |
| 事实到检查 | `audit_core/facts.py`、`audit_core/extractor/facts.py`、`audit_core/organizer/fact_book.py`、`organizer/relations.py`、`organizer/notes.py`、`organizer/rules/*` | 抽取器只产生带字段级证据的事实；组织器负责唯一选择、候选决策和检查结论；范表注册表与台账解释规则是否实现、适用、执行或缺证据。P2 的附注局部概念不绕过组织器证据门槛。 |
| 上下文事实门 | `table_context.py`、`facts.py`、`FactBook`、`context_rules.json` | 携带 R1 上下文的未知/不完整事实不得进入正式规则；没有 R1 字段的旧事实继续走兼容路径；门禁可在回滚时关闭。 |
| 附注链接 | `extractor/grid.py`、`extractor/headers.py`、`extractor/notes.py`、`organizer/note_links.py`、`organizer/notes.py` | 抽取阶段将叙述与表格行块分离，按同页/同注号/续表继承期间和表头；组织器生成可重放链接台账并区分 linked/conflict/data_missing。 |
| 复核独立性 | `application/review_service.py`、`audit_core/contracts/results.py` | 复核决定单独保存并同步到 envelope，不覆盖原始结论和证据。 |
| ViewModel 消费 | `application/query_service.py`、`presentation/view_models.py`、`web/renderers/*` | GUI 和导出只消费 ViewModel，不直接读取抽取中间对象。 |
| 展示边界 | `application/extraction_export_service.py`、`presentation/extraction_export.py` | application 准备视图和记录，presentation 只做 JSON/Excel 序列化。 |
| 日志与诊断 | `observability/`、`application/diagnostic_service.py` | Web 和批次共享事件契约；诊断优先读取日志索引及质量快照，结果详情仍来自 envelope。 |
| 应用组合根 | `application/bootstrap.py`、`application/runtime_factory.py`、`ProcessingService` | Web 与批次共享处理服务装配；处理组件可注入但仍有默认具体实现，详见“工厂化评估”。 |

## 未列出部分

以下代码属于纯数据转换、工具函数、静态资源或辅助入口，不单独展开类职责：

- `audit_core/extraction/amounts.py`：金额切分、金额解析、币种和单位识别。
- `audit_core/extraction/layout.py`：候选区域发现、区域命名和内容页判断。
- `audit_core/extraction/methods.py`：页面提取方法常量。
- `audit_core/extraction/models.py`：抽取过程中的证据、候选区域、单元格、列和表格数据结构。
- `audit_core/extraction/structure.py`：报表标题、期间、口径和章节识别工具。
- `audit_core/extractor/facts.py`：金额单元格到事实的自由函数实现。
- `audit_core/extractor/grid.py`、`headers.py`、`sections.py`、`reader.py`：表格恢复和页面适配的自由函数。
- `application/view_snapshot.py`：任务索引和视图快照字段白名单。
- `presentation/api_serializer.py`、`json_export.py`、`excel_export.py`：纯序列化和格式输出。
- `web/utils.js`：DOM 查询、HTML 转义和状态标签工具。

## 边界结论

当前代码已经形成以下稳定事实：

1. 抽取、事实、组织、复核、展示和导出在业务职责上分区清楚。
2. `application/audit_api.py` 已作为外部工具的冻结门面。
3. `UnifiedResultEnvelope` 是任务结果、查询、复核和导出的唯一 canonical 状态。
4. OCR 已从文档读取边缘逻辑发展为覆盖判断、目标规划、批次执行和证据融合的独立链路。
5. `ProcessingService.process()` 保留兼容委托，阶段逻辑位于 `application/processing/`。
6. `presentation/` 没有指向 application 的导入，架构门禁零例外。
7. `observability/` 为 Web 和批次提供独立会话、结构化事件和故障隔离。
8. R1 已拆分为目录/锚点、扫描段、probe、OCR 波次、结构树、TableContext 和
   注号链接模块，抽取层不依赖 organizer。
9. R1 主链具备功能开关、页面角色、合法范围降级、双跑比较、上下文事实门和回滚入口；
   太保 2025、人寿 2024、人保 2025 三份重点年报已完成闭环验证。
10. 功能分区评级 8.5/10，工厂化评级 7/10；主要剩余问题是配置快照和显式组件工厂。

## 演进边界

P1-P4 在单次运行内保持无环：P3/P4 只消费事实并生成检查、缺口、台账和验收结果。
跨运行演进由 `docs/通用提取与勾稽/I1-配置闭环迭代框架.md` 定义，配置候选必须经过
证据、负向用例、黄金集和全量回归门后才能进入下一轮生产配置。

每个生产修改和每轮净提升都必须追加到
`docs/通用提取与勾稽/I3-迭代修改日志.md`，机器产物保存在对应迭代目录。

I3 的整轮输出固定包含黄金集事实召回、绑定事实率、已实现/待实现规则数、正式检查数，
以及规则未实现、无可绑定事实、附注无关系、输入不足、角色不完整和事实映射不唯一六个
维度的前后差值。

总轮回只允许以 `COMPLETED_VERIFIED`、`COMPLETED_WITH_DOCUMENTED_GAPS`、
`STOPPED_STAGNANT`、`ROLLED_BACK`、`BLOCKED` 或 `BUDGET_EXHAUSTED` 结束；
只有 `COMPLETED_VERIFIED` 表示全部通过，其余状态必须保留残留缺口。

已接入的配置边界：

- `config/context_rules.json`：声明表题、父行、期间、局部角色和 FactBook 上下文门；
- `config/iteration_policy.json`：声明候选风险、自动提升和停止门；
- `config/iteration_backlog.json`：保存下一轮候选、状态和阻断原因；
- `config/extraction_policy.json`：声明 OCR、扫描探测、波次、批次、缓存和 R1 开关。

`audit_core/config.py` 通过 `config/config_manifest.json` 校验和加载；上下文由
`audit_core/extractor/context_rules.py` 唯一解释；规则由
`audit_core/organizer/rules/executor.py` 唯一执行；冻结事实迭代只通过
`application/iteration_api.py`。

R0 已于 2026-12-04 验收通过。完整规则角色和证据台账写入独立
`rule_ledger.json` artifact；envelope 只保留紧凑状态、引用和哈希。

R1.1-R1.6 代码已于 2026-12-04 完成。R1.4 把 OCR 收敛为最多四个常规逻辑波次：
目录恢复、锚点与稀疏探测、扫描段补全、数字定向复核；每波先规划、去重和拆批，再批量
启动 Tesseract，禁止逐页发现后立即启动 OCR。

新华 2024 真实烟测已恢复到 `located`、`final` 和附注续表，但 19 文件双跑、正式检查
数、高置信错误人工复核和客户机内存门尚未完成。因此当前状态是：

```text
R1 代码完成
I001 继续 blocked
下一数据门：R1.6-19file-regression
```
