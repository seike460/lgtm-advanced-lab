// 図の土台（外部ライブラリなし。オフラインで描ける）。
// 使い方は figures/README.md。静止画なのでホバーは作らない。
(function (global) {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  /** SVG 要素を作る。attrs の undefined は無視する。 */
  function el(name, attrs, text) {
    const e = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) e.setAttribute(k, v);
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function add(parent, name, attrs, text) { const e = el(name, attrs, text); parent.appendChild(e); return e; }

  /** JSON を読む。失敗したら例外 */
  async function load(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(url + " " + r.status);
    return r.json();
  }
  /** 先頭から順に試して、最初に読めたものを { data, url } で返す */
  async function loadFirst(urls) {
    for (const u of urls) { try { return { data: await load(u), url: u }; } catch (_) { /* 次へ */ } }
    throw new Error("読み込めません: " + urls.join(", "));
  }

  // ---- 数の表記 ----
  const fmt = {
    int: (n) => Math.round(n).toLocaleString("en-US"),
    /** 1.2万、3,400 のように。1 万未満は 3 桁区切り */
    man: (n) => (Math.abs(n) >= 10000 ? (n / 10000).toFixed(Math.abs(n) >= 100000 ? 0 : 1).replace(/\.0$/, "") + "万" : fmt.int(n)),
    pct: (r, d = 0) => (r * 100).toFixed(d) + "%",
    ms: (v) => (v >= 1000 ? fmt.sec(v / 1000) : (v < 10 ? v.toFixed(1) : Math.round(v)) + " ms"),
    sec: (v) => (v < 10 ? v.toFixed(1) : Math.round(v)) + " 秒",
    mib: (v) => (v >= 1024 ? (v / 1024).toFixed(1) + " GiB" : (v < 10 ? v.toFixed(1) : Math.round(v)) + " MiB"),
    num: (v, d = 1) => (Number.isInteger(v) ? fmt.int(v) : v.toFixed(d)),
  };

  // ---- 尺度と目盛り ----
  function linear(d0, d1, r0, r1) {
    const f = (v) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);
    f.domain = [d0, d1]; f.range = [r0, r1];
    return f;
  }
  /** 0 から max までのきりのよい目盛り（1・2・5 刻み） */
  function ticks(max, count = 4) {
    const raw = max / count, p = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const step = [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) || p;
    const out = []; for (let v = 0; v <= max + step * 0.001; v += step) out.push(v);
    return out;
  }

  // ---- 枠 ----
  /** 図の枠を作り、描画域の SVG と寸法を返す。題名は全角 34 字まで。 */
  function frame({ title, sub, foot }) {
    const fig = document.getElementById("figure");
    fig.innerHTML = "";
    const h = (cls, tag, t) => { const e = document.createElement(tag); e.className = cls; e.textContent = t || ""; fig.appendChild(e); return e; };
    const t = h("f-title", "h1", title);
    h("f-sub", "p", sub);
    const plot = h("f-plot", "div");
    h("f-foot", "p", foot);
    if ([...title].length > 34) console.warn("題名が 34 字を超えています: " + title);
    const w = Math.round(plot.clientWidth), hh = Math.round(plot.clientHeight);
    const svg = add(plot, "svg", { viewBox: `0 0 ${w} ${hh}`, width: w, height: hh });
    return { svg, w, h: hh, setTitle: (s) => { t.textContent = s; }, el: fig };
  }
  /** 描画の完了を render.sh に知らせる */
  function done() { document.body.setAttribute("data-ready", "1"); }
  /** 失敗したときも画面に出す（真っ白の PNG を作らない） */
  function fail(e) {
    document.body.setAttribute("data-ready", "error");
    document.body.innerHTML = '<pre style="color:#dc3c3d;font-size:14px;padding:16px">' + String(e && e.stack || e) + "</pre>";
  }

  // ---- 部品 ----
  const text = (p, x, y, s, o = {}) => add(p, "text", { x, y, "text-anchor": o.anchor || "start", "dominant-baseline": o.base || "central", class: o.cls || "", style: o.style, fill: o.fill }, s);
  const line = (p, x1, y1, x2, y2, o = {}) => add(p, "line", { x1, y1, x2, y2, stroke: o.stroke || css("--grid"), "stroke-width": o.w || 1, "stroke-dasharray": o.dash, "stroke-linecap": "round" });
  const rect = (p, x, y, w, h, o = {}) => add(p, "rect", { x, y, width: Math.max(w, 0), height: Math.max(h, 0), rx: o.rx ?? 0, fill: o.fill || "none", stroke: o.stroke, "stroke-width": o.sw });
  const dot = (p, x, y, color, r = 4) => { add(p, "circle", { cx: x, cy: y, r: r + 2, fill: css("--surface") }); return add(p, "circle", { cx: x, cy: y, r, fill: color }); };
  /** 横棒。左端は四角、データ側の端だけ角丸（4px）。 */
  function hbar(p, x, y, w, h, color) {
    if (w <= 0) return null;
    const r = Math.min(4, w, h / 2);
    return add(p, "path", { d: `M${x},${y} H${x + w - r} a${r},${r} 0 0 1 ${r},${r} V${y + h - r} a${r},${r} 0 0 1 ${-r},${r} H${x} Z`, fill: color });
  }
  /** 縦棒。下端は四角、上端だけ角丸 */
  function vbar(p, x, y, w, h, color) {
    if (h <= 0) return null;
    const r = Math.min(4, h, w / 2);
    return add(p, "path", { d: `M${x},${y + h} V${y + r} a${r},${r} 0 0 1 ${r},${-r} H${x + w - r} a${r},${r} 0 0 1 ${r},${r} V${y + h} Z`, fill: color });
  }
  /** 折れ線（2px、丸い継ぎ目） */
  function polyline(p, pts, color) {
    return add(p, "polyline", { points: pts.map((q) => q.join(",")).join(" "), fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" });
  }
  /** 矢印の先（defs に 1 度だけ作る）。色ごとに id を返す */
  function marker(svg, color) {
    const id = "ah-" + color.replace(/[^a-z0-9]/gi, "");
    if (!svg.querySelector("#" + id)) {
      let defs = svg.querySelector("defs"); if (!defs) defs = svg.insertBefore(el("defs"), svg.firstChild);
      const m = add(defs, "marker", { id, viewBox: "0 0 10 10", refX: 8.5, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse" });
      add(m, "path", { d: "M0,1 L9,5 L0,9 Z", fill: color });
    }
    return id;
  }
  /** 矢印。points は [[x,y],...]（折れ線）。halo=true で白縁を付け、交差を橋に見せる */
  function arrow(svg, p, pts, o = {}) {
    const color = o.color || css("--neutral"), id = marker(svg, color);
    const d = (pts.length === 3 && o.curve) ? `M${pts[0]} Q${pts[1]} ${pts[2]}` : "M" + pts.map((q) => q.join(",")).join(" L");
    if (o.halo) add(p, "path", { d, fill: "none", stroke: css("--surface"), "stroke-width": (o.w || 2) + 4, "stroke-linecap": "round" });
    return add(p, "path", { d, fill: "none", stroke: color, "stroke-width": o.w || 2, "stroke-dasharray": o.dash, "stroke-linecap": "round", "stroke-linejoin": "round", "marker-end": `url(#${id})`, "marker-start": o.both ? `url(#${id})` : undefined });
  }
  /** 角丸の箱 + 文字。lines は文字列の配列（1 行目は太字） */
  function box(p, x, y, w, h, o = {}) {
    rect(p, x, y, w, h, { rx: o.rx ?? 6, fill: o.fill || css("--neutral-soft"), stroke: o.stroke || css("--axis"), sw: o.sw || 1 });
    const lines = o.lines || [], lh = o.lh || 16, y0 = y + h / 2 - ((lines.length - 1) * lh) / 2;
    lines.forEach((s, i) => text(p, o.anchor === "start" ? x + 10 : x + w / 2, y0 + i * lh, s, { anchor: o.anchor || "middle", cls: (i === 0 ? "t-b " : "t-2 t-sm ") + (o.cls || "") }));
  }
  /** 小さな札（実験番号など）。幅は文字数から見積もる */
  function pill(p, x, y, s, o = {}) {
    const w = o.w || [...s].reduce((a, c) => a + (c.charCodeAt(0) > 255 ? 13.5 : 7.4), 0) + 14, h = o.h || 18;
    rect(p, x, y, w, h, { rx: h / 2, fill: o.fill || css("--surface"), stroke: o.stroke, sw: 1.5 });
    text(p, x + w / 2, y + h / 2 + 0.5, s, { anchor: "middle", cls: "t-sm " + (o.cls || "") });
    return w;
  }
  /** 横の目盛り（縦のヘアライン + 下の数字） */
  function xAxis(p, scale, tickValues, y0, y1, formatter = fmt.int) {
    tickValues.forEach((v) => { const x = scale(v); line(p, x, y0, x, y1, { stroke: css("--grid") }); text(p, x, y1 + 11, formatter(v), { anchor: "middle", cls: "t-2 t-sm" }); });
  }

  global.Kit = { css, el, add, load, loadFirst, fmt, linear, ticks, frame, done, fail, text, line, rect, dot, hbar, vbar, polyline, marker, arrow, box, pill, xAxis };
})(window);
