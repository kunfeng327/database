// features/elders — 老人档案、能力评估、照护计划、社区报表
//
// 三个区块：profile（档案与评估）/ plans（照护计划）/ reports（社区报表），按角色裁剪。
// 档案与计划的表单是行内面板，点“新建/编辑”时展开，不打断浏览。

import { $, clear, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { toDateInput } from '../../core/format.js';
import { getCommunities, getElders, getUser, loadShared } from '../../core/state.js';
import { toast, revealPanel, closePanel, alertBox } from '../../core/feedback.js';
import { badge, tags, cell, actions, actionButton } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { initBlocks } from '../../components/blocks.js';
import { fillOptions, onSubmit, selectedValues } from '../../components/form.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const section = () => $('#tab-elders');
const eldersTable = () => dataTable($('#elder-table'), {
  empty: '还没有老人档案',
  columns: [
    { label: '编号', render: (row) => row.elder_id },
    { label: '姓名', render: (row) => cell(row.name, null) },
    { label: '标签', render: (row) => tags(row.special_tag) },
    { label: '年龄', numeric: true, render: (row) => row.age },
    { label: '社区', render: (row) => row.community },
    { label: '能力等级', render: (row) => row.ability_level || '未评估' },
    {
      label: '评估到期',
      render: (row) => cell(row.assess_expire || '—', row.assess_expired ? '已过期' : null),
    },
    { label: '档案', render: (row) => badge(row.elder_status) },
    { label: '生效计划', render: (row) => row.package_name || '无' },
    {
      label: '操作', right: true, hide: () => getUser().role !== '社区管理员',
      render: (row) => {
        if (getUser().role !== '社区管理员') return '';
        if (row.elder_status === '注销') return h('span', { class: 'muted', text: '已注销' });
        return actions(actionButton('编辑', 'edit-elder', row.elder_id));
      },
    },
  ],
});
const assessTable = () => dataTable($('#assess-table'), {
  empty: '还没有评估记录，请联系社区安排首次评估',
  columns: [
    { label: '量表', render: (row) => row.scale },
    { label: '得分', numeric: true, render: (row) => row.score },
    { label: '能力等级', render: (row) => row.ability_level },
    { label: '评估员', render: (row) => row.assessor },
    { label: '评估日期', render: (row) => row.assess_date },
    { label: '有效期至', render: (row) => row.expire_date },
    { label: '剩余天数', numeric: true, render: (row) => (row.days_left > 0 ? row.days_left : '—') },
    {
      label: '状态',
      render: (row) => badge(row.expired ? '已过期' : row.days_left <= 30 ? '即将到期' : '有效'),
    },
  ],
});
const planTable = () => dataTable($('#care-plan-table'), {
  empty: '还没有照护计划',
  columns: [
    { label: '计划', render: (row) => row.plan_id },
    { label: '老人', render: (row) => row.elder_name },
    { label: '服务包', render: (row) => row.package_name },
    { label: '频次', render: (row) => row.frequency },
    { label: '开始', render: (row) => row.start_date },
    { label: '结束', render: (row) => row.end_date },
    { label: '责任护工', render: (row) => row.caregiver_name || '未指定' },
    {
      label: '状态',
      render: (row) => h('span', { class: 'badge-wrap' }, badge(row.status),
        row.pause_reason ? h('span', { class: 'tag', text: row.pause_reason }) : null),
    },
    {
      label: '操作', right: true, hide: () => getUser().role !== '社区管理员',
      render: (row) => actions(actionButton('编辑', 'edit-plan', row.plan_id)),
    },
  ],
});
const solitaryTable = () => dataTable($('#unassessed-solitary-table'), {
  empty: '没有待评估的独居老人',
  pageSize: 6,
  columns: [
    { label: '编号', render: (row) => row.elder_id },
    { label: '姓名', render: (row) => row.name },
    { label: '年龄', numeric: true, render: (row) => row.age },
    { label: '社区', render: (row) => row.community },
    { label: '身份证', render: (row) => row.id_masked },
    { label: '评估情况', render: (row) => cell(row.assess_state, row.last_expire || null) },
    { label: '监护人', render: (row) => cell(row.guardian_name, row.guardian_phone) },
  ],
});
const distributionTable = () => dataTable($('#community-distribution-table'), {
  empty: '暂无社区评估数据',
  pageSize: 6,
  columns: [
    { label: '社区', render: (row) => cell(row.community, row.district) },
    { label: '在档', numeric: true, render: (row) => row.total_elders ?? 0 },
    { label: '能力完好', numeric: true, render: (row) => row.level_intact ?? 0 },
    { label: '轻度失能', numeric: true, render: (row) => row.level_mild ?? 0 },
    { label: '中度失能', numeric: true, render: (row) => row.level_moderate ?? 0 },
    { label: '重度失能', numeric: true, render: (row) => row.level_severe ?? 0 },
    { label: '未评估', numeric: true, render: (row) => row.unassessed ?? 0 },
    { label: '失能占比', numeric: true, render: (row) => (row.disabled_pct == null ? '—' : `${Number(row.disabled_pct).toFixed(1)}%`) },
  ],
});

const BLOCKS_BY_ROLE = {
  '社区管理员': ['profile', 'plans', 'reports'],
  '家属': ['profile', 'plans'],
  '监管人员': ['profile', 'reports'],
};

// ---------------------------------------------------------------- 档案表单
function resetElderForm() {
  const form = $('#elder-form');
  form.reset();
  $('#e-id').value = '';
  $('#e-status').value = '正常';
  for (const id of ['e-idcard', 'e-birth', 'e-gender']) $(`#${id}`).disabled = false;
  $('#e-submit').textContent = '新建档案';
  $('#elder-form-panel .op-panel-head h2').textContent = '新建老人档案';
  $('#elder-form-error').textContent = '';
}

/** 身份证号带出生日期与性别：输入合法号码时自动填充 */
function autofillIdentity() {
  const idCard = $('#e-idcard').value.trim().toUpperCase();
  if (!/^\d{17}[\dX]$/.test(idCard)) return;
  const birth = `${idCard.slice(6, 10)}-${idCard.slice(10, 12)}-${idCard.slice(12, 14)}`;
  const date = new Date(`${birth}T00:00:00`);
  if (Number.isNaN(date.getTime()) || toDateInput(date) !== birth) return;      // 同时挡住 2 月 30 日这类无效日期
  $('#e-birth').value = birth;
  $('#e-gender').value = Number(idCard[16]) % 2 ? '男' : '女';
}

async function openElderForm(elderId) {
  resetElderForm();
  if (elderId) {
    const detail = await api(`/api/elders/${elderId}/detail`);
    if (!detail.ok) { toast(detail.msg, 'error'); return; }
    if (detail.data.status === '注销') { toast('档案已注销，不允许修改', 'error'); return; }
    const elder = detail.data;
    $('#e-id').value = elder.elder_id;
    $('#e-name').value = elder.name;
    $('#e-idcard').value = elder.id_card;
    $('#e-birth').value = elder.birth_date;
    $('#e-gender').value = elder.gender;
    $('#e-address').value = elder.address;
    $('#e-community').value = elder.community_id;
    $('#e-guardian-name').value = elder.guardian_name;
    $('#e-guardian-phone').value = elder.guardian_phone;
    $('#e-status').value = elder.status;
    for (const option of $('#e-tags').options) option.selected = String(elder.special_tag || '').split(',').includes(option.value);
    // 身份证、出生日期、性别修改时自动带出，编辑时不重复录入
    for (const id of ['e-idcard', 'e-birth', 'e-gender']) $(`#${id}`).disabled = true;
    $('#e-submit').textContent = '保存修改';
    $('#elder-form-panel .op-panel-head h2').textContent = `编辑档案 · ${elder.name}`;
  }
  revealPanel($('#elder-form-panel'), $('#elder-form-panel .op-panel-head h2').textContent);
}

// ---------------------------------------------------------------- 评估
function assessmentTarget() {
  const user = getUser();
  return user.role === '家属' ? user.elder_id : Number($('#a-elder').value || 0);
}

async function loadAssessments() {
  const table = assessTable();
  const elderId = assessmentTarget();
  if (!elderId) { table.set([]); return; }
  table.loading();
  const result = await api(`/api/elders/${elderId}/assessments`);
  const alertHost = clear($('#assess-alert'));
  if (!result.ok) { table.error(result.msg, loadAssessments); return; }
  table.set(result.data);

  const latest = result.data[0];
  let alert = null;
  if (!latest) alert = alertBox('danger', '尚未做能力评估：暂不可下单，请联系社区安排评估');
  else if (latest.expired) alert = alertBox('danger', `评估已于 ${latest.expire_date} 过期：暂不可下单，请联系社区复评`);
  else if (latest.days_left <= 30) alert = alertBox('warn', `评估 ${latest.days_left} 天后到期，请及时复评`);
  if (alert) alertHost.appendChild(alert);
}

// ---------------------------------------------------------------- 照护计划
async function openPlanForm(planId) {
  const form = $('#care-plan-form');
  form.reset();
  $('#p-id').value = '';
  $('#p-status').value = '生效';
  $('#plan-form-error').textContent = '';
  let title = '新建照护计划';
  if (planId) {
    const plan = planTable().rows.find((row) => row.plan_id === planId);
    if (!plan) return;
    Object.entries({
      'p-id': plan.plan_id, 'p-elder': plan.elder_id, 'p-package': plan.package_name,
      'p-frequency': plan.frequency, 'p-start': plan.start_date, 'p-end': plan.end_date,
      'p-caregiver': plan.caregiver_id || '', 'p-status': plan.status,
    }).forEach(([id, value]) => { $(`#${id}`).value = value; });
    title = `编辑照护计划 · #${plan.plan_id}`;
  }
  revealPanel($('#plan-form-panel'), title);
}

// ---------------------------------------------------------------- 页面加载
async function show() {
  const user = getUser();
  const isAdmin = user.role === '社区管理员';
  initBlocks(section(), BLOCKS_BY_ROLE[user.role] || ['profile']);

  $('#btn-new-elder').hidden = !isAdmin;
  $('#assess-elder-field').hidden = user.role === '家属';
  $('#assess-form').hidden = !isAdmin;
  $('#btn-new-plan').hidden = !isAdmin;
  $('#unassessed-solitary-panel').hidden = !isAdmin;
  $('#community-distribution-panel').hidden = !(isAdmin || user.role === '监管人员');

  await loadShared();
  const elders = getElders();

  // 各处“老人”下拉
  const active = elders.filter((row) => row.elder_status === '正常');
  fillOptions($('#a-elder'), elders.map((row) => ({
    value: row.elder_id, label: `${row.name}${row.assess_expired ? '（评估已过期）' : ''}`,
  })));
  fillOptions($('#p-elder'), active.map((row) => ({ value: row.elder_id, label: `${row.name}（${row.community}）` })));
  if (isAdmin) fillOptions($('#e-community'), getCommunities().map((row) => ({
    value: row.community_id, label: `${row.name} · ${row.district}`,
  })));

  eldersTable().set(elders);
  await loadAssessments();

  const plans = await api('/api/care-plans');
  if (plans.ok) planTable().set(plans.data);
  else planTable().error(plans.msg, show);

  if (isAdmin) {
    const [packages, caregivers, solitary] = await Promise.all([
      api('/api/care-plans/packages'), api('/api/care-plans/caregivers'), api('/api/elder-reports/unassessed-solitary'),
    ]);
    if (packages.ok) fillOptions($('#p-package'), packages.data.map((name) => ({ value: name, label: name })));
    if (caregivers.ok) fillOptions($('#p-caregiver'), caregivers.data.map((row) => ({
      value: row.caregiver_id, label: `${row.name}（${row.agency}）`,
    })), { placeholder: '不指定护工' });
    if (solitary.ok) solitaryTable().set(solitary.data);
    else solitaryTable().error(solitary.msg, show);
  }
  if (isAdmin || user.role === '监管人员') {
    const distribution = await api('/api/elder-reports/community-distribution');
    if (distribution.ok) distributionTable().set(distribution.data);
    else distributionTable().error(distribution.msg, show);
  }
}

/** 档案、评估、计划变动后：共享的老人列表需要重新拉取 */
async function refreshAll() {
  await loadShared(true);
  invalidate('elders');
}

// ---------------------------------------------------------------- 事件绑定（只绑一次）
export function init() {
  const root = section();

  $('#btn-new-elder').addEventListener('click', () => openElderForm());
  $('#e-idcard').addEventListener('input', autofillIdentity);
  on(root, 'click', '[data-act="edit-elder"]', (event, button) => openElderForm(Number(button.dataset.id)));
  on(root, 'click', '[data-act="edit-plan"]', (event, button) => openPlanForm(Number(button.dataset.id)));
  $('#btn-new-plan').addEventListener('click', () => openPlanForm());
  $('#a-elder').addEventListener('change', loadAssessments);

  onSubmit($('#elder-form'), async (values) => {
    const elderId = Number(values.elder_id || 0);
    // 编辑时不提交身份证、出生日期、性别（这三项由身份证带出，建档后不再改动）
    const body = elderId
      ? { name: values.name, address: values.address, community_id: Number(values.community_id),
        guardian_name: values.guardian_name, guardian_phone: values.guardian_phone,
        special_tag: selectedValues($('#e-tags')), status: values.status }
      : { ...values, community_id: Number(values.community_id), special_tag: selectedValues($('#e-tags')) };
    const result = await api(elderId ? `/api/elders/${elderId}` : '/api/elders', {
      method: elderId ? 'PATCH' : 'POST', body,
    });
    if (!result.ok) { $('#elder-form-error').textContent = result.msg; return false; }
    toast(elderId ? '档案已修改' : `档案已创建，编号 ${result.data.elder_id}`);
    closePanel($('#elder-form-panel'));
    await refreshAll();
  });

  onSubmit($('#assess-form'), async (values) => {
    const elderId = assessmentTarget();
    const result = await api(`/api/elders/${elderId}/assessments`, {
      method: 'POST', body: { scale: values.scale, score: Number(values.score) },
    });
    if (!result.ok) { toast(result.msg, 'error'); return false; }
    const resumed = result.data.resumed_plans > 0 ? `，已自动恢复 ${result.data.resumed_plans} 份照护计划` : '';
    toast(`评估已录入：${result.data.ability_level}，有效期至 ${result.data.expire_date}${resumed}`);
    $('#a-score').value = '';
    await refreshAll();
  });

  onSubmit($('#care-plan-form'), async (values) => {
    const planId = Number(values.plan_id || 0);
    const body = { ...values, elder_id: Number(values.elder_id), caregiver_id: values.caregiver_id ? Number(values.caregiver_id) : null };
    const result = await api(planId ? `/api/care-plans/${planId}` : '/api/care-plans', {
      method: planId ? 'PATCH' : 'POST', body,
    });
    if (!result.ok) { $('#plan-form-error').textContent = result.msg; return false; }
    toast(planId ? '照护计划已修改' : '照护计划已创建');
    closePanel($('#plan-form-panel'));
    await refreshAll();
  });
}

registerPage('elders', { show, topics: ['elders', 'plans'] });
