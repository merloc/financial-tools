# WP2：最小日志系统与批次接入

- 文档日期：2026-12-02
- 工作包类型：一等日志子系统与第一批真实使用方
- 工作量：大
- 前置工作包：`WP1-批次内存与导出闭环.md`
- 后续工作包：`WP3-Web任务日志与诊断兼容.md`
- 总索引：`docs/勾稽关系审计工具架构更新分阶段实施方案.md`
- 完整目标态参考：`docs/勾稽关系审计工具日志系统方案.md`

## 1. 工作包目标

建立最小但完整的一等 `observability/` 日志子系统，并接入批次运行。完成本工作包后，
日志不再只是批次结束后的一份自由文本摘要，而是从运行开始持续写出、带上下文、可查
异常、阶段、耗时、资源和文件指标的结构化日志。

本工作包必须交付真实使用方，不允许只增加一组没有调用方的日志类。

## 2. 起点与终点

| 项目 | 起点 | 终点 |
| --- | --- | --- |
| 日志模块 | 分散在 batch、app、diagnostics 和 print | 顶层 `observability/` 最小模块 |
| 日志创建时间 | 批次结束后 | inventory 前创建并立即写 `run.started` |
| 错误 | 控制台 traceback，SIGKILL 无记录 | errors.jsonl 含错误码、位置、堆栈和上下文 |
| 阶段 | 只有控制台进度 | run/file/stage 事件持续追加 |
| 资源 | 无 | RSS、内存、磁盘、OCR 进程和日志队列指标 |
| batch.log | 单独自由文本生成 | 由同一日志会话兼容生成 |

## 3. 影响范围

新增：

- `observability/contracts.py`；
- `observability/session.py`；
- `observability/sinks.py`；
- `observability/factory.py`；
- `observability/resource.py`；
- 对应测试文件。

接入：

- `application/runtime_factory.py`；
- `application/batch_service.py`；
- `tools/batch_eval.py`；
- `launcher.py` 中必要的进程级故障处理；
- 批量验收文档和运行排障说明。

本工作包不接入 Web 任务诊断、抽取器、分析器和展示导出。它们分别由 WP3 和 WP5 完成。

## 4. 开发任务

### 4.1 事件与上下文契约

1. 定义事件 schema v1：时间、级别、事件类型、消息、上下文、耗时、错误和结构化数据。
2. 定义上下文字段：服务、运行、任务、文件、相对路径、页、组件、阶段和版本。
3. 定义 `LogEmitter` 的有限语义：一般事件、阶段开始/结束、错误、指标和阶段摘要。
4. 禁止事件携带完整业务对象和年报正文。

### 4.2 日志会话与接收器

1. 实现 `LogSession`：根上下文、子记录器、flush、close、丢弃和写入状态。
2. 实现最小 sink：
   - JSONL 事件；
   - 人类可读文本；
   - 错误 JSONL；
   - 指标 JSONL；
   - 内存；
   - 空；
   - 复合。
3. 复合 sink 必须隔离单 sink 失败，不能让一个输出失败阻断全部日志。
4. 使用有界异步队列保护 OCR 和抽取热路径；队列满时计数，不无限增长。

### 4.3 工厂

1. `LoggingFactory` 根据运行模式、输出目录和配置创建完整日志栈。
2. 工厂不在模块导入时创建文件，不使用全局可变单例。
3. 单元测试可替换为内存 sink。
4. 日志目录不可写时返回明确初始化状态，批次主流程继续运行。

### 4.4 批次接入

1. `BatchService` 在 inventory 前创建会话。
2. 记录运行、文件、阶段和结束事件。
3. 阶段至少覆盖：
   - inventory；
   - runtime assemble；
   - processing；
   - acceptance；
   - artifact write；
   - report export。
4. 文件完成事件记录状态、耗时、事实数、检查数和错误码。
5. `batch.log` 从事件摘要生成，保持现有路径和基本内容兼容。

### 4.5 异常和资源

1. 捕获普通异常并写入 errors.jsonl，包含模块、文件、函数、行号和堆栈。
2. 将 `traceback.print_exc()` 改为统一错误事件，同时保留开发控制台提示。
3. 启用 `faulthandler` 写进程级故障文件。
4. 周期记录 RSS、可用内存、磁盘、活动 Tesseract 进程、日志队列和丢弃数。
5. `SIGKILL` 无法捕获，但必须保留上次已刷新阶段和资源趋势。

## 5. 禁止事项

