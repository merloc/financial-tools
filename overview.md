# 代码功能分区与主要调用关系总览

- 梳理日期：2026-11-28
- 当前版本：1.0.18（阶段 2A 已完成）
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

## 0.1 阶段 1 实施中（2026-11-28）

本阶段把生产数值入口收敛到 `AmountFact`，目标调用链为：

```text
GenericExtractionPipeline
  -> FactCollection / AmountFact
  -> DataOrganizer
  -> UnifiedResultEnvelope
  -> ViewModel
```

目标文件与职责：

- `audit_core/facts.py`：`AmountFact` 证据元数据、`FactCollection` 和兼容投影；
- `audit_core/organizer/`：`FactBook`、报表目录、规则关系、同比变动、附注事实匹配、覆盖状态、`DataOrganizer` 与 `DataOrganizerProducer`；
- `config/generic_relation_rules.json`：不含公司名的通用关系规则；
- `migration/legacy_source_projection.py`：只把统一 envelope 投影为旧任务字段，不参与事实选择或业务计算；
- `app.py`：生产链切换到通用提取器和 DataOrganizer，旧提取流水线、发行人适配器、旧数字核对和旧附注核对退出生产调用链。

实施中的兼容边界：

- 旧 `catalog`、`results`、`reconciliation_result` 仍可由兼容投影生成，供阶段 2B 前的旧接口读取；
- 旧发行人分析器和旧提取流水线只保留为基线/回归代码，生产任务失败时不得回退调用；
- 阶段 1 不承诺完整工作簿语义与旧分析器一致，该最终验收仍属于阶段 3。

## 1. 总体结论

当前工具在阶段 2A 后按稳定层次组织：

1. 文档层与提取层：读取文件、恢复表格、生成 `AmountFact`；
2. 组织与核对层：主表规则、附注匹配、数字核对和合理性分析；
3. 复核层：独立 `ReviewDecision`；
4. 展示与导出层：`UnifiedResultEnvelope -> ViewModel -> GUI/API/Excel`；
5. 启动与传输层：任务、HTTP、端口、静态文件和桌面入口。

旧发行人分析器仍是当前生产 producer，但只能通过迁移适配器输出统一 envelope；它们不再各自定义最终展示和导出形状。

按目标职责，仍应稳定为四个业务分区：

| 分区 | 核心职责 | 允许输出 | 禁止输出 |
| --- | --- | --- | --- |
| 1. 提取器 | 读取文档，定位主表，恢复表格与金额，记录证据 | 页面、章节、表格、金额、`AmountFact`、数据质量 | 一致、不一致、已解释等审核结论 |
| 2. 数据组织器 | 从主表读取引用，深度搜索附注，建立附注树和表格路径 | 引用目标、附注节点、结构化表格、来源路径 | 使用主表金额挑选附注候选 |
| 3. 数字核对器 | 主表内部、跨表、主表与附注、附注内部的数值关系判断 | 规则执行结果、差异、证据、审核状态、`ReconciliationResult` | 重新解析 PDF、重新 OCR |
| 4. 合理性分析器 | 同比、波动、占比、趋势和其他合理性筛查 | 变动率、异常提示、复核建议 | 修改原始事实或替代数字核对结论 |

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

阶段 2A 已解除的主要职责重合：

- GUI/API/Excel 不再直接读取旧 `results` 作为业务输入；
- 复核不再直接改写原始结论，改为独立 `ReviewDecision`；
- `app.export()` 不再自行遍历旧结果字典，而是委托 ViewModel 和 `presentation/excel_export.py`；
- 旧结果只保留为由 envelope 生成的兼容投影。

仍需在后续阶段处理：

- `ExtractionPipeline.run()` 在提取末尾仍调用 `evaluate_relations()`；
- `analysis_engine.py` 和 `report_adapters.py` 仍同时完成页面发现、行读取和勾稽计算；
- `note_reconciliation.py` 仍同时完成附注定位、表格恢复、候选判断和金额比较；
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
                      -> 数据获取任务：ExtractionPipeline.run()
                           -> amount facts / navigation / candidates / relations
                           -> attach_reconciliation_result(acquisition=True)
                      -> 审核任务：
                           -> engine_for_company()
                                -> analysis_engine.analyze() 或
                                   report_adapters.analyze() 或
                                   ExtractionPipeline.run()
                           -> note_reconciliation.analyze()
                                -> note_regions / NoteNode / Table
                                -> candidate decisions / note comparisons
                           -> LegacyResultAdapter -> UnifiedResultEnvelope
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
- `review_decisions`：独立复核决定；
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

