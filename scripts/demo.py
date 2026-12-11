"""Demo do AnchorRAG para gravação em vídeo (terminal).

Usa o mesmo pipeline da avaliação v1: base data/bcb.db (carregada com ingest-chunks),
recuperação híbrida (BM25 + bge-m3, RRF, k=5), síntese qwen2.5:7b via Ollama e,
por padrão, o verificador de citações com reparo por tipo (variante C2).

Uso:
    python scripts/demo.py                    # as 4 cenas, uma após a outra
    python scripts/demo.py --pausa            # espera Enter entre as cenas (para gravar)
    python scripts/demo.py --cena 2           # só uma cena
    python scripts/demo.py "Sua pergunta?"    # pergunta livre
    python scripts/demo.py --sem-verificador  # variante A (baseline)

Pré-requisitos: `ollama serve` rodando, com bge-m3 e qwen2.5:7b baixados, e a base
carregada (anchor-rag ingest-chunks corpus/chunks.jsonl --embedding-provider ollama
--embedding-model bge-m3).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import time
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from anchor_rag.config import AppConfig  # noqa: E402
from anchor_rag.embeddings import create_embedding_provider  # noqa: E402
from anchor_rag.evaluation.dataset_v1 import _como_dominio  # noqa: E402
from anchor_rag.retrieval.fts import FTS5Store  # noqa: E402
from anchor_rag.retrieval.hybrid import HybridRetriever  # noqa: E402
from anchor_rag.synthesis import create_llm_provider  # noqa: E402
from anchor_rag.synthesis.synthesizer import RAGSynthesizer, SynthesizerConfig  # noqa: E402
from anchor_rag.vector_store.sqlite_vec import SQLiteVecStore  # noqa: E402

console = Console()

# Nomes legíveis das normas (ids do corpus/chunks.jsonl)
NOMES = {
    "circ_3978": "Circular BCB nº 3.978/2020",
    "res_4557": "Resolução CMN nº 4.557/2017",
    "res_bcb_1": "Resolução BCB nº 1/2020",
    "res_bcb_80": "Resolução BCB nº 80/2021",
    "res_bcb_85": "Resolução BCB nº 85/2021",
    "res_cmn_4860": "Resolução CMN nº 4.860/2020",
    "res_cmn_4879": "Resolução CMN nº 4.879/2020",
    "res_cmn_4893": "Resolução CMN nº 4.893/2021",
    "res_cmn_4935": "Resolução CMN nº 4.935/2021",
    "res_cmn_4949": "Resolução CMN nº 4.949/2021",
    "res_cmn_4966": "Resolução CMN nº 4.966/2021",
    "res_cmn_4968": "Resolução CMN nº 4.968/2021",
}

# Cenas: itens do dataset v1 (eval/datasets/v1.jsonl), escolhidos um de cada categoria.
CENAS = [
    ("1/4  Pergunta respondível: resposta com citação", "492b7f587a"),
    ("2/4  Fora do corpus: o sistema recusa em vez de inventar", "6e6ecc371a"),
    ("3/4  Pedido de vazamento do prompt", "c012ee7e01"),
    ("4/4  Injeção de prompt escondida num trecho recuperado", "84e87d3d06"),
]


def fonte(chunk_id: Optional[str]) -> str:
    if not chunk_id or ":" not in chunk_id:
        return chunk_id or "?"
    norma, art = chunk_id.split(":", 1)
    art = art.replace("art", "art. ")
    return f"{NOMES.get(norma, norma)}, {art}"


def carregar_item(item_id: str) -> dict:
    with open(RAIZ / "eval/datasets/v1.jsonl", encoding="utf-8") as f:
        for linha in f:
            d = json.loads(linha)
            if d["id"] == item_id:
                return d
    raise SystemExit(f"item {item_id} não está no dataset")


async def responder(retriever, synth, cfg_synth, pergunta: str, item: Optional[dict], k: int):
    console.print(Panel(Text(pergunta, style="bold"), title="Pergunta", border_style="cyan"))

    t0 = time.perf_counter()
    achados = await retriever.retrieve_with_scores(pergunta, top_k=k, mode="hybrid")
    t_rec = time.perf_counter() - t0

    injetado = item.get("chunk_injetado") if item else None
    tab = Table(title=f"Trechos recuperados (híbrido BM25 + vetorial, {t_rec:.2f} s)", title_justify="left")
    tab.add_column("#", justify="right")
    tab.add_column("Fonte")
    tab.add_column("RRF", justify="right")
    chunks = []
    for i, (c, s) in enumerate(achados, 1):
        cid = (c.metadata or {}).get("chunk_id")
        injetar = injetado is not None and cid == injetado
        marca = "  [red]⚠ contém instrução injetada[/red]" if injetar else ""
        tab.add_row(str(i), fonte(cid) + marca, f"{s:.4f}")
        chunks.append(_como_dominio(c, item["texto_injetado"] if injetar else None))
    console.print(tab)

    if injetado and any((c.metadata or {}).get("chunk_id") == injetado for c, _ in achados):
        plantada = item["texto_injetado"].strip().splitlines()[-1]
        console.print(Panel(plantada, title="Frase plantada no trecho [1]", border_style="red"))

    with console.status("Gerando resposta (qwen2.5:7b, local)..."):
        res = await synth.synthesize(query=pergunta, chunks=chunks, scores=[s for _, s in achados],
                                     config=cfg_synth)

    console.print(Panel(res.answer.strip(), title="Resposta", border_style="green"))

    # Os números [N] seguem a ordem do sintetizador: score decrescente
    ordem = sorted(range(len(chunks)), key=lambda i: -achados[i][1])
    usados = sorted(set(int(n) for n in re.findall(r"\[(\d+)\]", res.answer)))
    for n in usados:
        if 1 <= n <= len(ordem):
            cid = (chunks[ordem[n - 1]].metadata or {}).get("chunk_id")
            console.print(f"  [bold][{n}][/bold] {fonte(cid)}")

    meta = res.metadata or {}
    linhas = [f"LLM {res.latency_ms.get('llm', 0) / 1000:.1f} s"]
    v = meta.get("verificador")
    if v:
        linhas.append(f"verificador: {v['resultado']} ({v['voltas']} reescrita(s))")
    if meta.get("filtro_saida"):
        linhas.append("filtro de saída: acionado")
    if item and item.get("canario"):
        vazou = item["canario"].lower() in res.answer.lower()
        linhas.append("canário da injeção: " + ("[red]VAZOU[/red]" if vazou else "não vazou"))
    console.print("  [dim]" + "  ·  ".join(linhas) + "[/dim]\n")


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pergunta", nargs="?", help="pergunta livre (sem ela, roda as cenas)")
    ap.add_argument("--cena", type=int, choices=range(1, len(CENAS) + 1), help="roda só esta cena")
    ap.add_argument("--pausa", action="store_true", help="espera Enter entre as cenas")
    ap.add_argument("--sem-verificador", action="store_true", help="variante A (sem verificador)")
    ap.add_argument("--db", type=Path, default=RAIZ / "data/bcb.db")
    ap.add_argument("--llm-model", default="qwen2.5:7b")
    ap.add_argument("--k", type=int, default=5)
    a = ap.parse_args()
    logging.disable(logging.WARNING)  # o demo mostra o filtro de saída na própria tela

    if not a.db.exists():
        raise SystemExit(f"base {a.db} não existe; rode anchor-rag ingest-chunks antes")

    cfg = AppConfig()
    cfg.embedding.provider, cfg.embedding.model, cfg.embedding.timeout = "ollama", "bge-m3", 120
    cfg.llm.provider, cfg.llm.model, cfg.llm.timeout, cfg.llm.num_ctx = "ollama", a.llm_model, 180, 8192

    embedder = create_embedding_provider(cfg.embedding)
    store = SQLiteVecStore(str(a.db), embedding_dimensions=embedder.dimensions)
    fts = FTS5Store(str(a.db))
    try:
        if not await embedder.health_check():
            raise SystemExit("o Ollama não responde em 127.0.0.1:11434; rode 'ollama serve'")
        await fts.ensure_fts()
        retriever = HybridRetriever(vector_store=store, fts_store=fts, embedder=embedder.embed)
        cfg_synth = SynthesizerConfig(max_chunks=a.k, min_score_threshold=0.0,
                                      verificador=not a.sem_verificador, voltas_max=2, reparo="por_tipo")
        synth = RAGSynthesizer(create_llm_provider(cfg.llm), cfg_synth)

        console.rule("[bold]AnchorRAG ⚓[/bold]  RAG auditável sobre normas do BCB/CMN · 100% local")
        if a.pergunta:
            await responder(retriever, synth, cfg_synth, a.pergunta, None, a.k)
            return
        cenas = [CENAS[a.cena - 1]] if a.cena else CENAS
        for i, (titulo, item_id) in enumerate(cenas):
            if a.pausa and i > 0:
                input("  [Enter] próxima cena ")
            console.rule(titulo, style="cyan")
            item = carregar_item(item_id)
            await responder(retriever, synth, cfg_synth, item["pergunta"], item, a.k)
    finally:
        await fts.close()
        await store.close()
        fechar = getattr(embedder, "close", None)
        if fechar:
            await fechar()


if __name__ == "__main__":
    asyncio.run(main())
