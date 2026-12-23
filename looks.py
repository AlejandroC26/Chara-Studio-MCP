"""Estilos de luz y cálculo de encuadres."""

import math

# Valores tomados de las escenas del usuario: sin bloom, línea marcada y sombra de corte nítido.
BASE = {"time": 0, "aceNo": 0, "aceBlend": 0.0, "enableAOE": True, "aoeColor": [.8179] * 3, "aoeRadius": .1, "enableBloom": False,
        "bloomIntensity": .4, "bloomBlur": .8, "bloomThreshold": .6, "enableVignette": False, "enableFog": False,
        "enableSunShafts": False, "lineColorG": .914, "lineWidthG": .5, "rampG": 2, "ambientShadow": [.5036] * 3,
        "ambientShadowG": .55, "enableShadow": True, "key_color": [1, 1, 1], "key_intensity": 1.0, "key_shadow": True}
# grade: corrección de toda la imagen (exposición, contraste, saturación, r, g, b); oscurece también el mapa.
# key: giro de la luz principal respecto a la cámara (altura, lado). lights: extra, colocadas según sujeto y cámara.
# Cada luz: tipo, lado (grados desde la cámara, positivo a la derecha del cuadro), altura en grados, distancia, color, intensidad, alcance.
LOOKS = {
    "interior_dia": {"key": (8, 28), "fx": {}, "lights": []},
    "exterior_dia": {"key": (22, 35), "fx": {"key_intensity": 1.08, "ambientShadow": [.42, .43, .5], "lineWidthG": .45}, "lights": []},
    "aula": {"key": (12, -38), "fx": {"key_color": [.97, .99, 1], "ambientShadow": [.4, .42, .5]}, "lights": []},
    "atardecer": {"key": (6, 52), "grade": [1.0, 1.15, .98, 1.07, .97, .86],
                  "fx": {"key_color": [1, .93, .85], "ambientShadow": [.5, .38, .42], "enableVignette": True, "time": 1},
                  "lights": [("directional", 150, 18, 2, [1, .62, .35], .3, 10)]},
    "noche_lampara": {"key": (10, 40), "grade": [.72, 1.2, .9, 1.09, .95, .82],
                      "fx": {"key_color": [1, .93, .82], "key_intensity": 1.15, "ambientShadow": [.35, .3, .4], "enableVignette": True, "time": 2},
                      "lights": [("point", 60, 15, 1.1, [1, .7, .4], .45, 3.5)]},
    "noche_luna": {"key": (18, -45), "grade": [.55, 1.25, .85, .74, .88, 1.28],
                   "fx": {"key_color": [.92, .96, 1], "key_intensity": 1.1, "ambientShadow": [.3, .33, .5], "enableVignette": True, "time": 2},
                   "lights": [("directional", -145, 30, 2, [.6, .75, 1], .35, 10)]},
}
# Conjuntos de objetos: (grupo, categoría, número, x, z, giro, escala) en metros desde el centro, z hacia quien los usa.
# Los de mods llevan su identidad: su número cambia en cada arranque.
CUP = (4, 20, 932)
SHORTCAKE = (4, 62020, {"guid": "Snydrex.Food.Mod", "slot": 70575, "mod": "SupremeFoodMod"})
BOOKS, LAPTOP = ((5749, 61117, {"guid": "Sims4Ports01", "slot": slot, "mod": "Sims Ports"}) for slot in (21008, 21012))
PROPS = {
    "cafe_para_dos": [(*CUP, -.42, .1, 20, 1), (*CUP, .42, .12, -35, 1), (*SHORTCAKE, -.24, .04, 10, .55), (*SHORTCAKE, .24, .06, 190, .55)],
    "estudio": [(*LAPTOP, 0, -.1, 0, .85), (5, 22, 952, .32, .05, 12, .9), (*CUP, -.3, .02, 40, 1), (*BOOKS, .55, -.16, -18, .55)],
    "merienda": [(4, 21, 706, 0, 0, 0, 1), (4, 20, 700, -.3, .06, 15, 1), (4, 21, 709, .3, .06, -25, 1), (*CUP, .5, -.05, 30, 1)],
    "mesilla": [(*CUP, .13, .05, 25, 1), (5, 24, 272, -.1, .08, -20, 1), (*BOOKS, -.02, -.1, 14, .45)],
}
DUST = (13, 73, 1311)  # motas de luz flotando: lo más parecido a polvo en el aire que no llama la atención
SHOTS = {"primer_plano": ("top", "chest"), "medio": ("top", "hips"), "americano": ("top", "knee"), "entero": ("top", "foot"),
         "dos_personajes": ("top", "hips"), "sobre_hombro": ("top", "chest"), "primera_persona": ("top", "hips")}


def grade(values: list | None, strength=1.0) -> str:
    """Texto que entiende el plugin; vacío = sin corrección."""
    return " ".join(f"{1 + (v - 1) * strength:.3f}" for v in values) if values and strength > 0 else ""


