# DSH 独立复审：RFC-0002 Phase 1B Decky 薄壳与最小局域网传包

> 复审人：DSH（DeepSeek Harness）
> 日期：2026-12-30  
> 被审文档：`docs/RFC-0002-phase1b-decky-lan-upload.md`（192 行，SHA-256 `477f2158bb99abb6928f75db38544976596ac1d4d329d748f99f57f18617b3a9`）  
> 对照基线：`core/` 基线提交 `91a694f`，并只读查看了复审时工作树中已存在的并行修改；本轮 DSH 未修改任何源码或 Git 状态，只新建本复审文档。  
> 独立性说明：本复审落盘前未读取 `docs/gemini-review-phase1b-rfc.md`。

## 0. 总体结论

**方向可行，但当前草案不宜直接作为最终安全契约定稿。** 绑定单一网卡、256-bit 路径 token、强制 `Content-Length`、`O_EXCL` 临时文件、单实例会话、双时钟 TTL、休眠关停这些骨架是正确的；不过有 **4 个阻断项（P0）** 必须在实现前写进契约并配套测试，另有若干事实性偏差和集成风险（P1）。这些阻断项都不需要扩大产品范围，主要是把“安全承诺”变成可验证、fail-closed 的规则。

| 等级 | 数量 | 含义 |
|---|---:|---|
| 阻断 P0 | 4 | 不修复就不能宣称达到 RFC 所述安全目标，需改 RFC 后再实现/终验 |
| 重要 P1 | 7 | 应在定稿/合并前补齐，否则容易出现错误实现、兼容性问题或过度声明 |
| 建议 P2 | 5 | 实现细节、文案与测试覆盖建议 |

---

## 1. 已核实的事实与通过项

1. **core API 基本对得上**：`core.tx_engine.TransactionEngine` 已有 `build_plan/dry_run/apply/rollback/recover/status`；`rollback(appid, *, purge_backup=False)`、`recover(*, appid=None)` 为关键字参数；`StateStore` 按 AppID 单状态 + WAL journal。RFC §5/§6 调用方向可行。
2. **空备份父目录清理已在工作树实现**：复审时工作树中的 `core/tx_engine.py`（`rollback` 的 purge 分支）已在 `shutil.rmtree(tx_dir)` 后，按 `lstat` + `is_link_like` + `relative_to(backup_root)` 尝试 `rmdir()` `<tx_id>/<patch_id>/<appid>` 空父目录，且不越过 `backup_root`。RFC §2 第 6 项可以直接标注“已落地，需测试覆盖”，不要重复实现造成合并冲突。
3. **`SteamClient.System.RegisterForOnSuspendRequest` 名称存在**：核查 `SteamDeckHomebrew/decky-frontend-lib` `main` 的 `src/globals/steam-client/system/index.ts:96-98`，签名为 `RegisterForOnSuspendRequest(callback: () => void): Unregisterable`，另有 `RegisterForOnResumeFromSuspend`。但这是源码类型声明，不等于已在 Decky v4.0.0 运行时验证；且必须在卸载/隐藏面板时调用返回的 `unregister()`。
4. **网卡过滤方向正确**：`198.18.0.0/15` 覆盖 `tomoon` 的 `198.18.0.1/30`；按前缀过滤常见 TUN/容器接口、仅绑定选定 IPv4 + `port=0` 能避免把代理虚拟地址误发给手机。
5. **下载页/上传接口选型正确**：`GET` 单页 + `PUT` raw binary 避免自写 multipart 解析器；256-bit 随机 token、常量时间比较、统一空 404、日志不写 token 的原则正确。
6. **QR 容量数字本身正确**：Version 6-M 的 Byte Mode 容量为 106 字节；IPv4 最长 15 位的 URL `http://255.255.255.255:65535/u/<43字符>` 恰为 74 字节，V6-M 可覆盖。问题不在容量，而在实现与独立验证（见 P1-5）。

---

## 2. 阻断项（P0，定稿前必须修订）

### P0-1 `confirm_token` 不是可选参数：必须补全服务端令牌状态机

**位置**：RFC §6 表中 `confirm_apply(..., confirm_token?)` 标成可选，脚注才写“必须携带”；§6 仅写绑定 `inbox_id + recipe_id + manifest_sha256 + game_dir + action_summary`，没有定义算法、有效期、一次性语义和消费时机。

