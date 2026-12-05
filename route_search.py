"""Find directed itineraries in the published reference network."""

from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone


YAKUTSK_TIME = timezone(timedelta(hours=9), "Якутск")


def reference_date() -> date:
    return datetime.now(YAKUTSK_TIME).date()


def dated_connections(network: dict, day: date) -> list[dict]:
    """Include published evidence as of the reference date; keep unverified status explicit."""
    stamp = day.isoformat()
    sources = {source["id"]: source for source in network["sources"]}
    known = {
        key for key, source in sources.items()
        if all(not source.get(field) or source[field] <= stamp for field in ("published_at", "effective_from"))
    }
    connections = []
    for route in network["routes"]:
        evidence = [key for key in route["source_ids"] if key in known]
        if route["evidence"] == "candidate" or not evidence:
            continue
        notices = [item for item in route.get("notices", [])
                   if item["source_id"] in known and item["known_on"] <= stamp and item["starts_on"] <= stamp]
        active = max(
            (item for item in notices if stamp <= item["ends_on"]),
            key=lambda item: (item["status"] == "closed", item["starts_on"], item["known_on"]),
            default=None,
        )
        latest = active or max(notices, key=lambda item: (item["starts_on"], item["known_on"]), default=None)
        connections.append({**route, "source_ids": evidence, "availability": active["status"] if active else "unknown",
                            "latest_notice": latest})
    return connections


def find_paths(
    network: dict, origin: str, destination: str, modes: set[str], day: date, *, limit: int,
) -> dict:
    outgoing = defaultdict(list)
    for route in dated_connections(network, day):
        if route["mode"] in modes and route["availability"] != "closed":
            stops = frozenset([*route.get("via_point_ids", []), route["destination"]])
            outgoing[route["origin"]].append((route, stops))

    def can_reach(start: str, visited: frozenset[str]) -> bool:
        pending = [start]
        seen = {start}
        while pending:
            point = pending.pop()
            if point == destination:
                return True
            for route, stops in outgoing[point]:
                end = route["destination"]
                if end not in seen and stops.isdisjoint(visited):
                    pending.append(end)
                    seen.add(end)
        return False

    paths = []
    queue = deque([(origin, frozenset({origin}), [])]) if origin != destination else deque()
    while queue and len(paths) <= limit:
        point, visited, legs = queue.popleft()
        if point == destination:
            paths.append({"legs": legs})
            continue
        for route, stops in outgoing[point]:
            end = route["destination"]
            used = visited | stops
            if stops.isdisjoint(visited) and can_reach(end, used):
                queue.append((end, used, [*legs, route]))
    return {"as_of": day.isoformat(), "paths": paths[:limit], "truncated": len(paths) > limit}
