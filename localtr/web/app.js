/* Local Translator - browser front end.

   Talks to exactly the same REST API as the Tkinter application, so the two
   interfaces stay in step: settings and the glossary live on the server and are
   shared, while purely visual preferences (tab, language, checkbox states) are
   remembered per browser in localStorage.

   The one real difference is the document tab. The desktop app hands the server
   a filesystem path; a browser cannot, so the file is uploaded and the finished
   document comes back through /api/jobs/<id>/download. */
'use strict';

const $ = (id) => document.getElementById(id);
const PREFS_KEY = 'localtr.prefs.v1';
const POLL_MS = 3500;
const JOB_POLL_MS = 600;

const state = {
  serverReady: false,
  modelReady: false,
  modelInfo: {},
  jobId: null,
  jobDone: false,
  file: null,
  terms: [],
  config: {},
  busyText: false,
};

const prefs = loadPrefs();

/* ------------------------------------------------------------------ utils */
function loadPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY) || '{}');
  } catch {
    return {};
  }
}

function savePrefs() {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    /* private mode: preferences simply are not remembered */
  }
}

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, options);
  const type = response.headers.get('content-type') || '';
  const payload = type.includes('application/json') ? await response.json() : null;
  if (!response.ok) {
    const message = (payload && payload.error) || `${response.status} ${response.statusText}`;
    const error = new Error(message);
    error.code = payload && payload.code;
    error.status = response.status;
    throw error;
  }
  return payload;
}

const postJson = (path, body) =>
  api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

function toast(message, kind = '') {
  const host = $('toasts');
  const node = document.createElement('div');
  node.className = `toast${kind ? ` is-${kind}` : ''}`;
  node.textContent = message;
  host.append(node);
  setTimeout(() => node.remove(), kind === 'error' ? 8000 : 4000);
}

