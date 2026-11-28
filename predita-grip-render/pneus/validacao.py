"""
Validação dos dados (teste de aceitação).

Duas camadas:
  1. sanear()          -> detecta valores fisicamente impossíveis volta a volta
                          (ex.: pista a 0,0 °C, volta de 10 s, composto vazio),
                          troca por NaN e marca a correção (contenção do erro).
  2. teste_aceitacao() -> decide se o conjunto inteiro é utilizável. Se reprovar,
                          o gerenciador de fontes descarta essa fonte e tenta a
                          próxima, como num bloco de recuperação (Randell, 1975).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import COMPOSTOS_VALIDOS, Config

# Esquema canônico de uma volta, comum a todas as fontes.
COLUNAS_CANONICAS = [
    "ano", "rodada", "corrida_id", "circuito", "piloto", "volta",
    "tempo_volta_s", "stint", "composto", "idade_pneu",
    "entrada_box", "saida_box", "bandeira", "posicao",
    "temp_pista", "temp_ar", "chuva", "total_voltas", "fonte",
]
OBRIGATORIAS = ["corrida_id", "piloto", "volta", "tempo_volta_s",
                "composto", "idade_pneu", "entrada_box"]


@dataclass
class ResultadoValidacao:
    aceito: bool
    problemas: list = field(default_factory=list)
    correcoes: dict = field(default_factory=dict)

    def resumo(self) -> str:
        estado = "ACEITO" if self.aceito else "REJEITADO"
        partes = [f"{estado}"]
        if self.correcoes:
            partes.append("correções: " + ", ".join(
                f"{k}={v}" for k, v in self.correcoes.items() if v))
        if self.problemas:
            partes.append("problemas: " + "; ".join(self.problemas))
        return " | ".join(partes)


def garantir_esquema(df: pd.DataFrame) -> pd.DataFrame:
    for c in COLUNAS_CANONICAS:
        if c not in df.columns:
            df[c] = np.nan
    return df[COLUNAS_CANONICAS + [c for c in df.columns
                                    if c not in COLUNAS_CANONICAS]]


def sanear(df: pd.DataFrame, cfg: Config) -> tuple[pd.DataFrame, dict]:
    """Troca valores impossíveis por NaN e devolve a contagem de correções."""
    df = garantir_esquema(df.copy())
    corr: dict = {}

    n0 = len(df)
    df = df.drop_duplicates(subset=["corrida_id", "piloto", "volta"], keep="first")
    corr["voltas_duplicadas"] = n0 - len(df)

    t = pd.to_numeric(df["tempo_volta_s"], errors="coerce")
    ruim = (t < cfg.tempo_volta_min_s) | (t > cfg.tempo_volta_max_s)
    corr["tempo_volta_impossivel"] = int(ruim.sum())
    df["tempo_volta_s"] = t.mask(ruim)

    for col in ("temp_pista",):
        v = pd.to_numeric(df[col], errors="coerce")
        ruim = (v < cfg.temp_pista_min_c) | (v > cfg.temp_pista_max_c)
        corr[f"{col}_impossivel"] = int(ruim.sum())
        df[col] = v.mask(ruim)

    comp = df["composto"].astype("string").str.upper().str.strip()
    desconhecido = ~comp.isin(COMPOSTOS_VALIDOS)
    corr["composto_desconhecido"] = int(desconhecido.sum())
    df["composto"] = comp.where(~desconhecido)

    idade = pd.to_numeric(df["idade_pneu"], errors="coerce")
    ruim = (idade < 0) | (idade > cfg.idade_pneu_max)
    corr["idade_pneu_impossivel"] = int(ruim.sum())
    df["idade_pneu"] = idade.mask(ruim)

    for col in ("entrada_box", "saida_box", "chuva"):
        df[col] = df[col].fillna(False).astype(bool)

    # Temperatura faltante: usa a mediana da própria corrida; se a corrida
    # inteira estiver sem dado, usa a mediana geral (degradação controlada).
    faltando = df["temp_pista"].isna()
    df["temp_pista"] = df.groupby("corrida_id")["temp_pista"].transform(
        lambda s: s.fillna(s.median()))
    df["temp_pista"] = df["temp_pista"].fillna(df["temp_pista"].median())
    df["temp_pista_imputada"] = faltando
    corr["temp_pista_imputada"] = int(faltando.sum())

    if df["total_voltas"].isna().any():
        df["total_voltas"] = df["total_voltas"].fillna(
            df.groupby("corrida_id")["volta"].transform("max"))
    return df, corr


def teste_aceitacao(df: pd.DataFrame, cfg: Config,
                    correcoes: dict | None = None) -> ResultadoValidacao:
    prob = []
    if df is None or len(df) == 0:
        return ResultadoValidacao(False, ["nenhuma volta recebida"])
    faltam = [c for c in OBRIGATORIAS if c not in df.columns or df[c].isna().all()]
    if faltam:
        prob.append(f"colunas obrigatórias vazias: {faltam}")
    frac_t = df["tempo_volta_s"].notna().mean()
    if frac_t < cfg.fracao_min_tempos_validos:
        prob.append(f"só {frac_t:.0%} dos tempos de volta são válidos")
    frac_c = df["composto"].notna().mean()
    if frac_c < cfg.fracao_min_compostos_conhecidos:
        prob.append(f"só {frac_c:.0%} das voltas têm composto conhecido")
    return ResultadoValidacao(not prob, prob, correcoes or {})
