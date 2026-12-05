"""Configuration, paths and AI-provider resolution for SkillFinder."""
from __future__ import annotations

import json
import hashlib
import os
import platform
from pathlib import Path

from . import oskeys

APP_NAME = "skillfinder"
DB_VERSION = 3

HOME = Path.home()
IS_WIN = platform.system() == "Windows"


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
def data_dir() -> Path:
    """Where SkillFinder keeps its own database and config."""
    env = os.environ.get("SKILLFINDER_HOME")
    if env:
        d = Path(env)
    elif IS_WIN:
        base = os.environ.get("APPDATA") or str(HOME / "AppData" / "Roaming")
        d = Path(base) / "SkillFinder"
    else:
        d = HOME / ".skillfinder"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    """Return a separate index database for the active workspace."""
    root = workspace_root()
    identity = os.path.normcase(str(root)).encode("utf-8", "replace")
    namespace = hashlib.sha256(identity).hexdigest()[:16]
    path = data_dir() / "projects" / namespace / "skills.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def workspace_root() -> Path:
    """Resolve the workspace passed by an IDE, or the current directory."""
    explicit = os.environ.get("SKILLFINDER_PROJECT_ROOT", "").strip()
    root = Path(explicit).expanduser() if explicit else Path.cwd()
    try:
        return root.resolve()
    except OSError:
        return root.absolute()


def providers_path() -> Path:
    return data_dir() / "providers.json"


def log_path() -> Path:
    return data_dir() / "skillfinder.log"


def openbot_appdata() -> Path:
    if IS_WIN:
        base = os.environ.get("APPDATA") or str(HOME / "AppData" / "Roaming")
        return Path(base) / "OpenBot"
    return HOME / ".config" / "OpenBot"


# --------------------------------------------------------------------------
# Skill roots
# --------------------------------------------------------------------------
def default_skill_roots() -> list[Path]:
    """Every place on this machine that may hold SKILL.md folders, best first."""
    roots: list[Path] = []

    def add(p: Path | str) -> None:
        p = Path(p)
        if p not in roots:
            roots.append(p)

    # Project-local skills win (most specific). Antigravity defaults to
    # .agents/skills and keeps .agent/skills as a compatibility location.
    project = workspace_root()
    add(project / ".agents" / "skills")
    add(project / ".agent" / "skills")
    add(project / "skills")
    add(project / ".claude" / "skills")
    add(project / ".codex" / "skills")
    add(project / ".gemini" / "config" / "skills")

    # User-wide agent skill folders.
    add(HOME / ".agents" / "skills")
    add(HOME / ".claude" / "skills")
    add(HOME / ".codex" / "skills")
    add(HOME / ".gemini" / "config" / "skills")
    add(HOME / ".config" / "opencode" / "skills")
    add(HOME / ".opencode" / "skills")
    add(HOME / ".grok" / "bundled" / "skills")
    add(HOME / ".cursor" / "skills")
    add(HOME / ".windsurf" / "skills")

    # OpenBot's own local skills.
    add(openbot_appdata() / "local-skills")

    return roots


def skill_roots() -> list[Path]:
    """Roots from env override, else the default discovery list."""
    env = os.environ.get("SKILLFINDER_ROOTS")
    if env:
        sep = ";" if IS_WIN else ":"
        return [Path(p) for p in env.split(sep) if p.strip()]
    return default_skill_roots()


# --------------------------------------------------------------------------
# AI provider resolution
# --------------------------------------------------------------------------
DEFAULT_MODELS = {
    "openrouter": "openrouter/free",
    "deepseek": "deepseek-chat",
    "openai": "gpt-4o-mini",
    "groq": "llama-3.3-70b-versatile",
    "mistral": "mistral-small-latest",
    "together": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    "gemini": "gemini-3.5-flash-lite",
    "local": "llama3.1",
}

DEFAULT_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "together": "https://api.together.xyz/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "local": "http://localhost:11434/v1",
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
}

# Which environment variable / OpenBot-vault entry a provider's key lives under.
KEY_VARS = {
    "openrouter": "OPENROUTER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "together": "TOGETHER_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "local": "",
    "ollama": "",
    "lmstudio": "",
}

