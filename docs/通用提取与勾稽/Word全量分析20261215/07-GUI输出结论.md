# Q7 专项报告：GUI 是否输出这些结论

## 结论

没有。当前 GUI 主要输出逐条核对项和单条证据，不输出本次分析所需的表格完整性、附录标题完整性、结构保留情况、附表合计覆盖情况和去重/抽取消失结论。

## GUI 当前能展示什么

- 任务列表和文件进度。
- 目录卡片 `renderTaskCatalog()`：按 source.catalog 显示类目、口径、年份、币种、单位和页码。
- 数字核对列表 `renderResultTable()`：显示检查编号、标题、来源、期间、计算值、披露值、证据数和结论。
- 单条详情 `renderDetail()`：显示公式、计算值、披露值、差异、原文证据、候选金额和人工复核。
- Achieve profile 下显示 `L1 主表内部`、`L2 主表到附注`、`L3 附注内部` 三个层级页签。

本次运行中，GUI 对应的检查列表为：

| 文档 | L1 检查 | L2 检查 | L3 检查 |
| --- | ---: | ---: | ---: |
| 新华 2025 PRC | 187 | 194 | 0 |
| 众安 2025 HKFRS | 40 | 0 | 0 |
| 众安 2025 PRC (17+9) | 58 | 65 | 0 |
| 众安 2025 PRC (4+39) | 45 | 101 | 0 |

其中 L2 全部是“无法核对”，L3 全部为空；GUI 只显示这些结果行，不会说明其根因是附注表 0、标题树 0、去重和页码模型错误。

## GUI 当前没有展示什么

1. 源 Word 表格总数与恢复率、丢表数量和丢表原因。
2. 页眉/页脚标题、段落样式、自动编号、多级编号和 `context_path`。
3. 合并单元格、原始行/列坐标、原始表与 `TableGrid` 的结构差异。
4. 金额单元格、成功绑定、pending、跨表去重删除和附注分流损失量。
5. 附注表数量、附注事实数量、L3 候选和 L3 未计算原因。
6. `candidate_ambiguous` 的 30 个歧义项及其对状态守恒的影响。
7. 表级完整性和“到底哪些 Q1-Q6 结论成立”的汇总视图。

## 实际误导现象

GUI 目录卡片直接消费 `source.catalog` 的 `name` 与 `raw_title`。本次运行中得到过以下明显错误：

- 新华目录出现 `资产负债表 · (1) 递延所得税资产和递延所得税负债互抵金额和列示净额`。
- 香港报告目录只有 `未知表格 · Hong Kong, 19 March 2026`，而实际有 7 张主表和 133 张附注表。
- 众安 17+9 目录出现 `资产负债表 · 十一、分部报告(续)`、`利润表 · 第4页至第126页的财务报表由以下人士签署` 等错误组合。

这不是单纯的展示排序问题，而是后端把多个表族或正文最近段落拼成目录项，GUI 又按目录项原样展示。

## 代码内部漏洞

- `application/query_service.py:224`：Achieve profile 固定生成 L1/L2/L3 页签，即使 L3 没有任何检查；页面没有空状态原因。
- `presentation/view_models.py:221`：`CoverageView` 暴露了 `verification`、`factReadiness` 等字段，但 `reconciliationSummary` 从 `coverage.reconciliation_summary` 取值，而本次 envelope 中没有该键，值为空。
- `web/renderers/result_table.js:33`：`renderTaskCatalog()` 只显示 source.catalog 的简化字段，不显示源表/恢复表、标题树、丢表原因或上下文路径。
- `web/main.js:162`：`renderReconciliation()` 只把 check 结果和基础计量放在页面；没有渲染 `coverage.verification`、`coverage.table_relations`、`data_completeness` 或 `amount_binding_gap_summary`。
- `web/renderers/detail_panel.js:15`：附注证据只在单条检查详情中出现，不能从 GUI 看到完整的附注标题和附表清单。
- `application/processing_service.py`：持久化时只保存 `document_structure` 的汇总计数，不保存完整标题树，导致 GUI 即使想展示也无法取到完整结构证据。

## 解决方案

1. **增加“抽取完整性”面板。** 每个文件展示：源表数、恢复数、拒绝数与原因、主表/附注表数、标题节点数、`context_path` 非空数、合并单元格数、金额单元格/事实/pending/去重及分流损失数。
2. **增加“附注关联”面板。** 展示主表注号 -> 附注标题 -> 附表 -> 目标金额的链路，区分“注号未抽取”“附表未恢复”“目标金额未找到”“金额核对失败”。
3. **渲染已有 verification 数据。** 将 `CoverageView.verification.levels`、`table_relations.summary`、`data_completeness` 映射到页面；把 `reconciliation_summary` 的读取改成实际的 `coverage.table_relations` 或明确的 `verification` 结构。
4. **修复目录模型。** 目录项按“真实主表/附注章节”聚合，不显示单张内部表族；`raw_title` 必须来自 section header 或标题树，不能来自最近段落。
5. **L3 空状态解释。** L3 无结果时显示“附注表 0、附注事实 0、标题节点 0”及对应原因，而不是空表。
6. **保留完整结构证据。** 持久化 `document_structure` 的节点树和表格上下文路径，GUI 提供从表 -> 行 -> 单元格 -> 标题路径的下钻。
7. **导出与 UI 同口径。** “完整底稿/批次汇总”增加 `表抽取完整性`、`附表覆盖`、`主表注号关联`、`一致性计算覆盖` 四张表，避免只有后端 CSV 才能看到结论。
