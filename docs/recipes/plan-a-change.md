# Plan a change before your agent starts editing

Halfway through an edit, the agent reaches a fork. It picks a direction, quietly, and carries on. You find out which one it picked in review, or later.

An agent that starts editing before the decisions are made settles them halfway through, and redoes work when one turns out wrong. `/blueprint` settles every decision first and seals a plan. `/construct` then carries the plan out without reopening it, in the same session or a later one, possibly with a cheaper model.

## Use this when

- Another agent or a later session will implement it.
- A mistake would show up late or silently, or the decisions need to outlast this conversation.
- You know the outcome you want.

Size and stakes alone do not decide it. [`/blueprint`](../skills/blueprint.md) explains when your agent's plan mode is enough and what `/blueprint` gives you instead.

## Use something else when

- The cause of a problem is unknown: [Fix the bug without patching the symptom](fix-a-bug.md).
- The right structure is the open question: [Settle the structure before agents add parallel machinery](settle-structure.md).
- The change is finished and needs review: [Trust a change before you merge it](review-before-merge.md).
- The same agent will make the change while you watch, the path is obvious, and mistakes show up within minutes: your agent's plan mode is enough ([`/blueprint`](../skills/blueprint.md)).
- You are choosing which model plans, builds, and reviews the change: [Hand the build to a cheaper model without inheriting its bugs](delegate-the-build.md).
- The edit is small and clear: it needs no plan.

## Steps

1. Start `/blueprint` with the outcome, the constraints, and what must not change.
2. Answer only the questions it asks. If it shows you directions from [`/ideate`](../skills/ideate.md), the choice is yours, and its recommendation is not your approval.
3. Read the sealed plan's Goal summary. The seal proves the plan's shape and its binding to the files it read. Nothing is implemented yet.
4. Start `/construct` on the sealed plan in a Git worktree.
5. Read `/construct`'s report and settle the conditions it lists as `Owner gate:`. Then commit and open a pull request yourself, or with [`/pr`](../skills/pr.md).

## A worked scenario

*Illustrative: FreshCart is a made-up online grocery service, and this is not a recorded run. Excerpts are shortened.*

Near midnight, Søren Lindqvist, on call this week, watches the search graphs climb: someone is scraping FreshCart's public search endpoint. The plan has to be ready by morning, without breaking the partner integrations that call search all day, and nobody will be awake to watch the cheaper model that builds it overnight.

```text
/blueprint : Someone is scraping FreshCart's public search endpoint. Plan rate limiting that stops them; existing API clients must keep working unchanged, and a cheaper model will build this tonight with nobody watching.
```

`/blueprint` asks one question: should partner API keys be exempt? That is a product choice, and the answer changes the plan, so it goes to a person: Priya Raman, FreshCart's product owner, says yes. `/blueprint` does not ask where the limiter should go or how to test it; it reads the middleware chain and decides. While grounding, it finds that FreshCart already has a trusted helper for the client address, and plans to reuse it instead of reading a header any client could forge.

Before sealing, two challengers read the draft the way a faithful executor with no design authority would follow it, and one of them notices that `/search/suggest` shares the search handler. A faithful executor would have limited it too, without anyone deciding to. The planner makes that explicit, both challengers read the change, and the planner then seals the plan in `.first-four-hours/blueprints/search-rate-limit/`. [Anatomy of a sealed blueprint](../concepts/anatomy-of-a-blueprint.md) walks through this plan section by section.

```text
/construct : Implement the sealed blueprint in .first-four-hours/blueprints/search-rate-limit/blueprint.md.
```

`/construct` checks that the cited files have not changed since planning, then applies the steps in order. It writes the test from the cases the plan describes, each with its input, expected result, and the wrong implementation it rejects, sees it fail on today's code and pass after the change, runs the plan's verification, and compares the final diff with the plan. Its report ends with one pending item, the owner gate: the operations lead must confirm the limit suits production traffic. Nothing is committed until you decide.

Without that one explicit decision, the model working alone overnight would have limited `/search/suggest` too, and Søren would have woken to a behavior change nobody chose.

## You are done when

`/construct`'s report shows every instruction applied, the plan's verification passed, and the diff matching the plan, and you have settled its owner gates. The agent saying it is done is not the signal.

## If it goes wrong

- `/blueprint` will not seal: it is waiting on a question only you can answer, it is reporting a research limit for the direction the plan needs, two separate subagents could not run a risky plan's challenge or one returned no review, something the challengers rejected cannot be cut without leaving part of the request undone or unproven, or bringing back a problem already fixed, repairs after its challenge would have replaced the plan's basis, or the plan turned out risky only after its repair or in an amendment. Answer the question, decide what to do about the limit it reports, run it where subagents are available and return their reviews, accept the limit on what could not be cut, ask for a new plan, which gets its own challenge, or follow the next step its report gives for the failing premise ([`/blueprint`](../skills/blueprint.md)).
- `/construct` stops with `plan-contradiction`: run a new `/blueprint` with the original request and `/construct`'s evidence, then a fresh `/construct`. Never patch the plan ([`/construct`](../skills/construct.md)).
- `/construct` reports `verification-incomplete`: run it again when the environment is healthy. An incomplete check is never a pass ([`/construct`](../skills/construct.md)).
- `/construct` stops any other way: follow the table on [`/construct`](../skills/construct.md).
