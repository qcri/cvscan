import type { NextConfig } from "next";

/**
 * Who may show the app in a frame. Nobody but the app itself by default; CVSCAN_FRAME_ANCESTORS,
 * read when the app is *built*, names others -- the Hugging Face demo image sets
 * https://huggingface.co, whose Space page shows the app in a frame. Space-separated origins.
 */
const frameAncestors = (process.env.CVSCAN_FRAME_ANCESTORS || "").trim();
const framing = frameAncestors
  ? [{ key: "Content-Security-Policy", value: `frame-ancestors 'self' ${frameAncestors}` }]
  : [{ key: "X-Frame-Options", value: "SAMEORIGIN" }];

const nextConfig: NextConfig = {
  // A self-contained server for the Docker image: node_modules pruned to what is used.
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          ...framing,
        ],
      },
    ];
  },
};

export default nextConfig;
