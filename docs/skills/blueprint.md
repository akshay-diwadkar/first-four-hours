# Blueprint

`/blueprint` plans a repository change before anyone edits code. It settles every decision, grounds each one in the real project, and seals a plan that a fresh, weaker agent can carry out without making engineering choices of its own. It belongs to the Workbench domain.

## When to use it

- Someone other than the agent planning it will carry the change out: another session, a cheaper model, a headless or overnight run, a parallel agent, or a person.
- The context will not survive the work, such as a long change or one you expect to resume later.
- A mistake would show up late or silently: a migration, a compatibility promise, a public interface, an auth or security boundary, or a change that ripples across many consumers.
- The happy path is easy but the edges are not: corrupt state, cancelled processes, stale caches, partial failure.
- You want to review the decisions separately from the code, or plan mode already drifted from the plan you approved.
- You want a cheaper model to do the implementation. Comparable quality at lower cost is an aim of this design, not a measured guarantee.

Size and stakes alone do not decide it. `/blueprint` or plan mode, below, explains when your agent's built-in plan mode is enough.

## When to use something else

- To carry out a sealed plan, use [`/construct`](construct.md). `/blueprint` never implements.
- If the right structure is the open question, decide it first with [`/architect`](architect.md).
- If the cause of a problem is unknown, find it first with [`/diagnose`](diagnose.md).
- A small, clear edit may need no plan at all.

## Blueprint or plan mode

Many coding agents have a built-in plan mode: the agent proposes a plan, you approve it, and the same agent carries it out. `/blueprint` is not a more careful plan mode. Plan mode gets your consent before the work starts. `/blueprint` hands the work over, so that someone else, later, in another context, can carry it out without making engineering decisions.

**Marching orders and construction drawings.** A plan-mode plan is a platoon's marching orders: take the bridge by dawn, by the river road. When a fallen tree blocks the road, the platoon goes around it without sending for new orders. It can, because the soldiers who heard the briefing are the ones on the road, and they know what the orders are for. Plan mode works the same way. The agent that wrote the plan carries it out in the same session and works around obstacles as it goes, and that is by design.

A blueprint is a house's construction drawings. When the crew finds the lot two metres shorter than the drawings show where the porch goes, they do not shrink the porch themselves. The porch's size may matter for reasons the crew cannot see, such as drainage, the permit, or what the owner asked for, so they stop work and the architect redraws. In return, any crew can build from the drawings, hired months later, without ever meeting the architect, because every decision is on paper. `/blueprint` plans the same way. Every decision is settled before editing, `/blueprint` attacks it against the code (a Standard or risky plan also gets two fresh-context challengers), and it is sealed with the proof of completion fixed in advance: verification commands with their expected results, and a named check, or a named owner, behind each completion condition. `/construct` is the crew. When the code disagrees with the plan, it does not adjust the plan; it stops with `plan-contradiction`, and a new `/blueprint` redraws it.

**Questions to ask before you start.** The choice comes before the work, so ask questions that predict rather than judge in hindsight:

1. "If the executor hits a fork halfway, who decides?" If the agent can decide while you watch, plan mode is enough. If nobody should be deciding in the middle of an edit, use `/blueprint` to settle the fork before editing starts.
2. "If a decision here goes wrong, how soon would it show?" If within minutes, while you watch, plan mode catches it in time. If it would only show in review, in production, or never, that is too late to catch it in the work: use `/blueprint`, which attacks the decisions before anyone edits.
3. "Will whoever builds this remember why?" The same agent in the same session will. Anyone else, or any later session, needs the decisions written down.

**The same change, planned both ways.** *Illustrative and shortened: FreshCart is a made-up online grocery service, and this is the rate-limit plan that [Anatomy of a sealed blueprint](../concepts/anatomy-of-a-blueprint.md) walks through, not a recorded run.* Someone is scraping FreshCart's public search endpoint, and a cheaper model will build the fix overnight with nobody watching. A plan-mode plan for it could read:

```markdown
1. Add rate-limiting middleware for the search endpoint.
2. Return 429 when a client goes over the limit.
3. Exempt partner API keys.
4. Add tests.
```

For an agent you are watching, that is a good plan. But each line hides a fork the agent would settle in the middle of an edit. The sealed blueprint settles each one before anyone edits:

