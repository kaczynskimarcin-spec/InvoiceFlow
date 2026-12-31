const STATUSES = {
  new: { label: "Nowa", nav: "Nowe", icon: "inbox" },
  needs_review: { label: "Do sprawdzenia", nav: "Do sprawdzenia", icon: "alert" },
  approved: { label: "Zatwierdzona", nav: "Zatwierdzone", icon: "check-circle" },
};
const TYPES = {
  Vat: "Faktura VAT", Kor: "Faktura korygująca", Zal: "Faktura zaliczkowa", Roz: "Faktura rozliczeniowa",
  Upr: "Faktura uproszczona", KorZal: "Korekta faktury zaliczkowej", KorRoz: "Korekta faktury rozliczeniowej",
};
const CATEGORIES = { fuel: "Paliwo", equipment: "Sprzęt", services: "Usługi", materials: "Materiały", other: "Inne" };
const ISSUES = {
  nip: "Błędny NIP", due_date: "Błędny termin", total: "Niezgodna suma", items: "Niezgodne pozycje", duplicate: "Możliwy duplikat",
};

const $ = (id) => document.getElementById(id);
let invoices = [];
let connection = {};
let query = "";
let category = "";
let zoom = null; // null oznacza dopasowanie do szerokości

// --- pomocnicze ---

// Dane z faktur trafiają do strony wyłącznie jako tekst, nigdy jako HTML
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
}

const number = (value, options) => value == null ? "" : new Intl.NumberFormat("pl-PL", { useGrouping: "always", ...options }).format(value);
const amount = (value, currency) => value == null ? null : `${money(value)} ${currency}`;
const money = (value) => number(value, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const price = (value) => number(value, { minimumFractionDigits: 2, maximumFractionDigits: 8 });
const quantity = (value) => number(value, { maximumFractionDigits: 6 });
const day = (value) => value ? value.split("-").reverse().join(".") : null;
const moment = (value) => new Date(value).toLocaleString("pl-PL", { dateStyle: "medium", timeStyle: "short" });
const account = (value) => /^\d{26}$/.test(value ?? "") ? value.replace(/^(\d\d)/, "$1 ").replace(/(\d{4})(?=\d)/g, "$1 ") : value;
const vatRate = (value) => /^\d+$/.test(value ?? "") ? `${value}%` : value ?? "";
const today = () => new Date().toLocaleDateString("sv-SE");
const isPartial = (invoice) => !invoice.paid && invoice.paid_amount !== 0;
const seller = (invoice) => invoice.seller_name ?? `NIP ${invoice.seller_nip}`;
const isLate = (invoice) => !invoice.paid && invoice.due_date && invoice.due_date < today();

function plural(count, one, few, many) {
  if (count === 1) return one;
  const last = count % 10;
  return last >= 2 && last <= 4 && ![12, 13, 14].includes(count % 100) ? few : many;
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Brak połączenia z usługą InvoiceFlow. Sprawdź, czy kontenery działają.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Błąd ${response.status}`);
  }
  return response.status === 204 ? null : response.json();
}

let toastTimer;
function toast(message, error = false, undo = null) {
  clearTimeout(toastTimer);
  const close = () => $("toast").replaceChildren();
  $("toast").replaceChildren(
    h("div", { class: error ? "error" : "" }, icon(error ? "alert" : "check-circle"), message,
      undo && h("button", { class: "undo", onclick: undo }, "Cofnij"),
      h("button", { class: "icon-btn", "aria-label": "Zamknij komunikat", onclick: close }, icon("close"))),
  );
  if (!error) toastTimer = setTimeout(close, 5000);
}

// --- dane ---

async function refresh() {
  [invoices, connection] = await Promise.all([api("invoices"), api("status")]);
}

async function sync(event) {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const result = await api("sync", { method: "POST" });
    const found = result.fetched
      ? `Pobrano ${result.fetched} ${plural(result.fetched, "nową fakturę", "nowe faktury", "nowych faktur")}.`
      : "Brak nowych faktur.";
    toast(result.complete ? found : `${found} KSeF ogranicza liczbę zapytań, dokończ za ${Math.ceil(result.retry_after / 60)} min.`);
    await refresh();
    await render();
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function changeStatus(id, status, message) {
  try {
    await api(`invoices/${id}/status`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status }),
    });
    await refresh();
    await render(false);
    toast(message);
  } catch (error) {
    toast(error.message, true);
  }
}

async function changeCategory(invoice, value) {
  try {
    await api(`invoices/${invoice.id}/category`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ category: value }),
    });
    await refresh();
    toast(`Kategoria: ${CATEGORIES[value]}. Tak samo oznaczymy następne faktury tego sprzedawcy.`);
  } catch (error) {
    toast(error.message, true);
    await render(false);
  }
}

async function setPaid(invoice, value, paidOn = today()) {
  const before = invoice.paid_amount;
  await api(`invoices/${invoice.id}/paid-amount`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ amount: value.toFixed(2), paid_on: paidOn }),
  });
  await refresh();
  await render(false);
  const current = invoices.find((item) => item.id === invoice.id);
  const state = current.paid ? "opłacona w całości" : `zostało ${amount(current.remaining_amount, invoice.currency)}`;
  // Zmniejszenie kasuje wpłaty z historii, więc nie da się go wiernie cofnąć
  const grew = Math.abs(value) > Math.abs(before);
  toast(`Faktura ${invoice.invoice_number}: ${state}`, false, grew && (() => setPaid(current, before).catch(failed)));
}

const failed = (error) => toast(error.message, true);

async function removePayment(invoice, payment) {
  try {
    await api(`invoices/${invoice.id}/payments/${payment.id}`, { method: "DELETE" });
    await refresh();
    await render(false);
    const current = invoices.find((item) => item.id === invoice.id);
    const before = Math.round((current.paid_amount + payment.amount) * 100) / 100;
    toast(`Usunięto wpłatę ${amount(payment.amount, invoice.currency)}`, false,
      () => setPaid(current, before, payment.paid_on).catch(failed));
  } catch (error) {
    failed(error);
  }
}

// Usługa sama sprawdza KSeF, więc otwarty panel dopytuje ją o nowe rekordy
async function checkForNew() {
  if (document.hidden || document.querySelector(".menu.open")) return;
  try {
    const current = await api("status");
    if (current.newest_invoice === connection.newest_invoice) {
      if (current.sync_error !== connection.sync_error) { connection = current; company(); }
      return;
    }
    const known = new Set(invoices.map((invoice) => invoice.id));
    await refresh();
    const added = invoices.filter((invoice) => !known.has(invoice.id));
    const section = location.hash.replace(/^#\//, "").split("/")[0];
    if (section === "faktura") {
      navigation(null); // otwartej faktury nie przerysowujemy
    } else {
      const searching = document.activeElement?.type === "search";
      await render();
      if (searching) document.querySelector(".search input").focus();
    }
    if (added.length) {
      toast(added.length === 1 ? `Nowa faktura ${added[0].invoice_number}, ${added[0].seller_name ?? added[0].seller_nip}`
        : `${added.length} ${plural(added.length, "nowa faktura", "nowe faktury", "nowych faktur")} z KSeF.`);
    }
  } catch { /* chwilowy brak połączenia, spróbujemy przy następnym sprawdzeniu */ }
}

// --- wspólne części ---

function navigation(filter) {
  const link = (key, label, name, count) =>
    h("a", { href: key ? `#/${key}` : "#/", "aria-current": filter === key ? "page" : null },
      icon(name), label, h("span", { class: "count" }, String(count)));
  $("nav").replaceChildren(
    link("", "Wszystkie", "doc", invoices.length),
    ...Object.entries(STATUSES).map(([key, item]) =>
      link(key, item.nav, item.icon, invoices.filter((invoice) => invoice.status === key).length)),
    link("platnosci", "Płatności", "calendar", invoices.filter((invoice) => !invoice.paid).length),
  );
  company();
}

