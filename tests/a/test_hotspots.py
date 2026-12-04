"""X5: which segments the traffic engineer should look at first."""

import csv
import itertools
import json

from data.hotspots import hotspots, read_log, write_csv
from world.network import ROOT

IDS = itertools.count()


def message(topic, provenance="SIM", **fields):
    return {"msg_id": f"m{next(IDS)}", "type": topic, "provenance": provenance, "ts_sim": 0, **fields}


def road(**levels):
    return message("road.state", segments={s: {"los": los} for s, los in levels.items()}, junctions={})


def conflicts(**counts):
    return message("safety.conflicts", segments=[{"segment_id": s, "conflict_count": n} for s, n in counts.items()])


def incident(incident_id, segment, status="CONFIRMED"):
    return message("event.incident", incident_id=incident_id, segment_id=segment, kind="crash", status=status)


LOG = (
    [road(jam="F", calm="A") for _ in range(24)]  # 2 congested minutes on `jam`
    + [conflicts(near=9, calm=1)]
    + [incident("i1", "wreck"), incident("i1", "wreck", "CLEARED"), incident("i2", "wreck")]
)


def test_ranks_segments_with_their_top_factor():
    found = {h.segment_id: h for h in hotspots(LOG)}
    assert (found["wreck"].incidents, found["wreck"].top_factor) == (2, "incidents")
    assert (found["near"].conflicts, found["near"].top_factor) == (9, "conflicts")
    assert (found["jam"].congested_min, found["jam"].top_factor) == (2.0, "congestion")
    ranked = [h.segment_id for h in hotspots(LOG)]
    assert ranked[0] == "wreck" and ranked[-1] == "calm"


def test_ranking_is_deterministic():
    tied = [conflicts(b=3, a=3, c=3)]
    assert [h.segment_id for h in hotspots(tied)] == ["a", "b", "c"]
    assert hotspots(LOG) == hotspots(list(reversed(LOG)))


def test_repeated_messages_count_once():
    assert hotspots(LOG + LOG) == hotspots(LOG)


def test_rejected_and_unconfirmed_incidents_do_not_count():
    log = [incident("i1", "s", "SUSPECTED"), incident("i2", "s"), incident("i2", "s", "REJECTED")]
    assert hotspots(log) == []


def test_provenance_tag_present():
    assert {h.provenance for h in hotspots(LOG)} == {"SIM"}
    mixed = [conflicts(a=1), message("event.incident", "SYNTHETIC", incident_id="i", segment_id="a",
                                     kind="crash", status="CONFIRMED")]
    assert [h.provenance for h in hotspots(mixed)] == ["SYNTHETIC"]


def test_empty_log_gives_empty_report(tmp_path):
    assert hotspots([]) == []
    write_csv([], tmp_path / "out.csv")
    (header,) = list(csv.reader(open(tmp_path / "out.csv", encoding="utf-8")))
    assert header[0] == "rank" and "provenance" in header


def test_csv_export_from_a_log_file(tmp_path):
    log = tmp_path / "run.jsonl"
    log.write_text("".join(json.dumps(m) + "\n" for m in LOG), encoding="utf-8")
    write_csv(hotspots(read_log(log)), tmp_path / "out.csv")
    rows = list(csv.DictReader(open(tmp_path / "out.csv", encoding="utf-8")))
    assert [r["rank"] for r in rows] == ["1", "2", "3", "4"]
    assert rows[0]["segment_id"] == "wreck" and rows[0]["provenance"] == "SIM"


def test_reads_the_committed_recording():
    found = hotspots(read_log(ROOT / "data" / "recordings" / "am_peak_seed1.jsonl.gz"))
    assert found and all(h.provenance == "SIM" for h in found)


def test_stale_segments_are_not_counted_as_congested():
    frozen = [message("road.state", segments={"s": {"los": "F", "last_update": 0}}, junctions={})
              for _ in range(12)]
    for n, m in enumerate(frozen):
        m["ts_sim"] = 100 + 5 * n
    assert hotspots(frozen) == []
