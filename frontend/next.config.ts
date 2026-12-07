import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  allowedDevOrigins: ["127.0.0.1"],
  async rewrites() {
    const base = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
    return ["shop/state", "shop/reset", "events/chaos", "settings/autonomy", "hitl/:thread/resume", "comms/inbound", "tech/action", "customer/orders/:ro/reschedule-options", "customer/orders/:ro/cancel", "manager/orders/:ro/retry-slot", "manager/orders/:ro/confirm-followup"]
      .map(path => ({ source: "/api/" + path, destination: base + "/api/" + path }));
  },
};

export default nextConfig;
