// Same-origin proxies must retain the hosting session (for example, a protected
// Vercel preview). Application identity still comes from the bearer token.
// Never include cookies on another origin, even for a configured external API.
export function apiCredentials(
  url: string,
  browserOrigin = typeof window === "undefined" ? undefined : window.location?.origin,
): RequestCredentials {
  if (url.startsWith("/") && !url.startsWith("//") && !url.includes("\\")) {
    return "same-origin";
  }
  if (!browserOrigin || browserOrigin === "null") return "omit";
  try {
    const target = new URL(url);
    return ["https:", "http:"].includes(target.protocol) &&
      !target.username && !target.password && target.origin === browserOrigin
      ? "same-origin" : "omit";
  } catch {
    return "omit";
  }
}
