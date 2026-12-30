import { useState } from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { DownloadEntry, InboxItem } from "../api";

interface Props {
  items: InboxItem[];
  downloads: DownloadEntry[];
  busy: boolean;
  itemErrors: Record<string, string>;
  onPreview: (inboxId: string, recipeId: string | null) => void;
  onDelete: (inboxId: string) => void;
  onRefreshDownloads: () => void;
  onImportDownload: (filename: string) => void;
}

const fmtBytes = (n: number): string => {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MiB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${n} B`;
};

export const InboxPanel = ({
  items,
  downloads,
  busy,
  itemErrors,
  onPreview,
  onDelete,
  onRefreshDownloads,
  onImportDownload,
}: Props) => {
  const [showDownloads, setShowDownloads] = useState(false);

  return (
    <PanelSection title={`待检收件箱 (${items.length})`}>
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={busy}
          onClick={() => {
            const next = !showDownloads;
            setShowDownloads(next);
            if (next) onRefreshDownloads();
          }}
        >
          {showDownloads ? "收起 ~/Downloads 列表" : "从 ~/Downloads 导入"}
        </ButtonItem>
      </PanelSectionRow>

      {showDownloads && (
        downloads.length === 0 ? (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#9aa0a6" }}>
              ~/Downloads 中未找到 .zip 或 .sd-patch.json 文件。
            </div>
          </PanelSectionRow>
        ) : (
          downloads.map((d) => (
            <PanelSectionRow key={d.name}>
              <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
                <div style={{ fontSize: "12px", wordBreak: "break-all" }}>{d.name}</div>
                <div style={{ fontSize: "11px", color: "#9aa0a6" }}>
                  [{d.kind === "manifest" ? "配方" : "补丁包"}] · {fmtBytes(d.size)}
                </div>
                <ButtonItem layout="below" disabled={busy} onClick={() => onImportDownload(d.name)}>
                  导入到收件箱
                </ButtonItem>
              </div>
            </PanelSectionRow>
          ))
        )
      )}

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
          const matched = item.matched_recipes ?? [];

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
                {itemErrors[item.id] && (
                  <div style={{ fontSize: "11px", color: "#f28b82", lineHeight: 1.4, wordBreak: "break-word" }}>
                    {itemErrors[item.id]}
                  </div>
                )}
                {canPreview && matched.length > 1 ? (
                  matched.map((r) => (
                    <ButtonItem key={r.id} layout="below" disabled={busy} onClick={() => onPreview(item.id, r.id)}>
                      预览：{r.name}
                    </ButtonItem>
                  ))
                ) : (
                  canPreview && (
                    <ButtonItem layout="below" disabled={busy} onClick={() => onPreview(item.id, matched[0]?.id ?? null)}>
                      预览安装计划
                    </ButtonItem>
                  )
                )}
                <ButtonItem layout="below" disabled={busy} onClick={() => onDelete(item.id)}>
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
