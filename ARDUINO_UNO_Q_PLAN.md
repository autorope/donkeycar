# Plan: run donkeycar on the Arduino Uno Q

**IN PROGRESS — 23 / 30 tasks.**

Phase 0 ▓▓▓ · Phase 2 ▓▓▓ · Phase 3 ░░░ · Phase 4 ░░ · Phase 5 ▓▓▓▓▓▓▓░ · Phase 6 ▓▓▓▓▓▓▓▓▓▓░

> Convention: tick a box in §4 in the same commit that does the work, so the
> checklist and the git history never disagree. Update the counter above too.

---

## 1. Where things stand

### 1.1 The board

Verified over ssh against a real board on 2026-09-07:

| | |
|---|---|
| OS | Debian 13 (trixie), `6.16.7` kernel |
| Arch | aarch64, 4× Kryo-V2 (Qualcomm QRB2210) |
| RAM | 3.6 GB total, ~750 MB available (App Lab + chromium hold ~2.8 GB) |
| Disk | 9.8 GB root, **2.4 GB free** |
| Python | system CPython 3.13.5; venv at `~/env` (`include-system-site-packages = true`) |
| uv | 0.12.10 at `~/.local/bin/uv` |
| Camera | `1b3f:1162` Macally mZoomCam on `/dev/video0` |
| I2C | `/dev/i2c-0`, `-1`, `-2` — all `root:i2c 0660` |
| GPIO | `/dev/gpiochip0..2` (libgpiod; **no** sysfs, **no** RPi.GPIO) |
| SPI | `/dev/spidev0.0`, `root:root 0600` |

`donkeycar 5.4.dev1` is installed editable from
`/home/arduino/projects/donkeycar`, now on branch `arduino-uno-q` at
`ba25266b` (same commit as the Mac).

### 1.2 What already works, verified on the hardware

- **Install**, after `sudo apt-get install build-essential python3-dev`.
  The only thing that needed a compiler was `spidev`, which has no wheel and
  arrives via `Adafruit_PCA9685` → `Adafruit-GPIO` → `spidev`. Everything
  else in `[pi,dev]` resolved to prebuilt aarch64 wheels.
- **Inference.** `ai-edge-litert 2.2.0` imports, so `interpreter.TfLite` and
  a `.tflite` autopilot are viable. No tensorflow needed on the car.
- **Camera.** OpenCV opens `/dev/video0` and returns 640×480×3 frames. That
  makes `CAMERA_TYPE = "CVCAM"` (→ `donkeycar.parts.cv.CvCam`) the correct
  choice, and it needs no new code. Note `WEBCAM` is the wrong choice here:
  `parts/camera.py:Webcam` is built on pygame, which no extra installs.

So the camera → inference → recording path is already supported. The gaps are
all in the actuator/I2C layer and in the install extra itself.

### 1.3 The four real blockers

**(a) `Adafruit_PCA9685` needs a C compiler.** It is Adafruit's deprecated
pre-Blinka library and the sole reason a bare Uno Q image cannot
`uv pip install -e ".[pi]"`. Its replacement,
`adafruit-circuitpython-pca9685`, is pure Python and pulls no new
dependencies on this board (verified: `adafruit-blinka`,
`-busdevice`, `-register` were already present, and **no** `spidev`).

**(b) Blinka does not recognise the Uno Q.** This is the interesting one:

```
adafruit_platformdetect: chip.id = None, board.id = None
>>> import board
  ... your board may not yet be supported. Please open a New Issue ...
```

So the whole `board` / `busio` entry point is unavailable, which would break
`adafruit_pca9685` — and today breaks `parts/imu.py`, `parts/lidar.py` and
`parts/oled.py`, all of which `import board`.

Forcing a generic board **does not rescue it.** With
`BLINKA_FORCECHIP=GENERIC_X86 BLINKA_FORCEBOARD=GENERIC_LINUX_PC` you do get
`board.SCL` / `board.SDA`, but constructing the bus then dies:

```
busio.I2C(board.SCL, board.SDA)
ImportError: cannot import name 'i2cPorts' from 'microcontroller.pin'
```

This matters for branch `1177-update-i2c-driver-for-bookwork`, which already
migrates the PCA9685 driver but does it via `busio.I2C(board.SCL, board.SDA)`
— that approach will not work on the Uno Q as written. See §2.

What *does* work is going one layer down, addressing the bus by number:

```python
from adafruit_blinka.microcontroller.generic_linux.i2c import I2C
I2C(2)            # OK, no board detection involved
```

That object is 3 methods short of the `busio.I2C` API the CircuitPython
drivers require:

| `busio.I2C` | `generic_linux.i2c.I2C` |
|---|---|
| `readfrom_into`, `writeto`, `writeto_then_readfrom`, `scan` | present |
| `try_lock`, `unlock`, `deinit` | **missing** |

Hence a ~20-line shim (§1.4) rather than a fork of Blinka. Addressing by bus
number is also a better fit for donkeycar than `board.SDA` ever was, because
the bus number is already part of the pin id: `"PCA9685.1:40.1"` is
*provider.busnum:address.channel*, and `PCA9685_I2C_BUSNUM` is already a
config value that the current `board`/`busio` code in 1177 silently ignores.

**(c) The Arduino header pins belong to the MCU, not Linux.** This is the
one that changes the architecture, and it was only settled by wiring a real
PCA9685 up. The UNO-shaped header — including the SDA/SCL pins — is owned by
the STM32U585, so a device on it is invisible to Linux `/dev/i2c-*` no matter
what the Linux-side code does. Four confirmations:

1. App Lab's `unoq-pin-toggle` example maps `D0`–`D21` and `A0`–`A5` to
   *sketch* pins; Linux Python reaches them only through
   `Bridge.call("set_pin_by_name", ...)` into a sketch built on
   `Arduino_RouterBridge.h`.
2. The board's Zephyr overlay declares `i2cs = <&i2c2>, <&i2c4>, <&i2c3>`
   under its `arduino` node, and `libraries/Wire/Wire.cpp` maps that array to
   `Wire`, `Wire1`, `Wire2` in order.
3. The Linux-side Python API (`arduino.app_peripherals`) offers speaker,
   microphone, camera and remote_sensor — **no I2C at all**.
4. Empirically: with the PCA9685 wired to the header and powered, a Linux
   rescan was byte-for-byte unchanged, while a scan from an MCU sketch found
   it immediately (see §6).

So no amount of Linux-side I2C code can reach a header device on this board,
which is why this branch carries none: the route has to go through the MCU.
That is §6, and §2 explains where the Linux-side I2C work went.

