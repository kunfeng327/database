// features/dashboard — 总览：指标条 + 待派单订单（仅社区管理员有待派单表）

import { $, clear, h } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { getUser } from '../../core/state.js';
import { badge } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { registerPage } from '../../app/bootstrap.js';

// [字段, 名称, 需要提醒时的语义色]
const KPIS = [
  ['elders_normal', '在册老人', null],
  ['orders_active', '进行中订单', null],
  ['orders_timeout', '超时未派单', 'danger'],
  ['plans_to_pause', '待暂停计划', 'warn'],
  ['claims_in_progress', '审核中申报', null],
  ['open_rectifications', '未完成整改', 'warn'],
];

let pendingTable = null;

function renderKpis(data) {
  const strip = clear($('#stat-cards'));
  for (const [key, label, alertTone] of KPIS) {
    const value = Number(data[key] ?? 0);
    const tone = alertTone && value > 0 ? alertTone : null;
    strip.appendChild(h('div', { class: 'kpi', 'data-tone': tone || undefined },
      h('div', { class: 'kpi-value', text: String(value) }),
      h('div', { class: 'kpi-label', text: label })));
  }
}

function renderKpiError(retry) {
  clear($('#stat-cards')).appendChild(h('div', { class: 'kpi' },
    h('div', { class: 'kpi-label', text: '指标加载失败' }),
    h('button', { class: 'btn ghost sm', type: 'button', onclick: retry }, '重试')));
}

async function show() {
  const role = getUser().role;
  const isAdmin = role === '社区管理员';
  $('#pending-panel').hidden = !isAdmin;

  const stats = await api('/api/stats');
  if (stats.ok) renderKpis(stats.data);
  else renderKpiError(show);

  if (!isAdmin) return;
  pendingTable = pendingTable || dataTable($('#pending-table'), {
    empty: '没有待派单的订单',
    columns: [
      { label: '订单', render: (row) => row.order_id },
      { label: '老人', render: (row) => row.elder_name },
      { label: '社区', render: (row) => row.community },
      { label: '服务项目', render: (row) => row.item_name },
      { label: '预约时间', render: (row) => row.appoint_time },
      { label: '已等待', numeric: true, render: (row) => `${row.waited_min} 分钟` },
      { label: '状态', render: (row) => badge(row.timeout_flag) },
    ],
  });
  pendingTable.loading();
  const rows = await api('/api/pending-orders');
  if (rows.ok) pendingTable.set(rows.data);
  else pendingTable.error(rows.msg, show);
}

registerPage('dashboard', { show, topics: ['orders', 'elders', 'subsidy', 'quality', 'plans'] });
