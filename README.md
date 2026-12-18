# TransOverlay

**Windows 透明悬浮窗屏幕翻译：把窗口盖在屏幕文字上，自动识别并原位显示本地模型译文。**

不需要选中文字、复制粘贴或按翻译按钮。悬浮窗主体完全透明，只保留一条可拖动的工具栏和译文块；窗口背面（屏幕上的原文）由本地 OCR 持续读取，变化后自动调用本机 [Ollama](https://ollama.com/) 翻译，并把中文译文原位覆盖在原文位置。

![TransOverlay 屏幕透明翻译窗口](docs/screenshot.png)

> 截图由真实控件渲染：背景是演示用英文文章，译文 `敏捷的棕色狐狸跳过了懒狗。` 等来自本地 `qwen2.5:0.5b` 的实际输出。

## 它是怎么工作的

1. 启动后会出现一个无边框、置顶的透明窗口。
2. 把窗口拖到任意屏幕文字上方，拖右下角调整范围。工具栏下方透明区域就是取词区。
3. 程序抓取该区域**背后的屏幕像素**，本地 OCR 识别文字并按段落聚合。
4. 第一段识别到文字后，自动调用本地 Ollama 逐段翻译；译文以自动适配字号的文字块覆盖在原文位置。
5. 每隔约 1 秒重新扫描。原文没变不会重复调用模型；某段变了只重译变化部分；全部完成后继续监测。

整个过程不需要划词快捷键、复制粘贴或点击「翻译」按钮；全局快捷键只用于显示/隐藏悬浮窗。

## 功能

- **透明常驻悬浮窗**：主体透明，只绘制工具栏、1px 取词边框、滚动中英文原文的占位轮廓和译文块；置顶显示。
- **屏幕级自动翻译**：自动截屏 → RapidOCR 文字识别 → 段落聚合 → Ollama 逐段流式翻译 → 原位绘制。
- **本地 OCR**：使用 `rapidocr_onnxruntime`（PP-OCR 中英文模型，CPU 本地推理，模型随 pip 包安装，无需联网或云端 OCR）。
- **不识别自己的译文**：通过 Win32 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` 把悬浮窗从屏幕捕获中排除，所以连续扫描不会把译文再喂给 OCR，也不会闪烁。旧版 Windows 不支持该 API 时自动退回“短暂隐藏画布后抓屏”的兼容路径。
- **增量翻译**：屏幕内容稳定时复用已有译文；新内容替换旧内容时，只有新出现的段落会发请求。同一段文字即使位置移动也会复用译文。
- **译文原位覆盖**：按 OCR 边界框把译文画回原段落位置，字号自动适配边界框，随模型输出流式刷新。未译完的段落先用蓝色虚线框提示；翻译完成后用深色底块覆盖原文，底色不透明度可在设置里调整。
- **自动重试**：Ollama 未启动、连接失败、模型缺失、OCR 失败都会在画布顶部和工具栏显示中文错误提示，并每 4 秒左右自动重试；服务恢复后无需手动操作。
- **语言方向**：默认自动（中文 → 英文，其他 → 简体中文），也可指定简体中文、繁體中文、English、日本語、한국어、Français、Deutsch、Español、Русский。切换目标语言会立刻重译当前识别结果。
- **工具栏**：拖动移动、语言切换、复制全部译文、暂停/继续扫描、设置、隐藏窗口、从右下角拖动调整大小。
- **自动选模与错误提示**：自动选择已安装的合适模型（优先 `translategemma` / `qwen2.5` / `qwen3` 等）；对推理模型的 `<think>` 思考标签进行过滤，不把思考过程显示出来。
- **记住窗口位置和大小**：保存在配置里，下次启动恢复；显示器变动时自动拉回可见范围。
- **系统托盘**：托盘点击可重新显示窗口；菜单可显示/隐藏窗口、进入设置或退出。
- **隐私**：截屏只发生在悬浮窗画布区域，图像只交给本机 OCR；翻译只请求设置里的本机 Ollama 地址；没有云端回退、没有遥测。原文和译文不写入日志、不做历史存档。

## 快速开始

### 1. 准备 Ollama 和模型

安装并启动 [Ollama](https://ollama.com/)（桌面版或终端 `ollama serve`），然后下载模型：

```powershell
ollama pull qwen2.5:7b
```

确认本机服务在线：

```powershell
invoke-restmethod http://127.0.0.1:11434/api/tags
```

模型建议：

| 模型 | 大小（约） | 说明 |
| --- | --- | --- |
| `qwen2.5:7b` | 4.7 GB | **推荐**。6–8 GB 显存可运行，质量和速度较平衡 |
| `qwen2.5:3b` | 1.9 GB | 显存较小的笔记本可选用 |
| `qwen2.5:1.5b` | 1.0 GB | 核显 / 纯 CPU 的轻量选择 |
| `qwen2.5:0.5b` | 0.4 GB | 仅适合快速验证，译文质量有限 |

> 本次开发环境的真实端到端验证使用已安装的 `qwen2.5:0.5b`；`qwen2.5:7b` 是日常使用推荐值，但本次没有下载 7B 进行实测。界面里的“本地模型”会显示实际使用的模型名。

### 2. 安装并启动 TransOverlay

需要 Windows 10/11 x64、Python 3.10+（开发环境 Python 3.11.9）。在项目目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m transoverlay
```

启动后悬浮窗会出现，默认位于当前屏幕右侧。也可以直接用本次打好的 0.2.0 便携包：[TransOverlay-0.2.0-win64.zip](dist/TransOverlay-0.2.0-win64.zip)（解压后运行其中的 `TransOverlay.exe`，约 137 MB），或直接运行 [TransOverlay.exe](dist/TransOverlay-0.2.0/TransOverlay.exe)。

若希望安装成命令，可执行 `pip install -e .`，之后多出 `transoverlay` 命令。`--show` 保留兼容（现在启动即显示窗口）。

RapidOCR 的模型和 onnxruntime 会在第一次扫描时初始化（通常 1–3 秒），期间工具栏显示「正在识别窗口背面的屏幕文字…」；初始化完成后每次扫描通常 1–5 秒，取决于悬浮窗大小和 CPU 速度。界面不会因此卡住，因为 OCR 与网络请求都在后台线程里。

## 使用说明

### 取词与翻译

1. **放好窗口**：拖动顶部深色工具栏移动整个悬浮窗；拖动右下角的斜线手柄调整大小。工具栏高度 36px，不参与取词；取词区是工具栏下方的透明画布。
2. **等待自动识别**：画布上先出现蓝色虚线框（已定位待翻译段落），随后出现逐渐增多的译文；完成后译文块变为深色底、白色字，原位置被译文覆盖。
3. **继续阅读**：保持窗口不动即可。滚动页面、切换图片或修改文档后，下一轮扫描会自动识别并更新变化的段落。
4. **暂时暂停**：工具栏的暂停按钮停止新的扫描（正在进行的翻译会完成）；再次点击继续扫描。窗口隐藏期间也会暂停扫描，重新显示后恢复。

### 工具栏按钮

| 控件 | 效果 |
| --- | --- |
| 左侧品牌区域 / 空白处 | 按住拖动窗口；点击窗口后按 `Esc` 隐藏 |
| 目标语言胶囊 | 选择翻译目标语言；切换后当前所有段落立即重译 |
| 复制图标 | 复制全部已完成的译文，段落之间空一行 |
| 暂停 / 继续图标 | 暂停或恢复自动屏幕扫描 |
| 滑块样式图标 | 打开设置 |
| `×` | 隐藏悬浮窗（程序留在托盘，停止扫描） |
| 右下角斜线手柄 | 拖动调整悬浮窗大小（记忆到配置） |

键盘快捷键（窗口激活时）：

| 快捷键 | 效果 |
| --- | --- |
| `Alt+Shift+T` | 全局：显示 / 隐藏悬浮窗 |
| `Esc` | 隐藏悬浮窗 |
| `Ctrl+Shift+C` | 复制全部已完成译文 |
| `Ctrl+R` | 忽略屏幕是否变化，强制重新识别/翻译当前区域 |

### 三个常用设置

<img src="docs/settings.png" width="520" alt="TransOverlay 设置窗口">

- **Ollama 服务地址 / 模型**：默认 `http://127.0.0.1:11434`，模型留空表示自动选择。点「已安装模型」直接选择，或点「重新检测」刷新列表。
- **默认目标语言**：与工具栏语言胶囊联动。
- **显示 / 隐藏悬浮窗快捷键**：仅控制窗口显隐，不参与取词。
- **译文底色不透明度**：默认 `100%`（完全盖住底层原文，最易读）。调低后会透出一点屏幕原文；`0%` 为完全透明，只留下译文文字，可能不易阅读。窗口不在文字块上的区域始终透明。

## 配置与日志

| 内容 | 默认位置 |
| --- | --- |
| 配置 | `%APPDATA%\TransOverlay\config.json` |
| 日志 | `%LOCALAPPDATA%\TransOverlay\logs\transoverlay.log`（单文件 512 KB，保留 2 个轮转） |

开发/便携运行可用环境变量覆盖：`TRANSOVERLAY_CONFIG_DIR`、`TRANSOVERLAY_LOG_DIR`、`TRANSOVERLAY_INSTANCE`。

`config.json` 字段：

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `base_url` | `http://127.0.0.1:11434` | Ollama 根地址（末尾 `/api` 会自动规范化） |
| `model` | `""` | 空 = 自动选择；否则为模型名 |
| `target_language` | `"auto"` | `auto` / `zh-CN` / `zh-TW` / `en` / `ja` / `ko` / `fr` / `de` / `es` / `ru` |
| `hotkey` | `"Alt+Shift+T"` | 显示/隐藏悬浮窗的全局快捷键 |
| `max_source_chars` | `3000` | 单个 OCR 段落送入模型的最大字符数 |
| `result_opacity` | `100` | 译文块的深色底不透明度（0–100） |
| `window_x` / `window_y` | `null` | 上次窗口左上角；`null` 时自动放在屏幕右侧 |
| `window_width` / `window_height` | `620` / `380` | 上次窗口大小（最小 360×220） |

配置文件损坏或字段非法会回退到默认值并写日志。旧版本配置里的 `restore_clipboard` 字段会被忽略，不影响启动。日志只记录启动、模型名、OCR/翻译耗时与错误信息，不记录屏幕原文和译文。

## 技术架构

```
屏幕上的其他窗口/网页/图片（悬浮窗背面）
             │  QScreen.grabWindow（本窗口通过 WDA_EXCLUDEFROMCAPTURE 排除）
             ▼
      屏幕区域 QImage（画布像素）
             │  daemon OCR 线程（RapidOCR + edge padding）
             ▼
      OCR 行 → 按几何聚合成段落 OcrBlock
             │  AutoTranslator：版本令牌 / 变化检测 / 复用 / 重试
             ▼
  TranslationService（逐段、可取消）→ Ollama /api/chat（NDJSON 流式）
             │  blocksChanged 快照
             ▼
  TranslationCanvas.paintEvent：原位绘制译文块 / 虚线加载框 / 错误条
```

**技术选型**

| 层 | 选择 | 说明 |
| --- | --- | --- |
| 语言 | Python 3.11 | 运行时依赖只有 PySide6 和 RapidOCR（含 NumPy/OpenCV/onnxruntime） |
| GUI | PySide6（Qt 6 Widgets） | 无边框透明顶层窗口、`QPainter` 自绘译文画布、跨线程信号、托盘 |
| OCR | RapidOCR（PP-OCR 中英文模型） | 完全本地 CPU 推理；通过 pip 安装，PyInstaller 打入发行包 |
| 翻译 | 本机 Ollama HTTP API | `GET /api/tags` 发现模型；`POST /api/chat` 流式返回 |
| 屏幕捕获 | `QScreen.grabWindow(0, x, y, w, h)` + WDA exclusion | 不把自己的译文识别进去；不支持 WDA 时短暂隐藏画布后抓屏 |
| 全局快捷键 | Win32 `RegisterHotKey` 独立消息线程 | 仅作窗口显示/隐藏 |
| 配置 | JSON 原子写入 | 无数据库、无账号、无云端 |

**实现细节**

- **OCR 稳定性**：送入 RapidOCR 前先将彩色图转成 BGR，再在四周复制 32 px 边缘做 padding。实测未 padding 的某个裁切比例会把一行英文识别成乱码，padding 后多次稳定识别；过大图像会先缩到 1400 px 宽。
- **段落聚合**：逐行扫描 OCR 结果，若某行与上方块垂直间距不超过行高的 0.8 倍、水平重叠不低于较短宽度的 35%，则并入该块；标题、双栏和段落间距会自然拆成不同块。归一化坐标并保留 6 位小数，避免浮点抖动触发无意义的重译。
- **增量循环**：`AutoTranslator` 用一个递增 token 丢弃过期的 OCR 结果；`_same_layout()` 比较文字和边界框；未变则只重新扫描。新布局按源文本精确复用已完成译文；只翻译新增/变化的块。翻译请求经 `TranslationService` 串行执行并通过请求 ID 丢弃迟到事件。
- **流式与取消**：每个请求带递增 ID；重译、切换语言、隐藏/设置变更均可取消进行中的请求。`strip_reasoning_stream()` 跨分片过滤 `<think>…</think>`。
- **WDA 排除**：窗口显示后调用 `SetWindowDisplayAffinity(hwnd, 0x11)`。本机真实桌面验证中，抓屏拿到了悬浮窗背后的测试页面像素，没有拿到任何悬浮窗像素；因此连续扫描不会自我强化。
- **重试**：翻译失败后保留错误提示约 4 秒再扫描重试；OCR/截图失败约 4.5 秒后重试。成功的结果会清除错误条。
- **窗口几何**：移动/缩放事件用 350 ms 防抖写回配置；设置打开前、隐藏和退出时立即 flush。

**目录结构**

```
TransOverlay/
├─ app_entry.py                     # PyInstaller 入口
├─ pyproject.toml / requirements*.txt
├─ transoverlay/
│  ├─ app.py                        # QApplication、托盘、控制器、单实例
│  ├─ config.py / paths.py          # 配置模型、校验、JSON 原子读写
│  ├─ languages.py                  # 目标语言、自动方向、提示词
│  ├─ ocr.py                        # RapidOCR 封装、padding、段落聚合
│  ├─ screen_translator.py          # AutoTranslator：自动扫描/增量/重试状态机
│  ├─ workers.py                    # 后台翻译服务与 Qt 信号
│  ├─ textproc.py                   # 思考标签流式过滤
│  ├─ providers/                    # Provider 协议、Ollama 流式客户端、自动选模
│  ├─ system/hotkeys.py             # 快捷键解析与 Win32 监听
│  ├─ ui/
│  │  ├─ overlay.py                 # 透明窗口、工具栏、译文画布、屏幕捕获
│  │  ├─ settings.py                # 设置对话框
│  │  ├─ theme.py / icons.py        # 视觉主题、矢量图标
│  │  └─ spinner.py                 # 加载动画
│  └─ assets/                       # icon.png / icon-512.png / icon.ico
├─ scripts/
│  ├─ make_icons.py                 # 重新生成图标
│  ├─ make_docs_screenshots.py      # 用真实控件重绘 README 截图
│  └─ build.ps1                     # PyInstaller onedir 构建
├─ docs/                            # README 截图
└─ tests/                           # 122 项离线测试 + 4 项可选真实环境测试
```

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

默认运行 **122 项离线测试**（4 项真实环境测试跳过）：配置、语言方向与提示词、快捷键、Ollama 流式解析/取消/错误、段落聚合算法、AutoTranslator 的 OCR→翻译完整状态机（画面不变不重译、变化段自动重译、暂停/隐藏/重试/切换目标语言）、悬浮窗控件状态和键盘快捷键等。Qt 测试使用 `offscreen` 平台。

真实 OCR 测试（RapidOCR 识别渲染的中英文图片）：

```powershell
$env:TRANSOVERLAY_LIVE_OCR = "1"
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_ocr.py
```

真实 Ollama 测试（AutoTranslator 取一个固定 OCR 行，请求运行中的本机模型）：

```powershell
$env:TRANSOVERLAY_LIVE_TESTS = "1"
$env:TRANSOVERLAY_LIVE_MODEL = "qwen2.5:0.5b"   # 也可以换成 qwen2.5:7b
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_ollama.py
```

同时开启两项时，全部 **126 项测试通过**。

重新生成图标或截图（截图脚本需要 Windows 系统字体）：

```powershell
.\.venv\Scripts\python.exe scripts\make_icons.py
.\.venv\Scripts\python.exe scripts\make_docs_screenshots.py
```

README 截图由 `make_docs_screenshots.py` 用真实悬浮窗/设置控件渲染：背景是一篇模拟网页文章，OCR 几何按文章文字位置生成，翻译分片取自 `qwen2.5:0.5b` 的真实输出。

### 构建 Windows 可执行文件

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

输出为 `dist\TransOverlay\TransOverlay.exe`（PyInstaller `--onedir`、无控制台窗口、带应用图标）。分发时复制整个 `dist\TransOverlay` 文件夹，`_internal` 不能丢。OCR 模型和 onnxruntime/OpenCV 原生库已经包含在包内；Ollama 模型服务仍需单独运行。

## 已知限制与路线图

- **OCR 不是 100% 准确**：小字号、特殊字体、压缩视频字幕、强背景图、倾斜或旋转文字可能误识别。RapidOCR 这一套模型对中文和英文效果最好，日文/韩文等来源语言的识别质量有限；目标语言列表支持它们，但 OCR 源文本可能不完整。
- **CPU OCR 有延迟**：本机实测暖机后一轮识别约 2 秒（900×380 px 区域），加上模型翻译，屏幕变化后通常需要数秒才更新。OCR 在后台线程，不会冻结界面；更快的 GPU OCR / 原生 Windows OCR 在路线图中。
- **自上而下的工具栏**会遮住窗口顶部 36px 的屏幕内容，这段不参与 OCR；把想要翻译的文字放在工具栏下方。
- **窗口会拦截鼠标事件**：盖在屏幕上的区域不能直接点击后面应用；可隐藏/移开窗口。鼠标穿透（click-through）模式尚未实现。
- **不保留历史**：只显示当前屏幕区域的结果，不落盘原文/译文。
- WDA 捕获排除需要 Windows 10 2004 及以上；较老系统会退回“抓屏前短暂清空画布”的兼容模式，可能出现轻微闪烁。
- 主要在高 DPI 单显示器环境验证；多显示器、横跨不同缩放比例屏幕的抓取坐标尚未完整验证。跨屏使用时请把窗口放在单个显示器内。
- 仅支持 Windows + Ollama；暂不支持 LM Studio / llama.cpp server 的 OpenAI 兼容接口、Linux/macOS。
