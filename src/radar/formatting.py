"""Number formatting shared by the UI, the brief and fact packs.

One formatter per kind of number, so the brief and the live view always print the
same value the same way.
"""

from __future__ import annotations

MINUS = chr(0x2212)  # typographic minus, easier to read than a hyphen


def _sign(x: float, signed: bool) -> str:
    if x < 0:
        return MINUS
    return "+" if signed and x > 0 else ""


def eur(x: float, signed: bool = False) -> str:
    """€4.2m, €850k, €1,200; negative values get a minus sign."""
    a = abs(x)
    if a >= 1_000_000:
        body = f"{a / 1_000_000:.1f}m"
    elif a >= 10_000:
        body = f"{a / 1_000:.0f}k"
    elif a >= 1_000:
        body = f"{a / 1_000:.1f}k"
    else:
        body = f"{a:,.0f}"
    return f"{_sign(x, signed)}€{body}"


def pct(x: float, signed: bool = True) -> str:
    """Fraction to percent: -0.583 -> -58%, 0.054 -> +5.4%."""
    p = abs(x) * 100
    body = f"{p:.1f}%" if p < 10 else f"{p:.0f}%"
    if body in ("0.0%", "0%"):
        return "0%"
    return f"{_sign(x, signed)}{body}"


def pp(x: float) -> str:
    """Change in percentage points: -0.16 -> -16 pp."""
    p = x * 100
    body = f"{abs(p):.1f} pp" if abs(p) < 10 else f"{abs(p):.0f} pp"
    return f"{_sign(x, True)}{body}"


def count(x: float) -> str:
    return f"{x:,.0f}"


def days(x: float) -> str:
    return f"{x:.0f} day" if round(x) == 1 else f"{x:.0f} days"


def delta_pct(x: float) -> str:
    """Change shown next to a KPI: +3.2%, -4.1%. ASCII sign, as the live view prints it."""
    return f"{x * 100:+.1f}%"
