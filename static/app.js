"use strict";

const $ = (id) => document.getElementById(id);
const screens = ["home", "session", "debrief"];
let state = { sessionId: null, npcName: "", maxTurns: 0, selectedScenario: null };

function show(name) {
  screens.forEach((s) => $(`screen-${s}`).classList.toggle("hidden", s !== name));
}

const LLM_UI_TIMEOUT_MS = 60000;
const SLOW_HINT_MS = 10000;

/* UI-side timeout only (no server-side timeout, per spec scope).
   `timeoutMs` aborts the request; `onSlow` fires once after 10 s if the
   response has not arrived (progress feedback). */
async function api(path, opts = {}, { timeoutMs = 0, onSlow = null } = {}) {
  const ctrl = timeoutMs ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  const slowTimer = onSlow ? setTimeout(onSlow, SLOW_HINT_MS) : null;
  try {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      signal: ctrl ? ctrl.signal : undefined,
    });
    if (!res.ok) {
      let detail = res.statusText;
      try { detail = (await res.json()).detail || detail; } catch {}
      throw new Error(detail);
    }
    return res.json();
  } catch (e) {
    if (e.name === "AbortError") {
      const err = new Error("timeout");
      err.isTimeout = true;
      throw err;
    }
    throw e;
  } finally {
    if (timer) clearTimeout(timer);
    if (slowTimer) clearTimeout(slowTimer);
  }
}

/* ---------------- home ---------------- */

function briefingHTML(b) {
  let html = `<p><strong>Your role:</strong> ${esc(b.role)}</p>
    <p><strong>Objective:</strong> ${esc(b.objective)}</p>
    <p>${esc(b.context)}</p>`;
  for (const d of b.documents || []) {
    html += `<div class="doc"><h4>${esc(d.title)}</h4>${esc(d.content)}</div>`;
  }
  return html;
}

