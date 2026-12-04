// The CoreForged page's script. The server sends one line before this file, `const WORDS = {...};`: every sentence the
// page shows, from the gateway's one dictionary of words, whose wording is fixed. Nothing here keeps anything in the
// browser's storage, in a cookie or in the address, and the shard never goes into the page: after a send it is held in
// a variable only while the claim may still need it, so the buyer can add or correct the email without pasting the
// shard again.
(() => {
  "use strict";

  // Every request goes to "/" + token + its route. The token is the address bar's path with every leading and trailing
  // slash dropped, so no address built here can start with "//", which a browser would read as another host.
  const token = location.pathname.replace(/^\/+|\/+$/g, "");
  const RUNNING = ["sending", "verifying", "downloading", "installing", "decrypting", "docking"];
  const KEEPS_THE_SHARD = RUNNING.concat(["email_needed", "wrong_email", "email_check", "email_mismatch"]);
  const SHOWS_THE_EMAIL_ROW = ["email_needed", "wrong_email", "email_check", "email_mismatch"];
  const ENDED = ["done", "expired", "too_many_tries"];
  const SHARD = /^[0-9a-f]{64}$/i;
  // How often a live page with no claim running asks for its status all the same: the heartbeat that tells its server
  // a tab has it open, so that opening the menu again refreshes this tab instead of opening another window. It is the
  // server's HEARTBEAT_S, and a test keeps the two equal. Each ask for the status says it is a tab's own, in the
  // header the server reads for that (its TAB_HEADER).
  const HEARTBEAT_MS = 3000;
  // "hidden" says the browser has put this tab in the background. The server doesn't count a tab nobody can see as the menu
  // being open, so opening the menu again shows a window the buyer can see, and that window's cookie retires this tab.
  const A_TABS_OWN = { "CoreForged-Tab": "1" };
  const A_HIDDEN_TABS_OWN = { "CoreForged-Tab": "hidden" };
  const tabsHeaders = () => (document.visibilityState === "hidden" ? A_HIDDEN_TABS_OWN : A_TABS_OWN);
  const MAX_KEY_BYTES = 3000; // the server's MAX_KEY_BYTES: a longer key is refused here, before it is sent

  const byId = (id) => document.getElementById(id);
  const addProduct = byId("add-product");
  const shardForm = byId("shard-form");
  const shardField = byId("shard");
  const emailRow = byId("email-row");
  const emailField = byId("email");
  const emailNote = byId("email-note");
  const sendButton = byId("send");
  const steps = byId("steps");
  const stepNews = byId("step-news");
  const message = byId("message");
  const notices = byId("notices");
  const expires = byId("expires");
  const products = byId("products");
  const standingNote = byId("standing-note");
  const folderSection = byId("folder"); // "Your business folder": each recorded folder, and where to type one while none is recorded (the status carries "folder" for the owner's own page alone)
  const folderList = byId("folder-list");
  const folderWhere = byId("folder-where");
  const folderWhereText = byId("folder-where-text");
  const folderWhereInput = byId("folder-where-input");
  const folderWhereSend = byId("folder-where-send");
  const folderSaid = byId("folder-said");
  let folderWhereId = null; // the where control's id, from the status
  let folderWired = false; // the where control's button is wired once
  const asks = byId("asks"); // the cards for the asks the owner answers here: the AI's spend run, a key's removal
  const askList = byId("ask-list");
  const answers = byId("answers"); // the questions already answered, each with the choices to change it to: the owner's own page only
  const answerList = byId("answer-list");
  const ownerLog = byId("owner-log"); // the owner's log, checked: whole, or the first broken entry
  const extrasCard = byId("extras"); // install a kit and import seeds: the owner's own page only (the status carries "extras" for no other)
  const extrasCounts = byId("extras-counts");
  const extrasMessage = byId("extras-message");
  const kitFile = byId("extras-kit-file");
  const seedsBlock = byId("extras-seeds");
  const seedsFile = byId("extras-seeds-file");
  const seedsProduct = byId("extras-seeds-product");
  const seedsProperty = byId("extras-seeds-property");
  const shownCounts = new Map(); // count id -> its list item, kept across statuses so a count never moves while it waits
  let extrasLimit = 16 * 1024 * 1024; // the server's MAX_UPLOAD_BYTES, from the status
  let extrasBusy = false; // a file is being read or sent
  const ASK_WORDS = { yes: WORDS.ask_yes, skip: WORDS.ask_skip, no: WORDS.ask_no, later: WORDS.ask_later };
  const ASK_HOLD_MS = 1500; // a card's buttons wait this long after it appears or moves, so a click meant for another lands nowhere
  const shownAnswers = new Map(); // card id -> its list item, as shownAsks keeps the asks
  const shownAsks = new Map(); // card id -> its list item, kept across statuses so a card never moves while it stays
  const desktopNote = byId("desktop-note");
  const emailOnFile = byId("email-on-file");
  const emailMasked = byId("email-masked");
  const updateButton = byId("update-email");
  const emailForm = byId("email-form");
  const newEmailField = byId("new-email");
  const saveButton = byId("save-email");
  const emailMessage = byId("email-message");
  const waitingBox = byId("waiting");
  const resultBox = byId("result");
  const resultName = byId("result-name");
  const resultLine = byId("result-line");
  const againButton = byId("again");
  const visitBox = byId("visit");
  const visitList = byId("visit-list");
  const restartLine = byId("restart-line");
  const resultMark = byId("result-mark");
  const keyCard = byId("key-card");
  const keyForm = byId("key-form");
  const keyName = byId("key-name");
  const keyService = byId("key-service");
  const keyGrant = byId("key-grant");
  const keyValue = byId("key-value");
  const keyReplaceField = byId("key-replace-field");
  const keyReplace = byId("key-replace-name");
  const keyLede = byId("key-lede");
  const keySend = byId("key-send");
  const keyMessage = byId("key-message");
  let shownVisit = ""; // the visit's list as shown, so a poll that brings the same one leaves it alone
  let reopened = false; // the buyer pressed Add another product and the server took the page back to ready: its next closing time may be later, once

  let keptShard = null; // the shard last sent, while the claim may still need it
  let sentEmail = null; // the email sent with it
  let checkedEmail = null; // the email an email_check answer questioned; sent again unchanged, it is confirmed
  let checkedNewEmail = null; // the same, for the update form
  let lastState = null;
  let expiresAt = null;
  let expiryTimer = null;
  let pollTimer = null;
  let beatTimer = null; // the heartbeat's next ask, while the page is live and no claim runs
  let expired = false;
  let canDock = false; // the products list said its owned products can dock and undock here
  let actions = []; // each row with a Dock or Undock button: {product, item, button, label, status, result, busy}
  let canSwitch = false; // the products list said each standing yes it shows has a switch here (the gateway's page)
  let standing = {}; // the standing yes of each product claimed here but the KeyRing, by plugin name, as last listed
  let switches = []; // each row's standing yes: {product, on, since, by, input, said, result, busy, wanted}
  let switchCount = 0; // so each switch's checkbox and line have ids of their own, however often the list is rebuilt

  // A request to the page's own server. Only an answer the route gives is believed: one of its statuses, with a JSON
  // object that fits. Anything else, a network error included, means the server has gone or another program answers on
  // its port, so the page ends at once, asks nothing more, and the answer is null.
  async function ask(route, statuses, fits, options) {
    if (!expired && token !== "") {
      try {
        const answer = await fetch("/" + token + route, { ...options, credentials: "same-origin", cache: "no-store" });
        const body = statuses.includes(answer.status) ? await answer.json() : null;
        if (isObject(body) && fits(body, answer.status)) return body;
      } catch (error) {
        // no answer, or one that isn't JSON
      }
    }
    expire();
    return null;
  }

  function post(route, body, statuses) {
    const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    return ask(route, statuses, () => true, options);
  }

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  // What render reads of a status, so an answer that only looks like one can't break the page.
  function isStatus(status) {
    return typeof status.state === "string" && typeof status.message === "string" &&
      typeof status.expires_at === "string" && Array.isArray(status.steps) && status.steps.every(isObject) &&
      Array.isArray(status.notices) && isObject(status.email);
  }

  function isProducts(found) {
    return Array.isArray(found) && found.every(isObject);
  }

  function listItem(text) {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }

  function say(text) {
    message.textContent = text;
  }

  function startPolling() {
    if (pollTimer === null) pollTimer = setInterval(refresh, 1000);
  }

  function stopPolling() {
    if (pollTimer !== null) clearInterval(pollTimer);
    pollTimer = null;
  }

  // The heartbeat: a timeout set again once each answer is shown, so a slow answer never has a second ask stacked
  // behind it. The polling above asks every second while a claim runs, and a page that has ended has no more to hear.
  function beatSoon() {
    if (beatTimer === null) beatTimer = setTimeout(beat, HEARTBEAT_MS);
  }

  function beat() {
    beatTimer = null;
    refresh();
  }

  function stopBeating() {
    if (beatTimer !== null) clearTimeout(beatTimer);
    beatTimer = null;
  }

  // The menu was opened again while this tab had it open, and the server says so once, in a status answer: the tab
  // reloads, to show the menu as it is now. Where a reload would lose something of the buyer's (a shard the page keeps
  // for the claim, or anything typed in a field), it lists its products afresh instead, its status already shown.
  function reloadOrRefresh() {
    const typed = [shardField, emailField, newEmailField].some((field) => field.value !== "");
    if (keptShard === null && !typed) location.reload();
    else loadProducts();
  }

  // The stops that ask for the shard again. The email stops ask for the email, and SHOWS_THE_EMAIL_ROW names them.
  const ASKS_FOR_THE_SHARD = ["wrong_shard", "not_found", "network_error", "server_error"];
  let shownNotices = ""; // the notices on show, so a poll that brings the same ones leaves the list alone

  // Text is written only when it changes, so a poll every second doesn't make a screen reader say it again.
  function setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }

  // A stop moves focus to the field it asks for only while focus rests on the shard form or nowhere, never away from
  // where the buyer has gone.
  function focusIsFree() {
    const at = document.activeElement;
    return !at || at === document.body || at === sendButton || at === shardField || at === emailField;
  }

  function render(status) {
    const state = status.state;
    const running = RUNNING.includes(state);
    if (!KEEPS_THE_SHARD.includes(state)) keptShard = null;
    checkedEmail = state === "email_check" ? sentEmail : null;
    addProduct.dataset.state = state; // for the stylesheet only
    if (!ENDED.includes(state)) delete products.dataset.ended; // a page taken back to ready (Add another product) is live again

    let started = running || state === "done";
    const news = []; // each step whose status changed, for the screen reader's live region
    for (const step of status.steps) {
      const item = byId("step-" + step.id);
      if (!item) continue;
      const said = WORDS["status_" + step.status] || "";
      if (said && step.status !== "pending" && step.status !== item.dataset.status) {
        news.push(step.label + ": " + said + ".");
      }
      item.dataset.status = step.status;
      setText(item.querySelector(".step-label"), step.label);
      setText(item.querySelector(".step-status"), said);
      setText(item.querySelector(".step-note"), step.note || "");
      if (step.status !== "pending") started = true;
    }
    steps.hidden = !started;
    if (news.length) setText(stepNews, news.join(" "));
    if (!expired) setText(message, state === "ready" ? "" : status.message);
    const noticesNow = status.notices.join("\n");
    if (noticesNow !== shownNotices) {
      shownNotices = noticesNow;
      notices.replaceChildren(...status.notices.map(listItem));
    }

    const email = status.email;
    setText(emailMasked, email.present
      ? WORDS.email_on_file.replace("{masked}", email.masked || "")
      : WORDS.no_email_on_file);
    setText(emailNote, email.can_store ? WORDS.email_hint : WORDS.email_not_saved);
    emailRow.hidden = email.present && !SHOWS_THE_EMAIL_ROW.includes(state);

    shardField.disabled = sendButton.disabled = expired || running || ENDED.includes(state);
    if (state !== lastState && !expired && focusIsFree()) {
      if (SHOWS_THE_EMAIL_ROW.includes(state) && !emailRow.hidden) emailField.focus();
      else if (ASKS_FOR_THE_SHARD.includes(state) && !shardField.disabled) shardField.focus();
    }
    if (state === "done") emailField.value = ""; // the claim no longer needs the address, so it leaves the screen
    if (state === "done" && lastState !== "done") loadProducts();
    lastState = state;
    if (ENDED.includes(state)) quietActions();
    setExpiry(status.expires_at);
    if (state === "expired" || (expiresAt !== null && Date.now() >= expiresAt)) expire();
    if (running && !expired) startPolling();
    else stopPolling();
    if (running || expired || ENDED.includes(state)) stopBeating();
    else beatSoon();
    if (status.reload === true && !expired) reloadOrRefresh();
    showVisit(status);
    renderAsks(status.asks);
    renderFolder(status.folder);
    renderAsks(status.answers, answers, answerList, shownAnswers);
    renderLog(status.log);
    renderExtras(status.extras);
  }

  function renderLog(line) {
    if (!ownerLog) return;
    const shown = typeof line === "string" ? line : "";
    if (ownerLog.textContent !== shown) ownerLog.textContent = shown;
    ownerLog.hidden = shown === "";
  }

  // The extras: install a kit and import seeds, each as choose a file, see the count, confirm. The page reads the chosen file as base64 and posts it to
  // /extras/count, which answers with what the terminal's own command would do with it. The count then shows from the status, in the server's words as
  // text, with the file's fingerprint. A confirm posts the count's id and the file's SHA-256 as the server gave it, and acts on exactly that file.
  function extrasSay(text) {
    if (extrasMessage) extrasMessage.textContent = text;
  }

  function renderExtras(found) {
    if (!extrasCard || !extrasCounts) return;
    if (!isObject(found)) {
      extrasCard.hidden = true;
      return;
    }
    extrasCard.hidden = false;
    if (typeof found.limit_mb === "number") extrasLimit = found.limit_mb * 1024 * 1024;
    const kits = Array.isArray(found.seeds) ? found.seeds.filter((one) => isObject(one) && typeof one.product === "string" && typeof one.name === "string") : [];
    if (seedsBlock && seedsProduct) {
      seedsBlock.hidden = kits.length === 0;
      const wanted = kits.map((one) => one.product).join("|");
      if (seedsProduct.dataset.listed !== wanted) {
        seedsProduct.dataset.listed = wanted;
        while (seedsProduct.firstChild) seedsProduct.removeChild(seedsProduct.firstChild);
        for (const one of kits) {
          const option = document.createElement("option");
          option.value = one.product;
          option.textContent = one.name;
          seedsProduct.appendChild(option);
        }
      }
    }
    const counts = Array.isArray(found.pending) ? found.pending.filter((one) => isObject(one) && typeof one.id === "string" &&
      typeof one.kind === "string" && typeof one.sha256 === "string" && Array.isArray(one.lines)) : [];
    const open = new Set(counts.map((one) => one.id));
    for (const [id, item] of shownCounts) {
      if (!open.has(id)) { item.remove(); shownCounts.delete(id); } // a confirmed, cancelled or timed-out count goes; the others stay put
    }
    counts.forEach((count, place) => {
      let item = shownCounts.get(count.id);
      if (!item) {
        item = countItem(count);
        shownCounts.set(count.id, item);
      }
      if (extrasCounts.children[place] !== item) extrasCounts.insertBefore(item, extrasCounts.children[place] || null);
    });
  }

  function countItem(count) {
    const item = document.createElement("li");
    item.className = "ask";
    const text = document.createElement("p");
    text.className = "ask-text";
    text.textContent = count.lines.filter((line) => typeof line === "string").join("\n") + "\n" + WORDS.extras_fingerprint + ": " + count.sha256.slice(0, 12);
    const row = document.createElement("div");
    row.className = "actions";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "button button-primary";
    yes.textContent = count.kind === "seeds" ? WORDS.extras_confirm_seeds : WORDS.extras_confirm_install;
    const no = document.createElement("button");
    no.type = "button";
    no.className = "button";
    no.textContent = WORDS.extras_cancel;
    const decide = async (route, body) => {
      yes.disabled = true; // one answer: the buttons wait while it is sent
      no.disabled = true;
      extrasSay(WORDS.extras_working);
      const reply = await post(route, body, [200, 400, 409, 410]);
      extrasSay(reply && typeof reply.message === "string" ? reply.message : WORDS.extras_failed);
      refresh();
    };
    yes.addEventListener("click", () => decide("/extras/confirm", { id: count.id, sha256: count.sha256 }));
    no.addEventListener("click", () => decide("/extras/cancel", { id: count.id }));
    row.appendChild(yes);
    row.appendChild(no);
    item.appendChild(text);
    item.appendChild(row);
    return item;
  }

  function readAsBase64(file) {
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => {
        const text = typeof reader.result === "string" ? reader.result : "";
        const at = text.indexOf(",");
        resolve(at < 0 ? null : text.slice(at + 1));
      };
      reader.onerror = () => resolve(null);
      reader.readAsDataURL(file);
    });
  }

  async function chooseFile(kind, input) {
    const file = input.files && input.files[0];
    if (!file || extrasBusy) return;
    const tooBig = WORDS.extras_too_big.replace("{mb}", String(Math.floor(extrasLimit / 1048576)));
    if (file.size > extrasLimit) {
      input.value = "";
      extrasSay(tooBig);
      return;
    }
    extrasBusy = true;
    extrasSay(WORDS.extras_reading);
    const data = await readAsBase64(file);
    input.value = ""; // so choosing the same file again counts it again
    if (data === null) {
      extrasBusy = false;
      extrasSay(WORDS.extras_failed);
      return;
    }
    const body = { kind, name: file.name, data };
    if (kind === "seeds") {
      body.product = seedsProduct ? seedsProduct.value : "";
      const number = seedsProperty ? seedsProperty.value.trim() : "";
      if (number !== "") body.property = number;
    }
    const reply = await post("/extras/count", body, [200, 400, 409, 410, 413]);
    extrasBusy = false;
    extrasSay(reply && typeof reply.message === "string" ? reply.message : reply && reply.error === "too_large" ? tooBig : WORDS.extras_failed);
    refresh();
  }

  if (kitFile) kitFile.addEventListener("change", () => chooseFile("plugin", kitFile));
  if (seedsFile) seedsFile.addEventListener("change", () => chooseFile("seeds", seedsFile));

  // The row "Your business folder": each recorded folder with what is wrong with it, if anything, and, while none is recorded, a box to type where it should
  // live. The status carries "folder" for the owner's own page alone. The words come from the server and go in as text; a typed place goes to the same card
  // route as every other answer, and the question that comes back is a card of its own on the next status.
  function renderFolder(found) {
    if (!folderSection || !folderList) return;
    if (!isObject(found) || !Array.isArray(found.businesses)) {
      folderSection.hidden = true;
      return;
    }
    folderSection.hidden = false;
    folderList.replaceChildren(...found.businesses.filter((one) => isObject(one) && typeof one.folder === "string").map((one) => {
      const item = document.createElement("li");
      item.textContent = one.folder + (typeof one.note === "string" && one.note ? " " + one.note : "");
      return item;
    }));
    const where = isObject(found.where) && typeof found.where.id === "string" && typeof found.where.text === "string" ? found.where : null;
    if (!folderWhere) return;
    folderWhere.hidden = where === null;
    folderWhereId = where === null ? null : where.id;
    if (where !== null && folderWhereText) folderWhereText.textContent = where.text;
    if (!folderWired && folderWhereSend && folderWhereInput) {
      folderWired = true;
      folderWhereSend.textContent = WORDS.ask_send;
      folderWhereInput.setAttribute("aria-label", WORDS.ask_type);
      const sendWhere = async () => {
        const typed = String(folderWhereInput.value || "").trim();
        if (!typed || !folderWhereId || folderWhereSend.disabled) return;
        folderWhereSend.disabled = true;
        if (folderSaid) folderSaid.textContent = WORDS.ask_sending;
        const reply = await post("/gate", { gate: "business_folder", answer: "where", name: folderWhereId, folder: typed }, [200, 400]);
        if (folderSaid) folderSaid.textContent = reply && typeof reply.assumption === "string" ? reply.assumption : "";
        folderWhereSend.disabled = false;
        if (reply && reply.verdict === "not_yet") { folderWhereInput.value = ""; refresh(); } // the question is a card now
      };
      folderWhereSend.addEventListener("click", sendWhere);
      folderWhereInput.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229) sendWhere(); });
    }
  }

  // One card for each ask the owner answers on their own screen, in the question's own words as the gateway asked it (folder names
  // already written out, the AI's recommendation under its label). Its buttons post the card's id, never the ask's name, and the next
  // status drops a card once it is answered. The words go in as text, never as markup.
  function renderAsks(found, section = asks, list = askList, shown = shownAsks) {
    if (!section || !list) return;
    const cards = Array.isArray(found) ? found.filter((card) => isObject(card) && typeof card.id === "string" &&
      typeof card.gate === "string" && typeof card.text === "string" && Array.isArray(card.choices)) : [];
    const wanted = new Set(cards.map((card) => card.id));
    const before = new Map();
    for (const [id, item] of shown) before.set(id, cardPlace(item, list)); // where each card sat before this status
    for (const [id, item] of shown) {
      if (!wanted.has(id)) { item.remove(); shown.delete(id); } // an answered or closed card goes; the others stay put
    }
    cards.forEach((card, place) => {
      let item = shown.get(card.id);
      if (!item) {
        item = askCard(card);
        shown.set(card.id, item);
      } else if (item.querySelector(".ask-text").textContent !== card.text) {
        item.querySelector(".ask-text").textContent = card.text; // the same ask, its words brought up to date in place
      }
      if (list.children[place] !== item) list.insertBefore(item, list.children[place] || null);
    });
    section.hidden = cards.length === 0;
    for (const [id, item] of shown) {
      const was = before.get(id);
      const now = cardPlace(item, list);
      // A card that appeared or moved by any means waits before its buttons take a click: put in, slid up into the place of a card
      // that went, or pushed down by words above it. So a fast second click can't land on it.
      if (!was || was.index !== now.index || was.top !== now.top) hold(item);
    }
  }

  // Where a card sits: its place in the list, and its top on the page.
  function cardPlace(item, list = askList) {
    return { index: Array.prototype.indexOf.call(list.children, item), top: item.offsetTop };
  }

  function hold(item) {
    const buttons = item.querySelectorAll("button");
    for (const button of buttons) button.disabled = true;
    clearTimeout(item.holdTimer);
    item.holdTimer = setTimeout(() => {
      if (item.dataset.answered !== "1") for (const button of buttons) button.disabled = false;
    }, ASK_HOLD_MS);
  }

  function askCard(card) {
    const own = card.gate === "listed_ask" || card.gate === "answered" || card.gate === "business_folder"; // these cards show a question's own choices, as its kit wrote them
    const item = document.createElement("li");
    item.className = "ask";
    const text = document.createElement("p");
    text.className = "ask-text";
    text.textContent = card.text;
    const said = document.createElement("p");
    said.className = "ask-said";
    said.setAttribute("role", "status");
    const row = document.createElement("div");
    row.className = "actions";
    const buttons = [];
    if (own && card.words === true) { // a question answered in typed words: a box and a send button; the words go in as text and value, never as markup
      const multi = card.multiline === true; // free text: a box of several lines
      const input = document.createElement(multi ? "textarea" : "input");
      if (multi) input.rows = 5; else input.type = "text";
      input.className = "ask-input";
      input.maxLength = multi ? 600 : 500;
      input.setAttribute("aria-label", WORDS.ask_type);
      const send = document.createElement("button");
      send.type = "button";
      send.className = "button button-primary";
      send.textContent = WORDS.ask_send;
      const give = async () => {
        const typed = String(input.value || "").trim();
        if (!typed || send.disabled) return;
        send.disabled = true;
        input.disabled = true; // one answer: the box waits while it is sent
        said.textContent = WORDS.ask_sending;
        const reply = await post("/gate", { gate: card.gate, answer: typed, name: card.id }, [200, 400]);
        said.textContent = reply && typeof reply.assumption === "string" ? reply.assumption : "";
        const taken = reply && ["pass", "refuse", "already"].includes(reply.verdict);
        if (taken) item.dataset.answered = "1";
        else { send.disabled = false; input.disabled = false; }
      };
      send.addEventListener("click", give);
      if (!multi) input.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229) give(); }); // Enter sends a one-line box, but not while an input method is composing; a several-line box keeps its Enter
      buttons.push(send);
      row.append(input, send);
      item.append(text, row, said);
      return item;
    }
    let place = null; // a folder card that takes a typed place (a business folder that moved): the box sits before the buttons, and its words go with the answer
    if (card.gate === "business_folder" && card.typed === true) {
      place = document.createElement("input");
      place.type = "text";
      place.className = "ask-input";
      place.maxLength = 500;
      place.setAttribute("aria-label", WORDS.ask_type);
      row.append(place);
    }
    for (const choice of card.choices) {
      if (typeof choice !== "string" || !(Object.prototype.hasOwnProperty.call(ASK_WORDS, choice) || (own && choice.trim()))) continue; // a listed question's own choices show as its kit wrote them
      const button = document.createElement("button");
      button.type = "button";
      button.className = buttons.length === 0 ? "button button-primary" : "button";
      button.textContent = card.labels && typeof card.labels[choice] === "string" ? card.labels[choice] : Object.prototype.hasOwnProperty.call(ASK_WORDS, choice) ? ASK_WORDS[choice] : choice;
      button.addEventListener("click", async () => {
        for (const one of buttons) one.disabled = true; // one answer: the buttons wait while it is sent
        said.textContent = WORDS.ask_sending;
        const body = { gate: card.gate, answer: choice, name: card.id };
        if (place && place.value.trim()) body.folder = place.value.trim(); // the typed place, for a moved or a renew; the server checks it with the place rules
        if (typeof card.product === "string") body.product = card.product; // a confirm for all names the product it is for
        const reply = await post("/gate", body, [200, 400]);
        said.textContent = reply && typeof reply.assumption === "string" ? reply.assumption : "";
        const taken = reply && ["pass", "refuse", "already"].includes(reply.verdict);
        if (taken) item.dataset.answered = "1";
        else for (const one of buttons) one.disabled = false;
      });
      buttons.push(button);
    }
    row.append(...buttons);
    item.append(text, row, said);
    return item;
  }

  async function refresh() {
    const status = await ask("/status", [200], isStatus, { headers: tabsHeaders() });
    if (status !== null) render(status);
  }

  // A 500 is the server's own answer when it can't read the products, and leaves the list as it is. The products the
  // buyer owns list first, each group in the order the server gave. Only this rebuilds the list, never a Dock, Undock
  // or switch click, and focus on a product's button moves to that product's new button. The line saying where the
  // switches are shows where the list shows a standing yes it can't change (the command line's page). The line on
  // Claude Desktop's question for each tool shows where the list has a Dock or Undock button, until the page ends.
  async function loadProducts() {
    const answer = await ask("/products", [200, 500], (body, status) => status === 500 || isProducts(body.products));
    const found = answer && answer.products;
    if (!isProducts(found)) return;
    canDock = answer.can_dock === true;
    canSwitch = answer.can_switch === true;
    standing = isObject(answer.standing) ? answer.standing : {};
    showWaiting(answer.waiting);
    showKeyCard(answer);
    showBundle(answer);
    const owned = (product) => product.owned === true;
    const ordered = found.filter(owned).concat(found.filter((product) => !owned(product)));
    const focusedOn = actions.find((row) => row.button === document.activeElement);
    actions = [];
    switches = [];
    // The one list: each product, with what the bundle knows of it folded into its row. A product the bundle names that the
    // list does not is a row of its own, so none is lost.
    const hand = new Map(inHand(answer).map((entry) => [entry.key, entry]));
    const listed = new Set(ordered.map((product) => product.name));
    const apart = [...hand.values()].filter((entry) => !listed.has(entry.key));
    const rows = ordered.map((product) => productItem(product, hand.get(product.name)))
      .concat(apart.map((entry) => productItem({ name: entry.key, display_name: entry.name }, entry)));
    products.replaceChildren(...(rows.length ? rows : [listItem(WORDS.no_products)]));
    standingNote.hidden = canSwitch || switches.length === 0;
    desktopNote.hidden = actions.length === 0 || pageEnded();
    const again = focusedOn && actions.find((row) => row.product.name === focusedOn.product.name);
    if (again) again.button.focus();
  }

  function productItem(product, entry) {
    const item = document.createElement("li");
    item.className = "product";
    if (product.status) item.dataset.status = product.status;
    // Every product is listed and marked as the buyer's or not; one not said either way is left unmarked.
    if (typeof product.owned === "boolean") item.dataset.owned = String(product.owned);
    const notOwned = product.owned === false;
    // The mark's badge sits in the name, first on the screen and in the product's colour; the name's own text has no colour word.
    const plugin = typeof product.name === "string" ? product.name : "";
    const letters = markOf(plugin, entry);
    const parts = [
      ["product-name", product.display_name || product.name],
      ["product-version", product.version],
      // The status in words where WORDS has some for it; any other shows as the gateway gave it. A product whose state line says
      // it is ready after the restart says so here too, so the pill and the line under the name tell one story.
      ["product-status", saysAfterRestart(entry, product) ? WORDS.product_after_restart : WORDS["product_" + product.status] || product.status],
      ["product-owned", notOwned ? WORDS.product_not_owned : ""],
      // Where the product stands in the bundle, for each product the bundle names.
      ["product-state", bundleWords(entry, product)],
    ];
    const shown = {};
    for (const [name, text] of parts) {
      if (!text) continue;
      const part = document.createElement("span");
      part.className = name;
      if (name === "product-name" && typeof product.name === "string") part.dataset.product = product.name; // the stylesheet colours it
      part.textContent = text;
      if (name === "product-name" && letters) part.append(markBadge(plugin, letters));
      if (item.childNodes.length) item.append(" ");
      item.append(part);
      shown[name] = part;
    }
    // A product the buyer owns and installed here can dock and undock, where the page can: never the KeyRing, which
    // comes with the gateway, nor a copy only the gateway carries.
    if (canDock && product.owned === true && product.source === "user" && typeof product.name === "string") {
      addAction(item, product, shown["product-status"]);
    }
    if (isObject(entry) && entry.progress === true && typeof entry.key === "string") addProgress(item, entry);
    const record = standingOf(product);
    if (record !== null) addSwitch(item, product, record);
    return item;
  }

  // The button to a product's progress page, for each product that has one, and the line that says how the click went.
  function addProgress(item, entry) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button button-quiet bundle-progress";
    const label = document.createElement("span");
    label.textContent = D.progress_open;
    const whose = document.createElement("span");
    whose.className = "visually-hidden";
    whose.textContent = " " + String(entry.name || entry.key); // a screen reader hears whose page it opens
    button.append(label, whose);
    const result = document.createElement("span");
    result.className = "bundle-result";
    result.setAttribute?.("role", "status");
    button.addEventListener("click", () => openProgress(entry.key, button, result));
    item.append(" ", button, " ", result);
  }

  // The row's Dock or Undock button and the line under the name that says how the last click went. A screen reader
  // hears the button as its word and the product's name: "Undock Paid Media Manager".
  function addAction(item, product, status) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button button-quiet product-action";
    const label = document.createElement("span");
    label.textContent = WORDS[product.status === "docked" ? "undock" : "dock"];
    const name = document.createElement("span");
    name.className = "visually-hidden";
    name.textContent = " " + (product.display_name || product.name);
    button.append(label, name);
    const result = document.createElement("span");
    result.className = "product-result";
    result.setAttribute("role", "status");
    const row = { product, item, button, label, status, result, busy: false };
    button.addEventListener("click", () => dockOrUndock(row));
    item.append(" ", button, " ", result);
    actions.push(row);
  }

  // The standing yes the products list gave for a product, by its plugin name: one for each product claimed here but
  // the KeyRing, which the server names. Any other product, and a record that doesn't say on or off, has none.
  function standingOf(product) {
    const name = product.name;
    if (typeof name !== "string" || !Object.prototype.hasOwnProperty.call(standing, name)) return null;
    const record = standing[name];
    return isObject(record) && typeof record.on === "boolean" ? record : null;
  }

  // A product's standing yes, under its other lines. On the gateway's page it is a checkbox with its label, which a
  // screen reader hears after the product's name ("Paid Media Manager: Claude may dock this when a task needs it"), the
  // line that says whether it is on, since when and how (the checkbox's description), and a line for how a click went.
  // On the command line's page it is the label's words and that line alone, since only the gateway's page can change
  // it. Once the page has ended, the checkbox is hidden, here and in rows built later; the words and lines stay.
  function addSwitch(item, product, record) {
    const id = "standing-" + switchCount++;
    const block = document.createElement("span");
    block.className = "product-standing";
    const said = document.createElement("span");
    said.className = "standing-said";
    said.id = id + "-said";
    const row = { product, on: record.on, since: record.since, by: record.by, why: record.why, input: null, said, result: null,
                  busy: false, wanted: record.on };
    if (canSwitch) {
      const input = document.createElement("input");
      input.type = "checkbox";
      input.id = id;
      input.className = "standing-switch";
      input.checked = record.on;
      input.hidden = pageEnded();
      input.setAttribute("aria-describedby", said.id);
      const label = document.createElement("label");
      label.setAttribute("for", id);
      const name = document.createElement("span");
      name.className = "visually-hidden";
      name.textContent = (product.display_name || product.name) + ": ";
      label.append(name, WORDS.standing_switch);
      const result = document.createElement("span");
      result.className = "standing-result";
      result.setAttribute("role", "status");
      input.addEventListener("change", () => switchStanding(row));
      Object.assign(row, { input, result });
      block.append(input, " ", label, " ", said, " ", result);
    } else {
      const label = document.createElement("span");
      label.className = "standing-label";
      label.textContent = WORDS.standing_switch;
      block.append(label, " ", said);
    }
    setText(said, standingSaid(row));
    item.append(" ", block);
    switches.push(row);
  }

  // What the line under a switch says: on, since when, in the buyer's own time, and how the yes was given, on this menu
  // or when Claude asked; on alone when the server couldn't say since when; or off.
  function standingSaid(row) {
    if (!row.on) {
      return row.why === "switch" ? WORDS.standing_off_switch
        : row.why === "unchecked" ? WORDS.standing_off_unchecked : WORDS.standing_off;
    }
    const when = Date.parse(row.since);
    const how = row.by === "menu" ? "standing_on_menu" : row.by === "elicitation" ? "standing_on_dialog"
      : row.by === "terminal" ? "standing_on_terminal" : null;
    if (!Number.isFinite(when) || how === null) return WORDS.standing_on;
    const shown = new Date(when).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    return WORDS[how].replace("{since}", shown);
  }

  // A click on a switch asks the server for the state the checkbox now shows, and the row shows what the server says
  // back. While the answer is out, and only then, the checkbox is aria-disabled, its line says so, and a click puts the
  // checkbox back to the state asked for; once the page has ended, a click puts it back as it stands. It is never
  // disabled: a browser drops focus from a focused control that becomes disabled.
  async function switchStanding(row) {
    if (row.busy || pageEnded()) {
      row.input.checked = row.busy ? row.wanted : row.on;
      return;
    }
    row.busy = true;
    row.wanted = row.input.checked;
    row.input.setAttribute("aria-disabled", "true");
    tellSwitch(row, WORDS.standing_saving, false);
    const answer = await post("/standing", { name: row.product.name, on: row.wanted }, [200, 409, 410]);
    row.busy = false;
    row.input.removeAttribute("aria-disabled");
    if (answer !== null && typeof answer.on === "boolean") {
      const why = answer.on === false ? (answer.code === null ? "switch" : row.why) : undefined;
      Object.assign(row, { on: answer.on, since: answer.since, by: answer.by, why });
    }
    if (answer !== null && typeof answer.docked === "boolean") { // Off undocked it, or On docked it: its row says so now
      const action = actions.find((candidate) => candidate.product.name === row.product.name);
      if (action) showDocked(action, answer.docked);
    }
    row.input.checked = row.on;
    setText(row.said, standingSaid(row));
    if (answer === null || answer.error === "ended") {
      tellSwitch(row, "", false); // the page has ended, and its switches are hidden, as the message above says
      if (answer !== null) await refresh();
    } else if (answer.error === "busy") {
      tellSwitch(row, WORDS.product_busy, true);
    } else {
      tellSwitch(row, ...switchOutcome(answer));
    }
  }

  // The yes is typed in a terminal: the one the page asked the computer to open, or, with none, the command to run.
  function confirmWords(answer) {
    if (answer.opened === true) return WORDS.confirm_in_terminal;
    return WORDS.run_in_terminal + " " + (typeof answer.command === "string" ? answer.command : "");
  }

  // What the line under a switch says after a click, and whether that is a failure: nothing once the server has done
  // it, else why not.
  function switchOutcome(answer) {
    if (answer.code === null) return ["", false];
    if (answer.code === "not_signed") return [WORDS.standing_not_signed, true];
    if (answer.code === "held") return [WORDS.standing_held, true];
    if (answer.code === "confirm_in_terminal") return [confirmWords(answer), false];
    if (answer.code === "not_claimed") return [WORDS.product_not_claimed, true];
    if (answer.code === "busy") return [WORDS.product_busy, true];
    if (answer.code === "newer") return [WORDS.standing_newer, true];
    if (answer.code === "no_ledger") return [WORDS.standing_no_ledger, true];
    if (answer.code === "retired") return [WORDS.standing_retired, true];
    if (answer.code === "newer_retired") return [WORDS.standing_newer_retired, true];
    return [WORDS.standing_not_changed, true];
  }

  function tellSwitch(row, text, failed) {
    setText(row.result, text);
    if (failed) row.result.dataset.failed = "true";
    else delete row.result.dataset.failed;
  }

  function pageEnded() {
    return expired || ENDED.includes(lastState);
  }

  // Once the page has ended its server takes no more docks, so the list is marked and the stylesheet hides every Dock
  // and Undock button in it, rows the list is rebuilt with later included. The lines under the names stay. Each
  // standing yes's checkbox is hidden too (addSwitch hides those of rows built later), its words and lines left,
  // and the line on Claude Desktop's question goes with the buttons.
  function quietActions() {
    products.dataset.ended = "true";
    desktopNote.hidden = true;
    for (const row of switches) if (row.input !== null) row.input.hidden = true;
  }

  // A click updates its own row in place: the button's word, the row's status and the line under the name. While it
  // runs, and only then, the button is aria-disabled and further clicks are ignored. A button is never disabled: a
  // browser drops focus from a focused button that becomes disabled.
  async function dockOrUndock(row) {
    if (row.busy || pageEnded()) return;
    const undocking = row.item.dataset.status === "docked";
    row.busy = true;
    row.button.setAttribute("aria-disabled", "true");
    tell(row, WORDS[undocking ? "product_undocking" : "product_docking"], null);
    const answer = await post(undocking ? "/undock" : "/dock", { name: row.product.name }, [200, 409, 410]);
    row.busy = false;
    row.button.removeAttribute("aria-disabled");
    if (answer === null) {
      tell(row, "", null); // the page has ended, and its buttons are hidden, as the message above says
      return;
    }
    if (answer.error === "ended") {
      tell(row, "", null);
      await refresh();
    } else if (answer.error === "busy") {
      tell(row, WORDS.product_busy, "failed");
    } else {
      if (typeof answer.docked === "boolean") showDocked(row, answer.docked);
      tell(row, ...outcome(answer, undocking));
      if (!undocking && WAITING_CODES.includes(answer.code)) waitForTheTerminal(row, Date.now() + WAIT_MS);
    }
  }

  // After the person's y in the terminal the Dock opened, the pending Dock finishes by itself: the page presses Dock
  // again every few seconds, which opens no second terminal, until the dock is done or the yes's ten minutes are up.
  const WAITING_CODES = ["confirm_in_terminal", "waiting_for_terminal"];
  const WAIT_MS = 10 * 60 * 1000;
  const WAIT_STEP_MS = 3000;
  function waitForTheTerminal(row, deadline) {
    setTimeout(async () => {
      if (row.busy || pageEnded()) return;
      if (Date.now() >= deadline) {
        tell(row, WORDS.terminal_wait_over, "failed");
        return;
      }
      const answer = await post("/dock", { name: row.product.name }, [200, 409, 410]);
      if (answer === null || answer.error) return;
      if (typeof answer.docked === "boolean") showDocked(row, answer.docked);
      if (WAITING_CODES.includes(answer.code)) waitForTheTerminal(row, deadline);
      else tell(row, ...outcome(answer, false));
    }, WAIT_STEP_MS);
  }

  function showDocked(row, docked) {
    const was = row.item.dataset.status;
    const status = docked ? "docked" : was === "docked" ? "available" : was;
    if (status) row.item.dataset.status = status;
    if (status && row.status) setText(row.status, WORDS["product_" + status] || status);
    setText(row.label, WORDS[docked ? "undock" : "dock"]);
  }

  // What the line under the name says after a click, and what kind of line that is: a failure, a restart the change
  // needs (said in the restart notice's words, an instruction rather than news), or neither. A product docked already,
  // as by the agent since the list was shown, reads as docked; one the agent was docking or undocking, as busy.
  function outcome(answer, undocking) {
    if (typeof answer.standing_yes === "string") {  // the one-dock yes's spend ended every standing yes
      const [said] = outcome({ ...answer, standing_yes: undefined }, undocking);
      if (answer.standing_yes_stage === "newer") return [`${said} ${WORDS.standing_newer_retired}`, "failed"];
      if (answer.standing_yes_stage === "not_spent") return [`${said} ${WORDS.standing_not_spent}`, "failed"];
      return [`${said} ${WORDS.standing_retired}`, "failed"];
    }
    if (answer.restart_needed === true) return [WORDS.restart, "restart"];
    if (answer.code === null || answer.code === "already_docked") {
      return [WORDS[undocking ? "product_undocked_now" : "product_docked_now"], null];
    }
    if (answer.code === "docked_list_not_written") {
      return [WORDS[undocking ? "product_undocked_for_now" : "product_docked_for_now"], "failed"];
    }
    if (answer.code === "turned_off") return [WORDS.product_turned_off, "failed"];
    if (answer.code === "turned_off_terminal") return [WORDS.product_turned_off_terminal, "failed"];
    if (answer.code === "confirm_in_terminal") return [confirmWords(answer), null];
    if (answer.code === "waiting_for_terminal") return [WORDS.waiting_for_terminal, null];
    if (answer.code === "not_docked") return [WORDS.product_not_docked, null];
    if (answer.code === "not_claimed") return [WORDS.product_not_claimed, "failed"];
    if (answer.code === "busy") return [WORDS.product_busy, "failed"];
    return [WORDS[undocking ? "product_undock_failed" : "product_dock_failed"], "failed"];
  }

  // The line's kind is a mark the stylesheet colours it by: data-failed or data-restart, never both.
  function tell(row, text, kind) {
    setText(row.result, text);
    for (const mark of ["failed", "restart"]) {
      if (mark === kind) row.result.dataset[mark] = "true";
      else delete row.result.dataset[mark];
    }
  }

  // The closing time only ever moves earlier: the earliest expires_at seen stands, whatever a later answer says.
  function setExpiry(iso) {
    const when = Date.parse(iso);
    if (!Number.isFinite(when) || (expiresAt !== null && when >= expiresAt && !reopened)) return;
    reopened = false;
    expiresAt = when;
    const time = new Date(when).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expires.textContent = WORDS.closes_at.replace("{time}", time);
    clearTimeout(expiryTimer);
    expiryTimer = setTimeout(expire, Math.max(0, when - Date.now()));
  }

  // The page's time is up: both forms are cleared and disabled, whether or not the server still answers. A page that
  // ended in done or too many tries keeps that sentence, which already says what to do next.
  function expire() {
    if (expired) return;
    expired = true;
    keptShard = sentEmail = checkedEmail = checkedNewEmail = null;
    stopPolling();
    stopBeating();
    clearTimeout(expiryTimer);
    for (const field of [shardField, emailField, newEmailField, keyName, keyService, keyGrant, keyValue]) {
      field.value = "";
      field.disabled = true;
    }
    for (const button of [sendButton, saveButton, updateButton, keySend, againButton]) button.disabled = true;
    quietActions();
    emailMessage.textContent = "";
    if (lastState !== "done" && lastState !== "too_many_tries") say(WORDS.expired);
  }

  shardForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (expired || sendButton.disabled) return;
    const typed = shardField.value.replace(/\s+/g, "");
    shardField.value = "";
    const shard = typed || keptShard;
    if (!shard || !SHARD.test(shard)) {
      keptShard = null;
      say(WORDS.wrong_shard);
      shardField.focus();
      return;
    }
    const body = { shard };
    const email = emailRow.hidden ? "" : emailField.value;
    sentEmail = null;
    if (email.trim() !== "") {
      body.email = email;
      if (email === checkedEmail) body.confirm_email = true;
      sentEmail = email;
    }
    keptShard = shard;
    sendButton.disabled = true;
    if ((await post("/claim", body, [202, 400, 409, 410])) === null) return;
    startPolling();
    await refresh();
  });

  updateButton.addEventListener("click", () => {
    emailForm.hidden = false;
    updateButton.setAttribute("aria-expanded", "true");
    newEmailField.focus();
  });

  emailForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (expired || saveButton.disabled) return;
    const email = newEmailField.value;
    const body = { email };
    if (email === checkedNewEmail) body.confirm_email = true;
    saveButton.disabled = true;
    const answer = await post("/email", body, [200, 400, 409, 410]);
    if (answer === null) return;
    saveButton.disabled = expired;
    checkedNewEmail = answer.state === "email_check" ? email : null;
    emailMessage.textContent = answer.message || "";
    if (answer.state === "saved") newEmailField.value = "";
    await refresh();
  });

  // --- The colour code, the visit and the key form. Their sentences are the draft ones in WORDS. ---
  const D = WORDS;
  // A product's mark, its letters: from WORDS by plugin name, else the ones the bundle gave for it; none for a name that is no
  // product's. The page says no colour's name beside a mark: the colour is the badge's.
  const markOf = (key, entry) => (typeof key === "string" && D["mark_" + key]) || (isObject(entry) && typeof entry.mark === "string" ? entry.mark : "");
  // What the bundle says of a product, in words. Ready is left out of a docked product's row, since its status already says Ready.
  const bundleWords = (entry, product) => (isObject(entry) && typeof entry.state === "string" && !(entry.state === "ready" && product.status === "docked")
    ? D["bundle_" + entry.state] || entry.state : "");
  // Whether a product's state line says it is ready after the restart. A failure keeps its own pill: it is never hidden behind
  // After restart, whatever the line says.
  const FAILURES = ["failed", "license_failed", "blocked"];
  const saysAfterRestart = (entry, product) => isObject(entry) && entry.state === "waiting_restart" && !FAILURES.includes(product.status);
  // The products the bundle names, each with its key.
  const inHand = (answer) => (Array.isArray(answer.bundle) ? answer.bundle.filter((entry) => isObject(entry) && typeof entry.key === "string") : []);

  // The mark's badge, in the product's colour by data-product. Its letters repeat the name beside it, so a screen reader skips them.
  function markBadge(key, letters) {
    const badge = document.createElement("span");
    badge.className = "product-mark";
    badge.dataset.product = key;
    badge.ariaHidden = "true";
    badge.setAttribute?.("aria-hidden", "true");
    badge.textContent = letters;
    return badge;
  }

  // A product's name with its mark beside it, so the colour is never the only cue. The stylesheet colours it by data-product,
  // the product's plugin name.
  function chip(entry) {
    const span = document.createElement("span");
    span.className = "chip";
    const key = typeof entry.key === "string" ? entry.key : "";
    if (key) span.dataset.product = key;
    span.textContent = String(entry.name);
    // The badge follows the name's text in the markup and leads it on the screen (order: -1), so the chip's own text is the name.
    const letters = markOf(key, entry);
    if (letters) span.append(markBadge(key, letters));
    return span;
  }

  // "Waiting for: <product>", for each installed product no code has been claimed for.
  function showWaiting(waiting) {
    const list = Array.isArray(waiting) ? waiting.filter((entry) => isObject(entry) && typeof entry.name === "string") : [];
    waitingBox.replaceChildren();
    waitingBox.hidden = list.length === 0 || expired;
    if (list.length === 0) return;
    const [before, after] = D.waiting_for.split("{names}");
    waitingBox.append(before);
    list.forEach((entry, index) => {
      if (index) waitingBox.append(", ");
      waitingBox.append(chip(entry));
    });
    waitingBox.append(after || "");
  }

  // The finished claim's product, big and in its colour; a code that was claimed already or was for another product shows
  // its words (the status message, above) with a dashed edge, since a warning is more than a colour. The button takes the
  // page back to ready for the next code. Under it, what this visit has added, and the one restart.
  function showVisit(status) {
    const result = isObject(status.result) ? status.result : null;
    const done = status.state === "done" && !expired;
    resultBox.hidden = !(done && result);
    againButton.hidden = !done;
    if (done && result) {
      resultBox.dataset.kind = result.already ? "already" : result.wrong ? "wrong" : "ok";
      if (typeof result.key === "string") resultBox.dataset.product = result.key;
      else delete resultBox.dataset.product;
      const letters = markOf(result.key);
      resultMark.hidden = letters === "";
      setText(resultMark, letters);
      if (letters) resultMark.dataset.product = result.key;
      setText(resultName, String(result.name || ""));
      setText(resultLine, result.already || result.wrong ? "" : D.activated.replace("{product}", String(result.name || "")));
    }
    const claimed = Array.isArray(status.claimed) ? status.claimed.filter(isObject) : [];
    visitBox.hidden = claimed.length === 0;
    const shown = JSON.stringify(claimed.map((entry) => [entry.name, entry.key]));
    if (shown !== shownVisit) {
      shownVisit = shown;
      visitList.replaceChildren(...claimed.map((entry) => {
        const item = document.createElement("li");
        item.append(chip(entry));
        return item;
      }));
    }
  }

  againButton.addEventListener("click", async () => {
    if (expired || againButton.disabled) return;
    againButton.disabled = true;
    const answer = await post("/again", {}, [200, 409, 410]);
    againButton.disabled = expired;
    if (answer === null) return;
    reopened = answer.state === "ready";
    await refresh();
    await loadProducts();
    if (!shardField.disabled) shardField.focus();
  });

  const joinNames = (names) => (names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names[names.length - 1] : names[0]);

  // The one line about the restart. It names every product the restart brings in, once, never one line for each product.
  // While products still wait for their codes it says to add them first, and for a client that already has the tools it
  // says there is nothing to restart.
  function restartWords(restart, waiting) {
    if (!isObject(restart) || !Array.isArray(restart.products)) return "";
    const names = restart.products.filter((name) => typeof name === "string" && name !== "");
    if (names.length === 0) return "";
    const said = restart.needed === true ? (waiting ? D.restart_when_ready : D.restart_now) : D.restart_not_needed;
    return said.replace("{names}", joinNames(names));
  }

  // The bundle's one line about the restart, above the one list, which says once what the restart brings in.
  function showBundle(answer) {
    const words = restartWords(answer.restart, Array.isArray(answer.waiting) && answer.waiting.length > 0);
    setText(restartLine, words);
    restartLine.hidden = words === "" || expired;
  }

  async function openProgress(key, button, result) {
    if (expired || button.disabled) return;
    button.disabled = true;
    const answer = await post("/progress", { name: key }, [200, 409, 410]);
    button.disabled = expired;
    if (answer === null) return;
    setText(result, answer.opened === true ? D.progress_opened : answer.error ? "" : D.progress_not_opened);
  }

  function setKeyHere(here) {
    for (const field of [keyName, keyService, keyGrant, keyValue, keyReplace]) field.disabled = !here;
    keySend.disabled = !here || expired;
    keyLede.textContent = here ? D.key_lede : D.key_elsewhere_lede;
  }
  function showKeyCard(answer) {
    keyCard.hidden = answer.can_add_key !== true || expired;
    setKeyHere(answer.key_here === true);
    if (keyGrant.value === "" && isObject(answer.key_defaults) && typeof answer.key_defaults.grant === "string") {
      keyGrant.value = answer.key_defaults.grant;
    }
  }

  function tellKey(text, failed) {
    setText(keyMessage, text);
    if (failed) keyMessage.dataset.failed = "true";
    else delete keyMessage.dataset.failed;
  }

  // What the server's answer says, as [the line, whether it is a failure]. The answer holds the key's name and a code, never
  // the key.
  function keyOutcome(answer) {
    const lines = Array.isArray(answer.said) ? answer.said.filter((line) => typeof line === "string").join("\n") : "";
    if (answer.added === true) return [lines || (answer.restart_needed === true ? D.key_added_restart : D.key_added), false];
    if (answer.error === "ended") return ["", false];
    if (answer.error === "busy") return [D.key_busy, true];
    if (answer.error === "bad_request") return [D.key_bad_name, true];
    const replaceable = answer.code === "exists" && answer.can_replace === true;
    keyReplaceField.hidden = !replaceable;
    const said = replaceable ? D.key_exists_replace : { exists: D.key_exists, bad_name: D.key_bad_name, bad_service: D.key_bad_name,
                   bad_grant: D.key_bad_name, bad_value: D.key_bad_value, busy: D.key_busy, no_session: D.key_no_session,
                   was_removed: D.key_was_removed, add_elsewhere: D.key_add_elsewhere }[answer.code];
    const word = said || D.key_not_added;
    return [lines ? lines + "\n" + word : word, true];
  }

  // The key goes from this form to the page's own server in a POST body, and nowhere else: not into the address, the
  // storage, the console or the page. It leaves the field before anything is sent, and lives only in this function until
  // the send is made.
  keyForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (expired || keySend.disabled) return;
    const value = keyValue.value.trim();
    keyValue.value = "";
    const name = keyName.value.trim();
    const service = keyService.value.trim();
    const grant = keyGrant.value.trim();
    const replaceName = keyReplaceField.hidden ? "" : keyReplace.value.trim();
    keyReplace.value = "";
    if (!name || !grant || !value) {
      tellKey(D.key_missing, true);
      return;
    }
    if (new TextEncoder().encode(value).length > MAX_KEY_BYTES) {
      tellKey(D.key_too_long, true);
      return;
    }
    keySend.disabled = true;
    tellKey(D.key_saving, false);
    const body = { name, grant, value };
    if (service) body.service = service;
    if (replaceName) body.replace_name = replaceName;
    const answer = await post("/key", body, [200, 400, 409, 410]);
    keySend.disabled = expired;
    if (answer === null) return;
    tellKey(...keyOutcome(answer));
    if (answer.added === true) {
      keyName.value = "";
      keyService.value = "";
      keyReplaceField.hidden = true;
    }
  });

  for (const [id, key] of [["key-heading", "key_heading"], ["key-lede", "key_lede"], ["key-name-label", "key_name_label"],
    ["key-service-label", "key_service_label"], ["key-grant-label", "key_grant_label"],
    ["key-value-label", "key_value_label"], ["key-replace-label", "key_replace_label"], ["key-send", "key_send"], ["again", "add_another"],
    ["visit-heading", "visit_heading"], ["bundle-heading", "bundle_heading"]]) {
    byId(id).textContent = D[key];
  }
  document.addEventListener?.("visibilitychange", () => {
    if (document.visibilityState === "visible" && !expired) refresh(); // a tab the buyer comes back to says so at once
  });

  if (location.hash === "#email") {
    emailForm.hidden = false;
    updateButton.setAttribute("aria-expanded", "true");
    emailOnFile.scrollIntoView();
    newEmailField.focus();
  }
  refresh();
  loadProducts();
})();
