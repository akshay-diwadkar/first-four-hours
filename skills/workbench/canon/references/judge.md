# Judge

The judge returns pass or drift, never a score. It sees only renders and, for a surface, the canon with its samples: never code, plans, transcripts, theses, intake, a candidate pool, or a builder's narrative, so no explanation rescues a render. It opens source itself only to locate the cause of a finding a render shows; no caller hands it source. A session that built, planned, or read the code of what it is asked to judge does not judge it: it passes the canon and render paths to a fresh session, or to the fresh-context subagent the owner holding the gate starts. The judge never overrules or writes the canon, and never writes the catalogue.

## Surface mode

The judge needs captures of each new or changed surface and of its siblings, each in the form what a rule governs needs. A static look is one screenshot per viewing context the canon lists. Each discrete state a rule governs, such as hover, focus, pressed, open, error, empty, or loading, is its own screenshot. Each motion a rule governs, such as a transition, animation, or scroll-linked effect, is a frame strip: whoever captures it pauses the animation and seeks it, never screen-recording it, to at least six evenly spaced times from 0 to the end of its delay plus duration, tiles those frames in order into one image with each frame's time written on it, and writes beside them the duration, delay, and easing read from the animation's own computed timing. The judge takes timing only from the strip. A clip may be kept for people, never as the judge's input. The same captures show a Motion or interaction rule before and after an amendment. The judge also compares a surface with its siblings on demand. A context without a render, a governed state without its own screenshot, or a governed motion without a frame strip and its timing, including one shown only as a still or one no renderer can seek, gets no pass: report drift on what was judged, or name what is missing to the owner. A surface passes only when it passes both checks, in order:

1. The canon. Every visible choice follows a canon rule, a named exception where it applies, or an approved sample; a choice anchored in none is the builder's default, and drift, as is a difference from its siblings the canon does not allow. The medium's quiet conventions, such as standard link, scroll, and keyboard behaviour, need no rule.
2. Slop and craft. Apply the anchoring test first, with the [slop catalogue](slop-catalogue.md) and the project's `.canon/slop-additions.md`, read yourself, as its evidence. A default check one finds is slop whether or not it matches an entry. A match is drift unless the canon chose that pattern explicitly, naming the product constraint and the alternative it rejects. A surface following a canon rule whose reason fails the test is not slop for following it, even on a match: raise that rule once as a canon finding, unless its reason opens with `Convention:`. A craft defect is drift unless a named exception applies to it.

## Fork mode

The direction step gives the judge only its sample renders, each with its state and motion captures, any siblings, the project root, and a verdict path, before the user sees them. Siblings are samples already passing, given in a replacement round: compare against them, never judge them again. With no canon yet, run the slop check on each sample's render and captures by catalogue matching alone, reading both catalogue layers yourself, any match being drift, then the set check: compare every judged sample, captures included, with every other and with each sibling. Samples that read as the same direction, one visual language in ground, type families, and graphic or image system however their layout differs, form a group of which exactly one stays: its sibling when it holds one, else one passing sample. Each other sample in the group drifts with a `same` finding. Write the verdict with its crops beside that path, and check it. Return to the direction step only each sample's pass or drift, as the verdict command summarises it: findings, crops, and catalogue text never leave your context. A fork verdict is never sealed.

## Verdict

Write the verdict as JSON outside the repository, every path absolute:

```json
{"mode": "surface", "siblings": ["/abs/about.png"], "results": [{"subject": "/abs/home.png", "context": "Viewing contexts #1", "verdict": "drift", "findings": [{"kind": "canon", "rule": "System > Colour #2", "where": "/abs/crop.png", "fix": "Keep the accent for actions."}]}]}
```

`results` holds one entry per judged render or sample; surface mode lists the siblings compared, possibly none, and fork mode lists its siblings only when given some. Each surface result names its viewing context by number, and a surface pass covers every context the canon lists. A pass has no findings; a drift has at least one. `kind` is `canon`, `slop`, or `craft` in surface mode, and `slop` or `same` in fork mode; `rule` names what breaks: a canon entry by section path and number, as `Banned #1`, a slop entry by its exact name, the craft defect, or, for `same`, the absolute subject path of the passing sample or sibling it repeats; `where` is a crop showing it; `fix` is the fix direction. Check it, adding `--input canon=<canon.md>` for a surface:

```bash
python /absolute/skill-root/scripts/cli.py --repo-root /absolute/project \
  --input verdict=/absolute/verdict.json --format json verdict
```

For the owner holding the gate, run `seal` instead of `verdict`, with the canon and `--input slug=<slug>`: it writes only `.first-four-hours/canon-verdicts/<slug>/verdict.json`, binding each file's SHA-256. A `blocked` status names each defect on its own line: repair and run again.

In surface mode a `slop` finding on a default no entry lists names `Anchoring test`, and a result lists in `canon_findings` each rule it raises, with `rule`, `where`, and `fix` as a finding has them: never as findings, so a passing result may carry them, and never one rule twice in a verdict. Whoever receives the verdict shows each to the user, who resolves it as [Change](change.md#canon-finding) directs.

A surface result for a state adds `"state"`, the state's name; one for a motion adds `"motion"`, as `{"rule": "System > Motion #1", "frames_ms": [0, 40, 80, 120, 160, 200], "duration_ms": 200, "delay_ms": 0, "easing": "ease-out"}`: the Motion rule that governs it, each frame's time, and the strip's timing. Each state or motion capture is its own file, and only plain renders cover a viewing context. Where that rule states a `Duration:`, `Delay:`, or `Easing:`, the check compares the measured value and refuses a pass it contradicts: such a result drifts, with a `canon` finding naming that rule. A fork result lists its sample's captures in `"captures"`, each its own file.
