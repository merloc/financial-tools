# A2 achieve：处理中 65% 卡住问题定位报告

- 报告日期：2026-12-14
- 对应分支：`achieve`
- 涉及任务：`产出/annual_check_data/tasks/` 下 5 个现场任务
- 报告性质：只做现场定位与原因判断，不修改业务代码
- 结论级别：已定位到同文件耗时退化、OCR 超时和进度冻结链路；`L1/L2/L3` 数据核对不是原因

## 一、结论摘要

UI 中看到的 `65%` 不是前端轮询失效，也不是 `A2` 方案中的 `L1/L2/L3` 只做数据核对导致。
上一版把“缺少 OCR 子阶段进度”放在主因位置，权重不合理。补充同 SHA 文件对照后，主因
应修正为：**多个大 PDF 同时进入 OCR，触发 CPU 和内存竞争，出现 180 秒超时、重试和
显著耗时放大；固定 65% 且没有 OCR 子阶段进度，则把这种退化表现为“卡住”。**

实际原因是：

1. `git diff origin/loop..HEAD` 对 `audit_core/extraction/`、`audit_core/extractor/`、
   `application/processing/coordinator.py`、`application/processing/progress.py` 等
   OCR 和处理编排文件没有差异。这个分支没有修改 OCR 算法或页级进度公式。
2. 太平文件历史 SHA-256 与本次完全相同，都是
   `811778ea5ad75433d220500b1741eec092d9c817184309b37324604a47f7edce`。最近同逻辑
   串行基线 `20261208-r5-real-a-final2` 的 `source_total_seconds=276.02s`，本次为
   `2464.82s`，约慢 `8.93x`。
3. 本次 OCR 执行耗时 `2206.07s`，27 个目标产生 21 次 Tesseract 启动，记录 7 个失败项；
   失败原因中明确包含多个 `timed out after 180.0 seconds`。
4. Web 入口对每个上传文件立即启动处理线程。现场同时提交 5 个大 PDF，导致 5 个任务
   同时进入 OCR；当前日志中 Tesseract 同时运行数最高达到 9，而最近串行基线
   `r5-real-a-final2` 最高为 5。
5. PDF 首轮逐页读取使用 `5 + int(60 * done / total)`，页读完时固定为 `65%`。之后
   OCR 规划、执行、超时、重试和复分析没有子阶段进度，因此任务 JSON 长时间保留
   `65% / document_extraction / 解析 PDF 页 N/N`。
6. 当前任务尚未进入通用主表提取、附注事实生产或分析阶段，因此 `L1/L2/L3` 不可能导致
   页面停在 `65%`。当前实际分析档位也仍是 `legacy`。

因此，问题本质是：**OCR 代码没有改变，但这场 Web 运行把 5 个 OCR 工作并发叠加，实际
执行条件发生了重大变化，造成超时和耗时放大；当前进度模型又掩盖了 OCR 内部状态。**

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
死锁，但内部处理耗时已经从串行基线的 `276.02s` 增加到 `2464.82s`。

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

### 2.4 同 SHA 文件耗时对照

本次太平文件与 `产出/验收/20261208-r5-real-a-final2` 中的文件 SHA-256 完全相同，
页数、文件大小和抽取计数也相同，可以直接比较：

| 指标 | 串行基线 `r5-real-a-final2` | 本次 Web 运行 | 变化 |
| --- | --- | --- | --- |
| SHA-256 | `811778...f7edce` | `811778...f7edce` | 相同 |
| 页数 | 373 | 373 | 相同 |
| 文件大小 | 3,856,068 | 3,856,068 | 相同 |
| `source_total_seconds` | `276.02s` | `2464.82s` | 约 `8.93x` |
| 文档抽取耗时 | `169.69s` | `2331.60s` | 约 `13.74x` |
| OCR 执行耗时 | `113.53s` | `2206.07s` | 约 `19.43x` |
| OCR 目标/批次 | 24 个目标、7 批 | 27 个目标、8 批 | 同量级 |
| Tesseract 启动次数 | 7 | 21 | `3x` |
| OCR 失败 | `failed_count=4` | `failed_count=7` | 失败增加 |
| Tesseract 同时运行峰值 | 5 | 9 | 约 `1.8x` |
| 金额单元格/fact/check | `12308 / 0 / 0` | `12308 / 0 / 0` | 相同 |

历史批次在 `application/batch_service.py` 中按文件顺序循环执行。本次 Web 上传则在
`app._launch_processing()` 中为每个文件单独启动线程，5 个文件同时开始。OCR 算法相同，
但执行并发条件完全不同。太平文件最终产物计数保持一致，说明本次比较不是文件内容变化
造成的。

### 2.5 太平任务的状态和警告含义

太平任务 `5d271e2006414b3d8c1fe663711ad8c7` 现在是：

```text
task.status = complete
source.status = done
progress = 100 / done / 解析完成
```

用户看到的警告不是“已经完成 L1/L2/L3 并得到分析结论”，而是空结果提示。该任务当前：

- `result_envelope.facts == 0`
- `result_envelope.checks == 0`
- `catalog == []`
- `pending_count == 20274`

警告来自 `application/processing/coordinator.py`：

```python
if not extraction_mode and not envelope.checks:
    source["analysis_warning"] = (
        "已生成 AmountFact，但没有足够且唯一的同口径事实执行通用规则；"
        "未生成自动结论。"
    )
```

这条逻辑只判断 `envelope.checks` 是否为空，并没有确认是否真的生成了 `AmountFact`。
太平任务实际 `fact_count=0`，因此“已生成 AmountFact”这一句本身也不准确。准确含义是：
**任务处理完成，但没有生成可执行规则的事实或自动检查结论。**

