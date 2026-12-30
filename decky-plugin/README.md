# DeckBabel Decky Plugin（Phase 1B）

面向 SteamOS / Decky Loader v4.x 游戏模式的免 root 薄壳插件，复用 Phase 1A 纯 Python 标准库 `core/` 事务引擎。

> **当前里程碑状态**
> - **Milestone 1B-Offline（已完成）**：`backend/` 零依赖 Python 后端、安全最小 LAN 上传服务、ISO/IEC 18004 纯 Python QR SVG 生成器、`main.py` 异步薄壳及完整离线安全单测均已通过。
> - **Milestone 1B-Live（待联网构建与实机验收）**：`src/` 前端 TypeScript/React 源码骨架已就绪，但当前离线开发机无全局 `node`/`npm`/`pnpm` 且 Steam Deck 处于休眠离线状态，**尚未执行 `pnpm run build` 生成 `dist/index.js`，也尚未在 Steam Deck 游戏模式实机联调**。

## 目录说明

- `plugin.json`：Decky v4 清单（`"flags": []`，免 root）
- `main.py`：Decky Loader v4 极薄异步壳（`decky` SDK 生命周期 + 统一 `{ ok, data, error }` RPC 信封 + `asyncio.to_thread`）
- `backend/`：零 Decky 依赖、纯 Python 3.10+ 标准库
  - `net_interfaces.py`：IPv4 网卡枚举，过滤 `198.18.0.0/15`（`tomoon` / Clash / mihomo fake-ip TUN）、`IFF_POINTOPOINT` / `IFF_LOOPBACK` 及虚拟接口
  - `qr_svg.py`：纯 Python Byte Mode ECC-M V1–V10 QR Code SVG 生成器（4 模块白底静区）
  - `recipe_store.py`：严格加载本地内置与用户导入的 A 类 `sd-patch.json` 配方
  - `lan_upload.py`：临时单会话 LAN 上传 HTTP 服务（强安全契约，见 [docs/RFC-0002-phase1b-decky-lan-upload.md](../docs/RFC-0002-phase1b-decky-lan-upload.md)）
  - `service.py`：写锁串行化、必填一次性 `confirm_token`、两阶段配方匹配与 `/proc` 游戏运行检测
- `src/`：Decky v4 `@decky/api`（`definePlugin` / `callable`）+ `@decky/ui` 前端源码骨架（**待构建**）

## 构建与打包（需具备 Node 18+ 与 pnpm 9+ 环境）

```bash
cd decky-plugin
pnpm install
pnpm run typecheck
pnpm run build
```

部署到 Steam Deck 插件目录时，需将仓库根目录的 `core/` 与 `recipes/a-class/` 一并打包进插件目录（不写入 `dist/` 以外的运行时数据；状态、inbox 与日志自动存入 `DECKY_PLUGIN_RUNTIME_DIR` / `DECKY_PLUGIN_SETTINGS_DIR` / `DECKY_PLUGIN_LOG_DIR`）。
