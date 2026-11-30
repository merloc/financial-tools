# 年报勾稽工作台代码架构与模块化审阅

- 审阅日期：2026-11-30
- 当前版本：`1.0.18`
- 文档范围：`financial-tools` 工作区生产代码、兼容迁移代码、前端与配置资源；测试、年报样本、范表和产出数据只作为验证依据，不计入功能主体。
- 文档定位：记录**当前代码事实、模块边界、审阅结论和后续重构优先级**。阶段 1/2A/2B/3 的实施过程和验收明细保留在对应阶段方案文档中，本文不再重复历史流水账。
- 审阅方法：静态检查目录结构、AST 导入关系、模块规模、调用链、工厂/注入点、生产与遗留代码隔离情况，并运行现有自动测试。

## 1. 结论摘要

### 1.1 三个直接问题

| 问题 | 结论 | 主要依据 |
| --- | --- | --- |
| 模块工厂化程度如何？ | **中等偏上，约 7/10。已有契约、构造注入、工厂钩子和懒加载边界，但还没有统一的服务装配层和流水线注册机制。** | `ResultProducer` 协议、`DataOrganizerProducer`、`GenericExtractionPipeline`、`ProcessingService` 的可注入构造器、`audit_core`/`organizer`/`extractor` 的懒加载公共 API。 |
| 功能分区是否清晰？ | **主体清晰，约 8/10。提取、组织、核对、复核、展示的职责边界已经成立；应用编排和遗留/兼容代码仍有局部混层。** | 生产事实链为 `PreparedDocument -> AmountFact -> FactCollection -> DataOrganizer -> UnifiedResultEnvelope -> ViewModel`，各层有明确输入输出；测试也约束了组织器不读取 PDF/OCR。 |
| 是否仍存在贯穿始终的程序文件？ | **不存在覆盖全部业务的单一巨型脚本，但仍有两个贯穿式枢纽：`app.py` 和 `application/processing_service.py`。** | `app.py` 同时负责启动、静态资源、路由、服务装配和兼容投影；`processing_service.py` 同时负责整条处理链、进度、诊断、提取投影、统计和持久化。 |

补充判断：

- `note_reconciliation.py` 虽然仍有 `1029` 行，但已退出生产主链，只作为遗留迁移/回归入口，不应再被视为“贯穿始终的程序文件”。
- `analysis_engine.py`、`report_adapters.py` 和 `note_reconciliation.py` 仍与生产模块放在同一顶层目录，容易让读者误判为现行实现，这是目录治理问题，不是当前生产调用链问题。
- `web/main.js` 有 `397` 行，是前端状态与页面切换枢纽，但业务规则已经下沉到 API/ViewModel，风险明显低于后端的两个枢纽。

### 1.2 审阅评分

评分为人工审阅判断，用于比较架构改进，不是自动化覆盖率指标。

| 维度 | 分数 | 判断 |
| --- | ---: | --- |
| 稳定契约与数据边界 | 9/10 | `AmountFact`、`FactCollection`、`CheckResult`、`UnifiedResultEnvelope`、`TaskView` 等契约较完整，生产消费者不再依赖分析器私有字典。 |
| 工厂/依赖注入可替换性 | 7/10 | 处理链有多种可注入工厂和函数；但默认实现仍是模块级直接导入，尚未统一装配。 |
| 功能分区与职责内聚 | 8/10 | 提取、组织、数字核对、合理性分析、展示和导出分区清楚；应用层仍承担较多支撑职责。 |
| 贯穿式文件控制 | 5/10 | `app.py` 和 `processing_service.py` 仍横跨过多职责，是后续最值得重构的两处。 |
| 生产/遗留代码隔离 | 6/10 | 遗留分析器已不进入生产处理，但仍占用顶层命名空间，且 `migration` 适配器被生产查询/复核服务直接依赖。 |
| 架构测试可执行性 | 7/10 | 已有静态断言和导入边界测试，但部分测试依赖字符串匹配，不能持续阻止路由膨胀或新的跨层依赖。 |
| **综合** | **约 7/10** | **架构已脱离原始单体脚本形态，可继续演进；下一步重点不是增加抽象层，而是收紧组合根、拆分处理枢纽、隔离遗留代码。** |

### 1.3 最值得保留的设计

