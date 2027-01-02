# Canon: canon-hub

## Character

### Thesis

A quiet, dark workbench that keeps one thing in focus at a time and the whole run in view at the side. A rail of the open round's stages, each with its progress, sits on the left. The stage open in the middle shows one reference, first screen, or design large, with its reactions beside it. Everything the user says collects in a tray at the foot of the rail, as the text they will paste into chat. Type alone and the run's own content carry it: no illustration and no decoration. The look is fixed. Every user, on every run, gets the same pages, layout, styles, and controls, and only the content changes.

### Personality

- Always says where the user's words go: the rail's foot in s1-app-desktop reads "Nothing here is sent anywhere", and the tray in its reacted state counts the reactions ready to copy.
- Always shows the exact text before it leaves: the tray-open state of s1-app-desktop shows what will be pasted into chat.
- Always asks rather than demands: the References heading in s1-app-desktop is a question, its lede ends "Nothing is required", and the chips say "pick any".
- Never makes the user leave the hub to react: in s1-app-desktop each reference has its own reaction panel beside it, and in s3-app-desktop's focus state a first screen opened large takes its reaction right there.
- Never hides how far the run has come: in s1-app-desktop the rail shows each stage's count, such as "1 / 9" references, instead of a bare list of links.

### Voice

- Second person, plain words, short sentences. Headings are questions or instructions to the user ("What draws you, and what puts you off?", "Which one do you love?"). Rejected: third-person or system voice ("References have been loaded"). Reason: the hub is one person talking with their own run between chat messages, and the chat itself is second person.
- Nothing is required and nothing is urged: no exclamation marks, no "must", no streaks or praise. Rejected: encouraging, gamified copy. Reason: the user is judging design under no deadline the hub sets, and the reactions are theirs to give or not.
- Say plainly where data goes and what a control will do ("Copy for chat", "Your reactions stay in this browser until you copy them into chat"). Rejected: vague labels such as "Submit" or "Save". Reason: nothing leaves the hub except by the user's paste, so every label must make that true and visible.

## Media

### Website

- The hub uses no website medium. Rejected: a public or served website. Reason: the hub opens from a folder on the user's machine with no server, as #463 requires.

### App

- The hub is one app page in a desktop browser, with its stages as views of that page and the live first screens and design pages beside it, all opened from the hub folder. Rejected: separate unlinked pages per stage. Reason: the user returns to the hub many times in one run and must land where they left off, with their reactions kept in that browser.

### Document

- The hub uses no document medium and makes no display piece. Rejected: a printable report of the run. Reason: what the user says leaves the hub as text pasted into chat, never as a document.

### Slide deck

- The hub uses no slide-deck medium. Rejected: a slideshow of the samples. Reason: the user steps through items at their own pace with the keyboard, reacting to each, which a deck does not support.

## System

### Type

- Inter, as the shipped variable font file (weights 100 to 900), sets all interface text: 14.5px body at line height 1.5, view headings at 26px weight 650 with -0.015em tracking, side-panel titles at 21px, labels at 12px, and kickers at 11.5px weight 600 in uppercase with 0.1em tracking. Rejected: the system face stack the mockup first used. Reason: Convention: Inter is the usual face of the dense product tools the hub sits beside, and the user approved it in the mockup. It ships as a file beside the hub, so it looks the same on every OS and loads nothing from the network.
- JetBrains Mono, as shipped font files at 400 and 700, sets key caps, the copy text in the tray preview, and code. Rejected: the system monospace. Reason: the tray preview shows the exact characters that will be pasted, so they get a fixed-width face that is the same everywhere.
- Counts use tabular figures ("1 / 9", "3 marks"). Rejected: proportional figures. Reason: the rail's counts change as the user reacts and must not shift the rail's layout.

### Colour

