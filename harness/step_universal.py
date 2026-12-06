# harness/step_universal.py

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

from PIL import Image, ImageDraw

from adapters.desktop.windows_desktop import WindowsDesktopAdapter, list_visible_windows
from harness import vision_delta

STATE_FILE = Path(".universal_state.json")
FRAME_RAW = Path("frame.png")
FRAME_GRID = Path("frame_grid.png")
FRAME_PREV = Path("prev_desktop_frame.png")
FRAME_ZOOM = Path("frame_zoom.png")
LOGS_DIR = Path("logs")


def save_png_atomic(img: Image.Image, path: Path) -> None:
    tmp = path.with_suffix(".tmp.png")
    img.save(tmp, format="PNG")
    os.replace(tmp, path)


def draw_grid_overlay(
    img: Image.Image,
    last_point: tuple[int, int] | None = None,
    x_range: tuple[int, int] = (0, 1000),
    y_range: tuple[int, int] = (0, 1000),
    major_step: int = 100,
) -> Image.Image:
    out = img.convert("RGBA")
    overlay = Image.new("RGBA", out.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = out.size
    x0, x1 = x_range
    y0, y1 = y_range

    def nx_to_px(nx: float) -> int:
        return int(round(((nx - x0) / max(1, (x1 - x0))) * (w - 1)))

    def ny_to_px(ny: float) -> int:
        return int(round(((ny - y0) / max(1, (y1 - y0))) * (h - 1)))

    minor_step = max(10, major_step // 2)
    start_x = (x0 // minor_step) * minor_step
    for gx in range(start_x, x1 + 1, minor_step):
        if gx < x0:
            continue
        px = nx_to_px(gx)
        is_major = (gx % major_step == 0)
        color = (0, 255, 255, 115) if is_major else (255, 255, 255, 45)
        draw.line([(px, 0), (px, h)], fill=color, width=1)
        if is_major and x0 < gx < x1:
            label = str(gx)
            draw.rectangle([px - 14, 2, px + 14, 15], fill=(0, 0, 0, 185))
            draw.text((px - 11, 3), label, fill=(0, 255, 255, 255))

    start_y = (y0 // minor_step) * minor_step
    for gy in range(start_y, y1 + 1, minor_step):
        if gy < y0:
            continue
        py = ny_to_px(gy)
        is_major = (gy % major_step == 0)
        color = (0, 255, 255, 115) if is_major else (255, 255, 255, 45)
        draw.line([(0, py), (w, py)], fill=color, width=1)
        if is_major and y0 < gy < y1:
            label = str(gy)
            draw.rectangle([2, py - 7, 30, py + 7], fill=(0, 0, 0, 185))
            draw.text((4, py - 6), label, fill=(0, 255, 255, 255))

    if last_point is not None:
        lx, ly = last_point
        if x0 <= lx <= x1 and y0 <= ly <= y1:
            px, py = nx_to_px(lx), ny_to_px(ly)
            r = 10
            draw.ellipse([px - r, py - r, px + r, py + r], outline=(255, 50, 50, 240), width=2)
            draw.line([(px - r - 4, py), (px + r + 4, py)], fill=(255, 50, 50, 240), width=2)
            draw.line([(px, py - r - 4), (px, py + r + 4)], fill=(255, 50, 50, 240), width=2)

    return Image.alpha_composite(out, overlay).convert("RGB")


def save_zoom_crop(img: Image.Image, coords: list[int]) -> None:
    x1, y1, x2, y2 = coords
    x1, x2 = max(0, min(x1, x2)), min(1000, max(x1, x2))
    y1, y2 = max(0, min(y1, y2)), min(1000, max(y1, y2))
    w, h = img.size
    box = (
        int((x1 / 1000.0) * w),
        int((y1 / 1000.0) * h),
        max(int((x2 / 1000.0) * w), int((x1 / 1000.0) * w) + 10),
        max(int((y2 / 1000.0) * h), int((y1 / 1000.0) * h) + 10),
    )
    crop = img.crop(box)
    # Upscale small crops for crisp inspection
    if crop.width < 600:
        scale = 600 / crop.width
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.BICUBIC)
    span = max(x2 - x1, y2 - y1)
    step = 20 if span <= 200 else 50
    gridded = draw_grid_overlay(crop, x_range=(x1, x2), y_range=(y1, y2), major_step=step)
    save_png_atomic(gridded, FRAME_ZOOM)


def load_state(new_run: bool, run_name: str, window_query: str) -> dict:
    if not new_run and STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    LOGS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in run_name)
    return {
        "turn": 0,
        "window_query": window_query,
        "log_path": str(LOGS_DIR / f"{stamp}_desktop_{safe_name}.jsonl"),
        "stagnant_turns": 0,
        "recent_hashes": [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Universal Desktop Game Stepper (Phase 3A)")
    parser.add_argument(
        "actions",
        nargs="?",
        default="",
        help='Semicolon-separated actions: "click 520 380; wait 0.6; hover 920 150"',
    )
    parser.add_argument("--window", default="Submachine", help="Substring of game window title")
    parser.add_argument("--list-windows", action="store_true", help="List visible window titles and exit")
    parser.add_argument("--zoom", nargs=4, type=int, metavar=("X1", "Y1", "X2", "Y2"), help="Save zoomed crop with 0..1000 grid")
    parser.add_argument("--settle", type=float, default=0.45, help="Wait seconds after each click/drag")
    parser.add_argument("--new-run", action="store_true", help="Start a fresh turn counter and JSONL log")
    parser.add_argument("--run-name", default="submachine0", help="Tag for the JSONL log file")
    args = parser.parse_args()

    if args.list_windows:
        for hwnd, title in list_visible_windows():
            print(f"[{hwnd}] {title}")
        return

    state = load_state(args.new_run, args.run_name, args.window)
    adapter = WindowsDesktopAdapter(args.window, settle_s=args.settle)

    # Optional zoom-only inspection (does not advance turn count or send input)
    if args.zoom and not args.actions.strip():
        img = adapter.capture()
        save_zoom_crop(img, args.zoom)
        print(f"[Zoom] Saved {FRAME_ZOOM} for region {args.zoom} (window: '{adapter.window_title}')")
        return

    commands = [c.strip() for c in args.actions.split(";") if c.strip()]
    outcome = adapter.execute(commands)

    curr_img = adapter.capture()
    prev_img = Image.open(FRAME_PREV).convert("RGB") if (FRAME_PREV.exists() and not args.new_run) else None

    # Use a finer 0.15% threshold so small puzzle switches/inventory items count as progress
    delta, new_hashes = vision_delta.analyze_frame_delta(
        prev_img,
        curr_img,
        prev_stagnant_turns=state["stagnant_turns"],
        recent_hashes=state["recent_hashes"],
        stagnant_threshold_pct=0.15,
    )

    save_png_atomic(curr_img, FRAME_RAW)
    save_png_atomic(curr_img, FRAME_PREV)
    save_png_atomic(draw_grid_overlay(curr_img, last_point=outcome.last_point_norm), FRAME_GRID)
    if args.zoom:
        save_zoom_crop(curr_img, args.zoom)

    state["turn"] += 1
    state["stagnant_turns"] = delta.stagnant_turns
    state["recent_hashes"] = new_hashes
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")

    with Path(state["log_path"]).open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "turn": state["turn"],
                    "mode": "desktop_vision",
                    "window": adapter.window_title,
                    "actions": outcome.executed,
                    "cursor_events": outcome.cursor_events,
                    "vis_diff_pct": delta.diff_pct,
                    "vis_region": delta.region,
                    "vis_stagnant_turns": delta.stagnant_turns,
                    "vis_oscillation": delta.is_oscillating,
                }
            )
            + "\n"
        )

    w, h = adapter.viewport_size()
    print(f"[Desktop | Turn {state['turn']} | {w}x{h}] Executed: {outcome.executed or ['capture']} | Saved: {FRAME_GRID}")
    if outcome.cursor_events:
        print(f"Cursor Feedback: {', '.join(outcome.cursor_events)}")
    for note in outcome.notes:
        print(f"[WARNING] {note}")
    print(delta.format_line())


if __name__ == "__main__":
    main()