import { callable } from "@decky/api";

export interface RpcError {
  code: string;
  message: string;
}

export interface RpcEnvelope<T> {
  ok: boolean;
  data?: T;
  error?: RpcError;
}

export interface LanInterface {
  name: string;
  ip: string;
  prefixlen: number | null;
  is_private: boolean;
  warning: string | null;
}

export interface UploadSession {
  session_id: string;
  url: string;
  short_url: string;
  pin: string;
  qr_data_uri: string;
  ip: string;
  interface_name: string;
  port: number;
  port_fallback?: boolean;
  ttl_sec: number;
  single_use: boolean;
  expect_manifest: boolean;
  warning: string | null;
  expires_at: number;
  shared_wifi_warning: boolean;
}

export interface UploadStatus {
  active: boolean;
  session_id?: string;
  ip?: string;
  interface_name?: string;
  port?: number;
  remaining_sec?: number;
  single_use?: boolean;
  expect_manifest?: boolean;
  patch_received?: boolean;
  manifest_received?: boolean;
  active_upload?: boolean;
  received_count?: number;
  closed_reason: string | null;
  warning?: string | null;
}

export interface RecipeSummary {
  id: string;
  name: string;
  version: string;
  appid: number;
  category: string;
  platforms: string[];
  target_builds: string[];
  manifest_sha256: string;
  source_kind: string;
  action_count: number;
  precondition_count: number;
}

export interface InboxItem {
  id: string;
  session_id: string;
  kind: "patch" | "manifest";
  display_name: string;
  size: number;
  sha256: string;
  received_at: string;
  exists?: boolean;
  inspect?: {
    ok: boolean;
    classification: string;
    supported: boolean;
    reason?: string;
    detected_traits?: string[];
    error?: RpcError;
  } | null;
  manifest?: {
    id: string;
    name: string;
    version: string;
    appid: number;
    manifest_sha256: string;
    action_count: number;
  } | null;
  matched_recipes?: RecipeSummary[];
}

export interface PlanAction {
  index: number;
  op: string;
  mode: string;
  target: string;
  source: string | null;
  original_sha256: string | null;
  new_sha256: string | null;
  cache_of_source: boolean;
}

export interface ApplyPlan {
  ok: boolean;
  dry_run: boolean;
  appid: number;
  game_name: string;
  game_dir: string;
  game_buildid: string | null;
  patch: { id: string; name: string; version: string; manifest_sha256: string };
  recipe_source: string;
  backup_root: string;
  game_running_check: "running" | "not_running" | "unavailable";
  stack_on_patch?: string | null;
  actions: PlanAction[];
  warnings: string[];
  space: { target_bytes: number; backup_bytes: number };
  confirm_token: string;
  confirm_expires_in_sec: number;
}

export interface GameLayerSummary {
  patch_id: string;
  patch_name: string;
  patch_version: string;
  tx_id: string;
}

export interface GameEntry {
  appid: number;
  name: string;
  status: string;
  patch_id?: string;
  patch_version?: string;
  game_dir?: string;
  original_buildid?: string;
  current_buildid?: string | null;
  modified_targets?: string[];
  layer_count?: number;
  layers?: GameLayerSummary[];
  backup_exists?: boolean;
  backup_bytes?: number;
  backup_file_count?: number;
  backup_purged?: boolean;
  backup_root?: string | null;
  backup_tx_dir?: string | null;
  recipe_available?: RecipeSummary;
}

export interface PluginSettings {
  backup_mode: "steam_library" | "state_dir";
  max_upload_mb: number;
  upload_ttl_sec: number;
  single_use: boolean;
  preferred_port: number;
}

export interface DownloadEntry {
  name: string;
  kind: "patch" | "manifest";
  size: number;
  mtime: number;
}

export interface ImportDownloadResult {
  id: string;
  kind: "patch" | "manifest";
  display_name: string;
  size: number;
  sha256: string;
  classification: string;
  supported: boolean;
}

export interface OverviewData {
  version: string;
  busy_op: string | null;
  settings: PluginSettings;
  upload: UploadStatus;
  games: GameEntry[];
  inbox: InboxItem[];
  pending_transactions: Array<{ tx_id: string; appid: number }>;
  recipes_count: number;
}

// `@decky/api` v4 `callable` passes arguments positionally to `main.py` Plugin methods.
export const getOverview = callable<[], RpcEnvelope<OverviewData>>("get_overview");
export const listLanInterfaces = callable<[], RpcEnvelope<LanInterface[]>>("list_lan_interfaces");
export const startLanUpload = callable<
  [ip: string, ttl_sec: number | null, single_use: boolean | null, expect_manifest: boolean],
  RpcEnvelope<UploadSession>
>("start_lan_upload");
export const stopLanUpload = callable<[], RpcEnvelope<UploadStatus>>("stop_lan_upload");
export const getUploadStatus = callable<[], RpcEnvelope<UploadStatus>>("get_upload_status");
export const listInbox = callable<[], RpcEnvelope<InboxItem[]>>("list_inbox");
export const deleteInboxItem = callable<[item_id: string], RpcEnvelope<{ deleted: string }>>("delete_inbox_item");
export const clearInbox = callable<[], RpcEnvelope<{ cleared: number }>>("clear_inbox");
export const listDownloads = callable<[], RpcEnvelope<DownloadEntry[]>>("list_downloads");
export const importDownload = callable<[filename: string], RpcEnvelope<ImportDownloadResult>>("import_download");
export const previewApply = callable<
  [inbox_id: string, recipe_id: string | null],
  RpcEnvelope<ApplyPlan>
>("preview_apply");
export const confirmApply = callable<
  [inbox_id: string, recipe_id: string | null, confirm_token: string],
  RpcEnvelope<{ status: string; tx_id: string; appid: number }>
>("confirm_apply");
export const rollbackGame = callable<
  [appid: number, purge_backup: boolean],
  RpcEnvelope<{ status: string; appid: number; tx_id: string; backup_purged?: boolean }>
>("rollback_game");
export const purgeGameBackup = callable<
  [appid: number],
  RpcEnvelope<{ appid: number; status: string; backup_purged: boolean; freed_bytes: number; removed_files: number }>
>("purge_game_backup");
export const recoverAll = callable<
  [appid: number | null],
  RpcEnvelope<{ recovered: Array<{ appid: number; tx_id: string; status: string }> }>
>("recover_all");
export const updateSettings = callable<
  [patch: Partial<PluginSettings>],
  RpcEnvelope<PluginSettings>
>("update_settings");
