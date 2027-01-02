架构  
   
   
 用户层（py）  
py前端（参考/media/cmprssntl/Data/自写软件/python/ChemViz3D​）  
负责与用户交互，连接到渲染层  
   
渲染层（tpyescript）  
 chromium内核  
 负责渲染HTML，解释tpyescript  
   
逻辑层  
 py后端  
 负责游戏全部逻辑实现，引擎实现等  
   
   
启动流程  
 守护进程（检查单例锁，拉起py解释器）  
   
 py解释器（boot后端，拉起​chromium内核并建立连接​，检查状态，拉起前端​）  
chromium内核（加载HTML，解释tpyescrip生成画面）  
 py前端（连接到​chromium内核显示画面）  
 启动完成​​  
​  
守护进程  
退出时​写单例锁，最后退出  
任何一个进程异常退出，守护进程通知其他进程退出，并弹窗报告错误，写单例锁  
   

---

## 分发目录结构（规范）

所有路径统一由 `firmware/code/mindsports/paths.py`（`paths.py`）解析，可用
`MINDSPORTS_ROOT` 整体移动：

```
MindSportsStudio/
├── bin/                      # 守护进程入口可执行文件 + 状态文件（daemon.lock、firmware.hash、
│                             # modified、pending.json、partition.json、version.json、installer.lock）
├── lib/                      # 仅大型、基本不变的外部程序与许可证说明
│   ├── chrome-headless-shell/  # 元数据/licenses/（运行时二进制 linux64/、win64/ 由发布包提供，不入库）
│   ├── stockfish/            # 本地提供的 Stockfish 19（gitignore）
│   ├── python/               # 可选随附 Python 运行时/依赖（含 python-chess）
│   └── licenses/             # 许可证/来源说明（espeak-ng、lichess-sfx、python-chess）
├── firmware/                 # 单份固件载荷（仓库中）；运行时生成 firmware/A、firmware/B 两个槽
│   ├── code/                 # boot.py、main.py、tk.py 与 mindsports Python 包
│   └── resources/            # 构建产物 renderer/（index.html、assets、pieces）、chess/ 图标、
│       ├── audio/espeak-ng/  # 随固件分发的 eSpeak NG 语音引擎与 cmn 语音数据
│       └── audio/sfx/        # 随固件分发的 Lichess 棋盘音效（WAV）
├── data/                     # 可写用户数据（便携默认）
│   ├── lang/                 # 可编辑翻译 JSON（zh-Hans.json 等）
│   ├── engines/              # 用户下载/自定义引擎
│   ├── chess_profiles.json   # 生涯等级分/历史（运行后生成）
│   ├── chess_active_game.json # 未结束的生涯对局存档（运行后生成）
│   └── settings.json         # 应用设置（界面缩放、界面主题、动画时长、自动检查更新等）
├── tmp/                      # 临时目录
│   ├── runtime/              # 日志、backend.json、chromium.json、boot.json、daemon.json、
│   │                         # chromium-profile/、update-status.json、data.freeze、control/
│   └── ota/<txn>/            # OTA 下载、解压、事务备份与测试临时数据
├── renderer/                 # 渲染层 TypeScript + Vite 源码（开发用）
├── scripts/                  # 构建/校验/发布打包脚本
├── tests/                    # 测试
├── run.sh                    # 启动入口
├── pyproject.toml
├── README.md / LICENSE / AGENTS.md / DESIGN.md   # 自述、许可证与 UI 设计规范放在发行根目录
```

- `data/` 默认是分发包内的便携目录；若分发目录不可写则回退到系统用户目录。
  `MINDSPORTS_DATA_DIR` / `MINDSPORTS_TMP_DIR` / `MINDSPORTS_STATE_DIR` 等可覆盖。
- 守护进程入口优先使用 `bin/MindSportsStudioDaemon`（Windows 为 `.exe`），否则
  `run.sh` 回退到 `python3 -m mindsports`；`PYTHONPATH` 指向 `firmware/code`。
- 仓库只提交单份 `firmware/code` + `firmware/resources`；首次启动/打包时复制生成
  `firmware/A` 与 `firmware/B` 两个运行时固件槽（不入库）。
