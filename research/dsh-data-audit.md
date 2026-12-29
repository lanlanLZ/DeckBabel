# DSH 数据核查：Steam Deck 汉化补丁适配的本地证据

> 核查人：DSH  
> 日期：2026-12-28  
> 范围：本地工作区 `游戏汉化/01_发布包`、`游戏汉化/03_项目`、`Steam-Game-Localization-Projects/index.json` 与本地 `README`、`steam-patch-badge/data/g`。  
> 方法：只读脚本检查 ZIP 目录/UTF-8 标记/压缩方式/解压体积；逐项阅读各项目打包的 `.ps1`/`.bat`/`.md`；与公开索引交叉核对。**没有运行任何 Windows 安装脚本，没有 Steam Deck 实机验证。**

## 1. 结论先行

1. **口径要先修正**：公开索引有 12 个项目，但工作区真实项目是 **13 个**。`BrainBread2`（AppID 346330，Source 引擎）归档于 2026-12-27，尚未进入 12-19 生成的公开 `index.json`。`01_发布包` 则是 12 个目录：包含 `BrainBread2`，但不含 `Vermintide1` 的成品目录。
2. **本地 12 个公开项目不是 Gemini 初稿所说的“绝大多数是普通文件覆盖”**。按“补丁实际怎么生效 / 是否会改动代码”重新归并，互斥四类（仅本批本地样本，不是全网统计）：
   - **A. 纯数据文件的整文件操作（可移植性最高）**：`ASAMU`、`Scheherazade`、`TalesOfMaana`、`SnowBot` — **4 / 12**。
   - **B. 必须运行专用二进制差分/区段补丁逻辑**：`35MM`、`AfterHours` — **2 / 12**。初稿把它们和 `data.win`/UPK 一样放进 T1 是误判。
   - **C. 替换或加载可执行代码 / 运行时框架**：`AlchemistsCastle`、`BeatTheGame`、`KOPP1`、`ShellShockLive` — **4 / 12**。其中前三个是 Unity 托管 DLL/程序集替换，ShellShockLive 是 BepInEx 6 + winhttp 代理注入且是联机游戏。
   - **D. 无独立可部署包 / 依赖外部工坊状态**：`Vermintide1`（仅源码存档，无成品）、`Vermintide2`（改依赖工坊 `Skip Intro` 的 `.mod`，需 MODDED REALM）— **2 / 12**。
   - `BrainBread2` 是第 13 个：**Workshop-only 纯数据订阅**，不能当普通 zip 安装流程处理。
3. **当前 12 个公开项目的 ZIP 全部由 Deflate/Store 构成、非 ASCII 文件名都带 UTF-8 标志位，没有发现 GBK/CP936 乱码样本**。这不能说明整个生态不存在旧编码包，但说明初稿把编码探测列为“普遍首要障碍”没有本地证据；应降级为防御性兼容测试。
4. **没有本地证据支持市场占比推断**。`steam-patch-badge/data/g` 有 152 个索引桶，但它与公开库并不能回答“全社区 T1/T2/T3/T4 各占多少、直链/网盘与 rar/7z 占比”；这些应明确标为未知，不能用本批 12 个项目冒充市场分布。

## 2. 本地包清点

所有体积为字节；条目数/解压体积由 Python `zipfile` 对实际包读取；`UTF-8` 列只统计非 ASCII 条目是否全部带通用标志位 11（0x800）。压缩方式 `8` 为 Deflate，`0` 为 Store。

