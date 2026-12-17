/*
 * unoq_pins - every Arduino UNO Q header pin, served to Linux over the
 * arduino-router bridge, for donkeycar's UNOQ pin provider (parts/pins.py).
 *
 * On the UNO Q the header pins belong to the STM32U585 MCU, not to Linux, so
 * a Linux program can only reach them by asking this sketch.  It does generic
 * pin work -- mode, read, write, PWM -- and leaves the meaning of each pin to
 * the host: which pin is steering, which is throttle, is configuration there.
 *
 * Why C++ and not Python: see ARDUINO_UNO_Q_SETUP.md, "Why the sketch is C++
 * and not Python".  Measurements behind every choice below are in
 * ARDUINO_UNO_Q_PLAN.md, §7 (task 6.1's pin map and findings F5-F9).
 *
 * Pin numbers are the Arduino ones: D0..D13 = 0..13, A0..A5 = 14..19,
 * D20 (SDA) = 20, D21 (SCL) = 21.  Every one of them can be a digital input or
 * output; 13 can do PWM (D2, D3, D5..D13, D20, D21).
 *
 * Bridge interface.  Each call returns 0 or a negative errno:
 *   -EINVAL (-22) not a header pin, or a bad mode/level/duty
 *   -ENODEV (-19) the pin cannot do PWM
 *   -EPERM  (-1)  the pin is not in the mode this needs (e.g. a write to an
 *                 input, a duty for a pin with no pwm_set)
 *   -ERANGE (-34) frequency outside the pin's range (pwm_limits)
 *   -EBUSY  (-16) the pin's timer is already running another pin at a
 *                 different frequency, or (watch_edges) the pin's EXTI
 *                 line is taken by its partner pin
 *   other         passed through from Zephyr's GPIO or PWM driver
 *
 *   pin_mode(pin, mode)            0 input, 1 output starting low,
 *                                  2 input with pull-up, 3 input with
 *                                  pull-down, 4 output starting high.  Stops
 *                                  PWM on the pin first.  Pull-down is refused
 *                                  on D20/D21, whose board pull-ups beat it.
 *   digital_write(pin, level)      pin must be an output
 *   digital_read(pin)              0/1, in any mode (an output reads its pad)
 *   pwm_set(pin, hz, duty)         start or retime PWM; duty is in 1/65536ths
 *                                  of the period, 0..65536
 *   pwm_stop(pin)                  no more pulses; the pin becomes an input
 *   pwm_limits(pin)                [min_hz, max_hz]
 *   pin_write_many([pin, value, ...])
 *                                  value is a level for an output, a duty for
 *                                  a PWM pin.  Returns [boot, trips, then a
 *                                  (pin, error) pair per failed write].  The
 *                                  list must not be empty: the bridge's
 *                                  MsgPack library refuses an empty array.
 *   keep_alive()                   [boot, trips]: tells the host-silence
 *                                  check the host is alive, with nothing to
 *                                  write
 *   rc_attach(st, th, mode)        measure RC receiver pulses on three pins
 *                                  (mode -1 for none) and push them as
 *                                  rc_input (below).  The pins become inputs
 *                                  without pull, and their EXTI lines are
 *                                  taken as by watch_edges.
 *   rc_detach()                    stop measuring
 *   get_rc()                       "st, th, mode, age_ms", for polling: the
 *                                  same widths rc_input pushes, and how old
 *                                  the newest is
 *   watch_edges(pin, edge)         count edges on an input pin: 1 rising,
 *                                  2 falling, 3 both.  The counts are pushed
 *                                  as pin_edges (below).  Only one pin per
 *                                  EXTI line can be watched: the pairs are
 *                                  D0/A3, D1/A2, D3/A5, D5/D20, D6/A4, D8/A0.
 *   watch_debounced(pin, edge)     as watch_edges, for slow or noisy signals
 *                                  such as mechanical encoders: the pin is
 *                                  sampled every 100 us, and a new level
 *                                  counts as an edge once 15 samples in a row
 *                                  agree (1.5 ms).  So each level must last
 *                                  1.6 ms: at most 312 pulses a second.  Uses
 *                                  no EXTI line, so any pins will do.
 *   watch_quadrature(clock, data, mode)
 *                                  a two-channel encoder: count two ticks per
 *                                  cycle, up when the data pin's signal lags
 *                                  the clock's and down when it leads.  mode
 *                                  1 uses the clock pin's interrupt (and so
 *                                  its EXTI line), for clean signals; mode 2
 *                                  samples both pins every 100 us and rides
 *                                  out contact bounce, up to about 1000
 *                                  cycles a second.  Pushed as pin_edges
 *                                  under the clock pin, count negative when
 *                                  going backwards.  Both pins must already
 *                                  be inputs; giving either another use stops
 *                                  the counting.
 *   unwatch_edges(pin)             stop any kind of watching, pushing any
 *                                  edges still counted
 *   i2c_open(bus)                  use two pins as an I2C bus, at 400 kHz:
 *                                  bus 0 is D20/D21, 1 is the core's Wire1
 *                                  (not on the header), 2 is A4/A5.  -EBUSY if
 *                                  either pin is in use as anything but a
 *                                  plain input.  Until i2c_close, the calls
 *                                  above that would change those pins return
 *                                  -EBUSY.
 *   i2c_close(bus)                 the pins become plain inputs
 *   i2c_transfer(bus, addr, out, in_len)
 *                                  write the bytes `out` (may be empty), then
 *                                  read in_len bytes (may be 0), with a
 *                                  repeated start between.  Both empty just
 *                                  asks whether the address answers.  Returns
 *                                  bytes: an errno (0 for success), then what
 *                                  was read.  Opens the bus if need be, so
 *                                  nothing has to be redone after a reset.
 *   i2c_fill(offset, bytes)        A request must fit in 256 bytes, so longer
 *   i2c_exchange(bus, addr, out_len, in_len)
 *   i2c_fetch(offset, len)         transfers go through a buffer here: fill
 *                                  it in pieces from offset 0, exchange (one
 *                                  transfer on the wire), fetch the reply in
 *                                  pieces.  -ENODATA if the buffer does not
 *                                  hold out_len bytes, e.g. after a reset.
 *   i2c_scan(bus)                  bytes: an errno, then each address that
 *                                  answers
 *   pin_state(pin)                 [mode, level or duty, hz, edge]; mode as
 *                                  for pin_mode, or 5 PWM, 6 I2C, -1 never set
 *                                  up;
 *                                  edge as for watch_edges, 4 RC, 5..7 is
 *                                  watch_debounced's edge + 4, 8 and 9 are
 *                                  watch_quadrature's mode + 7, 0 none
 *   get_stats()                    {boot, uptime_ms, calls, batches,
 *                                  pin_writes, trips, reset_flags, hang_ms,
 *                                  edges, edge_pushes, rc_pushes, samples}
 *   debug_hang()                   never returns: proves the hardware
 *                                  watchdog resets a hung MCU
 *
 * Pushed to the host (a notification; the host provides the method):
 *   pin_edges(pin, count, level)   every 10 ms, for each watched pin that saw
 *                                  edges: how many, and the pin's level now.
 *                                  Counted in an interrupt, so none is lost
 *                                  between pushes; but the host learns of
 *                                  them up to ~10 ms (plus a round trip)
 *                                  late, so this is for counting, not timing.
 *   rc_input(st_us, th_us, mode_us)
 *                                  every 25 ms while rc_attach is on: the
 *                                  last pulse width on each RC pin, measured
 *                                  here in the interrupt, or 0 if that pin
 *                                  has had no valid pulse for 100 ms.  Timing
 *                                  a 1-2 ms pulse needs the MCU; the host is
 *                                  a round trip away.
 *
 * Safety:
 *   - Host silence.  500 ms with no call sets every PWM pin to duty 0, i.e.
 *     no pulses: what an ESC sees when a receiver loses signal, and a stopped
 *     H-bridge.  Digital outputs keep their level.  `trips` counts these, so
 *     the host knows to resend its values.
 *   - A hung MCU.  The host-silence check runs in loop(), so it cannot cover
 *     a hung loop() (F9).  The STM32's independent watchdog does: loop()
 *     feeds it, and 500 ms without that resets the MCU, which stops all PWM.
 *   - MCU resets.  `boot` counts boots in a backup register that survives a
 *     reset (not a power cut).  When it changes, the MCU has lost every pin's
 *     setup, and the host must redo it.
 *
 * Each method's C function is named rpc_<method>, because Zephyr already
 * has a pwm_set().  The pin calls are registered with Bridge.provide_safe,
 * which should run them in loop(), but the bridge's own thread takes most of
 * them, and it can interrupt loop() at any point.  So every pin call, and
 * loop()'s work on the pins, holds pin_mutex (PinLock).  A pin call that hangs
 * then also stops loop(), which the watchdog catches.
 */
