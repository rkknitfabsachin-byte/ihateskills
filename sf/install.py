"""Write MCP config for the IDEs on this machine.

Every IDE below speaks MCP; they differ only in where the config file lives and
what shape it wants. This module writes/merges those files and prints a snippet
for anything it cannot safely edit.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import config

SERVER_KEY = "skillfinder"


def launch(project_root: Path | None = None) -> dict:
    """The command an MCP client should run to start SkillFinder.

    Prefers the checkout's skillfind.py, which works with no install at all,
    and falls back to the installed package for pip/pipx/wheel installs.
    Never relies on `skillfind` being on PATH - an MCP client that cannot find
    the command just fails silently with an empty tool list.
    """
    script = Path(__file__).resolve().parent.parent / "skillfind.py"
    if script.is_file():
        entry = {"command": sys.executable, "args": [str(script), "mcp"]}
    else:
        entry = {"command": sys.executable, "args": ["-m", "sf.mcp_server"]}
    if project_root is not None:
        root = str(project_root.expanduser().resolve())
        entry["cwd"] = root
        entry["env"] = {"SKILLFINDER_PROJECT_ROOT": root}
    return entry


def _safe_project_path(path: Path, project_root: Path) -> str | None:
    """Refuse project config paths that resolve through links outside the repo."""
    root = project_root.resolve()
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return f"SKIPPED (path escapes the project directory): {path}"
    if path.is_symlink():
        return f"SKIPPED (config file is a symlink; refusing to follow it): {path}"
    return None


def _merge_json(path: Path, mutate, project_root: Path | None = None) -> str:
    """Apply mutate(doc) to a JSON file, creating it if needed."""
    if project_root is not None:
        unsafe = _safe_project_path(path, project_root)
        if unsafe:
            return unsafe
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

    try:
        mutate(doc)
    except (TypeError, ValueError) as e:
        return f"SKIPPED (unexpected config shape: {e}): {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return f"wrote {path}"


# --------------------------------------------------------------------------
# Per-IDE shapes
# --------------------------------------------------------------------------
def _mcp_servers(doc: dict) -> dict:
    value = doc.setdefault("mcpServers", {})
    if not isinstance(value, dict):
        raise ValueError("mcpServers must be an object")
    return value


def install_claude(project_root: Path) -> str:
    """Claude Code reads .mcp.json from the project root."""
    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch(project_root)
    return _merge_json(project_root / ".mcp.json", mutate, project_root)


def install_cursor(project_root: Path) -> str:
    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch(project_root)
    return _merge_json(project_root / ".cursor" / "mcp.json", mutate, project_root)


def install_vscode(project_root: Path) -> str:
    """VS Code / Copilot uses "servers" and an explicit type."""
    def mutate(doc):
        servers = doc.setdefault("servers", {})
        if not isinstance(servers, dict):
            raise ValueError("servers must be an object")
        entry = launch(project_root)
        servers[SERVER_KEY] = {"type": "stdio", **entry}
    return _merge_json(project_root / ".vscode" / "mcp.json", mutate, project_root)


def install_opencode(project_root: Path) -> str:
    """OpenCode uses mcp.<name> with type local and a command array."""
    def mutate(doc):
        mcp = doc.setdefault("mcp", {})
        if not isinstance(mcp, dict):
            raise ValueError("mcp must be an object")
        entry = launch(project_root)
        mcp[SERVER_KEY] = {
            "type": "local",
            "command": [entry["command"], *entry["args"]],
            "enabled": True,
            "environment": entry.get("env", {}),
            "cwd": entry.get("cwd", str(project_root.resolve())),
        }
    return _merge_json(project_root / "opencode.json", mutate, project_root)


def install_windsurf(_project_root: Path) -> str:
    path = config.HOME / ".codeium" / "windsurf" / "mcp_config.json"

    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(path, mutate)


def install_antigravity(project_root: Path) -> str:
    """Install for Antigravity in this workspace."""
    path = project_root / ".agents" / "mcp_config.json"

    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch(project_root)
    return _merge_json(path, mutate, project_root)


def install_zed(project_root: Path) -> str:
    """Install in Zed project settings when they are plain JSON."""
    path = project_root / ".zed" / "settings.json"

    def mutate(doc):
        servers = doc.setdefault("context_servers", {})
        if not isinstance(servers, dict):
            raise ValueError("context_servers must be an object")
        entry = launch(project_root)
        servers[SERVER_KEY] = {
            "command": entry["command"],
            "args": entry["args"],
            "env": entry.get("env", {}),
        }

    result = _merge_json(path, mutate, project_root)
    if result.startswith("SKIPPED (not valid JSON") and path.exists():
        return (
            f"SKIPPED (Zed permits JSONC comments; preserving your existing settings): {path}\n"
            "Add a local server in Zed Settings > AI > MCP Servers, or merge the snippet from `skillfind install print`."
        )
    return result


def install_gemini(_project_root: Path) -> str:
    """Install Gemini CLI's global MCP server configuration."""
    path = config.HOME / ".gemini" / "config" / "mcp_config.json"

    def mutate(doc):
        _mcp_servers(doc)[SERVER_KEY] = launch()
    return _merge_json(path, mutate)