**问题**：
- 可选参数会被实现成“不传就重新预览再直接 apply”，等于绕过防 TOCTOU/防 UI 展示与执行不一致的核心保护。
- `action_summary` 是模糊自然语言/摘要，不是可比较的确定性值。必须绑定规范化计划摘要（canonical JSON 的 SHA-256），不能只绑字段名。
- 未规定令牌存放、长度、熵、是否绑定会话、过期时间、并发/重复 confirm 的行为。
- 未绑 `inbox` 文件自身的 SHA-256/大小/类型；若 `inbox_id` 不可变且文件不可覆盖则风险较小，但应显式保证。
- 用户确认后到真正执行之间，游戏可能启动、ZIP/配方/前置条件可能变化；`apply()` 自身会重算 plan 并校验原文件哈希，这是好的，但 service 层仍需在拿到锁后重新验证。

**必须补进 RFC 的契约**：
1. `confirm_token` **必填**；缺失/空/格式错一律 `CONFIRM_REQUIRED`，绝不能隐式降级为 apply。
2. 令牌由 `secrets.token_urlsafe(32)` 生成，服务端内存 `dict[token_hash, PendingConfirm]` 保存（不落日志/磁盘；只存哈希也可）。
3. `PendingConfirm` 至少绑定：`token_hash`、`inbox_id`、`inbox_sha256`、`archive_kind`、`recipe_id`、`recipe_source`（archive-root/external/builtin）、`manifest_sha256`、`appid`、解析后的真实 `game_dir`、`plan_digest`（`{appid, manifest_sha256, actions:[{op,target,source,new_sha256,expected_original_sha256,allow_unknown_original}], warnings, backup_mode, allow_unknown_original}` 的 canonical JSON SHA-256）、`expires_at`、`single_use=True`。
4. 有效期短（建议 120–300 秒，且不得长于上传会话 TTL）、单次使用；**任何一次 confirm 尝试（成功或失败）都消费/作废令牌**，或明确“仅成功消费、失败一律重新 preview”；后者实现更复杂，建议统一“先弹出→校验→消费→加锁重跑→执行”。并发两个 confirm：锁内只有第一个能拿到令牌。
5. confirm 时先在 service 锁内重新检查：inbox 文件 SHA/大小未变、recipe 文件 SHA 未变、重新 `build_plan` 的 `plan_digest` 与令牌一致；任何不一致返回 `PREVIEW_STALE`/`CONFIRM_MISMATCH`，不得继续写。
6. `start_lan_upload`/上传提交/删除 inbox/改设置/生成新 preview 时，自动作废旧令牌（至少对受影响 inbox）。`recover` 不需要 confirm_token（它是崩溃恢复），但必须走运行检测（见 P0-4）。
7. 测试：不传/错/过期/二次使用/换 inbox/换 recipe/换文件/换计划/并发 confirm 都必须拒绝；UI 层 `confirm_apply` 按钮禁用不能替代后端校验。

---

### P0-2 缺 `Host` 白名单、`Origin`/CSRF 策略与路径规范化契约

**位置**：RFC §4.2–§4.4 只写 token 路由与统一 404；§7.1 自己把 DNS rebinding 的 `Host` 校验列为待审问题，但没有给出规则。

**问题**：
- 仅靠随机路径不构成对浏览器侧跨源/DNS rebinding 的完整防御。手机浏览器可被恶意页面脚本发跨源 `PUT`（虽然需知道 token，但二维码被同网段旁人看到/拍照、或 token 曾出现在 URL/history 时即可能利用）。服务器若接受任意 `Host`，攻击者域名重绑定到 Deck IP 后也能携带已知 URL 发起请求。
- 缺少对绝对 URI 形式请求行（`GET http://evil/... HTTP/1.1`）、`//`、`..`、`%2e%2e`、重复斜杠等的拒绝规则。只做 `path.startswith` 很容易被绕过。
- 单页上传页的 `<script>`/`<style>` inline 与 `connect-src 'self'` 没问题，但缺少 `form-action 'none'`；未明确禁止 CORS 响应头。

