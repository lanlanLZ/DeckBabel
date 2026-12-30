<p align="center">
  <img src="docs/assets/logo.svg" width="120" height="120" alt="DeckBabel 纸墨图标">
</p>

<h1 align="center">DeckBabel</h1>

<p align="center">面向 Steam Deck 的声明式、事务型游戏汉化补丁工具</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/LICENSE-MIT-3F8F5E?style=for-the-badge&amp;labelColor=26221C">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/PYTHON-3.10%2B-2E7FB0?style=for-the-badge&amp;labelColor=26221C">
  <img alt="Tests: 111" src="https://img.shields.io/badge/TESTS-111%20TESTS-3F8F5E?style=for-the-badge&amp;labelColor=26221C">
  <img alt="Dependencies: 0" src="https://img.shields.io/badge/DEPENDENCIES-0-B98423?style=for-the-badge&amp;labelColor=26221C">
  <img alt="Phase 1B" src="https://img.shields.io/badge/STAGE-PHASE%201B-3F8F5E?style=for-the-badge&amp;labelColor=26221C">
</p>

<p align="center">
  <img src="docs/assets/overview.svg" width="100%" alt="DeckBabel Phase 1B 概览：0 第三方依赖、111 项测试、5 份严格配方、Decky v4 插件与 4/4 游戏真机验证通过">
</p>

DeckBabel 把 PC 端依赖 `.bat`、`.ps1` 或 `.exe` 的纯数据汉化补丁，整理成可校验、原子落盘、可无痕回滚的跨平台声明式清单，并封装为游戏模式里可直接使用的免 root Decky 插件。

> [!NOTE]
> 仓库只包含引擎代码、Decky 插件、测试、设计文档和脱敏配方元数据（路径、动作与 SHA-256），不分发游戏本体、汉化译文、字体文件或补丁压缩包字节。

> [!IMPORTANT]
> **Phase 1A 与 Phase 1B 均已在真实 Steam Deck（SteamOS 3.9.10 / Python 3.14.6 / Decky Loader v4.0.0）完成真机验收。**
> - **Phase 1A（CLI）**：A 类全部 4 款正版游戏（SnowBot / ASAMU / Scheherazade 主包 / Tales of Maana v1.2）均已完成真实游戏目录 `dry-run → apply → 进游戏验中文 → rollback / recover → 二次 dry-run 干净基线` 全闭环。
> - **Phase 1B（Decky 插件 + 双路传包 + 4/4 UI 全通关）**：免 root 插件经 GitHub Actions 自动构建并在游戏模式一把点亮；实测精确过滤 `tomoon` 虚拟网卡（仅绑 `wlan0`）、手机扫纯 Python 二维码打开上传页、电脑短地址 + 6 位一次性配对码直传、`~/Downloads` 一键导入、固定端口 `18421`、一键清空收件箱、卡片内联中文报错、LIFO 栈式叠装、回滚可选删备份与休眠自动关停；**A 类全部 4/4 款正版游戏**均在 Decky 插件 UI 下完成全链路闭环。

## 当前进展

- **零外部运行时依赖**：后端、最小局域网传包与 ISO/IEC 18004 二维码生成器均由纯 Python 3.10+ 标准库实现，免 root，不改 Steam 配置或系统根分区。
- **双路免切桌面传包**：支持**手机扫二维码**与**电脑短地址 + 6 位一次性配对码**（输错 5 次熔断，无 TLS 的受信任局域网 HTTP）；自动过滤 `198.18.0.0/15`（`tomoon` / Clash fake-ip TUN）与 `IFF_POINTOPOINT` 虚拟接口。
- **自动化测试 111 项**：GitHub Actions CI（Linux Python 3.12）自动跑全量测试并构建 `DeckBabel-decky-plugin` 产物；涵盖核心事务、安全回归、故障注入、LAN 上传、QR SVG、服务模拟、6 位配对码、LIFO 叠装与原版备份分态清理回归。
- **严格外部配方 5 份**：覆盖 4 款 A 类游戏（SnowBot、A Story About My Uncle、1931: Scheherazade 主包与 FixPack、Tales of Maana: Lucy）。
- **真机验收状态**：A 类 **4/4 款游戏**均已分别通过 CLI 真实目录闭环与 Decky 插件 UI 全链路闭环（含 `Scheherazade` 主包 + FixPack 双层 LIFO 叠装与逐层回滚、以及独立「原版备份」分态管理分区）；按当前发布计划，**暂不发 GitHub Release，待 Phase 2 与 Phase 3 全部完成后再发布完整版**。

