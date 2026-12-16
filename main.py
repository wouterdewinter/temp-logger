from machine import I2C, Pin, RTC
from sh1107g import SH1107G
import neopixel
import time
import os
import random

# ============================================================
#  CONFIG  -- verander alleen deze regels
# ============================================================
LOG_INTERVAL_S = 60          # hoe vaak wegschrijven naar flash (seconden)
SAMPLE_INTERVAL_S = 1        # meet-/refresh-tik: 1 monster per seconde = 1 px
LOG_FILE = "log.csv"         # bestandsnaam op de Pico-flash
RTC_MIN_VALID_YEAR = 2024    # RTC-jaar >= dit -> klok is gezet (laptop/Thonny)

# TMP117 (temp) + DHT20 (vocht) delen de I2C0-bus (GP0/GP1) met de OLED.
# Geen adresconflict: OLED 0x3C, DHT20 0x38, TMP117 0x48.
#   sensor SDA -> GP0   SCL -> GP1   VCC -> 3V3   GND -> GND
TMP117_ADDR = 0x48           # standaard adres (ADD0 aan GND)

# WS2812 RGB-LEDs (CJMCU-2812B-1, 12 stuks): kleur = kantoortemperatuur.
#   LED DIN -> GP2   VCC -> 3V3   GND -> GND
LED_PIN = 2
LED_COUNT = 12               # aantal LEDs in de keten
LED_BRIGHTNESS = 25          # 0-255; iets gedimd (en zuiniger bij 10 LEDs)
TEMP_GOOD_LOW = 21.0         # onder deze temp -> richting blauw (te koud)
TEMP_GOOD_HIGH = 23.0        # boven deze temp -> richting rood (te warm)
TEMP_LED_SPAN = 1.0          # graden buiten de band voor vol blauw/rood

# Kerst-modus: vallende sterren op de OLED + subtiele witte twinkel op de LEDs.
XMAS = True                  # False -> oude statische weergave (1 refresh/s)
STAR_COUNT = 10              # aantal sterren tegelijk op het scherm
FRAME_MS = 80                # animatie-frametijd (~12 fps)
SPARKLE_CHANCE = 35          # % kans per frame op een nieuwe witte twinkel
SPARKLE_WHITE = 18           # max extra wit per kanaal (0-255); subtiel houden
# ============================================================

DHT20 = 0x38                 # DHT20/AHT20: vocht (+ temp als CSV-backup)
TMP117_TEMP_REG = 0x00       # temperatuur-resultaatregister
TMP117_LSB = 0.0078125       # °C per LSB (7.8125 m°C)
OLED_LINE_H = 12             # px per tekstregel (8px glyph + 4px ruimte)
SPARK_W = 128                # sparkline breed = schermbreedte = 128 s historie
SPARK_H = 28                 # hoogte van de sparkline-band onderaan
SPARK_Y0 = 128 - SPARK_H     # bovenrand van de band (y)


i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)
oled = SH1107G(i2c)          # Grove OLED 1.12" v2 (SH1107G) op adres 0x3C
led = neopixel.NeoPixel(Pin(LED_PIN), LED_COUNT)    # keten van WS2812B's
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


def draw_sparkline(vals, y0, h, dotted=False):
    # Tekent de reeks (oudste links, nieuwste rechts) in de band [y0, y0+h),
    # auto-geschaald tussen min en max van het venster. dotted=True geeft een
    # gestippelde lijn (humidity, bovenop de doorgetrokken temperatuur). None
    # in de reeks breekt de lijn (bv. een gemiste DHT20-meting).
    pts = [v for v in vals if v is not None]
    if not pts:
        return
    lo = min(pts)
    span = max(pts) - lo
    x_off = SPARK_W - len(vals)                  # rechts uitlijnen
    prev_y = None
    for i in range(len(vals)):
        v = vals[i]
        x = x_off + i
        if v is None:
            prev_y = None                        # onderbreek de lijn
            continue
        if span > 0:
            yy = y0 + (h - 1) - int((v - lo) / span * (h - 1))
        else:
            yy = y0 + (h - 1) // 2               # vlakke lijn -> midden
        if dotted:
            if (x & 1) == 0:                     # om de pixel -> stippellijn
                oled.pixel(x, yy, 1)
        elif prev_y is None:
            oled.pixel(x, yy, 1)
        else:                                    # verbind met vorige punt
            ya = prev_y if prev_y < yy else yy
            oled.vline(x, ya, abs(yy - prev_y) + 1, 1)
        prev_y = yy


