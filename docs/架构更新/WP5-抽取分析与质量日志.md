# WP5：抽取分析与质量日志

- 文档日期：2026-12-02
- 工作包类型：抽取与分析质量可观测性
- 工作量：中
- 前置工作包：`WP4-处理编排阶段拆分.md`
- 后续工作包：`WP6-组合根收口与最终验收.md`
- 总索引：`docs/勾稽关系审计工具架构更新分阶段实施方案.md`

## 1. 工作包目标

在已稳定的一等日志子系统和阶段化处理链上，接入抽取、OCR、分析和质量汇总事件。完成
本工作包后，日志能够回答：

- 文档如何读取，哪些页使用了 OCR；
- OCR 为什么要执行，批次执行和接受情况如何；
- 恢复了多少表格、金额单元格和事实；
- 生成了多少检查项、结论分布如何；
- 主要质量缺口和人工复核工作量是多少。

本工作包只记录过程和质量摘要，不把完整事实、检查或正文复制进日志。

## 2. 起点与终点

| 项目 | 起点 | 终点 |
| --- | --- | --- |
| 抽取日志 | 只有处理阶段耗时和结果指标 | 页面方法、OCR 目标/批次、表格和事实汇总事件 |
| OCR 日志 | 主要依赖 diagnostics | 目标规划、执行、接受、失败和新增数字可追踪 |
| 分析日志 | 只有最终结果和诊断产物 | 检查分组、覆盖率、结论分布和 `analysis.summary` |
| 诊断下载 | 从多个结果产物重新统计 | 优先使用日志索引和质量快照 |
| 逐页日志 | 无统一策略 | debug 级、按组件采样、默认不输出 |
| 敏感数据 | 分散在结果诊断中 | 日志白名单和脱敏规则明确 |

## 3. 影响范围

主要文件：

- `audit_core/extractor/pipeline.py`；
- `audit_core/extraction/preparation.py`；
- `audit_core/extraction/ocr_tasks.py`；
- `audit_core/extraction/ocr_executor.py`；
- `audit_core/extraction/evidence.py`；
- `audit_core/organizer/pipeline.py`；
- `audit_core/organizer/relations.py`；
- `audit_core/organizer/notes.py`；
- `audit_core/organizer/movement.py`；
- `application/processing/` 中的阶段组件；
- `application/diagnostic_service.py`；
- 抽取、OCR、组织器和诊断测试。

本工作包不重新设计日志核心，不改变抽取和分析规则。

## 4. 开发任务

### 4.1 注入日志端口

1. 将 `LogEmitter` 作为可选注入依赖传给抽取器、OCR 执行器和分析阶段。
2. 默认未注入时使用空记录器，保持现有构造和测试兼容。
3. 业务模块只依赖日志契约，不导入具体文件 sink。
4. 阶段上下文携带运行、文件、页、组件和处理阶段。

### 4.2 抽取与 OCR 事件

1. 接入：
   - `extraction.document_opened`；
   - `extraction.ocr_target_planned`；
   - `extraction.ocr_batch_finished`；
   - `extraction.table_detected`；
   - `extraction.amount_cells_summarized`；
   - `extraction.facts_summarized`。
2. 记录页数、页面方法、OCR 目标类型、优先级、批次耗时、接受数、失败数和新增数字。
3. 记录候选区域接收/拒绝原因时只写稳定原因码和数量，不写页面正文。
4. 逐页细粒度事件只允许 debug，并受采样配置控制。

### 4.3 分析事件和质量快照

1. 接入：
   - `analysis.check_group_completed`；
   - `analysis.coverage_computed`；
   - `analysis.summary`。
2. `analysis.summary` 包含：
   - 页数、可读页、OCR 页、未读页；
   - 表格数、金额单元格、绑定和 pending；
   - 主表事实、附注事实；
   - 检查总数和类型；
   - 一致、不一致、待复核和无法执行数量；
   - 绑定率、覆盖率、缺期间/口径/单位、来源冲突、关系缺口和附注链接缺口；
   - 人工待复核数量。
3. 质量快照只聚合已有结果，不重新判断检查是否合理。
4. 与 `checks.csv`、envelope 和批次指标保持一致。

### 4.4 诊断兼容

1. `diagnostic_service` 优先读取日志索引和 `analysis.summary`。
2. canonical envelope 继续提供详细事实和检查。
3. 日志缺失或损坏时回退到现有诊断数据。
4. 保持 `/diagnostics` 路径、文本格式和 `diagnostics.json` 兼容。

## 5. 日志量和隐私限制