**必须补进 RFC**：
1. 监听后记下实际 `ip`、`port`；**每一个请求**（含 404/413/409/异常）在进入路由前验证 `Host` 头恰为 `f"{ip}:{port}"`（IPv4 无大小写，不接受缺端口、额外域名、重复 Host、逗号分隔）。不匹配直接空 404/400，绝不复用请求里的 Host 拼响应。
2. `PUT` 必须校验 `Origin` 存在且等于 `http://{ip}:{port}`（首部缺失视为拒绝；`null`/其他来源拒绝），并忽略/拒绝任何 CORS 预检，响应永远不输出 `Access-Control-Allow-Origin`/`Access-Control-Allow-Methods`。`GET /u/<token>` 可由浏览器直接导航（无 Origin），仍要校验 Host，并加 `Sec-Fetch-Site` 仅作 defense-in-depth（不能强制依赖）。
3. 请求目标只允许 origin-form：精确正则 `^/u/([A-Za-z0-9_-]{43})$` 与 `^/u/([A-Za-z0-9_-]{43})/upload$`（token 解码后必须 32 字节随机值；具体允许长度按 `token_urlsafe(32)` 固定 43 字符校验）。拒绝绝对 URL、`..`、percent-encoded slash/backslash、控制字符、重复 query key；`kind` 仅 `patch|manifest` 各出现一次。
4. 上传页 CSP 增加 `form-action 'none'`；`frame-ancestors 'none'` 保持；响应头统一加 `X-Content-Type-Options: nosniff`、`Cache-Control: no-store`、`Referrer-Policy: no-referrer`、`Cross-Origin-Resource-Policy: same-origin`（可选）、`Connection: close`；不输出 `Server`。
5. 测试：合法 Host 通过；错 Host、`Host: evil.com`、缺端口、重复 Host 拒绝；跨源 `Origin` 的 PUT 被拒；`PUT http://evil/u/<token>/upload` 被拒；`%2f`/`..`/双斜杠拒绝；`OPTIONS` 不返回 ACAO。

---

### P0-3 HTTP 服务端实现契约不完整：默认日志会泄露 token、线程/长连接/停止语义未定义

**位置**：RFC §4.2 日志脱敏、§4.3 响应头、§4.4 防 Slowloris、§4.5 停止/休眠。

**问题**：
- Python 标准库 `BaseHTTPRequestHandler.log_message()` 默认把请求行（含 `/u/<token>`）打到日志/错误输出；仅说“日志脱敏”而不要求覆盖 `log_request/log_error/log_message`，实现时必泄 token。`send_response()` 还会自动加 `Server: BaseHTTP/...`，与 §4.2 “不带 Server 版本指纹”冲突，必须用 `send_response_only()` + 手工写头或覆盖 `version_string()`/`server_version`。
- `BaseHTTPRequestHandler` 默认单行请求行可读约 64 KiB，不是 8 KiB/32 行；需要在读取请求行/每个 header 时自行计数并在超限前拒绝，而不是读完后再量长度。
- `socketserver.ThreadingMixIn` 会对每个 accept 建线程，若并发限制写在 handler 内部，攻击者可在读完请求头前开大量慢连接耗尽线程/内存；只限制“上传线程=2”挡不住 Slowloris。
- `server.shutdown()` 只停 `serve_forever` 循环，不会自动打断已建立的 keep-alive/慢连接处理线程；若 `stop_lan_upload()` 在主线程/异步回调里同步 `shutdown()`+`join()` 还可能死锁或卡 QAM。关闭时必须跟踪 active request sockets/线程并强制关闭/设取消事件，保证 `.part` 清理不会和仍在写的上传线程竞态。
- 异常/日志中 `inspect_archive()` 的结果或错误会回显绝对路径（见 P1-1）；上传 HTTP 响应绝不能带原始 path/消息。

**必须补进 RFC**：
1. 自定义 `RequestHandler`：覆写 `log_message/log_request/log_error` 为只记录结构化白名单字段（时间、方法类别、status、接收字节数、upload_id/session_id 的截断哈希、reason code）；**绝不记录 requestline、path、query、Host、Origin、token、文件名原文**。同时覆盖 `send_response`/`send_error`，统一无 `Server` 头、固定小响应体。
2. 实现显式连接上限与全局绝对截止时间：限制 active sockets（例如 8）在 accept/线程创建之前计数；每条连接从 accept 起算 `handshake_deadline`（≤5–10s）覆盖“请求行+头完整读完”，请求体/空闲另有 deadline；到期由 watchdog 强制 `shutdown(SHUT_RDWR)` + close，而不是只靠阻塞 `read` 的 per-recv 超时。`GET` 请求也受头部大小/行数/超时限制。
3. 停止状态机写清楚：`stop(reason)` 先原子切状态、关监听 socket，再关闭所有 active sockets，设置 cancel event；handler 线程在每 64KiB 写入前检查 cancel/总 deadline；join 全部线程有界超时后清理 `.part`；`shutdown()` 不得由 serve 线程自身调用。`_unload` 中若 Decky 不能等待阻塞调用，用 `to_thread` 并设总超时。
4. 明确 HTTP 响应顺序：先完成全部头校验/Host/Origin/path/token/CL 检查，再读 body；任何失败不创建 `.part` 或立即 unlink；错误响应不区分 token 是否存在。
5. 新增测试：故意传含 token 的请求后断言捕获的 stderr/log 字符串不含 token；并发 100 个慢连接不超过配置上限且 watchdog 能关闭；stop 发生在半途上传时 `.part` 最终不存在、handler 线程退出；响应头无 `Server`。

