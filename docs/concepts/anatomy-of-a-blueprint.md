# Anatomy of a sealed blueprint

A sealed `blueprint.md` is the file a weaker agent will carry out without making engineering decisions of its own, so every part of it has a job. This page walks through one plan, section by section, and says why each part is there.

The plan is illustrative. It belongs to FreshCart, the made-up online grocery service the [recipes](../recipes/README.md) follow, and it is shortened. The format is real; [`/blueprint`'s README](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/blueprint/README.md) owns its exact rules.

## The request

```text
/blueprint : Someone is scraping FreshCart's public search endpoint. Plan rate limiting that stops them; existing API clients must keep working unchanged, and a cheaper model will build this tonight with nobody watching.
```

`/blueprint` froze these words into `request.md`, next to the plan. It asked one question, because only you could answer it and the answer changes the correct plan: should partner API keys be exempt from the limit? You said yes. It did not ask where the limiter should live, which library to use, or how to test it. Those answers are in the repository, and making you choose them would be a planning failure.

## Goal: the part you approve

```markdown
## Goal

Approach: add a per-client token bucket to the existing middleware chain, keyed on the API key when one is present and on the client address otherwise. Partner keys bypass the limit. A limited request gets 429 with a Retry-After header; every other response is unchanged.

Load-bearing invariants: responses under the limit are exactly what they are today; partner keys are never limited; the client address comes only from the app's trusted proxy helper.

What changes: the middleware chain, one new module, settings, and one new test module. What does not change: the search handlers, their responses, and the public API.

Main risk: /search/suggest shares the search handler, so it is limited too.

**Tier:** critical
```

**Why it's there.** This is the part to read before you go on. In a few lines it states the approach, what must stay true, and what will not change. If the Goal is wrong, nothing below it matters, so it comes first and it is short enough to reject.

The tier sets how hard the plan was challenged and how long it may be. This plan is Critical because its effect is outward-facing, so two separate fresh-context challengers read it; a Quick plan gets a self-check and is held to about 6KB.

## Facts: what the executor cannot see

```markdown
## Facts

- `freshcart/api/client_address.py::client_address` reads the client address from the forwarded header only when the request came through the trusted proxy.
- `/search` and `/search/suggest` both route to `freshcart/search/handlers.py::search`.

**Source:** `freshcart/api/client_address.py`
**Source:** `freshcart/search/handlers.py`
```

**Why it's there.** Each fact is one the plan depends on, read from the code rather than remembered, and one the executor would not see by opening the files it edits. The first one matters: an agent writing its own limiter would likely read the forwarded header directly, and any client can forge that header. The plan reuses the trusted helper instead. Facts about the files a step edits are not repeated here; the executor opens those anyway.

The `**Source:**` lines bind the plan to code no step edits; every step's target files are bound the same way. Sealing records the exact bytes of every cited file, and `/construct` checks them before it starts. If one of those files changed after planning, `/construct` stops instead of applying a plan written for code that no longer exists.

## Implementation: decisions, not code

Step 2, "Limit requests after authentication", starts with its targets and then settles its decisions in prose:

```markdown
**Location:** `freshcart/api/rate_limit.py`
**State:** new
**Location:** `freshcart/api/middleware.py::build_chain`
**State:** existing
**Location:** `tests/api/test_rate_limit.py`
**State:** new

Add `rate_limit` to `build_chain` immediately after `authenticate`. Allow 60 requests a minute per key, read from `settings.SEARCH_RATE_LIMIT`. Key each bucket on `request.api_key` when it is set, otherwise on `client_address(request)`; never read the forwarded header directly. Skip the bucket when the key is in `settings.PARTNER_KEYS`. When a bucket is empty, return 429 with Retry-After set to the whole seconds until the next token, and do not call the handler. Every other path returns the handler's response untouched.
```

**Why it's there.** Every step names the files it touches and whether each one exists or is new. Sealing refuses a `new` file that already exists and an `existing` one that does not, so a mistyped path cannot quietly create a second module.

The instruction is prose, not code. It settles every choice a faithful executor with no design authority could get wrong: where in the chain, the limit, which key, the partner exemption, the exact response. It leaves the typing to the executor. `/blueprint` never builds or runs the planned change, so code written into the plan would be untested code the executor copies. Prose is the default; short pseudocode appears only where prose cannot settle control flow, and exact text only where the bytes themselves are the decision, such as an error message.

## Proof that would catch a wrong implementation

```markdown
Write `tests/api/test_rate_limit.py` with four cases, each through the real middleware chain:
- the 61st search request in one minute from one key gets 429 with Retry-After set to the whole seconds until the next token, and the handler is not called (rejects a limiter that never fires or still calls the handler);
- two keys each sending 60 requests in a minute get no 429 (rejects one bucket shared by every client);
- a request with no API key is limited by `client_address(request)` even when it sends a forwarded header (rejects a limiter keyed on the spoofable header);
- a key in `settings.PARTNER_KEYS` sending 100 requests in a minute gets no 429 (rejects a limiter that ignores the exemption).

**Proof run:** `python -m pytest -p no:cacheprovider tests/api/test_rate_limit.py -q`
Red: today a client can send any number of search requests; the request after the limit returns 200 instead of 429.
Expect: exits 0 and reports 4 passed.
```

**Why it's there.** The plan decides what the tests must catch: each case, its input, the result it expects, and the wrong implementation it rejects. `/construct` writes the test code from those cases; a test that skips a case is a defect it repairs, never a reason to change the plan. The planner never runs its own code, so the plan freezes exact bytes only for test data, such as expected output, never for the tests themselves.

`Red:` names the defect the new test must show before the change. A test that already passes on today's code proves nothing about the change, so `/construct` checks that the test fails for that reason first, then passes after the step.

## Verification and the Trace

```markdown
## Verification

### After implementation

Run: `python -m pytest -p no:cacheprovider tests/api tests/search -q`
Expect: exits 0 with no failures; the existing search tests pass unchanged.

## Trace

- R1 → 2 · P2 · V1 — over the limit on /search or /search/suggest, a client gets 429 with Retry-After
- R2 → 2 · V1 — under the limit, every response is unchanged
- A1 → 2 · P2 — a partner key sending 100 requests in a minute gets no 429
- A2 → Owner gate: the operations lead confirms that 60 requests a minute suits production traffic
```

**Why it's there.** Verification is a list of exact commands, each with the result it must show. `/construct` runs them as written and reports each result against its expectation, so "done" means the commands passed, not that an agent said so. `/construct` stops a command that changes a tracked file, an untracked file Git does not ignore, the Git index, HEAD, or any file the plan names, even an ignored one. It never reads through a directory link, and output Git ignores, such as a tool cache, never stops a run.

The Trace is an index, not a restatement. `/blueprint` numbered your request's two clauses R1 and R2 and your answer A1; each line names the steps that carry one and the check that fails without it: `V1` is the first Verification Run, `P2` is step 2's Proof run. Sealing refuses a line that cites no step or no check the plan authors, and a numbered request clause with no line, so an outcome no check can show stands out as a missing check. The last line is `Owner gate:` because no command can settle it; a person has to. `/construct` lists it as pending for its owner and never claims it.

## What the seal adds, and what it does not

Line 1 of the file is an HTML comment naming the contract version. Sealing appends two generated receipts as the last two lines: `blueprint-proof` records the hash of every cited source and every existing target, and `blueprint-validation` binds the plan's text to that proof. The build never changes a sealed plan. If you change the request before the build starts, `/blueprint` amends the plan and seals it again.

The seal proves shape and binding: the sections are in order, each target exists or is absent as declared, and the cited files are the ones the planner read. It does not prove the plan is good. That was the challengers' job. Before sealing, two separate fresh-context agents read the draft the way a faithful executor with no design authority would follow it. In this plan one of them noticed that step 2 never mentioned `/search/suggest`, which shares the search handler: a faithful executor would have limited it without anyone deciding to. The planner made it explicit in the Goal and the Trace, both read that change, and only then was the plan sealed.

## Read next

- [Plan a change before your agent starts editing](../recipes/plan-a-change.md): the recipe this plan comes from.
- [`/blueprint`](../skills/blueprint.md) and [`/construct`](../skills/construct.md): what each skill does, where it stops, and why it is built that way.
