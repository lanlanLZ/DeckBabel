# Phase 1A Steam Deck 实机验证静态复核结论（Gemini）

> **复核人**：Gemini  
> **复核日期**：2026-12-29  
> **复核方式**：纯静态审阅（未运行测试、未修改源码或测试文件）  
> **审阅输入**：本地临时复核材料包（已由 `.gitignore` 排除，不入公开仓库；完整读取第 1–1714 行、95,829 字节）

---

## 1. 结论

**结论：通过（Approved — 同意 Phase 1A 离线核心与 A 类严格配方的 SteamOS 实机沙箱验证收口）。**

本次复核核验了新增的 *Tales of Maana: Lucy* 严格外部配方、更新后的可选真实包/原版测试、`deck-steamos-validation-2026-12-29.md` 实机报告、89 项测试原始日志及只读基线摘要。核心逻辑闭环、fail-closed 约束完好、实机证据链自洽且无过度宣称，未发现 P0/P1 阻断问题。

---

## 2. 三项重点复核结果

### 2.1 Tales 严格配方逻辑（`recipes/a-class/tales-of-maana.zh-cn.v1.2.sd-patch.json`）— **通过**

- **动作构成与计数一致**：全文件 750 行、118 个动作，严格对应 **57 个 `replace_file`**（`game/tl/zh/` 下 4 个根脚本 + `scripts/` 8 个 + `chapter_01` 15 个 + `chapter_02` 8 个 + `chapter_03` 14 个 + `chapter_04` 7 个 + `story/end.rpy` 1 个）+ **3 个 `add_file`**（`NotoSansSC-Lucy-Bold.ttf`、`NotoSansSC-Lucy-Regular.ttf`、`game/zz_cn_font.rpy`）+ **58 个 `remove_if_exists`**（57 个对应 `game/tl/zh/**/*.rpyc` + `game/zz_cn_font.rpyc`）。
- **依赖顺序与 fail-closed 约束正确**：
  - 全部 57 个 `replace_file` 均提供真实原版 `expected_original_sha256` 与补丁目标 `sha256`（首尾条目与只读基线 JSON 一致），**零 `allow_unknown_original`**。
  - 全部 58 个 `remove_if_exists` 均设置 `"cache_of_source": true` 且排在对应 `.rpy` 的 `replace_file` / `add_file` 之后，满足引擎 `earlier_new_hashes` 前置写校验；未无条件写入 PC 脚本互锁文件 `_cn_patch_installed.txt`，符合 `CONSENSUS.md` §2 共识。
  - 前置条件完整覆盖 `dir_exists("game")`、`dir_exists("game/tl/zh")`、`file_exists("game/options.rpy", sha256=...)` 及 `file_contains("game/options.rpy", substring='define config.version = "0.7-beta"', encoding="utf-8-sig")`，与实机基线中 `options.rpy`（8,367 B、`utf-8-sig`）一致。
- **可移植与版权边界**：无本机绝对路径（不含 Windows 盘符绝对路径、工作区绝对路径或本机用户目录路径），不含游戏或译文字节，`license` 字段如实标明译文许可限制、Noto Sans SC 子集 SIL OFL 1.1 与选项 B 只读采集来源。

### 2.2 测试覆盖与实机原版优先策略（`tests/test_real_archives_optional.py`）— **通过**

- **静态常驻守卫到位**：`RecipeStaticTests`（2 项）已更新为 5 份 A 类严格配方，`test_tales_recipe_is_strict_with_real_original_hashes` 对 `(57, 3, 58)` 数量、`("file_contains", "utf-8-sig")`、3 个 `add_file` 目标、`cache_of_source` 一一对应集合及零 `allow_unknown_original` 做了显式断言。
- **优先使用实机原版且不破坏跨平台回归**：
  - `_seed_asamu_originals()` 与 `test_real_scheherazade_fixpack_lifecycle()` 在 `STEAM_DECK_L10N_REAL_STEAM_COMMON` 存在时优先从实机 Steam 目录只读复制原版到 `Sandbox` 并核对 `expected_original_sha256`；未设置该环境变量时平滑回退到 PC 端作者原版备份 / FixPack 内 `original/`。
  - `test_real_installed_originals_match_strict_recipes()` 与 `test_real_tales_lifecycle_from_installed_originals()` 在未设 `REAL_STEAM_COMMON` 的 PC 上按设计 `skip`（PC 实跑 `89 tests, skipped=2`），在 Deck 上 0 skip 全量跑通。
  - Tales 全生命周期测试真实复用了实机 `game/tl/zh`（含 57 个 `.rpy` 与 57 个原版 `.rpyc`）及 `game/options.rpy` 的沙箱副本，验证了 `dry-run`（含 `generated_cache_will_be_removed_and_backed_up` 警告且无落盘）→ `apply`（60 写入哈希 + 58 缓存删除）→ `status`（`installed`、零外部修改）→ `rollback --purge-backup`（57 原版 `.rpy`、57 原版 `.rpyc` 逐项恢复到原 SHA-256、3 个新增文件与 `zz_cn_font.rpyc` 不存在）。
  - 非 A 类及无 manifest 拒绝矩阵继续保留对无 `--manifest` 的 Tales 包返回 `NEEDS_MANIFEST / MANIFEST_REQUIRED`（exit 2）的断言。

