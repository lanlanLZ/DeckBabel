# RFC-0002（Phase 1B）独立架构与安全复审结论（Gemini）

> **复审人**：Gemini  
> **复审日期**：2026-12-30  
> **复审方式**：纯静态架构与安全评审（未修改源码、未运行测试、未操作 Git）  
> **审阅范围**：[`docs/RFC-0002-phase1b-decky-lan-upload.md`](RFC-0002-phase1b-decky-lan-upload.md)（全文 1–192 行），并只读对照 [`research/deck-live-game-verification-2026-12-30.md`](../research/deck-live-game-verification-2026-12-30.md)、`core/archive_zip.py`、`core/classifier.py`、`core/steam_library.py` 与 `core/tx_engine.py`。

---

## 1. 总体结论

**结论：有条件通过（Conditional Approval）——先补齐 3 项 P0 契约缺陷并修订 RFC-0002 定稿，即可进入 Milestone 1B-Offline（后端模块、安全单测与前端源码骨架）编码。**

RFC-0002 的总体架构站得住：保持 `core/` 零 Decky 依赖、以 `PUT` 原始流替代自写 `multipart/form-data`、在 `decky-plugin/backend/` 做纯标准库解耦、不申请 `root`、主动过滤 `198.18.0.0/15`（`tomoon`/`Meta`）与虚拟网卡，这些关键取舍都是对的。

但在直接落代码之前，最小 LAN 上传协议细节、并发/取消竞态、Linux 休眠计时语义以及与 `core/classifier.py` 的衔接存在 **3 项 P0 阻断缺口**与 **5 项 P1 高优约束**，必须先在 RFC 中钉死，避免在实现层埋坑。

---

## 2. 按严重度分级的问题与修改建议

### P0（阻断编码：必须在 RFC-0002 补齐后再写 `lan_upload.py` / `service.py`）

#### P0-1：`Host`/`Origin` 校验缺失，且标准库 `http.server` 默认实现会架空 Slowloris 与 8 KiB 请求头上限
- **问题定位**：
  1. §7.1 与 §7.2 提到了 `Host` 头异常测试，但 **§4 正文完全没有定义 `Host`、`Origin`、`Sec-Fetch-Site` 与 CORS 拒绝规则**。缺少 `Host` 严格钉死会暴露 DNS rebinding 探活与熔断 DoS 面。
  2. §4.4 要求「请求头最大 8 KiB / 最多 32 行」「最大并发上传线程数 2」，但如果直接继承标准库 `ThreadingHTTPServer` + `BaseHTTPRequestHandler.parse_request()`：
     - `ThreadingHTTPServer` 会为每个 TCP 连接无上限创建线程，空闲连接可耗尽线程/FD 或占满工作槽；
     - `BaseHTTPRequestHandler.parse_request()` 默认单行可读 `65,537` 字节且最多 `100` 个头（合计约 `6.4 MiB`），**8 KiB / 32 行的契约在标准库默认路径下完全不会生效**。
- **修改要求**：
  - **强制 `Host` 严格钉死**：在路由与读 body 之前校验 `Host` 头唯一存在，且 ASCII 不区分大小写后严格等于 `f"{bound_ip}:{bound_port}"`（拒绝缺失、重复、域名、无端口或不同 IP）；不匹配直接返回空 `400` 或 `404` 并关闭连接。
  - **强制禁 CORS 与同源校验**：永不返回 `Access-Control-Allow-Origin`；对 `OPTIONS` 直接返回 `404`/`405`；`PUT` 若带 `Origin` 则必须严格等于 `f"http://{bound_ip}:{bound_port}"`，若带 `Sec-Fetch-Site` 则必须为 `same-origin`（仍允许不带这两项头的本地脚本/测试客户端）。
  - **有界并发连接 + 自定义有界读头器**：不用无界 `ThreadingHTTPServer`。设置全局 TCP 并发连接上限（如 `MAX_CONCURRENT_CONNS = 6`，超出直接 `close()`）和独立的「单文件写入互斥锁」（同时仅允许 1 个 `PUT` 写盘，第 2 个返 `409 Conflict`）；在 socket 层自行实现有界请求头读取（请求行 + 所有头部累计 `<= 8 KiB`、行数 `<= 32`、头读取总超时 `15s`），不依赖 `http.client.parse_headers` 的默认上限。

