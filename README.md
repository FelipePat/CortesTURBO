# CortesTURBO (v0.5b)

Ferramenta local (Windows + Python + FFmpeg) para transformar um v?deo longo do YouTube em:
- **Cortes longos (16:9)** com qualidade alta e propor??o original preservada
- **Shorts (9:16, 1080x1920)** com crop central/autom?tico (smart crop)
- **Legendas karaok?** (opcional, Whisper local)
- **Thumbnail + prompt** por corte (pronto para usar no Gemini)

> Tudo roda no seu PC. Sem API paga no pipeline.

![Tela do CortesTURBO v0.5b](docs/tela-topo-v0.5b.jpg)

![Tela completa do CortesTURBO v0.5b](docs/tela-completa-v0.5b.jpg)

---

## O que h? de novo na v0.5b

- Corre??o do **smart crop** nos Shorts (express?o do FFmpeg escapada e simplificada) ? resolve falha de renderiza??o dos shorts.
- Modo `fast` n?o usa `copy` em shorts (preserva 9:16).
- `bgm=off/none/false/0` agora desativa BGM corretamente (CLI/UI).
- Vers?o marcada como **v0.5b** (refer?ncia para rollback).

---

## 1) Pr?-requisitos (Windows)

Instale e deixe no PATH:
- **Python 3.11+**
- **FFmpeg** (inclui `ffmpeg` e `ffprobe`)
- **yt-dlp** (pode ser instalado via `pip` no venv)

Verifica??o r?pida (PowerShell):
```powershell
python --version
ffmpeg -version
ffprobe -version
yt-dlp --version
```

---

## 2) Instala??o

```powershell
git clone https://github.com/FelipePat/CortesTURBO.git
cd CortesTURBO

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

python -m cortes check
```

O comando `check` mostra se `ffmpeg`, `ffprobe` e `yt-dlp` foram encontrados.

---

## 3) Como usar (passo a passo) ? UI local

### Passo A ? Abrir o programa

```powershell
cd C:\Users\SEU_USUARIO\cortesgamerturbo
.\.venv\Scripts\Activate.ps1
python server.py
```

Abra no navegador: **http://127.0.0.1:8000**

> Deixe o terminal do `python server.py` aberto enquanto estiver processando. Fechar o terminal interrompe o job.

### Passo B ? Gerar os cortes no Gemini

1. Na se??o **01 NOVO CORTE**, clique em **Copiar prompt**.
2. Cole o prompt no **Ask Gemini** do v?deo no YouTube.
3. Copie a resposta do Gemini.
4. Cole a resposta no campo **Prompt / Resposta do Gemini**.

### Passo C ? Configurar e validar

1. Cole a **URL do YouTube** (ou informe um arquivo local).
2. Ajuste as op??es (se??o **02 OP??ES**).
3. Clique em **Validar cortes** para conferir a fila.
4. Clique em **Processar cortes** para iniciar.

### Passo D ? Acompanhar e baixar

- Acompanhe na se??o **03 FILA / PROGRESSO**.
- Os resultados aparecem na se??o **04 RESULTADO** (assistir, baixar MP4, copiar prompt da thumbnail, abrir pasta, apagar).
- Arquivos finais para publicar ficam em: `output\<video>\_publicar\short\` e `output\<video>\_publicar\long\`.

---

## 4) Manual da interface (cada bot?o/?cone)

### Topo
- **DEPEND?NCIAS (ffmpeg / ffprobe / yt-dlp)**: mostra se cada ferramenta est? instalada (`OK` ou `FALTA`).
- **Verificar conex?o**: testa novamente as depend?ncias no seu PC.

### 01 ? NOVO CORTE
- **URL do YouTube**: link do v?deo (watch/shorts/youtu.be). Pode ficar vazio se usar arquivo local.
- **Arquivo local (opcional)**: caminho completo de um v?deo no seu PC (ex.: `C:\Videos\video.mp4`). Use quando n?o quiser baixar do YouTube.
- **Copiar prompt**: copia o prompt pronto para colar no Ask Gemini do YouTube.
- **Restaurar prompt**: volta o prompt padr?o no campo de texto.
- **Prompt / Resposta do Gemini** *(obrigat?rio)*: cole aqui a resposta do Gemini com os cortes.

### 02 ? OP??ES
- **Gerar**:
  - `Todos`: gera longs + shorts.
  - `S? longs`: gera apenas cortes 16:9.
  - `S? shorts`: gera apenas cortes 9:16.
- **Modo de corte**:
  - `accurate`: mais preciso (re-encode). Recomendado.
  - `fast`: mais r?pido (copy quando poss?vel). *Para shorts, o corte visual 9:16 sempre ? renderizado.*
- **Margem antes (s)**: segundos extras antes do in?cio do corte (padr?o 1.5).
- **Margem depois (s)**: segundos extras depois do fim do corte (padr?o 2.5).
- **Crop do Short**: enquadramento do 9:16.
  - `center`: centralizado.
  - `left` / `right`: desloca o corte.
  - `custom`: usa a posi??o X.
  - `smart`: enquadramento inteligente (tenta acompanhar o rosto/falante).
- **Posi??o X (custom)**: posi??o horizontal do crop (0 = esquerda, 1000 = direita; usado no modo `custom`).
- **M?sica de fundo (BGM)**:
  - `Desligado`: sem m?sica.
  - `random`: escolhe uma m?sica da pasta `assets/musicas/`.
  - `Nome do arquivo`: usa o arquivo informado.
- **Arquivo em assets/musicas/**: nome do arquivo de m?sica (quando BGM = Nome do arquivo).
- **Smart crop**: liga o enquadramento inteligente nos shorts (acompanha rosto/falante quando detectado).
- **Legendas karaok?**: gera legenda autom?tica local (Whisper/faster-whisper) e queima no short.
- **Modelo de legenda**: `auto`, `small` ou `medium` (maior = mais pesado/lento, pode ficar melhor).

### Bot?es de a??o (barra inferior da se??o 02)
- **Cancelar job**: cancela o processamento em andamento.
- **Validar cortes**: faz o parse (n?o renderiza) e mostra a fila para confer?ncia.
- **Processar cortes**: inicia o processamento (download/fonte + render + thumbnails).

### 03 ? FILA / PROGRESSO
- **Tabela da fila**: t?tulo, in?cio/fim, dura??o, tipo e status de cada corte.
- **Barra de progresso**: progresso geral do job.
- **Retomar job**: continua um job anterior (usa o manifest do job atual).
- **Regerar thumbnails**: refaz thumbnails/prompts dos clipes j? renderizados.

### 04 ? RESULTADO
Para cada corte pronto:
- **Player de v?deo**: pr?via do clipe.
- **Baixar MP4**: baixa o arquivo do corte.
- **Ver thumbnail**: abre a thumbnail gerada.
- **Copiar prompt**: copia o prompt da thumbnail.
- **Copiar caminho**: copia o caminho do arquivo no disco.
- **Abrir pasta**: abre a pasta no Explorer.
- **Apagar**: remove os arquivos do corte do disco (com confirma??o).

### 05 ? LOTE
- ?rea reservada para processamento em lote (`queue.json`) ? **em breve** na UI.

---

## 5) Como usar (CLI / PowerShell)

### Checar depend?ncias
```powershell
python -m cortes check
```

### Validar o parse (dry-run, sem render)
```powershell
python -m cortes parse --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

