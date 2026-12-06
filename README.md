# Adaptive Game Learner

An input-agnostic LLM skill (`SKILL.md`) and modular game-playing harness for slow, methodical, thinking-first video games (turn-based RPGs, point-and-click adventures, logic puzzles, and strategy games).

Instead of relying on memorized walkthroughs or single-turn heuristics, the framework trains an agent to learn games empirically through a **three-tier memory hierarchy**, **LIFO goal stack**, **state-delta stuck detection**, **structured spatial graphing**, and **pure-vision grounding**.

> ### Just want the Skill?
> **[`SKILL.md`](SKILL.md) is completely standalone** — zero Python dependencies, no harness required. Download that single file and paste it directly into any LLM chat (Claude, ChatGPT, etc.) or drop it into an agent workspace (e.g., a Claude Code project or `.claude/skills/` folder). Everything else in this repo is optional tooling for automated play, logging, and evaluation.

---

## Core Cognitive Architecture (`SKILL.md`)

1. **Three-Tier Memory Hierarchy** *(Strict downward override: Tier 1 > Tier 2 > Tier 3)*
   - **Tier 1 — Working Memory (`working_memory.md`):** Ephemeral per-turn state (~10–20 lines) tracking current screen state, active LIFO goal stack, active hypothesis, and stuck/grind monitor.
   - **Tier 2 — Specific Game Knowledge (`game_<slug>.md`):** Distilled per-game playbook storing confirmed controls, mechanics, 1-line story milestones, inventory, and a **Disproven Graveyard** (failed hypotheses so they are never re-tested). Enforces *Distill & Prune* hygiene to prevent diary bloat.
   - **Tier 3 — Game Genre Knowledge (`genre_<slug>.md`):** Cross-game heuristics (e.g., `genre_rpg.md`, `genre_point_and_click.md`, `genre_puzzle.md`) derived strictly from empirical play and transferable to new titles.
2. **LIFO Goal Stack:** Pushes sub-goals when blocked by a missing item, stat, or puzzle and pops cleanly back to the parent mission once resolved.
3. **State-Delta Sanity Check (Grinding vs. Stuck):** Distinguishes productive repetition (e.g., XP grinding toward a numeric exit condition) from unproductive loops (3–5 turns with zero state/visual delta or `A <-> B` oscillation), triggering a **Pattern Break**.
4. **Strict Blind-Playthrough Rule:** Prohibits using unverified pre-training trivia (type charts, puzzle solutions, item locations) as fact; any recalled detail must be treated as an untested Tier 1 hypothesis and verified on screen.

---

## Project Phases & Roadmap

| Phase | Status | Deliverable | Key Capabilities |
| :--- | :--- | :--- | :--- |
| **Phase 1 & 1.1** | Complete | `SKILL.md`, `adapters/pyboy/` (`play_pokemon.py`, `step_game.py`, `live_server.py`) | 3-tier memory, LIFO goals, Distill & Prune, Action Batching (up to 20 inputs + early-stop guard), Claude Code Pro & API support. |
| **Phase 2A** | Complete | `harness/turn_logger.py`, `eval/compare_runs.py` | Ground-truth JSONL logging across `live_server` and headless `step_game`, automatic memory-hygiene tracking, side-by-side run comparison. |
| **Phase 2B** | Complete | `harness/vision_delta.py` | Pure-vision pixel-diff & active-region detector, 256-bit dHash `A <-> B` oscillation warnings, and uniform-frame transition early-stops (zero RAM required). |
| **Phase 2C** | Complete | `harness/nav_tool.py`, `world_map.json` | Structured JSON topological graph with Dijkstra, A*, and BFS routing, nearest-POI lookup, and graph validation. |
| **Phase 2D** | Complete | `eval/auto_critic.py` | Automated 12-point rubric scorer, prior-leak scanner, Tier 2/3 hygiene auditor, and `batch_scores.md` logger. |
| **Phase 3A** | Complete | `adapters/desktop/`, `harness/step_universal.py` | Input-agnostic `GameAdapter` + DPI-aware Windows desktop adapter (`mss` + `user32.dll`), 0..1000 coordinate grid, `--zoom` crops, and live OS cursor-shape hover feedback (validated on *Submachine 0*, ready for *Baba Is You*). |
| **Phase 3B** | Planned | `vision_som.py` | Set-of-Mark (SoM) numbered UI overlays + local OCR for dense mouse-driven HUDs (*Into the Breach*, *Slay the Spire*, *Balatro*). |
| **Phase 3C** | Planned | `skills/` + System 1 Runner | Compiled procedural routines with interrupt-based System 2 wake-ups to cut frontier LLM calls by ≥50%. |
| **Phase 4** | Planned | Autonomous Game Scientist | SQLite episodic/entity archive, sandboxed Python constraint/math solvers, save-state sandboxing, and Tier 4 self-patching `SKILL.md`. |

