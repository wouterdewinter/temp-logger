# Kantoor Temperatuur Logger (Raspberry Pi Pico)

A MicroPython temperature and humidity logger for a Raspberry Pi Pico H. It reads a
sensor over I2C, shows live readings on a 16x2 character LCD, and appends timestamped
rows to a CSV file on the Pico's onboard flash.

**Goal:** log the temperature profile of an office over a day.
**Target accuracy:** +/- 0.2 degrees C.

## Project status

* **Working:** ASAIR DHT20 sensor and a 1602 I2C LCD share one I2C bus. Live display
  plus CSV logging every minute (configurable).
* **Current limitation:** the DHT20 is only +/- 0.5 degrees C accurate, which does **not**
  meet the +/- 0.2 target. It is the "get it working" sensor.
* **Planned:** swap to a TMP117 (+/- 0.1 degrees C, factory-calibrated) or SHT45
  (+/- 0.1 degrees C plus humidity). Only the sensor-read function needs replacing.

## Hardware

### Bill of materials

* Raspberry Pi Pico H (RP2040)
* ASAIR DHT20 temperature/humidity sensor, bare 4-pin module (I2C address `0x38`)
* QAPASS 1602 character LCD (HD44780) with a PCF8574T I2C backpack (address `0x27`,
  some units `0x3F`)
* Breadboard and jumper wires
* Micro-USB **data** cable (charge-only cables power the board but do not enumerate)

### Wiring

Everything sits on one I2C bus (I2C0). Both devices share `SDA` (GP0) and `SCL` (GP1).
The LCD backpack provides the I2C pull-ups for the whole bus, so the bare DHT20 needs
no extra resistors as long as the LCD is connected.

Pico connection points:

| Signal | Pico pin | GPIO |
|--------|----------|------|
| 3V3    | pin 36   | 3V3 OUT |
| GND    | pin 38   | GND (any GND pin works) |
| SDA    | pin 1    | GP0 |
| SCL    | pin 2    | GP1 |

**DHT20 pinout.** "Front" is the side with the vent hole (the flat back also has
printing, which causes confusion). With the vent-hole side facing you and the pins
pointing down, left to right the pins are:

| Pin (L to R) | Name | Connect to |
|--------------|------|------------|
| 1 | VDD | 3V3 |
| 2 | SDA | GP0 |
| 3 | GND | GND |
| 4 | SCL | GP1 |

Note the order: `SDA` sits between `VDD` and `GND`. Reversing VDD/GND can destroy the
sensor, so verify the left pin is VDD before applying power.

**LCD backpack.** The 4-pin header is labelled `GND VCC SDA SCL`: GND to GND, VCC to
3V3, SDA to GP0, SCL to GP1. The header also has a **jumper that enables the backlight**:
without it the screen stays dark regardless of the contrast pot. The blue potentiometer
sets contrast.

## Files

| File | Role | Where it lives |
|------|------|----------------|
| `logger.py` | Main logger: sensor + LCD + CSV. Save on the Pico as `main.py` to auto-run on power-up. | Pico |
| `lcd_api.py` | HD44780 LCD base class (driver). | Pico (root or `lib/`) |
| `pico_i2c_lcd.py` | PCF8574 I2C HAL for the LCD (driver). | Pico (root or `lib/`) |
| `test_aht20.py` | Standalone sensor test: I2C scan plus temp/humidity to the shell. | run from Thonny |
| `test_lcd.py` | Standalone LCD test: two lines plus a counter. | run from Thonny |

## Setup

1. Flash MicroPython onto the Pico: hold BOOTSEL while plugging in USB, drag the `.uf2`
   onto the `RPI-RP2` drive that mounts. Thonny can also do this via "Install MicroPython".
2. In Thonny, set the interpreter (bottom-right) to **MicroPython (Raspberry Pi Pico)**.
3. Upload `lcd_api.py` and `pico_i2c_lcd.py` to the Pico (File > Save as > Raspberry Pi
   Pico), with exactly those names. The root is simplest; a `lib/` folder also works as
   long as it is on `sys.path`.
4. Confirm the wiring with an I2C scan (below). You want to see `0x27` and `0x38`.
5. Run `logger.py`. To auto-start on power-up without a computer, save it on the Pico as
   `main.py`.

I2C scan (paste into the Thonny shell):

```python
from machine import I2C, Pin
i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)
print([hex(a) for a in i2c.scan()])
```

## Configuration

Edit the block at the top of `logger.py`:

| Constant | Default | Meaning |
|----------|---------|---------|
| `LOG_INTERVAL_S` | `60` | seconds between CSV writes |
| `DISPLAY_INTERVAL_S` | `2` | seconds between screen refreshes |
| `LOG_FILE` | `"log.csv"` | filename on the Pico flash |
| `LCD_ADDR` | `0x27` | set to `0x3F` if your scan showed that |

## CSV output

`log.csv` on the Pico flash. Each row is written and the file immediately closed, so a
power cut costs at most the last interval, not the whole run.

```
datetime,temp_C,humidity_pct
2026-07-09 14:03:00,21.44,47.20
```

