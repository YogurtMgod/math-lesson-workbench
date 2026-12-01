export const ANSWER_BLANK = String.raw`\underline{\hspace{3cm}}`;
const space = String.raw`(?:\s|~|\\(?:hspace\*?\s*\{\s*(?:\d+(?:\.\d*)?|\.\d+)\s*(?:cm|mm|pt|em|ex|in)\s*\}|qquad\b|quad\b|enspace\b|space\b|[,;:! ]))`;
const blank = new RegExp(String.raw`(?<!\\)(?:\\blank(?![A-Za-z])(?:\{\})?|\\underline\s*\{${space}*\}|_{3,}|＿{2,})`, 'g');
const protectedParts = /(\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}|(?<!\\)%[^\n]*)/g;

export function formatBlanks(text) {
  return text.split(protectedParts).map((part, n) => n % 2 ? part : part.replace(blank, () => ANSWER_BLANK)).join('');
}