## 3. 四分区功能图

~~~text
原文件
  │
  ▼
[1] 提取器
  ├─ PDF/DOCX/DOC 读取
  ├─ 目录与页差定位
  ├─ 主表边界识别
  ├─ 表格/行/列/金额记录
  ├─ OCR 与图像表格区域识别
  └─ AmountFact 与页面证据
  │
  ▼
[2] 数据组织器
  ├─ 主表科目及附注引用
  ├─ 附注区域搜索
  ├─ NoteNode 附注树
  ├─ Table/TableColumn/TableCell
  ├─ 附注引用与合并/公司口径绑定
  └─ 主表引用到附注路径
  │
  ├────────────────┬────────────────┐
  ▼                ▼                ▼
[3] 数字核对器     [4] 合理性分析器   复核与展示
  ├─ 表内等式      ├─ 同比变动        ├─ 人工复核
  ├─ 跨表对应      ├─ 异常波动        ├─ Excel/JSON
  ├─ 主表↔附注     └─ 合理性提示      ├─ 附注结构
  ├─ 附注内部加总                     ├─ 新旧任务对照
  └─ 统一审核结果                     └─ 原文定位
~~~

## 4. 显式领域契约

### 4.1 核心类

| 文件 | 类 | 关键字段/方法 | 所属分区 | 作用 |
| --- | --- | --- | --- | --- |
| audit_core/facts.py | Period | kind, as_of, start_date, end_date, restatement, compatible | 数字核对 | 期间及重述口径兼容判断 |
| audit_core/facts.py | ReferenceTarget | document_sha256, entity, scope, statement, concept_id, period, reference_path, measure_role, currency, unit | 数据组织/数字核对 | 明确的附注审核目标 |
| audit_core/facts.py | AmountFact | id, raw_amount, value, page, location, period, source_type, source_path, evidence, to_dict, from_dict | 提取/数字核对 | 冻结金额事实及来源 |
| audit_core/facts.py | CandidateDecision | fact_id, constraints, reasons, selected, to_dict, from_dict | 数字核对 | 候选金额的结构化筛选决策 |
| audit_core/extraction/note_tree.py | NoteNode | path, parent_path, parent_id, scope, title, page, line range, scope_basis, to_dict, from_dict | 数据组织 | 附注层级节点 |
| audit_core/extraction/models.py | TableCell | row, column, raw_text, label, value, page, bbox, method, confidence | 数据组织 | 结构化附注单元格 |
| audit_core/extraction/models.py | TableColumn | index, headers, period, scope, role, currency, unit, header_page, evidence | 数据组织 | 结构化附注列语义 |
| audit_core/extraction/models.py | Table | id, note_path, page, title, columns, cells, quality | 数据组织 | 结构化附注表格 |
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
| audit_core/extraction/pipeline.py | ExtractionPipeline | __init__, run | 提取器，仍混入通用关系 | 协调整个结构化提取流程 |
| audit_core/semantics/terminology.py | TerminologyStore | load, validate, aliases_for, match | 共享语义 | 术语加载、校验和科目匹配 |
| report_profiles.py | ReportProfile | 无 | 共享配置 | 发行人别名、适配器、附注配置、币种和单位 |
| audit_core/presentation_rules.py | PresentationRule | applicable | 数字核对 | 列示方向和角色转换规则 |
| audit_core/contracts/results.py | ReviewDecision | result_key, decision, reason, reviewer, time, candidate_id, before, after, stale | 复核层 | 不覆盖原始结论的独立复核决定 |
| audit_core/contracts/results.py | CheckResult | key, kind, source, category, scope, formula, calculated, disclosed, difference, conclusion, evidence, coverage, review | 组织/核对层 | 数字核对、合理性、附注核对和覆盖状态的统一检查项 |
| audit_core/contracts/results.py | UnifiedResultEnvelope | schema_version, source, catalog, facts, checks, coverage, diagnostics, reviews, metadata | 生产接口 | 生产者唯一公共输出 |
| audit_core/contracts/results.py | ResultProducer / ProcessingContext | produce(context) | 生产接口 | 旧 producer 与未来 DataOrganizer 的同一入口 |
| audit_core/contracts/results.py | RESULT_SCHEMA_VERSION | 版本号 | 生产接口 | envelope schema 冻结 |
| migration/legacy_result_adapter.py | LegacyResultAdapter / LegacyIssuerResultProducer | adapt, produce | 迁移层 | 旧 catalog/results/reconciliation_result 转为 envelope |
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
| audit_core/extraction/document.py | recover_regions | 对候选区域做有限预算 OCR | ExtractionPipeline.run |
| audit_core/extraction/navigation.py | navigate | 目录定位、页差推导、目标页范围和目标 OCR | ExtractionPipeline.run |
| audit_core/extraction/navigation.py | parse_toc_page | 文字层标题与 OCR 页码按视觉行配对 | navigate 内部 |
| audit_core/extraction/layout.py | discover_candidates | 发现页内表格候选区域 | ExtractionPipeline.run |
| audit_core/extraction/layout.py | region_name | 为候选区域生成局部表名或小节说明 | pipeline, export |
| audit_core/extraction/quality.py | assess_candidate | 检查缺数、OCR 可疑、视觉表格无文字等 | ExtractionPipeline.run |
| audit_core/extraction/tables.py | reconstruct_rows | 从页面文本恢复行和单元格 | ExtractionPipeline.run |
| audit_core/extraction/tables.py | table_from_rows | 把附注行转换为 Table/TableColumn/TableCell | note_reconciliation |
| audit_core/extraction/structure.py | detect_sections | 识别报表标题、期间、口径和续表 | extract_records |
| audit_core/extraction/structure.py | row_candidates | 用术语库匹配科目行 | extract_records |
| audit_core/extraction/pipeline.py | extract_records | 按章节读取科目与金额，生成 ExtractionRecord | ExtractionPipeline.run |
| audit_core/extraction/pipeline.py | ExtractionPipeline.run | 编排导航、候选区域、OCR、表格恢复、记录、关系和事实 | app.process, generic 审核路径 |
| audit_core/facts.py | facts_from_records | 从结构化提取记录生成 AmountFact | extraction pipeline |
| audit_core/facts.py | facts_from_table | 从附注 Table 单元格投影 AmountFact | note_reconciliation |

