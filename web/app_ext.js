const sectionButtons = document.querySelectorAll('[data-section]');
sectionButtons.forEach(button => {
  button.onclick = () => {
    const nextSection = button.dataset.section;
    if (!task || nextSection === activeSection) return;
    activeSection = nextSection;
    sectionButtons.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    $('movementRule').hidden = activeSection !== 'reasonableness';
    $('itemHeading').textContent = activeSection === 'reasonableness' ? '科目' : '检查项';
    $('calculationHeading').textContent = activeSection === 'reasonableness' ? '同比变动率' : '底稿复算';
    render();
  };
});

const baseRender = render;
render = function () {
  baseRender();
  const files = task.files;
  $('ruleCount').textContent = '按报表类目与期间自动筛查';
  $('catalog').innerHTML = files.map(file => {
    const items = file.catalog || [];
    return `<div><strong>${esc(file.name)}</strong>：${items.length ? items.map(item => `${esc(item.name)}（${item.scopes?.length ? esc(item.scopes.join('/')) + '，' : ''}${item.years.length ? esc(item.years.join('/')) + '，' : ''}${item.unit ? esc(item.unit) + '，' : ''}PDF 第 ${item.pages[0]}-${item.pages.at(-1)} 页${item.auto ?? ['资产负债表','利润表','现金流量表'].includes(item.name) ? '，自动检查' : '，待扩展'}）`).join(' · ') : esc(file.analysis_warning || file.error || '未识别到可自动计算的报表类目')}</div>`;
  }).join('');
};

const baseRenderRows = renderRows;
renderRows = function () {
  baseRenderRows();
  const byKey = new Map(sectionResults().map(result => [result.source_id + ':' + result.id, result]));
  document.querySelectorAll('#rows tr').forEach(row => {
    const key = row.querySelector('.row-open')?.dataset.key;
    if (!key) return;
    const result = byKey.get(key);
    if (!result?.engine) return;
    if (analysisSection(result) === 'reasonableness') {
      const [current, prior] = result.evidence;
      row.cells[1].querySelector('strong').textContent = current?.label || result.description;
      row.cells[3].innerHTML = `${esc(result.calculated)}<small>本期 ${esc(current?.value ?? result.disclosed)}<br>上期 ${esc(prior?.value ?? '—')}</small>`;
    } else {
      row.cells[3].innerHTML = `${esc(result.calculated)}<small>披露值 ${esc(result.disclosed)}</small>`;
    }
    row.cells[4].textContent = `${result.evidence_count} 条原文行`;
  });
};

