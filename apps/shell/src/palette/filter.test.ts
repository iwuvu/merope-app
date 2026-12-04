import { describe, expect, it } from "vitest";
import type { PaletteAction } from "@/rpc/types";
import { filterActions, fuzzyScore, paletteGroup, pushRecent, tierBadgeClass } from "./filter";

const A = (action_id: string, verb: string, label: string, group?: string, tier_badge: 1 | 2 | 3 | 4 | null = null): PaletteAction => ({
  action_id,
  verb,
  label,
  tier_badge,
  ...(group ? { group } : {}),
});
const actions = [
  A("skill:wa", "Send", "WhatsApp message", "Skills", 2),
  A("skill:np", "Write", "Shopping list in Notepad", "Skills", 3),
  A("skill:ooo", "Set", "Out-of-office reply", "Skills", 1),
  A("merope.preflight", "Check permissions", "Run the OS permission check", "Merope"),
  A("merope.record", "Record a skill", "Show Merope once", "Merope", 3),
];

describe("fuzzyScore", () => {
  it("matches subsequences and rejects missing chars", () => {
    expect(fuzzyScore("swm", "Send WhatsApp message")).not.toBeNull();
    expect(fuzzyScore("xyz", "Send WhatsApp message")).toBeNull();
    expect(fuzzyScore("", "anything")).toBe(0);
  });
  it("ranks prefix and word-start matches higher", () => {
    expect(fuzzyScore("send", "Send WhatsApp")!).toBeGreaterThan(fuzzyScore("send", "Resend it")!);
    expect(fuzzyScore("wm", "WhatsApp message")!).toBeGreaterThan(fuzzyScore("wm", "swim")!);
  });
});

describe("filterActions", () => {
  it("groups as Recent, Skills, Merope and normalises the Orchestrator's capitalised groups", () => {
    const secs = filterActions(actions, "", ["merope.record"]);
    expect(secs.map((s) => s.heading)).toEqual(["Recent", "Skills", "Merope"]);
    expect(secs[0]!.items.map((a) => a.action_id)).toEqual(["merope.record"]);
    expect(secs[2]!.items.map((a) => a.action_id)).toEqual(["merope.preflight"]);
    expect(paletteGroup({ group: "Skills" })).toBe("skills");
    expect(paletteGroup({})).toBe("skills");
  });
  it("each action appears once", () => {
    const ids = filterActions(actions, "", ["skill:wa"]).flatMap((s) => s.items.map((a) => a.action_id));
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).toHaveLength(actions.length);
  });
  it("filters verb-first and sorts by score", () => {
    const secs = filterActions(actions, "send");
    expect(secs).toHaveLength(1);
    expect(secs[0]!.items[0]!.action_id).toBe("skill:wa");
    const perm = filterActions(actions, "perm");
    expect(perm.flatMap((s) => s.items).map((a) => a.action_id)).toContain("merope.preflight");
    expect(filterActions(actions, "zzzz")).toEqual([]);
  });
  it("matches keywords", () => {
    const withKw = [{ ...A("skill:ooo", "Set", "Out-of-office reply"), keywords: ["email"] }];
    expect(filterActions(withKw, "email")).toHaveLength(1);
  });
  it("keeps recent order when no query", () => {
    const secs = filterActions(actions, "", ["skill:np", "skill:wa"]);
    expect(secs[0]!.items.map((a) => a.action_id)).toEqual(["skill:np", "skill:wa"]);
  });
});

describe("recent + badges", () => {
  it("pushRecent dedupes and caps", () => {
    expect(pushRecent(["a", "b", "c"], "b")).toEqual(["b", "a", "c"]);
    expect(pushRecent(["1", "2", "3", "4", "5"], "6")).toEqual(["6", "1", "2", "3", "4"]);
  });
  it("tier badge classes differ per tier", () => {
    const set = new Set([1, 2, 3, 4].map((t) => tierBadgeClass(t as 1 | 2 | 3 | 4)));
    expect(set.size).toBe(4);
    expect(tierBadgeClass(null)).toContain("border-white");
  });
});