- Dark is the default theme, unless the system prefers light, and the choice is remembered: ground #0c0d0f, rail #101114, panels #15171a and #1b1d21, lines #25282d and #30343a, text #e9e7e2, secondary text #a0a3a9, quiet text #8d9199, accent #e6b56a with #1a1408 on it. Rejected: a light-only hub. Reason: the user found the light-only hub hard on the eyes over a long run.
- The light theme is warm: ground #f3f1ec, rail #ece9e2, panels #fbfaf7 and #f2efe9, lines #e0dcd3 and #d3cec3, text #1e1d1b, secondary text #5d5a54, quiet text #6b675f, accent #87560f with #fff8ec on it. Rejected: a white ground. Reason: the user asked for a warm light theme rather than a stark one.
- The four reactions keep their own colours in both themes: love #f2879c, like #6fc6a2, mixed #d8b35f, dislike #e3765f, shown as a tinted fill and border on the chosen button and as a dot on the item. Rejected: one accent for every reaction. Reason: the filmstrip and tray must show at a glance which items the user loved and which they rejected.
- All text meets 4.5:1 against what is behind it in both themes. Rejected: the mockup's fainter quiet text. Reason: the hub is read for long stretches, beside a terminal, in either theme.

### Spacing

- A 244px rail, a 60px top bar, and a main area padded 26px by 34px. Gaps of 16 to 22px separate panels, and the side panel is 360px wide beside the viewer, 480px on the Draft canon stage, where it holds the canon's text. Rejected: a full-width page with no rail. Reason: the run's stages and the tray must stay on screen while the main area shows one item large.
- Corners are 10 to 16px on panels and cards, 9 to 11px on buttons, and fully round on chips and the theme switch. Rejected: square corners. Reason: Convention: the user approved this look in the mockup.
- Full size opens its image, or a change round's pair, over the dimmed page with at least 30px clear on every side. It shows the image whole; one that would then be under half its own size, such as a long page, keeps its width and scrolls, from 30px clear at its top to 30px clear at its end. Rejected: an image sized by its width alone, which runs off the bottom of the screen with no way to reach the rest, and a long page shrunk until it cannot be read. Reason: the user opens Full size to judge a design's real detail down to its last line, and the dark edge all round shows where the design ends and the hub begins.

### Components

- A rail stage is a button with a numbered circle that becomes a filled accent check once passed, the stage name, a one-line description, and a count on the right. The open stage sits on a panel, and a locked stage is dimmed. Rejected: plain tab links. Reason: the rail is also the run's progress, so each stage carries its count.
- A reaction is four equal buttons, Love, Like, Mixed, and Dislike, each with a line icon above its label. Below them are "What is it about?" chips (Idea, Layout, Type, Colour, Imagery, Motion, Tone) and a free-text note. Rejected: a star rating or thumbs. Reason: canon records likes and dislikes with what they were about, in the user's words.
- The copy tray is a panel docked at the foot of the rail. It shows a dot per recent reaction colour, "N reactions ready", and an accent "Copy for chat" button with its C key cap, and it appears with the first reaction. While it shows, the rail's content scrolls in the space above it, ending 10px above the tray's top edge, so the tray never covers the rail. Rejected: a floating button over the content. Reason: it must stay on screen without ever sitting over the work.
- Primary buttons are filled with the text colour, secondary buttons are outlined, segmented switches sit in a recessed track, and key caps show the shortcut on each control that has one. Rejected: accent-filled buttons everywhere. Reason: the accent is kept for the tray's Copy and the current state, so they stand out.
- The rail opens with the round on view, "Round N · kind", and its status below it as a coloured dot and a word: Open in the accent, Approved in the like colour, Turned down in the dislike colour. Earlier rounds sit under the stages as numbered rows with their kind, date, and status. Opening one shows its stages read only: a "Back to round N" row at the top of the rail, a Read only tag in the crumb, a dashed note above the view, and its controls disabled. Rejected: a round menu in the top bar. Reason: a menu would open over the work, and the rail already holds the run's order.
- A rule that scrolls inside its card takes keyboard focus as the note field does: a 1px accent line with a 3px accent glow around the rule, and no browser ring, set 6px clear of its text on every side, a line cut off at the scroll edge included, with the scrollbar 6px clear of the text and of the line. Rejected: the browser's default focus ring. Reason: the browser draws its ring on the rule's own edge, flush on its first line and across the lines cut off at the scroll edge, so a keyboard user reading the rule they must decide on sees the ring through its text; the note field beside it already shows the hub's focus, so focus in a change round looks one way.
- Every edit can be backed out of. Correct and Add on a brief card are one two-way choice for its note: the one selected shows as on, pressing the other switches the note to it and keeps its text, and pressing the selected one again closes the note while it is empty. A draft canon section's Note opens and closes the same way. An open note shows a quiet Cancel at its foot that removes the note and closes it, Esc closes a note that is still empty, and a note holding nothing but spaces is no note: it marks nothing, counts nothing, and is not kept. Each mark's row ends in a remove control, a line × with no visible text whose accessible name and tooltip read Remove mark and its number, that deletes the mark and its box, and the marks left are renumbered in order. Esc leaves Mark a part, dropping a box half drawn. Clear all clears at once, closes the preview, and the tray then stays, reading Cleared with an Undo button in place of Copy for chat, until the next reaction or a reload; Undo brings back everything it cleared. An opened first screen's side panel, never taller than the screen below the top bar, scrolls inside itself, never the page, with "Scroll for more ↓" at its foot until its end. Rejected: notes that only deleting their text can close, marks that stay once drawn, a first screen's panel that runs past the screen, a visible Remove label on every row, and a Clear all that cannot be taken back or that asks first. Reason: the user called a pleasant experience in the hub everything, and found that once Correct or Add was pressed the note could be neither switched nor cancelled; every reaction and decision button already undoes itself when pressed again, so every other edit backs out as plainly, and the user chose Undo over asking first so that clearing never interrupts. A first screen's panel scrolls inside itself as the Draft canon text does, so its reaction stays in the first screen at every size; the remove control stays a quiet × named for screen readers and on hover, so the marks list stays quiet.
- A segmented switch keeps its options in one row, each label on one line. When they do not fit the width the switch is given, the row scrolls sideways inside its own track, never the page and never under a panel beside it: a fade in the track's colour covers each cut edge, a round arrow button with a line chevron sits over each side that holds more, and pressing it scrolls the row by most of its width. Whenever the switch is drawn or the window resized, the selected option is scrolled into view, and keyboard focus moving along the options brings each into view. Rejected: options wrapping onto more lines, a dropdown, labels broken across lines, and a row that runs under the side panel. Reason: canon-hub's own Draft canon has twelve pages, and their switch ran under the side panel with each label broken over three lines; the user chose one row that scrolls sideways, so the design keeps its place in the first screen however many pages or states it has.

