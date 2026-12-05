# SkillFinder

You have hundreds of agent skills installed. You use the same five.

SkillFinder indexes every `SKILL.md` on your machine and answers one question at
the moment it matters: **which of my installed skills fits what I am about to do?**
It runs as an MCP server, so Claude Code, Codex, Cursor, Windsurf, VS Code,
OpenCode, Antigravity and anything else that speaks MCP can all use it.

Pure Python standard library. No dependencies, no account, no telemetry.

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
| Gemini CLI / Antigravity | `~/.gemini/settings.json` | `mcpServers.<name>` |
| Codex | `~/.codex/config.toml` — printed, not written | `[mcp_servers.<name>]` |

`skillfind install print` shows the raw snippets without touching anything.
Claude Code asks you to approve a project MCP server the first time you start it;
run `claude` interactively once to accept.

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

1. **Local, always.** SQLite FTS5 with BM25-style weights over the skill name,
   description, tags and body. Fast, offline, free, deterministic.
2. **Optional AI rerank.** If you configure a model, it sees your prompt plus the
   top 30 candidates and picks the ones that genuinely fit, writing the reason.
3. **Honest fallback.** If the model is unreachable, results are still returned
   and the output says `local (rerank unavailable)` rather than pretending.

Near-duplicate skills (same description, different folder) are collapsed so they
do not eat two of your three result slots.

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

**3. One line, if you already know the provider:**

```bash
skillfind providers add deepseek sk-...                      # known default URL
skillfind providers add openrouter sk-or-v1-...
skillfind providers add local --base-url http://localhost:11434/v1 --model llama3.1
```

Then check it and use it:

```bash
skillfind providers list     # what resolved, from where, and which one is active
skillfind providers test     # a real completion per provider, with latency
skillfind find "your task"   # rerank now shows the model's reason
```

Keys given to SkillFinder live in their own owner-only files under
`%APPDATA%\SkillFinder\keys\`; `providers.json` stores a `key_file` path, never
the secret. Or export a key and skip the config file entirely - SkillFinder
picks these up automatically:

`GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `OPENROUTER_API_KEY`,
`DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`,
`TOGETHER_API_KEY`.

Known providers get a default endpoint and model, so an environment key is all
you need. On this machine a working Gemini key was already present:

```bash
skillfind providers list     # gemini ... key set via env
skillfind providers test     # OK gemini (gemini-3.5-flash-lite)
skillfind find "make a pdf from markdown"
# 3 match(es)  [rerank:gemini:gemini-3.5-flash-lite]
```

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
skillfind find "make a pdf from markdown"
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
| `SKILLFINDER_ROOTS` | `;`-separated extra folders to scan |
| `SKILLFINDER_RERANK` | `on` / `off` |
| `SKILLFINDER_PROVIDER` | force one provider by name |
| `SKILLFINDER_API_KEY` | key for an env-only provider |

Default roots: `.agents/skills`, `.gemini/config/skills`, `.grok/bundled/skills`,
plus `.claude/skills` and `.codex/skills` when present.

## Commands

```
skillfind index                     rebuild the index
skillfind find "..."  [-n 3] [--no-rerank] [--json]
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
python tests/smoke_mcp.py            # real JSON-RPC against the real server
python tests/mock_llm.py             # then point a provider at :8765 to test rerank
```

## What this is not

- Not a skill marketplace or directory. Discovery is already solved elsewhere.
- Not an auto-installer. Skills run with your privileges; fetching them
  automatically is a supply-chain problem, not a convenience feature.
- Not a background hook. v1 is agent-called. The `find-skill` prompt and the
  `AGENTS.md` rule are the guardrails against the model forgetting.

The long-term interest is the usage log: which skill was suggested for which kind
of request, and did it help. That data is the thing nobody else has.

## Known limits

- **One index per machine.** The database is global. If you keep skills inside a
  project (`./skills`, `./.claude/skills`), run `skillfind index` from that project
  to include them; indexing from a different folder replaces them.
- **Literal matching.** Local mode matches words. It does not know that "stitch two
  documents" means "merge PDFs". Configure a provider if you want that.
- **Rerank cost.** The optional rerank sends your prompt plus up to 30 skill
  descriptions (name + ~260 chars each) to your provider. Nothing else leaves the
  machine, and only when a key is configured.
- **Approval step.** Claude Code and Cursor require you to approve a newly added
  MCP server once, interactively. `claude mcp list` shows `Pending approval` until
  you do.

## Verified working

OpenCode, from an unrelated project folder with only `opencode.json` and the rule
block installed:

```
> use skillfinder find_skill for "merge two pdf files"
⚙ tools.skillfinder.find_skill({prompt: "merge two pdf files", limit: 3})
The top skill is pdf ... at C:\Users\Admin\.grok\bundled\skills\pdf\SKILL.md
```

`tests/smoke_mcp.py` covers the protocol surface end to end (14 checks).

