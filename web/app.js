let current=null, task=null, timer=null, showClosed=false;
let activeSection = 'reconciliation';
const analysisSection = result => result.engine === '同比变动筛查' ? 'reasonableness' : 'reconciliation';
const sectionResults = () => task.files.flatMap(file => file.results || []).filter(result => analysisSection(result) === activeSection);
// Number the complete task before filtering so every result keeps its number.
const checkNumbers = records => new Map(records.map((record, index) => [record.source_id + ':' + record.id, index + 1]));
const resultNumbers = () => checkNumbers(task.files.flatMap(file => file.results || []));
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(url,options){const r=await fetch(url,options);if(!r.ok){let e=await r.json().catch(()=>({error:r.statusText}));throw Error(e.error||r.statusText)}return r.json()}
function qs(){
  const params = new URLSearchParams({section: activeSection});
  for (const id of ['status', 'category']) if ($(id).value) params.set(id, $(id).value);
  if ($('source').value) params.set('source_id', $('source').value);
  const search = $('search').value.trim();
  if (search) params.set('q', search);
  return params;
}
async function loadTasks(){let all=await api('/api/tasks'),list=all.filter(t=>Boolean(t.closed)===showClosed);$('taskListTitle').textContent=showClosed?'已关闭':'分析';$('toggleClosed').textContent=showClosed?'返回分析':'已关闭';$('toggleClosed').title=showClosed?'返回打开的分析':'查看已关闭的分析';$('tasks').innerHTML=list.map(t=>`<div class="task-row ${t.closed?'closed':''}"><button class="task ${t.id===current?'active':''}" data-id="${t.id}"><strong>${esc(t.files.map(f=>f.name).join('、'))}</strong><small>${esc(t.created.slice(0,10))} · ${t.files.length} 个文件 · ${t.status==='processing'?'处理中':t.status==='partial'?'部分文件未完成':'已完成'} · 结果 ${esc(t.generated_version||'未知')}${t.historical?' · 历史结果':''}</small></button>${t.status==='processing'&&!t.closed?'':`<button class="task-action" data-task-action="${t.closed?'reopen':'close'}" data-id="${t.id}" title="${t.closed?'重新打开分析':'关闭分析'}" aria-label="${t.closed?'重新打开分析':'关闭分析'}">${t.closed?'↶':'×'}</button>`}</div>`).join('')||`<div class="aside-foot">${showClosed?'没有已关闭的分析':'没有打开的分析'}</div>`;document.querySelectorAll('.task[data-id]').forEach(b=>b.onclick=()=>openTask(b.dataset.id));document.querySelectorAll('.task-action').forEach(b=>b.onclick=()=>changeTaskState(b.dataset.id,b.dataset.taskAction));if(!current&&!showClosed&&list.length)openTask(list[0].id)}
async function changeTaskState(id,action){try{await api(`/api/tasks/${id}/${action}`,{method:'POST'});if(action==='reopen'){showClosed=false;await openTask(id);return}if(current===id){current=null;task=null;$('work').hidden=true;$('empty').hidden=false}await loadTasks()}catch(e){alert(e.message)}}
async function openTask(id){current=id;task=await api('/api/tasks/'+id);$('empty').hidden=true;$('work').hidden=false;render();await loadTasks();if(timer)clearTimeout(timer);if(task.status==='processing')timer=setTimeout(()=>openTask(id),2000)}
function render(){let f=task.files,all=sectionResults(),done=f.filter(x=>['done','failed','unsupported'].includes(x.status)).length; $('taskTitle').textContent=f.length===1?f[0].name:`${f.length} 份年报批次`;$('taskDate').textContent=task.created.slice(0,16).replace('T',' ');let counts={};all.forEach(r=>counts[r.status]=(counts[r.status]||0)+1);$('metrics').innerHTML=[['文件进度',`${done}/${f.length}`],['检查项',all.length],['待人工复核',counts['待人工复核']||0],['无法提取',counts['无法提取']||0]].map(([a,b])=>`<div class="metric"><small>${a}</small><b>${b}</b></div>`).join('');$('files').innerHTML=f.map(x=>{let status=x.status==='done'?'已解析 '+x.pages+' 页':x.status==='failed'?'失败: '+x.error:x.status==='unsupported'?'暂未适配':x.status==='processing'?'解析中':'等待中';return `<span class="file-pill ${['failed','unsupported'].includes(x.status)?'failed':''}" title="${esc(x.error||'')}">${esc(x.name)} · ${esc(status)}</span>`}).join('');let category=$('category').value,source=$('source').value;$('category').innerHTML='<option value="">全部类别</option>'+[...new Set(all.map(r=>r.category))].map(x=>`<option>${esc(x)}</option>`).join('');$('category').value=category;$('source').innerHTML='<option value="">全部文件</option>'+f.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('');$('source').value=source;renderRows()}
function filtered(){
  const params = qs();
  const search = params.get('q')?.toLowerCase();
  return sectionResults().filter(result =>
    ['status', 'category', 'source_id'].every(field => !params.get(field) || result[field] === params.get(field))
    && (!search || [result.id, result.description, result.scope, result.source_name, result.template_note].join(' ').toLowerCase().includes(search))
  );
}
function tag(s){return `<span class="tag ${s==='一致'?'verified':s==='不一致'?'bad':s==='无法提取'||s==='不适用'?'missing':''}">${esc(s)}</span>`}
function renderRows(){let rows=filtered(),numbers=resultNumbers();$('resultCount').textContent=`${rows.length} 条结果`;$('rows').innerHTML=rows.map(r=>`<tr><td class="check-number">${numbers.get(r.source_id+':'+r.id)}</td><td><strong>${esc(r.id)} · ${esc(r.description)}</strong><small>${esc(r.source_name)} · ${esc(r.category)}</small></td><td>${esc(r.scope)}</td><td>${r.calculated===null?'<span class="muted">不可复算</span>':esc(r.calculated)}<small>模板值 ${esc(r.template_calculated)}</small></td><td>${r.evidence_count?`${r.evidence_count} 处数字命中`:'<span class="muted">未定位</span>'}</td><td>${tag(r.status)}</td><td><button class="row-open" data-key="${esc(r.source_id+':'+r.id)}">查看 ›</button></td></tr>`).join('')||'<tr><td colspan="7" class="muted">没有符合条件的结果</td></tr>';document.querySelectorAll('.row-open').forEach(b=>b.onclick=()=>detail(b.dataset.key))}
function detail(key){let r=task.files.flatMap(f=>f.results||[]).find(x=>x.source_id+':'+x.id===key);if(!r)return;$('detailCategory').textContent=r.category+' · '+r.scope;$('detailTitle').textContent=r.id+' · '+r.description;let source=`/api/tasks/${task.id}/source/${r.source_id}`;$('detailBody').innerHTML=`<div class="detail-section"><h3>检查结果 ${tag(r.status)}</h3><div class="kv"><label>来源文件</label><span>${esc(r.source_name)}</span><label>范表公式</label><span>${esc(r.formula)}</span><label>范表计算值</label><span>${esc(r.template_calculated)}</span><label>范表披露值</label><span>${esc(r.template_disclosed)}</span><label>底稿复算值</label><span>${esc(r.calculated??'不可复算')}</span><label>复算差异</label><span>${esc(r.arithmetic_difference??'—')}</span><label>范表预期</label><span>${esc(r.template_status)}</span><label>原有说明</label><span>${esc(r.template_note||'—')}</span></div></div><div class="detail-section"><h3>原文数字定位</h3><p class="muted">数字命中仅用于定位，需核对科目、期间和报表口径。</p>${r.evidence.length?r.evidence.map(h=>`<div class="evidence"><small>${h.page?'PDF 第 '+h.page+' 页':'DOCX 文本'} · ${esc(h.method)} · 置信度 ${h.confidence}</small><p>${esc(h.text)}</p><a href="${source}${h.page?'#page='+h.page:''}" target="_blank" rel="noopener">打开原文件 ↗</a></div>`).join(''):'<p class="muted">未找到范表披露值的数字命中。</p>'}</div><div class="detail-section"><h3>人工复核</h3><form class="review-form" id="reviewForm"><select name="decision"><option>待人工复核</option><option>一致</option><option>不一致</option><option>已解释/待确认</option></select><input name="reviewer" placeholder="复核人" required value="${esc(r.review?.reviewer||'')}"><textarea name="reason" placeholder="复核原因和处理意见" required>${esc(r.review?.reason||'')}</textarea><button class="primary">保存复核</button></form>${r.review?`<p class="muted">最近复核：${esc(r.review.time)}</p>`:''}</div>`;let form=$('reviewForm');form.decision.value=r.review?.decision||'待人工复核';form.onsubmit=async e=>{e.preventDefault();let data=Object.fromEntries(new FormData(form));try{await api(`/api/tasks/${task.id}/results/${encodeURIComponent(key)}/review`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});$('detailBackdrop').hidden=true;await openTask(task.id)}catch(err){alert(err.message)}};$('detailBackdrop').hidden=false}
async function upload(input){
  const files=[...input.files].filter(f=>/\.(pdf|docx|doc)$/i.test(f.name));
  if(!files.length){$('uploadError').textContent='没有可导入的 PDF、DOCX 或 DOC 文件';return}
  const created=[], errors=[];
  try{
    for(let index=0;index<files.length;index++){
      const file=files[index];
      $('uploadError').textContent=`正在创建任务 ${index+1}/${files.length}：${file.name}`;
      const data=new FormData;
      data.append('files',file,file.name);
      try{created.push(await api('/api/tasks',{method:'POST',body:data}))}
      catch(error){errors.push(`${file.name}：${error.message}`)}
    }
    input.value='';
    $('uploadError').textContent=errors.join('；');
    if(created.length) await openTask(created[0].id);
  }catch(e){$('uploadError').textContent=e.message;alert(e.message)}
}for(let id of ['fileInput','folderInput','moreInput'])$(id).onchange=e=>upload(e.target);$('newBtn').onclick=()=>{current=null;task=null;$('work').hidden=true;$('empty').hidden=false;document.querySelectorAll('.task').forEach(b=>b.classList.remove('active'))};$('toggleClosed').onclick=()=>{showClosed=!showClosed;loadTasks().catch(e=>$('uploadError').textContent=e.message)};for(let id of ['search','status','category','source'])$(id).addEventListener(id==='search'?'input':'change',()=>task&&renderRows());$('closeDetail').onclick=()=>{$('detailBackdrop').hidden=true};$('detailBackdrop').onclick=e=>{if(e.target===$('detailBackdrop'))$('detailBackdrop').hidden=true};for(let [id,mode] of [['exportFull','full'],['exportFiltered','filtered'],['exportBatch','batch']])$(id).onclick=()=>{if(task)location.href=`/api/tasks/${task.id}/export?mode=${mode}&${qs()}`};loadTasks().catch(e=>$('uploadError').textContent=e.message);
