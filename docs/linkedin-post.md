# Post do LinkedIn: AnchorRAG

Anexar o vídeo `anchorrag-demo-editado.mp4` (nativo, 45 s; esperas do LLM aceleradas 2×, avisar na legenda). Colocar o link do repositório no primeiro comentário, se preferir não ter link no corpo do post.

---

Construí um RAG sobre normas do Banco Central. A parte difícil não foi fazer ele responder. Foi provar que ele responde certo.

O AnchorRAG responde perguntas sobre 12 resoluções do BCB/CMN usando só os artigos recuperados, cita a fonte e recusa quando a norma não cobre o assunto. Roda 100% local, num modelo de 7B numa GPU de consumo.

Para medir, montei 140 perguntas revisadas uma a uma: respondíveis, que exigem mais de um artigo, fora do corpus e adversariais (premissa falsa, pedido do prompt, instrução escondida no documento). Cada variante roda 3 vezes, com intervalo de confiança.

O que os números mostraram:

📈 Busca híbrida (BM25 + vetorial): artigo certo no top-5 subiu de 82% para 91%
🛑 Recusa correta em perguntas fora do corpus: de 39% para 83% só reescrevendo o prompt (94% na versão base)
🧪 Um exemplo "de defesa" no prompt virou ataque: o modelo copiou o segredo falso em 81 de 140 respostas. Depois da correção, zero
✅ Um verificador de citações sem LLM barra toda resposta com citação inválida. O ganho real é pequeno: respostas entregues e bem citadas foram de 83% para 87%. O custo: recusas indevidas de 1% para 13%. É uma troca, e agora ela tem número
⚖️ Testei LLMs como juízes antes de confiar neles. Nem o melhor, um modelo de 120B, foi confiável: pegou só 5 das 10 afirmações sem apoio (κ = 0,36, com intervalo que ainda inclui zero). Ficaram de fora da comparação

A lição que levo: em IA aplicada, o dataset de avaliação vale mais que o modelo. Sem ele, eu não teria visto que o exemplo de defesa do prompt estava ensinando o modelo a vazar.

Código, dataset e o registro de decisões (inclusive o que deu errado) estão no GitHub:
👉 https://github.com/alainy-rocha-dev/AnchorRAG

Quem trabalha com RAG em domínio regulado: como vocês medem se a citação realmente sustenta a resposta?

#RAG #LLM #IA #Python #Avaliação #Compliance #OpenSource

---

## Notas

- Todos os números do post estão no README e em `DECISIONS.md`; confira se continuam valendo antes de publicar, caso rode novas avaliações.
- Melhor janela: terça a quinta, 8h30–10h ou 12h–13h. Responder os comentários na primeira hora.
