"""The countries by their ISO codes, and the code of a country or a nationality however a source writes it."""
import re
import unicodedata

# ISO 3166-1 alpha-2 → full English country name
_ISO2_COUNTRY: dict[str, str] = {
    "AF": "Afghanistan", "AX": "Åland Islands", "AL": "Albania", "DZ": "Algeria",
    "AS": "American Samoa", "AD": "Andorra", "AO": "Angola", "AI": "Anguilla",
    "AQ": "Antarctica", "AG": "Antigua and Barbuda", "AR": "Argentina",
    "AM": "Armenia", "AW": "Aruba", "AU": "Australia", "AT": "Austria",
    "AZ": "Azerbaijan", "BS": "Bahamas", "BH": "Bahrain", "BD": "Bangladesh",
    "BB": "Barbados", "BY": "Belarus", "BE": "Belgium", "BZ": "Belize",
    "BJ": "Benin", "BM": "Bermuda", "BT": "Bhutan", "BO": "Bolivia",
    "BQ": "Bonaire, Sint Eustatius and Saba", "BA": "Bosnia and Herzegovina",
    "BW": "Botswana", "BV": "Bouvet Island", "BR": "Brazil",
    "IO": "British Indian Ocean Territory", "BN": "Brunei", "BG": "Bulgaria",
    "BF": "Burkina Faso", "BI": "Burundi", "CV": "Cabo Verde", "KH": "Cambodia",
    "CM": "Cameroon", "CA": "Canada", "KY": "Cayman Islands",
    "CF": "Central African Republic", "TD": "Chad", "CL": "Chile", "CN": "China",
    "CX": "Christmas Island", "CC": "Cocos (Keeling) Islands", "CO": "Colombia",
    "KM": "Comoros", "CG": "Congo", "CD": "Congo, Democratic Republic",
    "CK": "Cook Islands", "CR": "Costa Rica", "CI": "Côte d'Ivoire",
    "HR": "Croatia", "CU": "Cuba", "CW": "Curaçao", "CY": "Cyprus",
    "CZ": "Czech Republic", "DK": "Denmark", "DJ": "Djibouti", "DM": "Dominica",
    "DO": "Dominican Republic", "EC": "Ecuador", "EG": "Egypt",
    "SV": "El Salvador", "GQ": "Equatorial Guinea", "ER": "Eritrea",
    "EE": "Estonia", "SZ": "Eswatini", "ET": "Ethiopia",
    "FK": "Falkland Islands", "FO": "Faroe Islands", "FJ": "Fiji",
    "FI": "Finland", "FR": "France", "GF": "French Guiana",
    "PF": "French Polynesia", "TF": "French Southern Territories", "GA": "Gabon",
    "GM": "Gambia", "GE": "Georgia", "DE": "Germany", "GH": "Ghana",
    "GI": "Gibraltar", "GR": "Greece", "GL": "Greenland", "GD": "Grenada",
    "GP": "Guadeloupe", "GU": "Guam", "GT": "Guatemala", "GG": "Guernsey",
    "GN": "Guinea", "GW": "Guinea-Bissau", "GY": "Guyana", "HT": "Haiti",
    "HM": "Heard Island and McDonald Islands", "VA": "Holy See", "HN": "Honduras",
    "HK": "Hong Kong", "HU": "Hungary", "IS": "Iceland", "IN": "India",
    "ID": "Indonesia", "IR": "Iran", "IQ": "Iraq", "IE": "Ireland",
    "IM": "Isle of Man", "IL": "Israel", "IT": "Italy", "JM": "Jamaica",
    "JP": "Japan", "JE": "Jersey", "JO": "Jordan", "KZ": "Kazakhstan",
    "KE": "Kenya", "KI": "Kiribati", "KP": "Korea, North", "KR": "Korea, South",
    "KW": "Kuwait", "KG": "Kyrgyzstan", "LA": "Laos", "LV": "Latvia",
    "LB": "Lebanon", "LS": "Lesotho", "LR": "Liberia", "LY": "Libya",
    "LI": "Liechtenstein", "LT": "Lithuania", "LU": "Luxembourg",
    "MO": "Macao", "MG": "Madagascar", "MW": "Malawi", "MY": "Malaysia",
    "MV": "Maldives", "ML": "Mali", "MT": "Malta", "MH": "Marshall Islands",
    "MQ": "Martinique", "MR": "Mauritania", "MU": "Mauritius", "YT": "Mayotte",
    "MX": "Mexico", "FM": "Micronesia", "MD": "Moldova", "MC": "Monaco",
    "MN": "Mongolia", "ME": "Montenegro", "MS": "Montserrat", "MA": "Morocco",
    "MZ": "Mozambique", "MM": "Myanmar", "NA": "Namibia", "NR": "Nauru",
    "NP": "Nepal", "NL": "Netherlands", "NC": "New Caledonia", "NZ": "New Zealand",
    "NI": "Nicaragua", "NE": "Niger", "NG": "Nigeria", "NU": "Niue",
    "NF": "Norfolk Island", "MK": "North Macedonia",
    "MP": "Northern Mariana Islands", "NO": "Norway", "OM": "Oman",
    "PK": "Pakistan", "PW": "Palau", "PS": "Palestine", "PA": "Panama",
    "PG": "Papua New Guinea", "PY": "Paraguay", "PE": "Peru",
    "PH": "Philippines", "PN": "Pitcairn", "PL": "Poland", "PT": "Portugal",
    "PR": "Puerto Rico", "QA": "Qatar", "RE": "Réunion", "RO": "Romania",
    "RU": "Russia", "RW": "Rwanda", "BL": "Saint Barthélemy",
    "SH": "Saint Helena", "KN": "Saint Kitts and Nevis", "LC": "Saint Lucia",
    "MF": "Saint Martin", "PM": "Saint Pierre and Miquelon",
    "VC": "Saint Vincent and the Grenadines", "WS": "Samoa", "SM": "San Marino",
    "ST": "Sao Tome and Principe", "SA": "Saudi Arabia", "SN": "Senegal",
    "RS": "Serbia", "SC": "Seychelles", "SL": "Sierra Leone", "SG": "Singapore",
    "SX": "Sint Maarten", "SK": "Slovakia", "SI": "Slovenia",
    "SB": "Solomon Islands", "SO": "Somalia", "ZA": "South Africa",
    "GS": "South Georgia and the South Sandwich Islands", "SS": "South Sudan",
    "ES": "Spain", "LK": "Sri Lanka", "SD": "Sudan", "SR": "Suriname",
    "SJ": "Svalbard and Jan Mayen", "SE": "Sweden", "CH": "Switzerland",
    "SY": "Syria", "TW": "Taiwan", "TJ": "Tajikistan", "TZ": "Tanzania",
    "TH": "Thailand", "TL": "Timor-Leste", "TG": "Togo", "TK": "Tokelau",
    "TO": "Tonga", "TT": "Trinidad and Tobago", "TN": "Tunisia", "TR": "Turkey",
    "TM": "Turkmenistan", "TC": "Turks and Caicos Islands", "TV": "Tuvalu",
    "UG": "Uganda", "UA": "Ukraine", "AE": "United Arab Emirates",
    "GB": "United Kingdom", "US": "United States", "UM": "United States Minor Outlying Islands",
    "UY": "Uruguay", "UZ": "Uzbekistan", "VU": "Vanuatu", "VE": "Venezuela",
    "VN": "Vietnam", "VG": "Virgin Islands, British", "VI": "Virgin Islands, U.S.",
    "WF": "Wallis and Futuna", "EH": "Western Sahara", "YE": "Yemen",
    "ZM": "Zambia", "ZW": "Zimbabwe",
    # GLEIF special codes
    "XI": "International",
    "XK": "Kosovo",
}


