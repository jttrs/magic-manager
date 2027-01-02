# Look, icons, logos and words

## 8. Visual system: calm and premium by default

- **Light and dark from the first mock:** it follows the device, with a switch. One type family in two tones (ink for
  the point, grey for the rest of the line). Monochrome ink for UI.
- **One accent colour, only for state:** green for live, or for something that just finished. Red only for errors and
  for a destructive menu item while it is pointed at or focused, never at rest. Everything else colour-free; colour
  comes from the content (images, logos, the customer's brand).
- **When the content has strong pictures (covers, photos, a brand), tint the app from the open item**, and tint all of
  it: page, panels, top bar, bottom bar, and the scrollbars inside the page. One part left white looks like a bug. Text
  keeps a contrast of 4.5:1, in dark too.
- **A badge marks an exception** (Delayed, Needs you). When every row has one, nobody reads them: the normal state is
  plain text or nothing.
- **Desktop and phone are two layouts.** Desktop is not the phone column in the middle of a wide window, and it leaves
  no dead area beside a title or picture: the main content starts right next to it and uses the width.
- **Only the screen's one answer is large.** Numbers and labels inside cards stay near body size, at most about 1.25
  times it.
- **When a bar has one main control, it sits in the true centre of the bar**, whatever is on either side of it.
  Example: Play in a player, the shutter in a camera.
- **Near means related.** Small gaps inside a group, clearly larger ones between groups, each control beside the thing it
  changes. One filled button per view.
- **A picture looks finished or it isn't there.** A cartoonish or half-drawn illustration makes the whole product look
  low quality: use a real photo, the product itself, or nothing. A small set drawn in one simple, finished style is
  fine (the faces in a picker).
- **A scene you draw yourself uses one or two tones plus one accent colour**, and the accent carries the meaning (what is
  on, chosen or new). Many flat colours side by side look like a children's book. This is about drawings, not photos.
- **None of the marks of generated UI:** glowing borders, decorative gradients, sparkle icons, emoji as icons, coloured
  left borders, tiles for numbers nobody acts on, monospace for anything but code and IDs.
- Every button, chip and badge is a pill. Sentence case. Short labels; step names of one word.
- Hierarchy through size and space, not boxes: one large heading, no small label above it, generous white space,
  left-aligned content, cards only where something is a unit. No heading that only repeats the tab's name.
- The top bar is clear at rest and gets a hairline and a blur only after scrolling. Header and nav are visibly quieter
  than the page's main action.
- A soft shadow or a plate, never a border plus a shadow.
- Example tokens:

```css
--ink: #08090c; --ink-soft: #4b4d52; --ink-faint: #7f8084; --bg: #fff; --subtle: #f6f7f7; --hair: #e0e1e3;
--green: #298646; --green-tint: #d6f0da; --danger: #b42318;
--ease-out: cubic-bezier(.23, 1, .32, 1);      /* almost everything */
--ease-in-out: cubic-bezier(.77, 0, .175, 1);  /* something that moves across the screen and settles */
--ease-drawer: cubic-bezier(.32, .72, 0, 1);   /* sheets and drawers */
--d1: 120ms; --d2: 200ms; --d3: 320ms;         /* feedback, state change, layout; UI motion never longer */
--shadow: 0 1px 2px rgba(8, 9, 12, .04), 0 8px 28px rgba(8, 9, 12, .07);
```

## 9. Icons, logos and words

- **An icon replaces a sentence, never a word: icon + one word** ("Upload a zip", "Log", "Every time", "Copy link").
- **Icon-only where everyone knows the set:** the controls of a media player, an editor's toolbar, send, attach, close,
  a link out to a known site (its logo). Words there are clutter. Each has a tooltip and an aria-label. Anything less
  known keeps its word (NN/g: most icons need a text label).
- **An icon can replace a button's label, never a fact.** Evidence, a reason, a name or a number keeps its words, on a
  phone too: wrap it, shorten it, or put it under the picture. A document icon says "a document", not what is in it.
- **Every option in a picker has its own picture**, not one icon repeated or a bare name: a face for a person or a
  voice, a logo for a product, a small preview for a style, a swatch for a colour theme.
- Icons carry state: a step icon becomes a check when done and a hand when it needs you; a chevron turns when its menu
  opens.
- **Menu rows start with an icon or the item's own mark**: a trash for Delete, a product's logo in a picker, the
  source's icon (GitHub mark, globe, zip).
- **Other companies' products show as their logo, not their name.** A connector, integration, model provider, payment
  method or file source is its logo, with the name in a tooltip and an aria-label. A line of names as text ("SharePoint,
  Snowflake, Slack") reads as noise; a row of logos scans at a glance, and a long row shows the first few and "+N". The
  name sits beside the logo only where the person picks or identifies one (a picker row, its own detail page).
- One icon set, one stroke, one size (Example: Lucide, stroke 1.75, 16 px; 15 px inside menus), bundled so nothing
  depends on a CDN.
- **Plain, literal copy.** A heading names the thing ("Files", not "Your files, finally free"); a button names the action
  ("Upload files", not "Let's go" or "Submit"). One word for one thing everywhere. No slogans and no "X, not Y".
- **A field has one label.** No second line under a label, a button or a title, except an error. An explanation some
  people need goes in a tooltip.
- **Don't join facts with "·" or "|".** Give each its own place: a second line, a column, the right edge. No all caps, no
  "01, 02".
- **Plain words.** No internal terms in sentences ("gate", "QC", "job", "payload"). State labels people understand:
  Needs you, Working, Waiting, Ready to review, Done, Stopped.
- **Say things once.** If a hint lives on the element, the empty state doesn't repeat it. Rationale and dev notes go out
  of the screens (into a "Why v2" drawer in the mock, or the journey doc).
- **Zero is "—".** A count of zero in a table shows "—"; an empty group shows no count at all.
- **Text that moves or leaves by itself** (a caption, a slide, an animated line) stays on screen at least
  max(2 s, characters ÷ 17) (Netflix's reading speed for children's subtitles), and never moves while it must be read.
