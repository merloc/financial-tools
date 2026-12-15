# Q1 修复方案：DOCX 表格与附录标题完整抽取

## 1. 问题边界

当前问题不是标题识别词不够，而是 DOCX 被错误压成“段落页 + 表格行”，导致页眉标题、section 归属、样式、大纲级别和 Word 编号在进入抽取器前就已丢失。

## 2. 读取层改造

新增 `audit_core/extraction/docx_native.py`，使用 `python-docx` 和 OOXML 直接生成块级模型：

- 正文按 `document.element.body.iterchildren()` 保留真实块顺序；
- 每个正文块记录 `block_index`、`paragraph_index/table_index`、`section_index`；
- 收集每个 section 的 default、first-page、even-page 页眉/页脚文本；
- 段落保留 `style_name`、`outline_level`、`numId`、`ilvl` 和解析后的显示编号；
- 表格行不再丢弃空行，并保留物理单元格、逻辑起始列、`gridSpan`、`vMerge`；
- 不再给 DOCX 段落赋虚拟页码，表格也不再使用 `page=None` 作为上下文判断依据。

## 3. 结构树改造

`DocxDocumentAdapter` 构建 `DocumentStructure`：

1. 主表节点来自 section 页眉或相邻正文标题；
2. 附注入口来自“财务报表附注”、`NOTES TO ...`、正文记号和 section 页眉；
3. 标题层级优先级：段落样式/大纲级别 > 自动编号 `ilvl` > 文本多级格式；
4. 保存多级路径：章节 -> 附注主标题 -> 子标题 -> 表格；
5. 每个节点记录 `block_index`、`section_index`、`numbering`、`source_text`。

多级编号覆盖：

- 中文层级：`七、` -> `1.` -> `(a)` -> `(i)`；
- 英文层级：`2.` -> `2.2` -> `2.2.1`；
- Word 自动编号：`numId/ilvl/lvlText`；
- 续页标题：`续`、`- 续`、`CONTINUED`。

## 4. 表题绑定规则

`ContextBinder` 不再取“最近四个段落”，按以下顺序确定表题：

1. 同 section 页眉中的唯一主表/附注标题；
2. 表格前最近的标题节点；
3. 表格前紧邻的说明句（仅作 `caption`，不冒充章节标题）；
4. 仍无法唯一确定时保留候选，不静默覆盖。

表节点记录 `context_kind`、`context_basis`、`context_path`、`statement_type` 和 `note_reference`。

## 5. 配置改造

`config/generic_table_grammar.json` 增加英文和双语标题：

- `CONSOLIDATED BALANCE SHEET` / `BALANCE SHEET` / `STATEMENT OF FINANCIAL POSITION`
- `STATEMENT OF PROFIT OR LOSS` / `INCOME STATEMENT`
- `STATEMENT OF COMPREHENSIVE INCOME`
- `STATEMENT OF CASH FLOWS`
- `STATEMENT OF CHANGES IN EQUITY`
- `NOTES TO THE CONSOLIDATED FINANCIAL STATEMENTS`

## 6. 验收标准

- 4 份源文档的正文表数全部保留：168/141/163/167；
- 4 份主表物理数识别为 10/7/15/15；
- 4 份附注表候选数为 154/133/143/148；
- 所有已恢复表具有非空 `context_kind`、表题和可追溯 context 证据；
- 多级标题测试覆盖中文、英文和自动编号三种来源。
