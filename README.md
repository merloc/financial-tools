# 年报勾稽工作台

## 通用数据抽取架构与验收文档

- [代码架构总览](overview.md)
- [架构更新总路线](docs/勾稽关系审计工具架构更新总路线.md)
- [架构更新分阶段实施方案](docs/勾稽关系审计工具架构更新分阶段实施方案.md)
- [架构更新最终验收报告](docs/架构更新/WP6-最终验收报告.md)
- [日志系统方案](docs/勾稽关系审计工具日志系统方案.md)
- [通用数据抽取问题定位](docs/通用数据抽取问题定位.md)
- [通用数据抽取修复方案](docs/通用数据抽取修复方案.md)
- [通用提取与勾稽准确性提升方案](docs/通用提取与勾稽准确性提升方案.md)
- [通用提取与勾稽准确性提升总路线](docs/通用提取与勾稽/00-总路线与验收索引.md)
- [批量抽取验收工具方案](docs/批量抽取验收工具方案.md)
- [勾稽关系审计工具架构整理](docs/勾稽关系审计工具架构整理.md)

当前客户版本和源码版本记录在 `VERSION`。客户邮件分卷位于 `产出/客户邮件分卷`，文件名包含版本号，每卷 35 MB。收齐同一版本的所有卷后双击同目录的 `MergeAndStart.bat`，会自动合并、解压并启动应用。无需 Python；程序自带桌面控制窗口，会启动本地服务并打开浏览器。打包程序的数据存于 `%LOCALAPPDATA%\AnnualCheckWorkbench`，不含本工作区的年报样本和测试任务。安装 `requirements.txt` 与 PyInstaller 后，可运行 `打包客户版本.ps1` 重建程序和邮件分卷。

Windows 可直接双击 `启动工具.bat`：它会检查 Python 依赖、启动本地服务并打开默认浏览器。首次运行若缺少依赖，会自动执行 `pip install -r requirements.txt`。保持启动窗口打开即可持续使用；关闭窗口会停止由该窗口启动的服务。若服务已在默认端口运行，双击会直接打开现有网页；若端口被其他程序占用，会改用空闲端口。也可手动运行 `python launcher.py` 或 `python app.py`。需要 Python 3.11+。

上传 PDF、DOCX、DOC 或选取文件夹。**默认导入即创建勾稽审核任务，勾稽审核是主视图；提取记录、候选区域和 OCR 诊断只作为“数据快照/诊断”信息，不作为默认结果页。** 仅数据获取属于高级入口，可通过接口参数 mode=extraction 或 data-only 创建。结构化提取任务会记录候选区域、读取缺陷、表格单元格和未解决原因；可重新提取并保留来源任务。通用资产负债表关系仅在金额、期间、口径和单位证据齐全时执行。通用附注提取已接管生产链，当前已验证的样本格式为新华保险、中国人寿和友邦保险；未验证格式不会套用特定发行人规则。OCR 仅对扫描页和疑似缺数区域强依赖 Tesseract：普通文本 PDF 和 DOCX 不需要 OCR。客户邮件包内的 Windows 程序已随包携带固定版本的 Tesseract 安装文件及 `chi_sim`（简体）、`chi_tra`（繁体）、`eng` 语言包；首次启动会检查本机，已安装 Tesseract 时直接打开工具，未安装时先询问，确认后才在 `%LOCALAPPDATA%\AnnualCheckWorkbench` 下以普通用户权限准备，不需要管理员权限或用户手工安装。只有随包资源缺失时才从固定地址下载并做 SHA-256 校验。程序优先复用本机已有 Tesseract，按页面文字选择语言，无法判断时同时启用两种中文模型，不可用时会保留未解决区域并在诊断日志中记录原因。旧 DOC 转换仍需要本机 LibreOffice。服务只监听 `127.0.0.1`，不会上传文件到外部服务。

当前流程先扫描全文，识别实际存在的财务报表类目和年度列，再从报表行提取金额，按同一口径、同一年度自动计算。除资产负债表、利润表和现金流量表的既有勾稽外，已补充所有者权益构成合计、持续经营与终止经营净利润拆分、其他综合收益可重分类与不可重分类项目合计。附注检查会逐项读取资产负债表、利润表/收入表和现金流量表中明确列出的附注编号，尝试按科目、合并/公司口径和期间定位附注表格，核对主表披露金额与附注对应金额；对于清晰列出的多个小计，也会检查小计之和与附注合计。无法可靠匹配的附注编号会列为“待人工复核”，显示主表证据和候选附注位置，不会静默跳过或自动判定一致。当前已验证新华保险、中国人寿、友邦保险年报格式，包含新华保险 `8/56(1)` 双口径引用。若同一附注包含多个表格且无法从标题、口径、期间和金额唯一定位，工具不生成武断结论。任务页面提供“数字核对”和“合理性分析”两个视图。数字核对显示主表勾稽、主表与附注对照及附注内部加总等结果。合理性分析比较已识别主表中同一口径的相邻年度金额，按（本期金额 − 上期金额）÷ |上期金额| 计算同比变动率。绝对值严格超过 100% 的科目列为“待人工复核”，展示本期金额、上期金额和原文证据。上期金额为零时跳过。完整 Excel 底稿包含 14 张工作表，其中“数字核对”和“合理性分析”独立成表；筛选导出对应所选视图。范表 161 项仍可在规则清单查看，但其预期数值不用于自动结论。PDF 页码是 PDF 文件页序，未推断印刷页码。DOCX 无稳定页码。