---

### P0-4 “游戏运行硬拒绝”目前是 fail-open，且漏掉 `recover` 与 TOCTOU 声明

**位置**：RFC §5.3：只读 `/proc`，异常/无权限“静默降级为 unavailable”；检测到运行时硬拒 `apply/rollback`，未写 `recover`/`recover_all`；§1.1 把恢复/安装/回滚都列为写操作。

**问题**：
- 若 `/proc` 不可读、扫描异常或环境差异导致 `unavailable` 时仍继续 `apply/rollback`，实际就是 **fail-open**；用户会以为有运行保护。Decky rootless 虽然一般读得到同用户进程 `/proc/<pid>/environ`，但不能把安全前提建立在“应该可读”上。
- `recover` 同样会改写已安装目录（回滚未完成事务），必须在写之前检测对应 AppID 的游戏是否运行；`recover_all(appid=None)` 可能跨多个 AppID，需逐个检查并给出结果。
- `/proc` 检测是 **best-effort 快照**，不是锁：玩家可在检查通过后、写文件前启动游戏；Decky 的 `game_running` 与 `apply` 之间不是原子的。不能宣称“防止运行中改文件”为绝对保证，应写清“拒绝时点检测 + 建议退出游戏 + 写前重查”。同时 cmdline 子串匹配可能误报（路径作为参数出现在无关进程里）或漏报（pressure-vessel/Proton 容器进程、wrapper 已退出而 Wine 子进程不是同路径前缀）。
- `SteamAppId` 环境变量来自 `/proc/<pid>/environ` 是 NUL 分隔字节；可能被 Steam 启动 wrapper/压力容器 helper/残留进程携带，需要精确解析与实机测试，不能假设一定代表游戏主进程存活。

**必须补进 RFC**：
1. **默认 fail-closed**：对 `apply`/`rollback`/`recover(recover_all)`，`game_running_check` 结果为 `unavailable`/异常/超时一律拒绝写操作，返回 `GAME_RUNNING_CHECK_UNAVAILABLE`，并提示到 Deck 桌面终端/手动退出后重试；只有显式高风险用户覆盖（若产品决定提供）才可继续，且作为计划警告/审计记录，不得静默默认放行。推荐 v0.1 Phase 1B 不提供 override。
2. 检测 API 接收 `appid` 与 `game_dir`，在 service 锁内、真正调用 core 写方法之前立即执行；`rollback` 使用 state 记录的 `game_dir`；`recover(appid)` 用该 appid 的 state/game_dir；`recover_all()` 先得到待恢复 tx/spec 列表，**任何受影响 appid 正在运行或检测不可用→全部拒绝**（返回 per-app 原因），避免部分恢复后留下多 AppID 混合状态。
3. 检测实现细节建议：只遍历 `/proc/[0-9]+` 且同 uid 进程（UID 从 `os.stat('/proc/<pid>').st_uid` 或 `/proc/self` 同用户），跳过自身 pid 与僵尸进程；`environ` 按 `b'\0'` 切分后精确匹配 `b'SteamAppId=' + str(appid).encode('ascii')`（可同时接受 `SteamGameId` 若实机验证 Steam 只设后者，需写测试/实机证据）；`cmdline` 同样 NUL 切分，解析路径字段并做规范化/组件边界比较，绝不做裸 `str in cmdline`。捕获 PermissionError/FileNotFound 视为竞争正常跳过，但**整轮扫描发生 I/O 错误超过阈值或无法读取 `/proc` 时判 unavailable 并 fail-closed**。
4. 明确文档口径：`GAME_RUNNING`/unavailable 是“进入写操作前的最后一道 best-effort 闸门”；core 的 `build_plan` 原版哈希校验与 `apply` 文件级冲突检测仍是完整性的最后防线；不提供内核级锁，不保证杀掉正在启动的游戏。
5. 测试：伪造 `SteamAppId` 环境变量/命令行路径、无权限目录 mock、`/proc` 不存在、`recover_all` 任一 appid 运行/不可用，均须拒绝；成功路径验证未写任何文件。

