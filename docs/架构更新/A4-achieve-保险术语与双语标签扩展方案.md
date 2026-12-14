# A4 achieve：保险术语与双语标签扩展方案

- 状态：方案待评审
- 日期：2026-12-14
- 分支：`achieve`
- 代码基线：`bafd4ef`
- 直接前序：
  - `A3-achieve-不完整AmountFact的L1L2L3降级匹配方案.md`
  - `A2-achieve-现有代码架构实施级方案.md`
- 文档性质：实施级方案，不包含生产代码修改
- 主要样本：中国太平 2025 年报 PDF 第 137 至 145 页主表
- 核心目标：在保持 `AmountFact/FactBook` 为唯一总输入的前提下，补齐保险报表通用概念、繁体别名和双语标签匹配
- 通用性约束：概念、别名和匹配规则面向通用保险年报，不包含公司名、固定页码、表号和金额特例

## 一、结论

需要扩展术语库，但不能把当前 OCR 行标签逐条注册成 concept。

当前问题有三类：

1. 已有概念缺少繁体或双语别名；
2. 中英文被拼成一个标签后无法做完整标签匹配；
3. 相邻行、表头和页脚被混入科目文本。

因此本方案分三层：

```text
第一层：修复标签生成和匹配入口
第二层：给现有 concept 补别名和跨报表 statements
第三层：新增通用保险科目 concept
```

只做第三层不能解决当前太平事实为零的问题；只做前两层也不能覆盖保险服务业绩、
投资回报、金融投资、银行贷款等真实缺失科目。

## 二、现状证据

### 2.1 当前任务

中国太平 2025 年报任务 `5d271e2006414b3d8c1fe663711ad8c7` 当前状态：

```text
amount_cells = 12308
cells_with_value = 8032
bound_cells = 0
facts = 0
checks = 0
```

主表已经识别为利润表、全面收入表、资产负债表、股东权益变动表和现金流量表，但绝大多数
行标签为 `concept_unknown`。

### 2.2 当前术语库

`config/terminology.default.json` 当前：

```text
vocabulary_version = 2026.4
term_count = 119
```

已有基础保险概念，例如：

- `pl-insurance-revenue`
- `pl-insurance-service-expense`
- `pl-insurance-service-result`
- `bs-insurance-contract-liabilities`
- `bs-reinsurance-contract-asset`
- `bs-reinsurance-contract-liability`
- `pl-insurance-finance-result`
- `pl-reinsurance-finance-result`

但缺少太平使用的部分繁体精确别名，也缺少若干 IFRS17 保险报表行。

### 2.3 当前匹配入口

`audit_core/extractor/facts.py` 的 `_match_concept()` 当前主要使用：

```text
raw_label
_normalize_label(raw_label)
```

然后将完整标签交给 `TerminologyStore.match()`。

`TerminologyStore.normalize_label()` 已经处理部分繁简、空白、全角符号和括号，但完整
双语标签仍包含未配置的英文片段，例如：

```text
Investmentreturn投資回報
Profitaftertaxation除稅後溢利
```

即使术语库存在 `投资回报` 或 `除税后溢利` 别名，完整标签也不一定精确相等，只能进入
低置信度模糊匹配。

### 2.4 当前错误标签

以下标签不是概念：

```text
fortheyearended
Notes$’0002025
Notes附註$’000千元
中國太平保險控股有限公司2025年報
Theaccompanyingnotesonpage
```

以下标签是相邻行或栏目合并后的错误结果，也不能注册为概念：

```text
InsuranceInsuranceservicerevenueexpenses保險服務費用保險服務收入
IncomeProfitbeforetaxcredits/(charges)taxation
OwnersNon-controlling
OtherOtherincomeoperatingexpenses其他收益其他行政費用
Financecontractsincomeissuedfromreinsurance分出再保險財務收益
```

为这些字符串新增 concept 会固化错误结构。

## 三、匹配能力前置改造

### 3.1 候选标签拆分

`_match_concept()` 不再只使用完整原始标签，而是生成有序候选：

