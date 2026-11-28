# 阶段 2：统一结果模型与 GUI 分层方案

更新时间：2026-11-28
上级方案：[通用提取器分层改造总方案](通用提取器分层改造总方案.md)

## 1. 目标

把数字核对、合理性分析、人工复核和覆盖状态统一成稳定结果模型，并让 GUI、API、Excel 成为同一组织结果的最终消费者。

当前问题：

- `app.py` 同时承担 HTTP、任务、处理、结果组装、筛选、复核和 Excel；
- `web/app.js` 与 `web/app_ext.js` 通过 monkey patch 覆盖 `render`、`renderRows`、`detail`；
- GUI 直接读取 `file.results` 和 `file.catalog` 内部字典；
- Excel 和 API 各自从结果字典取值；
- 复核直接修改结果记录，领域状态和展示状态混在一起。

## 1.1 实施位置：阶段 2A 先行

阶段 2 分为两个子阶段：

```text
阶段 2A：统一输出接口 + ViewModel 契约 + 旧输出端改造
阶段 1：DataOrganizer 实现同一个输出接口
阶段 2B：生产切换到 DataOrganizer，GUI 完成最终分层
阶段 3：通用提取器完善
```

因此“先做阶段 2”准确说是：**先做阶段 2A 的统一输出接口和最终消费者契约，不是先完成全部前端改造。**

阶段 2A 是后续所有工作的接口基线。完成以后：

- 旧发行人 pipeline 的输出端必须返回 `UnifiedResultEnvelope`；
- DataOrganizer 将来也返回 `UnifiedResultEnvelope`；
- GUI、API、Excel 不感知生产者是谁；
- 后续替换生产者时不需要再修改 GUI。

## 1.2 统一生产者接口

新增：

```text
audit_core/contracts/results.py
```

定义：

```python
class ResultProducer(Protocol):
    def produce(self, context: ProcessingContext) -> UnifiedResultEnvelope:
        ...
```

`UnifiedResultEnvelope` 至少包含：

```text
schema_version
source
catalog
facts
checks
coverage
diagnostics
reviews
metadata
```

统一接口要求：

- 数字核对、合理性分析、附注核对、覆盖状态统一在 `checks` 中；
- 事实统一在 `facts` 中；
- 复核统一在 `reviews` 中；
- 生产者的输出不再使用 `list[dict]` 作为公共契约；
- GUI 不读取 producer 私有结构。

### 1.3 已有发行人输出端改造

已有发行人 pipeline 的输出端必须全面改造，不能继续由 `app.py` 直接拼接 `main_results + note_results`。

迁移期新增：

```text
migration/legacy_result_adapter.py
```

职责：

- 接收 `analysis_engine.analyze`、`report_adapters.analyze`、`note_reconciliation.analyze` 当前的输出；
- 完整转换为 `UnifiedResultEnvelope`；
- 保留原始证据、候选、复核和覆盖信息；
- 不改变计算逻辑；
- 不作为长期生产路线。

迁移约束：

- 旧分析器只能通过该适配器输出；
- 适配器不能按公司名分支；
- GUI、API、Excel 不得识别旧结果格式；
- 阶段 2A 通过后，旧适配器仅用于基线比较和迁移验证，最终退出生产链。

#### 1.3.1 现有输出端必须逐项清点

阶段 2A 不能只新增一个适配器，而要把所有“负责产生或拼装最终结果”的代码改成同一接口。至少包括：

