# A2 achieve：全局 OCR 调度实施设计

- 文档日期：2026-12-14
- 对应分支：`achieve`
- 上游定位：`docs/架构更新/A2-achieve-处理中65卡住问题定位报告.md`
- 上游修复方案：`docs/架构更新/A2-achieve-处理中65卡住修复方案.md`
- 真实验收报告：`docs/架构更新/A2-achieve-全局OCR调度真实验收报告.md`
- 文档性质：实施级设计，不直接修改业务代码
- 核心结论：任务按 FIFO 排队，内存和 CPU 只作为任务准入条件；所有任务共享独立的全局 OCR 进程预算

## 一、一页结论

本次修复采用两层并发控制，而不是仅按内存给任务排序：

```text
第一层：ProcessingScheduler
  控制同时进入处理链的任务数

第二层：TesseractProcessBudget
  控制进程内所有 Tesseract 子进程总数
```

默认配置：

```text
max_active_tasks = 1
max_global_ocr_processes = 2
queue_policy = FIFO
```

行为定义：

1. Web 上传后，任务先进入持久化 `queued` 状态。
2. 调度器按提交顺序选择队首任务，不按内存大小重新排序。
3. 只有资源准入条件满足时，队首任务才进入 `processing`。
4. 单任务内部最多使用 2 个 OCR worker，但所有任务共享全局 2 个 Tesseract 进程额度。
5. 等待 OCR 预算的时间不计入 Tesseract 的 180 秒批次超时。
6. OCR 超时后先释放预算并退避，不允许立即在高压状态下继续创建更多进程。
7. 任务完成后释放活动槽位，调度器继续检查下一项。

这能保持任务顺序可预期，同时避免“5 个大文件同时 OCR”再次发生。

## 二、目标与非目标

### 2.1 目标

- 防止多个 Web 任务同时占满 CPU、内存和 Tesseract 进程。
- 让所有 OCR 子进程受同一个全局预算控制。
- 在资源不足时保留排队任务，而不是继续启动。
- 等待资源、等待任务和 OCR 超时在 UI 与日志中可区分。
- 任务删除、关闭、重跑、重新提取、服务重启保持可解释。
- 同一 SHA 文件在单任务和多任务场景下保持相同产物。
- 保持 `ProcessingCoordinator` 只负责单任务阶段顺序。

### 2.2 非目标

- 不修改 OCR 识别算法、融合阈值和语言选择规则。
- 不通过简单增大 180 秒超时掩盖并发问题。
- 不按文件大小或公司名称写特化规则。
- 不在 `audit_core` 中导入 `application` 或 `web`。
- 不把全局队列逻辑塞进 `ProcessingCoordinator`。
- 首版不实现复杂的历史耗时预测或机器学习调度。

## 三、关键设计决策

### 3.1 不使用“按内存排序”

内存是动态资源，不能可靠代表任务工作量。按内存重排会造成：

- 同一任务等待顺序不可预测；
- 大任务可能长期占用队首；
- 小任务无法稳定优先完成；
- 内存恢复后仍需要额外的准入控制。

首版采用：

```text
FIFO + 资源准入
```

即：任务顺序仍按提交顺序，内存/CPU 只决定队首任务现在能否启动。

### 3.2 任务并发和 OCR 进程并发分离

`max_active_tasks` 控制整个处理链的任务数，包括 PDF 读取、OCR、事实生产、分析和持久化。

`max_global_ocr_processes` 只控制实际 Tesseract 子进程数。

两者必须同时存在：

- 只控制任务数，分析任务仍可能同时启动多个 OCR worker；
- 只控制 OCR 进程数，多个任务仍可能同时读取大 PDF、构建事实和占用内存；
- 两层同时限制，才能保持资源预算稳定。

### 3.3 默认保守配置

首版默认：

```json
{
  "max_active_tasks": 1,
  "max_global_ocr_processes": 2
}
```

单任务仍可使用 2 个 OCR worker，与本次串行基线一致。若低内存机器验收仍超时，可把全局预算降为 `1`。

