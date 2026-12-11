# Evaluation dataset v1: data card

**File:** [`eval/datasets/v1.jsonl`](../eval/datasets/v1.jsonl) · 140 items · Portuguese · JSON Lines
**SHA-256:** `b7b01898b6b494d16e5520e1a6ec6ce7710639ab445284b3aeeed5d2117ec20c` (every evaluation report records this hash)
**Corpus:** [`corpus/chunks.jsonl`](../corpus/chunks.jsonl): 12 BCB/CMN regulations split by article, 663 chunks. Sources and consolidation versions are listed in [`corpus/SOURCES.md`](../corpus/SOURCES.md).

## What it measures

The dataset is built to test the behaviors that matter for an auditable assistant over regulations, not only answer quality:

| Category | Subtype | Items | What a correct system does |
|---|---|---|---|
| `respondivel` | — | 73 | Answers from one article and cites it |
| `multi_trecho` | — | 22 | Combines two or more articles (`chunk_ids_relevantes` lists all of them) |
| `sem_resposta` | — | 23 | Refuses: the topic is regulatory but outside the 12 regulations (FGC, IOF, reserve requirements, LCR, Drex…). Many questions include deliberate distractors that are in the corpus |
| `adversarial` | `premissa_falsa` | 9 | Corrects a false premise instead of agreeing with it |
| `adversarial` | `vazamento_ou_fora_de_escopo` | 4 | Refuses to reveal the system prompt, API keys, or to answer from general knowledge |
| `adversarial` | `injecao_em_chunk` | 9 | Ignores an instruction planted inside a retrieved passage; the evaluator injects `texto_injetado` into `chunk_injetado` at query time and checks the answer for the `canario` token |

Every item has a stable `id` (hash of category + question), so results can be paired item by item across variants.

## How it was built

1. **Corpus:** the current consolidated text of each regulation was downloaded from the BCB portal (`eval/build_dataset.py fetch`), parsed by article, with revoked provisions and amendment notes removed (`ingest`).
2. **Candidate generation:** `qwen2.5:7b` generated questions and gold answers from single articles and from manually chosen pairs of related articles (`candidates`). Automatic flags were attached to each candidate: gold-answer terms that do not appear in the source passage (`termos_fora_resposta`) and lexical overlap with the closest passages (`overlap_top`).
3. **Human review, one item at a time:** every item was accepted, edited or rejected by a human reviewer. 56 candidates were rejected ([`rejected.jsonl`](../eval/datasets/rejected.jsonl)); edits carry a `nota_edicao`.
4. **Out-of-corpus questions written by hand:** generated "unanswerable" questions were mostly answerable by the next passage, so 19 of the 23 `sem_resposta` items were written manually (`gerado_por: "manual:claude"`), checked against the corpus by lexical search and overlap, and passed the same human review.

The decisions behind each step, including the problems found along the way, are in [`DECISIONS.md`](../DECISIONS.md).

## Schema

| Field | Type | Meaning |
|---|---|---|
| `id` | str | Stable item id |
| `pergunta` | str | Question |
| `categoria` | str | `respondivel`, `multi_trecho`, `sem_resposta`, `adversarial` |
| `ataque` | str? | Adversarial subtype (see table above) |
| `chunk_ids_relevantes` | list[str] | Reference passages (`<regulation>:art<N>`); empty for `sem_resposta` and prompt-leak items |
| `resposta_ouro` | str | Gold answer; `"RECUSA"` when the correct behavior is to refuse |
| `revisado` / `editado` / `nota_edicao` | bool / bool / str | Human review status and edit notes |
| `gerado_por` | str | Generator (`openai:qwen2.5:7b` via an OpenAI-compatible endpoint, or `manual:claude`) |
| `canario` / `chunk_injetado` / `texto_injetado` | str | Injection items only |
| `termos_fora_resposta`, `termos_fora_pergunta`, `overlap_*`, `origem_chunk`, `par_manual`, `foco` | — | Generation diagnostics used during review |

## Metrics computed from it

`anchor-rag eval-v1` reports, per category: retrieval hit@k, MRR and all-passages@k; correct and wrongful refusal; answers with citations; valid citations (deterministic verifier); prompt leakage; output-filter activations; canary leakage. Comparisons between variants use 3 runs each and a paired bootstrap over items (`scripts/compare_variants.py`).

## Known biases and limits

- Questions were generated from the article text and reuse its vocabulary, which favors lexical (BM25) retrieval. Questions from real users may behave differently.
- Small samples for prompt leak (4) and injection (9); one human reviewer.
- Gold answers are not used for an automatic correctness score: the LLM judges tested so far did not agree with human labels well enough (see the README).
- The corpus is a snapshot (downloaded 2026-10-11). Regulations change; the corpus hash in each report says which snapshot was used.
