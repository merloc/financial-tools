# Q7 修复方案：GUI 完整性输出闭环

## 1. 目标

GUI 不只是展示逐条核对结果，还要展示“抽取了什么、漏了什么、为什么漏、L1/L2/L3 做到什么程度”。

## 2. 新增 ViewModel

在 `TaskView` / `CoverageView` 增加只读结构：

```text
analysisCompleteness
  source_table_count
  recovered_table_count
  rejected_table_count
  source_note_table_count
  recovered_note_table_count
  heading_count
  multi_level_heading_count
  context_bound_table_count
  main_note_reference_count
  main_note_resolved_count
  l1 / l2 / l3 状态守恒摘要
```

前端不读取后台原始任务字段，只消费该 ViewModel。

## 3. GUI 页面分区

1. 文件卡片：真实源表数、恢复表数、标题数、附注表数；
2. 抽取完整性面板：状态计数和缺口原因；
3. 附注关联面板：主表注号 -> 附注标题 -> 附表；
4. L1/L2/L3 层级页签：空状态显示具体原因；
5. 检查详情：展示计算值、披露值、差异、组件列表和源坐标。

## 4. 目录修复

`renderTaskCatalog` 不再展示被错误拼接的 `raw_title`。目录按：

- 文件；
- 真实主表/附注章节；
- 口径与期间；
- 自动检查状态

聚合。

## 5. 验收标准

- GUI 能显示四份文档的源表/恢复表与附注表数量；
- GUI 能显示 L1/L2/L3 各状态和缺口原因；
- L3 无结果时显示可解释的空状态；
- 香港报告显示 7 张已识别主表，而不是 0；
- 新华目录不出现错误表题组合；
- 前端 ES module、API/ViewModel 和现有 14 表 Excel 契约保持兼容。
