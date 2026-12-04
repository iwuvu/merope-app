/** First-run / after-update gate for onboarding, and which "What's new" releases to show. */

export const LAST_SEEN_KEY = "merope.onboarding.lastSeenVersion";

interface Parsed {
  nums: number[];
  pre: string | null;
}

function parse(v: string): Parsed {
  const clean = v.trim().replace(/^v/i, "");
  const [main = "", pre] = clean.split("-", 2) as [string, string | undefined];
  const nums = main.split(".").map((n) => Number.parseInt(n, 10) || 0);
  while (nums.length < 3) nums.push(0);
  return { nums, pre: pre ?? null };
}

/** Semver-style compare: -1, 0, 1. A prerelease sorts before its release (1.4.0-dev < 1.4.0). */
export function compareVersions(a: string, b: string): number {
  const pa = parse(a);
  const pb = parse(b);
  for (let i = 0; i < Math.max(pa.nums.length, pb.nums.length); i++) {
    const d = (pa.nums[i] ?? 0) - (pb.nums[i] ?? 0);
    if (d !== 0) return d < 0 ? -1 : 1;
  }
  if (pa.pre === pb.pre) return 0;
  if (pa.pre === null) return 1;
  if (pb.pre === null) return -1;
  return pa.pre < pb.pre ? -1 : 1;
}

export type GateReason = "first_run" | "updated";

export function onboardingGate(lastSeen: string | null | undefined, current: string): { show: boolean; reason: GateReason | null } {
  if (!lastSeen) return { show: true, reason: "first_run" };
  if (compareVersions(current, lastSeen) > 0) return { show: true, reason: "updated" };
  return { show: false, reason: null };
}

export interface ReleaseLike {
  version: string;
}

/**
 * Releases to show in "What's new", newest first. First run: only the newest release ≤ current.
 * After an update: every release in (lastSeen, current].
 */
export function releasesToShow<R extends ReleaseLike>(releases: R[], lastSeen: string | null | undefined, current: string): R[] {
  const upToCurrent = releases
    .filter((r) => compareVersions(r.version, current) <= 0 || sameRelease(r.version, current))
    .sort((a, b) => compareVersions(b.version, a.version));
  if (!lastSeen) return upToCurrent.slice(0, 1);
  return upToCurrent.filter((r) => compareVersions(r.version, lastSeen) > 0);
}

/** 1.4.0-dev builds show the 1.4.0 notes. */
function sameRelease(release: string, current: string): boolean {
  return parse(release).nums.join(".") === parse(current).nums.join(".");
}

export interface KV {
  getItem(k: string): string | null;
  setItem(k: string, v: string): void;
}

export function readLastSeen(store: KV): string | null {
  try {
    return store.getItem(LAST_SEEN_KEY);
  } catch {
    return null;
  }
}

export function markSeen(store: KV, version: string): void {
  try {
    store.setItem(LAST_SEEN_KEY, version);
  } catch {
    /* storage may be unavailable; onboarding then shows again next launch */
  }
}