#include <Arduino_RouterBridge.h>
#include <Wire.h>
#include <errno.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/drivers/pwm.h>
#include <zephyr/dt-bindings/pinctrl/stm32-pinctrl.h>   /* STM32_PORT_SHIFT etc. */

/* Types live above the first function: the Arduino build inserts function
 * prototypes there, and they mention these. */

using IntList = MsgPack::arr_t<int>;
using Bytes   = MsgPack::bin_t<uint8_t>;
using Stats   = MsgPack::map_t<MsgPack::str_t, int>;

enum PinUse : int {
  MODE_NONE        = -1,  /* never set up since boot */
  MODE_INPUT       = 0,
  MODE_OUTPUT_LOW  = 1,
  MODE_INPUT_PU    = 2,
  MODE_INPUT_PD    = 3,
  MODE_OUTPUT_HIGH = 4,
  MODE_PWM         = 5,
  MODE_I2C         = 6,
};

struct PinState {
  int      mode;    /* PinUse; MODE_OUTPUT_LOW stands for any output */
  int      value;   /* output level, or PWM duty in 1/65536ths */
  uint32_t hz;      /* PWM frequency, 0 when not PWM */
};

/* EdgeWatch.edge values beyond the 1 rising, 2 falling, 3 both of watch_edges. */
static const int EDGE_RC = 4;
static const int EDGE_DEBOUNCED = 4;   /* added to 1..3: 5, 6, 7 */
static const int EDGE_QUAD = 8;        /* quadrature clock, by interrupt */
static const int EDGE_QUAD_SAMPLED = 9;   /* quadrature clock, sampled */

/* One per header pin.  cb comes first: the interrupt handler gets a pointer
 * to it and casts back to the EdgeWatch. */
struct EdgeWatch {
  struct gpio_callback cb;
  volatile int edge; /* 0 not watched, 1 rising, 2 falling, 3 both, 4 RC,
                      * 5 rising, 6 falling, 7 both, debounced,
                      * 8, 9 quadrature clock */
  int      n;        /* Arduino pin number */
  atomic_t count;    /* edges since the last push; signed for quadrature */
  volatile uint32_t rc_rise;    /* RC: micros() at the last rising edge */
  volatile uint32_t rc_width;   /* RC: last valid pulse, us */
  volatile uint32_t rc_stamp;   /* RC: millis() when it was measured */
  uint16_t history;             /* debounced: last 16 samples, newest lowest */
  volatile int stable;          /* debounced: the level last accepted */
  int      data;                /* quadrature: the data pin */
  uint8_t  last;                /* quadrature, sampled: clock and data bits */
  int      steps;               /* quadrature, sampled: not yet a tick */
};

struct GpioRef {
  uint32_t port_addr;   /* GPIO controller register base */
  uint8_t  pin;         /* pin within the port */
};

struct PinctrlRef {
  const struct device *dev;
  uint32_t pinmux;      /* STM32_PINMUX(): port, line, mode */
  uint8_t  idx;         /* position in the device's "arduino" pinctrl state */
};

struct I2cBus {
  const struct device *dev;
  arduino::ZephyrI2C  *wire;
  int sda;              /* Arduino pin numbers, or -1 if not on the header */
  int scl;
};

/* Held while its variable is in scope. */
static struct k_mutex pin_mutex;
struct PinLock {
  PinLock()  { k_mutex_lock(&pin_mutex, K_FOREVER); }
  ~PinLock() { k_mutex_unlock(&pin_mutex); }
};

struct PwmLimits {
  int min_hz;
  int max_hz;
};

/* ---------- tables from the devicetree ---------- */

#define ZU DT_PATH(zephyr_user)
#define GPIO_REF(node, prop, idx) \
  { DT_REG_ADDR(DT_GPIO_CTLR_BY_IDX(node, prop, idx)), DT_GPIO_PIN_BY_IDX(node, prop, idx) },
