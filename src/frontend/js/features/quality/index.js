// features/quality — 质量抽查任务（监管人员）与抽查记录、整改提交
//
// 两个区块：tasks（抽查任务，仅监管人员）/ records（抽查记录）。

import { $, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { getUser } from '../../core/state.js';
import { toast, openPanel, closePanel } from '../../core/feedback.js';
import { badge, tags, cell, actions, actionButton } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { initBlocks } from '../../components/blocks.js';
import { fillOptions, onSubmit } from '../../components/form.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const section = () => $('#tab-quality');
const role = () => getUser().role;

const qualityTable = () => dataTable($('#quality-table'), {
  empty: '还没有抽查记录',
  searchText: (row) => `${row.inspection_id} ${row.caregiver_name} ${row.elder_name} ${row.issue_tags} ${row.rectification_status} ${row.inspection_status}`,
  columns: [
    { label: '编号', render: (row) => row.inspection_id },
    { label: '对象', render: (row) => (row.order_id ? cell(`订单 #${row.order_id}`, `${row.elder_name || ''} · ${row.community || ''}`) : cell('护工专项')) },
    { label: '护工', render: (row) => cell(row.caregiver_name || '—', row.agency) },
    { label: '方式', render: (row) => row.inspection_method },
    { label: '评分', numeric: true, render: (row) => row.score ?? '—' },
    { label: '问题', render: (row) => tags(row.issue_tags) },
    {
      label: '整改状态',
      render: (row) => h('span', { class: 'badge-wrap' }, badge(row.inspection_status === '待抽查' ? '待抽查' : row.rectification_status),
        row.open_days > 0 ? h('span', { class: 'muted', text: `滞留 ${row.open_days} 天` }) : null),
    },
    { label: '整改要求 / 结果', render: (row) => cell(row.rectification_result || row.rectification_requirement || '—',
      row.rectification_result && row.rectification_requirement ? `要求：${row.rectification_requirement}` : null) },
    { label: '抽查人', render: (row) => row.inspector },
    { label: '操作', right: true, render: renderActions },
  ],
});

function renderActions(row) {
  const current = role();
  if (current === '监管人员' && row.inspection_status === '待抽查') {
    return actions(actionButton('录入结果', 'result', row.inspection_id, ''));
  }
  const canRectify = ['社区管理员', '机构负责人', '护工'].includes(current);
  const open = ['待整改', '整改中'].includes(row.rectification_status);
  const mine = current !== '护工' || row.caregiver_id === getUser().caregiver_id;
  if (canRectify && open && mine) return actions(actionButton('提交整改', 'rectify', row.inspection_id, ''));
  return '';
}

// ---------------------------------------------------------------- 行内操作面板
function resultForm(inspection) {
  const score = h('input', { name: 'score', type: 'number', min: '0', max: '100', required: true });
  const method = h('select', { name: 'inspection_method' }, new Option('电话回访', '电话回访'), new Option('上门核查', '上门核查'));
  const issues = h('input', { name: 'issue_tags', maxlength: '200', placeholder: '多个问题用逗号分隔' });
  const requirement = h('input', { name: 'rectification_requirement', maxlength: '300', placeholder: '低于 80 分或有问题时必填' });
  const submit = h('button', { class: 'btn', type: 'submit' }, '保存结果');
  const error = h('span', { class: 'form-error', role: 'alert' });
  const form = h('form', { class: 'form-grid' },
    field('方式', method), field('评分（0–100）', score),
    h('div', { class: 'field span-2' }, h('label', { text: '问题标签' }), issues),
    h('div', { class: 'field span-2' }, h('label', { text: '整改要求' }), requirement),
    h('div', { class: 'form-actions wide' }, submit, error));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    const result = await api(`/api/quality/inspections/${inspection.inspection_id}/result`, {
      method: 'POST',
      body: {
        inspection_method: method.value, score: Number(score.value),
        issue_tags: issues.value.trim(), rectification_requirement: requirement.value.trim(),
      },
    });
    submit.disabled = false;
    if (!result.ok) { error.textContent = result.msg; return; }
    toast(`结果已保存：评分 ${result.data.score}，整改状态「${result.data.rectification_status}」`);
    closePanel($('#quality-op-panel'));
    changed();
  });
  return form;
}

