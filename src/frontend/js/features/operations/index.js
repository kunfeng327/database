// features/operations — 运维：评估到期的照护计划预览与批量暂停（调用存储过程）

import { $, h } from '../../core/dom.js';
import { api } from '../../core/api.js';
import { toast, confirmAction, setBusy } from '../../core/feedback.js';
import { badge, cell } from '../../components/badge.js';
import { dataTable } from '../../components/table.js';
import { registerPage, invalidate } from '../../app/bootstrap.js';

const table = () => dataTable($('#expired-table'), {
  empty: '没有需要暂停的计划',
  columns: [
    { label: '计划', render: (row) => row.plan_id },
    { label: '老人', render: (row) => row.elder_name },
    { label: '服务包', render: (row) => row.package_name },
    { label: '当前状态', render: (row) => badge(row.status) },
    { label: '评估到期', render: (row) => cell(row.expire_date, '已过期') },
  ],
});

let preview = [];

async function show() {
  table().loading();
  const result = await api('/api/maintenance/expired-preview');
  if (result.ok) { preview = result.data; table().set(preview); }
  else { preview = []; table().error(result.msg, show); }
  $('#btn-pause').disabled = !result.ok || !preview.length;
}

export function init() {
  $('#btn-pause').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    const yes = await confirmAction({
      title: `暂停 ${preview.length} 份过期计划`,
      message: '这些老人的最新能力评估已过期。执行存储过程后计划置为“暂停”（原因：评估过期），复评后可自动恢复。',
      confirmText: '执行暂停',
    });
    if (!yes) return;
    button.disabled = true;
    setBusy(button, true, '执行中…');
    const result = await api('/api/maintenance/pause-expired-plans', { method: 'POST' });
    setBusy(button, false);
    if (!result.ok) { toast(result.msg, 'error'); return; }
    toast(`存储过程执行完成：暂停了 ${result.data.paused_plans} 份照护计划`);
    invalidate('plans', 'elders', 'dashboard');
  });
}

registerPage('ops', { show, topics: ['plans'] });