- 翻译文件位于 `data/lang/<BCP47>.json`，后端通过 `GET /lang/<文件名>` 暴露；
  JSON 中值为空字符串 `""` 的键表示该处不需要文本，渲染时保持空白；详见
  `data/lang/README.md`。
- UI 设计规范持久保存在仓库根目录 `DESIGN.md`，渲染层 token 与主题变量位于
  `renderer/src/style.css`；界面主题与缩放通过 `data/settings.json` 持久化。

## 当前架构框架（已实现）

项目已实现 A/B 固件分区、OTA 安装/校验/回滚与紧急同版本修复，并内置 `demo` 与完整的
`chess`（国际象棋）插件；`bridge` 为规划条目，待后续迁入。

### 进程与模块

| 进程 / 层 | 入口 | 职责 |
| --- | --- | --- |
| 守护进程 | `bin` 入口 / `mindsports.daemon` | 单例锁（`bin/daemon.lock`）；状态初始化（`bin/*.json`）；校验当前/待生效固件槽 hash 与测试；拉起并直接监督三层 PID；处理修改警告、紧急修复；提供 loopback HTTP 控制接口（`tmp/runtime/daemon.json`）与文件队列回退 |
| boot 解释器 | 活动槽 `code/boot.py` | 拉起逻辑层（`code/main.py`）、渲染层（Chromium）、用户层（`code/tk.py`），等待就绪并通过 stdout JSON 上报三个 PID 后退出 |
| 逻辑层 | `code/main.py` | 纯标准库 HTTP 服务（127.0.0.1 随机端口）：REST、SSE `/api/events`、设置、更新转发接口、静态托管 `firmware/<slot>/resources/renderer` 与 `data/lang` |
| 渲染层 | `renderer/`（TypeScript + Vite），构建产物在 `firmware/resources/renderer/` | 在无头 Chromium 中渲染界面，HTTP/SSE 连接逻辑层 |
| 用户层 | `code/tk.py` | 通过 CDP 连接渲染页并握手就绪；无头内核下打开 Tk 窗口显示 screencast 并转发鼠标/键盘输入 |

启动链：`daemon` → 校验槽状态 → `code/boot.py` → `backend` / `chromium` / `frontend` →
`boot` 上报 `ready` 与 PID 后退出 → `daemon` 监督三层并在退出时最后写锁。

### OTA / A/B 固件分区

- 固件槽：`firmware/A`、`firmware/B`，首次运行由仓库载荷初始化；`bin/partition.json`
  记录活动槽，`bin/firmware.hash` 记录当前分区树 hash，`bin/modified` 记录用户已确认的
  修改，`bin/pending.json` 记录待下次启动校验的更新，`bin/version.json` 缓存当前版本与
  GitHub 正式发行版列表。
- 版本格式：大版本 `v1.0`、`v1.1`…（全量包）；小版本 `v1.0+0.1`（隶属 `v1.0` 的增量包）。
  同大版本未修改只下增量链；分区已修改或跨大版本时下载所需大版本全量包 + 增量链，
  按版本升序在同一事务中合并。
- OTA 包：ZIP，包含 `manifest.json`、`firmware/`、`triggers/`、`tests/`。说明文件记录
  版本、类型、目标 hash、文件级 SHA-256、有序 operations（`merge`/`delete`/`move`/
  `overwrite`）、带条件触发器、每包独立 `restore` 脚本与测试列表；解压与路径操作拒绝
  路径穿越和越界符号链接。
- 安装：守护进程检查更新 → 下载到 `tmp/ota/<txn>/` → 以 `--install-ota` 启动独立安装器
  守护进程（`bin/installer.lock`）写入非活动槽并执行触发器 → 写 pending → 提示重启。
  安装前写入 `tmp/runtime/data.freeze`，安装期间及重启前后端拒绝普通用户数据写入。
- 启用/回滚：下次启动校验新槽 hash 并运行最终目标包测试（隔离临时数据目录）→ 通过后
  启动新槽；三层就绪后才克隆到旧槽、更新版本/hash、清除 modified/pending 并清理事务
  目录。校验/测试/首次启动失败则克隆旧槽回新槽、按包逆序执行 restore 脚本、清除 pending
  并从旧槽启动报告失败。找不到/无法加载 `boot.py` 等首次就绪前故障会提示按当前版本
  全量+增量链紧急修复。
