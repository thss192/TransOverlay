# TransOverlay 开发与架构说明

本文面向想读懂实现、复现实验或自行构建的读者。面向用户的下载、配置和操作说明请看 [README](../README.md)；改动历史请看 [更新记录](CHANGELOG.md)。

> 注意：下面保留了一些开发阶段的验证截图和记录，截图里的界面可能是旧版本。

## 行槽架构：逐行获取、整段翻译、分行放置

v0.4.0 把“翻译单位”和“排版单位”分开了（v0.4.1 修复了紧排行遮挡文字、实际论文中标题/作者没有居中的问题；v0.5.0 加入并行翻译与更自然的断行，见下文）：

```
OcrLine[]（每行文字 + 行矩形）
   → group_lines_into_blocks()   # 只负责语义聚合，保留 line_rects / line_texts
   → BlockState                 # 一个段落 = 一个翻译单元，一次模型请求
   → layout_translation_in_slots()
        ├─ 按原行槽宽度逐行填充译文
        ├─ 原字号放不下时整个单元统一缩小
        ├─ 译文较短时在原始行槽内均衡分配，尽量不留下空条
        └─ 仍放不下才在最后一行下方追加槽位，绝不丢字
   → RenderSlot[]（每行：rect、text、font_px、centered）
   → TranslationCanvas 逐槽绘制（每槽自己的不透明底 + 一行文字）
```

关键点：

- **获取是逐行的**：OCR 的 `OcrLine.rect` 经 `OcrBlock.line_rects` 和 `line_texts` 保存，逐行文字与矩形一一对应；不再只有段落外接矩形。
- **翻译是整段的**：`ScreenTranslator` 对每个段落只调用一次 `TranslationService.translate()`。一整段英文对应一次模型请求，模型仍能看到完整上下文。
- **放置是逐行的**：核心函数 `layout_translation_in_slots(translation, line_rects, ...)` 返回 `SlotLayout`；其中每条原文行对应一个 `RenderSlot`。每个槽的底框由**这一行自己的矩形**决定，不会合并成段落大框。
- **均衡分配**：如果整段译文比原文行数少、但原字号下可以装进所有原行槽，`_balanced_chunks` 会在保持原字号的前提下把译文均衡分到全部行槽里，避免末尾出现空白深色条。如果译文短到一槽就放下，则保留空槽的不透明底以遮住原文。均衡分配时会**优先在中英文标点后断行**（逗号、句号、分号等），减少把中文词语从中间切开的情况；找不到合适标点时才按字符边界断行。
- **字号**：参考字体在 100px 下的宽度对比 OCR 行框宽度，逐行估算后取段落中位数（经验校准 0.95；度量不可用时退回中位行高 ×0.88）；同一单元的槽共用字号，只有一整个单元放不下时才统一缩小。
- **居中**：判断依据是各行几何以及**正文栏的水平中心**（不是悬浮窗中心——悬浮窗通常比页面宽或没有对准页面中心）：先从多行正文的行范围得到栏中心；多行块若各行左边界不一致但中心一致，或块明显窄于正文栏且中心与栏中心一致，则居中；单行块中心与栏中心一致且不是贴着栏左边界时也居中。标题、作者、摘要标题居中，正文左对齐。

## 真实屏幕截图验收

下面这张图不是离屏渲染或合成图，而是点击「翻译」完成后用 `QScreen.grabWindow` 对真实桌面截的屏幕：测试窗口是 940×570 的仿论文页面（居中 1 行标题 + 5 行左对齐正文），使用真实 RapidOCR 和本机 Ollama `qwen2.5:0.5b`。

![行槽版式的真实屏幕截图](./slot-e2e.png)

验收结果：

- 标题、正文共 2 个翻译单元、只发 2 次模型请求；正文 5 行属于同一个翻译单元。
- 正文 5 行全部有自己的独立底框；5 个原始行槽都分到了译文，背景只覆盖各自行槽，不再有整段大背景。
- 标题保持居中，正文保持左对齐；字号由原文 26/21px 推算成 29/20px 左右。
- 截图里能看到悬浮窗本身（底框像素为 `#080c15`），说明普通截图软件可以捕获它。

这是基于像素的估算，不是从系统读取到真实字体元数据；如果原页面用了特殊字体、很宽的字符间距、右对齐排版，字号与起点只能近似匹配。

