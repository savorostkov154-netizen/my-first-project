const statusNode = document.getElementById('status');
const titleNode = document.getElementById('title');
const transcriptNode = document.getElementById('transcript');
const webhookNode = document.getElementById('webhook');
const playerNode = document.getElementById('player');
const recordingsNode = document.getElementById('recordings');
const recordBtn = document.getElementById('recordBtn');
const stopBtn = document.getElementById('stopBtn');
const saveBtn = document.getElementById('saveBtn');
const speechBtn = document.getElementById('speechBtn');

let mediaRecorder = null;
let speechRecognition = null;
let chunks = [];
let currentAudioBlob = null;

function setStatus(message) {
  statusNode.textContent = `Статус: ${message}`;
}

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      const result = String(reader.result || '');
      resolve(result.split(',')[1] || '');
    };
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function refreshRecordings() {
  const response = await fetch('/api/recordings');
  const items = await response.json();
  recordingsNode.innerHTML = '';

  if (!items.length) {
    recordingsNode.innerHTML = '<p class="hint">Пока записей нет. Создай первую слева.</p>';
    return;
  }

  items.forEach((item) => {
    const card = document.createElement('article');
    card.className = 'recording';
    const audioHtml = item.audio_base64
      ? `<audio controls src="data:${item.mime_type || 'audio/webm'};base64,${item.audio_base64}"></audio>`
      : '<p class="hint">Аудио не было сохранено.</p>';

    card.innerHTML = `
      <h3>${item.title}</h3>
      <p class="recording-meta"><strong>long_title:</strong> ${item.long_title}</p>
      <p class="recording-meta"><strong>Создано:</strong> ${new Date(item.created_at).toLocaleString()}</p>
      <p><strong>Саммари:</strong> ${item.summary}</p>
      <pre>${item.transcript}</pre>
      ${audioHtml}
    `;
    recordingsNode.appendChild(card);
  });
}

async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  chunks = [];
  mediaRecorder = new MediaRecorder(stream);
  mediaRecorder.ondataavailable = (event) => {
    if (event.data.size > 0) {
      chunks.push(event.data);
    }
  };
  mediaRecorder.onstop = () => {
    currentAudioBlob = new Blob(chunks, { type: mediaRecorder.mimeType || 'audio/webm' });
    playerNode.src = URL.createObjectURL(currentAudioBlob);
    setStatus('запись остановлена, можно сохранять.');
    stream.getTracks().forEach((track) => track.stop());
  };
  mediaRecorder.start();
  setStatus('идёт запись...');
  recordBtn.disabled = true;
  stopBtn.disabled = false;
}

function stopRecording() {
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.stop();
  }
  recordBtn.disabled = false;
  stopBtn.disabled = true;
}

function startSpeechRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    setStatus('распознавание речи не поддерживается этим браузером. Используй Chrome/Edge.');
    return;
  }

  if (speechRecognition) {
    speechRecognition.stop();
    speechRecognition = null;
    speechBtn.textContent = 'Распознавать речь';
    setStatus('распознавание остановлено.');
    return;
  }

  speechRecognition = new SpeechRecognition();
  speechRecognition.lang = 'ru-RU';
  speechRecognition.continuous = true;
  speechRecognition.interimResults = true;
  speechRecognition.onresult = (event) => {
    const text = Array.from(event.results)
      .map((result) => result[0].transcript)
      .join(' ')
      .trim();
    transcriptNode.value = text;
  };
  speechRecognition.onerror = (event) => {
    setStatus(`ошибка распознавания: ${event.error}`);
  };
  speechRecognition.onend = () => {
    speechRecognition = null;
    speechBtn.textContent = 'Распознавать речь';
  };
  speechRecognition.start();
  speechBtn.textContent = 'Остановить распознавание';
  setStatus('идёт распознавание речи...');
}

async function saveRecording() {
  const title = titleNode.value.trim();
  if (title.length < 3) {
    setStatus('название должно быть не короче 3 символов.');
    return;
  }

  let audioBase64 = null;
  let mimeType = null;
  if (currentAudioBlob) {
    audioBase64 = await blobToBase64(currentAudioBlob);
    mimeType = currentAudioBlob.type || 'audio/webm';
  }

  const response = await fetch('/api/recordings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      title,
      transcript_text: transcriptNode.value.trim(),
      audio_base64: audioBase64,
      mime_type: mimeType,
    }),
  });

  const payload = await response.json();
  if (!response.ok) {
    setStatus(payload.detail || 'не удалось сохранить запись.');
    return;
  }

  if (webhookNode.value.trim()) {
    const sendResponse = await fetch(`/api/recordings/${payload.id}/send-to-n8n`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ webhook_url: webhookNode.value.trim() }),
    });
    if (!sendResponse.ok) {
      const sendPayload = await sendResponse.json();
      setStatus(`сохранили запись, но n8n ответил ошибкой: ${sendPayload.detail}`);
      await refreshRecordings();
      return;
    }
  }

  transcriptNode.value = '';
  playerNode.removeAttribute('src');
  currentAudioBlob = null;
  setStatus(`запись сохранена: ${payload.long_title}`);
  await refreshRecordings();
}

recordBtn.addEventListener('click', async () => {
  try {
    await startRecording();
  } catch (error) {
    setStatus(`не удалось получить доступ к микрофону: ${error.message}`);
  }
});
stopBtn.addEventListener('click', stopRecording);
saveBtn.addEventListener('click', () => {
  saveRecording().catch((error) => setStatus(`ошибка сохранения: ${error.message}`));
});
speechBtn.addEventListener('click', startSpeechRecognition);

refreshRecordings().catch((error) => setStatus(`не удалось загрузить записи: ${error.message}`));
