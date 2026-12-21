# Phase 5：V1（DeepSeek）与 V2（结构化原生引擎）全量对比验收报告

- **分支**：`v2-structured-audit`
- **V1 基线**：tag `archive/v1-deepseek-baseline`（`a3ab811`；统计口径取自 [20261217-全23份年报OCR-L1L2L3回归统计.md](file:///home/jb/Desktop/finance/financial-tools/docs/通用提取与勾稽/全23份年报回归/20261217-全23份年报OCR-L1L2L3回归统计.md)）
- **V2 实现**：独立包 `audit_v2/`（纯离线确定性引擎，零 LLM API，零发行人/文档硬编码，未修改 `audit_core/`）
- **评测命令**：
  - `python3 tools/v2_eval.py --input-dir 年报/word`
  - `python3 tools/batch_eval.py run --input-dir 年报/word --output-dir /tmp/v2_batch_eval_verify --profile report --no-ocr --verbose`
  - `pytest -v tests/v2`（**35/35 PASSED**）
  - `python3 -m unittest discover -s tests -p 'test_*.py'`（**569 OK, 1 skipped**）

---

## 一、汇总对比（4 份基准 Word 年报）

| 指标 | V1（DeepSeek 基线） | V2（结构化原生引擎） | 变化 / 提升 |
| --- | ---: | ---: | --- |
| 4 份文档总耗时（`v2_eval` 实测） | 352.2 s | **15.57 s** | **提速 22.6×** |
| 顶层表格物理恢复率 | 未严格校验（虚拟页模式） | **639 / 639（100.0%）** | 与纯 OOXML 真值 100% 一致 |
| 主表物理表识别 | 部分缺失/页眉错位 | **47 / 47（100.0%）** | 自动修正页眉错位 |
| 虚假附注引用（`note_node_not_found`） | **144 条** | **0 条** | **彻底清零** |
| L1 已通过 / 候选（准确率） | 106 / 137（77.4%） | **559 / 559（100.0%）** | **校验量 5.27×，0 误报** |
| L2 真实数值通过 / 可核对候选 | 324 / 697（46.5%） | **413 / 468（88.2%）** | **+41.7 个百分点** |
| L2 源文仅合并口径诚实分类 | 未统一对齐 | **92 条**（`scope_not_disclosed`） | 绝不以合并数冒充母公司 |
| L2 已执行核对准确率（通过/已执行） | — | **413 / 424（97.4%）** | 仅 11 条待复核差异（众安两份 PRC 均 0 条） |
| L3 已通过 / 候选（通过率） | 926 / 1,089（85.0%） | **2,638 / 2,777（95.0%）** | **校验量 2.85×，+10.0 个百分点** |
| 变异测试检出率（L1 / L2 / L3） | 未建立（存在凑数） | **100% / 100% / 100%** | 4 份文档全量篡改必检出 |
| `batch_eval.py` 全量产物 | 体积庞大（含大量冗余事实） | `audit_result.json` **6.0 MB** / `batch_summary.xlsx` **433 KB** | 4/4 `done`，0 失败 0 警告 |
| 既有 `unittest` 回归测试 | — | **569 OK (1 skipped)** | **0 回归** |

---

## 二、逐文档明细对比

### 2.1 速度与结构抽取

| 文档 | V1 耗时(s) | V2 耗时(s) | 提速倍数 | 顶层表恢复 | 主表物理表 | 附注大纲节点 | 虚假附注引用 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 新华人寿 2025 PRC Word | 101.2 | **4.36** | 23.2× | 168 / 168 | 10 / 10 | 210 | 0 |
| 众安 2025 HKFRS Word | 83.7 | **3.53** | 23.7× | 141 / 141 | 7 / 7 | 132 | 0 |
| 众安 2025 PRC (17+9) Word | 87.3 | **4.11** | 21.2× | 163 / 163 | 15 / 15 | 144 | 0 |
| 众安 2025 PRC (4+39) Word | 80.0 | **3.57** | 22.4× | 167 / 167 | 15 / 15 | 163 | 0 |
| **合计** | **352.2** | **15.57** | **22.6×** | **639 / 639** | **47 / 47** | **649** | **0** |

### 2.2 L1 / L2 / L3 三档精度明细（V2 `v2_eval.py` 实测，容差 ±1）

| 文档 | L1（exact / round / mm / 总数） | L2（exact / round / mm / amb / nv / scope_nd / 可核对通过率） | L3（exact / round / mm / 总数 / 通过率） |
| --- | --- | --- | --- |
| 新华人寿 2025 PRC Word | 215 / 0 / 0 / **215（100.0%）** | 110 / 0 / 8 / 0 / 14 / 92 / **132（83.3%）** | 1,134 / 2 / 75 / **1,211（93.8%）** |
| 众安 2025 HKFRS Word | 40 / 0 / 0 / **40（100.0%）** | 73 / 0 / 3 / 9 / 7 / 0 / **92（79.3%）** | 522 / 0 / 36 / **558（93.5%）** |
| 众安 2025 PRC (17+9) Word | 152 / 0 / 0 / **152（100.0%）** | 110 / 0 / **0** / 4 / 8 / 0 / **122（90.2%）** | 441 / 0 / 20 / **461（95.7%）** |
| 众安 2025 PRC (4+39) Word | 152 / 0 / 0 / **152（100.0%）** | 120 / 0 / **0** / 2 / 0 / 0 / **122（98.4%）** | 539 / 0 / 8 / **547（98.5%）** |
| **合计** | **559 / 0 / 0 / 559（100.0%）** | **413 / 0 / 11 / 15 / 29 / 92 / 468（88.2%）** | **2,636 / 2 / 139 / 2,777（95.0%）** |

---

## 三、V2 剩余 L2 差异与未核对原因分析（客观诚实记录）

引擎严格遵守“不按数值接近挑选候选、不以数凑项”的反作弊原则，所有未能唯一确定匹配目标的项均保留客观状态供人工复核：

1. **`scope_not_disclosed`（92 条，全部位于新华人寿）**：双口径主表引用单口径合并附注，附注未单独披露母公司明细，诚实归类为“源文未披露”。
2. **`not_verifiable`（29 条）**：
   - `note_has_no_tables`（6 条：新华 4、HKFRS 2）：如盈余公积/未分配利润/Reserves 等仅文字叙述或无对应明细表。
   - `target_row_or_period_not_found`（23 条：新华 10、HKFRS 5、众安 17+9 8）：如附注表头与日期分栏位于首列日期区（如存出资本保证金明细按日期分段）、标题合并行掩盖了期间列头（如 `NT081` 利息收入）、或叙述性“稀释每股收益与基本每股收益一致”。
3. **`ambiguous`（15 条）**：
   - 多表/多列同分候选（HKFRS 9 条主要为 `Note 18 OCI` 披露表，众安 17+9 4 条，众安 4+39 2 条为 `6.27 其他综合收益`），不猜测数值，如实标记待人工确认。
4. **`mismatch`（11 条）**：
   - 新华人寿 8 条：主要为附注 16 分红账户基础项目公允价值表与主表总保险合同负债口径不同（2 条），以及附注 36 合并 OCI 合计表包含“其他综合收益转入留存收益”等权益结转调整项/母公司未单列 OCI 附注（6 条）。
   - 众安 HKFRS 3 条：`Note 30` 无形资产跨页 `Cost` 与 `Net book value` 块对照（1 条，2024 期）、`Note 31` 递延所得税资产（主表为 0，附注仅披露净递延所得税负债）（2 条）。
   - 众安两份 PRC 报告：**0 条 mismatch**。

---

## 四、系统集成与后续 `PdfAdapter` 扩展接口

1. **生产链路由（[coordinator.py](file:///home/jb/Desktop/finance/financial-tools/application/processing/coordinator.py)）**：
   - `.docx` 文件且非 `extraction` 模式时，默认走 V2 引擎（环境变量 `AUDIT_ENGINE=v1` 可随时一键切回 V1）。
   - `.pdf` 文件保持现有 V1 路径不受影响。
2. **统一输出契约（[envelope_adapter.py](file:///home/jb/Desktop/finance/financial-tools/audit_v2/integration/envelope_adapter.py)）**：
   - 输出标准 `UnifiedResultEnvelope`，完整兼容 `QueryService`、`api_serializer.py`、`excel_export.py`、`batch_eval.py` 与前端 `web/` JS；
   - `L1/L2/L3` 满足状态守恒（`analysisCompleteness["summary"]["state_conserved"] == True`）；
   - 支持保留既有人工复核结论（`previous_reviews`）。
3. **跨格式扩展契约（[adapters/\_\_init\_\_.py](file:///home/jb/Desktop/finance/financial-tools/audit_v2/adapters/__init__.py)）**：
   - 定义了运行时可检查的 `DocumentAdapter` Protocol：`parse(path: str | Path) -> DocumentModel`。
   - 当前已提供 `DocxAdapter`；后续只需新增实现 `DocumentAdapter` 的 `PdfAdapter`，即可零改动复用 `audit_v2/structure/` 与 `audit_v2/checks/` 的全部 L1/L2/L3 引擎。
