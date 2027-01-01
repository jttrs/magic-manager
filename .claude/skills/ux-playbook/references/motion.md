# Response, motion and interaction

## 10. Respond at once

Response is how soon something visibly changes after an input; duration (section 11.1) is how long that change then
takes. A 200 ms animation that starts at once feels fast; the same animation after a 300 ms stall feels broken.

| Within | The person sees | Why |
|---|---|---|
| 100 ms | the control reacts: pressed state, focus ring, the typed character, a tick in the checkbox | feels instant (Nielsen) |
| 200 ms | the result, or a stand-in for it: an optimistic update, a skeleton, the next screen's frame | Google's INP limit for a "good" interaction |
| 400 ms | the next screen is open and filling in | attention holds (Doherty threshold) |
| 1 s | if it isn't done: a spinner or skeleton says it is working | the flow of thought holds (Nielsen) |
| 10 s | counted progress and a way to leave and come back (section 5 in `slow-work.md`) | attention is lost (Nielsen) |

- **Optimistic when it almost always works.** A rename, a toggle, a reorder, a like, a removal with Undo: show the result
  at once and confirm in the background. If the server refuses, put it back and say so in a toast.
- **Paint first, work after.** Update the UI in the handler, then do the heavy part (yield to the browser before parsing,
  sorting or sending). Long work inside an event handler is the usual cause of a slow interaction.
- **One skeleton, in the shape of the final screen.** Never two in a row, and never "Nothing here yet" while the answer
  is still loading.
- **Nothing moves under the pointer.** Reserve the space of pictures, late content, hover and selected states (fixed
  aspect ratios, no change of font weight), so a button never slides away as someone goes to press it.
- **Never block input while waiting.** A busy button keeps its width and shows a spinner; the rest of the screen stays
  usable; nothing waits for an animation to finish.
- Measure it: section 12 in `checks.md`.

## 11. Motion and interaction

Every animation explains something: where a thing came from, where it went, what changed, or that the product heard
you. Animate `transform` and `opacity` only. Honour `prefers-reduced-motion` everywhere (11.13).

**The motion pass:** go through the screen once for feedback, state changes, navigation and guidance. Add motion where a
change is hard to follow, and remove motion that explains nothing. Common advice (also in other motion skills) and what
to use instead:

| Often advised | Use instead |
|---|---|
| Page load: staggered reveals, entrances of 500-800 ms | One 120 ms fade on screens people open often; choreograph only a first visit or a marketing page (11.1) |
| State changes 200-300 ms, layout 300-500 ms | 200 ms for a state change, 320 ms at most for layout (11.1) |
| Press 0.95 → 1; hover scale 1.02-1.05 | Press .97 (a big card .99); hover movement only with a mouse (11.2) |
| Curves quart, quint, expo | The curve tokens in section 8 in `look.md` |
| A pulse for loading or success | A spinner, a shimmer or the light sweep (11.3) |
| Confetti; floating loops on empty states | None: no confetti (section 1 of SKILL.md), no loops beyond 11.3 |

Also: a wrong form field shakes once (0.3 s) and says in
words what is wrong; a toggle slides in 200 ms; a dragged item lifts (a stronger shadow) over a visible place to drop.

**The snippets are plain CSS and JS to show the behaviour.** In a framework, keep the numbers and use its equivalent: a
component library's menu (Radix, Headless UI) already closes on Esc and on a press outside, so check that it does
instead of adding a handler; Motion's `layout` animations do FLIP (11.6); define the curves once as theme tokens
(Tailwind v4: `@theme { --ease-out: … }`).

### 11.1 Timing and curves

