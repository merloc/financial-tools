import {
  changeTaskState, cleanupTasks, clearTaskSelection, loadExtractionDetail,
  loadExtractionView, loadResultDetail, loadTaskSummaries, loadTaskView,
  reextractTask, rerunTask, saveExtractionDecision, saveReview, state, uploadTask,
} from './task_store.js';
import {$, esc} from './utils.js';
import {itemStatus, resultItems, sectionResults} from './selectors.js';
import {renderTaskList} from './renderers/task_list.js';
import {renderCompleteness, renderResultTable, renderTaskCatalog} from './renderers/result_table.js';
import {renderDetail} from './renderers/detail_panel.js';
import {renderExtraction as renderExtractionPage, renderExtractionDetail} from './renderers/extraction_view.js';

const elements = {
  tasks: $('tasks'), taskListTitle: $('taskListTitle'), toggleClosed: $('toggleClosed'),
  empty: $('empty'), work: $('work'), taskTitle: $('taskTitle'), taskDate: $('taskDate'),
  metrics: $('metrics'), files: $('files'), catalog: $('catalog'), completeness: $('completeness'), resultCount: $('resultCount'),
  rows: $('rows'), category: $('category'), source: $('source'), status: $('status'),
  search: $('search'), movementRule: $('movementRule'), itemHeading: $('itemHeading'),
  calculationHeading: $('calculationHeading'), analysisSwitch: document.querySelector('.analysis-switch'),
  levelSwitch: $('levelSwitch'),
  taskVersion: $('taskVersion'), taskConfig: $('taskConfig'), taskWarnings: $('taskWarnings'),
  detailBackdrop: $('detailBackdrop'), detailCategory: $('detailCategory'),
  detailTitle: $('detailTitle'), detailBody: $('detailBody'),
  exportFull: $('exportFull'), exportFiltered: $('exportFiltered'),
  exportBatch: $('exportBatch'), exportPendingJson: $('exportPendingJson'),
  diagnosticDownload: $('diagnosticDownload'), parentTaskLink: null,
};
const baseStatusOptions = elements.status.innerHTML;
const detailElements = {
  category: elements.detailCategory, title: elements.detailTitle,
  body: elements.detailBody, backdrop: elements.detailBackdrop,
};
let rerunButton = null;
let reextractButton = null;

function queryParams() {
  const params = new URLSearchParams({section: state.activeSection});
  if (state.activeLevel) params.set('level', state.activeLevel);
  for (const id of ['status', 'category']) {
    if (elements[id].value) params.set(id, elements[id].value);
  }
  if (elements.source.value) params.set('source_id', elements.source.value);
  const search = elements.search.value.trim();
  if (search) params.set('q', search);
  return params;
}

const LEVEL_META = {
  L1: {label: 'L1 主表内部', item: '检查项', calculation: '合计复核', disclosed: '合计值'},
  L2: {label: 'L2 主表到附注', item: '主表项目与附注', calculation: '附注金额 vs 主表', disclosed: '主表值'},
  L3: {label: 'L3 附注内部', item: '附注合计项目', calculation: '明细合计 vs 汇总', disclosed: '汇总值'},
};

function availableSections(task) {
  return task.availableSections?.length
    ? task.availableSections
    : [
      {id: 'reconciliation', label: '数字核对', levels: []},
      {id: 'reasonableness', label: '合理性分析', levels: []},
    ];
}

function activeSectionMeta(task = state.task) {
  const sections = availableSections(task);
  return sections.find(section => section.id === state.activeSection) || sections[0];
}

function ensureActiveSection(task) {
  const sections = availableSections(task);
  if (!sections.some(section => section.id === state.activeSection)) {
    state.activeSection = sections[0]?.id || 'reconciliation';
  }
  const levels = activeSectionMeta(task)?.levels || [];
  if (levels.length) {
    if (!levels.includes(state.activeLevel)) state.activeLevel = levels[0];
  } else {
    state.activeLevel = '';
  }
}

