# Third-party notices

Merope adapts ideas and small pieces of code from these open-source projects (MIT License unless noted):

- **Poinky** by tomyud1 (github.com/tomyud1/poinky), MIT. `merope/marksnap.py` ports its MarkSnapper
  (find-the-text matching and mark fitting), and the clean pen (`fx.ring_pts` / `fx.oval_pts`) follows its overlay style.
- **Clicky** by farzaa (github.com/farzaa/clicky), MIT; **OpenClicky** by jasonkneen (github.com/jasonkneen/openclicky),
  MIT; **clicky-windows** by Bitshank-2338, MIT. Studied for pointing, drawing and timing behaviour.
- **Suparagent** (formerly Open Duet), Apache-2.0. Portions from Suparagent, Apache-2.0: `merope/safety_floor.py`
  (modified from `backend/app/services/safety_floor.py`) and `merope/live_approval.py` (modified from
  `local_claude_runner.py`, `local_claude_stream.py`, `local_approval_broker.py`). Licence text:
  `merope/third_party/suparagent/LICENSE`; Suparagent's own notices (MIT portions it adapted):
  `merope/third_party/suparagent/NOTICES.md`.

Also from Suparagent (Apache-2.0): `merope/permits.py` is modified from `backend/app/computers/grants.py`
(one-use permits over a canonical key of the tool and its exact arguments).
`merope/memory_recall.py` is modified from `backend/app/services/memory_recall.py`, `memory_budget.py`,
`memory_entries.py`, `memory_proposals.py` and `agent_memory.py` (recall by shared words in front of the message,
archiving the oldest log items past a budget, lasting-statement detection, secret redaction).
`merope/fence.py` is modified from `backend/app/team/fence.py` and the `redact_secrets` part of
`backend/app/services/agent_memory.py` (outside text fenced before it reaches a sister's prompt). `merope/team.py`
imitates `backend/app/team/jobs.py` (delegate, resume once with all results) and `backend/app/team/setup.py` (a team
plan the user approves or undoes); no code copied there.
`merope/routine_schedule.py` is modified from `backend/app/services/routine_schedule.py` (weekday and cron schedules
in a time zone, next run, missed runs, plain-language summary; its own cron reader replaces APScheduler).

- **Nod** by n8n GmbH (github.com/n8n-io/nod), Apache-2.0, Copyright 2026 n8n GmbH. Portions from Nod:
  `merope/effects.py` (the side-effect ledger: the claim states of `src/server/vault-use.ts`, the interrupted-call text
  of `src/providers/pi/checkpoint.ts` and the owner-quote rule of `src/server/trust-basis.ts`, as behaviour in Python;
  one sentence verbatim) and `merope/proof.py` (the task's `doneWhen` from `src/server/tasks.ts`; three prompt
  sentences verbatim from `src/runtime/prompt.ts`). `merope/skill_checks.py` follows Nod's learned-skill rule of going
  stale after two failures in a row (`src/server/learned-skills.ts`); no code copied there. Changes are noted in each
  file's header. Licence text: `merope/third_party/nod/LICENSE`; Nod's NOTICE: `merope/third_party/nod/NOTICE`.
- **OpenHands** software-agent-sdk (github.com/OpenHands/software-agent-sdk), MIT, Copyright (c) 2026 OpenHands
  contributors. `merope/stuck.py` is adapted from `openhands/sdk/conversation/stuck_detector.py` (the drive's stuck
  detector). Licence text: `merope/third_party/openhands/LICENSE`.

Agent computers (`merope/box_agent`, `scripts/box/install_linux_box.sh`): these run on the user's own Linux box and
are installed there from Ubuntu's packages by the install script. Merope does not bundle or modify them:

- **noVNC** (github.com/novnc/noVNC), MPL-2.0 (https://mozilla.org/MPL/2.0/). Its unmodified `vnc.html` is served
  from the box and shown in the box view (`apps/shell/src/box/BoxView.tsx`) through a local relay.
- **websockify** (github.com/novnc/websockify), LGPL-3.0; **x11vnc**, GPL-2.0; **Xvfb** (X.Org), MIT/X11;
  **Openbox**, GPL-2.0; **Playwright MCP** (github.com/microsoft/playwright-mcp), Apache-2.0, fetched by npx on the box.
- Behaviour only, no code: box hand-off from Grok Bot; leases, fencing tokens and "uncertain, never replayed" from Nod.

Alive UI (the web shell, `apps/shell`; details in `assets/CREDITS.md`):

- **"AI Orb Mascot"** by aln.omrv (https://rive.app/marketplace/28088-53050-ai-orb-mascot/), licensed CC BY 4.0
  (https://creativecommons.org/licenses/by/4.0/). Shipped as `apps/shell/public/rive/merope-orb.riv`; recoloured /
  wired by Merope (runtime tint per sister, driven by Merope's face states).
- **ai-elements** by Vercel (github.com/vercel/ai-elements), Apache-2.0, Copyright 2023 Vercel, Inc.
  `apps/shell/src/components/ai-elements/{shimmer,reasoning,confirmation}.tsx` are modified copies (changes noted
  in each file's header). Licence: http://www.apache.org/licenses/LICENSE-2.0
- **ElevenLabs UI** (github.com/elevenlabs/ui), MIT, Copyright (c) 2025 Eleven Labs Inc.
  `apps/shell/src/components/elevenlabs/orb.tsx` is a modified copy of its Orb.
- **assistant-ui** (github.com/assistant-ui/assistant-ui), MIT; **Rive runtime** (`@rive-app/react-canvas`), MIT;
  **three.js** and **@react-three/fiber**, MIT. Used as npm packages.

MIT License text (applies to the MIT portions above):

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation
    the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
    to permit persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of
    the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO
    THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
    TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
