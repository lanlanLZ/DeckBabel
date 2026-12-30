# Phase 1B 当前状态（已收口：离线与 Steam Deck 游戏模式真机全链路验收通过）

> 日期：2026-12-30  
> 结论：**Phase 1B / 1B.2 已完整收口——Decky Loader `v4.0.0` 免 root 插件、GitHub Actions 自动构建（111 项测试）、手机扫码与电脑短地址 + 6 位配对码双路传包、`~/Downloads` 一键导入、固定端口 `18421`、设置与维护面板、独立「原版备份」分态管理分区、LIFO 栈式叠装、卡片内联中文报错、休眠自动关停、以及 A 类全部 4/4 款真实游戏在 Decky UI 下的全链路闭环均已在 Steam Deck 实机验证通过。**

## 1. 三方协作闭环

1. **Antigravity**：起草 [RFC-0002-phase1b-decky-lan-upload.md](RFC-0002-phase1b-decky-lan-upload.md)，并完成 `core/` 小修、`decky-plugin/` 全部代码与测试。
2. **Gemini Neon（独立对抗性安全复审）**：产出 [gemini-review-phase1b-rfc.md](gemini-review-phase1b-rfc.md)（3×P0 / 5×P1 / 3×P2，结论 Conditional Approval）。
3. **DSH（独立事实/安全/Decky v4 核查）**：产出 [dsh-review-phase1b-rfc.md](dsh-review-phase1b-rfc.md)（4×P0 / 7×P1 / 5×P2），独立实测揭露了 `core/classifier.py` 带合法清单仍放行额外 `evil.dll` 与 npm `@decky/api 1.2.0` / `@decky/ui 5.x` 依赖冲突等关键事实。
4. **整合修订（RFC-0002 v1.1）**：全部 P0 与高优 P1 均已合入代码并补充回归测试，见 [RFC-0002 §8](RFC-0002-phase1b-decky-lan-upload.md#8-三方评审整合定稿修订摘要2026-12-30)。

## 2. 已交付内容（Milestone 1B-Offline）

- **`core/` 安全加固与小修**：
  - `core/archive_zip.py` / `core/classifier.py`：`read_bytes(..., max_bytes=2 MiB)` 硬上限，覆盖外部清单与 ZIP 根内嵌 `sd-patch.json`。
  - `core/tx_engine.py`：`rollback --purge-backup` 后安全清理空的 `<patch_id>` 与 `<appid>` 父目录（`lstat` + 非 symlink + 严格限定于 `backup_root` 内）。
- **`decky-plugin/backend/`（纯 Python 3.10+ 标准库、零 Decky 依赖）**：
  - `net_interfaces.py`：IPv4-only 枚举，过滤 `198.18.0.0/15`（`tomoon` `Meta`）、`IFF_LOOPBACK`、`IFF_POINTOPOINT` 及虚拟接口前缀。
  - `qr_svg.py`：ISO/IEC 18004 Byte Mode ECC-M V1–V10 纯 Python QR Code SVG 生成器（4 模块白底静区）。
  - `recipe_store.py`：严格加载并确定性匹配本地内置与用户导入的 A 类 `sd-patch.json`。
  - `lan_upload.py`：最小临时 LAN 上传 HTTP 服务（无 TLS 受信任局域网）：严格 `Host`/`Origin`、禁 CORS、精确路由正则、CSP `nonce`、无 `Server` 头、有界连接（≤6）与自定义 8 KiB/32 行读头、`Expect: 100-continue` 后置校验、双槽位配额、`/favicon.ico` 降噪与累计熔断、活跃 socket 取消与锁内提交双检、`CLOCK_BOOTTIME` 休眠检测、危险载荷特征降级拒绝。
  - `service.py`：单写锁串行化、必填一次性 `confirm_token`（存哈希、绑定 `plan_digest` 等全要素、pop-before-verify）、确定性配方优先级、`/proc` 游戏运行检测 fail-closed（覆盖 `apply` / `rollback` / `recover_all`）。
- **`decky-plugin/main.py`**：Decky Loader v4 极薄异步壳（`flags: []` 免 root、统一 `{ ok, data, error }` 信封、`asyncio.to_thread`）。
- **`decky-plugin/src/` 与工程配置**：锁定 `@decky/api: 1.1.3`、`@decky/ui: 4.11.0`、`@decky/rollup: 1.0.2`，完成 `UploadPanel` / `InboxPanel` / `PreviewModal` / `GamesPanel` 静态源码骨架（**未编译**）。
- **测试**：新增 4 个 Phase 1B 测试文件（15 项测试），全量 `python -m unittest discover -s tests` 覆盖安全与回归（详见提交说明）。

## 3. SteamOS 实机后端验证（2026-12-30 已通过）

- 在真实 Steam Deck（SteamOS `3.9.10` / Python `3.14.6` / `ext4` / `tomoon` 共存）临时沙箱实测：
  - `Ran 106 tests in 20.753s — OK (skipped=9)`（Phase 1B 全部 15 项测试 100% 通过）；
  - `CLOCK_BOOTTIME` 可用（`True`）；
  - `list_lan_interfaces()` 精确过滤掉 `Meta 198.18.0.1/30` 与 `lo`，仅返回唯一真实局域网接口 `wlan0`。
- 详情见 [deck-phase1b-backend-validation-2026-12-30.md](../research/deck-phase1b-backend-validation-2026-12-30.md)。

## 4. 游戏模式 Decky v4.0.0 实机验收（2026-12-30 部分通关）

- [x] GitHub Actions（[build-decky-plugin.yml](../.github/workflows/build-decky-plugin.yml)）首次构建通过并产出 `DeckBabel-decky-plugin.zip`；
- [x] Steam Deck 实机 Decky Loader `v4.0.0` 免 root 一把加载成功，QAM 暗色面板排版正常；
- [x] `tomoon` 虚拟网卡共存下精确命中 `wlan0`，零依赖纯 Python 二维码经真机手机扫码直接打开上传页；
- [x] 电源键休眠再唤醒后上传会话与二维码自动关闭。
- 详见 [deck-phase1b-live-decky-2026-12-30.md](../research/deck-phase1b-live-decky-2026-12-30.md)。

## 5. Phase 1B.1 / 1B.2 收口结果与后续方向

- [x] **双路局域网传包（`a32f73f`）**：手机扫码 + 电脑 **「短地址 + 6 位一次性配对码」**（`GET /` + `POST /pair`，输错 5 次即熔断关闭）；
- [x] **设置与维护面板（`40ca91b`）**：备份位置、单包上限、固定端口 `18421`、单次上传开关、一键清空收件箱、`~/Downloads` 一键导入、回滚二次确认 + 可选删除原版备份；
- [x] **LIFO 栈式叠装（`55f2256`、`8b06944`）**：主包 + FixPack 双层叠装与逐层回滚，FixPack 前置校验 `game/fonts/cn.ttf`；
- [x] **独立「原版备份」管理分区（`4c87a16`、`3c40d7d`）**：位于「受管游戏」与「设置与维护」之间；支持查看各游戏备份占用与路径；打着补丁时点击「删除备份」弹窗警告且后端 `BACKUP_IN_USE` 硬拒绝，已回滚原版后二次确认可连同遗留历史层备份与空父目录一并清零；全量测试扩展至 **111 项**并在 GitHub Actions CI 全绿通过；
- [x] **卡片内联中文报错（`75c4991`）**：收件箱/游戏列表点击报错就地显示友好中文提示；
- [x] **A 类 4/4 全游戏 Decky UI 通关**：
  - `SnowBot`（`4243940`）：电脑 6 位配对码直传 → 预览 → 安装 → 中文正常 → 回滚干净；
  - `Scheherazade`（`334850`）：FixPack 缺字体防呆拦截 → 主包 → 叠装 FixPack → 两次逐层回滚干净；
  - `ASAMU`（`278360`）：电脑 6 位配对码直传（约 62.9 MiB，11 项覆写）→ 安装 → 中文正常 → 勾选删除备份回滚（`backup_purged: true`，目录与空父目录清空）；
  - `Tales of Maana: Lucy`（`2461990`）：`~/Downloads` 一键导入 → 安装 → 中文正常 → 勾选删除备份回滚（`backup_purged: true`，目录与空父目录清空）；
- [ ] 后续路线：推进 **Phase 2**（B 类二进制差分补丁纯 Python 移植：`35MM` / `AfterHours`）→ **Phase 3**（C 类适配与签名配方源评估）；**正式 GitHub Release 留待 Phase 2 与 Phase 3 完成后统一发布完整版（当前不发半成品 Release）。**
