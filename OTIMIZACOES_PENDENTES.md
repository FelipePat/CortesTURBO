# Otimizações pendentes (CortesTURBO)

## 1) Ocupar menos espaço em HD (saídas mais leves)
**Problema:** renders em `accurate` (libx264 CRF 18, preset medium) geram arquivos grandes (ex.: corte longo ~10 min ficou com ~200 MB+ em andamento).

**Ações planejadas:**
- [ ] Revisar presets de qualidade/tamanho por tipo de saída:
  - Long 16:9: avaliar `crf`/`preset`/`bitrate` mais leve (ex.: CRF 20-23, preset `slow/medium` configurável) e perfil de áudio menor quando aceitável.
  - Shorts 9:16: preset leve para publicação (tamanho menor sem perda visual perceptível).
- [ ] Expor preset de “Qualidade/Leveza” no CLI/UI (`leve | padrão | alta`).
- [ ] Evitar duplicação desnecessária de fonte: opção para não manter/reutilizar source baixada quando não for preciso (ou limpeza pós-job).
- [ ] Limpeza automática de temporários (`*.tmp.mp4`, arquivos intermediários de legenda/BGM) após sucesso.
- [ ] Opção de remover/compactar `source/` após concluir o job (configurável).
- [ ] Mostrar tamanho estimado/final dos arquivos no manifest/UI.

**Meta:** reduzir bastante o peso por corte mantendo qualidade boa para upload.

## 2) Nome do arquivo já com o título do vídeo (ajudar no upload)
**Problema:** saída principal usa nome genérico (`clip.mp4`), o que não ajuda na organização/publicação.

**Ações planejadas:**
- [ ] Gerar arquivo final com nome amigável baseado no título do clipe (slug seguro), ex.: `S001_hook-do-tema.mp4`.
- [ ] Manter compatibilidade interna (manifest aponta para o caminho real).
- [ ] Gravar metadados do MP4 (`title`, `comment/description` quando útil) com o título do corte.
- [ ] Aplicar o mesmo padrão para long/short e para pacote de publicação.
- [ ] Garantir nomes únicos e válidos no Windows (sem caracteres inválidos, limite de tamanho).

**Meta:** ao finalizar o render, o arquivo já estar pronto para upload/organização com o título correto.

## Observado no uso (14/12/2026)
- Progresso da UI parece “travado” durante um clipe longo porque a barra só atualiza quando o clipe termina (não há progresso intra-FFmpeg). Registrar como melhoria de UX.
- `/health` retorna 404 no server atual (pings geram ruído no log); avaliar endpoint simples de health.