function company() {
  const name = connection.company ?? "InvoiceFlow";
  $("company").replaceChildren(
    h("span", { class: "avatar", "aria-hidden": "true" }, name.slice(0, 1).toUpperCase()),
    h("span", {}, h("b", {}, name), h("span", { class: "muted" }, connection.nip ? `NIP ${connection.nip}` : "KSeF niepołączony"),
      connection.sync_error && h("span", { class: "late", title: connection.sync_error }, "Błąd synchronizacji")),
  );
}

function topbar(title, back) {
  document.title = `${title} | InvoiceFlow`;
  $("topbar").replaceChildren(
    ...(back ? [h("a", { class: "icon-btn", href: "#/", "aria-label": "Wróć do listy" }, icon("back"))] : []),
    h("h1", {}, title), h("span", { class: "spacer" }),
    connection.sample ? h("span", { class: "badge" }, "Dane przykładowe")
      : connection.connected ? h("button", { class: "btn primary", onclick: sync }, icon("sync"), "Sprawdź teraz") : "",
  );
}

const badge = (invoice) => h("span", { class: `badge ${invoice.status}` }, STATUSES[invoice.status].label);

// --- lista ---

function renderList(filter) {
  topbar(filter ? STATUSES[filter].nav : "Faktury");
  const results = h("div", { class: "card table-wrap" });
  const show = () => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = invoices.filter((invoice) => {
      const text = `${invoice.invoice_number} ${invoice.seller_name ?? ""} ${invoice.seller_nip} ${invoice.ksef_number}`.toLowerCase();
      return (!filter || invoice.status === filter) && (!category || invoice.category === category) && words.every((word) => text.includes(word));
    });
    results.replaceChildren(rows.length ? table(rows) : empty(filter));
  };
  show();
  $("view").replaceChildren(
    h("div", { class: "filters" }, h("label", { class: "search card" }, icon("search"),
      h("input", {
        type: "search", placeholder: "Szukaj po numerze, sprzedawcy lub NIP", "aria-label": "Szukaj faktur", value: query,
        oninput: (event) => { query = event.target.value; show(); },
      })),
      categoryMenu(category, "Filtruj po kategorii", (value) => { category = value; show(); },
        invoices.filter((invoice) => !filter || invoice.status === filter))),
    results,
  );
}

