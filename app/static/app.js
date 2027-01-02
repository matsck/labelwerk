// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 the Stickerbox authors
/* Stickerbox — browser side.
 *
 * Everything on the design canvas is in printer dots (8 per mm, 203 dpi) in
 * reading orientation. The canvas shown on screen IS the print: it is drawn
 * at 1 dot per canvas pixel and thresholded to pure black and white, then
 * sent to the server as PNG. See docs/technical.md ("Browser side").
 */
"use strict";

const DOTS_PER_MM = 8;
const PT_TO_DOTS = 203 / 72;
const SNAP_DOTS = 4; // 0.5 mm
const COUNTER_RE = /\{N(?::(\d{1,2}))?\}/g;
const FONTS = {
  sans: '"SB Sans", "DejaVu Sans", Verdana, sans-serif',
  serif: '"SB Serif", "DejaVu Serif", Georgia, serif',
  mono: '"SB Mono", "DejaVu Sans Mono", Consolas, monospace',
};
const MAX_LABELS = 300;

if (window.qrcode && qrcode.stringToBytesFuncs && qrcode.stringToBytesFuncs["UTF-8"]) {
  qrcode.stringToBytes = qrcode.stringToBytesFuncs["UTF-8"];
}

/* ------------------------------------------------------------------ utils */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const mm = (dots) => Math.round((dots / DOTS_PER_MM) * 10) / 10;
const dots = (millimetres) => Math.round(Number(millimetres) * DOTS_PER_MM);
const uid = () => Math.random().toString(36).slice(2, 10);
const sizeLabel = (key) => key.replace("x", " × ") + " mm";

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

/** A server path relative to the page: Home Assistant serves the app under a
 *  longer address (/api/hassio_ingress/…/), where "/api/…" is its own API. */
const rel = (path) => path.replace(/^\/+/, "");

async function api(path, opts = {}) {
  const init = { ...opts, headers: { "X-Stickerbox": "1", ...(opts.headers || {}) } };
  if (opts.json !== undefined) {
    init.body = JSON.stringify(opts.json);
    init.headers["Content-Type"] = "application/json";
    init.method = opts.method || "POST";
  }
  delete init.json;
  let resp;
  try {
    resp = await fetch(rel(path), init);
  } catch (e) {
    throw new Error("Stickerbox is not reachable. Is its server on and connected?");
  }
  let data = null;
  try { data = await resp.json(); } catch { /* not JSON */ }
  if (resp.status === 401 && data && data.login && !path.startsWith("/api/auth/")) showLogin();
  if (!resp.ok) throw new Error((data && data.error) || `Request failed (${resp.status})`);
  return data;
}

/* ------------------------------------------------------------------ login */

/** Show the login screen (this browser isn't logged in, or was signed out). */
function showLogin(message) {
  const screen = $("#login-screen");
  if (message) $("#login-intro").textContent = message;
  if (!screen.hidden) return;
  screen.hidden = false;
  document.body.classList.add("logged-out");
  setTimeout(() => $("#login-password").focus(), 50);
}

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const err = $("#login-error"), b = $("#login-submit");
  err.hidden = true;
  b.disabled = true;
  try {
    await api("/api/auth/login", { json: { password: $("#login-password").value } });
    location.reload();
  } catch (e) {
    err.textContent = e.message;
    err.hidden = false;
    $("#login-password").select();
  } finally {
    b.disabled = false;
  }
});

/** Make sure this browser has a session: log in automatically when login is
 *  off, else show the login screen. Resolves true when the app may start. */
async function ensureLogin() {
  let st;
  try { st = await api("/api/auth/status"); } catch (e) { return true; /* server down: the app shows that */ }
  state.auth = st;
  if (st.logged_in) return true;
  if (!st.configured) {
    showLogin("Access isn't set up yet. On the server, run install.sh (or stickerbox-admin setup).");
    $("#login-password").disabled = true; $("#login-submit").disabled = true;
    return false;
  }
  if (!st.login) {
    try { state.auth = await api("/api/auth/login", { json: {} }); return true; }
    catch (e) { showLogin(e.message); return false; }
  }
  showLogin(st.ha_app && !st.password_set
    ? "No password yet. Open Stickerbox from Home Assistant's sidebar and set one under Settings → Access." : undefined);
  return false;
}

/* ------------------------------------------------------------------ access (Settings) */

/** A key, shown once, ready to copy (the clipboard API needs HTTPS, so the
 *  text is also selectable). */
function keyBox(token) {
  const input = el("input", { type: "text", readonly: "", value: token, class: "key-box", "aria-label": "New key",
    onfocus: (e) => e.target.select() });
  const copy = el("button", { type: "button", class: "btn small", text: "Copy", onclick: async () => {
    input.select();
    let ok = false;
    try { await navigator.clipboard.writeText(token); ok = true; } catch { try { ok = document.execCommand("copy"); } catch { /* */ } }
    copy.textContent = ok ? "Copied" : "Select and copy it";
  } });
  return el("div", { class: "key-row" }, input, copy);
}

async function changePasswordDialog() {
  const cur = el("input", { type: "password", autocomplete: "current-password", maxlength: "200" });
  const neu = el("input", { type: "password", autocomplete: "new-password", minlength: "8", maxlength: "200" });
  const again = el("input", { type: "password", autocomplete: "new-password", minlength: "8", maxlength: "200" });
  const field = (label, input) => el("label", { class: "field" }, el("span", { text: label }), input);
  const v = await showDialog("Change password", [
    field("Current password", cur), field("New password (at least 8 characters)", neu), field("New password again", again),
    el("p", { class: "muted small", text: "Every other device is signed out and logs in with the new password." }),
  ], [{ label: "Cancel", value: "cancel" }, { label: "Change", value: "ok", primary: true }],
  { onOpen: () => cur.focus() });
  if (v !== "ok") return;
  if (neu.value !== again.value) return alertDialog("Not changed", "The two new passwords don't match.");
  try {
    await api("/api/auth/password", { json: { current: cur.value, new: neu.value } });
    alertDialog("Password changed", "Other devices were signed out.");
    renderAccess();
  } catch (e) { alertDialog("Not changed", e.message); }
}

/** In Home Assistant's app: the password for opening Stickerbox directly. */
async function setPasswordDialog() {
  const neu = el("input", { type: "password", autocomplete: "new-password", minlength: "8", maxlength: "200" });
  const again = el("input", { type: "password", autocomplete: "new-password", minlength: "8", maxlength: "200" });
  const field = (label, input) => el("label", { class: "field" }, el("span", { text: label }), input);
  const v = await showDialog("Set password", [
    field("New password (at least 8 characters)", neu), field("New password again", again),
    el("p", { class: "muted small", text: "Devices logged in with an earlier password are signed out." }),
  ], [{ label: "Cancel", value: "cancel" }, { label: "Set", value: "ok", primary: true }],
  { onOpen: () => neu.focus() });
  if (v !== "ok") return;
  if (neu.value !== again.value) return alertDialog("Not set", "The two passwords don't match.");
  try { await api("/api/auth/password", { json: { new: neu.value } }); } catch (e) { return alertDialog("Not set", e.message); }
  renderAccess();
}

async function renderAccess() {
  const box = $("#access");
  let st, sessions = [], keys = [];
  try {
    st = await api("/api/auth/status");
    if (st.via === "session") [sessions, keys] = await Promise.all([api("/api/auth/sessions"), api("/api/auth/keys")]);
  } catch (e) { box.replaceChildren(el("p", { class: "muted", text: e.message })); return; }
  const parts = [];
  if (st.session && st.session.kind === "ingress") {
    parts.push(el("p", { text: "You opened Stickerbox in Home Assistant, which takes care of the login." }));
    parts.push(el("p", { class: "muted small", text: "To open Stickerbox directly too, set a port in the app's configuration in Home Assistant and a password here." }));
    parts.push(el("p", { class: "btn-row" }, el("button", { type: "button", class: "btn small",
      text: st.password_set ? "Set a new password" : "Set a password", onclick: setPasswordDialog })));
  } else if (st.login) {
    parts.push(el("p", { text: "Login is on: every device needs the password once, then stays logged in." }));
    const row = el("p", { class: "btn-row" });
    if (st.session && st.session.kind === "login") row.append(el("button", { type: "button", class: "btn small", text: "Change password", onclick: changePasswordDialog }));
    row.append(el("button", { type: "button", class: "btn small", text: "Sign out this device", onclick: async () => {
      try { await api("/api/auth/logout", { json: {} }); } catch { /* */ }
      location.reload();
    } }));
    parts.push(row);
  } else {
    parts.push(el("p", { class: "warn-text", text: "Login is off: anyone on your network can use Stickerbox." }));
    parts.push(el("p", { class: "muted small", text: "Turn it on in the server's terminal: stickerbox-admin login on (or install.sh --login on)." }));
  }
  if (st.via === "session") {
    if (sessions.length) parts.push(el("h3", { text: "Devices" }));
    const others = sessions.filter((s) => !s.current);
    parts.push(el("ul", { class: "access-list" }, ...sessions.map((s) => el("li", {},
      el("span", { class: "access-name", text: s.device }),
      el("span", { class: "muted small", text: `${s.current ? "this device · " : ""}${s.kind === "open" ? "without login · " : ""}last used ${fmtTime(s.last_used) || "now"}` }),
      s.current ? "" : el("button", { type: "button", class: "btn small ghost", text: "Sign out", "aria-label": `Sign out ${s.device}`,
        onclick: async () => { try { await api(`/api/auth/sessions/${s.id}`, { method: "DELETE" }); } catch (e) { alertDialog("Couldn't sign out", e.message); } renderAccess(); } })))));
    if (others.length) parts.push(el("p", {}, el("button", { type: "button", class: "btn small", text: "Sign out all other devices",
      onclick: async () => {
        if (!(await confirmDialog("Sign out all other devices?", "They need the password again to use Stickerbox.", "Sign out", true))) return;
        try { await api("/api/auth/sessions/end-others", { json: {} }); } catch (e) { alertDialog("Couldn't sign out", e.message); }
        renderAccess();
      } })));
    parts.push(el("h3", { text: "Keys for programs" }));
    parts.push(el("p", { class: "muted small", text: "Programs such as Home Assistant use a key instead of the password. A key can use Stickerbox but not manage access." }));
    // The passwordless-access key is never sent by anyone; it only allows
    // sessions without a password while login is off - say that instead of
    // "last used".
    parts.push(el("ul", { class: "access-list" }, ...keys.map((k) => k.kind === "app" ? el("li", {},
      el("span", { class: "access-name", text: "Access without password" }),
      el("span", { class: "muted small", text: st.login
        ? "unused while login is on"
        : "in use: login is off, so browsers get in without a password" }),
      el("span", { class: "muted small", text: "managed in the terminal" })) : el("li", {},
      el("span", { class: "access-name", text: k.name }),
      el("span", { class: "muted small", text: `${k.prefix}… · ${k.without_login ? "made without login, revoked when the login goes on · " : ""}${k.last_used ? `last used ${fmtTime(k.last_used)}` : "not used yet"}` }),
      el("button", { type: "button", class: "btn small ghost danger", text: "Revoke", "aria-label": `Revoke key ${k.name}`,
          onclick: async () => {
            if (!(await confirmDialog(`Revoke "${k.name}"?`, "Programs using this key stop working until they get a new one.", "Revoke", true))) return;
            try { await api(`/api/auth/keys/${k.id}`, { method: "DELETE" }); } catch (e) { alertDialog("Couldn't revoke", e.message); }
            renderAccess();
          } })))));
    const name = el("input", { type: "text", maxlength: "60", placeholder: "e.g. Home Assistant", "aria-label": "Name of the new key", required: "" });
    parts.push(el("form", { class: "add-key", onsubmit: async (ev) => {
      ev.preventDefault();
      try {
        const r = await api("/api/auth/keys", { json: { name: name.value } });
        name.value = "";
        renderAccess();
        showDialog(`Key for ${r.entry.name}`, [
          el("p", { text: "Copy it now — it is shown only this once. Stickerbox keeps only a fingerprint of it." }),
          keyBox(r.key),
          el("p", { class: "muted small", text: "Programs send it as: Authorization: Bearer <key>" }),
        ], [{ label: "Done", value: "ok", primary: true }]);
      } catch (e) { alertDialog("No key created", e.message); }
    } }, el("span", { text: "New key" }), name, el("button", { class: "btn", type: "submit", text: "Create" })));
  }
  box.replaceChildren(...parts);
}

const store = {
  get(key, fallback) {
    try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; }
    catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ }
  },
};

/* Per-device preferences (this browser only; see docs: "This device"). */
const DEVICE_DEFAULTS = { theme: "system", render: "sharp", snap: true, printer: null };
const device = {
  prefs: { ...DEVICE_DEFAULTS, ...store.get("sb.device", {}) },
  set(key, value) {
    this.prefs[key] = value;
    store.set("sb.device", this.prefs);
    this.apply();
  },
  reset() {
    try { localStorage.removeItem("sb.device"); } catch { /* ignore */ }
    this.prefs = { ...DEVICE_DEFAULTS };
    this.apply();
  },
  apply() {
    const t = this.prefs.theme;
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
    else delete document.documentElement.dataset.theme;
    const snapBox = document.getElementById("snap");
    if (snapBox) snapBox.checked = !!this.prefs.snap;
    renderDevicePrefs();
  },
};

function renderDevicePrefs() {
  for (const b of document.querySelectorAll("[data-theme-choice]")) b.setAttribute("aria-pressed", String(b.dataset.themeChoice === device.prefs.theme));
  for (const b of document.querySelectorAll("[data-render-choice]")) b.setAttribute("aria-pressed", String(b.dataset.renderChoice === device.prefs.render));
  const snap = document.getElementById("pref-snap");
  if (snap) snap.checked = !!device.prefs.snap;
}

function substitute(text, n) {
  return String(text ?? "").replace(COUNTER_RE, (_, pad) => {
    const s = String(n);
    return pad ? s.padStart(Number(pad), "0") : s;
  });
}
const usesCounter = (els) => els.some((e) =>
  (e.type === "text" && /\{N(:\d{1,2})?\}/.test(e.text)) ||
  (e.type === "qr" && /\{N(:\d{1,2})?\}/.test(e.data)));

/* ------------------------------------------------------------------ state */

const state = {
  status: null,
  sizes: ["40x30"],
  size: "40x30",
  geometry: null,
  elements: [],
  selected: null,
  tplId: null,
  tplName: "",
  dirty: false,
  zoom: 2,
  undo: [],
  redo: [],
};

/* ------------------------------------------------------------------ dialogs */

const dlg = $("#dialog");

/** Show a dialog. buttons: [{label, value, primary, danger}] → resolves value. */
function showDialog(title, body, buttons, { onOpen } = {}) {
  return new Promise((resolve) => {
    $("#dlg-title").textContent = title;
    const bodyEl = $("#dlg-body");
    bodyEl.replaceChildren(...(Array.isArray(body) ? body : [body]).map((b) =>
      typeof b === "string" ? el("p", { text: b }) : b));
    const actions = $("#dlg-actions");
    actions.replaceChildren(...buttons.map((b) => el("button", {
      class: `btn ${b.primary ? "primary" : ""} ${b.danger ? "danger" : ""}`,
      value: b.value, type: "submit", text: b.label,
    })));
    const done = () => { dlg.removeEventListener("close", done); resolve(dlg.returnValue || null); };
    dlg.addEventListener("close", done);
    dlg.returnValue = "";
    dlg.showModal();
    if (onOpen) onOpen(bodyEl);
  });
}

