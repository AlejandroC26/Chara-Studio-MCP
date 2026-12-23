"""Matices de la cara: controles finos sobre los huesos faciales y mezclas de expresiones ya probadas."""

# control -> [(hueso, mover mm, girar grados, escala)] con valor 1. x positivo es hacia fuera; se refleja en cada lado.
SIDED = {
    "brow_height": [("cf_J_Mayu", (0, 6, 0), None, None)],
    "brow_inner": [("cf_J_MayuMid_s", (0, 6, 0), None, None)],
    "brow_outer": [("cf_J_MayuTip_s", (0, 6, 0), None, None)],
    "brow_together": [("cf_J_Mayu", (-5, 0, 0), None, None)],
    "upper_lid": [("cf_J_Eye02_s", (0, 6, 0), None, None), ("cf_J_Eye03_s", (0, 6, 0), None, None)],
    "lower_lid": [(f"cf_J_Eye0{n}_s", (0, 5, 0), None, None) for n in (6, 7, 8)],
    "iris_size": [("cf_J_hitomi_tx", None, None, (.35, .35, 0))],
    "mouth_corner": [("cf_J_Mouth", (0, 5, 0), None, None)],
    "mouth_width": [("cf_J_Mouth", (5, 0, 0), None, None)],
}
CENTRAL = {
    "upper_lip": [("cf_J_Mouthup", (0, 4, 0), None, None)],
    "lower_lip": [("cf_J_MouthLow", (0, 4, 0), None, None)],
    "mouth_shift": [("cf_J_MouthMove", (-6, 0, 0), None, None)],  # la izquierda del personaje es -x
    "mouth_tilt": [("cf_J_MouthMove", None, (0, 0, -10), None)],
}
SLIDERS = tuple(SIDED) + tuple(f"{k}_{side}" for k in SIDED for side in ("left", "right")) + tuple(CENTRAL)
BONES = sorted({f"{b}_{s}" for parts in SIDED.values() for b, *_ in parts for s in "LR"} | {b for parts in CENTRAL.values() for b, *_ in parts})

# Mezclas de partida. eyes, eyebrows y mouth: pesos de los nombres de set_expression; lo que falte hasta 1 es neutral.
NUANCES = {
    "bittersweet": dict(eyes={"sleepy": .3}, eyebrows={"sad": .7}, mouth={"smile": .8}, eyes_open=.8, adjust={"brow_inner": .5, "lower_lid": .4}),
    "shy_smile": dict(eyebrows={"worried": .5}, mouth={"smile": .7}, eyes_open=.75, blush=.6, adjust={"mouth_corner_left": .5, "brow_inner": .3, "mouth_width": -.3}),
    "suppressed_anger": dict(eyes={"narrowed": .5}, eyebrows={"angry": .6}, mouth={"displeased": .5}, eyes_open=.85, adjust={"brow_together": .7, "lower_lid": .6, "mouth_width": -.4, "iris_size": -.3}),
    "holding_tears": dict(eyebrows={"sad": .8, "worried": .2}, mouth={"displeased": .6}, eyes_open=.85, blush=.35, tears=1, adjust={"brow_inner": .8, "lower_lid": .7, "lower_lip": .5, "mouth_corner": -.4}),
    "smirk": dict(eyes={"narrowed": .4}, eyebrows={"left_raised": .5}, mouth={"smile": .5}, eyes_open=.8, adjust={"mouth_corner_left": 1, "mouth_corner_right": -.3, "mouth_shift": .4, "brow_height_left": .4}),
    "disbelief": dict(eyebrows={"left_raised": .8}, mouth={"small": .5}, mouth_open=.2, adjust={"brow_height_left": .6, "upper_lid_left": .5, "lower_lid_right": .6, "mouth_shift": -.5}),
    "tender": dict(eyes={"happy_closed": .15}, eyebrows={"raised": .3, "worried": .2}, mouth={"smile": .7}, eyes_open=.8, blush=.25, adjust={"lower_lid": .4, "iris_size": .3}),
    "exhausted": dict(eyes={"sleepy": .6}, eyebrows={"sad": .4}, mouth={"small": .3}, eyes_open=.65, mouth_open=.1, adjust={"upper_lid": -.4, "brow_outer": -.5, "mouth_corner": -.3}),
    "shock": dict(eyes={"surprised": .7}, eyebrows={"raised": 1}, mouth={"surprised": .7}, mouth_open=.6, adjust={"upper_lid": .6, "iris_size": -.8, "brow_height": .6}),
    "fake_smile": dict(eyebrows={"flat": .4}, mouth={"grin": .5, "smile": .4}, mouth_open=.15, adjust={"mouth_corner": .6, "mouth_width": .5, "upper_lid": .2, "brow_height": -.2}),
}


def targets(adjust: dict[str, float]) -> str:
    """Los controles como cambios de hueso para el plugin. Un control sin lado vale para los dos; con lado, se suma."""
    move, turn, size = {}, {}, {}

    def add(bone, value, m, r, k, mirror):
        x = -1 if mirror else 1
        if m: move[bone] = [a + b * value for a, b in zip(move.get(bone, (0, 0, 0)), (m[0] * x, m[1], m[2]))]
        if r: turn[bone] = [a + b * value for a, b in zip(turn.get(bone, (0, 0, 0)), (r[0], r[1] * x, r[2] * x))]
        if k: size[bone] = [a + b * value for a, b in zip(size.get(bone, (1, 1, 1)), k)]
    for name, value in adjust.items():
        base, _, side = name.rpartition("_")
        if name in CENTRAL:
            for bone, *change in CENTRAL[name]: add(bone, value, *change, False)
        elif name in SIDED or side in ("left", "right"):
            for bone, *change in SIDED[name if name in SIDED else base]:
                for s in ("L", "R") if name in SIDED else (side[0].upper(),): add(f"{bone}_{s}", value, *change, s == "L")
    text = lambda table, bone: ",".join(f"{v:.5f}" for v in table[bone]) if bone in table else ""
    return ";".join(f"{b}:{text(move, b)}:{text(turn, b)}:{text(size, b)}" for b in sorted(move.keys() | turn.keys() | size.keys()))
