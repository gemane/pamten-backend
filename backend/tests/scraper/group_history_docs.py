"""Structured Schedule 13Ds as EDGAR serves them, for the tests of `group_history` and `other_schedules`."""
from xml.sax.saxutils import escape

ISSUER, ISSUER_NAME = "0000812011", "VAIL RESORTS INC"


def party(name, cik=None, code="IN", shares=100, pct=6.1, alone=False):
    """One reporting person of a Schedule 13D; ``alone``: with the sole power over the shares."""
    sole, shared = (shares, 0) if alone else (0, shares)
    number = f"<reportingPersonCIK>{cik}</reportingPersonCIK><reportingPersonNoCIK>N</reportingPersonNoCIK>" if cik \
        else "<reportingPersonNoCIK>Y</reportingPersonNoCIK>"
    return (f"<reportingPersonInfo>{number}<reportingPersonName>{escape(name)}</reportingPersonName>"
            f"<citizenshipOrOrganization>X1</citizenshipOrOrganization><soleVotingPower>{sole}</soleVotingPower>"
            f"<sharedVotingPower>{shared}</sharedVotingPower><soleDispositivePower>{sole}</soleDispositivePower>"
            f"<sharedDispositivePower>{shared}</sharedDispositivePower><aggregateAmountOwned>{shares}</aggregateAmountOwned>"
            f"<percentOfClass>{pct}</percentOfClass><typeOfReportingPerson>{code}</typeOfReportingPerson></reportingPersonInfo>")


def schedule(filer, *parties, issuer=ISSUER, issuer_name=ISSUER_NAME, note="", title="Common Stock", number=None,
             day="12/01/2026", cusip=None):
    """A Schedule 13D/A filed under ``filer``'s number, the schedule's amendment ``number``, as of ``day``."""
    numbered = f"<amendmentNo>{number}</amendmentNo>" if number else ""
    security = f"<issuerCUSIP>{cusip}</issuerCUSIP>" if cusip else ""
    return (f'<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D"><headerData>'
            f"<submissionType>SCHEDULE 13D/A</submissionType><filerInfo><filer><filerCredentials><cik>{filer}</cik>"
            f"</filerCredentials></filer></filerInfo></headerData><formData><coverPageHeader>{numbered}"
            f"<securitiesClassTitle>{escape(title)}</securitiesClassTitle><dateOfEvent>{day}</dateOfEvent>"
            f"<issuerInfo><issuerCIK>{issuer}</issuerCIK>{security}<issuerName>{issuer_name}</issuerName></issuerInfo>"
            f"</coverPageHeader><reportingPersons>{''.join(parties)}</reportingPersons><items1To7><item1>"
            f"<commentText>{escape(note)}</commentText></item1></items1To7></formData></edgarSubmission>")


def submissions(*rows, name=ISSUER_NAME):
    """The issuer's record at EDGAR: rows of (form, filing day, accession). The 13Ds are about the
    issuer, so they bear its file number."""
    rows = [*rows, ("10-K", "2001-01-01", "old")]             # reaches back past every day asked for
    return {"name": name, "formerNames": [], "filings": {"files": [], "recent": {
        "form": [r[0] for r in rows], "filingDate": [r[1] for r in rows], "accessionNumber": [r[2] for r in rows],
        "primaryDocument": ["xsl/primary_doc.xml" for _ in rows], "fileNumber": ["005-49757" for _ in rows]}}}
