"""
CAR CONFIG

This file is read by your car application's manage.py script to change the car
performance.

EXAMPLE
-----------
import dk
cfg = dk.load_config(config_path='~/mycar/config.py')
print(cfg.CAMERA_RESOLUTION)
"""

import os

# ==============================================================================
# 1. HARDWARE CONFIGURATION & I/O
#    (Camera, Drive Train, Sensors, Pins, Display)
# ==============================================================================

# PATHS
CAR_PATH = PACKAGE_PATH = os.path.dirname(os.path.realpath(__file__))
DATA_PATH = os.path.join(CAR_PATH, 'data')
MODELS_PATH = os.path.join(CAR_PATH, 'models')

# VEHICLE LOOP
# Defined first because other settings default to it (e.g. CAMERA_FRAMERATE).
# The main loop frequency (Hz). Hardware is updated this many times per second.
DRIVE_LOOP_HZ = 20

# Max loops to run before quitting (useful for testing, None = infinite).
MAX_LOOPS = None

# ------------------------------------------------------------------------------
# CAMERA SETUP
# ------------------------------------------------------------------------------

# Select the camera type.
# 'PICAM': Raspberry Pi Camera (CSI)
# 'WEBCAM': USB Camera
# 'CVCAM': OpenCV Camera (often same as WEBCAM)
# 'CSIC': High-speed CSI camera (e.g. Arducam)
# 'D435': Intel Realsense D435
# 'OAKD': Luxonis OAK-D
# 'MIGHTY': Mighty camera over USB Ethernet; IMAGE_W x IMAGE_H must be 16:10, e.g. 160x100
# 'MOCK': Simulation/Testing or when using GPS path following
CAMERA_TYPE = "PICAM"

# The resolution of the input image. Higher resolution needs more processing power.
IMAGE_W = 160
IMAGE_H = 120

# The depth of the image. 3 for RGB, 1 for Greyscale.
IMAGE_DEPTH = 3

# The framerate of the camera. Defaults to the vehicle loop rate.
CAMERA_FRAMERATE = DRIVE_LOOP_HZ

# Flip the image vertically (useful if camera is mounted upside down).
CAMERA_VFLIP = False

# Flip the image horizontally.
CAMERA_HFLIP = False

# Used for 'WEBCAM' and 'CVCAM' when there is more than one camera connected.
CAMERA_INDEX = 0

# CSIC Camera: 0=None, 4=Flip Horizontal, 6=Flip Vertical.
CSIC_CAM_GSTREAMER_FLIP_PARM = 0

# Convert Blue-Green-Red (OpenCV default) to Red-Green-Blue.
BGR2RGB = False

# Intel Realsense D435 specific settings
REALSENSE_D435_RGB = True       # True to capture RGB image
REALSENSE_D435_DEPTH = True     # True to capture depth as image array
REALSENSE_D435_IMU = False      # True to capture IMU data (D435i only)
REALSENSE_D435_ID = None        # Serial number of camera or None for auto-detect

# OAK-D Camera specific settings
OAKD_RGB = True       # True to capture RGB image
OAKD_DEPTH = True     # True to capture depth as image array
OAKD_ID = None        # Serial number of camera or None for auto-detect
OAKD_RGB_OUTPUT_MODE = "isp"   # "isp" preserves full FOV; "video" uses crop-based framing
OAKD_RGB_ISP_SCALE_NUM = 1      # Used when OAKD_RGB_OUTPUT_MODE == "isp"
OAKD_RGB_ISP_SCALE_DEN = 6      # Used when OAKD_RGB_OUTPUT_MODE == "isp"
OAKD_RGB_SENSOR_CROP_X = None   # Used when OAKD_RGB_OUTPUT_MODE == "video"
OAKD_RGB_SENSOR_CROP_Y = None   # Used when OAKD_RGB_OUTPUT_MODE == "video"

# Mighty camera specific settings (CAMERA_TYPE = "MIGHTY"); see docs/mighty.md.
# Frames are 640x400 mono and are scaled down, never stretched: IMAGE_W x IMAGE_H
# must be 16:10 and no larger (e.g. 160x100, 320x200), or startup fails with
# the closest sizes to use. The camera is monochrome: set IMAGE_DEPTH = 1.
# The camera sets its own frame rate (about 18 fps, about 15 while VIO runs).
# CAMERA_FRAMERATE is the minimum the car needs, not a cap: startup measures the
# camera and fails if it cannot reach it, naming the rate to use; images are
# then published as fast as the camera sends them.
MIGHTY_URL = 'http://192.168.7.1'   # the camera's USB Ethernet address
MIGHTY_CAMERA_WARMUP_SECS = 5.0     # fail at startup if no image arrives by then
MIGHTY_CAMERA_FPS_CHECK_SECS = 2.0  # how long startup measures the frame rate
MIGHTY_READ_CHUNK_BYTES = 1024      # SDK stream read size; 65536 (the SDK default) bunches frames 3 at a time


# ------------------------------------------------------------------------------
# I2C & DISPLAY
# ------------------------------------------------------------------------------

# I2C address of the PCA9685 servo driver (standard is 0x40).
PCA9685_I2C_ADDR = 0x40

# I2C bus number. None will auto-detect (usually 1 on Pi).
PCA9685_I2C_BUSNUM = None

# Enable the SSD1306 OLED display (small screen on the car).
USE_SSD1306_128_32 = False

# OLED Rotation: 0 = normal, 1 = 90 deg, 2 = 180 deg, 3 = 270 deg.
SSD1306_128_32_I2C_ROTATION = 0

# OLED Resolution: 1 = 128x32, 2 = 128x64.
SSD1306_RESOLUTION = 1

# On an Arduino UNO Q, the I2C bus that the OLED display and a bno08x IMU are
# on: 0 for the pins D20 (SDA) and D21 (SCL), 2 for A4 (SDA) and A5 (SCL).
# None on every other board. See "I2C devices" in ARDUINO_UNO_Q_SETUP.md.
UNOQ_I2C_BUS = None


# ------------------------------------------------------------------------------
# INPUT DEVICES (JOYSTICK / CONTROLLER)
# ------------------------------------------------------------------------------

# If True, the joystick is enabled by default without needing '--js' flag.
USE_JOYSTICK_AS_DEFAULT = True

# JOYSTICK_MAX_THROTTLE, JOYSTICK_STEERING_SCALE and JOYSTICK_THROTTLE_DIR are
# for game controllers.  An RC receiver (MM1, pigpio_rc) already reads
# positive for forward and is limited by its transmitter, so it is neither
# scaled nor flipped; reverse a channel on the transmitter instead.

