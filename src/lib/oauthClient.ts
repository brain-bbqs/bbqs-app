/**
 * Who really receives access when an app is approved. An app chooses its own name and logo, so
 * neither proves anything: the address the approval is sent to does.
 */
export type OAuthClientIdentity = { known: boolean; name: string; address: string };

const CLAUDE_HOSTS = new Set(["claude.ai", "claude.com"]);
const THIS_COMPUTER = new Set(["localhost", "127.0.0.1", "[::1]"]);

export function identifyOAuthClient(redirectUri: string): OAuthClientIdentity {
  let url: URL;
  try {
    url = new URL(redirectUri);
  } catch {
    return { known: false, name: "an unknown app", address: redirectUri || "no address given" };
  }
  if (url.protocol === "claude:") return { known: true, name: "Claude", address: "the Claude app on this computer" };
  if (url.protocol === "https:" && CLAUDE_HOSTS.has(url.host)) return { known: true, name: "Claude", address: url.host };
  if (url.protocol === "http:" && THIS_COMPUTER.has(url.hostname)) {
    return { known: true, name: "the app on this computer", address: `${url.host} (this computer)` };
  }
  const address = url.host || redirectUri;
  return { known: false, name: address, address };
}