| 项目（公开索引 slug / AppID） | 本次核查归档 | 压缩包体积 | 条目 | 解压体积 | 非 ASCII 条目 / 缺 UTF-8 标志 |
|---|---|---:|---:|---:|---|
| 35MM / 466500 | `35MM/35MM_NS_CN_Patch_v1.2.zip` | 2,532,040 | 20 | 9,128,396 | 6 / 0 |
| ASAMU / 278360 | `ASAMU/ASAMU_简体中文完整汉化_v1.3.1.zip` | 65,995,894 | 17 | 71,587,619 | 0 / 0 |
| After Hours / 989040 | `AfterHours/AfterHours_汉化补丁_v1.0.zip` | 37,325,726 | 10 | 41,032,542 | 7 / 0 |
| Alchemist's Castle / 726340 | `AlchemistsCastle/AlchemistsCastle_CN_v1.0.zip` | 1,628,317 | 8 | 4,735,571 | 5 / 0 |
| Beat The Game / 543100 | `BeatTheGame/BeatTheGame_CN_v1.0.zip` | 11,793,436 | 7 | 27,924,785 | 0 / 0 |
| KOPP1 / 231740 | `KOPP1/KOPP1_CN_Patch_Steam_v2.zip` | 4,198,419 | 10 | 92,652,789 | 0 / 0 |
| Scheherazade / 334850 | `Scheherazade/Scheherazade_CN_v1.0.zip` + `Scheherazade_FixPack_v1.0.zip` | 17,495,029 + 337,966 | 161 + 21 | 33,291,773 + 378,801 | 3 / 0；FixPack 0 / 0 |
| ShellShock Live / 326460 | `ShellShockLive/ShellShockLive-zhCN-Mod-v1.0.3-JSGME.zip` | 65,658,406 | 268 | 111,352,504 | 267 / 0 |
| SnowBot / 4243940 | `SnowBot/SnowBot汉化补丁_v1.0.zip` | 22,568,216 | 4 | 35,569,712 | 4 / 0 |
| Tales of Maana: Lucy / 2461990 | `TalesOfMaana/TalesOfMaana-Lucy_CN_TextFix_v1.2.zip` | 1,869,167 | 68 | 3,163,902 | 1 / 0 |
| Vermintide 2 / 552500 | `Vermintide2/VCNFix-自用版.zip` + 顶部 `install.ps1` / `uninstall.ps1` | 13,228 | 6 | 28,779 | 3 / 0 |
| BrainBread2 / 346330（索引外第 13 项） | `BrainBread2/BrainBread2-zh-CN-fix-v3.0.1.zip` | 26,621,594 | 84 | 62,842,880 | 0 / 0 |

补充：

- `BrainBread2` 最新 v3.0.1 的解压内容为 57 个 data 文件、24 个 scripts 文件、2 个 resource、1 个 maps(bsp)，没有 EXE/DLL 或运行时注入；SHA-256 `f6c50647f4c2218bc8bad42bc391effae25c098dfb7d63ab1f585d21d9a86611`。归档 README 说明只能走 Steam 创意工坊订阅（工坊 3863599089），游戏只挂载 Workshop 版，无向游戏目录拷贝的安装器；`01_发布包` 还保留 v1.0.6/v2.0.0/v3.0.0 历史版本。
- `KOPP1` 的公开 `release_tag` 为 `null`（索引说明旧译授权未确认），**公开仓库不应据此发布**；但本地 `01_发布包/KOPP1` 确有 Steam v2 zip，可仅作内部技术样本。
- `Vermintide1` 在本地只有源码/工坊 bsp 等历史归档，没有 `01_发布包/Vermintide1`，公开索引亦无 `release_tag`。其 Stingray + D3D11 代理属于源码级风险样本，不能计为可自动部署成品。
- 所有被检查的 ZIP 未使用加密或异常压缩方式；Scheherazade 主包混合 Store(0) 与 Deflate(8)，其余均为 Deflate(8)。

## 3. 逐项安装行为

### 3.1 可移植的纯数据文件操作（A 类）