当前已适配新华保险、中国人寿和友邦保险的样本披露格式。中国人寿的合并/公司报表分开展示，2024 年报的 2022 年初重述列保留为独立期间；友邦以繁体中文和百万美元披露。附注识别依赖可提取的编号、标题、表格行和金额；扫描发现但无法唯一配对的内容会留在目录或跳过自动计算，不代表已检查。附注内部目前仅对明确列出的多个“小计”自动加总，其他复杂表格不会推测组成项。发行人注册表只配置公司别名及币种/金额单位默认值，所有公司共用行列提取、事实组织、计算、证据和导出逻辑。新增公司可在 `config/report_profiles.json` 注册别名与默认单位；表头、关系和科目差异通过通用配置及术语覆盖层扩展。当前尚未自动完成占比重算、与上一年度已审计报告逐项对照、权益变动表连续性、受限资金扣除、所得税 25% 测算或子公司外部信息验证；扫描发现但未配置规则的类目会保留在目录，不会标记为已检查。任务数据保存在本机；清理时关闭服务后删除 `产出/annual_check_data` 中对应任务 JSON 和上传文件。

目录导航已进入 `extraction-3` 流水线：PDF 先扫描开头目录，使用文字层标题与本机 Tesseract 识别的右栏页码按行坐标配对；定位财务报告入口和财务报表子目录后，依据页脚印刷页码、正文表题和至少两个目标锚点推导 PDF 页差，再建立资产负债表、利润表、股东权益变动表、现金流量表、附注和补充资料的候选边界。目录 OCR 与目标表 OCR 使用独立预算；PICC 2025 年报可从第 4 页总目录、第 120 页财务分目录定位到主表 127–138 页，并对缺少数值的 12 个主表页优先补读。目标页 OCR 会保留文字层科目名，把识别出的数字作为独立行回填，避免整页 OCR 破坏原有表题；OCR 证据导致关系式不一致时不会自动判为“不一致”，而是转人工复核。导出新增“目录定位”“目录目标与边界”“附注引用覆盖”工作表，诊断日志同时记录目录、目标范围、OCR 页和未处理预算。通用关系目前覆盖资产平衡、资产总计与负债及股东权益总计、净利润与利润总额/所得税费用、期末现金与期初现金/净增加额。附注引用会保留为逐条待复核状态；发行人名册只提供别名及币种/单位默认值，不参与主流程分支。

发行人差异已从 PDF 读取和页面导航中拆出：`config/report_profiles.json` 维护公司别名及币种/金额单位默认值；`report_profiles.py` 只负责注册表加载、公司识别和默认值查询。页面导航的页数、OCR 预算、页码列比例、页脚比例、行对齐容差和目标搜索半径集中在 `NavigationPolicy`，不再散落为 PDF 样本相关数字。PDF 文字层、OCR、局部 OCR、目标页 OCR 等方法标识集中在 `audit_core/extraction/methods.py`。导出默认币种/单位优先使用报表目录中的实际证据，缺失时才回退到发行人配置，不再根据公司名称硬编码。

样本回归测试：`python -m unittest discover -s tests -v`。除既有三家公司主表回归外，测试还核对新华保险 2025 年附注 8 与 56(1) 的跨页引用金额和内部小计，并核对中国人寿附注 1、友邦附注 22。主表其他规则的检查数量取决于成功识别的报表、期间与科目；没有生成结果的规则不代表通过。Excel 的“自动规则”列出实际运行的关系，“新华范表参考”只用于查看原始 161 项范表。

通用分析基础现已拆入 `audit_core/`。术语知识库位于 `config/terminology.default.json`，作为只读的内置基准；代码只负责加载、校验和匹配术语，不保存术语内容。用户可增加 `terminology.overrides.json` 覆盖层，显式添加别名、禁用内置术语或新增术语；源码模式路径为 `产出/annual_check_data/config/terminology.overrides.json`，打包模式为 `%LOCALAPPDATA%\AnnualCheckWorkbench\config\terminology.overrides.json`。覆盖层格式见 `config/terminology.overrides.example.json`，加载过程不会创建或改写任何文件，也不会把完整快照格式自动合并到新知识库。无效覆盖层会保留原文件并回退内置知识库，任务页面与 Excel 会显示警告。每个任务记录 schema 版本和知识库 SHA-256。

