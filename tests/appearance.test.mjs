import test from 'node:test';
import assert from 'node:assert/strict';
import { panelWidths, widthMaximum, themeVariables, DEFAULT_APPEARANCE, WIDTH_LIMITS } from '../frontend/src/appearance.mjs';

test('all saved extremes leave the content usable after a window resize', () => {
  for (const viewport of [701, 768, 1024, 1050, 1051, 1280, 1440, 1920]) {
    for (const panel of [false, true]) for (const workbench of [false, true]) {
      const widths = panelWidths({ navigation: 280, chapters: 360, lesson: 480 }, viewport, panel, workbench);
      const taken = widths.navigation + (workbench ? widths.chapters : 0) + (panel && viewport > 1050 ? widths.lesson : 0);
      assert.ok(viewport - taken >= 300, `${viewport}: ${taken}`);
      for (const [key, width] of Object.entries(widths)) assert.ok(width >= WIDTH_LIMITS[key][0] && width <= WIDTH_LIMITS[key][1]);
    }
  }
});
test('drag limits account for the neighbouring panes', () => {
  const widths = panelWidths({}, 1280, true, true);
  assert.equal(widthMaximum('chapters', widths, 1280, true, true), Math.min(360, 1280 - widths.navigation - widths.lesson - 300));
  assert.equal(widthMaximum('lesson', widths, 900, true, true), 480);
});
test('hidden navigation releases space without losing its saved width', () => {
  const saved = { navigation: 280, chapters: 360, lesson: 480 };
  const visible = panelWidths(saved, 1051, true, true);
  const hidden = panelWidths(saved, 1051, true, true, false);
  assert.equal(hidden.navigation, saved.navigation);
  assert.ok(hidden.chapters > visible.chapters && hidden.lesson > visible.lesson);
  assert.ok(1051 - hidden.chapters - hidden.lesson >= 300);
  assert.ok(widthMaximum('lesson', hidden, 1051, true, true, false) > widthMaximum('lesson', visible, 1051, true, true));
  assert.deepEqual(panelWidths(saved, 1051, true, true, true), visible);
  assert.deepEqual(saved, { navigation: 280, chapters: 360, lesson: 480 });
});
test('reset chooses responsive defaults and does not mutate saved widths', () => {
  const saved = { navigation: 270, chapters: 350, lesson: 450 };
  const before = { ...saved };
  panelWidths(saved, 1051, true, true);
  assert.deepEqual(saved, before);
  assert.equal(panelWidths(DEFAULT_APPEARANCE.widths, 1280, true, true).lesson, 278);
});
test('theme foreground stays readable for light and dark custom accents', () => {
  assert.equal(themeVariables({ accent: '#ffffff', background: '#ffffff' })['--on-accent'], '#15231e');
  assert.equal(themeVariables({ accent: '#000000', background: '#ffffff' })['--on-accent'], '#ffffff');
  assert.equal(themeVariables(DEFAULT_APPEARANCE)['--canvas'], '#f7f8f6');
});