- 更新界面：通用设置提供“检查更新/安装更新”和 `auto_check_update` 开关（默认关闭，
  开启后每次启动自动检查一次，有更新时提示）；手动检查始终反馈结果。
- 着子确认：默认走子后先进入待确认状态，棋钟继续计时；点击棋钟旁的“确认”才完成着子并停钟，点击“撤销”可撤回未确认着子且不计入悔棋。通讯棋没有棋钟但也有确认/撤销按钮。设置中可开启 `auto_confirm_move` 自动确认。
- 统一对局配置：生涯模式与自由模式使用同一套配置表单——最上方选择“本地对局 / Lichess 外部对弈（Token 未验证时禁用）”，下方依次为执棋、对手棋力、时间控制（通讯棋不限时 / 预设时间 / 自定义分钟与加秒），每个表单只有一个开始按钮。自由模式还提供可折叠的初始局面 FEN 高级选项。选择 Lichess 时：排位赛只匹配 Lichess 电脑（按等级分自动选级）；休闲赛可选择 Lichess 电脑（等级 1–8）或人类对手；自由模式（沙盒）的对手只能是人类，不允许机器与 Lichess 对战。与 Lichess 电脑对局时，选择通讯棋（不限时）会创建不设棋钟的 Lichess 不限时对局。人类对手可附着进行中的 Lichess 对局。
- Lichess 适配（可选）：在设置页填入并验证 Lichess API Token（保存在 `data/settings.json`，支持 Ctrl+V 粘贴）后，生涯模式（排位/休闲）与自由模式均可选择“本地对局”或“Lichess 外部对弈”。排位 Lichess 仅匹配 Lichess 电脑 AI，并按当前等级分自动选择 AI 等级（1–8 级参考评分约 960 / 1140 / 1360 / 1590 / 1800 / 2040 / 2360 / 2780），对局结果计入排位等级分与生涯统计；休闲 Lichess 可选择 Lichess 电脑（等级 1–8）或人类对手，结果与详细统计仍计入“最近对局”但不改变等级分；自由模式 Lichess 仅支持人类对手（进行中的对局），外部对局不计入生涯数据。与 Lichess 电脑对局支持限时时间控制与通讯棋不限时（限时发送棋钟参数，不限时省略棋钟参数）。棋盘通过 Board API 状态流同步对手走子并支持走子确认、认输与和棋请求。Lichess 谜题作为独立页面位于选择页“设置”之前：初始按钮为“获取谜题”，加载后变为“下一题”（不再提供每日谜题按钮）；完成后停留在当前谜题，不自动跳题，点击“下一题”才加载新题。难度可选预设（最容易/较容易/普通/较难/最难）、按账号等级推荐（使用账号 Lichess 谜题等级分）或自定义等级分（按账号谜题等级分换算为最接近的 Lichess 预设档位）。谜题解析优先采用 Lichess 返回的 `puzzle.fen`（以及 `lastMove`），PGN+`initialPly` 仅作回退，并校验首步解法合法，确保谜题可解。谜题提示分两步：先“提示”高亮应移动的棋子，再显示“查看解答”按钮给出解答着法与后续解法行。页面持久化统计谜题训练数据（写入 `data/chess_profiles.json`）：成功/失败着法总数、完成题数与平均难度、未查看答案的成功解答数与平均难度、没用提示/没有错着/完美解答数量与平均难度，以及使用提示次数、查看答案次数和未完成即跳过次数；统计面板显示在选择页生涯数据下方，并提供“重置谜题统计”按钮。“获取谜题/下一题”会把最近取过的谜题 id 通过 Lichess `POST /api/puzzle/batch/solve` 回放排除，避免反复抽到同一题；若选择器返回当前正在作答的同一题则保留进度不重置，已完成谜题在点击“下一题”前保持不变（若局面被重置回初始状态则自动解锁可继续作答）。Token 无效或未验证时外部对弈与谜题功能保持禁用。
- 棋盘与音效：棋盘只保留对局/谜题一致的基本提示——选中格、合法着法、最后一步与将军，支持着法动画与回放箭头；棋局与谜题棋盘可播放走子/吃子/将军/结束音效并进行中文着法播报（播报明确给出棋子的起点与终点，棋盘坐标按字母+中文数字朗读，避免 SAN/数字被错误读成英文），可在国际象棋“设置 → 棋盘显示”中分别关闭（`board_sound_enabled`、`move_announce_enabled`，默认开启）。为避免无头 Chromium 静音/无 Web Audio 与 SpeechSynthesis 导致无声，前端通过 `POST /api/audio/play` 交给逻辑层：逻辑层用随固件分发的 `firmware/resources/audio/espeak-ng` 合成中文语音，并用随固件分发的 `firmware/resources/audio/sfx` WAV 音效，经系统音频播放器（`pw-play` / `paplay` / `aplay` / `ffplay`）异步播放；对应许可证与来源说明保存在 `lib/licenses/`。
- 国际化与界面主题：界面文案集中在 `data/lang/*.json`：以 `zh-Hans.json` 为基准，并提供 16 种常见语言翻译（繁體中文、English、日本語、한국어、Français、Deutsch、Español、Português、Русский、Italiano、العربية、हिन्दी、ไทย、Tiếng Việt、Bahasa Indonesia、Türkçe）。渲染层内嵌简体中文作回退，启动时读取可编辑文件合并；切换语言后通过 `GET /lang/<locale>.json` 重新加载并即时刷新界面。后端经 `firmware/code/mindsports/i18n.py` 按 `settings.json` 的 `ui_language` 读取对应语言（缺失键回退简体中文）。空字符串键表示不需要文本并保持空白。通用设置提供语言选择（`ui_language`，默认 `zh-Hans`）与“跟随系统 / 浅色 / 深色”界面主题（`ui_theme`，默认跟随系统），样式遵循 `DESIGN.md` 的暖白画布、白色表面、浅蓝主填充、胶囊按钮与圆角卡片，并统一间距/字号/阴影 token；深色为同一层级的色调变量。
- 静默启动：引擎与辅助子进程统一经 `firmware/code/mindsports/proc.py` 的 `silent_subprocess_kwargs()` 创建，Windows 下不弹出黑色控制台窗口。

