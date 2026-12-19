// core/feedback.js — toast、二次确认、提交中状态（不决定业务是否允许执行）

import { $, h, icon } from './dom.js';

let toastTimer = null;

/** 轻提示：type = ok | error | info。固定位置，不做位移动画 */
export function toast(message, type = 'ok') {
  const el = $('#toast');
  el.textContent = message;
  el.className = type === 'ok' ? '' : type;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, type === 'error' ? 5200 : 3200);
}

/** 把按钮置为“处理中”并禁用，防止重复提交 */
export function setBusy(button, busy, text = '处理中…') {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = text;
    button.setAttribute('aria-busy', 'true');
    button.disabled = true;
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.removeAttribute('aria-busy');
    button.disabled = false;
    delete button.dataset.label;
  }
}

/** 提交期间置忙，结束后恢复。返回的函数只负责恢复，调用方在 finally 里执行 */
export function busy(button, text) {
  setBusy(button, true, text);
  return () => setBusy(button, false, text);
}

/**
 * 危险操作的二次确认。返回 Promise<boolean>。
 * 使用原生 <dialog>：焦点被约束在对话框内，Esc 关闭。
 */
export function confirmAction({ title, message, confirmText = '确认', tone = 'danger' }) {
  const dialog = $('#confirm-dialog');
  return new Promise((resolve) => {
    $('.confirm-inner h2', dialog).textContent = title;
    $('.confirm-inner p', dialog).textContent = message;
    const ok = $('.confirm-actions .btn.confirm', dialog);
    ok.textContent = confirmText;
    ok.className = `btn confirm ${tone === 'danger' ? 'danger' : ''}`;
    const cancel = $('.confirm-actions .btn.cancel', dialog);
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      ok.removeEventListener('click', onOk);
      cancel.removeEventListener('click', onCancel);
      dialog.removeEventListener('close', onClose);
      dialog.close();
      resolve(value);
    };
    const onOk = () => finish(true);
    const onCancel = () => finish(false);
    const onClose = () => finish(false);
    ok.addEventListener('click', onOk);
    cancel.addEventListener('click', onCancel);
    dialog.addEventListener('close', onClose);
    dialog.showModal();
    cancel.focus();
  });
}

/**
 * 行内操作面板：在页面内展开，不遮挡表格、不打断流程。
 * host 是页面里的 .op-panel 容器；body 是节点或节点数组。
 */
export function openPanel(host, { title, body }) {
  $('.op-panel-head h2', host).textContent = title;
  const slot = $('.op-panel-body', host);
  while (slot.firstChild) slot.removeChild(slot.firstChild);
  for (const node of Array.isArray(body) ? body : [body]) slot.appendChild(node);
  host.hidden = false;
  host.scrollIntoView?.({ block: 'nearest' });
  const first = slot.querySelector('input:not([type=hidden]), select, textarea');
  if (first) first.focus({ preventScroll: true });
  return () => closePanel(host);
}

/** 展示静态表单面板（表单已写在页面里）：只设标题、显示并聚焦首个控件 */
export function revealPanel(host, title) {
  $('.op-panel-head h2', host).textContent = title;
  host.hidden = false;
  const first = host.querySelector('input:not([type=hidden]):not(:disabled), select, textarea');
  first?.focus({ preventScroll: true });
  host.scrollIntoView?.({ block: 'nearest' });
}

/** 关闭页面里所有 [data-close] 按钮所在的行内面板（在 document 上委托一次即可） */
export function bindPanelClose(root) {
  root.addEventListener('click', (event) => {
    const button = event.target.closest('[data-close]');
    if (button) closePanel(button.closest('.op-panel'));
  });
}

/** 关闭行内面板。不清空内容：静态表单面板的表单要保留，动态面板下次打开时会自行重建 */
export function closePanel(host) {
  host.hidden = true;
}

/** 提示条：type = ok | warn | danger | info */
export function alertBox(type, message) {
  const names = { ok: 'check', warn: 'alert', danger: 'alert', info: 'clock' };
  return h('div', { class: `alert ${type}`, role: type === 'danger' ? 'alert' : 'status' },
    icon(names[type] || 'alert', 'ico sm'), h('div', { text: message }));
}
