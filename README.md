# 对话档案

把不同 AI 平台的聊天备份放在一起，方便按关键词找回旧对话。找到后，可以把整段对话保存为 Markdown。

导入、搜索和导出都在本机完成，无需登录 AI 账号。

## 开始使用

1. 从 [GitHub Releases](https://github.com/Sandro-Z/AI-Chat-Archive/releases) 下载 Windows x64 版 `AI-Chat-Archive.exe`，双击运行。程序优先打开独立的 Edge 窗口，也可以用默认浏览器查看。
2. 点击「导入档案」，保留「自动识别」，选择一份或多份备份。ZIP 可以直接导入。
3. 在「全部对话」里搜索标题、正文或附件名。也可以先在左侧选一个平台，再搜索。

> `v0.2.0` 按文件名筛选 ZIP 里的内容。要导入 Google AI Studio 文件或自制的备份包，可在 [Windows 构建记录](https://github.com/Sandro-Z/AI-Chat-Archive/actions/workflows/windows-release.yml) 中打开 `main` 分支最近一次成功的构建，下载并解压 `windows-x64`。也可以[从源码运行](#从源码运行)。

## 导入备份

程序按内容识别对话。同一个 ZIP 里可以混放不同平台的文件，保留原来的目录和文件名即可。

| 来源 | 选择哪些文件 |
| --- | --- |
| [ChatGPT](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data) | 导出的 ZIP、`conversations.json`、编号分卷或 `chat.html`。Team 备份中同一对话有 JSON 和 Markdown 两份时，优先读 JSON，保留分支。 |
| [Gemini](https://support.google.com/gemini/answer/16920332) | Google Takeout 中「我的活动 → Gemini Apps」的 ZIP，或其中的 `MyActivity.json`、`MyActivity.html`。缺少会话标识的活动会单独显示。 |
| Google AI Studio | 把保存对话的文件夹压成 ZIP。没有扩展名的对话文件也能识别，导入后在「Gemini」里查看。 |
| [Claude](https://support.claude.com/en/articles/9450526-export-your-claude-data) | 会话 ZIP 或 `conversations.json`。如果拿到的是下载链接清单，先用它下载实际的会话文件。 |
| DeepSeek | 导出的 ZIP、旧版 `conversations.json` 或 `converts.json`，以及 `chat_sessions` 里的 JSON 文件。 |
| Grok | 账号数据 ZIP 或其中的 `prod-grok-backend.json`。 |

其他格式也可以导入，关键是能区分谁说了什么。HTML 需要有消息区块和发言人，JSON 或 JSONL 需要有角色和正文。Markdown 可以用 `# User` 和 `# Assistant` 作标题，纯文本可以按下面的格式分行。

```text
用户：上次说的配置文件叫什么？
助手：settings.toml
```

无法判断平台的对话会归到「其他」。如果确定整份备份来自同一个平台，可以在导入时手动选择来源。

<details>
<summary>重复导入、文件大小和附件</summary>

- 重复导入同一份备份会去重。有会话编号时，程序会按编号合并更新。缺少编号时，修改过的记录可能被识别为新对话。
- 单个 ZIP 最大 8 GiB，包内累计读取上限为 1 GiB，单个对话文件最大 256 MiB。大备份可以分批导入。
- 档案保存可识别的正文和附件名。要保留图片、语音等附件原件，请留好原始备份。

</details>

## 数据放在哪里

Windows 版默认把数据放在系统「文档」下的 `AI-Chat-Archive` 文件夹。如果系统把「文档」放在 OneDrive 里，档案也会跟着保存在那里。

- `archive.sqlite3` 保存导入的对话和编辑过的记忆。
- `Exports/` 存放通过「保存 Markdown」和「保存迁移包」导出的文件。

备份时先点左下角的「退出」，再复制整个文件夹。旧版用户首次启动时，如果新目录里还没有数据库，程序会尝试复制旧库。

## 导出对话和记忆

只需要一段对话时，在对话顶部点「保存 Markdown」即可。

要整理多段对话，打开「记忆工作台」，选择对话范围，点击「生成记忆候选」。程序按本地规则从你的发言中挑出偏好、背景和长期目标。可以逐条取舍，也可以直接编辑。

点击「保存迁移包」会得到一个 ZIP。解压后，`memory.md` 是编辑过的记忆，`history-0001.md` 等分卷收录所选范围的聊天正文，`manifest.jsonl` 是索引。

只想分享记忆时，单独取出 `memory.md` 即可。程序会遮盖部分常见凭据，分享前仍需检查文件内容。

各平台接收文件和记忆的方式不同，可参考 [ChatGPT](https://help.openai.com/en/articles/9106926)、[Gemini](https://support.google.com/gemini/answer/16868299) 和 [Claude](https://support.claude.com/en/articles/12123587-import-and-export-your-memory-from-claude) 的说明。

## 从源码运行

需要 Python 3.11 或更新版本。直接在仓库根目录运行，无需安装第三方 Python 包。

```sh
python run.py --open
```

默认在浏览器打开 `http://127.0.0.1:8765`，导出文件由浏览器下载。端口被占用时加 `--port 0`。用 `--data-dir` 可以指定独立的数据目录。

Linux 默认把数据放在 `~/.local/share/ai-chat-archive/`。如果设置了 `XDG_DATA_HOME`，则使用该目录下的 `ai-chat-archive/`。

<details>
<summary>测试、Windows 打包和发布</summary>

前端测试需要 Node.js。

```sh
python -m unittest discover -s tests -v
node --test tests/test_conversation_list.cjs tests/test_message_format.cjs
```

在 Windows x64 上用 PowerShell 打包。[构建工作流](.github/workflows/windows-release.yml) 使用 Python 3.14.10。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r packaging/requirements-windows.txt
.\.venv\Scripts\python.exe packaging/build_windows.py
.\.venv\Scripts\python.exe packaging/check_windows.py dist/AI-Chat-Archive.exe
```

推送到 `main` 或向它提交 PR 会触发测试和构建。推送形如 `v1.2.3` 的标签时，工作流会在检查通过后发布 EXE。发布说明可提前写在 `release-notes/v1.2.3.md`，省略时由 GitHub 生成。

</details>

## 许可证

[GNU GPL v3](LICENSE)
