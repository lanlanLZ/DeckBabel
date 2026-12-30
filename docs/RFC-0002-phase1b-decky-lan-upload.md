# RFC-0002：Phase 1B Decky 插件薄壳与最小局域网传包安全设计（v1.1 整合定稿）

> 日期：2026-12-30  
> 状态：**v1.1 整合定稿（已合入 [Gemini 复审](gemini-review-phase1b-rfc.md) 3×P0 / 5×P1 与 [DSH 复审](dsh-review-phase1b-rfc.md) 4×P0 / 7×P1，Milestone 1B-Offline 已实现并通过离线单测；Milestone 1B-Live 待联网构建与真机验收）**  
> 前置基线：Phase 1A 已收口（提交 `91a694f`），`core/` + `cli/` 纯标准库实现，91 项本地测试通过，A 类 4 款正版游戏（SnowBot / ASAMU / Scheherazade / Tales of Maana）已完成 SteamOS `3.9.10` / Python `3.14.6` / Decky Loader `v4.0.0` 真实游戏目录端到端闭环验收（见 [deck-live-game-verification-2026-12-30.md](../research/deck-live-game-verification-2026-12-30.md)）。

---

## 1. 目标与边界

### 1.1 目标
在 **不切桌面模式、免 root、零外部运行时依赖** 的前提下，通过 Decky Loader v4.x 游戏模式快捷访问菜单（QAM）插件，复用 Phase 1A `core/` 事务引擎完成：
1. **查看已安装 A 类受管状态**：发现本机 Steam 库游戏、显示当前 `installed` / `outdated_game_build` / `modified_externally` / `needs_recovery` / `rolled_back` 状态；
2. **手机/电脑免切桌面局域网传包（最小 LAN 上传）**：在 Deck 上点击「开启上传」生成带高熵一次性 token 的临时 URL 与二维码，同局域网设备浏览器直接上传补丁 `.zip`（及可选外部 `.sd-patch.json` 配方），上传完或超时/休眠自动关停服务；
3. **预览 → 确认 → 安装 / 回滚 / 恢复**：调用 `core/` 的 `inspect` → `dry-run` → `apply` / `rollback` / `recover`，UI 必须先展示变更动作明细（新增/替换/删除缓存/警告/备份位置/预计空间）并经用户显式二次确认后才允许执行写操作。

### 1.2 明确不做（Non-Goals）
- 不申请 `root` 权限（`plugin.json` 中 `"flags": []`）。
- 不修改 SteamOS 根分区、Steam 配置、启动项（`SetAppLaunchOptions`）、Proton 注册表/字体。
- 不连接任何远程配方源、GitHub 订阅、自动更新器或在线 API。
- 不支持 B/C/D 类补丁执行、`.7z`/`.rar`/`.exe`/`.bat`/`.ps1` 或任意脚本运行。
- 不常驻监听 `0.0.0.0`，不提供局域网浏览/下载游戏目录或已装文件接口。
- 不把补丁/译文/字体/游戏字节写入仓库。

---

## 2. 实机约束基线（来自 2026-12-30 摸底）

| 约束 | 实测值 | 对 Phase 1B 的直接影响 |
|---|---|---|
| 系统与 Python | SteamOS `3.9.10` / Python `3.14.6` / `/home` 为 `ext4` | 后端坚持纯 Python 3.10+ 标准库，不打 C 扩展、不假设 pip 包 |
| Decky Loader | `v4.0.0`，`plugin_loader.service` active | 采用现代 `@decky/api`（`definePlugin` / `callable`）+ `decky` Python SDK 约定 |
| 目录权限 | `homebrew/plugins` 为 `root:root`；`homebrew/data`、`settings`、`logs` 为 `deck:deck` (`0755`) | 状态、WAL 日志、上传 inbox、设置文件全部落入 `DECKY_PLUGIN_RUNTIME_DIR` / `DECKY_PLUGIN_SETTINGS_DIR` / `DECKY_PLUGIN_LOG_DIR`，绝不写入插件代码目录 |
| 代理虚拟网卡 | 实机存在 `Meta`（`198.18.0.1/30`，来自 `tomoon` 代理插件）与 `wlan0`（局域网 `/24`） | **必须过滤 `198.18.0.0/15` 及常见 TUN/VPN/虚拟接口**，否则二维码会把手机导到不可达虚拟地址 |
| 运行时缓存再生 | Ren'Py 启动后会重新编译 `.rpyc` | `8ae8195` 已在 `core/tx_engine.py` 修复，直接复用即可 |
| 备份目录空父目录 | `rollback --purge-backup` 保留 `<appid>/<patch_id>/` 空目录 | 顺手在 `tx_engine.py` 清理空父目录（非阻塞小修，仅当目录为空且非链接时 `rmdir`） |

