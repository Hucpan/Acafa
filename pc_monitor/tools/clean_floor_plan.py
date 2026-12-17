"""Очистка плана этажа (assets/floor_plan.webp → floor_plan_clean.png): убрать пометки, надписи, номера лифтов, стрелки.

После этого картинку обрезали по зданию (поля 12 px), а координаты датчиков в конфигах пересчитали.
Запуск: python tools/clean_floor_plan.py assets/floor_plan.webp out.png
"""

import sys

from PIL import Image, ImageDraw

src, dst = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("RGB")
w, h = im.size
WHITE = (255, 255, 255)
ELEVATOR_GRAY = (217, 217, 217)
DARK = 140

# 1. цветное (красные стрелки, цифры, овалы, синий заголовок) и розовые ореолы → белое
px = im.load()
for y in range(h):
    for x in range(w):
        r, g, b = px[x, y]
        if max(r, g, b) - min(r, g, b) > 22 or (r + g + b) / 3 > 212:
            px[x, y] = WHITE

# контуры красных стрелок пользователя (серые линии по краям) — стираем светлое вдоль стрелок
RED_ARROWS = [((235, 155), (442, 302)), ((515, 125), (657, 242)), ((305, 592), (457, 460)), ((688, 632), (672, 510))]
ARROW_HALF_WIDTH = 13
ARROW_KEEP_DARK = 110
for (ax0, ay0), (ax1, ay1) in RED_ARROWS:
    length = max(abs(ax1 - ax0), abs(ay1 - ay0))
    for i in range(length + 1):
        cx = ax0 + (ax1 - ax0) * i / length
        cy = ay0 + (ay1 - ay0) * i / length
        for dx in range(-ARROW_HALF_WIDTH, ARROW_HALF_WIDTH + 1):
            for dy in range(-ARROW_HALF_WIDTH, ARROW_HALF_WIDTH + 1):
                x, y = int(cx + dx), int(cy + dy)
                if 0 <= x < w and 0 <= y < h and sum(px[x, y]) / 3 > ARROW_KEEP_DARK:
                    px[x, y] = WHITE

original = im.copy()
opx = original.load()
draw = ImageDraw.Draw(im)

# 2. надписи и легенды
TEXT_BOXES = [
    (0, 0, w, 48),  # заголовок
    (885, 0, w, 82),  # стрелка «север»
    (0, 45, 222, 292),  # легенда слева
    (0, 296, 86, 352),  # «1 — лифт»
    (476, 150, 722, 189),  # «пожарные двери — западный коридор»
    (522, 558, 668, 592),  # «пожарные шкафы»
    (262, 581, 494, 617),  # «пожарные двери — восточный коридор»
    (52, 678, 322, 762),  # легенда лифтов слева внизу
    (222, 684, 806, h),  # легенда лифтов внизу
    (348, 583, 374, 612),  # остатки стрелок
    (458, 562, 497, 594),
    (556, 540, 588, 572),
]

# 3. номера лифтов — закрасить внутреннюю часть кабины
ELEVATORS = [
    (260, 330, 296, 360),
    (260, 368, 296, 400),
    (260, 408, 296, 440),  # 19, 20, 21
    (387, 340, 422, 375),
    (387, 382, 422, 416),  # 14, 13
    (479, 342, 515, 375),
    (479, 384, 515, 416),  # 11, 12
    (632, 267, 666, 300),
    (632, 309, 666, 342),
    (630, 359, 666, 391),  # 8, 7, 6
    (632, 410, 666, 446),
    (632, 456, 666, 487),  # 1, 2
    (727, 267, 762, 300),
    (727, 311, 762, 344),
    (729, 364, 762, 394),  # 9, 10, 5
    (729, 411, 762, 444),
    (729, 455, 762, 487),  # 4, 3
    (786, 367, 821, 396),
    (786, 456, 821, 480),  # 22, 24
    (844, 640, 877, 668),
    (884, 640, 916, 668),  # 17, 18
    (813, 726, 848, 754),
    (854, 726, 892, 754),  # 15, 16
]
for box in ELEVATORS:
    draw.rectangle(box, fill=ELEVATOR_GRAY)
draw.rectangle((790, 412, 818, 440), fill=WHITE)  # 23 — кабина без заливки


