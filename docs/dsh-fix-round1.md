# DSH 对 Gemini Phase 1A 独立代码复核的处理记录

> 复核报告：[`gemini-code-review-phase1a.md`](gemini-code-review-phase1a.md)（Gemini，2026-12-28，178 行，22,055 字节，公开入库脱敏版 SHA-256 `82d9131b21a0c37538c4d31774ab911b604a3bf74173141c2e7fb6eb425705cb`）  
> 处理人：DSH；处理日期：2026-12-28  
> 初始复核结论：**有条件不通过（Conditional Hold）**：1 个 P0、6 个 P1、11 条 P2/观察项。DSH 逐项核实后认为 **P0 与 P1 全部真实成立**，均已修复并增加回归测试。修复后本地 **74 tests OK**。是否收口以 Gemini 复核结果为准。

## 1. 已修复的 P0

| 编号 | Gemini 发现 | 核实 | DSH 修复与测试 |
|---|---|---|---|
| P0-1 | 多个 `add_file` 共用同一尚不存在的父目录时，`apply` 误报 `TARGET_CHANGED` | **真实**。原 `build_plan` 把同一缺失父目录重复加入每个 action 的 `created_dirs`；第一个动作建完，第二个动作的 `_ensure_created_dirs` 再次遇到它便报错。真实 Scheherazade / Tales 多文件共享新目录会命中。 | `build_plan` 增加大小写折叠的 `planned_dirs` 去重，仅在计划中记录一次；`_ensure_created_dirs` 对整条目录链使用 `guard_path` + WAL 意图；A 类夹具改为两个项目各有至少 2 个文件落入同一新父目录；新增嵌套新父目录及故障注入测试。 |

## 2. 已修复的 P1（全部 6 项）

| 编号 | Gemini 发现 | DSH 修复与回归证据 |
|---|---|---|
| P1-1 | `_ensure_created_dirs` / `_remove_created_dirs_if_empty` 仅校验新叶子父目录，未全链拒绝 symlink/junction；mkdir 后异常回滚会留下空目录 | 创建与清理均先对规划目录路径调用 `guard_path`（祖先必须为真实目录，禁止链接/重解析点/大小写歧义）。`tx_engine.py` 在 `os.mkdir` 前写入 `DIR_CREATE_INTENT`，成功后写 `DIR_CREATED`，fsync 父目录；rollback/recover 仅清理本事务 WAL 记录且为空的目录。 |
| P1-2 | `rollback(purge_backup=True)` 对 `backup_tx_dir` 做 `.resolve()` 后 `rmtree`，可被替换成 symlink/junction 诱导删除外部目录 | state/spec 持久化 `backup_root`；`_purgeable_backup_tx_dir(appid, state)` 检查绝对路径、`tx_dir.name == tx_id`、`backup_tx_dir` 严格位于 `backup_root/<appid>/<patch_id>/<tx_id>`，并逐级 `lstat` 拒绝任何 symlink/junction/非目录，校验通过才 `shutil.rmtree`，否则抛出 `BACKUP_PURGE_REFUSED`。`test_security_regressions.py::test_backup_purge_refuses_swapped_symlink_or_junction` 使用真实目录联接/符号链接验证外部诱饵保留。 |
| P1-3 | 缺少目标盘大小写冲突检测；Linux 上 `Content/` 与 `content/` 可并存而 Windows/Wine 解析不同 | `path_guard.guard_path` 在每一级父目录与叶子用 `os.scandir` 对比 `casefold()`，发现不同大小写变体或歧义即抛 `TARGET_CASE_COLLISION`。`test_case_variant_existing_file_or_directory_is_rejected` 验证已有目录异大小写、已有文件异大小写均拒绝且原文件不变。 |
| P1-4 | `is_forbidden_payload_path` 可被 `.asi` / `.so.1` / `doorstop_config.ini` / `.dpk` / 其它可执行扩展绕过 | 黑名单增补 `.asi/.pyd/.pyc/.pyo/.ocx/.sys/.drv/.hta/.dpk`、`.so.` 版本后缀、`doorstop_config.ini` 等；同时保留 `.pak/.rpy/.assets/.resS/.ttf` 等 A 类所需数据。`test_manifest.py::test_forbidden_payload_and_target_paths` 扩增样例，含 `lib/x.so.1`、`doorstop_config.ini`、`cache/old.pyc`、`drivers/x.sys` 等。 |
| P1-5 | `inspect` 对无清单/B/C 返回 `ok:true`、退出 0，与“声明非 A”退出 2 不一致 | `inspect_archive` 在无清单/B/C 分支统一返回 `ok:false`、`supported:false` 与 `error.code`（`MANIFEST_REQUIRED` / `UNSUPPORTED_PATCH`）；CLI `inspect` 返回 2，`--json` 仍纯 JSON。`test_cli_end_to_end.py::test_inspect_unsupported_is_nonzero_and_pure_json` 覆盖。 |
| P1-6 | 并发创建目录可能在 `recover()` 中被误删 | WAL 在 mkdir 前写 `DIR_CREATE_INTENT`；若随后 `FileExistsError`，写 `DIR_CREATE_CONFLICT` 并报 `TARGET_CHANGED`。rollback/recover 仅删除本事务 `DIR_CREATE_INTENT`/`DIR_CREATED` 且未标记 conflict 的空目录；带冲突记录的目录保留。`test_concurrent_new_directory_is_not_removed_as_ours` 在 `after_DIR_CREATE_INTENT_0` 钩子中创建外部目录，验证恢复后该目录仍在；`test_file_add_creates_nested_parent_once_and_intent_precedes_mkdir` 验证意图早于 mkdir 且恢复清理。 |

