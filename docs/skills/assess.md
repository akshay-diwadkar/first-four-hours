# Assess

`/assess` reviews one exact proposed change, such as a branch or pull request, against what it was supposed to do. It checks correctness, code quality, and maintainability, and checks security where the change touches trust or permission boundaries, inputs, sensitive data, or risky operations. It belongs to the Workbench domain.

## When to use it

- A change is finished and you need to know whether it does what its issue, specification, or `/blueprint` asked, without breaking existing behavior.
- You want a re-review after rework, or an acceptance-criteria check before merge.

## When to use something else

- To fix what `/assess` finds, follow the next step its report offers; when the fix still needs a decision, plan it with [`/blueprint`](blueprint.md) and apply it with [`/construct`](construct.md). `/assess` never edits code.
- To investigate a broader defect or risk whose cause is unknown, use [`/diagnose`](diagnose.md).
- To write the pull request description, use [`/pr`](pr.md).

## How to start it

Start it yourself with `/assess`, or the agent may start it when your request matches. For example (illustrative):

```text
/assess : Assess this branch against issue #42 and the current main branch before merge.
```

## What happens

`/assess` fixes the exact target, base, and head, reads the authoritative requirements, and works out what the change must do before it reads pull request prose or earlier reviews. Those can suggest concerns but never clear one. It reports every independently material defect it finds, not only the first, and every falsification reviewer and clear challenge it starts is asked for all of them. It accounts for every clause the change removes and the whole lifecycle of any new state. A re-review after rework splits the work. A reviewer that never sees the earlier assessment or the fix plan checks the new code against your original requirements, and the assessing agent checks that each earlier finding is fixed, rerunning the proof that finding cites, and reopens each earlier limitation and unreported concern. A re-review usually covers only the rework and what it affects, naming what it did not re-inspect; when no earlier assessment had the contracts-and-propagation reviewer this change needs, two reviewers check the whole change again, as on a first review. A new problem in code the rework left untouched is a finding only at P2 or worse; a smaller one becomes a follow-up. Sealing refuses such an untouched-code follow-up when it points at a line the rework changed. Sealing refuses an assessment that uses an earlier assessment of the same pull request or of commits this change adds, or a fix plan made from one, but drops a requirement that assessment used; an assessment of another change can still serve as evidence. A rebase or amend that rewrites the reviewed commit gets a full review. A gap you accepted, as recorded in the plan's frozen request or other authoritative requirements, is not a finding while the change stays within it; a gap the plan accepted without your recorded decision can still be one, as can a frozen request narrower than the issue or architecture it restates. If the same agent wrote or planned the change, `/assess` hands the whole review to a fresh-context subagent. If that subagent returns no checked assessment, `/assess` stops and asks you to run it in a fresh session. Only when no subagent can start does it review in place and disclose the whole change as self-reviewed. A change touching files in more than one directory, not counting tests, `docs/` folders, or a root changelog or `VERSION` file, also gets two reviewers, one for behavior and proof and one for contracts and propagation, which lists every reader and writer of each new or changed state, unchanged ones included, and the steps that feed or use each, every one checked against the change, for /assess to spot-check; each runs as `ffh-reviewer` when [`/provision`](provision.md) set it up, else a generic subagent. Sealing refuses such a change unless the assessment keeps a reviewer's report or names the unrun behavior-and-proof review, which it may do only when no subagent could start. It consults [`/reason`](reason.md) after a failure or change of direction and before sealing, skipping the final check on a tiny change it finds clear; it does not consult it before choosing its approach. When the change touches a surface a canon governs, it renders that surface and its siblings outside your repository and has canon's judge, a separate reviewer beyond its two-subagent limit that sees only the canon and the renders, check them: drift becomes findings, and a surface it cannot render or judge is named as not examined, never passed.

It can also review a pull request you can read but have not checked out, such as one from a fork or in a repository you have not cloned. Give its URL or `owner/repo#N`. `/assess` fetches only that pull request's base and head commits, using `gh` and Git, into its own folder under your system's temporary folder, and seals the assessment there; your checkout is never changed. On Linux and macOS that folder is yours alone, readable only by you, and `/assess` stops as `blocked` if another account holds it. It reviews that code without running it, and asks you before running any of it, such as its tests.

## What you get

A sealed `assessment.md` in its own ignored folder `.first-four-hours/assessments/<slug>/`, which a later assessment never replaces, with one result:

