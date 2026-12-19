// core/format.js — 金额、日期、状态文本等纯格式化（不碰 DOM 结构、不发请求，可独立测试）

/** 把表格单元包一层：主文本 + 次要说明。返回字符串安全的形式由调用方用节点承载。 */
export const esc = (value) => String(value ?? '').replace(/[&<>"']/g,
  (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

export const fmtYuan = (value) => `￥${Number(value ?? 0).toFixed(2)}`;

export const fmtNum = (value, digits = 2) => (value === null || value === undefined || value === '' ? '—' : Number(value).toFixed(digits));

/** 单价按后端返回的计价单位显示，不在前端写死“元/次” */
export const fmtRate = (standard, unit) => `${fmtYuan(standard)}/${unit || '单位'}`;

const pad2 = (n) => String(n).padStart(2, '0');

/** 用本地时区拼接，避免 toISOString 的 UTC 偏移造成日期错位 */
export function fmtDateTime(date) {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ` +
    `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}
export const toDateInput = (date) => fmtDateTime(date).slice(0, 10);
export const toDateTimeInput = (date) => fmtDateTime(date).replace(' ', 'T');
/** datetime-local 的值（YYYY-MM-DDTHH:MM）→ 后端需要的 YYYY-MM-DD HH:MM */
export const fromDateTimeInput = (value) => String(value || '').replace('T', ' ');
export const addMinutes = (date, minutes) => new Date(date.getTime() + minutes * 60000);

/** back 个月前的账期 YYYY-MM（1 = 上个月） */
export function monthOffset(back, from = new Date()) {
  const year = from.getFullYear();
  const month = from.getMonth() + 1 - back;
  const target = new Date(year, month - 1, 1);
  return `${target.getFullYear()}-${pad2(target.getMonth() + 1)}`;
}

export const PERIOD_RE = /^(\d{4})-(0[1-9]|1[0-2])$/;

/**
 * 状态 → 语义色。同一状态在全站使用同一映射，避免各页面颜色不一。
 * tone: ok / warn / info / violet / danger / neutral / primary
 */
export const STATUS_TONES = {
  // 订单
  '待派单': 'warn', '已派单': 'info', '服务中': 'violet', '已完成': 'ok', '已取消': 'neutral',
  // 补贴
  '待审核': 'warn', '街道已审': 'info', '通过': 'ok', '驳回': 'danger', '未拨付': 'neutral', '已拨付': 'ok',
  // 质量
  '待抽查': 'warn', '无需整改': 'ok', '待整改': 'danger', '整改中': 'warn',
  // 照护计划与档案
  '生效': 'ok', '暂停': 'warn', '结束': 'neutral', '正常': 'ok', '暂停服务': 'warn', '注销': 'neutral',
  // 工时认定与围栏
  '自动认定': 'ok', '待人工复核': 'danger', '复核通过': 'ok', '复核驳回': 'neutral',
  '围栏外异常': 'danger',
  // 其他
  '已过期': 'danger', '即将到期': 'warn', '有效': 'ok', '超时': 'danger', '临近超时': 'warn', '未整改': 'danger',
};
export const toneOf = (status) => STATUS_TONES[status] || 'neutral';

export const ROLE_LABELS = {
  '家属': '家属', '护工': '护工', '社区管理员': '社区管理员', '机构负责人': '机构负责人', '监管人员': '监管人员',
};