- **ASAMU v1.3.1**：`install.ps1` 通过 Steam 注册表、library VDF 与盘符扫描定位 `ASAMU/CookedPC`；校验源文件/目标文件并用 PowerShell `Copy-Item` 覆盖 11 个载荷（`ASAMU.int`、`Startup.upk`、`Startup_LOC_INT.upk`、7 张 Maps 等）。备份在游戏目录内 `_ASAMU_CN_backup`，已存在则不重复覆盖备份。典型可转成 T1 的文件清单：先检查原文件 MD5（脚本自带 `manifest`/`files` 哈希清单）、备份、覆盖、校验目标 MD5。Windows 脚本/注册表/盘符搜索必须换掉。
- **Scheherazade v1.0 + FixPack v1.0**：Ren'Py 6.18。主包把 `game/` 下新增脚本与字体复制到目标，并删除旧的 `zz_cn.rpyc` / `zz_cn_patterns.rpyc`；FixPack 替换 3 个原编译 `.rpyc`/新增 2 个 `.rpy`，删除对应旧缓存，备份在游戏内 `game/_backup_fixpack_<timestamp>`。关键不是二进制，而是**显式删除引擎生成缓存**（`.rpyc`）；安装与两包顺序也不能乱。
- **Tales of Maana: Lucy v1.2**：Ren'Py 8.3.7。`install_cn.ps1` 要求 `game/options.rpy` 的 `config.version == "0.7-beta"`（`-Force` 可绕过）；把 `tl/zh` 备份到 `_cn_patch_backup/<时间>/tl_zh`，复制 `.rpy`、字体与 `zz_cn_font.rpy`，逐个删除同名旧 `.rpyc`，最后写 `_cn_patch_installed.txt`。脚本用 WinForms `FolderBrowserDialog` 选目录，还有“设置字体参数”等分支；跨平台时应把版本检查、备份、新增/覆盖、缓存删除、完成标记全部建模为声明式操作，不能照搬 UI。
- **SnowBot v1.0**：UE5.3 纯新增。安装 `.bat` 只把 `SnowBot_zh_P.pak` 复制到 `Content/Paks`（如有旧同名文件需考虑覆盖与否）；不改任何原文件，卸载只需删除新增 pak；如果未来补丁涉及运行时生成的缓存需另行声明。**最容易做到“零残留卸载”，适合作为第一个端到端黄金样本。**

### 3.2 专用二进制补丁器（B 类）

- **35MM v1.2**：`apply.ps1` 读取 `manifest.json` 与 10 个自研 `.dpk`（`3DMP` 差分格式，多操作码/区段）。逐文件验证原 MD5 → 将 delta 应用到原文件 → 校验 patched MD5；若已是 patched 则跳过（可重复执行）；备份到 `35MM_Data/_CN_patch_backup`；`restore.ps1` 反向恢复。它操作的是游戏数据文件，不等于运行时代码注入，但**没有通用拷贝工具能安装**，且 `.ps1` 不能直接在 SteamOS Game Mode 跑。
- **After Hours v1.0**：`apply.ps1` 读 `patch.bin`：头计数 + 多次 `(offset, length, bytes)` 区段写入 `data.win`，验证原/补丁后 MD5，备份 `data.win.bak`。同样是专有差分/区段脚本，需要独立移植解析器及测试；初稿将其归 T1 并选作 Phase 1B 验收对象不成立。
- DSH 备注：这两个项目的作者与补丁数据均在本地，**后续若做，应把算法用纯 Python 重写为受限的字节区段/delta 操作并逐字节对拍**；不要尝试在 Deck 上用 Wine 执行 PowerShell。它们是 Phase 2+，不是 v0.1 必要范围。

### 3.3 可执行代码替换 / 运行时框架（C 类）

- **Alchemist's Castle v1.0**：安装 `.bat` 定位 `AC.exe`，备份并用 `ACChinese.dll` 替换 `AC_Data/Managed/Assembly-CSharp.dll`（字体相关逻辑也在托管 DLL 里，README 提及动态 OS 字体回落）。是 Unity MonoT2 级代码替换；可能对 Mono 运行时/游戏版本敏感，需把可执行代码与纯数据明确分开。
- **BeatTheGame v1.0**：归档只有 7 个文件：5 个 `beat_Data` 下 `level2/3/4/resources.assets/sharedassets0.assets` + `Managed/UnityEngine.UI.dll`，README 要求手动拖入覆盖，没有安装脚本/自动备份，卸载依赖 Steam 校验文件。虽然人工拷贝可安装，但改的是 UnityEngine.UI 程序集，属于 T2 代码改动；**不适合作为无需确认的自动适配 T1 样本**。
- **KOPP1（Knights of Pen and Paper +1）v2**：`install.ps1` 备份到 `knightspp_Data/_原版备份` 后复制 `resources.assets`、`resources.assets.resS`、`Managed/Assembly-CSharp.dll`；`uninstall.ps1` 反向。它是 T2（托管游戏程序集 + 大资源包），并非纯静态资源；而且公开 Release 缺位，只可内部测试。
- **ShellShockLive v1.0.3 JSGME**：归档 268 条（非 ASCII 267 条全 UTF-8 flag），`MODS/ShellShockLive 简中精修` 内含 `winhttp.dll`、Doorstop、BepInEx 6、XUnity.AutoTranslator、`.doorstop_version`、`dotnet/`、`unity-libs/`、242 个 DLL 等。README 要用户安装 JSGME.exe、启用 MOD，可能 UAC；运行后 BepInEx 在自身目录写 interop/config/logs，原作者卸载脚本需清理残留。**BepInEx 官方 Proton/Wine 文档明确说 `winhttp.dll` 代理在 Wine 默认不生效，需要在 winecfg 配置 winhttp 库覆盖**；因此它需要 T2 专属步骤与实机验证。游戏带 ACTk HackDetector 等在线检测，尽管作者实测联机暂未见异常，产品应把它列为**高风险/默认不自动启用**，不提供任何反作弊绕过。
- **Vermintide1（D 类而非 C 类成品）**：源码为 Stingray + D3D11 代理，仅存档、无 Release；Wine/Proton 图形栈/DXVK 下禁止默认自动注入渲染层代理，且无成品可测。