### Motion

- Each stage view rises 6px and fades in when it opens. Duration: `450ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0.7, 0.2, 1)` Rejected: an instant swap. Reason: the user moves between stages many times in a run, and the rise shows that the main area changed while the rail stayed.
- The tray rises 24px into place with the first reaction. Duration: `500ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0.7, 0.2, 1)` Rejected: the tray always shown, empty. Reason: before any reaction there is nothing to copy, and its arrival tells the user that what they said is being kept.
- The tray rings once in the accent each time a reaction is added. Duration: `600ms` Delay: `0ms` Easing: `cubic-bezier(0.2, 0.7, 0.2, 1)` Rejected: a toast message. Reason: the user's eyes stay on the item, and a toast would sit over the work.
- Under a reduced-motion preference every animation and transition is off. Rejected: keeping the rise and pulse. Reason: no motion in the hub carries meaning that the counts and the tray do not already show.

### Imagery

- The only imagery is the run's own content: reference screenshots, first screens, and designs, framed at 16:10 on a recessed ground and never cropped to fit a card's shape other than from the top. Rejected: illustration or decorative art. Reason: the user is judging that content, and anything else on the page would compete with it.
- Icons are simple line glyphs in the text colour, from Inter or drawn as inline SVG. Rejected: an icon font or emoji. Reason: the hub loads nothing from the network and must look the same everywhere.

## Structure

### Layout and reading order