#define GPIO_SPEC(node, prop, idx) GPIO_DT_SPEC_GET_BY_IDX(node, prop, idx),
#define PWM_SPEC(node, prop, idx)  PWM_DT_SPEC_GET_BY_IDX(node, idx),
#define PWM_TIMER(node, prop, idx) DT_REG_ADDR(DT_PARENT(DT_PWMS_CTLR_BY_IDX(node, idx))),

static const GpioRef digital_refs[] = { DT_FOREACH_PROP_ELEM(ZU, digital_pin_gpios, GPIO_REF) };
static const struct gpio_dt_spec digital_specs[] = { DT_FOREACH_PROP_ELEM(ZU, digital_pin_gpios, GPIO_SPEC) };
static const GpioRef pwm_refs[] = { DT_FOREACH_PROP_ELEM(ZU, pwm_pin_gpios, GPIO_REF) };
static const struct pwm_dt_spec pwm_specs[] = { DT_FOREACH_PROP_ELEM(ZU, pwms, PWM_SPEC) };
static const uint32_t pwm_timers[] = { DT_FOREACH_PROP_ELEM(ZU, pwms, PWM_TIMER) };

/* Every timer's "arduino" pinctrl entries.  The core's analogWrite() picks an
 * entry by position, and on this board's overlay the order is wrong for TIM1
 * (D12/D13) and TIM2 (D20/D21), so it routes those to the wrong pad (F5,
 * arduino/ArduinoCore-zephyr#835).  route_pwm() matches on the pad instead. */
#define PCTL_ENTRY(node, prop, idx) \
  { DEVICE_DT_GET(node), DT_PROP(DT_PHANDLE_BY_IDX(node, prop, idx), pinmux), idx },
#define PCTL_NODE(node) \
  COND_CODE_1(DT_NODE_HAS_PROP(node, pinctrl_2), (DT_FOREACH_PROP_ELEM(node, pinctrl_2, PCTL_ENTRY)), ())
static const PinctrlRef pwm_pinctrl[] = { DT_FOREACH_STATUS_OKAY(st_stm32_pwm, PCTL_NODE) };

namespace zephyr { namespace arduino {
int init_dev_apply_channel_pinctrl(const struct device *dev, size_t state_pin_idx);
} }

#define COUNT(a) ((int)(sizeof(a) / sizeof((a)[0])))

static const int HEADER_PINS = 22;   /* D0..D13, A0..A5, D20, D21 */
static PinState pins[HEADER_PINS];
static EdgeWatch watches[HEADER_PINS];

/* ---------- registers outside Zephyr's reach ---------- *
 * The watchdog, reset flags and backup registers, through ST's own CMSIS
 * definitions (stm32u585xx.h, already included by Zephyr).  Zephyr's watchdog
 * and hwinfo drivers are not built into the Arduino loader. */
static const int BKP_BOOT_REG = 31;        /* 0xB007nnnn: boot count */
static const int BKP_HANG_REG = 30;        /* ms debug_hang() lived */
static const uint32_t BOOT_MAGIC = 0xB0070000u;
#define BKPR(n) ((&TAMP->BKP0R)[n])

/* LSI 32 kHz / 32 = 1 kHz ticks; 500 ticks = 500 ms. */
static const uint32_t WATCHDOG_RELOAD = 500;

/* ---------- state ---------- */

static const uint32_t FAILSAFE_MS = 500;
static uint32_t last_host_ms = 0;
static bool     tripped      = false;

static int      boot         = 0;
static int      reset_flags  = 0;   /* RCC_CSR[31:24] at boot */
static int      hang_ms      = 0;
static int      calls        = 0;
static int      batches      = 0;
static int      pin_writes   = 0;
static int      trips        = 0;
static int      edges        = 0;   /* edges pushed to the host, in total */
static int      rc_pushes    = 0;   /* rc_input notifications sent */

/* RC receiver pins: steering, throttle, mode; -1 when not attached. */
static int rc_pins[3] = {-1, -1, -1};
static const uint32_t RC_MIN_US = 800;      /* a pulse outside this is noise */
static const uint32_t RC_MAX_US = 2200;
static const uint32_t RC_STALE_MS = 100;    /* older than this reports 0 */
static const uint32_t RC_PUSH_MS = 25;      /* 40 Hz, as the RC hat used */
static uint32_t last_rc_push_ms = 0;
static volatile int samples  = 0;   /* debounce timer ticks */
static int      edge_pushes  = 0;   /* pin_edges notifications sent */

static const uint32_t EDGE_PUSH_MS = 10;
static uint32_t last_edge_push_ms = 0;

/* I2C.  In the order of the devicetree's i2cs, which the core names Wire,
 * Wire1 and Wire2. */
#define I2C_DEV(i) DEVICE_DT_GET(DT_PHANDLE_BY_IDX(ZU, i2cs, i))
static const I2cBus i2c_buses[] = {
  { I2C_DEV(0), &Wire,  20, 21 },
  { I2C_DEV(1), &Wire1, -1, -1 },
  { I2C_DEV(2), &Wire2, 18, 19 },
};
static bool     i2c_is_open[3];
static const int I2C_BUFFER = 1100;        /* a 128x64 display writes 1025 */
static uint8_t  i2c_buffer[I2C_BUFFER];
static int      i2c_filled   = 0;          /* bytes waiting to be written */
static int      i2c_received = 0;          /* bytes waiting to be fetched */

/* ---------- pins ---------- */

static bool valid_pin(int n) { return n >= 0 && n < HEADER_PINS && n < COUNT(digital_refs); }

/* D20/D21 are the I2C pins, with pull-ups on the board (F7). */
static bool board_pullup(int n) { return n == 20 || n == 21; }

static bool is_output(int n) {
  return pins[n].mode == MODE_OUTPUT_LOW || pins[n].mode == MODE_OUTPUT_HIGH;
}

/* PWM index for Arduino pin n, or -1. */
static int pwm_index(int n) {
  if (!valid_pin(n)) return -1;
  for (int i = 0; i < COUNT(pwm_refs) && i < COUNT(pwm_specs); i++) {
    if (pwm_refs[i].port_addr == digital_refs[n].port_addr &&
        pwm_refs[i].pin == digital_refs[n].pin) return i;
  }
  return -1;
}