```text
full
  - 原始标签；

normalized_full
  - 现有清洗后的完整标签；

cjk_segments
  - 从标签中提取连续中文片段；

latin_segments
  - 从标签中提取连续英文片段；

known_profile_candidates
  - 已显式配置的 profile hint。
```

示例：

```text
raw = "Investmentreturn投資回報"

candidates:
  - "Investmentreturn投資回報"
  - "Investmentreturn投资回报"
  - "投資回報"
  - "Investmentreturn"
```

匹配顺序：

1. 完整标签精确命中；
2. 规范化完整标签精确命中；
3. 中文片段精确或规范化命中；
4. 英文片段只在术语配置存在英文别名时使用；
5. 最后才允许保守模糊匹配。

### 3.2 多候选冲突规则

1. 多个候选得到同一个 concept：正常绑定；
2. 多个候选得到多个不同 concept：返回 `concept_ambiguous`；
3. 中文片段是多个已配置标签的拼接，例如两个科目合并：不得自动绑定；
4. 表头、页脚、页码和说明句不得进入 concept 候选；
5. 模糊匹配低于当前自动绑定门槛时仍进入 review，不直接 canonical。

### 3.3 繁简兼容

继续以显式别名为主，`CHINESE_COMPAT` 只作为补充。

建议补充的高频财务字：

```text
務 -> 务
費 -> 费
開 -> 开
綜 -> 综
營 -> 营
銀 -> 银
貸 -> 贷
賬 -> 账
餘 -> 余
單 -> 单
報 -> 报
預 -> 预
錄 -> 录
國 -> 国
淨 -> 净
總 -> 总
額 -> 额
應 -> 应
證 -> 证
權 -> 权
義 -> 义
資 -> 资
產 -> 产
負 -> 负
債 -> 债
現 -> 现
損 -> 损
盈 -> 盈
虧 -> 亏
```

繁简兼容不能替代业务别名。例如：

```text
保險服務收入
保險收益
保险业务收入
```

仍应作为 `pl-insurance-revenue` 的显式 aliases 维护，避免模糊匹配误判。

### 3.4 合并行不得进入术语匹配

术语匹配前必须保证：

1. 每个物理财务行独立；
2. 续行标签只与下一金额行合并；
3. 相邻两个有独立金额的行不得合并；
4. 表头行、单位行、日期行和页脚行不生成业务行；
5. 如果仍无法确认行边界，保留结构原因，不进入 canonical concept。

该部分是 A4 的前置依赖，不通过新增 concept 绕过。

## 四、配置放置规则

### 4.1 `terminology.default.json`

以下内容放入 `config/terminology.default.json`：

1. 通用保险概念；
2. 通用繁体和简体别名；
3. 同一概念在不同报表中的适用范围；
4. 父级和子级关系；
5. 可复用于多个发行人的英文精确别名。

### 4.2 `terminology.overrides.json`

覆盖层只用于：

1. 临时验收别名；
2. 客户自定义科目；
3. 尚未进入内置知识库的新增概念；
4. 禁用本地不适用概念。

本轮列出的通用保险概念不得只写入覆盖层，否则无法随内置知识库升级。

### 4.3 版本

完成本轮配置后：

```text
terminology.default.json:
  vocabulary_version: 2026.4 -> 2026.5
```

配置 digest 由 loader 自动计算，不手工写入任务。

## 五、术语条目格式

新增概念统一使用：

```json
{
  "id": "example-id",
  "standard_name": "标准名称",
  "category": "asset",
  "statements": ["资产负债表"],
  "aliases": [
    "简体别名",
    "繁體別名"
  ],
  "industries": ["保险"],
  "value_type": "amount",
  "enabled": true,
  "level": 0,
  "parent_id": null,
  "priority": 0,
  "note_patterns": []
}
```

约束：

