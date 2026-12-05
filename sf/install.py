"""Write MCP config for the IDEs on this machine.

Every IDE below speaks MCP; they differ only in where the config file lives and
what shape it wants. This module writes/merges those files and prints a snippet
for anything it cannot safely edit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import config

SERVER_KEY = "skillfinder"


def launch() -> dict:
    """The command an MCP client should run to start SkillFinder.

    Prefers the checkout's skillfind.py, which works with no install at all,
    and falls back to the installed package for pip/pipx/wheel installs.
    Never relies on `skillfind` being on PATH - an MCP client that cannot find
    the command just fails silently with an empty tool list.
    """
    script = Path(__file__).resolve().parent.parent / "skillfind.py"
    if script.is_file():
        return {"command": sys.executable, "args": [str(script), "mcp"]}
    return {"command": sys.executable, "args": ["-m", "sf.mcp_server"]}


def _merge_json(path: Path, mutate) -> str:
    """Apply mutate(doc) to a JSON file, creating it if needed."""
    doc: dict = {}
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8").strip()
            if raw:
                doc = json.loads(raw)
        except json.JSONDecodeError:
            return f"SKIPPED (not valid JSON, fix by hand): {path}"
        if not isinstance(doc, dict):
            return f"SKIPPED (unexpected JSON shape): {path}"

    mutate(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return f"wrote {path}"


# --------------------------------------------------------------------------
# Per-IDE shapes
# --------------------------------------------------------------------------
def _mcp_servers(doc: dict) -> dict:
    return doc.setdefault("mcpServers", {})


def install_claude(project_root: Path) -> str:
    """Claude Code reads .mcp.json from the project root."""
    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(project_root / ".mcp.json", mutate)


def install_cursor(project_root: Path) -> str:
    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(project_root / ".cursor" / "mcp.json", mutate)


def install_vscode(project_root: Path) -> str:
    """VS Code / Copilot uses "servers" and an explicit type."""
    def mutate(doc):
        servers = doc.setdefault("servers", {})
        entry = launch()
        servers[SERVER_KEY] = {"type": "stdio", **entry}
    return _merge_json(project_root / ".vscode" / "mcp.json", mutate)


def install_opencode(project_root: Path) -> str:
    """OpenCode uses mcp.<name> with type local and a command array."""
    def mutate(doc):
        mcp = doc.setdefault("mcp", {})
        mcp[SERVER_KEY] = {
            "type": "local",
            "command": [launch()["command"], *launch()["args"]],
            "enabled": True,
        }
    return _merge_json(project_root / "opencode.json", mutate)


def install_windsurf(_project_root: Path) -> str:
    path = config.HOME / ".codeium" / "windsurf" / "mcp_config.json"

    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(path, mutate)


def install_gemini(project_root: Path) -> str:
    """Gemini CLI / Antigravity read settings.json with mcpServers."""
    path = config.HOME / ".gemini" / "settings.json"

    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(path, mutate)


# --------------------------------------------------------------------------
# The rule block: an MCP server is useless if the agent never calls it.
# --------------------------------------------------------------------------
RULE_BEGIN = "<!-- skillfinder:begin (managed by `skillfind install rule`) -->"
RULE_END = "<!-- skillfinder:end -->"

RULE_BODY = """## Skills

Before starting a non-trivial task, call the `skillfinder` MCP tool `find_skill`
with a one-line description of what the user wants. If a returned skill fits,
read it with `get_skill` and follow it instead of improvising. After you have
used one, call `record_feedback` with `helpful: true/false` so ranking improves.

Skip this for greetings, pure questions about the code you just read, and
one-line edits."""


def rule_block() -> str:
    return f"{RULE_BEGIN}\n{RULE_BODY}\n{RULE_END}"


def install_rule(project_root: Path) -> str:
    """Append (or refresh) the SkillFinder rule in the project's agent docs."""
    written = []
    for filename in ("AGENTS.md", "CLAUDE.md"):
        path = project_root / filename
        block = rule_block()
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            if RULE_BEGIN in text:
                head, _, rest = text.partition(RULE_BEGIN)
                _, _, tail = rest.partition(RULE_END)
                text = head + block + tail
            else:
                text = text.rstrip("\n") + "\n\n" + block + "\n"
        else:
            text = block + "\n"
        path.write_text(text, encoding="utf-8")
        written.append(filename)
    return "updated " + ", ".join(written)


HANDLERS = {
    "claude": install_claude,
    "cursor": install_cursor,
    "vscode": install_vscode,
    "opencode": install_opencode,
    "windsurf": install_windsurf,
    "gemini": install_gemini,
    "rule": install_rule,
}


def snippet_json() -> str:
    return json.dumps({"mcpServers": {SERVER_KEY: launch()}}, indent=2)


def snippet_toml() -> str:
    cmd = launch()
    args = ", ".join(json.dumps(a) for a in cmd["args"])
    return (
        f"[mcp_servers.{SERVER_KEY}]\n"
        f'command = {json.dumps(cmd["command"])}\n'
        f"args = [{args}]\n"
    )


def print_manual() -> None:
    print("\nManual setup for anything not listed above:\n")
    print("  Codex  (~/.codex/config.toml):")
    for line in snippet_toml().splitlines():
        print(f"    {line}")
    print("\n  Any other MCP client (JSON):")
    for line in snippet_json().splitlines():
        print(f"    {line}")
    print("\n  Antigravity / Gemini and Codex also need the rule block below in")
    print("  AGENTS.md, otherwise the agent never knows to call find_skill:\n")
    for line in rule_block().splitlines():
        print(f"    {line}")


def install_all(project_root: Path) -> None:
    print(f"SkillFinder command: {launch()['command']} {' '.join(launch()['args'])}\n")
    for name, fn in HANDLERS.items():
        try:
            print(f"  {name:<9} {fn(project_root)}")
        except OSError as e:
            print(f"  {name:<9} FAILED: {e}")

    print_manual()
