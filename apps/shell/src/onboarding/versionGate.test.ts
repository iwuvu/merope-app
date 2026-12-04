import { describe, expect, it } from "vitest";
import Ajv2020 from "ajv/dist/2020";
import schema from "../../../../protocol/changelog-onboarding.schema.json";
import { CHANGELOG } from "./changelog";
import { compareVersions, LAST_SEEN_KEY, markSeen, onboardingGate, readLastSeen, releasesToShow } from "./versionGate";
import { checkLabel, platformPermission } from "./checks";

describe("compareVersions", () => {
  it("orders semver with prereleases first", () => {
    expect(compareVersions("1.4.0", "1.3.1")).toBe(1);
    expect(compareVersions("1.3.1", "1.4.0")).toBe(-1);
    expect(compareVersions("1.4.0", "1.4.0")).toBe(0);
    expect(compareVersions("1.4.0-dev", "1.4.0")).toBe(-1);
    expect(compareVersions("v1.10.0", "1.9.9")).toBe(1);
    expect(compareVersions("1.4", "1.4.0")).toBe(0);
  });
});

describe("onboardingGate", () => {
  it("shows on first run", () => {
    expect(onboardingGate(null, "1.4.0")).toEqual({ show: true, reason: "first_run" });
  });
  it("shows after an update, not on the same or an older version", () => {
    expect(onboardingGate("1.3.1", "1.4.0")).toEqual({ show: true, reason: "updated" });
    expect(onboardingGate("1.4.0", "1.4.0").show).toBe(false);
    expect(onboardingGate("1.5.0", "1.4.0").show).toBe(false);
  });
  it("remembers the last seen version", () => {
    const m = new Map<string, string>();
    const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
    expect(readLastSeen(store)).toBeNull();
    markSeen(store, "1.4.0");
    expect(m.get(LAST_SEEN_KEY)).toBe("1.4.0");
    expect(onboardingGate(readLastSeen(store), "1.4.0").show).toBe(false);
  });
});

describe("releasesToShow", () => {
  const rel = [{ version: "1.2.0" }, { version: "1.4.0" }, { version: "1.3.0" }, { version: "1.5.0" }];
  it("first run: only the newest release up to current", () => {
    expect(releasesToShow(rel, null, "1.4.0").map((r) => r.version)).toEqual(["1.4.0"]);
  });
  it("after update: everything newer than last seen, newest first", () => {
    expect(releasesToShow(rel, "1.2.0", "1.4.0").map((r) => r.version)).toEqual(["1.4.0", "1.3.0"]);
  });
  it("a -dev build shows its release notes", () => {
    expect(releasesToShow(rel, null, "1.4.0-dev").map((r) => r.version)).toEqual(["1.4.0"]);
  });
});

describe("CHANGELOG_ONBOARDING.json", () => {
  it("validates against protocol/changelog-onboarding.schema.json", () => {
    const ajv = new Ajv2020({ allErrors: true, strict: false });
    const validate = ajv.compile(schema);
    const ok = validate(CHANGELOG);
    expect(validate.errors ?? []).toEqual([]);
    expect(ok).toBe(true);
  });
  it("has the 1.4.0 digest: one sentence, permissions, 4 try-this-now prompts", () => {
    const r = CHANGELOG.releases.find((x) => x.version === "1.4.0")!;
    expect(r).toBeDefined();
    expect(r.summary.trim().split(/[.!?](\s|$)/).filter((s) => s.trim().length > 1)).toHaveLength(1);
    expect(r.permissions.length).toBeGreaterThan(0);
    expect(r.try_this_now).toHaveLength(4);
  });
});

describe("preflight check helpers", () => {
  it("labels known ids and prettifies unknown ones", () => {
    expect(checkLabel({ check: "macos.accessibility" })).toMatch(/Accessibility/);
    expect(checkLabel({ check: "windows.some_new_thing" })).toBe("Some new thing");
    expect(checkLabel({ check: "x", label: "Given" })).toBe("Given");
  });
  it("filters permissions by platform", () => {
    expect(platformPermission("macos.accessibility", true)).toBe(true);
    expect(platformPermission("macos.accessibility", false)).toBe(false);
    expect(platformPermission("windows.uia", false)).toBe(true);
    expect(platformPermission("motor.daemon", true)).toBe(true);
  });
});
