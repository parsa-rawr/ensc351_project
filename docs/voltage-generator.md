# Hardware PWM voltage generator — Phase 1

## Status and integration

Phase 1 adds a C sysfs PWM driver under hal/ and a bounded board3/pwm_output
command. The existing SPI ADC, UDP station, optical GPIO25 PWM, dashboard,
and GPIO22/24 circuits retain their entry points. The new output is GPIO12,
physical HAT pin 32, with pin 34 ground. No boot files or services were
changed during development. Target SSH timed out during inspection, so the
installed image's overlay and device mapping must be verified below.

The HAL already owns MCP3208 spidev access in hal/src/hardware.c. Board 3's
Python station uses rc_io.c to call the C GPIO/ADC HAL. Board 2 reads CH0
(divider), CH2 (RC), and CH1 (optical PWM). The dashboard talks through Board
1's controller. Phase 1 provides a standalone output command; ADC feedback,
voltage sweeps, controller arbitration, and dashboard integration are later
phases. Phase 1 must be tested on an idle bench with no other process using
this PWM channel or its shared PWM controller.

## Wiring

With power off:

```text
Board 3 pin 32 (GPIO12 hardware PWM)
        |
       1 kΩ
        |
        +------ filtered analog output (unloaded during Phase 1)
        |
     + 10 µF polarized capacitor
     -
        |
Board 3 pin 34 (GND)
```

Do not join this node to the existing divider or RC measurement nodes yet.
For the later ADC stage, agree on an unused channel and share ADC ground.
The resistor limits current. Confirm capacitor polarity and the actual
3.3 V GPIO level. GPIO12 is distinct from SPI pins 19/21/23/24, RC pin 15,
divider pin 18, selector pin 16, and optical PWM pin 22. Verify that no
existing overlay or application owns GPIO12 or another channel of the same
PWM controller before enabling it.

For R = 1 kΩ and C = 10 µF, τ = 10 ms and fc ≈ 15.9 Hz. At 10 kHz, the
period is 100,000 ns. Ideal unloaded mean output is Vhigh × duty fraction.
At half duty and Vhigh = 3.3 V, small-ripple theory gives about 8.25 mV
peak-to-peak. A 50 ms wait is five time constants and leaves roughly 0.67%
of a step unsettled. Capacitor tolerance, ESR, GPIO levels and measurement
loading change these values. This unbuffered source has about 1 kΩ output
resistance, so a connected load changes both DC voltage and filter response.
Use measured applied voltage or account for the load in later divider tests.

## Verify and configure pin 32 on the physical BeagleY-AI

Use the target's USB terminal. Save any running test before rebooting.

```sh
hostname
uname -m
uname -r
command -v beagle-pwm-export
ls /boot/firmware/overlays/*beagley-ai-pwm*gpio12*
grep -nE 'label|fdt|overlay' /boot/firmware/extlinux/extlinux.conf
ls -l /dev/hat/pwm/ /sys/class/pwm/
```

The architecture must be aarch64. BeagleBoard documents GPIO12 overlays
including k3-am67a-beagley-ai-pwm-epwm0-gpio12.dtbo. Check that exact file
exists on this image. If already configured, keep the existing mapping.
Otherwise back up and edit the active boot entry:

```sh
sudo cp -a /boot/firmware/extlinux/extlinux.conf /boot/firmware/extlinux/extlinux.conf.before-voltage-pwm
sudo nano /boot/firmware/extlinux/extlinux.conf
```

Add this path to the active entry's fdtoverlays list, preserving existing
overlays on the same directive. Check that existing overlays do not select
another GPIO12 function or conflict with this PWM controller:

```text
/overlays/k3-am67a-beagley-ai-pwm-epwm0-gpio12.dtbo
```

If the active entry has no fdtoverlays directive, add:

```text
fdtoverlays /overlays/k3-am67a-beagley-ai-pwm-epwm0-gpio12.dtbo
```

Reboot once, then export and inspect:

```sh
sudo reboot
# After reconnecting to the target:
sudo beagle-pwm-export --pin hat-32
readlink -f /dev/hat/pwm/GPIO12
ls -l /dev/hat/pwm/GPIO12/
cat /dev/hat/pwm/GPIO12/polarity
cat /dev/hat/pwm/GPIO12/enable
cat /dev/hat/pwm/GPIO12/duty_cycle
```

