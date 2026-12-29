# Phase 1A 独立代码复核报告（Gemini）

> **复核人**：Gemini  
> **复核日期**：2026-12-28  
> **复核对象**：本地临时复核材料 `research/phase1a-review-bundle.md`（共 3,723 行，已完整读取第 1–3,723 行；已由 `.gitignore` 排除，不入公开仓库）  
> **覆盖文件**：`core/__init__.py`、`core/errors.py`、`core/path_guard.py`、`core/fsutil.py`、`core/archive_zip.py`、`core/manifest_v1.py`、`core/classifier.py`、`core/steam_library.py`、`core/state_store.py`、`core/tx_engine.py`、`cli/__init__.py`、`cli/__main__.py`、`cli/main.py`、`tests/a_class_fixtures.py`、`tests/test_a_class_four_projects.py`、`tests/test_tx_engine_core.py`、`tests/test_cli_end_to_end.py`  
> **约束遵循**：未修改任何源码或测试文件，仅写入本复核报告。  
> **行号说明**：下文引用格式为「文件自身行号（bundle 行号）」，均对照 bundle 快照直接核验。

---

## 1. 总体结论

**结论：有条件不通过（Conditional Hold — 需修 1 个 P0 真实阻断 Bug 与数个 P1 安全/契约项后再宣布 Phase 1A 收口）。**

整体底座非常扎实：纯 Python 标准库实现干净、WAL 与原子替换设计严谨、防 Zip Slip / 重复键 / 未知字段 / symlink 的基本面远高于一般原型代码。但逐行审查发现了一个**会被合成夹具掩盖、在真实 A 类多文件补丁上必现失败的 P0 阻断 Bug**（多个 `add_file` 共用同一个尚未存在的父目录时，`apply` 必报 `TARGET_CHANGED`），以及 **6 个 P1 问题**（嵌套目录创建/回滚清理缺祖先 symlink 校验、`purge_backup` 的 `rmtree` 跟随 symlink、缺目标盘大小写冲突检测、禁传黑名单遗漏 `.asi`/`.so.*`/`doorstop_config.ini`/`.dpk`、`inspect` 退出码/语义不一致、并发空目录误删风险）。

---

## 2. P0 问题（阻断真实 A 类补丁落地，必须修复）

### P0-1：多个 `add_file` 共用同一新建父目录时，`apply` 必现失败并误报 `TARGET_CHANGED`

- **位置**：
  - `core/tx_engine.py:186-203`（bundle `1686-1703`）
  - `core/tx_engine.py:347-364`（bundle `1841-1858`）
- **根因证据**：
  1. `build_plan()` 对每个 `add_file` 动作独立扫描当前磁盘状态：
     ```python
     created_dirs: list[str] = []
     if action.op == "add_file" and mode == "add":
         cur = root
         parent_parts = action.target.split("/")[:-1]
         for n, part in enumerate(parent_parts, start=1):
             cur = cur / part
             if lstat_or_none(cur) is None:
                 created_dirs.append("/".join(parent_parts[:n]))
     ```
     由于没有维护跨动作的 `planned_dirs` 集合，只要两个及以上 `add_file` 落入同一个尚不存在的目录（例如 `game/fonts/`、`game/tl/chinese/`），**每个动作的 `created_dirs` 都会重复包含该目录**。
  2. `apply()` 执行到第二个动作时调用 `_ensure_created_dirs()`：
     ```python
     st = lstat_or_none(p)
     if st is not None:
         raise TransactionError(f"planned new parent appeared concurrently: {rel}", code="TARGET_CHANGED")
     ```
     因为第一个动作刚刚创建了该目录，第二个动作必抛 `TARGET_CHANGED` 并留下未提交挂起事务（`needs_recovery`）。
- **实际影响**：真实 `TalesOfMaana`（往缺失的 `game/fonts/` 写入 Regular + Bold 两款字体）和真实 `Scheherazade`（往缺失的 `game/tl/chinese/` 写入 150+ 个 `.rpy` 及字体）在首次安装时都会确定性失败。
- **为什么现有 68 个测试未发现**：
  - `tests/a_class_fixtures.py:145-156`（bundle `2871-2882`）的合成 `tales-of-maana` 夹具仅往 `game/fonts/` 放入 1 个文件（省略了 `Bold.ttf`）。
  - `tests/a_class_fixtures.py:109-120`（bundle `2835-2846`）的合成 `scheherazade` 夹具仅往 `game/tl/chinese/` 放入 1 个文件（`strings.rpy`）。
  - `build_snowbot` 与 `test_tx_engine_core.py` 的父目录均为预存在目录。
