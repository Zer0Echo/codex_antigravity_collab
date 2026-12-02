#!/usr/bin/env python3
"""Zero-dependency Hybrid Sync/Async MCP Stdio Bridge for OpenAI Codex CLI.

Exposes Codex CLI (`codex exec`, `codex exec resume`, `codex exec review`) as an
MCP server for Antigravity (Gemini) using Python 3.9+ standard library only.

Key design goals:
- Compatible with Codex CLI >= 0.154 (where `codex mcp-server` was removed).
- Hybrid execution: `codex_run`, `codex_reply`, and `codex_review` wait up to
  `wait_seconds` (default 90s) for completion; if Codex is still reasoning, they
  gracefully hand back a `job_id` + live progress without killing the task or
  tripping MCP client timeouts.
- Concurrent-safe: handles parallel tool calls via worker threads + stdout lock.
- Crash-resilient: persists job metadata, prompt, JSONL events, stderr, and
  final output under `~/.gemini/codex-collab-jobs/<job_id>/`.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SERVER_NAME = "codex-collab-bridge"
SERVER_VERSION = "1.2.0"


def resolve_codex_bin() -> str:
    """Auto-discover the `codex` CLI binary across macOS (Homebrew/Intel) and Linux
    (npm-global, nvm, volta, fnm, cargo, local/bin), honoring CODEX_BIN if set."""
    explicit = os.environ.get("CODEX_BIN", "").strip()
    if explicit:
        expanded = os.path.expanduser(explicit)
        if os.path.isfile(expanded) and os.access(expanded, os.X_OK):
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
    candidate_dirs.extend(nvm_bins)

    seen = set()
    deduped = []
    for d in candidate_dirs:
        if d and d not in seen:
            seen.add(d)
            deduped.append(d)

    found = shutil.which("codex", path=":".join(deduped))
    if found:
        return found
    return explicit or "/opt/homebrew/bin/codex"


DEFAULT_CODEX_BIN = resolve_codex_bin()
DEFAULT_MODEL = os.environ.get("CODEX_DEFAULT_MODEL", "").strip() or None
_RAW_DEFAULT_EFFORT = os.environ.get("CODEX_DEFAULT_EFFORT", "max").strip().lower()
try:
    DEFAULT_MAX_JOBS = max(1, int(os.environ.get("CODEX_MAX_JOBS", "100")))
except ValueError:
    DEFAULT_MAX_JOBS = 100
STATE_DIR = Path(
    os.environ.get(
        "CODEX_BRIDGE_STATE_DIR",
        os.path.expanduser("~/.gemini/codex-collab-jobs"),
    )
)

VALID_SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
DEFAULT_EFFORT = _RAW_DEFAULT_EFFORT if _RAW_DEFAULT_EFFORT in VALID_EFFORTS else "max"
DEFAULT_WAIT_SECONDS = 120
MAX_WAIT_SECONDS = 180
MAX_INLINE_OUTPUT_CHARS = 60000

STDOUT_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()


class LiveJob:
    """In-memory handle for a job spawned by this server process."""

    def __init__(self, job_id: str, proc: subprocess.Popen[bytes], done_event: threading.Event):
        self.job_id = job_id
        self.proc = proc
        self.done_event = done_event


LIVE_JOBS: Dict[str, LiveJob] = {}


def log_err(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


def send_jsonrpc(payload: Dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    with STDOUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def send_result(req_id: Any, result: Dict[str, Any]) -> None:
    send_jsonrpc({"jsonrpc": "2.0", "id": req_id, "result": result})


def send_error(req_id: Any, code: int, message: str, data: Any = None) -> None:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    send_jsonrpc({"jsonrpc": "2.0", "id": req_id, "error": err})


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def is_git_repo(path: Path) -> bool:
    cur = path.resolve()
    while True:
        if (cur / ".git").exists():
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def is_pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def build_child_env() -> Dict[str, str]:
    env = os.environ.copy()
    path_parts = [p for p in env.get("PATH", "").split(":") if p]
    for needed in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        if needed not in path_parts:
            path_parts.insert(0, needed)
    env["PATH"] = ":".join(path_parts)
    env["NO_COLOR"] = "1"
    if env.get("TERM", "") in ("", "dumb"):
        env["TERM"] = "xterm-256color"
    return env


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
            if text:
                return f"reasoning: {text[:220]}"
            return None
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


def parse_events_file(events_path: Path, tail_lines: int = 25) -> Dict[str, Any]:
    thread_id: Optional[str] = None
    usage: Optional[Dict[str, Any]] = None
    last_agent_message: Optional[str] = None
    error_message: Optional[str] = None
    file_changes: List[Dict[str, Any]] = []
    activities: List[str] = []
    event_count = 0

    if not events_path.exists():
        return {
            "thread_id": None,
            "usage": None,
            "last_agent_message": None,
            "error_message": None,
            "file_changes": [],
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
                                file_changes.append(c)

                summary = summarize_event(ev)
                if summary:
                    activities.append(summary)
    except Exception as exc:
        log_err(f"Error parsing events file {events_path}: {exc}")

    return {
        "thread_id": thread_id,
        "usage": usage,
        "last_agent_message": last_agent_message,
        "error_message": error_message,
        "file_changes": file_changes,
        "recent_activity": activities[-max(1, tail_lines) :],
        "event_count": event_count,
    }


def read_tail(path: Path, max_lines: int = 30, max_chars: int = 4000) -> str:
    if not path.exists():
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        text = "".join(lines[-max_lines:]).strip()
        if len(text) > max_chars:
            return text[-max_chars:]
        return text
    except Exception:
        return ""


def read_final_output(job_dir: Path, parsed_events: Dict[str, Any]) -> Tuple[str, bool]:
    out_file = job_dir / "last_message.md"
    content = ""
    if out_file.exists():
        try:
            content = out_file.read_text(encoding="utf-8", errors="replace").strip()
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


def build_job_snapshot(job_id: str, tail_lines: int = 25, include_output: bool = True) -> Dict[str, Any]:
    job_dir = STATE_DIR / job_id
    meta_path = job_dir / "meta.json"
    meta = read_json(meta_path)
    if not meta:
        raise ValueError(f"Unknown job_id: {job_id}")

    events_path = job_dir / "events.jsonl"
    stderr_path = job_dir / "stderr.log"
    out_path = job_dir / "last_message.md"

    with JOBS_LOCK:
        live = LIVE_JOBS.get(job_id)

    # Reconcile persisted status if server restarted while job was running
    status = meta.get("status", "unknown")
    if status == "running" and live is None:
        if not is_pid_alive(meta.get("pid")):
            status = "completed" if out_path.exists() and out_path.stat().st_size > 0 else "exited_unknown"
            meta["status"] = status
            meta.setdefault("finished_at", time.time())
            atomic_write_json(meta_path, meta)

    parsed = parse_events_file(events_path, tail_lines=tail_lines)
    thread_id = parsed.get("thread_id") or meta.get("thread_id")
    if thread_id and thread_id != meta.get("thread_id"):
        meta["thread_id"] = thread_id
        atomic_write_json(meta_path, meta)

    now = time.time()
    started_at = meta.get("started_at") or meta.get("created_at") or now
    finished_at = meta.get("finished_at")
    elapsed = round((finished_at or now) - started_at, 2)

    turn_index = int(meta.get("turn_index") or 1)
    ephemeral = bool(meta.get("ephemeral", False))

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
        "worktree": meta.get("worktree", False),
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
    if parsed.get("error_message"):
        snap["error_message"] = parsed["error_message"]

    if status in ("completed", "failed", "cancelled", "exited_unknown"):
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
        entries: List[Tuple[float, Path, Dict[str, Any]]] = []
        for p in STATE_DIR.iterdir():
            if not p.is_dir():
                continue
            meta = read_json(p / "meta.json")
            if not meta:
                continue
            ts = float(meta.get("created_at") or p.stat().st_mtime)
            entries.append((ts, p, meta))
        entries.sort(key=lambda item: item[0], reverse=True)
        if len(entries) <= max_jobs:
            return
        with JOBS_LOCK:
            live_ids = set(LIVE_JOBS.keys())
        for _, job_dir, meta in entries[max_jobs:]:
            if job_dir.name in live_ids:
                continue
            if meta.get("status") == "running" and is_pid_alive(meta.get("pid")):
                continue
            shutil.rmtree(job_dir, ignore_errors=True)
    except Exception as exc:
        log_err(f"Error pruning old jobs: {exc}")


def spawn_codex_job(
    *,
    mode: str,
    cmd: List[str],
    cwd: Path,
    prompt_stdin: Optional[str],
    sandbox: str,
    effort: Optional[str],
    model: Optional[str],
    worktree: bool,
    ephemeral: bool,
    turn_index: int,
    max_jobs: int,
    initial_thread_id: Optional[str],
    job_dir: Path,
    wait_seconds: int,
) -> Dict[str, Any]:
    job_id = job_dir.name
    job_dir.mkdir(parents=True, exist_ok=True)
    events_path = job_dir / "events.jsonl"
    stderr_path = job_dir / "stderr.log"
    meta_path = job_dir / "meta.json"

    if prompt_stdin is not None:
        (job_dir / "prompt.txt").write_text(prompt_stdin, encoding="utf-8")

    now = time.time()
    meta: Dict[str, Any] = {
        "job_id": job_id,
        "mode": mode,
        "status": "running",
        "pid": None,
        "cwd": str(cwd),
        "sandbox": sandbox,
        "effort": effort,
        "model": model,
        "worktree": worktree,
        "ephemeral": ephemeral,
        "turn_index": turn_index,
        "thread_id": initial_thread_id,
        "cmd": cmd,
        "created_at": now,
        "started_at": now,
        "finished_at": None,
        "exit_code": None,
    }
    atomic_write_json(meta_path, meta)
    prune_old_jobs(max_jobs)

    stdout_f = open(events_path, "wb")
    stderr_f = open(stderr_path, "wb")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.PIPE if prompt_stdin is not None else subprocess.DEVNULL,
            stdout=stdout_f,
            stderr=stderr_f,
            env=build_child_env(),
            start_new_session=True,
        )
    except Exception:
        stdout_f.close()
        stderr_f.close()
        meta["status"] = "failed"
        meta["finished_at"] = time.time()
        atomic_write_json(meta_path, meta)
        raise

    if prompt_stdin is not None and proc.stdin is not None:
        try:
            proc.stdin.write(prompt_stdin.encode("utf-8"))
            proc.stdin.close()
        except BrokenPipeError:
            pass

    meta["pid"] = proc.pid
    atomic_write_json(meta_path, meta)

    done_event = threading.Event()
    live = LiveJob(job_id=job_id, proc=proc, done_event=done_event)
    with JOBS_LOCK:
        LIVE_JOBS[job_id] = live

    def _reaper() -> None:
        try:
            rc = proc.wait()
        finally:
            stdout_f.close()
            stderr_f.close()
            parsed = parse_events_file(events_path, tail_lines=5)
            cur_meta = read_json(meta_path) or meta
            if cur_meta.get("status") != "cancelled":
                cur_meta["status"] = "completed" if rc == 0 else "failed"
            cur_meta["exit_code"] = rc
            cur_meta["finished_at"] = time.time()
            if parsed.get("thread_id"):
                cur_meta["thread_id"] = parsed["thread_id"]
            atomic_write_json(meta_path, cur_meta)
            done_event.set()
            with JOBS_LOCK:
                LIVE_JOBS.pop(job_id, None)
            prune_old_jobs(max_jobs)

    threading.Thread(target=_reaper, name=f"reaper-{job_id}", daemon=True).start()

    wait_sec = max(0, min(int(wait_seconds), MAX_WAIT_SECONDS))
    if wait_sec > 0:
        done_event.wait(timeout=wait_sec)

    return build_job_snapshot(job_id)


def get_live_defaults() -> Tuple[str, Optional[str], str, int]:
    """Read CODEX_BIN, CODEX_DEFAULT_MODEL, CODEX_DEFAULT_EFFORT, and CODEX_MAX_JOBS dynamically
    from mcp_config.json so future config edits take effect immediately without restarting MCP."""
    cfg_override = os.environ.get("CODEX_MCP_CONFIG_PATH", "").strip()
    cfg_path = Path(cfg_override) if cfg_override else (Path(__file__).resolve().parent.parent / "mcp_config.json")
    cfg = read_json(cfg_path) or {}
    srv_env = (((cfg.get("mcpServers") or {}).get("codex_collab") or {}).get("env")) or {}
    cfg_bin = str(srv_env.get("CODEX_BIN") or "").strip()
    codex_bin = os.path.expanduser(cfg_bin) if cfg_bin else resolve_codex_bin()
    model = (str(srv_env.get("CODEX_DEFAULT_MODEL") or "").strip()) or DEFAULT_MODEL
    eff = (str(srv_env.get("CODEX_DEFAULT_EFFORT") or "").strip().lower()) or DEFAULT_EFFORT
    if eff not in VALID_EFFORTS:
        eff = DEFAULT_EFFORT
    try:
        max_jobs = max(1, int(srv_env.get("CODEX_MAX_JOBS") or DEFAULT_MAX_JOBS))
    except (TypeError, ValueError):
        max_jobs = DEFAULT_MAX_JOBS
    return codex_bin, model, eff, max_jobs


def validate_common_args(args: Dict[str, Any], default_effort: Optional[str] = None) -> Dict[str, Any]:
    codex_bin, live_default_model, live_default_effort, live_max_jobs = get_live_defaults()
    effective_default_effort = default_effort if default_effort is not None else live_default_effort
    if not os.path.isfile(codex_bin) or not os.access(codex_bin, os.X_OK):
        raise ValueError(
            f"Codex executable not found or not executable: {codex_bin}. "
            "Install @openai/codex or set CODEX_BIN in mcp_config.json."
        )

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

    model = args.get("model")
    if model is not None:
        model = str(model).strip() or None
    if model is None:
        model = live_default_model

    worktree = bool(args.get("worktree", False))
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

    wait_seconds = args.get("wait_seconds", DEFAULT_WAIT_SECONDS)
    try:
        wait_seconds = int(wait_seconds)
    except (TypeError, ValueError):
        raise ValueError("wait_seconds must be an integer")

    web_search = bool(args.get("web_search", False))
    output_schema = args.get("output_schema")
    if output_schema is not None and not isinstance(output_schema, dict):
        raise ValueError("output_schema must be a JSON object (dict)")

    return {
        "codex_bin": codex_bin,
        "cwd": cwd,
        "sandbox": sandbox,
        "effort": effort,
        "model": model,
        "worktree": worktree,
        "images": images,
        "add_dirs": add_dirs,
        "extra_config": extra_config,
        "wait_seconds": wait_seconds,
        "web_search": web_search,
        "output_schema": output_schema,
        "max_jobs": live_max_jobs,
    }


def make_job_dir(prefix: str) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S")
    job_id = f"{prefix}-{ts}-{uuid.uuid4().hex[:6]}"
    job_dir = STATE_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir


def handle_codex_run(args: Dict[str, Any]) -> Dict[str, Any]:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required and cannot be empty")

    cfg = validate_common_args(args, default_effort=None)
    ephemeral = bool(args.get("ephemeral", False))
    job_dir = make_job_dir("run")
    out_path = job_dir / "last_message.md"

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
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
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
        cwd=cfg["cwd"],
        prompt_stdin=prompt,
        sandbox=cfg["sandbox"],
        effort=cfg["effort"],
        model=cfg["model"],
        worktree=cfg["worktree"],
        ephemeral=ephemeral,
        turn_index=1,
        max_jobs=cfg["max_jobs"],
        initial_thread_id=None,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
    )


def find_meta_for_thread(thread_id: str) -> Optional[Dict[str, Any]]:
    if not STATE_DIR.exists():
        return None
    dirs = sorted(
        (p for p in STATE_DIR.iterdir() if p.is_dir() and (p / "meta.json").exists()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for d in dirs[:100]:
        meta = read_json(d / "meta.json")
        if meta and meta.get("thread_id") == thread_id:
            return meta
    return None


def handle_codex_reply(args: Dict[str, Any]) -> Dict[str, Any]:
    thread_id = str(args.get("thread_id") or "").strip()
    if not thread_id:
        raise ValueError("thread_id is required to resume a Codex session")
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required and cannot be empty")

    reply_args = dict(args)
    prior_meta = find_meta_for_thread(thread_id)
    turn_index = 2
    if prior_meta:
        if prior_meta.get("ephemeral"):
            raise ValueError(
                f"Thread {thread_id} was started with ephemeral=true and was not persisted to ~/.codex; "
                "start a fresh codex_run call with distilled context instead."
            )
        turn_index = int(prior_meta.get("turn_index") or 1) + 1
        if not reply_args.get("cwd") and prior_meta.get("cwd") and Path(str(prior_meta["cwd"])).is_dir():
            reply_args["cwd"] = str(prior_meta["cwd"])
        if not reply_args.get("model") and prior_meta.get("model"):
            reply_args["model"] = str(prior_meta["model"])
        if not reply_args.get("effort") and prior_meta.get("effort"):
            reply_args["effort"] = str(prior_meta["effort"])

    cfg = validate_common_args(reply_args, default_effort=None)
    job_dir = make_job_dir("reply")
    out_path = job_dir / "last_message.md"

    cmd: List[str] = [cfg["codex_bin"], "-a", "never"]
    if cfg["web_search"]:
        cmd.append("--search")
    cmd.extend(["exec", "-s", cfg["sandbox"], "-C", str(cfg["cwd"])])
    for d in cfg["add_dirs"]:
        cmd.extend(["--add-dir", d])
    cmd.append("resume")

    if cfg["worktree"]:
        cmd.append("--worktree")
    elif not is_git_repo(cfg["cwd"]):
        cmd.append("--skip-git-repo-check")
    if cfg["model"]:
        cmd.extend(["-m", cfg["model"]])
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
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
        cwd=cfg["cwd"],
        prompt_stdin=prompt,
        sandbox=cfg["sandbox"],
        effort=cfg["effort"],
        model=cfg["model"],
        worktree=cfg["worktree"],
        ephemeral=False,
        turn_index=turn_index,
        max_jobs=cfg["max_jobs"],
        initial_thread_id=thread_id,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
    )


def handle_codex_review(args: Dict[str, Any]) -> Dict[str, Any]:
    # Enforce read-only for reviews
    review_args = dict(args)
    review_args["sandbox"] = "read-only"
    cfg = validate_common_args(review_args, default_effort=None)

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

    job_dir = make_job_dir("review")
    out_path = job_dir / "last_message.md"
    ephemeral = bool(args.get("ephemeral", True))

    # Codex CLI 0.173 forbids combining --uncommitted/--base/--commit with [PROMPT].
    # When both a git scope AND custom review prompt are supplied, route through
    # `codex exec -s read-only` with an explicit git-diff review directive.
    if custom_prompt and scope in ("uncommitted", "base", "commit"):
        if scope == "uncommitted":
            target_desc = "all uncommitted changes (`git status` and `git diff`, including staged `git diff --cached` and untracked files)"
        elif scope == "base":
            target_desc = f"all changes compared against base branch `{base_branch}` (`git diff {base_branch}...HEAD`)"
        else:
            target_desc = f"commit `{commit_sha}` (`git show {commit_sha}`)"

        full_prompt = (
            f"Perform a rigorous, adversarial code review of {target_desc} in `{cfg['cwd']}`.\n"
            f"Do NOT modify any files.\n"
            f"Prioritize concrete bugs, numerical/statistical/data-leakage errors, edge cases, "
            f"race conditions, security risks, and regressions over style nitpicks.\n"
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
        if cfg["effort"]:
            cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
        for kv in cfg["extra_config"]:
            cmd.extend(["-c", kv])
        cmd.extend(["--json", "--color", "never", "-o", str(out_path), "-"])
        return spawn_codex_job(
            mode="review",
            cmd=cmd,
            cwd=cfg["cwd"],
            prompt_stdin=full_prompt,
            sandbox="read-only",
            effort=cfg["effort"],
            model=cfg["model"],
            worktree=False,
            ephemeral=ephemeral,
            turn_index=1,
            max_jobs=cfg["max_jobs"],
            initial_thread_id=None,
            job_dir=job_dir,
            wait_seconds=cfg["wait_seconds"],
        )

    # Native `codex exec review` path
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
    if cfg["effort"]:
        cmd.extend(["-c", f'model_reasoning_effort="{cfg["effort"]}"'])
    for kv in cfg["extra_config"]:
        cmd.extend(["-c", kv])
    cmd.extend(["--json", "-o", str(out_path)])

    prompt_stdin: Optional[str] = None
    if scope == "custom":
        cmd.append("-")
        prompt_stdin = custom_prompt

    return spawn_codex_job(
        mode="review",
        cmd=cmd,
        cwd=cfg["cwd"],
        prompt_stdin=prompt_stdin,
        sandbox="read-only",
        effort=cfg["effort"],
        model=cfg["model"],
        worktree=False,
        ephemeral=ephemeral,
        turn_index=1,
        max_jobs=cfg["max_jobs"],
        initial_thread_id=None,
        job_dir=job_dir,
        wait_seconds=cfg["wait_seconds"],
    )


def handle_codex_wait(args: Dict[str, Any]) -> Dict[str, Any]:
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        raise ValueError("job_id is required")

    timeout = max(1, min(int(args.get("timeout_seconds", 60)), MAX_WAIT_SECONDS))
    tail_lines = int(args.get("tail_lines", 25))

    with JOBS_LOCK:
        live = LIVE_JOBS.get(job_id)

    if live is not None:
        live.done_event.wait(timeout=timeout)
    else:
        # Fallback polling if server restarted after spawning job
        meta = read_json(STATE_DIR / job_id / "meta.json")
        if not meta:
            raise ValueError(f"Unknown job_id: {job_id}")
        deadline = time.time() + timeout
        while meta.get("status") == "running" and is_pid_alive(meta.get("pid")) and time.time() < deadline:
            time.sleep(1.0)
            meta = read_json(STATE_DIR / job_id / "meta.json") or meta

    return build_job_snapshot(job_id, tail_lines=tail_lines)


def handle_codex_status(args: Dict[str, Any]) -> Dict[str, Any]:
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        limit = max(1, min(int(args.get("limit", 10)), 50))
        jobs: List[Dict[str, Any]] = []
        if STATE_DIR.exists():
            dirs = sorted(
                (p for p in STATE_DIR.iterdir() if p.is_dir() and (p / "meta.json").exists()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for d in dirs[:limit]:
                try:
                    snap = build_job_snapshot(d.name, tail_lines=3, include_output=False)
                    jobs.append(
                        {
                            "job_id": snap["job_id"],
                            "mode": snap["mode"],
                            "status": snap["status"],
                            "thread_id": snap["thread_id"],
                            "effort": snap["effort"],
                            "sandbox": snap["sandbox"],
                            "elapsed_seconds": snap["elapsed_seconds"],
                            "cwd": snap["cwd"],
                        }
                    )
                except Exception:
                    continue
        return {"jobs": jobs, "state_dir": str(STATE_DIR)}

    tail_lines = int(args.get("tail_lines", 25))
    return build_job_snapshot(job_id, tail_lines=tail_lines)


def handle_codex_cancel(args: Dict[str, Any]) -> Dict[str, Any]:
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        raise ValueError("job_id is required")

    job_dir = STATE_DIR / job_id
    meta_path = job_dir / "meta.json"
    meta = read_json(meta_path)
    if not meta:
        raise ValueError(f"Unknown job_id: {job_id}")

    pid = meta.get("pid")
    terminated = False
    if pid and is_pid_alive(pid):
        try:
            os.killpg(pid, signal.SIGTERM)
            terminated = True
        except ProcessLookupError:
            pass
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
                terminated = True
            except Exception:
                pass

        # Brief grace period then SIGKILL
        deadline = time.time() + 3.0
        while time.time() < deadline and is_pid_alive(pid):
            time.sleep(0.2)
        if is_pid_alive(pid):
            try:
                os.killpg(pid, signal.SIGKILL)
            except Exception:
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass

    meta["status"] = "cancelled"
    meta["finished_at"] = time.time()
    atomic_write_json(meta_path, meta)

    snap = build_job_snapshot(job_id, tail_lines=10)
    snap["terminated_process"] = terminated
    return snap


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "codex_run",
        "description": (
            "Invoke OpenAI Codex CLI (GPT) on a distilled research, derivation, debugging, "
            "or engineering task. Hybrid sync/async: waits up to wait_seconds (default 90s) "
            "and returns the full answer + thread_id if finished; if Codex is still thinking, "
            "returns status='running' with a job_id and live activity so you can continue via "
            "codex_wait or codex_status without timeout loss. Set wait_seconds=0 to launch "
            "parallel background jobs immediately. Defaults to sandbox='read-only'."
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
                    "description": "Reasoning depth. Defaults to CODEX_DEFAULT_EFFORT (currently 'max'). Use 'max' for maximum single-thread reasoning depth (proofs, tough bugs, reviews) and 'ultra' for maximum reasoning with Codex internal multi-task delegation.",
                },
                "model": {
                    "type": "string",
                    "description": f"Optional Codex model slug override. Defaults to CODEX_DEFAULT_MODEL ({DEFAULT_MODEL or 'Codex CLI default'}).",
                },
                "worktree": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, runs Codex in an isolated managed Git worktree (requires cwd inside a Git repo).",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, runs Codex with --ephemeral (no session saved in ~/.codex; cannot be resumed via codex_reply). Keep false when multi-turn follow-up may be needed.",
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
                "wait_seconds": {
                    "type": "integer",
                    "default": DEFAULT_WAIT_SECONDS,
                    "minimum": 0,
                    "maximum": MAX_WAIT_SECONDS,
                    "description": "Max seconds to wait synchronously before returning a running job_id (0 = immediate async).",
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "codex_reply",
        "description": (
            "Continue an existing Codex conversation using its thread_id (`codex exec resume`), "
            "preserving full prior reasoning context across turns. Uses the same hybrid wait_seconds "
            "auto-handoff behavior as codex_run."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {
                    "type": "string",
                    "description": "The thread_id returned by a previous codex_run or codex_reply call.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Follow-up critique, clarification, counterexample, or next instruction.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Absolute working directory (match the original session's cwd).",
                },
                "sandbox": {
                    "type": "string",
                    "enum": list(VALID_SANDBOXES),
                    "default": "read-only",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "description": "Optional reasoning effort override for this follow-up turn.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model override.",
                },
                "images": {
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
            "Run an independent, read-only adversarial code review via Codex on a Git repository "
            "(uncommitted changes, diff against a base branch, a specific commit, or custom review prompt). "
            "Supports hybrid wait_seconds auto-handoff."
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
                    "description": "Which diff to review: uncommitted, base (vs base_branch), commit (commit_sha), or custom (prompt-defined).",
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
                "ephemeral": {
                    "type": "boolean",
                    "default": True,
                    "description": "Defaults to true (--ephemeral) so one-off reviews do not clutter the Codex Desktop sidebar. Set false only if you need the review thread saved in ~/.codex.",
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
            "Wait up to timeout_seconds for a running background Codex job to complete, returning "
            "either the full final output or an updated progress snapshot."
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
                    "default": 60,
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
        "description": "Terminate a running background Codex job and its child process group cleanly.",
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
    },
]

TOOL_HANDLERS = {
    "codex_run": handle_codex_run,
    "codex_reply": handle_codex_reply,
    "codex_review": handle_codex_review,
    "codex_wait": handle_codex_wait,
    "codex_status": handle_codex_status,
    "codex_cancel": handle_codex_cancel,
}


def dispatch_tool_call(req_id: Any, params: Dict[str, Any]) -> None:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        send_error(req_id, -32602, f"Unknown tool: {name}")
        return
    try:
        data = handler(arguments)
        send_result(
            req_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(data, ensure_ascii=False, indent=2),
                    }
                ],
                "isError": False,
            },
        )
    except Exception as exc:
        send_result(
            req_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"error": str(exc), "tool": name},
                            ensure_ascii=False,
                            indent=2,
                        ),
                    }
                ],
                "isError": True,
            },
        )


def handle_message(msg: Dict[str, Any]) -> None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    # Notifications have no id and expect no response
    if req_id is None:
        return

    if method == "initialize":
        client_ver = params.get("protocolVersion") or "2025-03-26"
        send_result(
            req_id,
            {
                "protocolVersion": client_ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
        return

    if method == "ping":
        send_result(req_id, {})
        return

    if method == "tools/list":
        send_result(req_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        threading.Thread(
            target=dispatch_tool_call,
            args=(req_id, params),
            name=f"tool-{params.get('name', 'unknown')}",
            daemon=True,
        ).start()
        return

    send_error(req_id, -32601, f"Method not found: {method}")


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            send_error(None, -32700, f"Parse error: {exc}")
            continue
        if not isinstance(msg, dict):
            send_error(None, -32600, "Invalid Request: expected JSON object")
            continue
        handle_message(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
