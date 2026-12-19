// app/auth.js — 登录、登出、恢复会话。不负责任何业务页面。

import { api, setCsrfToken } from '../core/api.js';
import { resetShared, setUser } from '../core/state.js';

async function applySession(me) {
  setCsrfToken(me.csrf_token);
  setUser(me);
  return me;
}

/** 登录：成功后读取 /api/me 拿到完整身份与 CSRF 令牌 */
export async function login(username, password) {
  const result = await api('/api/login', { method: 'POST', body: { username, password } });
  if (!result.ok) return result;
  return resume();
}

/** 恢复会话：已登录则返回用户信息，否则返回 null */
export async function resume() {
  const me = await api('/api/me');
  if (!me.ok) {
    setCsrfToken('');
    setUser(null);
    return null;
  }
  return applySession(me.data);
}

export async function logout() {
  await api('/api/logout', { method: 'POST' });
  setCsrfToken('');
  setUser(null);
  resetShared();
}