const confirmDialog = (title, text, okLabel = "OK", danger = false) =>
  showDialog(title, text, [
    { label: "Cancel", value: "cancel" },
    { label: okLabel, value: "ok", primary: !danger, danger },
  ]).then((v) => v === "ok");

const alertDialog = (title, text) => showDialog(title, text, [{ label: "OK", value: "ok", primary: true }]);

/* ------------------------------------------------------------------ toast + jobs */

const toast = {
  timer: null,
  poll: null,
  show(text, { icon = "", action = null, sticky = false } = {}) {
    clearTimeout(this.timer);
    $("#toast-text").textContent = text;
    const iconEl = $("#toast-icon");
    iconEl.replaceChildren();
    if (icon === "spin") iconEl.append(el("span", { class: "spin" }));
    else iconEl.textContent = icon;
    const btn = $("#toast-action");
    btn.hidden = !action;
    if (action) { btn.textContent = action.label; btn.onclick = action.run; }
    $("#toast").hidden = false;
    if (!sticky) this.timer = setTimeout(() => this.hide(), 6000);
  },
  hide() { $("#toast").hidden = true; clearInterval(this.poll); },
};
$("#toast-close").addEventListener("click", () => toast.hide());

/** Follow a queued print to the end in the toast. `item` is the queue entry
 *  the server answered with; the queue tab shows the same entries. */
function trackQueue(item, count) {
  clearInterval(toast.poll);
  const id = item.id;
  const what = count === 1 ? "1 label" : `${count} labels`;
  const cancel = { label: "Cancel", run: async () => {
    clearInterval(toast.poll);
    try { await api(`/api/queue/${id}/cancel`, { method: "POST" }); toast.show("Print cancelled.", { icon: "✕" }); }
    catch (e) { toast.show(e.message, { icon: "!" }); }
    refreshQueue();
  } };
  const view = { label: "Queue", run: () => { toast.hide(); switchTab("queue"); } };
  const started = Date.now();
  let misses = 0;
  const show = (q) => {
    const part = q.parts > 1 ? ` (part ${q.part} of ${q.parts})` : "";
    if (q.state === "done") {
      clearInterval(toast.poll);
      toast.show(`Printed ${what}.`, { icon: "✓" });
    } else if (q.state === "canceled") {
      clearInterval(toast.poll);
      toast.show("Print cancelled.", { icon: "✕" });
    } else if (q.state === "failed" || q.state === "interrupted") {
      clearInterval(toast.poll);
      toast.show(`Printing failed${q.message ? ": " + q.message : "."}`, { icon: "!", action: view, sticky: true });
    } else if (q.state === "waiting") {
      const why = q.message || "Printer not ready";
      const fix = why.startsWith("Printer paused") ? "printing continues by itself"
        : ({ "Out of labels": "load a new roll", "Load a label roll": "load a roll", "Lid open": "close the lid",
             "Labels jammed": "clear the labels" }[why] || "turn it on / bring it closer") + " and printing continues where it stopped";
      toast.show(`Waiting: ${why} — ${fix}.`, { icon: "⏸", action: cancel, sticky: true });
    } else if (q.state === "printing") {
      toast.show(`Printing ${what}${part}…`, { icon: "spin", action: cancel, sticky: true });
    } else { // queued
      const why = q.message ? ` — ${q.message}` : "";
      const text = (state.status && state.status.queue && state.status.queue.paused)
        ? `Queued ${what} — the queue is paused.`
        : q.ahead ? `Queued ${what} — ${q.ahead} ${q.ahead === 1 ? "print" : "prints"} ahead${why}.` : `Sending ${what}…${why}`;
      toast.show(text, { icon: "⏳", action: view, sticky: true });
    }
  };
  show(item);
  const tick = async () => {
    let q;
    try { q = await api(`/api/queue/${id}`); misses = 0; } catch {
      if (++misses >= 8) {
        clearInterval(toast.poll);
        toast.show("Lost track of this print — see the Queue tab.", { icon: "?", action: view, sticky: true });
      }
      return;
    }
    show(q);
    if (Date.now() - started > 30 * 60 * 1000) clearInterval(toast.poll);
  };
  toast.poll = setInterval(tick, 1500);
  refreshQueue();
}

/* ------------------------------------------------------------------ queue tab */

const queueView = { data: null, timer: null, busy: false };

function fmtTime(t) {
  if (!t) return "";
  const d = new Date(t * 1000), now = new Date();
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === now.toDateString() ? hm : `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hm}`;
}

function updateQueueBadge(counts) {
  const b = $("#queue-badge");
  if (!counts) return;
  b.hidden = !counts.pending && !counts.paused;
  b.textContent = String(counts.pending);
  b.classList.toggle("paused", !!counts.paused);
  b.title = counts.paused ? "Queue paused" : `${counts.pending} waiting or printing`;
}

async function queueAction(path, opts = {}) {
  if (queueView.busy) return;
  queueView.busy = true;
  try { await api(path, { method: "POST", ...opts }); }
  catch (e) { toast.show(e.message, { icon: "!" }); }
  finally { queueView.busy = false; refreshQueue(); }
}

const STATE_TEXT = { queued: "Queued", printing: "Printing", waiting: "Waiting", done: "Printed",
  failed: "Failed", canceled: "Cancelled", interrupted: "Interrupted" };

/** The pictures of a print's labels (the dots that print), for the queue. */
function previewImg(q, n = 1) {
  return el("img", { src: `api/queue/${encodeURIComponent(q.id)}/preview/${n}`, alt: n === 1 && q.previews === 1
    ? `Label: ${q.name}` : `Label ${n} of ${q.name}`, loading: "lazy", decoding: "async" });
}

function previewGallery(q) {
  const kinds = q.previews;
  const note = q.labels > kinds
    ? (kinds === 1 ? `${q.labels} copies of this label.` : `${q.labels} labels; these are the ${kinds >= 12 ? "first 12 " : ""}different ones.`)
    : "";
  return [el("div", { class: `q-gallery ${kinds === 1 ? "single" : ""}` },
    ...Array.from({ length: kinds }, (_, i) => el("figure", {}, previewImg(q, i + 1),
      kinds > 1 ? el("figcaption", { text: String(i + 1) }) : ""))),
  ...(note ? [el("p", { class: "muted small", text: note })] : [])];
}

function showPreviews(q) {
  return showDialog(q.name, previewGallery(q), [{ label: "Close", value: "ok", primary: true }]);
}

function queueCard(q, finished, first = false, last = false) {
  const meta = [sizeLabel(q.size), q.labels === 1 ? "1 label" : `${q.labels} labels`,
    finished && q.finished ? `${STATE_TEXT[q.state].toLowerCase()} ${fmtTime(q.finished)}` : `added ${fmtTime(q.created)}`];
  if (q.labels_done && q.labels_done < q.labels && !finished) meta.push(`${q.labels_done} printed`);
  else if (q.parts > 1 && !finished && !(queueView.data && queueView.data.shared)) meta.push(q.state === "printing" || q.state === "waiting" ? `part ${q.part} of ${q.parts}` : `${q.parts} parts`);
  if (q.on && q.on.length && multiPrinter()) meta.push(`on ${q.on.join(" + ")}`);
  else if (!finished && multiPrinter() && (q.pinned || !sharedQueue())) {
    const p = printerByName(q.printer) || (q.printer ? null : printerList()[0]);
    meta.push(`for ${p ? p.label : q.printer}`);
  }
  let msg = q.message;
  if (q.state === "queued" && !msg) msg = q.ahead ? `${q.ahead} ${q.ahead === 1 ? "print" : "prints"} ahead` : "Next";
  if (q.together && (q.state === "printing" || q.state === "waiting"))
    msg = `${msg ? msg + " · " : ""}one run with ${q.together} other ${q.together === 1 ? "print" : "prints"}`;
  const btn = (label, run, cls = "", aria) => el("button", { class: `btn small ${cls}`, type: "button", text: label,
    "aria-label": aria, title: aria, onclick: run });
  const actions = [];
  if (q.can_move) {
    const move = (where) => () => queueAction(`/api/queue/${q.id}/move`, { json: { where } });
    if (!first) actions.push(btn("↑", move("up"), "", "Move up"));
    if (!last) actions.push(btn("↓", move("down"), "", "Move down"));
    if (!first) actions.push(btn("Print next", move("top")));
  }
  if (q.can_cancel) actions.push(btn("Cancel", async () => {
    // Always ask, showing what would be cancelled.
    const why = q.together && (q.state === "printing" || q.state === "waiting")
      ? `It prints in one run with ${q.together} other ${q.together === 1 ? "print" : "prints"}. The run stops briefly `
        + "(like when the lid is opened) and continues with the others, without this one."
      : q.state === "printing" ? "It is printing right now; labels already out stay printed." : "";
    const body = [el("p", { text: `“${q.name}” — ${q.labels === 1 ? "1 label" : `${q.labels} labels`}, ${sizeLabel(q.size)}.` })];
    if (q.previews) body.push(...previewGallery(q));
    if (why) body.push(el("p", { text: why }));
    const ok = await showDialog("Cancel this print?", body, [
      { label: "Keep it", value: "cancel" }, { label: "Cancel print", value: "ok", danger: true }]);
    if (ok === "ok") queueAction(`/api/queue/${q.id}/cancel`);
  }, "danger", `Cancel “${q.name}”`));
  if (q.can_retry) actions.push(btn("Retry", () => queueAction(`/api/queue/${q.id}/retry`), "primary"));
  if (q.can_reprint) actions.push(btn("Print again", () => queueAction(`/api/queue/${q.id}/reprint`)));
  if (q.can_remove) actions.push(btn("Remove", () => queueAction(`/api/queue/${q.id}`, { method: "DELETE" })));
  const thumb = q.previews
    ? el("button", { class: "q-thumb", type: "button", title: "Show the label", "aria-label": `Show the label${q.previews > 1 ? "s" : ""} of “${q.name}”`,
        onclick: () => showPreviews(q) }, previewImg(q),
        q.previews > 1 ? el("span", { class: "q-thumb-more", text: `+${q.previews - 1}` }) : "")
    : el("div", { class: "q-thumb none", "aria-hidden": "true", text: "?" });
  const card = el("div", { class: `card q-item ${finished ? "finished" : ""}` },
    thumb,
    el("div", { class: "q-main" },
      el("div", { class: "q-name", text: q.name }),
      el("div", { class: "q-meta", text: meta.join(" · ") }),
      el("div", { class: "q-msg" }, el("span", { class: `q-state ${q.state}`, text: STATE_TEXT[q.state] || q.state }),
        el("span", { text: msg || "" }))),
    el("div", { class: "q-actions" }, ...actions));
  if (q.aria_label) card.setAttribute("aria-label", q.aria_label);
  return card;
}

function otherCard(j) {
  const st = { pending: "Queued", held: "Waiting", stopped: "Waiting", processing: "Printing" }[j.state] || j.state;
  return el("div", { class: "card q-item" },
    el("div", { class: "q-main" },
      el("div", { class: "q-name", text: `Print from ${j.owner || "another computer"}` }),
      el("div", { class: "q-meta", text: `job ${j.id}${j.created ? ` · added ${fmtTime(j.created)}` : ""}${multiPrinter() && j.printer_label ? ` · ${j.printer_label}` : ""}` }),
      el("div", { class: "q-msg" }, el("span", { class: `q-state ${j.state === "processing" ? "printing" : "waiting"}`, text: st }),
        el("span", { text: j.message || "" }))),
    el("div", { class: "q-actions" }, el("button", { class: "btn small danger", type: "button", text: "Cancel",
      onclick: () => queueAction(`/api/jobs/${j.id}/cancel`) })));
}

function renderQueue() {
  const d = queueView.data;
  if (!d) return;
  updateQueueBadge({ pending: d.pending.length, paused: d.paused });
  $("#q-pause").textContent = d.paused ? "Resume queue" : "Pause queue";
  $("#q-pause").classList.toggle("primary", d.paused);
  const notice = $("#q-notice");
  const s = state.status || {};
  let note = "";
  if (d.paused) note = "The queue is paused: the print in progress finishes, new ones wait here until you resume.";
  else if (d.server) note = `The printer server isn't answering (${d.server}). Prints wait here and go out once it's back.`;
  else if (d.pending.length && s.server && !s.online) note = "The printer is off or out of range. Prints wait and start by themselves once it's on.";
  notice.hidden = !note;
  notice.textContent = note;
  notice.classList.toggle("warn", !!note);
  const labels = d.pending.reduce((a, q) => a + q.labels, 0);
  $("#q-summary").textContent = d.pending.length
    ? `${d.pending.length} ${d.pending.length === 1 ? "print" : "prints"} waiting or printing · ${labels} ${labels === 1 ? "label" : "labels"}`
    : "Prints wait here while the printer is off or busy, and go out one after the other.";
  const movable = d.pending.filter((q) => q.can_move);
  $("#q-pending").replaceChildren(...(d.pending.length
    ? d.pending.map((q) => queueCard(q, false, q === movable[0], q === movable[movable.length - 1]))
    : [el("div", { class: "card q-empty", text: "Nothing waiting. New prints appear here until they're done." })]));
  $("#q-others-wrap").hidden = !d.others.length;
  $("#q-others").replaceChildren(...d.others.map(otherCard));
  $("#q-finished-wrap").hidden = !d.finished.length;
  $("#q-finished").replaceChildren(...d.finished.map((q) => queueCard(q, true)));
}

async function refreshQueue() {
  try { queueView.data = await api("/api/queue"); } catch { return; }
  renderQueue();
}

function queuePolling(on) {
  clearInterval(queueView.timer);
  if (on) { refreshQueue(); queueView.timer = setInterval(() => { if (!document.hidden) refreshQueue(); }, 2000); }
}

$("#q-pause").addEventListener("click", () =>
  queueAction("/api/queue-paused", { method: "PUT", json: { paused: !(queueView.data && queueView.data.paused) } }));
$("#q-clear").addEventListener("click", () => queueAction("/api/queue-clear"));

/* ------------------------------------------------------------------ printers */

/** The printers (from the status), several only when supvan-cups found several. */
function printerList() { return (state.status && state.status.printers) || []; }
function multiPrinter() { return printerList().length > 1; }
function sharedQueue() { return !!(state.status && state.status.shared); }
/** The printer this device prints to: its saved choice, else the first. */
function targetName() {
  const list = printerList();
  const want = device.prefs.printer;
  return list.some((p) => p.name === want) ? want : (list[0] && list[0].name) || null;
}
function printerByName(name) { return printerList().find((p) => p.name === name) || null; }
/** What a print request adds: the printer, when there's a choice to make.
 *  Test prints (`pinned`) name it even in the shared queue: they test that printer. */
function printerField(pinned = false, name = null) {
  if (!multiPrinter() || (sharedQueue() && !pinned)) return {};
  return { printer: name || targetName() };
}

function renderPrinterSelect() {
  const wrap = $("#printer-pick");
  const show = multiPrinter() && !sharedQueue();
  wrap.hidden = !show;
  $(".topbar").classList.toggle("with-printer", show);
  if (!show) return;
  const sel = $("#printer-select");
  const list = printerList();
  const key = list.map((p) => `${p.name}:${p.label}:${p.online}`).join("|");
  if (sel.dataset.key !== key) {
    sel.replaceChildren(...list.map((p) => el("option", { value: p.name, text: p.label + (p.online ? "" : " (off)") })));
    sel.dataset.key = key;
  }
  sel.value = targetName();
}

