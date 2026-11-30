# Board 1 NeoPixel diagnostics

## Architecture

The optional Linux publisher reads the controller's existing `STATUS` on
loopback UDP port 35100 five times per second. The controller remains the
single source of truth. Its executable, UDP schema, state machine, audio
service, dashboard, and Wi-Fi need no changes. A separate systemd unit opens
the RPMsg character endpoint on the verified MCU R5. The kernel and OpenAMP
own the shared buffers, virtqueues and mailbox notifications. The publisher
uses a nonblocking write and a bounded localhost query. It discards failed
writes and retries, so a missing R5, a busy endpoint or a disconnected strip
cannot stall the controller.

The Cortex-R5F receives complete datagrams. The wire specification is in
`neopixel/protocol.h`. It has a magic number, version, state, brightness,
sender session, monotonically increasing sequence, and a token for the current
test. Layout is explicitly little endian with no native struct cast. OpenAMP
and Linux order and publish the virtqueue buffers. The R5 build disables data
cache and retains instruction cache. The receiver copies validated snapshots
under a Zephyr spinlock. Duplicate and out-of-order packets from the same
session do not refresh the deadline. After 1.5 seconds without a fresh snapshot
the R5 shows stale amber, even if the Linux publisher has crashed. An
unreachable controller generates a stale message from an otherwise live
publisher. A graceful publisher stop sends off.

### Status priority

System errors and unconfirmed cleanup override all diagnostic results, followed
by station disconnection. A completed electrical verdict requires both
cleanup confirmations and a valid measurement PASS or FAIL. On reconnection
the most recent terminal result can be shown again. Interim states shorter
than the polling interval can pass without a visible animation. The final
result is retained by the controller and remains visible until a new test or
a higher priority condition.

| State | Display |
| --- | --- |
| Startup | Slow purple breathing |
| Ready | Dim solid green |
| Preparing or arming | Blue pulse |
| Running | Moving blue highlight, or a blue pulse with one pixel |
| Diagnostic pass | Three green pulses, then solid green |
| Diagnostic fail | Three red pulses, then solid red |
| Station disconnected | Slow amber pulse |
| Cancelled with confirmed cleanup | Orange double pulse, then dim orange |
| Execution, communication or cleanup error | Red and amber alternating |
| Controller stale | Dim amber pulse |
| Publisher shutdown | Off |

## Verified Board 1 resources

- MCU core Linux name `79000000.r5f`, offline during inspection, stock
  selection `j722s-mcu-r5f0_0-fw`. The loader finds this name through sysfs,
  checks both live device-tree memory phandles and refuses an occupied core.
  It never selects the separate attached R5.
- Zephyr target `beagley_ai/j722s/mcu_r5f0_0`. Board 1's MCU R5 device tree
  reserves the DMA/virtqueue region `0xa1000000`, size `0x100000`, and the
  firmware region `0xa1100000`, size `0xf00000`, both `no-map`. Zephyr places
  its resource table at `0xa1100000` and the application in the remainder from
  `0xa1200000`. Linux accesses the reserved buffers through RPMsg. No
  application uses `/dev/mem`.
- Header **physical pin 16** is **GPIO23**, SoC ball **B5**, mux mode **7**,
  MCU domain **GPIO0 line 7**. It appeared as unused input in Board 1's
  `gpioinfo`. Recheck before enabling. The firmware overlay supplies the
  MCU pinctrl setting. It disables the R5's default UART1 so the firmware
  doesn't drive header pins 8 and 10.

