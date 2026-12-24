// Where Globus sign-in may send the one-time login token. Exact origins only: a prefix match
// lets https://brain-bbqs.org.evil.com through, and *.lovable.app or *.workers.dev is anyone.
const RETURN_ORIGINS = new Set([
  "https://brain-bbqs.org",
  "https://www.brain-bbqs.org",
  "https://brain-bbqs.github.io",
  "https://bbqs-app.lovable.app",
  "https://agent.brain-bbqs.org",
]);

export function isAllowedReturn(raw: unknown): raw is string {
  if (typeof raw !== "string") return false;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (url.username || url.password) return false;
  if (url.protocol === "http:" && url.hostname === "localhost") return true;
  return RETURN_ORIGINS.has(url.origin);
}
