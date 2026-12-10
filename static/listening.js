'use strict';

const $ = id => document.getElementById(id);
const say = (id,message) => { $(id).textContent = message; };
const create = (tag, text, props = {}) => Object.assign(document.createElement(tag), {textContent:text, ...props});
const voice = {vocal:'Обнаружены признаки вокала', instrumental:'Явный вокал не обнаружен', uncertain:'Вокал определён неуверенно'};
let library = [], browserFiles = new Set(), version = 1, revision = 0, currentURL = '';
const player = $('player');
let localDB;
const contexts = {};
const modeLabels = {audio:'Звучание',photo:'Фото',video:'Видео',weather:'Погода',text:'Текст'};

function hasInputs() {return Boolean($('reference').value || $('query').value.trim() || Object.keys(contexts).length);}

function renderSources() {
  const active = [...Object.keys(contexts)];
  if ($('reference').value) active.unshift('audio');
  if ($('query').value.trim()) active.push('text');
  $('sources').replaceChildren(...active.map(key => create('button',modeLabels[key]+' ×', {
    type:'button', title:'Удалить источник: '+modeLabels[key], onclick:() => clearContext(key)
  })));
}

async function request(path, body) {
  const options = body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)};
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function openDB() {
  if (!localDB) localDB = new Promise((ok,fail) => {
    const req = indexedDB.open('musicmai',1);
    req.onupgradeneeded = () => req.result.createObjectStore('audio');
    req.onsuccess = () => ok(req.result);
    req.onerror = () => fail(req.error);
  });
  return localDB;
}

async function store(mode, action) {
  const db = await openDB();
  return new Promise((ok,fail) => {
    const txn = db.transaction('audio', mode);
    const req = action(txn.objectStore('audio'));
    txn.oncomplete = () => ok(req.result);
    txn.onabort = txn.onerror = () => fail(txn.error || req.error);
  });
}

function trackName(track) {
  return [track.artist,track.title].filter(Boolean).join(' — ');
}

function renderLibrary(selection = $('reference').value) {
  const list = $('tracks');
  const select = $('reference');
  list.replaceChildren();
  select.replaceChildren(new Option('Выбери трек из «Моей музыки»',''));
  for (const track of library) {
    const available = browserFiles.has(track.id);
    const current = track.features?.version === version;
    const label = create('div','');
    label.append(create('strong',trackName(track)));
    if (!available) label.append(create('div','Аудио в этом браузере отсутствует', {className:'small'}));
    if (available && !current) label.append(create('div','Требуется новый анализ звука', {className:'small'}));
    const actions = create('div','');
    if (available) {
      actions.append(create('button','Слушать',{onclick:async () => {
        try {
          const file = await store('readonly', s => s.get(track.id));
          if (!file) throw new Error('В этом браузере нет файла.');
          await play(URL.createObjectURL(file), trackName(track), 'Свой файл · полная запись', true);
        } catch (e) { say('upload-status', e.message); }
      }}));
      if (!current) actions.append(create('button','Анализ',{onclick:async () => {
        $('audio').disabled = true;
        try {
          await importAudio(await store('readonly', s => s.get(track.id)),track.id,track.file);
        } catch (e) { say('upload-status',e.message); }
        finally { $('audio').disabled = false; }
      }}));
    }
    actions.append(create('button','Убрать', {onclick:async event => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await request('/api/library/remove',{id:track.id});
        browserFiles.delete(track.id);
        library = library.filter(t => t.id !== track.id);
        renderLibrary();
        resetResults();
        if (available) await store('readwrite',s => s.delete(track.id));
      } catch (error) {
        say('upload-status',error.message);
        button.disabled = false;
      }
    }}));
    const row = create('li','');
    row.append(label,actions);
    list.append(row);
    if (current) select.add(new Option(trackName(track),track.id));
  }
  select.value = Array.from(select.options).some(o => o.value === selection) ? selection : '';
  renderFeatures();
}

