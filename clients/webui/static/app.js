// Pipe Web — czat + schemat na zywo + widok zmian. Rozmawia z lokalnym mostem (clients/webui/server.py):
// POST /api/request (strumien ramek NDJSON) i GET /api/events (zdarzenia czuwania, SSE).
(function () {
  "use strict";
  const config = JSON.parse(document.getElementById("pipe-config").textContent || "{}");
  const { t } = window.PipeI18n;
  window.PipeI18n.setLang(config.lang);
  const { render: md, el, diffBlock, visible } = window.PipeMd;
  const $ = (id) => document.getElementById(id);
  let session = config.session || String(Date.now());
  // Po zmianie jezyka strona odswieza sie w nowym — rozmowa z agentem (sesja) zostaje ta sama.
  let languageNote = "";
  try {
    session = sessionStorage.getItem("pipe-session") || session;
    languageNote = sessionStorage.getItem("pipe-language-note") || "";
    sessionStorage.removeItem("pipe-session"); sessionStorage.removeItem("pipe-language-note");
  } catch (_) { /* tryb prywatny */ }
  if (location.search.includes("k=")) window.history.replaceState(null, "", location.pathname);   // klucz jest juz w ciasteczku
  // Widok Pipe (komenda `view`, wspolny dla CLI, pipe web i Telegrama): "simple" — rozmowa, skille i dodatki;
  // "tech" — do tego serwer: schemat, zmiany, podatnosci. Tych komend nie ma w podpowiedziach widoku prostego
  // (dzialaja po wpisaniu) — ta sama lista co TECH_COMMANDS w clients/cli/cli.py i clients/telegram/tg_format.py.
  const TECH_COMMANDS = ["projekty", "raport", "zmiany", "wykres", "audyt", "podatnosci", "zalataj", "sprzataj", "mapa", "mermaid",
    "server", "katalogi", "incydenty", "rutyny", "cele", "dziennik", "zgody", "yolo"];
  let view = "tech", viewCanEdit = false;

  // ---------------------------------------------------------------- most
  async function request(payload, onFrame) {
    const response = await fetch("/api/request", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...payload, session }),
    });
    if (response.status === 401 && config.public) { location.reload(); throw new Error("HTTP 401"); }   // urzadzenie odwolane
    if (!response.ok) {
      let message = "HTTP " + response.status;
      try { message = (await response.json()).error || message; } catch (_) { /* brak tresci */ }
      setLink(false, message);
      throw new Error(message);
    }
    setLink(true);
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, cut).trim();
        buffer = buffer.slice(cut + 1);
        if (!line) continue;
        let frame;
        try { frame = JSON.parse(line); } catch (_) { continue; }
        await onFrame(frame);
      }
    }
  }
  async function command(payload) {
    let data = null, error = "";
    await request(payload, (frame) => {
      if (frame.data !== undefined) data = frame.data;
      if (frame.status === "error" && frame.response) error = frame.response;
    });
    if (data === null) throw new Error(stripTags(error) || "no data");
    return data;
  }
  function setLink(ok, message) {
    $("link-dot").className = "dot " + (ok ? "ok" : "bad");
    $("server-pill").title = ok ? t("online") : (message || t("offline"));
  }
  function stripTags(text) { return String(text || "").replace(/\[(BLAD|ODMOWA|POTWIERDZ|OSTRZEZENIE|PAMIEC|SUKCES)\]\s*/g, "").trim(); }

  // ---------------------------------------------------------------- czat
  const messages = $("messages"), working = $("working"), input = $("input");
  let busy = false, pendingCard = null;
  // Przewijamy na dol tylko wtedy, gdy uzytkownik juz tam byl (mierzone PRZED dodaniem wiadomosci) —
  // kto przewinal wyzej, zeby cos przeczytac, nie zostanie zerwany nowa odpowiedzia.
  function nearBottom() { return messages.scrollHeight - messages.scrollTop - messages.clientHeight < 140; }
  function scrollDown() { requestAnimationFrame(() => messages.scrollTo({ top: messages.scrollHeight, behavior: "smooth" })); }

  // Pusty ekran rozmowy: powitanie i zadania zwyklymi slowami. Czesc dziala bez modelu (natychmiast, bez kosztu) —
  // oznaczone "bez AI"; reszta to zwykla wiadomosc do agenta.
  const SIMPLE_SUGGESTIONS = [
    { key: "s_ok", icon: "check", free: true, run: () => statusMessage() },
    { key: "s_can", icon: "info", run: () => send(t("s_canMsg")), quiet: true },
    { key: "s_remind", icon: "clock", quiet: true, run: () => { input.value = t("s_remindPrefill"); autosize(); input.focus(); } },
    { key: "s_file", icon: "copy", quiet: true, run: () => $("file-input").click() },
    { key: "s_write", icon: "code", quiet: true, run: () => { input.value = t("s_writePrefill"); autosize(); input.focus(); } },
    { key: "s_addons", icon: "box", quiet: true, run: () => switchTab("addons") },
  ];
  const SUGGESTIONS = [
    { key: "s_status", icon: "check", free: true, run: () => statusMessage() },
    { key: "s_changes", icon: "clock", free: true, run: () => dataMessage({ command: "changes" }, (d) => listing(d.text)) },
    { key: "s_secure", icon: "shield", free: true, run: () => dataMessage({ command: "audit" }, auditBody) },
    { key: "s_space", icon: "trash", free: true, admin: true, run: () => cleanupRun() },
    { key: "s_repo", icon: "box", run: () => askRepo() },
    { key: "s_script", icon: "code", run: () => { input.value = t("s_scriptPrefill"); autosize(); input.focus(); } },
  ];
  function welcome() {
    const box = el("div", "welcome");
    const mark = document.querySelector(".brand img").cloneNode(true);
    mark.setAttribute("class", "logo"); mark.setAttribute("width", "40"); mark.setAttribute("height", "40");
    box.appendChild(mark);
    box.appendChild(el("h1", "", t("welcomeTitle")));
    box.appendChild(el("p", "", t(view === "simple" ? "welcomeTextSimple" : "welcomeText")));
    const grid = el("div", "suggest");
    (view === "simple" ? SIMPLE_SUGGESTIONS : SUGGESTIONS).forEach((item) => {
      const card = el("button", "suggest-card");
      card.type = "button";
      const head = el("span", "suggest-head");
      head.appendChild(icon(item.icon, 15));
      head.appendChild(el("b", "", t(item.key)));
      card.appendChild(head);
      card.appendChild(el("span", "suggest-sub", t(item.key + "_sub")));
      if (item.free) card.appendChild(el("span", "suggest-free", t("s_free")));
      card.addEventListener("click", () => { if (busy) return; if (!item.quiet) add("user", t(item.key)); item.run(); });
      grid.appendChild(card);
    });
    box.appendChild(grid);
    messages.appendChild(box);
    document.body.classList.add("fresh");
  }
  function add(kind, node) {
    const first = messages.querySelector(".welcome");
    if (first) { first.remove(); document.body.classList.remove("fresh"); }
    const follow = kind === "user" || nearBottom();
    const wrap = el("div", "msg " + kind);
    if (typeof node === "string") wrap.textContent = node; else wrap.appendChild(node);
    messages.appendChild(wrap);
    if (follow) scrollDown();
    return wrap;
  }
  function setWorking(text) {
    working.hidden = !text;
    $("working-text").textContent = text || "";
  }

  // Kroki agenta w rozmowie: co robi (komenda albo opis) i kilka linii wyniku, pelny wynik po kliknieciu.
  // W trakcie tury bloki sa otwarte; po turze zwijaja sie do "Kroki: N" (chyba ze cos sie nie udalo albo czeka
  // karta zgody — wtedy to, co agent ustalil, zostaje na wierzchu do decyzji). Widok prosty ich nie pokazuje.
  let stepsBox = null, turnBoxes = [], waitingRows = [];
  const stepRows = new Map();
  const CODE_TOOLS = ["execute_command", "remote_exec", "git_command"];
  function chatStep(event) {
    if (view === "simple" || event.tool === "load_tools") return;
    let row = stepRows.get(event.id);
    if (!row) {
      if (event.phase === "end" && event.ok === null) return;           // odrzucone potwierdzenie — karta juz to mowi
      if (!stepsBox) {
        stepsBox = el("details", "chat-steps");
        stepsBox.open = true;
        stepsBox.appendChild(el("summary", "", t("stepsRunning")));
        stepsBox.appendChild(el("div", "chat-steps-list"));
        add("agent steps-msg", stepsBox);
        turnBoxes.push(stepsBox);
      }
      row = el("div", "cstep");
      row.appendChild(el("span", "mark run"));
      const what = el("div", "what");
      what.appendChild(CODE_TOOLS.includes(event.tool) ? el("code", "", event.label) : document.createTextNode(event.label));
      row.appendChild(what);
      stepsBox.lastChild.appendChild(row);
      row.box = stepsBox;
      stepRows.set(event.id, row);
    }
    const failed = event.ok === false;
    row.firstChild.className = "mark " + (event.phase === "start" ? "run" : event.phase === "wait" ? "wait" : failed ? "fail" : event.ok ? "ok" : "skip");
    if (event.phase === "wait") { stepRows.delete(event.id); waitingRows.push(row); return; }   // po TAK krok wraca pod karta
    if (event.phase !== "end") return;
    stepRows.delete(event.id);
    if (failed) row.box.dataset.failed = "1";
    const what = row.children[1];
    if (event.auto) what.appendChild(el("span", "tag add", t("autoDone")));
    if (event.code) what.appendChild(el("span", "tag warn", t("exitCode").replace("{n}", event.code)));
    if (event.output) row.appendChild(el("pre", "out", event.output));
    if (event.full) {
      const full = el("pre", "out full", event.full);
      full.hidden = true;
      const toggle = el("button", "more-out", t("fullOutput"));
      toggle.type = "button";
      toggle.addEventListener("click", () => { full.hidden = !full.hidden; toggle.textContent = full.hidden ? t("fullOutput") : t("hideDetails"); });
      row.appendChild(toggle);
      row.appendChild(full);
    }
    if (nearBottom()) scrollDown();
  }
  function sealSteps() {
    if (!stepsBox) return;
    stepsBox.firstChild.textContent = t("stepsDone").replace("{n}", stepsBox.lastChild.children.length);
    stepsBox = null;
  }
  function foldSteps() {
    sealSteps();
    if (pendingCard) return;
    waitingRows.forEach((row) => { row.firstChild.className = "mark skip"; });   // decyzja zapadla — wynik jest nizej
    turnBoxes.forEach((box) => { if (!box.dataset.failed) box.open = false; });
    turnBoxes = []; waitingRows = [];
  }

  function showText(text, status, confirmId) {
    const raw = String(text || "").trim();
    if (!raw) return;
    sealSteps();                            // dalsze kroki po tej odpowiedzi trafia do nowego bloku, pod nia
    if (raw.startsWith("[PAMIEC]")) { add("note", t("memory") + ": " + stripTags(raw)); return; }
    // w potwierdzeniu znika tylko poczatkowy tag — komenda ma byc pokazana znak w znak, nawet gdy sama zawiera "[SUKCES]"
    if (status === "confirm" || raw.includes("[POTWIERDZ]")) { confirmCard(raw.replace("[POTWIERDZ]", "").trim(), confirmId); return; }
    if (raw.startsWith("[OSTRZEZENIE]")) { add("note", t("warning") + ": " + stripTags(raw)); return; }
    const refused = raw.includes("[ODMOWA]"), failed = status === "error" || raw.includes("[BLAD]");
    const body = md(stripTags(raw));
    if (refused || failed) body.insertBefore(el("span", "tag " + (refused ? "warn" : "del"), refused ? t("refused") : t("errorPrefix")), body.firstChild);
    add("agent" + (failed && !refused ? " error" : ""), body);
  }

  // Ikony interfejsu — SVG budowane w DOM (bez innerHTML)
  const ICON_PATHS = {
    shield: "M12 3l7 3v5c0 4.4-3 8.3-7 10-4-1.7-7-5.6-7-10V6z",
    shieldCheck: "M12 3l7 3v5c0 4.4-3 8.3-7 10-4-1.7-7-5.6-7-10V6zM9 12l2 2 4-4",
    copy: "M8 8h11v11H8zM5 16V5h11",
    check: "M5 12.5l4.5 4.5L19 7.5",
    eye: "M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12zM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
    restore: "M4 12a8 8 0 1 0 2.3-5.6M4 4v4h4",
    undo: "M9 14L4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
    info: "M12 8h.01M11 12h1v5h1M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
    clock: "M12 7v5l3 2M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
    trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
    box: "M21 8l-9-5-9 5 9 5 9-5zM3 8v8l9 5 9-5V8M12 13v8",
    code: "M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14",
  };
  function icon(name, size) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "path");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("width", String(size || 14)); svg.setAttribute("height", String(size || 14));
    svg.setAttribute("aria-hidden", "true");
    path.setAttribute("d", ICON_PATHS[name] || ICON_PATHS.info); path.setAttribute("fill", "none"); path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.8"); path.setAttribute("stroke-linecap", "round"); path.setAttribute("stroke-linejoin", "round");
    svg.appendChild(path);
    return svg;
  }

  // Listy w zakladkach (zmiany, skille, alerty). Ukryta zakladka ma display:none, a po jej pokazaniu przegladarka
  // odpala animacje wejscia od nowa — karty migaly przy kazdym przelaczeniu. Dlatego lista jest przebudowywana tylko,
  // gdy dane sie zmienily; karty, ktore juz byly na liscie (data-key) albo powstaly w ukrytej zakladce, nie animuja
  // sie wcale, a kazdy element po swojej animacji wejscia dostaje "settled" (animacja zdjeta na stale).
  const listSignatures = new WeakMap();
  function renderList(list, data, build) {
    const signature = JSON.stringify(data);
    if (listSignatures.get(list) === signature) return;
    listSignatures.set(list, signature);
    const known = new Set(Array.from(list.querySelectorAll("[data-key]"), (node) => node.dataset.key));
    const hidden = !list.offsetParent;
    list.textContent = "";
    build();
    list.querySelectorAll(".card-item").forEach((node) => { if (hidden || known.has(node.dataset.key)) node.classList.add("settled"); });
  }
  document.addEventListener("animationend", (event) => {
    if (event.animationName === "rise" && event.target.classList) event.target.classList.add("settled");
  });

  // Tresc potwierdzenia: komenda jako osobna linia ($ ...), plan bezpiecznika jako lista krokow.
  // Teksty przychodza z backendu (handlers/common.py, safety.Plan.describe) — tu zmienia sie tylko uklad.
  const FUSE_HEAD = /^(Bezpiecznik|Safety fuse):\s*$/;
  const CONFIRM_LEAD = /^(.*?)\s+(?:wymaga potwierdzenia|requires confirmation)\s*[:.]?\s*(.*)$/i;
  const GENERIC_SUBJECT = /^(operacja|operation|komenda|command)$/i;
  const FENCE_OPEN = /^\s*(`{3,})\s*[\w+-]*\s*$/;
  // Naglowek planu bezpiecznika: ostatni POZA blokami kodu. "Safety fuse:" wewnatrz komendy albo podgladu to ich
  // tresc — inaczej linie komendy znikalyby z karty i ladowaly w panelu planu.
  function fuseStart(lines) {
    let fence = "", found = -1;
    lines.forEach((line, index) => {
      if (fence) { if (line.trim().startsWith(fence)) fence = ""; return; }
      const open = line.match(FENCE_OPEN);
      if (open) fence = open[1];
      else if (FUSE_HEAD.test(line.trim())) found = index;
    });
    return found;
  }
  function confirmBody(text) {
    const lines = text.split("\n"), rows = [];
    let head = "";
    const at = fuseStart(lines);
    if (at >= 0) {
      head = lines[at].trim().replace(/:$/, "");
      let end = at + 1;
      while (end < lines.length && /^- /.test(lines[end])) rows.push(lines[end++].slice(2));
      lines.splice(at, end - at);
    }
    let command = "", subject = "";
    const first = (lines[0] || "").match(/^(.*?:)\s*(`+) ?([^`].*?) ?\2\s*$/);
    if (first) { command = first[3]; lines[0] = first[1]; }
    // "Zapis pliku wymaga potwierdzenia:" — tytul karty juz prosi o zgode, zostaje sam temat ("Zapis pliku")
    const asks = (lines[0] || "").match(CONFIRM_LEAD);
    if (asks) { subject = GENERIC_SUBJECT.test(asks[1]) ? "" : asks[1]; lines[0] = asks[2].replace(/^[—–-]\s*/, ""); }
    const body = md(lines.join("\n").trim());
    // na gorze: temat (np. "Zapis pliku"), pod nim dokladna komenda, dalej reszta tekstu i plan bezpiecznika
    const top = [];
    if (subject) { const head = md(subject); head.classList.add("subject"); top.push(head); }
    if (command) top.push(el("code", "cmd-line", command));
    top.reverse().forEach((node) => body.insertBefore(node, body.firstChild));
    if (rows.length) body.appendChild(fuseBlock(head, rows));
    return body;
  }
  function fuseKind(key) {
    const k = key.toLowerCase();
    if (/^(kopia|backup)/.test(k)) return "copy";
    if (/^(jesli|if )/.test(k)) return "restore";
    if (/^(sprawdzenie|check)/.test(k)) return "check";
    if (/^(weryfikacja|verification)/.test(k)) return "eye";
    if (/^(cofniecie|undo)/.test(k)) return "undo";
    return "info";
  }
  function fuseBlock(head, rows) {
    const box = el("div", "fuse"), top = el("div", "fuse-head");
    top.appendChild(icon("shieldCheck", 14)); top.appendChild(document.createTextNode(head));
    box.appendChild(top);
    rows.forEach((row) => {
      const cut = row.indexOf(": ");
      const key = cut > 0 ? row.slice(0, cut) : "", value = cut > 0 ? row.slice(cut + 2) : row;
      const kind = fuseKind(key || value);
      const line = el("div", "fuse-row " + kind), mark = el("span", "i"), text = el("div");
      mark.appendChild(icon(kind, 14)); line.appendChild(mark);
      if (key) text.appendChild(el("div", "k", key));
      // sciezki, komendy i flagi czcionka o stalej szerokosci; zdania — zwykla
      (kind === "check" || kind === "eye" ? value.split("; ") : [value]).forEach((part) =>
        text.appendChild(el("div", "v" + (/(^|\s)-\w|\//.test(part) || !/\s/.test(part) ? " tech" : ""), part)));
      line.appendChild(text);
      box.appendChild(line);
    });
    return box;
  }

  // Zgoda dla zewnetrznego agenta (MCP): komenda i powod to tekst od niego — doslownie, bez Markdowna.
  function approvalBody(item) {
    const body = el("div", "body");
    body.appendChild(el("p", "", t("approvalTarget") + ": " + visible(item.target || "local")));
    body.appendChild(el("code", "cmd-line", visible(item.command)));
    if (item.reason) {
      body.appendChild(el("p", "", t("approvalReason") + ":"));
      body.appendChild(el("pre", "", visible(item.reason)));
    }
    const plan = visible(item.plan).split("\n");
    if (item.plan) body.appendChild(fuseBlock(plan[0].replace(/:$/, ""), plan.slice(1).map((row) => row.replace(/^- /, ""))));
    return body;
  }

  // `confirmId` — identyfikator tej jednej prosby (ramka `confirm_id`): TAK pod starsza karta nie wykona nowszej.
  function confirmCard(text, confirmId) {
    const answer = (confirm) => run(confirmId ? { confirm, confirm_id: confirmId } : { confirm });
    const card = el("div", "confirm");
    const title = el("div", "title");
    title.appendChild(icon("shield", 15));
    const label = el("span", "label", t("confirmTitle"));
    title.appendChild(label);
    card.appendChild(title);
    card.appendChild(confirmBody(text));
    const actions = el("div", "actions");
    const yes = el("button", "btn yes", t("yes")), no = el("button", "btn no", t("no"));
    actions.appendChild(yes); actions.appendChild(no);
    card.appendChild(actions);
    // Po decyzji karta zwija sie do jednej linii (werdykt + komenda); plan i podglad wracaja pod "Szczegoly".
    const settle = (verdict, ok) => {
      actions.remove(); card.classList.add("done"); if (ok) card.classList.add("ok");
      title.firstChild.replaceWith(icon(ok ? "check" : "shield", 15));
      label.textContent = verdict;
      const more = el("button", "more", t("details"));
      more.type = "button";
      more.addEventListener("click", () => { const open = card.classList.toggle("open"); more.textContent = open ? t("hideDetails") : t("details"); });
      title.appendChild(more);
      pendingCard = null;
    };
    yes.addEventListener("click", () => { settle(t("approved"), true); answer(true); });
    no.addEventListener("click", () => { settle(t("rejected")); answer(false); });
    card.supersede = () => settle(t("superseded"));
    pendingCard = card;
    add("agent", card);
  }

  function showAttachment(attachment) {
    const body = el("div", "body");
    if ((attachment.mime || "").startsWith("image/") && attachment.data) {
      const img = el("img");
      img.src = `data:${attachment.mime};base64,${attachment.data}`;
      img.alt = attachment.caption || attachment.name || t("attachment");
      img.addEventListener("click", () => { $("lightbox").firstElementChild.src = img.src; $("lightbox").hidden = false; });
      body.appendChild(img);
    }
    if (attachment.caption) body.appendChild(el("div", "caption", attachment.caption));
    add("agent", body);
  }

  // `onData(data)` — komendy bez modelu (sprzatanie, akcje ze skrzynki) koncza sie danymi zamiast tekstem.
  async function run(payload, label, onData) {
    if (busy) return;
    busy = true;
    $("send").disabled = true;
    setWorking(label || t("thinking"));
    const changed = [];
    try {
      await request(payload, async (frame) => {
        if (frame.attachment) showAttachment(frame.attachment);
        const event = frame.event;
        if (event && event.type === "progress") { setWorking(event.text); activityStep(event); }
        else if (event && event.type === "activity") { const entry = await onActivity(event); if (entry) changed.push(entry); }
        else if (frame.response) { showText(frame.response, frame.status, frame.confirm_id); setWorking(t("working")); }
        if (frame.data !== undefined && frame.data !== null && onData) onData(frame.data);
      });
    } catch (error) {
      add("agent error", md(t("errorPrefix") + ": " + error.message));
    } finally {
      busy = false;
      $("send").disabled = false;
      setWorking("");
      settleActivities();
      foldSteps();
      input.focus();
    }
    for (const entry of changed) await showChange(entry);
    if (changed.length) loadChanges();
    loadSkills();
    loadGraph(true);
    home.refresh(true);
  }
  // Wynik komendy bez modelu jako wiadomosc: raport poranny, zestawienie tekstowe albo sam tekst.
  function showData(data) {
    if (!data || typeof data !== "object") return;
    if (data.sections) add("agent", digestBody(data));
    else if (data.text) add("agent", listing(data.text));
  }
  // Stan serwera bez modelu: naglowek zwyklymi slowami i paski procesora, pamieci i dysku.
  function overviewBody(data) {
    const box = el("div", "body ov");
    box.appendChild(el("div", "ov-head st-" + (data.status || "ok"), data.headline || ""));
    (data.gauges || []).forEach((gauge) => {
      const row = el("div", "ov-row lvl-" + gauge.level);
      row.appendChild(el("span", "ov-label", gauge.label));
      const bar = el("span", "ov-bar"), fill = el("i");
      fill.style.width = Math.max(2, Math.min(100, gauge.pct)) + "%";
      bar.appendChild(fill);
      row.appendChild(bar);
      row.appendChild(el("span", "ov-pct", gauge.pct + "%"));
      row.appendChild(el("span", "ov-value", gauge.value));
      box.appendChild(row);
    });
    if ((data.facts || []).length) box.appendChild(el("div", "ov-facts", data.facts.join(" · ")));
    if (data.unread) box.appendChild(el("div", "ov-facts", fmt("h_unreadLine", { n: data.unread })));
    return box;
  }
  function statusMessage() { return dataMessage({ command: "overview" }, overviewBody); }
  // /pobierz: podglad z repozytorium, instalacja dopiero po kliknieciu (skill trafia do kazdej przyszlej rozmowy)
  function installBody(d) {
    const box = el("div", "body");
    box.appendChild(md(d.text || ""));
    if (!d.token) return box;
    const ask = el("div", "foot"), yes = el("button", "btn yes small", t("install")), no = el("button", "btn no small", t("no"));
    ask.appendChild(yes); ask.appendChild(no); box.appendChild(ask);
    no.addEventListener("click", () => ask.remove());
    yes.addEventListener("click", async () => {
      ask.remove();
      try { const result = await command({ command: "install", token: d.token, execute: true }); box.appendChild(md(result.text || "")); loadSkills(); addons.refresh(); }
      catch (error) { box.appendChild(el("div", "meta", error.message)); }
    });
    return box;
  }

  function cleanupRun() { return run({ command: "cleanup" }, t("working"), showData); }

  async function send(text) {
    text = text.trim();
    if ((!text && !pending.length) || busy || reading) return;
    closePalette();
    input.value = ""; autosize();
    if (!pending.length && text.startsWith("/") && await slash(text)) return;
    if (pendingCard) pendingCard.supersede();
    const files = pending.splice(0);
    renderTray();
    add("user", userBubble(text, files));
    const payload = { message: text };
    if (files.length) payload.attachments = files.map((f) => ({ name: f.name, mime: f.mime, data: f.data }));
    await run(payload);
  }

  // ---------------------------------------------------------------- zalaczniki
  // Pliki, zdjecia i zrzuty ekranu (spinacz, przeciagniecie, wklejenie) ida z wiadomoscia jako base64; backend
  // (core/attachments.py) rozpoznaje obraz / tekst / plik binarny. Limity takie same jak w backendzie.
  const MAX_FILE_MB = 10, MAX_TOTAL_MB = 20, MAX_FILES = 10;
  const pending = [];
  let reading = 0;
  const fmt = (key, vars) => Object.entries(vars || {}).reduce((text, [k, v]) => text.replace("{" + k + "}", v), t(key));
  function sizeLabel(bytes) { return bytes < 1048576 ? Math.max(1, Math.round(bytes / 1024)) + " kB" : (bytes / 1048576).toFixed(1) + " MB"; }
  function readBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  }
  async function addFiles(list) {
    for (const file of Array.from(list || [])) {
      if (pending.length >= MAX_FILES) { toast(t("attachment"), fmt("tooMany", { limit: MAX_FILES })); break; }
      if (file.size > MAX_FILE_MB * 1048576) { toast(t("attachment"), fmt("tooBig", { name: file.name, limit: MAX_FILE_MB })); continue; }
      const total = pending.reduce((sum, f) => sum + f.size, 0) + file.size;
      if (total > MAX_TOTAL_MB * 1048576) { toast(t("attachment"), fmt("tooMuch", { limit: MAX_TOTAL_MB })); break; }
      // Zrzut ekranu ze schowka nazywa sie zwykle "image.png" — nadajemy nazwe z data i godzina.
      const pasted = !file.name || file.name === "image.png";
      const name = pasted ? "screenshot-" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-") + ".png" : file.name;
      const image = /^image\/(png|jpeg|gif|webp)$/.test(file.type);
      reading++;
      try {
        const data = await readBase64(file);
        // Podglad jako data URL (jak obrazy od agenta) — bez blob: nie trzeba pamietac o zwalnianiu adresow.
        pending.push({ name, mime: file.type || "application/octet-stream", size: file.size, data,
                       url: image ? `data:${file.type};base64,${data}` : "" });
      } catch (error) {
        toast(t("attachment"), name + ": " + error);
      } finally { reading--; }
      renderTray();
    }
    input.focus();
  }
  function fileTile(file) {
    if (file.url) { const img = el("img"); img.src = file.url; img.alt = file.name; return img; }
    const ext = file.name.match(/\.([a-z0-9]{1,4})$/i);
    return el("span", "ext", ext ? ext[1] : "file");
  }
  function renderTray() {
    const tray = $("tray");
    tray.textContent = "";
    tray.hidden = !pending.length;
    pending.forEach((file, index) => {
      const item = el("div", "file"), meta = el("div", "meta"), remove = el("button", "x", "×");
      item.appendChild(fileTile(file));
      meta.appendChild(el("span", "", file.name)); meta.appendChild(el("small", "", sizeLabel(file.size)));
      item.appendChild(meta);
      remove.type = "button"; remove.title = t("remove"); remove.setAttribute("aria-label", t("remove") + " " + file.name);
      remove.addEventListener("click", () => { pending.splice(index, 1); renderTray(); input.focus(); });
      item.appendChild(remove);
      tray.appendChild(item);
    });
  }
  function userBubble(text, files) {
    if (!files.length) return text;
    const box = el("div");
    if (text) box.appendChild(el("div", "", text));
    const row = el("div", "files");
    files.forEach((file) => {
      if (file.url) {
        const img = el("img"); img.src = file.url; img.alt = file.name; img.title = file.name;
        img.addEventListener("click", () => { $("lightbox").firstElementChild.src = img.src; $("lightbox").hidden = false; });
        row.appendChild(img);
      } else row.appendChild(el("span", "name", file.name + " · " + sizeLabel(file.size)));
    });
    box.appendChild(row);
    return box;
  }
  $("attach").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (event) => { addFiles(event.target.files); event.target.value = ""; });
  input.addEventListener("paste", (event) => {
    const files = event.clipboardData && event.clipboardData.files;
    if (files && files.length) { event.preventDefault(); addFiles(files); }
  });
  let dragDepth = 0;
  const hasFiles = (event) => event.dataTransfer && Array.from(event.dataTransfer.types || []).includes("Files");
  document.addEventListener("dragenter", (event) => { if (!hasFiles(event)) return; dragDepth++; $("dropzone").hidden = false; });
  document.addEventListener("dragleave", (event) => {
    if (!hasFiles(event)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) $("dropzone").hidden = true;
  });
  document.addEventListener("dragover", (event) => { if (hasFiles(event)) event.preventDefault(); });
  document.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault(); dragDepth = 0; $("dropzone").hidden = true;
    addFiles(event.dataTransfer.files);
  });

  // ---------------------------------------------------------------- glosowki
  // Nagranie z mikrofonu -> WAV 16 kHz mono (przyjmuje go i Whisper, i Gemini) -> komenda `transcribe` -> wiadomosc.
  const MAX_RECORDING_S = 300;
  let recorder = null, recordTimer = 0;
  async function toggleMic() {
    if (recorder) { recorder.stop(); return; }
    if (busy) return;
    if (!navigator.mediaDevices || !window.MediaRecorder) { toast(t("mic"), t("micUnsupported")); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (error) { toast(t("mic"), fmt("micDenied", { error: error.message || error.name })); return; }
    const chunks = [], started = Date.now();
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((track) => track.stop());
      clearInterval(recordTimer);
      recorder = null;
      micState(false);
      setWorking("");
      if (chunks.length) await sendVoice(new Blob(chunks, { type: chunks[0].type }));
    };
    recorder.start();
    micState(true);
    const tick = () => {
      const seconds = Math.floor((Date.now() - started) / 1000);
      setWorking(fmt("recording", { time: Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0") }));
      if (seconds >= MAX_RECORDING_S && recorder) recorder.stop();
    };
    tick(); recordTimer = setInterval(tick, 500);
  }
  function micState(on) {
    const mic = $("mic");
    mic.classList.toggle("recording", on);
    mic.setAttribute("aria-pressed", String(on));
    mic.title = t(on ? "micStop" : "mic");
    $("send").disabled = on;
  }
  async function toWav(blob) {
    const Context = window.AudioContext || window.webkitAudioContext;
    const context = new Context();
    let decoded;
    try { decoded = await context.decodeAudioData(await blob.arrayBuffer()); } finally { context.close(); }
    const rate = 16000, frames = Math.max(1, Math.ceil(decoded.duration * rate));
    const offline = new OfflineAudioContext(1, frames, rate), source = offline.createBufferSource();
    source.buffer = decoded; source.connect(offline.destination); source.start();
    const samples = (await offline.startRendering()).getChannelData(0);
    const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
    const ascii = (at, text) => { for (let i = 0; i < text.length; i++) view.setUint8(at + i, text.charCodeAt(i)); };
    ascii(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); ascii(8, "WAVE"); ascii(12, "fmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); ascii(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, samples[i])) * 0x7fff, true);
    return new Blob([buffer], { type: "audio/wav" });
  }
  async function sendVoice(blob) {
    setWorking(t("transcribing"));
    let text = "";
    try {
      const wav = await toWav(blob);
      text = String((await command({ command: "transcribe", audio: await readBase64(wav), filename: "voice.wav" })).text || "").trim();
    } catch (error) {
      setWorking("");
      add("agent error", md(t("errorPrefix") + ": " + stripTags(error.message || String(error))));
      return;
    }
    setWorking("");
    if (!text) { add("note", t("noSpeech")); return; }
    // Tekst trafia do agenta od razu (jak glosowka w Telegramie); to, co bylo juz wpisane, idzie razem z nim.
    await send((input.value.trim() ? input.value.trim() + " " : "") + text);
  }
  $("mic").addEventListener("click", toggleMic);
  function autosize() { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; }
  input.addEventListener("input", () => { autosize(); updatePalette(); });
  input.addEventListener("keydown", (event) => {
    if (paletteKey(event)) return;
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(input.value); }
  });
  input.addEventListener("blur", () => setTimeout(closePalette, 140));
  $("composer").addEventListener("submit", (event) => { event.preventDefault(); send(input.value); });

  function plain(text) {
    const body = el("div", "body"), pre = el("pre");
    pre.appendChild(el("code", "", text || ""));
    body.appendChild(pre);
    return body;
  }
  // Audyt, a pod nim raport podatnosci (Markdown) — kazdy pakiet z opisem, co grozi.
  function auditBody(d) {
    const box = listing(d.text);
    if (d.vulns_view && (d.vulns_view.groups || []).length) box.appendChild(vx.report(d.vulns_view));
    else if (d.vulns) { box.appendChild(el("h3", "", t("vulnsTitle"))); box.appendChild(md(String(d.vulns))); }
    if ((d.findings || []).length) {
      // wszystkie poprawki po kolei (/audyt napraw): agent pyta o kazda z osobna, pominiete wypisuje na koncu
      const foot = el("div", "foot"), fix = el("button", "btn yes small", t("auditFixAll"));
      foot.appendChild(fix); box.appendChild(foot);
      fix.addEventListener("click", () => { foot.remove(); auditFixAll("fix"); });
    }
    return box;
  }
  const AUDIT_FIX = /^(napraw|popraw|fix|repair)\b/i;      // /audyt napraw | /audit fix (serwer: handlers/audit.FIX_ALL_WORDS)
  function auditFixAll(args) { return run({ command: "audit", args }, t("working")); }
  // Zestawienie od backendu (zmiany, zdrowie, koszt, audyt...) jako czytelna lista: linia zakonczona ":" to naglowek,
  // "- " to pozycja, wciecie 4+ spacji to szczegol (np. roznica) czcionka o stalej szerokosci, #ab12cd — identyfikator.
  function listing(text, title) {
    const box = el("div", "body listing");
    if (title) box.appendChild(el("div", "lh", title));
    const withIds = (line, node) => {
      const match = line.match(/^(.*?)(#[0-9a-f]{6,10})\b(.*)$/);
      if (!match) { node.appendChild(document.createTextNode(line)); return node; }
      node.appendChild(document.createTextNode(match[1])); node.appendChild(el("code", "", match[2])); node.appendChild(document.createTextNode(match[3]));
      return node;
    };
    String(text || "").replace(/\r/g, "").split("\n").forEach((raw) => {
      const line = raw.trim(), indent = raw.length - raw.trimStart().length;
      if (!line) return;
      if (indent >= 4) box.appendChild(el("div", "ld", line));
      else if (/^[-•] /.test(line)) box.appendChild(withIds(line.slice(2), el("div", "li")));
      else if (/^\d+\. /.test(line) && indent === 0) box.appendChild(el("div", "lh", line));
      else if (line.endsWith(":") && !line.startsWith("#")) box.appendChild(el("div", "lh", line));
      else if (indent >= 2 || line.startsWith("#")) box.appendChild(withIds(line, el("div", "li")));
      else box.appendChild(withIds(line, el("div", "lp")));
    });
    if (box.children.length === (title ? 1 : 0)) box.appendChild(el("div", "lp", t("emptyList")));
    return box;
  }
  function digestBody(data) {
    const lines = ["**" + (data.title || t("report")) + "**"];
    (data.sections || []).forEach((section) => { lines.push("", "**" + section.title + "**"); (section.lines || []).forEach((l) => lines.push("- " + l)); });
    return md(lines.join("\n"));
  }
  async function dataMessage(payload, build) {
    if (busy) return;
    busy = true; setWorking(t("working"));
    try {
      let data = null, error = "";
      await request(payload, (frame) => {
        if (frame.attachment) showAttachment(frame.attachment);
        if (frame.data !== undefined) data = frame.data;
        if (frame.status === "error") error = frame.response;
      });
      if (data) add("agent", build(data)); else add("agent error", md(stripTags(error) || t("errorPrefix")));
    } catch (error) { add("agent error", md(t("errorPrefix") + ": " + error.message)); }
    finally { busy = false; setWorking(""); }
  }

  // ---------------------------------------------------------------- schemat
  let follow = true, hinted = false;
  const activities = new Map();      // id -> { event, steps, row }
  const pastActions = [];            // zakonczone dzialania (do szczegolow wezla)
  const graph = window.PipeGraph.create({
    svg: $("graph"), t,
    onUserMove: () => setFollow(false, true),
    onOpen: (node) => { closeDetail(); graph.show(node.opens); },
    onSelect: (node) => (node ? openDetail(node) : closeDetail()),
    onView: (viewId) => renderCrumbs(viewId),
  });

  function setFollow(on, byUser) {
    if (follow === on) return;
    follow = on;
    $("follow").classList.toggle("on", on);
    $("follow").setAttribute("aria-pressed", String(on));
    $("follow-label").textContent = on ? t("follow") : t("followOff");
    $("follow").title = $("follow-label").textContent; $("follow").setAttribute("aria-label", $("follow-label").textContent);   // telefon: sama ikona
    if (!on && byUser && !hinted && activities.size) { hinted = true; toast(t("followOff"), t("followHint")); }
    if (on) followAgent();
  }
  $("follow").addEventListener("click", () => setFollow(!follow));
  $("fit").addEventListener("click", () => graph.fit());
  $("refresh").addEventListener("click", () => loadGraph(false));

  function renderCrumbs(viewId) {
    const data = graph.data, crumbs = $("crumbs");
    crumbs.textContent = "";
    const chain = [];
    for (let id = viewId; id && data.views[id]; id = data.views[id].parent) chain.unshift(id);
    if (data.root === "host" && chain[0] === "fleet") chain.shift();
    chain.forEach((id, index) => {
      if (index) crumbs.appendChild(el("i", "", "›"));
      const button = el("button", id === viewId ? "here" : "", data.views[id].title);
      if (id !== viewId) button.addEventListener("click", () => { setFollow(false, true); closeDetail(); graph.show(id); });
      crumbs.appendChild(button);
    });
  }

  let graphTimer = 0, graphLoading = false;
  async function loadGraph(quiet) {
    if (graphLoading) return;
    graphLoading = true;
    $("refresh").classList.add("spin");
    if (!graph.data) { $("map-empty").hidden = false; $("map-empty").textContent = t("loadingMap"); }
    try {
      const data = await command({ command: "graph" });
      graph.setData(data);
      $("map-empty").hidden = true;
      $("server-name").textContent = data.hostname || config.server || "";
      pushStates();
      if (!quiet && (data.notes || []).length) toast(t("warning"), data.notes.join(" "));
    } catch (error) {
      if (!graph.data) { $("map-empty").hidden = false; $("map-empty").textContent = t("mapEmpty") + " " + error.message; }
    } finally {
      graphLoading = false;
      $("refresh").classList.remove("spin");
      clearTimeout(graphTimer);
      graphTimer = setTimeout(() => { if (!document.hidden && !busy) loadGraph(true); }, 60000);
    }
  }

  function pushStates() {
    const states = new Map();
    activities.forEach(({ event, lingering }) => {
      const state = event.phase === "wait" ? "waiting" : event.phase === "start" || lingering ? "active" : null;
      if (state) event.nodes.forEach((id) => { if (state === "active" || !states.has(id)) states.set(id, state); });
    });
    graph.setStates(states);
    $("map").dataset.busy = states.get("host") && graph.view === "host" ? states.get("host") : "";
  }
  // Sledzenie bez szarpania: po zmianie widoku zostajemy w nim co najmniej DWELL ms, nawet gdy agent
  // w tym czasie zdazy zrobic kilka szybkich krokow gdzie indziej — wtedy przechodzimy od razu do ostatniego.
  const DWELL = 1500, LINGER = 950;
  let lastMove = 0, followTimer = 0;
  async function followAgent() {
    if (!follow || !graph.data) return;
    const live = [...activities.values()].reverse().find((a) => a.event.phase !== "end" || a.lingering);
    if (!live) return;
    const id = live.event.nodes[0];
    const view = graph.deepestView(id);
    if (view && view !== graph.view) {
      const wait = lastMove + DWELL - performance.now();
      if (wait > 0) { clearTimeout(followTimer); followTimer = setTimeout(followAgent, wait + 20); return; }
      closeDetail();
      lastMove = performance.now();
      if (!(await graph.show(view))) { clearTimeout(followTimer); followTimer = setTimeout(followAgent, 300); return; }
    }
    const local = graph.inView(id, graph.view);
    if (local && local !== "host") graph.focus(local);
  }

  async function onActivity(event) {
    chatStep(event);
    let item = activities.get(event.id);
    if (!item) { item = { event, steps: [], row: null, started: performance.now() }; activities.set(event.id, item); }
    if (event.phase === "start") item.started = performance.now();
    item.event = event;
    if (event.phase === "end") {
      if (event.output) item.steps.push(...String(event.output).split("\n"));   // wycinek wyniku na osi czasu
      // Szybkie kroki (kilka ms) bylyby niewidoczne — wezel zostaje podswietlony przez chwile, potem blysk wyniku.
      const finish = () => {
        item.lingering = false;
        if (activities.get(event.id) === item) activities.delete(event.id);
        renderActivity(item);
        if (event.ok !== null) event.nodes.forEach((id) => graph.flash(id, event.ok));
        pastActions.unshift({ event, steps: item.steps.slice(), at: new Date() });
        pastActions.splice(60);
        pushStates(); refreshDetail();
      };
      const rest = LINGER - (performance.now() - item.started);
      if (rest > 0 && event.ok !== null) { item.lingering = true; pushStates(); setTimeout(finish, rest); } else finish();
      return event.entry || "";
    }
    renderActivity(item);
    pushStates();
    setWorking(event.phase === "wait" ? "" : event.label);
    if (currentTab !== "map") $("map-live").hidden = false;     // na schemacie widac, gdzie agent wlasnie pracuje
    await followAgent();
    refreshDetail();
    return "";
  }
  function activityStep(event) {
    // postep bezpiecznika i workerow dopisujemy do trwajacego dzialania
    const running = [...activities.values()].reverse().find((a) => a.event.phase === "start");
    if (!running) return;
    const source = String(event.source || "");
    running.steps.push((source.startsWith("worker:") ? source.slice(7) + ": " : "") + event.text);
    running.steps.splice(0, Math.max(0, running.steps.length - 6));
    renderActivity(running);
    if (source.startsWith("worker:")) {
      const target = running.event.workers && running.event.workers[source.slice(7)];
      if (target) { workerLog[target] = (workerLog[target] || []).concat(event.text).slice(-12); refreshDetail(); }
    }
  }
  const workerLog = {};
  function settleActivities() {
    // koniec tury: nic nie moze zostac w stanie "trwa" (np. po bledzie polaczenia); oczekujace na zgode zostaja
    activities.forEach((item, id) => {
      if (item.event.phase === "start" && !item.lingering) { item.event = { ...item.event, phase: "end", ok: null }; renderActivity(item); activities.delete(id); }
    });
    pushStates();
  }

  const timeline = $("timeline");
  timeline.dataset.empty = t("timelineEmpty");
  function renderActivity(item) {
    const { event } = item;
    if (!item.row) {
      item.row = el("div", "act");
      item.row.appendChild(el("span", "at", new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })));
      item.row.appendChild(el("span", "mark"));
      item.row.appendChild(el("span", "what"));
      item.row.appendChild(el("span", "where"));
      item.row.appendChild(el("span", "steps"));
      item.row.addEventListener("click", () => {
        setFollow(false, true);
        const id = item.event.nodes[0], view = graph.deepestView(id);
        const go = view && view !== graph.view ? graph.show(view) : Promise.resolve();
        go.then(() => { const local = graph.inView(id, graph.view); if (local && local !== "host") { graph.focus(local); graph.select(local); const n = graph.node(graph.view, local); if (n) openDetail(n); } });
      });
      timeline.insertBefore(item.row, timeline.firstChild);
      while (timeline.children.length > 40) timeline.lastChild.remove();
    }
    const mark = item.row.children[1];
    mark.className = "mark " + (event.phase === "start" || item.lingering ? "run" : event.phase === "wait" ? "wait" : event.ok === true ? "ok" : event.ok === false ? "fail" : "skip");
    const what = item.row.children[2];
    what.textContent = "";
    what.appendChild(["execute_command", "remote_exec", "git_command"].includes(event.tool) ? el("code", "", event.label) : document.createTextNode(event.label));
    what.title = event.label;
    item.row.children[3].textContent = event.nodes.map((id) => graph.label(id)).slice(0, 2).join(", ");
    const steps = item.row.children[4];
    steps.textContent = "";
    item.steps.slice(-3).forEach((step) => steps.appendChild(el("span", "", "· " + step)));
  }

  // szczegoly wezla
  const detail = $("detail");
  let detailNode = null;
  function closeDetail() { detail.hidden = true; detailNode = null; graph.select(null); }
  function refreshDetail() { if (detailNode) openDetail(detailNode, true); }
  function touches(event, node) { return event.nodes.some((id) => graph.inView(id, graph.view) === node.id); }
  function openDetail(node, keep) {
    detailNode = node;
    detail.textContent = "";
    const close = el("button", "icon close", "×");
    close.setAttribute("aria-label", t("close"));
    close.addEventListener("click", closeDetail);
    detail.appendChild(close);
    detail.appendChild(el("h3", "", node.label));
    detail.appendChild(el("div", "kind", t("k_" + node.kind) + (node.sub ? " · " + node.sub : "")));
    const meta = node.meta || {}, dl = el("dl");
    const row = (key, value) => { if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
      dl.appendChild(el("dt", "", t("m_" + key))); dl.appendChild(el("dd", "", Array.isArray(value) ? value.join(", ") : String(value))); };
    row("status", meta.status); row("image", meta.image); row("ports", meta.ports); row("service", meta.service);
    row("workdir", meta.workdir); row("path", meta.path); row("port", meta.port); row("type", meta.type); row("namespace", meta.namespace);
    if (meta.public !== undefined && typeof meta.public === "boolean") row("public", meta.public ? t("yesWord") : t("noWord"));
    if (meta.restarts) row("restarts", meta.restarts);
    if (meta.containers && Array.isArray(meta.containers)) row("containers", meta.containers);
    if (dl.children.length) detail.appendChild(dl);
    const section = (title, rows) => { if (!rows.length) return; detail.appendChild(el("h4", "", title)); rows.forEach((text) => detail.appendChild(el("div", "row", text))); };
    section(t("alertsHere"), (node.alerts || []).map((a) => a.title));
    section(t("routes"), (meta.routes || []).map((r) => (r.domains.join(", ") || "*") + " → " + r.upstream));
    section(t("services"), (meta.services || []).slice(0, 24));
    const live = [...activities.values()].filter((a) => touches(a.event, node));
    section(t("nowHere"), live.filter((a) => a.event.phase === "start").flatMap((a) => [a.event.label, ...a.steps.slice(-4).map((s) => "· " + s)]));
    section(t("waitingHere"), live.filter((a) => a.event.phase === "wait").map((a) => a.event.label));
    const target = meta.target && workerLog[meta.target];
    if (target) section(t("worker"), target.slice(-8));
    const past = pastActions.filter((h) => touches(h.event, node)).slice(0, 8)
      .map((h) => `${h.at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} ${h.event.ok === false ? "✕" : "✓"} ${h.event.label}`);
    if (past.length) section(t("recent"), past); else if (!live.length) { detail.appendChild(el("h4", "", t("recent"))); detail.appendChild(el("div", "row", t("nothingHere"))); }
    detail.hidden = false;
    if (!keep) {
      detail.style.animation = "none"; void detail.offsetWidth; detail.style.animation = "";
      // wezel nie moze zostac pod panelem: na szerokim ekranie panel jest z prawej, na telefonie wysuwa sie z dolu
      const sheet = matchMedia("(max-width: 560px)").matches;
      graph.focus(node.id, 420, sheet ? 0 : detail.offsetWidth + 20, sheet ? detail.offsetHeight + 16 : 0);
    }
  }

  // ---------------------------------------------------------------- zmiany
  const changesList = $("changes");
  let unseenChanges = 0;
  function statusTag(status) { return el("span", "tag " + ({ added: "add", deleted: "del" }[status] || ""), t("st_" + status)); }
  function changeBody(data) {
    const box = el("div");
    const files = (data.files || []).filter((f) => f.diff || f.note || f.status !== "unchanged");
    files.forEach((file) => {
      if (file.diff) {
        const block = diffBlock(file.diff.split("\n"), file.path);
        block.querySelector(".file").appendChild(statusTag(file.status));
        box.appendChild(block);
      } else {
        const line = el("div", "meta");
        line.appendChild(document.createTextNode(file.path + " — "));
        line.appendChild(document.createTextNode(file.note || t("st_" + file.status)));
        box.appendChild(line);
      }
    });
    if (!files.length) box.appendChild(el("div", "meta", t("noFileDiff")));
    if ((data.inverse || []).length) box.appendChild(el("div", "cmd", t("inverse") + ": " + data.inverse.join("; ")));
    if ((data.notes || []).length) box.appendChild(el("div", "meta", t("notes") + ": " + data.notes.join("; ")));
    return box;
  }
  async function showChange(entryId) {
    // po wykonaniu zmiany: roznica od razu w rozmowie
    try {
      const data = await command({ command: "journal_changes", id: entryId });
      if (!(data.files || []).some((f) => f.diff)) return;
      const body = el("div", "body");
      body.appendChild(el("div", "caption", t("changes") + " #" + data.id));
      body.appendChild(changeBody(data));
      add("agent", body);
      if ($("tab-changes").hidden) { unseenChanges++; badge("changes-badge", unseenChanges); }
    } catch (_) { /* brak wpisu — nic nie pokazujemy */ }
  }
  async function loadChanges() {
    try {
      const entries = (await command({ command: "journal" })).entries || [];
      renderList(changesList, entries, () => {
        if (!entries.length) { changesList.appendChild(el("div", "empty", t("noChanges"))); return; }
        entries.forEach((entry) => changesList.appendChild(changeCard(entry)));
      });
    } catch (error) { renderList(changesList, { error: error.message }, () => changesList.appendChild(el("div", "empty", error.message))); }
  }
  function toolLabel(name) { const label = t("tool_" + name); return label === "tool_" + name ? name : label; }
  function changeCard(entry) {
    const card = el("div", "card-item");
    card.dataset.key = "change:" + entry.id;
    const head = el("div", "head");
    head.appendChild(el("b", "id", "#" + entry.id));
    // "wykonano" przy kazdym wpisie to szum — znacznik tylko, gdy stan jest inny niz zwykly
    if (entry.status && entry.status !== "done") {
      const label = t("st_" + entry.status);
      head.appendChild(el("span", "tag " + ({ failed: "del", restored: "warn", rolled_back: "warn", aborted: "warn" }[entry.status] || "add"),
        label === "st_" + entry.status ? entry.status : label));
    }
    // podsumowanie z dziennika: "<data> <godzina> [stan] narzedzie: co" — stan jest juz w znaczniku
    const summary = entry.summary.replace(/^#\w+\s*/, ""), parts = summary.match(/^(\S+ \S+) \[[^\]]*\] ([\w-]+): ([\s\S]*)$/);
    if (parts) head.appendChild(el("span", "meta when", parts[1] + " · " + toolLabel(parts[2])));
    card.appendChild(head);
    card.appendChild(el("div", "cmd", parts ? parts[3] : summary));
    const holder = el("div"); card.appendChild(holder);
    const foot = el("div", "foot");
    const toggle = el("button", "btn no small", t("showDiff"));
    toggle.addEventListener("click", async () => {
      if (holder.children.length) { holder.textContent = ""; toggle.textContent = t("showDiff"); return; }
      toggle.textContent = "…";
      try { holder.appendChild(changeBody(await command({ command: "journal_changes", id: entry.id }))); toggle.textContent = t("hideDiff"); }
      catch (error) { holder.appendChild(el("div", "meta", error.message)); toggle.textContent = t("showDiff"); }
    });
    foot.appendChild(toggle);
    if (entry.undoable) {
      const undo = el("button", "btn no small", t("undo"));
      undo.addEventListener("click", async () => {
        holder.textContent = "";
        try {
          const preview = await command({ command: "undo", id: entry.id });
          holder.appendChild(md(preview.preview || ""));
          if (!preview.undoable) return;
          const ask = el("div", "foot"), yes = el("button", "btn yes small", t("undoAsk")), no = el("button", "btn no small", t("no"));
          ask.appendChild(yes); ask.appendChild(no); holder.appendChild(ask);
          no.addEventListener("click", () => { holder.textContent = ""; });
          yes.addEventListener("click", async () => {
            ask.remove();
            try { const result = await command({ command: "undo", id: entry.id, execute: true }); toast(t("undoDone") + " #" + entry.id, result.text || ""); }
            catch (error) { toast(t("errorPrefix"), error.message); }
            loadChanges(); loadGraph(true);
          });
        } catch (error) { holder.appendChild(el("div", "meta", error.message)); }
      });
      foot.appendChild(undo);
    }
    card.appendChild(foot);
    return card;
  }

  // Podatnosci i latki (bez LLM) — vulns.js: raport w kartach, latanie od razu z krokami bezpiecznika na zywo, potem
  // wynik i swiezy stan. Serwer sam wie, co zalatac — wysylamy tylko zakres.
  const vx = window.PipeVulns.create({
    el, icon, t, fmt, request, add, dataMessage, setWorking,
    isBusy: () => busy, setBusy: (value) => { busy = value; },
    onPatched: () => { loadChanges(); home.refresh(true); loadGraph(true); },
  });

  // ---------------------------------------------------------------- pulpit i skrzynka (home.js)
  // Pipe pisze pierwszy: alerty, podpowiedzi, raporty i ustalenia z badan trafiaja do skrzynki na pulpicie (z przyciskami
  // akcji zbudowanymi w backendzie). Wyskakujace powiadomienie tylko dla wiadomosci z `push` (poziom, cisza nocna, limit).
  function badge(id, count) { const node = $(id); node.hidden = !count; node.textContent = count > 99 ? "99+" : String(count); }
  const home = window.PipeHome.create({
    el, md, t, fmt, command, toast,
    onAction: (item, action) => feedAction(item, action),
    onAsk: (text) => { switchPane("chat"); send(text); },
    askRepo: () => askRepo(),
    showText: (title, text) => {
      switchPane("chat");
      const body = el("div", "body");
      body.appendChild(el("div", "caption", title));
      body.appendChild(plain(text).firstChild);
      add("agent", body);
    },
    onUnread: (count) => { badge("inbox-badge", count); badge("home-badge", count); },
  });
  async function feedAction(item, action) {
    if (busy) { toast(t("working"), t("waitTurn")); return; }
    switchPane("chat");
    if (pendingCard) pendingCard.supersede();
    add("user", action.label + " — " + item.title);
    if (action.kind === "command" && action.command === "patch") { await vx.patchRun((action.args || {}).scope || ""); return; }
    await run({ command: "feed_act", id: item.id, action: action.index }, t("working"), showData);
  }
  function openInbox() {
    switchTab("home");
    home.unfold("inbox");
    requestAnimationFrame(() => { const box = $("home-inbox"); if (box) box.scrollIntoView({ behavior: "smooth", block: "start" }); });
    setTimeout(() => home.markSeen(), 1500);
  }
  function eventTitle(event) {
    switch (event.type) {
      case "alert": return (event.state === "resolved" ? t("resolved") + " — " : "") + event.title;
      case "reminder": return (event.kind === "task" ? t("task") : t("reminder")) + ": " + event.text;
      case "routine": return t("routine") + " " + event.name + " — " + event.status;
      case "digest": case "welcome": return event.title || t("report");
      case "investigation": return t("investigation") + " — " + (event.title || "");
      case "approval": return t("approval") + ": " + visible(event.command).replace(/\n/g, " ⏎ ");
      case "insight": case "notice": case "login": return event.title || "";
      default: return event.type;
    }
  }
  function eventText(event) {
    if (event.type === "reminder") return event.report ? String(event.report).slice(0, 160) : "";
    return String(event.detail || event.text || event.report || "").replace(/[*_`#]/g, "").slice(0, 160);
  }
  // Zdarzenia z historii backendu (po ponownym polaczeniu) nie wyskakuja drugi raz.
  const seenEvents = new Set();
  const eventKey = (event) => [event.type, event.at, event.id, event.key, event.title, event.text, event.name, event.feed_id].join("|");
  let subscribedOnce = false;
  function onLiveEvent(event) {
    if (!event || event.type === "subscribed") {
      setLink(true);
      if (subscribedOnce) { home.refresh(true); loadProviders(false); }     // po zerwaniu polaczenia: co nas ominelo
      subscribedOnce = true;
      return;
    }
    if (event.type === "error") { setLink(false, event.text); return; }
    if (event.type === "language") {      // jezyk zmieniony z innego kanalu (CLI, Telegram, druga karta)
      if (event.lang !== window.PipeI18n.lang) {
        // nic nie trwa i nic nie jest wpisane — odswiez od razu; w innym razie tylko dymek, zeby nie zgubic pracy
        const idle = !busy && !pendingCard && !input.value.trim() && !pending.length;
        if (idle) reloadInLanguage("");
        else toast(t("languageChanged"), t("languageReload"), () => reloadInLanguage(""));
      }
      return;
    }
    if (event.type === "view") {          // widok zmieniony z innego kanalu albo karty
      if (event.view !== view) { applyView(event.view); toast(t("viewChanged"), t("view_" + view)); }
      return;
    }
    const key = eventKey(event);
    if (seenEvents.has(key)) return;
    seenEvents.add(key);
    home.onEvent(event);
    if (event.type === "alert") loadGraph(true);
    if (event.push === false) return;                 // w skrzynce, bez powiadomienia (cisza nocna, poziom, limit)
    toast(eventTitle(event), eventText(event), () => (event.type === "approval" ? HANDLERS.zgody("") : openInbox()));
  }
  function connectEvents() {
    if (config.events === "poll") { pollEvents(); return; }        // tunel Cloudflare nie przepuszcza SSE
    const source = new EventSource("/api/events");
    let opened = false, failures = 0;
    source.onopen = () => { opened = true; };
    source.onmessage = (message) => { try { onLiveEvent(JSON.parse(message.data)); } catch (_) { /* niepelna ramka */ } };
    source.onerror = () => {
      setLink(false, t("reconnecting"));
      // SSE nigdy nie ruszylo (proxy je blokuje) — odpytywanie zamiast strumienia
      if (!opened && ++failures >= 3) { source.close(); pollEvents(); }
    };
    // Pipe wystawiony publicznie: odwolane urzadzenie wraca do strony prosby o dostep
    source.addEventListener("down", (message) => { if (config.public && message.data === '"revoked"') location.reload(); });
  }
  async function pollEvents() {
    for (;;) {
      try {
        const response = await fetch("/api/poll", { cache: "no-store" });
        if (response.status === 401 && config.public) { location.reload(); return; }
        if (!response.ok) throw new Error("HTTP " + response.status);
        ((await response.json()).events || []).forEach((event) => onLiveEvent(event));
      } catch (_) {
        setLink(false, t("reconnecting"));
        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
    }
  }

  // "Uruchom z GitHuba": adres repozytorium -> zwykla wiadomosc do agenta (klonuje, rozpoznaje, uruchamia w warsztacie)
  const ask = $("ask");
  function askRepo() {
    const card = ask.querySelector(".sheet-card");
    card.textContent = "";
    const close = el("button", "icon close", "×");
    close.type = "button"; close.setAttribute("aria-label", t("close"));
    close.addEventListener("click", closeAsk);
    card.appendChild(close);
    card.appendChild(el("h2", "", t("p_repoTitle")));
    card.appendChild(el("p", "lead", t("p_repoLead")));
    const form = el("form", "provider-form");
    form.noValidate = true;
    const field = el("div", "field"), url = el("input");
    url.type = "url"; url.placeholder = "https://github.com/…"; url.autocomplete = "off"; url.spellcheck = false;
    url.setAttribute("aria-label", t("p_repoUrl"));
    field.appendChild(url);
    form.appendChild(field);
    const extra = el("input");
    extra.type = "text"; extra.placeholder = t("p_repoExtra"); extra.setAttribute("aria-label", t("p_repoExtra"));
    const field2 = el("div", "field");
    field2.appendChild(extra);
    form.appendChild(field2);
    const foot = el("div", "sheet-foot"), go = el("button", "btn yes", t("p_repoGo"));
    go.type = "submit";
    foot.appendChild(el("span", "hint", t("p_repoHint"))); foot.appendChild(el("div", "spacer")); foot.appendChild(go);
    form.appendChild(foot);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const value = url.value.trim();
      if (!/^(https:\/\/|git@)\S+$/.test(value)) { url.focus(); field.classList.add("bad"); return; }
      closeAsk();
      switchPane("chat");
      send(fmt("p_cloneMsg", { url: value }) + (extra.value.trim() ? " " + extra.value.trim() : ""));
    });
    card.appendChild(form);
    ask.classList.remove("out"); ask.hidden = false;
    requestAnimationFrame(() => url.focus());
  }
  function closeAsk() {
    if (ask.hidden) return;
    ask.classList.add("out");
    setTimeout(() => { ask.hidden = true; ask.classList.remove("out"); }, 180);
  }
  ask.addEventListener("mousedown", (event) => { if (event.target === ask) closeAsk(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeAsk(); });

  // ---------------------------------------------------------------- skille
  // Lista skilli jako wiadomosc w rozmowie (/skille) — z przyciskiem uruchomienia i podgladem tresci.
  let skills = [];
  async function loadSkills() {
    try { skills = (await command({ command: "list_skills" })).skills || []; } catch (_) { /* podpowiedzi to wygoda */ }
  }
  function runSkill(skill, args) {
    if (busy) return;
    switchPane("chat");
    if (pendingCard) pendingCard.supersede();
    add("user", "/" + (skill.command || skill.name) + (args ? " " + args : ""));
    run({ command: "run_skill", name: skill.name, args: args || "" }, t("runningSkill") + " " + skill.name + "…");
  }
  async function showSkills() {
    await loadSkills();
    if (!skills.length) { add("agent", md(t("noSkills"))); return; }
    const list = el("div", "skill-list");
    list.appendChild(el("div", "caption", t("skills")));
    skills.forEach((skill) => {
      const card = el("div", "card-item skill settled");
      const head = el("div", "head");
      head.appendChild(el("b", "", skill.name));
      if (skill.command) head.appendChild(el("span", "cmd-chip", "/" + skill.command));
      card.appendChild(head);
      card.appendChild(el("div", "desc", skill.description || ""));
      const fold = el("div", "fold"), inner = el("div");
      fold.appendChild(inner); card.appendChild(fold);
      const foot = el("div", "foot");
      const go = el("button", "btn run small", t("runSkill"));
      go.addEventListener("click", () => runSkill(skill, ""));
      const peek = el("button", "btn no small", t("showSkill"));
      peek.addEventListener("click", async () => {
        if (fold.classList.contains("open")) { fold.classList.remove("open"); peek.textContent = t("showSkill"); return; }
        if (!inner.children.length) {
          try { inner.appendChild(md((await command({ command: "skill", name: skill.name })).content || "")); }
          catch (error) { inner.appendChild(el("div", "body", error.message)); }
        }
        requestAnimationFrame(() => fold.classList.add("open"));
        peek.textContent = t("hideDiff");
      });
      foot.appendChild(go); foot.appendChild(peek);
      card.appendChild(foot);
      list.appendChild(card);
    });
    add("agent", list);
  }

  // ---------------------------------------------------------------- providerzy LLM
  // Stan z backendu: { providers, active, chosen, can_edit } — klucze nigdy tu nie trafiaja.
  let llm = null;
  const pill = $("model-pill"), menu = $("model-menu"), menuList = $("model-menu-list"), menuGlow = $("model-menu-glow");
  function applyProviders(data) {
    const changed = llm && (llm.active.id !== data.active.id || llm.active.model !== data.active.model);
    llm = data;
    $("model-pill-badge").replaceChildren(providerBadge(data.active, true));
    $("model-pill-name").textContent = data.active.name;
    $("model-pill-model").textContent = data.active.model;
    pill.title = t("providerNow") + " " + data.active.name + " · " + data.active.model;
    pill.hidden = false;
    if (changed) { pill.classList.remove("swapped"); void pill.offsetWidth; pill.classList.add("swapped"); }
    return changed;
  }
  async function loadProviders(first) {
    try { applyProviders(await command({ command: "providers" })); } catch (_) { return; }   // starszy backend: bez przelacznika
    if (first && !llm.chosen && llm.can_edit) openSetup(true);
  }
  // Znaczek providera: jego logo (static/providers/<id>.svg) — wylacznie po to, zeby wskazac, z czyimi modelami
  // Pipe sie laczy; patrz static/providers/NOTICE.md. Wlasny provider albo brak pliku: monogram w kolorze z id.
  const LOGOS = new Set(["gemini", "openai", "anthropic", "openrouter", "groq", "deepseek", "mistral", "xai", "zai", "kimi",
    "together", "cerebras", "fireworks", "ollama"]);
  function monogram(badge, provider) {
    const id = String(provider.id || ""), name = String(provider.name || id || "?");
    let hash = 7;
    for (const ch of id || name) hash = (hash * 31 + ch.charCodeAt(0)) % 9973;
    badge.classList.remove("logo");
    badge.textContent = name.trim().charAt(0).toUpperCase();
    badge.style.setProperty("--hue", String(168 + (hash % 13) * 10));       // od morskiego po fiolet — w tonacji strony
  }
  function providerBadge(provider, small) {
    const badge = el("span", "pbadge" + (small ? " small" : ""));
    badge.setAttribute("aria-hidden", "true");
    if (!LOGOS.has(provider.id)) { monogram(badge, provider); return badge; }
    const image = el("img");
    image.alt = ""; image.decoding = "async"; image.draggable = false;
    image.addEventListener("error", () => monogram(badge, provider));
    image.src = "/static/providers/" + provider.id + ".svg";
    badge.classList.add("logo");
    badge.appendChild(image);
    return badge;
  }
  function announceProvider() {
    const text = t("switchedTo") + " " + llm.active.name + " · " + llm.active.model;
    if (messages.querySelector(".welcome")) toast(llm.active.name, text); else add("note", text);
  }

  // przelacznik w rozmowie: gotowi providerzy (z kluczem) + wejscie do ekranu wyboru
  let menuOpen = false, menuIndex = 0, menuItems = [];
  function openMenu() {
    if (!llm || menuOpen) return;
    closePalette();
    menuList.textContent = "";
    menuList.appendChild(el("div", "palette-group", t("providers")));
    menuItems = llm.providers.filter((p) => p.ready).map((provider) => ({ provider }));
    if (llm.can_edit) menuItems.push({ manage: true });
    menuItems.forEach((item, index) => {
      const row = el("button", "palette-item model-item" + (item.manage ? " manage" : ""));
      row.type = "button"; row.dataset.index = String(index); row.setAttribute("role", "option");
      const name = el("span", "name", item.manage ? "+" : "");
      if (!item.manage) { name.appendChild(providerBadge(item.provider, true)); name.appendChild(document.createTextNode(item.provider.name)); }
      row.appendChild(name);
      row.appendChild(el("span", "desc", item.manage ? t("manageProviders") : item.provider.model));
      row.appendChild(el("span", "hint", !item.manage && item.provider.active ? "✓" : ""));
      if (!item.manage) row.title = t(item.provider.active ? "changeModel" : "pickModel");
      row.addEventListener("click", () => pickMenu(index));
      row.addEventListener("mousemove", () => { if (menuIndex !== index) { menuIndex = index; moveMenuGlow(); } });
      menuList.appendChild(row);
    });
    menuIndex = Math.max(0, menuItems.findIndex((item) => item.provider && item.provider.active));
    menu.style.bottom = (pill.offsetParent.clientHeight - pill.offsetTop + 8) + "px";
    menu.classList.remove("out"); menu.hidden = false; menuOpen = true;
    pill.setAttribute("aria-expanded", "true");
    menuGlow.style.transition = "none"; moveMenuGlow();
    requestAnimationFrame(() => { menuGlow.style.transition = ""; });
  }
  function moveMenuGlow() {
    const row = menuList.querySelector(`.palette-item[data-index="${menuIndex}"]`);
    menuList.querySelectorAll(".palette-item").forEach((node) => node.setAttribute("aria-selected", String(node === row)));
    if (!row) { menuGlow.style.opacity = "0"; return; }
    menuGlow.style.opacity = "1";
    menuGlow.style.height = row.offsetHeight + "px";
    menuGlow.style.transform = `translateY(${row.offsetTop + menuList.offsetTop}px)`;
  }
  function closeMenu() {
    if (!menuOpen) return;
    menuOpen = false;
    pill.setAttribute("aria-expanded", "false");
    menu.classList.add("out");
    setTimeout(() => { if (!menuOpen) { menu.hidden = true; menu.classList.remove("out"); } }, 140);
  }
  function pickMenu(index) {
    const item = menuItems[index];
    closeMenu();
    if (!item) return;
    if (item.manage) openSetup(false); else openProvider(item.provider);
  }
  // Wybor providera zawsze prowadzi do wyboru modelu z jego listy (obecny zaznaczony — Enter go zostawia);
  // aktywny provider: zmiana samego modelu. `query` — fragment nazwy modelu z komendy /providerzy.
  function openProvider(provider, query) {
    if (!llm.can_edit) { toast(t("providers"), t("viewerProviders")); return; }
    openSetup(false);
    showProvider(provider, query);
  }
  pill.addEventListener("click", () => (menuOpen ? closeMenu() : openMenu()));
  pill.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!menuOpen) { openMenu(); return; }
      menuIndex = (menuIndex + (event.key === "ArrowDown" ? 1 : menuItems.length - 1)) % menuItems.length;
      moveMenuGlow();
    } else if (menuOpen && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); pickMenu(menuIndex); }
    else if (menuOpen && event.key === "Escape") { event.preventDefault(); closeMenu(); }
  });
  document.addEventListener("mousedown", (event) => { if (menuOpen && !menu.contains(event.target) && !pill.contains(event.target)) closeMenu(); });

  // ekran wyboru: krok 1 — siatka providerow, krok 2 — klucz i model wybranego
  const setup = $("setup"), stepPick = $("step-pick"), stepKey = $("step-key");
  let setupFirst = false, setupBusy = false;
  function showStep(name) {
    const pick = name === "pick";
    stepPick.classList.toggle("away", !pick); stepKey.classList.toggle("away", pick);
    stepPick.inert = !pick; stepKey.inert = pick;
  }
  function openSetup(first) {
    if (!llm) return;
    setupFirst = !!first;
    closeMenu(); closePalette();
    $("setup-title").textContent = t(first ? "setupFirstTitle" : "setupTitle");
    $("setup-lead").textContent = t(first ? "setupFirstLead" : "setupLead");
    $("setup-hint").textContent = t("setupHint");
    $("setup-skip").textContent = first ? t("setupKeep") + " " + llm.active.name : t("setupClose");
    renderGrid(); showStep("pick");
    setup.classList.remove("out"); setup.hidden = false;
    requestAnimationFrame(() => { const card = $("provider-grid").querySelector("button"); if (card) card.focus({ preventScroll: true }); });
  }
  function closeSetup() {
    if (setup.hidden || setupBusy) return;
    setup.classList.add("out");
    setTimeout(() => { setup.hidden = true; setup.classList.remove("out"); stepKey.textContent = ""; input.focus(); }, 220);
  }
  function renderGrid() {
    const grid = $("provider-grid");
    grid.textContent = "";
    llm.providers.forEach((p, index) => {
      const card = el("button", "provider-card" + (p.active ? " active" : p.ready ? " ready" : ""));
      card.type = "button";
      card.style.animationDelay = Math.min(index, 14) * 24 + "ms";
      const head = el("div", "head");
      head.appendChild(providerBadge(p));
      head.appendChild(el("b", "", p.name));
      // etykieta tylko tam, gdzie cos mowi: uzywany / gotowy / lokalny — reszta po prostu czeka na klucz
      if (p.active || p.ready || !p.requires_key) head.appendChild(el("span", "tag " + (p.active ? "" : p.ready ? "add" : "mute"),
        t(p.active ? "pv_active" : p.ready ? "pv_ready" : "pv_local")));
      card.appendChild(head);
      if (p.ready && p.model) card.appendChild(el("div", "model", p.model));
      if (p.notes) card.appendChild(el("div", "note", p.notes));
      card.addEventListener("click", () => showProvider(p));
      grid.appendChild(card);
    });
  }
  function showProvider(p, query) {
    stepKey.textContent = "";
    let models = [], filter = "", ticket = 0;
    const back = el("button", "ghost back", "← " + t("back"));
    back.type = "button";
    back.addEventListener("click", () => showStep("pick"));
    stepKey.appendChild(back);
    const title = el("h2", "with-badge");
    title.appendChild(providerBadge(p)); title.appendChild(document.createTextNode(p.name));
    stepKey.appendChild(title);
    if (p.notes) stepKey.appendChild(el("p", "lead", p.notes));
    if (p.privacy) stepKey.appendChild(el("p", "lead privacy", p.privacy));
    const form = el("form", "provider-form");
    form.autocomplete = "off"; form.noValidate = true;
    stepKey.appendChild(form);

    // --- klucz
    const keyInput = el("input");
    keyInput.type = "password"; keyInput.autocomplete = "off"; keyInput.spellcheck = false;
    keyInput.placeholder = t("keyPlaceholder"); keyInput.setAttribute("aria-label", t("apiKey"));
    const checkButton = el("button", "btn yes small", t("checkKey"));
    checkButton.type = "submit";
    const keyFold = el("div", "fold" + (p.has_key ? "" : " open")), keyInner = el("div", "fold-pad");
    if (p.requires_key) {
      form.appendChild(el("div", "field-label", t("apiKey")));
      if (p.has_key) {
        const saved = el("div", "saved");
        saved.appendChild(el("span", "", t(p.key_source === "env" ? "keyFromEnv" : "keySaved")));
        const change = el("button", "linkish", t("changeKey"));
        change.type = "button";
        change.addEventListener("click", () => { keyFold.classList.add("open"); change.remove(); keyInput.focus(); });
        saved.appendChild(change);
        if (p.key_source === "web") {
          const forget = el("button", "linkish danger", t("forgetKey"));
          forget.type = "button";
          forget.addEventListener("click", async () => {
            try { applyProviders(await command({ command: "provider_forget", name: p.id })); toast(t("keyForgotten"), p.name); renderGrid(); showStep("pick"); }
            catch (error) { setStatus("bad", error.message); }
          });
          saved.appendChild(forget);
        }
        form.appendChild(saved);
      }
      const field = el("div", "field");
      const reveal = el("button", "linkish", t("showKey"));
      reveal.type = "button";
      reveal.addEventListener("click", () => { const hide = keyInput.type === "text"; keyInput.type = hide ? "password" : "text"; reveal.textContent = t(hide ? "showKey" : "hideKey"); });
      field.appendChild(keyInput); field.appendChild(reveal); field.appendChild(checkButton);
      keyInner.appendChild(field);
      if (/^https:\/\//.test(p.key_url || "")) {
        const link = el("a", "linkish", t("whereKey") + " ↗");
        link.href = p.key_url; link.target = "_blank"; link.rel = "noopener noreferrer";
        keyInner.appendChild(link);
      }
      keyFold.appendChild(keyInner); form.appendChild(keyFold);
    }
    const status = el("div", "status");
    status.setAttribute("aria-live", "polite");
    form.appendChild(status);
    function setStatus(kind, text) { status.className = "status " + (kind || ""); status.textContent = text || ""; }

    // --- model
    const modelFold = el("div", "fold"), modelInner = el("div", "fold-pad");
    const modelLabel = el("div", "field-label", t("model")), count = el("span", "count");
    modelLabel.appendChild(count);
    const modelField = el("div", "field"), modelInput = el("input");
    modelInput.type = "text"; modelInput.autocomplete = "off"; modelInput.spellcheck = false;
    modelInput.placeholder = t("modelPlaceholder"); modelInput.setAttribute("aria-label", t("model"));
    modelField.appendChild(modelInput);
    const list = el("div", "model-list");
    modelInner.appendChild(modelLabel); modelInner.appendChild(modelField); modelInner.appendChild(list);
    modelFold.appendChild(modelInner); form.appendChild(modelFold);

    const foot = el("div", "sheet-foot"), label = t("useProvider") + " " + p.name;
    const use = el("button", "btn yes", label);
    use.type = "button"; use.disabled = true;
    foot.appendChild(el("div", "spacer")); foot.appendChild(use);
    form.appendChild(foot);
    const syncUse = () => { use.disabled = setupBusy || !modelFold.classList.contains("open") || !modelInput.value.trim(); };

    function renderModels() {
      list.textContent = "";
      const q = filter.toLowerCase(), chosen = modelInput.value.trim();
      const found = models.filter((m) => !q || m.toLowerCase().includes(q));
      found.slice(0, 80).forEach((m) => {
        const row = el("button", "model-row" + (m === chosen ? " on" : ""), m);
        row.type = "button";
        row.addEventListener("click", () => { modelInput.value = m; filter = ""; renderModels(); syncUse(); });
        list.appendChild(row);
      });
      if (models.length && !found.length) list.appendChild(el("div", "model-none", t("noModelMatch")));
      list.hidden = !models.length;
      const on = list.querySelector(".on");
      // Lista bywa rysowana w trakcie rozwijania bloku (wysokosc jeszcze rosnie), wiec liczymy od docelowej.
      const room = 208;
      if (on) list.scrollTop = on.offsetTop + on.offsetHeight <= room ? 0 : on.offsetTop - room / 2 + on.offsetHeight / 2;
    }
    function offerModels(note) {
      modelInput.value = [p.model, p.default_model].find((m) => m && (!models.length || models.includes(m))) || models[0] || "";
      filter = "";
      if (query) {                       // /providerzy groq llama — jedno trafienie wybiera, kilka zaweza liste
        const q = query.toLowerCase(), hits = models.filter((m) => m.toLowerCase().includes(q));
        if (models.includes(query)) modelInput.value = query;
        else if (hits.length === 1) modelInput.value = hits[0];
        else if (hits.length) filter = query;
        else if (!models.length) modelInput.value = query;
        query = "";
      }
      count.textContent = models.length ? models.length + " " + t("modelCount") : "";
      if (note) setStatus("", note);
      renderModels();
      modelFold.classList.add("open");
      syncUse();
    }
    async function check() {
      const key = keyInput.value.trim(), mine = ++ticket, stored = !key && (p.has_key || !p.requires_key);
      if (p.requires_key && !key && !p.has_key) { keyInput.focus(); return; }
      setStatus("busy", t("checking"));
      checkButton.disabled = true;
      try {
        const data = await command({ command: "provider_models", name: p.id, key });
        if (mine !== ticket) return;
        models = data.models || [];
        setStatus(key ? "ok" : "", key ? t("keyOk") : "");
        offerModels(models.length ? "" : t("modelsUnavailable"));
        modelInput.focus({ preventScroll: true });      // Enter zapisuje zaznaczony model
      } catch (error) {
        if (mine !== ticket) return;
        setStatus("bad", error.message);
        // zapisany klucz: lista modeli to tylko wygoda — nazwe mozna wpisac recznie
        if (stored) { models = []; offerModels(); setStatus("bad", error.message + " " + t("modelsUnavailable")); }
      } finally { if (mine === ticket) checkButton.disabled = false; }
    }
    async function save() {
      const model = modelInput.value.trim(), key = keyInput.value.trim();
      if (!model || setupBusy || use.disabled) return;
      if (busy) { setStatus("bad", t("providerBusy")); return; }
      setupBusy = true; use.disabled = true; use.textContent = t("saving");
      let changed = false, done = false;
      try { changed = applyProviders(await command({ command: "provider_set", name: p.id, key, model })); done = true; }
      catch (error) { setStatus("bad", error.message); }
      setupBusy = false; use.textContent = label; syncUse();
      if (done) { closeSetup(); if (changed) announceProvider(); }
    }
    keyInput.addEventListener("input", () => { ticket++; checkButton.disabled = false; modelFold.classList.remove("open"); setStatus("", ""); syncUse(); });
    modelInput.addEventListener("input", () => { filter = modelInput.value.trim(); renderModels(); syncUse(); });
    modelInput.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); save(); } });
    form.addEventListener("submit", (event) => { event.preventDefault(); check(); });
    use.addEventListener("click", save);

    showStep("key");
    if (p.has_key || !p.requires_key) check(); else requestAnimationFrame(() => keyInput.focus({ preventScroll: true }));
  }
  $("setup-close").addEventListener("click", closeSetup);
  $("setup-close").setAttribute("aria-label", t("close"));
  $("setup-skip").addEventListener("click", async () => {
    if (setupFirst) { try { applyProviders(await command({ command: "provider_set", name: llm.active.id })); } catch (_) { /* zapytamy przy nastepnym wejsciu */ } }
    closeSetup();
  });
  setup.addEventListener("mousedown", (event) => { if (event.target === setup) closeSetup(); });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || setup.hidden) return;
    if (stepKey.classList.contains("away")) closeSetup(); else showStep("pick");
  });

  // ---------------------------------------------------------------- komendy "/"
  // [nazwa polska, alias angielski, klucz opisu, czy przyjmuje argumenty]
  const COMMANDS = [
    ["status", "status", "c_status"], ["nowosci", "news", "c_news"], ["projekty", "projects", "c_projects"],
    ["raport", "report", "c_report"], ["zmiany", "changes", "c_changes", true],
    ["wykres", "chart", "c_chart", true], ["zdrowie", "health", "c_health"], ["audyt", "audit", "c_audit", true], ["podatnosci", "vulns", "c_vulns"], ["zalataj", "patch", "c_patch", true],
    ["sprzataj", "cleanup", "c_cleanup"], ["web", "web", "c_web", true], ["powiadomienia", "notifications", "c_notify"], ["mcp", "mcp", "c_mcp", true], ["pobierz", "download", "c_download", true],
    ["mapa", "map", "c_map"], ["server", "server", "c_server", true], ["katalogi", "directory", "c_directory"],
    ["skille", "skills", "c_skills"], ["alerty", "alerts", "c_alerts"], ["incydenty", "incidents", "c_incidents"],
    ["rutyny", "routines", "c_routines"], ["przypomnienia", "reminders", "c_reminders", true], ["cele", "targets", "c_targets"],
    ["nowa", "new", "c_new"], ["vibe", "vibe", "c_vibe", true], ["dziennik", "journal", "c_journal"], ["cofnij", "undo", "c_undo", true],
    ["zgody", "approvals", "c_approvals"], ["koszt", "cost", "c_cost"],
    ["historia", "history", "c_history"], ["providerzy", "providers", "c_provider", true], ["yolo", "yolo", "c_yolo", true], ["jezyk", "language", "c_language", true],
    ["widok", "view", "c_view", true], ["dodatki", "addons", "c_addons"], ["aktualizuj", "update", "c_update", true], ["pomoc", "help", "c_help"],
  ];
  // Dzialaja, ale nie ma ich w podpowiedziach ani w /pomoc — to samo pokazuje pulpit (/status, skrzynka) i /dziennik.
  const HIDDEN = ["alerty", "zdrowie", "historia"];
  const listed = (entry) => !HIDDEN.includes(entry[0]) && !(view === "simple" && TECH_COMMANDS.includes(entry[0]));
  const english = window.PipeI18n.lang === "en";
  const shown = (entry) => (english ? entry[1] : entry[0]);
  const ALIASES = { provider: "providerzy" };      // stara nazwa z wczesniejszych wersji
  function findCommand(name) { name = ALIASES[name] || name; return COMMANDS.find((entry) => entry[0] === name || entry[1] === name); }
  const SCAN_WORDS = ["aktualizuj", "odswiez", "odśwież", "skanuj", "update", "refresh", "scan"];
  const lines = (items) => (items || []).map((item) => "- " + item).join("\n");

  // Jezyk Pipe jest wspolny dla calego agenta (prompty, raporty, komunikaty) — strona odswieza sie w nowym.
  function reloadInLanguage(note) {
    try { sessionStorage.setItem("pipe-session", session); sessionStorage.setItem("pipe-language-note", note || ""); } catch (_) { /* tryb prywatny */ }
    location.reload();
  }
  async function setLanguage(args) {
    if (busy) { toast(t("languageChanged"), t("languageBusy")); return; }
    try {
      const data = await command({ command: "language", args });
      if (args && data.lang && data.lang !== window.PipeI18n.lang) reloadInLanguage(data.text);
      else add("agent", md(data.text || ""));
    } catch (error) { add("agent error", md(t("errorPrefix") + ": " + error.message)); }
  }

  // /providerzy — ekran wyboru; /providerzy <id> [fragment modelu] — od razu krok z modelem; /providerzy model — obecny provider
  async function providersCommand(args) {
    if (!llm) { add("agent error", md(t("offline"))); return; }
    const [wanted, model] = args.split(/\s+/).filter(Boolean);
    if (!wanted) { openSetup(false); return; }
    const q = wanted.toLowerCase();
    const found = ["model", "modele", "models"].includes(q) ? llm.providers.find((p) => p.active)
      : llm.providers.find((p) => p.id === q || p.name.toLowerCase() === q);
    if (!found) { toast(t("providers"), t("unknownProvider") + " " + wanted); openSetup(false); return; }
    openProvider(found, model || "");
  }

  // Widok: zakladki, pulpit, podpowiedzi i powitanie; stan na backendzie (wspolny dla wszystkich aplikacji)
  function tabsFor(value) { return value === "simple" ? ["home", "addons"] : ["home", "map", "changes", "addons"]; }
  function applyView(value) {
    view = value === "simple" ? "simple" : "tech";
    document.body.dataset.view = view;
    $("view-label").textContent = t("view_" + view);
    $("view-btn").title = t("viewSwitch_" + view);
    home.setView(view);
    if (!tabsFor(view).includes(currentTab)) switchTab("home", true);
    const first = messages.querySelector(".welcome");
    if (first) { first.remove(); welcome(); }
  }
  async function setView(args, quiet) {
    try {
      const data = await command({ command: "view", args });
      applyView(data.view);
      if (quiet) toast(t("viewChanged"), data.text); else add("agent", md(data.text || ""));
    } catch (error) {
      if (quiet) toast(t("errorPrefix"), error.message); else add("agent error", md(t("errorPrefix") + ": " + error.message));
    }
  }
  // Start: widok z backendu; nikt go jeszcze nie wybral — pytanie "co chcesz robic?" (przed ekranem providera)
  async function loadView() {
    let data;
    try { data = await command({ command: "view" }); } catch (_) { applyView("tech"); return; }   // starszy backend
    viewCanEdit = !!data.can_edit;
    applyView(data.view);
    $("view-btn").hidden = false;
    if (!data.chosen && data.can_edit) await onboard.open({ mode: "first" });
  }
  $("view-btn").addEventListener("click", () => {
    if (busy) { toast(t("working"), t("waitTurn")); return; }
    if (!viewCanEdit) { toast(t("viewChanged"), t("viewViewer")); return; }
    setView(view === "simple" ? "tech" : "simple", true);
  });

  // YOLO: zmiany w tej rozmowie bez pytania o TAK — stan zyje w sesji backendu, tu tylko znacznik
  const yoloChip = $("yolo-chip");
  function showYolo(on) { yoloChip.hidden = !on; yoloChip.title = t("yoloChip"); }
  async function loadYolo() {
    try { showYolo(!!(await command({ command: "yolo" })).yolo); } catch (_) { showYolo(false); }   // starszy backend
  }
  async function setYolo(args) {
    try {
      const data = await command({ command: "yolo", args });
      showYolo(!!data.yolo);
      add(data.yolo ? "agent error" : "agent", md(data.text || ""));
    } catch (error) { add("agent error", md(t("errorPrefix") + ": " + error.message)); }
  }
  yoloChip.addEventListener("click", () => { if (!busy) setYolo("off"); });

  const HANDLERS = {
    jezyk: (args) => setLanguage(args),
    widok: (args) => (args ? setView(args) : onboard.open({ mode: "first", view })),
    dodatki: () => switchTab("addons"),
    yolo: (args) => setYolo(args),
    status: () => statusMessage(),
    nowosci: () => openInbox(),
    projekty: () => dataMessage({ command: "projects" }, (d) => listing(d.text)),
    sprzataj: () => cleanupRun(),
    web: (args) => run({ command: "web", args }, t("working"), showData),
    mcp: (args) => (args ? dataMessage({ command: "mcp_servers", args }, (d) => listing(d.text)) : mcpWindow.open("")),
    pobierz: (args) => dataMessage({ command: "install", args }, (d) => installBody(d)),
    powiadomienia: () => home.openSettings(),
    aktualizuj: (args) => run({ command: "update", args }, t("working")),
    raport: () => dataMessage({ command: "digest" }, digestBody),
    zmiany: (args) => dataMessage({ command: "changes", args }, (d) => listing(d.text)),
    wykres: (args) => dataMessage({ command: "chart", args }, (d) => el("div", "caption", d.summary || "")),
    zdrowie: () => dataMessage({ command: "health" }, (d) => listing(d.text)),
    audyt: (args) => (AUDIT_FIX.test(args.trim()) ? auditFixAll(args.trim()) : dataMessage({ command: "audit" }, auditBody)),
    podatnosci: () => dataMessage({ command: "vulns" }, (d) => vx.vulnsMessage(d, () => { const box = el("div", "body"); box.appendChild(md(d.text || "")); return box; })),
    zalataj: (args) => vx.patchRun(args.trim()),
    incydenty: () => dataMessage({ command: "incidents" }, (d) => listing(d.text)),
    koszt: () => dataMessage({ command: "usage" }, (d) => listing(d.text)),
    katalogi: () => dataMessage({ command: "directory" }, (d) => listing(d.text, "DIRECTORY")),
    rutyny: () => dataMessage({ command: "routines" }, (d) => listing(lines(d.routines), t("c_routines"))),
    cele: () => dataMessage({ command: "targets" }, (d) => listing(lines(d.targets), t("c_targets"))),
    historia: () => dataMessage({ command: "history" }, (d) => plain((d.entries || []).join("\n"))),
    przypomnienia: (args) => {
      const parts = args.split(/\s+/), cancel = ["anuluj", "cancel", "usun", "remove"].includes((parts[0] || "").toLowerCase()) ? (parts[1] || "").replace("#", "") : "";
      return dataMessage({ command: "reminders", cancel }, (d) => listing(d.text));
    },
    nowa: () => newChat(),
    vibe: (args) => dataMessage({ command: "vibe", args }, (d) => ("reset" in d ? md(d.reset ? t("vibeReset") : t("vibeNone")) : md(d.content || t("vibeEmpty")))),
    server: async (args) => {
      if (SCAN_WORDS.includes(args.toLowerCase())) return run({ command: "scan_server" }, t("working"));
      let content = "";
      try { content = (await command({ command: "server_md" })).content || ""; } catch (error) { add("agent error", md(error.message)); return; }
      if (content.trim()) add("agent", md(content)); else await run({ command: "scan_server" }, t("working"));
    },
    zgody: async () => {
      let pending = [];
      try { pending = (await command({ command: "approvals" })).pending || []; } catch (error) { add("agent error", md(error.message)); return; }
      if (!pending.length) { add("agent", md(t("noApprovals"))); return; }
      pending.forEach((item) => {
        const card = el("div", "confirm"), title = el("div", "title");
        title.appendChild(el("span", "tag warn", t("approval")));
        title.appendChild(document.createTextNode(visible(item.requested_by)));
        card.appendChild(title);
        card.appendChild(approvalBody(item));
        const actions = el("div", "actions"), yes = el("button", "btn yes", t("yes")), no = el("button", "btn no", t("no"));
        actions.appendChild(yes); actions.appendChild(no); card.appendChild(actions);
        const decide = async (decision) => {
          actions.remove(); card.classList.add("done");
          try { const result = await command({ command: "approve", id: item.id, decision }); card.appendChild(el("div", "verdict", result.text || (decision ? t("approved") : t("rejected")))); }
          catch (error) { card.appendChild(el("div", "verdict", error.message)); }
        };
        yes.addEventListener("click", () => decide(true)); no.addEventListener("click", () => decide(false));
        add("agent", card);
      });
    },
    mapa: () => { switchTab("map"); loadGraph(false); },
    skille: () => showSkills(),
    alerty: () => openInbox(),
    dziennik: () => switchTab("changes"),
    cofnij: () => switchTab("changes"),
    providerzy: (args) => providersCommand(args),
    pomoc: () => add("agent", listing(COMMANDS.filter(listed).map((entry) => "- /" + shown(entry) + " — " + t(entry[2])).join("\n")
      + (skills.some((s) => s.command) ? "\n" + t("skills") + ":\n" + skills.filter((s) => s.command).map((s) => "- /" + s.command + " — " + s.description).join("\n") : ""), t("commands"))),
  };
  const PANEL_ONLY = ["mapa", "alerty", "nowosci", "dziennik", "cofnij", "providerzy", "powiadomienia", "dodatki"];

  // Zwraca true, gdy tekst byl komenda (wbudowana albo skillem); false — idzie do agenta jako zwykla wiadomosc.
  async function slash(text) {
    const space = text.indexOf(" "), name = (space < 0 ? text.slice(1) : text.slice(1, space)).toLowerCase(), args = space < 0 ? "" : text.slice(space + 1).trim();
    const entry = findCommand(name);
    if (entry) {
      if (!PANEL_ONLY.includes(entry[0])) { if (pendingCard) pendingCard.supersede(); add("user", text); }
      await HANDLERS[entry[0]](args);
      return true;
    }
    const skill = skills.find((s) => s.command === name || s.name === name);
    if (skill) { runSkill(skill, args); return true; }
    return false;
  }

  // paleta: podpowiedzi po wpisaniu "/"
  const palette = $("palette"), paletteList = $("palette-list"), glow = $("palette-glow");
  let options = [], active = 0, paletteOpen = false;
  function paletteOptions(query) {
    const q = query.toLowerCase();
    const match = (...names) => !q || names.some((n) => n && n.toLowerCase().startsWith(q)) || (q.length > 1 && names.some((n) => n && n.toLowerCase().includes(q)));
    const commands = COMMANDS.filter((entry) => (listed(entry) || q === entry[0] || q === entry[1]) && match(entry[0], entry[1]))
      .map((entry) => ({ group: "commands", name: shown(entry), desc: t(entry[2]), args: !!entry[3] }));
    const owned = skills.filter((s) => s.command && match(s.command, s.name))
      .map((s) => ({ group: "skills", name: s.command, desc: s.description, args: true }));
    // dokladne trafienia na gorze
    const rank = (o) => (o.name.toLowerCase() === q ? 0 : o.name.toLowerCase().startsWith(q) ? 1 : 2);
    return [...commands, ...owned].sort((a, b) => rank(a) - rank(b));
  }
  function updatePalette() {
    const value = input.value;
    if (!value.startsWith("/") || /\s/.test(value)) { closePalette(); return; }
    options = paletteOptions(value.slice(1));
    active = Math.min(active, Math.max(0, options.length - 1));
    paletteList.textContent = "";
    let group = "";
    options.forEach((option, index) => {
      if (option.group !== group && !value.slice(1)) { group = option.group; paletteList.appendChild(el("div", "palette-group", t(group))); }
      const row = el("button", "palette-item");
      row.type = "button"; row.dataset.index = String(index); row.setAttribute("role", "option");
      row.appendChild(el("span", "name", "/" + option.name));
      row.appendChild(el("span", "desc", option.desc || ""));
      row.appendChild(el("span", "hint", option.group === "skills" ? "skill" : ""));
      row.addEventListener("mousedown", (event) => { event.preventDefault(); choose(index, true); });
      row.addEventListener("mousemove", () => { if (active !== index) { active = index; moveGlow(); } });
      paletteList.appendChild(row);
    });
    if (!options.length) paletteList.appendChild(el("div", "palette-empty", t("noCommand")));
    else {
      const keys = el("div", "palette-keys");
      [["↑↓", "keyMove"], ["Enter", "keyRun"], ["Tab", "keyFill"], ["Esc", "keyClose"]].forEach(([key, label]) => {
        const item = el("span"); item.appendChild(el("kbd", "", key)); item.appendChild(document.createTextNode(t(label))); keys.appendChild(item);
      });
      paletteList.appendChild(keys);
    }
    if (!paletteOpen) { palette.classList.remove("out"); palette.hidden = false; paletteOpen = true; glow.style.transition = "none"; }
    moveGlow();
    requestAnimationFrame(() => { glow.style.transition = ""; });
  }
  function moveGlow() {
    const row = paletteList.querySelector(`.palette-item[data-index="${active}"]`);
    paletteList.querySelectorAll(".palette-item").forEach((node) => node.setAttribute("aria-selected", String(node === row)));
    if (!row) { glow.style.opacity = "0"; return; }
    glow.style.opacity = "1";
    glow.style.height = row.offsetHeight + "px";
    glow.style.transform = `translateY(${row.offsetTop + paletteList.offsetTop}px)`;
    const top = row.offsetTop + paletteList.offsetTop, bottom = top + row.offsetHeight;
    if (top < palette.scrollTop) palette.scrollTo({ top: top - 6, behavior: "smooth" });
    else if (bottom > palette.scrollTop + palette.clientHeight) palette.scrollTo({ top: bottom - palette.clientHeight + 6, behavior: "smooth" });
  }
  function closePalette() {
    if (!paletteOpen) return;
    paletteOpen = false; active = 0;
    palette.classList.add("out");
    setTimeout(() => { if (!paletteOpen) { palette.hidden = true; palette.classList.remove("out"); } }, 140);
  }
  function choose(index, runNow) {
    const option = options[index];
    if (!option) return;
    if (runNow) { send("/" + option.name); return; }
    input.value = "/" + option.name + " "; autosize(); closePalette(); input.focus();
  }
  function paletteKey(event) {
    if (!paletteOpen || !options.length) { if (paletteOpen && event.key === "Escape") { closePalette(); return true; } return false; }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      active = (active + (event.key === "ArrowDown" ? 1 : options.length - 1)) % options.length;
      moveGlow();
      return true;
    }
    if (event.key === "Tab") { event.preventDefault(); choose(active, false); return true; }
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); choose(active, true); return true; }
    if (event.key === "Escape") { event.preventDefault(); closePalette(); return true; }
    return false;
  }

  // ---------------------------------------------------------------- powloka
  function toast(title, text, onClick) {
    const node = el("div", "toast");
    node.appendChild(el("b", "", title));
    if (text) node.appendChild(document.createTextNode(String(text).slice(0, 220)));
    const close = () => { node.classList.add("out"); setTimeout(() => node.remove(), 300); };
    node.addEventListener("click", () => { if (onClick) onClick(); close(); });
    $("toasts").appendChild(node);
    setTimeout(close, 7000);
  }
  // Panel boczny (schemat i zakladki): szerokosc przeciaganiem krawedzi — najwyzej pol ekranu — i chowanie.
  // Stan zostaje w przegladarce (localStorage). Na waskim ekranie panel przelacza sie przyciskami u gory.
  const layout = $("layout"), splitter = $("splitter");
  const STAGE_MIN = 340, CHAT_MIN = 360, HIDE_BELOW = 170;
  const wide = window.matchMedia("(min-width: 901px)");
  let stageWidth = 0, stageHidden = false;          // 0 = domyslna szerokosc (polowa ekranu)
  try {
    const saved = JSON.parse(localStorage.getItem("pipe-stage") || "{}");
    stageWidth = Number(saved.width) || 0; stageHidden = !!saved.hidden;
  } catch (_) { /* tryb prywatny */ }
  function saveStage() {
    try { localStorage.setItem("pipe-stage", JSON.stringify({ width: stageWidth, hidden: stageHidden })); } catch (_) { /* tryb prywatny */ }
  }
  function clampStage(width) {
    const total = layout.clientWidth, max = Math.max(0, Math.min(Math.floor(total / 2), total - CHAT_MIN));
    return Math.round(Math.max(Math.min(STAGE_MIN, max), Math.min(width, max)));
  }
  function applyStage() {
    layout.classList.toggle("stage-hidden", stageHidden);
    if (stageWidth) layout.style.setProperty("--stage-w", clampStage(stageWidth) + "px"); else layout.style.removeProperty("--stage-w");
    $("stage-toggle").setAttribute("aria-pressed", String(!stageHidden));
    $("stage-toggle").title = stageHidden ? t("showPanel") : t("hidePanel");
  }
  function setStageHidden(hidden) {
    if (stageHidden === hidden) return;
    stageHidden = hidden;
    applyStage(); saveStage();
  }
  function resizeStage(width) { stageWidth = width ? clampStage(width) : 0; applyStage(); saveStage(); }
  splitter.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    splitter.setPointerCapture(event.pointerId);
    layout.classList.add("resizing");
    const right = layout.getBoundingClientRect().right, before = stageWidth;
    let raw = right - event.clientX;
    const move = (e) => {
      raw = right - e.clientX;
      layout.classList.toggle("will-hide", raw < HIDE_BELOW);
      stageWidth = clampStage(raw); applyStage();
    };
    const up = () => {
      layout.classList.remove("resizing", "will-hide");
      ["pointermove", "pointerup", "pointercancel"].forEach((type) => splitter.removeEventListener(type, type === "pointermove" ? move : up));
      if (raw < HIDE_BELOW) { stageWidth = before; setStageHidden(true); }   // do krawedzi: chowamy, szerokosc jak przed
      else saveStage();
    };
    splitter.addEventListener("pointermove", move);
    splitter.addEventListener("pointerup", up);
    splitter.addEventListener("pointercancel", up);
  });
  splitter.addEventListener("dblclick", () => resizeStage(0));
  splitter.addEventListener("keydown", (event) => {
    const now = $("stage-pane").getBoundingClientRect().width, step = event.shiftKey ? 96 : 32;
    const keys = { ArrowLeft: () => resizeStage(now + step), ArrowRight: () => resizeStage(now - step),
                   Home: () => resizeStage(layout.clientWidth), End: () => resizeStage(STAGE_MIN), Enter: () => setStageHidden(true) };
    if (keys[event.key]) { event.preventDefault(); keys[event.key](); }
  });
  $("stage-hide").addEventListener("click", () => setStageHidden(true));
  $("stage-toggle").addEventListener("click", () => setStageHidden(!stageHidden));
  window.addEventListener("resize", () => { if (stageWidth) applyStage(); });

  // Zakladki panelu: Pulpit (domyslnie — stan, skrzynka, projekty), Schemat (agent na zywo), Zmiany (dziennik z /cofnij).
  const TABS = ["home", "map", "changes", "addons"];
  let currentTab = "home";
  function switchTab(name, quiet) {
    if (!tabsFor(view).includes(name)) name = "home";
    if (stageHidden && wide.matches && !quiet) setStageHidden(false);   // komenda albo powiadomienie otwiera schowany panel
    TABS.forEach((tab) => { $("tab-" + tab).hidden = tab !== name; $("st-" + tab).classList.toggle("on", tab === name); });
    currentTab = name;
    try { localStorage.setItem("pipe-tab", name); } catch (_) { /* tryb prywatny */ }
    if (name === "changes") { unseenChanges = 0; badge("changes-badge", 0); loadChanges(); }
    if (name === "home") home.refresh(true);
    if (name === "map") { $("map-live").hidden = true; requestAnimationFrame(() => graph.fit(0)); }
    if (name === "addons") addons.refresh();
    if (!quiet) switchPane("stage");
  }
  function switchPane(name) {
    $("layout").dataset.pane = name;
    $("tab-chat").classList.toggle("on", name === "chat"); $("tab-stage").classList.toggle("on", name === "stage");
  }
  document.querySelectorAll(".stage-tabs [data-tab]").forEach((button) => button.addEventListener("click", () => switchTab(button.dataset.tab)));
  document.querySelectorAll("#mobile-switch [data-pane]").forEach((button) => button.addEventListener("click", () => switchPane(button.dataset.pane)));
  $("lightbox").addEventListener("click", () => { $("lightbox").hidden = true; });
  function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("pipe-theme", theme); } catch (_) { /* tryb prywatny */ }
  }
  $("theme").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  // Waski ekran: widok, jezyk i motyw w menu pod "wiecej" — pasek gorny miesci sie bez przewijania w bok
  const moreBtn = $("more-btn"), topMore = $("top-more");
  function setMore(open) {
    topMore.classList.toggle("open", open);
    moreBtn.setAttribute("aria-expanded", String(open));
  }
  moreBtn.addEventListener("click", (event) => { event.stopPropagation(); setMore(!topMore.classList.contains("open")); });
  topMore.addEventListener("click", (event) => { if (event.target.closest("button")) setMore(false); });
  document.addEventListener("click", (event) => { if (!event.target.closest("#top-more, #more-btn")) setMore(false); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") setMore(false); });
  // Klawiatura na telefonie: Safari (i Chrome bez interactive-widget) zmniejsza tylko widoczna czesc strony, a pole
  // pisania na dole zostaje pod klawiatura. Wysokosc aplikacji idzie wiec za visualViewport.
  if (window.visualViewport && matchMedia("(pointer: coarse)").matches) {
    const vv = window.visualViewport;
    const fitViewport = () => {
      document.documentElement.style.setProperty("--app-h", vv.height + "px");
      if (vv.offsetTop > 0 && document.activeElement && document.activeElement.matches("textarea, input")) window.scrollTo(0, 0);
    };
    vv.addEventListener("resize", fitViewport);
    vv.addEventListener("scroll", fitViewport);
    fitViewport();
  }
  for (const button of $("lang").querySelectorAll("button[data-lang]")) {
    button.addEventListener("click", () => { if (button.dataset.lang !== window.PipeI18n.lang) setLanguage(button.dataset.lang); });
  }
  // Nowa rozmowa = nowa sesja (YOLO zostaje w starej); stara znika z backendu od razu, zamiast czekac
  // SESSION_KEEP_DAYS. Wiedza o serwerze zostaje — prompt sklada sie z pamieci przy kazdym zapytaniu.
  function newChat() {
    if (busy) return;
    request({ command: "new_chat" }).catch(() => {});
    session = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
    messages.textContent = ""; pendingCard = null; welcome();
    showYolo(false);
  }
  $("new-chat").addEventListener("click", newChat);

  // teksty
  $("tab-chat").textContent = t("chat"); $("tab-stage").textContent = t("stage"); $("new-chat-label").textContent = t("newChat");
  $("timeline-head").textContent = t("activity");
  $("st-home-label").textContent = t("home"); $("st-map-label").textContent = t("map"); $("st-changes-label").textContent = t("changes");
  $("st-addons-label").textContent = t("addons");
  $("map-live").title = t("mapLive");
  $("inbox-btn").title = t("h_inbox"); $("inbox-btn").setAttribute("aria-label", t("h_inbox"));
  $("inbox-btn").addEventListener("click", openInbox);
  $("home-loading").textContent = t("loadingHome");
  $("theme").title = t("theme");
  moreBtn.title = t("more"); moreBtn.setAttribute("aria-label", t("more"));
  $("lang").setAttribute("aria-label", t("language"));
  for (const button of $("lang").querySelectorAll("button[data-lang]")) button.setAttribute("aria-pressed", String(button.dataset.lang === window.PipeI18n.lang));
  $("follow-label").textContent = t("follow"); $("fit").title = t("fit"); $("refresh").title = t("refresh");
  $("stage-hide").title = t("hidePanel"); $("stage-hide").setAttribute("aria-label", t("hidePanel"));
  $("stage-toggle").setAttribute("aria-label", t("showPanel") + " / " + t("hidePanel"));
  splitter.title = t("resizePanel"); splitter.setAttribute("aria-label", t("resizePanel"));
  applyStage();
  input.placeholder = t(matchMedia("(max-width: 480px)").matches ? "placeholderShort" : "placeholder");   // telefon: jedna linia
  $("attach").title = t("attach"); $("attach").setAttribute("aria-label", t("attach"));
  $("mic").title = t("mic"); $("mic").setAttribute("aria-label", t("mic"));
  $("dropzone-text").textContent = t("dropHere");
  $("server-name").textContent = config.server || "";

  // Dodatki (addons.js): skille i aplikacje zewnetrzne (MCP); instalacja przez rozmowe (/pobierz, /mcp)
  // Okno /mcp (mcp.js): serwery MCP, katalog gotowych dodatkow, klucze i szczegoly — jak /mcp w Claude Code
  const mcpWindow = window.PipeMcp.create({ el, t, command, onChanged: () => addons.refresh() });
  const addons = window.PipeAddons.create({
    el, md, t, command,
    onRunSkill: (skill) => runSkill(skill, ""),
    onSlash: (text) => { switchPane("chat"); send(text); },
    onMcp: (name) => mcpWindow.open(name),
  });
  // Pierwsze uruchomienie (onboard.js): co chcesz robic i — bez backendu — gdzie ma dzialac Pipe
  const onboard = window.PipeOnboard.create({ el, t, command, onView: (value) => applyView(value) });
  if (config.canSetup) {
    const serverPill = $("server-pill");
    serverPill.classList.add("can-switch"); serverPill.setAttribute("role", "button"); serverPill.tabIndex = 0;
    serverPill.title = t("ob_switchServer");
    const reconnect = () => { if (!busy) onboard.open({ mode: "where", view }); };
    serverPill.addEventListener("click", reconnect);
    serverPill.addEventListener("keydown", (event) => { if (event.key === "Enter") reconnect(); });
  }
  $("view-btn").setAttribute("aria-label", t("viewSwitch_tech"));

  if (config.setup) {
    // Pipe jeszcze nigdzie nie dziala: tylko kreator; po udanej instalacji strona odswieza sie z nowym backendem.
    document.body.classList.add("setup-mode");
    $("server-name").textContent = t("ob_noServer");
    setLink(false, t("ob_noServer"));
    onboard.open({ mode: "setup", closable: false });
  } else {
    welcome();
    if (languageNote) add("agent", md(languageNote));
    loadSkills();
    loadGraph(false);
    let savedTab = "home";
    try { savedTab = localStorage.getItem("pipe-tab") || "home"; } catch (_) { /* tryb prywatny */ }
    switchTab(savedTab, true);
    home.refresh(false);
    loadChanges();                         // zakladka gotowa przed pierwszym otwarciem — bez pustej listy na chwile
    loadView().then(() => {
      if (tabsFor(view).includes(savedTab)) switchTab(savedTab, true);
      loadProviders(true);                 // ekran providera dopiero po pytaniu o widok
    });
    loadYolo();
    connectEvents();
    input.focus();
  }
})();
