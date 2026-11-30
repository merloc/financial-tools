# 年报勾稽工作台代码架构与模块化审阅

- 审阅日期：2026-11-30
- 当前版本：`1.0.18`
- 文档范围：`financial-tools` 生产代码、前端、配置资源和测试。
- 文档定位：记录当前代码事实、模块边界、审阅结论和后续重构优先级。
- 状态原则：任务持久化只使用 canonical `result_envelope`；结果尚未生成时，查询层只生成不落盘的待处理视图。

## 1. 结论摘要

### 1.1 三个直接问题

| 问题 | 结论 |
| --- | --- |
| 模块工厂化程度如何？ | **中等偏上，约 7/10。已有稳定契约、构造注入、工厂钩子和懒加载边界，但缺少统一应用装配和核对器注册机制。** |
| 功能分区是否清晰？ | **主体清晰，约 8/10。提取、事实、组织、核对、复核、展示和导出边界成立；应用编排层仍偏重。** |
| 是否仍存在贯穿始终的程序文件？ | **没有覆盖全部业务的单一巨型脚本，但 `app.py` 和 `application/processing_service.py` 仍是两个贯穿式枢纽。** |

### 1.2 审阅评分

| 维度 | 分数 | 判断 |
| --- | ---: | --- |
| 稳定契约与数据边界 | 9/10 | `AmountFact`、`FactCollection`、`CheckResult`、`UnifiedResultEnvelope`、`TaskView` 等契约完整。 |
| 工厂/依赖注入可替换性 | 7/10 | 处理链有可注入工厂和函数；默认实现仍是模块级直接导入，尚未统一装配。 |
| 功能分区与职责内聚 | 8/10 | 业务分区清楚；应用层仍同时承担编排、进度、落盘、诊断和统计。 |
| 贯穿式文件控制 | 5/10 | `app.py` 与 `processing_service.py` 仍横跨过多职责。 |
| canonical 状态一致性 | 10/10 | 任务结果、查询、复核、展示和导出只消费 `result_envelope`，不存在第二条结果读取路径。 |
| 架构测试可执行性 | 7/10 | 有静态断言和运行时 API 测试，但部分架构约束仍依赖字符串检查。 |
| **综合** | **约 7.5/10** | 架构已经完成 canonical 化，下一步重点是组合根收口、处理服务拆分和展示依赖修正。 |

### 1.3 最值得保留的设计

1. **事实唯一入口**：主表与附注都先转换为 `AmountFact`，核对规则从 `FactCollection/FactBook` 读取。
2. **生产者协议**：`ResultProducer.produce(ProcessingContext) -> UnifiedResultEnvelope` 定义统一结果生产边界。
3. **稳定展示契约**：GUI/API/Excel 消费 ViewModel。
4. **规则配置化**：关系、术语、附注、表头、展示和发行人默认值均使用 JSON。
5. **复核决定独立存储**：`ReviewDecision` 不覆盖原始结论和证据。
6. **懒加载公共 API**：重模块不因导入顶层包而立即加载。

### 1.4 当前规模基线

| 范围 | 文件数 | 行数 | 说明 |
| --- | ---: | ---: | --- |
| Git 跟踪文件 | 113 | — | 含 78 个 Python、10 个 JavaScript、7 个 JSON |
| 根目录入口与注册表 | 5 | 816 | `app.py`、`desktop.py`、`launcher.py`、`local_server.py`、`report_profiles.py` |
| `application/` | 9 | 1,716 | 任务、处理、查询、复核、提取、导出、诊断服务 |
| `audit_core/` | 39 | 7,325 | 契约、读取、提取、事实、组织器、规则和术语 |
| `presentation/` | 8 | 877 | ViewModel、API 序列化、Excel/JSON 导出 |
| `web/` | 10 | 874 | API 客户端、状态、选择器、渲染器 |
| `tests/` | 16 | 2,632 | 111 个测试方法 |

行数只用于识别复杂度热点，不代表代码质量或业务价值。

## 2. 当前分层架构

### 2.1 分层与职责

