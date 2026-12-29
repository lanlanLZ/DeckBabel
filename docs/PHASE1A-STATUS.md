# Phase 1A 当前交付状态

> 日期：2026-12-29  
> 结论：**Phase 1A 离线 `core + cli` 已完成 Windows 本地与 Steam Deck（SteamOS `3.9.10` / `ext4`）临时沙箱验证，相关静态复核均已通过。**

本阶段已完成 5 份 A 类严格外部配方、3 项低风险加固和 89 项自动化测试（Windows `OK (skipped=2)`，Steam Deck `89 tests OK`、`0 skipped`）。四款 A 类正版游戏的原版基线均通过只读核验，其中 Tales of Maana 的 57 项原版哈希已通过只读方式采集并补齐严格配方；沙箱测试前后，只读探针输出逐字节一致。目前尚未在真实游戏目录安装补丁，尚未启动游戏或验证 Decky 界面，Phase 1B 暂未启动。

## 已交付内容

- 最终方案：[RFC-0001-steam-deck-l10n-adapter.md](RFC-0001-steam-deck-l10n-adapter.md)。
- 共识记录：[CONSENSUS.md](CONSENSUS.md)（早期协作记录与过程草稿仅留本地，未入公开仓）。
- 实证基线：[dsh-data-audit.md](../research/dsh-data-audit.md)、[deck-readonly-baseline-2026-12-29.json](../research/deck-readonly-baseline-2026-12-29.json)。
- 纯 Python 标准库实现：`core/`（ZIP 安全、manifest v1、路径防护、Steam 库解析、状态与日志存储、事务引擎）以及 `cli/`（`inspect`、`dry-run`、`apply`、`status`、`rollback`、`recover`）。
- 自动化测试：`tests/` 共 **89 项**。Windows / Python 3.12 为 `Ran 89 tests in 29.525s — OK (skipped=2)`（2 项依赖已安装正版目录的检查在无实机环境时自动跳过）；SteamOS `3.9.10` / Python `3.14.6` / `ext4` 为 `Ran 89 tests in 47.870s — OK`（0 skipped）。覆盖范围包括：
  - A 类四项目（SnowBot、ASAMU、Scheherazade、Tales of Maana）合成夹具的多轮安装、回滚、恢复与共享新父目录；
  - 5 个 A 类真实发布包的可选回归（`inspect`、沙箱全生命周期、错原版哈希拒绝）；设置 `STEAM_DECK_L10N_REAL_STEAM_COMMON` 时额外比对已安装正版原版哈希并跑 Tales 真实原版沙箱生命周期；缺少 `01_发布包` 时自动跳过；
  - 归档安全、压缩炸弹、符号链接、路径大小写与保留名检查；
  - manifest 严格白名单、逐文件哈希与前置条件；
  - 同目录临时文件、原子替换、备份校验、外部改动冲突、WAL 故障注入与幂等恢复；
  - CLI 端到端子进程、退出码与纯 JSON 输出。
- 外部配方：`recipes/a-class/` 下共 5 份严格清单（SnowBot、ASAMU、Scheherazade 主包、Scheherazade FixPack、Tales of Maana v1.2），仅保存路径、动作与哈希，所有真实包测试均在临时沙箱执行。其中 Tales 的 57 个原版 `.rpy` SHA-256 只读采集自 Steam Deck 正版 `0.7-beta`（buildid `18950810`），共 118 个动作、零 `allow_unknown_original`，前置条件通过 `file_contains`（`utf-8-sig`）锁定 `define config.version = "0.7-beta"` 且校验 `game/options.rpy` 哈希。相关记录见 [deck-steamos-validation-2026-12-29.md](../research/deck-steamos-validation-2026-12-29.md) 和 [deck-tests-full-2026-12-29.log](../research/deck-tests-full-2026-12-29.log)。
- 低风险加固（2026-12-29）：聚合 ZIP 压缩比在伪造 `compress_size=0` 时仍按 `max(compressed, 1)` fail-closed；同一 recipe 多个 `add_file` 新建目录大小写冲突在 `dry-run` 阶段即报 `TARGET_CASE_COLLISION`；`StateStore` 将非数字、非正或布尔 `appid` 统一包装为 `InvalidStateError`，WAL 严格按 `b"\n"` 切行；并修正 `recover(appid=...)` 的 `appid` 过滤与尾部残片边界。详见 [a-class-real-audit.md](../research/a-class-real-audit.md) §9 与 [gemini-code-review-phase1a-hardening.md](gemini-code-review-phase1a-hardening.md)。