### 3.4 内存不是唯一准入条件

资源准入至少观察：

- 可用内存；
- 当前活跃任务数；
- 当前 Tesseract 进程数；
- CPU 归一化负载，环境支持时启用。

当资源采样不可用时，不伪造资源值。调度器记录 `resource_unknown`，保守地只允许配置上限内的准入，并禁止自动扩大并发。

## 四、目标结构与依赖方向

```text
app.py 组合根
  -> ProcessingScheduler
       -> TaskService
       -> ResourceSampler
       -> AdmissionPolicy
       -> OcrBackpressureState
       -> run_task callback

ProcessingService
  -> TesseractProcessBudget
  -> OcrBackpressureState
       -> document._ocr_page
       -> ocr_executor.execute_ocr_graph
       -> note_refinement

ProcessingCoordinator
  -> 只负责单任务阶段顺序
```

依赖要求：

- `application.processing_scheduler` 可以依赖任务生命周期和运行回调；
- `application.processing_scheduler` 不依赖 OCR 算法；
- `audit_core.extraction` 只依赖通用预算接口；
- `web` 只消费 TaskView 和 scheduler 快照；
- `ProcessingCoordinator` 不判断全局排队。

## 五、核心模型

### 5.1 队列项

建议在 `application/processing_scheduler.py` 定义：

```python
@dataclass(frozen=True)
class ScheduledTask:
    task_id: str
    stage: str
    submitted_at: str
    enqueue_seq: int
    priority: int = 0
    attempt: int = 0
    terminology: Any = None
```

排序键：

```python
(priority, enqueue_seq)
```

`enqueue_seq` 由调度器在持锁状态下单调递增。首版所有 Web 任务使用 `priority=0`，
因此严格等价于 FIFO；不依赖时间字符串精度。

`terminology` 只保存在内存队列项中，不写入任务 JSON。

### 5.2 调度器快照

```python
@dataclass(frozen=True)
class SchedulerSnapshot:
    running: bool
    active_task_ids: tuple[str, ...]
    queued_task_ids: tuple[str, ...]
    max_active_tasks: int
    max_global_ocr_processes: int
    available_memory_bytes: int | None
    cpu_load_per_cpu: float | None
    tesseract_processes: int | None
    admission_state: str
    admission_reason: str
    updated_at: str
```

`admission_state`：

```text
READY
MEMORY_LOW
CPU_BUSY
ACTIVE_LIMIT
OCR_BUDGET_COOLDOWN
RESOURCE_UNKNOWN
STOPPING
```

### 5.3 资源采样接口

```python
class ResourceSampler(Protocol):
    def sample(self) -> ResourceSnapshot: ...
```

生产实现复用并扩展现有：

```text
observability/resource.py
```

建议增加：

- `total_memory_bytes`
- `available_memory_bytes`
- `cpu_count`
- `load_average_1m_milli`
- `tesseract_processes`

跨平台要求：

- Linux：`/proc/meminfo` 和 `os.getloadavg()`；
- Windows：`GlobalMemoryStatusEx`，CPU 不可获取时返回未知；
- 其他平台：可用则采样，不可用返回 `None`；
- 不得因为采样失败阻塞健康检查或永久停止队列。

`tesseract_processes` 是系统级观测值，可能包含本应用以外的 Tesseract 进程；它用于保守
判断资源压力。`TesseractProcessBudget` 只限制本应用启动的进程。二者语义不得混用。

### 5.4 全局 OCR 压力状态

建议在 `audit_core/extraction/tesseract_budget.py` 定义：

```python
class OcrBackpressureState:
    def record_timeout(self, at_monotonic: float) -> None: ...
    def record_success(self) -> None: ...
    def cooldown_remaining(self, at_monotonic: float) -> float: ...
    def snapshot(self) -> dict[str, Any]: ...
```

组合根创建同一实例并同时注入：