$("#printer-select").addEventListener("change", (e) => {
  device.set("printer", e.target.value);
  refreshStatus();
});

/** Ask before printing on a roll that doesn't match, or that has fewer
 *  labels left than this print (plus the prints already waiting) needs.
 *  With several printers: the chosen printer's roll — or, in the shared
 *  queue, the printers whose roll matches. */
async function confirmRoll(size, count = 1, forPrinter = null) {
  const s = state.status || {};
  const what = count === 1 ? "1 label" : `${count} labels`;
  const ahead = (s.queue && s.queue.labels) || 0;
  const runsOut = " When the roll runs out, printing waits until you load a new one and then continues where it stopped.";
  if (multiPrinter() && sharedQueue() && !forPrinter) {
    const list = printerList();
    const matching = list.filter((p) => p.size === size);
    if (!matching.length) {
      const unknown = list.filter((p) => !p.size).map((p) => `“${p.label}”`);
      return confirmDialog("No printer has this roll",
        `No printer has a ${sizeLabel(size)} roll${unknown.length ? ` that it reports or that was confirmed — if ${unknown.join(" or ")} has one, confirm its roll size in Settings → Printers` : ""}. `
        + "The print waits in the queue until a printer with that roll is there.", "Queue it");
    }
    const lefts = matching.map((p) => p.details && p.details.remaining);
    if (lefts.some((v) => v == null)) return true;
    const left = lefts.reduce((a, b) => a + b, 0);
    if (count + ahead <= left) return true;
    return confirmDialog("Not enough labels on the rolls",
      `Only ${left} labels are left on the ${sizeLabel(size)} rolls${ahead ? `, and ${ahead} are already waiting in the queue` : ""}; this print needs ${what}${ahead ? " more" : ""}.${runsOut}`,
      "Print anyway");
  }
  const p = multiPrinter() ? printerByName(forPrinter || targetName()) : null;
  const loaded = p ? p.size : s.loaded;
  const details = p ? p.details : s.details;
  const who = p ? `“${p.label}”` : "The printer";
  if (p && !p.size && !(await confirmDialog("Roll size unknown",
    `The roll in “${p.label}” doesn't report its size. Is it a ${sizeLabel(size)} roll? `
    + "Confirm its roll size in Settings → Printers and this question won't come up.", "Print anyway"))) return false;
  if (loaded && loaded !== size && !(await confirmDialog("Different roll loaded",
    `${who} has a ${sizeLabel(loaded)} roll loaded, but this is a ${sizeLabel(size)} label. Print anyway?`,
    "Print anyway"))) return false;
  const left = details && details.remaining;
  if (left == null || (loaded && loaded !== size)) return true;
  if (count + ahead <= left) return true;
  const text = ahead
    ? `Only ${left} labels are left on the roll, and ${ahead} are already waiting in the queue; this print needs ${what} more.`
    : `Only ${left} ${left === 1 ? "label is" : "labels are"} left on the roll; this print needs ${what}.`;
  return confirmDialog("Not enough labels on the roll", text + runsOut, "Print anyway");
}

/** When a printer was last seen, if nobody knows whether it's still on: one
 *  reached through Home Assistant is only linked around prints. Else "". */
function lastSeen(p) {
  const d = p.details;
  return d && d.parked && p.online && p.state !== "processing" ? fmtTime(d.updated) || "earlier" : "";
}

function batteryText(b) {
  return { low: "Low — charge soon", usb: "On USB power", ok: "OK" }[b] || "unknown";
}

/* ------------------------------------------------------------------ status + sizes */

async function refreshStatus() {
  let s;
  const want = device.prefs.printer;
  try { s = await api("/api/status" + (want ? `?printer=${encodeURIComponent(want)}` : "")); }
  catch (e) { s = { server: false, online: false, error: e.message }; }
  state.status = s;
  updateQueueBadge(s.queue);
  renderPrinterSelect();
  const pill = $("#status");
  pill.classList.remove("ok", "warn", "bad");
  let text;
  const list = s.printers || [];
  const who = list.length > 1 ? (s.label || "Printer") : (s.model || "Printer").replace("Supvan ", "");
  if (s.server && s.shared) {
    const ready = list.filter((p) => p.online && !p.wait).length;
    pill.classList.add(ready ? "ok" : "warn");
    text = `Shared queue · ${ready} of ${list.length} printers ready`;
  } else if (s.online && s.attention && s.attention.length) {
    pill.classList.add("warn");
    text = `${s.attention[0]} — jobs wait`;
  } else if (s.online) {
    const d = s.details || {};
    const low = d.battery === "low";
    const seen = lastSeen(s);
    if (low || !seen) pill.classList.add(low ? "warn" : "ok");   // neutral when not known to be on
    text = `${who} · ${s.loaded ? sizeLabel(s.loaded) + " loaded" : "ready"}`;
    if (d.remaining != null) text += ` · ${d.remaining} left`;
    if (low) text += " · battery low";
    if (seen) text += ` · last seen ${seen}`;
  } else if (s.server) {
    pill.classList.add("warn");
    text = `${list.length > 1 ? who : "Printer"} off or out of range — jobs wait`;
  } else {
    pill.classList.add("bad");
    text = "Printer server not reachable";
  }
  pill.querySelector(".status-text").textContent = text;
  pill.title = s.error || (s.reasons && s.reasons.join(", ")) || text;
  if (s.sizes && s.sizes.join() !== state.sizes.join()) {
    state.sizes = s.sizes;
    fillSizeSelect();
  }
  renderPrinterInfo();
}

function fillSizeSelect() {
  const sel = $("#size-select");
  const loaded = state.status && state.status.loaded;
  const sizes = state.sizes.includes(state.size) ? state.sizes : [...state.sizes, state.size];
  sel.replaceChildren(...sizes.map((k) =>
    el("option", { value: k, text: sizeLabel(k) + (k === loaded ? " · loaded" : "") })));
  sel.value = state.size;
}

async function setSize(key, { keepDirty = false } = {}) {
  state.size = key;
  fillSizeSelect();
  try {
    state.geometry = await api(`/api/geometry/${key}`);
  } catch (e) {
    const [w, h] = key.split("x").map(Number);
    state.geometry = { width: w * DOTS_PER_MM, height: h * DOTS_PER_MM, margin: 0, margin_sides: "lr" };
  }
  if (!keepDirty) markDirty();
  layoutStage();
  render();
  if (batch.files.length) refreshBatchForSize();
  saveLocal();
}

$("#size-select").addEventListener("change", (e) => setSize(e.target.value));
$("#status").addEventListener("click", () => switchTab("settings"));

/* ------------------------------------------------------------------ tabs */

function switchTab(name) {
  for (const t of $$(".tab")) t.setAttribute("aria-selected", String(t.dataset.tab === name));
  for (const p of $$(".panel")) p.hidden = p.id !== `tab-${name}`;
  if (name === "design") requestAnimationFrame(() => { layoutStage(); render(); });
  if (name === "settings") renderSettings();
  queuePolling(name === "queue");
  store.set("sb.tab", name);
}
for (const t of $$(".tab")) t.addEventListener("click", () => switchTab(t.dataset.tab));

/* ------------------------------------------------------------------ rendering */

const canvas = $("#canvas");
const ctx = canvas.getContext("2d", { willReadFrequently: true });
const imageCache = new Map(); // src -> HTMLImageElement
const bitmapCache = new Map(); // key -> canvas (processed bilevel image)

function loadImage(src) {
  if (imageCache.has(src)) return imageCache.get(src);
  const img = new Image();
  img.onload = () => render();
  img.src = src;
  imageCache.set(src, img);
  return img;
}

function fontString(e, px) {
  return `${e.italic ? "italic " : ""}${e.bold ? 700 : 400} ${px}px ${FONTS[e.font] || FONTS.sans}`;
}

function wrapLines(c, text, maxW) {
  const out = [];
  for (const para of text.split("\n")) {
    const words = para.split(/(\s+)/);
    let line = "";
    for (const w of words) {
      const test = line + w;
      if (line && c.measureText(test.trimEnd()).width > maxW && w.trim()) {
        out.push(line.trimEnd());
        line = w.trimStart();
      } else {
        line = test;
      }
    }
    out.push(line.trimEnd());
  }
  return out;
}

/** Lay text out in a box; shrinks the font when e.shrink and it doesn't fit. */
function layoutText(c, e, text, boxW, boxH) {
  let pt = Number(e.size) || 10;
  const minPt = 4;
  for (;;) {
    const px = Math.max(4, pt * PT_TO_DOTS);
    c.font = fontString(e, px);
    const lines = wrapLines(c, text, boxW);
    const m = c.measureText("Hg");
    const asc = m.fontBoundingBoxAscent ?? px * 0.93;
    const desc = m.fontBoundingBoxDescent ?? px * 0.24;
    const lineH = Math.max(px * (e.lineHeight || 1.15), asc + desc);
    const widest = Math.max(0, ...lines.map((l) => c.measureText(l).width));
    const fits = widest <= boxW + 0.5 && lines.length * lineH <= boxH + 0.5;
    if (fits || !e.shrink || pt <= minPt) return { lines, px, asc, desc, lineH, pt, fits };
    pt = Math.max(minPt, pt - 0.5);
  }
}

function drawText(c, e, n) {
  const text = substitute(e.text, n);
  const turned = e.rot === 90 || e.rot === 270;
  const bw = turned ? e.h : e.w;
  const bh = turned ? e.w : e.h;
  c.save();
  c.translate(e.x + e.w / 2, e.y + e.h / 2);
  c.rotate((e.rot || 0) * Math.PI / 180);
  c.translate(-bw / 2, -bh / 2);
  c.beginPath();
  c.rect(0, 0, bw, bh);
  c.clip();
  const L = layoutText(c, e, text, bw, bh);
  c.fillStyle = "#000";
  c.textBaseline = "alphabetic";
  const total = L.lines.length * L.lineH;
  let y0 = 0;
  if (e.valign === "middle") y0 = (bh - total) / 2;
  else if (e.valign === "bottom") y0 = bh - total;
  L.lines.forEach((line, i) => {
    const w = c.measureText(line).width;
    let x = 0;
    if (e.align === "center") x = (bw - w) / 2;
    else if (e.align === "right") x = bw - w;
    const base = y0 + i * L.lineH + (L.lineH - (L.asc + L.desc)) / 2 + L.asc;
    c.fillText(line, x, base);
  });
  c.restore();
  return L;
}

function qrMatrix(data) {
  if (!window.qrcode || !data) return null;
  try {
    const q = qrcode(0, "M");
    q.addData(data, "Byte");
    q.make();
    return q;
  } catch {
    return null;
  }
}

function drawQr(c, e, n) {
  const q = qrMatrix(substitute(e.data, n));
  const side = Math.min(e.w, e.h);
  if (!q) {
    c.save();
    c.strokeStyle = "#000"; c.lineWidth = 2;
    c.strokeRect(e.x + 1, e.y + 1, side - 2, side - 2);
    c.beginPath(); c.moveTo(e.x, e.y); c.lineTo(e.x + side, e.y + side);
    c.moveTo(e.x + side, e.y); c.lineTo(e.x, e.y + side); c.stroke();
    c.restore();
    return { modules: 0, module: 0 };
  }
  const count = q.getModuleCount();
  const mod = Math.floor(side / count);
  if (mod < 1) return { modules: count, module: 0 };
  const size = mod * count;
  const ox = Math.round(e.x + (e.w - size) / 2);
  const oy = Math.round(e.y + (e.h - size) / 2);
  c.fillStyle = "#000";
  for (let r = 0; r < count; r++) {
    for (let col = 0; col < count; col++) {
      if (q.isDark(r, col)) c.fillRect(ox + col * mod, oy + r * mod, mod, mod);
    }
  }
  return { modules: count, module: mod };
}

function ditherInPlace(data, w, h, sharp) {
  const lum = new Float32Array(w * h);
  for (let i = 0; i < w * h; i++) {
    const a = data[i * 4 + 3] / 255;
    const g = 0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2];
    lum[i] = g * a + 255 * (1 - a);
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const old = lum[i];
      const v = old < 128 ? 0 : 255;
      lum[i] = v;
      if (!sharp) {
        const err = old - v;
        if (x + 1 < w) lum[i + 1] += err * 7 / 16;
        if (y + 1 < h) {
          if (x > 0) lum[i + w - 1] += err * 3 / 16;
          lum[i + w] += err * 5 / 16;
          if (x + 1 < w) lum[i + w + 1] += err * 1 / 16;
        }
      }
    }
  }
  for (let i = 0; i < w * h; i++) {
    data[i * 4] = data[i * 4 + 1] = data[i * 4 + 2] = lum[i];
    data[i * 4 + 3] = 255;
  }
}

function processedImage(e) {
  const img = loadImage(e.src);
  if (!img.complete || !img.naturalWidth) return null;
  const key = `${e.id}|${e.w}x${e.h}|${e.rot || 0}|${e.render}|${e.src.length}|${e.src.slice(-32)}`;
  if (bitmapCache.has(key)) return bitmapCache.get(key);
  const turned = e.rot === 90 || e.rot === 270;
  const cw = turned ? e.h : e.w;
  const ch = turned ? e.w : e.h;
  const tmp = document.createElement("canvas");
  tmp.width = Math.max(1, cw); tmp.height = Math.max(1, ch);
  const t = tmp.getContext("2d", { willReadFrequently: true });
  t.fillStyle = "#fff"; t.fillRect(0, 0, cw, ch);
  t.imageSmoothingQuality = "high";
  t.drawImage(img, 0, 0, cw, ch);
  const id = t.getImageData(0, 0, cw, ch);
  ditherInPlace(id.data, cw, ch, e.render === "sharp");
  t.putImageData(id, 0, 0);
  const out = document.createElement("canvas");
  out.width = Math.max(1, e.w); out.height = Math.max(1, e.h);
  const o = out.getContext("2d");
  o.translate(e.w / 2, e.h / 2);
  o.rotate((e.rot || 0) * Math.PI / 180);
  o.drawImage(tmp, -cw / 2, -ch / 2);
  if (bitmapCache.size > 60) bitmapCache.clear();
  bitmapCache.set(key, out);
  return out;
}

function drawRect(c, e) {
  const s = Math.max(1, e.stroke || 3);
  const r = Math.max(0, Math.min(e.radius || 0, Math.min(e.w, e.h) / 2));
  c.save();
  c.fillStyle = c.strokeStyle = "#000";
  c.beginPath();
  if (e.fill) {
    c.roundRect ? c.roundRect(e.x, e.y, e.w, e.h, r) : c.rect(e.x, e.y, e.w, e.h);
    c.fill();
  } else {
    c.lineWidth = s;
    const i = s / 2;
    c.roundRect ? c.roundRect(e.x + i, e.y + i, e.w - s, e.h - s, Math.max(0, r - i)) : c.rect(e.x + i, e.y + i, e.w - s, e.h - s);
    c.stroke();
  }
  c.restore();
}

function threshold(c, w, h) {
  const id = c.getImageData(0, 0, w, h);
  const d = id.data;
  for (let i = 0; i < d.length; i += 4) {
    const v = (0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]) < 128 ? 0 : 255;
    d[i] = d[i + 1] = d[i + 2] = v;
    d[i + 3] = 255;
  }
  c.putImageData(id, 0, 0);
}

