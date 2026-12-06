"""Structured Spatial Graph Manager & Pathfinder (Phase 2C).

Manages `memory/world_map.json` using only the Python standard library.
Game-agnostic and vision-only compatible: nodes use semantic IDs plus optional
aliases / emulator map_ids, edges support one-way costs (e.g. ledges), lock
conditions, and confirmed FAST-path input recipes.

Pathfinding algorithms supported:
  - astar    : Weighted shortest path using Euclidean `region_pos` heuristic
               (admissible when edge cost >= geometric distance; cleanly
               degrades to Dijkstra if `region_pos` is absent).
  - dijkstra : Optimal weighted shortest path (default).
  - bfs      : Minimum-hop unweighted shortest path.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import re
import sys
from collections import deque
from pathlib import Path

DEFAULT_MAP_PATH = Path("memory") / "world_map.json"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def load_world(path: Path) -> dict:
    if not path.exists():
        return {
            "schema_version": 1,
            "game": "Unknown",
            "nodes": {},
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_world(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def resolve_node_id(world: dict, query: str) -> str:
    """Resolve a node by exact ID, alias, map_id (e.g. '42' or 'Map 42'), or name."""
    nodes = world.get("nodes", {})
    if query in nodes:
        return query

    q_low = query.strip().lower()
    q_slug = _slug(query)

    # Check exact map_id match ("42" or "map 42" or "map_42")
    map_num_match = re.match(r"^(?:map[\s_-]*)?(\d+)$", q_low)
    if map_num_match:
        target_map_id = int(map_num_match.group(1))
        for nid, node in nodes.items():
            if node.get("map_id") == target_map_id:
                return nid

    # Exact alias or name match
    for nid, node in nodes.items():
        if _slug(nid) == q_slug or _slug(node.get("name", "")) == q_slug:
            return nid
        for alias in node.get("aliases", []):
            if alias.strip().lower() == q_low or _slug(alias) == q_slug:
                return nid

    # Substring fallback (only if unambiguous)
    matches = []
    for nid, node in nodes.items():
        haystack = " ".join([nid, node.get("name", ""), *node.get("aliases", [])]).lower()
        if q_low in haystack:
            matches.append(nid)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise KeyError(f"Ambiguous location '{query}'; matches: {', '.join(matches)}")
    raise KeyError(f"Unknown location '{query}'. Run `python -m harness.nav_tool list` to see known nodes.")


def _heuristic(world: dict, a_id: str, b_id: str) -> float:
    a_pos = world["nodes"].get(a_id, {}).get("region_pos")
    b_pos = world["nodes"].get(b_id, {}).get("region_pos")
    if a_pos and b_pos and len(a_pos) == 2 and len(b_pos) == 2:
        return math.hypot(a_pos[0] - b_pos[0], a_pos[1] - b_pos[1])
    return 0.0


def _active_edges(node: dict, include_blocked: bool) -> list[dict]:
    edges = node.get("edges", [])
    if include_blocked:
        return edges
    return [e for e in edges if not e.get("blocked", False)]


def find_path(
    world: dict,
    start_id: str,
    goal_id: str,
    *,
    algo: str = "dijkstra",
    include_blocked: bool = False,
) -> tuple[list[tuple[str, dict]], float] | None:
    """Return ([(from_node, edge_dict), ...], total_cost) or None if unreachable."""
    if start_id == goal_id:
        return [], 0.0

    nodes = world.get("nodes", {})

    if algo == "bfs":
        visited = {start_id}
        queue: deque[tuple[str, list[tuple[str, dict]]]] = deque([(start_id, [])])
        while queue:
            curr, path = queue.popleft()
            for edge in _active_edges(nodes.get(curr, {}), include_blocked):
                nxt = edge["to"]
                if nxt not in nodes or nxt in visited:
                    continue
                next_path = path + [(curr, edge)]
                if nxt == goal_id:
                    total_cost = sum(float(e.get("cost", 1)) for _, e in next_path)
                    return next_path, total_cost
                visited.add(nxt)
                queue.append((nxt, next_path))
        return None

    # Dijkstra (h=0) or A* (h=Euclidean on region_pos)
    use_astar = algo == "astar"
    pq: list[tuple[float, float, int, str]] = []
    counter = 0
    g_score: dict[str, float] = {start_id: 0.0}
    came_from: dict[str, tuple[str, dict]] = {}
    heapq.heappush(pq, (0.0, 0.0, counter, start_id))

    while pq:
        _, curr_g, _, curr = heapq.heappop(pq)
        if curr_g > g_score.get(curr, float("inf")):
            continue
        if curr == goal_id:
            steps: list[tuple[str, dict]] = []
            node_cursor = goal_id
            while node_cursor in came_from:
                prev_node, edge = came_from[node_cursor]
                steps.append((prev_node, edge))
                node_cursor = prev_node
            steps.reverse()
            return steps, curr_g

        for edge in _active_edges(nodes.get(curr, {}), include_blocked):
            nxt = edge["to"]
            if nxt not in nodes:
                continue
            step_cost = max(0.1, float(edge.get("cost", 1.0)))
            tentative_g = curr_g + step_cost
            if tentative_g < g_score.get(nxt, float("inf")):
                g_score[nxt] = tentative_g
                came_from[nxt] = (curr, edge)
                h = _heuristic(world, nxt, goal_id) if use_astar else 0.0
                counter += 1
                heapq.heappush(pq, (tentative_g + h, tentative_g, counter, nxt))

    return None


def find_nearest_matching(
    world: dict,
    start_id: str,
    query: str,
    *,
    include_blocked: bool = False,
) -> tuple[str, list[tuple[str, dict]], float] | None:
    """Multi-target Dijkstra from start_id to the nearest node matching POI/tag query."""
    q = query.strip().lower()
    nodes = world.get("nodes", {})

    def node_matches(nid: str, node: dict) -> bool:
        if q in nid.lower() or q in node.get("name", "").lower() or q == node.get("kind", "").lower():
            return True
        for poi in node.get("pois", []):
            if (
                q == poi.get("kind", "").lower()
                or q in poi.get("label", "").lower()
                or q in poi.get("notes", "").lower()
            ):
                return True
        return False

    targets = {nid for nid, n in nodes.items() if node_matches(nid, n)}
    if not targets:
        return None
    if start_id in targets:
        return start_id, [], 0.0

    best_target = None
    best_result = None
    best_cost = float("inf")
    for tid in sorted(targets):
        res = find_path(world, start_id, tid, algo="dijkstra", include_blocked=include_blocked)
        if res is not None:
            steps, cost = res
            if cost < best_cost:
                best_cost = cost
                best_target = tid
                best_result = steps
    if best_target is None or best_result is None:
        return None
    return best_target, best_result, best_cost


def print_route(world: dict, start_id: str, goal_id: str, steps: list[tuple[str, dict]], cost: float, algo: str):
    nodes = world["nodes"]
    s_name = nodes[start_id].get("name", start_id)
    g_name = nodes[goal_id].get("name", goal_id)
    if not steps:
        print(f"Already at {g_name} ({goal_id}).")
        return

    print(f"Route [{algo.upper()}]: {s_name} ({start_id}) -> {g_name} ({goal_id}) | Hops: {len(steps)} | Est. Cost: {cost:.1f}")
    for idx, (frm, edge) in enumerate(steps, 1):
        to_id = edge["to"]
        frm_name = nodes[frm].get("name", frm)
        to_name = nodes[to_id].get("name", to_id)
        blocked_tag = " [BLOCKED]" if edge.get("blocked") else ""
        cond_tag = f" [Cond: {edge['condition']}]" if edge.get("condition") else ""
        print(
            f"  {idx}. {frm_name} ({frm}) -> {to_name} ({to_id}) "
            f"| Exit: {edge.get('exit', '?')} | Cost: {edge.get('cost', 1)}{blocked_tag}{cond_tag}"
        )
        if edge.get("fast_path"):
            print(f"     FAST: {edge['fast_path']}")
        if edge.get("notes"):
            print(f"     Note: {edge['notes']}")


# --- CLI Subcommands ---

def cmd_route(args, world: dict):
    start_id = resolve_node_id(world, args.start)
    goal_id = resolve_node_id(world, args.goal)
    res = find_path(
        world,
        start_id,
        goal_id,
        algo=args.algo,
        include_blocked=args.include_blocked,
    )
    if res is None:
        print(f"No open route from {start_id} to {goal_id}. Try --include-blocked to inspect gated paths.")
        sys.exit(2)
    steps, cost = res
    print_route(world, start_id, goal_id, steps, cost, args.algo)


def cmd_nearest(args, world: dict):
    start_id = resolve_node_id(world, args.start)
    res = find_nearest_matching(world, start_id, args.query, include_blocked=args.include_blocked)
    if res is None:
        print(f"No reachable node matching '{args.query}' from {start_id}.")
        sys.exit(2)
    target_id, steps, cost = res
    print(f"Nearest match for '{args.query}': {world['nodes'][target_id]['name']} ({target_id})")
    print_route(world, start_id, target_id, steps, cost, "dijkstra")


def cmd_show(args, world: dict):
    nid = resolve_node_id(world, args.node)
    n = world["nodes"][nid]
    map_tag = f" | Map ID: {n['map_id']}" if n.get("map_id") is not None else ""
    print(f"{n.get('name', nid)} ({nid}) [{n.get('kind', 'area')}{map_tag}]")
    if n.get("notes"):
        print(f"  Notes: {n['notes']}")
    print("  Exits:")
    for e in n.get("edges", []):
        status = " [BLOCKED]" if e.get("blocked") else ""
        cond = f" [Cond: {e['condition']}]" if e.get("condition") else ""
        print(f"    -> {e['to']} ({e.get('exit', '?')}, cost={e.get('cost', 1)}){status}{cond}")
        if e.get("fast_path"):
            print(f"       FAST: {e['fast_path']}")
    if n.get("pois"):
        print("  POIs:")
        for p in n["pois"]:
            pos = f" @ {p['pos']}" if p.get("pos") else ""
            notes = f" -- {p['notes']}" if p.get("notes") else ""
            print(f"    - [{p.get('kind', 'poi')}/{p.get('status', 'seen')}] {p['label']}{pos}{notes}")
    if n.get("dead_ends"):
        print("  Dead Ends:")
        for d in n["dead_ends"]:
            print(f"    - {d}")
    if n.get("unexplored"):
        print("  Unexplored Leads:")
        for u in n["unexplored"]:
            print(f"    - {u}")


def cmd_list(args, world: dict):
    nodes = world.get("nodes", {})
    print(f"World Map: {world.get('game', 'Unknown')} ({len(nodes)} nodes)")
    for nid, n in nodes.items():
        unexp = n.get("unexplored", [])
        if args.unexplored and not unexp:
            continue
        mid = f"Map {n['map_id']}" if n.get("map_id") is not None else "no-id"
        exits = ", ".join(
            f"{e['to']}{'*' if e.get('blocked') else ''}" for e in n.get("edges", [])
        )
        lead_tag = f" | Unexplored: {len(unexp)}" if unexp else ""
        print(f"  - {nid:<22} ({mid:<6}) -> [{exits}]{lead_tag}")


def cmd_find(args, world: dict):
    q = args.query.strip().lower()
    hits = 0
    for nid, n in world.get("nodes", {}).items():
        matched_lines = []
        if q in nid.lower() or q in n.get("name", "").lower() or q in n.get("notes", "").lower():
            matched_lines.append(f"node ({n.get('kind', 'area')})")
        for p in n.get("pois", []):
            blob = f"{p.get('kind', '')} {p.get('label', '')} {p.get('notes', '')}".lower()
            if q in blob:
                matched_lines.append(f"POI [{p.get('kind')}/{p.get('status')}]: {p.get('label')} ({p.get('notes', '')})")
        for u in n.get("unexplored", []):
            if q in u.lower():
                matched_lines.append(f"unexplored: {u}")
        if matched_lines:
            hits += 1
            print(f"{n.get('name', nid)} ({nid}):")
            for line in matched_lines:
                print(f"  - {line}")
    if not hits:
        print(f"No matches for '{args.query}'.")


def cmd_add_node(args, world: dict, map_path: Path):
    nid = _slug(args.id)
    nodes = world.setdefault("nodes", {})
    existing = nodes.get(nid, {})
    region_pos = existing.get("region_pos")
    if args.region_pos:
        parts = [float(x.strip()) for x in args.region_pos.split(",")]
        if len(parts) != 2:
            raise ValueError("--region-pos must be 'x,y'")
        region_pos = parts

    aliases = list(existing.get("aliases", []))
    if args.alias:
        for a in args.alias:
            if a not in aliases:
                aliases.append(a)

    nodes[nid] = {
        "name": args.name or existing.get("name") or args.id,
        "map_id": args.map_id if args.map_id is not None else existing.get("map_id"),
        "kind": args.kind or existing.get("kind", "area"),
        "aliases": aliases,
        "region_pos": region_pos,
        "visited": True,
        "notes": args.notes if args.notes is not None else existing.get("notes", ""),
        "edges": existing.get("edges", []),
        "pois": existing.get("pois", []),
        "dead_ends": existing.get("dead_ends", []),
        "unexplored": existing.get("unexplored", []),
    }
    save_world(map_path, world)
    print(f"Saved node '{nid}' ({nodes[nid]['name']}).")


def _upsert_edge(node: dict, edge_obj: dict):
    edges = node.setdefault("edges", [])
    for idx, existing in enumerate(edges):
        if existing["to"] == edge_obj["to"] and existing.get("exit") == edge_obj.get("exit"):
            edges[idx] = edge_obj
            return
    # Also replace if same target and only one edge exists between them
    for idx, existing in enumerate(edges):
        if existing["to"] == edge_obj["to"]:
            edges[idx] = edge_obj
            return
    edges.append(edge_obj)


def cmd_add_edge(args, world: dict, map_path: Path):
    frm = resolve_node_id(world, args.frm)
    to = resolve_node_id(world, args.to)
    edge = {
        "to": to,
        "exit": args.exit,
        "cost": args.cost,
        "blocked": args.blocked,
        "condition": args.condition or "",
        "fast_path": args.fast_path or "",
        "notes": args.notes or "",
    }
    _upsert_edge(world["nodes"][frm], edge)
    if args.bidirectional:
        rev_edge = {
            "to": frm,
            "exit": args.reverse_exit or f"return to {frm}",
            "cost": args.reverse_cost if args.reverse_cost is not None else args.cost,
            "blocked": args.blocked,
            "condition": args.condition or "",
            "fast_path": args.reverse_fast_path or "",
            "notes": "",
        }
        _upsert_edge(world["nodes"][to], rev_edge)
    save_world(map_path, world)
    arrow = "<->" if args.bidirectional else "->"
    print(f"Saved edge: {frm} {arrow} {to} (cost={args.cost}).")


def cmd_unlock_edge(args, world: dict, map_path: Path):
    frm = resolve_node_id(world, args.frm)
    to = resolve_node_id(world, args.to)
    changed = 0
    for edge in world["nodes"][frm].get("edges", []):
        if edge["to"] == to:
            edge["blocked"] = False
            if args.note:
                edge["condition"] = ""
                edge["notes"] = args.note
            changed += 1
    if not changed:
        print(f"No edge found from {frm} to {to}.", file=sys.stderr)
        sys.exit(1)
    save_world(map_path, world)
    print(f"Unlocked {changed} edge(s): {frm} -> {to}.")


def cmd_add_poi(args, world: dict, map_path: Path):
    nid = resolve_node_id(world, args.node)
    pois = world["nodes"][nid].setdefault("pois", [])
    poi = {
        "label": args.label,
        "kind": args.kind,
        "pos": args.pos or "",
        "status": args.status,
        "notes": args.notes or "",
    }
    for idx, existing in enumerate(pois):
        if existing["label"].lower() == args.label.lower():
            pois[idx] = poi
            break
    else:
        pois.append(poi)
    save_world(map_path, world)
    print(f"Saved POI '{args.label}' on {nid} [{args.kind}/{args.status}].")


def cmd_mark_unexplored(args, world: dict, map_path: Path):
    nid = resolve_node_id(world, args.node)
    leads = world["nodes"][nid].setdefault("unexplored", [])
    if args.resolved:
        before = len(leads)
        leads[:] = [u for u in leads if args.lead.lower() not in u.lower()]
        removed = before - len(leads)
        save_world(map_path, world)
        print(f"Removed {removed} matching unexplored lead(s) on {nid}.")
    else:
        if args.lead not in leads:
            leads.append(args.lead)
        save_world(map_path, world)
        print(f"Added unexplored lead on {nid}: {args.lead}")


def cmd_validate(args, world: dict):
    nodes = world.get("nodes", {})
    errors = []
    warnings = []
    total_edges = 0
    incoming = {nid: 0 for nid in nodes}
    for nid, n in nodes.items():
        for e in n.get("edges", []):
            total_edges += 1
            tgt = e.get("to")
            if tgt not in nodes:
                errors.append(f"Broken edge: {nid} -> {tgt} (target node does not exist)")
            else:
                incoming[tgt] += 1
            if float(e.get("cost", 1)) <= 0:
                errors.append(f"Non-positive edge cost on {nid} -> {tgt}")
    for nid, deg in incoming.items():
        if deg == 0 and not nodes[nid].get("edges"):
            warnings.append(f"Isolated node: {nid}")

    print(f"Validated {len(nodes)} nodes, {total_edges} directed edges.")
    for w in warnings:
        print(f"  WARN: {w}")
    for err in errors:
        print(f"  ERROR: {err}")
    if errors:
        sys.exit(1)
    print("Graph OK.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 2C Spatial Graph & Pathfinder CLI")
    p.add_argument("--map", default=str(DEFAULT_MAP_PATH), help="Path to world_map.json")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("route", help="Find shortest route between two nodes")
    r.add_argument("start", help="Start node ID, alias, name, or map_id")
    r.add_argument("goal", help="Goal node ID, alias, name, or map_id")
    r.add_argument("--algo", choices=("dijkstra", "astar", "bfs"), default="dijkstra")
    r.add_argument("--include-blocked", action="store_true")

    nr = sub.add_parser("nearest", help="Route to nearest node matching a POI kind or keyword (e.g. healer, shop)")
    nr.add_argument("start")
    nr.add_argument("query")
    nr.add_argument("--include-blocked", action="store_true")

    sh = sub.add_parser("show", help="Show exits, POIs, and unexplored leads for one node")
    sh.add_argument("node")

    ls = sub.add_parser("list", help="List all known map nodes")
    ls.add_argument("--unexplored", action="store_true", help="Only show nodes with unexplored leads")

    fn = sub.add_parser("find", help="Search nodes, POIs, and unexplored leads")
    fn.add_argument("query")

    an = sub.add_parser("add-node", help="Add or update a node")
    an.add_argument("id")
    an.add_argument("--name", default=None)
    an.add_argument("--map-id", type=int, default=None)
    an.add_argument("--kind", default=None)
    an.add_argument("--alias", action="append", default=[])
    an.add_argument("--region-pos", default=None, help="Coarse layout coords 'x,y' for A*")
    an.add_argument("--notes", default=None)

    ae = sub.add_parser("add-edge", help="Add or update a directed (or bidirectional) edge")
    ae.add_argument("frm")
    ae.add_argument("to")
    ae.add_argument("--exit", required=True, help="Exit direction/door description")
    ae.add_argument("--cost", type=float, default=5.0)
    ae.add_argument("--fast-path", default="")
    ae.add_argument("--condition", default="")
    ae.add_argument("--blocked", action="store_true")
    ae.add_argument("--notes", default="")
    ae.add_argument("--bidirectional", action="store_true")
    ae.add_argument("--reverse-exit", default="")
    ae.add_argument("--reverse-cost", type=float, default=None)
    ae.add_argument("--reverse-fast-path", default="")

    ue = sub.add_parser("unlock-edge", help="Mark a previously blocked edge as open")
    ue.add_argument("frm")
    ue.add_argument("to")
    ue.add_argument("--note", default="")

    ap = sub.add_parser("add-poi", help="Add or update a POI on a node")
    ap.add_argument("node")
    ap.add_argument("label")
    ap.add_argument("--kind", default="landmark", help="healer|shop|npc|item|sign|landmark")
    ap.add_argument("--pos", default="")
    ap.add_argument("--status", default="visited", help="visited|unvisited|untalked|taken|unread")
    ap.add_argument("--notes", default="")

    mu = sub.add_parser("mark-unexplored", help="Add or resolve an unexplored lead on a node")
    mu.add_argument("node")
    mu.add_argument("lead")
    mu.add_argument("--resolved", action="store_true")

    sub.add_parser("validate", help="Validate graph integrity")
    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    map_path = Path(args.map)
    world = load_world(map_path)

    try:
        if args.cmd == "route":
            cmd_route(args, world)
        elif args.cmd == "nearest":
            cmd_nearest(args, world)
        elif args.cmd == "show":
            cmd_show(args, world)
        elif args.cmd == "list":
            cmd_list(args, world)
        elif args.cmd == "find":
            cmd_find(args, world)
        elif args.cmd == "add-node":
            cmd_add_node(args, world, map_path)
        elif args.cmd == "add-edge":
            cmd_add_edge(args, world, map_path)
        elif args.cmd == "unlock-edge":
            cmd_unlock_edge(args, world, map_path)
        elif args.cmd == "add-poi":
            cmd_add_poi(args, world, map_path)
        elif args.cmd == "mark-unexplored":
            cmd_mark_unexplored(args, world, map_path)
        elif args.cmd == "validate":
            cmd_validate(args, world)
    except KeyError as e:
        print(f"Error: {e.args[0]}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