### 5.3 主调用关系

~~~text
ExtractionPipeline.run(path, source, meta, pages)
  -> extract_document()（未传入 pages 时）
  -> navigate()
  -> discover_candidates()
  -> assess_candidate()
  -> recover_regions()
  -> reconstruct_rows()
  -> extract_records()
  -> evaluate_relations()  // 当前仍在此调用
  -> facts_from_records()
  -> 返回 pages/catalog/candidate_regions/quality_report/extractions/
      pending_items/relations/navigation/facts/stats
~~~

### 5.4 当前边界

- `run()` 返回的 `facts` 已是显式 `AmountFact` 对象；`app.process()` 落盘前转换为字典。
- `ExtractionPipeline.run()` 仍调用 `evaluate_relations()`，因此提取模式虽然不输出审核结论，但通用关系计算仍在提取管道内执行。
- `analysis_engine.py` 和 `report_adapters.py` 仍内含页面发现和旧主表行读取逻辑，尚未全部改造成只消费 `AmountFact`。

### 5.5 通用表格提取隔离层

2026-11-28 已新增一套与旧兼容链并行的通用提取器：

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
- `app.process()` 将结果增量写入 `generic_tables`、`generic_statement_sections`、`generic_amount_facts`、`generic_pending_items`，旧 `results` 和审核链保持不变。

## 6. 数据组织器

### 6.1 目标职责

数据组织器负责：

- 识别附注区域和附注标题；
- 建立 `NoteNode` 树；
- 将附注表格转换为 `Table`、`TableColumn`、`TableCell`；
- 将主表引用绑定到合并或公司口径；
- 为数字核对器提供候选金额及其来源路径。

它不应使用主表金额来反推或挑选附注候选。

### 6.2 当前实现

| 文件 | 类/函数 | 作用 |
| --- | --- | --- |
| audit_core/extraction/regions.py | select_note_pages | 从显式附注标题或报表后区域选择附注页并记录依据 |
| audit_core/extraction/note_tree.py | build_note_tree | 根据附注标题生成 NoteNode 和父路径 |
| audit_core/extraction/tables.py | table_from_rows | 生成结构化附注表格 |
| audit_core/reference_binding.py | bind_references | 使用附注标题证据绑定主表引用口径 |
| audit_core/candidate_search.py | candidate_decisions | 基于口径、期间、币种、单位、概念和来源筛选候选，不使用目标金额 |
| note_reconciliation.py | _note_heads | 识别附注标题、层级、范围和续页 |
| note_reconciliation.py | _note_tables | 恢复附注行和表头 |
| note_reconciliation.py | _main_note_rows | 恢复主表引用行和金额列 |
| note_reconciliation.py | analyze | 组织附注并写出 note_regions/note_tree/note_tables/amount_facts |

