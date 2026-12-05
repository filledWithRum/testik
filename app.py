"""Yakutia reference map and the Lower Yana decision-support prototype."""

import json
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from planning.api import router as planning_router

ROOT = Path(__file__).resolve().parent
NETWORK_PATH = ROOT / "data/routes/yakutia.json"


def load_network(path: Path = NETWORK_PATH) -> dict:
    network = json.loads(path.read_text(encoding="utf-8"))
    points = {p["id"]: p for p in network["points"]}
    sources = {s["id"] for s in network["sources"]}
    if len(points) != len(network["points"]):
        raise ValueError("Duplicate point IDs")
    routes = network["routes"]
    if len({r["id"] for r in routes}) != len(routes):
        raise ValueError("Duplicate connection IDs")
    for point in points.values():
        if not (-90 <= point["lat"] <= 90 and -180 <= point["lon"] <= 180):
            raise ValueError("Invalid coordinates")
    for route in routes:
        if route["mode"] not in {"water", "winter", "air", "rail", "road"}:
            raise ValueError("Unknown transport mode")
        if route["evidence"] not in {"documented", "service", "candidate"}:
            raise ValueError("Unknown evidence status")
        if route["origin"] not in points or route["destination"] not in points:
            raise ValueError("Unknown endpoint")
        if not route["source_ids"] or not set(route["source_ids"]) <= sources:
            raise ValueError("Unknown source")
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
        ends = [points[route["origin"]], points[route["destination"]]]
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


@app.get("/api/network.geojson")
def get_geojson():
    return JSONResponse(as_geojson(load_network()), media_type="application/geo+json",
                        headers={"Content-Disposition": 'attachment; filename="yakutia-reference-network.geojson"'})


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
