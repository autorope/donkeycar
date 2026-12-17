# Running donkeycar on the Arduino Uno Q

The Uno Q pairs a Qualcomm QRB2210 (aarch64, running Debian 13 trixie) with an
STM32U585 MCU. donkeycar runs on the Linux side. Everything below was verified
on a real board; see `ARDUINO_UNO_Q_PLAN.md` for the work still outstanding.

## What works, and what does not

| | |
|---|---|
| Camera | **Yes** — a USB camera through OpenCV. Use `CAMERA_TYPE = "CVCAM"` and check `CAMERA_INDEX`; see "Power and the USB camera". |
| Autopilot inference | **Yes** — `ai-edge-litert` imports, so `.tflite` models run. |
| Servo output | **Yes** — `DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE"` on `UNOQ` pins, driven by the board's own MCU. No PCA9685 needed. |
| ESC output | The throttle signal is the same kind of pulse, measured correct, but **no ESC has been connected yet**. See "If the host goes silent" before you drive one. |
| Other drive trains on header pins | **Yes** — any that take pin ids. `DC_TWO_WHEEL_L298N` held 30 Hz on six `UNOQ` pins (pin signals checked; no motors attached). |
| Wheel encoders on header pins | **Yes** — one or two, single-channel or quadrature, with debouncing for mechanical ones. Tested with generated pulses; **no real encoder has been connected yet**. See "Wheel encoders". |
| `donkey calibrate` | **Yes** — `--pwm-pin UNOQ.D2`. |
| Driving from a browser | **Yes** — recording with a USB camera at 19.7 Hz (20 Hz target) and 29.4 Hz (30 Hz target). |
| Driving from an RC transmitter | `CONTROLLER_TYPE = "UNOQ"` reads simulated receiver pulses to within 3 µs, but is **untested with a real receiver**. |
| `RPI_GPIO` / `PIGPIO` pin providers | **No** — both are Raspberry Pi only. |
| SSD1306 display, BNO08x IMU | Set `UNOQ_I2C_BUS`. Adafruit's drivers work with simulated devices over the real I2C link, but **no real display or IMU has been connected yet**. See "I2C devices". |
| MPU6050 and MPU9250 IMUs | **No** — their Linux packages cannot reach the header's I2C pins. |
| `donkey ui` | Not installed by the `unoq` extra; see "Optional: kivy". |

A full `manage.py drive` loop has been run on the board with
`DRIVE_TRAIN_TYPE = "MOCK"` (no actuators wired): it started in 4 seconds,
served the web controller, and streamed live MJPEG at ~17 distinct frames per
second from a 20 Hz vehicle loop, using 68% of one core and 89 MB, at a load
average of 0.27. No errors or tracebacks. There is ample headroom on the
board's four cores.

Set `CAMERA_TYPE = "CVCAM"`, **not** `"WEBCAM"`. Despite the name, the
`WEBCAM` path uses `parts/camera.py:Webcam`, which is built on pygame — a
dependency no extra installs. `CVCAM` uses `parts/cv.py:CvCam` over OpenCV,
which is already in the `unoq` extra.

## Install

The board ships `uv` at `~/.local/bin/uv`, which is only on `PATH` after
sourcing its env file. A non-interactive `ssh` command gets neither that nor
the virtualenv, so source both first:

```bash
. ~/.local/bin/env
. ~/env/bin/activate          # the board's stock venv; adjust if you made your own

git clone https://github.com/autorope/donkeycar.git ~/projects/donkeycar
cd ~/projects/donkeycar
uv pip install -e ".[unoq]"
```

If you have no virtualenv yet, make one first — `--system-site-packages`
matches how the board's stock venv is built:

```bash
uv venv --python 3.13 --system-site-packages ~/env   # or: python3 -m venv --system-site-packages ~/env
source ~/env/bin/activate
```

No compiler is required, and that is verified rather than assumed: on a real
board, `uv pip install -e ".[unoq]"` into a fresh venv with
`CC=/bin/false CXX=/bin/false` resolves 69 packages, builds only `donkeycar`
itself (pure Python), and succeeds. The same install of `[pi,dev]` resolves 96
packages and has to compile `spidev`.

If you install `[pi]` instead, it will fail with:

```
× Failed to build `spidev==3.8`
    error: [Errno 2] No such file or directory: 'aarch64-linux-gnu-gcc'
hint: `spidev` was included because `donkeycar[pi]` depends on
      `adafruit-pca9685` -> `adafruit-gpio` -> `spidev`
```

`spidev` publishes no wheels, and the stock image has neither a C toolchain
nor the Python headers. You can work around that with
`sudo apt-get install build-essential python3-dev`, but prefer `[unoq]`,
which drops the deprecated library that pulls `spidev` in at all.

Mind the disk: the stock image leaves about 2.4 GB free on `/`, and the
`unoq` extra uses a good part of it. Do not add torch or tensorflow to the
car — train off-board and copy a `.tflite` across.

