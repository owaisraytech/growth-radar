"""Generate the six CSV files: a normal-business baseline plus the seeded stories.

Every random draw comes from a named stream (`self.rng(stream, index)`), so the
same seed always gives byte-identical files, and changing one story does not
reshuffle the rest of the data.

The answer key (`_answer_key.json`) is written next to the CSVs for tests only.
It is not part of the data contract and the app never reads it.
"""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from radar.generate import model as m
from radar.generate.names import COUNTRY_NAMES, US_PLACES, NameMaker
from radar.generate.spec import (
    DatasetSpec,
    FollowUpDrift,
    MaskedShortfall,
    PriceUpVolumeDown,
    SegmentDropWithSignals,
    SilentDecline,
    StoriesSpec,
    WhiteSpace,
)
from radar.ingest.contract import BUSINESS_UNIT_BY_PRODUCT_LINE, TABLES_BY_NAME

ANSWER_KEY_FILE = "_answer_key.json"

_STREAMS = {
    "customers": 1,
    "names": 2,
    "ms": 3,
    "projects": 4,
    "catalogue": 5,
    "signals": 6,
    "plan": 7,
    "stories": 8,
    "country": 9,
}

MS, SITE, GREEN = "Maintenance & spares", "Site expansion", "Greenfield project"


# ---------------------------------------------------------------- date helpers
def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    y, mo = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, mo + 1, 1)


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def next_business_day(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def business_days(month: date, last_day: date | None = None) -> list[date]:
    end = add_months(month, 1)
    days = []
    d = month
    while d < end:
        if d.weekday() < 5 and (last_day is None or d <= last_day):
            days.append(d)
        d += timedelta(days=1)
    return days


# ---------------------------------------------------------------- data classes
@dataclass
class Customer:
    idx: int
    name: str
    country: str
    industry: str
    installed_base: str
    growth: float
    ms_annual: float = 0.0
    ms_mix: dict[str, float] = field(default_factory=dict)
    catalogue_annual: float = 0.0
    catalogue_mix: dict[str, float] = field(default_factory=dict)
    catalogue_growth: float | None = None  # overrides growth for catalogue spend
    frame_share: float | None = None  # overrides the model's frame-agreement share
    greenfield_rate: float = 0.0
    expansion_rate: float = 0.0
    story: str | None = None
    customer_id: str = ""
    salesperson_id: str = ""


@dataclass
class GenerateResult:
    out_dir: Path
    row_counts: dict[str, int]
    seconds: float
    answer_key: dict[str, Any]


def _lognormal(rng: np.random.Generator, median: float, sigma: float) -> float:
    return float(median * math.exp(sigma * rng.standard_normal()))


def _lognormal_mean(median: float, sigma: float) -> float:
    return median * math.exp(sigma**2 / 2)


def _pick(rng: np.random.Generator, weights: dict[str, float]) -> str:
    keys = list(weights)
    p = np.array([weights[k] for k in keys], dtype=float)
    return keys[int(rng.choice(len(keys), p=p / p.sum()))]


class Generator:
    def __init__(self, ds: DatasetSpec, stories: StoriesSpec) -> None:
        self.ds = ds
        self.as_of = ds.as_of
        self.last_closed = add_months(month_start(ds.as_of), -1)
        self.first_month = add_months(self.last_closed, -(ds.months - 1))
        self.sim_start = add_months(self.first_month, -m.WARMUP_MONTHS)
        self.current_month = month_start(ds.as_of)
        self.plan_end = date(ds.as_of.year, 12, 1)
        self.sim_months = [
            add_months(self.sim_start, i)
            for i in range(months_between(self.sim_start, self.plan_end) + 1)
        ]
        self.days = {mo: business_days(mo, ds.as_of) for mo in self.sim_months}
        self.full_days = {mo: len(business_days(mo)) for mo in self.sim_months}

        def only[T](kind: type[T]) -> list[T]:
            return [s for s in stories.stories if isinstance(s, kind)]

        self.s1 = only(SegmentDropWithSignals)
        self.s2 = only(PriceUpVolumeDown)
        self.s3 = only(SilentDecline)
        self.s4 = only(WhiteSpace)
        self.s5 = only(MaskedShortfall)
        self.s6 = only(FollowUpDrift)

        self.customers: list[Customer] = []
        self.orders: list[dict[str, Any]] = []
        self.quotes: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []
        # Expected (no-story) order value by (country, product line, order type, month),
        # the basis of the plan.
        self.expected: dict[tuple[str, str, str, date], float] = defaultdict(float)
        self.country_win: dict[str, float] = {}
        self.country_follow_up: dict[str, float] = {}
        self.answer: dict[str, dict[str, Any]] = {}

    def rng(self, stream: str, index: int = 0) -> np.random.Generator:
        return np.random.default_rng([self.ds.seed, _STREAMS[stream], index])

    def years_from_start(self, month: date) -> float:
        return months_between(self.first_month, month) / 12

    def trend(self, c: Customer, month: date) -> float:
        return (1 + c.growth) ** self.years_from_start(month)

    # ------------------------------------------------------------ customers
    def build_customers(self) -> None:
        rng = self.rng("customers")
        self.names = NameMaker(self.rng("names"))
        for _ in range(self.ds.customers):
            country = _pick(rng, m.COUNTRY_WEIGHTS)
            tilt = m.COUNTRY_INDUSTRY_TILT.get(country, {})
            industry = _pick(rng, {k: w * tilt.get(k, 1.0) for k, w in m.INDUSTRY_WEIGHTS.items()})
            base = _pick(rng, m.INSTALLED_BASE_WEIGHTS)
            self.customers.append(self._new_customer(rng, country, industry, base))

        for s in self.s1:
            segment = [
                c
                for c in self.customers
                if (c.country, c.industry) == (s.country, s.industry) and c.story is None
            ]
            while len(segment) < s.segment_customers:
                base = "Large" if rng.random() < 0.4 else "Small"
                c = self._new_customer(rng, s.country, s.industry, base)
                self.customers.append(c)
                segment.append(c)
            for c in segment:
                if c.installed_base == "None":
                    self._set_base(rng, c, "Small")
                scale = 1.0 if c.installed_base == "Large" else 0.6
                c.greenfield_rate = s.greenfield_opps_per_customer_year * scale
                c.story = s.id

        for s in self.s3:
            c = self._new_customer(rng, s.country, s.industry, s.installed_base)
            c.ms_annual = s.annual_spend_eur
            c.frame_share = s.frame_share
            c.growth = 0.02
            c.story = s.id
            self.customers.append(c)

        for s in self.s4:
            c = self._new_customer(rng, s.country, s.industry, s.installed_base)
            c.catalogue_annual = s.catalogue_annual_eur
            c.catalogue_mix = {s.catalogue_product_line: 1.0}
            c.catalogue_growth = s.catalogue_yoy_growth
            c.greenfield_rate = c.expansion_rate = 0.0
            c.story = s.id
            self.customers.append(c)

        # Shuffle before numbering so story customers do not stand out by id.
        order = rng.permutation(len(self.customers))
        for n, i in enumerate(order, start=1):
            self.customers[i].customer_id = f"C{n:04d}"

        # Salespeople: each country gets a share in proportion to its customers.
        by_country: dict[str, list[Customer]] = defaultdict(list)
        for c in self.customers:
            by_country[c.country].append(c)
        total = len(self.customers)
        sp_num = 0
        for country in sorted(by_country):
            members = by_country[country]
            n_sp = max(1, round(self.ds.salespeople * len(members) / total))
            ids = [f"SP{sp_num + k + 1:03d}" for k in range(n_sp)]
            sp_num += n_sp
            for c in members:
                c.salesperson_id = ids[int(rng.integers(n_sp))]

        crng = self.rng("country")
        for country in sorted(m.COUNTRY_WEIGHTS):
            self.country_win[country] = float(
                np.clip(crng.normal(m.WIN_RATE_MEAN, m.WIN_RATE_SD), 0.25, 0.55)
            )
            self.country_follow_up[country] = float(
                max(2.0, crng.normal(m.FOLLOW_UP_DAYS_MEAN, m.FOLLOW_UP_DAYS_SD))
            )
        for s in self.s6:
            self.country_win[s.country] = s.win_rate_from
            self.country_follow_up[s.country] = float(s.follow_up_days_from)

    def _new_customer(
        self, rng: np.random.Generator, country: str, industry: str, base: str
    ) -> Customer:
        c = Customer(
            idx=len(self.customers),
            name=self.names.company(industry),
            country=country,
            industry=industry,
            installed_base=base,
            growth=m.INDUSTRY_GROWTH[industry] + m.CUSTOMER_GROWTH_SD * rng.standard_normal(),
        )
        self._set_base(rng, c, base)
        return c

    def _set_base(self, rng: np.random.Generator, c: Customer, base: str) -> None:
        c.installed_base = base
        capex = m.INDUSTRY_CAPEX[c.industry] * _lognormal(rng, 1.0, 0.3)
        gf, ex = m.PROJECT_RATES[base]
        c.greenfield_rate, c.expansion_rate = gf * capex, ex * capex
        if base == "None":
            c.ms_annual, c.ms_mix = 0.0, {}
            c.catalogue_annual = _lognormal(rng, *m.CATALOGUE_ANNUAL)
            c.catalogue_mix = dict(m.CATALOGUE_LINES)
        else:
            c.ms_annual = _lognormal(rng, *m.MS_ANNUAL[base])
            alpha = np.array(list(m.MS_MIX.values())) * m.MS_MIX_CONCENTRATION
            c.ms_mix = dict(zip(m.MS_MIX, rng.dirichlet(alpha).tolist(), strict=True))
            c.catalogue_annual, c.catalogue_mix = 0.0, {}

    # ------------------------------------------------------------ story effects
    def ms_factor(self, c: Customer, month: date) -> float:
        """Story multiplier on maintenance & spares spend (value)."""
        f = 1.0
        for s in self.s3:
            if c.story == s.id and month >= s.first_decline_quarter:
                k = months_between(s.first_decline_quarter, month) // 3 + 1
                f *= (1 - s.quarterly_drop_pct) ** min(k, s.quarters)
        for s in self.s5:
            if c.country == s.country and s.repeat_order_type == MS and month >= s.start_month:
                f *= 1 - s.repeat_drop_pct
        return f

    def price_volume(self, country: str, pl: str, month: date) -> tuple[float, float]:
        """(price multiplier, units multiplier) for a product line in a country."""
        for s in self.s2:
            if pl == s.product_line and country in s.countries and month >= s.start_month:
                return 1 + s.price_increase_pct, 1 - s.volume_drop_pct
        return 1.0, 1.0

    def opportunity_factor(self, c: Customer, order_type: str, month: date) -> float:
        for s in self.s1:
            # Customers stop starting new European projects a little before the
            # orders fall, so quotes dry up ahead of the order drop.
            starts = add_months(s.start_month, -2)
            if c.story == s.id and order_type == s.order_type and month >= starts:
                return 1 - s.drop_pct
        return 1.0

    def win_and_reasons(
        self, c: Customer, pl: str, order_type: str, decision: date, base: float | None = None
    ) -> tuple[float, dict[str, float]]:
        """Win probability and loss-reason mix for a quote decided on `decision`."""
        p = self.country_win[c.country] if base is None else base
        reasons = dict(m.MS_LOSS_REASONS if order_type == MS else m.LOSS_REASONS)
        mo = month_start(decision)
        for s in self.s6:
            if c.country == s.country:
                p *= self._interp(
                    s.start_month, s.end_month, mo, 1.0, s.win_rate_to / s.win_rate_from
                )
        for s in self.s2:
            if pl == s.product_line and c.country in s.countries and mo >= s.start_month:
                p = max(0.05, p - s.win_rate_drop_pp)
                others = {k: v for k, v in reasons.items() if k != "Price"}
                scale = (1 - s.price_loss_share) / sum(others.values())
                reasons = {k: v * scale for k, v in others.items()} | {"Price": s.price_loss_share}
        for s in self.s1:
            if c.story == s.id and order_type == s.order_type and mo >= s.start_month:
                p *= 1 - s.drop_pct / 2
                reasons = {
                    "Project cancelled": 0.7,
                    "Price": 0.1,
                    "Lead time": 0.1,
                    "Incumbent supplier": 0.1,
                }
        return p, reasons

    def follow_up_mean(self, c: Customer, quote_date: date) -> float:
        mean = self.country_follow_up[c.country]
        for s in self.s6:
            if c.country == s.country:
                mean = self._interp(
                    s.start_month,
                    s.end_month,
                    month_start(quote_date),
                    s.follow_up_days_from,
                    s.follow_up_days_to,
                )
        return mean

    @staticmethod
    def _interp(start: date, end: date, month: date, a: float, b: float) -> float:
        if month < start:
            return a
        if month >= end:
            return b
        return a + (b - a) * months_between(start, month) / months_between(start, end)

    # ------------------------------------------------------------ orders
    def make_order(
        self,
        rng: np.random.Generator,
        c: Customer,
        when: date,
        pl: str,
        order_type: str,
        target_value: float,
        story: str | None = None,
    ) -> dict[str, Any] | None:
        """One order line. Units are rounded at random (up or down in proportion), so
        small orders are not inflated to a whole unit; None if it rounds to zero."""
        price_mult, _ = self.price_volume(c.country, pl, month_start(when))
        median, sigma = m.LIST_PRICE[pl]
        drift = (1 + m.PRICE_DRIFT_PER_YEAR) ** self.years_from_start(month_start(when))
        base_unit = median * drift * _lognormal(rng, 1.0, sigma)
        list_price = round(base_unit * price_mult, 2)
        d_mean, d_sd = m.DISCOUNT[order_type]
        discount = float(np.clip(rng.normal(d_mean, d_sd), 0.0, 0.45))
        net = round(list_price * (1 - discount), 2)
        cost = round(base_unit * m.COST_RATIO[pl] * _lognormal(rng, 1.0, 0.05), 2)
        exact = target_value / net
        units = int(exact) + int(rng.random() < exact - int(exact))
        if units == 0:
            return None
        return {
            "date": when,
            "country": c.country,
            "business_unit": BUSINESS_UNIT_BY_PRODUCT_LINE[pl],
            "product_line": pl,
            "industry": c.industry,
            "customer_id": c.customer_id,
            "order_type": order_type,
            "value": round(units * net, 2),
            "units": units,
            "list_price": list_price,
            "net_price": net,
            "unit_cost": cost,
            "salesperson_id": c.salesperson_id,
            "_story": story,
        }

    def gen_repeat_business(self) -> None:
        for c in self.customers:
            if c.ms_annual <= 0:
                continue
            rng = self.rng("ms", c.idx)
            for mo in self.sim_months:
                base = c.ms_annual / 12 * m.SEASONALITY[mo.month - 1] * self.trend(c, mo)
                days = self.days[mo]
                frac = len(days) / self.full_days[mo]
                for pl, share in c.ms_mix.items():
                    expected = base * share
                    self.expected[(c.country, pl, MS, mo)] += expected
                    if not days:
                        continue
                    price_mult, units_mult = self.price_volume(c.country, pl, mo)
                    value = expected * frac * self.ms_factor(c, mo) * price_mult * units_mult
                    frame = c.frame_share
                    if frame is None:
                        frame = m.FRAME_SHARE.get(c.installed_base, 0.0)
                    if frame > 0:
                        # Monthly call-off under a frame agreement: steady, never quoted.
                        when = days[min(len(days) - 1, 2)]
                        target = value * frame * _lognormal(rng, 1.0, m.FRAME_NOISE)
                        order = self.make_order(rng, c, when, pl, MS, target, c.story)
                        if order is not None:
                            self.orders.append(order)
                        value *= 1 - frame
                    median, sigma = m.MS_ORDER_SIZE[pl]
                    n = rng.poisson(value / _lognormal_mean(median, sigma))
                    for _ in range(n):
                        when = days[int(rng.integers(len(days)))]
                        target = _lognormal(rng, median, sigma)
                        order = self.make_order(rng, c, when, pl, MS, target, c.story)
                        if order is None:
                            continue
                        self.orders.append(order)
                        if order["value"] >= m.MS_QUOTE_MIN_EUR:
                            self._spares_quotes(rng, c, order)

    def _spares_quotes(self, rng: np.random.Generator, c: Customer, order: dict[str, Any]) -> None:
        """The won quote behind a larger spares order, plus quotes the customer placed elsewhere."""
        pl: str = order["product_line"]
        lo, hi = m.MS_QUOTE_LEAD_DAYS
        won_date = next_business_day(order["date"] - timedelta(days=int(rng.integers(lo, hi + 1))))
        base = m.MS_QUOTE_WIN * self.country_win[c.country] / m.WIN_RATE_MEAN
        p_win, reasons = self.win_and_reasons(c, pl, MS, order["date"], base)
        self._record_quote(
            c,
            won_date,
            pl,
            MS,
            round(order["value"] * float(rng.uniform(1.0, 1.05)), -1),
            "Won",
            None,
            self._follow_up(rng, c, won_date),
        )
        for _ in range(rng.poisson((1 - p_win) / p_win)):
            qdate = next_business_day(won_date + timedelta(days=int(rng.integers(-30, 30))))
            if qdate > self.as_of:
                continue
            if any(c.story == s.id and qdate >= s.first_decline_quarter for s in self.s3):
                continue  # story 3: no lost quote on record
            value = round(_lognormal(rng, order["value"], 0.3), -1)
            decided = qdate + timedelta(days=5) <= self.as_of
            outcome, reason = ("Lost", _pick(rng, reasons)) if decided else ("Open", None)
            self._record_quote(
                c, qdate, pl, MS, value, outcome, reason, self._follow_up(rng, c, qdate)
            )

    def _follow_up(self, rng: np.random.Generator, c: Customer, qdate: date) -> int | None:
        mean = self.follow_up_mean(c, qdate)
        days = round(float(rng.gamma(m.FOLLOW_UP_GAMMA_SHAPE, mean / m.FOLLOW_UP_GAMMA_SHAPE)))
        return None if qdate + timedelta(days=days) > self.as_of else days

    def _record_quote(
        self,
        c: Customer,
        qdate: date,
        pl: str,
        order_type: str,
        value: float,
        outcome: str,
        loss_reason: str | None,
        follow_up: int | None,
    ) -> None:
        if qdate < self.first_month or qdate > self.as_of:
            return
        self.quotes.append(
            {
                "date": qdate,
                "customer_id": c.customer_id,
                "country": c.country,
                "product_line": pl,
                "industry": c.industry,
                "order_type": order_type,
                "value": value,
                "outcome": outcome,
                "loss_reason": loss_reason,
                "days_to_follow_up": follow_up,
                "salesperson_id": c.salesperson_id,
            }
        )

    def gen_catalogue(self) -> None:
        for c in self.customers:
            if c.catalogue_annual <= 0:
                continue
            rng = self.rng("catalogue", c.idx)
            growth = c.catalogue_growth if c.catalogue_growth is not None else c.growth
            for mo in self.sim_months:
                yrs = self.years_from_start(mo)
                base = c.catalogue_annual / 12 * m.SEASONALITY[mo.month - 1] * (1 + growth) ** yrs
                days = self.days[mo]
                frac = len(days) / self.full_days[mo]
                for pl, share in c.catalogue_mix.items():
                    self.expected[(c.country, pl, "catalogue", mo)] += base * share
                    if not days:
                        continue
                    median, sigma = m.CATALOGUE_ORDER_SIZE
                    n = rng.poisson(base * share * frac / _lognormal_mean(median, sigma))
                    for _ in range(n):
                        when = days[int(rng.integers(len(days)))]
                        target = _lognormal(rng, median, sigma)
                        order = self.make_order(rng, c, when, pl, SITE, target, c.story)
                        if order is not None:
                            self.orders.append(order)

    def gen_projects(self) -> None:
        for c in self.customers:
            rng = self.rng("projects", c.idx)
            for mo in self.sim_months:
                days = self.days[mo]
                for order_type, rate in ((GREEN, c.greenfield_rate), (SITE, c.expansion_rate)):
                    if rate <= 0:
                        continue
                    lam = rate / 12 * m.SEASONALITY[mo.month - 1] * self.trend(c, mo)
                    self._expect_projects(c, order_type, mo, lam)
                    if not days:
                        continue
                    lam *= self.opportunity_factor(c, order_type, mo)
                    lam *= len(days) / self.full_days[mo]
                    for _ in range(rng.poisson(lam)):
                        self._quote(rng, c, order_type, days[int(rng.integers(len(days)))])

    def _expect_projects(self, c: Customer, order_type: str, mo: date, lam: float) -> None:
        median, sigma = m.PROJECT_SIZE[order_type]
        lag_months = round(sum(m.DECISION_LAG_DAYS[order_type]) / 2 / 30)
        value = lam * self.country_win[c.country] * _lognormal_mean(median, sigma) * 0.975
        target = add_months(mo, lag_months)
        # The plan knows that summer holidays push some August decisions into September.
        timing = [(target, 1.0)]
        if target.month == 8:
            p = m.AUGUST_DELAY_PROB
            timing = [(target, 1 - p), (add_months(target, 1), p)]
        for pl, share in m.PROJECT_MIX[order_type].items():
            for when, part in timing:
                self.expected[(c.country, pl, order_type, when)] += value * share * part

    def _quote(self, rng: np.random.Generator, c: Customer, order_type: str, qdate: date) -> None:
        pl = _pick(rng, m.PROJECT_MIX[order_type])
        value = round(_lognormal(rng, *m.PROJECT_SIZE[order_type]), -2)
        lo, hi = m.DECISION_LAG_DAYS[order_type]
        decision = next_business_day(qdate + timedelta(days=int(rng.integers(lo, hi + 1))))
        if decision.month == 8 and rng.random() < m.AUGUST_DELAY_PROB:
            decision = next_business_day(decision + timedelta(days=int(rng.integers(14, 29))))
        follow_up = self._follow_up(rng, c, qdate)
        p_win, reasons = self.win_and_reasons(c, pl, order_type, decision)
        won = rng.random() < p_win
        reason = _pick(rng, reasons)
        won_factor = float(rng.uniform(*m.WON_VALUE_FACTOR))

        if decision > self.as_of:
            outcome, loss_reason = "Open", None
        elif won:
            outcome, loss_reason = "Won", None
            order = self.make_order(rng, c, decision, pl, order_type, value * won_factor, c.story)
            if order is not None:
                self.orders.append(order)
        else:
            outcome, loss_reason = "Lost", reason
            if any(c.story == s.id and qdate >= s.first_decline_quarter for s in self.s3):
                return  # story 3: the decline is silent, no lost quote on record
        self._record_quote(c, qdate, pl, order_type, value, outcome, loss_reason, follow_up)

    # ------------------------------------------------------------ signals
    def gen_signals(self) -> None:
        rng = self.rng("signals")
        quiet = {c.customer_id for c in self.customers if c.story and c.story != "_"}
        weights = {"Large": 3.0, "Small": 2.0, "None": 0.2}
        pool = [c for c in self.customers if c.customer_id not in quiet]
        p = np.array([weights[c.installed_base] for c in pool])
        p /= p.sum()
        window = [mo for mo in self.sim_months if self.first_month <= mo <= self.current_month]
        for mo in window:
            month_days = [
                mo + timedelta(days=i)
                for i in range((add_months(mo, 1) - mo).days)
                if mo + timedelta(days=i) <= self.as_of
            ]
            for _ in range(rng.poisson(m.SIGNALS_PER_MONTH)):
                when = month_days[int(rng.integers(len(month_days)))]
                if rng.random() < 0.8:
                    c = pool[int(rng.choice(len(pool), p=p))]
                    kind = _pick(rng, m.SIGNAL_TYPE_WEIGHTS)
                    self.signals.append(self._signal(rng, when, c, kind))
                else:
                    industry = _pick(rng, m.INDUSTRY_WEIGHTS)
                    country = _pick(rng, m.COUNTRY_WEIGHTS)
                    kind = "Funding" if rng.random() < 0.5 else "Expansion"
                    self.signals.append(
                        {
                            "date": when,
                            "customer_id": None,
                            "industry": industry,
                            "country": country,
                            "type": kind,
                            "headline": f"{industry} producers in {COUNTRY_NAMES[country]} "
                            "announce a new investment programme",
                            "est_value": round(_lognormal(rng, *m.SIGNAL_VALUE[kind]), -5),
                        }
                    )

    def _signal(
        self,
        rng: np.random.Generator,
        when: date,
        c: Customer,
        kind: str,
        place: str | None = None,
        value: float | None = None,
    ) -> dict[str, Any]:
        city = place or self.names.city(c.country)
        facility = self.names.facility(c.industry)
        headline = {
            "New plant": f"{c.name} to build a new {facility} in {city}",
            "Expansion": f"{c.name} announces expansion of its {city} {facility}",
            "Funding": f"{c.name} secures new growth funding",
            "Safety incident": f"{c.name} reports a safety incident at its {city} site",
            "Shutdown": f"{c.name} plans a temporary shutdown at its {city} site",
        }[kind]
        if value is None and kind in m.SIGNAL_VALUE:
            value = round(_lognormal(rng, *m.SIGNAL_VALUE[kind]), -5)
        return {
            "date": when,
            "customer_id": c.customer_id,
            "industry": c.industry,
            "country": c.country,
            "type": kind,
            "headline": headline,
            "est_value": value,
        }

    def gen_story_signals(self) -> None:
        rng = self.rng("stories")
        for s in self.s1:
            segment = [c for c in self.customers if c.story == s.id]
            segment.sort(key=lambda c: (c.installed_base != "Large", -c.greenfield_rate))
            chosen = segment[: s.signal_customers]
            for k, c in enumerate(chosen):
                mo = add_months(s.start_month, k - 1)
                when = mo + timedelta(days=int(rng.integers(3, 25)))
                place = str(rng.choice(US_PLACES)) if s.signal_region == "US" else s.signal_region
                value = round(_lognormal(rng, 200_000_000, 0.3), -5)
                self.signals.append(self._signal(rng, when, c, s.signal_type, place, value))
            self.answer[s.id] = {
                "keys": {"country": s.country, "industry": s.industry, "order_type": s.order_type},
                "customer_ids": sorted(c.customer_id for c in chosen),
                "segment_customer_ids": sorted(c.customer_id for c in segment),
            }
        for s in self.s4:
            c = next(c for c in self.customers if c.story == s.id)
            n = len(s.signal_types)
            for k, (kind, mo) in enumerate(zip(s.signal_types, s.signal_months, strict=False)):
                when = mo + timedelta(days=int(rng.integers(3, 25)))
                share = 0.6 if k == 0 else 0.4 / max(1, n - 1)
                value = round(s.signal_value_eur * share, -5)
                self.signals.append(self._signal(rng, when, c, kind, value=value))
            self.answer[s.id] = {"keys": {"customer_id": c.customer_id}}

    # ------------------------------------------------------------ sales and plan
    def invoice_split(self, o: dict[str, Any]) -> list[tuple[date, float]]:
        when: date = o["date"]
        mo = month_start(when)
        months = o.get("_invoice_months")
        if months is None:
            small = o["value"] < m.LARGE_ORDER_EUR
            months = 1 if small else m.INVOICE_MONTHS[o["order_type"]]
        if months == 1 and o["order_type"] == MS and when.day >= m.MS_LATE_DAY:
            mo = add_months(mo, 1)
        cents = round(o["value"] * 100)
        part, rest = divmod(cents, months)
        return [
            (add_months(mo, k), (part + (rest if k == months - 1 else 0)) / 100)
            for k in range(months)
        ]

    def build_sales(self) -> dict[tuple[date, str, str, str], float]:
        sales: dict[tuple[date, str, str, str], float] = defaultdict(float)
        for o in self.orders:
            for mo, amount in self.invoice_split(o):
                if self.first_month <= mo <= self.last_closed:
                    sales[(mo, o["customer_id"], o["product_line"], o["order_type"])] += amount
        return sales

    def build_plan(self) -> dict[tuple[date, str, str], float]:
        """Expected invoiced sales (no stories) plus a yearly stretch target."""
        invoiced: dict[tuple[date, str, str], float] = defaultdict(float)
        for (country, pl, kind, mo), value in self.expected.items():
            if kind == MS:
                spread = [(mo, 0.75), (add_months(mo, 1), 0.25)]
            elif kind == "catalogue":
                spread = [(mo, 1.0)]
            else:
                n = m.INVOICE_MONTHS[kind]
                spread = [(add_months(mo, k), 1 / n) for k in range(n)]
            for target, share in spread:
                invoiced[(target, country, pl)] += value * share
        rng = self.rng("plan")
        stretch: dict[tuple[str, str, int], float] = {}
        plan: dict[tuple[date, str, str], float] = {}
        for (mo, country, pl), value in sorted(invoiced.items()):
            if not self.first_month <= mo <= self.plan_end:
                continue
            key = (country, pl, mo.year)
            if key not in stretch:
                stretch[key] = 1 + rng.normal(m.PLAN_STRETCH_MEAN, m.PLAN_STRETCH_SD)
            plan[(mo, country, pl)] = round(value * stretch[key], -3)
        return plan

    def add_big_order(self, sales: dict, plan: dict) -> None:
        """Story 5: one large project order that hides the repeat-business gap."""
        rng = self.rng("stories", 5)
        for s in self.s5:

            def window(start: date, s: MaskedShortfall = s) -> tuple[list[date], float, float]:
                months = [add_months(start, k) for k in range(s.invoice_months)]
                visible = [mo for mo in months if mo <= self.last_closed]
                plan_sum = sum(
                    v
                    for (mo, country, _), v in plan.items()
                    if country == s.country and mo in visible
                )
                actual = sum(
                    v
                    for (mo, cid, _, _), v in sales.items()
                    if mo in visible and self._country_of[cid] == s.country
                )
                return months, plan_sum, actual

            # Normal project swings can hide the gap in a given month, so the order may
            # move one month earlier if all its invoices still fall in closed months.
            starts = [add_months(s.big_order_month, -1), s.big_order_month]
            starts = [
                st
                for st in starts
                if st >= s.start_month and add_months(st, s.invoice_months - 1) <= self.last_closed
            ] or [s.big_order_month]
            start = max(starts, key=lambda st: window(st)[1] - window(st)[2])
            months, plan_sum, actual = window(start)
            visible = [mo for mo in months if mo <= self.last_closed]
            if s.big_order_value_eur == "auto":
                gap = plan_sum - actual
                value = max(gap, 0.0) + 0.01 * plan_sum
                value *= len(months) / max(1, len(visible))
            else:
                value = s.big_order_value_eur
            candidates = [
                c
                for c in self.customers
                if c.country == s.country and c.installed_base == "Large" and c.story is None
            ]
            c = candidates[int(rng.integers(len(candidates)))]
            when = next_business_day(start + timedelta(days=7))
            order = self.make_order(
                rng, c, when, s.big_order_product_line, s.big_order_type, value, s.id
            )
            if order is None:
                raise ValueError(f"{s.id}: big order value {value:,.0f} is below one unit")
            order["_invoice_months"] = s.invoice_months
            order["_big"] = True
            self.orders.append(order)
            for mo, amount in self.invoice_split(order):
                if self.first_month <= mo <= self.last_closed:
                    key = (mo, c.customer_id, order["product_line"], order["order_type"])
                    sales[key] += amount
            qdate = next_business_day(when - timedelta(days=60))
            self.quotes.append(
                {
                    "date": qdate,
                    "customer_id": c.customer_id,
                    "country": c.country,
                    "product_line": s.big_order_product_line,
                    "industry": c.industry,
                    "order_type": s.big_order_type,
                    "value": round(order["value"] * 1.02, -2),
                    "outcome": "Won",
                    "loss_reason": None,
                    "days_to_follow_up": round(self.country_follow_up[c.country]),
                    "salesperson_id": c.salesperson_id,
                }
            )
            self.answer[s.id] = {
                "keys": {"country": s.country},
                "big_order_customer": c.customer_id,
                "invoice_months": [mo.isoformat() for mo in months],
            }

    # ------------------------------------------------------------ output
    def run(self) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
        self.build_customers()
        self._country_of = {c.customer_id: c.country for c in self.customers}
        self.gen_repeat_business()
        self.gen_catalogue()
        self.gen_projects()
        self.gen_signals()
        self.gen_story_signals()
        sales = self.build_sales()
        plan = self.build_plan()
        self.add_big_order(sales, plan)
        return self._frames(sales, plan), self._answer_key()

    def _frames(self, sales: dict, plan: dict) -> dict[str, pd.DataFrame]:
        visible = [o for o in self.orders if self.first_month <= o["date"] <= self.as_of]
        visible.sort(key=lambda o: (o["date"], o["customer_id"], o["product_line"], o["value"]))
        for n, o in enumerate(visible, start=1):
            o["order_id"] = f"O{n:07d}"
            if o.get("_big"):
                for s in self.s5:
                    self.answer[s.id]["big_order_id"] = o["order_id"]
                    self.answer[s.id]["big_order_value"] = o["value"]
        self.quotes.sort(key=lambda q: (q["date"], q["customer_id"], q["value"]))
        for n, q in enumerate(self.quotes, start=1):
            q["quote_id"] = f"Q{n:07d}"
        self.signals.sort(key=lambda g: (g["date"], g["headline"]))
        for n, g in enumerate(self.signals, start=1):
            g["signal_id"] = f"G{n:06d}"

        customers = pd.DataFrame(
            [
                {
                    "customer_id": c.customer_id,
                    "name": c.name,
                    "industry": c.industry,
                    "country": c.country,
                    "installed_base": c.installed_base,
                }
                for c in sorted(self.customers, key=lambda c: c.customer_id)
            ]
        )
        sales_rows = [
            {
                "month": mo,
                "country": self._country_of[cid],
                "business_unit": BUSINESS_UNIT_BY_PRODUCT_LINE[pl],
                "product_line": pl,
                "industry": self._industry_of(cid),
                "customer_id": cid,
                "order_type": ot,
                "invoiced_value": round(v, 2),
            }
            for (mo, cid, pl, ot), v in sorted(sales.items())
        ]
        plan_rows = [
            {"month": mo, "country": country, "product_line": pl, "plan_value": v}
            for (mo, country, pl), v in sorted(plan.items())
        ]
        frames = {
            "customers": customers,
            "orders": pd.DataFrame(visible),
            "sales": pd.DataFrame(sales_rows),
            "plan": pd.DataFrame(plan_rows),
            "quotes": pd.DataFrame(self.quotes),
            "signals": pd.DataFrame(self.signals),
        }
        for name, frame in frames.items():
            frames[name] = frame.loc[:, list(TABLES_BY_NAME[name].column_names)]
        frames["quotes"]["days_to_follow_up"] = frames["quotes"]["days_to_follow_up"].astype(
            "Int64"
        )
        return frames

    def _industry_of(self, customer_id: str) -> str:
        if not hasattr(self, "_industry_map"):
            self._industry_map = {c.customer_id: c.industry for c in self.customers}
        return self._industry_map[customer_id]

    def _answer_key(self) -> dict[str, Any]:
        for s in self.s2:
            self.answer[s.id] = {
                "keys": {"product_line": s.product_line, "countries": list(s.countries)}
            }
        for s in self.s3:
            c = next(c for c in self.customers if c.story == s.id)
            self.answer[s.id] = {"keys": {"customer_id": c.customer_id}}
        for s in self.s6:
            self.answer[s.id] = {"keys": {"country": s.country}}
        stories = []
        for s in self.s1 + self.s2 + self.s3 + self.s4 + self.s5 + self.s6:
            entry = {"id": s.id, "kind": s.kind, "detector": s.detector, "title": s.title}
            stories.append(entry | self.answer.get(s.id, {}))
        stories.sort(key=lambda e: e["id"])
        return {
            "note": "Answer key for tests. Not part of the data contract; the app never reads it.",
            "seed": self.ds.seed,
            "as_of": self.as_of.isoformat(),
            "first_month": self.first_month.isoformat(),
            "last_closed_month": self.last_closed.isoformat(),
            "stories": stories,
        }


def generate(ds: DatasetSpec, stories: StoriesSpec, out_dir: Path) -> GenerateResult:
    """Generate the six CSVs and the answer key into out_dir (files are overwritten)."""
    started = time.perf_counter()
    frames, answer_key = Generator(ds, stories).run()
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in frames.items():
        frame.to_csv(out_dir / f"{name}.csv", index=False, lineterminator="\n")
    (out_dir / ANSWER_KEY_FILE).write_text(json.dumps(answer_key, indent=2), encoding="utf-8")
    return GenerateResult(
        out_dir=out_dir,
        row_counts={name: len(f) for name, f in frames.items()},
        seconds=time.perf_counter() - started,
        answer_key=answer_key,
    )