// Lista kategorii. Z podanymi fakturami działa jako filtr: ma liczniki i pozycję „Wszystkie kategorie”.
function categoryMenu(selected, label, change, counted = null) {
  const names = counted ? { "": "Wszystkie kategorie", ...CATEGORIES } : CATEGORIES;
  const count = (value) => counted.filter((invoice) => !value || invoice.category === value).length;
  const face = () => [icon(selected || "grid"), h("span", {}, names[selected]), icon("chevron")];
  const button = h("button", { class: "menu-button", type: "button", "aria-haspopup": "listbox", "aria-expanded": "false",
    "aria-label": `${label}: ${names[selected]}`, onclick: () => (menu.classList.contains("open") ? close() : show()) }, face());
  const options = Object.entries(names).map(([value, name]) => h("li", {
    role: "option", tabindex: "-1", "data-value": value, "aria-selected": String(value === selected), onclick: () => choose(value),
  }, h("span", { class: "tile" }, icon(value || "grid")), h("span", {}, name),
  counted && h("span", { class: "count" }, String(count(value))), icon("check")));
  const list = h("ul", { role: "listbox", "aria-label": label }, options);
  const menu = h("div", { class: "menu", onkeydown: keys }, button,
    h("div", { class: "shade", onclick: () => close() }), list);
  const outside = (event) => { if (!menu.contains(event.target)) close(false); };

  function show() {
    menu.classList.add("open");
    button.setAttribute("aria-expanded", "true");
    const box = button.getBoundingClientRect();
    menu.classList.toggle("up", innerHeight - box.bottom < list.offsetHeight + 16 && box.top > list.offsetHeight + 16);
    options.find((option) => option.dataset.value === selected).focus({ preventScroll: true });
    addEventListener("pointerdown", outside);
  }
  function close(focus = true) {
    menu.classList.remove("open");
    button.setAttribute("aria-expanded", "false");
    removeEventListener("pointerdown", outside);
    if (focus) button.focus({ preventScroll: true });
  }
  function choose(value) {
    const changed = value !== selected;
    selected = value;
    options.forEach((option) => option.setAttribute("aria-selected", String(option.dataset.value === value)));
    button.replaceChildren(...face());
    button.setAttribute("aria-label", `${label}: ${names[value]}`);
    close();
    if (changed) change(value);
  }
  function keys(event) {
    const opened = menu.classList.contains("open");
    if (!opened) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); show(); }
      return;
    }
    const at = options.indexOf(document.activeElement);
    const last = options.length - 1;
    const next = { ArrowDown: Math.min(last, at + 1), ArrowUp: Math.max(0, at - 1), Home: 0, End: last }[event.key];
    if (next != null) options[next].focus();
    else if (event.key === "Escape") close();
    else if (event.key === "Tab") { close(); return; }
    else if ((event.key === "Enter" || event.key === " ") && at >= 0) choose(options[at].dataset.value);
    else {
      const letter = event.key.toLowerCase();
      options.find((option) => names[option.dataset.value].toLowerCase().startsWith(letter))?.focus();
    }
    event.preventDefault();
  }
  return menu;
}

function empty(filter) {
  const [title, text] = !invoices.length
    ? ["Nie ma jeszcze faktur", connection.connected
      ? "KSeF jest sprawdzany automatycznie co 15 minut. Nowe faktury pojawią się tu same."
      : "Uzupełnij KSEF_NIP i KSEF_TOKEN w pliku .env albo wczytaj przykładowe dane. Obie drogi opisuje README."]
    : query || category ? ["Nic nie znaleziono", "Zmień wyszukiwany tekst lub kategorię."]
    : ["Pusto", `Żadna faktura nie ma teraz statusu „${STATUSES[filter].label}”.`];
  return h("div", { class: "empty" }, h("h2", {}, title), h("p", {}, text));
}

function table(rows) {
  return h("table", { class: "list" },
    h("thead", {}, h("tr", {}, ["Numer", "Sprzedawca", "Termin płatności"].map((name) => h("th", {}, name)),
      h("th", { class: "num" }, "Brutto"), ["Płatność", "Status", "Kategoria"].map((name) => h("th", {}, name)))),
    h("tbody", {}, rows.map((invoice) => h("tr", {},
      h("td", { class: "c-number" }, h("a", { href: `#/faktura/${invoice.id}` }, invoice.invoice_number), h("small", {}, `z ${day(invoice.issue_date)}`)),
      h("td", { class: "c-seller" }, invoice.seller_name ?? "Brak nazwy", h("small", {}, `NIP ${invoice.seller_nip}`)),
      h("td", { class: "c-due" }, h("span", { class: isLate(invoice) ? "late" : "" }, day(invoice.due_date) ?? "Nie podano"),
        !invoice.paid && invoice.due_date && h("small", { class: isLate(invoice) ? "late" : "" }, when(daysLeft(invoice)))),
      h("td", { class: "c-gross num" }, h("b", {}, money(invoice.gross_amount)), ` ${invoice.currency}`,
        isPartial(invoice) && h("small", {}, `zostało ${money(invoice.remaining_amount)}`)),
      h("td", { class: "c-pay" }, payPill(invoice)),
      h("td", { class: "c-status" }, badge(invoice), invoice.issues.length > 0 &&
        h("small", { class: "issue" }, invoice.issues.map((issue) => ISSUES[issue.code]).join(", "))),
      h("td", { class: "c-category" }, h("span", { class: "category" }, icon(invoice.category), CATEGORIES[invoice.category])),
    ))),
  );
}

// --- terminarz płatności ---

const daysLeft = (invoice) => invoice.due_date && Math.round((Date.parse(invoice.due_date) - Date.parse(today())) / 86_400_000);