def add(a, b, k=1.0): return [x + y * k for x, y in zip(a, b)]
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def yaw_of(v): return math.degrees(math.atan2(v[0], v[2]))


def axes(pitch: float, yaw: float):
    """Derecha, arriba y adelante de una cámara de Unity."""
    p, y = math.radians(pitch), math.radians(yaw)
    f = [math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p)]
    r = [math.cos(y), 0, -math.sin(y)]
    return r, [math.sin(y) * math.sin(p), math.cos(p), math.cos(y) * math.sin(p)], f


def points(char: dict, kind: str) -> list:
    """Puntos del cuerpo que deben entrar en el cuadro."""
    w, bottom = char["world"], SHOTS[kind][1]
    out = [w["top"], w["chin"]]
    out += [w["knee_L"], w["knee_R"]] if bottom == "knee" else [w["foot_L"], w["foot_R"]] if bottom == "foot" else [w[bottom]]
    if kind in ("medio", "dos_personajes"):  # los gestos también cuentan
        out += [h for h in (w["hand_L"], w["hand_R"]) if h[1] > w["hips"][1] - .1]
    if kind != "primer_plano":
        out += [w["shoulder_L"], w["shoulder_R"]]
    return out


def fit(pts: list, face: list, look: list | None, pitch: float, yaw: float, fov: float, aspect: float) -> dict:
    """Cámara que encierra los puntos, con aire arriba. look: hacia dónde mira quien está solo, para dejarle espacio."""
    r, u, f = axes(pitch, yaw)
    xs, ys = [dot(p, r) for p in pts], [dot(p, u) for p in pts]
    tall, wide = max(ys) - min(ys), max(xs) - min(xs)
    height = max(tall * 1.1, wide * (1.15 if look is None else 1.25) / aspect)
    half = height / 2
    x, y = (max(xs) + min(xs)) / 2, max(ys) + height * .07 - half
    if look is not None:
        side = dot(look, r)
        # Solo de perfil o tres cuartos se lleva al tercio contrario a la mirada; de frente queda casi centrado.
        x = dot(face, r) + max(-1, min(1, side * 1.6)) * half * aspect * .3
    depth = dot(face, f)  # el foco del desenfoque está en target: se pone a la altura de la cara
    target = [r[i] * x + u[i] * y + f[i] * depth for i in range(3)]
    return {"target": target, "rotation": [pitch, yaw, 0], "distance": half / math.tan(math.radians(fov) / 2), "fov": fov}


def warnings(chars: list[dict], ids=None) -> list[str]:
    out = []
    for c in chars:
        if ids and c["id"] not in ids:
            continue
        v = c["view"]
        x, y, z = v["face"]
        if z <= 0 or not (-.05 < x < 1.05 and -.05 < y < 1.05):
            if ids:
                out.append(f"{c['id']}: fuera del cuadro")
            continue
        if v["top"][1] > 1.0: out.append(f"{c['id']}: cabeza cortada por arriba")
        if not (.03 < x < .97): out.append(f"{c['id']}: cara cortada por un lado")
        if c["face_blocked_by"]: out.append(f"{c['id']}: cara tapada por {', '.join(c['face_blocked_by'][:2])}")
        if c["face_angle"] > 95: out.append(f"{c['id']}: de espaldas a la cámara")
        if v["top"][1] - v["chin"][1] < .06: out.append(f"{c['id']}: cara muy pequeña")
        for part, name in (("foot", "tobillos"), ("knee", "rodillas")):
            if all(-.01 < v[f"{part}_{s}"][1] < .03 for s in "LR"):
                out.append(f"{c['id']}: el borde corta justo en {name}")
    return out


def score(chars: list[dict], ids: list[int]) -> float:
    """Más alto es mejor: caras visibles, en tres cuartos y sin taparse."""
    total = 0.0
    for c in chars:
        if c["id"] not in ids:
            continue
        x, y, z = c["view"]["face"]
        if z <= 0 or not (.02 < x < .98 and .02 < y < .98):
            total -= 200
        total -= 90 * bool(c["face_blocked_by"]) + abs(c["face_angle"] - 32) * (1 if c["face_angle"] < 60 else 1.6)
    return total


def empty_background(img, chars: list[dict]) -> bool:
    """¿El fondo es casi todo liso? img en gris y pequeña; se descartan las zonas con personajes."""
    w, h = img.size
    step, flat, total = w // 16, 0, 0
    boxes = []
    for c in chars:
        seen = [p for p in c["view"].values() if p[2] > 0]
        if seen:
            xs, ys = [p[0] for p in seen], [1 - p[1] for p in seen]
            boxes.append((min(xs) - .05, min(ys) - .05, max(xs) + .05, max(ys) + .05))
    for x in range(0, w - step + 1, step):
        for y in range(0, h - step + 1, step):
            cx, cy = (x + step / 2) / w, (y + step / 2) / h
            if any(a < cx < c and b < cy < d for a, b, c, d in boxes):
                continue
            low, high = img.crop((x, y, x + step, y + step)).getextrema()
            total += 1
            flat += high - low < 14
    return total > 20 and flat / total > .7