---

## 3. 重要问题（P1，定稿/合并前应解决）

### P1-1 `inspect_archive()` 并不会凭 `detected_traits` 拒绝带合法清单的可执行载荷，且返回 dict 而非抛异常

**证据**：`core/classifier.py:84-157` 中，若存在合法 manifest（根 `sd-patch.json` 或外部 manifest），`load_recipe_for_archive()` 成功后直接返回 `ok: True, classification: "A", supported: True`；`detected_traits` 仅作为字段附带。只有 `raw is None` 时才按 traits 判 B/C。本轮用临时 ZIP（合法 A manifest + `data/hello.txt` + 额外 `evil.dll`）实测返回：
```
ok: True, classification: "A", supported: True,
detected_traits: ["managed_or_runtime_payload"]
```
同时 `inspect_archive` 对非法 ZIP 也是 `return {ok: False, classification: "invalid_archive", error:{...}}`，不抛 `ArchiveError`；`ManifestError` 也同理被吞成 dict。`archive` 和错误消息还可能含服务器绝对路径/临时目录。

**影响**：RFC §4.4 写“调用 `inspect_archive(...)` 做安全体检（防 ... 可执行载荷）；若 B/C/D ... 拒绝”，与实际行为不符。虽然 core 的 manifest 严格校验只允许白名单源码条目、`TransactionEngine` 不会把未引用文件写入游戏目录，因此额外 `.dll` 不会被执行/落盘，但服务层若直接把 `ok:true` 当“安全 A 类通过”，会出现含可执行载荷的包被标成合法 A 类的分类误导；若按 RFC 写“捕获 `ArchiveError` 删包”也永远不会触发（dict 返回），会留下坏包。

**要求**：
- 服务层检查 `res.get("ok") is True and res.get("classification") == "A" and res.get("supported") is True`；否则按 `classification` 分派拒绝/保留说明。
- 对带合法 manifest 的包额外检查危险 trait：`binary_patch_payload`、`managed_or_runtime_payload`、`native_executable_payload` 任一出现即按 C/B 拒绝（注意 `.ps1/.bat` 的 `windows_installer_script_present` 在 Phase 1A 真实发布包里存在，不能一刀切拒绝所有 trait；只拒绝上述危险三类）。若产品策略是“不写入即安全”，则需改 RFC 措辞为“未引用载荷不会被写入”，且 UI 不得显示 A 类安全通过。
- 不能只吞 `CoreError`：解析结果前检查 `ok`；对非法 ZIP/坏 manifest 返回固定 `400`/`409` 错误码与通用 message，不把 `res["archive"]`、绝对路径、异常原文写 HTTP 响应或 logger。
- 测试新增：合法 manifest + 额外 `.exe/.dll`；非法 ZIP（返回 dict 而非异常）；外部 manifest 优先于根清单等。

### P1-2 配方优先级冲突且匹配唯一性未定义

**位置**：RFC §5.2 第 1 条“ZIP 根 `sd-patch.json` 优先”，第 2 条“本次会话同时附带外部 `.sd-patch.json`，优先校验该配方”；core `classifier._manifest_raw()`（`core/classifier.py:36-54`）实际 `if manifest_path is not None` 先走外部配方，只有没传外部路径才看 ZIP 根 `sd-patch.json`。

**要求**：
- 明确唯一优先级（建议：显式外部配方 > ZIP 根清单 > 内置自动匹配，因为用户明确附带外部文件应覆盖包内旧清单；或反过来），并在 service 层只按选定来源调用 core（不要把两个来源同时传给 core 指望 core 排序）。
- 若两个来源都存在且不一致，建议直接 `AMBIGUOUS_RECIPE` 拒绝或在预览显示来源并要求用户选择，不要静默混用。
- 内置自动匹配可能得到 >1 个候选；RFC 写“仅当全部 source 匹配才列为候选”，需明确 UI/API 返回所有候选并让用户选择/指定，不得用“第一个匹配”自动选中。匹配只覆盖 `source` 哈希，不校验 manifest 对原版 target 的预期（需 preview/dry-run 才知道），UI 必须显示这是候选而非已验证可安装。
- `confirm_token` 中绑定最终选定 `recipe_id + recipe_source + manifest_sha256`（见 P0-1）。

