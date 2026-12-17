/*
 * What can each Uno Q header pin actually do?  Digital input, digital output,
 * pull-ups, edge interrupts, and PWM at servo and motor frequencies -- measured
 * on the pin, not inferred from the driver's return code.
 *
 * This began as a servo-PWM probe for six hand-picked pins (the original
 * functions are kept below, unchanged in behaviour, because the plan's §6.3
 * quotes their output).  It now walks every header pin, building its tables
 * from the board's own devicetree so nothing is hand-copied:
 *
 *   digital-pin-gpios   Arduino pin number -> GPIO port and pin
 *   pwm-pin-gpios       PWM index -> GPIO port and pin (matched against the
 *                       above to get the Arduino pin)
 *   pwms                PWM index -> timer and channel
 *
 * Why a return code is not enough: Zephyr's STM32 PWM driver rejects a
 * period only if it overflows the counter, so a 0 says the timer was
 * programmed, not that the right waveform is on the pad.  TIM2..TIM5 are
 * 32-bit on the STM32U585 (IS_TIM_32B_COUNTER_INSTANCE in ST's
 * stm32u585xx.h) and TIM1/TIM8 are 16-bit; an earlier version of this comment
 * had TIM3/TIM4 as 16-bit, which is what made D3/D9/D10 look untrustworthy.
 * pin_check() settles it by measuring the output.
 *
 * Bridge interface (all return a String, one line, for the unoq_bridge CLI):
 *   pin_info(n)    static facts for Arduino pin n: port, EXTI line and the
 *                  pins that share it, PWM timer/channel, timer clock, and
 *                  whether 20 ms / 1 s / 10 s periods are accepted
 *   pin_check(n)   live checks; needs ONE jumper wire from pin n to D4.
 *                  D4 (PA12) is the reference: GPIO-only, and no other header
 *                  pin shares its EXTI line 12
 *   find_jumper()  which pin the reference jumper is on: its number, -1 for
 *                  none, -2 for more than one
 *   find_pairs()   every jumpered pair, trusting no reference pin
 *   set_ref(n)     use pin n as the reference instead of D4
 *
 * Arduino pin numbers: D0..D13 = 0..13, A0..A5 = 14..19, D20 = 20, D21 = 21.
 */
#include <Arduino_RouterBridge.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/pwm.h>
#include <zephyr/dt-bindings/pwm/stm32_pwm.h>   /* STM32_PWM_COMPLEMENTARY */
#include <zephyr/dt-bindings/pinctrl/stm32-pinctrl.h>   /* STM32_PORT_SHIFT etc. */

#define ZU DT_PATH(zephyr_user)

/* The original six-pin probe's table.  It lives up here because the Arduino
 * build inserts function prototypes above the first function, and they
 * mention Candidate. */
#define SPEC(i) PWM_DT_SPEC_GET_BY_IDX(DT_PATH(zephyr_user), i)

struct Candidate {
  const char *name;   /* Arduino pin label */
  int         pin;    /* Arduino pin number, for analogWrite pinctrl priming */
  struct pwm_dt_spec spec;
};

static Candidate candidates[] = {
  {"D2/TIM2_CH2",   2, SPEC(0)},
  {"D3/TIM3_CH3",   3, SPEC(1)},
  {"D5/TIM1_CH4",   5, SPEC(2)},
  {"D7/TIM8_CH4N",  7, SPEC(4)},
  {"D9/TIM4_CH3",   9, SPEC(6)},
  {"D13/TIM1_CH1N",13, SPEC(10)},
};

/* ---------- tables from the devicetree ---------- */

struct GpioRef {
  uint32_t port_addr;   /* GPIO controller register base */
  uint8_t  pin;         /* pin within the port == STM32 EXTI line */
};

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

/* Every timer's "arduino" pinctrl entries, read from the devicetree.  The
 * core's analogWrite() picks an entry by position -- the Nth PWM pin on a
 * timer gets the timer's Nth entry -- but on this board's overlay the two
 * lists are in different orders for TIM1 (D12/D13) and TIM2 (D20/D21), so it
 * routes those timers to the wrong pad (arduino/ArduinoCore-zephyr#835).
 * route_pwm() matches on the pad instead. */
struct PinctrlRef {
  const struct device *dev;
  uint32_t pinmux;      /* STM32_PINMUX(): port, line, mode */
  uint8_t  idx;         /* position in the device's arduino pinctrl state */
};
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
/* The measuring end of the jumper.  D4 by default; set_ref() changes it. */
static int REF_PIN = 4;