Retrieve it via Thonny's Pico file browser (bottom-left): right-click > Download. Columns
drop straight into a spreadsheet or plot.

## Accuracy notes

* **Accuracy vs precision vs calibration are different things.** The DHT20's +/- 0.5
  degrees C is an *accuracy* (correctness) spec. Its *precision* (repeatability) is
  actually decent (~+/- 0.1). *Calibration* is the process of correcting accuracy against
  a reference.
* A one-point offset correction narrows the DHT20's error but will not reliably reach
  +/- 0.2 across the range (non-linearity, unit-to-unit spread, drift remain).
* **TMP117:** +/- 0.1 degrees C, factory-calibrated and NIST-traceable, so the spec holds
  with no user calibration. Temperature only.
* **SHT45:** +/- 0.1 degrees C plus humidity.
* **Placement matters as much as the sensor.** The sensor measures its own temperature.
  Keep it away from the Pico, LCD, and any regulator (self-heating), out of direct sun and
  airflow, on a short lead, and let it acclimatise. Use a measurement interval >= 1 s and
  the sensor's built-in averaging.
* **To upgrade the sensor:** replace `dht20_read()` in `logger.py` with the new sensor's
  read function. The rest (display, logging, timing) is unchanged. That function is the
  intended extension point.

## Known gotchas (things already hit and solved)

* **No power LED.** The Pico has a single LED on GP25 that only lights under software
  control. A dark board on USB is normal. Test aliveness via BOOTSEL (the `RPI-RP2` drive
  mounts) or `Pin(25, Pin.OUT).on()`.
* **`No module named 'machine'`.** Thonny is pointed at the host Python, not the Pico.
  Switch the interpreter to MicroPython (Raspberry Pi Pico).
* **`No module named 'pico_i2c_lcd'`.** Driver files are not on the Pico, or in a folder
  that is not on `sys.path`. Put them in the root.
* **I2C scan returns the full `0x08`..`0x77` list.** A bus line (SDA or SCL) is stuck low
  or shorted, usually a wiring error. Check with
  `Pin(0, Pin.IN, Pin.PULL_UP).value(), Pin(1, Pin.IN, Pin.PULL_UP).value()`; you want
  `1 1`. A `0` points at the shorted line (GP0 = SDA, GP1 = SCL).
* **DHT20 orientation.** "Front" is the vent-hole side; the flat back also has printing.
  Using the wrong face flips the left-to-right pin order.
* **LCD faint at 3.3V.** The blue 1602 is dim at 3.3V even with the contrast pot maxed.
  For a bright display, power VCC from VBUS (5V, pin 40), but then add a bidirectional
  level shifter on SDA/SCL, because a 5V backpack pushes 5V onto the Pico's
  non-5V-tolerant GPIO. Keep the sensor on the 3.3V side.
* **MicroPython `str` has no `.ljust()`/`.rjust()`.** Use manual padding (see `pad16()` in
  `logger.py`).
* **No battery-backed RTC.** Thonny sets the clock when it connects, but a standalone Pico
  resets the clock on power loss (firmware default `2021-01-01`). The logger handles this at
  startup by deciding where the timeline comes from:
  * **Started with a laptop/Thonny connected** — the RTC is set, so the year looks sane
    (`>= RTC_MIN_VALID_YEAR`, default 2024). It starts from the real clock and writes a fresh
    anchor row, ignoring whatever old time sits in `log.csv`.
  * **Started standalone** (USB power, RTC still on the default) — no trustworthy clock, so
    it continues the timeline from the last CSV row + `LOG_INTERVAL_S`.

  So the intended flow works: connect via Thonny at the target location to set the clock and
  drop an anchor, then swap to a USB power bank. The reboot on power-swap comes up standalone
  and continues the CSV timeline from that anchor. The trade-off: standalone timestamps
  assume continuous logging at the interval, so a gap (crash, sensor stall, power off)
  compresses absolute time rather than skipping ahead. A DS3231 RTC would give true
  wall-clock time if that matters.

## Roadmap

* [ ] Acquire a TMP117 (or SHT45) breakout and swap `dht20_read()`.
* [ ] Optional: DS3231 RTC for true wall-clock timestamps (CSV-derived time already covers
  standalone use, see gotchas).
* [ ] Optional: level shifter plus 5V for a brighter LCD.
* [ ] Optional: plot and analyse `log.csv` into a day temperature profile.

## For Claude Code

* Stack: MicroPython on RP2040 (Raspberry Pi Pico H). Not CPython, so the standard library
  is partial (no `str.ljust`, minimal `os`, etc.).
* Entry point: `logger.py`. On-device driver dependencies: `lcd_api.py`,
  `pico_i2c_lcd.py`.
* Sensor abstraction: the `dht20_read()` function returns `(temp_C, humidity_pct)`. This is
  the seam for swapping in a TMP117/SHT45; keep the return signature identical and nothing
  else needs to change.
* Hardware assumptions live in the Hardware section above (pins, I2C addresses). If those
  change, update the `CONFIG` block in `logger.py`.
* Test scripts (`test_aht20.py`, `test_lcd.py`) are for bring-up and are safe to run
  independently.
