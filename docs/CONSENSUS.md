# 共识记录：Steam Deck 汉化补丁适配与部署项目

> 日期：2026-12-28  
> 性质：**历史共识记录（保留方案阶段原貌）**。文中所提早期过程稿（`draft-gemini-v0.1.md`、`rfc-v0.2.md`、`dsh-review-round1.md`）仅留本地归档，未纳入公开仓库。  
> 参与方：用户（发起人与最终拍板人）、DSH（本地数据核查、安全边界、事实校验）、Gemini 桌面端（初稿、产品/架构方案、独立复审与修订）  
> 定稿：[`RFC-0001-steam-deck-l10n-adapter.md`](RFC-0001-steam-deck-l10n-adapter.md)（47,520 字节、496 行，公开入库脱敏版 SHA-256 `b12f1754fd18217b7e66a5e670b872e8de9c88fa4222b3f22f229384d4cacdb4`）  
> 依据：[`research/dsh-data-audit.md`](../research/dsh-data-audit.md)，以及仅留本地归档、未纳入公开仓库的过程稿 `docs/draft-gemini-v0.1.md`、`docs/rfc-v0.2.md`、`docs/dsh-review-round1.md`

## 1. 已经达成的共识（无保留事实分歧）

1. **项目定位**：做一个独立的 `steam-deck-l10n` 开源工具项目，免 root、不修改 SteamOS 根分区/Steam 配置，核心用 Python 标准库实现；“工具与数据解耦”，站点/汉化库只提供数据，不把远程网页或任意脚本当可执行来源。当前只落地在独立项目目录，不修改四个既有仓库、不安装 Decky 插件、不推送 GitHub。
2. **本地数据事实**：公开索引 12 项目 + 索引外新增 BrainBread2（第 13 项，仅创意工坊）；本地 13 个归档的 ZIP Deflate/Store 与非 ASCII UTF-8 flag 均已核对。初稿把 35MM/AfterHours、AlchemistsCastle/BeatTheGame/KOPP1 归 T1 的分类错误已撤回，采用互斥 A/B/C/D：
   - A 纯数据：SnowBot、ASAMU、Scheherazade、Tales of Maana（4/12）；
   - B 专用二进制补丁：35MM、AfterHours（2/12）；
   - C 代码级/运行时注入：AlchemistsCastle、BeatTheGame、KOPP1（仅内部样本）、ShellShockLive（4/12）；
   - D 无成品/外部工坊：Vermintide1（无 Release）、Vermintide2（需外部 Skip Intro 工坊缓存）——即 2/12；
   - 外部工坊：BrainBread2（不计入 12 项）。
3. **v0.1 冻结范围**：仅 A 类四项目的离线核心 `core/ + cli/`：ZIP Deflate/Store、显式 `sd-patch.json`、声明式 `add_file / replace_file / remove_if_exists`、单 AppID 单补丁、WAL+fsync+同目录临时文件+备份+幂等 recover/rollback、dry-run/apply/status/inspect。只有 `--game-dir`/只读 Steam 库发现，不根据无清单压缩包猜路径写盘。
4. **安全红线**：v0.1 不执行任何 `.ps1/.bat/.exe/JSGME`，不跑 Wine 安装器，不做 B 类二进制差分、DLL/程序集替换/代理注入或 BepInEx；不写启动项、字体/`user.reg`、Steam 配置、`/usr`，不申请 root，不提供反作弊绕过，不接远程 recipe/订阅源。B/C/D 与 BrainBread2 只做只读诊断并给出拒绝原因。
5. **声明式 manifest 与事务契约**：逐文件原/新 SHA-256、未知字段/危险扩展名/危险路径一律拒绝；路径以 `Path.relative_to` 边界、逐组件拒绝 symlink；临时文件必须在目标同目录；备份、临时文件、目录元数据按 WAL 顺序 fsync 后才能替换；写前重验所有目标；异常/任意步 SIGKILL 后 recover 幂等回到事务前；默认保留备份至显式清理。
6. **范围节奏**：路线图为 Phase 1A（离线 core+cli）→ Phase 1B（Decky Game Mode 薄壳 + 最小 LAN 上传）→ Phase 2（纯 Python 移植 35MM/AfterHours，按需格式/字体）→ Phase 3（高风险 C 类实验、可选 recipe 源/签名/角标/Decky Store）。媒体/市场占比、Steam CEF 启动项、Decky 运行时、Proton 字体重置等未实机项目保持 `[未验证]`，不写成承诺。