# The maximum throttle output (0.0 to 1.0) allowed by the joystick.
# Useful for limiting speed for beginners.
JOYSTICK_MAX_THROTTLE = 0.5

# Scalar for steering. 1.0 is normal. <1.0 is less sensitive.
JOYSTICK_STEERING_SCALE = 1.0

# The "deadzone" where small joystick movements are ignored (0.0 to 1.0).
JOYSTICK_DEADZONE = 0.01

# Set to -1.0 to flip forward/backward direction on the joystick.
JOYSTICK_THROTTLE_DIR = -1.0

# The linux device file for the joystick.
JOYSTICK_DEVICE_FILE = "/dev/input/js0"

# The type of controller being used.
# Options: 'ps3', 'ps3sixad', 'ps3old', 'ps3pc', 'ps4', 'xbox', 'xbox-usb',
#          'nimbus', 'wiiu', 'F710', 'rc3', 'MM1' (use for RC Hat),
#          'pigpio_rc', 'UNOQ' (an RC receiver on an Arduino UNO Q), 'custom'
# 'xbox' is an Xbox pad paired over Bluetooth, which squeezes both triggers
# to stop the car; 'xbox-usb' is one on a USB cable, which reports different
# codes for the right stick and the triggers.
# Note the ps3 variants differ by driver, not by pad: 'ps3' for the current
# in-kernel driver, 'ps3sixad' when using sixad (Jetson Nano), 'ps3old' for
# Raspbian Jessie-era drivers, 'ps3pc' on a PC. Reporting differs between
# them, so a pad set to the wrong one will name its controls incorrectly.
CONTROLLER_TYPE = 'xbox'

# Movement smaller than this on an axis is not reported at all, which keeps
# a resting stick's jitter out of the event stream. Distinct from
# JOYSTICK_DEADZONE, which is a deadband around centre applied to steering
# and throttle; this is a deadband on *change*.
JOYSTICK_AXIS_EPSILON = 0.0

# Rename individual controls on your controller, by the driver's code for
# each. Run the car once and read the control map it prints to see the
# codes. Anything left out keeps its built-in or default name, so only the
# controls you want to rename need listing. Required for CONTROLLER_TYPE =
# 'custom', where nothing is named to begin with.
#   JOYSTICK_BUTTON_NAMES = {0x133: 'red_button'}
#   JOYSTICK_AXIS_NAMES = {0x03: 'throttle_lever'}
JOYSTICK_BUTTON_NAMES = None
JOYSTICK_AXIS_NAMES = None

# Which control drives which behavior. Leave as None to use the default
# layout for your CONTROLLER_TYPE, which follows what that controller has
# always done in Donkeycar. Setting it replaces the default outright, so
# list every binding you want rather than only the ones you are changing.
#
# The key is the behavior and the value is the control, because that is the
# question you are answering -- "what toggles recording?" -- and because a
# behavior can take a list, so a gamepad button and a web button can both
# drive it:
#
#   from donkeycar.parts.controls.mapping import (
#       TOGGLE_RECORDING, TOGGLE_PILOT_MODE, STEERING, THROTTLE)
#   CONTROLLER_BEHAVIOR_MAP = {
#       TOGGLE_RECORDING: ['/event/button/b_button/press',
#                          '/event/button/web_w1/press'],
#       TOGGLE_PILOT_MODE: '/event/button/a_button/press',
#       STEERING: '/event/axis/left_stick_horz',
#       THROTTLE: '/event/axis/right_stick_vert',
#   }
CONTROLLER_BEHAVIOR_MAP = None

# How many records the erase-records behavior throws away each time. This
# cannot be undone, so it is worth binding that behavior to a click or a
# double-click rather than a press; see CONTROLLER_BEHAVIOR_MAP.
ERASE_LAST_N_RECORDS = 100

# How much one press changes the maximum throttle.
THROTTLE_STEP = 0.01

# How hard the chaos monkey pulls the steering aside while its button is
# held, to knock the car off its line and see whether the pilot recovers.
CHAOS_MONKEY_STEERING = 0.2

# How long, in seconds, the car may still be coasting after the throttle is
# released. The emergency stop brakes as hard as the car was recently driven,
# fading to no brake at all over this time, so stopping a car that is
# standing still does not pulse the motor in reverse.
ESTOP_COAST_TIME = 1.0

# Enable listening for remote joystick control over the network.
USE_NETWORKED_JS = False
NETWORK_JS_SERVER_IP = None


# ------------------------------------------------------------------------------
# DRIVE TRAIN CONFIGURATION
# ------------------------------------------------------------------------------

# DRIVE_TRAIN_TYPE
# These options specify which chasis and motor setup you are using.
# See Actuators documentation https://docs.donkeycar.com/parts/actuators/
# for a detailed explanation of each drive train type and it's configuration.
# Choose one of the following and then update the related configuration section:
#
# "PWM_STEERING_THROTTLE" uses two PWM output pins to control a steering servo and an ESC, as in a standard RC car.
# "MM1" Robo HAT MM1 board
# "SERVO_HBRIDGE_2PIN" Servo for steering and HBridge motor driver in 2pin mode for motor
# "SERVO_HBRIDGE_3PIN" Servo for steering and HBridge motor driver in 3pin mode for motor
# "DC_STEER_THROTTLE" uses HBridge pwm to control one steering dc motor, and one drive wheel motor
# "DC_TWO_WHEEL" uses HBridge in 2-pin mode to control two drive motors, one on the left, and one on the right.
# "DC_TWO_WHEEL_L298N" using HBridge in 3-pin mode to control two drive motors, one of the left and one on the right.
# "MOCK" no drive train.  This can be used to test other features in a test rig.
# "VESC" VESC Motor controller to set servo angle and duty cycle

# Select the drive train type. This determines how the software talks to the motors.
# "PWM_STEERING_THROTTLE": Standard RC car (Servo + ESC)
# "MM1": RoboHat MM1 or RC Hat
# "SERVO_HBRIDGE_2PIN": Servo for steering, HBridge (2 pin) for motor
# "SERVO_HBRIDGE_3PIN": Servo for steering, HBridge (3 pin) for motor
# "DC_STEER_THROTTLE": DC Motor for steering, DC Motor for drive (L298N)
# "DC_TWO_WHEEL": Differential drive (tank style), 2 Pin HBridge
# "DC_TWO_WHEEL_L298N": Differential drive (tank style), 3 Pin HBridge
# "VESC": VESC Motor Controller
DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE"

