import pytest
from app.categories import categorize, item_category


@pytest.mark.parametrize(
    ("description", "category"),
    [
        ("Paliwo Pb95", "fuel"), ("Olej napędowy ON", "fuel"), ("Benzyna bezołowiowa", "fuel"), ("PB 98", "fuel"),
        ("Laptop 15 cali", "equipment"), ("Monitor LED", "equipment"), ("Dysk SSD 1TB", "equipment"),
        ("Projektor biurowy", "equipment"), ("KRZESŁO OBROTOWE", "equipment"),
        ("Serwis drukarek", "services"), ("Naprawa laptopa", "services"), ("Hosting i domena", "services"),
        ("Usługi doradcze", "services"), ("USLUGI TRANSPORTOWE", "services"), ("Projekt graficzny", "services"),
        ("Abonament telefoniczny", "services"), ("Stały nadzór - obsługa", "services"),
        ("Toner do drukarki", "materials"), ("Papier ksero A4", "materials"), ("Śruby stalowe M8", "materials"),
        ("Kabel do monitora", "materials"), ("Środki czystości", "materials"),
        ("Konsola", None), ("Dyskusja panelowa", None), ("Kawa ziarnista", None), (None, None),
    ],
)  # fmt: skip
def test_item_category(description, category):
    assert item_category(description) == category


def test_most_valuable_category_wins():
    items = [("Dostawa: laptop", 4000), ("Papier A4", 50), ("Kawa", 9000)]
    assert categorize([{"description": name, "amount": amount} for name, amount in items]) == "equipment"
    assert categorize([{"description": "Kawa", "amount": 10}]) == categorize([]) == "other"