# Alternate country spellings seen in external data that the canonical
# _ISO2_COUNTRY map does not carry (matched case-insensitively).
_COUNTRY_NAME_VARIANTS: dict[str, str] = {
    # Long-form official names, as annual-report exhibits write them
    # ("The People's Republic of China" — Vera Bradley's Ex-21).
    "people's republic of china": "CN",
    "republic of korea": "KR",
    "republic of ireland": "IE",
    "russian federation": "RU",
    "UAE": "AE",
    "South Korea": "KR",
    "Korea, Republic of": "KR",
    "Republic of Korea": "KR",
    "North Korea": "KP",
    "Korea, Democratic People's Republic of": "KP",
    "Czechia": "CZ",
    "United States of America": "US",
    "USA": "US",
    "Russian Federation": "RU",
    "Viet Nam": "VN",
    "Türkiye": "TR",
    "Turkiye": "TR",
    "The Netherlands": "NL",
    "Ivory Coast": "CI",
    "Côte d'Ivoire": "CI",
    "Republic of Ireland": "IE",
    "Great Britain": "GB",
    "Taiwan, Province of China": "TW",
    "Hong Kong SAR": "HK",
    "Macau": "MO",
    "Brunei Darussalam": "BN",
    "Lao People's Democratic Republic": "LA",
    "Syrian Arab Republic": "SY",
    "Moldova, Republic of": "MD",
    "Tanzania, United Republic of": "TZ",
    "Iran, Islamic Republic of": "IR",
    "Venezuela, Bolivarian Republic of": "VE",
    "Bolivia, Plurinational State of": "BO",
    # The other usual spellings, EDGAR's own list of places among them (findings
    # item 410). Not a country's name in its own language: "Acme Italia" would
    # be read as a company "Acme" in Italy.
    "Britain": "GB",
    "PR China": "CN",
    "Peoples Republic of China": "CN",
    "Democratic People's Republic of Korea": "KP",
    "S. Korea": "KR",
    "Taiwan ROC": "TW",
    "Taiwan, ROC": "TW",
    "HKSAR": "HK",
    "Hongkong": "HK",
    "Hong-Kong": "HK",
    "British Virgin Islands": "VG",
    "British Virgin Island": "VG",
    "BVI": "VG",
    "US Virgin Islands": "VI",
    "United States Virgin Islands": "VI",
    "Virgin Islands (US)": "VI",
    "USVI": "VI",
    "Saipan": "MP",
    "Saipan MP": "MP",
    "Saipan NMI": "MP",
    "Saipan CNMI": "MP",
    "Northern Marianas": "MP",
    "NMI": "MP",
    "CNMI": "MP",
    "Grand Cayman": "KY",
    "Saint Kitts": "KN",
    "Saint Vincent": "VC",
    "Saint Vincent and Grenadines": "VC",
    "Saint Maarten": "SX",
    "Trinidad": "TT",
    "Antigua": "AG",
    "Turks and Caicos": "TC",
    "Bosnia": "BA",
    "Bosnia-Herzegovina": "BA",
    "Macedonia": "MK",
    "Macedonia, FYR": "MK",
    "FYR Macedonia": "MK",
    "FYROM": "MK",
    "Former Yugoslav Republic of Macedonia": "MK",
    "Macedonia, the Former Yugoslav Republic of": "MK",
    "Slovak Republic": "SK",
    "Czech Rep": "CZ",
    "Dominican Rep": "DO",
    "Kazakstan": "KZ",
    "Kyrgyz Republic": "KG",
    "Swaziland": "SZ",
    "Burma": "MM",
    "Cape Verde": "CV",
    "East Timor": "TL",
    "Vatican City": "VA",
    "Libyan Arab Jamahiriya": "LY",
    "Palestinian Territory, Occupied": "PS",
    "Micronesia, Federated States of": "FM",
    "Federated States of Micronesia": "FM",
    "Congo, the Democratic Republic of the": "CD",
    "DR Congo": "CD",
    "DRC": "CD",
    "Congo (DRC)": "CD",
}