function when(days) {
  if (days === 0) return "dzisiaj";
  if (days === 1) return "jutro";
  if (days > 0) return `za ${days} dni`;
  return days === -1 ? "1 dzień po terminie" : `${-days} dni po terminie`;
}

// Kwot w różnych walutach nie wolno dodawać do siebie
function totals(rows) {
  const sums = new Map();
  for (const row of rows) sums.set(row.currency, (sums.get(row.currency) ?? 0) + Math.round(row.remaining_amount * 100));
  return sums.size ? [...sums].map(([currency, cents]) => amount(cents / 100, currency)) : ["Nic do zapłaty"];
}

function renderPayments() {
  topbar("Terminarz płatności");
  const unpaid = invoices.filter((invoice) => !invoice.paid)
    .map((invoice) => ({ ...invoice, days: daysLeft(invoice) }))
    .sort((a, b) => (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999") || a.id - b.id);
  const between = (from, to) => unpaid.filter((row) => row.days != null && row.days >= from && row.days <= to);
  const late = between(-Infinity, -1);
  const tile = (label, rows, style = "") => h("div", { class: `card tile ${style}` }, h("h2", {}, label),
    totals(rows).map((sum) => h("b", {}, sum)),
    h("span", { class: "muted" }, `${rows.length} ${plural(rows.length, "faktura", "faktury", "faktur")}`));
  const groups = [
    ["Po terminie", late], ["Dzisiaj", between(0, 0)], ["Następne 7 dni", between(1, 7)],
    ["Od 8 do 30 dni", between(8, 30)], ["Później", between(31, Infinity)],
    ["Bez podanego terminu", unpaid.filter((row) => row.days == null)],
  ].filter(([, rows]) => rows.length);
  $("view").replaceChildren(
    h("div", { class: "tiles" }, tile("Po terminie", late, late.length ? "overdue" : ""),
      tile("Dziś i następne 7 dni", between(0, 7)), tile("Dziś i następne 30 dni", between(0, 30))),
    ...(groups.length ? groups.map(paymentGroup) : [h("div", { class: "card empty" }, h("h2", {}, "Wszystko opłacone"),
      h("p", {}, "Nowa faktura do zapłaty pojawi się tu sama."))]),
  );
}

function paymentGroup([title, rows]) {
  return h("section", { class: "card payments" },
    h("header", {}, h("h2", {}, title), h("b", {}, totals(rows).join(" + "))),
    h("ul", {}, rows.map((invoice) => h("li", {},
      h("div", { class: "when" }, h("b", {}, day(invoice.due_date) ?? "Brak terminu"),
        invoice.days != null && h("small", { class: invoice.days < 0 ? "late" : "muted" }, when(invoice.days))),
      h("div", { class: "who" }, h("b", {}, invoice.seller_name ?? `NIP ${invoice.seller_nip}`),
        h("small", {}, h("a", { href: `#/faktura/${invoice.id}` }, invoice.invoice_number),
          invoice.status === "needs_review" && h("span", { class: "badge needs_review" }, "Do sprawdzenia przed zapłatą"))),
      h("div", { class: "account" }, invoice.bank_account
        ? [h("span", {}, account(invoice.bank_account)),
          invoice.remaining_amount > 0 && h("button", { class: "btn", "aria-label": `Dane do przelewu za fakturę ${invoice.invoice_number}`, onclick: () => openTransfer(invoice) }, icon("transfer-icon"), "Przelew")]
        : h("span", { class: "muted" }, "Brak rachunku na fakturze")),
      h("div", { class: "num" }, h("b", {}, amount(invoice.remaining_amount, invoice.currency)),
        isPartial(invoice) && h("small", { class: "muted" }, `z ${money(invoice.amount_due)}`)),
      h("div", { class: "pay" }, payPill(invoice),
        h("button", { class: "btn quick", title: "Oznacz jako opłaconą w całości", "aria-label": `Oznacz fakturę ${invoice.invoice_number} jako opłaconą w całości`,
          onclick: () => setPaid(invoice, invoice.amount_due).catch(failed) }, icon("check"))),
    ))),
  );
}

// --- status płatności ---

// Częściowo opłacona nigdy nie pokazuje 0% ani 100%
function paidShare(invoice) {
  if (invoice.paid) return 100;
  const share = Math.round(invoice.paid_amount / invoice.amount_due * 100);
  return invoice.paid_amount ? Math.min(99, Math.max(1, share)) : 0;
}

// Zielona część to zapłacone, czerwona to pozostałe. Kliknięcie zmienia płatność.
function payPill(invoice) {
  const share = paidShare(invoice);
  const label = invoice.paid ? "Opłacona" : share ? `Częściowo ${share}%` : "Nieopłacona";
  const fixed = invoice.paid_at_issue || !invoice.amount_due;
  const pill = fixed ? h("span", { class: "pill", title: "Sprzedawca wykazał fakturę jako opłaconą" }, label)
    : h("button", { class: "pill", title: "Zmień płatność", "aria-label": `${label}. Zmień płatność za fakturę ${invoice.invoice_number}`, onclick: () => openPayment(invoice) },
      label, icon("chevron"));
  pill.style.setProperty("--share", `${share}%`);
  return pill;
}

// Przyjmuje zapis polski i angielski: 1 234,56 oraz 1234.56
function readAmount(text) {
  const clean = text.replace(/[\s\u00a0]/g, "").replace(",", ".");
  return /^\d+(\.\d{1,2})?$/.test(clean) ? Math.round(Number(clean) * 100) : null;
}

function openPayment(invoice) {
  // Liczymy w groszach i bez znaku, bo korekta na minus ma ujemną kwotę
  const cents = (value) => Math.round(Math.abs(value) * 100);
  const [due, paid, declared] = [invoice.amount_due, invoice.paid_amount, invoice.declared_amount].map(cents);
  const sign = Math.sign(invoice.amount_due);
  const shown = (value) => amount(value / 100, invoice.currency);
  const text = (value) => (value / 100).toFixed(2).replace(".", ",");
  const slider = h("input", { type: "range", min: 0, max: 100, step: 1, "aria-label": "Zapłacona część w procentach" });
  const field = h("input", { type: "text", inputmode: "decimal", autocomplete: "off", id: "payment-amount" });
  const paidOn = h("input", { type: "date", value: today(), max: today(), id: "payment-date" });
  const percent = h("output", {});
  const result = h("p", { class: "result", role: "status" });
  const save = h("button", { class: "btn primary", type: "submit" }, icon("check"), "Zapisz");
  const dialog = $("dialog");
  const choices = [
    [declared ? null : "Nieopłacona", (value) => value === 0, () => 0],
    ["Częściowo", (value) => value > 0 && value < due, () => (paid > 0 && paid < due ? paid : Math.max(declared, Math.round(due / 2)))],
    ["Opłacona", (value) => value === due, () => due],
  ].filter(([label]) => label).map(([label, matches, value]) => ({
    matches, node: h("button", { type: "button", "aria-pressed": "false", onclick: () => set(value()) }, label),
  }));

  function check() {
    const value = readAmount(field.value);
    const change = value - paid;
    const problem = value == null ? "Wpisz kwotę, np. 150,00."
      : value > due ? `To więcej niż kwota do zapłaty (${shown(due)}).`
      : value < declared ? `Sprzedawca wykazał już na fakturze wpłatę ${shown(declared)}.`
      : change > 0 && (!paidOn.value || paidOn.value > today()) ? "Podaj datę wpłaty, najpóźniej dzisiejszą." : null;
    const left = value === due ? "Faktura będzie opłacona w całości." : `Zostanie do zapłaty ${shown(due - value)}.`;
    result.classList.toggle("late", Boolean(problem));
    result.replaceChildren(problem ?? (change > 0 ? `Nowa wpłata: ${shown(change)}. ${left}`
      : change < 0 ? `Z historii zniknie ${shown(-change)}. ${left}` : left));
    save.disabled = Boolean(problem) || change === 0;
    if (value != null) {
      const share = due ? Math.min(100, value / due * 100) : 100;
      slider.style.setProperty("--share", `${share}%`);
      percent.value = `${value >= due ? 100 : value ? Math.min(99, Math.max(1, Math.round(share))) : 0}%`;
      for (const choice of choices) choice.node.setAttribute("aria-pressed", String(choice.matches(value)));
    }
    paidOn.disabled = change < 0;
    return value;
  }
  function set(value) {
    field.value = text(value);
    slider.value = value / due * 100;
    check();
  }
  slider.addEventListener("input", () => set(Math.max(declared, Math.round(due * slider.value / 100))));
  field.addEventListener("input", () => {
    const value = check();
    if (value != null) slider.value = Math.min(100, value / due * 100);
  });
  paidOn.addEventListener("input", check);
  const submit = async (event) => {
    event.preventDefault();
    const value = check();
    if (save.disabled) return;
    save.disabled = true;
    try {
      await setPaid(invoice, sign * value / 100, paidOn.disabled ? today() : paidOn.value);
      dialog.close();
    } catch (error) {
      result.classList.add("late");
      result.replaceChildren(error.message);
      save.disabled = false;
    }
  };
  dialog.replaceChildren(
    h("header", {}, h("h2", { id: "dialog-title" }, `Płatność za fakturę ${invoice.invoice_number}`),
      h("button", { class: "icon-btn", "aria-label": "Zamknij", onclick: () => dialog.close() }, icon("close"))),
    h("p", { class: "muted" }, seller(invoice)),
    h("form", { onsubmit: submit },
      h("div", { class: "choices", role: "group", "aria-label": "Status płatności" }, choices.map((choice) => choice.node)),
      h("div", { class: "slider" }, slider, percent),
      h("div", { class: "inputs" },
        h("label", { for: "payment-amount" }, `Zapłacono z ${shown(due)}`, field), h("label", { for: "payment-date" }, "Data wpłaty", paidOn)),
      result, h("footer", {}, save)),
  );
  set(paid);
  dialog.showModal();
  slider.focus();
}

function paymentHistory(invoice) {
  const { currency } = invoice;
  const bar = h("div", { class: "bar", "aria-hidden": "true" });
  bar.style.setProperty("--share", `${paidShare(invoice)}%`);
  const rows = invoice.payments.map((payment) => h("li", {},
    h("span", {}, day(payment.paid_on)), h("b", {}, amount(payment.amount, currency)),
    h("span", { class: "muted" }, payment.from_invoice ? "Wykazana na fakturze" : ""),
    !payment.from_invoice && h("button", { class: "icon-btn", title: "Usuń wpłatę", "aria-label": `Usuń wpłatę ${amount(payment.amount, currency)} z dnia ${day(payment.paid_on)}`, onclick: () => removePayment(invoice, payment) }, icon("close"))));
  return h("section", { class: "card history" },
    h("header", {}, h("h2", {}, "Płatności"), payPill(invoice)),
    h("div", { class: "sums" },
      h("span", {}, "Do zapłaty ", h("b", {}, amount(invoice.amount_due, currency))),
      h("span", {}, "Zapłacono ", h("b", {}, amount(invoice.paid_amount, currency))),
      h("span", {}, "Pozostało ", h("b", {}, amount(invoice.remaining_amount, currency)))),
    bar,
    invoice.amount_due !== invoice.gross_amount && h("p", { class: "muted" },
      `Kwota do zapłaty różni się od brutto (${amount(invoice.gross_amount, currency)}), bo faktura zawiera obciążenia lub odliczenia.`),
    rows.length ? h("ul", {}, rows)
      : h("p", { class: "muted" }, invoice.paid_at_issue ? "Sprzedawca oznaczył fakturę jako opłaconą." : "Nie ma jeszcze wpłat."));
}

// --- dane do przelewu ---

async function copy(text, button) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    button.replaceChildren("Nie udało się");
    return;
  }
  const before = [...button.childNodes];
  button.replaceChildren(icon("check"), "Skopiowano");
  setTimeout(() => button.replaceChildren(...before), 1500);
}

