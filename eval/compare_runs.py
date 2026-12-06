"""Side-by-side benchmark comparison for RAM-assisted vs. Vision-Only runs.

Supports both Claude Code Pro CLI logs and Anthropic API logs, and expands
wildcards internally so Windows PowerShell (`logs\\*.jsonl`) works cleanly.
"""

from __future__ import annotations

import glob
import json
import sys
from pathlib import Path


def expand_paths(args: list[str]) -> list[Path]:
    paths: list[Path] = []
    for arg in args:
        matches = sorted(glob.glob(arg))
        if matches:
            paths.extend(Path(m) for m in matches)
        else:
            p = Path(arg)
            if p.exists():
                paths.append(p)
    return paths


def summarize(path: Path) -> dict:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        return {"file": path.name, "mode": "empty", "turns": 0}

    turns = len(rows)
    total_actions = sum(len(r.get("actions", [])) for r in rows)
    has_tokens = any(r.get("input_tokens") for r in rows)
    has_vision = any("vision_stagnant_turns" in r for r in rows)
    tier2_sizes = [r["tier2_lines"] for r in rows if r.get("tier2_lines") is not None]

    summary = {
        "file": path.name,
        "mode": rows[0].get("mode", "unknown"),
        "model": rows[0].get("model", "unknown"),
        "turns": turns,
        "unique_maps": len({r["map_id"] for r in rows}),
        "max_xp": max(r.get("total_xp", 0) for r in rows),
        "max_badges": max(r.get("badges", 0) for r in rows),
        "avg_actions_turn": round(total_actions / turns, 2),
        "early_stops": sum(1 for r in rows if r.get("stop_reason")),
        "ram_stuck_3plus": sum(1 for r in rows if r.get("no_delta_turns", 0) >= 3),
        "vis_stagnant_3plus": (
            sum(1 for r in rows if r.get("vision_stagnant_turns", 0) >= 3)
            if has_vision
            else "-"
        ),
        "vis_oscillations": (
            sum(1 for r in rows if r.get("vision_oscillating"))
            if has_vision
            else "-"
        ),
        "tier2_updates": sum(1 for r in rows if r.get("updated_game_mem")),
        "tier3_updates": sum(1 for r in rows if r.get("updated_genre_mem")),
        "max_tier2_lines": max(tier2_sizes) if tier2_sizes else "-",
    }

    if has_tokens:
        summary["total_tokens"] = sum(
            (r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in rows
        )
        latencies = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
        summary["avg_latency_s"] = (
            round(sum(latencies) / len(latencies), 2) if latencies else "-"
        )

    return summary


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m eval.compare_runs <run1.jsonl> [run2.jsonl ...]")
        print("Tip (Windows PowerShell): python -m eval.compare_runs logs\\*.jsonl")
        sys.exit(1)

    paths = expand_paths(sys.argv[1:])
    if not paths:
        print("No matching .jsonl log files found.", file=sys.stderr)
        sys.exit(1)

    summaries = [summarize(p) for p in paths]
    all_keys: list[str] = []
    for s in summaries:
        for k in s:
            if k not in all_keys and k not in ("file", "mode"):
                all_keys.append(k)

    col_w = 24
    print("Files:")
    for idx, s in enumerate(summaries, 1):
        print(f"  [{idx}] {s['file']} ({s['mode']}, {s['turns']} turns)")
    print()

    header = f"{'Metric':<20}" + "".join(
        f"[{i}] {s['mode']} ({s['turns']}t)".ljust(col_w)
        for i, s in enumerate(summaries, 1)
    )
    print(header)
    print("-" * len(header))
    for k in all_keys:
        row = f"{k:<20}" + "".join(f"{str(s.get(k, '-')):<{col_w}}" for s in summaries)
        print(row)


if __name__ == "__main__":
    main()
