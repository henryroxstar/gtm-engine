"""City ↔ country gazetteer: the cross-examination table behind the market check.

PRD-101 PI-R4.1 Batch 6.6: split from the email_compliance.py monolith; bodies verbatim.
"""

from __future__ import annotations

import re
import unicodedata

__all__ = [
    "_CITY_COUNTRY",
    "_AMBIGUOUS_CITIES",
    "_CITY_QUALIFIER_RE",
    "_CITY_NOISE_RE",
    "normalize_city",
    "_CITY_COUNTRY_FOLDED",
    "city_country",
]


# --------------------------------------------------------------------------- city ↔ country
#
# The `country` column is enrichment-supplied and has been WRONG twice, both times in the
# direction that silently widens the send:
#
#   2026-08-11  1 lead    country="United States", company HQ in Spain    → gate passed 8/8
#   2026-08-11  44 leads  country="United States"/"Singapore", city Bengaluru / Mumbai / Hyderabad
#                         / Pune / Chennai / Dubai / Sydney / Toronto / Shanghai / Ghent / …
#
# A jurisdiction gate that reads only the field it is trying to police is not a gate. The city
# is an independent witness, so we cross-examine it. Purely additive: a city we do not know
# says nothing, and never turns a passing row into a failing one.
#
# Two tiers, and the ORDER MATTERS. `_CITY_COUNTRY` is matched on the whole normalized string
# first; only then do we fall back to whole-token containment (so "bengaluru south" resolves to
# India and "jakarta jakarta" to Indonesia). Exact-first is what keeps "new london" in
# Connecticut instead of deporting it to the UK — which is exactly what a substring match does.
_CITY_COUNTRY = {
    # -- United States: only the ones that collide with a foreign city of the same name.
    # Everything else US is left unlisted; unknown is silent, and silence is the safe default.
    "new london": "united states",
    "new brunswick": "united states",
    "new berlin": "united states",
    # -- India (in-market since 2026-08-11)
    "bengaluru": "india",
    "bangalore": "india",
    "mumbai": "india",
    "bombay": "india",
    "hyderabad": "india",
    "pune": "india",
    "chennai": "india",
    "madras": "india",
    "delhi": "india",
    "new delhi": "india",
    "gurgaon": "india",
    "gurugram": "india",
    "noida": "india",
    "kolkata": "india",
    "ahmedabad": "india",
    "jaipur": "india",
    "mangaluru": "india",
    "mangalore": "india",
    "kochi": "india",
    "coimbatore": "india",
    "indore": "india",
    "nagpur": "india",
    "chandigarh": "india",
    "vadodara": "india",
    "surat": "india",
    "bhubaneswar": "india",
    "mysuru": "india",
    "mysore": "india",
    "visakhapatnam": "india",
    "lucknow": "india",
    "thiruvananthapuram": "india",
    # -- Singapore
    "singapore": "singapore",
    # -- everything below is OUT of every current target market
    "amsterdam": "netherlands",
    "rotterdam": "netherlands",
    "the hague": "netherlands",
    "utrecht": "netherlands",
    "eindhoven": "netherlands",
    "hardinxveld-giessendam": "netherlands",
    "bangkok": "thailand",
    "chiang mai": "thailand",
    "cairo": "egypt",
    "alexandria governorate": "egypt",
    "calgary": "canada",
    "toronto": "canada",
    "vancouver": "canada",
    "montreal": "canada",
    "montréal": "canada",
    "ottawa": "canada",
    "edmonton": "canada",
    "mississauga": "canada",
    "waterloo": "canada",
    "québec": "canada",
    "colombo": "sri lanka",
    "dubai": "united arab emirates",
    "abu dhabi": "united arab emirates",
    "sharjah": "united arab emirates",
    "frankfurt": "germany",
    "karlsruhe": "germany",
    "berlin": "germany",
    "munich": "germany",
    "münchen": "germany",
    "hamburg": "germany",
    "stuttgart": "germany",
    "cologne": "germany",
    "köln": "germany",
    "düsseldorf": "germany",
    "leipzig": "germany",
    "gent": "belgium",
    "ghent": "belgium",
    "brussels": "belgium",
    "antwerp": "belgium",
    "jakarta": "indonesia",
    "bandung": "indonesia",
    "surabaya": "indonesia",
    "karachi": "pakistan",
    "lahore": "pakistan",
    "islamabad": "pakistan",
    "kuala lumpur": "malaysia",
    "penang": "malaysia",
    "johor bahru": "malaysia",
    "petaling jaya": "malaysia",
    "cyberjaya": "malaysia",
    "madrid": "spain",
    "barcelona": "spain",
    "seville": "spain",
    "bilbao": "spain",
    "málaga": "spain",
    "malaga": "spain",
    "shanghai": "china",
    "beijing": "china",
    "shenzhen": "china",
    "guangzhou": "china",
    "hangzhou": "china",
    "chengdu": "china",
    "suzhou": "china",
    # Added 2026-08-26 with the Hong Kong market. The HK↔mainland boundary is precisely what the
    # cross-border pilot cohort sells across, so a mainland operating address arriving on a row
    # that declares `country: Hong Kong` corrupts the list rather than merely widening the send.
    # Weighted toward the port, customs and manufacturing cities that cohort actually surfaces.
    # Deliberately omitted: names that are a district in more than one jurisdiction (Zhongshan is
    # a district of both Dalian and Taipei; Nanshan and Central are generic) — a confident wrong
    # answer from this gazetteer is worse than the silence an unlisted city already gives.
    "dongguan": "china",
    "foshan": "china",
    "zhuhai": "china",
    "xiamen": "china",
    "qingdao": "china",
    "tianjin": "china",
    "ningbo": "china",
    "nanjing": "china",
    "wuhan": "china",
    "chongqing": "china",
    "dalian": "china",
    "xi'an": "china",
    "xian": "china",
    "jinan": "china",
    "changsha": "china",
    "zhengzhou": "china",
    "hefei": "china",
    "fuzhou": "china",
    "wuxi": "china",
    "yiwu": "china",
    "shantou": "china",
    "huizhou": "china",
    "kunshan": "china",
    "taicang": "china",
    "nantong": "china",
    "shaoxing": "china",
    "jiaxing": "china",
    "lianyungang": "china",
    "yantai": "china",
    "weihai": "china",
    "rizhao": "china",
    "shenyang": "china",
    "harbin": "china",
    "changchun": "china",
    "kunming": "china",
    "guiyang": "china",
    "nanning": "china",
    "haikou": "china",
    "sanya": "china",
    "urumqi": "china",
    "lanzhou": "china",
    # Port/free-trade zones that appear as the operating address on trade and logistics rows.
    "shekou": "china",
    "nansha": "china",
    "qianhai": "china",
    "yangshan": "china",
    "sydney": "australia",
    "melbourne": "australia",
    "brisbane": "australia",
    "canberra": "australia",
    "adelaide": "australia",
    "tokyo": "japan",
    "osaka": "japan",
    "kyoto": "japan",
    "yokohama": "japan",
    "seoul": "south korea",
    "busan": "south korea",
    "hong kong": "hong kong",
    "hong kong sar": "hong kong",
    "hksar": "hong kong",
    "kowloon": "hong kong",
    # HK districts that show up as the enrichment `city` instead of the bare SAR name.
    # Omitted on purpose: "central", "admiralty", "north point" and "aberdeen" — each is either a
    # common noun or a city elsewhere, and resolving one confidently would deport a real lead.
    "sha tin": "hong kong",
    "shatin": "hong kong",
    "tsuen wan": "hong kong",
    "kwun tong": "hong kong",
    "tsim sha tsui": "hong kong",
    "wan chai": "hong kong",
    "causeway bay": "hong kong",
    "sheung wan": "hong kong",
    "quarry bay": "hong kong",
    "kwai chung": "hong kong",
    "kwai fong": "hong kong",
    "tuen mun": "hong kong",
    "yuen long": "hong kong",
    "tai po": "hong kong",
    "sai kung": "hong kong",
    "mong kok": "hong kong",
    "sham shui po": "hong kong",
    "cheung sha wan": "hong kong",
    "hung hom": "hong kong",
    "tseung kwan o": "hong kong",
    "wong tai sin": "hong kong",
    "ma on shan": "hong kong",
    "fo tan": "hong kong",
    "lantau": "hong kong",
    "discovery bay": "hong kong",
    # Adjacent SAR, out of market — listed so it resolves rather than passing as unknown.
    "macau": "macau",
    "macao": "macau",
    "taipei": "taiwan",
    "hsinchu": "taiwan",
    "manila": "philippines",
    "makati": "philippines",
    "cebu": "philippines",
    "quezon city": "philippines",
    "taguig": "philippines",
    "ho chi minh city": "vietnam",
    "ho chi minh": "vietnam",
    "hanoi": "vietnam",
    "da nang": "vietnam",
    "tel aviv": "israel",
    "tel aviv-yafo": "israel",
    "jerusalem": "israel",
    "haifa": "israel",
    "herzliya": "israel",
    "paris": "france",
    "lyon": "france",
    "toulouse": "france",
    "marseille": "france",
    "nantes": "france",
    "bordeaux": "france",
    "milan": "italy",
    "milano": "italy",
    "turin": "italy",
    "bologna": "italy",
    "stockholm": "sweden",
    "gothenburg": "sweden",
    "oslo": "norway",
    "copenhagen": "denmark",
    "helsinki": "finland",
    "zurich": "switzerland",
    "zürich": "switzerland",
    "geneva": "switzerland",
    "basel": "switzerland",
    "lausanne": "switzerland",
    "warsaw": "poland",
    "krakow": "poland",
    "kraków": "poland",
    "wroclaw": "poland",
    "prague": "czechia",
    "brno": "czechia",
    "budapest": "hungary",
    "bucharest": "romania",
    "sofia": "bulgaria",
    "lisbon": "portugal",
    "porto": "portugal",
    "istanbul": "türkiye",
    "ankara": "türkiye",
    "izmir": "türkiye",
    "moscow": "russia",
    "saint petersburg": "russia",
    "kyiv": "ukraine",
    "kiev": "ukraine",
    "lviv": "ukraine",
    "sao paulo": "brazil",
    "são paulo": "brazil",
    "rio de janeiro": "brazil",
    "brasilia": "brazil",
    "belo horizonte": "brazil",
    "buenos aires": "argentina",
    "bogota": "colombia",
    "bogotá": "colombia",
    "medellin": "colombia",
    "medellín": "colombia",
    "mexico city": "mexico",
    "ciudad de méxico": "mexico",
    "guadalajara": "mexico",
    "monterrey": "mexico",
    "nairobi": "kenya",
    "lagos": "nigeria",
    "abuja": "nigeria",
    "cape town": "south africa",
    "johannesburg": "south africa",
    "pretoria": "south africa",
    "east london": "south africa",
    "durban": "south africa",
    "accra": "ghana",
    "auckland": "new zealand",
    "riyadh": "saudi arabia",
    "jeddah": "saudi arabia",
    "doha": "qatar",
    "kuwait city": "kuwait",
    "manama": "bahrain",
    "muscat": "oman",
    "amman": "jordan",
    "beirut": "lebanon",
    "dhaka": "bangladesh",
    "kathmandu": "nepal",
    "edinburgh": "united kingdom",
    "glasgow": "united kingdom",
    "leeds": "united kingdom",
    "liverpool": "united kingdom",
    "sheffield": "united kingdom",
    "nottingham": "united kingdom",
    "belfast": "united kingdom",
    "cardiff": "united kingdom",
    "dublin 2": "ireland",
    "cork": "ireland",
}

