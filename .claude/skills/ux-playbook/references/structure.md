# Structure: containers, lists, menus

## 2. Structure: containers, lists, menus

- **Use the shape people already know, and say it out loud.** Before deciding how things nest, see how the closest tools
  in the field nest them, and copy that. Example: Linear goes Team → Project → Issue; Figma goes Project → File, with
  versions stacked inside the file.
- **Ask once, reuse.** Anything a person told or set up once (a connection, a style, a rule) is remembered where it
  applies to everything, not asked again per item. A rule given on one item can be promoted to "every time"; show where
  it came from.
- **When people follow several things at once, one list across everything**, grouped by what needs attention (Linear's
  My issues, Jira's Your work, Asana's My tasks):
  - **Needs you** (a question, a review waiting, stopped) first;
  - **Working**: the step it is on, how long, what it is doing now;
  - **Done**: the newest few, then "Show all".
  The nav link shows a count when something needs the person and a small dot while something runs (a still dot, never a
  pulsing one).
- **The same list everywhere.** Lists of the same kind of thing look alike: one row = picture or logo, name, source,
  status only when it is not done, count, last activity, then "⋯". Don't mix a card grid on one page with rows on
  another. Inside a container, leave out the fields the page already shows, and who added it unless that matters.
- **The whole row is the click target**, and it shows that before hover: a chevron at the right edge, not a small "View"
  link. A long list shows the first few, then "Show more".
- **When a product holds different kinds of thing, they look different and live apart.** Each kind gets its own section,
  its own shape and its own icon, the main kind on top, and opens as what it is. Example: in a file app, photos are a
  grid and open full screen; documents are rows in a section below and open on their text. Where things are shared,
  "yours" and "everyone's" are separate lists, even when everything is public.
- **When the screen is a known kind of tool (a player, an editor, an inbox), it has the full standard set of controls.**
  List what the two best-known ones have and include it. Example: people notice at once when a
  player has no volume or an editor has no undo.
- **What can't be used yet is shown locked, not hidden and not offered as working:** every option by its own name (each
  model, plan or source, not only the group they are in), grey, a lock icon, two or three words why ("Needs your key").
  Ask for the key, plan or connection only when the person clicks it. In a mock, offer only what the product can do
  today; the rest is locked.
- **"⋯" on every row and in every item's header**, holding the destructive and rare actions (Delete). Clicking "⋯" opens
  the menu, never the row. How menus look and behave: section 11.4 in `motion.md`.
- **Sub-views of one container are tabs that switch in place** (Example: All, Open, Done). Switching never reloads
  the page or jumps to the top: section 11.5 in `motion.md`.
- **Removing something: Undo first, ask only for the big ones.** Things that can come back disappear at once with an Undo
  toast. Ask first only when the removal stops running work or takes a container with everything inside it, and then
  say what goes with it (the count of items, files and links that stop working). Details: section 11.10 in `motion.md`.
- **Returning people land on their list**, not on an empty start. The start is for people with nothing yet, and sits
  under "New …" for the rest.
- **Empty states teach in one line** and never repeat a hint the screen already shows. A section that doesn't apply, or
  that the person can't fill, is left out instead of shown empty.