1. `id` 全局唯一；
2. `standard_name` 使用简体中文；
3. aliases 同时覆盖简体和繁体；
4. `statements` 只列真正适用的报表；
5. EPS 使用 `value_type = "per_share"`，其他用 `"amount"`；
6. `parent_id` 只用于已有明确父子关系的概念；
7. 不把原始英文和中文拼接串写进 aliases；
8. 不把表头、页脚、单位、日期或说明句写进 aliases；
9. 不为同一个会计含义创建多个 ID；
10. 能在现有概念补别名解决的，不新增概念。

## 六、现有概念别名补丁

### 6.1 损益表和全面收入表

| concept ID | 建议新增 aliases |
| --- | --- |
| `pl-insurance-revenue` | `保險服務收入` |
| `pl-insurance-service-expense` | `保險服務費用` |
| `pl-interest-income` | `利息收益` |
| `pl-total-profit` | `除稅前溢利` |
| `pl-income-tax` | `稅項抵免`、`稅項抵免╱（支出）`、`所得稅抵免╱（支出）` |
| `pl-net-profit` | `除稅後溢利` |
| `pl-insurance-finance-result` | `承保財務費用`、`保險合同財務費用` |
| `pl-reinsurance-finance-result` | `分出再保險財務收益` |
| `pl-associate-investment-income` | `應佔聯營公司及合營公司業績` |
| `pl-parent-net-profit` | `本公司股東應佔` |
| `pl-minority-profit` | `非控股股東應佔` |
| `pl-other-income` | `其他收入` |
| `pl-comprehensive-income` | `本年度綜合收益總額` |
| `pl-parent-comprehensive-income` | `本公司股東應佔` |
| `pl-minority-comprehensive-income` | `非控股股東應佔` |
| `bs-credit-impairment-loss` | `金融資產減值淨額` |

### 6.2 资产负债表

| concept ID | 建议新增 aliases |
| --- | --- |
| `bs-cash` | `現金及現金等價物` |
| `bs-insurance-contract-liabilities` | `保險合同負債` |
| `bs-reinsurance-contract-asset` | `再保合同資產`、`再保險合同資產` |
| `bs-reinsurance-contract-liability` | `再保合同負債`、`再保險合同負債` |
| `bs-non-controlling-interest` | `非控股股東權益` |
| `bs-long-term-equity-investments` | `於聯營公司及合營公司的權益` |
| `bs-term-deposits` | `原到期日超過三個月的銀行存款` |
| `bs-reverse-repo-assets` | `買入返售證券` |
| `bs-repurchase-financial-assets` | `賣出回購證券` |
| `bs-bonds-payable` | `需付息票據`、`計息票據` |
| `bs-taxes-payable` | `當期稅項` |
| `bs-trading-financial-assets` | `以公允價值計量且其變動計入損益的金融資產` |
| `bs-other-debt-investments` | `以公允價值計量且其變動計入其他綜合收益的債務投資` |
| `bs-other-equity-investments` | `以公允價值計量且其變動計入其他綜合收益的權益投資` |

### 6.3 现金流量表

| concept ID | 建议新增 aliases |
| --- | --- |
| `cf-operating-net-cash` | `經營業務所產生之現金淨額` |
| `cf-investing-net-cash` | `投資業務所動用之現金淨額` |
| `cf-financing-net-cash` | `融資活動所產生╱（動用）之現金淨額` |
| `cf-fx-effect` | `匯率轉變影響` |
| `cf-cash-net-change` | `現金及現金等價物增加淨額` |
| `cf-beginning-cash` | `於1月1日的現金及現金等價物` |
| `cf-ending-cash` | `於12月31日的現金及現金等價物` |

### 6.4 跨报表复用

以下概念不应重复创建新 ID，直接扩展 `statements`：

| concept ID | 新增报表 |
| --- | --- |
| `pl-interest-income` | `现金流量表` |
| `pl-associate-investment-income` | `现金流量表` |
| `bs-credit-impairment-loss` | `现金流量表` |
| `pl-other-asset-impairment-loss` | `现金流量表` |
| `pl-asset-impairment-loss` | `现金流量表` |

同一概念在不同报表中的检查角色由 `measure_role` 区分，不通过复制 concept 解决。

## 七、新增损益表概念

