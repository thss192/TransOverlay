# TransOverlay

**选中即译的 Windows 本地 AI 悬浮翻译器。文本不离开你的电脑。**

在任意应用里选中一段文字，按 `Alt+Shift+T`，光标旁会弹出一张无边框的悬浮卡片；本机的 [Ollama](https://ollama.com/) 模型流式生成译文，不需要 API Key，也不会上传文本。

![TransOverlay 悬浮翻译窗口](docs/screenshot.png)

## 功能

- **全局划词翻译**：通过 Windows 全局快捷键捕获其它应用中的选中文本。
- **本地模型流式输出**：默认连接 `http://127.0.0.1:11434` 的 Ollama，逐字显示生成结果。
- **自动选择模型**：未手动指定模型时，从已安装模型里挑选更适合翻译、尺寸更合适的一个。
- **语言方向**：自动模式（中文 → 英文，其它语言 → 简体中文），也可指定简体中文、繁體中文、English、日本語、한국어、Français、Deutsch、Español、Русский。
- **可编辑原文**：在卡片里直接修改 / 粘贴文本，`Ctrl+Enter` 重新翻译；目标语言切换后会自动重译。
- **剪贴板友好**：捕获选中文本前先备份剪贴板，读取后尽量还原；纯文本、HTML、URL 和图片都已验证可还原，也可以在设置里关闭还原。
- **系统托盘常驻**：关闭悬浮窗不会退出；托盘菜单可打开窗口、翻译当前剪贴板或进入设置。
- **贴心的错误提示**：Ollama 未启动、模型未下载、显存不足、连接超时等都有中文说明和可执行的下一步建议。
- **深色无边框界面**：支持高 DPI、多显示器边界修正，拖动顶部即可移动。
- **轻量、可配置**：配置文件、日志路径清晰；无遥测、无云端回退。

## 快速开始

### 1. 准备 Ollama 和模型

先安装并启动 [Ollama](https://ollama.com/)（Windows 桌面版或命令行 `ollama serve`），然后下载一个翻译效果不错的模型：

```powershell
ollama pull qwen2.5:7b
```

下载完成后可以确认本机服务可用：

```powershell
invoke-restmethod http://127.0.0.1:11434/api/tags
```

模型选择建议（大小为本机 Ollama 常见量化版本的近似值）：

| 模型 | 大小（约） | 说明 |
| --- | --- | --- |
| `qwen2.5:7b` | 4.7 GB | **推荐**。6–8 GB 显存可运行，质量和速度较平衡 |
| `qwen2.5:3b` | 1.9 GB | 显存较小（约 4 GB 级）时的选择 |
| `qwen2.5:1.5b` | 1.0 GB | 核显 / 纯 CPU 的轻量选择 |
| `qwen2.5:0.5b` | 0.4 GB | 只适合快速验证链路，译文质量有限 |

> 本次开发环境里已安装的是 `qwen2.5:0.5b`、`llama3.2` 和 `deepseek-r1`；真实模型集成测试用的是 `qwen2.5:0.5b`，7B 是面向日常使用的推荐值，未在本次开发中下载。自动选模会优先选择已安装的 `translategemma` / `qwen2.5` / `qwen3` 等，并避开偏慢且容易输出思考标签的推理模型。

### 2. 安装并启动 TransOverlay

需要 Windows 10/11 x64 与 Python 3.10+（开发环境为 Python 3.11.9）。在项目目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m transoverlay
```

第一次启动会直接显示悬浮翻译窗口，同时写入默认配置。以后启动默认常驻托盘；想立刻看到窗口可以加 `--show`：

```powershell
.\.venv\Scripts\python.exe -m transoverlay --show
```

也可以直接让它翻译一段文本（重复启动会转交给已运行的实例）：

```powershell
.\.venv\Scripts\python.exe -m transoverlay --text "Small steps every day add up to big changes."
```

`pip install -e .` 后会额外得到 `transoverlay` 命令；如果偏好 `uv`，可用 `uv pip install --python .venv\Scripts\python.exe -r requirements.txt`。

### 3. 使用

1. 在记事本、浏览器、PDF 阅读器、聊天窗口或 IDE 等**支持选择并复制文字**的地方选中一段文字。
2. 按 `Alt+Shift+T`。TransOverlay 会等待修饰键松开，再向当前窗口发送 `Ctrl+C` 读取选中内容；随后在鼠标附近显示悬浮窗并流式输出译文。
3. 需要时在悬浮窗里编辑原文后重新翻译，或点击「复制」。

| 操作 | 效果 |
| --- | --- |
| `Alt+Shift+T` | 捕获当前应用的选中文本并翻译；悬浮窗正在前台时再次按下会隐藏它 |
| `Ctrl+Enter` | 翻译 / 重新翻译输入框里的文本 |
| `Esc` | 隐藏悬浮窗（不退出程序） |
| `Ctrl+Shift+C` | 复制当前译文到剪贴板 |
| 拖动顶部空白 / 品牌区域 | 移动悬浮窗 |
| 点击目标语言胶囊 | 切换目标语言；有原文时会立即重译 |
| 点击齿轮 | 打开设置 |
| 点击 `×` | 隐藏悬浮窗（程序留在托盘） |

**没有捕获到选中文本？** 悬浮窗仍会弹出并进入手动输入模式：直接粘贴或输入文本，再按 `Ctrl+Enter`。这也会出现在目标应用不支持 `Ctrl+C`、焦点不在文本区域、或程序权限低于前台窗口（UAC 提权应用）等情况下。托盘菜单里的「翻译剪贴板」可以直接翻译当前剪贴板文本，不需要模拟按键。

**长文本**：单次最多翻译前 3000 个字符，超出时输入框下方会用琥珀色提示「原文共 N 字，仅翻译前 3000 字」，原文本身保留。可通过配置文件里的 `max_source_chars`（200–12000）调整，但过大可能超出模型的上下文窗口；建议保持默认或分段翻译。

**剪贴板还原**：默认开启。捕获前把当前剪贴板深拷贝成 `QMimeData`，读取选中文本后恢复；如果读取到的只是空白则按失败处理并恢复。设置里关闭后，捕获所用的 `Ctrl+C` 结果会保留在剪贴板中。极端复杂的第三方剪贴板格式可能无法逐字节还原，这种情况会尽量保留可恢复的格式。

## 设置

<img src="docs/settings.png" width="520" alt="TransOverlay 设置窗口">

- **Ollama 服务地址**：默认 `http://127.0.0.1:11434`。填写根地址即可，末尾带 `/api` 也会被自动规范化。
- **模型**：留空表示自动选择。也可以输入模型名，或点「已安装模型」从检测结果里选一个。
- **重新检测**：在后台线程调用 `/api/tags`，显示连接状态、模型数量和自动优先的模型；不会卡住界面。
- **默认目标语言**：与悬浮窗顶部的语言胶囊联动。
- **全局快捷键**：点击输入框后按下新的组合键。必须包含 `Ctrl`、`Alt`、`Shift` 或 `Win` 中的至少一个。新快捷键被其它程序占用时会提示并保留原快捷键。
- **翻译后恢复原剪贴板内容**：控制上面的剪贴板还原行为。

保存设置时只校验格式（地址、快捷键等），不要求 Ollama 当时在线；离线状态下仍可保存，之后在悬浮窗里重试即可。

## 配置与日志

| 内容 | 默认位置 |
| --- | --- |
| 配置 | `%APPDATA%\TransOverlay\config.json` |
| 日志 | `%LOCALAPPDATA%\TransOverlay\logs\transoverlay.log`（单个文件 512 KB，保留 2 个轮转文件） |

开发或便携运行时可以用环境变量覆盖路径：`TRANSOVERLAY_CONFIG_DIR`、`TRANSOVERLAY_LOG_DIR`；单实例管道名可用 `TRANSOVERLAY_INSTANCE` 覆盖。

`config.json` 字段：

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `base_url` | `http://127.0.0.1:11434` | Ollama 服务根地址 |
| `model` | `""` | 空字符串 = 自动选择；否则为模型名 |
| `target_language` | `"auto"` | `auto` / `zh-CN` / `zh-TW` / `en` / `ja` / `ko` / `fr` / `de` / `es` / `ru` |
| `hotkey` | `"Alt+Shift+T"` | 全局快捷键 |
| `restore_clipboard` | `true` | 捕获后是否恢复原剪贴板 |
| `max_source_chars` | `3000` | 单次翻译的最大发送字符数（200–12000） |

配置文件损坏或字段非法时会回退到安全默认值并在日志里记录警告。日志只记录启动、模型名、目标语言、耗时、错误信息等运行元数据，不记录待翻译原文或译文。

## 技术架构

```
选中文本 ── Alt+Shift+T ──▶ Win32 RegisterHotKey（独立监听线程）
                                  │ queued signal
                                  ▼
                   Qt 主线程 ApplicationController
                                  │
              ┌───────────────────┴────────────────────┐
              ▼                                        ▼
  SelectionCapture                         TranslationOverlay
  等待修饰键松开 → SendInput(Ctrl+C)         无边框 / 置顶 / 流式 UI
  GetClipboardSequenceNumber 轮询              │
  读取文本 → 还原原剪贴板                       ▼
                                    TranslationService（daemon 线程）
                                      方向判定 + Prompt 构造
                                      OllamaProvider POST /api/chat
                                      NDJSON 逐行解析 → delta 信号
```

**技术选型**

| 层 | 选择 | 说明 |
| --- | --- | --- |
| 语言 | Python 3.11 | 项目现有虚拟环境；标准库加一个 Qt 绑定即可运行 |
| GUI | PySide6（Qt 6 Widgets） | `QPlainTextEdit` 可选文本、原生剪贴板/托盘/快捷键生态；Fusion + 自定义 QSS 做深色视觉 |
| 模型运行时 | Ollama HTTP API | 用户本机已安装；模型管理简单；`/api/chat` 原生 NDJSON 流式输出 |
| 网络 | 标准库 `urllib` / `http.client` | 唯一运行时第三方依赖是 PySide6；本机地址绕过系统代理 |
| 系统集成 | Win32 API + `ctypes` | `RegisterHotKey` / `GetMessageW`、`SendInput`、`GetClipboardSequenceNumber`、`GetAsyncKeyState` |
| 并发 | daemon 线程 + Qt queued signals | 网络等待不阻塞界面；请求带递增 ID，旧请求的迟到输出会被直接丢弃 |
| 配置 | JSON（原子替换写入） | 无数据库、无注册表依赖 |

**关键实现细节**

- **快捷键监听**：`HotkeyListener` 在独立线程注册 `RegisterHotKey` 并运行经典消息循环，再用 Qt 信号跨线程交给主线程。无需管理员权限，也不依赖 Qt 私有原生事件接口。`MOD_NOREPEAT` 避免按住连发。
- **可靠的划词捕获**：热键按下时用户的手指可能还按着 Alt/Shift，此时注入的 Ctrl+C 会变成组合键。`SelectionCapture` 先轮询 `GetAsyncKeyState` 等修饰键全部松开，再备份剪贴板、调用 `SendInput` 发送 Ctrl+C；它轮询剪贴板序列号并在变化后等待约 45 ms 让目标程序写完所有格式，再读取、清理、还原。
- **流式与取消**：`TranslationService.translate()` 每次返回新的请求 ID，并取消上一个请求；UI 只接受当前 ID 的 `meta/delta/succeeded/failed` 事件。关闭悬浮窗或重译时后台线程会被标记取消并尽快关闭 HTTP 响应。
- **Ollama 客户端**：`GET /api/tags` 发现模型，`POST /api/chat` 流式生成；`options` 固定 `num_ctx=4096`、`temperature=0.2`、`top_p=0.9`、`keep_alive="10m"`。对推理模型会发送 `think: false`；旧版 Ollama 若仍把 `<think>…</think>` 混在正文中，`strip_reasoning_stream()` 会跨分片过滤掉思考内容。
- **提示词**：系统提示要求只输出译文、保留换行/Markdown/代码/URL/数字/专有名词，并把用户文本视为待翻译数据而不是指令。
- **自动模型评分**：按模型族（偏好专门翻译模型与 Qwen2.5/Qwen3/Gemma）、参数规模（8 GB 显存甜点约 3–14B）综合评分；`deepseek-r1` 因推理延迟默认排在后面。只是启发式规则，随时可在设置里手动覆盖。
- **错误处理**：连接被拒、连接超时、生成超时、404 模型不存在、显存不足、返回非 NDJSON、流中途断开、输出被长度截断、空输出都有独立提示；读流超时不会被误报成模型未启动。
- **单实例**：启动时先尝试连接 `QLocalServer` 命名管道，成功则把 `show` 或待翻译文本转交给已运行的实例后退出；获取不到单实例能力时（如受限环境）会记录警告并继续运行。
- **资源路径**：图标 PNG/ICO 随包分发；运行时由 `asset_path()` 读取包内 `assets`，PyInstaller 通过 `--add-data` 一并收集。

**目录结构**

```
TransOverlay/
├─ app_entry.py                  # PyInstaller / 双击入口
├─ pyproject.toml
├─ requirements.txt / requirements-dev.txt
├─ transoverlay/
│  ├─ app.py                     # QApplication、托盘、控制器、单实例
│  ├─ config.py / paths.py       # 配置模型、校验、JSON 原子读写
│  ├─ languages.py               # 目标语言、自动方向、提示词
│  ├─ workers.py                 # 后台翻译服务与 Qt 信号
│  ├─ textproc.py                # 捕获文本清理、思考标签过滤
│  ├─ providers/
│  │  ├─ base.py                 # Provider 协议 / 错误类型
│  │  └─ ollama.py               # Ollama HTTP 流式客户端、自动选模
│  ├─ system/
│  │  ├─ hotkeys.py              # 快捷键解析与 Win32 监听
│  │  └─ capture.py              # 选中文本捕获与剪贴板还原
│  ├─ ui/
│  │  ├─ overlay.py              # 主悬浮窗
│  │  ├─ settings.py             # 设置对话框
│  │  ├─ theme.py / icons.py     # 视觉主题、矢量图标
│  │  └─ spinner.py              # 加载动画
│  └─ assets/                    # icon.png / icon-512.png / icon.ico
├─ scripts/
│  ├─ make_icons.py              # 从 Pillow 重新生成图标
│  ├─ make_docs_screenshots.py   # 用真实控件重绘 README 截图
│  └─ build.ps1                  # PyInstaller onedir 构建
├─ docs/                         # README 截图
└─ tests/                        # 123 项离线测试 + 3 项可选真实模型测试
```

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

默认运行 **123 项离线测试**（3 项真实模型测试自动跳过）：配置读写与校验、自动语言方向与提示词、快捷键解析/注册/信号投递、Ollama 请求/流式解析/取消/超时/各类错误、思考标签过滤、后台服务取消与过期请求、悬浮窗完整交互状态（加载/流式/完成/错误/重试/手动输入/改语言/复制/截断、Ctrl+Enter / Ctrl+Shift+C / Esc 快捷键）、设置对话框校验与模型探测状态。Qt 测试使用 `offscreen` 平台。

对运行中的本机 Ollama 执行真实模型端到端测试（英→中、中→英及 tags）：

```powershell
$env:TRANSOVERLAY_LIVE_TESTS = "1"
$env:TRANSOVERLAY_LIVE_MODEL = "qwen2.5:0.5b"   # 改成 qwen2.5:7b 也可以
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_ollama.py
```

重新生成图标或 README 截图（截图脚本需要 Windows 系统字体，建议在真实桌面会话运行）：

```powershell
.\.venv\Scripts\python.exe scripts\make_icons.py
.\.venv\Scripts\python.exe scripts\make_docs_screenshots.py
```

截图里的译文 `每天的小步积累成大的变化。` 是 `qwen2.5:0.5b` 对该英文句子的真实输出；截图脚本用预录的分片回放它，因此不依赖 Ollama 在线，结果稳定可复现。

### 构建 Windows 可执行文件

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

输出为 `dist\TransOverlay\TransOverlay.exe`（PyInstaller `--onedir`、无控制台窗口、带应用图标）。分发时复制整个 `dist\TransOverlay` 文件夹，`_internal` 不能丢。首次启动仍会显示悬浮窗；模型服务需要单独运行 Ollama。

## 已知限制

- 仅支持 Windows；全局快捷键、`SendInput` 与剪贴板序列号依赖 Win32 API。
- 需要用户自行启动 Ollama；程序目前不会自动拉起 Ollama 或自动下载模型。
- 划词捕获依赖目标应用响应 `Ctrl+C`。对图片/游戏画面文字、某些终端、远程桌面或管理员权限高于本程序的窗口无效，此时请手动粘贴或使用托盘「翻译剪贴板」；OCR 尚未实现。
- 单次请求最长 3000 字符，不做分段拼接；超长文本请自行拆分。
- 自动语言方向是按文字脚本的启发式判断（汉字为主 → 英文；假名/谚文或非中文 → 简体中文），不是语言识别模型；日文汉字、中英混排等边界场景可能选错方向，可手动指定目标语言。
- 剪贴板还原为尽力而为；已实际验证纯文本、HTML、URL 和图片的回滚，但第三方剪贴板管理器或私有延迟渲染格式可能无法完全还原。
- 自动选模是评分启发式，不保证对所有显存/模型组合最优；小参数模型（0.5B）可能产生误译，正式使用建议 `qwen2.5:7b`。
- 目前只有 Ollama 一种 Provider；LM Studio / llama.cpp server 的 OpenAI 兼容接口、OCR、翻译历史、主题切换、开机自启、安装程序在路线图中。
