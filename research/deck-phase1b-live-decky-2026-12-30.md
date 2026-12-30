# Steam Deck 游戏模式 Decky v4.0.0 实机验收记录（2026-12-30）

> 环境：SteamOS `3.9.10` / Python `3.14.6` / Decky Loader `v4.0.0` / `tomoon` 代理插件共存（存在虚拟网卡 `Meta 198.18.0.1/30`）。  
> 构建产物：GitHub Actions（[build-decky-plugin.yml](../.github/workflows/build-decky-plugin.yml)）首次构建即通过并产出 `DeckBabel-decky-plugin.zip`。  
> 脱敏声明：本记录不含真实局域网 IP 或一次性上传 token。

## 实机验收通过项

1. **免 root 加载成功**：部署至 `/home/deck/homebrew/plugins/DeckBabel` 并重启 `plugin_loader.service` 后，Steam Deck 游戏模式 QAM 菜单一把点亮 **DeckBabel**（`"flags": []`）。
2. **代理虚拟网卡过滤有效**：开启临时上传后仅监听物理无线网卡 `wlan0`（动态高位端口），未误绑 `tomoon` `Meta 198.18.0.1/30` 或 `lo`。
3. **零依赖纯 Python 二维码真机可扫**：深色 QAM 面板上 4 模块白底静区 SVG 二维码清晰锐利，实机手机扫码**直接打开上传页面**。
4. **休眠自动关停生效**：按电源键休眠再唤醒后，上传会话与二维码自动消失并回到未开启状态（`CLOCK_BOOTTIME` 漂移检测 + `RegisterForOnSuspendRequest` 双保险真机生效）。

## 实测通过的端到端全链路（2026-12-30 全部通关）

1. **PC 端短地址 + 6 位一次性配对码直连**：重新部署含 `a32f73f` 的 GitHub Actions 产物（`DeckBabel-decky-plugin_(1).zip`，28 个文件）后，电脑浏览器直接打开短地址并输入 Deck 上显示的 6 位一次性配对码，成功进入上传页（无需手机中转）。
2. **真实补丁包全闭环（SnowBot，`4243940`）**：
   - 电脑端浏览器上传 `SnowBot汉化补丁_v1.0.zip` 至待检收件箱；
   - 插件自动匹配内置严格配方并展示预览安装计划；
   - 用户确认执行事务安装后启动游戏：**游戏内中文显示正常**；
   - 退出游戏后在 Decky 插件内一键「回滚原版」：**中文消失、恢复原版状态，全程顺畅无报错**。

## 后续可选方向（Phase 1B.2 / Phase 2）

- **GitHub Release 发布包**：将已验收的 `DeckBabel-decky-plugin.zip` 挂到 GitHub Release，方便普通玩家通过 Decky 开发者模式「从 URL / ZIP 安装」零 SSH 体验；
- **桌面模式本地导入**（可选）：增加「扫描 `~/Downloads` 里的 `.zip`」按钮，方便偶尔切桌面下包的用户；
- **多游戏扩大实机回归**：在 Decky 插件 UI 下继续跑完 ASAMU / Scheherazade / Tales of Maana 的上传→预览→安装→回滚验收；
- **Phase 2**：纯 Python 移植 B 类专用二进制差分补丁（`35MM` / `AfterHours`）。
