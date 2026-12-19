// features/schedules — 签到签退、批量排班、排班余量、证书预警与工时汇总
//
// 四个区块：checkin（签到签退）/ manage（排班管理）/ grid（排班余量）/ summary（预警与工时），按角色裁剪。
// 签到签退只上报经纬度，围栏结论由后端计算；这里提供三种定位方式，
// 其中“服务点内 / 围栏外”用接口返回的社区服务点坐标做演示。

import { $, h, on } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { fmtNum, fromDateTimeInput, toDateTimeInput, addMinutes } from '../../core/format.js';
import { getUser } from '../../core/state.js';
import { toast, confirmAction, openPanel, closePanel } from '../../core/feedback.js';
import { badge, cell, actions, actionButton } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { initBlocks } from '../../components/blocks.js';
import { fillOptions, onSubmit } from '../../components/form.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const section = () => $('#tab-schedules');
const role = () => getUser().role;

const BLOCKS_BY_ROLE = {
  '护工': ['checkin', 'grid', 'summary'],
  '社区管理员': ['checkin', 'manage', 'grid', 'summary'],
  '机构负责人': ['manage', 'grid', 'summary'],
  '监管人员': ['checkin', 'grid', 'summary'],
};

// ---------------------------------------------------------------- 定位方式
const OUTSIDE_OFFSET = 0.06;     // 纬度偏移约 6.7 公里，超出任何社区的围栏半径

/**
 * 定位控件：三种方式切换，并显示当前经纬度。
 * 返回 { element, setReference(ref), get(): { longitude, latitude } }
 */
function locateControl() {
  const state = { longitude: null, latitude: null, reference: null };
  const readout = h('span', { class: 'locate-readout', 'aria-live': 'polite' });
  const buttons = [['center', '服务点内'], ['outside', '围栏外'], ['gps', '浏览器定位']].map(([mode, label]) => h('button', {
    type: 'button', class: 'btn ghost sm', 'data-loc': mode, 'aria-pressed': 'false', text: label,
  }));
  const element = h('div', { class: 'locate' }, h('div', { class: 'btn-group', role: 'group', 'aria-label': '定位方式' }, buttons), readout);

  function paint(active) {
    for (const button of buttons) button.setAttribute('aria-pressed', button.dataset.loc === active ? 'true' : 'false');
    readout.textContent = state.longitude === null
      ? '尚未定位'
      : `经度 ${state.longitude.toFixed(6)} · 纬度 ${state.latitude.toFixed(6)}`;
  }
  function useCenter() {
    if (!state.reference || state.reference.fence_lng === null) {
      state.longitude = state.latitude = null;
      paint('center');
      readout.textContent = '选择派单后自动定位';
      return;
    }
    state.longitude = Number(state.reference.fence_lng) + 0.0004;    // 服务点旁约 40 米
    state.latitude = Number(state.reference.fence_lat) + 0.0002;
    paint('center');
  }

  for (const button of buttons) {
    button.addEventListener('click', async () => {
      if (button.dataset.loc === 'center') useCenter();
      else if (button.dataset.loc === 'outside') {
        if (!state.reference || state.reference.fence_lng === null) { toast('该社区未配置服务点坐标，无法模拟围栏外', 'error'); return; }
        state.longitude = Number(state.reference.fence_lng);
        state.latitude = Number(state.reference.fence_lat) + OUTSIDE_OFFSET;
        paint('outside');
      } else {
        if (!navigator.geolocation) { toast('当前浏览器不支持定位', 'error'); return; }
        button.disabled = true;
        navigator.geolocation.getCurrentPosition((position) => {
          button.disabled = false;
          state.longitude = position.coords.longitude;
          state.latitude = position.coords.latitude;
          paint('gps');
        }, () => {
          button.disabled = false;
          toast('未能获取浏览器定位，可改用“服务点内”', 'error');
        }, { timeout: 8000 });
      }
    });
  }

  return {
    element,
    setReference(reference) { state.reference = reference || null; useCenter(); },
    get: () => ({ longitude: state.longitude, latitude: state.latitude }),
  };
}

