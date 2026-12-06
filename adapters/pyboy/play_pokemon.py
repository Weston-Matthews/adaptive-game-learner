import argparse
import base64
import io
import os
import re
import time
from pathlib import Path

import anthropic
from PIL import Image
from pyboy import PyBoy

from adapters.pyboy.ram_telemetry import DeltaTracker, read_pokemon_red_state
from harness.turn_logger import TurnLogger

# --- Configuration ---
ROM_PATH = "pokemon_red.gb"
SKILL_PATH = "SKILL.md"
STATE_PATH = "autosave.state"
MEMORY_DIR = Path("memory")

WORKING_FILE = MEMORY_DIR / "working_memory.md"
GAME_FILE = MEMORY_DIR / "game_pokemon_red.md"
GENRE_FILE = MEMORY_DIR / "genre_rpg.md"

MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-6")
HOLD_FRAMES = 6
SETTLE_FRAMES = 45
MAX_ACTIONS_PER_TURN = 8

VALID_BUTTONS = {"up", "down", "left", "right", "a", "b", "start", "select"}

HARNESS_CONTRACT = """
## Harness Output Contract (Machine-Parsed)

At the end of every response, you MUST include an `<actions>` block containing a comma-separated list of Game Boy inputs.
- Valid buttons: UP, DOWN, LEFT, RIGHT, A, B, START, SELECT, WAIT
- Optional repeat syntax: `RIGHT x3, A` (max 8 total button presses per turn).
- Use `WAIT` if you only need animations or dialogue to advance.

Wrap your updated memory tiers in these exact tags:
- Always emit `<working_memory>...</working_memory>` every turn.
- Emit `<game_memory>...</game_memory>` ONLY when Tier 2 changes (send the FULL updated Tier 2 file).
- Emit `<genre_memory>...</genre_memory>` ONLY when Tier 3 changes (send the FULL updated Tier 3 file).

Example:
<actions>UP x2, A</actions>
<working_memory>
...updated Tier 1 markdown...
</working_memory>
"""


def init_memory_files():
    MEMORY_DIR.mkdir(exist_ok=True)
    defaults = {
        WORKING_FILE: "### Working Memory\n- **Turn:** 0\n- **Location / Mode:** Unknown\n",
        GAME_FILE: "### Specific Game Knowledge: Pokemon Red\n- (No confirmed entries yet)\n",
        GENRE_FILE: "### Genre Knowledge: Turn-Based RPG\n- (No general entries yet)\n",
    }
    for path, content in defaults.items():
        if not path.exists():
            path.write_text(content, encoding="utf-8")


def capture_frame_b64(pyboy: PyBoy) -> str:
    img = pyboy.screen.image.convert("RGB")
    upscaled = img.resize((img.width * 3, img.height * 3), Image.NEAREST)
    buf = io.BytesIO()
    upscaled.save(buf, format="PNG")
    return base64.standard_b64encode(buf.getvalue()).decode("utf-8")