# Configuration for PWM_STEERING_THROTTLE (Standard RC Car)
# Drive train for RC car with a steering servo and ESC.
# Uses a PwmPin for steering (servo) and a second PwmPin for throttle (ESC)
# Base PWM Frequence is presumed to be 60hz; use PWM_xxxx_SCALE to adjust pulse with for non-standard PWM frequencies
# Requires calibration using 'donkey calibrate --pwm-pin <pin id>', with a pin id
# from the settings below.
# On an Arduino UNO Q use its header pins, e.g. "UNOQ.D2" for steering and
# "UNOQ.D5" for throttle, with the unoq_pins sketch on its MCU; any of its 13
# PWM pins will do (see the UNOQ pin specifier notes below).
PWM_STEERING_THROTTLE = {
	"PWM_STEERING_PIN": "PCA9685.1:40.1",   # Pin for steering servo
	"PWM_STEERING_SCALE": 1.0,              # PWM frequency compensation
	"PWM_STEERING_INVERTED": False,         # Invert steering direction
	"PWM_THROTTLE_PIN": "PCA9685.1:40.0",   # Pin for ESC (Throttle)
	"PWM_THROTTLE_SCALE": 1.0,              # PWM frequency compensation
	"PWM_THROTTLE_INVERTED": False,         # Invert throttle direction
	"STEERING_LEFT_PWM": 460,               # Calibrated value: Full Left
	"STEERING_RIGHT_PWM": 290,              # Calibrated value: Full Right
	"THROTTLE_FORWARD_PWM": 500,            # Calibrated value: Max Forward
	"THROTTLE_STOPPED_PWM": 370,            # Calibrated value: Stopped
	"THROTTLE_REVERSE_PWM": 220,            # Calibrated value: Max Reverse
}

#
# SERVO_HBRIDGE_2PIN
# - configures a steering servo and an HBridge in 2pin mode (2 pwm pins)
# - Servo takes a standard servo PWM pulse between 1 millisecond (fully reverse)
#   and 2 milliseconds (full forward) with 1.5ms being neutral.
# - the motor is controlled by two pwm pins, 
#   one for forward and one for backward (reverse). 
# - the pwm pin produces a duty cycle from 0 (completely LOW)
#   to 1 (100% completely high), which is proportional to the
#   amount of power delivered to the motor.
# - in forward mode, the reverse pwm is 0 duty_cycle,
#   in backward mode, the forward pwm is 0 duty cycle.
# - both pwms are 0 duty cycle (LOW) to 'detach' motor and 
#   and glide to a stop.
# - both pwms are full duty cycle (100% HIGH) to brake
#
# Pin specifier string format:
# - use RPI_GPIO for RPi/Nano header pin output
#   - use BOARD for board pin numbering
#   - use BCM for Broadcom GPIO numbering
#   - for example "RPI_GPIO.BOARD.18"
# - use PIPGIO for RPi header pin output using pigpio server
#   - must use BCM (broadcom) pin numbering scheme
#   - for example, "PIGPIO.BCM.13"
# - use PCA9685 for PCA9685 pin output
#   - include colon separated I2C channel and address 
#   - for example "PCA9685.1:40.13"
# - use UNOQ for an Arduino UNO Q's header pins, by their silkscreen names
#   - for example "UNOQ.D2" or "UNOQ.A0"
#   - flash arduino/unoq_pins/ to the board's MCU first
# - RPI_GPIO, PIGPIO and PCA9685 can be mixed arbitrarily,
#   although it is discouraged to mix RPI_GPIO and PIGPIO.
#
# Configuration for SERVO_HBRIDGE_2PIN
SERVO_HBRIDGE_2PIN = {
	"FWD_DUTY_PIN": "RPI_GPIO.BOARD.18",  # Pin for Forward
	"BWD_DUTY_PIN": "RPI_GPIO.BOARD.16",  # Pin for Reverse
	"PWM_STEERING_PIN": "RPI_GPIO.BOARD.33", # Pin for Servo
	"PWM_STEERING_SCALE": 1.0,
	"PWM_STEERING_INVERTED": False,
	"STEERING_LEFT_PWM": 460,
	"STEERING_RIGHT_PWM": 290,
}

#
# SERVO_HBRIDGE_3PIN
# - configures a steering servo and an HBridge in 3pin mode (2 ttl pins, 1 pwm pin)
# - Servo takes a standard servo PWM pulse between 1 millisecond (fully reverse)
#   and 2 milliseconds (full forward) with 1.5ms being neutral.
# - the motor is controlled by three pins, 
#   one ttl output for forward, one ttl output 
#   for backward (reverse) enable and one pwm pin
#   for motor power.
# - the pwm pin produces a duty cycle from 0 (completely LOW)
#   to 1 (100% completely high), which is proportional to the
#   amount of power delivered to the motor.
# - in forward mode, the forward pin  is HIGH and the
#   backward pin is LOW,
# - in backward mode, the forward pin is LOW and the 
#   backward pin is HIGH.
# - both forward and backward pins are LOW to 'detach' motor 
#   and glide to a stop.
# - both forward and backward pins are HIGH to brake
#
# Pin specifier string format:
# - use RPI_GPIO for RPi/Nano header pin output
#   - use BOARD for board pin numbering
#   - use BCM for Broadcom GPIO numbering
#   - for example "RPI_GPIO.BOARD.18"
# - use PIPGIO for RPi header pin output using pigpio server
#   - must use BCM (broadcom) pin numbering scheme
#   - for example, "PIGPIO.BCM.13"
# - use PCA9685 for PCA9685 pin output
#   - include colon separated I2C channel and address 
#   - for example "PCA9685.1:40.13"
# - RPI_GPIO, PIGPIO and PCA9685 can be mixed arbitrarily,
#   although it is discouraged to mix RPI_GPIO and PIGPIO.
#
# Configuration for SERVO_HBRIDGE_3PIN
SERVO_HBRIDGE_3PIN = {
	"FWD_PIN": "RPI_GPIO.BOARD.18",   # Enable Forward
	"BWD_PIN": "RPI_GPIO.BOARD.16",   # Enable Reverse
	"DUTY_PIN": "RPI_GPIO.BOARD.35",  # Speed Control (PWM)
	"PWM_STEERING_PIN": "RPI_GPIO.BOARD.33",
	"PWM_STEERING_SCALE": 1.0,
	"PWM_STEERING_INVERTED": False,
	"STEERING_LEFT_PWM": 460,
	"STEERING_RIGHT_PWM": 290,
}

