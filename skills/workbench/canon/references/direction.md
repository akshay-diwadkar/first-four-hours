# Direction

Take the user from a brief to an approved canon. Every sample the user sees has passed the judge's slop check, apart from the category standard they explicitly take, and nothing becomes canon until the user approves its text.

## Intake

1. Before asking anything, derive the product's purpose, audience, and stated intent from what the project already records, such as its live charter and epics, naming the source of each fact. Ask the user only for what those records leave open, and for their likes and dislikes with examples and the product's personality adjectives. When the intake holds only adjectives, ask for examples before offering directions.
2. When the records, the code, and the user's answers disagree about the product's intent or direction, show the disagreement and have the user settle it; never choose for them.
3. Look for a direction already in the code, as a design system or a consistent look. When one exists, offer it for adoption instead of a fresh choice. Adoption is its own path, not this one: when the user takes it, stop and say so; when they decline, go on.

## Candidates

4. Derive the whole candidate pool before any sample is checked. Each candidate is a genuinely good choice for this product and traces to a like, dislike, or example the user supplied, or to a fact of the product's world, never to personality adjectives alone or to avoiding something alone. Each differs from every other in structure, on at least one of layout and reading order, density, surface separation, or copy register, not only in palette, type, or ornament.
5. Leave out your own favourite candidates, the category's default, and that default's predictable opposite, unless the user's brief or examples, or the product's recorded intent, point to one: then keep it. A conventional choice made for a stated reason of this product is a decision, not slop; never demand novelty for its own sake.
6. Never read the slop catalogue, pass its text on, or read a check's findings: you learn only whether each sample passed. When the user calls slop, append it to `.canon/slop-additions.md` as `SKILL.md` directs, without reading either layer; a repeat is harmless.

## Samples

7. Shuffle the whole pool once with a shuffle command, never your own choice or ranking, and keep that order: deal its first five candidates, and draw every later candidate, replacement or not, as the next undealt one in that order. Chance decides only which candidates are shown, never what gets built. When fewer than five remain, deal them all.
8. Render each dealt candidate in the artifact's own medium as a viewable image or PDF with a neutral file name, with the same real content in every sample: its main view and, beside it, the product's hardest real state, such as a dense table, a chart with footnotes, a crowded slide, or an error or empty state. Write every render to a new temporary working folder outside the project, never under `.canon/`, and never give the user its path. Give each a short, complete design thesis, kept out of the render. Replace a candidate that cannot be rendered with the next undealt one.
9. Before the user sees a sample, start the judge in fresh context in [fork mode](judge.md#fork-mode), giving it only the render paths, the project root, and a verdict path in the working folder, and asking for only each sample's pass or drift, as the `verdict` command summarises it. Take back nothing else: no finding, crop, or catalogue text. When no fresh context can start, show no sample: ask the user to open a fresh session with that brief. Replace each sample that drifts with the next undealt candidate and check it the same way. Never add to the pool after a result arrives. Copy each sample that passes into the shown folder, a second new temporary folder outside the project, created when first needed and never inside the working folder or holding it, and give the user only that folder's path; drifting renders, the verdict, and its crops stay in the working folder. When the pool runs out, show the samples that passed and name the gap.

## Choice

10. Show the passing samples with their theses. When none fits, deal the next five undealt candidates in the kept order, as in steps 8 and 9; once the pool is empty, derive a new pool only in a fresh context given the intake and the directions already shown, never a result, and deal it as in steps 7 to 9. Mention once that the user may instead take the category standard played straight; never recommend it or count it among the samples, and render it into the shown folder, created if absent, only when they take it, without the slop check, recording that convention as their decision with its reason.
11. The user may mix samples. Render a mix into the working folder in a fresh context given only the samples it mixes and the user's instructions, check it like any sample, and copy it into the shown folder only once it passes; never give the user any other folder's path for it. A mix that drifts is not shown: say so, without its findings, and let the user choose another mix or a passing sample.

## Canon

12. Draft `canon.md` from the chosen sample in the shape [Canon file](canon-file.md) defines: `## Structure` records the sample's structure on the four axes, and every rule names the alternative it rejects and what about this product rules that alternative out. When a written rule and a sample disagree, ask the user to reconcile them.
13. Show the draft: it becomes canon only once the user approves it. Then add a change-log entry recording the approval with the user's reason, write `.canon/<slug>/canon.md`, copy only the approved sample renders into that folder, link them under `## Samples`, and check the canon. A repair that changes what a rule means needs the user's approval again.
