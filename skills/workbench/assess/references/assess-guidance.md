# Assess guidance

## Axes

Scale these lenses to the exact authority and base/head delta; never a matrix or equal-depth checklist.

- **Intent fidelity** — trace every material authoritative requirement through behavior, including qualifiers, scope, ordering, exceptions, and negative meaning; keywords and narration are not proof.
- **Behavioral correctness** — material success, failure, and boundary states, and time and memory cost on the largest input the change can receive, especially for parsers, regexes, and loops over untrusted or tool output.
- **Propagation** — every affected caller, consumer, contract, config, doc, and test found by the bounded sweep. A new or changed state, status, or mode also accounts for its whole lifecycle: what enters it, what ends it, which wins where it overlaps another, and every reader and writer repository-wide, including unchanged rules that assumed the old behavior.
- **Preservation** — compare base and head truth; a requested clean break is not debt. Every removal gets a disposition: list removals from `git diff --word-diff=porcelain` for prose or long lines, since a line diff hides a cut clause inside a rewritten line. A removal is preserved only where you open its surviving statement and it reaches the branch that needs it.
- **Proof adequacy** — use trustworthy exact-head proof first; run only missing focused proof that can change the result. Proof must fail when the protection is removed, and mocks must not bypass the failure. Passing tests alone do not establish that the change fulfills its intent or leaves maintainable code. A material rule that works but that no test would catch breaking is a proof finding only when the authority asks for that proof or its silent breakage would be `P2` or worse; otherwise it is an `unrequested proof` follow-up, not a limitation, and one follow-up covers every such rule one test change would guard.
- **Ownership and minimality** — the real owner is repaired with the smallest coherent propagation; no duplicate sources of truth, parallel machinery, or compatibility sediment.
- **Integration readiness** — unavailable or contradictory required proof means `blocked`, never an implied pass.

## Depth and Diagnose

Tiny local changes need requirement, delta, and focused proof; skip subagents, broad proof, and clear challenges when direct lookup closes the surface. Complexity, ambiguity, fan-out, irreversibility, data/migration, concurrency, subprocesses, parsing untrusted or tool output, or broad contract propagation earn depth. A change showing one of these, or changing files in more than one directory (ignoring those under any `tests`, `test`, or `docs` folder and a root `CHANGELOG.md` or `VERSION`), gets both falsification slices, Behavior/Proof and Contract/Surface, per the [delegation protocol](delegation-protocol.md); snapshot each return, its locator naming its slice, as a `slice` source. Only if one cannot launch, which choosing not to delegate never is, cover it yourself and name each unrun slice and the launch failure in `limitations`; sealing refuses a multi-directory change with neither. Examine security where the change touches trust or permission boundaries, inputs, sensitive data, or risky operations; investigate earned concerns without inventing risks; no material security concern is a valid result.

Every turn re-reads what enters context. Start from `git diff --stat <base>...<head>`, then diff one path at a time, never the whole diff, reading only the line ranges a question needs (a new file may need all of it). Keep a command's verdict, not its log; request only the PR fields you use; run each proof once per head, except a pass resting on processes, timing, or cleanup: repeat it several times, once with the host busy, since one green run hides an intermittent failure.

Diagnose is earned only when evidence-grounded unknown risk beyond the bounded change could alter the merge decision. If earned and unrun for the current snapshot, hand off `/diagnose` with the risk question instead of sealing, rerun Assess with `diagnosis.md` (unavailable or contradictory output means `blocked`), and re-verify each merge-relevant consequence against the exact change.

## Reason checkpoints

Scope, severity, findings, and the result are judgment: consult `reason` after a failure or direction change and before sealing, asking there too whether an earned slice went unrun. Assess narrows two of Reason's checkpoints. It has no before-approach one, since the Depth triggers and sealing's directory check now settle depth. A tiny local change, as Depth and Diagnose defines it, whose result is `clear` skips the before-sealing one, a user-accepted trade of lower cost for a small risk of missing a defect on surfaces direct lookup already closed. Final and stop reports trace `reason` checkpoints per its Checkpoint trace, marking a narrowed checkpoint as not required; the trace belongs in the report, never in `limitations`.

## Finding gates

Before sealing, ask of each material requirement, surface, candidate, or delegated clear whether a weak implementation can look compliant while the prohibited outcome stays reachable.