#
# DC_STEER_THROTTLE with one motor as steering, one as drive
# - uses L298N type motor controller in two pin wiring
#   scheme utilizing two pwm pins per motor; one for 
#   forward(or right) and one for reverse (or left)
# 
# GPIO pin configuration for the DRIVE_TRAIN_TYPE=DC_STEER_THROTTLE
# - use RPI_GPIO for RPi/Nano header pin output
#   - use BOARD for board pin numbering
#   - use BCM for Broadcom GPIO numbering
#   - for example "RPI_GPIO.BOARD.18"
# - use PIPGIO for RPi header pin output using pigpio server
#   - must use BCM (broadcom) pin numbering scheme
#   - for example, "PIGPIO.BCM.13"
# - use PCA9685 for PCA9685 pin output
#   - include colon separated I2C channel and address 
#   - for example "PCA9685.1:40.13"
# - RPI_GPIO, PIGPIO and PCA9685 can be mixed arbitrarily,
#   although it is discouraged to mix RPI_GPIO and PIGPIO.
#
# Configuration for DC_STEER_THROTTLE (Motor for steering, Motor for drive)
DC_STEER_THROTTLE = {
	"LEFT_DUTY_PIN": "RPI_GPIO.BOARD.18",   # Steer Left
	"RIGHT_DUTY_PIN": "RPI_GPIO.BOARD.16",  # Steer Right
	"FWD_DUTY_PIN": "RPI_GPIO.BOARD.15",    # Drive Forward
	"BWD_DUTY_PIN": "RPI_GPIO.BOARD.13",    # Drive Reverse
}

# DC_TWO_WHEEL pin configuration
# - configures L298N_HBridge_2pin driver
# - two wheels as differential drive, left and right.
# - each wheel is controlled by two pwm pins, 
#   one for forward and one for backward (reverse). 
# - each pwm pin produces a duty cycle from 0 (completely LOW)
#   to 1 (100% completely high), which is proportional to the
#   amount of power delivered to the motor.
# - in forward mode, the reverse pwm is 0 duty_cycle,
#   in backward mode, the forward pwm is 0 duty cycle.
# - both pwms are 0 duty cycle (LOW) to 'detach' motor and 
#   and glide to a stop.
# - both pwms are full duty cycle (100% HIGH) to brake
#
# Pin specifier string format:
# - use RPI_GPIO for RPi/Nano header pin output
#   - use BOARD for board pin numbering
#   - use BCM for Broadcom GPIO numbering
#   - for example "RPI_GPIO.BOARD.18"
# - use PIPGIO for RPi header pin output using pigpio server
#   - must use BCM (broadcom) pin numbering scheme
#   - for example, "PIGPIO.BCM.13"
# - use PCA9685 for PCA9685 pin output
#   - include colon separated I2C channel and address 
#   - for example "PCA9685.1:40.13"
# - RPI_GPIO, PIGPIO and PCA9685 can be mixed arbitrarily,
#   although it is discouraged to mix RPI_GPIO and PIGPIO.
#
# Configuration for DC_TWO_WHEEL (Differential/Tank Drive)
DC_TWO_WHEEL = {
	"LEFT_FWD_DUTY_PIN": "RPI_GPIO.BOARD.18",
	"LEFT_BWD_DUTY_PIN": "RPI_GPIO.BOARD.16",
	"RIGHT_FWD_DUTY_PIN": "RPI_GPIO.BOARD.15",
	"RIGHT_BWD_DUTY_PIN": "RPI_GPIO.BOARD.13",
}

# DC_TWO_WHEEL_L298N pin configuration
# - configures L298N_HBridge_3pin driver
# - two wheels as differential drive, left and right.
# - each wheel is controlled by three pins, 
#   one ttl output for forward, one ttl output 
#   for backward (reverse) enable and one pwm pin
#   for motor power.
# - the pwm pin produces a duty cycle from 0 (completely LOW)
#   to 1 (100% completely high), which is proportional to the
#   amount of power delivered to the motor.
# - in forward mode, the forward pin  is HIGH and the
#   backward pin is LOW,
# - in backward mode, the forward pin is LOW and the 
#   backward pin is HIGH.
# - both forward and backward pins are LOW to 'detach' motor 
#   and glide to a stop.
# - both forward and backward pins are HIGH to brake
#
# GPIO pin configuration for the DRIVE_TRAIN_TYPE=DC_TWO_WHEEL_L298N
# - use RPI_GPIO for RPi/Nano header pin output
#   - use BOARD for board pin numbering
#   - use BCM for Broadcom GPIO numbering
#   - for example "RPI_GPIO.BOARD.18"
# - use PIPGIO for RPi header pin output using pigpio server
#   - must use BCM (broadcom) pin numbering scheme
#   - for example, "PIGPIO.BCM.13"
# - use PCA9685 for PCA9685 pin output
#   - include colon separated I2C channel and address 
#   - for example "PCA9685.1:40.13"
# - RPI_GPIO, PIGPIO and PCA9685 can be mixed arbitrarily,
#   although it is discouraged to mix RPI_GPIO and PIGPIO.
# Configuration for DC_TWO_WHEEL_L298N (Differential Drive 3-pin)
DC_TWO_WHEEL_L298N = {
	"LEFT_FWD_PIN": "RPI_GPIO.BOARD.16",
	"LEFT_BWD_PIN": "RPI_GPIO.BOARD.18",
	"LEFT_EN_DUTY_PIN": "RPI_GPIO.BOARD.22",
	"RIGHT_FWD_PIN": "RPI_GPIO.BOARD.15",
	"RIGHT_BWD_PIN": "RPI_GPIO.BOARD.13",
	"RIGHT_EN_DUTY_PIN": "RPI_GPIO.BOARD.11",
}

# Configuration for VESC Motor Controller
VESC_MAX_SPEED_PERCENT = .2
VESC_SERIAL_PORT = "/dev/ttyACM0"
VESC_HAS_SENSOR = True
VESC_START_HEARTBEAT = True
VESC_BAUDRATE = 115200
VESC_TIMEOUT = 0.05
VESC_STEERING_SCALE = 0.5
VESC_STEERING_OFFSET = 0.5

# Configuration for RoboHat MM1 and RC Hat
MM1_STEERING_MID = 1500
MM1_MAX_FORWARD = 2000
MM1_STOPPED_PWM = 1500
MM1_MAX_REVERSE = 1000
MM1_SHOW_STEERING_VALUE = False
MM1_SERIAL_PORT = '/dev/ttyAMA0'