## Power and the USB camera

**Power the board from a proper supply, not a computer's USB port.** Fed from
a Mac's USB-C port through a hub, the board itself ran fine, but a USB camera
on that hub lost data in nearly every frame: torn pictures, a green strip along
the bottom, or "Unable to start CvCam", with error -71 in the kernel log. The
drive loop kept its rate throughout, so nothing but the pictures showed it. On
a better supply, with the same camera and hub, every frame was complete. **Look
at a few recorded images before you collect training data.**

**If the board keeps restarting, suspect the power supply first.** Use one that
gives 5 V at 3 A; a hub and camera draw from it too. On a USB charger, with a
hub, a camera and a PCA9685 attached, a board restarted every few seconds and
dropped off the network. It ran normally on an Arduino supply plugged into the
hub's USB-C/PD port, with the PCA9685 removed. Both changed at once, so the
charger is the likely cause, not a proven one. To find yours, shut the board
down, unplug everything from it but its power, then add things back one at a
time. `last -x` lists each restart that was not a clean shutdown as `crash`.

**If the camera has no video device, try another port on the hub.** On one port
the board misread the camera's USB description, twice, so `lsusb` listed the
camera but it had no `/dev/video*` entry. Another port on the same hub worked.
The sign is `No valid video chain found` in the kernel log:

```bash
journalctl -k -b | grep -iE "uvc|usb 1-"
```

**Check the camera's index after every reboot.** The board's own video decoder
and encoder are `/dev/video*` devices too, and they can trade places with the
camera when the board starts. List them with:

```bash
for v in /sys/class/video4linux/*; do echo "$(basename $v): $(cat $v/name)"; done
```

```
video0: Macally mZoomCam: Macally mZoom
video1: Macally mZoomCam: Macally mZoom
video2: qcom-venus-encoder
video3: qcom-venus-decoder
```

Set `CAMERA_INDEX` to the lowest number carrying your camera's name, here 0. If
it names the encoder or decoder instead, the car stops with "Unable to start
CvCam".

## The header pins belong to the MCU

**A PCA9685 on the UNO header SDA/SCL is invisible to Linux.** The
UNO-shaped header is wired to the STM32U585, not the Qualcomm SoC: App Lab's
`unoq-pin-toggle` example drives `D0`–`D21` and `A0`–`A5` from a *sketch*,
the Zephyr overlay declares the header I2C as `i2c3` on the STM32, and the
Linux-side Python API exposes no I2C at all. Confirmed by measurement — with
a powered PCA9685 on the header, a Linux bus scan is unchanged, while a scan
from an MCU sketch finds it at once:

```
i2c_scan -> Wire:none|Wire1:none|Wire2:0x40,0x70
```

(`0x40` is the chip, `0x70` its all-call address. `Wire2` is `i2c3`.)

That scan had the chip on A4/A5. On the pins marked SDA and SCL (D20/D21) it
shows up on `Wire` instead. So Linux reaches an I2C device through the MCU: see
"I2C devices" below.

## Header pins: the `UNOQ` pin provider

The Uno Q does **not** need a PCA9685. The MCU runs one sketch,
`arduino/unoq_pins/`, that offers every header pin to Linux, and
`donkeycar/parts/pins.py` uses it wherever donkeycar takes a pin id.

### Flash the sketch

Once per board; it survives power-off. Flashing replaces whatever sketch the
MCU was running.

```bash
arduino-cli lib install Arduino_RouterBridge
cd ~/projects/donkeycar/arduino/unoq_pins
arduino-cli compile --fqbn arduino:zephyr:unoq .
arduino-cli upload --fqbn arduino:zephyr:unoq .
```

### Pin ids

A pin id is `UNOQ.` and the name printed on the board: `UNOQ.D5`, `UNOQ.A0`.
SDA is `UNOQ.D20` and SCL is `UNOQ.D21`. In code, the enums `UnoQOutputPin`,
`UnoQInputPin` and `UnoQPwmPin` in `parts/pins.py` list the pins that can do
each job, and their values are these ids.

**All 22 pins can be a digital input or output. These 13 can also do PWM:**

| PWM pins | Timer | Frequency | Step |
|---|---|---|---|
| D2, D20, D21 | TIM2, 32-bit | 1–320000 Hz | 31 ns |
| D3, D6, D8 | TIM3, 32-bit | 1–320000 Hz | 31 ns |
| D9, D10 | TIM4, 32-bit | 1–320000 Hz | 31 ns |
| D5, D11, D12, D13 | TIM1, 16-bit | 39–25000 Hz | 400 ns |
| D7 | TIM8, 16-bit | 39–25000 Hz | 400 ns |

What will be refused, with a message saying why:

- **A frequency outside the pin's range**, such as 30 Hz on D5.
- **Two frequencies on one timer.** Pins in the same row share a timer, so they
  must all run at the same frequency. Servos and ESCs at 60 Hz can share.
