// The access matrix: who may do which write in the viewer. Pure code, so the client and the
// tests can use it. The server reads the rows from the `access_rule` table (withPermission.ts).

export const PERMISSIONS = [
  "car.send", // race plan, dash messages and dash layouts. These reach the car.
  "buffer.reset", // empty the Kafka message buffers of the live pages
  "classifier.edit", // car status classifier thresholds
  "trackside.lead", // take trackside leadership from another client at once
  "driveday.edit", // drive days, events, laps, tracks and the other analysis writes
  "access.manage", // change this matrix at /admin/access
] as const;
export type Permission = (typeof PERMISSIONS)[number];
export type Effect = "allow" | "deny" | "inherit";

/** One cell of the matrix. A subject is `org`, `team:<slug>` or `user:<login>`, in lower case. */
export interface AccessRule {
  subject: string;
  permission: Permission;
  effect: Effect;
}

/** The person as the sign-in proxy sees them. `teams` are GitHub team slugs in the org. */
export interface Member {
  name: string;
  teams: string[];
}

export const TELEMETRY = "telemetry";

/** `org`, `team:<GitHub team slug>` or `user:<GitHub login>`, in lower case. */
export const SUBJECT = /^(org|team:[a-z0-9][a-z0-9_-]{0,99}|user:[a-z0-9][a-z0-9-]{0,38})$/;

export const isPermission = (value: unknown): value is Permission => PERMISSIONS.includes(value as Permission);

/** The cell when the table has no row for it. An empty table gives the matrix that the owner approved. */
export function defaultEffect(subject: string, permission: Permission): Effect {
  if (subject === "org") return permission === "driveday.edit" ? "allow" : "deny";
  if (subject === `team:${TELEMETRY}`) return "allow";
  return "inherit";
}

/** The telemetry team always keeps access.manage, so the dashboard cannot lock everyone out. */
export const isLocked = (subject: string, permission: Permission) =>
  subject === `team:${TELEMETRY}` && permission === "access.manage";

/** The subjects whose rows apply to this person. */
export const subjectsOf = (member: Member) => [
  "org",
  ...member.teams.map((team) => `team:${team}`),
  `user:${member.name.toLowerCase()}`,
];

/**
 * What this person may do. The person's own row wins over their teams' rows, and a team row wins
 * over `org`. If two teams disagree, deny wins. A table row replaces the default for its cell.
 */
export function resolvePermissions(member: Member, rules: AccessRule[]): Permission[] {
  const cell = (subject: string, permission: Permission) =>
    rules.find((rule) => rule.subject === subject && rule.permission === permission)?.effect ??
    defaultEffect(subject, permission);
  return PERMISSIONS.filter((permission) => {
    if (member.teams.includes(TELEMETRY) && permission === "access.manage") return true;
    const own = cell(`user:${member.name.toLowerCase()}`, permission);
    if (own !== "inherit") return own === "allow";
    const teams = member.teams.map((team) => cell(`team:${team}`, permission));
    if (teams.includes("deny")) return false;
    if (teams.includes("allow")) return true;
    return cell("org", permission) === "allow";
  });
}

/** What /api/me returns. `accessError` is set when the server cannot read the rules and uses the defaults. */
export interface Me extends Member {
  permissions: Permission[];
  accessError?: string;
}

/** For display only: the server checks every write. */
export const can = (me: Me | null, permission: Permission) => !!me?.permissions.includes(permission);
