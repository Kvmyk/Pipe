<p align="center">
  <img src="docs/assets/logo.svg" width="88" height="88" alt="Pipe">
</p>

<h1 align="center">Pipe</h1>

<h3 align="center">Pipe pilnuje Twojego serwera Linux i pisze, gdy coś się psuje.</h3>

<p align="center">
  Pipe to agent AI, który mieszka na Twoim serwerze Linux. Gdy coś się psuje, pisze do Ciebie na Telegram,<br>
  szuka przyczyny i naprawia. Rutynowe poprawki robi sam, z kopią, którą cofniesz jedną komendą. O ważne rzeczy pyta.
</p>

<p align="center">
  <img alt="wersja" src="https://img.shields.io/badge/version-v0.51.0-1a1b1d?style=flat-square">
  <a href="https://github.com/Kvmyk/pipe/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Kvmyk/pipe/ci.yml?branch=main&style=flat-square&label=CI"></a>
  <a href="./LICENSE"><img alt="Licencja MIT" src="https://img.shields.io/badge/license-MIT-1a1b1d?style=flat-square"></a>
</p>

<p align="center">
  <a href="./README.md">🇬🇧 English</a> · <b>🇵🇱 Polski</b> ·
  <a href="https://kvmyk.github.io/Pipe/pl/">Strona projektu</a> ·
  <a href="#instalacja">Instalacja</a> ·
  <a href="https://kvmyk.github.io/Pipe/pl/docs/">Dokumentacja</a>
</p>

<p align="center">
  <img src="docs/assets/demo-pl.gif" alt="pipe web: agent sprawdza logi, szuka przyczyny błędów 502 w sieci i sam poprawia konfigurację nginx, z kopią" width="100%">
  <br>
  <sub>Nagranie <code>pipe web</code> z zaplanowanej sesji (<a href="scripts/demo">scripts/demo</a>).</sub>
</p>

## Co to jest

Pipe instalujesz na serwerze i zostawiasz go tam na stałe. Rozmawiasz z nim z terminala, z przeglądarki albo
z Telegrama, po polsku lub po angielsku. Możesz poprosić o diagnozę („czemu sklep działa wolno?”), o zmianę
(„podnieś limit pamięci PHP”) albo o wyjaśnienie („co się zmieniło od wczoraj?”).

Pipe pracuje także między rozmowami. Co dwie minuty sprawdza dyski, pamięć, obciążenie, kontenery i porty otwarte na
świat. Co godzinę zapisuje stan serwera, więc wie, co i kiedy się zmieniło. Nie musisz pytać: gdy coś jest nie tak,
Pipe pisze pierwszy, na Telegram, do przeglądarki albo do terminala. Przy poważnej awarii od razu sprawdza przyczynę
i przysyła, co ustalił, z przyciskiem *Napraw*. Uprzedza też, zanim zrobi się problem: „dysk zapełni się za ok.
4 dni”, „mogę zwolnić 6 GB”. Rano przychodzi krótki raport.

Agent czyta serwer swobodnie. Rutynowe zmiany, jak restart usługi, przeładowanie nginx albo poprawka w pliku
konfiguracji, robi sam, z kopią i sprawdzeniem przed i po. Zanim usunie dane, ruszy dostęp do serwera (SSH,
użytkownicy, zapora) albo uruchomi komendę, której nie zna, pyta. Decyduje o tym klasyfikator zapisany w kodzie
(nie w prompcie), a operacje niszczące są odrzucane zawsze. W rozmowie widać każdą komendę i kilka linii jej wyniku.

<p align="center"><img src="docs/assets/pipe-valve-pl.svg" alt="Komendy rozchodzą się w klasyfikatorze: przeładowanie rusza z kopią, usuwanie danych czeka na TAK, rm -rf / dostaje odmowę" width="100%"></p>

Pipe działa z dowolnym modelem zgodnym z API OpenAI.

<p align="center"><img src="docs/assets/pipe-flow-pl.svg" alt="Twoje pytanie idzie do modelu językowego, jego komenda przechodzi przez zawór i bezpiecznik do serwera, a wynik wraca obok czujnika" width="100%"></p>

## Przykłady

Tak wyglądają typowe prośby:

