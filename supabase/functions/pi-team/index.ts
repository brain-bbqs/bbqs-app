// PIs manage their own grant's team from the dashboard (#549).
//
// Every database change runs AS THE PI: their JWT is forwarded to pi_onboard_team_member /
// pi_offboard_team_member / my_grant_teams, which decide whether they may act (is_grant_pi), and
// data_audit_log names them. The service role is used only after one of those calls has succeeded,
// for the two side effects a PI cannot reach: Google Group provisioning (sync-member-groups; its
// trigger fires on updates, not on a new member) and the welcome email (send-welcome-email, which
// then marks the welcome step itself).
//
// Actions, all POST { action, grant_id, ... }:
//   onboard  { email, name, role }   add someone to the grant's team, provision groups, invite
//   offboard { investigator_id }     remove a non-PI member from the grant's team
//   invite   { investigator_id }     (re)send the welcome email to a team member
//
// Deploy: supabase functions deploy pi-team --project-ref vpexxhfpvghlejljwpvt
import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-bbqs-client",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...corsHeaders, "Content-Type": "application/json" } });

type Member = {
  investigator_id: string; name: string; email: string | null; role: string; role_label: string;
  is_pi: boolean; is_me: boolean; signed_in: boolean; invited: boolean;
};
type Team = { grant_id: string; grant_number: string; title: string | null; members: Member[] };

// PostgREST maps RAISE ... ERRCODE 42501 to 403 and 22023 to 400; keep the function's own message.
const rpcError = (e: { code?: string; message?: string }) =>
  json({ ok: false, error: e.message ?? "Request failed" }, e.code === "42501" ? 403 : 400);

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });
  if (req.method !== "POST") return json({ ok: false, error: "POST only" }, 405);

  const url = Deno.env.get("SUPABASE_URL")!;
  const anonKey = Deno.env.get("SUPABASE_ANON_KEY")!;
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
  const authorization = req.headers.get("Authorization") ?? "";
  if (!authorization.startsWith("Bearer ")) return json({ ok: false, error: "Sign in first" }, 401);

  const asPi = createClient(url, anonKey, {
    global: { headers: { Authorization: authorization } },
    auth: { persistSession: false, autoRefreshToken: false },
  });
  const { data: who, error: whoErr } = await asPi.auth.getUser();
  if (whoErr || !who?.user) return json({ ok: false, error: "Sign in first" }, 401);

  const body = await req.json().catch(() => ({}));
  const action = String(body?.action ?? "");
  const grantId = String(body?.grant_id ?? "");
  if (!grantId) return json({ ok: false, error: "grant_id is required" }, 400);

  const asService = (fn: string, payload: unknown) =>
    fetch(`${url}/functions/v1/${fn}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${serviceKey}`, apikey: anonKey, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).then(async (r) => ({ ok: r.ok, status: r.status, body: await r.json().catch(() => null) }));

  // The caller's own view of their teams: it authorizes `invite`, and names the inviter and grant.
  const teams = async (): Promise<Team[] | Response> => {
    const { data, error } = await asPi.rpc("my_grant_teams");
    if (error) return rpcError(error);
    return (data ?? []) as Team[];
  };

  const sendInvite = async (to: string, name: string, roleLabel: string | null, team: Team | undefined) => {
    const me = team?.members.find((m) => m.is_me);
    const r = await asService("send-welcome-email", {
      to, name, role: roleLabel,
      invited_by: me?.name ?? null,
      grant_number: team?.grant_number ?? null,
    });
    return r.ok && r.body?.success !== false;
  };

  try {
    if (action === "onboard") {
      const email = String(body?.email ?? "").trim();
      const name = String(body?.name ?? "").trim();
      const role = String(body?.role ?? "").trim();
      const { data, error } = await asPi.rpc("pi_onboard_team_member", {
        _grant_id: grantId, _email: email, _name: name, _role: role,
      });
      if (error) return rpcError(error);
      const result = data as Record<string, unknown>;
      if (result.already_on_team) return json({ ok: true, already_on_team: true, member: result });

      const memberEmail = String(result.email ?? email);
      // Ensures consortium@, the career-stage group from the role label, any working groups, and
      // pi@ if the roster says so. Every add is idempotent, so an existing member loses nothing.
      const groups = await asService("sync-member-groups", {
        email: memberEmail,
        old: { role: null, working_groups: [] },
        new: { role: result.role_label ?? null, working_groups: result.working_groups ?? [] },
      });

      const checklist = (result.checklist ?? {}) as Record<string, string>;
      const needsInvite = !result.signed_in && !["done", "skipped"].includes(checklist.welcome_email ?? "");
      let invited = false;
      if (needsInvite) {
        const all = await teams();
        const team = Array.isArray(all) ? all.find((t) => t.grant_id === grantId) : undefined;
        invited = await sendInvite(memberEmail, String(result.name ?? name), (result.role_label as string) ?? null, team);
      }
      return json({ ok: true, member: result, groups_synced: groups.ok, invite_sent: invited, invite_needed: needsInvite });
    }

    if (action === "offboard") {
      const investigatorId = String(body?.investigator_id ?? "");
      if (!investigatorId) return json({ ok: false, error: "investigator_id is required" }, 400);
      const { data, error } = await asPi.rpc("pi_offboard_team_member", {
        _grant_id: grantId, _investigator_id: investigatorId,
      });
      if (error) return rpcError(error);
      return json({ ok: true, result: data });
    }

    if (action === "invite") {
      const investigatorId = String(body?.investigator_id ?? "");
      const all = await teams();
      if (!Array.isArray(all)) return all;
      const team = all.find((t) => t.grant_id === grantId);
      if (!team) return json({ ok: false, error: "Only a PI on this grant can invite its team" }, 403);
      const member = team.members.find((m) => m.investigator_id === investigatorId);
      if (!member) return json({ ok: false, error: "This person is not on this grant's team" }, 400);
      if (!member.email) return json({ ok: false, error: "This person has no email address on record" }, 400);
      const sent = await sendInvite(member.email, member.name, member.role_label, team);
      return sent ? json({ ok: true, invite_sent: true }) : json({ ok: false, error: "The invite could not be sent" }, 502);
    }

    return json({ ok: false, error: `Unknown action: ${action || "(none)"}` }, 400);
  } catch (e) {
    console.error("pi-team error:", e);
    return json({ ok: false, error: "Internal error" }, 500);
  }
});