static String pin_name(int n) {
  if (n >= 14 && n <= 19) return "A" + String(n - 14);
  return "D" + String(n);
}

/* STM32 GPIO ports are 0x400 apart; the secure alias sets bit 28. */
static String port_name(const GpioRef &r) {
  uint32_t a = r.port_addr & ~0x10000000u;
  char letter = 'A' + (char)((a - 0x42020000u) / 0x400u);
  return String("P") + String(letter) + String(r.pin);
}

static String timer_name(uint32_t addr) {
  switch (addr & ~0x10000000u) {
    case 0x40012C00u: return "TIM1";
    case 0x40000000u: return "TIM2";
    case 0x40000400u: return "TIM3";
    case 0x40000800u: return "TIM4";
    case 0x40000C00u: return "TIM5";
    case 0x40013400u: return "TIM8";
  }
  return "TIM@0x" + String(addr, HEX);
}

/* PWM index for Arduino pin n, or -1. */
static int pwm_index(int n) {
  for (int i = 0; i < COUNT(pwm_refs) && i < COUNT(pwm_specs); i++) {
    if (pwm_refs[i].port_addr == digital_refs[n].port_addr &&
        pwm_refs[i].pin == digital_refs[n].pin) return i;
  }
  return -1;
}

/* Route Arduino pin n's pad to its PWM timer, choosing the pinctrl entry by
 * pad rather than by position.  0 on success, -1 not a PWM pin, -2 no entry
 * for this pad, else the pinctrl error. */
static int route_pwm(int n) {
  int i = pwm_index(n);
  if (i < 0) return -1;
  uint32_t port = ((digital_refs[n].port_addr & ~0x10000000u) - 0x42020000u) / 0x400u;
  for (int e = 0; e < COUNT(pwm_pinctrl); e++) {
    const PinctrlRef &r = pwm_pinctrl[e];
    if (r.dev == pwm_specs[i].dev &&
        ((r.pinmux >> STM32_PORT_SHIFT) & STM32_PORT_MASK) == port &&
        ((r.pinmux >> STM32_LINE_SHIFT) & STM32_LINE_MASK) == digital_refs[n].pin) {
      return zephyr::arduino::init_dev_apply_channel_pinctrl(r.dev, r.idx);
    }
  }
  return -2;
}

/* Other header pins on the same EXTI line (same pin number, any port). */
static String exti_siblings(int n) {
  String out;
  for (int k = 0; k < HEADER_PINS; k++) {
    if (k != n && digital_refs[k].pin == digital_refs[n].pin) {
      if (out.length()) out += "+";
      out += pin_name(k);
    }
  }
  return out.length() ? out : String("none");
}

static bool valid_pin(int n) { return n >= 0 && n < HEADER_PINS && n < COUNT(digital_refs); }

/* ---------- pin_info: static facts ---------- */

String pin_info(int n) {
  if (!valid_pin(n)) return "error: pin " + String(n) + " is not a header pin (0..21)";
  String out = pin_name(n) + " " + port_name(digital_refs[n])
             + " exti=" + String(digital_refs[n].pin)
             + " shares=" + exti_siblings(n);
  int i = pwm_index(n);
  if (i < 0) return out + " pwm=none";

  const struct pwm_dt_spec *s = &pwm_specs[i];
  uint64_t cps = 0;
  int rc_cps = pwm_get_cycles_per_sec(s->dev, s->channel, &cps);
  int rc_route = route_pwm(n);
  int rc20  = pwm_set_dt(s, PWM_MSEC(20), PWM_USEC(1500));
  int rc1s  = pwm_set_dt(s, PWM_SEC(1), PWM_USEC(1500));
  int rc10s = pwm_set_dt(s, PWM_SEC(10), PWM_USEC(1500));
  pwm_set_dt(s, PWM_MSEC(20), 0);
  pinMode(n, INPUT);

  out += " pwm=" + String(i) + " " + timer_name(pwm_timers[i]) + "_CH" + String(s->channel);
  if (s->flags & STM32_PWM_COMPLEMENTARY) out += "N";
  if (rc_cps == 0 && cps) {
    out += " clock=" + String((uint32_t)cps) + "Hz step=" + String((uint32_t)(1000000000ULL / cps)) + "ns";
  } else {
    out += " clock=rc" + String(rc_cps);
  }
  out += " route=" + String(rc_route) + " set20ms=" + String(rc20) + " set1s=" + String(rc1s) + " set10s=" + String(rc10s);
  return out;
}

