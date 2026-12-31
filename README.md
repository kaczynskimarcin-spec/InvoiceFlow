# InvoiceFlow

Panel do faktur zakupowych: sam pobiera je z KSeF, sprawdza, przypisuje kategorie i pilnuje terminów płatności.

![Lista faktur](docs/screenshots/lista.png)

- **KSeF** - nowe faktury pojawiają się w panelu same, bez przepisywania.
- **Walidacja** - błędne sumy, terminy, NIP-y i możliwe duplikaty trafiają do sprawdzenia.
- **Kategorie** - paliwo, sprzęt, usługi i materiały rozpoznawane po nazwach pozycji.
- **Płatności** - zielono-czerwony status pokazuje, ile zapłacono. Kliknięcie otwiera suwak, dokładną kwotę i datę.
- **Przelewy** - odbiorca, rachunek, kwota i tytuł gotowe do skopiowania.

| Płatność częściowa | Terminarz |
| --- | --- |
| ![Suwak płatności](docs/screenshots/platnosc.png) | ![Terminarz płatności](docs/screenshots/terminarz.png) |

![Podgląd faktury](docs/screenshots/faktura.png)

<p>
  <img src="docs/screenshots/telefon-lista.png" width="240" alt="Lista faktur na telefonie">
  <img src="docs/screenshots/telefon-kategorie.png" width="240" alt="Wybór kategorii na telefonie">
  <img src="docs/screenshots/telefon-platnosc.png" width="240" alt="Suwak płatności na telefonie">
</p>

## Uruchomienie

Wymagany jest Docker z Compose.

```bash
cp .env.example .env    # ustaw POSTGRES_PASSWORD
docker compose up -d --build
```

Panel: http://localhost:8010. Dalej są dwie drogi: przykładowe dane albo własna firma w KSeF.

## Przykładowe dane

```bash
docker compose run --rm api python -m app.examples load     # wczytuje do pustej bazy
docker compose run --rm api python -m app.examples clear    # usuwa razem ze zmianami w panelu
```

Wszystkie firmy, numery NIP, rachunki i kwoty są zmyślone. Faktury powstają jako XML FA(3) i przechodzą tę samą drogę co pobrane z KSeF.
Terminy liczą się od dnia wczytania. Kupującym jest **Mglisty Młyn Studio Sp. z o.o.** z Poznania.

| Sprzedawca | NIP | Faktura | Brutto | Kategoria | Co pokazuje |
| --- | --- | --- | ---: | --- | --- |
| Bajtowy Zaułek Sp. z o.o. | 9990000209 | BZ/311/11/2026 | 2 826,54 PLN | Sprzęt | opłacona |
| Rudy Lis Paliwa Sp. z o.o. | 9990000103 | FV/1046/11/2026 | 420,00 PLN | Paliwo | opłacona |
| Papierowy Żuraw s.c. | 9990000304 | PZ/87/12/2026 | 991,38 PLN | Materiały | po terminie |
| Papierowy Żuraw s.c. | 9990000304 | PZ 087-12-2026 | 991,38 PLN | Materiały | możliwy duplikat |
| Chmurna Serwerownia S.A. | 9990000416 | CS/2204/12/2026 | 723,24 PLN | Usługi | opłacona przy wystawieniu |
| Drukarnia Nocna Zmiana | 9990000907 | 12/2026/58 | 1 697,40 PLN | Materiały | zatwierdzona, do zapłaty |
| Saldo i Ma Biuro Rachunkowe | 9990000600 | SM/12/2026 | 1 094,70 PLN | Usługi | zatwierdzona, do zapłaty |
| Bajtowy Zaułek Sp. z o.o. | 9990000209 | BZ/348/12/2026 | 21 293,76 PLN | Sprzęt | opłacona w 40%, podzielona płatność |
| Palarnia Czwarta Rano | 9990001108 | K/77/12/2026 | 583,02 PLN | Inne | nowa |
| Kamienica Pod Zegarem Sp. z o.o. | 9990000505 | NAJEM/12/2026 | 5 641,27 PLN | Usługi | zaliczka i odliczenie na fakturze |
| Szybki Jeż Kurier Sp. z o.o. | 9990000706 | SJ/9120/12/2026 | 730,99 PLN | Usługi | celowo błędna suma |
| Meduza Expo Sp. z o.o. | 9990000801 | ME/41/12/2026 | 1 537,50 EUR | Usługi | w euro |
| Rudy Lis Paliwa Sp. z o.o. | 9990000103 | FV/1182/12/2026 | 595,81 PLN | Paliwo | nowa |
| Złota Klamka Meble Sp. z o.o. | 9990001002 | ZK/205/12/2026 | 7 523,91 PLN | Sprzęt | nowa |

