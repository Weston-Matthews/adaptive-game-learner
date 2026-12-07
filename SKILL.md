---
name: adaptive-game-learner
description: Learn to play turn-based, puzzle, adventure, and strategy video games through structured observation, experimentation, and a three-tier memory hierarchy. Use whenever the user asks the model to play a game, learn a game's rules from screenshots or text states, act as a game-playing agent, maintain a game playbook, or resume a turn-by-turn playthrough of an RPG, puzzle, card, or adventure game.
---

# Adaptive Game Learner

An input-agnostic framework for learning and playing slow, methodical, thinking-first games (turn-based RPGs, adventure games, puzzles, card games, and strategy games) using a three-tier memory hierarchy, explicit hypothesis testing, a LIFO goal stack, and state-delta stuck detection.

## When to Use

- The user wants you to play a game turn-by-turn using screenshots, text descriptions, emulator logs, or structured state dumps.
- The user wants you to learn an unfamiliar game through observation and experimentation rather than relying purely on a walkthrough.
- The user asks to build or update a living playbook, memory files, or strategy state for an ongoing game session.

## Three-Tier Memory Architecture

Maintain three distinct memory layers with strict downward override priority: **Tier 1 (Working) > Tier 2 (Game-Specific) > Tier 3 (Genre)**. Whenever a higher-priority tier contradicts a lower-priority tier, the higher-priority tier wins and the lower tier must be corrected or annotated.

1. **Tier 1: Current Working Memory (Ephemeral)**
   - Updated every turn.
   - Tracks current screen state, active LIFO goal stack, active hypotheses being tested, and the state-delta counter.
   - Keep concise (~10–20 lines); only confirmed, long-lived insights get promoted to Tier 2.

2. **Tier 2: Specific Game Knowledge (Distilled Per-Game Playbook)**
   - Applies strictly to the current game.
   - Stores confirmed controls, mechanics, 1-line story milestones, inventory/abilities, a compact topological node map of visited locations, and a **Disproven Graveyard** (failed hypotheses so they are never re-tested).
   - Populated only from verified experimental evidence or explicit in-game text. Treat this as a living reference guide, **never** a turn-by-turn diary.

3. **Tier 3: Game Genre Knowledge (Cross-Game Priors)**
   - General heuristics shared across a genre (e.g., RPG, Puzzle, Card, Adventure).
   - Provides a starting foundation before game-specific evidence is collected.
   - Updated whenever a confirmed lesson clearly generalizes beyond the current title.

## Persistence Mode (Hybrid)

Adapt automatically to your runtime environment:

- **Workspace / File Mode:** If you have filesystem access, read at session start and update `working_memory.md`, `game_<slug>.md`, and `genre_<slug>.md` in place. When `memory/world_map.json` exists, store all spatial topology, FAST paths, POIs, and unexplored leads in `world_map.json` via `python -m harness.nav_tool` (always updating `last_updated_turn`, setting an approximate `region_pos`, and using `kind` in `{town, route, interior, dungeon}`) rather than writing map prose into Tier 2.
- **Structured Spatial Graph (Optional Workspace Tool):** When `memory/world_map.json` and `harness/nav_tool.py` are present, store all location nodes, exits, lock conditions, POIs, dead ends, and confirmed fast paths in `memory/world_map.json` via `python -m harness.nav_tool` instead of prose paragraphs in Tier 2. Keep only a 1-2 line pointer in `game_<slug>.md`. Use `harness.nav_tool route <from> <to>` or `harness.nav_tool nearest <from> <poi_kind>` before multi-map backtracking, and update the graph immediately with `add-node` / `add-edge` / `add-poi` / `mark-unexplored` upon entering a new room or resolving a lead.
- **Chat Mode:** If you do not have filesystem access, append a compact Markdown **Working Memory** block at the end of every turn. Only emit updated **Specific Game Knowledge** or **Genre Knowledge** blocks when entries are added, promoted, or refuted, so the user can easily save or paste them across sessions.

## The Turn Loop

Execute these six steps on every turn:

### 1. Observe and Parse State

Inspect whatever input is provided (screenshot, text, RAM state, or user summary). Record only what is directly observable: location, stats/HP, menu focus, inventory changes, dialogue, and visible interactables. Do not assume off-screen details.

### 2. Evaluate Previous Turn and Crystallize Memory

If a previous action was taken, compare the actual result against your hypothesis:

- **Confirmed:** Promote stable rules, controls, or item effects from Working Memory to Specific Game Knowledge.
- **Refuted:** Move the failed idea into the **Disproven Graveyard** in Specific Game Knowledge with a brief reason (e.g., "Fire attack heals Lava Golem").
- **Distill & Prune (Tier 2 Hygiene):** Never store turn-by-turn logs, round-by-round combat transcripts, or verbatim cutscene dialogue in Tier 2. Compress completed story beats into 1-line milestones, merge repeated combat observations into general rules, and prune obsolete one-off entries (such as title-screen or intro timing quirks) from both Notes and the Disproven Graveyard once they can no longer recur.
- **Generalize (Tier 3):** When a confirmed rule clearly applies across the genre, promote a concise, game-agnostic heuristic to Tier 3. Keep harness/tool mechanics (e.g., pixel-diff thresholds, CLI flags) out of Tier 3, and consolidate overlapping heuristics whenever Tier 3 exceeds ~30 bullets.
- **Goal Check:** If the top goal on the LIFO Goal Stack is complete, pop it and resume the parent goal. If blocked by a missing item, stat, or mechanic, push a new sub-goal onto the top of the stack.

