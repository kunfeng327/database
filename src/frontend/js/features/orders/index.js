// features/orders — 订单列表、下单、推荐护工、派单、完成确认、改派
//
// 两个区块：list（订单）/ create（下单，仅家属与社区管理员）。
// 派单相关的操作面板在列表上方展开，不遮挡表格。

import { $, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { fmtYuan, fmtRate, fromDateTimeInput, toDateTimeInput, addMinutes } from '../../core/format.js';
import { getElders, getItems, getUser, loadShared } from '../../core/state.js';
import { toast, confirmAction, openPanel, closePanel } from '../../core/feedback.js';
import { badge, cell, actions, actionButton } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { initBlocks, showBlock } from '../../components/blocks.js';
import { fillOptions, onSubmit } from '../../components/form.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const section = () => $('#tab-orders');
const panel = () => $('#order-op-panel');
const role = () => getUser().role;
let recommendOrderId = 0;     // 推荐护工面板对应的订单

const orderTable = () => dataTable($('#order-table'), {
  empty: '还没有订单',
  columns: [
    { label: '订单', render: (row) => row.order_id },
    { label: '老人', render: (row) => cell(row.elder_name, row.community) },
    { label: '服务项目', render: (row) => cell(row.item_name, row.service_note) },
    { label: '预约时间', render: (row) => row.appoint_time },
    { label: '渠道', render: (row) => row.channel },
    { label: '金额', numeric: true, render: (row) => fmtYuan(row.amount) },
    { label: '状态', render: (row) => badge(row.status) },
    { label: '护工', render: (row) => row.caregiver_name || '—' },
    { label: '操作', right: true, hide: () => role() === '家属', render: renderActions },
  ],
});

function renderActions(row) {
  const current = role();
  if (current === '社区管理员') {
    if (row.status === '待派单') return actions(actionButton('推荐护工', 'recommend', row.order_id, ''));
    if (row.status === '已派单' && row.dispatch_id) {
      return actions(actionButton('完成', 'complete', row.dispatch_id, ''),
        actionButton('改派', 'reassign', row.dispatch_id));
    }
    if (row.status === '服务中' && row.dispatch_id) return actions(actionButton('完成', 'complete', row.dispatch_id, ''));
  }
  if (current === '护工' && row.dispatch_id && row.status === '已派单') {
    return actions(actionButton('完成服务', 'complete', row.dispatch_id, ''));
  }
  return '';
}

async function refresh() {
  const table = orderTable();
  table.loading();
  const result = await api('/api/orders');
  if (result.ok) table.set(result.data);
  else table.error(result.msg, show);
}

/** 派单、完成、改派之后：订单、排班、总览都会变化 */
function changed() {
  invalidate('orders', 'schedules', 'dashboard');
}

// ---------------------------------------------------------------- 推荐护工 → 派单
async function openRecommend(orderId) {
  recommendOrderId = orderId;
  const result = await api(`/api/orders/${orderId}/recommend`);
  const body = h('div');
  if (!result.ok) {
    body.appendChild(h('p', { class: 'muted', text: result.msg }));
  } else if (!result.data.length) {
    body.appendChild(h('p', { class: 'muted', text: '没有符合条件的护工：需要在岗、证书有效、服务区域覆盖、对应班次有余量且无未完成整改。' }));
  } else {
    const list = dataTable(h('table', { class: 'data' }), {
      columns: [
        { label: '护工', render: (row) => cell(row.name, row.agency) },
        { label: '证书', render: (row) => row.cert_type },
        { label: '评分', numeric: true, render: (row) => row.rating },
        { label: '班次', render: (row) => `${row.shift} ${row.booked}/${row.capacity}` },
        { label: '', right: true, render: (row) => actions(actionButton('派单', 'dispatch', `${row.caregiver_id}`, '')) },
      ],
    });
    body.appendChild(list);
    list.set(result.data);
  }
  openPanel(panel(), { title: `订单 ${orderId} · 推荐护工`, body });
}

async function doDispatch(orderId, caregiverId) {
  const result = await api(`/api/orders/${orderId}/dispatch`, { method: 'POST', body: { caregiver_id: Number(caregiverId) } });
  if (!result.ok) { toast(`派单被拒绝：${result.msg}`, 'error'); return; }
  toast(`已派单，派单编号 ${result.data.dispatch_id}`);
  closePanel(panel());
  changed();
}

// ---------------------------------------------------------------- 完成确认
function openComplete(dispatchId) {
  const note = h('textarea', { name: 'service_note', maxlength: '200', placeholder: '服务记录，如：助餐送达，老人用餐正常，家属已签字' });
  const submit = h('button', { class: 'btn', type: 'button' }, '确认完成');
  const form = h('form', { class: 'form-grid' },
    h('div', { class: 'field wide' }, h('label', { text: '服务记录' }), note),
    h('div', { class: 'form-actions wide' }, submit));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    const result = await api(`/api/dispatches/${dispatchId}/complete`, {
      method: 'POST', body: { service_note: note.value.trim() || '服务完成' },
    });
    submit.disabled = false;
    if (!result.ok) { toast(result.msg, 'error'); return; }
    toast('服务已完成，订单可用于补贴申报');
    closePanel(panel());
    changed();
  });
  openPanel(panel(), { title: `派单 ${dispatchId} · 完成服务`, body: form });
}

