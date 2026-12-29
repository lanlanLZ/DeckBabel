# A 类真实发布包：只读核验与外部严格配方基线

> 日期：2026-12-29（HKT）
> 范围：本地工作区 `游戏汉化/01_发布包` 中 A 类真实 ZIP，以及 `03_项目` 内随项目保存的原版备份/说明；Gemini 本轮只读复核建议作为后续交叉审阅输入。
> 原则：没有修改真实游戏、Steam、系统目录或运行任何作者 `.bat/.ps1`；所有 `apply`/`rollback` 只在 `tempfile` 沙箱中执行；仓库只保存路径、动作与哈希，不保存任何补丁/译文/游戏字节，不提交、不推送 Git。

## 1. 结论摘要

> 时效说明：§1–§9 是 2026-12-29 15:05 HKT 前的中间快照（当时 4 个配方、87 项测试）；**最终状态以 §10 为准**：Tales 第 5 个严格配方已补齐，PC 与 Steam Deck/SteamOS 均 89 项测试，Deck 0 skipped。Steam Deck 实机验证材料已由 Gemini 于 15:15 HKT 完整读取并写出静态复核报告：通过（Approved，无 P0/P1，5 条非阻塞备忘），详见 `docs/gemini-code-review-phase1a-deck-validation.md`。

1. A 类真实归档全部可由现有 `inspect` 正常读取；补丁载荷合计 **171 个新增/替换文件**，每个都写入了 SHA-256。
2. 已生成并接入 **4 个严格外部配方**（覆盖 SnowBot、ASAMU、Scheherazade 主包、Scheherazade FixPack）。全部未使用 `allow_unknown_original`，所有 `replace_file` 都带 `expected_original_sha256`。
3. **Tales of Maana: Lucy 尚未生成严格配方**：真实 ZIP 的 67 项 `SHA256SUMS.txt` 全部与归档内补丁产物一致，但这些哈希是新补丁产物的哈希，不能替代 57 个 `game/tl/zh/**/*.rpy` 原版目标的哈希。本地无该游戏安装，也没有原版 `tl/zh` 备份；按 fail-closed 约定不伪造、不放宽。
4. 全量自动化测试从 74 项增加到 **87 项全部通过**（Windows / Python 3.12，31.688 秒；其中真实发布包可选回归 9 项）。真实包 sandbox 的 `apply → status → rollback` 全链路均已跑通并通过独立哈希复核；本报告初版为 83 项，随后按 Gemini 收口建议补了 3 项低风险加固与 4 项回归，见第 9 节。

## 2. 真实归档元数据

体积单位为字节；`ZIP SHA-256` 对完整归档文件计算；`条目` 为 ZIP 中非目录条目数（与 `dsh-data-audit.md` 的目录计数口径可能差 1，例如主包为 160 个非目录条目）。

| 项目 | 归档 | ZIP 字节 | ZIP SHA-256 | 非目录条目 | 解压合计字节 | 配方载荷 |
|---|---|---:|---|---:|---:|---|
| SnowBot | `SnowBot汉化补丁_v1.0.zip` | 22,568,216 | `d0efa02d6bc70d50395baea566a4fcf35d601710e7c0b3f67f44ec2c3332dc5d` | 4 | 35,569,712 | 1 个 add，35,562,703 B |
| ASAMU | `ASAMU_简体中文完整汉化_v1.3.1.zip` | 65,995,894 | `df138ac5d439ced5215da9ee53c09bb9fa750b984ac39765e5112289d941f43a` | 17 | 71,587,619 | 11 个 replace，71,571,674 B |
| Scheherazade 主包 | `Scheherazade_CN_v1.0.zip` | 17,495,029 | `71d656811732bc599c85461c75a860d6c50ea282248a614f14ddfbd476c1f247` | 160 | 33,291,773 | 154 个 add，33,278,346 B |
| Scheherazade FixPack | `Scheherazade_FixPack_v1.0.zip` | 337,966 | `5c46ed22b4ce902b11b40b3ee409a0265be48bad9d75e996711d82c0e03464fc` | 21 | 378,801 | 5 个 add/replace，116,084 B |
| Tales of Maana | `TalesOfMaana-Lucy_CN_TextFix_v1.2.zip` | 1,869,167 | 未入配方（见下） | 68 | 3,163,902 | 60 个 game 文件，未生成严格配方 |

配方文件的 SHA-256（便于后续审阅固定版本）：

