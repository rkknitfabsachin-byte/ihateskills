"""SkillFinder MCP server - stdio JSON-RPC, works in any MCP-capable IDE.

Claude Code, Codex, Cursor, Windsurf, OpenCode, Antigravity and OpenBot can all
talk to this over MCP. No third-party packages required.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from . import __version__, config, index, search

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "skillfinder"
SERVER_VERSION = __version__

TOOLS = [
    {
        "name": "find_skill",
        "description": (
            "Search installed agent skills before substantial development tasks. "
            "Returns local candidates with descriptions, paths, and match evidence. "
            "Use your current IDE model to judge which candidate fits, then read it "
            "with get_skill. No separate AI provider is required."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "What the user is asking for, or a summary of the task.",
                },
                "limit": {
                    "type": "integer",
                    "description": "How many local candidates to return for your IDE model to judge (default 12, max 15).",
                    "default": 12,
                },
                "rerank": {
                    "type": "boolean",
                    "description": "Use a separately configured AI provider to rerank (optional; default false).",
                    "default": False,
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "get_skill",
        "description": "Read the full content of one installed skill by name or path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill name or file path."},
                "max_chars": {
                    "type": "integer",
                    "description": "Truncate the skill body (default 8000).",
                    "default": 8000,
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "record_feedback",
        "description": (
            "Record whether a returned skill was actually useful. This is how "
            "SkillFinder learns which skills fit which requests over time."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "skill": {"type": "string"},
                "helpful": {"type": "boolean"},
                "note": {"type": "string"},
            },
            "required": ["prompt", "skill", "helpful"],
        },
    },
    {
        "name": "skill_stats",
        "description": "Show usage statistics: which skills get suggested and used most.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "reindex_skills",
        "description": "Rescan all skill folders and rebuild the search index.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


# --------------------------------------------------------------------------
# Tool implementations
# --------------------------------------------------------------------------
def tool_find_skill(args: dict) -> dict:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return {"error": "prompt is required"}

    limit = max(1, min(int(args.get("limit") or 12), 15))
    use_rerank = args.get("rerank", False)

    result = search.find(prompt, limit=limit, rerank_enabled=bool(use_rerank))

    names = [r["name"] for r in result["results"]]
    if names:
        try:
            search.log_usage(prompt, names, source="mcp")
        except Exception:
            pass

    return result


def tool_get_skill(args: dict) -> dict:
    key = str(args.get("name") or "").strip()
    max_chars = int(args.get("max_chars") or 8000)
    if not key:
        return {"error": "name is required"}

    conn = index.connect()
    try:
        index.init_db(conn)
        row = conn.execute(
            "SELECT name, description, path, risk, tags FROM skills "
            "WHERE LOWER(name) = LOWER(?) OR path = ? LIMIT 1",
            (key, key),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT name, description, path, risk, tags FROM skills "
                "WHERE LOWER(name) LIKE LOWER(?) OR LOWER(path) LIKE LOWER(?) LIMIT 1",
                (f"%{key}%", f"%{key}%"),
            ).fetchone()
    finally:
        conn.close()

    if row is None:
        return {"error": f"No skill found matching {key!r}"}

    path = Path(row["path"])
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"error": f"Cannot read {path}: {e}"}

    truncated = len(content) > max_chars
    return {
        "name": row["name"],
        "description": row["description"],
        "path": str(path),
        "risk": row["risk"] or "unknown",
        "tags": row["tags"],
        "truncated": truncated,
        "content": content[:max_chars],
    }


def tool_record_feedback(args: dict) -> dict:
    prompt = str(args.get("prompt") or "")
    skill = str(args.get("skill") or "")
    helpful = args.get("helpful")
    note = str(args.get("note") or "")
    if not skill:
        return {"error": "skill is required"}

    rid = search.log_usage(
        prompt, [], chosen=skill,
        helpful=None if helpful is None else bool(helpful),
        note=note, source="feedback",
    )
    return {"ok": True, "id": rid}


def tool_skill_stats(args: dict) -> dict:
    days = int(args.get("days") or 30)
    return search.usage_stats(days=days)


def tool_reindex(args: dict) -> dict:
    return index.build_index(verbose=False)


HANDLERS = {
    "find_skill": tool_find_skill,
    "get_skill": tool_get_skill,
    "record_feedback": tool_record_feedback,
    "skill_stats": tool_skill_stats,
    "reindex_skills": tool_reindex,
}


# MCP prompts show up as slash commands in Claude Code (/mcp__skillfinder__...)
# and as prompt templates elsewhere - a manual way to summon the lookup.
FIND_PROMPT = "find-skill"

PROMPTS = [
    {
        "name": FIND_PROMPT,
        "description": "Look up which installed skill fits what you are about to do.",
        "arguments": [
            {
                "name": "topic",
                "description": "What you want to do, in your own words.",
                "required": True,
            }
        ],
    }
]


# --------------------------------------------------------------------------
# JSON-RPC plumbing
# --------------------------------------------------------------------------
def _send(msg: dict) -> None:
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.buffer.write(data.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def _result(msg_id, result) -> None:
    _send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _error(msg_id, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def handle(msg: dict) -> None:
    method = msg.get("method")
    msg_id = msg.get("id")

    # Notifications carry no id and expect no reply.
    if msg_id is None and method != "initialize":
        return

    if method == "initialize":
        _result(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}, "prompts": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "SkillFinder locally searches installed agent skills and returns "
                "candidates. Before substantial development tasks, call find_skill; "
                "use your current IDE model to judge candidates, then call get_skill "
                "for a fit. No separate AI provider is required. Record feedback "
                "when practical."
            ),
        })
        return

    if method == "ping":
        _result(msg_id, {})
        return

    if method == "tools/list":
        _result(msg_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            _error(msg_id, -32601, f"Unknown tool: {name}")
            return
        try:
            payload = handler(args)
        except Exception as e:
            payload = {"error": f"{type(e).__name__}: {e}"}
            traceback.print_exc(file=sys.stderr)

        text = json.dumps(payload, ensure_ascii=False, indent=1)
        _result(msg_id, {
            "content": [{"type": "text", "text": text}],
            "isError": bool(isinstance(payload, dict) and payload.get("error")),
        })
        return

    if method in ("resources/list", "prompts/list"):
        _result(msg_id, {"resources": []} if "resources" in method else {"prompts": PROMPTS})
        return

    if method == "prompts/get":
        params = msg.get("params") or {}
        name = params.get("name")
        if name != FIND_PROMPT:
            _error(msg_id, -32602, f"Unknown prompt: {name}")
            return
        args = params.get("arguments") or {}
        topic = str(args.get("topic") or "").strip()
        _result(msg_id, {
            "description": "Find the installed skill that fits this task",
            "messages": [{
                "role": "user",
                "content": {
                    "type": "text",
                    "text": (
                        f"Call skillfinder's find_skill with the prompt {topic!r}, "
                        "then use your current IDE model to select a fit, read it "
                        "with get_skill, and follow it."
                    ),
                },
            }],
        })
        return

    _error(msg_id, -32601, f"Method not found: {method}")


def main() -> int:
    # Force UTF-8 regardless of the console code page.
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

    # Make sure there is something to search before the first call.
    try:
        if index.count() == 0:
            index.build_index(verbose=False)
    except Exception:
        pass

    # If skills changed on disk, refresh in the background. build_index commits
    # in a single transaction, so queries keep seeing the old snapshot until
    # the new one is ready.
    try:
        conn = index.connect()
        try:
            stale = index.is_stale(conn)
        finally:
            conn.close()
        if stale:
            import threading

            def _refresh() -> None:
                try:
                    n = index.build_index(verbose=False)
                    print(f"[skillfinder] index refreshed: {n.get('indexed')} skills",
                          file=sys.stderr)
                except Exception as e:
                    print(f"[skillfinder] background reindex failed: {e}", file=sys.stderr)

            threading.Thread(target=_refresh, daemon=True, name="sf-reindex").start()
    except Exception:
        pass

    print(f"[skillfinder] MCP server ready (db: {config.db_path()})",
          file=sys.stderr)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            handle(msg)
        except Exception:
            traceback.print_exc(file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