### 6.3 主调用关系

~~~text
note_reconciliation.analyze(pages, source, meta, terminology, rule_snapshot, presentation_snapshot)
  -> analysis_engine.discover(pages) 或 report_adapters.discover(pages, profile)
  -> select_note_pages(pages, sections)
  -> _note_heads(note_pages)
  -> build_note_tree(heads)
  -> _note_tables(head, previous_header)
  -> table_from_rows(head, rows)
  -> _main_note_rows(section, columns)
  -> bind_references(references, columns, indexed)
  -> candidate_decisions(...)
  -> facts_from_table(...)
~~~

写入 source 的结构化字段：

- `note_regions`：附注区域及选择依据；
- `note_tree`：`NoteNode.to_dict()` 列表；
- `note_tables`：`Table.to_dict()` 列表；
- `amount_facts`：附注明细投影得到的金额事实；
- `candidate_decisions`：所有结果中的候选筛选决策摘要。

### 6.4 当前边界

“勾稽关系2”的组织能力已合入当前版本，但仍由 `note_reconciliation.analyze()` 一次性串联附注组织和附注比较。后续可继续拆成独立的 note organizer 与 note checker，但当前领域对象和序列化契约已稳定。

## 7. 数字核对器

### 7.1 职责

数字核对器负责回答：

- 表内合计是否等于组成项之和；
- 表内总额是否等于另一列总额；
- 跨表同一金额是否一致；
- 主表金额是否与引用附注一致；
- 附注内部小计是否加总正确；
- 差异是否在容差内；
- 证据是否足以自动结论；
- 是否需要人工复核。

### 7.2 当前主要实现

| 文件 | 类/函数 | 核对类型 | 当前调用关系 |
| --- | --- | --- | --- |
| audit_core/extraction/relations.py | evaluate_relations | 通用资产负债表、利润表、现金流量表关系 | ExtractionPipeline.run |
| analysis_engine.py | analyze | 新华主表规则和附注入口 | app.engine_for_company |
| report_adapters.py | analyze | 按 `config/report_adapter_rules.json` 执行已知发行人主表规则 | app.engine_for_company |
| note_reconciliation.py | analyze | 主表与附注、附注内部加总 | app.process |
| audit_core/note_resolution.py | load_rules | 加载并校验附注别名和行映射 | note_reconciliation |
| audit_core/note_resolution.py | compare_amounts | 金额、单位、容差、符号和列示规则比较 | note_reconciliation |
| audit_core/note_resolution.py | resolve_period | 期间、报表类型、币种和单位选择 | note_reconciliation |
| audit_core/note_resolution.py | candidate_record | 生成附注候选记录 | note_reconciliation |
| audit_core/presentation_rules.py | load_presentation_rules | 加载列示方向规则快照 | app.process, note_reconciliation |
| audit_core/presentation_rules.py | select_presentation_rule | 按报表、主表标签和附注标题选规则 | note_reconciliation |
| audit_core/presentation_rules.py | compare_facts | 比较两个 AmountFact 的期间、单位、方向和容差 | 测试及显式事实路径 |
| audit_core/facts.py | assess_candidate / resolve_target | 事实级候选检查和目标选择 | 显式事实路径 |
| audit_core/semantics/relations.py | derive_amount | 带完整性证据和防循环的派生金额 | 显式事实路径 |
| audit_core/reconciliation/engine.py | build_reconciliation_result | 构造来源级统一审核结果 | app.process |
| app.py | generic_relation_result | 把通用关系结果转换为工作台结果 | Generic 审核分支 |

### 7.3 主调用关系

~~~text
app.process(task_id)
  -> source status processing
  -> app.extract(path)
  -> file_diagnostics / metadata
  -> engine_for_company(company)
       -> analysis_engine.analyze() 或 report_adapters.analyze()
  -> note_reconciliation.analyze(..., note_rules, presentation_rules)
  -> merge catalog and results
  -> preserve previous reviews
  -> attach_reconciliation_result(source, results)
  -> save_task()
~~~

通用公司路径：

~~~text
ExtractionPipeline.run(...)
  -> evaluate_relations(records, pending, catalog)
  -> facts_from_records(...)
  -> generic_relation_result(...)
  -> note_reconciliation.analyze(...)
  -> attach_reconciliation_result(source, results)
