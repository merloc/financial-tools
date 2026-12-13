export const resultItems = task => task?.results || [];

export function itemStatus(item) {
  return item.reviewStatus && item.reviewStatus !== '待复核'
    ? item.reviewStatus
    : item.conclusion;
}

export function sectionResults(task, section, level = '') {
  return resultItems(task).filter(item =>
    item.section === section && (!level || item.level === level));
}

export function checkNumbers(records) {
  return new Map(records.map((record, index) => [record.key, record.number ?? index + 1]));
}

export function extractionRecords(task) {
  return task?.records || [];
}

export function extractionStatusLabel(status) {
  return {
    extracted: '已提取',
    review_required: '待确认',
    confirmed: '已确认',
    rejected: '已驳回',
    '待确认': '待确认',
  }[status] || status;
}

export function filterResults(items, params, section) {
  const search = (params.get('q') || '').toLowerCase();
  return items.filter(item => {
    if (item.section !== section) return false;
    if (params.get('level') && item.level !== params.get('level')) return false;
    if (params.get('status') && itemStatus(item) !== params.get('status')) return false;
    if (params.get('category') && item.category !== params.get('category')) return false;
    if (params.get('source_id') && item.source.id !== params.get('source_id')) return false;
    if (!search) return true;
    return [
      item.key, item.id, item.title, item.description, item.scopePeriod,
      item.period, item.category, item.source.name, item.conclusion, item.reviewStatus,
    ].join(' ').toLowerCase().includes(search);
  });
}

export function filterExtractionRecords(items, params) {
  const search = (params.get('q') || '').toLowerCase();
  return items.filter(record => {
    if (params.get('status') && record.status !== params.get('status')) return false;
    if (params.get('category') && record.statement !== params.get('category')) return false;
    if (params.get('source_id') && record.sourceId !== params.get('source_id')) return false;
    if (!search) return true;
    return [
      record.id, record.rawSubject, record.standardConcept, record.rawAmount,
      record.statement, record.sourceName,
    ].join(' ').toLowerCase().includes(search);
  });
}