第一阶段提取完成后，点击“运行附注核对”；已有勾稽任务可点击“重新核对”。两者都会生成独立任务。附注候选和未确认原因可在详情、核对 JSON、Excel 的“解析诊断”和“候选金额”中查看。

附注规则由 `config/note_aliases.json` 提供。将其放到与用户 `terminology.overrides.json` 同一目录后，可调整等价标签、附注内的行映射和小节条件；用户文件采用整份替换，修改后重新核对才会生效。无效配置会回退到内置规则，新任务记录实际使用的规则版本与 SHA-256。

任务完成后可点击“诊断日志”下载本地排查文本。日志包含应用和依赖版本、Tesseract 语言包、文件 SHA-256、逐页提取方式/字符统计、识别报表目录、实际生成的检查编号及结论汇总，不包含年报全文或原文段落。比较不同设备的分析数量时，请同时提供两边的诊断日志；若报告文件哈希不同，先确认两边分析的是同一文件。

每个 Web 任务在 `产出/annual_check_data/tasks/<任务 ID>/logs/` 保留独立的事件、运行、错误和资源日志。诊断下载中包含相对日志索引、最后完成阶段、错误类型、资源峰值和阶段耗时；旧任务没有日志文件时仍可使用原有诊断内容。重跑和重新提取创建新任务及新日志目录；删除任务时一并清理该任务日志，关闭任务不会删除日志。

抽取和分析阶段还会写 OCR 目标与批次、表格、金额单元格、事实、检查分组和 `analysis.summary` 质量快照。该快照只汇总数量、比例、结论和缺口，不包含年报正文或完整事实；逐页调试事件默认关闭。诊断下载会优先附上质量快照，同时保留原结果详情作为回退。

## 通用财务表格提取隔离层

新增的 `audit_core/extractor` 只负责“文档 -> 表格 -> 金额事实”，不导入主表勾稽、附注核对或合理性分析模块：

- `audit_core/contracts/document.py`：`DocumentPage`、`TableGrid`、`StatementSection`、`AmountCell`、`PendingAmount` 等隔离契约；
- `audit_core/extractor/reader.py`：读取 PDF/DOCX 页面与表格行；
- `audit_core/extractor/grid.py`：按坐标恢复行列，支持 DOCX 单元格表格；
- `audit_core/extractor/headers.py`：绑定标题、期间、口径、币种、单位和权益分项；
- `audit_core/extractor/facts.py`：生成 `AmountFact`，证据不足的金额进入明确原因码的待复核项；
- `config/generic_table_grammar.json`：跨发行人通用语法，不包含公司名、固定页码或固定坐标；
- `audit_core/extractor/pipeline.py`：只输出事实、表格、报表分区和覆盖诊断，不输出审核结论。

提取结果将表格几何、报表分区和金额单元格写入 `generic_tables`、`generic_statement_sections`、`generic_amount_cells` 与 `generic_extraction`；事实和待复核项只保存在 canonical `result_envelope`/`FactCollection` 中。通用提取失败不会中断已验证的既有审核链。专项测试为 `python -m unittest tests.test_generic_extraction -v`。

## 批量抽取验收工具（源码/内部使用）

方案和冻结接口见 `docs/批量抽取验收工具方案.md` 与 `docs/勾稽关系审计工具架构整理.md`。该工具只用于源码或内部验收环境，不进入客户默认运行路径。

```bash
python tools/batch_eval.py inventory --input-dir 年报 --output-dir 产出/验收/baseline-inventory
python tools/batch_eval.py run --input-dir 年报 --output-dir 产出/验收/baseline --profile report
python tools/batch_eval.py run --input-dir 年报 --output-dir 产出/验收/candidate --profile regression --baseline 产出/验收/baseline
python tools/batch_eval.py compare --baseline 产出/验收/baseline --candidate 产出/验收/candidate --output-dir 产出/验收/compare
```

批量运行使用独立 `work/files`、`work/tasks` 和 `work/config`，逐文件复用当前生产处理链，不写入 GUI 的生产任务库。默认输出 `manifest.json`、`audit_result.json`、`inventory.json`、逐文件 task/诊断/CSV 产物，以及 JSON、CSV、XLSX 和 Markdown 汇总报告。无 golden 数据时报告会明确标记语义准确率未评估。

批次开始时会在输出目录的 `logs/` 持续写入 `events.jsonl`、`runtime.log`、`errors.jsonl`、`metrics.jsonl` 和兼容的 `batch.log`。排查失败先按 `run_id` 和 `relative_path` 查 `events.jsonl`，再看 `errors.jsonl` 中的错误码、位置和堆栈；资源趋势在 `metrics.jsonl`，进程级故障转储在 `process_fault.log`。日志目录不可写时主流程继续运行，但该次日志不可用。

任务处理由 `application/processing/coordinator.py` 按文档抽取、事实组装、分析和结果持久化顺序协调，进度记录单独维护；现有 `ProcessingService.process()` 保持兼容。阶段组件不改变抽取、附注或分析规则。