1. **事实唯一入口**：主表与附注都先转换为 `AmountFact`，核对规则从 `FactCollection/FactBook` 读取，避免核对器重新解析 PDF。
2. **生产者协议**：`ResultProducer.produce(ProcessingContext) -> UnifiedResultEnvelope` 为后续替换组织器或增加其他生产者留下明确接口。
3. **稳定展示契约**：GUI/API/Excel 消费 ViewModel，而不是旧 `results` 字典。
4. **规则配置化**：关系规则、术语、附注别名、表头语法和发行人配置均使用 JSON，不把公司名和页码写进核心算法。
5. **复核决定独立存储**：`ReviewDecision` 不覆盖原始结论和证据，可随结果 key 恢复。
6. **懒加载公共 API**：`audit_core`、`audit_core/extractor`、`audit_core/organizer` 通过 `__getattr__` 延迟加载重模块，减少无关依赖。

### 1.4 当前规模基线

| 范围 | 文件数 | 行数 | 说明 |
| --- | ---: | ---: | --- |
| Git 跟踪文件 | 151 | — | 含 102 个 Python、10 个 JavaScript、8 个 JSON、3 个 Markdown |
| 根入口与遗留模块 | 5 个 Python | 2,145 | `app.py`、`analysis_engine.py`、`note_reconciliation.py`、`report_adapters.py`、`report_profiles.py` |
| `application/` | 9 | 1,751 | 任务、处理、查询、复核、提取、导出、诊断服务 |
| `audit_core/` | 52 | 8,483 | 契约、读取、提取、事实、组织器、规则、术语及遗留兼容模块 |
| `presentation/` | 8 | 877 | ViewModel、API 序列化、Excel/JSON 导出 |
| `migration/` | 5 | 960 | 旧结果适配、旧附注事实生产、旧任务投影和基线比较 |
| `web/` | 10 | 875 | 前端 API 客户端、状态、选择器、渲染器 |
| `tests/` | 19 | 3,264 | 155 个测试方法 |

行数只用于识别复杂度热点，不代表代码质量或业务价值。

## 2. 当前分层架构

### 2.1 分层与职责

| 层 | 入口/模块 | 核心职责 | 允许依赖 | 不应承担 |
| --- | --- | --- | --- | --- |
| 进程与传输入口 | `launcher.py`、`desktop.py`、`local_server.py`、`app.py` | 依赖检查、OCR 准备、端口占用处理、HTTP 服务、静态文件、路由装配 | application、presentation、migration 的公开入口 | 业务规则、表格解析、结果计算、批量修改任务业务状态 |
| 应用编排 | `application/*.py` | 建任务、处理任务、查询/复核、导出、诊断、提取确认 | audit_core、presentation、migration 兼容边界 | HTML/DOM、低层 OCR 实现、发行人选型规则 |
| 契约与领域模型 | `audit_core/contracts/`、`audit_core/facts.py` | 输入输出契约、事实、期间、候选决策、处理上下文 | 标准库和自身基础工具 | HTTP、文件系统任务状态、GUI |
| 文档提取 | `audit_core/extraction/` 的生产子模块、`audit_core/extractor/` | 读取 PDF/DOCX、页面恢复、OCR、表头绑定、表格恢复、`AmountFact` 生成 | 契约、配置、术语、OCR 工具 | 数字勾稽结论、合理性结论、Excel |
| 数据组织与核对 | `audit_core/organizer/` | 事实去重/选择、目录、关系、附注、同比、覆盖状态、统一 envelope | `FactCollection/FactBook`、规则配置、结果契约 | 重新解析 PDF/OCR、读取旧 `results` |
| 复核 | `application/review_service.py`、`ReviewDecision` | 人工决定独立保存与恢复 | envelope、任务存储 | 改写原始结论、证据或金额 |
| 展示与导出 | `presentation/`、`web/` | ViewModel、API JSON、Excel/JSON、页面渲染 | ViewModel、稳定 API | 生产结果字典、解析逻辑、规则判定 |
| 兼容与迁移 | `migration/`、顶层旧分析器 | 旧任务读取、旧结果适配、历史基线对照 | audit_core、旧顶层模块 | 被新任务生产链调用 |
| 配置资源 | `config/*.json` | 术语、表头语法、通用关系、附注别名、展示规则、发行人注册表 | 只读加载 | 在代码中复制整份配置内容 |

### 2.2 生产主调用链

```text
launcher.py / desktop.py
  -> local_server.LocalHTTPServer
  -> app.Handler
       -> TaskService.create/get/save
       -> ProcessingService.process
            -> prepare_document
                 -> PDF/DOCX reader
                 -> navigation / OCR / quality
            -> GenericExtractionPipeline
                 -> TableGrids
                 -> StatementSections
                 -> main-table AmountFacts + pending items
            -> extract_note_facts
                 -> note heads / note tables
                 -> note AmountFacts + pending items
            -> FactCollection
            -> DataOrganizerProducer.produce
                 -> FactBook
                 -> relations / notes / internal notes / movement
                 -> UnifiedResultEnvelope
            -> persist_envelope
       -> QueryService
            -> TaskView / ResultListView / DetailView / CoverageView
       -> ReviewService
            -> ReviewDecision
       -> ExportService / extraction export
            -> ViewModel -> XLSX / JSON
       -> web/main.js
            -> task_store / selectors / renderers
```