| Plan-mode line | The fork inside it | The blueprint's decision |
| :--- | :--- | :--- |
| Add rate-limiting middleware | Where in the chain, and which client does each limit count? | Right after `authenticate`, keyed on the API key, or else on the address from the trusted `client_address` helper. Never the forwarded header, which any client can forge. |
| for the search endpoint | `/search/suggest` shares the search handler. Is it limited too? | Yes, stated in the Goal and the completion conditions after a challenger noticed it. |
| Return 429 | What else does the response carry, and does the handler still run? | 429 with Retry-After set to the whole seconds until the next token, and the handler is not called. |
| Exempt partner API keys | How does the code know a partner key? | Any key in `settings.PARTNER_KEYS` skips the limit. |
| Add tests | Which tests would catch a wrong limiter? | Four cases, each naming the wrong implementation it rejects: a limiter that never fires, one bucket shared by every client, a limit keyed on the forgeable header, and an ignored exemption. The new test must fail on today's code before the change. |

With you watching, the agent settling these forks as it goes is fine, because you would see the forwarded header in the diff. Overnight, each fork is a guess nobody reviews until morning. One wrong guess opens the limit to anyone who forges a header, and another limits `/search/suggest` without anyone deciding to.

**Where judgment lives.** In plan mode, judgment happens during execution, hidden in the edits. "Update the callers" is enough of a plan, because the agent finds the callers and decides each one as it goes. In `/blueprint`, judgment happens before execution, and it is attacked rather than only approved by you: `/blueprint`'s own pre-mortem walk, plus two fresh-context challengers for a Standard or risky plan, hunts for the input, exit path, or consumer the plan missed.

**What the cost buys.** Plan mode does not avoid the cost of judgment. It defers it and hides it inside the work, where a wrong turn costs the most. `/blueprint` pays that cost up front and makes it visible, even when the change would have gone fine. It can be cheaper overall when execution is delegated, repeated, or resumed, because the judgment is paid once and the execution can use a cheaper model; like the cheaper-model aim above, that is not a measured result. Stakes alone do not decide it: a low-stakes change handed to a cheaper model still benefits from construction drawings, and a high-stakes change you steer live, diff by diff, may be well served by marching orders.

**`/blueprint`'s limits.**

- A seal is mechanical. It proves the plan's shape and its binding to the files it read; whether the plan is ready is still a judgment, and `/blueprint` reports the two separately.
- Decisions are fixed once the plan is sealed. That hurts work where building is how you learn, such as UI tuning, spikes, or exploratory refactors: each surprise becomes a stop and an amended plan instead of a quick detour.
- The planner only probes the code as it is now and never runs the planned change, so it cannot learn what only building reveals.
- Unsettled structure belongs in [`/architect`](architect.md) first, and an unsettled choice of solution in [`/ideate`](ideate.md) first. `/blueprint` asks `/ideate` itself when it finds no viable direction, but a plan cannot settle a choice you have not framed yet.
- For a small, clear edit, the formality is pure overhead.

**When plan mode is enough.** Stay in plan mode when these hold and none of the reasons under When to use it applies:

- The same agent will carry out the plan in the same session, with you watching.
- The path is obvious, and the risk is in the typing, not the decisions.
- Mistakes surface within minutes.
- The change is local and easy to reverse.
- Building is how you learn.

There is also a middle path: start in plan mode, and switch to `/blueprint` when the plan grows "I'll check whether…" clauses, touches consumers you had not counted, or reaches a choice that is yours rather than an engineering detail.

## How to start it

Start it yourself with `/blueprint`, or the agent may start it when your request matches. Say the outcome, the constraints, and what must not change. For example (illustrative):

```text
/blueprint : Plan the migration that splits our 40-million-row orders table into monthly partitions without downtime. Checkout keeps writing throughout, last quarter's revenue report must match to the cent, and a cheaper model will build this overnight with nobody watching.
```

## What happens

