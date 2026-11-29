# CircuitCheck Pro RC and divider fault wiring

Board 1 runs the existing controller and dashboard. It needs no breadboard
wires or new software. Board 2 keeps its measurement service and direct RC
baseline helper at `192.168.50.2:35104/udp`. Board 3 controls both circuits
and the resistor selector. Only one test runs at a time.

## Breadboard

Power off Boards 2 and 3 before rewiring. Use one **CD74HC4053** with the
16-pin pinout and a **100 nF** bypass capacitor. This wiring powers the
switch from Board 3 at 3.3 V. The HC part supports 3.3 V operation.
Use the top-view pin numbers from the
[TI datasheet](https://www.ti.com/lit/ds/symlink/cd74hc4053.pdf) and the
[BeagleY-AI header pinout](https://pinout.beagleboard.io/).

| CD74HC4053 pins | Connect to |
| --- | --- |
| 16 (VCC) | Board 3 header pin 1 (3.3 V). Place 100 nF between pins 16 and 8 close to the chip. |
| 6 (E), 7 (VEE), 8 (GND), 9 (S2) | Shared ground. Join Board 3 header pin 6, Board 2 header pin 6, and the MCP3208 ground here. |
| 10 (S1) and 11 (S0) | Tie together to Board 3 header pin 16 (GPIO23). Add one 10 kΩ pull-down from this junction to shared ground. |
| 14 (A common) | Board 3 header pin 15 (GPIO22, RC drive). Add a 10 kΩ pull-down from this line to shared ground. |
| 12 (A0) | 50 kΩ in series to the RC measurement node. |
| 13 (A1) | 10 kΩ in series to the same RC measurement node. |
| 15 (B common) | Board 3 header pin 18 (GPIO24, divider drive). Add a 10 kΩ pull-down from this line to shared ground. |
| 2 (B0) | 10 kΩ in series to the divider midpoint. |
| 1 (B1) | 20 kΩ in series to the same divider midpoint. Two 10 kΩ resistors in series work. |
| 3, 4, 5 (channel C) | Leave open. |

- **RC node** connects to the 10 µF capacitor positive lead and Board 2's
  MCP3208 **CH2 (chip pin 3)**. Capacitor negative goes to shared ground.
  Move the GPIO22 end of the existing 50 kΩ chain to switch pin 12.
- **Divider midpoint** connects to Board 2's MCP3208 **CH0 (chip pin 1)**
  and a 10 kΩ bottom resistor whose other end goes to shared ground.
  Move the drive end of the existing top resistor to switch pin 2.
- Keep Board 2's existing MCP3208 power and SPI wiring. The two boards share
  ground and the measurement signals. Each board powers its own circuit.

With GPIO23 LOW, both switches select the nominal branches. With GPIO23
HIGH, both select the wrong-value branches. Board 3 changes the selector
while the active drive is LOW, then holds that selection through START and
cleanup. The pull-downs define idle when the station releases the lines.

## Update Board 3

Use these commands on the **Board 3 target** after wiring and while the
dashboard is idle. The existing service and `libboard3_rc_io.so` supply
everything else needed for this update.

```sh
git clone --branch board3-divider-rc-faults --single-branch \
  https://github.com/parsa-rawr/ensc351_project.git ~/circuitcheck-resistor-faults
sudo cp -a /opt/circuitcheck-board3/station.py /opt/circuitcheck-board3/station.py.pre-resistor-faults
sudo cp -a /etc/circuitcheck-board3.env /etc/circuitcheck-board3.env.pre-resistor-faults
sudo install -m 644 ~/circuitcheck-resistor-faults/board3/station.py /opt/circuitcheck-board3/
sudoedit /etc/circuitcheck-board3.env
```

Set both mode lines:

```ini
BOARD3_RC_OPTIONS="--drive-line GPIO22 --board2-baseline-ip 192.168.50.2 --baseline-limit-volts 0.10 --rc-phase-seconds 3.5"
BOARD3_DIVIDER_OPTIONS="--divider-drive-line GPIO24 --fault-select-line GPIO23"
```

```sh
sudo systemctl restart circuitcheck-board3
systemctl is-active circuitcheck-board3
sudo journalctl -u circuitcheck-board3 -n 15 --no-pager
```

For a fresh installation, first follow the [Board 3 service setup](README.md#website-controlled-physical-rc).

## Dashboard verification

Set the controller's Board 3 IP to the target's current Wi-Fi address. Use
Board 2's normal 1.65 V divider and 0.50 s RC expectations for all runs.

| Test | None | Wrong component value | No signal |
| --- | --- | --- | --- |
| Divider | PASS near 1.65 V | FAIL with WRONG_VALUE near 1.10 V | FAIL with NO_SIGNAL |
| RC | PASS near 0.50 s | FAIL with WRONG_VALUE near 0.10 s | FAIL with NO_SIGNAL |

Run one test at a time and wait for cleanup before starting the next. For a
wrong-value run, Board 3 logs `selected fault resistor path` after acquiring
the drive LOW. For RC the journal should then confirm a fresh baseline of at
most 0.10 V before charging. Switch resistance, resistor tolerance, and
capacitor tolerance can shift the measured values.
