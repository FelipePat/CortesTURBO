# CortesTURBO (v0.1)

Automação local em **Python** para transformar um vídeo longo do YouTube em:
- **Cortes longos (16:9)** com qualidade alta e proporção original preservada
- **Shorts (9:16, 1080x1920)** com crop central/ajustável
- **Thumbnail por corte** (frame-base PNG + `thumb_prompt.txt` pronto para colar no Gemini)

A ideia do fluxo:
1. Você informa a **URL do YouTube**.
2. Você cola a resposta do **Ask Gemini** (texto livre) com os melhores momentos.
3. O sistema faz o parsing dos trechos, baixa a fonte (1x), corta/renderiza com FFmpeg e gera arquivos auxiliares (metadados, manifest, resumo, thumbnail e prompt).

> Tudo roda localmente. Não usa API paga no pipeline.

---

## 1) Pré-requisitos (Windows)

Instale/tenha no PATH:
- **Python 3.11+**
- **FFmpeg** (inclui `ffmpeg` e `ffprobe`)
- **yt-dlp** (pode ser instalado via `pip` no venv)

Verificação rápida (PowerShell):
```powershell
python --version
ffmpeg -version
ffprobe -version
yt-dlp --version
```

> Se `yt-dlp` não estiver no PATH, você ainda pode instalar pelo `requirements.txt` dentro do venv.

---

## 2) Instalação (passo a passo)

### 2.1 Clonar o projeto
```powershell
git clone https://github.com/FelipePat/CortesTURBO.git
cd CortesTURBO
```

### 2.2 Criar e ativar o venv
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2.3 Instalar dependências Python
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 2.4 Checar dependências do sistema
```powershell
python -m cortes check
```

O comando mostra se `ffmpeg`, `ffprobe` e `yt-dlp` foram encontrados.

---

## 3) Preparar a entrada (Gemini)

Crie um arquivo `.txt` (ex.: `jobs/meu_video.txt`) e cole a resposta do Ask Gemini com os cortes.

### Formatos aceitos (parser resiliente)
O parser aceita variações comuns, por exemplo:
- `00:03:12 - 00:05:45`
- `12:40 até 15:10`
- `MM:SS` ou `HH:MM:SS`
- Seções como `Cortes longos` / `Shorts`
- Campos como `Título:`, `Gancho:`/`Hook:`, `Contexto:`
- Listas numeradas, bullets e linhas com `|`

### Exemplo
```txt
## Cortes longos (16:9)
1. Título: O bug que derrubou o servidor
   Tempo: 00:03:12 - 00:05:45
   Gancho: Um deploy parecia normal, até tudo apagar.
   Contexto: Explica a causa raiz e o impacto.

## Shorts (9:16)
- Título: O momento exato da falha
  Tempo: 03:58 - 04:25
  Hook: O segundo em que tudo quebrou.
```

---

## 4) Rodar (passo a passo)

### Passo A — Validar o parsing (recomendado)
Não renderiza vídeo; só interpreta o texto e mostra o plano de cortes.
```powershell
python -m cortes parse --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

Isso gera (na pasta `output/.../input/`):
- `gemini_raw.txt`
- `parsed_clips.json`

### Passo B — Processar os cortes
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

O que acontece:
- baixa a fonte do YouTube (uma vez)
- valida os intervalos
- aplica margem de segurança (padrão: 1.5s antes / 2.5s depois)
- renderiza longos (16:9) e shorts (9:16)
- gera metadados + thumbnail + prompt por corte

### Passo C — (Opcional) Reprocessar só thumbnails
Sem re-renderizar os vídeos:
```powershell
python -m cortes thumbs --manifest ".\output\<PASTA_DO_VIDEO>\manifest.json"
```

---

## 5) Opções úteis (CLI)

### Cortes
- `--margin-before 1.5` / `--margin-after 2.5` (margem de segurança)
- `--only-longs` ou `--only-shorts`
- `--mode accurate|fast`
  - `accurate` (padrão): re-encode preciso e áudio sincronizado
  - `fast`: cópia de stream (mais rápido, pode ser menos preciso)
- `--source-file "C:\videos\fonte.mp4"` (usa arquivo local, sem baixar)
- `--dry-run` (não renderiza)
- `--force` (refaz mesmo se já concluído)

### Shorts (9:16)
- `--short-crop center|left|right|custom`
- `--crop-x 0.5` (usado com `custom`; 0.0=esquerda, 1.0=direita)

### Thumbnails
- `--no-thumbs` (desliga thumbnail/prompt)
- `--thumb-candidates 3` (quantidade de frames candidatos)
- `--thumb-offset 1.0` (segundo inicial dentro do clipe)
- `--thumb-step 2.0` (intervalo entre candidatos)

Exemplo (short com crop custom):
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt" --only-shorts --short-crop custom --crop-x 0.35
```

---

## 6) Lote (vários vídeos)

Crie uma fila JSON (ex.: `jobs/queue.json`):
```json
{
  "jobs": [
    {
      "url": "https://www.youtube.com/watch?v=VIDEO_ID",
      "gemini": "jobs/meu_video.txt",
      "only": "all",
      "margin_before": 1.5,
      "margin_after": 2.5,
      "mode": "accurate",
      "short_crop": "center"
    }
  ]
}
```