### P1-3 上传会话/存储契约还有可执行性缺口（TTL/单次配额/原子提交/IP 复用）

**位置**：§4.4、§4.5、§5.1、§6。

- `start_lan_upload(ip, ttl_sec?, single_use?, expect_manifest?)` 的 `ip` 来自前端：后端必须重新枚举并校验 `ip` 恰在本次过滤结果中（且是该候选界面 IPv4），不能信任调用者传入 `198.18.0.1`、`127.0.0.1`、任意绑定地址；`ttl_sec` 需 clamp 到 `[30,900]`（或仅白名单值），`max_upload_mb` 需 clamp `[1,1024]`，不能信任 RPC 参数。
- `single_use=False` 时的会话配额未定义：必须限制每会话最多 1 个 patch + 1 个 manifest（重复同类 409，替换策略另定义），总字节数不得突破 inbox 2GiB 配额；配额在接收前检查并在提交时可再检查，防止并发/竞态超卖。`expect_manifest` 要定义 patch/manifest 任意顺序到达与自动关停条件。
- 流式 `.part` 完成后仅写/校验/rename 的顺序需明确：`flush` + `os.fsync(fd)` → 关闭 → 原子 `os.replace` 到 inbox 最终名 → `fsync` 目录 → 在 service 锁内更新 `index.json`（原子写 + `0600` + fsync）。`inspect_archive` 应在 final 名上（或只读已关闭文件）校验，摘要写入 index 后才对 UI 可见；任何失败清理 final/part。HTTP 返回成功前应确保收到可轮询的 inbox 条目/会话状态。
- `inbox_id`/`recipe_id` 需由服务端生成（如 `secrets.token_hex(12)`）；所有 `delete_inbox_item(id)`、`preview_apply(inbox_id)`、`recipe_id` 都校验严格 regex 并限制在 runtime 子目录内，防 RPC 参数路径穿越（即使 Decky callable 仅本地前端可调用）。
- 令牌失效/会话停止时对 `.part` 清理与活动 handler 竞态见 P0-3；`delete_inbox_item` 正在被 preview/confirm 时需锁和令牌作废语义。

### P1-4 明文 HTTP 的威胁边界需明确写出，不能只提醒“共享 Wi-Fi”

**位置**：§4.1 第 5 条目前仅提示同网段持有二维码的人可上传；§4 整体未写机密性/完整性边界。

**要求**：
- 明确这是 **HTTP over trusted LAN，无 TLS**：同一广播域/可 ARP 欺骗/可抓包的攻击者可以看到 URL token、页面上传内容和返回结果，也可替换上传的 ZIP/manifest。安全目标是防止误连代理虚拟网卡、避免公网暴露、把攻击面限在短暂随机的私有网段 HTTP 服务，而非抵御同网段主动中间人。
- UI 必须同时提示“仅在受信任家庭/私人 Wi-Fi 使用；不要在公共/公司/共享访客 Wi-Fi 使用；上传后仍需在 Deck QAM 里人工预览确认，不会自动安装”。不要在文档/商店文案中写“安全加密上传”等误导表述。
- 如果要扩展到不可信 LAN，需另立 RFC（TLS/证书固定/PAKE 等），不在当前 P0 范围。

### P1-5 纯 Python 自研 QR 风险偏高：容量结论正确，但验证必须独立

**位置**：§5.5、§7.1.2。

- 74 字节 ≤ Version 6-M Byte 106 字节结论正确。纯 Python 零依赖实现 Segno/qrcode 也不违反运行时零依赖，但自行实现 GF(256) RS、掩码评分、BCH/格式信息、交织与多块版本，任何一位错误都会导致扫码失败；同作者写的“反向解码器”与生成器共享同一错误假设时，测试通过不能证明真实手机/GitHub 扫码器能解。
- 建议优先 **vendor 一个成熟 BSD/MIT 纯 Python QR 库（如 segno）到插件内并保留 LICENSE**（若项目坚持标准库零第三方源码，则必须在 RFC 写明其许可证与 vendoring 策略）；至少使用独立实现/外部参考工具生成标准向量（多个版本、ECC M/L、最大 74 字节 URL、中文/ASCII 查询）作为 golden tests，并用真实手机摄像头/Decky QAM 暗色面板扫描验收。
- 输出 SVG 需固定 quiet zone 4 modules、纯黑/纯白高对比（Decky 暗色主题下用白底黑码卡片，不跟随主题反色），对 HTML/JS 嵌入做 XML 转义或 data URI base64；避免二维码过大塞进窄 QAM 面板，测试多种 token/URL 长度。

