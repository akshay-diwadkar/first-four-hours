---
name: construct
description: "Implement an existing sealed `blueprint.md`; run its Verification; report completion, incomplete verification, or contradiction; skip planning-required work."
metadata:
  version: "2.4.1"
  implicit-authority: sealed-blueprint
---

# Construct

## Authority

Construct persists no execution state and creates no execution artifact. Blueprint owns every planning decision; Git worktree state owns the implementation delta. Discovery is evidence, not authority: it cannot expand a sealed Blueprint. The Blueprint stays byte-for-byte unchanged. Preserve unrelated dirty work; execution requires a Git worktree. Scripts prove mechanics only; the agent owns attribution, scope truth, and completion.

## Command

```bash
python <construct>/scripts/cli.py --repo-root <repo> --input blueprint_file=<blueprint.md> --input phase=before --format json verify
```

Judge criteria first; follow `next_command` when present, else `required_action`.

## Smooth execution loop

1. **Intake.** Read [Execution contract](references/execution-contract.md) once, then run `verify` before for fresh work, `status` for resume. For dirty targets, non-Git paths, concurrent, destructive, or recovery work read [Safety](references/safety-and-recovery.md). Read the whole Blueprint before editing; when a caller quotes or paraphrases it, reread that step and work from its sealed text. Each turn re-reads your context, so issue independent reads and checks together, calling alone only when the input depends on an earlier result.
2. **Implement** each `### N.` in order. `apply` writes declared blocks, never by hand: with `Red:`, `apply` Frozen, write prose tests, `prove` its declared red, then `apply` Exact. Implement the rest, then `prove` green with the caller-held next unused attempt and follow its forward guidance. Repair only what Blueprint settles; otherwise stop as `plan-contradiction`.
3. **Verify.** Run `verify` phase `after`; judge every `Expect:`. Execute Runs only through `verify` or `reverify`, on resume too. Repair locally only when Blueprint fixes the answer, then `reverify` from the earliest invalidated Run line. A shown declared `Incomplete:` outcome ends as `verification-incomplete` after step 4. Else stop with plan-contradiction evidence. Once every render Run passed, a plan with a judged-render branch runs the [judge loop](references/delegation-protocol.md#judge-loop). Timeout or mutation failures are unsafe, never `reverify`.
4. **Reconcile and report.** Compare the final diff against the sealed Blueprint once, per the Execution contract. Consequential behavior or safety risk, meaningful propagation, indirect verification, or a hard-to-observe acceptance condition earns an [Earned Conformance Review](references/delegation-protocol.md); else none. Report instructions, each Proof run and Run with its `Expect:` and quoted output showing whether it met it, unrecoverable red gaps, notices, as a plan defect each repair you made to lines a declared block wrote or bordered, any caller quote the Blueprint lacks, the judge loop's rounds and last verdict, or that it was earned and not run with its render paths, whether a review was earned, run, or earned and not run, and whether protected paths and HEAD are unchanged.

## Exceptions

Stopping ends the Construct run: `plan-contradiction`, `protected-work-conflict`, or `safety-contradiction`, reported with exact evidence. [Failure, resume, and stopping](references/failure-and-resume.md) owns failing Runs, resume, and what happens next.

Final and stop reports name each ffh-* agent (or ffh_ spelling) the run called for that was missing, did not launch, or reported its tools unavailable before doing any work, with what ran instead (a generic subagent or nothing) and why, and end with one optional next step fitting this outcome, after a stop its recovery owner's: a fenced, self-contained prompt naming any repository, issue, PR, or artifact it needs, or say none is needed. Only a "yes" starts it, via any skill it names, but the user runs a `charter`, `diagnose`, or `ticket` step as its `/<skill>` command.