/* Route Arduino pin n's pad to its timer, by pad rather than by position. */
static int route_pwm(int n) {
  int i = pwm_index(n);
  if (i < 0) return -ENODEV;
  uint32_t port = ((digital_refs[n].port_addr & ~0x10000000u) - 0x42020000u) / 0x400u;
  for (int e = 0; e < COUNT(pwm_pinctrl); e++) {
    const PinctrlRef &r = pwm_pinctrl[e];
    if (r.dev == pwm_specs[i].dev &&
        ((r.pinmux >> STM32_PORT_SHIFT) & STM32_PORT_MASK) == port &&
        ((r.pinmux >> STM32_LINE_SHIFT) & STM32_LINE_MASK) == digital_refs[n].pin) {
      return zephyr::arduino::init_dev_apply_channel_pinctrl(r.dev, r.idx);
    }
  }
  return -ENODEV;
}

/* TIM2..TIM5 have 32-bit counters; TIM1 and TIM8 16-bit (§7.5). */
static bool timer_is_16bit(uint32_t addr) {
  uint32_t a = addr & ~0x10000000u;
  return a == 0x40012C00u /* TIM1 */ || a == 0x40013400u /* TIM8 */;
}

/* Frequencies a PWM pin can produce, in whole hertz.  The floor is where the
 * period stops fitting a 16-bit counter: 2.5 MHz / 65536 = 38.1 Hz, so 39 Hz
 * is the lowest whole number (D5, D7, D11, D12, D13).  32-bit timers go down
 * to 1 Hz.  The ceiling keeps at least 100 duty steps per period. */
static PwmLimits pwm_limits_of(int i) {
  PwmLimits lim = {0, 0};
  /* The core initialises timers on first use, and an uninitialised one
   * reports a clock of 0.  Initialising is safe here: every timer's default
   * pinctrl state is empty, so it takes no pad (route_pwm does that). */
  if (!device_is_ready(pwm_specs[i].dev) && device_init(pwm_specs[i].dev) < 0) return lim;
  uint64_t cps = 0;
  if (pwm_get_cycles_per_sec(pwm_specs[i].dev, pwm_specs[i].channel, &cps) != 0 || cps == 0) {
    return lim;
  }
  lim.min_hz = timer_is_16bit(pwm_timers[i]) ? (int)((cps + 65535) / 65536) : 1;
  lim.max_hz = (int)(cps / 100);
  return lim;
}

static int apply_pwm(int n, uint32_t hz, int duty) {
  int i = pwm_index(n);
  uint32_t period_ns = NSEC_PER_SEC / hz;
  uint32_t pulse_ns  = (uint32_t)(((uint64_t)period_ns * (uint32_t)duty) >> 16);
  return pwm_set_dt(&pwm_specs[i], period_ns, pulse_ns);
}

static int configure_gpio(int n, int mode) {
  gpio_flags_t flags;
  switch (mode) {
    case MODE_INPUT:       flags = GPIO_INPUT; break;
    case MODE_INPUT_PU:    flags = GPIO_INPUT | GPIO_PULL_UP; break;
    case MODE_INPUT_PD:    flags = GPIO_INPUT | GPIO_PULL_DOWN; break;
    case MODE_OUTPUT_LOW:  flags = GPIO_OUTPUT_LOW; break;
    case MODE_OUTPUT_HIGH: flags = GPIO_OUTPUT_HIGH; break;
    default: return -EINVAL;
  }
  /* Configuring the pad as a GPIO also takes it back from a timer. */
  return gpio_pin_configure(digital_specs[n].port, digital_specs[n].pin, flags);
}

static void stop_pwm(int n) {
  int i = pwm_index(n);
  if (i >= 0) pwm_set_dt(&pwm_specs[i], 0, 0);   /* period 0 disables the channel */
  configure_gpio(n, MODE_INPUT);
  pins[n] = {MODE_INPUT, 0, 0};
}

static int write_one(int n, int value) {
  if (!valid_pin(n)) return -EINVAL;
  if (is_output(n)) {
    if (value != 0 && value != 1) return -EINVAL;
    int rc = gpio_pin_set_raw(digital_specs[n].port, digital_specs[n].pin, value);
    if (rc == 0) pins[n].value = value;
    return rc;
  }
  if (pins[n].mode == MODE_PWM) {
    if (value < 0 || value > 65536) return -EINVAL;
    int rc = apply_pwm(n, pins[n].hz, value);
    if (rc == 0) pins[n].value = value;
    return rc;
  }
  return -EPERM;
}

/* ---------- edges ---------- *
 * Through Zephyr's GPIO API rather than attachInterrupt(): the core's
 * detachInterrupt() never releases the EXTI line (F6), so a pin's partner
 * could never be watched afterwards. */

static bool is_i2c(int n) { return pins[n].mode == MODE_I2C; }

static bool is_input(int n) {
  return pins[n].mode == MODE_INPUT || pins[n].mode == MODE_INPUT_PU ||
         pins[n].mode == MODE_INPUT_PD;
}

static void on_edge(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t fired) {
  ARG_UNUSED(port);
  ARG_UNUSED(fired);
  atomic_inc(&((EdgeWatch *)cb)->count);
}

/* An RC pin: time each high pulse, rising edge to falling edge. */
static void on_rc_edge(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t fired) {
  ARG_UNUSED(fired);
  EdgeWatch *w = (EdgeWatch *)cb;
  uint32_t now = micros();
  if (gpio_pin_get_raw(port, digital_specs[w->n].pin) == 1) {
    w->rc_rise = now;
  } else {
    uint32_t width = now - w->rc_rise;
    if (width >= RC_MIN_US && width <= RC_MAX_US) {
      w->rc_width = width;
      w->rc_stamp = millis();
    }
  }
}

/* The pin's latest RC pulse, or 0 if it has had none for RC_STALE_MS. */
static int rc_width_of(int n) {
  if (n < 0) return 0;
  uint32_t stamp = watches[n].rc_stamp, width = watches[n].rc_width;
  if (width == 0 || millis() - stamp > RC_STALE_MS) return 0;
  return (int)width;
}

/* Debounced pins are sampled by a kernel timer, in its interrupt: loop() also
 * runs the bridge calls, which would leave gaps.  One kernel tick is 100 us.
 * The method is arduino/mono_encoder's: an accepted change is one old level
 * followed by 15 new ones. */
