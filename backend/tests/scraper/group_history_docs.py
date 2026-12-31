"""Structured Schedule 13Ds as EDGAR serves them, for the group-history tests."""
from xml.sax.saxutils import escape

ISSUER, ISSUER_NAME = "0000812011", "VAIL RESORTS INC"


def party(name, cik=None, code="IN", shares=100, pct=6.1):
    """One reporting person of a Schedule 13D."""
    number = f"<reportingPersonCIK>{cik}</reportingPersonCIK><reportingPersonNoCIK>N</reportingPersonNoCIK>" if cik \
        else "<reportingPersonNoCIK>Y</reportingPersonNoCIK>"
    return (f"<reportingPersonInfo>{number}<reportingPersonName>{escape(name)}</reportingPersonName>"
            f"<citizenshipOrOrganization>X1</citizenshipOrOrganization><soleVotingPower>0</soleVotingPower>"
            f"<sharedVotingPower>{shares}</sharedVotingPower><soleDispositivePower>0</soleDispositivePower>"
            f"<sharedDispositivePower>{shares}</sharedDispositivePower><aggregateAmountOwned>{shares}</aggregateAmountOwned>"
            f"<percentOfClass>{pct}</percentOfClass><typeOfReportingPerson>{code}</typeOfReportingPerson></reportingPersonInfo>")


def schedule(filer, *parties, issuer=ISSUER, issuer_name=ISSUER_NAME, note="", title="Common Stock", number=None):
    """A Schedule 13D/A filed under ``filer``'s number, the schedule's amendment ``number``."""
    numbered = f"<amendmentNo>{number}</amendmentNo>" if number else ""
    return (f'<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D"><headerData>'
            f"<submissionType>SCHEDULE 13D/A</submissionType><filerInfo><filer><filerCredentials><cik>{filer}</cik>"
            f"</filerCredentials></filer></filerInfo></headerData><formData><coverPageHeader>{numbered}"
            f"<securitiesClassTitle>{escape(title)}</securitiesClassTitle><dateOfEvent>12/01/2026</dateOfEvent>"
            f"<issuerInfo><issuerCIK>{issuer}</issuerCIK><issuerName>{issuer_name}</issuerName></issuerInfo>"
            f"</coverPageHeader><reportingPersons>{''.join(parties)}</reportingPersons><items1To7><item1>"
            f"<commentText>{escape(note)}</commentText></item1></items1To7></formData></edgarSubmission>")


def submissions(*rows, name=ISSUER_NAME):
    """The issuer's record at EDGAR: rows of (form, filing day, accession). The 13Ds are about the
    issuer, so they bear its file number."""
    rows = [*rows, ("10-K", "2001-01-01", "old")]             # reaches back past every day asked for
    return {"name": name, "formerNames": [], "filings": {"files": [], "recent": {
        "form": [r[0] for r in rows], "filingDate": [r[1] for r in rows], "accessionNumber": [r[2] for r in rows],
        "primaryDocument": ["xsl/primary_doc.xml" for _ in rows], "fileNumber": ["005-49757" for _ in rows]}}}
