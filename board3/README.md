# Person 3 · Board 3 stimulus station

Board 3 configures circuit faults, applies stimulus, and returns its outputs to
safe idle. Board 2 takes the measurements and sends `RESULT` to Board 1.

## Run the UDP simulator

With Python 3.10 or newer, run this from the repository root:

```sh
python3 board3/station.py --board1-ip 127.0.0.1
```

For separate machines, use Board 1's actual IPv4 address. Set the controller's
`--board3-ip` to the address of the machine running this script. On a machine
with multiple interfaces, use `--bind-ip` to select that same address.
The simulator listens on UDP 35103 and accepts commands from Board 1's address
and UDP port 35101. Run only one Board 3 process per address and port.

The simulator answers `PING` and handles `PREPARE`, `START`, and `ABORT`.
During an active test, retrying a command keeps its original configuration and
start time. `ABORT` also works after a test has stopped. A monotonic timer
advances the RC phases and stops any active stimulus after eight seconds by
default. Set `--max-stimulus-seconds` to a shorter interval when demonstrating
timeout; use at least eight seconds for the nominal six-second RC run.

The script logs simulated stimulus actions. It can exercise the controller's
UDP sequence alongside a simulated Board 2. A physical Board 2 needs actual
electrical stimulus to produce meaningful measurements.

## Check Board 3 without Wi-Fi

From the repository root, run:

```sh
python3 board3/check_station.py
```

The checks cover fault selection, RC phases, duplicate commands, ABORT, and the
local timeout. The loopback check starts its own station and asserts the
heartbeat reply and its UDP source port. It needs ports 35101 and 35103 to be
available on 127.0.0.1. A station bound only to its Wi-Fi IP can keep running.
These checks verify the simulator independently of Board 1.

## Hardware handoff

### Physical RC mode

Physical mode supports `RC,NONE` and `RC,NO_SIGNAL`. To enable
`RC,WRONG_VALUE`, install the [shared resistor selector](resistor-faults.md).
RC requires the drive pin
to connect to the input end of the series resistor, and a way to read the
capacitor node during PREPARE. Board 2 still measures that node for the result.
Confirm the GPIO line name, ADC channel, reference voltage, baseline limit
and common ground before enabling physical mode. The circuit must have a
safe idle discharge path when GPIO is released.

Build on the BeagleY-AI from the repository root with the compiler, CMake,
pkg-config, and libgpiod development headers available:

```sh
cmake -S . -B build-board3 -DENABLE_HARDWARE=ON -DBUILD_TESTING=OFF
cmake --build build-board3 --target board3_rc_io
```

#### Website-controlled physical RC

The controller uses the actual Board 2 and Board 3 Wi-Fi addresses. If
Board 3 is at `192.168.50.198`, that address belongs in Board 1's
`BOARD3_IP` setting. Use a 1000 ms command timeout and two retries to
allow time for a charged capacitor to discharge.

The default RC service expects Board 1 to relay baseline probes to Board 2.
That relay, Board 2's integrated baseline reader, and website display of live
RC phases require companion changes on the other branches. With the existing
controller, use a local ADC or the direct Board 2 baseline helper for RC. The
nominal divider uses the existing controller and dashboard protocol.

On Board 3, stop any old simulator or manually launched station once. After
building the library above, install and enable the station service from the
repository root:

```sh
sudo install -d /opt/circuitcheck-board3
sudo install -m 644 board3/station.py board3/rc_hardware.py board3/rc_baseline.py build-board3/board3/libboard3_rc_io.so /opt/circuitcheck-board3/
sudo install -m 644 deploy/systemd/circuitcheck-board3.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now circuitcheck-board3
```

The service starts on boot using Board 1 at `192.168.50.1`, GPIO22,
and a 0.10 V baseline limit. To customize it, set `BOARD1_IP`,
`BOARD3_BIND_IP`, or `BOARD3_RC_OPTIONS` in `/etc/circuitcheck-board3.env`
and restart the service. The default RC options are
`--drive-line GPIO22 --controller-baseline --baseline-limit-volts 0.10`.