### 2.3 稳定数据契约

| 契约 | 位置 | 作用 |
| --- | --- | --- |
| `DocumentPage`、`TableGrid`、`AmountCell`、`PendingAmount` | `audit_core/contracts/document.py` | 文档读取与通用表格提取之间的事实输入边界 |
| `GenericExtractionResult` | `audit_core/contracts/document.py` | 通用提取器对应用层的完整输出 |
| `AmountFact`、`FactCollection`、`CandidateDecision` | `audit_core/facts.py` | 核对层的唯一语义数据源和候选选择证据 |
| `CheckResult`、`ReviewDecision` | `audit_core/contracts/results.py` | 单个核对结果与人工复核决定 |
| `UnifiedResultEnvelope` | `audit_core/contracts/results.py` | 单个来源文档的生产者中立结果 |
| `ProcessingContext`、`ResultProducer` | `audit_core/contracts/results.py` | 应用编排与结果生产者的工厂/协议边界 |
| `TaskView`、`ResultListView`、`DetailView` | `presentation/view_models.py` | GUI、API、Excel 的最终消费 DTO |
| `ExtractionTaskView`、`ExtractionRecordView` | `presentation/extraction_view.py` | 高级提取视图的稳定 DTO |

### 2.4 生产与遗留边界

生产链当前不调用以下旧分析入口：

- `analysis_engine.analyze()`
- `report_adapters.analyze()`
- `note_reconciliation.analyze()`
- `audit_core/extraction/pipeline.ExtractionPipeline.run()`
- `migration/legacy_note_fact_producer.py`

这些模块仅用于：

- 旧任务读取与兼容投影；
- 历史规则/结果基线；
- 迁移对比测试；
- 旧接口回归验证。

需要注意：`report_profiles.py` 仍是生产依赖，因为它同时提供公司识别和币种/单位默认值；同一文件中的 `analyzer_for_company()` 则只服务于遗留分析链。**注册表能力是生产的，旧分析器解析是兼容的，二者应在后续拆分。**

## 3. 模块工厂化审阅

### 3.1 本文所称“模块工厂化”

本文不把“工厂化”狭义理解为必须使用 GoF Factory 类，而按以下五条判断：

1. 模块有不依赖具体实现的稳定输入输出契约；
2. 关键依赖可通过构造函数、函数参数或工厂回调替换；
3. 公共入口只暴露组合后的能力，不强迫消费者了解内部实现；
4. 装配集中且可复用，不在每个请求中重复拼装；
5. 规则和适配器可通过配置或注册表扩展，而不是散落分支。

### 3.2 已达到的工厂化能力

| 能力 | 现状 | 证据 |
| --- | --- | --- |
| 生产者协议 | **成立** | `ResultProducer` 定义统一 `produce()` 边界；`DataOrganizerProducer` 是薄包装入口。 |
| 提取器工厂 | **成立** | `ProcessingService` 的 `generic_pipeline_factory` 可替换；`GenericExtractionPipeline` 可按术语、语法、profile hint 构造。 |
| 处理器函数注入 | **成立** | `prepare_fn`、`note_fact_producer`、`file_diagnostics_fn`、`metadata_fn`、`producer_factory` 均可注入测试替身。 |
| 稳定公共服务入口 | **基本成立** | `audit_core/extractor/__init__.py`、`audit_core/organizer/__init__.py` 使用懒加载公开 API。 |
| 规则注册与配置化 | **基本成立** | `config/` 中的术语、关系、附注、表头、展示和发行人配置均有版本/schema。 |
| 展示 DTO 工厂 | **成立** | `ResultItemView.from_check()`、`DetailView` 等由 envelope/check 构造；导出端只消费 DTO。 |
| 任务锁定与路径注入 | **部分成立** | `TaskService` 接收任务目录和锁；但服务仍由 `app.py` 的辅助函数按需构造。 |
| 统一应用装配 | **未成立** | 没有 `ApplicationContext`/`ServiceContainer`；`TaskService`、`QueryService`、`ReviewService`、`ExtractionService` 在多个请求分支中分别新建。 |
| 流水线步骤注册 | **未成立** | `DataOrganizer.run()` 固定调用关系、附注、内部附注、同比四个步骤；新增核对器需要修改编排代码。 |
| 配置加载单点 | **部分成立** | 配置分散由多个服务加载；术语加载器通过动态属性钩子注入，不是显式依赖。 |

