// Which Google Groups may be taken away automatically. Pure, so the guard can import it.

export const YOUNG_INVESTIGATORS_GROUP = "young-investigators@brain-bbqs.org";

// Additive-only: the KG decides who is invited, never who is revoked. See the policy note in
// group-audit (2026-08-10) for why young-investigators@ is a community list, not an authority one.
export const ADDITIVE_ONLY_GROUPS: ReadonlySet<string> = new Set([YOUNG_INVESTIGATORS_GROUP]);

export type ExitPlan = { remove: string[]; keep: { group: string; reason: string }[] };

/** Of the groups offboard_member reports as no longer justified, which a PI's removal takes away.
 *  Staff keep everything: their access comes from the admin/curator role, not from the grant. */
export function teamExitGroups(groupsToRemove: readonly string[], opts: { staff: boolean }): ExitPlan {
  const groups = [...new Set(groupsToRemove.map((g) => g.toLowerCase().trim()).filter(Boolean))];
  if (opts.staff) {
    return { remove: [], keep: groups.map((group) => ({ group, reason: "holds a BBQS admin or curator role" })) };
  }
  const plan: ExitPlan = { remove: [], keep: [] };
  for (const group of groups) {
    if (ADDITIVE_ONLY_GROUPS.has(group)) plan.keep.push({ group, reason: "additive-only list, never removed automatically" });
    else plan.remove.push(group);
  }
  return plan;
}

export const CONSORTIUM_GROUP = "consortium@brain-bbqs.org";

/** The grant role for whoever answers a grant's BBQS email (2026-12-17). */
export const ADMIN_ASSISTANT_ROLE = "administrative_assistant";

/** consortium@ is everyone's by default, except someone whose every roster role is administrative
 *  assistant: their PI adds them from My team, or not. No roster rows keeps the default. */
export function consortiumByDefault(rosterRoles: readonly (string | null | undefined)[]): boolean {
  const roles = rosterRoles.map((r) => String(r ?? "").toLowerCase().trim()).filter(Boolean);
  return roles.length === 0 || roles.some((r) => r !== ADMIN_ASSISTANT_ROLE);
}
