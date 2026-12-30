# Steam Deck 游戏模式 Decky v4.0.0 实机验收记录（2026-12-30）

> 环境：SteamOS `3.9.10` / Python `3.14.6` / Decky Loader `v4.0.0` / `tomoon` 代理插件共存（存在虚拟网卡 `Meta 198.18.0.1/30`）。  
> 构建产物：GitHub Actions（[build-decky-plugin.yml](../.github/workflows/build-decky-plugin.yml)）首次构建即通过并产出 `DeckBabel-decky-plugin.zip`。  
> 脱敏声明：本记录不含真实局域网 IP 或一次性上传 token。

## 实机验收通过项

1. **免 root 加载成功**：部署至 `/home/deck/homebrew/plugins/DeckBabel` 并重启 `plugin_loader.service` 后，Steam Deck 游戏模式 QAM 菜单一把点亮 **DeckBabel**（`"flags": []`）。
2. **代理虚拟网卡过滤有效**：开启临时上传后仅监听物理无线网卡 `wlan0`（动态高位端口），未误绑 `tomoon` `Meta 198.18.0.1/30` 或 `lo`。
3. **零依赖纯 Python 二维码真机可扫**：深色 QAM 面板上 4 模块白底静区 SVG 二维码清晰锐利，实机手机扫码**直接打开上传页面**。
4. **休眠自动关停生效**：按电源键休眠再唤醒后，上传会话与二维码自动消失并回到未开启状态（`CLOCK_BOOTTIME` 漂移检测 + `RegisterForOnSuspendRequest` 双保险真机生效）。

## 实测通过的端到端全链路（2026-12-30，4/4 全游戏通关）

### 双路传包与 Phase 1B.2 体验功能
1. **PC 端短地址 + 6 位一次性配对码直连**：浏览器打开短地址并输入 6 位一次性配对码（输错 5 次熔断）直传补丁，无需手机中转。
2. **固定端口 `18421` + 设置与维护面板（`40ca91b`）**：实测固定端口监听生效，备份位置、单包上限、单次上传开关与「一键清空收件箱」均正常。
3. **卡片内联中文报错（`75c4991`）**：在收件箱未装主包时点击 `Scheherazade_FixPack_v1.0.zip` 预览，友好中文错误直接显示在当前卡片下方，无需滚动回顶部查看。
4. **`~/Downloads` 一键导入**：模拟桌面模式下载包放至 `~/Downloads` 后，在插件收件箱内一键扫描导入并完成安装回滚。
5. **回滚二次确认 + 可选删除原版备份**：勾选「删除原版备份」后回滚，状态记为 `backup_purged: true`，且 `.steam-deck-l10n-backups/<appid>/<patch_id>/<tx_id>` 连同空父目录被自动彻底清理。
6. **独立「原版备份」分区（`4c87a16`、`3c40d7d`）**：位于「受管游戏」与「设置与维护」之间，保持游戏列表连续紧凑。打着补丁时点「删除备份」弹出警告框并硬拒绝（`BACKUP_IN_USE`）；已回滚后二次确认清理——实测将 `Scheherazade（334850）` 遗留的 **3 个历史目录（212.4 KiB，含 2 次 FixPack + 1 次主包）** 一次性彻底清零（`backup_purged: true`，`backup_purged_at: 2026-12-30T15:39:33+00:00`）。

### A 类 4/4 游戏 Decky UI 全链路验收
1. **SnowBot（`4243940`）**：电脑 6 位配对码直传 `SnowBot汉化补丁_v1.0.zip` → 自动匹配 → 预览 → 确认安装 → 进游戏有中文 → 一键回滚原版（中文恢复无）。
2. **1931: Scheherazade（`334850`）**：LIFO 栈式叠装（`55f2256`）实测：单装 FixPack 被 `game/fonts/cn.ttf` 前置防呆拦截 → 安装主包 → 叠装 FixPack（共 2 层）→ 第 1 次回滚退 FixPack（主包保留）→ 第 2 次回滚彻底还原。
3. **A Story About My Uncle / ASAMU（`278360`）**：电脑 6 位配对码直传 `ASAMU_简体中文完整汉化_v1.3.1.zip`（约 62.9 MiB，11 项覆写）→ 预览 → 确认安装（`14:08:20Z`–`14:08:22Z`，约 2 秒）→ 进游戏中文正常 → 勾选「删除原版备份」回滚（`14:09:57Z`，`backup_purged: true`，备份目录与空父目录已清空）。
4. **Tales of Maana: Lucy（`2461990`）**：`~/Downloads` 一键导入 `TalesOfMaana-Lucy_CN_TextFix_v1.2.zip`（约 1.8 MiB，`0.7-beta` 前置 + 57 覆写 + 2 字体 + `zz_cn_font.rpy` + 58 `.rpyc` 缓存再生）→ 预览 → 确认安装（`14:13:09Z`）→ 进游戏中文正常 → 勾选「删除原版备份」回滚（`14:14:11Z`，`backup_purged: true`，备份目录与空父目录已清空）。

## 后续可选方向（Release / Phase 2）

- **GitHub Release 发布包**：将已验收的 `DeckBabel-decky-plugin.zip` 挂到 GitHub Release，方便普通玩家通过 Decky 开发者模式「从 URL / ZIP 安装」零 SSH 体验；
- **Phase 2**：纯 Python 移植 B 类专用二进制差分补丁（`35MM` / `AfterHours`）。
