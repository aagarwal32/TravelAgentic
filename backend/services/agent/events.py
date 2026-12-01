"""Live progress events from the planning nodes, for the frontend's map and status line.

A node calls emit("flight_search", id="s1", status="started", ...) while it works. With
graph.stream(..., stream_mode=["custom", ...]) each call arrives as a "custom" chunk:
{"type": ..., "node": <the node that sent it>, **fields}. routes/trips.py adds a "seq"
and forwards it as one line of the NDJSON stream. Under invoke(), the terminal demo and
unit tests that call a node directly, emit does nothing.

The final results (flight_trends, flight_offers, hotel_options) stay the source of
truth: events only show progress, and every number in them comes from the same data.
No personal data: places, airports, prices and hotel names only.

Event types (fields besides type and node):
  stage          status: "started" | "skipped" (a node's end is the stream's {"node"} line)
  say            text: one sentence for the status line, from a template (never the AI)
  places         origin, destination: {name, lat, lon}
  airports       side: "origin" | "destination"; airports: [{code, name, lat, lon, role,
                 drive_min, avg_fare, saves_each_way}] (role: home | alternative |
                 near_miss | hub)
  flight_search  id, status: "started" (from, to, kind, depart_date, return_date) |
                 "done" (offers, cheapest) | "empty" (no offers) | "failed" (error)
  flight_pick    offer_id, from, to, total, stops, tags, depart_date, return_date
  hotel_center   name, lat, lon, source: "area" | "city"; because: the area's status when
                 the search falls back to the city
  hotel_ring     radius_km, status: "searching" | "done" (listed, priced, fit)
  hotels         sandbox, picks: [{hotel_id, name, lat, lon, role, total_price}]
"""
from langgraph.config import get_config, get_stream_writer


def emit(type_: str, **fields) -> None:
    """Send one progress event to a streaming run; do nothing anywhere else."""
    try:
        writer = get_stream_writer()
        node = get_config().get("metadata", {}).get("langgraph_node")
    except RuntimeError:   # called outside a graph run (a node called directly, a script)
        return
    writer({"type": type_, "node": node, **fields})


def money(amount) -> str:
    """$1,234 for status sentences (whole dollars; the results keep the cents)."""
    return f"${amount:,.0f}"