# Friendly names for the setup wizard.
PROVIDER_CHOICES = [
    ("deepseek", "DeepSeek - cheap, fast, good at ranking"),
    ("openrouter", "OpenRouter - one key for many models (free tiers)"),
    ("openai", "OpenAI - GPT-4o mini and friends"),
    ("groq", "Groq - very fast Llama hosting"),
    ("gemini", "Google Gemini - free tier, fast, generous limits"),
    ("local", "Local server - Ollama / LM Studio / llama.cpp (no key)"),
]


def _read_secret(spec: str) -> str:
    """Resolve an api_key value that may be a literal, 'env:NAME' or 'file:PATH'."""
    spec = (spec or "").strip()
    if not spec:
        return ""
    if spec.startswith("env:"):
        return (os.environ.get(spec[4:].strip()) or "").strip()
    if spec.startswith("file:"):
        p = Path(spec[5:].strip())
        try:
            return p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""
    return spec


def _key_from_entry(entry: dict) -> str:
    """Find a usable API key in a provider entry, following indirections."""
    for field_name in ("api_key", "apiKey", "key", "token"):
        raw = entry.get(field_name)
        if isinstance(raw, str) and raw.strip():
            v = _read_secret(raw)
            if v:
                return v
    for field_name in ("key_file", "keyFile", "api_key_file"):
        raw = entry.get(field_name)
        if isinstance(raw, str) and raw.strip():
            v = _read_secret(f"file:{raw.strip()}")
            if v:
                return v
    for field_name in ("key_env", "keyEnv"):
        raw = entry.get(field_name)
        if isinstance(raw, str) and raw.strip():
            v = (os.environ.get(raw.strip()) or "").strip()
            if v:
                return v
    return ""


def _normalise(entry: dict, name: str) -> dict | None:
    """Turn a loosely-shaped provider entry into a usable one."""
    if not isinstance(entry, dict) or entry.get("disabled"):
        return None
    key = _key_from_entry(entry)
    base = entry.get("base_url") or entry.get("baseURL") or entry.get("url")
    model = entry.get("model") or entry.get("default_model")
    kind = (entry.get("type") or name or "").lower()

    if not base:
        base = DEFAULT_BASE_URLS.get(kind) or DEFAULT_BASE_URLS.get(name.lower())
    if not model:
        model = DEFAULT_MODELS.get(kind) or DEFAULT_MODELS.get(name.lower())
    if not base:
        return None

    # A local endpoint needs no key.
    is_local = any(h in base for h in ("localhost", "127.0.0.1", "0.0.0.0"))
    if not key and not is_local:
        return None

    return {
        "name": name,
        "base_url": base.rstrip("/"),
        "api_key": key or "",
        "model": model,
        "local": is_local,
        "source": entry.get("source") or "config",
    }


def _from_providers_file() -> list[dict]:
    p = providers_path()
    if not p.exists():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = raw.get("providers") if isinstance(raw, dict) else raw
    out: list[dict] = []
    if isinstance(items, dict):
        for k, v in items.items():
            n = _normalise(v, k) if isinstance(v, dict) else None
            if n:
                n["source"] = "providers.json"
                out.append(n)
    elif isinstance(items, list):
        for v in items:
            if isinstance(v, dict):
                n = _normalise(v, v.get("name", "custom"))
                if n:
                    n["source"] = "providers.json"
                    out.append(n)
    return out


def _from_env() -> list[dict]:
    out: list[dict] = []
    mapping = [(var, kind) for kind, var in KEY_VARS.items() if var]
    # Common aliases people already have exported.
    mapping += [("GOOGLE_API_KEY", "gemini"), ("GOOGLE_GENAI_API_KEY", "gemini")]
    mapping.append(("SKILLFINDER_API_KEY", "custom"))
    for env_name, kind in mapping:
        key = os.environ.get(env_name)
        if not key:
            continue
        entry = {"api_key": key, "source": "env"}
        base_env = os.environ.get(f"{kind.upper()}_BASE_URL")
        if base_env:
            entry["base_url"] = base_env
        model_env = os.environ.get(f"{kind.upper()}_MODEL")
        if model_env:
            entry["model"] = model_env
        n = _normalise(entry, kind)
        if n:
            n["source"] = "env"
            out.append(n)
    return out