#### P0-2：活跃 `PUT` 上传与 `stop_lan_upload` / 休眠 / TTL 的竞态，以及 `single_use + expect_manifest` 状态机未封闭
- **问题定位**：
  1. §4.5 仅说明「立即关停监听 socket」，但关闭监听 socket **不会中断已经 `accept` 正在阻塞读流或执行 `inspect_archive()` 的客户端线程**。若用户在传大包途中点击「立即关闭」或触发休眠，旧线程可能在会话关闭后继续落盘并提交到 `inbox/index.json`。
  2. §4.4（总单文件上传超时 `180s`）与 §4.5（双时钟 TTL `300s`）冲突且未定义边界：
     - 512 MiB 补丁在 2.4 GHz Wi-Fi（约 `2–3 MB/s`）传输需 `170–256s`，写死 `180s` 会误杀合法大包；
     - 若用户在第 `250s` 发起合法上传，第 `300s` 的 watchdog 是硬杀正在传输的合法文件，还是只停新连接？文档未说清。
  3. `single_use=True` 且 `expect_manifest=True` 时，上传顺序、重复上传第二个 `patch`、以及校验失败（`400`）是否消耗单次配额均未定义；`inbox/index.json` 也缺少会话关联字段来支撑 §5.2 第 2 条「优先校验同会话附带的外部配方」。
- **修改要求**：
  - **显式取消 + 强关活跃 socket + 提交前锁内双检**：会话维护 `cancel_event` 与活跃客户端 socket 集合；调用 `stop_lan_upload`、休眠关停或熔断时置位 `cancel_event` 并对活跃客户端 socket 执行 `shutdown(SHUT_RDWR)` + `close()`；工作线程每 64 KiB 块检查 `cancel_event`；**在将 `.part` 原子重命名入箱并更新 `index.json` 前，必须在锁内二次校验 `session_id` 仍活跃且未取消**，否则立即 `unlink` 丢弃。
  - **区分「等待接包 TTL」与「活跃传输期限」**：到达 `ttl`（300s）后立即停止 `accept` 新连接；若已有通过认证且持续推进的活跃 `PUT`，允许有界宽限直至完成或命中单文件硬超时（建议单文件上限改为 `max(180s, int(content_length / (512 * 1024)))` 且硬顶 `600s`，同时保留 `15s` 无数据空闲超时防慢速攻击）。用户手动停止、休眠或防爆破熔断仍无条件立即中断活跃上传。
  - **明确槽位状态机**：`single_use=True` 按槽位记账：`patch` 槽位 1 个、`manifest` 槽位（仅当 `expect_manifest=True`）1 个，顺序任意；已满槽位再上传返 `409 Conflict`；`400` 校验失败不占槽位，但单会话累计 `400` 达 `5` 次即自动关闭（防有效 token 刷盘）。入箱条目记录 `upload_session_id`，用于确定性关联同会话的 `patch` 与 `manifest`。

#### P0-3：移动端浏览器自动请求 `/favicon.ico` 会误触发 10 次熔断，且 Linux `CLOCK_MONOTONIC` 休眠暂停存在漏检盲区
- **问题定位**：
  1. §4.2 规定「任何路径或 Token 不匹配均返回 404，连续无效请求达 10 次自动关停」。iOS Safari / Android Chrome 打开 `GET /u/<token>` 时会自动请求 `/favicon.ico`、`/apple-touch-icon.png`、`/apple-touch-icon-precomposed.png`（单次访问 2–4 次），用户刷新两三次就会自己触发熔断。
  2. §4.2 按「连续无效请求」计数，合法用户刷新页面一次就会把局域网探测者的计数清零。
  3. §4.5 依赖 `monotonic` 与 `wall` 对比判断 TTL 和休眠，但在 Linux 上 `time.monotonic()`（`CLOCK_MONOTONIC`）在系统休眠（S3/s2idle）期间**暂停计数**；若 Deck 仅休眠 30–60 秒（未超过 300s TTL），单凭 `wall - started_wall >= ttl` 抓不到本次休眠，醒来后监听 socket 可能仍挂在已失效的旧 IP 上。
- **修改要求**：
  - **降噪与累计熔断**：上传页 `<head>` 加入 `<link rel="icon" href="data:,">`（对应 CSP 补充 `img-src data:`）；后端对精确 `/favicon.ico` 与 `/apple-touch-icon*.png` 仍返回空 `404` 但不计入爆破熔断；对其余所有无效路径/错 Token 改用**会话累计计数**（累计达 `10` 次即熔断，不因合法请求重置）。
  - **使用 `CLOCK_BOOTTIME` 作为 Linux 休眠主信号**：在 Linux 上同时采集 `time.clock_gettime(time.CLOCK_BOOTTIME)`（休眠期继续计时）与 `time.monotonic()`。watchdog 每秒及每次请求检查：只要 `(boottime - started_boottime) >= ttl`，**或** `(boottime - started_boottime) - (monotonic - started_monotonic) > 3.0s`（休眠发生过的确定性证据），**或** `abs((wall - last_wall) - (mono - last_mono)) > 5.0s`（非 Linux 回退与时钟回拨检测），立即关闭会话并记录 `closed_reason = "system_suspend"`。前端 `SteamClient.System.RegisterForOnSuspendRequest` 仅作为辅助加速器，不作为唯一防线。

