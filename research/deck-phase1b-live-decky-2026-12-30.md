# Steam Deck 游戏模式 Decky v4.0.0 实机验收记录（2026-12-30）

> 环境：SteamOS `3.9.10` / Python `3.14.6` / Decky Loader `v4.0.0` / `tomoon` 代理插件共存（存在虚拟网卡 `Meta 198.18.0.1/30`）。  
> 构建产物：GitHub Actions（[build-decky-plugin.yml](../.github/workflows/build-decky-plugin.yml)）首次构建即通过并产出 `DeckBabel-decky-plugin.zip`。  
> 脱敏声明：本记录不含真实局域网 IP 或一次性上传 token。

## 实机验收通过项

1. **免 root 加载成功**：部署至 `/home/deck/homebrew/plugins/DeckBabel` 并重启 `plugin_loader.service` 后，Steam Deck 游戏模式 QAM 菜单一把点亮 **DeckBabel**（`"flags": []`）。
2. **代理虚拟网卡过滤有效**：开启临时上传后仅监听物理无线网卡 `wlan0`（动态高位端口），未误绑 `tomoon` `Meta 198.18.0.1/30` 或 `lo`。
3. **零依赖纯 Python 二维码真机可扫**：深色 QAM 面板上 4 模块白底静区 SVG 二维码清晰锐利，实机手机扫码**直接打开上传页面**。
4. **休眠自动关停生效**：按电源键休眠再唤醒后，上传会话与二维码自动消失并回到未开启状态（`CLOCK_BOOTTIME` 漂移检测 + `RegisterForOnSuspendRequest` 双保险真机生效）。

## 实测发现的体验改进项（Phase 1B.1 候选）

- **PC 端直传免扫码配对**：当补丁包仅在电脑本地时，需先用手机扫码再转发链接给电脑，体验不够顺滑。计划在保留二维码的同时新增 **「短地址（IP:端口）+ 6 位一次性配对码」**（输错 5 次即熔断关闭，验证通过后换发同等级 256-bit 会话令牌），兼顾手机扫码与电脑直输。
- **端到端传包实装闭环**：仍待使用上述优化后的上传页完成一次真实电脑/手机直传 `.zip` → `预览安装计划` → `确认执行事务安装` → `进游戏验中文` → `回滚原版`。