### 3.3 工厂化不足的具体表现

1. **组合根分裂**
   - `app.py` 有 `_task_service()`、`_processing_service()` 等局部装配函数，每个请求又新建 `QueryService`、`ReviewService`、`ExtractionService`。
   - 结果正确性与可测试性尚可，但运行时对象生命周期、共享配置和一致性缺少统一入口。

2. **默认实现仍是硬编码**
   - `ProcessingService` 虽然可注入，但默认直接导入 `prepare_document`、`GenericExtractionPipeline`、`extract_note_facts`、`DataOrganizerProducer`。
   - 这不算错误，但意味着“可替换”主要存在于测试，生产装配无法通过一个配置对象切换实现。

3. **处理服务承担过多基础设施职责**
   - `ProcessingService` 同时进行流程编排、进度节流、任务落盘、诊断采集、导航投影、提取统计、失败 envelope 构造和兼容字段清理。
   - 这些都是真实需求，但应拆成多个协作者，而不是继续增加单文件条件分支。

4. **核对流水线没有注册表**
   - 当前四类核对由 `DataOrganizer.run()` 固定拼接。新增制度、税务或跨表规则时，需要修改中心编排文件。
   - 不需要立刻引入复杂插件框架；可先引入显式的 `CheckEvaluator` 协议和有序注册表。

5. **展示层存在方向反转**
   - `presentation/extraction_export.py` 直接导入 `application.extraction_service.ExtractionService`。
   - 同时 `application/*` 又依赖 `presentation/*`，形成概念上的双向依赖。应改为导出函数接收 ViewModel/records，或由应用服务组装后调用导出器。

6. **兼容适配器仍在生产读路径**
   - `QueryService` 和 `ReviewService` 直接导入 `LegacyResultAdapter`。
   - 这是为旧任务兼容而保留的合理过渡，但应在命名和构造上明确为“compatibility repository/adapter”，而不是普通业务依赖。

### 3.4 工厂化结论

当前架构已经具备**“模块可组合”的骨架**，但还不是**“统一工厂化装配”的完成态**。

建议的目标不是引入重量级依赖注入框架，而是：

- 增加一个显式 `ApplicationContext`，集中创建并持有服务；
- 保留构造注入和 `ResultProducer`，避免服务定位器/全局容器；
- 把处理流程拆成可组合协作者；
- 将兼容适配器隔离到明确的 compatibility 命名空间；
- 用导入边界测试持续约束依赖方向。

## 4. 功能分区审阅

### 4.1 分区清晰度

| 业务分区 | 当前生产模块 | 输入 | 输出 | 清晰度 |
| --- | --- | --- | --- | ---: |
| 文档预处理/提取器 | `extraction/preparation.py`、`extraction/document.py`、`extraction/navigation.py`、`extractor/*` | 文件路径、页面、表头语法、术语 | `PreparedDocument`、表格、金额单元格、主表事实、待复核项 | 9/10 |
| 附注事实生产 | `extractor/notes.py`、`note_resolution.py`、附注/展示配置 | 页面、主表事实、附注规则 | 附注事实、附注待复核项、链接诊断 | 8/10 |
| 数据组织器 | `facts.py`、`organizer/fact_book.py`、`organizer/pipeline.py` | `FactCollection` | `FactBook`、目录、检查、覆盖、envelope | 8/10 |
| 数字核对器 | `organizer/relations.py`、`organizer/notes.py`、`config/generic_relation_rules.json` | 唯一事实、关系规则 | `CheckResult`、差异、证据、候选决策 | 9/10 |
| 合理性分析器 | `organizer/movement.py` | 同口径相邻年度事实 | 同比检查、异常提示、事实 ID | 9/10 |
| 复核 | `review_service.py`、`ReviewDecision` | 结果 key、人工决定 | 独立复核记录 | 9/10 |
| 查询/展示/导出 | `query_service.py`、`presentation/*`、`web/*` | envelope、任务状态 | ViewModel、JSON、XLSX、页面 | 8/10 |
| 应用编排/任务 | `task_service.py`、`processing_service.py`、`extraction_service.py` | 请求、文件、任务存储 | 任务、处理结果、提取视图 | 6/10 |
| 兼容迁移 | `migration/*`、顶层旧模块 | 旧任务、旧结果字典 | envelope 投影、基线结果 | 6/10 |

### 4.2 仍然存在的职责重合