static bool is_debounced(int n) { return watches[n].edge > EDGE_DEBOUNCED && watches[n].edge < EDGE_QUAD; }
static bool is_quadrature(int n) { return watches[n].edge >= EDGE_QUAD; }
/* Read by the timer, so not by an interrupt. */
static bool is_sampled(int n) { return is_debounced(n) || watches[n].edge == EDGE_QUAD_SAMPLED; }

static int raw_level(int n) { return gpio_pin_get_raw(digital_specs[n].port, digital_specs[n].pin) == 1; }

/* A quadrature clock edge, either way.  Forwards, (clock, data) goes 11, 01,
 * 00, 10, so after a clock edge the two differ; backwards they agree.  Using
 * both edges means a wheel shaking on one counts up and down, not always up. */
static void on_quad_edge(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t fired) {
  ARG_UNUSED(port);
  ARG_UNUSED(fired);
  EdgeWatch *w = (EdgeWatch *)cb;
  int clock = raw_level(w->n), data = raw_level(w->data);
  atomic_add(&w->count, clock != data ? 1 : -1);
}

/* One 100 us sample of a quadrature pair.  The table, from
 * arduino/quadrature_encoder, gives the direction of the step from the last
 * (clock, data) to this one: a bounce steps there and back, adding nothing.
 * Four steps are a cycle, so two make a tick. */
static void sample_quadrature(EdgeWatch &w) {
  static const int8_t STEP[] = {0,-1,1,0,1,0,0,-1,-1,0,0,1,0,1,-1,0};
  w.last = (uint8_t)(((w.last & 3) << 2) | (raw_level(w.n) << 1) | raw_level(w.data));
  w.steps += STEP[w.last];
  if (w.steps >= 2)  { w.steps -= 2; atomic_inc(&w.count); }
  if (w.steps <= -2) { w.steps += 2; atomic_dec(&w.count); }
}

static void on_sample(struct k_timer *timer) {
  ARG_UNUSED(timer);
  samples++;
  for (int n = 0; n < HEADER_PINS; n++) {
    EdgeWatch &w = watches[n];
    if (w.edge == EDGE_QUAD_SAMPLED) sample_quadrature(w);
    if (!is_debounced(n)) continue;
    int level = raw_level(n);
    w.history = (uint16_t)((w.history << 1) | level);
    if (w.history == (w.stable ? 0x8000u : 0x7FFFu)) {
      w.stable = !w.stable;
      int edge = w.stable ? 1 : 2;
      if ((w.edge - EDGE_DEBOUNCED) & edge) atomic_inc(&w.count);
    }
  }
}

static struct k_timer sample_timer;
static bool sampling = false;

/* Run the timer only while a pin needs it. */
static void update_sampling() {
  bool needed = false;
  for (int n = 0; n < HEADER_PINS; n++) needed = needed || is_sampled(n);
  if (needed && !sampling) {
    k_timer_init(&sample_timer, on_sample, NULL);
    k_timer_start(&sample_timer, K_TICKS(1), K_TICKS(1));
  } else if (!needed && sampling) {
    k_timer_stop(&sample_timer);
  }
  sampling = needed;
}

/* Arm pin n's interrupt: edge 1..3 counts edges, 4 measures RC pulses,
 * EDGE_QUAD counts a quadrature clock (set .data first).
 * The pin must already be an input.  -EBUSY if its EXTI partner is armed. */
static int arm(int n, int edge) {
  for (int k = 0; k < HEADER_PINS; k++) {
    if (k != n && watches[k].edge != 0 && !is_sampled(k) &&
        digital_refs[k].pin == digital_refs[n].pin) return -EBUSY;
  }
  static const gpio_flags_t flags[] = {0, GPIO_INT_EDGE_RISING, GPIO_INT_EDGE_FALLING,
                                       GPIO_INT_EDGE_BOTH, GPIO_INT_EDGE_BOTH};
  const struct device *port = digital_specs[n].port;
  gpio_pin_t pin = digital_specs[n].pin;
  watches[n].n = n;
  atomic_set(&watches[n].count, 0);
  watches[n].rc_width = 0;
  watches[n].rc_stamp = 0;
  gpio_init_callback(&watches[n].cb, edge == EDGE_RC ? on_rc_edge : edge == EDGE_QUAD ? on_quad_edge : on_edge,
                     BIT(pin));
  int rc = gpio_add_callback(port, &watches[n].cb);
  if (rc != 0) return rc;
  rc = gpio_pin_interrupt_configure(port, pin, edge == EDGE_QUAD ? GPIO_INT_EDGE_BOTH : flags[edge]);
  if (rc != 0) {
    gpio_remove_callback(port, &watches[n].cb);
    return rc;
  }
  watches[n].edge = edge;
  return 0;
}

static void send_edges(int n, int count, int level) {
  Bridge.notify("pin_edges", n, count, level);
  edges += abs(count);
  edge_pushes++;
}

static void push_edges(int n) {
  int count = (int)atomic_set(&watches[n].count, 0);
  if (count == 0) return;
  int level = is_debounced(n) ? watches[n].stable
                              : gpio_pin_get_raw(digital_specs[n].port, digital_specs[n].pin);
  send_edges(n, count, level);
}

static void unwatch(int n) {
  if (watches[n].edge == 0) return;
  if (is_sampled(n)) {
    int level = is_debounced(n) ? watches[n].stable : raw_level(n);
    watches[n].edge = 0;
    update_sampling();
    int count = (int)atomic_set(&watches[n].count, 0);
    if (count != 0) send_edges(n, count, level);
    return;
  }
  gpio_pin_interrupt_configure(digital_specs[n].port, digital_specs[n].pin, GPIO_INT_DISABLE);
  gpio_remove_callback(digital_specs[n].port, &watches[n].cb);
  watches[n].edge = 0;
  push_edges(n);
  for (int c = 0; c < 3; c++) {
    if (rc_pins[c] == n) rc_pins[c] = -1;   /* e.g. pin_mode on an RC pin */
  }
}

/* Pin n is about to be given another use: stop watching it, and any encoder
 * whose data pin it is. */
static void release(int n) {
  unwatch(n);
  for (int k = 0; k < HEADER_PINS; k++) {
    if (is_quadrature(k) && watches[k].data == n) unwatch(k);
  }
}

static void rc_detach() {
  for (int c = 0; c < 3; c++) {
    if (rc_pins[c] >= 0) unwatch(rc_pins[c]);
  }
}