/* ---------- pin_check: measured, with a jumper from n to D4 ---------- */

static volatile uint32_t edge_count = 0;
static void count_edge() { edge_count++; }
static void ignore_edge() {}

/* PWM measurement on D4: period from rising edge to rising edge, high time
 * from rising edge to falling edge.  micros() resolution is 1us. */
static volatile uint32_t m_last_rise, m_rises, m_sum_period, m_periods, m_sum_high, m_highs;
static void measure_edge() {
  uint32_t t = micros();
  if (digitalRead(REF_PIN) == HIGH) {
    if (m_rises) { m_sum_period += t - m_last_rise; m_periods++; }
    m_last_rise = t;
    m_rises++;
  } else if (m_rises) {
    m_sum_high += t - m_last_rise;
    m_highs++;
  }
}

static void toggle_ref(int cycles) {
  for (int c = 0; c < cycles; c++) {
    digitalWrite(REF_PIN, HIGH); delayMicroseconds(200);
    digitalWrite(REF_PIN, LOW);  delayMicroseconds(200);
  }
}

static String level_check(int from, int to) {
  pinMode(to, INPUT);
  pinMode(from, OUTPUT);
  digitalWrite(from, HIGH); delayMicroseconds(100);
  int hi = digitalRead(to);
  digitalWrite(from, LOW);  delayMicroseconds(100);
  int lo = digitalRead(to);
  pinMode(from, INPUT);
  if (hi == HIGH && lo == LOW) return "ok";
  return "H->" + String(hi) + ",L->" + String(lo);
}

static String pull_check(int n) {
  pinMode(REF_PIN, INPUT);   /* let the pull win */
  pinMode(n, INPUT_PULLUP);   delayMicroseconds(200);
  int up = digitalRead(n);
  pinMode(n, INPUT_PULLDOWN); delayMicroseconds(200);
  int down = digitalRead(n);
  pinMode(n, INPUT);
  if (up == HIGH && down == LOW) return "ok";
  return "up->" + String(up) + ",down->" + String(down);
}

/* 10 cycles on D4 = 20 edges expected on n. */
static String edge_check(int n) {
  pinMode(n, INPUT);
  pinMode(REF_PIN, OUTPUT);
  digitalWrite(REF_PIN, LOW);
  edge_count = 0;
  attachInterrupt(n, count_edge, CHANGE);
  toggle_ref(10);
  uint32_t alone = edge_count;

  /* Now arm every other pin on the same EXTI line, straight through Zephyr so
   * the return code is visible (attachInterrupt hides it), and see whether n
   * keeps counting. */
  String sib;
  for (int k = 0; k < HEADER_PINS; k++) {
    if (k == n || k == REF_PIN || digital_refs[k].pin != digital_refs[n].pin) continue;
    gpio_pin_configure_dt(&digital_specs[k], GPIO_INPUT);
    int rc = gpio_pin_interrupt_configure_dt(&digital_specs[k], GPIO_INT_EDGE_BOTH);
    sib += " " + pin_name(k) + "_arm=" + String(rc);
  }
  String with_sib;
  if (sib.length()) {
    edge_count = 0;
    toggle_ref(10);
    with_sib = sib + " then=" + String(edge_count) + "/20";
    for (int k = 0; k < HEADER_PINS; k++) {
      if (k == n || k == REF_PIN || digital_refs[k].pin != digital_refs[n].pin) continue;
      gpio_pin_interrupt_configure_dt(&digital_specs[k], GPIO_INT_DISABLE);
    }
  }
  detachInterrupt(n);
  /* detachInterrupt() only mutes the core's callback; it never releases the
   * EXTI line, so a later attachInterrupt() on a pin sharing the line fails
   * (silently -- the core drops the -EBUSY).  Release it here. */
  gpio_pin_interrupt_configure_dt(&digital_specs[n], GPIO_INT_DISABLE);
  pinMode(REF_PIN, INPUT);
  return String(alone) + "/20" + with_sib;
}