After both boards show online, choose **RC → None → Run** on the website.
Board 3 holds GPIO LOW until it verifies a fresh ADC reading. With the
companion updates, the website shows the baseline, charging, discharging,
and safe idle. The completed run includes Board 2's measured waveform and
time constants when available. Use the website to stop the run. The service
takes no terminal input.

For direct baseline mode, run `board3/rc_baseline.py` on Board 2 with its
`--bind-ip`, the `--board3-ip`, and the built `--rc-library`. Give it the
same `--adc-spi`, `--adc-channel`, and `--adc-reference-volts` settings as
the measurement station. On Board 3, set `BOARD3_RC_OPTIONS` to the RC
options above with `--board2-baseline-ip BOARD_2_IPV4` in place of
`--controller-baseline`.

### Website-controlled divider

Use the same Board 3 service and library. Connect the top of the 10 kΩ /
10 kΩ divider to the confirmed Board 3 GPIO line. Connect the midpoint to
Board 2's divider ADC input (CH0 by default) and share ground. Add this line
to `/etc/circuitcheck-board3.env`, replacing `YOUR_DIVIDER_GPIO` with the
GPIO line name used by your wiring:

```ini
BOARD3_DIVIDER_OPTIONS="--divider-drive-line YOUR_DIVIDER_GPIO"
```

Use a separate line for RC if both circuits are wired. For a divider-only
setup, also set `BOARD3_RC_OPTIONS=`. Restart `circuitcheck-board3` once
after setting the options. Choose **Divider → None → Run** on the website.
PREPARE requests the configured output LOW. START drives HIGH, and Board 2
reports the measured midpoint (nominally 1.65 V). ABORT, whether requested
by Stop or after the result, drives LOW and releases the GPIO before the
station acknowledges. The local timeout also releases the line if Board 1
goes away.

Choose **Divider → No signal** to hold the output LOW with the same wiring.
For **Wrong component value**, install the [shared resistor selector](resistor-faults.md).

### Website-controlled optical PWM

The PWM LED output is assigned to **GPIO25, physical HAT pin 22**, using
Linux-timed GPIO switching through the existing library. With power off, wire
GPIO25 through a 1 kΩ current-limiting resistor to the LED anode, and connect
the cathode to Board 3 ground. Aim the LED at the existing light sensor.
Connect the sensor's analog output to Board 2 MCP3208 **CH1 (chip pin 2)**.
Keep the sensor supply and signal within the ADC's 3.3 V reference.
Keep this output separate from GPIO22 (RC), GPIO24 (divider), and GPIO23
(resistor selector). Verify the physical assembly before starting.

PREPARE acquires the line LOW. START generates 20 Hz at 50% duty for NONE,
10 Hz at 50% duty for WRONG_FREQ, and LOW throughout NO_SIGNAL. Duplicate
START preserves the original phase. ABORT, station exit, and the local
watchdog release the output LOW through the existing HAL. Heartbeats and
commands continue between edges. Absolute monotonic edge deadlines avoid
accumulating timing drift. Late wakeups skip missed edges.

This is software PWM. Measure frequency, duty, jitter, and optical levels on
the physical boards before claiming a passing hardware result. Board 2's
default threshold is 1.65 V. Adjust its measurement threshold or polarity
to match the actual light sensor.

From the repo root on Board 3, while the dashboard is idle, install the new
station script and service. Keep the existing RC/divider environment settings
and library. Add this entry to `/etc/circuitcheck-board3.env`:

```ini
BOARD3_PWM_OPTIONS="--pwm-drive-line GPIO25"
```

```sh
sudo cp -a /opt/circuitcheck-board3/station.py /opt/circuitcheck-board3/station.py.before-pwm
sudo cp -a /etc/systemd/system/circuitcheck-board3.service /etc/systemd/system/circuitcheck-board3.service.before-pwm
sudo install -m 644 board3/station.py /opt/circuitcheck-board3/
sudo install -m 644 deploy/systemd/circuitcheck-board3.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart circuitcheck-board3
systemctl is-active circuitcheck-board3
sudo journalctl -u circuitcheck-board3 -n 20 --no-pager
```