/* Any call from the host proves it is alive. */
static void host_seen() {
  calls++;
  last_host_ms = millis();
  tripped = false;
}

/* ---------- bridge surface ---------- */

int rpc_pin_mode(int n, int mode) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  if (mode < MODE_INPUT || mode > MODE_OUTPUT_HIGH) return -EINVAL;
  if (mode == MODE_INPUT_PD && board_pullup(n)) return -EINVAL;
  if (is_i2c(n)) return -EBUSY;
  release(n);
  if (pins[n].mode == MODE_PWM) stop_pwm(n);
  int rc = configure_gpio(n, mode);
  if (rc != 0) return rc;
  pins[n].mode  = mode;
  pins[n].value = (mode == MODE_OUTPUT_HIGH) ? 1 : 0;
  pins[n].hz    = 0;
  if (mode == MODE_OUTPUT_HIGH) pins[n].mode = MODE_OUTPUT_LOW;   /* "an output" */
  return 0;
}

int rpc_digital_write(int n, int level) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  if (!is_output(n)) return -EPERM;
  pin_writes++;
  return write_one(n, level);
}

int rpc_digital_read(int n) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  return gpio_pin_get_raw(digital_specs[n].port, digital_specs[n].pin);
}

int rpc_pwm_set(int n, int hz, int duty) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  int i = pwm_index(n);
  if (i < 0) return -ENODEV;
  if (duty < 0 || duty > 65536) return -EINVAL;
  PwmLimits lim = pwm_limits_of(i);
  if (hz < lim.min_hz || hz > lim.max_hz) return -ERANGE;
  if (is_i2c(n)) return -EBUSY;

  /* One timer has one period register: a second pin asking for another
   * frequency would silently retime the first (Zephyr's driver allows it). */
  for (int k = 0; k < HEADER_PINS; k++) {
    if (k == n || pins[k].mode != MODE_PWM) continue;
    int j = pwm_index(k);
    if (pwm_specs[j].dev == pwm_specs[i].dev && pins[k].hz != (uint32_t)hz) return -EBUSY;
  }

  release(n);
  bool was_pwm = pins[n].mode == MODE_PWM;
  if (!was_pwm) {
    int rc = route_pwm(n);
    if (rc != 0) return rc;
  }
  int rc = apply_pwm(n, (uint32_t)hz, duty);
  if (rc != 0) {
    if (!was_pwm) configure_gpio(n, MODE_INPUT);
    return rc;
  }
  pins[n] = {MODE_PWM, duty, (uint32_t)hz};
  return 0;
}

int rpc_pwm_stop(int n) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  if (pwm_index(n) < 0) return -ENODEV;
  if (pins[n].mode == MODE_PWM) stop_pwm(n);
  return 0;
}

IntList rpc_pwm_limits(int n) {
  PinLock lock;
  host_seen();
  IntList out;
  int i = pwm_index(n);
  if (i < 0) {
    out.push_back(valid_pin(n) ? -ENODEV : -EINVAL);
    return out;
  }
  PwmLimits lim = pwm_limits_of(i);
  out.push_back(lim.min_hz);
  out.push_back(lim.max_hz);
  return out;
}

IntList rpc_pin_write_many(IntList pv) {
  PinLock lock;
  host_seen();
  batches++;
  IntList out;
  out.push_back(boot);
  out.push_back(trips);
  if (pv.size() % 2 != 0) {
    out.push_back(-1);           /* no single pin: the batch itself */
    out.push_back(-EINVAL);
    return out;
  }
  for (size_t k = 0; k + 1 < pv.size(); k += 2) {
    pin_writes++;
    int rc = write_one(pv[k], pv[k + 1]);
    if (rc != 0) {
      out.push_back(pv[k]);
      out.push_back(rc);
    }
  }
  return out;
}

int rpc_watch_edges(int n, int edge) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  if (edge < 1 || edge > 3) return -EINVAL;
  if (!is_input(n)) return -EPERM;
  unwatch(n);
  return arm(n, edge);
}

int rpc_watch_debounced(int n, int edge) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  if (edge < 1 || edge > 3) return -EINVAL;
  if (!is_input(n)) return -EPERM;
  unwatch(n);
  /* Start from the pin's level now, so starting never counts as an edge. */
  int level = gpio_pin_get_raw(digital_specs[n].port, digital_specs[n].pin) == 1;
  watches[n].stable  = level;
  watches[n].history = level ? 0xFFFFu : 0;
  atomic_set(&watches[n].count, 0);
  watches[n].edge = edge + EDGE_DEBOUNCED;   /* last: on_sample starts here */
  update_sampling();
  return 0;
}

int rpc_watch_quadrature(int clock, int data, int mode) {
  PinLock lock;
  host_seen();
  if (!valid_pin(clock) || !valid_pin(data) || clock == data) return -EINVAL;
  if (mode != 1 && mode != 2) return -EINVAL;
  if (!is_input(clock) || !is_input(data)) return -EPERM;
  unwatch(clock);
  EdgeWatch &w = watches[clock];
  w.data = data;
  if (mode == 1) return arm(clock, EDGE_QUAD);
  w.n = clock;
  w.steps = 0;
  w.last = (uint8_t)((raw_level(clock) << 1) | raw_level(data));
  atomic_set(&w.count, 0);
  w.edge = EDGE_QUAD_SAMPLED;   /* last: on_sample starts here */
  update_sampling();
  return 0;
}

int rpc_rc_attach(int st, int th, int mode) {
  PinLock lock;
  host_seen();
  int want[3] = {st, th, mode};
  for (int c = 0; c < 3; c++) {
    if (c == 2 && want[c] == -1) continue;
    if (!valid_pin(want[c])) return -EINVAL;
    for (int d = 0; d < c; d++) {
      if (want[d] == want[c]) return -EINVAL;
    }
    if (is_i2c(want[c])) return -EBUSY;
  }
  rc_detach();
  for (int c = 0; c < 3; c++) {
    int n = want[c];
    if (n < 0) continue;
    release(n);
    if (pins[n].mode == MODE_PWM) stop_pwm(n);
    int rc = configure_gpio(n, MODE_INPUT);
    if (rc == 0) {
      pins[n] = {MODE_INPUT, 0, 0};
      rc = arm(n, EDGE_RC);
    }
    if (rc != 0) {
      rc_detach();
      return rc;
    }
    rc_pins[c] = n;
  }
  return 0;
}

