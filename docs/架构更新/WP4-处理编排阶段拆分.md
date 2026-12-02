# WP4：处理编排阶段拆分

- 文档日期：2026-12-02
- 工作包类型：业务编排重构
- 工作量：大
- 前置工作包：`WP3-Web任务日志与诊断兼容.md`
- 后续工作包：`WP5-抽取分析与质量日志.md`
- 总索引：`docs/勾稽关系审计工具架构更新分阶段实施方案.md`

## 1. 工作包目标

将当前同时承担文档读取、事实生产、附注、事实集合、组织器、进度、持久化、诊断和统计
的 `ProcessingService` 收敛为业务协调器，使抽取、事实组装、分析和持久化成为可独立
测试的阶段。

本工作包是行为保持型重构：相同输入必须产生相同的 canonical 结果、任务状态、错误语义
和报告。不得借拆分改变业务规则。

## 2. 起点与终点

| 项目 | 起点 | 终点 |
| --- | --- | --- |
| ProcessingService | 多阶段、副作用和记录逻辑集中 | 短协调器，按阶段调用 |
| 文档与主表事实 | 混在服务主流程中 | 独立抽取阶段 |
| 附注事实与 FactCollection | 混在主流程中 | 独立事实组装阶段 |
| 分析 | 直接调用组织器并处理结果 | 独立分析阶段 |
| 持久化 | 主服务直接保存和写侧缓存 | 独立结果持久化组件 |
| 进度与日志 | 混在业务处理中 | 独立进度和阶段记录组件 |
| 外部入口 | `ProcessingService.process()` | 保持兼容委托入口，内部使用协调器 |

## 3. 目标结构

建议目录结构：

```text
application/processing/
  coordinator.py
  extraction_stage.py
  note_stage.py
  analysis_stage.py
  persistence.py
  progress.py
```

路径可按实现情况调整，但职责必须分离。协调器只负责阶段顺序、上下文、错误隔离和最终
返回，不负责表格规则、勾稽规则、文件格式和具体 I/O 细节。

## 4. 影响范围

主要文件：

- `application/processing_service.py`；
- `application/runtime_factory.py`；
- `app.py` 中的处理入口；
- `application/task_service.py` 中与结果持久化交互的部分；
- `audit_core/organizer/producer.py` 的调用方；
- 处理、任务、日志和公共 API 相关测试。

不修改：

- `GenericExtractionPipeline` 内部抽取算法；
- `DataOrganizer` 内部检查规则；
- `UnifiedResultEnvelope` 字段；
- 公共 API 签名和报告格式。

## 5. 开发任务

### 5.1 建立协调器

1. 定义一次处理所需的阶段依赖和上下文。
2. 按固定顺序协调抽取、附注事实、分析、持久化和进度记录。
3. 保留单文件失败隔离、超时、取消和最终状态语义。
4. 协调器只依赖阶段抽象或具体阶段组件，不直接处理底层规则。

### 5.2 抽取阶段

1. 封装文档读取、OCR/准备、主表事实和章节输出。
2. 输出页面、表格、金额单元格、事实、pending 和抽取诊断。
3. 继续使用现有 `extract_document` 和 `GenericExtractionPipeline`。
4. 不把 OCR 执行细节带进协调器。

### 5.3 事实组装阶段

1. 封装附注事实生产。
2. 组装主表事实、附注事实、pending 和 `FactCollection`。
3. 保留现有附注规则、单位和口径语义。
4. 不生成最终勾稽结论。

### 5.4 分析阶段

1. 调用 `DataOrganizerProducer` 或等价稳定入口。
2. 返回 `UnifiedResultEnvelope`。
3. 不重复计算检查数量或结论分布。
4. 保留现有规则路径和版本哈希。

### 5.5 持久化阶段

1. 保存 canonical envelope 和复核状态。
2. 保存诊断、视图侧缓存和必要产物。
3. 使用原子写入，明确失败时的任务状态。
4. 协调器不直接拼接 JSON 或决定文件布局。

### 5.6 进度与阶段记录

1. 封装任务进度更新。
2. 使用 WP2/WP3 的 `LogEmitter` 发出阶段开始和结束。
3. 记录阶段耗时、页数、OCR、事实和错误码。
4. 不修改业务结果，只记录和更新用户可见进度。

### 5.7 兼容入口

