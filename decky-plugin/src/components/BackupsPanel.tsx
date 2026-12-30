import { useState } from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { GameEntry } from "../api";

interface Props {
  games: GameEntry[];
  busy: boolean;
  gameErrors: Record<number, string>;
  onPurgeBackup: (appid: number) => void;
}

const formatBytes = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return i === 0 ? `${Math.round(value)} B` : `${value.toFixed(value >= 10 ? 1 : 2)} ${units[i]}`;
};

const STATUS_LABEL: Record<string, { label: string; color: string }> = {
  installed: { label: "已安装", color: "#6dd58c" },
  rolled_back: { label: "已回滚", color: "#9aa0a6" },
  outdated_game_build: { label: "游戏已更新", color: "#fdd663" },
  modified_externally: { label: "外部改动", color: "#fdd663" },
  needs_recovery: { label: "待恢复", color: "#f28b82" },
  rollback_failed: { label: "回滚失败", color: "#f28b82" },
};

export const BackupsPanel = ({ games, busy, gameErrors, onPurgeBackup }: Props) => {
  const [expanded, setExpanded] = useState(false);
  const [actionAppid, setActionAppid] = useState<number | null>(null);

  const backedUpGames = games.filter(
    (g) => Boolean(g.backup_exists) && ((g.backup_file_count ?? 0) > 0 || (g.backup_bytes ?? 0) > 0)
  );
  const totalBytes = backedUpGames.reduce((sum, g) => sum + (g.backup_bytes ?? 0), 0);

  return (
    <PanelSection
      title={
        backedUpGames.length > 0
          ? `原版备份 (${formatBytes(totalBytes)})`
          : "原版备份"
      }
    >
      {backedUpGames.length === 0 ? (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#9aa0a6" }}>
            当前没有占用空间的原版备份。
          </div>
        </PanelSectionRow>
      ) : (
        <>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy}
              onClick={() => {
                setExpanded((v) => !v);
                setActionAppid(null);
              }}
            >
              {expanded
                ? "收起备份"
                : `查看备份 (${backedUpGames.length} 款 · ${formatBytes(totalBytes)})`}
            </ButtonItem>
          </PanelSectionRow>
          {expanded &&
            backedUpGames.map((g) => {
              const isRolledBack = g.status === "rolled_back";
              const backupBytes = g.backup_bytes ?? 0;
              const backupFiles = g.backup_file_count ?? 0;
              const meta = STATUS_LABEL[g.status] ?? { label: g.status, color: "#9aa0a6" };
              const showAction = actionAppid === g.appid;

              return (
                <PanelSectionRow key={g.appid}>
                  <div
                    style={{
                      width: "100%",
                      padding: "8px",
                      borderRadius: "6px",
                      background: "rgba(255,255,255,0.05)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                    }}
                  >
                    <div style={{ fontSize: "13px", fontWeight: 600 }}>{g.name}</div>
                    <div style={{ fontSize: "11px", color: meta.color }}>
                      AppID {g.appid} · {meta.label} · {formatBytes(backupBytes)} · {backupFiles} 个文件
                    </div>
                    {g.backup_root && (
                      <div style={{ fontSize: "11px", color: "#9aa0a6", wordBreak: "break-all" }}>
                        路径：{g.backup_root}/{g.appid}
                      </div>
                    )}
                    {gameErrors[g.appid] && (
                      <div style={{ fontSize: "11px", color: "#f28b82", lineHeight: 1.4, wordBreak: "break-word" }}>
                        {gameErrors[g.appid]}
                      </div>
                    )}
                    {!showAction && (
                      <ButtonItem
                        layout="below"
                        disabled={busy}
                        onClick={() => setActionAppid(g.appid)}
                      >
                        删除备份
                      </ButtonItem>
                    )}
                    {showAction && !isRolledBack && (
                      <div
                        style={{
                          padding: "8px",
                          borderRadius: "6px",
                          background: "rgba(242,139,130,0.12)",
                          display: "flex",
                          flexDirection: "column",
                          gap: "6px",
                        }}
                      >
                        <div style={{ fontSize: "12px", color: "#f28b82", lineHeight: 1.4 }}>
                          ⚠ 该游戏目前仍打着补丁，不能删除原版备份！删除备份会导致无法回滚原版，请先在上方「受管游戏」中回滚原版后再删除备份。
                        </div>
                        <ButtonItem
                          layout="below"
                          disabled={busy}
                          onClick={() => setActionAppid(null)}
                        >
                          知道了
                        </ButtonItem>
                      </div>
                    )}
                    {showAction && isRolledBack && (
                      <div
                        style={{
                          padding: "8px",
                          borderRadius: "6px",
                          background: "rgba(253,214,99,0.1)",
                          display: "flex",
                          flexDirection: "column",
                          gap: "6px",
                        }}
                      >
                        <div style={{ fontSize: "12px", color: "#fdd663", lineHeight: 1.4 }}>
                          确认永久删除「{g.name}」的原版备份（{formatBytes(backupBytes)}，{backupFiles} 个文件）？删除后不影响已还原的游戏文件，并可释放磁盘空间。
                        </div>
                        <ButtonItem
                          layout="below"
                          disabled={busy}
                          onClick={() => {
                            setActionAppid(null);
                            onPurgeBackup(g.appid);
                          }}
                        >
                          确认删除备份
                        </ButtonItem>
                        <ButtonItem
                          layout="below"
                          disabled={busy}
                          onClick={() => setActionAppid(null)}
                        >
                          取消
                        </ButtonItem>
                      </div>
                    )}
                  </div>
                </PanelSectionRow>
              );
            })}
        </>
      )}
    </PanelSection>
  );
};
