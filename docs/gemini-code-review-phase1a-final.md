# Phase 1A 最终收口复核报告（Gemini）

> **复核人**：Gemini  
> **复核日期**：2026-12-28  
> **复核方式**：仅静态审阅（未运行测试、未修改任何源码或测试文件）  
> **审阅输入**：
> - [`docs/gemini-code-review-phase1a.md`](gemini-code-review-phase1a.md)（178 行，原始 P0/P1/P2 发现与编号基准）
> - [`docs/dsh-fix-round1.md`](dsh-fix-round1.md)（67 行，DSH 逐项修复对照与验证记录）
> - 本地临时审阅材料 `research/phase1a-review-fixes.diff`（957 行 unified diff，完整读取第 1–957 行；已由 `.gitignore` 排除，不入公开仓库）
>
> **编号说明**：本报告严格沿用原始初审报告 `docs/gemini-code-review-phase1a.md` 与 `docs/dsh-fix-round1.md` 的编号（P0-1、P1-1～P1-6、P2-1～P2-11）。  
> **行号说明**：下文中「diff 行号」指 `research/phase1a-review-fixes.diff` 内的绝对行号，「源码行号」指 diff hunk 头 `@@` 推算出的修复后文件自身行号（`+` 侧）。

---

## 1. 最终结论

**结论：同意收口（Approved to Close Phase 1A — 静态审阅通过）。**

- 原始报告提出的 **1 个 P0（P0-1）与 6 个 P1（P1-1～P1-6）均已在代码中实质闭合**。
- DSH 顺手处理的 **6 项 P2（P2-1、P2-2、P2-3、P2-5、P2-10 部分、P2-11 部分）实现方向正确**，其中 `file_contains` 上限确为 `16 MiB`（`16 * 1024 * 1024`），与初审建议及 `dsh-fix-round1.md` 一致。
- 逐行检查 957 行 diff 后，**未发现新引入的 P0/P1 级阻断问题或回归**。
- 仍有若干低风险纵深防御 / 边界小项与后置 P2（均不阻塞 Phase 1A 收口），集中记录在第 4 节供 Phase 1B 前清理。

---

## 2. 原始 P0 / P1 逐项闭合核验

