import { useEffect, useState } from "react";
import { definePlugin } from "@decky/api";
import { PanelSection, PanelSectionRow, staticClasses } from "@decky/ui";
import { FaLanguage } from "react-icons/fa";
import {
  ApplyPlan,
  OverviewData,
  confirmApply,
  deleteInboxItem,
  getOverview,
  previewApply,
  recoverAll,
  rollbackGame,
  stopLanUpload,
} from "./api";
import { GamesPanel } from "./components/GamesPanel";
import { InboxPanel } from "./components/InboxPanel";
import { PreviewModal } from "./components/PreviewModal";
import { UploadPanel } from "./components/UploadPanel";

const Content = () => {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [plan, setPlan] = useState<{ inboxId: string; recipeId: string | null; data: ApplyPlan } | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = async () => {
    const res = await getOverview();
    if (res.ok && res.data) {
      setOverview(res.data);
    } else if (res.error) {
      setMessage(`${res.error.code}: ${res.error.message}`);
    }
  };

  useEffect(() => {
    void refresh();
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
        await refresh();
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
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleRollback = async (appid: number, purge: boolean) => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await rollbackGame(appid, purge);
      if (res.ok) {
        setMessage(`已回滚 AppID ${appid}`);
        await refresh();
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
        await refresh();
      } else if (res.error) {
        setMessage(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {message && (
        <PanelSection title="提示">
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#fdd663", wordBreak: "break-word" }}>{message}</div>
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
          <UploadPanel onUploaded={refresh} onError={setMessage} />
          <InboxPanel
            items={overview?.inbox ?? []}
            onPreview={handlePreview}
            onDelete={handleDeleteInbox}
          />
          <GamesPanel
            games={overview?.games ?? []}
            pendingCount={overview?.pending_transactions.length ?? 0}
            busy={busy}
            onRollback={handleRollback}
            onRecoverAll={handleRecover}
          />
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