int rpc_rc_detach() {
  PinLock lock;
  host_seen();
  rc_detach();
  return 0;
}

String rpc_get_rc() {
  PinLock lock;
  host_seen();
  uint32_t newest = 0;
  for (int c = 0; c < 3; c++) {
    if (rc_pins[c] >= 0 && watches[rc_pins[c]].rc_stamp > newest) newest = watches[rc_pins[c]].rc_stamp;
  }
  uint32_t age = (newest == 0) ? 999999 : (millis() - newest);
  return String(rc_width_of(rc_pins[0])) + ", " + String(rc_width_of(rc_pins[1])) + ", "
       + String(rc_width_of(rc_pins[2])) + ", " + String(age);
}

int rpc_unwatch_edges(int n) {
  PinLock lock;
  host_seen();
  if (!valid_pin(n)) return -EINVAL;
  unwatch(n);
  return 0;
}

IntList rpc_keep_alive() {
  PinLock lock;
  host_seen();
  IntList out;
  out.push_back(boot);
  out.push_back(trips);
  return out;
}

IntList rpc_pin_state(int n) {
  PinLock lock;
  host_seen();
  IntList out;
  if (!valid_pin(n)) {
    out.push_back(-EINVAL);
    return out;
  }
  out.push_back(pins[n].mode);
  out.push_back(pins[n].value);
  out.push_back((int)pins[n].hz);
  out.push_back((int)watches[n].edge);
  return out;
}

Stats rpc_get_stats() {
  PinLock lock;
  host_seen();
  Stats s;
  s["boot"]        = boot;
  s["uptime_ms"]   = (int)millis();
  s["calls"]       = calls;
  s["batches"]     = batches;
  s["pin_writes"]  = pin_writes;
  s["trips"]       = trips;
  s["reset_flags"] = reset_flags;
  s["hang_ms"]     = hang_ms;
  s["edges"]       = edges;
  s["edge_pushes"] = edge_pushes;
  s["rc_pushes"]   = rc_pushes;
  s["samples"]     = samples;
  return s;
}

/* ---------- I2C ---------- *
 * These run in the bridge's own thread (Bridge.provide), not in loop(): a bus
 * held low by a fault blocks a transfer for up to 500 ms, as long as the
 * hardware watchdog allows loop().  loop() goes on serving the pin calls
 * meanwhile.  The host sends one I2C call at a time.  They do not count for
 * the host-silence check, which is about the pins. */

static bool valid_bus(int bus) { return bus >= 0 && bus < COUNT(i2c_buses); }

static int i2c_open(int bus) {
  if (!valid_bus(bus)) return -EINVAL;
  PinLock lock;   /* not held during transfers, or a stuck bus would stop loop() */
  if (i2c_is_open[bus]) return 0;
  const I2cBus &b = i2c_buses[bus];
  const int both[2] = {b.sda, b.scl};
  for (int n : both) {
    if (n < 0 || pins[n].mode == MODE_NONE) continue;
    if (!is_input(n) || watches[n].edge != 0) return -EBUSY;
  }
  for (int n : both) {
    if (n >= 0) pins[n] = {MODE_I2C, 0, 0};
  }
  b.wire->begin();
  i2c_is_open[bus] = true;
  return 0;
}

/* Write, read, or write then read, as one transaction.  0 or negative errno. */
static int i2c_run(int bus, int addr, const uint8_t *out, int out_len, uint8_t *in, int in_len) {
  if (addr < 0 || addr > 0x7F) return -EINVAL;
  int rc = i2c_open(bus);
  if (rc != 0) return rc;
  const struct device *dev = i2c_buses[bus].dev;
  if (in_len == 0) return i2c_write(dev, out, out_len, addr);
  if (out_len == 0) return i2c_read(dev, in, in_len, addr);
  return i2c_write_read(dev, addr, out, out_len, in, in_len);
}

int rpc_i2c_open(int bus) { return i2c_open(bus); }

int rpc_i2c_close(int bus) {
  if (!valid_bus(bus)) return -EINVAL;
  PinLock lock;
  if (!i2c_is_open[bus]) return 0;
  const I2cBus &b = i2c_buses[bus];
  b.wire->end();
  i2c_is_open[bus] = false;
  const int both[2] = {b.sda, b.scl};
  for (int n : both) {
    if (n < 0) continue;
    configure_gpio(n, MODE_INPUT);
    pins[n] = {MODE_INPUT, 0, 0};
  }
  return 0;
}

Bytes rpc_i2c_transfer(int bus, int addr, Bytes out, int in_len) {
  Bytes reply(1, 0);
  if (in_len < 0 || in_len > 255) {
    reply[0] = EINVAL;
    return reply;
  }
  reply.resize(1 + in_len);
  int rc = i2c_run(bus, addr, out.data(), (int)out.size(), reply.data() + 1, in_len);
  if (rc != 0) reply.resize(1);
  reply[0] = (uint8_t)-rc;
  return reply;
}

int rpc_i2c_fill(int offset, Bytes bytes) {
  if (offset == 0) i2c_filled = 0;
  if (offset != i2c_filled) return -ENODATA;
  if (offset + (int)bytes.size() > I2C_BUFFER) return -EINVAL;
  memcpy(i2c_buffer + offset, bytes.data(), bytes.size());
  i2c_filled += (int)bytes.size();
  return 0;
}

int rpc_i2c_exchange(int bus, int addr, int out_len, int in_len) {
  i2c_received = 0;
  if (out_len < 0 || in_len < 0 || in_len > I2C_BUFFER) return -EINVAL;
  if (out_len != i2c_filled && out_len != 0) return -ENODATA;
  i2c_filled = 0;
  /* Reading over the bytes written is safe: the write finishes first. */
  int rc = i2c_run(bus, addr, i2c_buffer, out_len, i2c_buffer, in_len);
  if (rc == 0) i2c_received = in_len;
  return rc;
}

Bytes rpc_i2c_fetch(int offset, int len) {
  Bytes reply(1, 0);
  if (offset < 0 || len < 0 || len > 255 || offset + len > i2c_received) {
    reply[0] = ENODATA;
    return reply;
  }
  reply.insert(reply.end(), i2c_buffer + offset, i2c_buffer + offset + len);
  return reply;
}

