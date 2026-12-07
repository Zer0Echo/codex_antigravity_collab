#!/usr/bin/env python3
"""Zero-dependency Hardened Hybrid Sync/Async MCP Stdio Bridge for OpenAI Codex CLI (v1.3.0).

Exposes Codex CLI (`codex exec`, `codex exec resume`, `codex exec review`) as an
MCP server for Google Antigravity (Gemini) using Python 3.9+ standard library only.
"""

from __future__ import annotations

import collections
import fcntl
import glob
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

SERVER_NAME = "codex-collab-bridge"
SERVER_VERSION = "2.0.0"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
UI_RESOURCE_URI = "ui://codex-collab/co-console.html"
UI_RESOURCE_MIME = "text/html;profile=mcp-app"
UI_HTML_PATH = PLUGIN_ROOT / "ui" / "co_console.html"

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
FALLBACK_PROTOCOL_VERSION = "2025-03-26"

VALID_SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
VALID_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
VALID_SPEEDS = ("inherit", "standard", "fast", "ultrafast")
VALID_PROVIDERS = (
    "codex_login",
    "deepseek",
    "openrouter",
    "openai_api",
    "ollama",
    "lmstudio",
    "custom",
)
PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "codex_login": {
        "id": "codex_login",
        "codex_key": "openai",
        "label": "Codex Login",
        "subtitle": "ChatGPT subscription or native ~/.codex auth",
        "default_base_url": "",
        "default_model": "gpt-6.2-astra",
        "suggested_models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-astra", "gpt-6.1-sol"],
        "default_effort": "max",
        "requires_auth": False,
        "supports_fast_tier": True,
        "export_env_key": "OPENAI_API_KEY",
        "fallback_env_keys": ("CODEX_API_KEY", "OPENAI_API_KEY"),
    },
    "deepseek": {
        "id": "deepseek",
        "codex_key": "co_deepseek",
        "label": "DeepSeek",
        "subtitle": "Official DeepSeek Responses API",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-v4-pro",
        "suggested_models": ["deepseek-v4-pro", "deepseek-flash"],
        "default_effort": "high",
        "requires_auth": True,
        "supports_fast_tier": False,
        "export_env_key": "DEEPSEEK_API_KEY",
        "fallback_env_keys": ("DEEPSEEK_API_KEY",),
    },
    "openrouter": {
        "id": "openrouter",
        "codex_key": "co_openrouter",
        "label": "OpenRouter",
        "subtitle": "DeepSeek, Claude, Qwen & 200+ models via /v1/responses",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "deepseek/deepseek-r1",
        "suggested_models": [
            "deepseek/deepseek-r1",
            "deepseek/deepseek-chat-v3.1",
            "anthropic/claude-sonnet-4.6",
            "qwen/qwen3-coder",
        ],
        "default_effort": "high",
        "requires_auth": True,
        "supports_fast_tier": False,
        "export_env_key": "OPENROUTER_API_KEY",
        "fallback_env_keys": ("OPENROUTER_API_KEY",),
    },
    "openai_api": {
        "id": "openai_api",
        "codex_key": "co_openai_api",
        "label": "OpenAI API",
        "subtitle": "Pay-per-token OpenAI Platform API key",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-6.2-astra",
        "suggested_models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-astra", "gpt-6.1-sol"],
        "default_effort": "max",
        "requires_auth": True,
        "supports_fast_tier": True,
        "export_env_key": "OPENAI_API_KEY",
        "fallback_env_keys": ("CODEX_API_KEY", "OPENAI_API_KEY"),
    },
    "ollama": {
        "id": "ollama",
        "codex_key": "co_ollama",
        "label": "Ollama",
        "subtitle": "Local open-weights models (no subscription required)",
        "default_base_url": "http://localhost:11434/v1",
        "default_model": "qwen3-coder",
        "suggested_models": ["qwen3-coder", "deepseek-r1", "qwen2.5-coder", "llama3.3"],
        "default_effort": "none",
        "requires_auth": False,
        "supports_fast_tier": False,
        "export_env_key": "OLLAMA_API_KEY",
        "fallback_env_keys": ("OLLAMA_API_KEY",),
    },
    "lmstudio": {
        "id": "lmstudio",
        "codex_key": "co_lmstudio",
        "label": "LM Studio",
        "subtitle": "Local desktop model server (localhost:1234)",
        "default_base_url": "http://localhost:1234/v1",
        "default_model": "qwen2.5-coder-32b-instruct",
        "suggested_models": ["qwen2.5-coder-32b-instruct", "deepseek-r1-distill-qwen-32b"],
        "default_effort": "none",
        "requires_auth": False,
        "supports_fast_tier": False,
        "export_env_key": "LMSTUDIO_API_KEY",
        "fallback_env_keys": ("LMSTUDIO_API_KEY",),
    },
    "custom": {
        "id": "custom",
        "codex_key": "co_custom",
        "label": "Custom URL",
        "subtitle": "Any /v1/responses gateway (LiteLLM, vLLM, SGLang, proxy)",
        "default_base_url": "http://localhost:8000/v1",
        "default_model": "",
        "suggested_models": [],
        "default_effort": "medium",
        "requires_auth": False,
        "supports_fast_tier": False,
        "export_env_key": "CUSTOM_LLM_API_KEY",
        "fallback_env_keys": ("CUSTOM_LLM_API_KEY", "CO_CUSTOM_API_KEY"),
    },
}
SPEED_ALIASES: Dict[str, str] = {
    "inherit": "inherit",
    "auto": "inherit",
    "standard": "standard",
    "default": "standard",
    "fast": "fast",
    "priority": "fast",
    "ultrafast": "ultrafast",
}
SPEED_TO_SERVICE_TIER: Dict[str, str] = {
    "standard": "default",
    "fast": "priority",
    "ultrafast": "ultrafast",
}
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "exited_unknown")
DEFINITIVE_TERMINAL_STATUSES = ("completed", "failed", "cancelled")

KNOWN_JOB_FILES: Set[str] = {
    "meta.json",
    ".meta.lock",
    "prompt.txt",
    "events.jsonl",
    "stderr.log",
    "last_message.md",
    "output_schema.json",
}
KNOWN_STATE_FILES: Set[str] = {
    "threads.json",
    ".threads.json.lock",
    "requests.json",
    ".requests.json.lock",
    "ui_prefs.json",
    ".ui_prefs.json.lock",
    "provider_secrets.json",
    ".provider_secrets.json.lock",
    ".provider_config.lock",
    "attribution.json",
    ".attribution.json.lock",
}
ALLOWED_REVIEW_KEYS: Set[str] = {
    "cwd",
    "scope",
    "base_branch",
    "commit_sha",
    "title",
    "prompt",
    "effort",
    "model",
    "provider",
    "fast",
    "speed",
    "ephemeral",
    "wait_seconds",
    "request_id",
    "conversation_id",
}

DEFAULT_WAIT_SECONDS = 110
MAX_WAIT_SECONDS = 150
CLIENT_DEADLINE_SECONDS = 175.0
DELIVERY_RESERVE_SECONDS = 5.0
MAX_INLINE_OUTPUT_CHARS = 60000
MAX_CONCURRENT_RUNNING = 8
MAX_TRACKED_THREADS = 500
MAX_FILE_CHANGES = 200

JOB_ID_RE = re.compile(r"^[a-z]+-\d{8}-\d{6}-[0-9a-f]{6,32}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MODEL_SLUG_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")
HEADER_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
WORKTREE_PATH_RE = re.compile(r"(/[^\s\"'`]+/worktrees/[^\s\"'`]+)")

DEFAULT_STATE_DIR = Path(os.path.expanduser("~/.gemini/codex-collab-jobs")).resolve()
STATE_DIR = Path(
    os.environ.get(
        "CODEX_BRIDGE_STATE_DIR",
        str(DEFAULT_STATE_DIR),
    )
).resolve()

STDOUT_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()
META_LOCK = threading.Lock()
REGISTRY_LOCK = threading.RLock()
CANCELLED_REQ_LOCK = threading.Lock()

RESERVED_LAUNCH_SLOTS = 0


class RequestWaitContext:
    """Tracks an in-flight MCP request so `notifications/cancelled` can wake waiters early."""

    def __init__(self, req_id: Any, started_mono: float):
        self.req_id = req_id
        self.started_mono = started_mono
        self.cancel_event = threading.Event()


class LiveJob:
    """In-memory handle for a child Codex process owned by this bridge instance."""

    def __init__(self, job_id: str, proc: subprocess.Popen[bytes], done_event: threading.Event):
        self.job_id = job_id
        self.proc = proc
        self.done_event = done_event
        self.signal_lock = threading.Lock()
        self.waiters = 0
        self.cancel_requested = False
        self.published_thread_id: Optional[str] = None
        self.final_snapshot: Optional[Dict[str, Any]] = None


LIVE_JOBS: Dict[str, LiveJob] = {}
IN_FLIGHT_REQUESTS: Dict[str, RequestWaitContext] = {}


def log_err(msg: str) -> None:
    try:
        sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Private Filesystem & Locking Primitives
# ---------------------------------------------------------------------------