- 不导入 application、audit_core、presentation 或 web 到 `observability`；
- 不实现插件注册中心、远端 sink、动态配置平台或通用事件总线；
- 不记录逐页、逐事实、逐金额单元格或逐检查项事件；
- 不让业务组件直接打开日志文件；
- 不让日志失败改变批次状态或验收结果；
- 不在本工作包接入 Web 诊断接口。

## 6. 测试要求

### 6.1 单元测试

- 事件必填字段和 schema 版本；
- 上下文父级派生；
- 级别与事件类型过滤；
- 脱敏和白名单；
- 复合 sink 故障隔离；
- 有界队列丢弃计数与关闭刷新；
- 工厂无导入副作用；
- 内存 sink 可观测所有事件；
- 资源采样；
- 堆栈中的模块、文件和行号。

### 6.2 集成测试

- inventory 阶段结束后日志文件已经存在；
- 单文件完成事件包含运行、文件和指标上下文；
- 普通异常写入 errors.jsonl；
- 日志目录只读时抽取和验收结果不变；
- 批次 resume 复用完成文件；
- `batch.log` 与结构化事件状态一致。

### 6.3 真实运行验收

至少执行：

- 一个无 OCR 文本年报；
- 一个含 OCR 的年报；
- 一个故意失败或不可支持文件；
- 一次批次中断或模拟异常退出。

检查：

- 日志在运行开始后立即产生；
- OCR 文件阶段和耗时可追踪；
- 失败文件有上下文和堆栈；
- 日志目录包含事件、文本、错误和指标文件；
- 日志中无完整正文；
- 现有报告和验收结果不受影响。

## 7. 验收门

WP2 完成条件：

1. 最小日志契约、会话、sink 和工厂全部实现；
2. `observability` 不依赖业务模块；
3. 批次是实际调用方；
4. 运行开始即写日志，异常可查；
5. 资源和阶段指标可读；
6. 日志故障不影响业务结果；
7. 单元、集成、架构、公共 API、编译和差异检查通过；
8. 真实冒烟通过并保存日志目录；
9. `batch.log` 兼容；
10. 没有孤立日志 API 或未接入实现。

## 8. 交付物

- 最小 `observability/` 模块；
- 批次结构化日志；
- 错误日志和资源指标；
- 兼容 batch.log；
- 单元和集成测试；
- 真实运行日志目录；
- 运行排障说明更新。

## 9. 提交策略

建议提交：

1. `feat: 增加日志事件与上下文契约`；
2. `feat: 增加日志会话和最小 sink`；
3. `feat: 增加日志工厂和资源探针`；
4. `feat: 接入批次运行与异常日志`；
5. `test/docs: 完成批次日志闭环验收`。

本工作包合并前不得进入 WP3。

## 10. 回滚与兼容

- 可通过空 sink 或禁用文件 sink 关闭日志输出，业务继续运行；
- 保留原 `batch.log` 路径；
- 日志新增文件不覆盖既有诊断和 summary；
- 如回滚，只移除日志接入，不影响 canonical 结果和报告。

## 11. 完成记录

- 完成日期：2026-12-02。
- 主要代码提交：`3e43014`；回滚点：前一提交（`git revert 3e43014` 可仅撤销 WP2 代码）。
- 测试：`python -m unittest discover -s tests -q`，182 项通过；`python -m compileall -q observability application tools launcher.py`、`node --check web/main.js`、`git diff --check` 通过。
- 真实运行目录：`产出/验收/wp2-text`（中国太平 2025 年报，文本 PDF）、`产出/验收/wp2-ocr`（从该年报页生成的图像 PDF）、`产出/验收/wp2-failure`（不支持格式）、`产出/验收/wp2-exception`（缺失输入导致 inventory 异常）。
- 日志产物：各目录的 `logs/events.jsonl`、`runtime.log`、`errors.jsonl`、`metrics.jsonl`、`batch.log` 和 `process_fault.log`。文本样本事件 52 条、资源样本 36 条，OCR 样本事件 18 条、资源样本 2 条；异常演练的 `errors.jsonl` 有 2 条带位置和堆栈的记录。
- 文本样本资源采样的峰值 RSS 约 2.31 GB；各阶段耗时见对应 `events.jsonl` 中 `stage.finished.duration_seconds`。实际 RSS 指标在本次运行后改为读取当前进程 RSS，后续样本以新口径为准。
- 已知范围：WP2 仅接入批次日志。Web 诊断、抽取/分析质量事件分别由 WP3、WP5 接入；`SIGKILL` 不可捕获，只能保留此前已写出的日志。