## 独立静态复核与修复闭环

1. 依据带行号源码与测试快照 `phase1a-review-bundle.md`（3,723 行，临时材料未入公开仓），Gemini 写出 [gemini-code-review-phase1a.md](gemini-code-review-phase1a.md)（178 行、22,055 字节，公开入库脱敏版 SHA-256 `82d9131b21a0c37538c4d31774ab911b604a3bf74173141c2e7fb6eb425705cb`）：结论 **Conditional Hold**，提出 1 个 P0、6 个 P1 和若干 P2。
2. DSH 核实后修复 P0-1、P1-1～P1-6 及可顺手处理的 P2，记录见 [dsh-fix-round1.md](dsh-fix-round1.md)；新增 `tests/test_security_regressions.py` 等回归测试，首轮修复后为 74 项通过（历史节点）。
3. 第二轮审阅依据修复记录与 957 行 unified diff（`phase1a-review-fixes.diff`，临时材料未入公开仓），产出 [gemini-code-review-phase1a-final.md](gemini-code-review-phase1a-final.md)（81 行、13,624 字节，公开入库脱敏版 SHA-256 `a142a451b7dcb17f2d3f028c64b2324e1aff6dbce3f231a08323f13109ccdb0f`）：结论为**同意收口（静态审阅通过）**，原 1 个 P0 与 6 个 P1 均已闭合，未发现新引入的阻断问题；其余非阻塞 P2 与未验证项列于该报告 §4–§5。
4. 3 项低风险加固经 `phase1a-hardening-bundle.md`（684 行，临时材料未入公开仓）复核，结论见 [gemini-code-review-phase1a-hardening.md](gemini-code-review-phase1a-hardening.md)：**通过，无新增 P0/P1**，3 项加固与 4 项新增回归静态确认有效。
5. Steam Deck 实机验证材料 `phase1a-deck-validation-bundle.md`（1,714 行，临时材料未入公开仓）复核结果见 [gemini-code-review-phase1a-deck-validation.md](gemini-code-review-phase1a-deck-validation.md)（8,119 字节，公开入库脱敏版 SHA-256 `c85973a61c1a95b2967f3cac73b599363401bab54ccaeb05097fff5f03d0edda`；入库前已脱敏本机路径与临时材料链接）：**通过（Approved）**，未发现 P0/P1 阻断，并附 5 条非阻塞备忘（`options.rpy` 整文件哈希权衡、可补 Tales 真实包负例、实机原版测试需干净安装前提、临时 bundle 不入公开仓、静态检查可补本机 home 路径断言；其中新增断言已写入测试）。以上各轮复核均为纯静态审阅，未由审阅方执行测试或修改源码。

## 范围确认（2026-12-29）

- 实机测试在真实 Steam Deck 上完成（通过免密 SSH `deck@<deck-lan-ip>`，已脱敏），不以其他模拟环境替代 SteamOS。
- Tales of Maana 原版哈希缺口采用只读采集方案：只计算正版原版文件 SHA-256 以补全严格配方，不设 `allow_unknown_original: true`，不向游戏目录写入任何字节。
- 当前只推进 Phase 1A，暂不启动 LAN 上传、Decky 界面或系统集成等 Phase 1B 工作。

## Steam Deck 实机基线（2026-12-29 只读核验）

- **系统环境**：SteamOS `3.9.10`（`BUILD_ID=20261217.1`，`VARIANT_ID=steamdeck`）；Python `3.14.6`；内核 `7.2.15-valve-stable3.9-3-1-neptune-72-g113d0e79f3b2 x86_64`；`/home` 为 `ext4`（`/dev/nvme0n1p8`）；`/tmp` 为 `tmpfs`（测试未用）。Decky Loader `v4.0.0` / `plugin_loader.service` 处于 `active` 状态，仅只读确认，未做修改。
- **已安装的四款 A 类游戏**（`/home/deck/.local/share/Steam/steamapps/common`）：
  - Tales of Maana: Lucy（AppID `2461990`，`TalesOfMaana-Lucy`，buildid `18950810`）
  - A Story About My Uncle（AppID `278360`，`A Story About My Uncle`，buildid `1822049`）
  - SnowBot（AppID `4243940`，`SnowBot`，buildid `21982316`）
  - 1931: Scheherazade at the Library of Pergamum（AppID `334850`，`Scheherazade`，buildid `988826`）
