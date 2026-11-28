"""
Site interativo do sistema de confiabilidade e estratégia de pneus.

Rodar no seu computador:
    python app.py --dados ./base_kaggle                # FastF1 + OpenF1 + base Kaggle
    python app.py --dados ./base_kaggle --sem-fastf1   # sem FastF1
    python app.py --sintetico                          # demonstração sem dados reais
Depois abra http://127.0.0.1:5000
"""
from __future__ import annotations

import argparse
import os
import sys

from flask import Flask, jsonify, render_template, request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pneus.decisor import TIPOS_FALHA  # noqa: E402
from pneus.servico import Servico, limpar  # noqa: E402
from pneus.tolerancia import FalhaFonte, FalhaTotalFontes  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))


def criar_app(servico: Servico) -> Flask:
    app = Flask(__name__, template_folder=os.path.join(BASE, "web", "templates"),
                static_folder=os.path.join(BASE, "web", "static"))
    app.json.ensure_ascii = False
    app.json.sort_keys = False

    @app.errorhandler(FalhaTotalFontes)
    def _sem_fonte(exc):
        return jsonify(erro=f"Nenhuma fonte de dados conseguiu entregar {exc}. "
                            "Veja a aba Fontes de dados.", tipo="falha_total"), 503

    @app.errorhandler(FalhaFonte)
    def _fonte(exc):
        return jsonify(erro=str(exc), tipo="falha_fonte"), 503

    @app.errorhandler(RuntimeError)
    def _runtime(exc):
        return jsonify(erro=str(exc), tipo="estado"), 409

    @app.errorhandler(ValueError)
    def _valor(exc):
        return jsonify(erro=str(exc), tipo="entrada"), 400

    def _num(nome, tipo=float):
        v = request.args.get(nome)
        return tipo(v) if v not in (None, "") else None

    @app.get("/")
    def inicio():
        return render_template("index.html")

    @app.get("/api/status")
    def status():
        return jsonify(servico.status())

    @app.post("/api/fontes/<nome>")
    def derrubar(nome):
        corpo = request.get_json(silent=True) or {}
        return jsonify(servico.derrubar_fonte(nome, bool(corpo.get("derrubada"))))

    @app.get("/api/calendario")
    def calendario():
        return jsonify(servico.calendario(_num("ano", int)))

    @app.get("/api/corrida")
    def corrida():
        return jsonify(servico.corrida(_num("ano", int), _num("rodada", int),
                                       request.args.get("recarregar") == "1"))

    @app.post("/api/treinar")
    def treinar():
        corpo = request.get_json(silent=True) or {}
        anos = [int(a) for a in corpo.get("anos", [])]
        if not anos:
            raise ValueError("informe pelo menos um ano")
        return jsonify(limpar(servico.iniciar_treino(anos, corpo.get("rodadas") or None)))

    @app.get("/api/confiabilidade")
    def confiabilidade():
        return jsonify(servico.confiabilidade(_num("delta"), request.args.get("metodo", "hibrido")))

    @app.get("/api/desgaste")
    def desgaste():
        return jsonify(servico.desgaste())

    @app.get("/api/estrategia")
    def estrategia():
        return jsonify(servico.estrategia(
            request.args.get("circuito"), _num("voltas", int), _num("perda_box"),
            _num("prob_sc"), _num("r_min"), _num("penalidade"), _num("max_paradas", int)))

    @app.get("/api/replay")
    def replay():
        falhas = {}
        for v in ("A_ML", "B_confiabilidade", "C_otimizacao"):
            arg = request.args.get(v)            # ex.: "omissao:0.3" ou "resposta:0.5"
            if arg:
                tipo, prob = arg.split(":")
                if tipo not in TIPOS_FALHA:
                    raise ValueError(f"tipo de falha desconhecido: {tipo}")
                falhas[v] = (float(prob), tipo)
        return jsonify(servico.replay(_num("ano", int), _num("rodada", int),
                                      request.args.get("piloto"),
                                      request.args.get("arquitetura", "tmr"), falhas,
                                      _num("janela_temporal", int) or 1))

    @app.get("/api/disponibilidade")
    def disponibilidade():
        return jsonify(servico.disponibilidade(request.args.get("circuito") or None))

    @app.get("/api/ao_vivo")
    def ao_vivo():
        return jsonify(servico.ao_vivo(request.args.get("chave", "latest"), _num("total_voltas", int)))

    return app


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dados", help="pasta da base Kaggle (CSV)")
    ap.add_argument("--pasta", default="dados_site", help="onde guardar cache e modelo treinado")
    ap.add_argument("--sem-fastf1", action="store_true")
    ap.add_argument("--sem-openf1", action="store_true")
    ap.add_argument("--sintetico", action="store_true", help="gera uma base sintética de demonstração")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--porta", type=int, default=int(os.environ.get("PORT", 5000)))
    a = ap.parse_args()
    if a.sintetico:
        from pneus import sintetico
        a.dados = os.path.join(a.pasta, "base_sintetica")
        if not os.path.exists(os.path.join(a.dados, "races.csv")):
            sintetico.gerar(a.dados)
        print("[!] Base SINTÉTICA de demonstração: não são dados reais de F1.")
    servico = Servico(a.dados, a.pasta, not a.sem_fastf1, not a.sem_openf1)
    criar_app(servico).run(host=a.host, port=a.porta, debug=False, threaded=True)


if __name__ == "__main__":
    main()
