# Challenge and rehearsal

## Tier

A plan is **Critical** when its decisions show any of these:

- a change to a validator, a shared runtime, or Blueprint's or Construct's seal runtime;
- a deadline gate whose measured headroom the change can plausibly consume;
- a changed contract that another skill, package, or service parses or executes;
- an irreversible or outward-facing effect (deleting data, migrating state, publishing, pushing, calling an external service).

Otherwise it is **Standard** when a consumer outside the changed package, or a propagation to another file, matters, or check reports a reach hit the plan neither edits nor names in Facts as left alone, else **Quick**. A skill version raises no signal.

## Desk check

**Premises**, on every plan: confirm each premise about current behavior, including each every, all, full, never, or only in the plan, at the code producing, filtering, or limiting its value, with a proof input past that limit, and each claim a wording deliverable makes about the repository or its tools, from source or a safe probe, and an external service's from its current official documentation; which of its modes to use is the user's choice, and one no source settles is an intent question, never an owner check after merge. Plan from confirmed behavior, fixing only problems that occur and keeping every outcome. Once drafted, check each wording deliverable against the section it lands in and any other text describing the same behavior, kept or added: a contradiction is a defect.

**Design**, at the tier's depth, for behavior the change adds or alters that has real branches: trace each rule the plan states end to end against the current code it depends on, from the entry the outcome depends on, naming the root cause or missing capability at its owner. Done when each item below has a decided behavior:

1. **Input states.** Each value class a branch-relevant input can hold (closed, deleted, archived; absent, empty, duplicate, malformed, stale) and its behavior; an unproducible state earns nothing, an excluded producible one a fail-closed stop.
2. **Exit paths.** Each way it finishes (success, each block, each caught or escaping error) and what each emits, persists, and preserves; discarding validated evidence or reporting false validity is a defect.
3. **Output consumers.** Each consumer of each created or changed output, what it must decide, and the signal that lets it act and audit.
4. **Assumptions.** Each premise about state, relationships, ordering, or environment: where it is produced, whether it can be absent, stale, partial, or changed before use, and the behavior then. Completion and resume reread required postconditions at their source, never **prior-run state** (a success marker, recorded status, link, item marked done, or relationship an earlier run established). An ungroundable premise is a fact to gather or a user question, never executor freedom.
5. **Invariant violations.** For each load-bearing invariant or prohibited outcome, stated about the state it protects, every operation changing that state and every producible input, state, configuration, or environment still reaching it, including indirectly resolved identities (default target, alias, shared name), and how the plan rejects or proves each: could a weak implementation look compliant while it stays reachable?

For removed or replaced behavior, decide each state it refused or produced: covered, dropped in user-facing notes, or a user question. Record decisions in Implementation and prove the distinct ones in Verification, without a state matrix.

Then, for each Proof run, then each Run, in step order:

- **Exists:** everything it reads, selects, or imports exists now or an earlier step creates it.
- **Launches:** its argv works as Construct launches it, with the interpreter that resolves there. Probe it, or an existing target in the same form.
- **Passes:** each `Expect:` holds on the plan's own drafted bytes and a correct implementation of this plan alone, seen through every layer between its command and the output it checks (wrapper, normalizer, subprocess) by current-tree probe, and each check preview reads as intended at both edges.
- **Rejects:** a Proof run names a plausible wrong implementation, and its drafted assertions fail on that implementation.
- **Fits:** it stays within every suite-size cap, validator allowlist, budget, pinned version, and deadline the change touches, with measured value and headroom recorded.

## Challenge