- A top bar holds the brand, the run and stage crumb, the keyboard help, and the theme switch. Below it, the stage rail sits on the left with the tray at its foot, and the main area sits on the right. Each stage view opens with a kicker, a heading put as a question or instruction, a lede, and its count on the right. Rejected: content first with navigation on top. Reason: the rail's order is the run's order, and the user reads where they are before what is in front of them.
- References: a filmstrip of every reference in one row above one focused viewer, with the side panel to its right holding the maker, medium, link, and reactions. Previous and Next buttons sit at the right of the view's heading, under its count. Left and right arrows step between references, up and down arrows step through each one's screenshots, and Full size opens a lightbox. Rejected: one long scrolling page of references. Reason: the user called the scrolling page mediocre, and stepping keeps one reference in focus.
- Brief: cards in two columns, a wide card spanning both, each taking Correct and Add notes. First screens: every first screen and mix, newest first, on a wall of four columns, each with its name and its idea, and opening one plays it live, large beside the rail, with its reactions. The stage has no Pick: a Love, with what it is about, says what moves on. Built out: a row of tabs naming each design with its latest version, any not ready after a Not ready label, then device, state, motion, and version switches above a framed design, with marks and reactions to its right. Rejected: one layout for every stage, and picking two or three first screens to build. Reason: each stage's job differs, and the rail and tray stay the same across all of them; only a direction the user loves is built in full, so they react to a first screen and never fill a number of picks.
- Draft canon: the chosen design in the viewer, its device switch at the left of one row and its state switch at that row's right end, and, when the draft would replace an approved canon, a This draft / Canon it replaces switch at the left of a row of its own below them. Beside it, the whole draft as readable text in the widened side panel, with a chip per section to jump to it, a Note on each section, and Approve this canon at its foot. The text scrolls inside its panel, never the page. Rejected: the canon's text below the design, a state switch set just after the device switch, and one row of switches that wraps as it fills. Reason: the user reads each rule against the design it came from, and the stage must not become a long scroll; a draft and the canon it replaces show different numbers of pages, so pressing Canon it replaces moved that switch and the state switch as the device switch changed width, and the user chose fixed places for both.
- A change round: its kind in the kicker, "Approve this change?" as the heading, and the reason as the lede. Then three cards in a row: Now reads; Would read in an accent border, with each art file the change adds or changes listed below the rule by its file name, marked New or Changed; and Your decision with Approve, Turn down, and a note. Now reads and Would read are each at most 260px tall, 220px at a viewport 800px tall or less: a longer rule scrolls inside its card, with "Scroll for more ↓" in quiet text at the card's foot until its end, and the art file list stays in view below the rule. Below them, the before and after renders side by side under one device and state switch, each labelled with what it shows: the before "as the canon reads now", or for an override "as the canon asks, with the finding fixed", or "as built · the canon settles no fix" when no rule or sample settles its fix; the after "with this change", or for an override "what the change allows". Each frame of the pair is capped in height, centred in its half, so the caption row below them, naming the device, size, and state, sits wholly in the first screen at both viewing contexts. Its one stage is Change. Rejected: before and after one at a time behind a switch, one caption for every kind of change, frames sized by their half's width alone, and cards as tall as their rule. Reason: canon shows each change side by side, and the user must see both at once; canon's change guidance makes a round name each art file its approval copies into the canon and label an override's before and after as what they show, so a caption that always says the canon reads now would misstate an override's before; and the caption row names the device, size, and state both renders show, so the first screen must not cut it; a rule can run to many lines, so cards as tall as it would push the renders off the first screen: the rule scrolls inside its card, as the Draft canon's text scrolls inside its panel.
- A design not ready: a dislike-coloured dot on its tab, "Built out · not ready" in the kicker, "<name> isn't ready" as the heading, and a Not ready status where Choose this design sits. Beside the framed design, its problems as a numbered list, each with where it shows and what would fix it, then Your call: Fix it, Drop it, or Replace it, and a note. It has no Mark a part. Rejected: hiding it, or listing it among the designs that can be chosen. Reason: the user decides what happens to it, and must never choose it by mistake.
- Surfaces, an Adoption round's first stage when its built surfaces share no look: the one image of them side by side, each labelled with its path, framed at its own height with Full size, and beside it the differences as a numbered list, then Your decision: Consolidate on the strongest, named with why, or New direction, and a note. Rejected: the surfaces one at a time. Reason: the inconsistency shows only when they sit side by side.
- A full build on the Built out stage: its name and version as the heading and the summary of its thesis as the lede, in place of a guidance sentence, and at the right of its switches Open live and, when the page on view has a PDF, PDF, each opening in a new tab. A design not ready keeps its own lede. Rejected: the thesis left out, or a guidance sentence as the lede. Reason: canon's guidance shows each full build with a summary of its thesis and each medium page's PDF, the user judges a build against the idea it claims, and the empty marks panel already says how to mark; a printed medium is judged in its PDF, so it opens beside the live page.

### Density