---

## 3. 目录结构与模块切分

保持 `core/` 为纯净离线事务引擎，Phase 1B 所有代码收拢在 `decky-plugin/`：

```text
decky-plugin/
├── plugin.json                  # Decky v4 清单，flags: []（免 root）
├── package.json                 # 前端构建配置（@decky/api, @decky/ui）
├── tsconfig.json
├── rollup.config.js
├── main.py                      # 极薄异步壳：仅做 decky 生命周期与 RPC 转发
├── backend/                     # 零 Decky 依赖，纯 Python 标准库，可跨平台单测
│   ├── __init__.py
│   ├── net_interfaces.py        # 安全网卡枚举与代理/虚拟网卡过滤
│   ├── qr_svg.py                # 零依赖纯 Python QR Code SVG 生成器（供二维码显示）
│   ├── recipe_store.py          # 本地内置只读配方 + 用户导入配方索引与安全匹配
│   ├── lan_upload.py            # 最小 LAN 上传 HTTP 服务（强安全契约，见 §4）
│   └── service.py               # 单写锁调度层：衔接 core/、inbox、状态与设置
└── src/
    ├── index.tsx                # Decky QAM 插件入口（definePlugin + callable）
    ├── api.ts                   # 类型安全的 backend RPC 封装
    └── components/
        ├── UploadPanel.tsx      # 网卡选择、开启/关闭上传、二维码、共享 Wi-Fi 警示
        ├── InboxPanel.tsx       # 待装补丁列表、配方匹配、inspect 结果与拒绝原因
        ├── PreviewModal.tsx     # dry-run 明细展示与显式二次确认
        └── GamesPanel.tsx       # 已发现/受管游戏状态、回滚/恢复/清理备份
```

> 打包部署说明：构建发布包时将仓库根目录 `core/` 与 `recipes/a-class/*.sd-patch.json` 随插件打包至插件内（或通过打包脚本复制到 `dist` 产物），不污染 `core/` 源码结构。

---

## 4. 最小局域网上传安全契约（Phase 1B 首要独立安全评审项）

### 4.1 网卡选择与绑定
1. 枚举本机 IPv4 地址（Linux 优先只读 `/proc/net/route` + `SIOCGIFADDR`/`getifaddrs` 或 `ip -j addr`；若不可用仅 fallback 到 UDP connect 探测默认路由地址，并对结果执行同样过滤；绝不默认返回 `0.0.0.0`）。
2. **硬拒绝**以下接口与网段作为监听地址：
   - 回环 `127.0.0.0/8`、链路本地 `169.254.0.0/16`、未指定 `0.0.0.0/8`、多播/保留 `>= 224.0.0.0`；
   - RFC 2544 基准测试网段 **`198.18.0.0/15`**（`tomoon` / Clash / mihomo fake-ip TUN 常用）；
   - 常见虚拟接口名前缀（大小写不敏感）：`lo`、`meta`、`tun`、`tap`、`wg`、`docker`、`br-`、`veth`、`virbr`、`flannel`、`cni`、`utun`、`ppp`、`zt`、`tailscale`、`clash`、`mihomo`。
