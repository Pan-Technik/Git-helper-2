#!/bin/sh
# git pomocy - mówi, w jakim stanie jest repo i co zrobić dalej.

if [ -t 1 ]; then
    B="$(printf '\033[1m')"; Y="$(printf '\033[33m')"; G="$(printf '\033[32m')"
    R="$(printf '\033[31m')"; C="$(printf '\033[36m')"; N="$(printf '\033[0m')"
else
    B=""; Y=""; G=""; R=""; C=""; N=""
fi

h()   { printf '\n%s%s%s\n' "$B" "$1" "$N"; }
cmd() { printf '  %s%-34s%s %s\n' "$C" "$1" "$N" "$2"; }
ok()  { printf '%s%s%s\n' "$G" "$1" "$N"; }
warn(){ printf '%s%s%s\n' "$Y" "$1" "$N"; }
bad() { printf '%s%s%s\n' "$R" "$1" "$N"; }

if ! GITDIR="$(git rev-parse --git-dir 2>/dev/null)"; then
    bad "Nie jesteś w repozytorium gita."
    h "Co możesz zrobić:"
    cmd "git clone <url>"           "pobierz repo do folderu o nazwie repo"
    cmd "git clone <url> <folder>"  "pobierz repo do wybranego folderu"
    cmd "git init"                  "zrób nowe repo w tym folderze"
    exit 0
fi

BRANCH="$(git symbolic-ref --short -q HEAD)"
CONFLICTS="$(git diff --name-only --diff-filter=U 2>/dev/null)"
STATUS="$(git status --porcelain 2>/dev/null)"
STAGED="$(printf '%s\n' "$STATUS" | grep -c '^[MADRC]')"
UNSTAGED="$(printf '%s\n' "$STATUS" | grep -c '^.[MD]')"
UNTRACKED="$(printf '%s\n' "$STATUS" | grep -c '^??')"

printf '%sGałąź:%s %s\n' "$B" "$N" "${BRANCH:-(brak - detached HEAD)}"

# 1. Operacje w toku - najważniejsze, bo blokują resztę
if [ -d "$GITDIR/rebase-merge" ] || [ -d "$GITDIR/rebase-apply" ]; then
    warn "Trwa REBASE."
    if [ -n "$CONFLICTS" ]; then
        bad "Pliki z konfliktem:"; printf '%s\n' "$CONFLICTS" | sed 's/^/    /'
        h "Co dalej:"
        cmd "1. popraw pliki (szukaj <<<<<<<)" ""
        cmd "git add <plik>"            "oznacz konflikt jako rozwiązany"
        cmd "git rcont"                 "idź do następnego commita"
        cmd "git ours <plik>"           "UWAGA: przy rebase = wersja z main"
        cmd "git theirs <plik>"         "UWAGA: przy rebase = twoja wersja"
    else
        h "Co dalej:"
        cmd "git rcont"                 "kontynuuj rebase"
    fi
    cmd "git rabort"                    "przerwij i wróć do stanu sprzed rebase"
    exit 0
fi

if [ -f "$GITDIR/MERGE_HEAD" ]; then
    warn "Trwa MERGE."
    if [ -n "$CONFLICTS" ]; then
        bad "Pliki z konfliktem:"; printf '%s\n' "$CONFLICTS" | sed 's/^/    /'
        h "Co dalej:"
        cmd "1. popraw pliki (szukaj <<<<<<<)" ""
        cmd "git ours <plik>"           "weź całą swoją wersję pliku"
        cmd "git theirs <plik>"         "weź całą wersję z drugiej gałęzi"
        cmd "git add <plik>"            "oznacz konflikt jako rozwiązany"
        cmd "git commit"                "zakończ merge"
    else
        h "Co dalej:"
        cmd "git commit"                "zakończ merge"
    fi
    cmd "git mabort"                    "przerwij i wróć do stanu sprzed merge"
    exit 0
fi

if [ -f "$GITDIR/CHERRY_PICK_HEAD" ]; then
    warn "Trwa CHERRY-PICK."
    h "Co dalej:"
    cmd "git add <plik>"                "po poprawieniu konfliktów"
    cmd "git cherry-pick --continue"    "kontynuuj"
    cmd "git cherry-pick --abort"       "przerwij"
    exit 0
fi