### 3.4 第三方工坊状态 / 无成品（D 类）

- **Vermintide2**：成品只有 `skip_intro.mod`/安装脚本；脚本覆盖 `steamapps/workshop/content/552500/1395453301/skip_intro.mod`，要求用户先订阅第三方 `Skip Intro` 并启动一次游戏生成目录，还要求 MODDED REALM、仅启用 VMF 等。它修改的是**外部 Workshop 缓存**，游戏/Mod 更新、退订或 VAC 风险均不由补丁控制，v0.1 直接排除。
- **Vermintide1**：无成品包，仅源码存档，不纳入可部署样本。
- **BrainBread2（第 13 项）**：纯数据（57 data + 24 scripts + 2 resource + 1 bsp），仅通过创意工坊挂载，不向游戏目录写文件、不含 EXE/DLL/反作弊绕过；对工具而言是“外部订阅型内容”，不进入文件事务引擎，最多做信息提示/跳转工坊。

## 4. 跨系统障碍的证据等级

| 初稿提出的障碍 | 本地核查后的等级 | 说明 |
|---|---|---|
| 大量 GBK/CP936 压缩包导致乱码 | **本批样本未出现，保留为兼容性测试项** | 12 个包所有非 ASCII 条目均有 UTF-8 flag；当前包主要为英文游戏路径，中文多在说明/脚本/少量资源名。不能推断外部历史包，仍需探测 cp437→gb18030。 |
| ext4 大小写敏感必然导致覆盖错位 | **需要改写为防御性要求，非已知本批故障** | 本批打包路径与目标大小写一致（未见实测失败）；Wine 的 Windows API 通常做不区分大小写查找，但 Linux 端直接解包/复制可能产生双份或落错新文件。因此仍应映射真实大小写并拒绝冲突，但不要把它写成已验证的主因。 |
| Windows 批处理/PowerShell 不能直接执行 | **已证实，10/12 项目带 Windows 脚本** | 35MM、AfterHours、AlchemistsCastle、ASAMU、KOPP1、Scheherazade（2 包）、ShellShockLive（JSGME/清理 bat）、SnowBot、TalesOfMaana、Vermintide2 均含 `.ps1/.bat` 或 JSGME.exe；BeatTheGame 需手拖，Vermintide1 无成品，BrainBread2 无安装器。核心必须原生实现文件操作。 |
| 字体兜底是核心痛点 | **部分真实，但无法解决引擎位图/TMP/UPK 缺字，且不属首批** | AlchemistsCastle 的 DLL 可能依赖 OS 字体；其余多数自带字体/字形数据；把字体注册表改写留到 Phase 2 可选功能。 |
| 直接运行 `.exe` 安装器/脚本 | **同意硬拒绝** | 本地补丁包含自研 PowerShell 差分，不能靠 Wine 静默执行；统一转声明式。 |
| 代理 DLL/反作弊风险 | **真实且集中** | ShellShockLive 需 winhttp override + 运行期写 generated paths + 联机检测；Vermintide1 仅源码 D3D11；BepInEx 官方指南要求手工库覆盖，不能假设“复制 winhttp.dll 就生效”。 |
| Decky `root` 风险 | **初稿正确，可规避** | 官方 Decky 插件模板/文档：`plugin.json` 的 `root` flag 明确提示“仅真正需要时使用”；本项目写游戏库与 `~/.local/share` 由 deck 用户可写，v0.1 不需要 root。 |

参考公开资料（均为适配建议的辅助依据，不是本地实测结论）：