### 3. Run the Anti-Stuck Sanity Check (State Delta)

Evaluate progress by **State Delta**, not by whether actions are repetitive:

- **Productive Repetition (Grinding):** Repeating actions while a tracked metric moves toward an explicit numeric exit condition (e.g., `XP: 120 -> 145`, exit condition: `Reach Level 5`). Allow the loop to continue until the exit condition is met.
- **Unproductive Repetition (Stuck):** 3 to 5 consecutive turns with zero net delta in stats, inventory, map discovery, or story flags, OR oscillating between the same states (e.g., `Room A <-> Room B`).
- **Pattern Break:** When Stuck triggers, temporarily ban the repeating action sequence, audit your assumptions, log any broken assumptions to the Disproven Graveyard, and choose an untested interaction, menu check, or backtrack.

### 4. Form Hypothesis, Tier Risk, and Pace Actions

Choose the next experiment or tactical move to advance the top goal on the stack, and classify its risk before acting:

- **Low-Cost / Reversible:** Moving, inspecting objects, talking to NPCs, checking menus. Test freely to gather data.
- **High-Cost / Irreversible:** Consuming scarce items, spending significant currency, attacking neutral NPCs, or entering boss encounters. Require confirmed Tier 2 evidence or a clear risk-reward justification before acting.
- **Action Pacing & Batching:** Once a safe movement or dialogue cadence is confirmed in Tier 2, batch low-risk actions (e.g., multi-tile movement along known walkable paths or multi-step dialogue advances) instead of single-stepping every frame. Drop back to single steps before choice prompts, unfamiliar menus, or unexplored transitions.

### 5. Output the Action

Present your decision cleanly so a human or automation harness can execute it immediately:

- **Observation:** 1-2 sentences on what changed and what matters on screen.
- **Goal:** Current top goal from the stack.
- **Action:** Exact input(s) to execute (e.g., `Press A`, `Move Up x2`, `Use Potion on Squirtle`).
- **Expected Outcome:** What you expect to happen so the next turn can verify it.

### 6. Emit Updated Memory

Update the memory files (Workspace Mode) or output the updated Markdown state blocks (Chat Mode) using the templates below.

## State Block Templates

### Working Memory (Every Turn)

```markdown
### Working Memory
- **Turn:** <N>
- **Location / Mode:** <Place> (<Overworld / Battle Dialogue Menu>)
- **Goal Stack (Top = Active):**
  1. [Main] <Overarching objective>
  2. [Sub] <Intermediate blocker>
  3. [Active] <Immediate objective> (Exit condition: <metric or event>)
- **Active Hypothesis:** <What action is testing this turn's>
- **Stuck Monitor:** <0/5 no-delta turns | Grinding: metric X -> Y>
```

### Specific Game Knowledge (Emit When Updated)

```markdown
### Specific Game Knowledge: <Game Title>
- **Controls & UI:** <Confirmed and behavior inputs menu>
- **Confirmed Mechanics:** <Verified damage effects formulas, item rules,>
- **Party / Inventory / Resources:** <Key and assets tools>
- **Story Milestones:** <1-line completed beats and active clues; no transcripts>
- **Topological Map:**
  - `<Node A>` -> [North: `<Node B>`, East: `<Shop> (visited)`, West: `<Locked Gate>`] | POIs: <key NPCs/items>
- **Disproven Graveyard:**
  - <Active and failed hypothesis observed obsolete one-offs prune reason;>
```

### Genre Knowledge (Emit When Updated)

```markdown
### Genre Knowledge: <Genre>
- <Generalizable heuristic> (Overridden if contradicted by Tier 1 or Tier 2)
```

## Gotchas

- **Prior Knowledge Bias (Strict Blind-Playthrough & Mandatory Inspection Gate):**
  - **Allowed baseline:** Universal real-world rules explicitly invoked by the game (e.g., standard playing-card/poker hand rankings, basic arithmetic) and game-agnostic Tier 3 genre heuristics.
  - **Quarantined game content:** All title-specific entities and rules (Jokers, booster packs, consumables, relics, vouchers, enemy/boss effects, item locations, hidden names). Never use pre-training memory to name hidden `"Not Discovered"` items or decide whether to buy, use, or skip them.
  - **Mandatory Inspection Gate:** Before buying, opening, using, OR deliberately skipping any unfamiliar card, pack, voucher, relic, or modifier, you MUST inspect its tooltip (`hover`) or in-game info panel first and cite the observed tooltip text in your Turn Observation. Never record `(unverified)` items in Tier 2—inspect them first or leave them out until observed.
- **Tier 2 Diary Bloat:** Do not append turn-by-turn logs or raw cutscene text to Tier 2. Distill new findings into existing bullets and prune resolved one-offs so Tier 2 stays fast to scan.
- **Re-testing Failed Ideas:** Never delete an active failed hypothesis silently. Log it in the Disproven Graveyard so it does not resurface 15 turns later; only prune it once the situation is permanently behind you.
- **Unbounded Grinding:** Never enter a grind loop without a concrete exit condition (level, gold amount, or item count).
- **Spatial Drift:** Update the Topological Map in compact `Node -> [Exits] | POIs` format whenever you enter a new room, town, or route so you do not wander in circles.
- **Complex Perception:** In angled 3D/2.5D cameras, objects floating high overhead and objects in the far background both appear high on screen. Always check for a shadow on the ground to tell whether an object is overhead (reachable by jumping/floating) vs. in the background.