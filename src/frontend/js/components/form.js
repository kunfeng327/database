// components/form.js — 表单提交与小工具：读取字段、提交中禁用、下拉选项

import { busy } from '../core/feedback.js';

/** 读取表单中带 name 的控件值（多选取数组） */
export function readForm(form) {
  const out = {};
  for (const field of form.querySelectorAll('[name]')) {
    if (field.multiple) out[field.name] = Array.from(field.selectedOptions).map((option) => option.value);
    else out[field.name] = field.value;
  }
  return out;
}

/**
 * 绑定提交：阻止默认提交，提交期间禁用按钮并显示“处理中…”。
 * handler(values, form) 为 async；返回 false 表示失败（不清空表单）。
 */
export function onSubmit(form, handler, { busyText } = {}) {
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const button = form.querySelector('button[type="submit"]');
    const restore = busy(button, busyText);
    try {
      await handler(readForm(form), form);
    } finally {
      restore();
    }
  });
}

/** 填充 <select>：options = [{ value, label }]；placeholder 为首项空值提示 */
export function fillOptions(select, options, { placeholder } = {}) {
  const previous = select.value;
  select.textContent = '';
  if (placeholder !== undefined) {
    select.append(new Option(placeholder, ''));
  }
  for (const option of options) {
    select.append(new Option(option.label, String(option.value), option.selected, option.selected));
  }
  if (previous && [...select.options].some((option) => option.value === previous)) select.value = previous;
  return select;
}

export const selectedValues = (select) => Array.from(select.selectedOptions).map((option) => option.value);
