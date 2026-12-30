import type { NextConfig } from "next";

// the browser calls the page's own origin, so the API needs no CORS
const config: NextConfig = {
  // the proxy cuts a body off at 10 MB by default. Keep this above the API's 20 MB file limit
  experimental: { proxyClientMaxBodySize: "25mb" },
  async rewrites() {
    return [{ source: "/api/:path*", destination: "http://127.0.0.1:8010/api/:path*" }];
  },
};

export default config;