/** Draw a design at 1 canvas pixel per dot. Returns per-element info. */
function drawDesign(c, w, h, elements, n) {
  const info = {};
  c.setTransform(1, 0, 0, 1, 0, 0);
  c.fillStyle = "#fff";
  c.fillRect(0, 0, w, h);
  c.imageSmoothingEnabled = false;
  for (const e of elements) {
    if (e.type === "text") info[e.id] = drawText(c, e, n);
    else if (e.type === "qr") info[e.id] = drawQr(c, e, n);
    else if (e.type === "rect") drawRect(c, e);
    else if (e.type === "image") {
      const bmp = processedImage(e);
      if (bmp) c.drawImage(bmp, e.x, e.y);
    }
  }
  threshold(c, w, h);
  return info;
}

let lastInfo = {};
let renderQueued = false;
function render() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    const g = state.geometry;
    if (!g) return;
    if (canvas.width !== g.width || canvas.height !== g.height) {
      canvas.width = g.width; canvas.height = g.height;
    }
    lastInfo = drawDesign(ctx, g.width, g.height, state.elements, previewNumber());
    drawOverlay();
    updatePrintSummary();
    updateWarnings();
  });
}

function previewNumber() { return Number($("#n-from").value) || 0; }

/* ------------------------------------------------------------------ stage layout + overlay */

const stage = $("#stage");
const frame = $("#label-frame");
const overlay = $("#overlay");

function layoutStage() {
  const g = state.geometry;
  if (!g || !stage.clientWidth) return;
  const availW = stage.clientWidth - 40;
  const availH = Math.max(200, Math.min(window.innerHeight * 0.58, 720));
  state.zoom = clamp(Math.min(availW / g.width, availH / g.height), 0.5, 6);
  const cssW = Math.round(g.width * state.zoom);
  const cssH = Math.round(g.height * state.zoom);
  canvas.style.width = cssW + "px";
  canvas.style.height = cssH + "px";
  frame.style.width = cssW + "px";
  frame.style.height = cssH + "px";
  const m = $("#margins");
  m.replaceChildren();
  if (g.margin > 0) {
    const px = g.margin * state.zoom;
    if (g.margin_sides === "lr") {
      m.append(el("div", { class: "m", style: `left:0;top:0;bottom:0;width:${px}px` }),
        el("div", { class: "m", style: `right:0;top:0;bottom:0;width:${px}px` }));
    } else {
      m.append(el("div", { class: "m", style: `left:0;right:0;top:0;height:${px}px` }),
        el("div", { class: "m", style: `left:0;right:0;bottom:0;height:${px}px` }));
    }
  }
  $("#stage-hint").textContent = g.margin > 0
    ? `Black and white preview at the printer's resolution. The red stripes (${mm(g.margin)} mm) can't print — the printhead is 48 mm wide.`
    : "Black and white preview at the printer's resolution — this is exactly what prints.";
  drawOverlay();
}
window.addEventListener("resize", () => { layoutStage(); });

function drawOverlay() {
  overlay.replaceChildren();
  const e = selectedEl();
  if (!e) return;
  const z = state.zoom;
  const box = el("div", { class: "sel", style: `left:${e.x * z}px;top:${e.y * z}px;width:${e.w * z}px;height:${e.h * z}px` },
    el("div", { class: "h", "data-handle": "resize" }));
  overlay.append(box);
}

const selectedEl = () => state.elements.find((e) => e.id === state.selected) || null;

function toDots(ev) {
  const r = canvas.getBoundingClientRect();
  return { x: (ev.clientX - r.left) / state.zoom, y: (ev.clientY - r.top) / state.zoom };
}

function hitTest(p) {
  for (let i = state.elements.length - 1; i >= 0; i--) {
    const e = state.elements[i];
    const pad = 3 / state.zoom + 2;
    if (p.x >= e.x - pad && p.x <= e.x + e.w + pad && p.y >= e.y - pad && p.y <= e.y + e.h + pad) return e;
  }
  return null;
}

let drag = null;
function snap(v) { return $("#snap").checked ? Math.round(v / SNAP_DOTS) * SNAP_DOTS : Math.round(v); }

stage.addEventListener("pointerdown", (ev) => {
  if (!state.geometry) return;
  const p = toDots(ev);
  const handle = ev.target.closest("[data-handle]");
  let e = handle ? selectedEl() : hitTest(p);
  if (!e) {
    if (ev.target.closest("#label-frame") || ev.target === stage) select(null);
    return;
  }
  ev.preventDefault();
  select(e.id);
  drag = { id: e.id, mode: handle ? "resize" : "move", start: p, orig: { ...e }, moved: false };
  stage.setPointerCapture(ev.pointerId);
});

stage.addEventListener("pointermove", (ev) => {
  if (!drag) return;
  const e = state.elements.find((x) => x.id === drag.id);
  if (!e) return;
  const p = toDots(ev);
  const dx = p.x - drag.start.x;
  const dy = p.y - drag.start.y;
  if (Math.abs(dx) + Math.abs(dy) > 1) drag.moved = true;
  const o = drag.orig;
  if (drag.mode === "move") {
    e.x = snap(o.x + dx);
    e.y = snap(o.y + dy);
  } else {
    let w = Math.max(4, snap(o.w + dx));
    let h = Math.max(4, snap(o.h + dy));
    if (e.type === "qr") { w = h = Math.max(w, h); }
    else if (e.type === "image" && e.keepAspect !== false) h = Math.max(4, Math.round(w * (o.h / o.w)));
    e.w = w; e.h = h;
  }
  render();
  syncPropsValues();
});

function endDrag() {
  if (drag && drag.moved) commit();
  drag = null;
}
stage.addEventListener("pointerup", endDrag);
stage.addEventListener("pointercancel", endDrag);
stage.addEventListener("dblclick", (ev) => {
  const e = hitTest(toDots(ev));
  if (e && (e.type === "text" || e.type === "qr")) {
    const ta = $("#props-body textarea");
    if (ta) { ta.focus(); ta.select(); }
  }
});

document.addEventListener("keydown", (ev) => {
  if (ev.target.closest("input, textarea, select, dialog")) return;
  if ($("#tab-design").hidden) return;
  const mod = ev.ctrlKey || ev.metaKey;
  if (mod && ev.key.toLowerCase() === "z" && !ev.shiftKey) { ev.preventDefault(); undo(); return; }
  if (mod && (ev.key.toLowerCase() === "y" || (ev.key.toLowerCase() === "z" && ev.shiftKey))) { ev.preventDefault(); redo(); return; }
  const e = selectedEl();
  if (!e) return;
  if (mod && ev.key.toLowerCase() === "d") { ev.preventDefault(); duplicate(e); return; }
  if (ev.key === "Delete" || ev.key === "Backspace") { ev.preventDefault(); removeEl(e); return; }
  const step = ev.shiftKey ? DOTS_PER_MM : 1;
  const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
  if (moves[ev.key]) {
    ev.preventDefault();
    e.x += moves[ev.key][0]; e.y += moves[ev.key][1];
    render(); syncPropsValues(); commitSoon();
  }
  if (ev.key === "Escape") select(null);
});

/* ------------------------------------------------------------------ history */

const snapshot = () => JSON.stringify(state.elements);
let lastSnap = "[]";
function commit() {
  const s = snapshot();
  if (s === lastSnap) return;
  state.undo.push(lastSnap);
  if (state.undo.length > 80) state.undo.shift();
  state.redo = [];
  lastSnap = s;
  markDirty();
  saveLocal();
  renderLayers();
}
let commitTimer = null;
function commitSoon() { clearTimeout(commitTimer); commitTimer = setTimeout(() => { commitTimer = null; commit(); }, 400); }
// Typing is saved to the history a moment later. Save it now when something
// else happens first (leaving the field, Undo, adding an element), so it stays
// its own step: otherwise undoing the next action would undo the typing too.
function flushCommit() { if (commitTimer) { clearTimeout(commitTimer); commitTimer = null; commit(); } }
function restore(s) {
  state.elements = JSON.parse(s);
  lastSnap = s;
  if (!selectedEl()) state.selected = null;
  markDirty(); saveLocal(); renderProps(); renderLayers(); render();
}
function undo() { flushCommit(); if (!state.undo.length) return; state.redo.push(snapshot()); restore(state.undo.pop()); }
function redo() { if (!state.redo.length) return; state.undo.push(snapshot()); restore(state.redo.pop()); }
$("#undo").addEventListener("click", undo);
$("#props-body").addEventListener("focusout", flushCommit);
$("#redo").addEventListener("click", redo);

function markDirty(v = true) {
  state.dirty = v;
  const n = $("#tpl-name");
  n.textContent = state.tplName || "Unsaved label";
  n.classList.toggle("dirty", v && state.elements.length > 0);
}

function saveLocal() {
  store.set("sb.current", { size: state.size, elements: state.elements, tplId: state.tplId,
    tplName: state.tplName, dirty: state.dirty });
}

/* ------------------------------------------------------------------ elements */

function defaults(type) {
  const g = state.geometry;
  const W = g.width, H = g.height;
  const m = Math.max(g.margin || 0, 2 * DOTS_PER_MM);
  switch (type) {
    case "text":
      return { type, x: m, y: m, w: W - 2 * m, h: Math.round(H * 0.3), text: "Text", font: "sans", size: 14,
        bold: false, italic: false, align: "left", valign: "top", shrink: true, rot: 0 };
    case "qr": {
      const s = Math.round(Math.min(W, H) * 0.55 / 8) * 8;
      return { type, x: W - m - s, y: Math.round((H - s) / 2), w: s, h: s, data: "https://example.com" };
    }
    case "rect":
      return { type, x: m, y: m, w: W - 2 * m, h: H - 2 * m, stroke: 3, fill: false, radius: 0 };
    case "line":
      return { type: "rect", x: m, y: Math.round(H / 2), w: W - 2 * m, h: 3, stroke: 3, fill: true, radius: 0, line: true };
    default:
      return null;
  }
}

function addElement(type) {
  if (!state.geometry) return;
  if (type === "image") { $("#image-input").click(); return; }
  flushCommit();
  const e = { id: uid(), ...defaults(type) };
  state.elements.push(e);
  select(e.id);
  commit();
  render();
  // Put the cursor in its text box, ready to type - unless, by the time this
  // runs (late on a slow device), the user has gone on to type somewhere
  // else: taking the focus then would send their typing into this element.
  if (type === "text" || type === "qr") setTimeout(() => {
    const ta = $("#props-body textarea"), now = document.activeElement;
    if (!ta || (now && now !== document.body && now.matches("input, textarea, select, [contenteditable]"))) return;
    ta.focus(); ta.select();
  }, 30);
}
for (const b of $$("[data-add]")) b.addEventListener("click", () => addElement(b.dataset.add));

$("#image-input").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  try {
    const src = await readImage(file);
    await placeImage(src);
  } catch (e) {
    alertDialog("Image not added", e.message);
  }
});

function readImage(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(new Error("The image could not be read."));
    r.readAsDataURL(file);
  });
}

function decodeImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("That file is not an image this browser can open."));
    img.src = src;
  });
}

/** Downscale to at most `max` px on the long side, as PNG. */
function shrinkSrc(img, max) {
  const s = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
  if (s >= 1 && img.src.startsWith("data:image/png")) return img.src;
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(img.naturalWidth * s));
  c.height = Math.max(1, Math.round(img.naturalHeight * s));
  const x = c.getContext("2d");
  x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height);
  x.imageSmoothingQuality = "high";
  x.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/png");
}

async function placeImage(src) {
  const img = await decodeImage(src);
  const g = state.geometry;
  let w = img.naturalWidth, h = img.naturalHeight;
  const tooBig = w > g.width || h > g.height;
  if (tooBig) {
    const choice = await showDialog("Image is bigger than the label", [
      `The image is ${w} × ${h} pixels; the label is ${g.width} × ${g.height} dots (${sizeLabel(state.size)}). How should it be placed?`,
      el("div", { class: "choices" },
        el("label", { class: "choice" }, el("input", { type: "radio", name: "imgfit", value: "fit", checked: true }),
          el("span", {}, el("strong", { text: "Fit to label (recommended)" }), el("small", { text: "Scaled down to fit, keeping its shape." }))),
        el("label", { class: "choice" }, el("input", { type: "radio", name: "imgfit", value: "actual" }),
          el("span", {}, el("strong", { text: "Keep original size" }), el("small", { text: "1 image pixel = 1 printer dot. Parts outside the label won't print." })))),
    ], [{ label: "Cancel", value: "cancel" }, { label: "Add image", value: "ok", primary: true }]);
    if (choice !== "ok") return;
    const mode = (document.querySelector('input[name="imgfit"]:checked') || {}).value || "fit";
    if (mode === "fit") {
      const s = Math.min(g.width / w, g.height / h);
      w = Math.max(4, Math.round(w * s)); h = Math.max(4, Math.round(h * s));
    }
  }
  const stored = shrinkSrc(img, Math.max(g.width, g.height) * 2);
  const e = { id: uid(), type: "image", x: Math.round((g.width - w) / 2), y: Math.round((g.height - h) / 2),
    w, h, src: stored, render: "dither", rot: 0, keepAspect: true };
  state.elements.push(e);
  select(e.id);
  commit();
  render();
}

function select(id) {
  state.selected = id;
  renderProps();
  renderLayers();
  drawOverlay();
}

function removeEl(e) {
  state.elements = state.elements.filter((x) => x.id !== e.id);
  state.selected = null;
  commit(); renderProps(); render();
}

function duplicate(e) {
  const c = { ...JSON.parse(JSON.stringify(e)), id: uid(), x: e.x + 8, y: e.y + 8 };
  state.elements.push(c);
  select(c.id); commit(); render();
}

function moveLayer(e, dir) {
  const i = state.elements.indexOf(e);
  const j = clamp(i + dir, 0, state.elements.length - 1);
  if (i === j) return;
  state.elements.splice(i, 1);
  state.elements.splice(j, 0, e);
  commit(); render();
}

function layerName(e) {
  if (e.type === "text") return (e.text || "").split("\n")[0] || "Text";
  if (e.type === "qr") return "QR: " + (e.data || "(empty)");
  if (e.type === "image") return "Image";
  return e.line ? "Line" : "Box";
}
const layerIcon = (e) => ({ text: "T", qr: "▦", image: "▣" }[e.type] || (e.line ? "—" : "▭"));

function renderLayers() {
  const ol = $("#layers");
  if (!state.elements.length) { ol.replaceChildren(el("li", { class: "empty", text: "No items yet" })); return; }
  ol.replaceChildren(...[...state.elements].reverse().map((e) => el("li", {
    class: e.id === state.selected ? "active" : "",
    onclick: () => select(e.id),
  }, el("span", { class: "lt", text: layerIcon(e) }), el("span", { class: "ln", text: layerName(e) }),
  el("button", { class: "lb", type: "button", title: "Bring forward", text: "↑", onclick: (ev) => { ev.stopPropagation(); moveLayer(e, 1); } }),
  el("button", { class: "lb", type: "button", title: "Send backward", text: "↓", onclick: (ev) => { ev.stopPropagation(); moveLayer(e, -1); } }))));
}

/* ------------------------------------------------------------------ properties panel */

function field(label, input) { return el("label", { class: "field" }, el("span", { text: label }), input); }

