"""Yakutia reference map and the Lower Yana decision-support prototype."""

import json
import os
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from planning.api import router as planning_router
from route_search import dated_connections, find_paths, reference_date

ROOT = Path(__file__).resolve().parent
NETWORK_PATH = ROOT / "data/routes/yakutia.json"


def load_network(path: Path = NETWORK_PATH) -> dict:
    network = json.loads(path.read_text(encoding="utf-8"))
    points = {p["id"]: p for p in network["points"]}
    sources = {s["id"] for s in network["sources"]}
    modes = network["transport_modes"]
    if len(points) != len(network["points"]):
        raise ValueError("Duplicate point IDs")
    routes = network["routes"]
    if len({r["id"] for r in routes}) != len(routes):
        raise ValueError("Duplicate connection IDs")
    for point in points.values():
        if not (-90 <= point["lat"] <= 90 and -180 <= point["lon"] <= 180):
            raise ValueError("Invalid coordinates")
    for route in routes:
        if route["mode"] not in modes:
            raise ValueError("Unknown transport mode")
        if route["evidence"] not in {"documented", "service", "candidate"}:
            raise ValueError("Unknown evidence status")
        if route["origin"] not in points or route["destination"] not in points:
            raise ValueError("Unknown endpoint")
        route_points = [route["origin"], *route.get("via_point_ids", []), route["destination"]]
        if len(set(route_points)) != len(route_points) or not set(route_points) <= points.keys():
            raise ValueError("Invalid intermediate point")
        if not route["source_ids"] or not set(route["source_ids"]) <= sources:
            raise ValueError("Unknown source")
        for notice in route.get("notices", []):
            starts, ends = (date.fromisoformat(notice[key]) for key in ("starts_on", "ends_on"))
            date.fromisoformat(notice["known_on"])
            if (starts > ends or notice["source_id"] not in sources
                    or notice["status"] not in {"open", "closed"} or not notice["text"].strip()):
                raise ValueError("Invalid navigation notice")
        if route["ready_for_optimization"] or route["geometry_kind"] != "schematic_connection":
            raise ValueError("This dataset contains schematic reference connections only")
    return network


def as_geojson(network: dict) -> dict:
    points = {p["id"]: p for p in network["points"]}
    features = []
    for point in points.values():
        features.append({"type": "Feature", "geometry": {
            "type": "Point", "coordinates": [point["lon"], point["lat"]]},
            "properties": {k: v for k, v in point.items() if k not in {"lat", "lon"}}})
    for route in network["routes"]:
        ends = [points[key] for key in [route["origin"], *route.get("via_point_ids", []), route["destination"]]]
        features.append({"type": "Feature", "geometry": {
            "type": "LineString", "coordinates": [[p["lon"], p["lat"]] for p in ends]},
            "properties": {**route, "geometry_notice": network["geometry_notice"]}})
    return {"type": "FeatureCollection", "features": features}


app = FastAPI(title="Северный завоз · Якутия", version="0.2.0")
app.include_router(planning_router)


@app.get("/api/health")
def health():
    network = load_network()
    return {"status": "ok", "points": len(network["points"]), "connections": len(network["routes"])}


@app.get("/api/network")
def get_network():
    return load_network()


@app.get("/api/network/catalog")
def get_route_catalog():
    network = load_network()
    day = reference_date()
    return {
        "as_of": day.isoformat(),
        "points": network["points"],
        "transport_modes": network["transport_modes"],
        "sources": network["sources"],
        "connections": dated_connections(network, day),
    }


@app.get("/api/network/paths")
def get_paths(origin: str, destination: str, mode: list[str] | None = Query(default=None)):
    network = load_network()
    points = {point["id"] for point in network["points"]}
    modes = set(network["transport_modes"]) if mode is None else set(mode)
    if origin not in points or destination not in points:
        raise HTTPException(422, "Выберите оба пункта из справочника.")
    if origin == destination:
        raise HTTPException(422, "Пункты отправления и назначения должны различаться.")
    if not modes <= network["transport_modes"].keys():
        raise HTTPException(422, "Неизвестный вид транспорта.")
    return find_paths(network, origin, destination, modes, reference_date(), limit=12)


@app.get("/api/network.geojson")
def get_geojson():
    return JSONResponse(as_geojson(load_network()), media_type="application/geo+json",
                        headers={"Content-Disposition": 'attachment; filename="yakutia-reference-network.geojson"'})


@app.get("/planning.html", include_in_schema=False)
def redirect_planning():
    return RedirectResponse("/")


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")

if __name__ == "__main__":
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="Карта транспортных связей Якутии")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "3000")))
    # Uvicorn already exits if the requested port is unavailable.
    parser.add_argument("--strictPort", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
