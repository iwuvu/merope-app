import data from "../../../../CHANGELOG_ONBOARDING.json";

export interface TryThisNow {
  label: string;
  prompt: string;
  action_id: string;
  params?: Record<string, unknown>;
}
export interface Highlight {
  title: string;
  text: string;
}
export interface Release {
  version: string;
  date: string;
  summary: string;
  permissions: string[];
  try_this_now: TryThisNow[];
  highlights?: Highlight[];
}
export interface ChangelogOnboarding {
  schema_version: 1;
  releases: Release[];
}

/** Bundled at build time from merope/CHANGELOG_ONBOARDING.json (validated by protocol/changelog-onboarding.schema.json in tests). */
export const CHANGELOG = data as ChangelogOnboarding;