function renderSectionSwitches(task) {
  const sections = availableSections(task);
  elements.analysisSwitch.innerHTML = sections.map(section =>
    `<button type="button" data-section="${esc(section.id)}" aria-pressed="${section.id === state.activeSection}">${esc(section.label)}</button>`
  ).join('') + '<span id="resultCount" aria-live="polite"></span>';
  elements.resultCount = $('resultCount');
  elements.analysisSwitch.querySelectorAll('[data-section]').forEach(button => {
    button.onclick = () => {
      if (!state.task || state.task.stage === 'extraction') return;
      if (button.dataset.section === state.activeSection) return;
      state.activeSection = button.dataset.section;
      ensureActiveSection(state.task);
      renderReconciliation();
    };
  });
  const levels = activeSectionMeta(task)?.levels || [];
  elements.levelSwitch.hidden = levels.length === 0;
  elements.levelSwitch.innerHTML = levels.map(level => {
    const meta = LEVEL_META[level] || {label: level};
    return `<button type="button" data-level="${esc(level)}" aria-pressed="${level === state.activeLevel}">${esc(meta.label)}</button>`;
  }).join('');
  elements.levelSwitch.querySelectorAll('[data-level]').forEach(button => {
    button.onclick = () => {
      if (button.dataset.level === state.activeLevel) return;
      state.activeLevel = button.dataset.level;
      renderReconciliation();
    };
  });
}

function currentSectionMeta() {
  if (state.activeLevel) return LEVEL_META[state.activeLevel] || {};
  return {disclosed: state.activeSection === 'reasonableness' ? '披露值' : '模板值'};
}

function exportUrl(mode, format = 'xlsx') {
  return `/api/tasks/${state.current}/export?mode=${mode}&${queryParams()}&format=${format}`;
}

function renderMetadata() {
  const task = state.task;
  elements.diagnosticDownload.href = `/api/tasks/${task.taskId}/diagnostics`;
  const history = task.historical ? ' · 历史结果，建议重新核对' : '';
  elements.taskVersion.innerHTML = `结果生成版本 ${esc(task.generatedVersion || '未知')} · 当前版本 ${esc(task.currentVersion || '未知')} · 生成时间 ${esc(task.created || '未知')}${history} ${task.parentTaskId ? '<button type="button" id="parentTaskLink" class="secondary">查看来源任务</button>' : ''}`;
  elements.taskConfig.textContent = `术语库 ${task.vocabularyVersion || '未知'} · schema ${task.terminologySchemaVersion || task.terminologyVersion || '未知'} · ${task.terminologyPath || '路径未知'} · SHA-256 ${task.terminologyDigest || '未知'}`;
  const warnings = [...(task.warnings || [])];
  for (const source of task.sources || []) {
    if (source.status === 'done' && !(source.catalog || []).length && source.analysisWarning) {
      warnings.push(`${source.name}：${source.analysisWarning}`);
    }
  }
  elements.taskWarnings.hidden = warnings.length === 0;
  elements.taskWarnings.textContent = warnings.join('；');
  if (task.parentTaskId) {
    elements.parentTaskLink = $('parentTaskLink');
    elements.parentTaskLink.onclick = async () => {
      try { await openTask(task.parentTaskId); }
      catch { alert('历史任务已清理'); }
    };
  }
}

function setButtonsForReconciliation() {
  elements.analysisSwitch.hidden = false;
  elements.status.innerHTML = baseStatusOptions;
  elements.exportFull.textContent = '完整底稿 ↓';
  elements.exportBatch.textContent = '批次汇总 ↓';
  elements.exportFiltered.textContent = '导出当前筛选 ↓';
  elements.exportPendingJson.textContent = '核对 JSON ↓';
  elements.exportPendingJson.hidden = false;
  const meta = currentSectionMeta();
  elements.itemHeading.textContent = state.activeSection === 'reasonableness' ? '科目' : (meta.item || '检查项');
  elements.calculationHeading.textContent = state.activeSection === 'reasonableness'
    ? '同比变动率'
    : (meta.calculation || '底稿复算');
  elements.movementRule.hidden = state.activeSection !== 'reasonableness';
  document.querySelectorAll('[data-section]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.section === state.activeSection));
  });
}

