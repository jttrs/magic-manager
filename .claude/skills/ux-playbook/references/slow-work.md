# Slow work

## 5. Slow work: show it being made

For anything that takes longer than a few seconds: imports, uploads, exports, builds, AI and agent runs.

- **Split the work so the first result comes fast.** Context (once) → draft (fast, rough, nothing expensive) → finish
  (only after the person says it is good). A step can be skipped when its result already exists. A long wait before
  anything visible is the biggest UX problem slow work has.
- **The stage shows the newest real thing**, in this priority: the live result itself (a page, a document, a table, a
  chart, a video), else the live screen of whatever does the work, else the plan, else the list of actions taken.
  Something changes on screen every few seconds; minutes with nothing new is a bug.
- **The live result is the real thing, not a fake:** the same page or file the final uses, reloaded as it changes. A new
  version loads hidden and swaps in only when it loads cleanly (an "Updated" chip); a half-written change never replaces
  a working one. Say what it is: "Live draft, not the final".
- **Content the product generates (pages, HTML, scripts) runs on its own origin or in a sandboxed iframe** behind an
  unguessable link, never on the app's origin.
- **Progress is counted, never guessed:** "312 / 816 rows", "Page 4 of 12", "Attempt 2 of 3". No % bars that stall at
  97-99 %. Numbers in tabular digits so they don't jitter, and they count to each new value (section 11.7 in `motion.md`).
- **Steps as a row of icons with one word each.** A finished step fills its line, turns into a check and goes quiet. The
  current step's name carries a slow light sweep (section 11.3 in `motion.md`); no breathing ring, no pulsing dot. Green is only for
  what is live now. One status line under the stage.
- **When it needs the person:** the step turns dark with a hand icon, the stage pauses and dims, and the "Needs you" card
  sits where the eye already is (on the paused stage on desktop, right under it on a phone). Check in the browser that
  it is fully in view. The tab title becomes "(1) Needs you", the favicon gets a badge, and a notification goes
  out where the person gets them.
- **Let them leave:** a status pill in the header ("Working, 12 min") and one line: "We'll tell you when it's ready".
  If the stage scrolls out of view, a small "Working, 5 min ↑" pill brings them back.
- **Pin a spot while it runs:** clicking the live result pins that place (and, for media, that moment) and prefills a
  note with it ("Pricing section, second card:", "At 20.3 s, top left:").
- **Fixing reuses the making screen**, with the person's notes as the steps.
- **When an AI agent does the work and the result has a fixed shape, use a guided page, not a chat.** Picking,
  approving and downloading are one click each; in a chat each would be typing. The person types in only three places,
  each attached to what it is about:
  1. the start box (section 3 in `starting.md`);
  2. notes on the result (section 6 in `review-and-results.md`);
  3. one "Tell the agent…" line during the run, which the agent reads between steps without stopping (Devin: "this won't
     interrupt its work"). The agent's questions and the person's answers appear in the step list where they happened.
