const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "../chat_archive/static/app.js"), "utf8");
const settle = () => new Promise(resolve => setImmediate(resolve));

function listResponse(offset, next) {
  return {
    ok: true,
    json: async () => ({
      items: [{ id: String(offset), source: "claude", title: "测试对话" }],
      total: 2,
      totals: { claude: 2 },
      next,
    }),
  };
}

function runList(loadPage) {
  const elements = new Map();
  const timers = new Map();
  const requests = [];
  let timerId = 0;
  let resize;
  function createElement() {
    return {
      hidden: true,
      textContent: "",
      children: [],
      dataset: {},
      handlers: {},
      addEventListener(event, handler) { this.handlers[event] = handler; },
      setAttribute() {},
      append(...children) { this.children.push(...children); },
      replaceChildren() { this.children.length = 0; },
    };
  }
  function getElementById(id) {
    if (!elements.has(id)) elements.set(id, createElement());
    return elements.get(id);
  }
  const list = getElementById("conversation-list");
  Object.assign(list, { clientHeight: 200, scrollHeight: 600, scrollTop: 0 });
  vm.runInNewContext(app, {
    AbortController,
    SyntaxError,
    TypeError,
    URLSearchParams,
    ResizeObserver: class {
      constructor(handler) { resize = handler; }
      observe() {}
    },
    document: { getElementById, createElement, addEventListener() {}, querySelector: () => ({ content: "no" }) },
    window: { addEventListener() {} },
    fetch: async (url, { signal }) => {
      const offset = Number(new URL(url, "http://localhost").searchParams.get("offset"));
      requests.push(offset);
      return offset === 0 ? listResponse(0, 40) : loadPage(signal);
    },
    setTimeout: (callback, delay) => {
      timers.set(++timerId, { callback, delay });
      return timerId;
    },
    clearTimeout: id => timers.delete(id),
  });
  return {
    requests,
    rows: getElementById("conversation-rows").children,
    status: getElementById("list-status"),
    retry: getElementById("list-retry"),
    scroll() {
      list.scrollTop = 400;
      list.handlers.scroll();
    },
    resize,
    async fireTimer(delay) {
      const matching = [...timers].filter(([, timer]) => timer.delay === delay);
      assert.equal(matching.length, 1);
      const [[id, { callback }]] = matching;
      timers.delete(id);
      callback();
      await settle();
    },
  };
}

for (const [failure, fail] of [
  ["a connection failure", () => { throw new TypeError("Failed to fetch"); }],
  ["an incomplete response", () => ({ ok: true, json: async () => JSON.parse("{") })],
]) {
  test(`${failure} on first scroll retries the same page once and appends it`, async () => {
    let attempts = 0;
    const list = runList(() => ++attempts === 1 ? fail() : listResponse(40, null));
    await settle();
    list.scroll();
    await settle();
    assert.equal(list.retry.hidden, true);
    await list.fireTimer(250);
    assert.deepEqual(list.requests, [0, 40, 40]);
    assert.equal(list.rows.length, 2);
    assert.equal(list.status.textContent, "");
  });
}

test("two timeouts stop automatic requests until the user retries", async () => {
  let attempts = 0;
  const list = runList(signal => {
    if (++attempts === 3) return listResponse(40, null);
    return new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  });
  await settle();
  list.scroll();
  await list.fireTimer(10000);
  await list.fireTimer(250);
  await list.fireTimer(10000);
  assert.equal(list.retry.hidden, false);
  assert.match(list.status.textContent, /超时/);
  assert.equal(list.rows.length, 1);
  list.scroll();
  list.resize();
  await settle();
  assert.deepEqual(list.requests, [0, 40, 40]);
  list.retry.handlers.click();
  await settle();
  assert.deepEqual(list.requests, [0, 40, 40, 40]);
  assert.equal(list.rows.length, 2);
  assert.equal(list.retry.hidden, true);
});