### 7.1 第一批

| 建议 ID | standard_name | category | statements | aliases |
| --- | --- | --- | --- | --- |
| `pl-reinsurance-contracts-net-expense` | 持有的再保合同净费用 | expense | 利润表、收入表 | 持有的再保合同淨費用、持有的再保險合同淨費用、持有的再保險合約淨費用 |
| `pl-other-investment-return` | 其他投资回报 | revenue | 利润表、收入表 | 其他投資回報、其他投资收益 |
| `pl-investment-return` | 投资回报 | subtotal | 利润表、收入表 | 投資回報 |
| `pl-investment-contract-liability-change` | 投资合约负债变动净额 | expense | 利润表、收入表 | 投資合約負債變動淨額 |
| `pl-net-investment-result` | 净投资业绩 | subtotal | 利润表、收入表 | 淨投資業績、净投资收益 |
| `pl-other-operating-expenses` | 其他经营费用 | expense | 利润表、收入表 | 其他行政費用、其他經營費用 |
| `pl-other-finance-costs` | 其他财务费用 | expense | 利润表、收入表、现金流量表 | 其他財務費用 |
| `pl-basic-eps` | 基本每股盈利 | per_share | 利润表 | 基本每股盈利、基本每股收益 |
| `pl-diluted-eps` | 摊薄每股盈利 | per_share | 利润表 | 攤薄每股盈利、摊薄每股盈利、摊薄每股收益 |

“基本”和“摊薄”两个孤立词不能直接作为全局 aliases，否则容易匹配到普通说明文字。
当前报表中的 `Basic基本` 和 `Diluted攤薄` 应由每股盈利表段上下文或
`context_rules` 绑定到上述概念。

### 7.2 利息收益子项

| 建议 ID | standard_name | parent_id | aliases |
| --- | --- | --- | --- |
| `pl-interest-revenue-financial-assets-not-fvtpl` | 不以公允价值计量且其变动计入损益的金融资产利息收益 | `pl-interest-income` | 不以公允價值計量計入損益的金融資產、不以公允价值计量计入损益的金融资产利息收益 |
| `pl-interest-revenue-financial-assets-fvtpl` | 以公允价值计量且其变动计入损益的金融资产利息收益 | `pl-interest-income` | 以公允價值計量計入損益的金融資產、以公允价值计量计入损益的金融资产利息收益 |

这两项属于第二批候选，只有行边界和父级上下文稳定后再自动绑定。

## 八、新增资产负债表概念

| 建议 ID | standard_name | category | aliases |
| --- | --- | --- | --- |
| `bs-statutory-deposits` | 法定存款 | asset | 法定存款 |
| `bs-goodwill` | 商誉 | asset | 商譽 |
| `bs-financial-investments` | 金融投资 | subtotal | 金融投資 |
| `bs-financial-investments-amortised-cost` | 以摊余成本计量的金融投资 | asset | 以攤餘成本計量、以摊余成本计量的金融投资 |
| `bs-due-from-group-companies` | 应收集团内公司款项 | asset | 應收集團內公司款項 |
| `bs-insurance-contract-assets` | 保险合同资产 | asset | 保險合同資產、保險合約資產 |
| `bs-finance-lease-receivables` | 应收金融租赁款 | asset | 應收金融租賃款 |
| `bs-restricted-bank-deposits` | 已抵押及受限制银行存款 | asset | 已抵押及受限制銀行存款 |
| `bs-investment-contract-liabilities` | 投资合约负债 | liability | 投資合約負債 |
| `bs-bank-borrowings` | 银行贷款 | liability | 銀行貸款、银行借款 |
| `bs-due-to-group-companies` | 应付集团内公司款项 | liability | 應付集團內公司款項 |
| `bs-other-payables-accruals` | 其他应付及应计款项 | liability | 其他應付及應計款項 |
| `bs-net-assets` | 资产净值 | subtotal | 資產淨值 |
| `equity-reserves` | 储备 | equity | 儲備 |
| `bs-perpetual-subordinated-capital-securities` | 永续次级资本证券 | equity | 永續次級資本證券、永续次级资本证券 |