## 论文 / 整页密排文字

以单栏论文截图这类“大画布、密排衬线小字、居中标题/作者/摘要标题 + 长摘要段落”为例：

- 画布高度超过 800px 时，OCR 会自动把画面切成高度 380px、相互重叠 50px 的横向条带分别识别，再按位置合并、去重。这样能找回整页一次性识别时偶尔漏掉的密排小字行；代价是识别时间变长（1278×1159 的论文截图在本机约 25 秒）。普通大小的悬浮窗仍然单次识别。
- 段落按真实的垂直位置排序和聚合。修复了之前按“行高倍数”排序导致密排多行被错误拆成多段的问题：截图中 19 行摘要现在会作为一个完整段落送翻译。
- 标题、作者、Abstract 等居中块按行边界/中心识别为居中排版；摘要 19 行原文作为一个翻译单元一次翻译，结果再按 19 个行槽独立放置；译文较短时在 19 个行槽中均衡分配，不再生成一个覆盖整段的大框。
- 作者的上标、italic、公式符号与文字样式无法从 OCR 保留；OCR 文本可能出现上下标识别误差（例如作者名上标被识别成普通数字），译文排版仍按块内纯文本处理。

## 设置

<img src="./settings.png" width="520" alt="TransOverlay 设置窗口">

- **Ollama 服务地址 / 模型**：默认 `http://127.0.0.1:11434`，模型留空表示自动选择。点「已安装模型」直接选择，或点「重新检测」刷新列表。
- **默认目标语言**：与工具栏语言胶囊联动。
- **显示 / 隐藏悬浮窗快捷键**：只控制窗口显隐，不参与取词或翻译。
- **译文底色**：固定为不透明深色块，与译文绑定绘制，确保盖住原文并避免文字与背景错位。设置里不再提供半透明滑块。

修改模型/地址/目标语言后当前译文会被清空并提示点击「翻译」。修改快捷键或译文底色不会触发翻译。

## 配置与日志

| 内容 | 默认位置 |
| --- | --- |
| 配置 | `%APPDATA%\TransOverlay\config.json` |
| 日志 | `%LOCALAPPDATA%\TransOverlay\logs\transoverlay.log`（单文件 512 KB，保留 2 个轮转） |

开发/便携运行可用环境变量覆盖：`TRANSOVERLAY_CONFIG_DIR`、`TRANSOVERLAY_LOG_DIR`、`TRANSOVERLAY_INSTANCE`。

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `backend` | `ollama` | `ollama` = 本机 Ollama；`openai` = OpenAI 兼容远程 API |
| `base_url` | `http://127.0.0.1:11434` | Ollama 根地址（末尾 `/api` 自动规范化） |
| `model` | `""` | 空 = 自动选择；否则为模型名 |
| `remote_base_url` | `https://api.deepseek.com/v1` | 远程 API 根地址（OpenAI 兼容） |
| `remote_model` | `deepseek-chat` | 远程 API 模型名 |
| `target_language` | `"auto"` | `auto` / `zh-CN` / `zh-TW` / `en` / `ja` / `ko` / `fr` / `de` / `es` / `ru` |
| `hotkey` | `"Alt+Shift+T"` | 显示/隐藏悬浮窗的全局快捷键 |
| `max_source_chars` | `3000` | 单个 OCR 段落送入模型的最大字符数 |
| `window_x` / `window_y` | `null` | 上次窗口左上角；`null` 时自动放在屏幕右侧 |
| `window_width` / `window_height` | `620` / `380` | 上次窗口大小（最小 600×220） |

配置文件损坏或字段非法会回退默认值并写日志；旧版本配置里的 `restore_clipboard` 等字段会被忽略。日志只记录启动、模型名、OCR/翻译耗时与错误信息，不记录屏幕原文和译文。

## 技术架构

