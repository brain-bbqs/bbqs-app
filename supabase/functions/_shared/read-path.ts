/** kg_query's path, held to one table or view. fetch resolves "..", so without this a "read" could
 *  climb out of /rest/v1/ and call an edge function or an RPC. */
export function readPath(raw: string): string {
  const path = String(raw ?? "").trim().replace(/^\/+/, "");
  if (!/^[a-z_][a-z0-9_]*(\?|$)/i.test(path)) {
    throw new Error('kg_query reads one table or view, e.g. "grants?select=grant_number,title&limit=5". Use the dedicated tools for anything else.');
  }
  return path;
}