### P1-6 Decky v4 依赖版本与构建验收口径需要收紧

**位置**：§3、§7.1.4/5、`decky-plugin/package.json`。

- 核查 npm registry（2026-12-30）：`@decky/api` latest `1.2.0` **依赖 `@decky/ui ^5.0.2`**；`@decky/ui` latest `5.0.4`，4.x 线到 `4.16.5`；官方 `decky-plugin-template` main 使用 `@decky/api ^1.1.3` + `@decky/ui ^4.11.0` + `@decky/rollup ^1.0.2` + React 19 类型 + pnpm v9。项目当前 `package.json` 写 `@decky/api ^1.0.0`、`@decky/ui ^4.0.0`、React 18，且无 lockfile，当前安装会解析到 API 1.2.0 + UI5 的传递依赖与显式 UI4 并存，存在重复包/构建失败/运行时 hooks 不匹配风险。
- `plugin.json` 的 `api_version: 1`、`flags: []` 与官方模板一致，免 root 方向正确；但必须写明并验证打包产物包含 `main.py`、`dist/index.js`、`plugin.json`、`package.json`、`backend/`、`core/`、`recipes/a-class/`，以及 `DECKY_PLUGIN_RUNTIME_DIR/SETTINGS_DIR/LOG_DIR` 读取方式。`registerPlugin`/callable 名称与前端 `api.ts` 要有一致性检查。
- 建议锁定经过构建验证的版本（跟随官方模板或固定精确版本 + 提交 lockfile），不在无锁情况下用 `^` 漂移；Windows 本机无 node/npm/pnpm，不能把“未构建的 TS/JS”当作已完成，应把“前端 build 成功 + Deck 实机 Decky load + QAM 打开一个最小页面”列为 Phase 1B 的强制实机门禁，离线阶段只能标记“后端单测通过，前端未验”。

### P1-7 长阻塞操作不得在 Decky asyncio 事件循环持锁执行

**位置**：§3 `main.py` 极薄异步壳、§5.1 单把 `threading.Lock`。

- `TransactionEngine.apply/rollback/recover/preview` 涉及大量 SHA-256、fsync、可能数万个动作/512MiB 读取与磁盘 I/O；若 `main.py` 的 `async def` 直接拿锁并同步执行，会阻塞 Decky 插件事件循环，导致 `stop_lan_upload`、休眠回调、`get_upload_status`、Decky 卸载全部卡住，也容易造成用户以为界面死机重复点击确认。HTTP handler 线程（上传/索引）与 RPC 线程共享锁时，若在上传线程持有锁期间做 `inspect_archive` 长任务同样会阻塞 UI RPC。
- 要求：所有阻塞 core/service 调用用 `asyncio.to_thread`/专用单线程 executor 执行；锁只保护内存/索引的短临界区；长任务（inspect/apply、SHA 扫描、fsync）不要把锁交给 asyncio loop；`stop/shutdown` 通过独立 control 路径可抢占（不等待 apply 锁，或明确 apply 中禁止关闭/取消的语义并仍能关监听 socket）。`registerForOnSuspendRequest` 回调是同步 `() => void`，不能 await RPC，应调用异步 stop 并设置取消事件，不能直接阻塞线程等线程 join。

---

## 4. 建议（P2，可随后续迭代处理）

### P2-1 CSP 与响应头继续加固

在 P0-2 基础上，上传页可使用外部静态 `app.js`（`script-src 'self'`）替代 inline script，或为 inline script 生成 per-response CSP nonce/hash，避免长期依赖 `'unsafe-inline'`；`style-src` 也尽量用静态 CSS 或 nonce。至少先补 `form-action 'none'`、`object-src 'none'`、`worker-src 'none'`、`manifest-src 'none'`。页面不加载任何第三方字体/脚本/图片，内联中文不引用外网。

### P2-2 HTTP 细节清单

