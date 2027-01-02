---
name: assess
description: Assess a PR or code change against its issue/spec, acceptance criteria, repository rules, tests, and base behavior for correctness, code quality, maintainability, and proportionate security. Use for PR review, re-review, acceptance-criteria checks, or merge readiness.
metadata:
  version: "1.17.2"
---

# Assess

## Authority

Assess reconciles one exact target/base/head with the original user request, authoritative requirements, any available Blueprint, repository rules, tests, and base behavior. Snapshot every used external target, authority, evidence, proof, or diagnosis; Git/repository-local truth needs none. Unknown required external currentness means `blocked`.

The assessment is read-only: never repair, edit the target, merge, approve, or mutate GitHub. Construct owns implementation; Diagnose owns broader defect/risk investigation. `assessment.md` is a result, never approval, certification, or merge authority. Posting its findings is a separate step after `check`, only on the user's explicit yes.

## Assessment

If you wrote or planned this change in this context, hand the whole stage to a fresh-context owner per the [Bounded Delegation Protocol](references/delegation-protocol.md), reading nothing else; read it before any other delegation too.

Otherwise first read [assess guidance](references/assess-guidance.md), plus [Blueprint evidence](references/blueprint-evidence.md) when a sealed Blueprint exists, [delta review](references/delta-review.md) when an earlier assessment does, and [pull requests](references/pull-requests.md) when the target pull request's head may be missing from the current repository, and [canon judge](references/canon-judge.md) when the change touches a path a canon governs. Establish exact target/base/head, current authority, base truth, and requested delta once. Derive requirements from authority and the change from base/head before reading PR prose, comments, audits, or prior reviews; those are hints that may add candidates. Each turn re-reads your context, so issue independent reads, searches, and checks together, calling alone only when the input depends on an earlier result.

## Author and seal

Copy the [minimal bundle template](templates/assessment-bundle.json) outside the skill and target repository and fill it per the guidance's bundle fields; it has no default verdict. Prepare a new slug first; sealing accepts only its ignored `.first-four-hours/assessments/<slug>/assessment.md` and never replaces one. The agent decides currentness, depth, compliance, severity, findings, limitations, Diagnose need, and result; scripts verify only shape, exact Git/snapshot identity and freshness, locators, safe output, and integrity.

```bash
python /absolute/skill-root/scripts/cli.py --repo-root /absolute/repo \
  --input slug=<slug> --format json prepare
python /absolute/skill-root/scripts/cli.py --repo-root /absolute/repo \
  --input bundle=/absolute/assessment-bundle.json \
  --input output=<prepared output_path> --format json run
```

Result precedence: `blocked` when unavailable or contradictory authority/evidence/proof prevents a trustworthy result; else `findings`, reporting every independently material defect discovered in the bounded assessment that is not a follow-up; else `clear`. Follow-ups never change the result. `assessment.md` holds only the compact result.

## Complete

```bash
python /absolute/skill-root/scripts/cli.py --repo-root /absolute/repo \
  --input output=<prepared output_path> --format json check
```

Open the report body with ``**Result:** `<result>` ``, for `findings` followed by each severity's count, most severe first, then any follow-up count, as in ``**Result:** `findings` (1 × P1, 2 × P3; 1 follow-up)`` or ``**Result:** `clear` (2 follow-ups)``. Then report the path, each finding's severity, defect, and scenario, and each follow-up's defect and consequence, and, whatever the result, each limitation naming motion that was not checked, as sealed, with no approval or readiness claim beyond it. When the result is `findings` and `target` is a pull request's URL, read [publishing](references/publishing.md) and offer to post them. Stop after one current `assessment.md` is sealed and checked and any offer is settled. End with one optional next step, chosen by [next step](references/next-step.md) when findings or follow-ups remain: a fenced, self-contained prompt naming any repository, issue, PR, or artifact it needs, or say none is needed. Merging stays the user's call. Only a "yes" starts it, via any skill it names, but the user runs a direct repair in a fresh session, and a `charter`, `diagnose`, or `ticket` step as its `/<skill>` command.
