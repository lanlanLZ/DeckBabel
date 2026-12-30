import { useState } from "react";
import {
  ButtonItem,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  ToggleField,
} from "@decky/ui";
import { PluginSettings } from "../api";

interface Props {
  settings: PluginSettings;
  busy: boolean;
  inboxCount: number;
  onUpdate: (patch: Partial<PluginSettings>) => void;
  onClearInbox: () => void;
}

export const SettingsPanel = ({ settings, busy, inboxCount, onUpdate, onClearInbox }: Props) => {
  const [expanded, setExpanded] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);

  return (
    <PanelSection title="设置与维护">
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => setExpanded((v) => !v)}>
          {expanded ? "收起设置" : "展开设置"}
        </ButtonItem>
      </PanelSectionRow>

      {expanded && (
        <>
          <PanelSectionRow>
            <DropdownItem
              label="原版备份位置"
              rgOptions={[
                { data: "steam_library", label: "Steam 库同卷（推荐，防爆内置盘）" },
                { data: "state_dir", label: "Decky 插件数据目录" },
              ]}
              selectedOption={settings.backup_mode}
              onChange={(opt) =>
                onUpdate({ backup_mode: String(opt.data) as PluginSettings["backup_mode"] })
              }
            />
          </PanelSectionRow>

          <PanelSectionRow>
            <DropdownItem
              label="单包大小上限"
              rgOptions={[
                { data: 128, label: "128 MiB" },
                { data: 256, label: "256 MiB" },
                { data: 512, label: "512 MiB（默认）" },
                { data: 1024, label: "1024 MiB" },
              ]}
              selectedOption={settings.max_upload_mb}
              onChange={(opt) => onUpdate({ max_upload_mb: Number(opt.data) })}
            />
          </PanelSectionRow>

          <PanelSectionRow>
            <DropdownItem
              label="电脑直传端口"
              rgOptions={[
                { data: 0, label: "随机高位端口（默认）" },
                { data: 18421, label: "固定 18421（便于书签）" },
                { data: 19421, label: "固定 19421" },
                { data: 28421, label: "固定 28421" },
              ]}
              selectedOption={settings.preferred_port ?? 0}
              onChange={(opt) => onUpdate({ preferred_port: Number(opt.data) })}
            />
          </PanelSectionRow>

          <PanelSectionRow>
            <ToggleField
              label="单次上传完成后自动关闭"
              checked={settings.single_use}
              onChange={(val) => onUpdate({ single_use: val })}
            />
          </PanelSectionRow>

          {inboxCount > 0 && (
            <PanelSectionRow>
              {!confirmClear ? (
                <ButtonItem layout="below" disabled={busy} onClick={() => setConfirmClear(true)}>
                  清空待检收件箱 ({inboxCount})
                </ButtonItem>
              ) : (
                <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "6px" }}>
                  <div style={{ fontSize: "12px", color: "#fdd663" }}>
                    确认清空全部 {inboxCount} 个待检文件？（不会影响已安装补丁）
                  </div>
                  <ButtonItem
                    layout="below"
                    disabled={busy}
                    onClick={() => {
                      setConfirmClear(false);
                      onClearInbox();
                    }}
                  >
                    确认清空
                  </ButtonItem>
                  <ButtonItem layout="below" onClick={() => setConfirmClear(false)}>
                    取消
                  </ButtonItem>
                </div>
              )}
            </PanelSectionRow>
          )}
        </>
      )}
    </PanelSection>
  );
};