### 内置无头 Chromium 内核

默认内核是随发布包分发的 Linux x86_64 `chromium-headless-shell`，来源于 Debian 12
(bookworm) 官方安全仓库的发行版软件包 `chromium-headless-shell`
`156.0.8078.159-1~deb12u1`（资源文件与运行时库来自对应发行版包，详见下方再分发声明
与 `lib/chrome-headless-shell/README.md`）。文件版本记录在
`lib/chrome-headless-shell/VERSION` 与
`firmware/code/mindsports/browser.py` 的 `CHROME_HEADLESS_SHELL_VERSION`，运行前不再
下载，也不需要系统安装 Chromium/Chrome 或显示器。为避开 GitHub 单文件/仓库大小限制，
`lib/chrome-headless-shell/linux64/` 与 `win64/` 运行时二进制**不入 Git 历史**，仅保留
`README.md`、`VERSION` 与 `licenses/`；四个发布包（见“发布包构建”）已内置对应平台的
完整运行时。从 Git 克隆后要运行游戏或内核测试，请把发布包中的
`lib/chrome-headless-shell/linux64/` 放回同一路径（本地开发工作区通常已保留该目录）：

```bash
# 校验内核、许可证和元数据（不访问网络；缺少运行时目录时会报告缺失）
python3 scripts/verify_browser.py --check
```

- 发布包内的 `lib/chrome-headless-shell/linux64/` 同时包含内核所需资源文件和运行时
  共享库，由 `browser.launch_chromium()` 通过 `LD_LIBRARY_PATH` 加载。
- 查找顺序：`MINDSPORTS_CHROMIUM` 显式路径 → 随发布包分发的
  `chromium-headless-shell` → 系统 Chromium/Chrome。传入完整 Chromium 路径可切回
  有窗口模式（自动使用 `--app=<url>`；无头内核则使用位置参数 URL 并加
  `--hide-scrollbars`、`--no-sandbox` 等参数，避免 Ubuntu AppArmor 限制导致内核启动失败）。