function renderReconciliation() {
  const task = state.task;
  ensureActiveSection(task);
  renderSectionSwitches(task);
  const all = sectionResults(task, state.activeSection, state.activeLevel);
  const done = task.sources.filter(source => ['done', 'failed', 'unsupported'].includes(source.status)).length;
  const counts = {};
  all.forEach(item => { counts[itemStatus(item)] = (counts[itemStatus(item)] || 0) + 1; });
  elements.taskTitle.textContent = task.sources.length === 1 ? task.sources[0].name : `${task.sources.length} 份年报批次`;
  elements.taskDate.textContent = (task.created || '').slice(0, 16).replace('T', ' ');
  elements.metrics.innerHTML = [
    ['文件进度', `${done}/${task.sources.length}`],
    ['检查项', all.length],
    ['待人工复核', counts['待人工复核'] || counts['待复核'] || 0],
    ['无法提取', counts['无法提取'] || 0],
  ].map(([label, value]) => `<div class="metric"><small>${label}</small><b>${value}</b></div>`).join('');
  elements.files.innerHTML = task.sources.map(source => {
    const progress = source.progress || {};
    const queue = task.queue || {};
    const terminal = ['done', 'failed', 'unsupported'].includes(source.status);
    const percent = terminal ? 100 : Math.max(0, Math.min(100, Number(progress.percent) || 0));
    const status = source.status === 'done'
      ? `已解析 ${source.pages || ''} 页`
      : source.status === 'failed'
        ? `失败: ${source.error}`
        : source.status === 'unsupported'
          ? '暂未适配'
          : source.status === 'processing'
            ? (progress.label || '解析中')
            : source.status === 'queued'
              ? `等待处理${queue.position ? ` · 前方 ${Math.max(0, queue.position - 1)} 个` : ''}`
              : '等待中';
    return `<span class="file-pill ${['failed', 'unsupported'].includes(source.status) ? 'failed' : ''}" title="${esc(source.error || progress.label || '')}">
      <span>${esc(source.name)} · ${esc(status)}</span>
      <span class="file-progress" aria-label="解析进度 ${percent}%">
        <span class="file-progress-value">${percent}%</span>
        <span class="file-progress-track"><span class="file-progress-fill" style="width:${percent}%"></span></span>
      </span>
    </span>`;
  }).join('');
  renderTaskCatalog(elements.catalog, task);
  elements.completeness.hidden = false;
  renderCompleteness(elements.completeness, task);
  const selectedCategory = elements.category.value;
  const selectedSource = elements.source.value;
  const selectedStatus = elements.status.value;
  elements.category.innerHTML = '<option value="">全部类别</option>' + [...new Set(all.map(item => item.category))].map(value => `<option>${esc(value)}</option>`).join('');
  elements.category.value = selectedCategory;
  elements.source.innerHTML = '<option value="">全部文件</option>' + task.sources.map(source => `<option value="${source.id}">${esc(source.name)}</option>`).join('');
  elements.source.value = selectedSource;
  setButtonsForReconciliation();
  elements.status.value = selectedStatus;
  renderResultTable(elements, task, state.activeSection, queryParams(), openResultDetail, currentSectionMeta());
  renderMetadata();
  if (rerunButton) {
    rerunButton.hidden = ['queued', 'processing'].includes(task.status);
    rerunButton.textContent = '重新核对';
  }
  if (reextractButton) reextractButton.hidden = true;
}

function renderExtractionView() {
  const mergedTask = {...state.task, ...state.extraction, sources: state.extraction.sources};
  if (elements.completeness) elements.completeness.hidden = true;
  renderExtractionPage(elements, mergedTask, state.extraction, queryParams(), openExtractionDetail);
  renderMetadata();
  if (rerunButton) {
    rerunButton.hidden = ['queued', 'processing'].includes(state.task.status);
    rerunButton.textContent = '运行附注核对';
  }
  if (reextractButton) reextractButton.hidden = ['queued', 'processing'].includes(state.task.status);
}

function renderCurrent() {
  if (!state.task) return;
  if (state.task.stage === 'extraction' && state.extraction) renderExtractionView();
  else renderReconciliation();
}

async function saveReviewedResult(key, payload) {
  try {
    await saveReview(state.current, key, payload);
    elements.detailBackdrop.hidden = true;
    state.detailCache.clear();
    await openTask(state.current);
  } catch (error) {
    alert(error.message);
  }
}

async function openResultDetail(key) {
  const item = resultItems(state.task).find(record => record.key === key);
  if (!item) return;
  const detail = await loadResultDetail(state.current, key);
  renderDetail(detailElements, state.task, key, item, detail, saveReviewedResult);
}