## 3. 本轮顺手处理的 P2

| P2 | 处理 |
|---|---|
| P2-1 buildid 死警告 | 按 RFC-0001“BuildID 为辅助提示、逐文件 SHA-256 为门禁”统一：`build_plan` 不再因 BuildID 不在 `target_builds` 硬拒；存在 BuildID 时给出 `buildid_not_in_target_builds_warning_only`，仍严格检查所有声明哈希与前置条件。`test_buildid_and_target_conflict_checks` 更新。`status` 仍报告 `outdated_game_build`。 |
| P2-2 多文件聚合 ZIP 炸弹 | `archive_zip._validate` 增加总解压/总压缩比阈值（与单成员相同 `max_ratio`，总解压 ≥ 8 MiB 时检查）；单成员阈值下的小分片合计爆炸会触发 `ARCHIVE_RATIO_TOO_HIGH`。`test_archive_zip.py::test_split_members_aggregate_ratio_limit` 覆盖（两个约 4 MiB 全零成员）。 |
| P2-3 `file_contains` 无大小上限 | 读取前限制 16 MiB，超过则 `PRECONDITION_FAILED`，防止误指大型 `.pak` 导致 OOM。 |
| P2-5 `UNDO_SKIPPED` 残留 restore 临时文件 | replace/remove 的 `already_original` 分支现在先 `_cleanup_own_temp(.deckpatch.restore.tmp.<tx>.<idx>)` 再记 `UNDO_SKIPPED`。 |
| P2-10 路径/ZIP 补充加固 | `validate_relpath` 新增 Windows 保留设备名（CON/PRN/AUX/NUL/COM1–9/LPT1–9）、Unicode 双向控制符、单组件 >255 UTF-8 字节拒绝；`test_manifest.py::test_forbidden_relative_paths_manifest` 增补样例。 |
| P2-11 测试卫生 | 删除无效死表达式；CLI JSON 错例补 `assertEqual(stderr, "")`；新回归文件覆盖 4 个 P0/P1 场景；A 类夹具补齐共享新父目录；禁用载荷测试增补。 |