- **修复建议**：
  1. 在 `build_plan()` 维护 `planned_dirs: set[str]`，每个缺失目录**仅归属首个创建它的 `add_file` 动作**的 `created_dirs`（同时按 `casefold()` 检测同一 recipe 内 `game/Fonts/a` vs `game/fonts/b` 的跨平台大小写分歧）。
  2. 新增回归测试：在同一缺失嵌套目录（如 `game/fonts/` 与 `game/tl/chinese/sub/`）下连续 `add_file` ≥ 2 个文件，验证 `apply → status → rollback → re-apply` 及在 `after_DIR_CREATED_*` 处崩溃恢复。

---

## 3. P1 问题（安全边界 / 契约一致性 / 并发正确性）

### P1-1：嵌套父目录创建与回滚清理未校验中间祖先组件是否为 symlink

- **位置**：
  - `core/tx_engine.py:349-357`（bundle `1843-1851`，`_ensure_created_dirs`）
  - `core/tx_engine.py:379-388`（bundle `1873-1882`，`_remove_created_dirs_if_empty`）
- **证据**：
  1. `_ensure_created_dirs()` 仅用 `lstat_or_none(p.parent)` 校验直接父目录（`355-356`），未逐级校验 `root` 到 `p.parent` 的所有祖先目录。若 `game` 在 `build_plan` 后被替换为 symlink，直接父目录检查可能放行到游戏根外执行 `os.mkdir`。
  2. `_remove_created_dirs_if_empty()` 直接拼接 `p = root.joinpath(*validate_relpath(rel).split("/"))`（`380`），仅检查叶子 `lstat_or_none(p)`（`381-382`）便执行 `os.rmdir(p)`（`385`）。若回滚前祖先目录（如 `game/`）被替换为指向外部目录的 symlink，`os.rmdir` 会删除游戏目录**之外**的空目录。
- **修复建议**：两处在执行 `mkdir` / `rmdir` 前均通过 `guard_path(root, rel, allow_missing_parents=True, must_be_file_if_exists=False)`（或复用其逐级 `lstat` + `is_link_like` 校验函数）确认整条祖先链都在 `root` 内且无 symlink/reparse point。

### P1-2：`rollback(purge_backup=True)` 执行 `shutil.rmtree` 前对 `backup_tx_dir` 调用了 `.resolve()`（跟随 symlink）

- **位置**：`core/tx_engine.py:764-768`（bundle `2258-2262`）
- **证据**：
  ```python
  tx_dir = Path(state["backup_tx_dir"]).resolve(strict=False)
  if tx_dir.is_dir():
      shutil.rmtree(tx_dir, ignore_errors=False)
  ```
  `resolve()` 会跟随 symlink；若 `backup_tx_dir` 被替换为指向外部目录的 symlink，或 `states/<appid>.json` 被篡改/损坏，`shutil.rmtree()` 会递归删除非备份目标目录。
- **修复建议**：清理前用 `lstat_or_none(raw_tx_dir)` 校验其存在且 `not is_link_like`、为真实目录、目录名精确等于 `state.get("tx_id")`（且通过 `_SAFE_ID` 校验），并确认其仅包含预期结构（如仅 `backups/` 子树），否则拒绝删除并报 `BACKUP_PURGE_REFUSED`。

### P1-3：缺失目标文件系统上的大小写冲突/异大小写同名项检测

- **位置**：`core/path_guard.py:100-144`（bundle `220-264`）；`core/tx_engine.py:135-140`（bundle `1629-1634`）
- **证据**：`archive_zip.py:149-151`（bundle `558-560`）与 `manifest_v1.py:261-266`（bundle `915-920`）只检测**压缩包内部**与**清单内部**的大小写重复，但没有任何代码扫描**目标磁盘父目录**中是否已存在仅大小写不同的目录或文件（如游戏目录已有 `game/Fonts/` 而清单写入 `game/fonts/`，或已有 `ASAMU.INT` 而清单写 `ASAMU.int`）。
- **影响**：在 Linux ext4 上，这会静默新建并行目录/文件而非拦截报错；而在 Windows NTFS 上同一 manifest 会表现为命中既有文件，导致双平台行为分裂。
- **修复建议**：在 `build_plan()` / `path_guard.py` 走每一级父目录与叶子时检查同级 `os.listdir()`（或 `os.scandir()`），若出现 `name != entry.name and name.casefold() == entry.name.casefold()`，按 RFC v0.2 防御性要求直接拒绝并报错（`CASE_CONFLICT`）；同时检查目录内若存在两个仅大小写不同的同名项也硬拒绝。

