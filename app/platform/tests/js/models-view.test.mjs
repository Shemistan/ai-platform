// Вкладка «Модели» (PRD-036): размеры, что делать с моделью, итог проверки папки.
import assert from "node:assert/strict";
import { test } from "node:test";
import { loadStatic } from "./load.mjs";

const { action, blockedByToken, freshStart, isPreview, sizeText, summary } = await loadStatic("models/view.js");

const item = (patch = {}) => ({ id: "x", label: "X", status: "missing", installable: true, token: false, note: "", ...patch });

test("размер: гигабайты с округлением, мелкое — в мегабайтах, неизвестное — прочерк", () => {
  assert.equal(sizeText(27), "≈ 27 ГБ");
  assert.equal(sizeText(3.8), "≈ 3,8 ГБ");
  assert.equal(sizeText(0.5), "≈ 500 МБ");
  assert.equal(sizeText(null), "—");
});

test("действие: есть — ничего; закрытая без токена — подсказка; без весов — скачать; без программы — установить", () => {
  assert.equal(action(item({ status: "ready" }), false).kind, "none");
  assert.equal(action(item({ token: true }), false).kind, "token");
  assert.deepEqual(action(item({ token: true }), true), { kind: "install", text: "Скачать" });
  assert.equal(action(item({ status: "no_program" }), false).text, "Установить программу");
  assert.equal(action(item({ installable: false, note: "make lora" }), false).text, "make lora");
});

test("итог: диск не подключён, папки нет, пусто, найдено N из M", () => {
  assert.match(summary({ volume_missing: "/Volumes/SSD" }), /не подключён/);
  assert.match(summary({ exists: false, path: "/p" }), /Папки \/p нет/);
  assert.match(summary({ exists: true, empty: true }), /Моделей не найдено/);
  assert.equal(summary({ exists: true, found: 3, total: 10, free_gb: 196 }), "Найдено 3 из 10. Свободно 196 ГБ.");
});

test("без токена «скачать все» пропустит закрытые лицензией", () => {
  const sections = [{ items: [item({ label: "LTX-2.5", token: true }), item({ label: "Z" }), item({ label: "FLUX", token: true, status: "ready" })] }];
  assert.deepEqual(blockedByToken(sections, false), ["LTX-2.5"]);
  assert.deepEqual(blockedByToken(sections, true), []);
});

test("проверка другой папки — предпросмотр, своей — нет", () => {
  assert.equal(isPreview({ path: "/a" }, { path: "/b" }), true);
  assert.equal(isPreview({ path: "/a" }, { path: "/a" }), false);
  assert.equal(isPreview(null, { path: "/a" }), false);
});

test("перезапуск: страницу обновляем только по ответу нового процесса", () => {
  assert.equal(freshStart({ ok: true, uptime_s: 3600 }, 5000), false, "старый ещё закрывается");
  assert.equal(freshStart({ ok: true, uptime_s: 1 }, 5000), true);
  assert.equal(freshStart({ ok: true }, 5000), false);
});