# ── Nationality ───────────────────────────────────────────────────────────────
#
# Two sources write Person.nationality in two different shapes. Wikidata gives an
# ISO-2 code (P297), while Companies House PSC gives a **demonym** typed by the
# filer — "British", not "United Kingdom" and not "GB". So the field held a mix of
# `GB` and `British` meaning the same thing, which is unusable for grouping and
# looks like two nationalities wherever both appear.
#
# ISO-2 wins as the canonical form: it is what Wikidata already writes, what
# Entity.country already uses, and a demonym is recoverable from a code for display
# while the reverse needs this table.
#
# Demonyms only — country names are handled by _COUNTRY_NAME_VARIANTS above and are
# also accepted here, since PSC filers sometimes type "Ireland" instead of "Irish".
_DEMONYM_ISO2: dict[str, str] = {
    # The UK, where most PSC filings come from. Companies House sees all of these.
    "british": "GB", "briton": "GB", "english": "GB", "scottish": "GB",
    "welsh": "GB", "northern irish": "GB", "uk": "GB",
    "united kingdom": "GB", "great britain": "GB", "gb": "GB", "gbr": "GB",
    # Ireland — distinct from Northern Irish above, and frequently confused
    "irish": "IE", "ireland": "IE",
    # Europe
    "german": "DE", "austrian": "AT", "french": "FR", "italian": "IT",
    "spanish": "ES", "portuguese": "PT", "dutch": "NL", "netherlands": "NL",
    "belgian": "BE", "luxembourgish": "LU", "luxembourger": "LU", "swiss": "CH",
    "danish": "DK", "swedish": "SE", "norwegian": "NO", "finnish": "FI",
    "icelandic": "IS", "polish": "PL", "czech": "CZ", "slovak": "SK",
    "hungarian": "HU", "romanian": "RO", "bulgarian": "BG", "greek": "GR",
    "cypriot": "CY", "maltese": "MT", "croatian": "HR", "slovenian": "SI",
    "serbian": "RS", "bosnian": "BA", "albanian": "AL", "estonian": "EE",
    "latvian": "LV", "lithuanian": "LT", "ukrainian": "UA", "russian": "RU",
    "belarusian": "BY", "moldovan": "MD", "turkish": "TR", "georgian": "GE",
    "armenian": "AM", "azerbaijani": "AZ",
    # Americas
    "american": "US", "united states": "US", "usa": "US", "canadian": "CA",
    "mexican": "MX", "brazilian": "BR", "argentine": "AR", "argentinian": "AR",
    "chilean": "CL", "colombian": "CO", "peruvian": "PE", "venezuelan": "VE",
    "uruguayan": "UY", "cuban": "CU", "jamaican": "JM", "bahamian": "BS",
    "barbadian": "BB", "panamanian": "PA", "costa rican": "CR",
    # Asia-Pacific
    "chinese": "CN", "hong kong": "HK", "hongkonger": "HK", "taiwanese": "TW",
    "japanese": "JP", "korean": "KR", "south korean": "KR", "indian": "IN",
    "pakistani": "PK", "bangladeshi": "BD", "sri lankan": "LK", "nepalese": "NP",
    "singaporean": "SG", "malaysian": "MY", "indonesian": "ID", "thai": "TH",
    "vietnamese": "VN", "filipino": "PH", "philippine": "PH", "australian": "AU",
    "new zealander": "NZ", "new zealand": "NZ", "kiwi": "NZ",
    # Middle East and Africa
    "israeli": "IL", "emirati": "AE", "uae": "AE", "saudi": "SA",
    "saudi arabian": "SA", "qatari": "QA", "kuwaiti": "KW", "bahraini": "BH",
    "omani": "OM", "jordanian": "JO", "lebanese": "LB", "iranian": "IR",
    "iraqi": "IQ", "egyptian": "EG", "moroccan": "MA", "tunisian": "TN",
    "algerian": "DZ", "south african": "ZA", "nigerian": "NG", "kenyan": "KE",
    "ghanaian": "GH", "ethiopian": "ET", "tanzanian": "TZ", "ugandan": "UG",
    "zimbabwean": "ZW", "mauritian": "MU", "seychellois": "SC",
}