~~~

### 7.4 规则分层现状

当前仍并存多套规则表达：

1. `audit_core/extraction/relations.py`：少量通用关系；
2. `config/report_adapter_rules.json`：新华保险、中国人寿、友邦保险的独立 discovery、别名和主表规则；
3. `note_reconciliation.py`：主表引用、附注行匹配和附注内部小计；
4. `config/presentation_rules.json`：费用发生额与损益影响等列示方向映射；
5. `config/note_aliases.json`：附注标题、行和等价标签映射；
6. `config/terminology.default.json`：通用科目、别名和报表适用范围。

已改善之处：

- 候选决策现在有显式 `CandidateDecision` 契约；
- 金额事实统一使用 `AmountFact`；
- 单位换算统一使用 `audit_core/units.py`；
- 列示方向规则从代码迁到 JSON；
- 三家已知发行人的结构化主表规则已迁入独立 JSON adapter registry；
- 来源级输出统一为 `ReconciliationResult`。

仍需改善之处：

- 通用关系规则仍位于 `audit_core/extraction/relations.py`，专用适配规则已集中到 JSON；
- `analysis_engine` 和 `report_adapters` 仍直接读取旧页面结构；
- 规则执行结果仍先转换为兼容字典，再由 `ReconciliationResult` 包装；
- 合理性分析仍未拆成独立模块。

## 8. 合理性分析器

### 8.1 职责

合理性分析器负责回答：

- 同一口径下本年与上年相比变动是否异常；
- 变动率是否超过阈值；
- 某些科目是否出现不合理波动；
- 是否需要人工复核或解释。

它与数字核对器的区别是：

- 数字核对判断“等式是否正确”；
- 合理性分析判断“数字是否异常、变化是否合理”。

### 8.2 当前实现

| 文件 | 函数 | 作用 | 当前边界 |
| --- | --- | --- | --- |
| report_adapters.py | movement_checks | 相邻年度变动率筛查，阈值严格大于 100%，输出 MOVEMENT_ENGINE 结果 | 合理性分析内嵌在发行适配器 |
| analysis_engine.py | analyze | 调用 movement_checks | 数字核对和合理性分析共用 analyze 入口 |
| report_adapters.py | analyze | 调用 movement_checks | 同上 |
| app.py | analysis_section | 通过 MOVEMENT_ENGINE 把结果显示到合理性分析视图 | UI 分流位于应用服务 |
| web/app.js | sectionResults, renderRows | 展示数字核对与合理性分析两个视图 | 前端按结果引擎分流 |

### 8.3 当前边界

合理性分析没有独立入口，依赖主表分析器已经发现的行和列。因此：

- 如果主表分析器未识别某一节，合理性分析也无法执行；
- 变动筛查和主表规则共用一个 analyze 返回列表；
- 无法单独配置合理性阈值、期间规则和指标类型；
- 尚未直接消费统一 `AmountFact` 快照。

目标仍是拆出独立 `movement.py`，只接收主表章节、列、事实和期间，不读取 PDF。

## 9. 支撑分区

### 9.1 任务编排与应用服务