---

### P1（高优安全与架构约束：应补入 RFC 并在编码阶段落地）

#### P1-1：`core/classifier.py` 读取 ZIP 根内嵌 `sd-patch.json` 缺少大小上限（OOM 风险）+ Inbox 配额与孤儿 `.part` 清理
- **实查代码事实**：`core/classifier.py:40-41` 直接对压缩包根 `sd-patch.json` 调用 `reader.read_bytes("sd-patch.json")`，而 `core/archive_zip.py:235-244` 的 `read_bytes` 无字节上限。Phase 1B 允许局域网上传最大 `512 MiB` 的 ZIP 后立即 `inspect_archive()`；若恶意或损坏 ZIP 在根目录放入解压后数百 MB 的 `sd-patch.json`，`PluginLoader` 会一次性将其读入内存，存在 OOM 风险，也与 §4.4 外部 `manifest <= 2 MiB` 的限制不一致。
- **修改建议**：
  1. 在 `core/classifier.py` 的 `_manifest_raw`（或 `ArchiveReader.read_bytes(..., max_bytes=2 * 1024 * 1024)`）统一加 **`2 MiB` 读取硬上限**（同时覆盖外部清单与 ZIP 根内嵌清单，超限报 `ManifestError`），保持现有 91 项测试全绿。
  2. `lan_upload.py` 在开始接收 `PUT` 请求体前同时校验 `inbox` 配额（`current_inbox_bytes + content_length <= 2 GiB`，超限返 `507 Insufficient Storage` 或 `413`）与卷剩余空间；后端启动 `_main()` 时清扫 `<runtime_dir>/inbox/.tmp/` 下的遗留 `.part` 文件（清理前校验 `.tmp` 非符号链接）。

#### P1-2：`confirm_token` 签名矛盾与绑定补全 + 配方匹配性能与锁粒度
- **问题定位**：
  1. §6 表格写 `confirm_apply(inbox_id, recipe_id?, confirm_token?)`（可选），与下文「必须携带该令牌」矛盾。
  2. 令牌绑定要素缺少 `inbox_sha256`、`backup_root`、`buildid`、短 TTL 与一次性消费语义。
  3. §5.2 第 3 条对 `recipe_store` 逐一解压算 SHA-256，若遇到大包 + 多配方，重复计算耗时高；且 §5.1 把所有操作串在一把全局 `threading.Lock` 上，若 `apply` 或大包哈希持锁数秒，`get_overview()` / `get_upload_status()` 会卡死 QAM 轮询。
- **修改建议**：
  - 将 `confirm_token` 改为**必填参数**，仅存内存、TTL `300s`、单次消费即删，绑定元组覆盖 `(inbox_id, inbox_sha256, recipe_id, manifest_sha256, game_dir, buildid, backup_root, action_summary_sha256)`。
  - **两阶段配方匹配**：先只读 `ArchiveReader.entries` 的成员名与声明 `file_size` 过滤候选配方（零解压、毫秒级），仅对全路径与大小均命中的候选配方再算并复用成员 SHA-256。
  - **读写锁分离与非阻塞异步**：重 I/O 全部通过 `asyncio.to_thread` 脱离 Decky 事件循环；`get_upload_status()` 与只读快照不等待长事务写锁（写事务进行中可通过独立状态字段向前端汇报 `busy_op`）。

#### P1-3：游戏运行检测（`/proc`）误报与 Proton/pressure-vessel 漏报修正（回应 §7.1 #3）
- **分析**：
  - 在 SteamOS 上，Decky 插件与 Steam 游戏同属 `deck` 用户，免 root 读取同 UID 的 `/proc/<pid>/environ`、`/proc/<pid>/cwd`、`/proc/<pid>/exe` 正常可用；保留无权限时降级为 `unavailable` 是稳妥的。
  - **漏报点**：Proton / pressure-vessel 下 Windows 游戏进程的 `/proc/<pid>/cmdline` 常见为 `Z:\home\deck\...` 或短路径，不一定包含 POSIX 形式的 `game_dir`。
  - **误报点**：仅按「`cmdline` 包含 `game_dir` 子串」匹配，容易把查看该目录的终端、编辑器或日志命令误判为游戏正在运行；此外未排除僵尸进程（`Z`）与非游戏辅助进程。
