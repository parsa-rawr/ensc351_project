# CircuitCheck Pro

All three boards use the `main` branch. Build and deploy the component for each board.

- Board 1 runs the [controller](docs/controller-deployment.md) and [dashboard](docs/circuitcheck/README.md).
- Board 2 runs the [MCP3208 measurement station](docs/board2.md).
- Board 3 runs the [stimulus station](board3/README.md) and [programmable voltage supply](docs/power-supply-setup.md).

For a normal RC test, connect GPIO22 to the RC resistor input and leave the dashboard's voltage checkbox clear.
For an adjustable-voltage RC test, route the buffered GPIO12 filter output to that input,
isolate the GPIO22 drive from the input, and enable the RC route in the Board 3 service.
In both modes, Board 2 measures the capacitor on CH2 and confirms the baseline before charging.

## Run the Board 3 UDP simulator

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
`--test all` runs **divider then RC**; GPIO loopback is a separate wiring setup.
Default mode is divider, with divider/raw measurements on CH0 and RC on CH2. Exit codes: 0 = pass/measurement completed, 1 = circuit
failure, 2 = invalid configuration or acquisition/I/O error, 130 = interrupted.
SIGINT/SIGTERM stop acquisition and trigger resource cleanup. GPIO drive is
reset low before release. Check exit status as well as printed results.

## MCP3208 wiring (bare DIP-16)

Confirm the chip marking is **MCP3208** before using this table. The MCP3204
has a different package pinout; do not apply this table to it. Count pins using
the package notch/dot and the datasheet top view. Power off before rewiring.
Use 3.3 V throughout, a common ground, and a breadboard.

| BeagleY-AI physical HAT pin / signal | MCP3208 pin / signal |
| --- | --- |
| 1 or 17: 3.3 V | 16 VDD and 15 VREF |
| 6: GND | 9 DGND and 14 AGND |
| 19: MOSI | 11 DIN |
| 21: MISO | 12 DOUT |
| 23: SCLK | 13 CLK |
| 24: CE0 | 10 CS/SHDN |
| Divider midpoint | 1 CH0 |
| RC capacitor node | 3 CH2 |

Fit a 0.1 uF capacitor close to ADC VDD/GND. Keep analog leads short.
The SPI bus must already be enabled, and the default device `/dev/spidev0.0`
must exist and be accessible. Follow the course SPI/overlay guide for the board
image; preserve other boot settings. The application does not edit boot files
or enable pin multiplexing. `--spi PATH` selects a different SPI device.
SPI uses mode 0, 8 bits/word, 250 kHz, and a three-byte conversion transaction.
Voltage conversion is `raw * VREF / 4096.0` for this 12-bit ADC.

