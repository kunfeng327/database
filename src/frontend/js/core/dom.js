// core/dom.js — 选择器、节点构建、事件委托等 DOM 小工具（不含业务流程）

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

/** 在 root 上做事件委托：root 内匹配 selector 的 target 触发时调用 handler */
export function on(root, type, selector, handler) {
  root.addEventListener(type, (event) => {
    const target = event.target.closest(selector);
    if (target && root.contains(target)) handler(event, target);
  });
}

function applyProps(el, props) {
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key === 'on') for (const [evt, fn] of Object.entries(value)) el.addEventListener(evt, fn);
    else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'selected') el[key] = value;
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
}

/**
 * 构建节点：h('button.btn.sm', {type:'button', onclick}, '保存')
 * 标签可带 #id 与 .class；子节点可为节点、字符串、数组、null。
 * 字符串一律按纯文本写入（textContent），因此外部数据不会被当作 HTML 执行。
 */
export function h(spec, props, ...children) {
  const match = /^([a-z0-9]+)((?:[.#][\w-]+)*)$/i.exec(spec);
  if (!match) throw new TypeError(`非法的节点描述：${spec}`);
  const el = document.createElement(match[1]);
  const classes = [];
  for (const token of match[2].match(/[.#][\w-]+/g) || []) {
    if (token[0] === '#') el.id = token.slice(1);
    else classes.push(token.slice(1));
  }
  if (classes.length) el.classList.add(...classes);
  applyProps(el, props);
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** 引用 index.html 中 <symbol> 图标：<svg class="ico"><use href="#i-name"/></svg> */
export function icon(name, cls = 'ico') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', cls);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.appendChild(use);
  return svg;
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

export function show(el, visible = true) {
  el.hidden = !visible;
  return el;
}