### P1-4：`is_forbidden_payload_path` 存在可绕过的执行体/运行时黑名单缺口

- **位置**：`core/path_guard.py:15-23, 56-67`（bundle `135-143, 176-187`）；另见 `core/classifier.py:12, 24`（bundle `979, 991`）
- **证据**：
  1. `_FORBIDDEN_SUFFIXES` 遗漏了 `.asi`（Ultimate ASI Loader 插件，工作区核心工具之一）、`.pyd` / `.pyc` / `.pyo`（Python 扩展/字节码）、`.ocx` / `.sys` / `.drv`、`.hta`，以及 B 类专有差分扩展名 `.dpk`（`classifier.py:20` 在无清单时识别了 `.dpk`，但有 `sd-patch.json` 时 `manifest_v1.py` 未阻断 `.dpk`）。
  2. `parts[-1].endswith(".so")` 无法拦截 Linux 常见的**带版本号共享库**（如 `libhook.so.1`、`libfoo.so.0.2`）。
  3. `_FORBIDDEN_COMPONENTS` 含 `"doorstop"`，但 `doorstop_config.ini` 的路径分量不等于 `"doorstop"`，会被放行。
- **修复建议**：补齐 `.asi` / `.pyd` / `.pyc` / `.pyo` / `.ocx` / `.sys` / `.drv` / `.hta` / `.dpk`（如确认 A 类绝不含 `.dpk`），对 Linux `.so.*` 增加正则匹配（如 `re.search(r"\.so(\.\d+)+$", name)`），并将 `"doorstop_config.ini"` 纳入禁止名单。
- *附带风险提示（非 Bug）*：`.rpy` 在 v0.1 中按 A 类 Ren'Py 需求必须放行，但 Ren'Py `.rpy` 可含任意 `init python:`（如 `tests/test_tx_engine_core.py:15` 的 `NEW_RPY` 所示）。后续 `SECURITY.md` 与 UI 预览必须诚实告知「`.rpy` 在游戏运行时可执⾏ Python 脚本，不等同于纯惰性文本」。

### P1-5：`inspect` 对“无清单非 A 类包”与“清单声明非 A 类包”的 `ok` 与退出码语义不一致

- **位置**：`core/classifier.py:91-104` vs `115-120`（bundle `1058-1071` vs `1082-1087`）；`cli/main.py:197`（bundle `2550`）
- **证据**：
  - 无 `sd-patch.json` 且含 `.dll`/`.dpk` 时：`ok=True`、`supported=False`、`classification="B"/"C"/"NEEDS_MANIFEST"` → CLI 退出码 **`0`**。
  - 有 `sd-patch.json` 且 `category != "A"` 时：`ok=False`、`supported=False`、`classification="B"` → CLI 退出码 **`2`**。
- **影响**：未来 Decky 薄壳或脚本若仅凭退出码 `0` / `ok: true` 判定可安装，可能误解状态；文档也需明确 `inspect` 的 `ok` 到底表示“诊断完成”还是“可受支持”。
- **修复建议**：统一契约——推荐 `inspect` 在「诊断成功但明确不支持（B/C/NEEDS_MANIFEST）」时始终返回同一组语义（例如 `ok=True, supported=False` 配退出码 `0`，仅压缩包损坏或清单非法时 `ok=False` 配退出码 `2`），或在文档中显式要求调用方以 `supported` 为唯一准入布尔位。

### P1-6：并发创建的空目录可能在 `recover()` 中被误删

- **位置**：`core/tx_engine.py:352-363`（bundle `1846-1857`）；`core/tx_engine.py:366-389`（bundle `1860-1883`）
- **证据**：若其他进程在 `build_plan()` 与 `os.mkdir()` 之间创建了空的 `game/fonts/`，`_ensure_created_dirs()` 在 `354` 行正确抛 `TARGET_CHANGED` 且**未写 `DIR_CREATED`**。但随后 `recover()` 调用 `_remove_created_dirs_if_empty(root, actions)`，后者遍历的是 `TX_BEGIN` 中计划的 `action["created_dirs"]`（`373-378`），**而非实际发生过创建尝试的 WAL 记录**，因此会对外部进程新建的空目录调用 `os.rmdir(p)`。
- **说明**：由于 `os.rmdir` 非递归，不会删非空目录，破坏面有限；但仍违背「仅删除本事务创建的目录」不变量。
- **修复建议**：在 `os.mkdir()` 前先 `append` 一条 `DIR_CREATE_INTENT`（含 `path`），`recover()` 仅清理存在 `DIR_CREATE_INTENT` 或 `DIR_CREATED` 记录的目录（可同时覆盖 `mkdir` 后、`DIR_CREATED` 落盘前的极窄断电窗口）。

