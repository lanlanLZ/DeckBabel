import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { ApplyPlan } from "../api";

interface Props {
  plan: ApplyPlan;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export const PreviewModal = ({ plan, busy, onConfirm, onCancel }: Props) => {
  const counts = plan.actions.reduce<Record<string, number>>((acc, a) => {
    acc[a.mode] = (acc[a.mode] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <PanelSection title="确认安装预览">
      <PanelSectionRow>
        <div style={{ fontSize: "12px", lineHeight: 1.5, wordBreak: "break-all" }}>
          <div><strong>游戏：</strong>{plan.game_name} ({plan.appid})</div>
          <div><strong>配方：</strong>{plan.patch.id} v{plan.patch.version} ({plan.recipe_source})</div>
          {plan.stack_on_patch && (
            <div style={{ color: "#8ab4f8" }}>
              <strong>叠装模式：</strong>将叠加在「{plan.stack_on_patch}」之上（回滚时会先退顶层）
            </div>
          )}
          <div><strong>动作：</strong>{Object.entries(counts).map(([k, v]) => `${k}×${v}`).join(" / ")}</div>
          <div><strong>写入：</strong>{(plan.space.target_bytes / (1024 * 1024)).toFixed(1)} MiB · <strong>备份：</strong>{(plan.space.backup_bytes / (1024 * 1024)).toFixed(1)} MiB</div>
          <div><strong>备份目录：</strong>{plan.backup_root}</div>
        </div>
      </PanelSectionRow>
      {plan.game_running_check === "running" && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#f28b82" }}>
            检测到游戏正在运行，请先退出游戏后再安装。
          </div>
        </PanelSectionRow>
      )}
      {plan.game_running_check === "unavailable" && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#f28b82" }}>
            无法自动确认游戏是否已关闭（fail-closed），已暂停写入。请在退出游戏并确认系统状态后重试。
          </div>
        </PanelSectionRow>
      )}
      {plan.warnings.length > 0 && (
        <PanelSectionRow>
          <div style={{ fontSize: "11px", color: "#fdd663" }}>
            警告：{plan.warnings.join("；")}
          </div>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={busy || plan.game_running_check !== "not_running"}
          onClick={onConfirm}
        >
          确认执行事务安装
        </ButtonItem>
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" disabled={busy} onClick={onCancel}>
          取消
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
};