3. 排序规则：优先 RFC 1918 私网地址且接口名匹配 `wlan*` / `wlp*` / `eth*` / `enp*` / `eno*`；若仅有 CGNAT（`100.64.0.0/10`）等非典型网段，标记 `warning: "non_lan_subnet"`，不静默当默认。
4. **严格绑定到用户选中的单一 IPv4 地址** + `port=0`（系统分配临时高位端口）。
5. **共享 Wi-Fi 警示**：开启上传时前端必须明确提示「仅在受信任的家庭/私人 Wi-Fi 使用；同网段持有二维码的人可向本工具上传待检文件，但不会自动安装」。

### 4.2 高熵 Token 与防枚举/防泄露
- 每次开启上传会话生成 `token = secrets.token_urlsafe(32)`（256-bit 熵）。
- 仅暴露两条精确路由前缀：
  - `GET /u/<token>`：返回极简内嵌单页 HTML 上传页面；
  - `PUT /u/<token>/upload?kind=patch|manifest&name=<display_name>`：接收单个二进制文件流（使用 `PUT` raw stream，避免自写 `multipart/form-data` 解析器带来的边界与内存风险）。
- Token 校验一律使用 `hmac.compare_digest`。
- **任何路径或 Token 不匹配**均立即返回空 `404 Not Found`，不带 `Server` 版本指纹、不列目录、不回显路径或错误栈。
- **防爆破熔断**：连续无效 Token/非法路径请求达 `10` 次时，立即自动关闭本次上传会话并记录脱敏警告（不记 token）。
- **日志脱敏**：`decky.logger` 与服务状态历史**绝不写入完整 token 或含 token 的 URL**；仅内存中的当前活跃会话在用户主动调用 `get_upload_session()` 时向 QAM 前端返回 URL 与二维码 SVG。

### 4.3 HTTP 响应头与前端页安全
上传页 `GET /u/<token>` 强制设置：
- `Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'`
- `X-Content-Type-Options: nosniff`
- `Cache-Control: no-store`
- `Referrer-Policy: no-referrer`
- `Connection: close`（防止长连接占槽）

### 4.4 流式限长、防 Slowloris 与落盘安全
- **必须携带合法十进制 `Content-Length`**（拒绝 `Transfer-Encoding: chunked`、`Content-Length <= 0` 或重复 `Content-Length` 头）。
- **硬上限**：
  - `kind=patch`：默认上限 `512 MiB`（可在设置中调低，硬顶 `1 GiB`），且要求 `inbox` 所在卷可用空间 >= `max(content_length * 2.5, 64 MiB)`；
  - `kind=manifest`：上限 `2 MiB`。
- **只支持白名单上传**：不信赖客户端 `name` 构造路径！客户端 `name` 仅剥离控制字符/路径分隔符并截断至 120 字符作为展示名；落盘文件一律使用服务端生成名：`<session_id>-patch.zip` / `<session_id>-recipe.sd-patch.json`。
- **原子暂存**：使用 `os.O_WRONLY | os.O_CREAT | os.O_EXCL`（权限 `0600`）写入 `<runtime_dir>/inbox/.tmp/<upload_id>.part`，分块（64 KiB）读取、边写边算 SHA-256，超出 `Content-Length`、提前断流、超时或任何异常立即 `unlink`。
- **校验完成后才入箱**：
  - `kind=patch`：关闭后立即调用 `core.classifier.inspect_archive(...)` 做安全体检（防 Zip Slip、炸弹、symlink、可执行载荷）；若为非法 ZIP（`ArchiveError`），立即删除并返 `400`；若是 B/C/D 或无清单但合法的 ZIP，保留在 inbox 并标记分类与拒绝原因，供 Deck UI 清楚告诉玩家为何拒绝（绝不自动写游戏目录）。
  - `kind=manifest`：立即调用 `core.manifest_v1.parse_manifest(...)` 强校验；非法直接删除并返 `400`。
