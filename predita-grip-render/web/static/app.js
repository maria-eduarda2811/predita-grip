/* Lógica do site: navegação, chamadas à API e desenho das telas. */
(function () {
  const $ = (s) => document.querySelector(s);
  const fmt = G.fmt;
  const COMP = G.COMPOSTO;
  const SIGLA = { S: "SOFT", M: "MEDIUM", H: "HARD" };
  const est = { status: null, calendarios: {}, corrida: null, piloto: null, replay: null, vivoTimer: null };

  // ------------------------------------------------------------ utilidades
  async function api(url, opcoes) {
    const r = await fetch(url, opcoes);
    let corpo = null;
    try { corpo = await r.json(); } catch (_) { /* resposta sem JSON */ }
    if (!r.ok) throw new Error((corpo && corpo.erro) || `Erro ${r.status} em ${url}`);
    return corpo;
  }
  function aviso(msg, tipo = "erro", ms = 6000) {
    const a = $("#aviso");
    a.className = "aviso " + tipo;
    a.textContent = msg;
    a.hidden = false;
    clearTimeout(a._t);
    a._t = setTimeout(() => { a.hidden = true; }, ms);
  }
  async function ocupado(botao, fn) {
    const txt = botao.textContent;
    botao.disabled = true; botao.setAttribute("aria-busy", "true");
    try { return await fn(); } catch (e) { aviso(e.message); } finally {
      botao.disabled = false; botao.removeAttribute("aria-busy"); botao.textContent = txt;
    }
  }
  const selo = (c) => {
    const k = COMP[c] ? c : "";
    return `<span class="selo ${k}" title="${(COMP[c] || { nome: c || "?" }).nome}">${(COMP[c] || { letra: "?" }).letra}</span>`;
  };
  const s1 = (v) => (v === null || v === undefined ? "–" : Number(v).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
  const pct = (v, casas = 0) => (v === null || v === undefined ? "–" : fmt(v * 100, casas) + "%");
  const exigeModelo = (alvo) => {
    if (est.status && est.status.modelo) return true;
    alvo.innerHTML = `<div class="alerta-caixa">Esta tela precisa de um modelo treinado. Vá em <a href="#modelo">Modelo</a> e treine com as temporadas que quiser.</div>`;
    return false;
  };
  document.querySelectorAll(".legenda-compostos").forEach((l) => {
    l.innerHTML = ["SOFT", "MEDIUM", "HARD", "INTERMEDIATE", "WET"].map((c) => `<span>${selo(c)} ${COMP[c].nome}</span>`).join("");
  });

  // ------------------------------------------------------------ navegação
  const vistas = { corrida: abrirCorrida, modelo: abrirModelo, confiabilidade: abrirConfiabilidade,
    disponibilidade: abrirDisponibilidade, base: () => {},
    estrategia: abrirEstrategia, decisor: abrirDecisor, "ao-vivo": () => {}, fontes: desenharFontes };
  function navegar() {
    const v = (location.hash || "#corrida").slice(1);
    const nome = vistas[v] ? v : "corrida";
    document.querySelectorAll(".vista").forEach((s) => s.classList.toggle("ativa", s.id === "vista-" + nome));
    document.querySelectorAll(".menu a").forEach((a) => (a.dataset.vista === nome
      ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    vistas[nome]();
  }
  window.addEventListener("hashchange", navegar);

  // ------------------------------------------------------- estado / fontes
  function estadoFonte(f) {
    if (f.derrubada) return ["critico", "derrubada"];
    if (!f.biblioteca_instalada) return ["critico", "biblioteca não instalada"];
    if (f.disjuntor === "ABERTO") return ["critico", "disjuntor aberto"];
    if (f.disjuntor === "MEIO_ABERTO") return ["alerta", "em teste"];
    if (f.sucessos > 0) return ["ok", "operando"];
    if (f.tentativas > 0) return ["alerta", "falhando"];
    return ["", "sem uso ainda"];
  }
  async function atualizarStatus() {
    try {
      est.status = await api("/api/status");
    } catch (e) { return; }
    $("#semaforos").innerHTML = est.status.fontes.map((f) => {
      const [c, t] = estadoFonte(f);
      return `<a class="semaforo" href="#fontes" title="${f.descricao}"><span class="luz ${c}"></span><b>${f.rotulo}</b> ${t}</a>`;
    }).join("");
    if ($("#vista-fontes").classList.contains("ativa")) desenharFontes();
    atualizarTreino();
  }

  function desenharFontes() {
    const s = est.status;
    if (!s) return;
    $("#s-fontes").innerHTML = s.fontes.map((f) => {
      const [c, t] = estadoFonte(f);
      const disp = f.disponibilidade === null || f.disponibilidade === undefined ? "–" : pct(f.disponibilidade);
      return `<li><div><h3>${f.rotulo} <span class="estado"><span class="luz ${c}"></span>${t}</span></h3>
        <p>${f.descricao}. Disjuntor ${f.disjuntor.toLowerCase().replace("_", " ")}, ${f.falhas_consecutivas} falha(s) seguida(s).
        Disponibilidade observada ${disp} em ${f.tentativas} pedido(s).</p></div>
        <button type="button" class="${f.derrubada ? "" : "secundario"}" data-fonte="${f.nome}" data-derrubar="${!f.derrubada}">
          ${f.derrubada ? "Religar fonte" : "Derrubar fonte"}</button></li>`;
    }).join("") || `<li><div><h3>Nenhuma fonte configurada</h3><p>Inicie o site com --dados apontando para a base Kaggle.</p></div></li>`;
    document.querySelectorAll("#s-fontes button").forEach((b) => b.addEventListener("click", () => ocupado(b, async () => {
      est.status = await api(`/api/fontes/${b.dataset.fonte}`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ derrubada: b.dataset.derrubar === "true" }) });
      aviso(b.dataset.derrubar === "true" ? "Fonte derrubada. Carregue uma corrida sem cache para ver o failover." : "Fonte religada.", "ok", 4000);
      atualizarStatus();
    })));
    const linhas = s.eventos.map((e) => `<tr><td>${e.momento.slice(11)}</td><td>${e.componente}</td>
      <td class="tipo-evento ${e.tipo}">${e.tipo}</td><td>${e.detalhe}</td></tr>`).join("");
    $("#s-eventos").innerHTML = linhas ? `<div class="tabela-rolar"><table><thead><tr><th>Hora</th><th>Componente</th><th>Evento</th><th>Detalhe</th></tr></thead>
      <tbody>${linhas}</tbody></table></div>` : `<p class="vazio">Nenhum evento ainda. Carregue uma corrida.</p>`;
  }

  // ---------------------------------------------------------- calendário
  async function calendario(ano) {
    if (!est.calendarios[ano]) est.calendarios[ano] = await api(`/api/calendario?ano=${ano}`);
    return est.calendarios[ano];
  }
  function preencherCorridas(sel, lista, atual) {
    sel.innerHTML = lista.map((c) => `<option value="${c.rodada}" ${String(c.rodada) === String(atual) ? "selected" : ""}>
      ${c.rodada}. ${c.gp || c.circuito}${c.gp && c.gp !== c.circuito ? " (" + c.circuito + ")" : ""}</option>`).join("");
  }

  // ============================================================== CORRIDA
  function abrirCorrida() {
    if (!$("#c-rodada").dataset.ok) { $("#c-rodada").dataset.ok = 1; carregarCalendarioCorrida(); }
  }
  async function carregarCalendarioCorrida() {
    try {
      preencherCorridas($("#c-rodada"), await calendario(+$("#c-ano").value));
    } catch (e) { aviso(e.message); }
  }
  $("#c-calendario").addEventListener("click", (ev) => ocupado(ev.target, async () => {
    delete est.calendarios[+$("#c-ano").value];
    preencherCorridas($("#c-rodada"), await calendario(+$("#c-ano").value));
  }));
  $("#c-ano").addEventListener("change", carregarCalendarioCorrida);
  $("#form-corrida").addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (!$("#c-rodada").value) return aviso("Escolha uma corrida (busque o calendário primeiro).");
    ocupado($("#c-carregar"), async () => {
      const d = await api(`/api/corrida?ano=${$("#c-ano").value}&rodada=${$("#c-rodada").value}&recarregar=${$("#c-recarregar").checked ? 1 : 0}`);
      est.corrida = d;
      est.piloto = d.pilotos[0] && d.pilotos[0].piloto;
      desenharCorrida();
      atualizarStatus();
    });
  });
  function desenharCorrida() {
    const d = est.corrida;
    $("#c-meta").innerHTML = `<span><b>${d.gp || d.circuito}</b> ${d.ano}</span><span>Circuito <b>${d.circuito}</b></span>
      <span><b>${d.total_voltas}</b> voltas</span><span>Pista a <b>${fmt(d.temp_pista, 1)} °C</b></span>
      <span>Dados de <span class="etiqueta">${d.fonte}</span></span>
      ${d.chuva ? '<span class="etiqueta">corrida com chuva, fora dos modelos</span>' : ""}`;
    G.faixas("c-timeline", {
      xmax: d.total_voltas, tituloX: "Volta", selecionada: est.piloto,
      linhas: d.pilotos.map((p) => ({ id: p.piloto, rotulo: p.piloto, marcas: [],
        segmentos: p.stints.map((s) => ({ x0: s.inicio, x1: s.fim, composto: s.composto,
          extra: s.idade_inicial > 1 ? `pneu usado, ${s.idade_inicial - 1} volta(s) de uso antes` : "pneu novo" })) })),
      aoClicar: (id) => { est.piloto = id; desenharCorrida(); },
    });
    $("#c-comparar").innerHTML = `<option value="">ninguém</option>` +
      d.pilotos.filter((p) => p.piloto !== est.piloto).map((p) => `<option>${p.piloto}</option>`).join("");
    if ($("#c-comparar").dataset.v) $("#c-comparar").value = $("#c-comparar").dataset.v;
    desenharRitmo();
  }
  $("#c-comparar").addEventListener("change", (e) => { e.target.dataset.v = e.target.value; desenharRitmo(); });
  function desenharRitmo() {
    const d = est.corrida;
    const p = d.pilotos.find((x) => x.piloto === est.piloto);
    if (!p) return;
    $("#c-titulo-ritmo").textContent = `Ritmo volta a volta: ${p.piloto}`;
    $("#c-ir-decisor").disabled = false;
    const series = [];
    const tempos = [];
    p.stints.forEach((s) => {
      const pts = p.voltas.filter((v) => v[0] >= s.inicio && v[0] <= s.fim).map((v) => {
        const limpa = !v[4] && !v[5] && v[1] !== null;
        if (limpa) tempos.push(v[1]);
        return [v[0], limpa ? v[1] : null];
      });
      series.push({ nome: `${(COMP[s.composto] || {}).nome || "?"} (stint ${s.stint})`, cor: (COMP[s.composto] || { cor: "var(--fraco)" }).cor, pontos: pts.filter((q) => q[1] !== null) });
    });
    const comp = $("#c-comparar").value && d.pilotos.find((x) => x.piloto === $("#c-comparar").value);
    if (comp) series.push({ nome: comp.piloto, cor: "var(--texto-2)", tracejado: true, largura: 1.5, rotuloFim: comp.piloto,
      pontos: comp.voltas.filter((v) => !v[4] && !v[5] && v[1] !== null).map((v) => [v[0], v[1]]) });
    tempos.sort((a, b) => a - b);
    const q = (f) => tempos[Math.floor(f * (tempos.length - 1))];
    G.linhas("c-ritmo", {
      series, altura: 320, x: { titulo: "Volta", min: 1, max: d.total_voltas, inteiro: true },
      // escala robusta: ignora voltas de Safety Car para não esconder o desgaste
      y: { titulo: "Tempo de volta (s)", min: q(0) - 0.6, max: Math.min(q(0.95), q(0.5) * 1.04) + 0.8, casas: 1 },
      marcasX: p.paradas.map((x) => ({ x, texto: "box", tracejado: true })),
      dica: (x) => {
        const v = p.voltas.find((w) => w[0] === x);
        if (!v) return null;
        let h = `<b>Volta ${x}</b><br>${selo(v[2])} ${(COMP[v[2]] || { nome: "?" }).nome}, ${v[3]} volta(s) de uso<br>${p.piloto}: <b>${fmt(v[1], 3)} s</b>`;
        if (v[4]) h += "<br><span class='sub'>volta de entrada no box</span>";
        if (v[5]) h += "<br><span class='sub'>volta de saída do box</span>";
        const c = comp && comp.voltas.find((w) => w[0] === x);
        if (c) h += `<br>${comp.piloto}: <b>${fmt(c[1], 3)} s</b>`;
        return h;
      },
    });
  }
  $("#c-ir-decisor").addEventListener("click", () => {
    $("#d-ano").value = est.corrida.ano;
    est.decisorPre = { rodada: est.corrida.rodada, piloto: est.piloto };
    location.hash = "#decisor";
  });

  // =============================================================== MODELO
  function abrirModelo() { atualizarTreino(); }
  $("#form-treino").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const anos = $("#m-anos").value.split(/[,; ]+/).map((x) => parseInt(x, 10)).filter(Boolean);
    if (!anos.length) return aviso("Informe pelo menos um ano.");
    ocupado($("#m-treinar"), async () => {
      await api("/api/treinar", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ anos }) });
      await atualizarStatus();
    });
  });
  function atualizarTreino() {
    if (!est.status) return;
    const t = est.status.treino;
    const caixa = $("#m-progresso");
    caixa.hidden = t.status === "nao_treinado";
    caixa.querySelector("span").style.width = pct(t.progresso || 0);
    caixa.querySelector("p").textContent = t.mensagem;
    $("#m-treinar").disabled = t.status === "treinando";
    if (est._treinoAnterior === "treinando" && t.status === "pronto") aviso("Modelo treinado.", "ok", 4000);
    if (est._treinoAnterior === "treinando" && t.status === "erro") aviso("O treino falhou: " + t.mensagem);
    est._treinoAnterior = t.status;
    if (!$("#vista-modelo").classList.contains("ativa")) return;
    const m = est.status.modelo;
    if (!m) { $("#m-resumo").innerHTML = ""; return; }
    if ($("#m-resumo").dataset.chave === m.treinado_em + m.corridas) return;
    if ($("#m-resumo").dataset.chave) { est.conf = null; est.disp = null; $("#e-circuito").innerHTML = ""; }
    $("#m-resumo").dataset.chave = m.treinado_em + m.corridas;
    const mt = m.metricas_teste;
    const linha = (nome, x) => `<tr><td>${nome}</td><td class="num">${fmt(x.f1, 3)}</td><td class="num">${fmt(x.recall, 3)}</td>
      <td class="num">${fmt(x.precisao, 3)}</td><td class="num">${fmt(x.auc_pr, 3)}</td></tr>`;
    $("#m-resumo").innerHTML = `
      <div class="numeros">
        <div class="numero"><b>${fmt(mt.f1, 2)}</b><span>F1 no teste</span></div>
        <div class="numero"><b>${pct(mt.recall)}</b><span>das janelas de parada detectadas</span></div>
        <div class="numero"><b>${pct(mt.precisao)}</b><span>dos alertas de BOX corretos</span></div>
        <div class="numero"><b>${fmt(mt.auc_pr, 2)}</b><span>AUC-PR (acaso = ${fmt(mt.taxa_positivos, 2)})</span></div>
      </div>
      <div class="grade-2">
        <div class="painel"><h2>Comparação nas corridas de teste</h2><table>
          <thead><tr><th>Método</th><th class="num">F1</th><th class="num">Recall</th><th class="num">Precisão</th><th class="num">AUC-PR</th></tr></thead>
          <tbody>${linha(m.algoritmo, mt)}${linha("Regressão logística", m.logistica)}${linha("Só confiabilidade (Weibull)", m.regra_confiabilidade)}</tbody></table>
          <p class="nota">${m.corridas} corridas de ${m.anos.join(", ")}, treinado em ${m.treinado_em}. Teste: ${m.teste.join(", ")}.
          Fontes usadas: ${Object.entries(m.fontes).map(([k, v]) => `${k} (${v})`).join(", ")}.</p></div>
        <div class="painel"><h2>O que mais pesa na previsão</h2><div id="m-imp" class="grafico"></div>
          <p class="nota">Queda da AUC-PR ao embaralhar cada variável.</p></div>
      </div>
      <div class="painel"><h2>Circuitos no modelo</h2><div class="tabela-rolar"><table><thead><tr><th>Circuito</th><th class="num">Corridas</th>
        <th class="num">Voltas</th><th class="num">Perda no box (s)</th></tr></thead><tbody>
        ${Object.entries(m.circuitos).map(([c, x]) => `<tr><td>${c}</td><td class="num">${x.corridas}</td><td class="num">${x.voltas}</td>
        <td class="num">${fmt(x.perda_box, 1)}</td></tr>`).join("")}</tbody></table></div></div>`;
    const nomes = { fracao_corrida: "fração da corrida", delta_modelo: "desgaste previsto", R_cond: "confiabilidade condicional",
      voltas_restantes: "voltas restantes", perda_ritmo: "perda de ritmo", inclinacao_5: "tendência (5 voltas)",
      idade_pneu: "idade do pneu", temp_pista: "temperatura da pista", posicao: "posição", frente_parou: "carro da frente parou",
      paradas_feitas: "paradas feitas", ja_usou_2_compostos: "já usou 2 compostos", stint: "número do stint", neutralizada: "Safety Car",
      composto_SOFT: "composto macio", composto_MEDIUM: "composto médio", composto_HARD: "composto duro" , paradas_pelotao_2v: "paradas dos rivais (últimas 2 voltas)"};
    G.barras("m-imp", { margemEsquerda: 190, itens: Object.entries(m.importancia).map(([k, v]) => ({ rotulo: nomes[k] || k, valor: Math.max(v, 0), texto: fmt(v, 3) })) });
  }

  // ======================================================= CONFIABILIDADE
  $("#f-delta").addEventListener("input", (e) => { $("#f-delta-v").textContent = fmt(+e.target.value, 1) + " s"; });
  $("#form-conf").addEventListener("submit", (ev) => { ev.preventDefault(); carregarConfiabilidade(ev.submitter); });
  function abrirConfiabilidade() {
    if (!exigeModelo($("#f-tabela"))) return;
    if (!est.conf) carregarConfiabilidade();
  }
  async function carregarConfiabilidade(botao) {
    const fazer = async () => {
      const metodo = document.querySelector("input[name=f-metodo]:checked").value;
      const [c, d] = await Promise.all([api(`/api/confiabilidade?delta=${$("#f-delta").value}&metodo=${metodo}`), api("/api/desgaste")]);
      est.conf = c; est.desg = d;
      desenharConfiabilidade();
    };
    if (botao) return ocupado(botao, fazer);
    try { await fazer(); } catch (e) { aviso(e.message); }
  }
  function desenharConfiabilidade() {
    const c = est.conf, d = est.desg;
    const ordem = ["SOFT", "MEDIUM", "HARD"].filter((k) => c.compostos[k]);
    const R = [], H = [];
    ordem.forEach((k) => {
      const x = c.compostos[k], cor = COMP[k].cor;
      R.push({ nome: `${COMP[k].nome} (Kaplan-Meier)`, cor, passo: true, largura: 1.2, opacidade: 0.55,
        pontos: [[0, 1]].concat(x.km.t.map((t, i) => [t, x.km.S[i]])) });
      R.push({ nome: `${COMP[k].nome} (Weibull)`, cor, pontos: x.curva.t.map((t, i) => [t, x.curva.R[i]]) });
      H.push({ nome: COMP[k].nome, cor, rotuloFim: COMP[k].nome, pontos: x.curva.t.map((t, i) => [t, x.curva.h[i]]) });
    });
    const tmax = Math.max(...ordem.map((k) => c.compostos[k].eta)) * 2;
    G.linhas("f-R", { series: R, altura: 300, margemDireita: 20, x: { titulo: "Idade do pneu (voltas)", min: 0, max: tmax },
      y: { titulo: "Probabilidade de ainda não ter falhado", min: 0, max: 1.02 } });
    G.linhas("f-h", { series: H, altura: 300, x: { titulo: "Idade do pneu (voltas)", min: 0, max: tmax },
      y: { titulo: "Falhas por volta", log: true, minLog: 1e-4 } });
    $("#f-tabela").innerHTML = `<div class="tabela-rolar"><table><thead><tr><th>Composto</th><th class="num">β (forma)</th>
      <th class="num">η (vida característica)</th><th class="num">Vida média</th><th class="num">B10</th><th class="num">Troca ótima T*</th>
      <th class="num">Stints</th><th class="num">Censurados</th><th class="num">p-valor β = 1</th>
      <th>Fase na curva da banheira</th><th class="num">Exponencial: λ e MTTF</th></tr></thead><tbody>
      ${ordem.map((k) => { const x = c.compostos[k]; return `<tr><td>${selo(k)} ${COMP[k].nome}</td>
        <td class="num">${fmt(x.beta, 2)} <span class="sub">[${fmt(x.beta_ic95[0], 2)}; ${fmt(x.beta_ic95[1], 2)}]</span></td>
        <td class="num">${fmt(x.eta, 1)} <span class="sub">[${fmt(x.eta_ic95[0], 1)}; ${fmt(x.eta_ic95[1], 1)}]</span></td>
        <td class="num">${fmt(x.mttf_voltas, 1)}</td><td class="num">${fmt(x.B10_voltas, 1)}</td>
        <td class="num">${x.troca_otima.T_otimo} voltas</td><td class="num">${x.n_stints}</td>
        <td class="num">${pct(x.fracao_censurada)}</td><td class="num">${x.p_valor < 1e-4 ? "< 0,0001" : fmt(x.p_valor, 4)}</td>
        <td>${x.fase_banheira}</td>
        <td class="num">${fmt(x.exponencial.lambda_por_volta, 4)} por volta<br><span class="sub">MTTF ${fmt(x.exponencial.mttf_voltas, 1)} voltas</span></td></tr>`; }).join("")}
      </tbody></table></div>
      <p class="nota">Limiar de falha ${fmt(c.delta_falha_s, 1)} s, tempos ${c.metodo === "hibrido" ? "observados e extrapolados (Lu e Meeker)" : "só observados"}.
      Furos e falhas de pneu reais: ${c.falha_catastrofica.n} em ${fmt(c.falha_catastrofica.voltas_expostas, 0)} voltas
      (λ = ${fmt(c.falha_catastrofica.lambda * 1000, 3)} por mil voltas), somados à confiabilidade como sistema em série.
      Valores em colchetes: intervalo de 95%. O p-valor testa β = 1 (exponencial, taxa de falha constante) contra a Weibull;
      abaixo de 0,05 a exponencial é rejeitada e o pneu está na fase de envelhecimento.</p>`;
    G.linhas("f-L", { altura: 260, x: { titulo: "Idade do pneu t (voltas)", min: 0, max: tmax }, y: { titulo: "Voltas restantes esperadas", min: 0 },
      series: ordem.flatMap((k) => { const x = c.compostos[k]; return [
        { nome: `${COMP[k].nome} (Weibull)`, cor: COMP[k].cor, rotuloFim: COMP[k].nome, deslocRotulo: { SOFT: 12, MEDIUM: 0, HARD: -12 }[k],
          pontos: x.curva.t.map((t, i) => [t, x.curva.L[i]]) },
        { nome: `${COMP[k].nome} (exponencial)`, cor: COMP[k].cor, tracejado: true, largura: 1.2, opacidade: 0.6,
          pontos: x.curva.t.map((t, i) => [t, x.curva.L_exp[i]]) }]; }) });
    G.linhas("f-H", { altura: 260, x: { titulo: "Idade do pneu t (voltas)", min: 0, max: tmax }, y: { titulo: "H(t)", min: 0, max: 6 },
      series: ordem.map((k) => { const x = c.compostos[k]; return { nome: COMP[k].nome, cor: COMP[k].cor, rotuloFim: COMP[k].nome,
        pontos: x.curva.t.map((t, i) => [t, x.curva.H[i]]).filter((p) => p[1] <= 6.5) }; }) });
    G.linhas("f-desgaste", { altura: 280, x: { titulo: "Idade do pneu (voltas)", min: 0, max: 45 },
      y: { titulo: "Perda em relação ao pneu novo (s)", min: 0 },
      linhasY: [{ y: d.delta_falha_s, texto: `limiar de falha (${fmt(d.delta_falha_s, 1)} s)` }],
      series: ["SOFT", "MEDIUM", "HARD"].map((k) => { const x = d.compostos[k]; return { nome: COMP[k].nome, cor: COMP[k].cor, rotuloFim: COMP[k].nome,
        pontos: x.t.map((t, i) => [t, x.delta[i]]), faixa: x.t.map((t, i) => [t, x.inf[i], x.sup[i]]) }; }) });
    const minimos = ordem.map((k) => c.compostos[k].troca_otima.custo_por_volta);
    G.linhas("f-troca", { altura: 280, x: { titulo: "Idade planejada de troca T (voltas)", min: 0, max: tmax },
      y: { titulo: "Custo médio C(T) (s por volta)", min: 0, max: Math.max(...minimos) * 3 },
      series: ordem.map((k) => { const x = c.compostos[k]; return { nome: COMP[k].nome, cor: COMP[k].cor, rotuloFim: `${COMP[k].nome} T*=${x.troca_otima.T_otimo}`,
        pontos: x.custo_troca.T.map((t, i) => [t, x.custo_troca.C[i]]).filter((p) => p[0] <= tmax),
        pontosDestacados: [[x.troca_otima.T_otimo, x.troca_otima.custo_por_volta]] }; }) });
  }

  // ======================================================= DISPONIBILIDADE
  function abrirDisponibilidade() {
    if (!exigeModelo($("#a-numeros"))) return;
    if (!est.disp) carregarDisponibilidade();
  }
  $("#form-disp").addEventListener("submit", (ev) => { ev.preventDefault(); ocupado(ev.submitter, carregarDisponibilidade); });
  async function carregarDisponibilidade() {
    const r = await api("/api/disponibilidade?circuito=" + encodeURIComponent($("#a-circuito").value));
    est.disp = r;
    const sel = $("#a-circuito");
    if (sel.options.length === 1) sel.insertAdjacentHTML("beforeend", r.circuitos.map((c) => `<option>${c}</option>`).join(""));
    desenharDisponibilidade();
  }
  function desenharDisponibilidade() {
    const r = est.disp, g = r.carro.geral;
    if (!g) { $("#a-numeros").innerHTML = `<p class="vazio">Menos de 3 paradas medidas neste filtro.</p>`; return; }
    $("#a-numeros").innerHTML = `<div class="numeros">
      <div class="numero"><b>${s1(g.MTBF_s / 60)} min</b><span>MTBF: tempo médio de pista entre paradas (${s1(g.MTBF_voltas)} voltas)</span></div>
      <div class="numero"><b>${s1(g.MTTR_s)} s</b><span>MTTR: tempo médio perdido numa parada</span></div>
      <div class="numero"><b>${pct(g.Ai, 2)}</b><span>Ai = MTBF / (MTBF + MTTR)</span></div>
      <div class="numero"><b>${fmt(g.mu_por_s, 4)}</b><span>μ = 1/MTTR, reparos por segundo</span></div>
      <div class="numero"><b>${g.n_paradas}</b><span>paradas medidas (pista seca, bandeira verde)</span></div></div>`;
    const m = r.carro.curva_M;
    G.linhas("a-M", { altura: 260, x: { titulo: "Tempo perdido na parada t (s)", min: 0, max: m.t[m.t.length - 1] }, y: { titulo: "M(t)", min: 0, max: 1.02 },
      series: [{ nome: "observada", cor: "var(--serie-1)", passo: true, rotuloFim: "observada", pontos: m.t.map((t, i) => [t, m.M_empirica[i]]) },
               { nome: "1 − e^(−μt)", cor: "var(--serie-2)", rotuloFim: "exponencial", deslocRotulo: 14, pontos: m.t.map((t, i) => [t, m.M_exponencial[i]]) }] });
    const k = r.carro.markov;
    G.linhas("a-markov", { altura: 260, x: { titulo: "Tempo desde a saída do box (s)", min: 0, max: k.t[k.t.length - 1] },
      y: { titulo: "P(carro na pista)", min: k.regime_permanente - 0.4 * (1 - k.regime_permanente), max: 1.0005, casas: 3 },
      linhasY: [{ y: k.regime_permanente, texto: `regime permanente = Ai = ${pct(k.regime_permanente, 2)}` }],
      series: [{ nome: "P(na pista)", cor: "var(--serie-1)", pontos: k.t.map((t, i) => [t, k.P_opera[i]]) }] });
    const pc = r.carro.por_circuito;
    $("#a-circuitos").innerHTML = `<div class="tabela-rolar"><table><thead><tr><th>Circuito</th><th class="num">Paradas</th>
      <th class="num">MTBF (voltas)</th><th class="num">MTBF (min)</th><th class="num">MTTR (s)</th><th class="num">TTR 10%–90% (s)</th><th class="num">Ai</th></tr></thead><tbody>
      ${Object.entries(pc).map(([c, x]) => `<tr><td>${c}</td><td class="num">${x.n_paradas}</td><td class="num">${s1(x.MTBF_voltas)}</td>
        <td class="num">${s1(x.MTBF_s / 60)}</td><td class="num">${s1(x.MTTR_s)}</td><td class="num">${s1(x.TTR_p10_s)} a ${s1(x.TTR_p90_s)}</td>
        <td class="num">${pct(x.Ai, 2)}</td></tr>`).join("")}</tbody></table></div>`;
    const f = r.fontes, nomes = Object.keys(f.por_fonte);
    $("#a-fontes").innerHTML = nomes.length ? `<table><thead><tr><th>Fonte</th><th class="num">Pedidos</th><th class="num">Disponibilidade observada A<sub>i</sub></th></tr></thead><tbody>
      ${nomes.map((n) => `<tr><td>${f.rotulos[n] || n}</td><td class="num">${f.tentativas[n]}</td><td class="num">${pct(f.por_fonte[n], 1)}</td></tr>`).join("")}</tbody></table>
      <div class="numeros" style="margin-top:14px">
        <div class="numero"><b>${pct(f.paralelo_teorico, 2)}</b><span>em paralelo, se as fontes falhassem de forma independente: 1 − Π(1 − A<sub>i</sub>)</span></div>
        <div class="numero"><b>${pct(f.melhor_fonte_sozinha, 1)}</b><span>melhor fonte sozinha</span></div>
        <div class="numero"><b>${f.sistema_observado === undefined ? "–" : pct(f.sistema_observado, 1)}</b><span>sistema observado: pedidos atendidos (${f.pedidos || 0})</span></div></div>
      <p class="nota">A disponibilidade observada conta os pedidos que cada fonte atendeu desde que o site foi iniciado. FastF1 e OpenF1 dependem da mesma conexão com a internet:
      se ela cair, as duas falham juntas (modo comum), e o valor em paralelo deixa de valer. A base local não depende da rede, por isso é a última da cadeia.</p>`
      : `<p class="vazio">Ainda não há pedidos registrados nesta sessão do site. Carregue algumas corridas e volte aqui.</p>`;
  }

  // ============================================================ ESTRATÉGIA
  function abrirEstrategia() {
    if (!exigeModelo($("#e-planos"))) return;
    const circ = est.status.modelo.circuitos;
    const sel = $("#e-circuito");
    if (sel.options.length !== Object.keys(circ).length) {
      sel.innerHTML = Object.keys(circ).map((c) => `<option>${c}</option>`).join("");
      preencherCircuito();
    }
  }
  function preencherCircuito() {
    const x = est.status.modelo.circuitos[$("#e-circuito").value];
    if (!x) return;
    $("#e-voltas").value = x.voltas;
    $("#e-perda").value = (+x.perda_box).toFixed(1);
  }
  $("#e-circuito").addEventListener("change", preencherCircuito);
  $("#form-estr").addEventListener("submit", (ev) => {
    ev.preventDefault();
    ocupado(ev.submitter, async () => {
      const q = new URLSearchParams({ circuito: $("#e-circuito").value, voltas: $("#e-voltas").value, perda_box: $("#e-perda").value,
        r_min: $("#e-rmin").value, max_paradas: $("#e-max").value });
      if ($("#e-sc").value) q.set("prob_sc", $("#e-sc").value);
      const r = await api("/api/estrategia?" + q);
      if (!$("#e-sc").value) $("#e-sc").value = (+r.prob_sc).toFixed(3);
      desenharEstrategia(r);
    });
  });
  const planoTexto = (p) => p.compostos.split("-").map((s) => selo(SIGLA[s])).join(" ");
  function desenharEstrategia(r) {
    if (r.aviso) { G.vazio("e-planos", r.aviso); $("#e-mc").innerHTML = ""; return; }
    G.faixas("e-planos", { xmax: r.voltas, tituloX: "Volta", margemEsquerda: 120, alturaLinha: 30,
      linhas: r.planos.map((p, i) => {
        let ini = 1;
        return { id: i, rotulo: i === 0 ? "melhor" : `+${s1(p.diferenca_para_melhor_s)} s`,
          segmentos: p.compostos.split("-").map((s, j) => { const seg = { x0: ini, x1: ini + p.stints[j] - 1, composto: SIGLA[s],
            extra: `${p.paradas} parada(s), tempo relativo ${fmt(p.tempo_relativo_s, 1)} s, menor confiabilidade de stint ${pct(p.R_min_stints)}` };
            ini += p.stints[j]; return seg; }) };
      }) });
    const ref = Math.min(...r.monte_carlo.map((m) => m.mc_media_s));
    $("#e-mc").innerHTML = `<div class="tabela-rolar"><table><thead><tr><th>Plano</th><th>Paradas nas voltas</th>
      <th class="num">Média vs. melhor</th><th class="num">Faixa 5%–95% vs. melhor média</th><th class="num">Chance de ser o melhor</th></tr></thead><tbody>
      ${r.monte_carlo.map((m) => `<tr><td>${planoTexto(m)}</td><td>${m.voltas_parada.join(", ")}</td>
        <td class="num">${m.mc_media_s === ref ? "melhor" : "+" + s1(m.mc_media_s - ref) + " s"}</td>
        <td class="num">${s1(m.mc_p05_s - ref)} a ${s1(m.mc_p95_s - ref)} s</td><td class="num">${pct(m.prob_ser_melhor)}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="nota">${fmt(300, 0)} corridas simuladas com Safety Car a ${fmt(r.prob_sc, 3)} por volta (parada sob Safety Car custa metade) e
      sorteio dos coeficientes de desgaste. Perda no box de ${fmt(r.perda_box, 1)} s em ${r.voltas} voltas.
      ${r.circuito_conhecido ? "" : "Circuito sem histórico no modelo: usa as curvas globais."}</p>`;
  }

  // =============================================================== DECISOR
  const VOTANTES = [["A_ML", "A", "Aprendizado de máquina"], ["B_confiabilidade", "B", "Confiabilidade Weibull"], ["C_otimizacao", "C", "Otimizador de estratégia"]];
  $("#d-injecao").innerHTML = VOTANTES.map(([id, l, nome]) => `<div class="votante"><h3><span class="letra">${l}</span>${nome}</h3>
    <div class="linha-falha"><label>Falha injetada <select data-v="${id}" class="d-tipo"><option value="">nenhuma</option>
      <option value="queda">queda (para e não volta)</option><option value="omissao">omissão (não responde)</option>
      <option value="temporizacao">temporização (responde fora do prazo)</option><option value="resposta">resposta incorreta (invertida)</option>
      <option value="arbitraria">arbitrária (BOX ou FICA ao acaso)</option></select></label>
    <label><span class="d-rotulo-prob">Em</span> <input type="range" data-v="${id}" class="d-prob" min="5" max="100" step="5" value="30"><output>30%</output> das voltas</label></div></div>`).join("");
  document.querySelectorAll(".d-tipo").forEach((sel) => sel.addEventListener("change", () => {
    const r = sel.closest(".votante").querySelector(".d-rotulo-prob");
    r.textContent = sel.value === "queda" ? "Chance de cair, por volta:" : "Em";
  }));
  document.querySelectorAll(".d-prob").forEach((i) => i.addEventListener("input", () => { i.nextElementSibling.textContent = i.value + "%"; }));
  async function abrirDecisor() {
    if (!exigeModelo($("#d-prob"))) return;
    try {
      const pre = est.decisorPre;
      preencherCorridas($("#d-rodada"), await calendario(+$("#d-ano").value), pre ? pre.rodada : $("#d-rodada").value);
      await pilotosDecisor(pre && pre.piloto);
      est.decisorPre = null;
    } catch (e) { aviso(e.message); }
  }
  async function pilotosDecisor(pre) {
    const ano = +$("#d-ano").value, rod = +$("#d-rodada").value;
    if (!rod) return;
    let c = est.corrida;
    if (!c || c.ano !== ano || c.rodada !== rod) c = est.corrida = await api(`/api/corrida?ano=${ano}&rodada=${rod}`);
    $("#d-piloto").innerHTML = c.pilotos.map((p) => `<option ${p.piloto === (pre || est.piloto) ? "selected" : ""}>${p.piloto}</option>`).join("");
  }
  $("#d-ano").addEventListener("change", () => abrirDecisor());
  $("#d-rodada").addEventListener("change", () => pilotosDecisor().catch((e) => aviso(e.message)));
  $("#d-rodar").addEventListener("click", (ev) => ocupado(ev.target, async () => {
    const q = new URLSearchParams({ ano: $("#d-ano").value, rodada: $("#d-rodada").value, piloto: $("#d-piloto").value,
      arquitetura: document.querySelector("input[name=d-arq]:checked").value, janela_temporal: $("#d-temporal").checked ? 3 : 1 });
    document.querySelectorAll(".d-tipo").forEach((s) => {
      if (s.value) q.set(s.dataset.v, `${s.value}:${document.querySelector(`.d-prob[data-v=${s.dataset.v}]`).value / 100}`);
    });
    est.replay = await api("/api/replay?" + q);
    desenharDecisor();
  }));
  function desenharDecisor() {
    const r = est.replay;
    if (r.aviso) { G.vazio("d-prob", r.aviso); $("#d-votos").innerHTML = ""; $("#d-resumo").innerHTML = ""; $("#d-redund").innerHTML = ""; return; }
    const v = r.voltas, s = r.resumo;
    const modos = Object.entries(s.modos || {}).map(([k, n]) => `${k.toLowerCase()} ${n}`).join(", ");
    $("#d-resumo").innerHTML = `<span><b>${r.piloto}</b> em ${r.circuito} (${r.corrida_id})</span>
      <span>Paradas reais nas voltas <b>${r.paradas_reais.join(", ") || "nenhuma"}</b></span>
      <span>F1 <b>${fmt(s.f1, 2)}</b></span><span>Acertos <b>${s.vp}</b>, alarmes falsos <b>${s.fp}</b>, perdidos <b>${s.fn}</b></span>
      <span>Modos: ${modos}</span><span>Trocas de decisão <b>${s.trocas_de_decisao}</b></span>
      <span class="etiqueta">${{ tmr: "TMR 2-de-3", dmr: "DMR", reserva: "primário + reserva" }[r.arquitetura]}${r.janela_temporal > 1 ? ", votação temporal" : ""}</span>
      ${r.usada_no_treino ? '<span class="etiqueta">corrida usada no treino: resultado otimista</span>' : '<span class="etiqueta">corrida fora do treino</span>'}`;
    const porVolta = Object.fromEntries(v.map((x) => [x.volta, x]));
    const dicaVolta = (x) => {
      const a = porVolta[x];
      if (!a) return null;
      return `<b>Volta ${x}</b>, ${selo(a.composto)} ${a.idade_pneu} volta(s) de uso<br>
        A: ${a.voto_A || "falhou"} <span class="sub">${a.motivo_A}</span><br>
        B: ${a.voto_B || "falhou"} <span class="sub">${a.motivo_B}</span><br>
        C: ${a.voto_C || "falhou"} <span class="sub">${a.motivo_C}</span><br>
        ${a.falhas_injetadas ? "<span class='sub'>falha injetada: " + a.falhas_injetadas + "</span><br>" : ""}
        Decisão <b>${a.decisao}</b> (${a.modo.toLowerCase()})${a.decisao !== a.decisao_instantanea ? ", filtrada pela votação temporal" : ""}${a.alvo ? "<br><span class='sub'>parada real nas próximas " + r.horizonte + " voltas</span>" : ""}`;
    };
    const xmin = Math.min(...v.map((x) => x.volta)), xmax = Math.max(...v.map((x) => x.volta));
    G.linhas("d-prob", { altura: 260, x: { titulo: "Volta", min: xmin, max: xmax, inteiro: true }, y: { min: 0, max: 1, titulo: "Probabilidade" },
      marcasX: r.paradas_reais.map((x) => ({ x, texto: "box real", cor: "var(--critico)" })), dica: dicaVolta,
      series: [
        { nome: "P(parar em 3 voltas), votante A", cor: "var(--serie-1)", rotuloFim: "A: P(parar)", pontos: v.map((x) => [x.volta, x.p_ml]) },
        { nome: "R(+3 | idade), votante B", cor: "var(--serie-2)", rotuloFim: "B: R(+3)", pontos: v.map((x) => [x.volta, x.R_cond]) },
      ] });
    const cor = (a) => a === "BOX" ? "var(--alerta)" : a === "FICA" ? "var(--painel-2)" : "var(--critico)";
    const corModo = { NOMINAL: "var(--painel-2)", DEGRADADO: "var(--alerta)", SEGURO: "var(--critico)" };
    G.grade("d-votos", { xmin, xmax, tituloX: "Volta", marcasX: r.paradas_reais, dica: dicaVolta, margemEsquerda: 150,
      linhas: [
        { rotulo: "A  aprendizado", celulas: v.map((x) => ({ x: x.volta, cor: cor(x.voto_A) })) },
        { rotulo: "B  confiabilidade", celulas: v.map((x) => ({ x: x.volta, cor: cor(x.voto_B) })) },
        { rotulo: "C  otimizador", celulas: v.map((x) => ({ x: x.volta, cor: cor(x.voto_C) })) },
        { rotulo: "Decisão final", forte: true, celulas: v.map((x) => ({ x: x.volta, cor: cor(x.decisao) })) },
        { rotulo: "Modo", celulas: v.map((x) => ({ x: x.volta, cor: corModo[x.modo] })) },
        { rotulo: "Janela correta", celulas: v.filter((x) => x.alvo).map((x) => ({ x: x.volta, cor: "var(--ok)" })) },
      ] });
    $("#d-votos").insertAdjacentHTML("beforeend", `<div class="legenda-compostos">
      <span><span class="luz alerta"></span> BOX (ou modo degradado)</span><span><span class="luz" style="background:var(--painel-2);border:1px solid var(--linha)"></span> FICA</span>
      <span><span class="luz critico"></span> votante falhou (ou modo seguro)</span><span><span class="luz ok"></span> parada real nas próximas ${r.horizonte} voltas</span></div>`);
    desenharRedundancia(r.redundancia);
  }
  function desenharRedundancia(x) {
    if (!x || !x.confiabilidade_modulo) { $("#d-redund").innerHTML = `<p class="vazio">Poucas voltas com os três votantes válidos para estimar.</p>`; return; }
    const p = x.confiabilidade_modulo, cr = x.correlacao_erros;
    const nome = { A_ML: "A aprendizado", B_confiabilidade: "B confiabilidade", C_otimizacao: "C otimizador" };
    $("#d-redund").innerHTML = `<div class="numeros">
        ${Object.entries(p).map(([k, v]) => `<div class="numero"><b>${pct(v, 1)}</b><span>${nome[k]}: voltas com a decisão certa</span></div>`).join("")}
        <div class="numero"><b>${pct(x.tmr_previsto_independente, 1)}</b><span>TMR previsto se os erros fossem independentes</span></div>
        <div class="numero"><b>${pct(x.tmr_observado, 1)}</b><span>TMR observado (maioria certa)</span></div></div>
      <table><thead><tr><th>Par de módulos</th><th class="num">Correlação entre os erros</th></tr></thead><tbody>
        ${Object.entries(cr).map(([k, v]) => `<tr><td>${k.split("~").map((z) => nome[z]).join(" e ")}</td><td class="num">${fmt(v, 2)}</td></tr>`).join("")}</tbody></table>
      <p class="nota">Confiabilidade de cada módulo = fração das ${x.n_voltas} voltas em que ele acertou. A fórmula do TMR,
      p<sub>A</sub>p<sub>B</sub> + p<sub>A</sub>p<sub>C</sub> + p<sub>B</sub>p<sub>C</sub> − 2p<sub>A</sub>p<sub>B</sub>p<sub>C</sub> (3R² − 2R³ com módulos iguais),
      supõe que os módulos erram de forma independente. Quando o observado fica abaixo do previsto, os módulos tendem a errar
      nas mesmas voltas (falha de modo comum), o que a diversidade de software tenta reduzir.
      DMR: os dois concordam e acertam em ${pct(x.dmr_observado_corretas, 1)} das voltas; discordam, e o DMR só detecta, em ${pct(x.dmr_observado_detecta_discrepancia, 1)}.</p>`;
  }

  // =============================================================== AO VIVO
  $("#form-vivo").addEventListener("submit", (ev) => { ev.preventDefault(); ocupado(ev.submitter, buscarVivo); });
  $("#v-auto").addEventListener("change", (e) => {
    clearInterval(est.vivoTimer);
    if (e.target.checked) est.vivoTimer = setInterval(() => buscarVivo().catch((x) => aviso(x.message)), 30000);
  });
  async function buscarVivo() {
    const q = new URLSearchParams({ chave: $("#v-chave").value || "latest" });
    if ($("#v-total").value) q.set("total_voltas", $("#v-total").value);
    const r = await api("/api/ao_vivo?" + q);
    const s = r.sessao;
    $("#v-meta").innerHTML = `<span><b>${s.nome}</b> em ${s.circuito}, ${s.pais} ${s.ano}</span><span>Sessão <b>${s.session_key}</b></span>
      <span>Volta <b>${r.volta_atual}</b>${r.total_voltas ? " de " + r.total_voltas : ""}</span>
      <span>Atualizado às <b>${new Date().toLocaleTimeString("pt-BR")}</b></span>`;
    if (r.aviso) $("#v-tabela").innerHTML = `<div class="alerta-caixa">${r.aviso}</div>`;
    else {
      const ps = r.pilotos.slice().sort((a, b) => (b.p_ml ?? -1) - (a.p_ml ?? -1));
      $("#v-tabela").innerHTML = `<div class="tabela-rolar"><table><thead><tr><th>Piloto</th><th>Pneu</th><th class="num">Uso</th>
        <th class="num">P(parar em 3)</th><th class="num">R(+3 | idade)</th><th class="num">Vida residual L(t)</th><th>A</th><th>B</th><th>C</th><th>Recomendação</th></tr></thead><tbody>
        ${ps.map((p) => `<tr><td>${p.piloto}</td><td>${selo(p.composto)}</td><td class="num">${p.idade_pneu}</td>
          <td class="num">${pct(p.p_ml)}</td><td class="num">${pct(p.R_cond)}</td><td class="num">${p.vida_residual === null ? "–" : s1(p.vida_residual) + " voltas"}</td><td>${p.voto_A || "falhou"}</td><td>${p.voto_B || "falhou"}</td>
          <td>${p.voto_C || "falhou"}</td><td><span class="decisao ${p.decisao}">${p.decisao}</span> <span class="modo ${p.modo}">${p.modo.toLowerCase()}</span></td></tr>`).join("")}
        </tbody></table></div>`;
    }
    const c = r.corrida;
    G.faixas("v-timeline", { xmax: Math.max(r.total_voltas || 0, r.volta_atual), tituloX: "Volta",
      linhas: c.pilotos.map((p) => ({ id: p.piloto, rotulo: p.piloto,
        segmentos: p.stints.map((x) => ({ x0: x.inicio, x1: x.fim, composto: x.composto })) })) });
    atualizarStatus();
  }

  // ------------------------------------------------------------- início
  let redim;
  window.addEventListener("resize", () => {
    clearTimeout(redim);
    redim = setTimeout(() => {
      if (est.corrida && $("#vista-corrida").classList.contains("ativa")) desenharCorrida();
      if (est.conf && $("#vista-confiabilidade").classList.contains("ativa")) desenharConfiabilidade();
      if (est.replay && $("#vista-decisor").classList.contains("ativa")) desenharDecisor();
      if (est.disp && $("#vista-disponibilidade").classList.contains("ativa")) desenharDisponibilidade();
    }, 200);
  });
  atualizarStatus().then(navegar);
  setInterval(atualizarStatus, 4000);
})();
