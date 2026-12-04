# Agent computers (a Linux box for my sisters)

My sisters can work on a computer of their own instead of on your screen: a Linux machine on your home network (for
example an Ubuntu PC, or a Linux VM). Web, research, writing and shopping jobs go there, so a sister opening Chrome
never takes your mouse or covers your windows. You can watch her screen and step in whenever you like.

Jobs that need your desktop apps (WhatsApp, Teams, Outlook, Excel...), your own files or folders, or this PC itself
always stay on this PC, as before. With no box paired, everything runs on this PC.

Where: Settings › Helpers & routines › Where agents work [settings/boxes]

## One-time setup (on the Linux box)

You do this once per box. It needs a terminal on the box and sudo.

1. Copy Merope's folder to the box (a git clone or a copy of the `merope` folder both work).
2. In that folder run: `sudo bash scripts/box/install_linux_box.sh --name studio-box`
   (any short name in lower-case letters, digits and dashes). It installs what the box needs, creates its own user
   `merope-box`, starts two services, and opens only its own two ports (8765 for jobs, 6080 for the screen) to your
   home network; nothing outside your network can reach them. It never touches anything else on that machine (the
   studio on port 4747 included) and stops if one of its ports is taken. Running it again is safe.
3. At the end it prints the box's address and a **pairing code**, once. Keep that window open.
4. Sign Claude Code in for the box, once: run the command it prints
   (`sudo -u merope-box -H env HOME=/var/lib/merope-box/home /var/lib/merope-box/home/.local/bin/claude`), type
   `/login`, follow the link in any browser, then `/exit`. The box uses your Claude plan.

## Pairing (in Merope)

Settings › Helpers & routines › Where agents work › **Pair a Linux box**: type the name, the address and the pairing
code, then **Pair**. I check the box's certificate against the code, so nobody can stand in for it. The code is kept
in Merope's secrets, never in a settings file. To pair more boxes (another Linux VM later), run the install on each
one and pair it the same way; each box has its own name, address, code and its own "agents work here" switch.

Lost the code, or want a new one: on the box run `sudo /opt/merope-box/bin/merope-box pair` and pair again.

## Where agents work

- **Automatic** (default): web, research, writing and shopping jobs go to a ready box; everything else stays here.
- **This PC only**: nothing goes to a box.
- Per box: switch "Agents work here" off to keep a box paired but unused.

If a box is off or not answering when a job starts, I tell you and ask "Run it on this PC instead?". I never move it
here without asking. A job that was running on a box that went away is marked "didn't finish, may have been partly
done" and is never run again on its own: check what it did first, then retry.

## Watching and taking over

When a sister works on a box, the dock shows a small **Linux** badge on her face (**PC** when she works here). Say
"show me the box" or press **Watch** in the settings page: the box view opens with her face and her screen, live.

- **Take over**: she pauses and your mouse and keyboard go to the box. Press **Done** to give it back; she carries on.
- When she needs you (a sign-in, a captcha, a payment page) she says so, the box view opens by itself, and the card
  says "Sign in here, then say done". Do it on the box screen, then press **Done** or just say "done".

Sign-ins you make on the box stay in the box's own Chrome profile; they never come to this PC. The never-list, your
permits and the approval cards work exactly as here: when a sister on a box wants to do something that needs your
yes, the card shows up here.

## Unpair and remove

- Unpair: Settings › Where agents work › choose the box › **Unpair**. Its code stops working at once (on the box
  too, if it is reachable).
- Remove from the box: `sudo bash scripts/box/uninstall_linux_box.sh` (add `--keep-data` to keep its Chrome profile).
  It removes only what the install added.

## When something is off

The Help page's checks (Help › Something not working) have one row per box: ready, not answering, Claude not signed in, or no browser, with
a button that opens this page.
