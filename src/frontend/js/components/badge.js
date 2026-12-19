// components/badge.js — 状态徽标与常用单元格（状态 → 语义色只有这一处映射）

import { h } from '../core/dom.js';
import { toneOf } from '../core/format.js';

/** 状态徽标：圆点 + 文字，不只靠颜色表达 */
export function badge(status, label = status) {
  return h('span', { class: `badge tone-${toneOf(status)}`, text: label ?? '—' });
}

export const tags = (text) => {
  const wrap = h('span');
  for (const tag of String(text || '').split(',').filter(Boolean)) {
    wrap.appendChild(h('span', { class: 'tag', text: tag }));
  }
  return wrap.childNodes.length ? wrap : h('span', { class: 'muted', text: '—' });
};

/** 单元格：主文本 + 次要说明 */
export function cell(main, sub) {
  const box = h('div');
  box.appendChild(h('div', { class: 'cell-main', text: main ?? '—' }));
  if (sub) box.appendChild(h('div', { class: 'cell-sub', text: sub }));
  return box;
}

export const actions = (...buttons) => h('div', { class: 'actions' }, buttons.filter(Boolean));
export const actionButton = (label, act, id, variant = 'ghost') => h('button', {
  type: 'button', class: `btn sm ${variant}`, 'data-act': act, 'data-id': id, text: label,
});