- A finding at any severity, including `P0`, changes the result, not the coverage stop: continue through every remaining material requirement and materially affected surface inside the bounded assessment, give each material requirement and materially affected surface an evidence or behavior disposition, and report every independently material defect discovered before concluding, as a finding or, where Proof adequacy or delta review defers it, a follow-up.
- Merge observations only when one underlying defect and one concrete repair or truth to restore would resolve them all; shared severity, axis, file, generic consequence, or blocking status does not merge independent defects, nor does a shared reviewer or slice.
- Only evidence clears a candidate: measure a cap, size limit, or timeout you rely on at its worst-case input instead of arguing it; review copied or moved code as new code; PR prose, comments, audits, and prior reviews never clear one.
- Style preference, speculative risk or cleanup, optional enhancement, or architecture taste without current material consequence is neither a finding nor a follow-up and receives no severity. A `P3` finding still needs a concrete defect, scenario, locators, evidence, consequence, and required truth; a follow-up, the bundle's `follow_ups` item `{"reason":"unrequested proof","defect":"...","locators":[...],"consequence":"...","required_truth":"..."}` (reason `unchanged code` only as [delta review](delta-review.md) allows), needs the same evidence bar; low severity never admits a nit.

## Severity

Each finding's `severity` is exactly one of these levels, ordered from most to least severe:

| Level | Meaning | Response urgency |
| --- | --- | --- |
| `P0` | Critical: an evidenced reachable failure can cause severe security/safety harm, irreversible data loss/corruption, or widespread loss of essential operation. | Stop shipment and address immediately; if already deployed, treat as an emergency. |
| `P1` | High: a serious correctness, security, preservation, or required-behavior defect materially compromises a primary workflow or important constraint. | Fix urgently, normally before merging or releasing the affected change. |
| `P2` | Medium: a concrete material defect with bounded impact or limited triggering conditions that warrants a normal engineering fix. | Address through ordinary planned work; no emergency is implied. |
| `P3` | Low: a smaller but real actionable correctness, code-quality, or maintainability defect with evidenced consequence. | Address when practical; it remains a finding worth acting on. |

Choose the level from the evidenced consequence, affected scope, reachable conditions, and urgency, and explain material triggering conditions in the finding's `scenario`. Never infer it from a security label, confidence, reviewer count, a failing-test requirement, or the vocabulary describing the defect. Severity informs the user's prioritization and merge or release decision; it never grants approval, merge, execution, or remediation authority. Any accepted finding, including `P3`, keeps the `findings` result; `blocked` still means the assessment cannot be completed trustworthily, never a severity.

## Bundle fields

- `target`: the pull request's `url` from `gh pr view --json url` when the change has one, so its findings can be posted; otherwise a short description.
- `assessed_sources` entry: `{"id":"id","role":"authority","locator":"URL","path":"/absolute/snapshot"}`; roles `target|authority|evidence|proof|diagnosis|slice`.
- Locators: `{"kind":"head-file","path":"a/b.py","start_line":1,"end_line":9}`, `{"kind":"head-path","path":"a/b.bin"}` for paths without text lines, `{"kind":"source","source_id":"id"}`; `base-` variants cite the base.
- `examined`: locators you actually inspected; `clear` needs one. Sealing derives changed paths no locator cites and refuses until you inspect each one or name its complete repository path in `limitations`. One limitation may group several paths; a path counts only when it does not appear solely inside a longer path.
- `limitations`: `[]` only when you claim none; include self-review for any part of a self-authored change that no fresh-context owner or delegate examined.
- Each finding: `severity` (a level from Severity above, spelled exactly), `defect`, `scenario`, `locators`, `consequence`, `required_truth` (truth to restore, not an implementation), and `basis`: `observed` only when you ran or reproduced the failure and cite a `proof` snapshot of its output, else `reasoned`.
  - `defect` is one plain sentence stating what is wrong; `consequence` says only who is affected and how badly.
  - `scenario` is a non-empty array of short steps telling a plain-language story from the affected person's side: who does what, what they see, and what they should have seen, each resting on the finding's locators. Leave paths, line numbers, code names, and test-tampering or mutation steps to locators and proof; sealing refuses a `file:line` reference or backticked code. For missing proof, tell the risk: a later change quietly breaks the behavior, nobody is warned, and people see the wrong outcome. The last step says why this severity in the reader's terms, matching that level's row in Severity above: how likely, how bad, how reversible. Two or three steps suit a `P3`.

## Reassessment and stop

Each new head starts from current authority, base, and head. A moved base/head or changed bound source or artifact leaves the earlier assessment stale, never a clearance.

Keep snapshots at paths a later re-review can read, and write refreshed ones to new paths, so `check` can still compare the earlier assessment's. When an earlier assessment of this change exists, [delta review](delta-review.md) decides whether to review only the delta and what that covers.

Stop when material requirements and surfaces are accounted for, candidates are verified or rejected, and further bounded inspection cannot plausibly reveal another merge-relevant defect. This is not omniscience or a whole-repository diagnosis claim; completeness is bounded to reasonably discoverable material defects in the assessed authority, surfaces, implementation, and proof.