| Piszesz | Pipe |
|---|---|
| *strona padła w nocy, co się zmieniło?* | przegląda historię zmian (pakiety, obrazy kontenerów, porty, konfiguracje) i wskazuje, co zmieniło się tuż przed awarią |
| *pokaż architekturę serwera* | rysuje diagram: domeny, reverse proxy, kontenery, bazy, porty wystawione na świat |
| *jak bezpieczny jest ten serwer?* | ocenia go w skali 0–100 i do każdej uwagi daje gotową poprawkę; *„napraw 1”* wykonuje ją z kopią |
| */podatnosci* | pokazuje znane podatności w pakietach, obrazach kontenerów, na zdalnych serwerach i w aplikacjach, każdą z krótkim wyjaśnieniem po polsku |
| */zalataj* | od razu instaluje poprawki w pakietach serwera, obrazach kontenerów i na zdalnych serwerach, potem usuwa stare obrazy i cache; nie pyta o każdą komendę (same obrazy: */zalataj obrazy*) |
| *codziennie o 7 sprawdzaj backupy i certyfikaty* | zakłada rutynę i pisze na Telegram tylko wtedy, gdy coś jest nie tak |
| *sprawdź dyski na wszystkich serwerach* | wysyła równoległych pomocników (workerów) na zdalne maszyny przez SSH |
| *czy nasz PostgreSQL jest jeszcze wspierany?* | sprawdza wersję na serwerze i porównuje z endoflife.date |
| *cofnij ostatnią zmianę* | przywraca pliki z kopii zrobionej przed zmianą |
| *postaw mi tę aplikację: https://github.com/acme/notatnik* | klonuje repozytorium, sam rozpoznaje, co to jest i jak to uruchomić, stawia je w kontenerze i podaje adres; pyta raz, przed uruchomieniem |
| *napisz skrypt, który policzy zamówienia z logów* | pisze skrypt w swoim katalogu roboczym, uruchamia go w odizolowanym kontenerze i oddaje wynik |
| *czemu to nie działa?* + zrzut ekranu albo log | ogląda zrzut, czyta log (sekrety ukrywa przed modelem) i szuka przyczyny na serwerze |

Pełna lista funkcji z przykładami: [docs/pl/features.md](./docs/pl/features.md).

## Dla Claude Code, Codexa i innych agentów

Jeśli pracujesz już z agentem w terminalu, nie musisz dawać mu SSH do produkcji. Podłącz go do Pipe przez MCP.
Agent dostaje narzędzie `run_command`, które przechodzi przez ten sam klasyfikator co rozmowa z Pipe. Odczyty
wykonują się od razu, zakazane komendy są odrzucane, a każda zmiana czeka na Twoją zgodę na Telegramie (w CLI:
`/zgody`). Po zgodzie Pipe robi kopię plików, sprawdza konfigurację przed przeładowaniem i po nim, a gdy coś
przestaje działać, przywraca poprzednią wersję. Każda zmiana trafia do dziennika i można ją cofnąć.

Agent dostaje też to, co Pipe wie o serwerze: historię zmian, mapę usług, wyniki sprawdzeń i audytu.

Na serwerze utwórz osobny token dla agenta, a na swoim komputerze dodaj Pipe jako serwer MCP:

```bash
python3 -m backend.tokens add claude-code --role admin                 # na serwerze, w katalogu Pipe
claude mcp add pipe -e AGENT_TOKEN=<token> -- pipe --mcp --host root@serwer   # Claude Code na laptopie
```

Gotową konfigurację dla innych programów wypisze `pipe connect <program> --host root@serwer`, gdzie programem
jest `claude`, `claude-desktop`, `cursor`, `codex`, `hermes` albo `openclaw`. Hermes Agent i OpenClaw mogą więc
pracować na serwerze przez Pipe, z tymi samymi zgodami i `/cofnij`. Pipe nie potrzebuje do tego własnego modelu: przy `LLM_PROVIDER=none` myśli Twój agent,
a Pipe pilnuje tego, co się wykonuje. Szczegóły: [docs/pl/features.md](./docs/pl/features.md) (sekcja MCP).

## Co potrafi

**Pilnuje serwera bez Twojego udziału.** Sprawdzenia co dwie minuty działają bez modelu językowego, więc nic nie
kosztują. Pipe sam znajduje domeny w konfiguracji nginx, Caddy i Traefika, a potem pilnuje ważności certyfikatów,
odpowiedzi stron i DNS. Wykrywa nowe konta, klucze SSH i podejrzane logowania. Przyjmuje też alerty z Alertmanagera,
Grafany, Uptime Kuma i GitHuba i od razu bada ich przyczynę.

**Stawia i pisze rzeczy sam.** Projekty trzyma w jednym katalogu na serwerze (`/root/pipe-workspace`). Tam klonuje
repozytoria, pisze skrypty i uruchamia je bez pytania, ale zawsze w osobnym kontenerze bez dostępu do reszty
serwera i do sieci (instalacja pakietów najpierw pyta), więc na hoście nie przybywa Node.js ani Pythona. O zgodę pyta, zanim coś wystawi na stałe, i to wdrożenie
też da się cofnąć.

