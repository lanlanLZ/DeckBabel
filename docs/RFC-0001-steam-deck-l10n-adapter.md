# RFC-0001（v0.2 终稿）：Steam Deck 汉化补丁确定性适配与事务引擎

> **文档状态**：v0.2 终稿。Gemini 基于 DSH [`research/dsh-data-audit.md`](../research/dsh-data-audit.md) 与本地归档的 `docs/dsh-review-round1.md` 修订形成本地归档稿 `docs/rfc-v0.2.md`；DSH 完成最终事实校验并作少量机械修订（见文末修订记录），双方共识与待用户拍板项见 [`CONSENSUS.md`](CONSENSUS.md)。  
> **前序文档**：本地归档的 `draft-gemini-v0.1.md`（原样保留，未覆盖）  
> **修订日期**：2026-12-28  
> **证据等级**：
> - `[实测]`：来自本地工作区文件、脚本与只读核查输出（未运行 Windows 安装脚本，无 Steam Deck 实机运行）。
> - `[公开文档]`：来自公开官方文档或开源仓库说明。
> - `[假设]` / `[未验证]`：尚无实机或全网抽样证据，**不作为交付承诺或市场占比结论**。

---

## 0. 文档总览：四层边界切分

本修订稿的核心改变是**从“大而全平台愿景”收窄为“可证伪、可测试的确定性第一版”**，严格区分以下四层：

| 层级 | 内容 | 是否进入 v0.1 验收 |
| :--- | :--- | :--- |
| **1. RFC 核心决策摘要** | 纯 Python 标准库核心（`core/` + `cli/`）与薄外壳解耦；免 root；零脚本执行；工具与数据解耦；显式清单驱动；拒绝默认猜根与高危注入。 | 指导全周期 |
| **2. v0.1 MVP（冻结范围）** | **仅 A 类 4 个纯数据项目**（SnowBot / ASAMU / Scheherazade / Tales of Maana）；仅 `.zip`（Deflate/Store）+ 显式 `sd-patch.json`（严格逐文件哈希与前置条件）；三大声明式动作原语（`add_file` / `replace_file` / `remove_if_exists`）；WAL `fsync` + 同目录临时文件原子替换 + 备份 + 崩溃幂等恢复；CLI `inspect / dry-run / apply / status / rollback`；每 AppID 同时仅允许 1 个受管补丁。 | **是（唯一首版验收范围）** |
| **3. 后续路线图（Phase 1B–3）** | Phase 1B：Decky 薄 UI + 高熵 token 局域网传包（独立安全评审）；Phase 2：B 类纯 Python 差分移植（35MM / AfterHours）、`.7z`/`xdelta3`/受控静态解包、可选 Proton 字体与 `user.reg` 兜底、多 `layer_id`；Phase 3：C 类托管 DLL/代理框架实验开关与启动项审计、HTTPS `recipes.json`、Ed25519 公钥固定、`steam-patch-badge` 只读角标、Decky 商店 PR。 | **否（明确后置）** |
| **4. 未验证项** | Steam Deck 实机、SteamOS/Decky Python 版本与运行时目录持久性、Steam CEF 启动项 API 签名、游戏进程检测与外接卡权限、Proton 字体重置行为、全网补丁格式与类别占比。 | **未实测，禁止宣称已支持** |

---

## 1. 事实基线与互斥补丁分类（替代初稿 §3.1）

### 1.1 工作区样本口径纠偏 `[实测]`

1. **公开索引 vs 本地项目总数**：`Steam-Game-Localization-Projects/index.json`（2026-12-19 生成）含 **12 个公开工程**；工作区 `游戏汉化/03_项目` 实际共 **13 个项目**，新增的第 13 项 `BrainBread2`（AppID `346330`，Source 引擎）归档于 2026-12-27，尚未进入公开 `index.json`。
2. **`01_发布包` 目录现状**：共 12 个游戏目录，包含 `BrainBread2`，不含 `Vermintide1`（后者仅源码存档、无成品包）。
3. **授权与公开边界**：`KOPP1` 在公开索引中 `release_tag` 为 `null`（旧译授权未确认），本地虽有 Steam v2 zip 但**仅作内部技术样本，不作为公开发布/分发样例**；`Vermintide1` 同样无公开 `release_tag`。
4. **文档滞后备忘**：经本轮复核，`游戏汉化/01_发布包/README.md` 的 `BrainBread2` 行仍停留在 `v2.0.0` 旧描述，滞后于 DSH 审计到的 `v3.0.1` 归档（本方案阶段不修改现有仓库，仅作记录）。

### 1.2 互斥四分类（仅代表本批本地 12 个公开项目，非全网市场分布）

| 类别 | 定义 | 本批项目（AppID / 核心形态） | 占比（本地样本） | v0.1 自动支持？ |
| :--- | :--- | :--- | ---: | :--- |
| **A. 纯数据整文件操作** | 整文件新增、整文件覆盖、删除引擎生成缓存；无需专用二进制差分，不修改可执行代码或运行时加载器 | `SnowBot` (4243940, UE5.3 纯新增 `_P.pak`)、`ASAMU` (278360, UE3 11 个数据/关卡文件覆盖)、`Scheherazade` (334850, Ren'Py 6.18 主包+FixPack + 删旧 `.rpyc`)、`Tales of Maana: Lucy` (2461990, Ren'Py 8.3.7 版本校验+译文/字体+删旧 `.rpyc`) | **4 / 12** | **是（v0.1 唯一支持范围）** |
| **B. 专用二进制补丁器** | 需专有差分/区段格式脚本向原数据文件写入字节区段，通用拷贝无法安装 | `35MM` (466500, 10 个自研 `3DMP` `.dpk` 差分)、`AfterHours` (989040, `patch.bin` `(offset,len,bytes)` 写入 `data.win`) | **2 / 12** | **否**（Phase 2+ 纯 Python 重写并对拍） |
| **C. 代码级 / 运行时注入** | 替换托管 DLL/程序集或加载代理 DLL / 运行时框架，可能影响运行库兼容或触发在线反作弊 | `AlchemistsCastle` (726340, **新增** `ACChinese.dll` + **替换** `Assembly-CSharp.dll` *[实测核对 manifest.txt]*)、`BeatTheGame` (543100, 改 `UnityEngine.UI.dll` + 5 个 assets，无安装脚本)、`KOPP1` (231740, 改 `Assembly-CSharp.dll` + `resources.assets`/`.resS`，仅内部样本)、`ShellShockLive` (326460, BepInEx 6 + XUnity + `winhttp.dll` + `.doorstop_version` + `dotnet/`/`unity-libs/`，含 ACTk 联机检测组件) | **4 / 12** | **否**（v0.1 Schema 硬拒绝 `.dll/.exe/.so` 与 `BepInEx/`；后期须独立实验开关与审计） |
| **D. 无独立成品 / 依赖外部工坊** | 无可部署成品包，或必须修改外部 Steam Workshop 订阅缓存才能生效 | `Vermintide1` (235540, 仅源码/D3D11 代理存档，无成品)、`Vermintide2` (552500, 覆盖工坊 `Skip Intro` 目录 `1395453301/skip_intro.mod`，需 MODDED REALM) | **2 / 12** | **否**（永久排除出本地文件事务引擎） |
| *索引外第 13 项* | 纯数据但仅通过创意工坊挂载，无本地安装器 | `BrainBread2` (346330, v3.0.1，84 条目 / 62,842,880 B 解压，SHA-256 `f6c50647f4c2218bc8bad42bc391effae25c098dfb7d63ab1f585d21d9a86611`，私有工坊 `3863599089`) | *不计入 12 项* | **否**（仅可做信息提示/跳转工坊，不写游戏目录） |

