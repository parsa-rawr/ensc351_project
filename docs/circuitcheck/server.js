'use strict';

const dgram = require('node:dgram');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { createHmac, randomBytes, randomUUID, timingSafeEqual } = require('node:crypto');
const { isIPv4 } = require('node:net');
const componentSettings = require('./components.js');
const supplyHost = process.env.BOARD3_SUPPLY_IP;
const supplyKey = process.env.BOARD3_SUPPLY_KEY || '';
if (supplyHost && (!isIPv4(supplyHost) || !/^[a-f0-9]{64}$/i.test(supplyKey))) {
  throw new Error('Set BOARD3_SUPPLY_IP and a 64-character hex BOARD3_SUPPLY_KEY');
}

function supplyExchange(command, owner, revision = '-', cents = 0) {
  return new Promise((resolve, reject) => {
    const key = Buffer.from(supplyKey, 'hex');
    const nonce = randomBytes(16).toString('hex');
    const body = ['SUPPLY', nonce, command, revision, owner, cents].join(',');
    const sign = message => createHmac('sha256', key).update(message).digest();
    const udp = dgram.createSocket('udp4');
    const timeout = setTimeout(() => finish(new Error('Board 3 reply timed out')), 1400);
    let done = false;
    function finish(error, value) {
      if (done) return;
      done = true;
      clearTimeout(timeout);
      udp.close();
      if (error) reject(error);
      else resolve(value);
    }
    udp.on('error', finish);
    udp.on('message', packet => {
      if (packet.length < 66 || packet.length > 1024 || packet.at(-65) !== 44) return;
      const response = packet.subarray(0, -65);
      const signature = Buffer.from(packet.subarray(-64).toString(), 'hex');
      if (signature.length !== 32 || !timingSafeEqual(signature, sign(response))) return;
      try {
        const value = JSON.parse(response.toString());
        if (value.nonce === nonce) finish(null, value);
      } catch { /* Ignore malformed replies. */ }
    });
    udp.connect(35103, supplyHost, () => {
      if (!done) udp.send(body + ',' + sign(body).toString('hex'), error => { if (error) finish(error); });
    });
  });
}

const controller = process.env.CONTROLLER_IP || '127.0.0.1';
const udpPort = Number(process.env.CONTROLLER_PORT || 35100);
const httpPort = Number(process.env.HTTP_PORT || 8080);
const dataDir = path.resolve(process.env.DATA_DIR || path.join(__dirname, 'data'));
const historyFile = path.join(dataDir, 'history.json');
const runTypes = new Map([
  ['DIVIDER', ['NONE', 'WRONG_VALUE', 'NO_SIGNAL']],
  ['RC', ['NONE', 'WRONG_VALUE', 'NO_SIGNAL']],
]);
// Keep recognizing retained controller results from older PWM runs, but do not
// allow the dashboard to start new PWM diagnostic tests.
const controllerTypes = new Set([...runTypes.keys(), 'PWM']);
const metricKeys = [
  'voltage_v', 'expected_voltage_v', 'charge_tau_s', 'discharge_tau_s',
  'expected_tau_s', 'frequency_hz', 'expected_frequency_hz', 'jitter_ms',
  'duty_cycle_pct', 'light_v', 'measured_tau_s', 'min_v', 'max_v', 'peak_v', 'final_v', 'cycles',
  'expected_duty_cycle_pct', 'sample_interval_min_ms', 'sample_interval_mean_ms',
  'sample_interval_max_ms', 'sample_interval_count',
];
const tolerances = new Set([5, 10, 15, 20]);
const statusTimeout = 3500;
const maxSamples = 1800;
const maxHistory = 100;
const assets = new Map([
  ['/', ['index.html', 'text/html']],
  ['/style.css', ['style.css', 'text/css']],
  ['/dashboard.js', ['dashboard.js', 'text/javascript']],
  ['/engineering.js', ['engineering.js', 'text/javascript']],
  ['/components.js', ['components.js', 'text/javascript']],
].map(([url, [file, mime]]) => [url, [fs.readFileSync(path.join(__dirname, file)), mime]]));