- **修改建议**：
  - **主信号**：按 `\x00` 解析 `/proc/<pid>/environ`，精确匹配 `SteamAppId=<appid>` 或 `SteamGameId=<appid>`，同时跳过自身 PID、僵尸态（`/proc/<pid>/stat` 状态 `Z`）与明确非游戏进程（如 `steamwebhelper`）。
  - **辅信号**：用 `os.path.realpath` 归一 `game_dir` 后，检查 `/proc/<pid>/cwd` 与 `/proc/<pid>/exe` 目标路径是否落在 `game_dir` 下，替代脆弱的 `cmdline` 子串包含判断。
  - **降级提示**：当结果为 `game_running_check == "unavailable"` 时，预览确认弹窗必须显式提示用户「未能自动确认游戏已关闭，请确认游戏未运行后再继续」。

#### P1-4：Decky Loader v4.x 集成与打包约定（回应 §7.1 #4）
- **兼容性核查要点**：
  1. **Python 入口与命名空间**：Decky v3/v4 使用 `import decky`（`decky.DECKY_PLUGIN_RUNTIME_DIR`、`DECKY_PLUGIN_SETTINGS_DIR`、`DECKY_PLUGIN_LOG_DIR`、`DECKY_PLUGIN_DIR`、`decky.logger`），生命周期方法（`_main`/`_unload`/`_uninstall`/`_migration`）和所有暴露 RPC 方法均须为 `async def`。打包时建议遵循 Decky 模板把内部包放进 `py_modules/`（如 `py_modules/deckbabel/` 或显式维护 `sys.path`），并在 `_main` 启动时校验运行时目录可写且非插件代码目录。
  2. **前后端 RPC 参数契约**：`@decky/api` v4 的 `callable<[...], T>("method_name")` 按**位置参数**调用 Python `Plugin` 方法（非旧版 `serverAPI.callPluginMethod` 的 kwargs dict），`src/api.ts` 与 `main.py` 必须逐方法锁死参数顺序与默认值，并在离线单测里用 mock `decky` 模块验一遍 `Plugin` 所有 RPC 签名与统一 `{ ok, data, error }` 信封（绝不泄漏 traceback）。
  3. **清单与产物实机核对项**：Decky v4.0.0 下 `plugin.json` 的 `api_version`、`publish` 字段及 `@decky/api` / `@decky/ui` 精确版本，在当前离线阶段需标为 `[未验证]`，待 Deck 联网后对照实机已装 v4 插件与官方模板核实后再构建 `dist/index.js`。

#### P1-5：IPv6 明确口径、网卡 `IFF_POINTOPOINT` 标志位过滤与 `Expect: 100-continue`
- **IPv6**：在 §4.1 显式声明 Phase 1B **仅绑定单一 `AF_INET` IPv4 地址**（不监听 IPv6，不开 dual-stack），将纯 IPv6 局域网列为 Non-Goal / Phase 2。
- **网卡枚举增强**：Linux 优先纯标准库/零子进程方案（`ctypes` 调 `libc.getifaddrs()` 或 `ioctl`），并额外检查内核接口标志——要求 `IFF_UP | IFF_RUNNING` 且硬过滤 **`IFF_LOOPBACK` 与 `IFF_POINTOPOINT`**。`IFF_POINTOPOINT` 可直接拦截几乎所有 TUN/VPN/代理虚拟网卡（哪怕接口名不在前缀黑名单内），比纯名字黑名单稳得多；同时前缀黑名单可补充 `vmnet`、`vboxnet`、`waydroid`、`podman`。
- **`Expect: 100-continue`**：对带 `Expect: 100-continue` 的 `PUT` 请求，必须先通过 Host、Token、Origin、Content-Length、配额、可用空间与单写锁全部检查后才回 `HTTP/1.1 100 Continue`，否则直接回 `4xx`/`5xx` + `Connection: close`。

---

### P2（非阻塞建议与 §7.1 其余两项回应）

