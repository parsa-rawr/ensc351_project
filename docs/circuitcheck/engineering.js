'use strict';

const setup = {
  DIVIDER: {
    title: 'Resistor divider',
    purpose: 'A pair of resistors reduces the input voltage. Board 2 checks whether the settled midpoint is inside the expected range.',
    parts: 'Two 10 kΩ resistors, MCP3208, breadboard and jumpers.',
    wiring: 'Board 3 drive → 10 kΩ → midpoint → 10 kΩ → ground. Midpoint → Board 2 MCP3208 CH0 (DIP pin 1). Share the grounds.',
    expected: 'At a nominal 3.3 V drive, expect 1.65 V. Board 2 checks all 32 settled samples against ±0.10 V (1.55–1.75 V).',
    formula: 'Vout = Vin × Rbottom / (Rtop + Rbottom)',
    verify: 'Confirm the physical Board 3 drive pin and actual HIGH voltage with Yama. Check the resistor values and ground continuity with power off.',
  },
  RC: {
    title: 'RC charge and discharge',
    purpose: 'A capacitor charges and discharges through a resistor. Board 2 estimates both time constants and checks the final voltages.',
    parts: '50 kΩ series resistance (five 10 kΩ resistors in series), 10 µF capacitor, MCP3208, breadboard and jumpers.',
    wiring: 'Board 3 drive → series resistance → capacitor node. Capacitor node → Board 2 MCP3208 CH2 (DIP pin 3). Capacitor returns to common ground.',
    expected: 'Nominal τ = 0.50 s. Board 2 defaults to ±25% (0.375–0.625 s). The controller document proposes ±20% and 3 s phases, while Board 2 documents 3.5 s phases. Confirm the deployed profile with both owners.',
    formula: 'τ = R × C · Charge reaches 63.2% of the step at τ, discharge falls to 36.8%.',
    verify: 'Confirm the Board 3 drive pin, voltage, phase durations and discharged baseline. Confirm capacitor polarity if polarized.',
  },
  PWM: {
    title: 'Optical PWM',
    purpose: 'Board 3 pulses an LED. Board 2 measures the light sensor signal for frequency, duty cycle, and sample timing.',
    parts: 'LED and series resistor, Assignment 2 analog light sensor, MCP3208 and jumpers. Confirm the actual emitter resistor and sensor supply before wiring.',
    wiring: 'Board 3 PWM output → series resistor and LED → Board 3 ground. Light from the LED reaches the sensor. Sensor analog out → Board 2 MCP3208 CH1 (DIP pin 2). Use the sensor reference ground for Board 2.',
    expected: 'Board 2 defaults to 20 Hz (18–22 Hz), 50% duty (40–60%), and a 0.10 V hysteresis band around the configured threshold.',
    formula: 'Period = 1 / frequency · Duty cycle = active time / period × 100%',
    verify: 'Confirm the Board 3 PWM pin, LED resistor, sensor supply and output polarity. Check that the bright and dark readings straddle the configured hysteresis limits.',
  },
};

function comparisonRows(run) {
  const m = run.metrics || {};
  const entries = run.type === 'DIVIDER' ? [
    ['Mean voltage', m.voltage_v, m.expected_voltage_v, .10, 'V'],
    ['Minimum voltage', m.min_v, m.expected_voltage_v, .10, 'V'],
    ['Maximum voltage', m.max_v, m.expected_voltage_v, .10, 'V'],
  ] : run.type === 'RC' ? [
    ['Charge τ', m.charge_tau_s ?? m.measured_tau_s, m.expected_tau_s, m.expected_tau_s * .25, 's'],
    ['Discharge τ', m.discharge_tau_s, m.expected_tau_s, m.expected_tau_s * .25, 's'],
  ] : [
    ['Frequency', m.frequency_hz, m.expected_frequency_hz, m.expected_frequency_hz * .10, 'Hz'],
    ['Duty cycle', m.duty_cycle_pct, m.expected_duty_cycle_pct, 10, '%'],
  ];
  return entries.filter(([, measured, expected]) => Number.isFinite(measured) && Number.isFinite(expected));
}

