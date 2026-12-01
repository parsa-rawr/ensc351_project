# Board 2 measurement station

Board 2 listens for UDP datagrams on port 35102. It reads the MCP3208 over SPI and classifies faults from measured voltages. Board 3 supplies the stimulus. See the [team UDP protocol](udp-protocol.md) for the shared commands.

## Build on the BeagleY-AI

```sh
git clone --branch main https://github.com/parsa-rawr/ensc351_project.git circuitcheck
cd circuitcheck
sudo apt install build-essential cmake pkg-config libgpiod-dev
cmake -S . -B build -DBUILD_TESTING=OFF
cmake --build build --target board2_measurement
ls -l /dev/spidev0.0
./build/app/board2_measurement
```

Use `--spi PATH` if the hardware has a different device node. Enable the SPI overlay using the established board setup. If the device exists and access is denied, run with the existing SPI device permissions or use `sudo` for the bench test. Run `ip -4 -brief address show scope global` on the board and share the IPv4 address for the interface connected to the test network.

## Start automatically on Board 2

After the manual test, stop the foreground process or the temporary service before enabling the boot service. From the repository root on Board 2:

```sh
sudo install -m 755 build/app/board2_measurement /usr/local/bin/circuitcheck-board2
sudo install -m 644 deploy/systemd/circuitcheck-board2.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now circuitcheck-board2.service
systemctl is-enabled circuitcheck-board2.service
systemctl is-active circuitcheck-board2.service
```

If you deployed the ARM64 binary directly, use that file in the first command. On the next planned reboot, verify the unit returns to `active` and Board 1 receives a PONG. Optional flags can go in `/etc/circuitcheck-board2.env`, for example `BOARD2_OPTIONS="--pwm-active-low --pwm-threshold 1.2"`.

## RC baseline readings

With Board 3 configured for `--controller-baseline`, Board 2 reads its configured
RC ADC channel during PREPARE and Board 1 relays the reading to Board 3. Run
the Board 2 measurement service in hardware mode.

### Optional direct baseline helper

Keep the Board 2 measurement service running. The helper serves a fresh MCP3208
reading on UDP port 35104 for each probe from Board 3. Board 3 uses these readings
to verify that the capacitor is at or below 0.10 V before acknowledging PREPARE.

From the repository root on Board 2, build and run the helper:

```sh
cmake -S . -B build -DENABLE_HARDWARE=ON -DBUILD_TESTING=OFF
cmake --build build --target board3_rc_io
sudo python3 board3/rc_baseline.py \
  --bind-ip 192.168.50.2 \
  --board3-ip 192.168.50.3 \
  --rc-library build/board3/libboard3_rc_io.so \
  --adc-spi /dev/spidev0.0 \
  --adc-channel 2 \
  --adc-reference-volts 3.3
```

Match the helper's SPI device, channel, and reference voltage to the running
measurement service. Board 3 must be configured with
`--board2-baseline-ip 192.168.50.2`. Leave the helper running after it reports
that it is listening, then run RC with Inject fault set to None on the dashboard.

## Wiring and timing for the first integration

