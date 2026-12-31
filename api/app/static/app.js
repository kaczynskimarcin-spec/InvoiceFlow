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
const ENVIRONMENTS = { test: "środowisko testowe", demo: "środowisko demo", prod: "produkcja" };

const $ = (id) => document.getElementById(id);
let invoices = [];
let connection = {};
let query = "";
let category = "";
let zoom = 1;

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

async function addPayment(invoice, value, paidOn = today()) {
  const { id } = await api(`invoices/${invoice.id}/payments`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ amount: value.toFixed(2), paid_on: paidOn }),
  });
  await refresh();
  await render(false);
  const left = invoices.find((item) => item.id === invoice.id).remaining_amount;
  toast(`Faktura ${invoice.invoice_number}: ${left ? `zostało ${amount(left, invoice.currency)}` : "zapłacona w całości"}`,
    false, () => removePayment(invoice, { id, amount: value, paid_on: paidOn }, false));
}

const payRest = (invoice) => addPayment(invoice, invoice.remaining_amount).catch((error) => toast(error.message, true));

async function removePayment(invoice, payment, canUndo = true) {
  try {
    await api(`invoices/${invoice.id}/payments/${payment.id}`, { method: "DELETE" });
    await refresh();
    await render(false);
    toast(`Usunięto wpłatę ${amount(payment.amount, invoice.currency)}`, false, canUndo &&
      (() => addPayment(invoice, payment.amount, payment.paid_on).catch((error) => toast(error.message, true))));
  } catch (error) {
    toast(error.message, true);
  }
}

// Usługa sama sprawdza KSeF, więc otwarty panel dopytuje ją o nowe rekordy
async function checkForNew() {
  if (document.hidden) return;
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
  $("company").replaceChildren(
    h("span", { class: "avatar", "aria-hidden": "true" }, "NIP"),
    h("span", {}, h("b", {}, connection.nip ?? "Brak NIP"), h("span", { class: "muted" }, `KSeF, ${ENVIRONMENTS[connection.environment] ?? connection.environment}`),
      connection.sync_error && h("span", { class: "late", title: connection.sync_error }, "Błąd synchronizacji")),
  );
}

function topbar(title, back) {
  document.title = `${title} | InvoiceFlow`;
  $("topbar").replaceChildren(
    ...(back ? [h("a", { class: "icon-btn", href: "#/", "aria-label": "Wróć do listy" }, icon("back"))] : []),
    h("h1", {}, title), h("span", { class: "spacer" }),
    h("button", { class: "btn primary", onclick: sync }, icon("sync"), "Sprawdź teraz"),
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
      categorySelect(category, "Filtruj po kategorii", (value) => { category = value; show(); }, true)),
    results,
  );
}

function categorySelect(selected, label, change, all = false) {
  return h("select", { "aria-label": label, onchange: (event) => change(event.target.value) },
    all && h("option", { value: "" }, "Wszystkie kategorie"),
    Object.entries(CATEGORIES).map(([value, name]) => h("option", { value, selected: value === selected }, name)));
}

function empty(filter) {
  const [title, text] = !invoices.length
    ? ["Nie ma jeszcze faktur", "KSeF jest sprawdzany automatycznie co 15 minut. Nowe faktury pojawią się tu same."]
    : query || category ? ["Nic nie znaleziono", "Zmień wyszukiwany tekst lub kategorię."]
    : ["Pusto", `Żadna faktura nie ma teraz statusu „${STATUSES[filter].label}”.`];
  return h("div", { class: "empty" }, h("h2", {}, title), h("p", {}, text));
}

