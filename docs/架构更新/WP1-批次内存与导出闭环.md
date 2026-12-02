# WP1：批次内存与导出闭环

- 文档日期：2026-12-02
- 工作包类型：P0 运行风险修复
- 工作量：大
- 前置工作包：无
- 后续工作包：`WP2-最小日志系统与批次接入.md`
- 总索引：`docs/勾稽关系审计工具架构更新分阶段实施方案.md`
- 总路线：`docs/勾稽关系审计工具架构更新总路线.md`

## 1. 工作包目标

消除批次后处理阶段重复构造完整 facts、checks、pending 和完整 JSON 字符串导致的内存
峰值，确保 19 文件、4854 页全量批次能够完成汇总、导出和重新加载，且不因报告聚合
被系统 OOM 杀死。

完成后必须同时具备：

- 默认 batch summary 轻量、可快速读取；
- 完整明细仍然可以按文件和显式请求获得；
- `audit_result.json` 可被 `load_reconciliation_result()` 正常加载；
- XLSX、Markdown、file_results、验收和基线对比语义不变；
- 五个公共 API 入口不变。

## 2. 起点与终点

| 项目 | 起点 | 终点 |
| --- | --- | --- |
| batch summary | 内嵌完整 facts/checks/pending，内存和体积随明细增长 | 默认只含运行、文件、失败、验收、对比和产物索引 |
| audit result | `result.to_dict()` 后整体 JSON 序列化 | 逐文件或分段落流式写出，可兼容加载 |
| 完整明细 | 混在汇总和逐文件 CSV 中 | 保留逐文件 CSV，并支持显式 full-details/NDJSON |
| 全量批次 | 曾两次退出码 137 | 完成并生成全部正式报告 |
| 现有行为 | 报告字段和验收不统一 | 指标定义、验收和报告字段保持兼容 |

## 3. 影响范围

主要文件：

- `application/batch_service.py`；
- `presentation/batch_export.py`；
- `presentation/batch_view.py`；
- `application/evaluation_metrics.py`；
- `application/audit_api.py` 的内部导出路径；
- `tools/batch_eval.py`；
- `tests/test_batch_evaluation.py`；
- `tests/test_public_audit_api_contract.py`；
- `docs/批量抽取验收工具方案.md`。

允许新增用于流式写出或轻量聚合的内部辅助模块，但不得引入通用基础设施框架。

不涉及：

- 抽取、OCR、表格和事实算法；
- 检查规则；
- canonical envelope 字段；
- 日志系统；
- ProcessingService 拆分；
- 公共 API 参数和签名。

## 4. 开发任务

### 4.1 基线冻结

1. 记录当前 19 文件运行的版本、规则哈希和指标。
2. 记录所有单文件 summary、task、diagnostics、facts、checks、pending 的体积。
3. 记录批次耗时、峰值 RSS、退出状态和报告大小。
4. 明确当前公共 API 签名和导出产物字段。
5. 保存单文件冒烟结果，作为后续快速回归。

### 4.2 轻量 batch summary

1. 默认 JSON 汇总只保留：
   - 运行 ID、状态、版本、开始/结束时间和耗时；
   - 运行指标；
   - 每文件状态、耗时、指标、验收和产物索引；
   - failures、warnings、acceptance 和 comparison；
   - manifest、artifact index 和明细模式。
2. 默认不内嵌完整 facts、checks、pending。
3. 增加明确字段区分 `summary` 和 `full` 明细模式，避免消费者误判。
4. 保持 XLSX 工作表名称和核心字段兼容；完整 check 表不得删除。
5. 完整明细通过现有逐文件 CSV 和显式 full-details 请求提供。

### 4.3 流式 audit result

1. 不先构造完整 `result.to_dict()` 再由 `json.dumps` 生成大字符串。
2. 按运行头、逐文件、运行指标、验收、comparison 和产物索引分段写出。
3. 采用临时文件加原子替换，失败时不覆盖上一份有效结果。
4. 保持 `load_reconciliation_result()` 的目录、`audit_result.json` 和 manifest 回退语义。

### 4.4 汇总增量聚合

1. 运行指标直接使用 `MetricEvaluator` 结果。
2. 文件汇总读取 `ReconciliationFileResult.metrics`，不再为汇总重新复制全部事实。
3. 报告产物索引从逐文件 artifacts 构建。
4. 只有显式 full-details 或 XLSX check 表需要遍历完整检查数据。

### 4.5 兼容导出

1. JSON、CSV、XLSX、Markdown 均生成成功。
2. `file_results.json/csv` 字段和指标语义保持。
3. 完整明细可以从 artifact 目录定位。
4. 更新文档，说明轻量汇总和完整明细的区别。

## 5. 禁止事项

- 不通过删除检查、事实、验收或 CSV 来降低体积；
- 不把完整明细移出报告却不提供访问路径；
- 不修改指标公式和验收阈值；
- 不改变 canonical envelope；
- 不在本工作包中接入日志或拆分 ProcessingService；
- 不改变五个公共 API 的签名。

## 6. 测试要求

### 6.1 单元测试