function numInput(key, { unit = "mm", step = 0.5, min = 0, max = 500 } = {}) {
  const e = selectedEl();
  const toUi = (v) => unit === "mm" ? mm(v) : v;
  const fromUi = (v) => unit === "mm" ? dots(v) : Number(v);
  const input = el("input", { type: "number", step, min, max, inputmode: "decimal", "data-key": key, "data-unit": unit, value: toUi(e[key]) });
  input.addEventListener("input", () => {
    if (input.value === "") return;
    const cur = selectedEl(); if (!cur) return;
    const ratio = cur.h / Math.max(1, cur.w);
    cur[key] = fromUi(input.value);
    if (cur.type === "qr" && (key === "w" || key === "h")) cur.w = cur.h = cur[key];
    if (cur.type === "image" && cur.keepAspect !== false) {
      if (key === "w") cur.h = Math.max(4, Math.round(cur.w * ratio));
      if (key === "h") cur.w = Math.max(4, Math.round(cur.h / ratio));
    }
    render(); syncPropsValues(); commitSoon();
  });
  return input;
}

function segInput(key, options) {
  const e = selectedEl();
  const seg = el("div", { class: "seg", role: "radiogroup" });
  for (const [value, label] of options) {
    const btn = el("button", { type: "button", "aria-pressed": String(e[key] === value), text: label });
    seg.append(btn);
    btn.addEventListener("click", () => {
      const cur = selectedEl(); if (!cur) return;
      if (key === "rot" && (cur.type === "text" || cur.type === "image")) {
        const wasTurned = cur.rot === 90 || cur.rot === 270;
        const turned = value === 90 || value === 270;
        if (wasTurned !== turned) { const cx = cur.x + cur.w / 2, cy = cur.y + cur.h / 2; [cur.w, cur.h] = [cur.h, cur.w]; cur.x = Math.round(cx - cur.w / 2); cur.y = Math.round(cy - cur.h / 2); }
      }
      cur[key] = value;
      for (const b of seg.children) b.setAttribute("aria-pressed", String(b === btn));
      render(); commit(); syncPropsValues();
    });
  }
  return seg;
}

function toggle(key, label) {
  const e = selectedEl();
  const input = el("input", { type: "checkbox", checked: !!e[key] });
  input.addEventListener("change", () => { const cur = selectedEl(); cur[key] = input.checked; render(); commit(); });
  return el("label", { class: "check" }, input, label);
}

function renderProps() {
  const e = selectedEl();
  $("#props-empty").hidden = !!e;
  const body = $("#props-body");
  body.hidden = !e;
  if (!e) { body.replaceChildren(); return; }
  const kids = [];
  const titles = { text: "Text", qr: "QR code", image: "Image", rect: e.line ? "Line" : "Box" };
  kids.push(el("div", { class: "props-head" }, el("h2", { text: titles[e.type] }),
    el("button", { class: "btn small danger", type: "button", text: "Delete", onclick: () => removeEl(e) })));

  if (e.type === "text") {
    const ta = el("textarea", { rows: 3, spellcheck: "false" });
    ta.value = e.text;
    ta.addEventListener("input", () => { selectedEl().text = ta.value; render(); renderLayersSoon(); commitSoon(); });
    kids.push(field("Text — use {N} or {N:3} for numbers", ta));
    const font = el("select", {}, ...Object.keys(FONTS).map((f) => el("option", { value: f, text: { sans: "Sans", serif: "Serif", mono: "Mono" }[f] })));
    font.value = e.font;
    font.addEventListener("change", () => { selectedEl().font = font.value; render(); commit(); });
    kids.push(el("div", { class: "row2" }, field("Font", font), field("Size (pt)", numInput("size", { unit: "pt", step: 0.5, min: 4, max: 200 }))));
    kids.push(el("div", { class: "row2" },
      field("Style", el("div", { class: "props-actions" }, toggle("bold", "Bold"), toggle("italic", "Italic"))),
      field("Fit", toggle("shrink", "Shrink to fit"))));
    kids.push(field("Align", segInput("align", [["left", "Left"], ["center", "Center"], ["right", "Right"]])));
    kids.push(field("Vertical", segInput("valign", [["top", "Top"], ["middle", "Middle"], ["bottom", "Bottom"]])));
    kids.push(el("p", { class: "warn-note", id: "text-warn", hidden: true }));
  } else if (e.type === "qr") {
    const ta = el("textarea", { rows: 2, spellcheck: "false" });
    ta.value = e.data;
    ta.addEventListener("input", () => { selectedEl().data = ta.value; render(); renderLayersSoon(); commitSoon(); });
    kids.push(field("Content (link or text) — {N} works here too", ta));
    kids.push(el("p", { class: "warn-note", id: "qr-warn", hidden: true }));
  } else if (e.type === "image") {
    kids.push(field("Black and white", segInput("render", [["dither", "Photo (dots)"], ["sharp", "Sharp (logo)"]])));
    kids.push(toggle("keepAspect", "Keep proportions when resizing"));
    const replace = el("button", { class: "btn small", type: "button", text: "Replace image…", onclick: () => {
      const inp = el("input", { type: "file", accept: "image/*" });
      inp.onchange = async () => {
        const f = inp.files[0]; if (!f) return;
        const src = await readImage(f); const img = await decodeImage(src);
        const cur = selectedEl(); cur.src = shrinkSrc(img, Math.max(state.geometry.width, state.geometry.height) * 2);
        cur.h = Math.max(4, Math.round(cur.w * img.naturalHeight / img.naturalWidth));
        render(); commit();
      };
      inp.click();
    } });
    kids.push(el("div", { class: "props-actions" }, replace));
  } else if (e.type === "rect") {
    if (!e.line) {
      kids.push(el("div", { class: "row2" }, field("Line width (mm)", numInput("stroke", { step: 0.125, min: 0.125, max: 10 })),
        field("Corner radius (mm)", numInput("radius", { step: 0.5, min: 0, max: 50 }))));
      kids.push(toggle("fill", "Filled"));
    }
  }

  if (e.type === "text" || e.type === "image") {
    kids.push(field("Rotate", segInput("rot", [[0, "0°"], [90, "90°"], [180, "180°"], [270, "270°"]])));
  }

  kids.push(el("div", { class: "row4" },
    field("X", numInput("x", { min: -500 })), field("Y", numInput("y", { min: -500 })),
    field(e.type === "qr" ? "Size" : "W", numInput("w", { min: 0.5 })),
    e.type === "qr" ? el("span") : field("H", numInput("h", { min: 0.125, step: e.line ? 0.125 : 0.5 }))));
  kids.push(el("div", { class: "props-actions" },
    el("button", { class: "btn small", type: "button", text: "Center ↔", onclick: () => { const c = selectedEl(); c.x = Math.round((state.geometry.width - c.w) / 2); render(); commit(); syncPropsValues(); } }),
    el("button", { class: "btn small", type: "button", text: "Center ↕", onclick: () => { const c = selectedEl(); c.y = Math.round((state.geometry.height - c.h) / 2); render(); commit(); syncPropsValues(); } }),
    el("button", { class: "btn small", type: "button", text: "Duplicate", onclick: () => duplicate(selectedEl()) })));
  body.replaceChildren(...kids);
  updateWarnings();
}

let layersTimer = null;
function renderLayersSoon() { clearTimeout(layersTimer); layersTimer = setTimeout(renderLayers, 250); }

function syncPropsValues() {
  const e = selectedEl();
  if (!e) return;
  for (const input of $$("#props-body input[data-key]")) {
    if (document.activeElement === input) continue;
    const v = e[input.dataset.key];
    input.value = input.dataset.unit === "mm" ? mm(v) : v;
  }
}

function updateWarnings() {
  const e = selectedEl();
  if (!e) return;
  const info = lastInfo[e.id];
  const qw = $("#qr-warn");
  if (qw && e.type === "qr") {
    qw.hidden = true;
    if (info && info.modules === 0) { qw.textContent = e.data ? "Too much content for a QR code." : "Enter some content."; qw.hidden = false; }
    else if (info && info.module === 0) { qw.textContent = "The QR code is too small for its content — make it bigger."; qw.hidden = false; }
    else if (info && info.module < 2) { qw.textContent = `Each QR dot is only ${info.module} printer dot wide — it may not scan. Make it bigger or shorten the content.`; qw.hidden = false; }
  }
  const tw = $("#text-warn");
  if (tw && e.type === "text" && info) {
    tw.hidden = info.fits;
    if (!info.fits) tw.textContent = "The text doesn't fit the box — make the box bigger, the text smaller, or turn on Shrink to fit.";
    else if (e.shrink && info.pt < e.size) { tw.hidden = false; tw.textContent = `Shrunk to ${info.pt} pt to fit.`; }
  }
}

/* ------------------------------------------------------------------ printing designs */

function readInt(id, lo, hi, fallback) {
  const v = parseInt($(id).value, 10);
  return Number.isFinite(v) ? clamp(v, lo, hi) : fallback;
}

function printPlan() {
  const copies = readInt("#copies", 1, 100, 1);
  const counter = usesCounter(state.elements);
  let from = 0, to = 0;
  if (counter) { from = readInt("#n-from", 0, 999999, 1); to = readInt("#n-to", 0, 999999, from); }
  const numbers = counter ? Math.abs(to - from) + 1 : 1;
  return { copies, counter, from, to, numbers, total: numbers * copies };
}

function updatePrintSummary() {
  const p = printPlan();
  $("#counter-range").hidden = !p.counter;
  const s = p.counter
    ? `${p.numbers} number${p.numbers === 1 ? "" : "s"} × ${p.copies} = ${p.total} label${p.total === 1 ? "" : "s"}`
    : `${p.total} label${p.total === 1 ? "" : "s"}`;
  $("#pb-summary").textContent = p.total > MAX_LABELS ? `${s} — max ${MAX_LABELS} per print` : s;
  $("#print-design").disabled = !state.elements.length || p.total > MAX_LABELS;
}
for (const id of ["#copies", "#n-from", "#n-to"]) $(id).addEventListener("input", () => { updatePrintSummary(); render(); });
for (const b of $$("[data-step]")) b.addEventListener("click", () => {
  const input = document.getElementById(b.dataset.for);
  input.value = clamp((parseInt(input.value, 10) || 0) + Number(b.dataset.step), Number(input.min || 0), Number(input.max || 100));
  input.dispatchEvent(new Event("input"));
});

/** Wait until fonts and every image of the design can be drawn — printing
 *  before an image has decoded would silently leave it out. */
async function designReady() {
  if (document.fonts) {
    const used = new Set(state.elements.filter((e) => e.type === "text").map((e) => `${e.bold ? "bold " : ""}${e.italic ? "italic " : ""}16px ${FONTS[e.font] || FONTS.sans}`));
    await Promise.all([...used].map((f) => document.fonts.load(f).catch(() => null)));
  }
  await Promise.all(state.elements.filter((e) => e.type === "image").map((e) => {
    const img = loadImage(e.src);
    return img.complete && img.naturalWidth ? null : (img.decode ? img.decode().catch(() => null) : null);
  }));
}

function renderToPng(n) {
  const g = state.geometry;
  const c = document.createElement("canvas");
  c.width = g.width; c.height = g.height;
  drawDesign(c.getContext("2d", { willReadFrequently: true }), g.width, g.height, state.elements, n);
  return c.toDataURL("image/png");
}

$("#print-design").addEventListener("click", async () => {
  if (!state.elements.length) return;
  const p = printPlan();
  if (p.total > MAX_LABELS) return;
  if (!(await confirmRoll(state.size, p.total))) return;
  const btn = $("#print-design");
  btn.disabled = true;
  try {
    await designReady();
    const many = p.counter ? p.numbers : 1;
    if (many > 20) {
      toast.show(`Preparing ${many} labels…`, { icon: "spin", sticky: true });
      await new Promise((r) => setTimeout(r, 30)); // let the toast paint
    }
    const labels = [];
    const step = p.to >= p.from ? 1 : -1;
    if (p.counter) for (let n = p.from; step > 0 ? n <= p.to : n >= p.to; n += step) labels.push({ png: renderToPng(n), copies: p.copies });
    else labels.push({ png: renderToPng(previewNumber()), copies: p.copies });
    const r = await api("/api/print", { json: { size: state.size, name: state.tplName || "Label", labels, ...printerField() } });
    trackQueue(r.queued, r.labels);
  } catch (e) {
    alertDialog("Couldn't print", e.message);
  } finally {
    btn.disabled = false;
    updatePrintSummary();
  }
});

/* ------------------------------------------------------------------ templates */

function thumbnail() {
  const g = state.geometry;
  const src = document.createElement("canvas");
  src.width = g.width; src.height = g.height;
  drawDesign(src.getContext("2d", { willReadFrequently: true }), g.width, g.height, state.elements, previewNumber());
  const s = Math.min(1, 240 / Math.max(g.width, g.height));
  const c = document.createElement("canvas");
  c.width = Math.round(g.width * s); c.height = Math.round(g.height * s);
  const x = c.getContext("2d");
  x.imageSmoothingQuality = "high";
  x.drawImage(src, 0, 0, c.width, c.height);
  return c.toDataURL("image/png");
}

$("#tpl-save").addEventListener("click", async () => {
  if (!state.elements.length) { alertDialog("Nothing to save", "Add something to the label first."); return; }
  const name = el("input", { type: "text", maxlength: 80, value: state.tplName || "" });
  const buttons = [{ label: "Cancel", value: "cancel" }];
  if (state.tplId) buttons.push({ label: "Save as new", value: "new" });
  buttons.push({ label: "Save", value: "save", primary: true });
  const v = await showDialog("Save template", [field("Name", name)], buttons, { onOpen: () => name.focus() });
  if (v !== "save" && v !== "new") return;
  if (!name.value.trim()) { alertDialog("Name needed", "Give the template a name."); return; }
  try {
    const r = await api("/api/templates", { json: { id: v === "save" ? state.tplId : null, name: name.value.trim(),
      size: state.size, elements: state.elements, thumbnail: thumbnail() } });
    state.tplId = r.id; state.tplName = r.name;
    markDirty(false); saveLocal();
    toast.show(`Saved “${r.name}”.`, { icon: "✓" });
  } catch (e) { alertDialog("Couldn't save", e.message); }
});

/** Download templates as one file (ids: some, default all). */
async function exportTemplates(ids = null, name = null) {
  let data;
  try { data = await api("/api/templates/export" + (ids ? `?ids=${ids.join(",")}` : "")); }
  catch (e) { alertDialog("Couldn't export", e.message); return; }
  const stamp = new Date().toISOString().slice(0, 10);
  const slug = name ? name.replace(/[^A-Za-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "label" : "";
  const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" })),
    download: slug ? `stickerbox-template-${slug}-${stamp}.json` : `stickerbox-templates-${stamp}.json` });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  const n = data.templates.length;
  toast.show(`Exported ${n === 1 ? "1 template" : `${n} templates`}.`, { icon: "✓" });
}

const TEMPLATE_FILE_MB = 32;
const tplFile = el("input", { type: "file", accept: ".json,application/json", hidden: true });
document.body.append(tplFile);