## 4. 仍后置到 Phase 1B 前的 P2（不阻塞本轮收口）

以下为 Gemini 列出的纵深防御/性能/健壮性建议，DSH 评估为**非真实漏洞或低概率、非本机单用户 MVP 阻塞项**，如实保留在路线图：

- **P2-4 Ren'Py 实际启动后 `.rpyc` 重生成会让常规 rollback fail-closed**：安全行为正确，不可为方便而放宽哈希。CLI 错误码 `ROLLBACK_CONFLICT`/`ROLLBACK_VERIFY_FAILED` 已提示；后续在 README/Decky UI 加“进过游戏后回滚需从备份恢复生成缓存或重新校验”的显式说明与诊断建议。
- **P2-6 路径级 TOCTOU / 硬链接 / `find_game` 的 `is_dir` 跟随 / `fsync_dir` 吞 `OSError`**：单用户本机风险低；`dir_fd + O_NOFOLLOW + 硬链接策略` 可作为后续强化。`fsync_dir` 在 Linux 上对不支持的 FS 可能返回 EINVAL，目前有意容忍以兼容；不会将其描述为完全抗恶意本地竞争。
- **P2-7 `state_store` 异常 journal 的 `appid` 类型与 `splitlines` 边界**：正常写入器不可能产生这些坏字节；后续可用严格 `b"\n"` 切分与结构化 `InvalidStateError` 包装。
- **P2-8 VDF 递归深度 / `status --steam-root` 文档**：后续加深度上限和帮助文案；当前只解析本机用户 Steam 小文件。
- **P2-9 CLI 重复解压/I/O、错误分支 recover 提示、备份根 `is_link_like`/`os.access`、`dry-run` 不查空间、manifest 二次读取、Windows `_device_key`、死代码**：属于性能/UX/清理项；`--json` 正常输出已测试。后续统一优化，不改变当前安全边界。
- **P2-10 剩余项**：`ArchiveReader` 回退 cp437 编码的 inspect 警告、local header 与 central directory 文件名一致性检查后续补充；当前所有真实样本均 UTF-8 flag，且 Python `zipfile` 会读取 central directory 并校验 CRC/解压错误。
- **P2-11 更多故障点**：已有 A 类 `after_DIR_CREATED_*`、核心临时文件/备份/恢复/落盘/提交故障点覆盖；更多 `TMP_READY`/备份阶段组合可在下一阶段参数化扩充。

## 5. 验证记录

命令（Windows PowerShell，项目根目录）：

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m unittest discover -s tests
```

最新结果：**Ran 74 tests in 14.321s — OK**。包括：

- 原 59 项：归档安全、清单严格校验、分类/拒绝、Steam 解析、事务核心与崩溃/掉电注入、CLI 子进程闭环等；
- A 类四项目合成夹具与多轮安装/回滚/断电恢复（含共享新父目录场景）；
- 新增安全回归 4 项：父目录意图与嵌套创建、并发目录不误删、备份链接拒绝 purge、目标盘大小写碰撞；
- 扩充 case：聚合 ZIP 比率、危险扩展、保留设备名/双向控制符、inspect 非 A 退出码与纯 JSON、stderr 纯空断言。

未运行/未验证（与 RFC 一致）：真实 Steam Deck / SteamOS / Decky 实机；真实游戏原版与补丁二进制；仅使用合成夹具。未安装插件、未修改任何真实游戏或系统目录、未提交或推送 Git。

## 6. 请求 Gemini 收口复核

请 Gemini 检查本记录与当前 `core/`、`cli/`、`tests/` 的最新状态，重点确认 P0-1 与 P1-1～P1-6 的修复是否真正闭合、是否有新引入的回归或未披露的阻断项。若同意收口，请把结论写入 `docs/gemini-code-review-phase1a.md` 的追加节（或另写 `docs/gemini-code-review-phase1a-final.md`）；如仍有 P0/P1，请给证据行号与复现步骤。