# --------------------------------------------------------------------------
# OpenBot connections - the vault files OpenBot writes for its agents
# --------------------------------------------------------------------------
def openbot_key_dirs() -> list[Path]:
    """OpenBot's plaintext key folders, shared vault first, then per-agent."""
    root = openbot_appdata() / "agent-api-keys"
    dirs: list[Path] = []
    vault = root / ".vault"
    if vault.is_dir():
        dirs.append(vault)  # keys given to every agent
        try:
            for child in sorted(vault.iterdir()):
                if child.is_dir() and child.name != ".openbot-keys":
                    dirs.append(child)
        except OSError:
            pass
    if root.is_dir():
        dirs.append(root)
    return dirs


def find_openbot_key(var_name: str) -> Path | None:
    """Locate OpenBot's saved value for an env var name, if it exists."""
    for d in openbot_key_dirs():
        candidate = d / var_name
        if candidate.is_file():
            return candidate
    return None


def list_openbot_keys() -> dict[str, Path]:
    """Every key name OpenBot has saved, mapped to its file (first hit wins)."""
    found: dict[str, Path] = {}
    for d in openbot_key_dirs():
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for f in entries:
            if not f.is_file():
                continue
            name = f.name
            if not name or name.startswith("."):
                continue
            found.setdefault(name, f)
    return found


def _from_openbot_vault() -> list[dict]:
    """Reuse keys the user already saved for OpenBot (no copying, no secrets)."""
    out: list[dict] = []
    saved = list_openbot_keys()
    for kind, var in KEY_VARS.items():
        if not var or var not in saved:
            continue
        entry: dict = {"key_file": str(saved[var]), "source": "openbot-vault"}
        for env_name in (f"SKILLFINDER_{kind.upper()}_BASE_URL", f"{kind.upper()}_BASE_URL"):
            if os.environ.get(env_name):
                entry["base_url"] = os.environ[env_name]
                break
        for env_name in (f"SKILLFINDER_{kind.upper()}_MODEL", f"{kind.upper()}_MODEL"):
            if os.environ.get(env_name):
                entry["model"] = os.environ[env_name]
                break
        n = _normalise(entry, kind)
        if n:
            out.append(n)
    return out


def _openbot_credential(app_dir: Path, value) -> dict | None:
    """Turn one stored OpenBot credential into a provider entry, if possible.

    Values are usually Electron safeStorage strings, which we unwrap in memory
    so the key is never copied anywhere. Plain dicts and plaintext strings are
    accepted too, for older OpenBot builds.
    """
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    decrypted = oskeys.decrypt(app_dir, text)
    if decrypted:
        if decrypted.lstrip().startswith("{"):
            try:
                parsed = json.loads(decrypted)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                return parsed
        return {"api_key": decrypted}
    return None


def _from_openbot() -> tuple[list[dict], str | None]:
    """Reuse the AI providers OpenBot is already connected to.

    The keys live in ``openbot-provider-credentials-v1.json`` as Electron
    safeStorage blobs. ``sf.oskeys`` unwraps them using Windows DPAPI plus
    AES-GCM from the OS, in memory only - nothing is written to disk or shown.
    """
    app_dir = openbot_appdata()
    cred_file = app_dir / "openbot-provider-credentials-v1.json"
    if not cred_file.exists():
        return [], None
    try:
        raw = json.loads(cred_file.read_text(encoding="utf-8"))
    except Exception:
        return [], None

    creds = raw.get("credentials") or {}
    out: list[dict] = []
    locked: list[str] = []

    for name, value in creds.items():
        entry = _openbot_credential(app_dir, value)
        if entry is None:
            locked.append(name)
            continue
        n = _normalise(entry, name)
        if n:
            n["source"] = "openbot"
            out.append(n)
        else:
            locked.append(name)

    note = None
    if locked:
        note = (
            "OpenBot has these AI providers connected but their keys could not "
            "be unlocked here (" + ", ".join(sorted(locked)) + ") - Windows "
            "usually means OpenBot was set up under a different user account. "
            "Run `skillfind providers import-openbot` or `skillfind providers "
            "setup` to add a key of your own."
        )
    return out, note


