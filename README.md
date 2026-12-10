# git-helper-2

Aliasy gita plus komenda `git pomocy`. Komenda sprawdza stan repo (merge, rebase, konflikty, zmiany lokalne, stan względem remote) i podpowiada, co zrobić dalej.

## Instalacja (Windows, bez uprawnień admina)

Potrzebujesz tylko Git for Windows. Skrypt odpala jego wbudowany `sh`, więc działa z PowerShella, cmd i Git Basha.

```bash
git clone https://github.com/Pan-Technik/git-helper-2.git "$HOME/.git-pomocy"
git config --global include.path "~/.git-pomocy/aliases.gitconfig"
```

`$HOME` to `C:\Users\<twój-login>`. Działa w PowerShellu i Git Bashu, w cmd zamiast tego wpisz `%USERPROFILE%`.

Firmowe komputery czasem przekierowują HOME na dysk sieciowy. Sprawdzisz to przez `git config --global --list --show-origin`. Jeśli chcesz trzymać repo gdzie indziej (np. w `projects`), podaj pełną ścieżkę w `include.path` i w aliasie `pomocy`, z ukośnikami `/`.

Twój `.gitconfig` dostaje tylko jedną linijkę `include`. Aktualizacja to `git -C ~/.git-pomocy pull`.

## Instalacja ręczna (gdy w pracy nie da się sklonować)

1. Skopiuj `git-pomocy.sh` do `C:\Users\<ty>\.git-pomocy\git-pomocy.sh`.
2. Otwórz `git config --global --edit` i wklej zawartość `aliases.gitconfig`.

Jeśli nie możesz trzymać pliku w tym miejscu, zmień ścieżkę w aliasie `pomocy`.

## Uwaga: konfiguracja w pracy

Jeśli firmowy `.gitconfig` ustawia `pull.rebase`, `merge.*` albo własne aliasy, sprawdź, czy nie gryzą się z tymi stąd. Przy include wygrywa to, co jest w pliku później. Gdy repo w pracy ma politykę merge w PR (Azure DevOps), ona decyduje o tym, jak zmiany trafiają do `main`. `git up` dotyczy tylko twojej lokalnej gałęzi.

## Ściągawka

| Alias | Co robi |
|---|---|
| `git pomocy` | stan repo i co dalej |
| `git st` | krótki status |
| `git lg` | graf gałęzi |
| `git last` | ostatni commit ze zmienionymi plikami |
| `git br` | gałęzie z upstreamem |
| `git ds` | co pójdzie do commita |
| `git aliases` | lista wszystkich aliasów |
| `git sw <gałąź>` | przełącz gałąź |
| `git nb <nazwa>` | nowa gałąź |
| `git back` | wróć na poprzednią gałąź |
| `git recent` | 10 ostatnio używanych gałęzi |
| `git up` | pull z rebase, bez merge commitów |
| `git pushf` | push po rebase; odmówi, jeśli na remote jest coś, czego nie widziałeś (nigdy na `main`) |
| `git save "opis"` | schowaj niedokończone zmiany (stash) |
| `git pop` | wyciągnij ostatni stash i usuń go ze schowka |
| `git stashes` | lista stashy |
| `git peek [stash@{n}]` | podgląd zawartości stasha |
| `git find <tekst>` | commity, w których tekst się pojawił albo zniknął |
| `git hist <plik>` | pełna historia zmian pliku |
| `git undo` | cofnij ostatni commit, zmiany zostają |
| `git unstage <plik>` | wyjmij ze stage |
| `git discard <plik>` | wyrzuć zmiany w pliku (nieodwracalne) |
| `git amend` | dopisz do ostatniego commita |
| `git wip` | szybki commit wszystkiego |
| `git conflicts` | pliki z konfliktem |
| `git ours` / `git theirs <plik>` | weź jedną stronę konfliktu (przy rebase odwrotnie!) |
| `git mabort` / `git rabort` | przerwij merge / rebase |
| `git rcont` | kontynuuj rebase |
| `git cl <url> [folder]` | klon do bieżącego albo wybranego folderu |
| `git gone` | usuń lokalne gałęzie skasowane na remote |

## Merge czy rebase

- Na swojej gałęzi, póki nikt jej nie pobrał: `git up` / `git rebase main`, wtedy historia jest prosta.
- Do `main`: merge albo PR.
- Nigdy nie rób rebase commitów, które ktoś już ma u siebie.
- Po rebase już wypchniętej gałęzi zwykły `push` zostanie odrzucony. Użyj `git pushf`, nigdy gołego `--force`.

## Stash w skrócie

- `git pop` wyciąga i kasuje, `git stash apply stash@{n}` wyciąga i zostawia kopię.
- Przy konflikcie podczas `pop` stash zostaje w schowku. Po rozwiązaniu konfliktu zrób `git stash drop`.
- Stash da się wyciągnąć na dowolnej gałęzi. Przydaje się, gdy zacząłeś kodzić na złej.