const baseDetail = detail;
detail = function (key) {
  baseDetail(key);
  const result = task.files.flatMap(file => file.results || []).find(item => item.source_id + ':' + item.id === key);
  if (!result || !result.engine) return;
  const first = $('detailBody').querySelector('.detail-section');
  const context = `<label>来源文件</label><span>${esc(result.source_name)}</span><label>报表与期间</label><span>${esc(result.category)} · ${esc(result.scope)}</span><label>币种 / 单位</label><span>${esc(result.currency || '人民币')} · ${esc(result.unit || '百万元')}</span>`;
  if (analysisSection(result) === 'reasonableness') {
    const [current, prior] = result.evidence;
    $('detailTitle').textContent = current?.label || result.description;
    first.innerHTML = `<h3>合理性分析 ${tag(result.status)}</h3><div class="kv">${context}
      <label>本期金额</label><span>${esc(current?.period)} · ${esc(current?.value ?? result.disclosed)}</span>
      <label>上期金额</label><span>${esc(prior?.period)} · ${esc(prior?.value ?? '—')}</span>
      <label>计算公式</label><span>${esc(result.formula)}</span>
      <label>同比变动率</label><span>${esc(result.calculated)}</span></div>`;
    const evidenceHint = $('detailBody').querySelectorAll('.detail-section')[1].querySelector('p.muted');
    if (evidenceHint) evidenceHint.textContent = '点击原文件核对两期金额及报表口径。';
  } else {
    first.innerHTML = `<h3>数字核对 ${tag(result.status)}</h3><div class="kv">${context}<label>检查关系</label><span>${esc(result.description)}</span><label>参与项目</label><span>${esc(result.formula)}</span><label>计算值</label><span>${esc(result.calculated)}</span><label>披露值</label><span>${esc(result.disclosed)}</span><label>差异</label><span>${esc(result.arithmetic_difference)}</span></div>`;
  }
  $('detailBody').querySelectorAll('.evidence').forEach((box, index) => {
    const item = result.evidence[index];
    if (item) box.querySelector('small').prepend(document.createTextNode([item.table, item.label, item.period].filter(Boolean).join(' · ') + ' · '));
  });
  if (result.engine.startsWith('附注') && result.template_note) {
    const fields = first.querySelector('.kv');
    const label = document.createElement('label');
    const value = document.createElement('span');
    label.textContent = result.status === '待人工复核' ? '待复核原因' : '核对依据';
    value.textContent = result.template_note;
    fields.append(label, value);
  }
  if (result.resolution_status) {
    const fields = first.querySelector('.kv');
    const provenance = document.createElement('div');
    const trace = result.comparison_trace || {};
    provenance.innerHTML = `<label>解析状态</label><span>${esc(result.resolution_status)}${result.reason_code ? ` · ${esc(result.reason_code)}` : ''}</span><label>核对结论</label><span>${esc(result.reconciliation_status || 'NOT_RUN')}</span><label>请求来源</label><span>${esc(result.requested_source || 'CITED_NOTE')}</span><label>实际来源</label><span>${esc(result.actual_source || '未确定')}</span><label>口径依据</label><span>${esc(result.scope_basis || '未知')}</span>${result.comparison_trace ? `<label>原始值</label><span>${esc(trace.main_raw)} / ${esc(trace.note_raw)}</span><label>单位倍率</label><span>${esc(trace.unit_factor)}</span><label>归一后差额</label><span>${esc(trace.normalized_difference)}</span><label>舍入容差</label><span>${esc(trace.tolerance)}</span><label>列示规则</label><span>${esc(trace.presentation_rule || '未应用')}</span>` : ''}`;
    fields.append(...provenance.children);
    const section = document.createElement('div');
    section.className = 'detail-section';
    const candidates = result.candidates || [];
    const source = `/api/tasks/${task.id}/source/${result.source_id}`;
    const headings = (result.note_headings || []).map(hit =>
      `<a href="${source}#page=${Number(hit.page)}" target="_blank" rel="noopener">第 ${Number(hit.page)} 页 ${esc(hit.title)}（${esc(hit.scope)}）</a>`
    );
    section.innerHTML = `<h3>附注取数证据</h3>
      ${headings.length ? `<p>附注位置　${headings.join('　')}</p>` : ''}
      ${result.suggested_action ? `<p>${esc(result.suggested_action)}</p>` : ''}
      ${candidates.length ? candidates.map(c => `<div class="evidence">
        <small>${esc(c.table)} · ${esc(c.scope)} · ${esc(c.period)} · ${esc(c.currency)} ${esc(c.unit)}</small>
        <p><strong>${esc(c.label)}　${esc(c.raw_amount)}</strong>　${esc(c.column_semantics)}</p>
        <small>${esc([c.match_basis, c.rejection, c.headers.join(' / ')].filter(Boolean).join(' · '))}</small>
        <a href="${source}#page=${Number(c.page)}" target="_blank" rel="noopener">打开 PDF 第 ${Number(c.page)} 页 ↗</a>
      </div>`).join('') : '<p class="muted">当前没有可展示的金额候选。</p>'}`;
    if (result.candidate_decisions?.length) {
      const decisions = document.createElement('details');
      decisions.innerHTML = `<summary>候选筛选依据（${result.candidate_decisions.length}）</summary>${result.candidate_decisions.map(item => `<p><code>${esc(item.candidate_id)}</code> · ${esc(item.status)} · ${esc(item.reasons.join('、') || '全部约束满足')}</p>`).join('')}</details>`;
      section.append(decisions);
    }    const form = $('reviewForm');
    form.closest('.detail-section').before(section);
    if (result.resolution_status === 'UNRESOLVED') {
      [...form.decision.options].filter(o => ['一致', '不一致'].includes(o.value)).forEach(o => o.remove());
      if (candidates.length) {
        const picker = document.createElement('select');
        picker.name = 'candidate_id';
        picker.setAttribute('aria-label', '复核候选金额');
        picker.add(new Option('记录复核候选（可选）', ''));
        candidates.forEach(c => picker.add(new Option(`第 ${c.page} 页 · ${c.label} · ${c.period || '期间待确认'} · ${c.raw_amount}`, c.id)));
        picker.value = result.review?.candidate_id || '';
        form.insertBefore(picker, form.reviewer);
      }
    }
  }
};

