# SPDX-License-Identifier: Apache-2.0
"""Summarize explicitly shared, short Muse compatibility reports locally.

One anonymous run is the unit of observation. There is deliberately no device
identifier. Grouping cannot establish how many different Macs participated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import metrics as stats

MAX_BYTES = 16384
GROUP = ("chip", "ram_mib", "macos", "engine", "target", "draft", "width", "context")

def decode(data):
    stats.check(type(data) is bytes and len(data) <= MAX_BYTES)
    report = stats.validate(json.loads(data.decode("utf-8"), object_pairs_hook=stats.unique))
    # Restrict rendered keys and values (including version digits) to ASCII.
    stats.check(all(str(report[k]).isascii() for k in GROUP))
    return report


def read(path):
    """Read one regular file. Recheck after opening and never block on pipes."""
    source = Path(path)
    before = source.lstat()
    stats.check(stat.S_ISREG(before.st_mode) and before.st_size <= MAX_BYTES)
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        now = os.fstat(fd)
        stats.check(stat.S_ISREG(now.st_mode) and os.path.samestat(before, now))
        return decode(handle.read(MAX_BYTES + 1))


def fingerprint(report):
    # Fields ending in _s are numeric seconds and may be supplied as integers.
    def normalize(d):
        return {
            k: float(v) if k.endswith("_s") and v is not None else v
            for k, v in d.items()
        }

    obj = normalize(report) | {"trials": [normalize(t) for t in report["trials"]]}
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).digest()


def aggregate(key, runs):
    complete = [r for r in runs if r["result"] == "ok"]
    row = dict(zip(GROUP + ("battery_observed",), key, strict=True))
    row.update(
        reports=len(runs),
        completed=len(complete),
        status=dict(sorted(Counter(r["result"] for r in runs).items())),
        min_initial_headroom_mib=min(r["start"]["headroom_mib"] for r in runs),
        peak_all_reports={
            k: max(r["peak"][k] for r in runs)
            for k in (
                "rss_mib",
                "footprint_mib",
                "swap_growth_mib",
                "pressure",
                "thermal",
            )
        },
        successful_runs=None,
    )
    if not complete:
        return row

    def rate(field):
        values = [
            statistics.median(t["output"] / t[field] for t in r["trials"])
            for r in complete
        ]
        return round(statistics.median(values), 3)

    row["successful_runs"] = {
        "median_decode_tps": rate("decode_s"),
        "median_service_tps": rate("wall_s"),
        "median_load_s": round(statistics.median(r["load_s"] for r in complete), 3),
        "visible_trials": sum(
            t["visible_s"] is not None for r in complete for t in r["trials"]
        ),
        "trials": stats.TRIALS * len(complete),
    }
    return row


def summarize(paths):
    seen = set()
    groups = defaultdict(list)
    rejected = []
    duplicates = 0
    for index, file in enumerate(paths, 1):
        try:
            report = read(file)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RecursionError,
            OverflowError,
        ):
            rejected.append(index)
            continue
        digest = fingerprint(report)
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        key = tuple(report[n] for n in GROUP) + (
            report["peak"]["sampled_on_battery"] or not report["start"]["ac"],
        )
        groups[key].append(report)
    return {
        "source_schema": stats.SCHEMA,
        "unit": "compatibility reports, not unique devices",
        "token_cap": stats.CAP,
        "accepted": len(seen),
        "duplicates": duplicates,
        "rejected_positions": rejected,
        "profiles": [aggregate(k, groups[k]) for k in sorted(groups)],
    }


def display(summary):
    rows = [
        f"{summary['accepted']} distinct reports · {summary['duplicates']} repeats · {len(summary['rejected_positions'])} rejected",
        "Each report covers one attempt. A Mac can contribute multiple reports.",
    ]
    if summary["rejected_positions"]:
        rows.append(
            "Invalid input numbers (1-based)  "
            + ", ".join(map(str, summary["rejected_positions"]))
        )
    for p in summary["profiles"]:
        peak = p["peak_all_reports"]
        rows.extend(
            [
                "",
                f"{p['chip']} · {p['ram_mib'] / 1024:g} GiB · macOS {p['macos']} · llama.cpp {p['engine']} · {'battery observed' if p['battery_observed'] else 'AC'}",
                f"Mixed · draft {p['draft']} · width {p['width']} · {p['context']:,} context",
                f"{p['completed']}/{p['reports']} completed · "
                + " · ".join(f"{k} {v}" for k, v in p["status"].items()),
                f"All attempts · peak RSS {peak['rss_mib'] / 1024:.2f} GiB · footprint {peak['footprint_mib'] / 1024:.2f} GiB · system swap growth {peak['swap_growth_mib']} MiB",
            ]
        )
        m = p["successful_runs"]
        if m:
            rows.append(
                f"Completed · {m['median_decode_tps']:.2f} decode tok/s · {m['median_service_tps']:.2f} wall tok/s · {m['median_load_s']:.2f} s load · {m['visible_trials']}/{m['trials']} visible"
            )
    rows += [
        "",
        f"Short tests include reasoning. Rates use the median of each completed run's three trials, then the median across runs. Visibility is measured by {stats.CAP} tokens.",
    ]
    return "\n".join(rows)


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="./muse-mac reports", description=__doc__, allow_abbrev=False
    )
    cli.add_argument(
        "--json", action="store_true", help="Print aggregate JSON instead of text"
    )
    cli.add_argument("files", nargs="+", metavar="REPORT")
    args = cli.parse_args(argv)
    summary = summarize(args.files)
    print(
        json.dumps(summary, indent=2, sort_keys=True, allow_nan=False)
        if args.json
        else display(summary)
    )
    return 1 if summary["rejected_positions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
