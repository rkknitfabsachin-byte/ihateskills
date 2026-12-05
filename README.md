# SkillFinder

You have hundreds of agent skills installed. You use the same five.

SkillFinder indexes installed `SKILL.md` files across common agent skill folders and answers one question at
the moment it matters: **which of my installed skills fits what I am about to do?**
It runs as an MCP server, so Claude Code, Codex, Cursor, Windsurf, VS Code,
OpenCode, Antigravity and anything else that speaks MCP can all use it.

Pure Python standard library. No dependencies, no account, no telemetry.

---

## Install it for daily use

Install SkillFinder once, then register it in the current project. Python 3.9+
and Git are required; the app itself has no third-party runtime dependencies.

```bash
python -m pip install --user git+https://github.com/rkknitfabsachin-byte/ihateskills.git
python -m sf install all --project .
```

Restart or reload the IDE so it reads the MCP configuration, then approve the
new local server if the IDE asks. The installer creates only managed SkillFinder
entries and keeps unrelated server settings. It also adds concise native rules
for Codex/Antigravity, Claude Code, Cursor, Copilot, and Cline. To wire one IDE
only, use `python -m sf install codex --project .` (or another target from the
table below). `python -m sf` works even when the optional `skillfind` command is
not on your PATH.

The first `find_skill` call builds the index automatically. Later searches
notice added, edited, or deleted skill files and refresh that workspace's index.
No separate `index` command is needed for normal use.

## One command for choosing skills: I HATE SKILLS

The portable `skills/ihateskills` skill is the simple front door: invoke
`/ihateskills` with your task, and it searches the skills already available to
that IDE, recommends the best fit, explains why, and asks
before applying it. It uses SkillFinder's MCP search when available and falls
back to local skill files when it is not. It does not install or download skills.

Install it into supported agents from this repository with the Skills CLI:

```bash
npx skills add https://github.com/rkknitfabsachin-byte/ihateskills --skill ihateskills
```

Then restart/reload the IDE if needed and try:

```text
/ihateskills Add password reset to this app and cover it with tests.
```

The canonical command is lowercase because skill names use the portable Agent
Skills format. Slash-command spelling and menus depend on the IDE. If that IDE
does not expose skills as slash commands, ask its model to “use the ihateskills
skill for this task”; compatible agents can also invoke the skill automatically.
The skill works without a separate AI key. To improve search quality, optionally
install and configure the SkillFinder MCP server as described above.

For safety and clarity, it shows one recommendation and asks “Use this skill?
Yes or no.” before loading/applying the selected skill. It asks optional style
questions only when style affects the task, and saves a preference only when
the user explicitly asks it to remember one.

**The AI model stays inside your IDE.** SkillFinder searches locally and gives
the IDE model a shortlist to judge; it never needs a provider key for normal use.
External reranking is an explicit opt-in with `--rerank`, the MCP `rerank: true`
argument, or `SKILLFINDER_RERANK=on` for CLI searches.

Check setup with:

```bash
python -m sf doctor
python -m sf find "add a login flow with tests"
```

The IDE should expose a `skillfinder` MCP server and its `find_skill` tool. If
it does not, confirm the workspace is trusted, reload the IDE, and inspect the
configuration file listed for that IDE below.

---

## Quick start

```bash
python skillfind.py index                     # scan skill folders, build the index
python skillfind.py find "merge two pdf files"
python skillfind.py doctor                    # what got indexed, which provider is active
```

Optional, for a `skillfind` command on your PATH:

```bash
python -m pip install -e .          # add --user if the global site-packages is read-only
```

pip installs the script into `Scripts`, which on Windows is usually
`%APPDATA%\Python\Python3xx\Scripts` and may not be on PATH yet. The MCP config
never depends on it: `install` always writes an absolute
`python ... skillfind.py mcp` command, so the tool works with no install at all.

```
2 match(es)  [local]

1. pdf
   Read, create, and transform PDF files. Covers pulling text and tables out of
   PDFs, generating new PDFs, merging and splitting documents...
   -> matches: pdf, files
   C:\Users\you\.agents\skills\pdf\SKILL.md
```

## Wire it into your IDE

```bash
python skillfind.py install all --project .
```

To connect just Antigravity to the current workspace:

```bash
python skillfind.py install antigravity --project .
```

That writes the MCP config each IDE expects and adds a short rule block to
`AGENTS.md` / `CLAUDE.md`. The rule matters more than the config: an MCP server
the model never calls is dead weight.

