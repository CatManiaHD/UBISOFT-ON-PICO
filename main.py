# Ubisoft share price (Euronext Paris, EUR) on a Raspberry Pi Pico 2 W.
# Shows on a Joy-it RB-TFT1.8 (160x128, ST7735R, SPI), and prints to the console.
# Needs MicroPython for the Pico 2 W, plus secrets.py, st7735.py and lettering.py
# on the board.
import gc
import math
import random
import time

import framebuf
import network
import requests
from machine import SPI, Pin

import lettering
import secrets
from st7735 import ST7735, rgb

SYMBOL = "UBI.PA"
REFRESH_SECONDS = 60
MAX_WAIT_SECONDS = 900

# What the line and the percentage cover: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y or 5y.
PERIOD = "1y"
INTERVALS = {
    "1d": "5m",
    "5d": "30m",
    "1mo": "1d",
    "3mo": "1d",
    "6mo": "1d",
    "1y": "1wk",
    "2y": "1wk",
    "5y": "1mo",
}
HISTORY_SECONDS = 3600  # the long line changes slowly, so fetch it hourly

# Stars or fire: compare the price with this many minutes earlier.
MOOD_MINUTES = 10

HEADERS = {"User-Agent": "Mozilla/5.0"}

# Display settings for the Joy-it RB-TFT1.8. Change them if the picture looks wrong:
#   red and blue swapped: 0xA8     upside down: 0x60 (or 0x68 if also swapped)
#   noisy lines at the edges: try X_OFFSET 1 and Y_OFFSET 2
MADCTL = 0xA0
X_OFFSET = 0
Y_OFFSET = 0

BLACK = rgb(0, 0, 0)
WHITE = rgb(255, 255, 255)
GREEN = rgb(0, 230, 70)
RED = rgb(255, 30, 40)
CLEAR = 1  # stands for "leave the background alone" when drawing letters

# The price line stays between these rows, below the text.
CHART_TOP = 60
CHART_BOTTOM = 121


def make_display():
    spi = SPI(0, baudrate=10_000_000, sck=Pin(18), mosi=Pin(19), miso=None)
    return ST7735(
        spi,
        cs=Pin(17, Pin.OUT),
        dc=Pin(20, Pin.OUT),
        rst=Pin(21, Pin.OUT),
        madctl=MADCTL,
        x_offset=X_OFFSET,
        y_offset=Y_OFFSET,
    )


def connect_wifi(wlan):
    if wlan.isconnected():
        return
    print("Connecting to Wi-Fi...")
    wlan.active(True)
    wlan.disconnect()
    wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
    for _ in range(30):
        if wlan.isconnected():
            print("Connected:", wlan.ifconfig()[0])
            return
        time.sleep(1)
    raise OSError("Wi-Fi: check secrets")


def fetch_chart(period, interval):
    """Return Yahoo's summary and a list of (start time, closing price)."""
    gc.collect()
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s"
    response = requests.get(
        url % (SYMBOL, period, interval), headers=HEADERS, timeout=15
    )
    try:
        if response.status_code != 200:
            raise OSError("Yahoo error %d" % response.status_code)
        result = response.json()["chart"]["result"][0]
    finally:
        response.close()
    times = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    # Yahoo leaves gaps (None) where nothing traded.
    return result["meta"], [(t, c) for t, c in zip(times, closes) if c is not None]


def recent_move(meta, bars):
    """Price change over the last MOOD_MINUTES of trading.

    Counts back from the last trade, so it still works while the market is
    closed. Early in the day it compares with the previous day's close.
    """
    # A 5-minute bar's closing price is from the end of the bar.
    cutoff = meta["regularMarketTime"] - MOOD_MINUTES * 60 - 300
    earlier = meta["chartPreviousClose"]
    for start, close in bars:
        if start <= cutoff:
            earlier = close
    # Rounded because Yahoo's bars carry tiny float errors.
    return round(meta["regularMarketPrice"] - earlier, 3)


