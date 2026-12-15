# 对话档案

在一台电脑上浏览 ChatGPT、Gemini、Claude、DeepSeek 和 Grok 等来源的聊天备份。从历史发言提取可编辑的记忆，并把全部已归档的聊天正文整理成可以交给新 AI 的分卷。

## Windows 使用

1. 从 GitHub Releases 下载 `AI-Chat-Archive.exe`。
2. 双击启动。应用优先使用 Microsoft Edge 的独立窗口，找不到 Edge 时使用系统默认浏览器。
3. 点击「导入档案」，选择一个或多个聊天备份文件。导入后可按来源筛选和搜索。

Windows 用户文件保存在系统「文档」下的 `AI-Chat-Archive` 文件夹。首次运行会写入 `使用说明.md`、许可证和 `archive.sqlite3`。通过应用保存的 Markdown 与迁移包在 `Exports` 子文件夹中。若当前库还未创建，应用会从旧版便携程序的应用数据目录复制 SQLite 档案。备份时请先退出应用，再复制整个文件夹。

Linux 开发版默认使用 `~/.local/share/ai-chat-archive/archive.sqlite3`，也遵循 `XDG_DATA_HOME`。

## 导入其他备份

在「导入档案」中保留「自动识别」，选择单个文件或混合格式的 ZIP。应用会逐个检查压缩包内的文件，无需统一文件名或目录结构。

- **ChatGPT Team** 可直接导入同时包含 JSON 和 Markdown 的备份包。同一目录下有同名的两种格式时，优先读取能解析出对话的 JSON，保留消息分支。
- **HTML 聊天记录** 可单独导入，也可将多份 HTML 打包。页面中需要有可识别的消息区块和发言角色。
- **Google AI Studio** 将保存对话的文件夹压缩为 ZIP 后导入。即使文件没有扩展名，也能识别含 `chunkedPrompt.chunks` 的会话，并归入 Gemini。

通用 JSON 或 JSONL 需要包含角色和消息正文。Markdown 可用 `# User` 和 `# Assistant` 标记发言。纯文本也可按下面的方式分行标记角色。

~~~text
用户：明早的会议要带什么？
助手：请带上项目计划和上次的会议纪要。
~~~

无法判断平台的对话会归入「其他」。如果已知这些记录来自同一平台，可在导入前手动选择来源。缺少角色标记的笔记或只有图片的页面可能无法识别。

## 支持的官方导出

| 来源 | 建议输入 | 读取范围 |
| --- | --- | --- |
| ChatGPT | 原始 ZIP、`conversations.json`、带编号的 `conversations-*.json` | 有效主对话和可见的其他分支。旧版 `chat.html` 支持常见的静态对话及内嵌 JSON 结构。 |
| Gemini | Google Takeout 的「我的活动 → Gemini Apps」，使用包含 `MyActivity.json` 或 `MyActivity.html` 的 ZIP，或直接选择这些文件 | 展示可识别的提示和实际包含在导出里的回复。按原有会话标识合并，没有标识的活动单独显示。 |
| Claude | 已下载的会话 ZIP 或其中的 `conversations.json` | 展示聊天正文和附件名称。若收到含下载链接的清单，请先在 Claude 的官方流程中取得最终对话 ZIP。 |
| DeepSeek | 官网「导出全部对话」下载的 ZIP、旧版 `conversations.json` 或 `converts.json`、新版 `chat_sessions` 里的会话 JSON | 展示提问、回复、附件名称和其他对话分支。 |
| Grok | 在 Grok 的「设置 → 数据控制」下载的账号数据 ZIP，或其中的 `prod-grok-backend.json` | 展示聊天正文、对话分支和附件名称或标识。 |

应用保存可识别的聊天文本和附件名称。图片、语音和其他附件原件、账户设置、内部模型消息及导出缺少的内容需要保留官方 ZIP 备查。应用根据文件内容识别对话结构。若 Gemini 单独的导出文件自动识别失败，可以在导入时手选 Gemini。不同区域或版本导出的活动格式可能不同，导入窗口会报告已处理和跳过的数量。

ZIP 大小上限为 8 GiB，每个对话文件不超过 256 MiB，每个 ZIP 读取的对话数据累计不超过 1 GiB。可将原导出中的分卷分别导入。重复导入相同对话会去重。有稳定会话编号时可合并更新。缺少编号时会按内容识别，修改后的备份可能作为新对话导入。

## 迁移到新 AI

1. 打开「记忆工作台」，选择对话范围，点击「生成记忆候选」。
2. 审阅从你发言中按本地规则提取的候选，将有用的条目加入记忆。你可以直接编辑或填写补充信息。
3. 下载迁移包，解压得到 `memory.md`、编号的聊天 Markdown 和索引。在提供记忆导入的目标 AI 中粘贴记忆文本，并按需要把分卷交给目标 AI 作为参考。聊天全文和记忆会在本机整理，应用没有绑定外部 AI 账号。

迁移包会遮盖常见格式的凭据。上传前请人工审阅，删除任何仍然存在的秘密和不希望迁移的内容。

Gemini 的合资格个人账号也可用官方渠道直接上传原始 ChatGPT 或 Claude ZIP。在 ChatGPT 里，上传文件可给新对话提供参考。在 Claude 里，可以通过记忆导入入口提交审阅后的记忆文本。

- ChatGPT [导出](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data) · [跨账号参考旧对话](https://help.openai.com/en/articles/9106926)
- Gemini [导出](https://support.google.com/gemini/answer/16920332) · [导入记忆和聊天](https://support.google.com/gemini/answer/16868299)
- Claude [导出](https://support.claude.com/en/articles/9450526-export-your-claude-data) · [导入记忆](https://support.claude.com/en/articles/12123587-import-and-export-your-memory-from-claude)

## 开发与打包

需要 Python 3.11 或更新版本，无需安装 Python 依赖。

```sh
python3 run.py --open
python3 -m unittest discover -s tests -v
```

Web 调试地址是 `http://127.0.0.1:8765`。可用 `--data-dir` 指定开发数据库目录，用 `--port 0` 请求临时端口。服务监听 IPv4 回环地址。远程登录开发主机时，可通过 SSH 把相同的本地端口转发到开发主机。

在 Windows x64 上可以本地构建单个 EXE。建议使用 Python 3.14.10 和独立的构建虚拟环境。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip --require-hashes --only-binary=:all: -r packaging/requirements-windows.txt
.venv/Scripts/python.exe packaging/build_windows.py
.venv/Scripts/python.exe packaging/check_windows.py dist/AI-Chat-Archive.exe
```

## GitHub Actions 自动发版

向 `main` 推送或提交 PR 时，`Windows CI and Release` 会在 Windows x64 运行器上执行测试、构建 EXE 并启动它检查本机页面和导出目录。构建结果可在对应运行的 **Artifacts** 中下载。

发布新版本时，可在打标签前提交版本说明。比如 `v0.2.0` 的说明写在仓库的 `release-notes/v0.2.0.md` 中，支持 GitHub Markdown。

```sh
git add release-notes/v0.2.0.md
git commit -m "Add v0.2.0 release notes"
git push origin main
git tag -a v0.2.0 -m "Release v0.2.0"
git push origin v0.2.0
```

标签构建通过后，GitHub Release 会将该 Markdown 用作说明，并挂载 `AI-Chat-Archive.exe`。省略说明文件时，GitHub 自动生成说明。已发布的说明可在 **Releases → Edit release** 中编辑。
