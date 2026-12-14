# A2 achieve：处理中 65% 卡住修复方案

- 方案日期：2026-12-14
- 对应定位报告：`docs/架构更新/A2-achieve-处理中65卡住问题定位报告.md`
- 全局 OCR 调度实施设计：[A2-achieve-全局OCR调度实施设计.md](./A2-achieve-全局OCR调度实施设计.md)
- 方案性质：实施级修复方案，不在本文档中直接修改代码
- 核心目标：在限制并发和 OCR 超时风险的前提下，让长耗时 OCR 和后续分析持续产生真实、
  可诊断、单调递增的进度
- 架构约束：保留组合根、处理协调器、抽取阶段、事实组装、分析、持久化、查询和 UI 的现有职责边界

## 一、修复原则

1. **不修 OCR 业务算法**：只增加阶段边界、进度事件和资源调度，不改变 OCR 判定、融合规则和阈值。
2. **不改 L1/L2/L3 业务语义**：achieve 仍只装配 `L1/L2/L3` 三个 Producer，不因为进度修复引入 REL/MOV。
3. **UI 不推断业务阶段**：UI 只显示后端 ViewModel 中的 `percent/stage/substage/label`。
4. **进度由产生工作的组件上报**：页读取、OCR 规划、OCR 执行、通用抽取、附注事实和分析分别上报，不把多个阶段混成一个固定百分比。
5. **保留现有主链**：

```text
ProcessingCoordinator
  -> DocumentExtractionStage
  -> FactAssemblyStage
  -> AnalysisStage
  -> ResultPersistenceStage
  -> UnifiedResultEnvelope
  -> QueryService
  -> Web / Excel
```

6. **业务核心不依赖 application/UI**：`audit_core` 通过通用回调发出进度，`application/processing` 负责适配、持久化和日志。
7. **进度必须单调**：同一任务的文件进度不得因后续阶段开始而回退。
8. **同一输入的耗时和质量必须可回归**：同一 SHA 文件在单任务和多任务场景下必须保持
   相同结果；并发只能影响排队时间，不能让 OCR 批次超时并改变产物。
9. **并发限制属于调度层**：OCR 算法不自行猜测系统负载，全局任务调度器负责限制同时
   活跃的任务和 OCR 进程预算。

## 二、目标功能分区

### 2.1 进度契约

新增独立进度契约，建议放在：

```text
application/processing/progress_contract.py
```

职责：

- 定义阶段、子阶段、已完成数、总数和用户标签；
- 提供百分比和文本格式化；
- 不读写任务 JSON；
- 不依赖 Web。

建议契约：

```python
@dataclass(frozen=True)
class ProcessingProgress:
    stage: str
    substage: str
    completed: int | None
    total: int | None
    label: str
```

`ProgressRecorder.update()` 继续作为唯一持久化出口，新增：

- 百分比单调校验；
- 统一超时保存策略；
- 子阶段字段；
- 可选 `heartbeat` 标签；
- 结构化阶段日志。

任务 progress 向后兼容保留：

```json
{
  "percent": 48,
  "stage": "document_extraction",
  "substage": "ocr_execution",
  "label": "OCR 批次 4/12",
  "completed": 4,
  "total": 12,
  "updated": "2026-12-14T..."
}
```

旧读取端缺少 `substage/completed/total` 时仍可正常工作。

### 2.2 文档抽取阶段

保留：

```text
application/processing/extraction_stage.py
```

职责扩展为：

1. 调用 `prepare_document()` 时传入 `preparation_progress` 回调；
2. 将底层准备事件翻译成统一 `ProcessingProgress`；
3. 继续负责主表通用提取和产物挂载；
4. 不直接写 UI、不拼任务 JSON。

建议阶段映射：