- One item is in focus per view (a reference, a first screen, a design, the draft canon, the built surfaces side by side, or one change with its before and after), with its details and reactions beside it and never more than one row of thumbnails above. Rejected: grids of every item with inline forms. Reason: the user judges one design at a time over a long run.
- High-utility detail lives behind a trigger beside what calls for it: Full size beside the viewer opens the lightbox, the tray's count opens the preview of the text for chat, the ? button opens the keyboard sheet, and Mark a part sits beside the design's switches. Rejected: showing all of it at once. Reason: it is needed now and then, and the focused item keeps the room.

### Surface separation

- Regions are set apart by a slightly darker or lighter ground and 1px lines: the rail on its own ground with a right border, and panels on the main ground with a border and rounded corners. Only the viewer, the tray, and overlays cast a soft shadow. Rejected: heavy shadows or coloured backgrounds per region. Reason: the content shown is often bold, and the hub's frame must stay quieter than it.

### Copy register

- Terse labels ("Love", "Correct", "Copy for chat") and one plain sentence of guidance per view, never paragraphs. Rejected: instructional blocks. Reason: the user returns to each view many times in a run and needs the guidance only once.

## Viewing contexts

- Desktop at 1440x900 CSS px: the rail, the main area, and the side panel side by side, with the filmstrip and viewer above the fold, and on References the whole view, side panel included. Rejected: a centred column of fixed width. Reason: the hub runs beside a coding agent on a computer.
- Short fold at 1366x768 CSS px: the same layout, with the reaction controls of the focused item still in the first screen, and on References the whole view, its viewer's foot and note included: at a viewport 800px tall or less, the References view's top padding is 18px, the gaps below its heading and its filmstrip are 12px and 10px, its viewer and side panel are padded 14px, the side panel's blocks are 10px apart, and its note opens two lines tall; at the same height the rail is padded 14px, its stages are padded 8px by 10px, and the rail's foot note sits 16px below the rows above it. Rejected: a stacked layout. Reason: a laptop is a common place to run canon, and the user must react without scrolling.

## States

### Empty

- Before any reaction, the tray is absent, counts read zero ("0 / 9"), and a design with no marks says "Choose Mark a part, then drag a box on the page" in a dashed box. Rejected: placeholder rows or empty cards. Reason: nothing has been said yet, and the hub says what to do next instead.

### Error

- When the browser refuses to copy, the tray preview opens with its text selected, and the Copy button says to press Ctrl+C. Rejected: an error message alone. Reason: the user's words must still reach chat, so the hub hands them over another way.

### Loading

- The hub shows no loading state. It opens complete from its folder, with every file local. Rejected: spinners or skeletons. Reason: it loads nothing from the network.

### Dense data

- Every reference stays in the filmstrip's one row, with each label truncated with an ellipsis after its number, and the number always visible. Rejected: wrapping to more rows. Reason: the run usually holds six to nine references, and one row keeps the viewer in the first screen.

### Long tables

- The hub shows no tables. Rejected: a table of reactions. Reason: the tray preview shows reactions as the text for chat.

### Charts

- The hub shows no charts. Rejected: progress charts. Reason: the rail's counts already show progress.

### Footnotes

- The hub has no footnotes. A reference's maker, medium, and link sit in a short labelled list beside it. Rejected: footnoted sources. Reason: each reference's source belongs beside the reference while it is in focus.

## Exceptions

- **Tray preview**: the copy tray's preview of the text for chat may open over the lower left of the main area, beside the rail. It opens only when the user asks, through the tray's count or a refused copy, and closes with Esc or a second click. Rejected: opening the preview up the rail. Reason: the user chose to keep the approved mockup's placement, where the text has room to be read.
- **Art file list**: a change round's Would read card may list each art file the change adds or changes by its file name, marked New or Changed, as plain text that opens nothing. Rejected: each name as a link to its file, or a Full size trigger beside it. Reason: the after render beside the card shows each art file where the canon calls for it, which is the art the user's approval copies into the canon, so the user chose to keep the names alone.
- **Draft canon caption**: on the Draft canon stage, the caption under the framed design stays on one line. When it does not fit, its page name is cut first, with an ellipsis, down to nothing if need be, and only then the words before it, the design's or the replaced canon's name and date, are cut with an ellipsis; the size and state are never cut. Rejected: a caption that wraps onto a second line. Reason: the page switch directly above the frame names the selected page whole, so the caption's page name repeats it; a wrapped caption grows the viewer card each time the page changes and can leave one word alone on its second line, as canon's judge found at 1366x768, so the user chose the cut.

