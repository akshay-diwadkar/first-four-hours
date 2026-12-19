# Canon file

`canon.md` is the whole canon, and `check` rejects one missing any part below. Headings match exactly, each required heading appears once, sections may come in any order, and other sections may be added. `check`'s shape checks ignore everything inside fenced code blocks, but fenced lines still count toward the canon's digest.

A **rule** is a top-level `- ` bullet, with any indented continuation lines, that states the rule, then `Rejected:` and the alternative it turns down, then `Reason:` and what about this product rules that alternative out, a reason passing the anchoring test, so a later change can weigh what it gives up. `Reason:` never comes before `Rejected:`. A named convention, a rule the user keeps although its reason fails that test, opens its reason with `Convention:` and their reason for keeping it.

A `### Motion` rule may state its timing before `Rejected:` as `Duration:`, `Delay:`, and `Easing:`, each at most once and each followed by its value in backticks: Duration and Delay in milliseconds, as `200ms`, and Easing as the CSS easing the motion uses, as `ease-out`. A surface verdict checks a captured motion's measured timing against them. A sample's state and motion captures sit beside its renders in the canon folder, unlinked.

## Required sections

- `## Character`, with `### Thesis` (prose stating the direction), `### Personality` (one bullet per adjective), and `### Voice` (rules for copy and tone).
- `## Media`, with `### Website`, `### App`, `### Document`, and `### Slide deck`: rules translating the character into each medium. For a medium the product does not use, say so as its rule.
- `## System`, with `### Type`, `### Colour`, `### Spacing`, `### Components`, `### Motion`, and `### Imagery`: the concrete system as rules; imagery rules state style only.
- `## Structure`, with `### Layout and reading order`, `### Density`, `### Surface separation` (how regions are set apart), and `### Copy register` (how formal and terse copy is; Voice sets its tone): rules recording the chosen direction's structure, so later surfaces keep it instead of falling back to a default. Density's rules also name the progressive-disclosure home of high-utility detail a view or any of its states does not show at first, such as inverse guidance, copyable examples, parameter builders, contextual inspection, and direct artifact links, beside the control or item that triggers it, or say the product has none; the home's open state is a state that rule governs, and how much a view shows at first stays the canon's choice.
- `## Viewing contexts`: one rule per supported aspect ratio, viewport, device, print, or projection context, saying how composition holds there. A canon using the website or app medium also lists a short fold beside standard desktop: a context at least 1024 px wide and 720 to 800 px tall, such as a 1366x768 laptop or a 1920x1080 screen at 150% scale (1280x720), its rule stating that viewport in CSS px.
- `## States`, with `### Empty`, `### Error`, `### Loading`, `### Dense data`, `### Long tables`, `### Charts`, and `### Footnotes`: rules for how the character carries into each, each state keeping its high-utility detail in the home Density names.
- `## Banned`: rules naming what this product never uses.
- `## Samples`: one bullet per approved sample render, holding one Markdown link whose target is a relative path to a file inside the canon's folder. The written canon is the authority; samples illustrate it.
- `## Governs`: one bullet per repository-relative path or glob in backticks, using `/` between segments, where `*` matches within one segment and `**` matches any number of segments, as in `` `site/**` ``. Outside a repository the list is recorded but unused.
- `## Change log`: one bullet per change the user approved, oldest first, as `- YYYY-MM-DD: what changed Reason: why`. The latest entry ends with ` Canon: ` and the 12-character digest `check` names, covering everything outside this section and each linked sample's bytes, and `check` fails a canon that no longer matches it.

## Optional section

`## Exceptions`, at most once: one bullet per named exception, starting with its name in bold, as `**Footer type**: `, then where it applies and what it permits, then `Rejected:` and `Reason:` as in a rule.