function table(rows) {
  return h("table", { class: "list" },
    h("thead", {}, h("tr", {}, ["Numer", "Sprzedawca", "Wystawiona", "Termin płatności"].map((name) => h("th", {}, name)),
      h("th", { class: "num" }, "Brutto"), h("th", {}, "Status"), h("th", {}, "Kategoria"))),
    h("tbody", {}, rows.map((invoice) => h("tr", {},
      h("td", {}, h("a", { href: `#/faktura/${invoice.id}` }, invoice.invoice_number)),
      h("td", {}, invoice.seller_name ?? "Brak nazwy", h("small", {}, `NIP ${invoice.seller_nip}`)),
      h("td", {}, day(invoice.issue_date)),
      h("td", {}, invoice.paid ? h("span", { class: "badge paid" }, "Zapłacona")
        : h("span", { class: isLate(invoice) ? "late" : "" }, day(invoice.due_date) ?? "Nie podano", isLate(invoice) && " (po terminie)")),
      h("td", { class: "num" }, h("b", {}, money(invoice.gross_amount)), ` ${invoice.currency}`,
        isPartial(invoice) && h("small", {}, `zostało ${money(invoice.remaining_amount)}`)),
      h("td", {}, badge(invoice), invoice.issues.length > 0 &&
        h("small", { class: "issue" }, invoice.issues.map((issue) => ISSUES[issue.code]).join(", "))),
      h("td", {}, CATEGORIES[invoice.category]),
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
    ...(groups.length ? groups.map(paymentGroup) : [h("div", { class: "card empty" }, h("h2", {}, "Wszystko zapłacone"),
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
        isPartial(invoice) && h("small", { class: "muted" }, `z ${money(invoice.amount_due)}`),
        isPartial(invoice) && paidBar(invoice)),
      h("div", { class: "pay" },
        invoice.remaining_amount > 0 && h("button", { class: "btn", "aria-label": `Dodaj wpłatę do faktury ${invoice.invoice_number}`, onclick: () => openPayment(invoice) }, icon("plus"), "Wpłata"),
        h("button", { class: "btn", "aria-label": `Oznacz fakturę ${invoice.invoice_number} jako zapłaconą w całości`, onclick: () => payRest(invoice) }, icon("check"), "Zapłacona")),
    ))),
  );
}

// --- wpłaty ---

const paidShare = (invoice) => invoice.amount_due ? Math.round(invoice.paid_amount / invoice.amount_due * 100) : 100;
const paidBar = (invoice) => h("progress", { value: paidShare(invoice), max: 100, "aria-label": `Zapłacono ${paidShare(invoice)}%` });

// Przyjmuje zapis polski i angielski: 1 234,56 oraz 1234.56
function readAmount(text) {
  const clean = text.replace(/[\s\u00a0]/g, "").replace(",", ".");
  return /^\d+(\.\d{1,2})?$/.test(clean) ? Math.round(Number(clean) * 100) : null;
}

function openPayment(invoice) {
  const left = Math.round(invoice.remaining_amount * 100); // liczymy w groszach
  const text = (cents) => (cents / 100).toFixed(2).replace(".", ",");
  const slider = h("input", { type: "range", min: 0, max: 100, step: 1, value: 100, "aria-label": "Część pozostałej kwoty w procentach" });
  const field = h("input", { type: "text", inputmode: "decimal", autocomplete: "off", value: text(left), id: "payment-amount" });
  const when = h("input", { type: "date", value: today(), max: today(), id: "payment-date" });
  const percent = h("output", {}, "100%");
  const result = h("p", { class: "result", role: "status" });
  const save = h("button", { class: "btn primary", type: "submit" }, icon("check"), "Zapisz wpłatę");
  const dialog = $("dialog");
  const check = () => {
    const cents = readAmount(field.value);
    const problem = cents == null ? "Wpisz kwotę, np. 150,00."
      : cents === 0 ? "Kwota musi być większa od zera."
      : cents > left ? `To więcej niż pozostało do zapłaty (${amount(left / 100, invoice.currency)}).`
      : !when.value || when.value > today() ? "Podaj datę wpłaty, najpóźniej dzisiejszą." : null;
    result.classList.toggle("late", Boolean(problem));
    result.replaceChildren(problem ?? (cents === left ? "Faktura będzie zapłacona w całości."
      : `Po tej wpłacie zostanie ${amount((left - cents) / 100, invoice.currency)}.`));
    save.disabled = Boolean(problem);
    return cents;
  };
  slider.addEventListener("input", () => {
    field.value = text(Math.round(left * slider.value / 100));
    percent.value = `${slider.value}%`;
    check();
  });
  field.addEventListener("input", () => {
    const cents = check();
    if (cents == null) return;
    slider.value = Math.min(100, cents / left * 100);
    percent.value = `${slider.value}%`;
  });
  when.addEventListener("input", check);
  const submit = async (event) => {
    event.preventDefault();
    const cents = check();
    if (save.disabled) return;
    save.disabled = true;
    try {
      await addPayment(invoice, cents / 100, when.value);
      dialog.close();
    } catch (error) {
      result.classList.add("late");
      result.replaceChildren(error.message);
      save.disabled = false;
    }
  };
  dialog.replaceChildren(
    h("header", {}, h("h2", { id: "dialog-title" }, `Wpłata do faktury ${invoice.invoice_number}`),
      h("button", { class: "icon-btn", "aria-label": "Zamknij", onclick: () => dialog.close() }, icon("close"))),
    h("p", { class: "muted" }, invoice.seller_name ?? `NIP ${invoice.seller_nip}`),
    h("p", {}, "Pozostało do zapłaty: ", h("b", {}, amount(invoice.remaining_amount, invoice.currency)),
      isPartial(invoice) && ` z ${amount(invoice.amount_due, invoice.currency)}`),
    h("form", { onsubmit: submit },
      h("div", { class: "slider" }, slider, percent),
      h("div", { class: "inputs" },
        h("label", { for: "payment-amount" }, `Kwota (${invoice.currency})`, field), h("label", { for: "payment-date" }, "Data wpłaty", when)),
      result, h("footer", {}, save)),
  );
  check();
  dialog.showModal();
  field.select();
}

function paymentHistory(invoice) {
  const { currency } = invoice;
  const rows = invoice.payments.map((payment) => h("li", {},
    h("span", {}, day(payment.paid_on)), h("b", {}, amount(payment.amount, currency)),
    h("span", { class: "muted" }, payment.from_invoice ? "Wykazana na fakturze" : ""),
    !payment.from_invoice && h("button", { class: "icon-btn", title: "Usuń wpłatę", "aria-label": `Usuń wpłatę ${amount(payment.amount, currency)} z dnia ${day(payment.paid_on)}`, onclick: () => removePayment(invoice, payment) }, icon("close"))));
  return h("section", { class: "card history" },
    h("header", {}, h("h2", {}, "Płatności"),
      invoice.remaining_amount > 0 && h("button", { class: "btn", onclick: () => openPayment(invoice) }, icon("plus"), "Dodaj wpłatę")),
    h("div", { class: "sums" },
      h("span", {}, "Do zapłaty ", h("b", {}, amount(invoice.amount_due, currency))),
      h("span", {}, "Zapłacono ", h("b", {}, amount(invoice.paid_amount, currency))),
      h("span", {}, "Pozostało ", h("b", {}, amount(invoice.remaining_amount, currency)))),
    paidBar(invoice),
    invoice.amount_due !== invoice.gross_amount && h("p", { class: "muted" },
      `Kwota do zapłaty różni się od brutto (${amount(invoice.gross_amount, currency)}), bo faktura zawiera obciążenia lub odliczenia.`),
    rows.length ? h("ul", {}, rows)
      : h("p", { class: "muted" }, invoice.paid_at_issue ? "Sprzedawca oznaczył fakturę jako zapłaconą." : "Nie ma jeszcze wpłat."));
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
      h("button", { class: "btn primary", onclick: () => { dialog.close(); payRest(invoice); } }, icon("check"), "Zapłacona")),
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
    { name: "Pobranie", long: "Pobrano z KSeF", icon: "download", state: "done", note: moment(invoice.created_at) },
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
    invoice.paid && h("p", {}, h("span", { class: "badge paid" }, "Zapłacona")),
    h("p", { class: "ksef-no" }, `Numer KSeF: ${invoice.ksef_number}`),
  );
}

