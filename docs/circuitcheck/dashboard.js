'use strict';

const el = id => document.getElementById(id);

function showSetup() {
  const type = el('test').value;
  const info = setup[type];
  el('setup-heading').textContent = 'Wiring guide · ' + info.title;
  el('setup-purpose').textContent = info.purpose;
  el('wiring-diagram').innerHTML = wiringDiagram(type);
  el('setup-details').replaceChildren(...[
    ['Example components', info.parts], ['Connections', info.wiring],
    ['Station defaults', info.expected], ['Formula', info.formula],
    ['Board 2 ADC wiring (repository pin map)', 'HAT 19/21/23/24 → MCP3208 DIN 11 / DOUT 12 / CLK 13 / CS 10. HAT pin 6 → ADC grounds 9 and 14. Nominal 3.3 V (HAT pin 1 or 17) → VDD 16 and VREF 15. Verify the physical assembly.'],
    ['Verify with the station owners', info.verify],
  ].map(([label, value]) => {
    const box = document.createElement('div');
    const term = document.createElement('dt');
    const definition = document.createElement('dd');
    term.textContent = label;
    definition.textContent = value;
    box.append(term, definition);
    return box;
  }));
}

const format = value => value.toLocaleString(undefined, { maximumFractionDigits: 4 });
const words = value => String(value || 'unknown').replaceAll('_', ' ');

function table(columns, rows) {
  const element = document.createElement('table');
  const head = element.createTHead().insertRow();
  for (const label of columns) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = label;
    head.append(cell);
  }
  const body = element.createTBody();
  for (const row of rows) {
    const cells = body.insertRow();
    for (const value of row) cells.insertCell().textContent = value;
  }
  return element;
}

function showSystem() {
  const warnings = [];
  if (!current.online) warnings.push('Check the controller service on Board 1 (UDP 35100).');
  if (current.measurement === false) warnings.push('Board 2 offline. Check power, Wi-Fi, and the measurement service.');
  if (current.signal === false) warnings.push('Board 3 offline. Check power, Wi-Fi, controller IP settings, and the stimulus service.');
  if (current.start_pending) warnings.push('Start reply unconfirmed. Retry the same setup to recover the original request.');
  const description = [current.controller_state && 'Controller: ' + words(current.controller_state),
    current.progress && 'Progress: ' + words(current.progress),
    'Selected: ' + tests[el('test').value][0], ...warnings].filter(Boolean).join(' · ');
  if (el('system-status').textContent !== description) el('system-status').textContent = description;
  const rows = [2, 3].flatMap(number => {
    const stats = current.network_latency_ms?.['board' + number];
    return stats && Number.isFinite(stats.last)
      ? [['Board ' + number, ...['last', 'average', 'minimum', 'maximum'].map(key =>
        Number.isFinite(stats[key]) ? format(stats[key]) : '—')]] : [];
  });
  el('latency').replaceChildren(...(rows.length ? [table(
    ['Round trip', 'Last (ms)', 'Average (ms)', 'Min (ms)', 'Max (ms)'], rows)] : []));
}