| 层 | 入口/模块 | 核心职责 | 不应承担 |
| --- | --- | --- | --- |
| 进程与传输入口 | `launcher.py`、`desktop.py`、`local_server.py`、`app.py` | 依赖检查、OCR 准备、端口处理、HTTP 服务、静态文件、路由装配 | 业务规则、表格解析、结果计算 |
| 应用编排 | `application/*.py` | 建任务、处理任务、查询、复核、导出、诊断和提取确认 | HTML/DOM、低层 OCR 实现 |
| 契约与领域模型 | `audit_core/contracts/`、`audit_core/facts.py` | 输入输出契约、事实、期间、候选决策、处理上下文 | HTTP、任务状态、GUI |
| 文档提取 | `audit_core/extraction/`、`audit_core/extractor/` | 读取 PDF/DOCX、OCR、导航、表格恢复、`AmountFact` 生成 | 核对结论、合理性结论、Excel |
| 数据组织与核对 | `audit_core/organizer/` | 事实选择、目录、关系、附注、同比、覆盖状态、envelope | 重新解析 PDF/OCR |
| 复核 | `application/review_service.py`、`ReviewDecision` | 人工决定独立保存与恢复 | 改写原始结论、证据或金额 |
| 展示与导出 | `presentation/`、`web/` | ViewModel、API JSON、Excel/JSON、页面渲染 | 解析逻辑、规则判定 |
| 配置资源 | `config/*.json` | 术语、表头语法、关系、附注、展示规则、发行人默认值 | 在代码中复制整份配置内容 |

### 2.2 生产主调用链

```text
launcher.py / desktop.py
  -> local_server.LocalHTTPServer
  -> app.Handler
       -> TaskService.create/get/save
       -> ProcessingService.process
            -> prepare_document
            -> GenericExtractionPipeline
            -> extract_note_facts
            -> FactCollection
            -> DataOrganizerProducer.produce
            -> UnifiedResultEnvelope
            -> persist_envelope
       -> QueryService
            -> TaskView / ResultListView / DetailView / CoverageView
       -> ReviewService
            -> ReviewDecision
       -> ExportService
            -> XLSX / JSON
       -> web/main.js
            -> task_store / selectors / renderers
```

### 2.3 稳定数据契约

| 契约 | 位置 | 作用 |
| --- | --- | --- |
| `DocumentPage`、`TableGrid`、`AmountCell`、`PendingAmount` | `audit_core/contracts/document.py` | 文档读取与通用表格提取之间的边界 |
| `GenericExtractionResult` | `audit_core/contracts/document.py` | 通用提取器输出 |
| `AmountFact`、`FactCollection`、`CandidateDecision` | `audit_core/facts.py` | 核对层唯一语义数据源和候选证据 |
| `CheckResult`、`ReviewDecision` | `audit_core/contracts/results.py` | 核对结果与人工复核决定 |
| `UnifiedResultEnvelope` | `audit_core/contracts/results.py` | 单个来源文档的唯一持久化结果 |
| `ProcessingContext`、`ResultProducer` | `audit_core/contracts/results.py` | 应用编排与结果生产者协议 |
| `TaskView`、`ResultListView`、`DetailView` | `presentation/view_models.py` | GUI、API、Excel 的最终消费 DTO |
| `ExtractionTaskView`、`ExtractionRecordView` | `presentation/extraction_view.py` | 高级提取视图 DTO |

### 2.4 单一结果状态

- 生产任务只写 `source["result_envelope"]` 和独立的 `source["review_decisions"]`。
- 查询服务在缺少 `result_envelope` 时返回不落盘的待处理/缺失占位视图，不回退到其他结果字段。
- 复核服务只读取和改写 canonical envelope。
- Excel、JSON、诊断日志和前端均从 envelope/ViewModel 派生。
- 重跑任务从来源任务的 canonical envelope 中复制独立复核决定。

## 3. 模块工厂化审阅

### 3.1 判断标准

1. 模块有不依赖具体实现的稳定输入输出契约；
2. 关键依赖可通过构造函数、函数参数或工厂回调替换；
3. 公共入口只暴露组合后的能力；
4. 装配集中且可复用；
5. 规则和适配器可通过配置或注册表扩展。

### 3.2 已达到的工厂化能力

| 能力 | 现状 | 证据 |
| --- | --- | --- |
| 生产者协议 | **成立** | `ResultProducer` 和 `DataOrganizerProducer` |
| 提取器工厂 | **成立** | `ProcessingService.generic_pipeline_factory` |
| 处理器函数注入 | **成立** | `prepare_fn`、`note_fact_producer`、诊断/元数据函数和 `producer_factory` |
| 稳定公共入口 | **基本成立** | `audit_core/extractor`、`audit_core/organizer` 懒加载 |
| 规则配置化 | **基本成立** | `config/` 中规则均有 schema |
| 展示 DTO 工厂 | **成立** | `ResultItemView.from_check()`、`DetailView.from_check()` |
| 统一应用装配 | **未成立** | 没有统一 `ApplicationContext` |
| 核对器注册 | **未成立** | `DataOrganizer.run()` 固定拼接四类核对 |