| IDE | File written | Config shape |
| --- | --- | --- |
| Claude Code | `.mcp.json` | `mcpServers.<name>` |
| Cursor | `.cursor/mcp.json` | `mcpServers.<name>` |
| VS Code / Copilot | `.vscode/mcp.json` | `servers.<name>` with `type: stdio` |
| OpenCode | `opencode.json` | `mcp.<name>` with a command array |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `mcpServers.<name>` |
| Antigravity (workspace) | `.agents/mcp_config.json` | `mcpServers.<name>` |
| Gemini CLI (global) | `~/.gemini/config/mcp_config.json` | `mcpServers.<name>` |
| Codex | `.codex/config.toml` | `[mcp_servers.<name>]` |
| Zed | `.zed/settings.json` | `context_servers.<name>` |
| JetBrains AI Assistant | Manual import/add | `mcpServers.<name>` |
| Visual Studio | `.mcp.json` or `.vs/mcp.json` | portable `mcpServers` JSON |

`skillfind install print` shows the raw snippets without touching anything.
Use `skillfind install print --project .` for a workspace-specific portable
JSON/TOML snippet when your IDE has a custom MCP config location or format.
For JetBrains AI Assistant, paste the JSON snippet in its MCP settings and set
the server level to the current project. VS Code and Visual Studio can read the
portable `.mcp.json` format as well.
Claude Code asks you to approve a project MCP server the first time you start it;
run `claude` interactively once to accept.
Codex loads project-level configuration only for trusted workspaces.
The Codex installer safely merges an existing TOML file on Python 3.11+; on
Python 3.9/3.10 it leaves an existing file untouched and prints a manual snippet.

## What the agent gets

Five MCP tools:

| Tool | Purpose |
| --- | --- |
| `find_skill` | prompt → top skills, each with path and a one-line reason |
| `get_skill` | read one skill's full text |
| `record_feedback` | was this suggestion useful? |
| `skill_stats` | which skills get suggested and used |
| `reindex_skills` | rebuild the index after installing skills |

Plus an MCP prompt, `find-skill`, which Claude Code surfaces as a slash command
(`/mcp__skillfinder__find-skill`) — a manual summon when the model forgets.

## How ranking works

1. **Local, by default.** SQLite FTS5 with BM25-style weights over the skill
   name, description, tags and body. Fast, offline, free, deterministic, and
   requires no separate AI key.
2. **Your IDE model makes the choice.** SkillFinder returns up to 12 compact
   candidates; the model already running in your IDE decides which fits, then
   reads that skill with `get_skill`.
3. **Optional external rerank.** `--rerank` or the MCP `rerank: true` option can
   use a separately configured provider when you explicitly want it.

Near-duplicate skills (same description, different folder) are collapsed so they
do not consume multiple candidate slots.

Two heuristics keep the raw BM25 list honest:

- **Evidence beats coincidence.** A match in the skill's name, description or
  tags is shown as `matches: ...`. A word that merely occurs somewhere in a
  20,000-character body is shown as `content mentions: ...`, and those results
  are only used to fill slots after the real matches run out.
