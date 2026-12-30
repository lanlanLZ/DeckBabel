import { useEffect, useState } from "react";
import { definePlugin } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, staticClasses } from "@decky/ui";
import { FaLanguage } from "react-icons/fa";
import {
  ApplyPlan,
  DownloadEntry,
  OverviewData,
  PluginSettings,
  clearInbox,
  confirmApply,
  deleteInboxItem,
  getOverview,
  importDownload,
  listDownloads,
  previewApply,
  recoverAll,
  rollbackGame,
  stopLanUpload,
  updateSettings,
} from "./api";
import { GamesPanel } from "./components/GamesPanel";
import { InboxPanel } from "./components/InboxPanel";
import { PreviewModal } from "./components/PreviewModal";
import { SettingsPanel } from "./components/SettingsPanel";
import { UploadPanel } from "./components/UploadPanel";

const Content = () => {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [downloads, setDownloads] = useState<DownloadEntry[]>([]);
  const [plan, setPlan] = useState<{ inboxId: string; recipeId: string | null; data: ApplyPlan } | null>(null);
  const [latestPatchId, setLatestPatchId] = useState<string | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = async (highlightNew = false) => {
    const prevIds = new Set((overview?.inbox ?? []).map((i) => i.id));
    const res = await getOverview();
    if (res.ok && res.data) {
      setOverview(res.data);
      if (highlightNew) {
        const addedPatch = res.data.inbox.find(
          (i) => i.kind === "patch" && !prevIds.has(i.id) && (i.inspect?.supported || (i.matched_recipes?.length ?? 0) > 0)
        );
        if (addedPatch) {
          setLatestPatchId(addedPatch.id);
        }
      }
    } else if (res.error) {
      setMessage(`${res.error.code}: ${res.error.message}`);
    }
  };

  const refreshDownloads = async () => {
    const res = await listDownloads();
    if (res.ok && res.data) {
      setDownloads(res.data);
    } else if (res.error) {
      setMessage(`${res.error.code}: ${res.error.message}`);
    }
  };

  useEffect(() => {
    void refresh(false);
    // Best-effort Steam suspend hook (accelerator only; backend uses CLOCK_BOOTTIME as primary).
    let unregister: (() => void) | undefined;
    try {
      const reg = (window as any)?.SteamClient?.System?.RegisterForOnSuspendRequest?.(() => {
        void stopLanUpload();
      });
      if (typeof reg?.unregister === "function") {
        unregister = () => reg.unregister();
      }
    } catch {
      // Ignore if unavailable on this SteamOS / CEF build.
    }
    return () => {
      try {
        unregister?.();
      } catch {
        // Ignore cleanup errors.
      }
    };
  }, []);

  const handlePreview = async (inboxId: string, recipeId: string | null) => {
    setBusy(true);
    setMessage(null);
    setLatestPatchId(null);
    try {
      const res = await previewApply(inboxId, recipeId);
      if (res.ok && res.data) {
        setPlan({ inboxId, recipeId, data: res.data });
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async () => {
    if (!plan) return;
    setBusy(true);
    setMessage(null);
    try {
      const res = await confirmApply(plan.inboxId, plan.recipeId, plan.data.confirm_token);
      if (res.ok && res.data) {
        setMessage(`安装成功：AppID ${res.data.appid}（tx ${res.data.tx_id}）`);
        setPlan(null);
        await refresh(false);
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteInbox = async (inboxId: string) => {
    setBusy(true);
    try {
      await deleteInboxItem(inboxId);
      if (plan?.inboxId === inboxId) setPlan(null);
      if (latestPatchId === inboxId) setLatestPatchId(null);
      await refresh(false);
    } finally {
      setBusy(false);
    }
  };

  const handleClearInbox = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await clearInbox();
      if (res.ok && res.data) {
        setPlan(null);
        setLatestPatchId(null);
        setMessage(`已清空收件箱（删除 ${res.data.cleared} 个文件）`);
        await refresh(false);
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleImportDownload = async (filename: string) => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await importDownload(filename);
      if (res.ok && res.data) {
        setMessage(`已导入：${res.data.display_name}（分类 ${res.data.classification}）`);
        await refresh(false);
        if (res.data.kind === "patch" && res.data.supported) {
          setLatestPatchId(res.data.id);
        }
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleRollback = async (appid: number, purge: boolean) => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await rollbackGame(appid, purge);
      if (res.ok && res.data) {
        setMessage(
          `已回滚 AppID ${appid}` + (res.data.backup_purged ? "（已清理原版备份）" : "（保留备份）")
        );
        await refresh(false);
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleRecover = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await recoverAll(null);
      if (res.ok && res.data) {
        setMessage(`已恢复 ${res.data.recovered.length} 个未完成事务`);
        await refresh(false);
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateSettings = async (patch: Partial<PluginSettings>) => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await updateSettings(patch);
      if (res.ok && res.data) {
        setOverview((prev) => (prev ? { ...prev, settings: res.data! } : prev));
        setMessage("设置已保存");
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const latestPatchItem = latestPatchId
    ? overview?.inbox.find((i) => i.id === latestPatchId) ?? null
    : null;

  return (
    <div>
      {message && (
        <PanelSection title="提示">
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#fdd663", wordBreak: "break-word" }}>{message}</div>
          </PanelSectionRow>
        </PanelSection>
      )}
      {!plan && latestPatchItem && (
        <PanelSection title="已收到新补丁">
          <PanelSectionRow>
            <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "6px" }}>
              <div style={{ fontSize: "12px", color: "#6dd58c", wordBreak: "break-all" }}>
                {latestPatchItem.display_name}
              </div>
              <ButtonItem
                layout="below"
                disabled={busy}
                onClick={() =>
                  handlePreview(
                    latestPatchItem.id,
                    latestPatchItem.matched_recipes?.[0]?.id ?? null
                  )
                }
              >
                立即预览安装计划
              </ButtonItem>
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}
      {plan ? (
        <PreviewModal
          plan={plan.data}
          busy={busy}
          onConfirm={handleConfirm}
          onCancel={() => setPlan(null)}
        />
      ) : (
        <>
          <UploadPanel onUploaded={() => void refresh(true)} onError={setMessage} />
          <InboxPanel
            items={overview?.inbox ?? []}
            downloads={downloads}
            busy={busy}
            onPreview={handlePreview}
            onDelete={handleDeleteInbox}
            onRefreshDownloads={() => void refreshDownloads()}
            onImportDownload={handleImportDownload}
          />
          <GamesPanel
            games={overview?.games ?? []}
            pendingCount={overview?.pending_transactions.length ?? 0}
            busy={busy}
            onRollback={handleRollback}
            onRecoverAll={handleRecover}
          />
          {overview?.settings && (
            <SettingsPanel
              settings={overview.settings}
              busy={busy}
              inboxCount={overview.inbox.length}
              onUpdate={handleUpdateSettings}
              onClearInbox={handleClearInbox}
            />
          )}
        </>
      )}
    </div>
  );
};

export default definePlugin(() => ({
  name: "DeckBabel",
  title: <div className={staticClasses.Title}>DeckBabel</div>,
  content: <Content />,
  icon: <FaLanguage />,
  onDismount() {
    void stopLanUpload();
  },
}));
