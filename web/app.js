let current = null, task = null, timer = null, showClosed = false;
let activeSection = 'reconciliation';
const detailCache = new Map();
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(url, options) {
  return window.WorkbenchAPI.request(url, options);
}
const resultItems = () => task?.results || [];
const itemStatus = item => item.reviewStatus && item.reviewStatus !== '待复核' ? item.reviewStatus : item.conclusion;
const sectionResults = () => resultItems().filter(item => item.section === activeSection);
const checkNumbers = records => new Map(records.map((record, index) => [record.key, record.number ?? index + 1]));
const resultNumbers = () => checkNumbers(resultItems());
function qs() {
  const params = new URLSearchParams({section: activeSection});
  for (const id of ['status', 'category']) if ($(id).value) params.set(id, $(id).value);
  if ($('source').value) params.set('source_id', $('source').value);
  const search = $('search').value.trim();
  if (search) params.set('q', search);
  return params;
}
function mergedTask(raw, view) {
  const rawFiles = new Map(((raw && raw.files) || []).map(file => [file.id, file]));
  return {
    ...raw, ...view,
    id: view.taskId,
    created: view.created || raw.created,
    updated: view.updated || raw.updated,
    status: view.status,
    stage: view.stage,
    generated_version: view.generatedVersion,
    current_version: view.currentVersion,
    historical: view.historical,
    parent_task_id: view.parentTaskId,
    closed: view.closed,
    warnings: view.warnings || [],
    files: (view.sources || []).map(source => ({
      ...source,
      ...(rawFiles.get(source.id) || {}),
      catalog: source.catalog || [],
      id: source.id, name: source.name, status: source.status,
    })),
    results: view.results || [],
    coverage: view.coverage || [],
    summary: view.summary || {},
  };
}
async function loadTasks() {
  const all = await api('/api/tasks');
  const list = all.filter(item => Boolean(item.closed) === showClosed);
  $('taskListTitle').textContent = showClosed ? '已关闭' : '分析';
  $('toggleClosed').textContent = showClosed ? '返回分析' : '已关闭';
  $('toggleClosed').title = showClosed ? '返回打开的分析' : '查看已关闭的分析';
  $('tasks').innerHTML = list.map(item => `<div class="task-row ${item.closed?'closed':''}"><button class="task ${item.id===current?'active':''}" data-id="${item.id}"><strong>${esc(item.files.map(file=>file.name).join('、'))}</strong><small>${esc((item.created||'').slice(0,10))} · ${item.files.length} 个文件 · ${item.status==='processing'?'处理中':item.status==='partial'?'部分文件未完成':'已完成'} · 结果 ${esc(item.generated_version||'未知')}${item.historical?' · 历史结果':''}</small></button>${item.status==='processing'&&!item.closed?'':`<button class="task-action" data-task-action="${item.closed?'reopen':'close'}" data-id="${item.id}" title="${item.closed?'重新打开分析':'关闭分析'}" aria-label="${item.closed?'重新打开分析':'关闭分析'}">${item.closed?'↶':'×'}</button>`}</div>`).join('') || `<div class="aside-foot">${showClosed?'没有已关闭的分析':'没有打开的分析'}</div>`;
  document.querySelectorAll('.task[data-id]').forEach(button => button.onclick = () => openTask(button.dataset.id));
  document.querySelectorAll('.task-action').forEach(button => button.onclick = () => changeTaskState(button.dataset.id, button.dataset.taskAction));
  if (!current && !showClosed && list.length) openTask(list[0].id);
}
async function changeTaskState(id, action) {
  try {
    await api(`/api/tasks/${id}/${action}`, {method: 'POST'});
    if (action === 'reopen') { showClosed = false; await openTask(id); return; }
    if (current === id) { current = null; task = null; $('work').hidden = true; $('empty').hidden = false; }
    await loadTasks();
  } catch (error) { alert(error.message); }
}
async function openTask(id) {
  current = id;
  const view = await api(`/api/tasks/${id}/view`);
  // Reconciliation and list/detail rendering use only the stable ViewModel.
  // Raw task JSON is needed exclusively by the advanced extraction workbench.
  const raw = view.stage === 'extraction' ? await api('/api/tasks/' + id) : {};
  task = mergedTask(raw, view);
  detailCache.clear();
  $('empty').hidden = true; $('work').hidden = false;
  render();
  await loadTasks();
  if (timer) clearTimeout(timer);
  if (task.status === 'processing') timer = setTimeout(() => openTask(id), 2000);
}
function render() {
  const files = task.files, all = sectionResults();
  const done = files.filter(file => ['done','failed','unsupported'].includes(file.status)).length;
  $('taskTitle').textContent = files.length === 1 ? files[0].name : `${files.length} 份年报批次`;
  $('taskDate').textContent = (task.created || '').slice(0, 16).replace('T', ' ');
  const counts = {};
  all.forEach(item => counts[itemStatus(item)] = (counts[itemStatus(item)] || 0) + 1);
  $('metrics').innerHTML = [['文件进度',`${done}/${files.length}`],['检查项',all.length],['待人工复核',counts['待人工复核']||counts['待复核']||0],['无法提取',counts['无法提取']||0]].map(([label,value]) => `<div class="metric"><small>${label}</small><b>${value}</b></div>`).join('');
  $('files').innerHTML = files.map(file => {
    const status = file.status === 'done' ? `已解析 ${file.pages || ''} 页` : file.status === 'failed' ? `失败: ${file.error}` : file.status === 'unsupported' ? '暂未适配' : file.status === 'processing' ? '解析中' : '等待中';
    return `<span class="file-pill ${['failed','unsupported'].includes(file.status)?'failed':''}" title="${esc(file.error||'')}">${esc(file.name)} · ${esc(status)}</span>`;
  }).join('');
  const category = $('category').value, source = $('source').value;
  $('category').innerHTML = '<option value="">全部类别</option>' + [...new Set(all.map(item => item.category))].map(value => `<option>${esc(value)}</option>`).join('');
  $('category').value = category;
  $('source').innerHTML = '<option value="">全部文件</option>' + files.map(file => `<option value="${file.id}">${esc(file.name)}</option>`).join('');
  $('source').value = source;
  renderRows();
}
function filtered() {
  const params = qs();
  const search = params.get('q')?.toLowerCase();
  return sectionResults().filter(item =>
    ['status', 'category'].every(field => !params.get(field) || (field === 'status' ? itemStatus(item) === params.get(field) : item.category === params.get(field)))
    && (!params.get('source_id') || item.source.id === params.get('source_id'))
    && (!search || [item.key,item.legacyId,item.title,item.description,item.scopePeriod,item.source.name,item.reviewStatus].join(' ').toLowerCase().includes(search))
  );
}
function tag(status) {
  return `<span class="tag ${status==='一致'?'verified':status==='不一致'?'bad':status==='无法提取'||status==='不适用'?'missing':''}">${esc(status)}</span>`;
}
function renderRows() {
  const rows = filtered();
  $('resultCount').textContent = `${rows.length} 条结果`;
  $('rows').innerHTML = rows.map(item => `<tr><td class="check-number">${item.number}</td><td><strong>${esc(item.legacyId)} · ${esc(item.title)}</strong><small>${esc(item.source.name)} · ${esc(item.category)}</small></td><td>${esc(item.scopePeriod)}</td><td>${item.values?.calculated===null?'<span class="muted">不可复算</span>':esc(item.values?.calculated)}<small>${item.section==='reasonableness'?'披露值':'模板值'} ${esc(item.values?.disclosed)}</small></td><td>${item.evidenceCount?`${item.evidenceCount} 处数字命中`:'<span class="muted">未定位</span>'}</td><td>${tag(itemStatus(item))}</td><td><button class="row-open" data-key="${esc(item.key)}">查看 ›</button></td></tr>`).join('') || '<tr><td colspan="7" class="muted">没有符合条件的结果</td></tr>';
  document.querySelectorAll('.row-open').forEach(button => button.onclick = () => detail(button.dataset.key));
}
async function loadResultDetail(key) {
  if (!detailCache.has(key)) detailCache.set(key, await api(`/api/tasks/${task.id}/view/results/${encodeURIComponent(key)}`));
  return detailCache.get(key);
}
async function detail(key) {
  const item = resultItems().find(record => record.key === key);
  if (!item) return;
  const result = await loadResultDetail(key);
  $('detailCategory').textContent = `${item.category} · ${item.scopePeriod} · 编号 ${item.number}`;
  $('detailTitle').textContent = `${item.legacyId} · ${item.title}`;
  const source = `/api/tasks/${task.id}/source/${item.source.id}`;
  const evidence = result.evidence || [];
  const review = result.review || {};
  $('detailBody').innerHTML = `<div class="detail-section"><h3>检查结果 ${tag(itemStatus(item))}</h3><div class="kv"><label>来源文件</label><span>${esc(item.source.name)}</span><label>检查关系</label><span>${esc(result.formula||'—')}</span><label>计算值</label><span>${esc(result.calculated??'不可复算')}</span><label>披露值</label><span>${esc(result.disclosed??'—')}</span><label>差异</label><span>${esc(result.difference??'—')}</span><label>原始结论</label><span>${esc(item.conclusion)}</span><label>复核状态</label><span>${esc(item.reviewStatus)}</span></div></div><div class="detail-section"><h3>原文数字定位</h3><p class="muted">数字命中仅用于定位，需核对科目、期间和报表口径。</p>${evidence.length?evidence.map(hit => `<div class="evidence"><small>${hit.page?'PDF 第 '+hit.page+' 页':'DOCX 文本'} · ${esc(hit.method)} · 置信度 ${esc(hit.confidence)}</small><p>${esc(hit.text)}</p><a href="${source}${hit.page?'#page='+hit.page:''}" target="_blank" rel="noopener">打开原文件 ↗</a></div>`).join(''):'<p class="muted">未找到原文数字命中。</p>'}</div><div class="detail-section"><h3>人工复核</h3><form class="review-form" id="reviewForm"><select name="decision"><option>待人工复核</option><option>一致</option><option>不一致</option><option>已解释/待确认</option></select><input name="reviewer" placeholder="复核人" required value="${esc(review.reviewer||'')}"><textarea name="reason" placeholder="复核原因和处理意见" required>${esc(review.reason||'')}</textarea><button class="primary">保存复核</button></form>${review.time?`<p class="muted">最近复核：${esc(review.time)}</p>`:''}</div>`;
  const form = $('reviewForm');
  form.decision.value = review.decision || '待人工复核';
  if (result.metadata?.resolution_status === 'UNRESOLVED') {
    [...form.decision.options].filter(option => ['一致','不一致'].includes(option.value)).forEach(option => option.remove());
    if (result.candidates?.length) {
      const picker = document.createElement('select');
      picker.name = 'candidate_id';
      picker.add(new Option('记录复核候选（可选）', ''));
      result.candidates.forEach(candidate => picker.add(new Option(`第 ${candidate.page} 页 · ${candidate.label} · ${candidate.period || '期间待确认'} · ${candidate.raw_amount}`, candidate.id)));
      picker.value = review.candidateId || '';
      form.insertBefore(picker, form.reviewer);
    }
  }
  form.onsubmit = async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    try {
      await api(`/api/tasks/${task.id}/results/${encodeURIComponent(key)}/review`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      $('detailBackdrop').hidden = true;
      detailCache.clear();
      await openTask(task.id);
    } catch (error) { alert(error.message); }
  };
  $('detailBackdrop').hidden = false;
}
async function upload(input) {
  const files = [...input.files].filter(file => /\.(pdf|docx|doc)$/i.test(file.name));
  if (!files.length) { $('uploadError').textContent = '没有可导入的 PDF、DOCX 或 DOC 文件'; return; }
  const created = [], errors = [];
  try {
    for(let index=0;index<files.length;index++) {
      const file = files[index];
      $('uploadError').textContent = `正在创建任务 ${index+1}/${files.length}：${file.name}`;
      const data = new FormData;
      data.append('files',file,file.name);
      try { created.push(await api('/api/tasks',{method:'POST',body:data})) }
      catch (error) { errors.push(`${file.name}：${error.message}`) }
    }
    input.value = '';
    $('uploadError').textContent = errors.join('；');
    if (created.length) await openTask(created[0].id);
  } catch (error) { $('uploadError').textContent = error.message; alert(error.message); }
}
for(let id of ['fileInput','folderInput','moreInput'])$(id).onchange=e=>upload(e.target);
$('newBtn').onclick = () => { current=null; task=null; $('work').hidden=true; $('empty').hidden=false; document.querySelectorAll('.task').forEach(button=>button.classList.remove('active')); };
$('toggleClosed').onclick = () => { showClosed=!showClosed; loadTasks().catch(error=>$('uploadError').textContent=error.message); };
for (const id of ['search','status','category','source']) $(id).addEventListener(id==='search'?'input':'change', () => task && renderRows());
$('closeDetail').onclick = () => { $('detailBackdrop').hidden=true; };
$('detailBackdrop').onclick = event => { if (event.target === $('detailBackdrop')) $('detailBackdrop').hidden=true; };
for (const [id, mode] of [['exportFull','full'],['exportFiltered','filtered'],['exportBatch','batch']]) $(id).onclick = () => { if (task) location.href = `/api/tasks/${task.id}/export?mode=${mode}&${qs()}`; };
loadTasks().catch(error => $('uploadError').textContent = error.message);