function formatSize(bytes) {
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(value < 10 && index > 0 ? 1 : 0)} ${units[index]}`;
}

function requireModel() {
  if (state.modelReady) return true;
  toast(t('msg.no_model'), 'error');
  return false;
}

/* ------------------------------------------------------------------ tabs */
function selectTab(name) {
  if (name === 'settings') name = 'text';
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.classList.toggle('is-active', tab.dataset.tab === name);
  });
  document.querySelectorAll('.panel').forEach((panel) => {
    panel.classList.toggle('is-active', panel.id === `panel-${name}`);
  });
  prefs.tab = name;
  savePrefs();
  if (name === 'glossary') loadGlossary();
}

/* ------------------------------------------------------------------ health */
async function pollHealth() {
  try {
    const data = await api('/health');
    state.serverReady = true;
    state.modelInfo = data.model || {};
    state.modelReady = Boolean(state.modelInfo.loaded);
    if (Array.isArray(data.supported_formats) && data.supported_formats.length) {
      SUPPORTED = data.supported_formats;
    }
    state.terms = state.terms;

    $('server-dot').className = 'dot is-ok';
    $('server-text').textContent =
      `${t('status.connected')} · ${t('tab.glossary')}: ${data.glossary_terms ?? 0}`;

    const modelStatus = $('model-status');
    if (modelStatus) {
      const branch = data.branch || 'preprod';
      modelStatus.textContent = currentLanguage === 'ru' ? `Ветка: ${branch}` : `Branch: ${branch}`;
    }
  } catch {
    state.serverReady = false;
    state.modelReady = false;
    $('server-dot').className = 'dot is-bad';
    $('server-text').textContent = t('status.disconnected');
    $('model-status').textContent = '';
  }
}

/* ------------------------------------------------------------------ text tab */
function updateCounters() {
  $('source-counter').textContent = $('source-text').value.length;
  $('target-counter').textContent = $('target-text').value.length;
}

async function translateText() {
  const text = $('source-text').value;
  if (!text.trim()) {
    toast(t('msg.no_text'));
    return;
  }
  if (!requireModel()) return;

  state.busyText = true;
  $('text-spinner').hidden = false;
  $('translate-text').disabled = true;
  try {
    const data = await postJson('/translate', {
      text,
      source_lang: $('text-source-lang').value,
      target_lang: $('text-target-lang').value,
      use_glossary: $('text-use-glossary').checked,
      style: $('text-style') ? $('text-style').value : 'legal',
    });
    $('target-text').value = data.text || '';
    updateCounters();
  } catch (error) {
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  } finally {
    state.busyText = false;
    $('text-spinner').hidden = true;
    $('translate-text').disabled = false;
  }
}

function swapLanguages() {
  const source = $('text-source-lang');
  const target = $('text-target-lang');
  [source.value, target.value] = [target.value, source.value];

  const left = $('source-text');
  const right = $('target-text');
  [left.value, right.value] = [right.value, left.value];
  updateCounters();
  rememberLanguages();
}

function rememberLanguages() {
  prefs.sourceLang = $('text-source-lang').value;
  prefs.targetLang = $('text-target-lang').value;
  savePrefs();
  $('doc-source-lang').value = prefs.sourceLang;
  $('doc-target-lang').value = prefs.targetLang;
}

/* --------------------------------------------------- alternatives (DeepL style) */
function selectionIn(textarea) {
  const { selectionStart: start, selectionEnd: end, value } = textarea;
  if (start !== end) {
    return { start, end, text: value.slice(start, end).trim() };
  }
  // no selection: take the word under the caret
  const before = value.slice(0, start).search(/[^\s.,;:!?()"'«»]*$/);
  const afterMatch = value.slice(start).match(/^[^\s.,;:!?()"'«»]*/);
  const wordStart = before < 0 ? start : before;
  const wordEnd = start + (afterMatch ? afterMatch[0].length : 0);
  return { start: wordStart, end: wordEnd, text: value.slice(wordStart, wordEnd).trim() };
}

async function sentenceAround(text, offset) {
  const { sentences } = await postJson('/sentences', { text });
  if (!sentences.length) return { text, start: 0, end: text.length, index: 0 };
  for (let index = 0; index < sentences.length; index += 1) {
    const sentence = sentences[index];
    if (offset >= sentence.start && offset <= sentence.end) {
      return { ...sentence, index };
    }
  }
  const last = sentences[sentences.length - 1];
  return { ...last, index: sentences.length - 1 };
}

async function showVariants(event) {
  const textarea = $('target-text');
  const picked = selectionIn(textarea);
  if (!picked.text) {
    toast(t('msg.no_variants'));
    return;
  }
  if (!requireModel()) return;

  hideVariants();
  $('text-spinner').hidden = false;
  try {
    const targetText = textarea.value;
    const sentence = await sentenceAround(targetText, picked.start);
    const sourceText = $('source-text').value;
    const sourceSentences = (await postJson('/sentences', { text: sourceText })).sentences;
    const sourceSentence =
      (sourceSentences[sentence.index] && sourceSentences[sentence.index].text) ||
      sourceText.slice(0, 600);

    const { variants } = await postJson('/alternatives', {
      source_sentence: sourceSentence,
      translated_sentence: sentence.text,
      selection: picked.text,
      source_lang: $('text-source-lang').value,
      target_lang: $('text-target-lang').value,
      use_glossary: $('text-use-glossary').checked,
    });

    const usable = (variants || []).filter((variant) => variant && variant !== picked.text);
    if (!usable.length) {
      toast(t('msg.variants_none'));
      return;
    }
    renderVariants(usable, picked, sentence, sourceSentence, event);
  } catch (error) {
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  } finally {
    $('text-spinner').hidden = true;
  }
}

function renderVariants(variants, picked, sentence, sourceSentence, event) {
  const menu = $('variants-menu');
  menu.innerHTML = '';

  const head = document.createElement('div');
  head.className = 'variants-head';
  head.textContent = picked.text;
  menu.append(head);

  for (const variant of variants) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = variant;
    button.addEventListener('click', () => {
      hideVariants();
      applyVariant(variant, picked, sentence, sourceSentence);
    });
    menu.append(button);
  }

  menu.hidden = false;
  const x = event && event.clientX ? event.clientX : window.innerWidth / 2;
  const y = event && event.clientY ? event.clientY : window.innerHeight / 3;
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.min(x, window.innerWidth - box.width - 12)}px`;
  menu.style.top = `${Math.min(y, window.innerHeight - box.height - 12)}px`;
}

