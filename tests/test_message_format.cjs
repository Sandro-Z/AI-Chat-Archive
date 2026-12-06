const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const browser = vm.createContext({ URL });
browser.window = browser;
for (const script of ["markdown-it.min.js", "message-format.js"]) {
  const filename = resolve(__dirname, "../chat_archive/static", script);
  vm.runInContext(readFileSync(filename, "utf8"), browser, { filename });
}
const render = vm.runInContext("formatChatMarkdown", browser);

test("ChatGPT cards, CJK tables and citations display as formatted content", () => {
  const html = render([
    "## 迎新礼遇",
    "<row align=start>",
    '  <AsyncImage query="Example > label" aspectRatio="4:3"/>',
    "  <box gap=1>",
    '    <title size="lg">1个环亚点数</title>',
    "    **任意金額**",
    "    <caption>活动日期</caption>",
    "  </box>",
    "</row>",
    "| 项目 | 条款 |",
    "|---|---:|",
    "| 金额 | **HK$20** |",
    '[官方活动](https://example.com) <Cite ref="turn123view0"/>',
    '参见 <Cite url="https://example.org/source"/>',
  ].join("\r\n"), "chatgpt");

  assert.match(html, /<h2>迎新礼遇<\/h2>/);
  assert.match(html, /class="export-card"/);
  assert.match(html, /class="export-title">1个环亚点数/);
  assert.match(html, /<strong>任意金額<\/strong>/);
  assert.match(html, /class="export-caption">活动日期/);
  assert.match(html, /<th class="align-right">条款<\/th>/);
  assert.match(html, /<td class="align-right"><strong>HK\$20<\/strong><\/td>/);
  assert.match(html, />官方活动<\/a>/);
  assert.match(html, /class="export-citation" href="https:\/\/example\.org\/source"/);
  assert.doesNotMatch(html, /AsyncImage|turn123view0|&lt;\/?(?:row|box)|\|---/);
});

test("ChatGPT private-use markers are filtered without changing code samples", () => {
  const html = render([
    '内容 \uE200cite\uE202turn0search0\uE201 / \uE200entity\uE202["brand","名称","other"]\uE201',
    '',
    '`<Cite ref="example"/>`',
    '',
    '~~~html',
    '<row>',
    '~~~',
  ].join("\n"), "chatgpt");

  assert.match(html, /内容 +\/ 名称/);
  assert.match(html, /<code>&lt;Cite ref=&quot;example&quot;\/&gt;<\/code>/);
  assert.match(html, /<pre><code[^>]*>&lt;row&gt;/);
  assert.doesNotMatch(html, /turn0search0|\uE200/);
  assert.match(render('<Cite ref="user sample"/>'), /&lt;Cite/);
});

test("Claude artifacts and Gemini citations retain their content", () => {
  const claude = render([
    '<antArtifact title="示例 &amp; 测试" type="application/vnd.ant.code">',
    '<div>内容</div>',
    '</antArtifact>',
  ].join("\n"), "claude");
  assert.match(claude, /class="export-title">示例 &amp; 测试/);
  assert.match(claude, /<pre><code>&lt;div&gt;内容&lt;\/div&gt;/);
  assert.doesNotMatch(claude, /antArtifact/);

  const gemini = render("[cite_start]结论 [cite: 1, 2]\n\n1. 第一项\n   - 子项\n\n> 引文", "gemini");
  assert.match(gemini, /<sup class="export-citation">1, 2<\/sup>/);
  assert.match(gemini, /<ol>[\s\S]*<ul>/);
  assert.match(gemini, /<blockquote>/);
  assert.doesNotMatch(gemini, /\[cite/);
});

test("all sources share Markdown and render images as manually opened links", () => {
  const markdown = [
    "~~删除线~~ 和 *斜体*",
    "",
    "| A | B |",
    "|---|---|",
    "| `a\\|b` | [链接](https://example.org/) |",
    "",
    '[![图片](https://example.org/image)](https://example.org/page)',
    '![单独图片](https://example.org/image)',
    '<img src="https://example.org/other">',
    '[禁止的地址](file:///tmp/example)',
  ].join("\n");
  for (const source of ["chatgpt", "claude", "gemini"]) {
    const html = render(markdown, source);
    assert.match(html, /<s>删除线<\/s> 和 <em>斜体<\/em>/);
    assert.match(html, /<td><code>a\|b<\/code><\/td>/);
    assert.match(html, /href="https:\/\/example\.org\/page"[^>]*>图片<\/a>/);
    assert.match(html, /class="message-image-link"[^>]*>单独图片<\/a>/);
    assert.match(html, /&lt;img/);
    assert.doesNotMatch(html, /<img|href="file:/);
  }
});
