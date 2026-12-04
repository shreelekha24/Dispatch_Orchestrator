import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    const base = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
    return [{ source: "/api/shop/state", destination: base + "/api/shop/state" }];
  },
};

export default nextConfig;
