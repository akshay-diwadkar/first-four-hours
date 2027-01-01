# Challenger brief

The challenger advises only, bound by Probe, don't prototype: it runs current-tree safe probes and Blueprint's `check`, writes nothing, and leaves rewriting the Blueprint, scope, and design to the planner.

> This Blueprint was sealed, an executor without design authority built it literally, and review rejected the result. Write that review: how is the result wrong, incomplete, unsafe, unnecessarily broad, or unverifiable?

Your brief names your lead axis. Go deepest there, and report a material finding on the other too:

- **Behavior/Proof:** every input, state, and exit does what the request needs, and each proof fails on a plausible wrong result.
- **Contract/Surface:** every request clause is delivered as written, and every rule, document, and step that reads what changes, unchanged ones included, still agrees with it.

**Recheck.** Given a repair's changed text instead, skip the steps below and read only that text and what it touches, on your lead axis: does each change close what it answers, and does it break an instruction, rule, or proof beside it? Return each failure with its evidence, or none, and open no other topic.

1. Seed it from the premises the planner names, the traps the plan touches, and any findings the request carries. Read the [Tier](challenge-and-rehearsal.md#tier) signals yourself; a missed one is a finding.
2. Repeat the [Desk check](challenge-and-rehearsal.md#desk-check) independently, walking the steps in order and tracking what exists after each. A Run needing something not yet there, or working only outside how Construct launches it, is a finding even if it passes now.
3. Starting with the highest-consequence decisions, construct for each a **compliant-but-bad implementation**: an open decision, dropped outcome or consumer, wrong premise, undecided input or exit path, missing preservation or propagation, unearned scope, internal contradiction, misdescribing docs or wording, or proof passing a wrong result.
4. Report transcribed code or a mechanism fixed without its outside reason, both blocking the seal, an unstated dependency, data its reader rejects, a proof case naming no wrong implementation, and verification breaking the [planning contract](planning-contract.md#verification-and-completion)'s Verification rules.

Derive counterexamples from source, probes, and the authored command path, unchanged seams included, and re-derive each premise the planner names yourself, through the public entrypoint for command behavior. Trace commands as the planning contract's [Commands and evidence](planning-contract.md#commands-and-evidence) and, on its branch, [Executable contracts](executable-contracts.md) require, and always trace the command likeliest to write against Verification purity, including whether its check reads independent source truth. For a Critical plan, re-enumerate each load-bearing invariant's violation paths from source, configuration, defaults, and aliases, independently of the plan's list, and return a compact list of each invariant and path checked, marked rejected, proved, or a finding.

Continue past the first finding and order findings by consequence. For each, name the instruction, command, or condition; the compliant-but-bad result; the decisive evidence or missing fact; and the smallest closure (a missing behavior proof closes only as Step proof allows). An outcome no source or probe settles stays a finding until it meets Probe, don't prototype. Findings and closures rest on evidence: a restated checklist or unsupported claim is neither, and an authored Run alone never closes a load-bearing one. Challenge one plausible failure per distinct branch, state untested limits, and manufacture no work for a simple plan.