**(d) No GPIO story.** `RPi.GPIO` and `pigpio` are both Pi-only, so
`PinProvider.RPI_GPIO` and `PinProvider.PIGPIO` are dead on this board. Only
`PinProvider.PCA9685` is reachable. That is enough for
`PWM_STEERING_THROTTLE` (a standard RC car: servo + ESC on a PCA9685), which
is the target configuration. (Since then, Phase 6 added `PinProvider.UNOQ`
for the header pins; a provider for the SoC's own GPIO was dropped, see 4.2.)

### 1.4 The `unoq` extra

```toml
unoq = [
    "msgpack",                  # to talk MsgPack-RPC to arduino-router
    "ai-edge-litert>=2.1.4",
    "opencv-contrib-python",
    "matplotlib",
    "pandas",
    "plotly",
    "albumentations",
]
```

Differences from `pi`, and why:

- **No PCA9685 driver and no `adafruit-circuitpython-*` at all.** The header
  belongs to the MCU (§1.3c), so no I2C device on it is reachable from Linux,
  and `import board` raises here anyway (§1.3b). Installing those drivers
  would mean shipping packages that cannot work.
- **`msgpack` added.** It is the only thing needed to reach the MCU; see §6.1.
- **`gpiozero` dropped.** Nothing under `donkeycar/` imports it, and its pin
  factories are Pi-only.
- **`kivy` and `kivy-garden.matplotlib` dropped.** They are only for
  `donkey ui`, which belongs on the training machine, and cost ~250 MB on a
  board with 2.4 GB free. Both install and import fine if wanted.
- **`pandas-stubs` dropped** — a typing-only dependency, `dev`'s business.

## 2. The PCA9685 work lives on another branch

An earlier version of this plan had a Phase 1 that replaced the deprecated
`Adafruit_PCA9685` with the CircuitPython driver across `pins.py` and
`actuator.py`, plus an `ExplicitBusI2C` that opened a bus by number so the
driver would work on boards Blinka cannot detect.

**None of that is needed here, and it has been moved out.** The Uno Q's
header belongs to its MCU (§1.3c), so there is no Linux-side I2C to reach a
PCA9685 on, and the MCU emits the servo pulses itself (§6.3). This branch
therefore leaves `pins.py` and `actuator.py` exactly as `main` has them.

That work was worth keeping, though — it is a Raspberry Pi and Jetson Nano
improvement that stands on its own, and it is what
`1177-update-i2c-driver-for-bookwork` set out to do. It now lives on
**`pca9685-circuitpython-driver`**, branched from `main`, where it:

- retires the deprecated library in `pins.py`, `actuator.py` and the `pi` and
  `nano` extras
- removes the last C-toolchain requirement from `[pi]`, since
  `Adafruit_PCA9685` was what pulled `Adafruit-GPIO` → `spidev`
- fixes two real bugs: `pca9685()` never wrote into its `_pca9685` cache, so
  the board re-initialised on every call and the frequency-conflict check
  could never fire; and `OutputPinPCA9685` derived from `ABC` rather than
  `OutputPin`
- adds 49 tests, where that provider previously had none that ran off a Pi

It needs its own review and a regression run on a real Pi car before merging.
Nothing on this branch depends on it.

## 3. Open hardware questions

None of these block Phases 0–1, but all block Phase 3:

- **~~Which `/dev/i2c-N` is on the Arduino headers?~~ Answered: none of
  them.** The headers are MCU-owned (§1.3c). On the Linux side, `i2c-0` is
  quiet, `i2c-1` carries eight SoC-internal peripherals
  (`0x2a 0x2c 0x38 0x39 0x3d 0x3f 0x42`, plus `0x58` bound by a kernel
  driver) and must be left alone, and `i2c-2` ACKs all 112 addresses — no
  pull-ups, nothing attached, and no known connector. The PCA9685 lives on
  the MCU's `Wire2` (`i2c3`, PC0/PC1) at `0x40`.
- **Level shifting.** The header I2C is 3.3 V (STM32 side). A PCA9685
  breakout tolerated it fine at `Wire2`, but confirm before relying on it.
- **Servo/ESC power.** The PCA9685 needs its own V+ rail; do not try to feed
  a steering servo from the board.
- **`arduino` is not in the `i2c` group.** Confirmed: `open('/dev/i2c-1')`
  fails with `EACCES`. The group exists (gid 106) and is empty. Phase 0.2.

---

## 4. The checklist

### Phase 0 — install path

- [x] **0.1** Add the `unoq` extra to `pyproject.toml` per §1.4.
- [x] **0.2** Add `ARDUINO_UNO_Q_SETUP.md`: the `build-essential
      python3-dev` finding and why it is no longer needed after 0.1,
      `usermod -aG i2c arduino`, the `i2c-tools` hint, and the §3
      power/level-shift warnings. (Not `docs/`: that directory was removed
      from the repo in #875, and root-level `*_MIGRATION.md` is the
      surviving convention.)
- [x] **0.3** Verify on the board that `uv pip install -e ".[unoq]"` succeeds
      in a *fresh* venv with no usable C compiler, proving 0.1 removed the
      toolchain requirement. Record the result in `ARDUINO_UNO_Q_SETUP.md`.
      (Done by forcing `CC=/bin/false CXX=/bin/false` rather than removing
      `build-essential`, which keeps the board's toolchain intact: 69
      packages resolved, only `donkeycar` built, install clean.)

### Phase 2 — car configuration

- [x] **2.1** `donkey createcar` config defaults for the Uno Q:
      `CAMERA_TYPE = "CVCAM"`, `DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE"`,
      `PCA9685_I2C_BUSNUM` set to whatever §3 resolves to. (Delivered as a
      documented `myconfig.py` block, not a `cfg_unoq.py` template pair:
      nothing about the board needs different *code*, and a template would
      fork ~470 lines of `cfg_complete.py` to change five values. Note
      `arduino_drive` is a different thing — a host driving a separate
      Arduino over Firmata.)
- [x] **2.2** Create a car on the board and confirm `manage.py drive` starts,
      serves the web controller, and streams camera frames — with the
      actuator pins still unwired. (Done with `DRIVE_TRAIN_TYPE = "MOCK"`:
      up in 4s, 20 Hz loop, ~17 distinct MJPEG fps, 68% of one core, no
      errors. Test car left at `~/mycar-unoq` on the board.)
- [x] **2.3** Note in `ARDUINO_UNO_Q_SETUP.md` that `donkey ui` is not
      installed by the `unoq` extra, and how to add kivy if wanted.

### Phase 3 — on-car validation (needs the wired car)

- [ ] **3.1** `donkey calibrate` against the car's real steering linkage and
      ESC, and record the resulting pulse limits. The wide 600-2400 us range
      used to prove the hardware will drive the wheels past their lock.
- [ ] **3.2** Drive and record a tub on the track; check frame rate and the
      thermal/CPU headroom while recording.
- [ ] **3.3** Train off-board, copy a `.tflite` back, and confirm an
      autopilot lap via `interpreter.TfLite`.

### Phase 4 — beyond the minimum (optional, later)

- [ ] **4.1** Reach I2C sensors through the MCU, so `oled.py` and `imu.py`
      can work on this board. (`lidar.py` was listed here by mistake: the
      lidars it supports are serial.) See the design below.
  - [x] **4.1.1** The I2C link: new calls in `arduino/unoq_pins/` and a bus
        object on the Linux side that Adafruit's drivers accept.
        *Verify:* unit tests against the fake bridge. On the board, with a
        PCA9685 on D20/D21: registers read back as written, one at a time and
        in blocks; Adafruit's own PCA9685 driver sets 60 Hz and two pulse
        widths, and the MCU measures them on D8 and D10. An address with
        nothing on it gives an `OSError`. All of it again after an MCU reset.
        With the 30 Hz drive loop running, transfers do not disturb the servo
        pulses, and unplugging SDA or SCL does not reset the MCU.
        (Done 2026-12-15. All of it passed, before and after a reset, with
        writes up to 1,025 bytes and reads up to 250 checked by content. This
        PCA9685's own clock runs 11% fast, 27.78 MHz rather than 25: 60 Hz
        came out as 66.5 Hz until the driver was told so, then pulses were
        within 10 us. Drive loop: 30.0 Hz throughout. SCL held low: each
        transfer blocked for 510 ms, while pin writes took 9.5 ms at most,
        with no failsafe trips or resets, and the bus worked again when
        released. Ed unplugged SDA, then SCL, then SDA, SCL and VCC, during a
        15-minute run: transfers failed with an error at once and worked again
        when the wires were back; the slowest pin write was 13.0 ms, with no
        trips or resets. With VCC out the chip's LED was off but it kept its
        registers, on charge left in a capacitor or power from its signal
        wires, so a device that forgets its settings is not tested. The servo
        pulses themselves were not measured under load; the MCU's timer
        makes them, and only the writes that change them can be late.)
  - [ ] **4.1.2** Let `OLEDPart` and `Bno08xIMU` use it, with a setting in the
        templates and a section in the setup guide.
        *Verify:* unit tests run both real drivers against a fake bus, and a
        template test with the setting on; other boards behave as before. On
        the board, only with the real devices: text on the display, and
        plausible IMU readings with their rate measured.
        (Built 2026-12-16; **open until a real display or IMU is connected.**
        Adafruit's drivers pass against simulated devices, and the setting
        works in the complete template. On the board, with each simulated
        transfer also made for real, at the same length, to the PCA9685, and a
        30 Hz drive loop that never slowed: the IMU driver at its usual 50 ms
        interval never caught up, so the car would have had no readings at
        all. It reads each packet's header twice; answering the second from
        the first, and asking for a reading every 100 ms, gives 10 a second,
        with polls of at most 0.11 s. With the display too, polls took up to
        1.2 s, and pin writes up to 34 ms. The simulated sensor sends one
        reading per packet, the worst case; a real one may do better.)
  - [ ] **4.1.3** MPU6050 and MPU9250. Deferred unless someone has the sensor:
        see the design.

  **Design for 4.1 (approved by Ed, 2026-12-15).**
  - **What is there now (checked 2026-12-15).** The PCA9685 on D20/D21 answers
    at 0x40 and 0x70 on `Wire`. (The earlier scan, in section 6, found it on
    `Wire2`, which is A4/A5.) `import board` fails on this board, but `busio`
    and Adafruit's bus, PCA9685 and SSD1306 drivers all import. They only need
    an object with `busio.I2C`'s methods, so no Blinka support is needed.
  - **Bus object.** `UnoQI2C` in `donkeycar/parts/unoq.py`, with `busio.I2C`'s
    methods: `try_lock`, `unlock`, `scan`, `writeto`, `readfrom_into`,
    `writeto_then_readfrom`, `deinit`. Failures raise `OSError`, as `busio`'s
    do. Nothing is retried: repeating a write is not always harmless.
  - **Setting.** `UNOQ_I2C_BUS = None` keeps today's `board`/`busio` code.
    `0` is D20/D21, `1` the bus the core calls `Wire1` (I2C4, not on the
    header; untested) and `2` is A4/A5, as the core numbers them. An I2C bus
    claims its two header pins, and using them as `UNOQ` pins at the same time
    is an error.
  - **One transfer on the wire, however long.** A bridge request must fit in
    256 bytes. A 128x64 display writes 1,025 bytes at a time and the BNO08x
    driver reads up to 512, and neither survives being cut into separate I2C
    transfers. So the sketch keeps a buffer: the host fills it in pieces, asks
    for one transfer, then collects the reply in pieces. Anything that fits in
    one request takes one round trip. If the MCU resets in between, the
    transfer is refused, not sent with part of the data.
  - **Write-then-read uses a repeated start,** by calling Zephyr's
    `i2c_write_read`. The core's `Wire` ignores the "no stop" argument and
    always sends a stop.
  - **A loose sensor wire must not stop the car.** Zephyr waits up to 500 ms
    for a stuck bus, and our hardware watchdog resets the MCU after 500 ms
    without `loop()`. So these calls must not run in `loop()`, where the pin
    calls run. Plan: register them with `Bridge.provide`, which runs them in
    the bridge's own thread, with the host sending one at a time. This is the
    riskiest part, so build and test it first; if pin calls still stall, use
    a separate thread.
  - **Cost (measured).** The link to the MCU is a 115,200 baud serial line,
    about 11 bytes per ms, and pin writes queue behind whatever is on it. 14
    bytes, as from an IMU, take 10 ms. A full 128x64 display frame takes
    244 ms in 64-byte pieces, so about four a second. Flat out, that raised
    the slowest pin write from 10.6 to 17.1 ms. Pieces of 128 took 186 ms but
    delayed pins by up to 21.8 ms; of 32, 365 ms and 13.2 ms. 64 was chosen.
  - **Why 4.1.3 is deferred.** The `mpu6050` package reads one byte at a time,
    at least 14 per sample, so about 100 ms each: 10 readings a second, with
    the bridge busy throughout. It would need our own block read, and both
    packages use Linux's `smbus` rather than `busio`. Neither can be tested
    with a PCA9685.
- **4.2** ~~Add a libgpiod-backed `PinProvider` for `/dev/gpiochip*`.~~
  **Dropped (Ed, 2026-12-15).** The header pins belong to the MCU and the
  `UNOQ` pin provider covers them (Phase 6). This would only have reached
  the SoC's own gpiochips, which have no header and no known use on a car.

---

## 5. Found on the way, out of scope here

**The `nano` extra cannot be resolved at all, and this predates any of the
work above.** On current `main`, `donkeycar[nano]` pins `numpy==1.23.*` while
the base `dependencies` require `numpy>=1.26.0`:

```
× No solution found when resolving dependencies:
╰─▶ Because donkeycar[nano]==5.4.dev1 depends on numpy==1.23.* and
    donkeycar==5.4.dev1 depends on numpy>=1.26.0, we can conclude that
    donkeycar==5.4.dev1 and donkeycar[nano]==5.4.dev1 are incompatible.
```

`matplotlib==3.7.*` and `pandas==2.0.*` in that extra are likely to be stuck
the same way. It looks like the Python 3.12/3.13 migration (ba25266b) raised
the floor on the base dependencies without revisiting `nano`, whose pins exist
because the Jetson Nano's JetPack is tied to an older Python.

Deliberately not fixed here: it needs a Jetson Nano to validate against, and
whether `nano` should be re-pinned or retired is a separate call. Task 1.5
swapped its PCA9685 driver along with the Pi's for consistency, which changes
nothing about this conflict either way.

**`POST /drive` cannot start recording, and this is nothing to do with the
Uno Q.** `DriveAPI.post` in `parts/web_controller/web.py` sets
`application.recording`, but `LocalWebController.run_threaded` takes
`recording` as an *input* wired from `ToggleRecording`'s *output*:

```python
if recording is not None and self.recording != recording:
    self.recording = recording     # clobbers what the POST just set
```

So the POSTed value is overwritten on the next loop tick before
`ToggleRecording` ever sees it. The websocket path (`WebSocketDriveAPI`) also
sets `recording_latch`, which is applied after that block and therefore
survives — which is why the browser UI records correctly and only the plain
HTTP API is affected. `drive_mode` looks to have the same asymmetry:
`DriveAPI` sets `mode` without `mode_latch`.

Not fixed here because it is outside this work and the browser is unaffected;
worth its own change. Found while trying to measure the loop rate through the
HTTP API, which is why the measurement now uses the websocket.

**The `[pi]` toolchain requirement.** `Adafruit_PCA9685` is what pulls
`Adafruit-GPIO` -> `spidev`, which ships no wheel, so a Raspberry Pi install
needs `build-essential` too. Retiring it fixes that, but that change lives on
`pca9685-circuitpython-driver` (§2), not here.

---

## 6. The MCU bridge route

Settled by flashing `arduino/unoq_i2c_scan/` (a throwaway diagnostic that
scans all three `Wire` buses and echoes a `ping`) and calling it from Linux:

```
i2c_scan -> Wire:none|Wire1:none|Wire2:0x40,0x70
```

`0x40` is the PCA9685 and `0x70` its all-call address — so the chip sits on
`Wire2`, which is `i2c3` on PC0/PC1. The wiring is good; only the software
route was missing.

### 6.1 The transport is usable from donkeycar

`Bridge` comes from `arduino_app_bricks`, which App Lab ships inside a Docker
image (`ghcr.io/arduino/app-bricks/python-apps-base`) and which is **not** on
PyPI. It is, however, an ordinary pip package — source at
`github.com/arduino/app-bricks-py`, requiring only msgpack, Pillow, pyyaml and
requests. Importing `arduino.app_utils.bridge` in a plain venv on the host,
outside any container, works: it reaches `arduino-router` on `127.0.0.1:7500`
and RPCs into the sketch. For donkeycar only **msgpack** and **watchdog** are
new; numpy, Pillow, pyyaml and requests are already dependencies.

### 6.2 Latency

Measured against the flashed sketch's `ping`, 60 calls:

| leg | median | p95 |
|---|---|---|
| host → router (error path, no MCU) | 0.24 ms | 0.31 ms |
| host → router → MCU → back | **5.79 ms** | 6.40 ms |

Two round trips per frame is 11.6 ms of the 50 ms available at 20 Hz. That is
workable but not free, so the design below wants one I2C transaction per pin
per frame and no chatter.

### 6.3 Design: the MCU emits the servo PWM; no PCA9685 on this board

**This supersedes an earlier version of this section, which was wrong.** It
had Linux driving a PCA9685 over raw I2C through the bridge, on the grounds
that the MCU could not produce servo pulses. That grounding was mistaken.

What is true is narrower: **`analogWrite()` cannot do servo PWM.** It calls
`pwm_set_pulse_dt()`, which takes the period from the devicetree, and the
overlay fixes every PWM pin at `PWM_HZ(500)`. But `pwm_set_dt()` sets period
*and* pulse, and a sketch can call it directly, so the real limit is only
what each timer can reach given its devicetree prescaler and counter width.

Measured on the board with `arduino/unoq_pwm_probe/`, which asks the driver
to program a real 20 ms / 1.5 ms signal and reports Zephyr's return code:

| Pin | Timer | cycles/sec | step | counts per 20 ms | 20 ms accepted | rejects 1 s | verdict |
|---|---|---|---|---|---|---|---|
| **D2** | TIM2_CH2 | 32 MHz | 31 ns | 640,000 | yes | no | **good** — TIM2 is 32-bit, so it genuinely reaches these periods |
| D3 | TIM3_CH3 | 32 MHz | 31 ns | 640,000 | yes | **no** | **avoid** |
| **D5** | TIM1_CH4 | 2.5 MHz | 400 ns | 50,000 | yes | yes | **good** |
| D7 | TIM8_CH4N | 2.5 MHz | 400 ns | 50,000 | yes | yes | usable, but complementary output |
| D9 | TIM4_CH3 | 32 MHz | 31 ns | 640,000 | yes | **no** | **avoid** |
| D13 | TIM1_CH1N | 2.5 MHz | 400 ns | 50,000 | yes | yes | usable, but complementary output |

The "rejects 1 s" column is what makes this trustworthy. TIM1 and TIM8 refuse
an impossible 1-second period with `-134` (`-ENOTSUP`), so the driver is
validating and their `0` at 20 ms means something. TIM3 and TIM4 accept a
**10-second** period, which a 16-bit counter cannot hold at 32 MHz, so they
are not validating and their `0` proves nothing — the waveform on those pins
is unverified and probably wrong.

That matters because D9 and D10 are the pins an Arduino habit would reach for
first, and they are exactly the ones to avoid.

> **Corrected by task 6.1 (§7.5): the "avoid" verdicts above are wrong.**
> TIM3 and TIM4 are 32-bit on the STM32U585 (`IS_TIM_32B_COUNTER_INSTANCE`
> in ST's `stm32u585xx.h`), so accepting a 10 s period was the driver being
> right, not failing to validate. Measured on the pin, D3, D9 and D10 produce
> exact 50 Hz / 60 Hz servo pulses. All 13 PWM-capable header pins do, given
> the routing workaround in §7.5.

**Use D2 (TIM2_CH2) for one channel and D5 (TIM1_CH4) for the other.** Both
are validated, both are plain non-complementary outputs, and 400 ns is still
2,500 steps across a 1000 µs servo range — far finer than a servo resolves.

**Confirmed on hardware.** A Miuzei MG90S was driven from D5 and tracked
commanded pulse widths correctly through its full travel, so the pad really
does carry a correct 50 Hz waveform — `rc == 0` was not merely the driver
accepting a period it could not deliver. **D2 was then checked the same way
and behaves identically**, so both intended channels are measured rather
than inferred.

One calibration trap worth recording. The first test used 1000–2000 µs, the
conservative RC-standard range, and produced only about half the servo's
travel — which reads exactly like a broken PWM configuration. It is not: an
MG90S wants roughly **500–2500 µs** for a full 180°, and at 600–2400 µs the
sweep was correct and smooth. Do not diagnose the PWM path from a servo that
moves but under-travels.

So the Uno Q needs **no PCA9685 at all**, and no I2C for the drive train.
This is the donkeyhat architecture: MCU reads the RC receiver and drives the
servo and ESC; the host does vision and inference. Reaching *other* header
I2C devices (IMU, OLED) would use the same MCU route, which is Phase 4.1.

### 6.3.1 Protocol: donkeycar's host side already exists

The RC hat's `code.py` writes `b"%i, %i\r\n"` at 40 Hz and reads a
fixed-width 4+4 character command, which is exactly what
`donkeycar/parts/robohat.py` speaks — `RoboHATController` for RC input and
`RoboHATDriver` for output, under `DRIVE_TRAIN_TYPE = "MM1"`, with the
scaling, trim and bounds logic already written and field-tested.

So the sketch should carry MM1 semantics: two pulse widths in microseconds
each way. Over the bridge rather than a UART, because `/dev/ttyHS1` (the
SoC-to-MCU UART, already at 115200) is held exclusively by `arduino-router`,
which also drives MCU reset via `gpiochip1`. Taking the UART would mean
disabling the router and losing App Lab; the bridge costs 5.79 ms per round
trip, and RC input can be *pushed* with `Bridge.notify` so only the output
direction pays it.

### 6.4 Tasks

- [x] **5.1** Commit the diagnostic sketch and record §6's findings.
- [x] **5.2** Establish whether the MCU can emit servo PWM directly, which
      pins are trustworthy, and at what resolution (§6.3). Supersedes the
      PCA9685-over-bridge design.
- [x] **5.3** Write the donkeyhat-equivalent sketch: three RC channels in via
      `attachInterrupt`/`micros`, two servo outputs via `pwm_set_dt` on D2 and
      D5, RC values pushed with `Bridge.notify` at ~40 Hz, and a provided
      `set_pulse(steering, throttle)`. (Both D2 and D5 confirmed against a
      real servo. Output, clamping and failsafe verified; the three RC input
      channels are written but **unproven** — no receiver to hand.)
- [x] **5.4** Add a `UnoQRcHat` donkeycar part reusing `robohat.py`'s scaling
      and trim logic over the bridge instead of a serial port, with
      hardware-free tests against a fake bridge. (47 tests; also verified
      against the real router and MCU.)
- [x] **5.5** ~~Pin down how donkeycar gets `arduino_app_bricks`~~ —
      **dissolved.** donkeycar does not need it. The router speaks standard
      MsgPack-RPC, so `parts/unoq_bridge.py` speaks it directly and the only
      new dependency is `msgpack`, which is on PyPI with aarch64 wheels.
      That avoids all three bad options: no MPL-2.0 files vendored into an
      MIT tree, no PEP 508 direct URL (which PyPI rejects in published
      metadata), and nothing to ask Arduino for.
- [x] **5.6** Drop the PCA9685 packages from the `unoq` extra — the board does
      not need them — keeping them in `pi` and `nano`. (Also dropped the four
      `adafruit-circuitpython-*` sensor drivers: all of them need
      `import board`, which raises on this board, so the extra was installing
      things that cannot work. They return if Phase 4.1 routes I2C through
      the MCU.)
- [x] **5.7** Measure the real drive loop with the bridge drive train and
      confirm 20 Hz holds. (**19.93 Hz** over 400 loops; recording at
      **19.8 Hz**, 200 frames in 10.1 s.)
- **5.8** Wheel encoders on header pins, feeding donkeycar's odometry parts
  (`BicyclePose` for one encoder, `UnicyclePose` for two). One commit each:
  - [x] **5.8.1** Make `GpioEncoder` start on any `InputPin`. Its log messages
        read `pin_scheme_str`, which only the `RPI_GPIO` pins have, so it
        raises `AttributeError` on `UNOQ` and `PIGPIO` pins.
        *Verify:* unit tests start, count and stop an encoder on a `UNOQ` pin
        (fake MCU) and on a minimal `InputPin`; they fail before the fix.
        (Done 2026-12-15. Also on the board: D7 pulsing D8 through the jumper,
        50 of 50 ticks at 20 Hz in each of three runs; the same script raised
        the `AttributeError` before the fix.)
  - [x] **5.8.2** Settings. `cfg_complete.py` lacks most of what the pose parts
        read (`HAVE_ODOM_2`, `ENCODER_PPR`, `TACHOMETER_MODE`, `WHEEL_RADIUS`
        and others), so `HAVE_ODOM = True` cannot work there. Both templates
        default `ODOM_PIN` to a bare number, but `input_pin_by_id` needs a
        pin-id string. Add a pull setting, default none (today's behaviour).
        The pose parts have no `shutdown`, so encoders are never stopped: add
        one.
        *Verify:* unit tests build both pose parts from each template's
        config with `UNOQ` pins and the fake MCU, and check the pull and stop.
        (Done 2026-12-15. `ENCODER_PULL` is `"NONE"`, `"UP"` or `"DOWN"`. The
        default `ODOM_PIN_2` was 14, a ground pin on a Pi's header; it is now
        `RPI_GPIO.BOARD.29`. Also on the board, with `complete`'s config and a
        30 Hz loop: 60 pulses from D7 gave 0.5938 m, as calculated, with each
        pull, and D8 stopped watching at shutdown, freeing its partner A0.)
  - [x] **5.8.3** Measure one and two single-channel encoders on the board, with
        the D7 to D8 jumper as a stand-in: D7 makes pulses at a known rate.
        A second encoder needs a second jumper. Find the highest rate counted
        without loss while a 30 Hz drive loop runs, and how much the 10 ms
        batches disturb the speed. Add an encoder section to the setup guide.
        *Verify:* ticks counted equal pulses sent, at every rate the guide
        claims; repeated after an MCU reset.
        (Done 2026-12-15, D7 to D8 and D9 to D10. A temporary copy of the
        sketch had the timers make the pulses and took the exact number sent
        from the cycle counter. 30 Hz loop with servo and ESC pulses on D2/D5:
        none lost at 100, 300, 1000, 3000, 10000 or 20000 per second for 8 s,
        one or two encoders; none in 440,670 each at 20000 for 22 s; none after
        a watchdog reset (1000 and 20000). 40000 on both: none lost, loop
        28.6 Hz. 80000 on both: 93 of 812,747 lost, all in the MCU. The loop
        held 29.3-29.8 Hz up to 20000.
        Speed: the 10 ms batches beat with the 10 ms poll, so `enc/speed` has
        a standard deviation of 17-34% of the true speed.)
  - [x] **5.8.4** Debounced counting for mechanical encoders (Ed, 2026-12-15:
        offer it as an option). See the design below.
        *Verify:* on the board, D7 sends pulses with bursts of bounce added to
        both edges: `DEBOUNCED` counts exactly two ticks per pulse,
        `INTERRUPT` over-counts. Both at once on two pins; RC widths and
        bridge round trips no worse while it polls.
        (Done 2026-12-15. The sketch gained `watch_debounced`. With 3 to 10
        bounces on each edge, gaps of 5-300 us, `DEBOUNCED` counted exactly two
        ticks per pulse on D8, D10 and both, while `INTERRUPT` counted every
        bounce (7 to 21 times too many at 3 to 10). The whole drive loop, two
        encoders: 1.5834 m for a true 1.5834 m, also after a watchdog reset;
        `INTERRUPT` gave 17.4 m. Clean signals count in full up to 320 pulses
        per second; at 333 about 5% of ticks are lost and at 350 nearly all, so
        above the limit the car seems to stand still: documented.
        Sampling ran at 10,000 per second. Bridge round trips did not change
        (median 6.4 ms, p95 about 8). RC widths did, slightly: 3 us shorter on
        average, and a standard deviation of 2 us rather than 1.)
  - [x] **5.8.5** Quadrature encoders, so direction is measured rather than
        guessed from the throttle, in both modes. Needs a new sketch call and
        an encoder part.
        See the design below.
        *Verify:* on the board, D7 to D8 as clock and D9 to D10 as data, two
        hardware pulse trains a quarter cycle apart: both modes count exactly
        two ticks per cycle, up going forwards and down going backwards, at
        every rate the guide claims, and `DEBOUNCED` with bounce on both lines.
        Rocking on one edge leaves the count within one tick. A second encoder
        on the same two pins, swapped, counts the exact opposite. Repeated
        after an MCU reset, and with a 30 Hz drive loop.
        (Done 2026-12-15. Counts were right to within the one clock edge where
        the test stops, both ways, with the swapped encoder opposite:
        `INTERRUPT` up to 15,625 cycles per second (at 20,000, under 0.1%
        lost); `DEBOUNCED` up to 2,000 (2,500: 2% lost; 4,000: 75%; 6,250:
        counts backwards). The guide claims 10,000 and 1,000. Bounce on both
        lines: exact in both modes. 500 rocks on one clock edge: 0 ticks. Whole
        drive loop at 29.7 Hz, throttle changing sign: exact, also after a
        reset.)
  - [x] **5.8.6** Make `enc/speed` honour
        `ODOM_SMOOTHING`. Both pose parts discard the odometer's smoothed
        velocity and work it out again from the last two distances, so the
        setting does nothing, on any board. Measured at 300 ticks per second,
        the odometer's own velocity varied by 26% with a smoothing of 1, 7.9%
        with 5, 4.9% with 10 and 2.3% with 20.
        *Verify:* unit tests for both pose parts, and on the board
        `enc/speed` varies by under 10% with a smoothing of 5.
        (Done 2026-12-15. On the board at 300 ticks per second, one and two
        encoders: 23% and 20% with a smoothing of 1, 7.6% and 8.0% with 5,
        4.4% and 4.5% with 10. Position still uses the unsmoothed distances.
        The `vel/*` outputs stay unsmoothed; nothing reads them.)

  **Design for 5.8.4 (approved by Ed, 2026-12-15).**
  - A setting, `ENCODER_MODE = "INTERRUPT"` (default) or `"DEBOUNCED"`. Named
    for the method, not the sensor: the slotted wheels on the cheap yellow
    motors are optical but want the debounced mode. `INTERRUPT` counts
    interrupts, as now, for fast clean signals (high-resolution optical and
    Hall encoders). `DEBOUNCED`, for slower or noisy ones (mechanical
    encoders, slotted wheels), uses the method in the `#else` blocks of the
    two sketches: sample the pin every 100 us into a 16-bit history, and
    accept a change only after 15 equal samples in a row (1.5 ms).
  - Those sketches poll from `loop()`. Here `loop()` also runs the bridge
    calls, which would leave gaps, so a Zephyr kernel timer samples instead.
    Core 1.1.0 exports `k_timer_init`/`k_timer_start` to sketches and its
    kernel tick is exactly 100 us (10000 per second). It runs only while a
    debounced encoder is in use.
  - Count both debounced edges, as `mono_encoder` does in this mode (Ed,
    2026-12-15): it doubles the resolution, e.g. from 20 to 40 ticks per turn
    for the slotted wheel on the cheap yellow motors. Interrupt mode counts
    one edge, so `ENCODER_PPR` depends on the mode: 20 slots is 20 with
    interrupts and 40 debounced. Say so in the comments on both settings in
    the templates and in the setup guide.
  - Limit: each level must last about 1.6 ms, so about 625 ticks (312 pulses)
    per second at an even duty cycle. With 20 pulses per turn and the templates' 31.5 mm
    wheel radius that is about 3 m/s.
  - Polling needs no interrupt line, so the EXTI pairs do not restrict
    debounced encoders.
  - Only `UNOQ` pins offer it. `"DEBOUNCED"` with another provider's pin is
    an error at startup, not a silent fall-back to undebounced counting.
    (`ENCODER_DEBOUNCE_NS` exists but `GpioEncoder` ignores it.)

  **Design for 5.8.5 (approved by Ed, 2026-12-15).**
  - **Settings.** `ODOM_DATA_PIN = None` and `ODOM_DATA_PIN_2 = None`. Giving a
    data pin makes that encoder quadrature, with `ODOM_PIN` as its clock.
    `ENCODER_TYPE` stays `'GPIO'` and `ENCODER_MODE` picks the method, as for
    single-channel encoders.
  - **Which way is forwards.** If an encoder counts backwards, swap its two pin
    names in `myconfig.py`; no rewiring. On a differential drive the right
    encoder usually needs this, as `quadrature_encoder` notes.
  - **Direction comes from the encoder only.** The part ignores the direction
    `Tachometer` works out from the throttle. Otherwise the default
    `TACHOMETER_MODE` (`FORWARD_REVERSE`) would flip the count in reverse a
    second time.
  - **`INTERRUPT`: both clock edges, not only the falling one.**
    `quadrature_encoder` counts on the falling edge, reading the data pin. If
    the car stops with the disc on that edge and shakes, every shake adds a
    tick in the same direction: 500 shakes gave 500 false ticks in a
    simulation, and none when both clock edges were used, because each shake
    then counts one up and one down. It still needs only the clock's interrupt
    line.
  - **`DEBOUNCED`: the four-step table from `quadrature_encoder`'s `#else`
    block,** run from 5.8.4's 100 us timer. It adds up the table's +1/-1 steps
    rather than discarding a cycle that had a bad step. The two gave the same
    count in every simulated bounce test.
  - **Two ticks per cycle in both modes,** so `ENCODER_PPR` is twice the
    encoder's rated cycles per turn whichever mode is used. `quadrature_encoder`
    gives one.
  - **Limits, to be measured.** `DEBOUNCED` simulated exact up to 2,400 cycles
    per second on clean signals, well above the single-channel limit, because
    it does not wait 1.5 ms for each level. Plan to claim about 1,000. Far above
    the limit it can count *backwards* (a sampled wheel, as in films), so the
    guide must say so. `INTERRUPT` must read the data pin within a quarter
    cycle of the clock edge; at 20,000 cycles per second that is 12.5 us.
  - **Sketch.** `watch_quadrature(clock, data, mode)`, mode 1 interrupt or 2
    debounced. The signed count goes out in the existing `pin_edges` push,
    under the clock pin, so the host needs no second registration. Changing the
    mode of either pin stops the watching.
  - **Part.** `UnoQQuadratureEncoder` in `parts/unoq.py`, an `AbstractEncoder`.
    A data pin with another provider's pins is an error at startup.

  `arduino/mono_encoder/` and `arduino/quadrature_encoder/` are the models:
  - Both handle one or two encoders. They cannot run here as they are: they
    report over a serial port and only one sketch can run on the MCU, so what
    carries over is the logic, into `unoq_pins`.
  - Mono counts one edge per slot (falling) with interrupts, as `GpioEncoder`
    does (rising), so a 20-slot disc is `ENCODER_PPR = 20`. When polling it
    counts both edges, so the same disc is 40.
  - Quadrature interrupts on the falling clock edge and reads the data pin:
    high adds a tick, low subtracts one. So only the clock pin needs an
    interrupt line; the two clock pins of a pair of encoders must not be EXTI
    partners (§7.5), and the data pins can be any input.
  - On a differential drive the right encoder faces the other way, so its
    clock and data wires are swapped.
  - Interrupt mode does not debounce, so it suits optical and Hall encoders.
    Without `USE_ENCODER_INTERRUPTS` both sketches poll and debounce, which
    suits mechanical ones: mono by the sample history above, quadrature by
    following the four-step cycle and counting only complete cycles.

### 6.5 Verified against real hardware

Our own client, the sketch and the donkeycar parts, end to end on the board:

| | |
|---|---|
| `get_rc` / `set_pulse` / `get_last_pulse` | all answer correctly |
| **Pushed `rc_input` notifications** | 77–78 frames in 2 s = **38–39 Hz**, inter-frame median 26.4 ms against the sketch's 25 ms cadence |
| `UnoQRcHatDriver.run(-1, 0)` → `750 µs`, `run(1, 0)` → `2250 µs` | servo tracked it |
| Sustained 20 Hz through the part | median **7.4 ms**, p95 9.1 ms of a 50 ms budget |
| `shutdown()` | returns the car to `1500, 1500` |

One router quirk found this way: **the arduino-router build on this board does
not implement `$/unregister`**. `unprovide()` drops the local handler first,
so dispatch stops regardless, and the failed call is now logged at debug
rather than warned about. There is a regression test for it.

### 6.6 A driveable car

`DRIVE_TRAIN_TYPE = "UNOQ"` in `complete.py` builds a car from these parts,
and `CONTROLLER_TYPE = "UNOQ"` adds RC input for anyone with a receiver.
Both are wired next to the MM1's, and `UNOQ` joins `MM1` and `pigpio_rc` in
the checks that skip joystick-only button wiring.

Measured on the board, driving from the web controller with a servo attached:

| | |
|---|---|
| Drive loop | **19.93 Hz** — 400 steps in 20.07 s against a 20 Hz target |
| Recording while steering | **19.8 Hz** — 200 frames and 200 images in 10.1 s |
| Web angle → pulse | −1.0 → 750 µs, −0.5 → 1125, 0 → 1500, 0.5 → 1875, 1.0 → 2250 |
| CPU | 46% of one core, load average 0.17 |
| Errors in the log | none |

The failsafe was also confirmed the hard way: after `kill -9` of the drive
process, so `shutdown()` never ran, the MCU was left at `1500, 1500, 1` —
throttle neutralised and the tripped flag set.

---

## 7. Phase 6 — a `UNOQ` pin provider

### 7.1 Why

Everything else in donkeycar reaches hardware through `parts/pins.py`: a pin
id string such as `"PCA9685.1:40.1"` or `"RPI_GPIO.BOARD.33"` becomes an
`InputPin`, `OutputPin` or `PwmPin`, and the drive trains (`PulseController`,
the H-bridge motors), the encoders (`GpioEncoder`), `donkey calibrate` and
`python -m donkeycar.parts.pins` all take one of those. The Uno Q skipped that
layer: `UnoQRcHatDriver` and the `unoq_rc_hat` sketch hard-code two pins (D2,
D5) and one job (servo + ESC). So none of the 29 places that build a pin from
an id can use the board, `donkey calibrate` cannot calibrate it (which blocks
task 3.1), and an H-bridge or an encoder would each need another bespoke
sketch.

The fix is the same shape as the PCA9685 provider: a pin controller that is
not the Linux CPU, reached over a bus. Here the controller is the MCU and the
bus is the router bridge. The goal is that **every header pin that can do
input, output or PWM is available through `pins.py`**, not just D2 and D5.

### 7.2 Decisions

Proposed; each needs Ed's sign-off before the commit that depends on it.

- **Decision 1. Pin ids are `UNOQ.<Arduino pin name>`**, e.g. `UNOQ.D5`, `UNOQ.A0`.
  The board's own silkscreen names, so no numbering scheme to learn. `A0`–`A5`
  are digital-capable too and are accepted as names for D14–D19 (exact mapping
  from 6.1). The router address is not in the id: the provider uses the shared
  default connection (see Decision 8).
- **Decision 2. One general sketch, `arduino/unoq_pins/`, replaces `unoq_rc_hat`.**
  It serves generic pin calls (mode, read, write, PWM, edge watching) *and*
  keeps the RC-receiver capture, because only one sketch can run on the MCU
  and measuring a 1–2 ms pulse needs MCU-side timing — a host 5.8 ms away
  cannot do it from edge callbacks. RC capture becomes something the host
  turns on for named pins (`rc_attach`) rather than fixed to D3/D4/D6.
- **Decision 3. The car drives through the pin provider.** The Uno Q uses
  `DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE"` with `UNOQ.D2` / `UNOQ.D5`,
  i.e. the same `PulseController` path as a Pi + PCA9685 car, and gets
  `donkey calibrate --pwm-pin UNOQ.D2` for free. `DRIVE_TRAIN_TYPE = "UNOQ"`
  and `UnoQRcHatDriver` are removed. `CONTROLLER_TYPE = "UNOQ"`
  (`UnoQRcHatController`) stays, re-pointed at the new sketch's RC capture.
  Cost: none on the drive loop, because pin writes go through the writer
  thread (Decisions 5 and 6), which also batches both channels into one
  call per change, as `UnoQRcHatDriver` does today.
- **Decision 4. Failsafe is generic: host silence stops every PWM output.** After
  500 ms with no call from the host, the sketch sets every running PWM pin to
  duty 0 (no pulses) and flags it as tripped. It cannot know which pin is the
  throttle, so it cannot "neutralise throttle, keep steering" as `unoq_rc_hat`
  does. No pulse is what a receiver produces on signal loss, which a car ESC
  treats as stop, and duty 0 stops an H-bridge motor. A steering servo may
  go limp or hold its last position, depending on its firmware: Ed's servos
  hold (F14). Digital outputs are left as they are (an H-bridge direction pin is
  harmless once its duty pin is 0). *Must be verified against Ed's actual
  ESC*, since signal-loss behaviour is ESC firmware.
- **Decision 5. Pin writes never block; one writer thread per bridge sends
  them.** `OutputPinUnoQ.output()` and `PwmPinUnoQ.duty_cycle()` only record
  the new value and return at once. A single writer thread, owned by the
  shared bridge (Decision 8), does the sending:
  - **Only what changed.** A pin is sent only if its value differs from what
    the MCU last acknowledged. This absorbs F1's tight `update()` loops.
  - **Latest value wins.** If a pin is written several times while a batch
    is on its way, only its newest value goes in the next batch.
  - **One call per batch.** Everything that changed goes as a single
    `pin_write_many` call, so an L298N two-wheel car's six pins cost one
    round trip, not six (F3). The steering and throttle channels likewise
    share one call, as `UnoQRcHatDriver` does today.
  - **Self-paced.** The next batch is not sent until the previous reply
    arrives, so commands cannot queue up in the router and go stale.
  - **Keep-alive.** If nothing has been sent for 100 ms, it calls
    `keep_alive()` so the Decision 4 watchdog does not trip on a car holding
    a steady throttle. (Not an empty batch: the bridge cannot send one, F10.)

  So the drive loop's rate never depends on the bridge, at 20 Hz, 30 Hz
  (common with `path_follow`) or higher, whether or not the drive-train part
  is threaded. The delay from a write to the pin is at most two round trips
  (~12 ms) — one if the writer is idle — which is less than one 60 Hz servo
  frame (16.7 ms), the rate at which a servo can respond anyway.
- **Decision 6. The writer uses acknowledged calls, not notifications.**
  MsgPack-RPC offers a *request* (`bridge.call`), which waits for the MCU's
  reply, and a *notification* (`bridge.notify`), which is handed to the
  router and forgotten. Since the writer thread already keeps the wait off
  the caller (Decision 5), the call's ~5.8 ms costs nothing the drive loop
  sees, and it buys three things a notification cannot:
  - **Errors are reported.** A refused value, a sketch that is not flashed
    (the router answers "method not found") or a hung MCU (timeout) comes
    back to Python. Because the writer is asynchronous, an error is reported
    one write late: it is logged at once, and raised as an exception from
    that pin's next `output()` / `duty_cycle()`. *Amended in 6.5, with Ed's
    approval:* a call that fails outright (timeout, an MCU restarting,
    a closed bridge) is **not** raised. It is logged once per outage, with a
    second line when the MCU answers again, and the writer delivers each
    pin's latest value as soon as it does. Raising it would end a threaded
    part such as `PWMThrottle`, whose `update()` loop has no `try`, and the
    writer would then hold that part's last throttle, with keep-alives
    stopping the failsafe from ever tripping (F15).
  - **MCU resets are noticed.** Each `pin_write_many` and `keep_alive` reply
    starts `[boot, trips]`: the sketch's boot counter, then its count of
    Decision 4 trips. If `trips` changes, the MCU zeroed the PWM pins and the
    writer resends current values. If `boot` changes, the MCU has restarted
    and lost its pin setup; the writer
    logs a warning, re-applies every started pin's mode and frequency, then
    resends current values. Without this, a reset would leave the car
    stopped while Python believed it was driving.
  - **Pacing.** The reply is what lets the writer wait before sending again.

  `start()` does not go through the writer: it is a direct call, so a
  frequency the pin cannot produce (Decision 9) raises `ValueError` at the
  line that asked for it, and a pin is never in the writer's table unless the
  MCU accepted it. Notifications are not used for writes at all.

  Settled in 6.3: `Arduino_RouterBridge` accepts a variable-length array
  argument, so the batch is a flat `[pin, value, pin, value, ...]` list, not
  packed bytes. It cannot be empty (F10).
- **Decision 7. Edge input is pushed in batches.** For `InputPin.start(on_input,
  edge)` the sketch counts matching edges in its interrupt and pushes
  `pin_edges(pin, count, level)` every 10 ms when non-zero; the host calls
  `on_input` once per counted edge. No edge is lost and the API is unchanged,
  but callbacks arrive up to ~15 ms late in bursts — fine for counting
  (encoders, `GpioEncoder`), wrong for timing pulses, which is why RC capture
  stays MCU-side (Decision 2). `input()` is a real `digital_read` round trip, as the
  interface says.

  Only one pin per STM32 EXTI line can be watched at a time (§7.5), so the
  six header pairs D0/A3, D1/A2, D3/A5, D5/D20, D6/A4 and D8/A0 are each
  one-at-a-time. Starting edge watching on a pin whose partner is already
  watched raises `RuntimeError` naming the partner. The sketch arms and
  releases lines through Zephyr's GPIO API directly, not
  `attachInterrupt`/`detachInterrupt`, because the core's `detachInterrupt`
  never releases the line (F6).
- **Decision 8. One bridge connection per process.** The per-address cache now in
  `unoq.py` moves to `unoq_bridge.py` so pins and `UnoQRcHatController`
  share it. Pins use `DEFAULT_ADDRESS`; a non-default router address for pins
  is not supported until someone needs it.
- **Decision 9. PWM limits are enforced, not hoped for.** Each PWM pin's
  lowest frequency comes from its timer (§7.5): the 16-bit TIM1/TIM8 pins
  (D5, D7, D11, D12, D13) count at 2.5 MHz and so cannot run below
  **38.1 Hz** (a 26.2 ms period); the 32-bit TIM2/3/4 pins have no practical
  floor. The Zephyr driver already refuses an over-long period on the 16-bit
  timers (`-134`, `-ENOTSUP`, confirmed for every one of them), so the
  sketch passes that code back and the host raises it as `ValueError`; the
  `min_hz` on `UnoQPwmPin` (Decision 10) lets the provider refuse first,
  with a message that says why. All 13 PWM pins handle donkeycar's 60 Hz.
  Timers are shared (§7.5), so two pins on one timer can only run at one
  frequency, as on a PCA9685. The Zephyr driver does not guard this: it
  writes the timer's one period register for any channel, so a second pin
  would silently retime the first (F11). The sketch therefore refuses it with
  `-16` (`-EBUSY`). Because pins.py takes a whole-number frequency, the
  16-bit pins' lowest *usable* frequency is **39 Hz**, and that is the
  `min_hz` the sketch (`pwm_limits`) and the enum report.

- **Decision 10. Enums name what each pin can do.** `pins.py` gets three `StrEnum`s
  (Python ≥ 3.12 is already required), `UnoQInputPin`, `UnoQOutputPin` and
  `UnoQPwmPin`. Each member's value is the pin-id string, so code can write
  `pwm_pin_by_id(UnoQPwmPin.D2)` and config can still say `"UNOQ.D2"`:
  `UnoQPwmPin.D2 == "UNOQ.D2"`. Membership comes from 6.1's measurements,
  not the datasheet: a pin is in an enum only if the matching check passed
  on the board. That gives 22 output pins, 22 input pins and 13 PWM pins;
  the lists are in §7.5. The enums also drive the provider's own checking:
  `pwm_pin_by_id("UNOQ.D4")` raises `ValueError` naming the pins that *can*
  do PWM, before any bridge traffic. Because PWM pins have frequency limits
  (Decision 9), a `min_hz` lookup on `UnoQPwmPin` exposes each pin's floor,
  so the error for D5 at 30 Hz can say why.

Not in this phase: analog input (`analogRead` on A0–A5 — `pins.py` has no
analog pin type), I2C/SPI through the MCU (that is 4.1), and pulse-width
*input* as a general pin type.

### 7.3 Findings

- **F1. Threaded steering/throttle hammer their controller.**
  `PWMSteering.update()` and `PWMThrottle.update()` (`parts/actuator.py`) are
  `while self.running: self.controller.set_pulse(self.pulse)` with no sleep.
  Against a PCA9685 that is merely wasteful I2C; against the bridge it would
  be two threads issuing back-to-back 6 ms round trips forever, starving
  everything else on the router. Decision 5's writer absorbs this inside the
  provider (a repeated value is never resent), so `actuator.py` is not
  touched.
- **F2. `pins.py` already has a CLI** (`python -m donkeycar.parts.pins
  --pwm-pin ... --out-pin ... --in-pin ...`), so the hardware checks below
  need no new tool: one jumper wire from an output pin to an input pin is a
  loopback test.
- **F3. Most drive trains block the loop on every pin write.**
  `add_drivetrain()` in `templates/complete.py` adds `PWM_STEERING_THROTTLE`'s
  parts with `threaded=True`, but the motors of `DC_STEER_THROTTLE`,
  `DC_TWO_WHEEL`, `DC_TWO_WHEEL_L298N` and the three `SERVO_HBRIDGE_*` types
  without it, so their pin writes run on the drive loop itself. With a
  blocking call per write, an L298N two-wheel car (six pins) would spend
  ~12 ms of each frame on the two duty pins and ~36 ms on a direction
  reversal — more than a whole 33 ms frame at 30 Hz. This is why writes go
  through the writer thread (Decision 5) rather than being made directly.
- **F4. The watchdog catches a dead process, not a hung drive loop.**
  `PWMThrottle` runs on its own thread and resends its last pulse forever, so
  if the vehicle loop hangs but the process lives, writes keep arriving and
  the Decision 4 watchdog stays fed. It does trip on a crash, `kill -9` or a
  dropped bridge, which §6.6 verified for the old sketch. A Pi + PCA9685 car
  behaves the same (the PCA9685 holds its last pulse), and
  `UnoQRcHatDriver`, which runs on the loop, was slightly better here.
  Catching a hung loop needs the vehicle loop itself to feed the watchdog,
  which is a change to `vehicle.py` for every board, so it is out of this
  phase.
- **F5. The Arduino core routes four PWM pins to the wrong pad.**
  `analogWrite()` (`cores/arduino/wiring_analog.cpp`, `arduino:zephyr`
  1.0.0) picks a timer's pinctrl entry by position: the Nth PWM pin on a
  timer gets the Nth entry of that timer's `arduino` pinctrl state. The Uno
  Q overlay lists those entries in a different order from `pwms` on two
  timers: TIM1 has `ch4_pa11, ch3n_pb15, ch1n_pb13, ch2n_pb14` against
  D5, D11, D12 (CH2N), D13 (CH1N), and TIM2 has `ch2_pb3, ch3_pb10,
  ch4_pb11` against D2, D20 (CH4), D21 (CH3). So the timer is routed to
  D13's pad for D12 and vice versa, and to D21's pad for D20 and vice versa.
  Measured: core-routed 60 Hz on D12, D13, D20 and D21 produces nothing on
  the pin; routed by pad, all four are exact. Re-measured on 1.1.0, the
  latest release, after upgrading the board's core on 2026-12-14: same
  result, and `main` still has the same overlay order and routing code. A
  wire-free test sketch also showed that `analogWrite(20)` alone drives the
  untouched D21 constantly high. The
  sketch works around it: it reads each timer's pinctrl entries from the
  devicetree at compile time, matches the pad's port and line, and applies
  that entry with the core's public `init_dev_apply_channel_pinctrl()`.
  There was no earlier report (no issue, PR or forum thread found), and `main` still picks entries by position. Confirmed positively
  too: after `analogWrite(D13)`, which routes D12's pad as a side effect, a
  core-routed 60 Hz on D12 measures 60.0 Hz / 1499.3 µs. Reported upstream
  as arduino/ArduinoCore-zephyr#835 (2026-12-14).
- **F6. `detachInterrupt()` never releases the EXTI line.** In
  `cores/arduino/WInterrupts.cpp` it only clears the core's callback flag;
  it never calls `gpio_pin_interrupt_configure(..., GPIO_INT_DISABLE)`. So
  after D3 has used EXTI line 0, `attachInterrupt(A5)` cannot claim it, and
  the core discards the `-EBUSY`. Measured: A0, A2, A3, A4 and A5 counted 0
  of 20 edges after their D-pin partner had been watched, and 20 of 20 once
  the probe released the line itself. A1, with no partner, always worked.
  Already fixed upstream by arduino/ArduinoCore-zephyr PR #786 (merged
  2026-11-26, found on a nRF52840: "`detachInterrupt()` leaves the pin
  interrupt armed"), which is after the 1.1.0 release, so no released core
  has the fix yet.
- **F7. D20 and D21 have pull-ups on the board** (they are the I2C pins).
  An internal pull-down cannot overcome them, so they read high with a
  pull-down. They work as outputs, PWM, and inputs with pull-up or no pull;
  `input_pin_by_id("UNOQ.D20", PinPull.PULL_DOWN)` should be refused.
- **F8. The complementary outputs are not inverted.** D7 (TIM8_CH4N) and
  D11, D12, D13 (TIM1_CHxN) measured the commanded 1500 µs high time, not
  its complement, so nothing special is needed for them.
- **F9. The MCU hung once and the failsafe cannot cover that.** During the
  6.1 walk, one `pin_check` on D12 timed out and the MCU stopped answering
  any call until re-flashed. It did not reproduce: D12 then passed four
  times, including after replaying the exact call sequence. The likeliest
  cause is the jumper's loose end brushing GND or AREF while D4 was being
  driven, but that is unproven. What matters for the design is that the
  Decision 4 watchdog runs in the sketch's `loop()`, so a hung MCU never
  runs it, and the timers keep emitting the last pulse. Task 6.3 therefore
  also arms the STM32's independent hardware watchdog, so a hung MCU resets
  and its pins go idle. Measured: a deliberately hung `loop()`
  (`debug_hang`) lived 497 ms, then the MCU reset with the watchdog's reset
  flag set and came back with every pin unconfigured.
- **F10. The bridge cannot send an empty list.** The MsgPack library under
  `Arduino_RouterBridge` refuses to decode a zero-length array into a vector
  (`MsgPack/Unpacker.h`, `unpackArrayContainerArray`: "array size
  mismatch"), so `pin_write_many([])` fails with "Wrong type parameter in
  position: 0". Non-empty lists of any length work. The keep-alive is
  therefore its own call, `keep_alive()`.
- **F11. Pins sharing a timer silently retime each other in Zephyr.**
  `pwm_stm32_set_cycles()` (`drivers/pwm/pwm_stm32.c`) sets the timer's
  auto-reload register for whichever channel is written, with no check on
  the others, so D20 at 50 Hz would change D2's 60 Hz too. The sketch keeps
  each pin's frequency and refuses a mismatch on a shared timer (`-16`).
  Measured: with D2 at 60 Hz, D20 at 50 Hz is refused and at 60 Hz
  accepted; D2 can be retimed once D20 is stopped.
- **F12. The core initialises PWM timers lazily.** Until a pin on a timer
  has been routed, the timer is not initialised and
  `pwm_get_cycles_per_sec()` returns 0 *with success*. The sketch
  initialises the timer itself (`device_init`) before reading its clock.
  That takes no pad, because every timer's default pinctrl state in the
  overlay is empty.
- **F13. Serving calls inside `loop()` costs ~2 ms per round trip.** The
  sketch uses `Bridge.provide_safe`, so every handler runs in `loop()`, not
  on the bridge's own thread. Handlers, failsafe and watchdog then never
  race, and a hung handler is a hung `loop()` the watchdog catches. Cost:
  ~7.7 ms per round trip (130 `pin_write_many`/s), against 5.8 ms with
  `provide`. Still far more than a 30 Hz loop needs; 6.5's target of
  ~170 calls/s becomes ~130/s.
- **F15. One exception ends a threaded drive part for good.**
  `PWMSteering.update()` and `PWMThrottle.update()` (`parts/actuator.py`)
  are `while self.running: self.controller.set_pulse(self.pulse)` with no
  `try`, and `Vehicle` runs them as bare threads, so an exception from a
  pin write ends the thread silently. In the first 6.5 reset run the
  writer raised "not delivered" errors to its callers during an MCU reset
  (23 in 60 s). In a car that would have ended the throttle thread while
  the writer kept sending its last value, and kept the MCU's failsafe fed.
  Hence the amendment to Decision 6. The same run found that the batch
  which discovers a reset is refused by pins the MCU has forgotten
  (`EPERM`); those refusals are now ignored, since the writer sets the pins
  up again and resends.
- **F16. An output pin cannot be toggled much faster than the bridge.**
  `OutputPinUnoQ.output()` is a level, delivered latest-wins (Decision 5),
  so if a pin goes HIGH and back to LOW within one round trip (~8 ms) the
  MCU never sees the pulse. Measured with the pins CLI through a D7→D8
  jumper: toggling at 5 Hz gave all 30 edges, at 60 Hz (8.3 ms half
  periods) 348 of 360. Levels such as an H-bridge's direction pins are
  unaffected; a waveform belongs on a PWM pin.
  **Correction (2026-12-15):** with the bridge library as installed, the bridge's
  own thread also takes calls registered with `provide_safe`: 168 of 204 were
  served there. It has the higher priority, so it can interrupt `loop()` or
  another pin call part way. The sketch now holds a lock round each pin call
  and round `loop()`'s pin work. Round trips are unchanged (median 6.4 ms),
  and a hung call still resets the MCU (after 496 ms).
- **F17. RC input moved to `parts/controls/unoq.py`.** `main` replaced the
  controller system (#1249), so `UnoQRcHatController` became `UnoQRCReceiver`,
  an input controller like the MM1's. It reports the axes `steering`,
  `throttle` and `switch`; the mode channel, `switch`, is bound to nothing by
  default, as for `pigpio_rc`. `UNOQ_MAX_FORWARD`, `UNOQ_STOPPED_PWM` and
  `UNOQ_MAX_REVERSE` now calibrate the receiver's throttle range; before, they
  cancelled out. A lost signal centres the throttle.
- **F14. Ed's servos hold position on signal loss.** After `kill -9` of the
  host, the sketch stopped the pulses within 0.5 s (verified with D7's
  pulses read on D8 through a jumper: high in 24 of 300 samples while
  running, 0 of 300 after the kill), but the servo horns stayed stiff. That
  is the servos' own signal-loss behaviour, which a sketch cannot change.
  Steering therefore holds its last angle on a host crash; throttle depends
  on the ESC, still to be checked in 6.11.

### 7.4 Tasks

One commit each. Hardware for verification: the board with a servo on D2,
another on D5 (or the car's ESC), and one jumper wire.

- [x] **6.1** Map every header pin's capabilities. Extend the probe sketch to
      walk *all* of the overlay's `zephyr_user` `pwms` entries (not just the
      six in §6.3) and report pin, timer, cycles/sec, counter width and
      whether a bad period is rejected; confirm which `D0`–`D21` / `A0`–`A5`
      are plain GPIO (D0/D1 serial and the I2C pins noted as reserved). Record
      the table here. This table is the source of Decision 10's enum membership.
      *Verify:* the table is filled from the board's output, not reasoned
      from the datasheet; each PWM pin's min frequency is stated.
      (Done: §7.5. All 22 pins measured through a jumper to a reference
      pin, in two passes on 2026-12-14; found F5–F9 on the way.)
- [x] **6.2** Move the shared-bridge cache from `unoq.py` into
      `unoq_bridge.py` (Decision 8). No behaviour change.
      *Verify:* `pytest donkeycar/tests/test_unoq.py` passes on the Mac and on
      the board.
      (Done: public `shared_bridge(address)` and `reset_shared_bridges()` in
      `unoq_bridge.py`; `unoq.py` keeps a wrapper that reads
      `UNOQ_BRIDGE_ADDRESS` and re-exports `reset_shared_bridges`. 59 tests
      pass on the Mac and on the board, two of them new; mypy clean. Also
      checked against the real router: same connection twice, a fresh one
      after a reset.)
- [x] **6.3** Write `arduino/unoq_pins/`: `pin_mode`, `digital_write`,
      `digital_read`, `pwm_set(pin, frequency_hz, duty)`, `pwm_stop`,
      `pin_write_many` (Decision 5) with a boot counter in every reply
      (Decision 6), `get_stats` (calls received, pins written, boot counter,
      watchdog trips), pad-matched PWM routing (F5), the STM32 independent
      watchdog (F9), the Decision 9 limits table, and the Decision 4
      watchdog. Edges and RC come later. (EXTI release, F6, moved to 6.4,
      the first code to arm an edge interrupt.)
      *Verify:* flash it; with `python -m donkeycar.parts.unoq_bridge`, a
      servo on D2 and D5 tracks `pwm_set` at 60 Hz; `pwm_set` on D5 at 38 Hz
      is refused (corrected: this said D3 at 60 Hz, but D3 is on a 32-bit
      timer with no floor); a jumper D7→D8 reads back what `digital_write`
      set; killing the host stops the PWM pulses within ~0.5 s; a
      deliberately hung `loop()` (a debug call) resets the MCU via the
      hardware watchdog; `pin_write_many` sets D2, D5 and D7 in one call; the
      reply carries a boot counter that goes up after the MCU is reset.
      Whether a variable-length array argument works, or the packed-bytes
      form was needed, is recorded as a finding (Decision 6).
      (Done 2026-12-15, on `arduino:zephyr` 1.1.0. Also added `keep_alive`,
      `pwm_limits`, `pin_state` and `debug_hang`, and a trip count in every
      batch reply. Servos on D2 and D5 swept with `pwm_set` and moved
      together with one `pin_write_many` that also set D7; D8 read back every
      D7 level. D5 refused 38 Hz and took 39; the shared-timer mismatch was
      refused (F11). Killing the host stopped the pulses (F14: the servos
      themselves hold position). `debug_hang` reset the MCU after 497 ms;
      the boot counter went 3 → 4, and it also survives reflashing.
      Variable-length arrays work, but an empty one does not (F10). The CLI
      now takes a JSON list argument, e.g. `pin_write_many [2,5898]`.
      Tests pass on the Mac and the board.)
- [x] **6.4** Add edge watching to the sketch (Decision 7): `watch_edges(pin,
      edge)`, `unwatch_edges(pin)`, batched `pin_edges` notifications, and
      releasing the EXTI line on unwatch (F6).
      *Verify:* jumper D7→D8, toggle D7 N times from the CLI, and
      `--listen pin_edges` reports N edges.
      (Done 2026-12-15. Five toggles from separate `digital_write` CLI
      calls gave exactly 10 edges on `--listen pin_edges`, each push with
      the right level. From one script: 100 toggles gave 200 / 100 / 100
      edges for both / rising / falling, and a burst of 20 toggles inside
      one `pin_write_many`, microseconds apart, still counted 20 falling
      and 40 total, so the interrupt keeps up with back-to-back writes. All
      six EXTI pairs refuse the second pin with `-16` in both directions and
      accept it once the first is unwatched, which is F6's release working;
      D8 counts normally after its line has been to A0 and back. Watching an
      output is refused (`-1`), and `pin_mode` or `pwm_set` on a watched pin
      stops watching it. `pin_state` now reports the watched edge, and
      `get_stats` the edges pushed.)
- [x] **6.5** Add the writer thread (Decisions 5 and 6) to the shared bridge
      in `unoq_bridge.py`: change-only, latest-wins, one `pin_write_many` per
      batch, paced by replies, 100 ms keep-alive, deferred errors, and
      re-applying pin setup when the boot counter changes. Tests against a
      fake bridge, including: a slow fake MCU never makes a writer call
      block; ten writes to one pin during a round trip send only the last.
      *Verify:* tests pass on Mac and board; on the board, writing D2, D5 and
      D7 from three threads in a tight loop for 10 s, the sketch's
      `get_stats` shows far fewer `pin_write_many` calls than writes (at most
      one per round trip, ~130/s, F13), and the servos follow; resetting
      the MCU mid-run (reflash the sketch) logs the reset and the servos
      resume.
      (Done 2026-12-15. `UnoQPinWriter` and `shared_pin_writer()` in
      `unoq_bridge.py`, with `UnoQPinError` and 22 tests against a fake MCU,
      including that a 0.3 s round trip never blocks `write()`, that ten
      writes during one round trip send only the last, and that a reset
      replays each pin's setup. On the board, three threads writing D2, D5
      and D7 in tight loops made ~35,000 writes/s, sent as ~135
      `pin_write_many`/s (348–401 writes per call), with the servos
      sweeping smoothly. A reflash mid-run (no answer for ~8 s) and a
      watchdog reset via `debug_hang` were each logged once, then the writer
      set the pins up again (boot 8 → 9 → 10) and the servos resumed by
      themselves, as Ed watched; 0 write errors after the Decision 6
      amendment (F15), and the final values on the MCU matched the last
      written. 84 tests pass on the Mac and the board; mypy clean.)
- [x] **6.6** Add `PinProvider.UNOQ` and `OutputPinUnoQ` to `pins.py`, with
      `output_pin_by_id("UNOQ.D7")`, the `UnoQOutputPin` enum (Decision 10),
      writes through the 6.5 writer, and tests against a fake bridge (including:
      a name not in the enum is refused with no bridge call).
      *Verify:* tests pass on Mac and board; `python -m donkeycar.parts.pins
      --out-pin UNOQ.D7` toggles D7 (LED or meter).
      (Done 2026-12-15. `PinProvider.UNOQ`, the `UnoQOutputPin` StrEnum (all
      22 header pins, with `.number`, `.of(id)` and `.of_number(n)`) and
      `OutputPinUnoQ` in `pins.py`; `output_pin_by_id` and `output_pin`
      accept UNOQ. `start()` sets mode and level in one `pin_mode` call
      (no glitch), `stop()` returns the pin to an input. 29 tests in
      `test_unoq_pins.py`, against a fake MCU now shared with the writer
      tests (`tests/unoq_fake.py`); 113 pass on the Mac and the board. On
      the board, `--out-pin UNOQ.D7 --hertz 5 --time 3` toggled D7 15 times
      and D8, through the jumper, counted all 30 edges; at 60 Hz, 348 of
      360 (F16). mypy reports nothing new in `pins.py` (22 older errors
      elsewhere in it).)
- [x] **6.7** Add `PwmPinUnoQ`, `pwm_pin_by_id("UNOQ.D2", hz)` and the
      `UnoQPwmPin` enum with its per-pin `min_hz` (Decision 10); writes go
      through the 6.5 writer, and `start()` surfaces Decision 9's refusal as
      `ValueError`.
      *Verify:* tests pass on Mac and board; `donkey calibrate --pwm-pin
      UNOQ.D2` moves the servo; `--pwm-pin UNOQ.D3 --hertz 60` fails with a
      clear message.
      (Done 2026-12-15. `UnoQPwmPin` (the 13 PWM pins, with `timer`,
      `min_hz`, `max_hz` and `timer_partners`) and `PwmPinUnoQ` in
      `pins.py`; `pwm_pin_by_id` and `pwm_pin` accept UNOQ. A frequency the
      pin cannot make is refused in the constructor, before any bridge
      traffic; a timer already running a partner pin at another frequency
      is a `ValueError` from `start()` naming the partners. Duty goes to the
      sketch in 1/65536ths. Corrected on the way: the "15 PWM pins" in this
      plan, the setup guide and the sketch's comment were always the 13
      listed. `donkey calibrate` now passes `--pwmFreq` to the pin; it
      printed it but never used it, for every provider. Verified on the
      board: `donkey calibrate --pwm-pin UNOQ.D2` and `UNOQ.D5` moved each
      servo centre, one end, the other end and back (368, 246, 491, 368), as
      Ed watched, twice; `--pwm-pin UNOQ.D5 --pwmFreq 30` exits with "cannot
      run at 30 Hz: its timer, TIM1, allows 39..25000 Hz (TIM1 has a 16-bit
      counter ...)". The plan's `--hertz` was calibrate's `--pwmFreq`, and
      its D3 example was wrong as in 6.3: D3 has no floor. 151 tests pass
      on the Mac and the board; mypy reports nothing new.)
- [x] **6.8** Add `InputPinUnoQ`, `input_pin_by_id("UNOQ.D8", pull)` and the
      `UnoQInputPin` enum (Decision 10), over 6.4's batched edges.
      *Verify:* tests pass on Mac and board; `python -m donkeycar.parts.pins
      --out-pin UNOQ.D7 --in-pin UNOQ.D8 -int both` with a D7→D8 jumper counts
      every edge.
      (Done 2026-12-15. `UnoQInputPin` (all 22 pins, with `board_pullup`
      and `exti_partner`) and `InputPinUnoQ` in `pins.py`;
      `input_pin_by_id` and `input_pin` accept UNOQ. Pull-down on D20/D21
      is refused before any bridge traffic (F7); watching edges while the
      shared-line partner watches is a `RuntimeError` naming it (Decision
      7). `UnoQEdgeListener` in `unoq_bridge.py` receives `pin_edges` and
      runs callbacks on its own thread, because the bridge delivers pushes
      on its socket-reader thread, where an `on_input` that calls `input()`
      (as the pins CLI's does) would wait forever for its own reply. Input
      pins register their setup with the writer, so an MCU reset restores
      the pull and the edge watching; found on the board that the writer
      then also tried to *write* them (an `EPERM` warning), fixed: a pin
      registered without a value is never written. Verified on the board:
      `--out-pin UNOQ.D7 --in-pin UNOQ.D8 -int both` counted 30 of 30 edges
      at 5 Hz and 120 of 120 at 20 Hz; A0 was refused while D8 watched;
      after a watchdog reset D8 counted 20 of 20 again. 172 tests pass on
      the Mac and the board; mypy reports nothing new.)
- [x] **6.9** Move the car onto the provider (Decision 3): add `rc_attach` to the
      sketch and point `UnoQRcHatController` at it; remove
      `DRIVE_TRAIN_TYPE = "UNOQ"`, `UnoQRcHatDriver` and
      `arduino/unoq_rc_hat/`; document `PWM_STEERING_THROTTLE` with
      `UNOQ.D2` / `UNOQ.D5` in `cfg_complete.py`.
      *Verify:* on the board, `manage.py drive` with the web controller
      steering a servo holds the target rate at `DRIVE_LOOP_HZ = 20` and at
      `DRIVE_LOOP_HZ = 30` (measured as in §6.6), and recording holds it too.
      Then F3's case: a `DC_TWO_WHEEL_L298N` config on six UNOQ pins (LEDs or
      a meter, no motors needed) holds 30 Hz while throttle is swept through
      repeated direction reversals. Tests pass on Mac and board.
      (Done 2026-12-15. The sketch gained `rc_attach(st, th, mode)`,
      `rc_detach` and `get_rc`: each RC pin's pulses are timed in an
      interrupt and pushed as `rc_input` at 40 Hz, 0 for a channel silent
      for 100 ms. `UnoQRcHatController` takes its pins from
      `UNOQ_RC_STEERING_PIN` / `_THROTTLE_PIN` / `_MODE_PIN` (defaults D3,
      D4, D6, as before) and registers `rc_attach` with the pin writer, so
      an MCU reset turns capture on again. `DRIVE_TRAIN_TYPE = "UNOQ"`,
      `UnoQRcHatDriver`, `UNOQ_STEERING_MID` and `arduino/unoq_rc_hat/` are
      gone; a UNO Q car is `PWM_STEERING_THROTTLE` with `UNOQ.D2` /
      `UNOQ.D5`, documented in `cfg_complete.py`. Verified on the board with
      a mock camera (no USB camera was attached), driven through the web
      controller's websocket, steering read back from the MCU:

      | Run | Steps | Time | Rate |
      |---|---|---|---|
      | Drive, 20 Hz | 400 | 20.14 s | 19.9 Hz |
      | Drive, 30 Hz | 600 | 20.27 s | 29.6 Hz |
      | Record, 20 Hz | 200 | 10.03 s | 19.9 Hz |
      | Record, 30 Hz | 300 | 10.15 s | 29.6 Hz |
      | L298N on A1-A4, D9, D10, 30 Hz, reversing every 0.25 s | 600 | 20.14 s | 29.8 Hz |

      All 36 steering readbacks were right. The L298N check once looked as if
      both direction pins were high; that was the check reading them in two
      calls (the both-high samples moved to the other reversal when the read
      order was swapped). A test now drives the motor part on a fake MCU with
      the writer sending half way through each reversal: both low, never both
      high. RC capture was checked without a receiver, D7 making pulses for
      D8: 1000/1500/2000/1234 us read within 3 us, angles -1/0/+1, and again
      after a watchdog reset; polling (`UNOQ_RC_POLL`) reads the same widths.
      170 tests pass on the Mac; on the board all but
      the two PCA9685 tests, which need Linux I2C and fail on its old checkout
      too.)
      (Repeated 2026-12-15 with a USB camera, `CVCAM` at 160x120: driving
      400 steps in 20.27 s (19.7 Hz) and 600 in 20.46 s (29.3 Hz); recording
      200 in 10.10 s (19.8 Hz) and 300 in 10.27 s (29.2 Hz). All 36 steering
      readbacks right. **The loop rates held, but the recorded images were
      damaged** until the board had a better power supply. Found on the way:

      - The camera (Macally mZoomCam, behind a hub) loses USB data. On its
        first port it opened 7 times in 24, with error -71 in the kernel log;
        on another port it opened 24 in 24 without errors, but `v4l2-ctl`
        shows nearly every raw (YUYV) frame short, and many MJPG frames end
        early. Torn pictures, and a green strip on all 205 images of the 30
        Hz recording. **Cause: the power supply.** The board and its hub
        were fed from a Mac's USB-C port. After a move to a better supply
        (and the reboot that took), same camera and hub port, 300 of 300 raw
        frames were complete. Recording then gave 335 clean 160x120 images
        at 19.7 Hz and 499 at 29.4 Hz, with no USB errors: a usable
        recording.
      - The camera's index changed with that reboot, from 2 to 0, trading
        places with the board's video decoder. Check `CAMERA_INDEX` when the
        camera will not open.
      - `complete.py` ignores `CAMERA_INDEX` for `CVCAM`, always opening
        `/dev/video0`, here the video decoder; these runs used a scratch
        `manage.py` that passes it. Since fixed.
      - 4 of those 205 images were 320x240, not 160x120: `CvCam.poll` stores
        the camera's frame in `self.frame` before resizing it, so the drive
        loop can pick up the unresized one. Since fixed.)
- [x] **6.10** Update `ARDUINO_UNO_Q_SETUP.md` and its test plan for the new
      sketch, the pin ids, the pin table from 6.1, and calibration. (The ESC
      check that was part of this task is now 6.11: no ESC was attached.)
      *Verify:* the test plan is run as written on the board, from a fresh
      ssh session, and every expected value matches.
      (Done 2026-12-15. The guide had no test plan; it now has nine steps.
      Steps 1-8 match on the board, with three substitutions: a clean export
      of this branch in place of `~/projects/donkeycar`, whose checkout is
      older; the web controller driven over its websocket, not by hand in a
      browser; and the servo position read back from the MCU, not watched.
      Step 9 is the ESC check and has not been run. Running the plan found
      two mistakes in the guide, both fixed:

      - The config left `USE_JOYSTICK_AS_DEFAULT` at its default, `True`.
        With no gamepad plugged in, the gamepad part's zeros replace the
        browser's steering, and D2 stayed at centre for the whole drive.
        With `False`, 31 of 31 steering readbacks were right.
      - The D7 to D8 edge count gave 31, not 30, on the first run after an
        MCU reset, because D7 floats until it is set up. With D8 pulled down
        it was 30 in six runs of six.)
- [ ] **6.11** Check what Ed's ESC does when the pulses stop (Decision 4), and
      record it in `ARDUINO_UNO_Q_SETUP.md`. Needs an ESC and motor, wheels off
      the ground. **To be done before the car first drives.**
      *Verify:* step 9 of the setup guide's test plan: with the wheels turning
      slowly, `kill -9` of the drive program stops them within about a second.

### 7.5 Pin map, measured (task 6.1)

Measured on 2026-12-14 with `arduino/unoq_pwm_probe/` (the `pin_info`,
`pin_check` and `find_jumper` calls), one jumper wire from each pin to D4,
and D4 itself checked against D12. The tables inside the sketch come from
the board's devicetree (`arduino:zephyr` 1.0.0), not from this page.

**Every header pin** passed digital output, digital input, internal pull-up
and edge counting (20 of 20 edges). Internal pull-down passed everywhere but
D20/D21 (F7). The 13 PWM pins produced, measured on the pin:

| request | measured, all 13 pins | spread |
|---|---|---|
| 50 Hz, 1500 µs | 50.0 Hz, 1499.2–1499.8 µs | ±1 µs (the `micros()` resolution) |
| 60 Hz, 1500 µs | 60.0 Hz, 1499.2–1499.7 µs | ±1 µs |
| 1 kHz, 250 µs | 1000.4 Hz, 249.6–249.9 µs | |
| 10 kHz, 25 µs | 10003.5–10003.9 Hz, 24.8–25.1 µs | |

(The 0.04% high frequency is the MCU's `micros()` clock against the timer
clock, not the PWM.)

| Pin | Port | EXTI line, shared with | PWM | Timer clock | Lowest PWM | Notes |
|---|---|---|---|---|---|---|
| D0 | PB7 | 7, **A3** | — | | | `Serial1` RX when used |
| D1 | PB6 | 6, **A2** | — | | | `Serial1` TX when used |
| D2 | PB3 | 3 | TIM2_CH2 | 32 MHz, 31 ns | none | |
| D3 | PB0 | 0, **A5** | TIM3_CH3 | 32 MHz, 31 ns | none | §6.3's "avoid" was wrong |
| D4 | PA12 | 12 | — | | | |
| D5 | PA11 | 11, **D20** | TIM1_CH4 | 2.5 MHz, 400 ns | 38.1 Hz | |
| D6 | PB1 | 1, **A4** | TIM3_CH4 | 32 MHz, 31 ns | none | |
| D7 | PB2 | 2 | TIM8_CH4N | 2.5 MHz, 400 ns | 38.1 Hz | complementary, not inverted (F8) |
| D8 | PB4 | 4, **A0** | TIM3_CH1 | 32 MHz, 31 ns | none | |
| D9 | PB8 | 8 | TIM4_CH3 | 32 MHz, 31 ns | none | §6.3's "avoid" was wrong |
| D10 | PB9 | 9 | TIM4_CH4 | 32 MHz, 31 ns | none | |
| D11 | PB15 | 15 | TIM1_CH3N | 2.5 MHz, 400 ns | 38.1 Hz | complementary, not inverted |
| D12 | PB14 | 14 | TIM1_CH2N | 2.5 MHz, 400 ns | 38.1 Hz | core misroutes (F5) |
| D13 | PB13 | 13 | TIM1_CH1N | 2.5 MHz, 400 ns | 38.1 Hz | core misroutes (F5) |
| A0 | PA4 | 4, **D8** | — | | | |
| A1 | PA5 | 5 | — | | | |
| A2 | PA6 | 6, **D1** | — | | | |
| A3 | PA7 | 7, **D0** | — | | | |
| A4 | PC1 | 1, **D6** | — | | | |
| A5 | PC0 | 0, **D3** | — | | | |
| D20 (SDA) | PB11 | 11, **D5** | TIM2_CH4 | 32 MHz, 31 ns | none | board pull-up (F7); core misroutes (F5) |
| D21 (SCL) | PB10 | 10 | TIM2_CH3 | 32 MHz, 31 ns | none | board pull-up (F7); core misroutes (F5) |

"Lowest PWM" is 2.5 MHz / 65,536 for the 16-bit timers, and agrees with the
driver refusing a 1 s period on exactly those five pins (`-134`). Shared
timers: TIM1 drives D5, D11, D12, D13; TIM2 drives D2, D20, D21; TIM3 drives
D3, D6, D8; TIM4 drives D9, D10; TIM8 drives D7.

So the Decision 10 enums are:

- `UnoQOutputPin`, `UnoQInputPin`: all 22 — D0–D13, A0–A5, D20, D21
  (`UnoQInputPin` carries the F7 pull-down exception and the EXTI pairs)
- `UnoQPwmPin`: the 13 — D2, D3, D5, D6, D7, D8, D9, D10, D11, D12, D13,
  D20, D21

