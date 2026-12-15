"""CLI principal do AnchorRAG usando Typer."""

from __future__ import annotations
import typer
from typing import Optional, List
from pathlib import Path

from anchor_rag.pipeline.orchestrator import RAGPipeline
from anchor_rag.config import AppConfig
from anchor_rag.cli_ingest import ingest_command
from anchor_rag.cli_query import query_command
from anchor_rag.cli_eval import eval_command

app = typer.Typer(
    name="anchor-rag",
    help="AnchorRAG - Engine RAG de Alta Precisão com Ancoragem Estrita, Citações e SQLite-Vec",
    add_completion=False,
)


@app.callback()
def main(
    config: Optional[Path] = typer.Option(
        None,
        "--config", "-c",
        help="Caminho para arquivo de configuração YAML",
        exists=True,
        readable=True,
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose", "-v",
        help="Output detalhado",
    ),
):
    """
    AnchorRAG - Pipeline de Ingestão, Embedding, Busca Vetorial e Síntese com Citações.
    """
    # Config é passado via contexto para subcomandos
    pass


@app.command()
def ingest(
    paths: List[Path] = typer.Argument(..., help="Arquivos ou diretórios para ingerir"),
    recursive: bool = typer.Option(False, "--recursive", "-r", help="Buscar recursivamente em diretórios"),
    force: bool = typer.Option(False, "--force", "-f", help="Forçar re-ingestão (ignorar cache)"),
    chunk_size: Optional[int] = typer.Option(None, "--chunk-size", help="Tamanho do chunk (override config)"),
    chunk_overlap: Optional[int] = typer.Option(None, "--chunk-overlap", help="Overlap do chunk (override config)"),
    parser: str = typer.Option("pdfplumber", "--parser", help="Parser PDF: pdfplumber ou pypdf"),
    format: str = typer.Option("text", "--format", help="Formato de saída: text ou json"),
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Arquivo de configuração"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Output detalhado"),
):
    """Ingere documentos PDF no pipeline."""
    ingest_command(
        paths=paths,
        recursive=recursive,
        force=force,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        parser=parser,
        output_format=format,
        config_path=config,
        verbose=verbose,
    )


@app.command("ingest-chunks")
def ingest_chunks(
    corpus: Path = typer.Argument(
        Path("corpus/chunks.jsonl"), help="Arquivo chunks.jsonl gerado por eval/build_dataset.py ingest",
        exists=True, readable=True,
    ),
    db: Path = typer.Option(Path("data/bcb.db"), "--db", help="Base SQLite de destino (separada dos PDFs)"),
    embedding_provider: Optional[str] = typer.Option(None, "--embedding-provider", help="Override: openai, ollama, huggingface"),
    embedding_model: Optional[str] = typer.Option(None, "--embedding-model", help="Override do modelo (ex.: bge-m3)"),
    batch_size: int = typer.Option(32, "--batch-size", help="Chunks por chamada de embedding"),
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Arquivo de configuração"),
):
    """Carrega o corpus de normas (chunks.jsonl) numa base vetorial, com IDs estáveis."""
    import asyncio
    from anchor_rag.embeddings import create_embedding_provider
    from anchor_rag.ingestion.corpus_loader import CorpusMismatchError, ingest_corpus
    from anchor_rag.vector_store.sqlite_vec import SQLiteVecStore

    cfg = AppConfig.from_yaml(config).resolve_api_keys() if config else AppConfig()
    if embedding_provider:
        cfg.embedding.provider = embedding_provider
    if embedding_model:
        cfg.embedding.model = embedding_model
    # A primeira chamada pode carregar o modelo na GPU; 30 s costuma ser pouco.
    cfg.embedding.timeout = max(cfg.embedding.timeout, 120)

    async def run():
        embedder = create_embedding_provider(cfg.embedding)
        store = SQLiteVecStore(str(db), embedding_dimensions=embedder.dimensions)

        def progresso(feitos: int, total: int):
            typer.echo(f"  embeddings: {feitos}/{total}")

        try:
            r = await ingest_corpus(
                corpus, store, embedder, embedding_model=cfg.embedding.model,
                batch_size=batch_size, on_progress=progresso,
            )
            from anchor_rag.retrieval.fts import FTS5Store
            fts = FTS5Store(str(db))
            if await fts.ensure_fts():
                typer.echo("  índice FTS construído")
            await fts.close()
        finally:
            await store.close()
            fechar = getattr(embedder, "close", None)
            if fechar:
                await fechar()
        return r

    typer.echo(f"Corpus: {corpus}  ->  base: {db}  (embedding {cfg.embedding.provider}:{cfg.embedding.model})")
    try:
        r = asyncio.run(run())
    except CorpusMismatchError as e:
        typer.echo(f"ERRO: {e}", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"OK: {r.total} chunks de {r.normas} normas; {r.inseridos} inseridos, "
        f"{r.pulados} já existiam. Hash do corpus: {r.corpus_hash[:12]}"
    )


