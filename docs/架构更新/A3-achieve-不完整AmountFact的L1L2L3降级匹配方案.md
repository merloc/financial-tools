# A3 achieve：不完整 AmountFact 的 L1/L2/L3 降级匹配方案

- 状态：方案待评审
- 日期：2026-12-14
- 分支：`achieve`
- 代码基线：`f40a8d3`
- 直接前序：
  - `A1-achieve-隐藏REL-MOV并专注L1L2L3实施方案.md`
  - `A2-achieve-现有代码架构实施级方案.md`
- 文档性质：实施级方案，不包含生产代码修改
- 核心约束：`AmountFact`、`FactBook`、`FactCollection` 是 OCR 提取产物进入后续处理的唯一总输入，不允许绕过 FactBook 另建结构分析链路
- 通用性约束：不做公司、年份、页码、表号、坐标、金额特例，不以金额最近度选择语义目标

## 一、问题契约

### 1.1 当前现象

中国太平 2025 年报当前任务已经提取出：

```text
amount_cells = 12308
cells_with_value = 8032
bound_cells = 0
facts = 0
L1/L2/L3 checks = 0
```

金额文本、页码和部分坐标已经存在，但概念、期间、口径、币种或单位中至少一项缺失时，
单元格停留在 `review_required`，不会进入 `AmountFact`。随后 L1/L2/L3 只能看到空的
`FactBook`，因此连“小计无法核对”都无法输出。

### 1.2 当前代码路径

当前数据流是：

```text
AmountCell
  -> status == "bound" ?
       yes -> AmountFact -> FactCollection -> FactBook -> L1/L2/L3
       no  -> PendingAmount
```

关键限制：

1. `audit_core/extractor/facts.py` 的 `amount_cells_from_table()` 只要存在任一绑定原因，
   就把 `AmountCell.status` 设为 `review_required`。
2. 同一文件的 `facts_from_cells()` 只转换 `status == "bound"` 且 `value is not None`
   的单元格。
3. `audit_core/organizer/verification/structure.py` 的
   `StructuralEvaluationBuilder.build()` 只从 `FactBook.facts` 生成 L1/L2/L3 候选。
4. `PendingAmount` 不保存已解析 `value`、行角色和完整结构关系，不能承担 L1 计算输入。

因此当前实现把“概念和全部维度完整”误当成了“事实可以进入下游”的前置条件。

### 1.3 需要纠正的架构语义

`AmountFact` 不是只在全部语义完整时才成立的对象。它首先是一次金额事实观察，其次才是
可参与不同任务的语义事实。

正确原则：

```text
OCR / 表格提取
  -> AmountCell
  -> AmountFact（允许带缺失字段）
  -> FactCollection
  -> FactBook
       -> L1/L3 使用表内结构能力
       -> L2 使用注号、标签和可用语义能力
       -> REL/MOV 只使用完整语义事实
```

不得新增一条绕过 `FactBook` 的 `TableGrid -> L1/L2/L3` 平行链路。结构能力必须落到
`AmountFact` 和 `FactBook` 的查询能力上。

## 二、目标与非目标

### 2.1 目标

1. 金额已解析且来源可追溯的事实，即使概念未知，也进入 `AmountFact/FactBook`。
2. `FactBook` 继续是下游唯一事实入口，并增加表、行、列和原始标签索引。
3. L1/L3 在概念未知时仍可按同一物理列、连续行块和合计候选执行结构核对。
4. L2 在概念未知时仍可按注号、表题、规范化原始标签和可用维度做唯一匹配。
5. 每个可形成的 L1/L2/L3 候选必须产出一条检查；“无法核对”必须是正式结论。
6. 无法识别合计、组成项或目标时，降级为结构缺口，不得静默变成整表零事实。
7. 完整事实的既有 REL/MOV 语义和规则执行结果保持不变。

### 2.2 非目标

1. 不跳过 `AmountFact` 或 `FactBook`。
2. 不新建第二套事实库、表格库或检查执行器。
3. 不把未知原始标签伪造为 canonical 概念。
4. 不通过金额接近度选择 L2 附注目标。
5. 不修改公共 API、canonical envelope 顶层结构或 Web/Excel 入口。
6. 不在本方案中修复所有表头、双语标签和行切分问题；本方案先保证这些缺陷不会导致
   整个文件无法进入 L1/L2/L3。
7. 不因某个单文件样本加入发行人、页码、表号或金额分支。

## 三、事实能力模型

### 3.1 不完整的定义

`AmountFact` 的字段分成四类：

