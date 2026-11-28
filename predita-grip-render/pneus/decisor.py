"""
Decisor online "box ou fica na pista" com redundância de software.

Três votantes independentes, construídos com métodos diferentes. É a
diversidade de software / programação N-versões da Aula 9: o mesmo
requisito ("o piloto deve parar nas próximas N voltas?") implementado de
três formas, para que um defeito de uma não apareça nas outras.

  A. Aprendizado de máquina  -> P(parar em N voltas) >= limiar
  B. Confiabilidade (Weibull) -> R(idade + N | idade) < R_min condicional
  C. Otimização (física)      -> reotimiza o resto da corrida; o plano ótimo
                                 manda parar nas próximas N voltas?

Arquiteturas (Aulas 6 e 9):

  'tmr'      Votação Tripla Modular, redundância ATIVA (os três sempre
             rodando). Votante que não responde ou responde fora do domínio
             é excluído (teste de aceitação) e o sistema se reconfigura, o
             que torna a arquitetura HÍBRIDA:
               3 válidos            -> maioria 2-de-3           NOMINAL
               2 válidos, concordam -> decisão deles            DEGRADADO
               2 válidos, discordam -> desempate pelo B         DEGRADADO
                                       (o conservador: protege o componente)
               1 válido             -> segue esse votante       DEGRADADO
               0 válidos            -> regra de idade máxima    SEGURO
  'dmr'      Redundância Modular Dupla com A e B. Concordando, a decisão é
             usada; discordando (ou faltando um), o DMR DETECTA a falha mas
             não sabe qual está certo, então entra em modo de segurança.
  'reserva'  Redundância PASSIVA / hot standby: usa A; se A não responde,
             assume B; depois C. Detecta omissão, mas não mascara uma
             resposta válida e errada.

Tipos de falha que podem ser injetados (tabela da Aula 3):
  queda         o votante para de funcionar e não volta até o fim da corrida
  omissao       não responde nesta volta
  temporizacao  responde depois do prazo; o votador descarta a resposta
  resposta      responde um valor incorreto (decisão invertida)
  arbitraria    responde BOX ou FICA ao acaso

Votação temporal (Aula 8): opcionalmente a decisão final é a maioria das
decisões das últimas 3 voltas, o que filtra alternâncias causadas por erros
transitórios ao custo de reagir uma volta depois.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import Config
from .estrategia import EstadoCarro, OtimizadorEstrategia

BOX, FICA = "BOX", "FICA"
VOTANTES = ("A_ML", "B_confiabilidade", "C_otimizacao")
TIPOS_FALHA = ("queda", "omissao", "temporizacao", "resposta", "arbitraria")


@dataclass
class Voto:
    votante: str
    acao: str | None          # None = votante indisponível
    valor: float | None = None
    motivo: str = ""


@dataclass
class Decisao:
    acao: str
    modo: str                 # NOMINAL | DEGRADADO | SEGURO
    votos: list = field(default_factory=list)
    concordancia: float = 0.0

    def texto(self):
        v = ", ".join(f"{x.votante}={x.acao or 'falhou'}" for x in self.votos)
        return f"{self.acao} [{self.modo}] ({v})"


class Decisor:
    def __init__(self, preditor, confiab: dict,
                 otimizadores: dict[str, OtimizadorEstrategia] | None, cfg: Config,
                 arquitetura: str = "tmr", semente: int = 0):
        """otimizadores: um OtimizadorEstrategia por circuito.
        arquitetura: 'tmr', 'dmr' ou 'reserva'."""
        if arquitetura not in ("tmr", "dmr", "reserva"):
            raise ValueError(f"arquitetura desconhecida: {arquitetura}")
        self.arquitetura = arquitetura
        self.preditor = preditor
        self.confiab = confiab
        self.otims = otimizadores or {}
        self.cfg = cfg
        self.rng = np.random.default_rng(semente)
        self._memo: dict = {}

    # ---------------------------------------------------------- votantes
    def _voto_ml(self, linha: pd.Series) -> Voto:
        try:
            X = pd.DataFrame([linha[self.preditor.variaveis].astype(float)])
            p = float(self.preditor.prever_proba(X)[0])
            if not np.isfinite(p) or not 0 <= p <= 1:
                raise ValueError(f"probabilidade inválida {p}")
            return Voto("A_ML", BOX if p >= self.preditor.limiar else FICA, p,
                        f"P(parar em {self.cfg.horizonte_voltas})={p:.2f}")
        except Exception as exc:                       # noqa: BLE001
            return Voto("A_ML", None, motivo=f"falhou: {exc}")

    def _voto_confiab(self, linha: pd.Series) -> Voto:
        try:
            wb = self.confiab[linha["composto"]]
            idade = float(linha["idade_pneu"])
            if not np.isfinite(idade) or idade < 0:
                raise ValueError("idade do pneu inválida")
            r = float(wb.R_condicional(idade, self.cfg.horizonte_voltas))
            if not np.isfinite(r):
                raise ValueError("confiabilidade inválida")
            return Voto("B_confiabilidade",
                        BOX if r < self.cfg.confiabilidade_condicional_minima else FICA, r,
                        f"R(+{self.cfg.horizonte_voltas}|{idade:.0f})={r:.2f}")
        except Exception as exc:                       # noqa: BLE001
            return Voto("B_confiabilidade", None, motivo=f"falhou: {exc}")

    def _voto_otimizacao(self, linha: pd.Series, usados: tuple) -> Voto:
        try:
            otim = self.otims.get(linha["circuito"])
            if otim is None:
                raise ValueError("otimizador indisponível para o circuito")
            est = EstadoCarro(int(linha["volta"]), linha["composto"],
                              int(linha["idade_pneu"]), tuple(sorted(set(usados))))
            chave = (linha["circuito"], otim.L, est.volta_atual, est.composto,
                     est.idade_pneu, est.compostos_usados)
            if chave not in self._memo:
                self._memo[chave] = otim.otimizar(est, top=1)
            plano = self._memo[chave]
            if plano.empty:
                raise ValueError("sem plano viável")
            paradas = plano["voltas_parada"].iloc[0]
            prox = paradas[0] - est.volta_atual if paradas else 10 ** 6
            return Voto("C_otimizacao",
                        BOX if prox <= self.cfg.horizonte_voltas else FICA, float(prox),
                        f"plano {plano['compostos'].iloc[0]}, próxima parada em {prox} voltas"
                        if paradas else "plano sem novas paradas")
        except Exception as exc:                       # noqa: BLE001
            return Voto("C_otimizacao", None, motivo=f"falhou: {exc}")

    # ------------------------------------------------------------ votadores
    def votar(self, votos: list, linha: pd.Series) -> Decisao:
        if self.arquitetura == "reserva":
            return self._primario_reserva(votos, linha)
        if self.arquitetura == "dmr":
            return self._dmr(votos, linha)
        validos = [v for v in votos if v.acao is not None]
        n_box = sum(v.acao == BOX for v in validos)
        if len(validos) == 3:
            acao, modo = (BOX if n_box >= 2 else FICA), "NOMINAL"
        elif len(validos) == 2:
            if validos[0].acao == validos[1].acao:
                acao = validos[0].acao
            else:
                b = next((v for v in validos if v.votante.startswith("B_")), None)
                acao = b.acao if b else BOX
            modo = "DEGRADADO"
        elif len(validos) == 1:
            acao, modo = validos[0].acao, "DEGRADADO"
        else:
            acao, modo = self._modo_seguro(linha), "SEGURO"
        conc = (max(n_box, len(validos) - n_box) / len(validos)) if validos else 0.0
        return Decisao(acao, modo, votos, conc)

    def _dmr(self, votos: list, linha: pd.Series) -> Decisao:
        """Aula 9: o DMR detecta a discrepância por comparação direta, mas não
        tem como decidir qual módulo está certo; precisa ir para modo seguro."""
        a, b = votos[0], votos[1]
        if a.acao is not None and a.acao == b.acao:
            return Decisao(a.acao, "NOMINAL", votos, 1.0)
        return Decisao(self._modo_seguro(linha), "SEGURO", votos,
                       0.5 if a.acao and b.acao else 0.0)

    def _primario_reserva(self, votos: list, linha: pd.Series) -> Decisao:
        for i, v in enumerate(votos):
            if v.acao is not None:
                return Decisao(v.acao, "NOMINAL" if i == 0 else "DEGRADADO", votos, 1.0)
        return Decisao(self._modo_seguro(linha), "SEGURO", votos, 0.0)

    def _modo_seguro(self, linha) -> str:
        lim = self.cfg.vida_maxima_segura.get(str(linha.get("composto")), 20)
        idade = pd.to_numeric(linha.get("idade_pneu"), errors="coerce")
        return BOX if (pd.isna(idade) or idade >= lim) else FICA

    # ------------------------------------------------------------- decisão
    def decidir(self, linha: pd.Series, usados: tuple = (), usar_otimizador=True,
                falhas: dict | None = None) -> Decisao:
        """falhas: {votante: tipo}, com tipo em TIPOS_FALHA (True = omissão)."""
        falhas = falhas or {}
        calc = {"A_ML": lambda: self._voto_ml(linha),
                "B_confiabilidade": lambda: self._voto_confiab(linha),
                "C_otimizacao": lambda: self._voto_otimizacao(linha, usados)}
        votos = []
        for nome, f in calc.items():
            tipo = falhas.get(nome)
            if tipo is True or tipo == "valor":
                tipo = "omissao" if tipo is True else "resposta"
            if nome == "C_otimizacao" and not usar_otimizador:
                tipo = "omissao"
            if tipo in ("queda", "omissao"):
                votos.append(Voto(nome, None, motivo=f"falha injetada ({tipo})"))
                continue
            v = f()
            if v.acao is None:
                votos.append(v)
                continue
            if tipo == "temporizacao":
                v = Voto(nome, None, v.valor, "falha injetada (temporização): resposta "
                         "chegou depois do prazo e foi descartada")
            elif tipo == "resposta":
                v.acao = FICA if v.acao == BOX else BOX
                v.motivo += " | falha injetada (resposta incorreta)"
            elif tipo == "arbitraria":
                v.acao = BOX if self.rng.random() < 0.5 else FICA
                v.motivo += " | falha injetada (arbitrária)"
            votos.append(v)
        return self.votar(votos, linha)


# ============================================== replay de corridas de teste
def _sortear_falhas(prob_falha: dict, caidos: set, rng) -> dict:
    """prob_falha: {votante: prob} (omissão) ou {votante: (prob, tipo)}.
    Uma 'queda' sorteada fica valendo até o fim da corrida."""
    falhas = {v: "queda" for v in caidos}
    for k, p in prob_falha.items():
        if k in caidos:
            continue
        prob, tipo = p if isinstance(p, tuple) else (p, "omissao")
        if tipo == "valor":
            tipo = "resposta"
        if rng.random() < prob:
            falhas[k] = tipo
            if tipo == "queda":
                caidos.add(k)
    return falhas


def replay(decisor: Decisor, amostras: pd.DataFrame, corridas: list | None = None,
           prob_falha: dict | None = None, semente: int = 0,
           usar_otimizador: bool = True, janela_temporal: int = 1,
           pilotos: list | None = None, so_ultima: bool = False) -> pd.DataFrame:
    """Reproduz as corridas volta a volta e registra cada decisão.

    janela_temporal: 1 = sem votação temporal; 3 = maioria das 3 últimas voltas.
    """
    rng = np.random.default_rng(semente)
    prob_falha = prob_falha or {}
    sub = amostras if corridas is None else amostras[amostras["corrida_id"].isin(corridas)]
    if pilotos is not None:
        sub = sub[sub["piloto"].isin(pilotos)]
    linhas = []
    for (cid, pil), s in sub.sort_values(["corrida_id", "piloto", "volta"]).groupby(
            ["corrida_id", "piloto"]):
        usados: list = []
        caidos: set = set()
        janela: deque = deque(maxlen=max(janela_temporal, 1))
        ultima = s["volta"].max()
        for _, r in s.iterrows():
            if r["composto"] not in usados:
                usados.append(r["composto"])
            falhas = _sortear_falhas(prob_falha, caidos, rng)
            if so_ultima and r["volta"] != ultima:
                continue
            d = decisor.decidir(r, tuple(usados), usar_otimizador, falhas)
            janela.append(d.acao)
            final = d.acao
            if janela_temporal > 1:
                n_box = sum(a == BOX for a in janela)
                final = BOX if n_box > len(janela) / 2 else (
                    FICA if n_box < len(janela) / 2 else d.acao)
            votos = {v.votante: v for v in d.votos}
            linhas.append({
                "corrida_id": cid, "piloto": pil, "volta": int(r["volta"]),
                "composto": r["composto"], "idade_pneu": r["idade_pneu"],
                "tempo_volta_s": r.get("tempo_volta_s"), "perda_ritmo": r.get("perda_ritmo"),
                "R_cond": r.get("R_cond"), "alvo": int(r["alvo"]),
                "decisao": final, "decisao_instantanea": d.acao, "modo": d.modo,
                "concordancia": d.concordancia,
                **{v: votos[v].acao for v in VOTANTES},
                **{f"valor_{v}": votos[v].valor for v in VOTANTES},
                **{f"motivo_{v}": votos[v].motivo for v in VOTANTES},
                "falhas_injetadas": ", ".join(f"{k}:{t}" for k, t in falhas.items()),
            })
    return pd.DataFrame(linhas)


def avaliar_replay(rep: pd.DataFrame, amostras: pd.DataFrame, horizonte: int) -> dict:
    """Métricas operacionais: acerto da janela, alarmes falsos e antecedência."""
    y = rep["alvo"].values
    yh = (rep["decisao"] == BOX).astype(int).values
    tp = int(((y == 1) & (yh == 1)).sum())
    fp = int(((y == 0) & (yh == 1)).sum())
    fn = int(((y == 1) & (yh == 0)).sum())
    antecedencias = []
    for (cid, pil), s in rep.groupby(["corrida_id", "piloto"]):
        s = s.set_index("volta")
        reais = amostras[(amostras["corrida_id"] == cid) & (amostras["piloto"] == pil)]
        paradas = sorted(set(reais.loc[reais["alvo"] == 1, "volta"].astype(int) + 1))
        blocos = []
        for v in paradas:
            if not blocos or v != blocos[-1][-1] + 1:
                blocos.append([v])
            else:
                blocos[-1].append(v)
        for b in blocos:
            volta_box = b[-1]
            k = 0
            while (volta_box - 1 - k) in s.index and s.loc[volta_box - 1 - k, "decisao"] == BOX:
                k += 1
            antecedencias.append(k)
    modos = rep["modo"].value_counts(normalize=True).to_dict()
    trocas = int((rep.groupby(["corrida_id", "piloto"])["decisao"]
                  .apply(lambda s: (s != s.shift()).sum() - 1)).clip(lower=0).sum())
    return {"precisao": tp / max(tp + fp, 1), "recall": tp / max(tp + fn, 1),
            "f1": 2 * tp / max(2 * tp + fp + fn, 1), "vp": tp, "fp": fp, "fn": fn,
            "paradas_detectadas": float(np.mean([a > 0 for a in antecedencias])) if antecedencias else np.nan,
            "antecedencia_media_voltas": float(np.mean([a for a in antecedencias if a > 0]))
            if any(a > 0 for a in antecedencias) else np.nan,
            "trocas_de_decisao": trocas,
            "fracao_modos": modos, "n_decisoes": int(len(rep))}


# =================================== TMR analítico x observado (Aulas 4 e 9)
def r_tmr(p1, p2, p3) -> float:
    """Probabilidade de a maioria 2-de-3 estar correta, com módulos
    independentes: p1p2 + p1p3 + p2p3 - 2 p1p2p3 (= 3R² - 2R³ se iguais)."""
    return p1 * p2 + p1 * p3 + p2 * p3 - 2 * p1 * p2 * p3


def analisar_redundancia(rep: pd.DataFrame) -> dict:
    """Confiabilidade de cada módulo (fração de voltas em que acertou),
    previsão do TMR e do DMR supondo independência, valor observado e a
    correlação entre os erros (falhas de modo comum)."""
    verdade = np.where(rep["alvo"] == 1, BOX, FICA)
    validos = rep[list(VOTANTES)].notna().all(axis=1).values
    if validos.sum() < 10:
        return {}
    certo = {v: (rep[v].values == verdade)[validos] for v in VOTANTES}
    p = {v: float(c.mean()) for v, c in certo.items()}
    maioria = (sum(certo.values()) >= 2)
    erro = {v: ~c for v, c in certo.items()}
    corr = {}
    for i, a in enumerate(VOTANTES):
        for b in VOTANTES[i + 1:]:
            x, y = erro[a].astype(float), erro[b].astype(float)
            corr[f"{a}~{b}"] = float(np.corrcoef(x, y)[0, 1]) if x.std() and y.std() else 0.0
    pa, pb = p["A_ML"], p["B_confiabilidade"]
    both = certo["A_ML"] & certo["B_confiabilidade"]
    discord = certo["A_ML"] != certo["B_confiabilidade"]
    return {"n_voltas": int(validos.sum()), "confiabilidade_modulo": p,
            "tmr_previsto_independente": r_tmr(*p.values()),
            "tmr_observado": float(maioria.mean()),
            "melhor_modulo_sozinho": max(p.values()),
            "dmr_previsto_corretas": pa * pb,
            "dmr_observado_corretas": float(both.mean()),
            "dmr_previsto_detecta_discrepancia": pa * (1 - pb) + (1 - pa) * pb,
            "dmr_observado_detecta_discrepancia": float(discord.mean()),
            "correlacao_erros": corr}
