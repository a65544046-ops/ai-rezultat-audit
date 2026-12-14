/* Финансы ООО «Результат» — клиентское приложение.
   Без библиотек и сборки. Работает в Chrome, Safari, Firefox, Edge;
   на iPhone/Android устанавливается как PWA. */
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var state = {
    me: null, snapshot: null, page: "pulse", ledgerFilter: "",
    threads: [], activeThread: null, messages: [], chatBusy: false, threadsLoaded: false,
    users: [], deferredPrompt: null, lastLoad: 0, docsFolder: null,
    treasury: null, treasuryTab: "pending", treasuryProject: "", treasuryArticle: "",
    registers: null, treasurySelected: {},
    reportsTab: "pnl", autopilot: null, shifts: null, shiftOptions: null, shiftMonth: "",
    syncEnabled: true
  };

  var PAGES = {
    pulse: ["Пульс", "живой снимок Контура"],
    mail: ["Почта", "корпоративный ящик ООО «РЕЗУЛЬТАТ»"],
    evrika: ["Учёт в Эврике", "основные регистры ООО «РЕЗУЛЬТАТ»"],
    ledger: ["Учёт · ОСВ", "оборотно-сальдовая ведомость"],
    money: ["Деньги", "счета, банк, покрытие"],
    reports: ["Отчёты", "Баланс, ОПУ и ДДС — черновик"],
    opu: ["ОПУ", "Отчёт о прибылях и убытках"],
    odds: ["ОДДС", "Отчёт о движении денежных средств"],
    management: ["Контроль учёта", "Готовность и сверки"],
    treasury: ["Казначейство", "заявки на оплату и выписка"],
    autopilot: ["Автопилот", "регулярные платежи · безопасный режим"],
    shifts: ["Смены", "часы машинистов · проекты и объекты"],
    taxes: ["Налоги", "НДС, НДФЛ, взносы, ЕНС"],
    acts: ["Акты сверки", "Диадок и налоговый акт"],
    documents: ["Документы", "архив Google Диска"],
    processes: ["Процессы", "что автоматизируем с ИИ"],
    data: ["Данные", "качество и полнота данных"],
    growth: ["Развитие", "самоулучшение по разделам"],
    agents: ["Агенты", "кто что делает и где человек"],
    marketing: ["Маркетинг", "поток лидов и узнаваемость"],
    sales: ["Продажи", "долгосрочные контракты"],
    chat: ["Чат с AI", "вопросы по цифрам"],
    team: ["Команда", "доступы и роли"]
  };

  function downloadCsv(filename, rows) {
    var body = rows.map(function (row) {
      return row.map(function (cell) {
        var text = String(cell == null ? "" : cell);
        if (/^[=+\-@]/.test(text)) text = "'" + text;
        return '"' + text.replace(/"/g, '""') + '"';
      }).join(";");
    }).join("\r\n");
    var blob = new Blob(["\ufeff" + body], { type: "text/csv;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = filename; document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(url); a.remove(); }, 500);
  }
  function safeHref(url) {
    try {
      var u = new URL(String(url || ""), window.location.origin);
      return (u.protocol === "http:" || u.protocol === "https:") ? u.href : "#";
    } catch (e) { return "#"; }
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c];
    });
  }
  function nf(n, digits) {
    var v = Number(n || 0);
    return new Intl.NumberFormat("ru-RU", { minimumFractionDigits: digits || 0, maximumFractionDigits: digits || 0 }).format(v);
  }
  function rub(n) { return nf(n) + " ₽"; }
  function rub2(n) { return nf(n, 2) + " ₽"; }
  function compact(n) {
    var v = Math.abs(Number(n || 0));
    if (v >= 1e9) return nf(n / 1e9, 2) + " млрд";
    if (v >= 1e6) return nf(n / 1e6, 2) + " млн";
    if (v >= 1e3) return nf(n / 1e3, 0) + " тыс.";
    return nf(n);
  }

  /* Два остатка денег: «по учёту (ОСВ 51)» и «по банку (последняя выписка)».
     Показываются даты источников и расхождение; если банка нет — «нет данных». */
  function moneyReconCard(money) {
    money = money || {};
    var a = money.accounting || {};
    var b = money.bank || {};
    var aKnown = a.known !== false && a.amount != null;
    var bKnown = !!b.known && b.amount != null;
    var aAmt = aKnown ? rub2(a.amount) : "нет данных";
    var bAmt = bKnown ? rub2(b.amount) : "нет данных";
    var diffAmt = (money.diff == null) ? "нет данных" : rub2(money.diff);
    var diffTone = (money.diff == null) ? "muted" : (Math.abs(money.diff) <= 1 ? "green" : "amber");
    var bBadge = !bKnown
      ? '<span class="badge badge-red">нет данных</span>'
      : (b.stale ? '<span class="badge badge-amber">устарел · ' + esc(b.age_text || "") + '</span>'
                 : '<span class="badge badge-green">актуально</span>');
    var accounts = (b.accounts || []).map(function (x) {
      var confirmed = x.confirmed !== false;
      var shown = confirmed && x.amount != null ? rub2(x.amount) : "нет данных";
      return '<span class="badge ' + (confirmed ? "badge-gray" : "badge-amber") + '">' + esc(x.bank || "") + " — " + shown + " на " + esc(dateShort(x.as_of)) + (confirmed ? "" : " · не подтверждён, не в итоге") + "</span>";
    }).join(" ");
    return '<article class="card span-12 money-recon">' +
      '<div class="card-head"><div><span class="kicker">Деньги · два остатка</span><h3 style="font-size:19px">По учёту и по банку</h3></div>' + bBadge + '</div>' +
      '<div class="money-grid">' +
        '<div class="money-cell"><div class="money-label">По учёту (ОСВ, счёт 51)</div><div class="money-value ' + (aKnown ? "" : "muted") + '">' + esc(aAmt) + '</div><div class="money-meta">' + (aKnown ? "источник: " + esc(a.source || "ОСВ · счёт 51") + " · на " + dateTimeFull(a.as_of) : "нет данных ОСВ по счёту 51") + '</div></div>' +
        '<div class="money-cell"><div class="money-label">По данным банков</div><div class="money-value ' + (!bKnown ? "muted" : (b.stale ? "amber" : "green")) + '">' + esc(bAmt) + '</div><div class="money-meta">' + (!bKnown ? "Ожидается прямое подтверждение обоих банков" : "источник: " + esc(b.source || "выписка") + " · на " + dateShort(b.as_of) + (b.stale ? " · возраст " + esc(b.age_text || "") : "") + (b.unconfirmed_total ? " · не подтверждено " + rub2(b.unconfirmed_total) + " (не в итоге)" : "")) + '</div></div>' +
        '<div class="money-cell"><div class="money-label">Расхождение</div><div class="money-value ' + diffTone + '">' + esc(diffAmt) + '</div><div class="money-meta">' + esc(money.diff_text || "") + '</div></div>' +
      '</div>' +
      (accounts ? '<div class="money-accounts">' + accounts + '</div>' : '') +
      '</article>';
  }

  function sourceStatus(snapshot, id) {
    var sources = (snapshot.freshness || {}).sources || [];
    var source = sources.find(function (item) { return item.id === id; });
    return source && source.known && !source.stale ? "за сегодня" : "нет подтверждения за сегодня";
  }

  function dateShort(s) {
    if (!s) return "—";
    var d = new Date(s);
    if (isNaN(d.getTime())) return "—";
    return d.toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", year: "numeric" });
  }
  function dateTime(s) {
    if (!s) return "—";
    var d = new Date(s);
    if (isNaN(d.getTime())) return "—";
    return d.toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit" }) + ", " +
      d.toLocaleTimeString("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit" });
  }
  function dateTimeFull(s) {
    if (!s) return "—";
    var d = new Date(s);
    if (isNaN(d.getTime())) return "—";
    return d.toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", year: "numeric" }) + ", " +
      d.toLocaleTimeString("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit" });
  }
  function initials(name) {
    return String(name || "?").trim().split(/\s+/).slice(0, 2).map(function (p) { return p.charAt(0).toUpperCase(); }).join("");
  }
  function roleLabel(role) {
    return ({ owner: "Владелец", accountant: "Бухгалтер", logist: "Логист", driver: "Машинист", viewer: "Наблюдатель" })[role] || role;
  }
  function cookie(name) {
    var m = document.cookie.match(new RegExp("(?:^|; )" + name.replace(/([.*+?^${}()|[\]\\])/g, "\\$1") + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : "";
  }

  function api(path, options) {
    options = options || {};
    var headers = Object.assign({ "Accept": "application/json" }, options.headers || {});
    if (options.body && typeof options.body !== "string") {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    if (options.method && options.method !== "GET") {
      headers["X-CSRF-Token"] = cookie("fin_csrf");
    }
    return fetch(path, {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: headers,
      body: options.body
    }).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = { detail: text }; }
        if (response.status === 401) {
          window.location.href = "/login";
          throw new Error("Требуется вход");
        }
        if (!response.ok) {
          var detail = (data && data.detail) || ("Ошибка " + response.status);
          throw new Error(typeof detail === "string" ? detail : "Ошибка запроса");
        }
        return data;
      });
    });
  }

  function toast(message, bad) {
    var el = $("#toast");
    el.textContent = message;
    el.className = "toast show" + (bad ? " bad" : "");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(function () { el.className = "toast"; }, 3600);
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("fin-theme-studio2", theme); } catch (e) {}
    var btn = $("#menu-theme");
    if (btn) {
      btn.innerHTML = '<svg class="icon"><use href="' + (theme === "light" ? "#i-moon" : "#i-sun") + '"/></svg> ' +
        (theme === "light" ? "Тёмная тема" : "Светлая тема");
    }
  }
  function initTheme() {
    var saved = null;
    try { saved = localStorage.getItem("fin-theme-studio2"); } catch (e) {}
    if (saved === "light" || saved === "dark") return applyTheme(saved);
    applyTheme("dark");
  }

  function openModal(html) {
    var root = $("#modal-root");
    root.innerHTML = '<div class="modal-back" id="modal-back"><div class="modal" role="dialog" aria-modal="true">' + html + "</div></div>";
    var back = $("#modal-back");
    back.addEventListener("click", function (e) { if (e.target === back) closeModal(); });
    document.addEventListener("keydown", modalEsc);
    setTimeout(function () { var first = $(".modal input, .modal select, .modal button"); if (first) first.focus(); }, 30);
    return $(".modal");
  }
  function closeModal() {
    $("#modal-root").innerHTML = "";
    document.removeEventListener("keydown", modalEsc);
  }
  function modalEsc(e) { if (e.key === "Escape") closeModal(); }

  function closeMenus() {
    var menu = $("#user-menu");
    if (menu) menu.classList.add("hidden");
    var btn = $("#user-btn");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  function renderUser() {
    var u = state.me;
    if (!u) return;
    $("#user-avatar").textContent = initials(u.name);
    $("#user-name").textContent = u.name.split(" ")[0];
    $("#menu-name").textContent = u.name;
    $("#menu-role").textContent = u.email + " · " + roleLabel(u.role);
    $$('[data-page="evrika"]').forEach(function (link) { link.classList.toggle("hidden", !["owner", "accountant"].includes(u.role)); });
    $('[data-page="mail"]').classList.toggle("hidden", u.role !== "owner");
    var team = $("#team-link");
    var menuTeam = $("#menu-team");
    var bottomTeam = $("#bottom-team");
    var sync = $("#sync-btn");
    if (u.role === "owner") {
      if (team) team.classList.remove("hidden");
      if (menuTeam) menuTeam.classList.remove("hidden");
      if (bottomTeam) bottomTeam.classList.remove("hidden");
      if (sync) sync.classList.toggle("hidden", !(state.syncEnabled || state.remoteSync));
    } else {
      if (team) team.classList.add("hidden");
      if (menuTeam) menuTeam.classList.add("hidden");
      if (sync) sync.classList.add("hidden");
    }
    if (u.must_change) {
      setTimeout(function () { openChangePassword(true); }, 500);
    }
  }

  function renderLive() {
    var s = state.snapshot;
    var pill = $("#live-pill");
    var text = $("#live-text");
    if (!s) {
      pill.className = "live-pill bad";
      text.textContent = "нет данных";
      return;
    }
    var synced = s.osv && s.osv.synced_at;
    var fr = s.freshness || {};
    var stale = !!fr.stale;
    var osvStatus = sourceStatus(s, "osv");
    pill.className = "live-pill" + (synced && osvStatus === "за сегодня" ? "" : " warn");
    text.textContent = synced ? ("ОСВ " + dateTimeFull(synced) + " МСК · " + osvStatus) : "ОСВ: нет синхронизации";
    var ss = $("#ss-osv");
    if (ss) ss.textContent = synced ? dateTimeFull(synced) : "—";
    var bankStatus = $("#side-bank-status");
    if (bankStatus) {
      var bankLabel = sourceStatus(s, "balance_alfa");
      bankStatus.textContent = bankLabel;
      bankStatus.parentNode.querySelector(".dot").className = "dot " + (bankLabel === "за сегодня" ? "dot-green" : "dot-amber");
    }
    var banner = $("#stale-banner");
    if (banner) {
      if (stale && fr.banner) {
        banner.className = "stale-banner";
        banner.innerHTML = '<svg class="icon"><use href="#i-alert"/></svg><span>' + esc(fr.banner) + '</span>';
      } else {
        banner.className = "stale-banner hidden";
        banner.innerHTML = "";
      }
    }
  }

  function navTo(page) {
    if (!PAGES[page]) page = "pulse";
    if (page === "team" && (!state.me || state.me.role !== "owner")) page = "pulse";
    if (state.me && state.me.role === "driver" && page !== "shifts") page = "shifts";
    if (state.me && state.me.role === "logist" && ["pulse", "shifts", "documents", "chat", "processes", "data", "growth", "agents", "marketing", "sales"].indexOf(page) === -1) page = "pulse";
    window.location.hash = "#/" + page;
  }

  function setActive(page) {
    $$("#main-nav a, .bottom-nav a").forEach(function (a) {
      a.classList.toggle("active", a.getAttribute("data-page") === page);
    });
  }

  function renderShellTitle(page) {
    var title = PAGES[page] || PAGES.pulse;
    $("#page-title").textContent = title[0];
    $("#page-sub").textContent = title[1];
    document.title = title[0] + " — Финансы ООО «Результат»";
  }

  function loadSnapshot(silent) {
    return api("/api/snapshot").then(function (data) {
      state.snapshot = data;
      state.lastLoad = Date.now();
      renderLive();
      if (!silent || state.page !== "chat") renderPage();
      return data;
    }).catch(function (e) {
      if (!silent) {
        $("#view").innerHTML = '<div class="card"><div class="card-head"><div><span class="kicker">Нет связи</span><h3>Не удалось загрузить данные</h3></div></div><p class="card-note">' + esc(e.message) + ". Проверьте, что сервер приложения запущен.</p></div>";
      }
    });
  }

  function renderPage() {
    var page = state.page;
    setActive(page);
    renderShellTitle(page);
    closeMenus();
    if (page === "mail") { renderMailbox(); return; }
    if (page === "evrika") { renderKontur(page); return; }
    if (!state.snapshot && page !== "team" && page !== "treasury" && page !== "autopilot" && page !== "shifts" && page !== "processes") {
      $("#view").innerHTML = '<div class="card"><p class="card-note">Загружаем данные Контура…</p></div>';
      loadSnapshot().then(renderPage);
      return;
    }
    if (page === "pulse") renderPulse();
    else if (page === "ledger") renderLedger();
    else if (page === "money") renderMoney();
    else if (page === "reports") renderReports();
    else if (page === "opu" || page === "odds") renderFinancialReport(page);
    else if (page === "management") renderManagement();
    else if (page === "treasury") renderTreasury();
    else if (page === "autopilot") renderAutopilot();
    else if (page === "shifts") renderShifts();
    else if (page === "taxes") renderTaxes();
    else if (page === "acts") renderActs();
    else if (page === "documents") renderDocuments();
    else if (page === "processes") renderProcesses();
    else if (page === "data") renderDataHealth();
    else if (page === "growth") renderGrowth();
    else if (page === "agents") renderAgents();
    else if (page === "marketing") renderMarketing();
    else if (page === "sales") renderSales();
    else if (page === "chat") renderChat();
    else if (page === "team") renderTeam();
    else renderPulse();
  }

  function head(title, sub, meta) {
    var metaHtml = esc(meta || "").replace(/&lt;br\s*\/?&gt;/gi, "<br>").replace(/\n/g, "<br>");
    return '<div class="page-head"><div><h2>' + esc(title) + "</h2><p>" + esc(sub) + '</p></div><div class="head-meta">' + metaHtml + "</div></div>";
  }

  function statusDot(status) {
    return status === "live" ? "dot-green" : status === "partial" ? "dot-amber" : "dot-red";
  }

  /* ================= PULSE ================= */
  function renderPulse() {
    var s = state.snapshot;
    var m = s.metrics;
    var money = s.money || {};
    var mb = money.bank || {};
    var ma = money.accounting || {};
    var risks = (s.risks || []).slice(0, 4);
    var osv = s.osv || {};
    var bank = s.bank || {};
    var actual = s.cash_confirmed ? (s.cash_actual || null) : null;
    var accounts = bank.accounts || [];
    var alfa = accounts.filter(function (x) { return /АЛЬФА/i.test(x.bank || ""); })[0] || {};
    var vtb = accounts.filter(function (x) { return /ВТБ/i.test(x.bank || ""); })[0] || {};
    var bankOps = s.bank_operations || {};
    var docs = s.documents || {};
    var loans = s.loans || {};
    var meta = "ОСВ: " + (s.meta.synced_at ? dateTimeFull(s.meta.synced_at) : "нет") + "<br>Контур · только чтение";
    var ingestNote = state.syncEnabled
      ? "ОСВ и банк обновляются кнопкой «Синхр.», оплаты — «Проверить оплаты» в Казначействе."
      : state.remoteSync ? "Кнопка «Синхр.» запрашивает выгрузку у офисного Mac."
      : "Приём запросов на обновление не настроен.";

    var kpis = [
      { label: "Выручка без НДС", value: rub(m.revenue_net), sub: "с НДС " + compact(m.revenue_gross), foot: "ОСВ · 90.01/90.03", tone: "mint", bar: 100 },
      { label: "Кредиторка 60", value: rub(m.ap_credit), sub: "авансы поставщикам " + compact(m.ap_debit), foot: "ОСВ · 60 Кт", tone: "red", bar: Math.min(100, (m.ap_credit / Math.max(m.ap_credit, 1)) * 100) },
      { label: "Дебиторка 62", value: rub(m.ar_debit), sub: "62 Кт " + compact(m.ar_credit), foot: "ОСВ · 62", tone: "amber", bar: 100 },
      { label: "Деньги · банк", value: mb.known ? rub(mb.amount) : "нет данных", sub: (ma.known !== false ? "по учёту (ОСВ 51) " + compact(ma.amount) : "нет данных ОСВ") + (mb.known ? " · выписка на " + dateShort(mb.as_of) : " · ожидается ответ банка"), foot: mb.known ? (mb.stale ? "выписка устарела · " + (mb.age_text || "") : "последняя выписка") : "банк не подтверждён", tone: mb.known ? (mb.stale ? "amber" : "green") : "amber", bar: 100 }
    ];
    var kpiHtml = kpis.map(function (k) {
      return '<article class="card kpi span-3"><div class="card-head"><div><span class="kicker">' + esc(k.label) + '</span><div class="kpi-value ' + (k.tone === "red" ? "red" : k.tone === "amber" ? "amber" : k.tone === "green" ? "green" : "") + '">' + esc(k.value) + '</div><div class="kpi-sub">' + esc(k.sub) + '</div><div class="kpi-foot"><span class="dot dot-' + (k.tone === "red" ? "red" : k.tone === "amber" ? "amber" : "green") + '"></span>' + esc(k.foot) + "</div></div></div></article>";
    }).join("");

    var riskHtml = risks.map(function (r) {
      return '<div class="list-item"><span class="risk-sev ' + esc(r.severity) + '"></span><div class="li-body"><div class="li-title">' + esc(r.title) + '</div><div class="li-detail">' + esc(r.detail) + '</div></div><div class="li-amount">' + compact(r.amount) + "</div></div>";
    }).join("");

    function currentSource(src) {
      return src.status === "live" && sourceStatus(s, "context_" + (src.id || src.name)) === "за сегодня";
    }
    var confirmedCount = (s.sources || []).filter(currentSource).length;
    var sources = (s.sources || []).map(function (src) {
      var status = src.status === "live" && !currentSource(src) ? "partial" : src.status;
      return '<span title="' + esc(src.detail || "") + '" class="badge ' + (status === "live" ? "badge-green" : status === "partial" ? "badge-amber" : "badge-red") + '"><span class="dot ' + statusDot(status) + '"></span>' + esc(src.name) + "</span>";
    }).join(" ");

    $("#view").innerHTML =
      head("Финансовый пульс", "что произошло в учёте и где риск", meta) +
      '<div class="grid">' + kpiHtml + "</div>" +
      (["owner","accountant"].includes(state.me.role) ? '<article id="fleet-overview" class="card fleet-card"><h3>Выручка по машинам</h3></article>' : '') +
      '<div class="grid" style="margin-top:14px">' + moneyReconCard(money) + "</div>" +
      '<div class="grid" style="margin-top:14px">' +
        '<article class="card span-7"><div class="card-head"><div><span class="kicker">Данные</span><h3 style="font-size:19px">На дату и время</h3></div><span class="badge badge-green">снимок</span></div>' +
          '<div class="recon">' +
            '<div class="recon-row"><span>ОСВ · Эврика</span><span></span><span class="v">' + (s.meta.synced_at ? dateTimeFull(s.meta.synced_at) : "—") + '</span><span class="d">' + sourceStatus(s, "osv") + '</span></div>' +
            '<div class="recon-row"><span>Выписка банка</span><span></span><span class="v">' + (bankOps.synced_at ? dateTimeFull(bankOps.synced_at) : "—") + '</span><span class="d">' + sourceStatus(s, "bank_operations") + '</span></div>' +
            '<div class="recon-row"><span>Остаток банка</span><span></span><span class="v">' + (mb.known ? dateShort(mb.as_of) : "—") + '</span><span class="d">' + (mb.known ? (mb.stale ? "устарел · " + esc(mb.age_text || "") : "актуально") : "нет данных") + '</span></div>' +
            '<div class="recon-row"><span>ЕНС · Экстерн</span><span></span><span class="v">' + (s.ens_balance && s.ens_balance.balance != null ? rub2(s.ens_balance.balance) : "—") + '</span><span class="d">' + dateShort((s.ens_balance || {}).as_of) + '</span></div>' +
            '<div class="recon-row"><span>Документы</span><span></span><span class="v">' + (docs.synced_at ? dateTimeFull(docs.synced_at) : "—") + '</span><span class="d">Google Диск</span></div>' +
          '</div>' +
          '<p class="card-note">Все суммы на этом экране — на указанное время. ' + ingestNote + '</p></article>' +
        '<article class="card span-5"><div class="card-head"><div><span class="kicker">Что не закрыто</span><h3 style="font-size:19px">Требует проверки</h3></div><span class="badge badge-amber">' + (osv.warnings || []).length + " замеч.</span></div>" +
          '<div class="list">' + (osv.warnings || []).map(function (w) { return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">' + esc(w) + "</div></div></div>"; }).join("") + "</div>" +
          '<p class="card-note">Без отдельной строки в ОСВ за выбранный период: <strong>' + esc((osv.missing_accounts || []).join(", ") || "—") + "</strong>.</p></article>" +
      "</div>" +
      '<div class="grid" style="margin-top:14px">' +
        '<article class="card span-7"><div class="card-head"><div><span class="kicker">Топ-риски</span><h3 style="font-size:19px">Что требует решения</h3></div><a class="btn btn-sm" href="#/chat">Спросить AI</a></div><div class="list">' + riskHtml + "</div></article>" +
        '<article class="card span-5"><div class="card-head"><div><span class="kicker">Источники</span><h3 style="font-size:19px">Источники данных</h3></div><span class="badge ' + (confirmedCount === (s.sources || []).length && confirmedCount ? "badge-green" : "badge-amber") + '">' + confirmedCount + " из " + (s.sources || []).length + " за сегодня</span></div>" +
          '<div style="display:flex;flex-wrap:wrap;gap:6px">' + sources + "</div>" +
          '<details class="card-note"><summary>Дата и результат по каждому источнику</summary>' +
          (s.sources || []).map(function (src) {
            return '<p><strong>' + esc(src.name) + '</strong> · ' + esc(src.detail || "") +
              '. Проверено: ' + esc(src.last_sync ? dateTimeFull(src.last_sync) + " МСК" : "нет данных") + '</p>';
          }).join("") + '</details>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px"><a class="btn btn-primary" href="#/chat">Открыть чат</a><a class="btn" href="#/ledger">Смотреть ОСВ</a></div></article>' +
      "</div>";
    var overview=$("#fleet-overview");
    if (overview) api("/api/management/reports/opu").then(d=>{
      if (!overview.isConnected) return;
      overview.innerHTML='<div class="card-head"><div><span class="kicker">'+esc(d.period_from)+' — '+esc(d.period_to)+'</span><h3>Выручка парка без НДС</h3></div><a class="btn" href="#/opu">Открыть ОПУ ↗</a></div><div class="big">'+rub2(d.rows.reduce((n,r)=>n+r.revenue,0))+'</div>';
    }).catch(e=>{if(overview.isConnected)overview.textContent=e.message;});

  }

  /* ================= LEDGER ================= */
  function konturLink(url, label) {
    try {
      var source = new URL(url);
      if (source.protocol === "https:") return '<a target="_blank" rel="noopener noreferrer" href="' + esc(source.href) + '">' + esc(label) + '</a>';
    } catch (_) {}
    return esc(label);
  }

  function renderMailbox() {
    var view = $("#view");
    if (!state.me || state.me.role !== "owner") { view.textContent = "Почта доступна владельцу"; return; }
    var shell = '<article class="card"><div class="card-head"><h3>Входящие</h3>' +
      '<a class="btn" rel="noopener noreferrer" target="_blank" href="https://e.mail.ru/inbox/">Открыть Mail.ru</a></div>';
    if (!view.querySelector("#mail-content")) view.innerHTML = shell + '<div id="mail-content">Загружаем письма…</div></article>';
    var target = $("#mail-content");
    if (target.querySelector("textarea:focus") || target.querySelector("textarea")?.value) return;
    Promise.all([api("/api/mailbox"),api("/api/mailbox/tasks")]).then(function ([d,tasks]) {
      if (!target.isConnected || target.querySelector("textarea:focus") || target.querySelector("textarea")?.value) return;
      var folders=d.folders.map(f=>konturLink(f.url,f.name)).join(" · ");
      function draw(){
        var selected=d.items.find(r=>r.url===state.mailUrl);
        function history(t){
          return '<article class="mail-result"><strong>'+esc(t.instruction)+'</strong><p>'+
            (t.result ? esc(t.result) : t.state==="working" ? "В работе" : "В очереди")+'</p></article>';
        }
        target.innerHTML='<p class="card-note">'+esc(d.account)+' · '+esc(dateTimeFull(d.synced_at))+' МСК</p>'+
          (selected ? '<button type="button" id="mail-back" class="btn">← Входящие</button><h3>'+esc(selected.subject || "Без темы")+'</h3>'+
            '<p>'+esc(selected.sender)+' · '+esc(selected.date)+'</p><p>'+konturLink(selected.url,"Прочитать оригинал в Mail.ru ↗")+'</p>'+
            '<form class="mail-task"><label for="mail-instruction">Задание по письму</label><textarea id="mail-instruction" required maxlength="2500" rows="3" placeholder="Например, подготовь ответ или выдели сроки и документы"></textarea>'+
            '<button class="btn btn-primary" type="submit">Передать задание</button><span role="status"></span></form>'+
            tasks.filter(t=>t.url===selected.url).map(history).join("") :
            '<details><summary>Папки Mail.ru</summary><p>'+folders+'</p></details><div class="table-wrap"><table class="data"><thead><tr><th>Дата</th><th>Отправитель</th><th>Тема</th></tr></thead><tbody>'+
            d.items.map((r,i)=>'<tr><td>'+esc(r.date)+'</td><td>'+esc(r.sender)+'</td><td><button class="mail-subject" data-letter="'+i+'">'+esc(r.subject||"Без темы")+'</button></td></tr>').join("")+
            '</tbody></table></div>'+(tasks.length?'<details><summary>Все задания по письмам</summary>'+tasks.map(t=>'<h4>'+esc(t.subject)+'</h4>'+history(t)).join("")+'</details>':''));
        target.querySelectorAll("[data-letter]").forEach(b=>b.onclick=()=>{state.mailUrl=d.items[Number(b.dataset.letter)].url;draw();});
        if (!selected) return;
        target.querySelector("#mail-back").onclick=()=>{state.mailUrl=null;draw();};
        var form=target.querySelector("form"), key=crypto.randomUUID();
        form.onsubmit=async function(e){
          e.preventDefault(); var instruction=form.querySelector("textarea").value.trim();
          if (!instruction) return;
          var btn=form.querySelector("button");btn.disabled=true;
          try {
            var t=await api("/api/mailbox/tasks",{method:"POST",body:{url:selected.url,instruction:instruction,request_id:key}});
            tasks.unshift({id:t.id,url:selected.url,subject:selected.subject,instruction:instruction,state:"queued"});
            draw();
          } catch(err){form.querySelector("[role=status]").textContent=err.message;btn.disabled=false;}
        };
      }
      draw();
    }).catch(function (e) { if (target.isConnected) target.textContent = e.message; });
  }

  function renderKontur(page) {
    var view = $("#view");
    if (view.dataset.kontur === page && view.querySelector("[data-kontur-active]")) return;
    view.dataset.kontur = page;
    view.innerHTML = '<article class="card" data-kontur-active><p>Загружаем…</p></article>';
    api("/api/kontur/sections").then(function (d) {
      if (state.page !== page) return;
      var note = '<p class="card-note">Снимок на ' + esc(dateTimeFull(d.synced_at)) + ' МСК</p>';
      view.innerHTML = '<article class="card" data-kontur-active>' + note +
          '<p>Периоды и фильтры соответствуют открытым представлениям Эврики. В длинных списках показаны загруженные строки.</p>' +
          Array.from(new Set(d.sections.map(function (s) { return s.group; }))).map(function (group) {
            return '<details class="card"><summary><strong>' + esc(group) + '</strong></summary>' +
              d.sections.filter(function (s) { return s.group === group; }).map(function (s) {
                var table = s.rows.length ? '<div class="table-wrap"><table class="data"><tbody>' + s.rows.map(function (r) {
                  var tag = r.header ? "th" : "td";
                  return "<tr>" + r.cells.map(function (c) { return "<" + tag + ">" + esc(c).replace(/\n/g, "<br>") + "</" + tag + ">"; }).join("") + "</tr>";
                }).join("") + "</tbody></table></div>" : "";
                return '<details class="card"><summary>' + esc(s.name) + '</summary><p class="card-note">' +
                  esc([s.warning, s.synced_at && dateTimeFull(s.synced_at), ...s.notes].filter(Boolean).join(" · ")) + '</p>' +
                  table + '<p>' + konturLink(s.url, "Открыть в Эврике") + '</p></details>';
              }).join("") + '</details>';
          }).join("") + '</article>';
    }).catch(function (e) {
      if (state.page === page) view.innerHTML = '<article class="card">' + esc(e.message) + '</article>';
    });
  }

  function renderLedger() {
    var s = state.snapshot;
    var osv = s.osv || {};
    var accounts = osv.accounts || [];
    var sourceRows = Array.isArray(osv.source_rows) ? osv.source_rows : accounts;
    var meta = "Счетов: " + accounts.length + "<br>Строк в источнике: " + (osv.row_count == null ? "—" : esc(osv.row_count)) +
      "<br>Источник: " + esc(osv.source || "Эврика") + "<br>" + (osv.synced_at ? dateTimeFull(osv.synced_at) + " МСК" : "");
    function rowName(a) { return a.name || (a.number ? "" : "Строка без номера счёта"); }
    function matches(a) {
      return (a.number + " " + rowName(a)).toLowerCase().includes(state.ledgerFilter.trim().toLowerCase());
    }
    function amount(value) { return value == null ? "—" : rub2(value); }

    $("#view").innerHTML =
      head("Оборотно-сальдовая ведомость", "все счета, которые вернула Эврика", meta) +
      '<div class="card">' +
        '<div class="table-tools"><div class="search"><svg class="icon"><use href="#i-search"/></svg><input id="ledger-search" placeholder="Счёт или название" value="' + esc(state.ledgerFilter) + '"></div><span class="muted-count">' + sourceRows.filter(matches).length + " из " + sourceRows.length + " строк</span><button class='btn btn-sm' type='button' id='ledger-csv'>CSV</button></div>" +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Счёт</th><th>Название</th><th style="text-align:right">Оборот Дт</th><th style="text-align:right">Оборот Кт</th><th style="text-align:right">Сальдо Дт</th><th style="text-align:right">Сальдо Кт</th></tr></thead><tbody id="ledger-body">' +
          sourceRows.map(function (a) {
            return '<tr data-ledger-row' + (matches(a) ? "" : " hidden") + '><td class="account">' + esc(a.number || "—") + '</td><td class="name">' + esc(rowName(a)) + '</td><td class="num">' + amount(a.turnover_debit) + '</td><td class="num">' + amount(a.turnover_credit) + '</td><td class="num">' + amount(a.outgoing_debit) + '</td><td class="num">' + amount(a.outgoing_credit) + "</td></tr>";
          }).join("") +
        "</tbody></table></div>" +
        '<p class="card-note">ОСВ — источник правды по учёту. Если счёт отсутствует, показатель не рассчитывается: <strong>' + esc((osv.missing_accounts || []).join(", ") || "—") + "</strong>.</p>" +
      "</div>" +
      ((osv.warnings || []).length ? '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Предупреждения</span><h3 style="font-size:18px">Что видит система</h3></div></div><div class="list">' + osv.warnings.map(function (w) { return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">' + esc(w) + "</div></div></div>"; }).join("") + "</div></div>" : "");

    var csv = $("#ledger-csv");
    if (csv) csv.addEventListener("click", function () {
      downloadCsv("osv-" + isoToday() + ".csv", [["Счёт", "Название", "Оборот Дт", "Оборот Кт", "Сальдо Дт", "Сальдо Кт"]].concat(sourceRows.filter(matches).map(function (a) {
        return [a.number, rowName(a), a.turnover_debit, a.turnover_credit, a.outgoing_debit, a.outgoing_credit];
      })));
    });
    var input = $("#ledger-search");
    if (input) {
      input.addEventListener("input", function () {
        state.ledgerFilter = input.value;
        var rows = $$("#ledger-body tr[data-ledger-row]");
        rows.forEach(function (tr, index) { tr.hidden = !matches(sourceRows[index]); });
        $("#view .muted-count").textContent = sourceRows.filter(matches).length + " из " + sourceRows.length + " строк";
      });
    }
  }

  /* ================= AUTOPILOT ================= */
  function loadAutopilot() {
    return api("/api/autopilot").then(function (data) {
      state.autopilot = data;
      if (state.page === "autopilot") renderAutopilot();
      return data;
    }).catch(function (e) {
      $("#view").innerHTML = '<div class="card"><div class="card-head"><div><span class="kicker">Автопилот</span><h3>Нет связи</h3></div></div><p class="card-note">' + esc(e.message) + '</p></div>';
    });
  }

  function autopilotStatusLabel(status) {
    return ({ blocked: "заблокировано", active: "активно", ok: "в норме", scheduled: "запланировано",
      overdue: "просрочено", register_created: "ЗРС/реестр созданы", request_created: "ЗРС создана",
      approved: "согласовано", queued: "в очереди", paid: "оплачено", matched: "сверено",
      cancelled: "отменено" })[status] || status;
  }

  function autopilotBadge(status) {
    var cls = status === "active" || status === "ok" || status === "paid" ? "badge-green"
      : status === "blocked" || status === "overdue" ? "badge-red"
      : status === "register_created" || status === "approved" ? "badge-blue" : "badge-amber";
    return '<span class="badge ' + cls + '">' + esc(autopilotStatusLabel(status)) + '</span>';
  }

  function renderAutopilot() {
    if (!state.autopilot) {
      $("#view").innerHTML = head("Автопилот", "регулярные платежи · безопасный режим", "загрузка…") +
        '<div class="card"><p class="card-note">Загружаем правила и календарь…</p></div>';
      loadAutopilot();
      return;
    }
    var d = state.autopilot;
    var rules = d.rules || [];
    var occ = d.occurrences || [];
    var s = d.summary || {};
    var canEdit = state.me && (state.me.role === "owner" || state.me.role === "accountant");
    var next = s.next || {};
    var nOcc = s.occurrences || {};
    var ruleHtml = rules.map(function (r) {
      var amount = r.amount == null ? "уточнить" : rub2(r.amount);
      var schedule = r.schedule === "monthly" ? ("каждый месяц, " + r.day + "-е") : (r.schedule === "threshold" ? "по порогу баланса" : "уточнить");
      var actions = "";
      if (canEdit && r.contract_status !== "verified") {
        actions += '<button class="btn" type="button" data-auto-verify="' + r.id + '">Привязать договор</button>';
        actions += '<button class="btn" type="button" data-auto-upload="' + r.id + '">Загрузить PDF</button>';
      }
      if (canEdit && r.kind === "fuel") {
        actions += '<button class="btn" type="button" data-auto-balance="' + r.id + '">Ввести баланс карты</button>';
      }
      if (canEdit && r.contract_status === "verified" && !r.auto_pay) {
        actions += '<button class="btn" type="button" data-auto-arm="' + r.id + '">Разрешить автооплату</button>';
      }
      return '<article class="card span-6"><div class="card-head"><div><span class="kicker">' + esc(r.code) + '</span><h3 style="font-size:20px">' + esc(r.name) + '</h3></div>' + autopilotBadge(r.status) + '</div>' +
        '<div class="list"><div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-bank"/></svg></span><div class="li-body"><div class="li-title">' + esc(r.counterparty) + '</div><div class="li-detail">' + esc(r.project) + ' · ' + esc(r.article) + ' · ' + esc(schedule) + '</div></div><span class="li-amount">' + amount + '</span></div>' +
        '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-docs"/></svg></span><div class="li-body"><div class="li-title">Основание</div><div class="li-detail">' + esc(r.contract_ref || "не привязано") + '</div></div></div></div>' +
        (r.notes ? '<p class="card-note">' + esc(r.notes) + '</p>' : '') +
        (actions ? '<div class="treasury-actions">' + actions + '</div>' : '') + '</article>';
    }).join("");
    var rows = occ.slice(0, 80).map(function (o) {
      var canCreate = canEdit && !o.request_id && o.status !== "cancelled";
      return '<tr><td>' + dateShort(o.due_date) + '</td><td>' + esc(o.rule_code) + '</td><td>' + (o.amount == null ? "уточнить" : rub2(o.amount)) + '</td><td>' + autopilotBadge(o.status) + '</td><td>' + (o.request_id ? ('З-' + String(o.request_id).padStart(4, "0")) : "—") + '</td><td>' + (canCreate ? '<button class="btn btn-small" type="button" data-auto-create="' + o.id + '">Создать ЗРС</button>' : "") + '</td></tr>';
    }).join("");
    var banner = '<div class="card" style="border-color:rgba(230,193,124,.45)"><div class="card-head"><div><span class="kicker">Безопасный режим</span><h3 style="font-size:20px">Банковский исполнитель не подключён</h3></div><span class="badge badge-amber">dry-run</span></div><p class="card-note">Автопилот ведёт календарь, проверяет основание, создаёт ЗРС и реестры. Подписание и отправка платежа в банк не выполняются: нужен отдельный защищённый исполнитель Альфа-Бизнес + УКЭП. Никаких фиктивных «оплачено».</p></div>';
    var kpi = '<div class="grid">' +
      '<article class="card span-3 kpi"><div class="kicker">Правил</div><div class="kpi-value">' + rules.length + '</div><div class="kpi-sub">' + (s.rules && s.rules.active || 0) + ' активно · ' + (s.rules && s.rules.blocked || 0) + ' заблокировано</div></article>' +
      '<article class="card span-3 kpi"><div class="kicker">Следующий платёж</div><div class="kpi-value mint">' + (next.due_date ? dateShort(next.due_date) : "—") + '</div><div class="kpi-sub">' + esc(next.name || "нет") + '</div></article>' +
      '<article class="card span-3 kpi"><div class="kicker">Просрочено</div><div class="kpi-value red">' + ((s.past_due && s.past_due.count) || 0) + '</div><div class="kpi-sub">' + ((s.past_due && s.past_due.sum) ? rub2(s.past_due.sum) : "0 ₽") + '</div></article>' +
      '<article class="card span-3 kpi"><div class="kicker">Календарь до</div><div class="kpi-value blue">' + esc((d.summary && d.summary.through) || "31.12.2027") + '</div><div class="kpi-sub">' + occ.length + ' платежей</div></article></div>';
    var actions = canEdit ? '<div class="treasury-actions" style="margin:12px 0"><button class="btn btn-primary" type="button" id="autopilot-run">Прогнать автопилот сейчас</button></div>' : "";
    $("#view").innerHTML = head("Автопилот", "регулярные платежи · договоры · календарь до 2027", "режим: dry-run<br>оплата: не подключена") + banner + kpi + actions +
      '<div class="grid">' + (ruleHtml || '<div class="card span-12"><p class="card-note">Правил пока нет.</p></div>') + '</div>' +
      '<div class="card"><div class="card-head"><div><span class="kicker">Календарь</span><h3 style="font-size:19px">Платежи по правилам</h3></div><span class="badge">' + occ.length + '</span></div>' +
      '<div style="overflow-x:auto"><table class="table"><thead><tr><th>Дата</th><th>Правило</th><th>Сумма</th><th>Статус</th><th>ЗРС</th><th></th></tr></thead><tbody>' + (rows || '<tr><td colspan="6">Пока нет запланированных платежей</td></tr>') + '</tbody></table></div></div>' +
      '<p class="card-note">Правило становится активным после привязки проверенного договора/основания. Автооплата дополнительно требует защищённый банковский исполнитель и отдельное включение.</p>';

    $$("[data-auto-verify]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-auto-verify");
        var ref = prompt("Укажи договор/основание (номер, дата, файл):");
        if (!ref) return;
        b.disabled = true;
        api("/api/autopilot/rules/" + id + "/verify", { method: "POST", body: { doc_ref: ref } }).then(function () {
          toast("Основание привязано"); state.autopilot = null; renderAutopilot();
        }).catch(function (e) { toast(e.message, true); b.disabled = false; });
      });
    });
    $$("[data-auto-balance]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-auto-balance");
        var value = prompt("Остаток топливной карты, ₽:");
        if (!value) return;
        b.disabled = true;
        api("/api/autopilot/rules/" + id + "/balance", { method: "POST", body: { balance: Number(value) } }).then(function () {
          toast("Баланс обновлён"); state.autopilot = null; renderAutopilot();
        }).catch(function (e) { toast(e.message, true); b.disabled = false; });
      });
    });
    $$("[data-auto-upload]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-auto-upload");
        var input = document.createElement("input");
        input.type = "file"; input.accept = "application/pdf,.pdf";
        input.onchange = function () {
          var file = input.files && input.files[0];
          if (!file) return;
          var reader = new FileReader();
          reader.onload = function () {
            var b64 = String(reader.result || "").split(",")[1] || "";
            b.disabled = true;
            api("/api/autopilot/rules/" + id + "/contract", { method: "POST", body: { filename: file.name, content_b64: b64 } }).then(function () {
              toast("Договор загружен и привязан"); state.autopilot = null; renderAutopilot();
            }).catch(function (e) { toast(e.message, true); b.disabled = false; });
          };
          reader.readAsDataURL(file);
        };
        input.click();
      });
    });
    $$("[data-auto-arm]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-auto-arm");
        if (!confirm("Разрешить автооплату по этому правилу? Платёж всё равно выполнит только защищённый банковский адаптер.")) return;
        b.disabled = true;
        api("/api/autopilot/rules/" + id + "/arm", { method: "POST", body: { auto_pay: true } }).then(function (r) {
          toast(r.bank_executor_ready ? "Автооплата разрешена" : "Правило разрешено; банк-исполнитель ещё не подключён");
          state.autopilot = null; renderAutopilot();
        }).catch(function (e) { toast(e.message, true); b.disabled = false; });
      });
    });
    $$("[data-auto-create]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-auto-create");
        if (!confirm("Создать ЗРС и реестр по этому платежу? Оплата не будет выполнена.")) return;
        b.disabled = true;
        api("/api/autopilot/occurrences/" + id + "/create", { method: "POST", body: {} }).then(function () {
          toast("ЗРС и реестр созданы"); state.autopilot = null; renderAutopilot();
        }).catch(function (e) { toast(e.message, true); b.disabled = false; });
      });
    });
    var run = $("#autopilot-run");
    if (run) run.addEventListener("click", function () {
      run.disabled = true; toast("Прогоняю безопасный автопилот…");
      api("/api/autopilot/run", { method: "POST", body: {} }).then(function (r) {
        toast("Прогон: создано " + (r.created || 0) + ", заблокировано " + (r.blocked || 0));
        state.autopilot = null; renderAutopilot();
      }).catch(function (e) { toast(e.message, true); run.disabled = false; });
    });
  }

  /* ================= SHIFTS ================= */
  function currentMonth() {
    var d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
  }

  function loadShifts() {
    var month = state.shiftMonth || currentMonth();
    state.shiftMonth = month;
    return Promise.all([
      api("/api/shifts?month=" + encodeURIComponent(month)),
      state.shiftOptions ? Promise.resolve({ projects: state.shiftOptions }) : api("/api/shifts/options")
    ]).then(function (res) {
      state.shifts = res[0].items || [];
      state.shiftOptions = res[1] || {};
      if (state.page === "shifts") renderShifts();
    }).catch(function (e) {
      $("#view").innerHTML = '<div class="card"><div class="card-head"><div><span class="kicker">Смены</span><h3>Нет доступа</h3></div></div><p class="card-note">' + esc(e.message) + '</p></div>';
    });
  }

  function shiftStatusBadge(status) {
    var cls = status === "approved" ? "badge-green" : status === "rejected" ? "badge-red" : "badge-amber";
    return '<span class="badge ' + cls + '">' + ({ approved: "утверждена", rejected: "отклонена", submitted: "на проверке" }[status] || status) + '</span>';
  }

  function renderShifts() {
    if (!state.shifts) {
      $("#view").innerHTML = head("Смены", "часы машинистов · проекты и объекты", "загрузка…") +
        '<div class="card"><p class="card-note">Загружаем смены…</p></div>';
      loadShifts();
      return;
    }
    var isDriver = state.me && state.me.role === "driver";
    var canEdit = state.me && (state.me.role === "owner" || state.me.role === "accountant" || state.me.role === "logist");
    var month = state.shiftMonth || currentMonth();
    var dir = state.shiftOptions || {};
    var customers = dir.customers || [];
    var projects = dir.projects || [];
    var objects = dir.objects || [];
    var machines = dir.machines || [];
    var customerOptions = customers.filter(function (c) {
      return c.code !== "INTERNAL";
    }).map(function (c) {
      return '<option value="' + esc(c.code) + '">' + esc(c.short || c.name) + '</option>';
    }).join("");
    var projectOptions = projects.map(function (p) {
      return '<option value="' + esc(p.code) + '">' + esc(p.short || p.name) + '</option>';
    }).join("");
    var machineOptions = machines.map(function (m) {
      return '<option value="' + esc(m.code) + '">' + esc(m.short || m.name) + '</option>';
    }).join("");
    var total = state.shifts.reduce(function (sum, x) { return sum + Number(x.hours || 0); }, 0);
    var totalAmount = state.shifts.reduce(function (sum, x) { return sum + Number(x.amount || 0); }, 0);
    var rows = state.shifts.map(function (s) {
      if (isDriver) {
        return '<tr><td>' + dateShort(s.work_date) + '</td><td>' + esc(s.customer || "—") + '</td><td>' + esc(s.project) + '</td><td>' + esc(s.object) + '</td><td>' + Number(s.day_hours == null ? s.hours : s.day_hours).toLocaleString("ru-RU") + ' ч</td><td>' + Number(s.night_hours || 0).toLocaleString("ru-RU") + ' ч</td><td><b>' + Number(s.hours).toLocaleString("ru-RU") + ' ч</b></td><td><b>' + rub2(s.amount || 0) + '</b></td><td>' + shiftStatusBadge(s.status) + '</td></tr>';
      }
      var actions = "";
      if (canEdit && s.status === "submitted") {
        actions = '<button class="btn btn-small" data-shift-approve="' + s.id + '">✓</button> <button class="btn btn-small" data-shift-reject="' + s.id + '">✕</button>';
      }
      return '<tr><td>' + dateShort(s.work_date) + '</td><td>' + esc(s.driver_name || "") + '</td><td>' + esc(s.customer || "—") + '</td><td>' + esc(s.project) + '</td><td>' + esc(s.object) + '</td><td>' + esc(s.machine || "—") + '</td><td>' + Number(s.hours).toLocaleString("ru-RU") + ' ч</td><td>' + rub2(s.amount || 0) + '</td><td>' + shiftStatusBadge(s.status) + '</td><td>' + actions + '</td></tr>';
    }).join("");
    var form = isDriver ? '<article class="card span-5"><div class="card-head"><div><span class="kicker">Моя смена</span><h3 style="font-size:20px">Внести часы</h3></div></div>' +
      '<form id="shift-form"><div class="shift-top-grid">' +
      '<div class="field"><label>Дата</label><input type="date" name="work_date" required max="' + new Date().toISOString().slice(0,10) + '" value="' + new Date().toISOString().slice(0,10) + '"></div>' +
      '<div class="field"><label>Днём</label><input type="number" name="day_hours" min="0" max="24" step="0.5" value="8"></div>' +
      '<div class="field"><label>Ночью</label><input type="number" name="night_hours" min="0" max="24" step="0.5" value="0"></div>' +
      '<div class="field"><label>Заказчик</label><select name="customer" required>' + customerOptions + '</select></div>' +
      '</div>' +
      '<div class="field"><label>Проект / ЦФО</label><select name="project" required>' + projectOptions + '</select></div>' +
      '<div class="field"><label>Объект</label><select name="object" required></select><div class="card-note" id="shift-address">—</div></div>' +
      '<div class="card-note" id="shift-meta">Машина = проект</div>' +
      '<div class="card-note" id="shift-pay">—</div>' +
      '<div class="field"><label>Комментарий</label><input name="description" placeholder="Что делали"></div>' +
      '<div class="form-error" id="shift-error"></div><button class="btn btn-primary" type="submit">Отправить смену</button></form></article>' : '';
    var bulk = isDriver ? '<article class="card span-12"><div class="card-head"><div><span class="kicker">Месяц целиком</span><h3 style="font-size:20px">Внести все часы на одной странице</h3></div><span class="badge badge-blue">таблица</span></div>' +
      '<div class="grid"><div class="field span-3"><label>Месяц</label><input id="bulk-month" type="month" value="' + esc(month) + '"></div><div class="field span-3"><label>Заказчик</label><select id="bulk-customer">' + customerOptions + '</select></div><div class="field span-3"><label>Проект / ЦФО</label><select id="bulk-project">' + projectOptions + '</select></div><div class="field span-3"><label>Объект</label><select id="bulk-object"></select></div></div>' +
      '<p class="card-note" id="bulk-address2">—</p><button class="btn btn-primary" type="button" id="bulk-build">Показать дни месяца</button>' +
      '<div id="bulk-grid" style="margin-top:12px"></div></article>' : '';
    var close = canEdit ? '<article class="card span-7"><div class="card-head"><div><span class="kicker">Закрытие месяца</span><h3 style="font-size:20px">ЭСМ-7, УПД и ЗП — черновики</h3></div><span class="badge badge-amber">без отправки</span></div>' +
      '<div class="grid"><div class="field"><label>Месяц</label><input id="close-month" value="' + esc(month) + '" placeholder="2026-11"></div><div class="field"><label>Заказчик</label><input id="close-customer" placeholder="ООО ..."></div><div class="field"><label>Договор</label><input id="close-contract" placeholder="№ ..."></div><div class="field"><label>Ставка, ₽/час</label><input id="close-rate" type="number" min="1" step="0.01" placeholder="1500"></div><div class="field"><label>НДС, %</label><input id="close-vat" type="number" value="22" min="0" max="100"></div><div class="field"><label>Оклад, ₽ gross</label><input id="close-base" type="number" value="50000" min="0"></div></div>' +
      '<button class="btn btn-primary" type="button" id="close-run">Сформировать черновики</button><p class="card-note">ЭСМ-7 и УПД — только черновики. В ЭДО ничего не отправляется, ЗП не начисляется.</p><div id="close-result"></div></article>' : '';
    $("#view").innerHTML = head("Смены", isDriver ? "мои часы по проектам и объектам" : "часы машинистов · утверждение · закрытие месяца", "период: " + esc(month) + "<br>часов: " + total + " · сумма: " + rub2(totalAmount)) +
      '<div class="grid">' + form + bulk +
      '<article class="card span-7"><div class="card-head"><div><span class="kicker">Смены</span><h3 style="font-size:20px">' + (isDriver ? "Мои записи" : "Все записи") + '</h3></div><span class="badge">' + state.shifts.length + '</span></div>' +
      '<div class="table-wrap"><table class="data"><thead>' + (isDriver ? '<tr><th>Дата</th><th>Заказчик</th><th>Проект</th><th>Объект</th><th>Днём</th><th>Ночью</th><th>Итого</th><th>Сумма</th><th>Статус</th></tr>' : '<tr><th>Дата</th><th>Машинист</th><th>Заказчик</th><th>Проект</th><th>Объект</th><th>Машина</th><th>Часы</th><th>Сумма</th><th>Статус</th><th></th></tr>') + '</thead><tbody>' + (rows || '<tr><td colspan="' + (isDriver ? '9' : '10') + '">Пока нет смен</td></tr>') + '</tbody></table></div>' +
      '<p class="card-note">Часы вносятся за фактически отработанный день. Будущие даты запрещены; одна запись на проект/объект в день.</p></article>' +
      close + '</div>';

    if (isDriver) {
      var projectSel = $("select[name=project]");
      var objectSel = $("select[name=object]");
      var addressEl = $("#shift-address");
      var metaEl = $("#shift-meta");
      function fillObjects() {
        if (!projectSel || !objectSel) return;
        var proj = projects.filter(function (p) { return p.code === projectSel.value; })[0] || {};
        var list = objects.filter(function (o) { return o.kind === proj.kind; });
        objectSel.innerHTML = list.map(function (o) {
          return '<option value="' + esc(o.code) + '" data-address="' + esc(o.address || "") + '">' + esc(o.short || o.name) + '</option>';
        }).join("");
        if (metaEl) metaEl.textContent = proj.machine ? ("Машина: " + proj.machine) : "АУП · офис, без машины";
        updateAddress();
      }
      function updateAddress() {
        if (!objectSel || !addressEl) return;
        var o = objects.filter(function (x) { return x.code === objectSel.value; })[0];
        addressEl.textContent = o ? (o.address || "") : "—";
      }
      if (projectSel) {
        projectSel.addEventListener("change", fillObjects);
        if (objectSel) objectSel.addEventListener("change", updateAddress);
        fillObjects();
      }
      var formEl = $("#shift-form");
      if (formEl) {
        var dayEl = formEl.querySelector('[name=day_hours]');
        var nightEl = formEl.querySelector('[name=night_hours]');
        var payEl = $("#shift-pay");
        var rate = Number((state.me && state.me.hourly_rate) || 0);
        var calcPay = function () {
          if (!payEl) return;
          var h = Number((dayEl && dayEl.value) || 0) + Number((nightEl && nightEl.value) || 0);
          if (!rate) { payEl.textContent = "Ставка не задана — обратитесь к руководителю"; return; }
          payEl.innerHTML = "Смена: <b>" + rub2(h * rate) + "</b> · " + h + " ч · ставка " + rub2(rate) + "/час";
        };
        [dayEl, nightEl].forEach(function (el) { if (el) el.addEventListener("input", calcPay); });
        calcPay();
      }
      if (formEl) formEl.addEventListener("submit", function (e) {
        e.preventDefault();
        var f = e.target.elements, btn = e.target.querySelector("button[type=submit]");
        btn.disabled = true;
        api("/api/shifts", { method: "POST", body: {
          work_date: f.namedItem("work_date").value,
          project: f.namedItem("project").value, object: f.namedItem("object").value,
          customer: f.namedItem("customer").value,
          day_hours: Number(f.namedItem("day_hours").value || 0),
          night_hours: Number(f.namedItem("night_hours").value || 0),
          description: f.namedItem("description").value
        }}).then(function () {
          toast("Смена отправлена"); state.shifts = null; renderShifts();
        }).catch(function (err) { $("#shift-error").textContent = err.message; btn.disabled = false; });
      });
    }
    if (isDriver) setupBulkMonth(projects, objects);
    $$("[data-shift-approve]").forEach(function (b) { b.addEventListener("click", function () { shiftDecide(b.getAttribute("data-shift-approve"), "approve"); }); });
    $$("[data-shift-reject]").forEach(function (b) { b.addEventListener("click", function () { shiftDecide(b.getAttribute("data-shift-reject"), "reject"); }); });
    var closeBtn = $("#close-run");
    if (closeBtn) closeBtn.addEventListener("click", function () {
      var body = {
        month: $("#close-month").value.trim(), customer: $("#close-customer").value.trim(),
        contract: $("#close-contract").value.trim(), rate: Number($("#close-rate").value),
        vat_rate: Number($("#close-vat").value), base_salary: Number($("#close-base").value)
      };
      if (!body.customer || !(body.rate > 0)) { toast("Укажи заказчика и ставку", true); return; }
      closeBtn.disabled = true;
      api("/api/shifts/close-month", { method: "POST", body: body }).then(function (r) {
        var esm = r.esm7 || {}, upd = r.upd || {}, pay = r.payroll || {};
        $("#close-result").innerHTML = '<div class="card" style="margin-top:12px"><div class="card-head"><div><span class="kicker">' + esc(esm.form || "ЭСМ-7") + '</span><h3>Черновики за ' + esc(esm.period || body.month) + '</h3></div><span class="badge badge-amber">не подписано</span></div>' +
          '<p class="card-note">Часов: <b>' + Number(esm.total_hours || 0).toLocaleString("ru-RU") + '</b> · сумма: <b>' + rub2(esm.total_amount || 0) + '</b> · НДС: <b>' + rub2(upd.vat || 0) + '</b></p>' +
          '<div class="table-wrap"><table class="data"><thead><tr><th>Дата</th><th>Машинист</th><th>Объект</th><th>Часы</th><th>Сумма</th></tr></thead><tbody>' +
          (esm.rows || []).map(function (x) { return '<tr><td>' + dateShort(x.date) + '</td><td>' + esc(x.driver) + '</td><td>' + esc(x.object) + '</td><td>' + x.hours + '</td><td>' + rub2(x.amount) + '</td></tr>'; }).join("") +
          '</tbody></table></div><p class="card-note">УПД: ' + esc(upd.customer || "") + ' · ' + esc(upd.contract || "договор не указан") + ' · к оплате ' + rub2(upd.amount_with_vat || 0) + '.<br>ЗП: ' + (pay.rows || []).map(function (x) { return esc(x.driver) + ' — ' + x.hours + ' ч'; }).join(" · ") + '. <b>Начисление не создано.</b></p>' +
          '<button class="btn" type="button" onclick="window.print()">Печать черновика</button></div>';
        closeBtn.disabled = false;
      }).catch(function (e) { toast(e.message, true); closeBtn.disabled = false; });
    });
  }

  function setupBulkMonth(projects, objects) {
    var bp = $("#bulk-project"), bo = $("#bulk-object"), bc = $("#bulk-customer"), addr = $("#bulk-address2");
    if (!bp || !bo) return;
    function fillObjects() {
      var proj = projects.filter(function (p) { return p.code === bp.value; })[0] || {};
      var list = objects.filter(function (o) { return o.kind === proj.kind; });
      bo.innerHTML = list.map(function (o) { return '<option value="' + esc(o.code) + '" data-address="' + esc(o.address || "") + '">' + esc(o.short || o.name) + '</option>'; }).join("");
      if (addr) addr.textContent = (list[0] || {}).address || "—";
    }
    function showObjectAddress() {
      var o = objects.filter(function (x) { return x.code === bo.value; })[0];
      if (addr) addr.textContent = o ? (o.address || "—") : "—";
    }
    bp.addEventListener("change", fillObjects); bo.addEventListener("change", showObjectAddress); fillObjects();
    $("#bulk-build").addEventListener("click", function () {
      var month = $("#bulk-month").value;
      if (!month) { toast("Укажи месяц", true); return; }
      $("#bulk-build").disabled = true;
      api("/api/shifts?month=" + encodeURIComponent(month)).then(function (res) {
        var proj = projects.filter(function (p) { return p.code === bp.value; })[0] || {};
        var obj = objects.filter(function (o) { return o.code === bo.value; })[0] || {};
        var existing = {};
        (res.items || []).forEach(function (x) {
          if (x.project === proj.name && x.object === obj.name) existing[x.work_date] = x;
        });
        var y = Number(month.slice(0, 4)), m = Number(month.slice(5, 7));
        var days = new Date(y, m, 0).getDate();
        var rows = "";
        for (var d = 1; d <= days; d++) {
          var iso = month + "-" + String(d).padStart(2, "0");
          var dt = new Date(y, m - 1, d);
          var wd = dt.toLocaleDateString("ru-RU", { weekday: "short" });
          var ex = existing[iso];
          var exDay = ex ? (ex.day_hours == null ? ex.hours : ex.day_hours) : "";
          var exNight = ex ? (ex.night_hours || 0) : "";
          rows += '<tr><td>' + String(d).padStart(2, "0") + '.' + String(m).padStart(2, "0") + '</td><td>' + wd + '</td><td><div class="bulk-split"><label>Днём <input type="number" min="0" max="24" step="0.5" data-bulk-day="' + iso + '" value="' + exDay + '"></label><label>Ночью <input type="number" min="0" max="24" step="0.5" data-bulk-night="' + iso + '" value="' + exNight + '"></label><span class="bulk-total" data-bulk-total="' + iso + '">' + (ex ? "Итого " + Number(ex.hours).toLocaleString("ru-RU") : "") + '</span></div></td></tr>';
        }
        $("#bulk-grid").innerHTML = '<div class="table-wrap"><table class="data"><thead><tr><th>Дата</th><th>День</th><th>Часы</th></tr></thead><tbody>' + rows + '</tbody></table></div><p class="card-note">Статус смены — в блоке «Мои записи» ниже.</p><button class="btn btn-primary" type="button" id="bulk-save">Сохранить все часы</button>';
        $$("[data-bulk-day]").forEach(function (inp) {
          inp.addEventListener("input", function () {
            var iso = inp.getAttribute("data-bulk-day");
            var n = Number((document.querySelector('[data-bulk-night="' + iso + '"]') || {}).value || 0);
            var total = Number(inp.value || 0) + n;
            var cell = document.querySelector('[data-bulk-total="' + iso + '"]');
            if (cell) cell.textContent = total ? "Итого " + total.toLocaleString("ru-RU") : "";
          });
        });
        $$("[data-bulk-night]").forEach(function (inp) {
          inp.addEventListener("input", function () {
            var iso = inp.getAttribute("data-bulk-night");
            var d = Number((document.querySelector('[data-bulk-day="' + iso + '"]') || {}).value || 0);
            var total = d + Number(inp.value || 0);
            var cell = document.querySelector('[data-bulk-total="' + iso + '"]');
            if (cell) cell.textContent = total ? "Итого " + total.toLocaleString("ru-RU") : "";
          });
        });
        $("#bulk-save").addEventListener("click", function () {
          var out = [];
          $$("[data-bulk-day]").forEach(function (inp) {
            var iso = inp.getAttribute("data-bulk-day");
            var d = Number(inp.value || 0);
            var nEl = document.querySelector('[data-bulk-night="' + iso + '"]');
            var n = Number((nEl && nEl.value) || 0);
            if (d + n > 0) out.push({ work_date: iso, day_hours: d, night_hours: n });
          });
          if (!out.length) { toast("Нет часов для сохранения", true); return; }
          $("#bulk-save").disabled = true;
          api("/api/shifts/bulk", { method: "POST", body: {
            month: month, customer: bc ? bc.value : "PTS-R", project: bp.value, object: bo.value, rows: out
          }}).then(function (r) {
            toast("Создано " + r.created + ", обновлено " + r.updated + ", пропущено " + r.skipped);
            state.shifts = null; loadShifts();
            if (r.errors && r.errors.length) toast("Ошибки: " + r.errors.length, true);
          }).catch(function (e) { toast(e.message, true); $("#bulk-save").disabled = false; });
        });
        $("#bulk-build").disabled = false;
      }).catch(function (e) { toast(e.message, true); $("#bulk-build").disabled = false; });
    });
  }

  function shiftDecide(id, decision) {
    if (!confirm(decision === "approve" ? "Утвердить смену?" : "Отклонить смену?")) return;
    api("/api/shifts/" + id + "/decide", { method: "POST", body: { decision: decision } }).then(function () {
      toast(decision === "approve" ? "Смена утверждена" : "Смена отклонена"); state.shifts = null; renderShifts();
    }).catch(function (e) { toast(e.message, true); });
  }

  /* ================= MANAGEMENT ================= */
  async function renderFinancialReport(kind) {
    var view=$("#view"), opu=kind==="opu";
    var query=(state.financialPeriods || {})[kind] || {};
    var params=new URLSearchParams(query), key=kind+"?"+params;
    state.financialRequest=key;
    try {
      var d=await api("/api/management/reports/"+kind+"?"+params);
      if (state.financialRequest!==key || state.page!==kind) return;
      var money=v=>v==null?"—":rub2(v), period=iso=>String(iso).split("-").reverse().join(".");
      var dateText=period(d.period_from)+" — "+period(d.period_to);
      var card=(title,value)=>'<article class="card"><span class="kicker">'+esc(title)+'</span><div class="big">'+esc(value)+'</div></article>';
      var table=(headers,rows)=>'<div class="table-wrap"><table class="data"><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(c=>'<td>'+esc(c)+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>';
      var selector=opu?'<label>Техника <select name="machine"><option value="all">Весь парк</option>'+Object.entries(d.machines).map(([k,v])=>'<option value="'+esc(k)+'" '+(query.machine===k?'selected':'')+'>'+esc(v)+'</option>').join("")+'</select></label>':'';
      var html=head(opu?"ОПУ":"ОДДС",opu?"Доходы и расходы по начислению":"Поступления и списания по дате банка",dateText)+
        '<form class="card report-filters"><label>С <input required type="date" name="start" value="'+esc(d.period_from)+'"></label><label>По <input required type="date" name="end" value="'+esc(d.period_to)+'"></label>'+selector+'<button class="btn btn-primary">Показать</button></form>';
      if(opu){
        var rows=d.rows, sum=k=>rows.reduce((v,r)=>v+r[k],0);
        var available=rows.length>0 && d.covered;
        var incomplete=rows.some(r=>r.missing.length);
        html+='<div class="report-kpis">'+card("Часы по первичке",available?nf(sum("hours"),0)+" ч":"—")+card("Выручка без НДС",available?money(sum("revenue")):"—")+card(incomplete?"После учтённых затрат · предварительно":"Маржа по нормативу ГСМ",available?money(sum("margin")):"—")+'</div>';
        if(d.company){
          var c=d.company;
          html+='<article class="card"><h3>ООО «РЕЗУЛЬТАТ» · начисления по проводкам</h3>'+table(["Выручка без НДС","Производственные затраты","Офис и сбыт","Прочие расходы"],[[money(c.sales-c.vat),money(c.production),money(c.office),money(c.other)]])+
            '<p class="card-note">Журнал Эврики по '+esc(period(c.through))+'. Затраты показаны по месту возникновения. Внутренние переносы и амортизация исключены. Закрытие месяца определяет итоговую прибыль.</p></article>';
        }
        if(rows.length){
          var fields=[["Часы","hours"],["Выручка без НДС","revenue"],["Начисленная зарплата","gross"],["Удержано из зарплаты, справочно","withheld"],["Взносы работодателя","insurance"],["Сдельная доплата, оценка на руки","supplement"],["ГСМ по норме","fuel"],["Ремонт, управленческая оценка","repair"],["Лизинг и аренда","lease"],["После учтённых затрат","margin"]];
          var missingLabels={gross:"начисленный ФОТ и взносы",withheld:"начисленный ФОТ и взносы",insurance:"начисленный ФОТ и взносы",lease:"стоимость аренды",repair:"ремонт",fuel:"норма или цена ДТ",supplement:"сдельная доплата"};
          var missing=(r,k)=>r.missing.includes(missingLabels[k]) || (k==="supplement" && r.missing.includes(missingLabels.gross));
          html+='<article class="card"><h3>Экономика техники</h3>'+table(["Показатель",...rows.map(r=>r.name),"Итого"],fields.map(([label,k])=>[label,...rows.map(r=>missing(r,k)?"—":k==="hours"?nf(r[k],0):money(r[k])),rows.some(r=>missing(r,k))?"—":k==="hours"?nf(sum(k),0):money(sum(k))]))+
          '<p class="card-note">'+esc([...new Set(rows.flatMap(r=>r.missing))].join(" · ") || "Все статьи заполнены")+'</p></article>';
        }
        if(d.warnings.length)html+='<p class="card-note">'+esc(d.warnings.join(" · "))+'</p>';
        html+='<article class="card"><h3>ГСМ за период</h3>'+table(["По норме, л","Заправлено по картам, л","Заправки без НДС"],[[available&&!rows.some(r=>r.missing.includes("норма или цена ДТ"))?nf(sum("norm_liters"),2):"—",d.card_liters==null?"—":nf(d.card_liters,2),money(d.card_net)]])+
          '<p class="card-note">Часы по путевым × норма машины × средневзвешенная цена литра ДТ без НДС за месяц. С сентября JCB — 7 л/ч, LiuGong — 5,5 л/ч. С декабря по март надбавка 10%. Карта 0019 закреплена за 0610, общая карта входит в итог парка. Для определения перерасхода нужны остатки топлива в баках на начало и конец периода.</p></article>'+
          '<details class="card"><summary>Как считается ОПУ</summary><p>Выручка за полный месяц берётся из УПД без НДС. Внутри ноября выручка распределена по часам путевых. Ноябрь предварительный, есть вопросы по сменам 0610 и 3758. Месячная зарплата, взносы и ремонт распределяются по часам, лизинг — по календарным дням. НДФЛ уже входит в начисленную зарплату. Сдельная доплата показана сверх суммы к выдаче по зарплатному регистру. Окончательная маржа требует сверки начислений и взносов по доплатам. Амортизация исключена.</p></details>'+
          '<article class="card"><h3>Бюджет выручки 2027</h3>'+table(["Парк","Октябрь, ч","Ноябрь, ч","Среднее, ч/мес","Часы за год","Выручка за год без НДС"],d.budget.map(b=>[b.label,b.base[0].hours,b.base[1].hours,nf(b.hours,1),nf(b.annual_hours,0),money(b.annual)]))+'<p class="card-note">Среднее за октябрь и ноябрь 2026 × 12. В сценарии четырёх машин исключена арендованная РСК 8236. Ставки и состав заказов сохранены на уровне двух месяцев.</p></article>';
      } else {
        html+='<article class="card"><h3>'+esc(d.bank)+'</h3><p>'+esc(d.available?"Выписка за "+period(d.start)+" — "+period(d.end):"В выбранном периоде выписка отсутствует")+'</p>'+
          (d.available?table(["На начало","Поступило","Списано","На конец"],[[money(d.opening),money(d.income),money(d.expense),money(d.closing)]])+table(["Дата движения","Поступило","Списано"],d.days.map(r=>[period(r.date),money(r.income),money(r.expense)])):"")+
          (d.available && d.bank_closing != null ? table(["Остаток по выписке на "+period(d.end),"Остаток по расчёту","Разница (расчёт минус банк)"],[[money(d.bank_closing),money(d.closing),money(d.closing_delta)]]) +
            '<p class="card-note">'+(d.closing_delta === 0 ? 'Остаток совпадает с выпиской.' : 'Есть расхождение. Проверьте движения за период.')+'</p>'
            : d.available ? '<p class="card-note">В загруженных данных нет контрольного остатка банка на конец выбранного периода.</p>' : '')+
          '<p class="card-note">Последняя выписка Альфы сформирована '+esc(dateTimeFull(d.at))+' МСК. '+(!d.complete?'Выбранный период покрыт не полностью. ':'')+'Обороты ВТБ требуют отдельного подтверждения.</p></article>'+
          '<article class="card"><h3>Текущие остатки</h3>'+table(["Банк","Подтверждено банком","Последняя проверка","Статус"],d.current_bank.accounts.map(r=>[r.bank,money(r.amount),r.checked_at?dateTimeFull(r.checked_at):"—",r.status]))+'</article>';
      }
      view.innerHTML=html+'<a class="btn" href="#/management">Контроль учёта и сверки ↗</a>';
      var form=view.querySelector(".report-filters");
      form.onsubmit=e=>{e.preventDefault();var q=Object.fromEntries(new FormData(form));if(q.start>q.end){toast("Дата окончания раньше начала",true);return;}state.financialPeriods=state.financialPeriods||{};state.financialPeriods[kind]=q;renderFinancialReport(kind);};
    } catch(e){if(state.page===kind && state.financialRequest===key)view.textContent=e.message;}
  }

  function renderManagement() {
    $("#view").innerHTML = head("Контроль учёта", "Готовность и сверки", "загрузка") +
      '<div class="card"><p class="card-note">Загружаем управленческий снимок…</p></div>';
    api("/api/management").then(function (m) {
      if (state.page !== "management") return;
      var b = m.balance || {};
      var blocks = (m.blocks || []).map(function (x) {
        var cls = x.status >= 90 ? "badge-green" : x.status >= 60 ? "badge-amber" : "badge-red";
        return '<tr><td>' + esc(x.name) + '</td><td><span class="badge ' + cls + '">' + x.status + '%</span></td><td>' + esc(x.note || "") + '</td></tr>';
      }).join("");
      var blockers = (m.blockers || []).map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("");
      var checks = (m.checks || []).map(function (x) {
        return '<tr><td><span class="badge ' + (x.ok ? "badge-green" : "badge-red") + '">' + (x.ok ? "✓" : "✕") + '</span></td><td>' + esc(x.name) + '</td><td class="faint">' + esc(x.detail) + '</td></tr>';
      }).join("");
      $("#view").innerHTML = head("Контроль учёта", "Готовность и сверки", "снимок " + esc(m.as_of || "")) +
        '<p><a class="btn btn-primary" href="#/opu">Открыть ОПУ</a> <a class="btn" href="#/odds">Открыть ОДДС</a></p>' +
        '<div class="grid">' +
        '<article class="card span-3"><span class="kicker">Последняя оценка готовности</span><div class="big">' + Number(m.score || 0) + '%</div><p class="card-note">' + esc(m.score_note || "") + '</p></article>' +
        '<article class="card span-3"><span class="kicker">Баланс</span><div class="big">' + rub2(b.assets || 0) + '</div><p class="card-note">активы = пассивы, diff ' + rub2(b.diff || 0) + '</p></article>' +
        '</div>' +
        '<article class="card"><div class="card-head"><div><span class="kicker">Блоки</span><h3>Готовность контура</h3></div></div><div class="table-wrap"><table class="data"><thead><tr><th>Блок</th><th>Готовность</th><th>Что осталось</th></tr></thead><tbody>' + blocks + '</tbody></table></div></article>' +
        '<article class="card"><div class="card-head"><div><span class="kicker">Проверки</span><h3>Арифметика снимка</h3></div></div><div class="table-wrap"><table class="data"><thead><tr><th></th><th>Проверка</th><th>Расшифровка</th></tr></thead><tbody>' + (checks || '<tr><td colspan="3">Нет проверок</td></tr>') + '</tbody></table></div></article>' +
        (m.waybills ? '<article class="card"><h3>Сверка часов с УПД</h3><div class="table-wrap"><table class="data"><thead><tr><th>Месяц</th><th>Справок ЭСМ-7</th><th>Часы по справкам</th><th>Часы по УПД</th><th>Разница</th></tr></thead><tbody>'+m.waybills.map(r=>'<tr><td>'+esc(r.month)+'</td><td>'+esc(r.count)+'</td><td>'+esc(r.hours)+'</td><td>'+esc(r.upd)+'</td><td>'+esc(r.hours-r.upd)+'</td></tr>').join("")+'</tbody></table></div></article>' : '') +
        '<article class="card"><div class="card-head"><div><span class="kicker">Блокеры</span><h3>Что мешает 100%</h3></div></div><ul>' + blockers + '</ul></article>';
    }).catch(function (e) {
      $("#view").innerHTML = head("Контроль учёта", "Готовность и сверки", "ошибка") +
        '<div class="card"><p class="card-note">' + esc(e.message) + '</p></div>';
    });
  }

  /* ================= MONEY ================= */
  function renderMoney() {
    var s = state.snapshot;
    var m = s.metrics;
    var money = s.money || {};
    var mb = money.bank || {};
    var bank = s.bank || {};
    var actual = s.cash_confirmed ? (s.cash_actual || null) : null;
    var accounts = bank.accounts || [];
    var cred = s.creditors || {};
    var debtors = s.debtors || {};
    var creditorHtml = (cred.creditors || []).map(function (c) {
      return '<div class="list-item"><div class="li-body"><div class="li-title">' + esc(c.name) + '</div></div><span class="li-amount">' + (c.net == null ? "—" : rub2(c.net)) + '</span></div>';
    }).join("");
    var debtorHtml = (debtors.items || []).map(function (d) {
      return '<div class="list-item"><div class="li-body"><div class="li-title">' + esc(d.name) + '</div><div class="li-detail">' + esc(d.contract || "") + '</div></div><span class="li-amount">' + (d.debit == null ? "—" : rub2(d.debit)) + '</span></div>';
    }).join("");
    function detailDate(detail) {
      var day = detail.report_through || detail.as_of;
      return day ? "Данные на " + esc(dateShort(day)) : "Дата расшифровки не подтверждена";
    }
    var advances = cred.advances || [];
    var loans = s.loans || {};
    var lenders = loans.lenders || [];
    var loanOther = loans.other || [];
    var lenderHtml = lenders.map(function (l) {
      return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-bank"/></svg></span><div class="li-body"><div class="li-title">' + esc(l.name) + '</div><div class="li-detail">ИНН ' + esc(l.inn || "—") + ' · ' + esc((l.contracts || []).join(", ")) + ' · ' + esc(l.terms || "уточнить") + '</div></div><span class="li-amount">' + rub2(l.amount) + '</span></div>';
    }).join("");
    var otherHtml = loanOther.map(function (l) {
      return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">' + esc(l.name) + '</div><div class="li-detail">' + dateShort(l.date) + ' · ' + esc(l.purpose) + ' · ' + esc(l.note) + '</div></div><span class="li-amount">' + rub2(l.amount) + '</span></div>';
    }).join("");
    var advanceHtml = advances.map(function (a) {
      return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-bank"/></svg></span><div class="li-body"><div class="li-title">' + esc(a.name) + '</div><div class="li-detail">ИНН ' + esc(a.inn || "—") + (a.note ? " · " + esc(a.note) : "") + '</div></div><span class="li-amount">' + rub2(a.debit) + '</span></div>';
    }).join("");
    function knownAccount(a) {
      var ab = String(a.bank || "");
      return (mb.accounts || []).filter(function (x) {
        var xb = String(x.bank || "");
        return (/АЛЬФА/i.test(xb) && /АЛЬФА/i.test(ab)) || (/ВТБ/i.test(xb) && /ВТБ/i.test(ab));
      })[0] || null;
    }
    var accountCards = accounts.map(function (a) {
      var match = knownAccount(a);
      var matchConfirmed = !!match && match.confirmed === true;
      var isVtb = /ВТБ/i.test(a.bank || "");
      var feed=(bank.exchange?.banks || {})[isVtb ? "vtb" : "alfa"];

      var shown = matchConfirmed ? rub2(match.amount) : "Нет подтверждения";
      var note = esc(match?.status || "Свежий остаток по счёту пока не получен");
      return '<article class="card span-4"><div class="card-head"><div><span class="kicker">' + esc(a.bank) + '</span><h3 style="font-size:22px">' + shown + '</h3></div><span class="badge ' + (matchConfirmed ? "badge-green" : "badge-amber") + '">' + (matchConfirmed ? "подтверждено банком" : "остаток не получен") + '</span></div>' +
        '<div class="list"><div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-bank"/></svg></span><div class="li-body"><div class="li-title">' + esc(a.number) + '</div><div class="li-detail">' + esc(a.name) + " · " + esc(a.role || "") + '</div></div></div>' +
        '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-refresh"/></svg></span><div class="li-body"><div class="li-title">Обмен с Контуром</div><div class="li-detail">' + (feed?.last_sync ? dateTimeFull(feed.last_sync) : "нет данных") + "</div></div></div></div>" +
        '<p class="card-note">' + note + "</p></article>";
    }).join("");

    var total = mb.known ? Number(mb.amount || 0) : 0;
    var apCover = m.ap_credit ? (total / m.ap_credit) * 100 : 0;

    $("#view").innerHTML = `
      ${head("Деньги", "счета, остатки, интеграции", "операций: " + esc(bank.operations_count || 0) + "<br>интеграций: " + esc(bank.integration_count || 0))}
      <div class="grid" style="margin-bottom:14px">${moneyReconCard(money)}</div>
      <div class="grid">${accountCards}
        <article class="card span-4 kpi"><div class="kicker">Займы 62 Кт</div><div class="kpi-value amber">${loans.loans_total == null ? "—" : rub2(loans.loans_total)}</div><div class="kpi-sub">${detailDate(loans)}</div><div class="kpi-foot"><span class="dot dot-amber"></span>на 66/67, не 62</div></article>
      </div>
      <div class="grid" style="margin-top:14px">
        <article class="card span-7">
          <div class="card-head"><div><span class="kicker">Покрытие</span><h3 style="font-size:20px">Деньги против кредиторки</h3></div><span class="badge badge-red">${nf(apCover, 1)}%</span></div>
          <div class="progress red"><span style="width:${Math.min(100, apCover)}%"></span></div>
          <div class="recon" style="margin-top:12px">
            <div class="recon-row"><span>Деньги · банк</span><span></span><span class="v">${mb.known ? rub2(mb.amount) : "нет данных"}</span><span class="d">${mb.known ? esc(dateShort(mb.as_of)) : "нужна выписка"}</span></div>
            <div class="recon-row"><span>Деньги · учёт (ОСВ 51)</span><span></span><span class="v">${money.accounting && money.accounting.known !== false ? rub2(money.accounting.amount) : "нет данных"}</span><span class="d">${money.accounting && money.accounting.as_of ? esc(dateShort(money.accounting.as_of)) : "нет данных"}</span></div>
            <div class="recon-row"><span>Кредиторка 60</span><span></span><span class="v">${rub2(m.ap_credit)}</span><span class="d neg">${nf(apCover, 1)}%</span></div>
            <div class="recon-row"><span>Кредитовое сальдо 62</span><span></span><span class="v">${rub2(m.ar_credit)}</span><span class="d neg">отдельно</span></div>
          </div>
          <p class="card-note">Покрытие считается по остатку банка (последняя выписка), а не по ОСВ: ОСВ 51 — учётный остаток, он отстаёт от банка на непроведённые операции. Лизинг, аренда, зарплата и возврат займов сюда не входят — это нижняя граница риска.</p>
        </article>
        <article class="card span-5">
          <div class="card-head"><div><span class="kicker">Что важно</span><h3 style="font-size:19px">Банк и учёт</h3></div></div>
          <div class="list">
            <div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-check"/></svg></span><div class="li-body"><div class="li-title">Банк по выписке</div><div class="li-detail">${mb.known ? rub2(mb.amount) + " на " + esc(dateShort(mb.as_of)) + (mb.stale ? " · остаток устарел (" + esc(mb.age_text || "") + ")" : "") : "нет подтверждённого остатка — нужна выписка"}</div></div></div>
            <div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">ОСВ 51 — это учёт, не банк</div><div class="li-detail">По учёту ${money.accounting && money.accounting.known !== false ? rub2(money.accounting.amount) : "нет данных"}. ${esc(money.diff_text || "")}</div></div></div>
            <div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">62 Кт — не долг покупателей</div><div class="li-detail">Дебиторка покупателей отражена по дебету. Состав кредитового остатка приведён в отдельной расшифровке.</div></div></div>
          </div>
          <p class="card-note">Данные из Контура и последней выписки. Если банк не подтверждён — так и написано «нет данных».</p>
        </article>
      </div>
      <article class="card" style="margin-top:14px"><h3>Счёт 62 · кредитовое сальдо</h3><p>${detailDate(debtors)} · ${sourceStatus(s, "credit_62")}</p>
        ${(debtors.credit_items || []).map(r=>'<div class="book-row"><span>'+esc(r.name)+'</span><b>'+rub2(r.credit)+'</b></div>').join("")}</article>
      <article class="card" style="margin-top:14px">
        <div class="card-head"><div><span class="kicker">Архив договоров · займы</span><h3 style="font-size:20px">Кто дал и сколько</h3></div><span class="badge badge-amber">ОСВ Кт ${rub2(m.ar_credit)}</span></div>
        <div class="list">${lenderHtml}</div>
        <div class="list" style="margin-top:4px">${otherHtml}</div>
        <p class="card-note">${detailDate(loans)} · реестр классификации по договорам</p>
      </article>
      <article class="card" style="margin-top:14px">
        <div class="card-head"><div><span class="kicker">60 · расшифровка</span><h3 style="font-size:20px">Кому и сколько должна компания</h3></div><span class="badge badge-red">ОСВ Кт ${rub2(m.ap_credit)}</span></div>
        <div class="list">
        ${creditorHtml || "Расшифровка поставщиков отсутствует"}
        </div>
        <p class="card-note">${detailDate(cred)} · ${sourceStatus(s, "creditors")}</p>
        <div class="list" style="margin-top:4px">
          <div class="list-item"><div class="li-body"><div class="li-title" style="font-size:10.5px">Авансы (ОСВ 60 Дт), всего ${rub2(m.ap_debit)}</div></div></div>
          ${advanceHtml}
        </div>
      </article>
      <article class="card" style="margin-top:14px">
        <div class="card-head"><h3>Дебиторка покупателей</h3><span class="badge badge-amber">ОСВ 62 Дт ${rub2(m.ar_debit)}</span></div>
        <div class="list">${debtorHtml || "Расшифровка покупателей отсутствует"}</div>
        <p class="card-note">${detailDate(debtors)} · ${sourceStatus(s, "debtors")}</p>
      </article>`;
  }

  /* ================= REPORTS ================= */
  function reportWarnings(list) {
    return '<div class="list">' + (list || []).map(function (w) {
      return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-alert"/></svg></span><div class="li-body"><div class="li-title">' + esc(w) + "</div></div></div>";
    }).join("") + "</div>";
  }

  function renderReports() {
    var s = state.snapshot;
    var r = s.reports || {};
    var pnl = r.pnl || {};
    var bal = r.balance || {};
    var dds = r.dds || {};
    var tab = state.reportsTab || "pnl";
    var labels = { pnl: "ОПУ", balance: "Баланс", dds: "ДДС" };
    var tabs = Object.keys(labels).map(function (k) {
      return '<button class="treasury-tab ' + (tab === k ? "active" : "") + '" data-rtab="' + k + '">' + labels[k] + "</button>";
    }).join("");
    var body = "";

    if (tab === "pnl") {
      var rows = (pnl.lines || []).map(function (l) {
        return '<tr class="' + (l.bold ? "report-total" : "") + '"><td class="name">' + esc(l.label) + '</td><td class="muted">' + esc(l.source || "") + '</td><td class="num ' + (l.accent ? "neg" : "") + '">' + rub2(l.amount) + "</td></tr>";
      }).join("");
      body = '<div class="grid"><article class="card span-8"><div class="card-head"><div><span class="kicker">ОПУ</span><h3 style="font-size:20px">Отчёт о прибылях и убытках</h3></div><span class="badge ' + (pnl.closed ? "badge-green" : "badge-amber") + '">' + (pnl.closed ? "сходится" : "черновик") + '</span></div>' +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Показатель</th><th>Счёт</th><th style="text-align:right">Сумма</th></tr></thead><tbody>' + rows + "</tbody></table></div></article>" +
        '<article class="card span-4"><div class="card-head"><div><span class="kicker">Что не закрыто</span><h3 style="font-size:18px">Ограничения</h3></div></div>' + reportWarnings(pnl.warnings) + "</article></div>";
    } else if (tab === "balance") {
      function balRows(items) {
        return (items || []).map(function (x) {
          return '<tr><td class="name">' + esc(x.label) + '</td><td class="muted">' + esc(x.source) + '</td><td class="num">' + (x.missing ? "—" : rub2(x.amount)) + "</td></tr>";
        }).join("");
      }
      body = '<div class="grid"><article class="card span-6"><div class="card-head"><div><span class="kicker">Актив</span><h3 style="font-size:20px">Что есть</h3></div><span class="badge badge-blue">' + rub2(bal.assets_total) + '</span></div>' +
        '<div class="table-wrap"><table class="data"><tbody>' + balRows(bal.assets) + '<tr class="report-total"><td colspan="2"><strong>Итого актив</strong></td><td class="num"><strong>' + rub2(bal.assets_total) + "</strong></td></tr></tbody></table></div></article>" +
        '<article class="card span-6"><div class="card-head"><div><span class="kicker">Пассив</span><h3 style="font-size:20px">Кому должны</h3></div><span class="badge badge-red">' + rub2(bal.liabilities_total + bal.equity_total) + '</span></div>' +
        '<div class="table-wrap"><table class="data"><tbody>' + balRows(bal.liabilities) + '<tr class="report-total"><td colspan="2"><strong>Итого обязательства</strong></td><td class="num"><strong>' + rub2(bal.liabilities_total) + '</strong></td></tr>' + balRows(bal.equity) + '<tr class="report-total"><td colspan="2"><strong>Итого капитал</strong></td><td class="num"><strong>' + rub2(bal.equity_total) + '</strong></td></tr><tr class="' + (bal.balanced ? "report-total" : "report-diff") + '"><td colspan="2"><strong>Актив − пассив</strong></td><td class="num"><strong>' + rub2(bal.diff) + "</strong></td></tr></tbody></table></div></article></div>" +
        '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Ограничения</span><h3 style="font-size:18px">Почему не финальный</h3></div></div>' + reportWarnings(bal.warnings) + "</div>";
    } else {
      var months = (dds.months || []).map(function (m) {
        return '<tr><td class="name">' + esc(m.month) + '</td><td class="num green">' + rub2(m.in) + '</td><td class="num neg">' + rub2(m.out) + '</td><td class="num">' + rub2(m.in - m.out) + "</td></tr>";
      }).join("");
      var cats = (dds.categories || []).map(function (c) {
        return '<tr><td class="name">' + esc(c.name) + '</td><td class="num green">' + (c.in ? rub2(c.in) : "—") + '</td><td class="num neg">' + (c.out ? rub2(c.out) : "—") + "</td></tr>";
      }).join("");
      body = '<div class="grid">' +
        '<article class="card span-3 kpi"><div class="kicker">Поступления</div><div class="kpi-value green">' + rub2(dds.inflow) + '</div><div class="kpi-sub">за период выписки</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Платежи</div><div class="kpi-value red">' + rub2(dds.outflow) + '</div><div class="kpi-sub">за период выписки</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Чистый поток</div><div class="kpi-value ' + (dds.net >= 0 ? "green" : "red") + '">' + rub2(dds.net) + '</div><div class="kpi-sub">поступления − платежи</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Операций</div><div class="kpi-value">' + esc(dds.count || 0) + '</div><div class="kpi-sub">Альфа + ВТБ частично</div></article>' +
        '</div><div class="grid" style="margin-top:14px">' +
        '<article class="card span-7"><div class="card-head"><div><span class="kicker">ДДС</span><h3 style="font-size:20px">По месяцам</h3></div><span class="badge badge-amber">черновик</span></div>' +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Месяц</th><th style="text-align:right">Поступления</th><th style="text-align:right">Платежи</th><th style="text-align:right">Поток</th></tr></thead><tbody>' + months + "</tbody></table></div></article>" +
        '<article class="card span-5"><div class="card-head"><div><span class="kicker">Структура</span><h3 style="font-size:20px">Куда уходят деньги</h3></div></div>' +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Статья</th><th style="text-align:right">Приход</th><th style="text-align:right">Расход</th></tr></thead><tbody>' + cats + "</tbody></table></div></article></div>" +
        '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Ограничения</span><h3 style="font-size:18px">Что не входит</h3></div></div>' + reportWarnings(dds.warnings) + "</div>";
    }

    $("#view").innerHTML = head("Отчёты", "Баланс, ОПУ и ДДС — черновой управленческий разрез", "ОСВ: " + dateTimeFull(s.meta.synced_at) + "<br>не для ФНС") +
      moneyReconCard(s.money || {}) +
      '<div class="report-banner"><strong>Черновик.</strong> Это управленческий разрез по ОСВ и банку, а не бухгалтерская отчётность. Цифры уточняются после закрытия счетов.</div>' +
      '<div class="treasury-tabs report-tabs">' + tabs + "</div><div id=\"report-body\">" + body + "</div>";
    $$("[data-rtab]").forEach(function (b) {
      b.addEventListener("click", function () { state.reportsTab = b.getAttribute("data-rtab"); renderReports(); });
    });
  }

  /* ================= TAXES ================= */
  function renderTaxes() {
    var s = state.snapshot;
    var m = s.metrics || {};
    var ex = s.extern || {};
    var nds = s.nds || {};
    var tax = s.tax_split || {};
    var ens = s.ens_setup || {};
    var taxAct = ex.tax_act || {};
    var reports = ex.sent || [];

    var vatKnown = m.vat_current != null || tax.vat_current != null;
    var vatCurrent = m.vat_current != null ? Number(m.vat_current) : (tax.vat_current != null ? Number(tax.vat_current) : 0);
    var ndfl = m.ndfl_payable != null ? Number(m.ndfl_payable) : 0;
    var contrib = m.contrib_payable != null ? Number(m.contrib_payable) : 0;
    var ndflAlloc = m.ndfl_allocated != null ? Number(m.ndfl_allocated) : 0;
    var contribAlloc = m.contrib_allocated != null ? Number(m.contrib_allocated) : 0;
    var vatAlloc = m.vat_allocated != null ? Number(m.vat_allocated) : vatCurrent;
    var allocated = m.enp_allocated != null ? Number(m.enp_allocated) : (vatAlloc + ndflAlloc + contribAlloc);
    var paid = m.enp_paid != null ? Number(m.enp_paid) : (m.enp_asset != null ? Number(m.enp_asset) : 0);
    var unallocated = m.enp_unallocated != null ? Number(m.enp_unallocated) : (paid - allocated);
    var accrued = m.tax_current_accrued != null ? Number(m.tax_current_accrued) : (vatCurrent + ndfl + contrib);
    var gap = m.tax_current_gap != null ? Number(m.tax_current_gap) : (accrued - allocated);
    var net = m.tax_current_net != null ? Number(m.tax_current_net) : (gap - unallocated);

    var reportHtml = reports.map(function (r) {
      var ok = /принят/i.test(r.status || "");
      return '<div class="list-item"><span class="li-icon"><svg class="icon"><use href="' + (ok ? "#i-check" : "#i-clock") + '"/></svg></span><div class="li-body"><div class="li-title">' + esc(r.title) + '</div><div class="li-detail">' + esc(r.date) + " · " + esc(r.status) + '</div></div><span class="badge ' + (ok ? "badge-green" : "badge-amber") + '">' + (ok ? "принят" : "в работе") + "</span></div>";
    }).join("");

    $("#view").innerHTML = `
      ${head("Налоги", "Сверка начислений и платежей", "ЕНС по данным Экстерна")}
      <article class="card"><div class="kicker">Сальдо ЕНС на ${dateShort((s.ens_balance || {}).as_of)}</div><h3>${s.ens_balance && s.ens_balance.balance != null ? rub2(s.ens_balance.balance) : "Нет подтверждённых данных"}</h3><p>${s.ens_balance && s.ens_balance.due_label ? esc(s.ens_balance.due_label) + " · " + rub2(s.ens_balance.to_pay) + ". Зарезервировано " + rub2(s.ens_balance.reserved) + "." : ""}</p></article>
      ${tax.current ? `      <div class="grid">
        <article class="card span-3 kpi"><div class="kicker">НДС III кв.</div><div class="kpi-value green">${vatKnown ? rub2(vatCurrent) : "—"}</div><div class="kpi-sub">${vatKnown ? "начислен и оплачен 17.11" : "нет данных"}</div><div class="kpi-foot"><span class="dot dot-green"></span>${vatKnown ? "расхождение 0" : "нет данных"}</div></article>
        <article class="card span-3 kpi"><div class="kicker">НДФЛ 68.фл</div><div class="kpi-value amber">${rub2(ndfl)}</div><div class="kpi-sub">зачтено ${rub2(ndflAlloc)} · расхождение ${rub2(ndfl - ndflAlloc)}</div><div class="kpi-foot"><span class="dot dot-amber"></span>не закрыт</div></article>
        <article class="card span-3 kpi"><div class="kicker">Взносы 69</div><div class="kpi-value amber">${rub2(contrib)}</div><div class="kpi-sub">зачтено ${rub2(contribAlloc)} · остаток ${rub2(contrib - contribAlloc)}</div><div class="kpi-foot"><span class="dot dot-amber"></span>частично</div></article>
        <article class="card span-3 kpi"><div class="kicker">ЕНП оплачено</div><div class="kpi-value">${rub2(paid)}</div><div class="kpi-sub">не разнесено ${rub2(unallocated)}</div><div class="kpi-foot"><span class="dot dot-amber"></span>к распределению</div></article>
      </div>
      <div class="grid" style="margin-top:14px">
        <article class="card span-7">
          <div class="card-head"><div><span class="kicker">Сверка</span><h3 style="font-size:19px">Начислено vs оплачено</h3></div><span class="badge badge-red">расхождение ${compact(net)}</span></div>
          <div class="recon tax-recon">
            <div class="recon-row recon-head"><span>Налог</span><span>Начислено</span><span>Зачтено</span><span>Расхождение</span></div>
            <div class="recon-row"><span>НДС III кв.</span><span>${vatKnown ? rub2(vatCurrent) : "—"}</span><span>${vatKnown ? rub2(vatAlloc) : "—"}</span><span class="green">${vatKnown ? rub2(vatCurrent - vatAlloc) : "—"}</span></div>
            <div class="recon-row"><span>НДФЛ 68.фл</span><span>${rub2(ndfl)}</span><span>${rub2(ndflAlloc)}</span><span class="red">${rub2(ndfl - ndflAlloc)}</span></div>
            <div class="recon-row"><span>Взносы 69</span><span>${rub2(contrib)}</span><span>${rub2(contribAlloc)}</span><span class="red">${rub2(contrib - contribAlloc)}</span></div>
            <div class="recon-row total-row"><span>Итого текущие</span><span>${rub2(accrued)}</span><span>${rub2(allocated)}</span><span class="red">${rub2(gap)}</span></div>
          </div>
          <div class="recon" style="margin-top:10px">
            <div class="recon-row"><span>Оплачено ЕНП в бюджет</span><span></span><span class="v">${rub2(paid)}</span><span class="d">факт</span></div>
            <div class="recon-row"><span>Не разнесено по налогам</span><span></span><span class="v">−${rub2(unallocated)}</span><span class="d neg">Дт</span></div>
            <div class="recon-row"><span><strong>Чистое расхождение</strong></span><span></span><span class="v"><strong>${rub2(net)}</strong></span><span class="d">=</span></div>
          </div>
          <p class="card-note">${vatKnown ? "<strong>НДС III кв. закрыт.</strong>" : "<strong>НДС: нет данных за текущий период.</strong>"} НДФЛ и взносы — текущие начисления. Из оплаченного ЕНП ${rub2(paid)} зачтено ${rub2(allocated)}, ещё ${rub2(unallocated)} не разнесено; после зачёта остаток ${rub2(net)}. Начисление и оплата уже сопоставлены.</p>
        </article>
` : `<article class="card"><h3>Распределение ЕНП</h3><p>Последний регистр начислений и зачётов на ${dateShort(tax.as_of)}. Для расчёта на сегодня требуется обновлённый регистр.</p></article><div class="grid">`}
        <article class="card span-5">
          <div class="card-head"><div><span class="kicker">Контур.НДС+</span><h3>Сверка счетов-фактур</h3></div></div>
          ${(nds.periods || []).map(function(q) {
            return '<section class="vat-quarter"><h4>' + konturLink(q.url,q.period + ' ↗') + '</h4>' + (q.read_at ? '<small>Снимок '+esc(dateTimeFull(q.read_at))+' МСК</small>' : '') +
              [["purchases","Книга покупок"],["sales","Книга продаж"]].map(function(pair){
                var book=q[pair[0]];
                return '<div class="book-row"><span>'+pair[1]+'</span><strong class="'+(!book.loaded ? 'muted' : book.differences ? 'amber' : 'mint')+'">'+
                  (book.loaded ? esc(book.differences)+' с расхождениями · '+esc(book.matched)+' без' : 'Книга не загружена')+'</strong></div>';
              }).join("")+'</section>';
          }).join("") || '<p>Снимок книг пока не получен.</p>'}
          <p class="card-note">${nds.checked_at ? 'Проверка '+esc(dateTimeFull(nds.checked_at))+' МСК' : ''} ${nds.ok === false ? ' · часть данных недоступна' : ''}</p>
        </article>
      </div>
      <div class="grid" style="margin-top:14px">
        <article class="card span-7">
          <div class="card-head"><div><span class="kicker">Экстерн</span><h3 style="font-size:19px">Отчёты</h3></div><span class="badge badge-green">${ex.sent_count || 0} отправлено</span></div>
          <div class="list">${reportHtml}</div>
          <p class="card-note">Требований ФНС: ${esc(ex.requirements || 0)}. Подписание и отправка не выполняются.</p>
        </article>
        <article class="card span-5">
          <div class="card-head"><div><span class="kicker">Акт сверки ЕНП</span><h3 style="font-size:19px">№ ${esc(taxAct.number || "—")}</h3></div><span class="badge badge-blue">${esc(taxAct.period || "")}</span></div>
          <div class="recon">
            <div class="recon-row"><span>Поступило ЕНП</span><span></span><span class="v">${rub2(taxAct.enp_received)}</span><span class="d">+</span></div>
            <div class="recon-row"><span>Распределено</span><span></span><span class="v">${rub2(taxAct.enp_allocated)}</span><span class="d">−</span></div>
            <div class="recon-row"><span>Взносы</span><span></span><span class="v">${rub2(taxAct.tax_allocated)}</span><span class="d"></span></div>
            <div class="recon-row"><span>Пени</span><span></span><span class="v">${rub2(taxAct.penalty_allocated)}</span><span class="d"></span></div>
          </div>
          <p class="card-note">${esc(taxAct.note || "")}${!(s.ens_balance || {}).as_of && ens.note ? " " + esc(ens.note) : ""}</p>
        </article>
      </div>`;
  }

  /* ================= ACTS ================= */
  function renderActs() {
    var s = state.snapshot;
    var acts = s.acts || [];
    var taxAct = (s.extern || {}).tax_act || {};
    var cards = acts.map(function (a) {
      return '<article class="card span-6"><div class="card-head"><div><span class="kicker">' + esc(a.source || "Диадок") + '</span><h3 style="font-size:19px">' + esc(a.counterparty) + '</h3></div><span class="badge badge-amber">' + esc(a.status) + '</span></div>' +
        '<div class="list"><div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-acts"/></svg></span><div class="li-body"><div class="li-title">' + esc(a.file) + '</div><div class="li-detail">' + esc(a.date) + " · " + esc(a.note || "") + "</div></div></div></div>" +
        '<p class="card-note">Документ лежит в Диадоке. Проверка и подпись — вручную; приложение только показывает статус.</p></article>';
    }).join("");
    $("#view").innerHTML =
      head("Акты сверки", "что уже есть в Диадоке и Экстерне", "актов: " + acts.length + "<br>подписание не выполняется") +
      '<div class="card" style="border-color:rgba(246,199,107,.24);background:var(--amber-soft);margin-bottom:14px"><div style="display:flex;gap:10px;align-items:flex-start"><svg class="icon" style="color:var(--amber);margin-top:2px"><use href="#i-alert"/></svg><div><div style="font-size:12px;font-weight:620">Приложение не подписывает и не отправляет акты</div><div style="font-size:10.5px;color:var(--muted);margin-top:3px">Оба акта в Диадоке ждут подписи. Проверьте суммы и подпишите вручную в Диадоке; после этого статус обновится при следующей синхронизации.</div></div></div></div>' +
      '<div class="grid">' + cards +
        '<article class="card span-6"><div class="card-head"><div><span class="kicker">Экстерн</span><h3 style="font-size:19px">Налоговый акт</h3></div><span class="badge badge-blue">' + esc(taxAct.period || "") + '</span></div>' +
          '<div class="list"><div class="list-item"><span class="li-icon"><svg class="icon"><use href="#i-acts"/></svg></span><div class="li-body"><div class="li-title">Акт сверки ЕНП № ' + esc(taxAct.number || "—") + '</div><div class="li-detail">' + esc(taxAct.date || "") + " · ЕНП " + rub2(taxAct.enp_received) + " · распределено " + rub2(taxAct.enp_allocated) + "</div></div></div></div>" +
          '<p class="card-note">' + esc(taxAct.note || "") + "</p></article>" +
      "</div>";
  }



  /* ================= TREASURY ================= */
  function isoToday() {
    var d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }

  function loadTreasury() {
    return Promise.all([api("/api/treasury"), api("/api/registers")]).then(function (res) {
      var data = res[0] || {};
      var registers = (res[1] && res[1].items) || [];
      var firstLoad = !state.treasury;
      state.treasury = data;
      state.registers = registers;
      if (firstLoad) {
        var sel = {};
        (data.items || []).forEach(function (x) {
          if (x.selected && x.status === "pending" && !x.register_id) sel[x.id] = 1;
        });
        state.treasurySelected = sel;
      }
      if (state.page === "treasury") renderTreasury();
      if (data.matched && data.matched.length) toast("Оплачено по выписке: " + data.matched.length);
      return data;
    }).catch(function (err) {
      if (state.page === "treasury") {
        $("#view").innerHTML = '<div class="card"><div class="card-head"><div><span class="kicker">Казначейство</span><h3>Нет связи</h3></div></div><p class="card-note">' + esc(err.message) + '</p></div>';
      }
      toast(err.message, true);
    });
  }

  function payStatusLabel(status) {
    return { queued: "в очереди", in_progress: "исполняется", paid: "оплачено", failed: "ошибка" }[status] || "";
  }

  async function uploadInvoice(id,file){
    if(file.size>10*1024*1024)throw Error("Файл больше 10 МБ");
    var fd=new FormData();fd.append("file",file);
    var r=await fetch("/api/treasury/"+id+"/invoice",{method:"POST",credentials:"same-origin",headers:{"X-CSRF-Token":cookie("fin_csrf")},body:fd});
    if(!r.ok)throw Error("Файл не прикреплён (HTTP "+r.status+")");
    return r.json();
  }

  function treasuryCard(req, canEdit) {
    var paid = req.status === "paid";
    var today = isoToday();
    var overdue = !paid && req.due_date && String(req.due_date).slice(0, 10) < today;
    var registered = !paid && !!req.register_id && req.register_status !== "rejected";
    var checked = !!state.treasurySelected[req.id];
    var payStatus = req.pay_status || "none";
    var badge = paid
      ? '<span class="badge badge-green">' + (payStatus === "paid" ? "✅ оплачено" : "оплачено") + '</span>'
      : overdue ? '<span class="badge badge-red">просрочено</span>'
      : '<span class="badge badge-amber">к оплате</span>';
    var payBadge = "";
    if (payStatus === "queued") {
      payBadge = '<span class="badge badge-amber" title="Заявка в очереди на оплату исполнителю">⏳ в очереди</span>';
    } else if (payStatus === "in_progress") {
      payBadge = '<span class="badge badge-blue" title="Исполнитель уже оплачивает заявку">⚙️ исполняется</span>';
    } else if (payStatus === "failed") {
      payBadge = '<span class="badge badge-red" title="' + esc(req.pay_error || "Ошибка оплаты") + '">⚠️ ошибка оплаты</span>';
    }
    var meta = [];
    if (req.project) meta.push('<span class="badge badge-blue">' + esc(req.project) + '</span>');
    if (req.expense_article) meta.push('<span class="badge badge-amber">' + esc(req.expense_article) + '</span>');
    if (req.invoice_number) meta.push('<span>счёт ' + esc(req.invoice_number) + '</span>');
    if (req.invoice_url) meta.push('<a href="' + safeHref(req.invoice_url) + '" target="_blank" rel="noopener noreferrer">📄 файл счёта</a>');
    if (req.initiator) meta.push('<span>' + esc(req.initiator) + '</span>');
    if (registered) meta.push('<span class="badge badge-green">реестр ' + esc(req.register_number || "") + '</span>');
    if (paid) meta.push('<span>' + (req.paid_bank_doc_id ? 'по выписке №' + esc(req.bank_number || "") : 'отмечено вручную') + '</span>');
    if (payStatus === "queued" || payStatus === "in_progress") {
      var who = req.pay_requested_by_name ? "поставил " + esc(req.pay_requested_by_name) : "в очереди на оплату";
      var when = req.pay_requested_at ? " · " + dateTimeFull(req.pay_requested_at) : "";
      meta.push('<span>' + who + when + '</span>');
    }
    if (payStatus === "failed" && req.pay_error) {
      meta.push('<span>ошибка: ' + esc(req.pay_error) + '</span>');
    }

    var check = "";
    if (!paid && canEdit && !registered) {
      check = '<input type="checkbox" class="treasury-check" data-tsel="' + req.id + '"' + (checked ? " checked" : "") +
        ' aria-label="Выбрать заявку ' + esc(req.number) + '">';
    } else if (registered) {
      check = '<span class="treasury-check-lock" title="В реестре ' + esc(req.register_number || "") + '">🔒</span>';
    }

    var actions = "";
    if (canEdit) {
      if (paid) {
        actions = '<button class="btn" type="button" data-trestore="' + req.id + '">Вернуть в работу</button>';
      } else {
        var payBtn;
        if (payStatus === "queued") {
          payBtn = '<button class="btn btn-pay is-queued" type="button" disabled title="Заявка уже в очереди на оплату">⏳ В очереди</button>';
        } else if (payStatus === "in_progress") {
          payBtn = '<button class="btn btn-pay is-busy" type="button" disabled title="Исполнитель оплачивает заявку">⚙️ Исполняется</button>';
        } else if (payStatus === "failed") {
          payBtn = '<button class="btn btn-pay btn-primary" type="button" data-tpayq="' + req.id + '" title="Предыдущая попытка: ' + esc(req.pay_error || "ошибка") + '">Оплатить снова</button>';
        } else {
          payBtn = '<button class="btn btn-pay btn-primary" type="button" data-tpayq="' + req.id + '">Оплатить</button>';
        }
        actions = payBtn +
          '<button class="btn" type="button" data-tpay="' + req.id + '">Отметить оплаченной вручную</button>' +
          (registered ? "" : '<button class="btn" type="button" data-tedit="' + req.id + '">Изменить</button>') +
          '<button class="btn" type="button" data-treject="' + req.id + '">Отклонить</button>';
      }
    }

    if (req.alfa_order) {
      var receiptTime = req.alfa_checked_at ? " · последняя квитанция: " + dateTimeFull(req.alfa_checked_at) + " МСК" : " · квитанция ещё не получена";
      meta.push("<span>" + esc("Альфа · " + req.alfa_order + receiptTime) + "</span>");
    }
    if (state.me?.role === "owner" && (!paid || req.alfa_order)) {
      var statusOnly = !!req.alfa_order;
      var enabled = state.treasury.alfa_payment_configured && (statusOnly || req.register_status === "approved");
      actions += '<button type="button" class="btn" data-alfa-order="'+req.id+'" data-action="'+(statusOnly ? 'status':'draft')+'" '+(enabled ? '' : 'disabled')+'>'+ (statusOnly ? 'Проверить в Альфе' : 'Передать поручение в Альфу')+'</button>';
      if (!req.alfa_order) meta.push('<span>'+esc(state.treasury.alfa_payment_configured ? "Альфа API · платёжный доступ настроен локально" : "Альфа API · требуется платёжный доступ")+'</span>');
    }
    var files=(req.attachments || []).slice();
    if(req.invoice_url && !files.some(f=>f.url===req.invoice_url)) files.unshift({name:"Счёт",url:req.invoice_url});
    var clip='<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m8 13 7-7a3 3 0 0 1 4 4L9 20a5 5 0 0 1-7-7L13 2m-8 13 10-10"/></svg>';
    var clipBtn='<button type="button" class="request-clip" data-clip="'+req.id+'" aria-label="'+(files.length?'Файлы счёта, '+files.length:'Прикрепить счёт')+'" title="'+(files.length?'Файлы счёта':'Прикрепить счёт')+'">'+clip+(files.length || '')+'</button>';
    var fileMenu='<div class="request-files">'+files.map(f=>'<a href="'+esc(safeHref(f.url))+'" target="_blank" rel="noopener noreferrer">'+esc(f.name)+'</a>').join("")+
      (canEdit ? '<label class="btn">Прикрепить счёт<input type="file" multiple hidden data-attach="'+req.id+'" accept=".pdf,.jpg,.jpeg,.png,.webp"></label>':'')+'</div>';
    var dateLabel = paid ? 'Оплачено ' + dateShort(req.paid_at) : 'Срок ' + dateShort(req.due_date);
    return '<article class="treasury-item compact-request' + (checked ? " selected" : "") + (registered ? " registered" : "") + '">' +
      '<span class="treasury-pick">' + check + '</span>'+(files.length || canEdit ? clipBtn : '<span></span>')+'<details data-request="' + esc(req.id) + '"' +
      (state.openRequests?.has(String(req.id)) ? ' open' : '') + '><summary>' +
      '<span class="request-number">' + esc(req.number) + '</span><strong class="request-party">' + esc(req.counterparty) + '</strong>' +
      '<span class="request-date">' + dateLabel + '</span><span class="request-status">' + (payBadge || badge) + '</span>' +
      '<b class="request-sum">' + rub2(req.amount) + '</b><span class="request-chevron" aria-hidden="true">⌄</span></summary>' +
      '<div class="request-detail">'+fileMenu+'<b>' + esc(req.counterparty) + '</b> · ' + esc(req.number) + ' · ' + dateLabel + (req.inn ? ' · ИНН ' + esc(req.inn) : '') + ' ' + badge + payBadge +
      (req.purpose ? '<p>' + esc(req.purpose) + '</p>' : '') +
      '<div class="treasury-meta">' + meta.join("") + '</div>' +
      (req.note ? '<p>' + esc(req.note) + '</p>' : '') +
      (req.created_by_name ? '<p class="treasury-author">' + esc(req.created_by_name) + '</p>' : '') +
      '<div class="treasury-actions">' + actions + '</div></div></details></article>';

  }

  function renderTreasury() {
    if (!state.treasury) {
      $("#view").innerHTML = head("Казначейство", "заявки на оплату и выписка", "загрузка…") +
        '<div class="card"><p class="card-note">Загружаем заявки и банковскую выписку…</p></div>';
      loadTreasury();
      return;
    }
    var data = state.treasury;
    var items = data.items || [];
    var summary = data.summary || {};
    var totals = data.totals || {};
    var bank = data.bank || {};
    var registers = state.registers || [];
    var tab = state.treasuryTab || "pending";
    var canEdit = state.me && (state.me.role === "owner" || state.me.role === "accountant");
    var project = state.treasuryProject || "";
    var article = state.treasuryArticle || "";
    var isRegisters = tab === "registers";
    var pendingItems = items.filter(function (x) { return x.status === "pending"; });

    var projects = data.projects || [];
    var articles = data.articles || [];
    var projectOpts = '<option value="">Все проекты</option>' + projects.map(function (x) {
      return '<option value="' + esc(x) + '"' + (x === project ? " selected" : "") + '>' + esc(x) + '</option>';
    }).join("");
    var articleOpts = '<option value="">Все статьи</option>' + articles.map(function (x) {
      return '<option value="' + esc(x) + '"' + (x === article ? " selected" : "") + '>' + esc(x) + '</option>';
    }).join("");

    var filtered = items.filter(function (x) {
      if (isRegisters) return false;
      if (tab === "paid" ? x.status !== "paid" : x.status !== "pending") return false;
      if (project && x.project !== project) return false;
      if (article && x.expense_article !== article) return false;
      return true;
    });
    var list = filtered.map(function (x) { return treasuryCard(x, canEdit); }).join("");
    var empty = tab === "paid"
      ? "Оплаченных заявок пока нет. Они появятся здесь автоматически после списания по выписке."
      : "Заявок к оплате нет. Добавьте заявку — после списания она уйдёт в «Оплачено».";
    var emptyHtml = '<div class="card treasury-empty"><b>' + empty + '</b><p>Заявка содержит контрагента, сумму, проект и статью затрат. После списания по банковской выписке она автоматически переходит в «Оплачено».</p></div>';
    var registersEmptyHtml = '<div class="card treasury-empty"><b>Реестров на оплату пока нет</b><p>Отметьте галочками заявки на вкладке «К оплате» и нажмите «Сформировать реестр на оплату» — появится документ РП-ГГГГ-NNNN с итоговой суммой и статусом «на согласовании».</p></div>';
    var pendingRegisters = registers.filter(function (r) { return r.status === "pending"; }).length;
    var tabsHtml =
      '<div class="treasury-tabs">' +
        '<button type="button" class="treasury-tab' + (tab === "pending" ? " active" : "") + '" data-ttab="pending">К оплате <b>' + (summary.pending_count || 0) + '</b></button>' +
        '<button type="button" class="treasury-tab' + (tab === "paid" ? " active" : "") + '" data-ttab="paid">Оплачено <b>' + (summary.paid_count || 0) + '</b></button>' +
        '<button type="button" class="treasury-tab' + (tab === "registers" ? " active" : "") + '" data-ttab="registers">Реестры <b>' + pendingRegisters + '</b></button>' +
      '</div>';
    var filtersHtml = isRegisters ? "" :
      '<div class="treasury-filters"><select id="treasury-project" aria-label="Проект">' + projectOpts + '</select>' +
      '<select id="treasury-article" aria-label="Статья затрат">' + articleOpts + '</select>' +
      (canEdit && state.syncEnabled ? '<button class="btn" type="button" id="treasury-check">Проверить оплаты</button>' : "") +
      (canEdit ? '<button class="btn btn-primary" type="button" id="treasury-new">+ Новая заявка</button>' : "") +
      '</div>';
    var bodyHtml = isRegisters
      ? '<div class="register-list">' + (registers.length ? registers.map(function (r) { return registerCard(r, canEdit); }).join("") : registersEmptyHtml) + '</div>'
      : '<div class="treasury-list">' + (list || emptyHtml) + '</div>';
    var totalsBar = isRegisters ? "" : treasuryTotalsBarHtml(tab, filtered, summary);

    var nowT = totals.now || {};
    var deferredT = totals.deferred || {};
    var overdueT = totals.overdue || {};
    $("#view").innerHTML =
      head("Казначейство", "заявки на оплату (ЗРС), реестры и банковская выписка", "банк: " + (bank.synced_at ? dateTimeFull(bank.synced_at) : "нет синхронизации") + "<br>" + (bank.outgoing_count || 0) + " исходящих за " + ((bank.period && bank.period.days) || 120) + " дней") +
      '<div class="grid">' +
        '<article class="card span-3 kpi"><div class="kicker">К оплате сейчас</div><div class="kpi-value amber">' + rub(nowT.sum || 0) + '</div><div class="kpi-sub">' + (nowT.count || 0) + ' заявок</div><div class="kpi-foot"><span class="dot dot-amber"></span>срок сегодня/раньше или без срока</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Отсрочка</div><div class="kpi-value blue">' + rub(deferredT.sum || 0) + '</div><div class="kpi-sub">' + (deferredT.count || 0) + ' заявок</div><div class="kpi-foot"><span class="dot dot-gray"></span>срок в будущем</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Просрочено</div><div class="kpi-value red">' + rub(overdueT.sum || 0) + '</div><div class="kpi-sub">' + (overdueT.count || 0) + ' заявок</div><div class="kpi-foot"><span class="dot dot-red"></span>срок прошёл</div></article>' +
        '<article class="card span-3 kpi"><div class="kicker">Оплачено</div><div class="kpi-value green">' + rub(summary.paid_sum || 0) + '</div><div class="kpi-sub">' + (summary.paid_count || 0) + ' заявок</div><div class="kpi-foot"><span class="dot dot-green"></span>закрыто</div></article>' +
      '</div>' +
      '<div class="card treasury-toolbar">' + tabsHtml + filtersHtml + '</div>' +
      bodyHtml +
      totalsBar +
      '<p class="card-note treasury-footnote">' + (isRegisters
        ? "Реестр на оплату — документ РП-ГГГГ-NNNN по выбранным заявкам. После «Согласовать» статус — «согласован, к оплате в банке»; поручение передаётся в Альфу отдельной кнопкой после подключения банковского доступа."
        : "Кнопка «Оплатить» ставит заявку в очередь исполнителю: статус меняется после ответа исполнителя (⏳ в очереди → ⚙️ исполняется → ✅ оплачено или ⚠️ ошибка). «Отметить оплаченной вручную» — бухгалтерская отметка без банка. Автосверка по выписке подтверждает оплату: сумма + контрагент/номер счёта.") + '</p>';

    $$("[data-ttab]").forEach(function (b) {
      b.addEventListener("click", function () { state.treasuryTab = b.getAttribute("data-ttab"); renderTreasury(); });
    });
    var psel = $("#treasury-project");
    if (psel) psel.addEventListener("change", function () { state.treasuryProject = psel.value; renderTreasury(); });
    var asel = $("#treasury-article");
    if (asel) asel.addEventListener("change", function () { state.treasuryArticle = asel.value; renderTreasury(); });
    var check = $("#treasury-check");
    if (check) check.addEventListener("click", function () {
      check.disabled = true;
      toast("Обновляю банковскую выписку…");
      api("/api/treasury/sync", { method: "POST" }).then(function (r) {
        state.treasury = null;
        return loadTreasury().then(function () {
          toast(r.matched && r.matched.length ? ("Оплачено по выписке: " + r.matched.length) : "Выписка обновлена; новых оплат нет");
        });
      }).catch(function (err) { toast(err.message, true); }).then(function () { check.disabled = false; });
    });
    var tcsv = $("#treasury-csv");
    if (tcsv) tcsv.addEventListener("click", function () {
      downloadCsv("treasury-" + isoToday() + ".csv", [["Номер", "Статус", "Статус оплаты", "Срок", "Контрагент", "ИНН", "Сумма", "Проект", "Статья", "Назначение", "Счёт", "Оплачено", "Банк"]].concat(filtered.map(function (x) {
        return [x.number, x.status, payStatusLabel(x.pay_status), x.due_date, x.counterparty, x.inn, x.amount, x.project, x.expense_article, x.purpose, x.invoice_number, x.paid_at, x.bank_number];
      })));
    });
    var add = $("#treasury-new");
    if (add) add.addEventListener("click", function () { openTreasuryModal(null); });
    $$("[data-alfa-order]").forEach(function (button) {
      button.onclick = async function () {
        var id=Number(button.dataset.alfaOrder), item=state.treasury.items.find(r=>r.id===id);
        if (!item) return;
        if (button.dataset.action==="draft" && !window.confirm("Передать в Альфа-Банк поручение на подпись? "+item.counterparty+" · "+rub2(item.amount)+" · "+item.bank_account)) return;
        button.disabled=true;
        try {
          var result=await api("/api/treasury/"+id+"/alfa/"+button.dataset.action,{method:"POST"});
          toast("Статус Альфа-Банка · "+result.bank_status);
        } catch(e){ toast(e.message,true); }
        await loadTreasury();
      };
    });
    $$("[data-tpayq]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = Number(b.getAttribute("data-tpayq"));
        var item = (state.treasury.items || []).filter(function (x) { return x.id === id; })[0] || {};
        var text = "Оплатить заявку " + (item.number || "") + "?\n\n" +
          "Контрагент: " + (item.counterparty || "") + "\n" +
          "Сумма: " + rub2(item.amount) + "\n\n" +
          "Заявка уйдёт в очередь исполнителю — агент оплатит её в Альфа-Бизнесе по УКЭП и вернёт статус. " +
          "В банк из приложения ничего не отправляется.";
        if (!confirm(text)) return;
        b.disabled = true;
        b.textContent = "⏳ В очереди…";
        api("/api/treasury/" + id + "/pay", { method: "POST", body: {} }).then(function (r) {
          if (r && r.request) {
            var items = (state.treasury && state.treasury.items) || [];
            for (var i = 0; i < items.length; i++) if (items[i].id === id) items[i] = r.request;
          }
          renderTreasury();
          toast(r && r.queued === false ? "Заявка уже в очереди на оплату" : "Заявка в очереди — исполнитель вернёт статус после оплаты");
        }).catch(function (err) {
          toast(err.message, true);
          renderTreasury();
        });
      });
    });
    $$("[data-tpay]").forEach(function (b) {
      b.addEventListener("click", function () {
        if (!confirm("Отметить заявку оплаченной вручную?\n\nЭто бухгалтерская отметка без банка: деньги не уходят, статус ставится вручную.")) return;
        treasuryAction(b.getAttribute("data-tpay"), "mark-paid");
      });
    });
    $$("[data-tedit]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = Number(b.getAttribute("data-tedit"));
        var item = (state.treasury.items || []).filter(function (x) { return x.id === id; })[0];
        openTreasuryModal(item);
      });
    });
    $$("[data-treject]").forEach(function (b) {
      b.addEventListener("click", function () {
        if (!confirm("Отклонить заявку?")) return;
        treasuryAction(b.getAttribute("data-treject"), "reject");
      });
    });
    $$("[data-trestore]").forEach(function (b) {
      b.addEventListener("click", function () { treasuryAction(b.getAttribute("data-trestore"), "restore"); });
    });
    $$("[data-clip]").forEach(b=>b.onclick=()=>{
      var el=b.parentElement.querySelector("details");
      el.open=true;
      var picker=el.querySelector("[data-attach]");
      if(!el.querySelector(".request-files a") && picker) picker.click();
    });
    $$("[data-attach]").forEach(input=>input.onchange=async()=>{
      var files=Array.from(input.files); if(!files.length)return;
      try{
        for(var f of files) await uploadInvoice(input.dataset.attach,f);
        state.treasury=null;await loadTreasury();toast("Файлы счёта прикреплены");
      }catch(e){toast(e.message,true);input.value="";}
    });
    if (!state.openRequests) state.openRequests = new Set();
    $$("details[data-request]").forEach(el => el.addEventListener("toggle", () => {
      if (!el.isConnected) return;
      if (el.open) state.openRequests.add(el.dataset.request); else state.openRequests.delete(el.dataset.request);
    }));
    $$("[data-tsel]").forEach(function (cb) {
      cb.addEventListener("change", function () {
        var id = Number(cb.getAttribute("data-tsel"));
        if (cb.checked) state.treasurySelected[id] = 1; else delete state.treasurySelected[id];
        var card = cb.closest ? cb.closest(".treasury-item") : null;
        if (card) card.classList.toggle("selected", cb.checked);
        updateSelectbar();
        persistSelection([id], cb.checked);
      });
    });
    var selAll = $("#treasury-select-all");
    if (selAll) selAll.addEventListener("click", function () {
      var ids = filtered.filter(function (x) { return x.status === "pending" && !x.register_id; }).map(function (x) { return x.id; });
      ids.forEach(function (id) { state.treasurySelected[id] = 1; });
      persistSelection(ids, true);
      renderTreasury();
    });
    var selNone = $("#treasury-select-none");
    if (selNone) selNone.addEventListener("click", function () {
      var ids = Object.keys(state.treasurySelected).map(Number);
      state.treasurySelected = {};
      persistSelection(ids, false);
      renderTreasury();
    });
    var makeRegister = $("#treasury-make-register");
    if (makeRegister) makeRegister.addEventListener("click", function () {
      var picked = selectedPending();
      if (!picked.length) return;
      var sum = sumAmounts(picked);
      if (!confirm("Сформировать реестр на оплату?\nЗаявок: " + picked.length + "\nСумма: " + rub2(sum) + "\n\nРеестр получит номер РП-ГГГГ-NNNN и уйдёт на согласование.")) return;
      makeRegister.disabled = true;
      api("/api/registers", { method: "POST", body: { ids: picked.map(function (x) { return x.id; }) } }).then(function (r) {
        state.treasury = null;
        state.treasurySelected = {};
        state.treasuryTab = "registers";
        return loadTreasury().then(function () {
          toast("Реестр " + r.register.number + " сформирован на " + rub2(r.register.total));
        });
      }).catch(function (err) {
        toast(err.message, true);
        makeRegister.disabled = false;
      });
    });
    $$("[data-rdecide]").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = Number(b.getAttribute("data-rid"));
        var decision = b.getAttribute("data-rdecide");
        var comment = "";
        if (decision === "reject") {
          var reason = window.prompt("Причина отклонения реестра (необязательно):", "");
          if (reason === null) return;
          comment = reason;
        } else if (!confirm("Согласовать реестр? Он получит статус «согласован, к оплате в банке». Исполнение в банке делает отдельный агент.")) {
          return;
        }
        b.disabled = true;
        api("/api/registers/" + id + "/decide", { method: "POST", body: { decision: decision, comment: comment } }).then(function () {
          state.treasury = null;
          return loadTreasury().then(function () {
            toast(decision === "approve" ? "Реестр согласован — к оплате в банке" : "Реестр отклонён, заявки освобождены");
          });
        }).catch(function (err) {
          toast(err.message, true);
          b.disabled = false;
        });
      });
    });
  }

  function sumAmounts(rows) {
    return rows.reduce(function (acc, x) { return acc + Number(x.amount || 0); }, 0);
  }

  function selectedPending() {
    var items = (state.treasury && state.treasury.items) || [];
    return items.filter(function (x) {
      return x.status === "pending" && !x.register_id && !!state.treasurySelected[x.id];
    });
  }

  function updateSelectbar() {
    var selected = selectedPending();
    var countEl = $("#tsel-count");
    var sumEl = $("#tsel-sum");
    var btn = $("#treasury-make-register");
    if (countEl) countEl.textContent = selected.length + " заявок";
    if (sumEl) sumEl.textContent = rub2(sumAmounts(selected));
    if (btn) btn.disabled = !selected.length;
  }

  function persistSelection(ids, selected) {
    if (!ids || !ids.length) return;
    api("/api/treasury/select", { method: "POST", body: { ids: ids, selected: selected } })
      .catch(function (err) { toast(err.message, true); });
  }

  function treasuryTotalsBarHtml(tab, filtered, summary) {
    var selected = selectedPending();
    var selectedSum = sumAmounts(selected);
    var visibleSum = sumAmounts(filtered);
    var totalsHtml;
    if (tab === "paid") {
      totalsHtml =
        '<div class="treasury-total"><span>Всего оплачено</span><b>' + rub(summary.paid_sum || 0) + '</b><small>' + (summary.paid_count || 0) + ' заявок</small></div>' +
        '<div class="treasury-total"><span>В списке</span><b>' + rub(visibleSum) + '</b><small>' + filtered.length + ' заявок</small></div>';
    } else {
      totalsHtml =
        '<div class="treasury-total"><span>Всего заявок</span><b>' + rub(summary.pending_sum || 0) + '</b><small>' + (summary.pending_count || 0) + ' заявок</small></div>' +
        '<div class="treasury-total"><span>В списке</span><b>' + rub(visibleSum) + '</b><small>' + filtered.length + ' заявок</small></div>' +
        '<div class="treasury-total accent"><span>Выбрано</span><b id="tsel-sum">' + rub2(selectedSum) + '</b><small id="tsel-count">' + selected.length + ' заявок</small></div>';
    }
    var canEdit = state.me && (state.me.role === "owner" || state.me.role === "accountant");
    var actionsHtml = (tab === "pending" && canEdit)
      ? '<div class="treasury-selectactions">' +
          '<button class="btn" type="button" id="treasury-select-all">Выбрать все</button>' +
          '<button class="btn" type="button" id="treasury-select-none">Снять выбор</button>' +
          '<button class="btn btn-primary" type="button" id="treasury-make-register"' + (selected.length ? "" : " disabled") + '>Сформировать реестр на оплату</button>' +
        '</div>'
      : "";
    return '<div class="card treasury-totalsbar"><div class="treasury-totals">' + totalsHtml + '</div>' + actionsHtml + '</div>';
  }

  function registerCard(reg, canEdit) {
    var status = reg.status || "pending";
    var meta = {
      pending: ["badge-amber", "на согласовании"],
      approved: ["badge-green", "согласован · к оплате в банке"],
      rejected: ["badge-red", "отклонён"],
      paid: ["badge-blue", "оплачен в банке"]
    }[status] || ["badge-gray", status];
    var items = reg.items || [];
    var rows = items.slice(0, 8).map(function (x) {
      return '<div class="register-row"><span class="register-row-num">' + esc(x.number) + '</span>' +
        '<span class="register-row-cp">' + esc(x.counterparty || "") + '</span>' +
        '<span class="register-row-amount">' + rub2(x.amount) + '</span></div>';
    }).join("");
    if (items.length > 8) rows += '<div class="register-row register-row-more">… ещё ' + (items.length - 8) + ' заявок</div>';
    var actions = "";
    if (canEdit && status === "pending") {
      actions = '<button class="btn btn-primary" type="button" data-rdecide="approve" data-rid="' + reg.id + '">Согласовать</button>' +
        '<button class="btn" type="button" data-rdecide="reject" data-rid="' + reg.id + '">Отклонить</button>';
    }
    var note = "";
    if (status === "approved") {
      note = "Согласован, к оплате в банке. Исполнение — отдельный агент в Chromium-Gost; приложение в банк ничего не отправляет.";
    } else if (status === "rejected") {
      note = "Отклонён" + (reg.comment ? ": " + reg.comment : "") + ". Заявки освобождены — можно собрать новый реестр.";
    } else if (status === "paid") {
      note = "Оплачен по банковской выписке.";
    } else if (reg.comment) {
      note = reg.comment;
    }
    return '<article class="register-item ' + esc(status) + '">' +
      '<div class="register-main">' +
        '<div class="treasury-line"><span class="treasury-number">' + esc(reg.number) + '</span>' +
          '<span class="badge ' + meta[0] + '">' + meta[1] + '</span>' +
          '<span class="treasury-due">' + dateTimeFull(reg.created_at) + '</span></div>' +
        '<div class="register-title">Реестр на оплату · ' + items.length + ' заявок</div>' +
        '<div class="register-rows">' + rows + '</div>' +
        '<div class="treasury-meta">' + (reg.created_by_name ? '<span>создал: ' + esc(reg.created_by_name) + '</span>' : '') +
          (reg.decided_at ? '<span>решение: ' + dateTimeFull(reg.decided_at) + (reg.decided_by_name ? ' · ' + esc(reg.decided_by_name) : '') + '</span>' : '') + '</div>' +
        (note ? '<div class="register-banknote">' + esc(note) + '</div>' : '') +
      '</div>' +
      '<div class="treasury-side"><div class="register-amount">' + rub2(reg.total) + '</div>' +
        '<div class="treasury-actions">' + actions + '</div></div>' +
      '</article>';
  }

  function treasuryAction(id, action) {
    api("/api/treasury/" + id + "/" + action, { method: "POST", body: {} }).then(function () {
      state.treasury = null;
      return loadTreasury();
    }).then(function () {
      toast(action === "mark-paid" ? "Заявка отмечена оплаченной вручную" : action === "reject" ? "Заявка отклонена" : "Заявка возвращена в работу");
    }).catch(function (err) { toast(err.message, true); });
  }

  function setupTreasurySupplierPicker(form) {
    if (!form) return;
    var el = form.elements;
    var pick = el.namedItem("supplier_pick");
    var inn = el.namedItem("inn");
    var bic = el.namedItem("bank_bic");
    var acc = el.namedItem("bank_account");
    var bank = el.namedItem("bank_name");
    var name = el.namedItem("counterparty");
    var project = el.namedItem("project");
    var article = el.namedItem("expense_article");
    function fillFrom(it) {
      if (!it) return;
      if (it.counterparty) name.value = it.counterparty;
      if (it.inn) inn.value = it.inn;
      if (it.bank_bic) bic.value = it.bank_bic;
      if (it.bank_account) acc.value = it.bank_account;
      if (it.bank_name) bank.value = it.bank_name;
      if (it.project) project.value = it.project;
      if (it.expense_article) article.value = it.expense_article;
      if (pick) pick.value = "";
    }
    function loadDirectory() {
      return (state.treasuryCounterparties ? Promise.resolve({ items: state.treasuryCounterparties })
        : api("/api/treasury/counterparties").then(function (res) {
            state.treasuryCounterparties = res.items || [];
            return res;
          }));
    }
    loadDirectory().then(function (res) {
      var items = (res && res.items) || [];
      var seen = {};
      items.forEach(function (it, idx) {
        var label = (it.counterparty || "") + (it.inn ? " · ИНН " + it.inn : "") +
          (it.bank_bic ? " · БИК " + it.bank_bic : "");
        var key = label.toLowerCase();
        if (seen[key]) return;
        seen[key] = 1;
        var opt = document.createElement("option");
        opt.value = String(idx);
        opt.textContent = label;
        pick.appendChild(opt);
      });
      pick.addEventListener("change", function () {
        if (pick.value === "") return;
        fillFrom(items[Number(pick.value)]);
      });
      function lookupByInn() {
        var value = (inn.value || "").trim();
        if (!value) return;
        var found = items.filter(function (x) { return String(x.inn || "").trim() === value; })[0];
        if (found) fillFrom(found);
      }
      function lookupByBic() {
        var value = (bic.value || "").replace(/\s+/g, "");
        if (value.length !== 9) return;
        var matches = items.filter(function (x) { return String(x.bank_bic || "").trim() === value; });
        if (matches.length) {
          if (!bank.value) bank.value = matches[0].bank_name || "";
          if (matches.length === 1) fillFrom(matches[0]);
        }
      }
      inn.addEventListener("blur", lookupByInn);
      inn.addEventListener("change", lookupByInn);
      bic.addEventListener("blur", lookupByBic);
      bic.addEventListener("change", lookupByBic);
    }).catch(function () {});
  }

  function openTreasuryModal(item) {
    item = item || {};
    var data = state.treasury || {};
    var projects = (data.projects || []).slice();
    var articles = (data.articles || []).slice();
    ["Касимовская 31-2", "Гольяново (Байкальская 28)", "Ангарская (Ангарская 25)"].forEach(function (x) {
      if (projects.indexOf(x) < 0) projects.push(x);
    });
    ["Материалы", "Аренда", "Зарплата", "Налоги", "Лизинг", "Услуги", "Прочее"].forEach(function (x) {
      if (articles.indexOf(x) < 0) articles.push(x);
    });
    var pOpts = projects.map(function (x) { return '<option value="' + esc(x) + '"></option>'; }).join("");
    var aOpts = articles.map(function (x) { return '<option value="' + esc(x) + '"></option>'; }).join("");
    var pr = item.priority || "normal";
    $("#modal-root").innerHTML =
      '<div class="modal" role="dialog" aria-modal="true">' +
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>' + (item.id ? "Заявка " + esc(item.number) : "Новая заявка") + '</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div>' +
        '<p>Заявка на оплату счёта. После оплаты по выписке уйдёт в «Оплачено».</p>' +
        '<form id="treasury-form">' +
          '<div class="form-grid">' +
            '<div class="field span-2"><label>Поставщик из оплаченных</label><select name="supplier_pick"><option value="">— ввести вручную / новый —</option></select></div>' +
            '<div class="field"><label>Контрагент *</label><input name="counterparty" required maxlength="200" value="' + esc(item.counterparty || "") + '" placeholder="ООО «Поставщик»"></div>' +
            '<div class="field"><label>ИНН</label><input name="inn" maxlength="20" value="' + esc(item.inn || "") + '" inputmode="numeric" placeholder="10 или 12 цифр"></div>' +
            '<div class="field"><label>БИК банка</label><input name="bank_bic" maxlength="9" inputmode="numeric" value="' + esc(item.bank_bic || "") + '" placeholder="044525225"></div>' +
            '<div class="field"><label>Расчётный счёт</label><input name="bank_account" maxlength="20" inputmode="numeric" value="' + esc(item.bank_account || "") + '" placeholder="20 цифр"></div>' +
            '<div class="field span-2"><label>Банк</label><input name="bank_name" maxlength="200" value="' + esc(item.bank_name || "") + '" placeholder="ПАО Сбербанк"></div>' +
            '<div class="field"><label>Сумма, ₽ *</label><input name="amount" type="number" min="0.01" step="0.01" required value="' + esc(item.amount || "") + '"></div>' +
            '<div class="field"><label>Срок оплаты</label><input name="due_date" type="date" value="' + esc(item.due_date || "") + '"></div>' +
            '<div class="field"><label>Проект</label><input name="project" list="treasury-projects" value="' + esc(item.project || "") + '" placeholder="Касимовская 31-2"><datalist id="treasury-projects">' + pOpts + '</datalist></div>' +
            '<div class="field"><label>Статья затрат</label><input name="expense_article" list="treasury-articles" value="' + esc(item.expense_article || "") + '" placeholder="Материалы"><datalist id="treasury-articles">' + aOpts + '</datalist></div>' +
            '<div class="field"><label>Счёт №</label><input name="invoice_number" value="' + esc(item.invoice_number || "") + '" placeholder="№ 14 от 31.10.2026"></div>' +
            '<div class="field"><label>Ссылка на счёт</label><input name="invoice_url" type="url" value="' + esc((item.invoice_url || "").startsWith("/") ? "" : item.invoice_url || "") + '" placeholder="https://…"></div>' +
            '<div class="field"><label>Инициатор</label><input name="initiator" value="' + esc(item.initiator || (state.me ? state.me.name : "")) + '"></div>' +
            '<div class="field"><label>Приоритет</label><select name="priority"><option value="normal"' + (pr === "normal" ? " selected" : "") + '>Обычный</option><option value="high"' + (pr === "high" ? " selected" : "") + '>Срочный</option><option value="low"' + (pr === "low" ? " selected" : "") + '>Низкий</option></select></div>' +
            '<div class="field span-2"><label>Файл счёта (PDF, JPG, PNG — до 10 МБ)</label><input name="invoice_file" type="file" accept=".pdf,.jpg,.jpeg,.png,.webp">' +
              (item.invoice_url ? '<div class="card-note">Текущий файл: <a href="' + safeHref(item.invoice_url) + '" target="_blank" rel="noopener noreferrer">открыть</a></div>' : "") + '</div>' +
            '<div class="field span-2"><label>Назначение</label><textarea name="purpose" rows="2" placeholder="За что платим">' + esc(item.purpose || "") + '</textarea></div>' +
            '<div class="field span-2"><label>Комментарий</label><textarea name="note" rows="2">' + esc(item.note || "") + '</textarea></div>' +
          '</div>' +
          '<div class="form-error" id="treasury-error"></div>' +
          '<div class="form-actions"><button type="button" class="btn" data-close-modal>Отмена</button><button type="submit" class="btn btn-primary">' + (item.id ? "Сохранить" : "Создать заявку") + '</button></div>' +
        '</form>' +
      '</div>';
    $$("[data-close-modal]").forEach(function (b) { b.addEventListener("click", closeModal); });
    var form = $("#treasury-form");
    setupTreasurySupplierPicker(form);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var el = e.target.elements;
      var payload = {
        request_date: item.request_date || isoToday(),
        due_date: el.namedItem("due_date").value,
        counterparty: el.namedItem("counterparty").value.trim(),
        inn: el.namedItem("inn").value.trim(),
        amount: Number(el.namedItem("amount").value),
        purpose: el.namedItem("purpose").value.trim(),
        project: el.namedItem("project").value.trim(),
        expense_article: el.namedItem("expense_article").value.trim(),
        invoice_number: el.namedItem("invoice_number").value.trim(),
        invoice_url: el.namedItem("invoice_url").value.trim() || ((item.invoice_url || "").startsWith("/") ? item.invoice_url : ""),
        bank_bic: el.namedItem("bank_bic").value.trim(),
        bank_account: el.namedItem("bank_account").value.trim(),
        bank_name: el.namedItem("bank_name").value.trim(),
        initiator: el.namedItem("initiator").value.trim(),
        priority: el.namedItem("priority").value,
        note: el.namedItem("note").value.trim()
      };
      if (!payload.counterparty || !payload.amount || payload.amount <= 0) {
        $("#treasury-error").textContent = "Заполните контрагента и сумму";
        return;
      }
      var submit = form.querySelector("button[type=submit]");
      submit.disabled = true;
      var fileInput = el.namedItem("invoice_file");
      var file = fileInput && fileInput.files && fileInput.files[0];
      if (payload.invoice_number && !file && !item.invoice_url && !item.attachments?.length) {
        $("#treasury-error").textContent = "Прикрепите файл счёта с указанным номером.";
        submit.disabled = false;
        return;
      }
      api(item.id ? "/api/treasury/" + item.id : "/api/treasury", { method: item.id ? "PATCH" : "POST", body: payload })
        .then(function (res) {
          var reqId = (res && res.request && res.request.id) || item.id;
          if (!file || !reqId) return null;
          item.id=reqId;
          return uploadInvoice(reqId,file);
        })
        .then(function () { closeModal(); state.treasury = null; return loadTreasury(); })
        .then(function () { toast(item.id ? "Заявка обновлена" : "Заявка создана" + (file ? " · файл счёта прикреплён" : "")); })
        .catch(function (err) {
          $("#treasury-error").textContent = err.message;
          submit.disabled = false;
        });
    });
  }

  /* ================= DOCUMENTS ================= */
  /* ================= процессы и ИИ ================= */
  var PROCESSES = [
    {
      easy: true,
      id: "payments",
      name: "Регулярные платежи: аренда, ГЛОНАСС, спутник, ЗП логиста",
      chain: "правило → проверка договора → ЗРС → реестр РП → согласование → УКЭП → выписка → УПД → управленка",
      work: "Работа по правилам",
      tool: "Автопилот: правило + подпись УКЭП",
      bottleneck: "Реестр собирается руками, разнесение через неделю",
      metric: "ручных шагов 6 → 2; реестр 30 мин → 2 мин; в срок 100 %",
      stage: "Workflow → цифровой работник",
      before: "Человек помнит дату, вручную делает заявку, согласует в чате, ищет выписку, просит УПД",
      after: "Правило само считает дату и сумму, создаёт ЗРС и реестр, платёж ждёт проверок и подписи",
      steps: [
        "Правило: получатель, ИНН, сумма, НДС, проект, статья, день месяца, шаблон назначения",
        "Календарь строит события до 31.12.2027 и сверяет дату с договором",
        "Проверка договора: ссылка и sha256; нет договора — стоп",
        "Создание ЗРС и сборка реестра РП по месяцу",
        "Гейт: две независимые проверки (арифметика + документ) и подтверждённый остаток",
        "Согласование реестра владельцем — разрешение на оплату",
        "Подпись УКЭП в банке, сверка с выпиской, УПД, разноска в управленке, архив"
      ],
      practice: "реальные данные 26.11: 7 правил, 69 событий, 0 дублей; проверки по аренде: 2 — ок",
      test: "process_payments_e2e.py",
      shot: "/static/shots/autopilot.png"
    },
    {
      id: "invoices",
      name: "Первичка: счёт → карточка платежа",
      chain: "PDF или фото → распознавание → проверка полей → карточка → ЗРС",
      work: "Трансформация информации",
      tool: "LLM + OCR, затем правила",
      bottleneck: "Скан едет в офис 3 дня",
      metric: "разбор 0,25 с; пакеты без правок 6 из 10 → 9,5 из 10",
      stage: "Ассистент → RAG",
      before: "Бухгалтер открывает PDF, перебивает номер, сумму, НДС и реквизиты руками",
      after: "Бот сам читает счёт, находит дубли и собирает карточку с кнопками",
      steps: [
        "Приём файла: PDF, DOCX или фото в чате «Счета на согласование»",
        "Извлечение текста: текстовый слой PDF или OCR для сканов",
        "Поиск суммы и НДС по ярлыкам, номера и даты — отдельно",
        "Фильтр шумов: номер договора и дата не считаются суммой и НДС",
        "Проверка: плательщик, ИНН поставщика, дубль по номеру и сумме",
        "Карточка с кнопками «Согласовать» / «Отклонить» и выбором проекта и статьи"
      ],
      practice: "реальные данные 26.11: реальные PDF и фото: 100 000 / 18 032,79 и 20 240 / 3 649,84 — сходится",
      test: "process_invoices.py",
      shot: "/static/shots/process-payments.png"
    },
    {
      id: "shifts",
      name: "Смены машинистов и сдельная ЗП",
      chain: "смена → часы → ставка → сумма → проверка дублей → начисление",
      work: "Работа по правилам",
      tool: "Правила + проверка человеком",
      bottleneck: "Полнота регистрации факта",
      metric: "полнота начисления → 100 %; сумма видна сразу",
      stage: "Ассистент",
      before: "Машинист звонит или пишет в чат, часы переносит логист, сумму считает бухгалтер",
      after: "Машинист вводит часы с телефона и сразу видит свою сумму по личной ставке",
      steps: [
        "Вход по логину-коду машины (например, 0611) с телефона",
        "Выбор проекта и объекта — фильтры связаны между собой",
        "Ввод часов: под полем сразу считается сумма «часы × ставка»",
        "Отправка смены — статус «на проверке»",
        "Логист или владелец проверяет и утверждает",
        "Месяц закрывается в ЭСМ-7, УПД и ведомость ЗП — черновиками"
      ],
      practice: "реальные данные 26.11: 13 смен, 3 123,1 ч, 1 999 900 ₽; расхождение 25 ₽ исправлено",
      test: "process_shifts.py",
      shot: "/static/shots/shifts.png"
    },
    {
      id: "registers",
      name: "Оплаты: заявка → реестр на подпись",
      chain: "заявка → реестр РП → согласование → очередь → подпись УКЭП → платёж",
      work: "Работа по правилам",
      tool: "Алгоритм + человек на подписи",
      bottleneck: "Ручная сборка и сверка реестра",
      metric: "100 % платежей с основанием и статьёй; дублей — 0",
      stage: "Workflow",
      before: "Заявки собираются в переписке, реестр верстается руками, повторы ловятся глазами",
      after: "Реестр собирается из заявок, итог сверяется построчно, без согласования в очередь не уходит",
      steps: [
        "Заявка: получатель, ИНН, сумма, назначение, проект, статья, срок",
        "Сборка реестра РП: выбор заявок и фиксация состава",
        "Контроль итога: сумма реестра равна сумме строк",
        "Согласование владельцем — только после этого очередь оплаты",
        "Очередь: исполнитель берёт заявку, подписывает УКЭП, фиксирует номер платёжки",
        "Дубль или несогласованный реестр — блокировка с причиной"
      ],
      practice: "реальные данные 26.11: 4 реестра, итог = сумма строк — сходится",
      test: "process_registers.py",
      shot: "/static/shots/processes.png"
    },
    {
      id: "close",
      name: "Закрытие месяца: ЭСМ-7, УПД и ЗП",
      chain: "утверждённые смены → ЭСМ-7 → УПД → ведомость ЗП → черновики",
      work: "Работа по правилам",
      tool: "Алгоритм",
      bottleneck: "Сборка пакета вручную к концу месяца",
      metric: "закрытие 15 дней → ≤ 5 рабочих; ошибок в суммах — 0",
      stage: "Ассистент",
      before: "ЭСМ-7 и УПД собираются вручную, часы сверяются глазами, НДС считается на калькуляторе",
      after: "Пакет формируется из утверждённых смен: часы, суммы, НДС и ведомость — за секунды",
      steps: [
        "Утверждение смен за месяц",
        "Формирование ЭСМ-7 по машинам и объектам",
        "Расчёт УПД: сумма, НДС по ставке, итог",
        "Черновик ведомости ЗП по ставкам машинистов",
        "Проверка: часы в ЭСМ-7 равны утверждённым, НДС сходится с суммой",
        "Выгрузка черновиков — без отправки в ЭДО и без начисления"
      ],
      practice: "реальные данные 26.11: пересчёт по месяцам: 309,1 / 1 319,0 / 1 495,0 ч",
      test: "process_close_month.py",
      shot: "/static/shots/process-payments.png"
    },
    {
      id: "reconcile",
      name: "Сверки с поставщиками",
      chain: "акт контрагента → сопоставление → расхождения → письмо",
      work: "Поиск зависимостей",
      tool: "Правила сверки + человек на разборе",
      bottleneck: "Расхождения доходят поздно",
      metric: "разбор до рубля; письмо готовится автоматически",
      stage: "Ассистент",
      before: "Акт сверки сверяется глазами, расхождения ищутся вручную, письмо пишется с нуля",
      after: "Сверка сопоставляет документы и сразу показывает расхождения и сальдо",
      steps: [
        "Получение акта сверки от контрагента",
        "Загрузка наших документов по этому контрагенту",
        "Сопоставление по номеру документа",
        "Классификация: сумма, только у нас, только у них",
        "Расчёт сальдо и разницы до копейки",
        "Черновик письма контрагенту с перечнем расхождений"
      ],
      practice: "реальные данные 26.11: 5 контрагентов, оплачено 427 910,28 ₽",
      test: "process_reconcile.py",
      shot: null
    },
    {
      id: "taxes",
      name: "Налоги: ЕНП и декларации",
      chain: "расчёт → декларация → сверка ЕНС → платёж",
      work: "Работа по правилам",
      tool: "Алгоритм + человек на подписи",
      bottleneck: "Сроки и сверка ЕНС",
      metric: "просрочек — 0, сверка ЕНС перед каждым платежом",
      stage: "Ассистент",
      before: "Сроки держатся в голове, сверка ЕНС перед платежом делается вручную",
      after: "Календарь сроков, проверка сальдо ЕНС и заявка формируются заранее",
      steps: [
        "Календарь сроков: отчётность и платежи",
        "Расчёт налога по данным учёта",
        "Сверка с сальдо ЕНС перед платежом",
        "Заявка на ЕНП с официальным назначением платежа",
        "Проверка: сумма и срок совпадают с расчётом",
        "Подпись и контроль поступления"
      ],
      practice: "реальные данные 26.11: ЕНП 200 858,28 ₽ — оплачен",
      test: "—",
      shot: null
    }
  ];

  function processCard(p) {
    return '<article class="card span-6" data-process="' + esc(p.id) + '" style="cursor:pointer"><div class="card-head"><div><span class="kicker">' + esc(p.stage) + '</span>' +
      '<h3 style="font-size:18px">' + esc(p.name) + '</h3></div><span class="badge badge-blue">' + esc(p.work) + '</span></div>' +
      (p.easy ? '<p class="card-note" style="margin-top:-6px">Самый простой: правила известны, исход всегда один и тот же</p>' : '') +
      (p.practice ? '<p class="card-note" style="color:#1B998B">практика: ' + esc(p.practice) + '</p>' : '') +
      '<p class="card-note">Открыть шаги и эффект →</p>' +
      '<table class="data" style="font-size:13px"><tbody>' +
      '<tr><td style="width:38%"><b>Артефакты</b></td><td>' + esc(p.chain) + '</td></tr>' +
      '<tr><td><b>Средство</b></td><td>' + esc(p.tool) + '</td></tr>' +
      '<tr><td><b>Узкое место</b></td><td>' + esc(p.bottleneck) + '</td></tr>' +
      '<tr><td><b>Метрика</b></td><td>' + esc(p.metric) + '</td></tr>' +
      '</tbody></table></article>';
  }

  function renderProcessDetail(pid) {
    var p = PROCESSES.filter(function (x) { return x.id === pid; })[0];
    if (!p) { window.location.hash = "#/processes"; return; }
    var steps = (p.steps || []).map(function (step, i) {
      return '<div class="step-row" style="display:flex;gap:12px;padding:10px 0;border-bottom:1px solid #e6ecf3">' +
        '<div style="min-width:28px;height:28px;border-radius:50%;background:#0B2545;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px">' + (i + 1) + '</div>' +
        '<div style="font-size:14px;line-height:1.45">' + esc(step) + '</div></div>';
    }).join("");
    var practiceBadge = p.practice
      ? '<span class="badge badge-green">практика: ' + esc(p.practice) + '</span>'
      : '<span class="badge badge-gray">практика: нет</span>';
    var testBadge = p.test && p.test !== "—"
      ? '<span class="badge badge-green">тест: ' + esc(p.test) + ' ✓</span>'
      : '<span class="badge badge-gray">тест готовится</span>';
    var shot = p.shot
      ? '<img src="' + esc(p.shot) + '" alt="' + esc(p.name) + '" style="width:100%;border-radius:12px;border:1px solid #e6ecf3;margin-top:12px" onerror="this.style.display=\'none\'">'
      : "";
    var html = '<div class="page-head"><div><h2>' + esc(p.name) + '</h2><p>' + esc(p.chain) + '</p></div>' +
      '<div class="head-meta">' + testBadge + '<br>' + practiceBadge + '<br><a href="#/processes" style="font-size:12px">← все процессы</a></div></div>' +
      '<div class="grid">' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">как было</span></div></div>' +
      '<p style="font-size:14px;line-height:1.5">' + esc(p.before) + '</p></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">как стало</span></div></div>' +
      '<p style="font-size:14px;line-height:1.5">' + esc(p.after) + '</p></article>' +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">шаги процесса</span><h3 style="font-size:18px">' +
      esc(p.stage) + '</h3></div><span class="badge badge-blue">' + esc(p.work) + '</span></div>' + steps + shot + '</article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">узкое место</span></div></div>' +
      '<p style="font-size:14px">' + esc(p.bottleneck) + '</p></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">эффект</span></div></div>' +
      '<p style="font-size:14px">' + esc(p.metric) + '</p>' +
      '<p class="card-note">средство: ' + esc(p.tool) + '</p></article>' +
      '</div>';
    $("#view").innerHTML = html;
  }




  var AGENTS = [
    {role: "Оркестратор", name: "DSH (я)", does: "Планирует, распределяет задачи, сводит отчёты",
     human: "ставит цель", metric: "время до результата", status: "работает"},
    {role: "Субагент", name: "Парсер первички", does: "Счёт → карточка: номер, сумма, НДС, ИНН",
     human: "бухгалтер правит поле", metric: "точность полей", status: "работает"},
    {role: "Субагент", name: "Автопилот платежей", does: "Календарь, ЗРС, реестр, проверка договора",
     human: "согласование + УКЭП", metric: "0 дублей", status: "работает с гейтами"},
    {role: "Верификатор", name: "Второй агент проверки", does: "Независимый пересчёт суммы и реквизитов",
     human: "финальный вердикт", metric: "0 расхождений", status: "работает"},
    {role: "Субагент", name: "Смены и ЗП", does: "Начисление: часы × ставка, реестр на выплату",
     human: "логист утверждает", metric: "правок на смену", status: "работает"},
    {role: "Субагент", name: "Закрытие месяца", does: "ЭСМ-7, УПД, реестр ЗП, закрытие",
     human: "бухгалтер проверяет", metric: "дней до закрытия", status: "работает"},
    {role: "Субагент", name: "Сверщик", does: "Сверка с актом контрагента, расхождения до рубля",
     human: "письмо и решение", metric: "расхождений до рубля", status: "логика готова"},
    {role: "Ассистент", name: "Чат по данным", does: "Отвечает по снимку Контура и данным платформы",
     human: "владелец решает", metric: "оценка ответов", status: "работает"}
  ];

  window.renderAgentsPage = function () { renderAgents(); };


  function renderMarketing() {
    var channels = [
      ["Сайт и лендинг «Аренда техники с экипажем»", "входящие заявки", "агент готовит тексты и кейсы"],
      ["Авито / Профи / Юла", "быстрые лиды", "план подключения: объявления и обращения; обмен здесь не подтверждён"],
      ["Яндекс.Карты / 2ГИС", "локальный спрос", "агент следит за отзывами и рейтингом"],
      ["Контент и кейсы", "доверие", "агент пишет кейс по закрытой сделке"],
      ["Тендерные площадки", "крупные контракты", "внешний мониторинг; журнал загрузок на платформу не подключён"],
      ["Email и Telegram по базе", "возврат спроса", "человек отправляет после «да»"]
    ];
    var rows = channels.map(function (c) {
      return '<tr><td><b>' + esc(c[0]) + '</b></td><td>' + esc(c[1]) + '</td><td>' + esc(c[2]) + '</td></tr>';
    }).join("");
    var html = head("Маркетинг", "Задача: поток заявок на аренду техники с экипажем",
      "агент готовит — человек отправляет") +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">инструкция</span>' +
      '<h3 style="font-size:18px">Что делаем и чем меряем</h3></div><span class="badge badge-blue">каналы</span></div>' +
      '<div class="table-wrap"><table class="data"><thead><tr><th>Канал</th><th>Что даёт</th><th>Кто работает</th></tr></thead><tbody>' +
      rows + '</tbody></table></div></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">позиционирование</span>' +
      '<h3 style="font-size:17px">Как продаём себя</h3></div></div>' +
      '<p style="font-size:14px">«Спецтехника с экипажем: Люгонг и JCB, свои машинисты, документы в срок. ' +
      'Смена 8 часов, простоев не больше согласованного. Работаем по договору, ЭДО, безнал.»<br>' +
      '<span class="card-note">Не обещаем парк, которого нет: только техника из реестра.</span></p></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">метрики</span>' +
      '<h3 style="font-size:17px">Что считаем каждую неделю</h3></div></div>' +
      '<p style="font-size:14px">· показы и заявки по каналам<br>· стоимость заявки (CPL)<br>' +
      '· конверсия заявка → квалификация<br>· доля входящих против исходящих<br>· отзывы и рейтинг на картах</p></article>' +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">план</span>' +
      '<h3 style="font-size:17px">30 / 60 / 90 дней</h3></div></div>' +
      '<p style="font-size:14px"><b>30:</b> лендинг + объявления на Авито/Профи, прайс и 3 кейса, шаблоны ответов.<br>' +
      '<b>60:</b> карты и отзывы, рассылка по базе клиентов, первые 10 квалифицированных лидов.<br>' +
      '<b>90:</b> тендерный мониторинг, партнёрские площадки, первый долгосрочный контракт из маркетинга.</p></article>';
    $("#view").innerHTML = html;
  }

  function renderSales() {
    var stages = [
      ["Лид", "заявка или контакт", "агент собирает и обогащает", "человек решает, звонить ли"],
      ["Квалификация", "BANT: бюджет, полномочия, потребность, срок", "агент задаёт вопросы", "человек подтверждает"],
      ["КП и расчёт", "ставка × объём, пилот", "агент считает по прайсу", "человек согласует цену"],
      ["Пилот", "1–3 смены", "агент готовит документы", "человек ведёт объект"],
      ["Договор", "рамочный, срок 6+ мес", "агент готовит черновик", "человек подписывает"],
      ["Долгосрочный контракт", "6–12 мес, объём", "агент ведёт напоминания", "человек владелец отношений"]
    ];
    var rows = stages.map(function (x) {
      return '<tr><td><b>' + esc(x[0]) + '</b></td><td>' + esc(x[1]) + '</td><td>' + esc(x[2]) + '</td><td>' + esc(x[3]) + '</td></tr>';
    }).join("");
    var html = head("Продажи", "Задача: новые долгосрочные контракты разными каналами",
      "агент продаёт подготовкой — решение и подпись у человека") +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">воронка</span>' +
      '<h3 style="font-size:18px">Шесть шагов от лида до контракта</h3></div><span class="badge badge-blue">6 шагов</span></div>' +
      '<div class="table-wrap"><table class="data"><thead><tr><th>Этап</th><th>Что происходит</th><th>Агент</th><th>Человек</th></tr></thead><tbody>' +
      rows + '</tbody></table></div></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">каналы</span>' +
      '<h3 style="font-size:17px">Откуда берём сделки</h3></div></div>' +
      '<p style="font-size:14px">1. Постоянные клиенты — повторные заказы и рамочные договоры.<br>' +
      '2. Рекомендации подрядчиков.<br>3. Тендеры и субподряд у генподрядчиков.<br>' +
      '4. Аутрич по базе компаний (email, Telegram) — черновики готовит агент.</p></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">метрики</span>' +
      '<h3 style="font-size:17px">Чем доказать результат</h3></div></div>' +
      '<p style="font-size:14px">· лидов в неделю<br>· конверсия лид → пилот и пилот → договор<br>' +
      '· средний срок сделки<br>· сумма и срок контракта, LTV<br>· доля долгосрочных (6+ мес)</p></article>' +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">границы</span>' +
      '<h3 style="font-size:17px">Без «да» — ни одного письма</h3></div></div>' +
      '<p style="font-size:14px">Агент собирает лиды, считает цену, готовит письма и КП, ставит напоминания. ' +
      'Отправку в почту, Telegram или на тендерную площадку делает человек после согласования конкретного текста. ' +
      'Цена ниже прайса и нестандартные условия — только через владельца.</p></article>';
    $("#view").innerHTML = html;
  }

  function renderAgents() {
    var rows = AGENTS.map(function (a) {
      var color = a.role === "Верификатор" ? "#C0392B" : (a.role === "Оркестратор" ? "#0B2545" : "#1B998B");
      return '<tr><td><span class="badge" style="background:' + color + '">' + esc(a.role) + '</span></td>' +
        '<td><b>' + esc(a.name) + '</b></td><td>' + esc(a.does) + '</td><td>' + esc(a.human) +
        '</td><td>' + esc(a.metric) + '</td><td>' + esc(a.status) + '</td></tr>';
    }).join("");
    var html = head("Агенты платформы", "Кто что делает, где остаётся человек и чем меряем",
      "рамка: МАС в корпоративном управлении<br>Петухов, «Агенты 2.0»") +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">реестр</span>' +
      '<h3 style="font-size:18px">Решение и ответственность — у руководителя</h3></div>' +
      '<span class="badge badge-blue">' + AGENTS.length + ' агентов</span></div>' +
      '<div class="table-wrap"><table class="data"><thead><tr><th>Роль</th><th>Агент</th><th>Что делает сам</th>' +
      '<th>Где человек</th><th>Метрика</th><th>Статус</th></tr></thead><tbody>' + rows + '</tbody></table></div></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">цикл агента</span>' +
      '<h3 style="font-size:17px">Цель → план → действие → самопроверка</h3></div></div>' +
      '<p style="font-size:14px">Агент держит задачу сам: ставит план, действует инструментом, проверяет себя и делает ещё оборот, ' +
      'пока не выполнено. Человек задаёт цель и принимает результат.</p></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">надзор</span>' +
      '<h3 style="font-size:17px">Чем выше цена ошибки — тем жёстче надзор</h3></div></div>' +
      '<table class="data" style="font-size:13px"><thead><tr><th>Что делает агент</th><th>Надзор</th><th>У нас</th></tr></thead><tbody>' +
      '<tr><td>Читает и готовит</td><td>выборочная проверка</td><td>парсер первички, чат</td></tr>' +
      '<tr><td>Пишет в системы</td><td>подтверждение человеком</td><td>реестры, начисления</td></tr>' +
      '<tr><td>Платит, удаляет, отправляет вовне</td><td><b>только человек</b></td><td>УКЭП, письма</td></tr>' +
      '</tbody></table></article>' +
      '<article class="card span-6"><div class="card-head"><div><span class="kicker">границы</span>' +
      '<h3 style="font-size:17px">Остановка — это результат, а не ошибка</h3></div></div>' +
      '<p style="font-size:14px">Честное «не могу» лучше, чем правдоподобный отчёт. Агент останавливается сам и зовёт человека, когда:<br>' +
      '· нет документа, суммы или реквизита;<br>· две проверки дали разные суммы;<br>· платёж вне согласованного реестра;<br>' +
      '· состав людей не подтверждён.<br><span class="card-note">Права проверяет программа (harness), а не промт.</span></p></article>' +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">экономика</span>' +
      '<h3 style="font-size:17px">Формула эффекта: считаем на уровне процесса</h3></div></div>' +
      '<p style="font-size:14px">Эффект = (цена единицы <b>до</b> − цена <b>после</b>) × объём − затраты на запуск. ' +
      'В цену «после» входят проверка человеком и исправление ошибок — иначе эффект завышен.<br>' +
      'Пример: реестр месяца 30 мин × 12 = 6 ч/год; после — 12 мин × 12 = 2,4 ч/год; экономия 3,6 ч/год (18 мин/мес.).</p></article>';
    $("#view").innerHTML = html;
    if (state.me && state.me.role === "owner" && window.AIResultOrg) {
      window.AIResultOrg.mount($("#view"), function (draft) {
        if (state.chatBusy) { toast("Дождитесь завершения текущего запроса", true); return; }
        state.activeThread = null;
        state.messages = [];
        state.agentDraft = draft;
        navTo("chat");
      });
    }
  }

  function renderGrowth() {
    $("#view").innerHTML = '<div class="card"><p class="card-note">Собираю срез по разделам…</p></div>';
    api("/api/self-improve").then(function (d) {
      var rows = (d.sections || []).map(function (s) {
        return '<tr><td><b>' + esc(s.section) + '</b></td><td>' + esc(String(s.objects)) + '</td><td>' +
          esc(String(s.quality)) + ' %</td><td>' + esc(String(s.friction)) + '</td><td>' + esc(s.signal) +
          '</td><td>' + esc(s.idea) + '</td></tr>';
      }).join("");
      var html = head("Развитие платформы", "Петля: правки и трение по каждому разделу → план улучшений",
        "ежедневно в 20:00<br>отчёт приходит вам") +
        '<article class="card span-12"><div class="card-head"><div><span class="kicker">срез</span>' +
        '<h3 style="font-size:18px">Где система сопротивляется — там и улучшаем</h3></div>' +
        '<span class="badge badge-blue">Loop</span></div>' +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Раздел</th><th>Объектов</th><th>Качество</th>' +
        '<th>Трение</th><th>Сигнал</th><th>Идея улучшения</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
        '<p class="card-note">Срез на ' + esc(d.generated_at || "") + ' · всего сигналов трения: ' + esc(String(d.total_friction)) + '</p></article>';
      $("#view").innerHTML = html;
    }).catch(function () {
      $("#view").innerHTML = '<div class="card"><p class="card-note">Нет доступа к срезу развития.</p></div>';
    });
  }

  function renderDataHealth() {
    $("#view").innerHTML = '<div class="card"><p class="card-note">Считаю метрики данных…</p></div>';
    api("/api/data-health").then(function (d) {
      var v = d.volumes || {}, q = d.quality || {}, f = d.freshness || {};
      function card(value, caption, color) {
        return '<article class="card span-4"><div style="font-size:30px;font-weight:800;color:' + (color || "#0B2545") + '">' +
          esc(String(value)) + '</div><div class="card-note" style="margin-top:6px">' + esc(caption) + '</div></article>';
      }
      var products = [
        { name: "Пакет смены", owner: "главный бухгалтер", metric: "часы, ЭСМ-7, УПД, ведомость", status: "в работе" },
        { name: "Платёжный календарь", owner: "собственник", metric: "правила, ЗРС, реестры", status: "работает" },
        { name: "Доступы людей", owner: "собственник", metric: "логины, смены с телефона", status: "работает" }
      ].map(function (p) {
        return '<tr><td><b>' + esc(p.name) + '</b></td><td>' + esc(p.owner) + '</td><td>' + esc(p.metric) +
          '</td><td>' + esc(p.status) + '</td></tr>';
      }).join("");
      var html = head("Данные как актив", "DPO-метрики: объём, полнота, качество и свежесть данных платформы",
        "модуль 2<br>данные · продукты · метрики") +
        '<div class="grid">' +
        card(v.shifts + " смен", "дневных: " + (v.shifts_daily || 0) + " · месячных итогов: " + (v.shifts_monthly || 0) +
          " · часов всего: " + (v.hours || 0), "#0B2545") +
        card((v.hours_daily || 0) + " ч", "часов в дневных сменах (без месячных итогов)", "#1B998B") +
        card(q.shifts_approved_pct + " %", "смен утверждено (полнота)", "#1B998B") +
        card(v.requests + " заявок", "из них в реестрах: " + q.requests_in_register_pct + " %", "#1B998B") +
        card(v.registers + " реестров", "оплачено заявок: " + q.requests_paid_pct + " %", "#0B2545") +
        card(v.rules + " правил", "проверенных договором: " + q.rules_verified_pct + " %", "#E89B00") +
        card(q.checks_recorded + " проверок", "независимых проверок платежей", "#E89B00") +
        '</div>' +
        '<article class="card span-12"><div class="card-head"><div><span class="kicker">продукты данных</span>' +
        '<h3 style="font-size:18px">Что продаём внутрь себя</h3></div><span class="badge badge-blue">DPO</span></div>' +
        '<div class="table-wrap"><table class="data"><thead><tr><th>Продукт</th><th>Владелец</th><th>Что внутри</th><th>Статус</th></tr></thead>' +
        '<tbody>' + products + '</tbody></table></div>' +
        '<p class="card-note">Свежесть: смены — ' + esc(f.last_shift || "нет") + ' · заявки — ' + esc(f.last_request || "нет") +
        ' · события автопилота — ' + esc(f.last_occurrence || "нет") + ' · проверки — ' + esc(f.last_check || "нет") + '</p></article>' +
        '<article class="card span-12"><div class="card-head"><div><span class="kicker">качество</span>' +
        '<h3 style="font-size:18px">Где данные ещё не полные</h3></div></div>' +
        '<p style="font-size:14px;line-height:1.6">Заблокированных событий автопилота: <b>' + esc(String(q.occurrences_blocked)) +
        '</b> — это платежи, которым не хватает договора, проверок или остатка. Пока событие в блоке, деньги не двигаются.' +
        '<br>Правил без проверенного договора: <b>' + esc(String(v.rules - Math.round(v.rules * q.rules_verified_pct / 100))) +
        '</b>. Это и есть работа по данным на следующий месяц.</p></article>' +
        '<article class="card span-12"><div class="card-head"><div><span class="kicker">агенты</span>' +
        '<h3 style="font-size:18px">Кто делает работу и где остаётся человек</h3></div>' +
        '<button class="btn" id="open-agents">Открыть реестр агентов →</button></div>' +
        '<p class="card-note">8 агентов: оркестратор, субагенты, верификатор, ассистент. Надзор зависит от цены ошибки.</p></article>' +
        '<article class="card span-12"><div class="card-head"><div><span class="kicker">петля качества</span>' +
        '<h3 style="font-size:18px">Самоулучшение: правки людей → правила и примеры</h3></div>' +
        '<span class="badge badge-blue">Loop</span></div><div id="ai-loop-body"><p class="card-note">Считаю…</p></div></article>';
      $("#view").innerHTML = html;
      var openAgents = document.getElementById("open-agents");
      if (openAgents) openAgents.addEventListener("click", function () { renderAgents(); });
      api("/api/ai-loop").then(function (loop) {
        var body = $("#ai-loop-body");
        if (!body) return;
        var rows = (loop.by_field || []).map(function (x) {
          return '<tr><td>' + esc(x.process) + '</td><td>' + esc(x.field) + '</td><td>' + esc(String(x.n)) + '</td></tr>';
        }).join("") || '<tr><td colspan="3">правок пока нет — это нормально, петля только включилась</td></tr>';
        body.innerHTML = '<p style="font-size:14px">Всего правок: <b>' + esc(String(loop.total)) +
          '</b> · доля правок к сменам: <b>' + esc(String(loop.correction_rate)) + ' %</b>' +
          '<br><span class="card-note">Каждая правка человека — это траектория: она превращается в правило валидации или пример для модели. Чем меньше правок — тем точнее система.</span></p>' +
          '<div class="table-wrap"><table class="data"><thead><tr><th>Процесс</th><th>Поле</th><th>Правок</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
      }).catch(function () {});
    }).catch(function () {
      $("#view").innerHTML = '<div class="card"><p class="card-note">Нет доступа к метрикам данных.</p></div>';
    });
  }

  function renderProcesses() {
    var cards = PROCESSES.map(processCard).join("");
    var html = head("Процессы: что автоматизируем с ИИ",
      "Коротко, по методологии модуля: артефакты → тип работы → средство → узкое место → метрика",
      "6 процессов<br>автономные шаги: ≈10 % → цель 50–60 %") +
      '<article class="card span-12"><div class="card-head"><div><span class="kicker">Как читать</span><h3 style="font-size:18px">Четыре типа работы и средство под них</h3></div></div>' +
      '<table class="data" style="font-size:13px"><thead><tr><th>Тип работы</th><th>Что это</th><th>Чем автоматизируется</th></tr></thead><tbody>' +
      '<tr><td>Работа по правилам</td><td>если X, то Y — правило известно</td><td>алгоритм, скрипт, проверка</td></tr>' +
      '<tr><td>Поиск зависимостей</td><td>правила нет, но есть история данных</td><td>ML, статистика, сверки</td></tr>' +
      '<tr><td>Трансформация информации</td><td>формат в формат (скан → документ)</td><td>LLM, OCR, эмбеддинги</td></tr>' +
      '<tr><td>Проектирование деятельности</td><td>неопределённость, выбор схемы</td><td>человек + агент</td></tr>' +
      '</tbody></table><p class="card-note">Правило модуля: сначала убираем узкое место (часто организационное), потом автоматизируем обработку. Иначе ИИ ускоряет только половину цикла.</p></article>' +
      '<div class="grid">' + cards + '</div>';
    $("#view").innerHTML = html;
    $$("[data-process]").forEach(function (el) {
      el.addEventListener("click", function () {
        window.location.hash = "#/process/" + el.getAttribute("data-process");
      });
    });
  }

  function renderDocuments() {
    var s = state.snapshot;
    var docs = s.documents || {};
    var groups = docs.groups || [];
    var all = [];
    groups.forEach(function (g) {
      (g.folders || []).forEach(function (f) {
        all.push({ folder: f, group: g.name, groupUrl: g.folder_url });
      });
    });

    if (!all.length) {
      $("#view").innerHTML = head("Документы", "архив Google Диска", "нет данных") +
        '<div class="card"><div class="card-head"><div><span class="kicker">Архив</span><h3>Папки не подключены</h3></div></div><p class="card-note">Добавьте документы в <code>data/live/documents.json</code> или обновите индекс.</p></div>';
      return;
    }

    if (!state.docsFolder || !all.some(function (x) { return x.folder.id === state.docsFolder; })) {
      state.docsFolder = all[0].folder.id;
    }
    var activeItem = all.filter(function (x) { return x.folder.id === state.docsFolder; })[0] || all[0];
    var active = activeItem.folder;
    var files = active.files || [];

    var folderNav = groups.map(function (g) {
      var folders = (g.folders || []).map(function (f) {
        var n = (f.files || []).length;
        return '<button type="button" class="doc-folder' + (f.id === active.id ? " active" : "") + '" data-doc-folder="' + esc(f.id) + '">' +
          '<span class="doc-folder-icon"><svg class="icon"><use href="#i-docs"/></svg></span>' +
          '<span class="doc-folder-body"><span class="doc-folder-name">' + esc(f.name) + '</span>' +
          '<span class="doc-folder-meta">' + (n ? n + " док." : "папка") + '</span></span>' +
          '<span class="doc-folder-chevron"><svg class="icon"><use href="#i-arrow"/></svg></span></button>';
      }).join("");
      return '<div class="doc-group"><div class="doc-group-label">' + esc(g.name) + '</div>' + folders + '</div>';
    }).join("");

    var filesHtml = files.map(function (f) {
      return '<a class="doc-file" href="' + safeHref(f.url) + '" target="_blank" rel="noopener noreferrer">' +
        '<span class="doc-file-icon">' + esc(f.kind || "PDF") + '</span>' +
        '<span class="doc-file-body"><span class="doc-file-name">' + esc(f.name) + '</span>' +
        '<span class="doc-file-meta">' + esc(f.date || "") + ' · Google Диск</span></span>' +
        '<span class="doc-file-open">Открыть <svg class="icon"><use href="#i-arrow"/></svg></span></a>';
    }).join("");

    var empty = '<div class="doc-empty"><svg class="icon"><use href="#i-docs"/></svg><div><b>В папке нет отдельных файлов в индексе</b><p>' +
      esc(active.note || "Откройте папку в Google Диске — там актуальный состав документов.") +
      '</p></div></div>';

    var roots = [];
    if (docs.archive_2026 && docs.archive_2026.url) {
      roots.push('<a href="' + safeHref(docs.archive_2026.url) + '" target="_blank" rel="noopener noreferrer">Архив 2026 <svg class="icon"><use href="#i-arrow"/></svg></a>');
    }
    if (docs.root && docs.root.url) {
      roots.push('<a href="' + safeHref(docs.root.url) + '" target="_blank" rel="noopener noreferrer">Корень «Закрывающие» <svg class="icon"><use href="#i-arrow"/></svg></a>');
    }

    $("#view").innerHTML =
      head("Документы", "закрывающие документы в Google Диске", "обновлено: " + (docs.synced_at ? dateTimeFull(docs.synced_at) : "—") + "<br>источник: Google Диск") +
      '<div class="card docs-note"><svg class="icon"><use href="#i-docs"/></svg><div><b>Ссылки ведут в Google Диск</b><span>Нажмите на папку — документы появятся сразу. Файл открывается по прямой ссылке.</span></div></div>' +
      '<div class="docs-layout">' +
        '<aside class="card doc-folders">' +
          '<div class="doc-folders-head"><span class="kicker">Папки</span><span class="badge badge-blue">' + all.length + '</span></div>' +
          folderNav +
          '<div class="doc-roots">' + roots.join("") + '</div>' +
        '</aside>' +
        '<article class="card doc-panel">' +
          '<div class="doc-panel-head"><div><span class="kicker">' + esc(activeItem.group) + '</span><h3>' + esc(active.name) + '</h3><p class="doc-path">' + esc(active.path || "") + '</p></div>' +
          '<a class="btn" href="' + safeHref(active.folder_url) + '" target="_blank" rel="noopener noreferrer"><svg class="icon"><use href="#i-docs"/></svg><span class="btn-label">Открыть папку</span></a></div>' +
          (active.note ? '<p class="card-note">' + esc(active.note) + '</p>' : '') +
          '<div class="doc-files">' + (filesHtml || empty) + '</div>' +
          '<p class="card-note">Файлы помечены «В общем доступе». Если сотрудник не видит папку или файл — доступ нужно выдать в Google Диске.</p>' +
        '</article>' +
      '</div>';

    $$("[data-doc-folder]").forEach(function (b) {
      b.addEventListener("click", function () {
        state.docsFolder = b.getAttribute("data-doc-folder");
        renderDocuments();
        var panel = $(".doc-panel");
        if (panel && window.innerWidth <= 900) panel.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  }

  /* ================= CHAT ================= */
  function renderChat() {
    if (!state.threadsLoaded) {
      state.threadsLoaded = true;
      loadThreads().then(function () { renderChat(); });
      return;
    }
    var suggestions = (state.snapshot && state.snapshot.chat_suggestions) || [];
    var meta = (state.snapshot && state.snapshot.meta) || {};
    var aiOn = !!meta.ai_enabled;
    var aiModel = meta.ai_model || "";
    var threads = state.threads || [];
    var threadHtml = threads.map(function (t) {
      return '<button class="thread-btn ' + (state.activeThread && state.activeThread.id === t.id ? "active" : "") + '" data-thread="' + t.id + '">' + esc(t.title) + '<span>' + esc(dateTime(t.updated_at)) + "</span></button>";
    }).join("");
    $("#view").innerHTML =
      head("Чат с AI", "вопросы по цифрам Контура", (aiOn ? "AI включён" + (aiModel ? " · " + esc(aiModel) : "") : "ИИ не настроен · ответы по данным") + "<br>только чтение") +
      (aiOn ? "" : '<div class="ai-note"><svg class="icon"><use href="#i-alert"/></svg><span><strong>ИИ не настроен: добавьте AI_API_KEY</strong> в <code>.env</code> на сервере (см. «ПЛАТФОРМА-АУДИТ.md») и перезапустите контейнер. Пока платформа отвечает по данным и правилам — без обращения к ИИ.</span></div>') +
      '<div class="chat-layout">' +
        '<aside class="threads"><div class="threads-head"><strong>Диалоги</strong><button class="icon-btn" id="new-thread" type="button" title="Новый диалог"><svg class="icon"><use href="#i-plus"/></svg></button></div><div class="thread-list" id="thread-list">' + (threadHtml || '<div style="padding:12px;color:var(--faint);font-size:10px">Пока нет диалогов</div>') + "</div></aside>" +
        '<section class="chat-panel"><div class="chat-top"><b id="chat-title">' + esc(state.activeThread ? state.activeThread.title : "Новый вопрос") + '</b><span class="badge ' + (aiOn ? "badge-green" : "badge-amber") + '" id="chat-mode">' + (aiOn ? "AI" : "по данным · ИИ не настроен") + '</span>' + (state.activeThread ? '<button class="icon-btn" id="delete-thread" type="button" title="Удалить диалог"><svg class="icon"><use href="#i-trash"/></svg></button>' : "") + "</div>" +
          '<div class="messages" id="messages"></div>' +
          '<div class="composer"><textarea id="chat-input" rows="1" placeholder="Спросите: «Какая кредиторка?», «Что с НДС?»"></textarea><button class="send-btn" id="send-btn" type="button" aria-label="Отправить"><svg class="icon"><use href="#i-send"/></svg></button></div>' +
        "</section>" +
      "</div>";

    renderMessages();
    $("#new-thread").addEventListener("click", function () {
      state.activeThread = null; state.messages = []; renderChat();
    });
    $("#thread-list").addEventListener("click", function (e) {
      var btn = e.target.closest("[data-thread]");
      if (!btn) return;
      selectThread(Number(btn.getAttribute("data-thread")));
    });
    var del = $("#delete-thread");
    if (del) del.addEventListener("click", function () {
      if (!state.activeThread) return;
      if (!confirm("Удалить диалог?")) return;
      api("/api/chat/threads/" + state.activeThread.id, { method: "DELETE" }).then(function () {
        state.activeThread = null; state.messages = []; loadThreads(); renderChat(); toast("Диалог удалён");
      }).catch(function (err) { toast(err.message, true); });
    });
    var input = $("#chat-input");
    if (state.agentDraft) {
      input.value = state.agentDraft;
      state.agentDraft = null;
      input.dispatchEvent(new Event("input"));
      input.style.height = Math.min(140, input.scrollHeight) + "px";
      input.setSelectionRange(0, 0);
    }
    var send = $("#send-btn");
    send.addEventListener("click", sendChat);
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(); }
    });
    input.addEventListener("input", function () {
      input.style.height = "auto";
      input.style.height = Math.min(140, input.scrollHeight) + "px";
    });
    $$(".suggestion").forEach(function (btn) {
      btn.addEventListener("click", function () { input.value = btn.getAttribute("data-q") || btn.textContent; sendChat(); });
    });
    setTimeout(function () { if (input) input.focus(); }, 60);
  }

  function renderMessages() {
    var box = $("#messages");
    if (!box) return;
    var suggestions = (state.snapshot && state.snapshot.chat_suggestions) || [];
    if (!state.messages.length) {
      box.innerHTML = '<div class="chat-empty"><div class="brand-mark" style="width:44px;height:44px;font-size:24px">Р</div><h3>Спросите по цифрам</h3><p>Я отвечу по ОСВ, банку, налогам, актам и рискам. Если AI-ключ не настроен — отвечаю по данным и правилам.</p><div class="suggestions">' +
        suggestions.map(function (q) { return '<button class="suggestion" data-q="' + esc(q) + '">' + esc(q) + "</button>"; }).join("") + "</div></div>";
      $$(".suggestion", box).forEach(function (btn) {
        btn.addEventListener("click", function () { var input = $("#chat-input"); if (input) { input.value = btn.getAttribute("data-q"); sendChat(); } });
      });
      return;
    }
    box.innerHTML = state.messages.map(function (m) {
      var mode = "";
      try { var meta = JSON.parse(m.meta || "{}"); if (meta.mode) mode = meta.mode; } catch (e) {}
      var label = m.role === "assistant" ? (mode === "ai" ? "AI" : mode === "fallback_error" ? "по данным · AI недоступен" : "по данным") : "вы";
      return '<div class="msg ' + (m.role === "user" ? "user" : "assistant") + '"><div class="bubble">' + esc(m.content) + '</div><div class="meta">' + esc(label) + " · " + esc(dateTime(m.created_at)) + "</div></div>";
    }).join("");
    box.scrollTop = box.scrollHeight;
  }

  function loadThreads() {
    return api("/api/chat/threads").then(function (data) {
      state.threads = data.items || [];
      return state.threads;
    });
  }
  function selectThread(id) {
    api("/api/chat/threads/" + id).then(function (data) {
      state.activeThread = data.thread;
      state.messages = data.messages || [];
      renderChat();
    }).catch(function (err) { toast(err.message, true); });
  }
  function sendChat() {
    if (state.chatBusy) return;
    var input = $("#chat-input");
    var text = input ? input.value.trim() : "";
    if (!text) return;
    var aiOn = !!(state.snapshot && state.snapshot.meta && state.snapshot.meta.ai_enabled);
    if (!aiOn) toast("ИИ не настроен: добавьте AI_API_KEY — ответ будет по данным");
    state.chatBusy = true;
    if (input) { input.value = ""; input.style.height = "auto"; }
    var box = $("#messages");
    if (box) {
      var empty = $(".chat-empty", box);
      if (empty) box.innerHTML = "";
      box.insertAdjacentHTML("beforeend", '<div class="msg user"><div class="bubble">' + esc(text) + '</div><div class="meta">вы · сейчас</div></div><div class="msg assistant" id="typing"><div class="typing"><i></i><i></i><i></i></div></div>');
      box.scrollTop = box.scrollHeight;
    }
    var chain;
    if (state.activeThread) {
      chain = Promise.resolve(state.activeThread);
    } else {
      chain = api("/api/chat/threads", { method: "POST", body: { title: text.slice(0, 70) } }).then(function (data) {
        state.activeThread = data.thread;
        return data.thread;
      });
    }
    chain.then(function (thread) {
      return api("/api/chat/threads/" + thread.id + "/messages", { method: "POST", body: { content: text } });
    }).then(function (data) {
      state.messages = data.messages || [];
      loadThreads().then(function () { renderChat(); });
      var mode = data.mode === "ai" ? "AI" : "по данным";
      var cm = $("#chat-mode");
      if (cm) cm.textContent = mode;
      toast(mode === "AI" ? "Ответ AI" : "Ответ по данным");
    }).catch(function (err) {
      var typing = $("#typing");
      if (typing) typing.remove();
      toast(err.message, true);
    }).then(function () {
      state.chatBusy = false;
      var input2 = $("#chat-input");
      if (input2) input2.focus();
    });
  }

  /* ================= TEAM ================= */
  function renderTeam() {
    if (!state.me || state.me.role !== "owner") { navTo("pulse"); return; }
    Promise.all([
      api("/api/users"),
      api("/api/invites").catch(function () { return { items: [] }; }),
      api("/api/audit?limit=20").catch(function () { return { items: [] }; }),
      api("/api/screenshots?limit=30").catch(function () { return { items: [] }; })
    ]).then(function (res) {
      state.users = res[0].items || [];
      var invites = res[1].items || [];
      var audit = res[2].items || [];
      var shots = res[3].items || [];
      var rows = state.users.map(function (u) {
        return '<tr><td class="name">' + esc(u.name) + '<div style="font-size:9px;color:var(--faint)">' + esc(u.email) + '</div></td><td>' + esc(roleLabel(u.role)) + '</td><td><span class="badge ' + (u.is_active ? "badge-green" : "badge-gray") + '">' + (u.is_active ? "активен" : "отключён") + '</span></td><td>' + (u.must_change ? '<span class="badge badge-amber">сменить пароль</span>' : "—") + '</td><td style="text-align:right"><button class="btn btn-sm" data-edit-user="' + u.id + '">Изменить</button></td></tr>';
      }).join("");
      var inviteRows = invites.map(function (i) {
        var status = i.status === "pending" ? '<span class="badge badge-amber">ждёт регистрации</span>' :
          i.status === "used" ? '<span class="badge badge-green">использовано</span>' :
          '<span class="badge badge-gray">истекло</span>';
        var until = i.expires_at ? dateShort(new Date(Number(i.expires_at) * 1000).toISOString()) : "—";
        return '<tr><td class="name">' + esc(i.email) + '<div style="font-size:9px;color:var(--faint)">' + esc(i.name || "") + '</div></td><td>' + esc(roleLabel(i.role)) + '</td><td>' + status + '</td><td>' + until + '</td><td style="text-align:right">' + (i.status === "pending" ? '<button class="btn btn-sm" data-revoke-invite="' + i.id + '">Отозвать</button>' : "—") + '</td></tr>';
      }).join("");
      var auditLabels = {
        login: "Вход", logout: "Выход", login_failed: "Неудачный вход",
        login_blocked: "Блокировка входа", invite_create: "Приглашение",
        invite_accept: "Регистрация по приглашению", invite_delete: "Отзыв приглашения",
        user_create: "Создан пользователь", user_update: "Изменён пользователь",
        user_password_reset: "Сброс пароля", password_change: "Смена пароля",
        treasury_create: "Заявка создана", treasury_update: "Заявка изменена",
        treasury_pay_manual: "Заявка оплачена вручную", treasury_auto_match: "Автооплата по выписке",
        treasury_reject: "Заявка отклонена", treasury_restore: "Заявка возвращена",
        treasury_delete: "Заявка удалена", treasury_bank_sync: "Обновлена выписка",
        sync: "Синхронизация", sync_failed: "Ошибка синхронизации",
        seed_admin: "Создан владелец", ingest: "Принят снимок с Mac"
      };
      var shotLabels = {
        screenshot_print: "Print Screen", screenshot_snapshot: "Снимок экрана",
        "screenshot_mac-3": "Cmd+Shift+3", "screenshot_mac-4": "Cmd+Shift+4", "screenshot_mac-5": "Cmd+Shift+5",
        screenshot_hidden: "Свернул вкладку", screenshot_blur: "Ушёл со страницы"
      };
      var shotRows = shots.map(function (a) {
        return '<tr><td class="name">' + esc(shotLabels[a.action] || a.action) + '</td><td>' + esc(a.email || "—") + '</td><td>' + esc(a.ip || "—") + '</td><td>' + dateTimeFull(a.created_at) + '</td></tr>';
      }).join("");
      var auditRows = audit.map(function (a) {
        return '<tr><td class="name">' + esc(auditLabels[a.action] || a.action) + '</td><td>' + esc(a.email || "—") + '</td><td>' + esc(a.ip || "—") + '</td><td>' + dateTimeFull(a.created_at) + '</td></tr>';
      }).join("");
      $("#view").innerHTML =
        head("Команда", "доступы и приглашения", "пользователей: " + state.users.length + "<br>приглашений: " + invites.length) +
        '<div class="card"><div class="card-head"><div><span class="kicker">Доступ</span><h3 style="font-size:19px">Кто видит финансы</h3></div><div style="display:flex;gap:6px;flex-wrap:wrap"><button class="btn btn-primary" id="invite-user"><svg class="icon"><use href="#i-plus"/></svg> Пригласить</button><button class="btn" id="add-user">Пароль вручную</button></div></div>' +
          '<div class="table-wrap"><table class="data"><thead><tr><th>Сотрудник</th><th>Роль</th><th>Статус</th><th>Пароль</th><th></th></tr></thead><tbody>' + rows + "</tbody></table></div>" +
          '<p class="card-note">Роли: владелец — всё; бухгалтер — данные и чат; наблюдатель — только просмотр. Пароли хранятся в виде PBKDF2-хеша.</p></div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Приглашения</span><h3 style="font-size:19px">Ссылки на регистрацию</h3></div><span class="badge badge-blue">' + invites.filter(function (i) { return i.status === "pending"; }).length + ' активных</span></div>' +
          (inviteRows ? '<div class="table-wrap"><table class="data"><thead><tr><th>Email</th><th>Роль</th><th>Статус</th><th>Действует до</th><th></th></tr></thead><tbody>' + inviteRows + "</tbody></table></div>" : '<p class="card-note">Приглашений пока нет. Нажмите «Пригласить» — ссылка показывается один раз, её нужно передать сотруднику.</p>') +
          '<p class="card-note">Сотрудник открывает ссылку, задаёт имя и пароль — и сразу получает доступ. Ссылка одноразовая, срок — 7 дней.</p></div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Аудит</span><h3 style="font-size:19px">Последние действия</h3></div><span class="badge badge-gray">20</span></div>' +
          (auditRows ? '<div class="table-wrap"><table class="data"><thead><tr><th>Действие</th><th>Кто</th><th>IP</th><th>Когда</th></tr></thead><tbody>' + auditRows + "</tbody></table></div>" : '<p class="card-note">Журнал пока пуст.</p>') +
          '<p class="card-note">Входы, приглашения, заявки и синхронизации. Полный журнал — до 500 строк.</p></div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><div><span class="kicker">Контроль</span><h3 style="font-size:19px">Скриншоты личных кабинетов</h3></div><span class="badge ' + (shots.length ? "badge-amber" : "badge-gray") + '">' + shots.length + '</span></div>' +
          (shotRows ? '<div class="table-wrap"><table class="data"><thead><tr><th>Что заметили</th><th>Кто</th><th>IP</th><th>Когда</th></tr></thead><tbody>' + shotRows + "</tbody></table></div>" : '<p class="card-note">Скриншотов не зафиксировано.</p>') +
          '<p class="card-note">На экранах машинистов и логистов стоит водяной знак с ФИО и временем. Нажатие Print Screen (или Cmd+Shift+3/4/5) с приложением открытым фиксируется здесь; уход со вкладки тоже записывается.</p></div>';
      $("#invite-user").addEventListener("click", openInviteModal);
      $("#add-user").addEventListener("click", function () { openUserModal(); });
      $$("[data-edit-user]").forEach(function (btn) {
        btn.addEventListener("click", function () { openUserModal(Number(btn.getAttribute("data-edit-user"))); });
      });
      $$("[data-revoke-invite]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          if (!confirm("Отозвать приглашение?")) return;
          api("/api/invites/" + btn.getAttribute("data-revoke-invite"), { method: "DELETE" })
            .then(function () { toast("Приглашение отозвано"); renderTeam(); })
            .catch(function (err) { toast(err.message, true); });
        });
      });
    }).catch(function (err) { toast(err.message, true); });
  }

  function openInviteModal() {
    var html = '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>Пригласить сотрудника</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div>' +
      '<p>Создайте одноразовую ссылку. Передайте её сотруднику лично — по ней он задаст пароль.</p>' +
      '<form id="invite-form"><div class="field"><label>Email</label><input name="email" type="email" required placeholder="<EMAIL>"></div>' +
      '<div class="field"><label>Имя</label><input name="name" required placeholder="Имя Фамилия"></div>' +
      '<div class="field"><label>Ставка, ₽/час</label><input name="hourly_rate" type="number" min="0" step="0.01" placeholder="0"></div><div class="field"><label>Роль</label><select name="role"><option value="viewer">Наблюдатель</option><option value="driver">Машинист</option><option value="logist">Логист</option><option value="accountant">Бухгалтер</option><option value="owner">Владелец</option></select></div>' +
      '<div class="form-error" id="invite-error"></div><div class="form-actions"><button type="button" class="btn" data-close-modal>Отмена</button><button type="submit" class="btn btn-primary">Создать ссылку</button></div></form>';
    var modal = openModal(html);
    $$("[data-close-modal]", modal).forEach(function (b) { b.addEventListener("click", closeModal); });
    $("#invite-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var el = e.target.elements;
      var btn = e.target.querySelector("button[type=submit]");
      btn.disabled = true;
      api("/api/invites", { method: "POST", body: {
        email: el.namedItem("email").value.trim(),
        name: el.namedItem("name").value.trim(),
        role: el.namedItem("role").value
      }}).then(function (res) {
        var link = res.url || "";
        modal.innerHTML = '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>Ссылка готова</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div>' +
          '<p>Передайте эту ссылку сотруднику. Она действует 7 дней и только один раз.</p>' +
          '<div class="field"><label>Ссылка приглашения</label><input id="invite-link" readonly value="' + esc(link) + '"></div>' +
          '<div class="form-actions"><button type="button" class="btn" data-close-modal>Закрыть</button><button type="button" class="btn btn-primary" id="copy-invite">Скопировать</button></div>';
        $$("[data-close-modal]", modal).forEach(function (b) { b.addEventListener("click", closeModal); });
        $("#copy-invite").addEventListener("click", function () {
          var input = $("#invite-link");
          input.select();
          if (navigator.clipboard) navigator.clipboard.writeText(link).then(function () { toast("Ссылка скопирована"); });
          else { document.execCommand("copy"); toast("Ссылка скопирована"); }
        });
        renderTeam();
      }).catch(function (err) { $("#invite-error").textContent = err.message; btn.disabled = false; });
    });
  }

  function openUserModal(id) {
    var u = id ? state.users.filter(function (x) { return x.id === id; })[0] : null;
    var html = '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>' + (u ? "Изменить сотрудника" : "Новый сотрудник") + '</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div>' +
      '<p>Доступ к финансовым данным. Пароль передайте лично; после входа сотрудник сменит его.</p>' +
      '<form id="user-form">' +
      (u ? "" : '<div class="field"><label>Email</label><input name="email" type="email" required placeholder="<EMAIL>"></div>') +
      '<div class="field"><label>Имя</label><input name="name" required value="' + (u ? esc(u.name) : "") + '" placeholder="Имя Фамилия"></div>' +
      '<div class="field"><label>Ставка, ₽/час</label><input name="hourly_rate" type="number" min="0" step="0.01" value="' + (u && u.hourly_rate ? u.hourly_rate : "") + '"></div><div class="field"><label>Роль</label><select name="role"><option value="viewer"' + (u && u.role === "viewer" ? " selected" : "") + '>Наблюдатель</option><option value="driver"' + (u && u.role === "driver" ? " selected" : "") + '>Машинист</option><option value="logist"' + (u && u.role === "logist" ? " selected" : "") + '>Логист</option><option value="accountant"' + (u && u.role === "accountant" ? " selected" : "") + '>Бухгалтер</option><option value="owner"' + (u && u.role === "owner" ? " selected" : "") + '>Владелец</option></select></div>' +
      (u ? '<div class="field"><label>Статус</label><select name="active"><option value="1"' + (u.is_active ? " selected" : "") + '>Активен</option><option value="0"' + (!u.is_active ? " selected" : "") + '>Отключён</option></select></div>' : '<div class="field"><label>Пароль</label><input name="password" type="password" minlength="10" required placeholder="Минимум 10 символов"><div class="hint">Буквы и цифры. Сотрудник сменит при первом входе.</div></div>') +
      '<div class="field"><label>' + (u ? "Новый пароль (если нужно)" : "Повторите пароль") + '</label><input name="' + (u ? "new_password" : "password2") + '" type="password" ' + (u ? 'placeholder="Оставьте пустым, чтобы не менять"' : 'required') + '></div>' +
      '<div class="form-actions"><button type="button" class="btn" data-close-modal>Отмена</button><button type="submit" class="btn btn-primary">Сохранить</button></div></form>';
    var modal = openModal(html);
    $$("[data-close-modal]", modal).forEach(function (b) { b.addEventListener("click", closeModal); });
    $("#user-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var form = e.target;
      var el = form.elements;
      var data = {
        name: el.namedItem("name").value.trim(),
        role: el.namedItem("role").value,
        hourly_rate: Number(el.namedItem("hourly_rate") ? el.namedItem("hourly_rate").value || 0 : 0)
      };
      var promise;
      if (u) {
        data.is_active = el.namedItem("active").value === "1";
        promise = api("/api/users/" + u.id, { method: "PATCH", body: data });
        var np = el.namedItem("new_password").value;
        if (np) {
          promise = promise.then(function () { return api("/api/users/" + u.id + "/password", { method: "POST", body: { current: "", new: np } }); });
        }
      } else {
        data.email = el.namedItem("email").value.trim();
        data.password = el.namedItem("password").value;
        if (el.namedItem("password").value !== el.namedItem("password2").value) { toast("Пароли не совпадают", true); return; }
        promise = api("/api/users", { method: "POST", body: data });
      }
      promise.then(function () { closeModal(); toast("Сохранено"); renderTeam(); }).catch(function (err) { toast(err.message, true); });
    });
  }

  /* ================= account ================= */
  function openChangePassword(required) {
    if (!state.me) return;
    var html = '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>Сменить пароль</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div>' +
      (required ? '<p>Пароль выдан администратором. Смените его, чтобы продолжить.</p>' : '<p>Новый пароль — минимум 10 символов, буквы и цифры.</p>') +
      '<form id="pwd-form"><div class="field"><label>Текущий пароль</label><input name="current" type="password" required></div><div class="field"><label>Новый пароль</label><input name="new" type="password" minlength="10" required></div><div class="field"><label>Повторите</label><input name="new2" type="password" minlength="10" required></div><div class="form-actions"><button type="button" class="btn" data-close-modal>Отмена</button><button type="submit" class="btn btn-primary">Сменить</button></div></form>';
    var modal = openModal(html);
    $$("[data-close-modal]", modal).forEach(function (b) { b.addEventListener("click", closeModal); });
    $("#pwd-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var f = e.target.elements;
      if (f.namedItem("new").value !== f.namedItem("new2").value) { toast("Пароли не совпадают", true); return; }
      api("/api/change-password", { method: "POST", body: { current: f.namedItem("current").value, new: f.namedItem("new").value } })
        .then(function () { toast("Пароль изменён. Войдите заново."); setTimeout(function () { window.location.href = "/login"; }, 900); })
        .catch(function (err) { toast(err.message, true); });
    });
  }

  async function showDevices() {
    closeMenus();
    var box = openModal('<button class="btn" type="button" id="devices-close" style="float:right">Закрыть</button><h3>Мои устройства</h3><p>Загружаем сеансы…</p>');
    box.querySelector("#devices-close").onclick = closeModal;
    var status = box.querySelector("p");
    try {
      var result = await api("/api/me/sessions");
      status.textContent = "Каждая строка — отдельный вход. Завершение сеанса потребует повторного входа в этом браузере.";
      result.devices.forEach(function (item) {
        var agent = item.agent || "";
        var os = /iPhone|iPad|Android|Windows|Macintosh|Linux/.exec(agent);
        var browser = /Edg/.test(agent) ? "Edge" : /Firefox|FxiOS/.test(agent) ? "Firefox" :
          /Chrome|CriOS/.test(agent) ? "Chrome" : /Safari/.test(agent) ? "Safari" : "Браузер";
        var row = document.createElement("section");
        row.style.cssText = "border-top:1px solid var(--line);padding:14px 0";
        var name = document.createElement("strong");
        name.textContent = browser + (os ? " · " + os[0] : "") + (item.current ? " · Этот сеанс" : "");
        row.appendChild(name);
        var dates = document.createElement("p");
        dates.textContent = "Вход " + new Date(item.created).toLocaleString("ru-RU") +
          " · до " + new Date(item.expires * 1000).toLocaleString("ru-RU");
        row.appendChild(dates);
        var btn = document.createElement("button");
        btn.className = "btn";
        btn.type = "button";
        btn.textContent = item.current ? "Выйти здесь" : "Завершить сеанс";
        btn.onclick = item.current ? logout : async function () {
          if (!window.confirm("Завершить сеанс " + name.textContent + "?")) return;
          btn.disabled = true;
          try {
            await api("/api/me/sessions/" + encodeURIComponent(item.id), {method:"DELETE"});
            row.remove();
            toast("Сеанс завершён");
          } catch (err) { btn.disabled = false; toast(err.message, true); }
        };
        row.appendChild(btn);
        box.appendChild(row);
      });
    } catch (err) { status.textContent = err.message; }
  }

  function logout() {
    api("/api/logout", { method: "POST" }).then(function () { window.location.href = "/login"; })
      .catch(function () { toast("Выход не подтверждён. Проверьте соединение и повторите.", true); });
  }

  /* ================= SW / install ================= */
  function registerSW() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").then(function (reg) {
        reg.update();
      }).catch(function () {});
      var refreshing = false;
      navigator.serviceWorker.addEventListener("controllerchange", function () {
        if (!refreshing) { refreshing = true; location.reload(); }
      });
    }
  }
  function installApp() {
    if (state.deferredPrompt) {
      state.deferredPrompt.prompt();
      state.deferredPrompt.userChoice.then(function () { state.deferredPrompt = null; });
      return;
    }
    var isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
    if (isIOS) {
      openModal('<div style="display:flex;align-items:center;justify-content:space-between;gap:10px"><h3>Установить на iPhone</h3><button class="icon-btn" type="button" data-close-modal><svg class="icon"><use href="#i-close"/></svg></button></div><p>Откройте страницу в Safari → кнопка «Поделиться» → «На экран «Домой»». Приложение будет запускаться как обычное, с иконкой.</p><div class="form-actions"><button class="btn btn-primary" data-close-modal>Понятно</button></div>');
    } else {
      toast("Откройте меню браузера → «Установить приложение» / «Добавить на главный экран»");
    }
    var modal = $("#modal-root .modal");
    if (modal) $$("[data-close-modal]", modal).forEach(function (b) { b.addEventListener("click", closeModal); });
  }

  /* ================= boot ================= */
  function route() {
    var hash = window.location.hash.replace(/^#\/?/, "");
    var page = hash.split("?")[0] || "pulse";
    // «Агенты» и «Развитие» — вне общей маршрутизации: раньше падали в «Пульс»
    if (page === "agents" && state.me && state.me.role !== "driver") { state.page = "agents"; try { setActive(page); renderShellTitle(page); } catch (e) {} renderAgents(); return; }
    if (page === "growth") { state.page = "growth"; try { setActive(page); renderShellTitle(page); } catch (e) {} renderGrowth(); return; }
    if (page === "marketing") { state.page = "marketing"; try { setActive(page); renderShellTitle(page); } catch (e) {} renderMarketing(); return; }
    if (page === "sales") { state.page = "sales"; try { setActive(page); renderShellTitle(page); } catch (e) {} renderSales(); return; }
    if (page.indexOf("process/") === 0) {
      state.page = "processes";
      renderProcessDetail(page.split("/")[1]);
      return;
    }
    if (!PAGES[page]) page = "pulse";
    if (page === "team" && (!state.me || state.me.role !== "owner")) page = "pulse";
    if (state.me && state.me.role === "driver" && page !== "shifts") page = "shifts";
    if (state.me && state.me.role === "logist" && ["pulse", "shifts", "documents", "chat", "processes", "data"].indexOf(page) === -1) page = "pulse";
    state.page = page;
    renderPage();
  }

  function bindChrome() {
    $("#section-search").addEventListener("input", function (event) {
      var query = event.target.value.trim().toLocaleLowerCase("ru");
      $("#main-nav a").forEach(function (link) {
        link.classList.toggle("section-filtered", !link.textContent.toLocaleLowerCase("ru").includes(query));
      });
    });

    $("#menu-btn").addEventListener("click", function () {
      $("#sidebar").classList.add("open");
      $("#scrim").classList.add("show");
    });
    $("#scrim").addEventListener("click", function () {
      $("#sidebar").classList.remove("open");
      $("#scrim").classList.remove("show");
    });
    $("#user-btn").addEventListener("click", function (e) {
      e.stopPropagation();
      var menu = $("#user-menu");
      menu.classList.toggle("hidden");
      $("#user-btn").setAttribute("aria-expanded", menu.classList.contains("hidden") ? "false" : "true");
    });
    document.addEventListener("click", function (e) {
      if (!e.target.closest(".user-menu")) closeMenus();
    });
    $("#menu-password").addEventListener("click", function () { closeMenus(); openChangePassword(false); });
    var menuTeam = $("#menu-team");
    if (menuTeam) menuTeam.addEventListener("click", function () { closeMenus(); navTo("team"); });
    $("#menu-install").addEventListener("click", function () { closeMenus(); installApp(); });
    $("#menu-theme").addEventListener("click", function () {
      closeMenus();
      applyTheme(document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light");
    });
    var devicesButton = $("#menu-devices");
    if (devicesButton) devicesButton.addEventListener("click", showDevices);
    $("#menu-logout").addEventListener("click", logout);
    var sync = $("#sync-btn");
    if (sync) sync.addEventListener("click", function () {
      if (!confirm("Синхронизировать ОСВ и банковскую выписку? Это только чтение.")) return;
      sync.disabled = true;
      toast("Синхронизация ОСВ и банка…");
      function waitForCollector(job, until) {
        return api("/api/sync/status/" + encodeURIComponent(job)).then(function (result) {
          if (result.state !== "queued" && result.state !== "running") return result;
          if (Date.now() >= until) return result;
          return new Promise(function (resolve) { setTimeout(resolve, 5000); })
            .then(function () { return waitForCollector(job, until); });
        });
      }
      api("/api/sync", { method: "POST" }).then(function (result) {
        if (!result.job) return result;
        toast("Запрос принят. Ожидаем выгрузку с офисного Mac.");
        return waitForCollector(result.job, Date.now() + 10 * 60000);
      }).then(function (result) {
        if (result.state === "queued" || result.state === "running") {
          toast("Запрос остаётся в работе. Получение данных пока не подтверждено.");
          return;
        }
        return loadSnapshot().then(function () {
          if (state.page === "treasury") { state.treasury = null; return loadTreasury(); }
        }).then(function () {
          if (result.state === "failed") return toast("Сборщик не передал ни одного файла.", true);
          if (result.state === "partial") return toast("Частичная загрузка. Сервер принял файлов: " + result.files.length + " из 5.", true);
          if (result.results && Object.values(result.results).some(function (r) { return !r.ok; }))
            return toast("Один из источников не обновился.", true);
          toast("Загрузка завершена. Даты источников указаны в отчёте.");
        });
      }).catch(function (err) { toast(err.message, true); }).finally(function () { sync.disabled = false; });
    });
    window.addEventListener("hashchange", route);
    window.addEventListener("beforeinstallprompt", function (e) {
      e.preventDefault();
      state.deferredPrompt = e;
    });
    window.addEventListener("appinstalled", function () { toast("Приложение установлено"); });
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && state.me && state.me.role !== "driver" && Date.now() - state.lastLoad > 60000) loadSnapshot(true);
    });
    setInterval(function () {
      if (!document.hidden && state.me && state.me.role !== "driver" && Date.now() - state.lastLoad > 60000) loadSnapshot(true);
    }, 60000);
  }


  // ---------- защита личного кабинета: водяной знак + фиксация скриншотов ----------
  function wmText() {
    var u = state.me || {};
    var d = new Date();
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    var when = pad(d.getDate()) + "." + pad(d.getMonth() + 1) + "." + d.getFullYear() + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
    return (u.name || u.email || "сотрудник") + " · " + when + " · ID " + (u.id || "—");
  }

  function paintWatermark() {
    var el = $("#watermark");
    if (!el) return;
    var text = wmText();
    var cells = [];
    for (var i = 0; i < 60; i++) cells.push('<span>' + esc(text) + "</span>");
    el.innerHTML = cells.join("");
  }

  function initWatermark() {
    if (!state.me || state.me.role === "owner") return;
    if (!$("#watermark")) {
      var el = document.createElement("div");
      el.id = "watermark";
      el.setAttribute("aria-hidden", "true");
      document.body.appendChild(el);
      document.body.classList.add("wm-on");
    }
    paintWatermark();
    setInterval(paintWatermark, 30000);
    document.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    document.addEventListener("copy", function (e) { e.preventDefault(); });
    document.addEventListener("selectstart", function (e) { e.preventDefault(); });
  }

  var shotLogged = {};
  function logScreenshot(kind, notify) {
    var key = kind + ":" + (new Date().toISOString().slice(0, 16));
    if (shotLogged[key]) return;
    shotLogged[key] = true;
    api("/api/screenshot", { method: "POST", body: JSON.stringify({ kind: kind, page: state.page || "" }) }).catch(function () {});
    if (notify) toast("Скриншот зафиксирован. Администратор уведомлён.", true);
  }

  function initScreenshotGuard() {
    if (!state.me || state.me.role === "owner") return;
    document.addEventListener("keydown", function (e) {
      var k = e.key || "";
      if (k === "PrintScreen" || k === "Snapshot") { logScreenshot("print", true); }
      else if (e.metaKey && e.shiftKey && (k === "3" || k === "4" || k === "5")) { logScreenshot("mac-" + k, true); }
    });
    // уход со страницы/переключение приложения — возможная попытка снять экран из переключателя
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) logScreenshot("hidden", false);
    });
    window.addEventListener("blur", function () { logScreenshot("blur", false); });
  }

  function boot() {
    initTheme();
    api("/api/me").then(function (data) {
      state.me = data.user;
      state.syncEnabled = data.sync_enabled !== false;
      state.remoteSync = data.remote_sync_enabled === true;
      renderUser();
      bindChrome();
      registerSW();
      initWatermark();
      initScreenshotGuard();
      if (state.me.role === "driver") {
        state.page = "shifts";
        $$("#main-nav a").forEach(function (a) { if (a.getAttribute("data-page") !== "shifts") a.classList.add("hidden"); });
        $$(".bottom-nav a").forEach(function (a) { if (a.getAttribute("data-page") !== "shifts") a.classList.add("hidden"); });
        $$(".topbar-actions .btn-primary, #sync-btn").forEach(function (b) { b.classList.add("hidden"); });
        return null;
      }
      return loadSnapshot();
    }).then(function () {
      route();
    }).catch(function (err) {
      if (err && err.message !== "Требуется вход") toast(err.message, true);
      setTimeout(function () { window.location.href = "/login"; }, 800);
    });
  }

  boot();
})();