function openTransfer(invoice) {
  // Kwota bez spacji i waluty, żeby formularz banku ją przyjął
  const plain = (value) => value.toFixed(2).replace(".", ",");
  // Przy niepełnej kwocie VAT dzielimy proporcjonalnie
  const vat = invoice.vat_amount == null ? null : Math.round(invoice.vat_amount * invoice.remaining_amount / invoice.gross_amount * 100) / 100;
  const rows = [
    ["Odbiorca", invoice.seller_name],
    ["Rachunek", account(invoice.bank_account), invoice.bank_account],
    ["Kwota", amount(invoice.remaining_amount, invoice.currency), plain(invoice.remaining_amount)],
    ["Tytuł", `Faktura ${invoice.invoice_number}`],
    ...(invoice.split_payment ? [
      ["W tym VAT", amount(vat, invoice.currency), vat == null ? null : plain(vat)],
      ["NIP odbiorcy", invoice.seller_nip],
      ["Nr faktury", invoice.invoice_number],
    ] : []),
  ].filter(([, shown]) => shown).map(([label, shown, value = shown]) => [label, shown, value]);
  const dialog = $("dialog");
  const copyButton = (label, text, name) => {
    const button = h("button", { class: "btn", "aria-label": name, onclick: () => copy(text, button) }, icon("copy"), label);
    return button;
  };
  dialog.replaceChildren(
    h("header", {}, h("h2", { id: "dialog-title" }, "Dane do przelewu"),
      h("button", { class: "icon-btn", "aria-label": "Zamknij", onclick: () => dialog.close() }, icon("close"))),
    ...(invoice.status === "needs_review" ? [h("p", { class: "note" }, icon("alert"), "Ta faktura czeka na sprawdzenie. Wyjaśnij uwagi przed zapłatą.")] : []),
    ...(invoice.split_payment ? [h("p", { class: "note" }, icon("alert"), "Obowiązkowa podzielona płatność. W banku wybierz przelew podzielony (MPP).")] : []),
    h("dl", {}, rows.map(([label, shown, value]) => h("div", {}, h("dt", {}, label), h("dd", {}, shown),
      copyButton("Kopiuj", value, `Kopiuj: ${label}`)))),
    h("footer", {}, copyButton("Kopiuj wszystko", rows.map(([label, , value]) => `${label}: ${value}`).join("\n"), "Kopiuj wszystkie dane"),
      h("button", { class: "btn primary", onclick: () => { dialog.close(); setPaid(invoice, invoice.amount_due).catch(failed); } }, icon("check"), "Opłacona")),
  );
  dialog.showModal();
}