## 2. DSH 对 Gemini 四项保留意见的最终回应

| Gemini §7.2 意见 | DSH 最终回应 |
|---|---|
| 1. 备份默认放 Steam 库同卷隐藏私有目录，异常再回退用户目录 | **接受其工程理由，双方共同建议**：内置 64GB 盘可能放不下大型备份，同卷也方便 TF 卡随卡迁移。定稿保留 `<steam_library>/.steam-deck-l10n-backups/<appid>/<patch_id>/` 优先，权限/文件系统不支持或用户显式指定时回退 `~/.local/share/steam-deck-l10n/backups/`；无论落位何处，备份完整 fsync 前不得改目标。最终默认值仍由用户拍板。 |
| 2. `.rpyc` 缓存动态生成，固定写死原哈希过严 | **接受并已写入定稿 schema**：普通删除仍须 `expected_original_sha256`；仅严格 `.rpyc` 白名单且同 recipe 写入对应 `.rpy` 时允许 `cache_of_source` 指向该 `.rpy`，仍先备份后删并显示预览。不得泛化成任意 `allow_unknown_original`。 |
| 3. 不应无条件下发 `_cn_patch_installed.txt` | **接受**：工具状态由 `state/<appid>.json` 管理；仅当 recipe 作者需要兼容 PC 版脚本互锁时显式加入 `add_file` 并在回滚清理。Tales 示例默认不强制写；是否保留仅作为 recipe 注释。 |
| 4. LAN 上传应列为 Phase 1B 第一优先独立安全项；无清单只读诊断有用 | **接受**：目标“不切桌面模式”必须包含不切桌面就能传包，所以 Phase 1B 的第一个独立安全评审项是带高熵 URL token、绑定最小接口、流式限长、单次/超时/休眠即关停的最小 LAN 上传；`inspect` 允许无清单只读诊断但绝不自动写盘。 |

## 3. DSH 最终机械修订（对 Gemini v0.2）

Gemini 的 `rfc-v0.2.md`（44,470 字节、478 行，SHA-256 `e268146b70a37f35cc8139692b48e1354e3f073e74ebd508df995aa69968789a`）已完整读取。DSH 对 A 类归档逐项复核后只做以下事实/一致性机械修订，写入终稿并保留原 v0.2：

1. 增加 `dir_exists` 前置条件（SnowBot 示例原用 `file_exists` 指向目录，类型不匹配）。
2. recipe 的 `source` 改为 ZIP 内实际条目带顶层目录（SnowBot/Tales/FixPack），ASAMU 无顶层目录保持不变；示例 notes 标明布局假设。
3. Scheherazade 示例纠正为 FixPack：原脚本删除 `zz_fix.rpyc`、`zz_display.rpyc`，不是主包的 `zz_cn.rpyc`；新增 `cache_of_source` 示例。
4. 把已接受的 `cache_of_source` 受限语义并入正文规则；文末记录修订摘要。

除这些外，架构、范围、安全边界、路线图与 Gemini 的保留意见没有被 DSH 改写。双方在方案内容上已收敛；最终文本以 [`RFC-0001-steam-deck-l10n-adapter.md`](RFC-0001-steam-deck-l10n-adapter.md) 为准。

## 4. 仍需用户拍板的事项

| # | 待拍板 | 双方共同建议 |
|---|---|---|
| 1 | 是否有 Steam Deck 实机可测（以及 SteamOS/Decky 分支版本） | 有实机则 Phase 1A 后做 Phase 1B；没有则先交付纯离线 core+cli 与夹具测试，不宣称已适配实机 |
| 2 | 是否现在开始实现 Phase 1A，及后续是否发布 GitHub 仓库 | 先把本 RFC 当作独立项目立项文档；用户确认后再建代码仓库/实现；未授权前不推送 |
| 3 | 是否接受 v0.1 冻结为 A 类四项目离线核心 | 推荐接受；高风险 DLL/BepInEx/二进制补丁后置，不与首版混做 |
| 4 | 备份默认落位（同 Steam 库卷隐藏目录 vs 用户数据目录） | 双方倾向同 Steam 库卷隐藏私有目录 + 权限异常回退，最终由用户选 |
| 5 | 是否采用受限 `cache_of_source` 清理 `.rpyc` | 双方推荐采用；否则玩家本地动态生成的 `.rpyc` 需按版本逐个登记哈希，维护脆弱 |
| 6 | 是否把最小 LAN 上传列为 Phase 1B 第一优先并先完成独立安全评审 | 双方推荐是；否则 Game Mode 仍要切桌面取包，不满足核心体验 |

