"""Who we say we are when we ask Wikidata, Wikimedia Commons or GLEIF.

EDGAR and OpenCorporates are given a contact address (`sec_client`, `open_corporates`),
the geocoder's name and contact are settings (`geocode`).
"""

USER_AGENT = "Owlgraph/1.0 (https://pamten-frontend.onrender.com)"
HEADERS = {"User-Agent": USER_AGENT}
