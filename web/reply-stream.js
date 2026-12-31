import { codeFrame, highlightCode, HIGHLIGHT_LIMIT, HTML_DOCUMENT_START } from './reply-format.js';
import { codeStats, languageInfo } from './code-info.js';

const OPEN_FENCE = /^( {0,3})(`{3,}|~{3,})(.*)$/;
const FENCE_PREFIX = /^ {0,3}(?:`{1,2}|~{1,2})?$/;
const HIGHLIGHT_DELAY_MS = 150;

function openingFence(line) {
  const match = OPEN_FENCE.exec(line);
  if (!match) return null;
  const [, indent, marker, info] = match;
  if (marker[0] === '`' && info.includes('`')) return null;
  return {
    indent: indent.length,
    language: info.trim().split(/\s+/, 1)[0],
    closing: new RegExp(`^ {0,3}${marker[0]}{${marker.length},}[ \\t]*$`),
    closingPrefix: new RegExp(`^ {0,3}${marker[0]}*[ \\t]*$`),
  };
}

function trimIndent(line, indent) {
  return indent ? line.slice(Math.min(indent, /^ */.exec(line)[0].length)) : line;
}

function textOutput(element, parent = element) {
  const body = document.createTextNode('');
  const preview = document.createTextNode('');
  parent.append(body, preview);
  return {
    element,
    append: text => body.appendData(text),
    preview: text => { if (preview.data !== text) preview.data = text; },
    body,
  };
}

function proseOutput() {
  const element = document.createElement('div');
  element.className = 'answer-stream-text';
  return textOutput(element);
}

function codeOutput(language) {
  const pre = document.createElement('pre');
  const code = document.createElement('code');
  if (language) code.className = `language-${language}`;
  const highlighted = document.createElement('span');
  code.append(highlighted);
  pre.append(code);
  const output = textOutput(codeFrame(pre), code);
  const stats = codeStats(output.element.querySelector('.code-stats'));
  const label = output.element.querySelector('.code-language');
  let source = '';
  let syntax = languageInfo(language, '').language;
  let timer;

  function paint() {
    timer = undefined;
    const html = highlightCode(source, syntax);
    if (!html) return;
    highlighted.innerHTML = html;
    output.body.data = '';
  }

  return {
    ...output,
    preview(text) {
      output.preview(text);
      stats.show(text);
    },
    append(text) {
      output.append(text);
      stats.append(text);
      stats.show();
      if (source === null) return;
      if (!language && !syntax && source.length < 3000) {
        const guess = languageInfo('', source + text, false);
        syntax = guess.language;
        label.textContent = label.title = guess.label;
      }
      if (source.length + text.length > HIGHLIGHT_LIMIT) {
        source = null;
        clearTimeout(timer);
        timer = undefined;
        return;
      }
      source += text;
      if (syntax && timer === undefined) timer = setTimeout(paint, HIGHLIGHT_DELAY_MS);
    },
    finish(complete = false) {
      clearTimeout(timer);
      if (complete && timer !== undefined) paint();
    },
  };
}

export function createStreamingReply(target) {
  let output;
  let fence;
  let pending = '';
  let buffered = [];
  let atStart = true;
  let rawHtml = false;

  function flush() {
    if (buffered.length) output.append(buffered.join(''));
    buffered = [];
  }

  function start(next) {
    flush();
    output?.finish?.();
    output = next;
    target.append(output.element);
  }

  function write(text) {
    if (!output) start(proseOutput());
    buffered.push(text);
  }

  function completeLine(line) {
    if (rawHtml) return write(line + '\n');
    if (/\S/.test(line)) atStart = false;
    if (fence) {
      if (!fence.closing.test(line)) return write(trimIndent(line, fence.indent) + '\n');
      flush();
      output.finish(true);
      fence = output = null;
      return;
    }
    fence = openingFence(line);
    if (fence) start(codeOutput(fence.language));
    else write(line + '\n');
  }

  function previewLine(line) {
    if (rawHtml) return line;
    if (fence) return fence.closingPrefix.test(line) ? '' : trimIndent(line, fence.indent);
    return FENCE_PREFIX.test(line) || openingFence(line) ? '' : line;
  }

  return {
    append(chunk) {
      pending += chunk;
      output?.preview('');
      if (atStart && HTML_DOCUMENT_START.test(pending.trimStart())) {
        atStart = false;
        rawHtml = true;
        const leading = output?.element.textContent ?? '';
        output?.element.remove();
        start(codeOutput('html'));
        if (leading) write(leading);
      }
      const lines = pending.split('\n');
      pending = lines.pop();
      for (const line of lines) completeLine(line.replace(/\r$/, ''));
      flush();
      const preview = previewLine(pending.replace(/\r$/, ''));
      if (preview) {
        if (!output) start(proseOutput());
        output.preview(preview);
      }
    },
    dispose() { output?.finish?.(); },
  };
}
