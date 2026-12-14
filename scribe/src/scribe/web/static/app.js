// Session Scribe web UI. Plain JavaScript, no build step, no external scripts.
// Every piece of dynamic text is inserted with textContent (via h()), never as
// raw HTML, except the recap/transcript HTML which the server sanitises.
"use strict";

// ---------- helpers ---------------------------------------------------------
const $ = (sel) => document.querySelector(sel);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "content-type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.problem || data.detail || `Request failed (${res.status})`);
    err.fix = data.fix;
    throw err;
  }
  return data;
}

let toastTimer;
function toast(message, fix, ok = false) {
  const t = $("#toast");
  t.replaceChildren(h("div", {}, message), fix ? h("div", { class: "fix" }, "How to fix it: " + fix) : null);
  t.className = "toast" + (ok ? " ok" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), ok ? 3500 : 12000);
}
const showError = (e) => toast(e.message, e.fix);

const clock = (ms) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60].map((n) => String(n).padStart(2, "0")).join(":");
};
const niceDate = (iso) =>
  new Date(iso).toLocaleDateString(undefined, { weekday: "short", year: "numeric", month: "short", day: "numeric" });

// ---------- navigation -------------------------------------------------------
let currentView = "record";
function show(view) {
  currentView = view;
  const hash = view === "sessions" && openSessionId ? `#sessions/${encodeURIComponent(openSessionId)}` : `#${view}`;
  if (location.hash !== hash) history.replaceState(null, "", hash);
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("hidden", v.id !== "view-" + view));
  refresh();
}
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));

function refresh() {
  if (currentView === "record") loadRecord();
  if (currentView === "sessions") openSessionId ? loadSessionDetail(openSessionId) : loadSessions();
  if (currentView === "campaigns") loadCampaigns();
  if (currentView === "setup") loadSetup();
}

// ---------- record ------------------------------------------------------------
let campaignsCache = [];
let liveRecording = null;

async function loadRecord() {
  try {
    const [{ campaigns }, rec] = await Promise.all([api("GET", "/api/campaigns"), api("GET", "/api/recordings")]);
    campaignsCache = campaigns;
    liveRecording = rec.recordings?.[0] || null;
    if (rec.recorder_error) {
      $("#campaign-cards").replaceChildren(
        h("div", { class: "alert fail" }, rec.recorder_error.problem, h("div", { class: "hint" }, rec.recorder_error.fix || "")),
      );
      $("#record-idle").classList.remove("hidden");
      $("#record-live").classList.add("hidden");
      return;
    }
    renderRecord();
  } catch (e) {
    showError(e);
  }
}

function renderRecord() {
  const live = liveRecording;
  $("#record-idle").classList.toggle("hidden", !!live);
  $("#record-live").classList.toggle("hidden", !live);
  if (live) {
    $("#live-title").textContent = live.campaignName;
    $("#live-channel").textContent = "🔊 " + live.voiceChannel;
    liveStartedAt = Date.now() - live.elapsedMs;
    $("#live-recording").replaceChildren(
      ...(live.recording.length
        ? live.recording.map((p) => h("li", {}, p.name, h("span", { class: "n" }, `${p.utterances} lines`)))
        : [h("li", {}, "Waiting for someone who opted in to speak…")]),
    );
    const why = { not_opted_in: "hasn't opted in", excluded: "excluded", bot: "bot", opted_out: "opted out" };
    $("#live-skipped").replaceChildren(
      ...(live.notRecording.length
        ? live.notRecording.map((p) => h("li", {}, p.name, h("span", { class: "n" }, why[p.reason] || p.reason)))
        : [h("li", {}, "Everyone here is being recorded")]),
    );
    return;
  }
  const cards = campaignsCache.map((c) => {
    const ready = !!c.discord?.guild_id;
    return h(
      "button",
      {
        class: "card record" + (ready ? "" : " disabled"),
        onclick: () => (ready ? startRecording(c) : toast(`${c.name} has no Discord server set.`, "Open Campaigns and pick its server.")),
      },
      h("div", {}, h("div", { class: "title" }, c.name), h("div", { class: "muted" }, `${c.players.length} players`)),
      h("div", { class: "go" }, "● Start recording"),
    );
  });
  $("#campaign-cards").replaceChildren(
    ...(cards.length
      ? cards
      : [h("button", { class: "card", onclick: () => { show("campaigns"); openCampaignForm(); } },
          h("div", { class: "title" }, "＋ Create your first campaign"),
          h("div", { class: "muted" }, "Tell Scribe who's at the table and which characters they play."))]),
  );
}