## Banned

- A stark white ground in the light theme. Rejected: #ffffff panels or ground. Reason: the user asked for a warm light theme, not a stark one.
- Any network load: web fonts, CDNs, analytics, or remote images. Rejected: loading a face or library from the web. Reason: the hub opens from a folder offline and keeps reactions only in that browser.
- Long scrolling stage pages. Rejected: listing every item down one page. Reason: the user called the scrolling references page mediocre and wants one item in focus.
- Trays, toasts, or panels that sit over the item being reacted to, apart from the named Tray preview exception. Rejected: floating copy buttons or toasts over the content. Reason: the user banned overlays covering the work.
- Hub controls in a medium page or a capture. Rejected: reaction controls drawn inside a sample's own pages. Reason: captures of samples must show only the design.

## Samples

- [References, desktop](s1-app-desktop.png)
- [References, short laptop](s1-app-laptop.png)
- [Brief, desktop](s2-app-desktop.png)
- [Brief, short laptop](s2-app-laptop.png)
- [Roughs, desktop](s3-app-desktop.png)
- [Roughs, short laptop](s3-app-laptop.png)
- [Design, desktop](s4-app-desktop.png)
- [Design, short laptop](s4-app-laptop.png)
- [Draft canon, desktop](s5-app-desktop.png)
- [Draft canon, short laptop](s5-app-laptop.png)
- [Change round, desktop](s6-app-desktop.png)
- [Change round, short laptop](s6-app-laptop.png)
- [Designs with tabs and a design not ready, desktop](s7-app-desktop.png)
- [Designs with tabs and a design not ready, short laptop](s7-app-laptop.png)
- [Surfaces, desktop](s8-app-desktop.png)
- [Surfaces, short laptop](s8-app-laptop.png)

Quality bar: not required

## Governs

- `skills/workbench/canon/assets/hub/**`