// ---------------------------------------------------------------- 表格
const schedTable = () => dataTable($('#sched-table'), {
  empty: '这个区间内没有排班',
  searchText: (row) => `${row.caregiver_name} ${row.caregiver_id} ${row.work_date} ${row.shift}`,
  columns: [
    { label: '日期', render: (row) => row.work_date },
    { label: '班次', render: (row) => row.shift },
    { label: '护工', render: (row) => cell(row.caregiver_name, row.cert_type) },
    { label: '证书到期', render: (row) => cell(row.cert_expire, row.cert_valid ? null : '已过期') },
    { label: '已接 / 可接', numeric: true, render: (row) => `${row.booked} / ${row.capacity}` },
    { label: '余量', numeric: true, render: (row) => row.remaining },
  ],
});
const whTable = () => dataTable($('#wh-table'), {
  empty: '还没有工时记录，签到后会出现在这里',
  searchText: (row) => `${row.caregiver_name} ${row.elder_name} ${row.item_name} ${row.fence_result} ${row.review_status}`,
  columns: [
    { label: '工时', render: (row) => row.work_hour_id },
    { label: '订单 / 老人', render: (row) => cell(`#${row.order_id} ${row.elder_name}`, row.item_name) },
    { label: '护工', render: (row) => row.caregiver_name },
    { label: '签到', render: (row) => row.checkin_time },
    { label: '签退', render: (row) => row.checkout_time || '服务中' },
    {
      label: '围栏',
      render: (row) => (row.fence_result === '通过'
        ? h('span', { class: 'fence-ok', text: row.fence_distance_m == null ? '通过' : `通过 · ${Math.round(row.fence_distance_m)} 米` })
        : h('span', { class: 'fence-bad', text: `围栏外异常${row.fence_distance_m == null ? '' : ` · ${Math.round(row.fence_distance_m)} 米`}` })),
    },
    { label: '有效工时', numeric: true, render: (row) => fmtNum(row.valid_hours) },
    { label: '认定', render: (row) => badge(row.review_status) },
    { label: '操作', right: true, render: renderWorkHourActions },
  ],
});
const warnTable = () => dataTable($('#warn-table'), {
  empty: '没有过期或临期的证书',
  columns: [
    { label: '护工', render: (row) => cell(row.caregiver_name, row.agency) },
    { label: '证书', render: (row) => `${row.cert_type} ${row.cert_level || ''}` },
    { label: '到期日', render: (row) => row.cert_expire },
    { label: '剩余', numeric: true, render: (row) => `${row.days_remaining} 天` },
    { label: '预警', render: (row) => badge(row.days_remaining < 0 ? '已过期' : '即将到期') },
  ],
});
const summaryTable = () => dataTable($('#summary-table'), {
  columns: [
    { label: '护工', render: (row) => cell(row.caregiver_name, row.agency) },
    { label: '已认定单量', numeric: true, render: (row) => row.service_count },
    { label: '汇总有效工时', numeric: true, render: (row) => fmtNum(row.total_valid_hours) },
    { label: '档案累计工时', numeric: true, render: (row) => fmtNum(row.archive_total_hours) },
  ],
});

function renderWorkHourActions(row) {
  const current = role();
  if (!row.checkout_time && (current === '护工' || current === '社区管理员')) {
    return actions(actionButton('签退', 'checkout', row.work_hour_id, ''));
  }
  if (row.review_status === '待人工复核' && ['社区管理员', '机构负责人', '监管人员'].includes(current)) {
    return actions(actionButton('通过', 'review-pass', row.work_hour_id, ''),
      actionButton('驳回', 'review-reject', row.work_hour_id));
  }
  return '';
}

// ---------------------------------------------------------------- 签到
let pendingDispatches = [];
let checkinLocate = null;

