"""Provider-free Assess result, revision, source-snapshot, and publication contract."""

from __future__ import annotations

import bisect
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from _diagnostic_contract import normalize_diagnostic
from _skill_protocol_runtime import compatible_version, compatible_version_pattern

CONTRACT_VERSION = "1.15.0"
RESULT_FILENAME = "assessment.md"
ASSESSMENT_ARTIFACT_ROOT = ".first-four-hours"
ASSESSMENT_WORKSPACE_PARTS = (ASSESSMENT_ARTIFACT_ROOT, "assessments")
ASSESSMENT_WORKSPACE_DIR = "/".join(ASSESSMENT_WORKSPACE_PARTS)
ASSESSMENT_WORKSPACE_RULE = f"/{ASSESSMENT_WORKSPACE_DIR}/"
RESULTS = {"clear", "findings", "blocked"}
SCENARIO_CODE_RE = re.compile(r"`|[\w./\\-]+\.[A-Za-z][A-Za-z0-9]*(?::|#L)\d+")
TOP_LEVEL_FIELDS = {
    "schema_version",
    "target",
    "base_ref",
    "head_ref",
    "assessed_sources",
    "result",
    "examined",
    "findings",
    "limitations",
}
OPTIONAL_TOP_LEVEL_FIELDS = {"follow_ups"}
SOURCE_FIELDS = {"id", "role", "locator", "path"}
SOURCE_ROLES = {"target", "authority", "evidence", "proof", "diagnosis", "slice"}
SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
FINDING_FIELDS = {
    "severity",
    "basis",
    "defect",
    "scenario",
    "locators",
    "consequence",
    "required_truth",
}
FILE_LOCATOR_FIELDS = {"kind", "path", "start_line", "end_line"}
SOURCE_LOCATOR_FIELDS = {"kind", "source_id"}
FILE_LOCATOR_KINDS = {"base-file", "head-file"}
PATH_LOCATOR_FIELDS = {"kind", "path"}
PATH_LOCATOR_KINDS = {"base-path", "head-path"}
FOLLOW_UP_FIELDS = {"reason", "defect", "locators", "consequence", "required_truth"}
FOLLOW_UP_REASONS = ("unrequested proof", "unchanged code")
BASES = {"observed", "reasoned"}
FINDING_SEVERITIES = ("P0", "P1", "P2", "P3")
NO_LIMITATIONS = "Assessor declared no material limitations."
LEADING_HEADINGS = ["# Assessment", "## Result", "## Findings"]
TRAILING_HEADINGS = ["## Follow-ups", "## Limitations", "## Target", "## Assessed snapshots", "## Examined"]
V1_12_TRAILING_HEADINGS = ["## Limitations", "## Target", "## Assessed snapshots", "## Examined"]
LEGACY_TRAILING_HEADINGS = [
    "## Limitations",
    "## Changed paths not examined",
    "## Target",
    "## Assessed snapshots",
    "## Examined",
]
SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RECEIPT_RE = re.compile(rf"^<!-- assessment-result: {compatible_version_pattern(CONTRACT_VERSION)}; sha256: ([0-9a-f]{{64}}) -->$")
RETIRED_RECEIPT_RE = re.compile(r"^<!-- assessment-result: ([^;\s]+); ")
HEADING_RE = re.compile(r"^#{1,6} .+$", re.MULTILINE)
PATH_CHAR_RE = re.compile(r"[\w./\\-]")
PATH_CONTINUATION_RE = re.compile(r"[\w/\\-]|\.[\w/\\-]")
GIT_TIMEOUT_SECONDS = 10
SKILL_ROOT = Path(__file__).resolve().parent.parent
PUBLISH_ACTIONS = {
    "publish.result_not_findings": "Nothing was posted. Only a findings assessment can be posted.",
    "publish.target_not_pull_request": (
        "Nothing was posted. To post, reassess with the pull request's url from gh pr view --json url as target, "
        "then seal it under a new slug and check it."
    ),
    "publish.unconfirmed": (
        "Nothing was posted. Preview again without confirm, show the user the exact body, and pass its body_sha256 "
        "only after an explicit yes."
    ),
    "publish.pull_request_unreadable": (
        "Nothing was posted. Repair gh access to the pull request (installation, authentication, or an account that "
        "can read it), then preview again."
    ),
    "publish.pull_request_mismatch": (
        "Nothing was posted. gh resolves a different pull request than the assessed target; reassess the intended "
        "pull request with its gh url as target."
    ),
    "publish.head_moved": (
        "Nothing was posted. Assess the pull request's current head, using delta review when it qualifies, seal it "
        "under a new slug and check it, then preview again."
    ),
    "publish.failed": (
        "The comment may or may not exist. Look at the pull request's conversation before offering to post again."
    ),
}


