"""Order Analyst: turns raw order text into typed orders and keeps the priority queue.

The order text in data/orders.csv follows one pattern, "[Medical] Order_1000 for Sector (-19,-3)", so a
strict parser handles it exactly. Real text is messier, so there is a keyword fallback, and the analyst
cross-checks the sector named in the text against the destination field and notes any mismatch.
An LLM classifier can be plugged in via `classifier` (any callable text -> tag), but isn't needed here.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from ..models import Order, Priority

STRICT = re.compile(r"^\s*\[(?P<tag>[A-Za-z]+)\]\s*Order_(?P<id>\d+)\s+for\s+Sector\s*\(\s*(?P<x>-?\d+(?:\.\d+)?)\s*,\s*(?P<y>-?\d+(?:\.\d+)?)\s*\)")
KEYWORDS = [  # checked in priority order
    (Priority.MEDICAL, ("medical", "medicine", "insulin", "blood", "vaccine", "pharma", "hospital", "clinic")),
    (Priority.URGENT, ("urgent", "asap", "emergency", "immediately", "rush")),
    (Priority.EXPRESS, ("express", "same day", "same-day", "priority")),
    (Priority.FRAGILE, ("fragile", "glass", "handle with care", "delicate")),
]
TAGS = {p.name.lower(): p for p in Priority}


class OrderAnalyst:
    name = "order_analyst"

    def __init__(self, classifier: Optional[Callable[[str], str]] = None):
        self.classifier = classifier
        self.known: dict[int, Order] = {}

    def methods(self) -> dict:
        return {"orders.ingest": self.ingest, "orders.queue": self.queue}

    def parse(self, raw: dict) -> Order:
        text = raw.get("text", "")
        note = ""
        m = STRICT.match(text)
        tag = m.group("tag").lower() if m else None
        if tag not in TAGS:
            tag = None
            if self.classifier:
                guess = (self.classifier(text) or "").strip().lower()
                tag = guess if guess in TAGS else None
                note = "classified by plug-in" if tag else ""
            if tag is None:
                low = text.lower()
                tag = next((p.name.lower() for p, words in KEYWORDS if any(w in low for w in words)), "standard")
                note = note or "tag from keywords"
        if m:
            sector = (float(m.group("x")), float(m.group("y")))
            dest = tuple(float(v) for v in raw["destination"])
            if sector != dest:
                note = (note + "; " if note else "") + f"text says sector {sector}, destination field says {dest}; using the field"
        return Order(id=raw["id"], text=text, mass=raw["mass"], destination=raw["destination"],
                     priority=TAGS[tag], tag=tag.capitalize(), parse_note=note)

    def ingest(self, orders: list[dict]) -> dict:
        new = []
        for raw in orders:
            if raw["id"] not in self.known:
                self.known[raw["id"]] = self.parse(raw)
                new.append(raw["id"])
        return {"new": new, "known": len(self.known)}

    def queue(self, pending_ids: list[int]) -> list[dict]:
        """Pending orders in service order: priority first, then nearest first."""
        rows = [self.known[i] for i in pending_ids if i in self.known]
        rows.sort(key=lambda o: (o.priority, (o.destination[0] ** 2 + o.destination[1] ** 2), o.id))
        return [o.model_dump(mode="json") for o in rows]