| 文件 | 类/函数 | 作用 |
| --- | --- | --- |
| app.py | upload_task_stage | 默认审核模式与显式数据获取模式判定 |
| app.py | existing_workbench | 检测端口上是否为指定版本的现有工作台 |
| app.py | create_local_server | 启动服务；同版本复用，端口冲突时回退到空闲端口 |
| app.py | process | 任务主流程、提取或审核分支、调用 legacy producer |
| app.py | task_metadata | 结果生成版本、历史任务、来源任务信息 |
| app.py | delete_tasks | 仅删除已完成任务 JSON，不删除上传原文件 |
| app.py | domain_objects | 从任务字典恢复 AmountFact/CandidateDecision/NoteNode/Table |
| app.py | attach_reconciliation_result | 调用 LegacyIssuerResultProducer，并写出 envelope 与迁移兼容投影 |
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
| config/report_adapter_rules.json | 三个已知发行人的独立 discovery、列策略、别名和主表规则 |
| report_adapters.py | JSON 适配器加载、校验、主表规则执行和变动筛查 |
| report_profiles.py | 加载、校验和查询发行人配置 |
| config/terminology.default.json | 科目标准名、别名、报表和行业适用范围 |
| audit_core/semantics/terminology.py | 术语加载、校验、别名扩展和匹配 |
| config/note_aliases.json | 附注标题、行和等价标签配置 |
| config/presentation_rules.json | 费用方向、现金流出方向等列示映射 |
| audit_core/presentation_rules.py | 列示规则加载、选择和事实比较 |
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
  -> GET /api/tasks/{id}（仅任务元数据兼容）
  -> GET /api/tasks/{id}/view（结果与目录 ViewModel）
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
| app.py | analysis_engine, report_adapters, note_reconciliation, report_profiles, audit_core.facts, audit_core.reconciliation, audit_core.task_diff, audit_core.extraction, application, migration, presentation | launcher, desktop, 浏览器 API |
| audit_core/contracts/results.py | 无 | migration, application, presentation, app |
| migration/legacy_result_adapter.py | audit_core.contracts.results | app, application |
| application/query_service.py | contracts.results, migration, presentation.view_models | app `/view`, app export |
| application/review_service.py | contracts.results, migration | app review API |
| application/view_snapshot.py | task/source/envelope 字段白名单 | app.save_task, task list/v API |
| presentation/view_models.py | contracts.results | query_service, excel_export, json_export |
| presentation/excel_export.py | view_models, openpyxl | app.export |
| presentation/json_export.py | view_models, api_serializer | app JSON export |
| analysis_engine.py | report_adapters.PROFILES, report_adapters.movement_checks, audit_core.extraction.amounts | app, note_reconciliation |
| report_adapters.py | report_profiles, config/report_adapter_rules.json | app, analysis_engine, note_reconciliation |
| note_reconciliation.py | analysis_engine, report_adapters, note_resolution, reference_binding, presentation_rules, candidate_search, regions, note_tree, tables, facts | app |
| report_profiles.py | config/report_profiles.json | app, report_adapters, note_reconciliation |
| audit_core/facts.py | units | pipeline, note_reconciliation, app, reconciliation engine |
| audit_core/reconciliation/engine.py | facts, models, note_tree, extraction.models | app |
| audit_core/task_diff.py | 无 | app comparison API |
| audit_core/extraction/pipeline.py | document, navigation, layout, quality, tables, structure, semantics, relations, models, facts | app, generic 审核路径, 测试 |
| audit_core/extraction/navigation.py | document, amounts, structure | pipeline |
| audit_core/extraction/document.py | amounts, methods, tesseract_setup | app.extract, navigation, pipeline |
| audit_core/extraction/tesseract_setup.py | 标准库 | launcher, desktop, app, document |
| audit_core/extraction/layout.py | amounts, models, structure | pipeline |
| audit_core/extraction/relations.py | methods | pipeline |
| audit_core/extraction/structure.py | amounts, models, methods | pipeline, layout |
| audit_core/extraction/tables.py | amounts, models | pipeline, note_reconciliation |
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
| audit_core/extraction/pipeline.py | 提取 + evaluate_relations | 1 和 3 重合 | 提取模式只保留事实和结构，关系计算迁至审核层 |
| analysis_engine.py | 页面发现 + 行读取 + 主表计算 + 合理性 | 1、3、4 重合 | 拆分 extractor adapter 与 rules |
| report_adapters.py | 页面发现 + 行读取 + 主表计算 + 合理性 | 1、3、4 重合 | 拆分 profile discover 与 rules |
| note_reconciliation.py | 附注定位 + 表格恢复 + 候选判断 + 比较 | 2 和 3 重合 | 拆成 note organizer 与 note checker |
| note_resolution.py | 规则加载 + 期间 + 候选 + 比较 | 偏 2/3 | 保留为审核共享契约或继续细拆 |
| presentation_rules.py | 规则加载 + 列示转换 | 3 | 可保持独立 |
| app.py process | 编排 + 旧 producer 调用 + 兼容投影写出 | 支撑层仍较大 | 阶段 2B 抽出 task/processing service，process 只编排 |
| app.attach_reconciliation_result | 调用迁移 producer 并写 envelope/兼容投影 | 迁移桥 | 阶段 2B 切换到 DataOrganizer producer 后退出生产链 |
| web/app_ext.js | 按 stage 覆盖原视图 | 展示层控制业务可见性 | 合并为单一状态机，不作为业务分流依据 |
| app.evaluate, evidence_index | 范表/旧版辅助函数 | 当前主流程未使用 | 标记 legacy 或移除 |

## 12. 目标文件分区与当前完成度

