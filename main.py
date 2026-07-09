from machine import I2C, Pin, RTC
from pico_i2c_lcd import I2cLcd
import time
import os

# ============================================================
#  CONFIG  -- verander alleen deze regels
# ============================================================
LOG_INTERVAL_S = 60          # hoe vaak wegschrijven naar flash (seconden)
DISPLAY_INTERVAL_S = 2       # hoe vaak het scherm verversen (seconden)
LOG_FILE = "log.csv"         # bestandsnaam op de Pico-flash
LCD_ADDR = 0x27              # 0x3f als jouw scan dat gaf
# ============================================================

DHT20 = 0x38
DEGREE = chr(223)            # ° op HD44780; toont-ie een raar teken, zet op ""


def pad16(s):
    # MicroPython-str heeft geen .ljust(); zo vullen/knippen we netjes tot 16 tekens
    return (s + "                ")[:16]

i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)
lcd = I2cLcd(i2c, LCD_ADDR, 2, 16)
rtc = RTC()


# ---------- DHT20 / AHT20 ----------
def dht20_init():
    time.sleep_ms(100)
    i2c.writeto(DHT20, bytes([0xBE, 0x08, 0x00]))
    time.sleep_ms(10)


def dht20_read():
    i2c.writeto(DHT20, bytes([0xAC, 0x33, 0x00]))
    time.sleep_ms(80)
    while i2c.readfrom(DHT20, 1)[0] & 0x80:
        time.sleep_ms(5)
    d = i2c.readfrom(DHT20, 7)
    hum_raw = (d[1] << 12) | (d[2] << 4) | (d[3] >> 4)
    tmp_raw = ((d[3] & 0x0F) << 16) | (d[4] << 8) | d[5]
    rh = hum_raw / 1048576 * 100
    t = tmp_raw / 1048576 * 200 - 50
    return t, rh


# ---------- helpers ----------
def timestamp():
    y, mo, d, hh, mm, ss, _, _ = time.localtime()
    return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(y, mo, d, hh, mm, ss)


def ensure_header():
    try:
        os.stat(LOG_FILE)                      # bestaat al -> niets doen
    except OSError:
        with open(LOG_FILE, "w") as f:         # nieuw -> header schrijven
            f.write("datetime,temp_C,humidity_pct\n")


def log_row(ts, t, rh):
    with open(LOG_FILE, "a") as f:             # append + close = veilig bij stroomverlies
        f.write("{},{:.2f},{:.2f}\n".format(ts, t, rh))


# ---------- start ----------
dht20_init()
ensure_header()

lcd.clear()
lcd.putstr("Logger gestart")
lcd.move_to(0, 1)
lcd.putstr("elke {}s -> flash".format(LOG_INTERVAL_S))
time.sleep(2)
lcd.clear()

count = 0
last_log = time.ticks_ms()
first = True
print("Logging naar /{}  (interval {}s). Ctrl+C om te stoppen.".format(LOG_FILE, LOG_INTERVAL_S))

while True:
    try:
        t, rh = dht20_read()
    except Exception as e:
        lcd.move_to(0, 0); lcd.putstr("Sensor error    ")
        lcd.move_to(0, 1); lcd.putstr(pad16(str(e)))
        print("Sensor error:", e)
        time.sleep(DISPLAY_INTERVAL_S)
        continue

    now = time.localtime()
    line1 = "{:02d}:{:02d}:{:02d}  #{:>4d}".format(now[3], now[4], now[5], count)
    line2 = "{:.1f}{}C {:.1f}%RH".format(t, DEGREE, rh)

    lcd.move_to(0, 0); lcd.putstr(pad16(line1))
    lcd.move_to(0, 1); lcd.putstr(pad16(line2))

    if first or time.ticks_diff(time.ticks_ms(), last_log) >= LOG_INTERVAL_S * 1000:
        ts = timestamp()
        try:
            log_row(ts, t, rh)
            count += 1
            last_log = time.ticks_ms()
            first = False
            print("{}  {:.2f}C  {:.2f}%".format(ts, t, rh))
        except Exception as e:
            print("Write error:", e)

    time.sleep(DISPLAY_INTERVAL_S)