- **Watching edges on both pins of a pair** that share an interrupt line:
  D0/A3, D1/A2, D3/A5, D5/D20, D6/A4, D8/A0. This affects encoders and RC
  receiver channels, not outputs.
- **A pull-down on D20 or D21.** The board has pull-ups there.

An output pin is a level, not a waveform: switched faster than about 50 Hz,
some changes are skipped. Use a PWM pin for anything that pulses.

The full measured pin map is in `ARDUINO_UNO_Q_PLAN.md` §7.5.

### If the host goes silent

The sketch protects against three failures:

| What happens | What the MCU does |
|---|---|
| The car program crashes or is killed | After 500 ms with no call, stops the pulses on every PWM pin. Digital outputs keep their level. |
| The sketch itself hangs | A hardware watchdog resets the MCU in about 500 ms, and every pin goes idle. |
| The MCU resets while driving | donkeycar notices, sets the pins up again and resends the **current** steering and throttle. |

With `CONTROLLER_TYPE = "UNOQ"`, losing the RC transmitter's signal is handled
by donkeycar instead: it sends stopped throttle and keeps the last steering
angle. Some receivers keep sending pulses after losing the transmitter, which
looks like a good signal, so check yours with the wheels off the ground. While
the autopilot controls the throttle, losing the signal does not stop the car.

What the car does when the pulses stop depends on the servo and the ESC:

- **Steering** may go limp or hold its last angle. The two servos tested held.
- **Throttle: not tested.** No pulses is what an ESC sees when a receiver loses
  signal, and many stop the motor. **Yours must be checked with the wheels off
  the ground before you drive**; step 9 of the test plan is how.

Two cases are not covered. If the drive loop hangs but the program stays
alive, the last throttle keeps being sent. And in the third row, a car that was
moving carries on moving.

### Writing your own sketch

You don't need to for donkeycar. If you do, `analogWrite()` cannot drive a
servo: it runs every pin at 500 Hz. Use Zephyr's `pwm_set_dt()`. Two Arduino
core bugs also matter, both present in `arduino:zephyr` 1.1.0 and worked
around in `unoq_pins`:

