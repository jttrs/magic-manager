# Checks

## 12. Checks to run

Drive every flow with Playwright at 1440×900 and 390×844: 0 console errors, no horizontal scroll, the "Needs you" card
fully in the viewport, every state reached, a menu open on a phone. Take screenshots and look at them. Re-run the measure
and report v1 → v2 per screen.

```js
// visible words, words above the fold, visible controls; root = the screen's container, exclude = mock-only chrome
const measure = (root, exclude) => {
  const vis = (el) => el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  let words = 0, fold = 0; const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) {
    const el = w.currentNode.parentElement; if (!el || el.closest(exclude) || !vis(el)) continue;
    const n = w.currentNode.textContent.trim().split(/\s+/).filter((x) => /\w/.test(x)).length; if (!n) continue;
    const r = document.createRange(); r.selectNodeContents(w.currentNode); const b = r.getBoundingClientRect(); if (!b.width && !b.height) continue;
    words += n; if (b.top < innerHeight && b.bottom > 0) fold += n;
  }
  const ctrls = [...root.querySelectorAll('button, input:not([type=file]):not([type=checkbox]), textarea, a[href], [contenteditable=true]')]
    .filter((el) => !el.closest(exclude) && vis(el) && el.getBoundingClientRect().width > 0);
  return { words, fold, controls: ctrls.length };
};
```

For scale: this method took one product from 436 to 174 visible words across 5 screens (start 59 → 20, set-up
158 → 52) and from 38 to 25 controls.

**Responsiveness.** While the run clicks through, record each interaction's latency with the Event Timing API
(`new PerformanceObserver(…).observe({ type: 'event', buffered: true, durationThreshold: 16 })`, the longest
`entry.duration` per `interactionId`) or with the web-vitals library's `onINP` and `reportAllChanges: true`. Every main
interaction stays at or under 200 ms, also with the CPU slowed 4× (DevTools, or CDP
`Emulation.setCPUThrottlingRate`), because people's devices are slower than yours.

**The rules test.** A test (for example `node --test`) that reads the styles and scripts and fails when:

1. a `cubic-bezier` is typed outside `:root` (JS: only the one mirror constant), or `ease-in` is used;
2. `transition: all` or `scale(0)` appears;
3. a duration is over 320 ms, outside a named allow-list (media crossfades, progress fills, one-off moments); the same
   for `element.animate()` durations;
4. an infinite animation is not one of the allowed loops (spinner, shimmer, sheen, caret), or a `pulse`, `ping`,
   `breathe`, `bob` or `ring` keyframe exists;
5. a `:hover` rule moves something (`transform`, `translate`, `scale`, `rotate`) outside the hover-capable media query;
6. a press (`:active`) scales below .97;
7. an `animation` names a keyframe that doesn't exist (a renamed keyframe silently stops every animation that used it);
8. reduced motion doesn't stop the sheen, or a JS animation function doesn't check the reduced-motion flag;
9. visible text joins words with "·" or "|", or CSS sets `text-transform: uppercase`;
10. a sparkle icon, a coloured `border-left`, a glow (`box-shadow` with no offset and a large blur) or a gradient outside
    a named allow-list (the sheen, the shimmer, a scrim over a picture) appears.

Parse the CSS into rules with their enclosing `@media` (a 15-line brace-stack parser is enough). In utility-class code
and animation-library props, check the same rules on the class names and props: `transition-all`, `ease-in`,
`duration-*` over 320, `scale-0`, `animate-pulse`, `animate-ping`, `animate-bounce` (a skeleton uses a shimmer, not a
pulse), `active:scale-*` below 97, and hover movement (Tailwind v4's `hover:` already sits inside `(hover: hover)`;
v3's doesn't). Then check the test on the old code: it must fail there, or it proves nothing.

**Interaction checks in the browser** (Playwright, assertions, not only screenshots):

- Menus: computed font size 13 px and row height 32 px or more; the delete is not red at rest and red while hovered; a
  click outside and Esc both close it; it has an open animation (`getAnimations()` is not empty right after opening).
- Tabs: count the API requests during a switch (expect 0); keep a reference to the header element and check it is the
  same node after; scroll down first in a short viewport (520 px) and check `scrollY` is unchanged; the URL changed;
  Back works.
- Drill-in: screenshot mid-transition; there must be no grey or black box.
- Pop-ups: the × closes the box and saves nothing.
- When checking against real data, block writes (route interception that aborts POST, PUT and DELETE) and assert that
  nothing was sent.

Traps seen in practice:

- A state class colliding with a component class (a step state `.now` picked up another component's `.now` styles).
- One data attribute used for two jobs (`data-i` for icons and for list items) breaks a selector: one name per job.
- Flex `gap` splitting a sentence into spaced pieces: wrap mixed text runs in one `<span>`.
- CSS tooltips via `::after` that exist at rest cause sideways overflow near edges: create them only on `:hover`;
  tooltips inside `overflow: hidden` get clipped, so use `title` there.
- A sticky bottom bar covers the focused input: set `scroll-padding` on `html` for the top and bottom bars.
- Skeleton states must also stop anything that auto-animates underneath.
- Hash-only navigation doesn't reload the page: handle `hashchange`.
- An open tab keeps old page code after a deploy: hard-reload (Cmd+Shift+R) before reviewing.
- A reveal animation caught mid-way makes a screenshot look blank: wait for it to finish before capturing.
- A white logo on a white card is invisible: never let a light variant replace a dark one that is already set.
- Removing or renaming a keyframe leaves every animation that named it doing nothing, with no error (menus lost their
  open motion this way). Rule 7 of the rules test catches it.
- A hover rule with higher specificity than the current state: white text on a light fill. Leave the current item out
  of the hover rule.
- A tab switch routed through the full page router refetches, redraws and scrolls to the top: the screen jumps.
- State declared at the end of a script but used by a function that runs on first load crashes the page ("Cannot access
  … before initialization"). Declare shared state at the top.
- A "doesn't jump to the top" check on a page too short to scroll passes for nothing. Make the page scrollable first.