- **Durations:** 120 ms for feedback (press, a fade out), 200 ms for a state change (a menu opening, a toast, a tab's
  fill), 320 ms for layout (a row sliding, a page growing out of a row). UI motion is never longer than 320 ms.
  Allowed to be longer: a picture or video crossfading, a bar that shows real progress, and a few one-off moments (a
  click's ripple, a reveal on a first visit).
- **Exits are faster than entrances** (a toast comes in over 200 ms and leaves in 150 ms; an old page fades out in 120 ms
  while the new one fades in over 200 ms).
- **Curves are tokens** (section 8 in `look.md`), typed once in `:root`. JavaScript animations use one constant that mirrors
  `--ease-out`. Never `ease-in` (it makes UI feel slow), never bounce or elastic, never `transition: all`.
- **Nothing grows from nothing.** Never `scale(0)`: start from a visible size together with opacity (a small check from
  .6, a menu from .97, a card from .9 or more).
- **Frequency decides how much.** A screen people open many times a day gets one short fade (120 ms), not a staggered
  entrance of every section. Actions done from the keyboard don't animate. A first visit or a marketing page may
  choreograph once.

### 11.2 Press and hover

- **Press:** scale to .97 in 120 ms (a big card less, .99). Not .95 or lower.
- **Hover motion only with a mouse.** Lifts, slides and scales on hover sit inside
  `@media (hover: hover) and (pointer: fine)`, so a tap on a phone never leaves a card lifted. Colour changes may stay
  outside it.
- The primary button's arrow slides 3 px on hover (mouse only); hover darkens.
- A busy button keeps its width and shows a spinner.
- The focus ring is always visible on keyboard focus; menu rows show focus with their highlight fill (and an inset ring
  where the fill is not enough).

### 11.3 Working states: a sweep, not a pulse

- **No pulsing dots, breathing rings or bouncing typing dots.** They read as anxiety and never stop. The only loops
  allowed: a spinner, a skeleton's shimmer, a text caret's blink, and a slow light sweep across the words of the thing
  being worked on.
- The sweep sits on words that say what is happening: "Reading your message", the current step's name, "Working, 5 min".
  Dots and status icons stay still.

```css
@keyframes work-sheen { from { background-position: 100% 0; } to { background-position: 0 0; } }
.text-working { background: linear-gradient(90deg, currentColor 0%, currentColor 40%,
    color-mix(in oklab, currentColor 30%, transparent) 50%, currentColor 60%, currentColor 100%) 0 0 / 200% 100%;
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
  animation: work-sheen 2s linear infinite; }
@media (prefers-reduced-motion: reduce) { .text-working { animation: none; background: none; -webkit-text-fill-color: currentColor; } }
```

### 11.4 Menus

One row style for every menu in the product (row ⋯, header ⋯, "New …" pickers, account or project switchers):

- **Rows:** at least 32 px tall, 13 px medium text, an icon (15 px) or the item's mark (20 px) first, an optional second
  line in 12 px regular grey. Menu padding 4 px, 1 px between rows, 12 px corner radius (rows 8 px).
- **Width:** a "⋯" menu is as wide as its words (`width: max-content`, capped near 300 px). Pickers with a second line
  may have a minimum of about 200 px.
- **Opening:** from the button it belongs to (`transform-origin` at that corner), opacity 0 → 1 with scale .97 and 4 px
  up → rest, 200 ms ease-out. Closing is instant or faster than opening.
- **Destructive items are neutral at rest** (grey icon, ink text). Only while pointed at or keyboard-focused do the
  text and icon turn red, over an 8 % red fill. A menu full of red at rest shouts.
- **Closing:** a pointer press anywhere outside the open menu closes it, and so does Esc, which also returns focus to the
  menu's button. Use one global handler for every menu, not one per page or component (a per-page handler ends up
  attached to the wrong menu).
- A disclosure's chevron rotates 180° while it is open.

```js
document.addEventListener('pointerdown', (e) => document.querySelectorAll('details.menu[open]')
  .forEach((d) => { if (!d.contains(e.target)) d.open = false; }));
addEventListener('keydown', (e) => { if (e.key !== 'Escape') return; document.querySelectorAll('details.menu[open]')
  .forEach((d) => { d.open = false; if (d.contains(document.activeElement)) d.querySelector('summary').focus(); }); });
```

### 11.5 Tabs, filters and the nav

- **Switching a tab or filter on the same page happens in place:** no refetch (reuse the data the page loaded), no
  redraw of the header, no scroll to the top. Only the list under the tabs changes, as a moving list (11.6). The address
  follows (`history.pushState`) and the browser's Back works.
- **The current tab keeps its fill under the pointer.** Hover styles leave the current item out, for example
  `a.tab:not([aria-current="true"]):hover`. Otherwise a hover rule can beat the current style and leave white text on a
  light fill.
- **Main nav:** one pill slides to the current item (transform and width, 200 ms) instead of each item lighting up on its
  own.

### 11.6 Lists that move