## 核心设计

1. **工具与数据解耦**  
   引擎只认显式清单，不猜目录、不执行补丁里附带的脚本或可执行文件。真实补丁 ZIP 需要由用户自行提供，仓库不保存这些文件。
2. **严格声明式清单（`sd-patch.json` v1）**  
   只接受 A 类纯数据操作：`add_file`、`replace_file`、`remove_if_exists`，以及仅用于清理本次写入 `.rpy` 对应旧 `.rpyc` 缓存的受限 `cache_of_source`。  
   每个新增或替换载荷都要校验新文件 SHA-256；每个替换或删除目标都要有原版 SHA-256，拒绝用 `allow_unknown_original` 放宽校验。路径穿越、符号链接、大小写碰撞、保留名、压缩炸弹与可执行或注入类载荷都会被拒绝。
3. **事务型落盘与幂等恢复**  
   `dry-run` 只预演不落盘；`apply` 按 WAL、`fsync`、备份校验、同目录临时文件原子替换的顺序执行，写前重新核对原版哈希与外部改动。  
   异常或断电可用 `recover` 幂等回退；已安装补丁可用 `rollback` 还原，备份默认保留到显式清理。
4. **对不能安全处理的东西直接拒绝**  
   B 类专用二进制差分器、C 类可执行代码替换或运行时注入、D 类外部创意工坊状态，以及没有清单的压缩包，只做只读诊断并 fail-closed，不为了覆盖率引入任意代码执行或反作弊绕过。

## 快速开始

### 方式一：Decky 插件（推荐，游戏模式免 SSH / 免桌面模式）

普通玩家**不需要开启 SSH 或使用命令行**：
1. 从 GitHub Actions 产物获取最新 `DeckBabel-decky-plugin.zip`（**正式 GitHub Release 将在 Phase 2 / Phase 3 完成后发布**）；
2. 在 Steam Deck 游戏模式打开 Decky 开发者模式 → **从 ZIP / URL 安装**，重启插件加载器后在 QAM 菜单打开 **DeckBabel**；
3. 点击「开启临时上传」：
   - **手机传包**：扫描屏幕上的二维码直接打开上传页；
   - **电脑传包**：浏览器打开屏幕上的短地址，输入 **6 位一次性配对码**（输错 5 次自动关闭）直接上传；
4. 上传后在「待检收件箱」点击「预览安装计划」→ 确认动作明细与空间 → 「确认执行事务安装」；想卸载时在「受管游戏」一键「回滚原版」。

> [!WARNING]
> 局域网传包采用**无 TLS 的受信任局域网 HTTP**，请仅在私人/家庭 Wi-Fi 使用，不要在公共或访客网络开启。休眠唤醒或超时后上传会话会自动关闭。

### 方式二：离线 CLI（Python 3.10+，无需 `pip install`）

```bash
python -m cli --help
python -m cli --version

# 1. 只读检查补丁包与外部配方
python -m cli inspect <patch.zip> --manifest <recipe.sd-patch.json> --json

# 2. 无副作用预演：校验前置条件、目标路径与原版 SHA-256
python -m cli dry-run <patch.zip> --manifest <recipe.sd-patch.json> --game-dir <测试游戏目录> --json

# 3. 事务型安装：写操作必须显式传 --yes
python -m cli apply <patch.zip> --manifest <recipe.sd-patch.json> --game-dir <测试游戏目录> --state-dir <状态目录> --backup-root <备份目录> --yes --json

# 4. 查看安装状态与外部改动
python -m cli status --appid <AppID> --state-dir <状态目录> --json

# 5. 回滚还原，确认后可加 --purge-backup 清理备份
python -m cli rollback --appid <AppID> --state-dir <状态目录> --yes --json

# 6. 异常中断后的幂等恢复
python -m cli recover --state-dir <状态目录> --json
```