1. `/blueprint` asks only questions whose answers change the correct solution, such as the outcome, compatibility, tradeoffs, or scope. It decides files, seams, and tests itself. When the work is a child of a parent or epic issue, it copies the parent's constraints for its children word for word into its request and checks the plan against the parent's text, which it also gives both challengers when the plan has them.
2. It reads the repository and probes its current state, asking the questions only you can answer in at most two batches: what it can see at the start, and what exploring turns up. It never builds or runs the planned change, not even in a scratch copy. It walks each decision through the inputs and exit paths it must handle, keeps open questions and the trace of your request's clauses visible in the session, and checks each verification command before writing anything: that what it reads exists by then, that a test fails on a plausible wrong implementation, that it launches the way `/construct` runs it, and that it fits the repository's limits.
3. When no viable solution is apparent, or the evidence cannot rank materially different directions, it asks [`/ideate`](ideate.md) for options inside the same run. You make the final choice unless you already chose or delegated it.
4. It writes the plan once, then challenges it at the depth its tier sets. A Quick plan, the default, gets a self-check. A Standard plan is one whose consumers outside the changed package or propagation to other files matter. A Critical plan is one that changes a validator, a shared runtime, or the seal runtime, could use up the room left under a deadline, changes a contract another skill, package, or service parses or executes, or has irreversible or outward-facing effects. A change that only updates a skill's version number counts as none of these. A Standard or Critical plan gets exactly one fresh challenge: two fresh-context challengers read it at once, neither seeing the other's findings, each given the request, the plan, and the premises it rests on. Each is the `ffh-challenger` subagent when [`/provision`](provision.md) set one up, otherwise one at least as capable as the planner. One goes deepest on whether the plan works and its tests would fail if it did not, the other on whether it delivers the request and agrees with all that reads what changes, and each reports anything serious on the other side too. Their attack assumes an executor competent at local coding but without design authority built the plan literally and review rejected the result, then writes that review, backing each failure case with a fresh look at the code; code transcribed into the plan is one of its findings. When either does not launch or returns no review, a Critical plan stops unsealed, and on a Standard plan `/blueprint` takes that one's place. `/blueprint` repairs every supported finding in one pass, then both challengers read only the findings and the changed text, for whether each finding is settled and whether a change breaks anything beside it. What fails is cut, which only deletes and never rewrites, so the checking ends; when no cut can remove a failure without leaving part of the request undone or unproven, or bringing back a problem already fixed, `/blueprint` asks you, naming any kept command that would make the build stop, and seals only if you accept that limit: the failing text then stays as both read it, and only your request records the acceptance. An amended plan's changed text gets that second reading alone, even when the plan was already Critical. Unless you ask for a new plan, the plan is only amended when the build stopped on it or the build's own conformance review found a departure from it, when you changed your request or corrected the plan before the build started, or when its draft moves to a fresh folder. Any other Standard or Critical plan you ask for is new and gets its own challenge, including one written in place of a plan not yet built, one written after you saw an earlier part of your request built, even when that build stopped, one from review or audit findings, and one you ask for after a plan stopped unsealed. No new plan starts unless you ask. A plan that turns Critical before its repair launches any challenger that has not returned a review of it, and stops unsealed if one still does not; when both have, `/blueprint` runs the full attack itself. A plan that turns Critical after its repair, or when a challenged plan is amended, starts no new challenge and stops unsealed. For every plan, `/blueprint` decides each input, state, configuration, or environment that could still break a rule the change must never break, and how the plan refuses or tests it; the Critical attack lists them again from source, independently of the plan, and checks the plan against each. Every plan also needs proof that fails when a guard the code relies on for such a rule is removed, unless another guard already stops every input that could reach it, and any test stand-in a plan's proof relies on must answer as the real thing it replaces would.
5. It checks every piece of wording the plan delivers, such as skill guidance, and each completion condition against what the request's clauses require, not the plan's own restatement, including wording changed after any challenge. It confirms from source each claim that wording makes about the repository or its tools, and checks the drafted wording for contradictions with the section it lands in and any other text describing the same behavior. Then it seals the plan and reports its path and tier. Its tiered challenge is its adversarial review, so it has no [`/reason`](reason.md) checkpoints; it consults `/reason` only when its judgment is stuck.

`/blueprint` plans in your session.

## What you get

A sealed `blueprint.md` next to a frozen copy of your request, `request.md`, in the ignored folder `.first-four-hours/blueprints/<task-slug>/`. The plan states the goal and its tier, the facts the executor could not see for itself with their cited source files, the non-obvious decisions, ordered instructions with their target files, verification commands with expected results, any prediction only building can settle, tied to the command that settles it with the fallback or stop to follow when it fails, and a trace. The trace has one line per clause of your request, naming the steps that carry it and the check that fails without it. A clause that only you or another named owner can settle is marked `Owner gate:`. Exact wording is given as small edits or anchored replacements, never as whole old and new paragraphs. Read the plan's Goal summary before you go on. The seal proves only the plan's shape and its binding to the inspected files; nothing has been implemented or verified yet. The report ends with a prompt for [`/construct`](construct.md); run it in a fresh session or subagent, since the plan carries every decision. As a subagent, the agent uses its `ffh-constructor` subagent when [`/provision`](provision.md) set one up, otherwise a generic one as before, and rechecks the run's outcome in your repository before reporting it, starting canon's judge for a run that could not.

## When it stops

