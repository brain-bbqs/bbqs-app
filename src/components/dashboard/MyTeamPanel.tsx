import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ListMinus, ListPlus, Loader2, Mail, UserMinus, UserPlus, Users } from "lucide-react";
import { toast } from "sonner";
import { edgeError } from "@/lib/edgeError";

type Member = {
  investigator_id: string;
  name: string;
  email: string | null;
  role: string;
  role_label: string | null;
  is_pi: boolean;
  is_me: boolean;
  signed_in: boolean;
  invited: boolean;
};
type Team = { grant_id: string; grant_number: string; title: string | null; members: Member[] };

// The roles a PI can give (pi_onboard_team_member). PI roles come from the NIH award, so the BBQS
// team sets them.
const TEAM_ROLES: Array<{ value: string; label: string }> = [
  { value: "co-investigator", label: "Co-investigator" },
  { value: "postdoc", label: "Postdoc" },
  { value: "graduate_student", label: "Graduate student" },
  { value: "research_staff", label: "Research staff" },
  { value: "data_manager", label: "Data manager" },
  { value: "project_manager", label: "Project manager" },
  { value: "collaborator", label: "Collaborator" },
  { value: "administrative_assistant", label: "Administrative assistant" },
  { value: "other", label: "Other" },
];

// Copied on the grant's onboarding and questionnaire emails; on no mailing list unless the PI adds them.
const ASSISTANT = "administrative_assistant";

async function callPiTeam(body: Record<string, string | boolean>) {
  const { data, error } = await supabase.functions.invoke("pi-team", { body });
  if (error || (data as { ok?: boolean } | null)?.ok === false) throw new Error(await edgeError(error, data));
  return data as Record<string, unknown>;
}

function StatusBadge({ m }: { m: Member }) {
  if (m.signed_in) return <Badge variant="secondary">Signed in</Badge>;
  if (m.invited) return <Badge variant="outline">Invited</Badge>;
  return <Badge variant="outline" className="text-muted-foreground">Not yet invited</Badge>;
}

/** "My team": the grants the signed-in person is a PI on, with who is on each team and the
 *  controls to invite, re-invite and remove members (#549). Renders nothing for anyone who is not
 *  a PI, and nothing if the database functions are not there yet. */
