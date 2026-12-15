import {esc, tag} from '../utils.js';
import {filterResults, itemStatus, sectionResults} from '../selectors.js';

function reasonSummary(values) {
  const entries = Object.entries(values || {})
    .filter(([, count]) => Number(count) > 0)
    .sort((a, b) => Number(b[1]) - Number(a[1]));
  return entries.map(([key, count]) => `${key} ${count}`).join('、');
}

function completenessFlag(ok, label) {
  return `<span class="tag ${ok ? 'verified' : 'bad'}">${esc(label)}</span>`;
}

function completenessLevel(level, label, data) {
  const values = data || {};
  const candidates = Number(values.candidates) || 0;
  const checked = Number(values.checked_count) || 0;
  const passed = Number(values.passed) || 0;
  const failed = Number(values.failed) || 0;
  const notVerifiable = Number(values.not_verifiable) || 0;
  const notApplicable = Number(values.not_applicable) || 0;
  const ambiguous = Number(values.candidate_ambiguous) || 0;
  const gaps = reasonSummary(values.gaps_by_reason);
  const empty = values.empty_reason
    ? `<p class="completeness-warning">${esc(values.empty_reason)}</p>`
    : '';
  const conservation = values.state_conserved === false
    ? `<p class="completeness-warning">状态不守恒：候选 ${candidates}，已归档 ${Number(values.accounted_total) || 0}</p>`
    : '';
  return `<div class="completeness-level">
    <strong>${esc(label)}</strong>
    <p>候选 ${candidates} · 已计算 ${checked} · 一致 ${passed} · 不一致 ${failed}</p>
    <p>不可核对 ${notVerifiable} · 候选歧义 ${ambiguous}${notApplicable ? ` · 单小项不适用 ${notApplicable}` : ''}</p>
    ${gaps ? `<p>缺口：${esc(gaps)}</p>` : ''}
    ${empty}${conservation}
  </div>`;
}

export function renderCompleteness(container, task) {
  if (!container) return;
  const sources = (task.sources || []).filter(source => {
    const data = source.analysisCompleteness || {};
    const levels = data.levels || {};
    return Number(data.source_table_count) > 0
      || Number(data.note_table_count) > 0
      || Object.values(levels).some(level => Number(level?.candidates) > 0);
  });
  if (!sources.length) {
    container.innerHTML = '';
    return;
  }
  container.innerHTML = sources.map(source => {
    const data = source.analysisCompleteness || {};
    const summary = data.summary || {};
    const levels = data.levels || {};
    const projection = data.column_projection || {};
    const mainNote = data.main_note || {};
    const mainTotals = data.main_totals || {};
    const noteTotals = data.note_totals || {};
    const reasonCount = reasonSummary(data.gap_reasons);
    const flags = [
      completenessFlag(!!summary.tables_complete, '表恢复完整'),
      completenessFlag(!!summary.titles_complete, '标题已提取'),
      completenessFlag(!!summary.context_bound, '上下文已绑定'),
      completenessFlag(!!summary.data_projection_complete, '数据投影无损'),
      completenessFlag(!!summary.main_totals_detected, '主表合计'),
      completenessFlag(!!summary.note_totals_detected, '附表合计'),
      completenessFlag(!!summary.main_note_linked, '主表注号定位'),
      completenessFlag(!!summary.levels_computed, 'L1/L2/L3 已计算'),
      completenessFlag(!!summary.state_conserved, '状态守恒'),
    ].join('');
    const metrics = [
      ['表恢复', `${data.recovered_table_count || 0}/${data.source_table_count || 0}`],
      ['主表 / 附注表', `${data.main_statement_table_count || 0} / ${data.note_table_count || 0}`],
      ['标题 / 多级标题', `${data.heading_count || 0} / ${data.multi_level_heading_count || 0}`],
      ['上下文绑定', `${data.context_bound_table_count || 0}/${data.source_table_count || 0}`],
    ].map(([label, value]) => `<div class="completeness-metric"><small>${esc(label)}</small><strong>${esc(value)}</strong></div>`).join('');
    return `<div class="completeness-source">
      <div class="completeness-head">
        <strong>${esc(source.name || '未命名文件')}</strong>
        <span>${data.source_format ? `${esc(String(data.source_format).toUpperCase())} · ` : ''}${esc(data.source_table_count || 0)} 张源表</span>
      </div>
      <div class="completeness-summary">${flags}</div>
      <div class="completeness-grid">${metrics}</div>
      <p class="completeness-detail">表格结构：源行 ${esc(data.source_row_count || 0)} · 物理单元格 ${esc(data.source_cell_count || 0)} · 合并单元格 ${esc(data.merged_cell_count || 0)}（${esc(data.merged_table_count || 0)} 表） · 空表 ${esc(data.empty_table_count || 0)} · 未识别上下文表 ${esc(data.unknown_table_count || 0)}</p>
      <p class="completeness-detail">数据投影：金额单元格 ${esc(data.amount_cell_count || 0)} → 通用事实 ${esc(data.generic_fact_count || 0)} + pending ${esc(data.pending_cell_count || 0)}；附注事实 ${esc(data.note_fact_count || 0)}；最终事实 ${esc(data.final_fact_count || 0)}；未入账 ${esc(projection.generic_unaccounted || 0)}/${esc(projection.note_unaccounted || 0)}</p>
      <p class="completeness-detail">主表注号：引用 ${esc(mainNote.reference_count || 0)} · 需求 ${esc(mainNote.relation_row_count || 0)} · 已定位 ${esc(mainNote.resolved_count || 0)} · 已核对 ${esc(mainNote.checked_count || 0)}（一致 ${esc(mainNote.passed_count || 0)} / 不一致 ${esc(mainNote.failed_count || 0)}）</p>
      <p class="completeness-detail">合计检查：主表候选 ${esc(mainTotals.candidate_count || 0)}（计算 ${esc(mainTotals.checked_count || 0)}）；附表候选 ${esc(noteTotals.candidate_count || 0)}（计算 ${esc(noteTotals.checked_count || 0)}）${reasonCount ? `；缺口：${esc(reasonCount)}` : ''}</p>
      <div class="completeness-levels">
        ${completenessLevel('L1', 'L1 主表内部', levels.L1)}
        ${completenessLevel('L2', 'L2 主表到附表', levels.L2)}
        ${completenessLevel('L3', 'L3 附表内部', levels.L3)}
      </div>
    </div>`;
  }).join('');
}

