"""The one page the remote-start server serves (app/remote/server.py). Everything is inline: the page loads nothing
from the internet. Text from the app is always put in with textContent, never as HTML. The reports are shown in a
frame of the same server (/report/<name>, opened with the cookie the code gives)."""

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DetailsBench: remote</title>
<style>
/* the PC's look (plan 4.5 = 4.3's design, app/ui/look.py): Details Tech tokens, dark first, light by the phone's setting */
:root { --bg:#0F1114; --card:#1A1D22; --text:#F2F0EB; --muted:#9BA1A9; --line:#2A2F36; --field:#22262C;
        --amber:#FFA51F; --steel:#7FA7C9; --accent:#5BB974; --accent-soft:#1d3320; --stop:#E5484D; --warn:#FFA51F;
        --warn-soft:#33270f; --run:#FFA51F; }
@media (prefers-color-scheme: light) {
  :root { --bg:#F3F4F6; --card:#FFFFFF; --text:#1F2328; --muted:#6E7781; --line:#D8DCE1; --field:#F6F8FA;
          --steel:#3E6E99; --accent:#2E7D32; --accent-soft:#e8f5e9; --stop:#C62828; --warn:#b26a00; --warn-soft:#fff4e0; }
}
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 "IBM Plex Sans", "Segoe UI", system-ui, sans-serif; }
.mono, #barText, #elapsed, #left, .ptest .count { font-family:"IBM Plex Mono", Consolas, monospace; }
main { max-width:760px; margin:0 auto; padding:16px; }
header { display:flex; align-items:center; justify-content:space-between; gap:8px; margin:4px 0 14px; }
h1 { font-size:22px; margin:0; font-weight:600; }
h1::after { content:''; display:block; width:28px; height:3px; background:var(--amber); margin-top:4px; border-radius:2px; }
h2 { font-size:13px; margin:0 0 10px; color:var(--muted); font-weight:600; letter-spacing:.08em; text-transform:uppercase; }
section { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px; margin-bottom:12px; }
.muted { color:var(--muted); font-size:13px; }
.hidden { display:none !important; }
.shutdown { color:var(--stop); font-weight:600; font-size:1.1em; }
.winq { border:2px solid var(--stop); border-radius:12px; padding:12px; margin:12px 0; }
input[type=text], input[type=number], select { font:inherit; padding:8px; border:1px solid var(--line);
  border-radius:6px; background:var(--field); color:var(--text); width:100%; }
button, .btn { font:inherit; padding:9px 14px; border-radius:6px; border:1px solid var(--line); background:var(--field);
  color:var(--text); cursor:pointer; text-decoration:none; display:inline-block; }
button.go { background:var(--amber); border-color:var(--amber); color:#111111; font-weight:600; }
button.stop { background:var(--stop); border-color:var(--stop); color:#fff; font-weight:600; }
button:disabled { opacity:.45; cursor:default; }
.row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
.grid { display:grid; grid-template-columns:repeat(3, 1fr); gap:8px; }
.grid label { font-size:13px; color:var(--muted); }
.pill { font-size:12px; font-weight:600; padding:2px 10px; border-radius:10px; color:var(--muted); border:1px solid var(--line); }
.pill.on { color:#111111; background:var(--amber); border-color:var(--amber); }
.big { font-size:18px; font-weight:600; overflow-wrap:anywhere; }
.bar { position:relative; height:22px; background:var(--line); border-radius:11px; overflow:hidden; margin:10px 0 6px; }
.bar div { height:100%; width:0; background:var(--amber); transition:width .6s; }
.bar span { position:absolute; inset:0; text-align:center; font-size:12px; font-weight:700; line-height:22px;
  color:#fff; text-shadow:0 0 3px #000, 0 0 2px #000; }
.times { display:flex; gap:16px; flex-wrap:wrap; }
.plan { margin-top:10px; border-top:1px solid var(--line); }
.ptest { display:grid; grid-template-columns:auto 1fr auto; gap:4px 10px; align-items:center; padding:8px 0;
  border-bottom:1px solid var(--line); }
.ptest:last-child { border-bottom:0; }
.dot { width:12px; height:12px; border-radius:50%; background:var(--line); }
.dot.running { background:var(--accent); animation:blink 1s step-end infinite; }   /* green, blinking (owner) */
@keyframes blink { 50% { opacity:.15; } }
.dot.done { background:var(--accent); }
.dot.failed { background:var(--stop); }
.dot.skipped { background:var(--muted); }
.dot.waiting, .dot.queued { background:var(--warn); }   /* in line: amber, as on the PC */
.dot.ok { background:var(--accent); } .dot.again { background:var(--stop); } .dot.stopped { background:var(--muted); }
.game { margin:12px 0 2px; font-weight:600; overflow-wrap:anywhere; }
.lrow { display:grid; grid-template-columns:auto 1fr auto; gap:4px 10px; align-items:center; padding:7px 8px;
  border-radius:6px; overflow-wrap:anywhere; }
.lrow.now { background:var(--line); font-weight:600; }
.lrow .act { margin:0; padding:3px 10px; font-size:13px; }
.ptest .act { margin:0 0 0 8px; padding:3px 10px; font-size:13px; }
.ptest .scores { grid-column:2 / 4; font-size:13px; color:var(--muted); overflow-wrap:anywhere; }
.ptest .play { font-weight:600; }
.ptest .play.ok { color:var(--steel); } .ptest .play.care { color:var(--warn); } .ptest .play.bad { color:var(--stop); }
.ptest .count { font-size:13px; color:var(--muted); white-space:nowrap; }
.tabs button.on { background:var(--amber); border-color:var(--amber); color:#111111; font-weight:600; }
.tabs button { flex:1; }
#gameBox .grid { grid-template-columns:repeat(2, 1fr); }
.group { margin-top:12px; font-weight:700; font-size:13px; text-transform:uppercase; letter-spacing:.04em;
  color:var(--muted); }
.item { padding:8px 0; border-bottom:1px solid var(--line); }
.item:last-child { border-bottom:0; }
.test { display:flex; gap:10px; align-items:flex-start; }
.item > .act { margin-left:28px; }
.test input { margin-top:4px; width:18px; height:18px; flex:none; }
.test small { color:var(--muted); display:block; }
.test.off { opacity:.55; }
.test .why { color:var(--muted); font-size:12px; display:block; }
.test .warn { color:var(--warn); background:var(--warn-soft); font-size:12px; display:block; border-radius:6px;
  padding:3px 6px; margin-top:3px; }
dl { display:grid; grid-template-columns:max-content 1fr; gap:4px 12px; margin:8px 0 0; }
dt { color:var(--muted); }
dd { margin:0; overflow-wrap:anywhere; }
details summary { cursor:pointer; font-weight:600; }
.preset { margin-top:12px; border:1px solid var(--line); border-radius:8px; padding:10px 12px; background:var(--field); }
.preset summary { list-style:none; display:grid; grid-template-columns:1fr auto; gap:2px 10px; align-items:center; }
.preset summary::-webkit-details-marker { display:none; }
.preset .ph { font-size:13px; color:var(--muted); font-weight:600; letter-spacing:.08em; text-transform:uppercase; }
.preset .psum { grid-column:1; font-weight:400; overflow-wrap:anywhere; }
.preset .pchange { grid-column:2; grid-row:1 / 3; color:var(--amber); font-size:14px; }
.preset[open] .pchange::after { content:" ▴"; } .preset:not([open]) .pchange::after { content:" ▾"; }
.preset[open] summary { margin-bottom:10px; }
.gset { display:flex; justify-content:space-between; align-items:center; gap:10px; }
.gset span { overflow-wrap:anywhere; } .gset + .gset { margin-top:8px; } .gset .act { margin:0; flex:none; }
.error { color:var(--stop); }
.ok { color:var(--accent); }
iframe { width:100%; height:70vh; border:1px solid var(--line); border-radius:8px; background:#fff; margin-top:10px; }
a { color:var(--steel); }
input[type=checkbox] { accent-color:var(--amber); }
.sticky { position:sticky; bottom:0; background:var(--card); padding-top:10px; }
.act { margin-top:6px; padding:7px 14px; font-size:14px; }
#ask { position:fixed; inset:0; background:rgba(0,0,0,.55); display:flex; align-items:center; justify-content:center;
  padding:16px; z-index:10; }
#ask .box { background:var(--card); border-radius:12px; padding:16px; max-width:640px; width:100%; max-height:90vh;
  display:flex; flex-direction:column; gap:10px; }
#askText.form { white-space:normal; display:grid; gap:10px; }
#askText .warn { color:var(--warn); background:var(--warn-soft); font-size:13px; border-radius:6px; padding:6px 8px; }
#askText.form label { font-size:13px; color:var(--muted); display:block; }
#askText.form .check { display:flex; gap:8px; align-items:flex-start; font-size:14px; color:var(--text); }
#askMore { background:none; border:none; color:var(--steel); align-self:flex-start; padding:2px 4px; font-size:14px; }
#askText { white-space:pre-wrap; overflow:auto; font-size:14px; border:1px solid var(--line); border-radius:8px;
  padding:10px; background:var(--bg); }
</style>
</head>
<body>
<main>
<header><h1>DetailsBench</h1><span id="pill" class="pill">remote</span></header>

<section id="login">
  <h2>Code</h2>
  <p class="muted">Type the code shown in the app on the PC (Tests screen, Remote). It changes every time remote
  mode is switched on.</p>
  <div class="row"><input id="code" type="text" autocomplete="off" autocapitalize="characters" maxlength="16"
    style="max-width:220px"><button id="enter" class="go">Connect</button></div>
  <p id="loginError" class="error"></p>
</section>

<div id="ask" class="hidden">
  <div class="box">
    <h2 id="askTitle"></h2>
    <div id="askText"></div>
    <p id="askError" class="error" style="margin:0"></p>
    <button id="askMore" class="hidden"></button>
    <a id="askLink" class="hidden" target="_blank" rel="noopener noreferrer"></a>
    <div class="row"><button id="askYes" class="go"></button><button id="askNo">Cancel</button></div>
  </div>
</div>

<div id="app" class="hidden">
  <section>
    <h2>Now</h2>
    <div id="stateText" class="big">...</div>
    <div id="stepText" class="muted"></div>
    <div class="bar"><div id="bar"></div><span id="barText"></span></div>
    <div class="times muted"><span id="elapsed"></span><span id="left"></span></div>
    <div id="power" class="muted"></div>
    <div id="battery" class="muted"></div>
    <div id="kdeInput" class="muted"></div>
    <div id="winq" class="winq hidden"><b id="winqTitle">Windows asks at the PC</b><p id="winqText" style="white-space: pre-line"></p>
      <div class="row" id="winqButtons"></div></div>
    <div id="plan" class="plan hidden"></div>
    <div class="row" style="margin-top:12px">
      <button id="skip" class="hidden">Skip this test</button>
      <button id="stop" class="stop" disabled>Emergency stop</button>
    </div>
    <label class="test" id="offBox" style="margin-top:10px"><input id="off" type="checkbox"><span>Shut down the PC
      when the run ends (and the tests in line; only once every result and report is saved; 60 s to cancel). It can
      be changed at any time, also during the run.</span></label>
    <p id="shutdownNote" class="shutdown hidden"></p>
    <p id="message" class="muted"></p>
  </section>

  <section id="reportBox" class="hidden">
    <div class="row" style="align-items:center">
      <h2 style="flex:1; margin:0">Report</h2>
      <button id="reportToggle">Show</button>
    </div>
    <p id="reportNew" class="muted"></p>
    <div id="reportBody" class="hidden">
      <div class="row">
        <select id="reportPick" style="flex:1; min-width:200px"></select>
        <button id="reportReload">Reload</button>
        <a id="reportOpen" class="btn" target="_blank" rel="noopener">Open full screen</a>
      </div>
      <iframe id="reportFrame" title="Report"></iframe>
    </div>
  </section>

  <section>
    <div class="row tabs"><button id="secTests" class="on">Tests</button><button id="secGames">Games</button></div>
    <p class="muted">Tests and games never run together. Greyed ones need someone at the PC and start there, unless
    they have an Install or Accept license button; an orange note means someone must answer a Windows prompt on the
    PC.</p>
    <div class="row"><button id="all">Select all</button><button id="none">Select none</button>
      <button id="installMany" class="hidden">Install several</button>
      <span id="picked" class="muted"></span></div>
    <p id="busyNote" class="muted hidden">Something is running on the PC (a test, an install or a scan): the
      buttons come back when it ends.</p>
    <div id="tests"></div>
    <div class="sticky">
      <div class="grid">
        <div><label for="rep">Measured runs</label><input id="rep" type="number" min="1" max="50"></div>
        <div><label for="warm">Warm-up runs</label><input id="warm" type="number" min="0" max="10"></div>
        <div><label for="cool">Pause (s)</label><input id="cool" type="number" min="0" max="3600"></div>
        <div id="stressBox"><label for="stressMin">Stress test (min)</label><select id="stressMin">
          <option>1</option><option>5</option><option selected>10</option><option>20</option><option>30</option><option>60</option></select></div>
      </div>
      <div id="gameBox" class="hidden">
        <!-- folded to one line: the settings took most of the phone's screen (owner 2026-12-11) -->
        <details id="gPreset" class="preset"><summary><span class="ph">Game preset</span>
          <span id="gSummary" class="psum"></span><span class="pchange">Change</span></summary>
        <label class="test"><input id="gSame" type="checkbox" checked><span>One preset for every game</span></label>
        <div id="gWhichBox" class="hidden"><label for="gWhich" class="muted">Preset of</label><select id="gWhich"></select></div>
        <div class="grid">
          <div><label for="gMode">Mode</label><select id="gMode"></select></div>
          <div id="gUpBox"><label for="gUp">Upscaler</label><select id="gUp"></select></div>
          <div id="gUpModeBox"><label for="gUpMode">Upscaler mode</label><select id="gUpMode"></select></div>
          <div id="gFgBox"><label for="gFg">Frame generation</label><select id="gFg"></select></div>
          <div id="gQualBox"><label for="gQual">Quality</label><select id="gQual"></select></div>
          <div id="gResBox"><label for="gRes">Resolution</label><select id="gRes"></select></div>
          <div id="gRtBox"><label for="gRt">Ray tracing</label><select id="gRt"></select></div>
        </div>
        <div id="gSetsBox"><button id="gAdd" class="act">+ Add these settings to the line</button></div>
        <p id="gCard" class="muted"></p>
        </details>
        <div id="gSets"></div>
      </div>
      <p id="note" class="muted"></p>
      <button id="start" class="go" style="width:100%">Start</button>
    </div>
  </section>

  <section>
    <details><summary>This PC</summary><dl id="specs"></dl></details>
  </section>
</div>
</main>
<script>
"use strict";
let code = "";
try { code = sessionStorage.getItem("pcbm-code") || ""; } catch (e) {}
const $ = (id) => document.getElementById(id);
let running = false, timer = null, shownReport = "", knownReport = null, wasRunning = null, lastState = {};
let picked = false, testsKey = null;    // picked: the owner chose an older report in the list

async function call(path, body) {
  const opt = { headers: { "X-Code": code }, credentials: "same-origin" };
  if (body !== undefined) {
    opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  if (r.status === 401) {
    const d = await r.json().catch(() => ({}));
    logout(d.error || "wrong code", d.wait);
    throw new Error("code");
  }
  return r;
}

let lockTimer = null;

function logout(why, wait) {
  if (timer) clearInterval(timer);
  timer = null;
  try { sessionStorage.removeItem("pcbm-code"); } catch (e) {}
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("loginError").textContent = why;
  if (lockTimer) clearInterval(lockTimer);
  lockTimer = null;
  $("enter").disabled = false;
  if (!wait) return;
  // locked after wrong codes: count the PC's seconds down, Connect again at 0
  let left = Math.max(1, Math.round(wait));
  const show = () => { $("loginError").textContent = "Too many wrong codes; try again in " + left + " s"; };
  $("enter").disabled = true;
  show();
  lockTimer = setInterval(() => {
    left -= 1;
    if (left > 0) { show(); return; }
    clearInterval(lockTimer);
    lockTimer = null;
    $("enter").disabled = false;
    $("loginError").textContent = "You can try again now.";
  }, 1000);
}

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function countPicked() {
  const n = startIds().length;
  const runs = n + pickedSets().reduce((sum, g) => sum + g[2].length - 1, 0);
  $("picked").textContent = n ? n + " selected" + (runs > n ? ", " + runs + " tests in line" : "") : "";
  gameTargets();
}

// ---- Tests / Games (owner, 2026-10-20): two sections that never run together; games get a preset ----------
let section = "tests", G = null, gAll = null, gEach = {}, gSets = {};
function showSection(s) {
  section = s;
  $("secTests").classList.toggle("on", s === "tests");
  $("secGames").classList.toggle("on", s === "games");
  document.querySelectorAll("#tests [data-section]").forEach((e) => {
    const mine = e.dataset.section === s;
    e.classList.toggle("hidden", !mine);
    if (!mine) e.querySelectorAll("input:checked").forEach((c) => { c.checked = false; });
  });
  $("gameBox").classList.toggle("hidden", s !== "games");
  $("stressBox").classList.toggle("hidden", s === "games");
  countPicked();
}
function fillSelect(sel, pairs, value) {
  sel.replaceChildren();
  for (const [v, t] of pairs) { const o = el("option", t); o.value = v; sel.append(o); }
  sel.value = pairs.some((p) => p[0] === value) ? value : (pairs.length ? pairs[0][0] : "");
}
// the choice nearest the wanted one when a game lacks it (owner 2026-12-11: Ultra on SOTTR became Lowest, Upscaling +
// FG on a game without FG became Raw and hid DLSS): Highest for Ultra, Upscaling for Upscaling + FG, the closest size
const RANK = { mode: ["raw", "upscaling", "upscaling_fg"], quality: ["lowest", "low", "medium", "high", "highest", "ultra"],
               ray_tracing: ["off", "low", "medium", "high", "ultra", "on"] };   // On: the game's highest level
function nearest(pairs, value, kind) {
  if (pairs.some((p) => p[0] === value)) return value;
  const rank = (v) => kind === "resolution" ? (/^\d+x\d+$/.test(v) ? v.split("x").reduce((x, y) => x * y) : null)
    : (RANK[kind].indexOf(v) < 0 ? null : RANK[kind].indexOf(v));
  const want = rank(value);
  if (want === null) return value;
  let best = null;
  for (const [v] of pairs) {
    const r = rank(v);
    if (r !== null && (best === null || Math.abs(r - want) < Math.abs(best[1] - want)
        || (Math.abs(r - want) === Math.abs(best[1] - want) && r < best[1]))) best = [v, r];
  }
  return best ? best[0] : value;
}
// the lists of the game(s) the preset is for, as the PC's run dialog shows them (owner, 2026-10-29): one game's
// own lists, or what any of the picked games has; the common lists when the PC sent none (a run was going)
function gameLists() {
  const games = pickedGames().map((g) => g[0]);
  const ids = ($("gSame").checked || games.length < 2) ? games : [$("gWhich").value];
  const per = ids.map((id) => (G.per_game || {})[id]);
  if (!ids.length || per.some((l) => !l)) {
    return { qualities: G.qualities, ray_tracing: G.ray_tracing, resolutions: G.resolutions, upscaler_modes: [],
             upscalers: null, frame_gens: null, cut: false };
  }
  const merge = (key) => {
    const seen = new Map();
    // several games with their own names for one level (Badass, Highest): the common name
    for (const l of per) for (const [v, t] of l[key])
      seen.set(v, !seen.has(v) || seen.get(v) === t ? t : (G[key].find((p) => p[0] === v) || [v, t])[1]);
    const out = [...seen];
    if (key === "qualities") { const at = G.qualities.map((p) => p[0]); out.sort((a, b) => at.indexOf(a[0]) - at.indexOf(b[0])); }
    if (key === "resolutions") out.sort((a, b) => a[0].split("x").reduce((x, y) => x * y) - b[0].split("x").reduce((x, y) => x * y));
    return out;
  };
  const values = (key) => per.some((l) => l[key]) ? [...new Set(per.flatMap((l) => l[key] || []))] : [];
  return { qualities: merge("qualities"), ray_tracing: merge("ray_tracing"), resolutions: merge("resolutions"),
           upscaler_modes: merge("upscaler_modes"), upscalers: values("upscalers"), frame_gens: values("frame_gens"),
           modesOf: (u) => new Set(per.flatMap((l) => (l.modes_of || {})[u] || [])), cut: true };
}
function showPreset(p) {
  const L = gameLists();
  const upOk = (u) => !L.cut || L.upscalers.includes(u);
  const fgOk = (f) => !L.cut || L.frame_gens.includes(f);
  const fgOf = (u) => (G.frame_gens[u] || []).filter((f) => fgOk(f[0]));
  const modes = G.modes.filter((m) => (!L.cut || L.upscalers.length)
    && (m[0] !== "upscaling_fg" || G.upscalers.some((u) => upOk(u[0]) && fgOf(u[0]).length))
    && (m[0] !== "upscaling" || G.upscalers.some((u) => upOk(u[0]))));
  fillSelect($("gMode"), modes, nearest(modes, p.mode, "mode"));
  const mode = $("gMode").value;
  const ups = G.upscalers.filter((u) => upOk(u[0]) && (mode !== "upscaling_fg" || fgOf(u[0]).length));
  const best = (ups.find((u) => u[1].endsWith("(recommended)")) || ups[0] || [""])[0];
  fillSelect($("gUp"), ups, ups.some((u) => u[0] === p.upscaler) ? p.upscaler : best);
  fillSelect($("gFg"), fgOf($("gUp").value), p.frame_gen);
  // each upscaler has its own modes (2026-12-26: Cyberpunk's FSR has no Ultra Performance)
  const upModes = L.cut ? L.upscaler_modes.filter((m) => L.modesOf($("gUp").value).has(m[0])) : [];
  fillSelect($("gUpMode"), upModes, p.upscaler_mode);
  fillSelect($("gQual"), L.qualities, nearest(L.qualities, p.quality, "quality"));
  fillSelect($("gRes"), L.resolutions, nearest(L.resolutions, p.resolution, "resolution"));
  fillSelect($("gRt"), L.ray_tracing, nearest(L.ray_tracing, p.ray_tracing, "ray_tracing"));
  const upscaling = mode === "upscaling" || mode === "upscaling_fg";
  $("gUpBox").classList.toggle("hidden", !upscaling);
  $("gMode").parentElement.classList.toggle("hidden", !modes.length);
  $("gUpModeBox").classList.toggle("hidden", !upscaling || !upModes.length);
  $("gQualBox").classList.toggle("hidden", !L.qualities.length);
  $("gResBox").classList.toggle("hidden", !L.resolutions.length);
  $("gRtBox").classList.toggle("hidden", !L.ray_tracing.length);
  $("gFgBox").classList.toggle("hidden", mode !== "upscaling_fg");
  presetSummary();
}
function shown(id, box) {
  return !(box && $(box).classList.contains("hidden")) && $(id).selectedIndex >= 0
    ? $(id).options[$(id).selectedIndex].text.replace(" (recommended)", "") : "";
}
function shortText() {          // "1920x1080 · Ultra · DLSS Quality", as the PC names them in the line
  const rt = shown("gRt", "gRtBox"), fg = shown("gFg", "gFgBox");
  const up = [shown("gUp", "gUpBox"), shown("gUpMode", "gUpModeBox")].filter((b) => b).join(" ");
  return [shown("gRes", "gResBox"), shown("gQual", "gQualBox"), up,
          !rt || $("gRt").value === "off" ? "" : $("gRt").value === "on" ? "ray tracing" : "ray tracing " + rt, fg ? "frame generation " + fg.replace("On, ", "") : ""].filter((b) => b).join(" · ");
}
function presetText() {
  // the picked settings in one line, read from the visible lists (what Start sends)
  const rt = shown("gRt", "gRtBox");
  const bits = [shown("gMode"), shown("gUp", "gUpBox"), shown("gUpMode", "gUpModeBox"), shown("gFg", "gFgBox"),
                shown("gQual", "gQualBox"), shown("gRes", "gResBox"), rt ? "Ray tracing: " + rt : ""];
  return bits.filter((b) => b).join(" · ");
}
function presetSummary() {
  const each = !$("gSame").checked && pickedGames().length > 1 ? "Each game its own · " : "";
  $("gSummary").textContent = each + presetText();
  const id = setsGame();
  $("gSetsBox").classList.toggle("hidden", !id);
  $("gAdd").disabled = (gSets[id] || []).some((s) => s.full === presetText()) || (gSets[id] || []).length >= MAX_SETS;
}
// ---- several settings of one game, one after another (owner 2026-12-25), as on the PC's game card ----------
const MAX_SETS = 10;
function setsGame() {           // the one game the lists above are for; "" when they are for several
  const games = pickedGames();
  return games.length === 1 ? games[0][0] : games.length && !$("gSame").checked ? $("gWhich").value : "";
}
// a game with settings in the line plays, ticked or not: the settings are added with one game ticked at a time, and
// the first game was dropped without a word once its tick was gone. Remove takes them out
function pickedSets() {
  if (section !== "games") return [];
  return [...document.querySelectorAll('#tests [data-section="games"] input')]
    .filter((c) => c.dataset.off !== "1" && (gSets[c.value] || []).length)
    .map((c) => [c.value, c.dataset.name, gSets[c.value]]);
}
function startIds() {           // what Start sends, in the page's order
  const sets = new Set(pickedSets().map((g) => g[0]));
  return [...document.querySelectorAll("#tests input")].filter((c) => c.checked || sets.has(c.value)).map((c) => c.value);
}
function showSets() {
  const box = $("gSets"), several = pickedSets();
  box.replaceChildren();
  for (const [id, name, sets] of several) {
    box.append(el("p", name + ", one after another:", "muted"));
    sets.forEach((s, i) => {
      const row = el("div", undefined, "gset"), drop = el("button", "Remove", "act");
      drop.onclick = () => { gSets[id] = gSets[id].filter((x) => x !== s); countPicked(); };
      row.append(el("span", (i + 1) + ". " + s.text), drop);
      box.append(row);
    });
  }
  if (several.length) box.append(el("p", "Start plays every setting in this list, of a game that is not ticked too. Change the settings and add again.", "muted"));
}
function readPreset() {
  return { mode: $("gMode").value, upscaler: $("gUp").value, frame_gen: $("gFg").value, quality: $("gQual").value,
           resolution: $("gRes").value, ray_tracing: $("gRt").value, upscaler_mode: $("gUpMode").value || "keep" };
}
function pickedGames() {
  return [...document.querySelectorAll('#tests [data-section="games"] input:checked')]
    .map((c) => [c.value, c.dataset.name]);
}
function gameTargets() {
  if (!G) return;
  const games = pickedGames(), sel = $("gWhich"), was = sel.value;
  fillSelect(sel, games, was);
  $("gWhichBox").classList.toggle("hidden", $("gSame").checked || games.length < 2);
  $("gSame").parentElement.classList.toggle("hidden", games.length < 2);
  // the lists follow the games picked
  if (gAll) showPreset(($("gSame").checked || games.length < 2) ? gAll : (gEach[sel.value] || gAll));
  showSets();
}
function presetChanged() {
  const p = readPreset();
  showPreset(p);                                    // the upscaler / frame generation lists follow the mode
  const now = readPreset();
  if ($("gSame").checked || pickedGames().length < 2) gAll = now; else if ($("gWhich").value) gEach[$("gWhich").value] = now;
}
function gamePresets(ids) {
  const out = {};
  for (const id of ids) out[id] = (!$("gSame").checked && gEach[id]) || gAll;
  return out;
}

let installable = [], unfitNames = {};

// llama-benchy's settings window, as the PC's (owner, 2026-12-14): the models are LM Studio's own list, read by the PC
let testSettings = {}, asksSettings = {};
function settingsLine(id) {
  const s = testSettings[id];
  return !s ? "Its model and settings are chosen before the run."
    : s.model + ", " + s.pp + " / " + s.tg + " tokens, depths " + s.depths.join(" ") + ", concurrency "
      + s.concurrency.join(" ") + (s.prefix_caching ? ", prefix caching" : "") + ", MTP " + (s.mtp ? "on" : "off");
}
function untick(id) {
  document.querySelectorAll("#tests input").forEach((c) => { if (c.value === id) c.checked = false; });
  countPicked();
}
async function askSettings(t) {
  $("message").textContent = "Asking LM Studio on the PC for its models...";
  let d;
  try { d = await (await call("/api/settings", { id: t.id })).json(); }
  catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; d = null; }
  if (!d || !d.ok) {
    if (d) $("message").textContent = d.text || d.error || "Not possible from here.";
    if (!testSettings[t.id]) untick(t.id);
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  $("message").textContent = "";
  const now = testSettings[t.id] || d.current, box = $("askText"), f = {};
  box.className = "form";
  box.replaceChildren();
  const field = (key, label, node) => {
    const l = el("label", label); node.id = "set_" + key; l.htmlFor = node.id;
    const row = el("div"); row.append(l, node); box.append(row); f[key] = node;
  };
  const text = (key, label, value, type) => {
    const i = el("input"); i.type = type; i.value = value; if (type === "text") i.inputMode = "numeric";
    field(key, label, i);
  };
  const fits = d.models.filter((m) => !m.fit).map((m) => m.id);
  const model = el("select");
  fillSelect(model, d.models.map((m) => [m.id, m.label + (m.fit ? " - most likely does not fit" : "")]),
             fits.includes(now.model) || (testSettings[t.id] && now.model) ? now.model : fits[0]);
  field("model", "Model (LM Studio)", model);
  const fit = el("div", "", "warn"); box.append(fit);
  const showFit = () => {
    fit.textContent = (d.models.find((m) => m.id === model.value) || {}).fit || "";
    fit.classList.toggle("hidden", !fit.textContent);
  };
  model.addEventListener("change", showFit); showFit();
  text("pp", "Prompt tokens", now.pp, "number");
  text("tg", "Generated tokens", now.tg, "number");
  text("depths", "Context depths, for example 0 4096 8192", now.depths.join(" "), "text");
  text("concurrency", "Concurrency levels, for example 1 2 4", now.concurrency.join(" "), "text");
  const mtp = el("select");
  fillSelect(mtp, [["off", "Off: the steady score of this PC"], ["on", "On: faster, but each run differs"]],
             now.mtp ? "on" : "off");
  field("mtp", "MTP (speculative decoding)", mtp);
  const pre = el("label", null, "check"), cb = el("input"); cb.type = "checkbox"; cb.checked = !!now.prefix_caching;
  pre.append(cb, el("span", "Prefix caching")); box.append(pre); f.prefix_caching = cb;
  box.append(el("div", d.note + " Every depth runs at every concurrency level.", "muted"));
  asking = { what: "settings", id: t.id, f, fit: () => fit.textContent };
  $("askTitle").textContent = t.name + " settings";
  $("askLink").classList.add("hidden");
  $("askMore").classList.add("hidden");
  $("askError").textContent = "";
  $("askYes").textContent = "Use these";
  $("askNo").textContent = "Cancel";
  $("ask").classList.remove("hidden");
}
// the settings typed, or null with the reason shown in the window (the PC checks every value again)
function readSettings(f) {
  const whole = (v, low, high) => /^\d+$/.test(v) && +v >= low && +v <= high;
  const list = (v) => v.replace(/,/g, " ").trim().split(/\s+/);
  let why = "";
  if (!whole(f.pp.value, 1, 262144)) why = "Prompt tokens: a whole number from 1 to 262144.";
  else if (!whole(f.tg.value, 1, 65536)) why = "Generated tokens: a whole number from 1 to 65536.";
  else if (list(f.depths.value).length > 10 || !list(f.depths.value).every((v) => whole(v, 0, 2000000)))
    why = "Context depths: up to 10 whole numbers of 0 or more, separated by spaces.";
  else if (list(f.concurrency.value).length > 10 || !list(f.concurrency.value).every((v) => whole(v, 1, 256)))
    why = "Concurrency levels: up to 10 whole numbers from 1 to 256, separated by spaces.";
  $("askError").textContent = why;
  if (why) return null;
  return { model: f.model.value, pp: +f.pp.value, tg: +f.tg.value, depths: list(f.depths.value).map(Number),
           concurrency: list(f.concurrency.value).map(Number), mtp: f.mtp.value === "on",
           prefix_caching: f.prefix_caching.checked };
}
function settingsAnswer(a, yes) {
  if (yes) {
    const s = readSettings(a.f);
    if (!s) return;                                   // the window stays open, the reason is in it
    testSettings[a.id] = s;
    const name = asksSettings[a.id].name;
    if (a.fit()) unfitNames[a.id] = name + ", " + s.model + ": " + a.fit(); else delete unfitNames[a.id];
    document.querySelectorAll("#tests input").forEach((c) => { if (c.value === a.id && !c.disabled) c.checked = true; });
    document.querySelectorAll("[data-settings]").forEach((e) => {
      if (e.dataset.settings === a.id) e.textContent = settingsLine(a.id);
    });
    countPicked();
  } else if (!testSettings[a.id]) untick(a.id);
  asking = null;
  $("askText").className = "";
  $("askError").textContent = "";
  $("ask").classList.add("hidden");
}

function showInfo(info) {
  installable = info.tests.filter((t) => t.install);
  const chosenUnfit = Object.fromEntries(Object.entries(unfitNames).filter(([id]) => testSettings[id]));
  asksSettings = {};
  unfitNames = Object.fromEntries(info.tests.filter((t) => t.fit && !t.install).map((t) => [t.id, t.name + ": " + t.fit]));
  Object.assign(unfitNames, chosenUnfit);
  $("installMany").classList.toggle("hidden", installable.length < 2);
  const specs = $("specs");
  specs.replaceChildren();
  for (const [k, v] of info.specs) { specs.append(el("dt", k), el("dd", v)); }
  const box = $("tests");
  box.replaceChildren();
  let group = null;
  for (const t of info.tests) {
    const sec = t.section || "tests";
    if (t.group !== group) { group = t.group; const g = el("div", group, "group"); g.dataset.section = sec; box.append(g); }
    const item = el("div", undefined, "item");
    item.dataset.section = sec;
    item.dataset.id = t.id;
    const row = el("label", undefined, "test" + (t.can_start ? "" : " off"));
    const cb = el("input"); cb.type = "checkbox"; cb.value = t.id; cb.disabled = !t.can_start;
    cb.dataset.off = t.can_start ? "" : "1";
    cb.dataset.name = t.name;
    cb.addEventListener("change", () => {
      countPicked();
      if (t.settings && cb.checked && !testSettings[t.id]) askSettings(t);
    });
    const txt = el("span", t.name);
    const meta = [];
    if (t.minutes) meta.push("about " + t.minutes + " min" + (t.rough ? " (rough)" : ""));
    meta.push(t.verified ? "verified on a real run" : "not verified yet");
    txt.append(el("small", meta.join(", ")));
    if (t.why) txt.append(el("span", t.why, "why"));
    if (t.warning) txt.append(el("span", t.warning, "warn"));
    row.append(cb, txt);
    item.append(row);
    if (t.install) item.append(actButton("Install", t, "install"));     // outside the greyed part: it can be pressed
    if (t.license) item.append(actButton("Accept license", t, "license"));
    if (t.settings) {
      asksSettings[t.id] = t;
      const line = el("div", settingsLine(t.id), "muted"); line.dataset.settings = t.id;
      const b = el("button", "Settings", "act");
      b.addEventListener("click", (e) => { e.preventDefault(); askSettings(t); });
      item.append(line, b);
    }
    box.append(item);
  }
  if (!info.tests.length) box.append(el("p", "No test for this PC was found.", "muted"));
  freeze(frozen);
  if (info.games) {
    const first = !G;
    G = info.games;
    if (first) { gAll = G.last; showPreset(gAll); }
    $("gCard").textContent = G.gpu ? "Graphics card: " + G.gpu + ". Only what it can run is offered; "
      + "\"(recommended)\" marks the best choice." : "";
  }
  showSection(section);
  $("rep").value = info.defaults.repetitions;
  $("warm").value = info.defaults.warmup_runs;
  $("cool").value = info.defaults.cooldown_seconds;
  $("off").disabled = !!info.shutdown;
  $("off").title = info.shutdown || "";
  if (info.shutdown) $("off").checked = false;
  $("note").textContent = info.note || "";
  countPicked();
}

// owner, 2026-10-22: while the PC runs a test, installs or scans, every choice here is greyed out until it ends
// (an Install pressed during an install was taken but never done)
// owner, 2026-10-22: during an install, Install still works for downloads that can wait in line ("Skip (in line n)")
let frozen = false, queueOpen = false, queued = [], installedNow = [];
function freeze(busy) {
  frozen = busy;
  document.querySelectorAll("#tests button.act:not(.qn), #installMany, #all, #none").forEach((b) => b.disabled = busy);
  document.querySelectorAll("#tests input").forEach((c) => c.disabled = busy || c.dataset.off === "1");
  document.querySelectorAll("#tests button[data-queue]").forEach((b) => {
    const n = queued.indexOf(b.dataset.queue);
    b.textContent = n >= 0 ? "Skip (in line " + (n + 1) + ")" : "Install";   // a click takes it out (2026-11-19)
    b.disabled = busy && n < 0 && !queueOpen;
  });
  // installed in the line going on: no Install button left until the PC checks the tests again (owner, 2026-11-13)
  document.querySelectorAll("#tests button[data-inst]").forEach((b) => {
    if (installedNow.includes(b.dataset.inst)) { b.textContent = "Installed"; b.disabled = true; }
  });
  $("busyNote").textContent = busy && queueOpen
    ? "An install is going on: Install still works for downloads that can wait in line; the rest comes back when it ends."
    : "Something is running on the PC (a test, an install or a scan): the buttons come back when it ends.";
  $("busyNote").classList.toggle("hidden", !busy);
}

function actButton(label, t, what) {
  const b = el("button", label, "act go");
  if (what === "install" && t.queueable) b.dataset.queue = t.id;
  if (what === "install") b.dataset.inst = t.id;
  b.addEventListener("click", (e) => {
    e.preventDefault();
    if (b.textContent.startsWith("Skip (in line")) skipInLine(t); else askFor(t, what);
  });
  return b;
}

async function skipInLine(t) {
  // waiting in the install line: out of it at once, nothing downloaded, no question (owner, 2026-11-19)
  try {
    const d = await (await call("/api/act", { id: t.id, what: "install" })).json();
    $("message").textContent = d.text || d.error || "";
    refresh();
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
}

let asking = null;

function showQuestion(d) {
  // what matters first, the rest behind "Show details", as the PC's window (owner, 2026-12-24)
  $("askText").textContent = d.text;
  $("askMore").classList.toggle("hidden", !d.details);
  $("askMore").textContent = "Show details";
  $("askMore").onclick = () => {
    const open = $("askMore").textContent === "Show details";
    $("askText").textContent = open ? d.text + "\n\n" + d.details : d.text;
    $("askMore").textContent = open ? "Hide details" : "Show details";
  };
}

async function askFor(t, what) {
  $("message").textContent = what === "install" ? "Asking the PC what " + t.name + " needs..." : "";
  try {
    const d = await (await call("/api/question", { id: t.id, what })).json();
    if (!d.ok) { $("message").textContent = d.text || d.error || "Not possible from here."; return; }
    asking = { id: t.id, what };
    $("askTitle").textContent = (what === "install" ? "Install " : "License: ") + t.name;
    showQuestion(d);
    const url = ((d.text + " " + (d.details || "")).match(/https:\/\/[^\s)"']+/) || [])[0];
    $("askLink").classList.toggle("hidden", !url);
    if (url) { $("askLink").href = url; $("askLink").textContent = "Open " + url; }
    $("askYes").textContent = what === "install" ? "Install" : "I accept";
    $("askNo").textContent = what === "install" ? "Cancel" : "I do not accept";
    $("ask").classList.remove("hidden");
    $("message").textContent = "";
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
}

function pickInstalls() {
  // Install several (owner, 2026-10-21): tick the missing tests, then the PC's list (sizes, addresses) to answer
  asking = { what: "pick" };
  $("askTitle").textContent = "Install several";
  const list = $("askText");
  list.replaceChildren(el("p", "Tick what to install; the next step shows what each one downloads.", "muted"));
  for (const t of installable) {
    const row = el("label", null, "test");
    const cb = el("input"); cb.type = "checkbox"; cb.value = t.id; cb.checked = true;
    row.append(cb, el("span", t.name));
    list.append(row);
  }
  $("askLink").classList.add("hidden");
  $("askMore").classList.add("hidden");
  $("askYes").textContent = "Next";
  $("askNo").textContent = "Cancel";
  $("ask").classList.remove("hidden");
}

async function askMany(ids) {
  $("message").textContent = "Asking the PC what " + ids.length + " installs need...";
  try {
    const d = await (await call("/api/question", { what: "install_many", ids })).json();
    if (!d.ok) { $("message").textContent = d.text || d.error || "Not possible from here."; return; }
    asking = { what: "install_many", ids };
    $("askTitle").textContent = "Install " + ids.length + " tests";
    showQuestion(d);
    $("askLink").classList.add("hidden");
    $("askYes").textContent = "Install them";
    $("askNo").textContent = "Cancel";
    $("ask").classList.remove("hidden");
    $("message").textContent = "";
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
}

async function answer(yes) {
  if (asking && asking.what === "settings") return settingsAnswer(asking, yes);
  $("ask").classList.add("hidden");
  const a = asking; asking = null;
  if (!a || !yes) { $("message").textContent = "Nothing was done."; return; }
  if (a.what === "pick") {
    const ids = [...document.querySelectorAll("#askText input:checked")].map((c) => c.value);
    if (!ids.length) { $("message").textContent = "Nothing was ticked."; return; }
    return askMany(ids);
  }
  try {
    const d = await (await call("/api/act", a)).json();
    $("message").textContent = d.text || d.error || "";
    if (a.what === "license") reloadInfo();
    refresh();
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
}

async function reloadInfo() {
  try {
    const info = await (await call("/api/info")).json();       // first: a tick made while it loads was lost
    const picked = new Set([...document.querySelectorAll("#tests input:checked")].map((c) => c.value));
    const keep = { rep: $("rep").value, warm: $("warm").value, cool: $("cool").value }, which = $("gWhich").value;
    showInfo(info);
    document.querySelectorAll("#tests input").forEach((c) => { if (picked.has(c.value) && !c.disabled) c.checked = true; });
    $("rep").value = keep.rep; $("warm").value = keep.warm; $("cool").value = keep.cool;
    countPicked();
    if (which && which !== $("gWhich").value) { $("gWhich").value = which; gameTargets(); }     // "Preset of" stays
  } catch (e) {}
}

const STATE_WORDS = { running: "running now", waiting: "waiting", done: "done", failed: "failed",
                      "not run": "not run", skipped: "skipped", queued: "in line, runs on its own after" };

// Queue next and Skip in line (owner, 2026-10-24), as on the PC
async function lineCall(path, id) {
  try {
    const d = await (await call(path, { id })).json();
    $("message").textContent = d.text || d.error || "";
    refresh();
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
}
function showQueueNext(ids) {
  const can = new Set(ids || []);
  document.querySelectorAll("#tests .item").forEach((item) => {
    let b = item.querySelector("button.qn");
    if (can.has(item.dataset.id) && !b) {
      b = el("button", "Queue next", "act qn");
      b.title = "Adds this test to the run going on: it runs after its tests, in the same report.";
      b.addEventListener("click", (e) => { e.preventDefault(); lineCall("/api/queue", item.dataset.id); });
      item.append(b);
    } else if (!can.has(item.dataset.id) && b) b.remove();
  });
}

// a line of runs: each game once, its settings under it with what they gave (owner 2026-12-26). Of a game's waiting
// settings the first three are shown, the rest behind Show
const unfolded = new Set();
function showLine(box, tests) {
  const games = new Map();
  for (const t of tests) {
    const g = t.id.split("|")[0];
    if (!games.has(g)) games.set(g, []);
    games.get(g).push(t);
  }
  for (const [g, rows] of games) {
    const over = rows.filter((t) => !["running", "queued"].includes(t.state)).length;
    box.append(el("div", rows[0].name + (rows.length > 1 ? " · " + over + " of " + rows.length + " done" : ""), "game"));
    const waits = rows.filter((t) => t.state === "queued");
    const hide = unfolded.has(g) || waits.length < 5 ? [] : waits.slice(3);
    for (const t of rows) {
      if (hide.includes(t)) continue;
      const row = el("div", undefined, "lrow" + (t.state === "running" ? " now" : ""));
      row.append(el("span", undefined, "dot " + t.state), el("span", t.settings || (t.can_unqueue ? "in line" : t.state === "running" ? "running now" : "")));
      if (t.can_unqueue) {
        const b = el("button", "Skip", "act");
        b.addEventListener("click", () => {
          const name = t.name + (t.settings ? " (" + t.settings + ")" : "");
          if (confirm("Take " + name + " out of the line? It does not run.")) lineCall("/api/unqueue", t.id);
        });
        row.append(b);
      } else row.append(el("span", t.text || ""));
      box.append(row);
    }
    if (hide.length) {
      const more = el("div", undefined, "lrow");
      const b = el("button", "Show", "act");
      b.addEventListener("click", () => { unfolded.add(g); if (lastState) showPlan(lastState.tests); });
      more.append(el("span"), el("span", hide.length + " more in line", "muted"), b);
      box.append(more);
    }
  }
}

function showPlan(tests) {
  const box = $("plan");
  box.replaceChildren();
  box.classList.toggle("hidden", !tests || !tests.length);
  if (tests && tests.length && tests[0].settings !== undefined) { showLine(box, tests); return; }
  for (const t of tests || []) {
    const row = el("div", undefined, "ptest");
    const name = el("div");
    name.append(el("strong", t.name), el("span", "  " + (STATE_WORDS[t.state] || t.state), "muted"));
    let count = t.runs + " / " + t.planned + " runs";
    if (t.failed) count += ", " + t.failed + " failed";
    if (t.can_unqueue) {
      const b = el("button", "Skip", "act");
      b.title = "Takes this test out of the line before it starts.";
      b.addEventListener("click", () => {
        if (confirm("Take " + t.name + " out of the line? It does not run.")) lineCall("/api/unqueue", t.id);
      });
      name.append(b);
    }
    row.append(el("span", undefined, "dot " + t.state.replace(" ", "")), name,
               el("span", t.state === "queued" ? "" : count, "count"));
    if (t.scores.length) {
      const unit = t.unit ? " " + t.unit : "";
      row.append(el("div", "Scores: " + t.scores.join(", ") + unit +
                     (t.scores.length > 1 ? "   (average " + t.average + unit + ")" : ""), "scores"));
      if (t.playable) row.append(el("div", t.playable[0], "scores play " + t.playable[1]));
    }
    box.append(row);
  }
}

async function showReports(pick) {
  try {
    const d = await (await call("/api/reports")).json();
    const sel = $("reportPick");
    sel.replaceChildren();
    for (const r of d.reports || []) {
      const o = el("option", r.time + "  " + (r.title || r.name)); o.value = r.name; sel.append(o);
    }
    if (!sel.options.length) { $("reportBox").classList.add("hidden"); return; }
    $("reportBox").classList.remove("hidden");
    const name = pick && [...sel.options].some((o) => o.value === pick) ? pick : sel.options[0].value;
    sel.value = name;
    openReport(name);
  } catch (e) {}
}

// "<run folder>/Summary_x.html": each part encoded, the "/" kept, so the Summary's links to the reports beside it
// ("glmark2_x.html") stay in its folder (owner 2026-12-15, BC-250: they opened /report/glmark2_x.html, "No report yet")
function reportPath(name) { return name.split("/").map(encodeURIComponent).join("/"); }
function openReport(name) {
  const url = "/report/" + reportPath(name);
  shownReport = name;
  $("reportOpen").href = url;
  const o = [...$("reportPick").options].find((x) => x.value === name);
  $("reportNew").textContent = o ? o.textContent : "";
  if (reportShown()) loadFrame(); else $("reportFrame").removeAttribute("src");   // loaded only when shown
}

function loadFrame() {
  if (shownReport) $("reportFrame").src = "/report/" + reportPath(shownReport) + "?t=" + Date.now();
}

// the report opens and closes with its button; the owner's choice is kept on this phone (owner, 2026-10-19)
function reportShown() {
  try { return localStorage.getItem("pcbm-report") === "open"; } catch (e) { return false; }
}

function showReportBody(open) {
  try { localStorage.setItem("pcbm-report", open ? "open" : "closed"); } catch (e) {}
  $("reportBody").classList.toggle("hidden", !open);
  $("reportToggle").textContent = open ? "Hide" : "Show";
  if (open) loadFrame(); else $("reportFrame").removeAttribute("src");
}

// a Windows question over a game (the Firewall's, NucBox K10 2026-11-13): answered here, clicked on the PC
let winqShown = "";
function showWindowsQuestion(q) {
  $("winq").classList.toggle("hidden", !q);
  if (!q) { winqShown = ""; document.title = "DetailsBench: remote"; return; }
  if (q.text === winqShown) return;
  winqShown = q.text;
  $("winqTitle").textContent = q.title || "Windows asks at the PC";
  $("winqText").textContent = q.text;
  $("winqButtons").replaceChildren(...q.choices.map((c) => {
    const b = el("button", c);
    if (c === "Allow" || c === "Go on" || c === "Check again") b.className = "go";
    b.onclick = async () => {
      try { $("message").textContent = (await (await call("/api/windows", { choice: c })).json()).text || ""; }
      catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
      refresh();
    };
    return b;
  }));
  if (!q.choices.length) $("winqButtons").append(el("span", "Its buttons were not read: answer it at the PC."));
  document.title = "! Windows asks - DetailsBench";
  try { navigator.vibrate && navigator.vibrate([400, 150, 400]); } catch (e) {}
}

function showState(s) {
  running = s.running;
  $("pill").textContent = s.running ? "running" : "idle";
  $("pill").className = "pill" + (s.running ? " on" : "");
  $("stateText").textContent = s.text || (s.running ? "Running..." : "Nothing is running.");
  $("stepText").textContent = s.step || "";
  const p = s.percent == null ? (s.running ? null : 0) : s.percent;
  $("bar").style.width = (p == null ? 100 : p) + "%";
  $("barText").textContent = p == null ? "" : p + "%";
  $("elapsed").textContent = s.elapsed ? "Time: " + s.elapsed : "";
  $("left").textContent = s.left ? "Left: " + s.left : "";
  $("power").textContent = "";
  if (s.power && s.power.length) {
    $("power").append("Power: ");
    s.power.forEach(function (p, i) {
      if (i) $("power").append(" · ");
      const b = document.createElement("b");
      b.textContent = p[0];
      if (p[1]) b.style.color = p[1];
      $("power").append(b);
    });
  }
  $("battery").textContent = s.battery || "";
  $("kdeInput").textContent = s.kde_input || "";
  showPlan(s.tests);
  showQueueNext(s.can_queue);
  showWindowsQuestion(s.windows_question);
  if (s.shutdown_box && !offSending) {
    $("off").checked = s.shutdown_box.on;
    $("off").disabled = !s.shutdown_box.offered;
    $("off").title = s.shutdown_box.why || "";
  }
  $("stop").disabled = !s.running && !s.shutdown_pending;
  $("stop").textContent = s.shutdown_pending && !s.running ? "Cancel the shutdown" : "Emergency stop";
  $("shutdownNote").classList.toggle("hidden", !s.shutdown_pending);   // the PC's 60 s countdown, here too
  $("shutdownNote").textContent = s.shutdown_pending ? "The PC shuts down in " + s.shutdown_left + " s." : "";
  $("skip").classList.toggle("hidden", !s.can_skip);
  skipWhat = s.skip_what || "test";                    // "download" during installs (owner, 2026-10-22)
  $("skip").textContent = "Skip this " + skipWhat;
  $("start").disabled = s.running || !!s.scanning;   // nothing starts while the PC scans for tests
  queueOpen = !!s.queue_open && !s.scanning;
  queued = s.queued || [];
  installedNow = s.installed || [];
  freeze(!!(s.running || s.scanning));
  $("pill").textContent = s.running ? "running" : s.shutdown_pending ? "shutting down" :
                          (s.scanning ? "scanning" : "idle");
  const finished = wasRunning && !s.running;
  if (finished) {                                   // a run or an install ended: say how, read the tests again
    $("message").textContent = s.text || "Finished.";
    setTimeout(reloadInfo, 4000);
  }
  if (testsKey !== null && s.tests_key && s.tests_key !== testsKey && !asking) reloadInfo();
  if (s.tests_key) testsKey = s.tests_key;
  // several tests: each test's report is saved as soon as it is over and shows here then, not only at the end
  // (owner, 2026-10-21); while running, report_name is still the last run's report, so the newest file is used
  const newest = (s.running ? s.newest_report : (s.report_name || s.newest_report)) || "";
  if (newest && (newest !== knownReport || finished)) {
    const fresh = knownReport !== null || finished;     // not the one already there when the page opened
    knownReport = newest;
    if (finished) picked = false;
    if (!picked || finished) {
      showReports(newest).then(() => {
        if (fresh) $("reportNew").textContent = "New: " + $("reportNew").textContent;   // stays closed if closed
      });
    }
  }
  wasRunning = s.running;
  lastState = s;
}

let polls = 0, missed = 0, seenAt = "";
// back on the page after the phone let it sleep: asked at once (owner 2026-12-26: 8 minutes old, "does not answer")
document.addEventListener("visibilitychange", () => { if (!document.hidden && timer) refresh(); });

async function refresh() {
  polls += 1;
  if (polls % 15 === 0 && !running && !asking) reloadInfo();   // every 30 s: a scan may have found new tests
  try {
    showState(await (await call("/api/state")).json());
    missed = 0;
    seenAt = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch (e) {
    if (e.message === "code") return;
    missed += 1;                // one lost answer is the phone waking up or changing network, not the PC
    $("stateText").textContent = missed < 3 ? "Connecting to the PC..." : "The PC does not answer (is the app open?).";
    if (seenAt) $("stepText").textContent = "Shown below: as it was at " + seenAt;
  }
}

async function connect() {
  if ($("enter").disabled) return;      // Enter in the box while the lock counts down
  code = $("code").value.trim().toUpperCase();
  $("loginError").textContent = "";
  try {
    const r = await call("/api/info");
    const info = await r.json();
    try { sessionStorage.setItem("pcbm-code", code); } catch (e) {}
    $("login").classList.add("hidden");
    $("app").classList.remove("hidden");
    showInfo(info);
    picked = false; knownReport = null;
    await refresh();
    if (!shownReport) showReports("");
    if (!timer) timer = setInterval(refresh, 2000);
  } catch (e) {
    if (e.message !== "code") $("loginError").textContent = "The PC does not answer.";
  }
}

$("enter").onclick = connect;
$("code").addEventListener("keydown", (e) => { if (e.key === "Enter") connect(); });
$("all").onclick = () => { document.querySelectorAll("#tests input:not(:disabled)").forEach((c) => c.checked = true);
                           countPicked(); };
$("none").onclick = () => { document.querySelectorAll("#tests input").forEach((c) => c.checked = false);
                            countPicked(); };
$("installMany").onclick = pickInstalls;
$("askYes").onclick = () => answer(true);
$("askNo").onclick = () => answer(false);
$("reportPick").onchange = () => { picked = $("reportPick").selectedIndex > 0; openReport($("reportPick").value); };
$("reportToggle").onclick = () => showReportBody(!reportShown());
showReportBody(reportShown());
$("reportReload").onclick = () => { picked = false; showReports(knownReport || ""); };
$("secTests").onclick = () => showSection("tests");
$("secGames").onclick = () => showSection("games");
for (const id of ["gMode", "gUp", "gUpMode", "gFg", "gQual", "gRes", "gRt"]) $(id).addEventListener("change", presetChanged);
$("gSame").addEventListener("change", () => { gameTargets(); showPreset(gAll); });
$("gAdd").onclick = () => {
  const id = setsGame();
  if (!id) return;
  gSets[id] = (gSets[id] || []).concat([{ text: shortText(), full: presetText(), preset: readPreset() }]);
  countPicked();
};
$("gWhich").addEventListener("change", () => showPreset(gEach[$("gWhich").value] || gAll));
$("start").onclick = async () => {
  const ids = startIds();
  if (!ids.length) { $("message").textContent = section === "games" ? "Tick at least one game." : "Tick at least one test."; return; }
  const body = { ids, repetitions: parseInt($("rep").value, 10), warmup_runs: parseInt($("warm").value, 10),
                 cooldown_seconds: parseInt($("cool").value, 10), shutdown_after: $("off").checked };
  if (section === "games") {
    body.game_presets = gamePresets(ids);
    const several = pickedSets();
    if (several.length) body.game_sets = Object.fromEntries(several.map((g) => [g[0], g[2].map((s) => s.preset)]));
  }
  else body.stress_minutes = parseInt($("stressMin").value, 10);
  const asks = ids.filter((id) => asksSettings[id]), unset = asks.find((id) => !testSettings[id]);
  if (unset) return askSettings(asksSettings[unset]);      // ticked with Select all: its settings first
  if (asks.length) body.test_settings = Object.fromEntries(asks.map((id) => [id, testSettings[id]]));
  // a model that most likely does not fit: warned before the run too (owner, 2026-11-19, every system)
  const big = ids.filter((id) => unfitNames[id]).map((id) => unfitNames[id]);
  if (big.length && !confirm("WARNING before the run:\n\n" + big.join("\n\n") + "\n\nRun anyway?")) {
    $("message").textContent = "Nothing was run."; return;
  }
  $("message").textContent = "Starting...";
  try {
    const d = await (await call("/api/start", body)).json();
    $("message").textContent = d.text || d.error || "";
    refresh();
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
};
let skipWhat = "test", offSending = false;
$("off").addEventListener("change", async () => {
  offSending = true;
  try { $("message").textContent = (await (await call("/api/shutdown", { on: $("off").checked })).json()).text || ""; }
  catch (e) { if (e.message !== "code") $("message").textContent = "The PC does not answer."; }
  offSending = false;
  refresh();
});
$("skip").onclick = async () => {
  if (!confirm(skipWhat === "download"
      ? "Skip the download going on? Only this download ends; the next one in line starts."
      : "Skip the test going on? Only this test ends; the report says how far it got. The other tests go on.")) return;
  try { $("message").textContent = (await (await call("/api/skip", {})).json()).text || ""; refresh(); }
  catch (e) {}
};
$("stop").onclick = async () => {
  if (!lastState.shutdown_pending && !confirm("Stop the run now? The current run is cut off and stored as stopped."))
    return;
  try { $("message").textContent = (await (await call("/api/stop", {})).json()).text || ""; refresh(); }
  catch (e) {}
};
if (code) { $("code").value = code; connect(); }
</script>
</body>
</html>
"""


def _with_fonts(page: str) -> str:
    """IBM Plex inside the page, as in the reports: nothing is loaded from anywhere (owner: same look as the PC)."""
    try:
        from app.test_report import _fonts
        return page.replace("<style>", "<style>" + _fonts(), 1)
    except Exception:           # the page works with the system's fonts
        return page


PAGE = _with_fonts(PAGE)
