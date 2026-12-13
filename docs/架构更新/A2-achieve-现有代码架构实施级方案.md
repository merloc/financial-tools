# A2 achieve：现有代码架构上的 L1/L2/L3 实施级方案

- 文档日期：2026-12-13
- 分支：`achieve`
- 前置文档：`docs/架构更新/A1-achieve-隐藏REL-MOV并专注L1L2L3实施方案.md`
- 文档性质：实施级方案，说明“在现有代码里怎么改”，不直接提交代码
- 核心约束：保留现有 `ResultProducer -> DataOrganizer -> UnifiedResultEnvelope -> QueryService -> ViewModel -> Web/Excel` 主架构，只增加执行策略、结构评估、Producer 工厂和投影工厂
- 通用性约束：面向任意年报，不做公司、年份、页码、表号、坐标、文件路径特化，也不做“19 份年报”特化

## 〇、一页结论

这份方案不新建第二套软件，也不把现有 `audit_core` 推倒重来。它只做五件事：

1. **在组合根选择执行策略**：`legacy` 继续跑现有 REL/MOV 全量逻辑，`achieve` 只装配 L1/L2/L3 三个 Producer。
2. **把结构评估从关系执行中拆出来**：先生成一份只包含表格结构、合计行、附注目标和附注合计的 `StructuralEvaluation`，L1/L2/L3 都从这份结构事实投影，不再从 REL 结果反推。
3. **用工厂收敛差异**：执行策略工厂、Producer 注册表、Check 工厂、Coverage 工厂、Export 工厂、ViewModel 工厂各自负责一件事，不在 evaluator 里散落 `if achieve`。
4. **把“无法核对”变成一等结果**：每个 L1/L2/L3 候选都必须产出一条检查；缺口只做补充诊断，不能替代检查，也不能被静默丢弃。
5. **把日志改成策略投影**：`DataOrganizer.run()` 只调用 `execution_strategy.report_logs()`；legacy 保持按 `kind` 的事件，achieve 只发 L1/L2/L3 聚合事件；任务摘要和诊断导出都带层级计数。

| 类别 | 处理方式 |
| --- | --- |
| 保留 | `AmountFact`、`FactBook`、`FactCollection`、`UnifiedResultEnvelope`、`QueryService`、`ResultItemView`、`DetailView`、Web/Excel 主链路 |
| 新增 | `audit_core/organizer/verification/` 执行策略、L1/L2/L3 Producer 与日志投影 |
| 改造 | `DataOrganizer` 改为持有 `ExecutionStrategy`；`table_relations` 拆出结构评估；`CheckResult` 增加显式 `check_level` |
| 冻结 | 现有 REL/MOV evaluator 逻辑保持可运行，只由 `LegacyExecutionStrategy` 装配 |
| 禁止 | UI 只隐藏但后台仍执行、执行后过滤、按标题/`display_id`/`category` 猜层级、金额最近匹配、静默丢弃未解析 L2、日志按 `kind` 冒充层级 |

## 一、当前 `achieve` 代码基线

### 1.1 现有调用链

```text
DataOrganizerProducer
  -> DataOrganizer.__init__
       -> load_reconciliation_items()                 # 无条件加载 161 条语义范表
       -> load_relation_rules() / executable_rules_from_catalog()
       -> validate_executable_rules()
  -> DataOrganizer.run()
       -> RuleExecutor.execute()
            -> evaluate_relations()                   # REL
            -> evaluate_notes()                       # L2 候选
            -> evaluate_note_internal()               # L3 候选
            -> evaluate_movements()                   # MOV
       -> build_catalog()
       -> build_coverage()                            # 语义范表覆盖
       -> evaluate_table_relations(relation_checks=checks)
            -> 结构合计 + REL 合计合并
       -> UnifiedResultEnvelope
```

关键文件：

| 文件 | 当前职责 | 关键问题 |
| --- | --- | --- |
| `audit_core/organizer/producer.py` | 组合 `DataOrganizer` | 没有执行档位入口 |
| `audit_core/organizer/pipeline.py` | 初始化语义范表、执行四族、组装 envelope | `__init__` 强依赖 161 条语义范表 |
| `audit_core/organizer/rules/executor.py` | 硬编码执行 REL/L2/L3/MOV | 四族写死，无法按计划装配 |
| `audit_core/organizer/table_relations.py` | 表格关系与合计报告 | `relation_checks` 会并入主表合计 |
| `audit_core/organizer/table_relation_checks.py` | 结构合计算法 | 输出是 `dict`，数值被转成字符串 |
| `audit_core/organizer/notes.py` | L2/L3 检查 | `include_unresolved=False` 时未解析 L2 被移出结果列表 |
| `audit_core/organizer/note_relation_resolver.py` | 另一套 L2 解析与 usage ledger | 与 `evaluate_notes` 并存，语义不完全一致 |
| `audit_core/contracts/results.py` | `CheckResult` | 没有 `check_level`/`check_domain` |
| `application/query_service.py` | 结果投影与编号 | 全局编号，且在过滤之前分配 |
| `presentation/excel_export.py` | Excel 导出 | 按 `section` 硬编码“数字核对/合理性分析” |
| `web/index.html`、`web/main.js` | 页面页签 | 顶级页签硬编码为“数字核对/合理性分析” |

### 1.2 现有 `DataOrganizer` 的实际耦合点

`DataOrganizer.__init__` 当前无条件做三件事：

```python
self.rule_items, self.reconciliation_catalog_meta = load_reconciliation_items()
...
validate_executable_rules(self.rule_items, self.rules)
```

这意味着只要实例化 `DataOrganizer`，achieve 模式也会加载并校验 161 条语义范表。它不是“不执行 REL/MOV”，而是“仍然依赖 REL/MOV 的语义资产”。

### 1.3 现有 `RuleExecutor` 的实际耦合点

`RuleExecutor.execute` 当前按固定顺序直接调用四个 evaluator：

```python
relation_checks, ... = evaluate_relations(...)
note_checks, ... = evaluate_notes(...)
note_internal_checks, ... = evaluate_note_internal(...)
movement_checks, ... = evaluate_movements(...)
```

没有计划对象、没有注册表、没有可替换的执行策略。想只跑 L1/L2/L3，只能在 evaluator 内部加开关，或者复制一份执行器；两者都会产生 shortcut。

### 1.4 现有 `evaluate_table_relations` 的实际风险

`evaluate_table_relations` 同时做四件事：

1. 结构主表合计：`_sum_check_rows(main_only=True, allow_inference=True)`
2. REL 合计：`_relation_total_rows(relation_checks, ...)`
3. 合并：`_merge_table_total_checks(explicit, relation)`
4. 附注内部合计、主表附注 usage、缺口台账

在 achieve 模式下，如果继续沿用这条链路，REL 生成的合计行会通过 `relation_total_checks` 混进主表合计。即使 L1 看起来“有结果”，也可能有一部分来自 REL，而不是结构算术。这是 L1 语义被污染的风险。

### 1.5 现有结果契约与编号的现实

`CheckResult` 当前没有层级字段。`QueryService._numbered_items` 对所有 `envelope.checks` 统一编号：

```python
number = len(items) + 1
item = ResultItemView.from_check(check, number)
```

编号发生在 section/level 过滤之前，所以 L1/L2/L3 会共用一条全局序号；用户看到的“18 开始”就是这种全局编号的结果。只在展示层重新 `enumerate` 又会造成列表编号和详情编号不一致。

### 1.6 现有 L2 的两套实现

当前至少存在两套主表到附注的解析：

- `notes.evaluate_notes()`：以 `book.unique()` 为核心，未解析项在 `include_unresolved=False` 时进入 `gaps`，不进入 `checks`。
- `note_relation_resolver.build_main_note_rows()`：以 `resolve_note_reference()`、`select_note_target()`、`compare_note_target()`、`diagnose_note_gap()` 为核心，产出 usage ledger 和部分 check row。

两套实现的候选键、缺口分类和覆盖口径不同。achieve 模式必须选定一套作为 L2 唯一事实来源，否则“无法核对”的数量和原因会随入口不同而变化。

## 二、目标架构：保留主链，增加执行策略

### 2.1 总体结构

```text
DataOrganizerProducer(profile)
  -> build_execution_strategy(profile)
       -> LegacyExecutionStrategy        # 现有 REL/L2/L3/MOV
       -> VerificationExecutionStrategy  # 只装配 L1/L2/L3
  -> DataOrganizer(execution_strategy)
       -> execution_strategy.execute(book)
       -> execution_strategy.table_relations(book, checks)
       -> execution_strategy.build_coverage(...)
       -> execution_strategy.report_logs(run, coverage, emitter)
       -> execution_strategy.build_diagnostics(...)
  -> UnifiedResultEnvelope
       -> QueryService
       -> ViewModel
       -> Web / Excel
```

这不是第二套软件。`UnifiedResultEnvelope`、`FactBook`、`AmountFact`、`QueryService`、`ViewModel`、Web 和 Excel 都继续使用。新增的只是 `DataOrganizer` 内部的执行策略与 Producer 层。

### 2.2 依赖方向

```text
verification/
  models.py        <- 只依赖 audit_core.facts / contracts
  structure.py     <- 复用 organizer 现有结构索引，不依赖 REL/MOV
  producers/       <- 只依赖 structure + models + contracts
  plan.py          <- 只依赖 producers 注册表
  strategy.py      <- 组合 plan + structure + coverage，不依赖 REL/MOV
  legacy.py        <- 唯一允许依赖 RuleExecutor / evaluate_relations / evaluate_movements
  logging.py       <- 只依赖 CheckResult、coverage 与 observability，不依赖 plan/producers/REL/MOV
```

`producers/` 不允许导入 `relations.py`、`movement.py`、`rules/executor.py`。这条依赖规则由测试守护。

## 三、新增包结构

```text
audit_core/organizer/verification/
  __init__.py
  models.py                  # VerificationLevel、StructuralTotalCheck、NoteResolution、ProducerResult、VerificationGap
  structure.py               # StructuralEvaluationBuilder，唯一结构事实入口
  plan.py                    # Producer 注册表、VerificationPlan、ACHIEVE_PLAN
  executor.py                # VerificationExecutor，按 plan 通用执行
  strategy.py                # VerificationExecutionStrategy
  legacy.py                  # LegacyExecutionStrategy（包装现有 RuleExecutor）
  coverage.py                # VerificationCoverageFactory
  diagnostics.py             # VerificationDiagnosticsFactory
  logging.py                 # ExecutionLogReporter：legacy/achieve 日志投影
  projection.py              # 按层级编号、按层级分组
  note_needs.py              # L2 参考需求枚举与去重
  producers/
    __init__.py
    l1_main_total.py         # 主表内部合计
    l2_main_note.py          # 主表到附注
    l3_note_total.py         # 附注内部合计
  check_factories.py         # StructuralTotalCheck/NoteResolution -> CheckResult
```

