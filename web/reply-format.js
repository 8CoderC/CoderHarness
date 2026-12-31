import MarkdownIt from './markdown-it-15.0.3.min.js';
import highlight from './highlight-11.12.0.min.js';
import { codeStats, languageInfo } from './code-info.js';

export const HIGHLIGHT_LIMIT = 12000;
const COPY_FEEDBACK_MS = 2200;
const WEB_LINK = /^https?:\/\//i;
export const HTML_DOCUMENT_START = /^(?:<!doctype\s+html[\s>]|<html[\s>])/i;
const HTML_DOCUMENT_END = /<\/html>$/i;

export function highlightCode(source, language, limit = HIGHLIGHT_LIMIT) {
  if (source.length <= limit && language && highlight.getLanguage(language)) {
    return highlight.highlight(source, { language, ignoreIllegals: true }).value;
  }
  return '';
}

const markdown = new MarkdownIt({ html: false, linkify: true });
const validateLink = markdown.validateLink;
markdown.validateLink = url => WEB_LINK.test(url) && validateLink(url);
markdown.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  const link = tokens[index];
  link.attrSet('target', '_blank');
  link.attrSet('rel', 'noopener noreferrer');
  return renderer.renderToken(tokens, index, options);
};
markdown.renderer.rules.image = (tokens, index, options, env, renderer) =>
  markdown.utils.escapeHtml(renderer.renderInlineAsText(tokens[index].children, options, env));

export function makeCopyButton(label, readText, accessibleLabel = label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'button quiet copy-button';
  button.textContent = label;
  button.setAttribute('aria-label', accessibleLabel);
  let timeout;
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(readText());
      button.textContent = 'Скопировано';
      button.dataset.result = 'copied';
    } catch {
      button.textContent = 'Не удалось скопировать';
      button.dataset.result = 'failed';
    }
    const status = document.getElementById('copy-status');
    status.textContent = button.textContent;
    clearTimeout(timeout);
    timeout = setTimeout(() => {
      button.textContent = label;
      delete button.dataset.result;
    }, COPY_FEEDBACK_MS);
  };
  return button;
}

export function codeFrame(pre, collapsed = false) {
  const code = pre.firstElementChild;
  const source = code.textContent;
  const tag = code.className.match(/^language-(\S+)/)?.[1];
  const info = languageInfo(tag, source);
  if (info.language) code.className = 'language-' + info.language;
  const html = highlightCode(source, info.language, 128 * 1024);
  if (html) code.innerHTML = html;
  const frame = document.createElement('div');
  frame.className = 'code-frame';
  const toolbar = document.createElement('div');
  toolbar.className = 'code-toolbar';
  const label = document.createElement('span');
  label.className = 'code-language';
  label.textContent = info.label;
  label.title = info.label;
  const stats = document.createElement('span');
  stats.className = 'code-stats';
  const counter = codeStats(stats);
  counter.append(source);
  counter.show();
  const meta = document.createElement('div');
  meta.className = 'code-meta';
  meta.append(label, stats);
  const wrap = document.createElement('button');
  wrap.type = 'button';
  wrap.className = 'button quiet icon-button code-wrap';
  wrap.title = 'Переносить строки кода';
  wrap.setAttribute('aria-label', wrap.title);
  wrap.setAttribute('aria-pressed', 'false');
  wrap.textContent = '↩';
  wrap.onclick = () => wrap.setAttribute('aria-pressed', String(pre.classList.toggle('wrapped')));
  const fold = document.createElement('button');
  fold.type = 'button';
  fold.className = 'button quiet code-fold';
  fold.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 15 6-6 6 6"/></svg><span></span>';
  function setCollapsed(value) {
    pre.hidden = value;
    wrap.disabled = value;
    fold.lastElementChild.textContent = value ? 'Развернуть' : 'Свернуть';
    fold.title = fold.lastElementChild.textContent + ' код';
    fold.setAttribute('aria-label', fold.title);
    fold.setAttribute('aria-expanded', String(!value));
  }
  setCollapsed(collapsed);
  fold.onclick = () => {
    // A sticky toolbar may be thousands of lines below the start of its block.
    const messages = frame.closest('.messages');
    const top = toolbar.getBoundingClientRect().top;
    setCollapsed(!pre.hidden);
    if (messages) messages.scrollTop += toolbar.getBoundingClientRect().top - top;
  };
  toolbar.append(meta, wrap, fold, makeCopyButton('Копировать', () => code.textContent, 'Копировать код'));
  pre.tabIndex = 0;
  pre.setAttribute('aria-label', info.label === 'Код' ? 'Код' : 'Код ' + info.label);
  pre.replaceWith(frame);
  frame.append(toolbar, pre);
  return frame;
}

function addScrollableTable(table) {
  const wrapper = document.createElement('div');
  wrapper.className = 'answer-table';
  wrapper.tabIndex = 0;
  wrapper.setAttribute('role', 'region');
  wrapper.setAttribute('aria-label', 'Таблица');
  table.replaceWith(wrapper);
  wrapper.append(table);
}

export function renderMarkdown(target, source) {
  const template = document.createElement('template');
  const trimmed = source.trim();
  if (HTML_DOCUMENT_START.test(trimmed) && HTML_DOCUMENT_END.test(trimmed)) {
    const pre = document.createElement('pre');
    const code = document.createElement('code');
    code.className = 'language-html';
    code.textContent = source;
    pre.append(code);
    template.content.append(pre);
  } else {
    template.innerHTML = markdown.render(source);
  }
  // Keep individual folds when the streamed answer becomes formatted Markdown.
  const folded = Array.from(target.querySelectorAll('.code-frame > pre'), pre => pre.hidden);
  template.content.querySelectorAll('pre > code').forEach((code, i) => codeFrame(code.parentElement, folded[i]));
  template.content.querySelectorAll('table').forEach(addScrollableTable);
  target.replaceChildren(template.content);
}
