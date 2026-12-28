"use strict";
const $ = (id) => document.getElementById(id),
  V = $("video"),
  fmt = (n) => String(n).padStart(2, "0"),
  duration = (s) => Math.floor(s / 60) + ":" + fmt(Math.floor(s % 60)),
  fine = (s) => duration(s) + "." + Math.floor((s % 1) * 10),
  clock = (ms) => new Date(ms - 21600000).toISOString().slice(11, 23),
  clamp = (x, l, h) => Math.min(h, Math.max(l, x)),
  colors = ["#5cbdff", "#48dbac", "#ff666f", "#f7bc5a"],
  keys = Object.keys(DB.cols),
  sets = [
    [0, 1, 2, 3],
    [4, 5, 7, 8],
    [14, 15, 16, 17],
  ],
  cam =
    '<svg viewBox="0 0 24 18" fill="currentColor"><rect x="1" y="2" width="14" height="14" rx="2"/><path d="M17 6L23 2V16L17 12Z"/></svg>';
let r,
  D,
  series = sets[0].slice(),
  time = 0,
  playing = false,
  last = 0,
  mode = "runs",
  filter = "",
  zoom = false,
  lo = 0,
  hi = 1,
  drag = false,
  activeVideo = false,
  failed = false,
  cachedMaps = {},
  plotWidth = 1;
const list = () => DB[mode].filter((x) => !filter || x.driver === filter);
const status = (x) =>
  !x.clip
    ? "GPS only"
    : !DB.clips[x.clip].ok
      ? "Approx. sync"
      : x.videoEnd < x.dur
        ? "Partial video"
        : x.end < x.dur
          ? "Log ends early"
          : "Synced";
const scale = (k, v) =>
  v == null ? "—" : v.toFixed(DB.cols[k][2]) + " " + DB.cols[k][1];
function sidebar() {
  $("runs").classList.toggle("on", mode === "runs");
  $("logs").classList.toggle("on", mode === "blocks");
  $("filter").hidden = mode === "blocks";
  let prev = "";
  $("list").innerHTML = list()
    .map((x) => {
      const title =
        mode === "runs" ? x.driver : x.start.slice(0, 2) + ":00 CST";
      const label =
        title === prev ? "" : '<div class="group">' + title + "</div>";
      prev = title;
      return (
        label +
        '<button class="row ' +
        (x.clip && status(x) !== "Synced" ? "partial" : "") +
        '" data-id="' +
        x.code +
        '" title="' +
        x.driver +
        (x.inferred ? " (inferred)" : "") +
        " · " +
        x.start +
        " CST · " +
        (mode === "runs" ? status(x) : "Logger segment") +
        '"><span class="num">' +
        fmt(x.number) +
        "</span><span>" +
        x.start +
        (x.inferred ? "<sup>*</sup>" : "") +
        '</span><span class="dur">' +
        duration(x.dur) +
        "</span>" +
        (x.clip ? cam : "") +
        "</button>"
      );
    })
    .join("");
  for (const el of document.querySelectorAll(".row"))
    el.onclick = () => openRun(list().find((x) => x.code === el.dataset.id));
}
$("filter").innerHTML =
  '<option value="">All drivers</option>' +
  [...new Set(DB.runs.map((x) => x.driver))]
    .map((n) => "<option>" + n + "</option>")
    .join("");
