# Asset and UI-component credits

Every animation asset and copied UI component that ships in Merope, with its licence (CLAUDE.md section 7).
Libraries installed from npm keep their own licence files in `node_modules`; the ones the alive UI adds are listed
at the end.

## Animation assets

| file | asset | author | licence | changes |
|---|---|---|---|---|
| `apps/shell/public/rive/merope-orb.riv` | [AI Orb Mascot](https://rive.app/marketplace/28088-53050-ai-orb-mascot/) | aln.omrv (rive.app/@aln.omrv) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | Unchanged file; recoloured at runtime (SVG duotone filter, one tint per sister) and wired by Merope to its face states |

Credit line (also in the app's notices): "AI Orb Mascot" by aln.omrv, https://rive.app/marketplace/28088-53050-ai-orb-mascot/,
licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Recoloured / wired by Merope.

Not shipped (reference only): Vercel ai-elements Persona `.riv` files (no licence found for the files themselves) and
"Character Poses" by avocadenko (its pose-plus-pop pattern is copied in code, not the file).

## Copied UI components (shadcn-style, source in the repo)

| file | from | licence | changes |
|---|---|---|---|
| `apps/shell/src/components/ai-elements/shimmer.tsx` | vercel/ai-elements `packages/elements/src/shimmer.tsx` @ ca8be60 | Apache-2.0, Copyright 2023 Vercel, Inc. | import paths; gradient colour |
| `apps/shell/src/components/ai-elements/reasoning.tsx` | vercel/ai-elements `reasoning.tsx` @ ca8be60 | Apache-2.0, Copyright 2023 Vercel, Inc. | plain state instead of Radix useControllableState; React children instead of Streamdown; wording |
| `apps/shell/src/components/ai-elements/confirmation.tsx` | vercel/ai-elements `confirmation.tsx` @ ca8be60 | Apache-2.0, Copyright 2023 Vercel, Inc. | local state type instead of the `ai` package's ToolUIPart |
| `apps/shell/src/components/elevenlabs/orb.tsx` | elevenlabs/ui `apps/www/registry/elevenlabs-ui/ui/orb.tsx` @ 1909af6 | MIT, Copyright (c) 2025 Eleven Labs Inc. | local noise texture instead of a CDN PNG (no drei); `inverted` and `paused` props; Merope blurs and blends it into a BRAND-coloured sphere (`src/alive/VoiceOrb.tsx`) |

## npm libraries added for the alive UI (licence checked in node_modules)

| package | licence |
|---|---|
| @rive-app/react-canvas 4.42.0, @rive-app/canvas 2.57.0 | MIT |
| @assistant-ui/react 0.15.38 (+ @assistant-ui/core, store, tap, assistant-stream, assistant-cloud) | MIT |
| three 0.187.0, @react-three/fiber 9.8.2 | MIT |
| zod, zustand, react-textarea-autosize, safe-content-frame (assistant-ui dependencies) | MIT |