| 现有输出端 | 当前输出 | 2A 改造要求 |
| --- | --- | --- |
| `analysis_engine.analyze()` | `(catalog, results)` | 经统一适配器转换为 `UnifiedResultEnvelope` |
| `report_adapters.analyze()` | `(catalog, results)` | 经统一适配器转换为 `UnifiedResultEnvelope` |
| `note_reconciliation.analyze()` | `(note_catalog, note_results)` | 追加到同一 envelope 的 catalog/checks/coverage，不产生独立结果形状 |
| `app.attach_reconciliation_result()` | 写入旧 `reconciliation_result` 字典 | envelope 内部生成，展示层只读取序列化后的 ViewModel |
| `app.process()` 中的结果拼接 | `source["catalog"]`、`source["results"]` | 移出 `app.py`；由 producer/application service 组装统一结果 |
| `app.export()` | 直接读取旧结果字典生成 Excel | 改由 `presentation.excel_export` 从 ViewModel 生成 |
| `web/app.js`、`web/app_ext.js` | 直接读取 `file.results`、`file.catalog` | 只读取 `/view` 接口或统一 `TaskView`，不再读取旧结果字段 |
| 复核接口和页面逻辑 | 直接修改 `result["review"]` | 只写 `ReviewDecision`，再通过 ViewModel 反映复核状态 |

迁移期允许 `app.py` 写出一层旧字段兼容投影，供尚未切换的旧页面读取；但：

- 兼容投影只能由统一结果生成，不能反向作为业务输入；
- 新 API、Excel 和前端新模块不得读取兼容投影；
- 阶段 2B 完成时删除生产链中的兼容投影；
- 任何新功能不得继续向 `results: list[dict]` 增加字段。

### 1.4 阶段 2A 执行顺序

为保证工具始终可打开，阶段 2A 按以下顺序提交，每一步都可独立回退：

0. **先冻结基线**：用当前已知发行人路线生成中国人寿 2024/2025 的以下快照，
   后续不得用改造后的输出反过来定义“正确”：
   - 输入文件 SHA-256、规则/术语配置版本和 SHA-256；
   - 旧的 `catalog`、`results`、`reconciliation_result`；
   - GUI 可见结果：列表行、行顺序、编号、筛选结果、详情字段；
   - 14 张工作表的表头、数据行、行顺序、检查 ID、结论和证据；
1. 先在 `overview.md` 的“目标态（实施中）”章节记录新文件、依赖方向和兼容壳；
2. 新增 `audit_core/contracts/results.py`，只增加契约、不改变生产调用链；
3. 新增 `migration/legacy_result_adapter.py`，把旧 `catalog/results/reconciliation_result` 完整转换为 envelope；
4. 新增 `application/query_service.py` 和 `presentation/view_models.py`，从 envelope 生成 ViewModel；
5. 新增 `/api/tasks/{id}/view`，旧 `GET /api/tasks/{id}` 保留兼容；
6. API 和 Excel 改为从 ViewModel 取值，GUI 先增加 ViewModel 读取入口；
7. GUI 页面、筛选、详情和复核全部切到 ViewModel 后，禁止继续读取 `file.results`；
8. 运行启动、旧接口兼容、ViewModel 契约和工作簿导出回归；
9. 将 `overview.md` 中的“目标态（实施中）”改为实际架构，并记录兼容投影仅用于迁移。

验收时必须能证明：

```text
旧发行人 producer -> migration adapter -> UnifiedResultEnvelope -> ViewModel -> GUI/API/Excel
```

该箭头中的任何一层都不能按公司名分支，GUI 也不能知道结果来自“已知发行人”还是“通用提取器”。

## 2. 领域模型

新增统一结果模型：

```text
CheckResult
  key
  kind
  source_id
  source_name
  category
  scope
  period
  title
  description
  formula
  calculated
  disclosed
  difference
  conclusion
  severity
  confidence
  evidence
  coverage
  review
```

`kind` 固定为：

```text
numeric_reconciliation
reasonableness
note_reconciliation
coverage
```

复核单独建模：

```text
ReviewDecision
  result_key
  decision
  reason
  reviewer
  time
  candidate_id
  before
  after
```

复核决定不能直接覆盖原始 `conclusion` 和证据；应作为独立状态附加到结果视图。

## 3. 统一 ViewModel

新增 `presentation/view_models.py`：

```text
TaskView
SourceView
ResultListView
ResultItemView
DetailView
CoverageView
ReviewView
```

