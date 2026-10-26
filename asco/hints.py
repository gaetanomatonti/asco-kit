"""Search demand from the App Store's autocomplete, for terms Apple Ads doesn't list.

Apple Ads gives popularity only for each genre's top terms (asco/ads.py); a niche term ("batchcooking" in Italy)
comes back empty. The App Store's own suggestions, per storefront, are the next best signal: the fewer letters
someone has to type before a term is suggested, and the higher it sits in the list, the more it's searched.

reach() types the term one letter at a time from two letters and returns the first prefix that suggests it
and its place. estimate() turns that into a 1–100 number on purpose cruder than Apple's: a term suggested
after two letters at the top is 100, after ten letters at the bottom about 22; one never suggested, even
typed in full, is 0. It orders niche terms
against each other; it isn't Apple's popularity and never mixes with it (separate column, separate table).
"""
import plistlib

from . import http

HINTS = "https://search.itunes.apple.com/WebObjects/MZSearchHints.woa/wa/hints"
# App Store storefront IDs (X-Apple-Store-Front), every storefront's. Apple publishes no API for them: each one
# answered suggestions on 2026-10-26, and a sample checked against local apps (WeChat in CN, Nubank in BR…).
STOREFRONTS = {"US": 143441, "FR": 143442, "DE": 143443, "GB": 143444, "AT": 143445, "BE": 143446, "FI": 143447,
               "GR": 143448, "IE": 143449, "IT": 143450, "LU": 143451, "NL": 143452, "PT": 143453, "ES": 143454,
               "CA": 143455, "SE": 143456, "NO": 143457, "DK": 143458, "CH": 143459, "AU": 143460, "NZ": 143461,
               "JP": 143462, "HK": 143463, "SG": 143464, "CN": 143465, "KR": 143466, "IN": 143467, "MX": 143468,
               "RU": 143469, "TW": 143470, "VN": 143471, "ZA": 143472, "MY": 143473, "PH": 143474, "TH": 143475,
               "ID": 143476, "PK": 143477, "PL": 143478, "SA": 143479, "TR": 143480, "AE": 143481, "HU": 143482,
               "CL": 143483, "NP": 143484, "PA": 143485, "LK": 143486, "RO": 143487, "CZ": 143489, "IL": 143491,
               "UA": 143492, "KW": 143493, "HR": 143494, "CR": 143495, "SK": 143496, "LB": 143497, "QA": 143498,
               "SI": 143499, "CO": 143501, "VE": 143502, "BR": 143503, "GT": 143504, "AR": 143505, "SV": 143506,
               "PE": 143507, "DO": 143508, "EC": 143509, "HN": 143510, "JM": 143511, "NI": 143512, "PY": 143513,
               "UY": 143514, "MO": 143515, "EG": 143516, "KZ": 143517, "EE": 143518, "LV": 143519, "LT": 143520,
               "MT": 143521, "MD": 143523, "AM": 143524, "BW": 143525, "BG": 143526, "JO": 143528, "KE": 143529,
               "MK": 143530, "MG": 143531, "ML": 143532, "MU": 143533, "NE": 143534, "SN": 143535, "TN": 143536,
               "UG": 143537, "AI": 143538, "BS": 143539, "AG": 143540, "BB": 143541, "BM": 143542, "VG": 143543,
               "KY": 143544, "DM": 143545, "GD": 143546, "MS": 143547, "KN": 143548, "LC": 143549, "VC": 143550,
               "TT": 143551, "TC": 143552, "GY": 143553, "SR": 143554, "BZ": 143555, "BO": 143556, "CY": 143557,
               "IS": 143558, "BH": 143559, "BN": 143560, "NG": 143561, "OM": 143562, "DZ": 143563, "AO": 143564,
               "BY": 143565, "UZ": 143566, "AZ": 143568, "YE": 143571, "TZ": 143572, "GH": 143573, "AL": 143575,
               "BJ": 143576, "BT": 143577, "BF": 143578, "KH": 143579, "CV": 143580, "TD": 143581, "CG": 143582,
               "FJ": 143583, "GM": 143584, "GW": 143585, "KG": 143586, "LA": 143587, "LR": 143588, "MW": 143589,
               "MR": 143590, "FM": 143591, "MN": 143592, "MZ": 143593, "NA": 143594, "PW": 143595, "PG": 143597,
               "ST": 143598, "SC": 143599, "SL": 143600, "SB": 143601, "SZ": 143602, "TJ": 143603, "TM": 143604,
               "ZW": 143605}


# What the App Store suggested this run, per (prefix, country): terms sharing a stem share its prefixes.
SEEN = {}


def suggestions(prefix, country, opener=None):
    """The App Store's suggestions for what's typed, in order (lowercase). Asked once per run (`opener` is a test's)."""
    if opener is None and (prefix, country.upper()) in SEEN:
        return SEEN[(prefix, country.upper())]
    if country.upper() not in STOREFRONTS:
        raise RuntimeError(f"no App Store storefront ID for {country}")
    response = http.call(opener or http.default_opener(), "GET", HINTS,
                         {"clientApplication": "Software", "term": prefix}, raw=True,
                         headers={"X-Apple-Store-Front": f"{STOREFRONTS[country.upper()]},29"})
    if response.status != 200:
        raise RuntimeError(f"App Store suggestions answer {response.status}")
    try:
        listed = plistlib.loads(response.body).get("hints", [])
    except (plistlib.InvalidFileException, ValueError, AttributeError) as error:
        raise RuntimeError(f"App Store suggestions: not a property list ({error})") from None
    found = [h.get("term", "").lower() for h in listed]
    if opener is None:
        SEEN[(prefix, country.upper())] = found
    return found


def reach(term, country, opener=None):
    """{prefix, position, of}: the shortest prefix whose suggestions hold the term, alone or opening a longer
    search ("cucina app" counts for "cucina": the App Store indexes words), or None if not even the whole term
    does."""
    term = term.lower().strip()
    for length in range(min(2, len(term)), len(term) + 1):
        found = suggestions(term[:length], country, opener)
        places = [i for i, s in enumerate(found) if s == term or s.startswith(term + " ")]
        if places:
            return {"prefix": length, "position": places[0] + 1, "of": len(found)}
    return None


def estimate(term, found):
    """1–100 from reach(): the letters typed weigh most (each one past the second costs an eighth), the place in
    the list a little. Counted in letters, not as a share of the term, so a long term isn't favoured. 0 when
    never suggested."""
    if not found:
        return 0
    typed = min(max(found["prefix"] - 2, 0) / 8, 1)                     # 0 when two letters were enough
    place = 1 - (found["position"] - 1) / max(found["of"], 10)          # 1 at the top of the list
    return max(1, round(100 * (0.2 + 0.6 * (1 - typed) + 0.2 * place)))
