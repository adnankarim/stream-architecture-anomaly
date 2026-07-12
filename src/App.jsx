"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const DEFAULT_APP_CONFIG = {
  detector: "unknown",
  streamUrl: "/stream.mjpg",
  hlsUrl: "/hls/stream.m3u8",
  hlsHealthUrl: "/hls/health",
  eventsUrl: "/api/events",
  eventsStreamUrl: "/api/events/stream",
  healthUrl: "/api/health",
  devicesHealthUrl: "/api/devices/health",
  telemetryUrl: "/api/devices/edge-cam-001/telemetry",
  deviceConfigUrl: "/api/devices/edge-cam-001/config",
  metricsUrl: "/api/metrics",
  timeUrl: "/api/time",
  wsEventsUrl: ""
};

const DEFAULT_API_STATE = {
  events: "waiting",
  health: "waiting",
  devices: "waiting",
  telemetry: "waiting",
  config: "waiting",
  metrics: "waiting",
  hls: "waiting",
  time: "waiting",
  sse: "waiting"
};

const DEFAULT_FILTERS = {
  query: "",
  cls: "all",
  status: "all",
  type: "all",
  minConfidence: 0,
  rowsPerPage: 25
};

const DEFAULT_CONFIG_FORM = {
  enabled: true,
  confidence_threshold: 0.45,
  nms_threshold: 0.45,
  infer_every_n: 6,
  stream_fps: 10,
  event_cooldown_seconds: 5,
  detect_classes: ["car", "truck"]
};

const VIEW_COPY = {
  live: ["Factory Vision Monitoring", "Live stream, detections, FPS, device status"],
  events: ["Factory Vision Monitoring / Events", "Latest alarms, snapshots, confidence, filters"],
  devices: ["Factory Vision Monitoring / Devices", "Device heartbeat, telemetry, disk, pending events"],
  health: ["Factory Vision Monitoring / System Health", "Heartbeat, telemetry, API status, and sync state"],
  analytics: ["Factory Vision Monitoring / Analytics", "Detection trends from current event and telemetry APIs"],
  settings: ["Factory Vision Monitoring / Settings", "Device configuration and retained MQTT updates"]
};

const ALLOWED_CLASSES = new Set(["car", "truck"]);
const CLASS_COLORS = {
  car: "var(--blue)",
  truck: "var(--yellow)"
};

function display(value) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  return String(value);
}

function finiteNumber(value) {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

function formatDecimal(value, digits = 1) {
  const numeric = finiteNumber(value);
  return numeric === null ? "--" : numeric.toFixed(digits);
}

function formatConfidence(value) {
  const numeric = finiteNumber(value);
  return numeric === null ? "--" : `${Math.round(numeric * 100)}%`;
}

function formatRawConfidence(value) {
  const numeric = finiteNumber(value);
  return numeric === null ? "--" : numeric.toFixed(2);
}

function formatTemp(value) {
  const numeric = finiteNumber(value);
  return numeric === null ? "--" : `${numeric.toFixed(1)} C`;
}

function formatGb(value) {
  const numeric = finiteNumber(value);
  return numeric === null ? "--" : `${numeric.toFixed(2)} GB`;
}

function parseDate(value) {
  if (!value) {
    return null;
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function utcDate(value) {
  const date = parseDate(value);
  if (!date) {
    return "--";
  }
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "UTC",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).format(date);
}

function utcTime(value) {
  const date = parseDate(value);
  if (!date) {
    return "--";
  }
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  }).format(date);
}

function utcDateTime(value) {
  const date = parseDate(value);
  return date ? `${utcDate(date)} ${utcTime(date)} UTC` : "--";
}

function relativeTime(value) {
  const date = parseDate(value);
  if (!date) {
    return "--";
  }
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < -5) {
    return "clock ahead";
  }
  if (seconds < 60) {
    return `${Math.max(0, seconds)}s ago`;
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes}m ago`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours}h ago`;
  }
  return `${Math.floor(hours / 24)}d ago`;
}

function normalizeImageUrl(value) {
  if (!value) {
    return null;
  }
  try {
    const url = new URL(value, window.location.origin);
    if (url.pathname.startsWith("/snapshots/")) {
      return `${url.pathname}${url.search}`;
    }
  } catch {
    return null;
  }
  return String(value);
}

function normalizeClass(value) {
  const cls = String(value || "").trim().toLowerCase();
  return ALLOWED_CLASSES.has(cls) ? cls : "";
}

function normalizeStatus(value) {
  return String(value || "unknown").trim().toLowerCase();
}

function toneFor(value) {
  const status = normalizeStatus(value);
  if (["online", "synced", "connected", "healthy", "retained", "open"].includes(status)) {
    return "online";
  }
  if (["medium", "pending", "starting", "waiting", "unknown", "restarting", "local"].includes(status)) {
    return "pending";
  }
  if (["high", "failed", "offline", "error", "unavailable", "source_error", "disabled"].includes(status)) {
    return "offline";
  }
  if (["fallback", "degraded", "stale"].includes(status)) {
    return "fallback";
  }
  return status.replace(/[^a-z0-9_-]/g, "") || "pending";
}

function classColor(cls) {
  return CLASS_COLORS[cls] || "var(--muted)";
}

function formatClasses(classes) {
  if (!Array.isArray(classes) || classes.length === 0) {
    return "--";
  }
  return classes.map((item) => String(item).toLowerCase()).filter(Boolean).join(", ");
}

function eventSeverity(event) {
  if (event.severity) {
    return normalizeStatus(event.severity);
  }
  const confidence = finiteNumber(event.confidence);
  if (confidence === null) {
    return "unknown";
  }
  return confidence >= 0.92 ? "high" : "medium";
}

function normalizeEvent(event) {
  const cls = normalizeClass(event.cls || event.class || event.detected_class);
  if (!cls) {
    return null;
  }
  const timestamp = event.timestamp || event.event_ts || event.time_utc || null;
  const confidence = finiteNumber(event.confidence);
  return {
    id: String(event.event_id || event.id || "").trim(),
    device: String(event.device_id || event.device || "").trim(),
    cls,
    confidence,
    severity: eventSeverity({ cls, confidence, severity: event.severity }),
    status: normalizeStatus(event.status || "unknown"),
    timestamp,
    time: event.time || utcTime(timestamp),
    type: String(event.event_type || event.type || "").trim(),
    image: normalizeImageUrl(event.image || event.image_url || event.snapshot_url),
    bbox: Array.isArray(event.bbox) ? event.bbox : [],
    modelVersion: event.model_version || event.model || ""
  };
}

function normalizeDeviceHealth(device) {
  const heartbeat = device.last_heartbeat || device.timestamp || device.clock_utc || null;
  return {
    id: String(device.device_id || "").trim(),
    siteId: device.site_id || "",
    lineId: device.line_id || "",
    status: normalizeStatus(device.status || "unknown"),
    seen: utcDateTime(heartbeat),
    age: relativeTime(heartbeat),
    heartbeat,
    fps: finiteNumber(device.fps),
    detections: finiteNumber(device.detections),
    cpu: device.cpu_temp,
    gpu: device.gpu_temp,
    disk: device.disk_free_gb,
    pending: finiteNumber(device.unsynced_events) || 0,
    model: device.model || "",
    backend: device.backend || "",
    mqtt: device.mqtt_status || "",
    classes: Array.isArray(device.detect_classes) ? device.detect_classes : [],
    source: device.source || "",
    threshold: device.threshold,
    timeSync: device.time_sync_status || "",
    config: device.config || null,
    dataAvailable: device.data_available !== false
  };
}

function normalizeTelemetry(sample) {
  return {
    deviceId: sample.device_id || "",
    timestamp: sample.timestamp || sample.telemetry_ts || null,
    fps: finiteNumber(sample.fps),
    detections: finiteNumber(sample.detections),
    disk: sample.disk_free_gb,
    pending: finiteNumber(sample.unsynced_events) || 0,
    mqtt: sample.mqtt_status || "",
    queueDepth: finiteNumber(sample.sync_queue_depth) || 0,
    streamFps: finiteNumber(sample.stream_fps),
    inferEvery: finiteNumber(sample.infer_every_n),
    confidence: finiteNumber(sample.confidence_threshold),
    classes: Array.isArray(sample.detect_classes) ? sample.detect_classes : [],
    timeSync: sample.time_sync_status || ""
  };
}

function countBy(items, getter) {
  return items.reduce((acc, item) => {
    const key = getter(item);
    if (key) {
      acc[key] = (acc[key] || 0) + 1;
    }
    return acc;
  }, {});
}