```text
tesseract_runner -> 上报 timeout / success
ProcessingScheduler -> 读取 cooldown 并暂停准入
```

不得让 OCR executor 和各任务各自维护自己的 cooldown 状态。

## 六、任务状态机

### 6.1 持久化状态

Web 任务：

```text
queued
  -> processing
       -> complete
       -> partial
```

源文件状态：

```text
queued
  -> processing
       -> done
       -> failed
```

`active`、`waiting`、`admitted` 是调度器内存状态，不新增同名任务业务状态。

### 6.2 状态转换规则

| 事件 | task.status | source.status | progress |
| --- | --- | --- | --- |
| Web 创建任务 | `queued` | `queued` | `0 / queued / 等待处理` |
| 调度器准入 | `processing` | 保持 `queued` | 由 coordinator 改成准备状态 |
| coordinator 开始文件 | `processing` | `processing` | `3 / preparing` |
| 文件完成 | `processing` 或最终状态 | `done` | `100 / done` |
| 全部文件完成 | `complete` | 各文件最终状态 | 不变 |
| 调度器运行异常 | `partial` | 未完成源文件为 `failed` | `100 / failed` |

约束：

- `TaskService.create()` 为 Web 任务增加显式 `initial_status="queued"`；
- batch 和测试继续可使用原有 `processing` 初始状态；
- 只有调度器可以说“任务已获准运行”；
- `TaskService` 提供原子的 `mark_processing(task_id)`；
- 任务完成状态由协调器计算，调度器只负责释放槽位。

### 6.3 队列元数据

任务 JSON 增加向后兼容字段：

```json
{
  "queue": {
    "state": "waiting",
    "position": 2,
    "submitted_at": "2026-12-14T11:00:00+08:00",
    "admitted_at": "",
    "wait_seconds": 0,
    "reason": "memory_low"
  }
}
```

`queue` 只记录排队生命周期，不写敏感文件内容。

## 七、队列和公平性

### 7.1 数据结构

首版使用：

```python
heap = []
heapq.heappush(heap, (priority, enqueue_seq, task))
```

排序键：

```text
priority -> enqueue_seq
```

虽然内部使用 heap，首版所有任务优先级相同，所以行为是 FIFO。

### 7.2 去重

同一 `task_id` 不得同时存在于：

- waiting queue；
- active set；
- admitted-submit 过程。

`submit()` 在锁内检查，重复提交只返回当前状态，不新增队列项。

### 7.3 公平性

- 不按文件大小重排；
- 不允许新任务无条件插队；
- 重跑和重新提取首版使用普通优先级；
- 后续如需优先，只允许显式 `priority`，不得根据公司、年份、文件名或内存猜优先级。

### 7.4 队列上限

配置：

```json
{
  "max_waiting_tasks": 100
}
```

超过上限时，上传接口返回明确错误：

```text
处理队列已满，请等待现有任务完成
```

不得静默丢弃任务。

实现顺序：

1. 上传接口先调用 `scheduler.has_capacity()` 做快速检查；
2. 创建任务后调用 `scheduler.submit()` 在锁内再次确认；
3. 若 submit 仍遇到 `QueueFull`，删除刚创建且尚未被消费者看到的任务记录；
4. 同时删除本次刚写入但未被任何已接受任务引用的上传文件；
5. 返回 `429`，不得留下孤儿任务或孤儿文件。

## 八、资源准入

### 8.1 推荐配置

```json
{
  "resource_gate": {
    "enabled": true,
    "hard_min_available_memory_bytes": 268435456,
    "additional_task_memory_reserve_ratio": 0.12,
    "max_load_per_cpu": 0.85,
    "sample_interval_seconds": 2,
    "unknown_resource_policy": "conservative"
  }
}
```

首任务只受硬下限保护：

```text
available_memory >= hard_min_available_memory_bytes
```

增加第二个及后续 active task 时，还要求：

```text
available_memory >= total_memory_bytes * additional_task_memory_reserve_ratio
```