### 8.1 父子关系

新增以下明确关系：

```text
bs-financial-investments-amortised-cost.parent_id = bs-financial-investments
bs-trading-financial-assets.parent_id = bs-financial-investments
bs-other-debt-investments.parent_id = bs-financial-investments
bs-other-equity-investments.parent_id = bs-financial-investments
equity-reserves.parent_id = bs-equity-total
```

父级只用于结构解释，不替代物理表格中的行层级。

## 九、新增现金流量表概念

### 9.1 第一批

| 建议 ID | standard_name | category | aliases |
| --- | --- | --- | --- |
| `cf-depreciation-property-equipment` | 物业及设备折旧 | adjustment | 物業及設備折舊 |
| `cf-amortization-intangible-assets` | 无形资产摊销 | adjustment | 無形資產攤銷 |
| `cf-depreciation-right-of-use-assets` | 使用权资产折旧 | adjustment | 使用權資產折舊 |
| `cf-investment-property-revaluation-loss` | 投资物业重估亏损 | adjustment | 投資物業重估虧損 |
| `cf-dividend-income` | 股息收入 | adjustment | 股息收入 |
| `cf-operating-loss-before-working-capital` | 营运资金变动前经营亏损 | subtotal | 營運資金變動前之經營虧損 |
| `cf-change-insurance-contract-assets-liabilities` | 保险合同资产或负债变动 | adjustment | 保險合同資產╱負債轉變、保險合同資產或負債變動 |
| `cf-change-other-assets` | 其他资产变动 | adjustment | 其他資產減少╱（增加）、其他资产变动 |
| `cf-change-finance-lease-receivables` | 应收金融租赁款变动 | adjustment | 應收金融租賃款減少╱（增加） |
| `cf-change-reinsurance-contract-assets-liabilities` | 再保险合同资产或负债变动 | adjustment | 再保險合同資產╱負債轉變 |
| `cf-change-investment-contract-liabilities` | 投资合约负债变动 | adjustment | 投資合約負債增加、投資合約負債變動 |
| `cf-change-other-payables-accruals` | 其他应付及应计款项变动 | adjustment | 其他應付及應計款項增加╱（減少） |
| `cf-cash-generated-from-operations` | 经营活动产生的现金 | subtotal | 經營業務所產生之現金 |
| `cf-income-tax-paid` | 已付税项 | adjustment | 已付稅項 |

### 9.2 第二批

以下项目涉及处置、减值和融资明细，待第一批稳定后实施：

```text
cf-gain-disposal-associates
cf-loss-disposal-property-equipment
cf-net-gain-loss-financial-investments
cf-impairment-property-equipment
cf-reversal-finance-lease-impairment
cf-impairment-other-assets
cf-impairment-associates
cf-change-bank-borrowings-finance-lease
cf-proceeds-interest-bearing-notes
cf-redemption-interest-bearing-notes
cf-proceeds-bank-borrowings
cf-repayment-bank-borrowings
cf-repayment-lease-liabilities
cf-proceeds-perpetual-capital-securities
cf-dividend-paid-perpetual-securities
cf-capital-injection-nci
cf-dividend-paid-nci
cf-interest-paid
cf-dividend-paid
```

### 9.3 不在本批新增

以下内容不能仅靠新增概念完成：

1. 附注中的每一个自然语言行；
2. 只有英文残片、没有中文语义的行；
3. 表格标题和说明段落；
4. 需要通过上下文规则确定角色的明细行；
5. 当前仍被合并的相邻行。

附注优先使用 `context_rules`、父级路径和原始标签身份，不应把所有附注行都注册成
canonical concept。

## 十、匹配和绑定规则

### 10.1 可自动绑定

满足以下条件才写入 canonical concept：

1. raw、normalized 或独立中文片段精确命中；
2. 或规范化后唯一精确命中；
3. 或唯一模糊匹配且 score >= `AUTO_BIND_MIN_SCORE`；
4. statement 与概念 statements 兼容；
5. industry 未产生冲突；
6. 与同一行其他候选没有 concept 冲突。

