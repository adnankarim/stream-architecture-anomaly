import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const projectRoot = dirname(fileURLToPath(import.meta.url));
const yoloEdgeUrl = process.env.YOLO_EDGE_URL || "http://yolo-edge:8002";
const dashboardApiUrl = process.env.DASHBOARD_API_URL || "http://dashboard-api:8000";
const uploadApiUrl = process.env.UPLOAD_API_URL || "http://upload-api:8003";

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  poweredByHeader: false,
  turbopack: {
    root: projectRoot
  },
  async rewrites() {
    return [
      { source: "/stream.mjpg", destination: `${yoloEdgeUrl}/stream.mjpg` },
      { source: "/hls/:path*", destination: `${yoloEdgeUrl}/hls/:path*` },
      { source: "/snapshots/:path*", destination: `${uploadApiUrl}/snapshots/:path*` },
      { source: "/api/events/stream", destination: `${dashboardApiUrl}/events/stream` },
      { source: "/api/events/:path*", destination: `${dashboardApiUrl}/events/:path*` },
      { source: "/api/events", destination: `${dashboardApiUrl}/events` },
      { source: "/api/devices/:path*", destination: `${dashboardApiUrl}/devices/:path*` },
      { source: "/api/metrics/prometheus", destination: `${dashboardApiUrl}/metrics/prometheus` },
      { source: "/api/metrics", destination: `${dashboardApiUrl}/metrics` },
      { source: "/api/health", destination: `${dashboardApiUrl}/health` },
      { source: "/api/time", destination: `${dashboardApiUrl}/time` }
    ];
  }
};

export default nextConfig;