这样不会因为系统缓存占用导致 `active=0` 时永久不启动，也避免资源已经紧张时继续扩大任务并发。

### 8.2 准入判断顺序

```text
1. scheduler 是否运行
2. active_tasks 是否达到 max_active_tasks
3. 是否有待处理任务
4. 资源采样是否有效
5. active=0 时，available_memory 是否高于硬下限
6. active>0 时，available_memory 是否满足额外任务保留比例
7. active>0 时，load_per_cpu <= max_load_per_cpu，环境可获取时
8. OCR 是否处于全局 cooldown
```

### 8.3 资源未知

当内存或 CPU 采样不可用：

- `admission_state=RESOURCE_UNKNOWN`；
- 若 `unknown_resource_policy=conservative`，只允许 `max_active_tasks=1`；
- 不自动提升并发；
- 每 5 秒重新采样；
- UI 显示“资源状态不可用，保守处理中”；
- 日志每个状态只记录一次变化，避免刷屏。

### 8.4 资源恢复

资源不足时不轮询创建线程。调度器使用 Condition 等待：

```python
condition.wait(timeout=sample_interval_seconds)
```

完成事件、取消事件、资源采样超时都会唤醒 dispatcher。

## 九、全局 Tesseract 进程预算

### 9.1 新增预算对象

建议新增：

```text
audit_core/extraction/tesseract_budget.py
```

接口：

```python
class TesseractProcessBudget:
    @contextmanager
    def acquire(
        self,
        *,
        task_id: str = "",
        reason: str = "",
        cancel: Callable[[], bool] | None = None,
    ) -> Iterator[None]: ...

    def snapshot(self) -> dict[str, Any]: ...
```

实现使用 `Condition + deque` 保证 FIFO，不使用裸 `BoundedSemaphore` 以实现可观测和可取消等待。

### 9.2 接入所有 Tesseract 启动点

进程内当前有两类 Tesseract 启动：

```text
audit_core/extraction/document.py::_ocr_page
audit_core/extraction/ocr_executor.py::_run_tesseract_batch
```

建议抽出：

```text
audit_core/extraction/tesseract_runner.py
```

职责：

- 统一构造命令；
- 统一获取全局预算；
- 统一处理超时和返回码；
- 统一记录耗时；
- 统一释放预算。

`_ocr_page()` 和 `_run_tesseract_batch()` 都通过该 runner 启动子进程。

### 9.3 注入路径

组合根创建单例预算：

```text
app.py
  -> build WebServices
       -> TesseractProcessBudget(capacity)
       -> ProcessingService(ocr_budget=budget)
```

传递路径：

```text
ProcessingService
  -> DocumentExtractionStage
       -> prepare_document(..., ocr_budget=budget)
            -> execute_ocr_graph(..., ocr_budget=budget)
            -> navigation OCR
  -> FactAssemblyStage
       -> refine_note_ocr_pages(..., ocr_budget=budget)
```

所有可选参数默认 `None`，保持测试和非 Web 调用兼容。

### 9.4 超时计时边界

```text
开始等待全局预算
  -> 不计入 OCR 超时
获得预算
  -> 启动计时
  -> subprocess.run(timeout=180)
  -> finally 释放预算
```

否则排队等待会伪装成 Tesseract 超时。

### 9.5 预算日志

新增事件：

```text
ocr.budget_wait_started
ocr.budget_acquired
ocr.budget_released
ocr.budget_wait_cancelled
```

字段：

```text
task_id
file_id
batch_id
budget_capacity
active_processes
waiting_processes
wait_seconds
```

不记录 OCR 原文和金额。

## 十、OCR 超时与退避

### 10.1 失败分类

每次 Tesseract 执行必须记录：

```text
success
timeout
return_code
launch_error
budget_wait_timeout
cancelled
```

`budget_wait_timeout` 与 Tesseract `timeout` 必须分开。

### 10.2 全局压力触发

`OcrBackpressureState` 在时间窗口内累计超时：

