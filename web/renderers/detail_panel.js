import {esc, tag} from '../utils.js';
import {itemStatus} from '../selectors.js';
import {reviewFormHtml, wireReviewForm} from './review_form.js';

function evidenceHtml(detail, sourceUrl) {
  const evidence = detail.evidence || [];
  if (!evidence.length) return '<p class="muted">未找到原文数字命中。</p>';
  return evidence.map(hit => `<div class="evidence">
    <small>${hit.page ? `PDF 第 ${hit.page} 页` : 'DOCX 文本'} · ${esc(hit.method)} · 置信度 ${esc(hit.confidence)}</small>
    <p>${esc(hit.text)}</p>
    <a href="${sourceUrl}${hit.page ? `#page=${hit.page}` : ''}" target="_blank" rel="noopener">打开原文件 ↗</a>
  </div>`).join('');
}

function noteEvidence(detail, sourceUrl) {
  if (!detail.metadata?.resolution_status) return '';
  const metadata = detail.metadata || {};
  const trace = metadata.comparison_trace || {};
  const candidates = detail.candidates || [];
  const headings = (metadata.note_headings || []).map(hit =>
    `<a href="${sourceUrl}#page=${Number(hit.page)}" target="_blank" rel="noopener">第 ${Number(hit.page)} 页 ${esc(hit.title)}（${esc(hit.scope)}）</a>`
  );
  return `<div class="detail-section">
    <h3>附注取数证据</h3>
    ${headings.length ? `<p>附注位置　${headings.join('　')}</p>` : ''}
    ${metadata.suggested_action ? `<p>${esc(metadata.suggested_action)}</p>` : ''}
    ${candidates.length ? candidates.map(candidate => `<div class="evidence">
      <small>${esc(candidate.table)} · ${esc(candidate.scope)} · ${esc(candidate.period)} · ${esc(candidate.currency)} ${esc(candidate.unit)}</small>
      <p><strong>${esc(candidate.label)}　${esc(candidate.raw_amount)}</strong>　${esc(candidate.column_semantics)}</p>
      <small>${esc([candidate.match_basis, candidate.rejection, (candidate.headers || []).join(' / '), candidate.row_index != null ? `行 ${candidate.row_index}` : '', candidate.source_column != null ? `源列 ${candidate.source_column}` : ''].filter(Boolean).join(' · '))}</small>
      <a href="${sourceUrl}${candidate.page ? `#page=${Number(candidate.page)}` : ''}" target="_blank" rel="noopener">${candidate.page ? `打开 PDF 第 ${Number(candidate.page)} 页 ↗` : '打开 DOCX 原文 ↗'}</a>
    </div>`).join('') : '<p class="muted">当前没有可展示的金额候选。</p>'}
    ${metadata.candidate_decisions?.length ? `<details><summary>候选筛选依据（${metadata.candidate_decisions.length}）</summary>${metadata.candidate_decisions.map(item => `<p><code>${esc(item.candidate_id)}</code> · ${esc(item.status)} · ${esc((item.reasons || []).join('、') || '全部约束满足')}</p>`).join('')}</details>` : ''}
    <div class="kv">
      <label>解析状态</label><span>${esc(metadata.resolution_status)}${metadata.reason_code ? ` · ${esc(metadata.reason_code)}` : ''}</span>
      <label>核对结论</label><span>${esc(metadata.reconciliation_status || 'NOT_RUN')}</span>
      <label>请求来源</label><span>${esc(metadata.requested_source || 'CITED_NOTE')}</span>
      <label>实际来源</label><span>${esc(metadata.actual_source || '未确定')}</span>
      <label>口径依据</label><span>${esc(metadata.scope_basis || '未知')}</span>
      ${metadata.comparison_trace ? `<label>原始值</label><span>${esc(trace.main_raw)} / ${esc(trace.note_raw)}</span><label>单位倍率</label><span>${esc(trace.unit_factor)}</span><label>归一后差额</label><span>${esc(trace.normalized_difference)}</span><label>舍入容差</label><span>${esc(trace.tolerance)}</span><label>列示规则</label><span>${esc(trace.presentation_rule || '未应用')}</span>` : ''}
    </div>
  </div>`;
}

function columnDetailsHtml(metadata) {
  const columns = metadata?.column_details || [];
  if (columns.length <= 1) return '';
  return `<div class="detail-section"><h3>分列状态</h3>
    ${columns.map(column => `<p><small>列 ${esc(column.column_index)} · ${esc(column.status)} · 计算值 ${esc(column.calculated || '—')} · 披露值 ${esc(column.disclosed || '—')}</small></p>`).join('')}
  </div>`;
}

export function renderDetail(elements, task, key, item, detail, onReview) {
  const sourceUrl = `/api/tasks/${task.taskId}/source/${encodeURIComponent(item.source.id)}`;
  const isReasonableness = item.section === 'reasonableness';
  const levelLabel = {
    L1: 'L1 主表内部', L2: 'L2 主表到附注', L3: 'L3 附注内部',
  }[item.level] || '数字核对';
  const context = `<label>来源文件</label><span>${esc(item.source.name)}</span>
    <label>报表与期间</label><span>${esc(item.category)} · ${esc(item.scopePeriod)}</span>
    <label>币种 / 单位</label><span>${esc(item.currency || '人民币')} · ${esc(item.unit || '百万元')}</span>`;
  let resultHtml;
  if (isReasonableness) {
    const [current, prior] = detail.evidence || [];
    resultHtml = `<h3>合理性分析 ${tag(itemStatus(item))}</h3><div class="kv">${context}
      <label>本期金额</label><span>${esc(current?.period)} · ${esc(current?.value ?? item.values?.disclosed)}</span>
      <label>上期金额</label><span>${esc(prior?.period)} · ${esc(prior?.value ?? '—')}</span>
      <label>计算公式</label><span>${esc(detail.formula)}</span>
      <label>同比变动率</label><span>${esc(detail.calculated)}</span></div>`;
  } else {
    resultHtml = `<h3>${esc(levelLabel)} ${tag(itemStatus(item))}</h3><div class="kv">${context}
      <label>检查关系</label><span>${esc(item.description)}</span>
      <label>参与项目</label><span>${esc(detail.formula)}</span>
      <label>计算值</label><span>${esc(detail.calculated)}</span>
      <label>披露值</label><span>${esc(detail.disclosed)}</span>
      <label>差异</label><span>${esc(detail.difference)}</span>
      ${detail.metadata?.role_basis ? `<label>候选依据</label><span>${esc(detail.metadata.role_basis)} · 置信度 ${esc(detail.metadata.candidate_confidence)}</span>` : ''}
      ${detail.metadata?.block_start_row != null ? `<label>连续行块</label><span>${esc(detail.metadata.block_start_row)}–${esc(detail.metadata.block_end_row)} · 合计行 ${esc(detail.metadata.total_row)}</span>` : ''}
      ${detail.metadata?.dimension_status ? `<label>维度状态</label><span>${esc(detail.metadata.dimension_status)}${detail.metadata.dimension_unknown?.length ? ` · ${esc(detail.metadata.dimension_unknown.join('、'))}` : ''}</span>` : ''}
      ${detail.metadata?.component_fact_ids?.length ? `<label>小项事实</label><span>${detail.metadata.component_fact_ids.length} 条</span>` : ''}
      ${item.kind === 'note_reconciliation' && detail.metadata?.template_note ? `<label>${item.reviewStatus === '待人工复核' ? '待复核原因' : '核对依据'}</label><span>${esc(detail.metadata.template_note)}</span>` : ''}
    </div>`;
  }
  const componentDetails = detail.metadata?.component_fact_ids?.length
    ? `<details><summary>小项事实清单（${detail.metadata.component_fact_ids.length}）</summary><p class="muted">${esc(detail.metadata.component_fact_ids.join('、'))}</p></details>`
    : '';
  elements.category.textContent = `${item.category} · ${item.scopePeriod} · 编号 ${item.number}`;
  elements.title.textContent = `${item.id} · ${isReasonableness && detail.evidence?.[0]?.label ? detail.evidence[0].label : item.title}`;
  elements.body.innerHTML = `<div class="detail-section">${resultHtml}${componentDetails}</div>
    ${columnDetailsHtml(detail.metadata)}
    <div class="detail-section"><h3>原文数字定位</h3><p class="muted">${isReasonableness ? '点击原文件核对两期金额及报表口径。' : '数字命中仅用于定位，需核对科目、期间和报表口径。'}</p>${evidenceHtml(detail, sourceUrl)}</div>
    ${noteEvidence(detail, sourceUrl)}
    ${reviewFormHtml(detail)}`;
  elements.body.querySelectorAll('.evidence').forEach((box, index) => {
    const hit = detail.evidence?.[index];
    if (hit) {
      const location = [
        hit.row_index != null ? `行 ${hit.row_index}` : '',
        hit.source_column != null ? `源列 ${hit.source_column}` : '',
        Number(hit.source_span) > 1 ? `跨 ${hit.source_span} 列` : '',
        hit.note_reference ? `注号 ${hit.note_reference}` : '',
      ].filter(Boolean).join(' · ');
      box.querySelector('small').prepend(document.createTextNode(
        [hit.table, hit.label, hit.period, location].filter(Boolean).join(' · ') + ' · ',
      ));
    }
  });
  const form = elements.body.querySelector('#reviewForm');
  wireReviewForm(form, detail, payload => onReview(key, payload));
  elements.backdrop.hidden = false;
}
