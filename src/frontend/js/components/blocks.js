// components/blocks.js — 页内区块切换：内容多的业务页拆成几屏，用按钮切换
//
// 页面结构（静态写在 index.html）：
//   <section id="tab-x">
//     <div class="blocks" role="tablist"> <button role="tab" data-block="a">…</button> … </div>
//     <div class="block" role="tabpanel" data-block="a"> … </div> …
//   </section>
//
// 功能等价于“翻页”：同一时刻只显示一个区块，键盘左右方向键可切换。

import { $$, on } from '../core/dom.js';

const selection = new WeakMap();    // 记住每个分区上次停留的区块

/** 只保留 names 中的区块按钮与面板（按角色裁剪），并显示默认区块 */
export function initBlocks(section, names) {
  const tabs = $$('.blocks [role="tab"]', section);
  const allowed = new Set(names);
  for (const tab of tabs) {
    const enabled = allowed.has(tab.dataset.block);
    tab.hidden = !enabled;
    tab.setAttribute('aria-controls', `${section.id}-${tab.dataset.block}`);
  }
  for (const panel of $$('.block[role="tabpanel"]', section)) {
    panel.id = `${section.id}-${panel.dataset.block}`;
    panel.hidden = true;
    if (!allowed.has(panel.dataset.block)) panel.dataset.unavailable = 'true';
  }
  const bar = section.querySelector('.blocks');
  if (bar) bar.hidden = tabs.filter((tab) => !tab.hidden).length <= 1;
  const first = tabs.find((tab) => !tab.hidden)?.dataset.block;
  showBlock(section, selection.get(section) && allowed.has(selection.get(section)) ? selection.get(section) : first);

  if (!section.dataset.blocksBound) {
    section.dataset.blocksBound = 'true';
    on(section, 'click', '.blocks [role="tab"]', (event, tab) => showBlock(section, tab.dataset.block));
    section.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
      const visible = tabs.filter((tab) => !tab.hidden);
      const index = visible.findIndex((tab) => tab.getAttribute('aria-selected') === 'true');
      if (index < 0 || !visible.length) return;
      const next = visible[(index + (event.key === 'ArrowRight' ? 1 : -1) + visible.length) % visible.length];
      next.focus();
      showBlock(section, next.dataset.block);
    });
  }
}

export function showBlock(section, name) {
  if (!name) return;
  for (const tab of $$('.blocks [role="tab"]', section)) {
    tab.setAttribute('aria-selected', tab.dataset.block === name ? 'true' : 'false');
    tab.tabIndex = tab.dataset.block === name ? 0 : -1;
  }
  for (const panel of $$('.block[role="tabpanel"]', section)) {
    panel.hidden = panel.dataset.block !== name;
  }
  selection.set(section, name);
}

/** 给区块按钮挂一个数量角标（如“待处理 3”），让按钮本身承载待办信息 */
export function setBlockCount(section, name, count) {
  const tab = $$('.blocks [role="tab"]', section).find((item) => item.dataset.block === name);
  if (!tab) return;
  let chip = tab.querySelector('.count-chip');
  if (!count) { chip?.remove(); return; }
  if (!chip) {
    chip = document.createElement('span');
    chip.className = 'count-chip';
    tab.appendChild(chip);
  }
  chip.textContent = String(count);
}