---

## 4. P2 问题（健壮性 / 边界加固 / 死代码 / 测试卫生）

1. **不可达死警告与 `buildid` 语义冲突**（`core/tx_engine.py:107-109` vs `233-234`，bundle `1601-1603` vs `1727-1728`）：`108-109` 行已硬抛 `BUILDID_MISMATCH`，使 `233-234` 行的 `"buildid_mismatch_warning_only_not_applied"` 完全不可达。需确认 `target_builds` 到底是硬门禁还是警告，并同步更新 RFC 描述与测试。
2. **低于 8 MiB 的多文件拆分 ZIP 炸弹与单成员扇出**（`core/archive_zip.py:24-25, 162-168`，bundle `433-434, 571-577`）：250 个 7.9 MiB 全零文件（约 1.97 GiB 解压、压缩后 ~2 MB）可同时绕过单文件压缩比阈值（8 MiB）与总上限（2 GiB）；且多个 `add_file` 引用同一个 10 MiB 成员理论上可写出远超 `max_unpacked_bytes` 的磁盘量（虽有 `_check_space` 兜底）。建议补充总压缩比检查（`total_unpacked >= _RATIO_CHECK_MIN_SIZE` 时）与可选 `max_target_bytes`。
3. **`file_contains` 无文件大小上限**（`core/tx_engine.py:86`，bundle `1580`）：`g.path.read_bytes().decode(pre.encoding)` 若误指大型 `.pak` 会直接 OOM。建议加读取上限（如 16 MiB）或流式查找。
4. **Ren'Py 实机启动重编译 `.rpyc` 后常规 `rollback` 必遇冲突（UX 设计提示）**（`core/tx_engine.py:661-663`，bundle `2155-2157`）：安装 `Scheherazade`/`Tales` 后玩家只要进游戏一次，Ren'Py 就会重新生成 `.rpyc` 导致哈希 ≠ 备份原哈希，常规 `rollback` 会报 `ROLLBACK_CONFLICT`。fail-closed 是安全正确的，但应在状态/文档/未来 UI 中明确说明原因及处理方式。
5. **`UNDO_SKIPPED` 分支未清理残留 `.deckpatch.restore.tmp.*`**（`core/tx_engine.py:594, 627-628, 649-651, 661-665`，bundle `2088, 2121-2122, 2143-2145, 2155-2159`）：若崩溃留下 `restore.tmp` 后目标文件恰好回到原哈希，后续 `recover()` 走 `UNDO_SKIPPED` 跳过 `_restore_backup()`，会遗留该临时文件。建议在 `_rollback_from_spec` 中一并 `_cleanup_own_temp` 清理。
6. **路径级 TOCTOU、硬链接与 `fsync_dir` 吞错**：
   - `path_guard.py` + `tx_engine.py` 在 `lstat` 校验后使用路径型调用而非 `dir_fd` + `O_NOFOLLOW`（单机环境低风险，属纵深防御项）。
   - `core/steam_library.py:225-227`（bundle `1350-1352`）：`find_game` 仅做 `game_dir.is_dir()`，未检查 `common/<installdir>` 是否为 symlink。
   - `core/path_guard.py` 未检查既有目标 `st_nlink > 1`（`os.replace`/`unlink` 会断链不改外部文件，读取/备份时会读到外部文件）。
   - `core/fsutil.py:50-56`（bundle `318-325`）：`fsync_dir` 吞掉了所有 `OSError`（包括 ext4 上罕见但关键的 `EIO`）。
7. **`state_store.py` 边界健壮性**：
   - `pending_for_app()`（`core/state_store.py:92`，bundle `1459`）：`int(events[0].get("appid", -1))` 在异常日志中若 `appid` 非数字会抛 `ValueError`/`TypeError` 而非 `InvalidStateError`。
   - `read_journal_file()`（`core/state_store.py:100`，bundle `1467`）：`.splitlines(keepends=True)` 会按 `\r`/`\x0b`/`\x0c`/`\x1c`-`\x1e` 拆行；若尾部撕裂写入含这些字节，会误报中间行损坏。建议严格按 `b"\n"` 切分。