// --- faktura ---

function stages(invoice) {
  const approved = invoice.status === "approved";
  const flagged = invoice.status === "needs_review";
  const count = invoice.issues.length;
  const found = count ? `${count} ${plural(count, "uwaga", "uwagi", "uwag")}` : null;
  return [
    { name: "Pobranie", long: connection.sample ? "Wczytano przykład" : "Pobrano z KSeF", icon: "download", state: "done", note: moment(invoice.created_at) },
    invoice.processing_note
      ? { name: "Odczyt", long: "Odczyt danych", icon: "read", state: "warn", note: invoice.processing_note }
      : { name: "Odczyt", long: "Odczytano dane", icon: "read", state: "done", note: "Zakończono" },
    { name: "Weryfikacja", long: "Weryfikacja", icon: "eye", state: approved ? "done" : flagged ? "warn" : "now",
      note: approved ? (found ? `Zakończono, ${found}` : "Zakończono") : found ?? (flagged ? "Wymaga sprawdzenia" : "Bez uwag, czeka na decyzję") },
    { name: "Zatwierdzenie", long: "Zatwierdzenie", icon: "check", state: approved ? "done" : "", note: approved ? "Zatwierdzona" : "Oczekuje" },
  ];
}

function paper(invoice) {
  const mark = (field, text) => h("mark", { "data-field": field }, text);
  const party = (title, prefix, id) => h("div", {}, h("h3", {}, title),
    h("b", {}, mark(`${prefix}_name`, invoice[`${prefix}_name`] ?? "Brak nazwy")),
    invoice[`${prefix}_address`] && h("p", {}, mark(`${prefix}_address`, invoice[`${prefix}_address`])),
    id && h("p", {}, "NIP / ID: ", mark(`${prefix}_id`, id)));
  const withVat = invoice.items.some((item) => item.amounts_include_vat);
  const corrected = invoice.items.some((item) => item.before_correction);
  return h("article", { class: "paper", "aria-label": "Podgląd faktury" },
    h("div", { class: "paper-head" }, h("h2", {}, (TYPES[invoice.invoice_type] ?? "Faktura")),
      h("div", {}, h("p", {}, "Numer: ", h("b", {}, mark("number", invoice.invoice_number))),
        h("p", {}, "Data wystawienia: ", mark("issue", day(invoice.issue_date))),
        invoice.due_date && h("p", {}, "Termin płatności: ", mark("due", day(invoice.due_date))))),
    h("div", { class: "parties" }, party("Sprzedawca", "seller", invoice.seller_nip), party("Nabywca", "buyer", invoice.buyer_id)),
    invoice.items.length
      ? h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Nazwa"), h("th", { class: "num" }, "Ilość"),
          h("th", { class: "num" }, withVat ? "Cena brutto" : "Cena netto"), h("th", { class: "num" }, "VAT"),
          h("th", { class: "num" }, withVat ? "Wartość brutto" : "Wartość netto"))),
        h("tbody", {}, invoice.items.map((item) => h("tr", { class: item.before_correction ? "before" : null },
          h("td", {}, item.description ?? "Bez nazwy", corrected && (item.before_correction ? " (przed korektą)" : " (po korekcie)")),
          h("td", { class: "num" }, `${quantity(item.quantity)} ${item.unit ?? ""}`),
          h("td", { class: "num" }, price(item.unit_price)),
          h("td", { class: "num" }, vatRate(item.vat_rate)),
          h("td", { class: "num" }, money(item.amount))))))
      : h("p", { class: "muted" }, "Faktura nie zawiera odczytanych pozycji."),
    h("div", { class: "totals" },
      h("div", {}, "Netto", mark("net", `${money(invoice.net_amount)} ${invoice.currency}`)),
      h("div", {}, "VAT", mark("vat", amount(invoice.vat_amount, invoice.currency) ?? "Nie podano")),
      h("div", { class: "sum" }, "Razem brutto", mark("gross", `${money(invoice.gross_amount)} ${invoice.currency}`))),
    invoice.bank_account && h("p", {}, "Rachunek: ", mark("account", account(invoice.bank_account))),
    invoice.paid && h("p", {}, h("span", { class: "badge paid" }, "Opłacona")),
    h("p", { class: "ksef-no" }, `Numer KSeF: ${invoice.ksef_number}`),
  );
}

