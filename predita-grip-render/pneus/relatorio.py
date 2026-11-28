"""Gráficos (PNG, 200 dpi) para o texto do trabalho."""
from __future__ import annotations

import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.metrics import precision_recall_curve  # noqa: E402

# Paleta categórica validada (slots 1-3 passam em todos os pares, também
# para daltonismo). Ordem fixa: macio, médio, duro.
COR = {"SOFT": "#2a78d6", "MEDIUM": "#eb6834", "HARD": "#1baf7a"}
NOME = {"SOFT": "Macio", "MEDIUM": "Médio", "HARD": "Duro"}
TXT, TXT2, GRADE, FUNDO, NEUTRO = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb", "#8a8984"

plt.rcParams.update({
    "figure.facecolor": FUNDO, "axes.facecolor": FUNDO, "savefig.facecolor": FUNDO,
    "axes.edgecolor": GRADE, "axes.labelcolor": TXT2, "xtick.color": TXT2,
    "ytick.color": TXT2, "text.color": TXT, "axes.grid": True, "grid.color": GRADE,
    "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
    "font.size": 10, "axes.titlesize": 11, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "lines.linewidth": 2, "legend.frameon": False,
    "axes.axisbelow": True,
})


def _salvar(fig, pasta, nome):
    os.makedirs(pasta, exist_ok=True)
    caminho = os.path.join(pasta, nome)
    fig.savefig(caminho, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return caminho


def _rotulo_fim(ax, x, y, texto, cor):
    ax.annotate(texto, (x, y), xytext=(4, 0), textcoords="offset points",
                va="center", fontsize=9, color=TXT, fontweight="bold")
    ax.plot([x], [y], "o", ms=5, color=cor, mec=FUNDO, mew=1.5)


def grafico_confiabilidade(conf: dict, pasta: str) -> str:
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4))
    tmax = max(x["weibull"].eta * 2.2 for x in conf.values())
    t = np.linspace(0.01, tmax, 300)
    niveis = {"SOFT": 0.8, "MEDIUM": 0.55, "HARD": 0.3}
    t_h = np.linspace(1, max(x["weibull"].eta for x in conf.values()) * 1.6, 200)
    for comp in ("SOFT", "MEDIUM", "HARD"):
        if comp not in conf:
            continue
        wb, km = conf[comp]["weibull"], conf[comp]["km"]
        a1.step(km["t"], km["S"], where="post", color=COR[comp], lw=1, alpha=0.55)
        a1.plot(t, wb.R(t), color=COR[comp])
        i = int(np.argmin(np.abs(wb.R(t) - niveis[comp])))
        _rotulo_fim(a1, t[i], wb.R(t[i]), f"{NOME[comp]}  β={wb.beta:.2f}  η={wb.eta:.1f}", COR[comp])
        a2.plot(t_h, wb.h(t_h), color=COR[comp])
        _rotulo_fim(a2, t_h[-1], wb.h(t_h[-1]), NOME[comp], COR[comp])
    a2.set_yscale("log")
    a1.set(title="Confiabilidade R(t)", xlabel="Idade do pneu (voltas)",
           ylabel="Probabilidade de não ter falhado", ylim=(0, 1.02))
    a1.text(0.99, 0.98, "linha contínua: Weibull\ndegraus: Kaplan-Meier",
            transform=a1.transAxes, ha="right", va="top", fontsize=8, color=TXT2)
    a2.set(title="Taxa de falha h(t) (escala log)", xlabel="Idade do pneu (voltas)",
           ylabel="Falhas por volta")
    fig.tight_layout()
    return _salvar(fig, pasta, "fig1_confiabilidade.png")


def grafico_desgaste(modelo, delta_falha: float, pasta: str, idade_max=40) -> str:
    fig, ax = plt.subplots(figsize=(6.5, 4))
    t = np.arange(0, idade_max + 1)
    for comp in ("SOFT", "MEDIUM", "HARD"):
        cv = modelo.globais[comp]
        y = cv.delta(t)
        X = np.column_stack([t, t ** 2])
        ep = np.sqrt(np.einsum("ij,jk,ik->i", X, cv.cov, X))
        ax.fill_between(t, y - 1.96 * ep, y + 1.96 * ep, color=COR[comp], alpha=0.15, lw=0)
        ax.plot(t, y, color=COR[comp])
        _rotulo_fim(ax, t[-1], y[-1], NOME[comp], COR[comp])
    ax.axhline(delta_falha, color=NEUTRO, lw=1, ls="--")
    ax.text(idade_max, delta_falha, f"limiar de falha de desempenho ({delta_falha:.1f} s) ",
            va="top", ha="right", fontsize=8, color=TXT2)
    ax.set(title="Perda de ritmo por desgaste (corrigida pelo combustível)",
           xlabel="Idade do pneu (voltas)", ylabel="Perda em relação ao pneu novo (s)")
    ax.set_ylim(bottom=0)
    fig.tight_layout()
    return _salvar(fig, pasta, "fig2_desgaste.png")


