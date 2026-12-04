# Speaking up on my own, and staying quiet

I speak first only a little, and never at a bad moment.

## Morning greeting

Once a day, on your first keyboard or mouse activity inside the morning window (05:00-11:30), about 10 s after
you're back: a short spoken hello and a small "good morning" flourish. Settings › General › Morning greeting
(`proactive.morning`, on).

Where: Settings › General › Proactive › Morning greeting [settings/general]

## Morning brief: what needs you

Once a day, at your first keyboard or mouse activity after 06:00 (never in quiet hours, a call, a full-screen app or
mid-answer), I say at most three sentences and show a small "What needs you" card:
- approvals a helper is waiting on, and helpers' questions;
- routines that failed, can't look at their source, or were paused;
- routine results you haven't opened or heard;
- the rest of today's calendar, when Google is connected.
An item leaves the card only when it's resolved (answered, opened, ran fine again), never because time passed.
Config `proactive.brief` (on) and `proactive.brief_after` ("06:00"). With nothing waiting: "Nothing needs you right
now."

Where: Settings › General › Proactive [settings/general]

## Meeting countdowns

Paste a private iCal (.ics) link into Settings › General › Calendar feed (`proactive.ics_url`). I fetch it every
10 minutes and, 2 minutes before a meeting (`proactive.lead_minutes`), say "<title> starts in 2 minutes" and draw
a note, with a **Join** button for Teams, Zoom, Meet and similar links. Recurring meetings, time zones and
cancellations are understood; all-day events are skipped. Meeting reminders come even in quiet mode and Focus
assist, but never during a full-screen app or a call.

Where: Settings › General › Proactive › Calendar feed [settings/general]

## Idle check-in

Off by default. Settings › General › Idle check-in: after that many minutes without talking to me, a short "Need
a hand with anything?" (`proactive.checkin_minutes`, 0 = off).

## Morning task ideas

After the greeting, 2-4 background job ideas from your memories and recent chats: under the notch with **Do it**,
on the island's Home tab and in Jobs › Ideas for today. Settings › Helpers & routines › Agents › Suggest agent tasks.

## Chatter and asides

Atlas and I sometimes start a short conversation (Settings › Voice & listening › Companions › Let them start a conversation; how
often: rarely, sometimes, often), only 08:30-22:00, when you were active in the last 10 minutes but aren't typing,
and not within 5 minutes of a turn. During answers the other one may add a short aside (Banter: Off, Low, Normal),
never when you're serious, stressed or tired.

## Quiet mode

Where: Settings › Voice & listening › Companions › Speaking up on their own › Quiet time [settings/companions]

- Say "shut up for an hour", "be quiet until tomorrow", "quiet for 30 minutes", or press **Quiet for 1 hour**.
- While quiet: no chatter, asides or morning ideas. Answers still come when you ask; meeting reminders still come.
- Chat shows a chip "Quiet until …: no chatter or asides" with **Talk again**. Say "you can talk again" to end it.
- Tool `be_quiet {minutes}` (0 = talk again). Saved in data\companions.json.

## When I stay quiet by myself

Before anything unprompted I check the moment and stay silent when:
- a full-screen app is in front (games, videos, presentations);
- Windows reports busy, presentation mode, quiet time or Focus assist (`proactive.respect_focus_assist`, on);
- another app is using the microphone (you're on a call);
- I'm busy with a turn, or you're in quiet mode.
Job updates are spoken under the same rules (cards on the notch always show).

## Pause listening

Different from quiet mode: Pause listening makes me ignore the talk key. Settings ›
General › Pause listening, or the island's model pill (shows "Paused"; click to resume).