### 3.3 工厂化不足

1. **组合根分裂**：`app.py` 用辅助函数按请求重建服务，缺少统一对象生命周期。
2. **默认实现硬编码**：处理服务的可替换点主要用于测试，生产装配仍直接导入具体实现。
3. **处理服务职责过宽**：编排、进度、落盘、诊断、投影、统计和失败处理集中在一个类。
4. **核对流水线不可注册**：新增核对器需要修改 `DataOrganizer.run()`。
5. **展示层反向依赖**：`presentation/extraction_export.py` 直接依赖 `application.extraction_service`。

### 3.4 工厂化结论

当前架构具备模块组合骨架，但还不是统一工厂化装配的完成态。建议增加显式 `ApplicationContext`，而不是引入重量级依赖注入框架。

## 4. 功能分区审阅

### 4.1 分区清晰度

| 业务分区 | 当前生产模块 | 输入 | 输出 | 清晰度 |
| --- | --- | --- | --- | ---: |
| 文档预处理/提取 | `extraction/*`、`extractor/*` | 文件、页面、表头语法、术语 | `PreparedDocument`、表格、金额单元格、主表事实 | 9/10 |
| 附注事实生产 | `extractor/notes.py`、`note_resolution.py` | 页面、主表事实、附注规则 | 附注事实、待复核项、链接诊断 | 8/10 |
| 数据组织器 | `facts.py`、`organizer/fact_book.py`、`organizer/pipeline.py` | `FactCollection` | `FactBook`、目录、检查、覆盖、envelope | 8/10 |
| 数字核对器 | `organizer/relations.py`、`organizer/notes.py` | 唯一事实、关系规则 | `CheckResult`、差异、证据、候选决策 | 9/10 |
| 合理性分析器 | `organizer/movement.py` | 同口径相邻年度事实 | 同比检查、异常提示、事实 ID | 9/10 |
| 复核 | `review_service.py`、`ReviewDecision` | key、人工决定 | 独立复核记录 | 9/10 |
| 查询/展示/导出 | `query_service.py`、`presentation/*`、`web/*` | envelope、任务状态 | ViewModel、JSON、XLSX、页面 | 8/10 |
| 应用编排/任务 | `task_service.py`、`processing_service.py`、`extraction_service.py` | 请求、文件、任务存储 | 任务、处理结果、提取视图 | 6/10 |

### 4.2 职责重合

| 重合点 | 当前表现 | 风险 | 建议 |
| --- | --- | --- | --- |
| `app.py` 与 application | Handler 直接遍历来源、保存任务、构造服务 | 路由文件持续膨胀 | 抽出 HTTP controller |
| `ProcessingService` 与基础设施 | 处理、进度、落盘、诊断、投影、统计集中 | 修改支撑能力需触碰主流程 | 拆出协作者 |
| 附注提取与组织语义 | `extractor/notes.py` 已链接主表事实 | 边界略模糊 | 保留稳定输出，后续上收最终选择 |
| Organizer 与核对器 | `pipeline.py` 固定执行四类核对 | 新增核对器需修改中心文件 | 引入 `CheckEvaluator` 注册表 |
| Presentation 与 application | `extraction_export.py` 依赖 `ExtractionService` | 层次方向反转 | 导出器只接收 ViewModel/记录集合 |

### 4.3 分区结论

功能分区在业务层面清晰，主要问题是**两个中心枢纽和展示层反向依赖**。

## 5. 贯穿式程序文件审计

| 文件 | 规模 | 横跨职责 | 判断 | 优先级 |
| --- | ---: | --- | --- | --- |
| `app.py` | 463 行 | 启动、端口、静态资源、HTTP 路由、服务装配、部分任务操作 | 传输层组合根型枢纽 | P1 |
| `application/processing_service.py` | 541 行 | 文档、事实、组织器、进度、持久化、诊断、投影、统计、失败处理 | 业务全流程枢纽 | P1 |
| `web/main.js` | 396 行 | 前端状态机、页面切换、事件绑定、任务操作 | 前端主状态枢纽；业务规则已下沉 | P3 |

判断：

- 没有单一程序文件承担全部业务；
- `app.py` 仍让所有层在同一个入口汇合；
- `processing_service.py` 仍是生产链纵向中心，应拆成“流程协调器 + 可替换协作者”。

## 6. 依赖方向

### 6.1 当前导入关系

```text
app          -> application, audit_core, presentation
application  -> audit_core, presentation
audit_core   -> audit_core（仅内部依赖）
presentation -> application（仅 extraction_export）, audit_core（view_models）
```

### 6.2 目标依赖方向

