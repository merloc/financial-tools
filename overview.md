# Overview

这是整个代码的功能分区。本文按 2026-12-07 工作区中的生产代码盘点文件名、
类和主要调用关系；`tests/`、构建产物、验收输出和运行日志不纳入功能类清单。

名词约定：

- “入口文件”表示主要包含自由函数、命令行解析或进程启动逻辑的文件，这类文件可以
  没有业务类。
- “契约”表示跨模块传递的数据结构、协议或冻结接口；“实现”表示当前实际运行的
  派生类或具体服务。
- 纯数据结构、枚举、协议和函数式编解码器不逐项展开，只在其所属文件中说明用途。
- 一个类只在本节出现一次；跨层依赖统一列在“功能有交叉的部分”。
- 本文描述当前代码事实；`observability/` 已是运行日志子系统。

当前至少有两条生产调用链：Web 工作台链路和批量验收链路。它们共享同一套抽取、
组织和 canonical 结果契约。

```text
Web 工作台
  app.py 加载 -> application/bootstrap.assemble_web() -> WebServices
  launcher.py / desktop.py -> LocalHTTPServer(app.Handler)
    -> TaskService / QueryService / ReviewService / ExtractionService / ExportService
    -> 后台 _run_processing() -> application/task_runner.run_task()
         -> ProcessingService.process() -> ProcessingCoordinator
              -> extract_document()
              -> GenericExtractionPipeline
                   -> build_document_structure()
                   -> build_table_grids(structure)
                   -> extract_table_facts()
                   -> build_table_catalog()
                   -> build_sections()
              -> resolve_note_pages()
              -> refine_note_ocr_pages()
              -> extract_note_facts()
              -> DataOrganizerProducer
                   -> DataOrganizer
                        -> FactBook
                        -> relations / notes / movement / table_relations
                        -> coverage / catalog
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
| `application/bootstrap.py` | `AuditRuntime`、`WebServices` | 保存批次和 Web 服务装配结果；`assemble_task_processing()` 为两条链共用的任务与处理服务装配入口。 |
| `application/runtime_factory.py` | 无类兼容入口 | `build_runtime()` 委托 `bootstrap.assemble_runtime()`，保持既有批次调用。 |
| `application/batch_service.py` | `InventoryFile` | 保存单个输入文件的哈希、相对路径、扩展名、支持状态和重复路径，供批次清单和结果构建使用。 |
| `application/batch_service.py` | `BatchService` | 扫描或接收输入、复用完成产物、逐文件调用生产处理链、隔离失败、计算指标、执行验收并写出批次运行产物。 |
| `application/task_service.py` | `TaskService` | 管理任务 ID、工作文件、任务 JSON、索引和视图侧缓存，以及关闭、重跑、清理和子任务创建。 |
| `application/processing_service.py` | `ProcessingService` | 保留兼容入口并注入依赖；`process()` 委托 `application/processing/` 下的协调器及抽取、事实、分析、持久化和进度组件。 |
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
| `audit_core/contracts/document.py` | `DocumentPage`、`GridLine`、`TableGridCell`、`TableGridRow`、`TableGridColumn`、`TableRegion`、`TableGrid` | 定义页面、视觉网格和表格区域，是读取层向抽取层传递的正式文档契约。 |
| `audit_core/contracts/document.py` | `StatementSection`、`AmountCell`、`PendingAmount`、`GenericExtractionResult` | 定义报表章节、金额单元格、未解决金额和通用提取结果。 |
| `audit_core/contracts/structure.py` | `DocumentStructure`、`StructureNode` | 定义文档、报表章节、主表、附注标题、附注续表和表格节点，以及父子和 `context_path` 契约。 |
| `audit_core/contracts/table_relations.py` | `TableFamily`、`TableRelationReport` | 定义 R2 表格族、主表清单、主表—附表使用、表内/附注内加总和逐表验证报告。 |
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
       -> OCR graph / geometry / quality report
  -> GenericExtractionPipeline
       -> build_document_structure()
       -> build_table_grids(structure)
       -> build_table_catalog()
       -> extract_table_facts()
       -> build_sections()
  -> tables / amount cells / facts / pending
```