现有文件不删除。下面是改造点：

- `pipeline.py`：`DataOrganizer` 持有 `ExecutionStrategy`，不再直接构造 `RuleExecutor`。
- `producer.py`：增加 `profile` 参数，调用 `build_execution_strategy()`。
- `table_relations.py`：拆出 `build_structural_evaluation()`，保留 `evaluate_table_relations()` 作为 legacy facade。
- `rules/executor.py`：保持原样，由 `LegacyExecutionStrategy` 包装。
- `contracts/results.py`：增加 `check_level`、`check_domain`。

## 四、核心契约

### 4.1 层级与域

```python
# audit_core/organizer/verification/models.py
from typing import Literal

VerificationLevel = Literal["L1", "L2", "L3"]
CHECK_DOMAIN_DATA_VERIFICATION = "data_verification"
```

写入 `CheckResult` 时：

```python
check_level="L1" | "L2" | "L3"
check_domain="data_verification"
```

禁止从以下字段推断层级：

- `title`
- `category`
- `kind`
- `display_id`
- `metadata` 中的自由文本

层级只能由 Producer 在构造 `CheckResult` 时显式写入。这是契约，不是约定。

### 4.2 结构事实模型

```python
# audit_core/organizer/verification/models.py
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

@dataclass(frozen=True)
class StructuralTotalCheck:
    family_id: str
    table_id: str
    total: AmountFact
    components: tuple[AmountFact, ...]
    component_source: str          # declared | inferred | none
    inference_reason: str
    calculated: Decimal | None
    difference: Decimal | None
    status: str                    # passed | failed | not_verifiable
    missing_reasons: tuple[str, ...]
    evidence_pages: tuple[int, ...] = ()

@dataclass(frozen=True)
class NoteResolution:
    main: AmountFact
    note_reference: str
    reference: Any                 # NoteReferenceResolution
    selection: Any                 # NoteTargetSelection
    comparison: Any                # NoteComparisonResult
    gap: Any                       # NoteGapResult
    main_family_id: str
    note_family_id: str
    match_basis: str               # prebound_link / note_path_unique / exact_key / ...

@dataclass
class StructuralEvaluation:
    book: FactBook
    families: dict[str, TableFamily]
    facts_by_family: dict[str, list[AmountFact]]
    fact_by_id: dict[str, AmountFact]
    main_facts: list[AmountFact]
    note_facts: list[AmountFact]
    main_total_checks: list[StructuralTotalCheck]       # L1 输入
    note_total_checks: list[StructuralTotalCheck]       # L3 输入
    note_resolutions: list[NoteResolution]              # L2 输入
    usage_rows: list[dict[str, Any]]                    # 诊断 ledger
    table_catalog: list[dict[str, Any]]
    diagnostics: dict[str, Any]
```

`StructuralEvaluation` 是 L1/L2/L3 的唯一结构事实来源。它只包含表格结构、合计行、附注目标和附注合计，不包含任何 REL/MOV 结果。

### 4.3 Producer 契约

```python
# audit_core/organizer/verification/models.py
from typing import Protocol

@dataclass(frozen=True)
class VerificationGap:
    level: VerificationLevel
    reason_code: str
    reason: str
    main_fact_id: str = ""
    total_fact_id: str = ""
    note_reference: str = ""
    candidate_fact_ids: tuple[str, ...] = ()
    details: tuple[str, ...] = ()

@dataclass(frozen=True)
class ProducerResult:
    level: VerificationLevel
    checks: list[CheckResult]
    gaps: list[VerificationGap]
    metrics: dict[str, Any]

class CheckProducer(Protocol):
    level: VerificationLevel
    def produce(self, evaluation: StructuralEvaluation) -> ProducerResult:
        ...
```

约束：

- `checks` 是用户可见结果，必须覆盖该层级的全部候选。
- `gaps` 只做诊断和覆盖原因，不能替代 `checks`。
- `metrics` 必须包含 `candidates/generated/passed/failed/not_verifiable`，供覆盖工厂核对。
- Producer 不读取 `source_id`/`source_name` 之外的外部状态，不做公司/年份/页码判断。

### 4.4 计划与注册表

```python
# audit_core/organizer/verification/plan.py
from dataclasses import dataclass
from typing import Callable, Iterable

ProducerFactory = Callable[[], CheckProducer]

PRODUCER_FACTORIES: dict[str, ProducerFactory] = {
    "L1": L1MainTotalProducer,
    "L2": L2MainNoteProducer,
    "L3": L3NoteTotalProducer,
}

@dataclass(frozen=True)
class VerificationPlan:
    name: str
    producers: tuple[CheckProducer, ...]

    @property
    def levels(self) -> tuple[str, ...]:
        return tuple(producer.level for producer in self.producers)

def create_plan(name: str, levels: Iterable[VerificationLevel]) -> VerificationPlan:
    ordered = tuple(levels)
    if len(set(ordered)) != len(ordered):
        raise ValueError(f"duplicate verification level: {ordered}")
    unknown = set(ordered) - set(PRODUCER_FACTORIES)
    if unknown:
        raise ValueError(f"unknown verification level: {sorted(unknown)}")
    return VerificationPlan(
        name=name,
        producers=tuple(PRODUCER_FACTORIES[level]() for level in ordered),
    )

ACHIEVE_PLAN = create_plan("achieve", ("L1", "L2", "L3"))
```

`ACHIEVE_PLAN` 是一个数据对象，不是条件分支。REL/MOV 不在计划里，所以根本不会被实例化或调用。

### 4.5 执行策略契约

```python
# audit_core/organizer/verification/strategy.py
@dataclass
class ExecutionRunResult:
    checks: list[CheckResult]
    candidate_decisions: list[Any]
    relation_gaps: list[dict[str, Any]]
    note_gaps: list[dict[str, Any]]
    ledger: list[dict[str, Any]]
    ledger_summary: dict[str, Any]
    level_metrics: dict[str, dict[str, Any]]
    gaps: list[VerificationGap]
    evaluation: StructuralEvaluation | None = None

class ExecutionStrategy(Protocol):
    name: str

    def execute(self, book: FactBook, *, source_id: str, source_name: str) -> ExecutionRunResult:
        ...

    def table_relations(self, book: FactBook, *, checks: list[CheckResult],
                        source_id: str, source_name: str,
                        evaluation: StructuralEvaluation | None = None) -> TableRelationReport:
        ...

    def build_coverage(self, collection: FactCollection, catalog: list[dict[str, Any]],
                       checks: list[CheckResult], table_report: TableRelationReport,
                       run: ExecutionRunResult) -> dict[str, Any]:
        ...

    def report_logs(self, run: ExecutionRunResult, coverage: dict[str, Any],
                    emitter: LogEmitter | None) -> None:
        ...

    def build_diagnostics(self, collection: FactCollection, checks: list[CheckResult],
                          run: ExecutionRunResult, table_report: TableRelationReport,
                          stage: str) -> dict[str, Any]:
        ...
```

`LegacyExecutionStrategy` 和 `VerificationExecutionStrategy` 各自实现这套契约，并把 `report_logs()` 委托给各自的 `ExecutionLogReporter`。`DataOrganizer` 只认策略，不认具体族，也不按 `check.kind` 发日志。

### 4.6 执行策略工厂

```python
# audit_core/organizer/verification/strategy.py
def build_execution_strategy(
    profile: str,
    *,
    rules_path: str | None = None,
    movement_threshold: Decimal = Decimal("1"),
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
) -> ExecutionStrategy:
    if profile == "achieve":
        return VerificationExecutionStrategy(
            plan=ACHIEVE_PLAN,
            builder=StructuralEvaluationBuilder(gap_taxonomy_policy=gap_taxonomy_policy),
            coverage_factory=VerificationCoverageFactory(),
            diagnostics_factory=VerificationDiagnosticsFactory(),
            log_reporter=VerificationLogReporter(
                plan_name=ACHIEVE_PLAN.name,
                producer_count=len(ACHIEVE_PLAN.producers),
                semantic_catalog_loaded=False,
            ),
        )
    if profile == "legacy":
        rule_items, catalog_meta = load_reconciliation_items()
        rules, rules_meta = load_rules(rules_path, rule_items, catalog_meta)
        validate_executable_rules(rule_items, rules)
        return LegacyExecutionStrategy(
            rule_items=rule_items,
            rules=rules,
            rules_meta=rules_meta,
            catalog_meta=catalog_meta,
            movement_threshold=movement_threshold,
            gap_taxonomy_policy=gap_taxonomy_policy,
            log_reporter=LegacyLogReporter(),
        )
    raise ValueError(f"unsupported execution profile: {profile}")
```

这是整个代码库中**唯一**按 `profile` 分支的地方。evaluator、producer、query、export 内部都不允许出现 `if achieve`。

## 五、`DataOrganizer` 的改造

### 5.1 改造前

```python
class DataOrganizer:
    def __init__(self, ...):
        self.rule_items, self.reconciliation_catalog_meta = load_reconciliation_items()
        ...
        self.rules = ...
        validate_executable_rules(...)

    def run(...):
        execution = RuleExecutor(self.rules, ...).execute(...)
        ...
        table_relations = evaluate_table_relations(..., relation_checks=checks, ...)
```

### 5.2 改造后

```python
class DataOrganizer:
    def __init__(self, terminology: Any = None, *,
                 execution_strategy: ExecutionStrategy | None = None,
                 gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        self.terminology = terminology
        self.execution_strategy = execution_strategy or build_execution_strategy(
            "legacy", gap_taxonomy_policy=gap_taxonomy_policy,
        )

    def run(self, collection: FactCollection, *, task_id: str, source: dict[str, Any],
            stage: str = "reconciliation", ...):
        book = FactBook(collection)
        source_id = str(source.get("id") or "")
        source_name = str(source.get("name") or "")

        if stage != "extraction":
            run = self.execution_strategy.execute(
                book, source_id=source_id, source_name=source_name,
            )
        else:
            run = ExecutionRunResult.empty()

        checks = run.checks
        catalog = build_catalog(collection.facts, checks=checks)
        table_relations = self.execution_strategy.table_relations(
            book, checks=checks, source_id=source_id, source_name=source_name,
            evaluation=run.evaluation,
        )
        coverage = self.execution_strategy.build_coverage(
            collection, catalog, checks, table_relations, run,
        )
        self.execution_strategy.report_logs(run, coverage, emitter)
        organizer_diagnostics = self.execution_strategy.build_diagnostics(
            collection, checks, run, table_relations, stage,
        )
        ...
```

`DataOrganizer` 在 envelope metadata 中写入 `"execution_profile": self.execution_strategy.name`。该字段应在 `**dict(metadata or {})` 之后写入，保证档位不被调用方覆盖。诊断日志、任务摘要和前端都从该字段读取档位，不从 `kind`、`title` 或事件形状反推。

关键变化：

