import {api} from './api_client.js';

export const state = {
  current: null,
  task: null,
  extraction: null,
  timer: null,
  showClosed: false,
  activeSection: 'reconciliation',
  activeLevel: '',
  detailCache: new Map(),
};

export async function loadTaskSummaries() {
  return api('/api/tasks');
}

export async function loadTaskView(id) {
  return api(`/api/tasks/${id}/view`);
}

export async function loadExtractionView(id) {
  return api(`/api/tasks/${id}/view/extractions`);
}

export async function loadResultDetail(id, key) {
  if (!state.detailCache.has(key)) {
    state.detailCache.set(key, await api(`/api/tasks/${id}/view/results/${encodeURIComponent(key)}`));
  }
  return state.detailCache.get(key);
}

export async function loadExtractionDetail(id, key) {
  return api(`/api/tasks/${id}/view/extractions/${encodeURIComponent(key)}`);
}

export async function saveReview(id, key, payload) {
  return api(`/api/tasks/${id}/view/results/${encodeURIComponent(key)}/review`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export async function saveExtractionDecision(id, recordId, payload) {
  return api(`/api/tasks/${id}/extractions/${encodeURIComponent(recordId)}/confirm`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

export async function changeTaskState(id, action) {
  return api(`/api/tasks/${id}/${action}`, {method: 'POST'});
}

export async function uploadTask(file) {
  const data = new FormData();
  data.append('files', file, file.name);
  return api('/api/tasks', {method: 'POST', body: data});
}

export async function rerunTask(id) {
  return api(`/api/tasks/${id}/rerun`, {method: 'POST'});
}

export async function reextractTask(id) {
  return api(`/api/tasks/${id}/reextract`, {method: 'POST'});
}

export async function cleanupTasks(ids) {
  return api('/api/tasks/cleanup', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ids}),
  });
}

export function clearTaskSelection() {
  state.current = null;
  state.task = null;
  state.extraction = null;
  state.detailCache.clear();
  if (state.timer) clearTimeout(state.timer);
  state.timer = null;
}
