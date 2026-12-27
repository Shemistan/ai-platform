// Инструкция «Фильма»: прогресс по данным, выбор фильма, разметка надписей платформы.
import assert from "node:assert/strict";
import { test } from "node:test";
import { loadStatic } from "./load.mjs";

const { EXAMPLE, nextStep, pickProject, progress } = await loadStatic("film/guide.js");

const hero = (images = 1) => ({ id: "h", name: "Бублик", images: Array.from({ length: images }, (_, i) => ({ id: i })) });
const shot = (patch = {}) => ({ line: null, audio: null, line_stale: false, frame_url: null, active_take: null, stale: false, ...patch });

test("пустая платформа: первым идёт шаг про героев", () => {
  const done = progress([], null);
  assert.equal(Object.values(done).some(Boolean), false);
  assert.equal(nextStep(done), 1);
});

test("герой без картинки — следующий шаг рисование", () => {
  const done = progress([hero(0)], null);
  assert.equal(done.heroes, true);
  assert.equal(done.pictures, false);
  assert.equal(nextStep(done), 2);
});

test("озвучка учитывает только шоты с репликой и устаревшую речь", () => {
  const line = { text: "Привет" };
  const project = { shots: [shot(), shot({ line, audio: {} })], exports: [] };
  assert.equal(progress([hero()], project).voices, true);
  project.shots[1].line_stale = true;
  assert.equal(progress([hero()], project).voices, false);
  assert.equal(progress([hero()], { shots: [shot()], exports: [] }).voices, false);
});

test("кадр засчитывается кадром или дублем, доработка — без устаревших дублей", () => {
  const project = { shots: [shot({ frame_url: "/f" }), shot({ active_take: 1 })], exports: [] };
  let done = progress([hero()], project);
  assert.equal(done.frames, true);
  assert.equal(done.takes, false);
  project.shots[0].active_take = 2;
  project.shots[1].stale = true;
  done = progress([hero()], project);
  assert.equal(done.takes, true);
  assert.equal(done.polish, false);
});

test("все шаги пройдены — следующего нет", () => {
  const project = { shots: [shot({ line: { text: "а" }, audio: {}, frame_url: "/f", active_take: 1 })], exports: [{ id: 1 }] };
  assert.equal(nextStep(progress([hero()], project)), -1);
});

test("фильм-пример важнее последнего изменённого", () => {
  const list = [{ id: "a", title: "Другой" }, { id: "b", title: EXAMPLE.title }];
  assert.equal(pickProject(list).id, "b");
  assert.equal(pickProject([{ id: "a", title: "Другой" }]).id, "a");
  assert.equal(pickProject([]), null);
});

test("в сценарии говорят только герои примера, реплики короткие и без цифр", () => {
  const names = new Set(EXAMPLE.heroes.map((h) => h.name));
  const lines = EXAMPLE.script.split("\n").filter((l) => /^[А-ЯЁ][а-яё]+: /.test(l));
  assert.ok(lines.length >= 8);
  for (const line of lines) {
    const [name, text] = line.split(": ");
    assert.ok(names.has(name), name);
    assert.ok(text.split(/\s+/).length <= 12, text);
    assert.doesNotMatch(text, /\d/);
  }
});
