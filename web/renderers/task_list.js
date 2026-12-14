import {esc} from '../utils.js';

export function renderTaskList(container, titleElement, toggleElement, tasks, options) {
  const {current, showClosed, onOpen, onAction} = options;
  const list = tasks.filter(item => Boolean(item.closed) === showClosed);
  titleElement.textContent = showClosed ? '已关闭' : '分析';
  toggleElement.textContent = showClosed ? '返回分析' : '已关闭';
  toggleElement.title = showClosed ? '查看打开的分析' : '查看已关闭的分析';
  container.innerHTML = list.map(item => {
    const action = item.closed ? 'reopen' : 'close';
    const queue = item.queue || {};
    const status = item.status === 'queued'
      ? `等待处理${queue.position ? ` · 前方 ${Math.max(0, queue.position - 1)} 个` : ''}${queue.reason ? ` · ${queue.reason}` : ''}`
      : item.status === 'processing'
        ? '处理中'
        : item.status === 'partial'
          ? '部分文件未完成'
          : '已完成';
    const progress = item.files.length
      ? Math.round(item.files.reduce((sum, file) => sum + Math.max(0, Math.min(100, Number(file.progress?.percent) || 0)), 0) / item.files.length)
      : 0;
    return `<div class="task-row ${item.closed ? 'closed' : ''}">
      <button class="task ${item.id === current ? 'active' : ''}" data-id="${item.id}">
        <strong>${esc(item.files.map(file => file.name).join('、'))}</strong>
        <small>${esc((item.created || '').slice(0, 10))} · ${item.files.length} 个文件 · ${esc(status)}${item.status === 'processing' ? ` · ${progress}%` : ''} · 结果 ${esc(item.generated_version || '未知')}${item.historical ? ' · 历史结果' : ''}</small>
      </button>
      ${['queued', 'processing'].includes(item.status) && !item.closed ? '' : `<button class="task-action" data-task-action="${action}" data-id="${item.id}" title="${item.closed ? '重新打开分析' : '关闭分析'}" aria-label="${item.closed ? '重新打开分析' : '关闭分析'}">${item.closed ? '↶' : '×'}</button>`}
    </div>`;
  }).join('') || `<div class="aside-foot">${showClosed ? '没有已关闭的分析' : '没有打开的分析'}</div>`;
  container.querySelectorAll('.task[data-id]').forEach(button => {
    button.onclick = () => onOpen(button.dataset.id);
  });
  container.querySelectorAll('.task-action').forEach(button => {
    button.onclick = () => onAction(button.dataset.id, button.dataset.taskAction);
  });
  return list;
}