这与当前仍停留在 `document_extraction / 65%` 的中国人保任务不是同一个任务。当前数据目录
中的 5 个 PDF 被创建为 5 个独立任务。太平在 10:51 完成时，中国人保仍在处理；继续复核
到 11:18:39，中国人保也已完成。5 个任务最终全部为 `100% / done`，但最后一个任务总共
耗时约 `4114s`。

### 2.6 完成状态存在短暂中间态

`application/processing/coordinator.py` 当前先设置：

```python
source["status"] = "done"
update_progress(100, "done", "解析完成", force=True)
```

触发一次保存，然后才生成 `analysis_warning`、写入最终 timings/diagnostics，并在循环末尾
第 138 行再次保存。此时 `task.status` 仍是 `processing`，直到第 140 行之后才改成
`complete/partial`。

太平任务从 progress 更新时间 10:50:41 到 task 最终更新时间 10:51:04 存在约 23 秒窗口；
`processing.file_finished` 发生在 10:50:52，到最终 task 更新约 12 秒。浏览器两秒轮询
有机会读到“source 已完成并有结果，但 task 仍处理中”的快照。

这能解释短暂的完成状态不一致，但不能解释 40 分钟停留在 65% 的主问题。该中间态仍应修复，
避免 UI 在结果已经生成时继续显示处理中。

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

因此现有 UI 轮询和进度条投影本身正常，长时间 `65%` 是因为后端保存值没有更新。另有一个
独立的短暂完成中间态和警告文案问题，见 2.5、2.6。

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

## 四、并发与资源主因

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

- 常驻 Tesseract 数量最高达到 9，最近串行基线最高为 5；
- 可用内存一度只有约 400 MB 到 600 MB；
- `python app.py` 常驻内存约 1.4 GB；
- 单个任务最后进度更新时间已超过 30 分钟。

OCR 批次超时值为 `180s`。CPU 竞争使原本能在超时时间内完成的批次被拖过阈值，随后单页
fallback 和 follow-up 又继续启动新的 Tesseract 进程，形成“变慢 -> 超时 -> 重试 ->
更慢”的放大链路。这解释了为什么 OCR 代码没有改动，太平文件的
`source_total_seconds` 却从 `276.02s` 退化到 `2464.82s`。

缺少子阶段进度不是耗时增加的原因，但它使用户无法看到超时、重试和批次剩余量，从而把
耗时退化表现为“卡死”。

## 五、排除项

| 假设 | 判定 | 依据 |
| --- | --- | --- |
| 前端没有轮询 | 排除 | `processing` 状态下每 2 秒重新加载任务视图 |
| 后端视图丢失 progress | 排除 | 任务 JSON 和 `/view` 投影中均存在 progress |
| 后台任务已结束但 UI 一直未更新 | 长时间场景排除 | 65% 期间应用和 Tesseract 仍运行；太平完成后 `/api/tasks/{id}/view` 返回 `complete/done/100%` |
| 65% 是 L1/L2/L3 核对卡住 | 排除 | 尚未进入 generic extraction、note facts 或 analysis |
| achieve 模式只做 L1/L2/L3 导致阻塞 | 排除 | 当前有效档位为 legacy，且该档位只影响分析阶段 |
| OCR 代码在这个分支发生改动 | 排除 | `origin/loop..HEAD` 对 OCR 和处理编排文件无差异 |
| OCR 超时和重试 | 已确认 | 多个目标记录 `timed out after 180.0 seconds` |
| 同文件结果是否明显变慢 | 已确认 | 同 SHA 的 `source_total_seconds` 从 `276.02s` 变为 `2464.82s` |
| 多任务并发是否为主因 | 已确认 | 5 个任务同时处理；Tesseract 峰值从串行基线 5 升到 9 |
| 太平警告是否代表有自动分析结论 | 排除 | `facts=0`、`checks=0`、`pending=20274` |
| 完成状态是否存在短暂中间态 | 存在 | coordinator 在最终任务状态前保存过源文件完成状态，详见修复方案 |

## 六、问题定义

本次应修复的不是“UI 没接好”这一笼统问题，而是四个具体缺陷：

1. **资源调度缺陷，主因**：Web 入口允许所有上传文件立即并发运行，多个大文件的 OCR
   worker 叠加，导致 Tesseract 批次超过 180 秒超时。
2. **OCR 韧性缺陷**：超时后没有基于当前系统负载的隔离、并发降级或可恢复重试策略，
   同一输入在并发压力下产生失败和更慢的整体耗时。
3. **可观测性缺陷**：OCR 规划和执行没有子阶段、批次完成数、目标完成数、超时和重试
   事件，诊断只能看到资源采样。
4. **完成语义缺陷**：空结果警告假定已生成 `AmountFact`，且 coordinator 在最终任务
   状态前存在短暂的源文件完成中间态。

## 七、建议的修复优先级

1. 先增加全局任务并发控制和 OCR 资源预算，恢复单文件历史耗时和结果一致性。
2. 再补 OCR 超时、重试、批次完成数和子阶段日志，确保退化可定位。
3. 修正文档准备和 OCR 的用户进度，消除固定 65% 的表象。
4. 修正空结果警告语义和完成状态原子性，避免“结果已出但任务仍处理中”的短暂错乱。
5. 最后补 L1/L2/L3 分析阶段进度，避免后续在分析阶段出现新的长时间停留。

详细实施边界见：

```text
docs/架构更新/A2-achieve-处理中65卡住修复方案.md
```