8. **`steam_library.py` 与 `status` 细节**：
   - `parse_vdf()`（`core/steam_library.py:78-112`，bundle `1203-1237`）未限制嵌套深度（恶意 VDF 可触发 `RecursionError`）。
   - `cli/main.py:283-287`（bundle `2636-2640`）：`status --appid` 未传 `--steam-root` 时不会自动探测 `buildid`（保守安全，但需在 CLI 帮助文档说明）。
9. **`cli/main.py` 与模块卫生**：
   - `apply` 一次操作最多约 5 次读取/解压校验同一压缩包（`load_recipe_for_archive` → `dry_run` → `apply.build_plan` → `recheck.build_plan` → `_write_member_temp`），大包（如 ASAMU 71 MB）在 TF 卡上 I/O 偏高。
   - `_cmd_apply` 的 `CoreError` 分支（`cli/main.py:246-248`，bundle `2599-2601`）不像 `OSError` 分支那样提示 `run recover`，而 `TX_BEGIN` 后的 `TARGET_CHANGED` 等错误实际会留下 pending journal。
   - `_choose_writable_backup_root()`（`cli/main.py:126-139`，bundle `2479-2492`）：`os.access(candidate, os.W_OK)` 在部分挂载/ACL 下不可靠，且未对 `candidate` 检查 `is_link_like`。
   - `_cmd_dry_run()`（`cli/main.py:200-217`，bundle `2553-2570`）未做只读 `_check_space`。
   - `core/classifier.py:81, 114`（bundle `1048, 1081`）：外部 `--manifest` 被读取了两次（微弱 TOCTOU，可直接传入 `raw`）。
   - `core/tx_engine.py:281-283`（bundle `1775-1777`）：Windows 下 `_device_key()` 用 `splitdrive()` 而非 `st_dev`，遇到 NTFS 挂载点/junction 会误判为同一卷。
   - 死代码/小瑕疵：`core/tx_engine.py:826-840` `resolve_recipe_raw` 未使用且不校验载荷哈希；`core/tx_engine.py:22` `import time` 未使用；`core/tx_engine.py:320` 使用了 `__import__("hashlib")`；`core/manifest_v1.py:274` `written = {}` 未使用；`cli/main.py:39` `manifest_required` 形参未使用。
10. **路径与 ZIP 补充加固**：
    - `validate_relpath()` 未拒 Windows 保留设备名（`CON`/`PRN`/`NUL`/`COM1` 等）、Unicode 双向控制符（如 U+202E）及单组件 > 255 UTF-8 字节（ext4 上限）。
    - `archive_zip.py:40-55`（bundle `449-464`）解码回退到 `cp437` 原串时未向 `inspect` 输出 `encoding_fallback` 警告；未比对 local file header 与 central directory 文件名一致性。
11. **测试卫生与覆盖缺口**：
    - `tests/test_tx_engine_core.py:158`（bundle `3304`）：残留无效表达式 `fx.assert_original if False else None`（建议替换为对未修改文件的显式断言）。
    - `tests/test_cli_end_to_end.py:190`（bundle `3706`）：注释写明 `--json` 下 `stderr` 为空，但未写 `self.assertEqual(err, "")`。
    - `tests/test_tx_engine_core.py:234-259`（bundle `3380-3405`）：`APPLY_EVENTS` 覆盖了主要故障点，但缺少 `after_DIR_CREATED_*`（仅在 `test_a_class_four_projects.py:157` 测了一处）以及部分 `TMP_READY` / 备份阶段钩子。

---

## 5. 已确认做得扎实的设计（确认项）

