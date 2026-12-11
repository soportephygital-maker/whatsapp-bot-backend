
'use strict';

const {Client, LocalAuth} = require('whatsapp-web.js');
const QRCode = require('qrcode');
const path = require('path');
const os = require('os');

const base = (
 process.env.PHYGITAL_SERVER ||
 'https://whatsapp-bot-backend-142e.onrender.com'
).replace(/\/$/, '');

const key = process.env.PHYGITAL_WORKER_KEY;

if (
 !key ||
 !(
  base.startsWith('https://') ||
  (
   process.env.PHYGITAL_CENTRAL_WORKER === '1' &&
   /^http:\/\/127\.0\.0\.1:\d+$/.test(base)
  )
 )
) {
 throw Error('Configura PHYGITAL_WORKER_KEY y servidor HTTPS');
}

let connection = 'initializing';
let qr = '';
let account = '';
let recipient = '';
let authorized = new Set();
let acceptInbound = false;
let expectedBot = '';
let serverReady = false;
let busy = false;
let stopping = false;
let diagnostic = 'starting';

const AUTH_TIMEOUT_MS = 120000;
const STARTUP_TIMEOUT_MS = 180000;
const client = new Client({
 authTimeoutMs: AUTH_TIMEOUT_MS,
 authStrategy: new LocalAuth({
  dataPath: path.join(os.homedir(), '.phygital-wa-pilot')
 }),
 puppeteer: {
  headless: true,
  timeout: AUTH_TIMEOUT_MS,
  args: process.env.PHYGITAL_CENTRAL_WORKER === '1'
   ? ['--no-sandbox', '--disable-dev-shm-usage']
   : []
 },
 takeoverOnConflict: false
});

async function api(route, body) {

 const r = await fetch(
  base + '/api/whatsapp-web/pilot/worker/' + route,
  {
   method: 'POST',
   redirect: 'error',
   headers: {
    'X-Phygital-Worker': key,
    'Content-Type': 'application/json'
   },
   body: JSON.stringify(body),
   signal: AbortSignal.timeout(15000)
  }
 );

 if (r.status === 401 || r.status === 403) {
  stopping = true;
  console.error('[wa] Piloto no autorizado:', r.status, 'ruta:', route);
  if (route === 'status') {
   console.error('[wa] Cuenta coincide con configuracion:', Boolean(expectedBot && account === expectedBot));
  }
  serverReady = false;
  await client.destroy().catch(() => {});
  process.exitCode = 1;
  throw Error('Piloto no autorizado');
 }

 if (!r.ok) {
  throw Error('Servidor HTTP ' + r.status);
 }

 return r.json();
}

function phone(x) {

 let p = String(x || '').replace(/[^0-9]/g, '');

 if (/^521\d{10}$/.test(p)) {
  p = '52' + p.slice(3);
 }

 if (p.length === 10) {
  p = '52' + p;
 }

 return p;
}

client.on('qr', async value => {

 try {

  qr = await QRCode.toDataURL(value);
  connection = 'qr';
  diagnostic = 'qr_generated';

  console.log('[wa] QR generado');

  await tick();

 } catch (_) {

  connection = 'error';
  diagnostic = 'qr_encoding_failed';

 }

});

client.on('ready', () => {

 const wid = client.info?.wid;

 account = ['c.us','s.whatsapp.net'].includes(wid?.server) && /^\d+$/.test(String(wid?.user||'')) ? phone(wid.user) : '';

 console.log(
  '[wa] Tipo de identificador:',
  wid?.server || 'desconocido'
 );

 console.log(
  '[wa] Longitud del identificador:',
  account.length
 );

 qr = '';
 connection = 'ready';
 diagnostic = 'ready';

 serverReady = false;
 console.log('[wa] WhatsApp conectado; pendiente de aprobacion administrativa');

});

client.on('auth_failure', () => {

 qr = '';
 connection = 'error';
 diagnostic = 'auth_failed';

});

