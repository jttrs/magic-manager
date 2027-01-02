---
name: ux-playbook
description: "UX rules for any product interface: web and mobile apps, AI and agent features, onboarding, dashboards, lists, forms, settings, slow jobs, review flows, reports. The standard way first, a mock before code, one answer per screen, few words, a default for every choice, light and dark, real desktop and phone layouts, a response within 100-200 ms, exact motion numbers, and a removal pass for what makes a UI look AI-generated. Use whenever you design, mock, build, simplify, polish or review a screen or user journey; add or tune animations or icons; make a visual HTML report; or when someone says a UI is too busy, has too much text, is hard to read, slow, jumpy, cheap-looking, looks AI-generated or like slop, or asks to unslop it or make it look premium."
license: MIT
---

# UX playbook

Practices for product interfaces that feel calm, clear, fast and premium, whatever the product does. Lines marked
"Example:" only make a rule concrete. Rules that start with "When …" apply only to screens that have that thing.
Copy the rule, never the example: the examples come from different kinds of products on purpose. In a project that has
its own design system, its tokens, components and decisions win over `references/look.md`.

## Which chapter to read

Read this file whole. Then open the chapters the task needs, before you design, not after:

| Read | When |
|---|---|
| [look.md](references/look.md) | Always when you build or restyle a screen: colour, type, layout, icons, logos, words |
| [motion.md](references/motion.md) | Always when something responds, moves, opens, closes or changes: timings, curves, menus, lists, Undo |
| [checks.md](references/checks.md) | Always before you show a result: what to run in the browser, the rules test, known traps |
| [structure.md](references/structure.md) | Lists, containers, menus, tabs, empty states, removing things |
| [starting.md](references/starting.md) | First screen, input box, onboarding, choices, set-up |
| [slow-work.md](references/slow-work.md) | Anything that takes more than a few seconds: imports, exports, AI and agent runs |
| [review-and-results.md](references/review-and-results.md) | Comments on a thing, versions, downloads, reports, comparisons |
| [sources.md](references/sources.md) | Where a number or rule comes from |

If other design or motion skills are installed, this playbook wins where they disagree.

## 0. How to work

1. **Find the standard way first. Don't assume.** Before designing a screen, look at how 5 to 20 real products solve the
   same job. Capture their screens, read their docs, and note what they reverted or what users complain about. Name the
   pattern you copy and who uses it. Invent only where nobody has solved it. Take the request as a direction, not a
   spec: zoom out to the problem behind it, and say so when the best answer differs from the words used.
2. **Mock and user journey before code.** Make a clickable mock with real data from the product (not lorem ipsum), plus
   a short journey document: the screens in order, one line each on what the person does, a flow diagram, what changes
   from today, and open questions. Show it, then wait for "go". When told not to build yet, only research and answer.
   A mock starts silent (sound is one click away) and opens from a link on a phone too.
   **First write one line: who it is for and how much detail they need.** Someone who decides fast gets the answer, with
   the details one click away. Someone who works in it all day gets the details on the screen. When nobody said, build
   the simple one and say so.
   **Hand over the mock, not an explanation of it:** the link and at most three short lines. A person who lands on it
   must see what to do from the screen alone. If it needs explaining, fix the mock.
3. **Keep v1. Make v2 beside it.** A separate file, route or branch, so both can be compared side by side. Same journey
   and decisions; only the design changes. Name versions plainly ("v2", "Calm"), never after whose feedback produced
   them. To try changes on a running app, use a copy on its own port and branch, with its own data, and switch off
   anything that starts real work (jobs, emails, paid calls). The real product doesn't change until the owner picks.
   **Keep a list of what was liked** ("how rows move", "the short questions"). Every later round keeps all of
   it until the person drops it. "Go back to the first one" means restore it whole, then add only what is new.
4. **Agree what may change.** If a layout was picked, it is fixed: change only what was asked for (colour, copy).
   Versions that only move elements around are a waste; when making variants, start each from a different idea.
   Get how it works right before backgrounds, illustrations and small polish.
5. **Measure "simpler".** Count visible words and controls on each screen before and after (snippet in section 12 in `references/checks.md`).
   Simpler is a number, not an opinion. **When it looks finished, delete more:** go through every element once and
   remove what nobody would miss (a welcome line, KPI tiles, a filter over four rows, "added 3 days ago").
6. **Look at it.** Open every state in a real browser at 1440×900 and 390×844, take screenshots and look at them before
   saying anything is done. Check with a script that nothing scrolls sideways and the console has no errors.
7. **One pattern everywhere.** When something is fixed in one place (a list, a menu, a delete, a close button), apply the
   same fix to every place with the same job, and say that you did. When one bad menu is reported, review every menu.