#
# Configuration for the Arduino UNO Q, and for CONTROLLER_TYPE = "UNOQ"
#
# On the Arduino UNO Q the header pins belong to the board's STM32 MCU rather
# than to Linux, so every UNOQ pin, and any RC receiver, is reached through
# the MCU.  Flash arduino/unoq_pins/ to it first; see ARDUINO_UNO_Q_SETUP.md.
# Drive the servo and ESC with DRIVE_TRAIN_TYPE = "PWM_STEERING_THROTTLE".
#
# CONTROLLER_TYPE = "UNOQ" reads an RC receiver: the MCU times its pulses on
# the pins below.  Pulse widths are in microseconds, as for the MM1.  The mode
# channel is reported as the axis 'switch', which does nothing unless
# CONTROLLER_BEHAVIOR_MAP uses it.
UNOQ_BRIDGE_ADDRESS = 'unix:///var/run/arduino-router.sock'
UNOQ_RC_STEERING_PIN = "UNOQ.D3"   # receiver steering channel
UNOQ_RC_THROTTLE_PIN = "UNOQ.D4"   # receiver throttle channel
UNOQ_RC_MODE_PIN = "UNOQ.D6"       # receiver mode channel, or None
UNOQ_MAX_FORWARD = 2000       # receiver pulse width for full throttle
UNOQ_STOPPED_PWM = 1500       # receiver pulse width for neutral throttle
UNOQ_MAX_REVERSE = 1000       # receiver pulse width for full reverse
UNOQ_SHOW_STEERING_VALUE = False
UNOQ_RC_POLL = False          # True polls the MCU instead of receiving pushes


# ------------------------------------------------------------------------------
# SENSORS & ADD-ONS
# ------------------------------------------------------------------------------

# MEASURED ROBOT PROPERTIES: measure your own car if you use odometry.
AXLE_LENGTH = 0.03     # length of axle; distance between left and right wheels in meters
WHEEL_BASE = 0.1       # distance between front and back wheels in meters
WHEEL_RADIUS = 0.0315  # radius of wheel in meters
MAX_STEERING_ANGLE = 3.141592653589793 / 4  # for car-like robot; maximum steering angle in radians (corresponding to tire angle at steering == -1)

# ODOMETRY: Set HAVE_ODOM to True if you have an encoder/odometer installed.
# This adds the speed to each recording as 'enc/speed', so move any recordings made
# without it out of data/ first: one tub cannot hold both.
HAVE_ODOM = False               # Do you have an odometer/encoder
HAVE_ODOM_2 = False             # Do you have a second odometer/encoder as in a differential drive robot.
                                # In this case, the 'first' encoder is the left wheel encoder and
                                # the second encoder is the right wheel encoder.
ENCODER_TYPE = 'GPIO'           # What kind of encoder? GPIO|arduino.
                                # - 'GPIO' refers to direct connect of a single-channel encoder to an RPi/Jetson GPIO header pin.
                                #   Set ODOM_PIN to the pin's specifier string, like "RPI_GPIO.BOARD.13",
                                #   "PIGPIO.BCM.27" or, on an Arduino UNO Q, "UNOQ.D8".
                                # - 'arduino' generically refers to any microcontroller connected over a serial port.
                                #   Set ODOM_SERIAL to the serial port that connects the microcontroller.
                                #   See 'arduino/mono_encoder/mono_encoder.ino' (single-channel) and
                                #   'arduino/quadrature_encoder/quadrature_encoder.ino' for Arduino sketches that implement both a
                                #   continuous and on demand protocol for sending readings from the microcontroller to the host.
ENCODER_PPR = 20                # encoder's ticks per revolution of encoder shaft.  This depends on ENCODER_MODE: a wheel
                                # with 20 slots gives 20 in "INTERRUPT" mode, but 40 in "DEBOUNCED" mode.  A quadrature encoder
                                # (ODOM_DATA_PIN) gives twice its rated cycles per turn in both.
ENCODER_MODE = "INTERRUPT"      # how pulses are counted when ENCODER_TYPE is 'GPIO': "INTERRUPT" or "DEBOUNCED".
                                # - "INTERRUPT" counts one tick per pulse, as fast as they come.  It suits clean signals, such as
                                #   high-resolution optical and Hall encoders.
                                # - "DEBOUNCED" ignores contact bounce and noise, and counts both edges of each pulse, which doubles
                                #   the resolution.  It suits mechanical encoders and the slotted wheels on cheap yellow motors.
                                #   Only an Arduino UNO Q's pins ("UNOQ.D8") have it.  Above 312 pulses (625 ticks) per second
                                #   it stops counting, so the car seems to stand still.
ENCODER_PULL = "NONE"           # pull resistor on the encoder's input pin(s) when ENCODER_TYPE is 'GPIO': "NONE", "UP" or "DOWN".
                                # Use "UP" for an encoder with an open-collector or open-drain output and no pull-up of its own.
ENCODER_DEBOUNCE_NS = 0         # currently ignored; pulses on a GPIO encoder pin are not debounced.
FORWARD_ONLY = 1
FORWARD_REVERSE = 2
FORWARD_REVERSE_STOP = 3
TACHOMETER_MODE=FORWARD_REVERSE # FORWARD_ONLY, FORWARD_REVERSE or FORWARD_REVERSE_STOP
                                # For dual channel quadrature encoders, 'FORWARD_ONLY' is always the correct mode.
                                # For single-channel encoders, the tachometer mode depends upon the application.
                                # - FORWARD_ONLY always increments ticks; effectively assuming the car is always moving forward
                                #   and always has a positive throttle. This is best for racing on wide open circuits where
                                #   the car is always under throttle and where we are not trying to model driving backwards or stopping.
                                # - FORWARD_REVERSE uses the throttle value to decide if the car is moving forward or reverse
                                #   increments or decrements ticks accordingly.  In the case of a zero throttle, ticks will be
                                #   incremented or decremented based on the last non-zero throttle; effectively modelling 'coasting'.
                                #   This can work well in situations where the car will be making progress even when the throttle
                                #   drops to zero.  For instance, in a race situation where the car may coast to slow down but not
                                #   actually stop.
                                # - FORWARD_REVERSE_STOP uses the throttle value to decide if the car is moving forward or reverse or stopped.
                                #   This works well for a slower moving robot in situations where the robot is changing direction; for instance
                                #   when doing SLAM, the robot will explore the room slowly and may need to backup.
MM_PER_TICK = WHEEL_RADIUS * 2 * 3.141592653589793 * 1000 / ENCODER_PPR           # How much travel with a single encoder tick, in mm. Roll you car a meter and divide total ticks measured by 1,000
ODOM_SERIAL = '/dev/ttyACM0'    # serial port when ENCODER_TYPE is 'arduino'
ODOM_SERIAL_BAUDRATE = 115200   # baud rate for serial port encoder
ODOM_PIN = "RPI_GPIO.BOARD.13"  # if using ENCODER_TYPE=GPIO, specifier of the pin to use as input.
                                # The DC_TWO_WHEEL and DC_TWO_WHEEL_L298N defaults also use pin 13; change one if you use both.