def resolve_providers() -> dict:
    """Layered lookup: env > SkillFinder providers.json > OpenBot keys > OpenBot config.

    Returns {"providers": [...], "note": str|None, "rerank_enabled": bool}
    """
    notes: list[str] = []

    env_providers = _from_env()
    file_providers = _from_providers_file()
    vault_providers = _from_openbot_vault()
    openbot_providers, openbot_note = _from_openbot()
    if openbot_note:
        notes.append(openbot_note)

    ordered: list[dict] = []
    seen: set[str] = set()
    for group in (env_providers, file_providers, vault_providers, openbot_providers):
        for p in group:
            if p["name"] in seen:
                continue
            seen.add(p["name"])
            ordered.append(p)

    # A configured API key is not consent to send prompts to a third party.
    # External reranking is off unless the user explicitly opts in.
    rerank_enabled = rerank_opted_in()

    if not ordered:
        if openbot_note:
            notes.append("Using local keyword ranking for now.")
        else:
            notes.append(
                "No AI provider found - using local keyword ranking only "
                "(still fully functional). Run `skillfind providers setup` to add one."
            )

    return {
        "providers": ordered,
        "note": " ".join(notes) if notes else None,
        "rerank_enabled": rerank_enabled and bool(ordered),
    }


def rerank_opted_in() -> bool:
    """Whether the user explicitly enabled external reranking."""
    return os.environ.get("SKILLFINDER_RERANK", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def ordered_providers(providers: list[dict]) -> list[dict]:
    """Every provider, with the preferred one first."""
    preferred = os.environ.get("SKILLFINDER_PROVIDER", "").strip().lower()
    if not preferred:
        return list(providers)
    first = [p for p in providers if p["name"].lower() == preferred]
    rest = [p for p in providers if p["name"].lower() != preferred]
    return first + rest


def active_provider(providers: list[dict]) -> dict | None:
    """The provider that will be used for LLM rerank."""
    ordered = ordered_providers(providers)
    return ordered[0] if ordered else None


# --------------------------------------------------------------------------
# Writing the provider file
# --------------------------------------------------------------------------
def load_providers_doc() -> dict:
    p = providers_path()
    if p.exists():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                doc.setdefault("providers", {})
                return doc
        except Exception:
            pass
    return {"version": 2, "providers": {}}


def write_providers(doc: dict) -> Path:
    """Write providers.json owner-readable only (it may hold an API key)."""
    p = providers_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    doc.setdefault("version", 2)
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def keys_dir() -> Path:
    """Where SkillFinder keeps keys it was given directly, one file each."""
    d = data_dir() / "keys"
    d.mkdir(parents=True, exist_ok=True)
    return d


def store_key(name: str, key: str) -> Path:
    """Write a key to its own owner-readable file instead of providers.json."""
    p = keys_dir() / f"{name.lower().strip()}.key"
    p.write_text(key.strip(), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def save_provider(name: str, entry: dict, *, use_file_keys: bool = True) -> Path:
    """Add or replace one provider, never storing a secret if a file will do."""
    doc = load_providers_doc()
    clean = {k: v for k, v in entry.items() if v not in (None, "")}
    doc["providers"][name] = clean
    if doc["providers"]:
        doc["default"] = doc.get("default") or name
    return write_providers(doc)


def remove_provider(name: str) -> bool:
    doc = load_providers_doc()
    if name not in doc.get("providers", {}):
        return False
    del doc["providers"][name]
    if doc.get("default") == name:
        doc["default"] = next(iter(doc["providers"]), "")
    write_providers(doc)
    return True


def default_model(name: str) -> str:
    return DEFAULT_MODELS.get(name.lower(), "")


def default_base_url(name: str) -> str:
    return DEFAULT_BASE_URLS.get(name.lower(), "")
