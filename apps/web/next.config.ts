import type { NextConfig } from "next";

const api = process.env.NEXT_PUBLIC_JUGAAD_API_URL?.trim() || "http://127.0.0.1:8000";
const isDev = process.env.NODE_ENV !== "production";

// App Router injects inline bootstrap scripts, so script-src needs 'unsafe-inline'
// until nonce-based CSP is wired (tracked in docs/STATUS.md). Dev adds 'unsafe-eval' for HMR.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  `connect-src 'self' ${api}${isDev ? " ws:" : ""}`,
  "object-src 'none'",
  "base-uri 'none'",
  "frame-ancestors 'none'",
  "form-action 'self'",
].join("; ");

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  transpilePackages: ["@jugaad/contracts", "@jugaad/ui"],
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=(), display-capture=()",
          },
        ],
      },
    ];
  },
};

export default config;
