"""Scan skill folders, parse SKILL.md frontmatter, build a searchable SQLite index."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config

SKILL_FILENAMES = ("SKILL.md", "skill.md", "Skill.md")
MAX_SKILL_DEPTH = 8
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);

CREATE TABLE IF NOT EXISTS skills (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT,
    tags        TEXT,
    category    TEXT,
    source      TEXT,
    risk        TEXT,
    path        TEXT NOT NULL,
    root        TEXT,
    body        TEXT,
    tools       TEXT,
    content_hash TEXT,
    mtime       REAL
);

CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name);

CREATE TABLE IF NOT EXISTS usage (
    id          INTEGER PRIMARY KEY,
    ts          REAL NOT NULL,
    prompt      TEXT,
    repo        TEXT,
    returned    TEXT,
    chosen      TEXT,
    helpful     INTEGER,
    note        TEXT,
    source      TEXT
);

CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage(ts DESC);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
    name, description, tags, category, source, body,
    tokenize = "unicode61 remove_diacritics 2"
);
"""

# Column weights for bm25() - order must match FTS_SCHEMA.
BM25_WEIGHTS = (12.0, 6.0, 4.0, 2.0, 1.0, 1.0)


@dataclass
class Skill:
    name: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    category: str = ""
    source: str = ""
    risk: str = ""
    path: str = ""
    root: str = ""
    body: str = ""
    tools: list[str] = field(default_factory=list)
    content_hash: str = ""
    mtime: float = 0.0

    @property
    def tags_str(self) -> str:
        return " ".join(self.tags)


# --------------------------------------------------------------------------
# Frontmatter parsing (tiny YAML subset, no dependencies)
# --------------------------------------------------------------------------
def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v.replace("\\n", " ").replace("\\\"", '"').strip()


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Return (frontmatter dict, body). Tolerates CRLF and missing fences."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---"):
        return {}, text

    end = text.find("\n---", 3)
    if end == -1:
        return {}, text

    block = text[3:end]
    body = text[end + 4 :].lstrip("\n")

    data: dict = {}
    current_list: str | None = None

    for raw in block.split("\n"):
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue

        if current_list and line.lstrip().startswith("- "):
            item = _unquote(line.lstrip()[2:])
            if item:
                data.setdefault(current_list, []).append(item)
            continue

        current_list = None
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()

        if value == "":
            current_list = key
            data.setdefault(key, [])
            continue

        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [_unquote(x) for x in inner.split(",") if x.strip()] if inner else []
        else:
            data[key] = _unquote(value)

    return data, body


def _as_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [t.strip() for t in re.split(r"[,\s]+", value) if t.strip()]
    return []


# Bumped whenever parsing changes enough to make an existing index wrong.
# is_stale() compares this against the value stored at build time.
INDEX_VERSION = 3

# Descriptions that describe nothing: template boilerplate, placeholders, or
# a fragment of the license. "Unless otherwise stated by the user or existing
# template" is a real description in the wild and it tells a reader nothing.
_BOILERPLATE_DESC_PREFIXES = (
    "unless ",
    "todo",
    "tbd",
    "n/a",
    "none",
    "see ",
    "refer to",
    "description",
    "description:",
    "short description",
)


def _first_paragraph(body: str) -> str:
    """The first paragraph of the body that says something (not a heading)."""
    for para in body.split("\n\n"):
        clean = " ".join(para.strip().split())
        if not clean:
            continue
        # Strip leading markdown furniture: headings, quotes, list bullets.
        stripped = clean.lstrip("#>-*+ \t").strip()
        if len(stripped) < 40:
            continue
        if stripped.startswith(("---", "```", "|", "!")):
            continue
        low = stripped.lower()
        if low.startswith(("copyright", "license", "licensed", "(c)", "©")):
            continue
        return stripped[:400]
    return ""


def _description_is_thin(description: str) -> bool:
    d = (description or "").strip()
    if len(d) < 60:
        return True
    return d.lower().startswith(_BOILERPLATE_DESC_PREFIXES) and len(d) < 200


def load_skill(skill_md: Path, root: Path) -> Skill | None:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    fm, body = parse_frontmatter(text)
    folder = skill_md.parent.name
    name = str(fm.get("name") or fm.get("id") or folder).strip() or folder
    description = str(fm.get("description") or "").strip()

    if _description_is_thin(description):
        # Keep whatever the frontmatter says (it may still be a useful fragment)
        # and add the real opening paragraph so the skill becomes findable by
        # what it actually does. The body is what BM25 ranks anyway; this keeps
        # the one-line summary honest too.
        blurb = _first_paragraph(body)
        if blurb:
            description = f"{description} - {blurb}" if description else blurb

    try:
        st = skill_md.stat()
        mtime, = (st.st_mtime,)
    except OSError:
        mtime = 0.0

    digest_src = f"{name}|{description}|{body[:4000]}".encode("utf-8", "replace")
    return Skill(
        name=name,
        description=description,
        tags=_as_list(fm.get("tags") or fm.get("tag") or fm.get("keywords")),
        category=str(fm.get("category") or "").strip(),
        source=str(fm.get("source") or "").strip(),
        risk=str(fm.get("risk") or "").strip(),
        path=str(skill_md),
        root=str(root),
        body=body,
        tools=_as_list(fm.get("tools") or fm.get("allowed-tools") or fm.get("mcp")),
        content_hash=hashlib.sha1(digest_src).hexdigest(),
        mtime=mtime,
    )