GUI 只消费这些字段，不访问提取器或组织器内部对象。

统一结果项建议字段：

```json
{
  "key": "source:BS01-合并2024",
  "kind": "numeric_reconciliation",
  "section": "reconciliation",
  "number": 1,
  "source": {"id": "...", "name": "..."},
  "category": "资产负债表",
  "scopePeriod": "合并 2024",
  "title": "资产总计 = 负债合计 + 股东权益合计",
  "conclusion": "一致",
  "reviewStatus": "待复核",
  "values": {
    "calculated": "2000",
    "disclosed": "2000",
    "difference": "0"
  },
  "evidenceCount": 3,
  "hasCandidates": false
}
```

## 4. 后端分层

### 4.1 application 服务

新增：

```text
application/task_service.py
application/processing_service.py
application/query_service.py
application/review_service.py
```

职责：

- task_service：任务创建、读取、关闭、清理；
- processing_service：调用预处理、通用提取、组织、复核恢复；
- query_service：筛选、排序、分页和视图模型生成；
- review_service：复核校验、候选选择、状态保存。

### 4.2 presentation 层

新增：

```text
presentation/api_serializer.py
presentation/excel_export.py
presentation/json_export.py
presentation/view_models.py
```

职责：

- API 序列化；
- Excel 组装；
- 统一空值、状态、金额和证据格式；
- 不重新解析 PDF；
- 不重新执行规则；
- 不导入旧分析器。

### 4.3 app.py

`app.py` 最终只负责：

- 启动；
- 端口回退；
- 路由注册；
- 静态文件；
- 依赖装配。

业务逻辑不得继续新增到 `app.py`。

## 5. API 设计

新增稳定视图接口：

```text
GET /api/tasks/{id}/view
GET /api/tasks/{id}/view/results?section=&status=&category=&q=
GET /api/tasks/{id}/view/results/{key}
GET /api/tasks/{id}/view/coverage
```

迁移期保留旧接口：

- `GET /api/tasks/{id}`；
- `GET /api/tasks/{id}/extractions`；
- `GET /api/tasks/{id}/pending`；
- 现有复核接口。

旧接口返回兼容数据，新接口返回稳定 ViewModel。前端逐步切换到新接口。

## 6. 前端分层

拆分当前 `app.js` 和 `app_ext.js`：

```text
web/api_client.js
web/task_store.js
web/selectors.js
web/renderers/task_list.js
web/renderers/result_table.js
web/renderers/detail_panel.js
web/renderers/review_form.js
web/renderers/extraction_view.js
web/main.js
```

原则：

- 删除 monkey patch；
- 页面模式通过显式路由/状态选择；
- 数据请求、状态管理、选择器和渲染分离；
- 结果列表只读 ViewModel；
- 详情只读 DetailView；
- 复核表单只提交 ReviewDecision；
- 数字核对和合理性分析共用同一结果列表渲染器，只是列定义不同；
- 覆盖状态单独渲染，不混入业务检查项。

## 7. 复核层

### 7.1 ReviewDecision

复核动作：

- 选择候选；
- 选择结论；
- 填写原因和复核人；
- 保存时间。

服务端校验：

- 未绑定金额不能直接标为一致/不一致；
- 候选必须属于当前结果；
- 复核人和原因必填；
- 请求幂等。

### 7.2 状态恢复

重新处理任务时：

- 使用稳定结果 key 恢复复核；
- 不能依赖列表序号或临时 ID；
- 如果结果证据发生冲突，保留旧复核并标记 `review_stale`；
- 不得静默丢弃人工结论。

## 8. Excel 导出

`presentation/excel_export.py` 与 API 共用 ViewModel。

要求：

- `数字核对`、`合理性分析`、`解析诊断`、`候选金额`、`来源定位` 从同一结果源生成；
- 工作簿字段与 GUI 一致；
- 导出不读取前端状态；
- 动态时间和任务 ID 只出现在使用说明；
- 迁移初期保持现有工作表名称和列顺序。