```text
entrypoint / transport
  -> application
       -> audit_core
       -> presentation

presentation
  -> audit_core contracts / ViewModel only
  -> 不依赖 application

audit_core
  -> 不依赖 application / presentation / web / app
```

### 6.3 边界约束

1. `audit_core/organizer/*` 不得导入 `fitz`、`pymupdf` 或文档读取模块；
2. `audit_core/*` 不得导入 application、presentation、web 或 app；
3. `presentation/*` 不得导入 application；
4. 复核必须要求已生成 `result_envelope`；查询可为处理中任务生成只读占位视图；
5. `app.py` 不得新增核心业务函数。

## 7. 重构优先级

### 7.1 P0：低风险边界修正

1. 移除 `presentation -> application` 依赖。
2. 将架构导入检查改为 AST/依赖图测试。

### 7.2 P1：拆分组合根与处理枢纽

1. 引入 `application/bootstrap.py` 统一创建服务。
2. 抽出 HTTP router/controller，目标将 `app.py` 控制在 100～180 行。
3. 拆分 `ProcessingService`：
   - `ProcessingCoordinator`
   - `ProgressReporter`
   - `SourceDiagnosticsRecorder`
   - `ExtractionArtifactProjector`
   - `TaskResultSummarizer`

### 7.3 P2：核对器注册与展示解耦

1. 定义 `CheckEvaluator` 协议和有序注册表。
2. 将关系、附注、附注内部和同比注册为 evaluator。
3. 导出入口由 application 组装，presentation 只实现格式。

### 7.4 P3：前端维护

1. 按页面/用例拆分 `web/main.js`。
2. 将 `overview.md` 更新纳入架构变更验收。

## 8. 当前模块与文件分区

### 8.1 生产/支撑模块

| 路径 | 角色 |
| --- | --- |
| `launcher.py`、`desktop.py`、`local_server.py`、`app.py` | 启动、桌面壳、本地服务和 HTTP 组合根 |
| `application/task_service.py` | 任务生命周期、索引/视图 sidecar、关闭/重开、清理、重跑；保护活动任务并允许清理孤儿处理中任务 |
| `application/processing_service.py` | 任务处理编排和 canonical envelope 持久化 |
| `application/query_service.py` | envelope 查询与 ViewModel |
| `application/review_service.py` | 独立 `ReviewDecision` |
| `application/extraction_service.py` | 高级提取视图与确认记录 |
| `application/export_service.py` | 审核结果导出协调 |
| `application/diagnostic_service.py` | 隐私保护诊断日志 |
| `application/view_snapshot.py` | 任务索引/视图缓存 |
| `report_profiles.py` | 发行人别名及币种/金额单位默认值 |

### 8.2 核心领域与规则模块

| 路径 | 角色 |
| --- | --- |
| `audit_core/contracts/document.py` | 文档、表格、金额单元格、提取结果契约 |
| `audit_core/contracts/results.py` | 核对结果、复核、envelope、处理上下文、生产者协议 |
| `audit_core/facts.py` | `AmountFact`、`FactCollection`、候选决策 |
| `audit_core/extraction/preparation.py` | 统一文档预处理入口 |
| `audit_core/extraction/document.py` | PDF/DOCX 页面与文本读取 |
| `audit_core/extraction/navigation.py` | 目录定位、目标页、OCR 预算 |
| `audit_core/extraction/amounts.py` | 金额、币种、单位识别 |
| `audit_core/extraction/methods.py` | 提取方法标识 |
| `audit_core/extraction/tesseract_setup.py` | OCR 运行准备 |
| `audit_core/extractor/pipeline.py` | 主表通用提取器 |
| `audit_core/extractor/grid.py` | 表格行列恢复与续表 |
| `audit_core/extractor/headers.py` | 标题、期间、口径、币种、单位绑定 |
| `audit_core/extractor/facts.py` | 金额单元格到 `AmountFact` |
| `audit_core/extractor/notes.py` | 通用附注事实生产 |
| `audit_core/organizer/fact_book.py` | 事实索引、唯一选择和候选决策 |
| `audit_core/organizer/relations.py` | 通用主表关系 |
| `audit_core/organizer/notes.py` | 主表↔附注与附注内部关系 |
| `audit_core/organizer/movement.py` | 同比合理性分析 |
| `audit_core/organizer/catalog.py` | 报表目录 |
| `audit_core/organizer/coverage.py` | 核对覆盖状态 |
| `audit_core/organizer/pipeline.py` | `DataOrganizer` 编排 |
| `audit_core/organizer/producer.py` | `ResultProducer` 包装 |
| `audit_core/semantics/terminology.py` | 术语库加载、覆盖层和哈希 |
| `audit_core/note_resolution.py` | 附注规则加载与公共诊断状态 |
| `audit_core/presentation_rules.py` | 展示方向/单位规则 |
| `audit_core/units.py` | 单位换算 |

