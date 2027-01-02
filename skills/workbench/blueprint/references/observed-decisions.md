# Observed decisions

Read this when a decision's correctness shows only in the built result, such as a layout, an interaction, user-facing copy, an API's ergonomics, a performance tune, or a prompt's effect; wording whose bytes the request settles stays declared text. Settle each such decision from the first of these that exists, never leaving it to the executor:

1. The canon resolved per [Canon](#canon), else a source the user supplies, such as a mockup, design system, or reference: cite a repository file as `**Source:**`, else record the source in the request, and decide that the build matches it.
2. An earlier slice's observed result: the next plan, prepared afresh for the same request, records what was observed in Facts and the owner's verdict in the request.
3. A user question, asked once the current tree or a slice an earlier plan built gives the user something to look at.

With none of these, plan only the slice that produces the observation, with judged acceptance, once the request records the user's acceptance that this plan builds only that slice. Decide the slice's own choices as labelled provisional defaults, which the owner's verdict replaces in the next plan.

## Judged acceptance

Keep every check a Run can decide mechanical; judgment never replaces one. For the rest, a Run writes the observable, such as a screenshot, rendered page, or benchmark report, to a path that is not plan-bound; confirm with `git check-ignore` that it and every other path the tool writes are ignored, or have an earlier step add the ignore rule. Its `Expect:` proves only that the observable exists. The clause's Trace item cites that Run and adds `Owner gate:` naming who judges which artifact against what, as the request records; the gate carries acceptance. The owner judges after Construct, under a canon as [Canon](#canon) directs, else with a suitable design skill if one is installed, otherwise against the supplied design source or the request.

## Rendered output

For a user interface, the desk check's Design input states and exit paths include each supported viewport, empty and overflowing content, keyboard and focus order, and loading and error states. Each one a script can assert becomes a Run that opens the built interface at every supported viewport and checks it, starting and stopping anything it serves within its Timeout; narrow a browser dependency to one the host has, or ask the user, per [Incomplete gates](incomplete-gates.md). Only what remains goes to judged acceptance. For a surface a canon governs, capture each look, state, and motion as the canon skill's judge reference defines.

## Canon

Visual work changes how a website, app, document, or slide deck looks or moves. Match each repository-relative path that sets a surface's look, state, or motion against the `## Governs` entries of every `.canon/*/canon.md`, where `*` matches within one path segment and `**` across any number: the paths the request names before exploring, and every Location again before sealing.

- None: a plan creating an artifact or surface, or changing one beyond a narrow change, stops unsealed and routes to `canon`. For a narrow change, ask whether to make a canon first; only when the user declines, recorded in the request, settle it from the other sources above.
- One: run canon's `check` on it; unless it reports `complete`, stop unsealed and route to `canon`. Otherwise follow it.
- Several: ask the user which governs; never choose.

Under a canon:

- Cite the resolved `canon.md` as the `**Source:**` of every observed decision. A need none of its rules, named exceptions, samples, or art files settles stops the plan unsealed and routes to `canon`; resume once the user approves the amendment into `canon.md`, citing the amended file. Art its Art section names is that file copied unchanged to a new Location with no declared text, cited as its **Source:**, and compared byte for byte with it by a Run, never redrawn. No Location lies under `.canon/`: only `canon` changes a canon, with the user's approval.
- Each change to a governed surface's look, state, or motion gets judged-acceptance Runs rendering each changed surface and every unchanged sibling, each surface in the same medium whose path the canon's Governs entries match, in every viewing context the canon lists; each such Run's Expect line names every render it writes with its context, as Viewing contexts #N, and marks each sibling. A context no Run can render is a gap whose acceptance the request must record; the request names each one as Viewing contexts #N, and the judge lists it as unrendered, so the sealed verdict is incomplete, never a pass, and never a repair clause.
- The clause's `Owner gate:` names canon's judge against the resolved `canon.md`. After Construct, the owner holding the gate starts the judge in fresh context with only the canon, its samples, and the renders, and seals its verdict; a pass meets the gate, as does an incomplete verdict whose canon digest matches the cited canon and whose every unrendered context the request accepted by name; report any other incomplete verdict to the user, the gate unmet. No verdict from a judge that Construct or its launcher started during Construct's run ever meets it. Whatever a verdict's result, drift included, tell the user plainly which motion it lists as unchecked.
- A numbered Decision opening `Judged-render branch:` names the canon, a positive whole round limit, and the Locations, all among the plan's, that a repair may change. Its trigger is a drift verdict from canon's judge on those renders. When the canon settles every finding's fix within those Locations, repair with values the canon defines, rerun the render Runs, and judge again; otherwise, or once the rounds are spent, stop with the last verdict as evidence. Leave undeclared the text a repair may change, since Construct never repairs a line a declared block wrote or borders.
- Never judge renders yourself, hand the judge code, plans, or narrative, or read or pass on slop catalogue text.

A sealed `.first-four-hours/canon-verdicts/<slug>/verdict.json` whose `verdict` is `drift` is a handoff: plan its repair in a fresh task folder from a request you write outside the repository, citing the verdict and the canon as `**Source:**`. When the canon's bytes no longer match the verdict's `canon` digest, stop: its gate owner judges again. Carry its unrendered contexts, none when absent, into that request for the user to accept again. Every drift finding is a clause carrying its subject, context, `where`, and `fix`, never a slop entry's name; one whose fix the canon does not settle routes to `canon` as an uncovered need. Show the user each `canon_findings` rule to settle through `canon`; it is not a repair clause.