## 9. 测试

### 9.1 契约测试

- ViewModel 必填字段；
- kind 与 section 映射；
- 金额字符串和空值；
- 复核状态；
- 证据列表；
- 覆盖状态。

### 9.2 API 测试

- 旧接口兼容；
- 新 `/view` 接口；
- 筛选、排序和编号稳定；
- 详情读取；
- 复核保存；
- 候选校验；
- 历史任务恢复。

### 9.3 GUI 启动与可见结果回归测试

启动门槛：

- `python app.py --port 0`；
- `/api/health` 返回 ready；
- 首页 HTML 可读；
- 静态 JS/CSS 可加载；
- 前端初始化不因缺少旧字段报错。

可见结果门槛：

- 同一文件、同一配置、同一任务参数下，改造前后的结果条数一致；
- 数字核对、合理性分析和附注结果的列表行数与顺序一致；
- 检查编号、类别、口径期间、结论和金额列一致；
- 点击同一结果后，详情中的公式、计算值、披露值、差异、证据页和证据文本一致；
- 筛选、搜索、来源选择和批量导出结果一致；
- 已有人工复核记录仍能在对应结果上显示；
- 改造前后快照只允许任务 ID、服务器时间、运行耗时和文件临时路径不同。

阶段 2A 不切换提取/分析 producer，因此任何检查项数量变化、结论变化、
证据丢失或结果顺序变化都应视为失败，而不是“新版本差异”。

### 9.4 Excel 一致性测试

- 同一组织结果生成 API ViewModel 和 Excel；
- 数字核对行与 ViewModel 一致；
- 合理性分析行与 ViewModel 一致；
- 复核决定导出一致；
- 阶段 2A 改造后的已知发行人输出，经统一适配器、ViewModel 和 Excel 导出后，仍与改造前冻结快照语义一致；
- 2024/2025 均保持 14 张工作表，工作表名、表头、行数、行顺序、检查 ID、结论和证据不丢失；
- 只忽略任务 ID、导出时间、运行时路径、二进制哈希和样式。

如果阶段 2A 的统一契约无法表达旧 Excel 的任一必需字段，先修正契约，
不得在 Excel 导出器中重新读取旧结果或重新计算。

## 10. 阶段出口

### 10.1 阶段 2A 出口

- `UnifiedResultEnvelope`、`ResultProducer`、`ViewModel` 契约冻结；
- 旧发行人输出端通过迁移适配器返回统一结果；
- GUI/API/Excel 只消费统一 ViewModel；
- 旧输出形状不再穿透到展示层；
- 中国人寿 2024/2025 经新消费者链导出的工作簿与前置冻结基线语义一致；
- 中国人寿 2024/2025 的 GUI 列表、详情和筛选结果与前置快照一致；
- 旧 `catalog`/`results` 中的任一展示或导出字段都能在统一结果中找到对应字段；
- 现有页面和导出行为可回归；
- 工具启动测试通过。

### 10.2 阶段 2B 出口

- GUI/API/Excel 都是 DataOrganizer 统一结果的消费者；
- 前端不再 patch 核心函数；
- 复核决定独立存储；
- 页面、API 和 Excel 字段一致；
- 工具正常启动并通过全量启动测试。

## 11. `overview.md` 同步要求

阶段 2A 完成后必须更新：

- 总体结论中的能力链；
- 全局处理链；
- 显式领域契约；
- 文件级依赖关系；
- `app.py` 和前端模块职责；
- 数据组织器、数字核对器、合理性分析器的边界。

阶段 2B 完成后必须更新：

- `app.py` 最终职责；
- `application/`、`presentation/` 文件清单；
- 前端拆分后的调用图；
- Excel/JSON 导出调用关系；
- 测试状态；
- “一句话调用关系总结”。

`overview.md` 更新是阶段 2A/2B 的验收项，不是事后文档工作。
