# SPDX-License-Identifier: Apache-2.0
"""Verified Mixed GGUF, local chat, authenticated API and opt-in compatibility probe."""

from __future__ import annotations

import datetime
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import engine
import monitor as mac
import metrics as stats
from monitor import Halt, ensure
from models import MIXED, DRAFT

HOST = "127.0.0.1"
NOW = time.monotonic
REASONS = {
    "headroom": "Not enough headroom for this guarded test. Try without the assistant or close other apps.",
    "memory": "Server memory exceeded the test budget.",
    "pressure": "macOS memory pressure rose.",
    "swap": "System swap grew by at least 128 MiB.",
    "space": "Keep more than 11 GiB free on the internal disk.",
    "power": "The Mac spent ten continuous minutes on battery.",
    "thermal": "Let the Mac cool down before retrying.",
    "drive": "A file changed, the drive disconnected, or a STOP marker was found.",
    "startup": "Check llama-server compatibility, the model and the draft. Version 0.9.0 is the development control.",
    "server": "Could not keep the local server running.",
    "interrupted": "Stopped by user.",
    "monitor": "Resource monitoring failed.",
    "stream": "The server did not return all required counters.",
    "timeout": "The local server exceeded the time limit.",
}


def note(*msg):
    print(*msg, file=sys.stderr, flush=True)


def clean():
    return {
        k: os.environ[k]
        for k in ("HOME", "LANG", "TMPDIR", "USER", "LOGNAME")
        if k in os.environ
    } | {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HF_HUB_OFFLINE": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
    }


def command(server, target, model, draft, port, auth):
    ensure(target == "large", "startup")
    args = [
        str(server), "--model", str(model), "--host", HOST, "--port", str(port),
        "--ctx-size", str(stats.CONTEXT), "--parallel", "1", "--cache-ram", "0",
        "--fit", "off", "--gpu-layers", "all", "--flash-attn", "on",
        "--batch-size", "512", "--ubatch-size", "128",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "--reasoning-budget", "-1", "--jinja", "--offline", "--metrics",
        "--verbosity", "4", "--no-webui",
    ]
    if draft:
        args += [
            "--spec-type", "draft-dflash", "--spec-draft-model", str(draft),
            "--spec-draft-n-max", "4", "--spec-draft-ngl", "all",
            "--spec-draft-sampling", "greedy", "--spec-draft-p-min", "0.0",
            "--spec-draft-n-ubatch", "16",
        ]
    return engine.local_only([*args, "--api-key-file", str(auth)])


@contextmanager
def request(port, key, path, body=None, timeout=2):
    link = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        link.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        with link.getresponse() as response:
            yield response
    finally:
        link.close()


def ready(port, key, child, model):
    end = NOW() + 360.0
    while True:
        ensure(child.poll() is None, "startup")
        ensure(NOW() < end, "timeout")
        time.sleep(0.25)
        try:
            with request(port, key, "/props") as response:
                if response.status == 503:
                    continue
                ensure(response.status == 200, "startup")
                props = json.loads(response.read(2**20))
                ensure(
                    props.get("model_path")
                    and Path(props["model_path"]).resolve() == model
                    and props.get("total_slots") == 1
                    and props.get("endpoint_metrics") is True
                    and props.get("default_generation_settings", {}).get("n_ctx")
                    == stats.CONTEXT,
                    "startup",
                )
            break
        except (ConnectionError, TimeoutError, http.client.HTTPException):
            continue
    with request(port, "invalid", "/v1/chat/completions", {}) as res:
        ensure(res.status == 401, "startup")


@contextmanager
def service(server, target, model, draft, watch):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    key = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="muse-mac-") as tmp:
        auth = Path(tmp) / "session.key"
        auth.write_text(key + "\n")
        auth.chmod(0o600)
        argv = command(server, target, model, draft, port, auth)
        watch.tick(force=True)
        begin = NOW()
        watch.until = begin + 360.0
        child = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=clean(),
            cwd=tmp,
            start_new_session=True,
        )
        monitor = threading.Thread(target=watch.watch, args=(child,), daemon=True)
        try:
            monitor.start()
            ready(port, key, child, model)
            auth.unlink()
            yield port, key, NOW() - begin
            ensure(child.poll() is None, "server")
        finally:
            watch.stop.set()
            if monitor.ident is not None:
                monitor.join(10)
            mac.guard.stop(child)
            mac.guard.stop_helpers(child.pid)
            if watch.reason:
                raise Halt(watch.reason)
            ensure(not monitor.is_alive(), "monitor")
        watch.until = None
        watch.tick(force=True)


def body(messages, cap, pilot):
    data = {
        "model": "local",
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": cap,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 64,
        "min_p": 0.0,
        "reasoning_effort": "low",
        "cache_prompt": False,
        "chat_template_kwargs": {
            "current_date": engine.PROMPT_DATE
            if pilot
            else datetime.date.today().isoformat()
        },
    }
    if pilot:
        data["seed"] = 22907
    return data


