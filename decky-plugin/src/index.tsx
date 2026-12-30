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
  purgeGameBackup,
  recoverAll,
  rollbackGame,
  stopLanUpload,
  updateSettings,
} from "./api";
import { BackupsPanel } from "./components/BackupsPanel";
import { GamesPanel } from "./components/GamesPanel";
import { InboxPanel } from "./components/InboxPanel";
import { PreviewModal } from "./components/PreviewModal";
import { SettingsPanel } from "./components/SettingsPanel";
import { UploadPanel } from "./components/UploadPanel";

const formatRpcError = (code: string, message: string): string => {
  if (code === "PRECONDITION_FAILED" && message.includes("game/fonts/cn.ttf")) {
    return "缺少中文字体 game/fonts/cn.ttf，请先安装对应的汉化主包后再叠装 FixPack！";
  }
  if (code === "PRECONDITION_FAILED") {
    return `前置条件未满足：${message}`;
  }
  if (code === "ALREADY_MANAGED") {
    return "该补丁已经安装过啦，如需重装请先回滚。";
  }
  if (code === "LAYER_CONFLICT") {
    return `与已安装补丁存在文件冲突，无法叠装：${message}`;
  }
  if (code === "GAME_RUNNING") {
    return "检测到游戏正在运行，请先退出游戏后再操作。";
  }
  if (code === "GAME_RUNNING_CHECK_UNAVAILABLE") {
    return "无法确认游戏是否已关闭，已暂停写入以保护存档与文件。";
  }
  if (code === "ORIGINAL_HASH_MISMATCH") {
    return `原版文件版本/哈希不匹配，已安全拦截：${message}`;
  }
  if (code === "BACKUP_IN_USE") {
    return "该游戏目前仍打着补丁，不能删除原版备份！请先回滚原版后再删除备份。";
  }
  if (code === "BACKUP_PURGE_REFUSED") {
    return `备份目录校验未通过，已安全拒绝删除：${message}`;
  }
  if (code === "BACKUP_MISSING") {
    return "原版备份已缺失，无法自动还原，请在 Steam 中「验证游戏文件的完整性」。";
  }
  if (code === "BACKUP_CORRUPT") {
    return "原版备份校验失败（文件可能损坏），已安全拦截，请在 Steam 中「验证游戏文件的完整性」。";
  }
  if (code === "NEEDS_RECOVERY") {
    return "该游戏存在未完成事务，请先点击「幂等恢复未完成事务」。";
  }
  return `${code}: ${message}`;
};

const Content = () => {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [downloads, setDownloads] = useState<DownloadEntry[]>([]);
  const [plan, setPlan] = useState<{ inboxId: string; recipeId: string | null; data: ApplyPlan } | null>(null);
  const [latestPatchId, setLatestPatchId] = useState<string | null>(null);
  const [itemErrors, setItemErrors] = useState<Record<string, string>>({});
  const [gameErrors, setGameErrors] = useState<Record<number, string>>({});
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
    setItemErrors((prev) => {
      const next = { ...prev };
      delete next[inboxId];
      return next;
    });
    try {
      const res = await previewApply(inboxId, recipeId);
      if (res.ok && res.data) {
        setPlan({ inboxId, recipeId, data: res.data });
      } else if (res.error) {
        const friendly = formatRpcError(res.error.code, res.error.message);
        setItemErrors((prev) => ({ ...prev, [inboxId]: friendly }));
        setMessage(friendly);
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
    setGameErrors((prev) => {
      const next = { ...prev };
      delete next[appid];
      return next;
    });
    try {
      const res = await rollbackGame(appid, purge);
      if (res.ok && res.data) {
        setMessage(
          `已回滚 AppID ${appid}` + (res.data.backup_purged ? "（已清理原版备份）" : "（保留备份）")
        );
        await refresh(false);
      } else if (res.error) {
        const friendly = formatRpcError(res.error.code, res.error.message);
        setGameErrors((prev) => ({ ...prev, [appid]: friendly }));
        setMessage(friendly);
      }
    } finally {
      setBusy(false);
    }
  };

  const handlePurgeBackup = async (appid: number) => {
    setBusy(true);
    setMessage(null);
    setGameErrors((prev) => {
      const next = { ...prev };
      delete next[appid];
      return next;
    });
    try {
      const res = await purgeGameBackup(appid);
      if (res.ok && res.data) {
        const mb = (res.data.freed_bytes / (1024 * 1024)).toFixed(res.data.freed_bytes >= 10 * 1024 * 1024 ? 1 : 2);
        setMessage(`已删除 AppID ${appid} 的原版备份（清理 ${res.data.removed_files} 个文件，释放 ${mb} MiB）`);
        await refresh(false);
      } else if (res.error) {
        const friendly = formatRpcError(res.error.code, res.error.message);
        setGameErrors((prev) => ({ ...prev, [appid]: friendly }));
        setMessage(friendly);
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
            itemErrors={itemErrors}
            onPreview={handlePreview}
            onDelete={handleDeleteInbox}
            onRefreshDownloads={() => void refreshDownloads()}
            onImportDownload={handleImportDownload}
          />
          <GamesPanel
            games={overview?.games ?? []}
            pendingCount={overview?.pending_transactions.length ?? 0}
            busy={busy}
            gameErrors={gameErrors}
            onRollback={handleRollback}
            onRecoverAll={handleRecover}
          />
          <BackupsPanel
            games={overview?.games ?? []}
            busy={busy}
            gameErrors={gameErrors}
            onPurgeBackup={handlePurgeBackup}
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