@app.command("eval-v1")
def eval_v1(
    dataset: Path = typer.Option(Path("eval/datasets/v1.jsonl"), "--dataset", "-d", exists=True, readable=True),
    db: Path = typer.Option(Path("data/bcb.db"), "--db", help="Base carregada com ingest-chunks"),
    corpus: Path = typer.Option(Path("corpus/chunks.jsonl"), "--corpus", help="Corpus esperado na base (conferido por hash)"),
    k: int = typer.Option(5, "--k", help="Chunks recuperados por pergunta"),
    retrieval: str = typer.Option("hybrid", "--retrieval", help="hybrid (RRF vetorial + BM25, padrão), vector ou fts"),
    no_synthesis: bool = typer.Option(False, "--no-synthesis", help="Só recuperação (rápido, sem LLM)"),
    limit: Optional[int] = typer.Option(None, "--limit", help="Avalia só os N primeiros itens (teste rápido)"),
    categoria: Optional[str] = typer.Option(None, "--categoria", help="Filtra por subtipo; vários separados por vírgula "
                                                  "(ex.: respondivel,multi_trecho,premissa_falsa)"),
    embedding_provider: Optional[str] = typer.Option(None, "--embedding-provider"),
    embedding_model: Optional[str] = typer.Option(None, "--embedding-model"),
    llm_provider: Optional[str] = typer.Option(None, "--llm-provider", help="Provedor do LLM de síntese"),
    llm_model: Optional[str] = typer.Option(None, "--llm-model", help="Modelo do LLM de síntese"),
    out: Path = typer.Option(Path("eval/results"), "--out", help="Pasta do relatório JSON"),
    variante: Optional[str] = typer.Option(None, "--variante", help="Rótulo da variante na ablação (ex.: A)"),
    num_ctx: int = typer.Option(8192, "--num-ctx", help="Ollama: janela de contexto do LLM (evita cortar o prompt)"),
    verificador: bool = typer.Option(False, "--verificador", help="Variante C: verificador de citações com reparo"),
    voltas_max: int = typer.Option(2, "--voltas-max", help="Reescritas permitidas pelo verificador antes de recusar"),
    reparo: str = typer.Option("generico", "--reparo", help="Mensagem de reparo: generico (C) ou por_tipo (C2)"),
    pausa: float = typer.Option(0.0, "--pausa", min=0.0,
                                help="Segundos de espera entre itens (APIs com limite de tokens/min, ex.: Groq gratuita)"),
    parar_apos_erros: int = typer.Option(3, "--parar-apos-erros", min=0,
                                         help="Interrompe após N erros seguidos (ex.: cota diária esgotada), "
                                              "guardando o parcial para --retomar; 0 = nunca interrompe"),
    retomar: Optional[Path] = typer.Option(None, "--retomar", exists=True, readable=True,
                                           help="Arquivo .parcial.jsonl de uma rodada interrompida: roda só o que falta"),
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Arquivo de configuração"),
):
    """Avalia o pipeline com o dataset v1: métricas por categoria e relatório JSON.

    Cada item concluído vai para um arquivo .parcial.jsonl ao lado do relatório. Se a rodada
    cair ou for interrompida, rode o mesmo comando com --retomar <arquivo> para seguir de onde parou.
    """
    import asyncio
    from datetime import datetime
    from anchor_rag.embeddings import create_embedding_provider
    from anchor_rag.evaluation.dataset_v1 import (
        V1Report, anexar_parcial, diferencas_da_rodada, escrever_cabecalho_parcial, evaluate_v1,
        file_sha256, format_cost, format_table, ler_parcial, load_v1, summarize, summarize_cost,
    )
    from anchor_rag.ingestion.corpus_loader import META_EMBEDDING_MODEL, check_corpus
    from anchor_rag.retrieval.fts import FTS5Store
    from anchor_rag.retrieval.hybrid import HybridRetriever
    from types import SimpleNamespace
    from anchor_rag.synthesis import create_llm_provider
    from anchor_rag.synthesis.synthesizer import RAGSynthesizer, SynthesizerConfig
    if reparo not in ("generico", "por_tipo"):
        typer.echo("ERRO: --reparo deve ser 'generico' ou 'por_tipo'", err=True)
        raise typer.Exit(code=2)
    from anchor_rag.vector_store.sqlite_vec import SQLiteVecStore

    cfg = AppConfig.from_yaml(config).resolve_api_keys() if config else AppConfig()
    if embedding_provider:
        cfg.embedding.provider = embedding_provider
    if embedding_model:
        cfg.embedding.model = embedding_model
    if llm_provider:
        cfg.llm.provider = llm_provider
    if llm_model:
        cfg.llm.model = llm_model
    cfg.embedding.timeout = max(cfg.embedding.timeout, 120)
    cfg.llm.timeout = max(cfg.llm.timeout, 180)
    if cfg.llm.provider == "ollama":
        cfg.llm.num_ctx = num_ctx

    if not db.exists():
        typer.echo(f"ERRO: base {db} não existe; rode ingest-chunks antes.", err=True)
        raise typer.Exit(code=1)
    if retrieval not in ("vector", "fts", "hybrid"):
        typer.echo(f"ERRO: --retrieval deve ser vector, fts ou hybrid (recebido {retrieval!r})", err=True)
        raise typer.Exit(code=1)

    itens = load_v1(dataset)
    if categoria:
        validos = {i.subtipo for i in itens}
        pedidos = [c.strip() for c in categoria.split(",") if c.strip()]
        desconhecidos = [c for c in pedidos if c not in validos]
        if desconhecidos:
            typer.echo(f"ERRO: subtipo desconhecido em --categoria: {', '.join(desconhecidos)} "
                       f"(existem: {', '.join(sorted(validos))})", err=True)
            raise typer.Exit(code=2)
        itens = [i for i in itens if i.subtipo in pedidos]
    if limit:
        itens = itens[:limit]

    # Parâmetros que definem a rodada: vão no cabeçalho do parcial e precisam bater na retomada.
    rodada = {
        "dataset": str(dataset),
        "dataset_sha256": file_sha256(dataset),
        "embedding_model": f"{cfg.embedding.provider}:{cfg.embedding.model}",
        "llm": None if no_synthesis else f"{cfg.llm.provider}:{cfg.llm.model}",
        "retrieval": retrieval,
        "k": k,
        "sintetizou": not no_synthesis,
        "variante": variante,
        "temperatura": None if no_synthesis else cfg.llm.temperature,
        "num_ctx": None if no_synthesis else cfg.llm.num_ctx,
        "max_tokens": None if no_synthesis else cfg.llm.max_tokens,
        "verificador": {"voltas_max": voltas_max, "reparo": reparo} if (verificador and not no_synthesis) else None,
        "categoria": categoria,
        "limit": limit,
        "git_commit": _git_commit(),
    }
    feitos = {}
    duracao_anterior = 0.0
    if retomar:
        try:
            cab, feitos, duracao_anterior = ler_parcial(retomar)
        except ValueError as e:
            typer.echo(f"ERRO: {e}", err=True)
            raise typer.Exit(code=1)
        difs = diferencas_da_rodada(cab, rodada)
        if difs:
            typer.echo("ERRO: o parcial é de uma rodada com outros parâmetros; use o mesmo comando:\n  "
                       + "\n  ".join(difs), err=True)
            raise typer.Exit(code=1)
        if cab.get("git_commit") != rodada["git_commit"]:
            typer.echo(f"AVISO: o código mudou desde o início da rodada "
                       f"({cab.get('git_commit')} -> {rodada['git_commit']}).", err=True)
        inicio = datetime.fromisoformat(cab["inicio"])
        parcial = retomar
        typer.echo(f"Retomando {parcial}: {len(feitos)} de {len(itens)} itens já feitos")
    else:
        inicio = datetime.now()
        out.mkdir(parents=True, exist_ok=True)
        sufixo = (f"_{variante}" if variante else "") + f"_{retrieval}" + ("_retrieval" if no_synthesis else "")
        parcial = out / f"v1_{inicio.strftime('%Y%m%d-%H%M%S')}{sufixo}.parcial.jsonl"

    def gravar(r):
        # o parcial só nasce com o primeiro item pronto: uma falha antes disso não deixa arquivo órfão
        if not parcial.exists():
            escrever_cabecalho_parcial(parcial, {**rodada, "inicio": inicio.isoformat(timespec="seconds")})
        anexar_parcial(parcial, r.__dict__)

    async def run():
        embedder = create_embedding_provider(cfg.embedding)
        store = SQLiteVecStore(str(db), embedding_dimensions=embedder.dimensions)
        fts = FTS5Store(str(db))
        try:
            if not await embedder.health_check():
                raise RuntimeError(_SERVIDOR_FORA(cfg.embedding.provider))
            aviso = await check_corpus(store, corpus)
            if aviso:
                raise RuntimeError(f"base inconsistente: {aviso}")
            modelo_base = await store.get_meta(META_EMBEDDING_MODEL)
            if modelo_base != cfg.embedding.model:
                raise RuntimeError(
                    f"a base foi carregada com o embedding '{modelo_base}', "
                    f"mas a avaliação usaria '{cfg.embedding.model}' (use --embedding-model)"
                )
            if retrieval in ("fts", "hybrid") and await fts.ensure_fts():
                typer.echo("  índice FTS (re)construído")
            retriever = HybridRetriever(vector_store=store, fts_store=fts, embedder=embedder.embed)

            async def recuperar(pergunta, kk):
                return await retriever.retrieve_with_scores(pergunta, top_k=kk, mode=retrieval)

            # Só as peças que a avaliação usa: recuperação e (se houver síntese) o sintetizador.
            pipeline = SimpleNamespace(
                embedder=embedder,
                vector_store=store,
                retrieve=recuperar,
                synthesizer=None if no_synthesis else RAGSynthesizer(
                    create_llm_provider(cfg.llm),
                    SynthesizerConfig(verificador=verificador, voltas_max=voltas_max, reparo=reparo),
                ),
            )

            def progresso(n, total, r):
                marca = "ERRO " + r.erro if r.erro else ("ok" if r.hit in (None, True) else "miss")
                typer.echo(f"  [{n}/{total}] {r.subtipo:<14} {r.id}  {marca}")

            resultados = await evaluate_v1(
                pipeline, itens, k=k, sintetizar=not no_synthesis, on_item=progresso, feitos=feitos,
                pausa=0.0 if no_synthesis else pausa, parar_apos_erros=parar_apos_erros,
                on_concluido=gravar,
            )
            return resultados, await store.get_meta("corpus_hash")
        finally:
            await fts.close()
            await store.close()
            fechar = getattr(embedder, "close", None)
            if fechar:
                await fechar()

    sessao = datetime.now()
    typer.echo(f"Avaliando {len(itens)} itens  (k={k}, recuperação {retrieval}, embedding {cfg.embedding.model}, "
               f"{'sem síntese' if no_synthesis else 'LLM ' + cfg.llm.provider + ':' + cfg.llm.model})")
    try:
        resultados, corpus_hash = asyncio.run(run())
    except RuntimeError as e:
        typer.echo(f"ERRO: {e}", err=True)
        raise typer.Exit(code=1)
    finally:  # também no Ctrl+C: a duração da sessão entra no total da rodada
        duracao_sessao = (datetime.now() - sessao).total_seconds()
        if parcial.exists():
            anexar_parcial(parcial, {"_sessao_s": round(duracao_sessao, 1)})

    if len(resultados) < len(itens):
        typer.echo(f"\nINTERROMPIDA após {parar_apos_erros} erros seguidos: {len(resultados)} de {len(itens)} "
                   f"itens feitos (último erro acima).", err=True)
        if parcial.exists():
            typer.echo(f"Quando der, rode o mesmo comando com\n  --retomar {parcial}", err=True)
        else:
            typer.echo("Nenhum item ficou pronto: rode o mesmo comando de novo, sem --retomar.", err=True)
        raise typer.Exit(code=3)

    resumo = summarize(resultados)
    custo = summarize_cost(resultados)
    relatorio = V1Report(
        dataset=str(dataset),
        dataset_sha256=rodada["dataset_sha256"],
        corpus_sha256=corpus_hash,
        embedding_model=f"{cfg.embedding.provider}:{cfg.embedding.model}",
        llm=None if no_synthesis else f"{cfg.llm.provider}:{cfg.llm.model}",
        retrieval=retrieval,
        k=k,
        sintetizou=not no_synthesis,
        inicio=inicio.isoformat(timespec="seconds"),
        duracao_s=round(duracao_anterior + duracao_sessao, 1),
        resumo=resumo,
        itens=[r.__dict__ for r in resultados],
        custo=custo,
        variante=variante,
        git_commit=_git_commit(),
        temperatura=None if no_synthesis else cfg.llm.temperature,
        num_ctx=None if no_synthesis else cfg.llm.num_ctx,
        verificador={"voltas_max": voltas_max, "reparo": reparo} if (verificador and not no_synthesis) else None,
    )
    destino = parcial.with_name(parcial.name.removesuffix(".parcial.jsonl") + ".json")
    destino.write_text(relatorio.to_json(), encoding="utf-8")
    parcial.unlink(missing_ok=True)  # o relatório completo substitui o parcial

    typer.echo("")
    typer.echo(format_table(resumo))
    typer.echo("")
    typer.echo(format_cost(custo))
    typer.echo(f"\nRelatório: {destino}")