~~~text
audit_core/
  contracts/
    document.py       PageData, StatementSection, Table, TableCell       // 当前仍在 extraction/models.py
    facts.py          AmountFact, Period, ReferenceTarget                // 已落地 audit_core/facts.py
    results.py        CheckResult, ReviewDecision, UnifiedResultEnvelope, ResultProducer // 阶段 2A 已落地
  extractor/
    reader.py
    navigation.py
    layout.py
    structure.py
    tables.py
    quality.py
    facts_builder.py
    adapters/
      xinhua.py
      china_life.py
      aia.py
  organizer/
    note_regions.py     // 已落地 extraction/regions.py
    note_tree.py        // 已落地 extraction/note_tree.py
    note_tables.py      // 已落地 extraction/tables.py + models.py
    reference_binding.py // 已落地 reference_binding.py
  reconciliation/
    candidate_search.py // 已落地 candidate_search.py
    presentation_rules.py // 已落地 presentation_rules.py
    main_table_rules.py
    cross_table_rules.py
    note_engine.py
    note_totals.py
    movement.py
    engine.py          // 已落地 reconciliation/engine.py
    diff.py            // 已落地 task_diff.py
  semantics/
    terminology.py
    relations.py       // 已落地 semantics/relations.py
  application/
    task_service.py
    export_service.py
~~~

当前已完成领域对象、附注组织和统一结果层；尚未完成的是发行适配器、主表规则、附注核对逻辑和任务服务的进一步拆层。

## 13. 每个文件按四分区归类

### 提取器

- audit_core/extraction/document.py
- audit_core/extraction/navigation.py
- audit_core/extraction/layout.py
- audit_core/extraction/quality.py
- audit_core/extraction/tables.py 的 reconstruct_rows/table_from_rows
- audit_core/extraction/structure.py
- audit_core/extraction/amounts.py
- audit_core/extraction/models.py 中 Evidence/CandidateRegion/SourceCell/ExtractionRecord/StatementSection
- audit_core/extraction/pipeline.py
- audit_core/extraction/semantics.py
- audit_core/facts.py 的 period_from_label/amount_fact_from_record/facts_from_records
- audit_core/semantics/terminology.py
- report_profiles.py
- analysis_engine.py 的 discover/row_at 部分
- report_adapters.py 的 heading/columns_for/discover/row_at 部分

### 数据组织器

- audit_core/extraction/regions.py
- audit_core/extraction/note_tree.py
- audit_core/extraction/models.py 中 Table/TableColumn/TableCell
- audit_core/extraction/tables.py 的 table_from_rows
- audit_core/reference_binding.py
- note_reconciliation.py 中的 references、_main_note_rows、_note_heads、_note_tables 部分
- report_adapters.py 的 section.columns 和章节组织部分

### 数字核对器

- audit_core/extraction/relations.py
- audit_core/facts.py
- audit_core/units.py
- audit_core/candidate_search.py
- audit_core/presentation_rules.py
- audit_core/semantics/relations.py
- audit_core/reconciliation/engine.py
- audit_core/reconciliation/models.py
- audit_core/note_resolution.py
- analysis_engine.py 的 CHECKS 和 analyze 计算部分
- report_adapters.py 的 JSON 规则执行和 analyze 计算部分
- note_reconciliation.py 的 compare_amounts、resolve_period、candidate_record、内部小计部分
- app.py generic_relation_result

### 合理性分析器

- report_adapters.py movement_checks
- analysis_engine.py 对 movement_checks 的调用
- app.py analysis_section
- web/app.js 合理性视图
- 建议目标：独立 reconciliation/movement.py

### 支撑层

