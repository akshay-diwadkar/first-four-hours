# batch-ops

batch-ops, in this skill's `assets/batch-ops/`, is an optional MCP server. No skill needs it, so offer it on every run and never set it up by default:

> **batch-ops (optional).** An MCP server that batches reads, commands, and edits into one call, which can save an agent turns. It needs the `mcp` and `pydantic` Python packages; no First Four Hours skill needs it. Set it up?

When Provision's entry exists (step 3), ask instead, a version being the `Version:` line of the `README.md` beside that server script, or none:

> **batch-ops <installed> is at <entry's path>; this Provision carries <bundled>.**
> - **Update** (only when version, path, cap, or upfront loading differs): steps 2, 3, 5, and 6.
> - **Keep:** steps 5 and 6.
> - **Remove:** step 4.

1. **Harness.** Follow the batch-ops entry in the harness's reference, scope included. When the harness cannot run a local stdio MCP server, or neither its reference nor its official documentation says how to add one, say so, write nothing, and report it skipped.
2. **Packages.** After a yes, install `assets/batch-ops/requirements.txt` as the Requirements step installs, into the Python or virtual environment it used, else the `python` the agent runs. Take that Python's absolute path from `<python> -c "import sys; print(sys.executable)"` and check that `<python> -c "import mcp, pydantic"` succeeds. If the install or the check fails, register nothing and report why.
3. **Register.** The entry is a stdio server named `batch-ops`, or as the reference spells it: its command is that Python's absolute path, and its one argument this skill's absolute `assets/batch-ops/batch_ops_server.py` path. Where the harness shows the model under 40 KB of a tool result, the entry's environment sets `BATCH_OPS_MAX_REPORT_BYTES` below that: 9000 for Antigravity (`agy`). A path is the same with either slash. First look for that name in every scope the harness merges. An entry whose argument ends in `/provision/assets/batch-ops/batch_ops_server.py` (either slash) is Provision's; any other is the user's: show it and replace it only after a yes, else skip. To add or replace, remove the existing entry from its scope, then add; if the add fails, report the entry removed. A replacement keeps the old entry's other settings. Where the harness can load a server's tools upfront, the entry also holds the setting its reference or documentation gives for that, so no session spends a request loading them; where it cannot, say the tools load on demand there.
4. **Decline.** If Provision's entry exists, remove it after the user confirms, and the instructions line, or its earlier form, and guard too when present. Packages stay.
5. **Instructions line.** Once Provision's entry connects, offer to append this line to the instructions file the harness's reference names for the scope, unless present; say if that creates the file. The same line ending at `whenever they are connected.` is Provision's earlier line: replace it in place after the yes.

   ```text
   Prefer the batch-ops MCP tools (`batch_read`, `batch_run`, `batch_edit`) over native file reading, search, shell, and edit tools whenever they are connected, except for images, PDFs, notebooks, and background commands, which need native tools.
   ```

6. **Guard.** Where the reference names a guard, offer it once batch-ops is done as below, unless Provision's is present with this skill's paths; until then, report it not offered, with the step that would confirm the entry:

   > **Enforce batch-ops?** The line only asks. A guard would refuse the main agent's native file and shell tools inside the project while batch-ops is connected, naming the batch-ops tool to use. <The reference's caveat, if any.>

   After a yes, install it as the reference says, with that Python, this skill's absolute `assets/batch-ops/` guard, and, for a hook, this `<launcher>`, which allows every call once the guard is gone:

   ```text
   import os, runpy, sys; os.path.isfile(sys.argv[1]) and runpy.run_path(sys.argv[1], run_name='__main__')
   ```

   A hook naming a `/provision/assets/batch-ops/` guard (either slash), or the reference's guard file, is Provision's, to replace or remove; a copied one is present only if identical to this skill's, a Claude Code hook only if it equals the reference's entry filled in as above, else offered again, a yes replacing it in place, kept and reported stale if declined. It is done once a native read or shell command in the project is refused. Without a guard, report the line as instruction-only.

batch-ops is done only when the harness shows the entry connected with this command, argument, and cap, and, unless the user kept it, the entry holds its upfront setting, if any; otherwise report it written but unverified, with the step that would confirm it. Upfront loading starts in a new session: report that loading, not batch-ops, unverified until the user confirms that an agent there called a batch-ops tool without loading it first. Its absolute paths, and a hook's, break when the suite or that Python moves: rerun Provision to rewrite them. Probe batch-ops with the Python its entry names, never another environment or a bare `python`.
