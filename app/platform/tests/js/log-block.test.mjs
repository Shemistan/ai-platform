// logBlock() из ui.js: раскрытый лог и место прокрутки переживают перерисовку карточки опросом.
import assert from "node:assert/strict";
import { test } from "node:test";
import { loadStatic } from "./load.mjs";

// Минимальный DOM: столько, сколько нужно h() и logBlock().
class FakeNode {
  constructor(tag) {
    this.tag = tag;
    this.attrs = new Map();
    this.children = [];
    this.listeners = new Map();
    this.isConnected = true;
    this.scrollTop = 0;
    this.scrollHeight = 1000;
    this.clientHeight = 100;
  }
  setAttribute(k, v) {
    this.attrs.set(k, String(v));
  }
  getAttribute(k) {
    return this.attrs.get(k) ?? null;
  }
  hasAttribute(k) {
    return this.attrs.has(k);
  }
  get open() {
    return this.attrs.has("open");
  }
  set open(value) {
    if (value) this.attrs.set("open", "");
    else this.attrs.delete("open");
  }
  addEventListener(type, fn) {
    this.listeners.set(type, fn);
  }
  fire(type) {
    this.listeners.get(type)?.();
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
}
class FakeText extends FakeNode {
  constructor(text) {
    super("#text");
    this.data = text;
  }
}
globalThis.Node = FakeNode;
globalThis.location = { href: "http://127.0.0.1:8765/models/" };
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (t) => new FakeText(t) };
const frames = [];
globalThis.requestAnimationFrame = (fn) => frames.push(fn);
const flush = () => frames.splice(0).forEach((fn) => fn());

const { logBlock } = await loadStatic("ui.js");
const preOf = (details) => details.children.find((c) => c.tag === "pre");

test("без ключа — закрытый лог, как раньше; пустой лог — ничего", () => {
  assert.equal(logBlock([]), null);
  assert.equal(logBlock(["a"]).open, false);
});

test("раскрытый лог остаётся раскрытым после перерисовки и идёт за новыми строками", () => {
  const first = logBlock(["a", "b"], "Лог", "task-1");
  assert.equal(first.open, false);
  first.open = true;
  first.fire("toggle");

  const again = logBlock(["a", "b", "c"], "Лог", "task-1");
  assert.equal(again.open, true, "перерисовка не закрыла лог");
  flush();
  assert.equal(preOf(again).scrollTop, 1000, "у конца — к новым строкам");
  assert.equal(logBlock(["a"], "Лог", "task-2").open, false, "у другой задачи свой лог");
});

test("место прокрутки внутри лога сохраняется, закрытый лог забывается", () => {
  const first = logBlock(["a"], "Лог", "task-3");
  first.open = true;
  first.fire("toggle");
  const pre = preOf(first);
  pre.scrollTop = 250;
  pre.fire("scroll");

  const again = logBlock(["a", "b"], "Лог", "task-3");
  again.fire("toggle"); // браузер шлёт toggle и при создании с open — место не теряется
  flush();
  assert.equal(preOf(again).scrollTop, 250);

  again.open = false;
  again.fire("toggle");
  assert.equal(logBlock(["a"], "Лог", "task-3").open, false);
});
