"""Convierte catalog/raw.json en catalog/poses.json: postura y gesto medidos con los huesos, actitud anotada a la vista."""
import json
import math
from pathlib import Path

OUT = Path(__file__).parent / "catalog"

# Sugerentes o inservibles, vistas una a una.
EXCLUDED = """10 14 15 16 53 65 68 147 148 152 180 181 182 183 184 185 186 187 188 189 190 191 192 193 197 202 208 214 215 218 220
222 236 246 252 262 268 269 273 277 283 286 288 292 293 295 296 297 337 372 551 560 661 662 665 669 670 671 680 681 682 684 685 686
687 204 217 221 488 635 708 715 716 719 721 722 724 729 736 738 740 781 783"""
MOODS = {
    "tímida": "787 788 253 0 5 21 38 43 111 150 157 249 255 256 257 265 275 280 290 316 317 325 404 431 432 435 442 452 453 470 478 484 513 522 526 531 546 558 564 640 641 647 703 730 731 758 764 773",
    "segura": "28 39 40 72 88 109 112 114 115 154 161 239 240 299 320 321 326 338 340 355 367 374 379 387 395 400 407 412 418 430 436 439 458 472 483 489 493 502 527 529 535 543 553 569 616 696 698 756 757 763 765 769 782",
    "molesta": "36 66 108 110 299 305 322 328 362 397 413 414 454 458 466 514 520 529 576 749 755 759 769 785",
    "relajada": "256 1 3 7 11 45 52 75 88 99 107 118 122 139 224 225 230 231 232 234 235 237 238 240 241 254 255 258 263 298 300 301 303 307 308 310 349 353 363 375 383 398 402 405 427 465 476 495 498 511 518 519 528 530 549 552 567 570 575 581 582 604 623 624 660 663 664 688 710 712 718 723 725 733 734 748 752 754 760 762 770 774 776 778",
    "alegre": "2 6 29 31 33 34 58 103 106 162 163 167 168 174 178 228 245 329 335 346 359 380 386 390 429 464 471 482 494 501 503 509 523 533 548 562 568 574 635 711 728 744 747",
    "triste": "0 38 98 127 249 271 274 279 285 289 291 294 391 664 672 673 717 730 767 773",
    "pensativa": "7 27 35 56 59 63 155 156 159 221 242 276 285 287 306 319 323 344 351 356 361 388 394 397 441 455 473 496 500 517 544 557 563 565 577 653 654 659 674 675 676 677 694 713 726 727 731 732 739 741 742 743 746 755 761 779 785",
    "sorprendida": "0 44 54 70 178 179 265 275 280 378 409 422 434 526 556 647 701",
    "cansada": "98 146 212 217 227 251 271 278 360 401 443 480 487 505 510 541 545 653 656 730 766 767 771 775",
    "coqueta": "32 35 37 47 74 151 153 158 160 176 198 199 216 302 311 324 334 348 352 357 366 368 376 381 399 408 420 447 448 450 474 486 490 512 525 554 561 566 571 572 631 643 648 650 692 693 753 784",
    "hablando": "786 788 555 713 779 41 46 49 51 58 60 61 62 161 163 166 170 266 309 312 314 332 345 346 347 370 380 386 389 392 396 403 411 415 425 428 434 437 438 449 459 462 471 475 481 482 491 492 494 507 515 533 534 555 578 580 587 589 611 695 696 699 705 745 751",
    "elegante": "50 57 100 101 109 145 169 195 233 234 241 244 253 254 264 272 336 341 358 364 365 421 506 508 516 542 550 573 607 615 700 706 707 782",
    "acción": "548 562 77 78 79 80 81 82 83 84 85 86 87 90 91 92 93 94 95 96 102 104 105 119 120 121 123 124 125 126 128 129 130 131 132 133 134 135 136 137 138 206 213 579 583 584 585 586 588 590 591 592 593 594 595 596 597 598 599 600 601 602 603 605 606 608 609 610 612 613 614 617 618 619 620 621 622 625 626 627 629 630 632 633 634 636 637 638 639 642 644 645 646 649 651 652 655 657 658 666 667 668 678 679",
}
# Pensadas para apoyarse en una pared: sin ella parecen caerse.
WALL = "199 139 140 141 142 143 144 145 146 149 150 151 199 497 529 535 735"

# De silla o banco, aunque sus medidas parezcan de suelo.
CHAIR = "20 21 227 228 234 237 240 287 723 727"


