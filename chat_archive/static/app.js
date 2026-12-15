"use strict";

const $ = id => document.getElementById(id);
const sources = { all: "全部对话", chatgpt: "ChatGPT", gemini: "Gemini", claude: "Claude",
  deepseek: "DeepSeek", grok: "Grok", other: "其他" };
const glyphs = { chatgpt: "C", gemini: "✦", claude: "✳", deepseek: "D", grok: "G", other: "…", user: "我" };
const token = document.querySelector('meta[name="archive-token"]').content;
const saveExports = document.querySelector('meta[name="archive-save-exports"]').content === "yes";
const state = {
  source: "all", query: "", selected: "", next: null, listRequest: null, chatRequest: null,
  view: "library", importing: false, dirty: false, memoryLoaded: false,
};
const conversationList = $("conversation-list");
const conversationRows = $("conversation-rows");
const listStatus = $("list-status");
const listRetry = $("list-retry");
let searchTimer;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function mark(source) {
  const item = element("span", "source-mark " + (source === "user" ? "all" : source), glyphs[source]);
  item.setAttribute("aria-hidden", "true");
  return item;
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...options.headers, "X-Archive-Token": token },
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.error || "本地请求失败，请重试。");
  }
  return response;
}

let toastTimer;
function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 4100);
}

function prettyDate(value, detailed = false) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return "";
  const options = { year: "numeric", month: "short", day: "numeric" };
  if (detailed) Object.assign(options, { hour: "2-digit", minute: "2-digit" });
  return date.toLocaleString("zh-CN", options);
}

function selectedNav() {
  for (const button of $("sources").querySelectorAll("button")) {
    const active = state.view === "library" && button.dataset.source === state.source;
    button.classList.toggle("selected", active);
    button.setAttribute("aria-pressed", active);
  }
  $("show-memory").classList.toggle("selected", state.view === "memory");
  $("show-memory").setAttribute("aria-pressed", state.view === "memory");
}

function showLibrary() {
  state.view = "library";
  document.body.classList.remove("memory-mode");
  $("memory-pane").hidden = true;
  $("reader").hidden = !state.selected;
  $("empty").hidden = Boolean(state.selected);
  selectedNav();
}

function clearSelection() {
  state.selected = "";
  state.chatRequest?.abort();
  document.body.classList.remove("reading-mode");
  $("reader").hidden = true;
  $("empty").hidden = false;
  document.querySelector(".conversation-row.selected")?.classList.remove("selected");
}

function conversationRow(chat) {
  const button = element("button", "conversation-row" + (chat.id === state.selected ? " selected" : ""));
  button.type = "button";
  button.dataset.chat = chat.id;
  if (chat.id === state.selected) button.setAttribute("aria-current", "true");
  const top = element("span", "row-top");
  top.append(mark(chat.source), element("span", "row-title", chat.title),
    element("span", "row-date", prettyDate(chat.date)));
  button.append(top, element("span", "row-excerpt", chat.preview?.replace(/\s+/g, " ") || ""));
  button.addEventListener("click", () => openChat(chat.id));
  return button;
}

function loadNextPage() {
  if (state.next === null || state.listRequest || !listRetry.hidden || !conversationList.clientHeight) return;
  const remaining = conversationList.scrollHeight - conversationList.scrollTop - conversationList.clientHeight;
  if (remaining <= 160) refreshList(true);
}