```
调用前：悬浮窗空闲，不抓屏、不识别、不请求模型

点击「翻译」 / Ctrl+Enter
        │
        ▼
ScreenTranslator.translate_now()
        │  抓屏一次：画布置空 60ms → QScreen.grabWindow（只读窗口背后的内容）
        ▼
QImage 屏幕区域 → daemon OCR 线程（RapidOCR + edge padding 32px）
        ▼
OCR 行 → group_lines_into_blocks（按间距/水平重叠聚合段落，保留 line_rects / line_texts）
        ▼
逐段 TranslationService.translate(..., replace_active=False) → Ollama /api/chat
        │  最多 3 个独立段落并行请求；每段一次请求，NDJSON 流式
        ▼
blocksChanged 快照 → TranslationCanvas.paintEvent
        │  estimate_font_px()：按文本宽度 + 参考字体度量估算原字号
        │  layout_translation_in_slots()：整段译文 → 逐行 RenderSlot[]
        │  每个 RenderSlot 独立画自己行槽的底框和一行译文
        ▼
完成：按钮恢复「翻译」，状态「已翻译 N 段 · 点击「翻译」可重新翻译」
```

**技术选型**

| 层 | 选择 | 说明 |
| --- | --- | --- |
| 语言 | Python 3.11 | 运行时依赖 PySide6 与 RapidOCR（含 NumPy/OpenCV/onnxruntime） |
| GUI | PySide6（Qt 6 Widgets） | 透明无边框窗口、`QPainter` 自绘译文画布、跨线程信号、托盘 |
| OCR | RapidOCR（PP-OCR 中英文模型） | 完全本地 CPU 推理，pip 安装，模型打入发行包 |
| 翻译 | 本机 Ollama HTTP API | `GET /api/tags` 发现模型；`POST /api/chat` 流式返回 |
| 屏幕捕获 | `QScreen.grabWindow(0, x, y, w, h)` + 抓屏前短暂置空画布 | 不识别自己的译文；不使用 WDA，悬浮窗可被截图/录屏软件正常捕获 |
| 全局快捷键 | Win32 `RegisterHotKey` 独立消息线程 | 仅控制显示/隐藏 |
| 配置 | JSON 原子写入 | 无数据库、无账号、无云端 |

**实现细节**

- **无定时器翻译**：`ScreenTranslator` 没有任何扫描/重试/防抖定时器。`translate_now()` 先清空旧块再抓屏；每个 OCR 任务带 token，点击/重置会丢弃过期回调；忙碌时忽略重复点击，不排队。
- **OCR 稳定性**：送入 RapidOCR 前转为 BGR，并在四周复制 32px 边缘做 padding；实测某个裁切比例下未 padding 会把一行英文识别成乱码，padding 后稳定。过宽的画布会先缩到 1400px 再识别。高画布按 380px 高、50px 重叠切条，裁到边界的残缺行丢弃，重叠条带的同一行保留置信度更高者。
- **段落聚合与行槽**：按真实 `y`（再按 `x`）排序；逐行扫描 OCR 结果：与上方块垂直间距不大于行高 0.8 倍、水平重叠不小于较短宽度的 35% 时并入该块；标题、双栏和不同段落自然分离。`OcrBlock.line_rects` 与 `line_texts` 逐行对应，供 `transoverlay/layout.py` 的 `layout_translation_in_slots()` 排版。归一化坐标保留 6 位小数。
- **行槽排版的边界**：`layout.py` 只做数据计算（`RenderSlot`、`SlotLayout`、`layout_translation_in_slots`、`centered_block_ids`、`estimate_font_px`），不触碰 QWidget；`TranslationCanvas` 只遍历 `RenderSlot` 绘制。`render_slots()` 可供测试直接断言行槽。
- **流式、并发与取消**：每个段落通过 `TranslationService` 独立请求并带递增请求 ID；`ScreenTranslator` 最多同时调度 3 段（`MAX_CONCURRENT_TRANSLATIONS`），任一段失败时取消其余在途请求、等待用户重试。进行中修改模型/地址/目标语言会取消全部请求并清空结果；`strip_reasoning_stream()` 跨分片过滤 `<think>…</think>`。`TranslationService.translate(..., replace_active=False)` 保留多路请求；默认 `replace_active=True` 仍会取消旧请求，供单请求调用方使用。
- **窗口与托盘**：悬浮窗使用普通顶层 `Window`（不是 `Qt.Tool`，因此出现在任务栏），带 `—` 最小化按钮；托盘图标仍通过 `QSystemTrayIcon` 创建并在事件循环启动后再次确认显示。Windows 11 可能把图标沿用默认放进 `^` 溢出区，界面无法强制固定；隐藏窗口时通过托盘消息提示用户从 `^` 找到并固定，同时最小化后也可以直接从任务栏恢复。
- **失败不自动重试**：任一段失败后停止队列并显示错误，等待用户点击「重试」；不会在后台循环请求 Ollama。
- **可见于截图工具的防自识别**：点击「翻译」时 `ScreenTranslator.translate_now()` 先清空旧块，随后抓屏函数把画布 `set_blinded(True)`、处理一次事件循环并等待 60ms，再 `grabWindow`，最后恢复画布。此时用户本来就在等待翻译，短暂置空无可见闪烁；OCR 不会读到自己，截图软件也不会再拍不到悬浮窗。
- **几何保存**：移动/缩放事件 350ms 防抖写回配置；打开设置前、隐藏和退出时立即 flush。

