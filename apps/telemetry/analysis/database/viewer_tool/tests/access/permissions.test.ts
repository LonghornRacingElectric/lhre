import { describe, expect, it } from "vitest";
import { PERMISSIONS, resolvePermissions, type AccessRule, type Effect, type Permission } from "../../src/lib/permissions";

/* The resolution rules of the access matrix, with no database. */

const rule = (subject: string, permission: Permission, effect: Effect): AccessRule => ({ subject, permission, effect });
const driver = { name: "Driver", teams: [] as string[] };
const pit = { name: "Driver", teams: ["pit-crew"] };
const lead = { name: "lead", teams: ["telemetry"] };

describe("resolvePermissions", () => {
  it("gives the approved defaults with an empty table", () => {
    expect(resolvePermissions(driver, [])).toEqual(["driveday.edit"]);
    expect(resolvePermissions(pit, [])).toEqual(["driveday.edit"]);
    expect(resolvePermissions(lead, [])).toEqual([...PERMISSIONS]);
  });

  it("gives a team's members what the team row allows", () => {
    const rules = [rule("team:pit-crew", "car.send", "allow")];
    expect(resolvePermissions(pit, rules)).toEqual(["car.send", "driveday.edit"]);
    expect(resolvePermissions(driver, rules)).toEqual(["driveday.edit"]);
  });

  it("lets a person's own deny win over a team allow", () => {
    const rules = [rule("team:pit-crew", "car.send", "allow"), rule("user:driver", "car.send", "deny")];
    expect(resolvePermissions(pit, rules)).toEqual(["driveday.edit"]);
  });

  it("lets a person's own allow win over a team deny, and matches the login in any case", () => {
    const rules = [rule("team:pit-crew", "buffer.reset", "deny"), rule("user:driver", "buffer.reset", "allow")];
    expect(resolvePermissions(pit, rules)).toContain("buffer.reset");
  });

  it("lets a team row win over org, and deny win between two teams", () => {
    expect(resolvePermissions(pit, [rule("team:pit-crew", "driveday.edit", "deny")])).toEqual([]);
    const both = { name: "x", teams: ["pit-crew", "aero"] };
    const rules = [rule("team:pit-crew", "classifier.edit", "allow"), rule("team:aero", "classifier.edit", "deny")];
    expect(resolvePermissions(both, rules)).not.toContain("classifier.edit");
  });

  it("passes inherit down to the next level", () => {
    const rules = [rule("team:telemetry", "car.send", "inherit"), rule("user:lead", "trackside.lead", "inherit")];
    expect(resolvePermissions(lead, rules)).not.toContain("car.send");
    expect(resolvePermissions(lead, rules)).toContain("trackside.lead");
  });

  it("lets an org row change everyone", () => {
    expect(resolvePermissions(driver, [rule("org", "trackside.lead", "allow")])).toContain("trackside.lead");
    expect(resolvePermissions(driver, [rule("org", "driveday.edit", "deny")])).toEqual([]);
  });

  it("always keeps access.manage for the telemetry team", () => {
    const rules = PERMISSIONS.flatMap((p) => [rule("team:telemetry", p, "deny"), rule("user:lead", p, "deny"), rule("org", p, "deny")]);
    expect(resolvePermissions(lead, rules)).toEqual(["access.manage"]);
    expect(resolvePermissions(driver, rules)).toEqual([]);
  });

  it("lets a row give access.manage to a person outside the telemetry team", () => {
    expect(resolvePermissions(driver, [rule("user:driver", "access.manage", "allow")])).toContain("access.manage");
  });
});