function hideVariants() {
  $('variants-menu').hidden = true;
}

async function applyVariant(variant, picked, sentence, sourceSentence) {
  const textarea = $('target-text');
  $('text-spinner').hidden = false;
  try {
    const { sentence: rewritten } = await postJson('/refine', {
      source_sentence: sourceSentence,
      translated_sentence: sentence.text,
      selection: picked.text,
      replacement: variant,
      source_lang: $('text-source-lang').value,
      target_lang: $('text-target-lang').value,
    });
    const value = textarea.value;
    textarea.value = value.slice(0, sentence.start) + rewritten + value.slice(sentence.end);
    updateCounters();
  } catch (error) {
    // never waste the click: fall back to a plain substitution
    const value = textarea.value;
    textarea.value = value.slice(0, picked.start) + variant + value.slice(picked.end);
    updateCounters();
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  } finally {
    $('text-spinner').hidden = true;
  }
}

/* ------------------------------------------------------------------ documents */
let SUPPORTED = [
  '.docx', '.docm', '.doc',
  '.pdf',
  '.xlsx', '.xlsm', '.xls',
  '.pptx', '.pptm', '.potx', '.ppt',
  '.html', '.htm', '.xhtml',
  '.odt', '.ott', '.fodt',
  '.txt', '.text', '.md', '.csv',
  '.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp',
];

function setFile(file) {
  if (!file) return;
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
  if (!SUPPORTED.includes(extension)) {
    toast(t('msg.unsupported', { ext: extension || '?' }), 'error');
    return;
  }
  state.file = file;
  $('chosen-name').textContent = file.name;
  $('chosen-size').textContent = formatSize(file.size);
  $('chosen-file').hidden = false;
  setDownloadReady(false);
  state.jobDone = false;

  const outFormatSelect = $('doc-out-format');
  if (outFormatSelect && (!outFormatSelect.value || outFormatSelect.value === 'auto')) {
    outFormatSelect.value = 'same';
  }
}

function clearFile() {
  state.file = null;
  $('chosen-file').hidden = true;
  $('file-input').value = '';
  setDownloadReady(false);
}

function logLine(text, kind = '') {
  const log = $('doc-log');
  const line = document.createElement('span');
  line.className = kind;
  line.textContent = `${text}\n`;
  log.append(line);
  log.scrollTop = log.scrollHeight;
}

function documentOptions() {
  const outFmt = $('doc-out-format') ? $('doc-out-format').value : 'same';
  let resolvedFormat = outFmt || 'same';
  if (resolvedFormat === 'auto') {
    resolvedFormat = 'same';
  }
  return {
    source_lang: $('doc-source-lang').value,
    target_lang: $('doc-target-lang').value,
    out_format: resolvedFormat,
    use_glossary: $('doc-use-glossary').checked,
    style: $('doc-style') ? $('doc-style').value : 'legal',
    translate_headers_footers: $('doc-headers').checked,
    translate_footnotes: $('doc-footnotes').checked,
    translate_tables: $('doc-tables').checked,
    translate_images: $('doc-images').checked,
    complex_pdf: $('doc-complex-pdf') ? $('doc-complex-pdf').checked : false,
  };
}

