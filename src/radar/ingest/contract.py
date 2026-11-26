"""The data contract: the six CSV files the app accepts, column by column.

This is the single definition of the input format. The validator, the loader, the
generator and the docs (`radar contract`) all read from here, so a change in one
place shows up everywhere.

Columns marked `added` are not in the original brief; the reason is recorded.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

CONTRACT_VERSION = "1.0"

ColType = Literal["VARCHAR", "DATE", "INTEGER", "DOUBLE"]

COUNTRIES: tuple[str, ...] = (
    "UK",
    "IE",
    "DE",
    "NL",
    "BE",
    "FR",
    "IT",
    "ES",
    "CH",
    "NO",
    "SE",
    "PL",
)

PRODUCT_LINES: tuple[str, ...] = (
    "Control systems & software",
    "Measurement instruments",
    "Valves & actuators",
    "Test & measurement",
    "Safety & productivity tools",
)

# Each product line belongs to exactly one business unit (fictional names).
BUSINESS_UNIT_BY_PRODUCT_LINE: dict[str, str] = {
    "Control systems & software": "Process Systems",
    "Measurement instruments": "Field Devices",
    "Valves & actuators": "Field Devices",
    "Test & measurement": "Test & Safety",
    "Safety & productivity tools": "Test & Safety",
}
BUSINESS_UNITS: tuple[str, ...] = tuple(dict.fromkeys(BUSINESS_UNIT_BY_PRODUCT_LINE.values()))

INDUSTRIES: tuple[str, ...] = (
    "Life sciences",
    "Chemicals",
    "Specialty chemicals",
    "Refining",
    "LNG & gas",
    "Power",
    "Data centres",
    "Sustainable fuels",
)

ORDER_TYPES: tuple[str, ...] = ("Greenfield project", "Site expansion", "Maintenance & spares")
INSTALLED_BASE: tuple[str, ...] = ("None", "Small", "Large")
QUOTE_OUTCOMES: tuple[str, ...] = ("Won", "Lost", "Open")
LOSS_REASONS: tuple[str, ...] = (
    "Price",
    "Lead time",
    "Technical fit",
    "Incumbent supplier",
    "Project cancelled",
)
SIGNAL_TYPES: tuple[str, ...] = ("New plant", "Expansion", "Funding", "Safety incident", "Shutdown")


@dataclass(frozen=True)
class Column:
    name: str
    type: ColType
    description: str
    nullable: bool = False
    allowed: tuple[str, ...] | None = None
    min_value: float | None = None
    month_start: bool = False
    added: str | None = None  # why the column was added to the brief's data model


@dataclass(frozen=True)
class ForeignKey:
    column: str
    ref_table: str
    ref_column: str


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    foreign_keys: tuple[ForeignKey, ...] = ()

    @property
    def file_name(self) -> str:
        return f"{self.name}.csv"

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(f"{self.name}.{name}")


_CUSTOMER_FK = ForeignKey("customer_id", "customers", "customer_id")


def _country(desc: str = "Country code.") -> Column:
    return Column("country", "VARCHAR", desc, allowed=COUNTRIES)


def _industry(nullable: bool = False) -> Column:
    return Column(
        "industry", "VARCHAR", "Customer industry.", nullable=nullable, allowed=INDUSTRIES
    )


def _product_line() -> Column:
    return Column("product_line", "VARCHAR", "Product line.", allowed=PRODUCT_LINES)


def _order_type() -> Column:
    return Column("order_type", "VARCHAR", "Type of order.", allowed=ORDER_TYPES)


def _customer_id(nullable: bool = False, added: str | None = None) -> Column:
    return Column(
        "customer_id",
        "VARCHAR",
        "Customer key (customers.customer_id).",
        nullable=nullable,
        added=added,
    )


CUSTOMERS = Table(
    name="customers",
    description="One row per fictional customer site.",
    columns=(
        Column("customer_id", "VARCHAR", "Customer key."),
        Column("name", "VARCHAR", "Fictional customer name."),
        _industry(),
        _country(),
        Column(
            "installed_base",
            "VARCHAR",
            "How much of our equipment the customer already runs.",
            allowed=INSTALLED_BASE,
        ),
    ),
    primary_key=("customer_id",),
)

ORDERS = Table(
    name="orders",
    description="One row per booked order line.",
    columns=(
        Column(
            "order_id",
            "VARCHAR",
            "Order line key.",
            added="Lets every alert link back to exact rows.",
        ),
        Column("date", "DATE", "Booking date."),
        _country(),
        Column(
            "business_unit",
            "VARCHAR",
            "Business unit; fixed by product line.",
            allowed=BUSINESS_UNITS,
        ),
        _product_line(),
        _industry(),
        _customer_id(),
        _order_type(),
        Column("value", "DOUBLE", "Order value in EUR (units x net_price).", min_value=0),
        Column("units", "INTEGER", "Units ordered.", min_value=1),
        Column("list_price", "DOUBLE", "List price per unit in EUR.", min_value=0),
        Column("net_price", "DOUBLE", "Price per unit after discount, in EUR.", min_value=0),
        Column(
            "unit_cost",
            "DOUBLE",
            "Standard cost per unit in EUR.",
            min_value=0,
            added="Needed to show margin (story 2: 'margin looks fine').",
        ),
        Column("salesperson_id", "VARCHAR", "Salesperson key."),
    ),
    primary_key=("order_id",),
    foreign_keys=(_CUSTOMER_FK,),
)

SALES = Table(
    name="sales",
    description="Invoiced value by month. Variance to plan is measured on this table.",
    columns=(
        Column("month", "DATE", "First day of the invoice month.", month_start=True),
        _country(),
        Column(
            "business_unit",
            "VARCHAR",
            "Business unit; fixed by product line.",
            allowed=BUSINESS_UNITS,
        ),
        _product_line(),
        _industry(),
        _customer_id(),
        _order_type(),
        Column("invoiced_value", "DOUBLE", "Invoiced value in EUR."),
    ),
    primary_key=("month", "customer_id", "product_line", "order_type"),
    foreign_keys=(_CUSTOMER_FK,),
)

PLAN = Table(
    name="plan",
    description="Monthly sales target by country and product line.",
    columns=(
        Column("month", "DATE", "First day of the plan month.", month_start=True),
        _country(),
        _product_line(),
        Column("plan_value", "DOUBLE", "Target invoiced value in EUR.", min_value=0),
    ),
    primary_key=("month", "country", "product_line"),
)

_QUOTE_KEYS = "Needed to find quotes by customer, country and product line (stories 2, 4, 6)."

QUOTES = Table(
    name="quotes",
    description="One row per quote sent to a customer.",
    columns=(
        Column("quote_id", "VARCHAR", "Quote key.", added="Lets alerts link back to exact rows."),
        Column("date", "DATE", "Date the quote was sent."),
        _customer_id(added=_QUOTE_KEYS),
        Column("country", "VARCHAR", "Country code.", allowed=COUNTRIES, added=_QUOTE_KEYS),
        Column(
            "product_line", "VARCHAR", "Product line.", allowed=PRODUCT_LINES, added=_QUOTE_KEYS
        ),
        Column("industry", "VARCHAR", "Customer industry.", allowed=INDUSTRIES, added=_QUOTE_KEYS),
        Column("order_type", "VARCHAR", "Type of order.", allowed=ORDER_TYPES, added=_QUOTE_KEYS),
        Column("value", "DOUBLE", "Quoted value in EUR.", min_value=0),
        Column("outcome", "VARCHAR", "Won, Lost or still Open.", allowed=QUOTE_OUTCOMES),
        Column(
            "loss_reason",
            "VARCHAR",
            "Main reason given for a lost quote.",
            nullable=True,
            allowed=LOSS_REASONS,
        ),
        Column(
            "days_to_follow_up",
            "INTEGER",
            "Days between sending the quote and first follow-up.",
            nullable=True,
            min_value=0,
        ),
        Column("salesperson_id", "VARCHAR", "Salesperson key.", added=_QUOTE_KEYS),
    ),
    primary_key=("quote_id",),
    foreign_keys=(_CUSTOMER_FK,),
)

SIGNALS = Table(
    name="signals",
    description="External market signals (fictional news) about a customer or an industry.",
    columns=(
        Column("signal_id", "VARCHAR", "Signal key.", added="Lets alerts link back to exact rows."),
        Column("date", "DATE", "Date the signal was published."),
        _customer_id(nullable=True),
        _industry(nullable=True),
        _country("Country the signal relates to."),
        Column("type", "VARCHAR", "Kind of signal.", allowed=SIGNAL_TYPES),
        Column("headline", "VARCHAR", "Fictional news headline."),
        Column(
            "est_value",
            "DOUBLE",
            "Estimated investment value in EUR, if known.",
            nullable=True,
            min_value=0,
        ),
    ),
    primary_key=("signal_id",),
    foreign_keys=(_CUSTOMER_FK,),
)

# Load order matters: customers first so foreign keys can be checked.
TABLES: tuple[Table, ...] = (CUSTOMERS, ORDERS, SALES, PLAN, QUOTES, SIGNALS)
TABLES_BY_NAME: dict[str, Table] = {t.name: t for t in TABLES}


def contract_markdown() -> str:
    """Render the contract as Markdown for docs/data-contract.md and the app."""
    lines = [
        "# Data contract",
        "",
        f"Version {CONTRACT_VERSION}. Generated from `src/radar/ingest/contract.py` by "
        "`radar contract --out docs/data-contract.md`. Do not edit by hand.",
        "",
        "Put one CSV per table in a folder (UTF-8, header row, ISO dates `YYYY-MM-DD`, "
        "`.` as decimal separator) and run `radar load <folder>`.",
        "",
    ]
    for t in TABLES:
        lines += [
            f"## `{t.file_name}`",
            "",
            t.description,
            "",
            f"Primary key: `{', '.join(t.primary_key)}`",
            "",
            "| Column | Type | Nulls | Allowed values / rule | Description |",
            "|---|---|---|---|---|",
        ]
        for c in t.columns:
            rules = []
            if c.allowed:
                rules.append(", ".join(c.allowed))
            if c.min_value is not None:
                rules.append(f">= {c.min_value:g}")
            if c.month_start:
                rules.append("first day of month")
            desc = c.description + (f" *Added: {c.added}*" if c.added else "")
            nulls = "yes" if c.nullable else "no"
            lines.append(f"| `{c.name}` | {c.type} | {nulls} | {'; '.join(rules)} | {desc} |")
        lines.append("")
    lines += [
        "## Cross-table rules",
        "",
        "- `customer_id` must exist in `customers.csv` (errors).",
        "- `country` and `industry` on orders, sales and quotes must match the customer (errors).",
        "- `business_unit` must match the product line (errors).",
        "- A signal needs a `customer_id` or an `industry` (errors).",
        "- `value` should equal `units x net_price` within 1% (warning).",
        "- `net_price` should not exceed `list_price` (warning).",
        "- Lost quotes should have a `loss_reason`; won and open quotes should not (warning).",
        "- Extra columns are ignored (warning).",
        "",
    ]
    return "\n".join(lines)
