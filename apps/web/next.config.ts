import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Avoid advertising the framework in HTTP response headers.
  poweredByHeader: false,
  // Pin tracing root to apps/web so unrelated parent-directory lockfiles are ignored.
  outputFileTracingRoot: path.resolve(__dirname),
};

export default nextConfig;