- **只读原版核验结果**：
  - SnowBot：`SnowBot/Content/Paks/SnowBot_zh_P.pak` 不存在，基线干净。
  - ASAMU：11 个替换目标 SHA-256 与严格配方 **11/11 一致**。
  - Scheherazade：FixPack 的 3 个原版 `.rpyc` SHA-256 **3/3 一致**；主包 154 个新增目标、FixPack 2 个新增目标与 4 个缓存目标均不存在。
  - Tales of Maana：`game/tl/zh/**/*.rpy` 共 57 个，与补丁替换目标 **57/57 一一对应**（0 缺失、0 额外）；`game/options.rpy` 为 8,367 字节、SHA-256 `c25060340a77e77eb88c26c219a9bcbe62bf241e8e289107dddb8127dec45967`、`utf-8-sig` 可解码且含 `define config.version = "0.7-beta"`；无旧补丁标记，已有 57 个同名 `.rpyc` 缓存。
  - 原版文件字节未复制回仓库；脱敏证据见 [deck-readonly-baseline-2026-12-29.json](../research/deck-readonly-baseline-2026-12-29.json)。

## SteamOS 临时沙箱验证

- 仅将纯代码与脱敏配方（`core/`、`cli/`、`recipes/`、`tests/`，共 30 个文件、420 KiB）及 13 个真实测试 ZIP（247 MiB）临时复制到 `/home/deck/.cache/steam-deck-l10n-test/`；`TMPDIR` 指向该 `ext4` 目录，使用系统 Python `3.14.6` 运行 `python3 -m unittest discover -s tests -v`。
- 结果：**`Ran 89 tests in 47.870s — OK`，89 ok、0 skipped、退出码 0**。其中 9 个真实资产测试全部通过，覆盖 5 个真实补丁包的严格 `inspect`、ASAMU / Scheherazade FixPack / Tales 的真实原版沙箱生命周期（`dry-run` → `apply` → `status` → `rollback`）、ASAMU 错原版 fail-closed、实机原版哈希比对与非 A 类准确拒绝。
- 测试前后同一只读原版探针输出**逐字节一致**（SHA-256 `EC49CF9D78E01032BA77C638DC627D2BB7EF45D4E253B68C92507835F4D2AD1F`），确认未改动四款真实游戏目录。
- Deck 临时目录 `/home/deck/.cache/steam-deck-l10n-test/` 已在 `readlink -f` 校验精确路径后删除，本地临时传输 tar 也已清理。完整记录见 [deck-steamos-validation-2026-12-29.md](../research/deck-steamos-validation-2026-12-29.md)，原始日志见 [deck-tests-full-2026-12-29.log](../research/deck-tests-full-2026-12-29.log)。

## 尚未验证与后续边界

- **尚未完成**：真实玩家备份根长期策略定稿、Decky 插件与游戏模式 UI、LAN 上传与二维码、字体重定向、启动项修改、运行时注入。
- **尚未启动**：Phase 1B 的任何设计定稿或代码实现。
- 后续待定事项见 [CONSENSUS.md](CONSENSUS.md)（默认备份根位置、LAN 上传作为 Phase 1B 首项等）。

## 2026-12-30 真机游戏目录实装闭环验收（补充）

- 在真实 Steam Deck（SteamOS `3.9.10` / Python `3.14.6` / `ext4`）上对 **A 类全部 4 款正版游戏**（SnowBot、ASAMU、Scheherazade 主包、Tales of Maana v1.2）完成了端到端真实游戏目录闭环：自动发现 Steam 库 → `dry-run` → `apply` → 实机启动游戏确认中文显示 → `rollback` / `recover` → 二次 `dry-run` 确认恢复至干净原版基线。
- 实机运行 Ren'Py 游戏后暴露了 `cache_of_source` 派生 `.rpyc` 缓存再生导致 `status` 误报与 `rollback` 阻断的真实缺陷；已在 `core/tx_engine.py` 修复并补齐 2 项回归测试（本地全量 **91 tests OK**），且在实机上通过 `recover` 幂等恢复两款 Ren'Py 游戏至零残留。
- 详尽记录与 Phase 1B 实机摸底（Decky 目录权限、`tomoon` `198.18.0.1` 代理虚拟网卡过滤需求）见 [deck-live-game-verification-2026-12-30.md](../research/deck-live-game-verification-2026-12-30.md)。
