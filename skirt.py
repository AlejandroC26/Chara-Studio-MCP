"""Medida de una falda sobre los muslos de alguien sentado: vista desde arriba, la tela de delante debe quedar por encima de la piel.

Probado y descartado: dejarla caer con gravedad, empujarla punto a punto y girar cada tira por libre. Con ocho tiras la tela se arruga o
destapa. Se elige entre colocaciones con forma de falda (poses.skirt), midiendo cada una en la malla real."""
from contact import part_of

BACK = "345"  # tiras de detrás (0 es la de delante): van bajo las nalgas y no se ven
CELL = 0.01


def thighs(skin):
    """Altura de los muslos y rodillas en cada casilla vista desde arriba. skin: comando «skin» desde la cadera."""
    keep = [(part_of(b) or "").endswith("thigh") or b.startswith(("cf_j_leg01", "cf_s_leg", "cf_d_knee")) for b in skin["bones"]]
    top = {}
    for v, j in zip(skin["verts"], skin["joints"]):
        if not keep[j]: continue
        x, z = round(v[0] / CELL), round(v[2] / CELL)
        for spot in ((x + a, z + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):  # los vértices van más separados que las casillas
            if v[1] > top.get(spot, -9.0): top[spot] = v[1]
    return top


def sunk(cloth, top):
    """Milímetros que la tela visible queda por debajo de los muslos (media y peor punto) y hueco medio de la que flota encima. cloth: comando «skirt»."""
    deep, worst, count, loose, over = 0.0, 0.0, 0, 0.0, 0
    for v, o in zip(cloth["verts"], cloth["owner"]):
        if cloth["bones"][o]["name"][-4] in BACK: continue
        count += 1
        h = top.get((round(v[0] / CELL), round(v[2] / CELL)))
        if h is None: continue
        if v[1] > h: loose, over = loose + v[1] - h, over + 1
        d = max(0.0, h - v[1])
        deep, worst = deep + d, max(worst, d)
    return 1000 * deep / max(1, count), 1000 * worst, 1000 * loose / max(1, over)
