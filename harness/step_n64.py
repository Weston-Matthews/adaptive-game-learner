"""Pause-and-step N64 CLI stepper for BizHawk (Kirby 64, OoT, SM64).

Generates:
  - frame.png        : Final settled screenshot after the action burst
  - frame_strip.png  : 2x2 labeled motion filmstrip (1/4, 2/4, 3/4, NOW)
  - frame_bright.png : Optional gamma-lifted preview for dark 3D areas (--gamma)
  - logs/*.jsonl     : Turn log with visual delta + exact MP4 frame offsets
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageDraw

from adapters.bizhawk.n64_parser import ActionSegment, parse_n64_script
from harness import vision_delta

IPC_DIR = REPO_ROOT / "adapters" / "bizhawk" / "ipc"
CMD_TMP = IPC_DIR / "cmd.tmp"
CMD_FILE = IPC_DIR / "cmd.txt"
RESP_FILE = IPC_DIR / "resp.txt"
FINAL_PNG = IPC_DIR / "final.png"

STATE_FILE = REPO_ROOT / ".n64_state.json"
FRAME_OUT = REPO_ROOT / "frame.png"
FRAME_STRIP = REPO_ROOT / "frame_strip.png"
FRAME_BRIGHT = REPO_ROOT / "frame_bright.png"
FRAME_PREV = REPO_ROOT / "prev_n64_frame.png"
LOGS_DIR = REPO_ROOT / "logs"
CHECKPOINTS_DIR = REPO_ROOT / "checkpoints_n64"


def save_png_atomic(img: Image.Image, path: Path) -> None:
    tmp = path.with_suffix(".tmp.png")
    img.save(tmp, format="PNG")
    os.replace(tmp, path)


def apply_gamma(img: Image.Image, gamma: float) -> Image.Image:
    if gamma <= 0 or abs(gamma - 1.0) < 1e-3:
        return img
    inv = 1.0 / gamma
    lut = [min(255, int(round(((i / 255.0) ** inv) * 255.0))) for i in range(256)]
    return img.convert("RGB").point(lut * 3)


def send_bridge_command(
    op: str,
    *,
    segments: list[ActionSegment] | None = None,
    samples: int = 4,
    extra_path: Path | None = None,
    timeout_s: float = 45.0,
) -> dict[str, str]:
    IPC_DIR.mkdir(parents=True, exist_ok=True)
    if RESP_FILE.exists():
        RESP_FILE.unlink()

    cmd_id = str(time.time_ns())
    lines = [f"ID {cmd_id}", f"OP {op}", f"SAMPLES {samples}"]
    if extra_path is not None:
        lines.append(f"PATH {extra_path.resolve().as_posix()}")
    for seg in segments or []:
        lines.append(seg.to_bridge_line())

    CMD_TMP.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(CMD_TMP, CMD_FILE)

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if RESP_FILE.exists():
            try:
                raw = RESP_FILE.read_text(encoding="utf-8")
            except OSError:
                time.sleep(0.02)
                continue
            parsed: dict[str, str] = {}
            for line in raw.splitlines():
                parts = line.strip().split(" ", 1)
                if len(parts) == 2:
                    parsed[parts[0]] = parts[1]
            if parsed.get("ID") == cmd_id:
                try:
                    RESP_FILE.unlink()
                except OSError:
                    pass
                if not parsed.get("STATUS", "").startswith("OK"):
                    raise RuntimeError(f"bridge.lua error: {parsed.get('STATUS')}")
                return parsed
        time.sleep(0.02)

    raise TimeoutError(
        "Timed out waiting for BizHawk bridge.lua.\n"
        "Make sure EmuHawk is open with your ROM loaded and adapters/bizhawk/bridge.lua "
        "is active in Tools -> Lua Console."
    )


def build_filmstrip(sample_count: int, total_frames: int) -> Image.Image | None:
    if sample_count <= 0:
        return None
    frames: list[Image.Image] = []
    for i in range(1, sample_count + 1):
        p = IPC_DIR / f"sample_{i}.png"
        if p.exists():
            with Image.open(p) as im:
                frames.append(im.convert("RGB"))
    if not frames:
        return None

    # Resize each panel to max 320px wide so the 2x2 sheet stays compact (~640x480)
    src_w, src_h = frames[0].size
    panel_w = min(src_w, 320)
    panel_h = int(round(src_h * (panel_w / src_w)))
    panels = [im.resize((panel_w, panel_h), Image.Resampling.BILINEAR) for im in frames]

    # Pad to 4 panels if burst was shorter than 4 frames
    while len(panels) < 4:
        panels.append(panels[-1].copy())

    labels = [
        f"1/4 (+{max(1, total_frames // 4)}f)",
        f"2/4 (+{max(1, total_frames // 2)}f)",
        f"3/4 (+{max(1, (total_frames * 3) // 4)}f)",
        f"NOW (+{total_frames}f)",
    ]

    pad = 4
    canvas = Image.new("RGB", (panel_w * 2 + pad * 3, panel_h * 2 + pad * 3), (20, 20, 20))
    draw = ImageDraw.Draw(canvas)
    coords = [
        (pad, pad),
        (panel_w + pad * 2, pad),
        (pad, panel_h + pad * 2),
        (panel_w + pad * 2, panel_h + pad * 2),
    ]

    for panel, (ox, oy), lbl in zip(panels[:4], coords, labels):
        canvas.paste(panel, (ox, oy))
        draw.rectangle([ox + 4, oy + 4, ox + 114, oy + 20], fill=(0, 0, 0))
        draw.text((ox + 8, oy + 6), lbl, fill=(0, 255, 255))

    return canvas


def load_state(new_run: bool, run_name: str) -> dict:
    if not new_run and STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))

    LOGS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in run_name)
    return {
        "turn": 0,
        "run_name": run_name,
        "log_path": str(LOGS_DIR / f"{stamp}_n64_{safe}.jsonl"),
        "stagnant_turns": 0,
        "recent_hashes": [],
        "video_frames": 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Pause-and-step N64 CLI for BizHawk")
    parser.add_argument(
        "actions",
        nargs="?",
        default="",
        help='Timed holds: "right:30; right+a:15; b:20" or "stick(0,100)+a:20"',
    )
    parser.add_argument("--ping", action="store_true", help="Check bridge.lua connectivity and exit")
    parser.add_argument("--new-run", action="store_true", help="Start a fresh turn log and MP4 frame counter")
    parser.add_argument("--run-name", default="kirby64_blind", help="Tag for logs/*.jsonl")
    parser.add_argument(
        "--ambient-flicker",
        action="store_true",
        help="Tolerate animated backgrounds/water (2.5%% diff floor, pixel noise 26, dHash guard)",
    )
    parser.add_argument(
        "--stagnant-threshold",
        type=float,
        default=None,
        help="Override stagnant pixel diff %% floor (default 0.75, or 2.5 with --ambient-flicker)",
    )
    parser.add_argument(
        "--pixel-noise",
        type=int,
        default=None,
        help="Override per-pixel diff threshold (0-255)",
    )
    parser.add_argument(
        "--gamma",
        type=float,
        default=None,
        help="Save a gamma-brightened preview (frame_bright.png) for dark 3D rooms (e.g. 2.2); set 1.0 to disable",
    )
    parser.add_argument("--save-checkpoint", default=None, help="Save a named BizHawk state in checkpoints_n64/")
    parser.add_argument("--load-checkpoint", default=None, help="Load a named BizHawk state from checkpoints_n64/")
    args = parser.parse_args()

    if args.ping:
        resp = send_bridge_command("PING", timeout_s=5.0)
        print(f"[BizHawk OK] Emulator frame: {resp.get('END_FRAME')}")
        return

    if args.save_checkpoint:
        CHECKPOINTS_DIR.mkdir(exist_ok=True)
        path = CHECKPOINTS_DIR / f"{args.save_checkpoint}.State"
        resp = send_bridge_command("SAVE", extra_path=path)
        print(f"[Checkpoint Saved] {path.name} (emu frame {resp.get('END_FRAME')})")
        return

    if args.load_checkpoint:
        path = CHECKPOINTS_DIR / f"{args.load_checkpoint}.State"
        if not path.exists():
            print(f"Checkpoint not found: {path}", file=sys.stderr)
            sys.exit(1)
        resp = send_bridge_command("LOAD", extra_path=path)
        with Image.open(FINAL_PNG) as im:
            save_png_atomic(im.convert("RGB"), FRAME_OUT)
        print(f"[Checkpoint Loaded] {path.name} (emu frame {resp.get('END_FRAME')}) | Saved: {FRAME_OUT.name}")
        return

    state = load_state(args.new_run, args.run_name)

    # Persist vision & gamma settings across turns
    if args.new_run or "ambient_flicker" not in state:
        state["ambient_flicker"] = bool(args.ambient_flicker)
        state["stagnant_threshold"] = (
            args.stagnant_threshold
            if args.stagnant_threshold is not None
            else (2.5 if args.ambient_flicker else 0.75)
        )
        state["pixel_noise"] = (
            args.pixel_noise
            if args.pixel_noise is not None
            else (26 if args.ambient_flicker else 12)
        )
    else:
        if args.ambient_flicker:
            state["ambient_flicker"] = True
        if args.stagnant_threshold is not None:
            state["stagnant_threshold"] = args.stagnant_threshold
        if args.pixel_noise is not None:
            state["pixel_noise"] = args.pixel_noise

    if args.new_run or "gamma" not in state:
        state["gamma"] = args.gamma if args.gamma is not None else 1.0
    elif args.gamma is not None:
        state["gamma"] = args.gamma

    ambient = bool(state.get("ambient_flicker", False))
    stagnant_pct = float(state.get("stagnant_threshold", 2.5 if ambient else 0.75))
    pixel_noise = int(state.get("pixel_noise", 26 if ambient else 12))
    gamma = float(state.get("gamma", 1.0))

    segments, warnings = parse_n64_script(args.actions)
    total_frames = sum(s.frames for s in segments)

    if segments:
        resp = send_bridge_command("STEP", segments=segments, samples=4)
    else:
        resp = send_bridge_command("CAPTURE", samples=0)

    emu_start = int(resp.get("START_FRAME", "0"))
    emu_end = int(resp.get("END_FRAME", "0"))
    sample_count = int(resp.get("SAMPLES", "0"))

    with Image.open(FINAL_PNG) as im:
        curr_img = im.convert("RGB")
    prev_img = Image.open(FRAME_PREV).convert("RGB") if (FRAME_PREV.exists() and not args.new_run) else None

    delta, new_hashes = vision_delta.analyze_frame_delta(
        prev_img,
        curr_img,
        prev_stagnant_turns=state["stagnant_turns"],
        recent_hashes=state["recent_hashes"],
        stagnant_threshold_pct=stagnant_pct,
        pixel_diff_threshold=pixel_noise,
        subtle_hud=not ambient,
        ambient_hash_max=6 if ambient else None,
    )

    save_png_atomic(curr_img, FRAME_OUT)
    save_png_atomic(curr_img, FRAME_PREV)

    saved_names = [FRAME_OUT.name]

    strip_img = build_filmstrip(sample_count, total_frames)
    if strip_img is not None:
        save_png_atomic(strip_img, FRAME_STRIP)
        saved_names.append(FRAME_STRIP.name)

    if gamma > 1.01:
        save_png_atomic(apply_gamma(curr_img, gamma), FRAME_BRIGHT)
        saved_names.append(FRAME_BRIGHT.name)

    video_start = state["video_frames"]
    video_end = video_start + max(0, emu_end - emu_start)

    state["turn"] += 1
    state["stagnant_turns"] = delta.stagnant_turns
    state["recent_hashes"] = new_hashes
    state["video_frames"] = video_end
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")

    labels = [s.label() for s in segments] or ["capture"]
    with Path(state["log_path"]).open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "turn": state["turn"],
                    "mode": "n64_vision",
                    "run_name": state["run_name"],
                    "actions": labels,
                    "frames_stepped": total_frames,
                    "emu_start_frame": emu_start,
                    "emu_end_frame": emu_end,
                    "video_start_frame": video_start,
                    "video_end_frame": video_end,
                    "vis_diff_pct": delta.diff_pct,
                    "vis_region": delta.region,
                    "vis_stagnant_turns": delta.stagnant_turns,
                    "vis_oscillation": delta.is_oscillating,
                }
            )
            + "\n"
        )

    print(
        f"[N64 | Turn {state['turn']} | +{total_frames}f | vid {video_start}->{video_end}] "
        f"Executed: {labels} | Saved: {', '.join(saved_names)}"
    )
    for w in warnings:
        print(f"[WARNING] {w}")
    print(delta.format_line())


if __name__ == "__main__":
    main()