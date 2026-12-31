"""Przykładowe dane: fikcyjne firmy i faktury do obejrzenia programu bez KSeF.

python -m app.examples load    wczytuje je do pustej bazy
python -m app.examples clear   usuwa je przed połączeniem z prawdziwym KSeF

Faktury powstają jako XML FA(3) i przechodzą tę samą drogę co pobrane z KSeF.
"""

import base64
import hashlib
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

import psycopg
from psycopg.rows import dict_row

from .payments import set_paid_amount
from .sync import save_invoice

VAT = Decimal("0.23")
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Company:
    nip: str
    name: str
    street: str
    city: str

    @property
    def account(self) -> str:
        """Fikcyjny rachunek z poprawną sumą kontrolną i nieistniejącym numerem banku."""
        number = f"99999999{self.nip:0>16}"
        return f"{98 - int(number + '252100') % 97:02}{number}"


# Numery NIP zaczynają się od 999, bo takiego prefiksu nie ma żaden urząd skarbowy
BUYER = Company("9990000014", "Mglisty Młyn Studio Sp. z o.o.", "ul. Wiatrakowa 8", "61-001 Poznań")
FUEL = Company("9990000103", "Rudy Lis Paliwa Sp. z o.o.", "ul. Szosowa 112", "62-020 Swarzędz")
COMPUTERS = Company("9990000209", "Bajtowy Zaułek Sp. z o.o.", "ul. Krzemowa 3/7", "50-101 Wrocław")
PAPER = Company("9990000304", "Papierowy Żuraw s.c.", "ul. Origami 14", "90-001 Łódź")
HOSTING = Company("9990000416", "Chmurna Serwerownia S.A.", "ul. Światłowodowa 21", "02-001 Warszawa")
OFFICE = Company("9990000505", "Kamienica Pod Zegarem Sp. z o.o.", "pl. Kwadransowy 1", "61-002 Poznań")
ACCOUNTANT = Company("9990000600", "Saldo i Ma Biuro Rachunkowe", "ul. Bilansowa 5", "61-003 Poznań")
COURIER = Company("9990000706", "Szybki Jeż Kurier Sp. z o.o.", "ul. Ekspresowa 40", "40-001 Katowice")
EXPO = Company("9990000801", "Meduza Expo Sp. z o.o.", "ul. Pawilonowa 9", "80-001 Gdańsk")
PRINTER = Company("9990000907", "Drukarnia Nocna Zmiana", "ul. Offsetowa 2", "85-001 Bydgoszcz")
FURNITURE = Company("9990001002", "Złota Klamka Meble Sp. z o.o.", "ul. Stolarska 33", "63-600 Kępno")
COFFEE = Company("9990001108", "Palarnia Czwarta Rano", "ul. Ziarnista 4", "30-001 Kraków")


