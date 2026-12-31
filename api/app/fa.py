"""Odczyt faktury ustrukturyzowanej FA(2) i FA(3).

Netto, brutto, numer i strony pochodzą z metadanych KSeF. Z XML bierzemy to,
czego w metadanych nie ma: adresy, płatność, pozycje i VAT w walucie faktury.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring


class UnsupportedInvoice(Exception):
    pass


@dataclass
class Item:
    description: str | None
    unit: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    amounts_include_vat: bool
    vat_rate: str | None
    before_correction: bool


@dataclass
class Details:
    vat_amount: Decimal | None = None
    seller_address: str | None = None
    buyer_address: str | None = None
    due_date: date | None = None
    amount_due: Decimal | None = None
    paid_at_issue: bool = False
    partial_payments: list[tuple[Decimal, date]] = field(default_factory=list)
    bank_account: str | None = None
    split_payment: bool = False
    items: list[Item] = field(default_factory=list)


def _text(node: Element, path: str) -> str | None:
    # {*} pomija przestrzeń nazw, która różni się między wersjami schematu
    value = node.findtext("/".join(f"{{*}}{name}" for name in path.split("/")))
    return value.strip() or None if value else None


def _decimal(node: Element, path: str) -> Decimal | None:
    value = _text(node, path)
    return Decimal(value) if value else None


def _address(root: Element, party: str) -> str | None:
    lines = [_text(root, f"{party}/Adres/{line}") for line in ("AdresL1", "AdresL2")]
    return ", ".join(filter(None, lines)) or None


def _amount_due(invoice: Element) -> Decimal | None:
    if _text(invoice, "Rozliczenie/DoRozliczenia"):  # nadpłata, nic nie zostaje do zapłaty
        return Decimal(0)
    due = _decimal(invoice, "Rozliczenie/DoZaplaty")
    return due if due is not None else _decimal(invoice, "P_15")


def _partial_payments(invoice: Element) -> list[tuple[Decimal, date]]:
    return [
        (_decimal(node, "KwotaZaplatyCzesciowej"), date.fromisoformat(_text(node, "DataZaplatyCzesciowej")[:10]))
        for node in invoice.findall("{*}Platnosc/{*}ZaplataCzesciowa")
        if _decimal(node, "KwotaZaplatyCzesciowej")
    ]


def _item(row: Element) -> Item:
    net_price, net_amount = _decimal(row, "P_9A"), _decimal(row, "P_11")
    gross_price, gross_amount = _decimal(row, "P_9B"), _decimal(row, "P_11A")
    gross = net_price is None and net_amount is None and (gross_price is not None or gross_amount is not None)
    return Item(
        description=_text(row, "P_7"),
        unit=_text(row, "P_8A"),
        quantity=_decimal(row, "P_8B"),
        unit_price=gross_price if gross else net_price,
        amount=gross_amount if gross else net_amount,
        amounts_include_vat=gross,
        vat_rate=_text(row, "P_12"),
        before_correction=_text(row, "StanPrzed") == "1",
    )


def parse(xml: bytes) -> Details:
    try:
        root = fromstring(xml)
    except (ParseError, DefusedXmlException) as error:
        raise UnsupportedInvoice("nieczytelny XML") from error
    invoice = root.find("{*}Fa")
    if invoice is None:
        raise UnsupportedInvoice("schemat inny niż FA")
    due_dates = [
        date.fromisoformat(node.text.strip()[:10])
        for node in invoice.findall("{*}Platnosc/{*}TerminPlatnosci/{*}Termin")
        if node.text
    ]
    return Details(
        vat_amount=sum((_decimal(invoice, f"P_14_{rate}") or Decimal(0) for rate in range(1, 6)), Decimal(0)),
        seller_address=_address(root, "Podmiot1"),
        buyer_address=_address(root, "Podmiot2"),
        due_date=min(due_dates, default=None),  # przy ratach liczy się najbliższa
        amount_due=_amount_due(invoice),
        # „2” oznacza zapłatę całości w częściach
        paid_at_issue=_text(invoice, "Platnosc/Zaplacono") == "1"
        or _text(invoice, "Platnosc/ZnacznikZaplatyCzesciowej") == "2",
        partial_payments=_partial_payments(invoice),
        bank_account=_text(invoice, "Platnosc/RachunekBankowy/NrRB"),
        split_payment=_text(invoice, "Adnotacje/P_18A") == "1",
        items=[_item(row) for row in invoice.findall("{*}FaWiersz")],
    )
