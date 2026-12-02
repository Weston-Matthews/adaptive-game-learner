# Adaptive Game Learner (PyBoy Harness)

An input-agnostic LLM skill (`SKILL.md`) paired with a PyBoy test harness for Pokémon Red, featuring a three-tier memory hierarchy, LIFO goal stack, state-delta stuck detection, optional RAM telemetry, and JSONL benchmarking.

## Contents

- `SKILL.md` - The `adaptive-game-learner` skill instructions and memory templates.
- `play_pokemon.py` - Main PyBoy + Claude vision harness (`--vision-only`, `--headless`, `--max-turns`).
- `ram_telemetry.py` - Optional Pokémon Red (USA) WRAM reader and `DeltaTracker`.
- `turn_logger.py` - Ground-truth JSONL turn logger.
- `compare_runs.py` - Side-by-side comparison CLI for RAM-assisted vs. vision-only runs.
- `requirements.txt` - Python dependencies.
- `.gitignore` - Excludes ROMs, save states, `.venv/`, logs, memory, and `.env`.

## Quick Setup (CachyOS / Arch Linux)

1. Install system dependencies:
   ```bash
   sudo pacman -S --needed python sdl2-compat base-devel
   ```

2. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   # Fish (CachyOS default):
   source .venv/bin/activate.fish
   # Bash / Zsh:
   source .venv/bin/activate
   ```

3. Install Python dependencies:
   ```bash
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

4. Place your legally dumped Pokémon Red (USA) ROM in this folder as `pokemon_red.gb`.

5. Set your Anthropic API key:
   ```fish
   # Fish:
   set -gx ANTHROPIC_API_KEY "sk-ant-your-key-here"
   ```
   ```bash
   # Bash / Zsh:
   export ANTHROPIC_API_KEY="sk-ant-your-key-here"
   ```

## Running Benchmarks

- **RAM-assisted baseline:**
  ```bash
  python play_pokemon.py --max-turns 40
  ```

- **Vision-only run (fresh start):**
  ```bash
  rm -rf autosave.state memory/
  python play_pokemon.py --vision-only --max-turns 40
  ```

- **Compare runs side-by-side:**
  ```bash
  python compare_runs.py logs/*_ram_assisted.jsonl logs/*_vision_only.jsonl
  ```
