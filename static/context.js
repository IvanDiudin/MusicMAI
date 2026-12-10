'use strict';

const pending = {photo:0,video:0,weather:0};
const previews = {};

function showMode(kind, on) {
  $(`panel-${kind}`).hidden = !on;
  document.querySelector(`[data-mode="${kind}"]`).setAttribute('aria-pressed',String(on));
}

function showPreview(kind, url) {
  if (previews[kind]?.startsWith('blob:')) URL.revokeObjectURL(previews[kind]);
  previews[kind] = url;
  const image = $(`${kind}-preview`);
  if (url) image.src=url;
  else image.removeAttribute('src');
  image.hidden=!url;
}

function clearContext(kind, close = false) {
  if (kind === 'audio') {
    $('reference').value='';
    renderFeatures();
  } else if (kind === 'text') {
    $('query').value='';
  } else {
    ++pending[kind];
    delete contexts[kind];
    say(`${kind}-status`,'');
    if (kind !== 'weather') {
      $(kind).value='';
      showPreview(kind,'');
    }
  }
  if (close) showMode(kind,false);
  resetResults();
}

for (const button of document.querySelectorAll('[data-mode]')) {
  button.onclick = () => {
    const kind=button.dataset.mode;
    if (button.getAttribute('aria-pressed') === 'true') clearContext(kind,true);
    else showMode(kind,true);
  };
}
$('reference').addEventListener('change',() => {
  if ($('reference').value) showMode('audio',true);
});
$('audio').addEventListener('change',() => showMode('audio',true));

function waitFor(element, event, timeout = 9000) {
  return new Promise((resolve,reject) => {
    const timer=setTimeout(() => finish('Обработка медиа заняла слишком много времени.'),timeout);
    const ok=() => finish();
    const bad=() => finish('Браузер не смог открыть этот медиафайл.');
    function finish(error) {
      clearTimeout(timer);
      element.removeEventListener(event,ok);
      element.removeEventListener('error',bad);
      if (error) reject(new Error(error));
      else resolve();
    }
    element.addEventListener(event,ok);
    element.addEventListener('error',bad);
  });
}

function frameImage(media, width, height) {
  const scale=Math.min(1,320/Math.max(width,height));
  const canvas=document.createElement('canvas');
  canvas.width=Math.max(1,Math.round(width*scale));
  canvas.height=Math.max(1,Math.round(height*scale));
  canvas.getContext('2d').drawImage(media,0,0,canvas.width,canvas.height);
  return canvas.toDataURL('image/jpeg',.76).split(',')[1];
}

async function photoFrames(url) {
  const img=new Image();
  const ready=waitFor(img,'load');
  img.src=url;
  await ready;
  return {frames:[frameImage(img,img.naturalWidth,img.naturalHeight)]};
}

async function videoFrames(url, file) {
  const video=document.createElement('video');
  video.muted=true;
  video.preload='auto';
  const ready=waitFor(video,'loadeddata');
  video.src=url;
  await ready;
  if (!Number.isFinite(video.duration) || video.duration < .15 || !video.videoWidth) throw new Error('В файле нет доступной видеодорожки.');
  const times=[.09,.24,.44,.60,.78].map(p=>p*video.duration);
  const step=Math.min(.38,video.duration*.15);
  times.push(times.at(-1)+step);
  const frames=[];
  for (const time of times) {
    const seek=waitFor(video,'seeked');
    video.currentTime=time;
    await seek;
    frames.push(frameImage(video,video.videoWidth,video.videoHeight));
  }
  let pcm='';
  try { pcm=await analyzeBytes(await file.arrayBuffer()); } catch (_) { /* A silent/unsupported container still has frames. */ }
  video.removeAttribute('src');
  video.load();
  return {frames,step,pcm};
}

async function analyzeMedia(kind) {
  const input=$(kind);
  const file=input.files[0];
  const ticket=++pending[kind];
  delete contexts[kind];
  showPreview(kind,'');
  resetResults();
  if (!file) return;
  if (file.size> (kind==='photo' ? 18_000_000 : 80_000_000)) {
    say(`${kind}-status`,'Файл превышает лимит размера.');
    return;
  }
  const url=URL.createObjectURL(file);
  say(`${kind}-status`,'Анализирую…');
  try {
    const payload=await (kind==='photo' ? photoFrames(url) : videoFrames(url,file));
    if (ticket!==pending[kind]) return;
    const result=await request('/api/context/visual',{kind,...payload});
    if (ticket!==pending[kind]) return;
    contexts[kind]=result;
    const label=result.objects.length ? ' Возможные объекты: '+result.objects.map(x=>x.label).join(', ')+'.' : '';
    const audio=result.audio ? ' Звук видео учтён.' : '';
    say(`${kind}-status`,result.summary+'.'+label+audio+' '+result.warnings.join(' '));
    showPreview(kind,'data:image/jpeg;base64,'+payload.frames[0]);
    resetResults();
  } catch (error) {
    if (ticket===pending[kind]) say(`${kind}-status`,error.message+' Остальные источники доступны.');
  } finally { URL.revokeObjectURL(url); }
}

for (const kind of ['photo','video']) $(kind).onchange=()=>analyzeMedia(kind);

async function weather(path, body) {
  const ticket=++pending.weather;
  delete contexts.weather;
  resetResults();
  say('weather-status','Получаю данные…');
  try {
    const result=await request(path,body);
    if (ticket!==pending.weather) return;
    contexts.weather=result.weather || body;
    const place=result.place ? `${result.place} · ${result.time.replace('T',' ')} · ${result.source}` : 'Ручные условия';
    say('weather-status',`${place}. ${result.summary}`);
    resetResults();
  } catch (e) {
    if (ticket!==pending.weather) return;
    say('weather-status',e.message);
    $('manual-weather').open=true;
  }
}
$('weather-city').onclick=() => {
  const city=$('city').value.trim();
  if (!city) return say('weather-status','Введи город или укажи условия вручную.');
  return weather('/api/context/weather',{city});
};
$('weather-locate').onclick=() => {
  const ticket=++pending.weather;
  delete contexts.weather;
  resetResults();
  say('weather-status','Запрашиваю доступ к местоположению…');
  const denied=() => {
    if (ticket!==pending.weather) return;
    say('weather-status','Нет доступа к местоположению. Введи город или задай условия вручную.');
    $('manual-weather').open=true;
  };
  if (!navigator.geolocation) return denied();
  navigator.geolocation.getCurrentPosition(point => {
    if (ticket===pending.weather) weather('/api/context/weather',{lat:point.coords.latitude,lon:point.coords.longitude});
  },denied,{timeout:8500});
};
$('weather-manual').onclick=() => {
  const required=['temperature','wind','cloud'];
  if (required.some(key=>!$(`weather-${key}`).checkValidity())) {
    say('weather-status','Заполни температуру, ветер и облачность в допустимых пределах.');
    return;
  }
  const values=Object.fromEntries(required.map(key=>[key,$(`weather-${key}`).valueAsNumber]));
  weather('/api/context/manual-weather',{...values,precipitation:$('weather-precipitation').value,night:$('weather-night').checked});
};
