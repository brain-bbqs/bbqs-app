// Sends a BBQS welcome email on onboarding (the one email capability the KG side lacked;
// the chat agent had its own). Mirrors send-access-approved-email (Resend). Called by the
// onboard wizard after onboard_member succeeds; on success the wizard marks the
// welcome_email checklist step done via set_onboarding_step.
import { bearerOf, escapeHtml, requireCuratorOrService } from "../_shared/auth.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-bbqs-client",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

// Use WELCOME_FROM only if it's a valid `email` or `Name <email>` string; else the default.
const FROM_RE = /^(?:[^<>]+<[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+>|[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+)$/;
const _wf = (Deno.env.get("WELCOME_FROM") || "").trim();
const FROM_ADDRESS = FROM_RE.test(_wf) ? _wf : "BBQS <noreply@brain-bbqs.org>";
const SIGN_IN_URL = Deno.env.get("WELCOME_SIGNIN_URL") || "https://brain-bbqs.org/auth";

// Archive copy + reply path. The console previously sent NEITHER, so a console welcome left no
// trace anywhere while the agent's equivalent (bbqs-agent resend.ts DEFAULT_BCC) BCC'd every send
// to noreply@ — a mailbox nobody reads. Both surfaces now copy a monitored address, the same one
// every template tells members to write to. Override per-project with ARCHIVE_BCC / REPLY_TO;
// set ARCHIVE_BCC to "none" to suppress the copy entirely.
const _bcc = (Deno.env.get("ARCHIVE_BCC") || "").trim();
const ARCHIVE_BCC = _bcc.toLowerCase() === "none" ? "" : (FROM_RE.test(_bcc) ? _bcc : "dcaic-admin@brain-bbqs.org");
const _rt = (Deno.env.get("REPLY_TO") || "").trim();
const REPLY_TO = FROM_RE.test(_rt) ? _rt : "dcaic-admin@brain-bbqs.org";

// Non-research roles get the lighter template (no data-questionnaire / research asks).
const NON_RESEARCH = new Set(["nih_program", "admin"]);

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  const denied = await requireCuratorOrService(req, corsHeaders);
  if (denied) return denied;

  try {
    // invited_by / grant_number: set by pi-team when a PI adds someone to their grant's team (#549).
    const { to, name, role, invited_by, grant_number } = await req.json();
    if (!to || typeof to !== "string") {
      return new Response(JSON.stringify({ error: "Missing 'to'" }), {
        status: 400,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const RESEND_API_KEY = Deno.env.get("RESEND_API_KEY");
    if (!RESEND_API_KEY) {
      console.warn("RESEND_API_KEY not configured");
      return new Response(JSON.stringify({ success: false, error: "RESEND_API_KEY not configured" }), {
        status: 500,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    const displayName = escapeHtml((name || to.split("@")[0] || "there").trim());
    const toHtml = escapeHtml(to);
    const isNonResearch = NON_RESEARCH.has(String(role || "").toLowerCase());
    const subject = "Welcome to the BBQS Consortium";
    const inviter = typeof invited_by === "string" ? invited_by.trim() : "";
    // Signing in lands on /dashboard (Auth.tsx afterSignIn), which opens with My team for a PI.
    // `role` arrives as a token from some callers and a free-text label from others, so the PI
    // paragraph is addressed to PIs instead of being chosen by role. A PI's invitee is never a PI.
    const dashboardLine = `<p>Signing in takes you to your BBQS dashboard, where you can complete your profile and see your projects. Your working-group and mailing-list access is being set up automatically.</p>`;
    const piLine = `<p><strong>PIs:</strong> your dashboard opens with <strong>My team</strong>, where you onboard your own lab. Add a member and they receive their invite and BBQS access automatically; you can resend an invite or remove someone at any time. Please also complete your project's data questionnaire, linked from your project under <strong>My projects</strong>.</p>`;
    const grant = typeof grant_number === "string" ? grant_number.trim() : "";
    // The token (administrative_assistant) or its label (Administrative Assistant), whichever came.
    const isAssistant = /administrative[ _]assistant/i.test(String(role || ""));
    const assistantLine = `<p>You are the <strong>administrative assistant</strong> for ${grant ? `<strong>${escapeHtml(grant)}</strong>` : "your grant"}: you'll be copied on BBQS onboarding and data-questionnaire emails sent to its PIs, and you can complete the project's data questionnaire for them. You aren't added to any BBQS mailing list; your PI can add you to the consortium list from their dashboard.</p>`;
    const researchBlurb = isNonResearch
      ? `<p>You're all set. You can sign in any time to access the consortium portal.</p>`
      : isAssistant ? assistantLine
      : inviter ? dashboardLine : dashboardLine + piLine;
    const invitedLine = inviter
      ? `<p>${escapeHtml(inviter)} added you to ${grant ? `the <strong>${escapeHtml(grant)}</strong> team` : "their team"} on BBQS.</p>`
      : "";

    const html = `
      <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 560px; margin: 0 auto; color: #1a1a1a;">
        <div style="background: #1a2247; padding: 24px; border-radius: 8px 8px 0 0;">
          <h1 style="color: #f5b942; margin: 0; font-size: 22px;">BBQS Consortium</h1>
        </div>
        <div style="padding: 28px; background: #f7f8fa; border-radius: 0 0 8px 8px;">
          <p>Hi ${displayName},</p>
          <p>Welcome to the <strong>Brain Behavior Quantification &amp; Synchronization (BBQS)</strong> consortium! Your member profile has been created.</p>
          ${invitedLine}
          ${researchBlurb}
          <p>Sign in via Globus using this email address (<code>${toHtml}</code>):</p>
          <p style="text-align: center; margin: 28px 0;">
            <a href="${SIGN_IN_URL}" style="background: #f5b942; color: #1a2247; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: 600; display: inline-block;">
              Sign in to BBQS
            </a>
          </p>
          <p style="font-size: 13px; color: #666; margin-top: 24px;">
            Questions? Email <a href="mailto:dcaic-admin@brain-bbqs.org">dcaic-admin@brain-bbqs.org</a>.
          </p>
          <p style="font-size: 13px; color: #666;">— The BBQS Admin team</p>
        </div>
      </div>
    `;

    const resendRes = await fetch("https://api.resend.com/emails", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${RESEND_API_KEY}` },
      body: JSON.stringify({
        from: FROM_ADDRESS,
        to: [to],
        reply_to: REPLY_TO,
        ...(ARCHIVE_BCC ? { bcc: [ARCHIVE_BCC] } : {}),
        subject,
        html,
      }),
    });

    const data = await resendRes.json();
    if (!resendRes.ok) {
      console.error("Resend error:", JSON.stringify(data));
      return new Response(JSON.stringify({ success: false, error: data }), {
        status: 502,
        headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    console.log("Welcome email sent:", data.id, "to", to);

    // Close the checklist step here, under the caller's identity, so every caller (console wizard,
    // MCP, cron) does it, not only the wizard. A failure is reported, never fatal: the email went.
    let stepMarked = false;
    try {
      // An sb_secret_ key is not a JWT: the gateway takes it only as the apikey itself.
      const bearer = bearerOf(req);
      const r = await fetch(`${Deno.env.get("SUPABASE_URL")}/rest/v1/rpc/mark_welcome_email_sent`, {
        method: "POST",
        headers: {
          apikey: bearer.startsWith("sb_") ? bearer : Deno.env.get("SUPABASE_ANON_KEY") ?? "",
          Authorization: `Bearer ${bearer}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ _email: to }),
      });
      stepMarked = r.ok;
      if (!r.ok) console.warn("mark_welcome_email_sent:", r.status, (await r.text()).slice(0, 200));
    } catch (e) {
      console.warn("mark_welcome_email_sent failed:", e);
    }

    return new Response(JSON.stringify({ success: true, id: data.id, step_marked: stepMarked }), {
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  } catch (err) {
    console.error("send-welcome-email error:", err);
    return new Response(JSON.stringify({ error: "Internal server error" }), {
      status: 500,
      headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});