if (!isIPv4(controller) || !controller.startsWith('127.')) {
  throw new Error('Run the dashboard on Board 1 with CONTROLLER_IP=127.0.0.1');
}
for (const port of [udpPort, httpPort]) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid port');
}

fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
let history = [];
if (fs.existsSync(historyFile)) {
  history = JSON.parse(fs.readFileSync(historyFile, 'utf8'));
  if (!Array.isArray(history)) throw new Error('Expected a JSON array in ' + historyFile);
}
let active = null;
let lastStatus = 0;
let lastController = null;
let pendingRun = null;
let commandInFlight = false;
let closing = false;
let commandRevision = 0;

const idPattern = /^[A-Za-z0-9_.-]{1,79}$/;
const controllerStates = new Set(['IDLE', 'PREPARING', 'ARMING', 'RUNNING', 'COMPLETED', 'FAILED', 'ABORTED']);
const phases = { PREPARING: 'Preparing', ARMING: 'Arming', RUNNING: 'Running' };

function validStatus(value) {
  return value && controllerStates.has(value.state) &&
    typeof value.board2_connected === 'boolean' && typeof value.board3_connected === 'boolean' &&
    (value.state === 'IDLE' ? value.current_test_id === null :
      typeof value.current_test_id === 'string' && idPattern.test(value.current_test_id) && controllerTypes.has(value.test_type)) &&
    typeof value.test_progress === 'string' &&
    (value.measurement_result == null || (typeof value.measurement_result === 'object' &&
      !Array.isArray(value.measurement_result)));
}

// Each exchange has its own source port. An untagged late reply cannot land
// on the socket for a subsequent STATUS, RUN, GET_RESULT or ABORT.
function exchange(message) {
  return new Promise((resolve, reject) => {
    const socket = dgram.createSocket('udp4');
    const timer = setTimeout(() => finish(new Error('Controller reply timed out')), 400);
    let done = false;

    function finish(error, status) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      socket.close();
      if (error) reject(error);
      else resolve(status);
    }

    socket.on('error', error => finish(error));
    socket.on('message', raw => {
      if (raw.length > 8192) return;
      try {
        const status = JSON.parse(raw.toString('utf8'));
        if (validStatus(status)) finish(null, status);
      } catch { /* Ignore invalid replies until the deadline. */ }
    });
    socket.connect(udpPort, controller, () => {
      if (!done) socket.send(message, error => { if (error) finish(error); });
    });
  });
}

async function request(message, attempts = 1) {
  for (let i = 0; i < attempts; i++) {
    try {
      return await exchange(message);
    } catch (error) {
      if (i + 1 === attempts || closing) throw error;
    }
  }
}

function newRun(id, type, fault = null, tolerance_pct = null, components = null, drive_cents = null) {
  return {
    id, type, fault, tolerance_pct, components, drive_cents, started_at: new Date().toISOString(),
    phase: 'Requesting test', message: '', metrics: {}, samples: [],
  };
}

function save(record) {
  const updated = [record, ...history].slice(0, maxHistory);
  const temp = historyFile + '.tmp';
  try {
    fs.writeFileSync(temp, JSON.stringify(updated), { mode: 0o600 });
    fs.renameSync(temp, historyFile);
  } catch (error) {
    active.phase = 'Save error';
    active.message = 'Cannot save the result. Check the dashboard data directory.';
    console.error('History:', error.message);
    return;
  }
  history = updated;
  active = null;
}

