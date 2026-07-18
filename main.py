from machine import I2C, Pin, RTC
from sh1107g import SH1107G
import time
import os

# ============================================================
#  CONFIG  -- verander alleen deze regels
# ============================================================
LOG_INTERVAL_S = 60          # hoe vaak wegschrijven naar flash (seconden)
DISPLAY_INTERVAL_S = 2       # hoe vaak het scherm verversen (seconden)
LOG_FILE = "log.csv"         # bestandsnaam op de Pico-flash
RTC_MIN_VALID_YEAR = 2024    # RTC-jaar >= dit -> klok is gezet (laptop/Thonny)

# TMP117 (hoofd-temperatuursensor). Hangt op dezelfde I2C0-bus als LCD+DHT20
# (GP0/GP1). Geen adresconflict: LCD 0x27, DHT20 0x38, TMP117 0x48.
#   sensor SDA -> GP0   SCL -> GP1   VCC -> 3V3   GND -> GND
TMP117_ADDR = 0x48           # standaard adres (ADD0 aan GND)
# ============================================================

DHT20 = 0x38
TMP117_TEMP_REG = 0x00       # temperatuur-resultaatregister
TMP117_LSB = 0.0078125       # °C per LSB (7.8125 m°C)
OLED_LINE_H = 12             # px per tekstregel (8px glyph + 4px ruimte)


i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)
oled = SH1107G(i2c)          # Grove OLED 1.12" v2 (SH1107G) op adres 0x3C
rtc = RTC()


def oled_lines(*lines):
    # Simpele tekstweergave: scherm wissen, regels onder elkaar, dan pushen.
    # Het ingebouwde framebuf-font is 8x8 ASCII (geen °-teken), dus temperatuur
    # tonen we als "23.45 C". update() stuurt alleen de gewijzigde bytes.
    oled.fill(0)
    y = 0
    for ln in lines:
        oled.text(ln, 0, y, 1)
        y += OLED_LINE_H
    oled.update()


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


# ---------- TMP117 ----------
def tmp117_read():
    # TMP117 staat na power-up standaard in continue-conversie, dus we hoeven
    # alleen het resultaatregister uit te lezen. 16-bit signed, LSB = 7.8125 m°C.
    i2c.writeto(TMP117_ADDR, bytes([TMP117_TEMP_REG]))
    d = i2c.readfrom(TMP117_ADDR, 2)
    raw = (d[0] << 8) | d[1]
    if raw & 0x8000:                            # negatief -> two's complement
        raw -= 0x10000
    return raw * TMP117_LSB


# ---------- helpers ----------
def format_ts(epoch):
    # epoch (seconden) -> "YYYY-MM-DD HH:MM:SS"
    y, mo, d, hh, mm, ss, _, _ = time.localtime(epoch)
    return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(y, mo, d, hh, mm, ss)


def parse_ts(s):
    # "YYYY-MM-DD HH:MM:SS" -> epoch (seconden). Geen generator-unpacking:
    # oude MicroPython-builds ondersteunen dat niet, dus index expliciet.
    date_part, time_part = s.split(" ")
    ymd = date_part.split("-")
    hms = time_part.split(":")
    return time.mktime((int(ymd[0]), int(ymd[1]), int(ymd[2]),
                        int(hms[0]), int(hms[1]), int(hms[2]), 0, 0))


def rtc_is_set():
    # Zonder batterij staat de RTC na een koude boot op de firmware-default
    # (2021-01-01). Thonny/laptop zet 'm op de echte tijd bij verbinden. Een
    # sane jaartal is dus de proxy voor "gestart met laptopverbinding".
    return time.localtime()[0] >= RTC_MIN_VALID_YEAR


def read_last_epoch():
    # Laatste geldige datetime uit de CSV, of None als er geen bruikbare data-rij
    # is. Geen betrouwbare klok: hierop bouwen we de tijdlijn na een reboot verder.
    # We parsen elke rij en houden de laatste die lukt, zodat een corrupte/halve
    # slotregel (stroom weg tijdens write) terugvalt op de vorige goede rij.
    last_ok = None
    try:
        with open(LOG_FILE) as f:
            for line in f:                     # regel-voor-regel: past in RAM
                line = line.strip()
                if not line or line.startswith("datetime"):
                    continue
                try:
                    last_ok = parse_ts(line.split(",")[0])
                except Exception as e:
                    print("CSV rij overgeslagen:", repr(line), e)
    except OSError:
        return None
    return last_ok


def ensure_header():
    try:
        os.stat(LOG_FILE)                      # bestaat al -> niets doen
    except OSError:
        with open(LOG_FILE, "w") as f:         # nieuw -> header schrijven
            # temp_C = TMP117 (hoofdsensor). dht20_temp_C erbij ter vergelijking.
            f.write("datetime,temp_C,humidity_pct,dht20_temp_C\n")