### 10.2 进入 review

以下情况返回 `concept_candidate_review`：

1. 只有模糊匹配；
2. 分数低于自动绑定门槛；
3. 候选 margin 小于 0.08；
4. 中英文两个片段映射到不同概念；
5. 行标签存在多个可能科目。

### 10.3 保持 unresolved

以下情况返回 `concept_unknown`：

1. 没有候选；
2. 标签是表头、页脚、日期或单位；
3. 标签是相邻行合并文本；
4. 标签语义需要附注上下文才能确定；
5. 原始标签为空。

## 十一、代码边界

### 11.1 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `audit_core/extractor/facts.py` | 生成 full、CJK、Latin 候选，合并多候选结果 |
| `audit_core/semantics/terminology.py` | 补充繁简兼容和候选匹配辅助能力 |
| `audit_core/extractor/grid.py` | 修复行边界，禁止相邻金额行合并 |
| `config/terminology.default.json` | aliases、跨报表 statements、新增概念 |
| `tests/test_terminology.py` | 配置加载、繁简、别名和新概念测试 |
| `tests/test_generic_extraction.py` | 双语标签、合并行和主表事实测试 |

### 11.2 不修改

1. 不新增 issuer-specific Python 分支；
2. 不把中国太平名称写入生产配置；
3. 不按第 137 页或固定坐标写规则；
4. 不把原始错误拼接字符串注册为 concept；
5. 不修改公共 API 和 canonical envelope 顶层结构；
6. 不绕过 `AmountFact/FactBook` 进行 L1/L2/L3。

## 十二、正例、负例和边界

### 12.1 正例

| 原始标签 | 期望 |
| --- | --- |
| `Insurance revenue保險服務收入` | `pl-insurance-revenue` |
| `Insurance service expenses保險服務費用` | `pl-insurance-service-expense` |
| `Investment return投資回報` | `pl-investment-return` |
| `Profit after taxation除稅後溢利` | `pl-net-profit` |
| `Statutory deposits法定存款` | `bs-statutory-deposits` |
| `Goodwill商譽` | `bs-goodwill` |
| `Cash and cash equivalents現金及現金等價物` | `bs-cash` |
| `Bank borrowings銀行貸款` | `bs-bank-borrowings` |
| `Total equity總權益` | `bs-equity-total` |
| `Net cash from operating activities經營業務所產生之現金淨額` | `cf-operating-net-cash` |

### 12.2 负例

| 原始标签 | 期望 |
| --- | --- |
| `InsuranceInsuranceservicerevenueexpenses保險服務費用保險服務收入` | unresolved，禁止自动绑定 |
| `IncomeProfitbeforetaxcredits/(charges)taxation` | unresolved |
| `OtherOtherincomeoperatingexpenses其他收益其他行政費用` | unresolved |
| `fortheyearended` | unresolved |
| `Notes$’0002025` | unresolved |
| `中國太平保險控股有限公司2025年報` | unresolved |

### 12.3 边界

1. 名称相同但 statement 不同：按 statements 决定是否匹配；
2. 一个概念跨主表和现金流量表：复用 ID，通过 `measure_role` 区分角色；
3. 附注同名行：使用附注上下文和父级路径，不使用金额最近度；
4. 父子关系只在配置明确时写入 `parent_id`，不从金额和缩进猜 canonical 父子。

## 十三、测试门

### 13.1 配置

1. 术语库 schema 校验通过；
2. concept ID 无重复；
3. aliases 非空且无重复；
4. statements 合法；
5. 新概念 parent_id 存在且无环；
6. 旧 artifact 无新字段时仍可加载；
7. digest 随内容变化；
8. vocabulary_version 更新为 `2026.5`。

### 13.2 匹配

1. 所有正例唯一匹配；
2. 所有负例不产生 canonical concept；
3. 合并行不因为模糊分数接近而自动绑定；
4. 同一个概念的多语言候选合并为一个结果；
5. 不同概念候选产生 ambiguous；
6. alias 精确匹配返回 score 1.0；
7. normalized 匹配返回高置信度；
8. 现有新华、中国人寿、友邦术语测试不回归。