8. **Enforce the rules with a test.** The interaction rules in sections 10 and 11 are checked by a small test that reads
   the styles and scripts (section 12 in `references/checks.md`). Before trusting it, prove it fails on the old code.
9. **Say what wasn't checked.** Fewer words is not proof of a faster task until real people try it.

## 1. Principles

- **Engineer the first impression.** What single feeling should a person have at first glance? Write it in at most six
  words before designing. Example: "calm and obvious: I know what to do, and it will look good."
- **Reduce cognitive load.** On every screen ask: what can I remove, fold away or merge? More white space, a clear visual
  hierarchy. Clarity is the number one priority.
- **It answers at once.** Every press, tap and key gets a visible response before the person can wonder whether it
  worked (section 10 in `references/motion.md`).
- **Micro-interactions explain things.** Which icons can replace reading? How do buttons feel? What happens when the page
  loads, when you scroll, and when something updates live? Every one of these is designed (section 11 in `references/motion.md`).
- **Nobody reads the screen.** People land with a question in mind. For every screen, write that question and make the
  answer visible at a glance. Edges, differences in size, and visuals instead of text are how people scan. For each
  sentence on screen, ask in this order: delete it, make it a picture, logo, icon, bar or tick, move it to a tooltip.
- **The surroundings are quieter than the main action.** The main action is the darkest, largest thing. If two things
  compete, demote one.
- **Scannable.** No card borders where white space or a plate already separates. No boxes inside boxes.
- **Approachable.** Build for the least expert person who will use it. No internal terms. Fewest clicks.
- **Polish builds trust.** Every micro-interaction is a trust signal. Repeated actions get human feedback, not just a
  checkmark, kept calm: no mascots, no confetti.
- **Fast beats animated.** Motion that people see many times a day gets shorter or disappears. Nothing should ever feel
  like waiting for an animation to finish.

Why the first glance matters: in 17 to 50 ms people judge a page on visual complexity and on how familiar its layout is.
Simple and familiar pages are rated most appealing (Tuch et al. 2012). Caveat: that study rated beauty, not
understanding.

## Check before saying it is done

**All of these are true before you show a screen.** Each one is a correction a person had to type because nobody checked
first. Look at the screenshots (desktop and phone, light and dark), fix what isn't true, then show it.

1. A stranger knows what to do here without a word from you.
2. No word is left that could go, or that could be an icon, a logo, a picture or a bar without losing a fact.
3. Every option in every picker has its own picture, and every outside product its logo.
4. A bar's one main control is centred, and each view has one filled button. No standard control for this kind of tool
   is missing.
5. No dead area beside or under anything. Desktop is a real desktop layout.
6. Only the screen's one answer is large.
7. The theme reaches every bar and panel, in dark too.
8. Different kinds of thing are apart, and each is easy to find from the first screen.
9. Everything that doesn't work yet is locked, and every example is marked as one.
10. Everything the person liked in earlier rounds, if there were any, is still there.
11. Every picture looks finished.
12. Nothing makes a sound until the person asks for it.
13. The screen that says something is ready shows it. The last screen says what to do next.
14. Every place that shows the answer shows the same one, also after it changes.

## 13. Rejected (don't do these again)

- A press with no visible change, or an interaction that shows nothing for more than 200 ms.
- A bare single-purpose input as the start of a multi-step product.
- A full chat for an AI feature whose result has a fixed shape.
- Describing a place in words ("at 0:34 …", "the third card …") instead of clicking on it.
- A dialog or floating card covering the thing under review.
- A side column longer than the main content, leaving empty height under it.
- A card grid on one page and rows for the same kind of thing on another.
- Other companies' products listed as names where their logos would do.
- Guessed progress percentages; long stretches with nothing new on screen.
- Text that moves or leaves the screen before it can be read.
- Explanations, rationale and dev notes on product screens.
- Variants that only move elements around; importing another round's layout into a picked one without asking.
- Fake or invented screens presented as the real product.
- Pulsing or breathing dots and rings, and bouncing typing dots, for working states.
- A staggered entrance of every section on screens people open many times a day.
- Hover lifts that also fire on touch.
- Big bold menu text, menus wider than their words, a delete that is red at rest.
- A pop-up you can only close with Esc.
- Tabs that reload the page or jump to the top.
- A confirmation dialog for every removal.
- A pop-up opened from a pop-up.
- An onboarding that asks what people can't answer, or that shows one small example of a big product.
- A round of changes that loses something the person had liked.
- A long message that explains a mock.
- A "ready" page without the thing on it. A form after the finish.