ODOM_PIN_2 = "RPI_GPIO.BOARD.29" # pin specifier for second encoder in differential drivetrains
ODOM_DATA_PIN = None            # for a quadrature (two-channel) encoder, the pin of its data channel; ODOM_PIN is then its clock.
                                # Only an Arduino UNO Q's pins ("UNOQ.D10") have this.  The encoder then measures direction itself,
                                # whatever TACHOMETER_MODE says, and gives two ticks per cycle, so set ENCODER_PPR to twice its
                                # rated cycles per turn.  If it counts backwards, swap its two pins here.
ODOM_DATA_PIN_2 = None          # the same for the second encoder; on a differential drive it usually needs its pins swapped
ODOM_SMOOTHING = 1              # number of odometer readings to use when calculating velocity ('enc/speed').
                                # Readings are about 10 ms apart; more of them give a steadier speed that lags further behind.
ODOM_DEBUG = False              # Write out values on vel and distance as it runs

# LIDAR: Set to True if you have a LIDAR (RP or YD).
USE_LIDAR = False
LIDAR_TYPE = 'RP'           # (RP|YD)
LIDAR_LOWER_LIMIT = 90      # Angle limit to ignore (e.g. looking back at car)
LIDAR_UPPER_LIMIT = 270

# TFMINI: Short range laser radar.
HAVE_TFMINI = False
TFMINI_SERIAL_PORT = "/dev/serial0" 

# IMU: Inertial Measurement Unit (e.g. MPU6050).
HAVE_IMU = False
IMU_SENSOR = 'mpu6050'      # (mpu6050|mpu9250|bno08x)
IMU_ADDRESS = 0x68          # I2C address
IMU_DLP_CONFIG = 0          # Digital Lowpass Filter (0-6)

# GPS + IMU Fusion: Use the BNO08x IMU to update position faster
USE_FUSION = False          # Activate GPS + IMU Fusion
FUSION_DEBUG = False        # Logs the position and yaw from the kalman filter

# SOMBRERO HAT: Enable if using the Sombrero Hat.
HAVE_SOMBRERO = False

# LEDS: RGB Status LED configuration.
HAVE_RGB_LED = False
LED_INVERT = False          # True for Common Anode
LED_PIN_R = 12
LED_PIN_G = 10
LED_PIN_B = 16
LED_R = 0
LED_G = 0
LED_B = 1

# Hardware Alert Logic (Blink LED when recording count reached)
REC_COUNT_ALERT = 1000
REC_COUNT_ALERT_CYC = 15
REC_COUNT_ALERT_BLINK_RATE = 0.4 
RECORD_ALERT_COLOR_ARR = [ (0, (1, 1, 1)), (3000, (5, 5, 5)), (5000, (5, 2, 0)), (10000, (0, 5, 0)), (15000, (0, 5, 5)), (20000, (0, 0, 5)) ]
MODEL_RELOADED_LED_R = 100
MODEL_RELOADED_LED_G = 0
MODEL_RELOADED_LED_B = 0


# ==============================================================================
# 2. AI, MODELS & TRAINING
#    (Frameworks, Hyperparams, Transformations, Augmentations)
# ==============================================================================

# TRAINING FUNDAMENTALS

# The DEFAULT_MODEL_TYPE will choose which model will be created at training
# time. This chooses between different neural network designs. You can
# override this setting by passing the command line parameter --type to the
# python manage.py train and drive commands.
# tensorflow models: (linear|categorical|tflite_linear|tensorrt_linear)
# pytorch models: (resnet18)
# The AI framework to use (tensorflow|pytorch).
DEFAULT_AI_FRAMEWORK = 'tensorflow'

# The architecture of the model to use.
# 'linear': Standard regression (predicts steer/throttle floats)
# 'categorical': Classification (bins steer/throttle into categories)
# 'resnet18': Pytorch heavy model
DEFAULT_MODEL_TYPE = 'linear'

# Number of training samples per pass.
BATCH_SIZE = 128

# Percentage of data used for training vs validation (0.8 = 80% train).
TRAIN_TEST_SPLIT = 0.8

# Max training iterations.
MAX_EPOCHS = 100

# Show a plot of loss after training.
SHOW_PLOT = True

# Show text progress bar during training.
VERBOSE_TRAIN = True

# Stop training early if loss stops improving.
USE_EARLY_STOP = True
EARLY_STOP_PATIENCE = 5
MIN_DELTA = .0005

# Print model summary to console.
PRINT_MODEL_SUMMARY = True

# Optimizer (None uses default for framework).
OPTIMIZER = None
LEARNING_RATE = 0.001
LEARNING_RATE_DECAY = 0.0

# Store images as 'ARRAY' (faster), 'BINARY', or 'NOCACHE' (saves RAM).
CACHE_POLICY = 'ARRAY'

# MODEL OPTIMIZATION
# Automatically create TFLite model for faster inference on Pi.
CREATE_TF_LITE = True
# CPU threads for running a .tflite model. None uses the library's default.
# More threads can make each prediction faster, but leave less CPU for the
# camera, web server and other parts.
TFLITE_NUM_THREADS = None
CREATE_TENSOR_RT = False
SAVE_MODEL_AS_H5 = False
SEND_BEST_MODEL_TO_PI = False

# Model Pruning (Remove weights to increase speed).
PRUNE_CNN = False
PRUNE_PERCENT_TARGET = 75
PRUNE_PERCENT_PER_ITERATION = 20
PRUNE_VAL_LOSS_DEGRADATION_LIMIT = 0.2
PRUNE_EVAL_PERCENT_OF_DATASET = .05

# MODEL SPECIFIC SETTINGS
#Limits the upper bound of the learned throttle for categorical models.
#For the categorical model, this limits the upper bound of the learned throttle
#it's very IMPORTANT that this value is matched from the training PC config.py and the robot.py
#and ideally wouldn't change once set.
MODEL_CATEGORICAL_MAX_THROTTLE_RANGE = 0.8

# Number of images in a sequence for RNN/3D models.
SEQUENCE_LENGTH = 3

# Transfer Learning options.
FREEZE_LAYERS = False
NUM_LAST_LAYERS_TO_TRAIN = 7


