"""What an alert is. Numbers live in `facts` (computed by SQL); words are added later."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

DETECTOR_LABELS = {
    "run_rate": "Orders falling",
    "price_volume_mix": "Price up, volume down",
    "silent_decline": "Silent decline",
    "white_space": "White space",
    "hidden_shortfall": "Hidden shortfall",
    "process_drift": "Process drift",
}


@dataclass
class FactRow:
    label: str
    display: str
    value: float | str | None = None


@dataclass
class Alert:
    detector: str
    segment: dict[str, Any]  # what the alert is about, e.g. {"country": "IE", ...}
    segment_label: str  # human name of the segment, e.g. "Ireland, Life sciences"
    eur_at_stake: float  # per year
    confidence: float  # 0.5 to 1
    period_start: date
    period_end: date
    facts: list[FactRow]
    evidence_sql: list[str]  # queries that produce every fact, values written in
    rows_table: str
    rows_filters: dict[str, list[str]]
    signal_ids: list[str] = field(default_factory=list)
    basis: dict[str, float] = field(default_factory=dict)  # raw totals, used when folding
    rank: int = 0
    alert_id: str = ""
    # Wording, filled by radar.narrate.alerts
    headline: str = ""
    cause: str = ""
    action: str = ""
    explanation: list[str] = field(default_factory=list)
    wording_source: str = ""

    @property
    def score(self) -> float:
        return self.eur_at_stake * self.confidence

    @property
    def key(self) -> str:
        """Stable across refreshes: same detector and segment, same key (for feedback)."""
        blob = json.dumps({"d": self.detector, "s": self.segment}, sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:12]

    def to_row(self) -> dict[str, Any]:
        d = asdict(self)
        d["key"] = self.key
        d["score"] = self.score
        for k in ("segment", "facts", "evidence_sql", "rows_filters", "signal_ids", "explanation"):
            d[k] = json.dumps(d[k], default=str)
        return d