```text
timeout_count >= global_timeout_threshold
  -> cooldown_until = now + global_cooldown_seconds
```

cooldown 期间：

- 不启动新的 active task；
- 当前任务可以完成非 OCR 阶段；
- 当前任务需要 OCR 时必须继续等待全局预算和 cooldown；
- cooldown 结束后只恢复一个 admission，不一次性放行全部队列。

### 10.3 批次超时

首版策略：

1. 批次首次超时后，释放预算。
2. 在预算外等待 `timeout_backoff_seconds[0]`。
3. 若任务仍未取消，使用更小批次重试一次。
4. 再次超时则将对应目标标记失败，不无限重试。
5. 连续超时达到阈值时，调度器进入全局 `OCR_BUDGET_COOLDOWN`。

建议配置：

```json
{
  "ocr_backoff": {
    "timeout_retry_attempts": 1,
    "timeout_backoff_seconds": [15, 60],
    "small_batch_max_targets": 2,
    "global_timeout_threshold": 2,
    "global_cooldown_seconds": 30
  }
}
```

### 10.4 禁止策略

- 不得在超时后立即原并发重试；
- 不得通过简单把 180 秒改成 600 秒解决资源竞争；
- 不得把超时批次当作空 OCR 成功；
- 不得继续给已经取消的任务申请预算。

## 十一、调度器执行流程

### 11.1 组件

```python
class ProcessingScheduler:
    def start(self) -> None: ...
    def stop(self, *, drain: bool = False) -> None: ...
    def submit(self, task: ScheduledTask) -> QueueState: ...
    def cancel(self, task_id: str) -> bool: ...
    def snapshot(self) -> SchedulerSnapshot: ...
```

内部依赖：

- `condition`
- `heap`
- `active`
- `ThreadPoolExecutor(max_workers=max_active_tasks)`
- `resource_sampler`
- `admission_policy`
- `run_item` callback
- `task_lifecycle`

### 11.2 Dispatcher 伪代码

```python
while not stopping:
    with condition:
        while not can_dispatch_locked():
            update_admission_state_locked()
            condition.wait(timeout=sample_interval)
        item = queue.heappop()
        active[item.task_id] = item

    try:
        task_lifecycle.mark_processing(item.task_id)
        future = executor.submit(run_item, item)
        future.add_done_callback(on_finished)
    except Exception:
        with condition:
            active.pop(item.task_id, None)
        task_lifecycle.mark_scheduler_failed(item.task_id)
        condition.notify_all()
```

### 11.3 完成回调

```python
def on_finished(future):
    with condition:
        active.pop(task_id, None)
        condition.notify_all()
```

任务失败也必须释放活动槽位。

### 11.4 停止

`drain=False`：

- 不接新任务；
- 不启动 queued 中的任务；
- 已运行任务按现有流程结束；
- queued 保留持久化状态，供下次启动恢复。

`drain=True`：

- 只用于测试或受控关闭；
- 等待当前任务结束；
- 不自动启动全部历史队列。

## 十二、与 Web 入口的接入

### 12.1 替换直接启动线程

当前：

```python
app._launch_processing()
  -> threading.Thread(...).start()
```

目标：

```python
app._enqueue_processing()
  -> scheduler.submit(ScheduledTask(...))
```

上传接口仍在任务创建成功后返回 `201` 和 task id，不等待处理完成。

### 12.2 活跃任务集合

调度器成为 `ACTIVE_TASKS` 的唯一写入者：

- dispatcher 在准入时加入；
- future done callback 在 `finally` 语义下移除；
- 删除保护从 scheduler 读取 active 快照。

`run_task()` 不再直接修改 active task 集合，只负责一次任务运行和错误收尾。不得保留两个
独立的活动任务集合。

### 12.3 删除和关闭

- queued 任务允许删除：
  - 先从 scheduler 队列移除；
  - 再删除任务 JSON、索引和缓存。
- active 任务删除继续被拒绝。
- `set_closed` 对 `queued` 和 `processing` 都拒绝关闭。
- 删除 queued 任务失败时恢复队列项，避免“文件已删、队列仍跑”。