function renderPending() {
  fillOptions($('#l3-dispatch'), pendingDispatches.map((row) => ({
    value: row.dispatch_id,
    label: `#${row.dispatch_id} ${row.elder_name} · ${row.item_name} · ${row.appoint_time}`,
  })), { placeholder: '没有待上门签到的派单' });
  syncCheckinReference();
  $('#checkin-submit').disabled = !pendingDispatches.length;
}

function syncCheckinReference() {
  const selected = pendingDispatches.find((row) => String(row.dispatch_id) === $('#l3-dispatch').value);
  checkinLocate.setReference(selected ? { fence_lng: selected.fence_lng, fence_lat: selected.fence_lat } : null);
}

// ---------------------------------------------------------------- 签退与复核
function openCheckout(workHour) {
  const locate = locateControl();
  locate.setReference({ fence_lng: workHour.fence_lng, fence_lat: workHour.fence_lat });
  const checkin = new Date(workHour.checkin_time.replace(' ', 'T'));
  const time = h('input', { name: 'checkout_time', type: 'datetime-local', required: true,
    value: toDateTimeInput(checkin > new Date() ? addMinutes(checkin, 90) : addMinutes(new Date(), 5)) });
  const submit = h('button', { class: 'btn', type: 'submit' }, '确认签退');
  const form = h('form', { class: 'form-grid' },
    h('div', { class: 'field' }, h('label', { text: '签退时间' }), time),
    h('div', { class: 'field wide' }, h('span', { class: 'label', text: '签退定位' }), locate.element),
    h('div', { class: 'form-actions wide' }, submit));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const coords = locate.get();
    if (coords.longitude === null) { toast('缺少定位坐标，不能签退', 'error'); return; }
    submit.disabled = true;
    const result = await api(`/api/line3/work-hours/${workHour.work_hour_id}/checkout`, {
      method: 'POST', body: { checkout_time: fromDateTimeInput(time.value), longitude: coords.longitude, latitude: coords.latitude },
    });
    submit.disabled = false;
    if (!result.ok) { toast(result.msg, 'error'); return; }
    const data = result.data;
    toast(data.review_status === '待人工复核'
      ? `围栏外异常：有效工时记 0，已转人工复核（距离 ${Math.round(data.fence_distance_m)} 米）`
      : `已签退：有效工时 ${fmtNum(data.valid_hours)} 小时`, data.review_status === '待人工复核' ? 'info' : 'ok');
    closePanel($('#checkout-panel'));
    invalidate('schedules');
  });
  openPanel($('#checkout-panel'), { title: `工时 ${workHour.work_hour_id} · 签退`, body: form });
}

async function reviewWorkHour(workHourId, decision) {
  const label = decision === '复核通过' ? '复核通过（按签到签退时间计工时）' : '驳回（有效工时记 0）';
  const yes = await confirmAction({
    title: `工时 ${workHourId} · ${decision}`,
    message: `确认后该记录将标记为“${decision}”，护工累计工时随之调整。`,
    confirmText: label,
    tone: decision === '复核通过' ? 'primary' : 'danger',
  });
  if (!yes) return;
  const result = await api(`/api/line3/work-hours/${workHourId}/review`, { method: 'POST', body: { decision } });
  if (!result.ok) { toast(result.msg, 'error'); return; }
  toast(`工时 ${workHourId} 已${decision}`);
  invalidate('schedules');
}