def iter_skill_paths(root: Path):
    """Yield skill files recursively while pruning hidden and generated trees."""
    if not root.is_dir():
        return
    root = root.resolve()
    for current, dirs, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        depth = len(current_path.relative_to(root).parts)
        dirs[:] = sorted(
            name for name in dirs
            if not name.startswith(".")
            and name not in SKIP_DIRS
            and not (current_path / name).is_symlink()
        ) if depth < MAX_SKILL_DEPTH else []
        for filename in SKILL_FILENAMES:
            if filename in filenames:
                yield current_path / filename
                break


def discover(root: Path) -> list[Skill]:
    """Find SKILL.md files up to eight folders below a configured skill root."""
    found: list[Skill] = []
    for path in iter_skill_paths(root):
        skill = load_skill(path, root)
        if skill:
            found.append(skill)
    return found


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.executescript(FTS_SCHEMA)
    conn.commit()


def build_index(verbose: bool = True) -> dict:
    """Full rebuild. Returns a summary dict."""
    started = time.time()
    conn = connect()
    init_db(conn)

    roots = config.skill_roots()
    fingerprint = source_fingerprint(roots)
    existing_roots = [r for r in roots if r.is_dir()]
    missing = [str(r) for r in roots if not r.is_dir()]

    seen: dict[str, Skill] = {}
    duplicates = 0
    per_root: dict[str, int] = {}

    for root in existing_roots:
        skills = discover(root)
        per_root[str(root)] = len(skills)
        for s in skills:
            # Dedupe by name + content, keeping the first (highest priority) root.
            key = f"{s.name.lower()}::{s.content_hash}"
            if key in seen:
                duplicates += 1
                continue
            seen[key] = s

    conn.execute("DELETE FROM skills")
    conn.execute("DELETE FROM skills_fts")

    rows = []
    for s in seen.values():
        rows.append(
            (
                s.name,
                s.description,
                s.tags_str,
                s.category,
                s.source,
                s.risk,
                s.path,
                s.root,
                s.body[:20000],
                " ".join(s.tools),
                s.content_hash,
                s.mtime,
            )
        )

    conn.executemany(
        """INSERT INTO skills
           (name, description, tags, category, source, risk, path, root, body, tools, content_hash, mtime)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )

    conn.execute(
        """INSERT INTO skills_fts (rowid, name, description, tags, category, source, body)
           SELECT id, name, description, tags, category, source, body FROM skills"""
    )

    conn.execute(
        "INSERT OR REPLACE INTO meta (k, v) VALUES ('built_at', ?)",
        (str(started),),
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta (k, v) VALUES ('roots', ?)",
        (json.dumps(per_root),),
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta (k, v) VALUES ('index_version', ?)",
        (str(INDEX_VERSION),),
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta (k, v) VALUES ('source_fingerprint', ?)",
        (fingerprint,),
    )
    conn.commit()

    total = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
    conn.close()

    summary = {
        "indexed": total,
        "duplicates_skipped": duplicates,
        "roots_scanned": per_root,
        "roots_missing": missing,
        "seconds": round(time.time() - started, 1),
        "db": str(config.db_path()),
    }
    if verbose:
        print(f"Indexed {total} skills in {summary['seconds']}s "
              f"({duplicates} duplicates skipped)")
        for root, n in per_root.items():
            print(f"  {n:5d}  {root}")
    return summary


def is_stale(conn: sqlite3.Connection) -> bool:
    try:
        built = float(conn.execute(
            "SELECT v FROM meta WHERE k='built_at'").fetchone()[0])
    except (TypeError, IndexError):
        return True

    # An index written by an older parser is wrong even if no file changed.
    try:
        stored_version = int(conn.execute(
            "SELECT v FROM meta WHERE k='index_version'").fetchone()[0])
    except (TypeError, IndexError, ValueError):
        return True
    if stored_version != INDEX_VERSION:
        return True

    try:
        old_fingerprint = conn.execute(
            "SELECT v FROM meta WHERE k='source_fingerprint'"
        ).fetchone()[0]
    except (TypeError, IndexError):
        return True
    return old_fingerprint != source_fingerprint(config.skill_roots())


def source_fingerprint(roots: list[Path]) -> str:
    """Hash the one-level skill-file manifest without reading skill contents.

    This catches newly installed, edited, and removed skills on the next search.
    Metadata checks keep the hot MCP path much cheaper than reparsing every file.
    """
    records: list[str] = []
    for root in roots:
        if not root.is_dir():
            records.append(f"root-missing:{root.resolve()}")
            continue
        for path in iter_skill_paths(root):
            try:
                stat = path.stat()
            except OSError:
                continue
            records.append(f"{path.resolve()}\0{stat.st_mtime_ns}\0{stat.st_size}")

    payload = "\n".join(sorted(records)).encode("utf-8", "surrogatepass")
    return hashlib.sha256(payload).hexdigest()


def count() -> int:
    try:
        conn = connect()
        n = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
        conn.close()
        return n
    except sqlite3.Error:
        return 0
