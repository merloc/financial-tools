# A2 achieve：处理中 65% 卡住问题定位报告

- 报告日期：2026-12-14
- 对应分支：`achieve`
- 涉及任务：`产出/annual_check_data/tasks/` 下 5 个现场任务
- 报告性质：只做现场定位与原因判断，不修改业务代码
- 结论级别：已定位到具体进度冻结链路；`L1/L2/L3` 数据核对不是原因

## 一、结论摘要

UI 中看到的 `65%` 不是前端轮询失效，也不是 `A2` 方案中的 `L1/L2/L3` 只做数据核对导致。

实际原因是：

1. PDF 首轮逐页读取使用 `5 + int(60 * done / total)` 计算进度，页读完时最大值固定为 `65%`。
2. `prepare_document()` 在逐页读取完成后，还要继续执行目录识别、页面覆盖率分析、OCR 规划、OCR 执行、OCR 后复分析和最多两轮 OCR 跟进。
3. 这些后续 OCR 子阶段当前没有向任务进度写入任何中间百分比或子阶段标签，所以任务 JSON 一直保留 `65% / document_extraction / 解析 PDF 页 N/N`。
4. 后台并未停止。现场仍有 `python app.py` 和多个 Tesseract 子进程运行，资源采样日志也持续写入。
5. 当前任务尚未进入通用主表提取、附注事实生产或分析阶段，因此不可能由 `L1/L2/L3` 核对逻辑导致页面停在 `65%`。
6. 当前运行进程的有效执行档位实际为 `legacy`。分支名为 `achieve`，但 `config/execution_profile.json` 仍是 `{"profile":"legacy"}`，进程也没有设置 `AUDIT_EXECUTION_PROFILE=achieve`。

因此，这是一个“真实长耗时 OCR 工作没有可观察进度”的问题，叠加了“一次上传多个大 PDF 并发争抢 CPU/内存”的运行问题，而不是当前版本 UI 主线断开或 achieve 层级核对阻塞。

## 二、现场证据

### 2.1 任务进度快照

现场 5 个任务均为 `processing / reconciliation`，文件状态均停在 `document_extraction`：

| 任务 ID | 文件 | 最后进度 | 最后更新时间 |
| --- | --- | --- | --- |
| `2dd490fb2e2c4f4c9b8e8b92656869a1` | 中国太保 2025 年报 | `61%`，`解析 PDF 页 290/310` | 10:17:43 |
| `5d271e2006414b3d8c1fe663711ad8c7` | 中国太平 2025 年报 | `65%`，`解析 PDF 页 373/373` | 10:10:20 |
| `91c215612fb4424789ac2578bed5ae2d` | 中国人寿 2025 年报 | `64%`，`解析 PDF 页 227/228` | 10:10:40 |
| `f2f0b85b0dc0444f82c885d1ce1f1494` | 中国人寿 2024 年报 | `64%`，`解析 PDF 页 255/256` | 10:11:00 |
| `f4ae741daade43b8a7ae54d295666a0c` | 中国人保 2025 年报 | `65%`，`解析 PDF 页 278/278` | 10:13:14 |

`61/64/65` 都落在首轮页读取的 `5%..65%` 区间内。`65%` 是该公式的上限，不代表后续流程已经完成。

后续复核时，中国太平任务 `5d271e2006414b3d8c1fe663711ad8c7` 在 10:48:38 将标签从
`解析 PDF 页 373/373` 更新为 `文档解析完成`，但百分比仍是 `65%`，阶段仍是
`document_extraction`。这说明任务 JSON 的进度写入和 UI 读取链路正常；从首轮页读取
完成到 `prepare_document()` 整个返回之间约 38 分钟，后台仍在执行 OCR，但期间没有
独立的 OCR 子阶段进度可显示。

继续复核到 10:51:04，该任务已更新为 `100% / done / 解析完成`。这证明任务没有永久
死锁，而是 OCR 长阶段缺少中间进度，随后又完成了通用抽取和分析流程。

