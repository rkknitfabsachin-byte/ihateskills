"""Ranking: FTS5 BM25 first pass, optional LLM rerank second pass."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from . import config, index

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "so", "to", "of",
    "in", "on", "at", "by", "for", "with", "about", "as", "is", "are", "was",
    "were", "be", "been", "being", "do", "does", "did", "have", "has", "had",
    "i", "me", "my", "we", "our", "you", "your", "it", "its", "this", "that",
    "these", "those", "can", "could", "should", "would", "will", "shall", "may",
    "might", "must", "not", "no", "nor", "from", "into", "up", "down", "out",
    "over", "under", "again", "very", "just", "also", "how", "what", "when",
    "where", "which", "who", "whom", "why", "want", "wants", "need", "needs",
    "help", "helps", "using", "use", "used", "make", "makes", "made", "get",
    "gets", "got", "like", "some", "any", "all", "each", "every", "more",
    "most", "other", "such", "only", "own", "same", "too", "now", "new",
    "best", "good", "better", "please", "thing", "things", "way", "ways",
    "something", "anything", "tool", "tools", "should", "am", "let", "lets",
}

RISK_ORDER = {"safe": 0, "low": 1, "unknown": 2, "medium": 3, "high": 4, "critical": 5}


@dataclass
class Hit:
    name: str
    description: str
    path: str
    root: str
    tags: str = ""
    category: str = ""
    source: str = ""
    risk: str = ""
    score: float = 0.0
    reason: str = ""
    body_len: int = 0
    hint: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "risk": self.risk or "unknown",
            "score": round(self.score, 3),
            "reason": self.reason,
            "tags": self.tags,
            "category": self.category,
            "source": self.source,
        }


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9+\-.#]{1,}", text.lower())
    out: list[str] = []
    for w in words:
        w = w.strip("-.")
        if len(w) < 2 or w in STOPWORDS:
            continue
        out.append(w)
    return out


def _fts_query(tokens: list[str]) -> str:
    """OR the terms for recall; BM25 column weights handle precision."""
    safe = []
    for t in tokens:
        t = t.replace('"', "")
        if t:
            safe.append(f'"{t}"')
    return " OR ".join(safe)


def local_reason(hit: "Hit", prompt_terms: set[str]) -> str:
    """A one-line 'why this skill' without needing an LLM."""
    if not prompt_terms:
        return ""

    name_terms = set(tokenize(hit.name.replace("-", " ").replace("_", " ")))
    desc_terms = set(tokenize(hit.description))
    tag_terms = set(tokenize(hit.tags))

    shared: list[tuple[int, str]] = []
    for term in prompt_terms:
        weight = 0
        if term in name_terms:
            weight += 4
        if term in tag_terms:
            weight += 2
        if term in desc_terms:
            weight += 1
        if weight:
            shared.append((weight, term))

    if shared:
        shared.sort(key=lambda x: (-x[0], x[1]))
        words = [w for _, w in shared[:3]]
        return "matches: " + ", ".join(words)

    # No signal in the metadata - some skills ship a boilerplate description and
    # keep the real content in the body. Say so plainly instead of inventing a
    # reason, so the agent knows this is a weaker match.
    if hit.hint:
        body_terms = set(tokenize(hit.hint))
        overlap = sorted(prompt_terms & body_terms)
        if overlap:
            return "content mentions: " + ", ".join(overlap[:3])
    return ""


def search_local(prompt: str, limit: int = 8, include_risk: bool = True) -> list[Hit]:
    tokens = tokenize(prompt)
    conn = index.connect()
    try:
        index.init_db(conn)
        hits: list[Hit] = []

        if tokens:
            expr = _fts_query(tokens)
            try:
                rows = conn.execute(
                    f"""SELECT s.id, s.name, s.description, s.path, s.root, s.tags,
                               s.category, s.source, s.risk, LENGTH(s.body) AS blen,
                               SUBSTR(s.body, 1, 2000) AS hint,
                               bm25(skills_fts, {','.join(str(w) for w in index.BM25_WEIGHTS)}) AS rank
                        FROM skills_fts
                        JOIN skills s ON s.id = skills_fts.rowid
                        WHERE skills_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?""",
                    (expr, max(limit * 6, 60)),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []

            if not rows:
                # Substring fallback for partial / unusual terms.
                like_terms = [f"%{t}%" for t in tokens[:6]]
                clauses = " OR ".join(
                    ["LOWER(name) LIKE ? OR LOWER(description) LIKE ?" for _ in like_terms]
                )
                params: list = []
                for lt in like_terms:
                    params.extend([lt, lt])
                rows = conn.execute(
                    f"""SELECT id, name, description, path, root, tags, category,
                               source, risk, LENGTH(body) AS blen,
                               SUBSTR(body, 1, 2000) AS hint, 0.0 AS rank
                        FROM skills WHERE {clauses} LIMIT ?""",
                    (*params, max(limit * 6, 60)),
                ).fetchall()

            for r in rows:
                # bm25 is negative; flip to a positive score.
                score = -float(r["rank"]) if r["rank"] is not None else 0.0
                if score <= 0:
                    score = 0.01
                hits.append(Hit(
                    name=r["name"],
                    description=r["description"] or "",
                    path=r["path"],
                    root=r["root"] or "",
                    tags=r["tags"] or "",
                    category=r["category"] or "",
                    source=r["source"] or "",
                    risk=r["risk"] or "",
                    score=score,
                    body_len=r["blen"] or 0,
                    hint=r["hint"] or "",
                ))

        if not hits:
            # Last resort: most recently added skills.
            rows = conn.execute(
                """SELECT name, description, path, root, tags, category, source,
                          risk, LENGTH(body) AS blen, SUBSTR(body, 1, 2000) AS hint
                   FROM skills ORDER BY mtime DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            for r in rows:
                hits.append(Hit(
                    name=r["name"], description=r["description"] or "",
                    path=r["path"], root=r["root"] or "", tags=r["tags"] or "",
                    category=r["category"] or "", source=r["source"] or "",
                    risk=r["risk"] or "", score=0.0, body_len=r["blen"] or 0,
                    hint=r["hint"] or "",
                ))
    finally:
        conn.close()

    # Light adjustments on top of BM25.
    prompt_lower = prompt.lower()
    prompt_terms = set(tokens)
    for h in hits:
        if h.name.lower() in prompt_lower:
            h.score *= 1.6
        if h.category and h.category.lower() in prompt_lower:
            h.score *= 1.15
        h.reason = local_reason(h, prompt_terms)

    if include_risk:
        hits.sort(
            key=lambda h: (
                -h.score,
                RISK_ORDER.get(h.risk.lower(), 2),
            )
        )
    else:
        hits.sort(key=lambda h: -h.score)

    # Collapse near-duplicate skills (same description under a different name),
    # keeping the best-scoring copy so two slots aren't wasted on one skill.
    deduped: list[Hit] = []
    seen_desc: set[str] = set()
    for h in hits:
        sig = " ".join((h.description or "").lower().split())[:180]
        if sig and sig in seen_desc:
            continue
        if sig:
            seen_desc.add(sig)
        deduped.append(h)

    # A match on name/description/tags is evidence. A word that happens to occur
    # somewhere in a 20k-character body is a hint. Keep the two apart so a
    # long-winded skill cannot outrank a skill that is actually about the task,
    # and only fall back to hints when the real matches run out.
    strong = [h for h in deduped if h.reason.startswith("matches:")]
    weak = [h for h in deduped if h.reason.startswith("content mentions:")]
    return (strong + weak)[: max(limit * 3, 30)]


