/* =======================================================================
   app.js - plays the Control Tower mission on the page.

   How it works:
     1. Start button -> open a Server-Sent Events stream from /api/run
        (or /api/run?replay=1 in replay mode).
     2. Every event from the server goes into a QUEUE.
     3. Events play one at a time, in order. Each one runs its animation and
        only then lets the next one play, so the show stays easy to follow
        even when the model answers very fast.

   Sections:
     1. Settings            5. Caption bar
     2. Small helpers       6. Event handlers (one per event type)
     3. Scene setup         7. Agent shows (what each agent does on screen)
     4. Departures board    8. Start button + event stream
   ======================================================================= */


// ---------- 1. Settings ----------

const REPLAY = new URLSearchParams(location.search).get("replay") === "1";

// The page only works when server.py serves it (it needs /api/run).
// If someone double-clicks index.html instead, we send them to the right address.
const SERVER_URL = "http://localhost:8000/";
const SERVED_BY_SERVER = location.protocol === "http:" || location.protocol === "https:";

// All timings in milliseconds. Raise them to slow the whole show down.
// Tuned so the whole show runs in about 1 minute 50 seconds.
const TIMING = {
  introHold: 1100,     // after the opening line
  minWorking: 3000,    // an agent looks "busy" at least this long on screen
  typePerChar: 17,     // typewriter speed of the caption bar
  readBase: 1850,      // time to read a caption after it is typed...
  readPerChar: 27,     // ...plus this much per character
  flapStep: 55,        // one flap of a flip tile
  tileStagger: 20,     // delay between tiles in the same cell
  rowGap: 250,         // between rows when RADA fills the board
  handoff: 1100,       // short beat when JSON passes to the next agent
  celebrate: 10000,    // how long the finale party lasts
};

const AGENTS = {
  rada:   { name: "RADA",   role: "Radar station" },
  nimbus: { name: "NIMBUS", role: "Delay forecaster" },
  gatsby: { name: "GATSBY", role: "Gate desk" },
  echo:   { name: "ECHO",   role: "Announcer booth" },
};
const ORDER = ["rada", "nimbus", "gatsby", "echo"];

// What each agent says while it waits for the model.
const WORKING_LINES = {
  rada:   "Scanning the radar feed... these flight records are messy. Cleaning them up!",
  nimbus: "Reading the skies... checking the weather at every destination.",
  gatsby: "Checking the gate schedule... risky flights need a gate that is free.",
  echo:   "Warming up the microphone... writing announcements for the changed flights.",
};

// Board footer while each agent reports its result.
const DONE_NOTES = {
  rada:   "RADAR CONTACT: FLIGHTS COMING IN",
  nimbus: "FORECAST: CHECKING EACH FLIGHT",
  gatsby: "GATE DESK: REASSIGNING GATES",
  echo:   "ANNOUNCEMENTS ON AIR",
};

// Board columns and how many flip tiles each one has.
const COLUMNS = [
  { key: "flight",    label: "FLIGHT", width: 6 },
  { key: "to",        label: "TO",     width: 8 },
  { key: "departure", label: "TIME",   width: 5 },
  { key: "gate",      label: "GATE",   width: 2 },
  { key: "risk",      label: "RISK",   width: 3 },
  { key: "status",    label: "STATUS", width: 9 },
];
const FLAP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

// What we know so far (filled in as the agents report).
const mission = {
  threshold: 70,
  gates: ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8"],
  flights: [],
  predictions: [],
  changes: [],
  announcements: [],
  workingSince: {},
};


// ---------- 2. Small helpers ----------

