# Person 3 · Board 3 stimulus station

Hardware PWM for the programmable voltage generator is implemented as a
standalone C driver and bounded bench command. See
[Phase 1 setup and verification](docs/voltage-generator.md) and the
[dashboard and test deployment guide](docs/power-supply-setup.md). Host tests pass;
target pin configuration and electrical verification remain pending.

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