// First-stage extraction view shares the task shell but never renders reconciliation results.
const legacyRender = render;
const legacyRenderRows = renderRows;
const legacyDetail = detail;
const isExtractionTask = () => task?.stage === 'extraction';
const extractionStatusLabel = status => ({ extracted: '已提取', review_required: '待确认', confirmed: '已确认', rejected: '已驳回', '待确认': '待确认' }[status] || status);
const extractionRows = (pendingOnly = false) => {
  const records = task.files.flatMap(file => pendingOnly ? (file.pending_items || []) : [...(file.extractions || []), ...(file.pending_items || [])]);
  const unique = new Map(records.map(record => [`${record.source_id}:${record.id}`, record]));
  const values = [...unique.values()];
  return pendingOnly ? values.filter(record => ['review_required', '待确认'].includes(record.status)) : values;
};
const extractionFilteredRows = () => {
  const search = $('search').value.trim().toLowerCase();
  const status = $('status').value;
  const category = $('category').value;
  const source = $('source').value;
  return extractionRows().filter(record => (!status || record.status === status) && (!category || record.statement === category) && (!source || record.source_id === source) && (!search || [record.id, record.raw_subject, record.standard_concept, record.raw_amount, record.statement, record.source_name].join(' ').toLowerCase().includes(search)));
};
function renderExtraction() {
  const files = task.files;
  const records = extractionRows();
  const pending = extractionRows(true);
  const done = files.filter(file => ['done', 'failed'].includes(file.status)).length;
  $('taskTitle').textContent = files.length === 1 ? files[0].name : `${files.length} 份年报批次`;
  $('taskDate').textContent = task.created.slice(0, 16).replace('T', ' ');
  const regions = files.flatMap(file => file.candidate_regions || []);
  const navigationTargets = files.flatMap(file => file.navigation?.targets || []);
  $('metrics').innerHTML = [['文件进度', `${done}/${files.length}`], ['目录目标', navigationTargets.filter(target => target.status !== 'not_found').length], ['候选区域', regions.length], ['已提取记录', records.length], ['读取缺陷', regions.filter(region => region.issues?.length).length]].map(([label, value]) => `<div class="metric"><small>${label}</small><b>${value}</b></div>`).join('');
  $('files').innerHTML = files.map(file => `<span class="file-pill ${file.status === 'failed' ? 'failed' : ''}" title="${esc(file.error || '')}">${esc(file.name)} · ${file.status === 'done' ? `已解析 ${file.pages || ''} 页` : esc(file.status)}</span>`).join('');
  const selectedCategory = $('category').value, selectedSource = $('source').value;
  const selectedStatus = $('status').value;
  $('status').innerHTML = '<option value="">全部状态</option>' + [...new Set(records.map(record => record.status))].map(value => `<option value="${esc(value)}">${esc(extractionStatusLabel(value))}</option>`).join('');
  $('status').value = selectedStatus;
  $('category').innerHTML = '<option value="">全部报表</option>' + [...new Set(records.map(record => record.statement).filter(Boolean))].map(value => `<option value="${esc(value)}">${esc(value)}</option>`).join('');
  $('category').value = selectedCategory;
  $('source').innerHTML = '<option value="">全部文件</option>' + files.map(file => `<option value="${file.id}">${esc(file.name)}</option>`).join('');
  $('source').value = selectedSource;
  $('ruleCount').textContent = '第一阶段结构化提取';
  $('itemHeading').textContent = '原始科目 / 标准概念';
  $('calculationHeading').textContent = '原始金额 / 规范化值';
  document.querySelector('.analysis-switch').hidden = true;
  $('movementRule').hidden = true;
  $('exportFull').textContent = '结构化 Excel ↓';
  $('exportBatch').textContent = 'JSON ↓';
  $('exportFiltered').textContent = '导出待确认 ↓';
  $('exportPendingJson').hidden = false;
  $('exportPendingJson').textContent = '待确认 JSON ↓';
  $('catalog').innerHTML = files.map(file => {
    const report = file.quality_report || {};
    const unresolved = (file.candidate_regions || []).filter(region => region.issues?.length);
    const summary = `${report.pages_read ?? file.pages ?? 0} 页已读取 · ${report.candidates_found ?? 0} 个候选 · ${report.structures_recovered ?? 0} 个已恢复结构 · ${unresolved.length} 个待复核区域`;
    const navigation = file.navigation || {};
    const navSummary = navigation.status === 'located'
      ? `目录已定位：目录页 ${esc((navigation.toc_pages || []).join('/'))}，财务报告入口印刷页 ${esc((navigation.financial_entry || {}).printed_page ?? '待识别')}，页差 ${esc((navigation.mapping || {}).base_offset ?? '待推导')}，目标 OCR ${esc((navigation.ocr || {}).attempted_pages?.length || 0)} 页`
      : `目录定位：${esc(navigation.status || '未启用')}${navigation.reason ? ` · ${esc(navigation.reason)}` : ''}`;
    const targets = (navigation.targets || []).map(target => `${esc(target.name)} ${target.pdf_start_page ? `PDF ${target.pdf_start_page}–${target.pdf_end_page} 页` : '未定位'}（${esc(target.mapping_method || target.status)}）`).join(' · ');
    const tables = (file.catalog || []).map(item => `${esc(item.name)}（${esc((item.pages || []).join('/'))} 页，${esc((item.periods || []).join('/')) || '期间待识别'}）`).join(' · ');
    const issues = unresolved.map(region => `<div class="muted"><a href="/api/tasks/${task.id}/source/${encodeURIComponent(file.id)}${region.page ? '#page=' + Number(region.page) : ''}" target="_blank" rel="noopener">${region.page ? `第 ${Number(region.page)} 页` : esc(region.location)}</a> · ${esc(region.display_name || region.title || region.statement)} · ${esc(region.issues.join('、'))} · ${esc(region.recovery?.method || region.method)}</div>`).join('');
    const checks = (file.relations || []).map(result => `${esc(result.relation)} ${esc(result.period || '期间待确认')} ${esc(result.scope || '口径待确认')}：${esc(({consistent:'一致', inconsistent:'不一致', not_applicable:'证据不足'})[result.status] || result.status)}${result.reasons?.length ? '（' + esc(result.reasons.join('、')) + '）' : ''}`).join(' · ');
    return `<div><strong>${esc(file.name)}</strong>：${esc(summary)}<div>${esc(navSummary)}</div>${targets ? `<div class="muted">${targets}</div>` : ''}<div>${tables || '尚未确认主报表结构'}</div>${checks ? `<div>${checks}</div>` : ''}${issues}</div>`;
  }).join('');
  renderExtractionRows();
}
function renderExtractionRows() {
  const rows = extractionFilteredRows();
  $('resultCount').textContent = `${rows.length} 条提取记录`;
  $('rows').innerHTML = rows.map(record => { const revised = record.review?.after || {}; return `<tr><td><strong>${esc(record.raw_subject)}</strong><small>${esc(revised.standard_concept ?? record.standard_concept ?? '待匹配')} · ${esc(record.source_name)}</small></td><td>${esc(record.statement)} · ${esc(revised.scope ?? record.scope ?? '口径待识别')}<small>${esc(revised.period ?? record.period ?? '期间待识别')}</small></td><td>${esc(record.raw_amount)}<small>${esc(record.normalized_value ?? '不可规范化')}</small></td><td>${record.page ? `PDF 第 ${record.page} 页` : esc(record.location)}<small>${esc(record.method)} · ${record.confidence}</small></td><td>${tag(extractionStatusLabel(record.status))}</td><td><button class="row-open" data-key="${esc(record.source_id + ':' + record.id)}">查看 ›</button></td></tr>`; }).join('') || '<tr><td colspan="6" class="muted">没有符合条件的提取记录</td></tr>';
  document.querySelectorAll('.row-open').forEach(button => button.onclick = () => extractionDetail(button.dataset.key));
}
function extractionDetail(key) {
  const record = extractionRows().concat(extractionRows(true)).find(item => item.source_id + ':' + item.id === key);
  if (!record) return;
  $('detailCategory').textContent = `${record.statement || '报表待识别'} · ${record.scope || '口径待识别'} · ${record.period || '期间待识别'}`;
  $('detailTitle').textContent = `${record.raw_subject} · ${record.raw_amount}`;
  const source = `/api/tasks/${task.id}/source/${record.source_id}`;
  const revised = record.review?.after || {};
  $('detailBody').innerHTML = `<div class="detail-section"><h3>提取记录 ${tag(extractionStatusLabel(record.status))}</h3><div class="kv"><label>标准概念</label><span>${esc(revised.standard_concept ?? record.standard_concept ?? '待确认')}</span><label>原始科目</label><span>${esc(record.raw_subject)}</span><label>原始金额</label><span>${esc(record.raw_amount)}</span><label>规范化值</label><span>${esc(record.normalized_value ?? '空值，不代表零')}</span><label>报表 / 期间</label><span>${esc(record.statement)} · ${esc(revised.period ?? record.period ?? '待确认')}</span><label>口径 / 单位</label><span>${esc(revised.scope ?? record.scope ?? '待确认')} · ${esc(record.currency)} ${esc(record.unit)}</span><label>匹配依据</label><span>${esc(record.match_basis || '无')}；候选 ${esc(JSON.stringify(record.concept_candidates || []))}</span><label>待确认原因</label><span>${esc((record.pending_reasons || []).join('、') || '—')}</span></div></div><div class="detail-section"><h3>原文证据</h3><div class="evidence"><small>${record.page ? `PDF 第 ${record.page} 页` : esc(record.location)} · ${esc(record.method)} · 置信度 ${record.evidence?.confidence ?? record.confidence}</small><p>${esc(record.evidence?.text || record.evidence?.line || '')}</p><a href="${source}${record.page ? '#page=' + record.page : ''}" target="_blank" rel="noopener">打开原文件 ↗</a></div></div><div class="detail-section"><h3>人工确认</h3><form class="review-form" id="extractionReviewForm"><select name="decision"><option value="confirmed">确认记录</option><option value="rejected">驳回记录</option></select><input name="standard_concept" placeholder="标准概念（可修正）" value="${esc(revised.standard_concept ?? record.standard_concept ?? '')}"><input name="period" placeholder="期间（可修正）" value="${esc(revised.period ?? record.period ?? '')}"><input name="scope" placeholder="口径（可修正）" value="${esc(revised.scope ?? record.scope ?? '')}"><input name="reviewer" placeholder="复核人" required><textarea name="reason" placeholder="确认或修正原因" required></textarea><button class="primary">保存确认</button></form></div>`;
  const form = $('extractionReviewForm');
  form.onsubmit = async event => { event.preventDefault(); const data = Object.fromEntries(new FormData(form)); try { await api(`/api/tasks/${task.id}/extractions/${encodeURIComponent(record.id)}/confirm`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }); $('detailBackdrop').hidden = true; await openTask(task.id); } catch (error) { alert(error.message); } };
  $('detailBackdrop').hidden = false;
}
const rerunButton = document.createElement('button');
rerunButton.type = 'button';
rerunButton.className = 'secondary';
rerunButton.textContent = '重新核对';
rerunButton.title = '生成一份新的核对结果，保留原任务和复核记录';
rerunButton.hidden = true;
$('diagnosticDownload').before(rerunButton);
const reextractButton = document.createElement('button');
reextractButton.type = 'button';
reextractButton.className = 'secondary';
reextractButton.textContent = '重新提取';
reextractButton.title = '生成新的提取任务，保留旧任务以供比较';
reextractButton.hidden = true;
rerunButton.before(reextractButton);
reextractButton.onclick = async () => {
  reextractButton.disabled = true;
  try {
    const created = await api(`/api/tasks/${task.id}/reextract`, { method: 'POST' });
    await openTask(created.id);
  } catch (error) {
    alert(error.message);
  } finally {
    reextractButton.disabled = false;
  }
};
rerunButton.onclick = async () => {
  const originalId = task.id;
  rerunButton.disabled = true;
  try {
    const created = await api(`/api/tasks/${originalId}/rerun`, { method: 'POST' });
    if (current === originalId) await openTask(created.id);
    else await loadTasks();
  } catch (error) {
    alert(error.message);
  } finally {
    rerunButton.disabled = false;
  }
};

