# Construct

`/construct` carries out a sealed `/blueprint` plan: it applies each instruction in order, runs the plan's verification, compares the final diff with the plan, and reports. It belongs to the Workbench domain.

## When to use it

You have a sealed `blueprint.md` and want it implemented faithfully, possibly by a cheaper model than the one that planned it.

## When to use something else

- Without a sealed plan, start with [`/blueprint`](blueprint.md). `/construct` does not plan.
- To review the finished change, use [`/assess`](assess.md).

## How to start it

Start it yourself with `/construct`, or the agent may start it when your request matches. It needs a Git worktree. Start it in a fresh session, or let the agent run it as a subagent: the sealed plan carries every decision, and a fresh context keeps `/construct` from re-reading the whole planning conversation on each of its steps. That subagent is `ffh-constructor`, on the model you chose, when [`/provision`](provision.md) set one up, otherwise a generic subagent on the session's model. When `/blueprint`'s handoff starts that subagent, the agent rechecks its outcome in your repository before reporting and runs any canon judge or conformance review the subagent could not start. For example:

```text
/construct : Implement the sealed blueprint in .first-four-hours/blueprints/<task-slug>/blueprint.md.
```

The request is one line because the plan already made every decision.

## What happens

`/construct` checks the plan's seal and that the files it was planned against have not changed. It then implements each instruction in order, writing any text the plan fixes exactly as declared, and proves each step that declares proof, with at most three attempts per step. It may repair its own coding mistakes, but it never changes the plan's method, scope, or decisions. After the last instruction it runs the plan's verification. When the plan lets it repair what canon's judge finds on its renders, it starts a fresh judge and repairs only drift the canon settles, within the files and rounds the plan allows. Then it compares the final diff with the plan once. It writes no state of its own, so a resumed run rereads progress from the worktree. It never edits the plan and never commits.

## What you get

Your worktree with the change applied, and a report of the instructions, proof results, checks run before the change, each final verification command with its expected result and whether the output met it, any repair it made to lines a plan's declared text wrote or bordered, flagged as a plan defect, whether protected paths and HEAD are unchanged, and the canon judge's rounds and last verdict, or that it could not start the judge. Conditions marked `Owner gate:` are listed as pending for their owner.

## When it stops

| Result | Meaning | What to do |
| :--- | :--- | :--- |
| Completion report | Every instruction is applied, verification passed, and the diff matches the plan. | Review the result, settle the owner gates, then commit and open a pull request. |
| `verification-incomplete` | A check the plan declared environmental did not finish. | Run `/construct` again when the environment is healthy. An incomplete check is never a pass. |
| `plan-contradiction` | The plan is stale, wrong, or incomplete against the actual code, a prediction it declared failed and the plan says to stop, or canon's judge found drift the plan does not let it repair. | Run a new `/blueprint` with the original request and `/construct`'s evidence, then a fresh `/construct`. |
| `protected-work-conflict` | Continuing would overwrite unrelated uncommitted work. | That work's owner resolves it, then run a fresh `/construct`. |
| `safety-contradiction` | A safety check failed or the baseline moved, for example HEAD changed. | Restore a trusted state, then run a fresh `/construct`. If a verification command changed the worktree, restore a trusted state, then run a new `/blueprint` with the original request and `/construct`'s evidence before a fresh `/construct`. |
| Stopped with evidence | A step failed its third attempt, or a resume cannot verify earlier progress. | Judge the diff, then run a fresh `/construct` from a trustworthy worktree, or take the evidence back to `/blueprint` when the plan is at fault. |

## Why it's built this way

**The failure it prevents.** The most dangerous executor is the helpful one: it meets a decision it does not understand, and improves it. Ordinary implementation agents drift from instructions: they redesign while coding, take a shortcut the plan ruled out, or "improve" a decision they do not understand. `/construct` makes execution follow the plan reliably, so a weaker, cheaper executor can carry out a strong planner's decisions faithfully.

**What it refuses, and why.** It never changes the plan's method, scope, or decisions, and never edits the plan. It fixes its own coding mistakes, but when the plan disagrees with the actual code it stops with `plan-contradiction` and its evidence instead of improvising. An executor that quietly patches planning gaps has become the planner, without the planner's grounding or challenge. It keeps no state of its own, so a resumed run rereads progress from the worktree instead of trusting an earlier success message.

**Floor and ceiling.** A weaker executor gets ordered steps, exact text to write verbatim, proof for each step with a bounded number of attempts, and a final comparison of the diff with the plan. A stronger executor still writes its own code for every step the plan specifies in prose; pseudocode fixes decisions, not wording.

## Related skills

Fix review findings that still need a decision the same way: plan the fix with a new `/blueprint` and apply it with a fresh `/construct`, so the planner keeps every decision. See [How skills hand work to each other](../concepts/handoffs.md).

## Source

[`/construct`'s contract](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/construct/SKILL.md)