- Decky Loader 插件开发文档（`plugin.json`、`root` flag、前后端结构、`remote_binary` 审计）：[Deckbrew Getting Started](https://wiki.deckbrew.xyz/plugin-dev/getting-started)
- BepInEx 官方 Proton/Wine 文档（`winhttp.dll` 在 Wine 默认不生效、需要库覆盖）：[Running under Proton/Wine](https://docs.bepinex.dev/articles/advanced/proton_wine.html)
- 社区启动项管理插件参考（提醒：Steam CEF API 非稳定公开契约，v0.1 不应依赖）：[decky-launch-options-manager](https://github.com/danielcamilo1/decky-launch-options-manager)

## 5. 对 v0.1 范围的 DSH 建议

**v0.1 只做 A 类四项目验证闭环，先离线核心，不碰 launch options、注册表字体、LAN 上传服务器和订阅源。**

1. **输入格式**：仅 `.zip`（Deflate/Store）+ 明确的 `sd-patch.json`（或先命名 `recipe.json`）规则；不做无清单自动猜目录。对现有包可先人工维护 4 个项目的最小 recipe，作为黄金测试。
2. **四个黄金样本的覆盖**：
   - SnowBot：纯新增（add-only）→ 卸载零残留；
   - ASAMU：既有文件覆盖（有备份）→ 覆盖前原文件哈希校验、失败回滚；
   - Scheherazade：新增/覆盖 + 显式删除旧 `.rpyc` 缓存 → `remove_paths` 先备份再删除，回滚恢复；
   - Tales of Maana：版本检查（`config.version`）+ 备份 + 新增/覆盖 + 删除旧 `.rpyc` + 完成标记；对版本不符默认拒绝。
3. **动作原语保持最小**：`add_file`、`replace_file`、`remove_if_exists`（限定 recipe 显式列出的相对路径且必须备份）；禁止 shell/命令/注册表字段。每个覆盖/删除动作都写 `expected_original_sha256` 或显式 `any_version` 风险标记（默认拒绝）。目标文件写入后校验目标 SHA-256。
4. **不碰** `35MM`/`AfterHours` 的二进制补丁、`AlchemistsCastle`/`BeatTheGame`/`KOPP1` 的 DLL、`ShellShockLive` 的 winhttp/BepInEx、`Vermintide2` 的工坊缓存。它们保留在路线图并明确“不支持原因”，避免为了样本覆盖率引入任意代码执行。
5. **事务持久性**：
   - 暂存/解压在插件状态目录可以，但最终替换的临时文件必须建在**目标文件同一目录**（保证 `os.replace` 同文件系统原子性）；写完 `fsync` 文件与父目录；备份完成并 `fsync` 后才允许覆盖。
   - 事务日志采用“意图先写、每步确认”的 WAL；崩溃恢复时幂等重放/回滚，不能只信内存状态。
   - 只允许对已退出且 `buildid` 未变化的游戏操作；开始写前重新核对所有目标原文件哈希，发现变化即中止（乐观并发检查，不假设能锁住 Steam/游戏）。
   - 校验每个路径组件都在游戏根内且不是 symlink；拒绝 `..`、绝对路径、`\` 混入的异常名、硬链接/特殊文件；备份放用户私有目录，插件升级/卸载默认保留到显式清理。
6. **验证**：Windows/Linux 两边跑相同 core 单元测试 + 假 Steam 库夹具；Linux 上创建大小写混合/只读/断链 ZIP 的对抗测试。实机前不得宣称“支持 Steam Deck”；需用户确认是否有实机与目标 SteamOS/Decky 版本。

## 6. 未解决与待用户拍板

- **未实测**：Steam Deck 实机、SteamOS/Decky Python 版本、`DECKY_PLUGIN_RUNTIME_DIR` 升级持久性、Steam CEF 接口、游戏运行检测方式、外接卡挂载/权限、Proton 字体及 `user.reg` 行为。
- **未统计**：全网汉化补丁格式分布、`.rar/.7z/.exe` 占比、直链/网盘比例——本地 12 个样本不支撑市场结论。
- 需要用户决定：目标硬件、是否独立新仓、v0.1 是否接受“只支持 A 类四项目且需作者 recipe”、LAN 扫码上传是进 MVP 1B 还是后置。DSH 默认建议：先 `core+cli` 四样本闭环；LAN 上传作为 1B 单独安全评审；其余高风险类型只做清晰拒绝与路线图。
