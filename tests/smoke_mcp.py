"""End-to-end MCP smoke test: spawn the real server and speak JSON-RPC to it.

Run:  python tests/smoke_mcp.py
Exits non-zero if any step fails.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "skillfind.py"


class Client:
    def __init__(self) -> None:
        self.p = subprocess.Popen(
            [sys.executable, str(SERVER), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.next_id = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        assert self.p.stdin and self.p.stdout
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

        line = self.p.stdout.readline()
        if not line:
            sys.stderr.write(self.p.stderr.read() if self.p.stderr else "")
            raise RuntimeError(f"server closed the pipe during {method}")
        return json.loads(line)

    def tool(self, name: str, args: dict) -> dict:
        resp = self.call("tools/call", {"name": name, "arguments": args})
        if "error" in resp:
            raise AssertionError(f"tools/call {name} failed: {resp['error']}")
        payload = resp["result"]["content"][0]["text"]
        return json.loads(payload)

    def close(self) -> None:
        if self.p.stdin:
            self.p.stdin.close()
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        raise SystemExit(1)


def main() -> int:
    c = Client()
    try:
        print("protocol")
        init = c.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "0"},
        })
        r = init.get("result", {})
        check("initialize returns serverInfo", r.get("serverInfo", {}).get("name") == "skillfinder")
        check("initialize returns tools capability", "tools" in r.get("capabilities", {}))

        tools = c.call("tools/list")["result"]["tools"]
        names = {t["name"] for t in tools}
        check("tools/list exposes 5 tools", len(names) == 5, ", ".join(sorted(names)))
        check("find_skill is present", "find_skill" in names)

        print("search")
        got = c.tool("find_skill", {"prompt": "merge two pdf files", "limit": 3, "rerank": False})
        hits = got.get("results", [])
        check("find_skill returns hits", len(hits) > 0, f"{len(hits)} hit(s)")
        check("a pdf skill ranks first", "pdf" in hits[0]["name"], hits[0]["name"])

        print("read")
        one = c.tool("get_skill", {"name": hits[0]["name"], "max_chars": 400})
        check("get_skill returns content", bool(one.get("content")))
        check("get_skill respects max_chars", len(one["content"]) <= 400)

        print("feedback")
        fb = c.tool("record_feedback", {
            "prompt": "merge two pdf files",
            "skill": hits[0]["name"],
            "helpful": True,
            "note": "smoke test",
        })
        check("record_feedback stores a row", bool(fb.get("id")))

        stats = c.tool("skill_stats", {"days": 1})
        check("skill_stats reports activity", stats.get("searches", 0) > 0)

        print("errors")
        bad = c.call("tools/call", {"name": "nope", "arguments": {}})
        check("unknown tool returns JSON-RPC error", "error" in bad)

        missing = c.tool("find_skill", {"prompt": ""})
        check("empty prompt returns tool error", "error" in missing)

        print("prompts")
        prompts = c.call("prompts/list")["result"]["prompts"]
        check("prompts/list lists find-skill", any(p["name"] == "find-skill" for p in prompts))
        got = c.call("prompts/get", {"name": "find-skill", "arguments": {"topic": "merge pdfs"}})
        text = got["result"]["messages"][0]["content"]["text"]
        check("prompts/get echoes the topic", "merge pdfs" in text)

        print("\nall checks passed")
        return 0
    finally:
        c.close()


if __name__ == "__main__":
    raise SystemExit(main())