client.on('disconnected', () => {

 qr = '';
 connection = 'offline';
 diagnostic = 'disconnected';

});

// RECEPCION DE MENSAJES

client.on('message', async m => {

 console.log('[wa] Evento de mensaje recibido');

 if (stopping || connection !== 'ready' || !serverReady) {
  console.log('[wa] Conexion no disponible');
  return;
 }

 if (!authorized.size && !acceptInbound) {
  console.log('[wa] Contacto de prueba no configurado');
  return;
 }

 if (m.fromMe) {
  console.log('[wa] Mensaje propio ignorado');
  return;
 }

 if (String(m.from || '').endsWith('@g.us')) {
  console.log('[wa] Mensaje grupal ignorado');
  return;
 }

 if (m.isStatus) {
  console.log('[wa] Estado ignorado');
  return;
 }

 const isPhoto = m.type === 'image';
 if (m.hasMedia && !isPhoto) {
  console.log('[wa] Multimedia no fotografica ignorada');
  return;
 }

 if (!m.body && !isPhoto) {
  console.log('[wa] Mensaje sin texto');
  return;
 }

 try {

  const from = String(m.from || '');
  let sender = '';
  const direct = /^(\d+)@(?:c\.us|s\.whatsapp\.net)$/.exec(from);
  if (direct) {
   sender = phone(direct[1]);
  } else if (/^\d+@lid$/.test(from)) {
   const rows = await client.getContactLidAndPhone([from]);
   const mapping = rows.find(row => row.lid === from);
   const pn = /^(\d+)@(?:c\.us|s\.whatsapp\.net)$/.exec(mapping?.pn || '');
   if (pn) sender = phone(pn[1]);
  }
  if (!sender) {
   console.log('[wa] Identidad telefonica no verificada');
   return;
  }

  console.log(
   '[wa] Tipo de remitente:',
   from.endsWith('@lid') ? 'lid' : 'phone'
  );

  console.log(
   '[wa] Longitud remitente:',
   sender.length
  );

  console.log(
   '[wa] Coincide contacto:',
   authorized.has(sender)
  );

  if (!authorized.has(sender) && !acceptInbound) {
   console.log('[wa] Remitente no autorizado');
   return;
  }

  let photo_b64 = '';
  if (isPhoto && m.hasMedia) {
   try {
    const media = await m.downloadMedia();
    const maxB64 = 4 * Math.ceil(8 * 1024 * 1024 / 3);
    if (media && ['image/jpeg','image/png','image/webp'].includes(String(media.mimetype || '').toLowerCase()) &&
        typeof media.data === 'string' && media.data.length <= maxB64) {
     photo_b64 = media.data;
    }
   } catch (_) {
    console.log('[wa] Fotografia detectada; descarga no disponible');
   }
  }
  const inbound = await api('inbound', {
   provider_id: m.id._serialized,
   sender: sender,
   text: String(m.body || '').slice(0, 5000),
   is_photo: isPhoto,
   photo_b64
  });

  if (inbound.accepted === true) console.log('[wa] Mensaje registrado en el servidor');

 } catch (err) {

  console.error(
   '[wa] Mensaje de prueba no registrado:',
   err?.name || 'Error'
  );

 }

});

// COMUNICACION CON EL SERVIDOR

