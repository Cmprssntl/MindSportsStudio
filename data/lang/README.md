# data/lang/ — 可编辑翻译文件

分发时用户可以直接查看和修改本目录下的 JSON 翻译文件，无需改动程序代码。
简体中文（`zh-Hans.json`）是基准语言；目前已提供 16 种常见语言的翻译：

| 文件 | 语言 | 文件 | 语言 |
| --- | --- | --- | --- |
| `zh-Hans.json` | 简体中文（基准） | `zh-Hant.json` | 繁體中文 |
| `en.json` | English | `ja.json` | 日本語 |
| `ko.json` | 한국어 | `fr.json` | Français |
| `de.json` | Deutsch | `es.json` | Español |
| `pt.json` | Português | `ru.json` | Русский |
| `it.json` | Italiano | `ar.json` | العربية |
| `hi.json` | हिन्दी | `th.json` | ไทย |
| `vi.json` | Tiếng Việt | `id.json` | Bahasa Indonesia |
| `tr.json` | Türkçe | | |

约定：

- 文件名使用 BCP 47 语言标签，例如 `zh-Hans.json`、`en.json`、`ja.json`。
- 通用设置提供语言选择（`settings.json` 的 `ui_language`，默认 `zh-Hans`），
  切换后立即重新加载对应文件并刷新界面；语言列表维护在
  `renderer/src/i18n.ts` 的 `AVAILABLE_LANGUAGES` 中，新增语言时同时添加文件与
  列表项。
- JSON 使用 UTF-8；按模块分组，各语言文件的键集合应保持一致。
- 占位符使用 `{name}` 形式，例如 `{version}`、`{error}`、`{rating}`；
  翻译时必须保留占位符名称，不要写成中文括号或改变大小写。
- `zh-Hans.json` 分为：`app`、`catalog`、`common`、`title`、`select`、
  `setup`、`general`、`settings`、`puzzles`、`game`、`format`、`update`、
  `dialogs`、`toast`、`audio`、`backend` 等模块；`format` 中的棋子、结果
  原因、时间类型、评注等也会用于语音播报和棋盘提示。
- 空字符串 `""` 表示该处不需要显示文本，渲染层/后端会保持空白；校对或翻译
  时不要把空白键回退成键名、默认文案或其他占位文本。
- 渲染层启动时从 `GET /lang/zh-Hans.json` 读取本目录文件，并以打包时内嵌的
  `zh-Hans.json` 作为回退；用户可以直接修改本目录中的 JSON 来校对界面文案。
- 后端（守护进程、棋类后端、Lichess 适配）通过
  `firmware/code/mindsports/i18n.py` 读取 `backend` 分组；缺失键时回退到
  键名。
- 后端以 `GET /lang/<文件名>` 暴露本目录，方便在浏览器/Chromium DevTools 中
  调试翻译内容；路径穿越请求会被拒绝。
- 翻译文件不包含可执行代码；缺失键时回退到 `zh-Hans.json` / 代码内默认值。
- 语言目录由 `firmware/code/mindsports/paths.py` 的 `lang_dir()` 统一解析，
  可用 `MINDSPORTS_ROOT` 整体移动分发包；OTA 触发器可为新版本补充语言键。
