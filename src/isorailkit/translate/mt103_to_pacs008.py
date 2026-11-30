"""MT103 to ISO 20022 ``pacs.008.001.08`` translation.

This module maps MT103 (including STP and REMIT variants) onto the base ISO 20022
pacs.008.001.08 schema bundled with isorailkit. It is an independent field mapping. It is
not an official SWIFT translation, and it applies no market-infrastructure usage
guidelines such as CBPR+.

The pipeline is: tokenize (:mod:`.mt.parser`), then type each field (:mod:`.mt.fields`),
map the fields into an intermediate :class:`Pacs008` model, serialize it in XSD sequence
order, and validate the output against the bundled XSD. Anything that cannot be carried
over faithfully is reported as an ``MT_FIELD_*`` issue, never dropped silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from lxml import etree

from isorailkit.errors import MT103ParseError
from isorailkit.models import IssueCode, Severity, TranslationResult, ValidationIssue
from isorailkit.schemas.registry import SchemaRegistry
from isorailkit.translate.mt.fields import (
    AgentField,
    PartyField,
    parse_32a,
    parse_agent,
    parse_ccy_amount,
    parse_party,
    parse_rate,
    parse_time_indication,
    split_codewords,
)
from isorailkit.translate.mt.parser import MTField, MTMessage, parse_mt
from isorailkit.validation._reference_data import MT_CLEARING_CODES
from isorailkit.validation.identifiers import is_valid_bic, is_valid_iban, is_valid_uetr
from isorailkit.validation.validator import validate

__all__ = ["TARGET_MESSAGE", "Pacs008", "map_mt103", "serialize_pacs008", "translate_mt103"]

TARGET_MESSAGE = "pacs.008.001.08"
_NS = f"urn:iso:std:iso:20022:tech:xsd:{TARGET_MESSAGE}"
_TX = "/Document/FIToFICstmrCdtTrf/CdtTrfTxInf"
_GH = "/Document/FIToFICstmrCdtTrf/GrpHdr"

_ALLOWED_OPTIONS: dict[str, set[str]] = {
    "50": {"A", "F", "K"},
    "51": {"A"},
    "52": {"A", "D"},
    "53": {"A", "B", "D"},
    "54": {"A", "B", "D"},
    "55": {"A", "B", "D"},
    "56": {"A", "C", "D"},
    "57": {"A", "B", "C", "D"},
    "59": {"", "A", "F"},
}
_REPEATABLE = {"13C", "23E", "71F"}
_MANDATORY = ("20", "23B", "32A", "50", "59", "71A")
_KNOWN_TAGS = {
    "13C", "20", "23B", "23E", "26T", "32A", "33B", "36", "50A", "50F", "50K", "51A", "52A",
    "52D", "53A", "53B", "53D", "54A", "54B", "54D", "55A", "55B", "55D", "56A", "56C", "56D",
    "57A", "57B", "57C", "57D", "59", "59A", "59F", "70", "71A", "71F", "71G", "72", "77B",
    "77T",
}  # fmt: skip
_CHARGES = {"OUR": "DEBT", "SHA": "SHAR", "BEN": "CRED"}
_23E_CREDITOR_AGENT = {"CHQB", "HOLD", "PHOB", "TELB"}
_23E_NEXT_AGENT_CODED = {"PHON": "PHOA", "TELE": "TELA"}
_23E_NEXT_AGENT_TEXT = {"PHOI", "TELI", "REPA"}
_23E_CATEGORY = {"INTC", "CORT"}
_13C_REQUEST = {"CLSTIME": "CLSTm", "TILTIME": "TillTm", "FROTIME": "FrTm", "REJTIME": "RjctTm"}
_13C_INDICATION = {"SNDTIME": "DbtDtTm", "RNCTIME": "CdtDtTm"}
_PERSON_ID_CODES = {"ARNU", "CCPT", "DRLC", "NIDN", "SOSE"}
_INFO_HEADER_TAGS = {
    "108": "message user reference",
    "111": "service type identifier",
    "113": "banking priority",
    "115": "addressee information",
    "119": "validation flag",
    "165": "payment release information",
    "423": "balance checkpoint",
    "433": "sanctions screening information",
    "434": "payment controls information",
}

# --------------------------------------------------------------------------------------
# Intermediate model (fields declared in pacs.008.001.08 XSD order where it matters)
# --------------------------------------------------------------------------------------


@dataclass
class Account:
    """CashAccount38: either an IBAN or another identifier."""

    iban: str | None = None
    other: str | None = None

    @classmethod
    def of(cls, value: str | None) -> Account | None:
        if not value:
            return None
        compact = value.replace(" ", "")
        return cls(iban=compact) if is_valid_iban(compact) else cls(other=value[:34])


@dataclass
class Agent:
    """BranchAndFinancialInstitutionIdentification6."""

    bic: str | None = None
    clearing_code: str | None = None
    clearing_proprietary: str | None = None
    member_id: str | None = None
    name: str | None = None
    address: list[str] = field(default_factory=list)
    branch_name: str | None = None


@dataclass
class OtherId:
    """Generic organisation/person identification."""

    id: str
    scheme_code: str | None = None
    issuer: str | None = None


@dataclass
class Party:
    """PartyIdentification135."""

    name: str | None = None
    town: str | None = None
    country: str | None = None
    address: list[str] = field(default_factory=list)
    any_bic: str | None = None
    org_ids: list[OtherId] = field(default_factory=list)
    is_person: bool = False
    birth_date: date | None = None
    birth_city: str | None = None
    birth_country: str | None = None
    person_ids: list[OtherId] = field(default_factory=list)


@dataclass
class Charge:
    currency: str
    amount: str
    agent: Agent


@dataclass
class Instruction:
    code: str | None = None
    info: str | None = None


@dataclass
class Regulatory:
    indicator: str | None = None
    country: str | None = None
    type: str | None = None
    info: list[str] = field(default_factory=list)


@dataclass
class Pacs008:
    """Intermediate model of a single-transaction pacs.008.001.08."""

    msg_id: str
    created: str
    settlement_method: str = "INDA"
    settlement_account: Account | None = None
    instg_rmbrsmnt_agt: Agent | None = None
    instg_rmbrsmnt_agt_acct: Account | None = None
    instd_rmbrsmnt_agt: Agent | None = None
    instd_rmbrsmnt_agt_acct: Account | None = None
    thrd_rmbrsmnt_agt: Agent | None = None
    thrd_rmbrsmnt_agt_acct: Account | None = None
    instr_id: str | None = None
    end_to_end_id: str = "NOTPROVIDED"
    uetr: str | None = None
    instr_priority: str | None = None
    clearing_channel: str | None = None
    service_levels: list[tuple[str, str]] = field(default_factory=list)  # (Cd|Prtry, value)
    category_purpose: str | None = None
    currency: str = ""
    amount: str = ""
    settlement_date: date | None = None
    debit_time: str | None = None
    credit_time: str | None = None
    time_request: dict[str, str] = field(default_factory=dict)
    instructed_currency: str | None = None
    instructed_amount: str | None = None
    exchange_rate: str | None = None
    charge_bearer: str = "SHAR"
    charges: list[Charge] = field(default_factory=list)
    prvs_instg_agt1: Agent | None = None
    instg_agt: Agent | None = None
    instd_agt: Agent | None = None
    intrmy_agt1: Agent | None = None
    intrmy_agt1_acct: Account | None = None
    debtor: Party = field(default_factory=Party)
    debtor_account: Account | None = None
    debtor_agent: Agent = field(default_factory=Agent)
    debtor_agent_account: Account | None = None
    creditor_agent: Agent = field(default_factory=Agent)
    creditor_agent_account: Account | None = None
    creditor: Party = field(default_factory=Party)
    creditor_account: Account | None = None
    instr_for_cdtr_agt: list[Instruction] = field(default_factory=list)
    instr_for_nxt_agt: list[Instruction] = field(default_factory=list)
    purpose_proprietary: str | None = None
    regulatory: list[Regulatory] = field(default_factory=list)
    remittance: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------------------


class _Mapper:
    def __init__(self, mt: MTMessage, msg_id: str | None, created_at: datetime | None):
        self.mt = mt
        self.issues: list[ValidationIssue] = []
        self.msg_id = msg_id
        created = created_at or datetime.now(UTC)
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        self.created = created.isoformat(timespec="seconds")

    # -- issue helpers --------------------------------------------------------------
    def _note(
        self,
        code: IssueCode,
        message: str,
        hint: str,
        *,
        line: int | None,
        xpath: str | None = None,
        severity: Severity = Severity.WARNING,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                code=code,
                severity=severity,
                xpath=xpath,
                line=line,
                message=message,
                remediation_hint=hint,
                part=TARGET_MESSAGE,
            )
        )

    def fit(self, text: str, limit: int, f: MTField, xpath: str) -> str:
        if len(text) <= limit:
            return text
        self._note(
            IssueCode.MT_FIELD_TRUNCATED,
            f"Field :{f.tag}: content is {len(text)} characters; {xpath} allows {limit}. "
            "The value was truncated.",
            f"Review the truncated text; the full value was: {text!r}.",
            line=f.line,
            xpath=xpath,
        )
        return text[:limit]

    def lossy(self, f: MTField, message: str, hint: str, xpath: str | None = None) -> None:
        self._note(
            IssueCode.MT_FIELD_LOSSY, f"Field :{f.tag}: {message}", hint, line=f.line, xpath=xpath
        )

    def unmapped(
        self, f: MTField, message: str, hint: str, severity: Severity = Severity.WARNING
    ) -> None:
        self._note(
            IssueCode.MT_FIELD_UNMAPPED,
            f"Field :{f.tag}: {message}",
            hint,
            line=f.line,
            severity=severity,
        )

    # -- structure checks -----------------------------------------------------------
    def check_structure(self) -> None:
        mt_type = self.mt.message_type
        if mt_type is not None and mt_type != "103":
            raise MT103ParseError(f"Expected an MT103 message, but block 2 declares MT{mt_type}.")
        seen: dict[str, MTField] = {}
        for f in self.mt.fields:
            allowed = _ALLOWED_OPTIONS.get(f.number)
            if allowed is not None and f.option not in allowed:
                raise MT103ParseError(
                    f"Field :{f.tag}: option '{f.option or '(none)'}' is not allowed in MT103.",
                    line=f.line,
                    tag=f.tag,
                )
            key = f.number if allowed is not None else f.tag
            if key in seen and f.tag not in _REPEATABLE:
                raise MT103ParseError(
                    f"Field :{f.tag}: appears more than once (first at line {seen[key].line}).",
                    line=f.line,
                    tag=f.tag,
                )
            seen.setdefault(key, f)
        missing = [t for t in _MANDATORY if self.mt.get(t) is None]
        if missing:
            raise MT103ParseError(
                "Mandatory MT103 field(s) missing: " + ", ".join(f":{t}:" for t in missing) + "."
            )

    # -- header blocks --------------------------------------------------------------
    @staticmethod
    def _lt_to_bic(lt: str) -> str | None:
        if len(lt) != 12:
            return None
        bic = lt[:8] + lt[9:12]
        return bic if is_valid_bic(bic) else None

    def header_parties(self) -> tuple[str | None, str | None, str | None]:
        """Return (sender BIC, receiver BIC, priority)."""
        b1 = self.mt.basic_header or ""
        b2 = self.mt.application_header or ""
        own = self._lt_to_bic(b1[3:15]) if len(b1) >= 15 else None
        if b2.startswith("I") and len(b2) >= 16:
            priority = b2[16] if len(b2) > 16 else None
            return own, self._lt_to_bic(b2[4:16]), priority
        if b2.startswith("O") and len(b2) >= 26:
            priority = b2[46] if len(b2) > 46 else None
            return self._lt_to_bic(b2[14:26]), own, priority
        return own, None, None

    # -- conversions ----------------------------------------------------------------
    def agent(self, a: AgentField, f: MTField, xpath: str) -> tuple[Agent, Account | None]:
        out = Agent(bic=a.bic)
        ident = a.identifier
        if ident.clearing_code:
            code = MT_CLEARING_CODES.get(ident.clearing_code)
            if ident.clearing_code == "RT":
                pass  # handled by caller as clearing channel
            elif code and ident.clearing_id:
                out.clearing_code, out.member_id = code, self.fit(ident.clearing_id, 35, f, xpath)
            elif ident.clearing_id:
                out.clearing_proprietary = ident.clearing_code
                out.member_id = self.fit(ident.clearing_id, 35, f, xpath)
                self.lossy(
                    f,
                    f"clearing code //{ident.clearing_code} has no ISO 20022 external code; "
                    "it was carried as a proprietary clearing system identifier.",
                    "Check that the receiving system recognises the proprietary clearing code.",
                    xpath,
                )
        if a.name:
            out.name = self.fit(a.name, 140, f, f"{xpath}/FinInstnId/Nm")
        out.address = [self.fit(x, 70, f, f"{xpath}/FinInstnId/PstlAdr/AdrLine") for x in a.address]
        if a.location:
            out.address.append(a.location[:70])
            self.lossy(
                f,
                f"option B location '{a.location}' has no structured equivalent; it was "
                "carried as an address line.",
                "If the location identifies a branch, consider identifying the agent by BIC.",
                xpath,
            )
        unidentified = a.bic is None and a.name is None and not out.member_id
        if unidentified and not a.location and ident.account:
            self.lossy(
                f,
                "the agent is identified only by an account; the institution itself is "
                "not identified.",
                "Identify the agent with a BIC or a clearing system member ID.",
                xpath,
            )
        if ident.dc_mark:
            self.lossy(
                f,
                f"debit/credit mark '/{ident.dc_mark}/' has no pacs.008 equivalent and was "
                "dropped.",
                "The account itself is carried in the agent's account element.",
                xpath,
            )
        return out, Account.of(ident.account)

    def party(self, p: PartyField, f: MTField, xpath: str) -> tuple[Party, Account | None]:
        out = Party(any_bic=p.bic)
        if p.name:
            out.name = self.fit(p.name, 140, f, f"{xpath}/Nm")
        out.address = [self.fit(x, 70, f, f"{xpath}/PstlAdr/AdrLine") for x in p.address]
        if len(out.address) > 7:
            self.lossy(
                f,
                "more than 7 address lines; extra lines were dropped.",
                "Shorten the address.",
                xpath,
            )
            out.address = out.address[:7]
        if p.country:
            if len(p.country) == 2 and p.country.isalpha() and p.country.isupper():
                out.country = p.country
            else:
                self.lossy(
                    f,
                    f"country '{p.country}' is not a 2-letter ISO code; it was dropped.",
                    "Use an ISO 3166 alpha-2 country code on line 3.",
                    f"{xpath}/PstlAdr/Ctry",
                )
        if p.town:
            out.town = self.fit(p.town, 35, f, f"{xpath}/PstlAdr/TwnNm")
        ids = [
            OtherId(self.fit(i, 35, f, f"{xpath}/Id"), code, (iss or None) and iss[:35])
            for code, iss, i in p.identifiers
        ]
        out.is_person = p.is_person
        if p.is_person:
            out.person_ids = ids
            if p.birth_date:
                if p.birth_city and p.birth_country and len(p.birth_country) == 2:
                    out.birth_date = p.birth_date
                    out.birth_city = self.fit(
                        p.birth_city, 35, f, f"{xpath}/Id/PrvtId/DtAndPlcOfBirth/CityOfBirth"
                    )
                    out.birth_country = p.birth_country
                else:
                    self.lossy(
                        f,
                        "date of birth given without a complete place of birth (line 5/CC/City); "
                        "it was dropped.",
                        "pacs.008 requires birth date, city and country together.",
                        f"{xpath}/Id/PrvtId/DtAndPlcOfBirth",
                    )
        else:
            out.org_ids = ids
            if p.birth_date or p.birth_city:
                self.lossy(
                    f,
                    "birth details given for a party that is not identified as a person; "
                    "they were dropped.",
                    "Add a person identifier (e.g. NIDN/CCPT) so the party maps to PrvtId.",
                    f"{xpath}/Id",
                )
        if out.any_bic and out.is_person:
            out.is_person = False
        for extra in p.extra:
            self.lossy(
                f, f"additional detail '{extra}' could not be mapped.", "Review the source.", xpath
            )
        return out, Account.of(p.account)

    # -- main -----------------------------------------------------------------------
    def run(self) -> Pacs008:
        self.check_structure()
        mt = self.mt
        f20 = mt.get("20")
        f32a = mt.get("32A")
        f71a = mt.get("71A")
        f50 = mt.get("50")
        f59 = mt.get("59")
        assert f20 and f32a and f71a and f50 and f59  # guaranteed by check_structure

        reference = f20.value.strip()
        if not reference or len(reference) > 16 or reference.startswith("/") or "//" in reference:
            raise MT103ParseError(
                "Field :20: must be 1-16 characters, not start with '/' or contain '//'.",
                line=f20.line,
                tag="20",
            )
        amt = parse_32a(f32a)
        doc = Pacs008(
            msg_id=self.msg_id or reference,
            created=self.created,
            instr_id=reference,
            currency=amt.currency,
            amount=amt.amount,
            settlement_date=amt.value_date,
        )

        sender, receiver, priority = self.header_parties()
        if sender:
            doc.instg_agt = Agent(bic=sender)
        if receiver:
            doc.instd_agt = Agent(bic=receiver)
        if priority == "U":
            doc.instr_priority = "HIGH"

        self.map_user_header(doc)
        self.map_23b(doc, mt.get("23B"))
        for item in mt.get_all("23E"):
            self.map_23e(doc, item)
        if (f := mt.get("26T")) is not None:
            doc.purpose_proprietary = f.value.strip()[:35]
        for item in mt.get_all("13C"):
            self.map_13c(doc, item)

        code = f71a.value.strip()
        if code not in _CHARGES:
            raise MT103ParseError("Field :71A: must be OUR, SHA or BEN.", line=f71a.line, tag="71A")
        doc.charge_bearer = _CHARGES[code]

        if (f := mt.get("33B")) is not None:
            instd = parse_ccy_amount(f)
            doc.instructed_currency, doc.instructed_amount = instd.currency, instd.amount
        if (f := mt.get("36")) is not None:
            doc.exchange_rate = parse_rate(f)
        for item in mt.get_all("71F"):
            c = parse_ccy_amount(item)
            if doc.instg_agt is None:
                self.lossy(
                    item,
                    "the sender's BIC is unknown (no block 1/2), so the charging agent "
                    "is left unidentified.",
                    "Provide the full FIN message with header blocks.",
                    f"{_TX}/ChrgsInf/Agt",
                )
            doc.charges.append(
                Charge(
                    c.currency, c.amount, Agent(bic=doc.instg_agt.bic if doc.instg_agt else None)
                )
            )
        if (f := mt.get("71G")) is not None:
            c = parse_ccy_amount(f)
            if doc.instd_agt is None:
                self.lossy(
                    f,
                    "the receiver's BIC is unknown (no block 2), so the charging agent "
                    "is left unidentified.",
                    "Provide the full FIN message with header blocks.",
                    f"{_TX}/ChrgsInf/Agt",
                )
            doc.charges.append(
                Charge(
                    c.currency, c.amount, Agent(bic=doc.instd_agt.bic if doc.instd_agt else None)
                )
            )

        doc.debtor, doc.debtor_account = self.party(parse_party(f50), f50, f"{_TX}/Dbtr")
        doc.creditor, doc.creditor_account = self.party(parse_party(f59), f59, f"{_TX}/Cdtr")

        if (f := mt.get("51")) is not None:
            self.unmapped(
                f,
                "sending institution (FileAct only) has no pacs.008 equivalent.",
                "The sender is already identified by InstgAgt.",
                Severity.INFO,
            )
        self.map_agents(doc)
        if (f := mt.get("70")) is not None:
            self.map_70(doc, f)
        if (f := mt.get("72")) is not None:
            self.map_72(doc, f)
        if (f := mt.get("77B")) is not None:
            self.map_77b(doc, f)
        if (f := mt.get("77T")) is not None:
            self.unmapped(
                f,
                "envelope contents (MT103 REMIT) are not carried in pacs.008.",
                "Send the extended remittance data separately (e.g. remt.001) or as "
                "structured remittance information.",
            )
        for f in mt.fields:
            if f.tag not in _KNOWN_TAGS:
                self.unmapped(f, "is not an MT103 field and was ignored.", "Remove the field.")
        return doc

    def map_user_header(self, doc: Pacs008) -> None:
        for tag, value in self.mt.user_header.items():
            pseudo = MTField(tag, value, 1)
            if tag == "121":
                if is_valid_uetr(value):
                    doc.uetr = value
                elif is_valid_uetr(value.lower()):
                    doc.uetr = value.lower()
                else:
                    self.lossy(
                        pseudo,
                        f"UETR '{value}' is not a valid UUIDv4 and was dropped.",
                        "Provide a lowercase UUIDv4 in block 3 field 121.",
                        f"{_TX}/PmtId/UETR",
                    )
            elif tag == "103":
                self.unmapped(
                    pseudo,
                    f"FIN service identifier '{value}' (block 3) has no base ISO 20022 equivalent.",
                    "Set the clearing system or service level "
                    "required by the target market infrastructure.",
                )
            elif tag in _INFO_HEADER_TAGS:
                self.unmapped(
                    pseudo,
                    f"block 3 {_INFO_HEADER_TAGS[tag]} was not carried over.",
                    "No action needed unless your process relies on this header field.",
                    Severity.INFO,
                )
            else:
                self.unmapped(
                    pseudo,
                    "unknown block 3 field was ignored.",
                    "Review the header.",
                    Severity.INFO,
                )

    def map_23b(self, doc: Pacs008, f: MTField | None) -> None:
        if f is None:
            return
        code = f.value.strip()
        if code == "CRED":
            return
        if code == "CRTS":
            self.lossy(
                f,
                "CRTS marks a test-and-training message; pacs.008 has no equivalent.",
                "Make sure the output is only used in a test environment.",
            )
            return
        if code in {"SPAY", "SPRI", "SSTD"}:
            doc.service_levels.append(("Prtry", code))
            self.lossy(
                f,
                f"bank operation code {code} has no base ISO 20022 code; it was carried "
                "as a proprietary service level.",
                "Agree the service level code with the receiver.",
                f"{_TX}/PmtTpInf/SvcLvl/Prtry",
            )
            return
        raise MT103ParseError(
            f"Field :23B: '{code}' is not a valid bank operation code.", line=f.line, tag="23B"
        )

    def map_23e(self, doc: Pacs008, f: MTField) -> None:
        code, _, info = f.value.strip().partition("/")
        info_text = info.strip() or None
        if code in _23E_CREDITOR_AGENT:
            doc.instr_for_cdtr_agt.append(
                Instruction(
                    code,
                    info_text and self.fit(info_text, 140, f, f"{_TX}/InstrForCdtrAgt/InstrInf"),
                )
            )
        elif code in _23E_NEXT_AGENT_CODED:
            doc.instr_for_nxt_agt.append(
                Instruction(
                    _23E_NEXT_AGENT_CODED[code],
                    info_text and self.fit(info_text, 140, f, f"{_TX}/InstrForNxtAgt/InstrInf"),
                )
            )
        elif code in _23E_NEXT_AGENT_TEXT:
            doc.instr_for_nxt_agt.append(
                Instruction(
                    None,
                    self.fit(
                        f"/{code}/{info}".rstrip("/"), 140, f, f"{_TX}/InstrForNxtAgt/InstrInf"
                    ),
                )
            )
        elif code == "SDVA":
            doc.service_levels.append(("Cd", "SDVA"))
        elif code in _23E_CATEGORY:
            if doc.category_purpose is None:
                doc.category_purpose = code
            else:
                self.lossy(
                    f,
                    f"only one category purpose fits; '{code}' was dropped "
                    f"(kept '{doc.category_purpose}').",
                    "Review the instruction codes.",
                    f"{_TX}/PmtTpInf/CtgyPurp",
                )
        else:
            raise MT103ParseError(
                f"Field :23E: '{code}' is not a valid MT103 instruction code.",
                line=f.line,
                tag="23E",
            )
        if info_text and code in {"SDVA", "INTC", "CORT"}:
            self.lossy(
                f,
                f"additional information '{info_text}' for {code} has no place in "
                "pacs.008 and was dropped.",
                "Move the information to field 72.",
            )

    def map_13c(self, doc: Pacs008, f: MTField) -> None:
        t = parse_time_indication(f)
        if t.code in _13C_REQUEST:
            el = _13C_REQUEST[t.code]
            if el in doc.time_request:
                self.lossy(
                    f,
                    f"{t.code} given more than once; only the first is kept.",
                    "Remove duplicates.",
                )
            else:
                doc.time_request[el] = f"{t.time}{t.offset}"
        elif t.code in _13C_INDICATION:
            if doc.settlement_date is None:  # pragma: no cover - 32A is mandatory
                return
            stamp = f"{doc.settlement_date.isoformat()}T{t.time}{t.offset}"
            if t.code == "SNDTIME":
                doc.debit_time = stamp
            else:
                doc.credit_time = stamp
        else:
            self.unmapped(
                f,
                f"time indication code '{t.code}' is not recognised.",
                "Use CLSTIME, TILTIME, FROTIME, REJTIME, SNDTIME or RNCTIME.",
            )

    def map_agents(self, doc: Pacs008) -> None:
        mt = self.mt
        if (f := mt.get("52")) is not None:
            doc.debtor_agent, doc.debtor_agent_account = self._agent_with_rt(
                doc, f, f"{_TX}/DbtrAgt"
            )
        elif doc.instg_agt is not None:
            doc.debtor_agent = Agent(bic=doc.instg_agt.bic)
        else:
            self._note(
                IssueCode.MT_FIELD_LOSSY,
                "No :52a: field and no sender BIC (block 1/2): the debtor agent is unidentified.",
                "Provide the full FIN message with header blocks, or field 52a.",
                line=None,
                xpath=f"{_TX}/DbtrAgt",
            )

        f53, f54, f55 = mt.get("53"), mt.get("54"), mt.get("55")
        cover = (f53 is not None and f53.option in {"A", "D"}) or f54 is not None or f55 is not None
        if f53 is not None:
            a = parse_agent(f53)
            if f53.option == "B" and a.location is None and a.identifier.account:
                doc.settlement_account = Account.of(a.identifier.account)
                doc.settlement_method = "INGA" if a.identifier.dc_mark == "C" else "INDA"
            else:
                doc.instg_rmbrsmnt_agt, doc.instg_rmbrsmnt_agt_acct = self.agent(
                    a, f53, f"{_GH}/SttlmInf/InstgRmbrsmntAgt"
                )
                if f53.option == "B" and not cover:
                    # a location-only 53B names a branch, not a cover intermediary
                    doc.settlement_method = "INDA"
        if f54 is not None:
            doc.instd_rmbrsmnt_agt, doc.instd_rmbrsmnt_agt_acct = self.agent(
                parse_agent(f54), f54, f"{_GH}/SttlmInf/InstdRmbrsmntAgt"
            )
        if f55 is not None:
            doc.thrd_rmbrsmnt_agt, doc.thrd_rmbrsmnt_agt_acct = self.agent(
                parse_agent(f55), f55, f"{_GH}/SttlmInf/ThrdRmbrsmntAgt"
            )
        if cover:
            doc.settlement_method = "COVE"

        if (f := mt.get("56")) is not None:
            doc.intrmy_agt1, doc.intrmy_agt1_acct = self._agent_with_rt(doc, f, f"{_TX}/IntrmyAgt1")
        if (f := mt.get("57")) is not None:
            a = parse_agent(f)
            if f.option == "B":
                agent, acct = self.agent(
                    AgentField(a.tag, a.line, a.identifier), f, f"{_TX}/CdtrAgt"
                )
                agent.bic = doc.instd_agt.bic if doc.instd_agt else None
                if a.location:
                    agent.branch_name = a.location[:140]
                doc.creditor_agent, doc.creditor_agent_account = agent, acct
            else:
                doc.creditor_agent, doc.creditor_agent_account = self._agent_with_rt(
                    doc, f, f"{_TX}/CdtrAgt"
                )
        elif doc.instd_agt is not None:
            doc.creditor_agent = Agent(bic=doc.instd_agt.bic)
        else:
            self._note(
                IssueCode.MT_FIELD_LOSSY,
                "No :57a: field and no receiver BIC (block 2): the creditor agent is unidentified.",
                "Provide the full FIN message with header blocks, or field 57a.",
                line=None,
                xpath=f"{_TX}/CdtrAgt",
            )

    def _agent_with_rt(self, doc: Pacs008, f: MTField, xpath: str) -> tuple[Agent, Account | None]:
        a = parse_agent(f)
        if a.identifier.clearing_code == "RT":
            doc.clearing_channel = "RTGS"
        return self.agent(a, f, xpath)

    def map_70(self, doc: Pacs008, f: MTField) -> None:
        text = "".join(f.lines)
        doc.remittance.append(self.fit(text, 140, f, f"{_TX}/RmtInf/Ustrd"))
        for code, value in split_codewords(f.lines):
            if code == "ROC" and value and doc.end_to_end_id == "NOTPROVIDED":
                ref = value.split("/")[0].strip()
                if ref:
                    doc.end_to_end_id = self.fit(ref, 35, f, f"{_TX}/PmtId/EndToEndId")

    def map_72(self, doc: Pacs008, f: MTField) -> None:
        for code, value in split_codewords(f.lines):
            if code == "ACC":
                doc.instr_for_cdtr_agt.append(
                    Instruction(None, self.fit(value, 140, f, f"{_TX}/InstrForCdtrAgt/InstrInf"))
                )
            elif code == "INS":
                agent = Agent()
                if is_valid_bic(value):
                    agent.bic = value
                else:
                    agent.name = self.fit(value, 140, f, f"{_TX}/PrvsInstgAgt1/FinInstnId/Nm")
                if doc.prvs_instg_agt1 is None:
                    doc.prvs_instg_agt1 = agent
                else:
                    doc.instr_for_nxt_agt.append(
                        Instruction(
                            None,
                            self.fit(f"/INS/{value}", 140, f, f"{_TX}/InstrForNxtAgt/InstrInf"),
                        )
                    )
            elif code == "ROC" and doc.end_to_end_id == "NOTPROVIDED" and value:
                doc.end_to_end_id = self.fit(
                    value.split("/")[0].strip(), 35, f, f"{_TX}/PmtId/EndToEndId"
                )
                doc.instr_for_nxt_agt.append(
                    Instruction(
                        None, self.fit(f"/ROC/{value}", 140, f, f"{_TX}/InstrForNxtAgt/InstrInf")
                    )
                )
            else:
                text = f"/{code}/{value}" if code else value
                doc.instr_for_nxt_agt.append(
                    Instruction(None, self.fit(text, 140, f, f"{_TX}/InstrForNxtAgt/InstrInf"))
                )

    def map_77b(self, doc: Pacs008, f: MTField) -> None:
        for code, value in split_codewords(f.lines):
            reg = Regulatory()
            body = value
            if code in {"ORDERRES", "BENEFRES"}:
                reg.indicator = "DEBT" if code == "ORDERRES" else "CRED"
                ctry, sep, rest = value.partition("//")
                if sep and len(ctry) == 2 and ctry.isalpha():
                    reg.country = ctry.upper()
                    body = rest
            elif code:
                reg.type = code[:35]
            reg.info = [
                body[i : i + 35] for i in range(0, len(body), 35) if body[i : i + 35].strip()
            ]
            if len(doc.regulatory) >= 10:
                self.lossy(
                    f,
                    "more than 10 regulatory entries; extra entries were dropped.",
                    "Consolidate the regulatory reporting.",
                    f"{_TX}/RgltryRptg",
                )
                break
            doc.regulatory.append(reg)


def map_mt103(
    mt: MTMessage,
    *,
    msg_id: str | None = None,
    created_at: datetime | None = None,
) -> tuple[Pacs008, list[ValidationIssue]]:
    """Map a tokenized MT103 into the intermediate :class:`Pacs008` model.

    Raises:
        MT103ParseError: If mandatory fields are missing or a field is malformed.
    """
    mapper = _Mapper(mt, msg_id, created_at)
    doc = mapper.run()
    return doc, mapper.issues


# --------------------------------------------------------------------------------------
# Serialization (strict XSD sequence order)
# --------------------------------------------------------------------------------------


def _q(name: str) -> str:
    return f"{{{_NS}}}{name}"


def _sub(
    parent: etree._Element, name: str, text: str | None = None, **attrib: str
) -> etree._Element:
    el = etree.SubElement(parent, _q(name), attrib)
    if text is not None:
        el.text = text
    return el


def _account(parent: etree._Element, name: str, acct: Account | None) -> None:
    if acct is None:
        return
    el = _sub(_sub(parent, name), "Id")
    if acct.iban:
        _sub(el, "IBAN", acct.iban)
    else:
        _sub(_sub(el, "Othr"), "Id", acct.other)


def _agent(parent: etree._Element, name: str, agent: Agent | None) -> None:
    if agent is None:
        return
    el = _sub(parent, name)
    fin = _sub(el, "FinInstnId")
    if agent.bic:
        _sub(fin, "BICFI", agent.bic)
    if agent.member_id:
        clr = _sub(fin, "ClrSysMmbId")
        if agent.clearing_code or agent.clearing_proprietary:
            sys_id = _sub(clr, "ClrSysId")
            if agent.clearing_code:
                _sub(sys_id, "Cd", agent.clearing_code)
            else:
                _sub(sys_id, "Prtry", agent.clearing_proprietary)
        _sub(clr, "MmbId", agent.member_id)
    if agent.name:
        _sub(fin, "Nm", agent.name)
    if agent.address:
        adr = _sub(fin, "PstlAdr")
        for line in agent.address[:7]:
            _sub(adr, "AdrLine", line)
    if agent.branch_name:
        _sub(_sub(el, "BrnchId"), "Nm", agent.branch_name)


def _other_ids(parent: etree._Element, ids: list[OtherId]) -> None:
    for oid in ids:
        othr = _sub(parent, "Othr")
        _sub(othr, "Id", oid.id)
        if oid.scheme_code:
            _sub(_sub(othr, "SchmeNm"), "Cd", oid.scheme_code)
        if oid.issuer:
            _sub(othr, "Issr", oid.issuer)


def _party(parent: etree._Element, name: str, party: Party) -> None:
    el = _sub(parent, name)
    if party.name:
        _sub(el, "Nm", party.name)
    if party.town or party.country or party.address:
        adr = _sub(el, "PstlAdr")
        if party.town:
            _sub(adr, "TwnNm", party.town)
        if party.country:
            _sub(adr, "Ctry", party.country)
        for line in party.address[:7]:
            _sub(adr, "AdrLine", line)
    if party.is_person and (party.birth_date or party.person_ids):
        prvt = _sub(_sub(el, "Id"), "PrvtId")
        if party.birth_date and party.birth_city and party.birth_country:
            dob = _sub(prvt, "DtAndPlcOfBirth")
            _sub(dob, "BirthDt", party.birth_date.isoformat())
            _sub(dob, "CityOfBirth", party.birth_city)
            _sub(dob, "CtryOfBirth", party.birth_country)
        _other_ids(prvt, party.person_ids)
    elif party.any_bic or party.org_ids:
        org = _sub(_sub(el, "Id"), "OrgId")
        if party.any_bic:
            _sub(org, "AnyBIC", party.any_bic)
        _other_ids(org, party.org_ids)


def _instructions(parent: etree._Element, name: str, items: list[Instruction]) -> None:
    for ins in items:
        el = _sub(parent, name)
        if ins.code:
            _sub(el, "Cd", ins.code)
        if ins.info:
            _sub(el, "InstrInf", ins.info)


def serialize_pacs008(doc: Pacs008) -> bytes:
    """Serialize the intermediate model as a pacs.008.001.08 document (UTF-8 bytes)."""
    root = etree.Element(_q("Document"), nsmap={None: _NS})
    body = _sub(root, "FIToFICstmrCdtTrf")

    gh = _sub(body, "GrpHdr")
    _sub(gh, "MsgId", doc.msg_id)
    _sub(gh, "CreDtTm", doc.created)
    _sub(gh, "NbOfTxs", "1")
    sttl = _sub(gh, "SttlmInf")
    _sub(sttl, "SttlmMtd", doc.settlement_method)
    _account(sttl, "SttlmAcct", doc.settlement_account)
    _agent(sttl, "InstgRmbrsmntAgt", doc.instg_rmbrsmnt_agt)
    _account(sttl, "InstgRmbrsmntAgtAcct", doc.instg_rmbrsmnt_agt_acct)
    _agent(sttl, "InstdRmbrsmntAgt", doc.instd_rmbrsmnt_agt)
    _account(sttl, "InstdRmbrsmntAgtAcct", doc.instd_rmbrsmnt_agt_acct)
    _agent(sttl, "ThrdRmbrsmntAgt", doc.thrd_rmbrsmnt_agt)
    _account(sttl, "ThrdRmbrsmntAgtAcct", doc.thrd_rmbrsmnt_agt_acct)

    tx = _sub(body, "CdtTrfTxInf")
    pmt = _sub(tx, "PmtId")
    if doc.instr_id:
        _sub(pmt, "InstrId", doc.instr_id)
    _sub(pmt, "EndToEndId", doc.end_to_end_id)
    if doc.uetr:
        _sub(pmt, "UETR", doc.uetr)

    if doc.instr_priority or doc.clearing_channel or doc.service_levels or doc.category_purpose:
        pti = _sub(tx, "PmtTpInf")
        if doc.instr_priority:
            _sub(pti, "InstrPrty", doc.instr_priority)
        if doc.clearing_channel:
            _sub(pti, "ClrChanl", doc.clearing_channel)
        for kind, value in doc.service_levels:
            _sub(_sub(pti, "SvcLvl"), kind, value)
        if doc.category_purpose:
            _sub(_sub(pti, "CtgyPurp"), "Cd", doc.category_purpose)

    _sub(tx, "IntrBkSttlmAmt", doc.amount, Ccy=doc.currency)
    if doc.settlement_date:
        _sub(tx, "IntrBkSttlmDt", doc.settlement_date.isoformat())
    if doc.debit_time or doc.credit_time:
        ind = _sub(tx, "SttlmTmIndctn")
        if doc.debit_time:
            _sub(ind, "DbtDtTm", doc.debit_time)
        if doc.credit_time:
            _sub(ind, "CdtDtTm", doc.credit_time)
    if doc.time_request:
        req = _sub(tx, "SttlmTmReq")
        for el in ("CLSTm", "TillTm", "FrTm", "RjctTm"):
            if el in doc.time_request:
                _sub(req, el, doc.time_request[el])
    if doc.instructed_amount and doc.instructed_currency:
        _sub(tx, "InstdAmt", doc.instructed_amount, Ccy=doc.instructed_currency)
    if doc.exchange_rate:
        _sub(tx, "XchgRate", doc.exchange_rate)
    _sub(tx, "ChrgBr", doc.charge_bearer)
    for charge in doc.charges:
        ci = _sub(tx, "ChrgsInf")
        _sub(ci, "Amt", charge.amount, Ccy=charge.currency)
        _agent(ci, "Agt", charge.agent)
    _agent(tx, "PrvsInstgAgt1", doc.prvs_instg_agt1)
    _agent(tx, "InstgAgt", doc.instg_agt)
    _agent(tx, "InstdAgt", doc.instd_agt)
    _agent(tx, "IntrmyAgt1", doc.intrmy_agt1)
    _account(tx, "IntrmyAgt1Acct", doc.intrmy_agt1_acct)
    _party(tx, "Dbtr", doc.debtor)
    _account(tx, "DbtrAcct", doc.debtor_account)
    _agent(tx, "DbtrAgt", doc.debtor_agent)
    _account(tx, "DbtrAgtAcct", doc.debtor_agent_account)
    _agent(tx, "CdtrAgt", doc.creditor_agent)
    _account(tx, "CdtrAgtAcct", doc.creditor_agent_account)
    _party(tx, "Cdtr", doc.creditor)
    _account(tx, "CdtrAcct", doc.creditor_account)
    _instructions(tx, "InstrForCdtrAgt", doc.instr_for_cdtr_agt)
    _instructions(tx, "InstrForNxtAgt", doc.instr_for_nxt_agt)
    if doc.purpose_proprietary:
        _sub(_sub(tx, "Purp"), "Prtry", doc.purpose_proprietary)
    for reg in doc.regulatory:
        rr = _sub(tx, "RgltryRptg")
        if reg.indicator:
            _sub(rr, "DbtCdtRptgInd", reg.indicator)
        dtls = _sub(rr, "Dtls")
        if reg.type:
            _sub(dtls, "Tp", reg.type)
        if reg.country:
            _sub(dtls, "Ctry", reg.country)
        for info in reg.info:
            _sub(dtls, "Inf", info)
    if doc.remittance:
        rmt = _sub(tx, "RmtInf")
        for text in doc.remittance:
            _sub(rmt, "Ustrd", text)

    etree.indent(root, space="  ")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def translate_mt103(
    mt103: str,
    *,
    msg_id: str | None = None,
    created_at: datetime | None = None,
    schemas: SchemaRegistry | None = None,
) -> TranslationResult:
    """Translate an MT103 into an ISO 20022 ``pacs.008.001.08`` document.

    The output is validated against the pacs.008.001.08 XSD (the bundled base schema, or
    the one in ``schemas`` when given) and run through the semantic checks. Fields that
    cannot be carried over faithfully are reported as ``MT_FIELD_UNMAPPED``,
    ``MT_FIELD_TRUNCATED`` or ``MT_FIELD_LOSSY`` issues.

    This is an independent mapping onto the base ISO schema. It is not an official
    SWIFT translation and does not apply CBPR+ or other market-infrastructure rules.

    Args:
        mt103: The FIN message (blocks 1-5), or only its block-4 text.
        msg_id: ``GrpHdr/MsgId``. Defaults to field :20:.
        created_at: ``GrpHdr/CreDtTm``. Defaults to the current UTC time; pass a value for
            deterministic output. A naive datetime is treated as UTC.
        schemas: Registry to validate the output with, for example one holding your own
            usage-guideline ``pacs.008.001.08`` XSD. Defaults to the bundled schemas.

    Returns:
        A :class:`~isorailkit.models.TranslationResult`.

    Raises:
        MT103ParseError: If the input is not a parseable MT103.
    """
    doc, issues = map_mt103(parse_mt(mt103), msg_id=msg_id, created_at=created_at)
    xml = serialize_pacs008(doc)
    validation = validate(
        xml,
        message_type=TARGET_MESSAGE,
        source="translated pacs.008.001.08",
        schemas=schemas,
    )
    return TranslationResult(xml=xml.decode("utf-8"), issues=issues, validation=validation)
