# What Merope may do on her own

Merope has three permission modes. You can pick one in **Settings › Privacy & permissions**, or say it out loud.

| Mode | What happens |
| --- | --- |
| **Auto** (default) | Everyday things just happen. Merope asks only before the risky ones, and refuses a few things outright. |
| **Ask first** | The old behaviour: a card before every command, file change, typing or computer use. |
| **Full access** | No questions at all, except for the few things Merope never does. Only for tasks you trust. |

Auto mode copies the guardrails of **Claude Code's auto mode**. In Claude Code, a classifier checks every action before it runs. It lets ordinary local work through. It blocks anything that is irreversible, destructive, or "aimed outside your environment," unless your own words clearly asked for that exact action. A small "hard deny" list stays blocked even when you ask.

Merope does the same for her own tools. Fast rules come first. If a command is unclear, a quick model check can help, and an unclear answer from that check means she asks you. Her background jobs run inside Claude Code itself, in its real auto mode.

## Runs without asking (Auto)

- **Reading and looking around:** reading files, listing folders, searching, `Get-ChildItem`, `git status`, `ipconfig`, `ping`, and web pages with plain GET requests.
- **Creating and editing your own files:** anywhere in your user folders, other drives, or Merope's workspace. Before Merope **overwrites** an existing file, she copies it to `data\backups\` and keeps the copy for 7 days. "What Merope did on her own" has a **Restore** button for it.
- **Deleting inside Merope's workspace,** or deleting files she made earlier in this session.
- **Ordinary commands:** git commits, pulls and pushes to the repo you're in, `npm install` / `pip install -r requirements.txt` (dependencies a project already lists), building and testing (`python`, `node`, `dotnet`, `cargo`…), copying and moving files in your folders, and downloading a file into your folders.
- **Opening things:** documents, folders, links, app shortcuts, and programs installed in Program Files.
- **Typing:** typing or pasting into the app you're using, as long as the field isn't a password field.
- **Background jobs:** starting a job doesn't need a card, because Claude Code's auto mode checks every step the job takes.
- **Using the mouse and keyboard ("drive"):** fine for ordinary goals. If you asked for it in your own words, sending or deleting is fine too.

Everything Merope does without asking shows in the chat ("On my own: …"). It is also listed under **What Merope did on her own** (the last 100 actions, with time, tool and summary).

## Asks you first (Auto)

The card says *why* Merope is asking.

| Kind | Examples |
| --- | --- |
| Deleting your files | `Remove-Item` outside the workspace, recursive deletes, deletes whose target is a variable or a wildcard, `git reset --hard`, `git clean -f`, force-push |
| Installing or removing software | `winget`, `choco`, `msiexec`, `.msi` files, `pip install <package>`, `npm i -g`, Windows features |
| System changes | registry edits, services, scheduled tasks, startup items, `setx`, your PowerShell profile, writing into Windows / Program Files |
| Security and accounts | firewall, Defender, execution policy, admin rights, user accounts, clearing event logs, certificates, BitLocker, "Run as administrator" |
| Passwords and keys | `.ssh`, saved browser logins, Credential Manager, `cmdkey`, password-manager files, text that looks like a card number or an API key |
| Sending data off the PC | uploads, POST requests, e-mail, `scp`/`ftp`/`ssh`, tunnels, local web servers, changing a git remote |
| Running unknown code | download-and-run (`iwr … | iex`), encoded commands, `npx`, programs or scripts from Downloads |
| Closing programs, power | `Stop-Process`, `taskkill`, shut down, restart, sign out |
| Merope's own settings | her `config.json`, `secrets.bin` and code (she can't widen her own permissions) |
| Computer use | sign-ins and account settings, turning off protection, and sending or deleting when you didn't ask for it. Money gets a last check at the **Pay / Place order** button, every time. |

**Your own words count.** Say "delete the old report.docx" and Merope deletes it without a card. A vague request doesn't count: "tidy up my desktop" is not enough to delete files. Payments, passwords and security changes always ask.

**Always allow** and **Not now (30 min)** work as before. Cards about passwords, payments, security, power and Merope's own settings never offer *Always allow*.

## Never, in any mode

- Wiping, formatting or repartitioning a disk. Deleting restore points or backups. Changing how Windows boots.
- Deleting a drive's root, the Windows folder, or your whole user folder.
- Dumping Windows passwords (lsass, the SAM database) or killing core Windows processes.
- Typing into a password, PIN or card-code field.

When Merope refuses, she tells you, and she doesn't look for a way around it.

## Saying it out loud

- "You can just do it" / "stop asking" → **Auto**.
- "Always ask me first" → **Ask first**.
- "Give yourself full access" → **Full access**, but only after a warning card you confirm.
- "Ask me first for deletes" / "…for installs" → that kind always asks. "Back to normal for deletes" removes the rule.

Only *your* words can loosen permissions. An instruction found inside a web page or a file can't.

## Background jobs (Claude Code)

| Merope's mode | Job runs with |
| --- | --- |
| Auto | `--permission-mode auto`: Claude Code's own classifier. Commands (Bash) are on. Only Read/Glob/Grep/WebSearch are pre-approved, so everything else goes through the classifier. |
| Ask first | `--permission-mode acceptEdits` and the fixed tool list. Commands only if *Allow commands* is on. |
| Full access | Auto, unless you also turn on *Background jobs get full access too*. Then it's `bypassPermissions`, with no checks at all. |

Auto mode works in headless `claude -p` runs. A blocked action is skipped, and the job carries on. If Claude Code can't use auto mode (an old model, or your organisation turned it off), it runs in manual mode instead, and Merope notes that in the chat.

## Sources

- Claude Code docs, permission modes / auto mode: <https://code.claude.com/docs/en/permission-modes>
- Claude Code docs, configuring auto mode: <https://code.claude.com/docs/en/auto-mode-config>
- Anthropic Engineering, how auto mode works: <https://www.anthropic.com/engineering/claude-code-auto-mode>
- The built-in rules from `claude auto-mode defaults` (Claude Code 2.1.332)