def add(a, b, k=1.0): return [x + y * k for x, y in zip(a, b)]
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def length(a): return dot(a, a) ** .5
def unit(a): return [x / (length(a) or 1) for x in a]
def cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def measure(bones: dict) -> tuple[str, list[str]]:
    p = {k.removeprefix("cf_j_"): v for k, v in bones.items()}
    mid = lambda n: [(a + b) / 2 for a, b in zip(p[n + "_L"], p[n + "_R"])]
    shoulders, hips = mid("arm00"), mid("thigh00")
    up = unit(add(shoulders, hips, -1))
    right = unit(add(p["arm00_R"], p["arm00_L"], -1))
    front = unit(cross(right, up))
    thigh = {s: unit(add(p["leg01_" + s], p["thigh00_" + s], -1)) for s in "LR"}
    shin = {s: unit(add(p["leg03_" + s], p["leg01_" + s], -1)) for s in "LR"}
    drop = hips[1] - min(p["leg03_L"][1], p["leg03_R"][1])
    kneeling = [shin[s][1] > -.45 and thigh[s][1] < -.1 and p["leg01_" + s][1] < hips[1] - .12 for s in "LR"]
    if up[1] < .5:
        posture = "inclinada" if drop > .6 else "tumbada"
    elif max(-thigh["L"][1], -thigh["R"][1]) > .7 and drop > .65:
        posture = "de pie"
    elif any(kneeling) and drop < .62:
        posture = "arrodillada"
    elif drop > .3 and min(shin["L"][1], shin["R"][1]) < -.5 and max(length(add(p["leg03_" + s], hips, -1)) for s in "LR") > .5:
        posture = "sentada en silla"
    elif drop > .15 and all(length([p["leg03_" + s][i] - hips[i] for i in (0, 2)]) < .33 for s in "LR"):
        posture = "agachada"
    else:
        posture = "sentada en el suelo"

    hands = {}
    for s, sign in (("L", -1), ("R", 1)):
        h, e = add(p["hand_" + s], shoulders, -1), add(p["forearm01_" + s], shoulders, -1)
        hands[s] = {"out": dot(h, right) * sign, "up": dot(h, up), "front": dot(h, front), "elbow_out": dot(e, right) * sign,
                    "straight": length(add(p["hand_" + s], p["arm00_" + s], -1)) / (length(add(p["hand_" + s], p["forearm01_" + s], -1)) + length(add(p["forearm01_" + s], p["arm00_" + s], -1))),
                    "hip": length(add(p["hand_" + s], p["thigh00_" + s], -1)),
                    "knee": min(length(add(p["hand_" + s], p["leg01_" + k], -1)) for k in "LR")}
    l, r = hands["L"], hands["R"]
    apart = length(add(p["hand_L"], p["hand_R"], -1))
    tags = []
    if all(h["out"] < .06 and -.42 < h["up"] < -.1 and h["front"] > .08 for h in (l, r)) and l["out"] + r["out"] < .04:
        tags.append("brazos cruzados")
    elif apart < .17 and min(l["front"], r["front"]) > 0:
        tags.append("manos juntas")
    if all(h["front"] < -.03 and h["out"] < .2 and h["up"] < -.2 for h in (l, r)):
        tags.append("manos atrás")
    for h in (l, r):
        if h["up"] > .3: tags.append("brazo arriba")
        elif -.08 < h["up"] <= .3 and h["out"] < .2 and h["front"] > 0: tags.append("mano en la cara")
        elif h["hip"] < .27 and h["elbow_out"] > .3 and h["straight"] < .9: tags.append("mano en la cadera")
        elif h["knee"] < .17: tags.append("mano en la rodilla")
        elif h["straight"] > .85 and max(h["front"], h["out"]) > .4 and h["up"] > -.3: tags.append("brazo extendido")
        elif h["up"] < -.38 and h["out"] > .08: tags.append("brazo suelto")
    names = {"brazo suelto": "brazos sueltos", "mano en la cadera": "manos en la cadera", "brazo arriba": "brazos arriba",
             "mano en la cara": "manos en la cara", "mano en la rodilla": "manos en las rodillas", "brazo extendido": "brazos extendidos"}
    return posture, sorted({names[t] if tags.count(t) == 2 else t for t in tags})


def leg_tags(bones: dict, posture: str) -> list[str]:
    """Qué pierna cruza por encima y hacia qué lado (suyo) apuntan las rodillas."""
    if not posture.startswith("sentada"): return []
    p = {k.removeprefix("cf_j_"): v for k, v in bones.items()}
    right = [p["thigh00_R"][i] - p["thigh00_L"][i] for i in (0, 2)]
    size = math.hypot(*right) or 1
    side = lambda bone: ((p[bone][0] - hips[0]) * right[0] + (p[bone][2] - hips[2]) * right[1]) / size
    hips = [(a + b) / 2 for a, b in zip(p["thigh00_L"], p["thigh00_R"])]
    tags, gap = [], p["leg01_R"][1] - p["leg01_L"][1]
    # Cruzadas: las rodillas (o los tobillos con las rodillas casi juntas) cambian de lado y una queda más alta.
    if posture == "sentada en silla" and abs(gap) > .04 and (side("leg01_R") < side("leg01_L") + .03 or side("leg03_R") < side("leg03_L") - .05
                                                               and side("leg01_R") - side("leg01_L") < .12):
        tags.append("cruzadas, derecha encima" if gap > 0 else "cruzadas, izquierda encima")
    knees = side("leg01_R"), side("leg01_L")
    if min(knees) > .06: tags.append("rodillas a su derecha")
    elif max(knees) < -.06: tags.append("rodillas a su izquierda")
    return tags


def main():
    raw = json.loads((OUT / "raw.json").read_text(encoding="utf-8"))
    number = lambda text: {int(n) for n in text.split()}
    out, moods, wall = [], {m: number(t) for m, t in MOODS.items()}, number(WALL)
    for path, v in raw.items():
        if "error" in v or v["n"] in number(EXCLUDED):
            continue
        posture, gesture = measure(v["bones"])
        if v["n"] in number(CHAIR):
            posture = "sentada en silla"
        if v["n"] in moods["acción"]:
            posture = "en movimiento"
        out.append({"n": v["n"], "path": path, "posture": posture, "gesture": gesture, "legs": leg_tags(v["bones"], posture),
                    "mood": [m for m, ids in moods.items() if v["n"] in ids],
                    **({"needs": "pared"} if v["n"] in wall else {}),
                    **({"issues": v["issues"]} if v["issues"] else {})})
    (OUT / "poses.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    return out


if __name__ == "__main__":
    from collections import Counter
    out = main()
    print(len(out), Counter(p["posture"] for p in out))
    print(Counter(g for p in out for g in p["gesture"]))
    print("sin actitud", sum(not p["mood"] for p in out), "con defectos", sum("issues" in p for p in out))