function readPayload(run, packet) {
  if (!packet || typeof packet !== 'object') return;
  const values = {
    ...packet.metrics, ...packet,
    voltage_v: packet.measured_v ?? packet.voltage_v ?? packet.metrics?.voltage_v,
    expected_voltage_v: packet.expected_v ?? packet.expected_voltage_v ?? packet.metrics?.expected_voltage_v,
    expected_frequency_hz: packet.expected_hz ?? packet.expected_frequency_hz ?? packet.metrics?.expected_frequency_hz,
    jitter_ms: packet.sample_interval_ms?.jitter_pp ?? packet.jitter_ms ?? packet.metrics?.jitter_ms,
    sample_interval_min_ms: packet.sample_interval_ms?.min,
    sample_interval_mean_ms: packet.sample_interval_ms?.mean,
    sample_interval_max_ms: packet.sample_interval_ms?.max,
    sample_interval_count: packet.sample_interval_ms?.count,
  };
  for (const key of metricKeys) {
    if (Number.isFinite(values[key])) run.metrics[key] = values[key];
  }
  if (!Array.isArray(packet.samples)) return;
  const samples = packet.samples.filter(point => point && Number.isFinite(point.t_s) &&
    point.t_s >= 0 && Number.isFinite(point.v)).map(point => ({
    t_s: point.t_s,
    v: point.v,
    phase: ['prepare', 'charge', 'discharge'].includes(point.phase) ? point.phase : '',
  }));
  const byTime = new Map(samples.map(point => [point.t_s, point]));
  run.samples = [...byTime.values()].sort((a, b) => a.t_s - b.t_s).slice(-maxSamples);
}

function applyRecord(status) {
  if (!active || status.current_test_id !== active.id || status.test_type !== active.type) return;
  const payload = status.measurement_result;
  const measurement = payload && (!payload.test_type || payload.test_type === active.type) ? payload : null;
  readPayload(active, measurement);
  const cleanup = status.cleanup_acknowledgements || {};
  active.controller_state = status.state;
  active.progress = status.test_progress;
  active.simulated = typeof measurement?.simulated === 'boolean' ? measurement.simulated : null;
  active.cleanup = cleanup;
  active.network_latency_ms = status.network_latency_ms || null;
  active.message = status.error_message || measurement?.summary || measurement?.message || '';
  const pendingCleanup = Object.values(cleanup).includes('pending');
  if (phases[status.state]) {
    if (pendingCleanup) {
      active.phase = 'Stopping';
    } else if (active.phase !== 'Stop unconfirmed') {
      active.phase = phases[status.state];
    }
    if (!active.message) active.message = (status.test_progress || '').replaceAll('_', ' ');
    return;
  }

  const toleranceConfirmed = active.tolerance_pct == null || measurement?.tolerance_pct === active.tolerance_pct;
  const componentsConfirmed = active.components == null || componentSettings.same(active.components, measurement?.components);
  const driveConfirmed = active.drive_cents == null || measurement?.drive_cents === active.drive_cents;
  const measurementStatus = toleranceConfirmed && componentsConfirmed && driveConfirmed && ['PASS', 'FAIL'].includes(measurement?.status)
    ? measurement.status : null;
  if (status.state === 'COMPLETED' && (!toleranceConfirmed || !componentsConfirmed || !driveConfirmed)) {
    active.message = !driveConfirmed ? 'Board 2 did not confirm the requested drive voltage.'
      : componentsConfirmed ? 'Board 2 did not confirm the requested tolerance.'
      : 'Board 2 did not confirm the requested component values.';
  }
  const verdict = status.state === 'COMPLETED' ? measurementStatus || 'ERROR'
    : status.state === 'ABORTED' ? 'ABORTED' : 'ERROR';
  const detected = measurement?.fault_class || measurement?.fault || measurement?.failure_reason;
  save({
    ...active, verdict, completed_at: new Date().toISOString(),
    measurement_status: measurementStatus, simulated: active.simulated,
    measurement_result: measurement || null,
    fault_class: typeof detected === 'string' ? detected.slice(0, 80) : null,
    message: active.message || (status.state === 'ABORTED' ? 'Controller confirmed safe stop.' :
      verdict === 'ERROR' ? 'Controller did not return a completed measurement.' : ''),
  });
}

