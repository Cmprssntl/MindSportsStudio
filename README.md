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

项目按源码分发（只有守护进程可打包为可执行文件），分发根目录固定为以下结构，
所有路径统一由 `program/mindsports/paths.py` 解析，可用 `MINDSPORTS_ROOT` 整体移动：

```
MindSportsStudio/
├── program/                  # 程序文件（源码）
│   ├── mindsports/           # Python 源码：daemon / boot / backend / frontend
│   └── renderer/             # TypeScript 渲染层源码（Vite、public/pieces）
├── resources/                # 只读资源
│   ├── renderer/             # 渲染层构建产物（index.html、assets、pieces）
│   ├── chess/                # 棋类静态资源（图标等）
│   └── vendor/               # 内置第三方二进制与许可证
│       ├── chrome-headless-shell/<platform>/  # 随项目分发的发行版内核 + licenses/
│       └── stockfish/
├── lang/                     # 翻译 JSON（用户可直接查看/修改调试）
├── data/                     # 可写用户数据（便携默认）
│   ├── runtime/              # daemon.lock、*.json 状态、日志、chromium-profile
│   ├── engines/              # 用户下载/自定义引擎
│   ├── chess_profiles.json   # 生涯等级分/历史（运行后生成）
│   ├── chess_active_game.json # 未结束的生涯对局存档（运行后生成）
│   └── settings.json         # 应用设置（界面缩放、着子动画时长等，运行后生成）
├── bin/                      # 打包后的守护进程可执行文件（如 MindSportsStudioDaemon）
├── scripts/                  # 构建/安装脚本
├── tests/                    # 测试
├── run.sh                    # 启动入口
├── pyproject.toml
├── README.md
└── AGENTS.md
```

- **程序**只放 `program/`（源码）；**资源**只放 `resources/`（只读，构建/下载生成）；
  **数据**只放 `data/`（可写，可随时删除重置）；**翻译**只放 `lang/`。
- `data/` 默认是分发包内的便携目录；若分发目录不可写则回退到系统用户目录
  （Linux `~/.local/share/MindSportsStudio` / `~/.local/state/MindSportsStudio`）。
  `MINDSPORTS_DATA_DIR` / `MINDSPORTS_RUNTIME_DIR` 可显式覆盖。
- 守护进程源码仍在 `program/mindsports/daemon.py`；打包为可执行文件后放到
  `bin/MindSportsStudioDaemon`（Windows 为 `.exe`），`run.sh` 会优先执行它，
  否则回退到 `python3 -m mindsports`。守护进程通过 `MINDSPORTS_PYTHON`（或系统
  `python3`）拉起源码解释器，并自动设置 `MINDSPORTS_ROOT` 与 `PYTHONPATH=program`。
- 翻译文件位于 `lang/<BCP47>.json`，后端通过 `GET /lang/<文件名>` 暴露，方便在
  Chromium DevTools 中直接调试修改效果；详见 `lang/README.md`。

## 当前架构框架（已实现）

当前仓库已完成可运行的多进程架构骨架，并内置了 `demo` 框架演示与完整的
`chess`（国际象棋）游戏插件；`bridge` 作为规划条目出现在目录中，待后续迁入。

### 进程与模块