class AssessError(ValueError):
    """One repair-ready deterministic Assess contract failure."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        category: str = "malformed_input",
        path: str | Path = RESULT_FILENAME,
        evidence: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.category = category
        self.path = str(path)
        self.evidence = evidence or (message,)

    def diagnostic(self, *, phase: str) -> dict[str, Any]:
        if self.code in PUBLISH_ACTIONS:
            action = PUBLISH_ACTIONS[self.code]
        elif self.code in {"workspace.assessment_exists", "output.exists"}:
            action = "An assessment already exists at this slug and is never replaced. Keep it (on a re-review, check it for delta review), prepare a new slug, such as one ending in the short head revision, and seal there."
        elif self.code == "result.target_moved":
            action = "The base or head moved since this assessment. If it qualifies under the delta review reference, review the delta; otherwise perform a fresh full assessment against the current exact base/head and assessed snapshots. Then prepare a new slug and seal a new assessment.md there."
        elif self.category == "stale_evidence":
            action = "Perform a fresh full assessment against the current exact base/head and assessed snapshots, then prepare a new slug and seal a new assessment.md there."
        elif self.category == "unsafe_state":
            action = "Use the prepared ignored .first-four-hours/assessments/<slug>/assessment.md output path, keep source snapshots external, repair the named unsafe workspace/output condition, and retry without changing the assessed head."
        elif self.category in {"missing_evidence", "unavailable_prerequisite"}:
            action = "Provide the named local Git ref, snapshot, path, or proof and retry the same Assess command."
        else:
            action = "Correct the named Assess bundle or artifact field and retry the same command."
        return normalize_diagnostic(
            {
                "code": self.code,
                "category": self.category,
                "severity": "error",
                "message": self.message,
                "path": self.path,
                "required_action": action,
                "valid_repairs": [action],
                "supporting_evidence": list(self.evidence),
            },
            skill="assess",
            phase=phase,
            artifact=RESULT_FILENAME,
            path=self.path,
        )


@dataclasses.dataclass(frozen=True)
class GitBinding:
    repository_root: str
    repository_id: str
    base_ref: str
    base_revision: str
    head_ref: str
    head_revision: str


@dataclasses.dataclass(frozen=True)
class SourceBinding:
    id: str
    role: str
    locator: str
    path: str
    sha256: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "role": self.role,
            "locator": self.locator,
            "path": self.path,
            "sha256": self.sha256,
        }


@dataclasses.dataclass(frozen=True)
class AssessmentWorkspace:
    slug: str
    output_path: Path
    relative_output_path: str
    git_exclude: Path | None
    git_ignored: bool


def _fail(code: str, message: str, **kwargs: Any) -> AssessError:
    return AssessError(code, message, **kwargs)


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError as exc:
        raise _fail(
            "git.unavailable",
            "Git is required to bind an exact Assess base/head",
            category="unavailable_prerequisite",
            path=repo,
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise _fail(
            "git.timeout",
            "Git identity inspection timed out",
            category="unavailable_prerequisite",
            path=repo,
        ) from exc


def _git_text(repo: Path, *args: str, code: str, message: str) -> str:
    result = _git(repo, *args)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise _fail(
            code,
            message,
            category="missing_evidence",
            path=repo,
            evidence=tuple(item for item in (message, detail) if item),
        )
    try:
        return result.stdout.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError as exc:
        raise _fail(code, f"{message}: Git returned non-UTF-8 identity data", path=repo) from exc


def _workspace_fail(code: str, message: str, *, path: str | Path) -> AssessError:
    return _fail(code, message, category="unsafe_state", path=path)


def _normalize_assessment_slug(name: str) -> str:
    if not isinstance(name, str):
        raise _workspace_fail("workspace.slug.type", "assessment slug must be a string", path=ASSESSMENT_WORKSPACE_DIR)
    normalized = name.strip().casefold()
    slug = re.sub(r"-+", "-", "".join(character if character.isalnum() else "-" for character in normalized)).strip("-")
    if not slug:
        raise _workspace_fail(
            "workspace.slug.empty",
            "assessment slug must contain at least one letter or digit",
            path=ASSESSMENT_WORKSPACE_DIR,
        )
    return slug


def _prepare_git_context(repo_root: Path) -> tuple[Path, Path]:
    try:
        supplied = repo_root.resolve(strict=True)
    except OSError as exc:
        raise _fail(
            "target.repository_missing",
            f"assessed repository is unavailable: {repo_root}",
            category="unavailable_prerequisite",
            path=repo_root,
        ) from exc
    if not supplied.is_dir():
        raise _workspace_fail(
            "target.repository_invalid", f"assessed repository is not a directory: {supplied}", path=supplied
        )
    top_result = _git(supplied, "rev-parse", "--show-toplevel")
    top_raw = top_result.stdout.decode("utf-8", errors="replace").strip()
    if top_result.returncode != 0 or not top_raw:
        raise _workspace_fail(
            "target.not_git",
            "Assess prepare requires a Git repository worktree root",
            path=supplied,
        )
    top = Path(top_raw).resolve()
    if supplied != top:
        raise _fail(
            "target.root_mismatch",
            f"repo-root must be the Git worktree root (expected {top})",
            category="contract_contradiction",
            path=supplied,
        )
    result = _git(top, "rev-parse", "--git-path", "info/exclude")
    git_path = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode != 0 or not git_path:
        raise _workspace_fail(
            "workspace.git.exclude_unresolved",
            "Git repository has no resolvable worktree-local info/exclude path",
            path=top,
        )
    exclude = Path(git_path)
    if not exclude.is_absolute():
        exclude = top / exclude
    exclude = exclude.resolve(strict=False)
    if exclude.exists() and (exclude.is_dir() or exclude.is_symlink()):
        raise _workspace_fail(
            "workspace.git.exclude_unsafe",
            f"Git exclude path is not a regular file: {exclude}",
            path=exclude,
        )
    return top, exclude


def _ensure_assessments_git_exclude(root: Path, relative_path: str, exclude: Path) -> tuple[Path, bool]:
    ignored = _git(root, "check-ignore", "--no-index", "--quiet", "--", relative_path)
    if ignored.returncode == 0:
        return exclude, True
    if ignored.returncode != 1:
        raise _workspace_fail(
            "workspace.git.ignore_check",
            "cannot query the repository ignore boundary",
            path=root,
        )
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    lines = {line.strip() for line in existing.replace("\r\n", "\n").splitlines()}
    if ASSESSMENT_WORKSPACE_RULE not in lines and f"{ASSESSMENT_WORKSPACE_DIR}/" not in lines:
        separator = "" if not existing or existing.endswith(("\n", "\r")) else "\n"
        _atomic_write_text(exclude, existing + separator + ASSESSMENT_WORKSPACE_RULE + "\n")
    final = _git(root, "check-ignore", "--no-index", "--quiet", "--", relative_path)
    if final.returncode != 0:
        raise _workspace_fail(
            "workspace.git.ignore_boundary",
            "the local Git exclude does not cover the Assess workspace output",
            path=exclude,
        )
    return exclude, True


def _refuse_tracked_namespace(root: Path) -> None:
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    # Exit 1 also covers a branch ref holding garbage; only a resolvable symbolic HEAD is truly unborn.
    unborn = head.returncode == 1 and _git(root, "symbolic-ref", "--quiet", "HEAD").returncode == 0
    if head.returncode != 0 and not unborn:
        raise _workspace_fail(
            "workspace.git.tracked_check",
            f"cannot establish whether the {ASSESSMENT_WORKSPACE_DIR}/ namespace is tracked; repair Git metadata and retry",
            path=root,
        )
    tree_args = ["--with-tree=HEAD"] if head.returncode == 0 else []
    listed = _git(root, "ls-files", *tree_args, "--", f":(icase){ASSESSMENT_WORKSPACE_DIR}")
    if listed.returncode != 0:
        raise _workspace_fail(
            "workspace.git.tracked_check",
            f"cannot establish whether the {ASSESSMENT_WORKSPACE_DIR}/ namespace is tracked; repair Git metadata and retry",
            path=root,
        )
    if listed.stdout.strip():
        raise _workspace_fail(
            "workspace.namespace_tracked",
            f"the {ASSESSMENT_WORKSPACE_DIR}/ namespace already contains tracked project files; resolve that project conflict before preparing or sealing",
            path=root / ASSESSMENT_WORKSPACE_DIR,
        )


def _is_linked(path: Path) -> bool:
    """Return whether path is a link, including a dangling one or a Windows junction pathlib does not report."""
    if path.is_symlink() or os.path.lexists(path) and not path.exists():
        return True
    return path.exists() and os.path.normcase(str(path.resolve())) != os.path.normcase(str(path.absolute()))


def prepare_assessment_workspace(repo_root: Path, slug: str) -> AssessmentWorkspace:
    root, exclude = _prepare_git_context(repo_root)
    _refuse_tracked_namespace(root)
    normalized = _normalize_assessment_slug(slug)
    artifact_root = root / ASSESSMENT_ARTIFACT_ROOT
    workspace = root / ASSESSMENT_WORKSPACE_DIR
    task_dir = workspace / normalized
    # Refuse every linked or non-directory entry before any exclude write or directory creation.
    for path, code, label in (
        (artifact_root, "workspace.namespace_unsafe", "Assess artifact root"),
        (workspace, "workspace.namespace_unsafe", "Assess workspace namespace"),
        (task_dir, "workspace.task_unsafe", "Assess workspace task path"),
    ):
        if _is_linked(path) or path.exists() and not path.is_dir():
            raise _workspace_fail(code, f"{label} is not a real directory: {path}", path=path)
    if os.path.lexists(task_dir / RESULT_FILENAME):
        raise _workspace_fail(
            "workspace.assessment_exists",
            f"An assessment already exists for this slug at {task_dir / RESULT_FILENAME}; a sealed assessment is never replaced",
            path=task_dir / RESULT_FILENAME,
        )
    relative_output = PurePosixPath(ASSESSMENT_WORKSPACE_DIR, normalized, RESULT_FILENAME).as_posix()
    git_exclude, git_ignored = _ensure_assessments_git_exclude(root, relative_output, exclude)
    task_dir.mkdir(parents=True, exist_ok=True)
    return AssessmentWorkspace(
        slug=normalized,
        output_path=task_dir / RESULT_FILENAME,
        relative_output_path=relative_output,
        git_exclude=git_exclude,
        git_ignored=git_ignored,
    )


def _resolve_ref(repo: Path, ref: str, role: str) -> str:
    revision = _git_text(
        repo,
        "rev-parse",
        "--verify",
        "--end-of-options",
        f"{ref}^{{commit}}",
        code=f"target.{role}_unavailable",
        message=f"{role.replace('_', ' ')} does not resolve to an exact commit: {ref}",
    )
    if not SHA_RE.fullmatch(revision):
        raise _fail(f"target.{role}_invalid", f"{role.replace('_', ' ')} did not resolve to a full commit ID: {ref}")
    return revision


def inspect_binding(repo_root: Path, base_ref: str, head_ref: str) -> GitBinding:
    try:
        supplied = repo_root.resolve(strict=True)
    except OSError as exc:
        raise _fail(
            "target.repository_missing",
            f"assessed repository is unavailable: {repo_root}",
            category="unavailable_prerequisite",
            path=repo_root,
        ) from exc
    if not supplied.is_dir():
        raise _fail("target.repository_invalid", f"assessed repository is not a directory: {supplied}", path=supplied)
    top = Path(
        _git_text(
            supplied,
            "rev-parse",
            "--show-toplevel",
            code="target.not_git",
            message="Assess requires a Git repository with exact base/head commits",
        )
    ).resolve()
    if supplied != top:
        raise _fail(
            "target.root_mismatch",
            f"repo-root must be the Git worktree root (expected {top})",
            category="contract_contradiction",
            path=supplied,
        )
    common_raw = _git_text(
        top,
        "rev-parse",
        "--git-common-dir",
        code="target.identity_unavailable",
        message="cannot resolve the assessed repository identity",
    )
    common = Path(common_raw)
    if not common.is_absolute():
        common = top / common
    return GitBinding(
        repository_root=str(top),
        repository_id=str(common.resolve()),
        base_ref=base_ref,
        base_revision=_resolve_ref(top, base_ref, "base_ref"),
        head_ref=head_ref,
        head_revision=_resolve_ref(top, head_ref, "head_ref"),
    )


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail("bundle.shape", f"{label} must be an object")
    return value


def _fields(value: dict[str, Any], expected: set[str], label: str) -> None:
    missing = sorted(expected - set(value))
    extra = sorted(set(value) - expected)
    if missing:
        raise _fail("bundle.field_missing", f"{label} is missing fields: {', '.join(missing)}")
    if extra:
        raise _fail("bundle.field_unsupported", f"{label} contains unsupported fields: {', '.join(extra)}")


def _string(value: Any, label: str, *, single_line: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail("bundle.string_invalid", f"{label} must be a non-empty string")
    if "\x00" in value or (single_line and ("\n" in value or "\r" in value)):
        raise _fail("bundle.string_invalid", f"{label} must be a safe{' single-line' if single_line else ''} string")
    return value.strip()


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list):
        raise _fail("bundle.array_invalid", f"{label} must be an array of strings")
    return [_string(item, f"{label}[{index}]") for index, item in enumerate(value)]


def _repository_path(value: Any, label: str) -> str:
    raw = _string(value, label, single_line=True)
    if "\\" in raw:
        raise _fail("locator.path_unsafe", f"{label} must use repository-relative forward slashes")
    pure = PurePosixPath(raw)
    if pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise _fail("locator.path_unsafe", f"{label} must be a safe repository-relative path: {raw}")
    return pure.as_posix()


def _source_id(value: Any, label: str) -> str:
    raw = _string(value, label, single_line=True)
    if not SOURCE_ID_RE.fullmatch(raw):
        raise _fail("source.id_invalid", f"{label} must be 1-80 letters, digits, dot, underscore, or hyphen")
    return raw


def _assessed_sources(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise _fail("source.invalid", "assessed_sources must be an array")
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw_source in enumerate(value):
        label = f"assessed_sources[{index}]"
        source = _object(raw_source, label)
        _fields(source, SOURCE_FIELDS, label)
        source_id = _source_id(source["id"], f"{label}.id")
        if source_id in seen:
            raise _fail("source.id_duplicate", f"{label}.id duplicates an earlier assessed source: {source_id}")
        seen.add(source_id)
        role = _string(source["role"], f"{label}.role", single_line=True)
        if role not in SOURCE_ROLES:
            raise _fail(
                "source.role_unsupported", f"{label}.role must be target, authority, evidence, proof, diagnosis, or slice"
            )
        sources.append(
            {
                "id": source_id,
                "role": role,
                "locator": _string(source["locator"], f"{label}.locator", single_line=True),
                "path": _string(source["path"], f"{label}.path", single_line=True),
            }
        )
    return sources


def _locators(value: list[Any], label: str, source_ids: set[str]) -> list[dict[str, Any]]:
    locators: list[dict[str, Any]] = []
    for locator_index, raw_locator in enumerate(value):
        locator_label = f"{label}[{locator_index}]"
        locator = _object(raw_locator, locator_label)
        kind = locator.get("kind")
        if kind in FILE_LOCATOR_KINDS:
            _fields(locator, FILE_LOCATOR_FIELDS, locator_label)
            start = locator["start_line"]
            end = locator["end_line"]
            if (
                not isinstance(start, int)
                or isinstance(start, bool)
                or not isinstance(end, int)
                or isinstance(end, bool)
                or start < 1
                or end < start
            ):
                raise _fail("locator.range_invalid", f"{locator_label} has an invalid positive line range")
            locators.append(
                {
                    "kind": kind,
                    "path": _repository_path(locator["path"], f"{locator_label}.path"),
                    "start_line": start,
                    "end_line": end,
                }
            )
        elif kind in PATH_LOCATOR_KINDS:
            _fields(locator, PATH_LOCATOR_FIELDS, locator_label)
            locators.append({"kind": kind, "path": _repository_path(locator["path"], f"{locator_label}.path")})
        elif kind == "source":
            _fields(locator, SOURCE_LOCATOR_FIELDS, locator_label)
            source_id = _source_id(locator["source_id"], f"{locator_label}.source_id")
            if source_id not in source_ids:
                raise _fail(
                    "locator.source_unknown",
                    f"{locator_label}.source_id references unknown assessed source: {source_id}",
                )
            locators.append({"kind": kind, "source_id": source_id})
        else:
            raise _fail(
                "locator.kind_unsupported",
                f"{locator_label}.kind must be base-file, head-file, base-path, head-path, or source",
            )
    return locators


def validate_bundle(raw: Any) -> dict[str, Any]:
    bundle = _object(raw, "bundle")
    if not compatible_version(bundle.get("schema_version"), CONTRACT_VERSION):
        raise _fail(
            "bundle.version_unsupported",
            f"schema_version must share major version {CONTRACT_VERSION.split('.')[0]} with {CONTRACT_VERSION!r}; "
            "a bundle authored under another schema requires a fresh full assessment",
            category="stale_evidence",
        )
    _fields(bundle, TOP_LEVEL_FIELDS | (OPTIONAL_TOP_LEVEL_FIELDS & set(bundle)), "bundle")
    target = _string(bundle["target"], "target")
    base_ref = _string(bundle["base_ref"], "base_ref", single_line=True)
    head_ref = _string(bundle["head_ref"], "head_ref", single_line=True)
    assessed_sources = _assessed_sources(bundle["assessed_sources"])
    source_ids = {source["id"] for source in assessed_sources}
    source_roles = {source["id"]: source["role"] for source in assessed_sources}
    result = bundle["result"]
    if not isinstance(result, str) or result not in RESULTS:
        raise _fail("result.unsupported", "result must be exactly clear, findings, or blocked")
    limitations = _string_list(bundle["limitations"], "limitations")
    if not isinstance(bundle["examined"], list):
        raise _fail("bundle.array_invalid", "examined must be an array of locators")
    examined = _locators(bundle["examined"], "examined", source_ids)
    if not isinstance(bundle["findings"], list):
        raise _fail("bundle.array_invalid", "findings must be an array")
    findings: list[dict[str, Any]] = []
    for finding_index, raw_finding in enumerate(bundle["findings"]):
        label = f"findings[{finding_index}]"
        finding = _object(raw_finding, label)
        severity = finding.get("severity")
        if not isinstance(severity, str) or severity not in FINDING_SEVERITIES:
            raise _fail(
                "finding.severity_invalid",
                f"{label}.severity must be exactly one of {', '.join(FINDING_SEVERITIES)}, "
                "most to least severe as defined under Severity in the assess guidance",
            )
        _fields(finding, FINDING_FIELDS, label)
        raw_locators = finding["locators"]
        if not isinstance(raw_locators, list) or not raw_locators:
            raise _fail("finding.locators_missing", f"{label}.locators must be a non-empty array")
        locators = _locators(raw_locators, f"{label}.locators", source_ids)
        basis = finding["basis"]
        if not isinstance(basis, str) or basis not in BASES:
            raise _fail("finding.basis_invalid", f"{label}.basis must be exactly observed or reasoned")
        if basis == "observed" and not any(
            locator["kind"] == "source" and source_roles[locator["source_id"]] == "proof" for locator in locators
        ):
            raise _fail(
                "finding.basis_unproven",
                f"{label}.basis observed requires a source locator whose assessed source role is proof",
            )
        raw_scenario = finding["scenario"]
        if not isinstance(raw_scenario, list) or not raw_scenario:
            raise _fail("finding.scenario_missing", f"{label}.scenario must be a non-empty array of steps")
        scenario = _string_list(raw_scenario, f"{label}.scenario")
        for index, step in enumerate(scenario):
            if SCENARIO_CODE_RE.search(step):
                raise _fail(
                    "finding.scenario_technical",
                    f"{label}.scenario[{index}] must tell the story in plain words; move file:line references "
                    "and backticked code into the finding's locators or evidence",
                )
        findings.append(
            {
                "severity": severity,
                "basis": basis,
                "defect": _string(finding["defect"], f"{label}.defect"),
                "scenario": scenario,
                "locators": locators,
                "consequence": _string(finding["consequence"], f"{label}.consequence"),
                "required_truth": _string(finding["required_truth"], f"{label}.required_truth"),
            }
        )
    raw_follow_ups = bundle.get("follow_ups", [])
    if not isinstance(raw_follow_ups, list):
        raise _fail("bundle.array_invalid", "follow_ups must be an array")
    follow_ups: list[dict[str, Any]] = []
    for follow_up_index, raw_follow_up in enumerate(raw_follow_ups):
        label = f"follow_ups[{follow_up_index}]"
        follow_up = _object(raw_follow_up, label)
        reason = follow_up.get("reason")
        if not isinstance(reason, str) or reason not in FOLLOW_UP_REASONS:
            raise _fail(
                "follow_up.reason_invalid",
                f"{label}.reason must be exactly one of {', '.join(FOLLOW_UP_REASONS)}",
            )
        _fields(follow_up, FOLLOW_UP_FIELDS, label)
        raw_locators = follow_up["locators"]
        if not isinstance(raw_locators, list) or not raw_locators:
            raise _fail("follow_up.locators_missing", f"{label}.locators must be a non-empty array")
        follow_ups.append(
            {
                "reason": reason,
                "defect": _string(follow_up["defect"], f"{label}.defect"),
                "locators": _locators(raw_locators, f"{label}.locators", source_ids),
                "consequence": _string(follow_up["consequence"], f"{label}.consequence"),
                "required_truth": _string(follow_up["required_truth"], f"{label}.required_truth"),
            }
        )
    if result == "clear" and findings:
        raise _fail("result.contradiction", "clear cannot contain accepted findings", category="contract_contradiction")
    if result == "clear" and not examined:
        raise _fail(
            "result.coverage_missing",
            "clear requires at least one examined locator naming what the assessment inspected",
            category="contract_contradiction",
        )
    if result == "findings" and not findings:
        raise _fail(
            "result.contradiction", "findings requires at least one accepted finding", category="contract_contradiction"
        )
    if result == "blocked" and not limitations:
        raise _fail(
            "result.contradiction",
            "blocked requires at least one material limitation",
            category="contract_contradiction",
        )
    return {
        "schema_version": CONTRACT_VERSION,
        "target": target,
        "base_ref": base_ref,
        "head_ref": head_ref,
        "assessed_sources": assessed_sources,
        "result": result,
        "examined": examined,
        "findings": findings,
        "follow_ups": follow_ups,
        "limitations": limitations,
    }


def read_bundle(path: Path, repo_root: Path) -> dict[str, Any]:
    if not path.is_file():
        raise _fail(
            "bundle.missing",
            f"bundle must be an existing regular JSON file: {path}",
            category="missing_evidence",
            path=path,
        )
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise _fail(
            "bundle.missing", f"bundle cannot be resolved: {path}", category="missing_evidence", path=path
        ) from exc
    if _within(resolved, SKILL_ROOT) or _within(resolved, repo_root.resolve()):
        raise _fail(
            "bundle.location_unsafe",
            "temporary Assess bundle must be outside the installed skill and assessed repository",
            category="unsafe_state",
            path=resolved,
        )
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _fail("bundle.invalid", f"cannot read Assess bundle: {exc}", path=resolved) from exc
    return validate_bundle(raw)


def _canonical_source_path(raw: str, repo_root: Path, output: Path | None) -> Path:
    path = Path(raw)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise _fail(
            "source.missing", f"assessed source snapshot is missing: {raw}", category="missing_evidence", path=raw
        ) from exc
    if not resolved.is_file():
        raise _fail(
            "source.type_invalid",
            f"assessed source snapshot is not a regular file: {resolved}",
            category="missing_evidence",
            path=resolved,
        )
    if os.path.lexists(resolved) and resolved.is_symlink():
        raise _fail(
            "source.symlink_unsafe",
            "assessed source snapshot cannot be a symlink",
            category="unsafe_state",
            path=resolved,
        )
    if _within(resolved, SKILL_ROOT):
        raise _fail(
            "source.in_skill",
            "assessed source snapshot cannot be inside the installed skill",
            category="unsafe_state",
            path=resolved,
        )
    if _within(resolved, repo_root.resolve()):
        raise _fail(
            "source.in_repo",
            "assessed source snapshot must be outside the assessed repository",
            category="unsafe_state",
            path=resolved,
        )
    if output is not None:
        try:
            if resolved == output.resolve():
                raise _fail(
                    "source.output_alias",
                    "assessed source snapshot cannot be the assessment.md output",
                    category="unsafe_state",
                    path=resolved,
                )
        except OSError:
            pass
    return resolved


def bind_sources(bundle: dict[str, Any], repo_root: Path, output: Path | None = None) -> tuple[SourceBinding, ...]:
    bindings: list[SourceBinding] = []
    for source in bundle["assessed_sources"]:
        path = _canonical_source_path(source["path"], repo_root, output)
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise _fail(
                "source.missing",
                f"assessed source snapshot cannot be read: {path}",
                category="missing_evidence",
                path=path,
            ) from exc
        bindings.append(
            SourceBinding(
                id=source["id"],
                role=source["role"],
                locator=source["locator"],
                path=str(path),
                sha256=hashlib.sha256(payload).hexdigest(),
            )
        )
    return tuple(bindings)


def _source_map(sources: tuple[SourceBinding, ...]) -> dict[str, SourceBinding]:
    return {source.id: source for source in sources}


def _git_blob(repo: Path, revision: str, path: str, label: str) -> bytes:
    parts = PurePosixPath(path).parts
    for index in range(1, len(parts) + 1):
        prefix = "/".join(parts[:index])
        entry = _git(repo, "ls-tree", revision, "--", f":(literal){prefix}")
        line = entry.stdout.decode("utf-8", errors="replace").strip()
        if entry.returncode or not line:
            raise _fail(
                "locator.path_missing",
                f"{label} is missing from {revision}: {path}",
                category="missing_evidence",
                path=path,
            )
        metadata = line.split("\t", 1)[0].split()
        if len(metadata) < 2:
            raise _fail("locator.path_invalid", f"{label} has malformed Git tree metadata: {path}", path=path)
        mode, object_type = metadata[:2]
        if mode == "120000":
            raise _fail(
                "locator.path_unsafe", f"{label} traverses a Git symlink: {path}", category="unsafe_state", path=path
            )
        if mode == "160000":
            raise _fail(
                "locator.path_unsafe", f"{label} crosses a Git submodule: {path}", category="unsafe_state", path=path
            )
        if index == len(parts) and object_type != "blob":
            raise _fail("locator.path_invalid", f"{label} is not a regular Git blob: {path}", path=path)
    blob = _git(repo, "cat-file", "blob", f"{revision}:{path}")
    if blob.returncode:
        raise _fail(
            "locator.path_missing",
            f"{label} cannot read {path} from {revision}",
            category="missing_evidence",
            path=path,
        )
    return blob.stdout


def _bind_locator(
    locator: dict[str, Any], label: str, binding: GitBinding, source_by_id: dict[str, SourceBinding]
) -> dict[str, str]:
    kind = locator["kind"]
    if kind == "source":
        source = source_by_id[locator["source_id"]]
        return {
            "kind": kind,
            "source_id": source.id,
            "role": source.role,
            "locator": source.locator,
            "sha256": source.sha256,
        }
    repo = Path(binding.repository_root)
    if kind in PATH_LOCATOR_KINDS:
        revision = binding.base_revision if kind == "base-path" else binding.head_revision
        entry = _git(repo, "ls-tree", revision, "--", f":(literal){locator['path']}")
        if entry.returncode or not entry.stdout.strip():
            raise _fail(
                "locator.path_missing",
                f"{label} is missing from {revision}: {locator['path']}",
                category="missing_evidence",
                path=locator["path"],
            )
        return {"kind": kind, "locator": f"{revision}:{locator['path']}"}
    revision = binding.base_revision if kind == "base-file" else binding.head_revision
    payload = _git_blob(repo, revision, locator["path"], label)
    try:
        text = payload.decode("utf-8", errors="strict").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise _fail(
            "locator.content_invalid", f"{label} must refer to UTF-8 text", path=locator["path"]
        ) from exc
    lines = text.splitlines()
    if locator["end_line"] > len(lines):
        raise _fail(
            "locator.range_invalid",
            f"{label} line range {locator['start_line']}-{locator['end_line']} exceeds {len(lines)} lines",
            category="missing_evidence",
            path=locator["path"],
        )
    return {"kind": kind, "locator": f"{revision}:{locator['path']}#L{locator['start_line']}-L{locator['end_line']}"}


def bind_all_locators(
    bundle: dict[str, Any], binding: GitBinding, sources: tuple[SourceBinding, ...]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    source_by_id = _source_map(sources)
    errors: list[AssessError] = []

    def bind(locator: dict[str, Any], label: str) -> dict[str, str]:
        try:
            return _bind_locator(locator, label, binding, source_by_id)
        except AssessError as exc:
            if not exc.code.startswith("locator."):
                raise
            errors.append(exc)
            return {}

    findings = [
        {
            **finding,
            "locators": [
                bind(locator, f"findings[{finding_index}].locators[{locator_index}]")
                for locator_index, locator in enumerate(finding["locators"])
            ],
        }
        for finding_index, finding in enumerate(bundle["findings"])
    ]
    follow_ups = [
        {
            **follow_up,
            "locators": [
                bind(locator, f"follow_ups[{follow_up_index}].locators[{locator_index}]")
                for locator_index, locator in enumerate(follow_up["locators"])
            ],
        }
        for follow_up_index, follow_up in enumerate(bundle["follow_ups"])
    ]
    examined = [bind(locator, f"examined[{index}]") for index, locator in enumerate(bundle["examined"])]
    if len(errors) == 1:
        raise errors[0]
    if errors:
        first = errors[0]
        messages = tuple(error.message for error in errors)
        raise _fail(
            first.code,
            f"{len(errors)} locators failed to bind: " + "; ".join(messages),
            category=first.category,
            path=first.path,
            evidence=messages,
        )
    return findings, follow_ups, examined


def _changed_paths(binding: GitBinding) -> list[str]:
    repo = Path(binding.repository_root)
    options = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "-z")
    diff = _git(repo, *options, f"{binding.base_revision}...{binding.head_revision}", "--")
    if diff.returncode:
        diff = _git(repo, *options, binding.base_revision, binding.head_revision, "--")
    if diff.returncode:
        message = "changed paths between base and head cannot be listed"
        detail = diff.stderr.decode("utf-8", errors="replace").strip()
        raise _fail(
            "target.delta_unavailable",
            message,
            category="missing_evidence",
            path=repo,
            evidence=tuple(item for item in (message, detail) if item),
        )
    return sorted({item for item in diff.stdout.decode("utf-8", errors="replace").split("\0") if item})


def _is_canon_verdict(binding: SourceBinding) -> bool:
    try:
        payload = json.loads(Path(binding.path).read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("mode") == "surface" and "canon" in payload


def slice_directories(changed: list[str]) -> list[str]:
    directories: set[str] = set()
    for path in changed:
        *folders, name = path.split("/")
        if any(folder.lower() in {"test", "tests", "docs"} for folder in folders):
            continue
        if not folders and name.lower() in {"changelog.md", "version"}:
            continue
        directories.add("/".join(folders) if folders else ".")
    return sorted(directories)


def _unexamined_paths(bundle: dict[str, Any], changed: list[str]) -> list[str]:
    cited = {
        locator["path"]
        for locator in [
            *bundle["examined"],
            *(item for finding in bundle["findings"] for item in finding["locators"]),
            *(item for follow_up in bundle["follow_ups"] for item in follow_up["locators"]),
        ]
        if locator["kind"] in FILE_LOCATOR_KINDS | PATH_LOCATOR_KINDS
    }
    return [path for path in changed if path not in cited]


def _unnamed_paths(paths: list[str], changed: list[str], limitations: list[str]) -> list[str]:
    """Return paths that no limitation names as a complete path rather than inside a longer one."""
    # Paths never contain NUL, so no match spans two limitations.
    text = "\0".join(limitations)
    spans = sorted(span for other in changed for span in _occurrences(other, text))
    starts = [start for start, _ in spans]
    reach: list[int] = []
    longest_at: dict[int, int] = {}
    for start, end in spans:
        reach.append(max(end, reach[-1]) if reach else end)
        longest_at[start] = max(end, longest_at.get(start, end))

    def covered(start: int, end: int) -> bool:
        # Any other changed-path match enclosing this span is longer and contains the path.
        before = bisect.bisect_left(starts, start)
        return (before > 0 and reach[before - 1] >= end) or longest_at.get(start, end) > end

    return [path for path in paths if all(covered(*span) for span in _occurrences(path, text, bounded=True))]


def _occurrences(path: str, text: str, *, bounded: bool = False) -> list[tuple[int, int]]:
    """Return non-overlapping spans of path in text; bounded spans must not continue a longer path-like name."""
    spans: list[tuple[int, int]] = []
    start = text.find(path)
    while start >= 0:
        end = start + len(path)
        if bounded and (
            (start and PATH_CHAR_RE.match(text, start - 1))
            or PATH_CONTINUATION_RE.match(text, end)
        ):
            start = text.find(path, start + 1)
            continue
        spans.append((start, end))
        start = text.find(path, end)
    return spans


def _scalar(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def render_result(
    bundle: dict[str, Any],
    binding: GitBinding,
    sources: tuple[SourceBinding, ...],
    examined: list[dict[str, str]],
    findings: list[dict[str, Any]],
    follow_ups: list[dict[str, Any]],
) -> str:
    lines = ["# Assessment", "", "## Result", "", f"`{bundle['result']}`", "", "## Findings", ""]
    if not findings:
        lines.append("No material findings.")
    for index, finding in enumerate(findings, start=1):
        if index > 1:
            lines.append("")
        lines.extend(
            [
                f"### Finding {index}",
                "",
                f"- Severity: {_scalar(finding['severity'])}",
                f"- Basis: {_scalar(finding['basis'])}",
                f"- Defect: {_scalar(finding['defect'])}",
                "- Scenario:",
                *[f"  - {_scalar(step)}" for step in finding["scenario"]],
                "- Evidence / authority:",
                *[f"  - {_scalar(locator)}" for locator in finding["locators"]],
                f"- Consequence: {_scalar(finding['consequence'])}",
                f"- Required truth: {_scalar(finding['required_truth'])}",
            ]
        )
    lines.extend(["", "## Follow-ups", ""])
    if not follow_ups:
        lines.append("No follow-ups.")
    lines.extend(f"- {_scalar(follow_up)}" for follow_up in follow_ups)
    lines.extend(["", "## Limitations", ""])
    if not bundle["limitations"]:
        lines.append(NO_LIMITATIONS)
    else:
        lines.extend(f"- {_scalar(item)}" for item in bundle["limitations"])
    lines.extend(
        [
            "",
            "## Target",
            "",
            f"- Target: {_scalar(bundle['target'])}",
            f"- Repository root: {_scalar(binding.repository_root)}",
            f"- Repository ID: {_scalar(binding.repository_id)}",
            f"- Base ref: {_scalar(binding.base_ref)}",
            f"- Base revision: {_scalar(binding.base_revision)}",
            f"- Head ref: {_scalar(binding.head_ref)}",
            f"- Head revision: {_scalar(binding.head_revision)}",
            "",
            "## Assessed snapshots",
            "",
        ]
    )
    lines.extend(f"- {_scalar(source.as_dict())}" for source in sources)
    lines.extend(["", "## Examined", ""])
    if not examined:
        lines.append("No examined locators.")
    lines.extend(f"- {_scalar(locator)}" for locator in examined)
    body = "\n".join(lines) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return body + f"<!-- assessment-result: {CONTRACT_VERSION}; sha256: {digest} -->\n"


def _json_field(body: str, label: str) -> str:
    prefix = f"- {label}: "
    values = [line[len(prefix) :] for line in body.splitlines() if line.startswith(prefix)]
    if len(values) != 1:
        raise _fail("artifact.shape_invalid", f"assessment.md must contain exactly one {label} field", path=RESULT_FILENAME)
    try:
        value = json.loads(values[0])
    except json.JSONDecodeError as exc:
        raise _fail("artifact.shape_invalid", f"assessment.md {label} field is malformed", path=RESULT_FILENAME) from exc
    if not isinstance(value, str) or not value:
        raise _fail(
            "artifact.shape_invalid", f"assessment.md {label} field must be a non-empty string", path=RESULT_FILENAME
        )
    return value


def _parse_sources(body: str) -> list[dict[str, str]]:
    try:
        raw_section = body.split("\n## Assessed snapshots\n\n", 1)[1].split("\n## Examined\n", 1)[0]
    except IndexError as exc:
        raise _fail(
            "artifact.shape_invalid", "assessment.md assessed snapshots section is missing", path=RESULT_FILENAME
        ) from exc
    entries: list[dict[str, str]] = []
    for line in [item for item in raw_section.splitlines() if item]:
        if not line.startswith("- "):
            raise _fail(
                "artifact.shape_invalid",
                "assessment.md assessed snapshot entries must be list items",
                path=RESULT_FILENAME,
            )
        try:
            entry = json.loads(line[2:])
        except json.JSONDecodeError as exc:
            raise _fail(
                "artifact.shape_invalid", "assessment.md assessed snapshot entry is malformed", path=RESULT_FILENAME
            ) from exc
        if not isinstance(entry, dict) or set(entry) != {"id", "role", "locator", "path", "sha256"}:
            raise _fail(
                "artifact.shape_invalid",
                "assessment.md assessed snapshot entry has unsupported shape",
                path=RESULT_FILENAME,
            )
        values: dict[str, str] = {}
        for key, value in entry.items():
            if not isinstance(value, str) or not value:
                raise _fail(
                    "artifact.shape_invalid",
                    f"assessment.md assessed snapshot {key} must be a non-empty string",
                    path=RESULT_FILENAME,
                )
            values[key] = value
        if not SOURCE_ID_RE.fullmatch(values["id"]):
            raise _fail("artifact.shape_invalid", "assessment.md assessed snapshot id is invalid", path=RESULT_FILENAME)
        if values["role"] not in SOURCE_ROLES:
            raise _fail("artifact.shape_invalid", "assessment.md assessed snapshot role is invalid", path=RESULT_FILENAME)
        if not SHA256_RE.fullmatch(values["sha256"]):
            raise _fail("artifact.shape_invalid", "assessment.md assessed snapshot sha256 is invalid", path=RESULT_FILENAME)
        entries.append(values)
    if len({entry["id"] for entry in entries}) != len(entries):
        raise _fail("artifact.shape_invalid", "assessment.md assessed snapshot ids must be unique", path=RESULT_FILENAME)
    return entries


def parse_result(text: str) -> dict[str, Any]:
    head, separator, final = text.removesuffix("\n").rpartition("\n")
    body = head + "\n"
    match = RECEIPT_RE.fullmatch(final) if separator else None
    if match is None:
        for candidate in (final, text.partition("\n")[0]):
            retired = RETIRED_RECEIPT_RE.match(candidate)
            if retired is not None and not compatible_version(retired.group(1), CONTRACT_VERSION):
                raise _fail(
                    "artifact.version_unsupported",
                    f"assessment.md was sealed under unsupported Assess result contract {retired.group(1)}; "
                    f"contract {CONTRACT_VERSION} requires a fresh full assessment",
                    category="stale_evidence",
                    path=RESULT_FILENAME,
                )
        raise _fail(
            "artifact.receipt_invalid",
            "assessment.md receipt is missing, malformed, or not its final line",
            path=RESULT_FILENAME,
        )
    if any(line.startswith("<!-- assessment-result:") for line in body.splitlines()):
        raise _fail(
            "artifact.receipt_invalid",
            "assessment.md must carry exactly one receipt, on its final line",
            path=RESULT_FILENAME,
        )
    actual = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if actual != match.group(1):
        raise _fail(
            "artifact.integrity_stale",
            "assessment.md receipt does not match its content",
            category="stale_evidence",
            path=RESULT_FILENAME,
        )
    headings = HEADING_RE.findall(body)
    trailing = next(
        (
            candidate
            for candidate in (TRAILING_HEADINGS, V1_12_TRAILING_HEADINGS, LEGACY_TRAILING_HEADINGS)
            if len(headings) >= len(LEADING_HEADINGS) + len(candidate) and headings[-len(candidate) :] == candidate
        ),
        None,
    )
    if trailing is None or headings[: len(LEADING_HEADINGS)] != LEADING_HEADINGS:
        raise _fail("artifact.shape_invalid", "assessment.md headings are not canonical", path=RESULT_FILENAME)
    finding_headings = headings[len(LEADING_HEADINGS) : -len(trailing)]
    if finding_headings != [f"### Finding {index}" for index in range(1, len(finding_headings) + 1)]:
        raise _fail(
            "artifact.shape_invalid",
            "assessment.md finding headings must be contiguous and canonical",
            path=RESULT_FILENAME,
        )
    result_match = re.search(r"^## Result\n\n`(clear|findings|blocked)`$", body, re.MULTILINE)
    if result_match is None:
        raise _fail("artifact.shape_invalid", "assessment.md result is not canonical", path=RESULT_FILENAME)
    result = result_match.group(1)
    if result == "clear" and finding_headings:
        raise _fail("artifact.shape_invalid", "clear assessment.md cannot contain findings", path=RESULT_FILENAME)
    if result == "findings" and not finding_headings:
        raise _fail("artifact.shape_invalid", "findings assessment.md must contain a finding", path=RESULT_FILENAME)
    limitations = body.split("\n## Limitations\n\n", 1)[1].split("\n## ", 1)[0]
    if result == "blocked" and limitations == f"{NO_LIMITATIONS}\n":
        raise _fail("artifact.shape_invalid", "blocked assessment.md requires a material limitation", path=RESULT_FILENAME)
    base_revision = _json_field(body, "Base revision")
    head_revision = _json_field(body, "Head revision")
    if not SHA_RE.fullmatch(base_revision) or not SHA_RE.fullmatch(head_revision):
        raise _fail("artifact.shape_invalid", "assessment.md revisions must be full commit IDs", path=RESULT_FILENAME)
    return {
        "target": _json_field(body, "Target"),
        "repository_root": _json_field(body, "Repository root"),
        "repository_id": _json_field(body, "Repository ID"),
        "base_ref": _json_field(body, "Base ref"),
        "base_revision": base_revision,
        "head_ref": _json_field(body, "Head ref"),
        "head_revision": head_revision,
        "assessed_sources": _parse_sources(body),
        "result": result,
    }


FINDING_VALUE_LABELS = {
    "Severity": "severity",
    "Basis": "basis",
    "Defect": "defect",
    "Consequence": "consequence",
    "Required truth": "required_truth",
}
FINDING_LIST_LABELS = {"Scenario": "scenario", "Evidence / authority": "evidence"}
FINDING_HEADING_RE = re.compile(r"^### Finding [1-9][0-9]*$")


def _parse_findings(body: str) -> list[dict[str, Any]]:
    section = body.split("\n## Findings\n\n", 1)[1].split("\n## ", 1)[0]
    blocks: list[list[str]] = []
    for line in section.splitlines():
        if FINDING_HEADING_RE.fullmatch(line):
            blocks.append([])
        elif blocks:
            blocks[-1].append(line)
        elif line:
            raise _fail(
                "artifact.shape_invalid", "assessment.md finding 1 cannot be read for publishing: text before it"
            )
    findings: list[dict[str, Any]] = []
    for index, block in enumerate(blocks, start=1):

        def bad(reason: str, index: int = index) -> AssessError:
            return _fail(
                "artifact.shape_invalid", f"assessment.md finding {index} cannot be read for publishing: {reason}"
            )

        def load(raw: str, label: str) -> Any:
            try:
                return json.loads(raw)
            except json.JSONDecodeError as exc:
                raise bad(f"{label} is malformed JSON") from exc

        finding: dict[str, Any] = {}
        open_list: str | None = None
        for line in block:
            if not line:
                continue
            if line.startswith("  - "):
                if open_list is None:
                    raise bad(f"unexpected line {line!r}")
                item = load(line[4:], open_list)
                if open_list == "scenario" and (not isinstance(item, str) or not item):
                    raise bad("scenario items must be non-empty strings")
                if open_list == "evidence" and not isinstance(item, dict):
                    raise bad("evidence items must be objects")
                finding[open_list].append(item)
                continue
            open_list = None
            label, separator, raw = line[2:].partition(":") if line.startswith("- ") else ("", "", "")
            if separator and label in FINDING_VALUE_LABELS and raw.startswith(" "):
                key = FINDING_VALUE_LABELS[label]
                if key in finding:
                    raise bad(f"duplicate {label} field")
                value = load(raw[1:], label)
                if not isinstance(value, str) or not value:
                    raise bad(f"{label} must be a non-empty string")
                finding[key] = value
            elif separator and label in FINDING_LIST_LABELS and not raw:
                key = FINDING_LIST_LABELS[label]
                if key in finding:
                    raise bad(f"duplicate {label} field")
                finding[key] = []
                open_list = key
            else:
                raise bad(f"unexpected line {line!r}")
        finding.setdefault("scenario", [])
        required = {**FINDING_VALUE_LABELS, "Evidence / authority": "evidence"}
        missing = [label for label, key in required.items() if key not in finding]
        if missing:
            raise bad("missing " + ", ".join(missing))
        findings.append(
            {
                key: finding[key]
                for key in ("severity", "basis", "defect", "scenario", "evidence", "consequence", "required_truth")
            }
        )
    return findings


def _evidence_line(evidence: dict[str, Any], target_parts: tuple[str, str, str]) -> str:
    host, owner, repo = target_parts
    kind = evidence.get("kind")
    locator = evidence.get("locator")
    if kind == "source":
        source_id, role = evidence.get("source_id"), evidence.get("role")
        fields = (source_id, role, locator)
        if not isinstance(locator, str) or not all(isinstance(value, str) and value for value in fields):
            raise _fail("artifact.shape_invalid", "assessment.md source evidence cannot be read for publishing")
        line = f"Source `{source_id}` ({role})"
        return f"{line}: {locator}" if locator.startswith("https://") else line
    if kind not in FILE_LOCATOR_KINDS | PATH_LOCATOR_KINDS or not isinstance(locator, str):
        raise _fail("artifact.shape_invalid", f"assessment.md evidence kind cannot be published: {kind!r}")
    revision, separator, rest = locator.partition(":")
    if not separator or not revision or not rest:
        raise _fail("artifact.shape_invalid", f"assessment.md evidence locator cannot be split: {locator!r}")
    side = "head" if kind.startswith("head-") else "base"
    if kind in PATH_LOCATOR_KINDS:
        path, anchor = rest, ""
    else:
        path, separator, span = rest.rpartition("#L")
        start, dash, end = span.partition("-L")
        if not separator or not path or not dash or not start.isdigit() or not end.isdigit():
            raise _fail("artifact.shape_invalid", f"assessment.md evidence locator cannot be split: {locator!r}")
        anchor = f"#L{start}-L{end}"
    url = f"https://{host}/{owner}/{repo}/blob/{revision}/{quote(path, safe='/')}{anchor}"
    if not anchor:
        text = path
    elif start == end:
        text = f"{path} line {start}"
    else:
        text = f"{path} lines {start}-{end}"
    return f"[{text}]({url}) at {side} commit `{revision[:12]}`"


def render_comment(
    target_parts: tuple[str, str, str], base_revision: str, head_revision: str, findings: list[dict[str, Any]]
) -> str:
    count = "1 finding" if len(findings) == 1 else f"{len(findings)} findings"
    sections = [
        "## Assess findings",
        f"Assess reviewed head commit `{head_revision}` of this pull request against base commit `{base_revision}` "
        f"and found {count}. These findings cover that head commit only, not any later push.",
        "This comment shares review findings only. It is not an approval, a change request, or a statement that "
        "this pull request is ready to merge.",
    ]
    for index, finding in enumerate(findings, start=1):
        sections.extend([f"### Finding {index}: {finding['severity']}", f"**Defect:** {finding['defect']}"])
        if finding["scenario"]:
            sections.append("**Scenario:**")
            steps = enumerate(finding["scenario"], start=1)
            sections.append("\n".join(f"{step_index}. {step}" for step_index, step in steps))
        sections.append("**Evidence:**")
        sections.append("\n".join(f"- {_evidence_line(item, target_parts)}" for item in finding["evidence"]))
        sections.extend(
            [
                f"**Consequence:** {finding['consequence']}",
                f"**Truth to restore:** {finding['required_truth']}",
                f"**Basis:** {finding['basis']}",
            ]
        )
    return "\n\n".join(sections) + "\n"


PULL_REQUEST_URL_RE = re.compile(r"^https://([A-Za-z0-9.-]+)/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)$")


def run_gh(argv: list[str], cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        input=None if stdin is None else stdin.encode("utf-8"),
        capture_output=True,
        check=False,
        timeout=120,
    )
    return subprocess.CompletedProcess(
        argv,
        completed.returncode,
        completed.stdout.decode("utf-8", "replace"),
        completed.stderr.decode("utf-8", "replace"),
    )


def _gh_detail(completed: subprocess.CompletedProcess[str]) -> str:
    return completed.stderr.strip() or completed.stdout.strip()


def publish_findings(repo_root: Path, output: Path, confirm: str | None) -> dict[str, Any]:
    root = repo_root.resolve()
    try:
        checked = check_result(repo_root, output)
    except AssessError as exc:
        # The user decided that a moved base alone still posts: the comment names the exact base it reviewed.
        # check_result raises result.target_moved only when snapshots and identity are intact, so accept it
        # here only when the assessed head itself is unchanged.
        if exc.code != "result.target_moved":
            raise
        destination = _canonical_output(root, output)
        sealed = parse_result(destination.read_text(encoding="utf-8"))
        if inspect_binding(root, sealed["base_ref"], sealed["head_ref"]).head_revision != sealed["head_revision"]:
            raise
        checked = {
            "path": str(destination),
            "base_revision": sealed["base_revision"],
            "head_revision": sealed["head_revision"],
        }
    text = Path(checked["path"]).read_text(encoding="utf-8")
    stored = parse_result(text)
    if stored["head_revision"] != checked["head_revision"] or stored["base_revision"] != checked["base_revision"]:
        raise _fail("result.stale", "assessment.md changed while publishing", category="stale_evidence")
    if stored["result"] != "findings":
        raise _fail(
            "publish.result_not_findings",
            f"only a findings assessment can be posted; this one is `{stored['result']}`",
            category="contract_contradiction",
        )
    target = stored["target"]
    target_match = PULL_REQUEST_URL_RE.fullmatch(target)
    if target_match is None:
        raise _fail(
            "publish.target_not_pull_request",
            f"assessment target is not a pull request URL: {target}",
            category="contract_contradiction",
        )
    text_body = text.removesuffix("\n").rpartition("\n")[0] + "\n"
    body = render_comment(
        (target_match.group(1), target_match.group(2), target_match.group(3)),
        stored["base_revision"],
        stored["head_revision"],
        _parse_findings(text_body),
    )
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if confirm is not None and confirm != digest:
        raise _fail(
            "publish.unconfirmed",
            "confirm does not match the body_sha256 of the comment this assessment renders, "
            "so it is not the text the user confirmed",
            category="contract_contradiction",
        )
    try:
        viewed = run_gh(["gh", "pr", "view", target, "--json", "url,headRefOid"], root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _fail(
            "publish.pull_request_unreadable",
            f"gh pr view could not read {target}: {exc}",
            category="unavailable_prerequisite",
        ) from exc
    try:
        view = json.loads(viewed.stdout) if viewed.returncode == 0 else None
    except json.JSONDecodeError:
        view = None
    if not (isinstance(view, dict) and isinstance(view.get("url"), str) and isinstance(view.get("headRefOid"), str)):
        raise _fail(
            "publish.pull_request_unreadable",
            f"gh pr view could not read {target}: {_gh_detail(viewed)}",
            category="unavailable_prerequisite",
        )
    if view["url"] != target:
        raise _fail(
            "publish.pull_request_mismatch", f"gh resolves {target} to {view['url']}", category="contract_contradiction"
        )
    if view["headRefOid"] != stored["head_revision"]:
        raise _fail(
            "publish.head_moved",
            f"pull request head is {view['headRefOid']}, but the assessment covers {stored['head_revision']}",
            category="stale_evidence",
        )
    if confirm is None:
        return {
            "status": "preview",
            "posted": False,
            "target": target,
            "head_revision": stored["head_revision"],
            "body": body,
            "body_sha256": digest,
        }
    try:
        posted = run_gh(["gh", "pr", "comment", target, "--body-file", "-"], root, stdin=body)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _fail("publish.failed", f"gh pr comment failed: {exc}", category="unavailable_prerequisite") from exc
    if posted.returncode != 0:
        raise _fail(
            "publish.failed", f"gh pr comment failed: {_gh_detail(posted)}", category="unavailable_prerequisite"
        )
    stdout_lines = [line.strip() for line in posted.stdout.splitlines() if line.strip()]
    return {
        "status": "posted",
        "posted": True,
        "target": target,
        "head_revision": stored["head_revision"],
        "body_sha256": digest,
        "comment_url": stdout_lines[-1] if stdout_lines else "",
    }


def _canonical_output(repo_root: Path, output: Path) -> Path:
    if output.name != RESULT_FILENAME:
        raise _fail(
            "output.name_invalid",
            f"Assess output must be named exactly {RESULT_FILENAME}",
            category="unsafe_state",
            path=output,
        )
    if os.path.lexists(output) and output.is_symlink():
        raise _fail("output.symlink_unsafe", "Assess output cannot be a symlink", category="unsafe_state", path=output)
    try:
        parent = output.parent.resolve(strict=True)
    except OSError as exc:
        raise _fail(
            "output.parent_missing",
            f"Assess output parent must already exist: {output.parent}",
            category="unsafe_state",
            path=output,
        ) from exc
    if not parent.is_dir():
        raise _fail(
            "output.parent_invalid",
            f"Assess output parent is not a directory: {parent}",
            category="unsafe_state",
            path=output,
        )
    root = repo_root.resolve()
    parts = parent.relative_to(root).parts if _within(parent, root) else ()
    try:
        valid_slug = (
            len(parts) == 3
            and parts[:2] == ASSESSMENT_WORKSPACE_PARTS
            and _normalize_assessment_slug(parts[2]) == parts[2]
        )
    except AssessError:
        valid_slug = False
    if not valid_slug:
        raise _fail(
            "output.outside_workspace",
            "Assess output must resolve to .first-four-hours/assessments/<slug>/assessment.md inside the assessed repository",
            category="unsafe_state",
            path=output,
        )
    destination = parent / RESULT_FILENAME
    if destination.exists() and not destination.is_file():
        raise _fail(
            "output.type_invalid",
            f"Assess output is not a regular file: {destination}",
            category="unsafe_state",
            path=destination,
        )
    if _within(destination, SKILL_ROOT):
        raise _fail(
            "output.in_skill",
            "Assess output cannot be stored inside the installed skill",
            category="unsafe_state",
            path=destination,
        )
    _refuse_tracked_namespace(root)
    relative = destination.relative_to(root).as_posix()
    ignored = _git(root, "check-ignore", "--no-index", "--quiet", "--", relative)
    if ignored.returncode != 0:
        raise _fail(
            "output.not_ignored",
            "Assess output inside the assessed repository must be ignored",
            category="unsafe_state",
            path=destination,
        )
    return destination


def _source_bindings_match(current: tuple[SourceBinding, ...], expected: tuple[SourceBinding, ...]) -> bool:
    return tuple(source.as_dict() for source in current) == tuple(source.as_dict() for source in expected)


def _output_exists(destination: Path) -> AssessError:
    return _fail(
        "output.exists",
        f"An assessment already exists at {destination}; a sealed assessment is never replaced",
        category="unsafe_state",
        path=destination,
    )


def _publish(
    destination: Path,
    content: str,
    repo_root: Path,
    bundle: dict[str, Any],
    binding: GitBinding,
    source_bindings: tuple[SourceBinding, ...],
) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False
        ) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            temporary = Path(stream.name)
        current = inspect_binding(repo_root, bundle["base_ref"], bundle["head_ref"])
        current_sources = bind_sources(bundle, repo_root, destination)
        if current != binding or not _source_bindings_match(current_sources, source_bindings):
            raise _fail(
                "result.stale",
                "base/head or assessed snapshot identity changed while assessment.md was being sealed",
                category="stale_evidence",
                path=destination,
            )
        if _canonical_output(repo_root, destination) != destination:
            raise _fail(
                "output.changed",
                "Assess output identity changed before publication",
                category="unsafe_state",
                path=destination,
            )
        try:
            os.link(temporary, destination)
        except FileExistsError:
            raise _output_exists(destination) from None
        except OSError:
            if os.path.lexists(destination):
                raise _output_exists(destination) from None
            os.replace(temporary, destination)
            temporary = None
    except OSError as exc:
        raise _fail(
            "output.write_failed", f"Assess publication failed: {exc}", category="unsafe_state", path=destination
        ) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _is_ancestor(repo: Path, commit: str, revision: str) -> bool:
    return _git(repo, "merge-base", "--is-ancestor", commit, revision).returncode == 0


def _earlier_of_this_change(prior: dict[str, Any], binding: GitBinding, target: str) -> bool:
    if PULL_REQUEST_URL_RE.fullmatch(target) and prior["target"] == target:
        return True
    repo = Path(binding.repository_root)
    return _is_ancestor(repo, prior["head_revision"], binding.head_revision) and not _is_ancestor(
        repo, prior["head_revision"], binding.base_revision
    )


def _earlier_assessments(
    sources: tuple[SourceBinding, ...], binding: GitBinding, target: str
) -> list[dict[str, Any]]:
    """Return the parsed bound sources that are earlier assessments of this change."""
    priors: list[dict[str, Any]] = []
    for source in sources:
        try:
            prior = parse_result(Path(source.path).read_text(encoding="utf-8"))
        except (UnicodeDecodeError, AssessError):
            continue
        if _earlier_of_this_change(prior, binding, target):
            priors.append(prior)
    return priors


def _require_prior_authority(sources: tuple[SourceBinding, ...], binding: GitBinding, target: str) -> None:
    current = {source.sha256 for source in sources if source.role == "authority"}
    missing: list[str] = []
    for prior in _earlier_assessments(sources, binding, target):
        for earlier in prior["assessed_sources"]:
            if earlier["role"] == "authority" and earlier["sha256"] not in current:
                if earlier["locator"] not in missing:
                    missing.append(earlier["locator"])
    if missing:
        raise _fail(
            "source.prior_authority_dropped",
            "an assessment that binds an earlier assessment of this change, in any role, binds again as authority "
            "every authority snapshot that assessment bound; an earlier assessment of this change is one for the same "
            "pull request or whose head this head contains and the base does not; changed requirements take a "
            "whole-change assessment that binds no earlier one; not bound again: " + ", ".join(missing),
            category="contract_contradiction",
            evidence=tuple(missing),
        )


HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


def _range_changed(diff_text: str, start: int, end: int) -> bool:
    """Say whether a zero-context diff touches new-side lines start through end."""
    if not diff_text:
        return False
    hunks = HUNK_RE.findall(diff_text)
    if not hunks:
        return True
    for raw_first, raw_count in hunks:
        first = int(raw_first)
        count = int(raw_count) if raw_count else 1
        if count == 0:
            if start <= first < end:
                return True
        elif first <= end and first + count - 1 >= start:
            return True
    return False


def _unchanged_code_reference(
    sources: tuple[SourceBinding, ...], binding: GitBinding, target: str
) -> str | None:
    """Return the latest non-blocked earlier head that this head contains, or None when none or incomparable."""
    repo = Path(binding.repository_root)
    heads = sorted(
        {
            prior["head_revision"]
            for prior in _earlier_assessments(sources, binding, target)
            if prior["result"] != "blocked" and _is_ancestor(repo, prior["head_revision"], binding.head_revision)
        }
    )
    for candidate in heads:
        if all(_is_ancestor(repo, other, candidate) for other in heads):
            return candidate
    return None


def _require_unchanged_code(bundle: dict[str, Any], binding: GitBinding, sources: tuple[SourceBinding, ...]) -> None:
    indexes = [index for index, item in enumerate(bundle["follow_ups"]) if item["reason"] == "unchanged code"]
    if not indexes:
        return
    reference = _unchanged_code_reference(sources, binding, bundle["target"])
    if reference is None:
        raise _fail(
            "follow_up.earlier_unbound",
            "an unchanged code follow-up needs a bound, non-blocked earlier assessment of this change whose head "
            "this head contains; bind one, or else report the candidate as a finding",
            category="contract_contradiction",
        )
    repo = Path(binding.repository_root)
    diffs: dict[str, str] = {}

    def diff_of(path: str) -> str:
        if path not in diffs:
            diff = _git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                "--unified=0",
                reference,
                binding.head_revision,
                "--",
                f":(literal){path}",
            )
            if diff.returncode:
                message = f"the diff of {path} since the earlier assessed head {reference} cannot be read"
                detail = diff.stderr.decode("utf-8", errors="replace").strip()
                raise _fail(
                    "target.delta_unavailable",
                    message,
                    category="missing_evidence",
                    path=repo,
                    evidence=tuple(item for item in (message, detail) if item),
                )
            diffs[path] = diff.stdout.decode("utf-8", errors="replace")
        return diffs[path]

    violations: list[str] = []
    for index in indexes:
        label = f"follow_ups[{index}]"
        cited = [item for item in bundle["follow_ups"][index]["locators"] if item["kind"] in {"head-file", "head-path"}]
        if not cited:
            violations.append(f"{label} cites no head-file or head-path locator")
        for locator in cited:
            text = diff_of(locator["path"])
            if locator["kind"] == "head-file":
                where = f"{locator['path']} lines {locator['start_line']}-{locator['end_line']}"
                changed = _range_changed(text, locator["start_line"], locator["end_line"])
            else:
                where = locator["path"]
                changed = bool(text)
            if changed:
                violations.append(f"{label} cites {where}, changed since earlier assessed head {reference}")
    if violations:
        raise _fail(
            "follow_up.changed_since_earlier",
            "an unchanged code follow-up must cite only head lines unchanged since the latest earlier assessed head, "
            "and must cite at least one; a candidate in lines this delta changed is a finding at any severity: "
            + "; ".join(violations),
            category="contract_contradiction",
            evidence=tuple(violations),
        )


def seal_result(repo_root: Path, bundle_path: Path, output: Path) -> dict[str, Any]:
    root = repo_root.resolve()
    bundle = read_bundle(bundle_path, root)
    binding = inspect_binding(root, bundle["base_ref"], bundle["head_ref"])
    destination = _canonical_output(Path(binding.repository_root), output)
    if os.path.lexists(destination):
        raise _output_exists(destination)
    source_bindings = bind_sources(bundle, Path(binding.repository_root), destination)
    _require_prior_authority(source_bindings, binding, bundle["target"])
    findings, follow_ups, examined = bind_all_locators(bundle, binding, source_bindings)
    _require_unchanged_code(bundle, binding, source_bindings)
    changed = _changed_paths(binding)
    unexamined = _unexamined_paths(bundle, changed)
    unnamed = _unnamed_paths(unexamined, changed, bundle["limitations"])
    if unnamed:
        raise _fail(
            "result.unexamined_undisclosed",
            "changed paths that no examined or finding locator cites must be inspected or named in limitations "
            "by their complete repository paths; unnamed: " + ", ".join(unnamed),
            category="contract_contradiction",
            evidence=tuple(unnamed),
        )
    directories = slice_directories(changed)
    disclosed = any(source.role == "slice" and not _is_canon_verdict(source) for source in source_bindings) or any(
        "Behavior/Proof" in limitation for limitation in bundle["limitations"]
    )
    if len(directories) > 1 and not disclosed:
        raise _fail(
            "result.slice_undisclosed",
            "the change spans more than one directory once test, docs, and root changelog or version files are "
            "set aside (" + ", ".join(directories) + "); add the Behavior/Proof slice's return as an assessed "
            "source with role slice (a canon judge verdict is not that slice); only when no subagent can launch, name the unrun Behavior/Proof slice and that launch failure in limitations",
            category="contract_contradiction",
            evidence=tuple(directories),
        )
    content = render_result(bundle, binding, source_bindings, examined, findings, follow_ups)
    _publish(destination, content, Path(binding.repository_root), bundle, binding, source_bindings)
    return {
        "path": str(destination),
        "target": bundle["target"],
        "result": bundle["result"],
        "base_revision": binding.base_revision,
        "head_revision": binding.head_revision,
        "current": True,
        "unexamined_changed_paths": unexamined,
    }


def _stored_sources_current(stored: list[dict[str, str]], root: Path, destination: Path) -> list[str]:
    mismatches: list[str] = []
    for source in stored:
        try:
            path = _canonical_source_path(source["path"], root, destination)
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except AssessError as exc:
            raise exc
        except OSError as exc:
            raise _fail(
                "source.missing",
                f"assessed source snapshot cannot be read: {source['path']}",
                category="missing_evidence",
                path=source["path"],
            ) from exc
        expected_binding = {key: source[key] for key in ("id", "role", "locator", "path", "sha256")}
        actual_binding = {
            "id": source["id"],
            "role": source["role"],
            "locator": source["locator"],
            "path": str(path),
            "sha256": actual,
        }
        if actual_binding != expected_binding:
            mismatches.append(f"source {source['id']}: stored={expected_binding!r}, current={actual_binding!r}")
    return mismatches


def check_result(repo_root: Path, output: Path) -> dict[str, Any]:
    root = repo_root.resolve()
    destination = _canonical_output(root, output)
    if not destination.is_file():
        raise _fail(
            "artifact.missing",
            f"assessment.md is missing: {destination}",
            category="missing_evidence",
            path=destination,
        )
    try:
        stored = parse_result(destination.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise _fail("artifact.invalid", f"cannot read assessment.md: {exc}", path=destination) from exc
    current = inspect_binding(root, stored["base_ref"], stored["head_ref"])
    expected = {
        "repository_root": current.repository_root,
        "repository_id": current.repository_id,
        "base_revision": current.base_revision,
        "head_revision": current.head_revision,
    }
    mismatches = [field for field, value in expected.items() if stored[field] != value]
    source_mismatches = _stored_sources_current(stored["assessed_sources"], root, destination)
    if mismatches or source_mismatches:
        evidence = tuple(
            [f"{field}: stored={stored[field]!r}, current={expected[field]!r}" for field in mismatches]
            + source_mismatches
        )
        if not source_mismatches and set(mismatches) <= {"base_revision", "head_revision"}:
            raise _fail(
                "result.target_moved",
                "assessment.md was sealed against an earlier target: " + ", ".join(mismatches),
                category="stale_evidence",
                path=destination,
                evidence=evidence,
            )
        raise _fail(
            "result.stale",
            "assessment.md no longer matches current target identity: "
            + ", ".join(mismatches + ["assessed_sources"] if source_mismatches else mismatches),
            category="stale_evidence",
            path=destination,
            evidence=evidence,
        )
    return {
        "path": str(destination),
        "target": stored["target"],
        "result": stored["result"],
        "base_revision": stored["base_revision"],
        "head_revision": stored["head_revision"],
        "current": True,
    }