The helper/path scheme follows BeagleBoard's image tooling. If this image
does not provide it, inspect its helper and sysfs controller mapping before
continuing. Do not substitute an arbitrary pwmchip number. The C command
requires the resolved channel's period, duty_cycle, polarity, and enable
attributes. A disabled channel or an enabled zero-duty channel with normal
polarity is required. It refuses to take over an active nonzero output.

## Build and bench command

From the source checkout on the target, using its native compiler:

```sh
mkdir -p build-pwm
cc -std=c11 -O2 -Wall -Wextra -Werror -Wpedantic \
  -Ihal/include hal/src/pwm.c board3/pwm_output.c -lm -o build-pwm/pwm_output
./build-pwm/pwm_output --help
sudo ./build-pwm/pwm_output --channel /dev/hat/pwm/GPIO12 --frequency 10000 --duty-percent 0 --seconds 5
sudo ./build-pwm/pwm_output --channel /dev/hat/pwm/GPIO12 --frequency 10000 --duty-percent 50 --seconds 5
sudo ./build-pwm/pwm_output --channel /dev/hat/pwm/GPIO12 --frequency 10000 --duty-percent 100 --seconds 5
```

Measure pin 32 with an oscilloscope or logic analyzer for frequency and duty.
Measure the filtered node with a meter. The requested unloaded means are
approximately 0 V, 1.65 V and 3.3 V. These are predictions. The CLI reports
requested nanoseconds and does not claim voltage or frequency measurements.

The output returns to enabled 0% duty on completion or SIGINT/SIGTERM.
Linux does not guarantee the level of a disabled PWM. Keeping normal-polarity
PWM enabled at zero duty requests an inactive LOW. The RC capacitor still
needs time to discharge. SIGKILL, power loss and kernel faults cannot run
userspace cleanup. Verify the actual idle level before connecting a circuit.

## Driver API and failure behavior

Pwm_init, Pwm_setFrequency, Pwm_setDutyCycle, Pwm_enable, Pwm_disable, and
Pwm_cleanup return bool and preserve errno on failures. Duty is a fraction
from 0 to 1. Frequency is finite, from 1 Hz to 1 MHz, subject to driver
acceptance and hardware rounding. Frequency updates first remove duty and
disable the channel before applying a valid new period/duty combination.
Call cleanup after any post-init failure.

One process/thread owns a Pwm handle. All clients for this channel must use
the same advisory lock file (default /run/lock/circuitcheck-pwm-hat32.lock).
Do not remove that file while a process is running. External sysfs tools and
kernel consumers do not honor this lock. It does not arbitrate the existing
UDP tests; run this command on an idle bench until controller integration.

CLI exit codes are 0 for completion, 2 for input/I/O failure, and 130 for a
handled interrupt. Cleanup errors override an interrupted result with 2.

## Host validation and next task

```sh
cmake -S . -B build-sim -DENABLE_HARDWARE=OFF -DBUILD_TESTING=ON
cmake --build build-sim
ctest --test-dir build-sim --output-on-failure
```

All three suites passed during development, including file-backed PWM
conversion, validation, active-channel refusal, concurrent ownership,
signal cleanup and I/O failures. The PWM executable always accesses the
selected channel, even when the existing ADC HAL is built simulation-only.
File fixtures do not emulate the kernel PWM driver or prove electrical timing.

Hardware checklist, still pending:

- Confirm installed overlay, resolved device path, pin ownership and normal polarity.
- Verify 10 kHz, 0/50/100% duty, and filtered voltage against a meter/scope.
- Check 0% idle after normal exit, Ctrl+C and SIGTERM.
- Verify permissions and repeat invocation, including rejection of active ownership.
- Record actual R, C, supply voltage, ripple, settling, target image and commands.
- Repeat the existing divider, RC and optical PWM tests after the overlay change.

The next single task is this Phase 1 board check. After it passes, Phase 2
can add ADC feedback and target-versus-measured voltage with coordinated
hardware ownership.

References:

- https://docs.beagleboard.org/boards/beagley/ai/demos/using-pwm.html
- https://docs.kernel.org/driver-api/pwm.html