Use the existing [MCP3208 wiring](../README.md#mcp3208-wiring-bare-dip-16). Power off while changing connections, connect the grounds of Boards 2 and 3, and keep the signal inputs between ground and the ADC reference. Channels below refer to the [MCP3208 DIP package](https://ww1.microchip.com/downloads/en/DeviceDoc/21298E.pdf).

| Test | Board 2 input | Board 3 setup |
| --- | --- | --- |
| DIVIDER | CH0, pin 1, at the divider midpoint | Drive the top of the 10 kΩ / 10 kΩ divider LOW during preparation and HIGH after START. Hold HIGH until Board 2 has returned a result. |
| RC | CH2, pin 3, at the capacitor node | Move the Milestone 2 drive connection to Board 3. Keep the 50 kΩ chain between its output and the node and the 10 µF capacitor between the node and common ground. Discharge before acknowledging PREPARE. On START, drive HIGH for 3.5 s, then LOW for at least 3.5 s. |
| PWM | CH1, pin 2, from the Assignment 2 light sensor's analog output | Start the optical PWM after START at 20 Hz and 50% duty, and keep it running until Board 2 returns a result. Adjust the threshold so the sensor's illuminated and dark levels straddle the two hysteresis limits. Use `--pwm-active-low` if illumination makes the ADC voltage fall. |

The controller sends `PREPARE` to Board 3, waits for its ACK, sends `ARM` to Board 2, then sends `START` to Board 3 immediately after Board 2 acknowledges ARM. Board 2 takes its first sample before acknowledging ARM and detects the stimulus from the input. For the default RC run it samples through the full 3.5 s discharge before sending RESULT. The controller can then clean up both stations with ABORT. The controller's default 15 s measurement timeout covers this profile. Use the same controller socket for commands and acknowledgements. On cancellation send `ABORT` to both boards. Board 3 owns stimulus shutdown.

| Test | Default classification |
| --- | --- |
| DIVIDER | Waits up to 3 s for at least 0.08 V, then waits 100 ms and checks that all 32 samples fall within 1.65 V ± 0.10 V. A low input throughout the detection window gives `NO_SIGNAL`. A detected level outside tolerance gives `WRONG_VALUE`. |
| RC | Estimates charging and discharging tau from interpolated threshold crossings. Both must be within 0.375–0.625 s (0.5 s ±25%). Also checks the high and low endpoints. An input that remains low during the 3 s trigger window gives `NO_SIGNAL`. A detected waveform that fails one of the checks gives `WRONG_VALUE`. |
| PWM | Samples every 1 ms and measures rising-edge periods with a 0.10 V hysteresis band around the configured threshold. With the default 20 Hz target it observes at least 1 s of stimulus and checks that individual periods correspond to frequencies within 10% of target. Duty cycle is active time divided by total time over complete cycles. The default is 50% ±10 percentage points. No complete cycle gives `NO_SIGNAL`. A frequency failure gives `WRONG_FREQ`. An in-range frequency with an out-of-range duty cycle gives diagnostic `WRONG_VALUE` with a duty-specific message. |

Use `--help` for all flags. Match `--vref`, `--supply`, `--divider-v`, `--rc-tau`, `--pwm-hz`, `--pwm-duty`, and `--pwm-threshold` to the real circuit and nominal stimulus. Keep PWM near 20 Hz for the first test and check reported sample jitter before increasing it. If the sampling gap is excessive during hardware RC or PWM acquisition, Board 2 reports `ERROR,test_id,SAMPLE_GAP`.

## Results and retries

The controller can append component settings to the measurement request as
`ARM,test_id,test_type,tolerance_pct,first,second`. `first,second` are the
upper and lower resistors (Ω) for DIVIDER, or series resistance (Ω) and
capacitance (nF) for RC. A tolerance of `0` uses the station default. Board 2
computes the divider target from its configured drive voltage and the resistor
ratio, or the RC target from R × C. It applies the selected tolerance to the
computed target and echoes `components` in the result. Custom RC values must
give a 0.1–2 s time constant. Board 2 still captures the full discharge.

Split `RESULT,test_id,JSON_payload` at the first two commas. The full remainder is JSON. The shared fields are `test_type`, `status` (`PASS` or `FAIL`), `fault`, `simulated`, and `sample_interval_ms` with `min`, `mean`, `max`, `jitter_pp` (peak to peak), and interval `count`.

| Test | Result fields |
| --- | --- |
| DIVIDER | `measured_v`, `expected_v`, `min_v`, `max_v` |
| RC | `charge_tau_s`, `discharge_tau_s`, `expected_tau_s`, `peak_v`, `final_v`, `samples` |
| PWM | `frequency_hz`, `expected_hz`, `cycles`, `duty_cycle_pct`, `expected_duty_cycle_pct`, `min_v`, `max_v` |

Each RC result includes up to 22 measured voltage points in `samples`. Each point has `t_s` (seconds since Board 2 armed), `v` (volts), and `phase` (`prepare`, `charge`, or `discharge`). Points are selected more densely near each transition. The dashboard displays the transient when it receives the new result. Board 2 calculates the time constants from the full acquisition.

Unmeasurable tau, frequency, or duty-cycle values appear as JSON `null`. Acknowledge every valid result, including FAIL or a retry, with `ACK,test_id,RESULT`. The station resends the result every 500 ms until that ACK arrives. Duplicate ARM requests replay the prior ACK and any unacknowledged result. An active ABORT closes the ADC acquisition and prevents a late ARM from reusing the ID. If a result already exists, ABORT leaves it available for acknowledgement. The station accepts one active acquisition and keeps up to 4096 distinct IDs in memory for the lifetime of the process. Use fresh IDs and keep the controller's IP and source port stable during each test.

## Verification

Host simulation uses real loopback UDP and simulated readings on a deterministic sampling clock. Its reported sampling jitter is zero. Hardware mode reports jitter from actual sample times. Run both the existing diagnostic scenarios and the Board 2 integration tests with:

```sh
cmake -S . -B build-sim -DENABLE_HARDWARE=OFF -DCMAKE_BUILD_TYPE=Debug
cmake --build build-sim
ctest --test-dir build-sim --output-on-failure
```

For an interactive check on the shared network, start Board 2 and use the controller to send `PING,bench-1` to its IPv4 address on port 35102. Expect `PONG,2,bench-1`. Check DIVIDER first against a multimeter, then record charged and discharged RC tau, then record PWM frequency, duty cycle, and jitter. Compare duty cycle against Board 3’s configured duty or an oscilloscope. For the ADC reference check, measure VREF against analog ground with a multimeter and set `--vref` to that reading if needed. Run each nominal case before repeating with Board 3's fault injection. With simulation off, the service always reads the SPI device. Hardware measurements and integration require the boards.

For a full-resolution plot, run the standalone diagnostic with `--test rc --csv PATH`, copy the CSV to a computer with Python and Matplotlib, and run:

```sh
python3 tools/plot_rc.py rc-capture.csv
```

The plot marks each interpolated time constant using the standalone diagnostic's threshold method. The CSV retains every recorded ADC sample.

OpenAI Codex assisted with the Board 2 C service, acquisition algorithms, tests, and documentation. The service reuses the project's Milestone 2 MCP3208 HAL and adapts the Assignment 2 light sampler's hysteresis and interval statistics.