| 重合点 | 当前表现 | 风险 | 处理建议 |
| --- | --- | --- | --- |
| `app.py` 与 application | Handler 中直接遍历来源、保存任务、构造服务和兼容投影 | 路由文件持续膨胀；应用用例难以脱离 HTTP 复用 | 抽出 HTTP route/controller，`app.py` 只保留进程启动与组合根。 |
| `ProcessingService` 与基础设施 | 处理、进度、落盘、诊断、投影、统计集中在一个类 | 修改任一支撑能力都要触碰主流程；测试替身较多 | 拆出进度上报器、来源诊断记录器、提取产物投影器、任务结果汇总器。 |
| 附注提取与组织语义 | `extractor/notes.py` 已把附注事实链接回主表事实 | 提取层包含部分组织语义，边界略模糊 | 保留现有稳定输出；可把主表↔附注链接的最终选择上收到 organizer。 |
| Organizer 与核对器 | `organizer/pipeline.py` 同时组织和执行四类核对 | 新增核对器需修改中心文件 | 引入 `CheckEvaluator` 有序注册表，但不要让规则实现散落。 |
| Presentation 与 application | `extraction_export.py` 依赖 `ExtractionService` | 层次方向反转，导出难独立复用 | 导出器改接收 ViewModel/记录集合。 |
| 生产与遗留命名 | `audit_core/extraction` 与 `audit_core/extractor` 同时存在，前者还混合遗留/生产基础模块 | 新人容易进错目录；清理时容易误删生产依赖 | 文档持续标注；后续把遗留流水线移入 `legacy/` 或兼容包。 |
| 生产与兼容 | `QueryService`/`ReviewService` 直接依赖 legacy adapter | 兼容逻辑渗透到普通查询服务 | 通过显式 compatibility 接口注入，并集中在任务读取边界。 |

### 4.3 分区结论

功能分区在业务层面是清晰的，**主要问题不是“没有分区”，而是“分区之外还有两个中心枢纽和若干兼容边”**。

- 提取、事实、组织、核对、复核和展示之间的输出契约比较稳定；
- 应用编排层和传输层尚未完全分开；
- 遗留模块退出生产链后没有退出源码主目录；
- 兼容迁移不是单向离线过程，而是仍参与每次旧任务查询。

## 5. 贯穿式程序文件审计

### 5.1 审计结果

| 文件 | 规模 | 横跨职责 | 判断 | 优先级 |
| --- | ---: | --- | --- | --- |
| `app.py` | 492 行 | 启动、端口、静态资源、HTTP 路由、服务装配、旧任务投影、复核保存 | **仍是传输层组合根型枢纽**；业务逻辑已大部分下沉，但路由层仍直接执行业务动作 | P1 |
| `application/processing_service.py` | 549 行 | 文档预处理、主表事实、附注事实、`FactCollection`、组织器、进度、持久化、诊断、提取投影、统计、失败处理 | **仍是业务全流程枢纽**；编排职责合理，但支撑职责过多 | P1 |
| `report_profiles.py` | 108 行 | 公司识别、币种/单位默认值、旧分析器解析 | 生产 + 遗留双用途桥接；生产只需要注册表能力 | P2 |
| `web/main.js` | 397 行 | 前端状态机、页面切换、事件绑定、任务操作、视图协调 | 前端主状态枢纽，业务规则已不在前端；可继续按页面/控制器拆分 | P3 |
| `note_reconciliation.py` | 1029 行 | 旧附注定位、候选、比较、结果字典 | **遗留/基线模块，不是现行贯穿文件**；代码规模大且仍在顶层目录 | P2 |
| `analysis_engine.py` | 156 行 | 旧主表发现和规则 | 遗留/基线模块 | P2 |
| `report_adapters.py` | 360 行 | 旧发行人格式发现、规则适配、同比 | 遗留/基线模块 | P2 |
| `audit_core/extraction/pipeline.py` | 294 行 | 旧文档提取流水线 | 遗留/基线模块，与 `audit_core/extractor/` 并存 | P2 |

### 5.2 判断

- **没有单一程序文件承担全部业务。**
- **但 `app.py` 仍让所有层在同一个入口汇合。** 组合根汇合是必要的，问题在于它同时承担路由控制器和部分用例编排。
- **`processing_service.py` 仍是新生产链的纵向中心。** 纵向编排本身不应消失，但应被拆成“流程协调器 + 可替换协作者”。
- **真正的“全栈遗留文件”是 `note_reconciliation.py` 一类旧模块，不是当前生产主链文件。** 它们已不在生产调用中，但目录上和现行实现并列，增加了认知成本。

## 6. 依赖方向与边界规则

### 6.1 当前导入关系

静态 AST 扫描得到的主要包依赖：

