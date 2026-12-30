"""EDGAR's record of a filer as far as it tells a company from a human being: the fields of its
`submissions` document with the empty values they have there (read in December 2026)."""

_ADDRESS = {"street1": "75 STATE STREET", "street2": "16 FLOOR", "city": "BOSTON", "stateOrCountry": "MA",
            "zipCode": "02109", "stateOrCountryDescription": "MA", "isForeignLocation": 0}


def person(name: str, *, mailing: bool = True, business: bool = False, **given) -> dict:
    """A person's record: a mailing address and nothing else. ``given`` adds what a company registers with."""
    empty = dict.fromkeys(_ADDRESS)
    return {"name": name, "ein": None, "phone": None, "fiscalYearEnd": None, "stateOfIncorporation": "", "formerNames": [],
            "addresses": {"mailing": _ADDRESS if mailing else empty, "business": _ADDRESS if business else empty}, **given}


def company(name: str) -> dict:
    return person(name, business=True, ein="000000000", phone="6173484000", fiscalYearEnd="1231", stateOfIncorporation="DE")
