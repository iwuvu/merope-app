# Drawing and pointing

I answer with light on your screen: my star flies to what I mean, and I draw marks that snap to the real controls.

## The star cursor

A small four-point sparkle next to your pointer (16 DIP), in your colour (Settings › Look & cursor › Cursor, starlight #9DB8FF by
default). It twinkles at rest, breathes with your voice while you talk, shows my six sisters circling while I
think, pulses while I speak, and hops with a puff of stardust when I start or finish something. When I point it
flies to the target on an arc and leaves a stardust trail.

- Hide it until I point: Settings › Look & cursor › Cursor › Hide the floating cursor.
- Shake the mouse and it lets go for a few seconds (Shake to detach).
- Job updates can appear as a short note beside it (Show updates beside the cursor).

Where: Settings › Look & cursor › Cursor › The floating star [settings/cursor]

## Marks I can draw

Each mark belongs to the sentence I'm saying and appears when that line is spoken:
- **ring** around a thing, **box** / frame, **point** (an orbiting click ring; clicking inside it counts),
  **arrow** / line / underline, **highlight** (a gold wash), **text** label.
- **note**: a sticky note, tilted, in my handwriting when Handwritten notes is on.
- **button**: a real clickable pill (open a link, or ask a question); unanswered buttons time out after 90 s.
- **chart**: a bar or line chart on a night panel, the largest value in gold, up to 16 values.
- **figure**: a 3D model (below).

Marks snap to the real button or field under them (Snap to real controls, `vision.snap_to_controls`), so rings
hug the actual control. Apps that draw their own UI (games, Godot) have nothing to snap to.

## Colours

Every distinct thing I point at in one turn gets its own colour, in order: your colour, nebula cyan #52D6FF, rose
#FF8FB3, mint #7BE0B5, light violet #B9A6FF. Marks on the same target share its colour (an arrow and its label).
Gold #FFC95C is only for the one most important mark of a turn. A mark may also carry its own colour. Colours start
over after Clear or when the screen is empty. Config `overlay.multi_color` (on, no settings row).

## 3D figures

I can draw a 3D model that grows in part by part with my words and turns slowly: presets atom, solar (solar
system), molecule (methane), dice, globe, dna, gear (gear train), arrows (vector field), house, tree, cup, spring,
or built from parts (box, sphere, cylinder, cone, torus, capsule, tube, lathe, pipe, spring, gear, extrude, poly,
blob, surface, arrow…) with materials (steel, glass, wood, gold, glow…), motions (spin, bob, orbit, path, pulse),
labels and a small readout card. Two looks: studio (realistic light) and illustrated (marker colours, hatching,
ink outline). Later sentences can add parts, move the camera or add labels to the same figure. My own software
renderer draws them (merope/fx3d.py), at most 3200 triangles, and stops repainting when nothing moves.

Ask: "draw a 3D atom", "show me the solar system in 3D", "draw a gear train and label the parts".

## Scroll follow

When you scroll while marks are on screen, they follow what they point at: the overlay watches for the wheel,
PgUp/PgDn, arrows, space, Home/End and scrollbar drags, compares the screen under the marks before and after, and
glides each group of marks to its new place. A group over something that didn't move (a sidebar) stays; a group
whose content scrolled out of view fades out. Config `overlay.scroll_follow` (on, no settings row).

## Clear, and how long marks stay

- Marks fade 12 s after I stop talking (Settings › Look & cursor › Cursor › Clear drawings after, 4-60 s).
- The **Clear** pill under the notch (only while something is drawn) erases everything.
- Esc erases drawings too (and stops speech and the turn).
- Each drawing is also saved in Chat as "Drew N marks"; click it to see it large.
- Walkthroughs show one step at a time: a new step clears the last one's marks but keeps the small numbered badges.
- While I explain with a picture, at most 3 spoken beats of marks stay; older ones fade. If my marks would cover more
  than about a third of the screen, the oldest beat fades too. Cards, figures, badges and anything marked to keep stay.

Where: Settings › Look & cursor › Cursor › Drawings › Clear drawings after [settings/cursor]

## Captions and the bubble

What I say appears as captions at the bottom of the screen, word by word (Settings › Voice & listening › Voice › Captions while Merope
talks). The bubble beside the star is only for short pointing labels and job updates.

Where: Settings › Voice & listening › Voice › Speaking › Captions while Merope talks [settings/voice]

## Sounds

A soft pencil sound while I draw (Drawing sounds) and glass-bell chimes (Chimes), both on Settings › Voice & listening › Voice ›
Sounds.

## Driving the mouse and keyboard

For "do it for me" requests I can drive: one screenshot per step, one action (click, type, keys, scroll), each
click shown first (0.7 s preview). It stops when done, after max steps (up to 20), on Esc, after 3 failures in a
row, or when you move the mouse. It asks first unless the goal is ordinary in Auto mode; sign-ins, account
settings, sending, deleting and payments get extra checks.

- **Never-list:** I never drive terminals and shells, script editors, password managers, the system settings or my
  own window. When a task needs one I don't give up: a "Your turn" card says which step to do, and I carry on from
  the screen as it is afterwards.
- **Sign-in, captcha and code screens** are handed to you the same way and never sent to the model; I pick up by
  myself once they're gone.
- **Going round in circles:** the same action 3 times, a screen that doesn't change after 3 tries, or going back
  and forth, and I stop and ask: "I'll show you", "Try a different way" or "Stop".
- **Taking over:** grab the mouse or keyboard and I pause ("You're leading — I'm watching"); after about 4 s of
  stillness I save what you showed me and carry on.
- **Walkthroughs move when you click:** in "show me how" walkthroughs I ring the real control; click it and the next
  step comes by itself (after 2 minutes I say to take your time; after 10 I let it go). "Next" works too.