const legacyStatusOptions = $('status').innerHTML;
let lastRenderWasExtraction = false;
render = function () {
  const extraction = isExtractionTask();
  rerunButton.hidden = task.status === 'processing';
  reextractButton.hidden = !extraction || task.status === 'processing';
  rerunButton.textContent = extraction ? '运行附注核对' : '重新核对';
  if (extraction) {
    lastRenderWasExtraction = true;
    return renderExtraction();
  }
  if (lastRenderWasExtraction) {
    $('status').innerHTML = legacyStatusOptions;
    lastRenderWasExtraction = false;
  }
  $('exportPendingJson').hidden = false;
  $('exportPendingJson').textContent = '核对 JSON ↓';
  $('exportFull').textContent = '完整底稿 ↓';
  $('exportBatch').textContent = '批次汇总 ↓';
  $('exportFiltered').textContent = '导出当前筛选 ↓';
  $('itemHeading').textContent = activeSection === 'reasonableness' ? '科目' : '检查项';
  $('calculationHeading').textContent = activeSection === 'reasonableness' ? '同比变动率' : '底稿复算';
  $('movementRule').hidden = activeSection !== 'reasonableness';
  document.querySelector('.analysis-switch').hidden = false;
  legacyRender();
};
renderRows = function () { if (isExtractionTask()) return renderExtractionRows(); legacyRenderRows(); };
detail = function (key) { if (isExtractionTask()) return extractionDetail(key); legacyDetail(key); };
const legacyExportHandlers = { exportFull: $('exportFull').onclick, exportFiltered: $('exportFiltered').onclick, exportBatch: $('exportBatch').onclick };
for (const [id, mode] of [['exportFull', 'structured'], ['exportBatch', 'structured'], ['exportFiltered', 'pending']]) {
  $(id).onclick = event => { if (!isExtractionTask()) return legacyExportHandlers[id]?.call(event.currentTarget, event); event.preventDefault(); const format = id === 'exportBatch' ? 'json' : 'xlsx'; location.href = `/api/tasks/${task.id}/export?mode=${mode}&format=${format}`; };
}
$('exportPendingJson').onclick = () => {
  if (task) location.href = `/api/tasks/${task.id}/export?mode=${isExtractionTask() ? 'pending' : 'full'}&format=json`;
};
const renderWithMetadata = render;
render = function () {
  renderWithMetadata();
  $('noteTreeDownload').href = `/api/tasks/${task.id}/note-tree`;
  $('taskComparison').hidden = !task.parent_task_id;
  if (task.parent_task_id) $('taskComparison').href = `/api/tasks/${task.id}/comparison`;
  const version = task.generated_version || '未知';
  const history = task.historical ? ' · 历史结果，建议重新核对' : '';
  const parent = task.parent_task_id ? `<button type="button" id="parentTaskLink" class="secondary">查看来源任务</button>` : '';
  $('taskVersion').innerHTML = `结果生成版本 ${esc(version)} · 当前版本 ${esc(task.current_version || '未知')} · 生成时间 ${esc(task.created || '未知')}${history} ${parent}`;
  if (task.parent_task_id) $('parentTaskLink').onclick = async () => {
    try { await openTask(task.parent_task_id); }
    catch (error) { alert('历史任务已清理'); }
  };
};

