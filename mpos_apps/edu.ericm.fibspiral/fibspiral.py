"""Fibonacci spiral for MicroPythonOS on the FNK0104N.

Draws 1 to 10 Fibonacci squares (sides 1, 1, 2, 3, 5, 8, ...) and the spiral of
quarter circles through them. A slider sets the number of squares; the drawing is
scaled to fill the area above the slider each time.

The squares are added around the growing rectangle in the order bottom, right, top,
left, repeating. Each square's quarter circle is centered on the corner of the
square that touches the rectangle it was added to, so each arc starts where the
previous one ended. Squares are plain lv.obj boxes and the arcs are lv.arc widgets
with only the background arc showing; nothing is redrawn except when the slider moves.
"""
import lvgl as lv
from mpos import Activity

SCREEN_W = 480
SCREEN_H = 320
AREA_X = 10          # drawing area, below the top bar and above the slider row
AREA_Y = 36
AREA_W = 460
AREA_H = 216

MAX_SQUARES = 10
DEFAULT_SQUARES = 7
ARC_WIDTH = 3
LABEL_MIN_PX = 20    # only number squares big enough to hold the text

BG = 0x101418
EDGE = 0xE8EDF2
ARC = 0xF97362
FILLS = (0x1E3A5F, 0x23524A, 0x4A3A6B, 0x5C4508, 0x5A2C26,
         0x1E3A5F, 0x23524A, 0x4A3A6B, 0x5C4508, 0x5A2C26)

# per direction (bottom, right, top, left): arc center corner of the new square
# as (use right edge?, use bottom edge?) and the arc's angles (0 = 3 o'clock,
# clockwise, since screen y points down)
CORNERS = ((True, False), (False, False), (False, True), (True, True))
ANGLES = ((90, 180), (0, 90), (270, 360), (180, 270))


def fib_layout(n):
    """Return [(x, y, size, direction)] in unit coordinates, plus the bounding box."""
    squares = []
    a, b = 1, 1
    x0 = y0 = 0
    x1 = y1 = 1
    for i in range(n):
        s = a
        d = i % 4
        if i == 0:
            x, y = 0, 0
        elif d == 0:            # bottom
            x, y = x0, y1
            y1 += s
        elif d == 1:            # right
            x, y = x1, y0
            x1 += s
        elif d == 2:            # top
            x, y = x0, y0 - s
            y0 -= s
        else:                   # left
            x, y = x0 - s, y0
            x0 -= s
        squares.append((x, y, s, d))
        a, b = b, a + b
    return squares, (x0, y0, x1, y1)


class FibSpiral(Activity):

    def onCreate(self):
        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(BG), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self.area = lv.obj(screen)
        self.area.set_pos(AREA_X, AREA_Y)
        self.area.set_size(AREA_W, AREA_H)
        self.area.set_style_bg_opa(0, 0)
        self.area.set_style_border_width(0, 0)
        self.area.set_style_pad_all(0, 0)
        self.area.set_style_radius(0, 0)
        self.area.remove_flag(lv.obj.FLAG.SCROLLABLE)
        self.area.remove_flag(lv.obj.FLAG.CLICKABLE)

        self.count = lv.label(screen)
        self.count.set_style_text_color(lv.color_hex(EDGE), 0)
        self.count.align(lv.ALIGN.BOTTOM_LEFT, 16, -22)

        self.slider = lv.slider(screen)
        self.slider.set_range(1, MAX_SQUARES)
        self.slider.set_value(DEFAULT_SQUARES, False)
        self.slider.set_size(300, 16)
        self.slider.align(lv.ALIGN.BOTTOM_RIGHT, -30, -26)
        self.slider.add_event_cb(self._on_slider, lv.EVENT.VALUE_CHANGED, None)

        self.shown = 0
        self._draw(DEFAULT_SQUARES)
        self.setContentView(screen)

    def _on_slider(self, event):
        n = self.slider.get_value()
        if n != self.shown:
            self._draw(n)

    def _draw(self, n):
        self.shown = n
        self.count.set_text('Squares: %d' % n)
        self.area.clean()

        squares, (bx0, by0, bx1, by1) = fib_layout(n)
        scale = min(AREA_W / (bx1 - bx0), AREA_H / (by1 - by0))
        ox = (AREA_W - (bx1 - bx0) * scale) / 2 - bx0 * scale
        oy = (AREA_H - (by1 - by0) * scale) / 2 - by0 * scale

        def px(v):
            return int(ox + v * scale + 0.5)

        def py(v):
            return int(oy + v * scale + 0.5)

        for i, (x, y, s, d) in enumerate(squares):
            left, top = px(x), py(y)
            w, h = px(x + s) - left, py(y + s) - top
            box = lv.obj(self.area)
            box.set_pos(left, top)
            box.set_size(w, h)
            box.set_style_radius(0, 0)
            box.set_style_pad_all(0, 0)
            box.set_style_bg_color(lv.color_hex(FILLS[i]), 0)
            box.set_style_border_color(lv.color_hex(EDGE), 0)
            box.set_style_border_width(1, 0)
            box.remove_flag(lv.obj.FLAG.SCROLLABLE)
            box.remove_flag(lv.obj.FLAG.CLICKABLE)
            if min(w, h) >= LABEL_MIN_PX:
                label = lv.label(box)
                label.set_text(str(s))
                label.set_style_text_color(lv.color_hex(EDGE), 0)
                label.center()

        for x, y, s, d in squares:
            use_right, use_bottom = CORNERS[d]
            cx = x + s if use_right else x
            cy = y + s if use_bottom else y
            r = s * scale
            # LVGL strokes an arc inward from the widget's edge, so grow the widget
            # by half the stroke to center the line on radius r
            size = int(2 * r + ARC_WIDTH + 0.5)
            arc = lv.arc(self.area)
            arc.set_size(size, size)
            arc.set_pos(px(cx) - size // 2, py(cy) - size // 2)
            arc.set_style_pad_all(0, 0)
            arc.set_style_bg_opa(0, 0)
            arc.set_style_arc_width(ARC_WIDTH, lv.PART.MAIN)
            arc.set_style_arc_color(lv.color_hex(ARC), lv.PART.MAIN)
            arc.set_style_arc_rounded(True, lv.PART.MAIN)
            arc.set_style_arc_opa(0, lv.PART.INDICATOR)
            arc.set_style_bg_opa(0, lv.PART.KNOB)
            arc.set_style_pad_all(0, lv.PART.KNOB)
            arc.set_rotation(0)
            start, end = ANGLES[d]
            arc.set_bg_angles(start, end)
            arc.set_range(0, 100)
            arc.set_value(0)
            arc.remove_flag(lv.obj.FLAG.CLICKABLE)
            arc.remove_flag(lv.obj.FLAG.SCROLLABLE)
