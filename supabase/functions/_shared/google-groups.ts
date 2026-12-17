// Admin Directory API calls for brain-bbqs.org Google Groups.

const DIRECTORY = "https://admin.googleapis.com/admin/directory/v1/groups";

export async function googleAccessToken(): Promise<string> {
  const clientId = Deno.env.get("GOOGLE_CLIENT_ID");
  const clientSecret = Deno.env.get("GOOGLE_CLIENT_SECRET");
  const refreshToken = Deno.env.get("GOOGLE_REFRESH_TOKEN");
  if (!clientId || !clientSecret || !refreshToken) throw new Error("Missing Google OAuth env vars");
  const res = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: clientId, client_secret: clientSecret, refresh_token: refreshToken, grant_type: "refresh_token" }),
  });
  if (!res.ok) throw new Error(`Google OAuth error: ${(await res.text()).slice(0, 200)}`);
  return ((await res.json()) as { access_token: string }).access_token;
}

/** OWNER, MANAGER or MEMBER, or null when the address is not in the group. Google resolves an
 *  alias to the identity it stores, so a secondary address finds the same membership. */
export async function groupMemberRole(group: string, email: string, token: string): Promise<string | null> {
  const res = await fetch(`${DIRECTORY}/${encodeURIComponent(group)}/members/${encodeURIComponent(email)}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 120)}`);
  return String((await res.json())?.role ?? "MEMBER").toUpperCase();
}

/** Null on success (404 counts: already gone), otherwise the error. */
export async function removeGroupMember(group: string, email: string, token: string): Promise<string | null> {
  const res = await fetch(`${DIRECTORY}/${encodeURIComponent(group)}/members/${encodeURIComponent(email)}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.ok || res.status === 404) return null;
  return `${res.status} ${(await res.text()).slice(0, 120)}`;
}

/** Null on success (409 counts: already a member), otherwise the error. */
export async function addGroupMember(group: string, email: string, token: string): Promise<string | null> {
  const res = await fetch(`${DIRECTORY}/${encodeURIComponent(group)}/members`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ email, role: "MEMBER", type: "USER" }),
  });
  if (res.ok || res.status === 409) return null;
  return `${res.status} ${(await res.text()).slice(0, 120)}`;
}
