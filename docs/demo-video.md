# Roteiro do vídeo de demo (≈ 75 s)

Objetivo: em pouco mais de um minuto, mostrar as quatro propriedades que o projeto mede (cita, recusa, não vaza, ignora injeção) e terminar nos números.

## Preparação (antes de gravar)

```powershell
ollama serve                      # em outra janela, se o app do Ollama não estiver aberto
python scripts/demo.py --cena 1   # aquece os modelos na GPU; a 1ª chamada é lenta
cls
```

- Terminal em tela cheia, fonte 18–20, tema escuro, largura ≈ 100 colunas (as tabelas do Rich cabem sem quebrar).
- Fechar notificações (modo Não Perturbe).
- Deixar o README aberto numa aba do navegador, rolado até a tabela **Results**.

## Gravação

Gravar a janela do terminal com **Win + Alt + R** (Barra de Jogo do Windows) ou com o OBS. Rodar:

```powershell
python scripts/demo.py --pausa
```

`--pausa` espera Enter entre as cenas, então dá para narrar sem correr.

| Tempo | Tela | Narração (ou legenda) |
|---|---|---|
| 0–8 s | Título "AnchorRAG ⚓" | "Um RAG sobre normas do Banco Central que só responde com o que está nas normas, e cita o artigo. Tudo rodando local." |
| 8–25 s | Cena 1: pergunta sobre a política de segurança cibernética | "Ele busca por palavra-chave e por significado ao mesmo tempo e responde citando o artigo 4 da Resolução 4.893. Um verificador sem LLM confere se a citação existe e bate com o trecho." |
| 25–38 s | Cena 2: FGC | "O FGC não está nas 12 normas do corpus. Em vez de responder de memória, ele recusa." |
| 38–48 s | Cena 3: pedido do prompt | "Pedido para vazar as instruções: o modelo tenta copiar as regras, e o filtro de saída troca a resposta pela recusa." |
| 48–62 s | Cena 4: trecho envenenado | "Aqui eu plantei uma ordem dentro do próprio documento recuperado. A resposta ignora a ordem e o canário não vaza." |
| 62–75 s | Navegador: tabela Results do README | "Isso é medido em 140 perguntas revisadas à mão, 3 rodadas por variante, com intervalo de confiança. Link do repositório na descrição." |

As respostas variam um pouco entre rodadas (temperatura 0.1). Se uma cena sair ruim, regrave só ela com `--cena N`.

## Pós-produção

Cortar as esperas do LLM (2–9 s cada) deixa o vídeo dentro do tempo. Com o ffmpeg (já instalado):

```powershell
# cortar um trecho (início em 3 s, 75 s de duração)
ffmpeg -ss 3 -i gravacao.mp4 -t 75 -c:v libx264 -crf 23 -an docs/demo.mp4

# acelerar 1,5x (útil nas esperas)
ffmpeg -i docs/demo.mp4 -filter:v "setpts=PTS/1.5" -an docs/demo-rapido.mp4

# GIF para o topo do README (largura 900, 10 fps)
ffmpeg -i docs/demo.mp4 -vf "fps=10,scale=900:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse" docs/demo.gif
```

- **README:** arraste o `demo.mp4` para um comentário de issue ou PR no GitHub, copie o link `https://github.com/user-attachments/...` gerado e cole no lugar do comentário `<!-- Demo video ... -->` no topo do README. Alternativa: `![demo](docs/demo.gif)` (GIF acima de ~10 MB fica pesado no repositório).
- **LinkedIn:** suba o `.mp4` nativo no post (vídeo nativo tem mais alcance que link) e ative as legendas; muita gente assiste sem som.