// ---------------------------------------------------------------- 改派
async function openReassign(dispatchId) {
  const reason = h('input', { name: 'reason', maxlength: '100', placeholder: '改派原因，如：护工临时请假' });
  const form = h('form', { class: 'form-grid' },
    h('div', { class: 'field wide' }, h('label', { text: '改派原因' }), reason),
    h('div', { class: 'form-actions wide' },
      h('button', { class: 'btn danger', type: 'submit' }, '确认改派')));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const yes = await confirmAction({
      title: `改派派单 ${dispatchId}`,
      message: '原派单记录会保留，订单回到“待派单”，排班余量随之释放。',
      confirmText: '确认改派',
    });
    if (!yes) return;
    const result = await api(`/api/dispatches/${dispatchId}/reassign`, {
      method: 'POST', body: { reason: reason.value.trim() },
    });
    if (!result.ok) { toast(result.msg, 'error'); return; }
    toast('已改派，可重新推荐护工');
    closePanel(panel());
    changed();
  });
  openPanel(panel(), { title: `派单 ${dispatchId} · 改派`, body: form });
}

// ---------------------------------------------------------------- 下单
function renderOrderForm() {
  const current = role();
  const elders = getElders().filter((row) => row.elder_status === '正常');
  fillOptions($('#f-elder'), elders.map((row) => ({
    value: row.elder_id, label: `${row.name}（${row.community}${row.assess_expired ? '，评估已过期' : ''}）`,
  })));
  fillOptions($('#f-item'), getItems().map((row) => ({
    value: row.item_id,
    label: `${row.name} · ${fmtRate(row.guide_price, row.unit)}${row.subsidizable ? ' · 可补贴' : ''}`,
  })));
  if (!$('#f-time').value) $('#f-time').value = toDateTimeInput(addMinutes(new Date(), 26 * 60));
  $('#f-channel').value = current === '家属' ? '家属端' : '社区代下单';
}

async function show() {
  const current = role();
  const canCreate = current === '家属' || current === '社区管理员';
  initBlocks(section(), canCreate ? ['list', 'create'] : ['list']);
  $('#f-elder-field').hidden = current === '家属';     // 家属自动绑定老人
  $('#f-channel-field').hidden = current === '家属';
  $('#orders-title').textContent = current === '护工' ? '我的派单' : current === '家属' ? '家庭服务订单' : '服务订单';

  await loadShared();
  if (canCreate) renderOrderForm();
  await refresh();
}

export function init() {
  const root = section();

  // 推荐护工面板里的“派单”按钮只带护工编号，订单编号取自打开面板时的上下文
  on(root, 'click', '[data-act="recommend"]', (event, button) => openRecommend(Number(button.dataset.id)));
  on(root, 'click', '[data-act="dispatch"]', (event, button) => doDispatch(recommendOrderId, button.dataset.id));
  on(root, 'click', '[data-act="complete"]', (event, button) => openComplete(Number(button.dataset.id)));
  on(root, 'click', '[data-act="reassign"]', (event, button) => openReassign(Number(button.dataset.id)));

  onSubmit($('#order-form'), async (values) => {
    const current = role();
    const body = {
      item_id: Number(values.item_id),
      appoint_time: fromDateTimeInput(values.appoint_time),
      channel: current === '家属' ? '家属端' : values.channel,
    };
    if (current === '社区管理员') body.elder_id = Number($('#f-elder').value);
    const result = await api('/api/orders', { method: 'POST', body });
    if (!result.ok) { $('#order-form-error').textContent = result.msg; return false; }
    $('#order-form-error').textContent = '';
    toast(`下单成功：订单 ${result.data.order_id}，金额 ${fmtYuan(result.data.amount)}`);
    showBlock(section(), 'list');
    changed();
  });
}

registerPage('orders', { show, topics: ['orders', 'elders'] });
