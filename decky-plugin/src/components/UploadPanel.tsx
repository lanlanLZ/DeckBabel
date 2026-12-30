import { useEffect, useState } from "react";
import {
  ButtonItem,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  ToggleField,
} from "@decky/ui";
import {
  LanInterface,
  UploadSession,
  UploadStatus,
  getUploadStatus,
  listLanInterfaces,
  startLanUpload,
  stopLanUpload,
} from "../api";

interface Props {
  onUploaded: () => void;
  onError: (msg: string) => void;
}

export const UploadPanel = ({ onUploaded, onError }: Props) => {
  const [ifaces, setIfaces] = useState<LanInterface[]>([]);
  const [selectedIp, setSelectedIp] = useState<string>("");
  const [expectManifest, setExpectManifest] = useState<boolean>(false);
  const [session, setSession] = useState<UploadSession | null>(null);
  const [status, setStatus] = useState<UploadStatus | null>(null);
  const [busy, setBusy] = useState<boolean>(false);

  const loadIfaces = async () => {
    const res = await listLanInterfaces();
    if (res.ok && res.data) {
      setIfaces(res.data);
      if (res.data.length > 0 && !res.data.some((x) => x.ip === selectedIp)) {
        setSelectedIp(res.data[0].ip);
      }
    } else if (res.error) {
      onError(`${res.error.code}: ${res.error.message}`);
    }
  };

  useEffect(() => {
    void loadIfaces();
  }, []);

  useEffect(() => {
    if (!status?.active) return;
    const timer = window.setInterval(async () => {
      const res = await getUploadStatus();
      if (res.ok && res.data) {
        const prevCount = status.received_count ?? 0;
        setStatus(res.data);
        if ((res.data.received_count ?? 0) > prevCount) {
          onUploaded();
        }
        if (!res.data.active) {
          setSession(null);
          onUploaded();
        }
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [status?.active, status?.received_count]);

  const handleStart = async () => {
    if (!selectedIp) {
      onError("未找到可用的局域网 IPv4 网卡（已过滤代理虚拟接口）。");
      return;
    }
    setBusy(true);
    try {
      const res = await startLanUpload(selectedIp, null, true, expectManifest);
      if (res.ok && res.data) {
        setSession(res.data);
        setStatus({
          active: true,
          session_id: res.data.session_id,
          ip: res.data.ip,
          interface_name: res.data.interface_name,
          port: res.data.port,
          remaining_sec: res.data.ttl_sec,
          received_count: 0,
          closed_reason: null,
          warning: res.data.warning,
        });
      } else if (res.error) {
        onError(`${res.error.code}: ${res.error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    try {
      const res = await stopLanUpload();
      if (res.ok && res.data) {
        setStatus(res.data);
        setSession(null);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <PanelSection title="局域网扫码传包">
      <PanelSectionRow>
        <div style={{ fontSize: "12px", color: "#b8bcbf", lineHeight: 1.4 }}>
          仅在受信任的私人 Wi-Fi 使用。上传文件仅进入待检收件箱，不会自动安装。
        </div>
      </PanelSectionRow>

      {!status?.active ? (
        <>
          <PanelSectionRow>
            <DropdownItem
              label="监听网卡"
              rgOptions={ifaces.map((i) => ({
                data: i.ip,
                label: `${i.name} (${i.ip}${i.warning ? " · ⚠" : ""})`,
              }))}
              selectedOption={selectedIp}
              onChange={(opt) => setSelectedIp(String(opt.data))}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ToggleField
              label="同时接收外部配方 (.sd-patch.json)"
              checked={expectManifest}
              onChange={setExpectManifest}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy || ifaces.length === 0} onClick={handleStart}>
              开启临时上传
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={loadIfaces}>
              刷新网卡列表
            </ButtonItem>
          </PanelSectionRow>
          {status?.closed_reason && (
            <PanelSectionRow>
              <div style={{ fontSize: "12px", color: "#9aa0a6" }}>
                上次会话已关闭：{status.closed_reason}
              </div>
            </PanelSectionRow>
          )}
        </>
      ) : (
        <>
          {session?.qr_data_uri && (
            <PanelSectionRow>
              <div style={{ display: "flex", flexDirection: "column", alignItems: "center", width: "100%", gap: "8px" }}>
                <img
                  src={session.qr_data_uri}
                  alt="LAN Upload QR"
                  style={{ width: "184px", height: "184px", borderRadius: "6px", background: "#fff" }}
                />
                <div style={{ fontSize: "11px", color: "#cfd3d7", wordBreak: "break-all", textAlign: "center" }}>
                  手机扫码 · 剩余 {status.remaining_sec ?? 0}s
                </div>
                {session.port_fallback && (
                  <div style={{ fontSize: "11px", color: "#fdd663", textAlign: "center" }}>
                    固定端口被占用，已自动切换为 {session.port}
                  </div>
                )}
                <div
                  style={{
                    width: "100%",
                    boxSizing: "border-box",
                    padding: "8px 10px",
                    borderRadius: "6px",
                    background: "rgba(255,255,255,0.06)",
                    textAlign: "center",
                    lineHeight: 1.4,
                  }}
                >
                  <div style={{ fontSize: "11px", color: "#9aa0a6" }}>电脑浏览器直传</div>
                  <div style={{ fontSize: "12px", color: "#e8eaed", wordBreak: "break-all" }}>
                    {session.short_url}
                  </div>
                  <div
                    style={{
                      marginTop: "2px",
                      fontSize: "18px",
                      fontWeight: 700,
                      letterSpacing: "3px",
                      fontFamily: "monospace",
                      color: "#8ab4f8",
                    }}
                  >
                    {session.pin}
                  </div>
                </div>
              </div>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#8ab4f8" }}>
              已接收文件：{status.received_count ?? 0} 个
              {status.active_upload ? "（传输中…）" : ""}
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={handleStop}>
              立即关闭上传
            </ButtonItem>
          </PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
};
