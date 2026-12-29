# Steam Deck / SteamOS 实机验证记录（Phase 1A，2026-12-29）

> 执行：DSH（经免密 SSH 在 Steam Deck 上执行只读校验与临时沙箱测试）  
> 范围：Phase 1A 离线 core + cli、A 类四个项目的真实发布包与真实正版原版基线。  
> 边界：**没有**在真实 Steam 游戏目录安装任何补丁，**没有**启动游戏，**没有**使用 `sudo`，**没有**修改 Steam/Decky。所有写入只在 `/home/deck/.cache/steam-deck-l10n-test/` 临时目录，验证后已删除。

## 实机环境

- 系统：SteamOS `3.9.10`（`BUILD_ID=20261217.1`，`VARIANT_ID=steamdeck`）。
- 内核：`7.2.15-valve-stable3.9-3-1-neptune-72-g113d0e79f3b2`，`x86_64`。
- Python：`3.14.6`。
- `/home` 文件系统：`/dev/nvme0n1p8` → `ext4`（`df -T /home/deck`、`lsblk -no FSTYPE /dev/nvme0n1p8`）。
- Decky Loader 服务：`active`，`/home/deck/homebrew/services/PluginLoader` 存在（仅查询，未修改）。
- 测试临时目录显式设为 `TMPDIR=/home/deck/.cache/steam-deck-l10n-test/tmp`，未使用 tmpfs 的 `/tmp`。

脱敏环境与只读原版基线保存于 [`deck-readonly-baseline-2026-12-29.json`](deck-readonly-baseline-2026-12-29.json)；不含 Steam 账号、SteamID64、自定义主机名、局域网 IP 或任何凭据。

## 1. 只读原版哈希采集（选项 B）

只在 Deck 进程内用 Python `os`/`hashlib` 读取原版文件，**原版字节没有复制回仓库**。结果：

| 项目 | AppID | 安装目录（`steamapps/common` 下） | 只读结果 |
|---|---:|---|---|
| SnowBot | 4243940 | `SnowBot` | 仅新增目标 `SnowBot/Content/Paks/SnowBot_zh_P.pak` **不存在**，基线干净 |
| ASAMU | 278360 | `A Story About My Uncle` | 11 个待替换原版文件 SHA-256 **11/11 匹配**配方 `expected_original_sha256` |
| Scheherazade | 334850 | `Scheherazade` | FixPack 的 3 个原版 `.rpyc` SHA-256 **3/3 匹配**；主包 154 个新增目标、FixPack 2 个新增目标、4 个 `.rpyc` 缓存目标均不存在 |
| Tales of Maana: Lucy | 2461990 | `TalesOfMaana-Lucy` | `game/tl/zh/**/*.rpy` 恰为 57 个且与补丁替换目标 **57/57 对应**（缺失 0、额外 0）；`game/options.rpy` 8,367 B、SHA-256 `c25060340a77e77eb88c26c219a9bcbe62bf241e8e289107dddb8127dec45967`、`utf-8-sig` 可解码且含 `define config.version = "0.7-beta"`；无旧补丁标记，原有 57 个同名 `.rpyc` 缓存 |

据此补齐第五份严格配方 [`recipes/a-class/tales-of-maana.zh-cn.v1.2.sd-patch.json`](../recipes/a-class/tales-of-maana.zh-cn.v1.2.sd-patch.json)：118 个动作 = 57 个 `replace_file`（各有真实原版 SHA-256）+ 3 个 `add_file`（2 个字体、`zz_cn_font.rpy`）+ 58 个 `remove_if_exists`/`cache_of_source`（57 个对应 `.rpyc` 与 `zz_cn_font.rpyc`）；前置条件用 `file_contains`（`utf-8-sig`）锁定 `0.7-beta`。**零 `allow_unknown_original`**，未使用 `-Force` 语义。

## 2. SteamOS 上的测试副本与执行

只把纯代码与脱敏配方（`core/`、`cli/`、`recipes/`、`tests/`，共 30 个文件、420 KiB）和测试所需真实 ZIP（13 个 A 类/非 A 类样本，247 MiB）临时复制到 `/home/deck/.cache/steam-deck-l10n-test/`。测试副本中无真实游戏原版字节；Tales/ASAMU/FixPack 生命周期测试所需的原版文件由测试在**临时 Sandbox** 中从 Deck 真实安装目录只读复制（写操作只发生在 Sandbox）。

执行的命令（变量简化显示）：

```bash
cd /home/deck/.cache/steam-deck-l10n-test/repo
env TMPDIR=/home/deck/.cache/steam-deck-l10n-test/tmp \
    PYTHONIOENCODING=utf-8 PYTHONUTF8=1 \
    STEAM_DECK_L10N_RELEASE_ROOT=/home/deck/.cache/steam-deck-l10n-test/release/01_发布包 \
    STEAM_DECK_L10N_REAL_STEAM_COMMON=/home/deck/.local/share/Steam/steamapps/common \
    python3 -m unittest discover -s tests -v
```

结果：

```text
Ran 89 tests in 47.870s

OK
```

- 89 个测试逐项 `ok`，**0 跳过、0 失败**；退出码 0。
- 其中 9 个可选真实资产测试全部通过：五个真实补丁包的 `inspect` 严格分类（含 Tales）、ASAMU / Scheherazade FixPack / Tales 的真实原版生命周期（`dry-run` → `apply` → `status` → `rollback`）、ASAMU 错原版 fail-closed、实机原版 11+3+57 哈希比对、非 A 类准确拒绝。
- 完整原始日志（测试名与结果，无敏感信息）：[`deck-tests-full-2026-12-29.log`](deck-tests-full-2026-12-29.log)，SHA-256 `65e455972f08371d0c74cf81ef8cc822b9e8392e326054acea7f7afd102469d7`。
- PC 端同一代码全量回归：`Ran 89 tests in 29.525s — OK (skipped=2)`（两项“已安装 Steam 原版”检查需要实机/已安装路径，在 PC 上按设计跳过）。

## 3. 未触碰真实游戏的实证

在 Deck 测试前后各运行一次同一个只读探针（只读目录/大小/SHA-256，不写文件），两份输出**逐字节完全一致**，SHA-256 均为：

```text
EC49CF9D78E01032BA77C638DC627D2BB7EF45D4E253B68C92507835F4D2AD1F
```

说明测试没有改变四款已安装游戏的任何目标/新增/缓存路径状态；所有真实补丁写入仅发生在 `TemporaryDirectory` 创建的 ext4 临时 Sandbox 中，且生命周期测试验证了回滚后的哈希或不存在状态。

## 4. 清理与保留

- 已删除 Deck 上的 `/home/deck/.cache/steam-deck-l10n-test/`（删除前 `readlink -f` 确认为该精确路径，删除后确认不存在）。
- 本地临时转移 tar 已删除；仓库只保留脱敏配方、证据 JSON、测试日志、源码和文档。
- **口径**：本记录证明“SteamOS 3.9.10 的 ext4 临时目录中，Phase 1A core+cli 对 A 类真实包与真实原版基线通过 89 项自动测试及临时沙箱生命周期”。它**不等于**在真实游戏上安装过补丁、启动过游戏或完成 Decky UI/GUI 验收。
