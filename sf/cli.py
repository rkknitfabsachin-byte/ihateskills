"""Command-line interface for SkillFinder."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config, index, llm, search


# --------------------------------------------------------------------------
def cmd_index(args) -> int:
    index.build_index(verbose=True)
    return 0


def cmd_find(args) -> int:
    result = search.find(
        args.prompt, limit=args.number, rerank_enabled=not args.no_rerank
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    names = [r["name"] for r in result["results"]]
    if names:
        try:
            search.log_usage(args.prompt, names, source="cli")
        except Exception:
            pass

    if not result["results"]:
        print("No matching skills.")
        resolved = config.resolve_providers()
        if resolved.get("note"):
            print(f"\n{resolved['note']}")
        return 0

    print(f"\n{len(result['results'])} match(es)  [{result['mode']}]\n")
    for i, r in enumerate(result["results"], 1):
        risk = r["risk"]
        flag = "" if risk in ("safe", "low", "unknown", "") else f"  [{risk}]"
        print(f"{i}. {r['name']}{flag}")
        print(f"   {r['description'][:220]}")
        if r.get("reason"):
            print(f"   -> {r['reason']}")
        print(f"   {r['path']}\n")

    return 0


def cmd_get(args) -> int:
    conn = index.connect()
    try:
        index.init_db(conn)
        row = conn.execute(
            "SELECT path FROM skills WHERE LOWER(name)=LOWER(?) LIMIT 1", (args.name,)
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT path FROM skills WHERE LOWER(name) LIKE LOWER(?) LIMIT 1",
                (f"%{args.name}%",),
            ).fetchone()
    finally:
        conn.close()

    if row is None:
        print(f"No skill matching {args.name!r}")
        return 1
    print(Path(row["path"]).read_text(encoding="utf-8", errors="replace"))
    return 0


def _ask(prompt: str, default: str = "") -> str:
    try:
        raw = input(prompt)
    except EOFError:
        return default
    raw = raw.strip()
    return raw or default


def _ask_key(prompt: str) -> str:
    """Read a key without echoing it. Never stored in shell history."""
    import getpass
    import sys

    # Piped input (scripts, CI) has no tty, and getpass would hang forever.
    if not sys.stdin or not sys.stdin.isatty():
        try:
            return (sys.stdin.readline() or "").strip()
        except Exception:
            return ""
    try:
        return getpass.getpass(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _vault_offers() -> list[tuple[str, Path]]:
    """Providers OpenBot already holds a usable key for, as (provider, key path)."""
    saved = config.list_openbot_keys()
    out: list[tuple[str, Path]] = []
    for kind, var in config.KEY_VARS.items():
        if var and var in saved:
            out.append((kind, saved[var]))
    return out


def _provider_from_entry(kind: str, entry: dict) -> dict | None:
    """Normalise a provider entry so it can be tested before saving."""
    return config._normalise(dict(entry, source="providers.json"), kind)


def _report_check(kind: str, prov: dict) -> bool:
    result = llm.check(prov)
    status = "OK  " if result["ok"] else "FAIL"
    print(f"  {status} {kind}  ({result['model']}, {result['ms']} ms)")
    print(f"       {result['message']}")
    return result["ok"]


def _import_openbot(verbose: bool = True) -> list[str]:
    """Link providers to keys OpenBot already saved - the key never moves."""
    offers = _vault_offers()
    if not offers:
        if verbose:
            print("OpenBot has no saved AI keys on this machine yet.")
            print("Add one in OpenBot (or ask your OpenBot agent to request it),")
            print("then run `skillfind providers import-openbot` again.")
        return []

    linked: list[str] = []
    for kind, path in offers:
        entry: dict = {"key_file": str(path), "source": "openbot-vault"}
        base = config.default_base_url(kind)
        model = config.default_model(kind)
        if base:
            entry["base_url"] = base
        if model:
            entry["model"] = model
        prov = _provider_from_entry(kind, entry)
        if prov is None:
            if verbose:
                print(f"  skipped {kind}: no usable endpoint")
            continue
        config.save_provider(kind, entry)
        linked.append(kind)
        if verbose:
            print(f"  linked {kind:<10} key stays at {path}")
    return linked


def _setup_wizard() -> int:
    print("SkillFinder AI setup\n")
    print("SkillFinder ranks skills with a keyword index; a language model")
    print("re-orders the shortlist so the top pick matches what you meant.")
    print("You can skip this - results still work, just less precisely.\n")

    offers = _vault_offers()
    if offers:
        names = ", ".join(k for k, _ in offers)
        print("Found keys you already saved for OpenBot: " + names)
        answer = _ask("Reuse them? [Y/n] ", "y").lower()
        if answer.startswith("y"):
            linked = _import_openbot(verbose=True)
            if linked:
                resolved = config.resolve_providers()
                prov = config.active_provider(resolved["providers"])
                if prov:
                    print("\nTesting the connection...")
                    if _report_check(prov["name"], prov):
                        print("\nAI is connected. Try: skillfind find \"your task\"")
                        return 0
                    print("\nSaved, but the test failed. Check the key and rerun setup.")
                return 0

    print("\nChoose a provider:\n")
    for i, (name, desc) in enumerate(config.PROVIDER_CHOICES, 1):
        print(f"  {i}. {name:<11} {desc}")
    print(f"  {len(config.PROVIDER_CHOICES) + 1}. skip       keyword ranking only")

    choice = _ask(f"\nNumber [1-{len(config.PROVIDER_CHOICES) + 1}]: ", "1")
    try:
        idx = int(choice) - 1
    except ValueError:
        print("Not a number - nothing changed.")
        return 1

    if idx == len(config.PROVIDER_CHOICES):
        print("Skipped. Run `skillfind providers setup` any time.")
        return 0
    if not 0 <= idx < len(config.PROVIDER_CHOICES):
        print("Out of range - nothing changed.")
        return 1

    kind = config.PROVIDER_CHOICES[idx][0]
    base = _ask(f"Base URL [{config.default_base_url(kind)}]: ",
                config.default_base_url(kind))
    model = _ask(f"Model [{config.default_model(kind)}]: ",
                 config.default_model(kind))

    entry: dict = {"base_url": base}
    if model:
        entry["model"] = model

    is_local = any(h in base for h in ("localhost", "127.0.0.1", "0.0.0.0"))
    if not is_local:
        saved = config.find_openbot_key(config.KEY_VARS.get(kind, ""))
        key = ""
        if saved:
            reuse = _ask(f"Use the {config.KEY_VARS[kind]} key OpenBot saved? [Y/n] ",
                         "y").lower()
            if reuse.startswith("y"):
                entry["key_file"] = str(saved)
        if "key_file" not in entry:
            print(f"\nPaste your {kind} API key (hidden, leave blank to cancel).")
            key = _ask_key("Key: ")
            if not key:
                print("Cancelled - nothing changed.")
                return 1
            entry["key_file"] = str(config.store_key(kind, key))

    prov = _provider_from_entry(kind, entry)
    if prov is None:
        print("That configuration is incomplete - nothing changed.")
        return 1

    print("\nTesting the connection before saving...")
    if not _report_check(kind, prov):
        keep = _ask("Save it anyway? [y/N] ", "n").lower()
        if not keep.startswith("y"):
            print("Not saved.")
            return 1

    path = config.save_provider(kind, entry)
    print(f"\nSaved {kind} to {path}")
    print("Try: skillfind find \"your task\"")
    return 0


def cmd_providers(args) -> int:
    if args.action == "setup":
        return _setup_wizard()

    if args.action == "import-openbot":
        linked = _import_openbot(verbose=True)
        if linked:
            print(f"\n{len(linked)} provider(s) linked. Test with: skillfind providers test")
        return 0 if linked else 1

    resolved = config.resolve_providers()

    if args.action == "list":
        if not resolved["providers"]:
            print("No AI providers configured - keyword ranking only.")
            print("\nConnect one in two commands:")
            print("  skillfind providers import-openbot   # reuse an OpenBot key")
            print("  skillfind providers setup            # or add your own")
        else:
            print(f"Providers ({len(resolved['providers'])}), in priority order:\n")
            active = config.active_provider(resolved["providers"])
            for p in resolved["providers"]:
                mark = "*" if active and p["name"] == active["name"] else " "
                if p["local"]:
                    key = "(no key needed)"
                elif p["api_key"]:
                    key = f"key set via {p.get('source', 'config')}"
                else:
                    key = "NO KEY"
                print(f" {mark} {p['name']}")
                print(f"     url:   {p['base_url']}")
                print(f"     model: {p['model']}   {key}")
            print(f"\nRerank: {'on' if resolved['rerank_enabled'] else 'off'}")
        if resolved.get("note"):
            print(f"\nNote: {resolved['note']}")
        return 0

    if args.action == "add":
        name = (args.name or "").strip().lower()
        if not name:
            print("Provider name required, e.g. deepseek, openrouter, openai, local")
            print("Or run the guided version: skillfind providers setup")
            return 1

        entry: dict = {}
        if args.base_url:
            entry["base_url"] = args.base_url
        elif config.default_base_url(name):
            entry["base_url"] = config.default_base_url(name)
        model = args.model or config.default_model(name)
        if model:
            entry["model"] = model

        base = entry.get("base_url", "")
        is_local = any(h in base for h in ("localhost", "127.0.0.1", "0.0.0.0"))

        if args.api_key:
            entry["key_file"] = str(config.store_key(name, args.api_key))
        elif not is_local:
            saved = config.find_openbot_key(config.KEY_VARS.get(name, ""))
            if saved:
                entry["key_file"] = str(saved)
                print(f"Using the key OpenBot saved at {saved}")
            elif not args.base_url:
                print(f"No key given for {name}.")
                print(f"  skillfind providers add {name} <your-api-key>")
                print("  skillfind providers setup")
                return 1

        prov = _provider_from_entry(name, entry)
        if prov is None:
            print("Provide an API key, or --base-url for a local endpoint.")
            return 1

        path = config.save_provider(name, entry)
        print(f"Saved provider {name!r} to {path}")
        _report_check(name, prov)
        return 0

    if args.action == "rm":
        if not args.name:
            print("Which provider? `skillfind providers list`")
            return 1
        if config.remove_provider(args.name):
            print(f"Removed {args.name}")
            return 0
        print(f"No provider named {args.name} in providers.json")
        return 1

    if args.action == "test":
        if not resolved["providers"]:
            print("No providers to test.")
            print("Run: skillfind providers setup")
            return 1
        failures = 0
        working = 0
        for p in resolved["providers"]:
            print(f"{p['name']}")
            if _report_check(p["name"], p):
                working += 1
            else:
                failures += 1
        if working == 0:
            print(f"\n{failures} provider(s) failed. Check the key or URL above.")
            return 1
        if failures:
            print(
                f"\n{working} provider(s) answered with a real completion; "
                f"{failures} did not, and will be skipped during rerank."
            )
            return 0
        print("\nAll providers answered with a real completion.")
        return 0

    return 1


def cmd_stats(args) -> int:
    s = search.usage_stats(days=args.days)
    print(f"Last {s['window_days']} days")
    print(f"  searches:          {s['searches']}")
    print(f"  marked helpful:    {s['marked_helpful']}")
    print(f"  marked unhelpful:  {s['marked_unhelpful']}")
    if s["top_skills"]:
        print("\nMost suggested:")
        for row in s["top_skills"]:
            print(f"  {row['times']:4d}  {row['name']}")
    return 0


def cmd_doctor(args) -> int:
    print(f"SkillFinder {__import__('sf').__version__}")
    print(f"  data dir: {config.data_dir()}")
    print(f"  database: {config.db_path()}")

    resolved = config.resolve_providers()
    active = config.active_provider(resolved["providers"])
    print(f"  rerank:   {'on' if resolved['rerank_enabled'] else 'off'}")
    if active:
        print(f"  provider: {active['name']} ({active['model']})")
    if resolved.get("note"):
        print(f"  note:     {resolved['note']}")

    print("\nSkill folders:")
    total = 0
    missing = []
    for root in config.skill_roots():
        if root.is_dir():
            n = len(index.discover(root))
            total += n
            print(f"  {n:5d}  {root}")
        else:
            missing.append(root)
    if missing:
        print(f"  {len(missing)} configured folder(s) not present on this machine")

    conn = index.connect()
    try:
        index.init_db(conn)
        indexed = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
        built = conn.execute("SELECT v FROM meta WHERE k='built_at'").fetchone()
    finally:
        conn.close()

    print(f"\n  discovered: {total}")
    print(f"  indexed:    {indexed}")
    if built:
        import datetime
        ts = datetime.datetime.fromtimestamp(float(built[0]))
        print(f"  built:      {ts:%Y-%m-%d %H:%M}")

    conn = index.connect()
    try:
        stale = index.is_stale(conn)
    finally:
        conn.close()
    if stale:
        print("  status:     STALE - run `skillfind index`")
    return 0


def cmd_mcp(args) -> int:
    from . import mcp_server
    return mcp_server.main()


def cmd_selftest(args) -> int:
    """Run the end-to-end MCP test that ships with the package."""
    import subprocess

    tests = Path(__file__).resolve().parent.parent / "tests" / "smoke_mcp.py"
    if not tests.is_file():
        print(f"Test file not found: {tests}")
        print("Run from a source checkout, or use `skillfind doctor` instead.")
        return 1
    return subprocess.call([sys.executable, str(tests)])


def cmd_install(args) -> int:
    from . import install as installer

    target = args.target
    root = Path(args.project or Path.cwd()).resolve()

    if target == "all":
        installer.install_all(root)
        return 0

    if target == "print":
        print(installer.snippet_json())
        print()
        print(installer.snippet_toml())
        installer.print_manual()
        return 0

    fn = installer.HANDLERS.get(target)
    if fn is None:
        print(f"Unknown target {target!r}. Try: {', '.join(installer.HANDLERS)}, all, print")
        return 1

    print(fn(root))
    return 0


# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="skillfind",
        description="Find the right agent skill at the moment you need it.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("index", help="Scan skill folders and rebuild the index")
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("find", help="Find skills for a prompt")
    sp.add_argument("prompt", help="What you are trying to do")
    sp.add_argument("-n", "--number", type=int, default=3, help="How many results")
    sp.add_argument("--no-rerank", action="store_true", help="Skip the AI rerank")
    sp.add_argument("--json", action="store_true", help="Machine-readable output")
    sp.set_defaults(func=cmd_find)

    sp = sub.add_parser("get", help="Print one skill in full")
    sp.add_argument("name")
    sp.set_defaults(func=cmd_get)

    sp = sub.add_parser("providers", help="Connect an AI provider")
    sp.add_argument(
        "action",
        choices=["list", "add", "rm", "test", "setup", "import-openbot"],
        help="setup = guided wizard, import-openbot = reuse a saved key",
    )
    sp.add_argument("name", nargs="?", help="Provider name")
    sp.add_argument("api_key", nargs="?", help="API key (stored in its own file)")
    sp.add_argument("--base-url", dest="base_url")
    sp.add_argument("--model")
    sp.set_defaults(func=cmd_providers)

    sp = sub.add_parser("stats", help="Usage statistics")
    sp.add_argument("--days", type=int, default=30)
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("doctor", help="Diagnose setup")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("mcp", help="Run the MCP server on stdio")
    sp.set_defaults(func=cmd_mcp)

    sp = sub.add_parser("selftest", help="Run the end-to-end MCP test")
    sp.set_defaults(func=cmd_selftest)

    sp = sub.add_parser("install", help="Wire SkillFinder into your IDEs")
    sp.add_argument(
        "target",
        nargs="?",
        default="all",
        help="claude, cursor, vscode, opencode, windsurf, gemini, rule, all, or print",
    )
    sp.add_argument("--project", help="Project folder for per-project configs")
    sp.set_defaults(func=cmd_install)

    return p


def main(argv: list[str] | None = None) -> int:
    # Skill descriptions come from other people's files and are often non-ASCII.
    # A legacy Windows console will raise UnicodeEncodeError on an em dash and
    # kill `find` halfway through printing, so degrade instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
