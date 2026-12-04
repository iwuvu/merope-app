import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, CheckCircle2, ExternalLink, Loader2, RefreshCw, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { getCurrentWebviewWindow } from "@tauri-apps/api/webviewWindow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Command, CommandGroup, CommandItem, CommandList, CommandShortcut } from "@/components/ui/command";
import { cn } from "@/lib/utils";
import { inTauri, invokeSafe, isMac, openExternal } from "@/lib/tauri";
import { useConnection } from "@/rpc/react";
import { PROMPT_SEND, type PreflightCheck } from "@/rpc/types";
import { Pill } from "@/pill/Pill";
import { initialTelemetry, type TelemetryState } from "@/pill/telemetry";
import { tierBadgeClass } from "@/palette/filter";
import pkg from "../../package.json";
import { appVersion } from "./startup";
import { CHANGELOG, type Release } from "./changelog";
import { markSeen, readLastSeen, releasesToShow } from "./versionGate";
import { startTour } from "./tour";
import { checkLabel, platformPermission } from "./checks";

const STEPS = ["Welcome", "Permissions", "What's new", "Tour"] as const;

const DEMO_PILL: TelemetryState = {
  ...initialTelemetry,
  active: true,
  haloState: "executing",
  tier: 3,
  step: 3,
  of: 5,
  label: "Writing the message",
};

export function OnboardingView({ onClose }: { onClose?: () => void }) {
  const { client } = useConnection();
  const [step, setStep] = useState(0);
  const [version, setVersion] = useState(pkg.version);
  const [lastSeen] = useState(() => readLastSeen(localStorage));
  const [checks, setChecks] = useState<PreflightCheck[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);

  useEffect(() => void appVersion().then(setVersion), []);

  const releases = useMemo(() => {
    const r = releasesToShow(CHANGELOG.releases, lastSeen, version);
    return r.length ? r : CHANGELOG.releases.slice(0, 1);
  }, [lastSeen, version]);

  // Only called from event handlers / callbacks (never synchronously inside an effect).
  const runPreflight = useCallback(() => {
    setChecking(true);
    setCheckError(null);
    client
      .request<PreflightCheck[]>("preflight.run", undefined, 10000)
      .then((r) => setChecks(Array.isArray(r) ? r : []))
      .catch(() => setCheckError("Merope couldn't run the checks. Re-check in a moment."))
      .finally(() => setChecking(false));
  }, [client]);

  const goTo = useCallback(
    (i: number) => {
      const next = Math.max(0, Math.min(STEPS.length - 1, i));
      setStep(next);
      if (next >= 1 && checks === null && !checking) runPreflight();
    },
    [checks, checking, runPreflight],
  );
  // Palette "What's new" / "Check permissions" jump straight to a step.
  useEffect(() => {
    if (!inTauri()) return;
    let un: (() => void) | undefined;
    let disposed = false;
    void getCurrentWebviewWindow()
      .listen<number>("merope:onboarding-goto", ({ payload }) => goTo(payload))
      .then((u) => (disposed ? u() : (un = u)));
    return () => {
      disposed = true;
      un?.();
    };
  }, [goTo]);

  const finish = useCallback(() => {
    markSeen(localStorage, version);
    if (onClose) onClose();
    else void invokeSafe("hide_window", { label: "onboarding" });
  }, [onClose, version]);

  const tryNow = (prompt: string, action_id: string, extra?: Record<string, unknown>) => {
    setSent(prompt);
    const params = { action_id, params: { text: prompt, ...(action_id === PROMPT_SEND ? {} : extra) } };
    client.request("palette.run", params).catch((e) => console.warn("[onboarding] try-now failed", e));
  };

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#09090B] text-core">
      <header data-tauri-drag-region className="flex h-11 shrink-0 items-center gap-2 border-b border-white/5 px-4">
        <Sparkles className="size-4 text-starlight" data-tauri-drag-region />
        <span className="text-[13px] font-semibold" data-tauri-drag-region>
          Merope {version}
        </span>
        <ol className="ml-4 flex items-center gap-1.5" data-tauri-drag-region>
          {STEPS.map((s, i) => (
            <li key={s}>
              <button
                onClick={() => goTo(i)}
                className={cn("rounded-full px-2 py-0.5 text-[11px] transition-colors", i === step ? "bg-white/10 text-core" : "text-mist/50 hover:text-mist")}
              >
                {i + 1}. {s}
              </button>
            </li>
          ))}
        </ol>
        <Button variant="ghost" size="icon" className="ml-auto size-7" onClick={finish} aria-label="Close">
          <X />
        </Button>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-7 py-6">
        <AnimatePresence mode="wait">
          <motion.section key={step} initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -12 }} transition={{ duration: 0.2 }}>
            {step === 0 && <Welcome updated={!!lastSeen} />}
            {step === 1 && <Preflight checks={checks} checking={checking} error={checkError} onRecheck={runPreflight} />}
            {step === 2 && <WhatsNew releases={releases} checks={checks} onTry={tryNow} sent={sent} />}
            {step === 3 && <TourStep />}
          </motion.section>
        </AnimatePresence>
      </main>

      <footer className="flex h-14 shrink-0 items-center gap-2 border-t border-white/5 px-5">
        <Button variant="ghost" size="sm" onClick={finish} className="text-mist/60">
          Skip
        </Button>
        <div className="ml-auto flex gap-2">
          {step > 0 && (
            <Button variant="outline" size="sm" onClick={() => goTo(step - 1)}>
              Back
            </Button>
          )}
          {step < STEPS.length - 1 ? (
            <Button size="sm" onClick={() => goTo(step + 1)}>
              Next
            </Button>
          ) : (
            <Button size="sm" onClick={finish}>
              Done
            </Button>
          )}
        </div>
      </footer>
    </div>
  );
}