# ---------- WS2812 RGB-LED ----------
def led_set(r, g, b):
    for i in range(LED_COUNT):                   # alle LEDs dezelfde kleur
        led[i] = (r, g, b)
    led.write()


def temp_color(t):
    # Kantoorcomfort: groen in de goede band, vervagend naar blauw (te koud)
    # of rood (te warm) naarmate de temperatuur verder buiten de band ligt.
    L = LED_BRIGHTNESS
    if t < TEMP_GOOD_LOW:
        f = (TEMP_GOOD_LOW - t) / TEMP_LED_SPAN
        if f > 1.0:
            f = 1.0
        return (0, int(L * (1 - f)), int(L * f))    # groen -> blauw
    if t > TEMP_GOOD_HIGH:
        f = (t - TEMP_GOOD_HIGH) / TEMP_LED_SPAN
        if f > 1.0:
            f = 1.0
        return (int(L * f), int(L * (1 - f)), 0)    # groen -> rood
    return (0, L, 0)                                # groen: prima


def led_temp(t):
    led_set(*temp_color(t))


def led_spin(color, secs=1.0):
    # Comeet (kop + vervagende staart) die ~1 s over de keten draait; wordt bij
    # elke datalog aangeroepen. Caller herstelt daarna de vaste comfortkleur.
    r, g, b = color
    step_ms = 40
    for s in range(int(secs * 1000 / step_ms)):
        head = s % LED_COUNT
        for i in range(LED_COUNT):
            d = (head - i) % LED_COUNT              # afstand achter de kop
            f = (1.0, 0.35, 0.12)[d] if d < 3 else 0.0
            led[i] = (int(r * f), int(g * f), int(b * f))
        led.write()
        time.sleep_ms(step_ms)


def temp_status(t):
    # Zelfde grenzen als led_temp: tekstlabel dat de LED-kleur weerspiegelt.
    if t < TEMP_GOOD_LOW:
        return "TOO COLD"
    if t > TEMP_GOOD_HIGH:
        return "TOO WARM"
    return "OK"


def led_error_blink():
    for _ in range(3):
        led_set(LED_BRIGHTNESS, 0, 0)
        time.sleep_ms(150)
        led_set(0, 0, 0)
        time.sleep_ms(150)


def _wheel(pos):
    # 0-255 -> regenboogkleur (volle 8-bit waarden)
    if pos < 85:
        return (255 - pos * 3, pos * 3, 0)
    if pos < 170:
        pos -= 85
        return (0, 255 - pos * 3, pos * 3)
    pos -= 170
    return (pos * 3, 0, 255 - pos * 3)