- `DataOrganizer.__init__` 不再加载语义范表。
- `run()` 不再直接构造 `RuleExecutor`，也不再直接调用 `evaluate_table_relations`。
- `stage == "extraction"` 仍保持现有 facts-only 行为。
- `run()` 内部没有 `if achieve`；差异全部在策略对象里。
- `run()` 不再按 `check.kind` 发 `analysis.check_group_completed`；日志统一由 `execution_strategy.report_logs()` 发出。
- legacy 的日志事件、顺序和旧字段保持不变；achieve 只发 L1/L2/L3 聚合事件。
- `analysis.summary` 仍由 `AnalysisStage.emit_summary()` 发出，因为它还需要提取阶段数据；它只发聚合摘要，不按每条 check 打日志。

### 5.3 Producer 入口

```python
class DataOrganizerProducer:
    def __init__(self, terminology: Any = None, *, profile: str = "legacy",
                 rules_path: str | None = None,
                 gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        strategy = build_execution_strategy(
            profile, rules_path=rules_path,
            gap_taxonomy_policy=gap_taxonomy_policy,
        )
        self.organizer = DataOrganizer(terminology, execution_strategy=strategy)

    def produce(self, context: ProcessingContext,
                emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        return self.organizer.produce(context, emitter=emitter)
```

默认仍是 `legacy`，所以现有调用点和测试不需要改。achieve 分支只在组合根把默认档位改成 `achieve`，不在业务代码里写死。

## 六、结构评估：L1/L2/L3 的唯一事实入口

### 6.1 为什么必须先做结构评估

现有 `evaluate_table_relations` 把“结构合计”“REL 合计”“附注 usage”“缺口台账”揉在一个函数里。achieve 需要的是前一半，不需要 REL 合计。正确做法不是加 `if achieve`，而是把前半部分抽成独立对象。

### 6.2 `StructuralEvaluationBuilder`

```python
# audit_core/organizer/verification/structure.py
class StructuralEvaluationBuilder:
    def __init__(self, *, gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        self.gap_taxonomy_policy = gap_taxonomy_policy or DEFAULT_GAP_TAXONOMY_POLICY

    def build(self, book: FactBook, *,
              table_catalog: Iterable[dict[str, Any]] | None = None) -> StructuralEvaluation:
        facts = list(book.facts)
        catalog = list(table_catalog if table_catalog is not None
                       else book.collection.diagnostics.get("table_catalog") or [])
        families, facts_by_family, family_by_fact_id = _build_families(facts, catalog)
        main_facts = [
            fact for fact in facts
            if _statement(fact) in MAIN_STATEMENTS and not _is_note_fact(fact)
        ]
        note_facts = [fact for fact in facts if _is_note_fact(fact)]

        main_total_checks = build_structural_total_checks(
            facts_by_family, fact_by_id, main_only=True, allow_inference=True,
        )
        note_total_checks = build_structural_total_checks(
            facts_by_family, fact_by_id, note_only=True, allow_inference=True,
        )
        note_resolutions = build_note_resolutions(
            book, main_facts, note_facts, family_by_fact_id,
            families, facts_by_family,
            gap_taxonomy_policy=self.gap_taxonomy_policy,
        )
        usage_rows = [resolution_to_usage_row(item) for item in note_resolutions]
        ...
        return StructuralEvaluation(...)
```

`build_structural_total_checks` 是现有 `build_sum_check_rows` 的 typed 版本：

- 保留现有 `component_fact_ids` 优先、结构推断兜底、父子去重、段落边界逻辑。
- 输出 `Decimal`，不再在中间层转字符串。
- 现有 `build_sum_check_rows` 变成 `StructuralTotalCheck -> dict` 的 legacy 投影适配器。

### 6.3 结构推断的边界

允许的结构信号：

- 同一 `table_family_id`
- 同一 `table_id`
- 同一金额列 `column_index`
- 同一 `scope/period/currency/unit`
- 行在合计行之前
- 上一个合计/小计行之后的连续块
- 声明式 `component_fact_ids`
- 父子行 `parent_row`

禁止的信号：

- 金额最接近
- 行名相似度阈值
- 跨表、跨列、跨期间、跨口径、跨币种、跨单位
- 公司/年份/页码/表号/坐标特判

如果结构块内出现多个非父子合计行，直接 `not_verifiable`，原因是 `component_hierarchy_ambiguous`；不得随便选一个。

## 七、L1 Producer：主表内部合计

### 7.1 输入与输出

- 输入：`evaluation.main_total_checks`
- 输出：每个主表 `total/subtotal` 行一条 `CheckResult`，`check_level="L1"`
- 不读取 REL 检查，不读取 `relation_checks`

### 7.2 检查构造

```python
class L1MainTotalProducer:
    level = "L1"

    def produce(self, evaluation: StructuralEvaluation) -> ProducerResult:
        checks = [
            structural_total_to_check(
                row,
                level="L1",
                kind="numeric_reconciliation",
                category="主表内部勾稽",
                source_id=...,
                source_name=...,
            )
            for row in evaluation.main_total_checks
        ]
        gaps = [
            structural_total_to_gap(row, level="L1")
            for row in evaluation.main_total_checks
            if row.status == "not_verifiable"
        ]
        return ProducerResult(
            level="L1",
            checks=checks,
            gaps=gaps,
            metrics=level_metrics(checks, len(evaluation.main_total_checks)),
        )
```

### 7.3 结论映射

| 结构状态 | `conclusion` | `resolution_status` |
| --- | --- | --- |
| `passed` | `一致` | `CONFIRMED` |
| `failed` | `不一致` | `CONFIRMED` |
| `not_verifiable` | `无法核对` | 首个 `missing_reason` |

`not_verifiable` 时：

- `calculated=None`
- `difference=None`
- `metadata["missing_reasons"]` 保留全部原因
- 仍然生成 `CheckResult`，不能只放进 gaps

### 7.4 证据与公式

- `evidence`: `total`（role=`total`）+ 每个 component（role=`component`）
- `formula`: `sum(components)`，并在 `metadata` 记录 `component_source` 和 component fact ids
- `metadata`: `table_family_id`、`table_id`、`total_fact_id`、`component_fact_ids`、`tolerance`、`check_domain`
- `key`: 由 `source_id + total_fact_id + "L1"` 生成稳定 key

### 7.5 覆盖口径

- `candidates`: `len(evaluation.main_total_checks)`
- `generated`: `len(checks)`，必须等于 `candidates`
- `passed/failed/not_verifiable`: 按结论计数
- `component_sources`: `declared/inferred/none` 计数
- `gaps_by_reason`: `missing_reasons` 直方图

## 八、L2 Producer：主表到附注

### 8.1 唯一事实来源

achieve 的 L2 只使用 `note_relation_resolver` 这条链路，不再同时使用 `evaluate_notes` 和 `build_main_note_rows`。具体做法：

1. 先枚举 `NoteNeed`（主表参考需求）。
2. 每个 `NoteNeed` 解析成一个 `NoteResolution`。
3. 每个 `NoteResolution` 产出一条 `CheckResult`，包括 `无法核对`。

### 8.2 `NoteNeed` 枚举

```python
# audit_core/organizer/verification/note_needs.py
@dataclass(frozen=True)
class NoteNeed:
    main: AmountFact
    note_reference: str
    prebound_note: AmountFact | None = None

def iter_note_needs(book: FactBook) -> list[NoteNeed]:
    needs: dict[str, NoteNeed] = {}

    # 1) 先收 note 侧预绑定 link，保证 linked_main_fact_ids 也进入分母
    for note_fact in book.facts:
        for link in note_links(note_fact):
            main = book.get(str(link.get("main_fact_id") or ""))
            if main is None:
                continue
            needs.setdefault(main.id, NoteNeed(
                main=main,
                note_reference=str(main.evidence.get("note_reference") or "").strip(),
                prebound_note=note_fact,
            ))

    # 2) 再收主表侧 note_reference，按 main_fact_id 去重
    for main in book.facts:
        if not is_main_statement_fact(main):
            continue
        reference = str(main.evidence.get("note_reference") or "").strip()
        if not reference:
            continue
        needs.setdefault(main.id, NoteNeed(main=main, note_reference=reference))

    return list(needs.values())
```

去重键是物理 `main_fact.id`，不是语义 `FactKey`。这样续页重复行不会制造虚假歧义，也不会让同一主表行出现两条 L2 结果。

### 8.3 解析流程

每个 `NoteNeed` 执行：

1. `resolve_note_reference(main, references, family_titles)`：确定附注表族。
2. `select_note_target(...)`：在精确键、唯一宽松键、唯一父级键、预绑定 link 之间选择目标；记录 `match_basis`。
3. `compare_note_target(...)`：比较金额；标题必须精确规范化匹配。
4. `diagnose_note_gap(...)`：无法比较时给出结构化原因。

允许的匹配键：

| 键 | 组成 | 使用条件 |
| --- | --- | --- |
| `prebound_link` | note 事实上的 `note_links` | link 指向主表行且家族一致 |
| `note_path_unique` | 父注号 + 子注号 + scope + period + concept + currency + unit | 唯一命中 |
| `parent_number_unique` | 父注号 + scope + period + concept + currency + unit | 唯一命中 |
| `exact_key` | 同 `note_path_unique` | 唯一命中 |
| `loose_key` | 去掉 concept，保留注号/scope/period/currency/unit | 仅唯一命中，记录 basis |
| `parent_loose_key` | 父注号 + scope + period + concept + currency + unit | 仅唯一命中，记录 basis |

禁止的匹配：

- 金额最接近
- 行名相似度阈值
- 多候选中“看起来最像”的一个
- 用行业知识/公司习惯猜目标

### 8.4 未解析也必须出检查

每个 `NoteResolution` 都映射为 `CheckResult`：

```python
conclusion = {
    "passed": "一致",
    "failed": "不一致",
    "not_verifiable": "无法核对",
}[resolution.comparison.status]
```

`not_verifiable` 的 `resolution_status` 取 `resolution.gap.code`，例如：

- `NOTE_TABLE_NOT_FOUND`
- `NOTE_HEADING_MISSING`
- `MULTIPLE_TARGETS`
- `TITLE_MISMATCH`
- `TARGET_FACT_NOT_FOUND`
- `NOTE_CELL_BINDING_INCOMPLETE`
- `LINKED_MAIN_FACT_NOT_FOUND`

强制约束：

```python
assert len(l2_checks) == len(note_needs)
```

这条断言由 `VerificationExecutor` 统一校验，避免某个 Producer 静默丢行。

### 8.5 L2 结果字段

- `kind="note_reconciliation"`
- `category="附注主表核对"`
- `check_level="L2"`
- `check_domain="data_verification"`
- `calculated`: 附注金额 × `source_multiplier`（若有）
- `disclosed`: 主表金额
- `difference`: `calculated - disclosed`
- `evidence`: 主表事实 + 目标附注事实（若有）
- `metadata`: `note_reference`、`note_family_id`、`target_fact_id`、`match_basis`、`gap_code`、`candidate_fact_ids`、`reference_status`