def stream(response, begin, emit=None, cancelled=None):
    usage = timing = finish = first = visible = None
    chars = 0
    while True:
        line = response.readline(1 << 16)
        if cancelled and cancelled():
            return None, None, "cancelled", NOW() - begin, first, visible
        chars += len(line)
        ensure(0 < len(line) < (1 << 16) and chars <= 8 << 20, "stream")
        if not line.startswith(b"data:"):
            continue
        line = line[5:].strip()
        now = NOW() - begin
        if line == b"[DONE]":
            ensure(finish in ("stop", "length"), "stream")
            return usage, timing, finish, now, first, visible
        event = json.loads(line)
        ensure(isinstance(event, dict) and not event.get("error"), "stream")
        usage = event.get("usage") or usage
        timing = event.get("timings") or timing
        for choice in event.get("choices", []):
            delta = choice.get("delta") or {}
            text = delta.get("content") or ""
            thinking = delta.get("reasoning_content") or ""
            ensure(
                isinstance(text, str)
                and isinstance(thinking, str)
                and not delta.get("tool_calls"),
                "stream",
            )
            if first is None and (thinking or text):
                first = now
            if visible is None and text.strip():
                visible = now
            if emit and text:
                emit(text)
            finish = choice.get("finish_reason") or finish


def reply(port, key, watch, messages, cap, emit=None):
    begin = NOW()
    limit = 240 if emit is None else 600
    watch.until = begin + limit
    try:
        with request(
            port,
            key,
            "/v1/chat/completions",
            body(messages, cap, emit is None),
            timeout=limit,
        ) as response:
            ensure(response.status == 200, "stream")
            return stream(response, begin, emit)
    finally:
        watch.until = None


def one(prompt):
    return {"role": "user", "content": prompt}


def probe(port, key, watch, r):
    for i, prompt in enumerate(stats.PROMPTS):
        note("Warming up" if not i else f"Measurement {i}/{stats.TRIALS}")
        cap = 32 if not i else stats.CAP
        response = reply(port, key, watch, [one(prompt)], cap)
        if i:
            t = stats.measure(*response, cap, r["draft"] != "none")
            r["trials"].append(t)
    ensure(r["draft"] == "none" or any(t["drafted"] for t in r["trials"]), "stream")


def chat(port, key, watch):
    import select

    watch.until = None
    history = []
    note("Type /new to reset or /exit to quit. Chat is never logged.")
    while True:
        print("\nYou › ", end="", flush=True)
        while not select.select([sys.stdin], [], [], 0.3)[0]:
            if watch.reason:
                raise Halt(watch.reason)
        line = sys.stdin.readline()
        text = line.strip()
        if not line or text == "/exit":
            break
        if text == "/new":
            history.clear()
            continue
        if not text:
            continue
        chunks = []

        def emit(part, chunks=chunks):
            # Terminal control sequences have no purpose in model text.
            safe = "".join(c for c in part if c.isprintable() or c in "\n\t")
            chunks.append(safe)
            print(safe, end="", flush=True)

        print("Muse › ", end="", flush=True)
        question = history + [one(text)]
        _, _, finish, *_ = reply(port, key, watch, question, 2048, emit)
        print()
        if finish == "stop" and "".join(chunks).strip():
            history = question + [{"role": "assistant", "content": "".join(chunks)}]
        else:
            note("Incomplete reply. This turn will not be added to the conversation.")


def header(watch, version, target, draft):
    return {
        **watch.host,
        "schema": stats.SCHEMA,
        "result": "startup",
        "target": target,
        "draft": draft,
        "engine": version,
        "context": stats.CONTEXT,
        "width": 0 if draft == "none" else 4,
        "load_s": None,
        "start": watch.start,
        "peak": watch.peak,
        "trials": [],
    }


def serve(port, key, watch):
    """Hand off the existing verified loopback service to a local client."""
    if (
        HOST != "127.0.0.1"
        or type(port) is not int
        or not 0 < port < 65536
        or not isinstance(key, str)
        or len(key) < 32
    ):
        raise mac.Halt("startup")
    if watch.reason:
        raise mac.Halt(watch.reason)
    # The startup timeout has served its purpose. The monitor continues to
    # enforce resource, power and file checks for the lifetime of the server.
    watch.until = None
    with tempfile.TemporaryDirectory(prefix="muse-mac-api-") as tmp:
        path = Path(tmp) / "session.json"
        if path.parent.stat().st_mode & 0o077:
            raise mac.Halt("startup")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(
                {
                    "base_url": f"http://{HOST}:{port}/v1",
                    "api_key": key,
                    "model": "local",
                },
                stream,
            )
        first = mac.stamp(path)
        note(
            "Local API ready. Keep the session file private. Press Control-C or remove the file to stop."
        )
        print(path, flush=True)
        try:
            while not watch.stop.wait(0.25):
                if watch.reason:
                    raise mac.Halt(watch.reason)
                if not path.exists():
                    break
                if (
                    path.is_symlink()
                    or path.stat().st_mode & 0o077
                    or mac.stamp(path) != first
                ):
                    raise mac.Halt("drive")
        except KeyboardInterrupt:
            pass
        if watch.reason:
            raise mac.Halt(watch.reason)


