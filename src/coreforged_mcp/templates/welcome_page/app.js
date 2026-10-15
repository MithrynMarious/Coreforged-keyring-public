// The CoreForged page's script. The server sends one line before this file, `const WORDS = {...};`: every sentence the
// page shows, from the gateway's one dictionary of drafts. Nothing here keeps anything in the browser's storage, in a
// cookie or in the address, and the shard never goes into the page: after a send it is held in a variable only while
// the claim may still need it, so the buyer can add or correct the email without pasting the shard again.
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
  const emailOnFile = byId("email-on-file");
  const emailMasked = byId("email-masked");
  const updateButton = byId("update-email");
  const emailForm = byId("email-form");
  const newEmailField = byId("new-email");
  const saveButton = byId("save-email");
  const emailMessage = byId("email-message");

  let keptShard = null; // the shard last sent, while the claim may still need it
  let sentEmail = null; // the email sent with it
  let checkedEmail = null; // the email an email_check answer questioned; sent again unchanged, it is confirmed
  let checkedNewEmail = null; // the same, for the update form
  let lastState = null;
  let expiresAt = null;
  let expiryTimer = null;
  let pollTimer = null;
  let expired = false;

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
    setExpiry(status.expires_at);
    if (state === "expired" || (expiresAt !== null && Date.now() >= expiresAt)) expire();
    if (running && !expired) startPolling();
    else stopPolling();
  }

  async function refresh() {
    const status = await ask("/status", [200], isStatus);
    if (status !== null) render(status);
  }

  // A 500 is the server's own answer when it can't read the products, and leaves the list as it is.
  async function loadProducts() {
    const answer = await ask("/products", [200, 500], (body, status) => status === 500 || isProducts(body.products));
    const found = answer && answer.products;
    if (!isProducts(found)) return;
    products.replaceChildren(...(found.length ? found.map(productItem) : [listItem(WORDS.no_products)]));
  }

  function productItem(product) {
    const item = document.createElement("li");
    item.className = "product";
    if (product.status) item.dataset.status = product.status;
    // Every product is listed, and one the buyer doesn't own is marked so. Owned, or not said, it shows as before.
    const notOwned = product.owned === false;
    if (notOwned) item.dataset.owned = "false";
    const parts = [
      ["product-name", product.display_name || product.name],
      ["product-version", product.version],
      // The status in words where WORDS has some for it; any other shows as the gateway gave it.
      ["product-status", WORDS["product_" + product.status] || product.status],
      ["product-owned", notOwned ? WORDS.product_not_owned : ""],
    ];
    for (const [name, text] of parts) {
      if (!text) continue;
      const part = document.createElement("span");
      part.className = name;
      part.textContent = text;
      if (item.childNodes.length) item.append(" ");
      item.append(part);
    }
    return item;
  }

  // The closing time only ever moves earlier: the earliest expires_at seen stands, whatever a later answer says.
  function setExpiry(iso) {
    const when = Date.parse(iso);
    if (!Number.isFinite(when) || (expiresAt !== null && when >= expiresAt)) return;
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
    clearTimeout(expiryTimer);
    for (const field of [shardField, emailField, newEmailField]) {
      field.value = "";
      field.disabled = true;
    }
    for (const button of [sendButton, saveButton, updateButton]) button.disabled = true;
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

  if (location.hash === "#email") {
    emailForm.hidden = false;
    updateButton.setAttribute("aria-expanded", "true");
    emailOnFile.scrollIntoView();
    newEmailField.focus();
  }
  refresh();
  loadProducts();
})();