- **Thin descriptions are enriched.** Some skills ship a frontmatter
  description that says nothing ("Unless otherwise stated by the user or
  existing template"). When a description is boilerplate or shorter than 60
  characters, the first real paragraph of the body is appended to it, so the
  skill can be found by what it actually does instead of its template filler.

## Bring your own AI

Reranking is optional. Any OpenAI-compatible endpoint works, and there are
three ways to connect one.

**1. Reuse a key OpenBot already saved.** OpenBot keeps agent API keys as
separate files under `%APPDATA%\OpenBot\agent-api-keys\.vault\`. SkillFinder
points at those files and reads them at request time, so the key is never
copied into a config file:

```bash
skillfind providers import-openbot
```

**2. Guided setup** - pick a provider, paste a key (input is hidden, nothing
goes into shell history), and the connection is tested before it is saved:

```bash
skillfind providers setup
```

**3. Local model endpoint, with no provider key:**

```bash
skillfind providers add local --base-url http://localhost:11434/v1 --model llama3.1
```

Then check it and use it:

```bash
skillfind providers list     # what resolved, from where, and which one is active
skillfind providers test     # a real completion per provider, with latency
skillfind find "your task" --rerank   # optional external provider rerank
```

Keys given to SkillFinder live in separate files under the per-user data folder
(`%APPDATA%\SkillFinder\keys\` on Windows, `~/.skillfinder/keys/` on macOS/Linux);
`providers.json` stores a `key_file` path, not
the secret. On POSIX, the key files are set to owner-only permissions. On
Windows, they rely on the current user's AppData access controls and are not
encrypted by SkillFinder. Or export a key and skip the config file entirely:

`GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `OPENROUTER_API_KEY`,
`DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`,
`TOGETHER_API_KEY`.

Known providers get a default endpoint and model, so an environment key is all
you need. Check configured providers with `skillfind providers list`, test them
with `skillfind providers test`, and opt in per CLI search with `--rerank`.

Override the default model or endpoint without editing anything:

```bash
export GEMINI_MODEL=gemini-3.5-flash        # or GEMINI_BASE_URL=...
```

Google's Gemini models change names often. If a model retires you will see
`HTTP 404 - the base URL or model name is wrong`, and `GEMINI_MODEL` is the
fix. `providers test` always reports the exact model it used.

Resolution order is: environment variables, then SkillFinder's
`providers.json`, then OpenBot's own connected providers, then OpenBot key
files. If several resolve, the first one is used and the rest are fallbacks -
a provider that is out of credit or answers with nothing is skipped, and the
next one takes over. `find` says which one actually answered:

```bash
skillfind find "make a pdf from markdown" -n 3 --rerank
# 3 match(es)  [rerank:gemini:gemini-3.5-flash-lite]
```

**OpenBot's own connections are reused directly.** Its provider keys are kept
as Electron `safeStorage` blobs (a DPAPI-protected master key plus AES-GCM).
SkillFinder unwraps them in memory through `sf/oskeys.py`, using only
`crypt32`/`bcrypt` from Windows - the plaintext key never touches the disk,
`providers.json`, or a log:

```bash
skillfind providers list
# * gemini      key set via env
#   openrouter  key set via openbot
#   deepseek    key set via openbot
```

On a non-Windows machine, or when OpenBot was set up under a different Windows
user, the blobs cannot be unlocked - `providers list` reports them as locked
and suggests `providers setup` instead of failing silently.

Reasoning models spend tokens thinking before they answer, so the connectivity
check allows a few hundred tokens rather than five. Some free OpenRouter models
are rate limited or return only reasoning; the fallback chain handles that by
moving to the next provider, and `find` names the one that answered.

## Configuration

| Variable | Effect |
| --- | --- |
| `SKILLFINDER_HOME` | where the database and provider config live |
| `SKILLFINDER_PROJECT_ROOT` | workspace root used for project-local skills and its isolated database |
| `SKILLFINDER_ROOTS` | replacement list of skill folders to scan (`;` on Windows, `:` elsewhere) |
| `SKILLFINDER_RERANK` | `on` explicitly enables external reranking for CLI searches; default is off |
| `SKILLFINDER_PROVIDER` | force one provider by name |
| `SKILLFINDER_API_KEY` | key for an env-only provider |

Default project roots: `.agents/skills`, legacy `.agent/skills`, `skills/`,
`.claude/skills`, `.codex/skills`, and `.gemini/config/skills`. Machine-wide roots
such as `~/.agents/skills` and `~/.claude/skills` are also searched.
Each configured skill root is scanned recursively up to eight directory levels;
hidden folders and common generated trees such as `.git`, `node_modules`, and
virtual environments are skipped.

## Commands

```
skillfind index                     rebuild the index
skillfind find "..."  [-n 12] [--rerank] [--json]
skillfind get <name>                print a skill in full
skillfind install [target] [--project DIR]
skillfind providers {list,add,rm,test,setup,import-openbot}
skillfind stats [--days 30]
skillfind doctor
skillfind selftest                  run the end-to-end MCP test
skillfind mcp                       run the MCP server on stdio
```

## Tests

```bash
python -m sf selftest
python -m unittest discover -s tests -p "test_*.py"
python tests/smoke_mcp.py            # real JSON-RPC against the real server
python tests/mock_llm.py             # then point a provider at :8765 to test rerank
```

## What this is not

- Not a skill marketplace or directory. Discovery is already solved elsewhere.
- Not an auto-installer. Skills run with your privileges; fetching them
  automatically is a supply-chain problem, not a convenience feature.
- Not a background hook. v1 is agent-called. The `find-skill` prompt and the
  `AGENTS.md` rule are the guardrails against the model forgetting.

Usage feedback is stored in the local workspace database: which skills were
suggested and whether they helped. It is not sent anywhere by the default local
search path.

## Known limits

- **One index per workspace.** Each project gets its own local database, while
  machine-wide skill folders are included in each workspace's search. Project
  skills in `.agents/skills`, `.agent/skills`, `.claude/skills`, `.codex/skills`,
  `.gemini/config/skills`, or `skills/` stay isolated from other projects.
- **Candidate recall.** Local retrieval is lexical, so it can miss a skill when the
  prompt uses very different wording. The IDE model chooses among the candidates it
  receives; improving local semantic retrieval is a follow-up milestone.
- **Rerank cost.** The optional rerank sends your prompt plus up to 30 skill
  descriptions (name + ~260 chars each) to your provider. Nothing else leaves the
  machine, and only when a key is configured.
- **Approval and trust.** Some IDEs require a one-time approval for project MCP
  servers; Codex loads project configuration only in trusted workspaces. This is
  controlled by the IDE.

## Compatibility and checks

SkillFinder speaks the standard MCP stdio transport. The built-in installers
write native configuration for the IDEs listed above; other MCP-capable IDEs
can use the JSON or TOML snippets from `skillfind install print`. An IDE that
does not support MCP can still use `skillfind find` and `skillfind get` from its
terminal, or follow a project rule that asks its model to use those commands.

The automated suite checks MCP request/response behavior, workspace isolation,
automatic index refresh, and installer merging/idempotence. It is configured to
run on Windows, macOS, and Linux in GitHub Actions. IDE-specific approval and UI
steps remain controlled by each IDE.