function preview(invoice, animate) {
  const sheet = paper(invoice);
  // Na telefonie cała kartka mieści się na szerokość, bez przewijania w bok
  const fitted = () => Math.min(1, ($("view").clientWidth - 56) / 520);
  const apply = (value) => {
    zoom = value && Math.min(2, Math.max(0.5, value));
    sheet.style.zoom = zoom ?? fitted();
  };
  apply(zoom);
  if (animate) {
    const beam = h("div", { class: "beam", onanimationend: () => beam.remove() });
    sheet.append(beam);
  }
  const tool = (label, name, action) => h("button", { class: "icon-btn", "aria-label": label, title: label, onclick: action }, icon(name));
  return h("section", { class: "preview" }, h("div", { class: "scroll", tabindex: "0", "aria-label": "Obszar podglądu" }, sheet),
    h("div", { class: "zoom" },
      tool("Pomniejsz", "minus", () => apply((zoom ?? fitted()) - 0.2)),
      tool("Powiększ", "plus", () => apply((zoom ?? fitted()) + 0.2)),
      tool("Dopasuj", "fit", () => apply(null))));
}

function fields(invoice) {
  const highlight = (field, on) =>
    document.querySelector(`.paper [data-field="${field}"]`)?.classList.toggle("on", on);
  const rows = [
    ["number", "Numer", invoice.invoice_number],
    ["issue", "Wystawiona", day(invoice.issue_date)],
    ["due", "Termin", invoice.due_date ? day(invoice.due_date) + (isLate(invoice) ? " (po terminie)" : "") : null],
    ["seller_name", "Sprzedawca", invoice.seller_name],
    ["seller_id", "NIP", invoice.seller_nip],
    ["seller_address", "Adres", invoice.seller_address],
    ["account", "Rachunek", account(invoice.bank_account)],
    ["net", "Netto", `${money(invoice.net_amount)} ${invoice.currency}`],
    ["vat", "VAT", amount(invoice.vat_amount, invoice.currency)],
    ["gross", "Brutto", h("b", {}, `${money(invoice.gross_amount)} ${invoice.currency}`)],
  ];
  const wrong = new Set(invoice.issues.flatMap((issue) => issue.fields));
  return h("section", { class: "card" }, h("h2", {}, "Odczytane dane"),
    h("dl", { class: "fields" }, rows.map(([field, label, value]) =>
      h("div", { class: wrong.has(field) ? "wrong" : null, onmouseenter: () => highlight(field, true), onmouseleave: () => highlight(field, false) },
        h("dt", {}, label), value ? h("dd", {}, value) : h("dd", { class: "muted" }, "Nie podano"), value && icon(wrong.has(field) ? "alert" : "check"))),
      h("div", { class: "category-row" }, h("dt", {}, "Kategoria"),
        h("dd", {}, categoryMenu(invoice.category, "Kategoria faktury", (value) => changeCategory(invoice, value))))));
}