def is_dark(x: int, y: int) -> bool:
    return 0 <= x < w and 0 <= y < h and sum(opx[x, y]) / 3 < DARK


def erase_line(start, end, width=5, gap=5):
    """Стереть стрелку, но восстановить стены, которые она пересекает."""
    (x0, y0), (x1, y1) = start, end
    steep = abs(y1 - y0) > abs(x1 - x0) * 1.4
    shallow = abs(x1 - x0) > abs(y1 - y0) * 1.4
    steps = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    half = width // 2
    for i in range(steps + 1):
        cx = round(x0 + (x1 - x0) * i / steps)
        cy = round(y0 + (y1 - y0) * i / steps)
        for dx in range(-half, half + 1):
            for dy in range(-half, half + 1):
                x, y = cx + dx, cy + dy
                if not (0 <= x < w and 0 <= y < h):
                    continue
                wall_h = is_dark(x - gap, y) and is_dark(x + gap, y)
                wall_v = is_dark(x, y - gap) and is_dark(x, y + gap)
                keep = (wall_h if steep else False) or (wall_v if shallow else False)
                if not steep and not shallow:
                    keep = wall_h or wall_v
                px[x, y] = opx[x, y] if keep and is_dark(x, y) else WHITE


FIRE_CABINETS = (569, 554)
for target in [(472, 297), (482, 470), (623, 253), (548, 437)]:
    erase_line(FIRE_CABINETS, target, width=7)
for start, end in [((486, 596), (430, 532)), ((488, 596), (489, 532))]:  # восточные двери
    erase_line(start, end, width=7)
for start, end in [((647, 186), (580, 243)), ((647, 186), (649, 237))]:  # западные двери
    erase_line(start, end, width=7)
erase_line((697, 264), (697, 480), width=11)  # двойная стрелка в лифтовом холле
erase_line((447, 276), (447, 468), width=9)  # стрелка в коридоре 12
draw.rectangle((434, 339, 452, 353), fill=WHITE)  # наконечник стрелки
draw.line((433, 339, 467, 339), fill=(40, 40, 40))  # вернуть стенку
draw.line((433, 416, 467, 416), fill=(40, 40, 40))


def erase_text(box):
    """Стереть тёмные компоненты, целиком лежащие внутри box (буквы), стены — оставить."""
    bx0, by0, bx1, by1 = box
    seen = set()
    for sy in range(by0, min(by1, h)):
        for sx in range(bx0, min(bx1, w)):
            if (sx, sy) in seen or sum(px[sx, sy]) / 3 >= DARK:
                continue
            stack, comp, inside = [(sx, sy)], [], True
            seen.add((sx, sy))
            while stack:
                x, y = stack.pop()
                comp.append((x, y))
                if not (bx0 <= x < bx1 and by0 <= y < by1):
                    inside = False
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen and sum(px[nx, ny]) / 3 < DARK:
                            seen.add((nx, ny))
                            stack.append((nx, ny))
            if inside:
                for x, y in comp:
                    px[x, y] = WHITE


for text_box in TEXT_BOXES:
    erase_text(text_box)
# серые полутона вокруг стёртых букв
for x0, y0, x1, y1 in TEXT_BOXES:
    for y in range(y0, min(y1, h)):
        for x in range(x0, min(x1, w)):
            if sum(px[x, y]) / 3 >= DARK:
                px[x, y] = WHITE

# верхняя часть дуги фасада была под легендой и стрелкой — зеркалим нижнюю (ось симметрии y=380)
from PIL import ImageChops, ImageOps  # noqa: E402

AXIS_Y = 380
for x0, x1, ty0, ty1 in [(60, 245, 128, 261), (60, 212, 261, 286)]:
    source = im.crop((x0, 2 * AXIS_Y - ty1, x1, 2 * AXIS_Y - ty0))
    target = im.crop((x0, ty0, x1, ty1))
    im.paste(ImageChops.darker(target, ImageOps.flip(source)), (x0, ty0))

# заливку кабин повторяем в конце: стирание стрелок могло её задеть
draw = ImageDraw.Draw(im)
for box in ELEVATORS:
    draw.rectangle(box, fill=ELEVATOR_GRAY)

im.save(dst, lossless=True) if dst.endswith(".webp") else im.save(dst)