| 编号 | 原始问题摘要 | 状态 | 静态闭合证据（diff 行号 / 源码位置） |
| :--- | :--- | :--- | :--- |
| **P0-1** | 多个 `add_file` 共用同一新建父目录时重复加入 `created_dirs`，第二个动作必抛 `TARGET_CHANGED` | **已闭合** | `core/tx_engine.py`（diff `184, 194-198`）：`build_plan()` 引入按 `casefold()` 索引的 `planned_dirs: set[str]`，每个缺失父目录仅归属首个创建它的 `add_file` 动作；`apply()` 的 `recheck = build_plan(...)` 同样每次新建空集合，保持确定性。测试：`tests/a_class_fixtures.py`（diff `438, 448, 456, 464`）已给 Scheherazade（`game/tl/chinese/`）和 Tales（`game/fonts/`）各补第 2 个共享新父目录的文件；`tests/test_a_class_four_projects.py`（diff `476, 486-491`）断言 `created_dirs` 无重复；`tests/test_security_regressions.py`（diff `838-874`）覆盖 `new/deep/` 双文件规划与崩溃恢复。 |
| **P1-1** | `_ensure_created_dirs` 与 `_remove_created_dirs_if_empty` 未逐级校验祖先 symlink/reparse point | **已闭合** | `core/tx_engine.py`（diff `224-242`）：`_ensure_created_dirs()` 改为调用 `guard_path(root, rel_checked, field="created_dirs", allow_missing_parents=True, must_be_file_if_exists=False)`，逐级检查祖先链 `is_link_like`、`S_ISDIR` 及大小写冲突，随后再次校验 `g.path.parent` 存在且为真实非链接目录；`diff 296-305`：`_remove_created_dirs_if_empty()` 同样先经 `guard_path()` 全链校验，异常直接 `continue`，仅对真实非链接目录调用 `os.rmdir(g.path)`。 |
| **P1-2** | `rollback(purge_backup=True)` 对 `backup_tx_dir` 调用 `.resolve()` 后 `rmtree`，可被 symlink/junction 诱导误删外部目录 | **已闭合** | `core/tx_engine.py`（diff `321, 329, 361`）在 `TX_BEGIN`、`state`、`ROLLBACK_BEGIN` 持久化 `backup_root`；diff `374-376` 删除前改为调用 `_purgeable_backup_tx_dir(appid, state)`（diff `385-426`），不再调用 `.resolve()`，改为检查绝对路径、`tx_dir.name == tx_id`、`backup_root` 存在且非链接、`tx_dir.relative_to(backup_root)` 恰好为 3 段 `<appid>/<patch_id>/<tx_id>`，并逐级 `lstat_or_none` + `is_link_like` + `S_ISDIR` 校验，违例抛 `BACKUP_PURGE_REFUSED`。测试：`tests/test_security_regressions.py`（diff `905-932`）用真实 symlink/junction 验证诱饵文件保留。 |
| **P1-3** | 缺少目标文件系统上已有异大小写同名文件/目录的冲突检测 | **已闭合** | `core/path_guard.py`（diff `62-80, 85-91, 99-103`）：`guard_path()` 新增 `exact_case_matches()`，在每一级已存在祖先目录及目标父目录上调用 `os.scandir()` 对比 `casefold()`，发现任何 `name != component` 的变体（含 ext4 并存双变体）即抛 `TARGET_CASE_COLLISION`；并在 `st is None and matches` 时做纵深拦截。因外层循环只有在前一级为已存在非链接目录时才继续，调用 `os.scandir(cur)` 均满足前置条件。测试：`tests/test_security_regressions.py`（diff `934-952`）覆盖目录与叶子两种异大小写碰撞。 |
| **P1-4** | `is_forbidden_payload_path` 遗漏 `.asi` / `.pyd` / `.pyc` / `.pyo` / `.ocx` / `.sys` / `.drv` / `.hta` / `.dpk`、`.so.*` 与 `doorstop_config.ini` | **已闭合** | `core/path_guard.py`（diff `17, 22, 51-54`）：`_FORBIDDEN_SUFFIXES` 补齐全部 9 项扩展名，`_FORBIDDEN_COMPONENTS` 补入 `"doorstop_config.ini"`，叶子新增 `".so." in parts[-1]` 拦截带版本号共享库。测试：`tests/test_manifest.py`（diff `738-750`）覆盖新增黑名单项及 A 类合法数据负例。 |
| **P1-5** | `inspect` 对无清单 B/C/`NEEDS_MANIFEST` 返回 `ok:true`/exit `0`，与有清单非 A 类返回 `ok:false`/exit `2` 不一致 | **已闭合** | `core/classifier.py`（diff `134-142`）：无清单分支统一返回 `ok: False`、`supported: False`、`error: {"code": "MANIFEST_REQUIRED" | "UNSUPPORTED_PATCH", "message": reason}`；配合 `cli/main.py` 现有退出码逻辑 `0 if report.get("ok") else 2`，非 A 与无清单全部返回 exit `2` 且 `--json` 保持纯净。测试：`tests/test_cli_end_to_end.py`（diff `536-551`）验证 `NEEDS_MANIFEST`、`B`、`C` 三类均返回 exit `2`、纯 JSON 且 `stderr == ""`。 |
| **P1-6** | 并发新建空目录可能被 `recover()` 按计划列表误删 | **已闭合** | `core/tx_engine.py`（diff `247-258`）：`os.mkdir()` 前先 `append` 持久化 `DIR_CREATE_INTENT`，若捕获 `FileExistsError` 则写入 `DIR_CREATE_CONFLICT` 再抛 `TARGET_CHANGED`，成功后 `fsync_dir` 并写 `DIR_CREATED`；diff `261-291`：`_remove_created_dirs_if_empty(root, source_tx_id)` 改为读取源事务 WAL（diff `353` 使用 `str(spec.get("original_tx_id") or tx_id)`，正确覆盖 `apply` 失败恢复与 `rollback` 二次崩溃恢复），仅清理存在 `DIR_CREATE_INTENT`/`DIR_CREATED` 且未被 `DIR_CREATE_CONFLICT` 否决的空目录。测试：`tests/test_security_regressions.py`（diff `876-903`）在 `after_DIR_CREATE_INTENT_0` 钩子制造竞态并验证恢复后外部目录保留。 |

