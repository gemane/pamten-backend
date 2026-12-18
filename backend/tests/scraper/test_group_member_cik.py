"""A 13D group member named without a CIK takes the CIK of the EDGAR
registrant of exactly its name (findings item 280)."""
import logging

import httpx
from unittest.mock import patch

from app.scraper import sec_client, sec_lookup, sec_writer


def test_the_registrant_of_exactly_the_name_gives_its_cik():
    with patch.object(sec_lookup, "_exact_name_registrant",
                      return_value={"cik": "0001313666", "name": "ICAHN PARTNERS LP"}) as lookup:
        assert sec_writer._group_member_cik("Icahn Partners LP") == "0001313666"
    lookup.assert_called_once_with("Icahn Partners LP")


def test_no_registrant_of_the_name_gives_none(caplog):
    with patch.object(sec_lookup, "_exact_name_registrant", return_value=None), \
         caplog.at_level(logging.WARNING):
        assert sec_writer._group_member_cik("Fonds Baillet Latour CV") is None
    assert "not looked up" not in caplog.text


def test_a_search_lost_to_the_network_is_said(caplog):
    def lost(name):
        sec_client._request_lost("https://www.sec.gov/cgi-bin/browse-edgar", None, httpx.ReadTimeout("x"), True)
        return None
    with patch.object(sec_lookup, "_exact_name_registrant", side_effect=lost), \
         caplog.at_level(logging.WARNING):
        assert sec_writer._group_member_cik("Icahn Partners LP") is None
    assert "'Icahn Partners LP' not looked up" in caplog.text
