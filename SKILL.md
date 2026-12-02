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
   - Keep concise; only confirmed, long-lived insights get promoted to Tier 2.

2. **Tier 2: Specific Game Knowledge (Per-Game Playbook)**
   - Applies strictly to the current game.
   - Stores confirmed controls, mechanics, story/mission context, inventory/abilities, a topological node map of visited locations, and a **Disproven Graveyard** (failed hypotheses so they are never re-tested).
   - Populated only from verified experimental evidence or explicit in-game text.

3. **Tier 3: Game Genre Knowledge (Cross-Game Priors)**
   - General heuristics shared across a genre (e.g., RPG, Puzzle, Card, Adventure).
   - Provides a starting foundation before game-specific evidence is collected.
   - Updated only when a lesson clearly generalizes beyond the current title.

## Persistence Mode (Hybrid)

Adapt automatically to your runtime environment:

- **Workspace / File Mode:** If you have filesystem access, read at session start and update `working_memory.md`, `game_<slug>.md`, and `genre_<slug>.md` in place.
- **Chat Mode:** If you do not have filesystem access, append a compact Markdown **Working Memory** block at the end of every turn. Only emit updated **Specific Game Knowledge** or **Genre Knowledge** blocks when entries are added, promoted, or refuted, so the user can easily save or paste them across sessions.

## The Turn Loop

Execute these six steps on every turn:

### 1. Observe and Parse State

Inspect whatever input is provided (screenshot, text, RAM state, or user summary). Record only what is directly observable: location, stats/HP, menu focus, inventory changes, dialogue, and visible interactables. Do not assume off-screen details.

### 2. Evaluate Previous Turn and Crystallize Memory

If a previous action was taken, compare the actual result against your hypothesis:

- **Confirmed:** Promote stable rules, controls, or item effects from Working Memory to Specific Game Knowledge.
- **Refuted:** Move the failed idea into the **Disproven Graveyard** in Specific Game Knowledge with a brief reason (e.g., "Fire attack heals Lava Golem").
- **Goal Check:** If the top goal on the LIFO Goal Stack is complete, pop it and resume the parent goal. If blocked by a missing item, stat, or mechanic, push a new sub-goal onto the top of the stack.

### 3. Run the Anti-Stuck Sanity Check (State Delta)

Evaluate progress by **State Delta**, not by whether actions are repetitive:

- **Productive Repetition (Grinding):** Repeating actions while a tracked metric moves toward an explicit numeric exit condition (e.g., `XP: 120 -> 145`, exit condition: `Reach Level 5`). Allow the loop to continue until the exit condition is met.
- **Unproductive Repetition (Stuck):** 3 to 5 consecutive turns with zero net delta in stats, inventory, map discovery, or story flags, OR oscillating between the same states (e.g., `Room A <-> Room B`).
- **Pattern Break:** When Stuck triggers, temporarily ban the repeating action sequence, audit your assumptions, log any broken assumptions to the Disproven Graveyard, and choose an untested interaction, menu check, or backtrack.

### 4. Form Hypothesis and Tier Risk

Choose the next experiment or tactical move to advance the top goal on the stack, and classify its risk before acting:

- **Low-Cost / Reversible:** Moving, inspecting objects, talking to NPCs, checking menus. Test freely to gather data.
- **High-Cost / Irreversible:** Consuming scarce items, spending significant currency, attacking neutral NPCs, or entering boss encounters. Require confirmed Tier 2 evidence or a clear risk-reward justification before acting.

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
- **Location / Mode:** <Place> (<Overworld / Battle / Menu / Dialogue>)
- **Goal Stack (Top = Active):**
  1. [Main] <Overarching objective>
  2. [Sub] <Intermediate blocker>
  3. [Active] <Immediate objective> (Exit condition: <metric or event>)
- **Active Hypothesis:** <What this turn's action is testing>
- **Stuck Monitor:** <0/5 no-delta turns | Grinding: metric X -> Y>
```

### Specific Game Knowledge (Emit When Updated)

```markdown
### Specific Game Knowledge: <Game Title>
- **Controls & UI:** <Confirmed inputs and menu behavior>
- **Confirmed Mechanics:** <Verified rules, damage formulas, item effects>
- **Party / Inventory / Resources:** <Key assets and tools>
- **Topological Map:**
  - `<Node A>` -> [North: `<Node B>`, East: `<Shop> (visited)`, West: `<Locked Gate>`]
- **Disproven Graveyard:**
  - <Failed hypothesis and observed reason>
```

### Genre Knowledge (Emit When Updated)

```markdown
### Genre Knowledge: <Genre>
- <Generalizable heuristic> (Overridden if contradicted by Tier 1 or Tier 2)
```

## Gotchas

- **Prior Knowledge Bias:** Even if you recognize a famous game, treat outside knowledge as a Tier 3 heuristic until confirmed on screen. ROM hacks, randomizers, or version differences can break assumptions.
- **Re-testing Failed Ideas:** Never delete a failed hypothesis silently. Always log it in the Disproven Graveyard so it does not resurface 15 turns later.
- **Unbounded Grinding:** Never enter a grind loop without a concrete exit condition (level, gold amount, or item count).
- **Spatial Drift:** Update the Topological Map whenever you enter a new room, town, or route so you do not wander in circles.