When a list changes (a filter, a new item, a delete, a status that re-sorts), rows that stay slide to their new place,
new rows fade in where they land, removed rows leave quickly. The first paint of a list stays still. Past about 40 rows,
or with reduced motion, rows snap. Rows need a stable key (`data-k`). This is the FLIP technique (First, Last, Invert,
Play):

```js
// FLIP: measure, change the DOM, then animate each row from where it was
function flip(root, render) {
  const was = new Map([...root.querySelectorAll('[data-k]')].map((e) => [e.dataset.k, e.getBoundingClientRect().top]));
  render();
  const rows = [...root.querySelectorAll('[data-k]')]; if (REDUCED || !was.size || rows.length > 40) return;
  rows.forEach((e) => {
    const y = was.get(e.dataset.k), dy = y == null ? 0 : y - e.getBoundingClientRect().top;
    if (y == null) e.animate([{ opacity: 0, transform: 'translateY(-4px)' }, { opacity: 1, transform: 'none' }], { duration: 200, easing: EASE_OUT });
    else if (Math.abs(dy) > 1) e.animate([{ transform: `translateY(${dy}px)` }, { transform: 'none' }], { duration: 280, easing: EASE_OUT });
  });
}
```

### 11.7 Numbers

- A number that changes counts to its new value in 320 ms (ease-out), in tabular digits. A first paint shows it as is.
- Zero shows as "—"; an empty group shows no count (section 9 in `look.md`).

### 11.8 Into a page (drill-in)

Clicking a row grows its picture into the next page's main picture, so people see where they went. Use the View
Transitions API with one shared name (`view-transition-name: drill`) on the row's picture before, and on the page's
main picture after.

- Wait for the target to exist, at most about 1.2 s in total; rendering is held during the update callback, so wait with
  timers, not `requestAnimationFrame`.
- A video is black until its first frame: wait for `loadeddata` within the same cap, or it grows into a black box.
- The old snapshot keeps full opacity while it grows (`::view-transition-old(drill) { animation: none }`); two fades at
  once show a grey box. If the next page has no match (`:only-child`), the old picture just fades out in 120 ms.
- The rest of the page crossfades: old out in 120 ms, new in over 200 ms.
- No API, or reduced motion: plain navigation.

### 11.9 Hover cards

A name with more behind it (an item, a container, a person) shows a small card on hover: picture, status, last activity.

- Opens 300 ms after the pointer arrives, closes 300 ms after it leaves.
- An invisible bridge between the name and the card lets the pointer cross into the card without closing it.
- Esc and scrolling close it. Mouse only: no hover cards on touch. Never the only way to reach the information.

### 11.10 Undo instead of confirm

- **Removals that can come back:** hide at once, show a toast with Undo for 5 s, then do the removal for real. A newer
  toast commits the older one at once. If the removal fails, put the item back and say so.
- **Ask first** only when the removal stops running work or deletes a container with everything inside it; the dialog
  names what goes with it. Confirmation dialogs that appear for everything get clicked through without reading (NN/g).

```js
function undoable(msg, { hide, restore, commit }) {
  hide();
  toast(msg, { label: 'Undo', run: restore }, () => Promise.resolve().then(commit).catch((x) => { restore(); toast(x.message); }));
}
```

Known limit: closing the tab within the 5 s keeps the item (nothing was sent). Send it on `pagehide` if that matters.

### 11.11 Pop-ups and boxes

- Every box that pops up (a note bubble, a card, a sheet) has a visible close ×: about 28 px, grey, top-right, an
  aria-label ("Close note"). It does exactly what Esc does. The box's text is padded so it never runs under the ×.
- **Never a pop-up on a pop-up.** The second step happens inside the first box. Example: guests are typed into the
  event's own field as chips, not picked in another dialog.
- Esc is a shortcut, never the only way out. Phones have no Esc key, so the phone layout gets the same close.

### 11.12 Live updates

- New content cross-fades in; new items slide into their place (11.6).
- Things that play (previews, videos) never all play at once when several are on screen.
- Phone: the main content stays pinned while notes scroll.

### 11.13 Reduced motion

Read `matchMedia('(prefers-reduced-motion: reduce)')` once. Every JS animation (drill-in, lists, numbers, the nav pill)
checks it and jumps straight to the end state; every CSS loop (spinner aside) stops.
