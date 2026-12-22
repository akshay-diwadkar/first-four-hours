# batch-ops

batch-ops is an optional MCP server that ships inside [`/provision`](../skills/provision.md). It gives your agent three tools, `batch_read`, `batch_run`, and `batch_edit`, that each do in one call what would otherwise take the agent several tool calls: read many files, run several commands, or apply several edits with optional rollback. Fewer calls can save an agent turns. No First Four Hours skill needs it.

## What each tool does

| Tool | Does in one call | Instead of |
| :--- | :--- | :--- |
| `batch_read` | Reads files, line ranges, outlines, blocks, greps, globs, and git history (`git:diff`, `git:changed`, `git:log`, `git:cochange`). `mode="survey"` maps the repository: its folders, recent commits, hot spots, files usually changed together, and the build and test commands its CI, Makefile, or `package.json` declare. Specs passed with `mode="survey"` are read in the same report, and `focus` paths add their recent commits, the files usually committed with them, and their related tests. | Separate read, search, glob, and git calls. |
| `batch_run` | Runs several commands concurrently, each with its own timeout, and reports failures first. Slices such as `fails`, `tail:30`, or `grep:RE` keep only the output lines you need. | One shell call per command. |
| `batch_edit` | Applies edits, new files, deletes, and renames together, then optionally runs a `verify` command. If verification fails, it keeps the changes and reports the failure; `rollback_on_failure=true` restores every file instead. `dry_run=true` shows the diffs without writing. | Separate edit and write calls, then a test run, then manual undo. |

The full argument syntax is in each tool's description, which your harness shows the agent; you do not need to learn it.

A read of a whole file, or of more than 60 lines, numbers its first line and then every tenth line, which costs less. Greps, outlines, blocks, and shorter ranges number every line, so the agent reads a short range when it needs exact numbers.

`blueprint.md@cites` reads what a document names: each file or line range in its links, code spans, or text, written like `src/app.txt`, `src/app.txt:10-20`, or `src/app.txt#L10-L20`. A path counts from the working directory, from the document's own folder, or as the end of one listed file's path. The report lists each citation that no longer resolves, such as a missing file or lines past a file's end, and `next:` lists what did not fit, citations after the first 32 included. URLs, globs, and folders are not read. In plain text, a number after a comma or a dash and a space may be a count, such as 75 in src/app.txt:40, 75 ms, so it is read as a line when the file has it and never listed. Inside a code span, a link, or quotes that hold only the citation, it is checked like any other line.