- `analogWrite()` sends **D12, D13, D20 and D21** to the wrong pin (each pair
  gets the other's), so they put out nothing. Reported as
  arduino/ArduinoCore-zephyr#835.
- `detachInterrupt()` never releases the pin's interrupt line, so a later
  `attachInterrupt()` on the pin sharing it silently fails.

### Wiring the servo

Any PWM pin will do. This guide uses D2 for steering and D5 for throttle:
signal to the pin, and ground to any header GND.

- **Power the servo externally.** A small servo idles at tens of milliamps but
  can pull over an amp when it stalls or slews under load, which will brown
  out the SoC and reboot Linux. Use a separate pack or BEC, not the board.
- **Ground must be common.** The servo's ground has to reach both its own
  supply's negative *and* a header GND, or the pulse has no reference. This is
  the usual cause of "the signal looks right but nothing moves".
- **The MCU drives 3.3 V logic.** Most hobby servos read a 3.3 V pulse fine,
  but some older analogue ones expect 5 V and will be jittery or dead.

**Verified on hardware:** a Miuzei MG90S driven from D5, and then from D2,
tracked commanded pulse widths correctly across its full travel on both.

**Mind the pulse range when testing.** 1000–2000 µs is the conservative
RC-standard range and yields only about half an MG90S's travel — which looks
convincingly like a broken PWM setup but is not. That servo wants roughly
500–2500 µs for a full 180°. Note this is only for proving the hardware: on a
real car the steering servo is deliberately driven over a *narrower* range so
the linkage never pushes the wheels past their lock, which is what
`STEERING_LEFT_PWM` / `STEERING_RIGHT_PWM` and `donkey calibrate` are for.

### Wheel encoders

One or two wheel encoders can be read on any header pins, with the `unoq_pins` sketch on the MCU. The MCU counts the pulses and
sends the counts to Linux every 10 ms.

Wiring:

- Power the encoder from the board's **3.3 V** pin if it allows it, so that its
  output is 3.3 V too. The header is 3.3 V logic.
- Encoder ground to a header GND, and its signal to any free header pin.
- With two encoders, do not use both pins of a pair that shares an interrupt
  line (listed above). D8 and D10 are a good choice. (`DEBOUNCED` mode, below,
  has no such limit.)

In `myconfig.py`:

```python
HAVE_ODOM = True
ENCODER_TYPE = "GPIO"
ODOM_PIN = "UNOQ.D8"            # the left wheel, if there are two
ENCODER_MODE = "INTERRUPT"      # or "DEBOUNCED"; see below
ENCODER_PPR = 20                # ticks per wheel turn: the slots in the disc,
                                # or twice that in DEBOUNCED mode
ODOM_SMOOTHING = 5              # steadies enc/speed; see below
ENCODER_PULL = "NONE"           # "UP" for an open-collector or open-drain output
WHEEL_RADIUS = 0.0315           # metres; measure your own

# Only for a second encoder, on a differential drive:
# HAVE_ODOM_2 = True
# ODOM_PIN_2 = "UNOQ.D10"       # the right wheel
# AXLE_LENGTH = 0.15            # metres between the two wheels; measure
```

Which `ENCODER_MODE`?

| | Best for | Ticks from a 20-slot wheel | Fastest |
|---|---|---|---|
| `"INTERRUPT"` | clean signals: high-resolution optical and Hall encoders | 20 | 20,000 pulses per second |
| `"DEBOUNCED"` | slow or noisy signals: mechanical encoders, and the slotted wheels on cheap yellow motors | 40 | 312 pulses (625 ticks) per second |

`DEBOUNCED` samples the pin every 100 µs and counts a change once it has lasted
1.5 ms, so bounces are ignored. It counts both edges of each pulse, which
doubles the resolution: **set `ENCODER_PPR` to 40 for 20 slots.** Do not use it
above its limit: it then stops counting, and the car seems to stand still. With
20 slots on the wheel axle and 31.5 mm wheels the limit is about 3 m/s.
`DEBOUNCED` needs the current `arduino/unoq_pins` sketch; flash it again if
yours is older.

**Quadrature encoders** have two signal wires and measure direction as well.
Wire the second signal to another free header pin and add:

```python
ODOM_DATA_PIN = "UNOQ.D10"      # ODOM_PIN, above, is the clock
ENCODER_PPR = 1200              # twice the rated cycles per turn (600 here)

# Only for a second encoder; note the different ODOM_PIN_2:
# ODOM_PIN_2 = "UNOQ.D9"
# ODOM_DATA_PIN_2 = "UNOQ.D11"
```

- They give **two ticks per cycle** in both modes.
- **If one counts backwards, swap its two pin names**; no rewiring. On a
  differential drive the right-hand one usually needs it.
- `TACHOMETER_MODE` does not affect them.
- `"INTERRUPT"` is good for 10,000 cycles per second. Only the clock pins need
  an interrupt line of their own.
- `"DEBOUNCED"` is good for 1,000 cycles per second, more than for a
  single-channel encoder. Far above that it loses count, and can even count
  *backwards*.
- To check one, use the command below with `--data-pin UNOQ.D10`, and turn the
  wheel both ways: the number should go up, then down.

Move any recordings made without odometry out of `data/` first: one tub cannot
hold both kinds.

To check the wiring, run this in the donkeycar directory and turn the wheel
once by hand within its 10 seconds. The first number on the last line should
be close to 1 (it is in turns, with `-ppr` set to your pulses per turn):

```bash
python -m donkeycar.parts.tachometer -p UNOQ.D8 -ppr 20 -r 10 -n 100
```

Add `--pull UP` if your encoder needs `ENCODER_PULL = "UP"`. For `DEBOUNCED` mode
add `--encoder-mode DEBOUNCED` and double `-ppr`.

What to expect in `INTERRUPT` mode, measured with one and two encoders while a 30 Hz loop also
drove a steering and a throttle pin:

- **Distance is exact.** No tick was lost at any rate from 100 to 20,000 per
  second, on both encoders at once, nor after the MCU had reset. (Pulses that
  arrive *during* a reset, about half a second, are lost.)
- **Speed needs smoothing.** The counts arrive in 10 ms batches, so with the
  default `ODOM_SMOOTHING = 1`, `enc/speed` varies by 20-30% around the true
  speed, and single readings can be zero or double it. At 300 ticks per
  second, 5 brought that down to 8%, 10 to 4.5% and 20 to 2%. Readings are
  10 ms apart, so a larger number also lags further behind.
- **Direction is guessed** from the throttle (`TACHOMETER_MODE`), unless the
  encoder is quadrature.
- **Bounces are counted.** A mechanical encoder will over-count; use
  `DEBOUNCED` for one.

### I2C devices

An I2C display or sensor on the header is reached through the MCU, by the
`unoq_pins` sketch. If the car says "The sketch on the UNO Q has no I2C", yours
is from before this was added: flash it again.

Wiring, with the power off:

| Device | Board |
|---|---|
| VCC (or VIN) | **3.3 V** |
| GND | GND |
| SDA | SDA (D20) |
| SCL | SCL (D21) |

Several devices can share those two pins. D20 and D21 have pull-ups on the
board. A4 (SDA) and A5 (SCL) are a second bus, but with no pull-ups of their own;
most breakout boards have them.

Install the drivers you need, in the venv:

```bash
uv pip install adafruit-circuitpython-ssd1306    # display
uv pip install adafruit-circuitpython-bno08x     # IMU
```

In `myconfig.py`:

```python
UNOQ_I2C_BUS = 0                # 0 is D20/D21, 2 is A4/A5

USE_SSD1306_128_32 = True       # the display
SSD1306_RESOLUTION = 1          # 1 = 128x32, 2 = 128x64

HAVE_IMU = True                 # the IMU
IMU_SENSOR = "bno08x"           # the only one that works here
IMU_ADDRESS = 0x4A              # or 0x4B; the default, 0x68, is another sensor's
```

Check that the MCU can see them, while the car is not driving:

```bash
python -c "from donkeycar.parts.unoq import UnoQI2C; print([hex(a) for a in UnoQI2C(0).scan()])"
```

A display is normally `0x3c`, a BNO08x `0x4a` or `0x4b`. An empty list means a
wiring or power problem.

What to expect:

- **It is slow.** The link to the MCU carries about 11 bytes per millisecond, and
  the servo and motor share it. A short transfer takes about 10 ms.
- **The IMU gives 10 readings a second,** not the 20 of other boards. A loop
  reads the latest one, normally at most about 0.1 s old. With a display too, it
  can occasionally be about a second old, so leave the display off if you
  steer by the IMU.
- **The display is redrawn at most once a second,** and only when its text
  changes. That can make a pin write up to about 40 ms late, against 13 ms
  normally.
- **A loose I2C wire does not stop the car.** Transfers fail with an error while
  the servo and motor carry on, and work again when the wire is back. The
  display sets itself up again. An IMU that lost power does not: restart the car
  program.

In your own code, `UnoQI2C(0)` takes the place of `busio.I2C(board.SCL, board.SDA)`,
so other Adafruit I2C drivers should work too. Their PCA9685 driver does.

## Diagnostic sketches

`arduino/unoq_i2c_scan/` scans the MCU's three `Wire` buses and reports over
the bridge; `arduino/unoq_pwm_probe/` measures each pin's abilities. The car
needs neither. **Either one replaces `unoq_pins`**, so flash that again before
you drive. Build and flash with:

```bash
cd arduino/unoq_pwm_probe      # or arduino/unoq_i2c_scan
arduino-cli compile --fqbn arduino:zephyr:unoq .
arduino-cli upload  --fqbn arduino:zephyr:unoq .   # overwrites the MCU sketch
```

## Talking to the MCU from a shell

For bring-up and debugging, `unoq_bridge` has a command line.

**Activate the venv first.** There is no `python` outside it, and the system
`python3` has no donkeycar:

```bash
source ~/env/bin/activate
```

Without that you get `python: command not found`, or
`No module named 'donkeycar'`. If you would rather not activate, call the
venv's interpreter directly: `~/env/bin/python -m donkeycar.parts.unoq_bridge ...`

To have it activated for you on every login, append this to `~/.bashrc`:

```bash
if [ -f "$HOME/env/bin/activate" ]; then
    . "$HOME/env/bin/activate"
fi
```

Debian's `~/.bashrc` returns early for non-interactive shells, so this does
not affect `scp`, `rsync` or `ssh host "<command>"`.

```bash
# is the sketch answering, and what has it seen?
python -m donkeycar.parts.unoq_bridge get_stats

# one pin: [mode, level or duty, hz, edge].  Mode 5 is PWM, 1 an output,
# 0 an input, -1 not set up.  PWM duty is in 1/65536ths of the period.
python -m donkeycar.parts.unoq_bridge pin_state 2

# the lowest and highest PWM frequency a pin can do
python -m donkeycar.parts.unoq_bridge pwm_limits 5
```

In `get_stats`, `boot` goes up at each MCU reset and starts again after a power
cut. `trips` counts the times 500 ms of silence stopped a pulse; it goes up by
one whenever a car program that was driving PWM pins exits.

These calls take Arduino pin numbers: D0–D13 are 0–13, A0–A5 are 14–19, D20 is
20 and D21 is 21. The comment at the top of `unoq_pins.ino` lists every method.

To drive or read pins by id, use the pin tester:

```bash
# servo-style pulses on D2 for 3 seconds: 60 Hz, 9% duty, so 1500 us
python -m donkeycar.parts.pins --pwm-pin UNOQ.D2 --hertz 60 --duty 0.09 --time 3
```

`python -m donkeycar.parts.unoq_bridge --help` lists the rest. If the router
is not running you get
`Cannot reach arduino-router at /var/run/arduino-router.sock`.

These are the same calls the pin provider makes; the class behind them is
`UnoQBridge` in `donkeycar/parts/unoq_bridge.py`. It is donkeycar's own
MsgPack-RPC client, **not** part of Arduino's `arduino_app_bricks` — that
package ships only inside App Lab's Docker image and is not installed on the
board, which is why this speaks the router's protocol directly.

## Car configuration

Create the car with the stock `complete` template. There is no separate Uno Q
template, because nothing about the board needs different *code* — only
different config values:

```bash
donkey createcar --path ~/mycar
```

Then put the following in `~/mycar/myconfig.py`:

```python
# --- camera: USB webcam through OpenCV ---
CAMERA_TYPE = "CVCAM"          # not "WEBCAM", which is the pygame path
CAMERA_INDEX = 0               # check this: see "Power and the USB camera"
IMAGE_W = 160
IMAGE_H = 120
IMAGE_DEPTH = 3

# --- drive train: servo and ESC driven by the board's own MCU ---
# Flash arduino/unoq_pins/ to the MCU first.
DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE"
PWM_STEERING_THROTTLE = {
    "PWM_STEERING_PIN": "UNOQ.D2",
    "PWM_STEERING_SCALE": 1.0,
    "PWM_STEERING_INVERTED": False,
    "PWM_THROTTLE_PIN": "UNOQ.D5",
    "PWM_THROTTLE_SCALE": 1.0,
    "PWM_THROTTLE_INVERTED": False,
    "STEERING_LEFT_PWM": 430,       # replace all five: see "Calibrate"
    "STEERING_RIGHT_PWM": 307,
    "THROTTLE_FORWARD_PWM": 430,
    "THROTTLE_STOPPED_PWM": 368,
    "THROTTLE_REVERSE_PWM": 307,
}

# --- drive from the browser ---
# The default, True, expects a gamepad.  With none plugged in, it overrides
# the browser and the car does not steer.
USE_JOYSTICK_AS_DEFAULT = False

# Optional: drive from an RC receiver instead of the browser.
# Untested with a real receiver.  Needs the setting above to be True.
# CONTROLLER_TYPE = "UNOQ"
# UNOQ_RC_STEERING_PIN = "UNOQ.D3"
# UNOQ_RC_THROTTLE_PIN = "UNOQ.D4"
# UNOQ_RC_MODE_PIN = "UNOQ.D6"     # or None.  Reported as the axis "switch",
#                                  # which does nothing unless you bind it in
#                                  # CONTROLLER_BEHAVIOR_MAP

# --- autopilot: train off-board, run a .tflite here ---
DEFAULT_MODEL_TYPE = "tflite_linear"
TFLITE_NUM_THREADS = 2   # see "Autopilot speed" below
```

`DRIVE_TRAIN_TYPE = "UNOQ"` and the `unoq_rc_hat` sketch, from earlier versions
of this page, are gone. **A config that still names `"UNOQ"` starts with no
steering or throttle and no error**, so change it to the above.

### Calibrate

The five pulse values above are conservative starting points, **not calibration
values for your car**. Uncorrected, they can push the steering linkage past the
wheels' lock. With the **wheels off the ground**, find the steering values:

```bash
donkey calibrate --pwm-pin UNOQ.D2
```

Type a number and press Enter to move the servo; `q` quits. One step is about
4 µs, so 368 is centre (1500 µs), and 246 and 491 are 1000 and 2000 µs. Work
outwards from 368 in small steps, stop before the linkage binds, and note the
values for full left and full right. Do the same for the throttle with
`--pwm-pin UNOQ.D5` to find stopped, full forward and full reverse.

### Drive

```bash
cd ~/mycar
python manage.py drive
```

and open `http://<board>:8887/drive`. With a USB camera, a 20 Hz loop measured
19.7 Hz and a 30 Hz loop 29.4 Hz, both while recording.

If the drive train cannot reach the MCU you will see
`Cannot reach arduino-router at /var/run/arduino-router.sock` — check that
`arduino-router.service` is running and that the sketch is flashed.

Train on a real machine and copy the `.tflite` across. Do not install
tensorflow or torch on the board.

### Autopilot speed

The model runs on the CPU. The board has no NPU, and LiteRT's GPU support
crashes on this processor. By default a `.tflite` model uses one core;
`TFLITE_NUM_THREADS` lets it use more. Measured on the board with
the autopilot driving, recording, a USB camera and the video page open, two
30-second runs of each:

| Model, loop rate | Default | 2 threads | 4 threads |
|---|---|---|---|
| `linear` 160×120, 20 Hz: loop rate | 19.7 Hz | 19.7 Hz | 19.6 Hz |
| ... prediction time, median / 95% | 19 / 24 ms | 12 / 17 ms | 11 / 15 ms |
| `linear` 160×120, 30 Hz: loop rate | 28.9 Hz | 29.1 Hz | 29.1 Hz |
| ... loops that ran late | 15–19% | 1–2% | 2% |
| `linear` 320×240, 20 Hz: loop rate | 10.2 Hz | 16.6 Hz | 18.8 Hz |

The camera supplied a new frame every loop in all of these, and the CPU was
about half busy at 160×120 whatever the setting. At 160×120 and 20 Hz the
default is already fast enough; the setting matters for a 30 Hz loop or a
larger image.

**Use 2.** At 160×120 it is within about 1 ms of 4, and it leaves two cores
for the camera, the web server and anything else you add. Use 4 only for a
larger image, such as 320×240, where it is clearly faster. Three threads
measured the same as four.

## Why the sketch is C++ and not Python

donkeycar is a Python project, and the two boards this drive train is modelled
on — the Robo HAT MM1 and the DIY Robocars RC hat — both run **CircuitPython**
on the microcontroller. So the obvious question is why `arduino/unoq_pins/`
is a `.ino`.

**Because on the UNO Q the MCU cannot run Python, and does not need to.**

The MM1 and the RC hat put a SAMD51 or an RP2040 on a car that has no Linux.
The microcontroller is the only computer there, so everything — pulse maths,
scaling, trim, the serial protocol — has to live on it, and CircuitPython is
what makes that bearable. The UNO Q is a different machine: it *has* a Linux
side, and Arduino's own model for it is
["Python code running on Linux with C code running as a Sketch on the
microcontroller"](https://docs.arduino.cc/tutorials/uno-q/user-manual/).

So the Python did not go away, it moved to where the board puts it:

| | MM1 / DIY hat | UNO Q |
|---|---|---|
| Pulse maths, scaling, trim | CircuitPython on the MCU | **Python** — `parts/actuator.py`, `parts/pins.py` |
| Transport to the host | CircuitPython UART | **Python** — `parts/unoq_bridge.py` |
| Pin timing and PWM generation | CircuitPython on the MCU | C++ sketch |

What stays in C++ is only what must be on the MCU: interrupt-driven RC pulse
capture, `pwm_set_dt()` output, and the failsafe.

The failsafe is the clearest case. It stops the PWM pulses when the host stops
calling — a crashed drive loop, a killed process, a dropped connection. That
was verified by `kill -9`-ing the host program so it could not clean up; the
MCU stopped the pulses on its own. Written in Python on the Linux side it would
die alongside the very thing it exists to protect against.

### Python on the MCU is not available today

Checked on the board and upstream, as of this writing:

- `arduino-cli core search micropython` → *"No platforms matching your
  search."* The only core for this board is `arduino:zephyr`.
- All 27 App Lab example sketches are `.ino`. None is Python. The `python/`
  directories in those examples are the **Linux** half of an app.
- CircuitPython has no STM32U5 port at all — the
  [STM32 port](https://docs.circuitpython.org/en/latest/ports/stm/README.html)
  covers F4, F7 and H7. A draft PR for the UNO Q (adafruit/circuitpython
  #10674) was closed without merging.

### The MicroPython alternative

[MicroPython v1.28 does support STM32U5](https://www.cnx-software.com/2026/04/08/weact-stm32u585ciu6-core-mini-stm32u5-board-supported-by-micropython-v1-28/),
so a Python MCU firmware is not impossible in principle — just not through
Arduino's toolchain. Going that way would mean flashing MicroPython over the
Zephyr firmware, which gives up the Arduino core, `Arduino_RouterBridge` and
App Lab. The MCU would then talk over `/dev/ttyHS1` raw, and since that is
already 115200 and the MM1 protocol is two pulse widths each way, donkeycar's
existing `parts/robohat.py` would drive it with **no new Python part at all**.

That is the most Pythonic end state and reuses the most existing code. It also
means disabling `arduino-router`, which owns that UART and drives MCU reset
over `gpiochip1`, and nobody appears to have run MicroPython on this board's
STM32 yet. It is a spike worth doing before it is a plan worth committing to.

## Why `import board` fails

`adafruit-platformdetect` does not recognise the Uno Q — it reports both chip
and board as `None` — so Adafruit's `import board` raises:

```
>>> import board
  ... your board may not yet be supported. Please open a New Issue ...
```

Forcing a generic board does not help, so do not spend time on it. With
`BLINKA_FORCECHIP=GENERIC_X86 BLINKA_FORCEBOARD=GENERIC_LINUX_PC` you do get
`board.SCL` and `board.SDA`, but constructing the bus then fails with
`ImportError: cannot import name 'i2cPorts' from 'microcontroller.pin'`.

Most `adafruit-circuitpython-*` drivers do not need it. They need an I2C bus
object, and donkeycar provides one: see "I2C devices".

## Optional: kivy

`donkey ui` is **not** installed by the `unoq` extra: it needs kivy, which is
left out to save ~250 MB on a board with little disk to spare, and the UI
belongs on the machine you train on.
The board does have an XFCE desktop, and kivy installs and imports fine there
if you want the UI locally:

```bash
uv pip install kivy "kivy-garden.matplotlib"
```

## Test plan

Run this on a new board, or after changing the sketch or the pin code. It takes
about 15 minutes. It assumes donkeycar is installed as above in
`~/projects/donkeycar`.

**You need:** one jumper wire **from D7 to D8**. A servo on D2 is optional: use
one that isn't connected to a steering linkage. **Leave the ESC disconnected**
until step 9.

Open a new terminal on your computer and log in to the board. Each step says
what you should see. `donkey` programs also print a banner and messages that
`RPi.GPIO` and `pigpio` were not imported; both are normal here.

```bash
ssh arduino@<board>
source ~/env/bin/activate
```

**1. Flash the sketch and check it answers.**

```bash
cd ~/projects/donkeycar/arduino/unoq_pins
arduino-cli compile --fqbn arduino:zephyr:unoq .
arduino-cli upload --fqbn arduino:zephyr:unoq .
sleep 5
python -m donkeycar.parts.unoq_bridge get_stats
```

Expect a line starting `{'batches': 0, 'boot':` and containing `'trips': 0`.

**2. Run the unit tests.**

```bash
cd ~/projects/donkeycar
python -m pytest -q donkeycar/tests/test_unoq.py donkeycar/tests/test_unoq_pins.py donkeycar/tests/test_unoq_pin_writer.py donkeycar/tests/test_cv_camera.py
```

Expect `passed` and no `failed` in the last line.

**3. Output and input.** D7 switches five times a second; D8 reads it through
the jumper and counts each change. (The pull-down keeps the wire low until D7
starts; without it, the first run after an MCU reset can count one extra.)

```bash
python -m donkeycar.parts.pins --out-pin UNOQ.D7 --in-pin UNOQ.D8 --pull down -int both --hertz 5 --time 3 2>/dev/null | grep -c "^[+-] 8"
```

Expect `30`.

**4. Frequency limits.**

```bash
python -m donkeycar.parts.unoq_bridge pwm_limits 2
python -m donkeycar.parts.unoq_bridge pwm_limits 5
donkey calibrate --pwm-pin UNOQ.D5 --pwmFreq 30
```

Expect `[1, 320000]`, then `[39, 25000]`, then a message that D5 cannot do
30 Hz. The last command returns to the prompt by itself.

**5. PWM pulse width, and RC receiver capture.** D7 sends 1500 µs pulses for
8 seconds while the sketch measures them on D8, as if D8 were a receiver
channel.

```bash
python -m donkeycar.parts.pins --pwm-pin UNOQ.D7 --hertz 60 --duty 0.09 --time 8 > /dev/null 2>&1 &
sleep 4
python -m donkeycar.parts.unoq_bridge rc_attach 8 4 -1
python -m donkeycar.parts.unoq_bridge get_rc
wait
python -m donkeycar.parts.unoq_bridge rc_detach
```

Expect `0`; then four numbers, the first within 5 of `1500`, the next two `0`,
and the last under `20`; then `0`.

**6. Failsafe.** This starts pulses on D7 and then says nothing more.

```bash
python -m donkeycar.parts.unoq_bridge pwm_set 7 60 5898
sleep 1
python -m donkeycar.parts.unoq_bridge pin_state 7
python -m donkeycar.parts.unoq_bridge pwm_stop 7
```

Expect `0`; then `[5, 0, 60, 0]`, where the second number, the duty, has gone
to 0; then `0`.

**7. Hardware watchdog.** This hangs the sketch on purpose.

```bash
python -m donkeycar.parts.unoq_bridge get_stats
python -m donkeycar.parts.unoq_bridge debug_hang --timeout 1
sleep 3
python -m donkeycar.parts.unoq_bridge get_stats
```

Expect `debug_hang` to print a timeout error, and `boot` to be one higher in
the second `get_stats` than in the first.

**8. Calibrate and drive.** Find the camera's index first, with the command in
"Power and the USB camera". Then make a test car:

```bash
donkey createcar --path ~/mycar-test
cd ~/mycar-test
```

Put the settings from "Car configuration" in `~/mycar-test/myconfig.py`, with
your `CAMERA_INDEX`, and add `MAX_LOOPS = 1200` so that the car stops by itself
after a minute.

```bash
donkey calibrate --pwm-pin UNOQ.D2
```

Type `368`, `307`, `430`, `368`, then `q`. Expect a servo on D2 to centre, turn
one way, turn the other, and centre again.

```bash
python manage.py drive
```

Open `http://<board>:8887/drive` in a browser on your computer. Expect live
video. Drag the joystick left and right: a servo on D2 should follow. (If it
doesn't, check `USE_JOYSTICK_AS_DEFAULT = False`.) Click
**Start Recording**, steer for ten seconds, and stop recording. When the car
stops, expect `Vehicle executed 1200 steps in` about `60` seconds (under 62).

Copy a few pictures from `~/mycar-test/data/images/` to your computer and
**look at them**. Expect whole pictures: no torn bands, no green strip.

**9. The ESC. Do this before the car first drives. Not yet run by us.**
**Prop the car up so that its wheels are off the ground.** Calibrate the
throttle, put its values in the config, and connect the ESC to D5. Then:

1. Run `python manage.py drive` and give gentle forward throttle from the
   browser, so that the wheels turn slowly.
2. In a second `ssh` session, run `pkill -9 -f "manage.py drive"`.

Expect the wheels to stop within about a second. **If they keep turning, do not
drive this car**: switch off the ESC. It holds its last throttle when the
signal stops, so look in its manual for a "signal loss" or "failsafe" setting.