- **防 Slowloris**：
  - 监听 socket `timeout` 与每连接读写超时 `15s`；请求头最大 `8 KiB` / 最多 `32` 行；总单文件上传超时 `180s`；
  - 最大并发上传线程数 `2`（同时只允许 1 个有效文件写入，第 2 个并发上传返回 `409 Conflict`）。

### 4.5 会话生命周期、单次自动关停与休眠保护
- **单实例会话**：开启新会话前先关闭旧会话并清理未完成 `.part` 文件。
- **双时钟 TTL**：默认 `300s`（5 分钟），同时记录 `started_monotonic` 与 `started_wall`。任意请求到达或后台 watchdog（每秒检查）发现 `monotonic - started_monotonic >= ttl` **或** `wall - started_wall >= ttl` **或** 时钟回拨/跃迁超阈（休眠唤醒特征！），立即关停监听 socket。
- **单次自动关停（默认开启）**：成功上传 1 个 `patch`（若勾选「同时上传外部配方」，则等待 `patch` + `manifest` 齐全）后自动停止监听；用户在 UI 上也可随时点击「立即关闭」。
- **系统休眠与卸载钩子**：
  - 前端挂载时注册 Decky/Steam 休眠回调（`SteamClient.System.RegisterForOnSuspendRequest` — 注意实机可用性需验证并做 `try/catch` 容错），休眠前立即调 `stop_lan_upload`；
  - 后端 `_unload()` 与 `_uninstall()` 强制调用 `service.shutdown()`，确保不残留监听端口与线程。

---

## 5. 插件服务层与 `core/` 集成契约

### 5.1 并发与锁
- 所有涉及 `inbox`、`recipe_store`、`StateStore`、`TransactionEngine` 的写操作均经 `service.py` 的单把 `threading.Lock` 串行化。
- `inbox` 元数据保存于 `<runtime_dir>/inbox/index.json`（原子替换写入 + `0600`），仅保存文件 ID、展示名、大小、SHA-256、`inspect` 摘要、接收时间。
- 磁盘配额：inbox 总量上限 `2 GiB`（超过拒绝新上传并提示清理）；用户可随时删除单条或清空 inbox。

### 5.2 配方自动匹配（不猜路径，只匹配严格清单）
- 内置配方目录（打包自 `recipes/a-class/*.sd-patch.json`）与用户上传配方目录统一由 `recipe_store.py` 校验加载（每次加载仍过 `core.manifest_v1.parse_manifest`）。
- 匹配规则（严格确定性，绝不模糊猜目标路径）：
  1. 若上传的 ZIP 内含根目录 `sd-patch.json`，优先用它；
  2. 若本次会话同时附带了外部 `.sd-patch.json`，优先校验该配方；
  3. 否则扫描 `recipe_store` 中所有合法 A 类配方：仅当 ZIP 内**全部 `add_file`/`replace_file` 的 `source` 条目均存在且逐文件 SHA-256 完全匹配**时，才列为候选配方。
- 即使匹配成功，UI 仍必须调用 `preview_apply(inbox_id, recipe_id)`（内部执行 `core.tx_engine.TransactionEngine.dry_run`），明确展示所有动作明细、原版哈希状态、警告与备份落位，玩家点击「确认安装」后才执行 `apply`。

### 5.3 游戏运行检测（防运行中改文件）
- 在执行 `apply` / `rollback` / `recover` 前，只读检查目标 `game_dir` 是否疑似有进程正在运行：
  - 遍历 `/proc/[0-9]*/environ`（`SteamAppId=<appid>`）或 `/proc/[0-9]*/cmdline`（包含游戏安装目录路径），异常或无权限时静默降级为 `"game_running_check": "unavailable"`，绝不申请 root；
  - 若检测到目标游戏正在运行，硬拒绝 `apply`/`rollback` 并返回 `GAME_RUNNING`（提示玩家先退出游戏）。