def grafico_troca_otima(curvas: dict, pasta: str) -> str:
    fig, ax = plt.subplots(figsize=(6.5, 4))
    linhas, minimos = [], []
    for comp, r in curvas.items():
        c = r["curva"]
        c = c[c["T"] <= r["T_otimo"] * 2.5]
        ax.plot(c["T"], c["C"], color=COR[comp])
        ax.plot([r["T_otimo"]], [r["custo_por_volta"]], "o", ms=7, color=COR[comp], mec=FUNDO, mew=2)
        linhas.append(f"{NOME[comp]}: T* = {r['T_otimo']} voltas  (R = {r['R_no_otimo']:.2f})")
        minimos.append(r["custo_por_volta"])
    ax.text(0.98, 0.96, "\n".join(linhas), transform=ax.transAxes, ha="right", va="top",
            fontsize=8.5, color=TXT)
    ax.set_ylim(0, max(minimos) * 3)
    ax.set(title="Idade ótima de troca preventiva (Barlow & Proschan)",
           xlabel="Idade de troca planejada T (voltas)", ylabel="Custo médio C(T) (s por volta)")
    fig.tight_layout()
    return _salvar(fig, pasta, "fig3_troca_otima.png")


def grafico_preditor(res: dict, y, p_modelo, extras: dict, pasta: str) -> str:
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4), gridspec_kw={"width_ratios": [1, 1.1]})
    pr, rc, _ = precision_recall_curve(y, p_modelo)
    a1.plot(rc, pr, color=COR["SOFT"], label=f"{res['algoritmo']} (AUC-PR {res['modelo']['auc_pr']:.2f})")
    for nome, (p, cor) in extras.items():
        pr2, rc2, _ = precision_recall_curve(y, p)
        a1.plot(rc2, pr2, color=cor, lw=1.5, label=nome)
    a1.axhline(np.mean(y), color=NEUTRO, lw=1, ls="--")
    a1.text(0.99, np.mean(y), "taxa de paradas (acaso) ", va="bottom", ha="right", fontsize=8, color=TXT2)
    a1.set(title="Precisão x recall (corridas de teste)", xlabel="Recall",
           ylabel="Precisão", xlim=(0, 1), ylim=(0, 1.02))
    a1.legend(loc="upper right", fontsize=8)
    imp = dict(list(res["importancia"].items())[:10])
    nomes = list(imp)[::-1]
    a2.barh(nomes, [imp[n] for n in nomes], color=COR["SOFT"], height=0.6)
    a2.set(title="Importância por permutação (queda na AUC-PR)", xlabel="Queda na AUC-PR")
    a2.grid(axis="y", visible=False)
    fig.tight_layout()
    return _salvar(fig, pasta, "fig4_preditor.png")


def grafico_estrategias(planos, circuito: str, total: int, pasta: str) -> str:
    planos = planos.head(6)
    fig, ax = plt.subplots(figsize=(9, 0.55 * len(planos) + 1.4))
    sig = {"S": "SOFT", "M": "MEDIUM", "H": "HARD"}
    for i, r in enumerate(planos.itertuples()):
        y = len(planos) - 1 - i
        ini = 0
        for c, n in zip(r.compostos.split("-"), r.stints):
            ax.barh(y, n - 0.3, left=ini + 0.15, color=COR[sig[c]], height=0.55)
            ax.text(ini + n / 2, y, f"{NOME[sig[c]]} {n}", ha="center", va="center",
                    fontsize=8, color=TXT, fontweight="bold")
            ini += n
        dif = r.diferenca_para_melhor_s if hasattr(r, "diferenca_para_melhor_s") else 0
        ax.text(total + 1, y, "melhor" if dif == 0 else f"+{dif:.1f} s",
                va="center", fontsize=9, color=TXT)
    ax.set_yticks(range(len(planos)))
    ax.set_yticklabels([f"{r.paradas} parada(s)" for r in planos.itertuples()][::-1])
    ax.set(title=f"Estratégias de menor tempo esperado - {circuito}", xlabel="Volta",
           xlim=(0, total + 9))
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    return _salvar(fig, pasta, "fig5_estrategias.png")


