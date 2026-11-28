import {esc} from '../utils.js';

export function reviewFormHtml(detail) {
  const review = detail.review || {};
  return `<div class="detail-section">
    <h3>人工复核</h3>
    <form class="review-form" id="reviewForm">
      <select name="decision">
        <option>待人工复核</option><option>一致</option><option>不一致</option><option>已解释/待确认</option>
      </select>
      <input name="reviewer" placeholder="复核人" required value="${esc(review.reviewer || '')}">
      <textarea name="reason" placeholder="复核原因和处理意见" required>${esc(review.reason || '')}</textarea>
      <button class="primary">保存复核</button>
    </form>
    ${review.time ? `<p class="muted">最近复核：${esc(review.time)}</p>` : ''}
  </div>`;
}

export function wireReviewForm(form, detail, onSubmit) {
  const review = detail.review || {};
  form.decision.value = review.decision || '待人工复核';
  if (detail.metadata?.resolution_status === 'UNRESOLVED') {
    [...form.decision.options]
      .filter(option => ['一致', '不一致'].includes(option.value))
      .forEach(option => option.remove());
    const candidates = detail.candidates || [];
    if (candidates.length) {
      const picker = document.createElement('select');
      picker.name = 'candidate_id';
      picker.setAttribute('aria-label', '复核候选金额');
      picker.add(new Option('记录复核候选（可选）', ''));
      candidates.forEach(candidate => picker.add(new Option(
        `第 ${candidate.page} 页 · ${candidate.label} · ${candidate.period || '期间待确认'} · ${candidate.raw_amount}`,
        candidate.id,
      )));
      picker.value = review.candidateId || '';
      form.insertBefore(picker, form.reviewer);
    }
  }
  form.onsubmit = async event => {
    event.preventDefault();
    await onSubmit(Object.fromEntries(new FormData(form)));
  };
}