/** Import a template file: look first, ask about names that are taken, then import. */
tplFile.addEventListener("change", async () => {
  const file = tplFile.files[0];
  tplFile.value = "";
  if (!file) return;
  if (file.size > TEMPLATE_FILE_MB * 1024 * 1024) { alertDialog("File too large", `Template files are at most ${TEMPLATE_FILE_MB} MB.`); return; }
  let data;
  try { data = JSON.parse(await file.text()); }
  catch { alertDialog("Not a template file", "That file isn't a Stickerbox template file."); return; }
  let r;
  try { r = await api("/api/templates/import", { json: { data, check: true } }); }
  catch (e) { alertDialog("Couldn't import", e.message); return; }
  const list = (names) => names.length > 6 ? names.slice(0, 6).map((n) => `“${n}”`).join(", ") + ` and ${names.length - 6} more`
    : names.map((n) => `“${n}”`).join(", ");
  const lines = [];
  if (r.new.length) lines.push(`${r.new.length === 1 ? "1 new template" : `${r.new.length} new templates`}: ${list(r.new)}.`);
  if (r.conflicts.length) lines.push(`${r.conflicts.length === 1 ? "1 template has" : `${r.conflicts.length} templates have`} the name of an existing one, with a different design: ${list(r.conflicts)}.`);
  if (r.same.length) lines.push(`${r.same.length === 1 ? "1 is" : `${r.same.length} are`} already here, unchanged — left out.`);
  if (r.invalid_count) lines.push(`${r.invalid_count === 1 ? "1 can't" : `${r.invalid_count} can't`} be used and ${r.invalid_count === 1 ? "is" : "are"} left out: ${r.invalid.slice(0, 3).join("; ")}${r.invalid_count > 3 ? " …" : ""}`);
  if (!r.new.length && !r.conflicts.length) { alertDialog("Nothing to import", lines.join(" ") || "The file holds nothing new."); return; }
  const buttons = [{ label: "Cancel", value: "cancel" }];
  if (r.conflicts.length) buttons.push({ label: "Skip those", value: "skip" }, { label: "Replace existing", value: "replace", danger: true },
    { label: "Keep both", value: "keep", primary: true });
  else buttons.push({ label: "Import", value: "keep", primary: true });
  const v = await showDialog("Import templates", lines, buttons);
  if (!["keep", "replace", "skip"].includes(v)) return;
  if (v === "replace" && !(await confirmDialog("Replace templates?",
    `${list(r.conflicts)} will be replaced by the imported design${r.conflicts.length === 1 ? "" : "s"} for everyone.`, "Replace", true))) return;
  try {
    const done = await api("/api/templates/import", { json: { data, conflict: v } });
    const n = done.imported + done.replaced;
    toast.show(n ? `Imported ${n === 1 ? "1 template" : `${n} templates`}${done.replaced ? ` (${done.replaced} replaced)` : ""}.` : "Nothing imported.", { icon: "✓" });
  } catch (e) { alertDialog("Couldn't import", e.message); }
});

$("#tpl-open").addEventListener("click", async () => {
  let list;
  try { list = await api("/api/templates"); } catch (e) { alertDialog("Couldn't load templates", e.message); return; }
  const grid = el("div", { class: "tpl-grid" });
  for (const t of list) {
    const card = el("div", { class: "tpl", role: "button", tabindex: 0 },
      t.thumbnail ? el("img", { src: t.thumbnail, alt: "" }) : el("div", { class: "thumb" }),
      el("div", { class: "tn", text: t.name }),
      el("div", { class: "tm" }, el("span", { text: sizeLabel(t.size) }),
        el("span", { class: "tpl-actions" },
          el("button", { class: "btn small ghost", type: "button", text: "Export", title: "Download this template as a file",
            onclick: (ev) => { ev.stopPropagation(); exportTemplates([t.id], t.name); } }),
          el("button", { class: "btn small danger", type: "button", text: "Delete", onclick: async (ev) => {
            ev.stopPropagation();
            dlg.close("cancel");
            if (await confirmDialog("Delete template?", `“${t.name}” will be deleted for everyone.`, "Delete", true)) {
              try { await api(`/api/templates/${t.id}`, { method: "DELETE" }); if (state.tplId === t.id) { state.tplId = null; markDirty(); } }
              catch (e) { alertDialog("Couldn't delete", e.message); }
            }
          } }))));
    const open = async () => { dlg.close("cancel"); await openTemplate(t.id); };
    card.addEventListener("click", open);
    card.addEventListener("keydown", (ev) => { if (ev.key === "Enter") open(); });
    grid.append(card);
  }
  const body = list.length ? [grid] : ["No templates yet. Design a label and press Save to keep it — or import a template file."];
  const buttons = [{ label: "Import…", value: "import" }];
  if (list.length) buttons.push({ label: "Export all", value: "export" });
  buttons.push({ label: "Close", value: "cancel", primary: !list.length });
  const v = await showDialog("Templates", body, buttons);
  if (v === "import") tplFile.click();
  else if (v === "export") exportTemplates();
});

async function openTemplate(id) {
  if (state.dirty && state.elements.length && !(await confirmDialog("Discard changes?", "The current label has unsaved changes.", "Discard", true))) return;
  try {
    const t = await api(`/api/templates/${id}`);
    state.elements = t.elements || [];
    state.tplId = t.id; state.tplName = t.name;
    state.selected = null; state.undo = []; state.redo = []; lastSnap = snapshot();
    await setSize(t.size, { keepDirty: true });
    markDirty(false); saveLocal(); renderProps(); renderLayers(); render();
  } catch (e) { alertDialog("Couldn't open template", e.message); }
}

$("#tpl-new").addEventListener("click", async () => {
  if (state.dirty && state.elements.length && !(await confirmDialog("Start a new label?", "The current label has unsaved changes.", "Discard", true))) return;
  state.elements = []; state.tplId = null; state.tplName = ""; state.selected = null;
  state.undo = []; state.redo = []; lastSnap = "[]";
  markDirty(false); saveLocal(); renderProps(); renderLayers(); render();
});

/* ------------------------------------------------------------------ batch (PDF / images) */

// One entry per uploaded file, in print order. All files print as ONE job,
// which supvan-cups sends as one continuous run.
const batch = { files: [], render: device.prefs.render };

const dropzone = $("#dropzone");
$("#batch-input").addEventListener("change", (ev) => { const fs = [...ev.target.files]; ev.target.value = ""; if (fs.length) uploadFiles(fs); });
for (const t of ["dragenter", "dragover"]) dropzone.addEventListener(t, (ev) => { ev.preventDefault(); dropzone.classList.add("over"); });
for (const t of ["dragleave", "drop"]) dropzone.addEventListener(t, () => dropzone.classList.remove("over"));
dropzone.addEventListener("drop", (ev) => { ev.preventDefault(); ev.stopPropagation(); const fs = [...ev.dataTransfer.files]; if (fs.length) uploadFiles(fs); });
$("#tab-batch").addEventListener("dragover", (ev) => ev.preventDefault());
$("#tab-batch").addEventListener("drop", (ev) => { ev.preventDefault(); const fs = ev.dataTransfer ? [...ev.dataTransfer.files] : []; if (fs.length) uploadFiles(fs); });

let uploading = false;
async function uploadFiles(fileList) {
  if (uploading) { toast.show("Still reading the previous files…", { icon: "…" }); return; }
  uploading = true;
  const failed = [];
  try {
    for (let i = 0; i < fileList.length; i++) {
      const file = fileList[i];
      const progress = fileList.length > 1 ? ` (${i + 1} of ${fileList.length})` : "";
      toast.show(`Reading ${file.name}${progress}…`, { icon: "spin", sticky: true });
      let upload;
      try {
        const fd = new FormData();
        fd.append("file", file);
        fd.append("size", state.size);
        const resp = await fetch("api/uploads", { method: "POST", body: fd, headers: { "X-Stickerbox": "1" } });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.error || `Upload failed (${resp.status})`);
        upload = data;
      } catch (e) {
        failed.push(`${file.name}: ${e.message}`);
        continue;
      }
      toast.hide();
      const entry = makeEntry(upload);
      if (!upload.all_match && !(await fitDialog(entry))) continue; // cancelled: skip this file
      batch.files.push(entry);
      renderBatch();
    }
  } finally {
    uploading = false;
    toast.hide();
    renderBatch();
  }
  if (failed.length) alertDialog(failed.length === 1 ? "A file couldn't be read" : "Some files couldn't be read", failed.map((f) => el("p", { text: f })));
}

function makeEntry(upload, old) {
  return {
    upload,
    pages: upload.pages.map((p) => ({ mode: "exact", rotate: 0, ...p })),
    copies: upload.pages.map((_, i) => old && old.copies[i] !== undefined ? old.copies[i] : 1),
  };
}

function clearBatch() {
  batch.files = [];
  batch.render = device.prefs.render;
  renderBatch();
}
$("#batch-clear").addEventListener("click", async () => {
  if (batch.files.length > 1 && !(await confirmDialog("Clear all files?", `All ${batch.files.length} files are removed from the batch.`, "Clear all"))) return;
  clearBatch();
});

async function refreshBatchForSize() {
  const keep = [];
  for (const f of batch.files) {
    try {
      const info = await api(`/api/uploads/${f.upload.id}?size=${state.size}`);
      const entry = makeEntry(info, f);
      if (!info.all_match && !(await fitDialog(entry))) continue;
      keep.push(entry);
    } catch (e) {
      toast.show(`${f.upload.name}: ${e.message}`, { icon: "!" });
    }
  }
  batch.files = keep;
  renderBatch();
}

function pageUrl(entry, n, mode, rotate) {
  const q = new URLSearchParams({ size: state.size, mode, rotate: String(rotate), render: batch.render });
  return `api/uploads/${entry.upload.id}/pages/${n}.png?${q}`;
}

function describePage(entry, p) {
  const a4 = Math.abs(p.width_mm - 210) < 3 && Math.abs(p.height_mm - 297) < 3;
  const letter = Math.abs(p.width_mm - 215.9) < 3 && Math.abs(p.height_mm - 279.4) < 3;
  const name = a4 ? "A4 " : letter ? "Letter " : "";
  return entry.upload.kind === "image" ? `${p.width_px} × ${p.height_px} px` : `${name}(${Math.round(p.width_mm)} × ${Math.round(p.height_mm)} mm)`;
}

/** Ask how to fit an upload's pages that don't match the label. False on cancel. */
async function fitDialog(entry) {
  const todo = entry.pages.filter((p) => !p.matches);
  for (let i = 0; i < todo.length; i++) {
    const p = todo[i];
    const recommended = p.turned ? "fit" : "trim_fit";
    const options = [
      ["trim_fit", "Remove empty margins and fit to label", "Finds the content on the page and scales it to fill the label."],
      ["fit", p.turned ? "Turn the page to fit the label" : "Scale whole page to fit", p.turned ? "The page is the label's size, just turned sideways." : "Keeps the margins, so everything gets smaller."],
      ["actual", "Print at actual size", "Only the top-left part of the page that fits on the label prints."],
    ];
    const rot = el("select", {}, el("option", { value: "auto", text: "Automatic (recommended)" }),
      el("option", { value: "0", text: "Don't turn" }), el("option", { value: "90", text: "Turn 90° right" }),
      el("option", { value: "270", text: "Turn 90° left" }), el("option", { value: "180", text: "Upside down" }));
    const imgs = {};
    const choices = el("div", { class: "choices" }, ...options.map(([v, title, sub]) => {
      imgs[v] = el("img", { alt: "", loading: "lazy" });
      return el("label", { class: "choice" }, el("input", { type: "radio", name: "fit", value: v, checked: v === recommended }),
        el("span", {}, el("strong", { text: title + (v === recommended ? " (recommended)" : "") }), el("small", { text: sub })), imgs[v]);
    }));
    const refresh = () => { for (const [v] of options) imgs[v].src = pageUrl(entry, p.n, v, rot.value); };
    rot.addEventListener("change", refresh);
    refresh();
    const all = el("input", { type: "checkbox", checked: true });
    const what = entry.upload.kind === "image" ? "image" : "page";
    const where = entry.pages.length > 1 ? `Page ${p.n} of ${entry.upload.name}` : `This ${what} (${entry.upload.name})`;
    const body = [`${where} is ${describePage(entry, p)}, but the label is ${sizeLabel(state.size)}.`, choices, field("Turn page", rot)];
    if (todo.length > 1) body.push(el("label", { class: "check" }, all, `Use this for all ${todo.length} pages of this file that don't fit`));
    const v = await showDialog("Page doesn't match the label", body,
      [{ label: "Skip this file", value: "cancel" }, { label: "Continue", value: "ok", primary: true }]);
    if (v !== "ok") return false;
    const mode = (document.querySelector('input[name="fit"]:checked') || {}).value || recommended;
    const choice = { mode, rotate: rot.value };
    if (todo.length > 1 && all.checked) { for (const q of todo.slice(i)) Object.assign(q, choice); break; }
    Object.assign(p, choice);
  }
  return true;
}

function moveFile(i, dir) {
  const j = i + dir;
  if (j < 0 || j >= batch.files.length) return;
  [batch.files[i], batch.files[j]] = [batch.files[j], batch.files[i]];
  renderBatch();
}

function renderBatch() {
  const files = batch.files;
  const has = files.length > 0;
  $("#batch-body").hidden = !has;
  dropzone.classList.toggle("compact", has);
  $("#dz-title").textContent = has ? "Add more files" : "Drop PDFs or images here";
  if (!has) return;
  const pages = files.reduce((a, f) => a + f.pages.length, 0);
  $("#batch-title").textContent = files.length === 1 ? files[0].upload.name : `${files.length} files · ${pages} pages`;
  const fitted = files.reduce((a, f) => a + f.pages.filter((p) => !p.matches).length, 0);
  const cut = files.filter((f) => (f.upload.total_pages || 0) > f.pages.length);
  $("#batch-info").textContent = (files.length > 1 ? "Prints as one continuous strip, in this order. " : "") +
    (fitted ? `${fitted} page${fitted === 1 ? "" : "s"} fitted onto ${sizeLabel(state.size)}.` : `All pages are exactly ${sizeLabel(state.size)}.`) +
    (cut.length ? ` Only the first ${cut[0].pages.length} pages of ${cut.map((f) => f.upload.name).join(", ")} are used.` : "");
  for (const b of $$("#render-seg button")) b.setAttribute("aria-pressed", String(b.dataset.render === batch.render));

  $("#files").replaceChildren(...files.map((entry, fi) => {
    const u = entry.upload;
    const mism = entry.pages.filter((p) => !p.matches).length;
    const head = el("div", { class: "file-head" },
      files.length > 1 ? el("span", { class: "file-order", text: `${fi + 1}.` }) : null,
      el("div", { class: "grow" }, el("div", { class: "fn", text: u.name }),
        el("div", { class: "fi", text: `${u.pages.length} ${u.pages.length === 1 ? "page" : "pages"}${mism ? ` · ${mism} fitted` : ""}` })),
      mism ? el("button", { class: "btn small", type: "button", text: "Fit options…", onclick: async () => {
        const before = entry.pages.map((p) => ({ ...p }));
        if (!(await fitDialog(entry))) entry.pages = before;
        renderBatch();
      } }) : null,
      files.length > 1 ? el("button", { class: "btn small", type: "button", text: "↑", title: "Print earlier", disabled: fi === 0, onclick: () => moveFile(fi, -1) }) : null,
      files.length > 1 ? el("button", { class: "btn small", type: "button", text: "↓", title: "Print later", disabled: fi === files.length - 1, onclick: () => moveFile(fi, 1) }) : null,
      el("button", { class: "btn small danger", type: "button", text: "Remove", onclick: () => { batch.files.splice(fi, 1); renderBatch(); } }));
    const grid = el("div", { class: "pages" }, ...entry.pages.map((p, i) => {
      const input = el("input", { type: "number", min: 0, max: 100, value: entry.copies[i], inputmode: "numeric", "aria-label": `Copies of page ${p.n}` });
      const card = el("div", { class: `page card ${entry.copies[i] ? "" : "skip"}` });
      const set = (v) => { entry.copies[i] = clamp(parseInt(v, 10) || 0, 0, 100); input.value = entry.copies[i]; card.classList.toggle("skip", !entry.copies[i]); updateBatchSummary(); };
      input.addEventListener("input", () => set(input.value));
      card.append(
        el("div", { class: "thumb" }, el("img", { src: pageUrl(entry, p.n, p.mode, p.rotate), alt: `Page ${p.n}`, loading: "lazy",
          onerror: (ev) => { ev.target.alt = "Preview unavailable — the upload may have expired"; } })),
        el("div", { class: "page-foot" },
          el("div", {}, el("div", { class: "pn", text: `Page ${p.n}` }), el("div", { class: "pi", text: p.matches ? "fits exactly" : "fitted" })),
          el("div", { class: "stepper" },
            el("button", { type: "button", text: "−", "aria-label": "Fewer", onclick: () => set(entry.copies[i] - 1) }),
            input,
            el("button", { type: "button", text: "+", "aria-label": "More", onclick: () => set(entry.copies[i] + 1) }))));
      return card;
    }));
    return el("div", { class: "file card" }, head, grid);
  }));
  updateBatchSummary();
}