def log_row(ts, t, rh, t_dht):
    with open(LOG_FILE, "a") as f:             # append + close = veilig bij stroomverlies
        f.write("{},{:.4f},{:.2f},{:.4f}\n".format(ts, t, rh, t_dht))


# ---------- start ----------
dht20_init()
ensure_header()

# Tijdlijn bepalen.
# - Gestart met laptop/Thonny: de RTC is dan gezet, dus pak de echte tijd.
# - Standalone (USB-voeding, RTC op firmware-default): geen betrouwbare klok,
#   dus zet de tijdlijn voort vanaf de laatste CSV-rij + 1 interval. Zo overleeft
#   de tijd een reboot bij het overstappen van computer- naar USB-voeding.
last_epoch = read_last_epoch()
rtc_ok = rtc_is_set()                           # bepaalt ook hoe we de klok tonen
if rtc_ok:
    # Laptop/Thonny: klok is gezet -> negeer de (mogelijk oude) CSV-tijd.
    next_epoch = time.mktime(time.localtime())
    log_now = True                             # meteen een vers ankerpunt wegschrijven
    boot_mode = "RTC (laptop)"
    print("RTC gezet: start vanaf laptoptijd ({}).".format(format_ts(next_epoch)))
elif last_epoch is not None:
    # Standalone met bestaande CSV: tijdlijn voortzetten vanaf laatste rij.
    next_epoch = last_epoch + LOG_INTERVAL_S
    log_now = False                            # eerst een vol interval wachten
    boot_mode = "CSV vervolg"
    print("RTC niet gezet: voortgezet vanaf CSV {} -> {}.".format(
        format_ts(last_epoch), format_ts(next_epoch)))
else:
    # Standalone zonder CSV en zonder gezette klok: niets beters dan de RTC.
    next_epoch = time.mktime(time.localtime())
    log_now = True
    boot_mode = "RTC seed(!)"                   # geen CSV gevonden om op te bouwen
    print("RTC niet gezet en geen CSV: geseed vanaf RTC ({}).".format(format_ts(next_epoch)))

# Bootstatus tonen: op USB-voeding is er geen shell, dus dit is de enige
# manier om te zien of hij de CSV oppakte of op epoch startte.
oled_lines(
    "TEMP LOGGER",
    "",
    boot_mode,
    format_ts(next_epoch)[5:],                  # MM-DD HH:MM:SS
)
time.sleep(3)
oled.fill(0); oled.update()

count = 0
last_log = time.ticks_ms()
shown_epoch = next_epoch                        # tijd om op het scherm te tonen
print("Logging naar /{}  (interval {}s). Ctrl+C om te stoppen.".format(LOG_FILE, LOG_INTERVAL_S))

while True:
    try:
        t = tmp117_read()                      # hoofd-temperatuur
        t_dht, rh = dht20_read()               # vergelijking + luchtvochtigheid
    except Exception as e:
        oled_lines("Sensor error", str(e))
        print("Sensor error:", e)
        time.sleep(DISPLAY_INTERVAL_S)
        continue

    # Laptop/RTC: live klok (tikt elke refresh mee). Standalone: de synthetische
    # tijdlijn uit de CSV, die alleen bij een log-write verspringt.
    if rtc_ok:
        _, _, _, shh, smm, sss, _, _ = time.localtime()
    else:
        _, _, _, shh, smm, sss, _, _ = time.localtime(shown_epoch)
    # 128x128 geeft ruimte voor de volledige vergelijking i.p.v. het oude 16x2:
    # tijd + teller, TMP117 als hoofdwaarde, DHT20 + delta, en luchtvochtigheid.
    oled_lines(
        "{:02d}:{:02d}:{:02d}  #{:d}".format(shh, smm, sss, count),
        "",
        "TMP {:6.2f} C".format(t),
        "DHT {:6.2f} C".format(t_dht),
        "d   {:+6.2f} C".format(t - t_dht),
        "RH  {:6.1f} %".format(rh),
    )

    if log_now or time.ticks_diff(time.ticks_ms(), last_log) >= LOG_INTERVAL_S * 1000:
        ts = format_ts(next_epoch)
        try:
            log_row(ts, t, rh, t_dht)
            count += 1
            last_log = time.ticks_ms()
            shown_epoch = next_epoch           # scherm toont de zojuist gelogde tijd
            next_epoch += LOG_INTERVAL_S       # tijdlijn een interval vooruit
            log_now = False
            # TMP117 als hoofdwaarde, DHT20 erbij ter vergelijking (delta).
            print("{}  TMP {:.3f}C  DHT {:.2f}C  d{:+.2f}  {:.1f}%".format(
                ts, t, t_dht, t - t_dht, rh))
        except Exception as e:
            print("Write error:", e)

    time.sleep(DISPLAY_INTERVAL_S)