- 拒绝 `Transfer-Encoding` 任意值（即使 identity/重复）；Content-Length 用严格 ASCII 数字正则、`len(str)`/位数上限、`get_all` 长度必须 1，不接受 `+`/前导空白/逗号/小数；`Content-Length: 0` 拒绝。
- 对 `GET` 上传页及 `PUT` 路径都设置 `Connection: close`；`HEAD`/`OPTIONS`/`POST` 统一空 404/405（不输出 Allow/server）。不使用 `SimpleHTTPRequestHandler`。
- 提前断流/超长/超时用 `try/finally` 确保 fd 关闭 + `.part` unlink；处理 `BrokenPipeError`/`ConnectionResetError` 不记 traceback/路径。
- `kind`、`name` 的 query 解析用 `parse_qs(..., keep_blank_values=True, strict_parsing=True)` 后检查 value 仅一个；name strip 控制字符/路径分隔符后仍空则 `"upload.zip"/"recipe.json"`；HTML/React 渲染永远用文本节点，绝不拼 innerHTML。

### P2-3 `/proc` 实现与实机验证补充

- 如果实机发现 SteamOS `/proc/<pid>/environ` 在 Proton/Wine 下只对部分进程可读，可将 `game_running_check="unavailable"` 做成 UI 可见状态；考虑额外读 `/proc/<pid>/exe`/`cwd` 或 `/proc/net/tcp` 等只读手段作辅助，但不得为了检测引入 root/ptrace/命令注入。把“实机实测哪些进程带 `SteamAppId`”写入 research 证据。
- 检测失败原因的日志只写枚举码，不写进程 cmdline/environ 敏感内容。

### P2-4 RFC 文案/接口一致性修订

- §4.2 的 `get_upload_session()` 与 §6 的 `get_upload_status()`/`start_lan_upload` 返回值需统一：明确哪个 RPC 返回 URL/QR（建议仅 `start_lan_upload` 返回，`get_upload_status`/`get_overview` 永不返回 token/URL/QR，只返回 `has_active_session`、剩余秒数、状态）。
- §5.3 第一段写“apply/rollback/recover 前检测”，末句只写“硬拒 apply/rollback”；按 P0-4 统一。
- §4.4 写“若为非法 ZIP（`ArchiveError`）”，实际 `inspect_archive` 返回 dict（见 P1-1）；按实际 API 改写。
- §5.5 “或用反向解码器验证”改为“独立参考实现/标准向量 + 反向解码仅作辅助”；否则容易把自证当外证。
- §7.2 测试清单补充：Host/Origin/绝对 URI/CSP 头/日志无 token/并发慢连接/停止中断上传/配额/single_use=false 多文件配额/confirm_token 过期重放/`recover_all` 跨 AppID 运行与 unavailable/合法 manifest+额外 dll/外部与根清单优先级/QR 独立向量等。

### P2-5 真实 Deck 上的最小验收口径（离线之外）

离线阶段可以接受“后端模块无 Decky 依赖的单测全绿 + 纯 Python 模拟 HTTP/QR 测试通过”，但必须在 RFC 明确**未验证项**：Decky v4 插件实际加载、`main.py` 生命周期 `_unload/_uninstall` 顺序、QAM 前端渲染/滚动/暗色面板二维码可扫、`SteamClient.System.RegisterForOnSuspendRequest` 需实机触发、Deck 休眠唤醒 socket 关闭、手机真实 Wi-Fi（含 Meta 虚拟网卡禁用/启用）上传。上述全部通过前只能写“Phase 1B 离线核心与安全单测通过”，不能写成“Decky 插件/LAN 上传已交付”。

---

## 5. 建议的最小修订优先级

1. **先改契约文本**：P0-1（confirm_token）、P0-2（Host/Origin/路径）、P0-3（HTTP handler/日志/连接/停止）、P0-4（运行检测 fail-closed 覆盖 recover）。
2. **再改实现前置事实**：P1-1（classifier 返回结构/traits）、P1-2（配方优先级）、P1-3（上传提交/配额）、P1-4（明文威胁模型）、P1-5（QR 方案）、P1-6（依赖锁定与构建门禁）、P1-7（asyncio 阻塞）。
3. **合并后再进行**：DSH 终验（离线测试 + 静态安全清单 + 真实 Deck 实机加载/LAN/休眠/扫码）；在此之前不建议对外宣称 Phase 1B 达到发布级安全。

---

## 6. 本轮复审未做的事

- 未运行仓库全量测试（本轮只做了只读源码核对与临时内存/临时目录的分类器最小验证；临时文件已由 `TemporaryDirectory` 自动删除）。
- 未修改任何源码、配置、Git 索引/提交；未写除本文件以外的仓库文件。
- 未在 Steam Deck 上做运行时验证；Decky v4/Python 3.14 的结论来自现有文档、官方 release/template/npm 元数据与源码类型，需在实机门禁中最终确认。
