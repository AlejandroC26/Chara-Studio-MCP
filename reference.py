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


def sided(name: str, s: str) -> str:
    return SIDE[s] if name in ("mano", "rodilla", "espinilla") else SIDE[s][:-1] + "o"


JOINTS = ("top", "face", "chin", "hips", *(f"{j}_{s}" for j in ("shoulder", "elbow", "hand", "knee", "foot") for s in "LR"))
NAMES = {"top": "coronilla", "face": "cara", "chin": "mentón", "hips": "cadera", "neck": "cuello", "shoulder": "hombro", "elbow": "codo", "hand": "mano", "knee": "rodilla", "foot": "pie"}
# Segmento: extremos y peso en la nota.
BONES = {"cabeza": ("chin", "top", 1.0), "tronco": ("hips", "neck", 1.5),
         **{f"{n} {sided(n, s)}": (f"{a}_{s}" if a != "hips" else a, f"{b}_{s}", w) for s in "LR" for n, a, b, w in (
             ("brazo", "shoulder", "elbow", 1.0), ("antebrazo", "elbow", "hand", 1.0), ("muslo", "hips", "knee", 1.2), ("espinilla", "knee", "foot", 1.0))}}
# Hueso de IK con el que se corrige cada articulación.
MOVES = {"elbow": "cf_j_forearm01", "hand": "cf_j_hand", "knee": "cf_j_leg01", "foot": "cf_j_leg03"}


def label(joint: str) -> str:
    name, _, s = joint.partition("_")
    return NAMES[name] + (f" {sided(NAMES[name], s)}" if s else "")


def spots(c: dict) -> dict:
    return {j: [c["view"][j][0], 1 - c["view"][j][1]] for j in JOINTS}