function batchTotal() {
  return batch.files.reduce((a, f) => a + f.copies.reduce((x, y) => x + y, 0), 0);
}

function updateBatchSummary() {
  const total = batchTotal();
  $("#batch-summary").textContent = total > MAX_LABELS ? `${total} labels — max ${MAX_LABELS} per print` : `${total} label${total === 1 ? "" : "s"}`;
  $("#print-batch").disabled = total === 0 || total > MAX_LABELS;
  $("#print-batch").textContent = total ? `Print ${total}` : "Print";
}

for (const b of $$("#render-seg button")) b.addEventListener("click", () => { batch.render = b.dataset.render; renderBatch(); });
for (const b of $$("[data-setall]")) b.addEventListener("click", () => { for (const f of batch.files) f.copies = f.copies.map(() => Number(b.dataset.setall)); renderBatch(); });

$("#print-batch").addEventListener("click", async () => {
  if (!batch.files.length) return;
  if (!(await confirmRoll(state.size, batchTotal()))) return;
  const btn = $("#print-batch");
  btn.disabled = true;
  try {
    const r = await api("/api/batch/print", { json: {
      size: state.size, render: batch.render, ...printerField(),
      items: batch.files.map((f) => ({ id: f.upload.id, copies: f.copies, pages: f.pages.map((p) => ({ mode: p.mode, rotate: p.rotate })) })),
    } });
    trackQueue(r.queued, r.labels);
  } catch (e) {
    alertDialog("Couldn't print", e.message);
  } finally {
    updateBatchSummary();
  }
});

/* ------------------------------------------------------------------ settings */

function renderPrinterInfo() {
  const top = state.status;
  const dl = $("#printer-info");
  if (!dl || !top) return;
  const pick = $("#printer-info-pick");
  const list = printerList();
  pick.hidden = list.length < 2;
  if (list.length > 1) {
    const key = list.map((p) => p.name + p.label).join("|");
    const keep = pick.value || targetName();
    if (pick.dataset.key !== key) {
      pick.replaceChildren(...list.map((p) => el("option", { value: p.name, text: p.label })));
      pick.dataset.key = key;
    }
    pick.value = list.some((p) => p.name === keep) ? keep : targetName();
  }
  const chosen = list.length > 1 ? printerByName(pick.value) : null;
  const s = chosen ? { ...chosen, server: top.server, printer: chosen.name, error: top.error } : top;
  const d = s.details || null;
  const seen = lastSeen(s);
  const rows = [
    ["Status", s.online ? (s.attention && s.attention.length ? s.attention.join(", ") + " — jobs wait"
      : seen ? `Not connected right now, last seen ${seen}. Stickerbox connects when you print.` : "Ready")
      : s.server ? "Not reachable (off, asleep or out of range). Jobs wait until it's back." : "Printer server not reachable"],
    ["Model", s.model || "—"],
  ];
  let labelsLeft = null;
  if (d && d.remaining != null) {
    const max = Math.max(d.roll_max || 0, d.remaining);
    const pct = max ? Math.round((d.remaining / max) * 100) : 0;
    labelsLeft = el("dd", {},
      el("div", { text: `${d.remaining} ${d.remaining === 1 ? "label" : "labels"}${max > d.remaining ? ` (of ${max} when first seen)` : ""}` }),
      el("div", { class: `meter ${d.remaining <= 10 ? "low" : ""}`, role: "meter", "aria-valuemin": "0",
        "aria-valuemax": String(max), "aria-valuenow": String(d.remaining), "aria-label": "Labels left on the roll" },
        el("span", { style: `width:${pct}%` })));
  }
  const roll = d && d.roll && d.roll.width_mm ? `${d.roll.width_mm} × ${d.roll.height_mm} mm${d.roll.gap_mm ? `, ${d.roll.gap_mm} mm gap` : ""}` : null;
  rows.push(["Loaded roll", roll || (s.loaded ? sizeLabel(s.loaded) : "unknown")]);
  if (d && d.roll && (d.roll.product != null || d.roll.type != null))
    rows.push(["Roll product", [d.roll.product != null ? `no. ${d.roll.product}` : "", d.roll.type != null ? `type ${d.roll.type}` : ""].filter(Boolean).join(" · ")]);
  if (d && d.roll && d.roll.tag_id) rows.push(["Roll ID", el("dd", { class: "mono", text: d.roll.tag_id })]);
  if (labelsLeft) rows.push(["Labels left", labelsLeft]);
  if (d && d.battery) rows.push(["Battery", batteryText(d.battery)]);
  rows.push(["Printer name", s.printer || "—"]);
  if (d && (d.firmware != null || d.version)) rows.push(["Firmware", [d.firmware != null ? `v${d.firmware}` : "", d.version || ""].filter(Boolean).join(" · ")]);
  if (s.error) rows.push(["Problem", s.error]);
  if (d && d.updated) rows.push(["Last checked", `${fmtTime(d.updated)}${d.online ? "" : " (printer unreachable since)"}`]);
  if (chosen) rows.splice(2, 0, ["Roll size", chosen.size_source === "roll" ? "reported by the roll"
    : chosen.size_source === "manual" ? `${sizeLabel(chosen.size)} (confirmed by hand)` : "unknown (see Printers)"]);
  dl.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), v instanceof Node ? v : el("dd", { text: v })]));
  const raw = $("#printer-raw");
  raw.hidden = !(d && d.regs);
  if (d && d.regs) $("#printer-raw-text").textContent = `Status registers: ${d.regs}\nUndecoded bits:   ${d.unknown_bits || "—"}`
    + (d.roll && d.roll.tag_code ? `\nRoll tag code:    ${d.roll.tag_code}` : "");
}

$("#printer-info-pick").addEventListener("change", renderPrinterInfo);

const RUN_CHOICES = [0, 1, 2, 3, 5, 10, 20, 50];

function renderPrinters(s) {
  const card = $("#printers-card");
  const list = printerList();
  card.hidden = list.length < 2;
  if (list.length < 2) return;
  const shared = s.queue_mode === "shared";
  for (const b of $$("[data-queue-mode]")) b.setAttribute("aria-pressed", String(b.dataset.queueMode === s.queue_mode));
  $("#queue-mode-note").textContent = shared
    ? "Each print goes to a free printer whose roll matches the label size. A printer whose roll size isn't known gets nothing until you confirm it below."
    : "Each device prints to the printer chosen at the top of the page (every device remembers its own). The printers work in parallel.";
  $("#run-row").hidden = !shared;
  const sel = $("#run-labels");
  const choices = RUN_CHOICES.includes(s.run_labels) ? RUN_CHOICES : [...RUN_CHOICES, s.run_labels].sort((a, b) => a - b);
  sel.replaceChildren(...choices.map((n) => el("option", { value: String(n),
    text: n === 0 ? "whole prints (never split one)" : `up to ${n} ${n === 1 ? "label" : "labels"} at a time` })));
  sel.value = String(s.run_labels);
  const setRoll = (p, size) => async () => {
    try { await api(`/api/printers/${encodeURIComponent(p.name)}/roll`, { method: "PUT", json: { size } }); }
    catch (e) { alertDialog("Couldn't save", e.message); }
    await refreshStatus(); renderSettings();
  };
  $("#printer-list").replaceChildren(...list.map((p) => {
    const status = p.online ? (p.attention && p.attention.length ? p.attention.join(", ")
      : lastSeen(p) ? `Not connected right now, last seen ${lastSeen(p)}` : "Ready") : "Off or out of range";
    const rows = [el("h3", {}, p.label, p.label !== p.name ? el("span", { class: "muted", text: p.name }) : "")];
    rows.push(el("p", { class: "muted small", text: status + (p.details && p.details.remaining != null ? ` · ${p.details.remaining} labels left` : "") }));
    if (p.size_source === "roll") rows.push(el("p", { text: `Roll: ${sizeLabel(p.size)} — reported by the roll` }));
    else if (p.size_source === "manual") rows.push(el("p", {}, `Roll: ${sizeLabel(p.size)} — confirmed by hand `,
      el("button", { class: "btn small ghost", type: "button", text: "Clear", onclick: setRoll(p, null) })),
      el("p", { class: "muted small", text: "Forgotten when the lid is seen open, the roll runs out, or the printer is off — a new roll may be in then." }));
    else rows.push(el("p", { text: "Roll size unknown: this roll doesn't report it." + (shared ? " The shared queue sends this printer nothing until you confirm it:" : " Confirm it:") }),
      el("div", { class: "btn-row" }, ...s.sizes.map((k) => el("button", { class: "btn small", type: "button",
        text: `It's ${sizeLabel(k)}`, onclick: setRoll(p, k) }))));
    return el("div", { class: "printer-row" }, ...rows);
  }));
}

for (const b of $$("[data-queue-mode]")) b.addEventListener("click", async () => {
  try { await api("/api/settings", { method: "PUT", json: { queue_mode: b.dataset.queueMode } }); }
  catch (e) { alertDialog("Couldn't save", e.message); }
  await refreshStatus(); renderSettings();
});
$("#run-labels").addEventListener("change", async (e) => {
  try { await api("/api/settings", { method: "PUT", json: { run_labels: Number(e.target.value) } }); }
  catch (err) { alertDialog("Couldn't save", err.message); }
  renderSettings();
});

/* Printing through Home Assistant's Bluetooth (see docs: "Home Assistant"). */
async function renderHomeAssistant() {
  const box = $("#ha-bridge");
  let st;
  try { st = await api("/api/homeassistant"); }
  catch (e) { box.replaceChildren(el("p", { class: "muted", text: e.message })); return; }
  const intro = el("p", { class: "muted", text: "Print through Home Assistant's Bluetooth: the printer then only has to be near an ESPHome Bluetooth proxy, not near this server. Needs the Stickerbox integration in Home Assistant." });
  if (!st.available) {
    box.replaceChildren(intro, el("p", { class: "muted small", text: st.reason === "update"
      ? "Run install.sh on the server once more to use this here."
      : st.reason }));
    return;
  }
  const parts = [intro];
  if (st.configured) {
    const who = { integration: "the Home Assistant integration", settings: "this page", env: "the server's settings file" }[st.set_by] || st.set_by;
    const how = st.transport === "both" ? "this server's Bluetooth first, then Home Assistant"
      : st.running_transport === "ha" || st.transport === "ha" ? "through Home Assistant only" : "this server first, then Home Assistant";
    parts.push(el("p", {}, el("strong", { text: "On: " }), `printers are reached ${how}.`));
    parts.push(el("ul", { class: "access-list" },
      el("li", {}, el("span", { class: "access-name", text: "Home Assistant" }), el("span", { class: "muted small", text: st.url || "?" })),
      el("li", {}, el("span", { class: "access-name", text: "Set up by" }), el("span", { class: "muted small", text: who })),
      el("li", {}, el("span", { class: "access-name", text: "Working" }), st.last_error
        ? el("span", { class: "warn-text", text: st.last_error })
        : el("span", { class: "muted small", text: st.last_ok ? `last connected ${fmtTime(st.last_ok)}` : "not used yet" }))));
    if (!st.uses_bridge_key) parts.push(el("p", { class: "warn-text", text: "This uses a Home Assistant access token, which gives full access to Home Assistant. Replace it with the integration's bridge key, which only opens the printer bridge." }));
    if (st.restart_pending) parts.push(el("p", { class: "muted small", text: "The printer service restarts to apply this as soon as no print is running." }));
    if (st.source === "env") {
      parts.push(el("p", { class: "muted small", text: "Set in the server's settings file (/etc/default/supvan-printer-app). Change or remove it there." }));
    } else {
      parts.push(el("p", { class: "btn-row" },
        el("button", { type: "button", class: "btn small", text: "Replace", onclick: () => haForm(box, st) }),
        el("button", { type: "button", class: "btn small ghost danger", text: "Turn off", onclick: async () => {
          if (!(await confirmDialog("Stop printing through Home Assistant?", state.auth && state.auth.ha_app
            ? "The bridge key is removed. Stickerbox can't reach a printer until the integration sets it up again."
            : "The bridge key is removed from this server. Printers are reached over this server's own Bluetooth again.", "Turn off", true))) return;
          try { await api("/api/homeassistant", { method: "DELETE" }); } catch (e) { alertDialog("Not changed", e.message); }
          renderHomeAssistant();
        } })));
    }
    box.replaceChildren(...parts);
    return;
  }
  parts.push(el("p", { class: "muted small", text: "Easiest: add Stickerbox in Home Assistant (Settings → Devices & services → Stickerbox) and let it set this up. Or paste the integration's bridge key here." }));
  parts.push(el("p", {}, el("button", { type: "button", class: "btn", text: "Set up by hand", onclick: () => haForm(box, st) })));
  box.replaceChildren(...parts);
}

function haForm(box, st) {
  const url = el("input", { type: "url", maxlength: "200", placeholder: "http://homeassistant.local:8123", value: st.url || "", "aria-label": "Home Assistant's address", required: "" });
  const key = el("input", { type: "password", maxlength: "120", placeholder: "sbb_…", autocomplete: "off", "aria-label": "Bridge key from the Stickerbox integration", required: "" });
  const how = el("select", { "aria-label": "How to reach the printer" },
    el("option", { value: "ha", text: "Through Home Assistant only" }),
    state.auth && state.auth.ha_app ? null : el("option", { value: "both", text: "This server's Bluetooth first, then Home Assistant" }));
  if (st.transport && !(state.auth && state.auth.ha_app)) how.value = st.transport;
  box.replaceChildren(el("form", { class: "ha-form", onsubmit: async (ev) => {
    ev.preventDefault();
    const ok = await confirmDialog("Use Home Assistant's Bluetooth?",
      "The bridge key lets this server reach Supvan label printers through Home Assistant's Bluetooth. It gives no other access to Home Assistant. Anyone who can change settings here can see which Home Assistant it points to, but never the key itself.",
      "Set up");
    if (!ok) return;
    try {
      const r = await api("/api/homeassistant", { method: "PUT", json: { url: url.value, key: key.value, transport: how.value, set_by: "settings" } });
      if (r.restart) alertDialog("Set up", "The printer service restarts to apply this as soon as no print is running.");
    } catch (e) { alertDialog("Not set up", e.message); return; }
    renderHomeAssistant();
  } },
    el("label", { class: "ha-field" }, el("span", { text: "Home Assistant's address" }), url),
    el("label", { class: "ha-field" }, el("span", { text: "Bridge key (from the Stickerbox integration)" }), key),
    el("label", { class: "ha-field" }, el("span", { text: "Reach the printer" }), how),
    el("p", { class: "btn-row" },
      el("button", { type: "submit", class: "btn", text: "Save" }),
      el("button", { type: "button", class: "btn ghost", text: "Cancel", onclick: () => renderHomeAssistant() }))));
  url.focus();
}