### 8.6 覆盖口径

- `reference_needs`: `len(note_needs)`
- `matched`: `comparison.status in {"passed","failed"}` 且有目标
- `generated`: `len(l2_checks)`，必须等于 `reference_needs`
- `checked`: `passed + failed`
- `not_verifiable`: `无法核对`
- `gaps_by_reason`: `resolution_status` 直方图
- `match_basis`: 各匹配依据计数

## 九、L3 Producer：附注内部合计

### 9.1 输入与输出

- 输入：`evaluation.note_total_checks`
- 输出：每张附注表的合计/小计行一条 `CheckResult`，`check_level="L3"`
- 不调用 `evaluate_note_internal`（该函数保留给 legacy）

### 9.2 与 L1 共用同一算术引擎

L1 和 L3 都使用 `build_structural_total_checks`，差异只在筛选参数：

```python
main_total_checks = build_structural_total_checks(..., main_only=True, allow_inference=True)
note_total_checks = build_structural_total_checks(..., note_only=True, allow_inference=True)
```

这保证：

- 父子去重逻辑一致
- 段落边界逻辑一致
- `Decimal` 精度一致
- `component_source` 和 `missing_reasons` 口径一致

### 9.3 附注边界

L3 必须额外遵守：

- 只在该 `table_family_id` 内加总
- 只在该 `table_id` 内加总
- 只在该金额列内加总
- 不跨续表、不跨子表、不跨期间
- 父行有子行时，只加叶子行，父行不重复计入
- 上一个合计/小计行是段落边界

如果同一段落出现多个非父子合计行，`not_verifiable`，原因 `component_hierarchy_ambiguous`。

### 9.4 单分项合计

附注合计只有一个分项时，不构成“分项之和”检查：

- 不计入 L3 候选
- 在覆盖中单独报告 `single_component_not_applicable`
- 不能静默消失

### 9.5 结果字段

- `kind="note_reconciliation"`
- `category="附注内部勾稽"`
- `check_level="L3"`
- `title`: `附注 {note_reference} 明细合计与汇总值核对`
- `metadata`: `note_reference`、`table_id`、`column_index`、`component_source`、`missing_reasons`、`tolerance`

## 十、`table_relations` 拆分方案

### 10.1 目标

`evaluate_table_relations` 继续服务 legacy，但不再承担 achieve 的 L1/L2/L3 事实生产。拆成两层：

```python
# 结构层：achieve 使用
def build_structural_evaluation(book, *, table_catalog=None,
                                gap_taxonomy_policy=None) -> StructuralEvaluation:
    ...

# 报告层：legacy 使用，也用于 achieve 的结构诊断
def evaluate_table_relations(book, *, source_id, source_name,
                             table_catalog=None,
                             relation_checks=(),
                             include_relation_totals=True,
                             gap_taxonomy_policy=None) -> TableRelationReport:
    evaluation = build_structural_evaluation(...)
    relation_total_checks = (
        _relation_total_rows(relation_checks, ...) if include_relation_totals else []
    )
    table_total_checks = _merge_table_total_checks(
        [row_to_dict(row) for row in evaluation.main_total_checks],
        relation_total_checks,
    )
    ...
```

### 10.2 achieve 的调用方式

`VerificationExecutionStrategy.table_relations` 只传结构数据：

```python
evaluate_table_relations(
    book,
    source_id=source_id,
    source_name=source_name,
    relation_checks=(),
    include_relation_totals=False,
)
```

L1 Producer 不读取这个报告的 `table_total_checks`，而是读取 `evaluation.main_total_checks`。即使未来有人误传 `relation_checks`，L1 也不会被污染。这是双重隔离。

### 10.3 legacy 的调用方式

`LegacyExecutionStrategy.table_relations` 保持现状：

```python
evaluate_table_relations(
    book,
    source_id=source_id,
    source_name=source_name,
    relation_checks=checks,
    include_relation_totals=True,
)
```

默认参数保持 `True`，现有行为不变。

## 十一、`CheckResult` 契约扩展

### 11.1 新增字段

```python
@dataclass
class CheckResult:
    ...
    check_level: str = ""          # L1 | L2 | L3 | ""
    check_domain: str = ""         # data_verification | ""
```

`to_dict()` 和 `from_dict()` 同步增加字段。缺失字段默认空字符串，保证旧 envelope 可读。

### 11.2 schema 版本

- `RESULT_SCHEMA_VERSION` 从 `1` 升到 `2`
- 读取端接受 `1` 和 `2`
- 写端写 `2`
- v1 历史 envelope 的 `check_level` 为空，legacy 投影继续按全局编号处理

### 11.3 禁止推断

以下写法一律禁止：

```python
# 禁止
if check.category == "附注内部勾稽":
    check.check_level = "L3"
if check.display_id.startswith("GEN-NOTE-SUM"):
    check.check_level = "L3"
```

层级只允许由 Producer 在构造时显式传入。`VerificationExecutor` 会校验：

- achieve 计划产出的每条 check 必须有 `check_level`
- `check_level` 必须等于 Producer 的 `level`
- `check_domain` 必须是 `data_verification`
- 同一 key 不允许重复

## 十二、编号、投影与查询

### 12.1 编号规则

- L1、L2、L3 各自从 1 开始，连续编号。
- 编号在完整结果集上分配，不随筛选、搜索、排序、分页变化。
- 详情页使用同一份 `key -> number` 映射，不重新 `enumerate`。
- 如果 UI 需要“当前视图序号”，单独计算 `displayIndex`，不覆盖稳定编号。

### 12.2 `QueryService` 改造

```python
def _indexed_items(self, task, *, envelopes=None):
    items = []
    numbers: dict[str, int] = {}
    grouped: dict[str, list[CheckResult]] = defaultdict(list)

    for envelope in envelopes or self.envelopes_for_task(task):
        for check in envelope.checks:
            grouped[check.check_level or "__legacy__"].append(check)

    for level, checks in grouped.items():
        for index, check in enumerate(checks, 1):
            numbers[check.key] = index
            items.append(ResultItemView.from_check(check, index))

    return items, numbers
```

`result_list()` 先分配编号，再过滤/排序/分页：

```python
all_items, numbers = self._indexed_items(task, envelopes=envelopes)
items = [item for item in all_items if self._matches(item, query)]
items = self._sort(items, ...)
```

### 12.3 详情编号

```python
def details(self, task):
    envelopes = self.envelopes_for_task(task)
    _, numbers = self._indexed_items(task, envelopes=envelopes)
    return [
        DetailView.from_check(check, numbers[check.key])
        for envelope in envelopes
        for check in envelope.checks
    ]

def detail(self, task, key):
    envelopes = self.envelopes_for_task(task)
    _, numbers = self._indexed_items(task, envelopes=envelopes)
    for envelope in envelopes:
        for check in envelope.checks:
            if check.key == key:
                return DetailView.from_check(check, numbers[key])
    raise KeyError(key)
```

### 12.4 查询参数

- `section=reconciliation` 继续保留，保证旧接口兼容。
- 新增 `level=L1|L2|L3`。
- `_matches()` 增加 `item.level` 过滤。
- `ResultListView` 增加 `levels` 和 `levelNumbers`。
- `TaskView.summary` 增加 `byLevel`。

### 12.5 ViewModel

`ResultItemView` 和 `DetailView` 增加：

```python
level: str
domain: str
```

`to_dict()` 同步输出。前端不再通过 `section == "reasonableness"` 判断内容类型。

## 十三、Coverage、诊断与日志

### 13.1 覆盖工厂

```python
class VerificationCoverageFactory:
    def build(self, collection, catalog, checks, table_report, run) -> dict[str, Any]:
        base = build_fact_coverage_base(collection, catalog, checks)
        levels = {
            "L1": summarize_level(checks, "L1", run.level_metrics["L1"]),
            "L2": summarize_level(checks, "L2", run.level_metrics["L2"]),
            "L3": summarize_level(checks, "L3", run.level_metrics["L3"]),
        }
        return {
            **base,
            "status": "COVERED" if checks else "FACTS_ONLY",
            "verification": {
                "profile": "achieve",
                "levels": levels,
                "unresolved_total": sum(
                    item["not_verifiable"] for item in levels.values()
                ),
                "gap_reasons": merge_reason_histograms(levels),
            },
        }
```

### 13.2 各层分母

| 层级 | 分母 | 说明 |
| --- | --- | --- |
| L1 | `main_total_checks` 数量 | 每个主表合计/小计行一个候选 |
| L2 | `note_needs` 数量 | 每个有附注参考需求的主表物理行一个候选 |
| L3 | `note_total_checks` 数量 | 每个附注合计/小计行一个候选；单分项单独报告 not_applicable |

### 13.3 覆盖输出

```json
{
  "verification": {
    "profile": "achieve",
    "levels": {
      "L1": {
        "candidates": 40,
        "generated": 40,
        "checked": 36,
        "passed": 35,
        "failed": 1,
        "not_verifiable": 4,
        "component_sources": {"declared": 20, "inferred": 20, "none": 0},
        "gaps_by_reason": {"component_missing": 4}
      },
      "L2": {
        "reference_needs": 92,
        "generated": 92,
        "matched": 88,
        "match_basis": {"exact_key": 80, "loose_key": 8},
        "checked": 85,
        "passed": 84,
        "failed": 1,
        "not_verifiable": 7,
        "gaps_by_reason": {"MULTIPLE_TARGETS": 3, "NOTE_TABLE_NOT_FOUND": 4}
      },
      "L3": {
        "candidates": 60,
        "generated": 60,
        "checked": 55,
        "passed": 54,
        "failed": 1,
        "not_verifiable": 5,
        "gaps_by_reason": {"component_missing": 5},
        "component_sources": {"declared": 30, "inferred": 30, "none": 0},
        "single_component_not_applicable": 8
      }
    }
  }
}
```

### 13.4 禁止复用语义台账

achieve 模式下：

- 不写 `coverage["reconciliation_items"]`
- 不写 `coverage["reconciliation_summary"]`
- 不把 161 条范表未执行项叫 `data_missing`
- 诊断中的 `rule_ledger` 为空

`coverage["table_relations"]` 可以保留，但只包含结构报告，且 `relation_checks=()`、`include_relation_totals=False`。

### 13.5 诊断

```python
class VerificationDiagnosticsFactory:
    def build(self, ..., run, table_report, stage) -> dict[str, Any]:
        return {
            "producer": "data_organizer",
            "execution_profile": "achieve",
            "stage": stage,
            "check_count": len(run.checks),
            "verification": {
                "levels": {
                    "L1": level_diagnostics(run, "L1"),
                    "L2": level_diagnostics(run, "L2"),
                    "L3": level_diagnostics(run, "L3"),
                },
                "gap_reasons": ...,
            },
            "table_relations": table_report.to_dict(),
            "boundary": "FACT_ONLY; structural verification only",
        }
```