- It does not seal while a question only you can answer is open.
- For visual work, it stops without sealing and sends you to [`/canon`](canon.md) when no canon governs a new artifact or surface or a change beyond a narrow one, when the governing canon fails `/canon`'s check, or when the plan needs something that canon does not settle; once you approve the canon or its amendment, it plans under it. When several canons govern one path, it asks you which.
- It does not seal with a known gap in what you asked for or in a rule the change must never break unless you accepted that gap, which your request then records.
- If `/ideate` can only report a research limit for the direction the plan needs, `/blueprint` reports that limit to you instead of sealing.
- If either of a risky plan's two challengers does not launch or returns no review, it stops without sealing.
- If repairs after the challenge would replace the plan's basis or architecture, or the plan turns out risky only after its repair or in an amendment, it stops without sealing and names the failing premise or the risk, with a question for you only when that premise is yours to settle.

`/construct` never changes a sealed plan. When you change your request, or point out something the plan left out or got wrong, which then joins your request, before `/construct` starts, `/blueprint` amends the plan, in the same task folder unless a file it was sealed against has changed or a file it would create already exists, and the changed text of a plan already challenged gets the second reading alone. Ask for a new plan, which gets its own challenge, when you want the work planned again another way, or when you change your request after `/construct` has started and the change does not answer its stop or its conformance review. A new plan can ask which files the earlier plan relied on are unchanged since it was sealed, and reuse what it read from those files instead of reading them again.

## Choosing models

`/blueprint` is also meant to raise the planning floor: when only an executor-level model is available, it should help that model plan better than it would unaided. Like comparable quality at lower cost, this is an aim, not a measured guarantee.

When plan quality matters most, use your strongest affordable model for planning. The executor can be cheaper because the plan already settles every decision: give that model to the `ffh-constructor` subagent in [`/provision`](provision.md). `/blueprint` runs both challengers for Standard and risky plans, on the model you gave its `ffh-challenger` subagent in [`/provision`](provision.md), otherwise on one at least as capable as the planner, as step 4 of What happens describes.

The repository's tests prove the planning and execution mechanics with deterministic fakes and no live models; they say nothing about model quality or cost. To compare for yourself, run the same request through different planner and executor pairings by hand, each from the same base commit with a fresh task folder, and compare the outcomes and token use. That comparison is optional and outside repository validation.

## Why it's built this way

**The failure it prevents.** "Update the callers" sounds like a plan. It is really a dozen decisions, made one at a time inside edits nobody reads until review. Plan mode writes marching orders, and the same agent works around obstacles as it goes; `/blueprint` draws construction drawings meant to let someone else, later, build without improvising. [`/blueprint` or plan mode](#blueprint-or-plan-mode) says when each is right. An agent that starts editing before the decisions are made settles them halfway through, and every wrong one is paid for in rework. `/blueprint` settles every decision first, grounded in the real project, so that a fresh, weaker executor can carry out the plan without engineering choices of its own. Strong planning followed by cheaper execution, at quality comparable to a strong model doing everything, is the aim of the design, not a measured guarantee.

**What it refuses, and why.** It never builds or runs the planned change, not even in a scratch copy, and it never writes the implementation or its tests into the plan. Code the planner never ran would be untested code the executor copies. Decision-complete is not code-complete: prose by default, pseudocode only where prose cannot settle the control flow, and exact text only for textual data whose bytes are the decision, such as wording, configuration, or test data. The seal refuses exact text on a code or test file unless it is an anchored edit of at most two lines. It also refuses a completion condition that names no proof the plan authors, and a command that names a file before the step that creates it. It never asks you to choose a file, a seam, or a test, because those are its job. It does not seal until the draft has been read the way a faithful executor with no design authority would follow it: by `/blueprint` itself and, for a Standard or risky plan, also by two separate fresh-context challengers.

**Floor and ceiling.** A weaker planner is pushed to ground every claim in the code, to account for each input, exit path, and consumer its change affects, and to write verification that would catch a wrong result, which takes it past what it would plan unaided. A stronger planner chooses any mechanism the evidence supports. "Minimum sufficient" means removing unneeded work, never cutting a decision the executor needs. [Anatomy of a sealed blueprint](../concepts/anatomy-of-a-blueprint.md) shows what this produces.

## Related skills

`/blueprint` can plan from a [`/diagnose`](diagnose.md) finding, an [`/architect`](architect.md) decision, a [`/ticket`](ticket.md) scope, or the findings of a sealed [`/assess`](assess.md) review or [`/temper`](temper.md) test audit, all of them or the ones you name, or from a sealed [`/canon`](canon.md) verdict that found drift. For visual work it follows the canon that governs each artifact: the canon is the source of its design decisions, and canon's judge is the owner gate that accepts the built result. When it plans tests, it shapes them by `/temper`'s test design rules if `/temper` is installed. `/construct` carries out the result. See [How skills hand work to each other](../concepts/handoffs.md).

## Source

[`/blueprint`'s contract](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/blueprint/SKILL.md)
