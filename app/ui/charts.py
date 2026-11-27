"""Chart styling. One € axis per chart, thin marks, hairline grid, legend for 2+ series,
crosshair tooltip, and a direct label on the series that matters. Colours are the
validated reference palette (slot 1 blue, slot 2 orange); plan is a neutral reference.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from radar import formatting as fmt

INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
SALES = "#257de0"  # categorical slot 1
LAST_YEAR = "#f47230"  # categorical slot 2 (below 3:1: relieved by legend + table view)
PLAN = "#666666"  # reference line, neutral ink
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"

PLOTLY_CONFIG = {"displayModeBar": False}


def _style(fig: go.Figure, height: int = 320, legend: bool = True) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 8, "r": 90, "t": 36 if legend else 12, "b": 8},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": FONT, "color": INK, "size": 13},
        hovermode="x unified",
        hoverlabel={"bgcolor": SURFACE, "font": {"color": INK}, "bordercolor": AXIS},
        showlegend=legend,
        legend={"orientation": "h", "x": 0, "y": 1.12, "font": {"color": INK_2}},
    )
    fig.update_xaxes(
        showgrid=False,
        linecolor=AXIS,
        ticks="",
        tickfont={"color": INK_2},
        tickformat="%b %Y",
        dtick="M3",
        showspikes=True,
        spikecolor=AXIS,
        spikethickness=1,
        spikedash="solid",
        spikemode="across",
    )
    fig.update_yaxes(
        gridcolor=GRID,
        gridwidth=1,
        zeroline=False,
        linecolor=AXIS,
        tickprefix="€",
        tickformat="~s",
        tickfont={"color": INK_2},
        rangemode="tozero",
    )
    return fig


def _eur_labels(values: Iterable[Any]) -> list[str]:
    return ["n/a" if pd.isna(v) else fmt.eur(float(v)) for v in values]


def sales_vs_plan(df: pd.DataFrame, with_plan: bool) -> go.Figure:
    """Invoiced sales by month, with the same month last year and plan."""
    fig = go.Figure()
    series = [
        ("Invoiced sales", "sales", SALES, 2.5),
        ("Last year", "sales_last_year", LAST_YEAR, 2),
    ]
    if with_plan:
        series.append(("Plan", "plan", PLAN, 1.5))
    for name, col, color, width in series:
        fig.add_trace(
            go.Scatter(
                x=df["month"],
                y=df[col],
                name=name,
                mode="lines",
                line={"color": color, "width": width},
                customdata=_eur_labels(df[col]),
                hovertemplate=f"{name}: %{{customdata}}<extra></extra>",
            )
        )
    last = df.dropna(subset=["sales"]).tail(1)
    if not last.empty:
        fig.add_annotation(
            x=last["month"].iloc[0],
            y=float(last["sales"].iloc[0]),
            text=f"Sales {fmt.eur(float(last['sales'].iloc[0]))}",
            showarrow=False,
            xanchor="left",
            xshift=8,
            font={"color": INK, "size": 12},
        )
    fig = _style(fig)
    # A line chart reads change, not magnitude: fit the axis to the data, not to zero.
    fig.update_yaxes(rangemode="normal")
    return fig


def orders_booked(df: pd.DataFrame, as_of: date) -> go.Figure:
    """Orders booked by month; the current, unfinished month is drawn lighter and labelled."""
    current = pd.Timestamp(as_of.replace(day=1))
    months = pd.to_datetime(df["month"])
    opacity = [0.4 if m == current else 1.0 for m in months]
    fig = go.Figure(
        go.Bar(
            x=months,
            y=df["orders"],
            name="Orders booked",
            marker={"color": SALES, "opacity": opacity, "cornerradius": 4},
            customdata=_eur_labels(df["orders"]),
            hovertemplate="Orders booked: %{customdata}<extra></extra>",
        )
    )
    if current in set(months):
        value = float(df.loc[months == current, "orders"].iloc[0])
        fig.add_annotation(
            x=current,
            y=value / 2,
            text=f"to {as_of:%d %b}",
            showarrow=False,
            xanchor="left",
            xshift=14,  # beside the bar, clear of its neighbours
            font={"color": INK_2, "size": 11},
        )
    fig.update_layout(bargap=0.35)
    fig = _style(fig, height=280, legend=False)
    pad = pd.Timedelta(days=20)
    fig.update_xaxes(range=[months.min() - pad, months.max() + pad])  # no empty future ticks
    return fig


NO_SIGNAL = "#9c9c9c"  # neutral context points
QUADRANTS = {  # label, x, y (paper-free data coords), anchor
    "Break in": (-0.45, 1.0, "left"),
    "Grow": (2.45, 1.0, "right"),
    "Visit less": (-0.45, -0.95, "left"),
    "Defend": (2.45, -0.95, "right"),
}
BASE_X = {"None": 0.0, "Small": 1.0, "Large": 2.0}


def white_space(df: pd.DataFrame, labelled: dict[str, str]) -> go.Figure:
    """Installed base (low to high) against spend trend; investment signals highlighted.

    `labelled` maps customer_id -> short label for the few customers worth naming.
    """
    d = df.copy()
    # Spread points inside their installed-base band, the same way on every render.
    jitter = d["customer_id"].map(lambda c: (int(c[1:]) * 7919 % 1000) / 1000 - 0.5) * 0.7
    d["x"] = d["installed_base"].map(lambda b: BASE_X[b]) + jitter
    d["y"] = d["spend_trend"].fillna(2.0).clip(-1.0, 2.0)
    d["hover"] = [
        f"<b>{n}</b><br>{ib} installed base · {ind}, {cty}<br>Spend 12 months: {fmt.eur(s)}"
        f"<br>Trend: {'new' if pd.isna(t) else fmt.pct(t)}<br>Investment signals: {sig}"
        f"<br>Quotes 12 months: {qt}"
        for n, ib, ind, cty, s, t, sig, qt in zip(
            d.name,
            d.installed_base,
            d.industry,
            d.country,
            d.spend_12m,
            d.spend_trend,
            d.investment_signals,
            d.quotes_12m,
            strict=True,
        )
    ]
    fig = go.Figure()
    for name, mask, color, size, symbol in (
        ("No investment signal", d.investment_signals == 0, NO_SIGNAL, 7, "circle"),
        ("Investment signal in the last year", d.investment_signals > 0, SALES, 11, "diamond"),
    ):
        part = d[mask]
        fig.add_trace(
            go.Scatter(
                x=part.x,
                y=part.y,
                mode="markers",
                name=name,
                text=part.hover,
                hovertemplate="%{text}<extra></extra>",
                marker={
                    "color": color,
                    "size": size,
                    "symbol": symbol,
                    "line": {"color": SURFACE, "width": 1.5},
                    "opacity": 0.55 if color == NO_SIGNAL else 1.0,
                },
            )
        )
    fig.add_vline(x=1.5, line={"color": AXIS, "width": 1})
    fig.add_hline(y=0, line={"color": AXIS, "width": 1})
    for label, (x, y, anchor) in QUADRANTS.items():
        fig.add_annotation(
            x=x,
            y=y,
            text=f"<b>{label}</b>",
            showarrow=False,
            xanchor=anchor,
            font={"color": INK_2, "size": 13},
        )
    for cid, text in labelled.items():
        row = d[d.customer_id == cid]
        if not row.empty:
            fig.add_annotation(
                x=float(row.x.iloc[0]),
                y=float(row.y.iloc[0]),
                text=text,
                showarrow=True,
                arrowhead=0,
                arrowcolor=AXIS,
                ax=40,
                ay=-28,
                font={"color": INK, "size": 12},
                bgcolor=SURFACE,
            )
    fig = _style(fig, height=520)
    fig.update_layout(hovermode="closest")
    fig.update_xaxes(
        tickmode="array",
        tickvals=[0, 1, 2],
        ticktext=["None", "Small", "Large"],
        title={"text": "Installed base (low to high)", "font": {"color": INK_2}},
        range=[-0.55, 2.55],
        showspikes=False,
        tickformat=None,
        dtick=None,
    )
    fig.update_yaxes(
        tickformat=".0%",
        tickprefix="",
        rangemode="normal",
        range=[-1.08, 2.12],
        title={"text": "Spend trend, last 12 months vs prior 12", "font": {"color": INK_2}},
    )
    return fig


# ---------------------------------------------------------------- chat answers
_SERIES = (SALES, LAST_YEAR, PLAN)
_NUMERIC_KINDS = ("money", "count", "number", "days", "percent", "change")


def chat_chart(df: pd.DataFrame, kinds: dict[str, str]) -> go.Figure | None:
    """A simple chart for a chat answer when the shape is obvious, else None.

    Months or dates plus up to three numbers of one kind: lines. One label column plus a
    number, at most 25 rows: horizontal bars, largest on top.
    """
    if len(df) < 2:
        return None
    time_cols = [c for c in df.columns if kinds.get(str(c)) in ("month", "date")]
    text_cols = [c for c in df.columns if kinds.get(str(c)) == "text"]
    nums = [c for c in df.columns if kinds.get(str(c)) in _NUMERIC_KINDS]
    if not nums:
        return None
    kind = kinds[str(nums[0])]
    nums = [c for c in nums if kinds[str(c)] == kind][:3]
    money = kind == "money"
    pct = kind in ("percent", "change")

    if len(time_cols) == 1 and not text_cols:
        x = pd.to_datetime(df[time_cols[0]])
        fig = go.Figure()
        for col, colour in zip(nums, _SERIES, strict=False):
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=df[col],
                    name=str(col),
                    mode="lines+markers",
                    line={"color": colour, "width": 2},
                    marker={"size": 5},
                )
            )
        _style(fig, height=300, legend=len(nums) > 1)
        fig.update_xaxes(dtick="M3" if len(df) > 8 else "M1")
    elif len(text_cols) == 1 and not time_cols and len(df) <= 25:
        d = df.sort_values(nums[0])
        fig = go.Figure(
            go.Bar(
                x=d[nums[0]],
                y=d[text_cols[0]].astype(str),
                orientation="h",
                marker={"color": SALES},
                name=str(nums[0]),
            )
        )
        _style(fig, height=max(220, 28 * len(d) + 60), legend=False)
        fig.update_layout(hovermode="y unified")
        fig.update_xaxes(
            tickformat="~s", dtick=None, showgrid=True, gridcolor=GRID, showspikes=False
        )
        fig.update_yaxes(tickprefix="", tickformat="", gridcolor=SURFACE, rangemode=None)
        if money:
            fig.update_xaxes(tickprefix="€")
        elif pct:
            fig.update_xaxes(tickformat=".0%")
        return fig
    else:
        return None
    if not money:
        fig.update_yaxes(tickprefix="", tickformat=".0%" if pct else "~s")
    return fig