function renderFeatures() {
  const summary = $('features');
  const f = library.find(t => t.id === $('reference').value)?.features;
  summary.replaceChildren();
  summary.hidden = !f;
  $('go').disabled = !hasInputs();
  if (!f) return;
  const stats = [
    ['Темп',f.bpm ? `≈ ${f.bpm} BPM` : 'Ритм не определён'],
    ['Энергия',`${Math.round(f.energy*100)} из 100`],
    ['Тембр',`Яркость ${f.brightness} Гц · низкие ${Math.round(f.bass*100)}%`],
    ['Настроение, оценка',f.mood],
    ['Вокал, оценка MusiCNN',voice[f.vocal_status]],
    ['Проанализировано',`${f.seconds} с звука`],
  ];
  for (const [label,value] of stats) {
    const pair = create('div','');
    pair.append(create('dt',label),create('dd',value));
    summary.append(pair);
  }
}

function toBase64(bytes) {
  let s = '';
  for (let i=0;i<bytes.length;i+=8192) s+=String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(s);
}

async function tags(file, name) {
  if (!name.toLowerCase().endsWith('.mp3')) return {head:'',tail:''};
  const header = new Uint8Array(await file.slice(0,10).arrayBuffer());
  let head = '', tail = '';
  if (header.length === 10 && header[0] === 73 && header[1] === 68 && header[2] === 51) {
    const length = 10 + header.subarray(6).reduce((n,b) => n*128+(b&127),0);
    if (length <= 65536 && length <= file.size) head = toBase64(new Uint8Array(await file.slice(0,length).arrayBuffer()));
  }
  if (file.size >= 128) {
    const end = new Uint8Array(await file.slice(-128).arrayBuffer());
    if (end[0] === 84 && end[1] === 65 && end[2] === 71) tail = toBase64(end);
  }
  return {head,tail};
}

async function analyzeBytes(bytes) {
  const ctx = new AudioContext();
  try {
    const decoded = await ctx.decodeAudioData(bytes);
    if (decoded.duration < 3) throw new Error('Нужно не менее 3 секунд звука.');
    const length = Math.min(45,decoded.duration);
    const offline = new OfflineAudioContext(1,Math.floor(length*16000),16000);
    const source = offline.createBufferSource();
    source.buffer = decoded;
    source.connect(offline.destination);
    source.start(0, decoded.duration <= 45 ? 0 : (decoded.duration-45)/2);
    const wave = (await offline.startRendering()).getChannelData(0);
    const pcm = new DataView(new ArrayBuffer(wave.length*2));
    wave.forEach((v,i) => pcm.setInt16(i*2,Math.round(Math.max(-1,Math.min(1,v))*32767),true));
    return toBase64(new Uint8Array(pcm.buffer));
  } finally { await ctx.close(); }
}

async function importAudio(file, oldID, oldName) {
  if (!file) throw new Error('Звук больше не доступен в этом браузере.');
  if (file.size > 100_000_000) throw new Error('Файл больше 100 МБ.');
  const name = oldName || file.name;
  say('upload-status',`Анализирую звук: ${name}`);
  const raw = await file.arrayBuffer();
  const id = oldID || 'lib-' + Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),
                                           n=>n.toString(16).padStart(2,'0')).join('');
  let pcm;
  try { pcm = await analyzeBytes(raw); }
  catch (error) {
    if (error.name === 'EncodingError') throw new Error('Браузер не смог декодировать этот аудиофайл.');
    throw error;
  }
  const existed = browserFiles.has(id);
  if (!existed) await store('readwrite', s => s.put(file,id));
  let track;
  try {
    ({track} = await request('/api/library',{id,name,pcm,...await tags(file,name)}));
  } catch (error) {
    if (!existed) await store('readwrite',s => s.delete(id));
    throw error;
  }
  browserFiles.add(id);
  library = [...library.filter(t => t.id !== id),track];
  renderLibrary($('panel-audio').hidden ? '' : id);
  resetResults();
  say('upload-status',`Проанализирован: ${trackName(track)}`);
}

$('audio').addEventListener('change',async event => {
  const input = event.target;
  const errors = [];
  input.disabled = true;
  for (const file of Array.from(input.files)) {
    try { await importAudio(file); }
    catch (error) { errors.push(`${file.name}: ${error.message}`); }
  }
  if (errors.length) say('upload-status',errors.join(' '));
  input.value = '';
  input.disabled = false;
});