const $ = (selector) => document.querySelector(selector);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const station = (agent) => document.getElementById(`station-${agent}`);
const key = (code) => String(code).toUpperCase().replace(/[^A-Z0-9]/g, ""); // "CA 214" -> "CA214"
const sentence = (text) => (/[.!?]$/.test(text.trim()) ? text.trim() : text.trim() + ".");
// ["A", "B", "C"] -> "A, B and C"
const joinNames = (names) => (names.length <= 1 ? names.join("")
  : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

function setState(agent, state, chipText) {
  const el = station(agent);
  el.dataset.state = state;
  if (chipText) el.querySelector(".chip").textContent = chipText;
}

function hop(agent) {
  const el = station(agent);
  el.classList.remove("hop");
  void el.offsetWidth; // restart the CSS animation
  el.classList.add("hop");
  setTimeout(() => el.classList.remove("hop"), 700);
}


// ---------- 3. Scene setup (stars, planes, gate map, stage size) ----------

// One plane drawing, used for every plane outside. The nose points right.
const PLANE_SVG = `
<svg viewBox="0 0 120 40">
  <path d="M14 18 L5 3 L16 3 L32 18 Z" fill="var(--tail, #2dd4bf)"/>
  <path d="M8 23 Q7 18 14 18 L96 18 Q112 18 117 24 Q112 29 98 29 L14 29 Q8 29 8 23 Z" fill="#e2e8f0"/>
  <path d="M46 25 L72 25 L57 37 L48 37 Z" fill="#94a3b8"/>
  <rect x="60" y="28" width="14" height="6" rx="3" fill="#64748b"/>
  <g fill="#38bdf8" opacity=".85">${[30, 37, 44, 51, 58, 65, 72, 79, 86, 93]
    .map((x) => `<circle cx="${x}" cy="22" r="1.4"/>`).join("")}</g>
  <path d="M104 20 Q111 20 113 23.5 L104 23.5 Z" fill="#0f172a"/>
  <circle cx="7" cy="5" r="1.8" fill="#f87171"><animate attributeName="opacity" values="1;0.1;1" dur="1.2s" repeatCount="indefinite"/></circle>
</svg>`;

function setupScene() {
  document.querySelectorAll(".plane").forEach((plane) => (plane.innerHTML = PLANE_SVG));

  const stars = $("#stars");
  for (let i = 0; i < 70; i++) {
    const star = document.createElement("i");
    star.style.left = `${Math.random() * 1280}px`;
    star.style.top = `${Math.random() * 70}px`;
    star.style.animationDelay = `${-Math.random() * 3}s`;
    star.style.opacity = (0.3 + Math.random() * 0.7).toFixed(2);
    stars.appendChild(star);
  }

  $("#cap-avatar").innerHTML = TOWER_ICON;
  drawGateMap();
  buildBoard(6);
  fitStage();
  window.addEventListener("resize", fitStage);

  if (REPLAY) {
    $("#mode-tag").textContent = "REPLAY MODE";
    $("#mode-tag").classList.add("replay");
  }
  if (!SERVED_BY_SERVER) showOpenThroughServer();
}

// Opened as a plain file? Then Start can't reach the agents: point to the server instead.
function showOpenThroughServer() {
  const url = SERVER_URL + (REPLAY ? "?replay=1" : "");
  $("#cap-text").textContent =
    `This page was opened as a file, so it can't reach the agents. ` +
    `Start the server (python server.py), then open ${url}`;
  const button = $("#start-btn");
  button.textContent = "OPEN APP ↗";
  button.onclick = () => (location.href = url);
}

// Scale the 1280x720 stage to fit the window (laptop or projector).
function fitStage() {
  const scale = Math.min(innerWidth / 1280, innerHeight / 720) * 0.98;
  $("#stage").style.transform = `translate(-50%, -50%) scale(${scale})`;
}

// GATSBY's little screen: one box per gate. Busy gates are amber, new ones green.
function drawGateMap() {
  const used = new Set(mission.flights.map((f) => f.gate));
  const moved = new Set(mission.changes.map((c) => c.new_gate));
  $("#gatsby-gates").innerHTML = mission.gates
    .map((g) => `<b class="${moved.has(g) ? "new" : used.has(g) ? "busy" : ""}">${g}</b>`)
    .join("");
}

// NIMBUS's little screen: one bar per flight, as tall as its risk score.
function drawRiskBars() {
  const bars = document.querySelectorAll("#nimbus-bars i");
  mission.predictions.slice(0, bars.length).forEach((p, i) => {
    bars[i].style.height = `${Math.max(8, p.risk_score)}%`;
    bars[i].classList.toggle("high", p.risk_score >= mission.threshold);
  });
}


// ---------- 4. Departures board (split-flap tiles) ----------

function buildBoard(rowCount) {
  $("#board-cols").innerHTML = COLUMNS
    .map((c) => `<span style="--n:${c.width}">${c.label}</span>`).join("");

  const rows = $("#board-rows");
  rows.innerHTML = "";
  for (let r = 0; r < rowCount; r++) {
    const row = document.createElement("div");
    row.className = "row";
    for (const col of COLUMNS) {
      const cell = document.createElement("div");
      cell.className = "cell";
      cell.dataset.col = col.key;
      cell.style.setProperty("--n", col.width);
      cell.innerHTML = '<span class="tile"><span class="ch"></span></span>'.repeat(col.width);
      row.appendChild(cell);
    }
    rows.appendChild(row);
  }
}

const rowEl = (index) => document.querySelectorAll("#board-rows .row")[index];
const cellEl = (index, col) => rowEl(index).querySelector(`[data-col="${col}"]`);
const rowOf = (flight) => mission.flights.findIndex((f) => key(f.flight) === key(flight));

// Flip one tile through a few random letters, then land on `ch`.
function flipTile(tile, ch) {
  const face = tile.firstChild;
  if (face.textContent === ch) return Promise.resolve();
  let flaps = 3 + Math.floor(Math.random() * 4);
  return new Promise((resolve) => {
    const timer = setInterval(() => {
      tile.classList.remove("flip");
      void tile.offsetWidth; // restart the flap animation
      tile.classList.add("flip");
      if (flaps-- > 0) {
        face.textContent = FLAP_CHARS[Math.floor(Math.random() * FLAP_CHARS.length)];
      } else {
        face.textContent = ch;
        clearInterval(timer);
        resolve();
      }
    }, TIMING.flapStep);
  });
}

// Flip a whole cell to new text (left-aligned, or right-aligned for numbers).
function flipCell(cell, text, alignRight = false) {
  const tiles = [...cell.querySelectorAll(".tile")];
  let value = String(text).toUpperCase().slice(0, tiles.length);
  value = alignRight ? value.padStart(tiles.length) : value.padEnd(tiles.length);
  return Promise.all(tiles.map((tile, i) =>
    sleep(i * TIMING.tileStagger).then(() => flipTile(tile, value[i] === " " ? "" : value[i]))));
}

function setNote(text, style = "") {
  const note = $("#board-note");
  note.textContent = text;
  note.className = style;
}

function statusText(p) {
  if (p.status !== "Delayed") return "ON TIME";
  if (!p.delay_minutes) return "DELAYED";
  const long = `DELAY ${p.delay_minutes}M`;
  return long.length <= 9 ? long : `DLY ${p.delay_minutes}M`;
}


// ---------- 5. Caption bar ----------

const TOWER_ICON = `
<svg class="tower" viewBox="0 0 40 40" width="40" height="40" fill="currentColor">
  <circle cx="20" cy="4" r="2.2" fill="#f87171"/>
  <path d="M12 8 H28 L25 17 H15 Z"/>
  <rect x="11" y="17" width="18" height="4" rx="1"/>
  <path d="M16 21 H24 L26 37 H14 Z" opacity=".7"/>
</svg>`;

let captionId = 0; // a newer caption stops an older one that is still typing

// Show `text` as said by `who` ("tower" or an agent), with a typewriter effect.
// Resolves when the audience has had time to read it.
async function say(who, text, { tag = "", talk = true, hold = true } = {}) {
  const id = ++captionId;
  const caption = $("#caption");
  caption.dataset.agent = who;
  $("#cap-name").textContent = who === "tower"
    ? "CONTROL TOWER"
    : `${AGENTS[who].name} · ${AGENTS[who].role.toUpperCase()}`;
  $("#cap-avatar").innerHTML = who === "tower"
    ? TOWER_ICON
    : station(who).querySelector(".bot").outerHTML;

  document.querySelectorAll(".station.talking").forEach((s) => s.classList.remove("talking"));
  if (talk && who !== "tower") station(who).classList.add("talking");

  const box = $("#cap-text");
  box.classList.toggle("long", text.length > 170); // smaller font so long lines still fit
  box.innerHTML = tag ? `<span class="tag">${tag}</span>` : "";
  const words = document.createElement("span");
  const cursor = document.createElement("i");
  cursor.className = "cursor";
  box.append(words, cursor);

  for (let i = 1; i <= text.length; i++) {
    if (id !== captionId) return; // a newer caption took over
    words.textContent = text.slice(0, i);
    await sleep(TIMING.typePerChar);
  }
  if (hold) await sleep(TIMING.readBase + text.length * TIMING.readPerChar);
  if (id === captionId && who !== "tower") station(who).classList.remove("talking");
}


// ---------- 6. Event handlers (one per event type from the server) ----------

async function onMissionStart(ev) {
  mission.threshold = ev.threshold ?? mission.threshold;
  if (ev.gates) mission.gates = ev.gates;
  drawGateMap();
  $("#board-rule").textContent = `RISK ≥ ${mission.threshold} → GATE CHANGE`;

  const tag = $("#mode-tag");
  if (ev.mode === "replay") {
    tag.textContent = `REPLAY · saved ${String(ev.saved_at || "").replace("T", " ").slice(0, 16)}`;
    tag.classList.add("replay");
  } else {
    tag.textContent = `LIVE · ${ev.model}`;
  }
  tag.title = tag.textContent;

  await say("tower",
    "Night shift is starting. Four agents, one relay: radar, forecast, gates, announcements. " +
    "Each agent hands its JSON to the next one.");
  await sleep(TIMING.introHold);
}

async function onAgentStart(ev) {
  const agent = ev.agent;
  mission.workingSince[agent] = performance.now();
  setState(agent, "working", "WORKING...");
  document.querySelector(`.progress-steps [data-step="${agent}"]`).classList.add("active");
  setNote(`${AGENTS[agent].name} IS WORKING...`, "live");
  await say(agent, WORKING_LINES[agent], { talk: false, hold: false });
}

async function onAgentDone(ev) {
  const agent = ev.agent;

  // Keep the "working" animation on screen for at least TIMING.minWorking.
  const busyFor = performance.now() - (mission.workingSince[agent] || 0);
  if (busyFor < TIMING.minWorking) await sleep(TIMING.minWorking - busyFor);

  const chip = { model: "DONE ✓", backup: "BACKUP DATA", skipped: "SKIPPED" }[ev.source] || "DONE";
  setState(agent, "done", chip);
  hop(agent);
  setNote(DONE_NOTES[agent], "live");

  if (ev.source === "backup") {
    station(agent).classList.add("backup");
    await say(agent,
      "The model's answer failed my checks twice, so I'm using my answer from the last saved run.",
      { tag: "BACKUP DATA" });
  }

  await SHOWS[agent](ev.result, ev);

  // Mark this step complete on the progress bar.
  const step = document.querySelector(`.progress-steps [data-step="${agent}"]`);
  step.classList.remove("active");
  step.classList.add("done");
  const percent = (ORDER.indexOf(agent) + 1) * 25;
  $("#progress-fill").style.width = `${percent}%`;
  $("#progress-pct").textContent = `${percent}%`;
  await sleep(TIMING.handoff);
}

async function onMissionComplete() {
  setNote("ALL FLIGHTS HANDLED ✓", "done");

  // Finale: plane takes off, crew celebrates, confetti.
  $("#takeoff-plane").classList.add("go");
  ORDER.forEach((agent) => setState(agent, "celebrate"));
  launchConfetti();

  const n = mission.flights.length;
  const g = mission.changes.length;
  const a = mission.announcements.length;
  await say("tower",
    `Mission complete! ${n} flights checked, ${g} gate${g === 1 ? "" : "s"} changed, ` +
    `${a} announcement${a === 1 ? "" : "s"} made. Great teamwork, crew!`, { hold: false });

  await sleep(TIMING.celebrate);
  ORDER.forEach((agent) => setState(agent, "done"));
  showRunAgain();
}

async function onError(ev) {
  setNote("MISSION STOPPED", "");
  ORDER.forEach((agent) => {
    if (station(agent).dataset.state === "working") setState(agent, "idle", "STOPPED");
  });
  // Replay only helps when the server works but the model doesn't.
  const tip = REPLAY || ev.connection ? "" : " Tip: add ?replay=1 to the address to play the saved run.";
  await say("tower", `Problem: ${ev.message}${tip}`, { hold: false });
  showRunAgain();
}

async function handle(ev) {
  if (ev.type === "mission_start") return onMissionStart(ev);
  if (ev.type === "agent_start") return onAgentStart(ev);
  if (ev.type === "agent_done") return onAgentDone(ev);
  if (ev.type === "mission_complete") return onMissionComplete(ev);
  if (ev.type === "error") return onError(ev);
}


// ---------- 7. Agent shows: what each agent does on screen with its JSON ----------

const SHOWS = {

  // RADA: put every clean flight on the board, status "--".
  async rada(result) {
    mission.flights = result.flights;
    buildBoard(Math.max(6, mission.flights.length));
    drawGateMap();

    const talking = say("rada",
      `Radar is clean! ${mission.flights.length} departures on the board. ` +
      "Their status is unknown for now, so I'm handing my JSON to NIMBUS.");

    for (const [i, f] of mission.flights.entries()) {
      rowEl(i).classList.add("active");
      await Promise.all([
        flipCell(cellEl(i, "flight"), f.flight),
        flipCell(cellEl(i, "to"), f.to),
        flipCell(cellEl(i, "departure"), f.departure),
        flipCell(cellEl(i, "gate"), f.gate),
        flipCell(cellEl(i, "risk"), "--", true),
        flipCell(cellEl(i, "status"), "--"),
      ]);
      rowEl(i).classList.remove("active");
      await sleep(TIMING.rowGap);
    }
    await talking;
  },

  // NIMBUS: flip each row's risk and status. Calm flights flip quickly;
  // NIMBUS only stops to read out the reason for the high-risk ones.
  async nimbus(result) {
    mission.predictions = result.predictions;
    const t = mission.threshold;

    for (const p of mission.predictions) {
      const i = rowOf(p.flight);
      if (i < 0) continue;
      const high = p.risk_score >= t;
      rowEl(i).classList.add("active");

      const risk = cellEl(i, "risk");
      const status = cellEl(i, "status");
      risk.classList.add(high ? "late" : p.risk_score >= 40 ? "mid" : "ok");
      status.classList.add(p.status === "Delayed" ? "late" : "ok");
      await Promise.all([flipCell(risk, p.risk_score, true), flipCell(status, statusText(p))]);

      if (high) {
        const to = mission.flights[i].to;
        await say("nimbus", `${p.flight} to ${to}: risk ${p.risk_score}. ${sentence(p.reason)}`,
          { tag: "HIGH RISK" });
      } else {
        await sleep(TIMING.rowGap);
      }
      rowEl(i).classList.remove("active");
    }
    drawRiskBars();

    // One summary line for everyone: the calm flights and the risky ones.
    const calm = mission.predictions.filter((p) => p.risk_score < t);
    const risky = mission.predictions.filter((p) => p.risk_score >= t);
    const city = (p) => (mission.flights[rowOf(p.flight)] || {}).to || p.flight;
    const calmPart = calm.length
      ? `${joinNames(calm.map(city))} look${calm.length === 1 ? "s" : ""} fine. `
      : "";
    await say("nimbus", risky.length
      ? calmPart + `${joinNames(risky.map((p) => p.flight))} ${risky.length === 1 ? "is" : "are"} ` +
        `at risk ${t} or higher. GATSBY, ${risky.length === 1 ? "it needs a new gate" : "they need new gates"}!`
      : `All ${calm.length} flights are under risk ${t}. Smooth skies, GATSBY can relax!`);
  },

  // GATSBY: flip the gate letters of the risky flights.
  async gatsby(result, ev) {
    mission.changes = result.gate_changes;
    if (ev.source === "skipped" || !mission.changes.length) {
      await say("gatsby", `No flight is at risk ${mission.threshold} or higher, so every gate stays the same.`);
      return;
    }

    for (const c of mission.changes) {
      const i = rowOf(c.flight);
      if (i < 0) continue;
      rowEl(i).classList.add("active");
      const gate = cellEl(i, "gate");
      gate.classList.add("changed");
      await flipCell(gate, c.new_gate);
      await say("gatsby", `${c.flight}: gate ${c.old_gate} → ${c.new_gate}. ${sentence(c.why)}`,
        { tag: "GATE CHANGE" });
      rowEl(i).classList.remove("active");
    }
    drawGateMap();

    const n = mission.changes.length;
    await say("gatsby", `${n} gate change${n === 1 ? "" : "s"}, and no two flights share a gate. ` +
      "ECHO, please tell the passengers!");
  },

  // ECHO: read each announcement as a caption, one at a time.
  async echo(result, ev) {
    mission.announcements = result.announcements;
    if (ev.source === "skipped" || !mission.announcements.length) {
      await say("echo", "No gate changes tonight, so there is nothing to announce. A quiet shift!");
      return;
    }
    for (const a of mission.announcements) {
      const i = rowOf(a.flight);
      if (i >= 0) rowEl(i).classList.add("active");
      await say("echo", a.text, { tag: "ANNOUNCEMENT" });
      if (i >= 0) rowEl(i).classList.remove("active");
    }
  },
};

function launchConfetti() {
  const colors = ["#2dd4bf", "#a78bfa", "#fbbf24", "#f472b6", "#4ade80", "#ffd166"];
  const box = $("#confetti");
  for (let i = 0; i < 110; i++) {
    const bit = document.createElement("i");
    bit.style.left = `${Math.random() * 1280}px`;
    bit.style.background = colors[i % colors.length];
    bit.style.animationDuration = `${3 + Math.random() * 3}s`;
    bit.style.animationDelay = `${Math.random() * 2.5}s`;
    bit.style.setProperty("--dx", `${(Math.random() - 0.5) * 200}px`);
    bit.style.setProperty("--spin", `${Math.round((Math.random() - 0.5) * 1440)}deg`);
    box.appendChild(bit);
  }
  setTimeout(() => (box.innerHTML = ""), 9000);
}


// ---------- 8. Start button + event stream ----------

const queue = [];
let playing = false;

// Add an event to the queue, and start playing if nothing is playing.
function enqueue(ev) {
  queue.push(ev);
  if (!playing) playQueue();
}

async function playQueue() {
  playing = true;
  while (queue.length) {
    const ev = queue.shift();
    try {
      await handle(ev);
    } catch (error) {
      console.error("Could not play event", ev, error);
    }
  }
  playing = false;
}

function startMission() {
  const button = $("#start-btn");
  button.disabled = true;
  button.textContent = REPLAY ? "REPLAYING..." : "RUNNING...";

  let finished = false;
  let received = 0; // how many events arrived (0 = we never reached the server)
  const source = new EventSource(REPLAY ? "/api/run?replay=1" : "/api/run");

  source.onmessage = (message) => {
    received += 1;
    const ev = JSON.parse(message.data);
    console.log("event", ev); // handy for showing the raw JSON in DevTools
    if (ev.type === "mission_complete" || ev.type === "error") {
      finished = true;
      source.close(); // otherwise the browser would reconnect and start a new run
    }
    enqueue(ev);
  };

  source.onerror = () => {
    if (finished) return;
    finished = true;
    source.close();
    const message = received === 0
      ? `I can't reach the server. Start it in a terminal with "python server.py", then open ${SERVER_URL}`
      : "The connection to the server dropped in the middle of the run. Check the terminal running server.py.";
    enqueue({ type: "error", message, connection: true });
  };
}

function showRunAgain() {
  const button = $("#start-btn");
  button.textContent = "↻ RUN AGAIN";
  button.disabled = false;
  button.onclick = () => location.reload();
}

$("#start-btn").onclick = startMission;
setupScene();
