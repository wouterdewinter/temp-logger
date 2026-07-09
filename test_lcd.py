from machine import I2C, Pin
from pico_i2c_lcd import I2cLcd
import time

# --- I2C bus: SDA=GP0 (pin 1), SCL=GP1 (pin 2) ---
i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)

# If your scan showed 0x3f instead of 0x27, change this line accordingly!
LCD_ADDR = 0x27
ROWS = 2
COLS = 16

lcd = I2cLcd(i2c, LCD_ADDR, ROWS, COLS)

lcd.clear()
lcd.putstr("Hallo Wouter!")
lcd.move_to(0, 1)          # column 0, second row
lcd.putstr("Display werkt :)")
time.sleep(3)

# Running counter so you can see it's alive
n = 0
while True:
    lcd.clear()
    lcd.putstr("Teller:")
    lcd.move_to(0, 1)
    lcd.putstr(str(n))
    n += 1
    time.sleep(1)