Rodar:
```powershell
python -m cortes batch --queue ".\jobs\queue.json"
```

---

## 7) Estrutura de saída

Cada vídeo gera uma pasta em `output/`:

```text
output/
  <video_id>_<titulo>/
    source/                 # vídeo fonte baixado + info
    input/                  # gemini_raw.txt + parsed_clips.json
    manifest.json           # checkpoint/retomada
    logs/
    exports/
      summary.csv
    long/
      001_<slug>/
        clip.mp4
        metadata.json
        metadata.txt
        thumb_base.png
        thumb_prompt.txt
    shorts/
      001_<slug>/
        clip.mp4
        metadata.json
        metadata.txt
        thumb_base.png
        thumb_prompt.txt
```

### O que o `thumb_prompt.txt` faz
- Já vem preenchido com tipo/formato, título, gancho e contexto
- Instrui o Gemini a usar a **imagem anexada** (`thumb_base.png`) como referência fiel de rosto/expressão/cenário real
- Pede thumbnail de alto contraste, recorte limpo e espaço para texto curto (2–4 palavras)
- Formato alvo:
  - Longo: **16:9 (1280x720)**
  - Short: **9:16 (1080x1920)**

---

## 8) Retomada / reprocessamento

Se o processo parar no meio, use:
```powershell
python -m cortes resume --manifest ".\output\<PASTA_DO_VIDEO>\manifest.json"
```

Comportamento:
- pula clipes já concluídos (`done`) com arquivo válido
- salva render em arquivo temporário e só promove no final
- pode gerar thumbnail pendente sem re-renderizar o clipe

---

## 9) Problemas comuns

- **`yt-dlp` não encontrado**: instale no venv (`pip install -r requirements.txt`) ou adicione ao PATH.
- **FFmpeg não encontrado**: instale FFmpeg e garanta `ffmpeg`/`ffprobe` no PATH.
- **Download falha**: tente atualizar `yt-dlp`, verifique a URL, ou use `--source-file` com um vídeo local.
- **Corte pegou fala no meio**: aumente `--margin-after` (ex.: 3.0 ou 4.0).
- **Short cortou a pessoa errada/lado errado**: use `--short-crop left/right/custom --crop-x ...`.
- **Texto do Gemini veio fora do padrão**: rode `parse`, revise `parsed_clips.json` e ajuste o texto.

---

## 10) Novidades v0.1 (Shorts)

Recursos opcionais (desligados por padrão, 100% locais/gratuitos):

- **Smart crop (foco em rosto/falante)**: `--smart-crop` (ou `--short-crop smart`)
  - detecta rostos por amostragem (MediaPipe ou OpenCV, se instalados), suaviza trajetória (EMA/deadzone) e aplica crop dinâmico 9:16.
  - fallback automático para crop central se dependência/rosto não estiver disponível.
- **BGM com auto-ducking**: `--bgm random` (ou nome do arquivo em `assets/musicas/`)
  - faz loop/fade e abaixa música quando há voz (sidechaincompress).
  - use `--bgm-dir` e `--bgm-volume-db` para ajustar.
- **Legendas karaokê (palavra por palavra)**: `--subs --subs-model auto|small|medium`
  - usa `faster-whisper` local (se instalado), gera `captions.ass` e queima no Short.
  - fallback seguro: se falhar, mantém vídeo sem legenda.

Exemplo completo (Shorts):
```powershell
python -m cortes run --url "URL" --gemini "jobs\meu_video.txt" --only-shorts --smart-crop --bgm random --subs --subs-model small
```

Dependências opcionais para v0.1:
```powershell
pip install opencv-python mediapipe faster-whisper
```

## 11) Status da versão

**v0.1 (atual):**
- tudo do v0
- smart crop (MVP com fallback)
- BGM local + auto-ducking
- legendas karaokê ASS (faster-whisper local, opcional)

**Próximas melhorias (v0.2+):**
- active speaker mais robusto (lip-sync + diarização de falante)
- split-screen automático para podcast
- ajuste de bordas por silêncio/VAD
- presets de estilo de legenda e templates de config.yaml completo

## 12) Rodar com o front-end local

Servidor local (somente localhost, sem dependências extras):

```powershell
python server.py
```

Depois abra: `http://127.0.0.1:8000`

Endpoints:
- `GET /` — serve `frontend/index.html` (se existir) ou status JSON
- `GET /api/check` — verifica ffmpeg/ffprobe/yt-dlp
- `GET /api/bgm` — lista músicas em `assets/musicas/`
- `POST /api/parse` — dry-run do parsing (não baixa/não renderiza)
- `POST /api/run` — inicia job de render (retorna `job_id`)
- `GET /api/jobs/{job_id}` — status do job
- `GET /api/jobs/{job_id}/files` — arquivos gerados do job
- `GET /output/...` — serve arquivos de saída (mp4/png/json/txt/csv)
- `POST /api/resume` — retoma por `manifest.json`
- `POST /api/thumbs` — gera/regenera thumbnails por `manifest.json`