### 8.3 展示、前端与配置

| 路径 | 角色 |
| --- | --- |
| `presentation/view_models.py` | GUI/API/Excel 稳定 DTO |
| `presentation/excel_export.py` | 审核结果 14 张工作表 |
| `presentation/json_export.py` | 审核结果 JSON |
| `presentation/extraction_view.py` | 高级提取 DTO |
| `presentation/extraction_export.py` | 高级提取 Excel/JSON |
| `presentation/api_serializer.py` | API DTO 序列化 |
| `presentation/rule_catalog.py` | 范表规则只读加载 |
| `web/api_client.js` | fetch 封装 |
| `web/task_store.js` | 任务/视图状态与 API 调用 |
| `web/selectors.js` | 结果和提取选择器 |
| `web/main.js` | 前端主状态机与页面切换 |
| `web/renderers/*` | 任务列表、结果表、详情、复核、提取渲染 |
| `config/generic_table_grammar.json` | 通用表头/表题语法 |
| `config/generic_relation_rules.json` | 通用关系规则 |
| `config/note_aliases.json` | 附注等价标签与行映射 |
| `config/presentation_rules.json` | 展示方向、单位等规则 |
| `config/terminology.default.json` | 内置术语知识库 |
| `config/terminology.overrides.example.json` | 用户覆盖层示例 |
| `config/report_profiles.json` | 发行人别名及币种/金额单位默认值 |

## 9. API 与消费边界

### 9.1 API

| 方法/路径 | 用途 |
| --- | --- |
| `GET /api/tasks` | 任务摘要列表 |
| `GET /api/tasks/{id}/view` | 审核任务 ViewModel |
| `GET /api/tasks/{id}/view/results` | 筛选/编号结果列表 |
| `GET /api/tasks/{id}/view/coverage` | 覆盖状态 |
| `GET /api/tasks/{id}/view/reviews` | 独立复核决定 |
| `GET /api/tasks/{id}/view/results/{key}` | 结果详情 |
| `GET /api/tasks/{id}/view/extractions` | 高级提取视图 |
| `GET /api/tasks/{id}/view/extractions/{key}` | 提取详情 |
| `POST /api/tasks` | 上传并创建任务 |
| `POST /api/tasks/{id}/view/results/{key}/review` | 保存复核决定 |
| `POST /api/tasks/{id}/extractions/{record}/confirm` | 保存提取确认 |
| `GET /api/tasks/{id}/diagnostics` | 诊断日志 |
| `GET /api/tasks/{id}/export` | XLSX/JSON 导出 |
| `GET /api/rules` | 范表规则 |
| `GET /api/health` | 版本与健康状态 |
| `GET /api/terminology` | 术语库元数据 |

### 9.2 消费规则

1. 前端只使用 `/view` 系列读取结果。
2. GUI、API 和 Excel 的最终消费对象是 ViewModel。
3. 事实、候选决策和核对结果只存在于 `result_envelope`。
4. 复核决定独立保存在 `review_decisions`。
5. 缺少 `result_envelope` 的处理中任务显示进度与提示；已完成但缺 envelope 的任务显示“结果文件不完整”，不进行字段回退。

## 10. 验证与维护

### 10.1 验证命令

```powershell
python -m unittest discover -s tests -q
python -m compileall -q app.py audit_core application presentation tests
for file in web/*.js web/renderers/*.js; do node --input-type=module --check < "$file"; done
git diff --check
```

最近一次审阅运行（2026-11-30）：`111` 项测试全部通过（`8.739s`）；`compileall`、前端 ES module 语法检查和 `git diff --check` 均通过。

### 10.2 文档维护规则

1. 本文件描述当前代码，不承担阶段历史记录。
2. 新增/移动模块时同步更新第 8 节文件分区和第 6 节依赖方向。
3. 新增跨层依赖或中心编排文件时必须同步更新第 7 节重构状态。
4. 查询、复核、导出和诊断新增逻辑必须只消费 `result_envelope`。

## 11. 一句话结论

当前项目已经完成 canonical 结果单一路径改造，功能分区总体清晰；但 `app.py` 与 `application/processing_service.py` 仍是横跨全链的两个枢纽。下一阶段应优先做**组合根收口、处理服务拆分、展示依赖反向修正和核对器注册化**。
