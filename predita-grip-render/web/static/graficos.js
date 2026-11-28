/* Gráficos em SVG sem dependências externas.
   G.linhas  -> séries x/y com cruz de mira e dica ao passar o mouse
   G.faixas  -> uma faixa por piloto com os stints (estratégia de pneus)
   G.barras  -> barras horizontais
   G.grade   -> células por volta (votos e decisão do decisor) */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const COMPOSTO = {
    SOFT: { cor: "var(--macio)", letra: "S", nome: "Macio" },
    MEDIUM: { cor: "var(--medio)", letra: "M", nome: "Médio" },
    HARD: { cor: "var(--duro)", letra: "H", nome: "Duro" },
    INTERMEDIATE: { cor: "var(--inter)", letra: "I", nome: "Intermediário" },
    WET: { cor: "var(--chuva)", letra: "W", nome: "Chuva" },
  };
  const semComposto = { cor: "var(--fraco)", letra: "?", nome: "Desconhecido" };

  function el(tag, atr = {}, pai) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(atr)) if (v !== undefined && v !== null) n.setAttribute(k, v);
    if (pai) pai.appendChild(n);
    return n;
  }
  function texto(pai, x, y, t, atr = {}) {
    const n = el("text", { x, y, ...atr }, pai);
    n.textContent = t;
    return n;
  }
  function escala(d0, d1, r0, r1, log) {
    if (log) {
      const a = Math.log10(d0), b = Math.log10(d1);
      const f = (v) => r0 + ((Math.log10(Math.max(v, d0)) - a) / (b - a || 1)) * (r1 - r0);
      f.inv = (p) => Math.pow(10, a + ((p - r0) / (r1 - r0)) * (b - a));
      return f;
    }
    const f = (v) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);
    f.inv = (p) => d0 + ((p - r0) / (r1 - r0)) * (d1 - d0);
    return f;
  }
  function marcas(min, max, n = 5) {
    const passo0 = (max - min) / n || 1;
    const mag = Math.pow(10, Math.floor(Math.log10(passo0)));
    const passo = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((p) => p >= passo0) || passo0;
    const out = [];
    for (let v = Math.ceil(min / passo) * passo; v <= max + passo * 1e-9; v += passo) out.push(+v.toFixed(10));
    return out;
  }
  function marcasLog(min, max) {
    const out = [];
    for (let e = Math.floor(Math.log10(min)); e <= Math.ceil(Math.log10(max)); e++) {
      const v = Math.pow(10, e);
      if (v >= min * 0.999 && v <= max * 1.001) out.push(v);
    }
    return out;
  }
  const fmt = (v, casas = 2) =>
    v === null || v === undefined || Number.isNaN(v) ? "–" :
      Number(v).toLocaleString("pt-BR", { maximumFractionDigits: casas, minimumFractionDigits: 0 });

  const dica = () => document.getElementById("dica");
  function mostrarDica(html, ev) {
    const d = dica();
    d.innerHTML = html;
    d.hidden = false;
    const w = d.offsetWidth, h = d.offsetHeight;
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + w > window.innerWidth - 8) x = ev.clientX - w - 14;
    if (y + h > window.innerHeight - 8) y = ev.clientY - h - 14;
    d.style.left = x + "px";
    d.style.top = y + "px";
  }
  const esconderDica = () => { dica().hidden = true; };

  function preparar(alvo, altura) {
    const c = typeof alvo === "string" ? document.getElementById(alvo) : alvo;
    c.innerHTML = "";
    const largura = Math.max(c.clientWidth || 800, 300);
    const svg = el("svg", { viewBox: `0 0 ${largura} ${altura}`, role: "img" }, c);
    return { c, svg, largura };
  }
  function vazio(alvo, msg) {
    const c = typeof alvo === "string" ? document.getElementById(alvo) : alvo;
    c.innerHTML = `<p class="vazio">${msg}</p>`;
  }

  // ===================================================================== linhas
  function linhas(alvo, cfg) {
    const altura = cfg.altura || 300;
    const { svg, largura } = preparar(alvo, altura);
    const m = { l: 56, r: cfg.margemDireita ?? 96, t: 14, b: 42 };
    const series = cfg.series.filter((s) => s.pontos && s.pontos.length);
    const todosX = series.flatMap((s) => s.pontos.map((p) => p[0]));
    const todosY = series.flatMap((s) => s.pontos.map((p) => p[1]).concat((s.faixa || []).flatMap((f) => [f[1], f[2]])))
      .filter((v) => v !== null && Number.isFinite(v) && (!cfg.y?.log || v > 0));
    if (!todosX.length) return vazio(alvo, cfg.vazio || "Sem dados para mostrar.");
    const xmin = cfg.x?.min ?? Math.min(...todosX), xmax = cfg.x?.max ?? Math.max(...todosX);
    let ymin = cfg.y?.min ?? Math.min(...todosY), ymax = cfg.y?.max ?? Math.max(...todosY);
    if (!cfg.y?.log && cfg.y?.min === undefined) { const pad = (ymax - ymin) * 0.06 || 1; ymin -= pad; ymax += pad; }
    if (cfg.y?.log) { ymin = Math.max(ymin, cfg.y?.minLog ?? 1e-4); }
    const X = escala(xmin, xmax, m.l, largura - m.r);
    const Y = escala(ymin, ymax, altura - m.b, m.t, cfg.y?.log);

    const grade = el("g", { class: "g-grade" }, svg);
    const eixo = el("g", { class: "g-eixo" }, svg);
    const ty = cfg.y?.log ? marcasLog(ymin, ymax) : marcas(ymin, ymax, 5);
    ty.forEach((v) => {
      el("line", { x1: m.l, x2: largura - m.r, y1: Y(v), y2: Y(v) }, grade);
      texto(eixo, m.l - 8, Y(v) + 4, cfg.y?.log ? fmt(v, 6) : fmt(v, cfg.y?.casas ?? 2), { "text-anchor": "end" });
    });
    marcas(xmin, xmax, Math.min(10, Math.round((largura - m.l - m.r) / 70))).forEach((v) => {
      if (cfg.x?.inteiro && !Number.isInteger(v)) return;
      texto(eixo, X(v), altura - m.b + 18, fmt(v, 1), { "text-anchor": "middle" });
    });
    el("line", { x1: m.l, x2: largura - m.r, y1: altura - m.b, y2: altura - m.b }, eixo);
    if (cfg.x?.titulo) texto(svg, (m.l + largura - m.r) / 2, altura - 6, cfg.x.titulo, { class: "g-titulo-eixo", "text-anchor": "middle" });
    if (cfg.y?.titulo) texto(svg, 14, (m.t + altura - m.b) / 2, cfg.y.titulo,
      { class: "g-titulo-eixo", "text-anchor": "middle", transform: `rotate(-90 14 ${(m.t + altura - m.b) / 2})` });

    const idClip = "clip" + Math.random().toString(36).slice(2, 9);
    const cp = el("clipPath", { id: idClip }, el("defs", {}, svg));
    el("rect", { x: m.l, y: m.t - 6, width: largura - m.l - m.r + 6, height: altura - m.t - m.b + 6 }, cp);
    const camada = el("g", { "clip-path": `url(#${idClip})` }, svg);
    (cfg.linhasY || []).forEach((r) => {
      el("line", { x1: m.l, x2: largura - m.r, y1: Y(r.y), y2: Y(r.y), stroke: "var(--fraco)", "stroke-dasharray": "5 4" }, svg);
      texto(svg, largura - m.r - 4, Y(r.y) - 6, r.texto, { class: "g-rotulo", "text-anchor": "end" });
    });
    (cfg.marcasX || []).forEach((r) => {
      el("line", { x1: X(r.x), x2: X(r.x), y1: m.t, y2: altura - m.b, stroke: r.cor || "var(--alerta)", "stroke-width": 1.5, "stroke-dasharray": r.tracejado ? "4 3" : null }, svg);
      if (r.texto) texto(svg, X(r.x) + 4, m.t + 10, r.texto, { class: "g-rotulo" });
    });

    series.forEach((s) => {
      if (s.faixa && s.faixa.length) {
        const ida = s.faixa.map((f) => `${X(f[0])},${Y(f[2])}`);
        const volta = s.faixa.slice().reverse().map((f) => `${X(f[0])},${Y(f[1])}`);
        el("polygon", { points: ida.concat(volta).join(" "), fill: s.cor, "fill-opacity": 0.14 }, camada);
      }
      const pts = s.pontos.filter((p) => p[1] !== null && Number.isFinite(p[1]) && (!cfg.y?.log || p[1] > 0));
      if (!pts.length) return;
      let d = "";
      pts.forEach((p, i) => {
        const x = X(p[0]), y = Y(p[1]);
        if (i === 0) d += `M${x},${y}`;
        else if (s.passo) d += `H${x}V${y}`;
        else d += `L${x},${y}`;
      });
      el("path", { d, fill: "none", stroke: s.cor, "stroke-width": s.largura || 2, "stroke-dasharray": s.tracejado ? "6 4" : null,
        "stroke-opacity": s.opacidade ?? 1, "stroke-linejoin": "round", "stroke-linecap": "round" }, camada);
      (s.pontosDestacados || []).forEach((p) => {
        el("circle", { cx: X(p[0]), cy: Y(p[1]), r: 4.5, fill: s.cor, stroke: "var(--painel)", "stroke-width": 2 }, svg);
      });
      if (s.rotuloFim) {
        const u = pts[pts.length - 1];
        el("circle", { cx: X(u[0]), cy: Y(u[1]), r: 4, fill: s.cor, stroke: "var(--painel)", "stroke-width": 2 }, svg);
        texto(svg, X(u[0]) + 8, Y(u[1]) + 4 + (s.deslocRotulo || 0), s.rotuloFim, { class: "g-direto" });
      }
    });

    // camada de interação
    const xs = [...new Set(todosX)].sort((a, b) => a - b);
    const cruz = el("line", { class: "g-cruz", y1: m.t, y2: altura - m.b, visibility: "hidden" }, svg);
    const pontosHover = el("g", {}, svg);
    const alvoR = el("rect", { class: "g-alvo", x: m.l, y: m.t, width: largura - m.l - m.r, height: altura - m.t - m.b }, svg);
    const mover = (ev) => {
      const r = svg.getBoundingClientRect();
      const px = ((ev.clientX - r.left) / r.width) * largura;
      const xv = X.inv(px);
      let melhor = xs[0];
      for (const v of xs) if (Math.abs(v - xv) < Math.abs(melhor - xv)) melhor = v;
      cruz.setAttribute("x1", X(melhor)); cruz.setAttribute("x2", X(melhor)); cruz.setAttribute("visibility", "visible");
      pontosHover.innerHTML = "";
      const linhasDica = [];
      series.forEach((s) => {
        const p = s.pontos.find((q) => q[0] === melhor);
        if (!p || p[1] === null || !Number.isFinite(p[1])) return;
        el("circle", { cx: X(p[0]), cy: Y(Math.max(p[1], cfg.y?.log ? ymin : -Infinity)), r: 4.5, fill: s.cor, stroke: "var(--painel)", "stroke-width": 2 }, pontosHover);
        if (!s.semDica) linhasDica.push(`<span style="color:${s.cor}">●</span> ${s.nome}: <b>${fmt(p[1], cfg.y?.casasDica ?? 3)}</b>`);
      });
      const html = cfg.dica ? cfg.dica(melhor) : `<b>${cfg.x?.titulo || "x"} ${fmt(melhor, 1)}</b><br>${linhasDica.join("<br>")}`;
      if (html) mostrarDica(html, ev);
    };
    alvoR.addEventListener("mousemove", mover);
    alvoR.addEventListener("mouseleave", () => { cruz.setAttribute("visibility", "hidden"); pontosHover.innerHTML = ""; esconderDica(); });
    return svg;
  }

  // ===================================================================== faixas
  function faixas(alvo, cfg) {
    const alturaLinha = cfg.alturaLinha || 24;
    const m = { l: cfg.margemEsquerda || 64, r: 16, t: 6, b: 30 };
    const altura = m.t + m.b + cfg.linhas.length * alturaLinha;
    const { svg, largura } = preparar(alvo, altura);
    if (!cfg.linhas.length) return vazio(alvo, cfg.vazio || "Sem dados.");
    const X = escala(0, cfg.xmax, m.l, largura - m.r);
    const eixo = el("g", { class: "g-eixo" }, svg);
    marcas(0, cfg.xmax, Math.min(12, Math.round((largura - m.l) / 60))).forEach((v) => {
      el("line", { x1: X(v), x2: X(v), y1: m.t, y2: altura - m.b, stroke: "var(--linha)", "stroke-opacity": 0.5 }, eixo);
      texto(eixo, X(v), altura - m.b + 18, fmt(v, 0), { "text-anchor": "middle" });
    });
    if (cfg.tituloX) texto(svg, (m.l + largura - m.r) / 2, altura - 2, cfg.tituloX, { class: "g-titulo-eixo", "text-anchor": "middle" });
    cfg.linhas.forEach((ln, i) => {
      const y = m.t + i * alturaLinha;
      const g = el("g", { class: "g-faixa-linha" + (cfg.selecionada === ln.id ? " sel" : ""), tabindex: cfg.aoClicar ? 0 : null,
        role: cfg.aoClicar ? "button" : null, "aria-label": ln.rotulo }, svg);
      el("rect", { class: "g-fundo", x: 0, y, width: largura, height: alturaLinha, fill: "transparent", rx: 4 }, g);
      texto(g, m.l - 10, y + alturaLinha / 2 + 4, ln.rotulo, { class: "g-rotulo", "text-anchor": "end", fill: "var(--texto)" });
      ln.segmentos.forEach((s) => {
        const c = COMPOSTO[s.composto] || semComposto;
        const x0 = X(s.x0 - 1) + 1, x1 = X(s.x1) - 1;
        const r = el("rect", { x: x0, y: y + 4, width: Math.max(x1 - x0, 2), height: alturaLinha - 8, rx: 4, fill: c.cor,
          "fill-opacity": s.esmaecer ? 0.35 : 0.92 }, g);
        r.addEventListener("mousemove", (ev) => mostrarDica(
          `<b>${ln.rotulo}</b>, ${c.nome}<br>voltas ${s.x0}–${s.x1} (${s.x1 - s.x0 + 1})` + (s.extra ? `<br><span class="sub">${s.extra}</span>` : ""), ev));
        r.addEventListener("mouseleave", esconderDica);
        if (x1 - x0 > 22) texto(g, x0 + 8, y + alturaLinha / 2 + 4, c.letra + (x1 - x0 > 54 ? ` ${s.x1 - s.x0 + 1}` : ""),
          { fill: "#101317", "font-weight": 700, "font-size": 12, "pointer-events": "none", "font-family": "var(--fonte-titulo)" });
      });
      (ln.marcas || []).forEach((x) => el("line", { x1: X(x), x2: X(x), y1: y + 1, y2: y + alturaLinha - 1, stroke: "var(--asfalto)", "stroke-width": 2 }, g));
      if (cfg.aoClicar) {
        g.addEventListener("click", () => cfg.aoClicar(ln.id));
        g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); cfg.aoClicar(ln.id); } });
      }
    });
    return svg;
  }

  // ===================================================================== barras
  function barras(alvo, cfg) {
    const alturaLinha = cfg.alturaLinha || 26;
    const m = { l: cfg.margemEsquerda || 160, r: 70, t: 4, b: 8 };
    const altura = m.t + m.b + cfg.itens.length * alturaLinha;
    const { svg, largura } = preparar(alvo, altura);
    const max = Math.max(...cfg.itens.map((i) => i.valor), 1e-9);
    const X = escala(0, cfg.max ?? max, m.l, largura - m.r);
    cfg.itens.forEach((it, i) => {
      const y = m.t + i * alturaLinha;
      texto(svg, m.l - 10, y + alturaLinha / 2 + 4, it.rotulo, { class: "g-rotulo", "text-anchor": "end", fill: "var(--texto)" });
      el("rect", { x: m.l, y: y + 5, width: Math.max(X(Math.max(it.valor, 0)) - m.l, 2), height: alturaLinha - 10, rx: 3,
        fill: it.cor || "var(--serie-1)" }, svg);
      texto(svg, X(Math.max(it.valor, 0)) + 6, y + alturaLinha / 2 + 4, it.texto ?? fmt(it.valor, 3), { class: "g-rotulo" });
    });
    return svg;
  }

  // ===================================================================== grade
  function grade(alvo, cfg) {
    const alturaLinha = 22;
    const m = { l: cfg.margemEsquerda || 128, r: 16, t: 6, b: 30 };
    const altura = m.t + m.b + cfg.linhas.length * alturaLinha;
    const { svg, largura } = preparar(alvo, altura);
    const X = escala(cfg.xmin - 0.5, cfg.xmax + 0.5, m.l, largura - m.r);
    const w = Math.max(X(1) - X(0) - 1, 1);
    const eixo = el("g", { class: "g-eixo" }, svg);
    marcas(cfg.xmin, cfg.xmax, Math.min(12, Math.round((largura - m.l) / 60))).forEach((v) => {
      if (Number.isInteger(v)) texto(eixo, X(v), altura - m.b + 18, fmt(v, 0), { "text-anchor": "middle" });
    });
    if (cfg.tituloX) texto(svg, (m.l + largura - m.r) / 2, altura - 2, cfg.tituloX, { class: "g-titulo-eixo", "text-anchor": "middle" });
    cfg.linhas.forEach((ln, i) => {
      const y = m.t + i * alturaLinha;
      texto(svg, m.l - 10, y + alturaLinha / 2 + 4, ln.rotulo, { class: "g-rotulo", "text-anchor": "end", fill: ln.forte ? "var(--texto)" : null, "font-weight": ln.forte ? 600 : null });
      ln.celulas.forEach((c) => {
        el("rect", { x: X(c.x) - w / 2, y: y + 3, width: w, height: alturaLinha - 6, rx: Math.min(2, w / 3), fill: c.cor,
          "fill-opacity": c.opacidade ?? 1 }, svg);
      });
    });
    (cfg.marcasX || []).forEach((x) => el("line", { x1: X(x), x2: X(x), y1: m.t, y2: altura - m.b, stroke: "var(--critico)", "stroke-width": 2 }, svg));
    const cruz = el("rect", { y: m.t, height: altura - m.t - m.b, width: w + 2, fill: "none", stroke: "var(--texto)", "stroke-width": 1, visibility: "hidden" }, svg);
    const alvoR = el("rect", { class: "g-alvo", x: m.l, y: m.t, width: largura - m.l - m.r, height: altura - m.t - m.b }, svg);
    alvoR.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect();
      const xv = Math.round(X.inv(((ev.clientX - r.left) / r.width) * largura));
      if (xv < cfg.xmin || xv > cfg.xmax) return;
      cruz.setAttribute("x", X(xv) - w / 2 - 1); cruz.setAttribute("visibility", "visible");
      const html = cfg.dica && cfg.dica(xv);
      if (html) mostrarDica(html, ev); else esconderDica();
    });
    alvoR.addEventListener("mouseleave", () => { cruz.setAttribute("visibility", "hidden"); esconderDica(); });
    return svg;
  }

  window.G = { linhas, faixas, barras, grade, vazio, fmt, COMPOSTO, mostrarDica, esconderDica };
})();