## Change log
- 2026-12-29: Adoption: the hub design of the mockup the user approved, with Inter and JetBrains Mono shipped as font files in place of the system face, two symbols drawn as line icons, quiet text and the light accent raised to 4.5:1 contrast, desktop and short-laptop contexts, and the Tray preview kept as a named exception. Reason: the user approved the mockup ("I love this new hub") and approved this canon as drafted. Canon: ff033ecacfc7
- 2026-12-29: Amendment: Governs moves from `skills/workbench/canon/hub/**` to `skills/workbench/canon/assets/hub/**`. Reason: the repository's validator allows a skill's shipped files only under assets/ and its other listed folders, so the hub can live only there; the user approved the change. Canon: b507ffa12ca3
- 2026-12-29: Amendment: adds the Draft canon stage, change rounds, and earlier rounds in the rail: the round and its status head the rail, the side panel widens to 480px on the Draft canon stage, three rules are added and three edited, and the Draft canon and Change round samples join the samples. Reason: canon's guidance makes the hub show the draft canon, each proposed change, and earlier rounds, the approved mockup left them unshown, and the hub must be the same for every run; the user approved the change round. Canon: b9916ea78c79
- 2026-12-29: Amendment: adds design tabs on the Designs stage, a design not ready, and the Surfaces stage of an Adoption round: one Layout rule and one Density rule edited, two Layout rules added, and the Designs and Surfaces samples joining the samples. Reason: canon's guidance shows a failing pick or mix apart from the designs that can be chosen, and under Adoption the side-by-side image of built surfaces that share no look, neither of which the canon designed; the user chose to design them into the hub ("Design them first") and approved change round 3. Canon: 6c431a862494
- 2026-12-29: Amendment: System > Type #1 keeps Inter for all interface text as a convention; only its reason changes, and nothing visible changes. Reason: canon's judge found the old reason explained shipping a font file, not choosing Inter, and the user chose to keep Inter as a convention and approved change round 4. Canon: 49d7f1d85f9c
- 2026-12-29: Amendment: a change round's one stage is named Change, not Proposed change. Reason: canon's judge found its rail row wrapping once the user decides, since "Proposed change" cannot fit beside "approve" or "turn down" in the rail, and the user chose to rename the stage and approved change round 5. Canon: 5d2794e407e2
- 2026-12-29: Amendment: the References stage fits its first screen: Previous and Next move beside the view's count, and at the short fold the References view tightens its spacing so its viewer's foot and note fit; Layout and reading order #2 and Viewing contexts #1 and #2 edited. Reason: canon's judge found References cutting Previous and Next at 1440x900 and the viewer's screen count and Full size at 1366x768, as the s1 samples did, on the stage the user reacts on in every run; the user chose to fix the References view and approved change round 6. Canon: 3382fb4086cf
- 2026-12-29: Samples: the s1 References samples are re-rendered from their source with Previous and Next beside the view's count and the short-fold spacing, as change round 6's rules read; no rule changes. Reason: once the References fix was built into the hub, the user chose to refresh the s1 samples so they show the amended canon, and approved them. Canon: 5ef8d3ad51a5
- 2026-12-29: Amendment: the rail stays clear of the copy tray: while the tray shows, the rail's content scrolls in the space above it, and at the short fold the rail tightens its padding, its stages, and its foot note's gap; System > Components #3 and Viewing contexts #2 edited. Reason: canon's judge found the docked tray covering the foot of the rail's "Nothing here is sent anywhere" note at 1366x768 once the rail holds the round heading and an earlier round, and the canon did not say what a rail taller than the room above the tray does; the user chose both fixes and approved change round 7. Canon: 519c15ea0a1c
- 2026-12-30: Amendment: a full build on the Designs stage shows the summary of its thesis as its lede and, when the page on view has a PDF, a PDF button beside Open live; one Layout and reading order rule added. Reason: the assessment of PR #464 found the hub never showing a full build's thesis or linking its PDFs, though canon's guidance shows both; the user chose to show them in the hub and approved change round 8. Canon: 28b75bfb2bec
- 2026-12-30: Amendment: a change round lists, below the rule in Would read, each art file the change adds or changes, marked New or Changed, and labels its before and after with what each shows, an override's by its fix; Layout and reading order #5 edited. Reason: the assessment of PR #464 found a change round unable to name art files as new or changed, and captioning every before "as the canon reads now", though canon's change guidance requires both for an override and for art; the user approved change round 9. Canon: 412d7b9fb3ca
- 2026-12-30: Override: a named exception, Art file list, lets a change round's Would read card list each art file by its file name alone, marked New or Changed, opening nothing. Reason: canon's judge found the names opening nothing, a craft defect whose fix was a link or a Full size trigger beside each; the user chose to keep the names alone, since the after render beside the card shows the art in use, and approved change round 10. Canon: 7b479a95b7f1
- 2026-12-30: Amendment: each frame of a change round's before and after pair is capped in height and centred in its half, so the caption row below them sits wholly in the first screen at both viewing contexts; Layout and reading order #5 edited. Reason: canon's judge found the 1440x900 first screen cutting the caption row under the pair, as the s6 sample does, with the row below the fold at 1366x768; the user chose to fit it and approved change round 11. Canon: 46302eaa1377
- 2026-12-30: Samples: the s6 Change round samples are re-rendered from the shipped hub's sample change round, with the before and after pair fitted so its caption row sits in the first screen, the stage named Change, and the device switch reading Desktop and Short laptop; no rule changes. Reason: the s6 samples still showed the cut that Layout and reading order #5 now forbids, and their first source pages are not in the repository; once canon's judge passed the built change round, the user chose to refresh them and approved change round 12. Canon: deea8f6bdfed
- 2026-12-30: Amendment: a change round's Now reads and Would read cards are at most 260px tall, 220px at a viewport 800px tall or less, and a longer rule scrolls inside its card with "Scroll for more ↓" at the card's foot, the art file list staying in view; Layout and reading order #5 edited. Reason: the assessment of PR #464 found that a long rule, such as round 11's own, made the cards alone fill the first screen at both viewing contexts, shrinking the before and after frames to nothing with the caption row still below the fold, and the canon did not say what the cards do with a long rule; the user chose to cap the cards and scroll the rule inside them, and approved change round 13. Canon: 4bd13b0ff153
- 2026-12-31: Amendment: a rule that scrolls inside its card takes keyboard focus as the note field does, a 1px accent line with a 3px accent glow set 6px clear of its text, cut-off lines included, and of the scrollbar, in place of the browser's ring; System > Components #6 added. Reason: canon's judge found the keyboard-focused Would read rule drawn with the browser's default ring flush on its first line and across its cut-off lines at 1440x900 and 1366x768, and no rule settled how a focused part of the hub looks; the user chose the note field's focus treatment at a 6px inset and approved change round 14. Canon: bc4d0427650f
- 2026-12-31: Amendment: every edit in the hub can be backed out of: a brief card's Correct and Add switch its note between them and cancel it, a draft canon section's Note cancels, a note holding only spaces is no note, a mark can be removed, Esc leaves Mark a part and closes an empty note, Clear all can be undone, a picked rough keeps its reaction, and a fourth pick says three is the limit; System > Components #7 added. Reason: the user found that once the brief's Correct or Add was pressed the note could be neither switched nor cancelled ("Having a pleasant experience when working with canon means everything"), chose Undo over asking first for Clear all, and approved change round 2 of the hub made for canon 0.46 (#469). Canon: 111e14da6c42
- 2026-12-31: Amendment: a picked rough's side panel, never taller than the screen below the top bar, scrolls inside itself with "Scroll for more ↓" at its foot, and a mark's remove control is a line × with no visible text, its accessible name and tooltip reading Remove mark and its number; System > Components #7 edited. Reason: canon's judge found a picked rough's panel running past the first screen at 1440x900 and 1366x768; the user chose an inner scroll, as the Draft canon text has, over tighter spacing or the questions first, and the ×'s name for screen readers and on hover over a visible label, so the marks list stays quiet. Canon: cfc6707e3738
- 2026-12-31: Amendment: a segmented switch keeps its options in one row, each label on one line, and a row too wide for its space scrolls sideways inside its own track, never the page or under a side panel, with a fade and an arrow button on each side that holds more and the selected option scrolled into view; System > Components #8 added. Reason: canon-hub's Draft canon has twelve pages, and their switch ran under the side panel with each label broken over lines; the user chose one scrolling row over wrapping rows or a dropdown. Canon: 0b4a019017ba
- 2026-12-31: Override: a named exception, Draft canon caption, keeps the Draft canon stage's caption on one line, cutting its page name first and the design's or replaced canon's name and date last, the size and state never cut. Reason: canon's judge found the cut page name a craft defect with no exception allowing it; the user chose the cut over a wrapped caption, since the page switch above the frame names the page whole, and approved change round 5. Canon: 46705dc31af3
- 2026-12-31: Amendment: on the Draft canon stage the device switch sits at the left of one row and the state switch at that row's right end, and the This draft / Canon it replaces switch at the left of a row of its own below them; Layout and reading order #4 edited. Reason: canon's judge found that pressing Canon it replaces moved that switch and pulled the state switch up beside the device switch, since a draft and the canon it replaces show different numbers of pages; the user chose fixed places for both and approved change round 6. Canon: 5e4126b9866b
- 2027-01-01: Amendment: the Roughs stage becomes First screens, holding every live first screen and mix with its name and idea and no Pick or character questions, and the Designs stage becomes Built out; Character > Thesis, Personality #4 and Voice #1, Media > App #1, System > Type #3, Components #4 and #7 and Imagery #1, and Structure > Layout and reading order #3 and #8, Density #1 and Copy register #1 edited. Reason: canon's direction step now moves on only a design the user loves (#473), so the user reacts to live first screens instead of picking two or three roughs; the user approved change round 7 as shown. Canon: 8724909b8443
- 2027-01-02: Amendment: a design not ready reads "Built out · not ready" in its kicker; Structure > Layout and reading order #6 edited. Reason: change round 7 renamed the Designs stage to Built out and its approved render already shows this kicker, while the rule still said Design; the user chose the render's words. Canon: a616c22024bd
- 2027-01-02: Amendment: Full size keeps at least 30px clear on every side of its image, shows it whole, and lets a long page keep its width and scroll; System > Spacing #3 added. Reason: canon's judge found 7px below the image at 1440x900, and change round 8's renders showed it cut off at 1366x768 and a long page's end out of reach; the user approved change round 8 as shown. Canon: 74fef69b6ede