def draw_stars(lcd):
    for y in range(0, 128, 4):
        lcd.fill_rect(0, y, 160, 4, rgb(40 + y // 2, 8 + y // 8, 90 + y // 2))
    random.seed(7)  # same sky every time
    for _ in range(70):
        level = random.randint(130, 255)
        lcd.pixel(random.randint(0, 159), random.randint(0, 127), rgb(level, level, 255))
    for _ in range(9):
        x, y = random.randint(6, 153), random.randint(6, 121)
        lcd.hline(x - 3, y, 7, rgb(200, 160, 255))
        lcd.vline(x, y - 3, 7, rgb(200, 160, 255))
        lcd.fill_rect(x - 1, y - 1, 3, 3, WHITE)


def draw_fire(lcd):
    for y in range(0, 128, 4):
        lcd.fill_rect(0, y, 160, 4, rgb(24 + y, y // 8, 0))
    layers = (
        (76, 0.0, rgb(190, 20, 0)),
        (54, 1.7, rgb(245, 85, 0)),
        (32, 3.1, rgb(255, 170, 0)),
        (15, 4.4, rgb(255, 230, 90)),
    )
    for height, shift, color in layers:
        for x in range(160):
            # Sharp tongues: |sin| dips to a point, so 1 - |sin| makes spikes.
            tall = 1 - abs(math.sin(x * 0.115 + shift))
            small = 1 - abs(math.sin(x * 0.27 + shift * 2))
            h = int(height * (0.35 + 0.45 * tall + 0.2 * small))
            lcd.vline(x, 128 - h, h, color)


def text_width(text):
    return sum(lettering.GLYPHS[c][0] + 1 for c in text) - 1


def draw_text(lcd, text, x, y):
    """White Impact-style letters with a black outline."""
    outline = framebuf.FrameBuffer(bytearray(8), 4, 1, framebuf.RGB565)
    letters = framebuf.FrameBuffer(bytearray(8), 4, 1, framebuf.RGB565)
    for i, level in enumerate((None, 90, 180, 255)):
        outline.pixel(i, 0, CLEAR if level is None else BLACK)
        letters.pixel(i, 0, CLEAR if level is None else rgb(level, level, level))
    passes = [(dx, dy, outline) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    passes.append((0, 0, letters))
    for dx, dy, palette in passes:
        left = x
        for c in text:
            width, pixels = lettering.GLYPHS[c]
            glyph = framebuf.FrameBuffer(
                bytearray(pixels), width, lettering.HEIGHT, framebuf.GS2_HMSB
            )
            lcd.blit(glyph, left + dx, y + dy, CLEAR, palette)
            left += width + 1


def draw_line(lcd, prices):
    low, high = min(prices), max(prices)
    spread = (high - low) or 1
    last = len(prices) - 1
    points = [
        (
            i * 159 // last,
            CHART_BOTTOM - round((p - low) / spread * (CHART_BOTTOM - CHART_TOP)),
        )
        for i, p in enumerate(prices)
    ]
    # Black, then white, then colour, each thinner, so red shows up on the fire.
    for radius, outline in ((3, BLACK), (2, WHITE), (1, None)):
        for i in range(last):
            x1, y1 = points[i]
            x2, y2 = points[i + 1]
            color = outline
            if color is None:
                color = GREEN if prices[i + 1] >= prices[i] else RED
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    lcd.line(x1 + dx, y1 + dy, x2 + dx, y2 + dy, color)


def show_quote(lcd, price, history, rising):
    start = history[0]
    # One decimal from €10 up, so the price never runs into the name.
    price_text = ("€%.2f" if price < 9.995 else "€%.1f") % price
    percent_text = "%+.1f%%" % ((price - start) / start * 100)
    print("UBI", price_text, percent_text, "over", PERIOD, "stars" if rising else "fire")

    if rising:
        draw_stars(lcd)
    else:
        draw_fire(lcd)
    draw_line(lcd, history[:-1] + [price])
    draw_text(lcd, "UBISOFT", 5, 5)
    draw_text(lcd, price_text, 155 - text_width(price_text), 5)
    draw_text(lcd, percent_text, 145 - text_width(percent_text), 32)
    lcd.show()


def show_status(lcd, message):
    """Show a message along the bottom, keeping the last price visible."""
    print(message)
    lcd.fill_rect(0, 117, 160, 11, BLACK)
    lcd.text(message[:20], 0, 119, WHITE)
    lcd.show()


def main():
    lcd = make_display()
    show_status(lcd, "Starting...")
    wlan = network.WLAN(network.STA_IF)
    wait = REFRESH_SECONDS
    history = None
    history_time = 0
    rising = True
    while True:
        try:
            connect_wifi(wlan)
            age = time.ticks_diff(time.ticks_ms(), history_time)
            if history is None or age > HISTORY_SECONDS * 1000:
                meta, bars = fetch_chart(PERIOD, INTERVALS[PERIOD])
                history = [meta["chartPreviousClose"]] + [c for _, c in bars]
                history_time = time.ticks_ms()
            meta, bars = fetch_chart("1d", "5m")
            move = recent_move(meta, bars)
            if move:  # no move keeps the current background
                rising = move > 0
            show_quote(lcd, meta["regularMarketPrice"], history, rising)
            wait = REFRESH_SECONDS
        except Exception as error:
            # Back off so a rate limit is not made worse.
            wait = min(wait * 2, MAX_WAIT_SECONDS)
            show_status(lcd, str(error) or type(error).__name__)
        time.sleep(wait)


main()