### 5.4 备份落位与设置
- 设置文件：`<settings_dir>/settings.json`（`backup_mode`: `"steam_library"` | `"state_dir"`；`max_upload_mb`: 默认 `512`；`upload_ttl_sec`: 默认 `300`；`single_use`: 默认 `true`）。
- 默认 `backup_mode = "steam_library"`（与 Phase 1A 真机验收一致：同卷 `<steam_library>/.steam-deck-l10n-backups`，权限/文件系统异常自动回退 `<runtime_dir>/backups`）。注：`CONSENSUS.md` §4 #4 最终默认值仍可在后续由用户确认切换。

### 5.5 零依赖 QR SVG 生成器（`qr_svg.py`）
- 仅需支持 Byte Mode、ECC Level M（或 L）、Versions 1–10（Version 6-M 可容纳 `106` 字节，足够覆盖 `http://192.168.1.42:49152/u/<43-char-token>` 约 `74` 字节！）。
- 纯 Python 3.10+ 实现 Galois Field `GF(256)` Reed-Solomon 纠错、掩码评分、Format/Version BCH 位，输出干净紧凑的 `<svg>`（及 `data:image/svg+xml;base64,...`），前端零新增 JS 依赖即可在 Decky 暗色面板中显示高对比度白底黑码。
- 单测须覆盖：格式/版本/RS 纠错码字正确性、与已知标准参考 QR 向量逐位对比（或用纯 Python 反向验证矩阵结构、定位符、时序图、格式/版本信息与解码还原 URL！）。

---

## 6. RPC 接口清单（`main.py` ↔ `src/api.ts`）

所有 RPC 返回统一信封：`{ ok: boolean, data?: T, error?: { code: string, message: string } }`（不向前端泄漏 Python traceback）。

| 方法 | 说明 | 写入游戏盘 |
|---|---|---|
| `get_overview()` | 返回插件版本、受管游戏状态、已发现 A 类游戏、inbox 条目、活跃上传会话（脱敏）、设置 | 否 |
| `list_lan_interfaces()` | 返回过滤后的候选网卡列表及警告标记 | 否 |
| `start_lan_upload(ip, ttl_sec?, single_use?, expect_manifest?)` | 启动临时 LAN 上传，返回 `{ session_id, url, qr_data_uri, ip, port, expires_at, warning }` | 否（仅开临时监听） |
| `stop_lan_upload()` | 立即关闭上传服务并清理未完成 `.part` | 否 |
| `get_upload_status()` | 轮询上传会话状态（剩余秒数、已接收文件数、是否因超时/单次/熔断关闭） | 否 |
| `list_inbox()` / `delete_inbox_item(id)` | 管理待装补丁箱 | 否 |
| `preview_apply(inbox_id, recipe_id?)` | 执行 `inspect` + `dry-run` 返回完整计划、警告与备份落位 | 否 |
| `confirm_apply(inbox_id, recipe_id?, confirm_token?)` | 校验一次性预览令牌后执行 `core` 事务安装 | **是** |
| `rollback_game(appid, purge_backup=false)` | 校验游戏未运行后执行回滚 | **是** |
| `recover_all(appid?)` | 幂等恢复未完成事务 | **是**（恢复） |
| `update_settings(patch)` | 校验并保存白名单设置 | 否 |

> 安全加分项：`preview_apply` 返回一次性 `confirm_token`（绑定 `inbox_id + recipe_id + manifest_sha256 + game_dir + action_summary`），`confirm_apply` 必须携带该令牌，确保 UI 展示给用户的预览与实际执行严格一致。

---

## 7. 待复审与验证清单