---

## Repository Structure

```text
adaptive-game-learner/
├── SKILL.md                        # Standalone skill: core adaptive-game-learner instructions & templates
├── README.md
├── LICENSE
├── pyproject.toml                  # `pip install -e .` → importable harness / adapters / eval packages
├── .gitignore                      # Excludes .venv/, ROMs, save states, logs/, memory/, runtime frames
├── harness/                        # Core, game-agnostic orchestration & tools
│   ├── step_universal.py           # Phase 3A universal desktop runner (grid, zoom, vision_delta, logs)
│   ├── vision_delta.py             # Phase 2B pure-vision pixel-diff & dHash oscillation detector
│   ├── turn_logger.py              # Phase 2A JSONL turn logger & HarnessSession state manager
│   └── nav_tool.py                 # Phase 2C spatial graph manager & BFS/Dijkstra/A* pathfinder
├── adapters/
│   ├── base.py                     # Universal GameAdapter abstract interface
│   ├── desktop/
│   │   ├── windows_desktop.py      # DPI-aware Windows capture, mouse/keyboard & cursor detector
│   │   └── requirements.txt
│   └── pyboy/
│       ├── step_game.py            # Game Boy CLI client (connects to live_server or runs headless)
│       ├── live_server.py          # Optional 60 FPS SDL2 PyBoy window server
│       ├── ram_telemetry.py        # Optional Pokémon Red (USA) WRAM reader & DeltaTracker
│       ├── play_pokemon.py         # Standalone Anthropic API loop for automated PyBoy benchmarks
│       └── requirements.txt
├── eval/                           # Benchmarking & rubric auditing
│   ├── auto_critic.py              # Phase 2D automated 12-point rubric & prior-leak critic
│   └── compare_runs.py             # Side-by-side CLI benchmark comparator for logs/*.jsonl
└── prompts/                        # Generic Claude Code starter templates (fill in <PLACEHOLDERS>)
    ├── pyboy_ram.txt
    ├── pyboy_vision.txt
    ├── desktop_point_and_click.txt
    ├── desktop_card.txt
    └── desktop_puzzle.txt
```

Runtime files (`memory/`, `logs/`, `frame*.png`, `autosave.state`, `.harness_state.json`, `.universal_state.json`) are created in the **current working directory** — run all commands from the repo root.

---

## Setup Instructions

### Option A: Windows (PowerShell) — Claude Code Pro + Universal Desktop & PyBoy

1. **Install Python 3.12 and Claude Code:**
   ```powershell
   winget install Python.Python.3.12
   irm https://claude.ai/install.ps1 | iex
   ```
   *(Close and reopen PowerShell so `PATH` updates.)*

2. **Create and activate the virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and retry.)*

3. **Install the harness and adapter dependencies:**
   ```powershell
   python -m pip install --upgrade pip
   pip install -e .
   pip install -r adapters/desktop/requirements.txt   # Universal desktop adapter
   pip install -r adapters/pyboy/requirements.txt     # PyBoy / Game Boy adapter
   ```
   *(Or use extras: `pip install -e ".[desktop,pyboy]"`. You do **not** need the `anthropic` SDK when running via a Claude Pro subscription in Claude Code.)*

4. **Authenticate Claude Code on Claude Pro:**
   ```powershell
   Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
   claude
   ```
   Sign in via browser (or run `/login` inside Claude Code) and verify with `/status`.

---

### Option B: Linux / CachyOS (Arch) — PyBoy & Automated API Benchmarks

1. **Install system dependencies:**
   ```bash
   sudo pacman -S --needed python sdl2-compat base-devel
   ```

2. **Create and activate the virtual environment:**
   ```bash
   python -m venv .venv
   # Fish (CachyOS default):
   source .venv/bin/activate.fish
   # Bash / Zsh:
   source .venv/bin/activate
   ```