def installed(path):
    server = Path(path).expanduser().resolve(strict=True)
    if not server.is_file() or not os.access(server, os.X_OK):
        raise ValueError("Select a trusted llama-server executable with --server.")
    version = engine.version(str(server), clean())
    if not stats.VERSION.fullmatch(version):
        raise ValueError("Unrecognized llama-server version. Development used 0.9.0.")
    return server, version


def weights(path, item):
    path = Path(path).expanduser()
    if path.is_dir():
        path = path / item.name
    if not path.is_file():
        raise ValueError(f"Cannot find {item.name}. Choose the GGUF or reconnect its drive.")
    file = path.resolve(strict=True)
    if file.stat().st_size != item.size:
        raise ValueError(f"Unexpected file size. Expected {item.name} ({item.size:,} bytes).")
    if os.path.lexists(file.parent / "STOP"):
        raise Halt("drive")
    return file


def load_paths(args):
    model = weights(args.model, MIXED)
    draft = None
    if args.draft is not None:
        draft = weights(model.parent if args.draft == "" else args.draft, DRAFT)
    return model, draft


def verify(model, draft, watch):
    def pin(name, path, table):
        note(f"Verifying {name}…")
        start = NOW()
        result, watch.files[path] = mac.pin(
            path, table, watch.tick, lambda pct: note(f"Verifying {name} · {pct}%")
        )
        note(f"Verified {name} in {NOW() - start:.1f} seconds.")
        return result
    target = pin("Mixed", model, stats.TARGETS)
    if draft:
        pin("DFlash-2", draft, stats.DRAFTS)
    watch.tick(force=True)
    return target


def budget(watch, size, interactive):
    try:
        watch.admission(size)
    except Halt as e:
        if str(e) != "headroom" or not interactive or size + 512 * stats.MIB > watch.limit:
            raise
        note("Warning. Available RAM is below the recommendation. Close other apps if possible.")


def run(args, window=None):
    model, draft = load_paths(args)
    if args.mode == "check":
        with mac.lock():
            verify(model, draft, mac.Monitor())
            print(f"Mixed verified · SHA-256 {MIXED.digest}")
            if draft:
                print(f"DFlash-2 verified · SHA-256 {DRAFT.digest}")
        return 0
    if args.mode == "probe" and args.out is not None:
        if os.path.lexists(args.out) or not args.out.parent.is_dir():
            raise ValueError("Choose a new report filename in an existing directory.")
    with mac.lock():
        server, version = installed(args.server)
        watch = mac.Monitor()
        watch.files[server] = mac.stamp(server)
        note(f"{watch.host['chip']} · {watch.host['ram_mib']/1024:g} GiB · "
             f"{watch.start['headroom_mib']/1024:.1f} GiB free plus file-backed")
        if not watch.start["ac"]:
            note("On battery. The session stops after ten continuous minutes off power.")
        record = header(watch, version, "large", "meta" if draft else "none")
        size = MIXED.size + (DRAFT.size if draft else 0)
        try:
            interactive = args.mode in ("chat", "serve", "window")
            budget(watch, size, interactive)
            target = verify(model, draft, watch)
            budget(watch, size, interactive)
            note(f"Starting llama-server {version}…")
            with service(server, target, model, draft, watch) as (port, key, load):
                record["load_s"] = stats.duration(load)
                watch.until = None
                if args.mode == "serve":
                    serve(port, key, watch)
                elif args.mode == "chat":
                    chat(port, key, watch)
                elif args.mode == "window" and window is not None:
                    window(port, key, watch)
                elif args.mode == "probe":
                    probe(port, key, watch, record)
                else:
                    raise ValueError("Unknown launch mode.")
            record["result"] = "ok"
        except KeyboardInterrupt:
            record["result"] = "interrupted"
        except Halt as exc:
            record["result"] = str(exc)
        except (TimeoutError, subprocess.TimeoutExpired):
            record["result"] = "timeout"
        except (OSError, http.client.HTTPException):
            record["result"] = "server"
        if record["result"] != "ok":
            note(REASONS.get(record["result"], REASONS["monitor"]))
        if args.mode == "probe":
            print(stats.summary(record))
            if args.out:
                stats.write(args.out, record)
                note("Report saved locally. Read the complete JSON before sharing.")
        return 0 if record["result"] == "ok" else 1
