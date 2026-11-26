"""Assumptions behind the synthetic baseline. All money in EUR.

The baseline is "normal business": seasonality, industry trends, price drift and
random noise. The six stories are applied on top of it in generator.py.
"""

from __future__ import annotations

# Share of customers by country (percent).
COUNTRY_WEIGHTS: dict[str, float] = {
    "UK": 13,
    "IE": 5,
    "DE": 17,
    "NL": 8,
    "BE": 6,
    "FR": 12,
    "IT": 10,
    "ES": 8,
    "CH": 5,
    "NO": 4,
    "SE": 5,
    "PL": 7,
}

INDUSTRY_WEIGHTS: dict[str, float] = {
    "Life sciences": 14,
    "Chemicals": 16,
    "Specialty chemicals": 12,
    "Refining": 10,
    "LNG & gas": 9,
    "Power": 14,
    "Data centres": 13,
    "Sustainable fuels": 12,
}

# Some countries lean towards some industries.
COUNTRY_INDUSTRY_TILT: dict[str, dict[str, float]] = {
    "IE": {"Life sciences": 3.0, "Data centres": 1.5},
    "CH": {"Life sciences": 2.5, "Specialty chemicals": 1.5},
    "NO": {"LNG & gas": 3.0},
    "NL": {"Chemicals": 1.8, "Specialty chemicals": 1.5, "Data centres": 1.3},
    "BE": {"Chemicals": 1.8, "Specialty chemicals": 1.5},
    "DE": {"Chemicals": 1.5},
    "SE": {"Sustainable fuels": 1.5, "Data centres": 1.5},
    "PL": {"Power": 1.5, "Refining": 1.3},
    "UK": {"LNG & gas": 1.3},
}

INSTALLED_BASE_WEIGHTS: dict[str, float] = {"Large": 20, "Small": 45, "None": 35}

# Yearly value growth by industry (orders, before noise).
INDUSTRY_GROWTH: dict[str, float] = {
    "Life sciences": 0.05,
    "Chemicals": -0.01,
    "Specialty chemicals": 0.04,
    "Refining": -0.03,
    "LNG & gas": 0.03,
    "Power": 0.06,
    "Data centres": 0.14,
    "Sustainable fuels": 0.12,
}
CUSTOMER_GROWTH_SD = 0.04  # each customer's own trend around its industry

# Capital projects per year scale with how much the industry is investing.
INDUSTRY_CAPEX: dict[str, float] = {
    "Life sciences": 1.4,
    "Chemicals": 0.8,
    "Specialty chemicals": 0.9,
    "Refining": 0.6,
    "LNG & gas": 1.0,
    "Power": 1.2,
    "Data centres": 1.8,
    "Sustainable fuels": 1.5,
}

# Month-of-year multipliers (Jan..Dec); average 1.0. Q-ends and December are
# strong, August is the summer dip.
SEASONALITY = (0.86, 0.93, 1.10, 0.96, 1.00, 1.10, 0.95, 0.72, 1.04, 1.06, 1.05, 1.23)

# Maintenance & spares spend per year: (median, lognormal sigma) by installed base.
MS_ANNUAL: dict[str, tuple[float, float]] = {"Large": (1_200_000, 0.5), "Small": (180_000, 0.6)}
# Small catalogue purchases by customers with no installed base.
CATALOGUE_ANNUAL = (20_000, 0.6)
# Large sites buy part of their spares through monthly frame-agreement call-offs.
FRAME_SHARE: dict[str, float] = {"Large": 0.5}
FRAME_NOISE = 0.05
CATALOGUE_LINES: dict[str, float] = {
    "Test & measurement": 0.4,
    "Measurement instruments": 0.35,
    "Safety & productivity tools": 0.25,
}

# Project opportunities (quotes) per year: (greenfield, site expansion) by installed base.
PROJECT_RATES: dict[str, tuple[float, float]] = {
    "Large": (5.0, 14.0),
    "Small": (1.4, 5.0),
    "None": (1.0, 0.6),
}

# Typical order or quote size: (median, lognormal sigma).
MS_ORDER_SIZE: dict[str, tuple[float, float]] = {
    "Control systems & software": (15_000, 0.6),
    "Measurement instruments": (6_000, 0.6),
    "Valves & actuators": (8_000, 0.6),
    "Test & measurement": (5_000, 0.6),
    "Safety & productivity tools": (2_000, 0.6),
}
CATALOGUE_ORDER_SIZE = (3_000, 0.6)
PROJECT_SIZE: dict[str, tuple[float, float]] = {
    "Greenfield project": (200_000, 0.6),
    "Site expansion": (60_000, 0.6),
}

