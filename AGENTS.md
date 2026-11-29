# CircuitCheck — coding agent instructions and development roadmap

## Mission and priorities
Build a reliable BeagleY-AI circuit characterization and fault-diagnostic instrument for ENSC 351. Target the A-range rubric through integrated embedded complexity and verified physical behavior, not code volume or cosmetic UI. Do not claim a grade or hardware success before evidence exists. The existing C11 application is the baseline; extend it incrementally.

## Agent workflow (mandatory)
- Read this file, README.md, docs/verification.md, CMakeLists.txt and relevant source/tests before changing anything. Inspect git status and current branch; preserve teammates' work and never reset, force-push or overwrite unrelated changes.
- Work on the first incomplete milestone below. Before editing, state the goal, files, hardware assumptions, and acceptance tests. Implement one small vertical slice, not every milestone at once.
- Keep existing CLI flags, exit codes, hardware/simulation separation and cleanup behavior compatible. Use app/ for diagnostics, hal/ for device access; keep dependencies minimal and follow existing C11/CMake conventions.
- Build and run regression tests after each change. Add tests for new behavior, invalid inputs and failure paths. Do not weaken tests to obtain a pass.
- Update this checklist and README/docs when behavior changes. Record commands, actual results, unresolved issues, and the exact next task. Distinguish implemented, host-verified and board-verified. Never mark board verification complete from simulation.
- Stop after each milestone, summarize changes and evidence, and request the human to validate hardware or approve the next milestone. Do not commit/push implementation changes without the team's request. Prefer focused branches and reviewable commits.

## Current baseline (observed on main)
- MCP3208 SPI ADC via Linux spidev; GPIO via libgpiod; divider, RC charging/discharging and optional GPIO loopback.
- Timestamped RC CSV, threshold interpolation, endpoint and timing-gap validation, deterministic independent simulation and injected faults, CTest smoke tests.
- Standalone browser prototype in docs/circuitcheck/index.html; not connected to live hardware.
- No acquisition threads, persistent run history, or R5 integration described in README.
- Physical verification of the current complete feature set remains a human task; check actual board logs.

## Hardware and safety constraints
- Existing MCP3208 (DIP-16), 3.3 V supply/reference and common ground; CH0 divider, CH2 RC, GPIO22 drive (physical pin 15), SPI CE0. Verify board/chip/pin mapping against README and actual hardware before use.
- Baseline divider: 10k/10k; RC: 50k and 10 uF, tau about 0.5 s. Preserve existing wiring where possible. Power off before rewiring. Never connect a GPIO output directly to ground, supply, another driven output, or an ordinary speaker. Use current-limiting resistance and appropriate driver circuitry.
- Do not introduce I2C, extra ICs, R5 pin routing or other hardware assumptions without confirming availability. Do not silently edit boot configuration, device tree, privileges or system services. Never exceed 3.3 V input limits.
- SPI source impedance/acquisition settling, measured VREF, resistor/capacitor tolerance and GPIO voltage must be considered. No unsupported claims about sample-rate accuracy or hard real-time behavior.

## Milestone 0 — preserve and verify baseline (P0)
- [ ] Run host baseline commands below and record results; inspect compiler warnings.
- [ ] On board, confirm architecture, SPI device and GPIO access; execute divider, RC and (separate wiring) loopback.
- [ ] Capture nominal and intentionally incorrect divider/RC readings and CSVs. Use README's safe resistor-change method; no direct shorts.
- [ ] Record measured supply/reference, wiring, expected/measured values and limitations in docs/verification.md.
**Gate:** existing smoke tests pass; physical evidence recorded or explicitly blocked with reason. Do not wait for hardware to develop subsequent host-testable code, but label it unverified.

## Milestone 1 — component measurement and diagnostic reasoning (P0)
- [ ] Add resistance measurement using known upper reference resistor: Rx = Rref * Vnode / (Vs - Vnode). Add a CLI mode and validated parameters consistent with current CLI.
- [ ] Add capacitance estimation using existing RC acquisition: C = tau / Rknown. Report charging/discharging estimates and discrepancy; no unique R/C identification from tau alone.
- [ ] Add structured fault categories (nominal, near-ground, near-supply, ratio mismatch, RC fast/slow, unstable, acquisition error). Distinguish suspected causes from confirmed measurements. Return UNKNOWN/ambiguous where appropriate.
- [ ] Handle near-rail division, invalid reference values, nonfinite numbers, missing threshold crossings and ADC/GPIO failures without fabricated results. Preserve exit codes 0/1/2/130 and cleanup.
- [ ] Extend independent simulator with representative component values and faults; ensure expected values do not alter simulated physical truth.
**Gate:** tests verify known synthetic values, boundary cases, nominal and faulty circuits; document measurement range and uncertainty. Board test against measured/reference components when available.