`AnalysisStage.emit_summary` 读取 `execution_profile`。achieve 下输出各层计数和缺口原因，旧字段按兼容计数映射，其中 `movement_check_count=0`、`relation_gap_count=0`；legacy 下旧字段保持原值，层级计数为 0。

### 13.6 现有日志链路与问题

现有链路：

```text
coordinator.file_log.child(component="analysis", stage="analysis")
  -> DataOrganizer.run()
       -> analysis.check_group_completed      # 当前按 check.kind
       -> analysis.coverage_computed
  -> AnalysisStage.emit_summary()
       -> analysis.summary
  -> LogSession（异步有界队列）
       -> events.jsonl / runtime.log / errors.jsonl / metrics.jsonl
  -> task_log_summary()
       -> quality_snapshots
  -> diagnostic_service.diagnostic_log()
       -> 支持包 JSON
```

需要明确边界：**日志基础设施不改**。`observability/session.py` 的异步有界队列、`observability/factory.py` 的文件写入、`LogEvent.schema_version = 1` 都保持原样；本方案只改事件投影、字段白名单、任务摘要和诊断导出。

现状有五个问题：

1. `pipeline.run()` 直接按 `check.kind` 发 `analysis.check_group_completed`。achieve 的 L2 和 L3 都是 `kind="note_reconciliation"`，按 kind 分组会把两层混在一起；kind 也无法表达 L1/L2/L3。
2. achieve 如果继续发 `analysis.check_group_completed`，会被误读为 REL/MOV 仍在执行。
3. `analysis.summary` 只有 `numeric/note/note_internal/movement` 计数，无法直接看到每层候选、生成、通过、失败、无法核对。
4. `observability/contracts.py` 的 `safe_data()` 是严格白名单；新增字段不在 `_DATA_KEYS` 会被**静默丢弃**，不会报错。
5. `diagnostic_log()` 只有 `checks_by_kind/category/status`，支持包无法直接判断层级覆盖；`task_log_summary()` 也没有层级汇总。

`LogSession` 是有界异步队列，日志必须是聚合的、有界的。不能按每条 check 打日志，也不能把直方图字典整体塞进一个事件。

### 13.7 日志投影：由执行策略统一发出

日志投影放在策略层，`DataOrganizer.run()` 不判断档位：

```python
# audit_core/organizer/verification/logging.py
from collections import Counter
from typing import Any, Protocol, Sequence

from audit_core.contracts.results import CheckResult
from observability.contracts import LogEmitter, emit_safely


class ExecutionLogReporter(Protocol):
    def report(self, checks: Sequence[CheckResult], coverage: dict[str, Any],
               emitter: LogEmitter | None) -> None:
        ...


class LegacyLogReporter:
    """Preserve legacy event names, order and payload."""

    def report(self, checks, coverage, emitter):
        for group, count in Counter(check.kind or "unknown" for check in checks).items():
            emit_safely(emitter, "analysis.check_group_completed",
                        data={"group": group, "count": count})
        emit_safely(emitter, "analysis.coverage_computed", data={
            "coverage_status": str(coverage.get("status") or ""),
            "fact_count": int(coverage.get("fact_count") or 0),
            "check_count": len(checks),
        })


class VerificationLogReporter:
    """Emit only aggregate L1/L2/L3 events; never one event per check."""

    def __init__(self, *, plan_name: str, producer_count: int,
                 semantic_catalog_loaded: bool = False):
        self.plan_name = plan_name
        self.producer_count = producer_count
        self.semantic_catalog_loaded = semantic_catalog_loaded

    def report(self, checks, coverage, emitter):
        verification = dict(coverage.get("verification") or {})
        levels = dict(verification.get("levels") or {})

        emit_safely(emitter, "analysis.execution_plan_selected", data={
            "execution_profile": "achieve",
            "plan_name": self.plan_name,
            "producer_count": self.producer_count,
            "semantic_catalog_loaded": self.semantic_catalog_loaded,
        })

        for level in ("L1", "L2", "L3"):
            item = dict(levels.get(level) or {})
            data = {
                "check_level": level,
                "candidates_count": int(
                    item.get("candidates")
                    or item.get("reference_needs")
                    or 0
                ),
                "generated_count": int(item.get("generated") or 0),
                "passed_count": int(item.get("passed") or 0),
                "failed_count": int(item.get("failed") or 0),
                "not_verifiable_count": int(item.get("not_verifiable") or 0),
                "not_applicable_count": int(
                    item.get("single_component_not_applicable") or 0
                ),
            }
            if level == "L2":
                data["reference_need_count"] = int(item.get("reference_needs") or 0)
                data["matched_count"] = int(item.get("matched") or 0)
            emit_safely(emitter, "analysis.verification_level_completed", data=data)

        for level in ("L1", "L3"):
            sources = dict((levels.get(level) or {}).get("component_sources") or {})
            for source, count in sources.items():
                emit_safely(emitter, "analysis.structural_source_summarized", data={
                    "check_level": level,
                    "component_source": str(source),
                    "count": int(count),
                })

        for basis, count in dict(
            (levels.get("L2") or {}).get("match_basis") or {}
        ).items():
            emit_safely(emitter, "analysis.note_match_basis_summarized", data={
                "check_level": "L2",
                "match_basis": str(basis),
                "count": int(count),
            })

        for level in ("L1", "L2", "L3"):
            gaps = dict((levels.get(level) or {}).get("gaps_by_reason") or {})
            for reason, count in gaps.items():
                emit_safely(emitter, "analysis.verification_gap_summarized", data={
                    "check_level": level,
                    "reason_code": str(reason),
                    "count": int(count),
                })

        emit_safely(emitter, "analysis.coverage_computed", data={
            "execution_profile": "achieve",
            "coverage_status": str(coverage.get("status") or ""),
            "fact_count": int(coverage.get("fact_count") or 0),
            "check_count": len(checks),
            "verification_unresolved_total": int(
                verification.get("unresolved_total") or 0
            ),
        })
```

策略只做委托：

```python
def report_logs(self, run, coverage, emitter):
    self.log_reporter.report(run.checks, coverage, emitter)
```

`LegacyLogReporter` 与 `VerificationLogReporter` 由 `build_execution_strategy()` 装配。`DataOrganizer.run()` 中没有 `if achieve`，也没有 `Counter(check.kind)`。

#### 事件清单

| 事件 | 档位 | 频率 | 字段 |
| --- | --- | --- | --- |
| `analysis.execution_plan_selected` | achieve | 每文件一次 | `execution_profile`、`plan_name`、`producer_count`、`semantic_catalog_loaded` |
| `analysis.verification_level_completed` | achieve | 每层一次 | `check_level`、`candidates_count`、`generated_count`、`passed_count`、`failed_count`、`not_verifiable_count`、`not_applicable_count`；L2 另含 `reference_need_count`、`matched_count` |
| `analysis.structural_source_summarized` | achieve | 每个来源一次 | `check_level`、`component_source`、`count` |
| `analysis.note_match_basis_summarized` | achieve | 每个匹配依据一次 | `check_level="L2"`、`match_basis`、`count` |
| `analysis.verification_gap_summarized` | achieve | 每个原因一次 | `check_level`、`reason_code`、`count` |
| `analysis.coverage_computed` | both | 每文件一次 | legacy 保持旧字段；achieve 增加 `execution_profile`、`verification_unresolved_total` |
| `analysis.summary` | both | 每文件一次 | 保持旧字段；新增 `execution_profile` 与 L1/L2/L3 计数 |
| `analysis.check_group_completed` | legacy | 每个 `kind` 一次 | 保持旧字段；achieve 不发送 |

achieve 的事件顺序固定为：

```text
analysis.execution_plan_selected
analysis.verification_level_completed × 3
analysis.structural_source_summarized × source
analysis.note_match_basis_summarized × basis
analysis.verification_gap_summarized × reason
analysis.coverage_computed
analysis.summary
```

`analysis.summary` 由 `AnalysisStage.emit_summary()` 在 `DataOrganizer.produce()` 返回后发出，因此一定排在 `analysis.coverage_computed` 之后。它需要提取阶段数据，不适合下沉到策略层；但它只发聚合摘要，不按 check 打日志。

`stage="extraction"` 时 `run.checks` 为空，achieve 仍会发 plan 事件和三层零计数事件；日志 context 中的 `stage` 会标明 `extraction`，因此不另写分支。

### 13.8 日志字段白名单与 bounded 规则

`safe_data()` 只保留白名单字段，未列入的字段会静默消失。新增事件必须同步扩展白名单：

```python
# observability/contracts.py
_VERIFICATION_DATA_KEYS = frozenset({
    "execution_profile", "plan_name", "producer_count", "semantic_catalog_loaded",
    "check_level", "candidates_count", "generated_count", "matched_count",
    "passed_count", "failed_count", "not_verifiable_count", "not_applicable_count",
    "reference_need_count", "component_source", "match_basis",
    "verification_unresolved_total",
    "l1_check_count", "l1_passed_count", "l1_failed_count", "l1_not_verifiable_count",
    "l2_reference_need_count", "l2_matched_count", "l2_check_count",
    "l2_passed_count", "l2_failed_count", "l2_not_verifiable_count",
    "l3_check_count", "l3_passed_count", "l3_failed_count", "l3_not_verifiable_count",
    "single_component_not_applicable_count",
})

_DATA_KEYS = _DATA_KEYS | _VERIFICATION_DATA_KEYS
```

`coverage_status`、`fact_count`、`check_count`、`reason_code`、`count` 已在现有白名单中，不重复添加。字符串截断 160 字符、列表最多 100 项的规则保持不变；本次不新增列表型日志字段。

日志必须遵守以下 bounded 规则：

- 不按每条 check 打日志。每个文件的事件数是 `O(层级 + 来源 + 匹配依据 + 缺口原因)`。
- 不把 `component_sources`、`match_basis`、`gaps_by_reason` 字典整体写进日志；每个 key 发一条聚合事件。
- 不记录金额、行名、附注标题、文件路径、OCR 原文、fact id、check key。
- 事件字段只能是标量；不新增 dict/list 字段。
- `TaskLogSummary` 只保存每文件最后一次 `analysis.summary`，不保留事件明细。
- `LogEvent.schema_version` 继续保持 `1`；新增事件类型是兼容增量。

一个合法的层级事件示例：

```json
{
  "event_type": "analysis.verification_level_completed",
  "data": {
    "check_level": "L2",
    "candidates_count": 92,
    "generated_count": 92,
    "passed_count": 84,
    "failed_count": 1,
    "not_verifiable_count": 7,
    "not_applicable_count": 0,
    "reference_need_count": 92,
    "matched_count": 88
  }
}
```

### 13.9 任务摘要与诊断导出

#### 任务日志摘要

`application/task_logging.py` 的 `task_log_summary()` 增加跨文件层级汇总：

