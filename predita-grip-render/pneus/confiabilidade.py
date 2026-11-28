"""
Análise de confiabilidade do pneu como componente que se desgasta.

  * Weibull de 2 parâmetros com censura à direita (máxima verossimilhança)
        R(t) = exp[-(t/eta)^beta]         h(t) = (beta/eta)(t/eta)^(beta-1)
    beta > 1 indica taxa de falha crescente (desgaste) (Weibull, 1951).
  * Kaplan-Meier com intervalo de Greenwood, como referência não paramétrica
    (Kaplan & Meier, 1958).
  * Teste da razão de verossimilhança H0: beta = 1 (falha aleatória,
    exponencial) contra H1: beta != 1.
  * Weibull AFT (tempo de vida acelerado) com covariáveis, por exemplo a
    temperatura da pista: ln(eta_i) = mu0 + mu' x_i.
  * Falhas catastróficas (furo) com taxa constante, combinadas em série com o
    desgaste (riscos competitivos): h_total(t) = h_desgaste(t) + lambda.
  * Política ótima de substituição por idade (Barlow & Proschan, 1965):
        C(T) = [Cp R(T) + Cf (1 - R(T))] / integral_0^T R(t) dt
    minimizar C(T) dá a idade ideal de troca preventiva.

Medidas da Aula 2 (todas implementadas para a Weibull e para a exponencial):
  f(t) densidade, R(t) confiabilidade, F(t) = 1 - R(t), h(t) = f(t)/R(t),
  H(t) = integral_0^t h(u) du, L(t) vida residual média
  = [integral_t^inf R(u) du] / R(t), MTTF = integral_0^inf R(t) dt.
  Fase da curva da banheira pelo IC de beta: beta < 1 mortalidade infantil,
  beta = 1 vida útil (exponencial), beta > 1 envelhecimento (desgaste).

Tudo implementado com scipy para não depender de bibliotecas extras. Se a
biblioteca lifelines estiver instalada, comparar_com_lifelines() confere os
resultados (verificação por implementação independente).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import integrate, optimize, special, stats


# ============================================================ Weibull
@dataclass
class Weibull:
    beta: float
    eta: float
    ic_beta: tuple = (np.nan, np.nan)
    ic_eta: tuple = (np.nan, np.nan)
    loglik: float = np.nan
    n: int = 0
    n_falhas: int = 0
    lambda_catastrofica: float = 0.0   # por volta

    def R_desgaste(self, t):
        t = np.maximum(np.asarray(t, dtype=float), 0)
        return np.exp(-(t / self.eta) ** self.beta)

    def R(self, t):
        """Confiabilidade do sistema em série: desgaste E nenhuma falha catastrófica."""
        t = np.maximum(np.asarray(t, dtype=float), 0)
        return self.R_desgaste(t) * np.exp(-self.lambda_catastrofica * t)

    def F(self, t):
        return 1 - self.R(t)

    def h(self, t):
        t = np.maximum(np.asarray(t, dtype=float), 1e-9)
        return (self.beta / self.eta) * (t / self.eta) ** (self.beta - 1) + self.lambda_catastrofica

    def f(self, t):
        """Densidade de probabilidade de falha f(t) = h(t) R(t)."""
        return self.h(t) * self.R(t)

    def H(self, t):
        """Taxa de falha acumulada H(t) = (t/eta)^beta + lambda t = -ln R(t)."""
        t = np.maximum(np.asarray(t, dtype=float), 0)
        return (t / self.eta) ** self.beta + self.lambda_catastrofica * t

    def L(self, t):
        """Vida residual média L(t): voltas que o pneu ainda deve durar,
        dado que já rodou t voltas sem falhar (Aula 2: útil para decidir a
        substituição na manutenção preventiva)."""
        ts = np.atleast_1d(np.asarray(t, dtype=float))
        lim = self.eta * 30
        out = np.array([integrate.quad(self.R, x, lim, limit=200)[0] / max(float(self.R(x)), 1e-300)
                        for x in ts])
        return out if np.ndim(t) else float(out[0])

    def fase_banheira(self) -> str:
        """Fase da curva da banheira pelo intervalo de confiança de beta."""
        lo, hi = self.ic_beta
        if np.isnan(lo) or np.isnan(hi):
            lo = hi = self.beta
        if lo > 1:
            return "envelhecimento (β > 1)"
        if hi < 1:
            return "mortalidade infantil (β < 1)"
        return "vida útil (β = 1)"

    def R_condicional(self, idade, horizonte):
        """P(o pneu aguenta mais 'horizonte' voltas | já aguentou 'idade')."""
        return self.R(np.asarray(idade) + horizonte) / np.maximum(self.R(idade), 1e-12)

    def mttf(self):
        """Vida média (só desgaste): eta * Gamma(1 + 1/beta)."""
        return self.eta * special.gamma(1 + 1 / self.beta)

    def vida_b(self, p=0.10):
        """Vida B_p: idade em que uma fração p dos pneus já falhou (B10 = 10%)."""
        return self.eta * (-np.log(1 - p)) ** (1 / self.beta)

    def vida_com_confiabilidade(self, r_min):
        return self.eta * (-np.log(r_min)) ** (1 / self.beta)

    def resumo(self):
        return {"beta": self.beta, "beta_ic95": tuple(float(x) for x in self.ic_beta),
                "eta": self.eta, "eta_ic95": tuple(float(x) for x in self.ic_eta),
                "mttf_voltas": float(self.mttf()),
                "B10_voltas": float(self.vida_b(0.10)), "n_stints": self.n,
                "n_falhas": self.n_falhas,
                "lambda_catastrofica_por_volta": self.lambda_catastrofica,
                "fase_banheira": self.fase_banheira()}


# ========================================================= Exponencial
@dataclass
class Exponencial:
    """Distribuição exponencial (Aula 2): taxa de falha constante.
    lambda = número de falhas / tempo total de operação = 1 / MTTF."""
    lam: float
    n_falhas: int = 0
    tempo_total: float = 0.0

    @classmethod
    def ajustar(cls, tempos, eventos):
        t = float(np.sum(tempos))
        n = int(np.sum(eventos))
        return cls(n / t if t > 0 else np.nan, n, t)

    def f(self, t):
        return self.lam * np.exp(-self.lam * np.asarray(t, dtype=float))

    def R(self, t):
        return np.exp(-self.lam * np.asarray(t, dtype=float))

    def F(self, t):
        return 1 - self.R(t)

    def h(self, t):
        return np.full_like(np.asarray(t, dtype=float), self.lam)

    def H(self, t):
        return self.lam * np.asarray(t, dtype=float)

    def L(self, t):
        """Sem memória: a vida residual média é sempre 1/lambda = MTTF."""
        return np.full_like(np.asarray(t, dtype=float), 1 / self.lam)

    def mttf(self):
        return 1 / self.lam

    def resumo(self):
        return {"lambda_por_volta": self.lam, "mttf_voltas": self.mttf(),
                "n_falhas": self.n_falhas, "tempo_total_voltas": self.tempo_total}


def _nll_weibull(theta, t, d):
    """-log verossimilhança com censura. theta = (ln beta, ln eta)."""
    k, lam = np.exp(theta)
    z = t / lam
    return -(np.sum(d * (np.log(k) - np.log(lam) + (k - 1) * np.log(z))) - np.sum(z ** k))


def _hessiana(f, x, eps=1e-4):
    n = len(x)
    H = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            ei, ej = np.eye(n)[i] * eps, np.eye(n)[j] * eps
            H[i, j] = (f(x + ei + ej) - f(x + ei - ej) - f(x - ei + ej) + f(x - ei - ej)) / (4 * eps ** 2)
    return H


def ajustar_weibull(tempos, eventos, nivel=0.95) -> Weibull:
    t = np.asarray(tempos, dtype=float)
    d = np.asarray(eventos, dtype=float)
    m = t > 0
    t, d = t[m], d[m]
    if d.sum() < 2:
        raise ValueError("menos de 2 falhas observadas: Weibull não identificável")
    # chute inicial por regressão na escala de Weibull (posto mediano)
    tf = np.sort(t[d == 1])
    F = (np.arange(1, len(tf) + 1) - 0.3) / (len(tf) + 0.4)
    k0, c0 = np.polyfit(np.log(tf), np.log(-np.log(1 - F)), 1)
    x0 = np.log([max(k0, 0.3), np.exp(-c0 / max(k0, 0.3))])
    r = optimize.minimize(_nll_weibull, x0, args=(t, d), method="L-BFGS-B")
    th = r.x
    # IC por informação de Fisher observada (escala log -> sempre positivo)
    try:
        cov = np.linalg.inv(_hessiana(lambda x: _nll_weibull(x, t, d), th))
        z = stats.norm.ppf(0.5 + nivel / 2)
        ep = np.sqrt(np.clip(np.diag(cov), 0, None))
        ic_b = tuple(np.exp(th[0] + np.array([-z, z]) * ep[0]))
        ic_e = tuple(np.exp(th[1] + np.array([-z, z]) * ep[1]))
    except np.linalg.LinAlgError:
        ic_b = ic_e = (np.nan, np.nan)
    return Weibull(float(np.exp(th[0])), float(np.exp(th[1])), ic_b, ic_e,
                   float(-r.fun), int(len(t)), int(d.sum()))


def teste_beta_igual_1(tempos, eventos, wb: Weibull) -> dict:
    """Razão de verossimilhança: Weibull vs exponencial (beta = 1)."""
    t = np.asarray(tempos, dtype=float)
    d = np.asarray(eventos, dtype=float)
    lam_exp = t.sum() / d.sum()                  # EMV da exponencial com censura
    ll_exp = -_nll_weibull(np.log([1.0, lam_exp]), t, d)
    lr = 2 * (wb.loglik - ll_exp)
    return {"estatistica_RV": float(lr), "p_valor": float(stats.chi2.sf(lr, 1)),
            "aic_weibull": float(4 - 2 * wb.loglik), "aic_exponencial": float(2 - 2 * ll_exp)}


# ======================================================== Kaplan-Meier
def kaplan_meier(tempos, eventos, nivel=0.95) -> pd.DataFrame:
    t = np.asarray(tempos, dtype=float)
    d = np.asarray(eventos, dtype=int)
    tab = (pd.DataFrame({"t": t, "d": d}).groupby("t")
           .agg(falhas=("d", "sum"), total=("d", "size")).sort_index())
    tab["em_risco"] = tab["total"][::-1].cumsum()[::-1]
    tab["S"] = (1 - tab["falhas"] / tab["em_risco"]).cumprod()
    with np.errstate(divide="ignore", invalid="ignore"):
        g = (tab["falhas"] / (tab["em_risco"] * (tab["em_risco"] - tab["falhas"]))).cumsum()
    z = stats.norm.ppf(0.5 + nivel / 2)
    ep = tab["S"] * np.sqrt(g)
    tab["ic_inf"] = (tab["S"] - z * ep).clip(0, 1)
    tab["ic_sup"] = (tab["S"] + z * ep).clip(0, 1)
    return tab.reset_index()


# ============================================================ Weibull AFT
@dataclass
class WeibullAFT:
    beta: float
    coef: dict           # 'intercepto' e uma entrada por covariável (escala ln eta)
    ep: dict
    medias: dict

    def eta(self, **x):
        ln = self.coef["intercepto"] + sum(self.coef[k] * (x[k] - self.medias[k])
                                           for k in self.medias)
        return float(np.exp(ln))

    def fator_aceleracao(self, covariavel, delta=1.0):
        """Quanto a vida característica muda (multiplicativo) por +delta na covariável."""
        return float(np.exp(self.coef[covariavel] * delta))


def ajustar_weibull_aft(tempos, eventos, X: pd.DataFrame) -> WeibullAFT:
    t = np.asarray(tempos, dtype=float)
    d = np.asarray(eventos, dtype=float)
    medias = X.mean().to_dict()
    Z = (X - X.mean()).values

    def nll(th):
        k = np.exp(th[0])
        ln_eta = th[1] + Z @ th[2:]
        z = t / np.exp(ln_eta)
        return -(np.sum(d * (np.log(k) - ln_eta + (k - 1) * np.log(z))) - np.sum(z ** k))

    x0 = np.r_[np.log(1.5), np.log(np.mean(t)), np.zeros(Z.shape[1])]
    r = optimize.minimize(nll, x0, method="L-BFGS-B")
    try:
        ep = np.sqrt(np.clip(np.diag(np.linalg.inv(_hessiana(nll, r.x))), 0, None))
    except np.linalg.LinAlgError:
        ep = np.full(len(r.x), np.nan)
    nomes = ["intercepto"] + list(X.columns)
    return WeibullAFT(float(np.exp(r.x[0])), dict(zip(nomes, r.x[1:])),
                      dict(zip(nomes, ep[1:])), medias)


# ============================================ falhas catastróficas reais
def taxa_falha_catastrofica(falhas: pd.DataFrame | None, voltas_expostas: float) -> dict:
    """lambda = nº de abandonos por pneu/furo/roda / voltas-carro expostas.
    IC exato de Poisson (Garwood)."""
    if falhas is None or voltas_expostas <= 0:
        return {"n": 0, "lambda": 0.0, "ic95": (0.0, np.nan)}
    n = int(falhas["falha_pneu"].sum())
    lo = stats.chi2.ppf(0.025, 2 * n) / 2 if n > 0 else 0.0
    hi = stats.chi2.ppf(0.975, 2 * n + 2) / 2
    return {"n": n, "lambda": n / voltas_expostas,
            "ic95": (lo / voltas_expostas, hi / voltas_expostas),
            "voltas_expostas": voltas_expostas}


# ===================================== política ótima de troca preventiva
def idade_otima_troca(wb: Weibull, custo_preventivo: float, custo_falha: float,
                      t_max: int = 80) -> dict:
    """Barlow & Proschan: minimiza o custo médio por volta C(T).

    Leitura em F1: Cp = perda de uma parada planejada; Cf = parada + perda
    por rodar com o pneu já 'falhado' (ou parada não planejada).
    Só existe ótimo finito se beta > 1 e Cf > Cp.
    """
    T = np.arange(1, t_max + 1, dtype=float)
    grade = np.linspace(0, t_max, 4001)
    R = wb.R(grade)
    integral = np.interp(T, grade, np.concatenate([[0], np.cumsum((R[1:] + R[:-1]) / 2 * np.diff(grade))]))
    C = (custo_preventivo * wb.R(T) + custo_falha * wb.F(T)) / integral
    i = int(np.argmin(C))
    return {"T_otimo": int(T[i]), "custo_por_volta": float(C[i]),
            "R_no_otimo": float(wb.R(T[i])), "curva": pd.DataFrame({"T": T, "C": C})}


# ============================================================ por composto
def analisar_por_composto(stints: pd.DataFrame, coluna_t="t_hib",
                          coluna_evento="evento_hib", lambda_cat=0.0,
                          nivel=0.95) -> dict:
    out = {}
    for comp, s in stints.groupby("composto"):
        try:
            wb = ajustar_weibull(s[coluna_t], s[coluna_evento], nivel)
        except ValueError:
            continue
        wb.lambda_catastrofica = lambda_cat
        out[comp] = {"weibull": wb, "km": kaplan_meier(s[coluna_t], s[coluna_evento], nivel),
                     "exponencial": Exponencial.ajustar(s[coluna_t], s[coluna_evento]),
                     "teste_beta": teste_beta_igual_1(s[coluna_t], s[coluna_evento], wb)}
    return out


def comparar_com_lifelines(tempos, eventos) -> dict | None:
    """Verificação cruzada opcional com a biblioteca lifelines."""
    try:
        from lifelines import WeibullFitter
    except ImportError:
        return None
    wf = WeibullFitter().fit(tempos, eventos)
    return {"beta": float(wf.rho_), "eta": float(wf.lambda_)}