### 12.4 重跑和重新提取

- `create_rerun()` 创建后统一调用 `scheduler.submit()`；
- 重新提取同样进入队列；
- 首版不自动插队；
- 原任务仍运行时允许创建新任务，但新任务处于 queued。

## 十三、服务重启恢复

### 13.1 启动扫描

Web 组合根启动调度器后扫描：

```text
task.status == queued
task.status == processing 且 scheduler.active 为空
```

### 13.2 恢复规则

- `queued`：重新入队。
- 多个 queued 任务按 `created` 升序恢复，时间相同则按 task id 稳定排序；
- `processing` 且本进程没有活动任务：视为上次异常中断。
  - task 改为 `queued`；
  - source 为 `processing/queued` 的项改为 `queued`；
  - source 已 `done` 的项不重跑；
  - progress 改为“等待恢复处理”；
  - 原日志目录保留。
- 已完成和部分完成任务不复用为 queued。

### 13.3 幂等

恢复扫描必须按 task id 去重。重复调用 `scheduler.start()` 不得产生重复队列项。

## 十四、UI、API 与诊断

### 14.1 Task 状态展示

`queued`：

```text
等待处理
前方 2 个任务
原因：可用内存不足
```

`processing`：

```text
处理中
OCR 批次 4/8
```

`partial`：

```text
部分文件未完成
```

### 14.2 轮询

前端当前只在 `processing` 时轮询。需要改成：

```python
if view.status in {"queued", "processing"}:
    schedule_next_poll()
```

否则排队任务状态不会自动刷新。

### 14.3 API

新增本地只读接口：

```text
GET /api/scheduler
```

响应示例：

```json
{
  "running": true,
  "activeTaskCount": 1,
  "queuedTaskCount": 4,
  "maxActiveTasks": 1,
  "maxGlobalOcrProcesses": 2,
  "activeOcrProcesses": 2,
  "waitingOcrProcesses": 0,
  "availableMemoryBytes": 2415919104,
  "admissionState": "READY",
  "admissionReason": ""
}
```

接口不返回磁盘绝对路径、PDF 文本或金额。

### 14.4 诊断

每个任务至少记录：

- `queue_position`
- `queue_wait_seconds`
- `admission_reason`
- `active_task_count_at_admission`
- `ocr_budget_wait_seconds`
- `ocr_timeout_count`
- `ocr_retry_count`
- `global_cooldown_wait_seconds`

## 十五、配置文件

建议新增：

```text
config/processing_scheduler.json
```

完整示例：

```json
{
  "enabled": true,
  "max_active_tasks": 1,
  "max_global_ocr_processes": 2,
  "max_waiting_tasks": 100,
  "queue_policy": "fifo",
  "sample_interval_seconds": 2,
  "resource_gate": {
    "enabled": true,
    "hard_min_available_memory_bytes": 268435456,
    "additional_task_memory_reserve_ratio": 0.12,
    "max_load_per_cpu": 0.85,
    "unknown_resource_policy": "conservative"
  },
  "ocr_backoff": {
    "timeout_retry_attempts": 1,
    "timeout_backoff_seconds": [15, 60],
    "small_batch_max_targets": 2,
    "global_timeout_threshold": 2,
    "global_cooldown_seconds": 30
  }
}
```

配置校验：

- `max_active_tasks >= 1`
- `max_global_ocr_processes >= 1`
- `max_waiting_tasks >= 1`
- 比例范围 `0..1`
- 冷却秒数非负
- 配置非法时拒绝启动并给出明确错误，不静默回退

## 十六、日志事件

新增有界事件：

```text
scheduler.started
scheduler.stopped
scheduler.task_queued
scheduler.task_admitted
scheduler.admission_waiting
scheduler.resource_snapshot
scheduler.task_finished
ocr.budget_wait_started
ocr.budget_acquired
ocr.budget_released
ocr.timeout
ocr.retry_scheduled
ocr.global_cooldown_started
ocr.global_cooldown_finished
```

