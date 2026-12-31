# SPDX-License-Identifier: Apache-2.0
"""Private line-by-line IPC between the native window and the guarded launcher."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from queue import Queue, Empty
import signal
import sys
from threading import Event, Thread
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import monitor
import runtime


def send(kind, text=""):
    print(json.dumps({"kind": kind, "text": text}, ensure_ascii=True), flush=True)


def status(*lines):
    send("status", " ".join(str(line) for line in lines))


class Cancelled(Exception):
    pass


def turn(port, key, watch, messages, cancelled):
    pieces = []

    def emit(chunk):
        if cancelled.is_set():
            raise Cancelled
        pieces.append(chunk)
        send("delta", chunk)

    watch.until = time.monotonic() + 600
    try:
        payload = runtime.body(messages, 2048, False)
        with runtime.request(port, key, "/v1/chat/completions", payload, timeout=600) as response:
            if response.status == 400:
                send("incomplete", "This conversation may be too long. Start a new chat or shorten the message.")
                return None
            if response.status != 200:
                raise monitor.Halt("stream")
            _, _, finish, *_ = runtime.stream(response, time.monotonic(), emit, cancelled.is_set)
            if finish == "cancelled":
                raise Cancelled
    except Cancelled:
        send("incomplete", "Stopped. This turn was left out of the next request.")
        return None
    finally:
        watch.until = None
    content = "".join(pieces)
    if finish != "stop" or not content.strip():
        send("incomplete", "Reply incomplete. Try a shorter question or start a new chat.")
        return None
    send("done")
    return {"role": "assistant", "content": content}


class Inbox:
    def __init__(self):
        self.queue = Queue(maxsize=4)
        self.cancelled = Event()

    def listen(self):
        try:
            for line in sys.stdin:
                item = json.loads(line)
                kind = item["kind"]
                if kind == "cancel":
                    self.cancelled.set()
                elif kind in ("ask", "reset"):
                    self.queue.put_nowait(item)
                else:
                    break
        finally:
            # A closed pipe also covers a window that exits unexpectedly.
            os.kill(os.getpid(), signal.SIGINT)

    def chat(self, port, key, watch):
        history = []
        send("ready")
        while not watch.reason:
            try:
                event = self.queue.get(timeout=0.25)
            except Empty:
                continue
            if event["kind"] == "reset":
                history.clear()
                self.cancelled.clear()
                send("reset")
                continue
            text = event.get("text", "").strip()
            if not text or len(text) > 65536:
                send("incomplete", "Enter a shorter message.")
                continue
            request = history + [runtime.one(text)]
            answer = turn(port, key, watch, request, self.cancelled)
            self.cancelled.clear()
            if answer is not None:
                history = request + [answer]
        raise monitor.Halt(watch.reason)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--server", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--draft")
    args = parser.parse_args()
    args.mode = "window"
    os.umask(0o077)
    runtime.note = status
    inbox = Inbox()
    Thread(target=inbox.listen, daemon=True).start()
    try:
        return runtime.run(args, window=inbox.chat)
    except (ValueError, RuntimeError, SystemExit) as error:
        send("error", str(error))
    except monitor.Halt as error:
        send("error", runtime.REASONS.get(str(error), runtime.REASONS["monitor"]))
    except KeyboardInterrupt:
        return 0
    except Exception:
        send("error", "Check the selected model, llama-server installation and drive.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