A label on a command, or on a grep or glob read, keeps its full result (a grep's within its max_matches) for about an hour under that name, such as `artifact:tests`, so a later call can read it again without rerunning it, filtered with slices such as `json:`, `sort`, `uniq`, `countby:`, or `cut:`. An `each` read, such as `{"each": "hits", "read": "@outline"}`, reads every file an earlier labelled glob, grep, `git:changed`, or `git:cochange` read in the same call found, with a file read's suffix forms. Its default limit is 8, and a call reads at most 32 such files; the report counts the files it skips, and lists in `next:` those it has no room for.

In an edit, the `replace` text, and the `content` of a new file given in the list form, may be a list of parts: plain text, lines of a file (`{"path", "range", "since"}`), or lines of a kept result (`{"artifact": "NAME:N-M"}`), joined in order, so moving code between files does not mean retyping it. The server copies the lines as the call begins, before it writes anything, and they match the bytes the agent read, apart from taking the line endings of the file they land in. A file that has changed since it was read, or one the same call creates, renames, or deletes, rejects the whole call with nothing written. A part naming an alias copies that alias's latest result; the stored name shown on a read's alias line stays fixed. The `{path: content}` form of `new_files` takes text only. The report names each source instead of repeating the copied lines, though failures, dry runs, and the `hunks` and `full` diff modes still show them in diffs.

## Safeguards

- **Scope.** Reads and edits, files a document cites included, stay inside the working directory (`cwd`) unless the call sets `allow_outside=true`. A call may leave `cwd` out; the tools' descriptions name the folder it then uses, and its report shows it. On Claude Code that is the project root; elsewhere it is the folder the harness started the server in.
- **Stale edits.** A read prints each file's `sha`. An edit that passes that `sha` as `since` is refused if the file changed after the read.
- **Rollback.** Opt-in: a `batch_edit` whose `verify` command fails keeps its changes and reports the failure, and restores every file it touched only when the call sets `rollback_on_failure=true`.
- **Report size.** Each report is capped at about 10,000 tokens. A whole-file read over 8 KB of a file with an outline returns the outline first, with the blocks to read next. Cut command output is kept as an artifact the agent can read back in ranges with `batch_read`.
- **Timeouts.** A `batch_run` timeout kills the command's process tree and keeps its partial output.

## Set it up

Run `/provision` and answer yes when it offers batch-ops. After your yes, it:

1. installs the `mcp` and `pydantic` packages ([`requirements.txt`](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/assets/batch-ops/requirements.txt)) with the agent's Python;
2. registers a local stdio server, set to load its tools upfront where your harness can, that runs that Python on the bundled `batch_ops_server.py`;
3. checks that your harness shows the server connected;
4. offers to add this line to your `CLAUDE.md` or `AGENTS.md`, so the agent prefers the batch-ops tools:

```text
Prefer the batch-ops MCP tools (`batch_read`, `batch_run`, `batch_edit`) over native file reading, search, shell, and edit tools whenever they are connected, except for images, PDFs, notebooks, and background commands, which need native tools.
```

Without that line, the agent may still call the tools, but nothing tells it to prefer them.

The line only asks. On Claude Code, `/provision` then offers a guard: a `PreToolUse` hook that, while batch-ops is connected, refuses the main agent's native reads, searches, shell commands, and edits inside the project and names the batch-ops tool to use. Subagents, files outside the project, images, PDFs, and notebooks, background commands, and shell commands in plan mode keep native tools. Claude Code tells hooks nothing about MCP connections, so the guard reads them from the session transcript, and when it cannot tell, it allows the call. On OpenCode the guard is a plugin that asks OpenCode whether batch-ops is connected, and it too lets images, PDFs, and notebooks through. On Codex it is a hook that sees neither connections nor subagents, so it refuses every agent's shell commands, and patches inside the project, for as long as it is installed: trust it in `/hooks`, and remove it if batch-ops stops working. Removing batch-ops through `/provision` removes the guard too.

[Provision](../skills/provision.md) describes the full flow, including update, keep, and remove on a rerun.

## Harness differences

| Harness | Server name | Registered for | Tool names the agent sees | Check it is connected |
| :--- | :--- | :--- | :--- | :--- |
| Claude Code | `batch-ops` | The suite's install scope, private to you | `mcp__batch-ops__batch_read`, and so on | `claude mcp list` shows it `Connected` |
| Codex | `batch_ops` | Your user account, so every project | As Codex lists them | `/mcp` lists it in a new session |
| OpenCode | `batch-ops` | Your user account, so every project | `batch-ops_batch_read`, and so on | `opencode mcp list` shows it `connected` |

On Codex, a tool call ends after `tool_timeout_sec`, 60 seconds by default. Raise that setting for longer `batch_run` calls.

Many harnesses load an MCP server's tools only on demand, which costs an agent a request before its first call. So batch-ops' entry asks for its tools upfront: `alwaysLoad` on Claude Code, `omit_tools_from` on Codex, `codemode` on OpenCode, and `eager` on Antigravity. From the next new session, every session then carries the tools' descriptions, under 6 KB in all. Where a harness has no such setting, `/provision` says the tools load on demand. On Claude Code, the guard names the load step only in a session that still loads them on demand.

## With First Four Hours subagents

When batch-ops is connected, `/provision` asks which `ffh-` subagents read, search, run commands, and edit only through batch-ops' tools, reading only images, PDFs, and notebooks natively, with all selected by default. Each selected subagent is told to start with the files cited by a Blueprint, ticket, or similar document its brief names. On Claude Code a hook in each such subagent's file refuses its other native reads, but Claude Code skips that hook in a project folder you have not trusted, and it allows every read once the suite or its Python moves. On OpenCode the subagent's permissions refuse them, and outside Windows a mixed-case extension such as shot.Png is refused too. On Codex only its instructions do. [First Four Hours subagents](agents.md) lists the subagents. Changing that choice, or adding or removing batch-ops, takes a `/provision` rerun.

## Keep it working

- The server entry holds absolute paths to the Python and the server script. After you move or update the suite or that Python, run `/provision` again to rewrite the entry.
- The batch-ops version is the `Version:` line in its [README](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/assets/batch-ops/README.md), kept equal to `/provision`'s version. On a rerun, `/provision` compares it with the installed copy and offers an update when they differ, or when the entry could load its tools upfront and does not.
- Each report's title names a `build` hash of the code actually running, such as `# batch_read (files) build f7d4ca4`.
- To remove batch-ops, run `/provision` and choose **Remove**, or ask it to uninstall. Installed packages stay.

## Sources

- [The batch-ops server's tools](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/assets/batch-ops/batch_ops/server.py)
- [Provision's batch-ops setup](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/batch-ops.md)
- Harness notes: [Claude Code](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/claude-code.md), [Codex](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/codex.md), [OpenCode](https://github.com/akshay-diwadkar/first-four-hours/blob/main/skills/workbench/provision/references/opencode.md)