- `snowbot.zh-cn.v1.0.sd-patch.json`：`4af47e8e583aeb085d194b11314bbcbb55787256459231f34d1643cc9042e03c`
- `asamu.zh-cn.v1.3.1.sd-patch.json`：`0f25346a091258b4dac632c0828e7b4ab215951d72c4860da7f5ce9954cce99c`
- `scheherazade.zh-cn.v1.0.sd-patch.json`：`fef20ef06dedce6d583b00d901aae9d2c920eaa0ff6bb6898bb78159d34bf7a9`
- `scheherazade-fixpack.v1.0.sd-patch.json`：`4a69969f32cfadd29dbdcff83561852cadaf758d2c903b44e9afff71b0a5e7b7`

逐文件的新/原版 SHA-256、来源 ZIP 内路径与目标相对路径以四个 JSON 为唯一事实源；完整路径前缀均为归档内相对路径，不含本机绝对路径。

## 3. 逐项目核验

### 3.1 SnowBot（AppID 4243940）

- ZIP 含 4 个文件：`SnowBot_zh_P.pak`、安装/卸载 bat、使用说明；配方只登记真正的补丁载荷 `SnowBot_zh_P.pak`，不碰脚本。
- 新增文件目标 `SnowBot/Content/Paks/SnowBot_zh_P.pak`，新 SHA-256 `980a0ef010291be3e39d3d60b3f00fcb8a81740ecdaf80be6730da3ad038a733`。
- 原版哈希需求：**0 个**（纯新增）。前置条件仅 `dir_exists SnowBot/Content/Paks`。
- 真实包临时沙箱：`dry-run → apply → status → rollback` 通过；回滚后新增 pak 不存在。

### 3.2 ASAMU（A Story About My Uncle，AppID 278360）

- 真实包 17 个条目：11 个补丁载荷 + `manifest.json` + README + 安装/卸载脚本等；归档内 `manifest.json` 的 11 项 size/MD5 与真实载荷逐项一致（0 差异）。
- 目标映射：`ASAMU.int` → `ASAMU/Localization/INT/ASAMU.int`；其余 10 项（8 张 Maps 的 `_LOC_INT.upk` + `Startup.upk` + `Startup_LOC_INT.upk`）→ `ASAMU/CookedPC/<归档相对路径>`。这是最容易写错的真实边角之一。
- 原版哈希：**11/11 齐备**，来自本地作者项目 `03_项目/ASAMU/01_原版备份` 的 `_backup_INT/ASAMU.int` 与 `_backup_poc/<basename>`；只使用与 11 个目标对应的备份，不碰其他多余备份。
- 边界：这些备份是作者工作区随包保存的原版文件，不是从当前 Steam 服务器重新取得的原版；若用户游戏版本哈希不一致，`dry-run`/`apply` 会 fail-closed。后续若要求与最新正版一致，仍需在合法正版游戏文件上复核。
- 真实包临时沙箱：11 个替换、状态检查、回滚均通过；故意改坏一个原版文件的 `dry-run` 被拒绝，错误码为 `ORIGINAL_HASH_MISMATCH`，目标文件保持原样。

### 3.3 Scheherazade 主包（AppID 334850）

- 真实归档 160 个非目录条目中，可安装载荷为 154 个：150 个 `game/tl/chinese/*.rpy` + `game/fonts/cn.ttf` + `game/fonts/cn_bold.ttf` + `game/zz_cn.rpy` + `game/zz_cn_patterns.rpy`。原版哈希需求 **0 个**（全部为新增文件）。
- 安装模型：154 个 `add_file` 后，仅清理作者声明且由本次新增 `.rpy` 编译产生的 `game/zz_cn.rpyc`、`game/zz_cn_patterns.rpyc` 两个旧缓存（`cache_of_source: true`）；不碰 exe/rpa/存档/成就。
- 真实包临时沙箱：全部 154 个写入文件的 SHA-256 与配方逐项一致；两个旧缓存被备份后移除；回滚后 154 个新增文件全部消失、两个旧缓存恢复原字节。`status` 无外部改动。

### 3.4 Scheherazade FixPack（AppID 334850）

- 真实归档 21 个非目录条目；用于安装的 5 个载荷：3 个 `replace_file`（`end_interview.rpyc`、`inspirations.rpyc`、`stats.rpyc`，目标 `game/<同名>`）+ 2 个 `add_file`（`game/zz_fix.rpy`、`game/zz_display.rpy`）；另清理 2 个旧缓存 `game/zz_fix.rpyc`、`game/zz_display.rpyc`（`cache_of_source: true`）。
- 3 个原版文件字节直接来自包内 `original/game/`；包内 `SHA256SUMS.txt` 20 项（排除自身）与真实 ZIP 内文件逐项一致。配方对这 3 个目标写入了原版与新文件双向 SHA-256。
- 真实包临时沙箱：替换、新增、删旧缓存、状态检查、回滚均通过；回滚后 3 个原版字节恢复、2 个新增移除、2 个旧缓存恢复。
- 与主包互相独立但 AppID 相同：若在同一次真实测试中先后安装，需要为两者分别准备独立 state（或先回滚前者），不能把两份配方当成同一个受管事务。

