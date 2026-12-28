"""Who we say we are when we ask Wikidata, Wikimedia Commons or GLEIF.

Every source is told whom to write to (`SOURCE_CONTACT`), EDGAR and OpenCorporates in the form
they ask for (`sec_client`, `open_corporates`). The geocoder has a setting of its own.
"""
from app.config import settings

USER_AGENT = f"Owlgraph/1.0 ({settings.SOURCE_CONTACT})"
HEADERS = {"User-Agent": USER_AGENT}
