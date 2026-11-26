"""Fictional customer names and places.

Names are built from syllables plus an industry word, then checked against a
blocklist of well-known real companies in the sector. Cities and regions are
real places (not companies) so headlines read naturally.
"""

from __future__ import annotations

import re

import numpy as np

_PREFIXES = (
    "Nor",
    "Vel",
    "Kes",
    "Ard",
    "Cor",
    "Dra",
    "Elm",
    "Fen",
    "Gal",
    "Hal",
    "Ist",
    "Jor",
    "Kal",
    "Lum",
    "Mar",
    "Nev",
    "Orv",
    "Pell",
    "Quar",
    "Ros",
    "Sel",
    "Tor",
    "Ulv",
    "Var",
    "Wen",
    "Yst",
    "Zel",
    "Bryn",
    "Cal",
    "Dun",
    "Esk",
    "Fal",
    "Grav",
    "Hest",
    "Ivr",
    "Lor",
)
_SUFFIXES = (
    "vale",
    "mora",
    "trin",
    "holm",
    "ford",
    "wick",
    "dane",
    "lund",
    "stad",
    "ria",
    "mere",
    "gard",
    "brook",
    "dal",
    "wyn",
    "esse",
    "oria",
    "ven",
    "rick",
    "aston",
)

INDUSTRY_WORDS: dict[str, tuple[str, ...]] = {
    "Life sciences": ("Biologics", "Pharma", "Therapeutics", "Biotech"),
    "Chemicals": ("Chemicals", "Chemie", "Polymers", "Petrochemicals"),
    "Specialty chemicals": ("Specialty Materials", "Fine Chemicals", "Coatings", "Additives"),
    "Refining": ("Refining", "Refinery"),
    "LNG & gas": ("Gas", "LNG", "Gas Terminals"),
    "Power": ("Energy", "Power", "Utilities"),
    "Data centres": ("Data Centres", "Digital Infrastructure", "Cloud Campus"),
    "Sustainable fuels": ("Renewable Fuels", "Biofuels", "Green Hydrogen", "E-Fuels"),
}

FACILITIES: dict[str, tuple[str, ...]] = {
    "Life sciences": ("fill-finish plant", "biologics facility", "API plant"),
    "Chemicals": ("chemical complex", "polymer plant"),
    "Specialty chemicals": ("specialty materials plant", "coatings line"),
    "Refining": ("refinery unit", "hydrotreater"),
    "LNG & gas": ("LNG terminal", "gas processing plant"),
    "Power": ("power station", "grid storage site"),
    "Data centres": ("data centre campus", "data hall"),
    "Sustainable fuels": ("biofuels plant", "e-fuels plant", "electrolyser plant"),
}

CITIES: dict[str, tuple[str, ...]] = {
    "UK": ("Teesside", "Manchester", "Runcorn", "Aberdeen"),
    "IE": ("Cork", "Dublin", "Limerick", "Waterford"),
    "DE": ("Hamburg", "Cologne", "Leipzig", "Frankfurt"),
    "NL": ("Rotterdam", "Geleen", "Delfzijl", "Eindhoven"),
    "BE": ("Antwerp", "Ghent", "Liege", "Mons"),
    "FR": ("Lyon", "Dunkirk", "Le Havre", "Grenoble"),
    "IT": ("Milan", "Ravenna", "Brindisi", "Ferrara"),
    "ES": ("Tarragona", "Huelva", "Cartagena", "Bilbao"),
    "CH": ("Basel", "Zug", "Geneva", "Lucerne"),
    "NO": ("Bergen", "Stavanger", "Porsgrunn", "Trondheim"),
    "SE": ("Gothenburg", "Lulea", "Malmo", "Uppsala"),
    "PL": ("Plock", "Gdansk", "Krakow", "Wroclaw"),
}
US_PLACES = ("North Carolina", "Indiana", "Texas", "Ohio", "Massachusetts")

COUNTRY_NAMES: dict[str, str] = {
    "UK": "the UK",
    "IE": "Ireland",
    "DE": "Germany",
    "NL": "the Netherlands",
    "BE": "Belgium",
    "FR": "France",
    "IT": "Italy",
    "ES": "Spain",
    "CH": "Switzerland",
    "NO": "Norway",
    "SE": "Sweden",
    "PL": "Poland",
}

# Well-known real companies in process industries and automation. A generated
# name containing any of these words is thrown away.
BLOCKLIST = frozenset(
    [
        "abb",
        "abbvie",
        "air",
        "akzo",
        "alfa",
        "amgen",
        "astrazeneca",
        "basf",
        "bayer",
        "borealis",
        "bp",
        "chevron",
        "covestro",
        "dow",
        "dsm",
        "dupont",
        "emerson",
        "endress",
        "enel",
        "engie",
        "eni",
        "equinor",
        "equinix",
        "evonik",
        "exxon",
        "festo",
        "gsk",
        "honeywell",
        "ineos",
        "iberdrola",
        "krohne",
        "linde",
        "lonza",
        "merck",
        "neste",
        "novartis",
        "novo",
        "omv",
        "orlen",
        "orsted",
        "pfizer",
        "repsol",
        "roche",
        "rockwell",
        "rwe",
        "sabic",
        "sanofi",
        "schneider",
        "shell",
        "siemens",
        "solvay",
        "total",
        "uniper",
        "vattenfall",
        "vega",
        "yara",
        "yokogawa",
        "wacker",
        "clariant",
        "arkema",
        "syensqo",
        "lanxess",
    ]
)


def is_blocked(name: str) -> bool:
    words = re.findall(r"[a-z]+", name.lower())
    return any(w in BLOCKLIST for w in words)


class NameMaker:
    """Unique fictional company names, deterministic for a given generator."""

    def __init__(self, rng: np.random.Generator) -> None:
        self._rng = rng
        self._used: set[str] = set()

    def company(self, industry: str) -> str:
        words = INDUSTRY_WORDS[industry]
        for _ in range(500):
            stem = str(self._rng.choice(_PREFIXES)) + str(self._rng.choice(_SUFFIXES))
            name = f"{stem} {self._rng.choice(words)}"
            if name not in self._used and not is_blocked(name):
                self._used.add(name)
                return name
        raise RuntimeError("ran out of fictional names")

    def city(self, country: str) -> str:
        return str(self._rng.choice(CITIES[country]))

    def facility(self, industry: str) -> str:
        return str(self._rng.choice(FACILITIES[industry]))