### 文档读取、准备与 OCR

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extraction/document.py` | 无类读取实现 | 解析 PDF、DOCX 和 DOC，提取文本、词坐标、图片区域、视觉表格线索和页面方法，并处理基础 OCR 调用；由 `extract_document()` 和运行时准备调用。 |
| `audit_core/extraction/preparation.py` | `PreparedDocument` | 保存页面、导航、候选区域、覆盖率、OCR 计划、页面几何、质量报告和准备阶段耗时；由 `prepare_document()` 返回给 `GenericExtractionPipeline`。 |
| `audit_core/extractor/context_rules.py` | `ContextRuleEngine` | 从 `context_rules.json` 解释报表推断、局部角色和非概念标签；抽取代码不再维护标签专用上下文分支。 |
| `audit_core/config.py` | 无类配置网关 | 通过 `config_manifest.json` 校验配置路径、schema 和 digest；生产 loader 拒绝未登记或 candidate 配置。 |
| `audit_core/extraction/coverage.py` | `PageCoverage` | 保存页面字符、金额、数字行、表格区域、图片占比、状态和证据，用于判断是否需要 OCR。 |
| `audit_core/extraction/navigation.py` | `NavigationPolicy` | 定义目录页识别和 OCR 导航策略。 |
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
| `audit_core/extraction/note_refinement.py` | 无类实现 | `refine_note_ocr_pages()` 在主表事实和附注页解析后执行受上限控制的二轮 OCR，只处理尚未尝试且仍缺证据的附注候选页。 |
| `audit_core/extraction/ocr_planner.py` | `OcrRequest` | 保留旧 OCR 请求契约，作为统一任务图的兼容入口。 |
| `audit_core/extraction/ocr_executor.py` | 无类执行器 | 把多个 OCR 目标渲染成 TIFF 批次，调用 Tesseract TSV，解析结果并隔离批次失败。 |

### 通用表格与事实抽取

| 文件 | 类 | 功能与调用关系 |
|---|---|---|
| `audit_core/extractor/pipeline.py` | `GenericExtractionPipeline` | 串联表格网格、金额事实和报表章节，输出 `GenericExtractionResult` 和诊断；不生成勾稽结论。 |
| `audit_core/extractor/structure_tree.py` | `build_document_structure` | 从页面、导航和附注标题建立文档树；排除目录页、运行页眉和句子式主表误命中，输出主表/附注/父子注/续表节点。 |
| `audit_core/extractor/table_context.py` | `bind_table_context` | 在事实生成前把表格绑定到主表或附注节点，继承注号、标题、scope、币种、单位、`context_path` 和父表。 |
| `audit_core/extractor/grid.py` | `GridBuildDiagnostics` | 保存网格构建的诊断信息，由表格恢复过程和提取诊断使用。 |
| `audit_core/extractor/note_locator.py` | `NotePageDiscovery`、`resolve_note_pages` | 合并可信目录、显式附注章节、主表注号和附注标题，输出连续附注范围、候选页、标题页和缺号。 |
| `audit_core/extractor/table_catalog.py` | `build_table_catalog` | 从所有已恢复表格生成与事实无关的表格目录，保留无绑定事实的主表、行数、期间和注号行。 |
| `audit_core/extractor/notes.py` | `NoteHead` | 保存附注标题、编号、范围、页和候选表格信息，由附注事实生产调用。 |
| `audit_core/extractor/grammar.py` | `GrammarError` | 表示通用表头语法无效；由 `load_grammar()`、表头识别和测试使用。 |
| `audit_core/extractor/facts.py` | 无类实现 | 从表格金额单元格生成绑定事实和 pending 项；按标签、金额、概念、期间、口径、币种和单位分别记录绑定状态，并携带 `row_role`、行层级、父行、注号和列角色；上下文缺失时只从重复精确行推断报表类型，附注行使用稳定的文档内局部概念和显式原始标签回退。 |
| `audit_core/extractor/headers.py` | 无类实现 | 识别表题、报表类型、期间、口径、币种和单位，并绑定到列。 |
| `audit_core/extractor/sections.py` | 无类实现 | 根据表头、期间和页面延续关系构建报表章节。 |
| `audit_core/extractor/reader.py` | 无类实现 | 把原始页面、准备结果或文档输入统一转换为页面对象。 |
| `audit_core/extractor/notes.py` | 无类实现 | 发现附注标题、附注表格和附注事实，输出未解决证据和链接诊断。 |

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
  -> evaluate_table_relations()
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
| `audit_core/organizer/fact_book.py` | `FactBook` | 建立事实索引、唯一事实选择、冲突和候选决策，供规则执行。 |
| `audit_core/organizer/pipeline.py` | `DataOrganizer` | 固定编排目录、关系、附注、内部加总、同比、范表规则台账、覆盖和 envelope 构建；为 legacy 规则注入范表编号。 |
| `audit_core/organizer/producer.py` | `DataOrganizerProducer` | 实现 `ResultProducer`，把事实集合交给 `DataOrganizer` 并返回 canonical envelope。 |
| `audit_core/organizer/relations.py` | 无类规则执行器 | 加载通用关系规则，解析操作数、计算差异、生成证据和候选决策。 |
| `audit_core/organizer/notes.py` | 无类规则执行器 | 核对主表与附注金额以及附注内部小计关系。 |
| `audit_core/organizer/movement.py` | 无类规则执行器 | 基于同口径相邻年度事实生成同比合理性检查。 |
| `audit_core/organizer/table_relations.py` | 无类汇总器 | 从完整表格目录和冻结事实建立表格族、主表清单、主表注号使用台账、注册公式合计、附注内部加总和逐表验证汇总。 |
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
| `config/context_rules.json` | 报表推断、非概念过滤和附注局部角色声明。 |
| `config/generic_relation_rules.json` | 主表和附注通用关系规则。 |
| `config/reconciliation_items.json` | 161 项机器可读范表参考目录；不含样本金额、固定页码和发行人分支。 |
| `config/iteration_policy.json` | 迭代预算、停滞阈值、风险等级和必需指标。 |
| `config/iteration_backlog.json` | 下一轮候选队列和阻塞状态。 |
| `config/note_aliases.json` | 附注标签等价和行映射。 |
| `config/presentation_rules.json` | 展示方向、单位和舍入规则。 |
| `config/terminology.default.json` | 只读默认术语知识库。 |
| `config/terminology.overrides.example.json` | 用户术语覆盖层示例。 |
| `config/report_profiles.json` | 发行人别名、币种和金额单位默认值。 |
| `config/extraction_policy.json` | OCR、候选分类、区域、二轮附注 OCR 上限和预算策略。 |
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
| `artifacts/<sha>/main_statement_tables.csv` | R2 主表清单和身份状态。 | 与逐表验证汇总配套。 |
| `artifacts/<sha>/main_note_usage_ledger.csv` | R2 主表行—注号—附注表使用关系。 | 关系未解析时仍保留。 |
| `artifacts/<sha>/table_total_checks.csv` | 主表合计的注册公式验证。 | 没有公式或明确小项时标为不可验证。 |
| `artifacts/<sha>/note_internal_sum_checks.csv` | 附注小计/合计与明确分项的关系。 | 与正式 checks 分开展示。 |
| `artifacts/<sha>/r2_summary.json` | R2 文件级统计。 | 作为批次 R2 指标来源。 |
| `logs/events.jsonl` 的 `analysis.summary` | 记录主表、已知主表、附表和已关联附表的数量与位置列表。 | 列表上限 100 项，不记录正文。 |
| `app.py` | 后台任务拥有独立日志会话；异常堆栈写入 `errors.jsonl`。 | 任务删除时删除对应日志目录。 |
| `tools/batch_eval.py` | 命令行输出进度、错误摘要和报告路径，并启用进程故障文件。 | 结构化日志由应用层批次服务写入。 |

独立日志系统位于顶层 `observability/`，由工厂创建有界会话及 JSONL、文本、错误和指标接收器。

## 功能有交叉的部分

以下是需要特别关注归属和调用边界的交叉点：

| 交叉组件 | 涉及文件 | 当前关系 |
|---|---|---|
| 稳定公共门面 | `application/audit_api.py`、`tools/batch_eval.py` | 批量工具只依赖五个稳定入口；内部服务不作为公共契约。 |
| 批次编排与生产链 | `application/batch_service.py`、`application/runtime_factory.py`、`application/processing_service.py` | `BatchService` 通过运行时工厂复用与 Web 相同的处理服务，不复制抽取逻辑。 |
| canonical 结果 | `application/processing_service.py`、`audit_core/organizer/producer.py`、`audit_core/contracts/results.py` | `ProcessingService` 只保存 `UnifiedResultEnvelope`；查询、复核、导出和验收都从 envelope 读取。 |
| 文档到事实 | `audit_core/extraction/document.py`、`audit_core/extraction/preparation.py`、`audit_core/extractor/structure_tree.py`、`table_context.py`、`pipeline.py` | 读取层生成页面和准备结果；结构层先建立章节/附注/表格父子关系，再由通用抽取器生成带 `context_path` 的金额单元格和事实。 |
| OCR 规划与抽取 | `audit_core/extraction/coverage.py`、`ocr_tasks.py`、`ocr_executor.py`、`evidence.py`、`preparation.py` | 覆盖率判断目标需求，规划器限定区域并标记 P0/P1，执行器批量运行 Tesseract，融合器回填证据，组合计划分别统计尝试、执行、接受和失败。 |
| 事实到检查 | `audit_core/facts.py`、`audit_core/extractor/facts.py`、`audit_core/organizer/fact_book.py`、`organizer/relations.py`、`organizer/notes.py`、`organizer/rules/*` | 抽取器只产生带字段级证据的事实；组织器负责唯一选择、候选决策和检查结论；范表注册表与台账解释规则是否实现、适用、执行或缺证据。P2 的附注局部概念不绕过组织器证据门槛。 |
| 主表—附表闭环 | `note_locator.py`、`note_refinement.py`、`table_catalog.py`、`organizer/table_relations.py` | 主表事实先形成注号需求，再选择附注标题/连续页并受限补 OCR；组织器输出主表、附表使用、累计验证和不可验证原因。 |
| 复核独立性 | `application/review_service.py`、`audit_core/contracts/results.py` | 复核决定单独保存并同步到 envelope，不覆盖原始结论和证据。 |
| ViewModel 消费 | `application/query_service.py`、`presentation/view_models.py`、`web/renderers/*` | GUI 和导出只消费 ViewModel，不直接读取抽取中间对象。 |
| 展示边界 | `application/extraction_export_service.py`、`presentation/extraction_export.py` | application 准备视图和记录，presentation 只做 JSON/Excel 序列化。 |
| 日志与诊断 | `observability/`、`application/diagnostic_service.py` | Web 和批次共享事件契约；诊断优先读取日志索引及质量快照，结果详情仍来自 envelope。 |
| 应用组合根 | `application/bootstrap.py`、`application/runtime_factory.py` | Web 与批次共享处理服务装配；批次兼容入口委托 bootstrap。 |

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

后续建议新增的配置边界是：

- `config/context_rules.json`：声明表题、父行、期间和局部角色上下文；
- `config/iteration_policy.json`：声明候选风险、自动提升和停止门；
- `config/iteration_backlog.json`：保存下一轮候选、状态和阻断原因。

这些配置已接入 R0。`audit_core/config.py` 通过 `config/config_manifest.json` 校验和
加载；上下文由 `audit_core/extractor/context_rules.py` 唯一解释；规则由
`audit_core/organizer/rules/executor.py` 唯一执行；冻结事实迭代只通过
`application/iteration_api.py`。

正式配置迭代前还必须完成 `R0-迭代前架构加固方案.md`：建立配置总网关、上下文规则
解释器、统一规则执行器和 application 迭代门面，隔离 canonical/contextual 指标，
并把完整 ledger 从 envelope 摘要中分层。R0 验收前不得启动 I001。

R0 已于 2026-12-04 验收通过。完整规则角色和证据台账写入独立
`rule_ledger.json` artifact；envelope 只保留紧凑状态、引用和哈希。I001 已解除阻塞。

R1 已于 2026-12-04 完成。事实前文档结构层已经接入：主表、附注标题、子注、附注续表和
表格通过 `DocumentStructure` 建树，表格与事实携带 `context_kind`、`note_reference`、
`note_title` 和 `context_path`。新华 2024 第 252 页正确归为 `53 分部信息` 续表；
19 文件检查由 1,450 增至 1,580，无逐文件检查丢失。I001 状态恢复为 `ready`，下一轮
重新验收安全别名和噪声过滤。

R2 已于 2026-12-07 完成代码接入。主表事实会驱动附注候选页和附注族解析；组织器输出
`main_statement_tables`、`main_note_usage_ledger`、`table_total_checks`、
`main_note_checks`、`note_internal_sum_checks` 和逐表汇总。没有注册公式、唯一小项或
标题一致证据时，状态保持 `candidate`/`not_verifiable`，不按金额接近度选候选。

19 份真实年报已于 2026-12-07 按 8 + 8 + 3 三批次完成全量重跑：

- 19/19 done，0 failed；
- 正式检查 1,536，对比 R1 的 1,580 减少 44；
- 总事实 19,531，对比 R1 的 22,915 减少 3,384；
- 注号链接缺口 787，对比 R1 的 789 减少 2；
- 日志显式记录 150 张主表、90 张已知信息主表、919 张附表和 144 张按注号找到的附表；
- 360 个唯一主表注号需求中，155 个找到、101 个未唯一确定、104 个缺失；金额对应状态
  与“找到附表”分开记录；
- 新华 2024 检查 16 -> 37、新华 2025 检查 28 -> 52；
- 建信人寿检查 343 -> 245、太保检查 58 -> 52，构成主要回退；
- 完整逐文件位置、事务指标和 R1 对比见
  `docs/通用提取与勾稽/R2-19份年报全量分析报告.md`。

R2 已把主表、附表及其关系从“只存在于中间对象”提升为日志、指标和 artifact 三类稳定
可观测结果。“已关联附表”按注号找到对应附注族统计，不代表金额一定对应；19 文件净检查
和净事实仍低于 R1，不能标记为全面质量通过。

父子注号已按文档层级合并：主表表头“附注十”与行内 `1` 生成 `10(1)`；附注章节
“十、合并财务报表项目附注”下的“1.货币资金”生成父注号 `10`、子注号 `1`。人寿 2025
第 89 页货币资金已通过该键关联到 PDF 第 166 页附注十(1)。

R3 已于 2026-12-07 完成并完成 19 份真实年报闭环验证。组织器按规范化
`(parent, child)` 选择附注事实，附注总额概念按完整父子引用回填；只有主表无子号且父号
概念唯一时才允许父级回退。最终运行 19/19 done，1,529 checks，19,531 facts；相对 R2
事实不变，checks 净减少 7，原因是移除 9 条承诺事项/公允价值层级/未确认可抵扣亏损等
错误父子配对并新增 2 条正确债权投资核对。

唯一主表注号需求 379 个，其中找到 306 个、未唯一确定 43 个、缺失 30 个；已关联附表
191 张，主表附注金额核对 101 条（95 一致、6 不一致）。`note_link_gap_count` 当前为
1,254，仍按主表事实键累计，不能等同于唯一注号缺失；下一轮拆分唯一需求缺口和事实键
链接缺口。建信、中国太保等相对 R1 的历史附注覆盖回退和已 resolved 注号的金额核对覆盖
仍是后续重点。验收状态为 `COMPLETED_WITH_DOCUMENTED_GAPS`，完整报告见
`docs/通用提取与勾稽/R3-19份年报闭环验证报告.md`。
