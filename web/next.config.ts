import type { NextConfig } from "next";

// the browser calls the page's own origin, so the API needs no CORS
const config: NextConfig = {
  // the proxy cuts a body off at 10 MB by default. Keep this above the API's 20 MB file limit
  // it also gives up after 30 s by default. Deal terms take several model calls of up to 60 s each,
  // and a save can wait behind another upload
  experimental: { proxyClientMaxBodySize: "25mb", proxyTimeout: 600_000 },
  async rewrites() {
    return [{ source: "/api/:path*", destination: "http://127.0.0.1:8010/api/:path*" }];
  },
};

export default config;
