(function () {
  'use strict';
  const BASE = window.location.origin; // mesma origem (servido por server.py)
  const CONNECTION_ERROR = 'Backend local não está rodando. Rode `python server.py` na pasta do projeto.';
  const $ = (id) => document.getElementById(id);
  let jobId = null;
  let manifest = null;
  let timer = null;
  let busy = false;
  let polling = false;
  let activeJob = false;
  let fileSignature = '';
  const statuses = { pending: 'pending', running: 'running', done: 'done', failed: 'failed' };

  function notice(text, kind = '') {
    $('notice').textContent = text;
    $('notice').className = 'notice ' + kind;
    $('notice').hidden = !text;
  }
  async function api(path, body) {
    let response;
    try {
      response = await fetch(BASE + path, {
        method: body === undefined ? 'GET' : 'POST',
        ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
        signal: AbortSignal.timeout(['/api/run', '/api/resume', '/api/thumbs'].includes(path) ? 300000 : 15000)
      });
    } catch (_) { throw new Error(CONNECTION_ERROR); }
    if (!response.ok) {
      let detail = '';
      try { const data = await response.json(); detail = typeof data.detail === 'string' ? data.detail : typeof data.error === 'string' ? data.error : ''; } catch (_) { /* HTTP status remains available. */ }
      throw new Error(detail || 'O servidor retornou um erro (HTTP ' + response.status + ').');
    }
    try { return await response.json(); } catch (_) { throw new Error('O servidor retornou uma resposta inválida.'); }
  }
  function lock(value) {
    busy = value;
    $('parse').disabled = value || activeJob;
    $('run').disabled = value || activeJob;
    $('resume').disabled = value || activeJob || !manifest;
    $('thumbs').disabled = value || activeJob || !manifest;
    const cancel = document.getElementById('cancel-job');
    if (cancel) cancel.hidden = !activeJob;
    $('form-state').textContent = value ? '[ AGUARDE O SERVIDOR ]' : activeJob ? '[ PROCESSANDO NO SEU PC ]' : '[ PRONTO PARA COMEÇAR ]';
  }
    function payload() {
    if (!$('cut-form').reportValidity()) return null;
    const urlRaw = $('url').value.trim();
    const sourceFile = (($('source-file') && $('source-file').value) || '').trim();
    if (!urlRaw && !sourceFile) { notice('Informe uma URL do YouTube ou um arquivo local.', 'error'); return null; }
    if (urlRaw) {
      try {
        const url = new URL(urlRaw);
        const hosts = ['youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'www.youtu.be', 'music.youtube.com'];
        if (!hosts.includes(url.hostname) || !['http:', 'https:'].includes(url.protocol)) {
          notice('Informe uma URL válida do YouTube.', 'error'); return null;
        }
      } catch (_) { notice('Informe uma URL válida do YouTube.', 'error'); return null; }
    }
    const geminiVal = $('gemini').value.trim();
    if (!geminiVal) { notice('Cole a resposta do Gemini antes de continuar.', 'error'); return null; }
    if (geminiVal.includes('Responda exatamente neste formato') && !/\bIntervalo:\s*\d{1,2}:\d{2}/.test(geminiVal)) {
      notice('Parece que voc? ainda est? com o prompt (n?o a resposta do Gemini). Copie o prompt, cole no Ask Gemini do YouTube e depois cole a resposta aqui.', 'error');
      return null;
    }
    return {
      url: urlRaw, source_file: sourceFile, gemini_text: $('gemini').value.trim(),
      only: document.querySelector('input[name="only"]:checked').value,
      margin_before: Number($('margin-before').value), margin_after: Number($('margin-after').value),
      mode: $('mode').value, short_crop: $('crop').value, crop_x: Number($('crop-x').value),
      smart_crop: $('smart-crop').checked, bgm: $('bgm').value === 'file' ? $('bgm-file').value.trim() : $('bgm').value,
      subs: $('subs').checked, subs_model: $('subs-model').value
    };
  }
  function time(seconds) {
    const n = Math.max(0, Math.floor(Number(seconds) || 0));
    return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60].map((v) => String(v).padStart(2, '0')).join(':');
  }
  function renderClips(clips) {
    $('clips').replaceChildren();
    $('clip-count').textContent = clips.length + ' CORTES';
    $('queue-empty').hidden = clips.length > 0;
    clips.forEach((clip) => {
      const tr = document.createElement('tr');
      const values = [clip.title || 'Sem título', time(clip.start_sec) + ' → ' + time(clip.end_sec), (Number(clip.duration_sec) || 0).toFixed(1) + 's', clip.category || '—'];
      values.forEach((value) => { const td = document.createElement('td'); td.textContent = value; tr.append(td); });
      const td = document.createElement('td'); const badge = document.createElement('span');
      const status = statuses[clip.status] || 'pending'; badge.className = 'status ' + status; badge.textContent = status;
      td.append(badge); tr.append(td); $('clips').append(tr);
    });
  }
  function outputURL(value) {
    if (typeof value !== 'string') return null;
    try {
      const url = new URL(value, BASE);
      return url.origin === BASE && url.pathname.startsWith('/output/') ? url.href : null;
    } catch (_) { return null; }
  }
  function filename(url) { try { return decodeURIComponent(new URL(url).pathname.split('/').pop()); } catch (_) { return 'arquivo.mp4'; } }
  function button(text, action, disabled = false) {
    const node = document.createElement('button'); node.type = 'button'; node.className = 'small-button'; node.textContent = text; node.disabled = disabled;
    if (action) node.addEventListener('click', action); return node;
  }
  function renderFiles(files) {
    // Supports both legacy URL strings and rich objects from /api/jobs/{id}/files
    const items = (files || []).map((file) => {
      if (typeof file === 'string') {
        const url = outputURL(file);
        return url ? { url, title: filename(url), category: '', clip_id: '', thumb_url: '', prompt_url: '', output_path: '', publish_path: '', publish_dir: '' } : null;
      }
      const url = outputURL(file.url || file.video_url || file.publish_url);
      if (!url) return null;
      return {
        url,
        title: file.title || filename(url),
        category: file.category || '',
        clip_id: file.clip_id || '',
        thumb_url: outputURL(file.thumb_url || ''),
        prompt_url: outputURL(file.prompt_url || ''),
        output_path: file.output_path || '',
        publish_path: file.publish_path || '',
        publish_dir: file.publish_dir || '',
      };
    }).filter(Boolean);

    const signature = JSON.stringify(items.map(i => i.url));
    if (signature === fileSignature) return;
    fileSignature = signature;
    $('results').replaceChildren();
    $('results-empty').hidden = items.length > 0;
    $('file-count').textContent = items.length + ' ARQUIVOS';

    items.forEach((item) => {
      const card = document.createElement('article'); card.className = 'result';
      const video = document.createElement('video'); video.controls = true; video.preload = 'none'; video.playsInline = true; video.src = item.url; video.setAttribute('aria-label', item.title || filename(item.url));
      const title = document.createElement('h3');
      const badge = item.category ? `[${item.category.toUpperCase()}] ` : '';
      title.textContent = (item.clip_id ? `${item.clip_id} ` : '') + badge + (item.title || filename(item.url));
      const meta = document.createElement('p');
      meta.className = 'hint';
      meta.style.margin = '6px 0 0 0';
      const pub = item.publish_path || item.output_path || '';
      meta.textContent = pub ? pub : filename(item.url);

      const actions = document.createElement('div'); actions.className = 'result-actions';
      const download = document.createElement('a'); download.className = 'button'; download.textContent = 'Baixar MP4'; download.href = item.url; download.download = filename(item.url); download.target = '_blank'; download.rel = 'noopener';
      actions.append(download);

      if (item.thumb_url) {
        const link = document.createElement('a'); link.className = 'button'; link.textContent = 'Ver thumbnail'; link.href = item.thumb_url; link.target = '_blank'; link.rel = 'noopener'; actions.append(link);
      }

      actions.append(button(item.prompt_url ? 'Copiar prompt' : 'Prompt ?', async () => {
        try {
          let response;
          try { response = await fetch(item.prompt_url); } catch (_) { throw new Error(CONNECTION_ERROR); }
          if (!response.ok) throw new Error('N?o foi poss?vel ler o prompt da thumbnail.');
          const text = await response.text();
          try { await navigator.clipboard.writeText(text); notice('Prompt da thumbnail copiado.', 'success'); }
          catch (_) { $('prompt-text').value = text; $('prompt-dialog').showModal(); $('prompt-text').select(); }
        } catch (error) { notice(error.message, 'error'); }
      }, !item.prompt_url));

      const copyPathValue = item.publish_path || item.output_path;
      actions.append(button('Copiar caminho', async () => {
        try {
          await navigator.clipboard.writeText(copyPathValue);
          notice('Caminho copiado.', 'success');
        } catch (_) {
          notice('N?o foi poss?vel copiar o caminho.', 'error');
        }
      }, !copyPathValue));

      const openTarget = item.publish_dir || (item.publish_path ? item.publish_path : item.output_path);
      actions.append(button('Abrir pasta', async () => {
        try {
          await api('/api/open-path', { path: openTarget });
        } catch (error) {
          notice(error.message, 'error');
        }
      }, !openTarget));

      actions.append(button('Apagar', async () => {
        if (!manifest || !item.clip_id) { notice('Manifest/clip n?o identificado para apagar.', 'error'); return; }
        const ok = window.confirm(`Apagar este corte do disco?\n\n${item.title || item.clip_id}\n\nEssa a??o remove o MP4/thumb/prompt do HD.`);
        if (!ok) return;
        try {
          await api('/api/delete-clip', { manifest, clip_id: item.clip_id });
          notice('Corte apagado do disco.', 'success');
          fileSignature = '';
          await loadFiles();
        } catch (error) {
          notice(error.message, 'error');
        }
      }, !(manifest && item.clip_id)));

      card.append(video, title, meta, actions);
      $('results').append(card);
    });
  }
    async function loadFiles() {
    const data = await api('/api/jobs/' + encodeURIComponent(jobId) + '/files');
    const files = Array.isArray(data) ? data : (data && Array.isArray(data.files) ? data.files : null);
    if (!Array.isArray(files)) throw new Error('A lista de arquivos retornada pelo servidor ? inv?lida.');
    renderFiles(files);
  }
  function stopPolling() { clearTimeout(timer); timer = null; }
  function schedule() { stopPolling(); timer = setTimeout(poll, 3000); }
  async function poll() {
    if (!jobId || polling) return;
    polling = true;
    try {
      const data = await api('/api/jobs/' + encodeURIComponent(jobId));
      if (data && data.manifest) manifest = data.manifest;
      if (Array.isArray(data.clips)) renderClips(data.clips);
      const total = Number(data.total) || 0;
      const processed = Number(data.processed) || 0;
      const failed = Number(data.failed) || 0;
      const running = Number(data.running) || 0;
      $('progress-area').hidden = false;
      $('progress').max = total || 1;
      $('progress').value = processed + failed + (running ? 0.5 : 0);
      const parts = [processed + ' prontos / ' + total];
      if (running) parts.push(running + ' em processamento');
      parts.push(failed + ' falhas');
      $('progress-text').textContent = parts.join(' — ');
      $('job-status').textContent = 'Job: ' + (data.status || 'pending');
      const finished = ['done', 'completed', 'failed'].includes(data.status) || (total > 0 && processed + failed >= total);
      activeJob = !finished; lock(busy);
      await loadFiles();
      if (finished) { stopPolling(); notice(failed ? 'Processamento encerrado com ' + failed + ' falha(s). Consulte a fila.' : 'Processamento concluído. Seus arquivos estão na seção Resultado.', failed ? 'error' : 'success'); }
      else schedule();
    } catch (error) { notice(error.message, 'error'); schedule(); }
    finally { polling = false; }
  }
  async function execute(kind) {
    if (busy || activeJob) return;
    const body = payload(); if (!body) return;
    lock(true); notice(kind === 'parse' ? 'Validando os cortes no servidor local...' : 'Processando no seu PC. Isso pode levar alguns minutos.');
    try {
      const data = await api('/api/' + kind, body);
      if (kind === 'parse') {
        if (!Array.isArray(data.clips)) throw new Error('O servidor não retornou uma lista de cortes válida.');
        renderClips(data.clips);
        const errors = Array.isArray(data.errors) ? data.errors : [];
        notice(errors.length ? errors.map((error) => typeof error === 'string' ? error : JSON.stringify(error)).join('\n') : data.clips.length + ' corte(s) validado(s). Confira a fila e clique em Processar cortes.', errors.length ? 'error' : 'success');
      } else {
        if (data.job_id === undefined || data.job_id === null) throw new Error('O servidor não retornou o identificador do job.');
        stopPolling(); jobId = String(data.job_id); manifest = data.manifest || null; activeJob = true;
        fileSignature = ''; $('results').replaceChildren(); $('results-empty').hidden = false; $('file-count').textContent = '0 ARQUIVOS';
        notice('Job iniciado. Acompanhando o processamento local...', 'success'); schedule();
      }
    } catch (error) { notice(error.message, 'error'); }
    finally { lock(false); }
  }
  async function check() {
    $('check').disabled = true;
    try {
      const data = await api('/api/check');
      ['ffmpeg', 'ffprobe', 'ytdlp'].forEach((id) => { $(id).textContent = data[id] ? 'OK' : 'FALTA'; $(id).className = 'dep ' + (data[id] ? 'ok' : 'missing'); });
      notice('Servidor local conectado. ' + (data.ffmpeg && data.ffprobe && data.ytdlp ? 'Todas as dependências estão disponíveis.' : 'Instale as dependências marcadas como FALTA.'), data.ffmpeg && data.ffprobe && data.ytdlp ? 'success' : 'error');
    } catch (error) {
      ['ffmpeg', 'ffprobe', 'ytdlp'].forEach((id) => { $(id).textContent = '—'; $(id).className = 'dep unknown'; }); notice(error.message, 'error');
    } finally { $('check').disabled = false; }
  }
  $('cut-form').addEventListener('submit', (event) => { event.preventDefault(); execute('parse'); });
  $('run').addEventListener('click', () => execute('run'));
  const cancelBtn = document.getElementById('cancel-job');
  if (cancelBtn) cancelBtn.addEventListener('click', async () => {
    if (!confirm('Cancelar o job em execução?')) return;
    try {
      const data = await api('/api/cancel', {});
      stopPolling();
      activeJob = false;
      lock(false);
      notice((data && data.message) || 'Job cancelado.', 'success');
    } catch (error) {
      notice(error.message, 'error');
    }
  });
  $('check').addEventListener('click', check);
  $('crop').addEventListener('change', () => { $('crop-x').disabled = $('crop').value !== 'custom'; });
  $('bgm').addEventListener('change', () => { $('bgm-file').disabled = $('bgm').value !== 'file'; $('bgm-file').required = $('bgm').value === 'file'; });
  $('subs').addEventListener('change', () => { $('subs-model').disabled = !$('subs').checked; });
  ['resume', 'thumbs'].forEach((kind) => $(kind).addEventListener('click', async () => {
    if (!manifest || busy || activeJob) return;
    lock(true);
    try {
      await api('/api/' + kind, { manifest });
      notice(kind === 'resume' ? 'Retomada solicitada. Consultando o job existente.' : 'Thumbnails solicitadas. Atualizando os arquivos.', 'success');
      if (kind === 'resume') { activeJob = true; schedule(); } else await loadFiles();
    } catch (error) { notice(error.message, 'error'); }
    finally { lock(false); }
  }));
  const dialog = document.createElement('dialog'); dialog.id = 'prompt-dialog';
  const label = document.createElement('label'); label.htmlFor = 'prompt-text'; label.textContent = 'Prompt da thumbnail — selecione e copie';
  const text = document.createElement('textarea'); text.id = 'prompt-text'; text.readOnly = true; text.rows = 10;
  dialog.append(label, text, button('Fechar', () => dialog.close())); document.body.append(dialog);
  function geminiPromptTemplate() {
    const url = ($('url') && $('url').value.trim()) || '{{URL_DO_VIDEO}}';
    return `Analise este v?deo e me d? os melhores cortes para publicar no YouTube.
V?deo: ${url}

Quero:
- 4 a 6 cortes longos
- 8 a 12 shorts
- Para cada tema forte: 1 longo + 2 shorts

Regras:
- Longo: 6 a 10 minutos (s? passe de 10 se o trecho for muito completo)
- Short: 20 a 60 segundos
- Come?ar no gancho (sem introdu??o)
- N?o terminar cortando a fala

Responda exatamente neste formato (repita para cada corte):

L001 - T?tulo do corte
Intervalo: MM:SS - MM:SS
Por que funciona: ...

S001 - T?tulo do corte
Intervalo: MM:SS - MM:SS
Por que funciona: ...`;
  }

  function setGeminiPrompt() {
    $('gemini').value = geminiPromptTemplate();
  }

  async function copyGeminiPrompt() {
    const text = geminiPromptTemplate();
    $('gemini').value = text;
    try {
      await navigator.clipboard.writeText(text);
      notice('Prompt copiado. Cole no Ask Gemini do YouTube e depois volte para colar a resposta aqui.', 'success');
    } catch (_) {
      $('gemini').focus();
      $('gemini').select();
      notice('Prompt pronto (n?o deu para copiar automaticamente). Selecione e copie manualmente.', 'error');
    }
  }

  const copyPromptBtn = $('btn-copy-prompt');
  const restorePromptBtn = $('btn-restore-prompt');
  if (copyPromptBtn) copyPromptBtn.addEventListener('click', copyGeminiPrompt);
  if (restorePromptBtn) restorePromptBtn.addEventListener('click', () => { setGeminiPrompt(); notice('Prompt restaurado.', 'success'); });
  if ($('gemini') && !$('gemini').value.trim()) setGeminiPrompt();

  window.addEventListener('pagehide', stopPolling);
  check();
}());
