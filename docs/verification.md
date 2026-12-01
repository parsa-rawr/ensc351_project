# Host verification: divider and RC diagnostics

## Programmable voltage generator Phase 1

The C sysfs PWM driver and pwm_output bench CLI passed the file-backed
PWM tests and existing diagnostic and Board 3 protocol suites. Build used
GCC 14 with strict warnings. PWM tests cover duty conversion including zero
and full duty, invalid inputs, active ownership, locking, SIGINT/SIGTERM and
I/O failures. This evidence verifies software behavior. Target USB SSH
timed out during inspection, so installed overlay/device-path discovery and
physical voltage, frequency, duty, ripple and settling are pending.
See [the Phase 1 checklist](voltage-generator.md) for the next task.
## Board 1 controller and network verification status

### Physically verified on the BeagleY-AI before this configuration update

- ARM64 controller deployment.
- Localhost UDP STATUS interface on port 35100.
- Controller systemd startup after reboot and automatic process restart after
  SIGKILL.
- Independent hostapd access point on `SoftAp0`, phone association, and
  successful HTTP communication.
- Wi-Fi access point startup after reboot.

The new checked-in networkd file, private subnet, DHCP pool, and Board 2/Board 3
DHCP reservations have not been physically verified. The earlier physical
checks do not verify the updated deployment files.

### Simulated tests

- The CTest diagnostic scenario and controller scenario run host-side. The
  controller scenario uses Python mock stations and does not measure physical
  Board 2/Board 3 behavior.
- The duplicate-controller regression starts a second host process, expects its
  UDP bind to fail, and checks that the original still responds to STATUS.
- Existing diagnostic thresholds, timeout defaults, and test timing are
  unchanged.

### Checks run for this update

- Native CMake compilation completed with strict warnings enabled.
- The complete CTest suite passed: 2 of 2 tests, including diagnostic
  scenarios and controller UDP integration scenarios.
- The ARM64 build script produced a statically linked AArch64 controller
  executable in build-only mode; no transfer was attempted.
- Bash syntax checks passed for the network install, rollback, verification,
  and controller build/run scripts.

### Pending physical integration

- Install and inspect the networkd/hostapd configuration on Board 1 using
  `deploy/network/install_board1_network.sh`.
- Verify that Board 2 and Board 3 receive the configured DHCP reservations. If
  either reservation fails, assign Board 2 `192.168.50.2/24` or Board 3
  `192.168.50.3/24` statically, with no gateway or DNS server.
- Verify real Board 1 STATUS/heartbeat and diagnostic communication with both
  stations on the private network. No physical network change or board reboot
  was performed for this update.

See [`controller-deployment.md`](controller-deployment.md) for installation,
verification, and rollback commands.

Verified on a Linux x86-64 host with GCC 14.2.0 and Python 3.12.
These are host simulation results, not physical board measurements.

- CMake simulation-only build: passed with strict warnings treated as errors.
- CTest diagnostic_scenarios: passed, covering 51 CLI scenarios.
- Independent GCC build with -fanalyzer: passed without diagnostics.
- Hardware-enabled native builds against real libgpiod 1.6.2 and 2.1.3 headers
  and libraries: compiled with strict warnings/static analysis; all 51 simulation
  scenarios passed for each binary. This verifies both API build paths, not
  physical GPIO/SPI access or an ARM cross-build.
- AddressSanitizer build and the same 51 scenarios: passed with
  ASAN_OPTIONS=detect_leaks=0. LeakSanitizer cannot run under this managed
  environment's process tracing, so leak detection was not verified.
- Tests check charging/discharging tau against the independent 0.5 s model;
  wrong R/C expectations; fast, slow and stuck-voltage circuits; ADC/GPIO
  errors; two loopback levels; CSV numeric/phase/timestamp integrity;
  refusal to overwrite files; invalid options; and SIGINT/SIGTERM.

Reproduce normal verification:

```sh
cmake -S . -B build-sim -DENABLE_HARDWARE=OFF -DCMAKE_BUILD_TYPE=Debug
cmake --build build-sim
ctest --test-dir build-sim --output-on-failure
```

CH0 default update: rebuilt with strict GCC warnings and static analysis; all
51 acceptance scenarios passed, including the default-channel assertion.

Captured combined run:

```text
SIMULATION: synthetic circuits and virtual time; not hardware measurements or timing.
ADC device=/dev/spidev0.0 divider_channel=0 rc_channel=2 reference=3.3000V
GPIO drive=GPIO22
ADC SUMMARY samples=32 min=1.6484V max=1.6508V mean=1.6496V
DIVIDER expected=1.6500V measured=1.6496V error=-0.0004V tolerance=+/-0.1000V
RESULT PASS: voltage divider
RC expected_tau=0.500000s R=50000ohm C=10.000uF tolerance=+/-25.0% interval=0.0050s window=3.500s
RC endpoints initial=0.0000V charged=3.2968V discharged=0.0024V
RC charge_tau=0.500055s
RC discharge_tau=0.499879s
RESULT PASS: RC charge/discharge
OVERALL PASS
```

For additional physical testing, verify SPI availability, GPIO mapping,
actual supply/reference voltages, wiring and component values on the BeagleY-AI.
Use a NEW --csv filename and retain terminal results and exit status. Photograph
the normal circuit, then power off and change only the RC resistance from 50k
to 10k, keeping software expecting 50k, to demonstrate fault detection.
