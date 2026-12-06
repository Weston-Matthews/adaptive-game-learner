from pyboy import PyBoy

# Standard Pokemon Red (USA) WRAM addresses
ADDR_IN_BATTLE = 0xD057
ADDR_PARTY_COUNT = 0xD163
ADDR_PARTY_DATA = 0xD16B  # 44 bytes (0x2C) per Pokemon
ADDR_MONEY_BCD = 0xD347   # 3 bytes, Binary-Coded Decimal
ADDR_BADGES = 0xD356      # Bitmask (1 bit per badge)
ADDR_MAP_ID = 0xD35E
ADDR_PLAYER_Y = 0xD361
ADDR_PLAYER_X = 0xD362


def _read_u16_be(mem, addr: int) -> int:
    return (mem[addr] << 8) | mem[addr + 1]


def _read_u24_be(mem, addr: int) -> int:
    return (mem[addr] << 16) | (mem[addr + 1] << 8) | mem[addr + 2]


def _read_bcd_money(mem, addr: int) -> int:
    total = 0
    for i in range(3):
        byte = mem[addr + i]
        total = total * 100 + ((byte >> 4) * 10) + (byte & 0x0F)
    return total


def read_pokemon_red_state(pyboy: PyBoy) -> dict:
    mem = pyboy.memory
    party_count = min(mem[ADDR_PARTY_COUNT], 6)
    party = []

    for i in range(party_count):
        base = ADDR_PARTY_DATA + (i * 44)
        party.append({
            "slot": i + 1,
            "level": mem[base + 0x21],
            "hp": _read_u16_be(mem, base + 0x01),
            "max_hp": _read_u16_be(mem, base + 0x22),
            "xp": _read_u24_be(mem, base + 0x0E),
        })

    battle_flag = mem[ADDR_IN_BATTLE]
    mode = {0: "Overworld/Menu", 1: "Wild Battle", 2: "Trainer Battle"}.get(
        battle_flag, f"Battle({battle_flag})"
    )

    return {
        "map_id": mem[ADDR_MAP_ID],
        "x": mem[ADDR_PLAYER_X],
        "y": mem[ADDR_PLAYER_Y],
        "mode": mode,
        "badges": bin(mem[ADDR_BADGES]).count("1"),
        "money": _read_bcd_money(mem, ADDR_MONEY_BCD),
        "party": party,
        "total_xp": sum(p["xp"] for p in party),
    }


class DeltaTracker:
    def __init__(self):
        self.prev: dict | None = None
        self.no_delta_turns = 0

    def format_telemetry(self, state: dict) -> str:
        changes = []
        if self.prev is not None:
            if state["map_id"] != self.prev["map_id"]:
                changes.append(f"Map {self.prev['map_id']} -> {state['map_id']}")
            if (state["x"], state["y"]) != (self.prev["x"], self.prev["y"]):
                changes.append(
                    f"Pos ({self.prev['x']},{self.prev['y']}) -> ({state['x']},{state['y']})"
                )
            if state["total_xp"] != self.prev["total_xp"]:
                changes.append(f"XP +{state['total_xp'] - self.prev['total_xp']}")
            if state["money"] != self.prev["money"]:
                changes.append(f"Money {self.prev['money']} -> {state['money']}")
            if state["badges"] != self.prev["badges"]:
                changes.append(f"Badges {self.prev['badges']} -> {state['badges']}")
            if state["mode"] != self.prev["mode"]:
                changes.append(f"Mode {self.prev['mode']} -> {state['mode']}")

            if changes:
                self.no_delta_turns = 0
            else:
                self.no_delta_turns += 1

        self.prev = state

        party_str = (
            ", ".join(
                f"Slot {p['slot']}: Lv{p['level']} HP {p['hp']}/{p['max_hp']} (XP {p['xp']})"
                for p in state["party"]
            )
            or "None"
        )
        delta_str = ", ".join(changes) if changes else f"NO STATE DELTA ({self.no_delta_turns} turns)"

        return (
            "--- OPTIONAL TEST TELEMETRY (RAM) ---\n"
            f"- Mode: {state['mode']} | Map ID: {state['map_id']} | Coords: ({state['x']}, {state['y']})\n"
            f"- Badges: {state['badges']} | Money: ${state['money']}\n"
            f"- Party: {party_str}\n"
            f"- Delta Since Last Turn: {delta_str}\n"
        )
