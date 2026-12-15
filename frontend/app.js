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
    if (!$('gemini').value.trim()) { notice('Cole a resposta do Gemini antes de continuar.', 'error'); return null; }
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
    // The contract supplies a list of file URLs; no guessed output paths are requested.
    const urls = files.map((file) => outputURL(typeof file === 'string' ? file : file && file.url)).filter(Boolean);
    const signature = JSON.stringify(urls);
    if (signature === fileSignature) return;
    fileSignature = signature;
    const videos = urls.filter((url) => new URL(url).pathname.toLowerCase().endsWith('.mp4'));
    $('results').replaceChildren(); $('results-empty').hidden = videos.length > 0;
    $('file-count').textContent = videos.length + ' ARQUIVOS';
    videos.forEach((url) => {
      const directory = new URL('.', url).href;
      const thumb = urls.find((item) => new URL('.', item).href === directory && filename(item) === 'thumb_base.png');
      const prompt = urls.find((item) => new URL('.', item).href === directory && filename(item) === 'thumb_prompt.txt');
      const card = document.createElement('article'); card.className = 'result';
      const video = document.createElement('video'); video.controls = true; video.preload = 'none'; video.playsInline = true; video.src = url; video.setAttribute('aria-label', filename(url));
      const title = document.createElement('h3'); title.textContent = filename(url);
      const actions = document.createElement('div'); actions.className = 'result-actions';
      const download = document.createElement('a'); download.className = 'button'; download.textContent = 'Baixar MP4'; download.href = url; download.download = filename(url); download.target = '_blank'; download.rel = 'noopener';
      // Keep streaming downloads on the local server, rather than buffering large MP4s in RAM.
      actions.append(download);
      if (thumb) {
        const link = document.createElement('a'); link.className = 'button'; link.textContent = 'Ver thumbnail'; link.href = thumb; link.target = '_blank'; link.rel = 'noopener'; actions.append(link);
      } else actions.append(button('Thumbnail — em breve', null, true));
      actions.append(button(prompt ? 'Copiar prompt' : 'Prompt — em breve', async () => {
        try {
          let response;
          try { response = await fetch(prompt); } catch (_) { throw new Error(CONNECTION_ERROR); }
          if (!response.ok) throw new Error('Não foi possível ler o prompt da thumbnail.');
          const text = await response.text();
          try { await navigator.clipboard.writeText(text); notice('Prompt da thumbnail copiado.', 'success'); }
          catch (_) { $('prompt-text').value = text; $('prompt-dialog').showModal(); $('prompt-text').select(); }
        } catch (error) { notice(error.message, 'error'); }
      }, !prompt));
      card.append(video, title, actions); $('results').append(card);
    });
  }
  async function loadFiles() {
    const files = await api('/api/jobs/' + encodeURIComponent(jobId) + '/files');
    if (!Array.isArray(files)) throw new Error('A lista de arquivos retornada pelo servidor é inválida.');
    renderFiles(files);
  }
  function stopPolling() { clearTimeout(timer); timer = null; }
  function schedule() { stopPolling(); timer = setTimeout(poll, 3000); }
  async function poll() {
    if (!jobId || polling) return;
    polling = true;
    try {
      const data = await api('/api/jobs/' + encodeURIComponent(jobId));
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
  window.addEventListener('pagehide', stopPolling);
  check();
}());
