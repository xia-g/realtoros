/** @type {import('next').NextConfig} */
const nextConfig = {
  images: { unoptimized: true },
  trailingSlash: true,
  eslint: { ignoreDuringBuilds: true },
  async rewrites() {
    // The browser always talks to this origin; the rewrite target is where the
    // backend actually lives for the build being deployed.
    const backend = process.env.BACKEND_ORIGIN || 'http://127.0.0.1:8090'
    return [
      {
        source: '/api/v1/:path*',
        destination: `${backend}/api/v1/:path*`,
      },
    ]
  },
}
module.exports = nextConfig