- `chromium.json` 中的 `headless` 字段标识当前内核类型。
- 无头内核启动后，`mindsports.frontend` 会创建 Tk 窗口（标题 `MindSportsStudio`）：
  通过 `Page.startScreencast` 获取画面、`Emulation.setDeviceMetricsOverride`
  同步窗口尺寸，并通过 `Input.dispatchMouseEvent` / `Input.dispatchKeyEvent` /
  `Input.insertText` 转发交互。设置 `MINDSPORTS_NO_FRONTEND_WINDOW=1` 可关闭窗口，
  仅保留 CDP 监控（测试/无图形环境）。

### 第三方二进制与再分发声明

- **Chromium 内核**（随发布包分发，Git 仓库仅保留许可证/说明元数据）：
  `lib/chrome-headless-shell/linux64/chromium-headless-shell`
  以及 `headless_*.pak` 原样取自 Debian 12 (bookworm) 官方安全仓库软件包
  `chromium-headless-shell`，版本 `156.0.8078.159-1~deb12u1`（`amd64`）；
  `icudtl.dat`、`v8_context_snapshot.bin`、`snapshot_blob.bin`、`resources.pak`、
  `locales/en-US.pak` 等资源取自同版本 `chromium-common` 包。许可证组合为
  **BSD-3-Clause**（The Chromium Authors）及 Debian copyright 文件列出的第三方许可证
  （含 ungoogled 补丁与随包库许可证）；该版本是发行版独立构建的 Chromium，不受 Google
  Chrome 服务条款额外约束。
- **随附运行时共享库**：`libdav1d.so.6*` 来自 Debian `libdav1d6`
  `1.0.0-2+deb12u1`（BSD-2-Clause 等）；`libjpeg.so.62*` 来自 Debian
  `libjpeg62-turbo` `2.1.5-4`（IJG/BSD 风格 `BSD-BY-LC-NE` 等）；`libopenh264.so.7*`
  来自 Ubuntu 24.04 `libopenh264-7` `2.4.1+dfsg-1`（BSD-2-Clause 等）；
  `libharfbuzz-subset.so.0*` 来自 Ubuntu 24.04 `libharfbuzz-subset0`
  `8.3.0-2ubuntu0.1`（MIT 等）；`libminizip.so.1*` 来自 Ubuntu 24.04
  `libminizip1t64` `1:1.3.dfsg-3.1ubuntu2.3`（Zlib 等）。
- 各软件包原始版权/许可证文本保存在
  `lib/chrome-headless-shell/licenses/*.copyright`；完整来源 URL、版本表、
  许可证组合和包校验和见 `lib/chrome-headless-shell/README.md`。

运行时文件（`backend.json` / `chromium.json` / `boot.json` / `daemon.json` / `*.log` /
`chromium-profile/` 等）默认位于 `<分发根>/tmp/runtime/`，可用 `MINDSPORTS_RUNTIME_DIR`
覆盖；持久状态文件在 `<分发根>/bin/`。

### 国际象棋插件（双模式 + Stockfish 19）

逻辑层插件位于 `firmware/code/mindsports/backend/chess/`，不依赖 Qt 或渲染层：