## Milestone 2 — concurrent acquisition and timing characterization (P0)
- [ ] Extract an acquisition worker and bounded sample queue/ring buffer with pthread mutex/condition variable (or justified equivalent). Keep one owner of SPI and GPIO sequencing; analysis/logging/network consumers must not contend for raw devices.
- [ ] Use CLOCK_MONOTONIC and absolute deadlines where appropriate; timestamp actual acquisition, record requested period, observed gaps, mean/max/p95 jitter, dropped samples and deadline misses.
- [ ] Define backpressure/overflow behavior and graceful cancellation; keep hardware safe on errors and SIGINT/SIGTERM. Avoid holding locks during blocking I/O.
- [ ] Add continuous capture mode with finite duration/sample limit and CSV; retain existing single-test workflows. Test buffer overflow, shutdown, injected I/O failure and concurrent consumers.
- [ ] Compare idle vs CPU-load acquisition on board; report actual timing statistics. Ordinary Linux is not hard real-time; do not promise exact sampling rates.
**Gate:** regression suite passes, no hangs on cancellation, bounded memory, documented measured timing results or explicit hardware blocker.

## Milestone 3 — live diagnostic service and UI integration (P0)
- [ ] Expose structured test results and timestamped samples through a small local HTTP/JSON or WebSocket/SSE service. Prefer reusing existing C application via a controlled interface rather than rewriting diagnostics in JavaScript.
- [ ] One test at a time, validated parameters, explicit busy/error states, bounded payloads, no arbitrary shell commands. Default bind localhost; only enable LAN access explicitly on trusted networks. Never run the entire web server as root to access SPI.
- [ ] Connect existing dashboard to real samples/results; show source (hardware vs simulation), acquisition state, measured vs expected values, fault explanation, live waveform, timing stats and test history.
- [ ] Save run metadata and CSV/JSON results with unique IDs; mark partial/error runs. Keep demo usable from CLI if networking fails.
- [ ] Test malformed requests, overlapping requests, disconnected clients, simulated results and actual board-to-laptop connectivity.
**Gate:** laptop can initiate a permitted test and see actual board measurements when hardware is available; otherwise demonstrate explicitly labeled simulation and record network/hardware gap.

## Milestone 4 — R5 deterministic stimulus and RC response (P1, only after P0 stable)
- [ ] First inspect course R5 examples, firmware deployment, IPC/shared-memory mechanisms, and verified output pin ownership. Confirm pin routing and Linux/R5 resource access before coding hardware changes.
- [ ] Implement bounded-frequency square-wave stimulus with safe stop/default-low and command acknowledgment. Use existing course tooling; isolate firmware from Linux build.
- [ ] Add Linux control interface and test no-response/timeouts. Measure R5 period/jitter independently with available instrumentation or GPIO timestamp capture; distinguish stimulus timing from Linux ADC sampling.
- [ ] Add low-frequency RC response sweep with measured input and output or calibrated stimulus. For square-wave excitation, compare fundamental amplitude/phase using sufficiently sampled coherent data, not raw peak-to-peak against sinusoidal theory.
- [ ] Compare against |H(f)| = 1/sqrt(1+(2*pi*f*R*C)^2), fc = 1/(2*pi*R*C). Existing 0.5 s RC has fc about 0.318 Hz; choose suitable sweep frequencies and acquisition duration. Check anti-aliasing, sample timing and settling.
**Gate:** verified output timing, safely controlled stop, measured response and stated uncertainty. If R5 access is blocked, document and keep Linux stimulus as a labeled fallback; never pretend it is R5.

## Milestone 5 — polish and demonstration (P0 before submission)
- [ ] Produce a wiring/architecture diagram, build/run instructions, feature matrix and FMEA with causes, effects, detection and mitigation.
- [ ] Record physical nominal and safe fault cases, compare estimates to multimeter/component references, show timing statistics and repeatability.
- [ ] Demonstration sequence: nominal divider -> incorrect ratio -> nominal RC -> altered R/C -> live dashboard -> acquisition timing comparison -> R5 sweep if verified.
- [ ] Run full regression suite, audit warnings, document known limitations and save evidence. Prioritize working end-to-end features over unfinished extras.
**Gate:** repeatable demo, reproducible commands, honest verification evidence and no regression in existing tests.

## Optional only after core gates
- GPIO edge-event button with debounce, LED status, USB/HDMI audio announcements or PWM buzzer with safe driver.
- Additional sensors, custom switching hardware or a second networked board only if available and justified.
- Avoid spending the remaining deadline on web styling, unnecessary dependencies, speculative kernel drivers or large rewrites.

## Host test commands (from repository root)
```sh
cmake -S . -B build-sim -DENABLE_HARDWARE=OFF -DCMAKE_BUILD_TYPE=Debug
cmake --build build-sim
ctest --test-dir build-sim --output-on-failure
./build-sim/app/board_diagnostics --simulate --test all
./build-sim/app/board_diagnostics --simulate --test rc --fault rc-fast
```
The fault command is expected to return circuit-failure exit status 1, not 0. Use unique paths for CSV output. Consult README for physical commands and wiring; never run board commands on an incompatible host.

## Handoff template (fill after each milestone)
- Milestone / status:
- Files changed:
- Commands and observed results:
- Host verified:
- Board verified (evidence or blocker):
- Known limitations / risks:
- Next single task:

## Start here
Begin with Milestone 0: inspect the baseline, run host regression tests, and prepare the physical verification checklist. Then move to the resistance measurement slice of Milestone 1. If the deadline is tight, complete P0 milestones and physical evidence before attempting R5. Update this file as actual work progresses.
