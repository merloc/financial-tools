# WP6：组合根收口与最终验收

- 文档日期：2026-12-02
- 工作包类型：装配边界收口和发布验收
- 工作量：大
- 前置工作包：`WP5-抽取分析与质量日志.md`
- 后续工作包：无
- 总索引：`docs/勾稽关系审计工具架构更新分阶段实施方案.md`
- 总路线：`docs/勾稽关系审计工具架构更新总路线.md`

## 1. 工作包目标

完成架构更新最后两个边界：

1. Web 与批次共享唯一应用组合根，入口层只处理传输和生命周期；
2. 展示层不再依赖 application 服务实现；
3. 日志、诊断和最终报告使用同一运行事实；
4. 完成 19 文件全量架构验收和文档收口。

本工作包完成后，架构更新达到可交付终态，不再依赖后续工作包补齐。

## 2. 起点与终点

| 项目 | 起点 | 终点 |
| --- | --- | --- |
| 组合根 | Web 和批次分别装配服务 | `application/bootstrap.py` 唯一装配入口 |
| runtime factory | 拥有独立装配逻辑 | 委托统一 bootstrap，保持兼容 |
| app.py | HTTP、服务装配和部分业务操作混合 | 主要负责 HTTP、静态资源和任务生命周期适配 |
| extraction export | presentation 直接依赖 application 服务 | application 组装，presentation 只消费 DTO/记录 |
| 日志与诊断 | 批次、Web、诊断多路读取 | 同一次运行日志索引和质量快照统一 |
| 架构门禁 | 仍有展示反向依赖例外 | allowlist 清零 |
| 最终验收 | 分散在多个工作包 | 一次完整全量验收和发布报告 |

## 3. 影响范围

主要文件：

- `application/bootstrap.py`（新增唯一应用装配入口）；
- `application/runtime_factory.py`；
- `app.py`；
- `launcher.py`、`desktop.py`、`local_server.py`；
- `application/export_service.py`；
- `presentation/extraction_export.py`；
- `presentation/batch_export.py`；
- `application/diagnostic_service.py`；
- 架构测试、公共 API 测试、前端和导出测试；
- `overview.md`、总路线、阶段索引和运行排障文档。

## 4. 开发任务

### 4.1 唯一应用组合根

1. 在 `application/bootstrap.py` 创建统一运行时装配入口。
2. 统一创建：
   - 日志工厂和日志会话；
   - TaskService；
   - ProcessingCoordinator；
   - QueryService、ReviewService、ExtractionService、ExportService；
   - BatchService；
   - runtime diagnostics 和版本信息。
3. `runtime_factory` 保留兼容入口并委托 bootstrap。
4. `app.py` 不直接构造业务服务集合。
5. Web 和批次通过相同装配逻辑获得服务，差异只来自运行参数和日志输出目录。
6. 保持现有服务生命周期和资源清理。

### 4.2 入口层收口

1. Handler 只负责请求解析、响应、静态资源和任务生命周期触发。
2. 路由不做业务计算，不直接遍历 canonical 业务对象。
3. 后台线程通过 application 服务启动和记录。
4. 入口层错误统一映射为现有 API 错误格式。
5. 保持所有 URL 和响应契约。

### 4.3 展示层边界

1. `presentation/extraction_export.py` 不再导入 `ExtractionService`。
2. application 先构造导出 DTO 或记录集合，presentation 只负责序列化。
3. 审核导出继续由 application 选择 ViewModel 和数据范围。
4. 展示层不直接创建任务服务或处理服务。
5. 移除架构测试中的展示反向依赖 allowlist。

### 4.4 日志和诊断收口

1. `batch.log` 从统一日志事件生成，不再保留独立自由文本主逻辑。
2. `diagnostic_service` 使用日志索引、质量快照和 canonical envelope。
3. 保留旧诊断路径和产物的兼容读取。
4. 所有入口关闭日志时执行 flush/close。
5. 进程级故障文件与运行日志索引关联。

### 4.5 文档和架构门禁

1. 更新 `overview.md` 为最终代码事实。
2. 更新依赖图和零例外门禁。
3. 更新五个公共入口契约说明。
4. 更新运行排障说明：
   - 日志文件位置；
   - 错误查询方法；
   - OCR 和资源指标；
   - 诊断下载；
   - OOM 前证据。
