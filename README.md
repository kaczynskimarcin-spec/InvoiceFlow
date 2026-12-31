# InvoiceFlow

System automatyzujący obieg faktur zakupowych w firmie: pobiera je z KSeF, zapisuje w bazie i przygotowuje do weryfikacji.

## Uruchomienie

Wymagany jest Docker z Compose.

```bash
cp .env.example .env    # ustaw POSTGRES_PASSWORD, KSEF_NIP i KSEF_TOKEN
docker compose up -d --build
```

Panel: http://localhost:8010. Nowe faktury z KSeF pojawiają się w nim same, a każdą można przejrzeć, zatwierdzić albo oznaczyć do sprawdzenia.
Zakładka „Płatności” pokazuje, komu, ile i do kiedy trzeba zapłacić, i daje dane do przelewu gotowe do skopiowania.
Fakturę można płacić w częściach: wpłatę ustawia się suwakiem albo wpisuje dokładnie, a terminarz liczy to, co zostało.
Zapłaty częściowe i odliczenia wykazane na fakturze są uwzględniane automatycznie.

Faktury dostają automatycznie kategorię (paliwo, sprzęt, usługi, materiały, inne) na podstawie nazw pozycji.
Po ręcznej zmianie następne faktury tego sprzedawcy trafiają do wybranej kategorii. Reguły są w `api/app/categories.py`.

| Adres | Działanie |
| --- | --- |
| `POST /sync` | pobiera nowe faktury zakupowe z KSeF |
| `GET /invoices` | lista faktur |
| `GET /invoices/{id}` | faktura z pozycjami |
| `GET /invoices/{id}/xml` | oryginalny XML z KSeF |
| `PUT /invoices/{id}/status` | zmiana statusu: `approved` albo `needs_review` |
| `PUT /invoices/{id}/category` | zmiana kategorii |
| `POST /invoices/{id}/payments` | dodanie wpłaty: `amount` i `paid_on` |
| `DELETE /invoices/{id}/payments/{payment_id}` | usunięcie wpłaty |
| `GET /status` | firma, środowisko i ostatnia synchronizacja |

Dokumentacja API: http://localhost:8010/docs. Usługa i baza są dostępne tylko z tego komputera.

## Połączenie z KSeF

Token generuje się w aplikacji KSeF. Wystarczy uprawnienie do przeglądania faktur.
`KSEF_ENV` wybiera środowisko: `test`, `demo` albo `prod`. Jedna baza obsługuje jedną firmę i jedno środowisko.

Synchronizacja jest przyrostowa i wznawia się po przerwaniu lub wyczerpaniu limitu zapytań.
Nowa faktura pojawia się po kilku minutach, bo pobierany jest tylko zakres, który KSeF oznaczył jako kompletny.
KSeF nie wysyła powiadomień, więc usługa sama sprawdza go co 15 minut (to najkrótszy odstęp zalecany przez ministerstwo).
Przycisk „Sprawdź teraz” robi to od razu.

### Walidacja

Każda pobrana faktura jest sprawdzana, a ta z uwagami trafia do statusu „Do sprawdzenia”:

- netto i VAT nie sumują się do brutto albo pozycje nie zgadzają się z sumą (tylko zwykłe faktury VAT, bo zaliczki, rozliczenia i korekty sumują się inaczej),
- termin płatności wypada przed datą wystawienia,
- NIP sprzedawcy ma błędną sumę kontrolną,
- możliwy duplikat: ten sam numer w innym zapisie albo ta sama data, kwota i pozycje. Identyczne numery odrzuca już sam KSeF.

### Bez własnej firmy

Skrypt zakłada w publicznym środowisku testowym KSeF fikcyjną firmę, wystawia jej dziesięć faktur (dwie z celowymi błędami) i wypisuje wartości do `.env`:

```bash
docker compose run --rm --build test python tests/ksef_sandbox.py
```

Do środowiska testowego nie wolno wysyłać prawdziwych danych.

## Testy

```bash
docker compose run --rm --build test
```

## Migracje

Pliki SQL z `db/migrations` nakładają się po kolei przy `docker compose up`, każdy tylko raz.
Zmiana schematu to nowy plik z kolejnym numerem. Nałożonych plików nie edytujemy.

## Etapy

- [x] 1. Fundament: struktura projektu, Docker, PostgreSQL
- [x] 2. Integracja: pobieranie faktur zakupowych z KSeF
- [x] 3. Przetwarzanie: odczyt danych z XML faktury
- [x] 4. Walidacja: poprawność danych i duplikaty
- [ ] 5. Automatyzacja: cykliczny workflow w n8n
- [x] 6. UX/UI: panel zarządzania fakturami
- [ ] 7. Raportowanie: statystyki, wydatki, terminy płatności
- [ ] 8. Testy całego procesu na przykładowych fakturach
- [ ] 9. Publikacja: README i demonstracja
