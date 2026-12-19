// app/navigation.js — 角色与可见页面的映射、页面切换、登录页与应用页的显隐

import { $, $$, clear, h, icon, on } from '../core/dom.js';
import { ROLE_LABELS } from '../core/format.js';

/** 角色导航：以后端返回的角色为依据。前端隐藏入口只是体验，不是权限控制。 */
const ROLE_TABS = {
  '社区管理员': [['dashboard', '总览', 'grid'], ['orders', '订单与派单', 'orders'], ['schedules', '护工排班', 'calendar'],
    ['elders', '老人档案', 'user'], ['subsidy', '补贴申报', 'coins'], ['quality', '质量整改', 'shield'],
    ['line5', '补贴与质量', 'pulse'], ['ops', '运维', 'sliders']],
  '家属': [['orders', '服务订单', 'orders'], ['elders', '家庭档案', 'user']],
  '护工': [['orders', '我的派单', 'orders'], ['schedules', '排班与打卡', 'calendar'], ['quality', '我的整改', 'shield']],
  '机构负责人': [['schedules', '护工与排班', 'calendar'], ['quality', '质量整改', 'shield']],
  '监管人员': [['dashboard', '总览', 'grid'], ['line5', '补贴与质量', 'pulse'], ['subsidy', '补贴监管', 'coins'],
    ['quality', '质量抽查', 'shield'], ['schedules', '工时监管', 'calendar'], ['elders', '老人档案', 'user']],
};

const state = { current: null, onSelect: null };

export function tabsFor(role) {
  return ROLE_TABS[role] || [];
}

export function renderNav(role) {
  const nav = $('#nav');
  clear(nav);
  for (const [id, label, iconName] of tabsFor(role)) {
    nav.appendChild(h('button', { type: 'button', 'data-tab': id, 'aria-controls': `tab-${id}` },
      icon(iconName), h('span', { text: label })));
  }
  if (!nav.dataset.bound) {
    nav.dataset.bound = 'true';
    on(nav, 'click', 'button[data-tab]', (event, button) => state.onSelect?.(button.dataset.tab));
  }
}

/** 只切换 DOM 显隐与标题；数据加载由 bootstrap 负责 */
export function activateTab(id) {
  state.current = id;
  for (const section of $$('section.tab-section')) section.hidden = section.id !== `tab-${id}`;
  for (const button of $$('#nav button')) {
    if (button.dataset.tab === id) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  const entry = tabsFor($('#app-view').dataset.role).find(([tab]) => tab === id);
  $('#page-title').textContent = entry ? entry[1] : '';
}

export const currentPage = () => state.current;

export function showAppView(user) {
  $('#app-view').dataset.role = user.role;
  $('#login-view').hidden = true;
  $('#app-view').hidden = false;
  $('#user-name').textContent = user.name || '';
  $('#user-role').textContent = ROLE_LABELS[user.role] || user.role;
}

export function showLoginView() {
  $('#app-view').hidden = true;
  $('#login-view').hidden = false;
  clear($('#nav'));
  state.current = null;
}

export function onNavigate(handler) {
  state.onSelect = handler;
}