async function startRecording(c) {
  toast(`Joining voice for ${c.name}…`, null, true);
  try {
    const { recording } = await api("POST", "/api/recordings/start", { campaign: c.slug });
    liveRecording = recording;
    renderRecord();
    toast("Recording started. An announcement was posted in Discord.", null, true);
  } catch (e) {
    showError(e);
  }
}

$("#btn-stop").addEventListener("click", async () => {
  if (!liveRecording || !confirm("Stop recording? The transcript and recap will start automatically.")) return;
  try {
    const { session } = await api("POST", "/api/recordings/stop", { guildId: liveRecording.guildId });
    liveRecording = null;
    toast("Saved! Processing has started.", null, true);
    openSessionId = session.id;
    show("sessions");
  } catch (e) {
    showError(e);
  }
});

let liveStartedAt = 0;
setInterval(() => {
  if (liveRecording) $("#live-timer").textContent = clock(Date.now() - liveStartedAt);
}, 1000);

// ---------- sessions -----------------------------------------------------------
let openSessionId = null;
let openDoc = "recap";
let detailSettled = false; // stop polling a session once it's finished

function statusPill(s) {
  const st = s.status.stage;
  if (st === "done") return h("span", { class: "pill done" }, "✓ Ready");
  if (st === "failed") return h("span", { class: "pill failed" }, "⚠ Needs attention");
  if (s.state === "recording") return h("span", { class: "pill working" }, "● Recording");
  const label = { waiting: "Queued", transcribing: "Transcribing", recapping: "Writing recap", uploading: "Saving" }[st] || st;
  return h("span", { class: "pill working" }, "⏳ " + label);
}

async function loadSessions() {
  $("#session-detail").classList.add("hidden");
  $("#session-list").classList.remove("hidden");
  try {
    const { sessions } = await api("GET", "/api/sessions");
    const names = Object.fromEntries(campaignsCache.map((c) => [c.slug, c.name]));
    $("#session-list").replaceChildren(
      h("h2", {}, "Sessions"),
      ...(sessions.length
        ? sessions.map((s) =>
            h("div", { class: "session", onclick: () => { openSessionId = s.id; loadSessionDetail(s.id); } },
              h("div", {},
                h("div", { class: "t" }, `${names[s.campaign] || s.campaign} · Session ${s.session_number ?? "?"}${s.title ? ": " + s.title : ""}`),
                h("div", { class: "muted" }, niceDate(s.started_at) + " · " + Object.values(s.participants).join(", ")),
                s.tldr ? h("div", { class: "hint" }, s.tldr) : null),
              h("div", { class: "session-side" },
                h("div", {}, statusPill(s),
                  ["transcribing", "recapping", "uploading"].includes(s.status.stage)
                    ? h("div", { class: "progress" }, h("div", { style: `width:${Math.round(s.status.progress * 100)}%` }))
                    : null),
                // Same rules as the detail page: no delete while recording or processing.
                !s.busy && s.state !== "recording"
                  ? h("button", {
                      class: "icon-btn",
                      title: "Delete this session",
                      "aria-label": "Delete this session",
                      onclick: (e) => { e.stopPropagation(); confirmDelete(s, names[s.campaign] || s.campaign); },
                    }, "🗑")
                  : null)),
          )
        : [h("p", { class: "muted" }, "No sessions yet. Record one from the Record tab or with /scribe start in Discord.")]),
    );
  } catch (e) {
    showError(e);
  }
}

