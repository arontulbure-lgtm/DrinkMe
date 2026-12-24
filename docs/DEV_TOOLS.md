# Developer tools for AI-assisted work (local only)

Three optional tools that cut what a coding assistant has to read. None is part of the app, the server or the release: their files are git-ignored or excluded by `scripts/release-export.mjs`, and everything is installed on D:.

| Tool | What it does | Installed in | Project config (in git) |
|---|---|---|---|
| RTK 1.2.1 (`rtk-oss`, Apache-2.0) | Shortens shell command output (git, gh, ls, grep, tsc, lint, `npm run …`) before the assistant reads it | `D:\Tools\rtk\rtk.exe`; data and config in `D:\Tools\rtk\data` and `D:\Tools\rtk\config` (junctions from `%LOCALAPPDATA%\rtk` and `%APPDATA%\rtk`) | none; the hook is in `.claude/settings.local.json` (git-ignored, per machine) |
| Graphify 0.9.118 (`graphifyy`) | Local code graph: who calls what, where it is defined (file:line), Markdown headings | venv `D:\AI\venvs\graphify`; pip cache `D:\AI\.pip-cache` | `.graphifyignore`, `npm run graph:update` (`scripts/graph-update.mjs`), output `graphify-out/` (git-ignored) |
| UI UX Pro Max 2.15.0 (Claude Code plugin, MIT) | Design reference skill: styles, palettes, font pairs, UX rules | `D:\Tools\claude-plugins\` (junctions from `%USERPROFILE%\.claude\plugins\marketplaces` and `\cache`) | `.claude/settings.json` (`extraKnownMarketplaces`, `enabledPlugins`) |

## RTK

**What the hook does.** Claude Code runs `D:/Tools/rtk/rtk.exe hook claude` before every **Bash** tool call (PreToolUse, matcher `Bash`; the PowerShell tool is not hooked). The hook reads the command and, when RTK has a filter for it, returns the same command prefixed with `rtk` (`git status` → `rtk git status`). It returns no permission decision of its own except `allow` when a project allow rule already matches (`git commit`, `git add`), so Claude Code's own permission check still runs. RTK then runs the real command, keeps the exit code, and prints a shorter version of the output. No network: telemetry is off by default (`rtk telemetry status`), and the `rtk-oss` edition has no LLM pipeline or proxy.

**Not rewritten:** `git push` (excluded in `D:\Tools\rtk\config\config.toml` so the project's `ask` rule for it keeps working), `npm test` (only `npm run test` is rewritten), `node --test`, `npm install`, `rm`, anything RTK has no filter for.

**Errors stay complete.** Checked on 2026-11-24 with a failing node:test file (assertion diff, thrown error with stack, stderr line) and with TypeScript and git errors: every failure line, the stack, the expected/actual values and the exit code were identical with and without RTK. RTK only dropped blank lines, TAP `...` lines and added a one-line summary.

**Full output when needed:** `rtk bypass <command>` runs unfiltered; `rtk recall <hash>` returns output a filter cut.

**Setup on another machine:**
1. Download `rtk-oss-x86_64-pc-windows-msvc.zip` from https://github.com/rtk-ai/rtk/releases, check it against `checksums.txt`, unzip to `D:\Tools\rtk`, add `D:\Tools\rtk` to the user PATH.
2. Before the first run, create the junctions `%LOCALAPPDATA%\rtk` → `D:\Tools\rtk\data` and `%APPDATA%\rtk` → `D:\Tools\rtk\config` (otherwise RTK writes to C:).
3. `rtk config --create`, then in `config.toml`: `[hooks] exclude_commands = ["^git push"]`, `suppress_hook_warning = true`, `[display] pro_hint = false`.
4. Add to `.claude/settings.local.json`:
   ```json
   "hooks": { "PreToolUse": [ { "matcher": "Bash", "hooks": [ { "type": "command", "command": "D:/Tools/rtk/rtk.exe hook claude" } ] } ] }
   ```
5. Restart Claude Code (the new PATH and the hook load at start). `rtk gain` shows the savings.

**Remove:** delete the `hooks` entry from `.claude/settings.local.json`; delete `D:\Tools\rtk` and the two junctions.

## Graphify

`npm run graph:update` rebuilds `graphify-out/` in about 10 s. It forces `GRAPHIFY_BACKEND=none`, so no LLM is ever called and nothing leaves the machine. Docs are indexed by their headings only, not summarised. `.graphifyignore` keeps out node_modules, logs, reports, `server/data`, backups, secrets, images and private notes. Graphify also skips files that look like secrets on its own.

How agents use it is in `CLAUDE.md` ("Code graph"). Main commands (`G=D:/AI/venvs/graphify/Scripts/graphify.exe`):
- `$G explain "validateImageBytes"`: definition file:line, callers, callees
- `$G query "<question>" --budget 1500`: relevant nodes with file:line
- `$G affected "<symbol>"`: what a change touches
- `$G section "<path>::<heading>"`: one Markdown section

Not installed: Graphify's own Claude Code hook and skill (`graphify install` / `graphify claude install`) and its git hooks. The CLAUDE.md instruction covers the same need without another hook.

**Setup on another machine:** `python -m venv D:\AI\venvs\graphify`, then `D:\AI\venvs\graphify\Scripts\python -m pip install graphifyy==0.9.118 "anyio>=4.14.2"`. `anyio` is needed by `query`/`explain` and is missing from the base package. Then run `npm run graph:update`. Another path can be set with `GRAPHIFY_BIN`.

## UI UX Pro Max

Installed with `claude plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill --scope project` and `claude plugin install ui-ux-pro-max@ui-ux-pro-max-skill --scope project`, the CLI form of `/plugin marketplace add` and `/plugin install`. It has 7 skills and no hooks, agents or MCP servers. It adds about 1,100 tokens to every session.

Use it only as a reference (website, store screenshots, UX consistency); the app is not restyled (`CLAUDE.md`). Its `design` and `design-system` scripts (logo, icon, background) call outside services (atlascloud, muapi, uberllm, Pexels) when given a key: do not use them.

## Plugins enabled (2026-12-24)

Project plugins in `.claude/settings.json` (`enabledPlugins`). This file is excluded from the release export (`scripts/release-export.mjs`).

| Plugin / tool | Role in this repo |
|---|---|
| ui-ux-pro-max | Reference only, for UX consistency. Its scripts that call outside services are never run |
| agent-skills, mattpocock-skills | Checklists for our agents: tdd, code-review, diagnosing-bugs, security-and-hardening, accessibility, code-simplification. On any conflict, our agents (`.claude/agents/`) and `CLAUDE.md` win |
| Karpathy guidelines | Always apply (simple, surgical changes) |
| Graphify | Code graph; refresh with `npm run graph:update` (section above) |
| RTK | Shorter command output (section above) |

GSD and GStack are not used in this repo; the Dev Team Lead pipeline in `CLAUDE.md` is the only workflow.

## Measured savings (2026-11-24)

One typical cycle, in what the assistant actually reads (tokens ≈ bytes / 4, the same estimate RTK uses):

| Step | Before | After | Saved |
|---|---|---|---|
| Server tests (`npm run test`, 1281 tests) | 311 KB raw, but the Bash tool shows only ~30,000 characters: ~7,500 | RTK: 299 KB (−4%), same cap: ~7,500 | 0 |
| Client check (`npm run check`) | ~4,470 | ~4,440 (RTK) | ~1% |
| `git status` + `git diff` + `git log -10` | ~2,890 | ~2,110 (RTK: −61%, −6%, −47%) | ~27% |
| Find and change image validation in `server/server.js` | grep + 300-line read: ~5,980 (full read of the file: ~83,100) | graph `explain` + `query` + 46-line read: ~2,080 | 65% (97% vs full read) |
| **Cycle total** | **~20,840** (~97,980 with a full read) | **~16,120** | **~23%** (~84%) |
| UI UX Pro Max plugin | – | +~1,070 per session, always | cost, not saving |

Where it helps: the code graph (big files) and git output. Where it does not: node:test output. RTK has no filter for its TAP format, and above the Bash output cap both versions get cut the same way.
