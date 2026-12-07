"""Pure-vision state delta & stuck/oscillation detector (Phase 2B).

Uses only Pillow + Python stdlib (zero RAM telemetry, game-agnostic).
Computes frame-to-frame pixel change percentage, changed bounding-box region,
256-bit perceptual dHash for A<->B oscillation detection, and uniform-frame
transition detection (blackout/whiteout fades & battle flashes).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from PIL import Image, ImageChops, ImageStat

ANALYSIS_SIZE = (160, 144)  # Native Game Boy resolution; fast & exact
PIXEL_DIFF_THRESHOLD = 12   # Ignore minor compression/anti-aliasing noise (0-255)
STAGNANT_PCT_THRESHOLD = 0.50  # <0.5% changed (e.g. wall bump or blinking arrow)
UPPER_HUD_CUTOFF = 0.67        # Top 67% of screen (above 48px RPG dialogue box)
SUBTLE_HUD_MIN_PCT = 0.03      # >=0.03% (~7+ px at 160x144) catches HP bar ticks
OSCILLATION_HAMMING_MAX = 4    # <=4 / 256 bits (~98.4% identical)
HASH_HISTORY_LIMIT = 8
UNIFORM_STDDEV_THRESHOLD = 4.0


@dataclass
class VisionDeltaReport:
    diff_pct: float
    region: str
    bbox: list[int] | None
    stagnant_turns: int
    is_stagnant: bool
    oscillation_hits: int
    is_oscillating: bool
    frame_hash: str
    is_uniform: bool

    def to_dict(self) -> dict:
        return asdict(self)

    def format_line(self) -> str:
        """Compact single-line visual delta summary for LLM prompts."""
        if self.is_stagnant:
            warn = " -- NO VISUAL DELTA" if self.stagnant_turns >= 3 else ""
            base = (
                f"Visual Delta: {self.diff_pct:.2f}% changed ({self.region}) | "
                f"Stagnant turns: {self.stagnant_turns}{warn}"
            )
        else:
            base = (
                f"Visual Delta: {self.diff_pct:.2f}% changed ({self.region}) | "
                f"Stagnant turns: 0"
            )

        if self.is_oscillating:
            base += (
                f" | OSCILLATION WARNING (frame repeated {self.oscillation_hits}x "
                f"in recent turns -- verify not looping A<->B)"
            )
        return base


def _normalize_for_analysis(img: Image.Image) -> Image.Image:
    rgb = img.convert("RGB")
    if rgb.size == ANALYSIS_SIZE:
        return rgb
    # Preserve crispness if exact integer multiple (e.g. 480x432 -> 160x144)
    if rgb.width % ANALYSIS_SIZE[0] == 0 and rgb.height % ANALYSIS_SIZE[1] == 0:
        return rgb.resize(ANALYSIS_SIZE, Image.Resampling.NEAREST)
    # For arbitrary desktop/emulator resolutions in Phase 3, downscale proportionally
    max_w, max_h = ANALYSIS_SIZE
    scale = min(max_w / rgb.width, max_h / rgb.height, 1.0)
    if scale < 1.0:
        new_size = (max(16, int(rgb.width * scale)), max(16, int(rgb.height * scale)))
        return rgb.resize(new_size, Image.Resampling.BILINEAR)
    return rgb


def compute_dhash_256(img: Image.Image) -> str:
    """Compute a 256-bit (64-hex-char) horizontal gradient perceptual hash."""
    gray = img.convert("L").resize((17, 16), Image.Resampling.BILINEAR)
    pixels = list(gray.getdata())
    bits = 0
    for row in range(16):
        offset = row * 17
        for col in range(16):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return f"{bits:064x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    if len(h1) != len(h2):
        return 256
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def is_uniform_transition_frame(
    img: Image.Image, stddev_threshold: float = UNIFORM_STDDEV_THRESHOLD
) -> bool:
    """Return True if the frame is nearly solid black/white/single-color (fade/flash)."""
    gray = _normalize_for_analysis(img).convert("L")
    stddev = ImageStat.Stat(gray).stddev[0]
    return stddev < stddev_threshold


def _describe_region(
    bbox: tuple[int, int, int, int] | None, width: int, height: int, diff_pct: float
) -> str:
    if bbox is None or diff_pct < 0.01:
        return "none"

    x0, y0, x1, y1 = bbox
    box_area_pct = ((x1 - x0) * (y1 - y0)) / (width * height) * 100.0
    if box_area_pct >= 65.0 or diff_pct >= 45.0:
        return "full-screen"

    # Common dialogue/HUD bar along the bottom edge (game-agnostic)
    if (y0 / height) >= 0.62 and ((x1 - x0) / width) >= 0.55:
        return "bottom-bar"

    cx = ((x0 + x1) / 2.0) / width
    cy = ((y0 + y1) / 2.0) / height

    vert = "top" if cy < 0.35 else ("bottom" if cy > 0.65 else "middle")
    horiz = "left" if cx < 0.35 else ("right" if cx > 0.65 else "center")

    if vert == "middle" and horiz == "center":
        return "center"
    return f"{vert}-{horiz}"


def analyze_frame_delta(
    prev_img: Image.Image | None,
    curr_img: Image.Image,
    *,
    prev_stagnant_turns: int = 0,
    recent_hashes: list[str] | None = None,
    stagnant_threshold_pct: float = STAGNANT_PCT_THRESHOLD,
    pixel_diff_threshold: int = PIXEL_DIFF_THRESHOLD,
    subtle_hud: bool = True,
    ambient_hash_max: int | None = None,
) -> tuple[VisionDeltaReport, list[str]]:
    """Compare prev_img and curr_img, returning (report, updated_recent_hashes)."""
    history = list(recent_hashes or [])
    curr_norm = _normalize_for_analysis(curr_img)
    curr_hash = compute_dhash_256(curr_norm)
    uniform = is_uniform_transition_frame(curr_norm)

    if prev_img is None:
        updated_history = (history + [curr_hash])[-HASH_HISTORY_LIMIT:]
        report = VisionDeltaReport(
            diff_pct=100.0,
            region="initial-frame",
            bbox=[0, 0, curr_norm.width, curr_norm.height],
            stagnant_turns=0,
            is_stagnant=False,
            oscillation_hits=0,
            is_oscillating=False,
            frame_hash=curr_hash,
            is_uniform=uniform,
        )
        return report, updated_history

    prev_norm = _normalize_for_analysis(prev_img)
    if prev_norm.size != curr_norm.size:
        prev_norm = prev_norm.resize(curr_norm.size, Image.Resampling.BILINEAR)

    diff_rgb = ImageChops.difference(prev_norm, curr_norm)
    r, g, b = diff_rgb.split()
    max_diff = ImageChops.lighter(ImageChops.lighter(r, g), b)
    mask = max_diff.point(lambda p: 255 if p >= pixel_diff_threshold else 0)

    total_pixels = curr_norm.width * curr_norm.height
    changed_pixels = mask.histogram()[255]
    diff_pct = round((changed_pixels / total_pixels) * 100.0, 2)
    bbox = mask.getbbox()
    region = _describe_region(bbox, curr_norm.width, curr_norm.height, diff_pct)

    # Catch tiny battle HP-bar ticks in the upper viewport while ignoring bottom dialogue arrows
    is_subtle_hud = False
    if subtle_hud:
        cutoff_y = int(curr_norm.height * UPPER_HUD_CUTOFF)
        upper_changed = mask.crop((0, 0, curr_norm.width, cutoff_y)).histogram()[255]
        upper_pct = (upper_changed / total_pixels) * 100.0
        is_subtle_hud = (diff_pct < stagnant_threshold_pct) and (upper_pct >= SUBTLE_HUD_MIN_PCT)
        if is_subtle_hud:
            region = f"subtle-hud ({upper_changed}px)"

    # Perceptual dHash guard for animated candlelight / dust motes
    is_ambient_static = False
    if ambient_hash_max is not None and history:
        prev_dist = hamming_distance_hex(curr_hash, history[-1])
        if prev_dist <= ambient_hash_max and diff_pct < (stagnant_threshold_pct * 3.0):
            is_ambient_static = True
            region = f"ambient-flicker (dHash={prev_dist})"

    is_stagnant = ((diff_pct < stagnant_threshold_pct) and not is_subtle_hud) or is_ambient_static
    stagnant_turns = (prev_stagnant_turns + 1) if is_stagnant else 0

    # Oscillation check: frame changed from t-1, yet matches an earlier frame (t-2..t-6)
    # Skip on subtle-hud ticks so battle HP-bar shifts do not trigger false oscillation warnings.
    oscillation_hits = 0
    if not is_stagnant and not is_subtle_hud and len(history) >= 2:
        earlier_frames = history[:-1]  # Exclude immediate previous frame
        for past_hash in earlier_frames:
            if hamming_distance_hex(curr_hash, past_hash) <= OSCILLATION_HAMMING_MAX:
                oscillation_hits += 1

    # Require seeing the returned state at least once before in non-adjacent history,
    # and check if the previous turn also matched an earlier state (A->B->A->B) OR >=2 hits
    is_oscillating = oscillation_hits >= 2 or (
        oscillation_hits == 1
        and len(history) >= 3
        and hamming_distance_hex(history[-1], history[-3]) <= OSCILLATION_HAMMING_MAX
    )

    updated_history = (history + [curr_hash])[-HASH_HISTORY_LIMIT:]
    report = VisionDeltaReport(
        diff_pct=diff_pct,
        region=region,
        bbox=list(bbox) if bbox else None,
        stagnant_turns=stagnant_turns,
        is_stagnant=is_stagnant,
        oscillation_hits=oscillation_hits,
        is_oscillating=is_oscillating,
        frame_hash=curr_hash,
        is_uniform=uniform,
    )
    return report, updated_history


def load_image_if_exists(path: str | Path) -> Image.Image | None:
    p = Path(path)
    if not p.exists():
        return None
    with Image.open(p) as im:
        return im.convert("RGB")
