---
name: canon
description: "Choose, define, and check a product's canon: the one design direction the user approved from rendered direction samples, kept in a committed `.canon/` folder with its sample renders and the paths it governs. Use when choosing a product's design direction or writing, reading, or checking a canon file."
metadata:
  version: "0.44.0"
---

# Canon

A canon is the one design direction the user approved for a product, held across every surface: website, app, document, and slide deck. To take a user from a brief to an approved canon, follow [Direction](references/direction.md), or [Adoption](references/adoption.md) when the code already holds a direction or surfaces built without one. Nothing becomes canon without the user's explicit approval. To view a real design, such as a reference, follow [Viewing real work](references/viewing.md).

## Where a canon lives

Each canon is a committed folder `.canon/<slug>/` at the repository root, or, outside a repository, in the folder where `canon` is invoked. The folder holds one `canon.md`, the sample renders it links with their unlinked state and motion captures, in `art/` the art files it names, and in `reactions/` what the user loved and rejected, kept as [Reactions](references/reactions.md) directs. `canon.md` alone is the authority: the file by itself is a usable canon, and its samples only illustrate it. Keep the folder outside `.first-four-hours/` and every ignore rule. A project may hold several canons; each artifact follows the one canon whose `Governs` list matches its path.

## Slop catalogue

Slop is a choice filled by a default where no reason specific to this product exists. The anchoring test finds it: a choice passes only when a reason specific to this product rules out its alternative, and a reason that would defend the opposite choice equally well marks a default. A conventional choice made for such a reason passes; never demand novelty for its own sake. The catalogue lists defaults already seen, as evidence only: a match is a signal, and a non-match is never a pass, save in the judge's catalogue-only check of direction samples. It has two layers: the shipped [Slop catalogue](references/slop-catalogue.md), and the project's committed `.canon/slop-additions.md` beside the canon folders (outside a repository, in the `.canon/` folder where `canon` is invoked), never under `.first-four-hours/` or an ignore rule. Only the judge reads the catalogue, both layers as one, and it never writes either; the step that offers directions never reads either layer or passes its text on. When the user calls slop, append it, without reading either layer, to `.canon/slop-additions.md`, creating the file with the heading `# Slop additions` if absent, as one bullet per call on its own line, `- YYYY-MM-DD: **Name**: the pattern. Reason: the user's call, in their words.`; add nothing they did not call. A call naming a craft defect, or a ban for one product, is not an entry: it stays a craft finding, or becomes an approved amendment to that canon's `## Banned`. Never edit the installed skill or promote an addition yourself: an addition joins the shipped catalogue only through a reviewed, versioned change to the canon skill in the First Four Hours repository.

## Check a canon

Change a canon only as [Change](references/change.md) directs. Write or change `canon.md` only with the user's explicit approval of its content, in the shape [Canon file](references/canon-file.md) defines, then check it:

```bash
python /absolute/skill-root/scripts/cli.py --repo-root /absolute/project \
  --input canon=/absolute/project/.canon/<slug>/canon.md --format json check
```

A `complete` status means every agreed part is present and well formed. A `blocked` status names each missing or malformed part on its own line of the diagnostic message: repair those parts and check again. A canon that fails the check is not ready for any consumer. Judge a surface's renders against a canon, or check direction samples before the user sees them, only as [Judge](references/judge.md) directs; [Art director](references/art-director.md) is Direction's alone.