def place_key(name: str | None) -> str:
    """One key for the spellings of a place's name: no accents, no capitals, no closing
    punctuation, "&" as "and", "St." as "saint", and no dots in an abbreviation — "U.K.",
    "U.A.E", "P. R. China", "St. Lucia", "Hamilton, Bermuda,".

    Infosys' list says "U.K.": it stood in the table and was not found, because the last
    dot was taken off before the lookup, and "u.k" is no entry (findings item 410)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c))
    key = " ".join(plain.replace("\u2019", "'").replace("&", " and ").casefold().split()).strip(" .,;:")
    key = re.sub(r"^st\.? ", "saint ", key)
    key = re.sub(r"\b([a-z])\. ?(?=[a-z]\b)", r"\1", key)      # "u.a.e" -> "uae", "p. r. china" -> "pr. china"
    return re.sub(r"\.(?=[\s,;)]|$)", "", key)                 # the dot that closes a word: "pr. china", "czech rep."


#: the countries' names and the variants above, each under its key
_CODE_OF_PLACE = {place_key(name): code for code, name in _ISO2_COUNTRY.items()} \
    | {place_key(name): code for name, code in _COUNTRY_NAME_VARIANTS.items()}


def nationality_to_iso2(raw: str | None) -> str | None:
    """A nationality as an ISO-2 code, or None if it cannot be recognised.

    None means "leave it alone", not "discard it". A nationality we cannot map is
    still what the register said, and overwriting or blanking it would lose data
    the source published — so callers keep the original text.
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if len(cleaned) == 2 and cleaned.upper() in _ISO2_COUNTRY:
        return cleaned.upper()          # already a code, possibly lowercase
    key = place_key(cleaned)
    # A full country name ("Brazil"), which PSC filers do sometimes type.
    return _DEMONYM_ISO2.get(key) or _CODE_OF_PLACE.get(key)


