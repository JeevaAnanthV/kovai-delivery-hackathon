"""Order Analyst: parsing, fallbacks and the priority queue."""
import run_mission as R

from src.agent.agents.order_analyst import OrderAnalyst
from src.agent.models import Priority
from tests.conftest import ORDERS


def raw(i, text, mass=1.0, dest=(1, 1)):
    return {"id": i, "text": text, "mass": mass, "destination": dest, "status": "PENDING"}


def test_every_order_in_the_dataset_parses_strictly():
    analyst = OrderAnalyst()
    orders = R.load_orders(str(ORDERS))
    assert len(orders) == 200
    for o in orders:
        parsed = analyst.parse(raw(o["id"], o["text"], o["mass"], o["dest"]))
        tag = o["text"].split("]")[0].lstrip("[")
        assert parsed.tag == tag
        assert parsed.priority == Priority[tag.upper()]
        assert parsed.parse_note == ""            # strict pattern, sector equals the destination field
        assert parsed.destination == (float(o["dest"][0]), float(o["dest"][1]))


def test_keyword_fallback():
    a = OrderAnalyst()
    assert a.parse(raw(1, "Please rush insulin to the clinic")).priority == Priority.MEDICAL
    assert a.parse(raw(2, "urgent: glass vase")).priority == Priority.URGENT
    assert a.parse(raw(3, "Handle with care, delicate")).priority == Priority.FRAGILE
    assert a.parse(raw(4, "same-day parcel")).priority == Priority.EXPRESS
    plain = a.parse(raw(5, "a box of books"))
    assert plain.priority == Priority.STANDARD and plain.parse_note == "tag from keywords"


def test_unknown_bracket_tag_falls_back_to_keywords():
    p = OrderAnalyst().parse(raw(1, "[Weird] blood samples for Sector (1,1)"))
    assert p.priority == Priority.MEDICAL


def test_plug_in_classifier_used_and_validated():
    a = OrderAnalyst(classifier=lambda text: "Fragile")
    p = a.parse(raw(1, "something odd"))
    assert p.priority == Priority.FRAGILE and p.parse_note == "classified by plug-in"
    bad = OrderAnalyst(classifier=lambda text: "not-a-tag").parse(raw(2, "emergency delivery"))
    assert bad.priority == Priority.URGENT and bad.parse_note == "tag from keywords"
    # strict text never reaches the classifier
    calls = []
    OrderAnalyst(classifier=lambda t: calls.append(t) or "standard").parse(raw(3, "[Medical] Order_3 for Sector (1,1)"))
    assert calls == []


def test_sector_mismatch_is_noted_and_field_wins():
    p = OrderAnalyst().parse(raw(1, "[Urgent] Order_1 for Sector (1,2)", dest=(3, 4)))
    assert p.destination == (3.0, 4.0)
    assert "using the field" in p.parse_note


def test_ingest_is_idempotent_and_queue_orders_by_priority_then_distance():
    a = OrderAnalyst()
    batch = [
        raw(10, "[Standard] Order_10 for Sector (1,1)", dest=(1, 1)),
        raw(11, "[Medical] Order_11 for Sector (9,9)", dest=(9, 9)),
        raw(12, "[Medical] Order_12 for Sector (2,2)", dest=(2, 2)),
        raw(13, "[Urgent] Order_13 for Sector (1,0)", dest=(1, 0)),
    ]
    assert a.ingest(batch)["new"] == [10, 11, 12, 13]
    assert a.ingest(batch) == {"new": [], "known": 4}
    q = a.queue([10, 11, 12, 13, 999])           # unknown id is ignored
    assert [o["id"] for o in q] == [12, 11, 13, 10]
