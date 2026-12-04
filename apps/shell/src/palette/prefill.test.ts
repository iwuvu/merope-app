import { describe, expect, it } from "vitest";
import { MOCK_ACTIONS } from "@/rpc/mock";
import { filterActions } from "./filter";
import { actionSpec, openAskPrefilled, prefillOf } from "./prefill";

describe("feature actions in the palette", () => {
  it("are verb-first Merope actions with a tier badge", () => {
    const feats = MOCK_ACTIONS.filter((a) => a.feature);
    expect(feats.length).toBeGreaterThan(0);
    for (const a of feats) {
      expect([1, 2, 3, 4]).toContain(a.tier_badge);
      expect(a.step).toBeTruthy();
    }
    const sec = filterActions(MOCK_ACTIONS, "meeting notes");
    expect(sec[0]!.items[0]!.action_id).toBe("merope.meeting_start");
  });

  it("knows when the query is a prefill being finished", () => {
    expect(prefillOf(MOCK_ACTIONS, "Make me a team to plan a trip to Nizwa")?.action_id).toBe("merope.team");
    expect(prefillOf(MOCK_ACTIONS, "make a team")).toBeUndefined();
  });

  it("keeps the raw spec for the drawer only", () => {
    const team = MOCK_ACTIONS.find((a) => a.action_id === "merope.team")!;
    const spec = actionSpec(team);
    expect(spec).toMatchObject({ action_id: "merope.team", prefill: "Make me a team to ", tier_badge: 1 });
    expect(spec).not.toHaveProperty("verb");
  });

  it("falls back to the palette's own input outside Tauri", async () => {
    await expect(openAskPrefilled("Make me a team to ")).resolves.toBe(false);
  });
});
