# Steam Deck / SteamOS Phase 1B 后端实机验证记录（2026-12-30）

> 环境：SteamOS `3.9.10` / Python `3.14.6` / `/home` (`ext4`) / `tomoon` 代理插件共存（存在虚拟接口 `Meta 198.18.0.1/30`）。  
> 边界：临时目录 `/home/deck/.cache/db1b-test`（`TMPDIR=/home/deck/.cache/db1b-tmp`），未触碰真实游戏目录、未安装 Decky 前端产物。

## 实测结果

1. **全量单元测试（不含可选 247 MiB 真实 ZIP 夹具）**：
   ```text
   Ran 106 tests in 20.753s
   OK (skipped=9)
   ```
   - 新增 Phase 1B 全部 15 项测试（网卡过滤、QR SVG 反向解码、LAN 上传安全契约、`service.py` 端到端与 mock Decky `main.py`）在 SteamOS Python `3.14.6` 上 **15/15 全绿**。
   - 9 项跳过均为未上传本地真实补丁 ZIP 时按设计自动跳过的 `test_real_archives_optional`。

2. **Linux 休眠检测主时钟可用性**：
   - `hasattr(time, "CLOCK_BOOTTIME")` → **`True`**。

3. **实机网卡枚举与 `tomoon` 虚拟接口过滤**：
   - `list_lan_interfaces()` 返回（IP 已在公开文档口径脱敏为示例 `192.168.1.42` 备注；实测为唯一 `wlan0` 私网 `/24`）：
     ```text
     [{'name': 'wlan0', 'ip': '<deck-lan-ip>', 'prefixlen': 24, 'is_private': True, 'warning': None}]
     ```
   - `Meta`（`198.18.0.1/30`）与 `lo`（`127.0.0.1`）均被精确过滤，未出现误选虚拟网卡或 `non_lan_subnet` 警告。

## 待完成（Milestone 1B-Live 剩余项）

- [ ] 清理 Deck 临时目录 `/home/deck/.cache/db1b-test`、`/home/deck/.cache/db1b-tmp`、`/home/deck/.cache/db1b.tar`；
- [ ] 推送 `main`（含 `.github/workflows/build-decky-plugin.yml`）触发 GitHub Actions 构建 `DeckBabel-decky-plugin`（`dist/index.js`）；
- [ ] 下载产物部署至 Deck `homebrew/plugins/DeckBabel`，实测 Decky v4 游戏模式 QAM 渲染、暗色主题手机扫码传真包、电源键休眠唤醒立即断连。
