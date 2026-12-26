# Next step

Read this when findings or follow-ups remain. A `blocked` review has not ended: offer what resolves the blocker, then a re-assessment. Otherwise the report ends with one offer: the first case below that fits. The user's own choice overrides it; when that choice costs a plan or review this order would skip, say so once.

1. **Only `P3` findings or follow-ups: the review ends here.** Say so, and offer to file them all together with `ticket`. If the user wants them fixed now, give a [direct repair](#direct-repair) with no re-assessment.
2. **Second strike.** A `P0` to `P2` finding is in a mechanism, such as one parser, check, or rule, that the repair of an earlier finding changed. Earlier assessments of this change under `.first-four-hours/assessments/`, and what changed after each, show this, even when this review covered the whole change. Propose no further patch: name the earlier rounds and ask the user to narrow what the mechanism promises, replace its approach, or accept the limit. The first two then go to `blueprint`; tell the user that a later review honours an accepted limit only when the issue or other authority records it.
3. **Settled fix.** The required truth allows one outcome, and restoring it needs no user choice and changes no requirement, public interface, or stored format. Offer a direct repair, then a re-assessment.
4. **Anything else.** Offer `blueprint` from the assessment, then `construct`.

When `P0` to `P2` findings fit different cases, offer the earliest. Each step's prompt lists the later findings and cases in order and ends with the next one's step, carrying the rest; only the last ends with `assess`. A `blueprint` prompt plans only its own findings and has `construct` end so; a repair returning to `blueprint` keeps the list; a later direct repair follows [Direct repair](#direct-repair). A `P3` beside them joins a repair only when the same edit fixes it; the rest wait for case 1.

## Direct repair

Write this prompt and never run it, even on a yes: the user runs it in a fresh session. It names the repository, branch, assessed head, `assessment.md` path, and the findings or follow-ups to fix, and tells that session to:

- start from a test of each scenario that fails at that head, or, for wording no test can judge, walk the scenario through the current text and quote where it goes wrong; when only a test is missing, the new test passes there and must fail once the protection is removed from a temporary copy; if none of these shows the defect, stop and report that;
- make the smallest change that restores the required truth on every path to the bad outcome, not only the reported one;
- for code that parses, measures, or detects, run the old and new versions on the same inputs (this scenario, earlier findings' scenarios, and near variants of each) and explain every difference;
- run the affected tests and the repository's required checks;
- stop and return to `blueprint` when the fix turns out not to be settled, as case 3 defines it, beyond any choice the prompt records the user making;
- report the failing and passing output, the differences, and anything unverified, and commit or push only when the user asks;
- end, after repairing any `P0` to `P2` finding, with an `assess` prompt naming the earlier assessment, to run once every repair is committed; otherwise by saying no re-assessment is needed.
