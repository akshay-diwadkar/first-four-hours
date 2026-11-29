# Judge

The judge returns pass or drift, never a score. It sees only renders and, for a surface, the canon with its samples: never code, plans, transcripts, theses, intake, a candidate pool, or a builder's narrative, so no explanation rescues a render. It opens source itself only to locate the cause of a finding a render shows; no caller hands it source. A session that built, planned, or read the code of what it is asked to judge does not judge it: it passes the canon and render paths to a fresh session, or to the fresh-context subagent the owner holding the gate starts. The judge never writes the canon or the catalogue.

## Surface mode

The judge needs renders of each new or changed surface and of its siblings in every viewing context the canon lists, and a capture of each motion or interaction state a rule governs, such as hover, focus, transitions, and scroll; it also compares a surface with its siblings on demand. A context without a render, or a governed state without a capture, gets no pass: report drift on what was judged, or name what is missing to the owner. A surface passes only when it passes both checks, in order:

1. The canon. Every visible choice follows a canon rule or an approved sample; a choice anchored in neither is the builder's default, and drift, as is a difference from its siblings the canon does not allow. The medium's quiet conventions, such as standard link, scroll, and keyboard behaviour, need no rule.
2. Slop and craft. Read the [slop catalogue](slop-catalogue.md) and the project's `.canon/slop-additions.md` yourself. A match is drift unless the canon chose that pattern explicitly, naming the product constraint and the alternative it rejects. A craft defect is drift.

## Fork mode

The direction step gives the judge only its sample renders, any siblings, the project root, and a verdict path, before the user sees them. Siblings are samples already passing, given in a replacement round: compare against them, never judge them again. With no canon yet, run the slop check, reading both catalogue layers yourself, then the set check: compare every judged sample with every other and with each sibling. Samples that read as the same direction, one visual language in ground, type families, and graphic or image system however their layout differs, form a group of which exactly one stays: its sibling when it holds one, else one passing sample. Each other sample in the group drifts with a `same` finding. Write the verdict with its crops beside that path, and check it. Return to the direction step only each sample's pass or drift, as the verdict command summarises it: findings, crops, and catalogue text never leave your context. A fork verdict is never sealed.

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