```text
app          -> application, audit_core, migration, presentation
application  -> audit_core, migration, presentation
audit_core   -> audit_core（仅内部依赖；组织器不导入 PDF/OCR）
presentation -> application（仅 extraction_export）, audit_core（view_models）
migration    -> audit_core
```

### 6.2 目标依赖方向

```text
entrypoint / transport
  -> application
       -> audit_core
       -> presentation
       -> compatibility（仅旧任务兼容边界）

presentation
  -> audit_core contracts / ViewModel only
  -> 不依赖 application

audit_core
  -> 不依赖 application / presentation / migration / web / app

migration
  -> 只能被显式兼容入口依赖，不被新任务生产链依赖
```

### 6.3 边界约束建议

应增加基于 AST 的架构测试，至少覆盖：

1. `audit_core/organizer/*` 不得导入 `fitz`、`pymupdf`、`audit_core.extraction.document`、`analysis_engine`；
2. `audit_core/*` 不得导入 `application`、`presentation`、`migration`、`app`；
3. `presentation/*` 不得导入 `application/*`；
4. 新生产链模块不得导入顶层 `analysis_engine`、`report_adapters`、`note_reconciliation`；
5. `app.py` 不得新增核心业务函数或直接计算核对结果；
6. HTTP 路由模块应限制对 `TaskService` 内部结构的读写，只调用应用用例。

现有测试已覆盖部分约束，但 `test_phase2b_architecture.py` 对 `app.py` 主要采用字符串禁用列表，无法阻止新增路由业务分支。后续应改为 AST/import-linter 风格检查。

## 7. 重构优先级

### 7.1 P0：低风险边界修正

1. **移除 `presentation -> application` 依赖**
   - 修改 `presentation/extraction_export.py`，接收 `ExtractionTaskView` 和 records，而不是 `ExtractionService`。
   - 由 `app.py` 或应用 export service 组装依赖后调用导出器。
   - 验收：presentation 层导入检查不再出现 `application.*`。

2. **拆分发行人注册表与旧分析器解析**
   - 将 `report_profiles.py` 中的 profile 加载、公司识别、币种/单位默认值迁入生产明确的位置，例如 `audit_core/profiles/issuer_registry.py`。
   - 将 `analyzer_for_company()`、`note_profile_for_company()` 等遗留解析留在 `migration/legacy_profiles.py`。
   - 验收：`ProcessingService`、`ExportService` 不再依赖含旧分析器导入的注册表模块。

3. **建立生产导入边界测试**
   - 在现有测试中增加 AST 依赖检查。
   - 验收：违反目标依赖方向时测试直接失败。

### 7.2 P1：拆分组合根与处理枢纽

1. **引入统一 `ApplicationContext`**
   - 在 `application/bootstrap.py` 中集中创建 `TaskService`、`ProcessingService`、`QueryService`、`ReviewService`、`ExtractionService`、`ExportService`。
   - `app.py` 只获取 context 并调度 HTTP controller。
   - 不在请求内反复读取术语库和重建服务。

2. **抽出 HTTP 路由层**
   - 建议拆为 `transport/http_router.py`、`transport/task_controller.py`、`transport/export_controller.py`、`transport/static_files.py`。
   - `app.py` 目标控制在约 100～180 行，仅保留 `main()`、服务创建、端口回退和 server 启停。
   - 验收：`app.py` 不再直接遍历任务文件、保存任务、构造业务服务或实现导出分支。

3. **拆分 `ProcessingService`**
   - `ProcessingCoordinator`：只编排“预处理 -> 主表事实 -> 附注事实 -> FactCollection -> Producer -> persist”。
   - `ProgressReporter`：进度节流与任务落盘。
   - `SourceDiagnosticsRecorder`：文件哈希、页方法、计时、导航、organizer 诊断。
   - `ExtractionArtifactProjector`：`attach_generic_extraction()`、`project_extraction_metadata()`。
   - `TaskResultSummarizer`：提取统计、任务终态和警告。
   - 验收：主流程文件不再包含大段字段投影和统计赋值；上述协作者可独立测试。

### 7.3 P2：核对流水线与遗留治理

1. **显式核对器注册**
   - 定义 `CheckEvaluator` 协议，输入 `FactBook`，输出 checks/decisions/gaps。
   - 将关系、附注、附注内部、同比注册为有序 evaluator。
   - 避免新增规则时继续改 `DataOrganizer.run()` 固定拼接逻辑。

2. **遗留模块移出生产命名空间**
   - 将 `analysis_engine.py`、`report_adapters.py`、`note_reconciliation.py` 和 `audit_core/extraction/pipeline.py` 等基线入口移入明确的 `legacy/` 或 `compatibility/` 包，或加不可混淆的模块名。
   - 保留迁移测试，避免直接删除历史对照能力。
   - 验收：目录名能直接区分 production 与 legacy。

