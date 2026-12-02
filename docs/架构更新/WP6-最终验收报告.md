# WP6 最终架构验收报告

- 验收日期：2026-12-02
- 分支：`reframe`
- 输入：`年报/` 下 19 个文件，4854 页；`mode=reconciliation`，`profile=report`，OCR 启用。
- 完整处理目录：`产出/验收/wp6-final`；首次运行退出码 0，19/19 `done`，`failed_files=0`，无批次 OOM。首次运行耗时 4892.089 秒（约 81.5 分钟）。
- 首次运行 673 条资源样本的峰值 RSS 为 2,747,170,816 字节（约 2.56 GiB）。
- 运行指标：事实 19,126，检查 1,402；OCR 页 248、尝试页 350、接受页 199、预算耗尽 0。`report` profile 仅报告指标，不评价语义准确率；验收状态 `NOT_EVALUATED`，失败 0、警告 0。
- 新处理结果与 WP1 基线 `产出/验收/20261202-wp1-full` 的 19 个文件逐项比较：状态、事实数、检查数、绑定率、附注链接缺口、附注事实、OCR 页/尝试/接受/预算耗尽及 canonical 指纹共 209 项，差异 0。
- `wp6-final` 同目录 resume 复跑退出码 0，19/19 均复用完成产物；独立 `wp6-resume` 演练亦为 19/19 复用成功，所比指标差异 0。
- 首次完整运行生成 `audit_result.json`（338,825,398 字节）、`reports/batch_summary.json`（310,327 字节）、`batch_summary.xlsx`（226,744 字节）、`batch_summary.md`（2,902 字节）、`file_results.csv`（16,070 字节）和逐文件 CSV/诊断产物。后续 resume 会更新同目录的 manifest 与报告，但完整处理事件仍以追加日志保留。
- 首次日志包含 1,132 条事件、19 条 `analysis.summary`、673 条资源样本、0 条错误事件；`logs/events.jsonl` 约 663 KB，`metrics.jsonl` 约 382 KB。运行、文件、阶段、资源、质量和结束事件齐全；测试与样本检查未发现正文进入日志。
- Web 验收目录：`产出/验收/wp6-web`。正常与重跑任务完成，失败任务为 `partial` 并有堆栈；诊断下载、任务视图、提取 JSON 导出和删除日志清理均成功。
- 测试：`python -m unittest discover -s tests -q` 192 项通过；Python 编译、`node --check web/main.js`、`git diff --check` 通过。架构 AST 门禁检查 `audit_core`、`observability` 和 `presentation` 的禁止导入，零例外。五个公共 API 入口合同测试通过。
- 验证过程有一次独立的基线对比脚本退出码 137：该脚本同时载入两份完整 `audit_result.json`，触发主机内存不足。随后改为逐文件 `summary.json` 和轻量 CSV 比较，209 项全部通过；批次本身未退出 137。未发生第二次相同原因的验证失败。
- 回滚点：WP5 最终提交 `d9458cb`；回滚 WP6 代码与文档不删除任何验收产物。