const detailWithNumber = detail;
detail = function (key) {
  detailWithNumber(key);
  const records = isExtractionTask() ? extractionRows() : task.files.flatMap(file => file.results || []);
  const displayNumber = checkNumbers(records).get(key);
  if (displayNumber) $('detailCategory').textContent = `编号 ${displayNumber} · ${$('detailCategory').textContent}`;
};

const cleanupBackdrop = $('cleanupBackdrop');
const cleanupList = $('cleanupList');
const cleanupReport = $('cleanupReport');
const cleanupEligible = item => item.status !== 'processing' && item.status !== 'queued' && item.files.every(file => !['processing', 'queued'].includes(file.status));
async function showCleanup(message = '') {
  const entries = (await api('/api/tasks')).filter(cleanupEligible);
  cleanupReport.textContent = message;
  $('cleanupAll').checked = false;
  cleanupList.innerHTML = entries.map(item => `<label class="cleanup-item"><input type="checkbox" value="${item.id}"><span><strong>${esc(item.files.map(file => file.name).join('、'))}</strong><small>${esc(item.created)} · ${item.closed ? '已关闭' : '已完成'} · ${item.has_reviews ? '含人工复核' : '无人工复核'}</small></span></label>`).join('') || '<p class="muted">没有可清理的历史任务</p>';
  $('confirmCleanup').disabled = !entries.length;
  cleanupBackdrop.hidden = false;
}
$('cleanupTasks').onclick = () => showCleanup().catch(error => alert(error.message));
$('closeCleanup').onclick = () => { cleanupBackdrop.hidden = true; };
cleanupBackdrop.onclick = event => { if (event.target === cleanupBackdrop) cleanupBackdrop.hidden = true; };
$('cleanupAll').onchange = event => cleanupList.querySelectorAll('input[type="checkbox"]').forEach(input => { input.checked = event.target.checked; });
$('confirmCleanup').onclick = async () => {
  const ids = [...cleanupList.querySelectorAll('input:checked')].map(input => input.value);
  if (!ids.length) { cleanupReport.textContent = '请先选择任务'; return; }
  if (!confirm(`确定删除 ${ids.length} 个历史任务及其中的人工复核记录？此操作无法恢复。`)) return;
  try {
    const report = await api('/api/tasks/cleanup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }) });
    cleanupReport.textContent = `已删除 ${report.deleted.length}，跳过 ${report.skipped.length}，失败 ${report.failed.length}`;
    if (report.deleted.includes(current)) {
      if (timer) clearTimeout(timer);
      current = null; task = null;
      $('work').hidden = true; $('empty').hidden = false;
    }
    await loadTasks();
    if (!report.skipped.length && !report.failed.length) cleanupBackdrop.hidden = true;
    else await showCleanup(cleanupReport.textContent);
  } catch (error) { cleanupReport.textContent = error.message; }
};
