# SPDX-License-Identifier: Apache-2.0
"""Closed, reviewable schema for local Muse compatibility measurements. Stdlib only."""

from __future__ import annotations

import json
import math
import re
import statistics
from pathlib import Path

# Exact text-only GGUFs. Each byte count is decimal. Each hash covers the entire file.
from models import MIXED, DRAFT

TARGETS = {"large": MIXED.identity}
DRAFTS = {"meta": DRAFT.identity}
SCHEMA = "muse-mac-stock-pilot-v1"
CONTEXT = 16384
CAP = 128
# A primer and three simple synthetic tasks. None is a correctness benchmark.
PROMPTS = (
    "Write the numbers from one to ten in words.",
    "Explain how rain reaches a city reservoir. Give a detailed explanation in five numbered paragraphs.",
    "Write a Python function that merges two sorted lists, explain the algorithm and give five short test cases.",
    "List the following stops in reverse order, retaining the color and the index at every stop. "
    + " ".join(
        f"Stop {k} {('red', 'blue', 'green', 'gold', 'pink')[k % 5]}."
        for k in range(1, 129)
    ),
)
TRIALS = len(PROMPTS) - 1
CHIP = re.compile(r"Apple M[1-9][0-9]?(?: (?:Pro|Max|Ultra))?")
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,5})?")
RESULT = (
    "ok",
    "headroom",
    "pressure",
    "swap",
    "space",
    "memory",
    "thermal",
    "power",
    "drive",
    "interrupted",
    "startup",
    "timeout",
    "server",
    "stream",
    "monitor",
)
GIB = 1 << 30
MIB = 1 << 20


def check(value):
    if not value:
        raise ValueError("Invalid Muse measurement or report")


def fields(item, keys):
    check(type(item) is dict and set(item) == set(keys.split()))


def count(n, lo=0, hi=10**7):
    check(type(n) is int and lo <= n <= hi)
    return n


def duration(s, upper=3600):
    check(type(s) in (float, int) and 1e-6 <= s <= upper and math.isfinite(s))
    return round(float(s), 6)


def parse_time(t):
    return duration(duration(t, 3_600_000) / 1000)


def measure(usage, timing, finish, elapsed, first, visible, cap, has_draft):
    """Project untrusted server data into explicit numeric measurements."""
    check(isinstance(usage, dict) and isinstance(timing, dict))
    n = count(usage.get("completion_tokens"), 1, cap)
    prompt = count(usage.get("prompt_tokens"), 1, CONTEXT)
    check(count(timing.get("predicted_n"), 1, cap) == n)
    check(finish in ("stop", "length"))
    proposed = count(timing.get("draft_n", 0), 0, 8 * cap + 8)
    accepted = count(timing.get("draft_n_accepted", 0), 0, min(n, proposed))
    check(has_draft or proposed == 0)
    check(visible is None or first is not None)
    return {
        "prompt": prompt,
        "output": n,
        "finish": finish,
        "wall_s": duration(elapsed),
        "first_s": duration(first) if first is not None else None,
        "visible_s": duration(visible) if visible is not None else None,
        "prefill_s": parse_time(timing.get("prompt_ms")),
        "decode_s": parse_time(timing.get("predicted_ms")),
        "drafted": proposed,
        "accepted": accepted,
    }


