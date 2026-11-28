"""
Mecanismos de tolerância a falhas usados pelo sistema.

Terminologia da disciplina (Aula 1, NBR 5462):
  * defeito: a imperfeição que está na origem, por exemplo o servidor do
    FastF1 fora do ar, um sensor com leitura errada ou um bug no código;
  * erro: o desvio do comportamento correto que o defeito provoca, por
    exemplo um DataFrame vazio ou a pista registrada a 0,0 °C;
  * falha: a manifestação visível, quando o sistema não cumpre o requisito,
    por exemplo entregar uma estratégia de pneus errada.

O objetivo destes mecanismos é impedir que um defeito vire falha.
Estratégia reativa da Aula 3 implementada aqui: tentar novamente, replicação
(várias fontes), check-pointing (cache e modelo salvos em disco) e log das
mensagens (RegistroEventos).

  * com_retentativas ........ redundância temporal: retry (Aula 8)
  * DisjuntorCircuito ....... isola o componente defeituoso e testa a volta
                              dele sozinho (autocura, estratégia proativa da Aula 3)
  * executar_com_timeout .... detecção de falha de temporização (Aula 3)
  * RegistroEventos ......... log das mensagens (Aula 3) e medição da
                              disponibilidade de cada fonte (Aula 4)
"""
from __future__ import annotations

import concurrent.futures as cf
import functools
import random
import time
from dataclasses import dataclass, field
from datetime import datetime


# --------------------------------------------------------------------- erros
class FalhaFonte(Exception):
    """Uma fonte de dados não entregou dados (omissão, erro ou timeout)."""


class FalhaPermanente(FalhaFonte):
    """Falha que não some ao repetir (biblioteca ausente, arquivo inexistente,
    corrida fora da cobertura da fonte). Não gasta retentativas."""


class ForaDeCobertura(FalhaPermanente):
    """A fonte está funcionando, só não tem este dado (ex.: OpenF1 antes de
    2023). Não conta como falha para o disjuntor."""


class DadosRejeitados(Exception):
    """A fonte entregou dados, mas eles reprovaram no teste de aceitação."""


class FalhaTotalFontes(Exception):
    """Todas as fontes redundantes falharam."""


# ------------------------------------------------------- registro de eventos
@dataclass
class Evento:
    momento: str
    componente: str
    tipo: str          # "sucesso" | "falha" | "rejeicao" | "degradacao" | "recuperacao"
    detalhe: str = ""


@dataclass
class RegistroEventos:
    eventos: list = field(default_factory=list)

    def registrar(self, componente: str, tipo: str, detalhe: str = "") -> None:
        self.eventos.append(Evento(datetime.now().isoformat(timespec="seconds"),
                                   componente, tipo, detalhe))

    def disponibilidade(self) -> dict:
        """Disponibilidade observada por componente = sucessos / tentativas."""
        out: dict = {}
        for e in self.eventos:
            d = out.setdefault(e.componente, {"tentativas": 0, "sucessos": 0})
            if e.tipo in ("sucesso", "falha", "rejeicao"):
                d["tentativas"] += 1
                d["sucessos"] += e.tipo == "sucesso"
        for d in out.values():
            d["disponibilidade"] = (d["sucessos"] / d["tentativas"]
                                    if d["tentativas"] else None)
        return out

    def como_tabela(self):
        import pandas as pd
        return pd.DataFrame([e.__dict__ for e in self.eventos])


REGISTRO_GLOBAL = RegistroEventos()


# -------------------------------------------------------------- retentativas
def com_retentativas(tentativas: int = 3, espera_inicial: float = 1.0,
                     fator: float = 2.0, excecoes=(Exception,),
                     nao_repetir=(DadosRejeitados, FalhaPermanente)):
    """Repete a função com recuo exponencial e jitter.

    Falhas transitórias (rede, servidor sobrecarregado) costumam sumir numa
    segunda tentativa. Dados rejeitados pela validação NÃO são repetidos:
    repetir a mesma leitura daria o mesmo erro.
    """
    def decorador(func):
        @functools.wraps(func)
        def envolvida(*args, **kwargs):
            espera = espera_inicial
            ultima = None
            for i in range(1, tentativas + 1):
                try:
                    return func(*args, **kwargs)
                except nao_repetir:
                    raise
                except excecoes as exc:  # noqa: PERF203
                    ultima = exc
                    if i < tentativas:
                        time.sleep(espera * (1 + 0.1 * random.random()))
                        espera *= fator
            raise FalhaFonte(f"{func.__name__}: {tentativas} tentativas falharam "
                             f"({type(ultima).__name__}: {ultima})") from ultima
        return envolvida
    return decorador


# -------------------------------------------------------------------- timeout
def executar_com_timeout(func, timeout_s: float, *args, **kwargs):
    """Executa func numa thread e desiste depois de timeout_s segundos.

    A thread presa não é morta (limitação do Python), mas o sistema segue
    adiante para a próxima fonte, que é o que importa para a disponibilidade.
    """
    executor = cf.ThreadPoolExecutor(max_workers=1)
    futuro = executor.submit(func, *args, **kwargs)
    try:
        return futuro.result(timeout=timeout_s)
    except cf.TimeoutError as exc:
        raise FalhaFonte(f"timeout de {timeout_s:.0f} s") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


# ------------------------------------------------------- disjuntor (breaker)
class DisjuntorCircuito:
    """Circuit breaker com três estados.

    FECHADO     -> chamadas passam; conta falhas consecutivas.
    ABERTO      -> chamadas são recusadas de imediato (fail-fast) durante
                   tempo_recuperacao segundos, poupando tempo e a fonte.
    MEIO_ABERTO -> deixa passar uma chamada de teste; sucesso fecha, falha reabre.
    """
    FECHADO, ABERTO, MEIO_ABERTO = "FECHADO", "ABERTO", "MEIO_ABERTO"

    def __init__(self, nome: str, limiar_falhas: int = 3,
                 tempo_recuperacao: float = 300.0, relogio=time.monotonic):
        self.nome = nome
        self.limiar = limiar_falhas
        self.tempo_recuperacao = tempo_recuperacao
        self.relogio = relogio
        self.estado = self.FECHADO
        self.falhas_consecutivas = 0
        self.aberto_em = None

    def permite(self) -> bool:
        if self.estado == self.ABERTO:
            if self.relogio() - self.aberto_em >= self.tempo_recuperacao:
                self.estado = self.MEIO_ABERTO
                return True
            return False
        return True

    def sucesso(self) -> None:
        self.falhas_consecutivas = 0
        self.estado = self.FECHADO

    def falha(self) -> None:
        self.falhas_consecutivas += 1
        if (self.estado == self.MEIO_ABERTO
                or self.falhas_consecutivas >= self.limiar):
            self.estado = self.ABERTO
            self.aberto_em = self.relogio()

    def __repr__(self):
        return f"Disjuntor({self.nome}: {self.estado}, falhas={self.falhas_consecutivas})"