# ------------------------------------------------------------------------------
# AUGMENTATIONS (Applied randomly ONLY during training)
# ------------------------------------------------------------------------------
# List of augmentations to apply. e.g. ['MULTIPLY', 'BLUR']
AUGMENTATIONS = []

# Brightness range for augmentation [-0.2, 0.2].
AUG_BRIGHTNESS_RANGE = 0.2

# Blur range for augmentation (kernel size).
AUG_BLUR_RANGE = (0, 3)


# ------------------------------------------------------------------------------
# TRANSFORMATIONS (Applied during Training AND Inference)
# ------------------------------------------------------------------------------
# Augmentations and Transformations
#
# - Augmentations are changes to the image that are only applied during
#   training and are applied randomly to create more variety in the data.
#   Available augmentations are:
#   - BRIGHTNESS  - modify the image brightness. See [albumentations](https://albumentations.ai/docs/api_reference/augmentations/transforms/#albumentations.augmentations.transforms.RandomBrightnessContrast)
#   - BLUR        - blur the image. See [albumentations](https://albumentations.ai/docs/api_reference/augmentations/blur/transforms/#albumentations.augmentations.blur.transforms.Blur)
#
# - Transformations are changes to the image that apply both in
#   training and at inference.  They are always applied and in
#   the configured order.  Available image transformations are:
#   - Apply a mask to the image:
#     - 'CROP'      - apply rectangular mask to borders of image
#     - 'TRAPEZE'   - apply a trapezoidal mask to image
#   - Apply an enhancement to the image
#     - 'CANNY'     - apply canny edge detection
#     - 'BLUR'      - blur the image
#   - resize the image
#     - 'RESIZE'    - resize to given pixel width and height
#     - 'SCALE'     - resize by given scale factor
#   - change the color space of the image
#     - 'RGB2BGR'   - change color model from RGB to BGR
#     - 'BGR2RGB'   - change color model from BGR to RGB
#     - 'RGB2HSV'   - change color model from RGB to HSV
#     - 'HSV2RGB'   - change color model from HSV to RGB
#     - 'BGR2HSV'   - change color model from BGR to HSV
#     - 'HSV2BGR'   - change color model from HSV to BGR
#     - 'RGB2GRAY'  - change color model from RGB to greyscale
#     - 'BGR2GRAY'  - change color model from BGR to greyscale
#     - 'HSV2GRAY'  - change color model from HSV to greyscale
#     - 'GRAY2RGB'  - change color model from greyscale to RGB
#     - 'GRAY2BGR'  - change color model from greyscale to BGR
#
# You can create custom tranformations and insert them into the pipeline.
# - Use a tranformer label that beings with `CUSTOM`, like `CUSTOM_CROP`
#   and add that to the TRANSFORMATIONS or POST_TRANFORMATIONS list.
#   So for the custom crop example, that might look like this;
#   `POST_TRANSFORMATIONS = ['CUSTOM_CROP']`
# - Set configuration properties for the module and class that
#   implement your custom transformation.
#   - The module config will begin with the transformer label
#     and end with `_MODULE`, like `CUSTOM_CROP_MODULE`.  It's value is
#     the absolute file path to the python file that has the transformer
#     class.  For instance, if you called the file
#     `my_custom_transformer.py` and put in in the root of
#     your `mycar` folder, next to `myconfig.py`, then you would add 
#     the following to your myconfig.py file (keeping with the crop example);
#     `CUSTOM_CROP_MODULE = "/home/pi/mycar/my_custom_transformer.py"`
#     The actual path will depend on what OS you are using and what
#     your user name is.
#   - The class config will begin with the transformer label and end with `_CLASS`,
#     like `CUSTOM_CROP_CLASS`.  So if your class is called `CustomCropTransformer`
#     the you would add the following property to your `myconfig.py` file:
#     `CUSTOM_CROP_CLASS = "CustomCropTransformer"`
# - Your custom class' constructor will take in the Config object to
#   it it's constructor.  So you can add whatever configuration properties
#   you need to your myconfig.py, then read them in the constructor.
#   You can name the properties anything you want, but it is good practice
#   to prefix them with the custom tranformer label so they don't conflict
#   with any other config and so it is way to see what they go with.
#   For instance, in the custom crop example, we would want the border
#   values, so that could look like;
#   ```
#   CUSTOM_CROP_TOP = 45    # rows to ignore on the top of the image
#   CUSTOM_CROP_BOTTOM = 5  # rows ignore on the bottom of the image
#   CUSTOM_CROP_RIGHT = 10  # pixels to ignore on the right of the image
#   CUSTOM_CROP_LEFT = 10   # pixels to ignore on the left of the image
#   ```
# - Your custom class must have a `run` method that takes an image and
#   returns an image.  It is in this method where you will implement your
#   transformation logic.
# - For example, a custom crop that did a blur after the crop might look like;
#   ```
#   from donkeycar.parts.cv import ImgCropMask, ImgSimpleBlur
#
#   class CustomCropTransformer:
#       def __init__(self, config) -> None:
#           self.top = config.CUSTOM_CROP_TOP
#           self.bottom = config.CUSTOM_CROP_BOTTOM
#           self.left = config.CUSTOM_CROP_LEFT
#           self.right = config.CUSTOM_CROP_RIGHT
#           self.crop = ImgCropMask(self.left, self.top, self.right, self.bottom)
#           self.blur = ImgSimpleBlur()
#
#       def run(self, image):
#           image = self.crop.run(image)
#           return self.blur.run(image)
#   ```
#

# Operations applied to the image before it hits the AI.
TRANSFORMATIONS = []
POST_TRANSFORMATIONS = []

# "CROP" Transformation
# Apply mask to borders of the image
# defined by a rectangle.
# If these crops values are too large, they will cause the stride values to
# become negative and the model with not be valid.
# # # # # # # # # # # # #
# xxxxxxxxxxxxxxxxxxxxx #
# xxxxxxxxxxxxxxxxxxxxx #
# xx                 xx # top
# xx                 xx #
# xx                 xx #
# xxxxxxxxxxxxxxxxxxxxx # bottom
# xxxxxxxxxxxxxxxxxxxxx #
# # # # # # # # # # # # #
ROI_CROP_TOP = 45
ROI_CROP_BOTTOM = 0
ROI_CROP_RIGHT = 0
ROI_CROP_LEFT = 0