---

## 3. 顺手修复的 P2 与回归检查

| P2 编号 | 核验结果 | 证据（diff 行号） |
| :--- | :--- | :--- |
| **P2-1 `buildid` 死警告** | **已闭合**。移除 `build_plan()` 中的 `BUILDID_MISMATCH` 硬抛，统一为警告 `"buildid_not_in_target_builds_warning_only"`，仍由逐文件 SHA-256 把关；单测已同步更新。 | `core/tx_engine.py`（diff `175-177, 205-209`）、`tests/test_tx_engine_core.py`（diff `514-516`） |
| **P2-2 多文件拆分 ZIP 聚合炸弹** | **已闭合（附小建议）**。总解压 ≥ 8 MiB 且 `total_compressed > 0` 时检查聚合压缩比。*小建议见 §4.1-4。* | `core/archive_zip.py`（diff `115-121`） |
| **P2-3 `file_contains` 无大小上限** | **已闭合**。读取前检查 `g.stat.st_size > 16 MiB` 并抛 `PRECONDITION_FAILED`。 | `core/tx_engine.py`（diff `154, 162-167`） |
| **P2-5 `UNDO_SKIPPED` 残留 `restore.tmp`** | **已闭合**。`replace` 与 `remove` 的 `already_original` 分支均先调用 `_cleanup_own_temp` 再写 `UNDO_SKIPPED`。 | `core/tx_engine.py`（diff `337, 345`） |
| **P2-10 路径加固** | **已闭合（剩余 cp437 警告/头一致性已后置）**。`validate_relpath` 新增 Windows 保留设备名、Unicode 双向控制符与单组件 > 255 UTF-8 字节检查。 | `core/path_guard.py`（diff `11-12, 30-31, 39-42`）、`tests/test_manifest.py`（diff `719-730`） |
| **P2-11 测试卫生** | **已闭合**。删除无效表达式 `fx.assert_original if False else None`；CLI JSON 错例补 `self.assertEqual(err, "")`；新增 4 项安全回归与 `inspect` 非 A 测试。 | `tests/test_tx_engine_core.py`（diff `503`）、`tests/test_cli_end_to_end.py`（diff `528, 536-551`）、`tests/test_security_regressions.py`（diff `785-956`） |

**回归检查**：通读全部 957 行 diff，确认 `dict` 解包顺序（`{**base, "ok": False, ...}`）、`original_tx_id or tx_id` 空值兜底、`guard_path` 扫描前提、`planned_dirs` 跨动作隔离与 `recheck` 确定性、`state` 跨 `apply`→`rollback` 对 `backup_root` 的透传均无逻辑回归。

---

## 4. 剩余非阻塞观察与后置 P2（Phase 1B 前清理）

### 4.1 本次 diff 审阅新增的微边角观察（不阻塞收口）

1. **同一 recipe 内异大小写新父目录推迟到 `apply` 才暴露**（P0-1 微边角，diff `194-198`）：若某 recipe 同时含 `new/Fonts/a.txt` 与 `new/fonts/b.txt`，`dry_run` 因目标尚不存在而放行，`apply` 创建 `new/Fonts` 后第二个动作会在 `guard_path` 触发 `TARGET_CASE_COLLISION` 并安全中止进入待恢复态。建议在 `build_plan()` 对 `planned_dirs` 同时记录原始拼写并比对大小写不一致，让 `dry_run` 提前拒绝。
2. **`_purgeable_backup_tx_dir` 纵深加固与测试形态**（P1-2 观察，diff `385-426, 927-929`）：
   - 未显式校验 `tx_id` / `patch_id` 符合 `_SAFE_ID` 且不为 `"."`/`".."`；若本地状态文件被恶意篡改为 `tx_id=".."` 且 `backup_tx_dir="<root>/<appid>/<patch_id>/.."`，在 `Path.relative_to()` 未归一化的语义下 `len(rel.parts) == 3` 与 `lstat` 均可绕过。属本地状态被篡改威胁模型，非阻断项，但建议顺手补齐 `_SAFE_ID` 与 `"."`/`".."` 拒绝。
   - 兼容旧 state 的 `stored_root is None` 回退（`tx_dir.parents[2]`）可保留，但新状态已持久化 `backup_root`，后续可在迁移完成后收紧。
   - `test_backup_purge_refuses_swapped_symlink_or_junction` 直接调用了静态方法 `_purgeable_backup_tx_dir`，后续可补一条经由 `engine.rollback(purge_backup=True)` 的端到端断言。