def _toml_server_block(project_root: Path) -> str:
    entry = launch(project_root)
    quote = lambda value: json.dumps(str(value), ensure_ascii=False)
    lines = [
        f"[mcp_servers.{SERVER_KEY}]",
        f"command = {quote(entry['command'])}",
        "args = [" + ", ".join(quote(arg) for arg in entry["args"]) + "]",
        f"cwd = {quote(entry['cwd'])}",
        "enabled = true",
        "",
        f"[mcp_servers.{SERVER_KEY}.env]",
        f"SKILLFINDER_PROJECT_ROOT = {quote(entry['env']['SKILLFINDER_PROJECT_ROOT'])}",
    ]
    return "\n".join(lines) + "\n"


def _merge_codex_toml(path: Path, project_root: Path) -> str:
    """Merge SkillFinder tables while preserving unrelated Codex settings."""
    unsafe = _safe_project_path(path, project_root)
    if unsafe:
        return unsafe
    current = ""
    if path.exists():
        try:
            current = path.read_text(encoding="utf-8")
        except OSError as e:
            return f"SKIPPED (cannot read config: {e}): {path}"

    # Validate existing TOML where the runtime provides a parser. Never rewrite
    # a malformed config that may contain other important Codex settings.
    try:
        import tomllib
        tomllib.loads(current)
    except ImportError:
        if current.strip():
            return f"SKIPPED (cannot safely validate existing TOML on this Python; use Python 3.11+ or merge by hand): {path}"
    except Exception as e:
        return f"SKIPPED (invalid TOML, fix by hand: {e}): {path}"

    lines = current.splitlines(keepends=True)
    headers = []
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(\[\[?)([^\]]+)(\]\]?)\s*(?:#.*)?(?:\r?\n)?$", line)
        if m:
            key = m.group(2).replace('"', "").replace("'", "").replace(" ", "")
            headers.append((i, key, m.group(1) == "[["))

    remove = set()
    target_headers = 0
    for n, (start, key, array_table) in enumerate(headers):
        parts = key.split(".")
        if parts[:2] != ["mcp_servers", SERVER_KEY]:
            continue
        if key not in (f"mcp_servers.{SERVER_KEY}", f"mcp_servers.{SERVER_KEY}.env"):
            return f"SKIPPED (unsupported nested {SERVER_KEY} table): {path}"
        if array_table:
            return f"SKIPPED (unexpected array table for {SERVER_KEY}): {path}"
        target_headers += 1
        end = headers[n + 1][0] if n + 1 < len(headers) else len(lines)
        remove.update(range(start, end))
    if target_headers > 2:
        return f"SKIPPED (duplicate {SERVER_KEY} tables): {path}"

    # An inline server under [mcp_servers] cannot coexist with the generated
    # child table. Refuse instead of silently replacing an ambiguous shape.
    for n, (start, key, array_table) in enumerate(headers):
        if key != "mcp_servers" or array_table:
            continue
        end = headers[n + 1][0] if n + 1 < len(headers) else len(lines)
        for line in lines[start + 1:end]:
            if re.match(rf"^\s*['\"]?{re.escape(SERVER_KEY)}['\"]?\s*=", line):
                return f"SKIPPED (inline {SERVER_KEY} entry conflicts with generated table): {path}"

    kept = [line for i, line in enumerate(lines) if i not in remove]
    text = "".join(kept).rstrip()
    if text:
        text += "\n\n"
    text += _toml_server_block(project_root)

    try:
        import tomllib
        tomllib.loads(text)
    except ImportError:
        pass
    except Exception as e:
        return f"SKIPPED (generated TOML failed validation: {e}): {path}"

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return f"wrote {path}"


def install_codex(project_root: Path) -> str:
    """Install a project-scoped Codex MCP server config."""
    return _merge_codex_toml(project_root / ".codex" / "config.toml", project_root)


# --------------------------------------------------------------------------
# The rule block: an MCP server is useless if the agent never calls it.
# --------------------------------------------------------------------------
RULE_BEGIN = "<!-- skillfinder:begin (managed by `skillfind install rule`) -->"
RULE_END = "<!-- skillfinder:end -->"

RULE_BODY = """## Skills

Before starting a substantial development task, call the `skillfinder` MCP tool
`find_skill` with a one-line task summary. It returns local candidates; use your
current IDE model to judge which, if any, fits. Read a relevant skill with
`get_skill` and follow it. No separate AI provider is needed. After using one,
call `record_feedback` with `helpful: true/false` when practical.

Skip this for greetings, pure questions about the code you just read, and
one-line edits."""

CURSOR_HEADER = """---
description: Find and load relevant installed agent skills for development tasks.
alwaysApply: true
---

"""

ANTIGRAVITY_HEADER = """---
trigger: model_decision
description: Use SkillFinder to find relevant installed agent skills before substantial development work.
---

"""


def rule_block() -> str:
    return f"{RULE_BEGIN}\n{RULE_BODY}\n{RULE_END}"


def install_rule(project_root: Path) -> str:
    """Write managed rules in native formats used by common IDEs."""
    targets = {
        "AGENTS.md": ("", RULE_BODY),
        "CLAUDE.md": ("", RULE_BODY),
        ".github/copilot-instructions.md": ("", RULE_BODY),
        ".cursor/rules/skillfinder.mdc": (CURSOR_HEADER, RULE_BODY),
        ".clinerules/skillfinder.md": ("", RULE_BODY),
        ".agents/rules/skillfinder.md": (ANTIGRAVITY_HEADER, RULE_BODY),
    }
    written = []
    for relative, (header, body) in targets.items():
        path = project_root / relative
        unsafe = _safe_project_path(path, project_root)
        if unsafe:
            return unsafe
        block = f"{RULE_BEGIN}\n{body}\n{RULE_END}"
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            if RULE_BEGIN in text:
                head, _, rest = text.partition(RULE_BEGIN)
                _, sep, tail = rest.partition(RULE_END)
                if not sep:
                    return f"SKIPPED (incomplete SkillFinder marker; fix by hand): {path}"
                text = head + block + tail
            else:
                if header and not text.startswith("---\n"):
                    text = header + text
                text = text.rstrip("\n") + "\n\n" + block + "\n"
        else:
            text = header + block + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(relative)
    return "updated " + ", ".join(written)


HANDLERS = {
    "claude": install_claude,
    "cursor": install_cursor,
    "vscode": install_vscode,
    "opencode": install_opencode,
    "windsurf": install_windsurf,
    "antigravity": install_antigravity,
    "zed": install_zed,
    "gemini": install_gemini,
    "codex": install_codex,
    "rule": install_rule,
}


def snippet_json(project_root: Path | None = None) -> str:
    entry = launch(project_root)
    portable = {
        "command": entry["command"],
        "args": entry["args"],
    }
    if entry.get("env"):
        portable["env"] = entry["env"]
    return json.dumps({"mcpServers": {SERVER_KEY: portable}}, indent=2)


def snippet_toml(project_root: Path | None = None) -> str:
    cmd = launch(project_root)
    args = ", ".join(json.dumps(a) for a in cmd["args"])
    lines = [
        f"[mcp_servers.{SERVER_KEY}]\n"
        f'command = {json.dumps(cmd["command"])}\n'
        f"args = [{args}]\n"
    ]
    if cmd.get("cwd"):
        lines.append(f'cwd = {json.dumps(cmd["cwd"])}\n')
        lines.append(f"\n[mcp_servers.{SERVER_KEY}.env]\n")
        lines.append(
            f'SKILLFINDER_PROJECT_ROOT = {json.dumps(cmd["env"]["SKILLFINDER_PROJECT_ROOT"])}\n'
        )
    return "".join(lines)


def print_manual(project_root: Path | None = None) -> None:
    print("\nManual setup for anything not listed above:\n")
    print("  Codex  (~/.codex/config.toml):")
    for line in snippet_toml(project_root).splitlines():
        print(f"    {line}")
    print("\n  Generic MCP client (stdio, JSON):")
    for line in snippet_json(project_root).splitlines():
        print(f"    {line}")
    print("\n  JetBrains AI Assistant: add/import this JSON in Settings > Tools > AI Assistant > MCP.")
    print("  Zed: run `skillfind install zed --project .`, or add it under Settings > AI > MCP Servers.")
    print("\n  Each IDE also needs a project rule telling its model when to call")
    print("  find_skill; `skillfind install rule` writes common native rule files:\n")
    for line in rule_block().splitlines():
        print(f"    {line}")


def install_all(project_root: Path) -> None:
    print(f"SkillFinder command: {launch()['command']} {' '.join(launch()['args'])}\n")
    for name, fn in HANDLERS.items():
        try:
            print(f"  {name:<9} {fn(project_root)}")
        except OSError as e:
            print(f"  {name:<9} FAILED: {e}")

    print_manual(project_root)