function showEngineering(run) {
  const rows = run ? comparisonRows(run) : [];
  const percent = run?.tolerance_pct;
  const comparisons = rows.map(([name, measured, expected, stationLimit, unit]) => {
    const limit = percent ? Math.abs(expected) * percent / 100 : stationLimit;
    const low = expected - limit;
    const high = expected + limit;
    const within = Math.abs(measured - expected) <= limit + 1e-9;
    return { name, measured, expected, unit, low, high, within };
  });
  const withinCount = comparisons.filter(row => row.within).length;
  const summary = comparisons.length
    ? `${withinCount} of ${comparisons.length} shown measurements within ${percent ? `±${percent}%` : 'the station default range'}.`
    : 'Comparison appears when a run reports measured and expected values.';
  if (el('tolerance-status').textContent !== summary) el('tolerance-status').textContent = summary;

  el('comparison').replaceChildren(...(rows.length ? [table(
    ['Measurement', 'Measured', 'Expected', 'Absolute error', 'Relative error', 'Selected range', 'Comparison'],
    comparisons.map(({ name, measured, expected, unit, low, high, within }) => [
      name, format(measured) + ' ' + unit, format(expected) + ' ' + unit,
      format(Math.abs(measured - expected)) + (unit === '%' ? ' pp' : ' ' + unit),
      expected ? format(100 * Math.abs((measured - expected) / expected)) + '%' : '—',
      format(low) + '–' + format(high) + ' ' + unit,
      within ? 'Within range' : 'Outside range',
    ]))] : []));
  el('divider-range').replaceChildren();
  if (run?.type === 'DIVIDER' && Number.isFinite(run.metrics?.voltage_v) && comparisons.length) {
    const { measured: value, low, high } = comparisons[0];
    const min = Math.min(low, value) - .03, max = Math.max(high, value) + .03;
    const x = v => 32 + 456 * (v - min) / (max - min);
    const caption = 'Measured ' + format(value) + ' V. Selected range ' + format(low) + '–' + format(high) + ' V.';
    const box = el('divider-range');
    // Position attributes are computed from finite numbers; caption uses textContent.
    box.innerHTML = `<svg viewBox="0 0 520 42" role="img"><path d="M32 22H488" stroke="#cbd7e7" stroke-width="2"/><rect x="${x(low)}" y="14" width="${x(high)-x(low)}" height="16" rx="4" fill="#c1e8db"/><circle cx="${x(value)}" cy="22" r="7" fill="#2758cf"/></svg>`;
    box.firstElementChild.setAttribute('aria-label', caption);
    const label = document.createElement('p');
    label.textContent = caption;
    box.append(label);
  }
  const advice = run ? troubleshooting(run) : '';
  const outside = run?.verdict === 'FAIL' ? comparisons.filter(row => !row.within).map(row => row.name) : [];
  el('diagnosis').hidden = !advice;
  el('advice').textContent = (outside.length ? outside.join(' and ') + ' outside the run’s tolerance. ' : '') + advice;
  el('retest').disabled = Boolean(current.active || current.start_pending);
  const duration = run && ((run.completed_at ? Date.parse(run.completed_at) : Date.now()) - Date.parse(run.started_at)) / 1000;
  const cleanup = run?.cleanup;
  const period = run?.metrics?.frequency_hz > 0 ? format(1000 / run.metrics.frequency_hz) + ' ms period' : '';
  const source = run?.simulated === true ? 'Simulation' : run?.simulated === false ? 'Hardware' : '';
  const parts = run?.components;
  const componentSummary = parts && (run.type === 'DIVIDER'
    ? `${format(parts[0] / 1000)} kΩ top · ${format(parts[1] / 1000)} kΩ bottom`
    : `${format(parts[0] / 1000)} kΩ · ${format(parts[1] / 1000)} µF`);
  el('run-meta').textContent = [source, run?.drive_cents && `${(run.drive_cents / 100).toFixed(2)} V drive`, componentSummary, percent && `±${percent}% tolerance`, Number.isFinite(duration) && duration >= 0 && duration.toFixed(1) + ' s observed',
    period, ...(cleanup ? [2, 3].map(n => 'Board ' + n + ' cleanup: ' + words(cleanup['board' + n])) : [])]
    .filter(Boolean).join(' · ');
}

const tests = {
  DIVIDER: ['Resistor divider', 'Compare the measured divider voltage with the expected value.', ['NONE', 'NO_SIGNAL']],
  RC: ['RC charge and discharge', 'Measure both time constants and review the voltage curve.', ['NONE', 'NO_SIGNAL']],
  PWM: ['PWM verification', 'Measure frequency, duty cycle, and jitter at the measurement station.', ['NONE', 'WRONG_FREQ', 'NO_SIGNAL']],
};
const faults = { NONE: 'None', WRONG_VALUE: 'Wrong component value', WRONG_FREQ: 'Wrong frequency', NO_SIGNAL: 'No signal' };
const metrics = {
  voltage_v: ['Measured voltage', 'V'], expected_voltage_v: ['Expected voltage', 'V'],
  charge_tau_s: ['Charge τ', 's'], discharge_tau_s: ['Discharge τ', 's'], expected_tau_s: ['Expected τ', 's'],
  frequency_hz: ['Frequency', 'Hz'], expected_frequency_hz: ['Expected frequency', 'Hz'],
  jitter_ms: ['Sampling jitter', 'ms'], duty_cycle_pct: ['Duty cycle', '%'], light_v: ['Light sensor voltage', 'V'],
  expected_duty_cycle_pct: ['Expected duty cycle', '%'],
  sample_interval_min_ms: ['Min sample interval', 'ms'],
  sample_interval_mean_ms: ['Mean sample interval', 'ms'],
  sample_interval_max_ms: ['Max sample interval', 'ms'],
  sample_interval_count: ['Sample intervals', ''],
  measured_tau_s: ['Measured τ', 's'], min_v: ['Minimum', 'V'], max_v: ['Maximum', 'V'],
  peak_v: ['Peak', 'V'], final_v: ['Final', 'V'], cycles: ['Cycles', ''],
};
const phases = { prepare: '#7c8a9d', charge: '#2758cf', discharge: '#0c897b' };
let current = {};
let selected = null;
let sending = false;
let lastHistory = '';
let frame = 0;