export function MyTeamPanel() {
  const queryClient = useQueryClient();
  const { data: teams = [], isLoading } = useQuery({
    queryKey: ["my-grant-teams"],
    queryFn: async () => {
      const { data, error } = await supabase.rpc("my_grant_teams" as never);
      if (error) {
        if (error.code !== "PGRST202") console.warn("my_grant_teams:", error.message);
        return [] as Team[];
      }
      return (data ?? []) as unknown as Team[];
    },
  });

  // Whether each administrative assistant is on consortium@, read live from Google by pi-team.
  const withAssistants = teams.filter((t) => t.members.some((m) => m.role === ASSISTANT && m.email));
  const { data: onConsortium = {} } = useQuery({
    queryKey: ["my-team-lists", withAssistants.map((t) => t.grant_id)],
    enabled: withAssistants.length > 0,
    queryFn: async () => {
      const out: Record<string, boolean> = {};
      for (const t of withAssistants) {
        try {
          const r = await callPiTeam({ action: "lists", grant_id: t.grant_id });
          for (const [id, on] of Object.entries((r.consortium ?? {}) as Record<string, boolean>)) out[`${t.grant_id}:${id}`] = on;
        } catch (e) {
          console.warn("pi-team lists:", (e as Error).message);
        }
      }
      return out;
    },
  });

  const [addFor, setAddFor] = useState<Team | null>(null);
  const [form, setForm] = useState({ name: "", email: "", role: "" });
  const [removing, setRemoving] = useState<{ team: Team; member: Member } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["my-grant-teams"] });

  if (isLoading || teams.length === 0) return null;

  const setConsortium = async (team: Team, m: Member, on: boolean) => {
    setBusy(`list:${m.investigator_id}`);
    try {
      await callPiTeam({ action: "set_list", grant_id: team.grant_id, investigator_id: m.investigator_id, on });
      toast.success(on ? `Added ${m.name} to consortium@` : `Removed ${m.name} from consortium@`);
      queryClient.invalidateQueries({ queryKey: ["my-team-lists"] });
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const submitAdd = async () => {
    if (!addFor) return;
    setBusy("add");
    try {
      const r = await callPiTeam({ action: "onboard", grant_id: addFor.grant_id, ...form });
      if (r.already_on_team) toast.info(`${form.name || form.email} is already on the ${addFor.grant_number} team`);
      else if (r.invite_sent) toast.success(`Added ${form.name} and sent them an invite`);
      else if (r.invite_needed) toast.warning(`Added ${form.name}, but the invite email did not go out. Use Resend invite.`);
      else toast.success(`Added ${form.name} to the ${addFor.grant_number} team`);
      setAddFor(null);
      setForm({ name: "", email: "", role: "" });
      refresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const resend = async (team: Team, m: Member) => {
    setBusy(`invite:${m.investigator_id}`);
    try {
      await callPiTeam({ action: "invite", grant_id: team.grant_id, investigator_id: m.investigator_id });
      toast.success(`Invite sent to ${m.email}`);
      refresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const confirmRemove = async () => {
    if (!removing) return;
    const { team, member } = removing;
    setBusy(`remove:${member.investigator_id}`);
    try {
      const r = await callPiTeam({ action: "offboard", grant_id: team.grant_id, investigator_id: member.investigator_id });
      const full = (r.result as { full_departure?: boolean } | undefined)?.full_departure;
      const groups = r.groups as { removed?: string[]; errors?: string[] } | undefined;
      const lists = groups?.removed?.length ? ` and from ${groups.removed.join(", ")}` : "";
      toast.success(full
        ? `Removed ${member.name}${lists}. This was their last grant, so they are offboarded from BBQS.`
        : `Removed ${member.name} from the ${team.grant_number} team${lists}`);
      if (groups?.errors?.length) {
        toast.warning(`Some mailing lists could not be updated (${groups.errors.join("; ")}). Ask the BBQS team to finish removing them.`);
      }
      setRemoving(null);
      refresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const canAdd = form.name.trim() && /\S+@\S+\.\S+/.test(form.email.trim()) && form.role;

  return (
    <Card className="mb-6">
      <CardHeader className="pb-3">
        <CardTitle className="text-base flex items-center gap-2">
          <Users className="h-4 w-4 text-primary" />
          My team
        </CardTitle>
        <CardDescription>
          Everyone on the grants you lead. Add people yourself: they get an invite to sign in, and
          their BBQS access is set up for them.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {teams.map((team) => (
          <div key={team.grant_id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-foreground">{team.grant_number}</p>
                {team.title && <p className="text-xs text-muted-foreground">{team.title}</p>}
              </div>
              <Button size="sm" onClick={() => { setAddFor(team); setForm({ name: "", email: "", role: "" }); }}>
                <UserPlus className="mr-1.5 h-4 w-4" />Add team member
              </Button>
            </div>
            <ul className="divide-y divide-border rounded-md border border-border">
              {team.members.map((m) => (
                <li key={m.investigator_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-foreground break-words">
                      {m.name}{m.is_me && <span className="text-muted-foreground font-normal"> (you)</span>}
                    </p>
                    <p className="text-xs text-muted-foreground break-all">
                      {m.role_label ?? m.role}{m.email ? ` · ${m.email}` : ""}
                    </p>
                  </div>
                  <StatusBadge m={m} />
                  {m.role === ASSISTANT && m.email && `${team.grant_id}:${m.investigator_id}` in onConsortium && (
                    onConsortium[`${team.grant_id}:${m.investigator_id}`]
                      ? <Button size="sm" variant="ghost" onClick={() => setConsortium(team, m, false)} disabled={busy !== null}
                          title="They are on consortium@. Take them off.">
                          {busy === `list:${m.investigator_id}` ? <Loader2 className="h-4 w-4 animate-spin" />
                            : <><ListMinus className="mr-1.5 h-4 w-4" />Remove from consortium@</>}
                        </Button>
                      : <Button size="sm" variant="ghost" onClick={() => setConsortium(team, m, true)} disabled={busy !== null}
                          title="Administrative assistants are on no mailing list unless you add them.">
                          {busy === `list:${m.investigator_id}` ? <Loader2 className="h-4 w-4 animate-spin" />
                            : <><ListPlus className="mr-1.5 h-4 w-4" />Add to consortium@</>}
                        </Button>
                  )}
                  {!m.signed_in && m.email && (
                    <Button size="sm" variant="ghost" onClick={() => resend(team, m)} disabled={busy !== null}>
                      {busy === `invite:${m.investigator_id}`
                        ? <Loader2 className="h-4 w-4 animate-spin" />
                        : <><Mail className="mr-1.5 h-4 w-4" />{m.invited ? "Resend invite" : "Send invite"}</>}
                    </Button>
                  )}
                  {!m.is_pi && (
                    <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive"
                      onClick={() => setRemoving({ team, member: m })} disabled={busy !== null}>
                      <UserMinus className="mr-1.5 h-4 w-4" />Remove
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
        <p className="text-xs text-muted-foreground">
          PIs on the award come from NIH and are managed by the BBQS team. To change one, email{" "}
          <a className="text-primary hover:underline" href="mailto:dcaic-admin@brain-bbqs.org">dcaic-admin@brain-bbqs.org</a>.
        </p>
      </CardContent>

      <Dialog open={addFor !== null} onOpenChange={(o) => { if (!o) setAddFor(null); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Add a team member</DialogTitle>
            <DialogDescription>
              {addFor ? `${addFor.grant_number}. ` : ""}They get an email inviting them to sign in to
              BBQS with this address, and are added to the consortium mailing lists. An administrative
              assistant is instead copied on this grant's onboarding and data-questionnaire emails, and
              joins no list unless you add them here.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-1">
            <div className="space-y-1.5">
              <Label htmlFor="team-name">Name</Label>
              <Input id="team-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="team-email">Email</Label>
              <Input id="team-email" type="email" value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label>Role on the grant</Label>
              <Select value={form.role} onValueChange={(v) => setForm({ ...form, role: v })}>
                <SelectTrigger><SelectValue placeholder="Choose a role" /></SelectTrigger>
                <SelectContent>
                  {TEAM_ROLES.map((r) => <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddFor(null)}>Cancel</Button>
            <Button onClick={submitAdd} disabled={!canAdd || busy !== null}>
              {busy === "add" ? <Loader2 className="h-4 w-4 animate-spin" /> : "Add and invite"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={removing !== null} onOpenChange={(o) => { if (!o) setRemoving(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Remove {removing?.member.name} from {removing?.team.grant_number}?</AlertDialogTitle>
            <AlertDialogDescription>
              They come off this grant's team and any mailing list this grant was their reason for. If
              this is their only grant, they are offboarded from BBQS.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={(e) => { e.preventDefault(); void confirmRemove(); }} disabled={busy !== null}>
              {busy?.startsWith("remove:") ? <Loader2 className="h-4 w-4 animate-spin" /> : "Remove"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