async function renderSettings() {
  renderPrinterInfo();
  renderAccess();
  renderHomeAssistant();
  let s;
  try { s = await api("/api/settings"); } catch (e) { $("#size-list").replaceChildren(el("p", { class: "muted", text: e.message })); return; }
  renderPrinters(s);
  darkness.level = s.darkness || null;
  darkness.def = s.default_darkness || 8;
  renderDarkness();
  const loaded = state.status && state.status.loaded;
  $("#size-list").replaceChildren(...s.sizes.map((key) => {
    const allowed = s.allowed_rotations[key];
    const seg = el("div", { class: "seg", role: "radiogroup", "aria-label": `Print direction for ${key}` });
    for (const r of [0, 90, 180, 270]) {
      seg.append(el("button", { type: "button", "aria-pressed": String(s.rotation[key] === r), disabled: !allowed.includes(r),
        title: allowed.includes(r) ? `${r}°` : "Too wide for the printhead this way", text: `${r}°`,
        onclick: async () => {
          try { await api("/api/settings", { method: "PUT", json: { rotation: { [key]: r } } }); }
          catch (e) { alertDialog("Couldn't save", e.message); }
          renderSettings();
          if (key === state.size) setSize(key, { keepDirty: true });
        } }));
    }
    const [w] = key.split("x").map(Number);
    const notes = [];
    if (!allowed.includes(90)) notes.push("Only 0° and 180° are possible — the other way is wider than the 48 mm printhead.");
    if ((s.rotation[key] === 0 || s.rotation[key] === 180) && w > 48) notes.push(`The printhead is 48 mm wide, so the outer ${(w - 48) / 2} mm on each side stays blank.`);
    return el("div", { class: "size-row" },
      el("div", { class: "size-top" },
        el("h3", { text: sizeLabel(key) + (key === loaded ? " · loaded now" : "") }),
        el("div", { class: "size-actions" },
          el("button", { class: "btn", type: "button", text: "Test print", onclick: async () => {
            if (!(await confirmRoll(key, 1, multiPrinter() ? targetName() : null))) return;
            try { const r = await api("/api/test-print", { json: { size: key, rotation: s.rotation[key], ...printerField(true) } }); trackQueue(r.queued, 1); }
            catch (e) { alertDialog("Couldn't print", e.message); }
          } }),
          s.sizes.length > 1 ? el("button", { class: "btn ghost danger", type: "button", text: "Remove", onclick: async () => {
            if (!(await confirmDialog("Remove size?", `${sizeLabel(key)} will be removed from the list. Its print direction setting is kept.`, "Remove", true))) return;
            try { await api("/api/settings", { method: "PUT", json: { sizes: s.sizes.filter((k) => k !== key) } }); } catch (e) { alertDialog("Couldn't save", e.message); }
            await refreshStatus(); renderSettings();
          } }) : null)),
      el("div", {}, el("span", { class: "muted small", text: "Print direction  " }), seg),
      ...notes.map((n) => el("p", { class: "rot-note", text: n })));
  }));
}

$("#add-size").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const w = parseInt($("#add-w").value, 10), h = parseInt($("#add-h").value, 10);
  if (!w || !h) return;
  try {
    const s = await api("/api/settings");
    await api("/api/settings", { method: "PUT", json: { sizes: [...s.sizes, `${w}x${h}`] } });
    $("#add-w").value = ""; $("#add-h").value = "";
    await refreshStatus(); renderSettings();
  } catch (e) { alertDialog("Couldn't add size", e.message); }
});

/* ------------------------------------------------------------------ darkness (shared) */

const darkness = { level: null, def: 8 };

function renderDarkness() {
  const isDefault = !darkness.level;
  const shown = darkness.level || darkness.def;
  $("#dark-default").checked = isDefault;
  $("#dark-range").value = shown;
  $("#dark-value").textContent = isDefault ? `${darkness.def}` : `${shown}`;
  $(".dark-pick").classList.toggle("off", isDefault);
  const sel = $("#dark-test-size");
  const loaded = state.status && state.status.loaded;
  const sizes = state.sizes.includes(state.size) ? state.sizes : [...state.sizes, state.size];
  const keep = sel.value;
  sel.replaceChildren(...sizes.map((k) => el("option", { value: k, text: sizeLabel(k) + (k === loaded ? " · loaded" : "") })));
  sel.value = sizes.includes(keep) ? keep : (loaded && sizes.includes(loaded) ? loaded : state.size);
  const psel = $("#dark-test-printer");
  const list = printerList();
  psel.hidden = list.length < 2;
  if (list.length > 1) {
    const pkeep = psel.value || targetName();
    psel.replaceChildren(...list.map((p) => el("option", { value: p.name, text: p.label })));
    psel.value = list.some((p) => p.name === pkeep) ? pkeep : targetName();
  }
}

let darkTimer = null;
function saveDarkness(level) {
  darkness.level = level;
  renderDarkness();
  clearTimeout(darkTimer);
  darkTimer = setTimeout(async () => {
    try { await api("/api/settings", { method: "PUT", json: { darkness: level } }); }
    catch (e) { alertDialog("Couldn't save darkness", e.message); }
  }, 350);
}

$("#dark-default").addEventListener("change", (e) => saveDarkness(e.target.checked ? null : (Number($("#dark-range").value) || darkness.def)));
$("#dark-range").addEventListener("input", (e) => saveDarkness(Number(e.target.value)));
$("#dark-minus").addEventListener("click", () => saveDarkness(clamp((darkness.level || darkness.def) - 1, 1, 15)));
$("#dark-plus").addEventListener("click", () => saveDarkness(clamp((darkness.level || darkness.def) + 1, 1, 15)));
$("#dark-test").addEventListener("click", async () => {
  const size = $("#dark-test-size").value;
  const printer = multiPrinter() ? $("#dark-test-printer").value || targetName() : null;
  if (!(await confirmRoll(size, 1, printer))) return;
  try {
    const r = await api("/api/darkness-test", { json: { size, ...printerField(true, printer) } });
    trackQueue(r.queued, 1);
  } catch (e) { alertDialog("Couldn't print", e.message); }
});

/* ------------------------------------------------------------------ this device */

for (const b of $$("[data-theme-choice]")) b.addEventListener("click", () => device.set("theme", b.dataset.themeChoice));
for (const b of $$("[data-render-choice]")) b.addEventListener("click", () => {
  device.set("render", b.dataset.renderChoice);
  if (!batch.files.length) batch.render = device.prefs.render;
});
$("#pref-snap").addEventListener("change", (e) => device.set("snap", e.target.checked));
$("#snap").addEventListener("change", (e) => device.set("snap", e.target.checked));
$("#pref-reset").addEventListener("click", async () => {
  if (!(await confirmDialog("Reset this device?", "Appearance, batch default and snap go back to their defaults on this device. Your current design and templates are kept.", "Reset"))) return;
  device.reset();
  batch.render = device.prefs.render;
});

/* ------------------------------------------------------------------ help */

/* ------------------------------------------------------------------ log view */

const logView = { app: [], printer: [], appLast: 0, printerLast: 0, boot: 0, filter: "all", timer: null,
  note: "", busy: false };
const LOG_KEEP = 3000; // lines per source kept in the page

function logLines() {
  const tag = (src) => (l) => ({ ...l, src });
  let lines = [...logView.app.map(tag("app")), ...logView.printer.map(tag("printer"))]
    .sort((a, b) => a.time - b.time || (a.src === b.src ? a.seq - b.seq : 0));
  const f = logView.filter;
  if (f === "printer" || f === "app") lines = lines.filter((l) => l.src === f);
  else if (f === "problems") lines = lines.filter((l) => l.level === "warn" || l.level === "error");
  return lines;
}

function logTime(t) {
  const d = new Date(t * 1000);
  const same = d.toDateString() === new Date().toDateString();
  const hms = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return same ? hms : `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hms}`;
}

function renderLog() {
  const body = $("#log-body");
  const atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
  const lines = logLines();
  const source = (l) => (l.src === "printer" ? "printer" : "app") + (l.topic ? `·${l.topic}` : "");
  body.replaceChildren(...(lines.length ? lines.map((l) =>
    el("div", { class: `log-line ${l.level}` },
      el("span", { class: "t", text: logTime(l.time), title: new Date(l.time * 1000).toLocaleString() }),
      el("span", { class: "s", text: source(l), title: source(l) }),
      el("span", { class: "m", text: l.message })))
    : [el("div", { class: "log-empty", text: logView.filter === "problems" ? "No warnings or errors." : "Nothing logged yet." })]));
  if (atBottom) body.scrollTop = body.scrollHeight;
  const note = $("#log-note");
  note.hidden = !logView.note;
  note.textContent = logView.note;
}

async function refreshLog() {
  if (logView.busy) return;
  logView.busy = true;
  try {
    const q = new URLSearchParams({ app_after: logView.appLast, printer_after: logView.printerLast,
      printer_boot: logView.boot });
    const d = await api(`/api/log?${q}`);
    if (d.app.restarted) logView.app = [];
    logView.app.push(...d.app.lines);
    logView.appLast = d.app.last;
    const p = d.printer;
    if (p.available) {
      if (p.restarted || (logView.boot && p.boot !== logView.boot)) logView.printer = [];
      logView.printer.push(...p.lines);
      logView.printerLast = p.last;
      logView.boot = p.boot || 0;
      logView.note = "Printer lines start when the printer service last started; the full record is in the system journal (journalctl -u supvan-printer-app).";
    } else {
      logView.note = p.error || "The printer service's log isn't available.";
    }
    logView.app = logView.app.slice(-LOG_KEEP);
    logView.printer = logView.printer.slice(-LOG_KEEP);
    renderLog();
  } catch (e) {
    logView.note = `Couldn't load the log: ${e.message}`;
    renderLog();
  } finally {
    logView.busy = false;
  }
}

function logText() {
  return logLines().map((l) => `${new Date(l.time * 1000).toISOString()} ${l.level.toUpperCase().padEnd(5)} `
    + `${l.src === "printer" ? "printer" : "app"}${l.topic ? "/" + l.topic : ""}: ${l.message}`).join("\n");
}

function openLog() {
  const dlg = $("#log-dlg");
  if (!dlg.open) dlg.showModal();
  renderLog();
  refreshLog();
  clearInterval(logView.timer);
  logView.timer = setInterval(() => { if (!document.hidden) refreshLog(); }, 2000);
}

$("#log-dlg").addEventListener("close", () => clearInterval(logView.timer));
$("#log-close").addEventListener("click", () => $("#log-dlg").close());
for (const b of $$("[data-open-log]")) b.addEventListener("click", openLog);
for (const b of $$("#log-filter button")) b.addEventListener("click", () => {
  logView.filter = b.dataset.filter;
  for (const o of $$("#log-filter button")) o.setAttribute("aria-pressed", String(o === b));
  const body = $("#log-body");
  renderLog();
  body.scrollTop = body.scrollHeight;
});
$("#log-copy").addEventListener("click", async () => {
  const text = logText();
  // The clipboard API needs https or localhost; over plain http on the LAN
  // fall back to a hidden textarea.
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; } catch {
    const ta = el("textarea", { style: "position:fixed;opacity:0;top:0;left:0" });
    ta.value = text;
    $("#log-dlg").append(ta);
    ta.select();
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
  }
  // A toast would sit behind the open dialog: answer on the button itself.
  const btn = $("#log-copy");
  btn.textContent = ok ? `Copied ${logLines().length} lines ✓` : "Couldn't copy — use Download";
  setTimeout(() => { btn.textContent = "Copy"; }, 2000);
});
$("#log-download").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([logText() + "\n"], { type: "text/plain" }));
  const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-");
  const a = el("a", { href: url, download: `stickerbox-log-${stamp}.txt` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

const help = $("#help");
async function openHelp(doc = "user-guide") {
  let docs = [];
  try { docs = await api("/api/docs"); } catch { docs = [{ id: "user-guide", title: "User guide" }]; }
  const tabs = $("#help-tabs");
  tabs.replaceChildren(...docs.map((d) => el("button", { type: "button", "aria-pressed": String(d.id === doc), text: d.title, "data-doc": d.id, onclick: () => openHelp(d.id) })));
  $("#help-raw").href = `docs/${doc}.md`;
  const body = $("#help-body");
  body.textContent = "Loading…";
  if (!help.open) help.showModal();
  try {
    const d = await api(`/api/docs/${doc}`);
    body.innerHTML = d.html; // our own docs, rendered server-side from docs/*.md
    body.scrollTop = 0;
  } catch (e) { body.textContent = e.message; }
}
/* Links inside the docs never navigate the page: some browsers (Firefox,
 * phones) close the modal dialog when the URL changes under it. Section links
 * scroll within the docs, links to the other doc switch tabs, anything else
 * opens in a new tab. */
$("#help-body").addEventListener("click", (ev) => {
  const a = ev.target.closest("a[href]");
  if (!a) return;
  const href = a.getAttribute("href");
  ev.preventDefault();
  const m = href.match(/^(?:(?:\.?\/)?(?:docs\/)?([a-z-]+)\.md)?(?:#(.+))?$/);
  if (m && (m[1] || m[2])) {
    const go = () => {
      if (!m[2]) { $("#help-body").scrollTop = 0; return; }
      const target = document.getElementById(decodeURIComponent(m[2]));
      if (target && $("#help-body").contains(target)) target.scrollIntoView({ block: "start" });
    };
    const current = $("#help-tabs [aria-pressed='true']");
    if (m[1] && (!current || current.dataset.doc !== m[1])) openHelp(m[1]).then(go);
    else go();
    return;
  }
  window.open(a.href, "_blank", "noopener");
});
$("#help-btn").addEventListener("click", () => openHelp());
$("#help-close").addEventListener("click", () => help.close());
for (const b of $$("[data-doc]")) b.addEventListener("click", () => openHelp(b.dataset.doc));

/* ------------------------------------------------------------------ start */

async function start() {
  device.apply();
  if (!(await ensureLogin())) return;
  const saved = store.get("sb.current", null);
  await refreshStatus();
  const s = state.status || {};
  let size = (saved && saved.size) || s.loaded || state.sizes[0];
  if (saved && Array.isArray(saved.elements)) {
    state.elements = saved.elements;
    state.tplId = saved.tplId || null;
    state.tplName = saved.tplName || "";
  }
  lastSnap = snapshot();
  await setSize(size, { keepDirty: true });
  markDirty(!!(saved && saved.dirty));
  renderProps();
  renderLayers();
  if (document.fonts) document.fonts.ready.then(() => render());
  for (const f of ["SB Sans", "SB Serif", "SB Mono"]) {
    if (document.fonts) {
      document.fonts.load(`16px "${f}"`).then(() => render()).catch(() => {});
      document.fonts.load(`bold 16px "${f}"`).then(() => render()).catch(() => {});
    }
  }
  switchTab(store.get("sb.tab", "design"));
  setInterval(refreshStatus, 5000);
}
start();