| 区间 | 子阶段 | 标签示例 |
| --- | --- | --- |
| `3%..5%` | `preparing` | 准备解析 |
| `5%..35%` | `document_read` | 读取 PDF 页 120/373 |
| `35%..38%` | `ocr_planning` | 规划 OCR 目标 |
| `38%..62%` | `ocr_execution` | OCR 批次 4/12 |
| `62%..65%` | `document_finalize` | 合并页面结构与 OCR 结果 |
| `65%..75%` | `generic_extraction` | 主表事实提取 |
| `75%..88%` | `note_facts` | 附注事实生产 |
| `88%..99%` | `analysis` | L1/L2/L3 数据核对 |
| `100%` | `done` | 解析完成 |

百分比区间集中配置，不在多个组件中硬编码。

### 2.3 文档准备核心

保留：

```text
audit_core/extraction/preparation.py
```

新增可选参数：

```python
progress: Callable[[PreparationProgress], None] | None = None
```

建议在以下边界发出事件：

1. 页读取开始；
2. 页读取完成；
3. 目录解析完成；
4. 覆盖率分析完成；
5. OCR 规划完成，带 `target_count` 和 `batch_count`；
6. OCR 每批完成；
7. 首轮 OCR 完成；
8. 每轮 follow-up OCR 开始和完成；
9. 最终质量报告完成。

`prepare_document()` 不计算用户可见总百分比，只报告“已完成多少、总共多少、当前做什么”。百分比由 application 适配层统一映射。

### 2.4 OCR 执行

保留：

```text
audit_core/extraction/ocr_executor.py
```

新增可选 `progress` 回调，只在批次完成时上报：

```python
{
    "completed_batches": 4,
    "total_batches": 12,
    "completed_targets": 288,
    "total_targets": 420,
    "failed_targets": 1,
}
```

要求：

- future 完成时上报，不等待所有 future 结束后一次性上报；
- 多 worker 下按实际完成数累加；
- 单页 fallback 也计入目标进度；
- 每次批次超时都记录 `batch_id/target_count/duration/timeout`；
- 超时不能被静默当作空 OCR 成功；
- 不允许通过无上限增大 180 秒超时来掩盖并发问题，应先限制并发和调整批次大小；
- 不记录 OCR 原文、金额、页码正文或文件路径；
- 不改变 OCR 输出结构。

### 2.5 分析和 L1/L2/L3

保留：

```text
application/processing/analysis_stage.py
```

分析开始前上报：

```text
88%，analysis，准备执行 L1/L2/L3 数据核对
```

建议 `VerificationExecutor` 增加可选层级回调：

```text
L1 开始 / 完成
L2 开始 / 完成
L3 开始 / 完成
```

`AnalysisStage` 只负责把回调映射到进度，不直接理解 Producer 内部逻辑。

legacy 档位保持兼容，可显示 analysis 总阶段，不伪造 L1/L2/L3 进度。

### 2.6 任务调度

开发前必须查看：[全局 OCR 调度实施设计](./A2-achieve-全局OCR调度实施设计.md)。

当前 `app._launch_processing()` 为每个上传文件立即启动线程。建议新增：

```text
application/processing_scheduler.py
```

职责：

- 接收已创建的 Web 任务；
- 维护有界待处理队列；
- 按全局并发上限启动后续处理线程；
- 持有跨任务的 OCR 资源预算或信号量，避免每个任务独立占满 2 个 OCR worker；
- 任务完成、失败或取消后释放槽位；
- 不包含抽取、分析和持久化业务。

`ProcessingCoordinator` 继续只负责单任务阶段顺序，不承担全局排队。

建议新增配置：

```json
{
  "max_active_tasks": 1,
  "max_global_ocr_processes": 2,
  "queue_label": "等待处理"
}
```

默认先保守设为单任务和全局 2 个 OCR 进程，再根据真实机器验收调整。单任务内部 OCR
worker 配置继续保留，但不能越过全局预算。

调度器必须与现有 `ACTIVE_TASKS`、删除保护和日志会话兼容。

### 2.7 日志

保留现有 `stage.started/stage.finished`，新增有界子阶段事件：

```text
processing.substage_started
processing.substage_finished
processing.ocr_batch_completed
processing.progress_checkpoint
```