## 5. 下一步（方案阶段记录；其后用户已批准开始 Phase 1A，见下方进度）

- **未开始编码**：本阶段只产出方案与数据核查，没有安装 Decky 插件、没有修改游戏/Steam/系统、没有创建新 Git 仓库或推 GitHub。
- 用户确认拍板项后：按 RFC §6 Phase 1A 先实现 `core/ + cli/`，补齐 A 类缺失的原版文件哈希并制作脱敏回归夹具；之后按 Phase 1B/2/3 的验收门槛独立推进。

### 2026-12-28 进度更新

- 用户确认同意按 RFC 推进并要求先搭框架；Phase 1A 离线 `core/ + cli/` 已开始实现并形成可运行骨架（`inspect/dry-run/apply/status/rollback/recover`）。
- 当时 62 项自动化测试通过（合成夹具；Windows 本机），详见根目录 [README.md](../README.md)。
- 仍未安装 Decky、未修改 Steam/游戏/系统、未创建远端 Git 仓库或推送；A 类真实脱敏夹具与真实原版哈希仍是后续工作。
- 实机前必须保留的未验证项：SteamOS/Decky Python 版本与 runtime 目录升级持久性、TF 卡文件系统/挂载、游戏进程检测、Steam 原生/Proton 判定、LAN Socket 休眠行为、Steam CEF 启动项、Proton 前缀字体重置、全网补丁格式分布。

### 2026-12-28 Phase 1A 独立复核与修复进度

- 用户已批准开始实现 Phase 1A；上表第 2 项“是否现在开始实现 Phase 1A”已由用户授权解决，其余实机/默认落位/LAN 等待用户拍板项不变。
- A 类四项目已转为**合成回归夹具**（SnowBot 纯新增、ASAMU 覆盖备份、Scheherazade FixPack 文本+缓存清理、Tales 文本/字体+版本前置条件），不是真实游戏二进制；新增断电/并发/外部改动/回滚安全用例后达到 68 tests OK。
- Gemini 对带行号的 Phase 1A 源码/测试包完成独立复核：[`gemini-code-review-phase1a.md`](gemini-code-review-phase1a.md)，结论 **Conditional Hold**，提出 1 个真实 P0（共享新父目录重复创建）与 6 个 P1（目录链校验与意图/WAL、purge_backup 目录链接、大小写碰撞、禁传扩展黑名单、inspect 退出契约、并发目录误删）。
- DSH 已修复 P0 与 P1 全部，并顺手完成 buildid 警告契约、聚合 ZIP 比率、file_contains 大小上限、restore 临时清理、保留设备名/双向控制符校验与测试卫生；逐项证据见 [`dsh-fix-round1.md`](dsh-fix-round1.md)。当前 **74 tests OK**（最新实跑），仍为合成夹具，未在 Steam Deck / 真实游戏上验证。
- 下一步：请 Gemini 对修复收口复核；不阻塞的 P2 纵深项已明确后置 Phase 1B 前，不在本版声称已解决。除已获批准的工作区文件外，未提交/推送 Git，未修改任何游戏或系统目录。

### 2026-12-29 用户决定与 Phase 1A 实机验证

- 用户确认：**有 Steam Deck 实机**，更新系统后通过 USB MTP 连接电脑并告知 SteamOS / Decky 版本；**先不进入 Phase 1B**，先把 Phase 1A 验证完。
- Tales of Maana 原版哈希缺口：用户选择 **B（只读采集）**，即授权 DSH 只读正版安装目录中的原版文件并计算 SHA-256；不采用未知原版放行，不写真实游戏/Steam/系统目录。
- Phase 1A 本地 Windows 验证已收口（87 tests OK，4 个严格真实包配方，Gemini 复核通过）；当前待办是只读查看 Deck 上的安装/文件、补采原版哈希并做 SteamOS 侧验证。
