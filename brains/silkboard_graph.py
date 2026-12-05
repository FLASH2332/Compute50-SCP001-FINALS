"""Load Silk Board road graph (RoadEdge list, upstream map, segment->junction) from SUMO XML."""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from brains.routing import RoadEdge


@dataclass(frozen=True)
class SilkBoardGraph:
    edges: list[RoadEdge]
    edge_by_id: dict[str, RoadEdge]
    upstream_map: dict[str, list[str]]
    segment_to_junction: dict[str, str]


def load_silkboard_graph(
    net_xml_gz: str | Path | None = None,
    controlled_junction_ids: set[str] | None = None,
) -> SilkBoardGraph:
    """Parse normal road edges & topology from `silkboard.net.xml.gz`, or any SUMO net (.net.xml or .gz)."""
    if net_xml_gz is None:
        net_xml_gz = (
            Path(__file__).resolve().parent.parent
            / "world"
            / "net"
            / "silkboard.net.xml.gz"
        )

    net_xml_gz = Path(net_xml_gz)
    with (gzip.open(net_xml_gz, "rb") if net_xml_gz.suffix == ".gz" else open(net_xml_gz, "rb")) as f:
        root = ET.parse(f).getroot()

    edges: list[RoadEdge] = []
    edge_by_id: dict[str, RoadEdge] = {}
    incoming_to_node: dict[str, list[str]] = {}
    segment_to_junction: dict[str, str] = {}

    for el in root.findall("edge"):
        if el.get("function"):
            continue
        eid = el.get("id")
        fn = el.get("from")
        tn = el.get("to")
        if not eid or not fn or not tn:
            continue
        re = RoadEdge(segment_id=eid, from_node=fn, to_node=tn)
        edges.append(re)
        edge_by_id[eid] = re
        incoming_to_node.setdefault(tn, []).append(eid)
        if controlled_junction_ids and tn in controlled_junction_ids:
            segment_to_junction[eid] = tn

    upstream_map: dict[str, list[str]] = {}
    for re in edges:
        ups = incoming_to_node.get(re.from_node, [])
        if ups:
            upstream_map[re.segment_id] = ups

    return SilkBoardGraph(
        edges=edges,
        edge_by_id=edge_by_id,
        upstream_map=upstream_map,
        segment_to_junction=segment_to_junction,
    )


# Any network, not only Silk Board's: see world/net_loader.py
NetworkGraph = SilkBoardGraph
load_network_graph = load_silkboard_graph
