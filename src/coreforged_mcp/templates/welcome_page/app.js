// The CoreForged page's script. The server sends one line before this file, `const WORDS = {...};`: every sentence the
// page shows, from the gateway's one dictionary of drafts. Nothing here keeps anything in the browser's storage, in a
// cookie or in the address, and the shard never goes into the page: after a send it is held in a variable only while
// the claim may still need it, so the buyer can add or correct the email without pasting the shard again.
(() => {
  "use strict";

  const base = location.pathname.replace(/\/+$/, "");
  const RUNNING = ["sending", "verifying", "downloading", "installing", "decrypting", "docking"];
  const KEEPS_THE_SHARD = RUNNING.concat(["email_needed", "email_check", "email_mismatch"]);
  const SHOWS_THE_EMAIL_ROW = ["email_needed", "wrong_email", "email_check", "email_mismatch"];
  const ENDED = ["done", "expired", "too_many_tries"];
  const SHARD = /^[0-9a-f]{64}$/i;

  const byId = (id) => document.getElementById(id);
  const shardForm = byId("shard-form");
  const shardField = byId("shard");
  const emailRow = byId("email-row");
  const emailField = byId("email");
  const emailNote = byId("email-note");
  const sendButton = byId("send");
  const steps = byId("steps");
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

  function post(route, body) {
    return fetch(base + route, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
    });
  }

  async function getJSON(route) {
    const answer = await fetch(base + route, { credentials: "same-origin", cache: "no-store" });
    if (!answer.ok) throw new Error("answered " + answer.status);
    return answer.json();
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

  function render(status) {
    const state = status.state;
    const running = RUNNING.includes(state);
    if (!KEEPS_THE_SHARD.includes(state)) keptShard = null;
    checkedEmail = state === "email_check" ? sentEmail : null;

    let started = running || state === "done";
    for (const step of status.steps) {
      const item = byId("step-" + step.id);
      if (!item) continue;
      item.dataset.status = step.status;
      item.querySelector(".step-label").textContent = step.label;
      item.querySelector(".step-status").textContent = WORDS["status_" + step.status] || "";
      item.querySelector(".step-note").textContent = step.note || "";
      if (step.status !== "pending") started = true;
    }
    steps.hidden = !started;
    if (!expired) say(state === "ready" ? "" : status.message);
    notices.replaceChildren(...status.notices.map(listItem));

    const email = status.email;
    emailMasked.textContent = email.present
      ? WORDS.email_on_file.replace("{masked}", email.masked || "")
      : WORDS.no_email_on_file;
    emailNote.textContent = email.can_store ? WORDS.email_hint : WORDS.email_not_saved;
    emailRow.hidden = email.present && !SHOWS_THE_EMAIL_ROW.includes(state);

    shardField.disabled = sendButton.disabled = expired || running || ENDED.includes(state);
    if (state === "done" && lastState !== "done") loadProducts();
    lastState = state;
    setExpiry(status.expires_at);
    if (state === "expired" || (expiresAt !== null && Date.now() >= expiresAt)) expire();
    if (running && !expired) startPolling();
    else stopPolling();
  }

  async function refresh() {
    let status;
    try {
      status = await getJSON("/status");
    } catch (error) {
      if (!expired) {
        keptShard = null;
        say(WORDS.page_gone);
      }
      return;
    }
    render(status);
  }

  async function loadProducts() {
    let found;
    try {
      found = (await getJSON("/products")).products;
    } catch (error) {
      return;
    }
    if (!Array.isArray(found)) return;
    products.replaceChildren(...(found.length ? found.map(productItem) : [listItem(WORDS.no_products)]));
  }

  function productItem(product) {
    const item = document.createElement("li");
    const parts = [
      ["product-name", product.display_name || product.name],
      ["product-version", product.version],
      ["product-status", product.status],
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

  function setExpiry(iso) {
    const when = Date.parse(iso);
    if (!Number.isFinite(when) || when === expiresAt) return;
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
    try {
      await post("/claim", body);
    } catch (error) {
      keptShard = null;
      sendButton.disabled = expired;
      say(WORDS.page_gone);
      return;
    }
    startPolling();
    await refresh();
  });

  updateButton.addEventListener("click", () => {
    emailForm.hidden = false;
    newEmailField.focus();
  });

  emailForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (expired || saveButton.disabled) return;
    const email = newEmailField.value;
    const body = { email };
    if (email === checkedNewEmail) body.confirm_email = true;
    saveButton.disabled = true;
    let answer = null;
    try {
      answer = await (await post("/email", body)).json();
    } catch (error) {
      answer = null;
    }
    saveButton.disabled = expired;
    checkedNewEmail = answer && answer.state === "email_check" ? email : null;
    emailMessage.textContent = answer ? answer.message || "" : WORDS.page_gone;
    if (answer && answer.state === "saved") newEmailField.value = "";
    await refresh();
  });

  if (location.hash === "#email") {
    emailForm.hidden = false;
    emailOnFile.scrollIntoView();
    newEmailField.focus();
  }
  refresh();
  loadProducts();
})();