# Product line mix: average share and how much customers vary (Dirichlet concentration).
MS_MIX: dict[str, float] = {
    "Control systems & software": 0.20,
    "Measurement instruments": 0.25,
    "Valves & actuators": 0.25,
    "Test & measurement": 0.15,
    "Safety & productivity tools": 0.15,
}
MS_MIX_CONCENTRATION = 20.0
PROJECT_MIX: dict[str, dict[str, float]] = {
    "Greenfield project": {
        "Control systems & software": 0.35,
        "Measurement instruments": 0.25,
        "Valves & actuators": 0.20,
        "Safety & productivity tools": 0.10,
        "Test & measurement": 0.10,
    },
    "Site expansion": {
        "Measurement instruments": 0.30,
        "Valves & actuators": 0.25,
        "Control systems & software": 0.20,
        "Test & measurement": 0.15,
        "Safety & productivity tools": 0.10,
    },
}

# Days from quote to decision: (min, max) by order type.
DECISION_LAG_DAYS: dict[str, tuple[int, int]] = {
    "Greenfield project": (30, 90),
    "Site expansion": (15, 45),
}
WON_VALUE_FACTOR = (0.95, 1.0)  # final order value vs quoted value
AUGUST_DELAY_PROB = 0.5  # summer holidays push some August decisions into September

# Larger spares orders are quoted first; customers sometimes buy elsewhere.
MS_QUOTE_MIN_EUR = 10_000
MS_QUOTE_WIN = 0.65
MS_QUOTE_LEAD_DAYS = (3, 20)
MS_LOSS_REASONS: dict[str, float] = {
    "Price": 0.35,
    "Lead time": 0.30,
    "Technical fit": 0.10,
    "Incumbent supplier": 0.25,
}

WIN_RATE_MEAN, WIN_RATE_SD = 0.40, 0.03  # by country
FOLLOW_UP_DAYS_MEAN, FOLLOW_UP_DAYS_SD = 4.0, 0.4  # by country
FOLLOW_UP_GAMMA_SHAPE = 4.0
LOSS_REASONS: dict[str, float] = {
    "Price": 0.30,
    "Lead time": 0.20,
    "Technical fit": 0.15,
    "Incumbent supplier": 0.25,
    "Project cancelled": 0.10,
}

# Unit list price at the start of the data, lognormal sigma for the mix inside a
# line, and standard cost as a share of list price.
LIST_PRICE: dict[str, tuple[float, float]] = {
    "Control systems & software": (18_000, 0.5),
    "Measurement instruments": (2_800, 0.4),
    "Valves & actuators": (3_500, 0.5),
    "Test & measurement": (6_000, 0.5),
    "Safety & productivity tools": (900, 0.4),
}
COST_RATIO: dict[str, float] = {
    "Control systems & software": 0.40,
    "Measurement instruments": 0.50,
    "Valves & actuators": 0.55,
    "Test & measurement": 0.48,
    "Safety & productivity tools": 0.45,
}
PRICE_DRIFT_PER_YEAR = 0.03
DISCOUNT: dict[str, tuple[float, float]] = {  # (mean, sd) by order type
    "Maintenance & spares": (0.10, 0.04),
    "Site expansion": (0.18, 0.05),
    "Greenfield project": (0.25, 0.05),
}

# Invoicing: small orders in one month; larger projects spread over months.
LARGE_ORDER_EUR = 50_000
INVOICE_MONTHS: dict[str, int] = {
    "Maintenance & spares": 1,
    "Site expansion": 2,
    "Greenfield project": 4,
}
MS_LATE_DAY = 25  # spares ordered from this day on are invoiced next month

# Plan: expected sales plus a stretch target set per year, country and product line.
PLAN_STRETCH_MEAN, PLAN_STRETCH_SD = 0.01, 0.02

# External signals (noise), per month on average.
SIGNALS_PER_MONTH = 8
SIGNAL_TYPE_WEIGHTS: dict[str, float] = {
    "Expansion": 0.35,
    "New plant": 0.12,
    "Funding": 0.18,
    "Safety incident": 0.17,
    "Shutdown": 0.18,
}
SIGNAL_VALUE: dict[str, tuple[float, float]] = {  # (median, sigma); others have no value
    "New plant": (120_000_000, 0.5),
    "Expansion": (25_000_000, 0.7),
    "Funding": (15_000_000, 0.7),
}

WARMUP_MONTHS = 8  # simulated before the window so early months are not short of invoices