def extract_tag(text: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else None


def parse_actions(raw_actions: str) -> list[str]:
    sequence = []
    for token in raw_actions.split(","):
        token = token.strip().lower()
        if not token:
            continue
        match = re.match(r"^([a-z]+)(?:\s*x\s*(\d+))?$", token)
        if not match:
            continue
        btn, count_str = match.group(1), match.group(2)
        count = min(int(count_str), MAX_ACTIONS_PER_TURN) if count_str else 1
        if btn in VALID_BUTTONS or btn == "wait":
            sequence.extend([btn] * count)
    return sequence[:MAX_ACTIONS_PER_TURN]


def execute_actions(pyboy: PyBoy, actions: list[str]):
    for btn in actions:
        if btn == "wait":
            pyboy.tick(SETTLE_FRAMES)
        else:
            pyboy.button(btn, delay=HOLD_FRAMES)
            pyboy.tick(SETTLE_FRAMES)


def main():
    parser = argparse.ArgumentParser(description="Run Adaptive Game Learner on Pokemon Red")
    parser.add_argument("--vision-only", action="store_true", help="Hide RAM telemetry from the model")
    parser.add_argument("--headless", action="store_true", help="Run PyBoy without an SDL2 window")
    parser.add_argument("--max-turns", type=int, default=100, help="Maximum turns to execute")
    args = parser.parse_args()

    init_memory_files()
    skill_text = Path(SKILL_PATH).read_text(encoding="utf-8")
    system_prompt = f"{skill_text}\n\n{HARNESS_CONTRACT}"

    client = anthropic.Anthropic()
    window_mode = "null" if args.headless else "SDL2"
    pyboy = PyBoy(ROM_PATH, window=window_mode)
    pyboy.set_emulation_speed(0 if args.headless else 1)

    run_mode = "vision_only" if args.vision_only else "ram_assisted"
    eval_tracker = DeltaTracker()
    logger = TurnLogger(mode=run_mode, model=MODEL)
    print(f"Starting run ({run_mode}) | Window: {window_mode} | Log: {logger.path}")

    if Path(STATE_PATH).exists():
        with open(STATE_PATH, "rb") as f:
            pyboy.load_state(f)
        print(f"Resumed from {STATE_PATH}")
    else:
        pyboy.tick(180)

    try:
        for turn in range(1, args.max_turns + 1):
            state = read_pokemon_red_state(pyboy)
            telemetry_text = eval_tracker.format_telemetry(state)
            telemetry_block = "" if args.vision_only else f"{telemetry_text}\n"

            frame_b64 = capture_frame_b64(pyboy)
            user_text = (
                f"Turn {turn}. Inspect the attached screenshot and your current memory files, "
                f"then follow the Turn Loop.\n\n"
                f"{telemetry_block}"
                f"--- TIER 1: WORKING MEMORY ---\n{WORKING_FILE.read_text(encoding='utf-8')}\n\n"
                f"--- TIER 2: SPECIFIC GAME KNOWLEDGE ---\n{GAME_FILE.read_text(encoding='utf-8')}\n\n"
                f"--- TIER 3: GENRE KNOWLEDGE ---\n{GENRE_FILE.read_text(encoding='utf-8')}"
            )

            t0 = time.perf_counter()
            response = client.messages.create(
                model=MODEL,
                max_tokens=1500,
                system=system_prompt,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "image/png",
                                    "media_type": "image/png",
                                    "data": frame_b64,
                                },
                            },
                            {"type": "text", "text": user_text},
                        ],
                    }
                ],
            )
            latency_s = time.perf_counter() - t0

            reply = response.content[0].text
            print(f"\n================ TURN {turn} ================\n{reply}")

            wm = extract_tag(reply, "working_memory")
            gm = extract_tag(reply, "game_memory")
            gen = extract_tag(reply, "genre_memory")

            if wm:
                WORKING_FILE.write_text(wm + "\n", encoding="utf-8")
            if gm:
                GAME_FILE.write_text(gm + "\n", encoding="utf-8")
                print("[Updated Tier 2: Specific Game Knowledge]")
            if gen:
                GENRE_FILE.write_text(gen + "\n", encoding="utf-8")
                print("[Updated Tier 3: Genre Knowledge]")

            raw_actions = extract_tag(reply, "actions") or "wait"
            actions = parse_actions(raw_actions)
            print(f"[Executing]: {actions}")
            execute_actions(pyboy, actions)

            logger.log_turn(
                turn=turn,
                actions=actions,
                ground_truth_state=state,
                no_delta_turns=eval_tracker.no_delta_turns,
                updated_game_mem=bool(gm),
                updated_genre_mem=bool(gen),
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                latency_s=latency_s,
            )

            with open(STATE_PATH, "wb") as f:
                pyboy.save_state(f)

    except KeyboardInterrupt:
        print("\nStopped by user. Progress and memory files are saved.")
    finally:
        pyboy.stop()


if __name__ == "__main__":
    main()