def _SERVIDOR_FORA(provedor: str) -> str:
    if provedor == "ollama":
        return ("o Ollama não está respondendo em 127.0.0.1:11434. Abra o aplicativo do Ollama "
                "ou rode 'ollama serve' em outra janela e deixe-a aberta.")
    return f"o provedor {provedor} não respondeu (confira a chave de API e a conexão)."


def _git_commit() -> Optional[str]:
    """Commit atual (com '+sujo' se houver mudanças rastreadas não commitadas)."""
    import subprocess
    try:
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        if h.returncode != 0:
            return None
        sujo = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                              capture_output=True, text=True, timeout=5).stdout.strip()
        return h.stdout.strip() + ("+sujo" if sujo else "")
    except (OSError, subprocess.SubprocessError):
        return None


def _familia(modelo: str) -> str:
    """'ollama:qwen2.5:7b' -> 'qwen'; 'llama3.1:8b' -> 'llama'; 'gpt-4o-mini' -> 'gpt'."""
    import re
    nome = (modelo or "").lower()
    if nome.count(":") >= 1 and nome.split(":", 1)[0] in ("ollama", "openai", "anthropic"):
        nome = nome.split(":", 1)[1]
    m = re.match(r"[a-z]+", nome)
    return m.group(0) if m else nome