| 进程 / 层 | 入口 | 职责 |
| --- | --- | --- |
| 守护进程 | `python3 -m mindsports.daemon` | 单例锁（`flock` + PID 元数据 `daemon.lock`）、拉起并监督 boot、异常时终止整个进程组并弹窗、最后退出并写入锁状态 |
| boot 解释器 | `python3 -m mindsports.boot` | 依次拉起后端、Chromium 内核（默认使用内置无头内核）、Python 前端；通过 stdout JSON 事件向守护进程汇报；任一子进程异常退出时清理全部子进程 |
| 逻辑层 | `python3 -m mindsports.backend` | 纯标准库 HTTP 服务（127.0.0.1 随机端口）：`/api/health`、`/api/catalog`、`/api/games/<id>/sessions`、`/api/sessions/<id>/actions`、`/api/events`（SSE），并托管 `resources/renderer` 静态文件与 `lang/` 翻译目录 |
| 渲染层 | `program/renderer/`（TypeScript + Vite，无框架），构建产物在 `resources/renderer/` | 在 Chromium 中渲染国际象棋棋盘与交互界面，通过 HTTP + SSE 与逻辑层通信 |
| 用户层 | `python3 -m mindsports.frontend` | 通过 Chromium DevTools（CDP）连接渲染页并握手就绪；无头内核模式下打开 Tk 窗口显示实时 screencast（PNG 帧），转发鼠标/键盘输入到 Chromium；完整浏览器模式仅做生命周期监控 |

启动链：`daemon` → `boot` → `backend`（写入 `backend.json`）→ Chromium（`--remote-debugging-port=<port>`，写入 `chromium.json`）→ `frontend` 连接 CDP → `boot` 上报 `ready`。

### 内置无头 Chromium 内核

默认内核是随项目分发的 Linux x86_64 `chromium-headless-shell`，来源于 Debian 12
(bookworm) 官方安全仓库的发行版软件包 `chromium-headless-shell`
`156.0.8078.159-1~deb12u1`（资源文件与运行时库来自对应发行版包，详见下方再分发声明
与 `resources/vendor/chrome-headless-shell/README.md`）。文件版本记录在
`resources/vendor/chrome-headless-shell/VERSION` 与
`program/mindsports/browser.py` 的 `CHROME_HEADLESS_SHELL_VERSION`，已直接随项目提供，
运行前不再下载，也不需要系统安装 Chromium/Chrome 或显示器：

```bash
# 校验随项目分发的内核、许可证和元数据（不访问网络）
python3 scripts/verify_browser.py --check
```

- `resources/vendor/chrome-headless-shell/` 随项目分发（不再在启动时下载）；其中
  `linux64/` 同时包含内核所需资源文件和运行时共享库，由
  `browser.launch_chromium()` 通过 `LD_LIBRARY_PATH` 加载。
- 查找顺序：`MINDSPORTS_CHROMIUM` 显式路径 → 随项目分发的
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

- **Chromium 内核**：`resources/vendor/chrome-headless-shell/linux64/chromium-headless-shell`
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
  `resources/vendor/chrome-headless-shell/licenses/*.copyright`；完整来源 URL、版本表、
  许可证组合和包校验和见 `resources/vendor/chrome-headless-shell/README.md`。

运行时文件（`backend.json` / `chromium.json` / `boot.json` / `daemon.lock` / `*.log`）
默认位于 `<分发根>/data/runtime/`（分发目录不可写时回退到系统用户数据目录），可用
`MINDSPORTS_RUNTIME_DIR` 覆盖。

### 国际象棋插件（双模式 + Stockfish 19）

逻辑层插件位于 `program/mindsports/backend/chess/`，不依赖 Qt 或渲染层：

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
- **沙盒模式 (`sandbox`)**：自由选择白/黑双方（人类、内置引擎或自定义 UCI 引擎）、初始
  FEN、时间控制、每方棋力参数（目标等级分、Skill Level、深度、每步限时）。对局中可
  提示、可实时引擎分析、可在折叠侧栏“引擎棋力校对”面板快速调整引擎棋力；点击
  “开始下一局”会回到沙盒配置页并保留上次参数，可重新选择双方、棋力、时限与初始
  FEN 后再开始。沙盒对局**不保存**，退出或重启后不会恢复，重新进入即为新对局。