function preview(invoice, animate) {
  const sheet = paper(invoice);
  const apply = (value) => {
    zoom = Math.min(2, Math.max(0.6, value));
    sheet.style.zoom = zoom;
  };
  apply(zoom);
  if (animate) {
    const beam = h("div", { class: "beam", onanimationend: () => beam.remove() });
    sheet.append(beam);
  }
  const tool = (label, name, action) => h("button", { class: "icon-btn", "aria-label": label, title: label, onclick: action }, icon(name));
  return h("section", { class: "preview" }, h("div", { class: "scroll", tabindex: "0", "aria-label": "Obszar podglądu" }, sheet),
    h("div", { class: "zoom" },
      tool("Pomniejsz", "minus", () => apply(zoom - 0.2)),
      tool("Powiększ", "plus", () => apply(zoom + 0.2)),
      tool("Dopasuj", "fit", () => apply(1))));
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
      h("div", {}, h("dt", {}, "Kategoria"),
        h("dd", {}, categorySelect(invoice.category, "Kategoria faktury", (value) => changeCategory(invoice, value))))));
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
      !invoice.paid && h("button", { class: "btn", onclick: () => payRest(invoice) }, "Zapłacona w całości")),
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
      h("div", {}, h("h2", {}, "Dane prosto z KSeF"),
        h("p", {}, connection.last_sync ? `Ostatnia synchronizacja: ${moment(connection.last_sync)}` : "Synchronizacja jeszcze się nie zakończyła.")),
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
