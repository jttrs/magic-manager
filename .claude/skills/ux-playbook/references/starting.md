# Starting something, choices and set-up

## 3. Starting something

- **One obvious first action.** An empty product shows one thing to do, not a tour.
- **When something just happened (a failure, an alert, a big change), the first screen says what happened and what it
  means**, with at most one action. The choices come one step later. Example: "Your card was declined. The shop stays
  open until Friday", and only then the ways to pay.
- **When something starts from an input (a link, a file, a prompt, a search), one box takes it**, plus an optional line
  about intent where that helps. Example: "acme.com: show the shared inbox"; an empty intent means a sensible default.
  Other sources sit under the box as buttons, icon + word: "or start from" GitHub, Zip (as in Bolt). AI
  builders take the input and what to do with it in one box (Bolt, v0); a bare field is only for single-purpose
  converters.
- **The box recognises what was pasted** and shows it: the icon morphs (link → globe, GitHub mark), a short line confirms
  ("✓ Website"), the send button darkens only when it can be pressed.
- **Teach without text:** the placeholder types two or three examples by itself.
- **Enter on an empty box shakes it** (0.3 s) and says what is missing.
- **The next screen opens at once** (section 10 in `motion.md`) and builds itself with skeletons that fill in order, instead of a
  progress bar on the old screen.
- **On a start or landing page, proof sits below the fold:** a real result, revealed on scroll, never an invented one.

**When the product must learn about the person first (onboarding, set-up by an AI):** the AI leads, the person only
answers. Not a form, not a click-through wizard, not an empty chat.

- **When the product does many things, first show how big it is with one example.** One ordinary sentence that changes
  several parts of it at once, played live. Example: in a sales tool, "We won the Acme deal" moves the deal, drafts the
  contract and books the first call together. One small action makes a big product look like a small one. Mark it
  "Example" and keep it apart from the person's own start, so nobody takes it for their data.
- **Ask what everyone can answer.** Ask about things people have and can point at ("Which tools do you use?", with
  answers to tap). A wish they must first put into words ("What do you want to achieve?") is too hard, and a question
  that assumes something not everyone has (a fixed schedule, a team, a budget) stops the rest.
- **One question per screen:** a few answers to tap, a field for their own words, Skip, and how many are left ("2 of 5").
- **A vague answer ("everything", "I don't know") gets an easier question with answers to tap**, never a guess.
- **Every answer visibly builds the real thing:** the person's words light up, travel to their place in the product, and
  stay there. They can correct it by saying so, and Undo works.

## 4. Choices and set-up: one decision per screen

- **One decision on screen.** Everything else is a one-line summary that expands inline (progressive disclosure, grid
  rows 0fr → 1fr), not a modal. Choices that change the same result are one decision: show them together, each with what
  it adds or costs, and the result changing as they are picked.
- **Always a default.** The standard option is pre-selected and is the first tile ("used if you pick none"). Clicking
  the picked option again returns to the default, unless that click already does something (plays a sample again). There
  is never a "nothing picked" state to explain.
- **Names say what the option does** ("Short summary", "Full report", "Every Monday"), not internal code names.
  Subtitles of 2 or 3 words.
- **"Your own" is one field**: describe it, or attach an example. It becomes one more option and is saved for next time.
- **Previews that move (video, animation, a live page) play only on hover or when selected**, never all at once. A check
  pops onto the chosen one (from scale .6 with opacity, never from 0). When a preview has no real material, show it on
  sample content and label it ("Sample").
- **Anything detected automatically is shown and editable**, by typing or by adding files: one line on the card ("Change
  it, or add files"). The person's own choice always wins over the detection.
- **A sticky bottom bar** carries the summary ("Standard, 2 sources, every Monday") and the one primary button.