3. **Install dependencies:**
   ```bash
   pip install --upgrade pip
   pip install -e ".[pyboy,api]"
   # equivalently: pip install -e . && pip install -r adapters/pyboy/requirements.txt anthropic
   ```

4. **Set your Anthropic API key (only needed for `adapters.pyboy.play_pokemon`):**
   ```fish
   # Fish:
   set -gx ANTHROPIC_API_KEY "sk-ant-your-key-here"
   ```
   ```bash
   # Bash / Zsh:
   export ANTHROPIC_API_KEY="sk-ant-your-key-here"
   ```

---

## Running the Harnesses

### 1. Universal Desktop Games (Phase 3A — *Submachine 0*, *Baba Is You*, etc.)

Launch the target game in **windowed mode** on your primary display, then bind and capture Turn 1:

```powershell
# List visible window titles
python -m harness.step_universal --list-windows

# Capture Turn 1 (example: Submachine 0)
python -m harness.step_universal "" --window "Submachine" --new-run --run-name submachine0_blind

# Capture Turn 1 (example: Baba Is You)
python -m harness.step_universal "" --window "Baba Is You" --new-run --run-name babaisyou_blind
```

- **Mouse / Point-and-Click commands:** `click X Y`, `dclick X Y`, `rclick X Y`, `hover X Y`, `drag X1 Y1 X2 Y2` (coordinates normalized `0..1000` on `frame_grid.png`).
- **Keyboard commands:** `key <name>` or `key <name> xN` (up to 15 repeats), `wait <seconds>`.
- **Close-up inspection (free, no turn spent):**
  ```powershell
  python -m harness.step_universal "" --window "Submachine" --zoom X1 Y1 X2 Y2
  ```

Launch `claude` in the project directory and paste the matching `prompts/desktop_*.txt` template (fill in `<GAME_SLUG>`, `<WINDOW_TITLE>`, `<N_TURNS>`) to run 15-turn batches. Run `/clear` between batches to keep token usage low while memory persists on disk.

---

### 2. Pokémon Red via Claude Code (PyBoy)

Place your legally dumped Pokémon Red (USA) ROM in the project root as `pokemon_red.gb`.

- **Optional Live Window (Terminal 1):**
  ```powershell
  python -m adapters.pyboy.live_server
  ```
- **Generate Opening Frame (Terminal 2, or headless without `live_server`):**
  ```powershell
  # RAM-assisted run:
  python -m adapters.pyboy.step_game "wait" --new-run --run-name run_ram

  # Pure vision-only run (uses harness.vision_delta, hides RAM from Claude):
  python -m adapters.pyboy.step_game "wait" --vision-only --new-run --run-name run_vis
  ```
- Launch `claude` and paste `prompts/pyboy_ram.txt` (RAM-assisted) or `prompts/pyboy_vision.txt` (`--vision-only`), filling in the `<PLACEHOLDERS>`.

---

### 3. Automated API Benchmarks (`adapters.pyboy.play_pokemon`)

```bash
# RAM-assisted baseline
python -m adapters.pyboy.play_pokemon --max-turns 40

# Vision-only run (fresh start)
rm -rf autosave.state memory/
python -m adapters.pyboy.play_pokemon --vision-only --max-turns 40
```

---

## Tooling, Navigation & Evaluation

### Spatial Graph & Pathfinder (`harness.nav_tool`)
```powershell
# Find optimal route (dijkstra, astar, or bfs)
python -m harness.nav_tool --map memory\world_map.json route viridian_forest viridian_pokecenter

# Route to nearest matching POI (e.g., healer, shop)
python -m harness.nav_tool --map memory\world_map.json nearest viridian_forest healer

# Validate graph integrity (broken edges, missing region_pos, node kinds)
python -m harness.nav_tool --map memory\world_map.json validate
```

### Automated 12-Point Rubric Critic (`eval.auto_critic`)
Run after each 10–15 turn batch before `/clear`:
```powershell
python -m eval.auto_critic --memory-dir memory --game pokemon_red --batch-num 1 --append-scorecard batch_scores.md
python -m eval.auto_critic --memory-dir memory\submachine0 --game submachine0 --batch-num sub0_1
```

### Side-by-Side Run Comparison (`eval.compare_runs`)
```powershell
python -m eval.compare_runs logs\*.jsonl
```