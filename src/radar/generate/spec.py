"""Typed specs for config/dataset.yaml and config/stories.yaml.

A typo in a story (unknown country, wrong product line, bad month) fails here,
not as a silently wrong dataset.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from radar.ingest.contract import (
    COUNTRIES,
    INDUSTRIES,
    INSTALLED_BASE,
    ORDER_TYPES,
    PRODUCT_LINES,
    SIGNAL_TYPES,
)


def _one_of(allowed: tuple[str, ...], what: str):
    def check(value: str) -> str:
        if value not in allowed:
            raise ValueError(f"unknown {what} {value!r}; expected one of {list(allowed)}")
        return value

    return AfterValidator(check)


def _parse_month(value: Any) -> Any:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}", value):
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    if isinstance(value, date):
        return value.replace(day=1)
    return value


def _parse_quarter(value: Any) -> Any:
    if isinstance(value, str) and (m := re.fullmatch(r"(\d{4})Q([1-4])", value)):
        return date(int(m.group(1)), (int(m.group(2)) - 1) * 3 + 1, 1)
    return value


Country = Annotated[str, _one_of(COUNTRIES, "country")]
Industry = Annotated[str, _one_of(INDUSTRIES, "industry")]
ProductLine = Annotated[str, _one_of(PRODUCT_LINES, "product line")]
OrderType = Annotated[str, _one_of(ORDER_TYPES, "order type")]
InstalledBase = Annotated[str, _one_of(INSTALLED_BASE, "installed base")]
SignalType = Annotated[str, _one_of(SIGNAL_TYPES, "signal type")]
Month = Annotated[date, BeforeValidator(_parse_month)]
QuarterStart = Annotated[date, BeforeValidator(_parse_quarter)]
Fraction = Annotated[float, Field(gt=0, lt=1)]

Detector = Literal[
    "run_rate",
    "price_volume_mix",
    "silent_decline",
    "white_space",
    "hidden_shortfall",
    "process_drift",
]


class DatasetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int
    as_of: date
    months: int = Field(ge=24, le=60)
    customers: int = Field(ge=50)
    salespeople: int = Field(ge=5)


class _Story(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^S\d+$")
    title: str
    detector: Detector


class SegmentDropWithSignals(_Story):
    kind: Literal["segment_drop_with_signals"]
    country: Country
    industry: Industry
    order_type: OrderType
    start_month: Month
    duration_months: int = Field(ge=2)
    drop_pct: Fraction
    signal_type: SignalType
    signal_region: str
    signal_customers: int = Field(ge=1)
    # The segment needs enough volume for a drop to stand out from normal noise.
    segment_customers: int = Field(default=15, ge=3)
    greenfield_opps_per_customer_year: float = Field(default=6.0, gt=0)


class PriceUpVolumeDown(_Story):
    kind: Literal["price_up_volume_down"]
    product_line: ProductLine
    countries: list[Country] = Field(min_length=3)
    start_month: Month
    price_increase_pct: Fraction
    volume_drop_pct: Fraction
    price_loss_share: Fraction
    win_rate_drop_pp: Fraction


class SilentDecline(_Story):
    kind: Literal["silent_decline"]
    country: Country
    industry: Industry
    installed_base: InstalledBase
    order_type: OrderType
    first_decline_quarter: QuarterStart
    quarters: int = Field(ge=3)
    quarterly_drop_pct: Fraction
    lost_quotes: int = Field(ge=0, le=0)
    annual_spend_eur: float = Field(default=2_400_000, gt=0)  # before the decline
    # Share of spares bought as monthly frame-agreement call-offs (steady, then shrinking).
    frame_share: float = Field(default=0.8, ge=0, lt=1)


class WhiteSpace(_Story):
    kind: Literal["white_space"]
    country: Country
    industry: Industry
    installed_base: InstalledBase
    signal_types: list[SignalType] = Field(min_length=2)
    signal_months: list[Month] = Field(min_length=2)
    signal_value_eur: float = Field(gt=0)
    catalogue_product_line: ProductLine
    catalogue_yoy_growth: float = Field(gt=0)
    catalogue_annual_eur: float = Field(default=30_000, gt=0)  # in the first year of data
    quotes: int = Field(ge=0, le=0)


class MaskedShortfall(_Story):
    kind: Literal["masked_shortfall"]
    country: Country
    big_order_product_line: ProductLine
    big_order_type: OrderType
    big_order_month: Month
    # "auto": sized so the country lands on plan over the invoice months.
    big_order_value_eur: Annotated[float, Field(gt=0)] | Literal["auto"]
    invoice_months: int = Field(ge=1)
    repeat_order_type: OrderType
    start_month: Month
    repeat_drop_pct: Fraction


class FollowUpDrift(_Story):
    kind: Literal["follow_up_drift"]
    country: Country
    start_month: Month
    end_month: Month
    follow_up_days_from: int = Field(ge=0)
    follow_up_days_to: int = Field(ge=0)
    win_rate_from: Fraction
    win_rate_to: Fraction


Story = Annotated[
    SegmentDropWithSignals
    | PriceUpVolumeDown
    | SilentDecline
    | WhiteSpace
    | MaskedShortfall
    | FollowUpDrift,
    Field(discriminator="kind"),
]


class StoriesSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stories: list[Story]

    def by_id(self, story_id: str) -> Story:
        for s in self.stories:
            if s.id == story_id:
                return s
        raise KeyError(story_id)


def _read_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_dataset_spec(path: Path) -> DatasetSpec:
    return DatasetSpec.model_validate(_read_yaml(path))


def load_stories(path: Path) -> StoriesSpec:
    spec = StoriesSpec.model_validate(_read_yaml(path))
    ids = [s.id for s in spec.stories]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate story ids in {path}: {ids}")
    return spec