- 默认 info 只记录阶段、批次和汇总。
- 不记录每个金额单元格、事实和检查项。
- 不记录完整 OCR 文本、页面正文和完整证据。
- 页面事件最多记录页序、方法、状态和数量。
- 单个事件和队列有容量上限。
- 日志采样和 debug 开关不能改变业务结果。

## 6. 禁止事项

- 不在日志模块中计算检查结论；
- 不把日志作为唯一业务结果来源；
- 不让分析器导入文件 sink；
- 不改变 OCR 目标选择规则；
- 不改变检查规则和验收指标；
- 不为了“完整日志”复制全部 envelope。

## 7. 测试要求

### 7.1 单元测试

- 未注入 emitter 时抽取和分析行为与以前一致；
- 注入内存 emitter 时能得到抽取和 OCR 汇总事件；
- OCR 目标、批次和结果 ID 映射一致；
- 表格、金额单元格和事实数量与抽取结果一致；
- 检查分组和结论分布与 envelope 一致；
- 敏感字段不出现在事件；
- debug 关闭时无逐页事件；
- `analysis.summary` 可从 checks/facts 重新核对数值。

### 7.2 集成测试

- 文本 PDF 不记录不存在的 OCR 批次；
- 含 OCR 年报记录目标规划和批次结果；
- 主表、附注和 pending 数量与批次指标一致；
- 诊断接口从质量快照得到相同检查统计；
- 日志 sink 失败不影响抽取和分析；
- 大批次日志量保持有界。

### 7.3 真实运行验收

至少执行：

- 一个无 OCR 年报；
- 一个含 OCR 年报；
- 一个附注较多文件；
- 一个包含关系缺口或待复核项的文件。

必须确认：

- 事实数、检查数、绑定率和附注链接缺口与 canonical 结果一致；
- OCR 页数、尝试页数和接受页数可追踪；
- 日志可回答主要质量指标；
- 日志不包含正文；
- 诊断下载正常。

## 8. 验收门

WP5 完成条件：

1. 抽取器和分析器通过注入端口记录事件；
2. 不注入时业务行为不变；
3. OCR、表格、事实和检查统计可查询；
4. `analysis.summary` 与 canonical 结果一致；
5. 逐页日志默认关闭且可采样；
6. 敏感数据检查通过；
7. 单元、集成、回归、公共 API、编译和差异检查通过；
8. 真实文件验收通过；
9. 诊断兼容；
10. 日志量不超过约定上限。

## 9. 交付物

- 抽取与 OCR 汇总事件；
- 分析分组与质量快照；
- 可选 emitter 注入；
- debug 采样策略；
- 诊断投影兼容；
- 单元与集成测试；
- 真实日志和诊断样例；
- 质量指标说明文档。

## 10. 提交策略

建议提交：

1. `feat: 注入抽取和OCR日志端口`；
2. `feat: 增加OCR批次与表格事实汇总事件`；
3. `feat: 增加分析质量快照`；
4. `feat: 诊断接口使用日志索引和质量快照`；
5. `test/docs: 完成抽取分析日志闭环验收`。

## 11. 回滚与兼容

- 可通过空 emitter 关闭抽取和分析日志；
- 保留 canonical envelope 和旧 diagnostics.json；
- 诊断回退路径必须始终可用；
- 回滚 WP5 后 WP2-WP4 的批次、Web 和阶段日志仍正常；
- 日志回滚不影响任何检查结果。

## 12. 完成记录

- 完成日期：2026-12-02；代码提交 `c95cd73`，回滚点 `ba4136f`。
- 验证：`python -m unittest discover -s tests -q` 188 项通过；Python 编译、`node --check web/main.js`、`git diff --check` 通过。
- 真实运行目录：`产出/验收/wp5-text`、`wp5-ocr-final`、`wp5-validated`。最后一个目录的 `logs/events.jsonl` 包含 `extraction.document_opened`、`extraction.ocr_target_planned`、`extraction.ocr_batch_finished`、表格/金额单元格/事实摘要、检查分组、覆盖及 `analysis.summary`。
- 新华保险 2024 样本的 `analysis.summary` 与 `audit_result.json` 批次指标一致：事实 62、检查 8、绑定率 0.007796、通用 pending 7891、附注 pending 191、附注链接缺口 24；OCR 目标 6、批次 2、执行 3、失败 3。
- 该样本事件文件 56 条、约 31 KB；默认 info 下逐页 debug 事件为 0。事件数据仅接受字段白名单和标量，测试确认文档正文没有进入日志。
- Web 诊断在日志可用时增加质量快照，日志缺失时仍使用原有 envelope 与诊断字段。未注入 emitter 时抽取和分析保持原行为。