> **纠正说明**：初稿 §3.1 将 `35MM`/`AfterHours` 误列为 T1 纯文件替换，并将托管 DLL 替换（`AlchemistsCastle`/`BeatTheGame`/`KOPP1`）混入 T1、把 `AfterHours` 和 `ShellShockLive` 列入首批实机必测，上述错误在本版已全部纠正。另外，经核对 `AlchemistsCastle_CN_v1.0/manifest.txt`，其实际操作为**新增 `AC_Data/Managed/ACChinese.dll`（3,211,776 B）+ 替换 `AC_Data/Managed/Assembly-CSharp.dll`（438,272 B）**（非单文件替换），仍归入 C 类。

### 1.3 跨系统障碍按证据重排优先级

| 障碍项 | 证据等级与现状 | v0.2 策略 |
| :--- | :--- | :--- |
| **Windows 安装脚本不可在 SteamOS 运行** | **`[实测]` 已证实主因（10/12 公开项目含 `.ps1/.bat` 或 `JSGME.exe`）** | **v0.1 核心解决项**：全部转为声明式 `sd-patch.json` + 原生 Python 文件事务，永不执行 `.ps1/.bat/.exe`。 |
| **代理 DLL 与联机反作弊风险** | **`[实测]` + `[公开文档]` 真实且集中**（`ShellShockLive` 需 `winhttp` 库覆盖且含 ACTk `[公开文档: BepInEx Proton/Wine]`；`Vermintide1` 仅源码 D3D11） | **v0.1 硬拒绝**：Schema 拦截 `.dll/.exe/.so` 与 `BepInEx/`；后置到 Phase 3 独立开关与专项审计。 |
| **ext4 大小写敏感** | **`[公开文档]` 系统特性 / 本批样本未出现实测故障**（路径均与目标一致） | 保留为**防御性要求**：映射目标目录真实大小写，发现同名异大小写冲突时硬拒绝，不写成已实测主因。 |
| **压缩包 GBK/CP936 编码乱码** | **`[实测]` 本批 13 个归档非 ASCII 条目全部带 UTF-8 flag `0x800`，未发现 GBK 乱码** | 降级为**防御性兼容与测试项**：先查 `0x800` → 严格 UTF-8 → `gb18030` → 其它回退（不再将 `cp932` 排在中文语境前），不作为“普遍首要障碍”。 |
| **Proton 前缀中文字体 / `user.reg`** | **`[实测]` 仅少数样本可能相关**（`AlchemistsCastle` 动态 OS 字体），无法修复位图/TMP/UPK/Scaleform 缺字 | **移出 v0.1**；留待 Phase 2 可选功能，且需先实机验证 Proton 升级是否重置 `user.reg`。 |
| **全网 T1–T4 / `.rar` / `.7z` / 网盘占比** | **`[未验证]` Unknown**（本地 12 项目与 `steam-patch-badge` 152 个索引桶均不能代表全网分布） | 禁止在方案中引用任何市场占比估计；等需要扩展格式时再做独立公开样本抽样。 |

---

## 2. 产品定位、v0.1 MVP 范围与明确不做

### 2.1 定位

一个**免 root、开源、工具与数据解耦、纯 Python 标准库优先**的 Steam Deck 汉化补丁确定性适配与事务型部署工具（暂定仓库名：`steam-deck-l10n`，与 `steam-patch-badge` 和 `Steam-Game-Localization-Projects` 正交独立）。

- **与 `steam-patch-badge` 的关系**：后者仅存索引不存补丁文件（152 个 `data/g/*.json` 桶 `[实测]`），不作 v0.1 依赖；仅可在 Phase 3 作为可选只读情报提示源。
- **与 `Steam-Game-Localization-Projects` 的关系**：不改动现有公开库结构；A 类 4 个项目作为 `steam-deck-l10n` 的黄金回归夹具（注意 `KOPP1`、`Vermintide1` 仅作拒绝/边界说明，不对外分发）。
- **继承 `游戏汉化/00_大总结` 铁律 `[实测]`**：铁律 11（装→启→卸→验还原→再装）、铁律 13（跨场景验证）、铁律 15（分层思想，v0.1 简化为单层）、铁律 18（能只新增不覆盖）、铁律 20（公开边界与脱敏）。

### 2.2 v0.1 MVP 精确范围（冻结）

1. **输入形态**：仅 `.zip`（仅允许 `Deflate(8)` / `Store(0)`，拒绝加密/未知压缩法）+ **显式 `sd-patch.json`**（放在压缩包根或由 CLI `--manifest` 外部指定）。**不做无清单自动猜根目录并写盘**。
2. **CLI 子命令**（`core/` 零 Decky 依赖）：
   - `inspect <archive.zip> [--manifest ...]`：只读解析与分类诊断（若无清单或检测到 `.dll/.exe/.so`/`.dpk`/`patch.bin`/`workshop` 等非 A 类特征，输出结构化**不支持原因**，绝不写盘）。
   - `dry-run <archive.zip> --game-dir <path> | --appid <id>`：校验 Steam 库与目标路径、前置条件、逐文件原/新哈希、空间估算、冲突检查，打印完整变更计划（`add` / `replace` / `remove_if_exists` / 备份位置）。
   - `apply`：通过全部校验闸门后执行事务部署（WAL + 备份 + 同目录临时文件原子替换 + `fsync` + 写后复核）。
   - `status [--appid <id>]`：读取状态与当前磁盘文件哈希/Steam `buildid`，报告 `installed` / `outdated_game_build` / `modified_externally` / `needs_recovery`。
   - `rollback --appid <id>`（以及 `recover` 恢复未完成事务）：校验备份完整性并按 WAL/状态逆序还原，确认原文件哈希回到原值后才允许清理备份（默认保留至显式 `--purge-backup`）。
3. **单补丁约束**：v0.1 每个 AppID 同时只允许存在 **1 个受管补丁**；不支持多 `layer_id` 叠加或乱序交错覆盖（如 `Scheherazade` 主包与 `FixPack` 在 v0.1 中须按**单包合并清单**或**严格独立 AppID 测试用例**验证，多包依赖链留待 Phase 2）。
4. **Steam 库发现（只读）**：解析 `libraryfolders.vdf` 与 `appmanifest_<appid>.acf`，并支持 CLI `--game-dir` 显式指定以供离线测试；**不修改**任何 Steam 配置文件（不碰 `localconfig.vdf` / `config.vdf` / `shortcuts.vdf`），**不阻断**未初始化 `compatdata` 的 A 类纯文件操作（仅作信息提示）。

### 2.3 v0.1 明确不做（Non-Goals / 全部后置）

