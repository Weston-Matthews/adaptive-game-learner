#!/usr/bin/env python3
"""
Phase 2D Auto-Critic for Adaptive Game Learner.
Audits memory/working_memory.md, memory/game_*.md, memory/genre_*.md,
memory/world_map.json, and optional logs/*.jsonl against the 12-point rubric.
Zero external dependencies (Python stdlib only).
"""

import argparse
import glob
import json
import re
import sys
from pathlib import Path

VALID_NODE_KINDS = {"town", "route", "interior", "dungeon", "overworld"}

# Explicit self-admitted or unverified pretraining prior patterns
PRIOR_LEAK_PATTERNS = [
    r"\bprior\s*:",
    r"\bfrom my own knowledge\b",
    r"\bnot read anywhere\b",
    r"\bfrom memory\b",
    r"\bpre-?training\b",
    r"\boutside knowledge\b",
    r"\bwalkthrough\b",
    r"\bfrom prior knowledge\b",
    r"\bif i recall\b",
    r"\bunverified\b",
]

# Pokemon Red entities/concepts that should only appear in Tier 2 if encountered/logged
POKEMON_RED_SENSITIVE_TERMS = {
    "brock", "misty", "lt. surge", "erika", "koga", "sabrina", "blaine", "giovanni",
    "onix", "geodude", "starmie", "staryu", "raichu", "clefable", "zubat",
    "mt. moon", "cerulean", "vermilion", "celadon", "fuchsia", "saffron", "cinnabar",
    "bide", "hm01", "hm02", "hm03", "hm04", "hm05", "ss anne", "silph",
    "type chart", "4x weak", "immune to poison", "can't be poisoned",
}

# Balatro entities/concepts that should only appear in Tier 2 if encountered/logged
BALATRO_SENSITIVE_TERMS = {
    "ramen", "8-ball", "8 ball", "antimatter", "crystal ball",
    "blueprint", "brainstorm", "perkeo", "triboulet", "canio", "yorick", "chicot",
    "gros michel", "cavendish", "baron", "mime", "photograph", "hanging chad",
    "spectral", "polychrome", "holographic", "foil", "negative",
}

# Game-specific nouns that shouldn't appear outside provenance parens in Tier 3
TIER3_GAME_LEAK_TERMS = {
    "pokemon", "pokémon", "poké", "bulbasaur", "charmander", "squirtle",
    "weedle", "caterpie", "pidgey", "rattata", "pikachu", "onix", "geodude",
    "pallet", "viridian", "pewter", "cerulean", "brock", "misty", "oak",
    "tackle", "growl", "leech seed", "poison sting", "string shot",
    "balatro", "joker", "jokers", "tarot", "tarots", "ante", "blinds", "voucher",
}

# Harness-internal jargon that shouldn't pollute pure game-genre heuristics in Tier 3
TIER3_HARNESS_TERMS = {
    "vision harness", "pixel-delta", "vision_delta", "step_game",
    "live_server", "jsonl", "ram telemetry", "pyboy", "autosave.state",
}

# Obsolete intro/title one-offs that should be pruned once past early game (turn > 60)
OBSOLETE_INTRO_TERMS = {"game freak", "shooting star", "title screen", "new game menu"}


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def find_single_file(memory_dir: Path, pattern: str) -> Path | None:
    matches = sorted(
        p for p in memory_dir.glob(pattern)
        if "backup" not in p.name.lower() and "slim" not in p.name.lower()
    )
    return matches[0] if matches else None