function troubleshooting(run) {
  if (Object.values(run.cleanup || {}).includes('unconfirmed')) {
    return 'A station did not confirm shutdown. Verify the stimulus is safely off on Board 3 before touching the circuit or retesting. Check station power, Wi-Fi, and the controller log.';
  }
  if (run.verdict === 'ERROR') {
    return 'The controller reported an execution error. Check the station logs, UDP connectivity and ADC access. A circuit diagnosis requires a valid measurement.';
  }
  if (run.verdict !== 'FAIL') return '';
  if (run.simulated === true) return 'This result came from simulation. Review the configured simulated fault before using these results for the circuit.';
  if (/no_signal|signal_missing/i.test(run.fault_class || '')) {
    return 'Board 2 detected no usable signal. Check the stimulus output and ADC channel. For optical PWM, align the LED and sensor and check the light threshold. Power off before moving wires.';
  }
  if (run.type === 'DIVIDER') {
    return 'Check the measured drive voltage, resistor ratio and midpoint connection to CH0. A low midpoint can come from low drive voltage, a larger top resistor or a smaller bottom resistor. Power off before checking resistors.';
  }
  if (run.type === 'RC') {
    return 'Compare charge and discharge τ and the high and low endpoints. A large τ can come from a larger R or C. Verify component values, capacitor polarity, CH2 wiring and phase timing before retesting.';
  }
  return 'Compare measured frequency, period and duty cycle with the stimulus settings. Check optical alignment and sensor polarity if edge detection is unreliable.';
}

function wiringDiagram(type) {
  const divider = type === 'DIVIDER';
  const rc = type === 'RC';
  const node = divider ? 'Midpoint' : 'Capacitor node';
  const channel = divider ? 'CH0 · pin 1' : 'CH2 · pin 3';
  // All markup and labels below come from the local, fixed setup definitions.
  const diagram = divider || rc
    ? `<path d="M60 35h55m95 0h70m0 0h155M280 35v40m0 32v25m-20 0h40m-35 6h30m-24 6h18"/>
       <rect x="115" y="24" width="95" height="22" rx="4"/>
       ${divider ? '<rect x="264" y="75" width="32" height="32" rx="4"/>' :
       '<path d="M260 81h40m-40 9h40m-20-15v6m0 9v17"/>'}
       <circle cx="280" cy="35" r="4"/>
       <text x="60" y="20">Board 3 drive</text><text x="162" y="18" text-anchor="middle">${divider ? '10 kΩ' : '50 kΩ'}</text>
       <text x="280" y="20" text-anchor="middle">${node}</text>
       <text x="435" y="23" text-anchor="end">Board 2 ${channel}</text>
       <text x="309" y="95">${divider ? '10 kΩ' : '10 µF'}</text><text x="305" y="145">Common ground</text>`
    : `<path d="M342 44h77M145 69h85m-12-7 12 7-12 7" />
       <rect x="30" y="22" width="112" height="44" rx="5"/><rect x="230" y="22" width="112" height="44" rx="5"/>
       <text x="86" y="39" text-anchor="middle">Board 3 PWM</text><text x="86" y="56" text-anchor="middle">Resistor + LED</text>
       <text x="286" y="39" text-anchor="middle">Light sensor</text><text x="286" y="56" text-anchor="middle">Analog output</text>
       <text x="364" y="26">Board 2 CH1</text><text x="364" y="65">DIP pin 2</text>
       <text x="184" y="89" text-anchor="middle">Light</text><text x="30" y="122">Use each board’s local ground for its own circuit.</text>`;
  return `<svg viewBox="0 0 460 154" role="img" aria-label="Wiring topology for ${setup[type].title}">${diagram}</svg>`;
}