- **用户界面流程**：启动页（标题、国际象棋/桥牌入口、通用设置、退出）→ 选择页
  （生涯模式、自由模式、设置，以及可折叠/滚动的详细生涯数据）→ 模式配置页（选定
  模式后不再显示模式切换标签）→ 棋局页。选择页不提供“切换模式”；“切换模式”与
  “返回标题界面”位于棋局页顶部。棋局页专注棋盘，右侧为可折叠侧栏（对局信息、操作
  按钮：悔棋/请和/认输、沙盒提示/暂停/开始下一局、生涯结束后开始下一局、棋谱回放、
  仅沙盒的引擎分析与引擎棋力校对面板）。标题页“通用设置”包含界面大小缩放
  （80%–150%，默认 110%）；国际象棋“设置”页负责引擎管理、棋盘显示与着子动画时长
  （关闭 / 200 / 400 / 650 / 900 毫秒，默认 400 毫秒）。所有选项均通过页面内自绘
  下拉框立即生效，并经 `GET/POST /api/settings` 持久化到 `data/settings.json`。标题
  页不显示逻辑层连接状态提示；页面顶部/底部留白与标题页垂直居中随视口与缩放自适应。
  点击“退出”调用 `POST /api/app/exit`，前端检测到退出请求后正常关闭整个进程链。
- **引擎**：内置 Stockfish 19；也支持自定义 UCI 引擎。自定义引擎的参考等级分由用户填写；
  在国际象棋“设置”中可点击“对战校准并保存”：让候选引擎与已知棋力的 Stockfish
  （按当前估计值设置不同 UCI_Elo 基准，弱引擎则使用内置 Random/Greedy/Minimax 基准）
  进行多盘交替执子、不同开局的快棋，根据战绩用 Elo 最大似然估计计算并保存参考等级分。
  - 项目内置二进制位于 `resources/vendor/stockfish/stockfish`（随资源准备，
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

渲染层源码位于 `program/renderer/src/`：`main.ts`、`app.ts`（启动页/选择页/设置页/模式
配置页）、`api.ts`、`types.ts`、`format.ts`、`chess/gameView.ts`（棋局页与可折叠侧栏）、
`chess/board.ts`；构建输出到 `resources/renderer/`。棋盘使用
SVG 棋子（源码 `program/renderer/public/pieces/`，构建后复制到
`resources/renderer/pieces/`）和
`#f0d9b5`/`#b58863` 棋盘配色，支持着法滑行动画（含王车易位与升变，吃子时被吃棋子延迟淡出，
  连续着法依次播放）、合法着法提示、
将军/将死/和棋标记、提示与回放箭头、回放吃子标记、着法质量角标及引擎实时评估条。
着法质量阈值与 ChessDual 一致（`program/mindsports/backend/chess/annotate.py`），后台
Stockfish 实时分析位于 `program/mindsports/backend/chess/analysis.py`；可用
`MINDSPORTS_DISABLE_ANALYSIS=1` 关闭后台分析。

### 常用命令

```bash
# 构建渲染层到 resources/renderer/（需要 Node.js / npm）
./scripts/build_renderer.sh

# 启动完整应用（随项目分发的 Chromium 内核已就绪；渲染层缺失时会自动构建）
./run.sh

# 测试（无需显示器；测试启动代码会自动把 program/ 加入 sys.path 与 PYTHONPATH）
python3 -m unittest discover -s tests -v

# 直接调试单个进程
PYTHONPATH=program python3 -m mindsports.backend --runtime-dir data/runtime
```

可用子命令：`PYTHONPATH=program python3 -m mindsports [daemon|boot|backend|frontend] [参数]`
（`./run.sh` 会自动设置 `MINDSPORTS_ROOT` 与 `PYTHONPATH`）。

### 环境变量

- `MINDSPORTS_ROOT`：分发根目录（默认由源码位置自动推断，`run.sh` 会导出）
- `MINDSPORTS_DATA_DIR`：可写数据目录（默认 `<root>/data`，不可写回退系统目录）
- `MINDSPORTS_RUNTIME_DIR`：运行时目录（默认 `<data>/runtime`，含锁/JSON 状态/日志/Chromium profile）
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