async function poll() {
  const previousRun = active;
  const revision = commandRevision;
  try {
    const status = await request('STATUS');
    if (commandInFlight || closing || revision !== commandRevision) return;
    lastController = status;
    lastStatus = Date.now();
    if (pendingRun) return;
    if (!active && idPattern.test(status.current_test_id || '') && controllerTypes.has(status.test_type) &&
        !history.some(run => String(run.id) === status.current_test_id)) {
      const components = componentSettings.error(status.test_type, status.components) ? null : status.components;
      active = newRun(status.current_test_id, status.test_type, null, status.tolerance_pct, components, status.drive_cents);
    }
    if (!active || (previousRun && previousRun !== active)) return;
    const run = active;
    const retained = await request('GET_RESULT,' + run.id);
    if (commandInFlight || closing || active !== run || revision !== commandRevision) return;
    if (retained.test_id === run.id) {
      applyRecord(retained);
    } else if (retained.error_message === 'unknown test_id') {
      save({ ...run, verdict: 'ERROR', completed_at: new Date().toISOString(),
        message: 'The controller no longer has this test record.', fault_class: null });
    }
  } catch {
    // STATUS age is used for offline detection. The next poll tries again.
  }
}

function state() {
  const online = lastStatus > 0 && Date.now() - lastStatus <= statusTimeout;
  return {
    controller, online,
    measurement: online ? lastController.board2_connected : null,
    signal: online ? lastController.board3_connected : null,
    controller_state: online ? lastController.state : null,
    progress: online ? lastController.test_progress : null,
    network_latency_ms: online ? lastController.network_latency_ms ?? null : null,
    start_pending: pendingRun ? {
      type: pendingRun.type, fault: pendingRun.fault,
      ...(pendingRun.tolerance_pct === null ? {} : { tolerance_pct: pendingRun.tolerance_pct }),
      ...(pendingRun.components === null ? {} : { components: pendingRun.components }),
      ...(pendingRun.drive_cents === null ? {} : { drive_cents: pendingRun.drive_cents }),
    } : null,
    active,
    latest: active ? null : history[0] || null,
    history: history.map(({ samples, measurement_result, ...summary }) => summary),
  };
}

function reply(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(value));
}

async function readRequest(req) {
  let body = '';
  for await (const chunk of req) {
    body += chunk;
    if (Buffer.byteLength(body) > 2048) return null;
  }
  try { return JSON.parse(body); } catch { return null; }
}