async function play(url, name, kind, isLocal=false) {
  player.pause();
  if (currentURL) URL.revokeObjectURL(currentURL);
  currentURL = isLocal ? url : '';
  $('player-bar').hidden = false;
  say('playing',name);
  say('player-status',kind);
  player.src=url;
  try { await player.play(); }
  catch (error) {
    if (error.name !== 'AbortError') say('player-status','Не удалось начать воспроизведение. Попробуй нажать ▶.');
  }
}
player.addEventListener('error',() => say('player-status','Звук недоступен. Для внешней записи открой её источник.'));

function resetResults() {
  revision++;
  $('go').disabled = !hasInputs();
  renderSources();
  $('results').replaceChildren();
  $('empty').hidden=false;
  say('empty','Добавь один или несколько источников, чтобы получить подборку.');
  say('search-status','');
  say('searched','');
}

$('reference').addEventListener('change',() => { renderFeatures(); resetResults(); });
$('query').addEventListener('input',() => { resetResults(); });
$('live').addEventListener('change',resetResults);
$('go').addEventListener('click',async () => {
  const token=++revision;
  $('go').disabled=true;
  $('results').replaceChildren();
  $('empty').hidden=true;
  say('searched','');
  say('search-status','Сопоставляю выбранные источники с музыкальным каталогом…');
  try {
    const result = await request('/api/recommend',{id:$('reference').value,query:$('query').value,live:$('live').checked,context:contexts});
    if (revision !== token) return;
    say('searched',`Записей в поиске: ${result.searched}`);
    const status = [
      ...(result.sources.length ? [`Использованы: ${result.sources.map(s=>s.label).join(', ')}.`] : []),
      ...(result.terms.length ? [`Пожелания: ${result.terms.join(', ')}.`] : []),
      ...(result.voice ? [result.voice==='vocal' ? 'Фильтр: вокал.' : 'Фильтр: без явного вокала.'] : []),
      ...(result.status ? [result.status] : []),
      ...result.warnings,
    ];
    say('search-status',status.join(' '));
    if (!result.tracks.length) {
      $('empty').hidden=false;
      say('empty','Нет записей под эти условия. Попробуй уточнить описание или убрать ограничение.');
    }
    for (const item of result.tracks) addResult(item);
  } catch (e) {
    if (revision === token) say('search-status',e.message);
  } finally {
    if (revision === token) $('go').disabled=!hasInputs();
  }
});

function addResult(item) {
  const row = create('li','');
  const copy = create('div','');
  if (item.art) copy.append(create('img','',{src:item.art,alt:''}));
  copy.append(create('h3',trackName(item)),create('p',[item.album,item.year,item.source,voice[item.features.vocal_status]].filter(Boolean).join(' · '),{className:'small'}));
  const usable = item.contributions.filter(signal => signal.reasons.length);
  for (const signal of usable) {
    copy.append(create('p',`${signal.label}: ${signal.reasons.join(', ')}`,{className:'contribution'}));
  }
  if (!usable.length) copy.append(create('p','Близких признаков мало. Это приблизительное совпадение.',{className:'small'}));
  const actions = create('div','',{className:'actions'});
  const src = item.audio_status === 'preview' ? item.preview : item.audio_status === 'stream' ? item.audio : '';
  if (src) {
    const kind = item.audio_status === 'preview' ? 'Фрагмент 25 с' : 'Поток Jamendo';
    actions.append(create('button',kind,{onclick:() => play(src,trackName(item),kind)}));
  } else actions.append(create('span','В приложении аудио недоступно',{className:'small'}));
  actions.append(create('a','Источник',{href:item.page,target:'_blank',rel:'noopener noreferrer'}),
                 create('a','Лицензия',{href:item.license,target:'_blank',rel:'noopener noreferrer'}));
  row.append(copy,actions);
  $('results').append(row);
}

(async () => {
  try {
    const state = await request('/api/state');
    library = state.library;
    version = state.analysis_version;
    $('live-label').hidden = !state.live;
    renderLibrary();
    browserFiles = new Set(await store('readonly',s => s.getAllKeys()));
    renderLibrary();
  } catch (error) { say('upload-status',error.message); }
})();