function esc(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

/* Minimal inline Markdown: escape HTML, then render *...* spans as <em>,
   including inside mixed-text paragraphs ("il répond *il croise les bras* et
   continue"). No pairing across newlines; lone asterisks stay literal. */
function mdInline(s) {
  return esc(s).replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
}

async function loadScenarios() {
  const list = await api("/api/scenarios");
  const cards = $("scenario-cards");
  cards.innerHTML = "";
  for (const sc of list) {
    const card = document.createElement("div");
    card.className = "card";
    card.innerHTML = `<span class="badge">${esc(sc.language)}</span><h3>${esc(sc.title)}</h3>
      <p>${esc(sc.briefing.role.slice(0, 110))}…</p>`;
    card.onclick = () => {
      state.selectedScenario = sc;
      $("modal-title").textContent = sc.title;
      $("modal-briefing").innerHTML = briefingHTML(sc.briefing);
      $("briefing-modal").classList.remove("hidden");
    };
    cards.appendChild(card);
  }
}

$("modal-cancel").onclick = () => $("briefing-modal").classList.add("hidden");

$("modal-start").onclick = async () => {
  const sc = state.selectedScenario;
  $("modal-start").disabled = true;
  try {
    const s = await api("/api/sessions", {
      method: "POST",
      body: JSON.stringify({ scenario_id: sc.id }),
    });
    state.sessionId = s.session_id;
    state.npcName = s.npc_name;
    state.maxTurns = s.max_turns;
    $("session-title").textContent = s.title;
    $("session-briefing").innerHTML = briefingHTML(s.briefing);
    $("chat").innerHTML = "";
    addMsg("system", `You are meeting ${s.npc_name}. Type your opening message.`);
    setTurn(0);
    $("briefing-modal").classList.add("hidden");
    $("session-error").classList.add("hidden");
    unlockSession();
    show("session");
    $("chat-input").focus();
  } catch (e) {
    alert(e.message);
  } finally {
    $("modal-start").disabled = false;
  }
};

/* ---------------- session ---------------- */

function setTurn(n) {
  $("turn-counter").textContent = `Turn ${n} / ${state.maxTurns}`;
}

function addMsg(kind, text, who) {
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  const body = who ? `${who}: ${text}` : text;
  if (kind === "npc") {
    div.innerHTML = mdInline(body); // nonverbal cues (*...*) as italics
  } else {
    div.textContent = body;
  }
  $("chat").appendChild(div);
  $("chat").scrollTop = $("chat").scrollHeight;
  return div;
}

$("chat-form").onsubmit = (ev) => {
  ev.preventDefault();
  const input = $("chat-input");
  const text = input.value.trim();
  if (!text || !state.sessionId || sessionLocked) return;
  input.value = "";
  addMsg("player", text);
  sendTurn(text);
};

async function sendTurn(text) {
  $("chat-send").disabled = true;
  $("session-error").classList.add("hidden");
  const pending = addMsg("system", `${state.npcName} is thinking…`);
  try {
    const r = await api(
      `/api/sessions/${state.sessionId}/turn`,
      { method: "POST", body: JSON.stringify({ message: text }) },
      {
        timeoutMs: LLM_UI_TIMEOUT_MS,
        onSlow: () => {
          pending.textContent = `${state.npcName} is still thinking — long replies can take a while…`;
        },
      }
    );
    pending.remove();
    addMsg("npc", r.npc_message);
    setTurn(r.turn);
    if (r.ended) {
      lockSession();
      addMsg("system", "The conversation has ended. Preparing debrief…");
      await openDebrief(); // never throws; retries itself on failure
      return;
    }
  } catch (e) {
    pending.remove();
    if (e.isTimeout) {
      const div = addMsg("system", `${state.npcName} is not responding — retry? `);
      const btn = document.createElement("button");
      btn.className = "btn-primary";
      btn.textContent = "Retry";
      btn.onclick = () => { div.remove(); sendTurn(text); };
      div.appendChild(btn);
    } else {
      $("session-error").textContent = e.message;
      $("session-error").classList.remove("hidden");
    }
  } finally {
    if (!sessionLocked) {
      $("chat-send").disabled = false;
      $("chat-input").focus();
    }
  }
}

let sessionLocked = false;

function lockSession() {
  sessionLocked = true;
  $("chat-send").disabled = true;
  $("chat-input").disabled = true;
}

function unlockSession() {
  sessionLocked = false;
  $("chat-send").disabled = false;
  $("chat-input").disabled = false;
}

/* Transition to debrief, guaranteed: on failure, offer a retry button
   instead of stranding the player on the session screen. */
async function openDebrief() {
  try {
    await showDebrief();
  } catch (e) {
    const div = addMsg("system", `Could not load the debrief (${e.message}). `);
    const btn = document.createElement("button");
    btn.className = "btn-primary";
    btn.textContent = "Retry debrief";
    btn.onclick = () => { div.remove(); openDebrief(); };
    div.appendChild(btn);
  }
}

/* ---------------- debrief ---------------- */

let chart = null;

async function showDebrief() {
  const d = await api(`/api/sessions/${state.sessionId}/debrief`, {}, {
    timeoutMs: LLM_UI_TIMEOUT_MS,
    onSlow: () => addMsg("system", "Still preparing the debrief (scoring + narrative)…"),
  });

  const outcomeLabel = { success: "Success", rupture: "Rupture", timeout: "Time ran out" }[d.outcome];
  $("debrief-outcome").innerHTML =
    `<div class="outcome-banner outcome-${d.outcome}">${outcomeLabel}</div><p>${mdInline(d.epilogue)}</p>`;

  const ind = $("debrief-indicators");
  ind.innerHTML = "";
  for (const i of d.indicators) {
    const pips = i.level ? "●".repeat(i.level) + "○".repeat(3 - i.level) : "—";
    ind.innerHTML += `<div class="indicator">
      <div><span class="level-pips">${pips}</span> <strong>${esc(i.label)}</strong>
      <small>(${esc(i.source)})</small></div>
      ${i.evidence ? `<p class="evidence">“${esc(i.evidence)}”</p>` : "<p class='evidence'>Not assessed.</p>"}
    </div>`;
  }

  // Chart rendering must never block the debrief transition
  // (e.g. Chart.js CDN unreachable offline).
  try {
    if (typeof Chart === "undefined") throw new Error("Chart.js not loaded");
    if (chart) chart.destroy();
    const turns = [0, ...d.state_curves.turns];
    const series = (name, color) => ({
      label: name,
      data: [d.initial_state[name], ...d.state_curves[name]],
      borderColor: color,
      tension: 0.25,
    });
    chart = new Chart($("state-chart"), {
      type: "line",
      data: {
        labels: turns,
        datasets: [
          series("trust", "#2b7e4c"),
          series("stress", "#c9a84c"),
          series("hostility", "#9c2018"),
        ],
      },
      options: { scales: { y: { min: 0, max: 100 } } },
    });
  } catch (e) {
    $("state-chart").insertAdjacentHTML(
      "beforebegin",
      `<p class="evidence">Chart unavailable (${esc(e.message)}). Raw curves are in the JSON export.</p>`
    );
  }

  const piv = $("debrief-pivotal");
  piv.innerHTML = "";
  for (const p of d.pivotal_moments) {
    piv.innerHTML += `<div class="pivot"><div class="who">Turn ${p.turn} — You:</div>
      <p>${esc(p.player)}</p><div class="who">${esc(state.npcName)}:</div><p>${mdInline(p.npc)}</p></div>`;
  }

  if (d.narrative) {
    $("debrief-narrative").textContent = d.narrative;
    $("debrief-narrative-block").classList.remove("hidden");
  } else {
    $("debrief-narrative-block").classList.add("hidden");
  }

  show("debrief");
}

$("export-btn").onclick = () => {
  window.location.href = `/api/sessions/${state.sessionId}/export`;
};

$("home-btn").onclick = () => {
  state.sessionId = null;
  show("home");
};

/* ---------------- boot ---------------- */

loadScenarios().catch((e) => {
  document.body.insertAdjacentHTML(
    "afterbegin",
    `<div class="error">Could not load scenarios: ${esc(e.message)}</div>`
  );
});
