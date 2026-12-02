import json
import sys
from pathlib import Path


def summarize(path: Path) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        return {"file": path.name, "turns": 0}

    return {
        "file": path.name,
        "mode": rows[0]["mode"],
        "turns": len(rows),
        "unique_maps": len({r["map_id"] for r in rows}),
        "max_xp": max(r["total_xp"] for r in rows),
        "max_badges": max(r["badges"] for r in rows),
        "stuck_turns_3plus": sum(1 for r in rows if r["no_delta_turns"] >= 3),
        "tier2_updates": sum(1 for r in rows if r["updated_game_mem"]),
        "tier3_updates": sum(1 for r in rows if r["updated_genre_mem"]),
        "total_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in rows),
        "avg_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 2),
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python compare_runs.py <run1.jsonl> [run2.jsonl ...]")
        sys.exit(1)

    summaries = [summarize(Path(p)) for p in sys.argv[1:]]
    keys = list(summaries[0].keys())
    col_w = 24

    header = f"{'Metric':<20}" + "".join(f"{s['mode'] + ' (' + str(s['turns']) + 't)':<{col_w}}" for s in summaries)
    print(header)
    print("-" * len(header))
    for k in keys:
        if k in ("file", "mode"):
            continue
        row = f"{k:<20}" + "".join(f"{str(s.get(k, '-')):<{col_w}}" for s in summaries)
        print(row)


if __name__ == "__main__":
    main()