def likeness(want: dict, c: dict, camera: dict, aspect: float) -> dict:
    """Compara las articulaciones marcadas con las de la escena.

    Primero descuenta posición y tamaño en la imagen (se informan aparte) y así la nota habla solo de la pose.
    """
    have = spots(c)
    flat = lambda d: {j: (p[0] * aspect, p[1]) for j, p in d.items()}
    a, b = flat(want), flat({j: have[j] for j in want})
    for d in (a, b):  # el cuello sale de los hombros
        if "shoulder_L" in d and "shoulder_R" in d: d["neck"] = tuple((x + y) / 2 for x, y in zip(d["shoulder_L"], d["shoulder_R"]))
    real = [j for j in a if j != "neck"]
    middle = lambda d: [sum(d[j][k] for j in real) / len(real) for k in (0, 1)]
    ma, mb = middle(a), middle(b)
    spread = lambda d, m: math.sqrt(sum((d[j][0] - m[0]) ** 2 + (d[j][1] - m[1]) ** 2 for j in real) / len(real)) or 1e-6
    size = spread(a, ma) / spread(b, mb)
    tall = 2.6 * spread(a, ma)  # más o menos lo que ocupa la figura
    # Dónde debería caer cada articulación sin mover ni cambiar de tamaño al personaje.
    goal = {j: [mb[k] + (a[j][k] - ma[k]) / size for k in (0, 1)] for j in a}
    bones, joints, points, total = [], [], 0.0, 0.0
    for name, (p, q, weight) in BONES.items():
        if p not in a or q not in a: continue
        u, v = [a[q][k] - a[p][k] for k in (0, 1)], [(b[q][k] - b[p][k]) * size for k in (0, 1)]
        lu, lv = math.hypot(*u), math.hypot(*v)
        if max(lu, lv) < .08 * tall: continue  # apunta a la cámara: su ángulo no dice nada
        gap = math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]))
        weight *= min(1, min(lu, lv) / (.15 * tall))
        points += weight * max(0, 1 - abs(gap) / 60)
        total += weight
        if abs(gap) >= 12:
            bones.append((abs(gap) * weight, {"bone": name, "off_deg": round(abs(gap)), "turn": "antihorario" if gap > 0 else "horario"}))
    r, u, f = axes(camera)
    near = 0.0
    for j in real:
        dx, dy = (goal[j][0] - b[j][0]) * size, (goal[j][1] - b[j][1]) * size
        off = math.hypot(dx, dy) / tall
        near += max(0, 1 - off / .25)
        if off < .05: continue
        words = [t for t in ((f"{abs(dx) / tall:.0%} a la {'derecha' if dx > 0 else 'izquierda'}") if abs(dx) > .02 * tall else "",
                             (f"{abs(dy) / tall:.0%} {'abajo' if dy > 0 else 'arriba'}") if abs(dy) > .02 * tall else "") if t]
        item = {"joint": label(j), "should_go": " y ".join(words)}
        kind, _, s = j.partition("_")
        if kind in MOVES:
            item["bone"] = f"{MOVES[kind]}_{s}"
            item["move"] = shift(c["view"][j], goal[j][0] / aspect, goal[j][1], camera, aspect)
        joints.append((off, item))
    flips = []
    for kind in ("knee", "foot"):  # cruces: qué lado queda a la izquierda de la imagen
        l, r_ = f"{kind}_L", f"{kind}_R"
        if l in a and r_ in a:
            x, y = (a[l][0] - a[r_][0]) / tall, (b[l][0] - b[r_][0]) * size / tall
            if x * y < 0 and min(abs(x), abs(y)) > .03: flips.append(f"{NAMES[kind]}s al revés: su {'izquierda' if x < 0 else 'derecha'} debe quedar más a la izquierda de la imagen")
    if all(j in a for j in ("knee_L", "knee_R")):
        x, y = (a["knee_L"][1] - a["knee_R"][1]) / tall, (b["knee_L"][1] - b["knee_R"][1]) * size / tall
        if x * y < 0 and min(abs(x), abs(y)) > .03: flips.append(f"pierna de encima al revés: debe ir más alta su rodilla {'izquierda' if x < 0 else 'derecha'}")
    score = 100 * (.6 * points / total + .4 * near / len(real)) if total else 100 * near / len(real)
    order = lambda l: [x for _, x in sorted(l, key=lambda t: -t[0])]
    at = [(ma[0] - mb[0]) / aspect, ma[1] - mb[1]]
    return {"id": c["id"], "score": round(max(0, score - 10 * len(flips))), "swapped": flips, "bones": order(bones), "joints": order(joints),
            "place": {"move_x": round(at[0], 3), "move_y": round(at[1], 3), "size": round(size, 2)}}


def skeleton(draw, points: dict, place, color: str) -> None:
    d = {j: place(p) for j, p in points.items()}
    if "shoulder_L" in d and "shoulder_R" in d: d["neck"] = tuple((x + y) / 2 for x, y in zip(d["shoulder_L"], d["shoulder_R"]))
    for name, (a, b, _) in BONES.items():
        if a in d and b in d: draw.line((*d[a], *d[b]), fill="#ff4fd8" if "izquierd" in name else "#35e0ff" if "derech" in name else color, width=3)
    for x, y in d.values(): draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="white", outline="black")


def sheet(images: list, focus: list, lines: list | None = None) -> bytes:
    """Una o dos imágenes con la misma zona y cuadrícula; apiladas si son anchas, en fila si son altas."""
    x0, y0, x1, y1 = focus
    step = .1 if max(x1 - x0, y1 - y0) > .4 else .05
    cells = []
    for n, (name, img) in enumerate(zip(("REFERENCIA", "ESCENA") if len(images) > 1 else ("ESCENA",), images)):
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
        for points in lines[n] if lines else ():
            skeleton(draw, points, lambda p: ((p[0] - x0) / (x1 - x0) * cut.width, (p[1] - y0) / (y1 - y0) * cut.height), "#ffe14a")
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