# City names that exist in a target market AND outside one, where neither reading dominates
# enough to assert. We refuse to guess: an ambiguous city is treated exactly like a blank
# country — WARN normally, FAIL under --strict-market. "Cannot prove the jurisdiction" and
# "no jurisdiction recorded" are the same risk, so they get the same verdict.
_AMBIGUOUS_CITIES = frozenset(
    {
        "london",
        "birmingham",
        "manchester",
        "cambridge",
        "oxford",
        "reading",
        "york",
        "dublin",
        "vienna",
        "athens",
        "rome",
        "lima",
        "bristol",
        "wellington",
        "hamilton",
        "windsor",
        "richmond",
        "kingston",
        "newcastle",
        "perth",
        "victoria",
        "santiago",
        "valencia",
        "naples",
        "syracuse",
        "st petersburg",
        "saint john",
        "columbia",
        "santa cruz",
    }
)

# Trailing state/province/region qualifier: "Henderson, NV" → "henderson".
_CITY_QUALIFIER_RE = re.compile(r"\s*,\s*[a-z .]{2,20}$")
# Descriptive suffixes enrichment tacks on: "San Francisco Bay Area", "South Delhi Campus".
_CITY_NOISE_RE = re.compile(r"\b(bay area|metropolitan area|metro area|campus|greater)\b")