| 字段类别 | 字段 | 缺失后的最低能力 |
| --- | --- | --- |
| 核心观察 | `raw_amount`、`value`、`document_sha256`、`page/location`、`source_type` | 核心不成立时保留 `PendingAmount` |
| 表内结构 | `table_id`、`row_index`、`column_index`、`bbox`、`row_role`、`parent_row` | 可进入 L1/L3 的候选生成或结构缺口 |
| 维度约束 | `period`、`scope`、`currency`、`unit` | 用于一致性校验；未知时降低置信度，不直接排除事实 |
| 业务语义 | `statement_type`、`concept_id`、`measure_role`、`note_reference` | 用于 L2 和 REL/MOV；未知时降低相应层级能力 |

### 3.2 事实能力等级

建议在 `AmountFact` 中增加向后兼容的能力描述，例如：

```text
observed
  - 已解析数值和来源；
  - 可以在事实详情、覆盖率和缺口统计中出现；
  - 不一定具备表内结构。

structure_ready
  - 有表、行、列和数值；
  - 可进入 L1/L3 候选生成；
  - 概念可以未知。

semantic_ready
  - 概念、报表类型和必要维度达到可解释状态；
  - 可进入 L2 精确语义匹配；
  - 不要求 L1/L3 才能产生事实。

rule_ready
  - 满足现有 REL/MOV 规则所需概念、期间、口径、币种和单位；
  - 继续由 legacy 规则执行器消费。
```

建议契约：

```python
@dataclass(frozen=True)
class FactReadiness:
    level: str
    field_status: dict[str, str]
    missing_fields: tuple[str, ...]
    structure_ready: bool
    semantic_ready: bool
    rule_ready: bool
```

`AmountFact` 增加可选 `readiness`，默认值必须兼容旧事实：

```text
旧事实无 readiness 时：
  concept 非 unknown -> semantic_ready/rule_ready 按原有字段判断
  concept 为 unknown  -> observed 或 structure_ready
```

`readiness` 只描述事实可用能力，不改变事实值、来源和业务结论。

### 3.3 事实准入规则

满足以下条件时生成 `AmountFact`：

1. `value` 已成功解析为 `Decimal`；
2. 金额原文、页码或位置、来源方法可追溯；
3. 金额不是 `/`、空值、纯破折号或明确无效文本；
4. 即使概念、期间、口径、币种或单位缺失，也保留事实并记录缺失字段。

满足以下条件时继续保留 `PendingAmount`：

1. 没有可解析数值；
2. 没有足够的来源证据；
3. 单元格无法确定属于哪个金额位置；
4. 当前来源存在冲突且不能确认哪个数值有效。

`PendingAmount` 不作为 L1/L2/L3 的平行事实输入，也不增加 `value` 后绕过
`AmountFact/FactBook`。

### 3.4 空概念的处理

禁止：

```text
concept_id = "unknown"
concept_kind = "canonical"
```

建议：

```text
concept_id = ""
concept_kind = "unresolved"
raw_identity = normalize(raw_label) 或其他稳定原文标识
```

原始标签身份可以用于 L2 精确匹配和诊断，但不得被 REL/MOV 当作 canonical 概念。

## 四、FactBook 改造

### 4.1 FactBook 仍是唯一事实索引

`FactBook` 继续接收 `FactCollection`，并增加结构索引：

```text
by_table_id
by_structure(table_id, column_index, row_index)
by_raw_label
by_note_reference
by_table_and_column
by_table_and_row
```

新增查询方法建议：

```python
facts_in_table(table_id)
facts_in_column(table_id, column_index)
facts_in_row(table_id, row_index)
structure_ready_facts()
semantic_ready_facts()
rule_ready_facts()
```

现有 `by_statement`、`by_scope`、`by_period`、`by_concept` 和 `FactKey` 保留，避免
破坏现有 L2/REL/MOV。

### 4.2 结构索引不能依赖 canonical 概念

结构索引必须按以下稳定字段建立：

```text
document_sha256
table_id
page
column_index
row_index
bbox
```

允许 `period/scope/currency/unit` 未知。维度是后续一致性校验条件，不是结构索引存在条件。

### 4.3 事实状态筛选

不同消费者使用不同视图：

| 消费者 | 最低能力 |
| --- | --- |
| 事实详情和诊断 | `observed` |
| L1 主表内部合计 | `structure_ready` |
| L3 附注内部合计 | `structure_ready` |
| L2 主表到附注 | `structure_ready + note reference/title evidence` |
| REL/MOV | `rule_ready` |

`FactBook.facts` 仍返回全部事实。各消费者必须显式选择最低能力视图，不得把所有未知事实
自动宣称为规则事实。

## 五、L1 降级匹配

