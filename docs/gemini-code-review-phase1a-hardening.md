# Phase 1A 低风险加固静态复核结论（Gemini）

> **复核人**：Gemini  
> **复核日期**：2026-12-29  
> **复核方式**：纯静态审阅（未运行测试、未修改源码或测试文件）  
> **审阅输入**：本地临时复核材料 `research/phase1a-hardening-bundle.md`（完整读取第 1–684 行；已由 `.gitignore` 排除，不入公开仓库）

---

## 1. 结论

**结论：通过（Approved — 3 项低风险加固均已正确落地，4 项新增回归测试有效，未发现新引入的 P0/P1 回归）。**

---

## 2. 四项重点检查证据

| 检查项 | 结果 | 源码/测试行号与静态依据 |
| :--- | :--- | :--- |
| **1. 聚合压缩比 `total_compressed == 0` fail-closed** | **通过** | `core/archive_zip.py:181-190`：移除原 `total_compressed > 0` 前置跳过条件，改为 `if total_unpacked >= _RATIO_CHECK_MIN_SIZE:` 下计算 `total_unpacked / max(total_compressed, 1)`，与单成员检查（`core/archive_zip.py:162-168`）保持一致。当总解压体积 ≥ 8 MiB 且压缩头被伪造为 `0` 时，分母兜底为 `1`，必然超出 `max_ratio` 并抛 `ARCHIVE_RATIO_TOO_HIGH`。 |
| **2. `planned_dirs` 在 `dry-run` 捕获同 recipe 新建目录大小写冲突且不误伤正常共享父目录** | **通过** | `core/tx_engine.py:120, 197-219`：`planned_dirs` 由 `set[str]` 改为 `dict[str, str]`（键为 `rel_dir.casefold()`，值为首次登记的规范拼写 `rel_dir`）。对每个缺失祖先目录：首次出现登记进 `created_dirs` 与 `planned_dirs`；后续同拼写共享父目录命中 `prior == rel_dir` 时静默跳过（不重复登记、不误伤）；拼写不同（如 `NewFolder` vs `newfolder` 或深层 `new/Sub` vs `new/sub`）命中 `prior != rel_dir` 时立即在 `build_plan()` / `dry-run` 阶段抛 `PlanError(code="TARGET_CASE_COLLISION")`。 |
| **3. `StateStore` `appid` 包装与严格 LF 切行边界** | **通过** | `core/state_store.py:17-28, 42-43, 102-109`：新增 `_validated_appid()`，先排 `bool`，再收 `int` 或全 ASCII 数字串 `str.isascii() and str.isdigit()`，并要求 `value > 0`，否则一律抛 `InvalidStateError`；`state_path()` 与 `pending_for_app()`（入参与 `events[0].get("appid")`）均已接入。<br>`core/state_store.py:111-132`：`read_journal_file()` 改用 `raw_data.split(b"\n")[:-1]`，仅认 `b"\n"` 为记录终止符，空文件与无 LF 残片返回 `[]`，仅丢弃最后一个未以 LF 结尾的撕裂尾；行内 `\x0b`/`\r` 粘连不再被误切分，整行交由 `json.loads` 拒绝并抛 `InvalidStateError`；CRLF 行尾作为 JSON 合法尾部空白可正常解析。 |
| **4. 4 项新增回归测试有效性** | **通过** | ① `tests/test_archive_zip.py:139-162`（`test_forged_zero_compressed_aggregate_ratio_limit`）：构造两份 4 MiB+ 全零成员避开单成员 8 MiB 阈值，直接改写 Central Directory `+20..+24` 压缩长度为 0（断言 `patched == 2`），验证触发 `ARCHIVE_RATIO_TOO_HIGH`；<br>② `tests/test_security_regressions.py:169-181`（`test_case_variant_planned_new_directories_rejected_before_write`）：验证 `NewFolder/a.txt` 与 `newfolder/b.txt` 在 `dry_run` 即报 `TARGET_CASE_COLLISION` 且未落盘目录；<br>③ `tests/test_security_regressions.py:183-192`（`test_state_store_rejects_non_numeric_appid_with_domain_error`）：覆盖正例字符串与 9 类非法值，双测 `state_path` 与 `pending_for_app`；<br>④ `tests/test_security_regressions.py:194-215`（`test_journal_requires_lf_record_terminators`）：覆盖 LF、CRLF、`\x0b` 损坏拒绝、未终止完整/半截尾行忽略。 |

---

## 3. 非阻塞微观察（备忘，无需为本轮返工）

1. **顺手核对 `TransactionEngine.recover()` 中的 `appid` 过滤**：本次 bundle 仅节选 `core/tx_engine.py:108-232`，未覆盖 `recover()`；请确认 `recover(appid=...)` 处是否已同步复用 `self.store.pending_for_app(appid)` 或 `_validated_appid()`（此前审阅旧版本此处为裸 `int(ev[0].get("appid", -1))`）。
2. **可选补充的两条边角断言**：后续可按需补测“磁盘 journal 首行 `appid` 非数字时调用合法 `pending_for_app(4243940)` 抛 `InvalidStateError`”以及“未终止尾部残片内含 `\r`/`\x0b` 时被正常忽略”，不阻塞本轮收口。

---

## 4. 未验证项

- 本轮仅做静态代码审阅，未独立执行 `unittest`；DSH 报告的全量 `87 tests OK (29.040s)` 以 DSH 本机实跑记录为准。
- `core/tx_engine.py` 第 108–232 行以外的代码未包含在本次 bundle 中，沿用前序收口复核结论。
- 仍无 Linux / SteamOS / Steam Deck 实机运行验证。
