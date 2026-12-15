# Q1 专项报告：Word 表格与附录标题抽取

## 结论

没有完整抽取。表格只恢复 73.2%，附注/附表只匿名恢复 72.5%，附注标题和多级编号基本没有进入文档结构，也没有任何表格绑定到标题上下文。

## 数据证据

| 文档 | 正文表 | 恢复表 | 丢失表 | 附注表 | 附注表匿名恢复 | `note_heading_count` | 后续 `note_head_count` | `context_path` 非空 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 新华 2025 PRC | 168 | 137 | 31 | 154 | 127 | 0 | 1 | 0 |
| 众安 2025 HKFRS | 141 | 115 | 26 | 133 | 108 | 0 | 0 | 0 |
| 众安 2025 PRC (17+9) | 163 | 112 | 51 | 143 | 96 | 0 | 0 | 0 |
| 众安 2025 PRC (4+39) | 167 | 104 | 63 | 148 | 88 | 0 | 0 | 0 |
| 合计 | 639 | 468 | 171 | 578 | 419 | 0 | 1 | 0 |

其他结构证据：

- 4 份文档的 136 个页眉部件中，76 个包含主表或附注标题。例如香港报告的 `header3.xml` 含 `CONSOLIDATED STATEMENT OF PROFIT OR LOSS`，`header6.xml` 含 `CONSOLIDATED BALANCE SHEET`，`header10.xml` 含 `NOTES TO THE CONSOLIDATED FINANCIAL STATEMENTS`。
- 4 份文档共有 758 个带 Word 自动编号元数据的非空段落，但抽取结果没有 `style`、`outlineLvl`、`numId`、`ilvl` 或解析后的编号标签。
- 香港报告存在 54 个显式多级文本编号段落，如 `2.2`、`2.2.1`；中文报告存在大量 `(a)`、`(i)`、`(1)` 子级编号。输出 `note_heading_count` 全为 0。
- 4 份文档的 468 张已恢复表格全部为 `context_kind=unknown`，`context_path` 全为空。
- 新华文档另有 19 个页眉内表格未进入正文表统计，当前读取器不会读取它们。

## 未完全解决的原因

1. **页眉/页脚丢失。** 主表标题和附注标题常放在 Word 页眉中，而 `python-docx` 的 `document.iter_inner_content()` 只返回正文顶层段落和表格。
2. **编号语义丢失。** 段落文本通常不包含自动编号的显示文本；代码又没有读取 `numbering.xml`、样式和段落属性，因此多级编号和父子关系无法还原。
3. **页面模型不成立。** DOCX 表格行 `page=None`，段落却被赋成递增虚拟页码；表格和相邻标题不在同一个可比较的上下文中。
4. **附注范围依赖页码标记。** 标题为空、页眉未读、每段被当成独立页，导致附注范围只能捕获含特定中文短语的少数段落。
5. **表题靠前四个段落猜测。** `docx_table_grids()` 仅保留最近四个非空段落，不能按 OOXML 章节、页眉和标题层级确定真实表题。

## 代码内部漏洞

- `audit_core/extraction/document.py:278`：`extract_docx()` 只用 `document.iter_inner_content()`，没有遍历 `sections` 的页眉/页脚，也不读取段落样式、`outlineLvl`、`numPr` 和 `numbering.xml`；表格行固定写入 `page=None`。
- `audit_core/extraction/preparation.py:457`：只给非 `table_row` 节点赋虚拟页码，表格行继续为 `None`，制造了“标题有页、表格无页”的不一致模型。
- `audit_core/extractor/table_context.py:22`、`audit_core/extractor/table_context.py:168`：`_page_in_note_section()` 对 `page=None` 直接返回 `False`，`bind_table_context()` 因此把所有 DOCX 表格判为 `unknown`。
- `audit_core/extractor/structure_tree.py:65`、`audit_core/extractor/note_locator.py:128`：附注范围依赖 `财务报表附注` 等页面文本标记，无法识别英文 `NOTES TO ...`，也无法识别位于页眉的附注标题。
- `audit_core/extractor/grid.py:737`：`docx_table_grids()` 用最近四个段落推断标题，不读取章节/页眉，也没有表格拒绝诊断。
- `config/generic_table_grammar.json:17`：标题词仅覆盖中文，英文主表标题无法分类。

## 解决方案

1. **增加 DOCX 原生结构模型。** 读取 `word/document.xml`、`numbering.xml`、`styles.xml`、`header*.xml`、`footer*.xml` 和 `sectPr`，保留正文 block 顺序、section 索引、页眉页脚文本和标题关系。
2. **保留编号与层级。** 解析 `numId`、`ilvl`、`outlineLvl`、样式名以及 `numbering.xml` 的显示编号格式，生成带父子关系的标题节点，不只保存 `paragraph.text`。
3. **重构表格上下文绑定。** 用“section + block order + 最近标题节点”绑定表格，不再要求页码；页眉标题作为同 section 表格的候选标题，正文标题优先于页眉。
4. **保留所有表格候选。** 对 DOCX 表格先建立完整候选记录，再标记 `recovered`、`rejected` 和 `rejection_reason`，禁止静默丢弃。
5. **增加英文与双语语法。** 在 `title_terms` 中加入 `CONSOLIDATED BALANCE SHEET`、`STATEMENT OF PROFIT OR LOSS`、`STATEMENT OF COMPREHENSIVE INCOME`、`STATEMENT OF CASH FLOWS`、`CHANGES IN EQUITY`、`NOTES TO ...`。
6. **验收门。** 对 4 份 DOCX 建立固定断言：正文表总数分别为 168/141/163/167；主表 10/7/15/15 全部识别；附注表候选与标题路径可追溯；多级编号父子层级可回放；页眉标题不得丢失。
