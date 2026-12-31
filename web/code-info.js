import highlight from './highlight-11.12.0.min.js';

const names = new Map(Object.entries({
  html: 'HTML', htm: 'HTML', xhtml: 'XHTML', xml: 'XML', svg: 'SVG', php: 'PHP',
  jsx: 'JSX', tsx: 'TSX', toml: 'TOML', ini: 'INI', plaintext: 'Текст', text: 'Текст', txt: 'Текст',
  powershell: 'PowerShell', ps1: 'PowerShell', dockerfile: 'Dockerfile',
}));
const aliases = new Map(Object.entries({ htm: 'html', python3: 'python', 'py3': 'python', 'c-sharp': 'csharp' }));
const guesses = [
  ['html', /<!doctype\s+html|<(?:html|head|body|div|button|section|main|script|p|h1)\b[^>]*>/i],
  ['rust', /\bfn\s+\w+\s*\(|\b(?:println|vec|format)!\s*[(\[]|^\s*use\s+std::/m],
  ['csharp', /^\s*using\s+System\b|\bConsole\.Write(?:Line)?\s*\(|\bnamespace\s+[\w.]+\s*[;{]/m],
  ['python', /^\s*(?:def\s+\w+\(.*\).*:|from\s+[\w.]+\s+import\s+|print\(|import\s+(?:os|sys|numpy|pandas)\b)/m],
  ['go', /^package\s+\w+[\s\S]*?\bfunc\s+/m],
  ['cpp', /#include\s*<iostream>|\bstd::\w+/],
  ['java', /\bSystem\.out\.print|\bpublic static void main\s*\(/],
  ['typescript', /^\s*(?:export\s+)?(?:interface\s+\w+|type\s+\w+\s*=)|:\s*(?:string|number|boolean)\b/m],
  ['javascript', /\bconsole\.log\(|\b(?:const|let|var)\s+\w+\s*=|\bfunction\s+\w+\s*\(/],
  ['sql', /^\s*(?:select\b[\s\S]*\bfrom|create table|insert into)\b/im],
];

export function languageInfo(tag, source, auto = true) {
  const raw = tag?.toLowerCase() || '';
  const ext = raw.split('.').at(-1);
  let lang = aliases.get(ext) || ext;
  if (!raw && source) {
    const sample = source.slice(0, 3000);
    lang = guesses.find(([, pattern]) => pattern.test(sample))?.[0];
    if (!lang && auto) {
      const guess = highlight.highlightAuto(sample);
      if (guess.relevance >= 5 && guess.relevance > (guess.secondBest?.relevance || 0)) lang = guess.language;
    }
  }
  const grammar = lang && highlight.getLanguage(lang);
  const label = names.get(lang) || grammar?.name || tag || 'Код';
  return { language: grammar ? lang : '', label };
}

const utf8 = new TextEncoder();
const integer = new Intl.NumberFormat('ru-RU');
const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
const plural = new Intl.PluralRules('ru-RU');
const lineWord = { one: 'строка', few: 'строки', many: 'строк' };
const charWord = { one: 'символ', few: 'символа', many: 'символов' };

export function codeStats(element) {
  let chars = 0, bytes = 0, breaks = 0, last = '';
  // Streaming appends whole lines and replaces only the unfinished suffix.
  function append(text) {
    if (!text) return;
    chars += Array.from(text).length;
    bytes += utf8.encode(text).length;
    breaks += text.split('\n').length - 1;
    last = text.at(-1);
  }
  function show(tail = '') {
    const n = chars + Array.from(tail).length;
    const size = bytes + utf8.encode(tail).length;
    const lines = breaks + Number(Boolean(n) && (tail.at(-1) || last) !== '\n');
    const weight = size < 1024 ? integer.format(size) + ' Б' : size < 1048576
      ? decimal.format(size / 1024) + ' КиБ' : decimal.format(size / 1048576) + ' МиБ';
    const description = integer.format(lines) + ' ' + lineWord[plural.select(lines)] + ' · ' +
      integer.format(n) + ' ' + charWord[plural.select(n)];
    element.textContent = description + ' · ' + weight;
    element.title = description + ' · ' + integer.format(size) + ' байт UTF-8 без BOM, включая переводы строк';
  }
  return { append, show };
}