function issues(invoice) {
  return h("section", { class: "issues" }, icon("alert"), h("div", {}, h("h2", {}, "Uwagi z walidacji"),
    h("ul", {}, invoice.issues.map((issue) => h("li", {}, issue.message,
      issue.invoice_id && [" ", h("a", { href: `#/faktura/${issue.invoice_id}` }, "Zobacz tamtą fakturę")])))));
}

function side(invoice, steps) {
  const progress = steps.filter((step) => step.state === "done").length * 25;
  const approve = h("button", { class: "btn primary", onclick: () => changeStatus(invoice.id, "approved", "Faktura zatwierdzona.") }, icon("check"), invoice.issues.length ? "Zatwierdź mimo uwag" : "Zatwierdź");
  const review = h("button", { class: "btn", onclick: () => changeStatus(invoice.id, "needs_review", "Faktura oznaczona do sprawdzenia.") },
    invoice.status === "approved" ? "Cofnij do sprawdzenia" : "Do sprawdzenia");
  return h("aside", { class: "card side" }, h("h2", {}, "Dokument"),
    h("a", { class: "file", href: `invoices/${invoice.id}/xml`, download: `${invoice.ksef_number}.xml`, title: "Pobierz XML" },
      h("span", { class: "tile" }, icon("doc")),
      h("span", {}, `${invoice.ksef_number}.xml`, h("br"), h("span", { class: "muted" }, "Pobierz oryginał"))),
    h("h3", {}, "Status"),
    h("ol", { class: "timeline" }, steps.map((step) => h("li", { class: step.state }, step.long, h("small", {}, step.note)))),
    h("div", { class: "progress" }, h("div", {}, h("span", {}, "Postęp"), h("span", {}, `${progress}%`)),
      h("progress", { value: progress, max: 100, "aria-label": "Postęp obiegu faktury" })),
    h("div", { class: "actions" }, invoice.status !== "approved" && approve, invoice.status !== "needs_review" && review,
      invoice.bank_account && invoice.remaining_amount > 0 &&
        h("button", { class: "btn", onclick: () => openTransfer(invoice) }, icon("transfer-icon"), "Dane do przelewu"),
      !invoice.paid && h("button", { class: "btn", onclick: () => openPayment(invoice) }, "Zmień płatność")),
  );
}

function renderInvoice(invoice, animate) {
  topbar(`Faktura ${invoice.invoice_number}`, true);
  const steps = stages(invoice);
  $("view").replaceChildren(
    h("ol", { class: "steps", "aria-label": "Etapy obiegu" }, steps.map((step) =>
      h("li", { class: step.state, "aria-current": step.state === "now" ? "step" : null }, h("span", { class: "dot" }, icon(step.icon)), h("span", {}, step.name)))),
    ...(invoice.issues.length ? [issues(invoice)] : []),
    h("div", { class: "detail" }, preview(invoice, animate), fields(invoice), side(invoice, steps)),
    paymentHistory(invoice),
    h("section", { class: "banner" }, icon("shield"),
      h("div", {}, h("h2", {}, connection.sample ? "Przykładowa faktura" : "Dane prosto z KSeF"),
        h("p", {}, connection.sample ? "Firmy i kwoty są zmyślone, a plik XML ma prawdziwą strukturę z KSeF."
          : connection.last_sync ? `Ostatnia synchronizacja: ${moment(connection.last_sync)}` : "Synchronizacja jeszcze się nie zakończyła.")),
      h("span", { class: "tag" }, icon("doc"), `Struktura ${invoice.form_code}`),
      h("span", { class: "tag" }, icon("shield"), "Skrót pliku zgodny")),
  );
}

// --- adresy ---

let latest = 0;
async function render(animate = true) {
  const current = ++latest;
  const [section = "", id] = location.hash.replace(/^#\//, "").split("/");
  if (section === "faktura") {
    const invoice = await api(`invoices/${encodeURIComponent(id)}`);
    if (current !== latest) return; // w międzyczasie otwarto inny widok
    navigation(null);
    renderInvoice(invoice, animate);
  } else if (section === "platnosci") {
    navigation(section);
    renderPayments();
  } else {
    const filter = section in STATUSES ? section : "";
    navigation(filter);
    renderList(filter);
  }
}

async function open() {
  try {
    await render();
    scrollTo(0, 0);
  } catch (error) {
    topbar("Faktury", true);
    $("view").replaceChildren(h("div", { class: "empty card" }, h("h2", {}, "Nie udało się otworzyć strony"), h("p", {}, error.message)));
  }
}

$("dialog").addEventListener("click", (event) => { if (event.target === event.currentTarget) event.target.close(); });
addEventListener("hashchange", () => { $("dialog").close(); open(); });
refresh().catch((error) => toast(error.message, true)).then(open);
setInterval(checkForNew, 20_000);
