"""How many shares one depositary share represents (app/scraper/sec_ads.py,
findings item 173). Every sentence is from a real filing: the 20-F covers of
2026 (Alibaba, MUFG, Infosys, Toyota, Embraer, América Móvil, ZTO, Petrobras,
Televisa, TAL, New Oriental), TSMC's and Fresenius Medical Care's 20-F bodies and
the F-6 fee tables."""
import pytest

from app.scraper import sec_ads

STATED = [
    ("American Depositary Shares, each representing eight Ordinary Shares BABA New York Stock Exchange", 8, "", False),
    ("American depositary shares, each of which represents one share of common stock MUFG", 1, "", False),
    ("American Depositary Shares each represented by one Equity Share, par value ₹5/- per share INFY", 1, "", False),
    ("* Each American Depositary Share representing ten shares of the registrant’s Common Stock. ** No par value.", 10, "", False),
    ("Common shares, without par value (represented by, and traded only in the form of, American Depositary Shares "
     "(evidenced by American Depositary Receipts), with each American Depositary Share representing four common shares) EMBJ", 4, "", False),
    ("American Depositary Shares (“ ADS(s) ”), each ADS representing the right to receive twenty (20) fully paid "
     "Series B shares of América Móvil, S.A.B. de C.V.", 20, "B", False),
    ("American Depositary Shares, each representing 20 B Shares, without par value AMX", 20, "B", False),
    ("American depositary shares, each representing one Class A ordinary share par value US$0.0001 per share ZTO", 1, "A", False),
    ("(each ADS represents five (5) common shares) held by such individuals.", 5, "", False),
    ("Each American Depositary Share represents one share of Common Stock.", 1, "", False),
    ("Petrobras American Depositary Shares (as evidenced by American Depositary Receipts), each representing two "
     "Preferred Shares PBR/PBRA", 2, "", True),
    ("American Depositary Shares (evidenced by American Depositary Receipts), each representing one common share of Vale", 1, "", False),
    ("each American Depositary Share representing one (1) common share, without par value, of Embraer S.A.", 1, "", False),
    ("each ADS representing one-half of one ordinary share", 0.5, "", False),
    ("each Global Depositary Share representing twenty-five ordinary shares", 25, "", False),
    # several receipts for one share
    ("American Depositary Shares, each three representing one Class A common share * NYSE: TAL", 1 / 3, "A", False),
    ("“ADSs” refers to our American depositary shares, each three of which represent one Class A common share;", 1 / 3, "A", False),
    ("“ADSs” refers to our American depositary shares, four of which represent one Class A ordinary share.", 0.25, "A", False),
    ("American depositary shares (four American depositary shares representing one Class A ordinary share)", 0.25, "A", False),
    ("Where ADSs are held, two ADSs represent one share.", 0.5, "", False),
    ("to 10 ADSs representing 1 Class A ordinary share.", 0.1, "A", False),
    ("twenty-five (25) ADSs representing one (1) ordinary share", 0.04, "", False),
    # a change: the former ratio is over
    ("the ratio of ADSs to Class A common shares was changed from one ADS representing two Class A common shares to "
     "three ADSs representing one Class A common share.", 1 / 3, "A", False),
    ("the ratio of ADSs to our common shares was changed from one ADS representing one common share to one ADS "
     "representing ten common shares.", 10, "", False),
    ("share ratio from a ratio of ten ADSs representing one ordinary share to each ADS representing 8 ordinary shares", 8, "", False),
    ("Two ADSs represent one Class A ordinary share before November 14, 2022, and one ADS represent five Class A ordinary "
     "shares effective from November 14, 2022;", 5, "A", False),
]