#: The other words of the UK register's list of nationalities (GOV.UK's country names), as
#: `place_key` writes them. For a person alone: there "Dominican" is somebody of Dominica, where
#: an American company's list of subsidiaries would mean the Dominican Republic. "Congolese"
#: without the country the list adds is either of two, and stays the word it is.
_REGISTER_DEMONYMS: dict[str, str] = {
    "afghan": "AF", "andorran": "AD", "angolan": "AO", "anguillan": "AI", "belizean": "BZ", "beninese": "BJ",
    "bermudian": "BM", "bhutanese": "BT", "bolivian": "BO", "botswanan": "BW", "british virgin islander": "VG",
    "bruneian": "BN", "burkinan": "BF", "burmese": "MM", "burundian": "BI", "cambodian": "KH", "cameroonian": "CM",
    "cape verdean": "CV", "cayman islander": "KY", "central african": "CF", "chadian": "TD", "comoran": "KM",
    "congolese (congo)": "CG", "congolese (drc)": "CD", "cook islander": "CK", "cymraes": "GB", "cymro": "GB",
    "djiboutian": "DJ", "dominican": "DM", "east timorese": "TL", "ecuadorean": "EC", "equatorial guinean": "GQ",
    "eritrean": "ER", "faroese": "FO", "fijian": "FJ", "gabonese": "GA", "gambian": "GM", "gibraltarian": "GI",
    "greenlandic": "GL", "grenadian": "GD", "guamanian": "GU", "guatemalan": "GT", "guinean": "GN", "guyanese": "GY",
    "haitian": "HT", "honduran": "HN", "hong konger": "HK", "ivorian": "CI", "kazakh": "KZ", "kittitian": "KN",
    "kosovan": "XK", "kyrgyz": "KG", "lao": "LA", "liberian": "LR", "libyan": "LY", "macanese": "MO",
    "macedonian": "MK", "malagasy": "MG", "malawian": "MW", "maldivian": "MV", "malian": "ML", "marshallese": "MH",
    "martiniquais": "MQ", "mauritanian": "MR", "micronesian": "FM", "monegasque": "MC", "mongolian": "MN",
    "montenegrin": "ME", "montserratian": "MS", "mosotho": "LS", "mozambican": "MZ", "namibian": "NA", "nauruan": "NR",
    "nicaraguan": "NI", "nigerien": "NE", "niuean": "NU", "north korean": "KP", "palauan": "PW", "palestinian": "PS",
    "papua new guinean": "PG", "paraguayan": "PY", "pitcairn islander": "PN", "prydeinig": "GB", "puerto rican": "PR",
    "rwandan": "RW", "saint helenian": "SH", "saint lucian": "LC", "salvadorean": "SV", "sammarinese": "SM",
    "samoan": "WS", "sao tomean": "ST", "senegalese": "SN", "sierra leonean": "SL", "solomon islander": "SB",
    "somali": "SO", "south sudanese": "SS", "sudanese": "SD", "surinamese": "SR", "swazi": "SZ", "syrian": "SY",
    "tajik": "TJ", "togolese": "TG", "tongan": "TO", "trinidadian": "TT", "tristanian": "SH", "turkmen": "TM",
    "turks and caicos islander": "TC", "tuvaluan": "TV", "uzbek": "UZ", "vatican": "VA", "vincentian": "VC",
    "wallisian": "WF", "yemeni": "YE", "zambian": "ZM",
}
_CITIZEN = re.compile(r"^citizen of (?:the )?| (?:citizen|national)$")


def nationalities(stated: str | None) -> list[str]:
    """What the UK register states as a person's nationality, as the graph's list:
    each as an ISO-2 code where it is recognised, the register's word otherwise.
    Several stand in one text, "British,American"; "GB" is not written twice for
    "British,English". Of the 14 million in the snapshot of 2026-10-16 the table
    above alone left 187,000 as they are: 125,000 of one nationality, "Afghan" and
    "Hong Konger" the most frequent, and 62,000 of several. With this it is 3,200."""
    if whole := nationality_to_iso2(stated):            # "Korea, Republic Of" is one
        return [whole]
    out: list[str] = []
    for word in (stated or "").split(","):
        word = word.strip()
        named = _CITIZEN.sub("", place_key(word))
        value = nationality_to_iso2(word) or _REGISTER_DEMONYMS.get(named) or nationality_to_iso2(named) or word
        if value and value not in out:
            out.append(value)
    return out
