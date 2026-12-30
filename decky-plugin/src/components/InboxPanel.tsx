import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { InboxItem } from "../api";

interface Props {
  items: InboxItem[];
  onPreview: (inboxId: string, recipeId: string | null) => void;
  onDelete: (inboxId: string) => void;
}

const fmtBytes = (n: number): string => {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MiB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${n} B`;
};

export const InboxPanel = ({ items, onPreview, onDelete }: Props) => {
  return (
    <PanelSection title={`待检收件箱 (${items.length})`}>
      {items.length === 0 ? (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#9aa0a6" }}>
            暂无已上传的补丁包或配方。
          </div>
        </PanelSectionRow>
      ) : (
        items.map((item) => {
          const cls = item.kind === "manifest" ? "配方" : item.inspect?.classification ?? "未知";
          const canPreview =
            item.kind === "patch" &&
            (item.inspect?.supported || (item.matched_recipes && item.matched_recipes.length > 0));
          const recipeId = item.matched_recipes?.[0]?.id ?? null;

          return (
            <PanelSectionRow key={item.id}>
              <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
                <div style={{ fontSize: "13px", fontWeight: 600, wordBreak: "break-all" }}>
                  {item.display_name}
                </div>
                <div style={{ fontSize: "11px", color: "#9aa0a6" }}>
                  [{cls}] · {fmtBytes(item.size)}
                </div>
                {item.inspect && !item.inspect.supported && item.inspect.reason && !canPreview && (
                  <div style={{ fontSize: "11px", color: "#f28b82" }}>
                    拒绝原因：{item.inspect.reason}
                  </div>
                )}
                {canPreview && (
                  <ButtonItem layout="below" onClick={() => onPreview(item.id, recipeId)}>
                    预览安装计划
                  </ButtonItem>
                )}
                <ButtonItem layout="below" onClick={() => onDelete(item.id)}>
                  删除
                </ButtonItem>
              </div>
            </PanelSectionRow>
          );
        })
      )}
    </PanelSection>
  );
};
