"""Catálogo de poses, actitudes y manos relajadas."""

import functools
import io
import json
import random
import re
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw

CATALOG = Path(__file__).parent / "catalog"
POSTURES = ("de pie", "sentada en silla", "sentada en el suelo", "arrodillada", "agachada", "tumbada", "inclinada", "en movimiento")
MOODS = ("tímida", "segura", "molesta", "relajada", "alegre", "triste", "pensativa", "sorprendida", "cansada", "coqueta",
         "hablando", "elegante", "acción")
GESTURES = ("brazos cruzados", "manos juntas", "manos atrás", "brazo arriba", "brazos arriba", "mano en la cara", "manos en la cara",
            "mano en la cadera", "manos en la cadera", "mano en la rodilla", "manos en las rodillas", "brazo extendido",
            "brazos extendidos", "brazo suelto", "brazos sueltos")
LEGS = ("cruzadas, derecha encima", "cruzadas, izquierda encima", "rodillas a su derecha", "rodillas a su izquierda")
# Grados: chest y head = adelante, giro y ladeo a su derecha; shoulders = subir y adelantar.
ATTITUDES = {
    "neutral": {},
    "shy": {"chest": [5, 0, 0], "head": [9, 6, 5], "shoulders": [5, 9]},
    "confident": {"chest": [-5, 0, 0], "head": [-3, 0, -2], "shoulders": [-3, -7]},
    "tired": {"chest": [10, 0, 2], "head": [12, 0, 5], "shoulders": [-4, 7]},
    "angry": {"chest": [4, 0, 0], "head": [7, 0, 0], "shoulders": [6, 2]},
    "relaxed": {"chest": [2, 0, 1], "head": [1, 3, 4], "shoulders": [-3, 1]},
    "sad": {"chest": [8, 0, 1], "head": [16, -4, 4], "shoulders": [-3, 8]},
    "curious": {"chest": [6, 0, 0], "head": [-3, 0, 9], "shoulders": [1, 2]},
}
ARMS = ("shoulder", "arm00", "forearm01", "hand")
FINGERS = ("thumb", "index", "middle", "ring", "little")


def plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


@functools.cache
def catalog() -> list[dict]:
    return json.loads((CATALOG / "poses.json").read_text(encoding="utf-8"))


def words(text: str) -> set[str]:
    """Palabras sin tildes, género ni plural: «molesto» encuentra «molesta»."""
    skip = {"de", "la", "el", "en", "con", "las", "los", "una", "un", "y", "a"}
    return {re.sub(r"[oa]?s?$", "", w) for w in re.findall(r"\w+", plain(text)) if w not in skip}


def search(query="", posture=None, mood=None, gesture=None, legs=None) -> list[dict]:
    want, found = words(query), []
    for p in catalog():
        if posture and p["posture"] != posture or mood and mood not in p["mood"] or gesture and gesture not in p["gesture"] or legs and legs not in p.get("legs", []):
            continue
        have = words(" ".join([p["posture"], *p["mood"], *p["gesture"], *p.get("legs", []), p.get("needs", ""), Path(p["path"]).stem]))
        hits = len(want & have)
        if want and not hits:
            continue
        # Primero lo que más coincide; a igualdad, sin defectos y sin necesitar pared.
        found.append((-hits, "needs" in p and "pared" not in want, len(p.get("issues", [])), not p["mood"], p["n"], p))
    return [f[-1] for f in sorted(found, key=lambda f: f[:-1])]


def sheet(poses: list[dict]) -> bytes:
    cols = min(4, len(poses))
    out = Image.new("RGB", (cols * 240, -(-len(poses) // cols) * 160))
    draw = ImageDraw.Draw(out)
    for i, p in enumerate(poses):
        x, y = i % cols * 240, i // cols * 160
        out.paste(Image.open(CATALOG / "thumbs" / f"{p['n']:04d}.jpg"), (x, y))
        draw.rectangle((x, y, x + 26, y + 13), fill=0)
        draw.text((x + 3, y + 1), str(p["n"]), fill="yellow")
    data = io.BytesIO()
    out.save(data, "JPEG", quality=88)
    return data.getvalue()


def arm_bones(fk: dict, side: str) -> dict:
    """Huesos de un brazo, con sus dedos, dentro de un volcado FK."""
    s = {"left": "_L", "right": "_R"}[side]
    names = {f"cf_j_{b}{s}" for b in ARMS} | {f"cf_j_{f}0{n}{s}" for f in FINGERS for n in (1, 2, 3)}
    return {k: v for k, v in fk.items() if k in names}


def relaxed_fingers(side: str, rng: random.Random) -> dict:
    """Dedos en reposo: cada uno algo más cerrado que el anterior, y nunca iguales en las dos manos."""
    s, base = ("_L", 0) if side == "left" else ("_R", 180)
    close, out = rng.uniform(.8, 1.2), {}
    for i, f in enumerate(FINGERS[1:]):
        k = close * rng.uniform(.88, 1.12)
        out[f"cf_j_{f}01{s}"] = [0, base, base + (13 + 5 * i) * k]
        out[f"cf_j_{f}02{s}"] = [0, 0, (17 + 4 * i) * k]
        out[f"cf_j_{f}03{s}"] = [0, 0, (9 + 2 * i) * k]
    return out


def skirt(length: str, front: float, bend: float = 0, left: float = 0, right: float = 0, rise: float = 0) -> dict:
    """Falda de alguien sentado: giros en X de sus ocho tiras (00 delante, 04 detrás). bend: cuánto cuelga el bajo de una corta sobre los muslos.
    left, right: grados de más en la tira 10 o en la 70, para la rodilla que queda más alta al cruzar las piernas.
    rise: cuánto se curva una corta hacia arriba pasada la cadera; con poco front y algo de rise sigue el muslo sin inflarse.

    La forma está ajustada a mano; drape_skirt elige front y bend midiendo."""
    x = {f"{c}{n}": 0.0 for c in range(8) for n in range(6)}
    if length == "short":
        x |= {"00": front, "10": front * .78 + left, "70": front * .78 + right, "20": front * .08, "60": front * .08, "01": rise, "11": rise, "71": rise, "02": -bend, "12": -bend, "72": -bend}
    else:  # sube por los muslos y se dobla en las rodillas; los lados se pliegan hacia delante
        x |= {"00": front, "10": front + 3, "70": front + 3, "03": -6, "13": -5, "73": -5, "04": -70, "14": -72, "74": -72,
              "22": -90, "62": -90, "23": -40, "63": -40}
    return {f"cf_j_sk_0{k[0]}_0{k[1]}": [v, 0, 0] for k, v in x.items()}
