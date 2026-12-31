from datetime import date, timedelta

from app.examples import Company, invoice_xml

CONSULTING = [("Usługi doradcze", "godz.", "10", "150.00"), ("Licencja na oprogramowanie", "szt.", "2.5", "200.40")]


def fa3(seller: str, buyer: str, number: str, items: list[tuple], due_in_days: int = 14, **options) -> bytes:
    today = date.today()
    return invoice_xml(
        Company(seller, "Żółta Łódź", "ul. Morska 5/2", "81-001 Gdynia"),
        Company(buyer, "Firma", "ul. Prosta 1", "00-001 Warszawa"),
        number, items, today, today + timedelta(days=due_in_days), **options,
    )  # fmt: skip