5. 每个工作包完成记录汇入最终验收报告。

## 5. 最终全量验收

输入：

```text
19 个年报文件
4854 页
mode=reconciliation
profile=report
```

必须满足：

1. 19/19 done，failed_files=0；
2. 无 OOM、无退出码 137；
3. batch_summary.json/xlsx/md、file_results、audit result 和日志全部生成；
4. 事实数、检查数、绑定率、附注事实和附注链接缺口与 WP1 基线对比；
5. OCR 页数、尝试页数、接受页数和预算耗尽为 0 或与基线一致；
6. 日志包含运行、文件、阶段、异常、资源和质量事件；
7. 日志不包含完整正文；
8. 同一输入 resume 成功；
9. 五个公共入口契约测试通过；
10. Web 正常、失败、重跑和导出验收通过；
11. 架构导入门禁零例外；
12. 完成后 `git status` 仅包含预期文档或为空。

记录：

- 总耗时；
- 峰值 RSS；
- 报告和日志体积；
- 文件状态；
- 事实和检查指标；
- OCR 指标；
- 失败和警告；
- 完成记录。

## 6. 测试要求

### 6.1 单元与集成

- bootstrap 唯一装配；
- runtime factory 兼容；
- Web 与批次使用相同 service 组合；
- extraction export 不依赖 application；
- 所有入口日志关闭和文件句柄；
- 公共 API；
- 查询、复核、导出、任务管理和诊断；
- 抽取、附注、组织和同比回归；
- 前端语法；
- 架构导入。

### 6.2 故障演练

- 日志目录不可写；
- Web 任务后台异常；
- 批次单文件失败；
- 报告导出失败；
- 任务删除和重跑；
- 高内存压力；
- 进程普通异常终止。

## 7. 验收门

WP6 完成条件：

1. 唯一应用组合根成立；
2. Web 和批次不复制装配逻辑；
3. `presentation` 不依赖 application 服务实现；
4. 日志和诊断统一运行事实；
5. 全量 19 文件验收通过；
6. 所有单元、集成、架构、前端、编译和差异检查通过；
7. 文档与代码一致；
8. 每个工作包完成记录齐全；
9. 没有未关闭日志会话、文件句柄和未提交目标文件；
10. 架构更新可以正式交付。

## 8. 交付物

- 唯一 `application/bootstrap.py`；
- 收口后的 HTTP Handler 和服务装配；
- 展示层 DTO 导出边界；
- 统一日志诊断投影；
- 架构门禁零 allowlist；
- 19 文件最终验收报告；
- 更新后的 `overview.md` 和运维排障文档；
- 全部工作包完成记录。

## 9. 提交策略

建议提交：

1. `refactor: 增加统一应用组合根`；
2. `refactor: Web和批次改用统一装配`；
3. `refactor: 移除展示层对application服务的依赖`；
4. `refactor: 收口日志和诊断投影`；
5. `test: 清零架构依赖例外`；
6. `docs: 完成架构更新最终验收`。

## 10. 回滚与兼容

- runtime factory 兼容入口保留到最终验收；
- 展示 DTO 导出可保留 application 编排入口；
- 日志和旧诊断可并行读取直到迁移完成；
- 回滚 WP6 不得删除 WP1-WP5 的报告、日志和结果；
- 对外 URL、公共 API 和报告字段保持兼容。

## 11. 完成记录

- 完成日期：2026-12-02；代码提交 `e7b3a7e`，架构概览提交 `7305fc4`。回滚点：WP5 最终提交 `d9458cb`。
- 全部测试 192 项通过；Python 编译、前端语法、差异检查和零例外架构导入门禁通过。
- 19 文件完整验收目录：`产出/验收/wp6-final`；日志、报告和诊断位于该目录的 `logs/`、`reports/` 和逐文件 `artifacts/`。Web 验收位于 `产出/验收/wp6-web`。
- 完整运行 19/19 `done`、0 失败、4854 页，耗时 4892.089 秒，峰值 RSS 约 2.56 GiB；事实 19,126、检查 1,402；与 WP1 基线的 209 项指标和指纹对比无差异。
- 详细报告见 `docs/架构更新/WP6-最终验收报告.md`。架构更新已满足交付门禁；`report` profile 不评价语义准确率，不代表其已通过准确率验收。
