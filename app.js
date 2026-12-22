(function () {
"use strict";
var REFRESH_MS = 15000;
var S = null, lastError = "";
var $ = function (id) { return document.getElementById(id); };
function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); }
function n(v) { v = Number(v); return isFinite(v) ? v : 0; }
function fmt(v, d) { if (v === null || v === undefined) return "–"; return Number(v).toLocaleString("en-US", {minimumFractionDigits: d || 0, maximumFractionDigits: d || 0}); }
function usd(v, d) { return v === null || v === undefined ? "–" : "$" + fmt(v, d === undefined ? 2 : d); }
function dur(s) {
  if (s === null || s === undefined) return "–";
  s = Math.max(0, Math.round(s));
  var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return h ? h + " h " + m + " min" : m ? m + " min " + (s % 60) + " s" : s + " s";
}
function clock(t) { var d = new Date(t); return isNaN(d) ? "–" : d.toLocaleString("en-GB", {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"}); }
var STATE = {running: "Running", done: "Done", budget_stop: "Stopped at budget", error: "Error / interrupted", idle: "Not running"};

function bar(name, parts, total, label) {
  var segs = parts.map(function (p) {
    var w = total > 0 ? 100 * n(p.v) / total : 0;
    return w > 0 ? '<span class="seg ' + p.c + '" style="width:' + w.toFixed(2) + '%" data-tip="' + esc(name + ": " + p.t + " " + fmt(p.v, p.d || 0)) + '"></span>' : "";
  }).join("");
  return '<div class="bar-row"><span class="n">' + esc(name) + '</span><span class="track" role="img" aria-label="' + esc(name + " " + label) + '">' + segs + '</span><span class="v">' + esc(label) + "</span></div>";
}
function legend(items) {
  return '<div class="legend">' + items.map(function (i) { return '<span><span class="key ' + i[0] + '"></span>' + esc(i[1]) + "</span>"; }).join("") + "</div>";
}
function kpi(label, value, sub) { return '<div class="kpi"><div class="l">' + esc(label) + '</div><div class="v">' + esc(value) + '</div><div class="s">' + esc(sub || "") + "</div></div>"; }
function money(rows) {
  var max = Math.max.apply(null, rows.map(function (r) { return n(r.usd); }).concat([0]));
  return rows.length ? rows.map(function (r) { return bar(r.name, [{v: r.usd, c: "done", t: "USD", d: 4}], max, usd(r.usd, 3) + " · " + fmt(r.calls) + " calls"); }).join("") : '<p class="muted">No model calls yet.</p>';
}

function line(el, points, key, format) {
  if (points.length < 2) { el.innerHTML = '<p class="muted">Not enough data yet.</p>'; return; }
  var W = Math.max(300, el.clientWidth || 500), H = 180, L = 46, R = 10, T = 10, B = 22;
  var t0 = Date.parse(points[0].t), t1 = Date.parse(points[points.length - 1].t) || t0 + 1;
  var max = Math.max.apply(null, points.map(function (p) { return n(p[key]); }).concat([1e-9]));
  var x = function (p) { return L + (W - L - R) * (Date.parse(p.t) - t0) / Math.max(1, t1 - t0); };
  var y = function (v) { return T + (H - T - B) * (1 - v / max); };
  var g = "";
  [0, 0.5, 1].forEach(function (f) {
    g += '<line class="grid-line" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(max * f) + '" y2="' + y(max * f) + '"/>' +
         '<text x="' + (L - 6) + '" y="' + (y(max * f) + 4) + '" text-anchor="end">' + esc(format(max * f)) + "</text>";
  });
  var d = points.map(function (p, i) { return (i ? "L" : "M") + x(p).toFixed(1) + " " + y(n(p[key])).toFixed(1); }).join("");
  var last = points[points.length - 1];
  el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc("Line chart, latest value " + format(n(last[key]))) + '">' + g +
    '<text x="' + L + '" y="' + (H - 6) + '">' + esc(clock(t0)) + '</text><text x="' + (W - R) + '" y="' + (H - 6) + '" text-anchor="end">' + esc(clock(t1)) + "</text>" +
    '<path class="data" d="' + d + '"/><line class="cross" y1="' + T + '" y2="' + (H - B) + '" visibility="hidden"/>' +
    '<circle class="dot" r="5" cx="' + x(last) + '" cy="' + y(n(last[key])) + '"/></svg>';
  var svg = el.firstChild, cross = svg.querySelector(".cross"), dot = svg.querySelector(".dot");
  svg.onmousemove = function (ev) {
    var box = svg.getBoundingClientRect(), px = (ev.clientX - box.left) * W / box.width, best = points[0];
    points.forEach(function (p) { if (Math.abs(x(p) - px) < Math.abs(x(best) - px)) best = p; });
    cross.setAttribute("x1", x(best)); cross.setAttribute("x2", x(best)); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(best)); dot.setAttribute("cy", y(n(best[key])));
    tip(clock(best.t) + " · " + format(n(best[key])), ev);
  };
  svg.onmouseleave = function () { cross.setAttribute("visibility", "hidden"); dot.setAttribute("cx", x(last)); dot.setAttribute("cy", y(n(last[key]))); tip(""); };
}

function tip(text, ev) {
  var t = $("tip");
  if (!text) { t.hidden = true; return; }
  t.textContent = text; t.hidden = false;
  t.style.left = Math.min(window.innerWidth - t.offsetWidth - 8, ev.clientX + 12) + "px";
  t.style.top = (ev.clientY + 14) + "px";
}

function render() {
  if (!S) { $("banner").textContent = lastError; return; }
  if (S.privacy_block) {                       // figures withheld: show the state, none of the old numbers
    $("state").textContent = STATE[S.run.state] || S.run.state; $("state").setAttribute("data-state", S.run.state);
    $("message").textContent = $("banner").textContent = S.run.message; $("meta").textContent = "";
    document.querySelector("main").hidden = true;
    return;
  }
  document.querySelector("main").hidden = false;
  var r = S.run, l = S.leads, c = S.cost, f = S.fill;
  var age = (Date.now() - Date.parse(S.generated_at)) / 1000;
  $("state").textContent = STATE[r.state] || r.state; $("state").setAttribute("data-state", r.state);
  $("message").textContent = r.message || "";
  $("banner").textContent = lastError ? lastError : (r.state === "running" && age > 3 * n(r.interval_s) ? "status.json is " + dur(age) + " old: is the run still alive?" : "");
  $("meta").innerHTML = [["Phase", r.phase || "–"], ["Started", r.started_at ? clock(r.started_at) : "–"], ["Elapsed", dur(r.elapsed_s)],
    ["ETA (lead phase)", r.state === "running" ? dur(r.eta_s) : "–"], ["Updated", clock(S.generated_at)]]
    .map(function (p) { return "<div><dt>" + esc(p[0]) + "</dt><dd>" + esc(p[1]) + "</dd></div>"; }).join("");
  $("kpis").innerHTML = kpi("Discovered", fmt(l.discovered), fmt(l.entities) + " legal entities") +
    kpi("Eligible", fmt(l.eligible), fmt(l.excluded) + " excluded · " + fmt(l.review) + " review · " + fmt(l.undecided) + " undecided") +
    kpi("Leads done", fmt(l.done), fmt(l.in_flight) + " in flight · " + fmt(l.queued) + " queued · " + fmt(l.failed) + " failed") +
    kpi("Spent", usd(c.spent_usd), "cap " + usd(c.cap_usd, 0) + " · cold-equivalent " + usd(c.cold_usd)) +
    kpi("Projected at finish", usd(c.projected_usd), c.per_lead_usd === null ? "using pilot cost per lead" : usd(c.per_lead_usd, 3) + " per lead") +
    kpi("Filled core fields", fmt(f.avg_core, 1) + " / " + fmt(f.core_total), "optional " + fmt(f.avg_optional, 1) + " / " + fmt(f.optional_total) + " · " + fmt(f.needs_review) + " need review");
  var total = l.done + l.in_flight + l.failed + l.queued;
  $("leadbar").innerHTML = bar("Leads", [{v: l.done, c: "done", t: "done"}, {v: l.in_flight, c: "run", t: "in flight"}, {v: l.failed, c: "err", t: "failed"}, {v: l.queued, c: "queued", t: "queued"}], total, fmt(l.done) + " / " + fmt(total)) +
    legend([["", "done " + l.done], ["run", "in flight " + l.in_flight], ["err", "failed " + l.failed], ["queued", "queued " + l.queued]]) +
    bar("Budget", [{v: c.spent_usd, c: "done", t: "USD", d: 2}], n(c.cap_usd), usd(c.spent_usd) + " / " + usd(c.cap_usd, 0));
  $("pre").innerHTML = S.pre_phase.map(function (p) { return bar(p.name, [{v: p.done, c: "done", t: "done"}], p.total, fmt(p.done) + " / " + fmt(p.total)); }).join("");
  $("steps").innerHTML = S.steps.map(function (s) {
    return bar(s.step, [{v: s.done, c: "done", t: "done"}, {v: s.running, c: "run", t: "running"}, {v: s.error, c: "err", t: "error"}], s.total,
      fmt(s.done) + " / " + fmt(s.total) + (s.error ? " · " + s.error + " err" : ""));
  }).join("") + legend([["", "done"], ["run", "running"], ["err", "error"]]);
  line($("tl-done"), S.timeline, "done", function (v) { return fmt(v); });
  line($("tl-cost"), S.timeline, "cost_usd", function (v) { return usd(v); });
  $("cost-step").innerHTML = money(c.by_step);
  $("cost-model").innerHTML = money(c.by_model);
  $("fill").innerHTML = f.by_group.map(function (g) { return bar(g.group, [{v: g.found_pct, c: "done", t: "% filled", d: 1}], 100, fmt(g.found_pct) + "% of " + g.fields); }).join("");
  var res = S.resources || {};
  $("ba").innerHTML = [["BA requests", fmt(S.ba.requests)], ["429 responses", fmt(S.ba.r429)], ["Lookups queued / finished", fmt(S.ba.queued) + " / " + fmt(S.ba.done)],
    ["Served from caches", usd(c.saved_usd)], ["Memory (" + (res.mem_metric || "PSS") + ")", res.mem_mb === undefined ? "–" : fmt(res.mem_mb) + " MB"],
    ["Browsers rendering", res.browsers === undefined ? "–" : res.browsers + " of " + res.browsers_max]]
    .map(function (p) { return "<dt>" + esc(p[0]) + "</dt><dd>" + esc(p[1]) + "</dd>"; }).join("");
  var max = Math.max.apply(null, S.states.map(function (s) { return s.eligible; }).concat([1]));
  $("states").innerHTML = '<thead><tr><th scope="col">State</th><th scope="col" class="num">Candidates</th><th scope="col" class="num">Eligible</th><th scope="col" class="num">Done</th><th scope="col">Done of eligible</th></tr></thead><tbody>' +
    S.states.map(function (s) {
      return '<tr><th scope="row">' + esc(s.state) + '</th><td class="num">' + fmt(s.candidates) + '</td><td class="num">' + fmt(s.eligible) + '</td><td class="num">' + fmt(s.done) +
        '</td><td><div class="track" style="width:' + Math.max(2, 100 * s.eligible / max).toFixed(1) + '%"><span class="seg" style="width:' + (s.eligible ? 100 * s.done / s.eligible : 0).toFixed(1) + '%"></span></div></td></tr>';
    }).join("") + "</tbody>";
  $("errors").innerHTML = S.errors.length ? '<thead><tr><th scope="col">Time</th><th scope="col">Step</th><th scope="col">Error</th></tr></thead><tbody>' +
    S.errors.map(function (e) { return "<tr><td>" + esc(clock(e.t)) + "</td><td>" + esc(e.step) + "</td><td>" + esc(e.message) + "</td></tr>"; }).join("") + "</tbody>" : "<tbody><tr><td>No errors.</td></tr></tbody>";
}

function load() {
  fetch("status.json?" + Date.now(), {cache: "no-store"})
    .then(function (res) { if (!res.ok) throw new Error("HTTP " + res.status); return res.json(); })
    .then(function (data) { S = data; lastError = ""; })
    .catch(function (e) { lastError = location.protocol === "file:" ? "Open this page through the local server: scripts/dashboard.sh" : "status.json not readable (" + e.message + "), retrying."; })
    .then(render);
}
document.addEventListener("mouseover", function (ev) { var t = ev.target.getAttribute && ev.target.getAttribute("data-tip"); if (t) tip(t, ev); });
document.addEventListener("mouseout", function (ev) { if (ev.target.getAttribute && ev.target.getAttribute("data-tip")) tip(""); });
window.addEventListener("resize", render);
load();
setInterval(load, REFRESH_MS);
})();