### 2.2 日志仍处于文档抽取阶段

每个任务的结构化日志只有：

```text
run.started
processing.file_started
stage.started(preparing)
stage.finished(preparing)
stage.started(document_extraction)
```

之后持续出现 `resource.sample`，但没有：

- `document_extraction` 子阶段事件；
- OCR 批次开始、完成或失败事件；
- `generic_extraction` 阶段开始事件；
- `analysis` 或 `L1/L2/L3` 分析事件；
- 错误事件。

这说明应用线程仍存活、资源采样线程仍工作，但文档准备阶段内部缺少可观察性。

### 2.3 后台 OCR 仍在运行

现场检查时 `python app.py` 持续运行，且存在多个 Tesseract 子进程，命令为：

```text
tesseract stdin stdout --tessdata-dir .../产出/tesseract-runtime/tessdata
  -l chi_sim+eng 或 chi_tra+eng
  --psm 6 --dpi 200 tsv
```

因此页面不是“后台任务已结束但 UI 没刷新”。后台仍处于耗时处理中，只是没有把内部进展转换为用户可见进度。

## 三、代码链路定位

### 3.1 65% 的来源

`application/processing/coordinator.py` 中的页级回调为：

```python
def document_progress(done, total):
    total = max(1, int(total or 0))
    percent = 5 + int(60 * min(done, total) / total)
    update_progress(
        percent, "document_extraction",
        f"解析 PDF 页 {done}/{total}",
    )
```

当 `done == total` 时：

```text
5 + 60 * 1 = 65
```

所以 `65%` 是首轮页读取完成值，不是流程卡在固定代码行。

### 3.2 65% 之后仍有很多工作

`audit_core/extraction/preparation.py` 的 `prepare_document()` 在 `extract_fn(...)` 完成后继续执行：

1. PDF 目录页准备；
2. 候选区域识别；
3. 页面覆盖率分析；
4. 页面几何构建；
5. OCR 图规划；
6. 首轮 OCR 执行；
7. OCR 后目录、区域和覆盖率复分析；
8. 最多两轮 OCR follow-up；
9. 合并 OCR 计划；
10. 质量报告和页面几何结果组装。

`progress_callback` 只在文档逐页读取时被调用，上述 OCR 阶段没有回调到 `ProcessingCoordinator`。

### 3.3 OCR 执行器没有进度出口

`audit_core/extraction/ocr_executor.py` 的 `execute_ocr_graph()` 会运行多个 Tesseract 批次，并在结束时生成：

```python
graph["execution"] = {
    "batch_count": ...,
    "process_starts": ...,
    "duration_seconds": ...,
    "target_count": ...,
    "executed_count": ...,
    "failed_count": ...,
}
```

这些数据只在 OCR 全部结束后写入抽取结果，期间没有 `completed_batches / total_batches` 或 `completed_targets / total_targets` 进度事件。

### 3.4 UI 轮询和进度投影正常

前端 `web/main.js` 在任务状态为 `processing` 时每 2 秒重新加载任务视图，并将 `source.progress.percent` 渲染为百分比。

后端 `application/query_service.py` 会保留任务文件和视图中的 `progress` 字段，并将其限制在 `0..100`。

因此现有 UI 已正确显示后端保存的值；问题在于后端保存值长时间没有更新。

### 3.5 当前未进入 L1/L2/L3

处理顺序为：

```text
页读取
  -> 目录/覆盖率/OCR 规划
  -> OCR 执行与复分析
  -> 通用主表事实提取
  -> 附注事实生产
  -> 分析
       -> L1 主表内部核对
       -> L2 主表到附注核对
       -> L3 附注内部核对
```

现场日志没有任何 `generic_extraction`、`note_facts` 或 `analysis` 事件，说明任务尚未进入 L1/L2/L3。

### 3.6 当前有效档位不是 achieve