/* Drive n as PWM and measure it on D4. */
static String pwm_point(int n, const struct pwm_dt_spec *s, uint32_t hz,
                        uint32_t pulse_ns, uint32_t window_ms,
                        bool core_routing = false) {
  uint32_t period_ns = 1000000000u / hz;
  if (core_routing) analogWrite(n, 0);   /* the core's position-based routing */
  else route_pwm(n);
  int rc = pwm_set_dt(s, period_ns, pulse_ns);
  String head = String(hz) + "Hz/" + String(pulse_ns / 1000) + "us rc=" + String(rc);
  if (rc != 0) { pwm_set_dt(s, PWM_MSEC(20), 0); return head; }

  pinMode(REF_PIN, INPUT);
  delay(30);   /* let a frame or two pass */
  noInterrupts();
  m_last_rise = m_rises = m_sum_period = m_periods = m_sum_high = m_highs = 0;
  interrupts();
  attachInterrupt(REF_PIN, measure_edge, CHANGE);
  delay(window_ms);
  detachInterrupt(REF_PIN);
  pwm_set_dt(s, period_ns, 0);
  pinMode(n, INPUT);

  noInterrupts();
  uint32_t periods = m_periods, sp = m_sum_period, highs = m_highs, sh = m_sum_high;
  interrupts();
  if (periods == 0 || highs == 0) return head + " measured=nothing";
  float got_hz = 1000000.0f * periods / sp;
  float got_high_us = (float)sh / highs;
  return head + " got=" + String(got_hz, 1) + "Hz/" + String(got_high_us, 1) + "us"
       + " n=" + String(periods);
}

/* 60Hz servo pulse on n using the core's own analogWrite() routing, for
 * comparing against pin_check (which routes by pad).  Jumper n to D4. */
String pwm_core_check(int n) {
  int i = pwm_index(n);
  if (!valid_pin(n) || i < 0) return "error: not a PWM pin";
  return pin_name(n) + " core-routed " + pwm_point(n, &pwm_specs[i], 60, 1500000, 400, true);
}

/* Which header pin is the D4 jumper on?  A pin is jumpered if it follows D4
 * both ways against its own pull, so a floating pin cannot fool it.
 * Returns the Arduino pin number, -1 for none, -2 for more than one. */
int find_jumper() {
  int found = -1;
  pinMode(REF_PIN, OUTPUT);
  for (int k = 0; k < HEADER_PINS; k++) {
    if (k == REF_PIN) continue;
    pinMode(k, INPUT_PULLDOWN);
    digitalWrite(REF_PIN, HIGH); delayMicroseconds(50);
    bool follows_high = digitalRead(k) == HIGH;
    pinMode(k, INPUT_PULLUP);
    digitalWrite(REF_PIN, LOW);  delayMicroseconds(50);
    bool follows_low = digitalRead(k) == LOW;
    pinMode(k, INPUT);
    if (follows_high && follows_low) found = (found == -1) ? k : -2;
  }
  pinMode(REF_PIN, INPUT);
  return found;
}

/* No jumper needed: drive n and read the pad back through its own input
 * register.  "ok" means the pin really drives both levels. */
String self_drive(int n) {
  if (!valid_pin(n)) return "error";
  pinMode(n, OUTPUT);
  digitalWrite(n, HIGH); delayMicroseconds(50);
  int hi = digitalRead(n);
  digitalWrite(n, LOW);  delayMicroseconds(50);
  int lo = digitalRead(n);
  pinMode(n, INPUT);
  return pin_name(n) + ((hi == HIGH && lo == LOW) ? " ok" : " H->" + String(hi) + ",L->" + String(lo));
}

int set_ref(int n) {
  if (!valid_pin(n)) return -1;
  REF_PIN = n;
  return REF_PIN;
}

/* Find a jumper between ANY two header pins, without trusting a reference:
 * drive each pin in turn and see which other pin follows it both ways.
 * Returns "a,b" pairs, or "none". */
String find_pairs() {
  String out;
  for (int a = 0; a < HEADER_PINS; a++) {
    pinMode(a, OUTPUT);
    for (int b = a + 1; b < HEADER_PINS; b++) {
      pinMode(b, INPUT_PULLDOWN);
      digitalWrite(a, HIGH); delayMicroseconds(50);
      bool hi = digitalRead(b) == HIGH;
      pinMode(b, INPUT_PULLUP);
      digitalWrite(a, LOW);  delayMicroseconds(50);
      bool lo = digitalRead(b) == LOW;
      pinMode(b, INPUT);
      if (hi && lo) out += (out.length() ? " " : "") + pin_name(a) + "," + pin_name(b);
    }
    pinMode(a, INPUT);
  }
  return out.length() ? out : String("none");
}

