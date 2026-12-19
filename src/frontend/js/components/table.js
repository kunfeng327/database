// components/table.js — 通用数据表格：表头、加载骨架、空状态、错误状态、搜索、行分页
//
// 用法：
//   const table = dataTable($('#x-table'), { columns: [{ label, render(row), className? }], empty: '…' });
//   table.set(rows);  table.loading();  table.error('…', retryFn);
//
// 单元格一律由 render 返回节点或纯文本，用 DOM 写入，不经 innerHTML。

import { $, clear, h, icon } from '../core/dom.js';

const PAGE_SIZE = 8;                 // 每页行数：偏演示，投屏时一屏可读
const instances = new WeakMap();

function cellNode(value) {
  if (value instanceof Node) return value;
  if (value === null || value === undefined) return h('span', { class: 'muted', text: '—' });
  return document.createTextNode(String(value));
}

function matches(row, keyword, searchText) {
  if (!keyword) return true;
  return searchText(row).toLowerCase().includes(keyword);
}

/** 分页按钮：上一页 / 页码窗口 / 下一页 */
function renderPager(state, ctrl) {
  const { page, pages } = state;
  const pager = ctrl.pager;
  clear(pager);

  const prev = h('button', { type: 'button', 'aria-label': '上一页', disabled: page <= 1 },
    icon('chev-left', 'ico sm'), h('span', { text: '上一页' }));
  prev.addEventListener('click', () => { state.page -= 1; ctrl.render(); });
  pager.appendChild(prev);

  const start = Math.max(1, Math.min(page - 2, pages - 4));
  for (let number = start; number <= Math.min(pages, start + 4); number += 1) {
    const btn = h('button', { type: 'button', text: String(number) });
    if (number === page) btn.setAttribute('aria-current', 'page');
    btn.addEventListener('click', () => { state.page = number; ctrl.render(); });
    pager.appendChild(btn);
  }

  const next = h('button', { type: 'button', 'aria-label': '下一页', disabled: page >= pages },
    h('span', { text: '下一页' }), icon('chev-right', 'ico sm'));
  next.addEventListener('click', () => { state.page += 1; ctrl.render(); });
  pager.appendChild(next);
}

export function dataTable(table, { columns, pageSize = PAGE_SIZE, empty = '暂无数据', searchText } = {}) {
  if (!table) throw new Error('dataTable：缺少表格元素');
  if (instances.has(table)) return instances.get(table);

  const state = { rows: [], page: 1, pages: 1, keyword: '', mode: 'loading', errorMsg: '', retry: null };

  const headRow = h('tr');
  const thead = h('thead', null, headRow);
  const tbody = h('tbody');
  clear(table);
  table.append(thead, tbody);

  const wrap = h('div', { class: 'table-wrap' });
  table.before(wrap);
  wrap.appendChild(table);

  const search = h('input', { type: 'search', placeholder: '搜索', 'aria-label': '搜索本表' });
  search.addEventListener('input', () => { state.keyword = search.value.trim(); state.page = 1; render(); });
  const count = h('span', { class: 'count' });
  const pager = h('nav', { class: 'pager', 'aria-label': '表格分页' });
  const foot = h('div', { class: 'table-foot' },
    h('div', { class: 'table-foot-left' }, searchText ? h('label', { class: 'search' }, icon('search', 'ico sm'), search) : null, count),
    pager);
  wrap.after(foot);

  const defaultSearchText = (row) => columns
    .map((col) => { const value = col.render(row); return value instanceof Node ? value.textContent : String(value ?? ''); })
    .join(' ');

  /** 当前可见的列：col.hide 是返回布尔值的函数，用于按角色隐藏“操作”这类列 */
  function activeColumns() {
    return columns.filter((col) => !(typeof col.hide === 'function' && col.hide()));
  }

  function renderHead(cols) {
    clear(headRow);
    for (const col of cols) {
      headRow.appendChild(h('th', {
        class: [col.numeric ? 'num' : '', col.right ? 'right' : ''].join(' '),
        scope: 'col', text: col.label,
      }));
    }
  }

  function render() {
    const columns = activeColumns();
    renderHead(columns);
    const text = searchText || ((row) => columns
      .map((col) => { const value = col.render(row); return value instanceof Node ? value.textContent : String(value ?? ''); })
      .join(' '));
    const filtered = state.rows.filter((row) => matches(row, state.keyword, text));
    state.pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    state.page = Math.min(Math.max(1, state.page), state.pages);
    const slice = filtered.slice((state.page - 1) * pageSize, state.page * pageSize);

    clear(tbody);
    if (state.mode === 'loading') {
      for (let i = 0; i < 4; i += 1) {
        tbody.appendChild(h('tr', null, columns.map((col, index) => h('td', null,
          h('span', { class: 'skel', style: `width:${[58, 82, 46, 70, 64, 88][index % 6]}%` })))));
      }
    } else if (state.mode === 'error') {
      tbody.appendChild(h('tr', null, h('td', { class: 'state-row', colspan: columns.length },
        h('div', { class: 'state-title', text: '加载失败' }),
        h('div', { text: state.errorMsg }),
        h('button', { class: 'btn ghost sm', type: 'button', onclick: () => state.retry?.() }, '重试'))));
    } else if (!slice.length) {
      tbody.appendChild(h('tr', null, h('td', { class: 'state-row', colspan: columns.length },
        h('div', { class: 'state-title', text: state.keyword ? '没有匹配的记录' : '这里还没有数据' }),
        h('div', { text: state.keyword ? '换一个关键词试试' : empty }))));
    } else {
      for (const row of slice) {
        tbody.appendChild(h('tr', null, columns.map((col) => h('td', {
          class: [col.numeric ? 'num' : '', col.right ? 'right' : ''].join(' '),
        }, cellNode(col.render(row))))));
      }
    }

    count.textContent = filtered.length ? `共 ${filtered.length} 条` : '';
    pager.hidden = state.pages <= 1;
    if (!pager.hidden) renderPager(state, { pager, render });
    table.classList.toggle('has-actions', columns.some((col) => col.label === '操作'));
  }

  const ctrl = {
    set(rows) { state.rows = Array.isArray(rows) ? rows : []; state.mode = 'ready'; state.page = Math.min(state.page, Math.max(1, Math.ceil(state.rows.length / pageSize))); render(); },
    loading() { state.mode = 'loading'; render(); },
    error(message, retry) { state.mode = 'error'; state.errorMsg = message; state.retry = retry || null; render(); },
    render,
    get rows() { return state.rows; },
  };
  instances.set(table, ctrl);
  ctrl.loading();
  return ctrl;
}