### 3.5 Tales of Maana: Lucy（AppID 2461990）——MISSING，不硬凑

- 真实 ZIP 有 68 个非目录条目，`SHA256SUMS.txt` 登记 67 项，逐项与归档内补丁产物一致。归档 `game/` 下共有 60 个文件（57 个 `game/tl/zh/**/*.rpy` + 2 个字体 + `game/zz_cn_font.rpy`）。
- 安装脚本要求目标游戏具备 `game/tl/zh`，先备份整个目录，然后用 57 个新 `.rpy` 覆盖/写入、新增字体和 `zz_cn_font.rpy`，再删除同名旧 `.rpyc`。其中 57 个 `game/tl/zh/*.rpy` 是需要原版字节才能严格校验的替换目标；本地归档只有**新补丁**，`03_项目/TalesOfMaana` 的 `patch/` 和中间数据同样只有新译文/新产物，没有原版 `tl/zh` 文件或原版哈希清单。
- 本机已确认 `D:\Steam`、`E:\SteamLibrary` 的已安装清单中不含 AppID 2461990 及另外三个 A 类游戏，因此不能从本机正版安装读取原版哈希。
- 因此本阶段 **不给 Tales 伪造 `expected_original_sha256`，也不设置 `allow_unknown_original: true` 压进配方**；`inspect` 无外部 manifest 时按预期返回 `NEEDS_MANIFEST` / `MANIFEST_REQUIRED`，且静态测试断言仓库不存在悄悄宣称支持 AppID 2461990 的严格配方。
- 解决路径：用户于 2026-12-29 选择 **只读采集正版原版哈希**（前轮向用户呈报的选项 B）：授权 DSH 从正版游戏安装目录只读读取原版 `game/tl/zh/**/*.rpy` 字节并计算 SHA-256，之后补成带原版哈希的严格配方；**不采用**“允许未知原版哈希”或 `allow_unknown_original: true`。DSH 不得向游戏目录写入任何字节；在实机只读采集完成前保持缺口可见。

## 4. 作者自检清单与外部交叉核对

| 项目 | 作者提供的校验材料 | DSH 只读结果 |
|---|---|---|
| ASAMU | 归档内 `manifest.json` 的 11 项 size + MD5 | 11/11 一致，缺失 0 |
| Scheherazade FixPack | 归档内 `SHA256SUMS.txt` | 20/20 一致，缺失 0 |
| Tales of Maana | 归档内 `SHA256SUMS.txt` | 67/67 一致，缺失 0，无未列出的额外载荷 |
| SnowBot | 无独立哈希清单 | 真实 pak 35,562,703 B，新 SHA-256 已登记 |

这些只证明**归档自洽与作者清单一致**，不等价于补丁在未安装的具体正版游戏上一定适用；后者仍依赖原版哈希/版本检查和实机验证。

## 5. 真实包临时沙箱回归

新增 `tests/test_real_archives_optional.py`：

- 常驻静态检查 2 项：配方集合/动作数/无绝对路径、严格字段（无未知原版放行）、Tales 不被静默纳入。
- 可选真实归档检查 7 项：4 个正例 `inspect`；B/C/D 与未给 manifest 的 A 类拒绝矩阵；SnowBot/ASAMU/Scheherazade 主包/FixPack 全生命周期；ASAMU 错误原版 fail-closed。
- 所有写操作只在 `tempfile.TemporaryDirectory` 生成的测试目录中进行；真实商店目录只读。缺少真实发布包目录时相应测试整体 `skip`。

运行命令（仓库根目录）：

```powershell
$env:PYTHONIOENCODING = "utf-8"
python -m unittest discover -s tests
```

本机结果（最终加固与复核跟进后）：**Ran 87 tests in 31.688s — OK**。此前 Phase 1A 基线为 74 项；本轮新增 2 项静态 + 7 项真实归档可选回归 + 4 项低风险加固回归，合计 87 项。

## 6. 本机实测耗时（CLI 子进程 wall time）