### 13.3 抽取

1. 第 137 页保险收入、保险费用分为两行，不合并为一个 concept；
2. 第 139 至 140 页法定存款、商誉、银行借款等行能生成候选；
3. 第 143 至 145 页核心现金流行可形成事实；
4. 表头、单位和页脚不生成事实；
5. 即使概念未知，事实仍按 A3 进入 FactBook；
6. 不因概念新增改变金额、期间和表格坐标。

### 13.4 回归

1. 运行术语定向测试；
2. 运行 generic extraction 测试；
3. 运行完整 Python 测试集；
4. 运行 Python 编译和前端 `node --check`；
5. 重新处理中国太平样本；
6. 对比新增前后 `concept_unknown`、facts、L1/L2/L3 候选和 checks；
7. 对至少新华、中国人寿、友邦做定向非回归；
8. 全量 19 文件不出现完整事实和 checks 静默下降。

## 十四、验收输出

实施后至少输出：

```text
term_count_before
term_count_after
alias_count_before
alias_count_after
concept_unknown_before
concept_unknown_after
facts_before
facts_after
main_fact_count_before
main_fact_count_after
l1_candidates_before
l1_candidates_after
unresolved_merged_labels
unresolved_header_labels
```

对太平主表的核心断言：

1. 保险服务收入和保险服务费用不再一起匹配；
2. 投资回报、净投资业绩、除税前溢利、除税后溢利可区分；
3. 金融投资及其子项可区分父子；
4. 银行贷款、投资合约负债、其他应付款项等可匹配；
5. 现金流量表核心调整项有概念候选；
6. 表头和页脚保持 unresolved，不进入事实业务行。

## 十五、实施批次

### 批次 1：双语匹配入口

1. 增加 full、CJK、Latin 候选；
2. 增加候选冲突规则；
3. 补充繁简字符映射；
4. 增加正例、负例单元测试；
5. 不修改术语配置。

### 批次 2：行边界修复

1. 修复相邻金额行合并；
2. 修复表头、日期、单位行进入数据行；
3. 增加中英文日期表头测试；
4. 增加相邻 9.8pt 行距回归；
5. 不新增概念。

### 批次 3：别名和跨报表复用

1. 补第六节 aliases；
2. 扩展跨报表 statements；
3. 更新 vocabulary_version；
4. 运行术语配置校验；
5. 确认现有 concept 行为不回归。

### 批次 4：新增损益表和资产负债表概念

1. 增加第七、八节 concepts；
2. 增加 parent_id；
3. 增加每股盈利 `per_share` 类型；
4. 运行手写正例和负例；
5. 重新处理太平利润表和资产负债表。

### 批次 5：新增现金流量表第一批概念

1. 增加第九节第一批 concepts；
2. 复用跨报表已有概念；
3. 重新处理太平现金流量表；
4. 输出未匹配现金流行清单。

### 批次 6：定向和全量验证

1. 重跑太平任务；
2. 生成 before/after 指标；
3. 检查 A3 的不完整事实能力；
4. 运行全量测试；
5. 根据剩余 `concept_unknown` 决定是否进入第二批。

## 十六、完成条件

1. 术语库新增内容全部为通用保险概念和通用别名；
2. 双语标签通过独立中文片段可精确匹配；
3. 合并行、表头和页脚不产生 canonical concept；
4. 现有概念优先补别名，不重复创建新 ID；
5. 新增损益表、资产负债表和现金流第一批概念全部通过配置校验；
6. 中国太平主表核心科目不再因繁体或双语标签而全部 `concept_unknown`；
7. `AmountFact/FactBook` 仍是唯一后续输入；
8. 概念识别改善不改变金额、来源、坐标和缺口证据；
9. 定向测试、完整测试、静态检查和全量回归通过；
10. 每个批次独立提交，提交前满足仓库测试和 `git diff --check` 要求。