async function loadSessionDetail(id) {
  history.replaceState(null, "", `#sessions/${encodeURIComponent(id)}`);
  $("#session-list").classList.add("hidden");
  $("#session-detail").classList.remove("hidden");
  try {
    const s = await api("GET", `/api/sessions/${encodeURIComponent(id)}`);
    const name = campaignsCache.find((c) => c.slug === s.campaign)?.name || s.campaign;
    $("#detail-title").textContent = `${name} · Session ${s.session_number ?? "?"}${s.title ? ": " + s.title : ""}`;
    $("#detail-sub").textContent = niceDate(s.started_at) + (s.interrupted ? " · recording was interrupted" : "");

    const actions = [];
    for (const f of s.files) actions.push(h("a", { class: "btn", href: `/api/sessions/${encodeURIComponent(id)}/files/${f}` }, "⬇ " + f));
    if (s.status.outputs?.drive) actions.push(h("a", { class: "btn", href: s.status.outputs.drive, target: "_blank", rel: "noopener" }, "📁 Open in Drive"));
    if (!s.busy && s.state !== "recording") {
      actions.push(h("button", { class: "btn", onclick: () => reprocess(id, false) }, "↻ Process again"));
      if (s.files.includes("recap.md")) actions.push(h("button", { class: "btn", onclick: () => reprocess(id, true) }, "✎ Rewrite recap"));
      actions.push(h("button", { class: "btn danger", onclick: () => confirmDelete(s, name) }, "🗑 Delete"));
    }
    $("#detail-actions").replaceChildren(...actions);

    const st = s.status;
    detailSettled = st.stage === "done" || st.stage === "failed";
    $("#detail-status").replaceChildren(
      st.stage === "failed"
        ? h("div", { class: "alert fail" }, h("b", {}, st.error?.problem || st.message), st.error?.fix ? h("div", { class: "hint" }, "How to fix it: " + st.error.fix) : null)
        : st.stage !== "done" && s.state !== "recording"
          ? h("div", { class: "alert info" }, st.message || "Waiting to be processed…",
              h("div", { class: "progress", style: "width:100%" }, h("div", { style: `width:${Math.round(st.progress * 100)}%` })))
          : "",
    );

    const html = openDoc === "recap" ? s.recap_html : s.transcript_html;
    const doc = $("#detail-doc");
    if (html) doc.innerHTML = html; // sanitised server-side (raw HTML escaped before Markdown)
    else doc.replaceChildren(h("p", { class: "muted" }, openDoc === "recap" ? "The recap isn't ready yet." : "The transcript isn't ready yet."));
  } catch (e) {
    showError(e);
  }
}

async function reprocess(id, redoRecap) {
  try {
    await api("POST", `/api/sessions/${encodeURIComponent(id)}/process?redo_recap=${redoRecap}`);
    toast(redoRecap ? "Claude is rewriting the recap…" : "Processing again. Finished steps are reused.", null, true);
    loadSessionDetail(id);
  } catch (e) {
    showError(e);
  }
}

function confirmDelete(s, campaignName) {
  const dlg = $("#delete-dialog");
  $("#delete-what").textContent = `${campaignName} · Session ${s.session_number ?? "?"}${s.title ? ": " + s.title : ""} (${niceDate(s.started_at)})`;
  // Only offer the Drive option when this session was actually copied to Drive.
  const inDrive = Boolean(s.status.outputs?.drive || s.status.outputs?.drive_folder);
  $("#delete-drive-row").classList.toggle("hidden", !inDrive);
  $("#delete-drive").checked = false; // keeping the Drive copy is the safe default
  dlg.returnValue = "";
  dlg.onclose = async () => {
    if (dlg.returnValue !== "delete") return;
    const drive = inDrive && $("#delete-drive").checked;
    try {
      await api("DELETE", `/api/sessions/${encodeURIComponent(s.id)}?include_drive=${drive}`);
      toast(drive ? "Session deleted here and moved to Drive's Trash." : "Session deleted.", null, true);
      openSessionId = null;
      history.replaceState(null, "", "#sessions");
      loadSessions();
    } catch (e) {
      showError(e);
    }
  };
  dlg.showModal();
}