def validate(r):
    fields(
        r,
        "schema result chip macos ram_mib engine target draft width context load_s start peak trials",
    )
    check(r["schema"] == SCHEMA and r["result"] in RESULT)
    check(type(r["chip"]) is str and CHIP.fullmatch(r["chip"]))
    check(type(r["macos"]) is str and VERSION.fullmatch(r["macos"]))
    check(type(r["engine"]) is str and VERSION.fullmatch(r["engine"]))
    check(type(r["target"]) is str and r["target"] in TARGETS)
    draft = r["draft"]
    check(type(draft) is str and draft in (*DRAFTS, "none"))
    check(count(r["width"]) == (0 if draft == "none" else 4))
    check(count(r["context"]) == CONTEXT)
    ram = count(r["ram_mib"], 2048, 4 * 1024**2)
    if r["load_s"] is not None:
        duration(r["load_s"])
    start, peak = r["start"], r["peak"]
    fields(start, "headroom_mib swap_mib ac")
    fields(
        peak,
        "rss_mib footprint_mib swap_growth_mib pressure thermal sampled_on_battery",
    )
    count(start["headroom_mib"], 0, ram)
    count(start["swap_mib"])
    check(type(start["ac"]) is type(peak["sampled_on_battery"]) is bool)
    count(peak["rss_mib"], 0, 2 * ram)
    count(peak["footprint_mib"], 0, 2 * ram)
    count(peak["swap_growth_mib"])
    count(peak["pressure"], 0, 255)
    count(peak["thermal"], 0, 3)
    check(type(r["trials"]) is list and len(r["trials"]) <= TRIALS)
    if r["trials"] or r["result"] == "ok":
        check(
            r["load_s"] is not None
            and peak["rss_mib"] > 0
            and peak["footprint_mib"] > 0
        )
    for t in r["trials"]:
        fields(
            t,
            "prompt output finish wall_s first_s visible_s prefill_s decode_s drafted accepted",
        )
        n = count(t["output"], 1, CAP)
        count(t["prompt"], 1, CONTEXT - n)
        check(t["finish"] in ("length", "stop"))
        wall = duration(t["wall_s"])
        for metric in ("prefill_s", "decode_s"):
            check(duration(t[metric]) <= wall + 0.15)
        if t["first_s"] is not None:
            check(duration(t["first_s"]) <= wall)
        if t["visible_s"] is not None:
            check(
                t["first_s"] is not None
                and t["first_s"] <= duration(t["visible_s"]) <= wall
            )
        proposed = count(t["drafted"], 0, 8 * CAP + 8)
        count(t["accepted"], 0, min(n, proposed))
        check(draft != "none" or proposed == 0)
    if r["result"] == "ok":
        check(len(r["trials"]) == TRIALS)
        check(max(peak["rss_mib"], peak["footprint_mib"]) <= min(16384, ram - 3072))
        check(start["ac"] or peak["sampled_on_battery"])
        check(draft == "none" or any(t["drafted"] for t in r["trials"]))
        check(
            peak["thermal"] <= 1
            and peak["pressure"] == 1
            and peak["swap_growth_mib"] <= 128
        )
    return r


def summary(r):
    validate(r)
    p = r["peak"]
    lines = [
        f"{r['chip']} · {r['ram_mib'] / 1024:g} GiB · Mixed · draft {r['draft']}",
        f"Status {r['result']} · {len(r['trials'])}/{TRIALS} measured replies",
        f"Server peak {p['rss_mib'] / 1024:.2f} GiB RSS · {p['footprint_mib'] / 1024:.2f} GiB footprint · peak system swap growth {p['swap_growth_mib']} MiB",
    ]
    if r["result"] == "ok":
        trials = r["trials"]
        median = statistics.median(t["output"] / t["decode_s"] for t in trials)
        lines.append(
            f"Median decode {median:.2f} tok/s including reasoning · short compatibility test only"
        )
        shown = sum(t["visible_s"] is not None for t in trials)
        lines.append(
            f"Visible output on {shown}/{TRIALS} replies within the {CAP}-token cap"
        )
    return "\n".join(lines)


def write(file, report):
    text = (
        json.dumps(validate(report), sort_keys=True, indent=2, allow_nan=False) + "\n"
    )
    path = Path(file)
    with open(path, "x", encoding="utf-8", opener=private) as f:
        f.write(text)


def private(file, flags):
    import os

    return os.open(file, flags, 0o600)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def read(file):
    source = Path(file)
    check(source.is_file() and not source.is_symlink())
    with source.open("rb") as f:
        data = f.read(16385)
    check(len(data) <= 16384)
    return validate(json.loads(data.decode("utf-8"), object_pairs_hook=unique))
