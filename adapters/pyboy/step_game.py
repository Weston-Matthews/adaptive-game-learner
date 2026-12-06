"""Execute one turn via adapters.pyboy.live_server (if running) or headless PyBoy fallback.

Phase 2A + 2B upgrades:
  - Always logs ground-truth RAM telemetry + visual delta to logs/*.jsonl
  - In --vision-only mode, hides all RAM telemetry and prints pure-vision
    pixel-diff + stagnant/oscillation alerts instead
  - Pure-vision blackout/flash early-stop guard in --vision-only mode
  - Supports --new-run and --run-name <label> for clean A/B benchmarks
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image
from pyboy import PyBoy

from adapters.pyboy.ram_telemetry import read_pokemon_red_state
from harness.turn_logger import HarnessSession
from harness.vision_delta import is_uniform_transition_frame

ROM_PATH = "pokemon_red.gb"
STATE_PATH = "autosave.state"
FRAME_PATH = "frame.png"
SERVER_URL = "http://127.0.0.1:8765/step"

HOLD_FRAMES = 6
SETTLE_FRAMES = 45
MAX_ACTIONS = 20
VALID_BUTTONS = {"up", "down", "left", "right", "a", "b", "start", "select"}


def parse_actions(raw: str) -> tuple[list[str], int]:
    seq: list[str] = []
    for token in raw.split(","):
        token = token.strip().lower()
        if not token:
            continue
        match = re.match(r"^([a-z]+)(?:\s*x\s*(\d+))?$", token)
        if not match:
            continue
        btn, count_str = match.group(1), match.group(2)
        count = min(int(count_str), 200) if count_str else 1
        if btn in VALID_BUTTONS or btn == "wait":
            seq.extend([btn] * count)
    dropped = max(0, len(seq) - MAX_ACTIONS)
    return seq[:MAX_ACTIONS], dropped


def try_live_server(
    raw_actions: str,
    *,
    vision_only: bool,
    new_run: bool,
    run_name: str | None,
    model: str,
) -> dict | None:
    payload = {
        "actions": raw_actions,
        "vision_only": vision_only,
        "new_run": new_run,
        "run_name": run_name,
        "model": model,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=80) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return None


def run_headless(
    raw_actions: str,
    *,
    vision_only: bool,
    new_run: bool,
    run_name: str | None,
    model: str,
) -> dict:
    pyboy = PyBoy(ROM_PATH, window="null")
    pyboy.set_emulation_speed(0)

    fresh_boot = not Path(STATE_PATH).exists()
    if not fresh_boot:
        with open(STATE_PATH, "rb") as f:
            pyboy.load_state(f)
    else:
        pyboy.tick(180)

    actions, dropped = parse_actions(raw_actions)
    executed: list[str] = []
    stop_reason: str | None = None

    start_ram = None if vision_only else read_pokemon_red_state(pyboy)
    start_was_uniform = is_uniform_transition_frame(pyboy.screen.image)

    for idx, btn in enumerate(actions):
        if btn != "wait":
            pyboy.button(btn, delay=HOLD_FRAMES)

        hit_visual_transition = False
        if vision_only and len(actions) > 1 and not start_was_uniform:
            # Sample 3 checkpoints across the settle window to catch brief flashes
            for chunk in (15, 15, SETTLE_FRAMES - 30):
                pyboy.tick(chunk)
                if is_uniform_transition_frame(pyboy.screen.image):
                    hit_visual_transition = True
        else:
            pyboy.tick(SETTLE_FRAMES)

        executed.append(btn)

        if start_ram is not None:
            curr = read_pokemon_red_state(pyboy)
            if curr["mode"] != start_ram["mode"]:
                stop_reason = f"mode changed: {start_ram['mode']} -> {curr['mode']}"
                break
            if curr["map_id"] != start_ram["map_id"]:
                pyboy.tick(SETTLE_FRAMES)
                stop_reason = f"map changed: {start_ram['map_id']} -> {curr['map_id']}"
                break
        elif hit_visual_transition and idx < len(actions) - 1:
            for _ in range(2):
                pyboy.tick(SETTLE_FRAMES)
                if not is_uniform_transition_frame(pyboy.screen.image):
                    break
            stop_reason = "visual transition detected"
            break

    raw_img = pyboy.screen.image.convert("RGB")
    upscaled = raw_img.resize((raw_img.width * 3, raw_img.height * 3), Image.Resampling.NEAREST)
    tmp_path = f"{FRAME_PATH}.tmp"
    upscaled.save(tmp_path, format="PNG")
    os.replace(tmp_path, FRAME_PATH)

    with open(STATE_PATH, "wb") as f:
        pyboy.save_state(f)

    gt_state = read_pokemon_red_state(pyboy)
    pyboy.stop()

    session = HarnessSession()
    run_mode = "vision_only" if vision_only else "ram_assisted"
    meta = session.record_step(
        mode=run_mode,
        model=model,
        source="headless",
        actions=executed,
        ground_truth_state=gt_state,
        curr_frame_img=raw_img,
        stop_reason=stop_reason,
        new_run=new_run,
        run_name=run_name,
        fresh_boot=fresh_boot,
    )

    return {
        "turn": meta["turn"],
        "log_path": meta["log_path"],
        "actions": executed,
        "dropped_actions": dropped,
        "stop_reason": stop_reason,
        "frame": FRAME_PATH,
        "telemetry": None if vision_only else gt_state,
        "ram_no_delta_turns": None if vision_only else meta["ram_no_delta_turns"],
        "vision_delta": meta["vision_delta"],
        "vision_delta_line": meta["vision_delta_line"],
    }


def main():
    parser = argparse.ArgumentParser(description="Execute one turn in PyBoy and save frame.png")
    parser.add_argument("actions", nargs="?", default="wait", help='e.g. "UP x2, A"')
    parser.add_argument(
        "--vision-only",
        action="store_true",
        help="Hide RAM telemetry and show pure-vision pixel delta instead",
    )
    parser.add_argument(
        "--new-run",
        action="store_true",
        help="Start a fresh JSONL log file and reset stuck counters",
    )
    parser.add_argument(
        "--run-name",
        default=None,
        help="Optional label appended to the JSONL log filename (e.g. viridian_probe)",
    )
    parser.add_argument(
        "--model",
        default="claude-code-pro",
        help="Model tag recorded in JSONL logs (default: claude-code-pro)",
    )
    args = parser.parse_args()

    result = try_live_server(
        args.actions,
        vision_only=args.vision_only,
        new_run=args.new_run,
        run_name=args.run_name,
        model=args.model,
    )
    runner = "live"
    if result is None:
        result = run_headless(
            args.actions,
            vision_only=args.vision_only,
            new_run=args.new_run,
            run_name=args.run_name,
            model=args.model,
        )
        runner = "headless"

    note = f" (stopped early: {result['stop_reason']})" if result.get("stop_reason") else ""
    print(f"[{runner} | Turn {result['turn']}] Executed: {result['actions']}{note} | Saved: {result['frame']}")
    if dropped := result.get("dropped_actions"):
        print(f"[WARNING] Truncated {dropped} trailing input(s) (cap is MAX_ACTIONS={MAX_ACTIONS}).")

    if args.vision_only:
        print(result["vision_delta_line"])
    elif s := result.get("telemetry"):
        no_delta = result.get("ram_no_delta_turns", 0)
        stuck_tag = " -- NO STATE DELTA" if no_delta >= 3 else ""
        print(
            f"Telemetry -> Mode: {s['mode']} | Map: {s['map_id']} | "
            f"Pos: ({s['x']}, {s['y']}) | Badges: {s['badges']} | "
            f"Money: ${s['money']} | Total XP: {s['total_xp']} | "
            f"No-Delta: {no_delta}{stuck_tag}"
        )


if __name__ == "__main__":
    main()