### Processar (renderizar)
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

### S? shorts (com smart crop)
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt" --only-shorts --short-crop smart
```

### S? shorts com legenda karaok?
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt" --only-shorts --smart-crop --subs --subs-model auto
```

### Usar v?deo local (sem baixar)
```powershell
python -m cortes run --source-file "C:\Videos\meu-video.mp4" --gemini ".\jobs\meu_video.txt" --only-shorts --dry-run
```

### Retomar um job interrompido
```powershell
python -m cortes resume --manifest "output\<pasta_do_job>\manifest.json"
```

### Regerar thumbnails
```powershell
python -m cortes thumbs --manifest "output\<pasta_do_job>\manifest.json"
```

---

## 6) Formato do texto do Gemini

O parser aceita formatos flex?veis (timestamps `MM:SS` ou `HH:MM:SS`, `-` ou `at?`, campos como `T?tulo/Gancho/Hook/Contexto`).

Exemplo:
```txt
## Cortes longos (16:9)
1. T?tulo: O bug que derrubou o servidor
   Tempo: 00:03:12 - 00:05:45
   Gancho: Um deploy parecia normal, at? tudo apagar.
   Contexto: Explica a causa raiz e o impacto.

## Shorts (9:16)
- T?tulo: O momento exato da falha
  Tempo: 03:58 - 04:25
  Hook: O segundo em que tudo quebrou.
```

---

## 7) Estrutura de sa?da

```text
output/
  <video_id>_<slug>/
    source/                  # v?deo baixado (quando aplic?vel)
    input/
      gemini_raw.txt
      parsed_clips.json
    long/
    shorts/
    _publicar/
      long/
      short/
    logs/
    exports/
      summary.csv
    manifest.json
```

Cada corte tamb?m gera `metadata.json`, `thumb_base.png` e `thumb_prompt.txt`.

---

## 8) Dicas e solu??o de problemas

- **O job ?s? fez 2 cortes? / parou no meio**: normalmente o terminal/servidor foi fechado ou o job foi cancelado. Use `resume` com o `manifest.json` do job.
- **Short falhou com smart crop**: na v0.5b isso foi corrigido. Atualize o c?digo e rode `resume --retry-failed`.
- **Sem BGM**: use `--no-bgm` (CLI) ou deixe BGM em `Desligado`.
- **Legenda n?o gerada**: verifique se `faster-whisper` est? instalado no venv e se o modelo consegue ser baixado na primeira execu??o.
- **Depend?ncia faltando**: rode `python -m cortes check` e instale o item marcado como `FALTA`.

---

## 9) Vers?o / rollback

- Vers?o atual: **v0.5b**
- Para marcar rollback no Git (tag):
  ```powershell
  git tag -a v0.5b -m "CortesTURBO v0.5b"
  git push origin v0.5b
  ```

---

## Limita??es (MVP)

- Heur?sticas simples (sem detec??o autom?tica de highlights).
- Sem upload autom?tico para YouTube/TikTok.
- Sem diariza??o real de locutor (smart crop usa detec??o visual de rosto/falante).