- app.py
- audit_core/task_diff.py
- launcher.py
- desktop.py
- local_server.py
- web/index.html
- web/app.js
- web/app_ext.js
- web/config_status.js
- config/*.json

## 14. 当前生产文件清单

### Python 后端

| 文件 | 行数量级 | 主要职责 |
| --- | ---: | --- |
| app.py | 1134 | HTTP、任务、编排、统一结果桥接、服务启动与端口回退、导出 |
| analysis_engine.py | 156 | 新华主表适配；规则与标题来自 JSON |
| report_adapters.py | 359 | JSON 适配器加载、已知发行人主表规则和变动筛查 |
| note_reconciliation.py | 1027 | 附注组织、主表与附注核对 |
| report_profiles.py | 108 | 发行人注册与配置 |
| desktop.py | 82 | 桌面应用 |
| launcher.py | 99 | 启动与依赖检查 |
| local_server.py | 48 | 本地 HTTP 服务 |
| audit_core/facts.py | 266 | 金额事实、目标、期间、候选决策和事实投影 |
| audit_core/units.py | 18 | 金额单位换算族 |
| audit_core/candidate_search.py | 38 | 候选结构筛选 |
| audit_core/reference_binding.py | 26 | 附注引用口径绑定 |
| audit_core/presentation_rules.py | 121 | 列示规则加载和事实比较 |
| audit_core/task_diff.py | 101 | 新旧任务结果对照 |
| audit_core/note_resolution.py | 183 | 附注规则、期间、候选、单位与金额比较 |
| audit_core/reconciliation/engine.py | 55 | 统一审核结果构造 |
| audit_core/reconciliation/models.py | 82 | ReconciliationResult |
| audit_core/semantics/relations.py | 46 | 防循环派生金额 |
| audit_core/extraction/amounts.py | 50 | 金额和单位 |
| audit_core/extraction/document.py | 299 | 文件页提取与图像区域 OCR |
| audit_core/extraction/layout.py | 105 | 候选区域 |
| audit_core/extraction/models.py | 200 | 提取与附注数据类 |
| audit_core/extraction/navigation.py | 661 | 目录导航与页差 |
| audit_core/extraction/note_tree.py | 95 | NoteNode 与附注树 |
| audit_core/extraction/pipeline.py | 294 | 提取流水线 |
| audit_core/extraction/quality.py | 34 | 质量评估 |
| audit_core/extraction/regions.py | 43 | 附注区域选择 |
| audit_core/extraction/relations.py | 135 | 通用关系 |
| audit_core/extraction/semantics.py | 38 | 科目匹配包装 |
| audit_core/extraction/structure.py | 181 | 报表结构与行候选 |
| audit_core/extraction/tables.py | 90 | 行单元格恢复与结构化附注表 |
| audit_core/extraction/methods.py | 14 | 提取方法常量 |
| audit_core/semantics/terminology.py | 152 | 术语库 |

### 前端

| 文件 | 主要职责 |
| --- | --- |
| web/index.html | 页面骨架、附注结构/新旧对照/清理入口 |
| web/app.js | 任务列表、旧审核视图、结果编号；多文件选择时逐个创建独立任务 |
| web/app_ext.js | 阶段视图、提取视图、历史版本、任务清理、覆盖式扩展 |
| web/config_status.js | 配置状态 |
| web/style.css | 主样式 |
| web/catalog.css | 目录样式 |
| web/config.css | 配置样式 |

### 配置

| 文件 | 主要职责 |
| --- | --- |
| config/report_profiles.json | 发行人配置 |
| config/terminology.default.json | 默认术语 |
| config/note_aliases.json | 附注别名和行映射 |
| config/presentation_rules.json | 列示方向规则 |
| config/report_adapter_rules.json | 已知发行人独立适配定义和主表规则 |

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
- 中国人寿 2024/2025 真实样本闭环：2024 年 272 条、2025 年 190 条，结果数量、顺序、ID、结论、金额和证据数一致。

最近完整回归结果：`103` 项测试通过，`1` 项因本机缺少 Tesseract 按既有条件跳过。

真实样本验收输出：2024/2025 工作簿均为 14 张表；2024 数字核对 123 行、合理性 70 行；2025 数字核对 112 行、合理性 45 行。

常用检查命令：

~~~powershell
python -m unittest tests.test_startup -v
python -m unittest discover -s tests -q
python -m compileall -q app.py analysis_engine.py note_reconciliation.py report_adapters.py audit_core tests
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
            -> ExtractionPipeline 或 analysis_engine/report_adapters
            -> facts_from_records / facts_from_table
            -> note_reconciliation（regions + NoteNode + Table + compare）
            -> evaluate_relations / movement_checks
            -> LegacyResultAdapter -> UnifiedResultEnvelope
            -> envelope 派生的 catalog/results/reconciliation_result 兼容投影
            -> save_task
       -> QueryService -> Task/Result/Detail ViewModel
       -> /api/tasks/{id}/view
       -> presentation/excel_export.py / json_export.py
       -> /api/tasks/{id}/note-tree /comparison /cleanup
       -> web/api_client.js -> web/app.js + web/app_ext.js
~~~

阶段 2A 已冻结统一结果与 ViewModel 契约，旧发行人 producer 只能经迁移适配器进入展示链。阶段 2B 将把 DataOrganizer 实现为同一 ResultProducer，并把前端彻底拆分为 api_client/task_store/selectors/renderers，删除生产链兼容投影。