3. **`DIR_CREATE_INTENT` 的 POSIX 极窄并发窗口与读日志静默跳过**（P1-6 观察，diff `247-254, 277-280`）：若进程在 `DIR_CREATE_INTENT` 落盘后、`os.mkdir` 前（或 `FileExistsError` 后、`DIR_CREATE_CONFLICT` 落盘前）恰被 `SIGKILL` 且外部进程刚好新建空目录，`recover()` 无从区分，会 `os.rmdir` 该空目录（非递归，不影响非空目录）；另外 `_remove_created_dirs_if_empty` 捕获 `InvalidStateError` 后静默 `return`，正常情况下仅可能遗留空目录。
4. **聚合压缩比 `total_compressed > 0` 守卫**（P2-2 观察，diff `115`）：建议改用 `max(total_compressed, 1)`，与单成员压缩比计算口径统一（防范伪造 `compress_size=0` 头；当前 `iter_chunks` 仍会按实际解压大小硬截断）。
5. **`.so.` 子串保守拦截与 `.rpy` 风险说明**（P1-4 观察，diff `54`）：`".so." in parts[-1]` 会保守拒绝如 `foo.so.txt` 一类非代码文件，对 A 类影响极小；后续 `SECURITY.md` 与 UI 仍需诚实标注 Ren'Py `.rpy` 在游戏运行时可执行 Python 脚本。
6. **P1-1 专项测试与 `test_manifest.py` 小卫生**：diff 未新增针对 `_ensure_created_dirs` / `_remove_created_dirs_if_empty` 祖先目录被替换为 symlink/junction 的自动化用例；`tests/test_manifest.py`（diff `753`）含未使用的 `good = []`；`core/classifier.py` 无清单错误分支在非 `--json` 文本模式下仅输出 `Classification:` 与 `Error:` 行（不打印 `detected_traits`，可接受）。

### 4.2 DSH 已登记后置到 Phase 1B 前的 P2（确认同意后置）

- **P2-4**（Ren'Py 启动重编译 `.rpyc` 后常规 rollback fail-closed 提示）、**P2-6**（`dir_fd + O_NOFOLLOW` / 硬链接 / `find_game` symlink / `fsync_dir` 吞 `OSError`）、**P2-7**（`state_store` `appid` 非数字包装与严格 `b"\n"` 切分）、**P2-8**（VDF 递归深度上限与 `status --steam-root` 帮助文案）、**P2-9**（重复解压 I/O、错误分支 `recover` 提示、备份根 `os.access`/`is_link_like`、`dry-run` 查空间、外部 manifest 单次读取、Windows `_device_key`、死代码清理）、**P2-10 剩余项**（`cp437` 回退警告与 local/central header 一致性）、**P2-11 剩余项**（更多故障点参数化）。

---

## 5. 未验证项（如实声明）

1. **未独立执行测试**：本轮为纯静态审阅，无命令执行工具；DSH 报告的 `Ran 74 tests in 14.321s — OK` 及 diff 外测试文件（如 `tests/test_archive_zip.py::test_split_members_aggregate_ratio_limit`）未由 Gemini 复跑或逐行核验。
2. **未重读完整新源码**：本轮仅核对了 `research/phase1a-review-fixes.diff` 相对于上一轮 bundle 的增量；未改动文件沿用上一轮审阅结论。
3. **无 Linux / SteamOS / Steam Deck 实机验证**：ext4 大小写碰撞与 `fsync_dir` 行为、TF 卡挂载权限、Decky Python 运行时与 `DECKY_PLUGIN_RUNTIME_DIR` 持久性均未实测。
4. **未对真实 A 类成品包联调**：当前仅覆盖合成夹具；真实 `SnowBot` / `ASAMU` / `Scheherazade` / `TalesOfMaana` 原版 SHA-256 补采及实包回归仍待下一阶段完成。