### 7.1 请 Gemini (Neon) 与 DSH 重点审查
1. **LAN 上传安全边界**：`PUT` 流式 + `Content-Length` 强制 + 256-bit token + 10 次熔断 + 单 IP 绑定 + `198.18.0.0/15` 过滤，是否还有遗漏的攻击面（如 DNS rebinding `Host` 头校验、IPv6、慢速连接头读取超时、并发上传竞态、休眠后 socket 失效处理）？
2. **QR SVG 实现取舍**：在无 npm 环境的本机条件下，纯 Python 零依赖 QR SVG 生成器（附矩阵校验 + 反向解码单测）是否合理？还是有更轻/更稳的方案？
3. **一次性 `confirm_token` 与游戏运行检测**：`/proc` 检查 `SteamAppId` 是否存在误报/漏报风险（如 Steam 容器/pressure-vessel 下环境差异）？
4. **Decky v4.x 兼容性**：`main.py` 使用 `decky` 模块与 `src/index.tsx` 使用 `@decky/api` `callable` 是否有需要注意的 v4 破坏性变更？
5. **离线验证边界**：Steam Deck 当前休眠离线，本机无全局 `node`/`npm`/`pnpm`——在离线阶段如何定义清晰的验收口径（后端 + 安全 + QR 全面单测通过，前端待构建机/Deck 联网验证）。

### 7.2 实现后离线单测目标
- `tests/test_phase1b_net_interfaces.py`：验证 `198.18.0.1`、`Meta`、`127.0.0.1`、`169.254.x.x`、`tun0`/`docker0`/`wg0` 全被过滤；`wlan0` `192.168.1.42` 优先选中；无合法私网时的降级警告。
- `tests/test_phase1b_qr_svg.py`：生成短/中/长 URL QR SVG，验证格式/版本 BCH、定位符/时序图、通过独立反向提取+RS 解码还原原始 URL 100% 字节一致。
- `tests/test_phase1b_lan_upload.py`：真实本地 loopback 测试（仅测试显式注入 `allow_loopback_for_test=True`）覆盖：正确 token 上传 `.zip`/`.sd-patch.json`、错 token 404 + 10 次熔断、缺失/非法/重复 `Content-Length`、超限 413、中途断流无 `.part` 残留、客户端恶意文件名隔离、`Host` 头异常、单次自动关停、双时钟 TTL 与休眠跃迁模拟、非法 ZIP / B 类 ZIP 分类处理、响应安全头与日志无 token 泄露。
- `tests/test_phase1b_service.py`：端到端串联 `upload -> recipe auto-match -> preview_apply -> confirm_apply (wrong token refused, valid token installs) -> status -> rollback -> recover`，以及 `GAME_RUNNING` 拒绝与并发锁。

---

## 8. 三方评审整合定稿修订摘要（2026-12-30）

依据独立产出的两份复审报告（[gemini-review-phase1b-rfc.md](gemini-review-phase1b-rfc.md) 与 [dsh-review-phase1b-rfc.md](dsh-review-phase1b-rfc.md)），以下关键契约已全部合入并落地于 `core/`、`decky-plugin/` 与 `tests/test_phase1b_*.py`：