`audit_core/organizer/verification/strategy.py` 优先读取 `AUDIT_EXECUTION_PROFILE`，否则读取：

```text
config/execution_profile.json
```

现场值：

```json
{"profile": "legacy"}
```

运行进程环境中也没有 `AUDIT_EXECUTION_PROFILE`。

这说明当前是 `achieve` 分支代码，但 Web 任务的实际分析档位仍是 `legacy`。即使档位改为 `achieve`，影响范围也只在分析阶段的检查 Producer 装配，不会改变页读取和 OCR 阶段。

## 四、并发与资源因素

`app.py` 当前对每个上传文件直接启动独立后台线程：

```python
threading.Thread(target=_run_processing, args=(task_id, terminology), daemon=True).start()
```

现场一次提交了 5 个大 PDF，每个约 4 MB 到 13 MB、228 页到 373 页。5 个任务可以同时进入抽取和 OCR，而不是按全局队列顺序运行。

抽取策略当前允许单个 OCR 图最多使用 2 个 worker、2 个在途批次：

```json
{
  "max_workers": 2,
  "max_inflight_batches": 2
}
```

虽然单任务内部有界，但多个任务叠加时仍会形成明显的 CPU 和内存竞争。现场资源日志中：

- 常驻 Tesseract 数量在多个采样点达到 6 到 7；
- 可用内存一度只有约 400 MB 到 600 MB；
- `python app.py` 常驻内存约 1.4 GB；
- 单个任务最后进度更新时间已超过 30 分钟。

这会显著拉长 OCR 阶段，但它是第二个原因。即使只上传一个文件，65% 之后没有 OCR 子阶段进度也会让用户看起来像“卡住”。

## 五、排除项

| 假设 | 判定 | 依据 |
| --- | --- | --- |
| 前端没有轮询 | 排除 | `processing` 状态下每 2 秒重新加载任务视图 |
| 后端视图丢失 progress | 排除 | 任务 JSON 和 `/view` 投影中均存在 progress |
| 后台任务已结束但状态未更新 | 排除 | 应用和 Tesseract 进程仍运行，没有 `run.finished` |
| 65% 是 L1/L2/L3 核对卡住 | 排除 | 尚未进入 generic extraction、note facts 或 analysis |
| achieve 模式只做 L1/L2/L3 导致阻塞 | 排除 | 当前有效档位为 legacy，且该档位只影响分析阶段 |
| OCR 进程异常退出 | 未发现 | 没有 errors.jsonl 记录，资源采样持续看到 Tesseract |
| OCR 最终是否仍能完成 | 尚未证明 | 没有 OCR 目标总数和完成数，无法从 UI 判断剩余量 |
| 多任务并发是否加剧等待 | 已确认 | 5 个任务同时处理，存在 6 到 7 个 Tesseract 进程和低可用内存 |

## 六、问题定义

本次应修复的不是“UI 没接好”这一笼统问题，而是三个具体缺陷：

1. **进度契约缺陷**：文档准备阶段把页读取完成值 `65%` 当成整个文档抽取前的稳定用户进度，但 OCR 仍在继续。
2. **可观测性缺陷**：OCR 规划和执行没有子阶段、批次完成数、目标完成数或心跳标签，诊断只能看到资源采样。
3. **任务调度缺陷**：Web 入口允许所有上传文件立即并发运行，缺少全局处理队列和资源上限，多个大文件会放大等待时间。

## 七、建议的修复优先级

1. 先补文档准备和 OCR 子阶段进度，消除 65% 长时间不动的表象。
2. 再补 OCR 批次完成数和子阶段日志，确保可以从任务日志判断剩余工作。
3. 增加全局任务并发控制，避免多个大 PDF 同时进入 OCR。
4. 最后补 L1/L2/L3 分析阶段进度，避免后续在分析阶段出现新的长时间停留。

详细实施边界见：

```text
docs/架构更新/A2-achieve-处理中65卡住修复方案.md
```
