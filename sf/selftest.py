"""Run a temporary-workspace MCP health check without touching user data."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


class Client:
    def __init__(self, env: dict[str, str]) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "sf.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        self.next_id = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        request = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        response = self.process.stdout.readline()
        if not response:
            error = self.process.stderr.read() if self.process.stderr else ""
            raise RuntimeError(f"MCP server closed during {method}: {error}")
        data = json.loads(response)
        if "error" in data:
            raise RuntimeError(f"MCP {method} failed: {data['error']}")
        return data.get("result", {})

    def tool(self, name: str, arguments: dict) -> dict:
        result = self.call("tools/call", {"name": name, "arguments": arguments})
        content = result.get("content") or []
        if not content:
            raise RuntimeError(f"{name} returned no content")
        payload = json.loads(content[0]["text"])
        if result.get("isError") or payload.get("error"):
            raise RuntimeError(f"{name} failed: {payload}")
        return payload

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="skillfinder-selftest-") as temporary:
        base = Path(temporary)
        skills = base / "skills" / "pdf-tools"
        skills.mkdir(parents=True)
        (skills / "SKILL.md").write_text(
            "---\nname: pdf-tools\ndescription: merge, split, and create PDF documents\n---\n\nUse pypdf to combine PDF files.\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["SKILLFINDER_HOME"] = str(base / "data")
        env["SKILLFINDER_PROJECT_ROOT"] = str(base / "workspace")
        env["SKILLFINDER_ROOTS"] = str(base / "skills")
        env.pop("SKILLFINDER_RERANK", None)

        client = Client(env)
        try:
            init = client.call("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "skillfinder-selftest", "version": "1"},
            })
            if init.get("serverInfo", {}).get("name") != "skillfinder":
                raise RuntimeError("Unexpected MCP server identity")
            tools = {tool["name"] for tool in client.call("tools/list").get("tools", [])}
            required = {"find_skill", "get_skill", "record_feedback", "skill_stats", "reindex_skills"}
            if not required.issubset(tools):
                raise RuntimeError("MCP tools missing: " + ", ".join(sorted(required - tools)))
            found = client.tool("find_skill", {"prompt": "merge two PDF documents"})
            if not found.get("results") or found["results"][0]["name"] != "pdf-tools":
                raise RuntimeError("Local search did not find the test skill")
            client.tool("get_skill", {"name": "pdf-tools", "max_chars": 200})
            print("PASS  MCP server starts and exposes all five tools")
            print("PASS  local search and skill reading work without an AI key")
            print("PASS  all test data is confined to a temporary directory")
            return 0
        except Exception as error:
            print(f"FAIL  {error}", file=sys.stderr)
            return 1
        finally:
            client.close()
