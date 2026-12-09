/** Static export served from S3/CloudFront (deployed) or by the API process (local e2e). ADR-0007. */
const nextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
  poweredByHeader: false,
};
export default nextConfig;