- **生涯模式 (`career`)**：玩家与引擎对弈并统计等级分/胜负/连胜/历史记录（持久化在数据目录
  `chess_profiles.json`，默认 `<分发根>/data/`，不可写时回退到 `~/.local/share/MindSportsStudio/`，
  可用 `MINDSPORTS_DATA_DIR` 覆盖）。
  - **排位赛 (`ranked`)**：结果按 Elo（K=32）改变等级分；机器棋力由玩家等级分决定，
    映射到 Stockfish `UCI_Elo`（1320–3190）。
  - **休闲赛 (`casual`)**：不改变等级分；可自选机器棋力（`casual_rating`，默认按玩家
    等级分推荐）。
  - **详细生涯统计**：记录着子/吃子/被吃子（按兵、马、象、车、后、王细分）、过路兵、
    王翼/后翼易位、兵升变（按 Q/R/B/N 细分）、将军/被将军、悔棋、胜负和原因（白胜/黑胜、
    将死/认输/超时、逼和/请和/子力不足等）、着法评注统计、平均厘兵损失（每步着子后
    实际优势与最优解评估之差的平均值）、平均着子时间、
    平均棋局时长、双方思考总时长、半回合最长/最短时间、胜局最大劣势、败局最大优势、
    单步最大优势提升/劣势损失等；排位对局累计到生涯数据，休闲对局可在历史记录中查看。
  - 生涯模式对局进行中**禁用提示与引擎分析**（不显示评估条/评注）；对局结束后才开放
    “开始下一局”、对局分析、棋谱回放与评注，后台分析完成后会自动更新历史与生涯统计。
  - **对局持久化**：未结束的生涯对局自动保存到数据目录 `chess_active_game.json`，退出
    或重启后可在选择页点击“继续生涯对局”恢复（棋盘、棋谱、计时、悔棋次数等）；对局
    结束后自动清除存档。
- **沙盒模式 (`sandbox`)**：与生涯模式共用统一配置表单，选择执棋与对手棋力（人类、
  内置引擎或自定义 UCI 引擎，含目标等级分、Skill Level、深度、每步限时），可选时间
  控制与折叠的高级初始局面 FEN；选择 Lichess 时对手固定为人类（附着进行中的
  Lichess 对局，不允许机器与 Lichess 对战）。对局中可提示、可实时引擎分析、可在折叠侧栏“引擎棋力校对”面板快速调整引擎
  棋力；点击“开始下一局”会回到沙盒配置页并保留上次参数。沙盒对局**不保存**，退出或
  重启后不会恢复，重新进入即为新对局。
- **用户界面流程**：启动页（标题、国际象棋/桥牌入口、通用设置、退出）→ 选择页
  （生涯模式、自由模式、设置，以及可折叠/滚动的详细生涯数据与谜题统计；重置生涯
  数据与谜题统计均需再次点击确认）→ 模式配置页（选定
  模式后不再显示模式切换标签）→ 棋局页。选择页不提供“切换模式”；“切换模式”与
  “返回标题界面”位于棋局页顶部。棋局页专注棋盘，右侧为可折叠侧栏（对局信息、操作
  按钮：悔棋/请和/认输、沙盒提示/暂停/开始下一局、生涯结束后开始下一局、棋谱回放、
  仅沙盒的引擎分析与引擎棋力校对面板）。标题页“通用设置”包含界面大小缩放
  （80%–150%，默认 110%）、界面主题（跟随系统/浅色/深色）与界面语言（简体中文及 16 种常见语言）；国际象棋“设置”页负责引擎管理、棋盘显示、着子动画时长
  （关闭 / 200 / 400 / 650 / 900 毫秒，默认 400 毫秒）、棋盘音效与着法播报开关。所有选项均通过页面内自绘
  下拉框立即生效，并经 `GET/POST /api/settings` 持久化到 `data/settings.json`。标题
  页不显示逻辑层连接状态提示；页面顶部/底部留白与标题页垂直居中随视口与缩放自适应。
  点击“退出”调用 `POST /api/app/exit`，前端检测到退出请求后正常关闭整个进程链。
- **引擎**：内置 Stockfish 19 与 Minimax 固定棋力引擎（已移除旧的 Random/Greedy；
  旧配置中指向这些内置引擎的条目会在加载时自动移除）；也支持自定义 UCI 引擎。自定义引擎的参考等级分由用户填写；
  在国际象棋“设置”中可点击“对战校准并保存”：让候选引擎与已知棋力的 Stockfish
  （按当前估计值设置不同 UCI_Elo 基准，弱引擎则使用内置 Minimax 基准）
  进行多盘交替执子、不同开局的快棋，根据战绩用 Elo 最大似然估计计算并保存参考等级分。
  - 项目内置二进制位于 `lib/stockfish/stockfish`（随资源准备，
    已 `.gitignore`），查找顺序：该路径 → 用户数据目录 `data/engines/stockfish`
    → `PATH`；
    `MINDSPORTS_STOCKFISH` 也可显式指定。未找到时可在界面点击下载或调用
    `POST /api/games/chess/profiles {"op":"install_stockfish"}`。
  - 国际象棋规则依赖 `python-chess`（可选依赖 `chess`）。未安装时会尝试项目 `.venv`
    或兄弟项目 `chess/.venv` 中的 site-packages；也可运行
    `pip install -e ".[chess]"`。缺少依赖时目录中仍会以“规划中”显示国际象棋。