async function translateDocument() {
  if (!state.file) {
    toast(t('msg.no_file'));
    return;
  }
  if (!requireModel()) return;

  const form = new FormData();
  form.append('file', state.file, state.file.name);
  for (const [key, value] of Object.entries(documentOptions())) {
    form.append(key, String(value));
  }
  form.append('ui_lang', currentLanguage);

  $('translate-doc').disabled = true;
  $('cancel-doc').disabled = false;
  setDownloadReady(false);
  $('doc-progress').style.width = '0%';
  $('doc-stage').textContent = t('status.uploading');
  logLine(`→ ${state.file.name} (${formatSize(state.file.size)})`);

  try {
    const job = await api('/document', { method: 'POST', body: form });
    state.jobId = job.id;
    pollJob();
  } catch (error) {
    finishDocument();
    logLine(`✖ ${error.message}`, 'bad');
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  }
}

// ---------------------------------------------------------------- progress
// A bar that only fills up tells the user nothing about whether to wait or go
function formatStage(stageText) {
  if (!stageText) return '';

  const pageMatch = stageText.match(/(?:страниц[аы]|pages?):?\s*(\d+)\s*(?:из|of|\/)\s*(\d+)/i);
  if (pageMatch) {
    const page = pageMatch[1];
    const total = pageMatch[2];
    return t('stage.pages', { page, total });
  }

  if (/глоссар|glossary/i.test(stageText)) return t('stage.glossary');
  if (/открыти|opening/i.test(stageText)) return t('stage.opening');
  if (/структур|structur|reading/i.test(stageText)) return t('stage.reading');
  if (/извлечени|extract/i.test(stageText)) return t('stage.extracting');
  if (/применени|applying/i.test(stageText)) return t('stage.applying');
  if (/изображен|image/i.test(stageText)) return t('stage.images');
  if (/сохранен|saving/i.test(stageText)) return t('stage.saving');
  if (/конвертац|convert/i.test(stageText)) return t('stage.converting');

  return stageText;
}