每个事件只包含计数、阶段名、耗时和状态，不包含正文、金额、OCR 文本。

要求：

- 子阶段事件数量有界；
- OCR 批次事件按批次，不按每个词或每个单元格；
- 进度日志和任务 progress 使用同一个事件来源；
- 诊断中能直接看到最后子阶段、最后心跳、OCR 完成批次和质量摘要。

### 2.8 UI

保留现有任务轮询和文件进度条，只增强展示字段：

- 优先显示 `progress.label`；
- `substage` 作为次级状态或 tooltip；
- `completed/total` 存在时显示真实批次进度；
- task list 的批次百分比继续按文件平均值计算；
- 不新增前端业务判断；
- 不对 achieve 和 legacy 写 `if` 分支，模式差异仍由 ViewModel 提供。

可选增强：

- 显示“最后更新于 N 分钟前”；
- 超过阈值无进度但仍有资源采样时显示“OCR 仍在运行”，该状态必须来自后端诊断字段，不由前端猜测。

### 2.9 完成语义和警告

空结果警告必须按事实数量生成，而不是仅按 `checks == 0` 假定已有 `AmountFact`：

```text
facts == 0:
  已提取金额单元格，但没有生成可绑定 AmountFact；未生成自动结论。

facts > 0, checks == 0:
  已生成 AmountFact，但没有足够且唯一的同口径事实执行通用规则；未生成自动结论。
```

完成状态必须一次性提交：

1. 先完成 envelope、diagnostics、timings、warning 和统计；
2. 再设置 source `done` 和 progress `100`；
3. 再计算并设置 task `complete/partial`；
4. 最后统一保存任务、索引和 view cache。

`ProgressRecorder.update(..., force=True)` 不能在最终字段尚未完成时提前持久化一个可被 UI
读取的半成品状态。

## 三、代码结构保持要求

### 3.1 依赖方向

```text
audit_core
  -> 通用 progress event

application/processing
  -> progress adapter / recorder

application/query_service
  -> TaskView / SourceView projection

web
  -> 只消费 ViewModel
```

禁止：

- `audit_core` 导入 `application` 或 `web`；
- `ProcessingCoordinator` 直接读取 OCR 批次内部对象；
- UI 根据 `label` 字符串反推阶段；
- 在多个模块复制百分比公式；
- 在 `DocumentExtractionStage` 中写任务 JSON；
- 在 `ProgressRecorder` 中实现 OCR 或分析业务。

### 3.2 单一组合根

achieve/legacy 的装配仍只发生在：

```text
audit_core/organizer/verification/strategy.py::build_execution_strategy()
```

进度修复不得新增散落的 `if achieve`。分析阶段进度可以由策略回调提供，但档位选择仍在组合根。

### 3.3 单一进度出口

任务 JSON 的 progress 只由 `ProgressRecorder` 写入。其他阶段通过回调或返回事件上报，不直接修改：

```python
source["progress"] = {...}
```

这样可以统一处理：

- 百分比单调；
- 节流保存；
- `updated` 时间；
- 子阶段字段；
- 日志顺序；
- 失败和完成状态。

## 四、实施阶段

以下小节按功能边界说明，不表示实施先后。实际实施顺序应为：

1. 增加全局任务和 OCR 并发预算；
2. 冻结同 SHA 文件基线并补超时、重试、结果一致性测试；
3. 补 OCR 子阶段进度和诊断；
4. 修正完成状态原子性和警告语义；
5. 增加分析阶段进度；
6. 最后调整 UI 展示。

### 阶段 1：冻结同 SHA 基线并补契约测试

修改范围：

- `application/processing/progress.py`
- 新增 `application/processing/progress_contract.py`
- 相关单元测试

内容：

1. 以 `20261208-r5-real-a-final2` 的太平文件为基线，冻结 SHA、页面方法、OCR 目标、
   process starts、失败数、fact/check/amount cell 和 canonical 指纹；
