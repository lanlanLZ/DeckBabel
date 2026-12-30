# DeckBabel Decky Plugin（Phase 1B）

面向 SteamOS / Decky Loader v4.x 游戏模式的免 root 薄壳插件，复用 Phase 1A 纯 Python 标准库 `core/` 事务引擎。

> **当前里程碑状态**
> - **Phase 1B / 1B.2（已完成并实机全验收）**：`backend/` 零依赖 Python 后端、双路局域网传包（手机扫码 + 电脑短地址 6 位一次性配对码）、ISO/IEC 18004 纯 Python QR SVG 生成器、`~/Downloads` 一键导入、设置与维护面板（固定端口 `18421`、备份位置、单包上限、清空收件箱）、LIFO 栈式叠装、卡片内联中文报错与回滚可选删备份均已由 GitHub Actions 自动构建并在 Steam Deck（SteamOS `3.9.10` / Decky Loader `v4.0.0`）完成 A 类 **4/4 全游戏**实机通关。

## 目录说明

- `plugin.json`：Decky v4 清单（`"flags": []`，免 root）
- `main.py`：Decky Loader v4 极薄异步壳（`decky` SDK 生命周期 + 统一 `{ ok, data, error }` RPC 信封 + `asyncio.to_thread`）
- `backend/`：零 Decky 依赖、纯 Python 3.10+ 标准库
  - `net_interfaces.py`：IPv4 网卡枚举，过滤 `198.18.0.0/15`（`tomoon` / Clash / mihomo fake-ip TUN）、`IFF_POINTOPOINT` / `IFF_LOOPBACK` 及虚拟接口
  - `qr_svg.py`：纯 Python Byte Mode ECC-M V1–V10 QR Code SVG 生成器（4 模块白底静区）
  - `recipe_store.py`：严格加载本地内置与用户导入的 A 类 `sd-patch.json` 配方
  - `lan_upload.py`：临时单会话 LAN 上传 HTTP 服务（强安全契约，见 [docs/RFC-0002-phase1b-decky-lan-upload.md](../docs/RFC-0002-phase1b-decky-lan-upload.md)）
  - `service.py`：写锁串行化、必填一次性 `confirm_token`、两阶段配方匹配与 `/proc` 游戏运行检测
- `src/`：Decky v4 `@decky/api`（`definePlugin` / `callable`）+ `@decky/ui` 前端源码（由 GitHub Actions 自动构建 `dist/index.js`）

## 构建与打包（需具备 Node 18+ 与 pnpm 9+ 环境）

```bash
cd decky-plugin
pnpm install
pnpm run typecheck
pnpm run build
```

部署到 Steam Deck 插件目录时，需将仓库根目录的 `core/` 与 `recipes/a-class/` 一并打包进插件目录（不写入 `dist/` 以外的运行时数据；状态、inbox 与日志自动存入 `DECKY_PLUGIN_RUNTIME_DIR` / `DECKY_PLUGIN_SETTINGS_DIR` / `DECKY_PLUGIN_LOG_DIR`）。