NOT_A_RATIO = [
    # Televisa: the GDS stands for CPOs, and the CPO's own sentence is not the receipt's
    "Global Depositary Shares (“GDSs”), each representing five Ordinary Participation Certificates (Certificados de "
    "Participación Ordinarios) (“CPOs”) TV New York Stock Exchange CPO s, each representing twenty-five Series “A” "
    "Shares, twenty-two Series “B” Shares, thirty-five Series “L” Shares",
    "GDSs, each representing five CPOs, each representing 117 shares",  # the same in short: 117 is the CPO's
    "(1) Each unit represents one American Depositary Share.",         # the fee table's footnote
    "* Each unit represents 100 ADSs.",
    "American Depositary Shares (“ADS”) representing such Common Shares.",                       # TSMC's cover
    "American Depositary Shares representing common shares of Toyota Motor Corporation 100,000,000 American Depositary Shares",
    "American Depositary Shares, each representing 5% of the ordinary shares",                    # a percentage is no count
    "ADSs, each representing two units of common stock and one warrant",                          # nor a unit a share
    "the deposited securities represented by one unit of American Depositary Shares",
    "1,841,500 ADSs representing 1,683,000 Class A ordinary shares",                             # a position
    "its 2,500 ADSs represent one of the largest holdings of our shares",
    "one (1) ADS representing one (1) right to a share",
]


@pytest.mark.parametrize("sentence,ratio,cls,preferred", STATED)
def test_the_sentence_states_the_ratio(sentence, ratio, cls, preferred):
    assert sec_ads.statements(sentence) == [sec_ads.AdsStatement(float(ratio), cls, preferred)]


def test_in_the_order_of_the_text():
    both = "each ADS representing two ordinary shares … three ADSs representing one ordinary share … each ADS representing five ordinary shares"
    assert [s.ratio for s in sec_ads.statements(both)] == [2, 1 / 3, 5]


@pytest.mark.parametrize("sentence", NOT_A_RATIO)
def test_no_ratio_is_read(sentence):
    assert sec_ads.statements(sentence) == []


def _s(ratio, preferred=False):
    return sec_ads.AdsStatement(float(ratio), "", preferred)


def test_one_ratio_or_none():
    assert sec_ads.the_ratio([]) is None
    assert sec_ads.the_ratio([_s(2), _s(2)]).ratio == 2.0
    assert sec_ads.the_ratio([_s(4), _s(1)]) is None, "two that differ say nothing"
    # Petrobras: the preferred programme is left out, and is no ratio by itself
    assert sec_ads.the_ratio([_s(2), _s(3, preferred=True)]).ratio == 2.0
    assert sec_ads.the_ratio([_s(2, preferred=True)]) is None


COVER = "<p>American Depositary Shares, each representing&nbsp;eight Ordinary Shares</p>"
BODY = "<p>" + "x " * 20_000 + "</p><p>each ADS represents five (5) common shares</p>"


def test_the_cover_before_the_body():
    assert sec_ads.cover_ratio("<body>" + COVER + BODY + "</body>").ratio == 8.0


def test_the_body_when_the_cover_names_no_number():
    tsmc = "<body><p>American Depositary Shares (“ADS”) representing such Common Shares.</p>" + BODY + "</body>"
    assert sec_ads.cover_ratio(tsmc).ratio == 5.0
    assert sec_ads.cover_ratio(tsmc + "<p>each ADS represents four common shares</p>") is None, "the body disagrees"
    assert sec_ads.cover_ratio("<body><p>Common Shares</p></body>") is None


def test_the_hidden_header_is_not_the_page_wherever_it_sits():
    # América Móvil's 20-F: the XBRL header comes after the cover
    hidden = "<ix:header><ix:hidden>each ADS represents nine common shares</ix:hidden></ix:header>"
    assert sec_ads.cover_ratio("<body>" + COVER + hidden + "</body>").ratio == 8.0
    assert sec_ads.cover_ratio("<body>" + hidden + COVER + "</body>").ratio == 8.0
    assert sec_ads.cover_ratio("<body>" + hidden + "</body>") is None


def test_an_f6_is_read_by_its_first_statement():
    # Embraer's F-6 of 2026-10-30: one share in the fee table, four in the attached old receipt
    text = ("each American Depositary Share representing one (1) common share … "
            "EXHIBIT A each American Depositary Share representing four common shares")
    assert sec_ads.f6_ratio(text).ratio == 1.0
    assert sec_ads.f6_ratio("American Depositary Shares representing common shares") is None
    assert sec_ads.f6_ratio("ADSs, each representing two Preferred Shares … ADSs, each representing three Common Shares").ratio == 3.0
