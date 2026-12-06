# adapters/base.py

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from PIL import Image


@dataclass
class ActionOutcome:
    executed: list[str] = field(default_factory=list)
    cursor_events: list[str] = field(default_factory=list)
    last_point_norm: tuple[int, int] | None = None
    notes: list[str] = field(default_factory=list)


class GameAdapter(ABC):
    """Input-agnostic interface for emulators, desktop windows, and browsers."""

    @abstractmethod
    def capture(self) -> Image.Image:
        """Return the current game viewport as an RGB PIL Image."""

    @abstractmethod
    def execute(self, commands: list[str]) -> ActionOutcome:
        """Execute a sequence of normalized action commands."""

    @abstractmethod
    def viewport_size(self) -> tuple[int, int]:
        """Return (width, height) of the active game client area in pixels."""