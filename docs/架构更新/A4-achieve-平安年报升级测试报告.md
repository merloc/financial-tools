# A4 achieve：平安 2025 年报升级测试报告

- 测试日期：2026-12-14
- 分支：`achieve`
- 样本：`年报/中国平安：中国平安2025年年度报告.pdf`
- SHA-256：`860c455bbad9be59d3d1bf64bf683733feb79157212532df44b91d49a0b03c2a`
- 页数：370
- 运行模式：`reconciliation`
- 验收 profile：`report`
- OCR：启用
- 结论：批次完成；A4 术语能力和正负例测试通过，但平安样本仍有候选歧义残余，不能记为“零回归通过”。

## 一、实施内容

本次按 A4 文档完成以下批次：

1. 双语标签候选与保守模糊匹配；
2. 9.8pt 相邻行边界修复；
3. 通用同义词和跨报表 `statements` 扩展；
4. 损益表、资产负债表通用概念及父子关系；
5. 现金流量表第一批通用调整项；
6. 平安真实年报同口径 before/after 验证。

对应提交：

```text
d41ce8a feat: 增加双语术语候选与保守匹配
3020dba fix: 修复相邻表格行与标签复用
5466ac3 feat: 扩展通用保险术语与跨报表范围
c871e73 feat: 新增保险损益与资产负债通用概念
bbbca12 feat: 新增现金流首批通用调整项
184a61e fix: 保留日期金额行前置净额标签
fe73b64 fix: 将通用生产别名迁入默认术语库
```

## 二、术语库变化

| 指标 | before | after |
| --- | ---: | ---: |
| `vocabulary_version` | 2026.4 | 2026.5 |
| 默认术语数 | 119 | 159 |
| 默认 alias 数 | 233 | 344 |
| 默认 + 覆盖层 alias 数 | 243 | 345 |

默认库不包含发行人名称、年份、固定页码或单一文件完整披露句。

## 三、平安年报结果

### 3.1 运行结果

| 项目 | 结果 |
| --- | --- |
| 文件结果 | 1/1 `done` |
| 失败文件 | 0 |
| 警告 | 0 |
| 耗时 | 301.231 秒 |
| OCR 页数 | 8 |
| OCR 尝试页数 | 15 |
| OCR 接受页数 | 7 |
| 不可读页 | 1 |
| 表格数 | 166 |
| 正式检查 | 72 |
| 一致 / 不一致 / 待复核 | 40 / 18 / 14 |
| 附注误关联 | 0 |
| schema / artifact / diagnostics | true / true / true |

最终产物：

```text
产出/验收/20261214-a4-pingan-final/reports/batch_summary.json
产出/验收/20261214-a4-pingan-final/reports/batch_summary.md
产出/验收/20261214-a4-pingan-final/artifacts/860c455bbad9be59d3d1bf64bf683733feb79157212532df44b91d49a0b03c2a/
```

### 3.2 同口径 before/after

基线使用当前抽取代码和旧 `2026.4` 术语库，只切换术语版本；不混用历史抽取产物。

| 指标 | before | after | 变化 |
| --- | ---: | ---: | ---: |
| amount cells | 10,577 | 10,577 | 0 |
| bound cells | 2,997 | 2,983 | -14 |
| bound rate | 28.3351% | 28.2027% | -0.1324 pp |
| facts | 3,380 | 3,382 | +2 |
| bound facts | 1,026 | 1,034 | +8 |
| canonical binding rate | 30.3550% | 30.5736% | +0.2186 pp |
| contextual facts | 2,354 | 2,348 | -6 |
| main facts | 234 | 236 | +2 |
| `concept_unknown_cell_count` | 3,051 | 3,087 | +36 |
| `concept_unknown` gap rows | 2,253 | 2,220 | -33 |
| `concept_ambiguous` gap rows | 133 | 178 | +45 |
| `concept_candidate_review` gap rows | 665 | 689 | +24 |
| invalid amount cells | 1,810 | 1,810 | 0 |
| L1 candidates | 36 | 36 | 0 |
| L2 candidates | 74 | 76 | +2 |
| L3 candidates | 225 | 225 | 0 |
| main-note checked | 12 | 12 | 0 |
| main-note unresolved | 62 | 64 | +2 |
| table-total checked | 18 | 18 | 0 |
| note-sum checked | 159 | 159 | 0 |
| checks | 72 | 72 | 0 |
| note false links | 0 | 0 | 0 |

结论：

1. 正式检查数、表总计检查数、附注内部检查数和误关联数没有下降；
2. canonical 绑定事实增加 8，canonical binding rate 提高 0.2186 个百分点；
3. `concept_unknown` gap rows 减少 33；
4. ambiguous 和 candidate-review 分别增加 45 和 24，说明新增术语族扩大了候选范围，但仍存在待收敛的宽泛或相似措辞；
5. `concept_unknown_cell_count` 指标增加 36，与 gap row 的下降方向不一致，说明该汇总指标与缺口明细统计口径仍需拆分审计，不能据此宣称未知概念全量下降。

## 四、A4 正负例

A4 第 12 节正例全部唯一绑定：

```text
保险服务收入
Insurance revenue保險服務收入
本期保险服务费用
Investment return投資回報
除税后溢利
法定存款
Goodwill商譽
现金和现金等价物
银行借款
股东权益总额
经营活动现金净额
Net cash from operating activities經營業務所產生的現金淨額
```

负例均未产生 canonical concept：

```text
InsuranceInsuranceservicerevenueexpenses保險服務費用保險服務收入
IncomeProfitbeforetaxcredits/(charges)taxation
OtherOtherincomeoperatingexpenses其他收益其他行政費用
fortheyearended
Notes$’0002025
中國太平保險控股有限公司2025年報
```

平安最终事实中新增概念命中：

| concept | facts |
| --- | ---: |
| `bs-goodwill` | 2 |
| `cf-amortization-intangible-assets` | 2 |
| `cf-depreciation-right-of-use-assets` | 2 |
| `pl-basic-eps` | 2 |

## 五、测试与静态检查

```text
python -m unittest discover -s tests -p 'test_*.py'
Ran 415 tests in 19.690s
OK
```

同时通过：

```text
python -m compileall -q audit_core application presentation tests tools
node --check web/*.js web/renderers/*.js
git diff --check
```

## 六、残余风险

1. `report` profile 只输出指标，不执行正式通过/失败判定，因此本次不是 golden accuracy 验收；
2. `concept_ambiguous` 和 `concept_candidate_review` 增加，主要集中在分部收益、银行存款、财务费用、合同资产/负债等宽泛或上下文相关标签；
3. 主附注新增需要从 74 增至 76，未解析需要从 62 增至 64；
4. 9 个 OCR 必需目标未接受，但未产生 OCR 执行错误；
5. 下一轮应针对 ambiguous 增量建立 term-family 冲突测试，不应继续通过新增整行 alias 解决。

## 七、结论

A4 代码升级和平安真实年报测试已完成。生产批次、完整测试、正负例、静态检查和产物完整性均通过；正式检查数与误关联数未退化。术语扩展仍带来可观测的 ambiguity 增量，且 `concept_unknown_cell_count` 与缺口明细口径不一致，当前应判定为“有条件完成、有限通过”，而非“零回归通过”。