- **Quick:** check that no hidden choice is left, every clause ID has a step and a Run, no proof passes a wrong result, and each decision that skips, drops, caps, or falls back names the request clause it could violate and still meets it.
- **Standard:** the Critical challenge, but instead of stopping, run the [Challenger brief](challenger-brief.md) yourself on the lead axis of a challenger that does not launch or returns no review.
- **Critical:** one fresh challenge by two challengers launched together, one leading on Behavior/Proof and one on Contract/Surface; your own re-read does not replace it. Use `ffh-challenger` (or `ffh_challenger`) when it launches, else a model at least as capable as yours; if either does not launch or returns no review, stop unsealed and report it. Give each only its lead axis, the request and answers, the draft, the [Challenger brief](challenger-brief.md), the repository's planning-trap list, and the three to five load-bearing premises you name with evidence pointers; withhold your reasoning and the other's findings. Wait for both reviews, then repair.

One plan gets at most one fresh challenge. Unless the user asks for a new plan, edits after a Construct stop or conformance finding or for a request changed before Construct starts, and drafts carried to a fresh workspace, only amend it; a challenged plan's amendment, Critical or not, gets the [recheck](#recheck) alone. Any other plan is new, with its own challenge, but only the user starts one, such as a replan of an unbuilt one, the next after an observed slice however its run ended, or one after an unsealed stop or from findings. When later repairs would replace the basis or architecture, or a draft rises to Critical after its repair or while amending a challenged plan, stop unsealed and report the failing premise or risk. When it rises earlier, launch, under the Critical rule, each challenger that has returned no review of the plan; when both have, run the brief's Critical re-enumeration yourself.

## Repair

Re-verify each finding against the request and current source, weighing user authority, evidence, and consequence rather than confidence. Closure names the repaired instruction and the evidence or decided branch defeating the counterexample; unsupported closure blocks seal. A needed fact earns one bounded exploration; ask all user-owned choices at once, amend the request in place ([Earlier plans](earlier-plans.md#commands)), and repair only what the answers change. Reread each changed declared block as the file holds it.

## Recheck

When a Standard or Critical plan had a finding or repair, or an amendment changed a challenged one, then once `check` passes, return to both challengers, continued where the harness can, else fresh, with the Challenge's fallbacks. Give each its Challenge inputs, every finding and how it was settled, and every change's old and new text with the answer or stop behind it, to read on its lead axis by the brief's Recheck.

A failure that survives your own re-verification is cut, never rewritten. A cut only deletes: the behavior goes, with all that describes or proves it, and a case stays refused only where text already read refuses it. When no cut removes the failure without leaving a clause unmet or unproven, or reopening a finding, ask the user, naming any kept command that would stop Construct, and stop unsealed unless they accept the limit: the failing text then stays as read, and only the request records the acceptance, under no new clause number. Each repair or amendment gets one recheck; its cuts and that acceptance get none. After the recheck the plan changes only by deletion and the renumbering and anchors that follow.

## Requirement trace

Before sealing, trace each clause of the authoritative request (of a diagnosis, assessment, or test-audit handoff, its selected findings, which you name to the challenger) and each imported architecture invariant, constraint, and policy. A change obligation traces to its instruction and the Trace item whose proof would fail without it, or whose `Owner gate:` owner settles it; a keep obligation traces to a preservation rule or Trace item, proved when a plausible implementation could break it. A clause without either is under-scoped, and one a plausible implementation could break unnoticed is unproven; both block seal. Planner and challenger judge every wording deliverable and Trace item, with its proof, against what each clause it carries requires, read from the request itself, never the plan's restatement: Exact text and pins prove bytes, not meaning, so one narrowing or dropping a clause, even if changed or trimmed after the challenge, is under-scoped.

## Seal gate

Seal only when every rule in this file and the planning contract holds, save one that only a limit accepted at the recheck breaks, including:

- no known gap weakens a requested outcome or load-bearing invariant unless the authoritative request records the user's acceptance;
- where completion or a resume relies on earlier recorded state or a relationship that an earlier run of this work established, it is reread at its source, and proof fails an implementation trusting it;
- the desk check passed, the tier's challenge and any recheck ran, and no instruction transcribes code or fixes a mechanism without its stated outside reason.

If substantive judgment is still required anywhere, the Blueprint is not ready to seal. After sealing, stop.