def normalize_city(value: str) -> str:
    """Fold a raw city string to its comparable form: no diacritics, no state suffix, no noise."""
    v = unicodedata.normalize("NFKD", value or "")
    v = "".join(ch for ch in v if not unicodedata.combining(ch))
    v = v.strip().lower()
    v = _CITY_QUALIFIER_RE.sub("", v)
    v = _CITY_NOISE_RE.sub(" ", v)
    return re.sub(r"[\s,]+", " ", v).strip()


#: The gazetteer keyed by its own folded form, built once at import.
#: Diacritics are already folded on the lookup side, so the comparison needs a folded
#: view of the keys — rebuilding it per row made every call re-fold the whole table.
_CITY_COUNTRY_FOLDED = {normalize_city(k): v for k, v in _CITY_COUNTRY.items()}


def city_country(city: str) -> tuple[str | None, bool]:
    """Resolve a city to ``(country, ambiguous)``.

    ``(None, False)`` means "no opinion" — an unlisted city never contradicts anything.
    ``(None, True)`` means the name is real but shared across jurisdictions.

    Exact match wins outright; only an unmatched string falls through to whole-token
    containment, and even then the longest gazetteer entry wins so "new delhi" beats "delhi".
    """
    norm = normalize_city(city)
    if not norm:
        return None, False
    if norm in _AMBIGUOUS_CITIES:
        return None, True
    exact = _CITY_COUNTRY_FOLDED
    if norm in exact:
        return exact[norm], False
    tokens = norm.split()
    best: tuple[int, str] | None = None
    for key, country in exact.items():
        parts = key.split()
        n = len(parts)
        if n <= len(tokens) and any(tokens[i : i + n] == parts for i in range(len(tokens) - n + 1)):
            if best is None or n > best[0]:
                best = (n, country)
    if best:
        return best[1], False
    # Ambiguity is judged on the WHOLE name only. "New York" contains the token "york" but is
    # not itself ambiguous, and token-level matching flagged all 14 New York rows on the first
    # run — noise that trains the operator to skim past this section.
    return None, False
