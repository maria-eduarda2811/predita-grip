# Predita Grip

Análise de Confiabilidade e Estratégia Preditiva de Troca de Pneus na Fórmula 1.
Disciplina de Sistemas Tolerantes a Falhas (ESEG, 2026), Prof. João Chang Junior.

Grupo: Maria Eduarda Andrade de Oliveira, Gustavo de Almeida, Vitória Cerqueira de Lima e Gabriela Gomes.

O site usa as 172 corridas (2019–2026) já processadas (`dados_site/cache_corridas.zip`,
extraído na montagem) e o modelo treinado em `dados_site/modelo_treinado.pkl`.
A FastF1 fica desligada no servidor porque exige login F1TV; OpenF1 e a base Kaggle
seguem como fontes redundantes.

Rodar no computador:

```bash
pip install -r requirements.txt
python -m zipfile -e dados_site/cache_corridas.zip dados_site/
python app.py --dados base_kaggle --pasta dados_site
```