async function saveExtractionRecord(recordId, payload) {
  try {
    await saveExtractionDecision(state.current, recordId, payload);
    elements.detailBackdrop.hidden = true;
    await openTask(state.current);
  } catch (error) {
    alert(error.message);
  }
}

async function openExtractionDetail(key) {
  const record = state.extraction.records.find(item => item.key === key);
  if (!record) return;
  const detail = await loadExtractionDetail(state.current, key);
  renderExtractionDetail(detailElements, state.task, detail, saveExtractionRecord);
}

async function refreshTaskList() {
  const summaries = await loadTaskSummaries();
  const list = renderTaskList(elements.tasks, elements.taskListTitle, elements.toggleClosed, summaries, {
    current: state.current,
    showClosed: state.showClosed,
    onOpen: openTask,
    onAction: changeTaskStateAction,
  });
  if (!state.current && !state.showClosed && list.length) await openTask(list[0].id);
  return summaries;
}

async function changeTaskStateAction(id, action) {
  try {
    await changeTaskState(id, action);
    if (action === 'reopen') {
      state.showClosed = false;
      await openTask(id);
      return;
    }
    if (state.current === id) {
      clearTaskSelection();
      elements.work.hidden = true;
      elements.empty.hidden = false;
    }
    await refreshTaskList();
  } catch (error) {
    alert(error.message);
  }
}

async function openTask(id) {
  state.current = id;
  const view = await loadTaskView(id);
  if (state.timer) clearTimeout(state.timer);
  state.detailCache.clear();
  state.task = view;
  state.extraction = view.stage === 'extraction' ? await loadExtractionView(id) : null;
  elements.empty.hidden = true;
  elements.work.hidden = false;
  renderCurrent();
  await refreshTaskList();
  if (['queued', 'processing'].includes(view.status)) {
    state.timer = setTimeout(() => openTask(id).catch(error => alert(error.message)), 2000);
  }
}

async function upload(input) {
  const files = [...input.files].filter(file => /\.(pdf|docx|doc)$/i.test(file.name));
  if (!files.length) {
    $('uploadError').textContent = '没有可导入的 PDF、DOCX 或 DOC 文件';
    return;
  }
  const created = [];
  const errors = [];
  try {
    for (let index = 0; index < files.length; index++) {
      const file = files[index];
      $('uploadError').textContent = `正在创建任务 ${index + 1}/${files.length}：${file.name}`;
      try { created.push(await uploadTask(file)); }
      catch (error) { errors.push(`${file.name}：${error.message}`); }
    }
    input.value = '';
    $('uploadError').textContent = errors.join('；');
    if (created.length) await openTask(created[0].id);
  } catch (error) {
    $('uploadError').textContent = error.message;
    alert(error.message);
  }
}

function setupRerunControls() {
  rerunButton = document.createElement('button');
  rerunButton.type = 'button';
  rerunButton.className = 'secondary';
  rerunButton.hidden = true;
  rerunButton.title = '生成一份新的核对结果，保留原任务和复核记录';
  elements.diagnosticDownload.before(rerunButton);
  reextractButton = document.createElement('button');
  reextractButton.type = 'button';
  reextractButton.className = 'secondary';
  reextractButton.textContent = '重新提取';
  reextractButton.title = '生成新的提取任务，保留来源任务以供追溯';
  reextractButton.hidden = true;
  rerunButton.before(reextractButton);
  reextractButton.onclick = async () => {
    reextractButton.disabled = true;
    try { await openTask((await reextractTask(state.current)).id); }
    catch (error) { alert(error.message); }
    finally { reextractButton.disabled = false; }
  };
  rerunButton.onclick = async () => {
    rerunButton.disabled = true;
    try { await openTask((await rerunTask(state.current)).id); }
    catch (error) { alert(error.message); }
    finally { rerunButton.disabled = false; }
  };
}