- **不执行**任何 `.bat` / `.ps1` / `.cmd` / `.sh` / `.exe` / JSGME，不通过 Wine 跑安装器。
- **不支持** B 类二进制差分（`35MM` `.dpk`、`AfterHours` `patch.bin`）。
- **不支持并硬拒绝** C 类托管 DLL/程序集替换（`AlchemistsCastle`、`BeatTheGame`、`KOPP1`）与运行时注入/代理 DLL（`ShellShockLive`、`BepInEx/`、`winhttp.dll`、`d3d11.dll` 等）。
- **不支持** D 类（`Vermintide1` 无成品、`Vermintide2` 工坊 `Skip Intro` 缓存、`BrainBread2` 创意工坊挂载）。
- **不含** `.7z` / `.rar` / `.xdelta3` / `innoextract` 解包（零外部二进制依赖，暂不引入 `py7zr` 或 `remote_binary`）。
- **不含** `WINEDLLOVERRIDES` / 启动项写入（Steam CEF API 非公开稳定契约，未实机验证）。
- **不含** Proton 前缀字体注入与 `user.reg` 改写。
- **不含** 局域网 HTTP 上传服务（LAN 扫码上传列为 Phase 1B 独立安全评审项，见 §7 意见 4）。
- **不含** 在线订阅源 `recipes.json`、Ed25519 签名、二维码 UI、`steam-patch-badge` 角标、多补丁 `layer_id`。
- **绝不**申请 `root`、绝不改 SteamOS `/usr`、绝不做网盘爬虫或盗版分发、绝不提供反作弊绕过。

### 2.4 v0.1 离线工作流与错误态

```text
[inspect] 只读验包 → 检查无恶意条目/无禁止扩展名 → 有清单进入下一步，无清单仅输出诊断并退出
    ↓
[dry-run] 定位游戏根（VDF/ACF 或 --game-dir）→ 校验游戏未运行（若可探测）→ 校验 preconditions
          → 校验所有目标相对路径与 symlink/大小写冲突 → 复核所有原文件 SHA-256 与磁盘空间
          → 输出完整变更计划（含目标路径、原/新哈希、动作类型、备份目录、回滚方案）
    ↓（用户/CLI 显式确认 --yes 或交互确认）
[apply]   写前乐观并发哈希复核 → WAL BEGIN(fsync) → 逐项备份(fsync) → 写同目录临时文件(fsync)
          → os.replace → fsync 父目录 → 写后复核目标 SHA-256 → 写入 state(fsync) → WAL COMMIT(fsync)
    ↓（任一步异常或下次启动发现未提交 WAL）
[recover / rollback] 幂等按日志逆序恢复 → 验证原哈希恢复一致 → 状态更新为 rolled_back
```

关键边界处理：
- **原文件哈希不匹配**：默认硬拒绝（不得静默覆盖）。仅当清单显式声明 `allow_unknown_original: true` **且**调用方传入显式确认标记时才允许继续，并在预览中标红。
- **`buildid` 变化**：`appmanifest.acf` 中 `buildid` 仅作辅助提示，**不替代**逐文件 SHA-256 校验。
- **未知/未确认游戏运行态**：v0.1 在无法确定游戏是否退出时要求用户确认，或通过只读进程扫描（Phase 1B 实机确认 SteamOS 进程名特征）阻断。
- **磁盘空间检查**：剩余空间须大于 `(待写入新增/覆盖文件总字节 + 待备份原文件总字节) × 1.2` `[假设预留系数，可在 CLI 调参]`；且同时检查目标卷和备份卷各自可用空间。

---

## 3. `sd-patch.json` v1 规范草案（可执行强校验）

### 3.1 设计约束（回应 P0-3）

1. **拒绝未知字段**（`additionalProperties: false`）：解析器发现规范外任何字段直接报错，防止塞入隐藏脚本/参数。
2. **动作白名单（v0.1 仅 3 种，零命令字段）**：
   - `add_file`：目标路径在安装前**必须不存在**（若已存在且 SHA-256 与目标新文件相同可判定为幂等已应用；不同则硬拒绝，防止误覆盖未知文件）。
   - `replace_file`：目标路径**必须存在**，且必须提供 `expected_original_sha256`（除非显式 `allow_unknown_original: true` 且经二次确认）。
   - `remove_if_exists`：用于删除引擎生成缓存（如 `.rpyc`）；目标不存在则跳过并记录 `skipped_absent`；目标存在时**必须先备份原文件并 `fsync` 再删除**（确保可无损回滚）。普通文件要求 `expected_original_sha256`；仅当目标是严格白名单内的引擎生成缓存（v0.1 仅 `.rpyc`）且同一 recipe 会写入/替换对应 `.rpy` 时，可改用受控字段 `cache_of_source`（值为对应 `.rpy` 的目标相对路径）替代未知的原缓存哈希，预览仍显式标注。此约束采纳 Gemini §7.2 意见 2。