> [!TIP]
> 首次试用建议先用 `dry-run` 预演，或在已备份的游戏副本上验证。

## 目录结构

```text
.
├── core/               # 纯标准库核心引擎：ZIP 安全、路径防护、清单校验、Steam 库解析、WAL/事务引擎
├── cli/                # 离线命令行入口：inspect / dry-run / apply / status / rollback / recover
├── decky-plugin/       # Decky Loader v4.x 免 root 插件：后端服务、LAN 上传、QR SVG 与 React/TS 前端
├── recipes/a-class/    # 5 份 A 类脱敏严格外部配方，仅路径与 SHA-256
├── tests/              # 111 项自动化测试：核心/安全/故障注入/LAN 上传/QR/LIFO 叠装/备份清理与可选真实包检查
├── docs/               # RFC-0001/0002 定稿、共识记录、阶段状态、三方复核报告与纸墨资产
├── research/           # 分类核查、真实包核验、SteamOS 沙箱与真机实装/Decky 验收记录
└── .github/workflows/  # GitHub Actions CI：Python 单测 + pnpm 前端构建打包
```

## 运行自动化测试

```bash
# Linux / SteamOS
PYTHONIOENCODING=utf-8 python3 -m unittest discover -s tests

# Windows PowerShell
$env:PYTHONIOENCODING = "utf-8"
python -m unittest discover -s tests
```

- 开箱即可运行核心、安全回归、故障注入、合成夹具与配方静态测试。
- `tests/test_real_archives_optional.py` 中依赖本地真实发布包（`STEAM_DECK_L10N_RELEASE_ROOT`）或 Deck 已安装正版目录（`STEAM_DECK_L10N_REAL_STEAM_COMMON`）的检查，在对应环境缺失时会自动 `skip`，不会伪造通过。
- 可选真实包测试只在临时沙箱内执行，不写真实游戏目录。

## 路线图

- **Phase 1A：已完成（含 4 款 A 类游戏真实目录 CLI 闭环）**  
  离线 `core/` + `cli/`、严格 `sd-patch.json` v1、5 份脱敏外部配方、SteamOS 3.9.10 真机实装/中文渲染/回滚与 Ren'Py `.rpyc` 再生缓存修复。
- **Phase 1B / 1B.2：已完成（Decky v4 插件与 4/4 游戏 UI 全链路真机通关）**  
  免 root Decky Loader `v4.0.0` 插件、GitHub Actions 自动构建、手机二维码 + 电脑短地址 6 位一次性配对码、`~/Downloads` 一键导入、固定端口 `18421`、设置与维护面板、独立「原版备份」分态管理分区（打补丁警告拒删 / 已回滚二次确认并清理历史层备份）、LIFO 栈式叠装、卡片内联中文报错、代理虚拟网卡过滤、`CLOCK_BOOTTIME` 休眠自动关停，以及全部 4 款 A 类游戏端到端实测通过。
- **Phase 2 & Phase 3（进行中 / 待启动）**  
  Phase 2：纯 Python 移植 B 类专用二进制差分补丁（`35MM` / `AfterHours`）；Phase 3：评估更高风险 C 类运行时适配与签名配方源。**待 Phase 2 与 Phase 3 全部完成后，再统一发布首个完整版 GitHub Release。**

## 主要文档与验证记录

