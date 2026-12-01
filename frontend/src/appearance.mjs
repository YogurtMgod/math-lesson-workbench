export const DEFAULT_APPEARANCE = { accent: '#285347', background: '#f7f8f6', widths: { navigation: null, chapters: null, lesson: null }, font_scale: 100, chapter_font_size: 16 };
export const FONT_SCALES = [100, 110, 120, 130, 140];
export const CHAPTER_SIZES = [14, 16, 18, 20, 22];
export const WIDTH_LIMITS = { navigation: [164, 280], chapters: [160, 360], lesson: [250, 480] };
export const THEMES = [
  { name: '松林绿', accent: '#285347', background: '#f7f8f6' },
  { name: '雾海蓝', accent: '#385d8a', background: '#f7f9fc' },
  { name: '暖茶棕', accent: '#865c3b', background: '#fcf8f1' },
  { name: '浅暮紫', accent: '#705184', background: '#faf7fc' },
];
export const BACKGROUNDS = [['#f7f8f6', '雾灰'], ['#f7f9fc', '浅蓝'], ['#fcf8f1', '暖米'], ['#faf7fc', '淡紫'], ['#ffffff', '纸白']];
export const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

export function panelWidths(saved, viewport, panel, workbench, navigation = true) {
  const base = viewport > 1700 ? [231, 241, 330] : viewport > 1350 ? [216, 219, 306] : [viewport > 1050 ? 188 : 171, 184, 278];
  const widths = Object.fromEntries(Object.keys(WIDTH_LIMITS).map((key, i) => [key, clamp(saved?.[key] ?? base[i], ...WIDTH_LIMITS[key])]));
  const used = [...(navigation ? ['navigation'] : []), ...(workbench ? ['chapters'] : []), ...(panel && viewport > 1050 ? ['lesson'] : [])];
  let excess = used.reduce((sum, key) => sum + widths[key], 0) + 300 - viewport;
  for (const key of [...used].reverse()) {
    const shrink = Math.max(0, Math.min(excess, widths[key] - WIDTH_LIMITS[key][0]));
    widths[key] -= shrink; excess -= shrink;
  }
  return widths;
}

export function widthMaximum(key, widths, viewport, panel, workbench, navigation = true) {
  if (key === 'lesson' && viewport <= 1050) return Math.min(WIDTH_LIMITS[key][1], viewport - 36);
  const used = [...(navigation ? ['navigation'] : []), ...(workbench ? ['chapters'] : []), ...(panel && viewport > 1050 ? ['lesson'] : [])];
  const others = used.filter(name => name !== key).reduce((sum, name) => sum + widths[name], 0);
  return Math.max(WIDTH_LIMITS[key][0], Math.min(WIDTH_LIMITS[key][1], viewport - others - 300));
}

function mix(hex, target, amount) {
  const rgb = value => [1, 3, 5].map(index => parseInt(value.slice(index, index + 2), 16));
  const a = rgb(hex), b = rgb(target);
  return '#' + a.map((v, n) => Math.round(v + (b[n] - v) * amount).toString(16).padStart(2, '0')).join('');
}

export function themeVariables({ accent, background, font_scale = 100, chapter_font_size = 16 }) {
  const channels = [1, 3, 5].map(index => parseInt(accent.slice(index, index + 2), 16) / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
  const light = channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722;
  return { '--green': accent, '--green-dark': mix(accent, '#000000', .2), '--accent-ink': mix(accent, '#182521', .35),
    '--on-accent': light > .179 ? '#15231e' : '#ffffff', '--soft': mix(accent, '#ffffff', .93),
    '--accent-selected': mix(accent, '#ffffff', .86), '--nav-surface': mix(accent, '#ffffff', .955),
    '--line': mix(accent, '#ffffff', .85), '--canvas': background,
    '--ui-font-scale': font_scale / 100, '--chapter-font-size': chapter_font_size + 'px' };
}