3. **兼容适配器接口化**
   - `QueryService`/`ReviewService` 通过显式 `CompatibilityReader` 注入 `LegacyResultAdapter`。
   - 新 envelope 任务不经过任何 legacy 适配代码。

### 7.4 P3：前端与长期维护

1. 按页面/用例拆分 `web/main.js`：任务列表、审核页、提取页、详情/复核事件。
2. 将导出入口统一到 application 层，presentation 只负责格式实现。
3. 把 `overview.md` 更新纳入架构变更验收：新增跨层依赖或新增中心文件时同步更新本文件。

## 8. 当前模块与文件分区

### 8.1 生产/支撑模块

| 路径 | 角色 | 备注 |
| --- | --- | --- |
| `launcher.py` | 普通启动入口 | 检查依赖、准备 OCR、启动服务并打开浏览器 |
| `desktop.py` | 桌面壳 | 启动本地服务并提供桌面控制窗口 |
| `local_server.py` | 本地 HTTP server | 版本化端口记录、端口独占 |
| `app.py` | HTTP 组合根 | 当前仍承担路由与服务装配，是 P1 重构对象 |
| `application/task_service.py` | 任务生命周期 | 创建、读取、保存、关闭/重开、删除、索引/视图 sidecar |
| `application/processing_service.py` | 任务处理编排 | 当前全流程 + 基础设施职责，是 P1 拆分对象 |
| `application/query_service.py` | envelope 查询与 ViewModel | 含旧任务兼容读取 |
| `application/review_service.py` | 人工复核 | 独立 `ReviewDecision` |
| `application/extraction_service.py` | 高级提取视图与确认记录 | 独立 `extraction_reviews` |
| `application/export_service.py` | 审核结果导出 | 组织 ViewModel、详情和 Excel 导出 |
| `application/diagnostic_service.py` | 诊断日志 | 不包含年报全文 |
| `application/view_snapshot.py` | 任务索引/视图缓存 | 稳定 `/view` 快照 |
| `application/bootstrap.py` | **建议新增** | 统一服务装配，当前尚不存在 |

### 8.2 核心领域与规则模块

| 路径 | 角色 |
| --- | --- |
| `audit_core/contracts/document.py` | 文档、表格、金额单元格、提取结果契约 |
| `audit_core/contracts/results.py` | 检查结果、复核、envelope、处理上下文、生产者协议 |
| `audit_core/facts.py` | `AmountFact`、`FactCollection`、候选决策和旧事实投影 |
| `audit_core/extraction/preparation.py` | 统一文档预处理入口 |
| `audit_core/extraction/document.py` | PDF/DOCX 页面与文本读取 |
| `audit_core/extraction/navigation.py` | 目录定位、目标页、OCR 预算 |
| `audit_core/extraction/amounts.py` | 金额、币种、单位识别 |
| `audit_core/extraction/methods.py` | 提取方法标识 |
| `audit_core/extraction/tesseract_setup.py` | OCR 运行准备 |
| `audit_core/extractor/pipeline.py` | 主表通用提取器 |
| `audit_core/extractor/grid.py` | 表格行/列恢复与续表 |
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
| `audit_core/task_diff.py` | 新旧任务对照 |
| `audit_core/units.py` | 单位可换算判断 |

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
| `config/report_profiles.json` | 发行人别名、币种/单位和兼容分析器配置 |
| `config/report_adapter_rules.json` | 遗留格式适配配置 |

### 8.4 兼容、迁移与遗留模块

| 路径 | 状态 |
| --- | --- |
| `migration/legacy_result_adapter.py` | 旧结果字典 -> envelope；当前被 Query/Review 兼容读取使用 |
| `migration/legacy_source_projection.py` | envelope -> 旧任务字段；仅旧接口响应 |
| `migration/legacy_note_fact_producer.py` | 旧附注事实生产；迁移测试使用 |
| `migration/legacy_baseline.py` | 旧分析器与历史基线入口 |
| `analysis_engine.py` | 遗留主表分析器 |
| `report_adapters.py` | 遗留发行人格式适配器 |
| `note_reconciliation.py` | 遗留附注定位、候选和比较 |
| `audit_core/extraction/pipeline.py` | 遗留第一阶段提取流水线 |
| `audit_core/extraction/layout.py` | 部分区域命名仍生产使用，其余按调用点判断 |
| `audit_core/extraction/quality.py` | 遗留/辅助能力，需按调用关系继续归类 |
| `audit_core/extraction/structure.py` | 遗留结构识别 |
| `audit_core/extraction/semantics.py` | 遗留语义匹配 |
| `audit_core/extraction/models.py` | 遗留表格模型，迁移代码仍使用 |
| `audit_core/extraction/tables.py` | 遗留表格转换 |
| `audit_core/extraction/note_tree.py` | 遗留附注树，迁移代码仍使用 |
| `audit_core/extraction/regions.py` | 遗留附注页面区域 |
| `audit_core/extraction/relations.py` | 遗留关系规则 |
| `audit_core/reconciliation/` | 旧结果兼容模型/投影 |
| `audit_core/candidate_search.py` | 遗留附注候选选择 |
| `audit_core/reference_binding.py` | 遗留引用绑定 |