- **零第三方依赖**：通读 `core/*.py` 与 `cli/*.py`，全部为 Python 标准库导入。
- **Manifest 强校验闭合**：`manifest_v1.py` 使用 `object_pairs_hook=_no_duplicate_keys` 禁重复键、BOM 兼容 `utf-8-sig`、严格 `_check_keys` 拒未知字段、`_int` 拒 `bool`、全动作 `casefold()` 查重与父子文件冲突、`cache_of_source` 严格限定为 `.rpyc` 且必须对应更早动作写入的同名 `.rpy`、不可混用 `expected_original_sha256` / `allow_unknown_original`。
- **ZIP 流式防炸弹与安全读取**：`archive_zip.py` 仅允许 `Store(0)/Deflate(8)`、拒绝加密位 `0x1`/`0x40`、使用 `orig_filename` 防 NUL 截断、先规范化 `\` 再走 `validate_relpath`、拒绝 symlink/特殊文件与非零目录、`iter_chunks` 严格比对实际解压字节数与声明 `file_size` 及 `max_unpacked_bytes`（可挡伪造头炸弹）。
- **路径与符号链接基线扎实**：`path_guard.py` 禁绝对路径/盘符/冒号/反斜杠/控制字符/`..`/`.`/尾随空格点；`guard_path` 逐级 `lstat` + `is_link_like`（含 Windows junction 与 `FILE_ATTRIBUTE_REPARSE_POINT`）+ `S_ISDIR`/`S_ISREG` 检查。
- **WAL 与同目录原子替换主路径正确**：`TX_BEGIN` → 重跑 `build_plan` 乐观复核 → `PRECHECK_PASS` → 备份（`.part` + `O_EXCL` + `fsync` + 校验 + `os.replace` + `fsync_dir`）→ `BACKUP_OK` → 同目录 `.deckpatch.tmp.<tx_id>.<idx>`（`O_EXCL` + `fsync` + 长度与哈希复核）→ `TMP_READY` → 叶子 `guard_path` 与原哈希二次复核 → `os.replace` + `fsync_dir` → `APPLY_OK` → `VERIFY_OK` → 原子 `save_state("installed")` → `TX_COMMIT`。崩溃发生在 `TX_COMMIT` 前（含 `after_state_installed`）均正确回滚，发生在其后绝不误回滚；同卷下 `_check_space` 正确合并 `target_bytes + backup_bytes` 再乘 `1.2`。
- **`state_store.py` 原子性与隔离**：`_SAFE_ID` 防 journal 文件名穿越；`O_APPEND` + `fsync` + `fsync_dir`；`atomic_write_json` 同目录 `mkstemp` + `fsync` + `os.replace` + `fsync_dir`；`read_journal_file` 仅容忍末尾未完成行。
- **Steam 库发现与 CLI JSON 纯净度**：`steam_library.py` 校验 `appid`（禁 `bool`）、核对 `AppState.appid`、校验 `installdir` 为单级安全目录名；`cli/main.py` 在 `--json` 下关闭交互提示，所有 `CoreError`/`OSError` 均以结构化 JSON 输出至 `stdout`，不污染 JSON 流。

---

## 6. 未验证项（如实声明）

1. **未独立执行测试套件**：本轮无命令执行工具，DSH 报告的「68 tests OK」未由 Gemini 复跑验证。
2. **未读取 bundle 外文档**：`README.md`、`docs/RFC-0001-steam-deck-l10n-adapter.md`、`tests/support.py` 及其他未打入 bundle 的测试文件未在本轮重读（RFC 语义比对仅依据此前修订的 `docs/rfc-v0.2.md` 与复核要求清单）。
3. **无 Linux / SteamOS / Steam Deck 实机验证**：ext4 `fsync_dir` 实际表现、TF 卡文件系统与挂载权限、Steam 真实 `libraryfolders.vdf`/`appmanifest_*.acf` 变体、Decky 内置 Python 版本与 `DECKY_PLUGIN_RUNTIME_DIR` 持久性均未实测。
4. **未对真实 A 类成品包跑端到端验证**：仅审查了基于伪造字节的合成夹具（`tests/a_class_fixtures.py`），尚未用真实 `SnowBot`/`ASAMU`/`Scheherazade`/`TalesOfMaana` ZIP 及原版文件哈希联调（真实 `Tales`/`Scheherazade` 恰恰会触发 **P0-1**）。

---

## 7. 建议修复顺序（给 DSH）

1. **立即修（阻塞收口）**：P0-1（`build_plan` 去重 `created_dirs` + 补 ≥2 文件共享新建目录测试）、P1-1（`_ensure_created_dirs` 与 `_remove_created_dirs_if_empty` 改走祖先链 symlink 校验）、P1-2（`purge_backup` 前禁 symlink 并核验 `tx_id`）。
2. **随本轮顺手收口**：P1-3（目标父目录大小写冲突检测）、P1-4（补齐 `.asi`/`.so.*`/`.dpk`/`doorstop_config.ini` 等禁止规则）、P1-5（统一 `inspect` 语义或文档契约）、P1-6（`DIR_CREATE_INTENT`）。
3. **Phase 1B 前清理**：P2-1（清理不可达 `buildid` 警告并对齐 RFC）、P2-2/P2-3/P2-5/P2-7/P2-9/P2-11（总压缩比、`file_contains` 大小上限、`restore.tmp` 清理、test 死代码与 `stderr` 断言）。
