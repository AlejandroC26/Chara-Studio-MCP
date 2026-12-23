"""Medida de una falda sobre los muslos de alguien sentado: vista desde arriba, la tela de delante debe quedar por encima de la piel.

Probado y descartado: dejarla caer con gravedad, empujarla punto a punto y girar cada tira por libre. Con ocho tiras la tela se arruga o
destapa. La parte de delante se elige entre colocaciones con forma de falda (poses.skirt), midiendo cada una en la malla real; las tiras de
los lados caen luego tramo a tramo sobre el cuerpo (Fall)."""
from contact import Surface, add, apply, dot, flip, matrix, mul, part_of, scale, sub, turn, unit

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


class Fall:
    """Caída de las tiras: cada tramo cuelga cuanto puede hasta apoyarse en la cadera, el muslo o el asiento."""

    ROWS = 5
    STRIPS = {1: (0, 2), 7: (0, 6), 2: (1,), 6: (7,)}  # tira: vecinas. En una corta, la de delante la pone poses.skirt, que es la que tapa
    # Costados de una larga, de más recogido a más abierto: bajan por la cadera y se meten bajo el muslo.
    TUCKS = ((64, -74, -56, -23, -11), (72, -15, -50, -40, -40), (72, -15, -35, -90, -40), (80, -15, -20, -90, -40))

    def __init__(self, skin, cloth):
        """skin: comando «skin» desde la cadera. cloth: comando «skirt»."""
        names = {b for b in skin["bones"] if (part_of(b) or "").endswith(("thigh", "shin")) or b.startswith((
            "cf_j_hips", "cf_j_waist02", "cf_d_waist02", "cf_s_waist02", "cf_j_siri", "cf_d_siri", "cf_s_siri", "cf_s_leg", "cf_d_leg", "cf_d_thigh", "cf_s_thigh", "cf_d_knee"))}
        self.body = Surface(skin, only=names)
        bones = {b["name"][-5:]: b for b in cloth["bones"]}
        self.middle = bones["00_00"]["position"]
        ahead = sub(self.middle, bones["04_00"]["position"])
        self.ahead = unit((ahead[0], 0, ahead[2]))
        self.aside = (self.ahead[2], 0, -self.ahead[0])
        self.crests, low, reach = ({}, {}), [], [0]  # lo más alto de cada muslo, cada 2 cm hacia delante: (altura, posición a lo ancho)
        for v, j in zip(skin["verts"], skin["joints"]):
            name = skin["bones"][j]
            if name not in names: continue
            u, w = self._flat(v)
            if u < .05: low.append(v[1])
            if (part_of(name) or "").endswith("thigh"): reach.append(u)
            if name.endswith(("_L", "_R")) and u > -.02:
                crest, k = self.crests[name.endswith("_R")], round(u / .02)
                if v[1] > crest.get(k, (-9,))[0]: crest[k] = (v[1], w)
        self.seat, self.knee = min(low), max(reach)  # la rodilla, no el pie: con las piernas estiradas el pie va más allá
        self.strips = {}
        for s in (0, *self.STRIPS):
            chain = [bones[f"0{s}_0{r}"] for r in range(self.ROWS + 1)]
            steps = [apply(flip(matrix(a["rotation"])), sub(b["position"], a["position"])) for a, b in zip(chain, chain[1:])]
            self.strips[s] = tuple(chain[0]["position"]), mul(matrix(chain[0]["rotation"]), flip(matrix(chain[0]["local"]))), steps

    def _flat(self, p):
        q = sub(p, self.middle)
        return dot(q, self.ahead), dot(q, self.aside)

    def room(self, p):
        """Metros libres en un punto: negativo dentro del cuerpo, bajo el asiento o por debajo de la tela tensa entre los dos muslos."""
        free, (u, w) = self.body.exact(p), self._flat(p)
        if u < self.knee - .07: free = min(free, p[1] - self.seat)
        a, b = (c.get(round(u / .02)) for c in self.crests)
        if a and b and min(a[1], b[1]) < w < max(a[1], b[1]):
            free = min(free, p[1] - (a[0] + (b[0] - a[0]) * (w - a[1]) / (b[1] - a[1])))
        return free

    def angles(self, strip, clear, yaw=0, long=False, level=()):
        """Giros en X de los tramos de una tira, a clear metros de lo que haya debajo. yaw: grados que gira la tira entera hacia delante o atrás.
        level: altura a la que deben acabar los primeros tramos, en vez de caer."""
        p, turned, steps = self.strips[strip]
        turned = mul(turned, turn((0, 1, 0), yaw))
        out = []
        for r, step in enumerate(steps):
            options = []
            for a in range(-5, 96, 3) if r == 0 else range(-80 if long else -40, 31, 3):
                if long and r and sum(out) + a < -10: continue  # la tela cuelga; no se mete hacia dentro más allá de la vertical
                m = mul(turned, turn((1, 0, 0), a))
                ray = apply(m, step)
                free = min(self.room(add(p, scale(ray, t))) for t in ((.5, .75, 1) if r == 0 else (.2, .4, .6, .8, 1) if long else (.35, .7, 1)))
                aim = abs(p[1] + ray[1] - level[r]) if r < len(level) else unit(ray)[1]
                options.append((round(max(0, (.004 if r < len(level) else clear) - free), 3), aim, a, m, ray))  # libre y, a igualdad, lo más caído
            _, _, a, turned, ray = min(options)
            p = add(p, ray)
            out.append(a)
        return out

    def touching(self, cloth):
        """Lo más hondo, en metros, que entra en la piel la tela de cada tira visible."""
        deep = {}
        for v, o in zip(cloth["verts"], cloth["owner"]):
            s = cloth["bones"][o]["name"][-4]
            if s in BACK: continue
            d = -self.body.exact(tuple(v))
            if .001 < d < .06: deep[int(s)] = max(deep.get(int(s), 0), d)
        return deep

    def settle(self, start, put, rounds=5):
        """Deja caer los lados y separa solo la tira que toque, hasta que la tela quede libre. start: {hueso: giro}. put(giros) → comando «skirt»."""
        clear = dict.fromkeys(self.STRIPS, .02)
        for _ in range(rounds):
            shape = {k: list(v) for k, v in start.items()}
            for s, c in clear.items():
                for r, a in enumerate(self.angles(s, c)): shape[f"cf_j_sk_0{s}_0{r}"] = [a, 0, 0]
            cloth = put(shape)
            deep = self.touching(cloth)
            yield shape, cloth, sum(deep.values())
            if not any(d > .004 for s, d in deep.items() if s): return
            for s, near in self.STRIPS.items():
                clear[s] = min(.09, clear[s] + .7 * max(deep.get(s, 0), .6 * max(deep.get(n, 0) for n in near)))

    def heights(self, strip, angles):
        """Altura en la que acaba cada tramo de una tira con esos giros."""
        p, turned, steps = self.strips[strip]
        out = []
        for a, step in zip(angles, steps):
            turned = mul(turned, turn((1, 0, 0), a))
            p = add(p, apply(turned, step))
            out.append(p[1])
        return out

    def long(self, gather, middle, lift, right=0, left=0):
        """Giros de una falda larga: apoyada en los muslos y doblada en la rodilla. gather: grados que se recogen las tiras diagonales
        hacia las piernas. middle: metros de la tira central sobre la piel; las diagonales la acompañan sobre los muslos, lift metros
        más altas: si quedan por debajo, el centro forma un bulto. right, left: qué TUCKS lleva cada costado (tiras 2 y 6)."""
        shape = {f"cf_j_sk_0{s}_0{r}": [0, 0, 0] for s in range(8) for r in range(6)}
        centre = self.angles(0, middle, long=True)
        level = [y + lift for y in self.heights(0, centre)[:3]]
        centre = self.ease(centre)
        for s, yaw in ((0, 0), (1, -gather), (7, gather)):
            for r, a in enumerate(self.angles(s, .065, yaw, True, level) if s else centre): shape[f"cf_j_sk_0{s}_0{r}"] = [a, 0 if r else yaw, 0]
        for s, yaw, tuck in ((2, -20, right), (6, 20, left)):
            for r, a in enumerate(self.TUCKS[tuck]): shape[f"cf_j_sk_0{s}_0{r}"] = [a, 0 if r else yaw, 0]
        return shape

    @staticmethod
    def ease(angles):
        """Los mismos giros sin cresta: si la tela se tiende y luego vuelve a bajar, marca un arco bajo la cintura. Cada tramo, más tendido que el anterior."""
        a, b, c, *rest = angles
        k = 0
        while max(a - k, a + b - 2 * k) > a + b + c - 11: k += 1
        return [a - k, b - k, c + 2 * k, *rest]

    def hem(self, cloth):
        """Bajo de las tres tiras de delante: desnivel entre sus puntas y cuánto se abre la que más, en metros, y lo lejos que está
        el último tramo de colgar vertical (0 cuelga, 1 horizontal), y metros que sobresale el centro entre las otras dos."""
        at = {b["name"][-5:]: b["position"] for b in cloth["bones"]}
        ends = [at[f"0{s}_05"] for s in "017"]
        bump = max(at[f"00_0{r}"][1] - (at[f"01_0{r}"][1] + at[f"07_0{r}"][1]) / 2 for r in (1, 2, 3))
        hang = max(1 + unit(sub(at[f"0{s}_05"], at[f"0{s}_04"]))[1] for s in "017")
        return max(p[1] for p in ends) - min(p[1] for p in ends), max(abs(self._flat(p)[1]) for p in ends), hang, bump