**目录结构**

```
TransOverlay/
├─ app_entry.py                     # PyInstaller 入口
├─ pyproject.toml / requirements*.txt
├─ transoverlay/
│  ├─ app.py                        # QApplication、托盘、控制器、单实例
│  ├─ config.py / paths.py          # 配置模型、校验、JSON 原子读写
│  ├─ languages.py                  # 目标语言、自动方向、提示词
│  ├─ ocr.py                        # RapidOCR 封装、padding、段落聚合、line_rects / line_texts
│  ├─ layout.py                     # 行槽排版：estimate_font_px、centered_block_ids、layout_translation_in_slots、RenderSlot
│  ├─ screen_translator.py          # ScreenTranslator：一次点击一次抓取/OCR/翻译
│  ├─ workers.py                    # 后台翻译服务与 Qt 信号
│  ├─ textproc.py                   # 思考标签流式过滤
│  ├─ providers/                    # Provider 协议、Ollama 流式客户端、自动选模
│  ├─ system/hotkeys.py             # 快捷键解析与 Win32 监听
│  ├─ ui/
│  │  ├─ overlay.py                 # 透明窗口、工具栏；TranslationCanvas 只逐 RenderSlot 绘制
│  │  ├─ text_translate.py          # 传统文本翻译窗口（输入、目标语言、流式译文、复制、切回截屏）
│  │  ├─ settings.py                # 设置对话框
│  │  ├─ theme.py / icons.py        # 视觉主题、矢量图标
│  │  └─ spinner.py                 # 忙碌状态动画
│  └─ assets/                       # icon.png / icon-512.png / icon.ico
├─ scripts/
│  ├─ make_icons.py                 # 重新生成图标
│  ├─ make_docs_screenshots.py      # 用真实控件重绘 README 截图
│  └─ build.ps1                     # PyInstaller onedir 构建
├─ docs/                            # README 截图
└─ tests/                           # 167 项离线测试 + 4 项可选真实环境测试
```

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

默认运行 **167 项离线测试**（4 项真实环境测试跳过）：配置、配置目录不可写时的可写目录回退、远程后端配置与 URL 规范化、DPAPI API 密钥存储、OpenAI 兼容远程 `/models` 与 SSE 流式响应/401 错误不泄露密钥、Ollama `/api/pull` 进度/错误/取消、安装向导的本地/远程面板与设置入口、语言方向与提示词（含中文术语约束）、快捷键、Ollama 流式解析/取消/错误、段落聚合与圆点/编号/缩进/句末标点边界、同排引用碎片归并、无空格编号目录项拆分、短编号标题与后续段落分离、`line_rects/line_texts`、字号估算、行槽拆分/整段文本不丢字、逐槽宽度适配、统一缩放、标点优先断行、居中/左对齐判别、高画布切条覆盖、OCR 可疑空档检测（忽略短标题和完整句后的段落间距，覆盖高 DPI 密排小空档）、纯数字/标点块不发送模型、模型输出失控保护、并发多请求与故障取消、取消忙碌翻译并清空在途块、× 退出请求、居中两行作者块按行翻译、最小化/恢复与任务栏窗口类型、译文/原文显示切换不重发请求、传统文本窗口的输入/空输入/错误/复制/返回信号、控制器在两种模式间切换、手动翻译状态机（空闲不自动翻译、点击只翻译一次、忙碌忽略重复点击、失败后不自动重试、目标语言切换清空结果、设置重置、按钮/快捷键/复制/几何持久化）。