def rerank(prompt: str, hits: list[Hit], limit: int, provider: dict) -> tuple[list[Hit], bool]:
    """Ask the configured model to pick and explain the best few skills.

    Returns (hits, ok) where ok=False means the model was unreachable or gave
    nothing usable, and the caller should report local ranking.
    """
    from . import llm

    candidates = hits[: min(len(hits), 30)]
    lines = []
    for i, h in enumerate(candidates, 1):
        desc = (h.description or "")[:260].replace("\n", " ")
        lines.append(f"{i}. {h.name} - {desc}")

    system = (
        "You rank agent skills for a coding assistant. Given a user request and "
        "candidate skills, choose the ones that genuinely fit. "
        "Return ONLY JSON: {\"picks\":[{\"i\":<index>,\"reason\":\"<12 words max>\"}]}. "
        "Pick at most the requested number. If nothing fits, return {\"picks\":[]}."
    )
    user = (
        f"User request:\n{prompt}\n\n"
        f"Candidates:\n" + "\n".join(lines) + f"\n\nPick at most {limit}."
    )

    try:
        raw = llm.chat(provider, system, user, max_tokens=400)
    except Exception:
        return hits[:limit], False

    import json

    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()

    try:
        data = json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return hits[:limit], False
        try:
            data = json.loads(m.group(0))
        except Exception:
            return hits[:limit], False

    picks = data.get("picks") or []
    out: list[Hit] = []
    used: set[int] = set()

    for p in picks:
        try:
            idx = int(p.get("i")) - 1
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(candidates) or idx in used:
            continue
        used.add(idx)
        h = candidates[idx]
        h.reason = str(p.get("reason", "")).strip()[:160]
        out.append(h)
        if len(out) >= limit:
            break

    if not out:
        # Model declined to pick anything; fall back to the BM25 order.
        return hits[:limit], False
    return out, True


