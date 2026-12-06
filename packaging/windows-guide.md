# 对话档案使用说明

双击 `AI-Chat-Archive.exe` 启动。应用会打开 Microsoft Edge 应用窗口，也可以使用系统默认浏览器查看本机页面。

## 导入聊天

点击「导入档案」，选择官方导出文件。导入结果会显示新增、更新和跳过数量。

- ChatGPT 和 Claude 优先选择会话 ZIP 或 `conversations.json`。
- Gemini 请在 Google Takeout 选择「我的活动 → Gemini Apps」，然后导入包含 `MyActivity` 文件的 ZIP。
- DeepSeek 可导入「导出全部对话」下载的 ZIP，也可选择旧版 `conversations.json` 或 `converts.json`、新版 `chat_sessions` 里的会话 JSON。
- Grok 可导入「设置 → 数据控制」下载的账号数据 ZIP，或其中的 `prod-grok-backend.json`。

## 保存与迁移

使用左侧的来源和搜索浏览对话。可在对话顶部保存 Markdown，或在「记忆工作台」生成候选、编辑记忆并保存迁移包。上传给新的 AI 前，请先审阅记忆和聊天分卷。

Windows「文档」中的 `AI-Chat-Archive` 文件夹保存使用说明和 `archive.sqlite3`。Markdown 和迁移 ZIP 保存在其中的 `Exports` 子文件夹。备份时，可先在应用左下角点击「退出」，再复制整个文件夹。若 Windows 将「文档」重定向到 OneDrive 或其他位置，应用会使用重定向后的目录。
