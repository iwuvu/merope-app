/**
 * Merope and her sisters: one face (the AI Orb Mascot rig), recoloured per sister. Colours: Merope's
 * Starlight from BRAND.md; the sisters' star tints from merope/agents_cast.py, except Electra (Nebula cyan),
 * Alcyone (warm peach) and Asterope (silver), moved so every dock face reads apart at 28 px. agents_cast.py should follow.
 */
export interface Sister {
  key: string;
  name: string;
  color: string;
}

export const MEROPE: Sister = { key: "merope", name: "Merope", color: "#9DB8FF" };

export const SISTERS: Sister[] = [
  { key: "writing", name: "Maia", color: "#E7AFC8" },
  { key: "research", name: "Electra", color: "#52D6FF" },
  { key: "plan", name: "Alcyone", color: "#FFB98A" },
  { key: "shopping", name: "Taygete", color: "#98D4BF" },
  { key: "data", name: "Celaeno", color: "#B9AAE3" },
  { key: "web", name: "Asterope", color: "#D6D6D6" },
];

/** A sister by key ("research") or name ("Electra"), any case; unknown or empty means Merope. */
export function resolveSister(s?: string | null): Sister {
  const q = (s ?? "").trim().toLowerCase();
  if (!q || q === MEROPE.key) return MEROPE;
  const hit = SISTERS.find((x) => x.key === q || x.name.toLowerCase() === q);
  // A renamed sister we don't know: keep the name, use Merope's light.
  return hit ?? { key: q, name: s!.trim(), color: MEROPE.color };
}