Bytes rpc_i2c_scan(int bus) {
  Bytes reply(1, 0);
  for (int addr = 0x08; addr < 0x78; addr++) {
    uint32_t start = millis();
    int rc = i2c_run(bus, addr, i2c_buffer, 0, NULL, 0);
    if (rc == 0) reply.push_back((uint8_t)addr);
    /* Nobody there is quick.  Slow means a stuck bus: do not wait 112 times. */
    if (rc == -EINVAL || rc == -EBUSY || millis() - start > 100) {
      reply[0] = (uint8_t)-rc;
      break;
    }
  }
  i2c_filled = 0;
  return reply;
}

int rpc_debug_hang() {
  PinLock lock;
  host_seen();
  uint32_t start = millis();
  for (;;) {
    /* Record how long this lived; the next boot reports it as hang_ms. */
    BKPR(BKP_HANG_REG) = millis() - start;
  }
  return 0;
}

/* ---------- boot, watchdogs ---------- */

/* The backup registers survive a reset.  Writing them needs the PWR and
 * RTC/TAMP bus clocks and the backup-domain write enable. */
static void count_boot() {
  RCC->AHB3ENR |= RCC_AHB3ENR_PWREN;
  (void)RCC->AHB3ENR;
  PWR->DBPR    |= PWR_DBPR_DBP;
  RCC->APB3ENR |= RCC_APB3ENR_RTCAPBEN;
  (void)RCC->APB3ENR;

  uint32_t v = BKPR(BKP_BOOT_REG);
  boot = ((v & 0xFFFF0000u) == BOOT_MAGIC) ? (int)(v & 0xFFFFu) + 1 : 1;
  BKPR(BKP_BOOT_REG) = BOOT_MAGIC | ((uint32_t)boot & 0xFFFFu);

  hang_ms = (int)BKPR(BKP_HANG_REG);
  BKPR(BKP_HANG_REG) = 0;

  reset_flags = (int)(RCC->CSR >> 24);
  RCC->CSR |= RCC_CSR_RMVF;    /* clear the flags for next time */
}

static void start_hardware_watchdog() {
  IWDG->KR  = 0xCCCC;          /* start (also starts the LSI clock) */
  IWDG->KR  = 0x5555;          /* unlock PR and RLR */
  IWDG->PR  = 3;               /* /32 */
  IWDG->RLR = WATCHDOG_RELOAD;
  uint32_t t0 = millis();
  while (IWDG->SR != 0 && millis() - t0 < 100) {}
  IWDG->KR  = 0xAAAA;          /* reload */
}

static inline void feed_hardware_watchdog() { IWDG->KR = 0xAAAA; }

/* Host silence: stop every PWM pin's pulses.  Duty 0 keeps the timer and
 * frequency, so the host's next duty write resumes it.  If a pin does not
 * stop, the next pass of loop() tries it again. */
static void check_host_silence() {
  if (tripped || millis() - last_host_ms <= FAILSAFE_MS) return;
  bool stopped = false, failed = false;
  for (int n = 0; n < HEADER_PINS; n++) {
    if (pins[n].mode != MODE_PWM || pins[n].value == 0) continue;
    if (apply_pwm(n, pins[n].hz, 0) == 0) {
      pins[n].value = 0;
      stopped = true;
    } else {
      failed = true;
    }
  }
  tripped = !failed;
  /* Count only a trip that stopped pulses, so the host resends its values
   * only when something actually changed. */
  if (stopped) trips++;
}

/* ---------- main ---------- */

void setup() {
  k_mutex_init(&pin_mutex);
  for (int n = 0; n < HEADER_PINS; n++) {
    pins[n] = {MODE_NONE, 0, 0};
    watches[n].edge = 0;
  }
  count_boot();

  Bridge.begin();
  Bridge.provide_safe("pin_mode",       rpc_pin_mode);
  Bridge.provide_safe("digital_write",  rpc_digital_write);
  Bridge.provide_safe("digital_read",   rpc_digital_read);
  Bridge.provide_safe("pwm_set",        rpc_pwm_set);
  Bridge.provide_safe("pwm_stop",       rpc_pwm_stop);
  Bridge.provide_safe("pwm_limits",     rpc_pwm_limits);
  Bridge.provide_safe("pin_write_many", rpc_pin_write_many);
  Bridge.provide_safe("watch_edges",    rpc_watch_edges);
  Bridge.provide_safe("watch_debounced", rpc_watch_debounced);
  Bridge.provide_safe("watch_quadrature", rpc_watch_quadrature);
  Bridge.provide_safe("unwatch_edges",  rpc_unwatch_edges);
  Bridge.provide_safe("rc_attach",      rpc_rc_attach);
  Bridge.provide_safe("rc_detach",      rpc_rc_detach);
  Bridge.provide_safe("get_rc",         rpc_get_rc);
  Bridge.provide_safe("keep_alive",     rpc_keep_alive);
  Bridge.provide_safe("pin_state",      rpc_pin_state);
  Bridge.provide_safe("get_stats",      rpc_get_stats);
  Bridge.provide_safe("debug_hang",     rpc_debug_hang);
  Bridge.provide("i2c_open",     rpc_i2c_open);
  Bridge.provide("i2c_close",    rpc_i2c_close);
  Bridge.provide("i2c_transfer", rpc_i2c_transfer);
  Bridge.provide("i2c_fill",     rpc_i2c_fill);
  Bridge.provide("i2c_exchange", rpc_i2c_exchange);
  Bridge.provide("i2c_fetch",    rpc_i2c_fetch);
  Bridge.provide("i2c_scan",     rpc_i2c_scan);

  last_host_ms = millis();
  start_hardware_watchdog();
}

void loop() {
  PinLock lock;
  feed_hardware_watchdog();
  check_host_silence();
  if (millis() - last_edge_push_ms >= EDGE_PUSH_MS) {
    last_edge_push_ms = millis();
    for (int n = 0; n < HEADER_PINS; n++) {
      if (watches[n].edge != 0) push_edges(n);
    }
  }
  if (rc_pins[0] >= 0 && millis() - last_rc_push_ms >= RC_PUSH_MS) {
    last_rc_push_ms = millis();
    Bridge.notify("rc_input", rc_width_of(rc_pins[0]), rc_width_of(rc_pins[1]), rc_width_of(rc_pins[2]));
    rc_pushes++;
  }
  /* No delay: after loop() the bridge's hook serves one waiting call, or
   * sleeps 1 ms if there is none. */
}
