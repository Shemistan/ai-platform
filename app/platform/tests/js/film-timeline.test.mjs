// Геометрия аниматика и дорожек «Фильма» без браузера.
import assert from "node:assert/strict";
import { test } from "node:test";
import { loadStatic } from "./load.mjs";

const { duration, layout, linePositions, move, sceneGroups, shotAt, toPixels, toSeconds } = await loadStatic("film/timeline.js");

const shots = [
  { id: "a", duration_s: 1.1, scene_id: "park" },
  { id: "b", duration_s: 2.2, scene_id: "park", line: { hero_id: "fox", text: "Да" }, audio: { duration_s: 1.9 } },
  { id: "c", duration_s: 4, scene_id: "", line: { hero_id: "fox", text: "Нет" } },
  { id: "d", duration_s: 1, scene_id: "park" },
];

test("шоты идут подряд, длина — сумма длительностей", () => {
  assert.deepEqual(layout(shots, 100), [
    { id: "a", start_s: 0, end_s: 1.1, x: 0, w: 110 },
    { id: "b", start_s: 1.1, end_s: 3.3, x: 110, w: 220 },
    { id: "c", start_s: 3.3, end_s: 7.3, x: 330, w: 400 },
    { id: "d", start_s: 7.3, end_s: 8.3, x: 730, w: 100 },
  ]);
  assert.equal(duration(shots), 8.3);
  assert.equal(duration([]), 0);
  assert.deepEqual(layout([]), []);
});

test("масштаб меняет геометрию, время остаётся прежним", () => {
  assert.equal(toPixels(2.25, 40), 90);
  assert.equal(toPixels(2.25, 80), 180);
  assert.equal(toSeconds(180, 80), 2.25);
  assert.equal(toSeconds(toPixels(4)), 4);
  assert.deepEqual(layout(shots, 50)[1], { id: "b", start_s: 1.1, end_s: 3.3, x: 55, w: 110 });
});

test("округление границ не оставляет дыр и не накапливает сдвиг", () => {
  const many = Array.from({ length: 100 }, (_, id) => ({ id, duration_s: 1.3333333 }));
  const spans = layout(many, 50);
  assert.equal(spans[0].w, 67);
  assert.equal(spans[1].w, 66);
  for (const [i, s] of spans.entries()) {
    assert.equal(s.x + s.w, spans[i + 1]?.x ?? 6667);
    assert.equal(s.end_s, spans[i + 1]?.start_s ?? duration(many));
  }
});

test("сцены объединяются только по соседству, в том числе через шоты без сцены группа не тянется", () => {
  assert.deepEqual(sceneGroups(shots, layout(shots, 100)), [
    { scene_id: "park", x: 0, w: 330 },
    { scene_id: "", x: 330, w: 400 },
    { scene_id: "park", x: 730, w: 100 },
  ]);
  assert.deepEqual(sceneGroups([], []), []);
});

test("перенос в обе стороны и за края не меняет исходный порядок", () => {
  const order = Object.freeze(["a", "b", "c", "d"]);
  assert.deepEqual(move(order, "a", 2), ["b", "c", "a", "d"]);
  assert.deepEqual(move(order, "c", 1), ["a", "c", "b", "d"]);
  assert.deepEqual(move(order, "c", -1), ["c", "a", "b", "d"]);
  assert.deepEqual(move(order, "b", 9), ["a", "c", "d", "b"]);
  assert.deepEqual(move(order, "a", 0), order);
  assert.deepEqual(move(order, "x", 0), order);
});

test("реплики начинаются через 0,15 с, длина берётся из звука или из шота", () => {
  assert.deepEqual(linePositions(shots, 100), [
    { id: "b", line: shots[1].line, start_s: 1.25, end_s: 3.15, x: 125, w: 190 },
    { id: "c", line: shots[2].line, start_s: 3.45, end_s: 7.15, x: 345, w: 370 },
  ]);
  assert.equal(linePositions(shots, 40)[0].x, 50);
});

test("правая граница принадлежит следующему шоту, за фильмом шотов нет", () => {
  const spans = layout(shots);
  assert.equal(shotAt(spans, -1), null);
  assert.equal(shotAt(spans, 0).id, "a");
  assert.equal(shotAt(spans, 3.299).id, "b");
  assert.equal(shotAt(spans, 3.3).id, "c");
  assert.equal(shotAt(spans, duration(shots)), null);
  assert.equal(shotAt([], 0), null);
});
