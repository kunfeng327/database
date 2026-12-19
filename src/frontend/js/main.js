// main.js — 唯一入口：初始化应用（登录 / 会话恢复 / 导航），业务逻辑都在各模块里

import { $, h } from './core/dom.js';
import { loadShared } from './core/state.js';
import { toast, bindPanelClose } from './core/feedback.js';
import { onSubmit } from './components/form.js';
import { login, logout, resume } from './app/auth.js';
import { onNavigate, renderNav, showLoginView } from './app/navigation.js';
import { openPage, startApp } from './app/bootstrap.js';

import * as dashboard from './features/dashboard/index.js';
import * as elders from './features/elders/index.js';
import * as orders from './features/orders/index.js';
import * as schedules from './features/schedules/index.js';
import * as subsidy from './features/subsidy/index.js';
import * as quality from './features/quality/index.js';
import * as line5 from './features/line5/index.js';
import * as operations from './features/operations/index.js';

// 演示账号：[登录名, 角色, 说明]
const DEMO_ACCOUNTS = [
  ['shequ', '社区管理员', '全部功能'],
  ['jiashu', '家属', '陈桂香家'],
  ['jiashu2', '家属', '李淑珍家'],
  ['hugong', '护工', '王秀兰'],
  ['jigou', '机构负责人', '排班与整改'],
  ['jianguan', '监管人员', '补贴与质量'],
];
const DEMO_PASSWORD = '123456';

async function enter(user) {
  await loadShared();
  await startApp(user, { renderNav });
}

async function handleLogin(username, password) {
  const error = $('#login-error');
  error.textContent = '';
  const user = await login(username.trim(), password);
  if (!user) return error.textContent = '账号或密码错误，或账号已被锁定';
  $('#lg-pass').value = '';
  await enter(user);
}

function renderDemoAccounts() {
  const grid = $('#demo-accounts');
  for (const [username, roleName, note] of DEMO_ACCOUNTS) {
    const button = h('button', { type: 'button', 'data-user': username },
      h('b', { text: roleName }), h('span', { text: note }));
    grid.appendChild(button);
  }
  $('#login-form').reset();
}

function bindEvents() {
  onSubmit($('#login-form'), ({ username, password }) => handleLogin(username, password), { busyText: '登录中…' });

  $('#demo-accounts').addEventListener('click', async (event) => {
    const button = event.target.closest('[data-user]');
    if (!button) return;
    $('#lg-user').value = button.dataset.user;
    await handleLogin(button.dataset.user, DEMO_PASSWORD);
  });

  $('#btn-logout').addEventListener('click', async () => {
    await logout();
    showLoginView();
    toast('已退出登录', 'info');
  });

  // 会话失效：回到登录页并说明原因，不丢掉用户正在填的内容以外的任何状态
  window.addEventListener('app:unauthorized', () => {
    showLoginView();
    $('#login-error').textContent = '登录已过期，请重新登录';
  });

  onNavigate((id) => { openPage(id); });
  bindPanelClose(document);
}

async function boot() {
  for (const feature of [dashboard, elders, orders, schedules, subsidy, quality, line5, operations]) {
    feature.init?.();
  }
  renderDemoAccounts();
  bindEvents();

  const user = await resume();          // 刷新页面后恢复会话
  if (user) await enter(user);
  else showLoginView();
}

boot();
