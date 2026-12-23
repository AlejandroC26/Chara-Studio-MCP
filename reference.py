"""Medidas de la escena en términos de la imagen, para contrastarla con una referencia."""

import io
import math

from PIL import Image, ImageDraw

import looks
from looks import add, dot

CLOSED = {1, 3}  # números de EYES con los ojos cerrados
SIDE = {"L": "izquierda", "R": "derecha"}  # suyas, no de la imagen


def toward(value: float, small: float, plus: str, minus: str) -> str:
    return "" if abs(value) < small else f"{plus if value > 0 else minus} {abs(value):.0f}°"


def axes(camera: dict): return looks.axes(*camera["rotation"][:2])


def gaze(c: dict, camera: dict) -> dict:
    r, u, f = axes(camera)
    ahead, up = c["forward"], c["up"]
    turn = math.degrees(math.atan2(dot(ahead, r), -dot(ahead, f)))
    nod = math.degrees(math.asin(max(-1, min(1, dot(ahead, u)))))
    roll = math.degrees(math.atan2(dot(up, r), dot(up, u)))
    face = [t for t in (toward(turn, 6, "a la derecha", "a la izquierda"), toward(nod, 6, "arriba", "abajo")) if t]
    angle = c.get("eyes_angle")
    eyes = "cerrados" if c["eyes"] in CLOSED else "siguen a la cara" if angle is None else "a cámara" if angle < 6 else f"a {angle:.0f}° de la cámara"
    return {"face": ", ".join(face) or "de frente", "tilt": toward(roll, 3, "hacia la derecha", "hacia la izquierda") or "recta", "eyes": eyes}


def cast(chars: list[dict], camera: dict) -> list[dict]:
    r, u, _ = axes(camera)
    spot = lambda p: [round(p[0], 2), round(1 - p[1], 2)]
    out = []
    for c in sorted((c for c in chars if c["view"]["face"][2] > 0), key=lambda c: c["view"]["face"][0]):
        v, w = c["view"], c["world"]
        spine = add(w["chest"], w["hips"], -1)
        lean = math.degrees(math.atan2(dot(spine, r), dot(spine, u)))
        legs = {}
        for s, name in SIDE.items():
            legs[f"rodilla_{name}"], legs[f"pie_{name}"] = spot(v["knee_" + s]), spot(v["foot_" + s])
        out.append({"id": c["id"], "face_at": spot(v["face"]), **gaze(c, camera),
                    "torso": toward(lean, 4, "inclinado a la derecha", "inclinado a la izquierda") or "recto",
                    "mano_izquierda": spot(v["hand_L"]), "mano_derecha": spot(v["hand_R"]), **legs,
                    "rodilla_mas_alta": SIDE["L" if w["knee_L"][1] > w["knee_R"][1] else "R"]
                    if abs(w["knee_L"][1] - w["knee_R"][1]) > .04 else "iguales"})
    return out


def shift(view: list, x: float, y: float | None, camera: dict, aspect: float) -> list:
    """Cuánto mover en el mundo un punto visto en view para que caiga en x, y (0 a 1, y hacia abajo)."""
    r, u, f = axes(camera)
    tall = 2 * view[2] * math.tan(math.radians(camera["fov"]) / 2)
    side = (x - view[0]) * tall * aspect
    if y is None: return [v * side for v in r]
    rise = (1 - y - view[1]) * tall
    return [a * side + b * rise for a, b in zip(r, u)]


def sheet(images: list, focus: list) -> bytes:
    """Una o dos imágenes con la misma zona y cuadrícula; apiladas si son anchas, en fila si son altas."""
    x0, y0, x1, y1 = focus
    step = .1 if max(x1 - x0, y1 - y0) > .4 else .05
    cells = []
    for name, img in zip(("REFERENCIA", "ESCENA") if len(images) > 1 else ("ESCENA",), images):
        w, h = img.size
        cut = img.crop((round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h)))
        k = min(1280 / cut.width, 900 / cut.height)
        cut = cut.resize((max(1, round(cut.width * k)), max(1, round(cut.height * k))), Image.LANCZOS)
        if cells: cut = cut.resize(cells[0].size, Image.LANCZOS)
        draw = ImageDraw.Draw(cut, "RGBA")
        for i in range(1, round(1 / step)):
            t = i * step
            if x0 < t < x1:
                x = (t - x0) / (x1 - x0) * cut.width
                draw.line((x, 0, x, cut.height), fill=(255, 255, 255, 110))
                draw.text((x + 2, 1), f"{t:.2g}", fill="yellow", stroke_width=1, stroke_fill="black")
            if y0 < t < y1:
                y = (t - y0) / (y1 - y0) * cut.height
                draw.line((0, y, cut.width, y), fill=(255, 255, 255, 110))
                draw.text((2, y + 1), f"{t:.2g}", fill="yellow", stroke_width=1, stroke_fill="black")
        draw.text((8, cut.height - 16), name, fill="yellow", stroke_width=2, stroke_fill="black")
        cells.append(cut)
    w, h = cells[0].size
    wide = w >= h
    out = Image.new("RGB", (w, h * len(cells) + 6 * (len(cells) - 1)) if wide else (w * len(cells) + 6 * (len(cells) - 1), h))
    for i, c in enumerate(cells):
        out.paste(c, (0, i * (h + 6)) if wide else (i * (w + 6), 0))
    data = io.BytesIO()
    out.save(data, "JPEG", quality=88)
    return data.getvalue()
