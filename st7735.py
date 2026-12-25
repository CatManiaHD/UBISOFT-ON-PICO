# Small ST7735 driver for a 160x128 landscape SPI display.
import time

import framebuf


def rgb(r, g, b):
    # The display wants the high byte first; framebuf stores the low byte first.
    c = (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3
    return (c & 0xFF) << 8 | c >> 8


class ST7735(framebuf.FrameBuffer):
    def __init__(self, spi, cs, dc, rst, madctl=0xA0, x_offset=0, y_offset=0):
        self.width = 160
        self.height = 128
        self.spi, self.cs, self.dc, self.rst = spi, cs, dc, rst
        self.x_offset, self.y_offset = x_offset, y_offset
        self.buffer = bytearray(self.width * self.height * 2)
        super().__init__(self.buffer, self.width, self.height, framebuf.RGB565)
        self.cs(1)
        for level in (1, 0, 1):
            self.rst(level)
            time.sleep_ms(120)
        self.command(0x01)  # software reset
        time.sleep_ms(150)
        self.command(0x11)  # sleep out
        time.sleep_ms(150)
        self.command(0x3A, b"\x05")  # 16-bit colour
        self.command(0x36, bytes([madctl]))  # rotation and colour order
        self.command(0x20)  # inversion off
        self.command(0x13)  # normal mode
        self.fill(0)
        self.show()
        self.command(0x29)  # display on
        time.sleep_ms(100)

    def command(self, code, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([code]))
        if data is not None:
            self.dc(1)
            self.spi.write(data)
        self.cs(1)

    def show(self):
        x, y = self.x_offset, self.y_offset
        self.command(0x2A, bytes([0, x, 0, x + self.width - 1]))
        self.command(0x2B, bytes([0, y, 0, y + self.height - 1]))
        self.command(0x2C, self.buffer)

    def big_text(self, text, x, y, color, scale):
        """Draw the built-in 8x8 font enlarged by scale."""
        w = len(text) * 8
        small = framebuf.FrameBuffer(bytearray(w), w, 8, framebuf.MONO_VLSB)
        small.text(text, 0, 0, 1)
        for sy in range(8):
            for sx in range(w):
                if small.pixel(sx, sy):
                    self.fill_rect(x + sx * scale, y + sy * scale, scale, scale, color)