原始记录来自 Windows 本机单次运行：每次都是独立子进程 `python -m cli`，包含 Python 启动、ZIP 校验与 I/O，不包含先将原版文件铺入沙箱的时间。数值只用于定位是否存在数量级问题，不是跨机器性能承诺。

| 配方 | dry-run | apply | rollback（purge） |
|---|---:|---:|---:|
| SnowBot（35.6 MB 新增） | 0.589 s | 1.139 s | 0.190 s |
| ASAMU（71.6 MB，11 替换） | 0.981 s | 2.694 s | 0.679 s |
| Scheherazade 主包（33.3 MB，154 新增） | 0.616 s | 3.491 s | 0.722 s |
| Scheherazade FixPack（116 KB） | 0.176 s | 0.260 s | 0.245 s |

观察：ASAMU 的 71.6 MB 解密/校验加事务落盘未出现此前担心的数十秒级退化；四组真实包当前的表现均在本机可接受范围内。但真实 Steam Deck 的 eMMC/microSD、exFAT/FAT32 权限、低内存与 Decky 运行时仍未实测。

## 7. 发现与未验证边界

- **ASAMU 路径映射不是简单递归 `files/`**：`ASAMU.int` 要落到 `ASAMU/Localization/INT/`，其余才是 `ASAMU/CookedPC/`；配方已显式映射，并加入 ASAMU.int 大小（原版 31,296 B）与哈希断言。
- **Scheherazade 两个包不能混作同一事务**：FixPack 独立替换 3 个原版 rpyc，主包是纯新增；同一 AppID 需要分开状态，避免误以为可一键同时管理。
- **Tales 是严格配方的真实缺口**：现有真实包/作者备份只覆盖其他三项；必须拿到原版哈希或用户明确宽松授权后再补，不能用"补丁 SHA256SUMS 全部通过"掩盖。
- **未验证 / 不外推**：没有 Steam Deck/SteamOS 实机，未在 Linux 文件系统上跑真实包，未操作真实 Steam 游戏安装；ASAMU 原版备份未重新从 Steam 下载核对；未统计全社区格式分布；未执行任何作者安装脚本。
- 这些配方只是 Phase 1A 的本地离线验证资产，不是面向最终玩家的发布物，也不是对真实修改的安全承诺。

## 8. 建议用户确认的最小两问

1. **目标硬件**：是否有 Steam Deck 实机可用于后续真实验证？如有，目标 SteamOS 版本、Decky 版本、游戏安装盘（内置/microSD）是什么？
2. **Tales 原版哈希缺口**：默认建议采用 A——只用已存在的作者原版备份/可核验正版文件补哈希，暂时把 Tales 标为 MISSING；如选择 B，请明确授权从你已安装的正版游戏目录只读计算哈希，或接受 `allow_unknown_original` 的宽松风险。另请确认是否现在进入 Phase 1B 设计（而非直接编码）。

## 9. 收口后的 3 项低风险加固（2026-12-29）

依据 `docs/gemini-code-review-phase1a-final.md` §4.1，只动了以下低风险纵深防御点，不改变 manifest 格式或正常功能：

1. `core/archive_zip.py`：聚合压缩比检查去掉 `total_compressed > 0` 旁路；伪造 central directory 使多个成员 `compress_size=0` 时，分母取 `max(total_compressed, 1)` 并触发 `ARCHIVE_RATIO_TOO_HIGH`。新增 1 项伪造头回归。
2. `core/tx_engine.py`：`planned_dirs` 记录每个新建目录的原始大小写；同一 recipe 内仅大小写不同的新建父目录在 `dry-run` 阶段直接报 `TARGET_CASE_COLLISION`，不再等到 `apply`。新增 1 项回归。
3. `core/state_store.py`：非数字、非正或布尔 `appid` 统一包装为 `InvalidStateError`（覆盖 `state_path`/`pending_for_app` 等入口）；`read_journal_file` 严格只按 `b"\n"` 分隔记录，`\r\n` 仍被 JSON 空白容忍，其他控制字符不再被误当换行。新增 2 项回归。

测试数由 83 增至 87。Gemini 完整读取 `research/phase1a-hardening-bundle.md`（684 行）后写出 `docs/gemini-code-review-phase1a-hardening.md`：**通过，未发现新引入的 P0/P1，3 项加固与 4 项回归均被静态确认有效**。

