export type ConsentProblem = { title: string; body: string; detail: string };

// Supabase Auth answers 404 oauth_authorization_not_found both for an expired request and for one
// already completed (the row is deleted at code exchange), and 400 once it was approved or denied
// but the code has not been exchanged yet. All three are the same situation for the person looking
// at this page: the request is spent, and only a fresh connect from the client makes a new one.
export function explainConsentError(e: unknown): ConsentProblem {
  const err = (e ?? {}) as { code?: string; status?: number; message?: string };
  const detail = err.message ?? String(e);
  const spent =
    err.code === "oauth_authorization_not_found" ||
    err.status === 404 ||
    /authorization not found|no longer pending|cannot be processed/i.test(detail);
  if (spent) {
    return {
      title: "This connection request is no longer active",
      body:
        "Each request can be used once, within 10 minutes. If Claude already shows BBQS as " +
        "connected, you are done and can close this tab. If not, go back to Claude and connect " +
        "to BBQS again.",
      detail,
    };
  }
  return {
    title: "Authorization request cannot be shown",
    body: "Something went wrong reading this request. Go back to Claude and connect to BBQS again.",
    detail,
  };
}
