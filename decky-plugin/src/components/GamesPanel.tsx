import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { GameEntry } from "../api";

interface Props {
  games: GameEntry[];
  pendingCount: number;
  busy: boolean;
  onRollback: (appid: number, purge: boolean) => void;
  onRecoverAll: () => void;
}

const STATUS_LABEL: Record<string, string> = {
  installed: "已安装",
  rolled_back: "已回滚",
  not_installed: "未安装",
  outdated_game_build: "游戏已更新",
  modified_externally: "外部改动",
  needs_recovery: "待恢复",
  rollback_failed: "回滚失败",
};

export const GamesPanel = ({ games, pendingCount, busy, onRollback, onRecoverAll }: Props) => {
  return (
    <PanelSection title={`受管游戏 (${games.length})`}>
      {pendingCount > 0 && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={onRecoverAll}>
            幂等恢复未完成事务 ({pendingCount})
          </ButtonItem>
        </PanelSectionRow>
      )}
      {games.length === 0 ? (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#9aa0a6" }}>
            未发现已受管或匹配 A 类配方的已安装游戏。
          </div>
        </PanelSectionRow>
      ) : (
        games.map((g) => {
          const canRollback = ["installed", "outdated_game_build", "modified_externally"].includes(g.status);
          return (
            <PanelSectionRow key={g.appid}>
              <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
                <div style={{ fontSize: "13px", fontWeight: 600 }}>
                  {g.name}
                </div>
                <div style={{ fontSize: "11px", color: "#9aa0a6" }}>
                  AppID {g.appid} · {STATUS_LABEL[g.status] ?? g.status}
                  {g.patch_version ? ` · v${g.patch_version}` : ""}
                </div>
                {canRollback && (
                  <ButtonItem layout="below" disabled={busy} onClick={() => onRollback(g.appid, false)}>
                    回滚原版（保留备份）
                  </ButtonItem>
                )}
              </div>
            </PanelSectionRow>
          );
        })
      )}
    </PanelSection>
  );
};