### 5.1 输入

L1 输入仍然是 `FactBook`。

候选分组优先使用：

```text
table_id + column_index
```

同一物理列内再按 `row_index` 排序。`period/scope/currency/unit` 用于检查组内一致性：

1. 全部已知且一致：可正常计算；
2. 部分未知：保留候选，降低置信度，并写入 `dimension_unknown`；
3. 已知但冲突：不得计算，输出 `dimension_conflict`。

### 5.2 合计候选

L1 允许三类合计候选，优先级从高到低：

1. `explicit_role`：OCR/表格结构已标记为 `total` 或 `subtotal`；
2. `explicit_label`：原始标签规范化后精确命中合计、总计、小计等结构词；
3. `numeric_closure`：在同一表、同一物理列、连续行块内，唯一一组明细金额之和精确
   等于后续行金额。

`concept_id` 不参与候选是否成立。

`numeric_closure` 只能生成“结构候选合计”，不得自动生成 canonical 概念。检查证据必须写明：

```text
role_basis = numeric_closure
candidate_confidence
block_start_row
block_end_row
total_row
column_index
```

如果存在多个金额闭合块，返回 `candidate_ambiguous`，不得按金额大小、最近度或标签模糊
相似度选择。

### 5.3 明细边界

沿用现有结构规则：

1. 不跨表；
2. 不跨物理列；
3. 不跨显式上一个合计边界；
4. 遇空行、表头切换、段落切换或续页边界时停止；
5. 有父子结构时只取叶子行，父行不重复加入；
6. 组成项少于两个时，不直接判定通过或失败。

### 5.4 L1 输出

| 状态 | 条件 | 输出 |
| --- | --- | --- |
| `passed` | 存在合计和至少两个组成项，且同列金额相等 | 一致 |
| `failed` | 存在合计和组成项，但金额不相等 | 不一致 |
| `not_verifiable` | 合计存在，但组成项、列、边界或维度不能确认 | 无法核对 |
| `candidate_ambiguous` | 存在多个同样合理的合计/组成块 | 无法核对，保留候选 |
| `candidate_not_found` | 表内没有可成立的小计候选 | 表级缺口，不生成结论 |

`candidate_not_found` 表示“不理解小计”，不表示“不理解损益表”，也不得把该表从事实、
报表目录或诊断中删除。

## 六、L3 降级匹配

L3 复用 L1 的结构算术语义，但输入限定为附注事实。

### 6.1 附注识别的最低证据

满足任一条件即可进入 L3 候选：

1. `context_kind` 为 `note` 或 `note_continuation`；
2. `statement_type == "附注"`；
3. `source_type == "CITED_NOTE"`；
4. 表题或上下文路径包含明确附注编号。

canonical 概念缺失不阻止 L3 表内合计候选。

### 6.2 L3 限制

1. 不跨附注表；
2. 不跨附注子表；
3. 不跨列期间；
4. 续表只有在表头、列结构和附注上下文一致时才合并；
5. 多子表无法确定归属时输出 `table_context_ambiguous`。

### 6.3 L3 输出

输出状态与 L1 一致。无法识别附注上下文时输出缺口，不得把已知附注金额从 FactBook 删除。

## 七、L2 降级匹配

### 7.1 候选生成

以下事实可成为 L2 主表候选：

1. 已有可靠 `note_reference`；
2. 原始行标签包含可解析附注号；
3. 表级或行级结构明确指向附注；
4. 报表标题和表题可以唯一建立主表上下文。

L2 不要求 `concept_id` 已知。

### 7.2 目标匹配证据顺序

建议按以下顺序收集证据：

1. 附注编号父号、子号精确匹配；
2. 原始行标签规范化后精确匹配；
3. 表题或附注标题规范化后精确匹配；
4. `period/scope/currency/unit` 已知时必须一致；
5. canonical 概念一致作为附加增强证据；
6. 表格物理位置只用于缩小候选，不用于替代语义身份。

L2 规则：

1. 唯一目标且金额可对齐：`passed/failed`；
2. 多目标且无唯一证据：`MULTIPLE_TARGETS`；
3. 有主表候选但无附注目标：`TARGET_NOT_FOUND`；
4. 只有金额接近、没有标签/注号/表题证据：`NOT_VERIFIABLE_AMOUNT_ONLY`；
5. 概念未知但原始标签、注号和维度唯一：允许匹配；
6. 不得用金额最接近度选择目标。

### 7.3 L2 输出

每个 L2 候选都必须产出一条检查：

```text
passed
failed
not_verifiable
```

缺口记录原因和候选 ID。未解析候选不能从检查列表中静默删除。

