# CircuitCheck Pro hardware power supply

The dashboard sends authenticated voltage commands from Board 1 to the Board 3 station on UDP 35103. Board 3 uses its Linux hardware PWM channel on GPIO12, physical pin 32. The existing controller protocol and ADC channels remain available. The panel displays the acknowledged PWM target. Verify the filtered voltage with a meter.

## Check out the four components

Pull these branches from the team repository before deployment.

| Component | Branch |
| --- | --- |
| Dashboard | `circuitcheck-pro-dashboard` |
| Controller | `mohamad/controller` |
| Measurement station | `person-2-measurement` |
| Stimulus station | `board3-pwm-stimulus` |

## Board 3

Follow `docs/voltage-generator.md` in the updated Board 3 checkout to verify and enable the GPIO12 overlay and export HAT pin 32. Wire GPIO12 through 1 kΩ to the output node and connect the 10 µF capacitor from that node to Board 3 ground with its positive lead at the output. Bench-check the unloaded filter before connecting a circuit.

Build and install from the updated Board 3 checkout, using its existing configured RC I/O library.

```sh
cmake -S . -B build-pwm -DENABLE_HARDWARE=OFF -DBUILD_TESTING=OFF
cmake --build build-pwm --target hardware_pwm
sudo install -m 755 build-pwm/board3/libhardware_pwm.so /opt/circuitcheck-board3/
sudo install -m 644 board3/station.py board3/supply.py /opt/circuitcheck-board3/
sudo install -m 644 deploy/systemd/circuitcheck-board3.service /etc/systemd/system/
sudoedit /etc/circuitcheck-board3.env
```

Add these entries, preserving the RC, divider, and optical PWM settings. Generate the shared value once with `openssl rand -hex 32` and copy the same value to Board 1. Use the confirmed sysfs path if the GPIO12 alias differs.

```ini
BOARD3_SUPPLY_OPTIONS="--supply-channel /dev/hat/pwm/GPIO12"
BOARD3_SUPPLY_KEY=REPLACE_WITH_SHARED_HEX_VALUE
```

```sh
sudo systemctl daemon-reload
sudo systemctl restart circuitcheck-board3
sudo systemctl is-active circuitcheck-board3
```

Confirm the GPIO12 PWM channel is exported after a reboot. Use the Board 3 USB terminal to recover if the service fails to start.

## Board 1

Install the updated dashboard's `dashboard.js`, `index.html`, `server.js`, and `style.css` into its existing dashboard directory. Start the dashboard with its existing settings plus `BOARD3_SUPPLY_IP` set to Board 3's current address and `BOARD3_SUPPLY_KEY` set to the same secret configured on Board 3. On a systemd installation these go in the dashboard service's environment file. On a manual installation set them in the shell or launch environment before running `node server.js`. Keep the key out of Git and shared logs.

## Verify on the circuit

1. With the dashboard idle, check that the panel reads Board 3 and the hardware output is OFF.
2. Select 1.65 V, enable the output and verify about 50% duty and 10 kHz at pin 32. Measure the filtered node. The unloaded ideal is 1.65 V, based on a 3.3 V PWM high level.
3. Turn each knob in both directions. Confirm the board acknowledges the target and the filtered voltage follows. The 1 kΩ / 10 µF filter has a 10 ms time constant. Allow roughly 50 ms for a step to mostly settle.
4. Switch off and verify that the filtered voltage returns near zero. Repeat with the browser closed. Board 3 returns PWM to zero duty after six seconds without a valid renewal, then the capacitor discharges.
5. Verify that a divider, RC, or optical PWM test cannot start while the supply owns Board 3. Turn the supply off before starting a circuit test.

Host verification covered circular dragging, dashboard-to-station messaging, driver writes through file-backed PWM attributes, output off, browser-loss timeout, command authentication, and mutual exclusion. The physical GPIO and voltage remain to be verified. The unbuffered output has around 1 kΩ source resistance, so the voltage can sag under load.

## Use the selected voltage during circuit tests

Build and deploy the controller and measurement branches above together with
the updated dashboard and Board 3 station. The diagnostic controller
takes the optional final `V<centivolts>` field on RUN and forwards it on PREPARE
and ARM. Board 2 confirms the selected voltage in RESULT. The dashboard records
it in the saved run.

Configure only the routes you physically wired. Add the appropriate list to
Board 3's existing supply option, for example:

```ini
BOARD3_SUPPLY_OPTIONS="--supply-channel /dev/hat/pwm/GPIO12 --supply-tests DIVIDER,RC"
```

In **Configure test**, select **Use power supply setting for this test**, set the
voltage with either knob, turn manual output OFF, confirm the wiring and start
the test. The test owns the captured setpoint through cleanup. Subsequent knob
changes apply to the next test. The station rejects an unconfigured route.

| Test | Physical route and expected measurement |
| --- | --- |
| Divider | Route the buffered filtered output to the top of the divider, or the divider drive input of the resistor selector. Keep the midpoint on Board 2 CH0. At 1.00 V and 10 kΩ / 10 kΩ the expected midpoint is 0.50 V. |
| RC | Route the buffered filtered output to the RC resistor input, or the RC drive input of the selector. Keep Board 2 CH2 and its baseline service connected. The charge target follows the selected voltage and the expected time constant remains R × C. The PWM filter adds an extra transient, so verify timing and tolerance on the actual circuit. |
| Optical PWM | Add PWM to the route list only after wiring a separate LED switch driven by GPIO25. The buffered supply powers the LED through its current-limiting resistor and the switch creates the optical pulses. Board 2 still checks frequency and duty, while the voltage setting changes LED drive. At low voltage the LED or receiver may produce no usable signal. |

Use a suitable 3.3 V buffer rated for the connected load. The filter's 1 kΩ
series resistor otherwise changes the divider ratio and the apparent RC
response, and is unsuitable as a controlled LED supply. With power off, isolate
the original GPIO drive from any node now driven by the programmable supply.
Use an external selector or manually route and confirm the output before each
test. The optical gate path requires its own transistor or switch and remains
separate from the filtered supply output. Connect shared ground.

Host integration verified three selected-voltage runs with simulated ADC input
and file-backed PWM. Confirm the filtered voltage, waveform and cleanup on the
physical bench before using tight tolerances.