$("#btn-back").addEventListener("click", () => {
  openSessionId = null;
  history.replaceState(null, "", "#sessions");
  loadSessions();
});
document.querySelectorAll(".subtab").forEach((b) =>
  b.addEventListener("click", () => {
    openDoc = b.dataset.doc;
    document.querySelectorAll(".subtab").forEach((x) => x.classList.toggle("active", x === b));
    loadSessionDetail(openSessionId);
  }),
);

// ---------- campaigns ----------------------------------------------------------
let editingSlug = null;
let guildsCache = [];

async function loadCampaigns() {
  try {
    const { campaigns } = await api("GET", "/api/campaigns");
    campaignsCache = campaigns;
    $("#campaign-list").replaceChildren(
      ...campaigns.map((c) =>
        h("button", { class: "card", onclick: () => openCampaignForm(c.slug) },
          h("div", { class: "title" }, c.name),
          h("div", { class: "muted" }, c.players.map((p) => `${p.name} → ${p.character || "?"}`).join(", ") || "No players yet")),
      ),
    );
  } catch (e) {
    showError(e);
  }
}

function playerRow(p = {}) {
  return h("tr", {},
    h("td", {}, h("input", { name: "p_name", value: p.name || "", placeholder: "Sam" })),
    h("td", {}, h("input", { name: "p_character", value: p.character || "", placeholder: "Ireena" })),
    h("td", {}, h("input", { name: "p_id", value: p.discord_id || "", inputmode: "numeric", placeholder: "Discord ID" })),
    h("td", {}, h("button", { type: "button", class: "btn", title: "Remove", onclick: (e) => e.target.closest("tr").remove() }, "✕")),
  );
}

async function loadGuilds(selectedGuild, selectedVoice) {
  const gSel = $("#campaign-form [name=guild_id]");
  const vSel = $("#campaign-form [name=voice_channel_id]");
  try {
    guildsCache = (await api("GET", "/api/discord/guilds")).guilds || [];
  } catch {
    guildsCache = [];
  }
  const keep = selectedGuild && !guildsCache.some((g) => g.id === selectedGuild);
  gSel.replaceChildren(
    h("option", { value: "" }, guildsCache.length ? "Choose…" : "Start the bot to list servers"),
    ...guildsCache.map((g) => h("option", { value: g.id, selected: g.id === selectedGuild }, g.name)),
    keep ? h("option", { value: selectedGuild, selected: true }, `Server ${selectedGuild}`) : null,
  );
  const fillVoice = () => {
    const g = guildsCache.find((x) => x.id === gSel.value);
    vSel.replaceChildren(
      h("option", { value: "" }, "The one the DM is in"),
      ...(g?.voiceChannels || []).map((c) => h("option", { value: c.id, selected: c.id === selectedVoice }, "🔊 " + c.name)),
    );
    if (selectedVoice && !g?.voiceChannels?.some((c) => c.id === selectedVoice)) {
      vSel.append(h("option", { value: selectedVoice, selected: true }, `Channel ${selectedVoice}`));
    }
    // One-click "add people who are in voice right now".
    const helper = $("#voice-helper");
    const inVoice = g?.voiceMembers || [];
    helper.replaceChildren(
      ...(inVoice.length
        ? ["In voice now: ", ...inVoice.map((m) => h("button", { type: "button", class: "btn", onclick: () => addFromVoice(m) }, "＋ " + m.name))]
        : ["Tip: if your players are in a voice channel right now, they'll show up here for one-click adding."]),
    );
  };
  gSel.onchange = fillVoice;
  fillVoice();
}

function addFromVoice(m) {
  const body = $("#players-body");
  if ([...body.querySelectorAll("[name=p_id]")].some((i) => i.value === m.id)) return;
  body.append(playerRow({ name: m.name, discord_id: m.id }));
}

