// features/subsidy — 补贴申报（社区管理员）与申报记录、审核拨付（监管人员）
//
// 两个区块：claim（发起申报，仅社区管理员）/ records（申报记录）。
// 可申报的补贴由后端按“老人 + 账期”筛出；这里把候选项列成单选清单，
// 计价单位、数量和预计金额都取后端返回，不在前端推算。

import { $, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { fmtYuan, fmtNum, fmtRate, monthOffset, PERIOD_RE } from '../../core/format.js';
import { getElders, getUser, loadShared } from '../../core/state.js';
import { toast, confirmAction } from '../../core/feedback.js';
import { badge, tags, cell, actions, actionButton } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { initBlocks } from '../../components/blocks.js';
import { fillOptions, readForm } from '../../components/form.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const section = () => $('#tab-subsidy');
const role = () => getUser().role;

const claimTable = () => dataTable($('#claim-table'), {
  empty: '还没有补贴申报',
  searchText: (row) => `${row.claim_id} ${row.elder_name} ${row.district} ${row.item_name} ${row.claim_period} ${row.audit_status} ${row.pay_status}`,
  columns: [
    { label: '申报', render: (row) => row.claim_id },
    { label: '老人', render: (row) => cell(row.elder_name, row.district) },
    { label: '对象', render: (row) => tags(row.target_type) },
    { label: '补贴项目', render: (row) => row.item_name },
    { label: '账期', render: (row) => row.claim_period },
    { label: '金额', numeric: true, render: (row) => fmtYuan(row.amount) },
    { label: '审核', render: (row) => badge(row.audit_status) },
    { label: '拨付', render: (row) => badge(row.pay_status) },
    { label: '审核人', render: (row) => row.reviewer || '—' },
    { label: '操作', right: true, hide: () => role() !== '监管人员', render: renderAuditActions },
  ],
});

function renderAuditActions(row) {
  if (role() !== '监管人员') return '';
  if (row.audit_status === '待审核') {
    return actions(actionButton('街道审核', 'audit-approve', row.claim_id, ''),
      actionButton('驳回', 'audit-reject', row.claim_id));
  }
  if (row.audit_status === '街道已审') {
    return actions(actionButton('终审通过', 'audit-pass', row.claim_id, ''),
      actionButton('驳回', 'audit-reject', row.claim_id));
  }
  if (row.audit_status === '通过' && row.pay_status === '未拨付') {
    return actions(actionButton('确认拨付', 'audit-pay', row.claim_id, ''));
  }
  return '';
}

// ---------------------------------------------------------------- 可申报补贴
let eligibleRequest = 0;      // 只采用最后一次请求的结果，避免旧响应覆盖新选择

function renderNoPolicies(message) {
  $('#policy-list').textContent = '';
  $('#eligible-summary').textContent = message;
  $('#claim-submit').disabled = true;
}

async function loadEligible() {
  const elderId = Number($('#c-elder').value || 0);
  const period = $('#c-period').value.trim();
  if (!elderId) return renderNoPolicies('请选择老人');
  if (!PERIOD_RE.test(period)) return renderNoPolicies('账期格式应为 YYYY-MM');

  const request = ++eligibleRequest;
  const result = await api(`/api/subsidy/eligible-policies?elder_id=${elderId}&period=${encodeURIComponent(period)}`);
  if (request !== eligibleRequest) return;       // 用户已换了选择，丢弃这次结果
  if (!result.ok) return renderNoPolicies(result.msg);

  const { elder, policies = [], excluded_count: excluded = 0 } = result.data;
  const claimable = policies.filter((policy) => policy.claimable);
  $('#eligible-summary').textContent = claimable.length
    ? `${elder.name} · ${period}：可申报 ${claimable.length} 项`
    : `${elder.name} · ${period}：没有可申报的补贴`;

  const list = $('#policy-list');
  list.textContent = '';
  policies.forEach((policy, index) => {
    const radio = h('input', { type: 'radio', name: 'policy_id', value: policy.policy_id,
      disabled: !policy.claimable, checked: policy.claimable && index === 0 });
    list.appendChild(h('label', { class: 'policy-option' },
      radio,
      h('div', null,
        h('b', { text: `${policy.target_type} · ${policy.item_name}` }),
        policy.claimable
          ? h('span', { class: 'why', text: `${policy.order_count} 笔订单 · ${fmtNum(policy.quantity)} ${policy.unit}` })
          : h('span', { class: 'why', text: policy.block_reason })),
      h('div', { class: 'unit-price' }, fmtRate(policy.standard, policy.unit),
        policy.claimable ? h('div', { class: 'money', text: fmtYuan(policy.amount) }) : null)));
  });
  if (excluded) {
    list.appendChild(h('p', { class: 'sub', text: `另有 ${excluded} 项政策因区县或对象类别不符，不适用该老人` }));
  }
  $('#claim-submit').disabled = !claimable.length;
}

// ---------------------------------------------------------------- 审核、驳回、拨付
const AUDIT_ACTIONS = {
  'audit-approve': { action: 'approve', title: '街道审核', message: '通过后进入终审环节。' },
  'audit-pass': { action: 'pass', title: '终审通过', message: '通过后可拨付。' },
  'audit-reject': { action: 'reject', title: '驳回申报', message: '驳回后该账期这项补贴不能再申报。', tone: 'danger' },
  'audit-pay': { action: 'pay', title: '确认拨付', message: '拨付后会记录拨付时间，不能撤销。', tone: 'danger' },
};

async function audit(claimId, act) {
  const config = AUDIT_ACTIONS[act];
  const claim = claimTable().rows.find((row) => row.claim_id === claimId);
  const yes = await confirmAction({
    title: `${config.title} · 申报 ${claimId}`,
    message: `${claim ? `${claim.elder_name} · ${claim.claim_period} · ${fmtYuan(claim.amount)}。` : ''}${config.message}`,
    confirmText: config.title,
    tone: config.tone,
  });
  if (!yes) return;
  const result = await api(`/api/subsidy/claims/${claimId}/audit`, { method: 'POST', body: { action: config.action } });
  if (!result.ok) { toast(result.msg, 'error'); return; }
  toast(`申报 ${claimId}：审核「${result.data.audit_status}」，拨付「${result.data.pay_status}」`);
  invalidate('subsidy', 'line5', 'dashboard');
}

// ---------------------------------------------------------------- 页面加载
async function show() {
  const current = role();
  initBlocks(section(), current === '社区管理员' ? ['claim', 'records'] : ['records']);

  await loadShared();
  if (current === '社区管理员') {
    const active = getElders().filter((row) => row.elder_status === '正常');
    fillOptions($('#c-elder'), active.map((row) => ({ value: row.elder_id, label: `${row.name}（${row.community}）` })));
    $('#c-period').value ||= monthOffset(1);
    loadEligible();       // 每次进入都重算：申报成功后可申报项会变化
  }

  claimTable().loading();
  const claims = await api('/api/subsidy/claims');
  if (claims.ok) claimTable().set(claims.data);
  else claimTable().error(claims.msg, show);
}

export function init() {
  const root = section();
  $('#c-elder').addEventListener('change', loadEligible);
  $('#c-period').addEventListener('input', loadEligible);

  $('#claim-submit').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    const values = readForm($('#claim-form'));
    const policyId = Number(root.querySelector('input[name="policy_id"]:checked')?.value || 0);
    if (!policyId) { toast('请选择一项补贴', 'error'); return; }
    button.disabled = true;
    const result = await api('/api/subsidy/claims', {
      method: 'POST', body: { elder_id: Number(values.elder_id), policy_id: policyId, claim_period: values.claim_period.trim() },
    });
    button.disabled = false;
    if (!result.ok) { $('#claim-error').textContent = result.msg; toast(`申报被拒绝：${result.msg}`, 'error'); return; }
    $('#claim-error').textContent = '';
    toast(`申报成功：${result.data.order_ids.length} 笔订单，金额 ${fmtYuan(result.data.amount)}`);
    invalidate('subsidy', 'line5', 'dashboard');
  });

  for (const act of Object.keys(AUDIT_ACTIONS)) {
    on(root, 'click', `[data-act="${act}"]`, (event, button) => audit(Number(button.dataset.id), act));
  }
}

registerPage('subsidy', { show, topics: ['subsidy', 'elders'] });