Check PWM → None, Wrong frequency, and No signal from the dashboard.
Confirm Board 2 reports approximately 20 Hz/50%, 10 Hz/50%, and NO_SIGNAL,
respectively, then verify the output is LOW after Stop and after completion.
The host protocol tests cover GPIO calls, edge scheduling, duplicate START,
fault modes, cleanup failure, and watchdog behavior. Physical verification
remains pending.

### Local bench check or local ADC

For one local waveform with Board 2 or a meter monitoring the capacitor,
without an ADC on Board 3 and without the dashboard, run:

```sh
sudo python3 board3/station.py --rc-library build-board3/board3/libboard3_rc_io.so \
  --drive-line GPIO22 --bench-rc
```

`GPIO22` is physical header pin 15 on the BeagleY-AI. The bench command first
drives LOW. Confirm the baseline externally and start acquisition before
typing `START` at the prompt. The command applies one charge/discharge
sequence and exits. The bench command and the physical network mode must
not run at the same time.

For a Board 3 with its own local MCP3208, pass
`--rc-library build-board3/board3/libboard3_rc_io.so` along with
`--drive-line`, `--adc-spi`, `--adc-channel`, `--baseline-limit-volts`, and the
Board 1 and Board 3 IP options. Set `--adc-reference-volts` if the measured
reference differs from 3.3 V. The initial output is LOW. If the baseline
exceeds the limit, the station keeps the drive LOW and rechecks on the next
PREPARE retry. If needed, allow enough time on Board 1 for the capacitor to
discharge and a retry to arrive before the controller gives up.

The default RC phases are three seconds each. Use `--rc-phase-seconds 3.5` if
the team agrees to 3.5 seconds per phase. The local stimulus limit is at most
eight seconds. ABORT, expiry and normal completion drive LOW and release
the line. This is a local software timer, so it operates if Board 1 or the
network goes away. It depends on Board 3's process and operating system
continuing to run. Confirm the physical safe state before doing a live
disconnection test.

Physical PWM still needs wiring and a driver. The station requires a
configured selector for physical DIVIDER or RC wrong-value runs.

| Test | Normal stimulus | Injected fault |
| --- | --- | --- |
| DIVIDER | Enable 3.3 V to the 10 kΩ / 10 kΩ divider on START. | Select a 20 kΩ top resistor for WRONG_VALUE, producing about 1.10 V. Disable the emitter for NO_SIGNAL. |
| RC | During PREPARE, discharge the capacitor and verify its voltage before sending ACK. On START, charge through 50 kΩ for 3 s, then discharge for 3 s. | Select a 10 kΩ series resistor for WRONG_VALUE, producing about 0.10 s with 10 µF. Keep the emitter disabled on START for NO_SIGNAL. |
| PWM | Enable a 20 Hz output on START. | Select 10 Hz for WRONG_FREQ. Disable PWM for NO_SIGNAL. |

- Agree on Board 3's output pins, how each resistor path is selected, and how
  the output circuitry reaches a safe state when GPIO lines are released.
  The existing HAL is a starting point for GPIO and SPI ADC access.
- Give Board 3 a way to verify the RC voltage locally. Agree on the safe
  baseline threshold with your group. Send `ERROR,test_id,reason` if Board 3
  cannot configure the hardware or verify the baseline.
- Keep GPIO and PWM cleanup local to Board 3. Use the same cleanup for ABORT
  and local timeout. Send the ABORT ACK only after cleanup succeeds. Confirm
  signal levels and ground with Board 2 before connecting the boards.
- Demonstrate a normal run, a selected fault, and NO_SIGNAL with Board 2.
  During a separate run, disconnect Board 1 after START and measure that the
  driven output goes safe within the local timeout. Repeat START with the same
  ID during a run and verify that neither the waveform nor the timer restarts.
