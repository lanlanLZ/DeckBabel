# Steam Deck 真机游戏目录实装闭环验收记录（2026-12-30）

> 环境：SteamOS `3.9.10` / 内核 `7.2.15-valve-stable3.9-3-1-neptune-72-g113d0e79f3b2` / Python `3.14.6` / `/home` 为 `ext4`（466.3G NVMe）/ Decky Loader `v4.0.0`。  
> 范围：A 类全部 4 款正版游戏真实 Steam 安装目录端到端闭环（自动库发现 → `dry-run` → `apply` → 实机启动游戏确认中文渲染 → `rollback` / `recover` → 复检干净原版基线），并完成 Phase 1B 实机环境摸底。  
> 脱敏声明：本记录不含局域网 IP、Steam 账号或任何凭据。

## 1. 四款 A 类游戏真机闭环结果

所有 4 款游戏均未传 `--game-dir`，由 `core/steam_library.py` 自动从真实 Steam 库定位安装目录与 `buildid`，默认备份目录落位至 `/home/deck/.local/share/Steam/.steam-deck-l10n-backups/<appid>/<patch_id>/<tx_id>`。

| 游戏 | AppID | 配方与动作模式 | 实机进游戏中文验收 | 回滚与复检 |
|---|---:|---|---|---|
| **SnowBot** | `4243940` | 纯新增 1 个 `.pak`（35.6 MB） | 启动正常，主菜单与设置页均显示中文（验证 `0600` 权限在 Proton 下可读） | `rollback --purge-backup` 一次通过；二次 `dry-run` 干净通过 |
| **A Story About My Uncle (ASAMU)** | `278360` | 11 个原版文件 `replace_file` 覆写 + 72.4 MB 备份 | 启动正常，游戏内显示中文 | `rollback --purge-backup` 一次通过；11 文件逐字节还原；二次 `dry-run` 干净通过 |
| **1931: Scheherazade**（主包 v1.0） | `334850` | 154 个 `add_file` + 2 个 `cache_of_source` `.rpyc` 清理 | 启动正常，界面显示中文 | 首次回滚暴露 Ren'Py 重生 `.rpyc` 缺陷；修复后 `recover` 幂等回滚至 `rolled_back`，`zz_cn*` 零残留；二次 `dry-run` 干净通过 |
| **Tales of Maana: Lucy**（v1.2） | `2461990` | `0.7-beta` 前置 + 57 处替换 + 2 字体与脚本新增 + 58 个 `cache_of_source` `.rpyc` 清理 | 启动正常，中文字体与文本正常显示 | 首次回滚暴露 Ren'Py 重生 `.rpyc` 缺陷；修复后 `recover` 幂等回滚至 `rolled_back`，原版 `.rpy`/`.rpyc` 逐字节校验通过，`zz_cn_font*` 零残留；二次 `dry-run` 干净通过 |

## 2. 真机发现并修复的运行时缺陷（`cache_of_source` 缓存再生）

### 现场根因
Ren'Py 游戏在安装补丁并**真实启动一次**后，引擎会自动将补丁写入的 `.rpy` 重新编译为对应的 `.rpyc` 字节码缓存：
1. `status()` 将 `cache_of_source` 目标再生出的普通 `.rpyc` 文件误判为 `modified_externally`；
2. `rollback()` 对原版已存在且被清理的 `.rpyc`（`mode == "remove"`，如 Tales 的 57 个 `game/tl/zh/**/*.rpyc`）因目标路径重新出现文件而报 `ROLLBACK_CONFLICT` 拒绝还原备份；
3. `rollback()` 对安装前不存在的 `.rpyc`（`mode == "noop_absent"`，如 Scheherazade 的 `game/zz_cn.rpyc`、Tales 的 `game/zz_cn_font.rpyc`）未在回滚时清除运行时新生成的派生 `.rpyc`，导致 `_verify_targets(..., stage="original")` 报 `ROLLBACK_FAILED`（`absent target appeared`）。

### 修复与验证
- 修改 `core/tx_engine.py`：
  - `status()`：对 `cache_of_source: true` 且为普通文件（`S_ISREG`）的再生缓存不计入 `modified_targets`；非普通文件或非 `cache_of_source` 目标仍严格报错。
  - `_rollback_from_spec()`：
    - `mode == "noop_absent"` 且 `cache_of_source: true`：经 `guard_path` 确认是普通文件后安全删除并 `fsync_dir`，写入 WAL `UNDO_OK`（`remove_generated_cache`）；
    - `mode == "remove"` 且 `cache_of_source: true`：若目标为普通文件且非原版哈希，允许由已校验备份通过同目录临时文件 + `os.replace` 原子覆盖还原原版 `.rpyc`；非 `cache_of_source` 目标出现意外文件仍严格 `ROLLBACK_CONFLICT`。
- 在 `tests/test_tx_engine_core.py` 新增 2 项回归测试（Windows 全量 `Ran 91 tests — OK (skipped=2)`）。
- 同步修复后的 `core/tx_engine.py` 到 Steam Deck，对处于 `needs_recovery` 的 `334850` 与 `2461990` 直接执行 `python3 -m cli recover`，两项事务均一次性幂等完成回滚，随后 4 款游戏二次 `dry-run` 全部通过。

## 3. Phase 1B 实机环境摸底发现

- **Decky Loader 目录权限**（`/home/deck/homebrew/`）：
  - `plugins/` 归属 `root:root`（由 Decky Loader 插件安装机制管理）；
  - `data/`、`settings/`、`logs/` 均归属 `deck:deck`（`0755`），可作为插件 `DECKY_PLUGIN_RUNTIME_DIR` 存放状态、日志与待装缓存。
- **网络接口与代理虚拟网卡**：
  - 除物理无线网卡 `wlan0` 外，实机存在代理虚拟接口 `Meta`（`198.18.0.1/30`，来自已安装的 `tomoon` 代理插件）。
  - Phase 1B 最小 LAN 扫码上传选定监听地址与生成二维码时，必须显式过滤 `127.0.0.0/8`、`169.254.0.0/16`、`198.18.0.0/15` 及 TUN/虚拟接口，仅绑定/展示真实局域网接口（如 `wlan0` / `eth0`）。
- **备份目录空壳细节**：
  - `rollback --purge-backup` 仅清理具体事务目录 `<tx_id>/`，保留上层空目录 `<appid>/<patch_id>/`（非阻塞，后续可按需顺手 `rmdir` 空父目录）。

## 4. 清理确认

- 已删除 Deck 临时验证目录 `/home/deck/.cache/deckbabel-live-verify` 与本次验收测试产生的 `/home/deck/.local/share/Steam/.steam-deck-l10n-backups`。
- 已清理本地临时打包文件 `.agy-tmp/deckbabel-code.tar`。
