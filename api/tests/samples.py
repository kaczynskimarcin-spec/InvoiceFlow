"""Przykładowe faktury FA(3) z fikcyjnymi danymi."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape


def fa3(seller: str, buyer: str, number: str, items: list[tuple], due_in_days: int = 14, paid: bool = False,
        currency: str = "PLN", gross_error: str = "0", split_payment: bool = False,
        prepaid: str = "", deduction: str = "") -> bytes:
    """items: (nazwa, jednostka, ilość, cena netto); całość ze stawką 23%."""
    today = date.today()
    rows, net = [], Decimal(0)
    for index, (name, unit, quantity, price) in enumerate(items, start=1):
        amount = (Decimal(quantity) * Decimal(price)).quantize(Decimal("0.01"))
        net += amount
        rows.append(
            f"<FaWiersz><NrWierszaFa>{index}</NrWierszaFa><P_7>{escape(name)}</P_7><P_8A>{unit}</P_8A>"
            f"<P_8B>{quantity}</P_8B><P_9A>{price}</P_9A><P_11>{amount}</P_11><P_12>23</P_12></FaWiersz>"
        )
    vat = (net * Decimal("0.23")).quantize(Decimal("0.01"))
    vat_in_pln = "" if currency == "PLN" else f"<P_14_1W>{(vat * Decimal('4.25')).quantize(Decimal('0.01'))}</P_14_1W>"
    settlement = "" if not deduction else (
        f"<Rozliczenie><Odliczenia><Kwota>{deduction}</Kwota><Powod>Kompensata</Powod></Odliczenia>"
        f"<SumaOdliczen>{deduction}</SumaOdliczen><DoZaplaty>{net + vat - Decimal(deduction)}</DoZaplaty></Rozliczenie>"
    )
    if paid:
        payment = f"<Zaplacono>1</Zaplacono><DataZaplaty>{today}</DataZaplaty><FormaPlatnosci>2</FormaPlatnosci>"
    else:
        partial = (
            f"<ZnacznikZaplatyCzesciowej>1</ZnacznikZaplatyCzesciowej><ZaplataCzesciowa><KwotaZaplatyCzesciowej>{prepaid}"
            f"</KwotaZaplatyCzesciowej><DataZaplatyCzesciowej>{today}</DataZaplatyCzesciowej></ZaplataCzesciowa>"
        )
        payment = (partial if prepaid else "") + (
            f"<TerminPlatnosci><Termin>{today + timedelta(days=due_in_days)}</Termin></TerminPlatnosci>"
            "<FormaPlatnosci>6</FormaPlatnosci>"
            "<RachunekBankowy><NrRB>11111111111111111111111111</NrRB></RachunekBankowy>"
        )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">
<Naglowek><KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza><WariantFormularza>3</WariantFormularza>
<DataWytworzeniaFa>{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}</DataWytworzeniaFa><SystemInfo>InvoiceFlow test</SystemInfo></Naglowek>
<Podmiot1><DaneIdentyfikacyjne><NIP>{seller}</NIP><Nazwa>Żółta Łódź Testowa Sp. z o.o.</Nazwa></DaneIdentyfikacyjne>
<Adres><KodKraju>PL</KodKraju><AdresL1>ul. Przykładowa 5/2</AdresL1><AdresL2>00-000 Testowo</AdresL2></Adres></Podmiot1>
<Podmiot2><DaneIdentyfikacyjne><NIP>{buyer}</NIP><Nazwa>Firma Demonstracyjna S.A.</Nazwa></DaneIdentyfikacyjne>
<Adres><KodKraju>PL</KodKraju><AdresL1>ul. Fikcyjna 1</AdresL1><AdresL2>00-000 Testowo</AdresL2></Adres><JST>2</JST><GV>2</GV></Podmiot2>
<Fa><KodWaluty>{currency}</KodWaluty><P_1>{today}</P_1><P_2>{number}</P_2><P_13_1>{net}</P_13_1><P_14_1>{vat}</P_14_1>{vat_in_pln}<P_15>{net + vat + Decimal(gross_error)}</P_15>
<Adnotacje><P_16>2</P_16><P_17>2</P_17><P_18>2</P_18><P_18A>{1 if split_payment else 2}</P_18A><Zwolnienie><P_19N>1</P_19N></Zwolnienie>
<NoweSrodkiTransportu><P_22N>1</P_22N></NoweSrodkiTransportu><P_23>2</P_23><PMarzy><P_PMarzyN>1</P_PMarzyN></PMarzy></Adnotacje>
<RodzajFaktury>VAT</RodzajFaktury>{"".join(rows)}{settlement}<Platnosc>{payment}</Platnosc></Fa></Faktura>""".encode()


CONSULTING = [("Usługi doradcze", "godz.", "10", "150.00"), ("Licencja na oprogramowanie", "szt.", "2.5", "200.40")]