1. 保留 `ProcessingService` 的现有调用方式。
2. 其 `process()` 委托给协调器，避免 Web 和测试一次性切换。
3. 确认外部没有依赖已拆出的内部私有细节后，再移除重复实现。

## 6. 禁止事项

- 不改变抽取、附注、组织器和检查规则；
- 不改变 envelope 结构、任务状态、错误文案和进度语义；
- 不创建通用插件注册中心；
- 不为每个小函数建立抽象类；
- 不在本工作包接入新的抽取或分析事件；
- 不修改导出格式。

## 7. 测试要求

### 7.1 单元测试

- 协调器按正确顺序调用 fake 阶段；
- 抽取失败时后续阶段不执行；
- 事实组装失败时任务正确失败；
- 分析失败和持久化失败状态不同且可诊断；
- 进度与阶段事件顺序正确；
- 兼容 ProcessingService 与协调器返回相同结果。

### 7.2 回归测试

- 通用抽取测试；
- 附注事实测试；
- FactBook 和 candidate decision 测试；
- 主表关系、附注关系、内部加总和同比测试；
- 复核、查询、导出和批次测试；
- 相同输入的 canonical result fingerprint 保持不变。

### 7.3 真实运行验收

至少执行：

- 无 OCR 文本年报；
- 含 OCR 年报；
- 附注正常匹配文件；
- 包含 pending 或附注链接缺口的文件；
- 一个失败或不可支持文件。

必须确认：

- 文件状态一致；
- 事实数、检查数、绑定率和附注链接缺口一致；
- canonical envelope 可加载；
- Web 视图和导出正常；
- 错误隔离和进度无退化。

## 8. 验收门

WP4 完成条件：

1. 协调器成为明确业务主线；
2. 抽取、事实组装、分析、持久化和进度职责分离；
3. ProcessingService 兼容入口可用；
4. 相同输入的 canonical 结果一致；
5. 任务状态、错误和进度语义一致；
6. 单元、回归、集成、公共 API、编译和差异检查通过；
7. 真实文件验收通过；
8. 没有遗留重复流程或半拆分分支；
9. 架构文档更新。

## 9. 交付物

- 阶段化处理协调器；
- 独立抽取、事实、分析、持久化和进度组件；
- ProcessingService 兼容入口；
- 单元和回归测试；
- 真实文件验收目录；
- 更新后的 processing 架构说明。

## 10. 提交策略

建议提交：

1. `test: 冻结处理链行为和canonical结果`；
2. `refactor: 增加处理协调器和阶段契约`；
3. `refactor: 拆出抽取与事实组装阶段`；
4. `refactor: 拆出分析与持久化阶段`；
5. `refactor: 保留ProcessingService兼容入口`；
6. `docs/test: 完成处理编排验收`。

每个中间提交必须保持全部已有测试通过。兼容入口在最终验收前不得删除。

## 11. 回滚与兼容

- 保留旧 `ProcessingService.process()` 入口；
- 协调器失败时可切回兼容实现；
- 持久化路径和 envelope 不改变；
- 任务存储不需要迁移；
- 回滚不得删除已生成结果和日志。

## 12. 完成记录

- 完成日期：2026-12-02；代码提交 `2eb0d00`，回滚点 `d7bfb2e`。
- 组件位于 `application/processing/`：`coordinator.py`、`extraction_stage.py`、`note_stage.py`、`analysis_stage.py`、`persistence.py`、`progress.py`。`ProcessingService.process()` 保留原调用方式并委托协调器。
- 验证：`python -m unittest discover -s tests -q` 187 项通过；Python 编译、`node --check web/main.js`、`git diff --check` 通过。阶段顺序和抽取失败隔离由 `tests/test_processing_stages.py` 覆盖。
- 真实产物：`产出/验收/wp4-text`、`wp4-ocr`、`wp4-notes`；分别对照 `wp2-text`、`wp2-ocr` 和 WP1 全量运行 `20261202-wp1-full`。三组文件状态与 canonical 指纹一致。
- 附注样本新华保险 2024：重构前后事实数 `62/62`、检查数 `8/8`、绑定率 `0.007796/0.007796`、附注链接缺口 `24/24`；指纹同为 `ec1f200f325daf136aa5043e052c651d35f5ad5e480291ce2e661b44db1f24b9`。
- Web 任务、诊断和导出回归保持通过；失败文件的状态、错误与进度语义由现有批次/任务测试和新增阶段测试覆盖。
