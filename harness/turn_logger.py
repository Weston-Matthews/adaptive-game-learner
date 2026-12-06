"""Ground-truth JSONL turn logger & cross-process session state (Phase 2A + 2C).

Upgrades over Phase 2A:
  - `_ram_state_changed` now includes `party` (HP/level/count) so healing at a
    Pokemon Center or catching a Pokemon resets `no_delta_turns` properly.
  - Automatically logs `world_map_nodes` and `world_map_edges` when
    `memory/world_map.json` exists.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image

from harness.vision_delta import (
    VisionDeltaReport,
    analyze_frame_delta,
    load_image_if_exists,
)

SESSION_STATE_PATH = Path(".harness_state.json")
PREV_FRAME_PATH = Path("prev_frame.png")
MEMORY_DIR = Path("memory")


def _file_fingerprint(path: Path) -> tuple[str | None, int]:
    if not path.exists():
        return None, 0
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:16]
    line_count = len(data.decode("utf-8", errors="replace").splitlines())
    return digest, line_count


def _find_memory_files(memory_dir: Path = MEMORY_DIR) -> dict[str, Path | None]:
    working = memory_dir / "working_memory.md"
    world_map = memory_dir / "world_map.json"
    game_files = sorted(memory_dir.glob("game_*.md")) if memory_dir.exists() else []
    genre_files = sorted(memory_dir.glob("genre_*.md")) if memory_dir.exists() else []
    return {
        "working": working if working.exists() else None,
        "game": game_files[0] if game_files else None,
        "genre": genre_files[0] if genre_files else None,
        "world_map": world_map if world_map.exists() else None,
    }


def _world_map_stats(path: Path | None) -> tuple[int | None, int | None]:
    if path is None or not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        nodes = data.get("nodes", {})
        edges = sum(len(n.get("edges", [])) for n in nodes.values())
        return len(nodes), edges
    except (json.JSONDecodeError, OSError, AttributeError):
        return None, None


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip()).strip("_")
    return cleaned[:40]


def _ram_state_changed(prev: dict | None, curr: dict) -> bool:
    if prev is None:
        return True
    keys = ("map_id", "x", "y", "badges", "total_xp", "money", "mode", "party")
    return any(prev.get(k) != curr.get(k) for k in keys)


class TurnLogger:
    def __init__(
        self,
        mode: str,
        model: str,
        log_dir: str = "logs",
        *,
        run_name: str | None = None,
        existing_path: str | Path | None = None,
    ):
        Path(log_dir).mkdir(exist_ok=True)
        if existing_path is not None:
            self.path = Path(existing_path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
        else:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            suffix = f"_{_slugify(run_name)}" if run_name else ""
            self.path = Path(log_dir) / f"{stamp}_{mode}{suffix}.jsonl"
        self.mode = mode
        self.model = model

    def log_turn(
        self,
        *,
        turn: int,
        actions: list[str],
        ground_truth_state: dict,
        no_delta_turns: int,
        updated_game_mem: bool,
        updated_genre_mem: bool,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        latency_s: float | None = None,
        vision_delta: VisionDeltaReport | dict | None = None,
        stop_reason: str | None = None,
        tier1_lines: int | None = None,
        tier2_lines: int | None = None,
        tier3_lines: int | None = None,
        world_map_nodes: int | None = None,
        world_map_edges: int | None = None,
        source: str = "api",
    ):
        vdict = (
            vision_delta.to_dict()
            if isinstance(vision_delta, VisionDeltaReport)
            else vision_delta
        )
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "turn": turn,
            "source": source,
            "mode": self.mode,
            "model": self.model,
            "actions": actions,
            "num_actions": len(actions),
            "stop_reason": stop_reason,
            "map_id": ground_truth_state["map_id"],
            "pos": [ground_truth_state["x"], ground_truth_state["y"]],
            "game_mode": ground_truth_state.get("mode", "Unknown"),
            "badges": ground_truth_state["badges"],
            "total_xp": ground_truth_state["total_xp"],
            "money": ground_truth_state["money"],
            "no_delta_turns": no_delta_turns,
            "updated_game_mem": updated_game_mem,
            "updated_genre_mem": updated_genre_mem,
            "tier1_lines": tier1_lines,
            "tier2_lines": tier2_lines,
            "tier3_lines": tier3_lines,
            "world_map_nodes": world_map_nodes,
            "world_map_edges": world_map_edges,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_s": round(latency_s, 2) if latency_s is not None else None,
        }
        if vdict is not None:
            record["vision_diff_pct"] = vdict["diff_pct"]
            record["vision_region"] = vdict["region"]
            record["vision_stagnant_turns"] = vdict["stagnant_turns"]
            record["vision_oscillating"] = vdict["is_oscillating"]
            record["vision_oscillation_hits"] = vdict["oscillation_hits"]

        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


class HarnessSession:
    """Persists ground-truth RAM delta, vision delta, and active JSONL log across turns."""

    def __init__(
        self,
        state_path: Path = SESSION_STATE_PATH,
        prev_frame_path: Path = PREV_FRAME_PATH,
        log_dir: str = "logs",
        memory_dir: Path = MEMORY_DIR,
    ):
        self.state_path = Path(state_path)
        self.prev_frame_path = Path(prev_frame_path)
        self.log_dir = log_dir
        self.memory_dir = Path(memory_dir)

    def _load_state(self) -> dict:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_state(self, data: dict) -> None:
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _save_prev_frame(self, img: Image.Image) -> None:
        tmp = self.prev_frame_path.with_suffix(".png.tmp")
        img.convert("RGB").save(tmp, format="PNG")
        os.replace(tmp, self.prev_frame_path)

    def record_step(
        self,
        *,
        mode: str,
        model: str,
        source: str,
        actions: list[str],
        ground_truth_state: dict,
        curr_frame_img: Image.Image,
        stop_reason: str | None = None,
        new_run: bool = False,
        run_name: str | None = None,
        fresh_boot: bool = False,
    ) -> dict:
        state = self._load_state()

        start_fresh = (
            new_run
            or fresh_boot
            or not state
            or state.get("mode") != mode
            or not state.get("log_path")
            or not Path(state["log_path"]).exists()
        )

        if start_fresh:
            logger = TurnLogger(
                mode=mode,
                model=model,
                log_dir=self.log_dir,
                run_name=run_name,
            )
            turn = 1
            prev_ram = None
            ram_no_delta_turns = 0
            prev_stagnant = 0
            recent_hashes: list[str] = []
            prev_mem_hashes: dict[str, str | None] = {}
            prev_img = None
        else:
            logger = TurnLogger(
                mode=mode,
                model=model,
                log_dir=self.log_dir,
                existing_path=state["log_path"],
            )
            turn = int(state.get("turn", 0)) + 1
            prev_ram = state.get("prev_ram_state")
            ram_no_delta_turns = int(state.get("ram_no_delta_turns", 0))
            prev_stagnant = int(state.get("vision_stagnant_turns", 0))
            recent_hashes = list(state.get("recent_hashes", []))
            prev_mem_hashes = dict(state.get("mem_hashes", {}))
            prev_img = load_image_if_exists(self.prev_frame_path)

        if _ram_state_changed(prev_ram, ground_truth_state):
            ram_no_delta_turns = 0
        else:
            ram_no_delta_turns += 1

        vision_report, updated_hashes = analyze_frame_delta(
            prev_img,
            curr_frame_img,
            prev_stagnant_turns=prev_stagnant,
            recent_hashes=recent_hashes,
        )

        mem_files = _find_memory_files(self.memory_dir)
        t1_hash, t1_lines = _file_fingerprint(mem_files["working"]) if mem_files["working"] else (None, 0)
        t2_hash, t2_lines = _file_fingerprint(mem_files["game"]) if mem_files["game"] else (None, 0)
        t3_hash, t3_lines = _file_fingerprint(mem_files["genre"]) if mem_files["genre"] else (None, 0)
        wm_nodes, wm_edges = _world_map_stats(mem_files["world_map"])

        updated_game_mem = bool(
            t2_hash and prev_mem_hashes.get("game") is not None and t2_hash != prev_mem_hashes.get("game")
        )
        updated_genre_mem = bool(
            t3_hash and prev_mem_hashes.get("genre") is not None and t3_hash != prev_mem_hashes.get("genre")
        )

        logger.log_turn(
            turn=turn,
            actions=actions,
            ground_truth_state=ground_truth_state,
            no_delta_turns=ram_no_delta_turns,
            updated_game_mem=updated_game_mem,
            updated_genre_mem=updated_genre_mem,
            vision_delta=vision_report,
            stop_reason=stop_reason,
            tier1_lines=t1_lines,
            tier2_lines=t2_lines,
            tier3_lines=t3_lines,
            world_map_nodes=wm_nodes,
            world_map_edges=wm_edges,
            source=source,
        )

        self._save_prev_frame(curr_frame_img)
        self._save_state(
            {
                "mode": mode,
                "model": model,
                "log_path": str(logger.path),
                "turn": turn,
                "prev_ram_state": ground_truth_state,
                "ram_no_delta_turns": ram_no_delta_turns,
                "vision_stagnant_turns": vision_report.stagnant_turns,
                "recent_hashes": updated_hashes,
                "mem_hashes": {
                    "working": t1_hash,
                    "game": t2_hash,
                    "genre": t3_hash,
                },
            }
        )

        return {
            "turn": turn,
            "log_path": str(logger.path),
            "ram_no_delta_turns": ram_no_delta_turns,
            "vision_delta": vision_report.to_dict(),
            "vision_delta_line": vision_report.format_line(),
        }