主要 API 扩展：

- `GET /api/games/chess/options`：引擎列表、生涯统计、历史、时间预设、默认值、Stockfish 状态。
- `POST /api/games/chess/sessions`：接受模式/生涯类型/执子/时间控制/沙盒双方与引擎参数等配置。
- `POST /api/games/chess/profiles`：`add_engine` / `update_engine` / `remove_engine` /
  `measure_engine` / `reset_career` / `install_stockfish` / `history`。
- 会话动作：`move`（`from`/`to`/`promotion` 或 UCI/SAN）、`undo`、`flip`、`pause`、`resume`、
  `resign`、`offer_draw`（请和：对手引擎评估不占优时接受为协议和棋）、`rematch`、`hint`、
  `analyse`、`pgn`、`clock_tick`、`set_strength` 等。`POST /api/app/exit` 请求正常退出应用。

渲染层源码位于 `renderer/src/`：`main.ts`、`app.ts`（启动页/选择页/设置页/模式
配置页）、`api.ts`、`types.ts`、`format.ts`、`i18n.ts`（翻译加载与 `t()`）、
`style.css`（主题与设计 token）、`chess/gameView.ts`（棋局页与可折叠侧栏）、
`chess/board.ts`、`audio.ts`；构建输出到 `firmware/resources/renderer/`。棋盘使用
SVG 棋子（源码 `renderer/public/pieces/`，构建后复制到
`firmware/resources/renderer/pieces/`）和
`#f0d9b5`/`#b58863` 棋盘配色，支持着法滑行动画（含王车易位与升变，吃子时被吃棋子延迟淡出，
  连续着法依次播放）、选中格/合法着法/最后一步高亮、
将军/将死/和棋标记、提示与回放箭头、回放吃子标记、着法质量角标、引擎实时评估条、棋局与谜题音效及着法语音播报。
着法质量阈值与 ChessDual 一致（`firmware/code/mindsports/backend/chess/annotate.py`），后台
Stockfish 实时分析位于 `firmware/code/mindsports/backend/chess/analysis.py`；可用
`MINDSPORTS_DISABLE_ANALYSIS=1` 关闭后台分析。

### 常用命令

```bash
# 构建渲染层到 firmware/resources/renderer/（需要 Node.js / npm）
./scripts/build_renderer.sh

# 启动完整应用（随项目分发的 Chromium 内核已就绪；渲染层缺失时会自动构建）
./run.sh

# 测试（无需显示器；测试启动代码会自动把 firmware/code 加入 sys.path 与 PYTHONPATH）
python3 -m unittest discover -s tests -v

# 直接调试单个进程
PYTHONPATH=firmware/code python3 -m mindsports.backend --runtime-dir /tmp/mss

# 构建四个发布包（输出到 dist/release/，同时生成 SHA256SUMS）
python3 scripts/package_release.py --targets all
```

#### 发布包构建（1.0.0）

`scripts/package_release.py` 一次生成并校验四个自包含版本，均随包携带 Python 3.12
解释器（含 Tk 与 `python-chess`）、对应平台的 Chromium headless shell、Stockfish 19、
eSpeak NG 语音引擎、全部语言文件与 A/B 固件槽：

| 产物 | 说明 |
| --- | --- |
| `MindSportsStudio-<版本>-windows-x64-setup.exe` | Windows 每用户安装包（NSIS，`%LOCALAPPDATA%\Programs\MindSportsStudio`，带开始菜单/桌面快捷方式与卸载器） |
| `MindSportsStudio-<版本>-windows-x64-portable.zip` | Windows 便携压缩包，解压后运行 `MindSportsStudio.exe`，数据保存在目录内 `data/` |
| `mindsportsstudio_<版本>_amd64.deb` | Debian/Ubuntu 安装包：程序安装到 `/opt/mindsportsstudio`，`/usr/bin/mindsportsstudio` 启动器首次运行时把固件与状态复制到 `~/.local/share/MindSportsStudio/runtime/`，并链接共享的 `lib/` |
| `MindSportsStudio-<版本>-linux-x64-portable.tar.xz` | Linux 便携归档，解压后运行 `./run.sh` 或 `./MindSportsStudio`，数据保存在目录内 `data/` |