```python
summary: dict[str, Any] = {
    # ... existing fields ...
    "last_execution_profile": "",
    "verification_level_totals": {"L1": 0, "L2": 0, "L3": 0},
    "verification_unresolved_total": 0,
}

elif kind == "analysis.summary":
    data = event.get("data") or {}
    summary["quality_snapshots"][context.get("file_id") or ""] = data
    summary["last_execution_profile"] = (
        data.get("execution_profile") or summary["last_execution_profile"]
    )
    for level in ("L1", "L2", "L3"):
        summary["verification_level_totals"][level] += int(
            data.get(f"{level.lower()}_check_count") or 0
        )
    summary["verification_unresolved_total"] += int(
        data.get("verification_unresolved_total") or 0
    )
```

#### profile-neutral 兼容计数

`evaluation_metrics.py` 仍读取 `numeric_check_count`、`note_check_count`、`note_internal_check_count`、`movement_check_count`。这些字段不能按 `if achieve` 计算，也不能再用 `kind` 猜层级。统一放到 `verification/projection.py`：

```python
def legacy_check_counters(checks: Iterable[CheckResult]) -> dict[str, int]:
    """Compatibility counters: check_level first, legacy kind/category only when empty."""
    levels = Counter(check.check_level for check in checks if check.check_level)
    legacy_numeric = sum(
        1 for check in checks
        if not check.check_level and check.kind == "numeric_reconciliation"
    )
    legacy_note = sum(
        1 for check in checks
        if not check.check_level and check.kind == "note_reconciliation"
    )
    legacy_note_internal = sum(
        1 for check in checks
        if not check.check_level and check.category == "附注内部勾稽"
    )
    legacy_movement = sum(
        1 for check in checks
        if not check.check_level and check.kind == "reasonableness"
    )
    return {
        "numeric_check_count": levels.get("L1", 0) + legacy_numeric,
        "note_check_count": levels.get("L2", 0) + levels.get("L3", 0) + legacy_note,
        "note_internal_check_count": levels.get("L3", 0) + legacy_note_internal,
        "movement_check_count": legacy_movement,
    }
```

这不是按档位分支：有 `check_level` 就按层级计数，没有 `check_level` 才走 legacy 字段。它只服务于旧指标兼容，不参与层级分类。

`VerificationDiagnosticsFactory` 必须把上述计数写入 organizer diagnostics，并显式写 `relation_gap_count=0`。achieve 下 `movement_check_count` 必须为 0，不能字段缺失，否则 `evaluation_metrics` 会按异常值处理。

#### `analysis.summary` 字段

`AnalysisStage.emit_summary()` 从 `envelope.coverage["verification"]["levels"]` 读取层级计数，从 `envelope.metadata["execution_profile"]` 读取档位：

```python
verification = dict(envelope.coverage.get("verification") or {})
levels = dict(verification.get("levels") or {})
counters = legacy_check_counters(envelope.checks)
execution_profile = str(
    envelope.metadata.get("execution_profile")
    or diagnostics.get("execution_profile")
    or ""
)

def level_count(level: str, key: str) -> int:
    return int((levels.get(level) or {}).get(key) or 0)

emit_safely(emitter, "analysis.summary", data={
    # ... existing fields ...
    "execution_profile": execution_profile,
    "numeric_check_count": counters["numeric_check_count"],
    "note_check_count": counters["note_check_count"],
    "note_internal_check_count": counters["note_internal_check_count"],
    "movement_check_count": counters["movement_check_count"],
    "l1_check_count": level_count("L1", "generated"),
    "l1_passed_count": level_count("L1", "passed"),
    "l1_failed_count": level_count("L1", "failed"),
    "l1_not_verifiable_count": level_count("L1", "not_verifiable"),
    "l2_reference_need_count": level_count("L2", "reference_needs"),
    "l2_matched_count": level_count("L2", "matched"),
    "l2_check_count": level_count("L2", "generated"),
    "l2_passed_count": level_count("L2", "passed"),
    "l2_failed_count": level_count("L2", "failed"),
    "l2_not_verifiable_count": level_count("L2", "not_verifiable"),
    "l3_check_count": level_count("L3", "generated"),
    "l3_passed_count": level_count("L3", "passed"),
    "l3_failed_count": level_count("L3", "failed"),
    "l3_not_verifiable_count": level_count("L3", "not_verifiable"),
    "single_component_not_applicable_count": level_count(
        "L3", "single_component_not_applicable"
    ),
    "verification_unresolved_total": int(
        verification.get("unresolved_total") or 0
    ),
})
```

字段映射：

| 字段 | 来源 |
| --- | --- |
| `l1_check_count/passed/failed/not_verifiable` | `levels.L1.generated/passed/failed/not_verifiable` |
| `l2_reference_need_count` | `levels.L2.reference_needs` |
| `l2_matched_count` | `levels.L2.matched` |
| `l2_check_count/passed/failed/not_verifiable` | `levels.L2.generated/passed/failed/not_verifiable` |
| `l3_check_count/passed/failed/not_verifiable` | `levels.L3.generated/passed/failed/not_verifiable` |
| `single_component_not_applicable_count` | `levels.L3.single_component_not_applicable` |
| `verification_unresolved_total` | `verification.unresolved_total` |

legacy 下 `levels` 为空，L1/L2/L3 计数为 0；旧字段仍由 `legacy_check_counters()` 保持原值。achieve 下 `movement_check_count=0`、`relation_gap_count=0`，旧字段不会把 L2/L3 混为一层。

#### 诊断导出

`application/diagnostic_service.py` 为每个文件增加：

```python
"execution_profile": str(envelope.metadata.get("execution_profile") or ""),
"checks_by_level": dict(
    Counter(check.check_level or "legacy" for check in checks)
),
"verification": dict(envelope.coverage.get("verification") or {}),
```

`generated_checks` 的每条记录增加 `"level": check.check_level`。`quality_snapshot` 已保存完整的 `analysis.summary`，因此支持包可以同时看到：档位、层级计数、每层缺口原因、每层匹配依据、每层结构来源。诊断文件仍不含年报全文、金额明细或行名。

### 13.10 日志测试与验收

必须覆盖：

- `safe_data()` 保留所有 `_VERIFICATION_DATA_KEYS`，未知字段仍被丢弃。
- achieve 发出 `analysis.execution_plan_selected` 和恰好三条 `analysis.verification_level_completed`。
- L2 的 `reference_need_count`、`matched_count` 正确；L1/L3 不伪报。
- `analysis.structural_source_summarized`、`analysis.note_match_basis_summarized`、`analysis.verification_gap_summarized` 按 key 聚合，数量等于直方图条目数。
- achieve 不出现 `analysis.check_group_completed`，不出现任何 REL/MOV 事件，`movement_check_count=0`。
- `analysis.summary` 的 L1/L2/L3 计数等于 `coverage.verification.levels`。
- `task_log_summary()` 汇总三个层级的 `*_check_count` 和 `verification_unresolved_total`。
- `diagnostic_log()` 包含 `execution_profile`、`checks_by_level`、`verification`。
- legacy 的事件名、顺序和旧字段保持不变。
- 事件数有界，不随 check 数量线性增长。
- 日志中不出现金额、行名、附注标题、文件路径、OCR 原文。
- `LogEvent.schema_version` 仍为 `1`。

## 十四、Web 与 API

### 14.1 顶级页签

achieve：

```text
数据核对
  ├─ L1 主表内部
  ├─ L2 主表到附注
  └─ L3 附注内部
```

legacy：

```text
数字核对
合理性分析
```

页签不从 `index.html` 硬编码，而由 `TaskView.availableSections` 渲染：

```json
{
  "id": "reconciliation",
  "label": "数据核对",
  "levels": ["L1", "L2", "L3"]
}
```

### 14.2 前端改动

- `web/index.html`：保留容器，移除写死的两个按钮作为唯一来源。
- `web/main.js`：根据 `taskView.availableSections` 渲染顶级页签；根据 `levels` 渲染 L1/L2/L3 子页签。
- `web/selectors.js`：`sectionResults()` 后按 `item.level` 过滤；不再用 `kind` 猜层级。
- `web/renderers/result_table.js`：列标题、数值标签由 `sectionMeta` 提供，不再写 `item.section === 'reasonableness'`。
- `web/renderers/detail_panel.js`：标题由 `levelLabel` 提供；删除合理性专用分支。

### 14.3 API

- `GET /tasks/{id}/results?section=reconciliation&level=L1`
- `GET /tasks/{id}/results?section=reconciliation&level=L2`
- `GET /tasks/{id}/results?section=reconciliation&level=L3`
- `GET /tasks/{id}/details/{key}` 返回的 `number` 必须等于列表中的稳定编号

### 14.4 禁止 UI-only 隐藏

achieve 的 REL/MOV 不是“后台执行、前端隐藏”。它们在 `ACHIEVE_PLAN` 里不存在，所以：

- 没有 REL/MOV check 生成
- 没有 REL/MOV 进入 envelope
- 没有 REL/MOV 进入 coverage
- 没有 REL/MOV 进入 ViewModel
- 没有 REL/MOV 进入导出

## 十五、Excel 导出工厂

### 15.1 工厂接口

```python
# presentation/export_factory.py
class ExportFactory(Protocol):
    def build(self, task, view, details, *, mode, query, rules,
              defaults=None, selected_keys=None, now=None) -> bytes:
        ...
```

### 15.2 两个实现

- `LegacyExportFactory`：包装现有 `export_workbook()`，行为不变。
- `VerificationExportFactory`：只导出 L1/L2/L3。

`application/export_service.py` 在入口处按 `view.executionProfile` 选择一次：

```python
factory = (
    VerificationExportFactory()
    if view.executionProfile == "achieve"
    else LegacyExportFactory()
)
return factory.build(...)
```

这是导出边界的唯一分支，不散落在每个 sheet 里。

### 15.3 achieve 工作簿

| sheet | 内容 |
| --- | --- |
| 使用说明 | 任务、版本、执行档位、口径说明 |
| 检查汇总 | 层级 × 结论计数 |
| L1-主表内部核对 | `check_level == "L1"`，编号 1..N |
| L2-主表附注核对 | `check_level == "L2"`，编号 1..N |
| L3-附注内部核对 | `check_level == "L3"`，编号 1..N |
| 数据提取明细 | 证据事实 |
| 来源定位 | 页码/原文定位 |
| 批次汇总 | 多文件批次 |
| 解析诊断 | L1/L2/L3 无法核对原因、候选、建议 |

不生成：

- 合理性分析
- 新华范表参考
- 自动规则（语义规则）
- 任何 REL/MOV sheet

### 15.4 编号

每个层级 sheet 的“编号”列使用 `DetailView.item.number`，即该层级稳定编号；筛选导出不重新编号。

## 十六、Legacy 兼容与迁移顺序

### 16.1 默认行为不变

