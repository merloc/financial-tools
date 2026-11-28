export const $ = id => document.getElementById(id);

export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[character]));
}

export function tag(status) {
  const cls = status === '一致' || status === '已确认' || status === 'extracted'
    ? 'verified'
    : status === '不一致' || status === '已驳回'
      ? 'bad'
      : status === '无法提取' || status === '不适用'
        ? 'missing'
        : '';
  return `<span class="tag ${cls}">${esc(status)}</span>`;
}