function deviceUrl(template, deviceId) {
  if (!template || !deviceId) {
    return "";
  }
  return template.replace(/\/devices\/[^/]+\//, `/devices/${encodeURIComponent(deviceId)}/`);
}

function withLimit(url, limit) {
  if (!url) {
    return "";
  }
  return `${url}${url.includes("?") ? "&" : "?"}limit=${limit}`;
}

function configToForm(config) {
  const merged = { ...DEFAULT_CONFIG_FORM, ...(config || {}) };
  const classes = Array.isArray(merged.detect_classes)
    ? merged.detect_classes.map((item) => String(item).toLowerCase()).filter((item) => ALLOWED_CLASSES.has(item))
    : DEFAULT_CONFIG_FORM.detect_classes;
  return { ...merged, detect_classes: classes.length ? classes : DEFAULT_CONFIG_FORM.detect_classes };
}

function StatusPill({ text, tone }) {
  return <span className={`pill ${toneFor(tone || text)}`}>{display(text)}</span>;
}

function EmptyState({ children }) {
  return <div className="empty-state">{children}</div>;
}

function ClassDot({ cls }) {
  return <span className="class-dot" style={{ background: classColor(cls) }} />;
}

function MetricCard({ label, value, hint, tone }) {
  return (
    <article className={`metric-card ${tone || ""}`}>
      <span>{label}</span>
      <strong>{display(value)}</strong>
      <small>{display(hint)}</small>
    </article>
  );
}

function SummaryCard({ label, value, hint, tone }) {
  return (
    <article className={`summary-card ${tone || ""}`}>
      <span>{label}</span>
      <strong>{display(value)}</strong>
      <small>{display(hint)}</small>
    </article>
  );
}

function InfoTable({ rows }) {
  return (
    <div className="info-table">
      {rows.map((row) => (
        <div key={row.label}>
          <span>{row.label}</span>
          <strong>{row.value === "" || row.value === null || row.value === undefined ? "--" : row.value}</strong>
        </div>
      ))}
    </div>
  );
}

function BarChart({ rows, emptyMessage, valueFormatter = (value) => value }) {
  if (!rows.length) {
    return <EmptyState>{emptyMessage}</EmptyState>;
  }
  const max = Math.max(...rows.map((row) => row.value), 1);
  return rows.map((row) => (
    <div className="bar-row" key={row.label}>
      <span>{row.label}</span>
      <div className="bar-track">
        <span style={{ width: `${(row.value / max) * 100}%` }} />
      </div>
      <strong>{valueFormatter(row.value)}</strong>
    </div>
  ));
}

function App() {
  const [activeView, setActiveView] = useState("live");
  const [clock, setClock] = useState(new Date());
  const [appConfig, setAppConfig] = useState(DEFAULT_APP_CONFIG);
  const [configLoaded, setConfigLoaded] = useState(false);
  const [apiState, setApiState] = useState(DEFAULT_API_STATE);
  const [events, setEvents] = useState([]);
  const [devices, setDevices] = useState([]);
  const [telemetry, setTelemetry] = useState([]);
  const [liveHealth, setLiveHealth] = useState(null);
  const [hlsHealth, setHlsHealth] = useState(null);
  const [timeInfo, setTimeInfo] = useState(null);
  const [cloudMetrics, setCloudMetrics] = useState(null);
  const [retainedConfig, setRetainedConfig] = useState(null);
  const [selectedDeviceId, setSelectedDeviceId] = useState("");
  const [filters, setFilters] = useState(DEFAULT_FILTERS);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [configForm, setConfigForm] = useState(DEFAULT_CONFIG_FORM);
  const [configSaveStatus, setConfigSaveStatus] = useState("Waiting for runtime config");
  const [useHls, setUseHls] = useState(false);
  const [streamPaused, setStreamPaused] = useState(false);
  const selectedDeviceRef = useRef("");
  const videoRef = useRef(null);

  const markApi = useCallback((key, status) => {
    setApiState((current) => ({ ...current, [key]: status }));
  }, []);

  const fetchJson = useCallback(async (url, key, options = {}) => {
    if (!url) {
      markApi(key, "unconfigured");
      return null;
    }
    try {
      const response = await fetch(url, { cache: "no-store", ...options });
      const text = await response.text();
      let payload = null;
      if (text) {
        try {
          payload = JSON.parse(text);
        } catch {
          payload = text;
        }
      }
      markApi(key, response.ok ? "online" : `HTTP ${response.status}`);
      return response.ok ? payload : null;
    } catch {
      markApi(key, "unavailable");
      return null;
    }
  }, [markApi]);

  useEffect(() => {
    selectedDeviceRef.current = selectedDeviceId;
  }, [selectedDeviceId]);

  useEffect(() => {
    const timer = setInterval(() => setClock(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    let active = true;
    fetchJson("/config.json", "config").then((payload) => {
      if (!active) {
        return;
      }
      if (payload && typeof payload === "object") {
        setAppConfig((current) => ({ ...current, ...payload }));
      }
      setConfigLoaded(true);
    });
    return () => {
      active = false;
    };
  }, [fetchJson]);

  const currentDeviceId = selectedDeviceId || liveHealth?.device_id || devices[0]?.id || "";
  const currentDevice = useMemo(
    () => devices.find((device) => device.id === currentDeviceId) || normalizeDeviceHealth(liveHealth || {}),
    [devices, currentDeviceId, liveHealth]
  );
  const latestTelemetry = telemetry[0] || null;

  const telemetryConfig = useMemo(() => {
    if (!latestTelemetry) {
      return null;
    }
    const config = {};
    if (latestTelemetry.confidence !== null) config.confidence_threshold = latestTelemetry.confidence;
    if (latestTelemetry.streamFps !== null) config.stream_fps = latestTelemetry.streamFps;
    if (latestTelemetry.inferEvery !== null) config.infer_every_n = latestTelemetry.inferEvery;
    if (latestTelemetry.classes.length) config.detect_classes = latestTelemetry.classes;
    return Object.keys(config).length ? config : null;
  }, [latestTelemetry]);

  const effectiveConfig = useMemo(() => {
    if (liveHealth?.config && Object.keys(liveHealth.config).length) {
      return { config: liveHealth.config, source: "edge heartbeat" };
    }
    if (telemetryConfig) {
      return { config: telemetryConfig, source: "telemetry" };
    }
    if (retainedConfig?.retained && retainedConfig.config) {
      return { config: retainedConfig.config, source: "retained MQTT config" };
    }
    return { config: null, source: "" };
  }, [liveHealth, retainedConfig, telemetryConfig]);

  const refreshTelemetryFor = useCallback(async (deviceId) => {
    const url = withLimit(deviceUrl(appConfig.telemetryUrl, deviceId), 50);
    if (!url) {
      markApi("telemetry", "waiting");
      return;
    }
    const payload = await fetchJson(url, "telemetry");
    if (Array.isArray(payload)) {
      setTelemetry(payload.map(normalizeTelemetry));
    }
  }, [appConfig.telemetryUrl, fetchJson, markApi]);

  const refreshDeviceConfigFor = useCallback(async (deviceId) => {
    const url = deviceUrl(appConfig.deviceConfigUrl, deviceId);
    if (!url) {
      markApi("config", "waiting");
      return;
    }
    const payload = await fetchJson(url, "config");
    if (payload && typeof payload === "object") {
      setRetainedConfig(payload);
    }
  }, [appConfig.deviceConfigUrl, fetchJson, markApi]);

  const pollEdge = useCallback(async () => {
    const [healthPayload, eventPayload, devicePayload, hlsPayload, timePayload, metricsPayload] = await Promise.all([
      fetchJson(appConfig.healthUrl, "health"),
      fetchJson(appConfig.eventsUrl, "events"),
      fetchJson(appConfig.devicesHealthUrl, "devices"),
      fetchJson(appConfig.hlsHealthUrl || "/hls/health", "hls"),
      fetchJson(appConfig.timeUrl, "time"),
      fetchJson(appConfig.metricsUrl, "metrics")
    ]);

    if (healthPayload && typeof healthPayload === "object") {
      setLiveHealth(healthPayload);
    }
    if (Array.isArray(eventPayload)) {
      setEvents(eventPayload.map(normalizeEvent).filter(Boolean));
    }
    let normalizedDevices = [];
    if (Array.isArray(devicePayload)) {
      normalizedDevices = devicePayload.map(normalizeDeviceHealth).filter((device) => device.id);
      setDevices(normalizedDevices);
    }
    if (hlsPayload && typeof hlsPayload === "object") {
      setHlsHealth(hlsPayload.hls || hlsPayload);
    }
    if (timePayload && typeof timePayload === "object") {
      setTimeInfo(timePayload);
    }
    if (metricsPayload && typeof metricsPayload === "object") {
      setCloudMetrics(metricsPayload);
    }

    const nextDeviceId = selectedDeviceRef.current || normalizedDevices[0]?.id || healthPayload?.device_id || "";
    if (nextDeviceId) {
      if (!selectedDeviceRef.current) {
        setSelectedDeviceId(nextDeviceId);
      }
      await Promise.all([
        refreshTelemetryFor(nextDeviceId),
        refreshDeviceConfigFor(nextDeviceId)
      ]);
    }
  }, [
    appConfig.devicesHealthUrl,
    appConfig.eventsUrl,
    appConfig.healthUrl,
    appConfig.hlsHealthUrl,
    appConfig.metricsUrl,
    appConfig.timeUrl,
    fetchJson,
    refreshDeviceConfigFor,
    refreshTelemetryFor
  ]);

  useEffect(() => {
    if (!configLoaded) {
      return undefined;
    }
    pollEdge();
    const timer = setInterval(pollEdge, 5000);
    return () => clearInterval(timer);
  }, [configLoaded, pollEdge]);

  useEffect(() => {
    if (!selectedDeviceId || !configLoaded) {
      return;
    }
    refreshTelemetryFor(selectedDeviceId);
    refreshDeviceConfigFor(selectedDeviceId);
  }, [configLoaded, refreshDeviceConfigFor, refreshTelemetryFor, selectedDeviceId]);

  useEffect(() => {
    if (!selectedDeviceId && currentDeviceId) {
      setSelectedDeviceId(currentDeviceId);
    }
  }, [currentDeviceId, selectedDeviceId]);

  useEffect(() => {
    if (!configLoaded || !appConfig.eventsStreamUrl || typeof EventSource === "undefined") {
      return undefined;
    }
    const source = new EventSource(appConfig.eventsStreamUrl);
    source.onopen = () => markApi("sse", "open");
    source.addEventListener("anomaly", (message) => {
      try {
        const normalized = normalizeEvent(JSON.parse(message.data));
        if (!normalized) {
          return;
        }
        setEvents((current) => [normalized, ...current.filter((event) => event.id !== normalized.id)].slice(0, 100));
      } catch {
        markApi("sse", "parse_error");
      }
    });
    source.onerror = () => {
      markApi("sse", "reconnecting");
    };
    return () => source.close();
  }, [appConfig.eventsStreamUrl, configLoaded, markApi]);

  useEffect(() => {
    if (!configLoaded || new URLSearchParams(window.location.search).get("video") !== "hls") {
      return;
    }
    if (videoRef.current?.canPlayType("application/vnd.apple.mpegurl")) {
      setUseHls(true);
      videoRef.current.play().catch(() => {});
    }
  }, [configLoaded]);

  useEffect(() => {
    if (!settingsDirty && effectiveConfig.config) {
      setConfigForm(configToForm(effectiveConfig.config));
      setConfigSaveStatus(`Loaded from ${effectiveConfig.source}`);
    }
    if (!effectiveConfig.config) {
      setConfigSaveStatus("Waiting for runtime config");
    }
  }, [effectiveConfig, settingsDirty]);

  const availableDeviceIds = useMemo(() => {
    const ids = [
      ...devices.map((device) => device.id),
      liveHealth?.device_id,
      currentDeviceId
    ].filter(Boolean);
    return [...new Set(ids)];
  }, [currentDeviceId, devices, liveHealth]);

  const classOptions = useMemo(() => {
    const configured = Array.isArray(liveHealth?.detect_classes)
      ? liveHealth.detect_classes.map(normalizeClass).filter(Boolean)
      : [];
    return [...new Set([...configured, ...events.map((event) => event.cls)].filter(Boolean))];
  }, [events, liveHealth]);

  const statusOptions = useMemo(() => [...new Set(events.map((event) => event.status).filter(Boolean))], [events]);
  const typeOptions = useMemo(() => [...new Set(events.map((event) => event.type).filter(Boolean))], [events]);

  const filteredEvents = useMemo(() => {
    const query = filters.query.trim().toLowerCase();
    return events.filter((event) => {
      const searchable = [event.id, event.device, event.cls, event.status, event.type].join(" ").toLowerCase();
      const matchesQuery = !query || searchable.includes(query);
      const matchesClass = filters.cls === "all" || event.cls === filters.cls;
      const matchesStatus = filters.status === "all" || event.status === filters.status;
      const matchesType = filters.type === "all" || event.type === filters.type;
      const matchesConfidence = (event.confidence || 0) >= filters.minConfidence;
      return matchesQuery && matchesClass && matchesStatus && matchesType && matchesConfidence;
    });
  }, [events, filters]);

  const visibleEvents = filteredEvents.slice(0, filters.rowsPerPage);
  const eventsByClass = useMemo(() => countBy(events, (event) => event.cls), [events]);
  const latestEvent = events[0] || null;

  const eventSummary = useMemo(() => {
    const total = events.length;
    const high = events.filter((event) => event.severity === "high").length;
    const avg = total ? events.reduce((sum, event) => sum + (event.confidence || 0), 0) / total : null;
    const unacked = events.filter((event) => event.status !== "synced").length;
    return { total, high, avg, unacked };
  }, [events]);

  const streamTime = `${utcDate(clock)} ${utcTime(clock)} UTC`;
  const health = liveHealth || {};
  const hasHealthData = health.data_available !== false && Boolean(health.last_heartbeat);
  const healthStatus = hasHealthData ? (health.status || currentDevice.status || "waiting") : "waiting";
  const systemText = ["online", "fallback"].includes(normalizeStatus(healthStatus)) ? `Edge ${healthStatus}` : (healthStatus === "waiting" ? "Waiting for health" : display(healthStatus));
  const heartbeat = health.last_heartbeat || currentDevice.heartbeat;
  const liveFps = hasHealthData ? (finiteNumber(health.fps) ?? currentDevice.fps ?? latestTelemetry?.fps) : (latestTelemetry?.fps ?? null);
  const liveDetections = hasHealthData ? (finiteNumber(health.detections) ?? currentDevice.detections ?? latestTelemetry?.detections) : (latestTelemetry?.detections ?? null);
  const livePending = hasHealthData ? (finiteNumber(health.unsynced_events) ?? currentDevice.pending) : null;
  const liveDisk = health.disk_free_gb ?? currentDevice.disk;
  const liveClasses = Array.isArray(health.detect_classes) && health.detect_classes.length ? health.detect_classes : currentDevice.classes;
  const liveThreshold = health.threshold ?? currentDevice.threshold ?? effectiveConfig.config?.confidence_threshold;
  const hlsWidth = finiteNumber(hlsHealth?.width);
  const hlsHeight = finiteNumber(hlsHealth?.height);

  const deviceCounts = useMemo(() => {
    const total = devices.length;
    const online = devices.filter((device) => device.status === "online").length;
    const offline = devices.filter((device) => ["offline", "error", "source_error"].includes(device.status)).length;
    const other = Math.max(0, total - online - offline);
    const pending = devices.reduce((sum, device) => sum + (device.pending || 0), 0);
    return { total, online, offline, other, pending };
  }, [devices]);

  const donutStyle = deviceCounts.total
    ? {
        background: `conic-gradient(var(--green) 0 ${(deviceCounts.online / deviceCounts.total) * 100}%, var(--yellow) ${(deviceCounts.online / deviceCounts.total) * 100}% ${((deviceCounts.online + deviceCounts.other) / deviceCounts.total) * 100}%, var(--red) ${((deviceCounts.online + deviceCounts.other) / deviceCounts.total) * 100}% 100%)`
      }
    : { background: "rgba(255, 255, 255, 0.08)" };

  const syncState = useMemo(() => {
    const synced = events.filter((event) => event.status === "synced").length;
    const pending = events.filter((event) => event.status !== "synced" && event.status !== "failed").length;
    const failed = events.filter((event) => event.status === "failed").length;
    const latestSynced = events.find((event) => event.status === "synced");
    return { synced, pending, failed, latestSynced };
  }, [events]);

  const analytics = useMemo(() => {
    const classes = [...new Set(events.map((event) => event.cls))];
    const minuteCounts = countBy(events, (event) => {
      const date = parseDate(event.timestamp);
      if (!date) {
        return "";
      }
      return `${String(date.getUTCHours()).padStart(2, "0")}:${String(date.getUTCMinutes()).padStart(2, "0")}`;
    });
    const confidenceRows = Object.entries(eventsByClass).map(([cls]) => {
      const clsEvents = events.filter((event) => event.cls === cls && event.confidence !== null);
      const avg = clsEvents.length ? clsEvents.reduce((sum, event) => sum + event.confidence, 0) / clsEvents.length : 0;
      return { label: cls, value: avg };
    });
    return {
      classes,
      classRows: Object.entries(eventsByClass).map(([label, value]) => ({ label, value })),
      minuteRows: Object.entries(minuteCounts).sort(([a], [b]) => a.localeCompare(b)).slice(-12).map(([label, value]) => ({ label, value })),
      confidenceRows,
      telemetryRows: telemetry.slice().reverse().slice(-12).map((sample) => ({ label: utcTime(sample.timestamp), value: sample.fps || 0 }))
    };
  }, [events, eventsByClass, telemetry]);

  function updateFilter(key, value) {
    setFilters((current) => ({ ...current, [key]: value }));
  }

  function updateConfigField(key, value) {
    setSettingsDirty(true);
    setConfigSaveStatus("Unsaved config changes");
    setConfigForm((current) => ({ ...current, [key]: value }));
  }

  function toggleConfigClass(cls, checked) {
    setSettingsDirty(true);
    setConfigSaveStatus("Unsaved config changes");
    setConfigForm((current) => {
      const classes = new Set(current.detect_classes || []);
      if (checked) {
        classes.add(cls);
      } else {
        classes.delete(cls);
      }
      return { ...current, detect_classes: [...classes].sort() };
    });
  }

  async function publishConfig(event) {
    event.preventDefault();
    const url = deviceUrl(appConfig.deviceConfigUrl, currentDeviceId);
    if (!url) {
      setConfigSaveStatus("No selected device.");
      return;
    }
    if (!configForm.detect_classes?.length) {
      setConfigSaveStatus("Select car, truck, or both.");
      return;
    }
    const payload = {
      enabled: Boolean(configForm.enabled),
      confidence_threshold: finiteNumber(configForm.confidence_threshold),
      nms_threshold: finiteNumber(configForm.nms_threshold),
      infer_every_n: finiteNumber(configForm.infer_every_n),
      stream_fps: finiteNumber(configForm.stream_fps),
      event_cooldown_seconds: finiteNumber(configForm.event_cooldown_seconds),
      detect_classes: configForm.detect_classes
    };
    setConfigSaveStatus("Publishing retained MQTT config...");
    const response = await fetchJson(url, "config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (response) {
      setRetainedConfig(response);
      setSettingsDirty(false);
      setConfigSaveStatus("Published retained config");
      await Promise.all([
        fetchJson(appConfig.healthUrl, "health").then((result) => result && setLiveHealth(result)),
        refreshDeviceConfigFor(currentDeviceId)
      ]);
    } else {
      setConfigSaveStatus("Config publish failed");
    }
  }

  function exportEvents() {
    const data = JSON.stringify(filteredEvents.length ? filteredEvents : events, null, 2);
    const blob = new Blob([data], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `factory-vision-events-${utcDate(new Date())}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function togglePlay() {
    if (useHls && videoRef.current) {
      if (videoRef.current.paused) {
        videoRef.current.play().catch(() => {});
        setStreamPaused(false);
      } else {
        videoRef.current.pause();
        setStreamPaused(true);
      }
      return;
    }
    setStreamPaused((current) => !current);
  }

  function clearFilters() {
    setFilters(DEFAULT_FILTERS);
  }

  const pageCopy = VIEW_COPY[activeView] || VIEW_COPY.live;
  const streamSrc = streamPaused ? undefined : (appConfig.streamUrl || "/stream.mjpg");
  const activeConfig = effectiveConfig.config;
  const settingsEnabled = Boolean(activeConfig && currentDeviceId);
  const configJson = JSON.stringify({
    runtime_source: effectiveConfig.source || null,
    runtime_config: activeConfig,
    retained_config: retainedConfig,
    telemetry_config: telemetryConfig
  }, null, 2);

  return (
    <div className="app-shell">
      <Sidebar activeView={activeView} onViewChange={setActiveView} systemText={systemText} systemTone={healthStatus} />
      <div className="workspace">
        <header className="topbar">
          <button className="icon-button menu-button" type="button" aria-label="Toggle navigation">
            <span />
            <span />
            <span />
          </button>
          <div>
            <h1>{pageCopy[0]}</h1>
            <p>{pageCopy[1]}</p>
          </div>
          <div className="topbar-actions">
            <div className={`edge-status ${toneFor(healthStatus)}`}><span /> {systemText}</div>
            <button className="icon-button" type="button" aria-label="Refresh data" onClick={pollEdge}>R</button>
            <div className="profile-dot">L</div>
          </div>
        </header>

        <main className="main-content">
          {activeView === "live" && (
            <LiveView
              availableDeviceIds={availableDeviceIds}
              currentDeviceId={currentDeviceId}
              setSelectedDeviceId={setSelectedDeviceId}
              streamSrc={streamSrc}
              streamTime={streamTime}
              useHls={useHls}
              hlsUrl={appConfig.hlsUrl}
              videoRef={videoRef}
              togglePlay={togglePlay}
              streamPaused={streamPaused}
              liveHealth={liveHealth}
              currentDevice={currentDevice}
              healthStatus={healthStatus}
              heartbeat={heartbeat}
              liveFps={liveFps}
              liveDetections={liveDetections}
              livePending={livePending}
              liveDisk={liveDisk}
              liveClasses={liveClasses}
              liveThreshold={liveThreshold}
              hlsHealth={hlsHealth}
              hlsWidth={hlsWidth}
              hlsHeight={hlsHeight}
              effectiveConfig={effectiveConfig}
              events={events}
              setActiveView={setActiveView}
            />
          )}

          {activeView === "events" && (
            <EventsView
              filters={filters}
              updateFilter={updateFilter}
              clearFilters={clearFilters}
              exportEvents={exportEvents}
              classOptions={classOptions}
              statusOptions={statusOptions}
              typeOptions={typeOptions}
              eventSummary={eventSummary}
              eventsByClass={eventsByClass}
              events={events}
              visibleEvents={visibleEvents}
              filteredEvents={filteredEvents}
              setActiveView={setActiveView}
            />
          )}

          {activeView === "devices" && (
            <DevicesView
              devices={devices}
              deviceCounts={deviceCounts}
              donutStyle={donutStyle}
            />
          )}

          {activeView === "health" && (
            <HealthView
              liveHealth={liveHealth}
              currentDeviceId={currentDeviceId}
              heartbeat={heartbeat}
              hlsHealth={hlsHealth}
              appConfig={appConfig}
              telemetry={telemetry}
              apiState={apiState}
              timeInfo={timeInfo}
              cloudMetrics={cloudMetrics}
              events={events}
              syncState={syncState}
              pollEdge={pollEdge}
            />
          )}

          {activeView === "analytics" && (
            <AnalyticsView
              analytics={analytics}
              latestEvent={latestEvent}
              telemetry={telemetry}
              currentDeviceId={currentDeviceId}
              hlsHealth={hlsHealth}
              latestTelemetry={latestTelemetry}
            />
          )}

          {activeView === "settings" && (
            <SettingsView
              currentDeviceId={currentDeviceId}
              retainedConfig={retainedConfig}
              activeConfig={activeConfig}
              effectiveConfig={effectiveConfig}
              configForm={configForm}
              updateConfigField={updateConfigField}
              toggleConfigClass={toggleConfigClass}
              settingsEnabled={settingsEnabled}
              publishConfig={publishConfig}
              configSaveStatus={configSaveStatus}
              configJson={configJson}
              reloadConfig={async () => {
                setSettingsDirty(false);
                await Promise.all([
                  pollEdge(),
                  currentDeviceId ? refreshDeviceConfigFor(currentDeviceId) : Promise.resolve()
                ]);
              }}
            />
          )}
        </main>
      </div>
    </div>
  );
}

function Sidebar({ activeView, onViewChange, systemText, systemTone }) {
  const nav = [
    ["live", "CAM", "Live Monitoring"],
    ["events", "EVT", "Events"],
    ["devices", "DEV", "Devices"],
    ["health", "SYS", "System Health"],
    ["analytics", "CHT", "Analytics"],
    ["settings", "CFG", "Settings"]
  ];
  return (
    <aside className="sidebar" aria-label="Primary navigation">
      <div className="brand">
        <div className="brand-mark">VG</div>
        <div>
          <strong>VisionGuard</strong>
          <span>Edge AI</span>
        </div>
      </div>
      <nav className="nav-list">
        {nav.map(([view, icon, label]) => (
          <button className={`nav-item ${activeView === view ? "active" : ""}`} type="button" key={view} onClick={() => onViewChange(view)}>
            <span className="nav-icon" aria-hidden="true">{icon}</span>
            <span>{label}</span>
          </button>
        ))}
      </nav>
      <div className="sidebar-footer">
        <div className={`system-pill ${toneFor(systemTone)}`}><span /><strong>{systemText}</strong></div>
        <div className="operator">
          <div className="avatar">L</div>
          <div>
            <strong>Local console</strong>
            <span>Runtime dashboard</span>
          </div>
        </div>
      </div>
    </aside>
  );
}

function LiveView(props) {
  const {
    availableDeviceIds,
    currentDeviceId,
    setSelectedDeviceId,
    streamSrc,
    streamTime,
    useHls,
    hlsUrl,
    videoRef,
    togglePlay,
    streamPaused,
    liveHealth,
    currentDevice,
    healthStatus,
    heartbeat,
    liveFps,
    liveDetections,
    livePending,
    liveDisk,
    liveClasses,
    liveThreshold,
    hlsHealth,
    hlsWidth,
    hlsHeight,
    events,
    setActiveView
  } = props;
  const latestSnapshots = events.filter((event) => event.image).slice(0, 4);
  const topDetections = events.slice(0, 5);
  return (
    <section className="view active" aria-labelledby="liveHeading">
      <div className="section-heading">
        <div>
          <h2 id="liveHeading">1. Live Monitoring</h2>
          <p>Real-time video stream, detections, FPS, device status</p>
        </div>
        <select className="device-select" aria-label="Camera source" value={currentDeviceId} onChange={(event) => setSelectedDeviceId(event.target.value)}>
          {availableDeviceIds.length ? availableDeviceIds.map((id) => <option value={id} key={id}>{id}</option>) : <option value="">Waiting for device heartbeat</option>}
        </select>
      </div>

      <div className="live-layout">
        <section className="panel stream-panel" aria-label="Live annotated stream">
          <div className="panel-header">
            <div>
              <h3>{currentDeviceId ? `Live Stream - ${currentDeviceId}` : "Live Stream"}</h3>
              <p>MJPEG endpoint: <code>/stream.mjpg</code> <span>{liveHealth?.backend || currentDevice.backend || "Waiting for detector"}</span></p>
            </div>
            <div className="live-tag"><span /> Live</div>
          </div>
          <div className="stream-stage">
            <img className={`stream-media ${useHls ? "hidden" : ""}`} src={streamSrc} alt="Live MJPEG stream from edge camera" />
            <video ref={videoRef} className={`stream-media ${useHls ? "" : "hidden"}`} src={hlsUrl} muted loop playsInline />
            <div className="timecode">{streamTime}</div>
            <div className="live-badge">LIVE</div>
            <div className="stream-controls">
              <button className="tool-button" type="button" onClick={togglePlay} aria-label="Pause stream">{streamPaused ? "PLAY" : "II"}</button>
              <button className="tool-button" type="button" onClick={() => { if (videoRef.current) videoRef.current.muted = !videoRef.current.muted; }} aria-label="Mute stream">VOL</button>
              <button className="tool-button" type="button" onClick={() => document.querySelector(".stream-stage")?.requestFullscreen?.()} aria-label="Full screen stream">FS</button>
            </div>
          </div>
        </section>

        <aside className="side-stack">
          <section className="panel detections-panel">
            <div className="panel-header">
              <h3>Detections (Live)</h3>
              <button className="ghost-button" type="button" onClick={() => setActiveView("events")}>View All</button>
            </div>
            <div className="detection-list">
              {topDetections.length ? topDetections.map((event, index) => (
                <div className="detection-item" key={event.id || `${event.cls}-${index}`}>
                  <span className="rank" style={{ background: classColor(event.cls) }}>{index + 1}</span>
                  <strong><ClassDot cls={event.cls} />{event.cls}</strong>
                  <span>{formatConfidence(event.confidence)} {event.time}</span>
                </div>
              )) : <EmptyState>No car or truck anomaly events returned by the events API yet.</EmptyState>}
            </div>
          </section>

          <section className="panel device-panel">
            <h3>Device Status</h3>
            <dl className="status-list">
              <div><dt>Status</dt><dd>{display(healthStatus)}</dd></div>
              <div><dt>Last Heartbeat</dt><dd>{heartbeat ? relativeTime(heartbeat) : "--"}</dd></div>
              <div><dt>MQTT</dt><dd>{display(liveHealth?.mqtt_status || currentDevice.mqtt)}</dd></div>
              <div><dt>Disk Free</dt><dd>{formatGb(liveDisk)}</dd></div>
              <div><dt>Unsynced Events</dt><dd>{livePending === null || livePending === undefined ? "--" : Math.round(livePending)}</dd></div>
              <div><dt>Time Sync</dt><dd>{display(liveHealth?.time_sync_status || currentDevice.timeSync)}</dd></div>
              <div><dt>HLS</dt><dd>{display(hlsHealth?.status)}</dd></div>
            </dl>
          </section>
        </aside>
      </div>

      <div className="metric-grid">
        <MetricCard label="FPS" value={formatDecimal(liveFps, 1)} hint={liveFps === null || liveFps === undefined ? "Waiting for telemetry" : "Health payload"} />
        <MetricCard label="Inference Time" value="--" hint={liveHealth?.backend || currentDevice.backend || "Not reported yet"} />
        <MetricCard label="Detections" value={liveDetections === null || liveDetections === undefined ? "--" : Math.round(liveDetections)} hint="Current health payload" />
        <MetricCard label="Resolution" value={hlsWidth && hlsHeight ? `${hlsWidth} x ${hlsHeight}` : "--"} hint={hlsHealth?.status ? `HLS ${hlsHealth.status}` : "HLS health"} />
        <MetricCard label="Pending Events" value={livePending === null || livePending === undefined ? "--" : Math.round(livePending)} hint="Edge sync queue" tone="warning" />
      </div>

      <div className="lower-grid">
        <section className="panel">
          <div className="panel-header">
            <h3>Current Device Status</h3>
            <span className="microcopy">MQTT carries metadata only</span>
          </div>
          <InfoTable rows={[
            { label: "Device ID", value: currentDeviceId },
            { label: "Site / Line", value: [liveHealth?.site_id || currentDevice.siteId, liveHealth?.line_id || currentDevice.lineId].filter(Boolean).join(" / ") },
            { label: "MQTT Connection", value: liveHealth?.mqtt_status || currentDevice.mqtt },
            { label: "Model Version", value: liveHealth?.model || currentDevice.model },
            { label: "Camera Source", value: liveHealth?.source || currentDevice.source },
            { label: "Threshold", value: formatRawConfidence(liveThreshold) },
            { label: "Classes", value: formatClasses(liveClasses) },
            { label: "Last Heartbeat", value: heartbeat ? utcDateTime(heartbeat) : "--" },
            { label: "Event Path", value: "MQTT - JetStream - DB" },
            { label: "Video Path", value: useHls ? "HLS stream" : "MJPEG stream" }
          ]} />
        </section>

        <section className="panel">
          <div className="panel-header">
            <h3>Recent Event Snapshots</h3>
            <button className="ghost-button" type="button" onClick={() => setActiveView("events")}>View All</button>
          </div>
          <SnapshotRow snapshots={latestSnapshots} limit={4} />
        </section>
      </div>
    </section>
  );
}

function SnapshotRow({ snapshots, wide = false }) {
  return (
    <div className={`snapshot-row ${wide ? "wide" : ""}`}>
      {snapshots.length ? snapshots.map((event) => (
        <article className="snapshot-card" key={`${event.id}-${event.image}`}>
          <img src={event.image} alt={`${event.cls} event snapshot`} />
          <div className="snapshot-body">
            <strong><ClassDot cls={event.cls} />{event.cls} {formatConfidence(event.confidence)}</strong>
            <span>{event.time} - {event.status.toUpperCase()}</span>
          </div>
        </article>
      )) : <EmptyState>No event snapshots returned by the API yet.</EmptyState>}
    </div>
  );
}

function EventsView(props) {
  const {
    filters,
    updateFilter,
    clearFilters,
    exportEvents,
    classOptions,
    statusOptions,
    typeOptions,
    eventSummary,
    eventsByClass,
    events,
    visibleEvents,
    filteredEvents,
    setActiveView
  } = props;
  const alarms = events.filter((event) => event.severity !== "low").slice(0, 4);
  const snapshots = events.filter((event) => event.image).slice(0, 8);
  const latest = events[0];
  const dateRange = latest?.timestamp ? `${utcDate(events[events.length - 1].timestamp)} to ${utcDate(latest.timestamp)}` : "";
  return (
    <section className="view active" aria-labelledby="eventsHeading">
      <div className="section-heading">
        <div>
          <h2 id="eventsHeading">2. Events</h2>
          <p>Latest alarms, snapshots, confidence, filters</p>
        </div>
        <button className="primary-button" type="button" onClick={exportEvents}>Export</button>
      </div>

      <div className="events-layout">
        <aside className="panel filters-panel" aria-label="Filters">
          <h3>Filters</h3>
          <label>Date Range
            <input type="text" value={dateRange} placeholder="No events yet" aria-label="Date range" readOnly />
          </label>
          <label>Event Type
            <select aria-label="Event type" value={filters.type} onChange={(event) => updateFilter("type", event.target.value)}>
              <option value="all">All observed types</option>
              {typeOptions.map((type) => <option value={type} key={type}>{type}</option>)}
            </select>
          </label>
          <label>Detected Class
            <select aria-label="Detected class" value={filters.cls} onChange={(event) => updateFilter("cls", event.target.value)}>
              <option value="all">All observed classes</option>
              {classOptions.map((cls) => <option value={cls} key={cls}>{cls}</option>)}
            </select>
          </label>
          <label>Confidence
            <input type="range" min="0" max="1" step="0.01" value={filters.minConfidence} onChange={(event) => updateFilter("minConfidence", Number(event.target.value))} />
          </label>
          <label>Status
            <select aria-label="Status" value={filters.status} onChange={(event) => updateFilter("status", event.target.value)}>
              <option value="all">All observed statuses</option>
              {statusOptions.map((status) => <option value={status} key={status}>{status}</option>)}
            </select>
          </label>
          <div className="filter-actions">
            <button className="secondary-button" type="button" onClick={clearFilters}>Clear Filters</button>
            <button className="primary-button" type="button">Apply Filters</button>
          </div>
        </aside>

        <div className="events-main">
          <div className="summary-grid">
            <SummaryCard label="Total Events" value={eventSummary.total} hint={eventSummary.total ? Object.entries(eventsByClass).map(([cls, count]) => `${count} ${cls}`).join(", ") : "No events returned"} />
            <SummaryCard label="High Severity" value={eventSummary.high} hint={eventSummary.high ? "Confidence/class severity rule" : "No high severity events"} tone="danger" />
            <SummaryCard label="Avg Confidence" value={formatRawConfidence(eventSummary.avg)} hint={eventSummary.total ? `${eventSummary.total} returned events` : "No confidence values"} />
            <SummaryCard label="Unacked" value={eventSummary.unacked} hint={eventSummary.unacked ? "Statuses not synced" : "No unsynced events in API response"} tone="warning" />
          </div>

          <section className="panel event-table-panel">
            <div className="panel-header">
              <h3>Events List</h3>
              <div className="table-actions">
                <input type="search" placeholder="Search event, class, device" aria-label="Search events" value={filters.query} onChange={(event) => updateFilter("query", event.target.value)} />
                <select aria-label="Rows per page" value={filters.rowsPerPage} onChange={(event) => updateFilter("rowsPerPage", Number(event.target.value))}>
                  <option value="25">25 per page</option>
                  <option value="50">50 per page</option>
                  <option value="100">100 per page</option>
                </select>
              </div>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Event ID</th>
                    <th>Device</th>
                    <th>Class</th>
                    <th>Confidence</th>
                    <th>Severity</th>
                    <th>Snapshot</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleEvents.length ? visibleEvents.map((event) => <EventRow event={event} key={event.id || `${event.cls}-${event.timestamp}`} />) : (
                    <tr><td colSpan="8"><EmptyState>{events.length ? "No events match the current filters." : "No events returned by the events API."}</EmptyState></td></tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="table-footer">
              <span>{visibleEvents.length ? `Showing ${visibleEvents.length} of ${filteredEvents.length} matching events (${events.length} total)` : "No matching events"}</span>
              <div className="pagination" />
            </div>
          </section>
        </div>

        <aside className="panel alarms-panel">
          <div className="panel-header">
            <h3>Latest Alarms</h3>
            <button className="ghost-button" type="button" onClick={() => setActiveView("events")}>View All</button>
          </div>
          <div>
            {alarms.length ? alarms.map((event) => (
              <article className={`alarm-card ${event.severity === "high" ? "critical" : ""}`} key={`alarm-${event.id}`}>
                {event.image ? <img src={event.image} alt={`${event.cls} alarm snapshot`} /> : <div className="no-snapshot large">No snapshot</div>}
                <div>
                  <strong>{event.id || "unreported"}</strong>
                  <p>{event.device || "unreported"} - Class: {event.cls}</p>
                  <p>Confidence: {formatConfidence(event.confidence)} - {event.severity.toUpperCase()}</p>
                </div>
              </article>
            )) : <EmptyState>No alarms returned by the events API.</EmptyState>}
          </div>
        </aside>
      </div>

      <section className="panel snapshots-panel">
        <div className="panel-header">
          <h3>Recent Snapshots</h3>
          <button className="ghost-button" type="button" onClick={() => setActiveView("events")}>View All Snapshots</button>
        </div>
        <SnapshotRow snapshots={snapshots} wide />
      </section>
    </section>
  );
}

function EventRow({ event }) {
  const confidence = finiteNumber(event.confidence);
  const width = confidence === null ? 0 : Math.max(0, Math.min(100, confidence * 100));
  return (
    <tr>
      <td>{event.timestamp ? utcDateTime(event.timestamp) : event.time}</td>
      <td>{event.id || "unreported"}</td>
      <td>{event.device || "unreported"}</td>
      <td>{event.cls}</td>
      <td>
        <div>{formatConfidence(event.confidence)}</div>
        <div className="confidence-bar"><span style={{ width: `${width}%` }} /></div>
      </td>
      <td><StatusPill text={event.severity} tone={event.severity} /></td>
      <td>{event.image ? <img className="thumb" src={event.image} alt={`${event.cls} snapshot`} /> : <span className="no-snapshot">No snapshot</span>}</td>
      <td><StatusPill text={event.status} tone={event.status} /></td>
    </tr>
  );
}

function DevicesView({ devices, deviceCounts, donutStyle }) {
  const [query, setQuery] = useState("");
  const visibleDevices = devices.filter((device) => {
    const searchable = [device.id, device.status, device.model, device.mqtt, device.backend].join(" ").toLowerCase();
    return !query.trim() || searchable.includes(query.trim().toLowerCase());
  });
  const maxPending = Math.max(...devices.map((device) => device.pending || 0), 1);
  return (
    <section className="view active" aria-labelledby="devicesHeading">
      <div className="section-heading">
        <div>
          <h2 id="devicesHeading">3. Devices</h2>
          <p>Device heartbeat, online/offline, telemetry, disk, pending events</p>
        </div>
        <div className="device-summary">
          <article><span>Total Devices</span><strong>{deviceCounts.total}</strong></article>
          <article><span>Online</span><strong>{deviceCounts.online}</strong></article>
          <article><span>Offline</span><strong>{deviceCounts.offline}</strong></article>
          <article><span>Total Pending Events</span><strong>{deviceCounts.pending}</strong></article>
        </div>
      </div>

      <div className="devices-layout">
        <section className="panel devices-table-panel">
          <div className="panel-header">
            <h3>Devices Overview</h3>
            <input type="search" placeholder="Search devices" aria-label="Search devices" value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Device ID</th>
                  <th>Status</th>
                  <th>Last Seen</th>
                  <th>Heartbeat Age</th>
                  <th>FPS</th>
                  <th>CPU Temp</th>
                  <th>GPU Temp</th>
                  <th>Disk Free</th>
                  <th>Pending Events</th>
                  <th>Model Version</th>
                  <th>MQTT</th>
                </tr>
              </thead>
              <tbody>
                {visibleDevices.length ? visibleDevices.map((device) => (
                  <tr key={device.id}>
                    <td>{device.id || "unreported"}</td>
                    <td><StatusPill text={device.status} tone={device.status} /></td>
                    <td>{device.seen}</td>
                    <td>{device.age}</td>
                    <td>{formatDecimal(device.fps, 1)}</td>
                    <td>{formatTemp(device.cpu)}</td>
                    <td>{formatTemp(device.gpu)}</td>
                    <td>{formatGb(device.disk)}</td>
                    <td>{Math.round(device.pending || 0)}</td>
                    <td>{device.model || "--"}</td>
                    <td>{device.mqtt || "--"}</td>
                  </tr>
                )) : <tr><td colSpan="11"><EmptyState>{devices.length ? "No devices match the search." : "No device heartbeat rows returned by the API."}</EmptyState></td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <aside className="device-charts">
          <section className="panel">
            <h3>Device Health Distribution</h3>
            <div className="donut-wrap">
              <div className="donut" style={donutStyle} aria-hidden="true" />
              <div className="legend">
                {deviceCounts.total ? (
                  <>
                    <span><i className="legend-online" /> Online ({deviceCounts.online})</span>
                    <span><i className="legend-pending" /> Other ({deviceCounts.other})</span>
                    <span><i className="legend-offline" /> Offline ({deviceCounts.offline})</span>
                  </>
                ) : <EmptyState>No device health data.</EmptyState>}
              </div>
            </div>
          </section>
          <section className="panel">
            <h3>Pending Events by Device</h3>
            <div className="bar-chart">
              {devices.length ? devices.map((device) => (
                <div className="bar-row" key={`pending-${device.id}`}>
                  <span>{device.id || "unreported"}</span>
                  <div className="bar-track"><span style={{ width: `${((device.pending || 0) / maxPending) * 100}%` }} /></div>
                  <strong>{Math.round(device.pending || 0)}</strong>
                </div>
              )) : <EmptyState>No pending-event data returned.</EmptyState>}
            </div>
          </section>
        </aside>
      </div>
    </section>
  );
}

function HealthView({ liveHealth, currentDeviceId, heartbeat, hlsHealth, appConfig, telemetry, apiState, timeInfo, cloudMetrics, events, syncState, pollEdge }) {
  const health = liveHealth || {};
  const metrics = cloudMetrics || {};
  const queueBacklog = finiteNumber(metrics.current_queue_backlog ?? metrics.queue_backlog?.total);
  const processedEvents = finiteNumber(metrics.processed_events);
  const typeCounts = metrics.event_distribution_by_type || {};
  const thresholdEvents = finiteNumber(typeCounts.THRESHOLD_EXCEEDED);
  const newClassEvents = finiteNumber(typeCounts.NEW_ANOMALY_CLASS_DETECTED);
  const latestCloudEvent = metrics.latest_event;
  return (
    <section className="view active" aria-labelledby="healthHeading">
      <div className="section-heading">
        <div>
          <h2 id="healthHeading">4. System Health</h2>
          <p>Heartbeat, telemetry, API status, ACK and sync state</p>
        </div>
        <button className="primary-button" type="button" onClick={pollEdge}>Refresh</button>
      </div>

      <div className="health-layout">
        <section className="panel">
          <div className="panel-header">
            <h3>Current Heartbeat</h3>
            <span className="microcopy">{heartbeat ? `Last heartbeat ${relativeTime(heartbeat)}` : "No heartbeat loaded"}</span>
          </div>
          <InfoTable rows={[
            { label: "Device ID", value: health.device_id || currentDeviceId },
            { label: "Status", value: <StatusPill text={health.status || "waiting"} tone={health.status || "waiting"} /> },
            { label: "Last Heartbeat", value: heartbeat ? utcDateTime(heartbeat) : "--" },
            { label: "Clock UTC", value: health.clock_utc ? utcDateTime(health.clock_utc) : "--" },
            { label: "Time Sync", value: health.time_sync_status },
            { label: "MQTT", value: health.mqtt_status },
            { label: "Backend", value: health.backend },
            { label: "Model", value: health.model },
            { label: "Classes", value: formatClasses(health.detect_classes) },
            { label: "Source", value: health.source },
            { label: "Disk Free", value: formatGb(health.disk_free_gb) },
            { label: "Unsynced Events", value: finiteNumber(health.unsynced_events) === null ? "--" : Math.round(health.unsynced_events) },
            { label: "HLS Status", value: hlsHealth?.status },
            { label: "HLS Playlist", value: hlsHealth?.playlist || appConfig.hlsUrl }
          ]} />
        </section>

        <section className="panel">
          <div className="panel-header">
            <h3>API Status</h3>
            <span className="microcopy">{timeInfo?.time_utc ? `Server UTC ${utcDateTime(timeInfo.time_utc)}` : "No server time loaded"}</span>
          </div>
          <div className="api-status-grid">
            <div><span>Events API</span><strong>{apiState.events}</strong></div>
            <div><span>Health API</span><strong>{apiState.health}</strong></div>
            <div><span>Devices API</span><strong>{apiState.devices}</strong></div>
            <div><span>Telemetry API</span><strong>{apiState.telemetry}</strong></div>
            <div><span>Config API</span><strong>{apiState.config}</strong></div>
            <div><span>Metrics API</span><strong>{apiState.metrics}</strong></div>
            <div><span>HLS Health</span><strong>{apiState.hls}</strong></div>
            <div><span>SSE Events</span><strong>{apiState.sse}</strong></div>
            <div><span>Time Sync</span><strong>{apiState.time}</strong></div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <h3>Cloud Metrics</h3>
            <span className="microcopy">{metrics.time_utc ? `Updated ${utcDateTime(metrics.time_utc)}` : "No metrics loaded"}</span>
          </div>
          <div className="summary-grid compact">
            <SummaryCard label="Processed Events" value={processedEvents === null ? "--" : Math.round(processedEvents)} hint={metrics.data_available ? "Persisted in Postgres" : "No persisted events yet"} />
            <SummaryCard label="Queue Backlog" value={queueBacklog === null ? "--" : Math.round(queueBacklog)} hint={metrics.queue_backlog?.status || "JetStream not loaded"} tone={queueBacklog ? "warning" : ""} />
            <SummaryCard label="Threshold Events" value={thresholdEvents === null ? "--" : Math.round(thresholdEvents)} hint="THRESHOLD_EXCEEDED" />
            <SummaryCard label="New Classes" value={newClassEvents === null ? "--" : Math.round(newClassEvents)} hint="NEW_ANOMALY_CLASS_DETECTED" />
          </div>
          <InfoTable rows={[
            { label: "Latest Cloud Event", value: latestCloudEvent ? `${latestCloudEvent.detected_class} ${formatConfidence(latestCloudEvent.confidence)}` : "--" },
            { label: "Latest Event Type", value: latestCloudEvent?.event_type },
            { label: "Latest Heartbeat", value: metrics.latest_heartbeat ? utcDateTime(metrics.latest_heartbeat) : "--" },
            { label: "Devices Reporting", value: finiteNumber(metrics.devices_reporting) === null ? "--" : Math.round(metrics.devices_reporting) }
          ]} />
        </section>

        <section className="panel telemetry-panel">
          <div className="panel-header">
            <h3>Telemetry Samples</h3>
            <span className="microcopy">{telemetry.length ? `${telemetry.length} samples loaded` : "No samples loaded"}</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>FPS</th>
                  <th>Detections</th>
                  <th>Stream FPS</th>
                  <th>Infer Every</th>
                  <th>Threshold</th>
                  <th>Classes</th>
                  <th>Queue</th>
                  <th>MQTT</th>
                </tr>
              </thead>
              <tbody>
                {telemetry.length ? telemetry.map((sample) => (
                  <tr key={`${sample.timestamp}-${sample.queueDepth}`}>
                    <td>{utcDateTime(sample.timestamp)}</td>
                    <td>{formatDecimal(sample.fps, 1)}</td>
                    <td>{sample.detections === null ? "--" : Math.round(sample.detections)}</td>
                    <td>{sample.streamFps === null ? "--" : Math.round(sample.streamFps)}</td>
                    <td>{sample.inferEvery === null ? "--" : Math.round(sample.inferEvery)}</td>
                    <td>{formatRawConfidence(sample.confidence)}</td>
                    <td>{formatClasses(sample.classes)}</td>
                    <td>{Math.round(sample.queueDepth || 0)}</td>
                    <td>{sample.mqtt || "--"}</td>
                  </tr>
                )) : <tr><td colSpan="9"><EmptyState>No telemetry samples returned by the API.</EmptyState></td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <h3>Sync and ACK State</h3>
            <span className="microcopy">Derived from returned event statuses</span>
          </div>
          <div className="summary-grid compact">
            <SummaryCard label="Synced Events" value={syncState.synced} hint={events.length ? `${events.length} events loaded` : "No events loaded"} />
            <SummaryCard label="Pending Events" value={syncState.pending} hint={syncState.pending ? "Statuses not synced/failed" : "No pending statuses"} tone="warning" />
            <SummaryCard label="Failed Events" value={syncState.failed} hint={syncState.failed ? "Failed statuses returned" : "No failed statuses"} tone="danger" />
            <SummaryCard label="Latest ACK" value={syncState.latestSynced ? syncState.latestSynced.time : "--"} hint={syncState.latestSynced ? syncState.latestSynced.id || "synced event" : "No synced event returned"} />
          </div>
        </section>
      </div>
    </section>
  );
}

function AnalyticsView({ analytics, latestEvent, telemetry, currentDeviceId, hlsHealth, latestTelemetry }) {
  const streamFps = latestTelemetry?.streamFps ?? finiteNumber(hlsHealth?.fps);
  return (
    <section className="view active" aria-labelledby="analyticsHeading">
      <div className="section-heading">
        <div>
          <h2 id="analyticsHeading">5. Analytics</h2>
          <p>Detection trends calculated from the current event and telemetry APIs</p>
        </div>
      </div>
      <div className="summary-grid">
        <SummaryCard label="Observed Classes" value={analytics.classes.length} hint={analytics.classes.length ? analytics.classes.join(", ") : "No event classes observed"} />
        <SummaryCard label="Latest Event" value={latestEvent ? latestEvent.time : "--"} hint={latestEvent ? `${latestEvent.cls} ${formatConfidence(latestEvent.confidence)}` : "No events loaded"} />
        <SummaryCard label="Telemetry Samples" value={telemetry.length} hint={currentDeviceId || "No device selected"} />
        <SummaryCard label="Current Stream FPS" value={streamFps === null || streamFps === undefined ? "--" : Math.round(streamFps)} hint={latestTelemetry?.streamFps !== null && latestTelemetry?.streamFps !== undefined ? "Telemetry" : "HLS health"} />
      </div>
      <div className="analytics-layout">
        <section className="panel chart-panel">
          <div className="panel-header">
            <h3>Events by Class</h3>
            <span className="microcopy">Observed events only</span>
          </div>
          <div className="bar-chart"><BarChart rows={analytics.classRows} emptyMessage="No events available for class distribution." /></div>
        </section>
        <section className="panel chart-panel">
          <div className="panel-header">
            <h3>Events by Minute</h3>
            <span className="microcopy">UTC buckets from event timestamps</span>
          </div>
          <div className="bar-chart"><BarChart rows={analytics.minuteRows} emptyMessage="No timestamped events available for trend buckets." /></div>
        </section>
        <section className="panel chart-panel">
          <div className="panel-header">
            <h3>Average Confidence by Class</h3>
            <span className="microcopy">Returned confidence values</span>
          </div>
          <div className="bar-chart"><BarChart rows={analytics.confidenceRows} emptyMessage="No confidence values returned." valueFormatter={(value) => formatRawConfidence(value)} /></div>
        </section>
        <section className="panel chart-panel">
          <div className="panel-header">
            <h3>Telemetry FPS</h3>
            <span className="microcopy">Latest telemetry samples</span>
          </div>
          <div className="bar-chart"><BarChart rows={analytics.telemetryRows} emptyMessage="No telemetry FPS samples returned." valueFormatter={(value) => formatDecimal(value, 1)} /></div>
        </section>
      </div>
    </section>
  );
}

function SettingsView(props) {
  const {
    currentDeviceId,
    retainedConfig,
    activeConfig,
    effectiveConfig,
    configForm,
    updateConfigField,
    toggleConfigClass,
    settingsEnabled,
    publishConfig,
    configSaveStatus,
    configJson,
    reloadConfig
  } = props;
  return (
    <section className="view active" aria-labelledby="settingsHeading">
      <div className="section-heading">
        <div>
          <h2 id="settingsHeading">6. Settings</h2>
          <p>Retained MQTT configuration for the selected edge device</p>
        </div>
      </div>

      <div className="settings-layout">
        <section className="panel">
          <div className="panel-header">
            <h3>Current Runtime Config</h3>
            <span className="microcopy">{effectiveConfig.source || "No runtime config loaded"}</span>
          </div>
          <InfoTable rows={[
            { label: "Device ID", value: currentDeviceId },
            { label: "Retained", value: retainedConfig?.retained === true ? "true" : retainedConfig ? "false" : "--" },
            { label: "MQTT Topic", value: retainedConfig?.mqtt_topic },
            { label: "Published At", value: retainedConfig?.published_at ? utcDateTime(retainedConfig.published_at) : "--" },
            { label: "Enabled", value: activeConfig ? String(activeConfig.enabled !== false) : "--" },
            { label: "Confidence Threshold", value: formatRawConfidence(activeConfig?.confidence_threshold) },
            { label: "NMS Threshold", value: formatRawConfidence(activeConfig?.nms_threshold) },
            { label: "Classes", value: formatClasses(activeConfig?.detect_classes) },
            { label: "Infer Every N", value: activeConfig?.infer_every_n },
            { label: "Stream FPS", value: activeConfig?.stream_fps },
            { label: "Event Cooldown", value: activeConfig?.event_cooldown_seconds },
            { label: "Updated At", value: activeConfig?.updated_at ? utcDateTime(activeConfig.updated_at) : "--" }
          ]} />
        </section>

        <section className="panel">
          <div className="panel-header">
            <h3>Publish Retained Config</h3>
            <span className="microcopy">Only car and truck anomaly classes are allowed</span>
          </div>
          <form className="config-form" onSubmit={publishConfig}>
            <label className="toggle-row">
              <input type="checkbox" disabled={!settingsEnabled} checked={Boolean(configForm.enabled)} onChange={(event) => updateConfigField("enabled", event.target.checked)} />
              <span>Detection enabled</span>
            </label>
            <label>Confidence Threshold <strong>{formatRawConfidence(configForm.confidence_threshold)}</strong>
              <input type="range" min="0.01" max="0.99" step="0.01" disabled={!settingsEnabled} value={configForm.confidence_threshold} onChange={(event) => updateConfigField("confidence_threshold", Number(event.target.value))} />
            </label>
            <label>NMS Threshold <strong>{formatRawConfidence(configForm.nms_threshold)}</strong>
              <input type="range" min="0.01" max="0.99" step="0.01" disabled={!settingsEnabled} value={configForm.nms_threshold} onChange={(event) => updateConfigField("nms_threshold", Number(event.target.value))} />
            </label>
            <div className="form-grid">
              <label>Infer Every N
                <input type="number" min="1" max="120" disabled={!settingsEnabled} value={configForm.infer_every_n} onChange={(event) => updateConfigField("infer_every_n", Number(event.target.value))} />
              </label>
              <label>Stream FPS
                <input type="number" min="1" max="30" disabled={!settingsEnabled} value={configForm.stream_fps} onChange={(event) => updateConfigField("stream_fps", Number(event.target.value))} />
              </label>
              <label>Event Cooldown Seconds
                <input type="number" min="0" max="300" step="0.5" disabled={!settingsEnabled} value={configForm.event_cooldown_seconds} onChange={(event) => updateConfigField("event_cooldown_seconds", Number(event.target.value))} />
              </label>
            </div>
            <div className="checkbox-row" aria-label="Classes to detect">
              <label><input type="checkbox" value="truck" disabled={!settingsEnabled} checked={configForm.detect_classes?.includes("truck") || false} onChange={(event) => toggleConfigClass("truck", event.target.checked)} /> truck</label>
              <label><input type="checkbox" value="car" disabled={!settingsEnabled} checked={configForm.detect_classes?.includes("car") || false} onChange={(event) => toggleConfigClass("car", event.target.checked)} /> car</label>
            </div>
            <div className="filter-actions">
              <button className="secondary-button" type="button" onClick={reloadConfig}>Reload</button>
              <button className="primary-button" type="submit" disabled={!settingsEnabled}>Publish Config</button>
            </div>
            <div className="form-status">{configSaveStatus}</div>
          </form>
        </section>

        <section className="panel settings-json-panel">
          <div className="panel-header">
            <h3>Config JSON</h3>
            <span className="microcopy">Latest API payload</span>
          </div>
          <pre className="json-box">{configJson}</pre>
        </section>
      </div>
    </section>
  );
}

export default App;
