'use strict';
// The popup only sends messages to this extension's own background worker.

const $ = (id) => document.getElementById(id);

function show(res) {
  if (res && res.status) $('status').textContent = res.status;
}

function send(msg) {
  return chrome.runtime.sendMessage(msg).then(show, (e) => show({ status: String(e.message || e) }));
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (sender.id === chrome.runtime.id && msg.type === 'status') show(msg);
});

chrome.storage.local.get(['port']).then((got) => {
  if (got.port) $('port').value = String(got.port);
});

$('use').addEventListener('click', () => send({ type: 'handover' }));
$('release').addEventListener('click', () => send({ type: 'release' }));
$('pair').addEventListener('click', () => send({ type: 'pair', code: $('code').value, port: $('port').value }));
send({ type: 'status' });