function setupCleanup() {
  const backdrop = $('cleanupBackdrop');
  const list = $('cleanupList');
  const report = $('cleanupReport');
  async function show(message = '') {
    const entries = await loadTaskSummaries();
    report.textContent = message;
    $('cleanupAll').checked = false;
    list.innerHTML = entries.map(item => {
      const status = item.status === 'processing' || item.status === 'queued'
        ? '处理中（已中断任务可删除）'
        : item.closed ? '已关闭' : '已完成';
      return `<label class="cleanup-item"><input type="checkbox" value="${item.id}"><span><strong>${esc(item.files.map(file => file.name).join('、'))}</strong><small>${esc(item.created)} · ${status} · ${item.has_reviews ? '含人工复核' : '无人工复核'}</small></span></label>`;
    }).join('') || '<p class="muted">没有可清理的历史任务</p>';
    $('confirmCleanup').disabled = !entries.length;
    backdrop.hidden = false;
  }
  $('cleanupTasks').onclick = () => show().catch(error => alert(error.message));
  $('closeCleanup').onclick = () => { backdrop.hidden = true; };
  backdrop.onclick = event => { if (event.target === backdrop) backdrop.hidden = true; };
  $('cleanupAll').onchange = event => {
    list.querySelectorAll('input[type="checkbox"]').forEach(input => { input.checked = event.target.checked; });
  };
  $('confirmCleanup').onclick = async () => {
    const ids = [...list.querySelectorAll('input:checked')].map(input => input.value);
    if (!ids.length) { report.textContent = '请先选择任务'; return; }
    if (!confirm(`确定删除 ${ids.length} 个历史任务及其中的人工复核记录？此操作无法恢复。`)) return;
    try {
      const result = await cleanupTasks(ids);
      report.textContent = `已删除 ${result.deleted.length}，跳过 ${result.skipped.length}，失败 ${result.failed.length}`;
      if (result.deleted.includes(state.current)) {
        clearTaskSelection();
        elements.work.hidden = true;
        elements.empty.hidden = false;
      }
      await refreshTaskList();
      if (!result.skipped.length && !result.failed.length) backdrop.hidden = true;
      else await show(report.textContent);
    } catch (error) {
      report.textContent = error.message;
    }
  };
}

function wireEvents() {
  for (const id of ['fileInput', 'folderInput', 'moreInput']) {
    $(id).onchange = event => upload(event.target);
  }
  $('newBtn').onclick = () => {
    clearTaskSelection();
    elements.work.hidden = true;
    elements.empty.hidden = false;
    document.querySelectorAll('.task').forEach(button => button.classList.remove('active'));
  };
  elements.toggleClosed.onclick = () => {
    state.showClosed = !state.showClosed;
    refreshTaskList().catch(error => { $('uploadError').textContent = error.message; });
  };
  document.querySelectorAll('[data-section]').forEach(button => {
    button.onclick = () => {
      const next = button.dataset.section;
      if (!state.task || state.task.stage === 'extraction' || next === state.activeSection) return;
      state.activeSection = next;
      renderReconciliation();
    };
  });
  for (const id of ['search', 'status', 'category', 'source']) {
    elements[id].addEventListener(id === 'search' ? 'input' : 'change', () => {
      if (state.task) renderCurrent();
    });
  }
  $('closeDetail').onclick = () => { elements.detailBackdrop.hidden = true; };
  elements.detailBackdrop.onclick = event => {
    if (event.target === elements.detailBackdrop) elements.detailBackdrop.hidden = true;
  };
  elements.exportFull.onclick = () => {
    if (!state.task) return;
    location.href = state.task.stage === 'extraction'
      ? exportUrl('structured', 'xlsx')
      : exportUrl('full', 'xlsx');
  };
  elements.exportFiltered.onclick = () => {
    if (!state.task) return;
    location.href = state.task.stage === 'extraction'
      ? exportUrl('pending', 'xlsx')
      : exportUrl('filtered', 'xlsx');
  };
  elements.exportBatch.onclick = () => {
    if (!state.task) return;
    location.href = state.task.stage === 'extraction'
      ? exportUrl('structured', 'json')
      : exportUrl('batch', 'xlsx');
  };
  elements.exportPendingJson.onclick = () => {
    if (!state.task) return;
    location.href = state.task.stage === 'extraction'
      ? exportUrl('pending', 'json')
      : exportUrl('full', 'json');
  };
}

setupRerunControls();
setupCleanup();
wireEvents();
refreshTaskList().catch(error => { $('uploadError').textContent = error.message; });
