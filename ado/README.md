# Panel sprintu

Panel w przeglądarce do codziennej pracy w Azure DevOps, bez lagów strony Azure. Działa tylko na twoim komputerze.

- **Mój sprint:** story z bieżącego sprintu i ich taski. W wierszu story zmieniasz SP, kolumnę tablicy i stan (kolumna sama ustawia stan, tak jak w Azure). W wierszu taska: checkbox zamknięcia, stan i zrobione godziny (+0,5 / +1). Task dodajesz w jednej linii, story edytujesz po kliknięciu tytułu. Przy każdej story postęp: zrobione godziny tasków względem SP.
- **Klonowanie:** "Sklonuj" przy story - kopia z niezamkniętymi taskami w następnym sprincie, oryginał bez zmian.
- **Copilot:** zakładka z instrukcją dla Copilota i miejscem na jego odpowiedź (patrz niżej).
- **Capacity:** obciążenie zespołu i przycisk "Wygeneruj raport capacity" (raport HTML dla menadżera).
- Zmiany widać od razu, zapisują się w tle. Kropka przy wierszu: szara = czeka, niebieska = zapisuję, czerwona = błąd (na górze strony jest "Ponów").

## Start

Wymagania: Azure CLI z rozszerzeniem azure-devops i zalogowane `az login --allow-no-subscriptions`, plik `.env` (patrz niżej). Osobny Python nie jest potrzebny - panel działa na Pythonie wbudowanym w Azure CLI.

1. Dwuklik w `panel.cmd`. Otworzy się okno terminala i przeglądarka z panelem.
2. Zamknięcie: Ctrl+C w oknie terminala. Panel dokończy zapisy (do 30 s) i wypisze, jeśli coś się nie zapisało.

Jeśli pliki `.cmd` są blokowane: zrób skrót Windows (`.lnk`) do `C:\Program Files\Microsoft SDKs\Azure\CLI2\python.exe` z argumentem `panel.py` i folderem startowym ustawionym na ten folder. Ścieżkę do `python.exe` sprawdzisz przez `where.exe az` (jest piętro wyżej niż `wbin\az.cmd`).

Opcje: `--no-browser`, `--port 8080`, `--verbose` (pokazuje każde wywołanie az).

Klawiatura: Enter zapisuje pole godzin, Escape cofa zmianę w polu i zamyka panel boczny, R odświeża dane z Azure.

# sprint_stories.py

Story z bieżącego sprintu zespołu w Azure DevOps plus suma godzin z tasków pod nimi (Original Estimate, Remaining, Completed).

- Tylko Python 3 i biblioteka standardowa, bez `pip install`.
- Wszystko idzie przez `az boards` i `az devops invoke`, czyli przez zwykłe `az login`. Bez PAT.
- Tylko czyta dane, niczego nie zmienia.

## Jednorazowa konfiguracja

```powershell
az login --allow-no-subscriptions
az extension add --name azure-devops
copy .env.example .env
```

Uzupełnij `.env` (organizacja, projekt, zespół). Skrypty szukają `.env` w bieżącym folderze i obok siebie. Zmienne systemowe i parametry `--org`, `--project`, `--team` mają pierwszeństwo.

`.env` jest w `.gitignore`, więc nazwy firmowe nie trafią do repo.

Nazwę zespołu znajdziesz w Azure DevOps: Boards > Sprints, lista w lewym górnym rogu (albo w adresie strony, `%20` to spacja).

Jeśli nie ma sesji `az`, skrypt zapyta, czy zalogować (`az login` w tym samym terminalu).

## Użycie

```powershell
python sprint_stories.py                  # cały zespół, bieżący sprint
python sprint_stories.py --mine           # tylko twoje story
python sprint_stories.py --tasks          # z rozpiską tasków
python sprint_stories.py --csv sprint.csv # do Excela (średniki, przecinek dziesiętny)
python sprint_stories.py --team "Nazwa"   # gdy jesteś w kilku zespołach
python sprint_stories.py --verbose        # pokaż wywoływane komendy az
```

# Copilot

Copilot nie ma dostępu do Azure DevOps, więc działa przez kopiuj-wklej:

1. **Kopiuj dla Copilota** (zakładka Copilot w panelu albo `ado.cmd kontekst`) - do schowka trafia instrukcja (`copilot_instrukcja.md`) i lista twoich story z ID, kolumnami, stanami i SP. Wklej to w czat Copilota.
2. Napisz Copilotowi, co zrobić, np. "załóż story na migrację X z trzema taskami, #1234 przesuń do Code Review i daj 5 SP".
3. Copilot odpowie blokiem w prostym formacie. Skopiuj go i wklej w panelu (**Pokaż podgląd**, potem **Wykonaj**) albo odpal `ado.cmd apply` (czyta schowek, pokazuje podgląd i pyta [t/N]).

Format:

```
Story: Tytuł [sp: 3] [kolumna: Doing] [tagi: GCP, Backend] [parent: 123456]
  Opis: tekst
  AC: kryterium
  - Task: tytuł taska
Task do #1234: tytuł taska w istniejącej story
Zmień #1234: [sp: 5] [kolumna: Code Review] [stan: Active] [tytuł: ...] [tagi: ...] [zrobione: 3]
Sklonuj #1234
```

Nowa story musi mieć `[parent: ...]` i `[tagi: ...]` - inaczej podgląd zwróci błąd. Copilot ma o nie dopytać; jeśli celowo bez nich, wpisuje `[parent: brak]` / `[tagi: brak]`.

`ado.cmd apply plik.txt` czyta blok z pliku zamiast ze schowka, `--dry-run` tylko pokazuje podgląd.

# capacity.py

Capacity zespołu w bieżącym sprincie: ile godzin ma każda osoba, a ile Story Points ma zaplanowane. Wynik jako tabela w terminalu i raport HTML do wysłania.

- **Capacity** = godziny dziennie z ustawień Capacity sprintu x dni robocze, bez urlopów osoby i dni wolnych zespołu.
- **Zaplanowane** = suma Story Points story przypisanych do osoby w sprincie. Taski nie są liczone.
- **Obciążenie** = SP x `ADO_SP_HOURS` / capacity. `ADO_SP_HOURS` to ile godzin to 1 SP (domyślnie 1).
- Pokazuje przeciążonych, osoby ze story bez ustawionego capacity, nieprzypisane story i story bez SP.

```powershell
python capacity.py                     # terminal + capacity-<sprint>.html
python capacity.py --no-html           # tylko terminal
python capacity.py --html raport.html  # własna nazwa pliku
python capacity.py --sp-hours 6        # jednorazowo inny przelicznik niż w .env
```

Wymaga `ADO_TEAM` w `.env` (albo `--team`). Wygenerowane raporty są w `.gitignore`, bo zawierają dane z firmy.