构建前提：已执行 `./scripts/build_renderer.sh`，且本地具备
`lib/chrome-headless-shell/linux64/` 运行时（来自本地工作区或发布包解压）；Linux 上需要
`uv`（自动准备可重定位 Python 3.12 与 PyInstaller 构建守护进程）、`wine`（交叉构建
Windows 守护进程与 Python 运行时）、`7z`、`dpkg-deb`、`tar`/`xz`、`zip`；NSIS 在缺失
时会通过 `apt-get download nsis nsis-common` 解包到 `tmp/packaging/nsis/` 而不需要 root。
Windows 的 `win64` 运行时由构建脚本按固定版本自动下载并打入包中。可单独构建
`--targets windows-portable|windows-installer|deb|linux-portable`，`--skip-build` 复用
已暂存的目录。可通过 `MINDSPORTS_LINUX_PYTHON` 与 `MINDSPORTS_WIN_PYTHON_BUILD` 覆盖
内置的 Python 运行时来源。Windows 构建会把 eSpeak NG 的 MSI 资产整理为
`espeak-ng.exe` + `libespeak-ng.dll`（同时保留 `libespeak_ng.dll` 兼容名）并复用
`espeak-ng-data/` 语音数据。

可用子命令：`PYTHONPATH=firmware/code python3 -m mindsports [daemon|boot|backend|frontend] [参数]`
（`./run.sh` 会自动设置 `MINDSPORTS_ROOT` 与 `PYTHONPATH`）。OTA 安装器模式：
`PYTHONPATH=firmware/code python3 -m mindsports daemon --install-ota <txn_dir>`。

### 环境变量

- `MINDSPORTS_ROOT`：分发根目录（默认由源码位置自动推断，`run.sh` 会导出）
- `MINDSPORTS_DATA_DIR`：可写数据目录（默认 `<root>/data`，不可写回退系统目录）
- `MINDSPORTS_RUNTIME_DIR`：运行时目录（默认 `<root>/tmp/runtime`，含进程 JSON/日志/Chromium profile）
- `MINDSPORTS_TMP_DIR`：临时根目录（默认 `<root>/tmp`，OTA 事务在 `tmp/ota/`）
- `MINDSPORTS_STATE_DIR`：持久状态目录（默认 `<root>/bin`，含锁、hash、pending、版本信息）
- `MINDSPORTS_LANG_DIR`：翻译目录（默认 `<data>/lang`）
- `MINDSPORTS_GITHUB_API_URL` / `MINDSPORTS_GITHUB_REPO`：GitHub 发行版 API 地址/仓库（测试可用本地服务）
- `MINDSPORTS_PYTHON`：守护进程用于拉起源码解释器的 Python 路径（打包守护进程时使用）
- `MINDSPORTS_CHROMIUM`：显式指定 Chromium/Chrome 可执行文件（跳过内置无头内核；测试中用伪造实现替代）
- `MINDSPORTS_CHROMIUM_ARGS`：追加给 Chromium 的额外参数
- `MINDSPORTS_NO_POPUP=1`：禁用错误弹窗（测试/无界面环境），错误仍写入 stderr/日志
- `MINDSPORTS_NO_FRONTEND_WINDOW=1`：不创建前端 Tk 窗口（仍保持 CDP 连接监控）
- `MINDSPORTS_VERBOSE=1`：打开 HTTP 访问日志

### 下一步

- 将 `Bridge` 的规则与引擎层实现为 `mindsports.backend` 的游戏插件
  （实现 `Game` / `GameSession` 接口并在 `registry.py` 注册），不要依赖 UI。
- 用户层原生交互桥接（对话框、菜单、设置）与更多智力运动模块。