def grafico_monte_carlo(mc, pasta: str) -> str:
    mc = mc.head(6)
    fig, ax = plt.subplots(figsize=(7.5, 0.5 * len(mc) + 1.4))
    ref = mc["mc_media_s"].min()
    for i, r in enumerate(mc.itertuples()):
        y = len(mc) - 1 - i
        ax.plot([r.mc_p05_s - ref, r.mc_p95_s - ref], [y, y], color=COR["SOFT"], lw=2,
                solid_capstyle="round")
        ax.plot([r.mc_media_s - ref], [y], "o", ms=8, color=COR["SOFT"], mec=FUNDO, mew=2)
        ax.text(r.mc_p95_s - ref, y, f"  P(melhor)={r.prob_ser_melhor:.0%}",
                va="center", fontsize=8, color=TXT)
    ax.set_yticks(range(len(mc)))
    ax.set_yticklabels([f"{r.compostos}  {r.voltas_parada}" for r in mc.itertuples()][::-1], fontsize=8)
    ax.set(title="Robustez (Monte Carlo): média e faixa 5%-95%",
           xlabel="Tempo em relação à melhor média (s)")
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    return _salvar(fig, pasta, "fig6_monte_carlo.png")


def grafico_injecao(tab, pasta: str) -> str:
    """F1 do decisor em cada cenário de falha, TMR x primário + reserva."""
    arqs = list(dict.fromkeys(tab["arquitetura"]))
    cores = ["#2a78d6", "#eb6834", "#1baf7a"]
    cen = list(dict.fromkeys(tab["cenario"]))
    fig, ax = plt.subplots(figsize=(8.5, 0.3 * len(cen) * len(arqs) + 1.6))
    h = 0.8 / len(arqs)
    for j, arq in enumerate(arqs):
        sub = tab[tab["arquitetura"] == arq].set_index("cenario").reindex(cen)
        y = np.arange(len(cen))[::-1] + 0.4 - h / 2 - j * h
        ax.barh(y, sub["f1"], height=h - 0.04, color=cores[j], label=arq)
        for yi, f in zip(y, sub["f1"]):
            ax.text(f, yi, f" {f:.2f}", va="center", fontsize=7.5, color=TXT)
    ax.set_yticks(np.arange(len(cen))[::-1])
    ax.set_yticklabels(cen, fontsize=8)
    ax.set(title="Injeção de falhas: F1 do decisor por arquitetura",
           xlabel="F1 nas corridas de teste (parar nas próximas N voltas)",
           xlim=(0, max(tab["f1"].max() * 1.2, 0.1)))
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(arqs), fontsize=8)
    ax.set_title(ax.get_title(loc="left"), loc="left", pad=26)
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    return _salvar(fig, pasta, "fig7_injecao_falhas.png")


def grafico_disponibilidade(carro: dict, pasta: str) -> str:
    """Mantenabilidade M(t) da parada e cadeia de Markov de dois estados."""
    g = carro["geral"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.8))
    cm = carro["curva_M"]
    a1.step(cm["t"], cm["M_empirica"], where="post", color=COR["SOFT"], lw=1.5)
    a1.plot(cm["t"], cm["M_exponencial"], color=COR["MEDIUM"])
    _rotulo_fim(a1, cm["t"][-1], cm["M_empirica"][-1], "observada", COR["SOFT"])
    i = int(len(cm["t"]) * 0.55)
    _rotulo_fim(a1, cm["t"][i], cm["M_exponencial"][i], "1 - e^(-μt)", COR["MEDIUM"])
    a1.set(title=f"Mantenabilidade da parada (MTTR = {g['MTTR_s']:.1f} s)",
           xlabel="Tempo perdido na parada t (s)", ylabel="M(t)", ylim=(0, 1.05))
    mk = carro["markov"]
    a2.plot(mk["t"], mk["P_opera"], color=COR["SOFT"])
    a2.axhline(mk["regime_permanente"], color=NEUTRO, ls="--", lw=1)
    a2.text(mk["t"][-1], mk["regime_permanente"], f"Ai = {mk['regime_permanente']:.4f} ",
            ha="right", va="bottom", fontsize=8, color=TXT2)
    a2.set(title="Markov: probabilidade de o carro estar na pista",
           xlabel="Tempo (s)", ylabel="P(operando)")
    fig.tight_layout()
    return _salvar(fig, pasta, "fig8_disponibilidade.png")