- `clear`: no material defect beyond any follow-ups was found after sufficient examination of the whole change, including when `/assess` re-reviews a change after rework;
- `findings`: evidenced material defects, each with its location, the steps that show it going wrong, its consequence, and severity;
- `blocked`: missing or contradictory authority or evidence prevents a trustworthy result.

A follow-up is a real but smaller defect that `/assess` defers instead of reporting as a finding, each with its consequence: a working rule nobody asked to test whose silent breakage would be below P2, or a P3 a re-review finds in code the rework left untouched. Follow-ups never change the result. The report shows their count, as in `clear` (2 follow-ups). Unless the result is `blocked`, when every finding is P3, or only follow-ups remain, the review ends there and the next step files them together with `/ticket`.

A `blocked` review has not ended: the report offers what resolves the blocker, then a re-review. Otherwise, when findings or follow-ups remain, it offers the first of these that fits:

1. Only P3 findings or follow-ups: the review ends, and you can file them together with `/ticket`. If you want them fixed now, you get a direct repair with no re-review.
2. A P0 to P2 finding in something an earlier repair already changed: no further patch. You choose to narrow what it promises, replace its approach, or accept the limit.
3. A settled fix, with one right outcome, no choice left for you, and no change to a requirement, public interface, or stored format: a direct repair, then a re-review.
4. Anything else: a new `/blueprint`, then `/construct`.

When serious findings need different routes, one re-review follows the last repair, even when that repair was planned.

A direct repair is a prompt you run in a fresh session. It starts from a failing test, makes the smallest change, runs the required checks, and goes back to `/blueprint` if the fix turns out not to be settled. You can always choose another route; `/assess` tells you once when it costs a plan or review this order would skip.

No result is an approval, a certification, or permission to merge.

When the result is `findings` and the change is a pull request, `/assess` offers to post them there as one comment, so its author can see each defect, the steps that show it, and the truth to restore. It first shows you the exact comment, and posts it only after you say yes; declining posts nothing, and the assessment stays the same either way. The comment names the head commit it reviewed and says it is not an approval or a merge decision. If the pull request has moved to a newer head, `/assess` refuses to post until that head is assessed.

## When it stops

`/assess` returns `blocked` when it cannot establish the authority or evidence it needs, for example when it cannot confirm that an external source is current.

When it cannot read a pull request you named, it returns `blocked` without an `assessment.md`, naming the pull request, the failing command, and its error. Because a fetched pull request's folder is temporary, a later check or re-review may find it gone; `/assess` then reviews the whole change again.

When an evidence-backed risk beyond the change could alter the merge decision, `/assess` stops before sealing and asks you to run `/diagnose` on that risk. You then run `/assess` again with the resulting `diagnosis.md`; if that diagnosis is missing or contradictory, `/assess` returns `blocked`.

## Why it's built this way

**The failure it prevents.** Green checks and a confident description are the most persuasive things in a pull request, and the least informative. Reviews that skim the diff, or trust green checks and the pull request's own description, let through changes that do not do what was asked or that quietly break a caller. `/assess` judges the change against what it was supposed to do (the request, the requirements, the repository's rules, and the behavior on the base branch) with a senior engineer's judgment, and it keeps going after the first defect.

**What it refuses, and why.** It never fixes what it finds, approves, or merges, and it changes nothing on GitHub except a findings comment you confirmed. A reviewer that repairs code is no longer reviewing it, so it only writes the prompt for a direct repair. It offers one when the fix is settled or you want small findings fixed now, because any other fix made straight from a review comment reopens decisions the planner owned. Pull request prose, earlier reviews, and passing tests can raise a concern but never clear one. When the same agent wrote the change, `/assess` hands the review to a fresh-context subagent, or says plainly that only a self-review examined it.

**Floor and ceiling.** A weaker agent must work out what the change has to do before it reads anyone's claims about it, check every candidate finding against evidence, and disclose what it did not examine. A stronger agent decides how deep to go, judges severity from consequence, and looks at security only where the change touches it. `clear` after a sufficient look is a valid result. The scripts check identity, freshness, and evidence; they never grade the review.

## Related skills

A finding with a settled fix leads to a direct repair in a fresh session, and one that still needs a decision to a new `/blueprint` and a fresh `/construct` run. Findings that are all P3, and follow-ups, can go to [`/ticket`](ticket.md) instead. See [How skills hand work to each other](../concepts/handoffs.md).

## Source

[`/assess`'s contract](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/assess/SKILL.md)
