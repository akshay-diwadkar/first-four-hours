# First Four Hours subagents

[`/provision`](../skills/provision.md) writes up to eight subagents into your harness. Several skills hand them delegated work by name. The name, description, permissions, and instructions of each subagent are fixed by [Provision's agent definitions](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/agents.md); only the model and effort are yours. Every subagent may read and search files.

## What each subagent does

| Subagent | Job | Access beyond reading | Used by | When it is missing |
| :--- | :--- | :--- | :--- | :--- |
| `ffh-challenger` | Attacks a plan, proposal, or result in fresh context and reports every material gap. | A shell, for safe probes only. | `/blueprint`, for the two challengers of the one fresh challenge a Standard or risky plan gets, and for their second reading, of its findings and the text a repair or amendment changed; `/ideate`, for a Deep ideation's fresh challenge; `/assess`, for its clear challenge; `/reason`, for its challenger. | A generic subagent. `/blueprint` uses one at least as capable as the planner; when either of its two challengers does not launch or returns no review, in the first reading or the second, it takes that one's place on a Standard plan and stops a risky plan unsealed. |
| `ffh-reviewer` | Reviews a change against its requirements and reports material defects with evidence. | A shell, for running tests and checks only. | `/assess`, for its falsification slices. | A generic subagent. |
| `ffh-conformance` | Compares a final diff with its sealed plan and reports missing instructions, unauthorized changes, and broken preservation rules. | None. | `/construct`, for an earned conformance review. | A generic subagent. |
| `ffh-evidence` | Answers one bounded repository question with exact file and line evidence. | None. | `/architect` and `/diagnose`, for evidence workers that need only file reads; `/blueprint`, `/architect`, and `/diagnose`, for a large sweep of more than about 8 files or a whole-repository search. | A generic subagent for evidence workers. A large sweep is done by the main agent. |
| `ffh-researcher` | Answers one bounded research question from current sources and cites them. | Web search and page fetch. | `/ideate`, for a Deep ideation's research workers. | A generic subagent. |
| `ffh-constructor` | Runs `/construct` on a sealed plan and returns its report. | File edits, a shell, and loading skills, used as `/construct` directs. | `/blueprint`, when it hands a sealed plan to `/construct`. | A generic subagent. |
| `ffh-judge` | Judges renders against a canon, or direction samples for slop, in fresh context, and returns its verdict. | A shell, for canon's commands and the verdicts and crops canon's judge writes. | `/canon`, `/assess`, `/construct`, and whoever holds a canon owner gate. | A generic subagent. |
| `ffh-art-director` | Critiques one direction sample from its screenshots in fresh context, names the strongest of its versions, or names what a rough first screen's idea traces to in your intake, and returns text, never a verdict on a design's quality. | None. | `/canon`, for picks and mixes, and to trace each rough first screen. | A generic subagent. When none starts, a pick or mix goes to the judge as it stands, and no rough is shown. |

Only `ffh-constructor` starts subagents, and only `ffh-judge` and `ffh-conformance`, for the judge loop or conformance review its `/construct` run earns. When it cannot, because an agent is missing or nesting is off, it reports that work as earned and not run, and the agent that started it launches it or reports it as not run.

When a subagent that `/blueprint`, `/canon`, or `/construct` calls for is missing, does not start, or reports its tools unavailable before doing any work, that skill tells you which, what ran instead, and why; a run whose subagents all started says nothing about them.

## Choosing models

`ffh-constructor` owns a whole stage, so `/provision` recommends a model that can carry out a plan unaided rather than the cheapest model. `ffh-judge` and `ffh-art-director` work from images, so for each it recommends a model strong at visual judgment, never one chosen for being cheap. For the other five it recommends the cheapest model and effort likely to do the job well. [Provision](../skills/provision.md) describes how you choose.

## Harness differences

- On Codex and OpenCode the names use underscores, such as `ffh_constructor`.
- On Codex and OpenCode, `/provision` offers to raise `agents.max_depth` or `experimental.subagent_depth` to 2 in your user file, unless a project file sets it lower, and to remove it later. Claude Code nests unless `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` is 1. Only OpenCode holds `ffh-constructor` to its two agents; elsewhere you skip it or accept an instruction-only limit.
- `ffh-judge` and `ffh-art-director` are verified on Claude Code, whose subagents read images and PDFs. On Codex and OpenCode each stays unverified until you confirm it described a PNG.
- A read-only subagent with a shell could still change files through it, so on every harness its no-edit limit rests on its instructions. `/provision` asks you to skip such a subagent or accept that limit.

## batch-ops

When batch-ops is connected, `/provision` asks which subagents read, search, run commands, and edit only through batch-ops' `batch_read`, `batch_run`, and `batch_edit` tools, reading only images, PDFs, and notebooks natively, with all selected by default; [batch-ops](batch-ops.md) says how each harness enforces that. Changing that choice later takes a `/provision` rerun.

## Sources

- [Provision's agent definitions](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/agents.md)
- Delegation guidance: [`/architect`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/architect/references/delegation-protocol.md), [`/assess`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/assess/references/delegation-protocol.md), [`/blueprint`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/blueprint/references/delegation-protocol.md), [`/construct`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/construct/references/delegation-protocol.md), [`/diagnose`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/diagnose/references/delegation-protocol.md), [`/ideate`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/sensemaking/ideate/references/delegation-protocol.md), [`/reason`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/sensemaking/reason/references/delegation-protocol.md)
- `/blueprint` handoffs: [challenge](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/blueprint/references/challenge-and-rehearsal.md), [construct](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/blueprint/references/construct-handoff.md)
