/** Palette search: verb-first fuzzy matching, grouping (Recent, Skills, Merope) and recent-list bookkeeping. */
import type { PaletteAction, PaletteGroup, Tier } from "@/rpc/types";

export const GROUP_ORDER: PaletteGroup[] = ["recent", "skills", "merope"];
export const GROUP_HEADINGS: Record<PaletteGroup, string> = { recent: "Recent", skills: "Skills", merope: "Merope" };
export const MAX_RECENT = 5;

/**
 * Subsequence fuzzy score: every query char must appear in order. Higher is better.
 * Bonuses for word starts, consecutive runs and a prefix match. Returns null when it doesn't match.
 */
export function fuzzyScore(query: string, text: string): number | null {
  const q = query.trim().toLowerCase();
  if (!q) return 0;
  const t = text.toLowerCase();
  let score = 0;
  let ti = 0;
  let run = 0;
  for (let qi = 0; qi < q.length; qi++) {
    const ch = q[qi]!;
    if (ch === " ") {
      run = 0;
      continue;
    }
    const found = t.indexOf(ch, ti);
    if (found < 0) return null;
    const wordStart = found === 0 || /[\s\-_.·/]/.test(t[found - 1]!);
    run = found === ti ? run + 1 : 1;
    score += 1 + (wordStart ? 6 : 0) + (run > 1 ? run * 2 : 0) - Math.min(found - ti, 6) * 0.25;
    ti = found + 1;
  }
  if (t.startsWith(q)) score += 12;
  else if (t.includes(q)) score += 6;
  return score;
}

/** Orchestrator sends "Skills" / "Merope"; anything unknown is a skill. "recent" is shell-only. */
export function paletteGroup(a: Pick<PaletteAction, "group">): Exclude<PaletteGroup, "recent"> {
  return (a.group ?? "").toLowerCase() === "merope" ? "merope" : "skills";
}

export function actionText(a: PaletteAction): string {
  return `${a.verb} ${a.label}`;
}

export function scoreAction(query: string, a: PaletteAction): number | null {
  const candidates = [actionText(a), a.label, ...(a.keywords ?? [])];
  let best: number | null = null;
  candidates.forEach((c, i) => {
    const s = fuzzyScore(query, c);
    if (s === null) return;
    const weighted = i === 0 ? s : s * 0.8; // verb+label first
    if (best === null || weighted > best) best = weighted;
  });
  return best;
}

export interface PaletteSection {
  group: PaletteGroup;
  heading: string;
  items: PaletteAction[];
}

/** Filter + group. Each action appears once: in Recent if it was used recently, else in its own group. */
export function filterActions(actions: PaletteAction[], query: string, recentIds: string[] = []): PaletteSection[] {
  const recentRank = new Map(recentIds.slice(0, MAX_RECENT).map((id, i) => [id, i]));
  const scored: { a: PaletteAction; s: number; group: PaletteGroup }[] = [];
  for (const a of actions) {
    const s = scoreAction(query, a);
    if (s === null) continue;
    const group: PaletteGroup = recentRank.has(a.action_id) ? "recent" : paletteGroup(a);
    scored.push({ a, s, group });
  }
  const hasQuery = query.trim().length > 0;
  return GROUP_ORDER.map((group) => {
    const items = scored
      .filter((x) => x.group === group)
      .sort((x, y) => {
        if (hasQuery && y.s !== x.s) return y.s - x.s;
        if (group === "recent") return recentRank.get(x.a.action_id)! - recentRank.get(y.a.action_id)!;
        return 0; // keep orchestrator order
      })
      .map((x) => x.a);
    return { group, heading: GROUP_HEADINGS[group], items };
  }).filter((sec) => sec.items.length > 0);
}

export function pushRecent(recent: string[], id: string, max = MAX_RECENT): string[] {
  return [id, ...recent.filter((x) => x !== id)].slice(0, max);
}

/** Shared tier badge styling for pill and palette: outlined, tinted by determinism (T1 most deterministic). */
export function tierBadgeClass(tier: Tier | null | undefined): string {
  switch (tier) {
    case 1:
      return "border-emerald-400/40 text-emerald-300 bg-emerald-400/10";
    case 2:
      return "border-sky-300/40 text-sky-200 bg-sky-300/10";
    case 3:
      return "border-indigo-300/40 text-indigo-200 bg-indigo-300/10";
    case 4:
      return "border-orange-300/40 text-orange-200 bg-orange-300/10";
    default:
      return "border-white/15 text-mist/80 bg-white/5";
  }
}

export const TIER_NAMES: Record<Tier, string> = {
  1: "App API or CLI",
  2: "MCP server",
  3: "Accessibility tree",
  4: "Vision",
};