1. **P0 — `Host` / `Origin` / 路由 / CSP / 无 `Server` 指纹**：严格钉死 `Host == "{ip}:{port}"`；`PUT` 强制校验唯一 `Origin == "http://{ip}:{port}"`；禁止 CORS、`OPTIONS` 返 `405`；精确正则路由 `^/u/([A-Za-z0-9_-]{43})(/upload)?$`，拒绝绝对 URI、`..`、`%2f`/`%5c`/`%2e`、`//` 与重复 query key；上传页启用 per-response CSP `nonce`、`form-action 'none'`、`object-src 'none'`、`worker-src 'none'`、`manifest-src 'none'`、`img-src data:` 与 `Cross-Origin-Resource-Policy: same-origin`；完全自实现 HTTP 响应与有界读头器（`<= 8 KiB`、`<= 32` 行、`15s` 超时），不继承 `BaseHTTPRequestHandler`，永不输出 `Server` 头或记录 token。
2. **P0 — 有界并发、活跃上传取消与双时钟休眠检测**：全局并发 TCP 连接上限 `6` + 单文件写入锁（重叠返 `409`）；`stop`/休眠/熔断触发 `cancel_event` 并强制关闭活跃 socket，原子入箱提交前在锁内二次校验会话未取消；区分等待接包 TTL（300s）与活跃大包传输期限（`max(180s, size / 512 KiB/s)`，硬顶 `600s`）；Linux 主信号采用 `CLOCK_BOOTTIME`（检测休眠期间 `CLOCK_MONOTONIC` 暂停漂移 `> 3.0s`），`/favicon.ico` 等探针静默返 `404` 不耗爆破预算，其余无效请求**累计**达 `10` 次即熔断（先返 `404` 再关停）。
3. **P0 — `confirm_token` 必填一次性状态机**：仅存内存（键为 `sha256(token)`），绑定 `inbox_id + inbox_sha256 + recipe_id + recipe_source + manifest_sha256 + appid + game_dir + buildid + backup_root + backup_mode + plan_digest`；TTL `300s`，任意 confirm 尝试均 `pop`-before-verify 单次消费，上传/删项/改设置/重预览均自动作废相关令牌。
4. **P0 — `/proc` 游戏运行检测 fail-closed**：覆盖 `apply`、`rollback` 及 `recover_all`（跨多 AppID 全检通过后才开始恢复）；对 `running` 返 `GAME_RUNNING`，对 `unavailable` 亦硬拒绝返 `GAME_RUNNING_CHECK_UNAVAILABLE`；跳过僵尸进程与非游戏辅助进程，主信号精确匹配 `SteamAppId`/`SteamGameId`，辅信号以 `realpath` 校验 `cwd`/`exe`。
5. **P1 — 危险载荷与清单大小防护**：`core/archive_zip.py` 与 `core/classifier.py` 新增 `2 MiB` 清单读取硬上限（防内嵌 OOM）；`lan_upload.py` 与 `service.py` 额外检查 `detected_traits`，即便存在合法清单，含 `binary_patch_payload` / `managed_or_runtime_payload` / `native_executable_payload` 一律降级拒绝（仍保留含 `.bat`/`.ps1` 文本的合法 A 类包）；剥离响应与记录中的服务端绝对路径；`os.replace` 后执行 `fsync_dir(inbox_dir)`；`single_use=False` 亦受每会话 `1 patch + 1 manifest` 配额限制。
6. **P1 — 配方优先级、网卡标志与依赖锁定**：明确优先级为 `显式 recipe_id > 同会话外部配方 > ZIP 根 sd-patch.json > 唯一匹配内置配方`（>1 候选报 `AMBIGUOUS_RECIPE`）；Linux 网卡枚举增补 `IFF_UP | IFF_RUNNING` 与 `IFF_LOOPBACK` / `IFF_POINTOPOINT` 过滤；`decky-plugin/package.json` 锁死 `@decky/api: 1.1.3` + `@decky/ui: 4.11.0` + `@decky/rollup: 1.0.2` 避免 UI4/UI5 混装。
7. **明文 HTTP 威胁边界声明**：明确 Phase 1B LAN 上传为**无 TLS 的受信任局域网 HTTP**，不防御同网段主动抓包/ARP 中间人；核心目标是避免代理虚拟网卡误绑、避免公网暴露、仅短暂接收待检文件并强制 Deck 端人工预览确认。
8. **双轨验收口径**：
   - **Milestone 1B-Offline（已完成）**：`core/` 加固、`decky-plugin/backend/`、`main.py`、前端静态源码骨架与离线安全/QR/服务单测全绿（详见最新 `git log`）。
   - **Milestone 1B-Live（待联网构建与实机验收）**：在具备 Node/pnpm 的环境执行 `pnpm install && pnpm run typecheck && pnpm run build` 生成 `dist/index.js` 并提交 lockfile；在 Steam Deck 实机验证 Decky v4 加载、暗色 QAM 手机真机扫码（含 `tomoon` 虚拟网卡共存场景）、`SteamClient.System.RegisterForOnSuspendRequest` 与真实按电源键休眠唤醒断连。