- `DataOrganizerProducer()` 默认 `profile="legacy"`。
- `DataOrganizer()` 默认 `build_execution_strategy("legacy")`。
- `RuleExecutor` 不删、不改四族顺序。
- `evaluate_table_relations()` 默认 `include_relation_totals=True`。
- `build_coverage()` 的 161 台账逻辑保留给 legacy。

### 16.2 兼容测试

在拆分前后，用同一批 fixture 比较 legacy：

- check keys 集合一致
- 每类 check 数量一致
- conclusion 分布一致
- table relation summary 关键计数一致
- stored envelope 可读写

### 16.3 测试调整

现有测试把 `RuleExecutor` 当作“唯一执行入口”：

- `tests/test_p3_rule_registry.py`
- `tests/test_r0_architecture.py`

需要改成：

- `LegacyExecutionStrategy` 是唯一允许调用 `RuleExecutor` 的地方
- `VerificationExecutionStrategy` 是唯一允许产出 L1/L2/L3 的地方
- `producers/` 不得直接导入 REL/MOV evaluator

## 十七、禁止 shortcut 清单

| Shortcut | 为什么禁止 | 正确做法 |
| --- | --- | --- |
| 前端隐藏“合理性分析” | 后台仍执行 MOV，结果和性能都被污染 | 计划里不装配 MOV Producer |
| 执行后过滤 REL/MOV | 仍然消耗语义范表、规则和计算 | `ACHIEVE_PLAN` 只含 L1/L2/L3 |
| 在 evaluator 里写 `if achieve` | 分支散落，无法测试，容易漏 | 组合根选择 `ExecutionStrategy` |
| achieve 仍加载 161 条范表 | 产生无关依赖和错误覆盖口径 | 语义范表只在 legacy 工厂加载 |
| 用 `category`/`title`/`display_id` 猜层级 | 字符串变化就错，无法审计 | Producer 显式写 `check_level` |
| 全局编号后过滤 | L1/L2/L3 编号不从 1 开始 | 按层级分组后编号 |
| 详情页重新 `enumerate` | 列表编号和详情编号不一致 | 共用 `key -> number` 映射 |
| `include_unresolved=False` 丢 L2 | 静默遗漏，覆盖分母失真 | 每个 `NoteNeed` 都产出检查 |
| 金额最接近/相似度选附注行 | 会选错目标，产生错误结论 | 精确结构键 + 唯一性 |
| 把语义范表台账当 achieve 覆盖 | 分母不是 L1/L2/L3 | `VerificationCoverageFactory` |
| REL 合计并入 L1 | REL 污染结构合计 | L1 只读 `main_total_checks` |
| `Decimal -> str -> Decimal` | 精度和格式风险 | typed `StructuralTotalCheck` |
| 单份报告写死数量/公司/年份 | 年报特化，无法通用 | 合成 fixture + 通用规则 |
| 单分项合计静默跳过 | 用户不知道少了什么 | 计入 `not_applicable` 并报告 |
| 日志只改 UI 或诊断，后台仍按 `kind` 发事件 | 支持包和排障看不到层级，L2/L3 混在一起 | 策略 `report_logs()` 统一发层级事件 |
| 新增日志字段不入 `safe_data` 白名单 | 字段被静默丢弃，测试可能误判成功 | 白名单与事件同步评审 |
| 把 `component_sources`/`gaps_by_reason` 整字典写进日志 | 事件无界、无法聚合、隐私风险 | 每个 key 一条聚合事件 |
| 每条 check 打一条日志 | 有界队列被 O(N) 事件淹没 | 只打层级/来源/依据/原因聚合 |
| achieve 仍发 `analysis.check_group_completed` | 暴露 REL/MOV 语义分组，误导排障 | achieve 不发，改发三层事件 |
| 用 `if achieve` 决定日志字段 | 分支散落，无法测试 | reporter 由策略工厂装配 |

## 十八、通用性与反特化约束

### 18.1 生产代码禁止出现

`audit_core/organizer/verification/**` 中禁止：

- 公司名、简称、别名判断
- 年份判断
- 页码判断
- 固定 `table_id` 判断
- 固定坐标/bbox 判断
- 文件路径/文件名匹配
- 单份报告预期数量
- `if "人保" in ...`、`if year == 2025`、`if page == 56` 一类条件

### 18.2 允许的结构信号

- `statement_type`
- `table_family_id`
- `table_id`（作为结构分组，不作为特例键）
- `row_index`、`parent_row`
- `column_index`
- `measure_role`
- `scope/period/currency/unit`
- `note_reference`、`note_child_reference`
- `component_fact_ids`
- 精确规范化后的行名/表题匹配

### 18.3 19 份年报的定位

19 份年报只作为：

- 回归样本
- 缺口原因观察样本
- 性能样本

不得作为：

- 规则来源
- 预期数量来源
- 特例分支来源
- 页码/表号/坐标来源

### 18.4 通用性守护测试

新增 `tests/test_generic_guard.py`：

- 扫描 `verification/**` 生产代码中的公司/年份/页码/路径字面量
- 扫描 `producers/**` 是否导入 REL/MOV
- 扫描 `DataOrganizer.run` 是否出现 `if achieve`
- 扫描 `query_service` 是否从 `kind/category/title` 推断层级

## 十九、测试矩阵

### 19.1 契约与计划

| 测试 | 断言 |
| --- | --- |
| `test_check_result_level_roundtrip` | `check_level`/`check_domain` 可写可读；v1 缺省为空 |
| `test_achieve_plan_has_exactly_three_producers` | 计划层级为 `L1/L2/L3`，无 REL/MOV |
| `test_duplicate_level_rejected` | 重复层级抛错 |
| `test_unknown_level_rejected` | 未知层级抛错 |
| `test_producer_level_matches_check_level` | executor 校验 Producer 输出层级 |

### 19.2 L1

| 测试 | 断言 |
| --- | --- |
| `test_l1_total_equals_leaf_details` | 合计 = 叶子明细之和 |
| `test_l1_nested_subtotal_not_double_counted` | 父行有子行时不重复计入 |
| `test_l1_segment_boundary` | 只取上一个合计/小计之后的块 |
| `test_l1_missing_component_is_not_verifiable` | 产出 `无法核对`，不是静默跳过 |
| `test_l1_declared_component_source` | `component_source=declared` |
| `test_l1_inferred_component_source` | `component_source=inferred` |
| `test_l1_no_relation_checks` | L1 数量不受 REL 输入影响 |

### 19.3 L2

| 测试 | 断言 |
| --- | --- |
| `test_l2_unique_target_passes` | 唯一目标且金额一致 |
| `test_l2_unique_target_fails` | 唯一目标且金额不一致 |
| `test_l2_multiple_targets_not_verifiable` | `MULTIPLE_TARGETS`，不瞎选 |
| `test_l2_note_table_missing` | `NOTE_TABLE_NOT_FOUND` |
| `test_l2_title_mismatch` | `TITLE_MISMATCH`，不改选其他行 |
| `test_l2_period_scope_currency_unit_mismatch` | 精确键不命中，宽松键仅在唯一时使用 |
| `test_l2_every_note_need_has_check` | `len(l2_checks) == len(note_needs)` |
| `test_l2_prebound_link_and_main_reference_deduped` | 同一主表物理行只出一条 L2 |
| `test_l2_no_amount_nearest_fallback` | 构造两个不同金额候选，断言 `无法核对` |

### 19.4 L3

| 测试 | 断言 |
| --- | --- |
| `test_l3_note_total_equals_details` | 附注合计 = 明细之和 |
| `test_l3_note_subtotal_boundary` | 不跨小计/子表 |
| `test_l3_leaf_only` | 父行不重复计入 |
| `test_l3_missing_component_not_verifiable` | 产出 `无法核对` |
| `test_l3_single_component_not_applicable` | 不计入候选，但覆盖中有计数 |

### 19.5 执行与禁用

| 测试 | 断言 |
| --- | --- |
| `test_achieve_does_not_call_relations` | monkeypatch `evaluate_relations` 抛错，achieve 仍成功 |
| `test_achieve_does_not_call_movements` | monkeypatch `evaluate_movements` 抛错，achieve 仍成功 |
| `test_achieve_does_not_load_semantic_catalog` | monkeypatch `load_reconciliation_items` 抛错，achieve 仍成功 |
| `test_legacy_still_calls_all_families` | legacy 行为不变 |
| `test_no_shortcut_filter_in_producers` | 生产代码无 `if achieve`、无后置过滤 |

### 19.6 编号与投影

| 测试 | 断言 |
| --- | --- |
| `test_levels_number_from_one` | L1/L2/L3 各自 1..N |
| `test_filter_does_not_renumber` | 按状态/层级过滤后编号不变 |
| `test_sort_does_not_renumber` | 排序后 `key -> number` 不变 |
| `test_detail_number_equals_list_number` | 详情 `number` 等于列表 `number` |
| `test_level_filter` | `level=L1` 只返回 L1 |

### 19.7 导出与 UI

| 测试 | 断言 |
| --- | --- |
| `test_achieve_export_has_l1_l2_l3_sheets` | sheet 名称和数量正确 |
| `test_achieve_export_has_no_movement_sheet` | 无 `合理性分析` |
| `test_achieve_export_numbers_per_level` | 每个 sheet 编号从 1 开始 |
| `test_achieve_ui_sections` | 只有“数据核对”，内部三层 |
| `test_legacy_export_unchanged` | legacy sheet 不变 |

### 19.8 日志与可观测性

| 测试 | 断言 |
| --- | --- |
| `test_safe_data_keeps_verification_keys` | 所有新增字段可序列化，未知字段仍被丢弃 |
| `test_achieve_logs_plan_and_levels` | 一条 plan 事件和三条 level 事件，字段完整 |
| `test_achieve_logs_l2_reference_and_matched` | L2 的 `reference_need_count`/`matched_count` 正确 |
| `test_achieve_source_and_basis_logs_are_aggregated` | 来源/依据事件数与直方图 key 数一致 |
| `test_achieve_gap_logs_are_aggregated` | 每个缺口原因一条，不出现字典字段 |
| `test_achieve_does_not_emit_check_group_completed` | 事件流中没有 legacy kind 分组 |
| `test_achieve_logs_have_no_mov_events` | 没有 REL/MOV 事件，`movement_check_count=0` |
| `test_achieve_log_event_count_is_bounded` | 事件数不随 check 数线性增长 |
| `test_achieve_summary_has_level_counts` | summary 三层计数等于 coverage |
| `test_task_log_summary_aggregates_levels` | 跨文件汇总正确 |
| `test_diagnostic_log_includes_checks_by_level` | 支持包含档位、层级分布和 verification |
| `test_legacy_logs_unchanged` | legacy 事件名/顺序/旧字段不变 |
| `test_logs_contain_no_private_text` | 不含金额、行名、标题、路径、OCR 原文 |

## 二十、分阶段实施计划