function componentInputs(type = el('test').value) {
  return (componentSettings.inputIds[type] || []).map(el);
}

function readComponents() {
  const texts = componentInputs().map(input => input.value.trim());
  return texts.some(Boolean) ? texts.map(text => componentSettings.fromInput(text)) : null;
}

function setComponents(type, values) {
  componentInputs(type).forEach((input, i) => { input.value = values ? values[i] / 1000 : ''; });
  showComponentPreview();
}

function testDriveCents() {
  if (!el('test-programmable-drive').checked) return null;
  return Math.round(Number(el('supply-set').textContent) * 100);
}

function showComponentPreview(report = false) {
  const type = el('test').value;
  const inputs = componentInputs(type);
  const values = readComponents();
  const drive = testDriveCents();
  const driveNote = el('test-drive-note');
  driveNote.hidden = drive === null;
  if (drive !== null) {
    driveNote.textContent = `Board 3 target ${(drive / 100).toFixed(2)} V. Turn off manual output and confirm the filtered output is routed to this test.`;
  }
  const problem = componentSettings.error(type, values);
  const error = el('component-error');
  if (report || error.textContent) {
    error.textContent = problem;
    const invalid = inputs.filter((input, i) => problem && (values?.[i] === null || values.every(Number.isInteger)));
    for (const input of inputs) {
      if (invalid.includes(input)) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
    }
  }
  const preview = el('component-preview');
  preview.hidden = (!values && !(drive && type === 'DIVIDER')) || Boolean(problem);
  if (!preview.hidden) {
    const [first, second] = values || [10000, 10000];
    const percent = Number(el('test-tolerance').value);
    const divider = type === 'DIVIDER';
    const volts = drive === null ? 3.3 : drive / 100;
    const expected = divider ? volts * second / (first + second) : first * second / 1e9;
    const limit = percent ? expected * percent / 100 : divider ? 0.1 : expected * .25;
    const unit = divider ? 'V' : 's';
    const range = `${format(expected - limit)}–${format(expected + limit)} ${unit}`;
    preview.textContent = divider
      ? `${values ? 'Expected' : 'Nominal 10 kΩ / 10 kΩ'} midpoint at ${volts.toFixed(2)} V drive · ${format(expected)} V. Range ${range}.`
      : `Expected charge and discharge τ · ${format(expected)} s. Range ${range}.`;
  }
  return problem;
}

function configure() {
  const type = el('test').value;
  const [, description, options] = tests[type];
  el('test-description').textContent = description;
  el('fault').replaceChildren(...options.map(fault => new Option(faults[fault], fault)));
  el('verified').checked = false;
  el('divider-components').hidden = type !== 'DIVIDER';
  el('rc-components').hidden = type !== 'RC';
  el('component-hint').hidden = type === 'PWM';
  el('component-error').textContent = '';
  document.querySelectorAll('.component-fields input').forEach(input => input.removeAttribute('aria-invalid'));
  showComponentPreview();
  showSetup();
  connectivity();
  showSystem();
}

function badge(id, label, tone = '') {
  el(id).textContent = label;
  el(id).className = ('badge ' + tone).trim();
}

