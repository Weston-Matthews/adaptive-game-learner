"""Persistent 60 FPS PyBoy SDL2 server with Phase 2A logging & Phase 2B vision delta."""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from PIL import Image
from pyboy import PyBoy

from adapters.pyboy.ram_telemetry import read_pokemon_red_state
from harness.turn_logger import HarnessSession
from harness.vision_delta import is_uniform_transition_frame

ROM_PATH = "pokemon_red.gb"
STATE_PATH = "autosave.state"
FRAME_PATH = "frame.png"
HOST = "127.0.0.1"
PORT = 8765

HOLD_FRAMES = 6
SETTLE_FRAMES = 45
MAX_ACTIONS = 20
VALID_BUTTONS = {"up", "down", "left", "right", "a", "b", "start", "select"}

cmd_queue: queue.Queue = queue.Queue()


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


def save_frame_atomic(pyboy: PyBoy) -> Image.Image:
    raw_img = pyboy.screen.image.convert("RGB")
    upscaled = raw_img.resize((raw_img.width * 3, raw_img.height * 3), Image.Resampling.NEAREST)
    tmp_path = f"{FRAME_PATH}.tmp"
    upscaled.save(tmp_path, format="PNG")
    os.replace(tmp_path, FRAME_PATH)
    return raw_img


def tick_live(pyboy: PyBoy, frames: int) -> bool:
    for _ in range(frames):
        if not pyboy.tick():
            return False
    return True


class StepHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/step":
            self.send_error(404)
            return

        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        reply_queue: queue.Queue = queue.Queue()
        cmd_queue.put((payload, reply_queue))

        result = reply_queue.get(timeout=75)
        body = json.dumps(result).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description="Live 60 FPS PyBoy server for Claude Code")
    parser.add_argument("--speed", type=int, default=1, help="Emulation speed multiplier (1 = 60 FPS)")
    args = parser.parse_args()

    server = HTTPServer((HOST, PORT), StepHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Live PyBoy server listening on http://{HOST}:{PORT} (close window or Ctrl+C to quit)")

    pyboy = PyBoy(ROM_PATH, window="SDL2")
    pyboy.set_emulation_speed(args.speed)
    session = HarnessSession()

    fresh_boot = not Path(STATE_PATH).exists()
    if not fresh_boot:
        with open(STATE_PATH, "rb") as f:
            pyboy.load_state(f)
        print(f"Resumed from {STATE_PATH}")
    else:
        tick_live(pyboy, 180)

    save_frame_atomic(pyboy)

    try:
        while pyboy.tick():
            try:
                payload, reply_queue = cmd_queue.get_nowait()
            except queue.Empty:
                continue

            raw_actions = payload.get("actions", "wait")
            vision_only = bool(payload.get("vision_only", False))
            new_run = bool(payload.get("new_run", False))
            run_name = payload.get("run_name")
            model_name = payload.get("model", "claude-code-pro")

            actions, dropped = parse_actions(raw_actions)
            executed: list[str] = []
            stop_reason: str | None = None

            start_ram = None if vision_only else read_pokemon_red_state(pyboy)
            start_was_uniform = is_uniform_transition_frame(pyboy.screen.image)
            running = True

            for idx, btn in enumerate(actions):
                if btn != "wait":
                    pyboy.button(btn, delay=HOLD_FRAMES)

                hit_visual_transition = False
                for step_tick in range(SETTLE_FRAMES):
                    if not pyboy.tick():
                        running = False
                        break
                    # Pure-vision early-stop for --vision-only multi-step macros
                    if (
                        vision_only
                        and len(actions) > 1
                        and not start_was_uniform
                        and step_tick in (14, 29, SETTLE_FRAMES - 1)
                        and is_uniform_transition_frame(pyboy.screen.image)
                    ):
                        hit_visual_transition = True

                executed.append(btn)
                if not running:
                    break

                if start_ram is not None:
                    curr = read_pokemon_red_state(pyboy)
                    if curr["mode"] != start_ram["mode"]:
                        stop_reason = f"mode changed: {start_ram['mode']} -> {curr['mode']}"
                        break
                    if curr["map_id"] != start_ram["map_id"]:
                        running = tick_live(pyboy, SETTLE_FRAMES)
                        stop_reason = f"map changed: {start_ram['map_id']} -> {curr['map_id']}"
                        break
                elif hit_visual_transition and idx < len(actions) - 1:
                    # Wait up to 2 extra settle windows so door fade / battle flash clears
                    for _ in range(2):
                        running = tick_live(pyboy, SETTLE_FRAMES)
                        if not running or not is_uniform_transition_frame(pyboy.screen.image):
                            break
                    stop_reason = "visual transition detected"
                    break

            raw_frame = save_frame_atomic(pyboy)
            with open(STATE_PATH, "wb") as f:
                pyboy.save_state(f)

            # Ground-truth RAM state is ALWAYS read for JSONL logging,
            # but NEVER returned to the caller when vision_only=True.
            gt_state = read_pokemon_red_state(pyboy)
            run_mode = "vision_only" if vision_only else "ram_assisted"
            meta = session.record_step(
                mode=run_mode,
                model=model_name,
                source="live_server",
                actions=executed,
                ground_truth_state=gt_state,
                curr_frame_img=raw_frame,
                stop_reason=stop_reason,
                new_run=new_run,
                run_name=run_name,
                fresh_boot=fresh_boot,
            )
            fresh_boot = False

            note = f" (stopped: {stop_reason})" if stop_reason else ""
            trunc = f" (truncated {dropped})" if dropped else ""
            print(f"[Turn {meta['turn']} | {run_mode}] Executed: {executed}{note}{trunc}")

            reply_queue.put(
                {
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
            )

            if not running:
                break
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        pyboy.stop()
        print("Server stopped and state saved.")


if __name__ == "__main__":
    main()