def invoice_xml(
    seller: Company,
    buyer: Company,
    number: str,
    items: list[tuple[str, str, str, str]],  # nazwa, jednostka, ilość, cena netto
    issued: date,
    due: date | None = None,
    *,
    paid: bool = False,
    currency: str = "PLN",
    split_payment: bool = False,
    prepaid: str = "",
    deduction: str = "",
    gross_error: str = "0",
) -> bytes:
    """Faktura FA(3) ze stawką 23%."""
    rows, net = [], Decimal(0)
    for index, (name, unit, quantity, price) in enumerate(items, start=1):
        amount = (Decimal(quantity) * Decimal(price)).quantize(CENT)
        net += amount
        rows.append(
            f"<FaWiersz><NrWierszaFa>{index}</NrWierszaFa><P_7>{escape(name)}</P_7><P_8A>{unit}</P_8A>"
            f"<P_8B>{quantity}</P_8B><P_9A>{price}</P_9A><P_11>{amount}</P_11><P_12>23</P_12></FaWiersz>"
        )
    vat = (net * VAT).quantize(CENT)
    gross = net + vat + Decimal(gross_error)
    vat_in_pln = "" if currency == "PLN" else f"<P_14_1W>{(vat * Decimal('4.25')).quantize(CENT)}</P_14_1W>"
    settlement = deduction and (
        f"<Rozliczenie><Odliczenia><Kwota>{deduction}</Kwota><Powod>Kompensata</Powod></Odliczenia>"
        f"<SumaOdliczen>{deduction}</SumaOdliczen><DoZaplaty>{gross - Decimal(deduction)}</DoZaplaty></Rozliczenie>"
    )
    if paid:
        payment = f"<Zaplacono>1</Zaplacono><DataZaplaty>{issued}</DataZaplaty><FormaPlatnosci>2</FormaPlatnosci>"
    else:
        payment = prepaid and (
            "<ZnacznikZaplatyCzesciowej>1</ZnacznikZaplatyCzesciowej><ZaplataCzesciowa>"
            f"<KwotaZaplatyCzesciowej>{prepaid}</KwotaZaplatyCzesciowej>"
            f"<DataZaplatyCzesciowej>{issued}</DataZaplatyCzesciowej></ZaplataCzesciowa>"
        )
        payment += (
            f"<TerminPlatnosci><Termin>{due}</Termin></TerminPlatnosci><FormaPlatnosci>6</FormaPlatnosci>"
            f"<RachunekBankowy><NrRB>{seller.account}</NrRB></RachunekBankowy>"
        )

    def party(tag: str, company: Company, extra: str = "") -> str:
        return (
            f"<{tag}><DaneIdentyfikacyjne><NIP>{company.nip}</NIP><Nazwa>{escape(company.name)}</Nazwa>"
            f"</DaneIdentyfikacyjne><Adres><KodKraju>PL</KodKraju><AdresL1>{escape(company.street)}</AdresL1>"
            f"<AdresL2>{escape(company.city)}</AdresL2></Adres>{extra}</{tag}>"
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">
<Naglowek><KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza><WariantFormularza>3</WariantFormularza>
<DataWytworzeniaFa>{issued}T10:00:00Z</DataWytworzeniaFa><SystemInfo>InvoiceFlow</SystemInfo></Naglowek>
{party("Podmiot1", seller)}
{party("Podmiot2", buyer, "<JST>2</JST><GV>2</GV>")}
<Fa><KodWaluty>{currency}</KodWaluty><P_1>{issued}</P_1><P_2>{escape(number)}</P_2>
<P_13_1>{net}</P_13_1><P_14_1>{vat}</P_14_1>{vat_in_pln}<P_15>{gross}</P_15>
<Adnotacje><P_16>2</P_16><P_17>2</P_17><P_18>2</P_18><P_18A>{1 if split_payment else 2}</P_18A>
<Zwolnienie><P_19N>1</P_19N></Zwolnienie><NoweSrodkiTransportu><P_22N>1</P_22N></NoweSrodkiTransportu>
<P_23>2</P_23><PMarzy><P_PMarzyN>1</P_PMarzyN></PMarzy></Adnotacje>
<RodzajFaktury>VAT</RodzajFaktury>{"".join(rows)}{settlement}<Platnosc>{payment}</Platnosc></Fa></Faktura>""".encode()


@dataclass
class Example:
    seller: Company
    number: str  # {} zastępuje miesiąc i rok wystawienia
    issued: int  # dni względem dzisiaj
    due: int
    items: list[tuple[str, str, str, str]]
    options: dict
    paid_percent: int = 0
    approved: bool = False


EXAMPLES = [
    Example(COMPUTERS, "BZ/311/{}", -41, -27, [("Monitor 27 cali", "szt.", "2", "1149.00")], {}, 100, True),
    Example(
        FUEL, "FV/1046/{}", -34, -20,
        [("Paliwo Pb95", "l", "61.35", "5.08"), ("Płyn do spryskiwaczy", "szt.", "2", "14.90")], {}, 100, True,
    ),
    Example(
        PAPER, "PZ/87/{}", -18, -3,
        [("Papier ksero A4", "ryza", "20", "18.90"), ("Toner do drukarki", "szt.", "2", "214.00")], {},
    ),
    Example(
        PAPER, "PZ 087-{}", -17, 12,
        [("Papier ksero A4", "ryza", "20", "18.90"), ("Toner do drukarki", "szt.", "2", "214.00")], {},
    ),
    Example(HOSTING, "CS/2204/{}", -15, 0, [("Hosting i domena, 12 miesięcy", "szt.", "1", "588.00")], {"paid": True}, 0, True),
    Example(
        PRINTER, "{}/58", -14, 0,
        [("Ulotki A5, papier kredowy", "szt.", "2000", "0.21"), ("Katalog, papier matowy", "szt.", "150", "6.40")], {}, 0, True,
    ),
    Example(ACCOUNTANT, "SM/{}", -13, 1, [("Usługi księgowe", "mies.", "1", "890.00")], {}, 0, True),
    Example(
        COMPUTERS, "BZ/348/{}", -10, 4,
        [("Laptop 14 cali", "szt.", "4", "3899.00"), ("Stacja dokująca do laptopa", "szt.", "4", "429.00")],
        {"split_payment": True}, 40, True,
    ),
    Example(COFFEE, "K/77/{}", -8, 6, [("Kawa ziarnista 1 kg", "szt.", "6", "79.00")], {}),
    Example(
        OFFICE, "NAJEM/{}", -7, 9,
        [("Najem biura", "mies.", "1", "4200.00"), ("Media według liczników", "mies.", "1", "386.40")],
        {"prepaid": "1500.00", "deduction": "300.00"},
    ),
    Example(COURIER, "SJ/9120/{}", -5, 14, [("Usługi kurierskie", "szt.", "38", "13.50")], {"gross_error": "100"}),
    Example(EXPO, "ME/41/{}", -4, 21, [("Wynajem stoiska targowego", "szt.", "1", "1250.00")], {"currency": "EUR"}),
    Example(
        FUEL, "FV/1182/{}", -2, 12,
        [("Olej napędowy", "l", "54.20", "5.31"), ("Paliwo Pb95", "l", "38.70", "5.08")], {},
    ),
    Example(
        FURNITURE, "ZK/205/{}", -1, 28,
        [("Biurko regulowane", "szt.", "3", "1290.00"), ("Fotel obrotowy", "szt.", "3", "749.00")], {},
    ),
]  # fmt: skip


def ksef_number(nip: str, day: date, index: int) -> str:
    """Numer w formacie KSeF, z sumą kontrolną CRC-8."""
    number, crc = f"{nip}-{day:%Y%m%d}-{index:012X}", 0
    for byte in number.encode():
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ 0x07) & 0xFF if crc & 0x80 else crc << 1
    return f"{number}-{crc:02X}"


class _Source:
    """Podaje XML tak jak klient KSeF."""

    def __init__(self, xml: bytes):
        self.xml = xml

    def invoice_xml(self, _: str) -> bytes:
        return self.xml


def load(connection: psycopg.Connection, today: date) -> int:
    connection.execute("SELECT pg_advisory_xact_lock(7305002)")
    if connection.execute("SELECT 1 FROM ksef_sync UNION ALL SELECT 1 FROM invoices LIMIT 1").fetchone():
        raise SystemExit("Baza nie jest pusta, przykładowe dane wczytuje się tylko do pustej.")
    for index, example in enumerate(EXAMPLES, start=1):
        issued, due = today + timedelta(days=example.issued), today + timedelta(days=example.due)
        separator = "-" if "-{}" in example.number else "/"
        number = example.number.format(f"{issued:%m{separator}%Y}")
        xml = invoice_xml(example.seller, BUYER, number, example.items, issued, due, **example.options)
        net = sum((Decimal(q) * Decimal(p)).quantize(CENT) for _, _, q, p in example.items)
        vat = (net * VAT).quantize(CENT)
        key = ksef_number(example.seller.nip, issued, index)
        save_invoice(
            connection,
            _Source(xml),
            {
                "ksefNumber": key,
                "permanentStorageDate": datetime.combine(issued, time(10, index), UTC).isoformat(),
                "formCode": {"systemCode": "FA (3)"},
                "invoiceHash": base64.b64encode(hashlib.sha256(xml).digest()).decode(),
                "invoiceType": "Vat",
                "invoiceNumber": number,
                "issueDate": issued.isoformat(),
                "seller": {"nip": example.seller.nip, "name": example.seller.name},
                "buyer": {"identifier": {"type": "Nip", "value": BUYER.nip}, "name": BUYER.name},
                "currency": example.options.get("currency", "PLN"),
                "netAmount": net,
                "vatAmount": vat,
                "grossAmount": net + vat + Decimal(example.options.get("gross_error", "0")),
            },
        )
        invoice = connection.execute("SELECT id, amount_due FROM invoices WHERE ksef_number = %s", (key,)).fetchone()
        if example.approved:
            connection.execute("UPDATE invoices SET status = 'approved' WHERE id = %s", (invoice["id"],))
        if example.paid_percent:
            paid = (invoice["amount_due"] * example.paid_percent / 100).quantize(CENT)
            set_paid_amount(connection, invoice["id"], paid, min(today, issued + timedelta(days=7)))
    connection.execute(
        "INSERT INTO ksef_sync (nip, sample, synced_to, finished_at) VALUES (%s, true, now(), now())", (BUYER.nip,)
    )
    return len(EXAMPLES)


def clear(connection: psycopg.Connection) -> None:
    """Usuwa dane tylko z bazy oznaczonej jako przykładowa."""
    if not connection.execute("SELECT 1 FROM ksef_sync WHERE sample").fetchone():
        raise SystemExit("W tej bazie nie ma przykładowych danych, nic nie usunięto.")
    connection.execute("TRUNCATE invoices, invoice_items, payments, ksef_sync")


def main() -> None:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    with psycopg.connect(row_factory=dict_row) as connection:
        if command == "load":
            print(f"Wczytano przykładowe faktury: {load(connection, date.today())}")
        elif command == "clear":
            clear(connection)
            print("Usunięto przykładowe dane.")
        else:
            raise SystemExit("Użycie: python -m app.examples load | clear")


if __name__ == "__main__":
    main()