真实 OCR 测试（RapidOCR 识别渲染的中英文图片）：

```powershell
$env:TRANSOVERLAY_LIVE_OCR = "1"
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_ocr.py
```

真实 Ollama 测试（ScreenTranslator 单次点击流程，请求运行中的本机模型）：

```powershell
$env:TRANSOVERLAY_LIVE_TESTS = "1"
$env:TRANSOVERLAY_LIVE_MODEL = "qwen2.5:0.5b"   # 也可以换成 qwen2.5:7b
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_ollama.py
```

同时开启两项时，全部 **171 项测试通过**。

重新生成图标或截图（截图脚本需要 Windows 系统字体）：

```powershell
.\.venv\Scripts\python.exe scripts\make_icons.py
.\.venv\Scripts\python.exe scripts\make_docs_screenshots.py
```

README 截图由 `make_docs_screenshots.py` 用真实悬浮窗/设置控件渲染：背景是模拟网页文章，OCR 几何按文章文字位置生成，翻译分片取自 `qwen2.5:0.5b` 的真实输出。

### 构建 Windows 可执行文件

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

输出为 `dist\TransOverlay\TransOverlay.exe`（PyInstaller `--onedir`、无控制台窗口、带应用图标）。分发时复制整个 `dist\TransOverlay` 文件夹，`_internal` 不能丢。OCR 模型和 onnxruntime/OpenCV 原生库已包含在包内（约 340 MB，压缩后约 137 MB）；Ollama 模型服务仍需单独运行。

## 已知限制与路线图

- **字号/位置是几何估算**：无法读取原字体名称、字重和 CSS 样式；采用“OCR 文字内容 × 参考字体宽度”的分辨方式，同字号通常可精确到 1–2px（本机实测原字号 30/25/25 的英文分别估成 31/24/24）。特殊字体、字间距、右对齐、旋转文字可能不精确；超长译文会缩小字号。居中识别是几何启发式，不保证所有版式正确。
- **行槽放置不等于逐句对齐**：整段译文会依次填进各原始行槽（必要时均衡分配、统一缩小或在下方向外扩槽），并优先在中文标点后断行；但模型返回的句子边界不一定落在原文行边界上，没有标点的长短语仍可能在词语中间换行。它保证的是每行独立底框、位置与字号接近原文、文本不丢字，而不是逐句/逐词对应。
- **空槽策略**：如果译文短到即使均衡分配也无法填满所有原行槽（例如 19 行原文只译出十几个字），剩余原行槽仍会用不透明空底盖住原文，避免英文从译文里露出来；这些槽会是空的深色条。
- **OCR 不是 100% 准确**：小字号、特殊字体、压缩视频字幕、强背景图、倾斜或旋转文字可能误识别。RapidOCR 这套模型对中文和英文最好，日文/韩文等来源语言识别质量有限；目标语言虽然列出它们，但 OCR 源文本可能不完整。
- **CPU OCR 有延迟**：暖机后一轮识别约 2 秒（900×380 px 区域）；整页密排论文（1278×1159）切条后约 25 秒，再加模型翻译时间。OCR 在后台线程不冻结界面。没有自动重试或后台轮询——屏幕变了需要再次点击「翻译」。
- **工具栏**会遮住窗口顶部 36px 的屏幕内容，这段不参与 OCR；把要翻译的文字放在工具栏下方。
- **窗口会拦截鼠标事件**：盖在屏幕上的区域不能直接点击后面应用；需要操作底层应用时请隐藏或移开窗口。鼠标穿透尚未实现。
- **不保留历史**：只显示当前一次翻译的结果，不落盘原文/译文。
- 译文底色固定不透明，没有半透明选项；要看原文可先隐藏窗口。悬浮窗对截图软件/录屏可见，抓到的是屏幕上的窗口本身（不是系统“内部截图”）。
- 主要在高 DPI 单显示器环境验证；多显示器、跨不同缩放比例屏幕的抓取坐标尚未完整验证，跨屏使用时请把窗口放在单个显示器内。
- 仅支持 Windows + Ollama；LM Studio / llama.cpp server 的 OpenAI 兼容接口、Linux/macOS 尚未支持。
