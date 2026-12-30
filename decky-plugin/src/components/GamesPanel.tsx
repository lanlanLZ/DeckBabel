import { useState } from "react";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { GameEntry } from "../api";

interface Props {
  games: GameEntry[];
  pendingCount: number;
  busy: boolean;
  gameErrors: Record<number, string>;
  onRollback: (appid: number, purge: boolean) => void;
  onPurgeBackup: (appid: number) => void;
  onRecoverAll: () => void;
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

const STATUS_META: Record<string, { label: string; color: string }> = {
  installed: { label: "已安装", color: "#6dd58c" },
  rolled_back: { label: "已回滚", color: "#9aa0a6" },
  not_installed: { label: "未安装", color: "#9aa0a6" },
  outdated_game_build: { label: "游戏已更新", color: "#fdd663" },
  modified_externally: { label: "外部改动", color: "#fdd663" },
  needs_recovery: { label: "待恢复", color: "#f28b82" },
  rollback_failed: { label: "回滚失败", color: "#f28b82" },
};

export const GamesPanel = ({ games, pendingCount, busy, gameErrors, onRollback, onPurgeBackup, onRecoverAll }: Props) => {
  const [confirmAppid, setConfirmAppid] = useState<number | null>(null);
  const [purgeBackup, setPurgeBackup] = useState<boolean>(false);
  const [expandedBackupAppid, setExpandedBackupAppid] = useState<number | null>(null);
  const [backupActionAppid, setBackupActionAppid] = useState<number | null>(null);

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
          const meta = STATUS_META[g.status] ?? { label: g.status, color: "#9aa0a6" };
          const confirming = confirmAppid === g.appid;
          const isRolledBack = g.status === "rolled_back";
          const backupBytes = g.backup_bytes ?? 0;
          const backupFiles = g.backup_file_count ?? 0;
          const hasBackup = Boolean(g.backup_exists) && (backupFiles > 0 || backupBytes > 0);
          const showBackup = expandedBackupAppid === g.appid;
          const showBackupAction = backupActionAppid === g.appid;

          return (
            <PanelSectionRow key={g.appid}>
              <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
                <div style={{ fontSize: "13px", fontWeight: 600 }}>
                  {g.name}
                </div>
                <div style={{ fontSize: "11px", color: meta.color }}>
                  AppID {g.appid} · {meta.label}
                  {g.patch_version ? ` · v${g.patch_version}` : ""}
                  {(g.layer_count ?? 0) > 1 ? ` · 共 ${g.layer_count} 层` : ""}
                  {g.modified_targets && g.modified_targets.length > 0
                    ? `（改动 ${g.modified_targets.length} 项）`
                    : ""}
                  {hasBackup && isRolledBack ? ` · 备份未删 (${formatBytes(backupBytes)})` : ""}
                  {hasBackup && !isRolledBack ? ` · 备份 ${formatBytes(backupBytes)}` : ""}
                  {!hasBackup && g.backup_purged ? " · 备份已清理" : ""}
                </div>
                {gameErrors[g.appid] && (
                  <div style={{ fontSize: "11px", color: "#f28b82", lineHeight: 1.4, wordBreak: "break-word" }}>
                    {gameErrors[g.appid]}
                  </div>
                )}
                {canRollback && !confirming && (
                  <ButtonItem
                    layout="below"
                    disabled={busy}
                    onClick={() => {
                      setConfirmAppid(g.appid);
                      setPurgeBackup(false);
                      setExpandedBackupAppid(null);
                      setBackupActionAppid(null);
                    }}
                  >
                    {(g.layer_count ?? 0) > 1 ? "回滚顶层补丁" : "回滚原版"}
                  </ButtonItem>
                )}
                {hasBackup && !confirming && (
                  <ButtonItem
                    layout="below"
                    disabled={busy}
                    onClick={() => {
                      if (showBackup) {
                        setExpandedBackupAppid(null);
                        setBackupActionAppid(null);
                      } else {
                        setExpandedBackupAppid(g.appid);
                        setBackupActionAppid(null);
                      }
                    }}
                  >
                    {showBackup ? "收起备份" : `查看备份 (${formatBytes(backupBytes)})`}
                  </ButtonItem>
                )}
                {showBackup && hasBackup && !confirming && (
                  <div
                    style={{
                      padding: "8px",
                      borderRadius: "6px",
                      background: "rgba(255,255,255,0.05)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                    }}
                  >
                    <div style={{ fontSize: "12px", color: "#e8eaed" }}>
                      原版备份：{formatBytes(backupBytes)} · {backupFiles} 个文件
                    </div>
                    {g.backup_root && (
                      <div style={{ fontSize: "11px", color: "#9aa0a6", wordBreak: "break-all" }}>
                        路径：{g.backup_root}/{g.appid}
                      </div>
                    )}
                    {!showBackupAction && (
                      <ButtonItem
                        layout="below"
                        disabled={busy}
                        onClick={() => setBackupActionAppid(g.appid)}
                      >
                        删除备份
                      </ButtonItem>
                    )}
                    {showBackupAction && !isRolledBack && (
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
                          ⚠ 该游戏目前仍打着补丁，不能删除原版备份！删除备份会导致无法回滚原版，请先点击「回滚原版」恢复后再删除备份。
                        </div>
                        <ButtonItem
                          layout="below"
                          disabled={busy}
                          onClick={() => setBackupActionAppid(null)}
                        >
                          知道了
                        </ButtonItem>
                      </div>
                    )}
                    {showBackupAction && isRolledBack && (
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
                            setBackupActionAppid(null);
                            setExpandedBackupAppid(null);
                            onPurgeBackup(g.appid);
                          }}
                        >
                          确认删除备份
                        </ButtonItem>
                        <ButtonItem
                          layout="below"
                          disabled={busy}
                          onClick={() => setBackupActionAppid(null)}
                        >
                          取消
                        </ButtonItem>
                      </div>
                    )}
                  </div>
                )}
                {confirming && (
                  <div
                    style={{
                      padding: "8px",
                      borderRadius: "6px",
                      background: "rgba(255,255,255,0.05)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                    }}
                  >
                    <div style={{ fontSize: "12px", color: "#fdd663" }}>
                      {(g.layer_count ?? 0) > 1
                        ? `确认先回滚顶层「${g.patch_id ?? ""}」？（底层汉化将保持不变）`
                        : `确认将「${g.name}」恢复为原版文件？`}
                    </div>
                    <ToggleField
                      label="回滚校验通过后删除原版备份"
                      checked={purgeBackup}
                      onChange={setPurgeBackup}
                    />
                    <ButtonItem
                      layout="below"
                      disabled={busy}
                      onClick={() => {
                        setConfirmAppid(null);
                        onRollback(g.appid, purgeBackup);
                      }}
                    >
                      确认回滚
                    </ButtonItem>
                    <ButtonItem layout="below" disabled={busy} onClick={() => setConfirmAppid(null)}>
                      取消
                    </ButtonItem>
                  </div>
                )}
              </div>
            </PanelSectionRow>
          );
        })
      )}
    </PanelSection>
  );
};
