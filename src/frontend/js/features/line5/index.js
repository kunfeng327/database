// features/line5 — 补贴与质量总览：待办指标、监管待办、整改跟踪、有效政策、护工质量排行

import { $, clear, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { fmtYuan } from '../../core/format.js';
import { badge, actionButton } from '../../components/badge.js';
import { registerPage } from '../../app/bootstrap.js';

const section = () => $('#tab-line5');

/** 待办环节：[名称, 语义色]。这里的名称是前端对“下一步该谁处理”的概括 */
const STAGES = { '待审核': ['待街道审核', 'warn'], '街道已审': ['待终审', 'info'] };
function stageOf(row) {
  if (row.audit_status === '通过') return ['待拨付', 'ok'];
  return STAGES[row.audit_status] || [row.audit_status, 'neutral'];
}
function stageBadge(row) {
  const [label, tone] = stageOf(row);
  return h('span', { class: `badge tone-${tone}`, text: label });
}

function kpi(label, value, tone) {
  return h('div', { class: 'kpi', 'data-tone': tone || undefined },
    h('div', { class: 'kpi-value', text: value }),
    h('div', { class: 'kpi-label', text: label }));
}

function listRow(main, sub, trailing) {
  return h('div', { class: 'list-row' },
    h('div', null, h('b', { text: main }), sub ? h('small', { text: sub }) : null),
    trailing);
}

async function show() {
  const [policies, claims, inspections, caregivers] = await Promise.all([
    api('/api/subsidy/policies'), api('/api/subsidy/claims'),
    api('/api/quality/inspections'), api('/api/quality/caregivers'),
  ]);
  if (!claims.ok || !inspections.ok) {
    clear($('#line5-metrics')).appendChild(kpi('数据加载失败', '—', 'danger'));
    return;
  }

  const pendingAudit = claims.data.filter((row) => row.audit_status === '待审核').length;
  const pendingPayment = claims.data.filter((row) => row.audit_status === '通过' && row.pay_status === '未拨付').length;
  const paid = claims.data.filter((row) => row.pay_status === '已拨付')
    .reduce((sum, row) => sum + Number(row.amount || 0), 0);
  const pendingInspection = inspections.data.filter((row) => row.inspection_status === '待抽查').length;
  const openRectify = inspections.data.filter((row) => ['待整改', '整改中'].includes(row.rectification_status)).length;

  clear($('#line5-metrics')).append(
    kpi('待街道审核', pendingAudit, 'warn'),
    kpi('待确认拨付', pendingPayment),
    kpi('已拨付金额', fmtYuan(paid)),
    kpi('待录入抽查', pendingInspection),
    kpi('未完成整改', openRectify, 'warn'),
  );

  const queue = claims.data.filter((row) => ['待审核', '街道已审'].includes(row.audit_status)
    || (row.audit_status === '通过' && row.pay_status === '未拨付'));
  const queueHost = clear($('#line5-claim-queue'));
  for (const row of queue.slice(0, 8)) {
    queueHost.appendChild(listRow(`${row.elder_name} · ${row.claim_period}`, `申报 #${row.claim_id}`,
      h('span', { class: 'badge-wrap' }, stageBadge(row), h('span', { class: 'money', text: fmtYuan(row.amount) }),
        actionButton('去处理', 'goto-subsidy', row.claim_id, 'ghost'))));
  }
  if (!queue.length) queueHost.appendChild(h('p', { class: 'sub', text: '当前没有待处理的补贴' }));

  const rectify = clear($('#line5-rectify'));
  const open = inspections.data.filter((row) => ['待整改', '整改中'].includes(row.rectification_status));
  for (const row of open.slice(0, 8)) {
    rectify.appendChild(listRow(row.caregiver_name || '未关联护工',
      `${row.issue_tags || '质量问题'} · ${row.rectification_requirement || '待补充整改要求'}`,
      h('span', { class: 'badge-wrap' }, badge(row.rectification_status), actionButton('去整改', 'goto-quality', row.inspection_id, 'ghost'))));
  }
  if (!open.length) rectify.appendChild(h('p', { class: 'sub', text: '当前没有未完成整改' }));

  const policyHost = clear($('#line5-policy-list'));
  for (const row of (policies.ok ? policies.data : []).slice(0, 8)) {
    policyHost.appendChild(listRow(`${row.district} · ${row.target_type} · ${row.item_name}`,
      `有效至 ${row.effective_to}`, h('span', { class: 'money', text: fmtYuan(row.standard) })));
  }
  if (!policyHost.childNodes.length) policyHost.appendChild(h('p', { class: 'sub', text: '暂无有效政策' }));

  const ranking = clear($('#line5-quality-ranking'));
  const rated = (caregivers.ok ? caregivers.data : [])
    .filter((row) => row.inspection_avg_score !== null)
    .sort((a, b) => Number(b.inspection_avg_score) - Number(a.inspection_avg_score))
    .slice(0, 8);
  rated.forEach((row, index) => {
    ranking.appendChild(h('div', { class: 'list-row' },
      h('span', { class: `rank-no${index < 3 ? ' top' : ''}`, text: String(index + 1) }),
      h('div', { style: 'flex:1;min-width:0' }, h('b', { text: row.caregiver_name }),
        h('small', { text: `${row.agency} · 抽查 ${row.inspected_count} 次 · 未整改 ${row.open_rectifications}` })),
      h('span', { class: 'score', text: Number(row.inspection_avg_score).toFixed(1) })));
  });
  if (!rated.length) ranking.appendChild(h('p', { class: 'sub', text: '暂无质量抽查数据' }));
}

export function init() {
  on(section(), 'click', '[data-act="goto-subsidy"]', () => {
    document.querySelector('#nav button[data-tab="subsidy"]')?.click();
  });
  on(section(), 'click', '[data-act="goto-quality"]', () => {
    document.querySelector('#nav button[data-tab="quality"]')?.click();
  });
}

registerPage('line5', { show, topics: ['subsidy', 'quality'] });