## 八、状态、指标与投影

### 8.1 事实状态指标

新增事实能力统计：

```text
observed_fact_count
structure_ready_fact_count
semantic_ready_fact_count
rule_ready_fact_count
```

`fact_count` 继续表示 FactBook 中的 `AmountFact` 总数，不表示“全部规则可用事实数”。

### 8.2 检查状态指标

每一层固定输出：

```text
candidates
generated
passed
failed
not_verifiable
not_applicable
```

`candidate_not_found` 进入层缺口统计，不进入 `generated` 冒充检查。

### 8.3 警告语义

```text
facts == 0:
  未解析出可进入 FactBook 的金额事实。

facts > 0 and checks == 0:
  已生成 AmountFact，但未形成可执行的 L1/L2/L3 候选。

facts > 0 and checks > 0:
  正常展示检查结果和无法核对项。
```

不得再把 `concept_unknown` 导致的零检查表述为“未生成规则事实”。

## 九、代码边界

### 9.1 允许修改

| 文件 | 修改内容 |
| --- | --- |
| `audit_core/facts.py` | `AmountFact` 能力描述、序列化兼容、事实状态 |
| `audit_core/extractor/facts.py` | 去除全字段完整才生成事实的准入条件，保留缺失原因 |
| `audit_core/organizer/fact_book.py` | 新增表、行、列、原始标签和 Readiness 索引 |
| `audit_core/organizer/verification/structure.py` | L1/L2/L3 从结构就绪事实生成候选 |
| `audit_core/organizer/table_relation_checks.py` | 复用并泛化现有连续块、同列和合计边界算法 |
| `audit_core/organizer/verification/models.py` | 候选角色依据、置信度和降级状态 |
| `audit_core/organizer/verification/check_factories.py` | 输出结构候选证据和缺口原因 |
| 相关测试文件 | 单元、契约、架构和回归测试 |

### 9.2 禁止修改

1. 不把 `generic.tables` 或 `generic.amount_cells` 绕过 `FactBook` 直接传给
   `DataOrganizer`；
2. 不在 application 层新增第二套结构事实拼装；
3. 不让 L1/L3 直接读取 `PendingAmount`；
4. 不删除现有 REL/MOV 执行路径；
5. 不改变公共 API 顶层入口；
6. 不把 `concept_id` 猜成最相似术语后标为 canonical。

### 9.3 配置

建议新增 `config/verification_policy.json`，至少包含：

```json
{
  "schema_version": 1,
  "facts": {
    "allow_incomplete": true,
    "require_value_for_fact": true
  },
  "l1_l3": {
    "allow_numeric_closure": true,
    "min_components": 2,
    "default_tolerance": "1",
    "require_physical_column": true,
    "dimension_unknown_policy": "allow_with_review"
  },
  "l2": {
    "allow_raw_label_exact": true,
    "allow_title_exact": true,
    "amount_only_match": false
  }
}
```

配置只控制通用策略，不包含发行人、页码、表号或金额。

## 十、正例、负例和不适用例

### 10.1 正例

1. 三个事实的概念均为空，但同表同列存在 `60 + 40 = 100`，合计行有 `subtotal` 结构角色：
   生成 L1 一致检查。
2. 合计行没有结构标签，但同列连续明细唯一闭合为 `60 + 40 = 100`：
   生成 `numeric_closure` L1 候选，并标记角色依据。
3. 主表原始标签“保险服务收入”和附注原始标签规范化后完全相同，注号、期间、口径一致，
   concept 均为空：允许 L2 金额比较。
4. 附注表无 canonical 概念，但表内连续明细唯一闭合：生成 L3 候选。

### 10.2 负例

1. 同一列有两个不同连续块都能闭合：`candidate_ambiguous`，不选择其中一个。
2. 表内只有金额、没有行号或列号：不进入 L1，记录 `structure_incomplete`。
3. 主表标签和附注标签不一致，只有金额接近：`NOT_VERIFIABLE_AMOUNT_ONLY`。
4. 同一附注号下存在多个同名目标：`MULTIPLE_TARGETS`。
5. 期间或口径已知但冲突：不得通过结构闭合绕过冲突。

### 10.3 不适用例

1. `/`、纯破折号和空金额不是数值事实；
2. 非金额列中的年份、附注号和页码不进入 L1/L3 金额候选；
3. 无法确认表归属的孤立 OCR 数字不生成结构结论。

## 十一、测试门

### 11.1 契约和单元