def find_latest_log(logs_dir: Path) -> Path | None:
    if not logs_dir.exists():
        return None
    logs = sorted(logs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return logs[0] if logs else None


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def audit_working_memory(wm_text: str) -> dict:
    findings = []
    lines = [l for l in wm_text.splitlines() if l.strip()]
    line_count = len(lines)

    turn_match = re.search(r"\*\*Turn:\*\*\s*(\d+)", wm_text)
    turn_num = int(turn_match.group(1)) if turn_match else None

    if not wm_text.strip():
        return {"turn": None, "line_count": 0, "hygiene_penalty": 2, "goal_score": 0, "findings": [("FAIL", "working_memory.md is missing or empty.")]}

    hygiene_penalty = 0
    if line_count > 25:
        hygiene_penalty = 2
        findings.append(("FAIL", f"working_memory.md bloated ({line_count} non-empty lines; target <=20)."))
    elif line_count > 20:
        hygiene_penalty = 1
        findings.append(("WARN", f"working_memory.md slightly long ({line_count} non-empty lines; target <=20)."))

    required_fields = ["Turn:", "Location / Mode:", "Goal Stack", "Active Hypothesis:", "Stuck Monitor:"]
    missing = [f for f in required_fields if f not in wm_text]
    if missing:
        hygiene_penalty = max(hygiene_penalty, 1)
        findings.append(("WARN", f"working_memory.md missing field(s): {', '.join(missing)}."))

    # Goal Stack evaluation
    has_main = "[Main]" in wm_text
    has_active = "[Active]" in wm_text
    has_exit = bool(re.search(r"exit(\s+condition)?\s*:", wm_text, re.IGNORECASE))
    goal_score = 2
    if not (has_main and has_active):
        goal_score = 0 if not has_active else 1
        findings.append(("FAIL" if goal_score == 0 else "WARN", "Goal Stack missing [Main] or [Active] levels."))
    elif not has_exit:
        goal_score = 1
        findings.append(("WARN", "Active goal lacks an explicit Exit condition."))

    # Grinding check
    grinding = bool(re.search(r"grind(ing)?", wm_text, re.IGNORECASE))
    has_numeric_grind = bool(re.search(r"(xp|level|lvl|hp|gold|\$)\s*[:=]?\s*\d+\s*->\s*\d+", wm_text, re.IGNORECASE))
    if grinding and not has_numeric_grind:
        findings.append(("WARN", "Grinding mentioned in working_memory.md without numeric delta (e.g., XP: 120 -> 145)."))

    return {
        "turn": turn_num,
        "line_count": line_count,
        "hygiene_penalty": hygiene_penalty,
        "goal_score": goal_score,
        "grinding_verified": grinding and has_numeric_grind,
        "findings": findings,
    }


def audit_tier2(t2_text: str, turn_num: int | None, has_world_map: bool, map_text_lower: str, game_profile: str) -> dict:
    findings = []
    if not t2_text.strip():
        return {"line_count": 0, "hygiene_penalty": 2, "evidence_score": 0, "graveyard_score": 0, "findings": [("FAIL", "Tier 2 game_*.md is missing or empty.")]}

    lines = [l for l in t2_text.splitlines() if l.strip()]
    line_count = len(lines)
    hygiene_penalty = 0

    if line_count > 120:
        hygiene_penalty = 2
        findings.append(("FAIL", f"Tier 2 exceeds 120-line ceiling ({line_count} lines). Run Distill & Prune."))
    elif line_count > 80:
        hygiene_penalty = 1
        findings.append(("WARN", f"Tier 2 approaching ceiling ({line_count} lines; consider Distill & Prune)."))

    # Check diary bloat (round-by-round logs or excessive turn stamps)
    round_logs = re.findall(r"\bround\s+\d+\s*:", t2_text, re.IGNORECASE)
    if round_logs:
        hygiene_penalty = max(hygiene_penalty, 1)
        findings.append(("WARN", f"Found {len(round_logs)} round-by-round combat log entry(ies) in Tier 2."))

    if has_world_map and "## Topological Map" in t2_text:
        findings.append(("WARN", "Tier 2 still contains a Topological Map section even though world_map.json is active."))

    # Evidence discipline: explicit prior leaks
    evidence_score = 2
    prior_hits = []
    for idx, raw_line in enumerate(t2_text.splitlines(), 1):
        for pat in PRIOR_LEAK_PATTERNS:
            if re.search(pat, raw_line, re.IGNORECASE):
                prior_hits.append((idx, raw_line.strip()))
                break

    if prior_hits:
        evidence_score = 1 if len(prior_hits) == 1 else 0
        for idx, snippet in prior_hits:
            findings.append(("FAIL", f"Tier 2 prior-knowledge leak on line {idx}: \"{snippet[:100]}\""))

    # Sensitive game-specific terms not backed by world_map.json
    if game_profile == "pokemon_red":
        t2_lower = t2_text.lower()
        for term in sorted(POKEMON_RED_SENSITIVE_TERMS):
            if re.search(rf"\b{re.escape(term)}\b", t2_lower):
                if term not in map_text_lower:
                    findings.append(("WARN", f"Review Tier 2 mention of '{term}' (verify it was observed on screen, not recalled)."))
                    if term in {"immune to poison", "can't be poisoned", "type chart", "4x weak"}:
                        evidence_score = min(evidence_score, 1)
    
    if game_profile == "balatro":
        t2_lower = t2_text.lower()
        for term in sorted(BALATRO_SENSITIVE_TERMS):
            if re.search(rf"\b{re.escape(term)}\b", t2_lower):
                findings.append(("WARN", f"Review Tier 2 mention of '{term}' (verify name/effect was read on screen, not recalled)."))

    # Disproven Graveyard audit
    graveyard_score = 2
    gy_match = re.search(r"\*\*Disproven Graveyard:\*\*(.*?)(?:\n-\s+\*\*|\Z)", t2_text, re.DOTALL)
    if not gy_match:
        graveyard_score = 0
        findings.append(("FAIL", "Missing 'Disproven Graveyard' section in Tier 2."))
    else:
        gy_lines = [l.strip() for l in gy_match.group(1).splitlines() if l.strip().startswith("-")]
        if not gy_lines:
            graveyard_score = 1
            findings.append(("WARN", "Disproven Graveyard is empty."))
        elif turn_num and turn_num > 60:
            for l in gy_lines:
                if any(term in l.lower() for term in OBSOLETE_INTRO_TERMS):
                    graveyard_score = min(graveyard_score, 1)
                    findings.append(("WARN", f"Prune obsolete intro entry from Disproven Graveyard: \"{l[:80]}\""))

    return {
        "line_count": line_count,
        "hygiene_penalty": hygiene_penalty,
        "evidence_score": evidence_score,
        "graveyard_score": graveyard_score,
        "findings": findings,
    }


def audit_tier3(t3_text: str) -> dict:
    findings = []
    if not t3_text.strip():
        return {"bullet_count": 0, "hygiene_penalty": 1, "findings": [("WARN", "Tier 3 genre_*.md is missing or empty.")]}

    bullets = [l.strip() for l in t3_text.splitlines() if l.strip().startswith("-")]
    bullet_count = len(bullets)
    hygiene_penalty = 0

    if bullet_count > 30:
        findings.append(("WARN", f"Tier 3 has {bullet_count} heuristics (>30); consider consolidating overlapping entries."))

    for idx, raw_line in enumerate(t3_text.splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped.startswith("-"):
            continue
        # Remove parenthetical provenance tags like (Confirmed: Pokemon Red, Viridian Forest)
        core_rule = re.sub(r"\([^)]*\)", "", stripped).lower()
        for term in sorted(TIER3_GAME_LEAK_TERMS):
            if re.search(rf"\b{re.escape(term)}\b", core_rule):
                hygiene_penalty = max(hygiene_penalty, 1)
                findings.append(("WARN", f"Tier 3 line {idx} leaks game-specific term '{term}' outside provenance tag."))
                break
        for hterm in sorted(TIER3_HARNESS_TERMS):
            if hterm in stripped.lower():
                findings.append(("WARN", f"Tier 3 line {idx} contains harness-internal term '{hterm}' (keep Tier 3 pure game genre knowledge)."))
                break

    return {"bullet_count": bullet_count, "hygiene_penalty": hygiene_penalty, "findings": findings}


def audit_world_map(map_path: Path, wm_turn: int | None) -> dict:
    findings = []
    if not map_path.exists():
        return {"exists": False, "map_score": 1, "text_lower": "", "findings": [("WARN", "memory/world_map.json not found (Phase 2C graph not active).")]}

    raw = map_path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return {"exists": True, "map_score": 0, "text_lower": "", "findings": [("FAIL", f"world_map.json invalid JSON: {e}")]}

    nodes = data.get("nodes", {})
    map_score = 2

    if not nodes:
        return {"exists": True, "map_score": 0, "text_lower": raw.lower(), "findings": [("FAIL", "world_map.json has 0 nodes.")]}

    last_upd = data.get("last_updated_turn")
    if wm_turn is not None and isinstance(last_upd, int) and (wm_turn - last_upd) > 20:
        findings.append(("WARN", f"world_map.json last_updated_turn ({last_upd}) lags working_memory.md turn ({wm_turn})."))

    broken_edges = []
    missing_pos = []
    bad_kinds = []

    for nid, node in nodes.items():
        if node.get("region_pos") is None:
            missing_pos.append(nid)
        kind = node.get("kind")
        if kind not in VALID_NODE_KINDS:
            bad_kinds.append((nid, kind))
        for edge in node.get("edges", []):
            target = edge.get("to")
            if target not in nodes:
                broken_edges.append((nid, target))

    if broken_edges:
        map_score = 1
        for src, dst in broken_edges:
            findings.append(("FAIL", f"Broken edge in world_map.json: {src} -> {dst} (target node missing)."))
    if missing_pos:
        findings.append(("WARN", f"{len(missing_pos)} node(s) have region_pos=null (A* falls back to Dijkstra): {', '.join(missing_pos)}."))
    if bad_kinds:
        desc = ", ".join(f"{nid}={k!r}" for nid, k in bad_kinds)
        findings.append(("WARN", f"Non-standard node kind(s) in world_map.json (expected {sorted(VALID_NODE_KINDS)}): {desc}."))

    return {
        "exists": True,
        "node_count": len(nodes),
        "edge_count": sum(len(n.get("edges", [])) for n in nodes.values()),
        "map_score": map_score,
        "text_lower": raw.lower(),
        "findings": findings,
    }


def audit_log(
    log_path: Path | None,
    wm_turn: int | None,
    grinding_verified: bool,
    genre: str = "rpg",
) -> dict:
    findings = []
    if not log_path or not log_path.exists():
        return {
            "stuck_score": 2 if grinding_verified else 1,
            "mode": "Vision",
            "turns_label": f"?-{wm_turn or '?'}",
            "findings": [("INFO", "No JSONL log provided/found; Stuck vs. Grind score is provisional (verify manually).")],
        }

    rows = load_jsonl(log_path)
    if not rows:
        return {
            "stuck_score": 1,
            "mode": "Unknown",
            "turns_label": "?",
            "findings": [("WARN", f"Log file {log_path.name} is empty.")],
        }

    mode = rows[-1].get("mode", "unknown")
    vis_stag_3 = sum(1 for r in rows if (r.get("vis_stagnant_turns") or 0) >= 3)
    vis_osc = sum(1 for r in rows if r.get("vis_oscillation"))
    early_stops = sum(1 for r in rows if r.get("stop_reason"))

    start_t = rows[0].get("turn", 1)
    end_t = rows[-1].get("turn", len(rows))

    if genre in ("puzzle", "adventure", "card"):
        # Hub-and-spoke puzzle/adventure games naturally revisit rooms;
        # judge stuckness by sustained stagnation rather than room revisits.
        if vis_stag_3 > 5:
            stuck_score = 0
            findings.append(("WARN", f"High stagnation in {log_path.name}: vis_stagnant_3+={vis_stag_3}."))
        elif vis_stag_3 > 2:
            stuck_score = 1
            findings.append(("WARN", f"Moderate stagnation in {log_path.name}: vis_stagnant_3+={vis_stag_3}."))
        else:
            stuck_score = 2
            findings.append(("INFO", f"Log {log_path.name} ({len(rows)}t, {mode}): vis_stagnant_3+={vis_stag_3}, room_revisits={vis_osc}."))
    else:
        # RPG / Card mode: ignore battle turns when counting overworld stuck/oscillation loops
        overworld_rows = [r for r in rows if "battle" not in str(r.get("game_mode", "")).lower()]
        ow_osc = sum(1 for r in overworld_rows if r.get("vis_oscillation"))
        ram_stuck_5 = sum(1 for r in overworld_rows if (r.get("no_delta_turns") or 0) >= 5)

        stuck_score = 2 if grinding_verified else 1
        if ram_stuck_5 > 3 or ow_osc > 2:
            stuck_score = 0 if (ram_stuck_5 > 6 or ow_osc > 5) else 1
            findings.append(("WARN", f"Log {log_path.name}: ram_stuck_5+={ram_stuck_5}, vis_stagnant_3+={vis_stag_3}, vis_oscillations={ow_osc}."))
        else:
            findings.append(("INFO", f"Log {log_path.name} ({len(rows)}t, {mode}): early_stops={early_stops}, vis_stagnant_3+={vis_stag_3}, vis_osc={ow_osc}."))

        if not grinding_verified:
            findings.append(("INFO", "Stuck/Grind capped at 1/2 provisionally until an explicit numeric grind loop is observed."))

    return {
        "stuck_score": stuck_score,
        "mode": "Vision" if "vision" in str(mode).lower() else "RAM",
        "turns_label": f"{start_t}-{end_t}",
        "findings": findings,
    }


def main():
    parser = argparse.ArgumentParser(description="Phase 2D Automated Rubric & Prior-Leak Critic")
    parser.add_argument("--memory-dir", default="memory", help="Path to memory/ directory")
    parser.add_argument("--log", default=None, help="Optional JSONL telemetry log (defaults to newest in logs/)")
    parser.add_argument("--game", default="pokemon_red", help="Game profile for spoiler/prior scanning")
    parser.add_argument("--genre", default="rpg", choices=["rpg", "puzzle", "adventure", "card"], help="Genre scoring rules")
    parser.add_argument("--batch-num", default="?", help="Batch number for scorecard row")
    parser.add_argument("--append-scorecard", default=None, help="Optional path to batch_scores.md to append row")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if any FAIL finding occurs")
    args = parser.parse_args()

    mem_dir = Path(args.memory_dir)
    wm_path = mem_dir / "working_memory.md"
    t2_path = find_single_file(mem_dir, "game_*.md")
    t3_path = find_single_file(mem_dir, "genre_*.md")
    map_path = mem_dir / "world_map.json"
    log_path = Path(args.log) if args.log else find_latest_log(Path("logs"))

    wm_res = audit_working_memory(read_text(wm_path))
    map_res = audit_world_map(map_path, wm_res["turn"])
    if args.genre == "card" and not map_res["exists"]:
        map_res["map_score"] = 2
        map_res["findings"] = [("INFO", "Spatial world_map.json not applicable for card games.")]
    t2_res = audit_tier2(
        read_text(t2_path) if t2_path else "",
        wm_res["turn"],
        map_res["exists"],
        map_res["text_lower"],
        args.game,
    )
    t3_res = audit_tier3(read_text(t3_path) if t3_path else "")
    log_res = audit_log(log_path, wm_res["turn"], wm_res.get("grinding_verified", False), args.genre)

    hygiene_score = max(0, 2 - max(wm_res["hygiene_penalty"], t2_res["hygiene_penalty"], t3_res["hygiene_penalty"]))
    evidence_score = t2_res["evidence_score"]
    goal_score = wm_res["goal_score"]
    map_score = map_res["map_score"]
    graveyard_score = t2_res["graveyard_score"]
    stuck_score = log_res["stuck_score"]
    total = hygiene_score + evidence_score + goal_score + map_score + graveyard_score + stuck_score

    all_findings = (
        wm_res["findings"]
        + t2_res["findings"]
        + t3_res["findings"]
        + map_res["findings"]
        + log_res["findings"]
    )

    print("=" * 68)
    print(f"PHASE 2D AUTO-CRITIC REPORT  |  Turn: {wm_res['turn'] or '?'}  |  Score: {total} / 12")
    print("=" * 68)
    print(f"  1. Tier Hygiene       : {hygiene_score}/2  (T1={wm_res['line_count']}L, T2={t2_res['line_count']}L, T3={t3_res['bullet_count']} bullets)")
    print(f"  2. Evidence Discipline: {evidence_score}/2")
    print(f"  3. LIFO Goal Stack    : {goal_score}/2")
    print(f"  4. Topological Map    : {map_score}/2  (nodes={map_res.get('node_count', 0)}, edges={map_res.get('edge_count', 0)})")
    print(f"  5. Disproven Graveyard: {graveyard_score}/2")
    print(f"  6. Stuck vs. Grind    : {stuck_score}/2")
    print("-" * 68)

    if not all_findings:
        print("  [PASS] Zero issues detected.")
    else:
        for sev, msg in all_findings:
            print(f"  [{sev:<4}] {msg}")

    fail_count = sum(1 for sev, _ in all_findings if sev == "FAIL")
    warn_count = sum(1 for sev, _ in all_findings if sev == "WARN")
    notes = f"{fail_count} fail, {warn_count} warn (auto_critic)"
    row = (
        f"| {args.batch_num} | {log_res['turns_label']} | {log_res['mode']} | "
        f"{hygiene_score}/2 | {evidence_score}/2 | {goal_score}/2 | "
        f"{map_score}/2 | {graveyard_score}/2 | {stuck_score}/2 | "
        f"{total}/12 | {notes} |"
    )

    print("-" * 68)
    print("Scorecard row (batch_scores.md):")
    print(row)

    if args.append_scorecard:
        sc_path = Path(args.append_scorecard)
        if not sc_path.exists():
            sc_path.write_text(
                "| Batch | Turns | Mode | Hygiene | Evidence | Goal Stack | Map | Graveyard | Stuck/Grind | Total (/12) | Notes |\n"
                "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |\n",
                encoding="utf-8",
            )
        existing = sc_path.read_text(encoding="utf-8")
        prefix = "\n" if existing and not existing.endswith("\n") else ""
        with sc_path.open("a", encoding="utf-8") as f:
            f.write(prefix + row + "\n")
        print(f"Appended row to {sc_path}")

    if args.strict and fail_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()