function connectivity() {
  badge('connection', current.online ? 'Controller connected' : 'Controller unreachable', current.online ? 'good' : 'bad');
  [current.online ?? false, current.measurement, current.signal].forEach((online, index) => {
    badge('board' + (index + 1), online == null ? 'Unknown' : online ? 'Online' : 'Offline',
      online == null ? '' : online ? 'good' : 'bad');
  });
  const active = Boolean(current.active);
  const ready = current.online && current.measurement && current.signal;
  const retry = current.start_pending;
  if (retry && !active && el('test').value !== retry.type) {
    el('test').value = retry.type;
    configure();
  }
  if (retry) {
    el('fault').value = retry.fault;
    el('test-tolerance').value = retry.tolerance_pct ?? '';
    el('test-programmable-drive').checked = retry.drive_cents != null;
    if (retry.drive_cents != null) document.dispatchEvent(new CustomEvent('restore-supply', {detail: retry.drive_cents}));
    if (!componentSettings.same(retry.components, readComponents())) setComponents(retry.type, retry.components);
    else showComponentPreview();
  }
  el('start').disabled = !ready || active || sending || (!retry && !el('verified').checked);
  el('start').textContent = retry ? 'Retry start' : 'Run test';
  el('verified').disabled = active || sending || Boolean(retry);
  el('start').title = ready ? '' : 'Wait until all three boards are online';
  el('stop').disabled = !active || current.active.phase === 'Stopping' || sending;
  el('stop').textContent = current.active?.phase === 'Stop unconfirmed' ? 'Retry stop' : 'Stop test';
  el('test').disabled = el('fault').disabled = el('test-tolerance').disabled = active || sending || Boolean(retry);
  el('test-programmable-drive').disabled = active || sending || Boolean(retry);
  for (const input of componentInputs()) input.disabled = active || sending || Boolean(retry);
}

function runView() {
  return selected || current.active || current.latest;
}

function showResult() {
  const run = runView();
  const outcome = run?.verdict || run?.phase || 'Idle';
  el('result').textContent = outcome;
  el('result').className = 'outcome ' +
    (outcome === 'PASS' ? 'good' : ['FAIL', 'ERROR'].includes(outcome) ? 'bad' : '');
  el('run-id').textContent = run ? '#' + run.id + (selected ? ' · Saved run' : '') : '';
  const details = [];
  if (run?.simulated === true) details.push('Simulated measurement');
  if (run?.verdict === 'ERROR' && run.measurement_status) details.push('Measurement: ' + run.measurement_status);
  for (const n of [2, 3]) {
    if (run?.cleanup?.['board' + n] === 'unconfirmed') details.push('Board ' + n + ' stop unconfirmed');
  }
  if (run?.fault_class) details.push('Detected fault: ' + (faults[run.fault_class] || run.fault_class));
  if (run?.message) details.push(run.message);
  el('classification').textContent = details.join(' · ') || (run ? tests[run.type][0] : 'Awaiting a test.');
  el('metrics').replaceChildren(...Object.entries(metrics).filter(([key]) => Number.isFinite(run?.metrics?.[key]))
    .map(([key, [label, unit]]) => {
      const cell = document.createElement('div');
      const name = document.createElement('dt');
      const value = document.createElement('dd');
      name.textContent = label;
      value.textContent = run.metrics[key].toLocaleString(undefined, { maximumFractionDigits: 4 }) + (unit ? ' ' + unit : '');
      cell.append(name, value);
      return cell;
    }));
  el('show-current').hidden = !selected;
  showEngineering(run);
  drawGraph();
}