if [ -z "$BRANCH" ]; then
    warn "Jesteś na detached HEAD - nowe commity nie będą na żadnej gałęzi."
    h "Co dalej:"
    cmd "git sw main"                   "wróć na main (albo inną gałąź)"
    cmd "git nb <nazwa>"                "zrób gałąź z tego miejsca, jeśli chcesz tu pracować"
    exit 0
fi

# 2. Zmiany lokalne
h "Zmiany lokalne:"
if [ -z "$STATUS" ]; then
    ok "  Czysto, nic do commitowania."
else
    [ "$STAGED" -gt 0 ]    && printf '  %s w stage (gotowe do commita)\n' "$STAGED"
    [ "$UNSTAGED" -gt 0 ]  && printf '  %s zmienionych, nie dodanych\n' "$UNSTAGED"
    [ "$UNTRACKED" -gt 0 ] && printf '  %s nowych plików, git ich nie śledzi\n' "$UNTRACKED"
fi

# 3. Stan względem remote (z ostatniego fetch)
h "Względem remote (stan z ostatniego fetch):"
if UP="$(git rev-parse --abbrev-ref '@{u}' 2>/dev/null)"; then
    set -- $(git rev-list --left-right --count "$UP...HEAD")
    BEHIND=$1; AHEAD=$2
    if [ "$AHEAD" -eq 0 ] && [ "$BEHIND" -eq 0 ]; then ok "  Zgodnie z $UP."
    elif [ "$BEHIND" -eq 0 ]; then warn "  $AHEAD commit(ów) do wypchnięcia."
    elif [ "$AHEAD" -eq 0 ]; then warn "  $BEHIND commit(ów) do pobrania."
    else bad "  Rozjechane: $AHEAD twoich, $BEHIND na remote."
    fi
else
    warn "  Gałąź nie ma upstreamu (nigdy nie była wypchnięta)."
    AHEAD=0; BEHIND=0; NOUP=1
fi

# 4. Podpowiedzi
h "Co dalej:"
[ "$UNSTAGED" -gt 0 ] || [ "$UNTRACKED" -gt 0 ] && cmd "git add <plik> / git add -A" "dodaj zmiany do commita"
[ "$UNSTAGED" -gt 0 ] && cmd "git discard <plik>" "wyrzuć zmiany w pliku (nieodwracalne!)"
[ "$STAGED" -gt 0 ]   && cmd "git commit -m \"opis\"" "zrób commit"
[ "$STAGED" -gt 0 ]   && cmd "git unstage <plik>" "wyjmij plik ze stage"
[ "$BEHIND" -gt 0 ] && [ "$AHEAD" -eq 0 ] && cmd "git up" "pobierz zmiany (rebase, bez merge commita)"
[ "$AHEAD" -gt 0 ] && [ "$BEHIND" -eq 0 ] && cmd "git push" "wypchnij swoje commity"
if [ "$AHEAD" -gt 0 ] && [ "$BEHIND" -gt 0 ]; then
    cmd "git up, potem git push" "jeśli ktoś wrzucił coś na remote"
    cmd "git pushf" "jeśli sam zrobiłeś rebase tej gałęzi (nie na main!)"
fi
[ -n "$NOUP" ]        && cmd "git push -u origin $BRANCH" "pierwszy push tej gałęzi"
[ -z "$STATUS" ] && [ "$AHEAD" -eq 0 ] && [ "$BEHIND" -eq 0 ] && [ -z "$NOUP" ] && cmd "git fetch" "sprawdź, czy na remote jest coś nowego"

STASHES="$(git stash list 2>/dev/null | wc -l | tr -d ' ')"
if [ "$STASHES" -gt 0 ]; then
    h "Schowek:"
    warn "  Masz $STASHES stash(y) - może zapomniana robota?"
    cmd "git stashes" "lista"
    cmd "git peek stash@{0}" "podgląd najnowszego"
    cmd "git pop" "wyciągnij najnowszy"
fi

h "Zawsze pod ręką:"
cmd "git lg"     "graf gałęzi - zobacz, co się dzieje"
cmd "git ds"     "co pójdzie do commita"
cmd "git save \"opis\"" "schowaj zmiany na później"
cmd "git undo"   "cofnij ostatni commit, zmiany zostają"
cmd "git amend"  "dopisz zmiany do ostatniego commita"
cmd "git wip"    "szybki commit roboczy, wszystko jak leci"
cmd "git reflog" "historia HEAD - ratunek, gdy coś 'zginęło'"
cmd "git aliases" "wszystkie aliasy"
