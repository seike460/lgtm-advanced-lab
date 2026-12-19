// 図 F7（4 枚組）の共通部分。各 HTML は F7.build の引数（画像・枠の位置・文言）だけを持つ。
// 画面の全体（撮った画像 1800×1043）は等倍で載せる。拡大は同じ画像から CSS で切り出す（別撮りしない）。
(function () {
  "use strict";
  // 脚注はここ 1 か所で変える
  const FOOT = "画面: Grafana 13.4.0（手元の環境、1800×1043）。データ: デモアプリ（apps/）への負荷";

  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

  window.F7 = {
    build(cfg) {
      const root = document.getElementById("f7");
      root.appendChild(el("h1", "", cfg.title));
      const sub = el("div", "sub");
      sub.appendChild(el("span", "num", String(cfg.n)));
      sub.appendChild(el("span", "t", cfg.sub));
      sub.appendChild(el("span", "pos", cfg.n + "/4"));
      root.appendChild(sub);

      const c = cfg.crop;
      const full = el("div", "full");
      const img = el("img"); img.src = cfg.img; img.alt = "";
      full.appendChild(img);
      const mark = el("div", "mark");
      Object.assign(mark.style, { left: c.x - 6 + "px", top: c.y - 6 + "px", width: c.w + 12 + "px", height: c.h + 12 + "px" });
      full.appendChild(mark);
      root.appendChild(full);

      root.appendChild(el("div", "cap", "橙の枠の中を拡大"));
      const zoom = el("div", "zoom");
      Object.assign(zoom.style, { width: Math.round(c.w * cfg.scale) + "px", height: Math.round(c.h * cfg.scale) + "px" });
      const zimg = el("img"); zimg.src = cfg.img; zimg.alt = "";
      Object.assign(zimg.style, { width: 1800 * cfg.scale + "px", left: -c.x * cfg.scale + "px", top: -c.y * cfg.scale + "px" });
      zoom.appendChild(zimg);
      root.appendChild(zoom);

      if (cfg.facts) {
        // 実測の帯: 札「実測」＋ 1〜2 行の文。要素は文字列、{ b: 太字 }、{ code: 等幅 }
        const band = el("div", "facts");
        band.appendChild(el("span", "tag", "実測"));
        const body = el("div", "body");
        cfg.facts.forEach((row) => {
          const p = el("p");
          row.forEach((seg) => {
            if (typeof seg === "string") p.appendChild(document.createTextNode(seg));
            else if (seg.b !== undefined) p.appendChild(el("b", "", seg.b));
            else p.appendChild(el("code", "", seg.code));
          });
          body.appendChild(p);
        });
        band.appendChild(body);
        root.appendChild(band);
      }

      if (cfg.next) {
        const nx = el("div", "next");
        nx.appendChild(el("span", "ar", "↓"));
        const s = el("span"); s.appendChild(document.createTextNode("次: "));
        s.appendChild(el("b", "", cfg.next)); s.appendChild(document.createTextNode(" を押す"));
        nx.appendChild(s);
        root.appendChild(nx);
      }
      root.appendChild(el("p", "foot", FOOT));
      Promise.all([...document.images].map((i) => i.decode().catch(() => {}))).then(() => Kit.done());
    },
  };
})();