**Oszczędza tokeny.** Alerty, podpowiedzi, raport poranny, `/status` i `/sprzataj` w ogóle nie używają modelu.
Gdy rozmowa trafia do modelu, Pipe wysyła mu tylko te narzędzia, których rozmowa potrzebuje (ok. 2,1 tys. tokenów
zamiast 6 tys. przy każdym kroku) i skraca stare wyniki komend. `/koszt` pokazuje, ile w ten sposób nie poszło.

**Zmienia ostrożnie.** Przed każdą zmianą robi kopię plików. Konfigurację sprawdza przed
przeładowaniem (`nginx -t`, `sshd -t`, `docker compose config`), a po zmianie upewnia się, że usługa działa i strony
dalej odpowiadają. Jeśli nie odpowiadają, sam przywraca poprzednią wersję. Wszystko trafia do dziennika i można to
cofnąć komendą `/cofnij`.

**Pamięta serwer.** W `SERVER.md` zapisuje fakty o serwerze, w mapie katalogów zapisuje, gdzie leżą repozytoria,
aplikacje i backupy, a sprawdzone procedury zapisuje jako skille. Pamięta też rozwiązane incydenty: gdy problem
wraca, zaczyna od tego, co pomogło poprzednio.

**Zarządza kilkoma maszynami.** Zdalne serwery (SSH), kontenery i klastry Kubernetes dodajesz jako cele. Na drugiej
stronie nic nie trzeba instalować. Pomocnicy (workery) badają cele równolegle i tylko czytają; zmiany wracają do
Ciebie jako propozycje.

**Szuka w internecie, gdy czegoś nie wie.** Nieznany komunikat błędu, nowa wersja, CVE: Pipe sam przeszukuje sieć
(DuckDuckGo, Stack Exchange, Wikipedia) i podaje źródła. Nie potrzeba do tego żadnego klucza API.