String pin_check(int n) {
  if (!valid_pin(n)) return "error: pin " + String(n) + " is not a header pin (0..21)";
  if (n == REF_PIN) return "error: D4 is the reference pin; jumper another pin to it";

  String out = pin_name(n)
             + " in=" + level_check(REF_PIN, n)
             + " out=" + level_check(n, REF_PIN)
             + " pull=" + pull_check(n)
             + " edges=" + edge_check(n);

  int i = pwm_index(n);
  if (i < 0) return out + " pwm=none";
  const struct pwm_dt_spec *s = &pwm_specs[i];
  out += " | " + pwm_point(n, s, 50,    1500000, 400);   /* servo, 50Hz */
  out += " | " + pwm_point(n, s, 60,    1500000, 400);   /* servo, donkeycar's 60Hz */
  out += " | " + pwm_point(n, s, 1000,  250000,  200);   /* motor, 25% */
  out += " | " + pwm_point(n, s, 10000, 25000,   100);   /* motor, 25% */
  return out;
}

/* ---------- original six-pin probe, kept as §6.3 quotes it ---------- */

/* Try to program `period_us` frame with `pulse_us` pulse. Returns Zephyr rc. */
static int try_servo(Candidate &c, uint32_t period_us, uint32_t pulse_us) {
  analogWrite(c.pin, 0);
  if (!pwm_is_ready_dt(&c.spec)) return -1000;
  return pwm_set_dt(&c.spec, PWM_USEC(period_us), PWM_USEC(pulse_us));
}

String pwm_probe() {
  String out;
  for (auto &c : candidates) {
    int rc50 = try_servo(c, 20000, 1500);   /* 50Hz, 1.5ms - standard servo */
    int rc60 = try_servo(c, 16667, 1500);   /* 60Hz, as the RC hat used */
    out += String(c.name) + " 50Hz=" + String(rc50) + " 60Hz=" + String(rc60) + "\n";
    pwm_set_dt(&c.spec, PWM_USEC(20000), 0);
  }
  return out;
}

String pwm_resolution() {
  String out;
  for (auto &c : candidates) {
    uint64_t cps = 0;
    int rc = pwm_get_cycles_per_sec(c.spec.dev, c.spec.channel, &cps);
    out += String(c.name) + " rc=" + String(rc) + " cycles/sec=" + String((uint32_t)cps);
    if (rc == 0 && cps) {
      uint32_t ns_per_cycle = (uint32_t)(1000000000ULL / cps);
      uint32_t counts_20ms  = (uint32_t)(cps / 50);
      out += " step=" + String(ns_per_cycle) + "ns counts_per_20ms=" + String(counts_20ms);
    }
    out += "\n";
  }
  return out;
}

int set_servo_us(int index, int us) {
  if (index < 0 || index >= (int)(sizeof(candidates)/sizeof(candidates[0]))) return -2000;
  return try_servo(candidates[index], 20000, us);
}

String pwm_validates() {
  String out;
  for (auto &c : candidates) {
    analogWrite(c.pin, 0);
    int rc_1s  = pwm_set_dt(&c.spec, PWM_USEC(1000000), PWM_USEC(1500));
    int rc_10s = pwm_set_dt(&c.spec, PWM_MSEC(10000),   PWM_USEC(1500));
    out += String(c.name) + " period_1s=" + String(rc_1s)
        +  " period_10s=" + String(rc_10s) + "\n";
    pwm_set_dt(&c.spec, PWM_USEC(20000), 0);
  }
  return out;
}

void setup() {
  Bridge.begin();
  Bridge.provide("pin_info", pin_info);
  Bridge.provide("pin_check", pin_check);
  Bridge.provide("find_jumper", find_jumper);
  Bridge.provide("find_pairs", find_pairs);
  Bridge.provide("set_ref", set_ref);
  Bridge.provide("self_drive", self_drive);
  Bridge.provide("pwm_core_check", pwm_core_check);
  Bridge.provide("pwm_probe", pwm_probe);
  Bridge.provide("pwm_resolution", pwm_resolution);
  Bridge.provide("pwm_validates", pwm_validates);
  Bridge.provide("set_servo_us", set_servo_us);
}

void loop() {}
