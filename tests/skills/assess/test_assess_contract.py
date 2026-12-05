from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import shutil
import pytest
import sys
from pathlib import Path


from tools.validation.git_test_support import seed_git
from tools.validation.python_test_support import run_python

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills" / "workbench" / "assess"
CLI = SKILL / "scripts" / "cli.py"
sys.path.insert(0, str(SKILL / "scripts"))

contract = importlib.import_module("assess_contract")
AssessError = contract.AssessError
parse_result = contract.parse_result
prepare_assessment_workspace = contract.prepare_assessment_workspace
validate_bundle = contract.validate_bundle


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


@pytest.fixture(scope="session")
def assessment_seed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, str]:
    repo = tmp_path_factory.mktemp("assessment-seed")
    source = repo / "service.py"
    source.write_text("value = 1\n", encoding="utf-8")
    base = seed_git(repo)
    _git(repo, "branch", "assess-base", base)
    source.write_text("value = 2\n", encoding="utf-8")
    _git(repo, "commit", "-am", "head")
    head = _git(repo, "rev-parse", "HEAD")
    return repo, base, head



def _repository(tmp_path: Path, seed: tuple[Path, str, str]) -> tuple[Path, str, str]:
    original, base, head = seed
    repo = tmp_path / "repo"
    shutil.copytree(original, repo)
    return repo, base, head


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_python(
        [sys.executable, str(CLI), "--repo-root", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _snapshot(tmp_path: Path, name: str = "issue-382.md", text: str = "# Issue 382\nCurrent acceptance.\n") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _assessed_source(path: Path, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": "issue-382",
        "role": "authority",
        "locator": "https://github.com/akshay-diwadkar/first-four-hours/issues/382",
        "path": str(path),
    }
    payload.update(overrides)
    return payload


def _static_bundle(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": "1.0.0",
        "target": "local assessment",
        "base_ref": "assess-base",
        "head_ref": "HEAD",
        "assessed_sources": [],
        "result": "clear",
        "examined": [{"kind": "head-file", "path": "service.py", "start_line": 1, "end_line": 1}],
        "findings": [],
        "limitations": [],
    }
    payload.update(overrides)
    return payload


def _bundle(tmp_path: Path, **overrides: object) -> dict[str, object]:
    payload = _static_bundle()
    payload.update(overrides)
    return payload


def _seal(
    repo: Path, tmp_path: Path, payload: dict[str, object], output: Path | None = None
) -> tuple[subprocess.CompletedProcess[str], Path]:
    bundle = tmp_path / "assessment-bundle.json"
    result = output or prepare_assessment_workspace(repo, "case").output_path
    bundle.write_text(json.dumps(payload), encoding="utf-8")
    return (
        _run(
            repo,
            "--input",
            f"bundle={bundle}",
            "--input",
            f"output={result}",
            "--format",
            "json",
            "run",
        ),
        result,
    )


def test_findings_result_binds_file_and_assessed_source_locators(
    tmp_path: Path, assessment_seed: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = _repository(tmp_path, assessment_seed)
    snapshot = _snapshot(tmp_path)
    finding = {
        "severity": "P1",
        "defect": "The changed value violates the governing requirement.",
        "scenario": [
            "A caller reads the changed value in service.py.",
            "The value breaks the rule issue-382 sets, which the base value met.",
        ],
        "locators": [
            {"kind": "base-file", "path": "service.py", "start_line": 1, "end_line": 1},
            {"kind": "head-file", "path": "service.py", "start_line": 1, "end_line": 1},
            {"kind": "source", "source_id": "issue-382"},
        ],
        "consequence": "The proposed change cannot proceed without restoring the requirement.",
        "required_truth": "The committed value must satisfy the governing requirement.",
        "basis": "reasoned",
    }
    sources = [_assessed_source(snapshot)]
    follow_up_defect = "The rounding rule in service.py works but no test would catch its silent breakage."
    follow_up: dict[str, object] = {
        "reason": "unrequested proof",
        "defect": follow_up_defect,
        "locators": [{"kind": "head-file", "path": "service.py", "start_line": 1, "end_line": 1}],
        "consequence": "A later edit could change the rounding without any test failing.",
        "required_truth": "One test pins the rounding rule.",
    }
    missing = {key: value for key, value in finding.items() if key != "severity"}
    unsupported = [{**finding, "severity": value} for value in ("high", "merge blocking", "p1", "P1 ", "P4", None)]
    for candidate in [*unsupported, missing]:
        with pytest.raises(AssessError) as refused:
            validate_bundle(_bundle(tmp_path, assessed_sources=sources, result="findings", findings=[candidate]))
        assert refused.value.code == "finding.severity_invalid"
        assert "findings[0].severity" in refused.value.message
        assert "P0, P1, P2, P3" in refused.value.message
    unexplained = {key: value for key, value in finding.items() if key != "scenario"}
    for candidate, code, label in (
        (unexplained, "bundle.field_missing", "scenario"),
        ({**finding, "scenario": []}, "finding.scenario_missing", "findings[0].scenario"),
        ({**finding, "scenario": ["   "]}, "bundle.string_invalid", "findings[0].scenario[0]"),
        (
            {**finding, "scenario": ["A reviewer edits reader.py:111 to drop the guard."]},
            "finding.scenario_technical",
            "findings[0].scenario[0]",
        ),
        (
            {**finding, "scenario": ["A customer opens the list.", "The page calls `render()` twice."]},
            "finding.scenario_technical",
            "findings[0].scenario[1]",
        ),
        (
            {**finding, "scenario": ["See service.py#L4 for the rule."]},
            "finding.scenario_technical",
            "findings[0].scenario[0]",
        ),
    ):
        with pytest.raises(AssessError) as refused:
            validate_bundle(_bundle(tmp_path, assessed_sources=sources, result="findings", findings=[candidate]))
        assert refused.value.code == code
        assert "findings[0]" in refused.value.message and label in refused.value.message
    with pytest.raises(AssessError) as technical:
        validate_bundle(
            _bundle(
                tmp_path,
                assessed_sources=sources,
                result="findings",
                findings=[{**finding, "scenario": ["A reviewer edits reader.py:111 to drop the guard."]}],
            )
        )
    assert "locators" in technical.value.message
    validate_bundle(
        _bundle(
            tmp_path,
            assessed_sources=sources,
            result="findings",
            findings=[
                {
                    **finding,
                    "scenario": [
                        "At 10:30 a customer opens service.py.",
                        "The ratio 1.5:2 still holds.",
                        "Rated P2: rare, and the list comes back after a reload.",
                    ],
                }
            ],
        )
    )
    output = prepare_assessment_workspace(repo, "case").output_path
    high = _bundle(tmp_path, assessed_sources=sources, result="findings", findings=[unsupported[0]])
    refused_seal, _ = _seal(repo, tmp_path, high, output)
    assert refused_seal.returncode != 0
    severity_diagnostic = json.loads(refused_seal.stdout)["diagnostics"][0]
    assert severity_diagnostic["code"] == "finding.severity_invalid"
    assert severity_diagnostic["path"] == "assessment.md"
    assert not output.exists()
    sealed, _ = _seal(
        repo,
        tmp_path,
        _bundle(tmp_path, assessed_sources=sources, result="findings", findings=[finding], follow_ups=[follow_up]),
        output,
    )
    assert sealed.returncode == 0, sealed.stdout + sealed.stderr
    artifact = output.read_text(encoding="utf-8")
    assert [line for line in artifact.splitlines() if line.startswith("#")] == [
        "# Assessment",
        "## Result",
        "## Findings",
        "### Finding 1",
        "## Follow-ups",
        "## Limitations",
        "## Target",
        "## Assessed snapshots",
        "## Examined",
    ]
    assert follow_up_defect in artifact
    assert artifact.startswith("# Assessment\n")
    receipt = artifact.splitlines()[-1]
    assert receipt.startswith(f"<!-- assessment-result: {contract.CONTRACT_VERSION}; sha256: ")
    assert "`findings`" in artifact
    assert '- Severity: "P1"' in artifact
    assert f"{head}:service.py#L1-L1" in artifact
    assert "source_id" in artifact and "issue-382" in artifact
    assert "implementation_plan" not in artifact
    assert '- Basis: "reasoned"' in artifact
    assert (
        '- Defect: "The changed value violates the governing requirement."\n'
        "- Scenario:\n"
        '  - "A caller reads the changed value in service.py."\n'
        '  - "The value breaks the rule issue-382 sets, which the base value met."\n'
        "- Evidence / authority:\n"
    ) in artifact
    current = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert current.returncode == 0, current.stdout + current.stderr
    # Only a checked findings assessment of a pull request whose live head is the assessed head is posted.
    local_bytes = output.read_bytes()
    not_pull = _run(repo, "--input", f"output={output}", "--format", "json", "publish")
    assert not_pull.returncode != 0
    assert json.loads(not_pull.stdout)["diagnostics"][0]["code"] == "publish.target_not_pull_request"
    assert output.read_bytes() == local_bytes
    target = "https://github.com/acme/widget/pull/7"
    output = prepare_assessment_workspace(repo, "pr-case").output_path
    resealed, _ = _seal(
        repo,
        tmp_path,
        _bundle(
            tmp_path,
            target=target,
            assessed_sources=sources,
            result="findings",
            findings=[finding],
            follow_ups=[follow_up],
        ),
        output,
    )
    assert resealed.returncode == 0, resealed.stdout + resealed.stderr
    sealed_bytes = output.read_bytes()
    calls: list[tuple[list[str], str | None]] = []
    live_head = head

    def fake_gh(argv: list[str], cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append((argv, stdin))
        if argv[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps({"url": target, "headRefOid": live_head}), "")
        assert argv[:3] == ["gh", "pr", "comment"]
        return subprocess.CompletedProcess(argv, 0, "https://github.com/acme/widget/pull/7#issuecomment-1\n", "")

    monkeypatch.setattr(contract, "run_gh", fake_gh)
    preview = contract.publish_findings(repo, output, None)
    comment = preview["body"]
    digest = preview["body_sha256"]
    assert preview["status"] == "preview" and preview["posted"] is False
    assert digest == hashlib.sha256(comment.encode("utf-8")).hexdigest()
    assert calls == [(["gh", "pr", "view", target, "--json", "url,headRefOid"], None)]
    for expected in (
        f"head commit `{head}`",
        f"base commit `{base}`",
        "found 1 finding.",
        "It is not an approval, a change request, or a statement that this pull request is ready to merge.",
        "### Finding 1: P1",
        "**Defect:** The changed value violates the governing requirement.",
        "1. A caller reads the changed value in service.py.\n"
        "2. The value breaks the rule issue-382 sets, which the base value met.",
        f"(https://github.com/acme/widget/blob/{head}/service.py#L1-L1)",
        f"(https://github.com/acme/widget/blob/{base}/service.py#L1-L1)",
        "Source `issue-382` (authority): https://github.com/akshay-diwadkar/first-four-hours/issues/382",
        "**Consequence:** The proposed change cannot proceed without restoring the requirement.",
        "**Truth to restore:** The committed value must satisfy the governing requirement.",
    ):
        assert expected in comment
    assert str(tmp_path) not in comment and "Limitations" not in comment
    assert follow_up_defect not in comment
    sealed_text = sealed_bytes.decode("utf-8")
    parsed = contract._parse_findings(sealed_text.removesuffix("\n").rpartition("\n")[0] + "\n")[0]
    local_evidence = [
        {**item, "locator": str(snapshot)} if item["kind"] == "source" else item for item in parsed["evidence"]
    ]
    local_comment = contract.render_comment(
        ("github.com", "acme", "widget"), base, head, [{**parsed, "evidence": local_evidence}]
    )
    assert "Source `issue-382` (authority)\n" in local_comment and str(snapshot) not in local_comment
    with pytest.raises(AssessError) as unconfirmed:
        contract.publish_findings(repo, output, "0" * 64)
    assert unconfirmed.value.code == "publish.unconfirmed" and len(calls) == 1
    live_head = "f" * 40
    with pytest.raises(AssessError) as moved:
        contract.publish_findings(repo, output, digest)
    assert moved.value.code == "publish.head_moved"
    assert not [argv for argv, _ in calls if argv[:3] == ["gh", "pr", "comment"]]
    live_head = head
    posted = contract.publish_findings(repo, output, digest)
    assert posted["status"] == "posted"
    assert posted["comment_url"] == "https://github.com/acme/widget/pull/7#issuecomment-1"
    assert calls[-1] == (["gh", "pr", "comment", target, "--body-file", "-"], comment)
    assert output.read_bytes() == sealed_bytes
    recorded = len(calls)
    clear_output = prepare_assessment_workspace(repo, "clear-case").output_path
    clear_sealed, _ = _seal(repo, tmp_path, _bundle(tmp_path, target=target), clear_output)
    assert clear_sealed.returncode == 0, clear_sealed.stdout + clear_sealed.stderr
    with pytest.raises(AssessError) as not_findings:
        contract.publish_findings(repo, clear_output, None)
    assert not_findings.value.code == "publish.result_not_findings" and len(calls) == recorded
    output.write_bytes(sealed_bytes.replace(b'- Severity: "P1"', b'- Severity: "P3"', 1))
    with pytest.raises(AssessError) as tampered:
        contract.publish_findings(repo, output, digest)
    assert tampered.value.code == "artifact.integrity_stale" and len(calls) == recorded
    output.write_bytes(sealed_bytes)
    snapshot_bytes = snapshot.read_bytes()
    snapshot.write_text("# Issue 382\nChanged acceptance.\n", encoding="utf-8")
    with pytest.raises(AssessError) as changed_source:
        contract.publish_findings(repo, output, digest)
    assert changed_source.value.code == "result.stale" and len(calls) == recorded
    snapshot.write_bytes(snapshot_bytes)
    # A moved base alone still posts the same confirmed text, naming the base it reviewed; a moved head does not.
    _git(repo, "update-ref", "refs/heads/assess-base", head)
    rebased = contract.publish_findings(repo, output, digest)
    assert rebased["status"] == "posted" and calls[-1] == (["gh", "pr", "comment", target, "--body-file", "-"], comment)
    recorded = len(calls)
    _git(repo, "update-ref", "HEAD", base)
    with pytest.raises(AssessError) as both_moved:
        contract.publish_findings(repo, output, digest)
    assert both_moved.value.code == "result.target_moved" and len(calls) == recorded
    _git(repo, "update-ref", "HEAD", head)
    _git(repo, "update-ref", "refs/heads/assess-base", base)
    assert output.read_bytes() == sealed_bytes
    body = artifact.removesuffix("\n").rpartition("\n")[0] + "\n"
    earlier = body.replace("A caller reads the changed value in service.py.", "A caller reads service.py:1.", 1)
    earlier_digest = hashlib.sha256(earlier.encode("utf-8")).hexdigest()
    earlier_text = f"{earlier}<!-- assessment-result: {contract.CONTRACT_VERSION}; sha256: {earlier_digest} -->\n"
    parse_result(earlier_text)
    assert contract._parse_findings(earlier)[0]["scenario"][0] == "A caller reads service.py:1."
    legacy_body = body[: body.index("## Follow-ups\n")] + body[body.index("## Limitations\n") :]
    legacy_digest = hashlib.sha256(legacy_body.encode("utf-8")).hexdigest()
    parse_result(f"{legacy_body}<!-- assessment-result: 1.12.0; sha256: {legacy_digest} -->\n")
    title, *sections = body.split("\n## ")
    by_heading = {section.split("\n", 1)[0]: section for section in sections}
    old_order = ["Target", "Assessed snapshots", "Result", "Examined", "Findings", "Limitations"]
    reordered = "\n## ".join([title, *(by_heading[name] for name in old_order)]).rstrip("\n") + "\n"
    reordered_digest = hashlib.sha256(reordered.encode("utf-8")).hexdigest()
    with pytest.raises(AssessError) as refused_order:
        parse_result(f"{reordered}<!-- assessment-result: 1.0.0; sha256: {reordered_digest} -->\n")
    assert refused_order.value.code == "artifact.shape_invalid"
    assert "headings are not canonical" in refused_order.value.message
    blocked = body.replace("\n`findings`\n", "\n`blocked`\n", 1)
    blocked_digest = hashlib.sha256(blocked.encode("utf-8")).hexdigest()
    with pytest.raises(AssessError) as refused_blocked:
        parse_result(f"{blocked}<!-- assessment-result: 1.0.0; sha256: {blocked_digest} -->\n")
    assert refused_blocked.value.code == "artifact.shape_invalid"
    assert "requires a material limitation" in refused_blocked.value.message
    legacy = artifact.replace(f"<!-- assessment-result: {contract.CONTRACT_VERSION}; ","<!-- assessment-result: 2.0.0; ", 1)
    output.write_text(legacy, encoding="utf-8")
    checked = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert checked.returncode != 0
    retired = json.loads(checked.stdout)["diagnostics"][0]
    assert retired["code"] == "artifact.version_unsupported"
    assert retired["category"] == "stale_evidence"
    assert output.read_text(encoding="utf-8") == legacy
    # An assessment sealed before findings carried a scenario also carries the retired Changed paths not examined section, and still checks.
    lines = legacy_body.splitlines(keepends=True)
    start = lines.index("- Scenario:\n")
    unscripted = "".join(lines[:start] + lines[start + 3 :]).replace(
        "\n## Target\n", "\n## Changed paths not examined\n\nNone.\n\n## Target\n", 1
    )
    unscripted_digest = hashlib.sha256(unscripted.encode("utf-8")).hexdigest()
    output.write_text(f"{unscripted}<!-- assessment-result: 1.4.0; sha256: {unscripted_digest} -->\n", encoding="utf-8")
    earlier = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert earlier.returncode == 0, earlier.stdout + earlier.stderr
    # A receipt that leads the document instead of ending it is refused.
    output.write_text(receipt + "\n" + body, encoding="utf-8")
    displaced = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert displaced.returncode != 0
    assert json.loads(displaced.stdout)["diagnostics"][0]["code"] == "artifact.receipt_invalid"

def test_unsupported_coverage_claims_are_rejected(tmp_path: Path, assessment_seed: tuple[Path, str, str]) -> None:
    repo, _, _ = _repository(tmp_path, assessment_seed)
    beyond_end = {
        "severity": "P2",
        "defect": "The cited range does not exist in the reviewed file.",
        "scenario": [
            "The finding cites lines 1-5 of service.py.",
            "The reviewed file has fewer lines, so the range cannot be bound.",
        ],
        "locators": [{"kind": "head-file", "path": "service.py", "start_line": 1, "end_line": 5}],
        "consequence": "The finding cannot be bound to reviewed text.",
        "required_truth": "Every cited range must exist in the reviewed file.",
        "basis": "reasoned",
    }
    bad_locators = _bundle(
        tmp_path,
        result="findings",
        findings=[beyond_end],
        examined=[{"kind": "head-file", "path": "service.py", "start_line": 2, "end_line": 3}],
    )
    refused, output = _seal(repo, tmp_path, bad_locators)
    assert refused.returncode != 0
    locator_diagnostic = json.loads(refused.stdout)["diagnostics"][0]
    assert locator_diagnostic["code"] == "locator.range_invalid"
    evidence = locator_diagnostic["supporting_evidence"]
    assert len(evidence) == 2
    assert any("findings[0].locators[0]" in item for item in evidence)
    assert any("examined[0]" in item for item in evidence)
    assert not output.exists()
    assert prepare_assessment_workspace(repo, "case").output_path == output
    sealed, _ = _seal(repo, tmp_path, _bundle(tmp_path, examined=[]), output)
    assert sealed.returncode != 0
    assert json.loads(sealed.stdout)["diagnostics"][0]["code"] == "result.coverage_missing"
    assert not output.exists()
    (repo / "gen").mkdir()
    (repo / "extra.py").write_text("extra = 1\n", encoding="utf-8")
    (repo / "gen" / "extra.py").write_text("extra = 2\n", encoding="utf-8")
    (repo / "old extra.py").write_text("extra = 3\n", encoding="utf-8")
    (repo / "extra.py~").write_text("extra = 4\n", encoding="utf-8")
    _git(repo, "add", "extra.py", "gen/extra.py", "old extra.py", "extra.py~")
    _git(repo, "commit", "-qm", "add unexamined paths")
    unrelated_bundle = _bundle(tmp_path, limitations=["No fresh-context delegate was available."])
    unrelated, _ = _seal(repo, tmp_path, unrelated_bundle, output)
    assert unrelated.returncode != 0
    diagnostic = json.loads(unrelated.stdout)["diagnostics"][0]
    assert diagnostic["code"] == "result.unexamined_undisclosed"
    assert diagnostic["supporting_evidence"] == ["extra.py", "extra.py~", "gen/extra.py", "old extra.py"]
    assert not output.exists()
    collision = [
        "Generated gen/extra.py, old extra.py, and extra.py~ were not examined.",
        "Neither my_extra.py, extra.pyc, nor extra.py.bak was examined.",
    ]
    colliding, _ = _seal(repo, tmp_path, _bundle(tmp_path, limitations=collision), output)
    assert colliding.returncode != 0
    diagnostic = json.loads(colliding.stdout)["diagnostics"][0]
    assert diagnostic["code"] == "result.unexamined_undisclosed"
    assert diagnostic["supporting_evidence"] == ["extra.py"]
    assert not output.exists()
    covered = _bundle(
        tmp_path,
        examined=[
            {"kind": "head-file", "path": "service.py", "start_line": 1, "end_line": 1},
            *({"kind": "head-path", "path": path} for path in ("extra.py", "extra.py~", "gen/extra.py", "old extra.py")),
        ],
        limitations=[],
    )
    authority_only = {**covered, "assessed_sources": [_assessed_source(_snapshot(tmp_path))]}
    undisclosed, _ = _seal(repo, tmp_path, authority_only, output)
    assert undisclosed.returncode != 0
    diagnostic = json.loads(undisclosed.stdout)["diagnostics"][0]
    assert diagnostic["code"] == "result.slice_undisclosed"
    assert diagnostic["supporting_evidence"] == [".", "gen"]
    assert not output.exists()
    unrelated_limitation = {**covered, "limitations": ["Behavior and Proof of the generated files were not re-checked."]}
    vague, _ = _seal(repo, tmp_path, unrelated_limitation, output)
    assert vague.returncode != 0
    diagnostic = json.loads(vague.stdout)["diagnostics"][0]
    assert diagnostic["code"] == "result.slice_undisclosed"
    assert diagnostic["supporting_evidence"] == [".", "gen"]
    assert not output.exists()
    assert contract.slice_directories(
        ["CHANGELOG.md", "changelog.md", "VERSION", "Version", "Docs/a.md", "tests/unit/a.py", "pkg/a.py", "pkg/tests/test_a.py", "lib/Test/b.py", "lib/VERSION"]
    ) == ["lib", "pkg"]
    limited = {**covered, "limitations": ["Behavior/Proof slice not run: no subagent could launch."]}
    named, _ = _seal(repo, tmp_path, limited, output)
    assert named.returncode == 0, named.stdout + named.stderr
    assert output.is_file()
    slice_output = prepare_assessment_workspace(repo, "case-slice").output_path
    slice_source = {
        "id": "slice-1",
        "role": "slice",
        "locator": "Behavior/Proof slice return",
        "path": str(_snapshot(tmp_path, "slice.md", "No candidate findings.\n")),
    }
    sliced, _ = _seal(repo, tmp_path, {**covered, "assessed_sources": [slice_source]}, slice_output)
    assert sliced.returncode == 0, sliced.stdout + sliced.stderr
    sources = parse_result(slice_output.read_text(encoding="utf-8"))["assessed_sources"]
    assert [(source["id"], source["role"]) for source in sources] == [("slice-1", "slice")]
    verdict_text = json.dumps(
        {
            "mode": "surface",
            "verdict": "pass",
            "canon": {"path": "/abs/canon.md", "sha256": "0" * 64},
            "unrendered": [],
            "siblings": [],
            "results": [],
        }
    )
    verdict_source = {
        "id": "canon-judge",
        "role": "slice",
        "locator": "canon judge verdict",
        "path": str(_snapshot(tmp_path, "canon-verdict.json", verdict_text)),
    }
    judge_output = prepare_assessment_workspace(repo, "case-judge").output_path
    verdict_only, _ = _seal(repo, tmp_path, {**covered, "assessed_sources": [verdict_source]}, judge_output)
    assert verdict_only.returncode != 0
    diagnostic = json.loads(verdict_only.stdout)["diagnostics"][0]
    assert diagnostic["code"] == "result.slice_undisclosed"
    assert diagnostic["supporting_evidence"] == [".", "gen"]
    assert not judge_output.exists()
    both_output = prepare_assessment_workspace(repo, "case-judge-slice").output_path
    both, _ = _seal(repo, tmp_path, {**covered, "assessed_sources": [verdict_source, slice_source]}, both_output)
    assert both.returncode == 0, both.stdout + both.stderr
    both_sources = parse_result(both_output.read_text(encoding="utf-8"))["assessed_sources"]
    assert [(source["id"], source["role"]) for source in both_sources] == [("canon-judge", "slice"), ("slice-1", "slice")]

    def seal_in_process(payload: dict[str, object], slug: str) -> Path:
        bundle_path = tmp_path / f"{slug}-bundle.json"
        bundle_path.write_text(json.dumps(payload), encoding="utf-8")
        destination = prepare_assessment_workspace(repo, slug).output_path
        contract.seal_result(repo, bundle_path, destination)
        return destination

    issue_source = _assessed_source(_snapshot(tmp_path))
    run_source = {
        "id": "run-1",
        "role": "proof",
        "locator": "Run 1 output",
        "path": str(_snapshot(tmp_path, "run.txt", "passed\n")),
    }
    pr = "https://github.com/example/repo/pull/1"
    prior_output = seal_in_process(
        {**limited, "target": pr, "assessed_sources": [issue_source, run_source]}, "case-prior"
    )
    prior_copy = tmp_path / "prior-assessment.md"
    shutil.copyfile(prior_output, prior_copy)
    repair = {
        "id": "repair",
        "role": "authority",
        "locator": "Repair plan",
        "path": str(_snapshot(tmp_path, "repair.md", "# Repair plan\n")),
    }
    prior = {"id": "prior", "role": "evidence", "locator": "Earlier assessment", "path": str(prior_copy)}
    changed_issue = _assessed_source(_snapshot(tmp_path, "issue-382-changed.md", "# Issue 382\nChanged acceptance.\n"))
    evidence_issue = _assessed_source(_snapshot(tmp_path), role="evidence")
    delta_output = prepare_assessment_workspace(repo, "case-delta").output_path

    def assert_dropped(payload: dict[str, object], slug: str, output_path: Path) -> None:
        with pytest.raises(AssessError) as refused_delta:
            seal_in_process(payload, slug)
        assert refused_delta.value.code == "source.prior_authority_dropped"
        assert refused_delta.value.evidence == (issue_source["locator"],)
        assert not output_path.exists()

    assert_dropped(
        {**limited, "target": pr, "assessed_sources": [repair, {**prior, "id": "request-3", "role": "authority"}]},
        "case-delta",
        delta_output,
    )
    _git(repo, "checkout", "-qb", "other")
    (repo / "service.py").write_text("value = 5\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "other change")
    other_output = seal_in_process({**limited, "assessed_sources": [issue_source]}, "case-other")
    other_copy = tmp_path / "other-assessment.md"
    shutil.copyfile(other_output, other_copy)
    _git(repo, "checkout", "-q", "-")
    (repo / "service.py").write_text("value = 3\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "rework")
    rework = _git(repo, "rev-parse", "HEAD")
    for dropped in ([prior, changed_issue, repair], [prior, evidence_issue, repair]):
        assert_dropped({**limited, "assessed_sources": dropped}, "case-delta", delta_output)
    rebound = seal_in_process({**limited, "assessed_sources": [prior, issue_source, repair]}, "case-delta")
    assert rebound == delta_output
    delta_sources = parse_result(rebound.read_text(encoding="utf-8"))["assessed_sources"]
    assert [(source["id"], source["role"]) for source in delta_sources] == [
        ("prior", "evidence"),
        ("issue-382", "authority"),
        ("repair", "authority"),
    ]

    def follow_up_for(path: str, reason: str) -> dict[str, object]:
        return {
            "reason": reason,
            "defect": f"The helper in {path} is hard to follow.",
            "locators": [{"kind": "head-file", "path": path, "start_line": 1, "end_line": 1}],
            "consequence": "A reader may misjudge the helper.",
            "required_truth": "The helper is clear.",
        }

    deferred = follow_up_for("extra.py", "unchanged code")
    moved = follow_up_for("service.py", "unchanged code")
    delta_bound = [prior, issue_source, repair]
    kept_path = seal_in_process({**limited, "assessed_sources": delta_bound, "follow_ups": [deferred]}, "case-deferred")
    kept_text = kept_path.read_text(encoding="utf-8")
    assert any(line.startswith("- ") and '"reason":"unchanged code"' in line for line in kept_text.splitlines())
    assert parse_result(kept_text)["result"] == "clear"
    assert contract.check_result(repo, kept_path)["current"] is True
    with pytest.raises(AssessError) as changed_since:
        seal_in_process({**limited, "assessed_sources": delta_bound, "follow_ups": [deferred, moved]}, "case-moved-up")
    assert changed_since.value.code == "follow_up.changed_since_earlier"
    assert any("follow_ups[1]" in item for item in changed_since.value.evidence)
    assert not any("follow_ups[0]" in item for item in changed_since.value.evidence)
    assert not prepare_assessment_workspace(repo, "case-moved-up").output_path.exists()
    with pytest.raises(AssessError) as unbound:
        seal_in_process({**limited, "assessed_sources": [issue_source], "follow_ups": [deferred]}, "case-unbound")
    assert unbound.value.code == "follow_up.earlier_unbound"
    assert not prepare_assessment_workspace(repo, "case-unbound").output_path.exists()
    blocked_output = seal_in_process({**limited, "result": "blocked", "assessed_sources": [issue_source]}, "case-blocked")
    blocked_copy = tmp_path / "blocked-assessment.md"
    shutil.copyfile(blocked_output, blocked_copy)
    blocked_prior = {"id": "blocked", "role": "evidence", "locator": "Blocked assessment", "path": str(blocked_copy)}
    with pytest.raises(AssessError) as blocked_only:
        seal_in_process(
            {**limited, "assessed_sources": [blocked_prior, issue_source], "follow_ups": [moved]}, "case-blocked-prior"
        )
    assert blocked_only.value.code == "follow_up.earlier_unbound"
    assert not prepare_assessment_workspace(repo, "case-blocked-prior").output_path.exists()
    unguarded = {**moved, "reason": "unrequested proof"}
    assert seal_in_process({**limited, "assessed_sources": [issue_source], "follow_ups": [unguarded]}, "case-proof").is_file()
    range_diff = "@@ -1,0 +1,3 @@\n+a\n+b\n+c\n@@ -2 +5 @@\n-x\n+y\n"
    assert contract._range_changed(range_diff, 5, 8)
    assert contract._range_changed("@@ -7,2 +6,0 @@\n-a\n-b\n", 5, 8)
    assert not contract._range_changed("@@ -10 +8,0 @@\n-a\n", 5, 8)
    assert not contract._range_changed("@@ -5 +4,0 @@\n-a\n", 5, 8)
    assert contract._range_changed("@@ -0,0 +1,10 @@\n+a\n", 5, 8)
    assert contract._range_changed("diff --git a/f b/f\nold mode 100644\nnew mode 100755\n", 5, 8)
    assert not contract._range_changed("", 5, 8)
    (repo / "service.py").write_text("value = 4\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "next change")
    moved_output = prepare_assessment_workspace(repo, "case-moved").output_path
    assert_dropped(
        {**limited, "target": pr, "base_ref": rework, "assessed_sources": [prior, repair]}, "case-moved", moved_output
    )
    other = {"id": "other", "role": "evidence", "locator": "Other assessment", "path": str(other_copy)}
    unrelated_delta = seal_in_process(
        {**limited, "base_ref": rework, "assessed_sources": [prior, other, repair]}, "case-unrelated"
    )
    unrelated_sources = parse_result(unrelated_delta.read_text(encoding="utf-8"))["assessed_sources"]
    assert [(source["id"], source["role"]) for source in unrelated_sources] == [
        ("prior", "evidence"),
        ("other", "evidence"),
        ("repair", "authority"),
    ]
    other_pr = {**limited, "target": "https://github.com/example/repo/pull/2", "base_ref": rework}
    assert seal_in_process({**other_pr, "assessed_sources": [prior, repair]}, "case-other-pr").is_file()
    later_output = seal_in_process({**limited, "assessed_sources": [issue_source]}, "case-later")
    later_copy = tmp_path / "later-assessment.md"
    shutil.copyfile(later_output, later_copy)
    later = {"id": "later", "role": "evidence", "locator": "Later assessment", "path": str(later_copy)}
    (repo / "extra.py").write_text("a = 0\nb = 0\nextra = 1\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "insert above")
    two_earlier = [prior, issue_source, later]

    def head_lines(path: str, start: int, end: int) -> dict[str, object]:
        return {"kind": "head-file", "path": path, "start_line": start, "end_line": end}

    follow_ups = [
        {**follow_up_for("extra.py", "unchanged code"), "locators": [head_lines("extra.py", 1, 2)]},
        {
            **follow_up_for("service.py", "unchanged code"),
            "locators": [{"kind": "base-file", "path": "service.py", "start_line": 1, "end_line": 1}],
        },
        {
            **follow_up_for("extra.py", "unchanged code"),
            "locators": [head_lines("extra.py", 3, 3), head_lines("extra.py", 1, 2)],
        },
        {
            **follow_up_for("extra.py", "unchanged code"),
            "locators": [{"kind": "head-path", "path": "extra.py"}],
        },
    ]
    with pytest.raises(AssessError) as changed_later:
        seal_in_process({**limited, "assessed_sources": two_earlier, "follow_ups": follow_ups}, "case-inserted")
    assert changed_later.value.code == "follow_up.changed_since_earlier"
    assert any("follow_ups[0]" in item for item in changed_later.value.evidence)
    assert any("follow_ups[1]" in item for item in changed_later.value.evidence)
    assert any("follow_ups[2]" in item for item in changed_later.value.evidence)
    assert any("follow_ups[3]" in item for item in changed_later.value.evidence)
    assert not prepare_assessment_workspace(repo, "case-inserted").output_path.exists()
    unchanged = [
        {**follow_up_for("service.py", "unchanged code"), "locators": [head_lines("service.py", 1, 1)]},
        {**follow_up_for("extra.py", "unchanged code"), "locators": [head_lines("extra.py", 3, 3)]},
    ]
    assert seal_in_process(
        {**limited, "assessed_sources": two_earlier, "follow_ups": unchanged}, "case-unchanged"
    ).is_file()


def test_prepared_assessment_lifecycle_rejects_wrong_name_and_tampering(tmp_path: Path, assessment_seed: tuple[Path, str, str]) -> None:
    repo, base, head = _repository(tmp_path, assessment_seed)
    prepared = _run(repo, "--input", "slug=Rename Check", "--format", "json", "prepare")
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    workspace = json.loads(prepared.stdout)["result"]
    assert workspace["relative_output_path"] == ".first-four-hours/assessments/rename-check/assessment.md"
    output = Path(workspace["output_path"])
    assert output.parent == repo / ".first-four-hours" / "assessments" / "rename-check"
    assert "/.first-four-hours/assessments/" in (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    wrong, _ = _seal(repo, tmp_path, _bundle(tmp_path), output.parent / "review.md")
    assert wrong.returncode != 0
    assert json.loads(wrong.stdout)["diagnostics"][0]["code"] == "output.name_invalid"
    assert list(output.parent.iterdir()) == []
    outside = tmp_path / "outside" / "assessment.md"
    outside.parent.mkdir()
    for refused_output in (outside, repo / ".first-four-hours" / "assessments" / "assessment.md"):
        refused, _ = _seal(repo, tmp_path, _bundle(tmp_path), refused_output)
        assert refused.returncode != 0
        assert json.loads(refused.stdout)["diagnostics"][0]["code"] == "output.outside_workspace"
        assert not refused_output.exists()
    alias = repo / ".first-four-hours" / "assessments" / "alias"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside.parent), str(alias))
    else:
        alias.symlink_to(outside.parent, target_is_directory=True)
    linked, _ = _seal(repo, tmp_path, _bundle(tmp_path), alias / "assessment.md")
    assert linked.returncode != 0
    assert json.loads(linked.stdout)["diagnostics"][0]["code"] == "output.outside_workspace"
    assert list(outside.parent.iterdir()) == []
    assert list(output.parent.iterdir()) == []
    # A linked artifact root is refused before any exclude write or directory creation.
    rooted = tmp_path / "rooted"
    seed_git(rooted, {"seed.txt": "seed\n"})
    rooted_outside = tmp_path / "rooted-outside"
    rooted_outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(rooted_outside), str(rooted / ".first-four-hours"))
    else:
        (rooted / ".first-four-hours").symlink_to(rooted_outside, target_is_directory=True)
    rooted_prepare = _run(rooted, "--input", "slug=Rooted", "--format", "json", "prepare")
    assert rooted_prepare.returncode != 0
    assert json.loads(rooted_prepare.stdout)["diagnostics"][0]["code"] == "workspace.namespace_unsafe"
    assert list(rooted_outside.iterdir()) == []
    rooted_exclude = rooted / ".git" / "info" / "exclude"
    assert not rooted_exclude.exists() or "/.first-four-hours/assessments/" not in rooted_exclude.read_text(encoding="utf-8")
    # A linked namespace inside a real artifact root is refused the same way.
    if sys.platform == "win32":
        (rooted / ".first-four-hours").rmdir()
    else:
        (rooted / ".first-four-hours").unlink()
    namespace = rooted / ".first-four-hours" / "assessments"
    namespace.parent.mkdir()
    if sys.platform == "win32":
        _winapi.CreateJunction(str(rooted_outside), str(namespace))
    else:
        namespace.symlink_to(rooted_outside, target_is_directory=True)
    namespace_prepare = _run(rooted, "--input", "slug=Rooted", "--format", "json", "prepare")
    assert namespace_prepare.returncode != 0
    assert json.loads(namespace_prepare.stdout)["diagnostics"][0]["code"] == "workspace.namespace_unsafe"
    assert list(rooted_outside.iterdir()) == []
    assert not rooted_exclude.exists() or "/.first-four-hours/assessments/" not in rooted_exclude.read_text(encoding="utf-8")
    sealed, _ = _seal(repo, tmp_path, _bundle(tmp_path), output)
    assert sealed.returncode == 0, sealed.stdout + sealed.stderr
    assert _git(repo, "status", "--porcelain") == ""
    assert _run(repo, "--input", f"output={output}", "--format", "json", "check").returncode == 0
    # A PR head present only in a checkout-less fetched repository seals and checks.
    _git(repo, "update-ref", "refs/pull/7/head", head)
    fetched = tmp_path / "pr-repo"
    _git(tmp_path, "init", "-q", str(fetched))
    _git(
        fetched,
        "fetch",
        "-q",
        "--no-tags",
        str(repo),
        "+refs/pull/7/head:refs/first-four-hours/pr/7/head",
        "+refs/heads/assess-base:refs/first-four-hours/pr/7/base",
    )
    pr_prepared = _run(fetched, "--input", "slug=PR 7", "--format", "json", "prepare")
    assert pr_prepared.returncode == 0, pr_prepared.stdout + pr_prepared.stderr
    pr_output = Path(json.loads(pr_prepared.stdout)["result"]["output_path"])
    pr_sealed, _ = _seal(
        fetched,
        tmp_path,
        _bundle(tmp_path, base_ref="refs/first-four-hours/pr/7/base", head_ref="refs/first-four-hours/pr/7/head"),
        pr_output,
    )
    assert pr_sealed.returncode == 0, pr_sealed.stdout + pr_sealed.stderr
    pr_check = _run(fetched, "--input", f"output={pr_output}", "--format", "json", "check")
    assert pr_check.returncode == 0, pr_check.stdout + pr_check.stderr
    pr_result = parse_result(pr_output.read_text(encoding="utf-8"))
    assert pr_result["base_revision"] == base
    assert pr_result["head_revision"] == head
    assert _git(fetched, "status", "--porcelain") == ""
    # Replay a delta review on the template's own refs.
    template = json.loads((SKILL / "templates" / "assessment-bundle.json").read_text(encoding="utf-8"))
    default_refs = {"base_ref": template["base_ref"], "head_ref": template["head_ref"]}
    _git(repo, "update-ref", default_refs["base_ref"], base)
    snapshot = _snapshot(tmp_path)
    snapshot_bytes = snapshot.read_bytes()
    sources = [_assessed_source(snapshot)]
    sealed_once = output.read_bytes()
    overwrite, _ = _seal(repo, tmp_path, _bundle(tmp_path, assessed_sources=sources, **default_refs), output)
    assert overwrite.returncode != 0, overwrite.stdout
    assert json.loads(overwrite.stdout)["diagnostics"][0]["code"] == "output.exists"
    assert output.read_bytes() == sealed_once
    reused = _run(repo, "--input", "slug=Rename Check", "--format", "json", "prepare")
    assert reused.returncode != 0
    assert json.loads(reused.stdout)["diagnostics"][0]["code"] == "workspace.assessment_exists"
    assert output.read_bytes() == sealed_once
    output = prepare_assessment_workspace(repo, "earlier-check").output_path
    earlier_seal, _ = _seal(repo, tmp_path, _bundle(tmp_path, assessed_sources=sources, **default_refs), output)
    assert earlier_seal.returncode == 0, earlier_seal.stdout + earlier_seal.stderr
    earlier_check = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert earlier_check.returncode == 0, earlier_check.stdout + earlier_check.stderr
    earlier_head = _git(repo, "rev-parse", "HEAD")
    (repo / "delta.py").write_text("delta = 1\n", encoding="utf-8")
    _git(repo, "add", "delta.py")
    _git(repo, "commit", "-qm", "rework")
    earlier_artifact = output.read_bytes()
    moved_head = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert moved_head.returncode != 0
    moved_head_diagnostic = json.loads(moved_head.stdout)["diagnostics"][0]
    assert moved_head_diagnostic["code"] == "result.target_moved"
    assert "review the delta" in moved_head_diagnostic["required_action"]
    assert any("head_revision" in item for item in moved_head_diagnostic["supporting_evidence"])
    assert output.read_bytes() == earlier_artifact
    assert parse_result(output.read_text(encoding="utf-8"))["head_revision"] == earlier_head
    _git(repo, "merge-base", "--is-ancestor", earlier_head, _git(repo, "rev-parse", "HEAD"))
    _git(repo, "update-ref", default_refs["base_ref"], earlier_head)
    moved_both = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert moved_both.returncode != 0
    moved_both_diagnostic = json.loads(moved_both.stdout)["diagnostics"][0]
    assert moved_both_diagnostic["code"] == "result.target_moved"
    for field in ("base_revision", "head_revision"):
        assert any(field in item for item in moved_both_diagnostic["supporting_evidence"])
    _git(repo, "update-ref", default_refs["base_ref"], base)
    delta_bundle = _bundle(
        tmp_path,
        assessed_sources=sources,
        examined=[{"kind": "head-file", "path": "delta.py", "start_line": 1, "end_line": 1}],
        limitations=[f"Delta on {earlier_head}: service.py was not re-inspected."],
        **default_refs,
    )
    earlier_output = output
    output = prepare_assessment_workspace(repo, "delta-check").output_path
    delta_seal, _ = _seal(repo, tmp_path, delta_bundle, output)
    assert delta_seal.returncode == 0, delta_seal.stdout + delta_seal.stderr
    assert json.loads(delta_seal.stdout)["result"]["unexamined_changed_paths"] == ["service.py"]
    delta_check = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert delta_check.returncode == 0, delta_check.stdout + delta_check.stderr
    earlier_after = _run(repo, "--input", f"output={earlier_output}", "--format", "json", "check")
    assert earlier_after.returncode != 0
    assert json.loads(earlier_after.stdout)["diagnostics"][0]["code"] == "result.target_moved"
    assert earlier_output.read_bytes() == earlier_artifact
    _git(repo, "update-ref", default_refs["base_ref"], _git(repo, "rev-parse", "HEAD"))
    moved_base = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert moved_base.returncode != 0
    moved_base_diagnostic = json.loads(moved_base.stdout)["diagnostics"][0]
    assert moved_base_diagnostic["code"] == "result.target_moved"
    assert any("base_revision" in item for item in moved_base_diagnostic["supporting_evidence"])
    snapshot.write_text("# Issue 382\nChanged acceptance.\n", encoding="utf-8")
    changed_source = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert changed_source.returncode != 0
    changed_source_diagnostic = json.loads(changed_source.stdout)["diagnostics"][0]
    assert changed_source_diagnostic["code"] == "result.stale"
    assert "review the delta" not in changed_source_diagnostic["required_action"]
    snapshot.write_bytes(snapshot_bytes)
    relocated = tmp_path / "relocated"
    shutil.copytree(repo, relocated)
    relocated_output = relocated / output.relative_to(repo)
    relocated_check = _run(relocated, "--input", f"output={relocated_output}", "--format", "json", "check")
    assert relocated_check.returncode != 0
    assert json.loads(relocated_check.stdout)["diagnostics"][0]["code"] == "result.stale"
    output.write_text(output.read_text(encoding="utf-8").replace("`clear`", "`blocked`"), encoding="utf-8")
    before = output.read_bytes()
    checked = _run(repo, "--input", f"output={output}", "--format", "json", "check")
    assert checked.returncode != 0
    assert json.loads(checked.stdout)["diagnostics"][0]["code"] == "artifact.integrity_stale"
    assert output.read_bytes() == before
    (repo / ".first-four-hours" / "assessments" / "tracked.md").write_text("tracked\n", encoding="utf-8")
    _git(repo, "add", "-f", ".first-four-hours/assessments/tracked.md")
    resealed, _ = _seal(repo, tmp_path, _bundle(tmp_path), output)
    assert resealed.returncode != 0
    assert json.loads(resealed.stdout)["diagnostics"][0]["code"] == "workspace.namespace_tracked"
    assert output.read_bytes() == before
    reprepared = _run(repo, "--input", "slug=Other Check", "--format", "json", "prepare")
    assert reprepared.returncode != 0
    assert json.loads(reprepared.stdout)["diagnostics"][0]["code"] == "workspace.namespace_tracked"
    assert not (repo / ".first-four-hours" / "assessments" / "other-check").exists()
    _git(repo, "commit", "-qm", "track the assessment namespace")
    _git(repo, "rm", "-q", "--cached", ".first-four-hours/assessments/tracked.md")
    assert _git(repo, "ls-files", "--", ".first-four-hours/assessments") == ""
    staged, _ = _seal(repo, tmp_path, _bundle(tmp_path, limitations=["tracked.md removal not examined"]), output)
    assert staged.returncode != 0
    assert json.loads(staged.stdout)["diagnostics"][0]["code"] == "workspace.namespace_tracked"
    assert output.read_bytes() == before
    head_prepared = _run(repo, "--input", "slug=Third Check", "--format", "json", "prepare")
    assert head_prepared.returncode != 0
    assert json.loads(head_prepared.stdout)["diagnostics"][0]["code"] == "workspace.namespace_tracked"
    assert not (repo / ".first-four-hours" / "assessments" / "third-check").exists()
    (repo / ".git" / _git(repo, "symbolic-ref", "HEAD")).write_text("garbage\n", encoding="utf-8")
    broken = _run(repo, "--input", "slug=Third Check", "--format", "json", "prepare")
    assert broken.returncode != 0
    assert json.loads(broken.stdout)["diagnostics"][0]["code"] == "workspace.git.tracked_check"
    assert not (repo / ".first-four-hours" / "assessments" / "third-check").exists()
