"""
Tools -- definicje narzedzi dla LLM w formacie OpenAI function calling.

Pipe v0.51.0

Kazde narzedzie ma handler `handle_<nazwa>` w backend/core/handlers/.
"""

from __future__ import annotations


def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required or []},
        },
    }


_CONFIRM_FLAG = {
    "type": "boolean",
    "description": (
        "Opcjonalne. true wymusza pytanie o potwierdzenie, takze dla odczytu albo rutynowej zmiany. Zwykle zbedne: "
        "o wazne zmiany system pyta sam. Ustaw, gdy zmiana jest ryzykowna w sposob, ktorego regula nie zobaczy."
    ),
}

TOOLS: list[dict] = [
    _tool(
        "execute_command",
        "Wykonuje komende shell na serwerze w katalogu roboczym. Odczyty i rutynowe zmiany (restart, przeladowanie, "
        "edycja konfiguracji, pakiety) wykonuja sie od razu przez bezpiecznik, o wazne system pyta uzytkownika, "
        "zakazane sa odrzucane. Ogranicz output (tail -n, head, grep). Docker tez tak: docker ps -a, docker logs "
        "--tail 200 <kontener>, docker inspect, docker images (restart i stop -- przez bezpiecznik, rm -- z "
        "potwierdzeniem). Dla znanych obszarow wolisz specjalizowane narzedzia.",
        {
            "command": {"type": "string", "description": "Komenda shell do wykonania na serwerze."},
            "requires_confirmation": _CONFIRM_FLAG,
            "host": {"type": "boolean", "description": (
                "Tylko w trybie docker: true wykonuje komende na hoscie (jak root w powloce serwera, przez kontener "
                "pomocniczy, z narzedziami hosta), np. apt-get, systemctl, sed -i w /etc, ufw, docker compose build/pull/up -d "
                "w katalogu projektu. Rutyna od razu, wazne zmiany po potwierdzeniu. Odczytow tak "
                "nie rob — czytaj z katalogu hosta.")},
        },
        ["command"],
    ),
    _tool(
        "read_file",
        "Odczytuje plik na serwerze. Sciezka hosta (np. /etc/nginx/nginx.conf) albo wzgledna od katalogu "
        "roboczego. Sekrety w tresci sa ukrywane przed Toba ([ZREDAGOWANO]).",
        {"path": {"type": "string", "description": "Sciezka do pliku na serwerze."}},
        ["path"],
    ),
    _tool(
        "write_file",
        "Zapisuje caly plik na serwerze (tworzy go razem z brakujacymi katalogami albo nadpisuje). Poza warsztatem "
        "zapis idzie przez bezpiecznik (kopia, walidacja); pliki dostepu, autostartu, kodu i sekretow -- po "
        "potwierdzeniu. W katalogu warsztatu (projekty, Twoje skrypty) zapisuje od razu. Nie uzywaj dla "
        "plikow, ktore czytales z [ZREDAGOWANO] — zmien je punktowo przez execute_command (sed -i).",
        {
            "path": {"type": "string", "description": "Sciezka do pliku na serwerze."},
            "content": {"type": "string", "description": "Nowa, pelna zawartosc pliku."},
        },
        ["path", "content"],
    ),
    _tool(
        "change_directory",
        "Zmienia katalog roboczy na serwerze (np. '/srv/app'). Uzywaj, gdy uzytkownik chce pracowac w innym "
        "katalogu — kolejne komendy wykonuja sie w nim.",
        {"path": {"type": "string", "description": "Sciezka hosta albo wzgledna, np. '/home/user/projekt'."}},
        ["path"],
    ),
    _tool(
        "git_command",
        "Operacja Git w repozytorium: status, log, diff, branch, show (odczyty) albo pull, commit, push, "
        "checkout, merge (przez bezpiecznik; push, reset --hard i clean po potwierdzeniu).",
        {
            "repo_path": {"type": "string", "description": "Sciezka hosta do repozytorium, np. /srv/shop."},
            "subcommand": {"type": "string",
                           "description": "Podkomenda bez 'git', np. 'status', 'log --oneline -20', 'pull'."},
            "requires_confirmation": _CONFIRM_FLAG,
        },
        ["repo_path", "subcommand"],
    ),
    _tool(
        "system_stats",
        "Stan hosta prosto z /proc hosta: uptime, load average vs liczba rdzeni, RAM, swap, zajetosc "
        "wszystkich dyskow. stat_type=processes dodaje najciezsze procesy.",
        {
            "stat_type": {
                "type": "string",
                "enum": ["summary", "processes", "cpu", "memory", "all"],
                "description": "Zakres danych (domyslnie summary).",
            }
        },
    ),
    _tool(
        "network_info",
        "Diagnostyka sieci hosta: nasluchujace porty (z oznaczeniem publicznych), polaczenia, ping, curl, DNS.",
        {
            "check_type": {
                "type": "string",
                "enum": ["ports", "connections", "listeners", "ping", "curl", "dns"],
                "description": "ports/listeners -- porty hosta, connections -- polaczenia TCP, "
                               "ping/curl/dns -- test celu.",
            },
            "target": {"type": "string",
                       "description": "Dla ping/curl/dns, np. 'example.com', 'http://localhost:8080/health'."},
        },
        ["check_type"],
    ),
    _tool(
        "cron_manage",
        "Zadania cron hosta: list (crontaby i /etc/cron.d), check-logs, add/remove (tylko w trybie native, "
        "z potwierdzeniem). Zadania, ktore ma wykonywac agent, zakladaj jako rutyny (routine_manage).",
        {
            "operation": {"type": "string", "enum": ["list", "add", "remove", "check-logs"]},
            "schedule": {"type": "string", "description": "Dla add: harmonogram cron, np. '0 3 * * *'."},
            "command": {"type": "string",
                        "description": "Dla add: komenda; dla remove: dokladna linia crontaba do usuniecia."},
        },
        ["operation"],
    ),
    _tool(
        "diagram",
        "Rysuje diagram i wysyla go uzytkownikowi jako obraz (Telegram: zdjecie, CLI: plik PNG + podglad w "
        "terminalu). mode=infra: automatyczna mapa infrastruktury hosta (kontenery, projekty compose, reverse "
        "proxy i domeny, porty, uslugi, klaster Kubernetes, zdalne cele) — uzyj, gdy uzytkownik pyta o "
        "architekture albo 'co tu jest postawione'. mode=mermaid: Twoj wlasny diagram w skladni Mermaid "
        "(flowchart, sequenceDiagram, erDiagram, stateDiagram...) — dla przeplywow, procedur i zaleznosci.",
        {
            "mode": {"type": "string", "enum": ["infra", "mermaid"]},
            "mermaid": {"type": "string",
                        "description": "Dla mode=mermaid: kod diagramu Mermaid (bez otoczki ```). Etykiety "
                                       "ze znakami specjalnymi w cudzyslowie: A[\"nginx :443\"]."},
            "title": {"type": "string", "description": "Tytul diagramu (krotki)."},
            "include_kubernetes": {"type": "boolean",
                                   "description": "Dla mode=infra: dolacz aplikacje z klastra (kubectl)."},
        },
        ["mode"],
    ),
    _tool(
        "server_history",
        "Pamiec serwera w czasie (same odczyty, bez LLM). changes: co sie zmienilo na hoscie w podanym okresie "
        "— pakiety, kontenery i obrazy, porty, uslugi systemd, cron, konta, klucze SSH, konfiguracje (nginx, "
        "sshd, sudoers, compose), restart serwera — z przedzialem czasu kazdej zmiany. UZYJ NAJPIERW przy "
        "awarii ('przestalo dzialac', 'od wczoraj'). chart: wykres load/RAM/dyskow z historii czuwania, "
        "wysylany uzytkownikowi jako obraz. checks: waznosc certyfikatow TLS i odpowiedz domen z konfiguracji "
        "proxy, rekordy DNS, swiezosc backupow z DIRECTORY. incidents: pamiec incydentow — co sie juz zdarzalo, "
        "co ustalono i co pomoglo (uzyj, gdy uzytkownik pyta 'czy to juz bylo').",
        {
            "operation": {"type": "string", "enum": ["changes", "chart", "checks", "incidents"]},
            "since": {"type": "string",
                      "description": "Okres wstecz: '24h' (domyslnie), '3h', '7d'. Dla changes i chart."},
            "metric": {"type": "string", "enum": ["load", "memory", "disk"], "description": "Dla chart."},
        },
        ["operation"],
    ),
    _tool(
        "project",
        "Warsztat: projekty w katalogu warsztatu (sciezka w sekcji SRODOWISKO) — repozytoria, male aplikacje i Twoje "
        "skrypty. Uzyj, gdy uzytkownik prosi: 'sklonuj i uruchom', 'postaw te aplikacje', 'co robi to repo', "
        "'napisz skrypt, ktory...'. W warsztacie dzialasz sam, bez pytania: list, create, clone, inspect, exec "
        "(komenda w jednorazowym, izolowanym kontenerze bez sieci widzacym tylko katalog projektu jako /work: testy, "
        "build, Twoje skrypty; z network=true — instalacja zaleznosci — po zgodzie), logs, stop, start, pull — a pliki projektu piszesz write_file. "
        "run (usluga na stale: kontener pipe-<nazwa>, port tylko na 127.0.0.1) i remove pytaja raz. Kolejnosc: clone "
        "-> inspect (co to jest i jak to uruchomic) -> run -> logs. Gdy inspect nie wie, jak uruchomic, napisz "
        "Dockerfile w katalogu projektu i run strategy=dockerfile.",
        {
            "operation": {"type": "string",
                          "enum": ["list", "create", "clone", "inspect", "run", "exec", "logs", "stop", "start", "pull",
                                   "remove"]},
            "name": {"type": "string",
                     "description": "Nazwa projektu: male litery, cyfry, myslniki (przy clone domyslnie z adresu)."},
            "url": {"type": "string",
                    "description": "Dla clone: https://github.com/org/repo albo git@host:org/repo.git (bez tokenow)."},
            "command": {"type": "string",
                        "description": "Dla exec: komenda powloki w katalogu projektu, np. 'npm test', 'python3 raport.py'."},
            "image": {"type": "string",
                      "description": "Dla exec: obraz, np. python:3.12-slim, node:22-bookworm-slim, golang:1.23 "
                                     "(domyslnie wedlug stosu projektu)."},
            "network": {"type": "boolean",
                        "description": "Dla exec: true, gdy komenda potrzebuje internetu (npm install, pip install, "
                                       "git clone) — wtedy pyta o zgode. Domyslnie kontener jest bez sieci."},
            "strategy": {"type": "string", "enum": ["auto", "compose", "dockerfile", "node", "python", "static"],
                         "description": "Dla run: sposob uruchomienia (domyslnie auto — z inspect)."},
            "port": {"type": "integer",
                     "description": "Dla run: port, na ktorym aplikacja slucha w kontenerze (domyslnie z inspect)."},
        },
        ["operation"],
    ),
    _tool(
        "security_audit",
        "Audyt bezpieczenstwa hosta z ocena 0-100: logowanie SSH haslem/rootem, zapora, bazy danych i API Dockera "
        "wystawione publicznie, kontenery uprzywilejowane i z docker.sock, konta z uid 0 i bez hasla, "
        "automatyczne aktualizacje, fail2ban, pliki .env czytelne dla wszystkich, certyfikaty, podatnosci (CVE) "
        "w pakietach serwera, obrazach kontenerow i zaleznosciach aplikacji — kazda z opisem, czego dotyczy. Kazde "
        "znalezisko ma poprawke z dokladna komenda. Same odczyty. Uzyj, gdy uzytkownik pyta o bezpieczenstwo "
        "serwera albo o podatnosci na nim.",
        {},
    ),
    _tool(
        "security_patch",
        "Lata znane podatnosci z poprawka tak samo jak komenda /zalataj: pakiety tego serwera (apt/apk z porzadkami: "
        "stare jadra, pobrane paczki), obrazy kontenerow z compose (nowszy obraz, a gdy go nie ma — poprawki "
        "zainstalowane w obrazie; poprzedni obraz zostaje dla /cofnij), zaleznosci aplikacji (menedzer pakietow w "
        "izolowanym kontenerze podbija wersje w plikach zaleznosci, kopia w dzienniku, potem przebudowa projektu compose) "
        "i zdalne serwery (cele ssh), potem sprzata stare obrazy i cache i skanuje od nowa. Uzytkownik zatwierdza RAZ "
        "cala latke, nie kazda komende — nie sklada jej z execute_command ani write_file.",
        {
            "scope": {"type": "string", "description": (
                "'' albo 'all' — wszystko; 'images' — tylko obrazy kontenerow; 'system' — tylko pakiety tego serwera; "
                "'apps' — tylko zaleznosci aplikacji; "
                "'servers' — tylko zdalne serwery; nazwa zdalnego serwera — tylko on; 'urgent' — pilne pakiety tego "
                "serwera.")},
        },
    ),
    _tool(
        "journal",
        "Dziennik zatwierdzonych zmian: przed kazda zmiana Pipe robi kopie plikow, stanu gita i crontaba oraz "
        "zapisuje komendy odwrotne (docker start/stop, systemctl enable/disable). list: ostatnie wpisy. "
        "undo: cofniecie wpisu (domyslnie ostatniego). Uzyj, gdy uzytkownik mowi "
        "'cofnij', 'przywroc jak bylo', albo gdy zmiana okazala sie bledna.",
        {
            "operation": {"type": "string", "enum": ["list", "undo"]},
            "id": {"type": "string", "description": "Dla undo: identyfikator wpisu (np. 3f2a9c1d); pusty = ostatni."},
        },
        ["operation"],
    ),
    _tool(
        "server_md",
        "Twoja trwala pamiec o tym serwerze: plik SERVER.md, dolaczany do kazdej rozmowy. Zapisuj trwale fakty: "
        "system, uslugi, kontenery, domeny, porty, decyzje uzytkownika. NIGDY sekretow. "
        "Operacje: read; update_section (zastap albo dodaj jedna sekcje '## ...' — preferowane); write (caly plik).",
        {
            "operation": {"type": "string", "enum": ["read", "update_section", "write"]},
            "section": {"type": "string", "description": "Tytul sekcji bez '##' (dla update_section)."},
            "content": {"type": "string", "description": "Markdown: tresc sekcji albo calego pliku."},
        },
        ["operation"],
    ),
    _tool(
        "directory",
        "DIRECTORY: mapa waznych miejsc na serwerze — repozytoria, katalogi aplikacji, projekty compose, "
        "konfiguracje, dane, logi, backupy — z jednozdaniowym opisem. Jest w system prompcie. "
        "upsert dodaje/aktualizuje wpis, scan odkrywa repozytoria git i projekty compose automatycznie.",
        {
            "operation": {"type": "string", "enum": ["list", "upsert", "remove", "scan"]},
            "path": {"type": "string", "description": "Sciezka hosta, np. /srv/shop."},
            "kind": {"type": "string",
                     "enum": ["repo", "app", "compose", "config", "data", "logs", "backup", "other"]},
            "description": {"type": "string", "description": "Jedno zdanie: co to jest i do czego sluzy."},
            "remote": {"type": "string", "description": "Dla repo: adres remote (bez tokenow)."},
            "branch": {"type": "string", "description": "Dla repo: glowna galaz."},
        },
        ["operation"],
    ),
    _tool(
        "skill_manage",
        "Skille to zapisane przez Ciebie procedury wielokrotnego uzytku (np. wdrozenie aplikacji, odnowienie "
        "certyfikatu). Lista jest w system prompcie — zanim wykonasz pasujace zadanie, wczytaj skill (read). "
        "Zapisz skill (save) po wieloetapowej procedurze, ktora sie powtorzy. install: skille (i z plugin=true serwery MCP) "
        "z repozytorium git — wlasciciel/repo z GitHuba, adres https albo git@ — podglad i jedno potwierdzenie; "
        "uzytkownik moze tez wpisac /pobierz. Skill nie omija zasad bezpieczenstwa.",
        {
            "operation": {"type": "string", "enum": ["list", "read", "save", "delete", "install"]},
            "source": {"type": "string", "description": "Dla install: repozytorium (np. 'anthropics/skills' albo URL)."},
            "plugin": {"type": "boolean", "description": "Dla install: true — takze serwery MCP pluginu (.mcp.json)."},
            "name": {"type": "string", "description": "Nazwa: male litery, cyfry i myslniki, np. 'odnow-certyfikat'."},
            "description": {"type": "string", "description": "Dla save: jedno zdanie — kiedy uzyc tego skilla."},
            "content": {"type": "string", "description": "Dla save: Markdown z krokami, komendami i weryfikacja."},
        },
        ["operation"],
    ),
    _tool(
        "vibe",
        "VIBE: notatka o tym, jak rozmawiac z biezacym uzytkownikiem (ton, dlugosc, forma, poziom techniczny). "
        "Aktualizuje sie tez sama w tle. Uzyj update, gdy uzytkownik wprost powie, jak mam do niego mowic — "
        "podaj cala nowa notatke (Markdown, zaczyna sie od '# VIBE', maks. 12 punktow).",
        {
            "operation": {"type": "string", "enum": ["read", "update"]},
            "content": {"type": "string", "description": "Dla update: pelna nowa tresc notatki."},
        },
        ["operation"],
    ),
    _tool(
        "target_manage",
        "Zdalne cele: serwery SSH, kontenery Docker, klastry i pody Kubernetes, na ktorych mozesz wykonywac "
        "komendy (remote_exec) i wysylac workerow (delegate). Nic nie jest instalowane po drugiej stronie. "
        "add wymaga potwierdzenia; test sprawdza lacznosc. Cel 'local' (ten host) istnieje zawsze.",
        {
            "operation": {"type": "string", "enum": ["list", "add", "remove", "test"]},
            "name": {"type": "string", "description": "Nazwa celu: male litery, cyfry, '-', '_' (np. 'web-2')."},
            "kind": {"type": "string", "enum": ["ssh", "docker", "kubernetes"]},
            "description": {"type": "string", "description": "Co to za maszyna/klaster."},
            "host": {"type": "string", "description": "ssh: adres hosta."},
            "user": {"type": "string", "description": "ssh: uzytkownik."},
            "port": {"type": "integer", "description": "ssh: port (domyslnie 22)."},
            "identity_file": {"type": "string", "description": "ssh: sciezka klucza w kontenerze Pipe (opcjonalnie)."},
            "container": {"type": "string", "description": "docker: nazwa kontenera."},
            "context": {"type": "string", "description": "kubernetes: kontekst kubeconfig (opcjonalnie)."},
            "namespace": {"type": "string", "description": "kubernetes: namespace (opcjonalnie)."},
            "pod": {"type": "string", "description": "kubernetes: pod dla kubectl exec (puste = caly klaster)."},
            "pod_container": {"type": "string", "description": "kubernetes: kontener w podzie (opcjonalnie)."},
        },
        ["operation"],
    ),
    _tool(
        "remote_exec",
        "Wykonuje jedna komende na zdalnym celu. Klasyfikacja bezpieczenstwa jak w execute_command (dla komendy "
        "docelowej). Na celu-klastrze Kubernetes komenda zaczyna sie od kubectl albo helm.",
        {
            "target": {"type": "string", "description": "Nazwa celu (target_manage list) albo 'local'."},
            "command": {"type": "string", "description": "Komenda do wykonania na celu."},
        },
        ["target", "command"],
    ),
    _tool(
        "delegate",
        "Wysyla workerow — pod-agentow, ktorzy rownolegle badaja cele i zwracaja Ci raporty. Kazdy worker ma "
        "jeden cel i jedno zadanie, wykonuje tylko odczyty, a komendy zmieniajace stan zwraca jako propozycje. "
        "Uzyj dla kilku celow naraz albo dluzszej diagnozy (logi, przyczyna awarii). Podanie nazwy workera "
        "uzytej wczesniej w tej rozmowie kontynuuje jego watek.",
        {
            "tasks": {
                "type": "array",
                "description": "Lista zadan (maks. kilka).",
                "items": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Nazwa celu albo 'local'."},
                        "task": {"type": "string",
                                 "description": "Konkretne zadanie: co sprawdzic, czego szukac, co ma byc w raporcie."},
                        "name": {"type": "string", "description": "Opcjonalna nazwa workera."},
                    },
                    "required": ["target", "task"],
                },
            }
        },
        ["tasks"],
    ),
    _tool(
        "routine_manage",
        "Rutyny: zadania, ktore wykonujesz sam wedlug harmonogramu (cron) i raportujesz uzytkownikowi — np. "
        "'codziennie o 7 sprawdz backupy i waznosc certyfikatow'. Wykonuje je worker (tylko odczyty). "
        "add wymaga potwierdzenia; run uruchamia rutyne od razu.",
        {
            "operation": {"type": "string", "enum": ["list", "add", "remove", "enable", "disable", "run"]},
            "name": {"type": "string", "description": "Nazwa rutyny, np. 'poranny-przeglad'."},
            "schedule": {"type": "string",
                         "description": "Cron (5 pol, czas serwera), np. '0 7 * * *', albo @hourly/@daily/@weekly."},
            "task": {"type": "string", "description": "Co sprawdzic i co ma byc w raporcie."},
            "target": {"type": "string", "description": "Cel (domyslnie local)."},
            "notify": {"type": "string", "enum": ["always", "problems"],
                       "description": "Raport zawsze albo tylko przy problemie."},
        },
        ["operation"],
    ),
    _tool(
        "reminder",
        "Przypomnienia: JEDNORAZOWA wiadomosc albo zadanie o okreslonym czasie — 'napisz do mnie za 10 sekund', "
        "'przypomnij jutro o 9 o odnowieniu domeny', 'za godzine sprawdz, czy backup sie skonczyl'. To jedyny "
        "sposob, zeby odezwac sie do uzytkownika pozniej: sam nie potrafisz czekac. kind=message wysyla tresc "
        "(bez potwierdzenia); kind=task uruchamia o czasie workera (tylko odczyty) i przysyla raport. Zadania "
        "cykliczne zakladaj jako rutyny (routine_manage).",
        {
            "operation": {"type": "string", "enum": ["add", "list", "cancel"]},
            "delay": {"type": "string",
                      "description": "Dla add: za ile, np. '10s', '15m', '2h', '1d', '1h30m'. Uzywaj, gdy "
                                     "uzytkownik podaje czas wzgledny ('za 10 sekund')."},
            "at": {"type": "string",
                   "description": "Dla add zamiast delay: czas serwera 'HH:MM' (dzis albo jutro) lub "
                                  "'RRRR-MM-DD HH:MM'. Aktualny czas serwera zwraca operation=list."},
            "text": {"type": "string",
                     "description": "Dla add: tresc przypomnienia napisana tak, jak ma ja przeczytac uzytkownik; "
                                    "dla kind=task: co sprawdzic i co ma byc w raporcie."},
            "kind": {"type": "string", "enum": ["message", "task"], "description": "Domyslnie message."},
            "target": {"type": "string", "description": "Dla kind=task: cel (domyslnie local)."},
            "id": {"type": "string", "description": "Dla cancel: identyfikator przypomnienia z list."},
        },
        ["operation"],
    ),
    _tool(
        "pipe_update",
        "Aktualizacja samego Pipe (Ciebie): 'zaktualizuj sie', 'pobierz nowa wersje Pipe', 'jaka masz wersje, czy jest "
        "nowsza'. check — wersja, commit i czy na zdalnym repozytorium sa nowsze zmiany (nic nie zmienia). apply — "
        "osobny kontener pobiera zmiany (git pull --ff-only) i przebudowuje uslugi Pipe; backend "
        "restartuje sie, rozmowa zostaje przerwana, a wynik przychodzi sam jako wiadomosc. NIGDY nie aktualizuj samego "
        "Pipe recznie przez git/docker compose (takze z host: true) — przebudowa wlasnego kontenera przerwalaby ja "
        "w polowie. Inne projekty compose na hoscie obslugujesz zwyczajnie: execute_command z host: true.",
        {"operation": {"type": "string", "enum": ["check", "apply"]}},
        ["operation"],
    ),
    _tool(
        "web_search",
        "Wyszukuje w internecie (bez klucza API) i zwraca tytuly, adresy i fragmenty stron. Uzywaj SAM, gdy "
        "odpowiedz zalezy od wiedzy spoza serwera, ktorej mozesz nie miec albo ktora mogla sie zmienic: nieznany "
        "komunikat bledu, zmiany w nowej wersji, CVE, dokumentacja, aktualna wersja albo koniec wsparcia. Nie "
        "szukaj tego, co sprawdzisz na serwerze. Zapytanie wychodzi poza serwer: pisz ogolnie (tresc bledu, "
        "nazwa i wersja oprogramowania), nigdy z haslami, tokenami, domenami, adresami IP ani nazwami uzytkownikow.",
        {
            "query": {"type": "string", "description": "Krotkie zapytanie, najlepiej po angielsku, np. "
                                                       "'nginx upstream prematurely closed connection 502'."},
            "max_results": {"type": "integer", "description": "Ile wynikow (1-10, domyslnie 6)."},
        },
        ["query"],
    ),
    _tool(
        "web_fetch",
        "Czyta strone z internetu. Z pytaniem (question) strone czyta osobny model i zwraca tylko odpowiedz — "
        "tak czytaj dokumentacje, release notes i watki z bledami. Bez pytania wraca poczatek tekstu strony. "
        "Adresy z wynikow web_search i podane przez uzytkownika czytasz od razu, inne wymagaja potwierdzenia. "
        "Tylko publiczny internet — lokalne uslugi sprawdzaj przez network_info.",
        {
            "url": {"type": "string", "description": "Adres strony (http/https), najlepiej z wynikow web_search."},
            "question": {"type": "string",
                         "description": "Czego szukasz na stronie, np. 'jaka opcja wylacza X w wersji 2.4?'."},
        },
        ["url"],
    ),
    _tool(
        "software_info",
        "Wiedza o oprogramowaniu z publicznych baz (bez klucza). eol — endoflife.date: czy wersja produktu "
        "(system, baza, jezyk, serwer www) jest jeszcze wspierana, do kiedy i jaka jest najnowsza. vulns — OSV.dev: "
        "znane podatnosci (CVE) pakietu w zainstalowanej wersji, z wersja, ktora je naprawia. Wersje sprawdz najpierw "
        "na serwerze (/etc/os-release, dpkg-query, apk, pip). Dokladniejsze niz web_search dla tych pytan. Pytanie o podatnosci "
        "calego serwera (pakiety, obrazy kontenerow, aplikacje) to security_audit — vulns jest do pojedynczego pakietu.",
        {
            "operation": {"type": "string", "enum": ["eol", "vulns"]},
            "product": {"type": "string", "description": "Dla eol: nazwa z endoflife.date, np. 'ubuntu', 'debian', "
                                                         "'postgresql', 'nginx', 'nodejs', 'python', 'php'."},
            "version": {"type": "string", "description": "Wersja: dla eol cykl albo pelna wersja ('22.04', '16.4'); "
                                                         "dla vulns dokladna wersja pakietu (np. '1.22.1-9+deb12u2')."},
            "ecosystem": {"type": "string", "description": "Dla vulns: ekosystem z /etc/os-release tego systemu (np. Debian 13 -> 'Debian:13', Ubuntu 22.04 -> 'Ubuntu:22.04:LTS', 'Alpine:v3.20'), "
                                                           "'PyPI', 'npm', 'Go', 'Maven', 'crates.io', 'RubyGems'."},
            "package": {"type": "string", "description": "Dla vulns: nazwa pakietu; w Debianie i Ubuntu pakietu "
                                                         "ZRODLOWEGO (dpkg-query -W -f='${source:Package} ${Version}' nazwa)."},
        },
        ["operation"],
    ),
    _tool(
        "load_tools",
        "Wlacza grupy narzedzi, ktorych pelnych opisow jeszcze nie masz (Pipe oszczedza tokeny). memory — Twoja "
        "pamiec (server_md, directory, skill_manage, vibe); security — audyt, latki, dziennik zmian i cofanie "
        "(security_audit, security_patch, journal); schedule — przypomnienia, rutyny, cron (reminder, routine_manage, "
        "cron_manage); fleet — zdalne serwery, klastry, workery (target_manage, remote_exec, delegate); web — internet "
        "i wiedza o wersjach (web_search, web_fetch, software_info); diagram — diagramy i mapa infrastruktury; update "
        "— aktualizacja samego Pipe (pipe_update); mcp — zarzadzanie zewnetrznymi serwerami MCP (mcp_manage); "
        "mcp:<serwer> — narzedzia podlaczonego serwera MCP (lista w prompcie). Po wlaczeniu wywolaj potrzebne "
        "narzedzie w nastepnym kroku.",
        {
            "groups": {"type": "array", "items": {"type": "string"},
                       "description": "Grupy do wlaczenia: memory, security, schedule, fleet, web, diagram, update, mcp "
                                      "albo mcp:<serwer>."},
        },
        ["groups"],
    ),
    _tool(
        "mcp_manage",
        "Zewnetrzne serwery MCP, z ktorych korzystasz (ich narzedzia: mcp__<serwer>__<narzedzie>, grupa mcp:<serwer>). "
        "list: stan; catalog: gotowe dodatki (Google, Outlook, Microsoft 365/Teams, GitHub...) — dodajesz je przez add z "
        "sama nazwa; add: nowy serwer — ZAWSZE z potwierdzeniem: nazwa z katalogu albo npx/uvx (command + args), obraz "
        "Dockera (image + args) albo HTTP (url + headers). Serwer stdio dziala w izolowanym kontenerze (bez plikow serwera, docker.sock i "
        "uprawnien). Sekrety tylko jako ${MCP_NAZWA} z backend/.env — nigdy nie wpisuj tokenu w konfiguracje; gdy "
        "uzytkownik poda token w rozmowie, popros go o wpisanie klucza w oknie /mcp (pipe web albo CLI). remove; reload.",
        {
            "operation": {"type": "string", "enum": ["list", "catalog", "add", "remove", "reload"]},
            "name": {"type": "string", "description": "Nazwa serwera: male litery, cyfry, '-', '_'."},
            "command": {"type": "string", "description": "npx albo uvx (albo docker z args 'run ... <obraz>')."},
            "args": {"type": "array", "items": {"type": "string"}, "description": "Argumenty, np. ['-y', '@pakiet/serwer']."},
            "image": {"type": "string", "description": "Obraz Dockera serwera MCP (zamiast command)."},
            "env": {"type": "object", "description": "Zmienne serwera: tekst albo ${MCP_NAZWA}."},
            "url": {"type": "string", "description": "HTTP: adres endpointu MCP."},
            "headers": {"type": "object", "description": "HTTP: naglowki, np. {\"Authorization\": \"Bearer ${MCP_X}\"}."},
            "askAlways": {"type": "boolean", "description": "true — potwierdzenie takze dla odczytow."},
            "description": {"type": "string", "description": "Do czego sluzy serwer (jedno zdanie)."},
        },
        ["operation"],
    ),
]
