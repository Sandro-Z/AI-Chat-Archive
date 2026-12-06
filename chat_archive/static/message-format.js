"use strict";

const chatMarkdown = window.markdownit({ html: false, breaks: true, linkify: true });
const chatgptTags = new Set(["row", "box", "title", "caption", "asyncimage", "cite"]);
const claudeTags = new Set(["antartifact"]);
const richTag = /^<(\/?)([a-z][\w-]*)(?=\s|\/?>)((?:[^<>"']|"[^"]*"|'[^']*')*)>/i;
const artifactCode = /^(?:application\/vnd\.ant\.(?:code|react|svg|mermaid)|text\/html|image\/svg\+xml)$/i;

chatMarkdown.validateLink = raw => {
  try {
    const url = new URL(raw);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password;
  } catch {
    return false;
  }
};

function attribute(tag, name) {
  const attrs = /([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/g;
  for (const match of tag.matchAll(attrs)) {
    if (match[1].toLowerCase() === name) return match[2] ?? match[3] ?? match[4];
  }
  return "";
}

function citation(token, tag) {
  const url = attribute(tag, "url") || attribute(tag, "href");
  if (chatMarkdown.validateLink(url)) {
    token.content = "来源";
    token.meta = new URL(url).href;
  }
}

chatMarkdown.inline.ruler.before("text", "export_markup", (state, silent) => {
  const first = state.src[state.pos];
  if (first === "<" && (state.env.source === "chatgpt" || state.env.source === "claude")) {
    const match = state.src.slice(state.pos, state.posMax).match(richTag);
    if (!match) return false;
    const name = match[2].toLowerCase();
    const tags = state.env.source === "chatgpt" ? chatgptTags : claudeTags;
    if (!tags.has(name)) return false;
    if (!silent && name === "cite" && !match[1] && !state.linkLevel) {
      citation(state.push("export_citation", "", 0), match[3]);
    }
    state.pos += match[0].length;
    return true;
  }
  if (first === "[" && state.env.source === "gemini") {
    const match = state.src.slice(state.pos, state.posMax).match(/^\[cite_(?:start|end)\]|^\[cite:\s*(\d+(?:\s*,\s*\d+)*)\s*\]/i);
    if (!match) return false;
    if (!silent && match[1]) state.push("export_citation", "", 0).content = match[1];
    state.pos += match[0].length;
    return true;
  }
  return false;
});

chatMarkdown.core.ruler.after("text_join", "chatgpt_references", state => {
  if (state.env.source !== "chatgpt") return;
  for (const block of state.tokens) {
    for (const token of block.children || []) {
      if (token.type !== "text") continue;
      token.content = token.content.replace(/\uE200(cite|image_group|entity)\uE202([^\uE200\uE201]*)\uE201/g, (_, kind, payload) => {
        if (kind !== "entity") return "";
        try {
          const item = JSON.parse(payload);
          return Array.isArray(item) && typeof item[1] === "string" ? item[1] : "";
        } catch {
          return "";
        }
      });
    }
  }
});

function exportLine(state, line) {
  return state.src.slice(state.bMarks[line] + state.tShift[line], state.eMarks[line]);
}

function findExportEnd(state, start, end, name, scanFences) {
  let depth = 1;
  let fence;
  for (let line = start + 1; line < end; line += 1) {
    const text = exportLine(state, line).trimEnd();
    const marker = scanFences ? text.match(/^(`{3,}|~{3,})(.*)$/) : null;
    if (fence) {
      if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2]) fence = null;
      continue;
    }
    if (marker) {
      fence = marker[1];
      continue;
    }
    const tag = text.match(richTag);
    if (!tag || tag[0] !== text || tag[2].toLowerCase() !== name || text.endsWith("/>")) continue;
    depth += tag[1] ? -1 : 1;
    if (depth === 0) return line;
  }
  return -1;
}

function appendExportLabel(state, name, content) {
  const label = state.push("paragraph_open", "p", 1);
  label.attrSet("class", `export-${name}`);
  const inline = state.push("inline", "", 0);
  inline.content = content;
  inline.children = [];
  state.push("paragraph_close", "p", -1);
}

chatMarkdown.block.ruler.before("code", "export_block", (state, start, end, silent) => {
  const source = state.env.source;
  if ((source !== "chatgpt" && source !== "claude") || state.sCount[start] - state.blkIndent >= 4) return false;
  const text = exportLine(state, start).trimEnd();
  const tag = text.match(richTag);
  if (!tag || tag[1] || tag[0].endsWith("/>")) return false;
  const name = tag[2].toLowerCase();

  if (source === "chatgpt" && (name === "title" || name === "caption")) {
    const closing = `</${name}>`;
    if (!text.toLowerCase().endsWith(closing)) return false;
    if (silent) return true;
    appendExportLabel(state, name, text.slice(tag[0].length, -closing.length));
    state.line = start + 1;
    return true;
  }

  const isCard = source === "chatgpt" && (name === "row" || name === "box");
  const isArtifact = source === "claude" && name === "antartifact";
  if ((!isCard && !isArtifact) || tag[0] !== text || (state.env.exportDepth || 0) >= 8) return false;
  if (silent) return true;
  const code = isArtifact && artifactCode.test(attribute(tag[3], "type"));
  const close = findExportEnd(state, start, Math.min(end, start + 4096), name, !code);
  if (close < 0) return false;

  const wrapper = state.push("export_open", "div", 1);
  if (name !== "box") wrapper.attrSet("class", "export-card");
  const title = isArtifact ? attribute(tag[3], "title") : "";
  if (title) {
    const heading = state.push("export_artifact_title", "p", 0);
    heading.content = state.md.utils.unescapeAll(title);
  }
  if (code) {
    state.push("code_block", "code", 0).content = state.getLines(start + 1, close, state.blkIndent, true);
  } else {
    const indent = state.sCount.slice(start + 1, close).reduce((min, width, index) =>
      state.isEmpty(start + 1 + index) ? min : Math.min(min, width), Infinity);
    const inner = state.getLines(start + 1, close, Number.isFinite(indent) ? indent : 0, true);
    const tokens = [];
    state.md.block.parse(inner, state.md, { ...state.env, exportDepth: (state.env.exportDepth || 0) + 1 }, tokens);
    for (const token of tokens) {
      token.level += state.level;
      state.tokens.push(token);
    }
  }
  state.push("export_close", "div", -1);
  state.line = close + 1;
  return true;
}, { alt: ["paragraph", "reference", "blockquote"] });

const renderRules = chatMarkdown.renderer.rules;
const escapeMarkdownHtml = chatMarkdown.utils.escapeHtml;
renderRules.export_artifact_title = (tokens, index) => `<p class="export-title">${escapeMarkdownHtml(tokens[index].content)}</p>\n`;
renderRules.export_citation = (tokens, index) => {
  const { content, meta: url } = tokens[index];
  if (!content) return "";
  const label = escapeMarkdownHtml(content);
  return url
    ? `<a class="export-citation" href="${escapeMarkdownHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`
    : `<sup class="export-citation">${label}</sup>`;
};
renderRules.link_open = (tokens, index, options, env, renderer) => {
  tokens[index].attrSet("target", "_blank");
  tokens[index].attrSet("rel", "noopener noreferrer");
  return renderer.renderToken(tokens, index, options);
};
renderRules.image = (tokens, index, options, env, renderer) => {
  // Exports can point to tracking URLs or assets that aren't in the archive.
  const image = tokens[index];
  const label = renderer.renderInlineAsText(image.children, options, env) || "查看图片";
  const url = escapeMarkdownHtml(image.attrGet("src"));
  if (image.meta?.insideLink) return escapeMarkdownHtml(label);
  return `<a class="message-image-link" href="${url}" target="_blank" rel="noopener noreferrer">${escapeMarkdownHtml(label)}</a>`;
};
chatMarkdown.core.ruler.after("inline", "local_images_and_table_alignment", state => {
  for (const token of state.tokens) {
    if (token.type === "th_open" || token.type === "td_open") {
      const alignment = token.attrIndex("style");
      if (alignment >= 0) {
        const [, style] = token.attrs.splice(alignment, 1)[0];
        const align = style.match(/^text-align:\s*(left|center|right)$/)?.[1];
        if (align) token.attrSet("class", `align-${align}`);
      }
    }
    let linkDepth = 0;
    for (const inline of token.children || []) {
      if (inline.type === "link_open") linkDepth += 1;
      if (inline.type === "link_close") linkDepth -= 1;
      if (inline.type === "image" && linkDepth > 0) inline.meta = { insideLink: true };
    }
  }
});
renderRules.table_open = (tokens, index, options, env, renderer) =>
  '<div class="message-table" role="region" aria-label="表格" tabindex="0">' + renderer.renderToken(tokens, index, options);
renderRules.table_close = (tokens, index, options, env, renderer) =>
  renderer.renderToken(tokens, index, options) + '</div>\n';

function formatChatMarkdown(text, source) {
  return chatMarkdown.render(text, { source });
}
