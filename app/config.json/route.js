const DEFAULT_DEVICE_ID = "edge-cam-001";

export const dynamic = "force-dynamic";

function publicWsEventsUrl(request) {
  const forwardedProto = request.headers.get("x-forwarded-proto");
  const forwardedHost = request.headers.get("x-forwarded-host");
  if (forwardedProto === "https" && forwardedHost) {
    return `wss://${forwardedHost}/ws/events`;
  }
  return process.env.NEXT_PUBLIC_WS_EVENTS_URL || "ws://127.0.0.1:8000/ws/events";
}

export function GET(request) {
  const deviceId = process.env.NEXT_PUBLIC_DEVICE_ID || DEFAULT_DEVICE_ID;
  return Response.json(
    {
      detector: "yolov8",
      metadata: "dashboard-api",
      streamUrl: "/stream.mjpg",
      hlsUrl: "/hls/stream.m3u8",
      hlsHealthUrl: "/hls/health",
      eventsUrl: "/api/events",
      eventsStreamUrl: "/api/events/stream",
      healthUrl: "/api/health",
      devicesHealthUrl: "/api/devices/health",
      telemetryUrl: `/api/devices/${deviceId}/telemetry`,
      deviceConfigUrl: `/api/devices/${deviceId}/config`,
      metricsUrl: "/api/metrics",
      snapshotBaseUrl: "/snapshots",
      wsEventsUrl: publicWsEventsUrl(request),
      timeUrl: "/api/time"
    },
    {
      headers: {
        "Cache-Control": "no-store"
      }
    }
  );
}