async function openCampaignForm(slug = null) {
  editingSlug = slug;
  const form = $("#campaign-form");
  form.reset();
  $("#players-body").replaceChildren();
  $("#campaign-memory").classList.add("hidden");
  let c = { discord: {}, dm: {}, players: [], vocabulary: [], excluded: [], language: "en" };
  if (slug) {
    try {
      c = await api("GET", `/api/campaigns/${encodeURIComponent(slug)}`);
    } catch (e) {
      return showError(e);
    }
  }
  $("#campaign-form-title").textContent = slug ? `Edit ${c.name}` : "New campaign";
  form.name.value = c.name || "";
  form.dm_name.value = c.dm?.name || "";
  form.dm_id.value = c.dm?.discord_id || "";
  form.vocabulary.value = (c.vocabulary || []).join(", ");
  form.excluded.value = (c.excluded || []).join(", ");
  form.language.value = c.language || "en";
  (c.players.length ? c.players : [{}]).forEach((p) => $("#players-body").append(playerRow(p)));
  form.classList.remove("hidden");
  if (c.memory_html) {
    const mem = $("#campaign-memory");
    mem.innerHTML = c.memory_html; // sanitised server-side
    mem.classList.remove("hidden");
  }
  loadGuilds(c.discord?.guild_id, c.discord?.voice_channel_id);
  form.scrollIntoView({ behavior: "smooth" });
}

$("#btn-new-campaign").addEventListener("click", () => openCampaignForm());
$("#btn-add-player").addEventListener("click", () => $("#players-body").append(playerRow()));
$("#btn-cancel-campaign").addEventListener("click", () => $("#campaign-form").classList.add("hidden"));

$("#campaign-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
  const players = [...$("#players-body").querySelectorAll("tr")]
    .map((tr) => ({
      name: tr.querySelector("[name=p_name]").value.trim(),
      character: tr.querySelector("[name=p_character]").value.trim() || null,
      discord_id: tr.querySelector("[name=p_id]").value.trim(),
    }))
    .filter((p) => p.name || p.discord_id);
  const body = {
    name: f.name.value.trim(),
    discord: { guild_id: f.guild_id.value || null, voice_channel_id: f.voice_channel_id.value || null },
    dm: { name: f.dm_name.value.trim() || "DM", discord_id: f.dm_id.value.trim() || null },
    players,
    vocabulary: list(f.vocabulary.value),
    excluded: list(f.excluded.value),
    language: f.language.value.trim() || null,
  };
  try {
    await api(editingSlug ? "PUT" : "POST", editingSlug ? `/api/campaigns/${encodeURIComponent(editingSlug)}` : "/api/campaigns", body);
    toast("Campaign saved.", null, true);
    f.classList.add("hidden");
    loadCampaigns();
  } catch (e) {
    showError(e);
  }
});

// ---------- setup -------------------------------------------------------------
async function loadSetup() {
  try {
    const { checks, version } = await api("GET", "/api/setup");
    $("#version").textContent = "Version " + version;
    $("#checks").replaceChildren(
      ...checks.map((c) =>
        h("li", { class: c.level },
          h("b", {}, { ok: "✓ ", warn: "• ", fail: "✗ " }[c.level] + c.name + ": "), c.message,
          c.fix ? h("div", { class: "fix" }, "How to fix it: " + c.fix) : null),
      ),
    );
    $("#setup-badge").classList.toggle("hidden", !checks.some((c) => c.level === "fail"));
  } catch (e) {
    showError(e);
  }
}

// ---------- start ---------------------------------------------------------------
// Poll every few seconds so recordings and processing progress stay live.
setInterval(() => {
  if (currentView === "record") loadRecord();
  if (currentView === "sessions") {
    if (!openSessionId) loadSessions();
    else if (!detailSettled) loadSessionDetail(openSessionId);
  }
}, 4000);
// Deep links: #sessions/<id>, #campaigns, #setup ...
const [hashView, hashId] = location.hash.slice(1).split("/");
if (hashId) openSessionId = decodeURIComponent(hashId);
loadSetup();
api("GET", "/api/campaigns").then((r) => { campaignsCache = r.campaigns; }).catch(() => {});
show(["record", "sessions", "campaigns", "setup"].includes(hashView) ? hashView : "record");
if (hashView === "campaigns" && hashId) openCampaignForm(hashId === "new" ? null : decodeURIComponent(hashId));