2. 记录串行基线 `source_total_seconds=276.02s`、文档抽取 `169.69s`、OCR `113.53s`；
3. 定义 `ProcessingProgress`；
4. 为 `ProgressRecorder` 增加子阶段和单调性；
5. 保持旧 progress JSON 可读；
6. 补齐现有进度字段兼容测试。

验收：

- 旧测试通过；
- 同 SHA 文件在未改业务代码时能复现基线产物；
- 同一文件进度不会从 `65` 回退到 `35`；
- 旧 `percent/stage/label` 字段保持存在。

### 阶段 2：文档准备子阶段

修改范围：

- `audit_core/extraction/preparation.py`
- `application/processing/extraction_stage.py`
- `application/processing/coordinator.py`
- 抽取准备测试

内容：

1. 为 `prepare_document()` 增加通用 progress 回调；
2. 在页读取、目录、覆盖率、OCR 规划、OCR 执行、复分析和 follow-up 边界发事件；
3. 由 `DocumentExtractionStage` 统一映射百分比；
4. 删除 coordinator 中 `5 + 60 * done/total` 的业务百分比公式，移动到阶段映射器。

验收：

- 页读取完成后不再固定在 `65%`；
- OCR 期间持续更新；
- 单个无 OCR 文件仍正常完成；
- 单个扫描 PDF 能显示批次完成数；
- OCR 失败仍进入失败状态，不因进度回调异常改变业务结果。

### 阶段 3：OCR 批次进度和日志

修改范围：

- `audit_core/extraction/ocr_executor.py`
- `audit_core/extraction/preparation.py`
- `observability/contracts.py`
- `application/task_logging.py`
- OCR 和日志测试

内容：

1. future 完成即上报；
2. 聚合 `completed_batches/total_batches` 和 `completed_targets/total_targets`；
3. 记录每批耗时、超时、重试和失败原因；
4. 写入有界结构化日志；
5. 扩展诊断中的最后子阶段和心跳信息；
6. 不在日志中写 OCR 原文。

验收：

- 长 OCR 期间每批完成都有进度；
- events 数量按批次和阶段增长，不按每个 OCR word 增长；
- 诊断可区分“OCR 正在执行”“OCR 已完成”“OCR 失败”；
- 并发压力导致的超时不会伪装成成功，且能在诊断中看到超时批次；
- `safe_data()` 白名单不丢字段。

### 阶段 4：全局任务调度

实施细节以[全局 OCR 调度实施设计](./A2-achieve-全局OCR调度实施设计.md)为准。该设计细化到
任务状态机、FIFO 队列、资源准入、全局 Tesseract 预算、超时退避、重启恢复、UI 和测试。

修改范围：

- 新增 `application/processing_scheduler.py`
- `app.py` 组合根接入
- `application/task_service.py`
- 调度、删除、清理和任务状态测试

内容：

1. 用有界队列替换“每个上传文件立即起线程”；
2. 默认单任务处理，并增加全局 OCR 进程预算；
3. 排队任务保持 `queued`，progress 显示“等待处理”；
4. 删除保护继续依据 active task；
5. 关闭、重跑、重新提取和日志生命周期保持兼容；
6. 调度器需要暴露当前 active 数、排队数和 OCR 预算占用，供诊断使用。

验收：

- 一次上传 5 个 PDF 时，最多只有配置数量的任务进入 active processing；
- 全局 Tesseract 进程数不超过配置预算；
- 未启动任务仍可显示等待状态；
- 删除正在排队的任务不会影响后续队列；
- 调度器异常不会阻塞健康接口和任务列表。

### 阶段 5：分析阶段进度

修改范围：

- `application/processing/analysis_stage.py`
- `audit_core/organizer/verification/executor.py`
- `audit_core/organizer/verification/plan.py`
- achieve 和 legacy 回归测试

内容：

1. 分析开始和结束上报；
2. achieve 下 Executor 按 L1/L2/L3 发层级开始和完成事件；
3. legacy 保留兼容的分析总阶段；
4. 仍不在 evaluator 内散落 `if achieve`。

