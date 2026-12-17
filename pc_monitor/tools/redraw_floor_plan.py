"""Чистовая перерисовка плана этажа: floor_plan_clean.png → floor_plan_neat.png.

Что делает:
1. Превращает размытый скан в чёткие линии одного цвета (увеличение + порог), убирает мелкий мусор.
2. Дорисовывает стены, которые были стёрты под стрелками и надписями (список REPAIRS).
3. Рисует лифты аккуратными скруглёнными прямоугольниками с номерами 1–24.

Координаты везде — в пикселях floor_plan_clean.png (979×727). Результат в SCALE раз крупнее,
пропорции те же, поэтому координаты датчиков в конфигах (доли 0..1) не меняются.
Нужны numpy и scipy (в программу не входят, только для этого скрипта).
Запуск: python tools/redraw_floor_plan.py assets/floor_plan_clean.png assets/floor_plan_neat.png
"""

import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import ndimage

SCALE = 2  # во сколько раз результат больше исходника
WORK = 4  # внутреннее увеличение для сглаживания
LINE_THRESHOLD = 165  # темнее этого — линия
MIN_SPECK_PIXELS = 60  # пятна меньше (в рабочем масштабе) — мусор
LINE_COLOR = (51, 65, 85)
ELEVATOR_FILL = (226, 232, 240)
ELEVATOR_OUTLINE = (148, 163, 184)
ELEVATOR_TEXT = (30, 41, 59)
GRAY_MIN, GRAY_MAX = 185, 232  # заливка лифтов в скане

# номер лифта → центр на плане (по легенде исходной картинки)
ELEVATOR_NUMBERS = {
    19: (212, 297),
    20: (212, 335),
    21: (212, 373),
    14: (337, 309),
    13: (339, 350),
    11: (432, 309),
    12: (432, 350),
    8: (583, 234),
    7: (583, 274),
    6: (581, 325),
    1: (582, 378),
    2: (583, 421),
    9: (678, 235),
    10: (678, 279),
    5: (680, 330),
    4: (679, 378),
    3: (679, 421),
    22: (738, 331),
    23: (738, 376),
    24: (738, 420),
    17: (795, 604),
    18: (834, 604),
    15: (765, 690),
    16: (807, 690),
}
# лифты, у которых в скане нет серой заливки: (x0, y0, x1, y1)
MISSING_ELEVATORS = {23: (720, 360, 756, 395)}

# остатки букв и мусор, которые стираются целиком: (x0, y0, x1, y1)
ERASE = [(286, 536, 304, 558)]
# куски чужих зданий и пристроек справа и внизу, которые убраны с карты целиком (вместе с лифтами 15–18)
REMOVE_AREAS = [
    (861, 0, 936, 200),  # вертикальные линии справа вверху
    (925, 194, 1000, 412),  # двери и линии справа от дуги фасада
    (908, 196, 932, 230),  # концы линий над дверями справа
    (950, 545, 990, 622),  # скобка справа
    (728, 588, 990, 735),  # пристройка с лифтами 15–18 и лестницей
]
# стёртые куски стен (сверены с оригиналом): отрезки (x0, y0, x1, y1, толщина)
REPAIRS = [
    # верхняя стена ядра и комната 4 — под стрелкой у электрощитовой
    (245, 178, 398, 178, 3),
    (350, 212, 515, 212, 2),
    # верхняя стена у пожарных дверей западного коридора
    (430, 177, 605, 177, 2),
    (488, 178, 488, 205, 2),
    (490, 199, 600, 199, 2),
    (600, 178, 600, 205, 2),
    # нижняя часть ядра — под стрелкой восточного коридора
    (300, 446, 560, 446, 2),
    (300, 479, 560, 479, 2),
    (400, 380, 400, 446, 2),
    (230, 479, 300, 479, 2),
    # двойная перегородка в южной части
    (292, 480, 292, 595, 1),
    (298, 480, 298, 595, 1),
]


def elevator_boxes(gray: np.ndarray) -> dict[int, tuple[int, int, int, int]]:
    """Серые прямоугольники лифтов, подписанные ближайшим номером."""
    labels, _ = ndimage.label((gray > GRAY_MIN) & (gray < GRAY_MAX))
    boxes: dict[int, tuple[int, int, int, int]] = {}
    for index, region in enumerate(ndimage.find_objects(labels), 1):
        if (labels[region] == index).sum() < 300:
            continue
        x0, y0, x1, y1 = region[1].start, region[0].start, region[1].stop, region[0].stop
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        number = min(
            ELEVATOR_NUMBERS, key=lambda n: (ELEVATOR_NUMBERS[n][0] - cx) ** 2 + (ELEVATOR_NUMBERS[n][1] - cy) ** 2
        )
        boxes[number] = (x0, y0, x1, y1)
    boxes.update(MISSING_ELEVATORS)
    return {number: box for number, box in boxes.items() if not _in_removed_area(box)}


def _in_removed_area(box: tuple[int, int, int, int]) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in REMOVE_AREAS)


def line_mask(gray_img: Image.Image, boxes: dict[int, tuple[int, int, int, int]]) -> Image.Image:
    big = gray_img.resize((gray_img.width * WORK, gray_img.height * WORK), Image.Resampling.BICUBIC)
    big = big.filter(ImageFilter.GaussianBlur(1.2))
    mask = np.asarray(big) < LINE_THRESHOLD
    labels, count = ndimage.label(mask)
    sizes = ndimage.sum(mask, labels, range(1, count + 1))
    mask &= np.isin(labels, np.nonzero(sizes >= MIN_SPECK_PIXELS)[0] + 1)
    image = Image.fromarray((mask * 255).astype(np.uint8))
    draw = ImageDraw.Draw(image)
    for x0, y0, x1, y1 in boxes.values():  # внутри лифтов линий нет — там своя отрисовка
        draw.rectangle((x0 * WORK, y0 * WORK, x1 * WORK, y1 * WORK), fill=0)
    for x0, y0, x1, y1 in ERASE + REMOVE_AREAS:
        draw.rectangle((x0 * WORK, y0 * WORK, x1 * WORK, y1 * WORK), fill=0)
    for x0, y0, x1, y1, width in REPAIRS:
        draw.line((x0 * WORK, y0 * WORK, x1 * WORK, y1 * WORK), fill=255, width=width * WORK)
    return image


def main(src: str, dst: str) -> None:
    gray_img = Image.open(src).convert("L")
    boxes = elevator_boxes(np.asarray(gray_img).astype(int))
    mask = line_mask(gray_img, boxes)

    canvas = Image.new("RGB", mask.size, (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("seguisb.ttf", 19 * WORK)
    for number, (x0, y0, x1, y1) in boxes.items():
        box = (x0 * WORK + 3 * WORK, y0 * WORK + 3 * WORK, x1 * WORK - 3 * WORK, y1 * WORK - 3 * WORK)
        draw.rounded_rectangle(box, 5 * WORK, fill=ELEVATOR_FILL, outline=ELEVATOR_OUTLINE, width=WORK)
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        draw.text(center, str(number), font=font, fill=ELEVATOR_TEXT, anchor="mm")
    canvas.paste(Image.new("RGB", mask.size, LINE_COLOR), mask=mask)

    out_size = (gray_img.width * SCALE, gray_img.height * SCALE)
    canvas.resize(out_size, Image.Resampling.LANCZOS).save(dst, optimize=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
