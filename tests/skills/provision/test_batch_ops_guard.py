from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GUARD = ROOT / "skills" / "workbench" / "provision" / "assets" / "batch-ops" / "batch_ops_guard.py"


def test_guards_refuse_native_tools_only_while_batch_ops_is_connected(tmp_path):
    # The guard Provision installs beside the server refuses native tools only while batch-ops is
    # connected, and never strands a subagent, a path outside the project, or a disconnected session.
    # The checks run the hooks as the references document them, in a non-ASCII project whose own
    # json.py must never load.
    project = tmp_path / "guardé"
    project.mkdir()
    (project / "json.py").write_text('raise SystemExit("project json.py imported")\n', encoding="utf-8")
    references = ROOT / "skills" / "workbench" / "provision" / "references"
    lines = (references / "batch-ops.md").read_text(encoding="utf-8").splitlines()
    after = next(i for i, line in enumerate(lines) if line.startswith("6. **Guard.**"))
    fence = next(i for i in range(after, len(lines)) if lines[i].strip() == "```text")
    launcher = lines[fence + 1].strip()

    def hook(name):
        text = (references / name).read_text(encoding="utf-8")
        line = next(line for line in text.splitlines() if line.startswith("- **Guard:**"))
        return json.loads(re.search(r'`(\{"matcher"[^`]*)`', line).group(1))["hooks"][0]

    claude_hook, codex_hook = hook("claude-code.md"), hook("codex.md")
    agents_line = next(line for line in (references / "claude-code.md").read_text(encoding="utf-8").splitlines()
                       if line.startswith("- **batch-ops agents:**"))
    agent_hooks = json.loads(re.search(r'`(\{"PreToolUse"[^`]*)`', agents_line).group(1))["PreToolUse"]
    assert agent_hooks[0]["matcher"] == "Read"
    agent_hook = agent_hooks[0]["hooks"][0]
    claude_guard_line = next(line for line in (references / "claude-code.md").read_text(encoding="utf-8").splitlines()
                             if line.startswith("- **Guard:**"))
    claude_matcher = json.loads(re.search(r'`(\{"matcher"[^`]*)`', claude_guard_line).group(1))["matcher"].split("|")
    assert {"Monitor", "Bash", "PowerShell"} <= set(claude_matcher)  # Monitor reaches the guard as itself, shells stay guarded
    transcript = tmp_path / "session.jsonl"

    def delta(change):
        attachment = {"type": "mcp_instructions_delta", change: ["batch-ops"]}
        return json.dumps({"type": "attachment", "attachment": attachment}) + "\n"

    def guard(tool_input, tool="Read", codex=False, guard_path=GUARD, entry=None, **extra):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                 "cwd": str(project), "transcript_path": str(transcript), "permission_mode": "default", **extra}

        def fill(text):
            return text.replace("<python>", sys.executable).replace("<launcher>", launcher).replace("<guard>", str(guard_path))

        run = {"input": json.dumps(event, ensure_ascii=False).encode("utf-8"), "capture_output": True,
               "cwd": project, "env": {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}, "timeout": 30}
        if codex:
            done = subprocess.run(fill(codex_hook["command"]), shell=True, **run)
        else:
            entry = entry or claude_hook
            done = subprocess.run([fill(entry["command"]), *map(fill, entry["args"])], **run)
        stdout, stderr = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        assert done.returncode == 0 and not stderr
        return json.loads(stdout)["hookSpecificOutput"] if stdout else None

    inside = {"file_path": str(project / "a.txt")}
    assert guard(inside) is None  # no transcript yet: what it cannot read allows the call
    transcript.write_text(delta("addedNames"), encoding="utf-8")
    refused = guard(inside)
    assert refused["permissionDecision"] == "deny"
    assert "mcp__batch-ops__batch_read" in refused["permissionDecisionReason"]
    refusal_reason = refused["permissionDecisionReason"]
    assert "ToolSearch" not in refusal_reason  # tools that loaded upfront need no load step
    assert guard({"command": "git status"}, tool="Bash")["permissionDecision"] == "deny"
    assert guard(inside, agent_id="sub") is None  # subagents keep native tools
    assert guard({"file_path": str(tmp_path / "outside.txt")}) is None
    assert guard({"file_path": str(project / "shot.PNG")}) is None  # media keeps the native reader
    assert guard({"command": "git status", "run_in_background": True}, tool="Bash") is None
    assert guard({"command": "git status", "description": "watch", "timeout_ms": 30000}, tool="Monitor") is None
    moved = tmp_path / "moved" / "batch_ops_guard.py"  # a removed guard must not refuse every tool
    assert guard(inside, guard_path=moved) is None
    assert guard({"command": "git status"}, tool="Bash", codex=True, guard_path=moved) is None

    def agent(tool_input, **extra):  # a batch-ops-restricted subagent's own hook
        return guard(tool_input, entry=agent_hook, agent_id="sub", agent_type="ffh-evidence", **extra)

    denied = agent(inside)
    assert denied["permissionDecision"] == "deny" and "mcp__batch-ops__batch_read" in denied["permissionDecisionReason"]
    outside_denied = agent({"file_path": str(tmp_path / "outside.txt")})
    assert outside_denied["permissionDecision"] == "deny"
    assert "mcp__batch-ops__batch_read" in outside_denied["permissionDecisionReason"]
    assert "allow_outside" not in outside_denied["permissionDecisionReason"]
    assert agent({"file_path": str(project / "shot.PNG")}) is None  # only the native-only types keep the native reader
    assert agent(inside, guard_path=moved) is None
    with transcript.open("a", encoding="utf-8") as stream:
        stream.write(delta("removedNames"))
    assert guard(inside) is None  # a disconnect lifts the guard
    assert agent(inside)["permissionDecision"] == "deny"  # but not a restricted agent's
    assert agent(inside, transcript_path=str(tmp_path / "missing.jsonl"))["permissionDecision"] == "deny"

    def mutant(name, old):  # the guard with one rule removed, to prove each assertion below discriminates
        text = GUARD.read_text(encoding="utf-8")
        assert text.count(old) == 1
        path = tmp_path / "mutants" / name / "batch_ops_guard.py"
        path.parent.mkdir(parents=True)
        path.write_text(text.replace(old, ""), encoding="utf-8")
        shutil.copy(GUARD.parent / "native-only.json", path.parent)
        return path

    with transcript.open("a", encoding="utf-8") as stream:
        stream.write(delta("readdedNames"))  # a reconnect after the disconnect restores the guard
    assert guard(inside)["permissionDecision"] == "deny"
    own_list = tmp_path / "own_list"  # a copy beside a list without .png: the guard reads its list, never keeps its own
    own_list.mkdir()
    shutil.copy(GUARD, own_list / "batch_ops_guard.py")
    listed = json.loads((GUARD.parent / "native-only.json").read_text(encoding="utf-8"))["extensions"]
    (own_list / "native-only.json").write_text(
        json.dumps({"extensions": [ext for ext in listed if ext != ".png"]}), encoding="utf-8")
    shot = {"file_path": str(project / "shot.PNG")}
    assert agent(shot, guard_path=own_list / "batch_ops_guard.py")["permissionDecision"] == "deny"
    assert guard(shot, guard_path=own_list / "batch_ops_guard.py")["permissionDecision"] == "deny"
    readded = mutant("readded", '+ (delta.get("readdedNames") or [])')
    assert guard(inside, guard_path=readded) is None
    deferred_only = {"type": "deferred_tools_delta", "addedNames": [
        "mcp__batch-ops__batch_edit", "mcp__batch-ops__batch_read", "mcp__batch-ops__batch_run"]}
    transcript.write_text(json.dumps({"type": "attachment", "attachment": deferred_only}) + "\n", encoding="utf-8")
    refused = guard(inside)
    assert refused["permissionDecision"] == "deny"  # a deferred-only announcement connects it
    assert "ToolSearch" in refused["permissionDecisionReason"]  # and deferred tools still need loading
    deferred = mutant("deferred", ', "deferred_tools_delta": "mcp__batch-ops__batch_read"')
    assert guard(inside, guard_path=deferred) is None

    def deferred_delta(**changes):
        return json.dumps({"type": "attachment", "attachment": {"type": "deferred_tools_delta", **changes}}) + "\n"

    names = deferred_only["addedNames"]
    for later in (delta("addedNames"),  # connected instructions do not mean the tools loaded upfront
                  deferred_delta(removedNames=names) + deferred_delta(readdedNames=names)):  # deferred again on readd
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write(later)
        refused = guard(inside)
        assert refused["permissionDecision"] == "deny" and "ToolSearch" in refused["permissionDecisionReason"]
    for later in (deferred_delta(removedNames=names) + delta("addedNames"),  # reconnected with no new deferral
                  deferred_delta(addedNames=names, surfacedNames=names)):  # connected late, loaded upfront
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write(later)
        refused = guard(inside)
        assert refused["permissionDecision"] == "deny" and "ToolSearch" not in refused["permissionDecisionReason"]
    # Codex hooks see no connections, so its guard refuses the shell regardless, but not patches elsewhere.
    assert guard({"command": "git status"}, tool="Bash", codex=True)["permissionDecision"] == "deny"
    elsewhere = f"*** Begin Patch\n*** Add File: {tmp_path / 'x.txt'}\n+x\n*** End Patch"
    assert guard({"command": elsewhere}, tool="apply_patch", codex=True) is None
    moving = (f"*** Begin Patch\n*** Update File: {tmp_path / 'x.txt'}\n*** Move to: {project / 'moved.txt'}\n"
              "@@\n-x\n+y\n*** End Patch")
    assert guard({"command": moving}, tool="apply_patch", codex=True)["permissionDecision"] == "deny"
    move = mutant("move", ', "*** Move to: "')
    assert guard({"command": moving}, tool="apply_patch", codex=True, guard_path=move) is None

    # The OpenCode plugin copies the list, so it must agree with the file extension by extension.
    node = shutil.which("node")
    assert node, "Node.js is required to test Provision's OpenCode guard"
    plugin = GUARD.parent / "batch_ops_guard_opencode.js"
    oc = tmp_path / "opencode"
    oc.mkdir()
    shutil.copy(plugin, oc / "guard.mjs")
    (oc / "driver.mjs").write_text("""import guard from "./guard.mjs"
let hook
await guard.setup({
  tool: { hook: async (name, fn) => { if (name === "execute.before") hook = fn } },
  location: { project: { directory: process.argv[2] }, directory: process.argv[2] },
  mcp: { list: async () => ({ data: [{ name: "batch-ops", status: { status: "connected" } }] }) },
  agent: { get: async ({ agentID }) => ({ data: { mode: agentID === "sub" ? "subagent" : "primary" } }) },
})
const refused = []
for (const one of JSON.parse(process.argv[3])) {
  try {
    await hook({ tool: "read", agent: one.agent, input: { path: one.path } })
    refused.push(false)
  } catch {
    refused.push(true)
  }
}
console.log(JSON.stringify(refused))
""", encoding="utf-8")
    cases = [("build", f"x{ext}", False) for ext in listed] + [("build", f"x{ext.upper()}", False) for ext in listed]
    cases += [("build", "a.txt", True), ("build", "x.svg", True), ("sub", "a.txt", False)]
    done = subprocess.run(
        [node, str(oc / "driver.mjs"), str(project),
         json.dumps([{"agent": agent_id, "path": str(project / name)} for agent_id, name, _ in cases])],
        capture_output=True, text=True, encoding="utf-8", cwd=oc, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [refused for _, _, refused in cases]
    copied = re.search(r"new Set\((\[[^\]]*\])\)", plugin.read_text(encoding="utf-8"))
    assert copied and json.loads(copied.group(1)) == listed  # rejects a copy with an extra extension