async function readArchiveJSON(path, signal) {
  for (let attempt = 0; !signal.aborted; attempt += 1) {
    const connection = new AbortController();
    const abort = () => connection.abort();
    signal.addEventListener("abort", abort, { once: true });
    const timeout = setTimeout(abort, 10000);
    try {
      return await (await request(path, { signal: connection.signal })).json();
    } catch (error) {
      if (signal.aborted) return;
      const timedOut = connection.signal.aborted;
      if (!(timedOut || error instanceof TypeError || error instanceof SyntaxError)) throw error;
      if (attempt === 1) throw new Error(timedOut ? "读取本机档案超时。" : "无法读取本机档案。请重新打开应用后再试。");
    } finally {
      clearTimeout(timeout);
      signal.removeEventListener("abort", abort);
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
}

async function refreshList(append = false) {
  if (append && (state.next === null || state.listRequest)) return;
  const offset = append ? state.next : 0;
  if (!append) {
    clearTimeout(searchTimer);
    state.next = null;
    state.listRequest?.abort();
  }
  const controller = new AbortController();
  state.listRequest = controller;
  listRetry.hidden = true;
  listStatus.textContent = "正在加载…";
  try {
    const search = new URLSearchParams({ source: state.source, q: state.query, offset: String(offset) });
    const result = await readArchiveJSON("/api/list?" + search, controller.signal);
    if (controller.signal.aborted) return;
    const all = Object.values(result.totals).reduce((sum, count) => sum + count, 0);
    for (const key of Object.keys(sources)) {
      $("count-" + key).textContent = (key === "all" ? all : (result.totals[key] || 0)).toLocaleString("zh-CN");
    }
    $("list-title").textContent = sources[state.source];
    $("list-count").textContent = (state.query ? "找到 " : "") + result.total.toLocaleString("zh-CN") + " 条对话";
    $("empty-title").textContent = all ? "选择一条对话" : "开始整理你的 AI 对话";
    $("empty-description").textContent = all
      ? "在左侧选择一条对话，或按来源和关键词查找。"
      : "导入聊天备份，在这里阅读、搜索并迁移你的历史对话。";
    $("empty-import").hidden = Boolean(all);
    if (!append) {
      conversationRows.replaceChildren();
      conversationList.scrollTop = 0;
    }
    if (!result.items.length && !append) {
      conversationRows.append(element("p", "list-empty", state.query
        ? "没有找到匹配的对话。"
        : "这个范围还没有对话。"));
    }
    conversationRows.append(...result.items.map(conversationRow));
    state.next = result.next;
  } catch (error) {
    if (!controller.signal.aborted) {
      listStatus.textContent = error.message;
      listRetry.hidden = false;
    }
    return;
  } finally {
    if (state.listRequest === controller) {
      state.listRequest = null;
      if (listRetry.hidden) listStatus.textContent = "";
    }
  }
  loadNextPage();
}

function renderMessage(message, source) {
  const fromUser = message.role === "user";
  const card = element("article", "message" + (fromUser ? " user" : ""));
  const name = fromUser ? "我" : sources[source];
  const head = element("header", "message-header");
  head.append(mark(fromUser ? "user" : source), element("span", "", name),
    element("span", "message-time", prettyDate(message.date, true)));
  card.append(head);
  if (message.text) {
    const body = element("div", "message-body");
    body.innerHTML = formatChatMarkdown(message.text, fromUser ? undefined : source);
    card.append(body);
  }
  if (message.files.length) {
    const files = element("ul", "attachment-list");
    files.setAttribute("aria-label", "导出记录中的附件名称");
    for (const name of message.files) files.append(element("li", "", "附件 · " + name));
    card.append(files);
  }
  return card;
}

async function openChat(id) {
  state.chatRequest?.abort();
  const controller = new AbortController();
  state.chatRequest = controller;
  try {
    const chat = await readArchiveJSON("/api/chat/" + id, controller.signal);
    if (controller.signal.aborted || state.view !== "library") return;
    state.selected = id;
    for (const row of $("conversation-list").querySelectorAll(".conversation-row")) {
      const active = row.dataset.chat === id;
      row.classList.toggle("selected", active);
      if (active) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    }
    $("chat-provider").replaceChildren(mark(chat.source), document.createTextNode(sources[chat.source]));
    $("chat-date").textContent = prettyDate(chat.date, true);
    $("chat-title").textContent = chat.title;
    $("chat-summary").textContent = chat.messages.length + " 条消息";
    const messages = document.createDocumentFragment();
    const branches = [];
    for (const msg of chat.messages) {
      const card = renderMessage(msg, chat.source);
      if (msg.alternate) branches.push(card);
      else messages.append(card);
    }
    if (branches.length) {
      const panel = element("details", "branch-panel");
      panel.append(element("summary", "", "其他分支 · " + branches.length + " 条消息"), ...branches);
      messages.append(panel);
    }
    $("messages").replaceChildren(messages);
    document.body.classList.add("reading-mode");
    $("reader").hidden = false;
    $("empty").hidden = true;
    $("main-pane").scrollTop = 0;
  } catch (error) {
    if (!controller.signal.aborted) toast(error.message);
  } finally {
    if (state.chatRequest === controller) state.chatRequest = null;
  }
}

async function download(path, filename) {
  const response = await request(path);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = element("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

async function exportDocument(path, filename) {
  if (saveExports) {
    const result = await (await request(path, { method: "POST" })).json();
    return result.path;
  }
  await download(path, filename);
  return "";
}

if (saveExports) {
  $("download-chat").textContent = "保存 Markdown";
  $("download-bundle").textContent = "保存迁移包";
  $("draft-note").textContent = "迁移文件保存在「文档 → AI-Chat-Archive → Exports」。上传给新 AI 前，请审阅内容。";
}

function withButton(id, task) {
  const button = $(id);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await task();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
}

$("sources").addEventListener("click", event => {
  const button = event.target.closest("[data-source]");
  if (!button) return;
  state.source = button.dataset.source;
  clearSelection();
  showLibrary();
  refreshList();
});
$("back-to-list").addEventListener("click", clearSelection);
$("search").addEventListener("input", () => {
  const query = $("search").value.trim();
  if (query === state.query) return;
  state.query = query;
  state.next = null;
  state.listRequest?.abort();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => refreshList(), 160);
});
conversationList.addEventListener("scroll", loadNextPage, { passive: true });
new ResizeObserver(loadNextPage).observe(conversationList);
listRetry.addEventListener("click", () => refreshList(state.next !== null));
document.addEventListener("keydown", event => {
  if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.target.closest("input, textarea, select")
      && state.view === "library" && !$("import-dialog").open
      && getComputedStyle($("list-pane")).display !== "none") {
    event.preventDefault();
    $("search").focus();
  }
});
withButton("download-chat", async () => {
  const id = state.selected;
  if (!id) return;
  const file = await exportDocument("/api/chat/" + id + "/download", "chat-" + id + ".md");
  if (file) toast("已保存到 " + file);
});

function openImport() {
  if ($("import-dialog").open) return;
  $("import-progress").replaceChildren();
  $("import-dialog").showModal();
}

for (const id of ["open-import", "empty-import"]) $(id).addEventListener("click", openImport);
for (const id of ["close-import", "done-import"]) {
  $(id).addEventListener("click", () => { if (!state.importing) $("import-dialog").close(); });
}
$("import-dialog").addEventListener("cancel", event => { if (state.importing) event.preventDefault(); });

function importProgress(text, cls = "") {
  const node = element("p", cls, text);
  $("import-progress").append(node);
  node.scrollIntoView({ block: "nearest" });
  return node;
}

async function importFiles(fileList) {
  const files = Array.from(fileList);
  if (!files.length || state.importing) return;
  state.importing = true;
  $("import-progress").replaceChildren();
  const controls = ["file-picker", "import-source", "close-import", "done-import"];
  controls.forEach(id => { $(id).disabled = true; });
  const source = $("import-source").value;
  try {
    for (const file of files) {
      const item = importProgress("正在读取 " + file.name + "…");
      try {
        const path = "/api/import?" + new URLSearchParams({ source });
        const response = await request(path, {
          method: "POST", body: file, headers: { "X-Archive-Filename": encodeURIComponent(file.name) },
        });
        const result = await response.json();
        item.textContent = file.name + "　新增 " + result.added + " · 更新 " + result.updated
          + " · 已存在 " + result.unchanged + " · 跳过 " + result.skipped;
        for (const warning of result.warnings) importProgress(warning);
      } catch (error) {
        item.textContent = file.name + "　" + error.message;
        item.className = "error";
      }
    }
    await refreshList();
    if (state.selected && state.view === "library") await openChat(state.selected);
  } finally {
    controls.forEach(id => { $(id).disabled = false; });
    $("file-picker").value = "";
    state.importing = false;
  }
}

$("file-picker").addEventListener("change", event => importFiles(event.target.files));
const drop = $("drop-area");
drop.addEventListener("dragover", event => {
  event.preventDefault();
  if (!state.importing) drop.classList.add("dragging");
});
drop.addEventListener("dragleave", () => drop.classList.remove("dragging"));
drop.addEventListener("drop", event => {
  event.preventDefault();
  drop.classList.remove("dragging");
  importFiles(event.dataTransfer.files);
});

withButton("show-memory", async () => {
  state.view = "memory";
  state.chatRequest?.abort();
  document.body.classList.add("memory-mode");
  $("memory-pane").hidden = false;
  $("empty").hidden = true;
  $("reader").hidden = true;
  $("main-pane").scrollTop = 0;
  selectedNav();
  if (!state.memoryLoaded) {
    $("memory-source").value = state.source;
    const result = await (await request("/api/memory")).json();
    if (!state.dirty) $("memory-draft").value = result.text;
    state.memoryLoaded = true;
  }
});

function addCandidate(button, item) {
  const draft = $("memory-draft");
  const line = "- " + item.text;
  if (!draft.value.split("\n").includes(line)) {
    const value = draft.value.trimEnd();
    const next = value ? value + "\n" + line : line;
    if (next.length > draft.maxLength) {
      toast("记忆文本已达长度上限。");
      return;
    }
    draft.value = next;
    state.dirty = true;
  }
  button.disabled = true;
  button.textContent = "已加入";
}

withButton("generate-memory", async () => {
  const status = $("memory-status");
  const container = $("candidates");
  status.textContent = "正在从本机档案提取候选…";
  const source = $("memory-source").value;
  $("memory-source").disabled = true;
  try {
    const path = "/api/memory/candidates?" + new URLSearchParams({ source });
    const result = await (await request(path)).json();
    container.replaceChildren();
    for (const group of result.groups) {
      if (!group.items.length) continue;
      const section = element("section", "candidate-group");
      section.append(element("h4", "", group.title));
      for (const item of group.items) {
        const row = element("div", "candidate");
        const details = element("div");
        details.append(element("p", "", item.text));
        const hint = element("button", "text-button", sources[item.source] + " · " + item.title);
        hint.title = item.date;
        hint.addEventListener("click", () => {
          showLibrary();
          openChat(item.chat);
        });
        details.append(hint);
        const button = element("button", "button", "加入");
        button.addEventListener("click", () => addCandidate(button, item));
        row.append(details, button);
        section.append(row);
      }
      container.append(section);
    }
    status.textContent = result.candidates
      ? "从 " + result.scanned + " 条发言中提取了 " + result.candidates + " 条候选。"
      : "没有识别出稳定的长期信息。你可以直接编辑迁移记忆。";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    $("memory-source").disabled = false;
  }
});

$("memory-draft").addEventListener("input", () => { state.dirty = true; });
async function saveMemory() {
  const text = $("memory-draft").value;
  await request("/api/memory", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  });
  if ($("memory-draft").value === text) state.dirty = false;
  state.memoryLoaded = true;
}
withButton("save-memory", async () => {
  await saveMemory();
  toast("记忆已保存在本机。");
});
withButton("download-bundle", async () => {
  const status = $("memory-status");
  const source = $("memory-source").value;
  status.textContent = "正在整理聊天分卷和迁移记忆…";
  try {
    if (state.dirty) await saveMemory();
    const file = await exportDocument("/api/bundle?" + new URLSearchParams({ source }), "AI-chat-migration.zip");
    status.textContent = file ? "迁移包已保存到 " + file : "迁移包已生成。解压后可查看记忆和聊天分卷。";
  } catch (error) {
    status.textContent = error.message;
  }
});
window.addEventListener("beforeunload", event => {
  if (!state.dirty) return;
  event.preventDefault();
  event.returnValue = true;
});

if (document.querySelector('meta[name="archive-desktop"]').content === "yes") {
  $("exit-app").hidden = false;
  withButton("exit-app", async () => {
    if (state.dirty) await saveMemory();
    await request("/api/exit", { method: "POST" });
    document.body.replaceChildren(element("p", "empty", "对话档案已退出。可以关闭此窗口。"));
    window.close();
  });
}

refreshList();