function drawGraph() {
  const run = runView();
  const points = run?.samples || [];
  const canvas = el('graph');
  canvas.hidden = !points.length;
  el('graph-empty').hidden = Boolean(points.length);
  el('graph-empty').textContent = run?.verdict
    ? 'No voltage samples were received for this run.'
    : 'The trace appears when the measurement result includes voltage samples.';
  el('phases').hidden = !points.some(p => p.phase);
  el('sample-count').textContent = points.length ? points.length + ' samples' : '';
  if (!points.length) return;

  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  const left = 53, right = width - 18, top = 22, bottom = height - 44;
  const tMax = Math.max(.01, points.at(-1).t_s);
  const vMax = Math.max(3.3, ...points.map(p => p.v));
  const vMin = Math.min(0, ...points.map(p => p.v));
  const x = t => left + t / tMax * (right - left);
  const y = v => bottom - (v - vMin) / (vMax - vMin) * (bottom - top);

  ctx.font = '12px system-ui';
  ctx.fillStyle = '#51627b';
  ctx.fillText('Volts', 7, 12);
  for (let i = 0; i <= 4; i++) {
    const volts = vMin + (vMax - vMin) * i / 4;
    ctx.strokeStyle = '#dce5f1';
    ctx.beginPath();
    ctx.moveTo(left, y(volts));
    ctx.lineTo(right, y(volts));
    ctx.stroke();
    ctx.fillText(volts.toFixed(2), 7, y(volts) + 4);
    const time = tMax * i / 4;
    ctx.textAlign = ['left', 'center', 'center', 'center', 'right'][i];
    ctx.fillText(time.toFixed(2), x(time), bottom + 17);
    ctx.textAlign = 'left';
  }
  ctx.textAlign = 'center';
  ctx.fillText('Elapsed time (s)', (left + right) / 2, height - 5);
  ctx.lineWidth = 2;
  for (let i = 0; i < points.length; i++) {
    const a = points[Math.max(i - 1, 0)], b = points[i];
    ctx.strokeStyle = ctx.fillStyle = phases[b.phase] || '#2758cf';
    ctx.beginPath();
    if (a.phase === b.phase && i > 0) {
      ctx.moveTo(x(a.t_s), y(a.v));
      ctx.lineTo(x(b.t_s), y(b.v));
      ctx.stroke();
    } else {
      ctx.arc(x(b.t_s), y(b.v), 2.3, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

async function json(url, options = {}) {
  const response = await fetch(url, { ...options, signal: AbortSignal.timeout(3500) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed');
  return data;
}

function showHistory() {
  const runs = current.history || [];
  el('no-history').hidden = Boolean(runs.length);
  el('history-table').hidden = !runs.length;
  const version = runs.map(run => run.id).join(',');
  if (lastHistory === version) return;
  lastHistory = version;
  el('history-body').replaceChildren(...runs.map(run => {
    const row = document.createElement('tr');
    for (const value of [
      new Date(run.completed_at).toLocaleString(), tests[run.type][0], run.verdict,
      run.simulated === true ? 'Simulation' : run.simulated === false ? 'Hardware' : '—',
      faults[run.fault_class] || run.fault_class || '—',
    ]) row.insertCell().textContent = value;
    const report = row.insertCell();
    const view = document.createElement('button');
    view.textContent = 'View';
    view.setAttribute('aria-label', 'View run ' + run.id);
    view.addEventListener('click', async () => {
      try {
        selected = await json('/api/runs/' + run.id);
        showResult();
        el('result-heading').scrollIntoView({ block: 'center' });
      } catch (error) {
        el('feedback').textContent = error.message;
      }
    });
    const csv = document.createElement('a');
    csv.textContent = 'CSV';
    csv.href = '/api/runs/' + run.id + '/csv';
    csv.setAttribute('aria-label', 'Download CSV for run ' + run.id);
    report.append(view, csv);
    return row;
  }));
}

async function refresh() {
  const ticket = ++frame;
  try {
    const updated = await json('/api/state');
    if (ticket !== frame) return;
    current = updated;
    connectivity();
    showSystem();
    showHistory();
    showResult();
  } catch {
    if (ticket !== frame) return;
    badge('connection', 'Dashboard disconnected', 'bad');
    for (const id of ['board1', 'board2', 'board3']) badge(id, 'Unknown');
    el('start').disabled = el('stop').disabled = true;
    el('system-status').textContent = 'Check the SSH tunnel and dashboard service. Displayed results may be stale.';
  }
}

async function post(url, body) {
  sending = true;
  connectivity();
  el('feedback').textContent = '';
  try {
    await json(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    selected = null;
    if (url === '/api/run') el('verified').checked = false;
  } catch (error) {
    el('feedback').textContent = error.message;
  } finally {
    sending = false;
    await refresh();
  }
}

el('verified').addEventListener('change', connectivity);
el('fault').addEventListener('change', () => {
  el('verified').checked = false;
  connectivity();
});
el('retest').addEventListener('click', () => {
  const run = runView();
  if (!run || current.active || current.start_pending) return;
  el('test').value = run.type;
  configure();
  if (tests[run.type][2].includes(run.fault)) el('fault').value = run.fault;
  el('test-tolerance').value = run.tolerance_pct ?? '';
  el('test-programmable-drive').checked = run.drive_cents != null;
  if (run.drive_cents != null) document.dispatchEvent(new CustomEvent('restore-supply', {detail: run.drive_cents}));
  setComponents(run.type, run.components);
  el('setup').scrollIntoView();
  el('setup-heading').setAttribute('tabindex', '-1');
  el('setup-heading').focus({ preventScroll: true });
});
el('test').addEventListener('change', configure);
el('test-programmable-drive').addEventListener('change', () => {
  el('verified').checked = false;
  showComponentPreview();
  connectivity();
});
el('test-tolerance').addEventListener('change', () => showComponentPreview());
for (const input of document.querySelectorAll('.component-fields input')) {
  input.addEventListener('input', () => {
    showComponentPreview();
    el('verified').checked = false;
    connectivity();
  });
  input.addEventListener('blur', () => {
    if (input.value.trim() && componentSettings.fromInput(input.value) === null) showComponentPreview(true);
  });
}
el('start').addEventListener('click', () => {
  if (showComponentPreview(true)) {
    componentInputs().find(input => input.hasAttribute('aria-invalid'))?.focus();
    return;
  }
  post('/api/run', {
    type: el('test').value, fault: el('fault').value,
    tolerance_pct: Number(el('test-tolerance').value) || null,
    components: readComponents(),
    drive_cents: current.start_pending?.drive_cents ?? testDriveCents(),
  });
});
el('stop').addEventListener('click', () => post('/api/stop', { id: current.active?.id }));
el('show-current').addEventListener('click', () => { selected = null; showResult(); });
window.addEventListener('resize', drawGraph);
configure();
refresh();
setInterval(refresh, 1000);

function setupPowerSupply() {
  const minimum = 10;
  const maximum = 330;
  const target = el('supply-target');
  const coarse = el('supply-coarse');
  const fine = el('supply-fine');
  const toggle = el('supply-output');
  const error = el('supply-error');
  let setpoint = 165;
  let enabled = false;
  let output = 0;
  let reference = 0;
  let lastUpdate = performance.now();
  let animation = 0;
  let hardware = false;
  let state = null;
  let requested = false;
  let pending = false;
  let renewedAt = 0;
  const owner = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
  const link = el('supply-link-status');

  async function syncHardware() {
    if (!hardware || pending) return;
    const command = !state ? 'STATUS'
      : requested && (!state.owned || state.cents !== setpoint || Date.now() - renewedAt >= 1500) ? 'SET'
      : !requested && state.owned && !state.failed ? 'OFF'
      : !requested || state.failed ? 'STATUS' : null;
    if (!command) return;
    pending = true;
    try {
      state = await json('/api/supply', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command, owner, revision: state?.revision, cents: setpoint }),
      });
      if (state.error || state.failed) {
        requested = false;
        link.textContent = state.error || 'PWM shutdown failed. Verify the output locally.';
      } else if (command === 'SET') {
        renewedAt = Date.now();
        link.textContent = 'Board 3 confirmed the PWM setting.';
      } else if (state.test_owned) {
        link.textContent = 'The running test controls the output.';
      } else if (state.enabled && !state.owned) {
        link.textContent = 'Another tab controls the output.';
      } else {
        link.textContent = 'Board 3 is ready.';
      }
    } catch (error) {
      requested = false;
      state = null;
      link.textContent = error.message;
    } finally {
      pending = false;
      render();
    }
  }

  function advanceOutput(now) {
    // Unloaded 1 kΩ × 10 µF filter, using the PWM period average as its input.
    output = reference + (output - reference) * Math.exp(-(now - lastUpdate) / 10);
    lastUpdate = now;
  }

  function drawOutput(now) {
    advanceOutput(now);
    el('supply-volts').textContent = (output / 100).toFixed(2);
    if (Math.abs(output - reference) >= 0.01) {
      animation = requestAnimationFrame(drawOutput);
    } else {
      output = reference;
      el('supply-volts').textContent = (output / 100).toFixed(2);
      animation = 0;
    }
  }

  function render() {
    const volts = (setpoint / 100).toFixed(2);
    const applied = enabled ? setpoint : 0;
    if (!hardware && reference !== applied) {
      advanceOutput(performance.now());
      reference = applied;
      if (!animation) animation = requestAnimationFrame(drawOutput);
    }
    const display = el('supply-set');
    if (display.textContent !== volts) {
      display.textContent = volts;
      showComponentPreview();
      if (testDriveCents() !== null && !current.start_pending && el('verified').checked) {
        el('verified').checked = false;
        connectivity();
      }
    }
    const confirmed = hardware ? (state?.failed ? undefined : state?.cents) : applied;
    el('supply-duty').textContent = confirmed == null ? '—' : (confirmed / maximum * 100).toFixed(1);
    if (hardware) {
      el('supply-volts').textContent = confirmed == null ? '—' : (confirmed / 100).toFixed(2);
      toggle.disabled = !state || state.failed || (state.enabled && !state.owned && !requested);
    }
    const on = hardware ? state?.enabled : enabled;
    el('supply-state').textContent = hardware && (!state || state.failed) ? '—' : on ? 'ON' : 'OFF';
    toggle.setAttribute('aria-pressed', String(Boolean(on)));
    coarse.value = fine.value = volts;
    for (const input of [coarse, fine]) input.setAttribute('aria-valuetext', volts + ' volts');
    const angle = (setpoint - minimum) / (maximum - minimum) * 270 - 135;
    coarse.parentElement.style.setProperty('--dial-angle', angle + 'deg');
    fine.parentElement.style.setProperty('--dial-angle', (setpoint % 10) * 36 + 'deg');
  }

  function update(value, syncTarget = true) {
    setpoint = Math.min(maximum, Math.max(minimum, Math.round(value)));
    if (syncTarget) target.value = (setpoint / 100).toFixed(2);
    target.removeAttribute('aria-invalid');
    error.textContent = '';
    render();
  }

  function readTarget(reportError) {
    if (target.validity.valid) {
      update(target.valueAsNumber * 100, reportError);
      return true;
    }
    if (reportError) {
      target.setAttribute('aria-invalid', 'true');
      error.textContent = 'Enter 0.10–3.30 V in steps of 0.01 V.';
    }
    return false;
  }

  document.addEventListener('restore-supply', event => {
    if (event.detail !== setpoint) update(event.detail);
  });
  target.addEventListener('input', () => readTarget(false));
  target.addEventListener('blur', () => readTarget(true));
  target.addEventListener('keydown', event => {
    if (event.key === 'Enter') readTarget(true);
  });
  toggle.addEventListener('click', () => {
    if (hardware) {
      if (!requested && !state?.owned && !readTarget(true)) { target.focus(); return; }
      requested = !(requested || state?.owned);
      syncHardware();
      return;
    }
    if (!enabled && !readTarget(true)) { target.focus(); return; }
    enabled = !enabled;
    render();
  });
  for (const input of [coarse, fine]) {
    input.addEventListener('input', () => update(input.valueAsNumber * 100));
    const dial = input.parentElement;
    let drag = null;
    function pointerAngle(event) {
      const bounds = dial.getBoundingClientRect();
      const x = event.clientX - bounds.left - bounds.width / 2;
      const y = event.clientY - bounds.top - bounds.height / 2;
      if (Math.hypot(x, y) < bounds.width * .15) return null;
      return Math.atan2(x, -y) * 180 / Math.PI;
    }
    dial.addEventListener('pointerdown', event => {
      if (event.button !== 0 || drag) return;
      event.preventDefault();
      input.focus();
      dial.setPointerCapture(event.pointerId);
      drag = { id: event.pointerId, angle: pointerAngle(event), value: setpoint };
    });
    dial.addEventListener('pointermove', event => {
      if (drag?.id !== event.pointerId) return;
      const angle = pointerAngle(event);
      if (angle !== null && drag.angle !== null) {
        const turn = (angle - drag.angle + 540) % 360 - 180;
        const centsPerDegree = input === coarse ? (maximum - minimum) / 270 : 1 / 36;
        const step = input === coarse ? 10 : 1;
        drag.value = Math.min(maximum, Math.max(minimum, drag.value + turn * centsPerDegree));
        if (drag.value === minimum || drag.value === maximum) update(drag.value);
        else if (Math.abs(drag.value - setpoint) >= step) {
          update(setpoint + Math.trunc((drag.value - setpoint) / step) * step);
        }
      }
      drag.angle = angle;
    });
    dial.addEventListener('lostpointercapture', () => { drag = null; });
  }
  coarse.addEventListener('keydown', event => {
    const direction = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[event.key];
    if (!direction) return;
    event.preventDefault();
    update(setpoint + direction * 10);
  });
  render();
  json('/api/supply').then(config => {
    hardware = config.hardware;
    el('supply-mode').textContent = hardware ? 'Board 3' : 'Simulation';
    if (hardware) {
      el('supply-output-label').textContent = 'Applied target';
      el('supply-toggle-label').textContent = 'Hardware output';
      el('supply-note').textContent = 'Drag around either knob. Output voltage is estimated from PWM duty. Measure the filtered node to confirm it.';
      syncHardware();
      setInterval(syncHardware, 250);
    } else {
      toggle.disabled = false;
    }
    render();
  }).catch(() => {
    el('supply-mode').textContent = 'Unavailable';
    link.textContent = 'Could not load the supply configuration.';
  });
}

setupPowerSupply();