// A bar that only fills up tells the user nothing about whether to wait or go
// and get a coffee.  The percentage comes from the job; the estimate is the
// elapsed time extrapolated over the remaining fraction, which is honest for
// this workload because segments take roughly the same time each.
function showProgress(job) {
  state.lastJob = job;
  const fraction = Math.max(0, Math.min(1, job.progress || 0));
  const percent = Math.round(fraction * 100);
  $('doc-progress').style.width = `${percent}%`;
  $('doc-percent').textContent = `${percent}%`;
  $('doc-progress-track').setAttribute('aria-valuenow', String(percent));

  const elapsed = Number(job.elapsed || 0);
  $('doc-stage').textContent = formatStage(job.stage);

  // Below a few per cent the extrapolation is noise, so say nothing.
  if (fraction > 0.05 && fraction < 1 && elapsed > 2) {
    $('doc-eta').textContent = t('msg.eta', {
      time: formatDuration((elapsed / fraction) - elapsed),
    });
  } else {
    $('doc-eta').textContent = elapsed ? formatDuration(elapsed) : '';
  }
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total} ${t('unit.seconds')}`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return rest ? `${minutes} ${t('unit.minutes')} ${rest} ${t('unit.seconds')}`
              : `${minutes} ${t('unit.minutes')}`;
}

// The button glows green and becomes clickable when ready.
function setDownloadReady(ready, name) {
  const button = $('download-doc');
  if (!button) return;
  button.disabled = !ready;
  button.classList.toggle('is-ready', Boolean(ready));
  if (name) state.downloadName = name;
  const docName = name || state.downloadName || '';
  button.title = ready && docName ? docName : '';
  button.style.backgroundColor = '';
  button.style.background = '';
  button.style.borderColor = '';
  button.style.color = '';
  button.style.fontWeight = '';
  button.style.boxShadow = '';
  if (ready) {
    button.textContent = `✔ ${t('btn.download')}`;
  } else {
    button.textContent = t('btn.download');
  }
}

async function pollJob() {
  if (!state.jobId) return;
  try {
    const job = await api(`/jobs/${state.jobId}`);
    showProgress(job);

    if (job.state === 'pending' || job.state === 'running') {
      setTimeout(pollJob, JOB_POLL_MS);
      return;
    }
    finishDocument();

    if (job.state === 'cancelled') {
      logLine(`✖ ${t('msg.cancelled')}`, 'warn');
      $('doc-stage').textContent = t('msg.cancelled');
      return;
    }
    if (job.state !== 'done') {
      logLine(`✖ ${job.message || '?'}`, 'bad');
      toast(`${t('msg.error')}: ${job.message || '?'}`, 'error');
      return;
    }

    const result = job.result || {};
    const name = (result.output || '').split(/[\\/]/).pop();
    const warnings = result.warnings || [];
    logLine(`✔ ${name} (${result.segments} segments, ${result.seconds} s)`, 'ok');
    warnings.slice(0, 10).forEach((warning) => logLine(`   ! ${warning}`, 'warn'));

    state.jobDone = true;
    setDownloadReady(true, name);
    $('doc-progress').style.width = '100%';
    $('doc-percent').textContent = '100%';
    $('doc-eta').textContent = '';
    $('doc-stage').textContent = t('status.ready');
    toast(
      warnings.length
        ? `${t('msg.doc_done', { name })} · ${t('msg.doc_warnings', { count: warnings.length })}`
        : t('msg.doc_done', { name }),
      'ok',
    );
  } catch (error) {
    finishDocument();
    logLine(`✖ ${error.message}`, 'bad');
  }
}

function finishDocument() {
  $('translate-doc').disabled = false;
  $('cancel-doc').disabled = true;
}

async function cancelDocument() {
  if (!state.jobId) return;
  try {
    await api(`/jobs/${state.jobId}/cancel`, { method: 'POST' });
  } catch (error) {
    toast(error.message, 'error');
  }
}

function downloadResult() {
  if (!state.jobId || !state.jobDone) return;
  const link = document.createElement('a');
  link.href = `/api/jobs/${state.jobId}/download`;
  link.download = '';
  document.body.append(link);
  link.click();
  link.remove();
}

/* ------------------------------------------------------------------ glossary */
async function loadGlossary() {
  try {
    state.terms = await api('/glossary');
    renderGlossary();
  } catch (error) {
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  }
}

function renderGlossary() {
  const filter = $('glossary-filter').value.trim().toLowerCase();
  const rows = filter
    ? state.terms.filter((term) =>
        `${term.source} ${term.target} ${term.notes || ''}`.toLowerCase().includes(filter))
    : state.terms;

  const body = $('glossary-body');
  body.innerHTML = '';
  for (const term of rows) {
    const tr = document.createElement('tr');

    const pick = document.createElement('td');
    pick.className = 'pick';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = String(term.id);
    pick.append(box);

    tr.append(pick,
      cell(term.source),
      cell(term.target),
      cell(`${term.src_lang} ↔ ${term.tgt_lang}`, 'langs'),
      cell(term.notes || ''),
      cell((term.created_at || '').replace('T', ' ').slice(0, 16), 'created'));
    body.append(tr);
  }

  $('glossary-empty').hidden = rows.length > 0;
  $('glossary-count').textContent = filter
    ? `${rows.length} / ${state.terms.length}`
    : String(state.terms.length);
  $('select-all-terms').checked = false;
}

function cell(text, className = '') {
  const td = document.createElement('td');
  td.textContent = text;
  if (className) td.className = className;
  return td;
}

async function addTerm() {
  const source = $('term-source').value.trim();
  const target = $('term-target').value.trim();
  if (!source || !target) {
    toast(t('msg.term_required'));
    return;
  }
  try {
    await postJson('/glossary', {
      source,
      target,
      notes: $('term-notes').value.trim(),
      source_lang: $('term-source-lang').value,
      target_lang: $('term-target-lang').value,
    });
    $('term-source').value = '';
    $('term-target').value = '';
    $('term-notes').value = '';
    $('term-source').focus();
    toast(t('msg.term_added'), 'ok');
    loadGlossary();
  } catch (error) {
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  }
}

async function deleteTerms() {
  const ids = [...document.querySelectorAll('#glossary-body input:checked')]
    .map((box) => box.value);
  if (!ids.length) return;
  if (!window.confirm(t('msg.confirm_delete'))) return;
  try {
    await Promise.all(ids.map((id) => api(`/glossary/${id}`, { method: 'DELETE' })));
    loadGlossary();
  } catch (error) {
    toast(`${t('msg.error')}: ${error.message}`, 'error');
  }
}

/* ------------------------------------------------------------------ wiring */
function restorePreferences() {
  applyLanguage(prefs.language || 'ru');
  $('ui-language').value = currentLanguage;

  $('text-source-lang').value = prefs.sourceLang || 'ru';
  $('text-target-lang').value = prefs.targetLang || 'en';
  $('doc-source-lang').value = prefs.sourceLang || 'ru';
  $('doc-target-lang').value = prefs.targetLang || 'en';
  $('term-source-lang').value = prefs.sourceLang || 'ru';
  $('term-target-lang').value = prefs.targetLang || 'en';

  if (prefs.useGlossary !== undefined) {
    $('text-use-glossary').checked = prefs.useGlossary;
    $('doc-use-glossary').checked = prefs.useGlossary;
  }
  for (const [id, key] of [['doc-headers', 'headers'], ['doc-footnotes', 'footnotes'],
                           ['doc-tables', 'tables'], ['doc-images', 'images']]) {
    if (prefs[key] !== undefined) $(id).checked = prefs[key];
  }
  if (prefs.style) {
    if ($('text-style')) $('text-style').value = prefs.style;
    if ($('doc-style')) $('doc-style').value = prefs.style;
  }
  selectTab(prefs.tab || 'text');
}

function wire() {
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => selectTab(tab.dataset.tab));
  });

  $('ui-language').addEventListener('change', (event) => {
    prefs.language = event.target.value;
    savePrefs();
    applyLanguage(prefs.language);
    restoreSelectValues();
    renderGlossary();
    pollHealth();
    if (state.lastJob) {
      showProgress(state.lastJob);
    }
    if (state.jobDone) {
      setDownloadReady(true);
    }
  });

  // ---- text ----
  $('translate-text').addEventListener('click', translateText);
  $('swap-languages').addEventListener('click', swapLanguages);
  $('clear-text').addEventListener('click', () => {
    $('source-text').value = '';
    $('target-text').value = '';
    updateCounters();
  });
  $('copy-translation').addEventListener('click', async () => {
    const text = $('target-text').value;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      toast(t('msg.copied'), 'ok');
    } catch {
      $('target-text').select();
      document.execCommand('copy');
      toast(t('msg.copied'), 'ok');
    }
  });
  $('show-variants').addEventListener('click', (event) => showVariants(event));
  $('target-text').addEventListener('contextmenu', (event) => {
    event.preventDefault();
    showVariants(event);
  });
  document.addEventListener('click', (event) => {
    if (!$('variants-menu').contains(event.target)) hideVariants();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') hideVariants();
    if (event.ctrlKey && event.key === 'Enter') {
      event.preventDefault();
      if (!state.busyText) translateText();
    }
  });
  ['source-text', 'target-text'].forEach((id) => {
    $(id).addEventListener('input', updateCounters);
  });
  ['text-source-lang', 'text-target-lang'].forEach((id) => {
    $(id).addEventListener('change', rememberLanguages);
  });
  $('text-use-glossary').addEventListener('change', (event) => {
    prefs.useGlossary = event.target.checked;
    $('doc-use-glossary').checked = event.target.checked;
    savePrefs();
  });

  ['text-style', 'doc-style'].forEach((id) => {
    const el = $(id);
    if (el) {
      el.addEventListener('change', (e) => {
        prefs.style = e.target.value;
        savePrefs();
        if ($('text-style')) $('text-style').value = prefs.style;
        if ($('doc-style')) $('doc-style').value = prefs.style;
      });
    }
  });

  // ---- documents ----
  const dropzone = $('dropzone');
  $('browse-file').addEventListener('click', (event) => {
    event.stopPropagation();
    $('file-input').click();
  });
  dropzone.addEventListener('click', (event) => {
    if (event.target.closest('button')) return;
    $('file-input').click();
  });
  dropzone.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      $('file-input').click();
    }
  });
  $('file-input').addEventListener('change', (event) => setFile(event.target.files[0]));
  $('clear-file').addEventListener('click', (event) => {
    event.stopPropagation();
    clearFile();
  });

  ['dragenter', 'dragover'].forEach((name) => {
    dropzone.addEventListener(name, (event) => {
      event.preventDefault();
      dropzone.classList.add('is-over');
    });
  });
  ['dragleave', 'drop'].forEach((name) => {
    dropzone.addEventListener(name, (event) => {
      event.preventDefault();
      dropzone.classList.remove('is-over');
    });
  });
  dropzone.addEventListener('drop', (event) => {
    const file = event.dataTransfer && event.dataTransfer.files[0];
    if (file) setFile(file);
  });
  // a file dropped anywhere else must not navigate the page away
  window.addEventListener('dragover', (event) => event.preventDefault());
  window.addEventListener('drop', (event) => event.preventDefault());

  $('translate-doc').addEventListener('click', translateDocument);
  $('cancel-doc').addEventListener('click', cancelDocument);
  $('download-doc').addEventListener('click', downloadResult);
  for (const [id, key] of [['doc-headers', 'headers'], ['doc-footnotes', 'footnotes'],
                           ['doc-tables', 'tables'], ['doc-images', 'images']]) {
    $(id).addEventListener('change', (event) => {
      prefs[key] = event.target.checked;
      savePrefs();
    });
  }
  ['doc-source-lang', 'doc-target-lang'].forEach((id) => {
    $(id).addEventListener('change', () => {
      prefs.sourceLang = $('doc-source-lang').value;
      prefs.targetLang = $('doc-target-lang').value;
      savePrefs();
      $('text-source-lang').value = prefs.sourceLang;
      $('text-target-lang').value = prefs.targetLang;
    });
  });

  // ---- glossary ----
  $('add-term').addEventListener('click', addTerm);
  $('delete-terms').addEventListener('click', deleteTerms);
  $('refresh-glossary').addEventListener('click', loadGlossary);
  $('glossary-filter').addEventListener('input', renderGlossary);
  $('select-all-terms').addEventListener('change', (event) => {
    document.querySelectorAll('#glossary-body input[type="checkbox"]').forEach((box) => {
      box.checked = event.target.checked;
    });
  });
  ['term-source', 'term-target', 'term-notes'].forEach((id) => {
    $(id).addEventListener('keydown', (event) => {
      if (event.key === 'Enter') addTerm();
    });
  });

}

function restoreSelectValues() {
  $('text-source-lang').value = prefs.sourceLang || 'ru';
  $('text-target-lang').value = prefs.targetLang || 'en';
  $('doc-source-lang').value = prefs.sourceLang || 'ru';
  $('doc-target-lang').value = prefs.targetLang || 'en';
  $('term-source-lang').value = prefs.sourceLang || 'ru';
  $('term-target-lang').value = prefs.targetLang || 'en';
}

document.addEventListener('DOMContentLoaded', () => {
  wire();
  restorePreferences();
  updateCounters();
  pollHealth();
  setInterval(pollHealth, POLL_MS);
});
