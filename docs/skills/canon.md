# Canon

`/canon` keeps one deliberate design direction per product, the one you approved, in a committed `canon.md` that every later surface follows: website, app, document, and slide deck. This version defines the canon file, checks that a canon holds every part, and keeps a catalogue of generic design and copy patterns, called slop, that grows from your own slop calls, and judges a surface's renders or direction samples, returning pass or drift with each finding naming what it breaks, and takes you from a brief to an approved canon through rendered direction samples. It belongs to the Workbench domain.

## When to use it

Use it to choose a product's design direction, or when you write or review a product's `canon.md` and want to know it holds every agreed part. To plan or build interface code, use [`/blueprint`](blueprint.md) and [`/construct`](construct.md); in this version neither reads a canon.

## What you get

A committed folder `.canon/<slug>/` at your repository root holding `canon.md` and the sample renders it links. `canon.md` states the product's character and voice, its translation into each medium, the concrete system, its structure, the viewing contexts it supports, its handling of empty, error, loading, and dense states, what it bans, its samples, the paths it governs, and a change log, with every rule naming the alternative it rejects and why. The check reports `complete`, or names each missing or malformed part. When you call slop the catalogue missed, canon adds it to a committed `.canon/slop-additions.md` with your words as the reason; the catalogue shipped with the skill grows only through a reviewed change to First Four Hours. Choosing a direction shows you up to five rendered samples that differ in look as well as structure and passed the judge's check, which drops a sample that reads as the same direction as another, each with a short thesis and the product's hardest state; you pick or mix one, and canon drafts the canon from it for your approval. When you name only dislikes, it first shows you a sheet of unlike visual languages to react to. The judge sees each interaction state a rule governs as its own screenshot and each motion as a strip of timed frames carrying its measured timing, direction samples included, so in a medium with motion you see it, judged, before you approve a rule for it. A verdict refuses a pass whose measured timing contradicts a Motion rule's stated Duration, Delay, or Easing, and a motion result with fewer than six rising frame times. A judged surface's verdict is sealed in .first-four-hours/canon-verdicts/<slug>/verdict.json. A canon changes only through a change you approve: an amendment, or a named exception when you override a drift call (a case that breaks a Motion rule's stated timing instead gets its own Motion rule), each shown before and after, or a redirection that reruns the direction choice. Each is logged with your reason, the latest log entry carries the canon's digest, and check fails a canon that no longer matches it, and canon then re-judges the affected surfaces and tells you which are now out of date, as new work.

## Why it's built this way

Model-made design swings between runs and between surfaces of one product, and the model cannot reliably see its own drift. A written canon held to one shape gives every later session the same direction to follow. Nothing becomes canon without your explicit approval, and the written `canon.md`, not a sample, is the authority.

## Source

[`/canon`'s contract](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/canon/SKILL.md)