#### P2-1：零依赖纯 Python QR SVG 方案评估（回应 §7.1 #2）
- **评估结论**：**合理且推荐**。在当前无 `node`/`npm` 且坚持后端零第三方依赖的约束下，纯 Python 实现 Byte Mode + ECC Level M + Versions 1–10（Version 6-M 106 字节、Version 10-M 213 字节，足够容纳约 74 字节的局域网 URL）很合适，也能在离线阶段 100% 单测验证。
- **两条避坑要求**：
  1. **防循环论证**：不要只靠「自写编码器 + 自写解码器」互测（共用同一 GF(256)/掩码实现可能双双写错却全绿）。必须在 `tests/test_phase1b_qr_svg.py` 写入 **3–5 组源自 ISO/IEC 18004 标准或独立权威库预先导出的黄金测试向量**（覆盖不同版本与掩码的码字和矩阵哈希），逐位对拍，再辅以独立结构/反向解码测试。
  2. **强制 4 模块白底静区 + 锐利渲染**：ISO/IEC 18004 要求二维码四周至少 `4` 个模块的白色 Quiet Zone，在 Decky 深色面板中尤为关键；SVG 须自带完整白底背景与 `shape-rendering="crispEdges"`。

#### P2-2：离线阶段与真机阶段的验收口径切分（回应 §7.1 #5）
当前 Steam Deck 休眠离线且本机无全局 `node`/`npm`/`pnpm`，建议在 RFC §7 中硬切两个验收节点，严禁把离线单测写成「Decky 插件已验收」：
- **Milestone 1B-Offline（本机离线可 100% 闭环）**：
  - 交付 `decky-plugin/backend/` 全部模块、`main.py` 薄壳、`core/classifier.py` 清单大小上限小修、`core/tx_engine.py` 可选空父目录安全清理（非 symlink + 严格限于 `backup_root` 内），以及完整的离线单测（覆盖 §7.2 与本报告新增 P0/P1 安全回归）；
  - `decky-plugin/src/`、`plugin.json`、`package.json` 交付静态源码骨架，明确标注 `[未编译 / 未实机验证]`，**不提交未编译验证的占位 `dist/index.js`**。
- **Milestone 1B-Live（联网构建 + Steam Deck 实机验收，不可跳过）**：
  - 在具备 Node/pnpm 的环境执行 `pnpm install && pnpm run build` 产出 `dist/index.js` 且零 TS 错误；
  - 装入 Steam Deck `homebrew/plugins/`，在游戏模式实测：QAM 渲染、`callable` 传参、确认二维码命中 `wlan0` 而非 `Meta 198.18.0.1`、手机扫码传真包 → 预览确认 → 实机进游戏验中文 → 回滚，以及真实按电源键休眠唤醒后端口立即关闭。

#### P2-3：杂项与脱敏微调
- **文档脱敏**：`RFC-0002` 第 151 行与第 189 行仍保留了真实局域网 IP（`192.168.10.95`），建议统一替换为通用私有示例（如 `192.168.1.42`），保持仓库公开文档零实机网络信息。
- **上传页 XSS 与进度体验**：内嵌 HTML 展示文件名、错误提示一律使用 `textContent`（禁止 `innerHTML` 拼接），上传建议用 `XMLHttpRequest` 以便在手机浏览器展示进度条和取消按钮。
- **用户导入配方配额**：通过 LAN 上传的外部 `.sd-patch.json` 应设总量上限（如最多 `50` 份、单份 `<= 2 MiB`）并支持在 UI 删除。
- **备份空父目录清理（§2 末行）**：若在 `core/tx_engine.py` 顺手清理 `<appid>/<patch_id>/` 空父目录，必须先校验非 symlink 且严格位于 `backup_root` 之下，仅对 `patch_id` 和 `appid` 两级调用 `rmdir` 并忽略非空错误，绝不越界删除 `backup_root` 自身。

---

## 3. 进入编码前的最小前置动作（Checklist）

1. 将 **P0-1（Host/Origin/CORS + 有界连接与有界读头）**、**P0-2（活跃上传取消/提交双检 + TTL/宽限 + 槽位状态机）**、**P0-3（`/favicon.ico` 降噪/累计熔断 + `CLOCK_BOOTTIME` 休眠检测）** 与 **P1-1～P1-5** 补写进 `RFC-0002` 并清理文档内 `192.168.10.95`；
2. 修订 `RFC-0002` §7.2，补齐对应的离线安全单测用例与 `Milestone 1B-Offline` / `Milestone 1B-Live` 双轨验收口径；
3. 完成后即可直接启动 **Milestone 1B-Offline** 编码（暂不宣称前端已编译或 Decky 实机已验收，待后续联网构建并上真机闭环 `Milestone 1B-Live`）。