function rectifyForm(inspection) {
  const result = h('textarea', { name: 'rectification_result', maxlength: '300', required: true, placeholder: '整改措施、证明材料与复查情况' });
  const submit = h('button', { class: 'btn', type: 'submit' }, '提交整改');
  const error = h('span', { class: 'form-error', role: 'alert' });
  const form = h('form', { class: 'form-grid' },
    h('div', { class: 'field wide' }, h('label', { text: '整改结果' }), result),
    h('div', { class: 'form-actions wide' }, submit, error));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    const response = await api(`/api/quality/inspections/${inspection.inspection_id}/rectification`, {
      method: 'POST', body: { rectification_result: result.value.trim() },
    });
    submit.disabled = false;
    if (!response.ok) { error.textContent = response.msg; return; }
    toast('整改结果已提交，护工恢复接单');
    closePanel($('#quality-op-panel'));
    changed();
  });
  return form;
}

const field = (label, control) => h('div', { class: 'field' }, h('label', { text: label }), control);

function changed() {
  invalidate('quality', 'line5', 'dashboard', 'orders');
}

// ---------------------------------------------------------------- 页面加载
async function show() {
  const current = role();
  initBlocks(section(), current === '监管人员' ? ['tasks', 'records'] : ['records']);

  qualityTable().loading();
  const [inspections, orders, caregivers] = await Promise.all([
    api('/api/quality/inspections'),
    current === '监管人员' ? api('/api/orders') : null,
    current === '监管人员' ? api('/api/quality/caregivers') : null,
  ]);
  if (inspections.ok) qualityTable().set(inspections.data);
  else qualityTable().error(inspections.msg, show);

  if (current === '监管人员') {
    if (orders?.ok) fillOptions($('#q-order'), orders.data.filter((row) => row.status === '已完成').map((row) => ({
      value: row.order_id, label: `#${row.order_id} ${row.elder_name} · ${row.item_name} · ${row.caregiver_name || '无护工'}`,
    })));
    if (caregivers?.ok) fillOptions($('#q-caregiver'), caregivers.data.map((row) => ({
      value: row.caregiver_id, label: `${row.caregiver_name} · ${row.agency} · 均分 ${row.inspection_avg_score ?? '暂无'}`,
    })));
  }
}

export function init() {
  const root = section();

  const syncTarget = () => {
    const byOrder = $('#q-target-type').value === 'order';
    $('#q-order-field').hidden = !byOrder;
    $('#q-caregiver-field').hidden = byOrder;
  };
  $('#q-target-type').addEventListener('change', syncTarget);
  syncTarget();

  onSubmit($('#random-form'), async (values) => {
    const result = await api('/api/quality/inspections/random', {
      method: 'POST', body: { sample_rate: Number(values.sample_rate), inspection_method: values.inspection_method },
    });
    if (!result.ok) { toast(result.msg, 'error'); return false; }
    toast(`按 ${result.data.sample_rate}% 抽取 ${result.data.created_count} 笔（候选 ${result.data.candidate_count} 笔）`);
    changed();
  });

  onSubmit($('#quality-form'), async (values) => {
    const body = {
      inspection_method: values.inspection_method, score: Number(values.score),
      issue_tags: values.issue_tags.trim(), rectification_requirement: values.rectification_requirement.trim(),
    };
    if (values.target_type === 'order') body.order_id = Number(values.order_id);
    else body.caregiver_id = Number(values.caregiver_id);
    const result = await api('/api/quality/inspections', { method: 'POST', body });
    if (!result.ok) { toast(result.msg, 'error'); return false; }
    toast(`抽查已录入：评分 ${result.data.score}，整改状态「${result.data.rectification_status}」`);
    for (const id of ['q-score', 'q-issues', 'q-requirement']) $(`#${id}`).value = '';
    changed();
  });

  on(root, 'click', '[data-act="result"]', (event, button) => {
    const inspection = qualityTable().rows.find((row) => row.inspection_id === Number(button.dataset.id));
    if (inspection) openPanel($('#quality-op-panel'), { title: `抽查 ${inspection.inspection_id} · 录入结果`, body: resultForm(inspection) });
  });
  on(root, 'click', '[data-act="rectify"]', (event, button) => {
    const inspection = qualityTable().rows.find((row) => row.inspection_id === Number(button.dataset.id));
    if (inspection) openPanel($('#quality-op-panel'), { title: `抽查 ${inspection.inspection_id} · 提交整改`, body: rectifyForm(inspection) });
  });
}

registerPage('quality', { show, topics: ['quality', 'orders'] });