// ---------------------------------------------------------------- 页面加载
async function show() {
  const current = role();
  const canCheckin = current === '护工' || current === '社区管理员';
  const managesSchedules = current === '社区管理员' || current === '机构负责人';
  initBlocks(section(), BLOCKS_BY_ROLE[current] || ['grid', 'summary']);
  $('#checkin-panel').hidden = !canCheckin;
  $('#cert-warn-panel').hidden = current === '护工';
  // 监管人员只看工时记录：区块名随之变化
  section().querySelector('[role="tab"][data-block="checkin"]').textContent = canCheckin ? '签到签退' : '工时记录';

  const tables = [schedTable(), whTable(), warnTable(), summaryTable()];
  for (const table of tables) table.loading();

  const [schedules, hours, caregivers, warnings, summary, pending] = await Promise.all([
    api('/api/schedules'),
    api('/api/line3/work-hours'),
    managesSchedules ? api('/api/line3/caregivers') : null,
    current === '护工' ? null : api('/api/line3/cert-warnings'),
    api('/api/line3/summary'),
    canCheckin ? api('/api/line3/pending-checkin') : null,
  ]);
  const apply = (table, result, rows) => (result?.ok ? table.set(rows) : table.error(result?.msg || '无权查看', show));
  apply(schedTable(), schedules, schedules?.data);
  apply(whTable(), hours, hours?.data);
  apply(warnTable(), warnings, warnings?.data ?? []);
  apply(summaryTable(), summary, summary?.data);

  if (managesSchedules && caregivers?.ok) {
    fillOptions($('#l3-cg'), caregivers.data.map((row) => ({
      value: row.caregiver_id, label: `${row.name} · ${row.agency} · ${row.on_duty}`,
    })));
    const day = (offset) => toDateTimeInput(addMinutes(new Date(), offset * 1440)).slice(0, 10);
    $('#l3-start-date').value ||= day(2);
    $('#l3-end-date').value ||= day(4);
  }
  if (canCheckin) {
    pendingDispatches = pending.ok ? pending.data : [];
    if (!pending.ok) toast(pending.msg, 'error');
    renderPending();
    $('#l3-in-time').value ||= toDateTimeInput(new Date());
  }
}

export function init() {
  const root = section();

  checkinLocate = locateControl();
  $('#checkin-locate').replaceWith(checkinLocate.element);
  $('#l3-dispatch').addEventListener('change', syncCheckinReference);

  onSubmit($('#checkin-form'), async (values) => {
    const coords = checkinLocate.get();
    if (coords.longitude === null) { $('#checkin-error').textContent = '缺少定位坐标，不能签到'; return false; }
    const result = await api('/api/line3/work-hours/checkin', {
      method: 'POST',
      body: {
        dispatch_id: Number(values.dispatch_id), checkin_time: fromDateTimeInput(values.checkin_time),
        checkin_location: values.checkin_location, longitude: coords.longitude, latitude: coords.latitude,
      },
    });
    if (!result.ok) { $('#checkin-error').textContent = result.msg; return false; }
    $('#checkin-error').textContent = '';
    toast(result.data.fence_result === '通过'
      ? `已签到，生成工时单 #${result.data.work_hour_id}（围栏内）`
      : `已签到，但定位在围栏外：签退后将转人工复核`, result.data.fence_result === '通过' ? 'ok' : 'info');
    invalidate('schedules', 'orders');
  });

  onSubmit($('#batch-form'), async (values) => {
    const result = await api('/api/line3/schedules/batch', {
      method: 'POST',
      body: { ...values, caregiver_id: Number(values.caregiver_id), capacity: Number(values.capacity) },
    });
    if (!result.ok) { $('#batch-error').textContent = result.msg; return false; }
    $('#batch-error').textContent = '';
    toast(`已生成 ${result.data.created_count} 天排班，冲突的日期已自动跳过`);
    invalidate('schedules');
  });

  on(root, 'click', '[data-act="checkout"]', (event, button) => {
    const workHour = whTable().rows.find((row) => row.work_hour_id === Number(button.dataset.id));
    if (workHour) openCheckout(workHour);
  });
  on(root, 'click', '[data-act="review-pass"]', (event, button) => reviewWorkHour(Number(button.dataset.id), '复核通过'));
  on(root, 'click', '[data-act="review-reject"]', (event, button) => reviewWorkHour(Number(button.dataset.id), '复核驳回'));
}

registerPage('schedules', { show, topics: ['schedules', 'orders'] });
