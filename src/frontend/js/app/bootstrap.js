// app/bootstrap.js — 页面注册与数据加载编排。
//
// 每个业务模块注册自己的页面：show() 负责加载并渲染本页数据，topics 声明它关心哪些数据。
// 某个操作改变了数据时发布 topic（invalidate('orders')）：当前可见的页面立即重新加载，
// 其他页面只标记为过期，等下次进入时再加载——切页不会重复请求，也不会显示旧数据。

import { $ } from '../core/dom.js';
import { toast } from '../core/feedback.js';
import { activateTab, currentPage, showAppView, tabsFor } from './navigation.js';

const pages = new Map();      // id -> { show, topics:Set, stale, running, loaded }
let starting = false;

/**
 * 注册页面。def: { show: async () => {}, topics: ['orders', …] }
 * topics 声明它关心哪些数据；能否进入由 navigation 的角色导航决定。
 */
export function registerPage(id, def) {
  pages.set(id, {
    show: def.show,
    topics: new Set(def.topics || []),
    stale: true,
    running: false,
    loaded: false,
  });
}

/** 声明某些数据已变化：可见页面立即刷新，其余页面标记过期 */
export function invalidate(...topics) {
  for (const [id, page] of pages) {
    if (!topics.some((topic) => page.topics.has(topic))) continue;
    page.stale = true;
    if (id === currentPage() && page.loaded && !page.running) load(id);
  }
}

async function load(id) {
  const page = pages.get(id);
  if (!page) return;
  page.stale = false;
  page.running = true;
  try {
    await page.show();
    page.loaded = true;
  } catch (error) {
    console.error(`页面 ${id} 加载失败`, error);
    toast(`页面加载失败：${error?.message || '未知错误'}`, 'error');
  } finally {
    page.running = false;
    if (page.stale && id === currentPage()) load(id);     // 加载期间数据又变了：再加载一次
  }
}

/** 进入某个页面（导航点击与首次登录共用）。角色导航里没有的页面不会加载。 */
export async function openPage(id) {
  const role = $('#app-view').dataset.role;
  if (!tabsFor(role).some(([tab]) => tab === id)) return;
  activateTab(id);
  const page = pages.get(id);
  if (!page) return;
  if (page.stale || !page.loaded) await load(id);
}

/** 登录成功后的启动顺序：渲染导航 → 加载共享基础数据 → 打开该角色的第一个页面 */
export async function startApp(user, { renderNav }) {
  if (starting) return;
  starting = true;
  try {
    showAppView(user);
    renderNav(user.role);
    for (const page of pages.values()) { page.stale = true; page.loaded = false; }
    const first = tabsFor(user.role)[0];
    if (first) await openPage(first[0]);
  } finally {
    starting = false;
  }
}
