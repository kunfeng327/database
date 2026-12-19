// core/state.js — 当前用户与跨页面共享状态的唯一读写入口（不渲染页面、不缓存请求逻辑以外的内容）

import { api } from './api.js';

const state = {
  user: null,          // { name, role, elder_id, caregiver_id }
  items: [],           // 服务项目
  communities: [],     // 社区（含服务点坐标）
  elders: [],          // 当前用户可见的老人（列表视图字段）
};
const listeners = new Map();   // topic -> Set<fn>
let sharedPromise = null;      // 共享基础数据的加载去重

export const getUser = () => state.user;
export function setUser(user) {
  state.user = user ? { ...user } : null;
  return state.user;
}

export const getItems = () => state.items;
export const getCommunities = () => state.communities;
export const getElders = () => state.elders;

/** 加载登录后各业务页都会用到的基础数据；已加载则直接返回，并发调用只发一次请求 */
export async function loadShared(force = false) {
  if (!force && sharedPromise) return sharedPromise;
  sharedPromise = (async () => {
    const role = state.user?.role;
    const jobs = [
      ['家属', '社区管理员'].includes(role) ? api('/api/items') : Promise.resolve({ ok: true, data: [] }),
      role === '社区管理员' ? api('/api/communities') : Promise.resolve({ ok: true, data: [] }),
      api('/api/elders'),
    ];
    const [items, communities, elders] = await Promise.all(jobs);
    state.items = items.ok ? items.data : [];
    state.communities = communities.ok ? communities.data : [];
    state.elders = elders.ok ? elders.data : [];
    return { items, communities, elders };
  })();     // api 从不抛异常（失败以 ok=false 返回），因此这里的结果可以直接缓存
  return sharedPromise;
}
export function resetShared() {
  sharedPromise = null;
  state.items = [];
  state.communities = [];
  state.elders = [];
}

/** 发布/订阅：业务模块之间不直接互调，跨页刷新通过 topic 协调 */
export function subscribe(topic, fn) {
  if (!listeners.has(topic)) listeners.set(topic, new Set());
  listeners.get(topic).add(fn);
  return () => listeners.get(topic)?.delete(fn);
}
export function publish(topic) {
  for (const fn of listeners.get(topic) || []) fn(topic);
}
export function resetSubscriptions() {
  listeners.clear();
}
