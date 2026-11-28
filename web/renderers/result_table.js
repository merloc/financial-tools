import {esc, tag} from '../utils.js';
import {filterResults, itemStatus, sectionResults} from '../selectors.js';

export function renderResultTable(elements, task, section, query, onOpenDetail) {
  const params = new URLSearchParams(query);
  const all = sectionResults(task, section);
  const rows = filterResults(all, params, section);
  elements.resultCount.textContent = `${rows.length} 条结果`;
  elements.rows.innerHTML = rows.map(item => {
    const calculated = item.values?.calculated === null
      ? '<span class="muted">不可复算</span>'
      : esc(item.values?.calculated);
    const disclosedLabel = item.section === 'reasonableness' ? '披露值' : '模板值';
    const evidence = item.evidenceCount
      ? `${item.evidenceCount} 条原文行`
      : '<span class="muted">未定位</span>';
    return `<tr>
      <td class="check-number">${item.number}</td>
      <td><strong>${esc(item.legacyId)} · ${esc(item.title)}</strong><small>${esc(item.source.name)} · ${esc(item.category)}</small></td>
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