Gemini 的非阻塞微观察 1（`TransactionEngine.recover()` 的 appid 过滤）经 DSH 核实属实：原第 785 行仍是裸 `int(ev[0].get(...))`。已在 `core/tx_engine.py` 的 `recover()` 中改为指定 `appid` 时直接调用 `self.store.pending_for_app(appid)`，复用 `_validated_appid()`；并在 `tests/test_security_regressions.py` 补了“坏 appid journal 触发 `InvalidStateError`”和“未终止尾部含 `\r`/`\x0b` 仍被忽略”两项边角断言。该后续小改不在 Gemini 本次审阅的材料快照内，由 DSH 自测；最终全量 **Ran 87 tests in 31.688s — OK**。

## 10. Steam Deck 实机只读基线（2026-12-29，选项 B 已完成）

用户确认有 Steam Deck 实机、选择选项 B（只读采集正版原版哈希）且暂不启动 Phase 1B。环境通过免密 SSH 只读取得（脱敏记录见 [`deck-readonly-baseline-2026-12-29.json`](deck-readonly-baseline-2026-12-29.json)）：

- SteamOS 3.9.10（BUILD_ID `20261217.1`），Python `3.14.6`，`/home` 所在 `/dev/nvme0n1p8` 为 `ext4`；Decky Loader 服务为 active。SSH 只用于只读命令与后续临时目录验证，未使用 `sudo`。
- 正版游戏都安装在 `/home/deck/.local/share/Steam/steamapps/common`。只用 `os`/`hashlib` 在 Deck 上读文件算哈希，**没有把原版文件复制回仓库**。
- **SnowBot / 4243940**（buildid `21982316`）：`SnowBot/Content/Paks` 存在，补丁新增目标 `SnowBot_zh_P.pak` 不存在；基线干净。
- **ASAMU / 278360**（buildid `1822049`）：11 个替换目标全部存在且 SHA-256 与严格配方 `expected_original_sha256` **11/11 一致**；此前来自 `03_项目` 作者原版备份的哈希得到当前 Steam 正版逐字节确认。
- **Scheherazade / 334850**（buildid `988826`）：FixPack 的 3 个原版 `.rpyc`（`end_interview`、`inspirations`、`stats`）SHA-256 **3/3 一致**；主包 154 个新增目标、FixPack 2 个新增目标、4 个 `.rpyc` 缓存目标在基线中均不存在。
- **Tales of Maana: Lucy / 2461990**（buildid `18950810`）：已安装目录 `TalesOfMaana-Lucy` 同时含 `.sh` 与 `.exe` 且 `lib` 同时有 `py3-linux-x86_64`/`py3-windows-x86_64` 目录；`game/tl/zh/**/*.rpy` 恰为 57 个，与补丁替换目标 **57/57 一一对应**（无缺失、无额外）；`game/options.rpy` 为 8,367 B、SHA-256 `c25060340a77e77eb88c26c219a9bcbe62bf241e8e289107dddb8127dec45967`、`utf-8-sig` 解码且含 `define config.version = "0.7-beta"`；未见 `_cn_patch_installed.txt`、`_cn_patch_backup`、`game/zz_cn_font.rpy` 或补丁字体，已有 57 个同名 `.rpyc` 缓存。

据此生成第五份严格配方 `tales-of-maana.zh-cn.v1.2.sd-patch.json`（118 动作：57 个 `replace_file`（均带 Deck 原版 SHA-256）+ 3 个 `add_file`（2 个字体、`zz_cn_font.rpy`）+ 58 个 `remove_if_exists`/`cache_of_source`；前置条件校验 `game/options.rpy` 哈希与版本串）。没有任何 `allow_unknown_original`。

测试侧同步更新 `recipes/a-class/README.md` 与 `tests/test_real_archives_optional.py`：原先“Tales 无原版哈希时必须拒绝”的常驻断言改为严格配方完整性断言；新增设置 `STEAM_DECK_L10N_REAL_STEAM_COMMON` 才启用的只读原版比对与「把已安装 Tales 原版目录复制到临时 Sandbox 后跑补丁生命周期」两项测试。至此上述第 7 节“未验证 / 不外推”中的本地缺口只对应历史快照。

SteamOS 3.9.10 实机（ext4 临时目录）随后运行全量 **89 tests OK in 47.870s（0 skipped）**，覆盖真实包 inspect、ASAMU/FixPack/Tales 真实原版沙箱生命周期与回滚、ASAMU 错原版 fail-closed、非 A 类拒绝；测试前后只读原版探针输出逐字节一致。环境、执行方式、日志与清理记录见 [`deck-steamos-validation-2026-12-29.md`](deck-steamos-validation-2026-12-29.md)。此结果不等同于真实游戏安装、游戏启动或 Decky UI 验收。