| 文档 | 内容 |
| --- | --- |
| [docs/RFC-0001-steam-deck-l10n-adapter.md](docs/RFC-0001-steam-deck-l10n-adapter.md) | Phase 1A 核心架构设计、安全红线、清单规范与事务契约 |
| [docs/RFC-0002-phase1b-decky-lan-upload.md](docs/RFC-0002-phase1b-decky-lan-upload.md) | Phase 1B Decky 插件与最小局域网传包安全设计（v1.1 整合定稿） |
| [docs/CONSENSUS.md](docs/CONSENSUS.md) | 项目共识、关键工程取舍与待拍板事项 |
| [docs/PHASE1A-STATUS.md](docs/PHASE1A-STATUS.md) | Phase 1A 交付状态、复核闭环与实机验收 |
| [docs/PHASE1B-STATUS.md](docs/PHASE1B-STATUS.md) | Phase 1B 交付状态、三方复审整合与 Decky 真机验收 |
| [decky-plugin/README.md](decky-plugin/README.md) | Decky 插件目录结构、构建与打包说明 |
| [recipes/a-class/README.md](recipes/a-class/README.md) | 5 份 A 类严格外部配方清单与使用说明 |
| [research/dsh-data-audit.md](research/dsh-data-audit.md) | 本地汉化样本 A/B/C/D 互斥分类实证核查 |
| [research/a-class-real-audit.md](research/a-class-real-audit.md) | A 类真实发布包只读核验、耗时实测与加固记录 |
| [research/deck-steamos-validation-2026-12-29.md](research/deck-steamos-validation-2026-12-29.md) | Steam Deck / SteamOS 3.9.10 临时沙箱实测记录与零改动探针实证 |
| [research/deck-live-game-verification-2026-12-30.md](research/deck-live-game-verification-2026-12-30.md) | A 类 4 款游戏真实目录实装、中文渲染验收与 `.rpyc` 再生修复记录 |
| [research/deck-phase1b-backend-validation-2026-12-30.md](research/deck-phase1b-backend-validation-2026-12-30.md) | Phase 1B 后端 SteamOS Python 3.14.6、`CLOCK_BOOTTIME` 与网卡过滤实测 |
| [research/deck-phase1b-live-decky-2026-12-30.md](research/deck-phase1b-live-decky-2026-12-30.md) | Decky v4.0.0 真机扫码、休眠关停、Phase 1B.2 功能与 4/4 游戏 UI 全链路验收 |
| [docs/gemini-review-phase1b-rfc.md](docs/gemini-review-phase1b-rfc.md) | Phase 1B RFC 独立安全复审（Gemini Neon） |
| [docs/dsh-review-phase1b-rfc.md](docs/dsh-review-phase1b-rfc.md) | Phase 1B RFC 独立核查与复审（DSH） |
| [docs/gemini-code-review-phase1a-final.md](docs/gemini-code-review-phase1a-final.md) | Phase 1A 核心代码独立复核收口结论 |

## 版权与免责说明

本仓库代码与文档按 MIT 协议开源，详见 [LICENSE](LICENSE)。所有提及的游戏原版文件、汉化译文、字体与补丁包均归各自开发者、译者与权利人所有；请使用正版游戏并遵守对应补丁作者的分发许可。本工具不分发游戏内容，也不绕过游戏或平台的安全、反作弊与在线校验机制。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness) [![Powered by AGY](https://img.shields.io/badge/Powered%20by-AGY-3186FF?style=flat-square&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZD0iTTIxLjc1IDIyLjYxYzEuMzQgMSAzLjM1LjMzIDEuNTEtMS41MUMxNy43MyAxNS43NCAxOC45IDEgMTIuMDQgMSA1LjE3IDEgNi4zNCAxNS43NC44MiAyMS4xYy0yLjAxIDIuMDEuMTcgMi41MSAxLjUxIDEuNTEgNS4xOS0zLjUyIDQuODYtOS43MiA5LjcxLTkuNzIgNC44NiAwIDQuNTIgNi4yIDkuNzEgOS43MnoiLz48L3N2Zz4%3D)](https://antigravity.google)