References: [Microchip MCP3204/3208 datasheet](https://ww1.microchip.com/downloads/en/DeviceDoc/21298E.pdf),
[BeagleY-AI pinout](https://pinout.beagleboard.io/), and
[GPIO setup](https://docs.beagleboard.org/boards/beagley/ai/demos/using-gpio.html).

## Circuit 1: voltage divider

Wire 3.3 V through a 10k resistor to the divider midpoint, then through a
second 10k resistor to ground. Connect the midpoint to MCP3208 CH0 (pin 1).
Expected voltage is `supply * Rbottom / (Rtop + Rbottom)` = 1.65 V at 3.3 V.
The default check takes 32 samples, and the mean AND every sample must be
within +/-0.10 V of expectation.

Use `--rtop`, `--rbottom`, `--supply`, `--vref`, `--tolerance`, `--samples`, and
`--channel` to configure the check. Measure supply/reference with a multimeter
for calibration; the software does not automatically calibrate the hardware.
`--test adc` prints raw samples and voltages without applying circuit limits.

For a deliberate fault, power off and add another 10k resistor above the node:
20k top / 10k bottom gives about 1.10 V. Keep software expecting the original
10k/10k divider to demonstrate FAIL.

## Circuit 2: RC charging and discharging

1. Physical HAT pin **15 (GPIO22)** drives five 10k resistors in series (50k).
2. The far end of that chain is the RC node. Connect it to MCP3208 **CH2**.
3. Connect a **10 uF capacitor** between that node and common ground.
4. For a polarized capacitor, its positive lead goes to the node and negative
   lead to ground. Keep the resistor chain between GPIO and capacitor.

This uses seven of the ten kit resistors including the divider. Do not connect
the RC node to the divider midpoint. Do not drive a board input above 3.3 V.

```sh
./build/app/board_diagnostics --test rc --resistance 50000 --capacitance-uf 10 \
  --tau-tolerance 0.25 --interval-ms 5 --rc-channel 2 --drive GPIO22 \
  --csv hardware-rc-002.csv
```

Expected tau is `R*C = 50000 * 10e-6 = 0.5 s`. The application:

- Drives LOW and samples an initial discharge phase to check baseline.
- Drives HIGH and estimates charging tau at 63.2% of the excursion from the
  initial voltage to configured GPIO HIGH voltage (`--supply`, default 3.3 V).
- Drives LOW and estimates discharge tau at 36.8% of the charged voltage.
- Checks charged/discharged endpoints against `--tolerance` and **both** tau
  estimates against `--tau-tolerance` (fraction, default 0.25 = +/-25%).

Each phase lasts 7 expected time constants by default (3.5 s; about 10.5 s total
on hardware). `--window` changes that per-phase duration, with a minimum of 5
expected time constants. Missing threshold crossings or bad endpoint voltages
produce FAIL, not a fabricated tau. ADC/GPIO/file failures produce ERROR.

Samples use CLOCK_MONOTONIC timestamps and threshold-bracket interpolation.
This is ordinary Linux acquisition, not hard real-time. An acquisition/sample
gap above 20% of expected tau produces ERROR. Requested intervals must be no
more than tau/10. Supported expected tau is 0.02..10 s; tighter tolerances must
account for capacitor/resistor tolerances, GPIO voltage, quantization, and
scheduling. Start with the supplied slow 0.5 s network.

`--csv` exclusively creates a new file with `phase,time_s,raw,volts` columns.
Time is elapsed within each phase. Files from aborted/error runs may contain
partial samples; retain terminal output/exit code alongside the CSV. A reused
filename is an ERROR to avoid overwriting earlier evidence.

For a deliberate RC fault, power off and replace the 50k chain with one 10k
resistor, keeping C = 10 uF. Actual tau should become about 0.1 s. Keep the
software expecting 50k/10uF so it detects the mismatch. The simulator equivalent
is `--simulate --test rc --fault rc-fast`.

## Optional GPIO loopback

Disconnect the RC drive circuit first. Wire physical pin 15 (GPIO22) to
physical pin 18 (GPIO24), then run:

```sh
./build/app/board_diagnostics --test loopback --drive GPIO22 --sense GPIO24
```

This checks LOW and HIGH, five observations each. It is an interface bring-up
check, not a digital-IC test. The old three-pin logic-test options are removed;
use `--drive` and `--sense` for this two-pin loopback.

## Structure and verification

`app/src/main.c` handles validated options/signals; `app/src/diagnostics.c`
implements divider/RC/loopback checks; `hal/src/hardware.c` owns SPI, GPIO,
timing, simulation, and cleanup. No background threads are used. `tests/smoke.py`
checks numeric RC estimates, independent wrong-component expectations, injected
faults, both loopback levels, invalid arguments, CSV contents/overwrite refusal,
and SIGINT/SIGTERM. CTest runs this suite. See `docs/verification.md` for the
recorded host results; physical results must be collected on the board.

### Distributed controller (Board 1)

The separate `circuit_controller` executable coordinates Board 2 measurements
and Board 3 stimulus over UDP. It has no direct HAL dependency and can be built
without hardware packages:

```sh
cmake -S . -B build-controller -DENABLE_HARDWARE=OFF -DBUILD_TESTING=ON
cmake --build build-controller -j4
ctest --test-dir build-controller --output-on-failure
```

Run it with the station addresses for the project network:

```sh
./build-controller/controller/circuit_controller --board2-ip BOARD2_IP \
  --board3-ip BOARD3_IP
```

The Board 1 private Wi-Fi deployment uses `192.168.50.1/24`, with Board 2 at
`192.168.50.2` and Board 3 at `192.168.50.3`. Addresses remain configurable;
see [`docs/controller-deployment.md`](docs/controller-deployment.md) for the
secure network installation, verification, and rollback steps.

For localhost simulation, start `python3 controller/tools/mock_board.py --board 2`
and `python3 controller/tools/mock_board.py --board 3` in separate terminals,
then run `./build-controller/controller/circuit_controller`. The dashboard UDP
interface binds only to localhost port 35100; the controller listens on UDP
35101 and stations use 35102/35103. Full message formats, JSON fields, timing,
cleanup, and mock fault options are documented in `docs/network-protocol.md`.
Build and deployment scripts, systemd installation, dashboard CLI, and network
troubleshooting are described in `docs/controller-deployment.md`.