要求：

- 资源状态变化时记录，不按每个轮询周期刷屏；
- 队列位置变化可以只在提交、准入、取消时记录；
- 事件字段进入 `safe_data()` 白名单；
- 不记录正文、金额、绝对路径和 OCR 文本。

## 十七、文件级修改清单

### 17.1 新增

```text
application/processing_scheduler.py
audit_core/extraction/tesseract_budget.py
audit_core/extraction/tesseract_runner.py
config/processing_scheduler.json
tests/test_processing_scheduler.py
tests/test_tesseract_budget.py
tests/test_scheduler_recovery.py
tests/test_queued_task_views.py
```

### 17.2 修改

```text
app.py
application/bootstrap.py
application/task_service.py
application/task_runner.py
application/processing_service.py
application/processing/extraction_stage.py
application/processing/note_stage.py
application/query_service.py
application/view_snapshot.py
application/diagnostic_service.py
application/task_logging.py
audit_core/extraction/document.py
audit_core/extraction/ocr_executor.py
audit_core/extraction/preparation.py
audit_core/extraction/note_refinement.py
observability/resource.py
observability/contracts.py
presentation/view_models.py
web/main.js
web/renderers/task_list.js
```

不修改：

- `audit_core/organizer/verification/**` 的 L1/L2/L3 语义；
- REL/MOV 规则；
- OCR 阈值和融合算法；
- canonical envelope 和导出格式。

## 十八、测试设计

### 18.1 Scheduler 单元测试

使用 fake clock、fake resource sampler 和 fake runner：

1. `max_active_tasks=1` 时，提交 5 个任务只启动第一个；
2. 第一个完成后自动启动第二个；
3. 队列位置按 FIFO 更新；
4. 相同 task id 重复提交不产生重复项；
5. 内存低时队首不启动；
6. 内存恢复后同一个队首继续启动；
7. CPU 高时不启动；
8. 资源未知时使用 conservative 策略；
9. active 任务抛异常后仍释放槽位；
10. queued 任务取消后不再启动；
11. active 任务 cancel 请求不会偷偷删除任务结果；
12. 调度器 stop 后不再启动新任务。

### 18.2 OCR 预算测试

1. 全局预算为 2 时，第 3 个进程等待；
2. 释放一个预算后等待队列按 FIFO 获得；
3. 等待预算的时间不计入 180 秒超时；
4. 取消等待的进程不启动 subprocess；
5. subprocess 超时、异常、返回码非零都会释放预算；
6. 两个任务共享同一个预算实例；
7. 预算状态快照的 active/waiting 数一致。

### 18.3 集成测试

1. 一次上传 5 个 PDF，任务状态为 1 个 processing、4 个 queued；
2. Tesseract 全局同时运行数不超过 2；
3. 第一个任务结束后第二个自动启动；
4. 同 SHA 文件单任务和多文件排队产生相同 fact/check/canonical 指纹；
5. 多文件排队时不再出现 `timed out after 180.0 seconds`；
6. 同 SHA 文件总耗时不超过串行基线的约定阈值；
7. 任务 JSON、索引、view cache 的 status 一致。

### 18.4 重启与 UI 测试

1. 服务重启后 queued 任务恢复排队；
2. 中断的 processing 任务转回 queued；
3. 已完成源文件不重复处理；
4. queued 页面每 2 秒轮询；
5. UI 显示排队位置和资源等待原因；
6. 删除 queued 任务后队列位置更新；
7. 删除失败时队列项恢复；
8. `/api/scheduler` 不泄露敏感信息。

### 18.5 真实验收

使用本次 5 个同 SHA 文件：

```text
中国太保 2025
中国太平 2025
中国人寿 2025
中国人寿 2024
中国人保 2025
```

必须记录：