def ensure_private_dir(path: Path, verify_state_root: bool = False) -> None:
    if path.is_symlink():
        raise RuntimeError(f"Refusing symlinked state directory: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    if verify_state_root:
        st = path.stat()
        if st.st_uid != os.geteuid():
            raise RuntimeError(f"State directory {path} is not owned by current user (uid={os.geteuid()})")
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise RuntimeError(f"State directory {path} has insecure permissions: {oct(stat.S_IMODE(st.st_mode))}")


def tighten_existing_state_permissions() -> None:
    """Restrict permissions strictly on bridge-owned artifacts inside STATE_DIR."""
    ensure_private_dir(STATE_DIR, verify_state_root=True)
    for entry in STATE_DIR.iterdir():
        if entry.is_symlink():
            continue
        if entry.is_dir() and JOB_ID_RE.match(entry.name):
            try:
                os.chmod(entry, 0o700)
            except OSError:
                pass
            for child in entry.iterdir():
                if child.is_file() and not child.is_symlink() and child.name in KNOWN_JOB_FILES:
                    try:
                        os.chmod(child, 0o600)
                    except OSError:
                        pass
        elif entry.is_file() and entry.name in KNOWN_STATE_FILES:
            try:
                os.chmod(entry, 0o600)
            except OSError:
                pass


def write_private_text(path: Path, content: str) -> None:
    ensure_private_dir(path.parent)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def read_json_optional(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def read_json_strict_if_exists(path: Path) -> Dict[str, Any]:
    """Return `{}` only when `path` does not exist; raise if an existing file is corrupt/unreadable."""
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise RuntimeError(f"Expected JSON object in {path}")
    return obj


def with_file_lock(lock_path: Path, fn: Callable[[], Any]) -> Any:
    ensure_private_dir(lock_path.parent)
    if lock_path.is_symlink():
        raise RuntimeError(f"Refusing symlinked lock file: {lock_path}")
    open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(lock_path), open_flags, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError(f"Refusing non-regular lock file: {lock_path}")
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def update_job_meta(job_dir: Path, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    meta_path = job_dir / "meta.json"
    lock_path = job_dir / ".meta.lock"

    def _locked() -> Dict[str, Any]:
        cur = read_json_optional(meta_path) or {}
        mutator(cur)
        atomic_write_json(meta_path, cur)
        return cur

    with META_LOCK:
        return with_file_lock(lock_path, _locked)


# ---------------------------------------------------------------------------
# Configuration & Secret Dotenv Loading
# ---------------------------------------------------------------------------

def parse_dotenv_file(path: Path) -> Dict[str, str]:
    """Parse standard KEY=VALUE lines (supporting single/double quotes and inline `#` comments)."""
    if not path.exists():
        return {}
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Refusing non-regular dotenv file: {path}")

    text = path.read_text(encoding="utf-8")
    out: Dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            raise ValueError(f"Invalid dotenv syntax in {path}:{lineno}")
        k, rhs = line.split("=", 1)
        k = k.strip()
        if not ENV_KEY_RE.match(k):
            raise ValueError(f"Invalid dotenv variable name '{k}' in {path}:{lineno}")
        rhs = rhs.strip()
        if not rhs:
            out[k] = ""
            continue
        if rhs[0] in ("'", '"'):
            tokens = shlex.split(rhs, comments=True, posix=True)
            out[k] = tokens[0] if tokens else ""
        else:
            # Strip unquoted `# ...` inline comments preceded by whitespace
            val_parts = re.split(r"\s+#", rhs, maxsplit=1)
            out[k] = val_parts[0].strip()
    return out


def load_local_dotenv() -> Dict[str, str]:
    merged: Dict[str, str] = {}
    user_env = Path(os.path.expanduser("~/.gemini/codex-collab.env"))
    plugin_env = PLUGIN_ROOT / ".env"
    merged.update(parse_dotenv_file(user_env))
    merged.update(parse_dotenv_file(plugin_env))
    return merged


def resolve_codex_bin(explicit_hint: Optional[str] = None) -> str:
    """Resolve `codex` CLI binary. Fails fast if an explicit setting is invalid."""
    explicit = (explicit_hint if explicit_hint is not None else os.environ.get("CODEX_BIN", "")).strip()
    if explicit:
        expanded = str(Path(os.path.expanduser(explicit)).resolve())
        if not os.path.isfile(expanded) or not os.access(expanded, os.X_OK):
            raise ValueError(f"Configured CODEX_BIN is missing or not executable: {expanded}")
        return expanded

    home = os.path.expanduser("~")
    candidate_dirs: List[str] = [p for p in os.environ.get("PATH", "").split(":") if p]
    candidate_dirs.extend(
        [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            os.path.join(home, ".npm-global", "bin"),
            os.path.join(home, ".volta", "bin"),
            os.path.join(home, ".local", "bin"),
            os.path.join(home, ".cargo", "bin"),
            "/usr/bin",
            "/bin",
        ]
    )
    nvm_bins = sorted(glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin")), reverse=True)
    fnm_bins = sorted(
        glob.glob(os.path.join(home, ".local", "share", "fnm", "node-versions", "*", "installation", "bin")),
        reverse=True,
    )
    candidate_dirs.extend(nvm_bins)
    candidate_dirs.extend(fnm_bins)

    seen: Set[str] = set()
    deduped: List[str] = []
    for d in candidate_dirs:
        if d and d not in seen:
            seen.add(d)
            deduped.append(d)

    found = shutil.which("codex", path=":".join(deduped))
    if not found:
        raise ValueError(
            "Could not find `codex` executable on PATH or standard install locations. "
            "Install `@openai/codex` or set CODEX_BIN in mcp_config.json."
        )
    return found


DEFAULT_MODEL_ENV = os.environ.get("CODEX_DEFAULT_MODEL", "").strip() or None
_RAW_DEFAULT_EFFORT = os.environ.get("CODEX_DEFAULT_EFFORT", "max").strip().lower()
DEFAULT_EFFORT = _RAW_DEFAULT_EFFORT if _RAW_DEFAULT_EFFORT in VALID_EFFORTS else "max"
_RAW_DEFAULT_SPEED = os.environ.get("CODEX_DEFAULT_SPEED", "inherit").strip().lower()
DEFAULT_SPEED = SPEED_ALIASES.get(_RAW_DEFAULT_SPEED, "inherit")
try:
    DEFAULT_MAX_JOBS = max(1, int(os.environ.get("CODEX_MAX_JOBS", "100")))
except ValueError:
    DEFAULT_MAX_JOBS = 100


def normalize_speed_mode(raw: Any, field_name: str = "speed") -> str:
    if not isinstance(raw, str):
        raise TypeError(f"{field_name} must be a string")
    cleaned = raw.strip().lower()
    if cleaned not in SPEED_ALIASES:
        raise ValueError(
            f"Invalid {field_name} {raw!r}; expected one of {VALID_SPEEDS} (or aliases 'auto', 'default', 'priority')"
        )
    return SPEED_ALIASES[cleaned]


def detect_codex_config_speed() -> str:
    """Read-only inspection of top-level `service_tier` in `$CODEX_HOME/config.toml` (`~/.codex/config.toml`)."""
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    cfg_dir = Path(os.path.expanduser(codex_home)) if codex_home else Path(os.path.expanduser("~/.codex"))
    toml_path = cfg_dir / "config.toml"
    if not toml_path.is_file() or toml_path.is_symlink():
        return "standard"
    try:
        with open(toml_path, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                # Stop at the first TOML table header so only top-level keys are inspected
                if line.startswith("["):
                    break
                m = re.match(r'^service_tier\s*=\s*["\']([^"\']+)["\']', line)
                if m:
                    tier_val = m.group(1).strip().lower()
                    if tier_val in ("priority", "fast"):
                        return "fast"
                    if tier_val == "ultrafast":
                        return "ultrafast"
                    return "standard"
    except Exception:
        return "standard"
    return "standard"


_CODEX_VERSION_CACHE: Dict[str, str] = {}


def get_codex_version_cached(codex_bin: str) -> str:
    if not codex_bin:
        return "not found"
    cached = _CODEX_VERSION_CACHE.get(codex_bin)
    if cached:
        return cached
    try:
        res = subprocess.run(
            [codex_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=2,
            env=build_child_env(codex_bin, {}),
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            ver = res.stdout.strip().splitlines()[0].strip()
            if ver:
                _CODEX_VERSION_CACHE[codex_bin] = ver
                return ver
    except Exception:
        pass
    return Path(codex_bin).name


def _toml_quote(val: str) -> str:
    """Safely encode a string as a TOML basic string literal with zero injection risk."""
    return json.dumps(str(val), ensure_ascii=False).replace("\x7f", "\\u007f")


def _mask_secret(raw: Optional[str]) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "••••••••"
    prefix_len = 3
    dash_idx = s.find("-")
    if 1 <= dash_idx <= 5:
        prefix_len = dash_idx + 1
    if len(s) < prefix_len + 4 + 6:
        return f"••••••••{s[-2:]}"
    return f"{s[:prefix_len]}••••{s[-4:]}"


def _validate_http_base_url(raw_url: str, *, allow_empty: bool = False) -> str:
    u = str(raw_url or "").strip()
    if not u:
        if allow_empty:
            return ""
        raise ValueError("base_url is required for this provider")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in u):
        raise ValueError("base_url must not contain whitespace or control characters")
    sp = urllib.parse.urlsplit(u)
    if sp.username is not None or sp.password is not None or "@" in (sp.netloc or ""):
        raise ValueError("base_url must not embed credentials; store API keys in the API Key field instead")
    if sp.scheme not in ("http", "https"):
        raise ValueError(f"base_url must be an http:// or https:// URL (got scheme {sp.scheme!r})")
    if not sp.hostname:
        raise ValueError("base_url must include a valid hostname")
    try:
        port = sp.port
    except ValueError:
        raise ValueError("base_url contains an invalid port number")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("base_url contains an out-of-range port number")
    if sp.query or sp.fragment:
        raise ValueError("base_url must not include query parameters or #fragments (use Query Params instead)")
    return u.rstrip("/")


_SECRET_KV_SUBSTRINGS: Tuple[str, ...] = (
    "authorization",
    "cookie",
    "api-key",
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "private-key",
    "private_key",
)


def _is_forbidden_secret_kv_key(key: str) -> bool:
    kl = key.strip().lower()
    if kl in ("key", "auth", "sig", "signature", "credential", "credentials"):
        return True
    return any(sub in kl for sub in _SECRET_KV_SUBSTRINGS)


def _validate_kv_map(raw_map: Any, *, field_name: str, forbid_auth_header: bool = False) -> Dict[str, str]:
    if raw_map is None or raw_map == "":
        return {}
    if not isinstance(raw_map, dict):
        raise TypeError(f"{field_name} must be a JSON object mapping string keys to string values")
    if len(raw_map) > 24:
        raise ValueError(f"{field_name} supports at most 24 entries")
    cleaned: Dict[str, str] = {}
    for k, v in raw_map.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise TypeError(f"{field_name} keys and values must be strings")
        ks = k.strip()
        vs = v.strip()
        if not ks:
            continue
        if not HEADER_KEY_RE.match(ks):
            raise ValueError(f"Invalid key {ks!r} in {field_name}")
        if forbid_auth_header and _is_forbidden_secret_kv_key(ks):
            raise ValueError(
                f"Do not place secret/credential field {ks!r} in {field_name} (which is passed via -c); "
                "use the private API Key field instead."
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in vs) or len(vs) > 512:
            raise ValueError(f"Invalid value for {ks!r} in {field_name}")
        cleaned[ks] = vs
    return cleaned


def _resolve_provider_profile(
    provider_id: str,
    ui_prefs: Dict[str, Any],
    secrets_map: Dict[str, Any],
    dotenv: Dict[str, str],
    srv_env: Dict[str, Any],
) -> Dict[str, Any]:
    pid = provider_id if provider_id in PROVIDER_PRESETS else "codex_login"
    preset = PROVIDER_PRESETS[pid]
    saved_all = ui_prefs.get("providers") if isinstance(ui_prefs.get("providers"), dict) else {}
    saved = saved_all.get(pid) if isinstance(saved_all.get(pid), dict) else {}

    display_name = str(saved.get("name") or preset["label"]).strip() or preset["label"]
    base_url = (
        ""
        if pid == "codex_login"
        else str(saved.get("base_url") if saved.get("base_url") is not None else preset["default_base_url"]).strip().rstrip("/")
    )

    if pid == "codex_login":
        raw_mod = (
            str(
                dotenv.get("CODEX_DEFAULT_MODEL")
                or saved.get("model")
                or ui_prefs.get("default_model")
                or srv_env.get("CODEX_DEFAULT_MODEL")
                or DEFAULT_MODEL_ENV
                or preset["default_model"]
            ).strip()
        )
        raw_eff = (
            str(
                dotenv.get("CODEX_DEFAULT_EFFORT")
                or saved.get("effort")
                or ui_prefs.get("default_effort")
                or srv_env.get("CODEX_DEFAULT_EFFORT")
                or DEFAULT_EFFORT
            )
            .strip()
            .lower()
        )
    else:
        raw_mod = str(saved.get("model") if saved.get("model") is not None else preset["default_model"]).strip()
        raw_eff = str(saved.get("effort") or preset["default_effort"]).strip().lower()

    effort = raw_eff if raw_eff in VALID_EFFORTS else str(preset["default_effort"])
    requires_auth = (
        bool(saved["requires_auth"]) if isinstance(saved.get("requires_auth"), bool) else bool(preset["requires_auth"])
    )
    raw_hdrs = saved.get("http_headers") if isinstance(saved.get("http_headers"), dict) else {}
    raw_qps = saved.get("query_params") if isinstance(saved.get("query_params"), dict) else {}
    http_headers = {
        str(k).strip(): str(v).strip()
        for k, v in raw_hdrs.items()
        if isinstance(k, str)
        and isinstance(v, str)
        and str(k).strip()
        and HEADER_KEY_RE.match(str(k).strip())
        and not _is_forbidden_secret_kv_key(str(k))
        and not any(ord(c) < 32 or ord(c) == 127 for c in str(v))
    }
    query_params = {
        str(k).strip(): str(v).strip()
        for k, v in raw_qps.items()
        if isinstance(k, str)
        and isinstance(v, str)
        and str(k).strip()
        and HEADER_KEY_RE.match(str(k).strip())
        and not _is_forbidden_secret_kv_key(str(k))
        and not any(ord(c) < 32 or ord(c) == 127 for c in str(v))
    }

    saved_secret = "" if pid == "codex_login" else str(secrets_map.get(pid) or "").strip()
    env_secret = ""
    env_key_detected: Optional[str] = None
    for fk in preset["fallback_env_keys"]:
        cand = str(dotenv.get(fk) or os.environ.get(fk) or "").strip()
        if cand:
            env_secret = cand
            env_key_detected = fk
            break

    effective_secret = saved_secret or env_secret
    secret_source = "saved" if saved_secret else (f"env:{env_key_detected}" if env_secret else None)

    return {
        "provider_id": pid,
        "codex_key": preset["codex_key"],
        "label": preset["label"],
        "name": display_name,
        "subtitle": preset["subtitle"],
        "base_url": base_url,
        "model": raw_mod or None,
        "suggested_models": list(preset["suggested_models"]),
        "effort": effort,
        "requires_auth": requires_auth,
        "supports_fast_tier": bool(preset["supports_fast_tier"]),
        "http_headers": dict(http_headers),
        "query_params": dict(query_params),
        "has_saved_key": bool(saved_secret),
        "masked_key": _mask_secret(saved_secret) if saved_secret else (_mask_secret(env_secret) if env_secret else ""),
        "env_key_detected": env_key_detected,
        "secret_source": secret_source,
        "auth_ready": True if (pid == "codex_login" or not requires_auth or bool(effective_secret)) else False,
        "export_env_key": preset["export_env_key"],
        "_effective_secret": effective_secret,
    }


def _build_toml_export_snippet(prof: Dict[str, Any]) -> str:
    pid = prof["provider_id"]
    if pid == "codex_login":
        mod = prof.get("model") or "gpt-6.2-astra"
        eff = prof.get("effort") or "max"
        return f'# ~/.codex/config.toml (Native Codex Login)\nmodel = {_toml_quote(mod)}\nmodel_reasoning_effort = {_toml_quote(eff)}\n'

    sec_id = prof.get("codex_key") or f"co_{pid}"
    mod = prof.get("model") or "<your-model-slug>"
    eff = prof.get("effort") or "high"
    lines = [
        f"# Optional ~/.codex/config.toml snippet for {prof['name']}",
        "# (Co already injects this dynamically at runtime without modifying your global config.toml)",
        f"model = {_toml_quote(mod)}",
        f"model_provider = {_toml_quote(sec_id)}",
        f"model_reasoning_effort = {_toml_quote(eff)}",
        "",
        f"[model_providers.{sec_id}]",
        f"name = {_toml_quote(prof['name'])}",
        f"base_url = {_toml_quote(prof['base_url'])}",
        'wire_api = "responses"',
    ]
    if prof.get("requires_auth") or prof.get("has_saved_key") or prof.get("env_key_detected"):
        lines.append(f"env_key = {_toml_quote(prof['export_env_key'])}")
    else:
        lines.append("requires_openai_auth = false")
    if prof.get("http_headers"):
        hdr_pairs = ", ".join(f"{_toml_quote(k)} = {_toml_quote(v)}" for k, v in prof["http_headers"].items())
        lines.append(f"http_headers = {{ {hdr_pairs} }}")
    if prof.get("query_params"):
        qp_pairs = ", ".join(f"{_toml_quote(k)} = {_toml_quote(v)}" for k, v in prof["query_params"].items())
        lines.append(f"query_params = {{ {qp_pairs} }}")
    return "\n".join(lines) + "\n"


def _build_provider_cli_overrides(prof: Dict[str, Any]) -> Tuple[List[str], Dict[str, str]]:
    """Build `-c` runtime provider flags and private child `env` secrets (NEVER putting secrets in CLI args)."""
    pid = prof["provider_id"]
    secret_val = str(prof.get("_effective_secret") or "").strip()
    if pid == "codex_login":
        env_out: Dict[str, str] = {}
        dotenv = load_local_dotenv()
        for sk in ("CODEX_API_KEY", "OPENAI_API_KEY"):
            if dotenv.get(sk):
                env_out[sk] = dotenv[sk]
        return (["-c", 'model_provider="openai"'], env_out)

    base_url = _validate_http_base_url(prof.get("base_url") or "")
    if prof.get("requires_auth") and not secret_val:
        raise ValueError(
            f"Provider '{prof['name']}' requires an API key. "
            f"Open Co -> Settings to save your {prof['name']} API key "
            f"(or set {prof['export_env_key']} in ~/.gemini/codex-collab.env)."
        )

    ckey = prof["codex_key"] or f"co_{pid}"
    table_fields: List[str] = [
        f"name={_toml_quote(prof['name'])}",
        f"base_url={_toml_quote(base_url)}",
        'wire_api="responses"',
    ]
    child_secrets: Dict[str, str] = {}
    if secret_val:
        table_fields.append('env_key="CO_ACTIVE_PROVIDER_API_KEY"')
        child_secrets["CO_ACTIVE_PROVIDER_API_KEY"] = secret_val
    else:
        table_fields.append("requires_openai_auth=false")

    hdrs = _validate_kv_map(prof.get("http_headers"), field_name="http_headers", forbid_auth_header=True)
    if hdrs:
        inner_h = ", ".join(f"{_toml_quote(k)}={_toml_quote(v)}" for k, v in hdrs.items())
        table_fields.append(f"http_headers={{{inner_h}}}")

    qps = _validate_kv_map(prof.get("query_params"), field_name="query_params", forbid_auth_header=True)
    if qps:
        inner_q = ", ".join(f"{_toml_quote(k)}={_toml_quote(v)}" for k, v in qps.items())
        table_fields.append(f"query_params={{{inner_q}}}")

    cli_flags = [
        "-c",
        f"model_provider={_toml_quote(ckey)}",
        "-c",
        f"model_providers.{ckey}={{{', '.join(table_fields)}}}",
    ]
    return (cli_flags, child_secrets)


def _with_provider_config_lock(fn: Callable[[], Any]) -> Any:
    ensure_private_dir(STATE_DIR, verify_state_root=True)
    with REGISTRY_LOCK:
        return with_file_lock(STATE_DIR / ".provider_config.lock", fn)


def _read_provider_config_snapshot() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    def _read_pair() -> Tuple[Dict[str, Any], Dict[str, Any]]:
        prefs = read_json_optional(STATE_DIR / "ui_prefs.json") or {}
        secs = read_json_optional(STATE_DIR / "provider_secrets.json") or {}
        return prefs, secs

    if not STATE_DIR.exists():
        return ({}, {})
    return _with_provider_config_lock(_read_pair)


def _resolve_active_provider_id(
    provider_override: Optional[str],
    dotenv: Dict[str, str],
    ui_prefs: Dict[str, Any],
    srv_env: Dict[str, Any],
) -> str:
    proc_prov = os.environ.get("CODEX_PROVIDER", "").strip()
    srv_prov = str(srv_env.get("CODEX_PROVIDER") or "").strip()
    env_override = proc_prov if (proc_prov and proc_prov != srv_prov) else None
    raw_active = (
        provider_override
        or dotenv.get("CODEX_PROVIDER")
        or env_override
        or ui_prefs.get("active_provider")
        or srv_prov
        or "codex_login"
    )
    active_pid = str(raw_active).strip().lower()
    return active_pid if active_pid in PROVIDER_PRESETS else "codex_login"


def get_live_defaults(provider_override: Optional[str] = None) -> Tuple[str, Optional[str], str, str, int, Dict[str, str], Dict[str, Any]]:
    cfg_override = os.environ.get("CODEX_MCP_CONFIG_PATH", "").strip()
    cfg_path = Path(cfg_override) if cfg_override else (PLUGIN_ROOT / "mcp_config.json")
    cfg = read_json_strict_if_exists(cfg_path)
    srv_env = (((cfg.get("mcpServers") or {}).get("codex_collab") or {}).get("env")) or {}
    dotenv = load_local_dotenv()
    ui_prefs, secrets_map = _read_provider_config_snapshot()

    explicit_bin_raw = (
        dotenv.get("CODEX_BIN")
        or ui_prefs.get("codex_bin")
        or srv_env.get("CODEX_BIN")
        or os.environ.get("CODEX_BIN")
    )
    explicit_bin = str(explicit_bin_raw).strip() if explicit_bin_raw is not None else ""
    codex_bin = resolve_codex_bin(explicit_bin if explicit_bin else "")

    active_pid = _resolve_active_provider_id(provider_override, dotenv, ui_prefs, srv_env)

    prof = _resolve_provider_profile(active_pid, ui_prefs, secrets_map, dotenv, srv_env)
    model = prof["model"]
    eff = prof["effort"]

    raw_speed = (
        str(
            dotenv.get("CODEX_DEFAULT_SPEED")
            or ui_prefs.get("default_speed")
            or srv_env.get("CODEX_DEFAULT_SPEED")
            or ""
        )
        .strip()
        .lower()
    )
    default_speed = SPEED_ALIASES.get(raw_speed, DEFAULT_SPEED) if raw_speed else DEFAULT_SPEED

    raw_max = (
        dotenv.get("CODEX_MAX_JOBS")
        or ui_prefs.get("max_jobs")
        or srv_env.get("CODEX_MAX_JOBS")
        or DEFAULT_MAX_JOBS
    )
    try:
        max_jobs = max(1, int(raw_max))
    except (TypeError, ValueError):
        max_jobs = DEFAULT_MAX_JOBS

    secret_env: Dict[str, str] = {}
    for secret_key in ("CODEX_API_KEY", "OPENAI_API_KEY"):
        if dotenv.get(secret_key):
            secret_env[secret_key] = dotenv[secret_key]

    return codex_bin, model, eff, default_speed, max_jobs, secret_env, prof


def build_child_env(codex_bin: str, secret_env: Dict[str, str]) -> Dict[str, str]:
    env = os.environ.copy()
    env.update(secret_env)

    if any(env.get(pk) for pk in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")):
        existing_np = [x.strip() for x in (env.get("NO_PROXY") or env.get("no_proxy") or "").split(",") if x.strip()]
        for loop_host in ("localhost", "127.0.0.1", "::1"):
            if loop_host not in existing_np:
                existing_np.append(loop_host)
        np_val = ",".join(existing_np)
        env["NO_PROXY"] = np_val
        env["no_proxy"] = np_val

    bin_path = Path(codex_bin)
    priority_dirs = [
        str(bin_path.parent),
        str(bin_path.resolve().parent),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]
    existing_parts = [p for p in env.get("PATH", "").split(":") if p]
    merged_parts: List[str] = []
    seen: Set[str] = set()
    for p in priority_dirs + existing_parts + ["/usr/bin", "/bin"]:
        if p and p not in seen:
            seen.add(p)
            merged_parts.append(p)
    env["PATH"] = ":".join(merged_parts)
    env["NO_COLOR"] = "1"
    if env.get("TERM", "") in ("", "dumb"):
        env["TERM"] = "xterm-256color"
    return env


def resolve_job_dir(job_id: str) -> Path:
    jid = (job_id or "").strip()
    if not jid or not JOB_ID_RE.match(jid):
        raise ValueError(f"Invalid job_id format: {job_id!r}")
    ensure_private_dir(STATE_DIR, verify_state_root=True)
    candidate = STATE_DIR / jid
    if not candidate.exists():
        raise ValueError(f"Unknown job_id: {jid}")
    if candidate.is_symlink() or not candidate.is_dir():
        raise ValueError(f"Invalid job directory for job_id: {jid}")
    resolved = candidate.resolve()
    if resolved.parent != STATE_DIR:
        raise ValueError(f"Job path escaped state root: {jid}")
    return resolved


# ---------------------------------------------------------------------------
# Pure-Plumbing Git Context & Process Identity Verification
# ---------------------------------------------------------------------------

def is_git_repo(path: Path) -> bool:
    cur = path.resolve()
    while True:
        if (cur / ".git").exists():
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def capture_git_context(cwd: Path, base_branch: Optional[str] = None, require_merge_base: bool = False) -> Optional[Dict[str, Any]]:
    """Use pure read-only Git plumbing (`rev-parse`, `merge-base`) with fsmonitor disabled
    so repository-configured working-tree hooks/filters never execute in the MCP host."""
    if not is_git_repo(cwd):
        return None
    git_bin = shutil.which("git", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin") or "git"
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    base_cmd = [git_bin, "-c", "core.fsmonitor=false", "-C", str(cwd)]
    ctx: Dict[str, Any] = {}
    try:
        r_head = subprocess.run(base_cmd + ["rev-parse", "--verify", "HEAD"], capture_output=True, text=True, timeout=3, env=env)
        if r_head.returncode == 0 and r_head.stdout.strip():
            ctx["head"] = r_head.stdout.strip()
        r_top = subprocess.run(base_cmd + ["rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=3, env=env)
        if r_top.returncode == 0 and r_top.stdout.strip():
            ctx["repo_root"] = r_top.stdout.strip()
    except Exception:
        pass

    if base_branch:
        r_mb = subprocess.run(
            base_cmd + ["merge-base", "HEAD", base_branch],
            capture_output=True,
            text=True,
            timeout=4,
            env=env,
        )
        mb = r_mb.stdout.strip() if r_mb.returncode == 0 else ""
        if not mb and require_merge_base:
            err_detail = (r_mb.stderr or "").strip() or f"no merge-base between HEAD and '{base_branch}'"
            raise ValueError(f"Cannot resolve base_branch '{base_branch}': {err_detail}")
        if mb:
            ctx["merge_base"] = mb

    return ctx or None


def get_process_identity(pid: Optional[int]) -> Tuple[str, Optional[str]]:
    """Inspect a PID safely.

    Returns `(state, signature)` where `state` is:
    - `'dead'`: confirmed exited (`ProcessLookupError`)
    - `'alive'`: running, with `signature = '<lstart>|<command>'` when `ps` succeeds
    - `'unknown'`: `ps` failed while PID still exists
    """
    if not pid or pid <= 0:
        return ("dead", None)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return ("dead", None)
    except PermissionError:
        return ("unknown", None)
    except OSError:
        return ("dead", None)

    try:
        res = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "lstart=,command="],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode != 0:
            # Re-check if it exited right between kill(0) and ps
            try:
                os.kill(pid, 0)
                return ("unknown", None)
            except ProcessLookupError:
                return ("dead", None)
        line = " ".join(res.stdout.strip().split())
        if not line:
            return ("dead", None)
        return ("alive", line)
    except Exception:
        return ("unknown", None)


def check_recorded_process_state(pid: Optional[int], expected_sig: Optional[str]) -> str:
    """Compare live process identity against recorded signature (`'match'`, `'dead'`, or `'unknown'`)."""
    state, live_sig = get_process_identity(pid)
    if state == "dead":
        return "dead"
    if state == "unknown" or not live_sig:
        return "unknown"
    if expected_sig:
        # Different start time / command means OS recycled the PID -> original process is dead!
        return "match" if live_sig == expected_sig else "dead"
    return "match" if "codex" in live_sig.lower() else "dead"


# ---------------------------------------------------------------------------
# Persistent Thread & Request Idempotency Registries
# ---------------------------------------------------------------------------

def _with_registry(filename: str, fn: Callable[[Dict[str, Any]], Tuple[Any, bool]]) -> Any:
    ensure_private_dir(STATE_DIR, verify_state_root=True)
    reg_path = STATE_DIR / filename
    lock_path = STATE_DIR / f".{filename}.lock"

    def _locked() -> Any:
        data = read_json_strict_if_exists(reg_path)
        result, dirty = fn(data)
        if dirty:
            atomic_write_json(reg_path, data)
        return result

    with REGISTRY_LOCK:
        return with_file_lock(lock_path, _locked)


def claim_or_prepare_reply_turn(
    thread_id: str,
    new_job_id: str,
    caller_supplied_cwd: bool,
) -> Dict[str, Any]:
    """Atomically validate thread state, block competing active turns, increment turn_index,
    and reserve `active_job_id = new_job_id` under one registry lock."""

    def _tx(data: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        rec = data.get(thread_id)
        if not isinstance(rec, dict):
            # Fallback scan for pre-v1.3 jobs
            if STATE_DIR.exists():
                dirs = sorted(
                    (
                        p
                        for p in STATE_DIR.iterdir()
                        if p.is_dir() and not p.is_symlink() and JOB_ID_RE.match(p.name) and (p / "meta.json").exists()
                    ),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for d in dirs[:100]:
                    meta = read_json_optional(d / "meta.json")
                    if meta and meta.get("thread_id") == thread_id:
                        rec = {
                            "thread_id": thread_id,
                            "origin_cwd": meta.get("cwd"),
                            "worktree": bool(meta.get("worktree", False)),
                            "worktree_path": meta.get("worktree_path"),
                            "ephemeral": bool(meta.get("ephemeral", False)),
                            "model": meta.get("model"),
                            "effort": meta.get("effort"),
                            "provider_id": meta.get("provider_id") or "codex_login",
                            "provider_base_url": meta.get("provider_base_url") or "",
                            "speed": meta.get("speed"),
                            "effective_speed": meta.get("effective_speed"),
                            "conversation_id": meta.get("conversation_id"),
                            "turn_index": int(meta.get("turn_index") or 1),
                            "active_job_id": d.name if meta.get("status") in ("starting", "running") else None,
                            "updated_at": time.time(),
                        }
                        break

        if isinstance(rec, dict):
            if rec.get("ephemeral"):
                raise ValueError(
                    f"Thread {thread_id} was started with ephemeral=true and was not persisted to ~/.codex; "
                    "start a fresh codex_run call with distilled context instead."
                )
            active_jid = rec.get("active_job_id")
            if active_jid and str(active_jid) != new_job_id:
                active_dir = STATE_DIR / str(active_jid)
                active_meta = read_json_optional(active_dir / "meta.json") or {}
                if active_meta.get("status") in ("starting", "running"):
                    with JOBS_LOCK:
                        in_mem = str(active_jid) in LIVE_JOBS
                    proc_state = check_recorded_process_state(active_meta.get("pid"), active_meta.get("proc_sig"))
                    starting_recent = (
                        active_meta.get("status") == "starting"
                        and (time.time() - float(active_meta.get("created_at") or 0.0)) < 30.0
                    )
                    if in_mem or proc_state in ("match", "unknown") or starting_recent:
                        raise ValueError(
                            f"Thread {thread_id} already has an active turn running (job_id={active_jid}). "
                            f"Call codex_wait(job_id='{active_jid}') before sending another reply."
                        )

            next_turn = int(rec.get("turn_index") or 1) + 1
            updated = dict(rec)
            if not updated.get("provider_id"):
                updated["provider_id"] = "codex_login"
            updated["turn_index"] = next_turn
            updated["active_job_id"] = new_job_id
            if caller_supplied_cwd:
                updated["worktree"] = False
                updated["worktree_path"] = None
            updated["updated_at"] = time.time()
            data[thread_id] = updated
            return updated, True

        fresh = {
            "thread_id": thread_id,
            "turn_index": 2,
            "ephemeral": False,
            "worktree": False,
            "worktree_path": None,
            "active_job_id": new_job_id,
            "updated_at": time.time(),
        }
        data[thread_id] = fresh
        return fresh, True

    return _with_registry("threads.json", _tx)


def upsert_thread_record(
    thread_id: str,
    updates: Dict[str, Any],
    *,
    expected_owner_job_id: Optional[str] = None,
    clear_keys: Tuple[str, ...] = (),
) -> None:
    if not thread_id:
        return

    def _tx(data: Dict[str, Any]) -> Tuple[None, bool]:
        existing = data.get(thread_id)
        rec = dict(existing if isinstance(existing, dict) else {"thread_id": thread_id})
        existing_turn = int(rec.get("turn_index") or 0)
        incoming_turn = updates.get("turn_index")
        if incoming_turn is not None and existing_turn > int(incoming_turn):
            # Reject stale snapshot publication from an older turn so it never downgrades turn_index or steals ownership
            return None, False
        if (
            incoming_turn is not None
            and existing_turn == int(incoming_turn)
            and updates.get("active_job_id") is not None
            and rec.get("active_job_id") is not None
            and rec.get("active_job_id") != updates.get("active_job_id")
            and expected_owner_job_id != rec.get("active_job_id")
        ):
            return None, False
        for k, v in updates.items():
            if k == "active_job_id" and v is None and expected_owner_job_id is not None:
                if rec.get("active_job_id") != expected_owner_job_id:
                    continue
                rec["active_job_id"] = None
            elif v is not None:
                rec[k] = v
        for ck in clear_keys:
            rec[ck] = None
        rec["updated_at"] = time.time()
        data[thread_id] = rec
        if len(data) > MAX_TRACKED_THREADS:
            # Keep active threads + most recently updated threads
            sorted_keys = sorted(
                data.keys(),
                key=lambda k: (
                    1 if (data.get(k) or {}).get("active_job_id") else 0,
                    float((data.get(k) or {}).get("updated_at") or 0.0),
                ),
                reverse=True,
            )
            trimmed = {k: data[k] for k in sorted_keys[:MAX_TRACKED_THREADS]}
            data.clear()
            data.update(trimmed)
        return None, True

    _with_registry("threads.json", _tx)


def release_thread_claim_on_abort(thread_id: Optional[str], job_id: str, revert_turn_index: bool = False) -> None:
    if not thread_id:
        return

    def _tx(data: Dict[str, Any]) -> Tuple[None, bool]:
        rec = data.get(thread_id)
        if not isinstance(rec, dict) or rec.get("active_job_id") != job_id:
            return None, False
        rec = dict(rec)
        rec["active_job_id"] = None
        if revert_turn_index and int(rec.get("turn_index") or 1) > 1:
            rec["turn_index"] = int(rec["turn_index"]) - 1
        rec["updated_at"] = time.time()
        data[thread_id] = rec
        return None, True

    try:
        _with_registry("threads.json", _tx)
    except Exception:
        pass


def lookup_existing_request_job(request_id: Optional[str]) -> Optional[str]:
    if not request_id:
        return None

    def _tx(data: Dict[str, Any]) -> Tuple[Optional[str], bool]:
        entry = data.get(request_id)
        if isinstance(entry, dict) and entry.get("job_id"):
            jid = str(entry["job_id"])
            if (STATE_DIR / jid / "meta.json").exists():
                return jid, False
        return None, False

    return _with_registry("requests.json", _tx)


def bind_request_id_after_meta(request_id: Optional[str], job_id: str) -> Optional[str]:
    """Bind `request_id -> job_id` ONLY AFTER `job_id/meta.json` exists on disk.
    Prunes only entries whose referenced job directory has already been pruned."""
    if not request_id:
        return None

    def _tx(data: Dict[str, Any]) -> Tuple[Optional[str], bool]:
        existing = data.get(request_id)
        if isinstance(existing, dict) and existing.get("job_id"):
            jid = str(existing["job_id"])
            if jid != job_id and (STATE_DIR / jid / "meta.json").exists():
                return jid, False
        # Evict only stale mappings whose job directory no longer exists
        stale_keys = [
            k
            for k, v in data.items()
            if not isinstance(v, dict)
            or not v.get("job_id")
            or not (STATE_DIR / str(v["job_id"]) / "meta.json").exists()
        ]
        for sk in stale_keys:
            data.pop(sk, None)
        data[request_id] = {"job_id": job_id, "updated_at": time.time()}
        return None, True

    return _with_registry("requests.json", _tx)


# ---------------------------------------------------------------------------
# Event Stream & Output Parsing (Bounded Memory + Verified Worktree Path)
# ---------------------------------------------------------------------------

def validate_candidate_worktree_path(raw_path: Optional[str]) -> Optional[str]:
    if not raw_path:
        return None
    cleaned = raw_path.strip().rstrip(".,:;)]}")
    if not cleaned or "/.git/" in cleaned or cleaned.endswith("/.git"):
        return None
    p = Path(cleaned)
    try:
        if p.is_dir() and (p / ".git").exists():
            return str(p.resolve())
    except OSError:
        pass
    return None


def summarize_event(ev: Dict[str, Any]) -> Optional[str]:
    etype = ev.get("type", "")
    if etype == "thread.started":
        return f"thread.started ({ev.get('thread_id', '?')})"
    if etype == "turn.started":
        return "turn.started"
    if etype == "turn.completed":
        usage = ev.get("usage") or {}
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        cached = usage.get("cached_input_tokens")
        if in_tok is not None or out_tok is not None:
            return f"turn.completed (in={in_tok}, cached={cached}, out={out_tok})"
        return "turn.completed"
    if etype in ("turn.failed", "error"):
        err = ev.get("error") or ev.get("message") or ev
        if isinstance(err, dict):
            err = err.get("message") or json.dumps(err, ensure_ascii=False)
        return f"{etype}: {str(err)[:240]}"
    if etype in ("item.started", "item.completed"):
        item = ev.get("item") or {}
        itype = item.get("type", "item")
        if itype == "reasoning":
            text = (item.get("text") or "").strip().replace("\n", " ")
            return f"reasoning: {text[:220]}" if text else None
        if itype == "command_execution":
            cmd = (item.get("command") or "").strip().replace("\n", " ")
            status = item.get("status", "")
            code = item.get("exit_code")
            suffix = f" [exit={code}]" if code is not None else (f" [{status}]" if status else "")
            return f"cmd: {cmd[:180]}{suffix}"
        if itype == "file_change":
            changes = item.get("changes") or []
            paths = [c.get("path", "") for c in changes if isinstance(c, dict)]
            return f"file_change: {', '.join(paths[:6])}" if paths else "file_change"
        if itype in ("agent_message", "message"):
            text = (item.get("text") or "").strip().replace("\n", " ")
            return f"agent_message: {text[:220]}" if text else "agent_message"
        if itype == "mcp_tool_call":
            return f"mcp_tool_call: {item.get('server', '')}.{item.get('tool', '')}"
        return f"{etype}:{itype}"
    return None


def parse_events_file(events_path: Path, tail_lines: int = 25, allow_worktree_probe: bool = False) -> Dict[str, Any]:
    thread_id: Optional[str] = None
    worktree_path: Optional[str] = None
    usage: Optional[Dict[str, Any]] = None
    last_agent_message: Optional[str] = None
    error_message: Optional[str] = None
    file_changes: List[Dict[str, Any]] = []
    file_changes_total = 0
    activities: Deque[str] = collections.deque(maxlen=max(1, tail_lines))
    event_count = 0

    if not events_path.exists():
        return {
            "thread_id": None,
            "worktree_path": None,
            "usage": None,
            "last_agent_message": None,
            "error_message": None,
            "file_changes": [],
            "file_changes_total": 0,
            "file_changes_truncated": False,
            "recent_activity": [],
            "event_count": 0,
        }

    try:
        with open(events_path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                event_count += 1

                if not thread_id:
                    tid = ev.get("thread_id") or ev.get("session_id")
                    if not tid and isinstance(ev.get("thread"), dict):
                        tid = ev["thread"].get("id")
                    if isinstance(tid, str) and tid:
                        thread_id = tid

                etype = ev.get("type", "")
                if allow_worktree_probe and not worktree_path and etype in ("thread.started", "turn.started"):
                    wt_cand = ev.get("worktree_path") or ev.get("cwd")
                    if not wt_cand and isinstance(ev.get("thread"), dict):
                        wt_cand = ev["thread"].get("cwd") or ev["thread"].get("worktree_path")
                    if isinstance(wt_cand, str):
                        worktree_path = validate_candidate_worktree_path(wt_cand)

                if etype == "turn.completed" and isinstance(ev.get("usage"), dict):
                    usage = ev["usage"]
                elif etype in ("turn.failed", "error"):
                    err = ev.get("error") or ev.get("message")
                    if isinstance(err, dict):
                        error_message = str(err.get("message") or json.dumps(err, ensure_ascii=False))
                    elif err:
                        error_message = str(err)
                elif etype == "item.completed":
                    item = ev.get("item") or {}
                    itype = item.get("type", "")
                    if itype in ("agent_message", "message"):
                        txt = item.get("text")
                        if isinstance(txt, str) and txt.strip():
                            last_agent_message = txt
                    elif itype == "file_change":
                        for c in item.get("changes") or []:
                            if isinstance(c, dict):
                                file_changes_total += 1
                                if len(file_changes) < MAX_FILE_CHANGES:
                                    file_changes.append(c)

                summary = summarize_event(ev)
                if summary:
                    activities.append(summary)
    except Exception as exc:
        log_err(f"Error parsing events file {events_path}: {exc}")

    return {
        "thread_id": thread_id,
        "worktree_path": worktree_path,
        "usage": usage,
        "last_agent_message": last_agent_message,
        "error_message": error_message,
        "file_changes": file_changes,
        "file_changes_total": file_changes_total,
        "file_changes_truncated": file_changes_total > len(file_changes),
        "recent_activity": list(activities),
        "event_count": event_count,
    }


def peek_thread_started_id(events_path: Path) -> Optional[str]:
    """Read only the first few lines of `events.jsonl` to capture `thread.started` rapidly."""
    if not events_path.exists():
        return None
    try:
        with open(events_path, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(10):
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                ev = json.loads(line)
                if isinstance(ev, dict):
                    tid = ev.get("thread_id") or ev.get("session_id")
                    if isinstance(tid, str) and tid:
                        return tid
    except Exception:
        pass
    return None


def read_tail(path: Path, max_lines: int = 30, max_chars: int = 4000, max_bytes_seek: int = 32768) -> str:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return ""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes_seek), os.SEEK_SET)
            chunk = f.read().decode("utf-8", errors="replace")
        lines = chunk.splitlines(keepends=True)
        text = "".join(lines[-max_lines:]).strip()
        return text[-max_chars:] if len(text) > max_chars else text
    except Exception:
        return ""


def read_final_output(job_dir: Path, parsed_events: Dict[str, Any]) -> Tuple[str, bool]:
    out_file = job_dir / "last_message.md"
    content = ""
    if out_file.exists() and not out_file.is_symlink() and out_file.is_file():
        try:
            with open(out_file, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(MAX_INLINE_OUTPUT_CHARS + 1).strip()
        except Exception:
            content = ""
    if not content and parsed_events.get("last_agent_message"):
        content = str(parsed_events["last_agent_message"]).strip()

    truncated = False
    if len(content) > MAX_INLINE_OUTPUT_CHARS:
        content = (
            content[:MAX_INLINE_OUTPUT_CHARS]
            + f"\n\n... [TRUNCATED: full output saved at {out_file}]"
        )
        truncated = True
    return content, truncated


# ---------------------------------------------------------------------------
# Orphan Reconciliation, Read-Only Snapshot & Retention
# ---------------------------------------------------------------------------

def is_bridge_owner_alive(meta: Dict[str, Any]) -> bool:
    owner_pid = meta.get("bridge_pid")
    owner_sig = meta.get("bridge_sig")
    if not owner_pid:
        return False
    if int(owner_pid) == os.getpid():
        return True
    return check_recorded_process_state(int(owner_pid), owner_sig) in ("match", "unknown")


def reconcile_orphaned_job_if_needed(job_dir: Path, meta: Dict[str, Any], live: Optional[LiveJob]) -> Dict[str, Any]:
    """Transition a job to `exited_unknown` ONLY when BOTH its owning bridge process is dead
    AND its child Codex process is confirmed dead (`check_recorded_process_state == 'dead'`)."""
    status = meta.get("status", "unknown")
    if status not in ("starting", "running") or live is not None:
        return meta

    # Never race against another live bridge process whose reaper owns this job!
    if is_bridge_owner_alive(meta):
        return meta

    now = time.time()
    pid = meta.get("pid")
    proc_sig = meta.get("proc_sig")
    created_at = float(meta.get("created_at") or now)

    if status == "starting" and not pid:
        if now - created_at < 30.0:
            return meta
        proc_state = "dead"
    else:
        proc_state = check_recorded_process_state(pid, proc_sig)

    if proc_state != "dead":
        return meta

    def _reconcile(cur: Dict[str, Any]) -> None:
        if cur.get("status") in TERMINAL_STATUSES:
            return
        cur["status"] = "exited_unknown"
        if cur.get("finished_at") is None:
            cur["finished_at"] = now

    updated = update_job_meta(job_dir, _reconcile)
    tid = updated.get("thread_id")
    if tid:
        upsert_thread_record(str(tid), {"active_job_id": None}, expected_owner_job_id=job_dir.name)
    return updated


def maybe_publish_live_thread_id(job_dir: Path, meta: Dict[str, Any], live: Optional[LiveJob], tid: Optional[str]) -> None:
    if not tid or meta.get("ephemeral"):
        return
    if live is not None and live.published_thread_id == tid:
        return
    if live is not None:
        live.published_thread_id = tid
    if meta.get("thread_id") != tid:
        def _set_tid(cur: Dict[str, Any]) -> None:
            if not cur.get("thread_id"):
                cur["thread_id"] = tid

        update_job_meta(job_dir, _set_tid)
    if meta.get("status") in ("starting", "running"):
        rec_patch: Dict[str, Any] = {
            "origin_cwd": meta.get("cwd"),
            "worktree": bool(meta.get("worktree", False)),
            "ephemeral": False,
            "model": meta.get("model"),
            "effort": meta.get("effort"),
            "turn_index": int(meta.get("turn_index") or 1),
            "active_job_id": job_dir.name,
        }
        if meta.get("provider_id"):
            rec_patch["provider_id"] = str(meta["provider_id"])
        if meta.get("provider_base_url") is not None:
            rec_patch["provider_base_url"] = str(meta.get("provider_base_url") or "")
        if meta.get("speed"):
            rec_patch["speed"] = str(meta["speed"])
        if meta.get("effective_speed"):
            rec_patch["effective_speed"] = str(meta["effective_speed"])
        if meta.get("conversation_id"):
            rec_patch["conversation_id"] = str(meta["conversation_id"])
        upsert_thread_record(tid, rec_patch)


def build_job_snapshot(job_id: str, tail_lines: int = 25, include_output: bool = True) -> Dict[str, Any]:
    job_dir = resolve_job_dir(job_id)
    meta_path = job_dir / "meta.json"
    meta = read_json_optional(meta_path)
    if not meta:
        raise ValueError(f"Missing metadata for job_id: {job_id}")

    with JOBS_LOCK:
        live = LIVE_JOBS.get(job_id)

    meta = reconcile_orphaned_job_if_needed(job_dir, meta, live)
    status = meta.get("status", "unknown")

    events_path = job_dir / "events.jsonl"
    stderr_path = job_dir / "stderr.log"
    out_path = job_dir / "last_message.md"

    is_wt = bool(meta.get("worktree", False))
    parsed = parse_events_file(events_path, tail_lines=tail_lines, allow_worktree_probe=is_wt)
    thread_id = parsed.get("thread_id") or meta.get("thread_id")
    if status in ("starting", "running") and thread_id:
        maybe_publish_live_thread_id(job_dir, meta, live, thread_id)

    worktree_path = parsed.get("worktree_path") or (meta.get("worktree_path") if is_wt else None)
    if is_wt and not worktree_path and stderr_path.exists():
        stderr_preview = read_tail(stderr_path, max_lines=40)
        m = WORKTREE_PATH_RE.search(stderr_preview)
        if m:
            worktree_path = validate_candidate_worktree_path(m.group(1))

    now = time.time()
    started_at = float(meta.get("started_at") or meta.get("created_at") or now)
    finished_at = meta.get("finished_at")
    end_ts = float(finished_at) if finished_at is not None else now
    elapsed = round(max(0.0, end_ts - started_at), 2)

    turn_index = int(meta.get("turn_index") or 1)
    ephemeral = bool(meta.get("ephemeral", False))

    eff_speed = meta.get("effective_speed")
    snap: Dict[str, Any] = {
        "job_id": job_id,
        "mode": meta.get("mode"),
        "status": status,
        "thread_id": None if ephemeral else thread_id,
        "turn_index": turn_index,
        "ephemeral": ephemeral,
        "cwd": meta.get("cwd"),
        "sandbox": meta.get("sandbox"),
        "effort": meta.get("effort"),
        "model": meta.get("model"),
        "provider": meta.get("provider_id") or "codex_login",
        "speed": eff_speed,
        "fast": eff_speed in ("fast", "ultrafast") if eff_speed else None,
        "worktree": is_wt,
        "elapsed_seconds": elapsed,
        "exit_code": meta.get("exit_code"),
        "event_count": parsed["event_count"],
        "recent_activity": parsed["recent_activity"],
        "artifacts": {
            "job_dir": str(job_dir),
            "last_message": str(out_path),
            "events_jsonl": str(events_path),
            "stderr_log": str(stderr_path),
        },
    }

    if worktree_path:
        snap["worktree_path"] = worktree_path
    if meta.get("git_context"):
        snap["git_context"] = meta["git_context"]
    if meta.get("request_id"):
        snap["request_id"] = meta["request_id"]

    if ephemeral:
        snap["session_notice"] = "Ran with ephemeral=true (no session saved in ~/.codex; cannot resume via codex_reply)."
    elif turn_index >= 4:
        snap["session_notice"] = (
            f"Thread has reached turn {turn_index} (recommended cap: <=4 turns per sub-problem). "
            "If switching topics, after major code edits, or for independent review, distill current state into a fresh codex_run call."
        )

    if parsed.get("usage"):
        snap["usage"] = parsed["usage"]
    if parsed.get("file_changes"):
        snap["file_changes"] = parsed["file_changes"]
        snap["file_changes_total"] = parsed["file_changes_total"]
        snap["file_changes_truncated"] = parsed["file_changes_truncated"]
    if parsed.get("error_message"):
        snap["error_message"] = parsed["error_message"]

    if status in TERMINAL_STATUSES:
        if include_output:
            output, truncated = read_final_output(job_dir, parsed)
            snap["output"] = output
            snap["output_truncated"] = truncated
        if status != "completed" or not snap.get("output"):
            stderr_tail = read_tail(stderr_path)
            if stderr_tail:
                snap["stderr_tail"] = stderr_tail
    else:
        snap["hint"] = (
            "Job is still running in the background. Call codex_wait(job_id=...) to wait "
            "for completion, codex_status(job_id=...) to inspect progress, or codex_cancel(job_id=...) to stop it."
        )

    return snap


def prune_old_jobs(max_jobs: int) -> None:
    if max_jobs <= 0 or not STATE_DIR.exists():
        return
    try:
        now = time.time()
        with JOBS_LOCK:
            live_map = dict(LIVE_JOBS)
            protected_ids = {jid for jid, lj in live_map.items() if lj.waiters > 0 or lj.proc.poll() is None}

        terminal_entries: List[Tuple[float, Path]] = []
        for p in STATE_DIR.iterdir():
            if not p.is_dir() or p.is_symlink() or not JOB_ID_RE.match(p.name):
                continue
            if p.name in protected_ids:
                continue
            meta = read_json_optional(p / "meta.json")
            if not meta:
                continue
            if meta.get("status") in ("starting", "running"):
                meta = reconcile_orphaned_job_if_needed(p, meta, live_map.get(p.name))
            if meta.get("status") not in TERMINAL_STATUSES:
                continue
            fin = float(meta.get("finished_at") or meta.get("created_at") or p.stat().st_mtime)
            terminal_entries.append((fin, p))

        terminal_entries.sort(key=lambda item: item[0], reverse=True)
        pruned_ids: Set[str] = set()
        for fin, job_dir in terminal_entries[max_jobs:]:
            if now - fin < 30.0:
                continue
            pruned_ids.add(job_dir.name)
            shutil.rmtree(job_dir, ignore_errors=True)
        if pruned_ids and (STATE_DIR / "attribution.json").exists():
            def _prune_attr(cur: Dict[str, Any]) -> Tuple[None, bool]:
                dirty = False
                for jid in pruned_ids:
                    if jid in cur:
                        cur.pop(jid, None)
                        dirty = True
                return None, dirty

            try:
                _with_registry("attribution.json", _prune_attr)
            except Exception:
                pass
    except Exception as exc:
        log_err(f"Error pruning old jobs: {exc}")


# ---------------------------------------------------------------------------
# Subprocess Spawning & Monotonic Wait Budgeting
# ---------------------------------------------------------------------------

def compute_wait_budget(requested_seconds: int, wait_ctx: Optional[RequestWaitContext]) -> float:
    clamped = float(max(0, min(int(requested_seconds), MAX_WAIT_SECONDS)))
    if clamped <= 0.0:
        return 0.0
    if wait_ctx is None:
        return clamped
    elapsed = time.monotonic() - wait_ctx.started_mono
    remaining_before_deadline = CLIENT_DEADLINE_SECONDS - elapsed - DELIVERY_RESERVE_SECONDS
    return max(0.0, min(clamped, remaining_before_deadline))


def wait_on_event_or_cancel(done_event: threading.Event, budget: float, wait_ctx: Optional[RequestWaitContext]) -> None:
    if budget <= 0.0:
        return
    if wait_ctx is None:
        done_event.wait(timeout=budget)
        return
    deadline = time.monotonic() + budget
    while not done_event.is_set() and not wait_ctx.cancel_event.is_set():
        rem = deadline - time.monotonic()
        if rem <= 0.0:
            break
        done_event.wait(timeout=min(0.25, rem))


def make_job_dir(prefix: str) -> Path:
    ensure_private_dir(STATE_DIR, verify_state_root=True)
    for _ in range(10):
        ts = time.strftime("%Y%m%d-%H%M%S")
        job_id = f"{prefix}-{ts}-{uuid.uuid4().hex[:12]}"
        job_dir = STATE_DIR / job_id
        try:
            job_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
            os.chmod(job_dir, 0o700)
            return job_dir
        except FileExistsError:
            continue
    raise RuntimeError("Failed to allocate unique job directory")


def reserve_launch_slot() -> None:
    global RESERVED_LAUNCH_SLOTS
    with JOBS_LOCK:
        active = sum(1 for lj in LIVE_JOBS.values() if lj.proc.poll() is None)
        if active + RESERVED_LAUNCH_SLOTS >= MAX_CONCURRENT_RUNNING:
            raise RuntimeError(
                f"Too many concurrent Codex jobs running ({MAX_CONCURRENT_RUNNING}). "
                "Wait for an active job via codex_wait or cancel one via codex_cancel."
            )
        RESERVED_LAUNCH_SLOTS += 1


def release_launch_slot() -> None:
    global RESERVED_LAUNCH_SLOTS
    with JOBS_LOCK:
        RESERVED_LAUNCH_SLOTS = max(0, RESERVED_LAUNCH_SLOTS - 1)


BRIDGE_SELF_SIG = get_process_identity(os.getpid())[1]


def spawn_codex_job(
    *,
    mode: str,
    cmd: List[str],
    exec_cwd: Path,
    recorded_cwd: Path,
    clear_worktree_in_registry: bool,
    prompt_stdin: Optional[str],
    sandbox: str,
    effort: Optional[str],
    model: Optional[str],
    provider_id: str,
    provider_base_url: str = "",
    speed: str,
    effective_speed: str,
    worktree: bool,
    ephemeral: bool,
    turn_index: int,
    max_jobs: int,
    secret_env: Dict[str, str],
    git_context: Optional[Dict[str, Any]],
    request_id: Optional[str],
    conversation_id: Optional[str],
    initial_thread_id: Optional[str],
    job_dir: Path,
    wait_seconds: int,
    wait_ctx: Optional[RequestWaitContext],
) -> Dict[str, Any]:
    reserve_launch_slot()
    slot_held = True
    job_id = job_dir.name

    events_path = job_dir / "events.jsonl"
    stderr_path = job_dir / "stderr.log"
    meta_path = job_dir / "meta.json"
    prompt_path = job_dir / "prompt.txt"
    out_path = job_dir / "last_message.md"

    try:
        # Pre-create private output and prompt files (`0600`) BEFORE publishing meta or spawning Codex
        write_private_text(out_path, "")
        if prompt_stdin is not None:
            write_private_text(prompt_path, prompt_stdin)

        now = time.time()
        initial_meta: Dict[str, Any] = {
            "job_id": job_id,
            "mode": mode,
            "status": "starting",
            "pid": None,
            "proc_sig": None,
            "bridge_pid": os.getpid(),
            "bridge_sig": BRIDGE_SELF_SIG,
            "cancel_requested": False,
            "cwd": str(recorded_cwd),
            "exec_cwd": str(exec_cwd),
            "sandbox": sandbox,
            "effort": effort,
            "model": model,
            "provider_id": provider_id,
            "provider_base_url": provider_base_url,
            "speed": speed,
            "effective_speed": effective_speed,
            "worktree": worktree,
            "ephemeral": ephemeral,
            "turn_index": turn_index,
            "thread_id": initial_thread_id,
            "request_id": request_id,
            "conversation_id": conversation_id,
            "git_context": git_context,
            "cmd": cmd,
            "created_at": now,
            "started_at": now,
            "finished_at": None,
            "exit_code": None,
        }
        atomic_write_json(meta_path, initial_meta)

        # Bind request_id AFTER meta.json is published so concurrent retries immediately find valid metadata
        if request_id:
            raced_existing = bind_request_id_after_meta(request_id, job_id)
            if raced_existing and raced_existing != job_id:
                release_launch_slot()
                slot_held = False
                release_thread_claim_on_abort(initial_thread_id, job_id, revert_turn_index=(mode == "reply"))
                shutil.rmtree(job_dir, ignore_errors=True)
                if wait_seconds > 0:
                    return handle_codex_wait(
                        {"job_id": raced_existing, "timeout_seconds": max(1, wait_seconds)},
                        wait_ctx=wait_ctx,
                    )
                return build_job_snapshot(raced_existing)
    except Exception:
        if slot_held:
            release_launch_slot()
        release_thread_claim_on_abort(initial_thread_id, job_id, revert_turn_index=(mode == "reply"))
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    stdin_fd: Optional[int] = None
    stdout_fd: Optional[int] = None
    stderr_fd: Optional[int] = None
    proc: Optional[subprocess.Popen[bytes]] = None
    done_event = threading.Event()

    try:
        if prompt_stdin is not None:
            stdin_fd = os.open(str(prompt_path), os.O_RDONLY)
        stdout_fd = os.open(str(events_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        stderr_fd = os.open(str(stderr_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(stdout_fd, 0o600)
            os.fchmod(stderr_fd, 0o600)
        except OSError:
            pass

        with JOBS_LOCK:
            proc = subprocess.Popen(
                cmd,
                cwd=str(exec_cwd),
                stdin=stdin_fd if stdin_fd is not None else subprocess.DEVNULL,
                stdout=stdout_fd,
                stderr=stderr_fd,
                env=build_child_env(cmd[0], secret_env),
                close_fds=True,
                start_new_session=True,
            )
            live = LiveJob(job_id=job_id, proc=proc, done_event=done_event)
            live.waiters = 1 if wait_seconds > 0 else 0
            LIVE_JOBS[job_id] = live
            RESERVED_LAUNCH_SLOTS_DEC = True
        release_launch_slot()
        slot_held = False

        _, proc_sig = get_process_identity(proc.pid)

        def _mark_running(cur: Dict[str, Any]) -> None:
            cur["pid"] = proc.pid  # type: ignore[union-attr]
            cur["proc_sig"] = proc_sig
            if cur.get("status") == "starting":
                cur["status"] = "running"
            cur["started_at"] = time.time()

        update_job_meta(job_dir, _mark_running)
    except Exception:
        if slot_held:
            release_launch_slot()
            slot_held = False
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=2)
            except Exception:
                pass
            with JOBS_LOCK:
                LIVE_JOBS.pop(job_id, None)
        release_thread_claim_on_abort(initial_thread_id, job_id, revert_turn_index=(mode == "reply"))

        def _mark_spawn_failed(cur: Dict[str, Any]) -> None:
            cur["status"] = "failed"
            cur["finished_at"] = time.time()

        update_job_meta(job_dir, _mark_spawn_failed)
        raise
    finally:
        for fd in (stdin_fd, stdout_fd, stderr_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _watch_early_thread_id() -> None:
        """Publish `thread.started` into `meta.json` and `threads.json` within ~100ms of launch
        so cross-process callers cannot start a competing reply before this run finishes."""
        for _ in range(40):
            if done_event.is_set():
                return
            tid = peek_thread_started_id(events_path)
            if tid:
                cur_meta = read_json_optional(meta_path) or initial_meta
                try:
                    maybe_publish_live_thread_id(job_dir, cur_meta, live, tid)
                except Exception:
                    pass
                return
            time.sleep(0.1)

    if not initial_thread_id and not ephemeral:
        threading.Thread(target=_watch_early_thread_id, name=f"tid-{job_id}", daemon=True).start()

    def _reaper() -> None:
        rc: Optional[int] = None
        try:
            rc = proc.wait()
        except Exception as exc:
            log_err(f"Error waiting on child {job_id}: {exc}")
        finally:
            try:
                try:
                    os.chmod(out_path, 0o600)
                except OSError:
                    pass
                parsed = parse_events_file(events_path, tail_lines=25, allow_worktree_probe=worktree)
                tid = parsed.get("thread_id") or initial_thread_id
                wt_path = parsed.get("worktree_path") if worktree else None
                fin_now = time.time()

                def _finalize(cur: Dict[str, Any]) -> None:
                    was_cancelled = bool(cur.get("cancel_requested") or live.cancel_requested or cur.get("status") == "cancelled")
                    # Owning reaper's observed exit overrides provisional `exited_unknown` as well as `starting`/`running`
                    if was_cancelled and rc != 0:
                        cur["status"] = "cancelled"
                    elif cur.get("status") not in DEFINITIVE_TERMINAL_STATUSES:
                        cur["status"] = "completed" if rc == 0 else "failed"
                    cur["exit_code"] = rc
                    cur["finished_at"] = fin_now
                    if tid:
                        cur["thread_id"] = tid
                    if wt_path:
                        cur["worktree_path"] = wt_path

                update_job_meta(job_dir, _finalize)

                if tid and not ephemeral:
                    clear_wt = ("worktree_path",) if clear_worktree_in_registry else ()
                    try:
                        rec_done: Dict[str, Any] = {
                            "origin_cwd": str(recorded_cwd),
                            "worktree": worktree,
                            "worktree_path": wt_path,
                            "ephemeral": False,
                            "model": model,
                            "effort": effort,
                            "provider_id": provider_id,
                            "provider_base_url": provider_base_url,
                            "speed": speed,
                            "effective_speed": effective_speed,
                            "turn_index": turn_index,
                            "active_job_id": None,
                        }
                        if conversation_id:
                            rec_done["conversation_id"] = conversation_id
                        upsert_thread_record(
                            tid,
                            rec_done,
                            expected_owner_job_id=job_id,
                            clear_keys=clear_wt,
                        )
                    except Exception as reg_exc:
                        log_err(f"Registry update warning on {job_id}: {reg_exc}")
                elif tid and ephemeral:
                    try:
                        upsert_thread_record(
                            tid,
                            {"ephemeral": True, "active_job_id": None},
                            expected_owner_job_id=job_id,
                        )
                    except Exception:
                        pass

                try:
                    live.final_snapshot = build_job_snapshot(job_id)
                except Exception:
                    live.final_snapshot = None
            finally:
                done_event.set()
                with JOBS_LOCK:
                    LIVE_JOBS.pop(job_id, None)
                prune_old_jobs(max_jobs)

    threading.Thread(target=_reaper, name=f"reaper-{job_id}", daemon=True).start()
    prune_old_jobs(max_jobs)

    if wait_seconds > 0:
        try:
            budget = compute_wait_budget(wait_seconds, wait_ctx)
            wait_on_event_or_cancel(done_event, budget, wait_ctx)
            if done_event.is_set() and live.final_snapshot is not None:
                return live.final_snapshot
        finally:
            with JOBS_LOCK:
                live.waiters = max(0, live.waiters - 1)

    return build_job_snapshot(job_id)


# ---------------------------------------------------------------------------
# Tool Handlers
# ---------------------------------------------------------------------------

def _resolve_call_speed(
    args: Dict[str, Any],
    live_default_speed: str,
    extra_config: List[str],
) -> Tuple[str, Optional[str], str]:
    """Resolve `(requested_speed, service_tier_cli_value, effective_speed)` from `fast`, `speed`,
    `extra_config`, live defaults, and `$CODEX_HOME/config.toml`."""
    raw_fast = args.get("fast")
    if raw_fast is not None and not isinstance(raw_fast, bool):
        raise ValueError("fast must be a boolean (true or false)")

    raw_speed = args.get("speed")
    parsed_speed: Optional[str] = None
    if raw_speed is not None and str(raw_speed).strip() != "":
        parsed_speed = normalize_speed_mode(raw_speed, field_name="speed")

    if raw_fast is not None and parsed_speed is not None:
        if raw_fast is True and parsed_speed in ("standard", "ultrafast"):
            raise ValueError(
                f"Conflicting arguments: fast=true cannot be combined with speed={raw_speed!r} "
                "(use fast=true for Fast mode or speed='ultrafast' alone for Ultrafast mode)"
            )
        if raw_fast is False and parsed_speed in ("fast", "ultrafast"):
            raise ValueError(f"Conflicting arguments: fast=false cannot be combined with speed={raw_speed!r}")

    if raw_fast is True:
        requested_speed = "fast"
    elif raw_fast is False:
        requested_speed = "standard"
    elif parsed_speed is not None:
        requested_speed = parsed_speed
    else:
        requested_speed = live_default_speed

    # Check if caller explicitly supplied `-c service_tier=...` in extra_config
    explicit_extra_tier: Optional[str] = None
    for kv in extra_config:
        m = re.match(r"^\s*service_tier\s*=\s*(.+)$", kv)
        if m:
            explicit_extra_tier = m.group(1).strip().strip("\"'").lower()

    if explicit_extra_tier is not None:
        eff_from_extra = (
            "fast"
            if explicit_extra_tier in ("priority", "fast")
            else ("ultrafast" if explicit_extra_tier == "ultrafast" else "standard")
        )
        return (requested_speed, None, eff_from_extra)

    service_tier = SPEED_TO_SERVICE_TIER.get(requested_speed)
    effective_speed = detect_codex_config_speed() if requested_speed == "inherit" else requested_speed
    return (requested_speed, service_tier, effective_speed)


def validate_common_args(
    args: Dict[str, Any],
    *,
    default_effort: Optional[str] = None,
    allow_worktree: bool = True,
) -> Dict[str, Any]:
    raw_provider = args.get("provider")
    provider_override: Optional[str] = None
    if raw_provider is not None:
        if not isinstance(raw_provider, str):
            raise ValueError("provider must be a string")
        p_clean = raw_provider.strip().lower()
        if p_clean:
            if p_clean not in VALID_PROVIDERS:
                raise ValueError(f"Invalid provider {raw_provider!r}. Must be one of {VALID_PROVIDERS}")
            provider_override = p_clean

    (
        codex_bin,
        live_default_model,
        live_default_effort,
        live_default_speed,
        live_max_jobs,
        secret_env,
        provider_prof,
    ) = get_live_defaults(provider_override=provider_override)
    effective_default_effort = default_effort if default_effort is not None else live_default_effort

    cwd_raw = args.get("cwd") or os.path.expanduser("~")
    cwd = Path(os.path.expanduser(str(cwd_raw))).resolve()
    if not cwd.is_dir():
        raise ValueError(f"cwd does not exist or is not a directory: {cwd}")

    sandbox = str(args.get("sandbox") or "read-only")
    if sandbox not in VALID_SANDBOXES:
        raise ValueError(f"Invalid sandbox '{sandbox}'. Must be one of {VALID_SANDBOXES}")

    effort = args.get("effort")
    if effort is None or str(effort).strip() == "":
        effort = effective_default_effort
    if effort is not None:
        effort = str(effort).strip().lower()
        if effort == "":
            effort = None
        elif effort not in VALID_EFFORTS:
            raise ValueError(f"Invalid effort '{effort}'. Must be one of {VALID_EFFORTS}")
        elif provider_prof["provider_id"] == "deepseek" and effort in ("max", "ultra"):
            # DeepSeek /v1/responses natively supports `none | low | high | max` (mapping `ultra` -> `max`);
            # keep `none` if the user explicitly configured DeepSeek in non-thinking mode.
            effort = "none" if provider_prof.get("effort") == "none" else "max"
        elif (
            provider_prof["provider_id"] not in ("codex_login", "openai_api", "deepseek")
            and effort in ("max", "ultra")
            and provider_prof.get("effort") not in ("max", "ultra")
        ):
            # Other third-party /responses endpoints (OpenRouter, Ollama, LM Studio, Custom) do not accept
            # OpenAI's proprietary `max`/`ultra` tiers; adapt automatically to the provider's configured effort.
            effort = str(provider_prof.get("effort") or "high")

    model = args.get("model")
    if model is not None:
        model = str(model).strip() or None
    if model is None:
        model = live_default_model

    worktree = bool(args.get("worktree", False))
    if worktree and not allow_worktree:
        raise ValueError("worktree=true is only supported on codex_run (Codex CLI rejects --worktree on resume/review)")
    if worktree and not is_git_repo(cwd):
        raise ValueError(f"worktree=true requires cwd to be inside a Git repository: {cwd}")

    images_raw = args.get("images") or []
    if not isinstance(images_raw, list):
        raise ValueError("images must be a list of file paths")
    images: List[str] = []
    for img in images_raw:
        p = Path(os.path.expanduser(str(img))).resolve()
        if not p.is_file():
            raise ValueError(f"Image file not found: {p}")
        images.append(str(p))

    add_dirs_raw = args.get("add_dirs") or []
    if not isinstance(add_dirs_raw, list):
        raise ValueError("add_dirs must be a list of directory paths")
    add_dirs: List[str] = []
    for d in add_dirs_raw:
        p = Path(os.path.expanduser(str(d))).resolve()
        if not p.is_dir():
            raise ValueError(f"add_dir does not exist or is not a directory: {p}")
        add_dirs.append(str(p))

    extra_config_raw = args.get("extra_config") or []
    if not isinstance(extra_config_raw, list):
        raise ValueError("extra_config must be a list of 'key=value' strings")
    extra_config = [str(c) for c in extra_config_raw if str(c).strip()]
    for kv in extra_config:
        if re.match(r"^\s*model_providers?(?:\s*=|\.)", kv):
            raise ValueError(
                "Do not override model_provider or model_providers in extra_config; "
                "configure providers in Co -> Settings or pass provider=..."
            )

    requested_speed, service_tier, effective_speed = _resolve_call_speed(args, live_default_speed, extra_config)
    raw_speed_arg = args.get("speed")
    norm_speed_arg = (
        normalize_speed_mode(raw_speed_arg, field_name="speed")
        if (raw_speed_arg is not None and str(raw_speed_arg).strip() != "")
        else None
    )
    caller_forced_fast = (args.get("fast") is True) or (norm_speed_arg in ("fast", "ultrafast"))
    if not provider_prof.get("supports_fast_tier", True) and not caller_forced_fast:
        has_explicit_tier = any(re.match(r"^\s*service_tier\s*=", kv) for kv in extra_config)
        if not has_explicit_tier:
            requested_speed = "standard"
            service_tier = "default"
            effective_speed = "standard"

    provider_cli_flags, provider_secret_env = _build_provider_cli_overrides(provider_prof)
    merged_secret_env = dict(secret_env)
    merged_secret_env.update(provider_secret_env)
    if provider_prof["provider_id"] != "codex_login" and not model:
        raise ValueError(
            f"Provider '{provider_prof['name']}' requires a model slug. "
            "Open Co -> Settings to set a model name (or pass `model=...`)."
        )

    wait_seconds = args.get("wait_seconds", DEFAULT_WAIT_SECONDS)
    try:
        wait_seconds = int(wait_seconds)
    except (TypeError, ValueError):
        raise ValueError("wait_seconds must be an integer")
    wait_seconds = max(0, min(wait_seconds, MAX_WAIT_SECONDS))

    web_search = bool(args.get("web_search", False))
    output_schema = args.get("output_schema")
    if output_schema is not None and not isinstance(output_schema, dict):
        raise ValueError("output_schema must be a JSON object (dict)")

    request_id = str(args.get("request_id") or "").strip() or None
    if request_id and len(request_id) > 128:
        raise ValueError("request_id must be <= 128 characters")

    raw_cid = args.get("conversation_id")
    conversation_id: Optional[str] = None
    if raw_cid is not None:
        if not isinstance(raw_cid, str):
            raise ValueError("conversation_id must be a string")
        cid_clean = raw_cid.strip()
        if cid_clean:
            if not CONVERSATION_ID_RE.match(cid_clean):
                raise ValueError(f"Invalid conversation_id format: {raw_cid!r}")
            conversation_id = cid_clean

    return {
        "codex_bin": codex_bin,
        "cwd": cwd,
        "sandbox": sandbox,
        "effort": effort,
        "model": model,
        "provider_id": provider_prof["provider_id"],
        "provider_base_url": str(provider_prof.get("base_url") or ""),
        "provider_cli_flags": provider_cli_flags,
        "speed": requested_speed,
        "service_tier": service_tier,
        "effective_speed": effective_speed,
        "worktree": worktree,
        "images": images,
        "add_dirs": add_dirs,
        "extra_config": extra_config,
        "wait_seconds": wait_seconds,
        "web_search": web_search,
        "output_schema": output_schema,
        "request_id": request_id,
        "conversation_id": conversation_id,
        "max_jobs": live_max_jobs,
        "secret_env": merged_secret_env,
    }


def _attach_existing_request_if_present(
    request_id: Optional[str],
    wait_seconds: int,
    wait_ctx: Optional[RequestWaitContext],
) -> Optional[Dict[str, Any]]:
    existing_jid = lookup_existing_request_job(request_id)
    if not existing_jid:
        return None
    if wait_seconds > 0:
        return handle_codex_wait({"job_id": existing_jid, "timeout_seconds": wait_seconds}, wait_ctx=wait_ctx)
    return build_job_snapshot(existing_jid)


def handle_codex_run(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required and cannot be empty")

    cfg = validate_common_args(args, default_effort=None, allow_worktree=True)
    ephemeral = bool(args.get("ephemeral", False))
    if cfg["worktree"] and ephemeral:
        raise ValueError("Codex CLI does not support combining worktree=true with ephemeral=true")

    existing = _attach_existing_request_if_present(cfg["request_id"], cfg["wait_seconds"], wait_ctx)
    if existing is not None:
        return existing

    job_dir = make_job_dir("run")
    out_path = job_dir / "last_message.md"
    git_ctx = capture_git_context(cfg["cwd"])

    cmd: List[str] = [cfg["codex_bin"], "-a", "never"]
    if cfg["web_search"]:
        cmd.append("--search")
    cmd.extend(["exec", "-s", cfg["sandbox"], "-C", str(cfg["cwd"])])
    if ephemeral:
        cmd.append("--ephemeral")
    if cfg["worktree"]:
        cmd.append("--worktree")
    elif not is_git_repo(cfg["cwd"]):
        cmd.append("--skip-git-repo-check")
    for d in cfg["add_dirs"]:
        cmd.extend(["--add-dir", d])
    if cfg["model"]:
        cmd.extend(["-m", cfg["model"]])
    if cfg["provider_cli_flags"]:
        cmd.extend(cfg["provider_cli_flags"])
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
    if cfg["service_tier"]:
        cmd.extend(["-c", f'service_tier="{cfg["service_tier"]}"'])
    for kv in cfg["extra_config"]:
        cmd.extend(["-c", kv])
    for img in cfg["images"]:
        cmd.extend(["-i", img])
    if cfg["output_schema"] is not None:
        schema_path = job_dir / "output_schema.json"
        atomic_write_json(schema_path, cfg["output_schema"])
        cmd.extend(["--output-schema", str(schema_path)])

    cmd.extend(["--json", "--color", "never", "-o", str(out_path), "-"])

    return spawn_codex_job(
        mode="run",
        cmd=cmd,
        exec_cwd=cfg["cwd"],
        recorded_cwd=cfg["cwd"],
        clear_worktree_in_registry=False,
        prompt_stdin=prompt,
        sandbox=cfg["sandbox"],
        effort=cfg["effort"],
        model=cfg["model"],
        provider_id=cfg["provider_id"],
        provider_base_url=cfg["provider_base_url"],
        speed=cfg["speed"],
        effective_speed=cfg["effective_speed"],
        worktree=cfg["worktree"],
        ephemeral=ephemeral,
        turn_index=1,
        max_jobs=cfg["max_jobs"],
        secret_env=cfg["secret_env"],
        git_context=git_ctx,
        request_id=cfg["request_id"],
        conversation_id=cfg["conversation_id"],
        initial_thread_id=None,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
        wait_ctx=wait_ctx,
    )


def handle_codex_reply(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    thread_id = str(args.get("thread_id") or "").strip()
    if not thread_id:
        raise ValueError("thread_id is required to resume a Codex session")
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required and cannot be empty")

    # Resolve retried request_id FIRST before checking competing active turns on thread_id!
    req_id_early = str(args.get("request_id") or "").strip() or None
    wait_early = int(args.get("wait_seconds", DEFAULT_WAIT_SECONDS))
    existing = _attach_existing_request_if_present(req_id_early, max(0, min(wait_early, MAX_WAIT_SECONDS)), wait_ctx)
    if existing is not None:
        return existing

    # Also check in-memory live jobs whose early `thread.started` matches `thread_id`
    with JOBS_LOCK:
        active_live_ids = [jid for jid, lj in LIVE_JOBS.items() if lj.proc.poll() is None]
    for live_jid in active_live_ids:
        ev_tid = peek_thread_started_id(STATE_DIR / live_jid / "events.jsonl")
        if ev_tid == thread_id:
            raise ValueError(
                f"Thread {thread_id} already has an active turn running (job_id={live_jid}). "
                f"Call codex_wait(job_id='{live_jid}') before sending another reply."
            )

    caller_supplied_cwd = bool(args.get("cwd") and str(args.get("cwd")).strip())
    job_dir = make_job_dir("reply")

    try:
        claimed = claim_or_prepare_reply_turn(thread_id, job_dir.name, caller_supplied_cwd)
        reply_args = dict(args)
        inherited_worktree = bool(claimed.get("worktree", False)) and not caller_supplied_cwd

        if not caller_supplied_cwd:
            candidates = (
                [claimed.get("worktree_path"), claimed.get("origin_cwd")]
                if inherited_worktree
                else [claimed.get("origin_cwd")]
            )
            for cand in candidates:
                if cand and Path(str(cand)).is_dir():
                    reply_args["cwd"] = str(cand)
                    break
        if not reply_args.get("provider") and claimed.get("provider_id"):
            reply_args["provider"] = str(claimed["provider_id"])
        if not reply_args.get("model") and claimed.get("model"):
            reply_args["model"] = str(claimed["model"])
        if not reply_args.get("effort") and claimed.get("effort"):
            reply_args["effort"] = str(claimed["effort"])
        if (
            reply_args.get("fast") is None
            and not reply_args.get("speed")
            and claimed.get("speed") in ("standard", "fast", "ultrafast")
        ):
            reply_args["speed"] = str(claimed["speed"])
        if not reply_args.get("conversation_id") and claimed.get("conversation_id"):
            reply_args["conversation_id"] = str(claimed["conversation_id"])

        cfg = validate_common_args(reply_args, default_effort=None, allow_worktree=False)
        orig_base = str(claimed.get("provider_base_url") or "").strip()
        cur_base = str(cfg.get("provider_base_url") or "").strip()
        if not args.get("provider") and orig_base and cur_base:
            o_sp = urllib.parse.urlsplit(orig_base)
            c_sp = urllib.parse.urlsplit(cur_base)
            if (o_sp.scheme.lower(), o_sp.netloc.lower()) != (c_sp.scheme.lower(), c_sp.netloc.lower()):
                raise ValueError(
                    f"Provider '{cfg['provider_id']}' Base URL changed since thread {thread_id} started "
                    f"({o_sp.netloc} -> {c_sp.netloc}); start a fresh codex_run or pass provider='{cfg['provider_id']}' explicitly."
                )
    except Exception:
        release_thread_claim_on_abort(thread_id, job_dir.name, revert_turn_index=True)
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    out_path = job_dir / "last_message.md"
    git_ctx = capture_git_context(cfg["cwd"])

    cmd: List[str] = [cfg["codex_bin"], "-a", "never"]
    if cfg["web_search"]:
        cmd.append("--search")
    cmd.extend(["exec", "-s", cfg["sandbox"]])
    if caller_supplied_cwd:
        cmd.extend(["-C", str(cfg["cwd"])])
    for d in cfg["add_dirs"]:
        cmd.extend(["--add-dir", d])
    cmd.append("resume")

    if not is_git_repo(cfg["cwd"]) and not inherited_worktree:
        cmd.append("--skip-git-repo-check")
    if cfg["model"]:
        cmd.extend(["-m", cfg["model"]])
    if cfg["provider_cli_flags"]:
        cmd.extend(cfg["provider_cli_flags"])
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
    if cfg["service_tier"]:
        cmd.extend(["-c", f'service_tier="{cfg["service_tier"]}"'])
    for kv in cfg["extra_config"]:
        cmd.extend(["-c", kv])
    for img in cfg["images"]:
        cmd.extend(["-i", img])
    if cfg["output_schema"] is not None:
        schema_path = job_dir / "output_schema.json"
        atomic_write_json(schema_path, cfg["output_schema"])
        cmd.extend(["--output-schema", str(schema_path)])

    cmd.extend(["--json", "-o", str(out_path), thread_id, "-"])

    return spawn_codex_job(
        mode="reply",
        cmd=cmd,
        exec_cwd=cfg["cwd"],
        recorded_cwd=cfg["cwd"],
        clear_worktree_in_registry=caller_supplied_cwd,
        prompt_stdin=prompt,
        sandbox=cfg["sandbox"],
        effort=cfg["effort"],
        model=cfg["model"],
        provider_id=cfg["provider_id"],
        provider_base_url=cfg["provider_base_url"],
        speed=cfg["speed"],
        effective_speed=cfg["effective_speed"],
        worktree=inherited_worktree,
        ephemeral=False,
        turn_index=int(claimed.get("turn_index") or 2),
        max_jobs=cfg["max_jobs"],
        secret_env=cfg["secret_env"],
        git_context=git_ctx,
        request_id=cfg["request_id"],
        conversation_id=cfg["conversation_id"],
        initial_thread_id=thread_id,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
        wait_ctx=wait_ctx,
    )


def handle_codex_review(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    unknown_keys = sorted(set(args.keys()) - ALLOWED_REVIEW_KEYS)
    if unknown_keys:
        raise ValueError(
            f"codex_review rejected unsupported argument(s): {', '.join(unknown_keys)}. "
            "Reviews run strictly read-only without arbitrary -c config overrides."
        )

    review_args = dict(args)
    review_args["sandbox"] = "read-only"
    cfg = validate_common_args(review_args, default_effort=None, allow_worktree=False)

    if not is_git_repo(cfg["cwd"]):
        raise ValueError(f"codex_review requires cwd to be inside a Git repository: {cfg['cwd']}")

    scope = str(args.get("scope") or "uncommitted").strip().lower()
    base_branch = str(args.get("base_branch") or "").strip()
    commit_sha = str(args.get("commit_sha") or "").strip()
    title = str(args.get("title") or "").strip()
    custom_prompt = str(args.get("prompt") or "").strip()

    if scope not in ("uncommitted", "base", "commit", "custom"):
        raise ValueError("scope must be one of: uncommitted, base, commit, custom")
    if scope == "base" and not base_branch:
        raise ValueError("base_branch is required when scope='base'")
    if scope == "commit" and not commit_sha:
        raise ValueError("commit_sha is required when scope='commit'")
    if scope == "custom" and not custom_prompt:
        raise ValueError("prompt is required when scope='custom'")

    existing = _attach_existing_request_if_present(cfg["request_id"], cfg["wait_seconds"], wait_ctx)
    if existing is not None:
        return existing

    # Fail fast if scope='base' references a non-existent ref or unrelated history
    git_ctx = capture_git_context(
        cfg["cwd"],
        base_branch=base_branch if scope == "base" else None,
        require_merge_base=(scope == "base"),
    )

    job_dir = make_job_dir("review")
    out_path = job_dir / "last_message.md"
    ephemeral = bool(args.get("ephemeral", True))

    if custom_prompt and scope in ("uncommitted", "base", "commit"):
        if scope == "uncommitted":
            target_desc = (
                "all uncommitted changes in the working tree (`git status --short`, "
                "unstaged `git diff`, staged `git diff --cached`, and untracked files)"
            )
        elif scope == "base":
            mb = (git_ctx or {}).get("merge_base")
            assert mb, "merge_base must be resolved when scope='base'"
            target_desc = (
                f"all changes relative to merge-base `{mb}` (branch `{base_branch}`) "
                f"using `git diff {mb}` (includes committed, staged, and unstaged tracked changes) "
                f"plus `git ls-files --others --exclude-standard`"
            )
        else:
            target_desc = f"commit `{commit_sha}` (`git show {commit_sha}`)"

        full_prompt = (
            f"Perform a rigorous, adversarial code review of {target_desc} in `{cfg['cwd']}`.\n"
            f"Do NOT modify any files.\n"
            f"Prioritize concrete bugs, numerical/statistical/data-leakage errors, edge cases, "
            f"race conditions, security risks, and regressions over style nitpicks.\n"
            f"Prove each finding with a read-only probe, counterexample, or command output against the real code "
            f"whenever possible: tag verified defects `[PROVEN]` (with exact command + observed vs expected output) "
            f"and unrun deductions `[STATIC]`; omit speculative style or hypothetical future-change noise.\n"
            f"Cite exact file paths and line numbers for every finding, ranked by severity.\n\n"
            f"Specific review focus from orchestrator:\n{custom_prompt}\n"
        )
        cmd: List[str] = [
            cfg["codex_bin"],
            "-a",
            "never",
            "exec",
            "-s",
            "read-only",
            "-C",
            str(cfg["cwd"]),
        ]
        if ephemeral:
            cmd.append("--ephemeral")
        if cfg["model"]:
            cmd.extend(["-m", cfg["model"]])
        if cfg["provider_cli_flags"]:
            cmd.extend(cfg["provider_cli_flags"])
        if cfg["effort"]:
            cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
        if cfg["service_tier"]:
            cmd.extend(["-c", f'service_tier="{cfg["service_tier"]}"'])
        cmd.extend(["--json", "--color", "never", "-o", str(out_path), "-"])
        return spawn_codex_job(
            mode="review",
            cmd=cmd,
            exec_cwd=cfg["cwd"],
            recorded_cwd=cfg["cwd"],
            clear_worktree_in_registry=False,
            prompt_stdin=full_prompt,
            sandbox="read-only",
            effort=cfg["effort"],
            model=cfg["model"],
            provider_id=cfg["provider_id"],
            speed=cfg["speed"],
            effective_speed=cfg["effective_speed"],
            worktree=False,
            ephemeral=ephemeral,
            turn_index=1,
            max_jobs=cfg["max_jobs"],
            secret_env=cfg["secret_env"],
            git_context=git_ctx,
            request_id=cfg["request_id"],
            conversation_id=cfg["conversation_id"],
            initial_thread_id=None,
            job_dir=job_dir,
            wait_seconds=cfg["wait_seconds"],
            wait_ctx=wait_ctx,
        )

    cmd = [
        cfg["codex_bin"],
        "-a",
        "never",
        "exec",
        "-s",
        "read-only",
        "-C",
        str(cfg["cwd"]),
        "review",
    ]
    if ephemeral:
        cmd.append("--ephemeral")
    if scope == "uncommitted":
        cmd.append("--uncommitted")
    elif scope == "base":
        cmd.extend(["--base", base_branch])
    elif scope == "commit":
        cmd.extend(["--commit", commit_sha])
    if title:
        cmd.extend(["--title", title])
    if cfg["model"]:
        cmd.extend(["-m", cfg["model"]])
    if cfg["provider_cli_flags"]:
        cmd.extend(cfg["provider_cli_flags"])
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
    if cfg["service_tier"]:
        cmd.extend(["-c", f'service_tier="{cfg["service_tier"]}"'])
    cmd.extend(["--json", "-o", str(out_path)])

    prompt_stdin: Optional[str] = None
    if scope == "custom":
        cmd.append("-")
        prompt_stdin = custom_prompt

    return spawn_codex_job(
        mode="review",
        cmd=cmd,
        exec_cwd=cfg["cwd"],
        recorded_cwd=cfg["cwd"],
        clear_worktree_in_registry=False,
        prompt_stdin=prompt_stdin,
        sandbox="read-only",
        effort=cfg["effort"],
        model=cfg["model"],
        provider_id=cfg["provider_id"],
        provider_base_url=cfg["provider_base_url"],
        speed=cfg["speed"],
        effective_speed=cfg["effective_speed"],
        worktree=False,
        ephemeral=ephemeral,
        turn_index=1,
        max_jobs=cfg["max_jobs"],
        secret_env=cfg["secret_env"],
        git_context=git_ctx,
        request_id=cfg["request_id"],
        conversation_id=cfg["conversation_id"],
        initial_thread_id=None,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
        wait_ctx=wait_ctx,
    )


def handle_codex_wait(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    job_id = str(args.get("job_id") or "").strip()
    job_dir = resolve_job_dir(job_id)

    requested_timeout = max(1, min(int(args.get("timeout_seconds", 90)), MAX_WAIT_SECONDS))
    tail_lines = max(1, min(int(args.get("tail_lines", 25)), 200))
    budget = compute_wait_budget(requested_timeout, wait_ctx)

    with JOBS_LOCK:
        live = LIVE_JOBS.get(job_id)
        if live is not None:
            live.waiters += 1

    if live is not None:
        try:
            wait_on_event_or_cancel(live.done_event, budget, wait_ctx)
            if live.done_event.is_set() and live.final_snapshot is not None and tail_lines == 25:
                return live.final_snapshot
        finally:
            with JOBS_LOCK:
                live.waiters = max(0, live.waiters - 1)
    else:
        meta = read_json_optional(job_dir / "meta.json")
        if not meta:
            raise ValueError(f"Unknown job_id: {job_id}")
        deadline = time.monotonic() + budget
        while time.monotonic() < deadline and not (wait_ctx and wait_ctx.cancel_event.is_set()):
            st = meta.get("status")
            if st in TERMINAL_STATUSES:
                break
            if st == "starting" and not meta.get("pid"):
                if not is_bridge_owner_alive(meta) and (time.time() - float(meta.get("created_at") or 0.0)) >= 30.0:
                    break
            elif check_recorded_process_state(meta.get("pid"), meta.get("proc_sig")) == "dead" and not is_bridge_owner_alive(meta):
                break
            time.sleep(0.35)
            meta = read_json_optional(job_dir / "meta.json") or meta

    return build_job_snapshot(job_id, tail_lines=tail_lines)


def _list_sorted_job_dirs() -> List[Path]:
    """List valid job receipt directories newest-first, tolerating concurrent pruning without raising."""
    if not STATE_DIR.exists():
        return []
    entries: List[Tuple[float, Path]] = []
    try:
        candidates = list(STATE_DIR.iterdir())
    except OSError:
        return []
    for p in candidates:
        try:
            if not p.is_dir() or p.is_symlink() or not JOB_ID_RE.match(p.name):
                continue
            meta_p = p / "meta.json"
            if not meta_p.exists() or meta_p.is_symlink():
                continue
            entries.append((p.stat().st_mtime, p))
        except OSError:
            continue
    entries.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in entries]


def handle_codex_status(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        limit = max(1, min(int(args.get("limit", 10)), 50))
        jobs: List[Dict[str, Any]] = []
        dirs = _list_sorted_job_dirs()
        if dirs:
            now = time.time()
            with JOBS_LOCK:
                live_map = dict(LIVE_JOBS)
            for d in dirs[:limit]:
                meta = read_json_optional(d / "meta.json")
                if not meta:
                    continue
                meta = reconcile_orphaned_job_if_needed(d, meta, live_map.get(d.name))
                started = float(meta.get("started_at") or meta.get("created_at") or now)
                fin = meta.get("finished_at")
                elapsed = round(max(0.0, (float(fin) if fin is not None else now) - started), 2)
                ephemeral = bool(meta.get("ephemeral", False))
                jobs.append(
                    {
                        "job_id": d.name,
                        "mode": meta.get("mode"),
                        "status": meta.get("status"),
                        "thread_id": None if ephemeral else meta.get("thread_id"),
                        "turn_index": int(meta.get("turn_index") or 1),
                        "ephemeral": ephemeral,
                        "effort": meta.get("effort"),
                        "model": meta.get("model"),
                        "speed": meta.get("effective_speed"),
                        "sandbox": meta.get("sandbox"),
                        "elapsed_seconds": elapsed,
                        "cwd": meta.get("cwd"),
                    }
                )
        return {"jobs": jobs, "state_dir": str(STATE_DIR)}

    tail_lines = max(1, min(int(args.get("tail_lines", 25)), 200))
    return build_job_snapshot(job_id, tail_lines=tail_lines)


def handle_codex_cancel(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    job_id = str(args.get("job_id") or "").strip()
    job_dir = resolve_job_dir(job_id)
    meta = read_json_optional(job_dir / "meta.json")
    if not meta:
        raise ValueError(f"Unknown job_id: {job_id}")

    if meta.get("status") in TERMINAL_STATUSES:
        snap = build_job_snapshot(job_id, tail_lines=10)
        snap["already_terminal"] = True
        snap["terminated_process"] = False
        return snap

    with JOBS_LOCK:
        live = LIVE_JOBS.get(job_id)

    terminated = False
    confirmed_dead = False

    if live is not None:
        with live.signal_lock:
            if live.proc.poll() is None:
                # Record cancel_requested BEFORE signalling so the reaper publishes `cancelled` consistently
                live.cancel_requested = True
                update_job_meta(job_dir, lambda cur: cur.__setitem__("cancel_requested", True))
                try:
                    os.killpg(live.proc.pid, signal.SIGTERM)
                    terminated = True
                except ProcessLookupError:
                    confirmed_dead = True
                except OSError:
                    try:
                        live.proc.terminate()
                        terminated = True
                    except OSError:
                        pass

                live.done_event.wait(timeout=3.0)
                if live.proc.poll() is None:
                    try:
                        os.killpg(live.proc.pid, signal.SIGKILL)
                        terminated = True
                    except ProcessLookupError:
                        confirmed_dead = True
                    except OSError:
                        try:
                            live.proc.kill()
                            terminated = True
                        except OSError:
                            pass
                    live.done_event.wait(timeout=2.0)

            confirmed_dead = live.proc.poll() is not None
        if confirmed_dead:
            live.done_event.wait(timeout=1.0)
    else:
        pid = meta.get("pid")
        proc_sig = meta.get("proc_sig")
        if check_recorded_process_state(pid, proc_sig) == "match":
            update_job_meta(job_dir, lambda cur: cur.__setitem__("cancel_requested", True))
            try:
                os.killpg(int(pid), signal.SIGTERM)  # type: ignore[arg-type]
                terminated = True
            except ProcessLookupError:
                confirmed_dead = True
            except OSError:
                try:
                    os.kill(int(pid), signal.SIGTERM)  # type: ignore[arg-type]
                    terminated = True
                except OSError:
                    pass

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and check_recorded_process_state(pid, proc_sig) == "match":
                time.sleep(0.2)
            if check_recorded_process_state(pid, proc_sig) == "match":
                try:
                    os.killpg(int(pid), signal.SIGKILL)  # type: ignore[arg-type]
                    terminated = True
                except OSError:
                    try:
                        os.kill(int(pid), signal.SIGKILL)  # type: ignore[arg-type]
                        terminated = True
                    except OSError:
                        pass
                time.sleep(0.2)
            confirmed_dead = check_recorded_process_state(pid, proc_sig) == "dead"

            if confirmed_dead and terminated:
                def _mark_orphan_cancelled(cur: Dict[str, Any]) -> None:
                    if cur.get("status") not in DEFINITIVE_TERMINAL_STATUSES:
                        cur["status"] = "cancelled"
                    if cur.get("finished_at") is None:
                        cur["finished_at"] = time.time()

                meta = update_job_meta(job_dir, _mark_orphan_cancelled)
                tid = meta.get("thread_id")
                if tid:
                    upsert_thread_record(str(tid), {"active_job_id": None}, expected_owner_job_id=job_id)

    snap = build_job_snapshot(job_id, tail_lines=10)
    snap["terminated_process"] = terminated
    return snap


# ---------------------------------------------------------------------------
# Co (Codex Collab) MCP App Console Handlers & UI Resource Loader
# ---------------------------------------------------------------------------

_TITLE_SKIP_PREFIXES: Tuple[str, ...] = (
    "you are an ",
    "you are a ",
    "you are the ",
    "act as an ",
    "act as a ",
    "act as the ",
    "non-negotiable",
    "do not modify",
    "inspect only",
    "verify with",
    "repo root:",
    "working dir:",
)
_REVIEW_WRAPPER_MARKER = "Specific review focus from orchestrator:\n"


def _format_project_label(cwd: Optional[str]) -> Tuple[str, str]:
    home = os.path.expanduser("~").rstrip("/")
    raw = str(cwd or "").strip()
    if not raw:
        return ("Workspace", "~")
    norm = raw.rstrip("/") or "/"
    if norm == home:
        return ("Home", "~")
    pretty = ("~" + norm[len(home) :]) if (home and norm.startswith(home + "/")) else norm
    proj = Path(norm).name or "Workspace"
    return (proj, pretty)


def _clean_inline_to_plain(text: str) -> str:
    home = os.path.expanduser("~").rstrip("/")
    s = text.strip()
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    if home:
        s = s.replace(home + "/Projects/", "").replace(home + "/", "~/")
    s = re.sub(r"^>+\s*", "", s)
    s = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", s)
    s = s.replace("**", "").replace("__", "").replace("`", "").replace("(*\"", "(\"").replace("\"*)", "\")")
    s = re.sub(r'^[\u201c"\'*]+|[\u201d"\'*]+$', "", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _strip_review_boilerplate(raw_prompt: str) -> str:
    if _REVIEW_WRAPPER_MARKER in raw_prompt:
        return raw_prompt.split(_REVIEW_WRAPPER_MARKER, 1)[1].strip()
    return raw_prompt.strip()


def _extract_human_title(job_dir: Path, meta: Dict[str, Any], max_chars: int = 104) -> str:
    prompt_file = job_dir / "prompt.txt"
    raw = ""
    if prompt_file.exists() and not prompt_file.is_symlink() and prompt_file.is_file():
        try:
            with open(prompt_file, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read(3200)
        except Exception:
            raw = ""

    body = _strip_review_boilerplate(raw)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("```")]

    def _clip(candidate: str) -> str:
        return (candidate[: max_chars - 1].rstrip() + "…") if len(candidate) > max_chars else candidate

    for idx, ln in enumerate(lines):
        if re.match(r"^#{1,3}\s*(Objective|Goal|Task|Question)\b", ln, re.I):
            for nxt in lines[idx + 1 : idx + 6]:
                if nxt.startswith("#"):
                    break
                c = _clean_inline_to_plain(nxt)
                if len(c) >= 6 and not any(c.lower().startswith(p) for p in _TITLE_SKIP_PREFIXES):
                    return _clip(c)

    for ln in lines[:6]:
        if ln.startswith(">"):
            q = re.sub(r'^>+\s*(?:[^:\uff1a]{1,14}[:\uff1a]\s*(?=[\u201c"\'`]))?', "", ln)
            c = _clean_inline_to_plain(q)
            if len(c) >= 8:
                return _clip(c)

    for ln in lines[:12]:
        if ln.startswith("#") or re.match(r"^---+$", ln) or ln.endswith("\uff1a") or ln.endswith(":"):
            continue
        c = _clean_inline_to_plain(ln)
        if any(c.lower().startswith(p) for p in _TITLE_SKIP_PREFIXES):
            m_on = re.search(r"\bon\s+\*\*([^*]+)\*\*", ln)
            if m_on:
                extracted = _clean_inline_to_plain(m_on.group(1))
                if len(extracted) >= 6:
                    return _clip(extracted)
            continue
        if len(c) >= 6:
            return _clip(c)

    if lines:
        fallback = _clean_inline_to_plain(lines[0].lstrip("#").strip())
        if fallback:
            return _clip(fallback)

    mode = str(meta.get("mode") or "run")
    proj, _ = _format_project_label(meta.get("cwd"))
    return f"Code review · {proj}" if mode == "review" else f"Reasoning run · {proj}"


def _clean_activity_steps(raw_activity: List[str]) -> List[Dict[str, str]]:
    """Collapse noisy `/bin/zsh -lc` `[in_progress]`/`[exit=0]` pairs into clean human-readable steps."""
    steps: List[Dict[str, str]] = []
    cmd_index: Dict[str, int] = {}
    search_open_idx: Optional[int] = None

    for raw in raw_activity:
        line = str(raw or "").strip()
        if not line or line.startswith("turn.completed") or line.startswith("thread.started"):
            continue

        if line == "item.started:web_search":
            steps.append({"kind": "search", "status": "running", "text": "Web search"})
            search_open_idx = len(steps) - 1
            continue
        if line == "item.completed:web_search":
            if search_open_idx is not None and search_open_idx < len(steps):
                steps[search_open_idx]["status"] = "done"
                search_open_idx = None
            else:
                steps.append({"kind": "search", "status": "done", "text": "Web search"})
            continue

        if line.startswith("agent_message:"):
            note = line[len("agent_message:") :].strip()
            if note:
                steps.append({"kind": "note", "status": "done", "text": note})
            continue

        if line.startswith("cmd:"):
            body = line[4:].strip()
            st = "done"
            m_tail = re.search(r"\s+\[(in_progress|exit=-?\d+)\]$", body)
            if m_tail:
                tag = m_tail.group(1)
                body = body[: m_tail.start()].strip()
                if tag == "in_progress":
                    st = "running"
                elif tag == "exit=0":
                    st = "done"
                else:
                    st = "err"

            # Strip shell wrapper `/bin/zsh -lc '...'` or `/bin/bash -lc "..."`
            m_sh = re.match(r"^(?:/usr)?/bin/(?:z|ba)?sh\s+-lc\s+(.*)$", body)
            if m_sh:
                inner = m_sh.group(1).strip()
                if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
                    inner = inner[1:-1]
                body = inner.replace('\\"', '"').replace("\\'", "'")

            body = re.sub(r"\s+", " ", body).strip()
            if body in cmd_index:
                steps[cmd_index[body]]["status"] = st
            else:
                cmd_index[body] = len(steps)
                steps.append({"kind": "cmd", "status": st, "text": body})
            continue

        steps.append({"kind": "event", "status": "done", "text": line})

    return steps


def _extract_prompt_preview(job_dir: Path, meta: Dict[str, Any], max_chars: int = 140) -> str:
    return _extract_human_title(job_dir, meta, max_chars=max_chars)


def _build_settings_payload() -> Dict[str, Any]:
    """Return UI-safe multi-provider configuration state (NEVER exposing raw API keys)."""
    cfg_override = os.environ.get("CODEX_MCP_CONFIG_PATH", "").strip()
    cfg_path = Path(cfg_override) if cfg_override else (PLUGIN_ROOT / "mcp_config.json")
    cfg = read_json_strict_if_exists(cfg_path)
    srv_env = (((cfg.get("mcpServers") or {}).get("codex_collab") or {}).get("env")) or {}
    dotenv = load_local_dotenv()
    ui_prefs, secrets_map = _read_provider_config_snapshot()
    active_pid = _resolve_active_provider_id(None, dotenv, ui_prefs, srv_env)

    providers_view: Dict[str, Dict[str, Any]] = {}
    for pid in VALID_PROVIDERS:
        prof = _resolve_provider_profile(pid, ui_prefs, secrets_map, dotenv, srv_env)
        public_prof = {k: v for k, v in prof.items() if not k.startswith("_")}
        public_prof["toml_snippet"] = _build_toml_export_snippet(prof)
        providers_view[pid] = public_prof

    raw_max = (
        dotenv.get("CODEX_MAX_JOBS")
        or ui_prefs.get("max_jobs")
        or srv_env.get("CODEX_MAX_JOBS")
        or DEFAULT_MAX_JOBS
    )
    try:
        max_jobs = max(1, int(raw_max))
    except (TypeError, ValueError):
        max_jobs = DEFAULT_MAX_JOBS

    raw_speed = (
        str(
            dotenv.get("CODEX_DEFAULT_SPEED")
            or ui_prefs.get("default_speed")
            or srv_env.get("CODEX_DEFAULT_SPEED")
            or ""
        )
        .strip()
        .lower()
    )
    default_speed = SPEED_ALIASES.get(raw_speed, DEFAULT_SPEED) if raw_speed else DEFAULT_SPEED

    return {
        "active_provider": active_pid,
        "provider_order": list(VALID_PROVIDERS),
        "providers": providers_view,
        "default_speed": default_speed,
        "codex_config_speed": detect_codex_config_speed(),
        "max_jobs": max_jobs,
        "custom_codex_bin": str(ui_prefs.get("codex_bin") or ""),
    }


def _build_engine_info() -> Dict[str, Any]:
    codex_bin = ""
    model: Optional[str] = DEFAULT_MODEL_ENV
    eff = DEFAULT_EFFORT
    default_speed = DEFAULT_SPEED
    max_jobs = DEFAULT_MAX_JOBS
    active_pid = "codex_login"
    active_label = "Codex Login"
    supports_fast = True
    auth_ready = True
    bin_err: Optional[str] = None
    try:
        codex_bin, model, eff, default_speed, max_jobs, _, prof = get_live_defaults()
        active_pid = prof["provider_id"]
        active_label = prof["name"]
        supports_fast = bool(prof.get("supports_fast_tier", True))
        auth_ready = bool(prof.get("auth_ready", True))
    except Exception as exc:
        bin_err = str(exc)
        st = _build_settings_payload()
        active_pid = st["active_provider"]
        cur_p = st["providers"].get(active_pid) or {}
        active_label = str(cur_p.get("name") or active_pid)
        model = cur_p.get("model") or model
        eff = str(cur_p.get("effort") or eff)
        supports_fast = bool(cur_p.get("supports_fast_tier", True))
        auth_ready = bool(cur_p.get("auth_ready", False))
        default_speed = st["default_speed"]
        max_jobs = st["max_jobs"]

    codex_cfg_speed = detect_codex_config_speed()
    if not supports_fast:
        effective_speed = "standard"
    else:
        effective_speed = codex_cfg_speed if default_speed == "inherit" else default_speed

    info: Dict[str, Any] = {
        "codex_bin": codex_bin,
        "codex_version": get_codex_version_cached(codex_bin) if codex_bin else "codex missing",
        "active_provider": active_pid,
        "active_provider_label": active_label,
        "supports_fast_tier": supports_fast,
        "auth_ready": auth_ready,
        "default_model": model or "default",
        "default_effort": eff,
        "default_speed": default_speed,
        "codex_config_speed": codex_cfg_speed,
        "effective_speed": effective_speed,
        "max_jobs": max_jobs,
        "max_concurrent": MAX_CONCURRENT_RUNNING,
        "state_dir": str(STATE_DIR),
        "server_version": SERVER_VERSION,
    }
    if bin_err:
        info["binary_warning"] = bin_err
    return info


def _read_bounded_file(path: Path, max_chars: int) -> Tuple[str, bool]:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return ("", False)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            chunk = f.read(max_chars + 1)
        if len(chunk) > max_chars:
            return (chunk[:max_chars], True)
        return (chunk, False)
    except Exception:
        return ("", False)


def _build_job_detail_payload(
    job_id: str,
    tail_lines: int = 80,
    max_output_chars: int = 180000,
    is_preview: bool = False,
) -> Dict[str, Any]:
    job_dir = resolve_job_dir(job_id)
    snap = build_job_snapshot(job_id, tail_lines=tail_lines, include_output=False)

    out_path = job_dir / "last_message.md"
    raw_out, out_trunc = _read_bounded_file(out_path, max_output_chars)
    output_text = raw_out.strip() if not out_trunc else raw_out
    if not output_text and snap.get("status") in TERMINAL_STATUSES:
        parsed_ev = parse_events_file(job_dir / "events.jsonl", tail_lines=10, allow_worktree_probe=False)
        if parsed_ev.get("last_agent_message"):
            fallback_msg = str(parsed_ev["last_agent_message"]).strip()
            if len(fallback_msg) > max_output_chars:
                output_text = fallback_msg[:max_output_chars]
                out_trunc = True
            else:
                output_text = fallback_msg
    if out_trunc:
        output_text = output_text + f"\n\n... [TRUNCATED AT {max_output_chars} CHARS: {out_path}]"
    snap["output"] = output_text
    snap["output_truncated"] = out_trunc
    snap["is_preview"] = is_preview

    prompt_path = job_dir / "prompt.txt"
    prompt_cap = 24000 if is_preview else 120000
    prompt_text, prompt_trunc = _read_bounded_file(prompt_path, prompt_cap)
    if prompt_trunc:
        prompt_text = prompt_text + "\n\n... [PROMPT TRUNCATED]"
    snap["prompt"] = prompt_text
    snap["clean_brief"] = _strip_review_boilerplate(prompt_text)

    meta_for_title = read_json_optional(job_dir / "meta.json") or snap
    snap["title"] = _extract_human_title(job_dir, meta_for_title)
    proj_name, pretty_cwd = _format_project_label(snap.get("cwd"))
    snap["project"] = proj_name
    snap["pretty_cwd"] = pretty_cwd
    snap["clean_steps"] = _clean_activity_steps(snap.get("recent_activity") or [])

    agy_idx = _load_antigravity_index()
    cid_map = _resolve_job_conversations_cached(
        [(job_id, meta_for_title, snap.get("status") in TERMINAL_STATUSES)],
        agy_idx,
    )
    scope_info = _classify_scope(
        cwd=snap.get("cwd"),
        repo_root=(snap.get("git_context") or {}).get("repo_root"),
        conversation_id=cid_map.get(job_id),
        agy_index=agy_idx,
    )
    snap.update(scope_info)

    stderr_path = job_dir / "stderr.log"
    st_tail = read_tail(stderr_path, max_lines=60)
    if st_tail:
        snap["stderr_tail"] = st_tail
    else:
        snap.pop("stderr_tail", None)

    return snap


_AGY_INDEX_LOCK = threading.Lock()
_AGY_INDEX_CACHE: Tuple[float, Dict[str, Any]] = (0.0, {})
_NON_PROJECT_IDS: Set[str] = {"", "outside-of-project", "default-cli-project"}


def _get_antigravity_app_dir() -> Path:
    override = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if override:
        return Path(os.path.expanduser(override))
    return Path(os.path.expanduser("~/.gemini/antigravity"))


def _load_antigravity_index() -> Dict[str, Any]:
    """Read-only lookup of Antigravity's local `conversation_summaries.db` (Projects & Conversations).
    Degrades cleanly to an empty index if the database is absent or inaccessible."""
    global _AGY_INDEX_CACHE
    if STATE_DIR != DEFAULT_STATE_DIR and not os.environ.get("ANTIGRAVITY_APP_DATA_DIR"):
        return {"conversations": {}, "projects_by_id": {}, "project_roots_sorted": [], "known_projects": []}

    now = time.monotonic()
    with _AGY_INDEX_LOCK:
        cached_ts, cached_val = _AGY_INDEX_CACHE
        if cached_val and (now - cached_ts) < 4.0:
            return cached_val

    app_dir = _get_antigravity_app_dir()
    db_path = app_dir / "conversation_summaries.db"
    empty: Dict[str, Any] = {
        "conversations": {},
        "projects_by_id": {},
        "project_roots_sorted": [],
        "known_projects": [],
    }
    if not db_path.is_file() or db_path.is_symlink():
        return empty

    conversations: Dict[str, Dict[str, Any]] = {}
    projects_by_id: Dict[str, Dict[str, Any]] = {}
    project_all_roots: Dict[str, List[str]] = {}
    bare_project_ids: Set[str] = set()
    home = os.path.expanduser("~").rstrip("/")

    try:
        resolved_db = db_path.resolve()
        db_uri_ro = f"file:{urllib.parse.quote(str(resolved_db))}?mode=ro"

        def _fetch_rows(uri: str) -> List[Any]:
            con = sqlite3.connect(uri, uri=True, timeout=0.4)
            try:
                return con.execute(
                    "SELECT conversation_id, title, project_id, workspace_uris FROM conversation_summaries"
                ).fetchall()
            finally:
                con.close()

        try:
            rows = _fetch_rows(db_uri_ro)
        except sqlite3.OperationalError:
            # In a read-only parent directory with no WAL/SHM sidecars present, SQLite WAL mode
            # raises OperationalError on first SELECT unless `immutable=1` is set.
            wal_exists = Path(str(resolved_db) + "-wal").exists() or Path(str(resolved_db) + "-shm").exists()
            if wal_exists:
                raise
            rows = _fetch_rows(db_uri_ro + "&immutable=1")

        for cid_raw, title_raw, pid_raw, wuris_raw in rows:
            cid = str(cid_raw or "").strip()
            if not cid:
                continue
            pid = str(pid_raw or "").strip()
            title = str(title_raw or "").strip()
            roots: List[str] = []
            if wuris_raw:
                try:
                    parsed_uris = json.loads(wuris_raw)
                    if isinstance(parsed_uris, list):
                        for u in parsed_uris:
                            if not isinstance(u, str):
                                continue
                            sp = urllib.parse.urlsplit(u)
                            if sp.scheme == "file" and sp.netloc in ("", "localhost"):
                                rp = urllib.parse.unquote(sp.path).rstrip("/")
                                if rp and rp not in roots:
                                    roots.append(rp)
                except Exception:
                    pass

            conversations[cid] = {
                "conversation_id": cid,
                "title": title,
                "project_id": pid,
                "roots": roots,
            }
            if pid not in _NON_PROJECT_IDS:
                if roots:
                    bucket = project_all_roots.setdefault(pid, [])
                    for rp in roots:
                        if rp not in bucket:
                            bucket.append(rp)
                    if pid not in projects_by_id:
                        primary = roots[0]
                        pretty = ("~" + primary[len(home) :]) if (home and primary.startswith(home + "/")) else primary
                        projects_by_id[pid] = {
                            "project_id": pid,
                            "name": Path(primary).name or pid[:8],
                            "root": primary,
                            "pretty_root": pretty,
                        }
                else:
                    bare_project_ids.add(pid)

        for pid in bare_project_ids:
            if pid not in projects_by_id:
                projects_by_id[pid] = {
                    "project_id": pid,
                    "name": f"Project {pid[:8]}",
                    "root": "",
                    "pretty_root": None,
                }
    except Exception:
        return empty

    root_tuples: List[Tuple[str, str, str, Optional[str]]] = []
    for pid, rlist in project_all_roots.items():
        pinfo = projects_by_id.get(pid)
        if not pinfo:
            continue
        for rp in rlist:
            pretty_rp = ("~" + rp[len(home) :]) if (home and rp.startswith(home + "/")) else rp
            root_tuples.append((rp, pid, pinfo["name"], pretty_rp))

    project_roots_sorted = sorted(
        root_tuples,
        key=lambda item: len(item[0]),
        reverse=True,
    )
    known_projects = sorted(
        (p for p in projects_by_id.values() if p.get("root")),
        key=lambda p: p["name"].lower(),
    )
    result = {
        "conversations": conversations,
        "projects_by_id": projects_by_id,
        "project_roots_sorted": project_roots_sorted,
        "known_projects": known_projects,
    }
    with _AGY_INDEX_LOCK:
        _AGY_INDEX_CACHE = (now, result)
    return result


_ATTRIBUTION_SCHEMA_VERSION = 3


def _extract_agy_brain_cid(cwd_str: str, agy_brain_dir: Path) -> Optional[str]:
    if not cwd_str:
        return None
    try:
        resolved_cwd = Path(cwd_str).resolve()
        resolved_brain = agy_brain_dir.resolve()
        rel = resolved_cwd.relative_to(resolved_brain)
        if rel.parts and CONVERSATION_ID_RE.match(rel.parts[0]):
            return rel.parts[0]
    except Exception:
        return None
    return None


def _is_transcript_ownership_line(line: str, jid: str) -> bool:
    """True only when `line` records an individual job receipt (`"job_id": "<jid>"`),
    rejecting multi-job observer payloads (`recent_jobs`, `total_retained_jobs`, `state_dir`)."""
    if jid not in line:
        return False
    if (
        '"recent_jobs"' in line
        or '\\"recent_jobs\\"' in line
        or '"total_retained_jobs"' in line
        or '\\"total_retained_jobs\\"' in line
        or '"state_dir"' in line
        or '\\"state_dir\\"' in line
    ):
        return False
    return bool(re.search(r'\\?"job_id\\?"\s*:\s*\\?"' + re.escape(jid) + r'\\?"', line))


def _resolve_job_conversations_cached(
    job_metas: List[Tuple[str, Dict[str, Any], bool]],
    agy_index: Dict[str, Any],
) -> Dict[str, str]:
    """Map `job_id -> conversation_id` in O(1) from `meta.json` or `attribution.json` (schema v3),
    performing an incremental earliest-ownership scan over `brain/*/.system_generated/logs/transcript.jsonl`
    ONLY for uncached jobs."""
    del agy_index
    resolved: Dict[str, str] = {}
    is_isolated_test = STATE_DIR != DEFAULT_STATE_DIR and not os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    brain_dir = _get_antigravity_app_dir() / "brain"
    needs_cache: List[Tuple[str, Dict[str, Any], bool]] = []

    for jid, meta, is_term in job_metas:
        explicit_cid = str(meta.get("conversation_id") or "").strip()
        if explicit_cid:
            resolved[jid] = explicit_cid
            continue

        if not is_isolated_test:
            brain_cid = _extract_agy_brain_cid(str(meta.get("cwd") or ""), brain_dir)
            if brain_cid:
                resolved[jid] = brain_cid
                continue

        needs_cache.append((jid, meta, is_term))

    if not needs_cache or is_isolated_test:
        return resolved

    raw_cache = read_json_optional(STATE_DIR / "attribution.json") or {}
    cached_map: Dict[str, Any] = raw_cache if raw_cache.get("_schema") == _ATTRIBUTION_SCHEMA_VERSION else {}

    # Compute latest transcript mtime cheaply so negative misses retry automatically whenever transcripts advance
    transcript_entries: List[Tuple[float, str, Path]] = []
    max_transcript_mtime = 0.0
    if brain_dir.is_dir() and not brain_dir.is_symlink():
        try:
            for cdir in brain_dir.iterdir():
                if not cdir.is_dir() or cdir.is_symlink():
                    continue
                tp = cdir / ".system_generated" / "logs" / "transcript.jsonl"
                if tp.is_file() and not tp.is_symlink():
                    try:
                        mt = tp.stat().st_mtime
                        transcript_entries.append((mt, cdir.name, tp))
                        if mt > max_transcript_mtime:
                            max_transcript_mtime = mt
                    except OSError:
                        continue
        except OSError:
            transcript_entries = []

    now_epoch = time.time()
    pending_created: Dict[str, float] = {}
    for jid, meta, is_term in needs_cache:
        created_at = float(meta.get("created_at") or meta.get("started_at") or 0.0)
        ref_time = float(meta.get("finished_at") or created_at or 0.0)
        entry = cached_map.get(jid)
        if isinstance(entry, str) and entry:
            resolved[jid] = entry
            continue
        if isinstance(entry, dict):
            miss_mtime = float(entry.get("miss_mtime") or 0.0)
            if is_term and (now_epoch - ref_time) > 120.0 and max_transcript_mtime <= miss_mtime:
                continue
        elif jid in cached_map and entry == "":
            if is_term and (now_epoch - ref_time) > 120.0:
                continue

        pending_created[jid] = created_at

    if not pending_created:
        return resolved

    min_created = min((ts for ts in pending_created.values() if ts > 0.0), default=0.0)
    mtime_cutoff = max(0.0, min_created - 15.0)
    best_hit: Dict[str, Tuple[str, str]] = {}  # jid -> (earliest_iso_created_at, cid)

    pending_list = list(pending_created.keys())
    for mt, cid, tp in transcript_entries:
        if mt < mtime_cutoff:
            continue
        try:
            text = tp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        present = [jid for jid in pending_list if jid in text]
        if not present:
            continue
        for line in text.splitlines():
            hit_here = [jid for jid in present if _is_transcript_ownership_line(line, jid)]
            if not hit_here:
                continue
            iso_ts = "9999"
            try:
                ev_obj = json.loads(line)
                if isinstance(ev_obj, dict) and ev_obj.get("created_at"):
                    iso_ts = str(ev_obj["created_at"])
            except Exception:
                pass
            for jid in hit_here:
                prev = best_hit.get(jid)
                if prev is None or iso_ts < prev[0]:
                    best_hit[jid] = (iso_ts, cid)

    newly_found: Dict[str, Any] = {}
    for jid in pending_created:
        if jid in best_hit:
            cid_val = best_hit[jid][1]
            newly_found[jid] = cid_val
            resolved[jid] = cid_val
        else:
            newly_found[jid] = {"miss_mtime": round(max_transcript_mtime, 3)}

    if newly_found or raw_cache.get("_schema") != _ATTRIBUTION_SCHEMA_VERSION:
        def _save_attr(cur: Dict[str, Any]) -> Tuple[None, bool]:
            dirty = False
            if cur.get("_schema") != _ATTRIBUTION_SCHEMA_VERSION:
                cur.clear()
                cur["_schema"] = _ATTRIBUTION_SCHEMA_VERSION
                dirty = True
            for k, v in newly_found.items():
                existing_val = cur.get(k)
                # Never overwrite an already-discovered non-empty conversation_id with a miss!
                if isinstance(existing_val, str) and existing_val and not (isinstance(v, str) and v):
                    continue
                if existing_val != v:
                    cur[k] = v
                    dirty = True
            return None, dirty

        try:
            _with_registry("attribution.json", _save_attr)
        except Exception:
            pass

    return resolved


def _classify_scope(
    *,
    cwd: Optional[str],
    repo_root: Optional[str],
    conversation_id: Optional[str],
    agy_index: Dict[str, Any],
) -> Dict[str, Any]:
    """Classify a run/session into Antigravity's native two-tier model:
    - `scope_kind == 'project'`: Bound to an Antigravity Project (or standalone Git project)
    - `scope_kind == 'conversation'`: Bound to a standalone (`outside-of-project`) Conversation"""
    convs = agy_index.get("conversations") or {}
    projs_by_id = agy_index.get("projects_by_id") or {}
    roots_sorted = agy_index.get("project_roots_sorted") or []

    cid = (conversation_id or "").strip() or None
    conv_rec = convs.get(cid) if cid else None
    conv_title = (conv_rec.get("title") or "").strip() if isinstance(conv_rec, dict) else ""

    # 1. Deterministic attribution via owning Antigravity Conversation
    if isinstance(conv_rec, dict):
        pid = str(conv_rec.get("project_id") or "").strip()
        if pid and pid not in _NON_PROJECT_IDS:
            pinfo = projs_by_id.get(pid) or {
                "name": f"Project {pid[:8]}",
                "pretty_root": None,
            }
            return {
                "scope_kind": "project",
                "group_key": f"project:{pid}",
                "group_label": pinfo["name"],
                "group_subpath": pinfo.get("pretty_root"),
                "project_id": pid,
                "conversation_id": cid,
                "conversation_title": conv_title or None,
            }
        # Standalone conversation (`outside-of-project`)
        label = conv_title or (f"Conversation {cid[:8]}" if cid else "Standalone Conversation")
        return {
            "scope_kind": "conversation",
            "group_key": f"conv:{cid}",
            "group_label": label,
            "group_subpath": None,
            "project_id": None,
            "conversation_id": cid,
            "conversation_title": label,
        }

    # 2. Match against registered Antigravity Project roots (checking nested `cwd` BEFORE outer `repo_root`)
    cwd_clean = str(cwd or "").rstrip("/")
    repo_clean = str(repo_root or "").rstrip("/")
    for cand_path in [p for p in (cwd_clean, repo_clean) if p]:
        for root_path, pid, pname, pretty_root in roots_sorted:
            if root_path and (cand_path == root_path or cand_path.startswith(root_path + "/")):
                return {
                    "scope_kind": "project",
                    "group_key": f"project:{pid}",
                    "group_label": pname,
                    "group_subpath": pretty_root,
                    "project_id": pid,
                    "conversation_id": cid,
                    "conversation_title": conv_title or None,
                }

    # If an explicit conversation_id was supplied (e.g. DB unavailable or unindexed new chat),
    # keep all runs of that conversation together rather than splitting them by directory!
    if cid:
        label = conv_title or f"Conversation {cid[:8]}"
        return {
            "scope_kind": "conversation",
            "group_key": f"conv:{cid}",
            "group_label": label,
            "group_subpath": None,
            "project_id": None,
            "conversation_id": cid,
            "conversation_title": label,
        }

    # 3. Direct / CLI run with no conversation_id: group Git repos or ~/Projects/* as standalone projects
    target_path = repo_clean or cwd_clean
    home = os.path.expanduser("~").rstrip("/")
    is_scratch_or_system = (
        not target_path
        or target_path == home
        or target_path.startswith("/tmp")
        or target_path.startswith("/private/tmp")
        or "/.gemini/" in (target_path + "/")
    )
    if not is_scratch_or_system and (repo_clean or (home and target_path.startswith(home + "/Projects/"))):
        base_path = str(repo_clean or target_path).rstrip("/")
        pname, pretty = _format_project_label(base_path)
        return {
            "scope_kind": "project",
            "group_key": f"project:path:{base_path}",
            "group_label": pname,
            "group_subpath": pretty,
            "project_id": None,
            "conversation_id": None,
            "conversation_title": None,
        }

    return {
        "scope_kind": "conversation",
        "group_key": "conv:direct",
        "group_label": "Direct Console Sessions",
        "group_subpath": None,
        "project_id": None,
        "conversation_id": None,
        "conversation_title": None,
    }


def _session_key_for_job(job_id: str, meta: Dict[str, Any]) -> str:
    ephemeral = bool(meta.get("ephemeral", False))
    tid = None if ephemeral else meta.get("thread_id")
    if tid and str(tid).strip():
        return f"thread:{str(tid).strip()}"
    return f"job:{job_id}"


def _build_sessions_from_jobs(all_job_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in all_job_rows:
        sk = str(row["session_id"])
        grouped.setdefault(sk, []).append(row)

    sessions: List[Dict[str, Any]] = []
    for sk, members in grouped.items():
        # Order turns chronologically (Turn 1 -> Turn 2 -> Turn 3)
        ordered = sorted(
            members,
            key=lambda r: (int(r.get("turn_index") or 1), float(r.get("started_at") or 0.0)),
        )
        first = ordered[0]
        latest = ordered[-1]
        has_active = any(r.get("status") in ("starting", "running") for r in ordered)
        active_job = next((r["job_id"] for r in reversed(ordered) if r.get("status") in ("starting", "running")), None)
        status = "running" if has_active else str(latest.get("status") or "completed")
        total_elapsed = round(sum(float(r.get("elapsed_seconds") or 0.0) for r in ordered), 2)
        is_review = len(ordered) == 1 and first.get("mode") == "review"

        # Prefer explicit conversation attribution, then any resolved project turn, then first turn
        scope_src = (
            next((r for r in ordered if r.get("conversation_id")), None)
            or next((r for r in ordered if r.get("scope_kind") == "project"), None)
            or first
        )
        sessions.append(
            {
                "session_id": sk,
                "thread_id": first.get("thread_id"),
                "kind": "review" if is_review else ("thread" if len(ordered) > 1 else "run"),
                "title": first.get("title") or first.get("prompt_preview") or sk,
                "latest_title": latest.get("title") if len(ordered) > 1 else None,
                "project": first.get("project") or latest.get("project") or "Workspace",
                "pretty_cwd": first.get("pretty_cwd") or latest.get("pretty_cwd") or "~",
                "cwd": first.get("cwd") or latest.get("cwd"),
                "scope_kind": scope_src.get("scope_kind") or "conversation",
                "group_key": scope_src.get("group_key") or "conv:direct",
                "group_label": scope_src.get("group_label") or first.get("project") or "Workspace",
                "group_subpath": scope_src.get("group_subpath"),
                "project_id": scope_src.get("project_id"),
                "conversation_id": scope_src.get("conversation_id"),
                "conversation_title": scope_src.get("conversation_title"),
                "status": status,
                "active_job_id": active_job,
                "turn_count": len(ordered),
                "max_turn_index": max(int(r.get("turn_index") or 1) for r in ordered),
                "model": latest.get("model"),
                "provider": latest.get("provider"),
                "effort": latest.get("effort"),
                "speed": latest.get("speed"),
                "ephemeral": bool(first.get("ephemeral", False)),
                "worktree": any(bool(r.get("worktree", False)) for r in ordered),
                "started_at": first.get("started_at"),
                "updated_at": max(float(r.get("started_at") or 0.0) for r in ordered),
                "total_elapsed_seconds": total_elapsed,
                "job_ids": [r["job_id"] for r in ordered],
                "latest_job_id": latest["job_id"],
            }
        )

    sessions.sort(key=lambda s: float(s.get("updated_at") or 0.0), reverse=True)
    return sessions


def _build_session_detail_payload(
    session_id: str,
    tail_lines: int = 80,
    max_output_chars: int = 180000,
    is_preview: bool = False,
) -> Dict[str, Any]:
    sid = (session_id or "").strip()
    if not sid:
        raise ValueError("session_id must not be empty")

    if sid.startswith("job:"):
        target_jid = sid[4:].strip()
        resolve_job_dir(target_jid)
        turn = _build_job_detail_payload(
            target_jid,
            tail_lines=tail_lines,
            max_output_chars=max_output_chars,
            is_preview=is_preview,
        )
        return {
            "session_id": sid,
            "thread_id": turn.get("thread_id"),
            "title": turn.get("title"),
            "project": turn.get("project"),
            "pretty_cwd": turn.get("pretty_cwd"),
            "cwd": turn.get("cwd"),
            "scope_kind": turn.get("scope_kind"),
            "group_key": turn.get("group_key"),
            "group_label": turn.get("group_label"),
            "group_subpath": turn.get("group_subpath"),
            "conversation_id": turn.get("conversation_id"),
            "conversation_title": turn.get("conversation_title"),
            "is_preview": is_preview,
            "turns": [turn],
        }

    if not sid.startswith("thread:"):
        # Allow passing a bare job_id for convenience
        if JOB_ID_RE.match(sid):
            return _build_session_detail_payload(
                f"job:{sid}",
                tail_lines=tail_lines,
                max_output_chars=max_output_chars,
                is_preview=is_preview,
            )
        raise ValueError(f"Invalid session_id format: {session_id!r}")

    target_tid = sid[len("thread:") :].strip()
    if not target_tid:
        raise ValueError(f"Empty thread_id in session_id: {session_id!r}")

    matched_dirs: List[Tuple[int, float, Path]] = []
    for d in _list_sorted_job_dirs():
        meta = read_json_optional(d / "meta.json")
        if not meta or bool(meta.get("ephemeral", False)):
            continue
        if str(meta.get("thread_id") or "").strip() == target_tid:
            t_idx = int(meta.get("turn_index") or 1)
            s_at = float(meta.get("started_at") or meta.get("created_at") or 0.0)
            matched_dirs.append((t_idx, s_at, d))

    if not matched_dirs:
        raise ValueError(f"Unknown or pruned session_id: {sid}")

    matched_dirs.sort(key=lambda item: (item[0], item[1]))
    per_turn_cap = max(12000, max_output_chars // max(1, len(matched_dirs))) if is_preview else max_output_chars
    turns = [
        _build_job_detail_payload(
            d.name,
            tail_lines=tail_lines,
            max_output_chars=per_turn_cap,
            is_preview=is_preview,
        )
        for _, _, d in matched_dirs
    ]
    first = turns[0]
    scope_turn = (
        next((t for t in turns if t.get("conversation_id")), None)
        or next((t for t in turns if t.get("scope_kind") == "project"), None)
        or first
    )
    return {
        "session_id": sid,
        "thread_id": target_tid,
        "title": first.get("title"),
        "project": first.get("project"),
        "pretty_cwd": first.get("pretty_cwd"),
        "cwd": first.get("cwd"),
        "scope_kind": scope_turn.get("scope_kind"),
        "group_key": scope_turn.get("group_key"),
        "group_label": scope_turn.get("group_label"),
        "group_subpath": scope_turn.get("group_subpath"),
        "conversation_id": scope_turn.get("conversation_id"),
        "conversation_title": scope_turn.get("conversation_title"),
        "is_preview": is_preview,
        "turns": turns,
    }


def handle_codex_console(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    raw_limit = args.get("limit", 60)
    if isinstance(raw_limit, bool):
        raise TypeError("limit must be an integer")
    try:
        limit = max(1, min(int(raw_limit), 100))
    except (TypeError, ValueError):
        limit = 60

    raw_session_id = args.get("session_id")
    if raw_session_id is not None and not isinstance(raw_session_id, str):
        raise TypeError("session_id must be a string")
    requested_session_id = (raw_session_id or "").strip()

    raw_job_id = args.get("job_id")
    if raw_job_id is not None and not isinstance(raw_job_id, str):
        raise TypeError("job_id must be a string")
    requested_job_id = (raw_job_id or "").strip()
    if requested_job_id:
        # Fail fast on malformed or nonexistent job_id instead of silently returning jobs[0]
        resolve_job_dir(requested_job_id)

    engine = _build_engine_info()
    agy_idx = _load_antigravity_index()

    all_dirs = _list_sorted_job_dirs()
    all_job_rows: List[Dict[str, Any]] = []
    jobs: List[Dict[str, Any]] = []
    last_job_by_thread: Dict[str, str] = {}
    total_retained = 0
    active_count = 0
    completed_count = 0
    review_count = 0

    if all_dirs:
        now = time.time()
        with JOBS_LOCK:
            live_map = dict(LIVE_JOBS)
        loaded_metas: List[Tuple[Path, Dict[str, Any]]] = []
        for d in all_dirs:
            meta = read_json_optional(d / "meta.json")
            if not meta:
                continue
            meta = reconcile_orphaned_job_if_needed(d, meta, live_map.get(d.name))
            loaded_metas.append((d, meta))

        cid_map = _resolve_job_conversations_cached(
            [(d.name, m, m.get("status") in TERMINAL_STATUSES) for d, m in loaded_metas],
            agy_idx,
        )

        for d, meta in loaded_metas:
            total_retained += 1
            st = meta.get("status")
            if st in ("starting", "running"):
                active_count += 1
            elif st == "completed":
                completed_count += 1
            if meta.get("mode") == "review":
                review_count += 1

            ephemeral = bool(meta.get("ephemeral", False))
            tid = None if ephemeral else meta.get("thread_id")
            if tid and str(tid) not in last_job_by_thread:
                last_job_by_thread[str(tid)] = d.name

            started = float(meta.get("started_at") or meta.get("created_at") or now)
            fin = meta.get("finished_at")
            elapsed = round(max(0.0, (float(fin) if fin is not None else now) - started), 2)
            proj_name, pretty_cwd = _format_project_label(meta.get("cwd"))
            human_title = _extract_human_title(d, meta)
            scope_info = _classify_scope(
                cwd=meta.get("cwd"),
                repo_root=(meta.get("git_context") or {}).get("repo_root"),
                conversation_id=cid_map.get(d.name),
                agy_index=agy_idx,
            )
            row_obj = {
                "job_id": d.name,
                "session_id": _session_key_for_job(d.name, meta),
                "mode": meta.get("mode"),
                "status": st,
                "thread_id": tid,
                "turn_index": int(meta.get("turn_index") or 1),
                "ephemeral": ephemeral,
                "worktree": bool(meta.get("worktree", False)),
                "effort": meta.get("effort"),
                "model": meta.get("model"),
                "provider": meta.get("provider_id") or "codex_login",
                "speed": meta.get("effective_speed"),
                "sandbox": meta.get("sandbox"),
                "started_at": round(started, 2),
                "elapsed_seconds": elapsed,
                "cwd": meta.get("cwd"),
                "project": proj_name,
                "pretty_cwd": pretty_cwd,
                "title": human_title,
                "prompt_preview": human_title,
                **scope_info,
            }
            all_job_rows.append(row_obj)
            if len(jobs) < limit:
                jobs.append(row_obj)

    sessions = _build_sessions_from_jobs(all_job_rows)

    threads_list: List[Dict[str, Any]] = []
    raw_threads = read_json_optional(STATE_DIR / "threads.json") or {}
    for tid, rec in raw_threads.items():
        if not isinstance(rec, dict) or rec.get("ephemeral"):
            continue
        item = dict(rec)
        item["thread_id"] = str(rec.get("thread_id") or tid)
        if item["thread_id"] in last_job_by_thread:
            item["last_job_id"] = last_job_by_thread[item["thread_id"]]
        threads_list.append(item)
    threads_list.sort(key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
    threads_list = threads_list[:50]

    selected_id: Optional[str] = None
    if requested_job_id:
        selected_id = requested_job_id
    elif jobs:
        selected_id = jobs[0]["job_id"]

    selected_session_id: Optional[str] = None
    if requested_session_id:
        if not any(s["session_id"] == requested_session_id for s in sessions):
            raise ValueError(f"Unknown session_id: {requested_session_id}")
        selected_session_id = requested_session_id
    elif requested_job_id:
        matched_row = next((r for r in all_job_rows if r["job_id"] == requested_job_id), None)
        selected_session_id = str(matched_row["session_id"]) if matched_row else f"job:{requested_job_id}"
    elif sessions:
        selected_session_id = str(sessions[0]["session_id"])

    selected_detail: Optional[Dict[str, Any]] = None
    if selected_id:
        try:
            selected_detail = _build_job_detail_payload(
                selected_id,
                tail_lines=40,
                max_output_chars=24000,
                is_preview=True,
            )
        except Exception:
            selected_detail = None

    selected_session: Optional[Dict[str, Any]] = None
    if selected_session_id:
        try:
            selected_session = _build_session_detail_payload(
                selected_session_id,
                tail_lines=40,
                max_output_chars=36000,
                is_preview=True,
            )
        except Exception:
            selected_session = None

    return {
        "engine": engine,
        "settings": _build_settings_payload(),
        "inventory": {
            "total_retained_jobs": total_retained,
            "total_sessions": len(sessions),
            "active_count": active_count,
            "completed_count": completed_count,
            "review_count": review_count,
        },
        "known_projects": agy_idx.get("known_projects") or [],
        "sessions": sessions[:limit],
        "jobs": jobs,
        "threads": threads_list,
        "selected_job_id": selected_id,
        "selected_detail": selected_detail,
        "selected_session_id": selected_session_id,
        "selected_session": selected_session,
    }


def handle_codex_session_detail(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    raw_sid = args.get("session_id")
    if not isinstance(raw_sid, str):
        raise TypeError("session_id must be a string")
    try:
        tail_lines = max(1, min(int(args.get("tail_lines", 80)), 200))
    except (TypeError, ValueError):
        tail_lines = 80
    return _build_session_detail_payload(raw_sid.strip(), tail_lines=tail_lines, max_output_chars=180000, is_preview=False)


def handle_codex_job_detail(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    raw_jid = args.get("job_id")
    if not isinstance(raw_jid, str):
        raise TypeError("job_id must be a string")
    job_id = raw_jid.strip()
    try:
        tail_lines = max(1, min(int(args.get("tail_lines", 80)), 200))
    except (TypeError, ValueError):
        tail_lines = 80
    return _build_job_detail_payload(job_id, tail_lines=tail_lines, max_output_chars=180000, is_preview=False)


def handle_codex_set_defaults(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    new_effort = args.get("default_effort")
    new_model = args.get("default_model")
    new_speed = args.get("default_speed")

    validated_effort: Optional[str] = None
    validated_model: Optional[str] = None
    validated_speed: Optional[str] = None

    if new_effort is not None:
        if not isinstance(new_effort, str):
            raise TypeError("default_effort must be a string")
        eff_str = new_effort.strip().lower()
        if eff_str not in VALID_EFFORTS:
            raise ValueError(f"Invalid default_effort {new_effort!r}; expected one of {VALID_EFFORTS}")
        validated_effort = eff_str

    if new_model is not None:
        if not isinstance(new_model, str):
            raise TypeError("default_model must be a string")
        mod_str = new_model.strip()
        if not mod_str or not MODEL_SLUG_RE.match(mod_str):
            raise ValueError(f"Invalid default_model slug: {new_model!r}")
        validated_model = mod_str

    if new_speed is not None:
        validated_speed = normalize_speed_mode(new_speed, field_name="default_speed")

    if validated_effort is None and validated_model is None and validated_speed is None:
        raise ValueError("Provide at least one of default_effort, default_model, or default_speed")

    default_act_pid = _build_settings_payload()["active_provider"]

    def _tx(cur: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        act_pid = default_act_pid if default_act_pid in PROVIDER_PRESETS else "codex_login"
        if validated_effort is not None:
            if act_pid == "codex_login":
                cur["default_effort"] = validated_effort
            provs = cur.setdefault("providers", {})
            if isinstance(provs, dict):
                p_rec = provs.setdefault(act_pid, {})
                if isinstance(p_rec, dict):
                    p_rec["effort"] = validated_effort
        if validated_model is not None:
            if act_pid == "codex_login":
                cur["default_model"] = validated_model
            provs = cur.setdefault("providers", {})
            if isinstance(provs, dict):
                p_rec = provs.setdefault(act_pid, {})
                if isinstance(p_rec, dict):
                    p_rec["model"] = validated_model
        if validated_speed is not None:
            cur["default_speed"] = validated_speed
        cur["updated_at"] = time.time()
        return dict(cur), True

    prefs = _with_provider_config_lock(lambda: _with_registry("ui_prefs.json", _tx))
    return {
        "ok": True,
        "preferences": prefs,
        "engine": _build_engine_info(),
        "settings": _build_settings_payload(),
    }


def handle_codex_get_settings(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del args, wait_ctx
    return {
        "ok": True,
        "engine": _build_engine_info(),
        "settings": _build_settings_payload(),
    }


def handle_codex_save_provider(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    raw_pid = args.get("provider_id")
    if not isinstance(raw_pid, str) or raw_pid.strip().lower() not in PROVIDER_PRESETS:
        raise ValueError(f"Invalid provider_id {raw_pid!r}; expected one of {VALID_PROVIDERS}")
    pid = raw_pid.strip().lower()
    preset = PROVIDER_PRESETS[pid]

    raw_set_active = args.get("set_active", True)
    if not isinstance(raw_set_active, bool):
        raise TypeError("set_active must be a boolean")

    raw_name = args.get("name")
    validated_name: Optional[str] = None
    if raw_name is not None:
        if not isinstance(raw_name, str):
            raise TypeError("name must be a string")
        n_clean = raw_name.strip()
        if len(n_clean) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in n_clean):
            raise ValueError("Provider display name must be <= 64 printable characters")
        validated_name = n_clean or preset["label"]

    raw_base_url = args.get("base_url")
    validated_url: Optional[str] = None
    if pid != "codex_login" and raw_base_url is not None:
        if not isinstance(raw_base_url, str):
            raise TypeError("base_url must be a string")
        validated_url = _validate_http_base_url(raw_base_url, allow_empty=False)

    raw_model = args.get("model")
    validated_model: Optional[str] = None
    if raw_model is not None:
        if not isinstance(raw_model, str):
            raise TypeError("model must be a string")
        m_clean = raw_model.strip()
        if not m_clean:
            if pid != "codex_login":
                raise ValueError("Model slug is required for custom/API providers")
            validated_model = preset["default_model"]
        else:
            if not MODEL_SLUG_RE.match(m_clean):
                raise ValueError(f"Invalid model slug: {raw_model!r}")
            validated_model = m_clean

    raw_effort = args.get("effort")
    validated_effort: Optional[str] = None
    if raw_effort is not None:
        if not isinstance(raw_effort, str):
            raise TypeError("effort must be a string")
        e_clean = raw_effort.strip().lower()
        if e_clean not in VALID_EFFORTS:
            raise ValueError(f"Invalid effort {raw_effort!r}; expected one of {VALID_EFFORTS}")
        validated_effort = e_clean

    raw_req_auth = args.get("requires_auth")
    validated_req_auth: Optional[bool] = None
    if raw_req_auth is not None:
        if not isinstance(raw_req_auth, bool):
            raise TypeError("requires_auth must be a boolean")
        validated_req_auth = raw_req_auth

    validated_headers: Optional[Dict[str, str]] = None
    if "http_headers" in args:
        validated_headers = _validate_kv_map(args.get("http_headers"), field_name="http_headers", forbid_auth_header=True)

    validated_qparams: Optional[Dict[str, str]] = None
    if "query_params" in args:
        validated_qparams = _validate_kv_map(args.get("query_params"), field_name="query_params", forbid_auth_header=True)

    validated_speed: Optional[str] = None
    if args.get("default_speed") is not None:
        validated_speed = normalize_speed_mode(args.get("default_speed"), field_name="default_speed")

    validated_max_jobs: Optional[int] = None
    if args.get("max_jobs") is not None:
        raw_mj = args.get("max_jobs")
        if isinstance(raw_mj, bool):
            raise TypeError("max_jobs must be an integer")
        try:
            validated_max_jobs = max(1, min(int(raw_mj), 100000))
        except (TypeError, ValueError):
            raise ValueError("max_jobs must be an integer between 1 and 100000")

    validated_codex_bin: Optional[str] = None
    if "codex_bin" in args and args.get("codex_bin") is not None:
        raw_cb = args.get("codex_bin")
        if not isinstance(raw_cb, str):
            raise TypeError("codex_bin must be a string")
        cb_clean = raw_cb.strip()
        if cb_clean:
            resolve_codex_bin(cb_clean)
        validated_codex_bin = cb_clean

    raw_api_key = args.get("api_key")
    new_secret: Optional[str] = None
    if raw_api_key is not None:
        if not isinstance(raw_api_key, str):
            raise TypeError("api_key must be a string")
        k_clean = raw_api_key.strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in k_clean):
            raise ValueError("api_key must not contain control characters")
        if k_clean:
            if pid == "codex_login":
                raise ValueError(
                    "codex_login uses native `codex login`; select 'openai_api' to authenticate with an OpenAI API key"
                )
            new_secret = k_clean

    clear_key = args.get("clear_api_key", False)
    if not isinstance(clear_key, bool):
        raise TypeError("clear_api_key must be a boolean")

    def _commit_prefs_and_secrets() -> None:
        def _save_prefs(cur: Dict[str, Any]) -> Tuple[None, bool]:
            if raw_set_active:
                cur["active_provider"] = pid
            provs = cur.get("providers")
            if not isinstance(provs, dict):
                provs = {}
                cur["providers"] = provs
            p_entry = provs.get(pid)
            if not isinstance(p_entry, dict):
                p_entry = {}
                provs[pid] = p_entry

            if validated_name is not None:
                p_entry["name"] = validated_name
            if validated_url is not None:
                p_entry["base_url"] = validated_url
            if validated_model is not None:
                p_entry["model"] = validated_model
                if pid == "codex_login":
                    cur["default_model"] = validated_model
            if validated_effort is not None:
                p_entry["effort"] = validated_effort
                if pid == "codex_login":
                    cur["default_effort"] = validated_effort
            if validated_req_auth is not None:
                p_entry["requires_auth"] = validated_req_auth
            if validated_headers is not None:
                p_entry["http_headers"] = validated_headers
            if validated_qparams is not None:
                p_entry["query_params"] = validated_qparams
            if validated_speed is not None:
                cur["default_speed"] = validated_speed
            if validated_max_jobs is not None:
                cur["max_jobs"] = validated_max_jobs
            if validated_codex_bin is not None:
                if validated_codex_bin:
                    cur["codex_bin"] = validated_codex_bin
                else:
                    cur.pop("codex_bin", None)
            cur["updated_at"] = time.time()
            return None, True

        def _save_sec(sec_cur: Dict[str, Any]) -> Tuple[None, bool]:
            if clear_key and not new_secret:
                if pid in sec_cur:
                    sec_cur.pop(pid, None)
                    return None, True
                return None, False
            if new_secret and sec_cur.get(pid) != new_secret:
                sec_cur[pid] = new_secret
                return None, True
            return None, False

        _with_registry("ui_prefs.json", _save_prefs)
        if new_secret is not None or clear_key:
            _with_registry("provider_secrets.json", _save_sec)

    _with_provider_config_lock(_commit_prefs_and_secrets)
    return {
        "ok": True,
        "engine": _build_engine_info(),
        "settings": _build_settings_payload(),
    }


class _HttpOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        sp = urllib.parse.urlsplit(newurl)
        if sp.scheme not in ("http", "https"):
            raise urllib.error.URLError(f"Blocked redirect to non-HTTP(S) scheme: {sp.scheme!r}")
        old_sp = urllib.parse.urlsplit(req.full_url)
        if (sp.scheme.lower(), sp.netloc.lower()) != (old_sp.scheme.lower(), old_sp.netloc.lower()):
            raise urllib.error.URLError(
                f"Blocked cross-origin redirect ({old_sp.netloc} -> {sp.netloc}); "
                f"set Base URL directly to {sp.scheme}://{sp.netloc}..."
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def handle_codex_test_provider(args: Dict[str, Any], wait_ctx: Optional[RequestWaitContext] = None) -> Dict[str, Any]:
    del wait_ctx
    raw_pid = args.get("provider_id") or "codex_login"
    if not isinstance(raw_pid, str) or raw_pid.strip().lower() not in PROVIDER_PRESETS:
        raise ValueError(f"Invalid provider_id {raw_pid!r}")
    pid = raw_pid.strip().lower()

    cfg_override = os.environ.get("CODEX_MCP_CONFIG_PATH", "").strip()
    cfg_path = Path(cfg_override) if cfg_override else (PLUGIN_ROOT / "mcp_config.json")
    cfg = read_json_strict_if_exists(cfg_path)
    srv_env = (((cfg.get("mcpServers") or {}).get("codex_collab") or {}).get("env")) or {}
    dotenv = load_local_dotenv()
    ui_prefs, secrets_map = _read_provider_config_snapshot()
    prof = _resolve_provider_profile(pid, ui_prefs, secrets_map, dotenv, srv_env)

    t0 = time.perf_counter()
    if pid == "codex_login":
        try:
            if "codex_bin" in args and args.get("codex_bin") is not None:
                if not isinstance(args.get("codex_bin"), str):
                    raise TypeError("codex_bin must be a string")
                arg_cb = args["codex_bin"].strip()
                explicit_bin = arg_cb or str(
                    dotenv.get("CODEX_BIN")
                    or srv_env.get("CODEX_BIN")
                    or os.environ.get("CODEX_BIN")
                    or ""
                ).strip()
            else:
                explicit_bin = str(
                    dotenv.get("CODEX_BIN")
                    or ui_prefs.get("codex_bin")
                    or srv_env.get("CODEX_BIN")
                    or os.environ.get("CODEX_BIN")
                    or ""
                ).strip()
            codex_bin = resolve_codex_bin(explicit_bin if explicit_bin else "")
            ver = get_codex_version_cached(codex_bin)
            login_env = {k: dotenv[k] for k in ("CODEX_API_KEY", "OPENAI_API_KEY") if dotenv.get(k)}
            res = subprocess.run(
                [codex_bin, "login", "status"],
                capture_output=True,
                text=True,
                timeout=4,
                env=build_child_env(codex_bin, login_env),
            )
            ms = int((time.perf_counter() - t0) * 1000)
            status_line = ((res.stdout or "") + "\n" + (res.stderr or "")).strip().splitlines()
            first_line = status_line[0].strip() if status_line else "Unknown login status"
            for sk in ("CODEX_API_KEY", "OPENAI_API_KEY"):
                sv = str(dotenv.get(sk) or os.environ.get(sk) or "").strip()
                if sv and len(sv) >= 3:
                    first_line = first_line.replace(sv, "[REDACTED]")
            fl_low = first_line.lower()
            ok = res.returncode == 0 and ("logged in" in fl_low) and ("not logged in" not in fl_low)
            return {
                "ok": ok,
                "provider_id": pid,
                "status_code": 200 if ok else 401,
                "latency_ms": ms,
                "message": f"{first_line} · {ver}" if ok else f"Codex CLI is not logged in ({first_line})",
                "detail": "Run `codex login` in your terminal, or switch Co to DeepSeek / OpenRouter / OpenAI API / Ollama." if not ok else "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider_id": pid,
                "status_code": None,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "message": f"Codex CLI check failed: {exc}",
                "detail": "",
            }

    base_url = _validate_http_base_url(
        str(args.get("base_url") if args.get("base_url") is not None else prof.get("base_url") or "")
    )
    model = str(args.get("model") if args.get("model") is not None else (prof.get("model") or "")).strip()
    if not model:
        raise ValueError("Enter a Model slug before testing connection")
    if not MODEL_SLUG_RE.match(model):
        raise ValueError(f"Invalid model slug: {model!r}")

    clear_flag = args.get("clear_api_key", False)
    if not isinstance(clear_flag, bool):
        raise TypeError("clear_api_key must be a boolean")
    if args.get("requires_auth") is not None and not isinstance(args.get("requires_auth"), bool):
        raise TypeError("requires_auth must be a boolean")

    req_auth = (
        bool(args["requires_auth"])
        if isinstance(args.get("requires_auth"), bool)
        else bool(prof.get("requires_auth"))
    )

    draft_key = args.get("api_key")
    if draft_key is not None and not isinstance(draft_key, str):
        raise TypeError("api_key must be a string")
    draft_clean = str(draft_key).strip() if isinstance(draft_key, str) else ""
    if any(ord(c) < 32 or ord(c) == 127 for c in draft_clean):
        raise ValueError("api_key must not contain control characters")

    test_sp = urllib.parse.urlsplit(base_url)
    saved_base = str(prof.get("base_url") or "").strip()
    saved_sp = urllib.parse.urlsplit(saved_base) if saved_base else None
    origin_changed = bool(
        saved_sp
        and saved_sp.netloc
        and (test_sp.scheme.lower(), test_sp.netloc.lower()) != (saved_sp.scheme.lower(), saved_sp.netloc.lower())
    )

    if draft_clean:
        secret_val = draft_clean
    elif clear_flag or not req_auth:
        secret_val = ""
    elif origin_changed:
        return {
            "ok": False,
            "provider_id": pid,
            "status_code": 401,
            "latency_ms": 0,
            "message": f"Base URL host changed ({saved_sp.netloc} -> {test_sp.netloc})",  # type: ignore[union-attr]
            "detail": "Paste the API key for the new host (or click Save first) so existing credentials are never sent to an unsaved origin.",
        }
    else:
        secret_val = str(prof.get("_effective_secret") or "").strip()

    if req_auth and not secret_val:
        return {
            "ok": False,
            "provider_id": pid,
            "status_code": 401,
            "latency_ms": 0,
            "message": f"Missing API key for {prof['name']}",
            "detail": "Paste your API key above before testing.",
        }

    hdrs = _validate_kv_map(
        args.get("http_headers") if "http_headers" in args else prof.get("http_headers"),
        field_name="http_headers",
        forbid_auth_header=True,
    )
    qps = _validate_kv_map(
        args.get("query_params") if "query_params" in args else prof.get("query_params"),
        field_name="query_params",
        forbid_auth_header=True,
    )

    endpoint = base_url.rstrip("/") + "/responses"
    if qps:
        endpoint = endpoint + "?" + urllib.parse.urlencode(qps)

    payload_bytes = json.dumps(
        {
            "model": model,
            "input": "Reply with OK.",
            "max_output_tokens": 16,
        }
    ).encode("utf-8")

    req_headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"Co-Codex-Collab/{SERVER_VERSION}",
    }
    req_headers.update(hdrs)
    if secret_val:
        req_headers["Authorization"] = f"Bearer {secret_val}"

    def _redact_err(txt: str) -> str:
        out = txt
        if secret_val:
            out = out.replace(secret_val, "[REDACTED]")
        return out[:360]

    handlers: List[Any] = [_HttpOnlyRedirectHandler()]
    if (test_sp.hostname or "").lower() in ("localhost", "127.0.0.1", "::1"):
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(endpoint, data=payload_bytes, headers=req_headers, method="POST")
    try:
        with opener.open(req, timeout=8) as resp:
            code = int(getattr(resp, "status", 200) or 200)
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw_resp = resp.read(16384).decode("utf-8", errors="ignore").strip()
            ms = int((time.perf_counter() - t0) * 1000)
            parsed_json: Any = None
            if raw_resp and "text/html" not in ctype:
                try:
                    parsed_json = json.loads(raw_resp)
                except Exception:
                    parsed_json = None
            if code == 204 or not isinstance(parsed_json, dict):
                return {
                    "ok": False,
                    "provider_id": pid,
                    "status_code": code,
                    "latency_ms": ms,
                    "message": f"Endpoint returned HTTP {code} with non-JSON content instead of a /responses payload",
                    "detail": "Verify that Base URL points to an OpenAI Responses API root (e.g. https://api.deepseek.com/v1), not a web page.",
                }
            return {
                "ok": 200 <= code < 300,
                "provider_id": pid,
                "status_code": code,
                "latency_ms": ms,
                "message": f"Connected to {prof['name']} (/responses HTTP {code} · {ms}ms · model: {model})",
                "detail": "",
            }
    except urllib.error.HTTPError as he:
        ms = int((time.perf_counter() - t0) * 1000)
        raw_body = ""
        try:
            raw_body = he.read(1200).decode("utf-8", errors="ignore")
        except Exception:
            raw_body = ""
        err_msg = ""
        try:
            parsed_err = json.loads(raw_body)
            if isinstance(parsed_err, dict):
                e_obj = parsed_err.get("error")
                if isinstance(e_obj, dict):
                    err_msg = str(e_obj.get("message") or "")
                elif isinstance(e_obj, str):
                    err_msg = e_obj
                elif parsed_err.get("message"):
                    err_msg = str(parsed_err.get("message") or "")
                elif parsed_err.get("detail"):
                    err_msg = str(parsed_err.get("detail") or "")
        except Exception:
            err_msg = raw_body.strip()
        if not err_msg:
            err_msg = raw_body.strip()
        clean_detail = _redact_err(err_msg or str(he.reason or ""))

        if he.code in (401, 403):
            msg = f"Authentication failed (HTTP {he.code}) — verify your API key"
        elif he.code == 404:
            msg = "Endpoint returned HTTP 404 on /responses"
            clean_detail = (
                "Codex CLI >= 0.154 requires the OpenAI Responses API (<base_url>/responses). "
                "Ensure Base URL includes /v1 (e.g. https://api.deepseek.com/v1 or https://openrouter.ai/api/v1), "
                "or route legacy /chat/completions endpoints through OpenRouter or LiteLLM. "
                + clean_detail
            ).strip()
        else:
            msg = f"Endpoint reachable, but returned HTTP {he.code}"
        return {
            "ok": False,
            "provider_id": pid,
            "status_code": int(he.code),
            "latency_ms": ms,
            "message": msg,
            "detail": clean_detail,
        }
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        hint = (
            "Ensure Ollama / LM Studio / local gateway is running on that port."
            if "localhost" in base_url or "127.0.0.1" in base_url
            else "Check network connectivity and Base URL."
        )
        return {
            "ok": False,
            "provider_id": pid,
            "status_code": None,
            "latency_ms": ms,
            "message": f"Could not connect to {base_url}",
            "detail": f"{_redact_err(str(exc))} ({hint})",
        }


def read_ui_console_html() -> str:
    env_override = os.environ.get("CODEX_UI_HTML_PATH", "").strip()
    html_path = Path(env_override) if env_override else UI_HTML_PATH
    if not html_path.exists() or html_path.is_symlink() or not html_path.is_file():
        raise FileNotFoundError(f"Co UI bundle missing: {html_path}")
    return html_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# MCP Tool Definitions & JSON-RPC 2.0 Dispatcher
# ---------------------------------------------------------------------------

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "codex_run",
        "description": (
            "Invoke OpenAI Codex CLI (GPT) on a distilled research, derivation, debugging, "
            f"or engineering task. Hybrid sync/async: waits up to wait_seconds (default {DEFAULT_WAIT_SECONDS}s, "
            f"max {MAX_WAIT_SECONDS}s) and returns the full answer + thread_id if finished; if Codex is still "
            "thinking, returns status='running' with a job_id and live activity so you can continue via "
            "codex_wait or codex_status without timeout loss. Set wait_seconds=0 to launch background jobs "
            "immediately. Defaults to sandbox='read-only' and hot-reads model/effort from mcp_config.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Distilled Context Brief / task prompt for Codex.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Absolute working directory for Codex (defaults to user home).",
                },
                "sandbox": {
                    "type": "string",
                    "enum": list(VALID_SANDBOXES),
                    "default": "read-only",
                    "description": "Sandbox policy. Keep 'read-only' by default; use 'workspace-write' (ideally with worktree=true) only when Codex should edit files directly.",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "default": DEFAULT_EFFORT,
                    "description": "Reasoning depth. Defaults to CODEX_DEFAULT_EFFORT ('max'). Use 'max' for maximum single-thread reasoning depth and 'ultra' for maximum reasoning with Codex internal task delegation.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional Codex model slug override. Omit by default to use the active provider's configured model.",
                },
                "provider": {
                    "type": "string",
                    "enum": list(VALID_PROVIDERS),
                    "description": "Optional provider profile override ('codex_login', 'deepseek', 'openrouter', 'openai_api', 'ollama', 'lmstudio', 'custom'). Omit to use the active provider configured in Co Settings.",
                },
                "fast": {
                    "type": "boolean",
                    "description": "Optional speed shorthand: true forces Fast mode (~2x speed, service_tier='priority'); false forces Standard speed (1x quota, service_tier='default'). Omit to follow Co default / ~/.codex/config.toml.",
                },
                "speed": {
                    "type": "string",
                    "enum": list(VALID_SPEEDS),
                    "description": "Optional speed tier override: 'inherit' (follow ~/.codex/config.toml), 'standard' (1x quota), 'fast' (~2x speed), or 'ultrafast' (fastest tier on Astra/Sol models).",
                },
                "worktree": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, runs Codex in an isolated managed Git worktree (requires cwd inside a Git repo; incompatible with ephemeral=true).",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, runs Codex with --ephemeral (no session saved in ~/.codex; cannot be resumed via codex_reply; incompatible with worktree=true).",
                },
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of absolute image file paths to attach to the prompt.",
                },
                "add_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional additional writable directories alongside cwd.",
                },
                "web_search": {
                    "type": "boolean",
                    "default": False,
                    "description": "Enable Codex native live web_search tool for this invocation.",
                },
                "output_schema": {
                    "type": "object",
                    "description": "Optional JSON Schema object constraining Codex's final response structure.",
                },
                "extra_config": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional raw Codex `-c key=value` overrides.",
                },
                "request_id": {
                    "type": "string",
                    "description": "Optional caller-generated idempotency key; retrying the same request_id attaches to the existing job instead of launching a duplicate.",
                },
                "conversation_id": {
                    "type": "string",
                    "description": "Optional Antigravity Conversation ID from <user_information> so the Co console groups this session under its owning Project or Conversation.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": DEFAULT_WAIT_SECONDS,
                    "minimum": 0,
                    "maximum": MAX_WAIT_SECONDS,
                    "description": f"Max seconds to wait synchronously before returning a running job_id (0 = immediate async, max {MAX_WAIT_SECONDS}).",
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "codex_reply",
        "description": (
            "Continue an existing Codex conversation using its thread_id (`codex exec resume`), "
            "preserving full prior reasoning context and managed worktree across turns. Uses the same "
            "hybrid wait_seconds auto-handoff behavior as codex_run."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {
                    "type": "string",
                    "description": "The thread_id returned by a previous non-ephemeral codex_run or codex_reply call.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Follow-up critique, clarification, counterexample, or next instruction.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional explicit directory override. Omit by default so Codex preserves the thread's original cwd / managed worktree.",
                },
                "sandbox": {
                    "type": "string",
                    "enum": list(VALID_SANDBOXES),
                    "default": "read-only",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "description": "Optional reasoning effort override (inherits prior turn's effort when omitted).",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model override (inherits prior turn's model when omitted).",
                },
                "provider": {
                    "type": "string",
                    "enum": list(VALID_PROVIDERS),
                    "description": "Optional provider profile override (inherits thread's provider when omitted).",
                },
                "fast": {
                    "type": "boolean",
                    "description": "Optional speed shorthand: true forces Fast mode (~2x speed); false forces Standard speed (1x quota).",
                },
                "speed": {
                    "type": "string",
                    "enum": list(VALID_SPEEDS),
                    "description": "Optional speed tier override ('inherit', 'standard', 'fast', 'ultrafast').",
                },
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "add_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "web_search": {
                    "type": "boolean",
                    "default": False,
                },
                "output_schema": {
                    "type": "object",
                },
                "extra_config": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "request_id": {
                    "type": "string",
                    "description": "Optional caller-generated idempotency key.",
                },
                "conversation_id": {
                    "type": "string",
                    "description": "Optional Antigravity Conversation ID from <user_information>.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": DEFAULT_WAIT_SECONDS,
                    "minimum": 0,
                    "maximum": MAX_WAIT_SECONDS,
                },
            },
            "required": ["thread_id", "prompt"],
        },
    },
    {
        "name": "codex_review",
        "description": (
            "Run an independent, strictly read-only adversarial code review via Codex on a Git repository "
            "(uncommitted changes, merge-base diff against base_branch, a specific commit, or custom review prompt). "
            "Defaults to ephemeral=true and supports hybrid wait_seconds auto-handoff."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {
                    "type": "string",
                    "description": "Absolute path inside the target Git repository.",
                },
                "scope": {
                    "type": "string",
                    "enum": ["uncommitted", "base", "commit", "custom"],
                    "default": "uncommitted",
                    "description": "Which diff to review: uncommitted, base (merge-base vs base_branch), commit (commit_sha), or custom (prompt-defined).",
                },
                "base_branch": {
                    "type": "string",
                    "description": "Required when scope='base' (e.g., 'main').",
                },
                "commit_sha": {
                    "type": "string",
                    "description": "Required when scope='commit'.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional review title for native review output.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Optional custom review focus (e.g., numerical stability, data leakage, concurrency bugs).",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "default": DEFAULT_EFFORT,
                },
                "model": {
                    "type": "string",
                },
                "provider": {
                    "type": "string",
                    "enum": list(VALID_PROVIDERS),
                },
                "fast": {
                    "type": "boolean",
                    "description": "Optional speed shorthand: true forces Fast mode (~2x speed); false forces Standard speed (1x quota).",
                },
                "speed": {
                    "type": "string",
                    "enum": list(VALID_SPEEDS),
                    "description": "Optional speed tier override ('inherit', 'standard', 'fast', 'ultrafast').",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": True,
                    "description": "Defaults to true (--ephemeral) so one-off reviews do not clutter the Codex Desktop sidebar.",
                },
                "request_id": {
                    "type": "string",
                    "description": "Optional caller-generated idempotency key.",
                },
                "conversation_id": {
                    "type": "string",
                    "description": "Optional Antigravity Conversation ID from <user_information>.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "default": DEFAULT_WAIT_SECONDS,
                    "minimum": 0,
                    "maximum": MAX_WAIT_SECONDS,
                },
            },
            "required": ["cwd"],
        },
    },
    {
        "name": "codex_wait",
        "description": (
            f"Wait up to timeout_seconds (max {MAX_WAIT_SECONDS}s) for a running background Codex job to complete, "
            "returning either the full final output or an updated progress snapshot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Job ID returned by codex_run, codex_reply, or codex_review.",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "default": 90,
                    "minimum": 1,
                    "maximum": MAX_WAIT_SECONDS,
                },
                "tail_lines": {
                    "type": "integer",
                    "default": 25,
                    "minimum": 1,
                    "maximum": 200,
                },
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "codex_status",
        "description": (
            "Non-blocking status check for a specific job_id (shows live progress, thread_id, "
            "elapsed time, and final output if completed). Omit job_id to list recent Codex jobs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Specific job ID to inspect. Omit to list recent jobs.",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Max recent jobs to list when job_id is omitted.",
                },
                "tail_lines": {
                    "type": "integer",
                    "default": 25,
                    "minimum": 1,
                    "maximum": 200,
                },
            },
        },
    },
    {
        "name": "codex_cancel",
        "description": "Terminate a running background Codex job cleanly (no-op if already completed/failed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Job ID to cancel.",
                }
            },
            "required": ["job_id"],
        },
        "_meta": {
            "ui": {"visibility": ["model", "app"]},
        },
    },
    {
        "name": "codex_console",
        "title": "Co",
        "description": (
            "Open or refresh the Co [27] (Codex Collab) visual console showing engine health, "
            "live running jobs, retained audit & derivation receipts, and tracked multi-turn threads."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Optional job_id to focus when opening or updating the Co console.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session_id ('thread:<id>' or 'job:<id>') to focus.",
                },
                "limit": {
                    "type": "integer",
                    "default": 60,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Maximum number of recent jobs to include (default 60, max 100).",
                },
            },
        },
        "_meta": {
            "ui": {
                "resourceUri": UI_RESOURCE_URI,
                "visibility": ["model", "app"],
            },
            "ui/resourceUri": UI_RESOURCE_URI,
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "global", "title": "Co"},
                    {"type": "aux_pane", "title": "Co"},
                ]
            },
        },
    },
    {
        "name": "codex_job_detail",
        "title": "Co Job Receipt Detail",
        "description": "App-only helper returning full prompt, Markdown output, stream events, and metadata for a job_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Job ID to load.",
                },
                "tail_lines": {
                    "type": "integer",
                    "default": 80,
                    "minimum": 1,
                    "maximum": 200,
                },
            },
            "required": ["job_id"],
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "codex_session_detail",
        "title": "Co Session Timeline Detail",
        "description": "App-only helper returning chronological turn-by-turn conversation detail for a session_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session identifier ('thread:<thread_id>' or 'job:<job_id>').",
                },
                "tail_lines": {
                    "type": "integer",
                    "default": 80,
                    "minimum": 1,
                    "maximum": 200,
                },
            },
            "required": ["session_id"],
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "codex_set_defaults",
        "title": "Co Update Defaults",
        "description": "App-only helper persisting live default reasoning effort, model, or speed in ui_prefs.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "default_effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                },
                "default_model": {
                    "type": "string",
                },
                "default_speed": {
                    "type": "string",
                    "enum": list(VALID_SPEEDS),
                },
            },
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "codex_get_settings",
        "title": "Co Read Provider Settings",
        "description": "App-only helper returning multi-provider presets, masked API key status, and runtime preferences.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_save_provider",
        "title": "Co Save Provider Settings",
        "description": "App-only helper saving provider configuration in ui_prefs.json and private API keys in 0600 provider_secrets.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_id": {"type": "string", "enum": list(VALID_PROVIDERS)},
                "set_active": {"type": "boolean"},
                "name": {"type": "string"},
                "base_url": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string", "enum": list(VALID_EFFORTS)},
                "requires_auth": {"type": "boolean"},
                "api_key": {"type": "string"},
                "clear_api_key": {"type": "boolean"},
                "http_headers": {"type": "object"},
                "query_params": {"type": "object"},
                "default_speed": {"type": "string", "enum": list(VALID_SPEEDS)},
                "max_jobs": {"type": "integer"},
                "codex_bin": {"type": "string"},
            },
            "required": ["provider_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_test_provider",
        "title": "Co Test Provider Connection",
        "description": "App-only helper testing /v1/responses connectivity and credentials for a provider profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_id": {"type": "string", "enum": list(VALID_PROVIDERS)},
                "base_url": {"type": "string"},
                "model": {"type": "string"},
                "api_key": {"type": "string"},
                "clear_api_key": {"type": "boolean"},
                "requires_auth": {"type": "boolean"},
                "http_headers": {"type": "object"},
                "query_params": {"type": "object"},
                "codex_bin": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

UI_RESOURCES: List[Dict[str, Any]] = [
    {
        "uri": UI_RESOURCE_URI,
        "name": "Co Console",
        "title": "Co",
        "description": "Full-page Left Sidebar and Side Pane operational console for Co [27] (Codex Collab).",
        "mimeType": UI_RESOURCE_MIME,
        "_meta": {
            "ui": {
                "prefersBorder": False,
            }
        },
    }
]

STRUCTURED_UI_TOOLS: Set[str] = {
    "codex_console",
    "codex_job_detail",
    "codex_session_detail",
    "codex_set_defaults",
    "codex_get_settings",
    "codex_save_provider",
    "codex_test_provider",
    "codex_cancel",
    "codex_status",
}

APP_ONLY_TOOLS: Set[str] = {
    t["name"]
    for t in TOOLS
    if ((t.get("_meta") or {}).get("ui") or {}).get("visibility") == ["app"]
}

TOOL_HANDLERS = {
    "codex_run": handle_codex_run,
    "codex_reply": handle_codex_reply,
    "codex_review": handle_codex_review,
    "codex_wait": handle_codex_wait,
    "codex_status": handle_codex_status,
    "codex_cancel": handle_codex_cancel,
    "codex_console": handle_codex_console,
    "codex_job_detail": handle_codex_job_detail,
    "codex_session_detail": handle_codex_session_detail,
    "codex_set_defaults": handle_codex_set_defaults,
    "codex_get_settings": handle_codex_get_settings,
    "codex_save_provider": handle_codex_save_provider,
    "codex_test_provider": handle_codex_test_provider,
}


def send_jsonrpc(payload: Any) -> None:
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    with STDOUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def make_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def make_error(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def register_wait_context(req_id: Any, started_mono: float) -> Tuple[str, RequestWaitContext]:
    req_key = json.dumps(req_id, sort_keys=True)
    ctx = RequestWaitContext(req_id=req_id, started_mono=started_mono)
    with CANCELLED_REQ_LOCK:
        IN_FLIGHT_REQUESTS[req_key] = ctx
    return req_key, ctx


def unregister_wait_context(req_key: str) -> None:
    with CANCELLED_REQ_LOCK:
        IN_FLIGHT_REQUESTS.pop(req_key, None)


def execute_tool_payload(params: Dict[str, Any], wait_ctx: Optional[RequestWaitContext]) -> Dict[str, Any]:
    name = params.get("name")
    raw_args = params.get("arguments")
    if raw_args is None:
        arguments: Dict[str, Any] = {}
    elif isinstance(raw_args, dict):
        arguments = raw_args
    else:
        raise TypeError("Tool 'arguments' must be a JSON object")

    name_str = str(name or "")
    if CLIENT_INITIALIZED and not CLIENT_SUPPORTS_MCP_UI and name_str in APP_ONLY_TOOLS:
        raise KeyError(f"Tool '{name_str}' is restricted to MCP Apps UI clients")
    handler = TOOL_HANDLERS.get(name_str)
    if handler is None:
        raise KeyError(f"Unknown tool: {name}")

    data = handler(arguments, wait_ctx=wait_ctx)
    is_err = bool(
        name in ("codex_run", "codex_reply", "codex_review", "codex_wait")
        and data.get("status") in ("failed", "exited_unknown")
    )
    if name == "codex_console" and isinstance(data, dict):
        # Model-facing text exposes an explicit minimal allowlist of operational status fields ONLY
        # (never cross-workspace project names, filesystem paths, conversation IDs/titles, or prompts),
        # while structuredContent delivers the full interactive UI payload to the Co iframe.
        allowed_job_fields = (
            "job_id",
            "session_id",
            "mode",
            "status",
            "thread_id",
            "turn_index",
            "ephemeral",
            "worktree",
            "effort",
            "model",
            "speed",
            "sandbox",
            "started_at",
            "elapsed_seconds",
            "scope_kind",
        )
        sanitized_recent = [
            {k: j[k] for k in allowed_job_fields if k in j}
            for j in (data.get("jobs") or [])[:15]
            if isinstance(j, dict)
        ]
        compact_text_obj = {
            "engine": data.get("engine"),
            "inventory": data.get("inventory"),
            "selected_job_id": data.get("selected_job_id"),
            "returned_jobs": len(data.get("jobs") or []),
            "thread_count": len(data.get("threads") or []),
            "recent_jobs": sanitized_recent,
        }
        text_str = json.dumps(compact_text_obj, ensure_ascii=False, indent=2)
    else:
        text_str = json.dumps(data, ensure_ascii=False, indent=2)

    result_obj: Dict[str, Any] = {
        "content": [
            {
                "type": "text",
                "text": text_str,
            }
        ],
        "isError": is_err,
    }
    if name in STRUCTURED_UI_TOOLS and isinstance(data, dict):
        result_obj["structuredContent"] = data
    return result_obj


def run_tool_with_registered_ctx(req_id: Any, params: Dict[str, Any], req_key: str, wait_ctx: RequestWaitContext) -> Dict[str, Any]:
    try:
        return make_result(req_id, execute_tool_payload(params, wait_ctx))
    except (KeyError, TypeError) as exc:
        return make_error(req_id, -32602, str(exc))
    except Exception as exc:
        return make_result(
            req_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"error": str(exc), "tool": params.get("name")},
                            ensure_ascii=False,
                            indent=2,
                        ),
                    }
                ],
                "isError": True,
            },
        )
    finally:
        unregister_wait_context(req_key)


def dispatch_async_tool_call(req_id: Any, params: Dict[str, Any], req_key: str, wait_ctx: RequestWaitContext) -> None:
    resp = run_tool_with_registered_ctx(req_id, params, req_key, wait_ctx)
    send_jsonrpc(resp)


def dispatch_async_batch(items: List[Any], started_mono: float) -> None:
    """Process a JSON-RPC batch off the stdin reader thread so cancellations/pings stay responsive."""
    pre_registered: Dict[int, Tuple[str, RequestWaitContext]] = {}
    for idx, item in enumerate(items):
        if isinstance(item, dict) and item.get("method") == "tools/call" and item.get("id") is not None:
            pre_registered[idx] = register_wait_context(item["id"], started_mono)

    responses: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if idx in pre_registered:
            req_key, wait_ctx = pre_registered[idx]
            raw_params = item.get("params")
            if raw_params is not None and not isinstance(raw_params, dict):
                unregister_wait_context(req_key)
                responses.append(make_error(item["id"], -32602, "Invalid params: expected JSON object"))
            else:
                responses.append(run_tool_with_registered_ctx(item["id"], raw_params or {}, req_key, wait_ctx))
        else:
            resp = process_single_message(item, started_mono, allow_async_spawn=False)
            if resp is not None:
                responses.append(resp)

    if responses:
        send_jsonrpc(responses)


CLIENT_INITIALIZED: bool = False
CLIENT_SUPPORTS_MCP_UI: bool = False


def _visible_tools_for_client() -> List[Dict[str, Any]]:
    if CLIENT_SUPPORTS_MCP_UI:
        return TOOLS
    # Non-UI MCP clients (such as Antigravity CLI) ignore `_meta.ui.visibility` and expose all
    # listed tools to the LLM; hide `visibility == ["app"]` helpers from `tools/list` on those clients.
    filtered: List[Dict[str, Any]] = []
    for t in TOOLS:
        if t["name"] in APP_ONLY_TOOLS:
            continue
        filtered.append(t)
    return filtered


def process_single_message(msg: Any, started_mono: float, allow_async_spawn: bool = True) -> Optional[Dict[str, Any]]:
    global CLIENT_INITIALIZED, CLIENT_SUPPORTS_MCP_UI
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        req_id = msg.get("id") if isinstance(msg, dict) and "id" in msg else None
        return make_error(req_id, -32600, "Invalid Request")

    method = msg.get("method")
    has_id = "id" in msg and msg.get("id") is not None
    req_id = msg.get("id")
    raw_params = msg.get("params")

    if not isinstance(method, str) or not method:
        return make_error(req_id if has_id else None, -32600, "Invalid Request: missing method")

    if raw_params is not None and not isinstance(raw_params, dict):
        if not has_id:
            return None
        return make_error(req_id, -32602, "Invalid params: expected JSON object")

    params: Dict[str, Any] = raw_params or {}

    if not has_id:
        if method == "notifications/cancelled":
            cancelled_id = params.get("requestId")
            if cancelled_id is not None:
                key = json.dumps(cancelled_id, sort_keys=True)
                with CANCELLED_REQ_LOCK:
                    ctx = IN_FLIGHT_REQUESTS.get(key)
                    if ctx is not None:
                        ctx.cancel_event.set()
        return None

    if method == "initialize":
        requested_ver = str(params.get("protocolVersion") or "").strip()
        negotiated = requested_ver if requested_ver in SUPPORTED_PROTOCOL_VERSIONS else FALLBACK_PROTOCOL_VERSION
        caps_in = params.get("capabilities") if isinstance(params.get("capabilities"), dict) else {}
        exts_in = caps_in.get("extensions") if isinstance(caps_in.get("extensions"), dict) else {}
        CLIENT_INITIALIZED = True
        CLIENT_SUPPORTS_MCP_UI = bool(
            "io.modelcontextprotocol/ui" in exts_in or "com.google.antigravity/ui" in exts_in
        )
        return make_result(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )

    if method == "ping":
        return make_result(req_id, {})

    if method == "tools/list":
        return make_result(req_id, {"tools": _visible_tools_for_client()})

    if method == "resources/list":
        return make_result(req_id, {"resources": UI_RESOURCES})

    if method == "resources/templates/list":
        return make_result(req_id, {"resourceTemplates": []})

    if method == "resources/read":
        raw_uri = params.get("uri")
        if not isinstance(raw_uri, str) or not raw_uri.strip():
            return make_error(req_id, -32602, "Invalid params: 'uri' must be a non-empty string")
        uri = raw_uri.strip()
        if uri != UI_RESOURCE_URI:
            return make_error(req_id, -32002, f"Resource not found: {uri}", {"uri": uri})
        try:
            html_doc = read_ui_console_html()
        except Exception as exc:
            return make_error(req_id, -32603, f"Failed to read UI resource: {exc}")
        return make_result(
            req_id,
            {
                "contents": [
                    {
                        "uri": UI_RESOURCE_URI,
                        "mimeType": UI_RESOURCE_MIME,
                        "text": html_doc,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        )

    if method == "tools/call":
        # Register cancellation context BEFORE spawning the worker thread to prevent early-cancel race
        req_key, wait_ctx = register_wait_context(req_id, started_mono)
        if not allow_async_spawn:
            return run_tool_with_registered_ctx(req_id, params, req_key, wait_ctx)
        try:
            threading.Thread(
                target=dispatch_async_tool_call,
                args=(req_id, params, req_key, wait_ctx),
                name=f"tool-{params.get('name', 'unknown')}",
                daemon=True,
            ).start()
        except Exception:
            unregister_wait_context(req_key)
            raise
        return None

    return make_error(req_id, -32601, f"Method not found: {method}")


def main() -> int:
    global CLIENT_INITIALIZED
    CLIENT_INITIALIZED = True
    tighten_existing_state_permissions()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        started_mono = time.monotonic()
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            send_jsonrpc(make_error(None, -32700, f"Parse error: {exc}"))
            continue

        if isinstance(parsed, list):
            if not parsed:
                send_jsonrpc(make_error(None, -32600, "Invalid Request: empty batch"))
                continue
            threading.Thread(
                target=dispatch_async_batch,
                args=(parsed, started_mono),
                name="jsonrpc-batch",
                daemon=True,
            ).start()
            continue

        resp = process_single_message(parsed, started_mono, allow_async_spawn=True)
        if resp is not None:
            send_jsonrpc(resp)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