def led_startup():
    # Bewegende regenboog over de hele keten als opstart-effect (~1 s).
    L = LED_BRIGHTNESS
    for j in range(0, 256, 4):
        for i in range(LED_COUNT):
            r, g, b = _wheel((i * 256 // LED_COUNT + j) & 255)
            led[i] = (r * L // 255, g * L // 255, b * L // 255)
        led.write()
        time.sleep_ms(12)
    led_set(0, 0, 0)


# ---------- Kerst: vallende sterren + LED-twinkel ----------
def rnd(n):
    # 0..n-1; alleen getrandbits gebruiken (zit in elke MicroPython-build)
    return random.getrandbits(16) % n


def star_new(anywhere=False):
    # Ster = [x, y, snelheid, soort, fase]. Soort 0 = stip, 1 = plusje,
    # 2 = grote twinkelster. Kleine sterren vallen langzamer (diepte-effect).
    r = rnd(10)
    kind = 0 if r < 5 else (1 if r < 8 else 2)
    y = rnd(128) if anywhere else -3 - rnd(20)  # bij start verspreid, later van boven
    return [rnd(128), y, kind + 1, kind, rnd(8)]


stars = [star_new(anywhere=True) for _ in range(STAR_COUNT)]
sparkle = [0] * LED_COUNT                       # witte twinkel per LED (0-255)


def stars_step():
    for s in stars:
        s[1] += s[2]                            # vallen
        s[4] += 1
        if s[4] % 6 == 0:                       # licht heen-en-weer dwarrelen
            s[0] += rnd(3) - 1
        if s[1] > 130:                          # onderaan eruit -> nieuwe bovenaan
            s[:] = star_new()


def draw_star(x, y, kind, phase):
    p = oled.pixel                              # pixel() buiten beeld wordt genegeerd
    p(x, y, 1)
    if kind == 0:
        return
    p(x - 1, y, 1); p(x + 1, y, 1); p(x, y - 1, 1); p(x, y + 1, 1)
    if kind == 2 and (phase & 4) == 0:          # grote ster twinkelt: lange armen aan/uit
        p(x - 2, y, 1); p(x + 2, y, 1); p(x, y - 2, 1); p(x, y + 2, 1)
        p(x - 1, y - 1, 1); p(x + 1, y - 1, 1); p(x - 1, y + 1, 1); p(x + 1, y + 1, 1)


def led_frame(base):
    # Comfortkleur als basis met af en toe een zachte witte twinkel op een
    # willekeurige LED, die in ~0.4 s weer uitdooft.
    if rnd(100) < SPARKLE_CHANCE:
        sparkle[rnd(LED_COUNT)] = 128 + rnd(128)
    r, g, b = base
    for i in range(LED_COUNT):
        w = sparkle[i] * SPARKLE_WHITE // 255
        led[i] = (min(r + w, 255), min(g + w, 255), min(b + w, 255))
        sparkle[i] = sparkle[i] * 3 // 5
    led.write()


def draw_frame(lines):
    # lines = [(tekst, y), ...]. Sterren eerst, dan een zwart vlak achter elke
    # tekstregel zodat de tekst leesbaar blijft, sparklines er bovenop.
    oled.fill(0)
    if XMAS:
        for s in stars:
            draw_star(s[0], s[1], s[3], s[4])
    for txt, y in lines:
        oled.fill_rect(0, y - 1, len(txt) * 8 + 1, 10, 0)
        oled.text(txt, 0, y, 1)
    draw_sparkline(samples, SPARK_Y0, SPARK_H)               # temp: doorgetrokken
    draw_sparkline(hum_samples, SPARK_Y0, SPARK_H, dotted=True)  # vocht: gestippeld
    oled.update()


def animate(lines, base, start_ms):
    # Vult de rest van de meet-tik (SAMPLE_INTERVAL_S sinds start_ms) met
    # animatieframes. Minstens 1 frame, zodat het scherm altijd ververst.
    budget = SAMPLE_INTERVAL_S * 1000
    while True:
        f0 = time.ticks_ms()
        if XMAS:
            stars_step()
        draw_frame(lines)
        if XMAS:
            led_frame(base)
        else:
            led_set(*base)
        left = budget - time.ticks_diff(time.ticks_ms(), start_ms)
        if not XMAS:                            # statisch: gewoon de tik uitslapen
            if left > 0:
                time.sleep_ms(left)
            return
        if left <= 0:
            return
        rest = FRAME_MS - time.ticks_diff(time.ticks_ms(), f0)
        if rest > 0:
            time.sleep_ms(min(rest, left))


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
            # temp_C = TMP117 (hoofd); dht20_temp_C = DHT20 als backup.
            f.write("datetime,temp_C,dht20_temp_C\n")


def log_row(ts, t, t_dht):
    with open(LOG_FILE, "a") as f:             # append + close = veilig bij stroomverlies
        dht = "" if t_dht is None else "{:.4f}".format(t_dht)
        f.write("{},{:.4f},{}\n".format(ts, t, dht))


# ---------- start ----------
led_startup()                                   # regenboog-sweep bij het opstarten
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
samples = []                                    # laatste SPARK_W temp-metingen (1/s)
hum_samples = []                                # laatste SPARK_W vocht-metingen (1/s)
day_key = None                                  # (jaar, maand, dag) van huidige dag
t_min = t_max = 0.0                             # dag-min/max (°C), gezet bij 1e meting
t_min_epoch = t_max_epoch = 0                   # tijdstip van dag-min/max
print("Logging naar /{}  (interval {}s). Ctrl+C om te stoppen.".format(LOG_FILE, LOG_INTERVAL_S))

while True:
    tick_start = time.ticks_ms()               # begin van deze meet-tik
    try:
        t = tmp117_read()
    except Exception as e:
        oled_lines("Sensor error", str(e))
        led_error_blink()                      # rood knipperen bij fout
        print("Sensor error:", e)
        time.sleep(SAMPLE_INTERVAL_S)
        continue

    try:
        t_dht, rh = dht20_read()               # DHT20: vocht (+ temp als backup)
    except Exception as e:
        t_dht, rh = None, None                 # DHT-hik mag de temp niet blokkeren
        print("DHT20 error:", e)

    samples.append(t)                          # 1 monster per seconde
    if len(samples) > SPARK_W:                  # ringbuffer: oudste eruit
        samples.pop(0)
    hum_samples.append(rh)                      # None = gemiste meting -> gat in lijn
    if len(hum_samples) > SPARK_W:
        hum_samples.pop(0)

    # Tijdstip van deze meting: live klok (RTC) of de synthetische CSV-tijdlijn
    # (die alleen bij een log-write verspringt, dus minuut-resolutie standalone).
    now_epoch = time.mktime(time.localtime()) if rtc_ok else shown_epoch
    _, _, _, shh, smm, sss, _, _ = time.localtime(now_epoch)

    # Dag-min/max in RAM bijhouden; reset zodra de datum wisselt (of bij 1e meting).
    today = time.localtime(now_epoch)[0:3]
    if today != day_key:
        day_key = today
        t_min = t_max = t
        t_min_epoch = t_max_epoch = now_epoch
    else:
        if t < t_min:
            t_min = t; t_min_epoch = now_epoch
        if t > t_max:
            t_max = t; t_max_epoch = now_epoch
    # Tekst bovenaan, dag-min/max met tijd, sparkline (laatste 128 s) onderaan.
    lmin = time.localtime(t_min_epoch)
    lmax = time.localtime(t_max_epoch)
    hum_txt = "--" if rh is None else "{:.0f}".format(rh)
    lines = [
        ("{:02d}:{:02d}:{:02d} #{:d}".format(shh, smm, sss, count), 0),
        ("{:.2f}C {}%".format(t, hum_txt), 16),               # TMP117 + DHT20-vocht
        (temp_status(t), 32),                                  # zelfde info als de LED-kleur
        ("L {:6.2f} {:02d}:{:02d}".format(t_min, lmin[3], lmin[4]), 48),
        ("H {:6.2f} {:02d}:{:02d}".format(t_max, lmax[3], lmax[4]), 60),
    ]
    base = temp_color(t)                       # LED-kleur volgt de temperatuur
    draw_frame(lines)                          # direct verversen, ook voor een datalog
    led_set(*base)

    if log_now or time.ticks_diff(time.ticks_ms(), last_log) >= LOG_INTERVAL_S * 1000:
        ts = format_ts(next_epoch)
        try:
            log_row(ts, t, t_dht)
            count += 1
            last_log = time.ticks_ms()
            shown_epoch = next_epoch           # scherm toont de zojuist gelogde tijd
            next_epoch += LOG_INTERVAL_S       # tijdlijn een interval vooruit
            log_now = False
            dht_s = "--" if t_dht is None else "{:.2f}".format(t_dht)
            rh_s = "--" if rh is None else "{:.1f}".format(rh)
            print("{}  {:.3f}C  dht {}C  rh {}%".format(ts, t, dht_s, rh_s))
            led_spin(base)                     # korte 'spin' bij elke datalog
            led_set(*base)                     # daarna terug naar comfortkleur
        except Exception as e:
            print("Write error:", e)

    animate(lines, base, tick_start)           # sterren + twinkel tot de volgende tik