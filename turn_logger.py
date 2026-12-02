import json
from datetime import datetime, timezone
from pathlib import Path


class TurnLogger:
    def __init__(self, mode: str, model: str, log_dir: str = "logs"):
        Path(log_dir).mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self.path = Path(log_dir) / f"{stamp}_{mode}.jsonl"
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
        input_tokens: int,
        output_tokens: int,
        latency_s: float,
    ):
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "turn": turn,
            "mode": self.mode,
            "model": self.model,
            "actions": actions,
            "map_id": ground_truth_state["map_id"],
            "pos": [ground_truth_state["x"], ground_truth_state["y"]],
            "badges": ground_truth_state["badges"],
            "total_xp": ground_truth_state["total_xp"],
            "money": ground_truth_state["money"],
            "no_delta_turns": no_delta_turns,
            "updated_game_mem": updated_game_mem,
            "updated_genre_mem": updated_genre_mem,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_s": round(latency_s, 2),
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