- 默认 batch summary 不含完整 facts/checks/pending；
- summary 明确标注明细模式；
- artifact 索引覆盖所有逐文件产物；
- full-details 请求能输出完整明细；
- 流式 `audit_result.json` 能完整加载；
- 运行指标、文件指标、验收和 comparison 与旧实现一致；
- XLSX 工作表名称和关键字段保持兼容。

### 6.2 集成测试

- 单文件和目录批次均能导出四种格式；
- 导出中途失败不留下半写正式文件；
- 缺少可选 facts/pending 产物时报告仍能识别文件状态；
- resume 能从流式结果和 summary 复用完成文件；
- 重载后的 comparison 和 acceptance 不丢失。

### 6.3 真实运行验收

```text
输入：19 个年报，4854 页
模式：reconciliation
验收 profile：report
```

必须满足：

- 19/19 done，failed_files=0；
- 进程无退出码 137，无 OOM；
- batch_summary.json/xlsx/md 全部生成；
- file_results.json 为 19 条完整记录；
- 事实数、检查数、绑定率、附注链接缺口与基线一致；
- 记录峰值 RSS、耗时和报告体积；
- 抽取出相同结果后使用 `--resume` 可复用文件。

## 7. 验收门

WP1 只有同时满足以下条件才可完成：

1. 所有单元和集成测试通过；
2. 公共 API 契约测试通过；
3. Python 编译和 `git diff --check` 通过；
4. 19 文件全量运行无 OOM；
5. batch summary 默认不复制完整明细；
6. 完整明细有明确访问路径；
7. 既有报告和验收语义兼容；
8. 工作包相关文档已更新；
9. 没有遗留半成品开关或未接入辅助模块。

## 8. 交付物

- 轻量 batch summary 实现；
- 流式 audit result 写出；
- 完整明细兼容导出；
- 单元和集成测试；
- 19 文件验收目录；
- 更新后的批量验收文档；
- 峰值 RSS、耗时和体积对比记录。

## 9. 提交策略

建议原子提交：

1. `test/docs: 冻结轻量汇总和完整明细契约`；
2. `feat: 增加流式 audit result 写出`；
3. `feat: 默认 batch summary 轻量化`；
4. `feat: 增加显式完整明细导出`；
5. `test/docs: 完成 19 文件内存验收记录`。

每个提交必须保持构建和已有测试通过。工作包最终完成前不得进入 WP2。

## 10. 兼容与回滚

- 保留 full-details 模式作为兼容路径；
- 保留逐文件 CSV 和 artifact 索引；
- 流式写出失败时保留临时文件和上一份有效结果，不删除输入产物；
- 如需回滚，可恢复旧导出实现而不影响抽取结果和已生成 artifacts；
- 回滚后不得丢失已完成任务的 canonical 结果。

## 11. 完成记录

完成日期：2026-12-02。实现提交 `0e1a8c8`，大结果加载修复提交 `df37023`；
回滚点为 `28c78dc`。验收目录：`产出/验收/20261202-wp1-full/`。

- 19/19 `done`，0 `failed`，4854 页；`report` profile 的验收状态为
  `not_evaluated`（该 profile 不判定语义准确率）。
- 178 项单元/集成测试通过，公共 API 契约测试包含在内；Python 编译、
  JS `node --check`、`git diff --check` 均通过。
- 19 文件 `--resume` 均复用已完成产物，退出码 0。该次端到端命令耗时
  50.70 秒，峰值 RSS 1,784,212 KiB；manifest 内的 30.54 秒仅是运行阶段计时。
- 原始全量抽取的 19 个逐文件耗时合计 5,607.12 秒，期间无 OOM 或退出码 137；
  原始全量进程的峰值 RSS 未单独采集，不能用 resume 峰值代替。
- 原始逐字段缩进的 `audit_result.json` 为 920,945,997 字节；最终紧凑写出的
  同类完整结果为 338,814,174 字节。最终 `batch_summary.json` 为 285,138 字节，
  XLSX 为 226,745 字节，Markdown 为 2,956 字节。
- 正式结果通过 `load_reconciliation_result()` 重新加载，保留 19 个文件及 4854 页；
  最终紧凑文件加载耗时 69.26 秒，峰值 RSS 1,633,912 KiB，退出码 0。
  旧缩进文件对应为 102.01 秒和 1,895,828 KiB，退出码也为 0。
- `file_results.json` 的 19 条记录与轻量汇总中的状态、指标逐项一致；
  事实 19,126、检查 1,402、待处理 184,152。XLSX 保留 7 张工作表，
  `检查项` 表含 1,402 条数据行。逐文件 CSV 与显式完整明细请求继续提供完整数据。
- 旧正式基线为 `generic-extraction-1`，本次为 `generic-extraction-2`：
  旧基线事实 15,698、检查 1,219、待处理 169,596、附注链接缺口 263；
  本次对应为 19,126、1,402、184,152、211。抽取版本及策略哈希不同，
  上述差异不能归因于 WP1，也不能据此宣称同版本指标完全一致；
  WP1 的写出/加载语义由契约和往返测试验证。

正式产物：`reports/batch_summary.json`、`reports/batch_summary.xlsx`、
`reports/batch_summary.md`、`audit_result.json`（均相对上述验收目录）。
未纳入：抽取算法、canonical envelope 结构、语义准确率评估及 WP2 日志系统。