### 2.3 证据链与口径一致性 — **通过**

- **环境与日志对齐**：SteamOS `3.9.10` / Python `3.14.6` / `ext4` 下显式把 `TMPDIR` 指向 ext4 缓存目录（绕开 `tmpfs`），补齐了 Windows 无法覆盖的 `ext4` 大小写、`fsync_dir`、POSIX symlink 与 Python 3.14 兼容性验证。原始日志逐条核对确为 89 项（78 项核心/安全/合成 + 2 项配方静态 + 9 项可选真实资产），全 `ok`、0 skip、耗时 `47.870s`。
- **只读与零残留实证**：测试前后只读探针输出逐字节一致（SHA-256 `EC49CF9D78E01032BA77C638DC627D2BB7EF45D4E253B68C92507835F4D2AD1F`），证明未改动四款真实游戏目录；Deck 临时测试副本与本地传输 tar 已清理。
- **无过度宣称**：验证报告、状态文档与复核包均明确界定“本次仅证明 Phase 1A `core + cli` 在 SteamOS ext4 临时沙箱中对真实包与真实原版基线通过验证，不等于在真实游戏目录安装过补丁、启动过游戏或完成 Decky UI / Phase 1B 验收”。

---

## 3. 非阻塞意见（备忘，不阻断本轮收口）

1. **Tales `options.rpy` 强哈希前置条件的维护权衡**：当前 `preconditions` 同时包含 `file_exists(sha256=...)` 与 `file_contains("0.7-beta", encoding="utf-8-sig")`。前者严格 fail-closed 是安全的；若未来发现 Windows/Proton 与 Linux 原生版仅因换行符（CRLF/LF）或无关注释导致 `options.rpy` 哈希不同，可优先以 `file_contains` + 57 个 `.rpy` 的 `expected_original_sha256` 兜底，届时再按实测决定是否放宽 `options.rpy` 整文件哈希。
2. **可选补充 Tales 沙箱失败闭环用例**：当前 ASAMU 有 `test_real_asamu_wrong_original_fails_closed`，Tales 可选真包测试仅覆盖正向全生命周期；后续有空可顺手补一条在沙箱中篡改 `options.rpy` 或单个 `.rpy` 触发 `PRECONDITION_FAILED` / `ORIGINAL_HASH_MISMATCH` 的真实包负例（目前合成测试已覆盖，不阻塞）。
3. **实机基线测试的“干净安装”前提说明**：`test_real_installed_originals_match_strict_recipes()` 断言四款已装游戏均处于未打补丁的干净原版状态。后续若用户决定对某款真实游戏执行实机 `apply` 体验，再设置 `STEAM_DECK_L10N_REAL_STEAM_COMMON` 跑该用例会按预期失败，建议在该用例 docstring 留一句提示即可。
4. **只读基线中的 `home_fs_type: "ext2/ext3"` 与内部复核包隐私清理**：
   - `deck-readonly-baseline-2026-12-29.json` 中 `home_fs_type` 来自 Linux `statfs` 共享魔数（`0xEF53`），结合同文件的 `home_df_line` 与 `block_fstype: "ext4"` 可确认确为 `ext4`，并无矛盾，可保留原样。
   - 脱敏报告与基线 JSON 未含敏感信息；但本轮临时复核材料包 `phase1a-deck-validation-bundle.md` §1 出现了实机内网 IP，未来若初始化公开 Git 仓库，请确保仅将脱敏文档入库，不要把内部复核 bundle 推至远端。
5. **配方静态检查可顺手加一条本机 home 路径断言**：`test_strict_recipe_set_is_complete_and_portable` 原先检查了 Windows 盘符绝对路径与工作区绝对路径；后续已顺手补上本机 home 路径断言，进一步防呆。

---

## 4. 未验证边界

- 本轮为纯静态复核，未在本地或 Steam Deck 独立执行 `unittest`，运行数据以 `research/deck-tests-full-2026-12-29.log` 与 DSH 报告为准。
- 尚未核对 bundle 外的 `recipes/a-class/README.md`、`research/a-class-real-audit.md` §10 及 `docs/PHASE1A-STATUS.md` 全文差异（仅见 bundle §7 摘要）。
- 尚未对任何真实 Steam 游戏目录执行 `apply`、尚未在游戏模式启动验证中文渲染、尚未进入 Phase 1B（Decky UI 与最小 LAN 上传）。
