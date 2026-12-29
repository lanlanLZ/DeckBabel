# A 类真实发布包：外部严格配方

> 快照日期：2026-12-29  
> 性质：**本地验证用外部配方**。配方只包含相对路径、动作和 SHA-256，不包含任何 ZIP、补丁字节、译文、字体或游戏文件。

这五个配方把 [research/dsh-data-audit.md](../../research/dsh-data-audit.md) 的只读核查结论落成可执行清单，测试时只操作临时沙箱，不触碰真实游戏、Steam 或系统目录。它们不是“所有正版游戏版本均可安装”的兼容性承诺。

## 配方清单

| 配方 | 项目 / AppID | 来源归档（本地文件名） | 动作数 | 说明 |
|---|---|---|---:|---|
| `snowbot.zh-cn.v1.0.sd-patch.json` | SnowBot / 4243940 | `SnowBot汉化补丁_v1.0.zip` | 1 | 仅新增 `SnowBot/Content/Paks/SnowBot_zh_P.pak` |
| `asamu.zh-cn.v1.3.1.sd-patch.json` | A Story About My Uncle / 278360 | `ASAMU_简体中文完整汉化_v1.3.1.zip` | 11 | 全部为 `replace_file`；原版 SHA-256 取自本地原版备份，并已在 Steam Deck 正版安装（buildid `1822049`）上 11/11 逐字节核对 |
| `scheherazade.zh-cn.v1.0.sd-patch.json` | 1931: Scheherazade / 334850 | `Scheherazade_CN_v1.0.zip` | 156 | 154 个新增文件 + 清理 2 个 `cache_of_source` `.rpyc` |
| `scheherazade-fixpack.v1.0.sd-patch.json` | 1931: Scheherazade / 334850 | `Scheherazade_FixPack_v1.0.zip` | 7 | 替换 3 个原版 `.rpyc` + 新增 2 个 `.rpy` + 清理 2 个对应缓存 |
| `tales-of-maana.zh-cn.v1.2.sd-patch.json` | Tales of Maana: Lucy / 2461990 | `TalesOfMaana-Lucy_CN_TextFix_v1.2.zip` | 118 | 替换 57 个原版 `game/tl/zh/**.rpy` + 新增 2 个字体与 `zz_cn_font.rpy` + 清理 58 个对应 `.rpyc`；原版哈希只读采集自 Steam Deck 正版 0.7-beta |

`TalesOfMaana-Lucy_CN_TextFix_v1.2.zip`（AppID `2461990`）的 57 个 `game/tl/zh/**/*.rpy` 原版哈希最初在本地归档与原版备份中缺失。2026-12-29 通过只读方式计算 Steam Deck 已安装正版 0.7-beta（buildid `18950810`）的原版文件 SHA-256 后，严格配方已补齐；过程中未向仓库复制任何游戏字节，也未使用 `allow_unknown_original: true`。脱敏证据见 [deck-readonly-baseline-2026-12-29.json](../../research/deck-readonly-baseline-2026-12-29.json)，SteamOS 临时沙箱验证见 [deck-steamos-validation-2026-12-29.md](../../research/deck-steamos-validation-2026-12-29.md)，前期缺口与核验过程见 [a-class-real-audit.md](../../research/a-class-real-audit.md)。

## 严格性约定

- 每个配方均使用 `schema_version: 1`、`category: "A"`、`target_builds: []`；前四个标为 `["proton"]`，Tales 实机同时包含 Linux 原生与 Proton 双端目录，标为 `["linux-native", "proton"]`。
- 每个 `add_file` / `replace_file` 都携带补丁载荷的新 SHA-256；每个 `replace_file` 都携带 `expected_original_sha256`。
- 全部动作均未使用 `allow_unknown_original`；`remove_if_exists` 仅用于 `cache_of_source`（本次写入 `.rpy` 所对应的旧 `.rpyc`）。Tales 额外通过 `file_contains`（`utf-8-sig`）校验 `game/options.rpy` 中的 `define config.version = "0.7-beta"`。
- 目标路径与归档及原版目录的大小写保持一致；引擎在 Linux 上仍会执行逐级大小写与符号链接检查。
- 配方不执行包内的 `.bat` / `.ps1`，也不触碰可执行文件、创意工坊缓存、注册表或运行时注入。

## 本地使用（在仓库根目录执行）

配方按本地归档的根目录结构编写，请勿把补丁归档复制或提交到仓库。下列命令中的 `<...>` 为占位符：

```powershell
$zip = "<本地 01_发布包 下的补丁 zip>"
$recipe = "recipes/a-class/snowbot.zh-cn.v1.0.sd-patch.json"
$game = "<临时或已备份的测试游戏根目录>"
$state = "<专用测试 state 目录>"
$backup = "<专用测试 backup 目录>"

python -m cli inspect $zip --manifest $recipe --json
python -m cli dry-run $zip --manifest $recipe --game-dir $game --state-dir $state --json
python -m cli apply $zip --manifest $recipe --game-dir $game --state-dir $state --backup-root $backup --yes --json
python -m cli status --appid 4243940 --state-dir $state --json
python -m cli rollback --appid 4243940 --state-dir $state --purge-backup --yes --json
```

`--appid` 按上表替换；因为原始归档没有内嵌 `sd-patch.json`，执行 `apply` 时必须通过 `--manifest` 显式传入配方。真实包回归测试见 [tests/test_real_archives_optional.py](../../tests/test_real_archives_optional.py)。

## 回归运行

```powershell
$env:PYTHONIOENCODING = "utf-8"
python -m unittest tests.test_real_archives_optional -v
```

- 测试默认在仓库上两级查找 `游戏汉化/01_发布包`，也可通过环境变量 `STEAM_DECK_L10N_RELEASE_ROOT` 指定相同布局的本地目录。
- 将 `STEAM_DECK_L10N_REAL_STEAM_COMMON` 指向已安装正版游戏的 `steamapps/common` 后，会额外启用两项可选检查：只读比对 ASAMU 11 项、FixPack 3 项、Tales 57 项原版 SHA-256，以及把已安装 Tales 原版目录**只读复制到临时 Sandbox** 后执行补丁生命周期验证；全程不写真实游戏目录。
- 缺少真实发布包时，对应测试逐个跳过；常驻的配方静态校验仍会执行。
- 所有 `apply` 与 `rollback` 均在临时 `Sandbox` 中运行。

## 权利边界

所有补丁、翻译、字体、`.rpyc` 与游戏内容归各自作者及权利人所有。本目录只保存用于本地校验的路径、动作与哈希元数据；其中提及的字体或翻译许可须在原始发布包或作者说明内查证，不能据此推导出再分发授权。
