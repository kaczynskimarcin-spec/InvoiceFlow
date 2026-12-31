from datetime import date, timedelta
from decimal import Decimal

import pytest
from app.fa import UnsupportedInvoice, parse
from samples import CONSULTING, fa3


def test_reads_details():
    details = parse(fa3("1111111111", "2222222222", "FV/1", CONSULTING))
    assert details.seller_address == "ul. Przykładowa 5/2, 00-000 Testowo"
    assert details.due_date == date.today() + timedelta(days=14)
    assert (details.paid_at_issue, details.bank_account) == (False, "1" * 26)
    first, second = details.items
    assert (first.description, first.unit, first.quantity, first.unit_price) == ("Usługi doradcze", "godz.", 10, 150)
    assert (second.amount, second.vat_rate, second.amounts_include_vat) == (Decimal("501.00"), "23", False)


def test_split_payment():
    assert parse(fa3("1111111111", "2222222222", "FV/1", CONSULTING, split_payment=True)).split_payment is True
    assert parse(fa3("1111111111", "2222222222", "FV/1", CONSULTING)).split_payment is False


def test_paid_invoice_has_no_due_date():
    details = parse(fa3("1111111111", "2222222222", "FV/1", CONSULTING, paid=True))
    assert (details.paid_at_issue, details.due_date) == (True, None)


def test_older_schema_gross_prices_corrections_and_instalments():
    details = parse(
        b"""<Faktura xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/"><Fa>
        <FaWiersz><P_7>A</P_7><P_9B>123.00</P_9B><P_11A>123.00</P_11A><P_12>23</P_12><StanPrzed>1</StanPrzed></FaWiersz>
        <FaWiersz><P_7>A</P_7><P_9B>61.50</P_9B><P_11A>61.50</P_11A><P_12>23</P_12></FaWiersz>
        <Platnosc><TerminPlatnosci><Termin>2027-02-01</Termin></TerminPlatnosci>
        <TerminPlatnosci><Termin>2027-01-01</Termin></TerminPlatnosci></Platnosc></Fa></Faktura>"""
    )
    assert details.due_date == date(2027, 1, 1)
    assert [(item.amount, item.amounts_include_vat, item.before_correction) for item in details.items] == [
        (Decimal(123), True, True),
        (Decimal("61.50"), True, False),
    ]


@pytest.mark.parametrize(
    "xml",
    [b"<Invoice/>", b"not xml", b'<!DOCTYPE a [<!ENTITY x "y">]><Faktura><Fa>&x;</Fa></Faktura>'],
)
def test_rejects_other_documents(xml):
    with pytest.raises(UnsupportedInvoice):
        parse(xml)


def test_partial_payment_and_deduction():
    details = parse(fa3("1111111111", "2222222222", "FV/1", CONSULTING, prepaid="500.00", deduction="61.23"))
    assert details.partial_payments == [(Decimal(500), date.today())]
    assert details.amount_due == Decimal("2400.00")
    assert details.paid_at_issue is False


@pytest.mark.parametrize(
    ("body", "paid", "due"),
    [
        (b"<Platnosc><ZnacznikZaplatyCzesciowej>2</ZnacznikZaplatyCzesciowej></Platnosc>", True, 100),
        (b"<Rozliczenie><DoRozliczenia>20</DoRozliczenia></Rozliczenie>", False, 0),
    ],
)
def test_settled_in_parts_or_overpaid(body, paid, due):
    details = parse(b"<Faktura><Fa><P_15>100</P_15>" + body + b"</Fa></Faktura>")
    assert (details.paid_at_issue, details.amount_due) == (paid, due)
