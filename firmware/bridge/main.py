"""Прошивка приёмника (Pico №2, MicroPython): мост USB ↔ RS-485 для стола.

Компьютер видит Pico как COM-порт и шлёт в него кадры Modbus. Мост передаёт их в линию
RS-485 (переключая DE/RE) и возвращает ответы узлов обратно в USB. В здании вместо этого
стоят готовые адаптеры CDEBYTE, программа на компьютере та же.

Пины такие же, как на узле: UART0 TX GP0 → DI, RX GP1 ← RO, DE+RE — GP2.

Ctrl-C из USB отключён (в кадрах Modbus бывает байт 0x03). Чтобы попасть в REPL
(залить новую версию через mpremote), нажми и держи кнопку BOOTSEL ~1 с — мост остановится.
"""

import select
import sys
import time

import micropython
import rp2
from machine import UART, Pin

BAUDRATE = 19200
FRAME_GAP_US = 1500  # пауза в потоке из USB — кадр собран, отправляем в линию
MAX_FRAME = 256
BLINK_MS = 1000

uart = UART(0, BAUDRATE, bits=8, parity=None, stop=1, tx=Pin(0), rx=Pin(1), timeout=0)
direction = Pin(2, Pin.OUT, value=0)  # 0 — приём, 1 — передача
led = Pin("LED", Pin.OUT)
usb_in = sys.stdin.buffer
usb_out = sys.stdout.buffer


def send_to_line(frame):
    direction.value(1)
    uart.write(frame)
    while not uart.txdone():
        pass
    time.sleep_us(200)
    direction.value(0)
    led.toggle()


def run():
    poller = select.poll()
    poller.register(sys.stdin, select.POLLIN)
    buffer = bytearray()
    last_usb_us = time.ticks_us()
    last_blink = time.ticks_ms()

    while not rp2.bootsel_button():
        while poller.poll(0) and len(buffer) < MAX_FRAME:
            buffer.extend(usb_in.read(1))
            last_usb_us = time.ticks_us()
        if buffer and time.ticks_diff(time.ticks_us(), last_usb_us) > FRAME_GAP_US:
            send_to_line(bytes(buffer))
            buffer = bytearray()

        waiting = uart.any()
        if waiting:
            usb_out.write(uart.read(waiting))

        now = time.ticks_ms()
        if time.ticks_diff(now, last_blink) >= BLINK_MS:
            last_blink = now
            led.toggle()


micropython.kbd_intr(-1)
try:
    run()
finally:
    micropython.kbd_intr(3)  # вернуть Ctrl-C для REPL
    led.value(1)