async function tick() {

 if (busy || stopping) return;

 busy = true;

 try {

  const reported = {connection, qr, account, diagnostic};
  const state = await api('status', reported);

  recipient = phone(state.recipient);
  authorized = new Set((Array.isArray(state.recipients) ? state.recipients : [recipient]).map(phone).filter(n => n && n !== phone(state.bot)));
  acceptInbound = state.approved === true && state.accept_inbound === true;
  expectedBot = phone(state.bot);
  const wasReady = serverReady;
  serverReady = state.approved === true && reported.connection === 'ready' && connection === 'ready' && reported.account === account && Boolean(expectedBot && account === expectedBot);
  if (connection !== 'ready' || !serverReady) return;
  if (!wasReady) console.log('[wa] Cuenta validada por servidor');

  const {job} = await api('poll', {});

  if (!job) return;

  let accepted = false;
  let provider_id = '';

  try {

   if (
    !authorized.has(phone(job.recipient)) ||
    phone(job.recipient) === phone(state.bot)
   ) {
    throw Error('Destinatario no autorizado');
   }

   const id = await client.getNumberId(phone(job.recipient));

   if (!id) {
    throw Error('Contacto no registrado');
   }

   const sent = await client.sendMessage(
    id._serialized,
    job.text
   );

   provider_id = sent?.id?._serialized || '';
   accepted = Boolean(provider_id);

   console.log(
    '[wa] Envio aceptado:',
    accepted
   );

  } catch (_) {

   console.error('[wa] Envio no confirmado');

  }

  await api('result', {
   job_id: job.id,
   accepted,
   provider_id
  });

 } catch (_) {

  console.error(
   '[wa] Revisa conexion y autorizacion del piloto'
  );

 } finally {

  busy = false;

 }

}

const timer = setInterval(() => {

 if (stopping) {
  clearInterval(timer);
  return;
 }

 tick();

}, 3000);

client.on('loading_screen', () => {

 diagnostic = 'loading';

});

console.log('[wa] Worker UI 188 iniciado (socket compat 38eb45b)');
let startupFinished = false;
let startupFailed = false;
async function failStartup(err) {
 if (startupFailed || stopping) return;
 startupFailed = true;
 clearTimeout(startupWatchdog);

 connection = 'error';
 diagnostic = err?.name === 'TimeoutError' || String(err).includes('auth timeout') ? 'initialization_timeout' : 'initialization_failed';
 serverReady = false;
 qr = '';

 console.error(
  '[wa] Error de inicializacion:',
  err?.name || typeof err
 );

 console.error(
  '[wa] Detalle:',
  String(err?.message || err || 'sin detalle').slice(0, 500)
 );

 // Diagnostic only: no QR, cookies, messages, account identifiers or page HTML.
 try {
  if (client.pupPage && !client.pupPage.isClosed()) {
   const probe = await Promise.race([
    client.pupPage.evaluate(() => ({
     loginRoute: location.pathname.startsWith('/login'),
     hasVersion: Boolean(window.Debug?.VERSION),
     hasModuleLoader: typeof window.require === 'function',
     documentState: document.readyState
    })),
    new Promise(resolve => setTimeout(() => resolve({probe:'timeout'}), 3000))
   ]);
   console.log('[wa] Diagnostico de carga:', JSON.stringify(probe));
  }
 } catch (_) { console.log('[wa] Diagnostico de carga no disponible'); }
 // Report the failure, close Chromium without logging out, and allow
 // the administrator to try again. Do not repeatedly pair automatically.
 try { await api('status', {connection, qr, account, diagnostic}); } catch (_) {}
 stopping = true;
 clearInterval(timer);
 const hardExit = setTimeout(() => process.exit(1), 5000);
 try { await client.destroy(); } catch (_) {}
 clearTimeout(hardExit);
 process.exit(1);
}
const startupWatchdog = setTimeout(() => {
 if (!startupFinished && !['qr','ready'].includes(connection)) {
  const err = Error('WhatsApp no termino de iniciar dentro del limite');
  err.name = 'TimeoutError';
  void failStartup(err);
 }
}, STARTUP_TIMEOUT_MS);
client.initialize().then(() => {
 startupFinished = true;
 clearTimeout(startupWatchdog);
}).catch(failStartup);

process.on('unhandledRejection', () => {

 connection = 'error';
 diagnostic = 'unexpected_rejection';

 console.error('[wa] Unexpected rejection');

 tick();

});

for (const signal of ['SIGINT', 'SIGTERM']) {

 process.on(signal, async () => {

  stopping = true;

  clearInterval(timer);

  await client.destroy().catch(() => {});

  process.exit(0);

 });

}