每个阶段都必须先跑相关测试，再 `git diff --check`，然后提交。提交前缀遵循仓库约定。

### 阶段 0：契约与模型

**改动**

- `audit_core/contracts/results.py`：增加 `check_level`、`check_domain`，schema v2
- `audit_core/organizer/verification/models.py`：新增 typed 模型
- `tests/test_verification_contracts.py`

**验收**

- 现有测试全过
- v1 envelope 可读
- 新字段 roundtrip

**提交**

```text
feat: add verification level contract
```

### 阶段 1：结构评估抽取

**改动**

- `audit_core/organizer/verification/structure.py`
- `audit_core/organizer/table_relations.py`：拆出 `build_structural_evaluation`
- `audit_core/organizer/table_relation_checks.py`：typed `StructuralTotalCheck` + dict adapter
- `tests/test_structural_evaluation.py`

**验收**

- legacy table relations 输出不变
- typed rows 与 dict rows 数值一致
- 结构评估不含 REL 合计

**提交**

```text
refactor: extract structural table evaluation
```

### 阶段 2：执行策略与工厂

**改动**

- `verification/plan.py`
- `verification/executor.py`
- `verification/strategy.py`
- `verification/legacy.py`
- `pipeline.py`：持有策略
- `producer.py`：增加 `profile`
- `tests/test_verification_strategy.py`

**验收**

- 默认 legacy 输出不变
- achieve 策略不加载语义范表
- achieve 策略不调用 REL/MOV

**提交**

```text
refactor: add execution strategy factory
```

### 阶段 3：L1 Producer

**改动**

- `verification/producers/l1_main_total.py`
- `verification/check_factories.py`
- `tests/test_verification_l1.py`

**验收**

- 合成主表 L1 全绿
- 缺分项产出 `无法核对`
- 父子不重复计入

**提交**

```text
feat: add L1 main total producer
```

### 阶段 4：L3 Producer

**改动**

- `verification/producers/l3_note_total.py`
- `tests/test_verification_l3.py`

**验收**

- 附注合计/小计正确
- 不跨段、不跨子表
- 单分项有 `not_applicable` 计数

**提交**

```text
feat: add L3 note total producer
```

### 阶段 5：L2 Producer

**改动**

- `verification/note_needs.py`
- `verification/producers/l2_main_note.py`
- `note_relation_resolver.py`：增加 `NoteResolution`、`selection.basis`
- `tests/test_verification_l2.py`

**验收**

- 每个 `NoteNeed` 一条 L2 检查
- 未解析原因明确
- 无金额最近匹配
- 预绑定 link 与主表引用去重

**提交**

```text
feat: add L2 note resolution producer
```

### 阶段 6：Coverage 与诊断

**改动**

- `verification/coverage.py`
- `verification/diagnostics.py`
- `pipeline.py`
- `application/processing/analysis_stage.py`
- `tests/test_verification_coverage.py`

**验收**

- 每层 `generated == candidates`
- L2 `generated == reference_needs`
- achieve 不写语义台账
- 诊断包含层级缺口原因

**提交**

```text
feat: add verification coverage and diagnostics
```

### 阶段 6.5：日志与可观测性接入

**改动**

- `audit_core/organizer/verification/logging.py`：新增 `ExecutionLogReporter`、`LegacyLogReporter`、`VerificationLogReporter`
- `verification/strategy.py`、`verification/legacy.py`：装配 reporter，`report_logs()` 只做委托
- `verification/projection.py`：新增 `legacy_check_counters()`
- `pipeline.py`：删除按 `check.kind` 直接发事件的代码，改为 `execution_strategy.report_logs(run, coverage, emitter)`；写入 `execution_profile`
- `observability/contracts.py`：新增 `_VERIFICATION_DATA_KEYS`
- `application/task_logging.py`：增加 `last_execution_profile`、层级汇总和 `verification_unresolved_total`
- `application/diagnostic_service.py`：增加 `execution_profile`、`checks_by_level`、`verification`
- `application/processing/analysis_stage.py`：增加 summary 层级字段与兼容计数
- `tests/test_verification_logging.py`、`tests/test_observability.py`

**验收**

- achieve 每文件一条 plan、三条 level、按 key 聚合的来源/依据/缺口、一条 coverage、一条 summary
- achieve 无 `analysis.check_group_completed`、无 REL/MOV 日志
- 新字段全部通过 `safe_data()`，不被静默丢弃
- `task_log_summary()` 与 `diagnostic_log()` 可见层级计数
- legacy 日志事件名、顺序、旧字段不变
- 日志不含金额、行名、附注标题、文件路径、OCR 原文
- `LogEvent.schema_version` 仍为 `1`

**提交**

```text
feat: add verification logging and diagnostics
```

### 阶段 7：投影、编号、查询与 UI

**改动**

- `application/query_service.py`：按层级编号
- `presentation/view_models.py`：增加 `level/domain`
- `web/index.html`、`web/main.js`、`web/selectors.js`
- `web/renderers/result_table.js`、`web/renderers/detail_panel.js`
- `tests/test_verification_projection.py`

**验收**

- 三层各自 1..N
- 过滤/排序不重编号
- 详情编号一致
- 顶级只有“数据核对”，内部三层

**提交**

```text
feat: add per-level result projection
```

### 阶段 8：Excel 导出工厂

**改动**

- `presentation/export_factory.py`
- `presentation/excel_export.py`：抽公共 helper，保留 legacy
- `application/export_service.py`
- `tests/test_verification_export.py`

**验收**

- L1/L2/L3 三个 sheet
- 无 REL/MOV/语义范表 sheet
- 每层编号从 1 开始

**提交**

```text
feat: add verification export factory
```

### 阶段 9：achieve 档位启用与回归

**改动**

- `config/execution_profile.json`（新增，内容 `{"profile": "achieve"}`）
- `application/processing_service.py`：读取档位并传给 producer factory
- `tests/test_generic_guard.py`
- `tests/test_achieve_regression.py`

**验收**

- 全量测试通过
- 19 份年报回归只输出指标，不写期望数量
- 通用性守护通过
- REL/MOV 执行数、展示数、导出数均为 0
- 日志回归：每文件有 plan、三层 level、coverage、summary；无 kind 分组事件
- 支持包包含 `execution_profile`、`checks_by_level` 和 `verification`

**提交**

```text
chore: activate achieve execution profile
```

## 二十一、风险与回滚

### 21.1 L2 重构风险

`evaluate_notes` 与 `build_main_note_rows` 语义不同。缓解：

- 先新增 `NoteResolution`，不删除旧函数
- 用现有 fixture 做 parity 测试
- legacy 继续走原路径
- achieve 只走新路径
- 任何不一致先修新路径的通用结构规则，不回写报告特例

### 21.2 L3 语义差异

`evaluate_note_internal` 只处理声明式 `note_total`；结构引擎允许推断和 `note_subtotal`。缓解：

- legacy 保持 `evaluate_note_internal`
- achieve 使用结构引擎
- 对声明式 fixture 做 parity 测试
- 在覆盖中区分 `declared/inferred`

### 21.3 推断过度

结构推断可能把不属于同一段的明细算进去。缓解：

- 同表、同列、同口径、同期间、同币种、同单位
- 上一个合计/小计为边界
- 父行有子行时排除父行
- 多合计歧义直接 `not_verifiable`
- 记录 `component_source` 和 `inference_reason`

### 21.4 标题匹配被视为语义

`note_title_matches` 只做精确规范化匹配，不做相似度。缓解：

- 匹配失败直接 `TITLE_MISMATCH`
- 不换目标、不降级到金额匹配
- `match_basis` 写入 metadata

### 21.5 历史 envelope 无层级

缓解：

- `check_level` 默认空
- legacy 投影按 `__legacy__` 桶编号
- 不为历史数据猜测层级
- achieve 只处理新结果

### 21.6 性能

结构评估只构建一次，L1/L2/L3 共用 `families/facts_by_family/fact_by_id/note indexes`。禁止每个 Producer 各自重建索引。

### 21.7 回滚

- 把 `config/execution_profile.json` 改回 `{"profile": "legacy"}` 即可恢复
- `achieve` 代码保留，不影响 legacy
- 不删除 REL/MOV、不删除语义范表、不删除旧导出

## 二十二、待确认决策

1. **档位配置位置**：建议 `config/execution_profile.json`，环境变量 `AUDIT_EXECUTION_PROFILE` 可覆盖；代码默认仍为 `legacy`。
2. **L2 `loose_key` 是否允许**：建议允许，但只在唯一命中时使用，且必须记录 `match_basis=loose_key`；多候选一律 `无法核对`。
3. **标题匹配边界**：建议只做精确规范化匹配；不做相似度、不做同义词扩展。
4. **单分项合计**：建议 L3 不计入候选，但在覆盖中报告 `single_component_not_applicable`；L1 若为声明式单分项，仍按声明检查。
5. **历史 envelope 是否回填层级**：建议不回填，避免猜测。
6. **achieve 是否为分支默认**：建议代码默认 `legacy`，`achieve` 分支通过配置文件设为 `achieve`；这样合并回主干时不会意外改变全量行为。

## 二十三、完成定义

满足以下条件才算完成：

- [ ] `ACHIEVE_PLAN` 只包含 L1/L2/L3 三个 Producer
- [ ] achieve 不加载 161 条语义范表
- [ ] achieve 不调用 `evaluate_relations`/`evaluate_movements`
- [ ] L1 只读 `main_total_checks`，不读 `relation_checks`
- [ ] L2 每个 `NoteNeed` 恰好一条检查
- [ ] L3 每个候选恰好一条检查
- [ ] 所有 `无法核对` 都有 `reason_code`
- [ ] L1/L2/L3 各自从 1 开始编号
- [ ] 过滤、排序、分页不改变编号
- [ ] 详情编号等于列表编号
- [ ] Web 只显示“数据核对”及其三层
- [ ] Excel 只有 L1/L2/L3 结果 sheet 和结构证据 sheet
- [ ] legacy 全量测试保持通过
- [ ] 通用性守护测试通过
- [ ] 没有公司/年份/页码/表号/坐标/路径特化
- [ ] 没有 UI-only 隐藏、执行后过滤、静默丢弃、金额最近匹配
- [ ] `analysis.execution_plan_selected` 和三层 `analysis.verification_level_completed` 每文件发出
- [ ] achieve 不发 `analysis.check_group_completed`，不发任何 REL/MOV 日志
- [ ] `analysis.summary` 包含 `execution_profile` 和 L1/L2/L3 计数
- [ ] `safe_data()` 白名单覆盖所有新增字段，测试验证字段不被静默丢弃
- [ ] `task_log_summary()` 与 `diagnostic_log()` 包含层级汇总
- [ ] 日志只有聚合事件，不含金额、行名、附注标题、文件路径、OCR 原文
- [ ] `LogEvent.schema_version` 保持为 `1`，legacy 事件名与旧字段兼容

