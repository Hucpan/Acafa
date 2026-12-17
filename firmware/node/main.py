"""Прошивка узла этажа (Pico №1, MicroPython): датчики протечки + Modbus RTU slave по RS-485.

Пины (CLAUDE.md): UART0 TX GP0 → DI, RX GP1 ← RO, DE+RE — GP2.
Датчики: 1 — GP21, 2 — GP22, 3 — GP20, 4 — GP19. Сухо = 1 (подтяжка), вода = 0.
Светодиод на плате: медленно мигает — работает, быстро — есть вода.
"""

import time

import config
import micropython
from machine import UART, WDT, Pin
from modbus_slave import SENSOR_COUNT, NodeState, handle_request

FIRMWARE_VERSION = 1
BAUDRATE = 19200
SENSOR_PINS = (21, 22, 20, 19)
DEBOUNCE_MS = 2000  # состояние датчика должно держаться 2 с
SAMPLE_INTERVAL_MS = 20
FRAME_GAP_US = 3000  # тишина дольше 3,5 символа (≈2 мс на 19200) — кадр закончился
MAX_FRAME = 64
BLINK_OK_MS = 1000
BLINK_LEAK_MS = 150
WATCHDOG_TIMEOUT_MS = 8000

micropython.alloc_emergency_exception_buf(100)

uart = UART(0, BAUDRATE, bits=8, parity=None, stop=1, tx=Pin(0), rx=Pin(1), timeout=0)
direction = Pin(2, Pin.OUT, value=0)  # 0 — приём, 1 — передача
SENSOR_PULL = Pin.PULL_UP if config.PULL_UP else None  # None — подтяжка снаружи (1 МОм)
sensor_inputs = [Pin(number, Pin.IN, SENSOR_PULL) for number in SENSOR_PINS]
led = Pin("LED", Pin.OUT)

state = NodeState(FIRMWARE_VERSION, config.SENSOR_MASK)


class Debouncer:
    """Новое состояние принимается, только если продержалось DEBOUNCE_MS."""

    def __init__(self, value):
        self.stable = value
        self.candidate = value
        self.since = time.ticks_ms()

    def update(self, value, now):
        if value != self.candidate:
            self.candidate = value
            self.since = now
        elif value != self.stable and time.ticks_diff(now, self.since) >= DEBOUNCE_MS:
            self.stable = value
        return self.stable


def read_leaks(debouncers, now):
    leaks = []
    for index in range(SENSOR_COUNT):
        connected = config.SENSOR_MASK & (1 << index)
        wet = sensor_inputs[index].value() == 0
        leaks.append(1 if connected and debouncers[index].update(wet, now) else 0)
    return leaks


def send(frame):
    direction.value(1)
    uart.write(frame)
    while not uart.txdone():  # ждём, пока последний бит уйдёт в линию
        pass
    time.sleep_us(200)
    direction.value(0)


def main():
    watchdog = WDT(timeout=WATCHDOG_TIMEOUT_MS) if config.WATCHDOG else None
    debouncers = [Debouncer(False) for _ in range(SENSOR_COUNT)]
    last_sample = last_blink = last_second = time.ticks_ms()
    buffer = bytearray()
    last_byte_us = time.ticks_us()

    while True:
        waiting = uart.any()
        if waiting:
            buffer.extend(uart.read(waiting))
            last_byte_us = time.ticks_us()
            if len(buffer) > MAX_FRAME:
                buffer = bytearray()
        elif buffer and time.ticks_diff(time.ticks_us(), last_byte_us) > FRAME_GAP_US:
            reply = handle_request(bytes(buffer), config.ADDRESS, state)
            buffer = bytearray()
            if reply:
                send(reply)

        now = time.ticks_ms()
        if time.ticks_diff(now, last_sample) >= SAMPLE_INTERVAL_MS:
            last_sample = now
            state.leaks = read_leaks(debouncers, now)
        # счётчик секунд считаем шагами: ticks_ms идёт по кругу, разница от старта сломалась бы через ~6 суток
        if time.ticks_diff(now, last_second) >= 1000:
            last_second = time.ticks_add(last_second, 1000)
            state.uptime_s = (state.uptime_s + 1) & 0xFFFF

        blink = BLINK_LEAK_MS if any(state.leaks) else BLINK_OK_MS
        if time.ticks_diff(now, last_blink) >= blink:
            last_blink = now
            led.toggle()
        if watchdog:
            watchdog.feed()


main()