1. 有数值、无概念的事实进入 `AmountFact` 和 `FactBook`；
2. 缺失字段进入 `FactReadiness.field_status` 和 `missing_fields`；
3. 旧版事实 JSON 无 `readiness` 时仍可读取；
4. 空白概念不会被标记为 canonical；
5. `FactBook` 表、行、列和原始标签索引稳定；
6. `rule_ready_facts()` 不包含缺失关键语义的事实。

### 11.2 L1/L3

1. 概念未知、结构角色明确的小计可以通过或失败；
2. 概念未知、无显式小计标签但唯一数值闭合时生成候选；
3. 多个闭合块返回 `candidate_ambiguous`；
4. 缺组成项返回 `not_verifiable`；
5. 缺行号或列号返回 `structure_incomplete`；
6. 维度未知允许计算并标记 review；
7. 维度冲突禁止计算；
8. L3 不跨附注子表或列。

### 11.3 L2

1. 概念未知但原始标签、注号、表题和维度唯一时允许匹配；
2. 候选多目标时输出 `MULTIPLE_TARGETS`；
3. 查找不到目标时输出 `TARGET_NOT_FOUND`；
4. 只有金额接近时输出 `NOT_VERIFIABLE_AMOUNT_ONLY`；
5. 每个 L2 候选都有对应检查，不得静默删除。

### 11.4 集成和回归

1. legacy REL/MOV 对完整事实的检查数、结论和 fingerprint 不下降；
2. achieve 对完整事实不重复生成同一检查；
3. 中国太平任务中已解析金额进入 `FactBook`，`fact_count > 0`；
4. 若表、行、列仍不可靠，允许 L1/L3 输出 `structure_incomplete`，但不得回到零事实；
5. 19 份年报全量回归不得出现完整事实检查静默丢失；
6. 生产代码和配置中不出现发行人名称、固定页码、表号或样本金额特例。

## 十二、默认行为、兼容和回滚

1. `AmountFact` 新字段只追加，默认值兼容旧 artifact；
2. `FactBook` 现有公开属性和 `FactKey` 语义保持不变；
3. 完整事实继续满足原 `semantic_ready/rule_ready` 条件；
4. 不完整事实只对 L1/L3 和带足够证据的 L2 开放；
5. legacy 规则执行器必须显式筛选 `rule_ready_facts()`；
6. 配置项可关闭不完整事实准入，回退到当前严格模式；
7. 回滚点为本方案代码基线 `f40a8d3`；
8. 回滚不删除本方案文档和后续测试报告。

## 十三、实施批次

### 批次 1：事实能力契约

1. 增加 `FactReadiness` 和兼容序列化；
2. `facts_from_cells()` 允许已解析金额在概念等字段缺失时生成 `AmountFact`；
3. 保留缺失原因和字段状态；
4. legacy 消费者继续只读取 `rule_ready`；
5. 本批次不启用 L1/L2/L3 新候选，只做契约和回归验证。

### 批次 2：FactBook 结构索引

1. 增加表、行、列、原始标签和 Readiness 索引；
2. 增加结构就绪、语义就绪和规则就绪视图；
3. 保持现有语义候选选择逻辑不变；
4. 覆盖缺字段、索引唯一性、旧 artifact 读取测试。

### 批次 3：L1/L3 降级

1. 让 `build_structural_total_checks()` 接受结构就绪事实；
2. 复用连续块、同列和合计边界算法；
3. 增加 `numeric_closure`、候选歧义和结构缺口；
4. 确保每个候选输出检查或明确层缺口。

### 批次 4：L2 降级

1. 增加原始标签和表题规范化匹配；
2. 概念缺失时按注号、标签、标题和维度匹配；
3. 保持“仅金额不能选目标”；
4. 增加候选无法唯一匹配时的正式检查。

### 批次 5：指标、诊断和提示

1. 增加四类 Readiness fact count；
2. 区分 `candidate_not_found`、`structure_incomplete` 和 `not_verifiable`；
3. 修正 `analysis_warning`；
4. 更新 Web/Excel 诊断字段，不改变业务页签。

## 十四、完成条件

1. `AmountFact/FactBook` 仍是后续处理唯一总输入；
2. 已解析金额不因 `concept_unknown` 被排除出 FactBook；
3. L1/L3 不依赖 canonical 概念即可生成小计候选；
4. L2 在原始标签、注号和表题证据足够时可降级匹配；
5. 每个候选都有 `一致/不一致/无法核对` 之一，或者进入明确的层缺口；
6. 小计未识别只影响小计候选，不影响报表、事实和表级诊断的存在；
7. REL/MOV 继续只使用完整语义事实，结果无回归；
8. 单元测试、架构测试、定向真实文件和全量回归通过；
9. 每个实施批次独立验证和提交，不把无关改动混入同一提交。
