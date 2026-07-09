from machine import Pin
print(Pin(0, Pin.IN, Pin.PULL_UP).value(), Pin(1, Pin.IN, Pin.PULL_UP).value())