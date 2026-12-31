"""Kategoria faktury na podstawie nazw pozycji.

Wybór użytkownika ma pierwszeństwo: następne faktury tego samego sprzedawcy
dostają ostatnio wybraną kategorię.
"""

import re
import unicodedata
from collections import defaultdict
from decimal import Decimal

import psycopg

# Kolejność ma znaczenie: „serwis drukarek” to usługa, a „toner do drukarki” to materiał.
# Wzorce bez polskich znaków, dopasowywane od początku słowa.
RULES = [
    ("fuel", r"paliw|benzyn|olej\w* naped|diesel|etylin|autogaz|lpg\b|adblue|on\b|pb ?9[58]|tankowan"),
    (
        "services",
        r"uslug|serwis|napraw|abonament|hosting|domen|licencj|oprogramowan|subskrypc|szkole|kurs|audyt|dorad|"
        r"konsult|najem|najm|wynaj|czynsz|ksiegow|transport|kurier|przesylk|montaz|instalacj|projekt(?!or)|reklam|"
        r"marketing|ubezpiecz|sprzatan|internet|telekom|rozmow|energi|obslug|robocizn",
    ),
    (
        "materials",
        r"material|papier|toner|tusz|srub|wkret|farb|klej|kabel|kabl|przewod|cement|drewn|stal(?!e)|stalow|blach|"
        r"foli|opakowan|karton|dlugopis|artykul\w* biurow|srod\w* czyst|czesc|zarowk|rekawic|uszczelk|tasm",
    ),
    (
        "equipment",
        r"laptop|komputer|notebook|monitor|drukark|telefon|smartfon|tablet|serwer|router|klawiatur|mysz|sluchawk|"
        r"dysk(?:i|ow|u)?\b|kamer|ekran|projektor|maszyn|urzadzen|sprzet|narzedz|elektronarzedz|wiertark|mebl|"
        r"biurk|krzesl|fotel",
    ),
]
PATTERNS = [(category, re.compile(rf"\b(?:{words})")) for category, words in RULES]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("ł", "l"))
    return "".join(char for char in text if not unicodedata.combining(char))


def item_category(description: str | None) -> str | None:
    text = _plain(description or "")
    return next((category for category, pattern in PATTERNS if pattern.search(text)), None)


def categorize(items: list[dict]) -> str:
    """Wygrywa kategoria o największej wartości. Nierozpoznane pozycje pomijamy, jeśli jest coś innego."""
    values: dict[str, Decimal] = defaultdict(Decimal)
    for item in items:
        if category := item_category(item["description"]):
            values[category] += abs(item["amount"] or 0)
    return max(values, key=values.get) if values else "other"


def categorize_new_invoices(connection: psycopg.Connection) -> None:
    waiting = connection.execute("SELECT id, seller_nip FROM invoices WHERE category IS NULL ORDER BY id").fetchall()
    for invoice in waiting:
        chosen = connection.execute(
            """SELECT category FROM invoices WHERE seller_nip = %s AND category_manual
               ORDER BY permanent_storage_date DESC, id DESC LIMIT 1""",
            (invoice["seller_nip"],),
        ).fetchone()
        items = connection.execute(
            "SELECT description, amount FROM invoice_items WHERE invoice_id = %s", (invoice["id"],)
        ).fetchall()
        connection.execute(
            "UPDATE invoices SET category = %s WHERE id = %s",
            (chosen["category"] if chosen else categorize(items), invoice["id"]),
        )