验收：

- achieve 分析期间 UI 能显示当前层级；
- legacy 的旧检查结果不变；
- achieve 的 REL/MOV 执行数仍为 0；
- L1/L2/L3 各自的检查、覆盖、日志和导出计数不变。

### 阶段 6：UI 增强

修改范围：

- `web/main.js`
- `web/renderers/task_list.js`（仅在需要时）
- `web/style.css`
- ViewModel 和前端契约测试

内容：

1. 展示 `substage` 和真实 `completed/total`；
2. 保持文件进度条和数据核对区结构；
3. 不在前端读取任务 JSON 内部字段；
4. 不在前端按档位改变进度逻辑。

验收：

- 65% 位置仍有后续更新；
- 标签能说明当前是 OCR 规划、OCR 批次、通用抽取还是分析；
- 有 `facts=0` 时不能显示“已生成 AmountFact”；
- 桌面和窄屏下文本不溢出，状态切换不跳动；
- 旧任务没有新字段时正常显示原 label。

### 阶段 7：完成状态原子性

修改范围：

- `application/processing/coordinator.py`
- `application/processing/progress.py`
- `application/task_service.py`
- 任务状态和 QueryService 测试

内容：

1. 将 `AmountFact`、warning、timings 和诊断写入统一到文件完成收尾；
2. 在文件完成收尾前不保存可被 UI 消费的 `source=done` 状态；
3. 单文件任务在源文件完成后立即确定 task 最终状态；
4. 多文件任务明确区分“当前文件完成”和“整个任务完成”；
5. 避免 `processing + done + warning` 出现在同一个持久化快照中。

验收：

- `/api/tasks/{id}/view` 不返回 `task.status=processing` 且 `source.status=done` 的最终态；
- 警告只在任务最终状态确定后展示；
- 失败、部分完成和重跑语义保持兼容。

## 五、测试矩阵

| 测试 | 覆盖点 |
| --- | --- |
| `ProgressContractTests` | 百分比单调、字段兼容、未知字段不破坏读取 |
| `PreparationProgressTests` | 页读取、目录、规划、执行、复分析、follow-up 的事件顺序 |
| `OcrProgressTests` | future 完成即上报、批次总数、失败目标计数 |
| `ExtractionStageProgressTests` | 底层事件到用户标签和百分比的映射 |
| `ProcessingCoordinatorTests` | 失败和完成时最终状态、日志顺序和持久化 |
| `ProcessingSchedulerTests` | 全局并发上限、排队、删除、重跑 |
| `OcrConcurrencyIsolationTests` | 多任务场景下全局 OCR 进程数不超预算 |
| `OcrTimeoutParityTests` | 同 SHA 文件单任务与多任务结果、扫描页数和超时数一致 |
| `CompletionStateTests` | source 完成、task 最终状态、warning 和 view cache 原子一致 |
| `WarningSemanticsTests` | `facts=0` 和 `facts>0, checks=0` 使用不同警告 |
| `AnalysisProgressTests` | achieve 三层开始/完成，legacy 兼容 |
| `TaskLogSummaryTests` | 最后子阶段、最后心跳、OCR 批次摘要 |
| `TaskViewProgressTests` | QueryService 保留 `substage/completed/total` |
| `WebProgressTests` | 任务列表和文件进度条使用后端字段 |
| `VerificationRegressionTests` | L1/L2/L3 计数、覆盖、日志和导出无变化 |

真实文件验收：

1. 单个文本型 PDF；
2. 单个扫描型 PDF；
3. 单个含 OCR follow-up 的 PDF；
4. 同一 SHA 文件单任务运行；
5. 同一 SHA 文件与其他 4 个 PDF 一起上传；
6. 一次上传 5 个 PDF 的排队和预算占用；
7. 一个失败或不可支持文件；
8. `legacy` 和 `achieve` 各跑一次分析。

每组必须记录：

