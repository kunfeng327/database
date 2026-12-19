// core/api.js — fetch 封装与统一错误处理。业务模块不得各自散落裸 fetch。

const CSRF_EXEMPT = new Set(['/api/login', '/api/logout']);
let csrfToken = '';

/** 由 auth 模块在登录成功、恢复会话后写入；写请求统一通过这里带上请求头 */
export function setCsrfToken(token) {
  csrfToken = token || '';
}
export const getCsrfToken = () => csrfToken;

const GENERIC_MESSAGES = {
  403: '没有权限执行该操作',
  404: '请求的数据不存在',
  500: '服务器处理出错，请稍后重试',
};

/**
 * 发起请求。统一返回 { ok, status, msg, data }：
 * - 网络异常、非 JSON 响应、HTTP 错误都在这里转成可读的 msg；
 * - 401（会话失效）广播 app:unauthorized，由 app 层统一处理，业务模块不必重复实现；
 * - 500 不把服务端原始信息展示给用户，避免暴露堆栈或 SQL。
 */
export async function api(url, { method = 'GET', body } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (!CSRF_EXEMPT.has(url) && csrfToken) headers['X-CSRF-Token'] = csrfToken;

  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      credentials: 'same-origin',
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (err) {
    if (err?.name === 'AbortError') return { ok: false, status: 0, msg: '请求已取消', data: null };
    return { ok: false, status: 0, msg: '无法连接服务器，请确认后端已启动', data: null };
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    return { ok: false, status: response.status, msg: `服务器返回异常（HTTP ${response.status}）`, data: null };
  }

  // 只有“曾经登录过”之后的 401 才算会话失效；首次打开页面时的 401 只是未登录
  if (response.status === 401 && url !== '/api/login' && csrfToken) {
    window.dispatchEvent(new CustomEvent('app:unauthorized'));
  }

  if (!response.ok) {
    const msg = response.status >= 500
      ? (GENERIC_MESSAGES[500])
      : (payload?.msg || GENERIC_MESSAGES[response.status] || `请求失败（HTTP ${response.status}）`);
    return { ok: false, status: response.status, msg, data: null };
  }
  return { ok: true, status: response.status, msg: '', data: payload?.data };
}