Reference material includes the [official BeagleY-AI pinout](https://pinout.beagley.ai/pinout/gpio),
[BeagleY-AI Zephyr board documentation](https://docs.zephyrproject.org/latest/boards/beagle/beagley_ai/doc/index.html),
[TI J722S pinmux definitions](https://software-dl.ti.com/jacinto7/esd/processor-sdk-rtos-j722s/10_01_00_04/exports/docs/mcu_plus_sdk_j722s_10_01_00_22/docs/api_guide_j722s/pinmux_2j722s_2pinmux_8h_source.html)
and the [SFU R5 course guide](https://opencoursehub.cs.sfu.ca/bfraser/grav-cms/cmpt433/guides/files_byai/R5Guide.pdf).
The OpenAMP initialization in `transport.c` is adapted from the
[Zephyr resource-table sample](https://docs.zephyrproject.org/latest/samples/subsys/ipc/openamp_rsc_table/README.html).
Its attribution and Apache-2.0 license accompany the source.

## LED hardware and timing qualification

**Board 1's LED family is SK6812. Confirm the module voltage, variant and
pixel count before enabling it.** The two bench profiles use eight pixels
as a placeholder and default to 20% brightness, with a 25% software ceiling.
The RGB profile sends 24 bits in GRB order. The RGBW profile sends 32 bits
in RGBW order as shown in the OPSCO Rev. 01 datasheet. Some modules may
need another order, such as GRBW. Set `CONFIG_CC_PIXEL_COUNT` (1–64) and
`CONFIG_CC_PIXEL_ORDER` in a Zephyr configuration fragment to match the
module. The white test uses only the W byte in the four-channel profile.

The module's datasheet determines its supply voltage, maximum current and
input logic threshold. Once those match a 5 V topology, use a regulated
5 V supply sized for the module's full rated current. Connect its ground to
BeagleY-AI header GND (pin 14), the module's GND and the buffer's GND. Connect
header pin 16 to the input of a 5 V TTL-threshold buffer such as a 74AHCT125,
then route the buffer output through a 330 Ω series resistor to the module's
**DIN**. Power that buffer from the module supply, use its active-low enable,
and keep DIN low when disabled. Follow the module datasheet for local supply
decoupling. Connect the module's supply from the external supply and keep
5 V out of the BeagleY-AI GPIO. This is a candidate wiring topology for a
confirmed 5 V module. Use the actual module pin labels and voltage rating.

The R5 initializes the output low and sends the bytes MSB first. It calibrates
the processor cycle counter against the MCU DMTIMER with a 25 MHz reference
assumption. Both profiles target a single-wire 800 kHz signal with 300 ns high
for 0, 600 ns high for 1, and a nominal 1.25 µs bit period. The configured
low reset interval defaults to 350 µs and cannot be set below 80 µs.
Measure actual pulse widths, low times and reset at DIN
with a logic analyzer before approving the LED model. Bus write latency,
the timer clock and the board's pad state need hardware confirmation. The
R5 masks interrupts only during a pixel frame, skips identical frames, and
sleeps between frames. Linux scheduling does not time individual pulses.
The reference clock follows the [course author's BeagleY-AI observation](https://forum.beagleboard.org/t/making-use-of-r5-on-beagley-ai/38062/28).
The nominal values come from the [SK6812 RGB datasheet](https://cdn-shop.adafruit.com/product-files/1138/SK6812%20LED%20datasheet%20.pdf)
and the [OPSCO SK6812RGBW Rev. 01 datasheet](https://cdn-shop.adafruit.com/product-files/2757/p2757_SK6812RGBW_REV01.pdf).

## Build locally

Use Zephyr v4.3.0 and Zephyr SDK 0.17.4 with the ARM toolchain. In an isolated
work directory with Git, CMake, Python venv and make or Ninja:

```sh
python3 -m venv ~/cc-zephyr-env
. ~/cc-zephyr-env/bin/activate
pip install west
west init -m https://github.com/zephyrproject-rtos/zephyr --mr v4.3.0 ~/cc-zephyr
cd ~/cc-zephyr
west update cmsis cmsis_6 hal_ti open-amp libmetal
pip install -r zephyr/scripts/requirements-base.txt
west sdk install --version 0.17.4 --toolchains arm-zephyr-eabi
cc_repo=/home/mosman/ensc351/CircuitCheck-Shared
cc_profile=sk6812-rgb # or sk6812-rgbw
west build -p always -b beagley_ai/j722s/mcu_r5f0_0 \
  -d "$cc_repo/build-neopixel/$cc_profile" "$cc_repo/neopixel/firmware" -- \
  "-DEXTRA_CONF_FILE=$cc_repo/neopixel/firmware/profiles/$cc_profile.conf"
```

The product is `build-neopixel/$cc_profile/zephyr/zephyr.elf` in the
CircuitCheck checkout. Copy the chosen profile to a separate configuration
file and add the confirmed pixel count and order before final deployment.
The Linux publisher uses Python 3's
standard library. To compile the existing ARM64 controller and run software
tests on the build host:

```sh
./controller/scripts/build_deploy_arm64.sh --build-only
cmake -S . -B build-controller -DENABLE_HARDWARE=OFF -DBUILD_TESTING=ON
cmake --build build-controller -j4
ctest --test-dir build-controller --output-on-failure
```

## Stage and activate only after approval

From the repository on the VM, copy the sources and ELF without replacing
the controller:

```sh
mkdir -p /tmp/cc-neopixel-stage
cc_profile=sk6812-rgb # select the verified profile
tar -cf /tmp/cc-neopixel-stage/sources.tar neopixel/publisher.py deploy/neopixel deploy/systemd/circuitcheck-neopixel.service
ssh -F /dev/null mosman@192.168.7.2 'mkdir -p ~/cc-neopixel-stage'
scp -F /dev/null /tmp/cc-neopixel-stage/sources.tar \
  "build-neopixel/$cc_profile/zephyr/zephyr.elf" \
  mosman@192.168.7.2:~/cc-neopixel-stage/
```

On Board 1, after the hardware and service window are approved:

```sh
cd ~/cc-neopixel-stage
tar -xf sources.tar
sudo ./deploy/neopixel/install.sh "$PWD/zephyr.elf"
sudo python3 /usr/local/libexec/circuitcheck/remoteproc.py inspect
sudo gpioinfo | grep -F '"GPIO23"'
```

Confirm the core is offline, the GPIO line is free, and the installed module
matches the build profile. The staging script refuses to overwrite a different
firmware file and keeps the stock firmware intact. The service remains
disabled with `NEOPIXEL_ENABLED=0`. After confirming the wiring and safe test
window, enable it:

```sh
sudo sed -i 's/^NEOPIXEL_ENABLED=0$/NEOPIXEL_ENABLED=1/' /etc/circuitcheck/neopixel.env
sudo systemctl enable --now circuitcheck-neopixel.service
sudo systemctl status circuitcheck-neopixel.service --no-pager
sudo journalctl -b -u circuitcheck-neopixel.service --no-pager
```

The unit starts only its verified MCU core and waits for the matching RPMsg
character endpoint to appear. The controller never waits for this service.
If no endpoint appears, verify the boot journal, MCU state, resource table,
and whether the kernel bound `rpmsg_chrdev`. Linux may display the channel
under `/sys/bus/rpmsg/devices`. An LED with no output can also indicate
wire direction, power, ground, pinmux or timing. Use the manual display test
and scope at DIN. A physically unplugged strip has no feedback channel and
cannot be detected electrically by this implementation.

### Bench colors and animation

Stop the NeoPixel publisher while the MCU firmware remains running. Select
one of `red green blue amber purple white off animation identify`. The
`identify` mode prints and displays red, green, blue, white, and a moving
color pattern, then clears the strip:

```sh
sudo systemctl stop circuitcheck-neopixel.service
sudo python3 /usr/local/libexec/circuitcheck/publisher.py \
  --core 79000000.r5f --brightness 20 --manual identify --seconds 10
sudo systemctl start circuitcheck-neopixel.service
```

If each addressed pixel shows the same color but two primary colors are
consistently swapped, adjust the wire order. If colors shift from pixel
to pixel or the white test produces colored pixels, check 24-bit versus
32-bit framing. Count the physical pixels and confirm every one is addressed
with the final pixel-count setting. A single pixel may need its datasheet or
an analyzer to distinguish format conclusively.

After scoping the waveform, observe startup, reconnect, RC PASS, a known
diagnostic FAIL, cancellation, and a station error during a scheduled bench
test. Verify that the audio and dashboard continue operating. To check
freshness without disrupting diagnostics, kill only the publisher during a
bench window and allow at least 1.5 seconds without updates. Temporarily stop
its automatic restart for that test, then restore the unit settings.

### Rollback

Use the approved maintenance window. The publisher sends off when it stops.
If the publisher was unavailable, send the manual off cue first where possible.

```sh
sudo systemctl disable --now circuitcheck-neopixel.service
sleep 1
sudo python3 /usr/local/libexec/circuitcheck/remoteproc.py stop
sudo sed -i 's/^NEOPIXEL_ENABLED=1$/NEOPIXEL_ENABLED=0/' /etc/circuitcheck/neopixel.env
```

The loader stops only the firmware it selected and restores the recorded
selection. It does not start the previous firmware. The service and staged
files can be removed after cleanup. If the strip is separately powered and the
core can't send an off cue, disconnect the strip's supply at the end of the
maintenance procedure to clear any latched display.

## Engineering contribution

The project separates three independent workloads. Linux coordinates diagnostic
state and networking, the audio service speaks events, and Zephyr on the R5
generates submicrosecond GPIO pulses and animations. The integration
uses reserved cross-core shared memory, ordered descriptor handoff,
cross-core notifications, snapshot validation and watchdog-style freshness.
Host tests verify mapping and protocol behavior. The R5 build verifies the
software and linker layout. Neither establishes the physical waveform or
on-board RPMsg operation until the approved hardware test.
