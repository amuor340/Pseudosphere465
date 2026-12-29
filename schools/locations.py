"""
Administrative regions used to validate where a school is and to determine its country.
Matching is exact (case-insensitive) against official region names — never free-text guessing.
Add a country here (and a family in schools.education) to support it.
"""

KENYA_COUNTIES = [
    "Baringo", "Bomet", "Bungoma", "Busia", "Elgeyo-Marakwet", "Embu", "Garissa", "Homa Bay", "Isiolo",
    "Kajiado", "Kakamega", "Kericho", "Kiambu", "Kilifi", "Kirinyaga", "Kisii", "Kisumu", "Kitui", "Kwale",
    "Laikipia", "Lamu", "Machakos", "Makueni", "Mandera", "Marsabit", "Meru", "Migori", "Mombasa", "Murang'a",
    "Nairobi", "Nakuru", "Nandi", "Narok", "Nyamira", "Nyandarua", "Nyeri", "Samburu", "Siaya", "Taita-Taveta",
    "Tana River", "Tharaka-Nithi", "Trans Nzoia", "Turkana", "Uasin Gishu", "Vihiga", "Wajir", "West Pokot",
]

SOUTH_SUDAN_STATES = [
    "Central Equatoria", "Eastern Equatoria", "Western Equatoria", "Jonglei", "Unity", "Upper Nile", "Warrap",
    "Northern Bahr el Ghazal", "Western Bahr el Ghazal", "Lakes",
    "Greater Pibor Administrative Area", "Ruweng Administrative Area", "Abyei Administrative Area",
]

COUNTRIES = {
    "Kenya": {"region_label": "County", "regions": KENYA_COUNTIES, "family": "KENYA_CBE", "dial_code": "+254"},
    "South Sudan": {"region_label": "State", "regions": SOUTH_SUDAN_STATES, "family": "SOUTH_SUDAN", "dial_code": "+211"},
}


def _norm(text):
    return " ".join((text or "").replace("’", "'").lower().split())


def canonical_region(country, region):
    """The official spelling of a region inside a country, or None."""
    for name in COUNTRIES.get(country, {}).get("regions", []):
        if _norm(name) == _norm(region):
            return name
    return None


def detect_country(region):
    """Which supported country has this administrative region? None when unknown or ambiguous."""
    matches = [country for country in COUNTRIES if canonical_region(country, region)]
    return matches[0] if len(matches) == 1 else None


def location_catalog():
    return [
        {"country": name, "region_label": cfg["region_label"], "regions": cfg["regions"], "family": cfg["family"]}
        for name, cfg in COUNTRIES.items()
    ]