- 每个任务的 queued 等待秒数；
- active task 最大值；
- Tesseract 最大值；
- OCR timeout/retry 数；
- 每阶段耗时；
- 同 SHA 的 fact/check/amount cell/canonical 指纹；
- 内存最低值；
- 最终任务状态。

## 十九、实施顺序

### 阶段 1：冻结基线

- 固化太平同 SHA 串行基线；
- 记录 `source_total_seconds=276.02s`、OCR `113.53s`；
- 增加 fixture，禁止后续无意改变产物。

### 阶段 2：全局 Tesseract 预算

- 新增 `TesseractProcessBudget`；
- 抽出统一 `tesseract_runner`；
- 接入 `_ocr_page`、`ocr_executor` 和 note refinement；
- 先用高容量预算验证行为不变。

### 阶段 3：任务调度器

- 新增 `ProcessingScheduler`；
- Web 创建任务默认 queued；
- 替换直接线程启动；
- 接入 active task 和 delete/close 保护。

### 阶段 4：资源准入

- 扩展资源采样；
- 接入内存、CPU 和未知资源策略；
- 增加资源状态和等待原因。

### 阶段 5：超时退避

- 区分预算等待超时和进程执行超时；
- 接入小 batch 重试和全局 cooldown；
- 完成超时诊断。

### 阶段 6：UI 和恢复

- queued 轮询和队列位置；
- `/api/scheduler`；
- 服务重启恢复；
- 更新诊断和日志白名单。

### 阶段 7：真实文件验收

- 跑单任务基线；
- 跑 5 文件全局队列；
- 比较产物和 canonical 指纹；
- 记录耗时、内存、Tesseract 和超时。

## 二十、验收标准

### 20.1 并发

- `active tasks <= max_active_tasks`
- `global tesseract processes <= max_global_ocr_processes`
- 5 文件上传时只有一个任务处于 processing（默认配置）
- 无无界线程、无无界 Futures、无忙轮询

### 20.2 结果

- 同 SHA 文件 amount cell、fact、check、coverage 和 canonical 指纹一致
- queued 只影响等待时间，不影响 OCR 融合结果
- `facts=0` 与 `checks=0` 警告语义正确
- 太平基线文件单任务 `source_total_seconds` 不超过 `276.02s * 2`，排队等待时间不计入该指标

### 20.3 稳定性

- 正常验收无 `timed out after 180.0 seconds`
- 超时后预算一定释放
- 任务异常后 active 槽位一定释放
- 调度器 stop 不遗留活动线程
- 服务重启无永久 processing 孤儿

### 20.4 可观测性

- UI 可看到 queued、排队位置、等待原因和 OCR 批次
- 诊断可看到预算等待、OCR 超时、重试和 cooldown
- 日志量有界，不按每个 OCR word 记录

### 20.5 可维护性

- `ProcessingCoordinator` 不读取 scheduler 内部状态
- scheduler 不包含 OCR 规则
- 预算对象是单例并显式注入
- 不新增散布的 `if achieve`
- 不根据公司、年份、文件名或内存猜业务优先级

## 二十一、回滚和兼容

- `processing_scheduler.enabled=false` 时回到现有直接启动路径；
- 回滚后 queued 任务需要一次性恢复脚本或启动迁移；
- 高容量 OCR 预算不改变识别结果，可单独回滚；
- 新字段全部向后兼容；
- 回滚不删除任务、日志、结果和人工复核；
- achieve/legacy 的业务检查语义不受调度器影响。

## 二十二、开发入口

开发 agent 开始实现时按以下顺序阅读：

1. `docs/架构更新/A2-achieve-处理中65卡住问题定位报告.md`
2. `docs/架构更新/A2-achieve-处理中65卡住修复方案.md`
3. 本文档
4. `application/processing_scheduler.py`（待新增）
5. `audit_core/extraction/tesseract_budget.py`（待新增）
6. `audit_core/extraction/tesseract_runner.py`（待新增）

任何实现都不得绕过全局 OCR 预算，也不得把排队逻辑写回 `ProcessingCoordinator`。