# "TRAPEZE" tranformation
# Apply mask to borders of image
# defined by a trapezoid.
# # # # # # # # # # # # # #
# xxxxxxxxxxxxxxxxxxxxxxx #
# xxxx ul     ur xxxxxxxx # min_y
# xxx             xxxxxxx #
# xx               xxxxxx #
# x                 xxxxx #
# ll                lr xx # max_y
# # # # # # # # # # # # # #
ROI_TRAPEZE_LL = 0
ROI_TRAPEZE_LR = 160
ROI_TRAPEZE_UL = 20
ROI_TRAPEZE_UR = 140
ROI_TRAPEZE_MIN_Y = 60
ROI_TRAPEZE_MAX_Y = 120

# "CANNY" Edge Detection Settings.
CANNY_LOW_THRESHOLD = 60
CANNY_HIGH_THRESHOLD = 110
CANNY_APERTURE = 3

# "BLUR" Transformation Settings.
BLUR_KERNEL = 5
BLUR_KERNEL_Y = None
BLUR_GAUSSIAN = True

# "RESIZE" / "SCALE" Settings.
RESIZE_WIDTH = 160
RESIZE_HEIGHT = 120
SCALE_WIDTH = 1.0
SCALE_HEIGHT = None


# ==============================================================================
# 3. MODES, FEATURES & OPERATION
#    (Driving modes, Web/Joystick control, Simulation, Logging)
# ==============================================================================

# AUTOMATION & BEHAVIORS

# Show the image the pilot sees (with overlays) in the web UI.
SHOW_PILOT_IMAGE = False

# Scale all AI throttle output by this multiplier.
AI_THROTTLE_MULT = 1.0

# "Launch Control": Boost throttle for X seconds at start of autonomous mode.
AI_LAUNCH_DURATION = 0.0
AI_LAUNCH_THROTTLE = 0.0
AI_LAUNCH_ENABLE_BUTTON = 'R2'
AI_LAUNCH_KEEP_ENABLED = False

#BEHAVIORS
#When training the Behavioral Neural Network model, make a list of the behaviors,
#Set the TRAIN_BEHAVIORS = True, and use the BEHAVIOR_LED_COLORS to give each behavior a color
TRAIN_BEHAVIORS = False
BEHAVIOR_LIST = ['Left_Lane', "Right_Lane"]
BEHAVIOR_LED_COLORS = [(0, 10, 0), (10, 0, 0)]

#Localizer
#The localizer is a neural network that can learn to predict its location on the track.
#This is an experimental feature that needs more developement. But it can currently be used
#to predict the segement of the course, where the course is divided into NUM_LOCATIONS segments.
TRAIN_LOCALIZER = False
NUM_LOCATIONS = 10
BUTTON_PRESS_NEW_TUB = False


# PATH FOLLOWING (GPS or Odometry based)
PATH_FILENAME = "donkey_path.pkl"
PATH_SCALE = 5.0
PATH_OFFSET = (0, 0)
PATH_MIN_DIST = 0.3
PID_P = -10.0
PID_I = 0.000
PID_D = -0.2
PID_THROTTLE = 0.2
USE_CONSTANT_THROTTLE = False
SAVE_PATH_BTN = "cross"
RESET_ORIGIN_BTN = "triangle"

# STOP SIGN DETECTOR
STOP_SIGN_DETECTOR = False
STOP_SIGN_MIN_SCORE = 0.2
STOP_SIGN_SHOW_BOUNDING_BOX = True
STOP_SIGN_MAX_REVERSE_COUNT = 10
STOP_SIGN_REVERSE_THROTTLE = -0.5


# RECORDING & LOGGING

# Automatically record data when throttle is > 0 (Standard training data collection).
AUTO_RECORD_ON_THROTTLE = True

# Record data even when the AI is driving (Careful: don't train on this data!).
RECORD_DURING_AI = False

# Create a new directory for every session (True) or append to existing (False).
AUTO_CREATE_NEW_TUB = False

# Console logging settings.
HAVE_CONSOLE_LOGGING = True
LOGGING_LEVEL = 'INFO'
LOGGING_FORMAT = '%(message)s'
HAVE_PERFMON = False
SHOW_FPS = False
FPS_DEBUG_INTERVAL = 10


# TELEMETRY (MQTT)
HAVE_MQTT_TELEMETRY = False
TELEMETRY_DONKEY_NAME = 'my_robot1234'
TELEMETRY_MQTT_TOPIC_TEMPLATE = 'donkey/%s/telemetry'
TELEMETRY_MQTT_JSON_ENABLE = False
TELEMETRY_MQTT_BROKER_HOST = 'broker.hivemq.com'
TELEMETRY_MQTT_BROKER_PORT = 1883
TELEMETRY_PUBLISH_PERIOD = 1
TELEMETRY_LOGGING_ENABLE = True
TELEMETRY_LOGGING_LEVEL = 'INFO'
TELEMETRY_LOGGING_FORMAT = '%(message)s'
TELEMETRY_DEFAULT_INPUTS = 'pilot/angle,pilot/throttle,recording'
TELEMETRY_DEFAULT_TYPES = 'float,float'


# SIMULATION (DONKEY GYM)
#Only on Ubuntu linux, you can use the simulator as a virtual donkey and
#issue the same python manage.py drive command as usual, but have them control a virtual car.
#This enables that, and sets the path to the simualator and the environment.
#You will want to download the simulator binary from: https://github.com/tawnkramer/donkey_gym/releases/download/v18.9/DonkeySimLinux.zip
#then extract that and modify DONKEY_SIM_PATH.

# Settings for connecting to the Donkey Gym Unity simulator.
DONKEY_GYM = False
DONKEY_SIM_PATH = "path to sim"
DONKEY_GYM_ENV_NAME = "donkey-generated-track-v0"
GYM_CONF = { "body_style" : "donkey", "body_rgb" : (128, 128, 128), "car_name" : "car", "font_size" : 100}
GYM_CONF["racer_name"] = "Your Name"
GYM_CONF["country"] = "Place"
GYM_CONF["bio"] = "I race robots."
SIM_HOST = "127.0.0.1"
SIM_ARTIFICIAL_LATENCY = 0
SIM_RECORD_LOCATION = False
SIM_RECORD_GYROACCEL = False
SIM_RECORD_VELOCITY = False
SIM_RECORD_LIDAR = False
PUB_CAMERA_IMAGES = False       # Publish camera over network
USE_FPV = False                 # send camera data to FPV webserver


# PI CONNECTION
PI_USERNAME = "pi"
PI_HOSTNAME = "donkeypi.local"


# WEB CONTROL
# The port for the web server (default 8887).
WEB_CONTROL_PORT = int(os.getenv("WEB_CONTROL_PORT", 8887))

# Initial mode on startup.
# 'user': Human control
# 'local_angle': AI Steering, Human Throttle
# 'local': AI Steering and Throttle
WEB_INIT_MODE = "user"
