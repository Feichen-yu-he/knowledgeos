import type { NextConfig } from "next";

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  allowedDevOrigins: ["127.0.0.1"],
  output: "standalone",
  experimental: {
    // The rerank stage is silent for ~32s (no SSE bytes) and LLM generation can
    // also pause between deltas. Next's rewrite proxy defaults to 30000ms,
    // which would kill the stream mid-answer; raise it to cover the quiet phase.
    proxyTimeout: 300000,
  },
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${backendUrl}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