def find(prompt: str, limit: int = 12, rerank_enabled: bool = False) -> dict:
    """Main entry: prompt in, ranked skills out."""
    conn = index.connect()
    try:
        index.init_db(conn)
        total = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
        stale = index.is_stale(conn) if total else True
    finally:
        conn.close()

    rebuilt = False
    if total == 0 or stale:
        index.build_index(verbose=False)
        rebuilt = True

    hits = search_local(prompt, limit=max(limit, 8))
    # The default path is local-only. Avoid even resolving or unwrapping
    # provider credentials unless the caller explicitly opts into reranking.
    providers = config.resolve_providers() if rerank_enabled else {
        "providers": [], "rerank_enabled": False, "note": None,
    }

    mode = "local"
    if rerank_enabled and providers["rerank_enabled"] and providers["providers"]:
        # Walk the providers in priority order: if one is out of credit, the
        # wrong model, or answers something unparseable, the next one tries.
        for prov in config.ordered_providers(providers["providers"]):
            ranked, ok = rerank(prompt, hits, limit, prov)
            if ok:
                hits = ranked
                mode = f"rerank:{prov['name']}:{prov['model']}"
                break
        else:
            # Results are still the local ranking - say so instead of
            # pretending a model answered.
            mode = "local (rerank unavailable)"
    else:
        hits = hits[:limit]

    return {
        "query": prompt,
        "mode": mode,
        "rebuilt": rebuilt,
        "results": [h.to_dict() for h in hits],
    }


# --------------------------------------------------------------------------
# Usage log - the part that becomes the moat
# --------------------------------------------------------------------------
def log_usage(prompt: str, returned: list[str], repo: str = "",
              chosen: str = "", helpful: bool | None = None,
              note: str = "", source: str = "mcp") -> int:
    import json
    import time

    conn = index.connect()
    try:
        index.init_db(conn)
        cur = conn.execute(
            """INSERT INTO usage (ts, prompt, repo, returned, chosen, helpful, note, source)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                time.time(), prompt, repo, json.dumps(returned),
                chosen, None if helpful is None else int(helpful), note, source,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def usage_stats(days: int = 30) -> dict:
    import json
    import time

    conn = index.connect()
    try:
        index.init_db(conn)
        since = time.time() - days * 86400
        rows = conn.execute(
            """SELECT prompt, returned, chosen, helpful, ts
               FROM usage WHERE ts >= ? ORDER BY ts DESC""",
            (since,),
        ).fetchall()
    finally:
        conn.close()

    total = len(rows)
    helped = sum(1 for r in rows if r["helpful"] == 1)
    hurt = sum(1 for r in rows if r["helpful"] == 0)
    counts: dict[str, int] = {}
    for r in rows:
        try:
            for name in json.loads(r["returned"] or "[]"):
                counts[name] = counts.get(name, 0) + 1
        except Exception:
            pass

    top = sorted(counts.items(), key=lambda kv: -kv[1])[:15]
    return {
        "window_days": days,
        "searches": total,
        "marked_helpful": helped,
        "marked_unhelpful": hurt,
        "top_skills": [{"name": n, "times": c} for n, c in top],
    }
