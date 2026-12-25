// Hosting/CI supplies artifact identity. Application dotenv files configure
// browser behavior, but cannot establish a deployment environment or revision.
export function buildIdentity() {
  return {
    environment: process.env.VERCEL_ENV,
    sourceRevision: process.env.VERCEL_GIT_COMMIT_SHA
      || process.env.GITHUB_SHA
      || process.env.SHUDDHO_BUILD_REVISION
      || "unknown",
  };
}
