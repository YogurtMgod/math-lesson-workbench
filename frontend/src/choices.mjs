// Reading preview mirrors the export policy; XeLaTeX also measures real widths.
const mathPattern = /(?<!\\)\$(?!\$)(?:\\.|[^$])*?(?<!\\)\$|\\\([\s\S]*?\\\)/g;
const labelPattern = /^\s*(?:\\mathrm\{([ABCD])\}\.|\\mathrm\{([ABCD])\.\}|([ABCD])\.)/;
const space = String.raw`(?:\s|\\(?:qquad|quad|par|noindent|hfill|smallskip|medskip)\b|\\hspace\*?\{[^{}]*\}|\\\\(?:\[[^\]]*\])?)`;
const trimSpace = text => text.replace(new RegExp('^' + space + '+'), '').replace(new RegExp(space + '+$'), '').trim();

function argumentsAt(text, cursor, count) {
  const args = [];
  for (let n = 0; n < count; n++) {
    while (cursor < text.length && /\s/.test(text[cursor])) cursor++;
    if (text[cursor] !== '{') return null;
    const start = ++cursor;
    let depth = 1;
    while (cursor < text.length && depth) {
      if (text[cursor] === '\\') { cursor += 2; continue; }
      if (text[cursor] === '{') depth++;
      if (text[cursor] === '}') depth--;
      cursor++;
    }
    if (depth) return null;
    args.push(text.slice(start, cursor - 1));
  }
  return { args, end: cursor };
}

export function choiceColumns(options) {
  if (options.every(option => option.includes('\\begin{tikzpicture}'))) return 4;
  const short = /^[+-]?(?:\d{1,2}(?:\.\d{1,2})?|\\(?:dfrac|frac)\{\d\}\{\d\})$/;
  const simple = [];
  for (const option of options) {
    simple.push(short.test(option.replace(/\s|\$|\\[()]/g, '')));
    const chinese = (option.match(/[\u4e00-\u9fff]/g) || []).length;
    const visible = option.replace(/\\[A-Za-z]+|[{}$\s]/g, '');
    if (chinese >= 8 || visible.length + chinese >= 34 || /当|如果|若|任意|存在|仅有|正确|错误|不一定|\\begin\{|\\\[|\$\$/.test(option)) return 1;
  }
  return simple.every(Boolean) ? 4 : 2;
}

export function splitChoices(text) {
  const macro = /\\(choiceoptions|twoc|fourc|beikechoices|beikefigurechoices)\b/.exec(text);
  if (macro) {
    const parsed = argumentsAt(text, macro.index + macro[0].length, ['beikechoices', 'beikefigurechoices'].includes(macro[1]) ? 5 : 4);
    if (!parsed) return null;
    let options = parsed.args, columns;
    if (['beikechoices', 'beikefigurechoices'].includes(macro[1])) {
      if (!['1', '2', '4'].includes(options[0])) return null;
      columns = Number(options[0]); options = options.slice(1);
    } else if (['twoc', 'fourc'].includes(macro[1])) {
      columns = macro[1] === 'twoc' ? 2 : 4;
      options = options.map(option => '$' + option + '$');
    }
    return { prefix: text.slice(0, macro.index), options, suffix: text.slice(parsed.end), columns: columns || choiceColumns(options) };
  }
  if (/\\begin\{(?:tabular\*?|longtable|enumerate|itemize)\}/.test(text)) return null;
  const labels = [];
  const pictures = [...text.matchAll(/\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}/g)];
  for (const match of text.matchAll(mathPattern)) {
    if (pictures.some(picture => picture.index <= match.index && match.index < picture.index + picture[0].length)) continue;
    const math = match[0].startsWith('$') ? match[0].slice(1, -1) : match[0].slice(2, -2);
    const label = labelPattern.exec(math);
    if (label) {
      const rest = math.slice(label[0].length).replace(/^(?:\s|\\[,;! ]|\\(?:quad|qquad)\b)+/, '');
      labels.push({ start: match.index, end: match.index + match[0].length, label: label.slice(1).find(Boolean), rest: rest ? '$' + rest + '$' : '' });
    }
  }
  if (labels.map(label => label.label).join('') !== 'ABCD') return null;
  let end = text.length;
  const trailing = /\s*(?=\\(?:begin\{(?:tikzpicture|center|figure)\}|vspace\b|newpage\b))/.exec(text.slice(labels[3].end));
  if (trailing) end = labels[3].end + trailing.index;
  const options = labels.map((label, n) => trimSpace(label.rest + text.slice(label.end, n < 3 ? labels[n+1].start : end)));
  if (options.some(option => !option || /(?<!\\)&|\\(?:item|qitem)\b/.test(option))) return null;
  return { prefix: text.slice(0, labels[0].start), options, suffix: text.slice(end), columns: choiceColumns(options) };
}