**Współpracuje z innymi agentami.** Claude Code, Cursor albo Twój własny agent mogą pracować na serwerze przez
Pipe (MCP). Odczyty wykonują się od razu, a każda zmiana czeka na Twoją zgodę na Telegramie
([wyżej](#dla-claude-code-codexa-i-innych-agentów)).

## Instalacja

Na serwerze (Docker; kreator zapyta o providera modelu i klucz API):

```bash
git clone https://github.com/Kvmyk/pipe && cd pipe
sudo bash scripts/install-server.sh --lang pl
```

Instalator pobiera gotowy obraz z ghcr.io, podpisany przy wydaniu, i sprawdza podpis, zanim go uruchomi (z `--build` zbuduje go na serwerze ze źródeł).
Bez Dockera: `sudo bash scripts/install-server.sh --mode native --lang pl`.

Możesz też wybrać „Bez modelu”: Pipe pilnuje serwera, wysyła alerty i raporty, działa jako bramka
MCP i nic nie wysyła na zewnątrz. Rozmowę włączysz później, dodając dostawcę.

Na swoim komputerze zainstaluj klienta i wpisz `pipe`. Klient łączy się z serwerem przez tunel SSH:

```bash
bash install.sh          # Linux i macOS
.\install.ps1            # Windows (PowerShell)
```

Instalator serwera generuje token dostępu. Jeśli `pipe` zgłasza „Nieprawidłowy token autoryzacji", odczytaj token na
serwerze (`grep AGENT_TOKEN ~/pipe/backend/.env`) i uruchom `pipe --token <token>` (tak samo działa `pipe web`) albo
ustaw zmienną środowiskową `AGENT_TOKEN` albo zapisz token w `~/.pipe/token`. `install.sh` może też zapytać o token raz
i zapisać go tam (plik czyta tylko Twoje konto; token nie trafia do skrótu).

Komenda `pipe web` otwiera wersję w przeglądarce, ze schematem serwera, na którym widać, gdzie agent właśnie
pracuje. Na serwerze nie otwiera się żaden dodatkowy port.

Chcesz wchodzić z telefonu bez tunelu? Napisz `/web wlacz`. Pipe dostanie adres HTTPS z certyfikatem, a każde nowe
urządzenie wpuszczasz raz, przyciskiem w wiadomości od Pipe, po sprawdzeniu kodu z ekranu.

Nie chcesz instalować niczego na serwerze ręcznie? Zainstaluj tylko klienta, pomiń adres i wpisz `pipe web`. Strona
zapyta, co chcesz robić, i postawi Pipe sama: na tym komputerze (Docker) albo na Twoim serwerze po SSH. Hasło zostaje
na Twoim komputerze. Do wyboru są dwa widoki: prosty (rozmowa, przypomnienia, skille, dodatki do aplikacji) i techniczny
(do tego schemat serwera, zmiany, podatności). Zmienisz go w każdej chwili przez `/widok`, także w terminalu
i na Telegramie.

Telegram (tam przychodzą alerty): uzupełnij `clients/telegram/.env` (token bota i swój identyfikator)
i uruchom instalator jeszcze raz. Szczegóły: [docs/pl/telegram.md](./docs/pl/telegram.md). Domyślnym językiem Pipe
jest angielski; po polsku mówi z `--lang pl` przy instalacji albo po `/jezyk pl` (CLI i `pipe web` biorą język
z serwera).

Inne sposoby wdrożenia (natywnie z systemd, Kubernetes, cloud-init): [docs/pl/deploy.md](./docs/pl/deploy.md).

Chcesz najpierw zobaczyć, jak to działa, bez własnego serwera? `python3 sandbox/run.py try --scenario nginx-502`
uruchamia na Twoim komputerze kontener udający serwer z zepsutym nginx, a w nim Pipe. Te same scenariusze służą do
sprawdzania, które modele radzą sobie z naprawami: [sandbox/README.md](./sandbox/README.md).

## Bezpieczeństwo

- Bez pytania Pipe robi rozpoznane odczyty i rutynowe zmiany, które umie sprawdzić i cofnąć. O usuwanie danych,
  dostęp, autostart, wysyłanie danych poza serwer i nieznane komendy pyta. `AUTONOMY=0` to pytanie o każdą zmianę.
- Okno potwierdzenia pokazuje dokładnie tę komendę, która się wykona, razem z planem kopii i weryfikacji.
- Klucze API, hasła i tokeny z plików są ukrywane, zanim tekst trafi do dostawcy modelu.
- Workery i rutyny tylko czytają. Każda operacja jest zapisywana w dzienniku audytu.

Ważne ograniczenie: w trybie Docker Pipe ma dostęp do `docker.sock`, czyli w praktyce uprawnienia roota na serwerze.
Ochroną jest to, że bez pytania Pipe robi tylko rutynę z kopią, a reszta czeka na Twoje potwierdzenie. Pełny opis:
[docs/pl/security.md](./docs/pl/security.md).

Jeśli wolisz zacząć ostrożnie, zainstaluj Pipe z `--profile observe`. Wtedy nie dostaje `docker.sock` (Dockera
widzi tylko do odczytu), `/root` jest tylko do odczytu, a każda zmiana jest odrzucana bez pytania. Pipe dalej
pilnuje serwera, odpowiada na pytania i wysyła alerty. Pełny tryb włączysz później przez `--profile full`.

Znalazłeś podatność? Zgłoś ją prywatnie, nie w publicznym issue: [SECURITY.md](./SECURITY.md).
Chcesz pomóc w inny sposób? Zobacz [CONTRIBUTING.md](./CONTRIBUTING.md).

## Dokumentacja

Ta sama dokumentacja jest na stronie projektu: [kvmyk.github.io/Pipe/pl/docs](https://kvmyk.github.io/Pipe/pl/docs/).

| | |
|---|---|
| [Szybki start](./docs/pl/quickstart.md) | instalacja krok po kroku |
| [Funkcje](./docs/pl/features.md) | czuwanie, workery, rutyny, diagramy, `pipe web`, MCP |
| [Wdrożenie](./docs/pl/deploy.md) | Docker, systemd, Kubernetes, chmury |
| [Backend](./docs/pl/backend.md) | konfiguracja, zmienne `.env`, narzędzia agenta |
| [CLI](./docs/pl/cli.md) i [Telegram](./docs/pl/telegram.md) | klienci i komendy |
| [Bezpieczeństwo](./docs/pl/security.md) | klasyfikator, potwierdzenia, ograniczenia |
| [Protokół](./docs/pl/protocol.md) | format komunikacji klientów z backendem |
| [Historia zmian](./docs/changelog.md) | co się zmieniło w kolejnych wersjach (od v0.49 po angielsku) |

## Licencja

MIT, zobacz [LICENSE](./LICENSE). Zgłoszenia błędów i pull requesty są mile widziane.

Dziękuję testerom, których uwagi trafiły do v0.51: [Brzana](https://github.com/Brzana),
[suinama](https://github.com/suinama) i [TracerDS](https://github.com/TracerDS).

<sub>Logotypy dostawców modeli w `pipe web` są znakami towarowymi ich właścicieli i wskazują tylko, z czyimi modelami
łączy się agent; Pipe nie jest z tymi firmami powiązany (`clients/webui/static/providers/NOTICE.md`). Kroje IBM Plex
Sans i IBM Plex Mono: SIL Open Font License 1.1 (`clients/webui/static/fonts/OFL.txt`).</sub>
