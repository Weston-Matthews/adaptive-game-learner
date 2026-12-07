"""Action grammar parser for timed N64 digital & analog holds."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re

DEFAULT_HOLD_FRAMES = 12   # ~0.20s at 60 VI/s; reliable tap for 30/20 FPS N64 titles
MAX_SEGMENT_FRAMES = 180   # 3.0s cap per segment
MAX_TURN_FRAMES = 300      # 5.0s cap per turn
ANALOG_FULL_MAG = 100      # Clean full-tilt magnitude (avoids -128 wrap quirks)

# Exact BizHawk N64 Player 1 button labels
BUTTON_ALIASES: dict[str, str] = {
    "up": "DPad U", "d_up": "DPad U", "dup": "DPad U",
    "down": "DPad D", "d_down": "DPad D", "ddown": "DPad D",
    "left": "DPad L", "d_left": "DPad L", "dleft": "DPad L",
    "right": "DPad R", "d_right": "DPad R", "dright": "DPad R",
    "a": "A",
    "b": "B",
    "z": "Z",
    "l": "L",
    "r": "R",
    "start": "Start",
    "c_up": "C Up", "cup": "C Up", "cu": "C Up",
    "c_down": "C Down", "cdown": "C Down", "cd": "C Down",
    "c_left": "C Left", "cleft": "C Left", "cl": "C Left",
    "c_right": "C Right", "cright": "C Right", "cr": "C Right",
}

CARDINAL_ANGLES: dict[str, float] = {
    "up": 0.0, "n": 0.0, "forward": 0.0,
    "ne": 45.0, "upright": 45.0,
    "right": 90.0, "e": 90.0,
    "se": 135.0, "downright": 135.0,
    "down": 180.0, "s": 180.0, "back": 180.0,
    "sw": 225.0, "downleft": 225.0,
    "left": 270.0, "w": 270.0,
    "nw": 315.0, "upleft": 315.0,
}

STICK_RE = re.compile(r"^stick\(\s*([^,\)]+?)(?:\s*,\s*([^\)]+?))?\s*\)$", re.IGNORECASE)
XY_RE = re.compile(r"^xy\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)$", re.IGNORECASE)


@dataclass
class ActionSegment:
    frames: int
    buttons: list[str]
    stick_x: int = 0
    stick_y: int = 0
    raw: str = ""

    def to_bridge_line(self) -> str:
        btns = ",".join(self.buttons) if self.buttons else "NONE"
        return f"SEG {self.frames} {self.stick_x} {self.stick_y} {btns}"

    def label(self) -> str:
        parts = list(self.buttons)
        if self.stick_x or self.stick_y:
            parts.append(f"stick({self.stick_x},{self.stick_y})")
        action_str = "+".join(parts) if parts else "wait"
        return f"{action_str}:{self.frames}f"


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, val))


def _parse_stick_polar(angle_raw: str, mag_raw: str | None) -> tuple[int, int]:
    key = angle_raw.strip().lower().replace("deg", "").replace("°", "")
    if key in CARDINAL_ANGLES:
        deg = CARDINAL_ANGLES[key]
    else:
        deg = float(key)

    pct = 1.0
    if mag_raw is not None:
        m = mag_raw.strip().rstrip("%")
        val = float(m)
        pct = val / 100.0 if val > 1.0 else val
        pct = max(0.0, min(1.0, pct))

    rad = math.radians(deg)
    # 0 deg = straight up (+Y), 90 deg = right (+X)
    sx = _clamp(int(round(ANALOG_FULL_MAG * pct * math.sin(rad))), -127, 127)
    sy = _clamp(int(round(ANALOG_FULL_MAG * pct * math.cos(rad))), -127, 127)
    return sx, sy


def parse_n64_script(script: str) -> tuple[list[ActionSegment], list[str]]:
    """Parse semicolon-separated N64 timed holds.

    Examples:
      "right:30; right+a:15; wait:8; b:20"
      "stick(0,100)+a:20; z+stick(90deg,80%):25; c_left:8"
      "a:10 x3"  (shorthand repeats with automatic 6-frame release gap)
    """
    segments: list[ActionSegment] = []
    warnings: list[str] = []
    total_frames = 0

    for raw_item in script.split(";"):
        item = raw_item.strip()
        if not item:
            continue

        # Support optional repeat suffix like "a:10 x3"
        repeat = 1
        rep_match = re.search(r"\s+x(\d+)$", item, re.IGNORECASE)
        if rep_match:
            repeat = _clamp(int(rep_match.group(1)), 1, 15)
            item = item[: rep_match.start()].strip()

        # Optional frame duration ":N"
        frames = DEFAULT_HOLD_FRAMES
        if ":" in item:
            body, dur_str = item.rsplit(":", 1)
            body = body.strip()
            try:
                frames = _clamp(int(dur_str.strip()), 1, MAX_SEGMENT_FRAMES)
            except ValueError:
                warnings.append(f"Invalid duration in '{raw_item}', using {DEFAULT_HOLD_FRAMES}f")
        else:
            body = item

        buttons: list[str] = []
        sx, sy = 0, 0

        if body.lower() not in ("wait", "release", "noop", "idle"):
            for token in body.split("+"):
                tok = token.strip()
                if not tok:
                    continue
                low = tok.lower()
                if low in BUTTON_ALIASES:
                    bname = BUTTON_ALIASES[low]
                    if bname not in buttons:
                        buttons.append(bname)
                elif m := STICK_RE.match(tok):
                    try:
                        sx, sy = _parse_stick_polar(m.group(1), m.group(2))
                    except ValueError:
                        warnings.append(f"Invalid stick syntax '{tok}'")
                elif m := XY_RE.match(tok):
                    sx = _clamp(int(m.group(1)), -127, 127)
                    sy = _clamp(int(m.group(2)), -127, 127)
                else:
                    warnings.append(f"Unknown N64 token '{tok}' in '{raw_item}'")

        for r in range(repeat):
            if total_frames >= MAX_TURN_FRAMES:
                warnings.append(f"Truncated remaining inputs at {MAX_TURN_FRAMES}f turn cap")
                return segments, warnings

            alloc = min(frames, MAX_TURN_FRAMES - total_frames)
            segments.append(
                ActionSegment(frames=alloc, buttons=list(buttons), stick_x=sx, stick_y=sy, raw=raw_item)
            )
            total_frames += alloc

            # Insert a 6-frame neutral release between repeated button taps
            if r < repeat - 1 and (buttons or sx or sy) and total_frames < MAX_TURN_FRAMES:
                gap = min(6, MAX_TURN_FRAMES - total_frames)
                segments.append(ActionSegment(frames=gap, buttons=[], stick_x=0, stick_y=0, raw="release"))
                total_frames += gap

    return segments, warnings