Numery zawierają miesiąc i rok wystawienia, tu z końca grudnia 2026.

## Połączenie z KSeF

W `.env` uzupełnij `KSEF_NIP` i `KSEF_TOKEN`, a potem uruchom ponownie `docker compose up -d`.
Token generuje się w aplikacji KSeF. Wystarczy uprawnienie do przeglądania faktur.
Jedna baza obsługuje jedną firmę. Przykładowe dane trzeba przedtem usunąć.

Synchronizacja jest przyrostowa i wznawia się po przerwaniu lub wyczerpaniu limitu zapytań.
Nowa faktura pojawia się po kilku minutach, bo pobierany jest tylko zakres, który KSeF oznaczył jako kompletny.
KSeF nie wysyła powiadomień, więc usługa sama sprawdza go co 15 minut (to najkrótszy odstęp zalecany przez ministerstwo).
Przycisk „Sprawdź teraz” robi to od razu.

## Walidacja

Każda pobrana faktura jest sprawdzana, a ta z uwagami trafia do statusu „Do sprawdzenia”:

- netto i VAT nie sumują się do brutto albo pozycje nie zgadzają się z sumą (tylko zwykłe faktury VAT, bo zaliczki, rozliczenia i korekty sumują się inaczej),
- termin płatności wypada przed datą wystawienia,
- NIP sprzedawcy ma błędną sumę kontrolną,
- możliwy duplikat: ten sam numer w innym zapisie albo ta sama data, kwota i pozycje. Identyczne numery odrzuca już sam KSeF.

## Kategorie i płatności

Po ręcznej zmianie kategorii następne faktury tego sprzedawcy trafiają do wybranej. Reguły są w `api/app/categories.py`.

Zwiększenie zapłaconej kwoty dopisuje wpłatę do historii, a zmniejszenie cofa ostatnio dodane.
Zapłaty częściowe i odliczenia wykazane na fakturze są uwzględniane automatycznie.

## API

| Adres | Działanie |
| --- | --- |
| `POST /sync` | pobiera nowe faktury zakupowe z KSeF |
| `GET /invoices` | lista faktur |
| `GET /invoices/{id}` | faktura z pozycjami i wpłatami |
| `GET /invoices/{id}/xml` | oryginalny XML |
| `PUT /invoices/{id}/status` | zmiana statusu: `approved` albo `needs_review` |
| `PUT /invoices/{id}/category` | zmiana kategorii |
| `PUT /invoices/{id}/paid-amount` | łączna zapłacona kwota: `amount` i `paid_on` |
| `DELETE /invoices/{id}/payments/{payment_id}` | usunięcie wpłaty |
| `GET /status` | firma i ostatnia synchronizacja |

Dokumentacja: http://localhost:8010/docs. Usługa i baza są dostępne tylko z tego komputera, bo panel nie ma logowania.

## Testy

```bash
docker compose run --rm --build test
```

## Migracje

Pliki SQL z `db/migrations` nakładają się po kolei przy `docker compose up`, każdy tylko raz.
Zmiana schematu to nowy plik z kolejnym numerem. Nałożonych plików nie edytujemy.

## Plany

- powiadomienia przez n8n
- raporty wydatków