function Welcome({ updated }: { updated: boolean }) {
  return (
    <div className="max-w-[560px]">
      <h1 className="text-[22px] font-semibold tracking-tight">{updated ? "Merope has been updated." : "Hi, I'm Merope."}</h1>
      <p className="mt-3 text-[14px] leading-relaxed text-mist/85">
        I do things on your computer for you. I always try the surest way first: an app's own API, then a connector, then the app's
        controls, and only then what I can see on screen.
      </p>
      <ul className="mt-5 space-y-2.5 text-[13px] text-mist/85">
        <li>• A soft light frames the window I'm working in, so you always know where I am.</li>
        <li>• A small pill shows each step in plain words. Press Esc to stop me at any time.</li>
        <li>• Before anything leaves your computer or can't be undone, I ask first.</li>
        <li>• If you move the mouse or type, I step aside until you're done.</li>
      </ul>
      <p className="mt-6 text-[12px] text-mist/50">Next, a quick check that I have the permissions I need.</p>
    </div>
  );
}

function Preflight({ checks, checking, error, onRecheck }: { checks: PreflightCheck[] | null; checking: boolean; error: string | null; onRecheck: () => void }) {
  const failing = checks?.filter((c) => !c.ok && !c.optional).length ?? 0;
  return (
    <div>
      <div className="flex items-center gap-3">
        <h2 className="text-[18px] font-semibold">Permissions and setup</h2>
        <Button variant="outline" size="xs" className="ml-auto" onClick={onRecheck} disabled={checking}>
          {checking ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-check
        </Button>
      </div>
      <p className="mt-1 text-[13px] text-mist/70">
        {checks === null
          ? "Checking…"
          : failing === 0
            ? "Everything Merope needs is in place."
            : `${failing} ${failing === 1 ? "thing needs" : "things need"} your attention. Fix it, then re-check.`}
      </p>
      {error && <p className="mt-3 text-[12px] text-red-300">{error}</p>}
      <ul className="mt-4 flex flex-col gap-2">
        {(checks ?? []).map((c) => (
          <li key={c.check} className={cn("rounded-xl border px-3.5 py-2.5", c.ok ? "border-white/5 bg-white/[0.02]" : "border-amber-400/25 bg-amber-400/[0.04]")}>
            <div className="flex items-center gap-2.5">
              {c.ok ? <CheckCircle2 className="size-4 shrink-0 text-emerald-300" /> : <AlertCircle className="size-4 shrink-0 text-amber-300" />}
              <span className="flex-1 text-[13px]">{checkLabel(c)}</span>
              {!c.ok && c.optional && <span className="text-[10.5px] text-mist/50">optional</span>}
              {!c.ok && c.deeplink && (
                <Button size="xs" variant="secondary" onClick={() => void openExternal(c.deeplink!)}>
                  Open Settings <ExternalLink />
                </Button>
              )}
            </div>
            {!c.ok && c.fix_hint && <p className="mt-1.5 pl-6.5 text-[12px] leading-snug text-mist/75">{c.fix_hint}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}

function WhatsNew({ releases, checks, onTry, sent }: { releases: Release[]; checks: PreflightCheck[] | null; onTry: (prompt: string, actionId: string, extra?: Record<string, unknown>) => void; sent: string | null }) {
  const mac = isMac();
  const status = (id: string) => checks?.find((c) => c.check === id);
  return (
    <div className="flex flex-col gap-5">
      {releases.map((r) => (
        <div key={r.version}>
          <div className="flex items-baseline gap-2">
            <h2 className="text-[18px] font-semibold">What's new in {r.version}</h2>
            <span className="text-[11px] text-mist/50">{r.date}</span>
          </div>
          <p className="mt-1.5 text-[13.5px] leading-relaxed text-mist/85">{r.summary}</p>

          {r.permissions.some((p) => platformPermission(p, mac)) && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-[11px] text-mist/50">Needs:</span>
              {r.permissions
                .filter((p) => platformPermission(p, mac))
                .map((p) => {
                  const s = status(p);
                  return (
                    <Badge
                      key={p}
                      variant="outline"
                      className={cn("rounded-full text-[10.5px]", s === undefined ? "text-mist/60" : s.ok ? "border-emerald-400/30 text-emerald-200" : "border-amber-400/40 text-amber-200")}
                    >
                      {s ? (s.ok ? "✓ " : "! ") : ""}
                      {checkLabel({ check: p, ...(s?.label ? { label: s.label } : {}) })}
                    </Badge>
                  );
                })}
            </div>
          )}

          <h3 className="mt-5 text-[12px] font-medium tracking-wide text-mist/60 uppercase">Try this now</h3>
          <div className="mt-2 grid grid-cols-2 gap-2">
            {r.try_this_now.map((t) => (
              <button
                key={t.label}
                onClick={() => onTry(t.prompt, t.action_id, t.params)}
                className="group rounded-xl border border-white/10 bg-[#111113] p-3 text-left transition-colors hover:border-starlight/40 hover:bg-white/[0.03]"
              >
                <div className="text-[13px] font-medium text-core">{t.label}</div>
                <div className="mt-1 line-clamp-2 text-[11.5px] text-mist/65">“{t.prompt}”</div>
              </button>
            ))}
          </div>
          {sent && <p className="mt-2 text-[12px] text-starlight">Sent to Merope: “{sent}”. Watch the halo.</p>}

          {r.highlights && r.highlights.length > 0 && (
            <div className="mt-5 grid grid-cols-2 gap-2">
              {r.highlights.map((h) => (
                <Card key={h.title} className="gap-1.5 rounded-xl py-3">
                  <CardHeader className="px-3.5">
                    <CardTitle className="text-[12.5px]">{h.title}</CardTitle>
                  </CardHeader>
                  <CardContent className="px-3.5">
                    <CardDescription className="text-[11.5px] leading-snug">{h.text}</CardDescription>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function TourStep() {
  const [touring, setTouring] = useState(false);
  const mod = isMac() ? "⌘" : "Ctrl";
  return (
    <div>
      <div className="flex items-center gap-3">
        <h2 className="text-[18px] font-semibold">A quick look around</h2>
        <Button
          size="sm"
          className="ml-auto"
          disabled={touring}
          onClick={() => {
            setTouring(true);
            startTour(() => setTouring(false));
          }}
        >
          Start the tour
        </Button>
      </div>
      <p className="mt-1 text-[13px] text-mist/70">These are previews. The real ones appear when Merope works.</p>

      <div className="mt-6 flex justify-center">
        <div id="tour-pill">
          <Pill t={DEMO_PILL} forceVisible idPrefix="tour-pill" onStop={() => {}} onGate={() => {}} />
        </div>
      </div>

      <div id="tour-palette" className="mx-auto mt-6 w-[460px]">
        <Command shouldFilter={false} className="rounded-2xl border border-white/10 bg-[#111113]">
          <div className="flex h-10 items-center gap-2 border-b border-white/10 px-3 text-[13px] text-mist/50">
            Type a command or ask Merope…
            <kbd className="ml-auto rounded border border-white/10 px-1.5 text-[10px]">{mod}+Shift+K</kbd>
          </div>
          <CommandList>
            <CommandGroup heading="Skills">
              {[
                { verb: "Send", label: "WhatsApp message", tier: 2 as const },
                { verb: "Write", label: "Shopping list in Notepad", tier: 3 as const },
              ].map((a) => (
                <CommandItem key={a.label} value={a.label} className="gap-2.5 py-2">
                  <span className="flex-1">
                    <span className="font-semibold">{a.verb}</span> <span className="text-mist/80">{a.label}</span>
                  </span>
                  <Badge variant="outline" className={cn("h-5 rounded-full px-1.5 font-mono text-[10px]", tierBadgeClass(a.tier))}>
                    T{a.tier}
                  </Badge>
                </CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Merope">
              <CommandItem value="record" className="gap-2.5 py-2">
                <span className="flex-1">
                  <span className="font-semibold">Record</span> <span className="text-mist/80">A new skill (show me once)</span>
                </span>
                <CommandShortcut>{mod}+Shift+R</CommandShortcut>
              </CommandItem>
            </CommandGroup>
          </CommandList>
        </Command>
      </div>
    </div>
  );
}