说明：过时的 `LEGACY` 标签不能只看目录名，应以生产 import 关系为准。例如 `audit_core/extraction/layout.py` 和 `note_resolution.py` 仍有生产调用点，不能整体按“遗留包”删除。

## 9. 主要 API 与消费边界

### 9.1 稳定新接口

| 方法/路径 | 用途 |
| --- | --- |
| `GET /api/tasks` | 任务摘要列表 |
| `GET /api/tasks/{id}/view` | 审核任务稳定 ViewModel |
| `GET /api/tasks/{id}/view/results` | 稳定筛选/编号结果列表 |
| `GET /api/tasks/{id}/view/coverage` | 覆盖状态 |
| `GET /api/tasks/{id}/view/reviews` | 独立复核决定 |
| `GET /api/tasks/{id}/view/results/{key}` | 结果详情 |
| `GET /api/tasks/{id}/view/extractions` | 高级提取视图 |
| `POST /api/tasks` | 上传并创建任务，默认 `reconciliation` |
| `POST /api/tasks/{id}/results/{key}/review` | 保存复核决定 |
| `POST /api/tasks/{id}/extractions/{record}/confirm` | 保存提取确认 |
| `GET /api/tasks/{id}/export` | XLSX/JSON 导出 |

### 9.2 兼容接口

| 方法/路径 | 状态 |
| --- | --- |
| `GET /api/tasks/{id}` | 由当前 envelope 请求时投影为旧字段，不回写任务 |
| `GET /api/tasks/{id}/extractions` | 旧提取记录入口，仍供部分页面兼容使用 |
| `GET /api/tasks/{id}/note-tree` | 旧附注树导出；依赖旧字段存在性 |
| `GET /api/tasks/{id}/comparison` | 新旧任务对照，依赖 legacy projection |

### 9.3 消费规则

1. 新前端优先使用 `/view` 系列，不读取完整旧任务 JSON。
2. GUI/API/Excel 的最终消费对象是 ViewModel。
3. 事实、候选决策和核对结果以 canonical `result_envelope` 与独立 review 字段为准；通用表格几何、提取记录和诊断可作为受限证据字段保留，但不写入旧 `catalog`、`results`、`reconciliation_result`。
4. 旧 `/api/tasks/{id}` 的兼容字段只在请求时生成，不能反向成为业务输入。

## 10. 验证与维护

### 10.1 当前验证命令

```powershell
python -m unittest discover -s tests -q
python -m compileall -q app.py audit_core application migration presentation tests
for file in web/*.js web/renderers/*.js; do node --input-type=module --check < "$file"; done
git diff --check
```

最近一次审阅运行（2026-11-30）：`155` 项测试全部通过（`332.855s`）；`compileall`、前端 ES module 语法检查和 `git diff --check` 均通过。

按模块快速验证：

```powershell
python -m unittest tests.test_phase2b_architecture -v
python -m unittest tests.test_phase1_organizer -v
python -m unittest tests.test_phase3_notes -v
python -m unittest tests.test_generic_extraction -v
```

### 10.2 文档维护规则

1. **本文件描述当前代码，不承担阶段历史记录。** 新阶段的设计和验收写入对应方案文档。
2. 新增/移动模块时同步更新第 8 节文件分区和第 6 节依赖方向。
3. 新增跨层依赖、中心编排文件或兼容入口时，必须同步加入第 7 节重构状态。
4. 只有通过边界测试和回归测试后，才可把模块从“兼容/遗留”移动到“生产”。

## 11. 一句话结论

当前项目已经完成从“单文件式程序”到“契约驱动模块化流水线”的主要转变，功能分区总体清晰；但 `app.py` 与 `application/processing_service.py` 仍是横跨全链的两个枢纽，遗留分析器仍与生产代码同目录并存。下一阶段应优先做**组合根收口、处理服务拆分、展示依赖反向修正和遗留代码隔离**，而不是继续增加新的抽象层。