3. **路径与文件类型硬约束**：
   - 所有 `source` / `target` / `path` 必须是使用 `/` 分隔的**纯相对路径**；拒绝前导 `/`、`..`、`.`、驱动器号（`C:`）、反斜杠 `\`、NUL 字节、尾随空格/点、控制字符。
   - **v0.1 禁止路径与扩展名**：任何动作目标或 `source` 含 `.dll`、`.exe`、`.so`、`.dylib`、`.asi`、`.bat`、`.ps1`、`.cmd`、`.sh`、`.vbs`、`winhttp.dll`、`d3d*.dll`、`dxgi.dll`、`BepInEx/`、`.doorstop_version`（大小写不敏感匹配）时，直接拒绝执行。
4. **受控前置条件白名单**（无任意正则/脚本执行）：
   - `{"type": "file_exists", "path": "...", "sha256": "<optional 64-hex>"}`
   - `{"type": "dir_exists", "path": "..."}`（纯目录存在检查，例如 UE 游戏的 `Content/Paks`）
   - `{"type": "file_contains", "path": "...", "substring": "<literal plain text>", "encoding": "utf-8"}`（纯字面量子串包含检查，禁止正则防 ReDoS，如用于检查 `config.version = "0.7-beta"`）
   - `{"type": "file_absent", "path": "..."}`（可选，防与其他冲突文件共存）
5. **字段完整表**

| 字段 | 必填 | 类型与约束 |
| :--- | :--- | :--- |
| `schema_version` | 是 | 固定整数 `1` |
| `id` | 是 | 小写字母/数字/点/连字符（如 `lanlanlz.snowbot.zh-cn`），全局唯一标识 |
| `name` / `version` | 是 | 展示名与语义化/项目版本字符串 |
| `appid` | 是 | Steam 正整数 AppID |
| `platforms` | 是 | 非空数组，枚举 `"proton"` / `"linux-native"` |
| `category` | 是 | v0.1 仅允许 `"A"`（B/C/D 直接拒绝执行） |
| `target_builds` | 否 | Steam `buildid` 字符串数组（仅作提示，不替代哈希校验） |
| `license` | 否 | `{ "translations": "...", "code": "...", "notice": "..." }` |
| `preconditions` | 否 | 上述白名单数组；为空时仍强制校验各 `replace_file` 的原文件哈希 |
| `actions` | 是 | 非空动作数组；任意两个动作的 `target` 经大小写折叠后不得重复 |
| `notes` | 否 | 纯文本说明（如“语言选项仍显示英语”“首次启动会重新编译 .rpyc”），不含可执行含义 |

### 3.2 A 类四项目最小 `sd-patch.json` 示例

> **哈希诚信原则**：下面凡是从本地 `SHA256SUMS.txt` 直接读回的 SHA-256 均原样引用并注明来源；未在本地材料中取得 SHA-256 的文件（如 `ASAMU` 仅提供 MD5、各原版游戏文件未读取）一律使用 `<sha256-...>` 占位符，**绝不编造哈希**。

#### (1) SnowBot（4243940）— 纯新增（`add_file`，零残留黄金样本）

```json
{
  "schema_version": 1,
  "id": "lanlanlz.snowbot.zh-cn",
  "name": "SnowBot 简体中文汉化补丁",
  "version": "1.0",
  "appid": 4243940,
  "platforms": ["proton"],
  "category": "A",
  "preconditions": [
    { "type": "dir_exists", "path": "SnowBot/Content/Paks" }
  ],
  "actions": [
    {
      "op": "add_file",
      "source": "SnowBot汉化补丁_v1.0/SnowBot_zh_P.pak",
      "target": "SnowBot/Content/Paks/SnowBot_zh_P.pak",
      "sha256": "<sha256-of-SnowBot_zh_P.pak>"
    }
  ],
  "notes": "纯新增 UE5 _P.pak，不覆盖任何原文件；语言选项保持默认英语即显示中文。source 采用 ZIP 内实际条目路径（含顶层目录 SnowBot汉化补丁_v1.0/，已实测）；target 假定 --game-dir 为 .../steamapps/common/SnowBot 且存在 SnowBot/Content/Paks 的布局。若实机为扁平的 Content/Paks 布局，规则改用 target=Content/Paks/SnowBot_zh_P.pak、precondition=dir_exists Content/Paks；Phase 1A 须用真实安装目录核实。"
}
```

#### (2) ASAMU（278360）— 原文件覆盖与备份（`replace_file`，节选 11 个文件中的 3 个代表项）

> `[实测]` `ASAMU_简体中文完整汉化_v1.3.1/manifest.json` 已列出 `ASAMU/CookedPC` 下全部 11 个文件（总计 `71,571,674` 字节）及补丁后 **MD5**；v0.1 recipe 需统一升级为 SHA-256 并从正版游戏采集原文件 SHA-256。

```json
{
  "schema_version": 1,
  "id": "lanlanlz.asamu.zh-cn",
  "name": "A Story About My Uncle 简体中文完整汉化",
  "version": "1.3.1",
  "appid": 278360,
  "platforms": ["proton"],
  "category": "A",
  "actions": [
    {
      "op": "replace_file",
      "source": "files/ASAMU.int",
      "target": "ASAMU/CookedPC/ASAMU.int",
      "expected_original_sha256": "<sha256-of-original-ASAMU.int>",
      "sha256": "<sha256-of-patched-ASAMU.int>"
    },
    {
      "op": "replace_file",
      "source": "files/Startup.upk",
      "target": "ASAMU/CookedPC/Startup.upk",
      "expected_original_sha256": "<sha256-of-original-Startup.upk>",
      "sha256": "<sha256-of-patched-Startup.upk>"
    },
    {
      "op": "replace_file",
      "source": "files/Maps/AG-BeautifulCity_LOC_INT.upk",
      "target": "ASAMU/CookedPC/Maps/AG-BeautifulCity_LOC_INT.upk",
      "expected_original_sha256": "<sha256-of-original-AG-BeautifulCity_LOC_INT.upk>",
      "sha256": "<sha256-of-patched-AG-BeautifulCity_LOC_INT.upk>"
    }
  ],
  "notes": "示例仅列 11 个载荷中的 3 个（其余包括 Startup_LOC_INT.upk 与 7 个 Maps/*_LOC_INT.upk）。原安装脚本使用 MD5 校验，迁移至 v0.1 须改为 SHA-256 并补全 expected_original_sha256。"
}
```

#### (3) Scheherazade（334850）— 新增 + 替换 + 删除旧 `.rpyc` 缓存（节选主包与 FixPack 关键动作）

> `[实测]` `Scheherazade_CN_v1.0/install_cn.ps1` 复制 `game/*` 并直接删除 `game/zz_cn.rpyc` 与 `game/zz_cn_patterns.rpyc`（无备份）；`Scheherazade_FixPack_v1.0/SHA256SUMS.txt` 已提供 3 个原版与补丁后 `.rpyc` 及 2 个新增 `.rpy` 的完整 SHA-256。v0.1 改为先备份再删除；因 v0.1 单 AppID 仅支持单受管补丁，FixPack 独立应用留待 Phase 2（当前可分别作为独立测试夹具验证）。

```json
{
  "schema_version": 1,
  "id": "lanlanlz.scheherazade.fixpack-sample",
  "name": "1931: Scheherazade FixPack（独立夹具示例）",
  "version": "1.0",
  "appid": 334850,
  "platforms": ["proton", "linux-native"],
  "category": "A",
  "actions": [
    {
      "op": "replace_file",
      "source": "Scheherazade_FixPack_v1.0/patches/game/end_interview.rpyc",
      "target": "game/end_interview.rpyc",
      "expected_original_sha256": "6aaee7db57ce30b9d768b2148873bc47d00922059df835071f5a8f1ae62f7fbd",
      "sha256": "9796da04813779ea63a0d1e55b331dfe60f115505a83ac25a545dfa7fd02a58f"
    },
    {
      "op": "add_file",
      "source": "Scheherazade_FixPack_v1.0/patches/game/zz_display.rpy",
      "target": "game/zz_display.rpy",
      "sha256": "754397a8a8a9bf61d2bbfa0b55638fe6d68a0cb64367332b53ccbdb6e0fb7445"
    },
    {
      "op": "add_file",
      "source": "Scheherazade_FixPack_v1.0/patches/game/zz_fix.rpy",
      "target": "game/zz_fix.rpy",
      "sha256": "21c58f60383a874101a0064bc172db68fdee6e1ca8f1db1a1668f58c3444d30f"
    },
    {
      "op": "remove_if_exists",
      "target": "game/zz_fix.rpyc",
      "cache_of_source": "game/zz_fix.rpy"
    },
    {
      "op": "remove_if_exists",
      "target": "game/zz_display.rpyc",
      "cache_of_source": "game/zz_display.rpy"
    }
  ],
  "notes": "此示例仅对应 FixPack：3 个原编译 .rpyc 的哈希逐字节引自本地 SHA256SUMS.txt；新增 zz_display/zz_fix 后删除其同名 .rpyc 缓存（原 tools/install.ps1 明确删除 zz_fix.rpyc、zz_display.rpyc）。source 含 ZIP 顶层目录 Scheherazade_FixPack_v1.0/（已实测）。主包 Scheherazade_CN_v1.0 另含 150+ 个 game/tl/chinese 下文件与字体；主包需清理的是 game/zz_cn.rpyc、game/zz_cn_patterns.rpyc。v0.1 单包约束下两包不叠加安装。"
}
```

#### (4) Tales of Maana: Lucy（2461990）— 版本前置检查 + 覆盖 + 新增字体 + 删旧 `.rpyc`

> `[实测]` `install_cn.ps1` 检查 `game/options.rpy` 中的 `define config.version = "0.7-beta"`，备份 `game/tl/zh`，覆盖 `.rpy` 并删同名旧 `.rpyc`，新增字体与 `game/zz_cn_font.rpy` 并删 `zz_cn_font.rpyc`，最后写 `_cn_patch_installed.txt`。下列补丁后哈希引自本地 `SHA256SUMS.txt`；原版 `tl/zh/*.rpy` 哈希不在该文件内，须从正版游戏采集。

```json
{
  "schema_version": 1,
  "id": "lanlanlz.tales-of-maana.zh-cn",
  "name": "Tales of Maana: Lucy 简体中文文本修复补丁",
  "version": "1.2",
  "appid": 2461990,
  "platforms": ["proton", "linux-native"],
  "category": "A",
  "preconditions": [
    { "type": "file_contains", "path": "game/options.rpy", "substring": "define config.version = \"0.7-beta\"" }
  ],
  "actions": [
    {
      "op": "add_file",
      "source": "TalesOfMaana-Lucy_CN_TextFix_v1.2/game/zz_cn_font.rpy",
      "target": "game/zz_cn_font.rpy",
      "sha256": "f3d4e12098ef8bff09b0c61eba122a871cb65423e3aa721c98c116cbd929b76d"
    },
    {
      "op": "add_file",
      "source": "TalesOfMaana-Lucy_CN_TextFix_v1.2/game/fonts/NotoSansSC-Lucy-Regular.ttf",
      "target": "game/fonts/NotoSansSC-Lucy-Regular.ttf",
      "sha256": "5ba860af2b8d47849434f5b131de2f7a7ec2bad05ce2c7d128d4be7817472b14"
    },
    {
      "op": "add_file",
      "source": "TalesOfMaana-Lucy_CN_TextFix_v1.2/game/fonts/NotoSansSC-Lucy-Bold.ttf",
      "target": "game/fonts/NotoSansSC-Lucy-Bold.ttf",
      "sha256": "bdf857ddb120c2d5547fd921950f28c2018531843c78cbdefab47ba84d883e5b"
    },
    {
      "op": "replace_file",
      "source": "TalesOfMaana-Lucy_CN_TextFix_v1.2/game/tl/zh/options.rpy",
      "target": "game/tl/zh/options.rpy",
      "expected_original_sha256": "<sha256-of-original-options.rpy>",
      "sha256": "1b48f7d01e8f447ae159961f317ea538e6cbd8ab2f8cbaebd63b9151516df4d0"
    },
    {
      "op": "remove_if_exists",
      "target": "game/tl/zh/options.rpyc",
      "cache_of_source": "game/tl/zh/options.rpy"
    }
  ],
  "notes": "示例仅节选代表项，source 均带 ZIP 顶层目录 TalesOfMaana-Lucy_CN_TextFix_v1.2/（已实测）；完整包共 60+ 个 .rpy 文件及其对应旧 .rpyc 缓存须逐项展开。原版 tl/zh/options.rpy 的 expected_original_sha256 尚未采集。关于 _cn_patch_installed.txt 标记见 §7.2 意见 3（DSH 同意默认不写，recipe 可按作者需要显式选择）。"
}
```

### 3.3 明确不支持的项目清单及拒绝原因（写入 `inspect` 输出）

| 项目（AppID） | 类别 | v0.1 处理方式 | 拒绝原因 |
| :--- | :--- | :--- | :--- |
| `35MM` (466500) | B | 只读诊断后拒绝 | 需解析 10 个自研 `3DMP` `.dpk` 二进制差分（PowerShell 执行）；须 Phase 2 纯 Python 重写并对拍。 |
| `AfterHours` (989040) | B | 只读诊断后拒绝 | 需解析 `patch.bin` `(offset, length, bytes)` 写入 `data.win`；须 Phase 2 纯 Python 重写并对拍。 |
| `AlchemistsCastle` (726340) | C | 硬拒绝（含 `.dll`） | 新增 `ACChinese.dll` 并替换托管 `Assembly-CSharp.dll`，涉代码级改动与 OS 动态字体回落。 |
| `BeatTheGame` (543100) | C | 硬拒绝（含 `.dll`） | 替换托管 `UnityEngine.UI.dll`（及 5 个 assets），无自动安装/卸载脚本。 |
| `KOPP1` (231740) | C | 硬拒绝（含 `.dll`）+ 不公开分发 | 替换 `Assembly-CSharp.dll` + 资源包，且公开索引无 `release_tag`（旧译授权未确认），仅内部技术参考。 |
| `ShellShockLive` (326460) | C | 硬拒绝（含 `.dll` + `BepInEx/`） | BepInEx 6 + `winhttp.dll` 代理（Wine 默认不加载，须库覆盖 `[公开文档]`）+ 运行时写 `interop/config/logs` + 含 ACTk 联机检测组件。 |
| `Vermintide1` (235540) | D | 无可部署包 | 仅源码存档（D3D11 代理），无成品；且渲染层代理在 Proton/DXVK 下默认禁止自动注入。 |
| `Vermintide2` (552500) | D | 硬拒绝 | 修改外部创意工坊 `Skip Intro` 缓存（`1395453301/skip_intro.mod`），依赖用户订阅及 MODDED REALM。 |
| `BrainBread2` (346330，索引外) | Workshop | 提示走创意工坊 | 纯数据但仅通过 Steam Workshop（`3863599089`）挂载，无本地写入安装器。 |

---

## 4. 事务引擎与安全不变量（可测试契约，回应 P0-4）

本节每一条均为 **Phase 1A 自动化测试必须断言的不变量**，而非流程口号。

### 4.1 目录与同卷原子替换不变量

1. **暂存与临时文件分离**：解压 staging 允许在插件私有临时目录；但最终写入每个目标文件时，临时文件 `.deckpatch.tmp.<tx_id>.<rand>` **必须创建在该目标文件的同一父目录下**，确保 `os.replace()` 落在同一文件系统/挂载点实现 POSIX 原子替换（禁止跨 SSD/TF 卡 `rename` 退化为非原子拷贝）。
2. **备份落位（见 §7.2 意见 1）**：只备份会被 `replace_file` 覆盖或 `remove_if_exists` 删除的文件（**严禁**整游戏目录备份）。DSH 建议同卷私有事务目录；Gemini 建议默认同 Steam 库隐藏目录（如 `<steam_library>/.steam-deck-l10n-backups/<appid>/<patch_id>/`），检测不支持或用户指定时回退到 `~/.local/share/steam-deck-l10n/backups/`。两方案在正式实现前由用户拍板，但无论选哪个，**均须满足“备份写完且 `fsync` 完成后才允许修改目标”**。
3. **备份保留与清理**：卸载完成后，**仅当所有被覆盖/删除目标文件的当前 SHA-256 精确等于备份记录的原哈希**时，才允许在用户显式确认（`--purge-backup`）后删除备份文件，并永久保留轻量的操作审计摘要。

### 4.2 Write-Ahead Log（WAL）持久化顺序与崩溃恢复

每个事务写入独立的追加日志 `<journal_dir>/<tx_id>.jsonl`，每条记录写入后立即 `flush()` + `os.fsync(fd)`（并视平台对目录 fd 执行 `fsync`）：

1. **`TX_BEGIN`**：记录 `tx_id`、`appid`、`patch_id`、`game_root`、`buildid`、`manifest_sha256`、`actions` 全量计划快照。
2. **`PRECHECK_PASS`**：记录写前乐观并发复核时的全部目标原文件状态与哈希。
3. **每项操作按严格顺序落盘**：
   - `replace_file`：`BACKUP_STARTED` → 复制原文件至备份 → `fsync` 备份文件及备份父目录 → 校验备份 SHA-256 == 原 SHA-256 → `BACKUP_OK` → 写同目录临时文件并 `fsync` → 校验临时文件 SHA-256 == 预期新 SHA-256 → `TMP_READY` → `os.replace(tmp, target)` → `fsync` 目标父目录 → `APPLY_OK`。
   - `add_file`：确认目标仍不存在 → 写同目录临时文件并 `fsync` → 校验 SHA-256 → `TMP_READY` → `os.replace(tmp, target)` → `fsync` 目标父目录 → `APPLY_OK`。
   - `remove_if_exists`：若目标存在 → 备份并 `fsync` + 校验备份 SHA-256 → `BACKUP_OK` → `os.unlink(target)` → `fsync` 目标父目录 → `APPLY_OK`；若不存在 → `SKIPPED_ABSENT`。
4. **写后总复核与提交**：全部动作完成后复核目标 SHA-256 → 原子写 `state/<appid>.json`（同目录临时文件 + `fsync` + `os.replace`）→ 写 `TX_COMMIT` 并 `fsync`。

**崩溃恢复不变量（`recover` 幂等重放）**：
- 模拟在**任意一条 WAL 记录前后进程被 `SIGKILL` 杀掉**，重新执行 `recover` 后必能收敛到**事务前完整状态**：
  - 仅有 `BACKUP_STARTED` / `TMP_READY`（未见 `APPLY_OK`）时：检查磁盘 `target` 哈希——若仍等于原哈希则只清残留 `.deckpatch.tmp.*`；若已等于新哈希（`os.replace` 已生效但日志未落盘）则从备份还原！
  - 见 `APPLY_OK` 但无 `TX_COMMIT` 时：逆序从备份还原 `replace_file`/`remove_if_exists`，确认哈希匹配后删除 `add_file` 新增文件（若新增文件被外部修改则中止并报告 `rollback_conflict`，不得盲删）。
  - 重复执行 `recover` 两次结果完全一致（幂等）。

### 4.3 乐观并发检查与状态机

- **写前复核（TOCTOU 缓解）**：`dry-run` 与 `apply` 之间目标可能被 Steam 更新或游戏改动。因此在 `apply` 真正落盘前必须重新核对：所有 `target` 的存在性、SHA-256、非 symlink、游戏根未变、`buildid` 未变。发现任一差异立即中止，**不假设状态文件能锁住 Steam 或游戏**。
- **状态枚举**：`installing` | `installed` | `outdated_game_build` | `modified_externally` | `partial_failure` | `rollback_failed` | `rolled_back`。任何非 `installed`/`rolled_back` 状态均不允许再次 `apply`，必须先执行 `recover` 或 `rollback`。

### 4.4 路径与归档安全不变量

1. **禁止纯字符串前缀判断**：校验目标位于游戏根内时，使用 `Path.resolve()` 后执行 `target.relative_to(game_root)`（防止 `/games/foo` 匹配 `/games/foo2` 绕过）。
2. **逐组件禁 symlink**：检查路径从游戏根到目标文件（含中间每一级目录）均不得为符号链接（Linux 上结合 `lstat` 与 `O_NOFOLLOW`），防止逃逸出游戏目录。
3. **归档防御**：ZIP 拒绝含 `..`、绝对路径、盘符、反斜杠 `\`、NUL、非普通文件（symlink/FIFO/设备节点/硬链接）、加密条目、非 `Store(0)/Deflate(8)` 压缩法；限制单包最大解压体积、最大文件数与异常压缩比（具体阈值配置化，默认保守上限如 2 GB / 20,000 文件 `[假设]`）。
4. **编码与大小写防御**：先检查 `flag_bits & 0x800` → UTF-8 严格解码 → `gb18030` 探测（不将 `cp932` 排在中文语境前）。目标目录做大小写折叠映射；若游戏目录内出现两个仅大小写不同的同名项，直接硬拒绝并人工处理。

---

## 5. 架构设计（核心与壳解耦）

```text
steam-deck-l10n/
├─ core/                   # 纯 Python 3.10+ 标准库，零 Decky 依赖，跨平台可测
│  ├─ steam_library.py     # 只读解析 libraryfolders.vdf / appmanifest_*.acf
│  ├─ archive_zip.py       # 仅 ZIP (Store/Deflate)、防 Zip Slip/炸弹、0x800→UTF-8→gb18030
│  ├─ path_guard.py        # relative_to 边界、逐组件 symlink 禁止、大小写折叠冲突拒绝
│  ├─ manifest_v1.py       # sd-patch.json 强校验（拒未知字段/命令/DLL/EXE/SO/运行时）
│  ├─ classifier.py        # 只读 inspect 诊断（识别 B/C/D/Workshop 特征并输出拒绝原因）
│  ├─ tx_engine.py         # WAL + fsync + 同目录临时文件 + 乐观复核 + 幂等 recover/rollback
│  └─ state_store.py       # 单 AppID 状态机与审计记录
├─ cli/
│  └─ main.py              # inspect / dry-run / apply / status / rollback / recover
├─ tests/
│  ├─ fixtures/            # 假 Steam 库 + A 类 4 项目脱敏夹具 + B/C/D 拒绝夹具
│  └─ test_*.py            # 路径对抗、断电故障注入、双平台 (Windows + Linux) 回归
└─ decky-plugin/           # [Phase 1B] 薄壳 UI（Rootless，无业务逻辑）
```

> **引用与架构原则**：v0.1 **不包含** `launch_options.py`、`proton_fonts.py`、`upload_server.py`、`trust.py`、`remote_binary` 或任何 Node/React 前端构建验收依赖。待文档定版进入实现时，可按 DSH 建议将单体拆为 `RFC.md`、`SPEC-recipe-v1.md`、`SECURITY.md`、`ROADMAP.md`。

---

## 6. 分阶段路线图与验收标准

| 阶段 | 范围与交付物 | 验收标准 | 依赖与风险门槛 |
| :--- | :--- | :--- | :--- |
| **Phase 0（当前）** | RFC-0001 定版（含 DSH/Gemini 共识与分歧收敛）+ 用户拍板决策项 | 确认 v0.1 边界、备份路径策略、是否拥有实机 | 无 |
| **Phase 1A（v0.1 MVP）** | `core/` + `cli/`（纯 Python 标准库、零外部二进制） | ① Windows 与 Linux 双平台跑通全套单测；② A 类 4 项目脱敏夹具完成 `dry-run → apply → status → rollback → 验原哈希 → 再 apply` 闭环（SnowBot 纯新增零残留、ASAMU 覆盖+备份、Scheherazade 删 `.rpyc` 并还原、Tales `config.version` 拦截与恢复）；③ B/C/D 及 `BrainBread2` 全部准确拒绝并给出原因；④ 模拟在每一步 WAL 节点进程崩溃，执行 `recover` 100% 幂等回到事务前状态；⑤ 恶意 ZIP（`../`、symlink、前缀绕过 `game_root2`、`.dll`、未知字段）全部拦截。 | Python 3.10+ + `pytest`（仅开发态） |
| **Phase 1B（Game Mode MVP）** | `decky-plugin/` 薄壳 + 独立安全评审后的**最小 LAN 上传**（高熵 URL token 二维码 + 选定接口 + 流式限长 + 休眠/单次即关停 + 共享 Wi-Fi 警示） | Steam Deck 实机（Stable/Beta，免 root）不切桌面完成 A 类 3–4 个代表作（**SnowBot / ASAMU / Scheherazade / Tales**）端到端闭环，并验证 `DECKY_PLUGIN_RUNTIME_DIR` 升级持久性、Python 版本、TF 卡挂载与 Socket 生命周期。 | 须先具备 Steam Deck 实机；**不涉及 ShellShockLive** |
| **Phase 2（增强）** | 纯 Python 重写 `35MM`（`3DMP`）与 `AfterHours`（`patch.bin`）并逐字节对拍；按实机需求评估可选 Proton 字体/`user.reg` 兜底、多 `layer_id`、`.7z`/`xdelta3`（必要时才评估静态 FOSS 二进制）。 | 新算法输出与原 Windows 工具逐字节 SHA-256 一致；含外部二进制时按 Decky 规范在 Preview 分支验证 `[公开文档]`。 | 独立 RFC / 安全评审 |
| **Phase 3（高风险与生态）** | 仅在独立开关与严格警示下研究 C 类托管 DLL/BepInEx（含 `WINEDLLOVERRIDES` 独立审计与无稳定 API 降级手工复制）、可选 HTTPS `recipes.json` + Ed25519 公钥固定、可选 `steam-patch-badge` 只读角标、Decky Store 提交。 | 通过 Decky 官方开源/安全/AI 代码审阅门槛 `[公开文档]`。 | 独立安全评审 |

---

## 7. Gemini 对 DSH 第一轮意见的回应与保留意见

### 7.1 全部接受的修改

- **P0-1**：接受互斥 A/B/C/D 四分类与 12 公开 + 第 13 项 `BrainBread2` 数据口径；撤回将 `35MM`/`AfterHours`/托管 DLL 放入 T1 以及将 `AfterHours`/`ShellShockLive` 列为 Phase 1B 必测的错误。
- **P0-2**：接受 v0.1 冻结在 A 类 4 项目纯数据离线核心；移除 launch options、字体注册表、LAN 上传、订阅源、签名、`.7z/.rar/.exe/xdelta3`、多 `layer_id`。
- **P0-3**：接受 `sd-patch.json` 强制逐文件哈希、`expected_original_sha256`、操作与前置条件白名单、拒绝未知字段/命令/DLL/EXE/SO。
- **P0-4**：接受 WAL `fsync` 严格顺序、同目录临时文件、乐观并发复核、`Path.relative_to`、逐组件禁 symlink、单 AppID 单补丁。
- **P0-5 / P0-6**：接受按实测证据降级 GBK/大小写/字体优先级，承认无本地证据推算全网市场占比；对 `ShellShockLive` 等联机/代理类在 v0.1 硬拒绝，不宣称 Steam CEF API 稳定。
- **P1 占位 URL 修正**：正文不放可抓取的占位域名，统一采用 `<...>` 代码占位；外部引用集中放在附录。

### 7.2 保留的不同意见 / 精细化建议（共 4 条，供下轮收敛）

1. **备份目录落位：解决 DSH P0-4 第 1 条与第 5 条的表述张力**
   - *分歧点*：DSH 审阅 §2 P0-4 第 1 条写“备份建议放在目标同卷的私有事务目录”，第 5 条与审计 §5.5 又写“备份放用户私有目录”。在 Steam Deck 内置盘 + 外接 TF 卡双存储下，这是**两个不同挂载点**。
   - *Gemini 意见*：**临时文件 `.deckpatch.tmp.*` 强制在目标文件同目录**（无异议）；但**备份目录默认优先放在目标 Steam 库所在卷的隐藏私有目录**（如 `<steam_library>/.steam-deck-l10n-backups/<appid>/<patch_id>/`，而非 `~/.local/share/`），优点是避免大型备份（如 ASAMU 71 MB、后续潜在 GB 级文件）撑爆 64GB 内置 eMMC 且备份随 TF 卡迁移；仅当检测到非 ext4/权限异常或用户显式指定时回退到 `~/.local/share/steam-deck-l10n/backups/`。
2. **`remove_if_exists` 对“本地动态编译 `.rpyc` 缓存”的哈希约束过严风险**
   - *分歧点*：DSH 要求所有删除默认必须带 `expected_original_sha256` 否则拒绝。但对于 `Scheherazade`/`TalesOfMaana` 里由玩家本地 Ren'Py 引擎自动编译生成的 `zz_cn.rpyc` 或 `tl/zh/*.rpyc`，不同小版本/Python 环境下生成的字节码哈希可能不唯一；强行写死单一原哈希会误拦正当的缓存清理。
   - *Gemini 意见*：拆清两类语义，或为 `remove_if_exists` 增加受限属性 `cache_of_source`——**只有**① 目标扩展名在严格缓存白名单（v0.1 仅 `.rpyc`）且② 同目录对应源码 `.rpy` 在同一 recipe 中被 `add_file`/`replace_file` 写入时，才允许在 recipe 声明 `allow_unknown_original: true`（**仍须先备份该 `.rpyc` 并 `fsync` 再删除**，预览显式标黄）；删除任何非缓存原文件依然强制要求唯一 `expected_original_sha256`。
3. **是否把 `_cn_patch_installed.txt` 标记文件作为必需动作**
   - *分歧点*：DSH 审计 §5.2 提到 `TalesOfMaana` 完成标记 `_cn_patch_installed.txt` 用 `add_file` 记录。
   - *Gemini 意见*：工具本身已有外部事务 `state/<appid>.json`，**不应为了插件自身状态管理往游戏目录塞标记文件**；仅当补丁作者明确需要与 PC 版 `install_cn.bat` 防混装互锁时，才作为可选 `add_file` 放进该游戏 recipe（卸载时一并清理）。
4. **LAN 扫码上传的路线图锚定与无清单 `inspect`**
   - *分歧点*：完全同意 LAN 上传移出 v0.1（`core+cli`）；但需向用户诚实说明：如果连 Game Mode MVP（Phase 1B）都没有局域网传包，纯靠 `~/Downloads` 仍然逼玩家先切桌面模式下载文件，偏离用户“不切桌面模式”的核心诉求。
   - *Gemini 意见*：建议在路线图中明确把**带高熵 URL token（非默认 `0.0.0.0` 常驻、单次/超时/休眠即关停）的最小 LAN 上传**锁定为 **Phase 1B 第一优先独立安全评审项**，而非泛化“后置”。同时允许 v0.1 的 `inspect` 对无清单压缩包输出只读诊断（识别 B/C/D 类特征与拒绝原因），但不执行任何写盘猜测。

---

## 8. 仍未解决项与需用户拍板清单

### 8.1 未验证项（实现或宣称支持前必须实测）
1. 是否有 Steam Deck 实机，以及目标 SteamOS / Decky Loader 版本与分支（Stable / Beta / Preview）。
2. SteamOS/Decky 自带 Python 3.x 小版本与标准库模块、`DECKY_PLUGIN_RUNTIME_DIR` 在插件升级/卸载时是否保留。
3. SteamOS TF 卡实际挂载点/文件系统（ext4 vs exFAT/NTFS）、游戏运行进程检测方式、防火墙/休眠对临时 LAN Socket 的行为。
4. `appmanifest_<appid>.acf` 判定 Linux 原生 vs Proton 的可靠性（双端 Depot、反复切兼容层场景）。
5. 全网汉化补丁中 A/B/C/D、`.rar/.7z/.exe`、直链/网盘占比（本地 12 项目不支持推断）。
6. Phase 1A 前需补采 A 类 4 项目缺失的原版文件 SHA-256（ASAMU 11 文件、Tales `tl/zh/*`、Scheherazade 主包）及核实 `SnowBot汉化补丁_v1.0.zip` 的 4 个精确条目路径。
7. 后续（Phase 2/3）待实测：Proton 升级是否重置 `user.reg`、Steam CEF `SetAppLaunchOptions` 接口稳定性、Decky 对静态解包工具的审核口径。

### 8.2 需用户拍板（共 6 项）
1. **硬件与验收目标**：是否有 Steam Deck 实机？无实机则先行交付并验收 Phase 1A 离线 `core+cli` 与夹具测试。
2. **项目形态**：是否同意新建独立仓库 `steam-deck-l10n`（暂留在本工作区 `projects/steam-deck-l10n/`），与公开汉化库/角标解耦且暂不推送 GitHub？
3. **v0.1 范围收敛**：是否同意首发**只支持 A 类 4 项目**（SnowBot / ASAMU / Scheherazade / Tales）、只 `.zip`（Store/Deflate）、显式 `sd-patch.json`、不含 launch options / 字体注册表 / LAN 上传 / 订阅源？
4. **备份默认位置**（§7.2 意见 1）：更倾向默认放 **Steam 库所在卷的隐藏私有目录**（防爆 64GB 内置盘、随卡走），还是统一放 **`~/.local/share/steam-deck-l10n/backups/`**？
5. **`.rpyc` 缓存清理语义**（§7.2 意见 2）：是否同意为对应 `.rpy` 被写入的 `.rpyc` 缓存开放受限 `allow_unknown_original: true`（仍先备份后删除）？
6. **LAN 上传节奏与分发**：是否同意将带高熵 token 的 LAN 上传锚定为 Phase 1B 独立安全评审项，并坚持先 GitHub Release / 本地验证、成熟后再提 Decky Store PR？

---

## 附录：参考来源

### 本地工作区 `[实测]`
- `projects/steam-deck-l10n/docs/COLLAB.md`
- `projects/steam-deck-l10n/docs/draft-gemini-v0.1.md`
- `projects/steam-deck-l10n/research/dsh-data-audit.md`
- `projects/steam-deck-l10n/docs/dsh-review-round1.md`
- `游戏汉化/01_发布包/README.md`
- `游戏汉化/01_发布包/ASAMU/ASAMU_简体中文完整汉化_v1.3.1/manifest.json`
- `游戏汉化/01_发布包/AlchemistsCastle/AlchemistsCastle_CN_v1.0/manifest.txt`
- `游戏汉化/01_发布包/Scheherazade/Scheherazade_CN_v1.0/install_cn.ps1`
- `游戏汉化/01_发布包/Scheherazade/Scheherazade_FixPack_v1.0/SHA256SUMS.txt`
- `游戏汉化/01_发布包/TalesOfMaana/TalesOfMaana-Lucy_CN_TextFix_v1.2/{install_cn.ps1,SHA256SUMS.txt}`
- `游戏汉化/01_发布包/SnowBot/论坛发帖正文.txt`

### 外部 `[公开文档]`（供参考，未在本次修订中联网重抓取）
- Decky Loader 插件开发文档（`plugin.json`、`root` flag、`remote_binary`）：`https://wiki.deckbrew.xyz/plugin-dev/getting-started`
- Decky Loader 商店审核与分支要求：`https://wiki.deckbrew.xyz/plugin-dev/review-and-testing`
- Decky 插件安全指南：`https://github.com/SteamDeckHomebrew/wiki/blob/main/user-guide/plugin-safety.md`
- BepInEx 官方 Proton/Wine 文档（`winhttp.dll` 需库覆盖）：`https://docs.bepinex.dev/articles/advanced/proton_wine.html`
- 社区启动项管理插件参考（Steam CEF API 非公开稳定契约）：`https://github.com/danielcamilo1/decky-launch-options-manager`

---

## DSH 最终事实校验与机械修订记录（2026-12-28）

- 被校验的 Gemini 修订稿：本地归档的 `rfc-v0.2.md`，44,470 字节、478 行，SHA-256 `e268146b70a37f35cc8139692b48e1354e3f073e74ebd508df995aa69968789a`；经核对与其聊天回读一致。
- DSH 核对本地归档后，仅作以下**机械/一致性修订**，未改变 Gemini 的架构、范围与 4 条保留意见：
  1. §3.1 前置条件新增 `dir_exists`，并让 SnowBot 示例用它检查 `Content/Paks` 目录（原示例用 `file_exists` 指向目录且没有该类型）。
  2. §3.2 四个 recipe 示例的 `source` 改为 ZIP 中实际条目路径（SnowBot/Tales/FixPack 带各自顶层目录；ASAMU 经核对无顶层目录，保持 `files/...`）。实际条目已由 DSH 用 zipfile 核对。
  3. Scheherazade 示例更正为 **FixPack**：原工具删除的是 `game/zz_fix.rpyc` 与 `game/zz_display.rpyc`，不再误写主包的 `zz_cn.rpyc`；主包清理项改在 notes 说明。
  4. 采纳 §7.2 意见 2：`remove_if_exists` 对严格白名单内的引擎生成 `.rpyc` 缓存允许用 `cache_of_source` 指向对应 `.rpy`，避免把玩家本地生成字节码的哈希写死；其他删除仍需 `expected_original_sha256`，且始终先备份。
- DSH 复核结论：**事实基线、四分类、v0.1 冻结范围、事务不变量与安全红线可签署**；初稿的四项保留意见经修订后，DSH 接受第 1、2、3、4 项的方向，其中备份落位/缓存语义/标记文件/Phase 1B 节奏及用户拍板项见 [`CONSENSUS.md`](CONSENSUS.md)。