export function renderResultTable(elements, task, section, query, onOpenDetail, sectionMeta = {}) {
  const params = new URLSearchParams(query);
  const all = sectionResults(task, section);
  const rows = filterResults(all, params, section);
  elements.resultCount.textContent = `${rows.length} 条结果`;
  elements.rows.innerHTML = rows.map(item => {
    const calculated = item.values?.calculated === null
      ? `<span class="muted">${esc(item.displayStatus || '不可复算')}</span>`
      : esc(item.values?.calculated);
    const disclosedLabel = sectionMeta.disclosed || '模板值';
    const evidence = item.evidenceCount
      ? `${item.evidenceCount} 条原文行`
      : '<span class="muted">未定位</span>';
    return `<tr>
      <td class="check-number">${item.number}</td>
      <td><strong>${esc(item.id)} · ${esc(item.title)}</strong><small>${esc(item.source.name)} · ${esc(item.category)}</small></td>
      <td>${esc(item.scopePeriod)}</td>
      <td>${calculated}<small>${disclosedLabel} ${esc(item.values?.disclosed)}</small></td>
      <td>${evidence}</td>
      <td>${tag(itemStatus(item))}</td>
      <td><button class="row-open" data-key="${esc(item.key)}">查看 ›</button></td>
    </tr>`;
  }).join('') || '<tr><td colspan="7" class="muted">没有符合条件的结果</td></tr>';
  elements.rows.querySelectorAll('.row-open').forEach(button => {
    button.onclick = () => onOpenDetail(button.dataset.key);
  });
  return rows;
}

export function renderTaskCatalog(container, task) {
  container.innerHTML = task.sources.map(source => {
    const completeness = source.analysisCompleteness || {};
    const mainStatements = completeness.main_statements || [];
    if (mainStatements.length || Number(completeness.source_table_count) > 0) {
      const mainText = mainStatements.length
        ? mainStatements.map(item => {
          const scopes = item.scopes?.length ? item.scopes.join('/') : '口径待确认';
          const years = item.years?.length ? item.years.join('/') : '期间待确认';
          const unit = item.unit ? `，${item.unit}` : '';
          return `${esc(item.title || item.name)}（${esc(item.table_count || 1)} 张，${esc(scopes)}，${esc(years)}${esc(unit)}）`;
        }).join(' · ')
        : '未识别到主表';
      const notes = completeness.note_table_count
        ? `附注表 ${esc(completeness.note_table_count)} 张 · 标题 ${esc(completeness.heading_count || 0)} 个`
        : '未识别到附注表';
      return `<div><strong>${esc(source.name)}</strong>：${mainText} · ${notes}</div>`;
    }
    const items = source.catalog || [];
    const detail = items.length
      ? items.map(item => {
        const scopes = item.scopes?.length ? `${esc(item.scopes.join('/'))}，` : '';
        const years = item.years?.length ? `${esc(item.years.join('/'))}，` : '';
        const unit = item.unit ? `${esc(item.unit)}，` : '';
        const pages = item.pages?.length ? `PDF 第 ${item.pages[0]}-${item.pages.at(-1)} 页` : '页码待确认';
        const auto = item.auto ?? ['资产负债表', '利润表', '现金流量表'].includes(item.name);
        return `${esc(item.name)}（${scopes}${years}${unit}${pages}${auto ? '，自动检查' : '，待扩展'}）`;
      }).join(' · ')
      : esc(source.analysisWarning || source.error || '未识别到可自动计算的报表类目');
    return `<div><strong>${esc(source.name)}</strong>：${detail}</div>`;
  }).join('');
}