- 最后进度更新时间间隔；
- OCR 目标数、批次数、完成数；
- 每阶段耗时；
- 峰值内存和 Tesseract 数量；
- OCR 超时、重试和失败目标数；
- 单任务与多任务同 SHA 的文件 SHA、页面方法、fact/check/pending 和 canonical 指纹；
- 最终任务状态、检查数和导出结果。

## 六、验收标准

### 6.1 功能验收

- `document_extraction` 期间不再长期只显示一个固定百分比；
- OCR 进行中能看到自增批次或目标进度；
- 同 SHA 文件在单任务和多任务场景下不因 OCR 超时改变结果；
- generic extraction、note facts、analysis 均有明确阶段；
- 完成状态仍为 `100% / done`；
- 失败状态仍为 `100% / failed` 并保留错误原因；
- 警告能准确区分“没有 AmountFact”和“有 AmountFact 但没有可执行检查”；
- 任务列表、详情、诊断和导出不发生功能回归。

### 6.2 结构验收

- `ProcessingCoordinator` 仍是阶段编排者；
- `DocumentExtractionStage` 仍只负责文档抽取和主表事实准备；
- `FactAssemblyStage` 仍负责附注事实和 FactCollection；
- `AnalysisStage` 仍负责调用 Producer；
- `ProgressRecorder` 是唯一任务进度持久化出口；
- `ProcessingScheduler` 只负责全局任务排队，不进入处理业务；
- OCR 并发预算归调度器统一管理，不散落到 OCR executor 的全局变量；
- `audit_core` 不依赖 application/web。

### 6.3 回归验收

- 现有全部测试通过；
- Python 编译通过；
- `node --check web/main.js` 通过；
- `git diff --check` 通过；
- `legacy` 结果、canonical 指纹和旧导出保持兼容；
- `achieve` 中 REL/MOV 执行数、展示数和导出数仍为 0；
- 日志无 OCR 原文、金额、财务报表正文或本地绝对路径。

### 6.4 性能验收

- 单文件处理不因进度回调产生明显额外耗时；
- OCR 完成回调不阻塞 OCR worker；
- 5 文件批次在全局并发限制下不出现多任务同时抢占全部 OCR 资源；
- 同 SHA 文件单任务总耗时不得超过历史基线的约定上限；
- 正常支持的批次在验收中不得出现 `timed out after 180.0 seconds`；
- 峰值内存和 Tesseract 数量可记录、可解释、可控。

## 七、提交策略

建议按功能拆分提交：

1. `test: 冻结同SHA文件OCR耗时和结果基线`
2. `feat: 增加Web任务和OCR全局并发预算`
3. `feat: 记录OCR超时重试和批次进度`
4. `feat: 上报文档准备子阶段进度`
5. `feat: 修正空结果警告和完成状态原子性`
6. `feat: 上报L1L2L3分析阶段进度`
7. `feat: 展示任务子阶段和真实批次进度`
8. `test: 完成单任务与多任务同SHA验收`
9. `docs: 记录并发和进度修复验收结果`

每个提交前必须执行相关测试、Python 编译、`node --check web/main.js` 和 `git diff --check`。

## 八、回滚边界

- 进度回调全部为可选参数，缺失时保留原有处理结果；
- 调度器可通过配置把并发上限设为 `1`；
- 新 progress 字段向后兼容，旧任务无需迁移；
- 回滚不得删除既有任务、结果、日志和人工复核记录；
- achieve/legacy 分析策略和检查语义不受进度修复回滚影响。

## 九、完成后文档

修复实施后新增独立验收报告，至少记录：

- 5 文件现场复现结果；
- 同 SHA 文件单任务与多任务耗时、超时和结果指纹对照；
- 65% 前后实际进度变化；
- OCR 批次和 follow-up 完成情况；
- 单任务与多任务并发差异；
- legacy/achieve 两档检查计数；
- 日志、诊断、UI 和导出截图或产物路径；
- 测试、编译、前端语法和差异检查结果。