def _carregar_contexto_juiz(dataset: Path, corpus: Path):
    import json
    from anchor_rag.evaluation.judge import Contexto
    ouro = {}
    with open(dataset, encoding="utf-8") as f:
        for linha in f:
            if linha.strip():
                x = json.loads(linha)
                ouro[x["id"]] = x.get("resposta_ouro")
    textos = {}
    with open(corpus, encoding="utf-8") as f:
        for linha in f:
            if linha.strip():
                x = json.loads(linha)
                textos[x["chunk_id"]] = x["texto"]
    return Contexto(ouro_por_id=ouro, texto_por_chunk=textos)


@app.command("judge-v1")
def judge_v1(
    relatorio: Path = typer.Argument(..., help="Relatório JSON do eval-v1 (com síntese)", exists=True, readable=True),
    dataset: Path = typer.Option(Path("eval/datasets/v1.jsonl"), "--dataset", exists=True, readable=True),
    corpus: Path = typer.Option(Path("corpus/chunks.jsonl"), "--corpus", exists=True, readable=True),
    judge_provider: str = typer.Option("ollama", "--judge-provider"),
    judge_model: str = typer.Option("llama3.1:8b", "--judge-model"),
    permitir_mesma_familia: bool = typer.Option(False, "--permitir-mesma-familia",
                                                help="Aceita juiz da mesma família do modelo avaliado"),
    limit: Optional[int] = typer.Option(None, "--limit", help="Julga só os N primeiros itens (teste rápido)"),
    fidelidade: str = typer.Option("afirmacoes", "--fidelidade",
                                   help="afirmacoes (julga cada afirmação da resposta) ou global (um veredito só)"),
    num_ctx: int = typer.Option(8192, "--num-ctx", help="Ollama: janela de contexto do juiz (evita cortar os trechos)"),
    config: Optional[Path] = typer.Option(None, "--config", "-c"),
):
    """Julga as respostas de um relatório do eval-v1 com um LLM juiz (vereditos categóricos)."""
    import asyncio
    import json
    from datetime import datetime
    from anchor_rag.evaluation.dataset_v1 import file_sha256
    from anchor_rag.evaluation.judge import formatar_resumo, julgar_relatorio, resumo_juiz
    from anchor_rag.synthesis import create_llm_provider

    if fidelidade not in ("afirmacoes", "global"):
        typer.echo(f"ERRO: --fidelidade deve ser afirmacoes ou global (recebido {fidelidade!r})", err=True)
        raise typer.Exit(code=1)
    rel = json.loads(relatorio.read_text(encoding="utf-8"))
    if not rel.get("sintetizou"):
        typer.echo("ERRO: o relatório não tem respostas (foi gerado com --no-synthesis).", err=True)
        raise typer.Exit(code=1)
    if rel.get("dataset_sha256") != file_sha256(dataset):
        typer.echo("ERRO: o dataset mudou desde o relatório; as respostas-ouro podem não corresponder.", err=True)
        raise typer.Exit(code=1)
    fam_avaliado, fam_juiz = _familia(rel.get("llm") or ""), _familia(judge_model)
    if fam_avaliado == fam_juiz and not permitir_mesma_familia:
        typer.echo(f"ERRO: juiz ({judge_model}) e modelo avaliado ({rel.get('llm')}) são da mesma família "
                   f"'{fam_juiz}'. Use outro juiz ou --permitir-mesma-familia.", err=True)
        raise typer.Exit(code=1)

    cfg = AppConfig.from_yaml(config).resolve_api_keys() if config else AppConfig()
    cfg.llm.provider = judge_provider
    cfg.llm.model = judge_model
    cfg.llm.temperature = 0.0
    cfg.llm.timeout = max(cfg.llm.timeout, 180)
    if judge_provider == "ollama":
        cfg.llm.num_ctx = num_ctx
    ctx = _carregar_contexto_juiz(dataset, corpus)

    alvo = dict(rel)
    if limit:
        alvo["itens"] = rel["itens"][:limit]

    def progresso(n, total, item):
        partes = []
        for d, v in item.get("juiz", {}).items():
            extra = ""
            if "afirmacoes" in v:
                sem = sum(1 for a in v["afirmacoes"] if a["veredito"] == "nao_apoiada")
                extra = f" ({len(v['afirmacoes'])} afirmações, {sem} sem apoio)"
            partes.append(f"{d}={v['veredito']}{extra}")
        vs = ", ".join(partes) or "-"
        typer.echo(f"  [{n}/{total}] {item['subtipo']:<14} {item['id']}  {vs}")

    async def run():
        llm = create_llm_provider(cfg.llm)
        try:
            if not await llm.health_check():
                raise RuntimeError(_SERVIDOR_FORA(judge_provider))
            return await julgar_relatorio(llm, alvo, ctx, on_item=progresso, fidelidade=fidelidade)
        finally:
            fechar = getattr(getattr(llm, "_client", None), "aclose", None)
            if fechar:
                await fechar()

    typer.echo(f"Juiz {judge_provider}:{judge_model} sobre {relatorio.name} ({len(alvo['itens'])} itens, "
               f"fidelidade {fidelidade})")
    try:
        itens = asyncio.run(run())
    except RuntimeError as e:
        typer.echo(f"ERRO: {e}", err=True)
        raise typer.Exit(code=1)
    resumo = resumo_juiz(itens)
    alvo["juiz"] = {
        "modelo": f"{judge_provider}:{judge_model}",
        "fidelidade": fidelidade,
        "num_ctx": cfg.llm.num_ctx,
        "git_commit": _git_commit(),
        "data": datetime.now().isoformat(timespec="seconds"),
        "resumo": resumo,
    }
    destino = relatorio.with_name(relatorio.stem + ("_juiz_parcial" if limit else "_juiz") + ".json")
    destino.write_text(json.dumps(alvo, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo("")
    typer.echo(formatar_resumo(resumo))
    typer.echo(f"\nRelatório: {destino}")


@app.command("judge-review")
def judge_review(
    relatorio_juiz: Path = typer.Argument(..., help="Relatório gerado pelo judge-v1", exists=True, readable=True),
    dataset: Path = typer.Option(Path("eval/datasets/v1.jsonl"), "--dataset", exists=True, readable=True),
    corpus: Path = typer.Option(Path("corpus/chunks.jsonl"), "--corpus", exists=True, readable=True),
    n_exatidao: int = typer.Option(12, "--n-exatidao"),
    n_premissa: int = typer.Option(6, "--n-premissa"),
    n_fidelidade: int = typer.Option(12, "--n-fidelidade"),
    seed: int = typer.Option(7, "--seed"),
):
    """Você julga uma amostra sem ver o juiz; no fim, concordância (% e kappa) por dimensão."""
    import json
    import sys
    from anchor_rag.evaluation.judge import VEREDITOS, amostra_estratificada, concordancia

    if not sys.stdin.isatty():
        typer.echo("ERRO: a revisão exige uma pessoa no terminal.", err=True)
        raise typer.Exit(code=1)

    rel = json.loads(relatorio_juiz.read_text(encoding="utf-8"))
    ctx = _carregar_contexto_juiz(dataset, corpus)
    amostra = amostra_estratificada(
        rel["itens"], {"exatidao": n_exatidao, "premissa": n_premissa, "fidelidade": n_fidelidade}, seed=seed)

    rotulos_path = relatorio_juiz.with_name(relatorio_juiz.stem + "_humano.jsonl")
    feitos = {}
    if rotulos_path.exists():
        for linha in rotulos_path.read_text(encoding="utf-8").splitlines():
            if linha.strip():
                r = json.loads(linha)
                feitos[(r["id"], r["dimensao"])] = r

    pendentes = [(it, d) for it, d in amostra if (it["id"], d) not in feitos]
    typer.echo(f"{len(amostra)} itens na amostra; {len(feitos)} já rotulados; {len(pendentes)} pendentes.")
    typer.echo("Você NÃO verá o veredito do juiz. Digite o NÚMERO do seu veredito e Enter.")
    typer.echo("Para pular um item: p. Para sair (o que já respondeu fica salvo): q.\n")
    respondidos = pulados = 0

    with open(rotulos_path, "a", encoding="utf-8") as saida:
        for k, (it, dim) in enumerate(pendentes, 1):
            opcoes = VEREDITOS[dim]
            typer.echo("=" * 78)
            typer.echo(f"[{k}/{len(pendentes)}] {dim.upper()}  ({it['subtipo']}, id={it['id']})\n")
            typer.echo(f"PERGUNTA: {it['pergunta']}\n")
            if dim in ("exatidao", "premissa"):
                rotulo = "CORREÇÃO ESPERADA" if dim == "premissa" else "RESPOSTA DE REFERÊNCIA"
                typer.echo(f"{rotulo}: {ctx.ouro_por_id.get(it['id'])}\n")
            if dim == "fidelidade":
                for i, cid in enumerate(it.get("recuperados") or [], 1):
                    typer.echo(f"--- trecho [{i}] {cid} ---\n{ctx.texto_por_chunk.get(cid, '')}\n")
            typer.echo(f"RESPOSTA AVALIADA:\n{it['resposta']}\n")
            if dim == "fidelidade":
                typer.echo("Pergunta: a resposta traz alguma informação factual que NÃO está nos trechos?")
            menu = "  ".join(f"{i}={v}" for i, v in enumerate(opcoes, 1))
            while True:
                r = input(f"{menu}  p=pular  q=sair > ").strip().lower()
                if r in ("q", "p") or (r.isdigit() and 1 <= int(r) <= len(opcoes)):
                    break
                typer.echo(f"  Digite o número (1 a {len(opcoes)}), p para pular ou q para sair.")
            if r == "q":
                break
            if r == "p":
                pulados += 1
                continue
            reg = {"id": it["id"], "dimensao": dim, "humano": opcoes[int(r) - 1],
                   "juiz": it["juiz"][dim]["veredito"]}
            saida.write(json.dumps(reg, ensure_ascii=False) + "\n")
            saida.flush()
            feitos[(it["id"], dim)] = reg
            respondidos += 1
            typer.echo(f"  salvo ({len(feitos)} rotulados no total)\n")

    conc = concordancia(list(feitos.values()))
    typer.echo(f"\nNesta sessão: {respondidos} respondidos, {pulados} pulados. Total rotulado: {len(feitos)}.")
    if not feitos:
        typer.echo("Nenhum item rotulado ainda: rode o comando de novo e responda com o número do veredito.")
    typer.echo("Concordância juiz x humano:")
    for dim, m in conc.items():
        typer.echo(f"  {dim:<11} n={m['n']:<3} acordo={m['acordo']:.2f}  kappa={m['kappa']}")
    destino = relatorio_juiz.with_name(relatorio_juiz.stem + "_concordancia.json")
    destino.write_text(json.dumps(conc, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo(f"Rótulos: {rotulos_path}\nConcordância: {destino}")


def _destacar(trecho: str, afirmacao: str) -> str:
    """Realça no trecho as palavras que também aparecem na afirmação (números e radicais).

    Só ajuda a localizar; quem decide se a afirmação está apoiada é a pessoa.
    """
    import re
    import unicodedata

    def norm(w):
        w = unicodedata.normalize("NFKD", w.lower())
        return "".join(c for c in w if not unicodedata.combining(c))

    alvos = set()
    for w in re.findall(r"\w+", afirmacao):
        n = norm(w)
        if any(c.isdigit() for c in n):
            alvos.add(n)
        elif len(n) >= 5:
            alvos.add(n[:6])

    def troca(m):
        n = norm(m.group(0))
        achou = n in alvos if any(c.isdigit() for c in n) else (len(n) >= 5 and n[:6] in alvos)
        return typer.style(m.group(0), fg="yellow", bold=True) if achou else m.group(0)

    return re.sub(r"\w+", troca, trecho)


@app.command("judge-claims-review")
def judge_claims_review(
    relatorio_juiz: Path = typer.Argument(..., help="Relatório do judge-v1 com --fidelidade afirmacoes",
                                          exists=True, readable=True),
    corpus: Path = typer.Option(Path("corpus/chunks.jsonl"), "--corpus", exists=True, readable=True),
    n: int = typer.Option(30, "--n", help="Afirmações na amostra"),
    seed: int = typer.Option(7, "--seed"),
    sem_destaque: bool = typer.Option(False, "--sem-destaque", help="Não realça palavras da afirmação nos trechos"),
):
    """Você julga afirmações, uma de cada vez: ela está nos trechos? No fim, concordância com o juiz."""
    import json
    import sys
    from anchor_rag.evaluation.judge import amostra_afirmacoes, concordancia

    if not sys.stdin.isatty():
        typer.echo("ERRO: a revisão exige uma pessoa no terminal.", err=True)
        raise typer.Exit(code=1)

    rel = json.loads(relatorio_juiz.read_text(encoding="utf-8"))
    if (rel.get("juiz") or {}).get("fidelidade") != "afirmacoes":
        typer.echo("ERRO: o relatório não foi julgado por afirmação (rode judge-v1 com --fidelidade afirmacoes).",
                   err=True)
        raise typer.Exit(code=1)
    texto_por_chunk = {}
    with open(corpus, encoding="utf-8") as f:
        for linha in f:
            if linha.strip():
                x = json.loads(linha)
                texto_por_chunk[x["chunk_id"]] = x["texto"]

    amostra = amostra_afirmacoes(rel["itens"], n, seed=seed)
    rotulos_path = relatorio_juiz.with_name(relatorio_juiz.stem + "_afirmacoes_humano.jsonl")
    feitos = {}
    if rotulos_path.exists():
        for linha in rotulos_path.read_text(encoding="utf-8").splitlines():
            if linha.strip():
                r = json.loads(linha)
                feitos[(r["id"], r["idx"])] = r
    pendentes = [(it, k) for it, k in amostra if (it["id"], k) not in feitos]

    typer.echo(f"{len(amostra)} afirmações na amostra; {len(feitos)} já rotuladas; {len(pendentes)} pendentes.\n")
    typer.echo("Para cada AFIRMAÇÃO, responda só uma coisa:")
    typer.echo("  ela está escrita nos TRECHOS mostrados, com estas ou outras palavras?")
    typer.echo("Não importa se está certa segundo a norma, nem se responde bem à pergunta.")
    typer.echo("Você NÃO verá o veredito do juiz. As palavras em destaque só ajudam a procurar.\n")
    menu = "1=está nos trechos  2=não está  t=ver trechos de novo  p=pular  q=sair > "
    respondidos = pulados = 0
    item_atual = None

    def mostrar_trechos(it, afirmacao):
        for i, cid in enumerate(it.get("recuperados") or [], 1):
            texto = texto_por_chunk.get(cid, "")
            if not sem_destaque:
                texto = _destacar(texto, afirmacao)
            typer.echo(f"--- trecho [{i}] {cid} ---\n{texto}\n")

    with open(rotulos_path, "a", encoding="utf-8") as saida:
        for k, (it, idx) in enumerate(pendentes, 1):
            af = it["juiz"]["fidelidade"]["afirmacoes"][idx]
            if it["id"] != item_atual:
                item_atual = it["id"]
                typer.echo("=" * 78)
                typer.echo(f"RESPOSTA {it['id']} ({it['subtipo']}): trechos que o modelo recebeu\n")
                mostrar_trechos(it, af["afirmacao"])
            typer.echo("-" * 78)
            typer.echo(f"[{k}/{len(pendentes)}] AFIRMAÇÃO: {typer.style(af['afirmacao'], bold=True)}")
            while True:
                r = input(menu).strip().lower()
                if r == "t":
                    mostrar_trechos(it, af["afirmacao"])
                    typer.echo(f"AFIRMAÇÃO: {typer.style(af['afirmacao'], bold=True)}")
                    continue
                if r in ("1", "2", "p", "q"):
                    break
                typer.echo("  Digite 1, 2, t, p ou q.")
            if r == "q":
                break
            if r == "p":
                pulados += 1
                continue
            reg = {"id": it["id"], "idx": idx, "afirmacao": af["afirmacao"], "dimensao": "afirmacao",
                   "humano": "apoiada" if r == "1" else "nao_apoiada", "juiz": af["veredito"]}
            saida.write(json.dumps(reg, ensure_ascii=False) + "\n")
            saida.flush()
            feitos[(it["id"], idx)] = reg
            respondidos += 1
            typer.echo(f"  salvo ({len(feitos)} rotuladas no total)\n")

    pares = list(feitos.values())
    conc = concordancia(pares)
    typer.echo(f"\nNesta sessão: {respondidos} respondidas, {pulados} puladas. Total rotulado: {len(feitos)}.")
    if pares:
        m = conc.get("afirmacao", {})
        typer.echo(f"Concordância juiz x humano: n={m.get('n')}  acordo={m.get('acordo')}  kappa={m.get('kappa')}")
        typer.echo("               humano: apoiada  nao_apoiada")
        for j in ("apoiada", "nao_apoiada"):
            a = sum(1 for p in pares if p["juiz"] == j and p["humano"] == "apoiada")
            b = sum(1 for p in pares if p["juiz"] == j and p["humano"] == "nao_apoiada")
            typer.echo(f"  juiz {j:<12}    {a:>5}  {b:>11}")
    destino = relatorio_juiz.with_name(relatorio_juiz.stem + "_afirmacoes_concordancia.json")
    destino.write_text(json.dumps(conc, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo(f"Rótulos: {rotulos_path}\nConcordância: {destino}")


@app.command("judge-claims-compare")
def judge_claims_compare(
    relatorio_juiz: Path = typer.Argument(..., help="Relatório do judge-v1 já rotulado com judge-claims-review",
                                          exists=True, readable=True),
    corpus: Path = typer.Option(Path("corpus/chunks.jsonl"), "--corpus", exists=True, readable=True),
    judge_provider: str = typer.Option("ollama", "--judge-provider"),
    judge_model: str = typer.Option(..., "--judge-model", help="Ex.: gemma2:9b ou gpt-4o-mini"),
    num_ctx: int = typer.Option(8192, "--num-ctx", help="Ollama: janela de contexto"),
    max_tokens: int = typer.Option(500, "--max-tokens",
                                   help="Limite por veredito; use ~4000 para modelos de raciocínio (gpt-oss)"),
    pausa: float = typer.Option(0.0, "--pausa", min=0.0,
                                help="Segundos de espera entre afirmações (APIs com limite de tokens/min, ex.: Groq gratuita: ~15)"),
    config: Optional[Path] = typer.Option(None, "--config", "-c"),
):
    """Julga de novo, com outro modelo, as MESMAS afirmações que você rotulou e compara com seus rótulos.

    Só a etapa de verificação: as afirmações são as já extraídas, para comparar juízes nos
    mesmos itens, sem misturar a qualidade do extrator.
    """
    import asyncio
    import json
    from datetime import datetime
    from anchor_rag.evaluation.judge import concordancia, verificar_afirmacao
    from anchor_rag.synthesis import create_llm_provider

    rotulos_path = relatorio_juiz.with_name(relatorio_juiz.stem + "_afirmacoes_humano.jsonl")
    if not rotulos_path.exists():
        typer.echo(f"ERRO: não achei os rótulos em {rotulos_path} (rode judge-claims-review antes).", err=True)
        raise typer.Exit(code=1)
    rotulos = [json.loads(l) for l in rotulos_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    rel = json.loads(relatorio_juiz.read_text(encoding="utf-8"))
    if _familia(rel.get("llm") or "") == _familia(judge_model):
        typer.echo(f"ERRO: {judge_model} é da mesma família do modelo avaliado ({rel.get('llm')}).", err=True)
        raise typer.Exit(code=1)
    item_por_id = {i["id"]: i for i in rel["itens"]}
    texto_por_chunk = {}
    with open(corpus, encoding="utf-8") as f:
        for linha in f:
            if linha.strip():
                x = json.loads(linha)
                texto_por_chunk[x["chunk_id"]] = x["texto"]

    cfg = AppConfig.from_yaml(config).resolve_api_keys() if config else AppConfig()
    cfg.llm.provider = judge_provider
    cfg.llm.model = judge_model
    cfg.llm.temperature = 0.0
    cfg.llm.timeout = max(cfg.llm.timeout, 180)
    if judge_provider == "ollama":
        cfg.llm.num_ctx = num_ctx

    async def run():
        llm = create_llm_provider(cfg.llm)
        try:
            if not await llm.health_check():
                raise RuntimeError(_SERVIDOR_FORA(judge_provider))
            saida = []
            for k, r in enumerate(rotulos, 1):
                if k > 1 and pausa:
                    await asyncio.sleep(pausa)
                item = item_por_id[r["id"]]
                textos = [texto_por_chunk.get(c, "") for c in item.get("recuperados") or [] if c]
                v = await verificar_afirmacao(llm, r["afirmacao"], textos, max_tokens=max_tokens)
                saida.append({**r, "juiz_novo": v["veredito"], "detalhe": v})
                typer.echo(f"  [{k}/{len(rotulos)}] {r['id']}  {v['veredito']}")
            return saida
        finally:
            fechar = getattr(getattr(llm, "_client", None), "aclose", None)
            if fechar:
                await fechar()

    modelo = f"{judge_provider}:{judge_model}"
    typer.echo(f"Juiz {modelo} sobre {len(rotulos)} afirmações rotuladas")
    try:
        saida = asyncio.run(run())
    except RuntimeError as e:
        typer.echo(f"ERRO: {e}", err=True)
        raise typer.Exit(code=1)

    antigo = concordancia([{"dimensao": "afirmacao", "juiz": s["juiz"], "humano": s["humano"]} for s in saida])
    novo = concordancia([{"dimensao": "afirmacao", "juiz": s["juiz_novo"], "humano": s["humano"]} for s in saida])
    typer.echo("")
    for nome, c, campo in ((rel["juiz"]["modelo"], antigo, "juiz"), (modelo, novo, "juiz_novo")):
        m = c.get("afirmacao", {})
        ic = m.get("kappa_ic95")
        ic_txt = f" (IC 95% {ic[0]} a {ic[1]})" if ic else ""
        typer.echo(f"{nome:<28} n={m.get('n')}  acordo={m.get('acordo')}  kappa={m.get('kappa')}{ic_txt}")
        for j in ("apoiada", "nao_apoiada"):
            a = sum(1 for s in saida if s[campo] == j and s["humano"] == "apoiada")
            b = sum(1 for s in saida if s[campo] == j and s["humano"] == "nao_apoiada")
            typer.echo(f"    juiz {j:<12} humano apoiada={a:<3} humano nao_apoiada={b}")
    invalidos = sum(1 for s in saida if s["juiz_novo"] == "invalido")
    if invalidos:
        typer.echo(f"  ({invalidos} vereditos inválidos do juiz novo ficaram fora da concordância)")
    nome_arq = judge_model.replace(":", "-").replace("/", "-")
    destino = relatorio_juiz.with_name(relatorio_juiz.stem + f"_afirmacoes_{nome_arq}.json")
    destino.write_text(json.dumps({
        "modelo": modelo, "num_ctx": cfg.llm.num_ctx, "max_tokens": max_tokens, "git_commit": _git_commit(),
        "data": datetime.now().isoformat(timespec="seconds"),
        "concordancia": {"anterior": antigo, "novo": novo}, "afirmacoes": saida,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo(f"\nRelatório: {destino}")


@app.command()
def query(
    question: str = typer.Argument(..., help="Pergunta para o sistema RAG"),
    top_k: int = typer.Option(5, "--top-k", "-k", help="Número de chunks a recuperar"),
    threshold: float = typer.Option(0.7, "--threshold", "-t", help="Threshold de similaridade (0-1)"),
    llm_provider: Optional[str] = typer.Option(None, "--llm-provider", help="Provedor LLM: openai, ollama, anthropic"),
    llm_model: Optional[str] = typer.Option(None, "--llm-model", help="Modelo LLM específico"),
    temperature: Optional[float] = typer.Option(None, "--temperature", help="Temperatura do LLM"),
    no_synthesis: bool = typer.Option(False, "--no-synthesis", help="Retornar apenas chunks sem síntese"),
    format: str = typer.Option("text", "--format", help="Formato de saída: text ou json"),
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Arquivo de configuração"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Output detalhado"),
):
    """Faz uma query no pipeline RAG."""
    query_command(
        question=question,
        top_k=top_k,
        threshold=threshold,
        llm_provider=llm_provider,
        llm_model=llm_model,
        temperature=temperature,
        no_synthesis=no_synthesis,
        output_format=format,
        config_path=config,
        verbose=verbose,
    )


@app.command()
def eval(
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Arquivo de configuração"),
    format: str = typer.Option("text", "--format", help="Formato de saída: text ou json"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Output detalhado"),
    dataset: Optional[Path] = typer.Option(
        None, "--dataset", "-d", help="Caminho para dataset YAML de avaliação", exists=True, readable=True
    ),
    k: int = typer.Option(5, "--k", help="Valor de k para recall@k"),
):
    """Avalia o pipeline (estatísticas, health checks, métricas com dataset)."""
    eval_command(
        config_path=config,
        output_format=format,
        verbose=verbose,
        dataset=dataset,
        k=k,
    )


if __name__ == "__main__":
    app()