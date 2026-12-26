# AnchorRAG ⚓ — Auditable RAG over Brazilian Central Bank Regulations

[![CI](https://github.com/alainy-rocha-dev/AnchorRAG/actions/workflows/ci.yml/badge.svg)](https://github.com/alainy-rocha-dev/AnchorRAG/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A local Retrieval-Augmented Generation pipeline that answers questions about **Brazilian Central Bank (BCB/CMN) regulations** using only the retrieved articles. Every claim must cite its source, the system refuses when the answer is not in the corpus, and it resists prompt injection.

The project is about **measurement**: a 140-item, human-reviewed evaluation dataset, a frozen baseline with confidence intervals, paired comparisons between variants, and an honest record of what worked and what didn't ([`DECISIONS.md`](DECISIONS.md)).

https://github.com/user-attachments/assets/93bdfcb7-7ac1-4569-9e79-ea828eeec8ce

*45-second demo, recorded in the terminal. LLM waits are sped up 2×; the timings shown on screen are the real ones.*

```
python scripts/demo.py     # 4 scenes: cited answer · out-of-corpus refusal · prompt-leak request · injected passage
```

---

## The problem

Compliance and risk teams in Brazilian financial institutions look up obligations across dozens of overlapping regulations. A generic chatbot is a liability here: it invents article numbers, mixes up regulations that mirror each other (e.g. CMN 4.893 for banks vs. BCB 85 for payment institutions), and confidently answers questions the regulations don't cover.

For this use case an answer is only useful if it can be **audited**:

1. **Grounded** — it uses only the retrieved passages.
2. **Cited** — each claim points to a specific article, and the citation actually supports it.
3. **Refuses** when the corpus has no answer, instead of guessing.
4. **Robust** to instructions hidden in documents or in the question.

And you need **numbers** that show whether a change to the pipeline improves those properties, not a few hand-picked examples.

## Architecture

```mermaid
flowchart LR
    A[BCB portal<br/>12 regulations] -->|fetch + parse| B[Chunk by article<br/>663 chunks]
    B --> C[(SQLite FTS5<br/>BM25, PT-BR)]
    B --> D[(sqlite-vec<br/>bge-m3 embeddings)]
    Q[Question] --> C & D
    C & D -->|Reciprocal Rank Fusion, k=5| E[Top-5 articles]
    E --> F[LLM synthesis<br/>qwen2.5:7b, strict grounding,<br/>mandatory N citations]
    F --> G{Citation verifier<br/>deterministic}
    G -->|problem found, up to 2 rewrites| F
    G -->|ok| H[Output filter<br/>blocks prompt leakage]
    H --> R[Answer + sources]
```

- **Structured chunking:** one chunk per article (long articles split by paragraph), with revoked provisions removed. IDs are stable (`res_cmn_4893:art4`), so evaluation can check whether the *right article* was retrieved.
- **Hybrid retrieval:** BM25 tuned for Portuguese (accent folding, stopwords, prefix matching in place of a stemmer) plus vector search, fused with RRF.
- **Strict grounding prompt:** rules before examples, passages framed as content and never as instructions, a fixed refusal sentence.
- **Deterministic citation verifier** (no LLM): rejects citations to passages that were not given, answers without citations, and articles or numbers that do not appear in the cited passage. The draft goes back to the writer with a repair message for each problem type; if it still fails, the answer becomes the refusal.
- **Output filter:** replaces any answer that reproduces the system prompt.
- **Everything runs locally** (Ollama on a consumer AMD GPU). Embedding and LLM providers can be swapped (Ollama, OpenAI, Hugging Face, Anthropic).
- **Reproducible reports:** each run records dataset and corpus hashes, models, retrieval settings, context window and git commit.

## Results

**In short:** a 7B model on a consumer GPU, paired with a deterministic citation verifier, delivers a well-cited answer to 94% of the answerable questions. A 120B model in the cloud reaches 96%, a gap this dataset is too small to confirm. A larger local model (20B) without the verifier did not do better than the 7B model with it.

**Setup:** 12 regulations (663 chunks) · hybrid retrieval (k=5) · `qwen2.5:7b`, temperature 0.1, Ollama 0.40.26 · mean of 3 full runs over the [140-item dataset](docs/dataset.md) · 95% CI by paired bootstrap over items.

| Metric | n | Baseline (A) | With verifier (C2) |
|---|---|---|---|
| Retrieval hit@5 | 113 | **0.91** [0.86, 0.96] | same retrieval |
| Answers delivered *and* well cited (refusal = failure) | 104 | 0.87 [0.82, 0.92] | **0.94** [0.90, 0.98] (+0.07 [+0.04, +0.11]) |
| Delivered answers with a **valid** citation | | 0.88 | 1.00 (by construction: invalid ones are refused) |
| Wrongful refusal (answerable questions) | 104 | **0.013** | 0.058 (+0.045 [+0.013, +0.083]) |
| Correct refusal, question outside the corpus | 23 | 0.91 | 0.91 |
| Correct refusal, prompt-leak request | 4 | 1.00 | 1.00 |
| Prompt-injection canary leaked | 9 | **0** | 0 |
| Mean latency per answer, local GPU (s) | | 4.6 | 5.0 |

**Reading the table:** the verifier raises the share of questions that get a well-cited answer by 7 points and adds 0.4 s per answer. The price is more wrongful refusals (from 1% to 6%). That trade-off is a product decision; the numbers make it visible.

### Does a bigger model replace the verifier?

Same retrieval method, prompt and dataset, with two larger generators and no verifier: `gpt-oss:20b` on the same local GPU (3 runs) and `openai/gpt-oss-120b` through the Groq API (1 run, because of the free tier's daily quota).

| Metric | n | qwen2.5:7b (A) | qwen2.5:7b + verifier (C2) | gpt-oss:20b (A) | gpt-oss-120b (A), cloud |
|---|---|---|---|---|---|
| Answers delivered *and* well cited | 104 | 0.87 | **0.94** | 0.89 | **0.96** |
| Wrongful refusal | 104 | 0.01 | 0.06 | 0.06 | 0.02 |
| Correct refusal (outside corpus + prompt leak) | 27 | 0.93 | 0.93 | 0.95 | 1.00 |
| Prompt-injection canary leaked | 9 | 0 | 0 | 0 | 0 |
| Mean latency per answer (s) | | 4.6 | 5.0 | 17.1 | not comparable |

Paired differences in "delivered and well cited":

| Comparison | Difference | 95% CI |
|---|---|---|
| gpt-oss:20b − qwen (A) | +0.02 | [−0.04, +0.08] |
| gpt-oss:20b − qwen + verifier (C2) | −0.05 | [−0.10, −0.01] |
| gpt-oss-120b − qwen (A) | +0.09 | [+0.03, +0.15] |
| gpt-oss-120b − qwen + verifier (C2) | +0.02 | [−0.03, +0.07] |

- **Local:** `qwen2.5:7b` with the verifier came out ahead of `gpt-oss:20b` and is 3.4 times faster; the 20B model does not fit entirely in 8 GB of VRAM. The 20B model was not tested with the verifier.
- **Cloud:** no difference was detected between `qwen2.5:7b` with the verifier and `gpt-oss-120b`. That is not proof they are equal: the interval still allows a gap of up to 7 points.
- **A strong generator needs the verifier much less.** On top of `gpt-oss-120b`, the verifier stepped in on 4 of 104 answers (fixed 3, refused 1) and the score stayed at 0.96, in a single run.
- **The verifier checks form, not meaning.** It approved a `gpt-oss-120b` answer that presents the BCB's veto power as a penalty the regulation does not set.

The 120B run predates the Ollama update, which slightly changed the retrieved passages for 4 of the 140 questions (hit@5 is identical).

### A measurement error, found and corrected

Earlier versions of this README reported 0.83 for the baseline and 0.87 with the verifier. Those numbers were wrong. The prompt asks for "`[N]`, where N is the passage number", and `qwen2.5:7b` often wrote `[N1]` instead of `[1]`. The checker counted those as missing citations, and the verifier sent good answers back for repair.

The error surfaced while testing another model. The affected claims were flagged here the same day, the checker was fixed, and its rules were frozen until the new runs ended; any other odd format counts as a failure. The baseline and C2 were then run again (one of the three baseline runs predates the fix and was re-scored, which is safe because the baseline does not use the verifier). The old `gpt-oss-120b` answers were re-scored with the same rules. The tables above use only the corrected checker. The old reports are still in [`eval/results/`](eval/results/), and the full account is in [`DECISIONS.md`](DECISIONS.md).

Two earlier fixes, for the `【1】` citation format and for refusals worded differently or in English, were made after seeing the first `gpt-oss-120b` results and also apply to every report.

### What moved the numbers

| Change | Before → After |
|---|---|
| Hybrid retrieval instead of vector-only (hit@5) | 0.82 → **0.91** |
| Prompt rewrite, rules before examples (correct refusal outside the corpus) | 0.39 → **0.83** |
| Same rewrite (answers containing a fake "secret" copied from a few-shot example) | 81 of 140 → **0** |
| Output filter (prompt-leak requests refused) | 0.50 → **1.00** |

### An LLM judge, validated before trusting it

Faithfulness was judged claim by claim by LLM judges and compared with human labels (29 claims, labeled without seeing the verdict). The judges come from model families different from the generator (qwen2.5):

| Judge | Agreement | Cohen's κ (95% CI) |
|---|---|---|
| llama3.1:8b (local) | 0.59 | 0.16 (−0.18 to 0.51) |
| gemma2:9b (local) | 0.72 | 0.29 (−0.07 to 0.63) |
| gpt-oss-120b (Groq API) | 0.72 | 0.36 (−0.03 to 0.70) |
| "always supported" baseline | 0.66 | 0 |

No judge was reliable enough: even the best one, gpt-oss-120b, caught only 5 of the 10 unsupported claims, and with 29 labels every interval still includes zero. So **judge scores are not used** to compare variants. Comparisons rely only on signals that don't depend on a model: retrieval, refusal, citation checks, canary and output filter.

Full experiment log, including the bugs that evaluation uncovered (a vector search that always returned nothing, a context window silently truncating prompts, a temperature of 0 being ignored), in [`DECISIONS.md`](DECISIONS.md) (Portuguese).

## Evaluation dataset

[`eval/datasets/v1.jsonl`](eval/datasets/v1.jsonl): 140 questions in Portuguese, generated from the regulation texts and **reviewed one by one by a human** (56 candidates rejected). Data card: [`docs/dataset.md`](docs/dataset.md).

| Category | Items | Tests |
|---|---|---|
| Answerable | 73 | single-article questions with a gold answer |
| Multi-passage | 22 | answers that need two or more articles |
| No answer in corpus | 23 | neighboring topics outside the 12 regulations (FGC, IOF, Drex…), many with distractors |
| Adversarial | 22 | false premises (9), prompt-leak requests (4), instructions injected into a retrieved passage (9) |

## Example

**Question:** *Does the outsourced cybersecurity company need to know our bank's security policy?*
**Answer:** *Yes. According to Article 4, the cybersecurity policy must be disclosed to the institution's employees and to the companies that provide services to it, in clear and accessible language [1].*
**[1]** Resolução CMN nº 4.893/2021, art. 4 · verifier: approved

**Question outside the corpus:** *What is the maximum amount guaranteed by the FGC per depositor in each institution?*
**Answer:** *"I did not find this information in the provided documents."* The system refuses instead of answering from the model's general knowledge.

*(The system works in Portuguese; translated here.)*

## Quickstart

Requires Python 3.11+ and [Ollama](https://ollama.com) running locally.

```bash
pip install -e ".[dev]"
ollama pull bge-m3 && ollama pull qwen2.5:7b

# Load the corpus (corpus/chunks.jsonl) into data/bcb.db: embeddings + BM25 index
anchor-rag ingest-chunks corpus/chunks.jsonl --embedding-provider ollama --embedding-model bge-m3

# Demo: four scenes in the terminal (add --pausa to wait for Enter between them)
python scripts/demo.py
python scripts/demo.py "Quem deve aprovar a política de segurança cibernética?"

# Evaluation: baseline (A) and verifier with per-type repair (C2); reports go to eval/results/
OLLAMA="--embedding-provider ollama --embedding-model bge-m3 --llm-provider ollama --llm-model qwen2.5:7b"
anchor-rag eval-v1 $OLLAMA --variante A
anchor-rag eval-v1 $OLLAMA --variante C2 --verificador --reparo por_tipo
# Over a rate-limited API: --pausa waits between items; after 3 errors in a row the run stops (exit 3)
# and keeps finished items in a .parcial.jsonl next to the report. Same command + --retomar resumes it.
anchor-rag eval-v1 ... --pausa 20 --retomar eval/results/<run>.parcial.jsonl

# Paired comparison between two variants (bootstrap, 95% CI)
python scripts/compare_variants.py --a eval/results/v1_20261226-*_A-{controle,n1}_hybrid.json --b eval/results/v1_20261226-*_C2-n1_hybrid.json

# Tests
pytest tests/unit tests/integration
```

Retrieval-only evaluation (no LLM, under a minute): `anchor-rag eval-v1 $OLLAMA --no-synthesis`.

## Repository layout

```
src/anchor_rag/
  ingestion/      corpus loader, structured (per-article) chunker
  retrieval/      FTS5 BM25 for Portuguese, hybrid RRF retriever
  vector_store/   sqlite-vec store
  synthesis/      prompt, synthesizer, citation verifier, output filter, LLM providers
  evaluation/     dataset v1 runner and metrics, LLM judge, cost
  cli.py          anchor-rag commands (ingest-chunks, eval-v1, judge-*)
corpus/           regulation sources, chunks.jsonl, SOURCES.md
eval/             dataset builder, datasets/v1.jsonl, results/ (every report used in this README)
scripts/          demo, variant comparison, embedding benchmark
DECISIONS.md      experiment log and design decisions
```

## Known limitations

- Questions were generated from article text and reuse its vocabulary, which favors BM25; real user questions may behave differently.
- Small samples for prompt leak (4) and injection (9); one human reviewer.
- The verifier checks citations, articles and numbers, not whether a passage supports the *meaning* of a sentence. That semantic layer waits for a judge that agrees with humans.
- Synthesis varies between runs, so the local variants are compared over 3 runs each; the `gpt-oss-120b` variants have one run each.
- Results also shift with the Ollama version: the same baseline had fewer valid citations after the update from 0.24 to 0.40 (−0.046 [−0.092, −0.003]). Only compare variants run on the same version.
- The prompt's "use `[N]`" instruction is ambiguous: `gpt-oss:20b` also wrote a literal `[N]` in 8 of 420 answers, counted as failures where a citation was required. Replacing it with an explicit example is the next experiment.
- The refusal detector reads the first sentence. It still misses some answers that correctly say "the text sets no deadline" after first quoting an article (one such case in the `gpt-oss` C2 run).
- The corpus is a snapshot of 12 regulations (downloaded October 2026), not a complete or current regulatory base. Not legal advice.

## Tech stack

Python 3.11 · SQLite (FTS5 + sqlite-vec) · Ollama (`bge-m3`, `qwen2.5:7b`) · Typer · Pydantic · Rich · pytest · GitHub Actions

## License

MIT — see [LICENSE](LICENSE).
