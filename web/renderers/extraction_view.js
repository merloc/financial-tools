import {esc, tag} from '../utils.js';
import {extractionStatusLabel, filterExtractionRecords} from '../selectors.js';

export function renderExtraction(elements, task, extraction, query, onOpenDetail) {
  const records = extraction.records || [];
  const pending = records.filter(record => ['review_required', '待确认'].includes(record.status));
  const done = task.sources.filter(source => ['done', 'failed'].includes(source.status)).length;
  const regions = task.sources.flatMap(source => source.candidateRegions || []);
  const navigationTargets = task.sources.flatMap(source => source.navigation?.targets || []);
  elements.taskTitle.textContent = task.sources.length === 1 ? task.sources[0].name : `${task.sources.length} 份年报批次`;
  elements.taskDate.textContent = (task.created || '').slice(0, 16).replace('T', ' ');
  elements.metrics.innerHTML = [
    ['文件进度', `${done}/${task.sources.length}`],
    ['目录目标', navigationTargets.filter(target => target.status !== 'not_found').length],
    ['候选区域', regions.length],
    ['已提取记录', records.length],
    ['读取缺陷', regions.filter(region => region.issues?.length).length],
  ].map(([label, value]) => `<div class="metric"><small>${label}</small><b>${value}</b></div>`).join('');
  elements.files.innerHTML = task.sources.map(source => `<span class="file-pill ${source.status === 'failed' ? 'failed' : ''}" title="${esc(source.error || '')}">${esc(source.name)} · ${source.status === 'done' ? `已解析 ${source.pages || ''} 页` : esc(source.status)}</span>`).join('');
  const selectedCategory = elements.category.value;
  const selectedSource = elements.source.value;
  const selectedStatus = elements.status.value;
  elements.status.innerHTML = '<option value="">全部状态</option>' + [...new Set(records.map(record => record.status))].map(value => `<option value="${esc(value)}">${esc(extractionStatusLabel(value))}</option>`).join('');
  elements.status.value = selectedStatus;
  elements.category.innerHTML = '<option value="">全部报表</option>' + [...new Set(records.map(record => record.statement).filter(Boolean))].map(value => `<option value="${esc(value)}">${esc(value)}</option>`).join('');
  elements.category.value = selectedCategory;
  elements.source.innerHTML = '<option value="">全部文件</option>' + task.sources.map(source => `<option value="${source.id}">${esc(source.name)}</option>`).join('');
  elements.source.value = selectedSource;
  elements.ruleCount.textContent = '第一阶段结构化提取';
  elements.itemHeading.textContent = '原始科目 / 标准概念';
  elements.calculationHeading.textContent = '原始金额 / 规范化值';
  elements.analysisSwitch.hidden = true;
  elements.movementRule.hidden = true;
  elements.exportFull.textContent = '结构化 Excel ↓';
  elements.exportBatch.textContent = 'JSON ↓';
  elements.exportFiltered.textContent = '导出待确认 ↓';
  elements.exportPendingJson.hidden = false;
  elements.exportPendingJson.textContent = '待确认 JSON ↓';
  elements.catalog.innerHTML = task.sources.map(source => {
    const report = source.qualityReport || {};
    const unresolved = (source.candidateRegions || []).filter(region => region.issues?.length);
    const summary = `${report.pages_read ?? source.pages ?? 0} 页已读取 · ${report.candidates_found ?? 0} 个候选 · ${report.structures_recovered ?? 0} 个已恢复结构 · ${unresolved.length} 个待复核区域`;
    const tables = (source.catalog || []).map(item => `${esc(item.name)}（${esc((item.pages || []).join('/'))} 页，${esc((item.periods || []).join('/')) || '期间待识别'}）`).join(' · ');
    const issues = unresolved.map(region => `<div class="muted"><a href="/api/tasks/${task.taskId}/source/${encodeURIComponent(source.id)}${region.page ? `#page=${Number(region.page)}` : ''}" target="_blank" rel="noopener">${region.page ? `第 ${Number(region.page)} 页` : esc(region.location)}</a> · ${esc(region.display_name || region.title || region.statement)} · ${esc(region.issues.join('、'))} · ${esc(region.recovery?.method || region.method)}</div>`).join('');
    return `<div><strong>${esc(source.name)}</strong>：${esc(summary)}<div>${tables || '尚未确认主报表结构'}</div>${issues}</div>`;
  }).join('');
  const filtered = filterExtractionRecords(records, new URLSearchParams(query));
  elements.resultCount.textContent = `${filtered.length} 条提取记录`;
  elements.rows.innerHTML = filtered.map(record => {
    const revised = record.review?.after || {};
    return `<tr>
      <td><strong>${esc(record.rawSubject)}</strong><small>${esc(revised.standard_concept ?? record.standardConcept ?? '待匹配')} · ${esc(record.sourceName)}</small></td>
      <td>${esc(record.statement)} · ${esc(revised.scope ?? record.scope ?? '口径待识别')}<small>${esc(revised.period ?? record.period ?? '期间待识别')}</small></td>
      <td>${esc(record.rawAmount)}<small>${esc(record.normalizedValue ?? '不可规范化')}</small></td>
      <td>${record.page ? `PDF 第 ${record.page} 页` : esc(record.location)}<small>${esc(record.method)} · ${record.confidence}</small></td>
      <td>${tag(extractionStatusLabel(record.status))}</td>
      <td><button class="row-open" data-key="${esc(record.key)}">查看 ›</button></td>
    </tr>`;
  }).join('') || '<tr><td colspan="6" class="muted">没有符合条件的提取记录</td></tr>';
  elements.rows.querySelectorAll('.row-open').forEach(button => {
    button.onclick = () => onOpenDetail(button.dataset.key);
  });
  return {records, pending};
}

export function renderExtractionDetail(elements, task, record, onSave) {
  const sourceUrl = `/api/tasks/${task.taskId}/source/${encodeURIComponent(record.sourceId)}`;
  const revised = record.review?.after || {};
  elements.category.textContent = `${record.statement || '报表待识别'} · ${record.scope || '口径待识别'} · ${record.period || '期间待识别'}`;
  elements.title.textContent = `${record.rawSubject} · ${record.rawAmount}`;
  elements.body.innerHTML = `<div class="detail-section"><h3>提取记录 ${tag(extractionStatusLabel(record.status))}</h3><div class="kv">
    <label>标准概念</label><span>${esc(revised.standard_concept ?? record.standardConcept ?? '待确认')}</span>
    <label>原始科目</label><span>${esc(record.rawSubject)}</span>
    <label>原始金额</label><span>${esc(record.rawAmount)}</span>
    <label>规范化值</label><span>${esc(record.normalizedValue ?? '空值，不代表零')}</span>
    <label>报表 / 期间</label><span>${esc(record.statement)} · ${esc(revised.period ?? record.period ?? '待确认')}</span>
    <label>口径 / 单位</label><span>${esc(revised.scope ?? record.scope ?? '待确认')} · ${esc(record.currency)} ${esc(record.unit)}</span>
    <label>匹配依据</label><span>${esc(record.matchBasis || '无')}</span>
    <label>待确认原因</label><span>${esc((record.pendingReasons || []).join('、') || '—')}</span>
  </div></div>
  <div class="detail-section"><h3>原文证据</h3><div class="evidence"><small>${record.page ? `PDF 第 ${record.page} 页` : esc(record.location)} · ${esc(record.method)} · 置信度 ${record.evidence?.confidence ?? record.confidence}</small><p>${esc(record.evidence?.text || '')}</p><a href="${sourceUrl}${record.page ? `#page=${record.page}` : ''}" target="_blank" rel="noopener">打开原文件 ↗</a></div></div>
  <div class="detail-section"><h3>人工确认</h3><form class="review-form" id="extractionReviewForm">
    <select name="decision"><option value="confirmed">确认记录</option><option value="rejected">驳回记录</option></select>
    <input name="standard_concept" placeholder="标准概念（可修正）" value="${esc(revised.standard_concept ?? record.standardConcept ?? '')}">
    <input name="period" placeholder="期间（可修正）" value="${esc(revised.period ?? record.period ?? '')}">
    <input name="scope" placeholder="口径（可修正）" value="${esc(revised.scope ?? record.scope ?? '')}">
    <input name="reviewer" placeholder="复核人" required>
    <textarea name="reason" placeholder="确认或修正原因" required></textarea>
    <button class="primary">保存确认</button>
  </form></div>`;
  const form = elements.body.querySelector('#extractionReviewForm');
  form.onsubmit = async event => {
    event.preventDefault();
    await onSave(record.id, Object.fromEntries(new FormData(form)));
  };
  elements.backdrop.hidden = false;
}