function download(res, id) {
  const run = history.find(entry => String(entry.id) === id);
  if (!run) return reply(res, 404, { error: 'Run not found' });
  const csvCell = value => {
    let text = String(value ?? '');
    if (typeof value === 'string' && /^\s*[=+\-@]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  };
  const rows = [[
    'run_id', 'test_type', 'requested_fault', 'detected_fault', 'verdict',
    'started_at', 'completed_at', 'observed_duration_s', 'simulated', 'measurement_status', 'board2_cleanup', 'board3_cleanup', ...metricKeys, 'time_s', 'sample_volts', 'phase', 'tolerance_pct',
    'divider_top_ohms', 'divider_bottom_ohms', 'rc_resistance_ohms', 'rc_capacitance_nf',
  ]];
  for (const point of run.samples.length ? run.samples : [{}]) {
    rows.push([
      run.id, run.type, run.fault, run.fault_class, run.verdict, run.started_at, run.completed_at,
      (Number.isFinite(Date.parse(run.started_at)) && Number.isFinite(Date.parse(run.completed_at))) ?
        Math.max(0, (Date.parse(run.completed_at) - Date.parse(run.started_at)) / 1000) : null,
      run.simulated, run.measurement_status, run.cleanup?.board2, run.cleanup?.board3,
      ...metricKeys.map(key => run.metrics[key]), point.t_s, point.v, point.phase, run.tolerance_pct,
      ...(run.type === 'DIVIDER' ? run.components ?? [null, null] : [null, null]),
      ...(run.type === 'RC' ? run.components ?? [null, null] : [null, null]),
    ]);
  }
  res.writeHead(200, {
    'Content-Type': 'text/csv; charset=utf-8',
    'Content-Disposition': 'attachment; filename="circuitcheck-' + id + '.csv"',
  });
  res.end(rows.map(row => row.map(csvCell).join(',')).join('\r\n') + '\r\n');
}

const server = http.createServer(async (req, res) => {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; form-action 'none'");
  const hosts = ['127.0.0.1:' + httpPort, 'localhost:' + httpPort];
  if (!hosts.includes(req.headers.host)) return reply(res, 403, { error: 'Use the local dashboard URL' });

  const asset = assets.get(req.url);
  if (req.method === 'GET' && asset) {
    res.writeHead(200, { 'Content-Type': asset[1] + '; charset=utf-8' });
    return res.end(asset[0]);
  }
  if (req.method === 'GET' && req.url === '/api/state') return reply(res, 200, state());
  if (req.method === 'GET' && req.url === '/api/supply') return reply(res, 200, { hardware: Boolean(supplyHost) });
  const saved = /^\/api\/runs\/([A-Za-z0-9_.-]{1,79})(\/csv)?$/.exec(req.url);
  if (req.method === 'GET' && saved) {
    if (saved[2]) return download(res, saved[1]);
    const run = history.find(entry => String(entry.id) === saved[1]);
    return run ? reply(res, 200, run) : reply(res, 404, { error: 'Run not found' });
  }
  if (req.method !== 'POST' || !['/api/run', '/api/stop', '/api/supply'].includes(req.url)) {
    return reply(res, 404, { error: 'Page not found' });
  }
  if (!/^application\/json(?:;|$)/i.test(req.headers['content-type'] || '') ||
      (req.headers.origin && req.headers.origin !== 'http://' + req.headers.host)) {
    return reply(res, 415, { error: 'Use the dashboard to send commands' });
  }
  try {
    const value = await readRequest(req);
    if (!value || typeof value !== 'object') return reply(res, 400, { error: 'Invalid request body' });
    if (req.url === '/api/supply') {
      if (!supplyHost) return reply(res, 503, { error: 'Hardware supply is not configured' });
      const { command, owner, revision, cents } = value;
      const token = /^[a-f0-9]{32}$/;
      if (!['STATUS', 'SET', 'OFF'].includes(command) || !token.test(owner) ||
          (command !== 'STATUS' && !token.test(revision)) ||
          (command === 'SET' && (!Number.isInteger(cents) || cents < 10 || cents > 330))) {
        return reply(res, 400, { error: 'Invalid supply command' });
      }
      try {
        return reply(res, 200, await supplyExchange(command, owner,
          command === 'STATUS' ? '-' : revision, command === 'SET' ? cents : 0));
      } catch {
        return reply(res, 504, { error: 'Board 3 did not confirm the supply state' });
      }
    }
    if (commandInFlight) return reply(res, 409, { error: 'A dashboard command is in progress' });
    if (req.url === '/api/stop') {
      if (!active || active.id !== value.id) return reply(res, 409, { error: 'Run is no longer active' });
      const run = active;
      commandInFlight = true;
      commandRevision++;
      try {
        const status = await request('ABORT,' + run.id, 3);
        if (status.test_id !== run.id || status.current_test_id !== run.id || status.test_type !== run.type) {
          return reply(res, 409, { error: status.error_message || 'Controller rejected the stop' });
        }
        applyRecord(status);
        return reply(res, 202, { id: run.id });
      } catch {
        run.phase = 'Stop unconfirmed';
        run.message = 'The controller did not confirm the stop. Retry after reconnecting.';
        return reply(res, 504, { error: run.message });
      } finally {
        commandInFlight = false;
      }
    }
    if (active) return reply(res, 409, { error: 'A run is already active' });
    if (!runTypes.get(value.type)?.includes(value.fault)) {
      return reply(res, 400, { error: 'Choose a supported test and fault combination' });
    }
    const tolerance = value.tolerance_pct ?? null;
    if (tolerance !== null && !tolerances.has(tolerance)) {
      return reply(res, 400, { error: 'Choose a tolerance of 5%, 10%, 15%, or 20%' });
    }
    const drive = value.drive_cents ?? null;
    if (drive !== null && (!Number.isInteger(drive) || drive < 10 || drive > 330)) {
      return reply(res, 400, { error: 'Choose a drive voltage from 0.10 to 3.30 V.' });
    }
    if (drive !== null && !supplyHost) {
      return reply(res, 503, { error: 'Programmable test voltage requires the Board 3 supply configuration.' });
    }
    const components = value.components ?? null;
    const componentError = componentSettings.error(value.type, components);
    if (componentError) return reply(res, 400, { error: componentError });
    const connection = state();
    if (!connection.online || !connection.measurement || !connection.signal) {
      return reply(res, 503, { error: 'Wait until all three boards are online' });
    }
    if (pendingRun && (pendingRun.type !== value.type || pendingRun.fault !== value.fault ||
        pendingRun.drive_cents !== drive || pendingRun.tolerance_pct !== tolerance || !componentSettings.same(pendingRun.components, components))) {
      return reply(res, 409, { error: 'Retry the previous test with the same settings to resolve its start' });
    }
    pendingRun ??= { id: randomUUID(), type: value.type, fault: value.fault, tolerance_pct: tolerance, components, drive_cents: drive };
    commandInFlight = true;
    commandRevision++;
    try {
      const start = pendingRun;
      const fields = ['RUN', start.id, start.type, start.fault];
      if (start.components) fields.push(start.tolerance_pct ?? 0, ...start.components);
      else if (start.tolerance_pct !== null) fields.push(start.tolerance_pct);
      if (start.drive_cents !== null) fields.push('V' + start.drive_cents);
      const status = await request(fields.join(','), 3);
      if (status.request_id !== start.id || !idPattern.test(status.test_id || '') ||
          status.current_test_id !== status.test_id || status.test_type !== start.type ||
          !componentSettings.same(start.components, status.components) || start.drive_cents !== (status.drive_cents ?? null)) {
        pendingRun = null;
        return reply(res, 409, { error: status.error_message || 'Controller rejected the start' });
      }
      pendingRun = null;
      active = newRun(status.test_id, start.type, start.fault, start.tolerance_pct, start.components, start.drive_cents);
      applyRecord(status);
      return reply(res, 202, { id: status.test_id });
    } catch {
      return reply(res, 504, { error: 'Start unconfirmed. Retry with the same test settings.' });
    } finally {
      commandInFlight = false;
    }
  } catch (error) {
    console.error(error.message);
    if (!res.destroyed) return reply(res, 500, { error: 'Dashboard request failed' });
  }
});

server.on('error', error => {
  console.error('HTTP:', error.message);
  process.exit(1);
});

async function pollLoop() {
  if (closing) return;
  if (!commandInFlight) await poll();
  if (!closing) setTimeout(pollLoop, 500).unref();
}
pollLoop();
server.listen(httpPort, '127.0.0.1', () => {
  console.log('CircuitCheck Pro: http://127.0.0.1:' + httpPort + ' → ' + controller + ':' + udpPort);
});

async function shutdown() {
  if (closing) return;
  closing = true;
  server.close();
  if (active && !active.verdict && active.phase !== 'Save error') {
    try { await request('ABORT,' + active.id); } catch { /* Controller owns hardware timeouts. */ }
  }
  process.exit(0);
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
