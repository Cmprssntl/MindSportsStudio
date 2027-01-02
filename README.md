# MindSportsStudio

<p align="center">
  <strong>一个面向多种思维竞技项目的可扩展桌面平台</strong><br />
  将棋类对局、引擎、训练与统一的桌面运行框架整合在一起。
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/version-1.0.0-3978c6">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12%2B-3776ab">
  <img alt="Renderer" src="https://img.shields.io/badge/renderer-TypeScript%20%2B%20Vite-3178c6">
  <img alt="License" src="https://img.shields.io/badge/license-GPL--3.0-blue">
</p>

MindSportsStudio 致力于打造一个可持续扩展的思维竞技桌面环境。平台负责窗口、进程、渲染、数据与更新，各种棋类或其他思维竞技项目以插件形式接入。

**v1.0.0 已建立可运行的平台框架，并提供完整的国际象棋体验。** 当前集成了 `demo` 与 `chess` 插件；Bridge 等其他项目尚未迁移到新插件架构。

查看 [v1.0 发行说明](RELEASE_NOTES_v1.0.md)，或前往 [GitHub Releases](https://github.com/Cmprssntl/MindSportsStudio/releases) 获取已发布版本。

## 目录

- [项目亮点](#项目亮点)
- [当前功能](#当前功能)
- [运行架构](#运行架构)
- [下载与安装](#下载与安装)
- [从源码运行](#从源码运行)
- [测试与打包](#测试与打包)
- [项目结构](#项目结构)
- [版本与 OTA 更新](#版本与-ota-更新)
- [技术栈](#技术栈)
- [路线图与限制](#路线图与限制)
- [许可证](#许可证)

## 项目亮点

- **统一的桌面框架**：守护进程、逻辑层、渲染层与用户层分工明确，游戏逻辑不依赖具体 UI。
- **插件式游戏架构**：通过统一的游戏与对局协议注册游戏，为后续接入更多思维竞技项目提供基础。
- **完整的国际象棋流程**：生涯排位、休闲对局、沙盒、引擎管理、棋局分析与可选的 Lichess 集成。
- **本地优先**：对局状态、设置、历史与训练统计保存在本地数据目录；在线功能按需启用。
- **A/B 固件与 OTA**：在非活动槽安装更新，校验后切换；首次启动失败时可回滚。
- **多平台发行**：提供 Windows x64 与 Linux x86_64 的安装包和便携发行包。

## 当前功能

### 平台框架

- 守护进程负责单例锁、固件状态校验、启动、关闭、子进程监督与故障处理。
- Python 逻辑层通过本机 REST API 与 SSE 提供游戏、设置、事件和更新接口。
- TypeScript 渲染层运行于 Chromium headless shell。
- Tk 用户层通过 Chrome DevTools Protocol（CDP）显示渲染画面并转发鼠标、键盘输入。
- 游戏逻辑与渲染界面分离，便于后续迁移和增加游戏插件。

### 国际象棋

| 模式 / 功能 | 说明 |
| --- | --- |
| 生涯排位 | 与引擎对局，按 Elo 规则更新等级分并累计生涯数据 |
| 生涯休闲 | 可选择引擎棋力；记录历史与统计，但不改变排位等级分 |
| 沙盒 | 自由设置对局参数与初始局面，适合练习和实验 |
| UCI 引擎 | 支持 Stockfish 19 与自定义 UCI 引擎 |
| 引擎校准 | 通过与已知棋力锚点对局估算引擎等级分 |
| 棋局分析 | 可选的后台 Stockfish 分析、着法质量标注与 ACPL 统计 |
| 对局记录 | 保存生涯资料、等级分、棋局历史及详细统计；未完成的生涯对局可恢复 |
| 着法确认 | 支持先预览再确认或取消；可在设置中切换自动确认 |
| Lichess | 可选的外部对弈与谜题功能，需先配置并验证 API Token |
| 棋盘体验 | 着法动画、合法着法提示、棋局回放、音效与中文着法播报 |

**Lichess 模式说明**

- 排位模式使用 Lichess AI，并根据玩家等级分自动选择 AI 等级。
- 休闲模式可选择 Lichess AI 或人类对手。
- 沙盒外部对弈支持人类对手。
- 谜题页面提供难度选择、分步提示、查看解答和本地训练统计。
- 未验证 Token 时，外部对弈与谜题入口保持禁用。

### 本地化与界面

- 提供简体中文及 16 种其他语言目录，共 17 种语言。
- 支持跟随系统、浅色与深色主题。
- 支持界面缩放、棋盘动画时长、音效与语音播报设置。
- 语言文件位于 `data/lang/`，可以按项目约定编辑。

### A/B 固件与 OTA

MindSportsStudio 在仓库中维护一份固件载荷，运行时初始化为 A/B 两个固件槽。更新先安装到非活动槽，不直接覆盖正在运行的固件。

- 从 GitHub 获取正式发行版信息；草稿与预发行版本不参与常规更新检查。
- 支持完整包与增量包，并按版本顺序组合更新链。
- 下载包、文件清单与固件树均使用 SHA-256 校验。
- 安装过程支持有序文件操作、条件触发器、隔离测试与每包独立的还原脚本。
- 重启时验证待启用分区；新版本完成逻辑、渲染和用户三层就绪后才确认更新成功。
- 校验、测试或首次启动失败时回滚到旧槽。
- 支持同版本紧急修复。自动检查更新默认关闭；开启后每次应用启动时检查一次，但不会自动下载或安装。

## 运行架构

应用采用三层运行结构，由守护进程统一管理生命周期：

```mermaid
flowchart TD
    U[用户] --> D[守护进程 daemon]
    D --> B[boot.py 启动协调]
    B --> L[逻辑层 Python]
    B --> R[渲染层 Chromium]
    B --> F[用户层 Tk]
    D -. 监督进程与故障处理 .-> L
    D -. 监督进程与故障处理 .-> R
    D -. 监督进程与故障处理 .-> F
    L <-->|REST / SSE| R
    F <-->|CDP 画面与输入| R
```

- **守护进程**：管理单例锁、分区状态、OTA、启动协调与三个运行层的生命周期。
- **逻辑层**：运行游戏规则、引擎适配、存档和本机 HTTP API。
- **渲染层**：使用 HTML、CSS 与 TypeScript 绘制界面。
- **用户层**：通过 Tk 窗口展示 Chromium screencast，并把键鼠事件转发给页面。

## 下载与安装

v1.0.0 的发行包可从 [GitHub Releases](https://github.com/Cmprssntl/MindSportsStudio/releases) 获取。当前发行打包脚本提供以下目标：

| 平台 | 发行格式 | 说明 |
| --- | --- | --- |
| Windows x64 | NSIS 安装程序（`.exe`） | 当前用户安装 |
| Windows x64 | 便携 ZIP | 解压后运行 |
| Debian / Ubuntu x86_64 | `.deb` | Debian 软件包 |
| Linux x86_64 | `.tar.xz` | 便携式压缩包 |

发行包包含 Python 运行时及所需依赖、Chromium headless shell、Stockfish 19、eSpeak NG 与应用资源。请以 Releases 页面列出的实际资产为准。

## 从源码运行

### 环境要求

- Python 3.12 或更高版本。
- Node.js 与 npm，用于构建 TypeScript 渲染层。
- 国际象棋插件需要 `python-chess`；源码开发可通过项目可选依赖安装。
- 需要可用的 Chromium / Chromium headless shell。大型浏览器运行时不提交在 Git 历史中；源码工作区可使用系统浏览器、设置 `MINDSPORTS_CHROMIUM`，或从发行包补齐对应运行时。
- 如需使用本地引擎，请在设置中配置可用的 UCI 引擎。发行包包含 Stockfish 19。

### 获取代码并启动

```bash
git clone https://github.com/Cmprssntl/MindSportsStudio.git
cd MindSportsStudio

python3.12 -m venv .venv
source .venv/bin/activate

# 安装项目与国际象棋插件依赖
python -m pip install -e ".[chess]"

# 构建渲染层；若构建产物缺失，run.sh 也会尝试自动构建
./scripts/build_renderer.sh

# 启动应用
./run.sh
```

如需指定浏览器可执行文件：

```bash
export MINDSPORTS_CHROMIUM="/path/to/chromium-headless-shell"
./run.sh
```

上述 shell 命令面向类 Unix 开发环境。Windows 用户建议直接使用 Releases 中的安装包或便携包。

## 测试与打包

### 运行测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖游戏逻辑、后端 API、进程生命周期、CDP、国际化、音频与 OTA 包处理等。需要真实浏览器运行时的测试，在源码克隆缺少浏览器二进制时会跳过。

校验本地浏览器运行时与许可证元数据：

```bash
python3 scripts/verify_browser.py --check
```

### 构建发行包

```bash
python3 scripts/package_release.py --targets all
```

生成的发行文件位于 `dist/release/`，包括 Windows 安装程序、Windows 便携 ZIP、Debian `.deb`、Linux 便携 `.tar.xz` 与 `SHA256SUMS`。

完整打包还需要预构建渲染层、`uv`、Wine 与 Windows Python（用于 Windows 构建）、`7z`、`dpkg-deb` 和 NSIS。浏览器运行时及 Stockfish 等本地供应资源也必须按打包脚本要求准备好。

## 项目结构

仓库只保存一份固件载荷；运行时或打包时生成 A/B 两个槽。

```text
MindSportsStudio/
├── bin/                 # 守护进程入口与分区 / 版本状态
├── lib/                 # Python、浏览器、引擎等外部运行时与许可证
├── firmware/
│   ├── code/            # boot.py 与 Python 平台代码
│   ├── resources/       # 渲染构建产物、图标、音频等资源
│   ├── A/               # 运行时生成的固件槽
│   └── B/               # 运行时生成的固件槽
├── data/                # 用户数据、设置、存档、引擎与语言文件
├── tmp/
│   ├── runtime/         # 日志、进程信息与运行时临时文件
│   └── ota/             # OTA 下载、解压、事务与备份
├── renderer/            # TypeScript + Vite 渲染层源码
├── scripts/             # 构建、浏览器校验与发行打包脚本
└── tests/               # 自动化测试
```

运行时路径统一由 `firmware/code/mindsports/paths.py` 解析。不要在代码中硬编码渲染构建产物、库、引擎或用户目录的位置。

## 版本与 OTA 更新

项目有两套相关但用途不同的版本标识：

- 应用内部版本：当前为 **1.0.0**，定义于 `mindsports.__version__`。
- OTA / GitHub Release 主版本标签：采用 **`vA.B`**，例如 `v1.0`；同一大版本内的增量版本采用 **`vA.B+C.D`**，例如 `v1.0+0.1`。

主版本发布完整包；同一大版本内的小版本发布相对于上一个版本的增量包。安装时会在同一事务内按序应用所需包，并在下一次启动时验证与切换。

更新检查与安装位于应用的通用设置中。自动检查开关默认关闭；打开后仅在应用启动时检查新版本并提示用户，不会在后台自动下载或安装。

## 技术栈

- **平台与后端**：Python 3.12+、标准库 HTTP 服务、`python-chess`（国际象棋插件）。
- **渲染层**：TypeScript、Vite、HTML/CSS。
- **桌面窗口与自动化接口**：Tk、Chromium headless shell、Chrome DevTools Protocol。
- **棋力与分析**：Stockfish 19、UCI 引擎协议。
- **更新与完整性**：A/B 固件槽、ZIP OTA 包、SHA-256、触发器与还原脚本。

## 路线图与限制

- [x] 可运行的平台框架与进程监督
- [x] 国际象棋生涯、休闲与沙盒模式
- [x] Stockfish / 自定义 UCI 引擎
- [x] 可选 Lichess 外部对弈与谜题
- [x] A/B 固件、OTA、校验、回滚与紧急修复
- [x] Windows 与 Linux 发行打包
- [ ] Bridge 插件迁移
- [ ] 接入更多思维竞技项目

当前发行打包目标为 Windows x64 与 Linux x86_64，尚未定义 macOS 发行产物。Lichess 功能需要用户自行提供有效 Token，并依赖网络连接。

## 许可证

MindSportsStudio 项目主体采用 [GNU General Public License v3.0](LICENSE)。随发行包附带的第三方组件可能采用不同许可证；其版权、来源与许可证文本见 `lib/licenses/` 及对应组件目录。