$("filter").onchange = () => {
  filter = $("filter").value;
  sidebar();
  openRun(list().includes(r) ? r : list()[0]);
};
function modeTo(m) {
  mode = m;
  filter = "";
  $("filter").value = "";
  sidebar();
  openRun(list()[0]);
}
$("runs").onclick = () => modeTo("runs");
$("logs").onclick = () => modeTo("blocks");
function move(n) {
  const x = list()[list().indexOf(r) + n];
  if (x) openRun(x);
}
$("prev").onclick = () => move(-1);
$("next").onclick = () => move(1);
function openRun(x, at = 0) {
  pause();
  D = null;
  r = x;
  time = at;
  failed = false;
  activeVideo = false;
  zoom = false;
  $("zoom").classList.remove("on");
  const isRun = mode === "runs",
    a = list();
  $("prev").disabled = x === a[0];
  $("next").disabled = x === a[a.length - 1];
  for (const el of document.querySelectorAll(".row")) {
    const active = el.dataset.id === x.code;
    el.classList.toggle("active", active);
    if (active) el.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  $("heading").innerHTML =
    "<span>" +
    (isRun ? "R" : "B") +
    fmt(x.number) +
    "</span> &nbsp;" +
    (isRun ? x.driver + (x.inferred ? " *" : "") : "Logger");
  $("desc").textContent =
    x.start +
    " CST  /  " +
    (isRun ? "Day " + x.day : x.rows.toLocaleString() + " packets");
  $("detail").className = isRun && status(x) !== "Synced" ? "warn" : "";
  $("detail").textContent = isRun ? status(x) + "" : "Segment info";
  $("csv").hidden = !isRun;
  $("csv").href = "data/" + x.code + ".csv";
  $("scrub").max = x.dur;
  $("length").textContent = "/ " + duration(x.dur);
  $("events").textContent = "Markers · " + x.events.length;
  $("events").disabled = !x.events.length;
  $("foot").textContent = isRun
    ? (x.inferred ? "* Driver inferred from run order.  " : "") +
      (x.clip ? x.clip + "  /  " : "") +
      "Steering + left  ·  Brake scale 1,000 psi"
    : "Raw logger segment  ·  No camera assigned";
  $("peak").innerHTML = (x.peak ?? "—") + " <small>km/h</small>";
  $("accuracy").textContent =
    x.sigma != null ? "σH " + x.sigma.toFixed(2) + " m" : "No fix";
  $("accuracy").style.color = x.sigma > 3 ? "#ffb069" : "";
  $("notice").textContent = "Loading telemetry…";
  $("hud").style.visibility = "hidden";
  V.hidden = true;
  $("bigmap").hidden = false;
  $("hover").style.display = "none";
  if (x.clip) {
    V.src = "media/" + x.clip + ".mp4";
    V.playbackRate = +$("rate").value;
  } else {
    V.removeAttribute("src");
    V.load();
  }
  const script = document.createElement("script");
  script.src = "data/" + x.code + ".js";
  script.onload = () => script.remove();
  script.onerror = () => {
    if (x === r)
      $("notice").textContent =
        "Telemetry unavailable. Select this run to retry.";
  };
  document.head.appendChild(script);
}
window.loadRun = (id, data) => {
  if (id !== r.code) return;
  $("hud").style.visibility = "";
  D = data;
  cachedMaps = {};
  lo = 0;
  hi = r.dur;
  seek(time);
  plot();
  paint();
};
function ix(t) {
  let a = 0,
    b = D.ms.length - 1,
    m = t * 1000;
  while (a < b) {
    const h = (a + b + 1) >> 1;
    if (D.ms[h] <= m) a = h;
    else b = h - 1;
  }
  return a;
}
function ctx(id) {
  const el = $(id),
    w = el.clientWidth,
    h = el.clientHeight,
    k = Math.min(2, devicePixelRatio);
  if (el.width !== Math.round(w * k) || el.height !== Math.round(h * k)) {
    el.width = Math.round(w * k);
    el.height = Math.round(h * k);
  }
  const c = el.getContext("2d");
  c.setTransform(k, 0, 0, k, 0, 0);
  c.clearRect(0, 0, w, h);
  return [c, w, h];
}
function map(id, i) {
  if ($(id).hidden) return;
  const [c, w, h] = ctx(id);
  if (!w || !h) return;
  let m = cachedMaps[id];
  if (!m || m.w !== w || m.h !== h) {
    let left = Infinity,
      right = -Infinity,
      bottom = Infinity,
      top = -Infinity;
    const xy = D.lat.map((la, j) => {
      let ln = D.lon[j];
      if (
        !la ||
        !ln ||
        Math.abs(la - 30.139) > 0.005 ||
        Math.abs(ln + 97.634) > 0.006
      )
        return null;
      const x = (ln + 97.634) * 96270,
        y = (la - 30.139) * 111320;
      left = Math.min(left, x);
      right = Math.max(right, x);
      bottom = Math.min(bottom, y);
      top = Math.max(top, y);
      return [x, y];
    });
    const z = Math.min(
        (w * 0.88) / Math.max(25, right - left),
        (h * (id === "map" ? 0.8 : 0.59)) / Math.max(20, top - bottom),
      ),
      pts = xy.map(
        (p) =>
          p && [
            w / 2 + (p[0] - (left + right) / 2) * z,
            h * 0.48 - (p[1] - (top + bottom) / 2) * z,
          ],
      );
    const path = new Path2D(),
      bands = Array.from({ length: 5 }, () => new Path2D());
    let last = null;
    pts.forEach((p, j) => {
      if (p && (!last || j % 3 === 0)) {
        if (last && Math.hypot(last[0] - p[0], last[1] - p[1]) < 20 * z) {
          path.lineTo(...p);
          if (D.speed_display[j] != null) {
            const band =
              bands[clamp(Math.floor(D.speed_display[j] / 12), 0, 4)];
            band.moveTo(...last);
            band.lineTo(...p);
          }
        } else path.moveTo(...p);
        last = p;
      }
    });
    m = cachedMaps[id] = { w, h, pts, path, bands, ok: isFinite(left) };
  }
  if (!m.ok) {
    c.fillStyle = "#aab2bc";
    c.textAlign = "center";
    c.fillText("No position data", w / 2, h / 2);
    return;
  }
  c.lineJoin = c.lineCap = "round";
  c.lineWidth = id === "map" ? 2 : 3;
  c.strokeStyle = "#78889b";
  c.stroke(m.path);
  if (id === "bigmap" && mode === "runs") {
    m.bands.forEach((path, j) => {
      c.strokeStyle = ["#43689b", "#599fe8", "#57d8cd", "#f9c65c", "#ff793f"][
        j
      ];
      c.stroke(path);
    });
    c.fillStyle = "#c5d2dd";
    c.font = "12px Consolas,monospace";
    c.textAlign = "right";
    c.fillText("GPS speed · km/h", w - 19, 53);
    for (let j = 0; j < 5; j++) {
      c.fillStyle = ["#43689b", "#599fe8", "#57d8cd", "#f9c65c", "#ff793f"][j];
      c.fillRect(w - 165 + j * 30, 62, 27, 4);
      c.fillText(j === 4 ? "48+" : String(j * 12), w - 145 + j * 30, 82);
    }
  }
  if (i == null || !m.pts[i]) return;
  c.beginPath();
  for (let j = Math.max(0, i - 80); j <= i; j++)
    if (m.pts[j]) c.lineTo(...m.pts[j]);
  c.strokeStyle = "#ff884d";
  c.lineWidth = 3;
  c.stroke();
  const p = m.pts[i];
  c.beginPath();
  c.arc(...p, id === "map" ? 5 : 7, 0, Math.PI * 2);
  c.fillStyle = "#ff753c";
  c.fill();
  c.strokeStyle = "white";
  c.lineWidth = 2;
  c.stroke();
}
function labels() {
  $("labels").innerHTML = series
    .map(
      (s, j) =>
        '<div class="label"><select aria-label="Trace ' +
        (j + 1) +
        '">' +
        keys
          .map(
            (k, i) =>
              '<option value="' +
              i +
              '" ' +
              (i === s ? "selected" : "") +
              ">" +
              DB.cols[k][0] +
              "</option>",
          )
          .join("") +
        '</select><b id="val' +
        j +
        '" style="color:' +
        colors[j] +
        '"></b></div>',
    )
    .join("");
  document.querySelectorAll(".label select").forEach(
    (el, j) =>
      (el.onchange = () => {
        series[j] = +el.value;
        highlight();
        plot();
        paint();
      }),
  );
}
function highlight() {
  [...$("presets").children].forEach((e, i) =>
    e.classList.toggle("on", String(sets[i]) === String(series)),
  );
}
[...$("presets").children].forEach(
  (e, i) =>
    (e.onclick = () => {
      series = sets[i].slice();
      highlight();
      labels();
      plot();
      paint();
    }),
);
function plot() {
  if (!D) return;
  const [c, w, H] = ctx("traces"),
    h = H - 22,
    lane = h / 4,
    s = w / (hi - lo),
    X = (t) => (t - lo) * s;
  plotWidth = w;
  c.font = "11px Consolas,monospace";
  const step =
    [1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600].find((n) => n * s >= 70) ||
    900;
  for (let t = Math.ceil(lo / step) * step; t < hi; t += step) {
    const x = X(t);
    c.fillStyle = "#282d34";
    c.fillRect(x, 0, 1, h);
    c.fillStyle = "#919ba9";
    if (x < w - 32) c.fillText(duration(t), x + 3, H - 6);
  }
  if (r.clip) {
    c.fillStyle = "#e7a44317";
    if (r.videoEnd < hi) c.fillRect(Math.max(0, X(r.videoEnd)), 0, w, h);
    if (r.end < hi) c.fillRect(Math.max(0, X(r.end)), 0, w, h);
  }
  const a = ix(lo),
    b = Math.min(D.ms.length, ix(hi) + 2);
  series.forEach((num, j) => {
    const k = keys[num],
      v = D[k],
      top = j * lane;
    let max = -Infinity,
      min = Infinity;
    for (let i = a; i < b; i++)
      if (v[i] != null) {
        min = Math.min(min, v[i]);
        max = Math.max(max, v[i]);
      }
    if (!isFinite(min)) {
      min = 0;
      max = 1;
    }
    if (num === 3) {
      min = -130;
      max = 130;
    } else if (num === 1) {
      min = 0;
      max = 100;
    } else if ([0, 2, 4, 5, 6, 7, 8, 10].includes(num)) {
      min = Math.min(0, min);
      max = Math.max(max, 0);
    }
    if (min === max) {
      max++;
      min--;
    }
    const Y = (v) => top + lane - 5 - ((v - min) * (lane - 10)) / (max - min);
    c.fillStyle = "#292f36";
    c.fillRect(0, top + lane - 1, w, 1);
    if (min < 0 && max > 0) c.fillRect(0, Y(0), w, 1);
    c.strokeStyle = colors[j];
    c.lineWidth = 1.45;
    c.beginPath();
    let ok = false;
    for (let i = a; i < b; i++) {
      if (v[i] == null) {
        ok = false;
        continue;
      }
      const x = X(D.ms[i] / 1000),
        y = Y(v[i]);
      if (ok) c.lineTo(x, y);
      else c.moveTo(x, y);
      ok = true;
    }
    c.stroke();
    c.fillStyle = "#a1abb8";
    c.textAlign = "right";
    c.fillText(max.toFixed(Math.min(3, DB.cols[k][2])), w - 5, top + 12);
    c.fillText(min.toFixed(Math.min(3, DB.cols[k][2])), w - 5, top + lane - 4);
    c.textAlign = "left";
  });
  for (const [t, n] of r.events) {
    const x = X(t);
    c.fillStyle = n === "Lap marker" ? "#8895a7" : "#ff9866";
    c.fillRect(x, 0, 2, 9);
  }
}
function windowAt() {
  const len = zoom ? Math.min(30, r.dur) : r.dur;
  lo = clamp(time - len * 0.35, 0, r.dur - len);
  hi = lo + len;
  plot();
}
function paint() {
  if (!D) return;
  if (time > hi || time < lo) windowAt();
  const i = time <= r.end ? ix(time) : null,
    get = (k) => (i === null ? null : D[k][i]);
  $("clock").textContent = clock(r.t0 + time * 1000).slice(0, 10) + " CST";
  $("scrub").value = time;
  $("time").textContent = fine(time);
  $("cursor").style.left = (100 * (time - lo)) / (hi - lo) + "%";
  $("source").textContent = activeVideo
    ? "ONBOARD  /  " + r.clip
    : mode === "runs"
      ? "GPS REPLAY"
      : "LOGGER  /  " + r.code;
  $("notice").textContent = failed
    ? "Video unavailable"
    : activeVideo && V.readyState < 2
      ? "Loading onboard…"
      : i === null
        ? "Logger stopped · Video only"
        : !activeVideo && mode === "runs"
          ? r.clip
            ? "Camera stopped · GPS only"
            : "No matched footage"
          : activeVideo && !DB.clips[r.clip].ok
            ? "Approximate sync · Low yaw correlation"
            : "";
  $("hud").hidden = i === null || !$("overlay").classList.contains("on");
  const v = get("speed_display"),
    gas = get("pedal_pct"),
    brake = get("brake_front_psi"),
    angle = get("steering_deg");
  $("speed").textContent = v == null ? "—" : v.toFixed(1);
  $("gas").textContent = scale("pedal_pct", gas);
  $("brake").textContent = scale("brake_front_psi", brake);
  $("gasBar").style.width = clamp(gas, 0, 100) + "%";
  $("brakeBar").style.width = clamp(brake / 10, 0, 100) + "%";
  $("steer").style.transform = "rotate(" + -angle + "deg)";
  $("steer").style.opacity = angle == null ? 0.25 : 1;
  $("angle").textContent =
    angle == null
      ? get("steer_code") === 1
        ? "CLAMP"
        : "—"
      : (angle > 0 ? "+" : "") + angle.toFixed(0) + "°";
  for (const [id, k, unit] of [
    ["rpm", "motor_speed_rpm", "rpm"],
    ["torque", "motor_torque_nm", "N·m"],
    ["power", "power_kw", "kW"],
  ]) {
    const value = get(k);
    $(id).innerHTML =
      (value == null ? "—" : value.toFixed(id === "rpm" ? 0 : 1)) +
      " <small>" +
      unit +
      "</small>";
  }
  series.forEach(
    (n, j) => ($("val" + j).textContent = scale(keys[n], get(keys[n]))),
  );
  map("map", i);
  if (!activeVideo) map("bigmap", i);
}
function pause() {
  playing = false;
  V.pause();
  $("play").textContent = "▶";
  $("play").setAttribute("aria-label", "Play");
}
function videoPlay() {
  V.play().catch((e) => {
    if (e.name !== "AbortError" && playing && activeVideo) {
      failed = true;
      seek(time);
    }
  });
}
function seek(t) {
  if (!D) return;
  time = clamp(t, 0, r.dur);
  activeVideo =
    !!r.clip && !failed && time < r.videoEnd && time + r.offset >= 0;
  V.hidden = !activeVideo;
  $("bigmap").hidden = activeVideo;
  if (activeVideo) {
    V.currentTime = r.offset + time;
    V.playbackRate = +$("rate").value;
    if (playing && V.paused) videoPlay();
  } else V.pause();
  last = performance.now();
  paint();
}
V.onloadedmetadata = () => {
  if (r.clip && time < r.videoEnd) V.currentTime = r.offset + time;
};
V.onerror = () => {
  if (r?.clip && V.hasAttribute("src") && V.error) {
    failed = true;
    seek(time);
  }
};
V.onwaiting = () => {
  if (activeVideo) $("notice").textContent = "Buffering…";
};
V.oncanplay = () => paint();
V.onended = () => {
  if (playing && activeVideo) seek(Math.min(r.dur, r.videoEnd));
};
function toggle() {
  if (!D) return;
  if (playing) {
    pause();
    return;
  }
  if (time >= r.dur - 0.02) seek(0);
  playing = true;
  last = performance.now();
  $("play").textContent = "Ⅱ";
  $("play").setAttribute("aria-label", "Pause");
  if (activeVideo) videoPlay();
}
function frame(now) {
  if (playing) {
    if (activeVideo) {
      if (!V.seeking && V.readyState >= 2)
        time = clamp(V.currentTime - r.offset, 0, r.dur);
      if (time >= r.videoEnd) seek(time);
    } else
      time = Math.min(
        r.dur,
        time + (Math.max(0, now - last) * $("rate").value) / 1000,
      );
    last = now;
    if (time >= r.dur) pause();
    paint();
  }
  requestAnimationFrame(frame);
}
$("play").onclick = toggle;
V.onclick = toggle;
$("bigmap").onclick = toggle;
$("rate").onchange = () => (V.playbackRate = +$("rate").value);
$("sound").onclick = () => {
  V.muted = !V.muted;
  $("sound").textContent = V.muted ? "Audio off" : "Audio on";
};
$("overlay").onclick = () => {
  $("overlay").classList.toggle("on");
  paint();
};
$("scrub").oninput = (e) => seek(+e.target.value);
$("expand").onclick = () =>
  document.fullscreenElement
    ? document.exitFullscreen()
    : $("player").requestFullscreen();
$("zoom").onclick = () => {
  zoom = !zoom;
  $("zoom").classList.toggle("on", zoom);
  windowAt();
  paint();
};
const plots = $("plots");
function pos(e) {
  return clamp(
    (e.clientX - plots.getBoundingClientRect().left) / plotWidth,
    0,
    1,
  );
}
function plotSeek(e) {
  seek(lo + pos(e) * (hi - lo));
}
plots.onpointerdown = (e) => {
  if (!D) return;
  drag = true;
  plots.setPointerCapture(e.pointerId);
  plotSeek(e);
};
plots.onpointerup = plots.onpointercancel = () => (drag = false);
plots.onpointermove = (e) => {
  if (!D) return;
  if (drag) plotSeek(e);
  const p = pos(e),
    t = lo + p * (hi - lo),
    hover = $("hover"),
    i = ix(t);
  hover.style.display = "block";
  hover.style.left = 100 * p + "%";
  const event = r.events
    .filter(([s]) => Math.abs(t - s) < ((hi - lo) * 6) / plotWidth)
    .map((x) => x[1])
    .join(", ");
  hover.innerHTML =
    '<span style="' +
    (p > 0.6 ? "right" : "left") +
    ':5px">' +
    fine(t) +
    " " +
    event +
    "<br>" +
    (t > r.end
      ? "No data"
      : series
          .map(
            (n, j) =>
              '<div style="color:' +
              colors[j] +
              '">' +
              DB.cols[keys[n]][0] +
              " &nbsp; " +
              scale(keys[n], D[keys[n]][i]) +
              "</div>",
          )
          .join("")) +
    "</span>";
};
plots.onpointerleave = () => {
  $("hover").style.display = "none";
};
document.addEventListener("keydown", (e) => {
  if (
    $("modal").open ||
    e.altKey ||
    e.metaKey ||
    e.ctrlKey ||
    e.target.tagName === "SELECT"
  )
    return;
  if (e.code === "Space") {
    e.preventDefault();
    toggle();
  }
  if (e.key.toLowerCase() === "f") $("expand").click();
  if (["ArrowLeft", "ArrowRight", ",", "."].includes(e.key)) {
    e.preventDefault();
    const step = e.key.length === 1;
    if (step) pause();
    seek(
      time * 1 +
        (["ArrowLeft", ","].includes(e.key) ? -1 : 1) *
          (step ? 1001 / 30000 : 5),
    );
  }
});
new ResizeObserver(() => {
  plot();
  paint();
}).observe(plots);
new ResizeObserver(() => paint()).observe($("player"));
function show(html) {
  pause();
  $("info").innerHTML = html;
  $("modal").showModal();
}
$("close").onclick = () => $("modal").close();
$("events").onclick = () => {
  show(
    "<h2>Trackside markers</h2><p>Original logger labels. Lap markers can include partial laps and repeated triggers.</p>" +
      r.events
        .map(
          ([t, n]) =>
            '<button data-t="' + t + '">' + fine(t) + " · " + n + "</button>",
        )
        .join(""),
  );
  for (const el of $("info").querySelectorAll("button"))
    el.onclick = () => {
      $("modal").close();
      seek(+el.dataset.t);
    };
};
$("detail").onclick = () => {
  const c = DB.clips[r.clip],
    f = c?.checks;
  show(
    "<h2>" +
      r.code +
      " &nbsp; " +
      r.driver +
      "</h2><p>" +
      clock(r.t0) +
      " – " +
      clock(r.t0 + r.end * 1000) +
      " CST<br>" +
      r.rows.toLocaleString() +
      " samples · Logger B" +
      fmt(r.block) +
      "</p>" +
      (mode === "blocks"
        ? "<p>Logger segments follow packet order. Select Runs for synchronized video.</p>"
        : r.inferred
          ? "<p>Driver inferred from the team’s running order and adjacent clips. No matching footage in the drive-day folder.</p>"
          : "<p>Driver identified from the camera folder. " +
            r.clip +
            ".MP4 starts " +
            r.offset.toFixed(3) +
            " s before this run.</p><p>" +
            c.method +
            " · Speed correlation " +
            f.speed_corr[0] +
            "<br>Yaw correlation " +
            f.yaw_corr[0] +
            " · Lag difference " +
            f.speed_vs_yaw_s[0] +
            " s<br>GPS track RMS " +
            f.gps_track_rms_m[0] +
            " m after offset removal.</p>" +
            (!c.ok
              ? "<p>Approximate alignment. Yaw correlation fell below 0.85. Avoid frame-level comparisons.</p>"
              : "") +
            (c.method === "Driving window GPS"
              ? "<p>The full clip gave " +
                c.standard.checks.gps_track_rms_m[0] +
                " m RMS. The driving window passed at the same offset.</p>"
              : "") +
            (r.videoEnd < r.dur
              ? "<p>Video ends at " +
                fine(r.videoEnd) +
                ". GPS replay continues.</p>"
              : "") +
            (r.end < r.dur
              ? "<p>Telemetry ends at " +
                fine(r.end) +
                ". The last 12 seconds show video only.</p>"
              : "") +
            '<a href="media/' +
            r.clip +
            '.mp4" target="_blank">Full clip</a>') +
      "<p>GPS σH is the median reported horizontal uncertainty for this selection. It does not measure absolute accuracy.</p>",
  );
};
$("help").onclick = () =>
  show(`<h2>Orion at COTA Lot E</h2>
<p>8 December 2026 · Central Standard Time. The viewer opens on Shreyas’s run from day 93. Click the sync status to inspect the selected recording.</p>
<p>19 runs cover the track sessions. A camera icon indicates footage. Amber indicates a coverage or alignment caveat. The asterisk marks driver assignments inferred from the team’s order. Days 91 and 94 have no matching onboard video.</p>
<p>Logger contains all 260,714 packets in 34 segments. Resets and gaps over 0.5 s start new segments. Day CSV includes the main signals. Use Copy link to share the current run and playback time.</p>
<p>Select any of the four channel labels to change a plot. Drag across the traces to scrub. Zoom shows 30 seconds. White marks the playhead, orange ticks mark incidents and gray ticks mark logged lap starts. Shading marks missing video or telemetry.</p>
<p>Positive steering is left. Sensor clamp and rejected readings leave gaps. Brake bars use front pressure. Negative motor torque indicates regen. DC power uses bus voltage and current. GPS speed above 110 km/h or without fix time is hidden from the main display. The raw channel retains it.</p>
<a href="data/orion-raw.zip" download>Raw data ZIP · 78 MB</a>
<a href="data/alignment.json" target="_blank">Sync results</a>
<p>Team references may require sign-in.</p>
<a href="https://app.notion.com/p/431e26707bba814ebccdd7f97aa9aeff" target="_blank" rel="noopener">Day notes</a>
<a href="https://lhre.slack.com/archives/C091SPAJU5N/p1797922862121569?thread_ts=1797802426.933639&cid=C091SPAJU5N" target="_blank" rel="noopener">Gray’s instructions</a>`);
function fromLink() {
  const [id, t] = location.hash.slice(1).split("/");
  mode = id.startsWith("B") ? "blocks" : "runs";
  const x = DB[mode].find((item) => item.code === id);
  if (!x) mode = "runs";
  filter = "";
  $("filter").value = "";
  sidebar();
  openRun(x || DB.runs[4], x ? clamp(Number(t) || 0, 0, x.dur) : 36);
}
let resetCopy;
$("copy").onclick = async () => {
  const url = new URL(location.href);
  url.hash = r.code + "/" + time.toFixed(3);
  try {
    await navigator.clipboard.writeText(url.href);
    $("copy").textContent = "Copied";
    clearTimeout(resetCopy);
    resetCopy = setTimeout(() => ($("copy").textContent = "Copy link"), 1800);
  } catch {
    prompt("Copy this replay link", url.href);
  }
};
window.addEventListener("hashchange", fromLink);
labels();
fromLink();
requestAnimationFrame(frame);
