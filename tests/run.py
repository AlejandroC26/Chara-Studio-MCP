"""Pruebas contra CharaStudio abierto: python tests/run.py [nombre]. Trabajan en una escena nueva y guardan antes una copia de la actual."""
import json, math, os, sys, tempfile, time, traceback
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="charamcp_"))
os.environ["VIDEO_DIR"] = os.environ["DRAFTS_DIR"] = str(TMP / "video")
os.environ["SCENES_DIR"], os.environ["EXPORT_DIR"] = str(TMP / "scenes"), str(TMP / "images")
(TMP / "images").mkdir()
sys.path.insert(0, str(Path(__file__).parent.parent))
import animation as an
import poses
import server as s

J = json.loads
A, B = "female/MyChara/Alice.png", "female/MyChara/Emma.png"
SIT = "~ UFO DOAXVV/[Sitting on the floor]/2020_0102_2152_42_075.dat"


def dump(id): return next(o for o in s.call("dump")["objects"] if o["id"] == id)
def bones(id): return {k: v["bone_position"] for k, v in s.call("rig", id=id)["ik"].items()}
def far(a, b): return max(math.dist(a[k], b[k]) for k in a)


def fails(f, *a, **k):
    try: f(*a, **k)
    except s.ToolError: return
    raise AssertionError(f"debía fallar: {f.__name__}{a}{k}")


def flat(v, p=""):
    items = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, (list, tuple)) else None
    return {p: v} if items is None else {k: x for i, y in items for k, x in flat(y, f"{p}/{i}").items()}


def same(a, b, eps=0.002):
    a, b = flat(a), flat(b)
    bad = [k for k in a.keys() | b.keys() if a.get(k) != b.get(k) and not
           (isinstance(a.get(k), (int, float)) and isinstance(b.get(k), (int, float)) and abs(a[k] - b[k]) <= eps)]
    assert not bad, [(k, a.get(k), b.get(k)) for k in bad[:5]]


def setup():
    """Monta la escena una vez; entre pruebas basta con deshacer, que es mucho más rápido que recargar tarjetas."""
    if setup.ids:
        try:
            s.set_expression(setup.ids[0], "neutral")  # garantiza al menos un paso que deshacer
            while (left := J(s.undo(1))["remaining"]) > setup.steps: pass
            if left == setup.steps: return setup.ids
        except s.ToolError: pass
        # Una prueba anterior reabrió la escena: sin historial no se puede limpiar, y CharaStudio olvidó las tarjetas.
    s.open_studio_scene()
    a = J(s.add_character(A, position=[-.25, 0, 0]))["id"]
    b = J(s.add_character(B, position=[.25, 0, 0]))["id"]
    s.load_pose(a, SIT); s.load_pose(b, SIT)
    setup.ids, setup.steps = (a, b), 4
    return a, b


setup.ids = None


def test_contacto(a, b):
    r = J(s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above"))
    assert r["reachable"] and r["miss_distance"] < .01, r
    s.set_transform(a, position=[-.28, 0, 0])
    assert all(c["off_by"] < .02 for c in J(s.refresh_contacts()))
    fails(s.reach, b, "left_hand", target_id=9999, side="above")


def test_deshacer(a, b):
    before = s.call("scene"), bones(a), bones(b)
    n = 0
    for f in (lambda: s.set_expression(a, "sad"), lambda: s.set_hand(a, "left", "fist"), lambda: s.add_light("point", position=[0, 2, 1]),
              lambda: s.set_map(24, position=[0, 0, -1.4]), lambda: s.look_at(b, target_id=a), lambda: s.set_transform(b, position=[1, 0, 0])):
        f(); n += 1
    s.undo(n)
    same(before, (s.call("scene"), bones(a), bones(b)))


def test_escena_guardada(a, b):
    s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above")
    p = bones(a), bones(b)
    s.save_scene("t", tags=["x"])
    fails(s.save_scene, "t")
    ids = J(s.apply_scene("t", move=[4, 0, 0], yaw=90))["ids"]
    assert far(p[0], bones(ids["char1"])) < .01 and far(p[1], bones(ids["char2"])) < .01
    s.undo()
    assert len(s.call("scene")["objects"]) == 2
    fails(s.apply_scene, "../t"); fails(s.apply_scene, "nada")


def test_mods(a, b):
    """Los números de los mods cambian en cada arranque: la escena guarda su identidad."""
    c = J(s.add_character(A))["id"]
    s.set_clothes(c, outfit=1); assert dump(c)["clothes"]["outfit"] == 1  # recién añadido, aún sin pose
    s.undo(2)
    count = lambda: len(J(s.list_scene())["objects"])
    n = count(); out = J(s.add_props("cafe_para_dos", [3, 1, 0]))
    assert count() == n + 4 and isinstance(out, list), out
    s.save_scene("mods"); assert "add_props" in s.undo() and count() == n
    f = s.scene_file("mods"); d = json.loads(f.read_text(encoding="utf-8")); (old, who), = d["mods"].items()
    f.write_text(f.read_text(encoding="utf-8").replace(old, str(int(old) + 5_000_000)), encoding="utf-8")  # como si fuera otro arranque
    s.apply_scene("mods"); assert sum(o["name"].startswith("Shortcake") for o in J(s.list_scene())["objects"]) == 2
    s.undo(); d["mods"][old]["guid"] = "no.existe"; f.write_text(json.dumps(d), encoding="utf-8")
    fails(s.apply_scene, "mods"); assert count() == n
    assert "Emma Bellrose" in s.find_files("character", "bellrose")


def test_exportar(a, b):
    s.set_camera(target=[0, .8, 0], rotation=[5, 180, 0], distance=3)
    from PIL import Image
    x, y = (J(s.export_image("cg/t/scene_01", transparent=True)) for _ in range(2))
    assert x["file"].endswith("cg t_scene_01_010.webp") and y["file"].endswith("_020.webp")
    im = Image.open(x["file"])
    assert im.mode == "RGBA" and im.size == (1920, 1080) and im.getpixel((3, 3))[3] == 0 and im.getchannel("A").getextrema()[1] == 255
    fails(s.export_image, "../x")


def test_camaras(a, b):
    s.new_scene(); assert s.call("camera_slots") == []; fails(s.set_camera, slot=1)
    c = J(s.add_character(A))["id"]; view = J(s.set_camera(target=[.1, .9, 0], rotation=[6, 170, 0], distance=2.5, fov=25))
    files = []
    def save(**k):
        r = J(s.save_studio_scene(**k)); files.append(Path(r["file"])); return r["camera"]
    try:
        assert save() == {"slots": [1], "matches_view": True}
        s.set_camera(target=[1, 1, 1], distance=5)
        assert save() == {"slots": [1], "matches_view": False}  # la original no se pisa
        assert save(camera_slot=3) == {"slots": [1, 3], "matches_view": True}
        s.new_scene(); assert s.call("camera_slots") == []
        s.open_studio_scene(files[1].name, backup=False); time.sleep(1)
        now, back = s.call("camera"), J(s.set_camera(slot=1))
        assert now["distance"] == 5 and all(math.dist(back[k], view[k]) < .01 for k in ("target", "rotation")), (now, back)
        assert abs(back["distance"] - 2.5) < .01 and abs(back["fov"] - 25) < .01, back
    finally:
        for f in files: f.unlink()


def reopen():
    f = Path(s.call("save_studio_scene"))
    try: s.open_studio_scene(f.name, backup=False)
    finally: f.unlink()
    time.sleep(1)


def test_reabrir_torso(a, b):
    s.set_fk(a, [s.FkTarget(bone="cf_j_spine02", rotation=[12, 0, 0])], relative=True)
    s.set_effects(grade=[.7, 1.1, 1, 1, 1, .9]); shot = lambda: s.call("render", width=320, height=180)
    p, g, before = bones(a), s.call("get_effects")["grade"], shot(); reopen()
    q = bones(a)
    assert s.call("get_effects")["grade"] == g
    s.set_effects(grade=[]); assert shot() != before  # se veía, y se puede quitar tras reabrir
    assert far(p, q) < .005, {k: round(math.dist(p[k], q[k]), 4) for k in p if math.dist(p[k], q[k]) > .002}


def test_animacion(a, b):
    s.set_fk(a, [s.FkTarget(bone="cf_j_spine02", rotation=[2, 0, 0])], relative=True)
    g, d = s.call("guides", id=a), dump(a)["fk"]
    t = [an.track("guideObjectRot", [(0, d[n]), (1, [d[n][0], d[n][1] + 15, d[n][2]]), (2, d[n])], a, g["fk"][n], n) for n in ("cf_j_head", "cf_j_spine02")]
    s.call("tl_load", xml=an.document(t, 2))

    def poses():
        out = []
        for x in (0, .4, 1, 1.7): s.call("tl_seek", time=x); out.append((bones(a), dump(a)["fk"]["cf_j_head"]))
        return out
    p = poses()
    assert abs(p[2][1][1] - p[0][1][1] - 15) < .5
    reopen()
    q = poses()
    assert max(far(x[0], y[0]) for x, y in zip(p, q)) < .005
    folder = TMP / "v"; folder.mkdir()
    assert s.call("record", dir=str(folder), fps=30, frames=5, prewarm=2, start=0, width=640, height=360) == 5
    assert len(list(folder.glob("*.png"))) == 5
    s.call("tl_clear", alias="mcp:")
    assert [x["alias"] for x in s.call("tl_info")["tracks"]] == ["mcp:torso"]
    fails(s.call, "tl_load", xml=an.document([an.track("guideObjectRot", [(0, [0, 0, 0])], a, "no/existe")], 2))


def pose(posture, gesture): return poses.search(posture=posture, gesture=gesture)[0]["path"]


def test_poses(a, b):
    top = poses.search("de pie, brazos cruzados, molesta")[:6]
    assert sum(p["posture"] == "de pie" and "brazos cruzados" in p["gesture"] and "molesta" in p["mood"] for p in top) >= 3
    assert len(s.find_poses("sentada en silla", limit=4)) == 2 and "total" in J(s.find_poses("zzzz"))
    before = bones(a)
    arms, base = pose("de pie", "brazos cruzados"), pose("sentada en silla", "manos juntas")
    s.load_pose(a, base); legs = bones(a)
    s.blend_pose(a, base, arms=arms)
    assert far({k: v for k, v in legs.items() if "leg" in k}, bones(a)) < .01
    s.undo(2)
    same(before, bones(a))
    fails(s.blend_pose, a, base)


def test_naturalidad(a, b):
    stand = pose("de pie", "brazos sueltos")
    s.load_pose(a, stand); s.load_pose(b, stand)
    r = J(s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above"))
    before = bones(b), bones(a)
    s.relax_pose(b, "shy", weight=1)
    now = bones(b)
    assert math.dist(before[0]["cf_j_hand_L"], now["cf_j_hand_L"]) < .015  # el contacto sigue en su sitio
    for k in ("cf_j_leg03_L", "cf_j_leg03_R"):  # los pies no patinan y quedan sobre el suelo
        assert math.dist(before[0][k][::2], now[k][::2]) < .01, (k, before[0][k], now[k])
    feet = next(f for f in s.call("check", floor=0)["feet"] if f["id"] == b)
    assert abs(feet["left_height"]) < .01 and abs(feet["right_height"]) < .01, feet
    assert .02 < math.dist(before[0]["cf_j_hips"], now["cf_j_hips"]) < .08
    s.undo(1)
    same(before, (bones(b), bones(a)), .003)
    off = J(s.look_at(b, point=[-3, 1.4, 1]))["head_angle_off"]
    assert off < 25, off
    # Un punto fuera de alcance del brazo, pero no del cuerpo.
    s.load_pose(a, stand)
    p = bones(a)["cf_j_arm00_R"]
    r = J(s.reach(a, "right_hand", point=[p[0] - .1, p[1] - .15, p[2] + .55], side="front"))
    assert r["body_lean"] > 0 and r["miss_distance"] < .02, r


def test_acabado(a, b):
    fx = lambda: {k: v for k, v in s.call("get_effects").items() if k != "map_has_time"}
    count = lambda: len(s.call("scene")["objects"])
    fx0, n0, wear0 = fx(), count(), dump(a)["clothes"]
    s.set_effects(grade=[.6, 1.2, .9, 1, .9, .8], line_width=.31)
    assert fx()["grade"].startswith("0.600") and fx() != fx0
    s.undo(); same(fx0, fx()); assert count() == n0
    s.frame_shot("dos_personajes", a, b)
    s.apply_look("noche_luna", a, dust=True)
    night, n1 = fx(), count()
    assert n1 > n0 and night["grade"]
    s.apply_look("noche_luna", a, dust=True); assert count() == n1  # repetir reemplaza, no acumula
    slot = next((i for i, x in enumerate(wear0["accessories"]) if x), None)
    s.set_clothes(a, indoor_shoes=not wear0["shoes"] == 0, accessories={slot: False} if slot is not None else {})
    wear1 = dump(a)["clothes"]; assert wear1 != wear0
    s.save_scene("acabado")
    s.undo(); assert dump(a)["clothes"] == wear0
    s.undo(2); same(fx0, fx()); assert count() == n0
    ids = J(s.apply_scene("acabado", move=[4, 0, 0]))["ids"]
    same(night, fx()); assert dump(ids["char1"])["clothes"] == wear1
    s.undo(); same(fx0, fx()); assert count() == n0
    for kind in ("primer_plano", "medio", "entero"):
        w = J(s.frame_shot(kind, a))["warnings"]
        assert not [x for x in w if "cortada" in x or "fuera" in x], (kind, w)


def test_motor(a, b):
    K, T = s.MotionKey, s.MotionTrack
    keys = lambda *v: [K(time=t, value=x) for t, x in v]
    info = lambda: s.call("tl_info")
    s.load_pose(a, pose("de pie", "brazos sueltos"))
    s.reach(b, "left_hand", target_id=a, body_part="right_hand")
    before = (bones(a), bones(b))
    # Una pista del usuario en la cabeza: se respeta y se avisa.
    head = s.call("guides", id=b)["fk"]["cf_j_head"]
    s.call("tl_load", xml=an.document([an.track("guideObjectRot", [(0, [0, 0, 0])], b, head, "x").replace("mcp:x", "mia")], 2))
    fails(s.add_keys, b, [T(target="cf_j_head", keys=keys((0, [0, 0, 0])))])
    assert "mia" in [t["alias"] for t in info()["tracks"]]
    s.call("undo", steps=1)
    # Balanceo del cuerpo: pies quietos, cierre exacto, y la mano ajena sigue a la que se mueve.
    sway = [T(target="body", keys=keys((0, [0, 0, 0]), (1, [.03, -.005, 0]))), T(target="cf_j_spine01", keys=keys((0, [0, 0, 0]), (1, [4, 3, 0])))]
    s.add_keys(a, sway, duration=2, loop=True)
    one = J(s.list_tracks())["tracks"]
    s.add_keys(a, sway, duration=2, loop=True)
    assert J(s.list_tracks())["tracks"] == one  # repetir no acumula ni duplica
    r = J(s.bake_contacts()); assert r["max_slip_mm"] < 5, r
    r = J(s.check_motion())
    assert r["loop_gap_mm"] < 2 and not [i for i in r["issues"] if i["type"] in ("jerk", "foot_slide", "contact_slip", "loop_open")], r
    s.call("tl_seek", time=1); mid = (bones(a), bones(b))
    assert .02 < math.dist(before[0]["cf_j_hips"], mid[0]["cf_j_hips"]) < .045
    s.call("tl_seek", time=0)
    # Guardar, reabrir y comparar a mitad de movimiento.
    n = len(info()["tracks"])
    s.undo(1); assert J(s.list_tracks())["tracks"] == one  # solo se deshizo bake_contacts
    s.undo(2)
    assert not J(s.list_tracks())["tracks"]
    assert far(before[0], bones(a)) < .003 and far(before[1], bones(b)) < .003
    s.add_keys(a, sway, duration=2, loop=True)
    s.call("tl_seek", time=1); mid = bones(a); s.call("tl_seek", time=0)
    # Los tirones se detectan.
    s.add_keys(a, [T(target="cf_j_head", keys=keys((0, [0, 0, 0]), (.05, [0, 60, 0]), (.1, [0, 0, 0])), ease="linear"),
                   T(target="cf_j_spine02", keys=keys((0, [0, 0, 0]), (.05, [25, 0, 0]), (.1, [0, 0, 0])), ease="linear")], loop=True)
    assert any(i["type"] == "jerk" for i in J(s.check_motion())["issues"])
    s.undo(1)
    assert J(s.clear_tracks(name="cf_j_spine"))["removed"] == 1
    s.undo(1)
    reopen()
    s.call("tl_seek", time=1); assert far(mid, bones(a)) < .005


def test_transicion(a, b):
    now = lambda t: (lambda r: dict(zip(r["names"], r["samples"][0]["bones"][str(a)])))(s.call("tl_sample", times=str(t)))
    s.load_pose(a, SIT); s.mark_posture(a, "A"); start = now(0)
    s.load_pose(a, pose("de pie", "brazos cruzados")); s.call("transform", id=a, position=[-.3, 0, .2])
    # Animar justo después de cargar una pose no debe cambiarla: antes los brazos quedaban en T.
    before = now(0)
    s.add_keys(a, [s.MotionTrack(target="cf_j_waist01", keys=[s.MotionKey(time=0, value=[0, 0, 0]), s.MotionKey(time=1, value=[0, 1, 0])])])
    knees = {"cf_j_leg01_L", "cf_j_leg01_R"}  # una pierna casi recta admite otra rodilla al activar FK e IK
    after = now(0)
    assert far({k: v for k, v in before.items() if k not in knees}, after) < .01 and far(before, after) < .04, far(before, after)
    s.undo(1); s.mark_posture(a, "B"); end = now(0)
    r = J(s.transition(a, "A", duration=1.5))
    assert far(start, now(0)) < .03 and far(end, now(r["duration"])) < .01, (far(start, now(0)), far(end, now(r["duration"])))
    jerks = [i for i in J(s.check_motion())["issues"] if i["type"] == "jerk"]
    assert not jerks, jerks
    fails(s.transition, a, "A"); fails(s.transition, b, "A")
    s.undo(1); assert far(end, now(0)) < .003


def test_gestos(a, b):
    for i in (a, b): s.load_pose(i, pose("de pie", "brazos sueltos"))
    now = lambda t: (lambda r: {c: dict(zip(r["names"], v)) for c, v in r["samples"][0]["bones"].items()})(s.call("tl_sample", times=str(t)))
    s.add_idle([a], "calm", 6, seed=3)
    ends = now(0)[str(a)], now(6)[str(a)]
    r = J(s.add_gesture(a, "wave", .5)); up = now(1.6)[str(a)]
    assert "missed_cm" not in r and up["cf_j_hand_R"][1] > up["cf_j_spine03"][1] + .1
    s.add_gesture(a, "nod", 3.5)
    assert far(ends[0], now(0)[str(a)]) < .004 and far(ends[1], now(6)[str(a)]) < .004  # empalma con el bucle
    shoulder = now(4.2)[str(b)]["cf_j_spine03"]
    s.undo(1); s.add_gesture(a, "touch", 3, target_id=b, body_part="left_shoulder")
    assert J(s.check_motion())["loop_gap_mm"] < 4
    s.add_speech(a, "Hola, ¿qué tal?", time=1)
    s.undo(1); s.animate_face(a, [s.FaceKey(time=1, expression="laughing")]); s.add_speech(a, "Hola, ¿qué tal?", time=2)
    f = s.full(a, [0, 1.09, 1.8, 6])
    assert f[1]["eyes_open"] < .15 and f[2]["mouth_open"] > .4 and abs(f[0]["mouth_open"] - f[3]["mouth_open"]) < .02
    fails(s.add_gesture, a, "nod", 5.5); fails(s.add_gesture, a, "drink"); fails(s.add_gesture, a, "point")
    s.export_video("x/bucle", width=320, height=180)
    v = J(s.export_video("x/gesto", loop=False, after="x/bucle", before="x/bucle", width=320, height=180))
    assert set(v["joins"]) == {"after", "before"} and "x_gesto_seguido" in v["renpy"], v


def test_vida(a, b):
    s.load_pose(a, pose("de pie", "brazos cruzados"))
    s.reach(b, "left_hand", target_id=a, body_part="right_shoulder")
    s.look_at(a, target_id=b, head=False)
    before, face = (bones(a), bones(b)), dump(a)["face"]
    s.add_keys(b, [s.MotionTrack(target="cf_j_head", keys=[s.MotionKey(time=0, value=[0, 0, 0]), s.MotionKey(time=2, value=[6, 0, 0])])], duration=4, loop=True)
    own = [t for t in J(s.list_tracks())["tracks"] if t["track"] == "cf_j_head"]
    r = J(s.add_idle(seed=5))
    tracks = J(s.list_tracks())["tracks"]
    assert r["duration"] == 4 and own[0] in tracks  # respeta lo ya animado
    assert {"eyes", "eyes_open", "body", "cf_j_spine02"} <= {t["track"] for t in tracks if t["id"] == a}
    assert not dump(a)["face"]["blink"]
    m = J(s.check_motion())
    assert m["loop_gap_mm"] < 2 and not [i for i in m["issues"] if i["type"] in ("jerk", "foot_slide", "loop_open")], m
    s.add_idle(seed=6); assert len(J(s.list_tracks())["tracks"]) <= len(tracks) + 6  # otra variante reemplaza a la anterior
    s.undo(2)
    assert [t["track"] for t in J(s.list_tracks())["tracks"]] == ["cf_j_head"] and dump(a)["face"] == face
    assert far(before[0], bones(a)) < .003 and far(before[1], bones(b)) < .003
    s.add_idle([a], "nervous", seed=5)
    v = J(s.export_video("x/uno", width=320, height=180))
    assert v["seconds"] == 4 and v["seam"] < 1.8 and Path(v["file"]).stat().st_size > 5000, v
    fails(s.export_video, "x/uno"); fails(s.export_video, "../x")


def test_referencia(a, b):
    chair = poses.search(legs="cruzadas, derecha encima")
    assert chair and all(p["posture"] == "sentada en silla" for p in chair)
    s.load_pose(a, chair[0]["path"]); s.load_pose(b, poses.search(legs="cruzadas, izquierda encima")[0]["path"])
    s.frame_shot("dos_personajes", a, b, angle=0)
    where = {o["id"]: o["position"] for o in s.call("scene")["objects"]}
    r = {o["id"]: o for o in J(s.align_to_image([s.ImageSpot(id=a, x=.3), s.ImageSpot(id=b, x=.7, y=.4)]))}
    assert abs(r[a]["x"] - .3) < .01 and abs(r[b]["x"] - .7) < .01 and abs(r[b]["y"] - .4) < .01, r
    s.undo(1); same(where, {o["id"]: o["position"] for o in s.call("scene")["objects"]})
    fails(s.align_to_image, [s.ImageSpot(id=9999, x=.5)])
    image, info = s.compare_reference()
    cast = J(info)["cast"]
    assert image.data and {c["id"] for c in cast} == {a, b} and cast[0]["face_at"][0] < cast[1]["face_at"][0]
    assert next(c for c in cast if c["id"] == a)["rodilla_mas_alta"] == "derecha", cast
    image.data and (TMP / "ref.jpg").write_bytes(image.data)
    s.compare_reference(str(TMP / "ref.jpg"), focus=[.2, .1, .6, .5]); fails(s.compare_reference, "no/existe.png"); fails(s.compare_reference, None, [.6, 0, .2, 1])
    eye = s.call("camera")["target"]
    s.look_at(a, point=[eye[0] + 3, eye[1], eye[2]], head=False)
    assert "cámara" in J(s.check_scene(None))["gaze"][str(a)]["eyes"]


def skirt_depth(a, cloth):
    """Metros que entra en la piel la tela de cada tira."""
    return s.skirt.Fall(s.call("skin", id=a, bone="cf_j_hips"), cloth).touching(cloth)


def test_avisos(a, b):
    s.load_pose(a, pose("de pie", "brazos sueltos"))
    assert J(s.set_ik(a, [s.IkTarget(bone="cf_j_hand_L", position=bones(a)["cf_j_hand_L"])]))["ok"]
    assert "cf_j_hand_L" in J(s.set_ik(a, [s.IkTarget(bone="cf_j_hand_L", position=[-3, 1, 0])]))["off_target"]
    s.load_pose(a, pose("de pie", "brazos sueltos"))
    tilted = lambda: [i for i in s.call("check")["issues"] if i["type"] == "torso" and i["id"] == a]
    assert not tilted()
    s.set_fk(a, [s.FkTarget(bone="cf_j_hips", rotation=[100, 0, 0])]); assert tilted()
    s.undo(1); assert not tilted()
    s.load_pose(a, poses.search(posture="sentada en silla")[0]["path"])
    s.set_fk(a, [s.FkTarget(bone="cf_j_index01_L", rotation=[0, 0, 5])])  # el primer retoque activa FK e IK, y eso ya mueve algún milímetro
    before = bones(a)
    top = s.skirt.thighs(s.call("skin", id=a, bone="cf_j_hips"))
    sunk = lambda: s.skirt.sunk(s.call("skirt", id=a), top)[0]
    left = []
    for length in ("short", "long"):
        r = J(s.drape_skirt(a, length)); left.append(r["sunk_mm"][1])
        if length == "short":
            cloth = s.call("skirt", id=a)
            loose = [r["loose_mm"][1], s.skirt.sunk(cloth, top)[2]]
            hang = {b["name"][-5:]: b["position"] for b in cloth["bones"]}
            for side in ("02", "06"):  # por la cadera cae hasta el asiento, no sale recta como un abanico
                assert hang[f"{side}_00"][1] - hang[f"{side}_02"][1] > .06, (side, hang[f"{side}_00"], hang[f"{side}_02"])
            deep = skirt_depth(a, cloth)
            assert max((d for strip, d in deep.items() if strip), default=0) < .04, deep  # los lados no atraviesan el muslo
        assert abs(sunk() - left[-1]) < .1, (sunk(), r)  # deja puesta la que ha elegido
        if length == "long":
            cloth = s.call("skirt", id=a)
            uneven, wide, hang, bump = s.skirt.Fall(s.call("skin", id=a, bone="cf_j_hips"), cloth).hem(cloth)
            assert hang < .5 and uneven < .2 and wide < .4 and bump < .01, (r, uneven, wide, hang, bump)  # cuelga pareja, no se abre ni hace bulto en medio
        assert r["covered"] == (not s.call("exposed", id=a)), r
        assert far(before, bones(a)) < .003  # la falda no mueve el cuerpo
    assert left[0] < 4 and abs(loose[0] - loose[1]) < 1 and loose[0] < 75, (left, loose)  # la falda de prueba es corta: ni atravesada ni inflada
    s.undo(1); assert abs(sunk() - left[0]) < .1, (sunk(), left)  # todos los intentos se deshacen de una vez
    s.undo(1)
    s.add_keys(a, [s.MotionTrack(target="cf_j_head", keys=[s.MotionKey(time=0, value=[0, 0, 0]), s.MotionKey(time=2, value=[6, 0, 0])])], duration=4, loop=True)
    assert J(s.check_scene())["animated"] == [a]


def test_parecido(a, b):
    s.load_pose(a, poses.search(legs="cruzadas, derecha encima")[0]["path"]); s.set_transform(a, rotation=[0, 25, 0])
    s.set_ik(a, [s.IkTarget(bone="cf_j_hand_L", position=bones(a)["cf_j_hand_L"])])
    s.frame_shot("entero", a)
    pic = str(TMP / "ref2.jpg"); (TMP / "ref2.jpg").write_bytes(s.capture(1600, 900).data)
    me = s.person(a); marks = s.reference.spots(me)
    like = lambda *m: J(s.compare_reference(pic, marks=list(m) or None)[1])["likeness"]["each"][0]
    r = like(s.PoseMarks(id=a, at=marks))
    assert r["score"] >= 98 and not r["bones"] and not r["joints"] and not r["swapped"], r
    s.set_ik(a, [s.IkTarget(bone="cf_j_hand_L", position=[-.03, .16, .05]), s.IkTarget(bone="cf_j_forearm01_L", position=[-.1, .05, 0])], relative=True)
    off = like(); assert off["score"] < r["score"] - 3, off  # recuerda las marcas de esa ruta
    for _ in range(3):
        fix = [s.IkTarget(bone=j["bone"], position=j["move"]) for j in like()["joints"] if j.get("bone", "").endswith(("hand_L", "forearm01_L"))]
        if fix: s.set_ik(a, fix, relative=True)
    back = like(); assert back["score"] > off["score"] + 2, (off["score"], back)
    swap = {k[:-1] + {"L": "R", "R": "L"}[k[-1]] if k[-2:-1] == "_" else k: v for k, v in marks.items()}
    assert like(s.PoseMarks(id=a, at=swap))["swapped"]
    fails(s.compare_reference, pic, None, [s.PoseMarks(id=9999, at=marks)]); fails(s.compare_reference, pic, None, [s.PoseMarks(id=a, at={"face": [3, 1]})])


def test_piel(a, b):
    for x in (a, b): s.load_pose(x, pose("de pie", "brazos sueltos"))
    s.set_transform(a, position=[-.2, 0, 0]); s.set_transform(b, position=[.2, 0, 0])
    r = J(s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above"))
    assert min(r["gaps_mm"].values()) > -10 and sum(abs(v) < 6 for v in r["gaps_mm"].values()) >= 3, r
    check = lambda: J(s.check_scene())
    c = check(); assert not [i for i in c["issues"] if i["type"] == "hand_contact" and i["id"] == b], c["issues"]
    assert any(h["id"] == b and h["on"] == a for h in c["hands"])
    s.set_transform(a, position=[0, 0, 0]); s.set_transform(b, position=[.1, 0, 0])
    assert any(i["type"] == "character_overlap" and "se hunde" in i["detail"] for i in check()["issues"])
    s.set_transform(a, position=[-2, 0, 0])
    assert not [i for i in check()["issues"] if i["type"] == "character_overlap"]
    foot = check()["feet"][0]["left_height"]
    s.set_transform(a, position=[-2, .1, 0]); assert abs(check()["feet"][0]["left_height"] - foot - .1) < .003
    s.load_pose(a, SIT); s.set_transform(a, position=[-2, -.8, 0])  # la pose viene a 80 cm del suelo
    seat = lambda: next(x["gap_mm"] for x in check()["seats"] if x["id"] == a)
    low = seat(); s.set_transform(a, position=[-2, -.7, 0]); assert abs(seat() - low - 100) < 4
    assert any(i["type"] == "seat" and i["id"] == a for i in check()["issues"])


def test_mejilla(a, b):
    s.set_transform(a, rotation=[0, 70, 0])
    on_face = lambda: [i for i in J(s.check_scene())["issues"] if i["type"] == "hand_contact" and i["id"] == a]
    for side, at in (("left", "hand_L"), ("right", "hand_R")):
        steps = J(s.undo(1))["remaining"]; s.set_transform(a, rotation=[0, 70, 0])
        r = J(s.rest_cheek(a, side)); g = r["gaps_mm"]
        assert r["problem"] is None and min(g.values()) > -4 and g["palm"] < 6, (side, r)
        assert sum(abs(g[f]) < 4 for f in ("index", "middle", "ring", "little")) >= 3, (side, g)
        assert math.dist(s.person(a)["world"][at], s.person(a)["world"]["chin"]) < .16
        assert not on_face(), (side, r, on_face())
        hand = bones(a)[f"cf_j_{at}"]
        s.set_ik(a, [s.IkTarget(bone=f"cf_j_{at}", position=[hand[0] + (.02 if side == "right" else -.02), hand[1] - .01, hand[2] + .01])])
        assert on_face(), side  # separada un par de centímetros: ya no se apoya
        s.undo(1)
        assert J(s.undo(1))["remaining"] == steps + 1  # todo rest_cheek es un solo undo


def test_matices(a, b):
    before = dump(a)
    s.detail_face(a, "holding_tears")
    now = dump(a)
    assert now["mix"]["eyebrows"]["frozen"] and abs(now["mix"]["eyebrows"]["weights"]["2"] - .8) < .01, now["mix"]
    assert now["shapes"] and any(p.endswith("cf_J_MayuMid_s_L") for p in now["bone_edits"])
    s.detail_face(a, "holding_tears")
    same(dump(a)["bone_edits"], now["bone_edits"], 1e-4)  # repetir no acumula
    s.set_expression(a, eyes_open=.4)  # solo la apertura: la mezcla sigue
    same(dump(a)["mix"], now["mix"], .01)
    s.undo(3)
    after = dump(a)
    for k in ("face", "mix", "shapes", "bone_edits"): same(after[k], before[k])
    s.detail_face(a, eyes={"sleepy": .5}, live=True)
    assert not dump(a)["shapes"] and not dump(a)["mix"]["eyes"]["frozen"]
    s.undo(1)
    assert not dump(a)["mix"]
    s.set_kkpe_rig(a, [s.ShapeValue(mesh="cf_O_face", name="kuti_face.f00_egao_op", weight=30)], [s.BoneChange(bone="cf_J_Mouth_L", move=[0, 3, 0])])
    assert dump(a)["shapes"]["cf_O_face"]["kuti_face.f00_egao_op"] == 30
    fails(s.set_kkpe_rig, a, [s.ShapeValue(mesh="cf_O_face", name="nada", weight=30)])
    fails(s.set_kkpe_rig, a, [], [s.BoneChange(bone="cf_j_spine01", turn=[0, 3, 0])])  # la postura se gira con set_fk
    s.set_expression(a, "smile")
    assert not dump(a)["shapes"].get("cf_O_face") and not dump(a)["bone_edits"]


def test_matices_guardados(a, b):
    s.detail_face(a, "smirk")
    now = dump(a)
    s.save_scene("matices", ids=[a], cards={a: A})
    s.set_expression(a, "neutral")
    s.apply_scene("matices", cast={"char1": a})
    for k in ("mix", "shapes", "bone_edits"): same(dump(a)[k], now[k], .01)


def test_matices_animados(a, b):
    s.detail_face(a, "bittersweet")
    fails(s.animate_face, a, [s.FaceKey(time=.5, expression="smile")])
    s.add_idle([a], duration=4)
    assert not dump(a)["mix"]["eyes"]["frozen"]  # suelta la mezcla para parpadear
    s.undo(1)
    assert dump(a)["mix"]["eyes"]["frozen"]
    s.set_expression(a, "neutral")
    s.animate_face(a, [s.FaceKey(time=.5, expression="smile", adjust={"mouth_corner_left": 1, "iris_size": .5})])
    rest_, path = dump(a)["bone_edits"], next(t["path"] for t in s.timeline()["tracks"] if t["alias"] == "mcp:cara cf_J_Mouth_L")
    s.call("tl_seek", time=1.0)
    assert dump(a)["bone_edits"][path]["position"] != rest_.get(path, {}).get("position")
    s.call("tl_seek", time=0)
    same(dump(a)["bone_edits"], rest_, 1e-4)


def tips(id): return {p: d["tip"] for p, d in s.call("physics", id=id).items() if d["active"] and d["kind"] == "hair"}  # la falda resbala sola sobre los muslos


def test_viento(a, b):
    time.sleep(2)  # la pose recién cargada aún mueve el pelo
    rest_, clean = tips(a), dump(a)["physics"]
    assert rest_, "la tarjeta de prueba no tiene pelo con física"
    s.set_wind(.5, "right", [a]); time.sleep(1.5)
    windy = tips(a)
    assert max(math.dist(windy[p], rest_[p]) for p in rest_) > .02
    s.set_physics([a], "stiff")  # cambiar el comportamiento no para el viento
    assert all("force" in dump(a)["physics"][p] for p in rest_); time.sleep(1.5)
    stiff = tips(a)
    assert sum(math.dist(stiff[p], rest_[p]) for p in rest_) < sum(math.dist(windy[p], rest_[p]) for p in rest_)  # la media: un mechón puede engancharse en el hombro
    s.set_wind(0, ids=[a])
    assert dump(a)["physics"] and not any("force" in e for e in dump(a)["physics"].values())
    s.set_physics([a], "normal"); assert dump(a)["physics"] == {}
    s.undo(4); same(dump(a)["physics"], clean); time.sleep(1)
    now = tips(a); left = {p[-30:]: round(math.dist(now[p], rest_[p]), 3) for p in rest_}; assert max(left.values()) < .05, left
    fails(s.set_physics, [a]); fails(s.set_physics, [a], "soft", strands=["nada"])


def test_viento_animado(a, b):
    s.add_idle([a], duration=4)
    n = len(J(s.list_tracks())["tracks"])
    r = J(s.set_wind(.5, "right", [a], animate=True))
    assert r["duration"] == 4 and r["tracks"] > 0
    s.set_wind(.3, "left", [a], animate=True)  # sustituye, no acumula
    assert len(J(s.list_tracks())["tracks"]) == n + r["tracks"]
    path = next(t["path"] for t in s.timeline()["tracks"] if t["alias"].startswith("mcp:viento"))
    seen = []
    for t in (0, 1, 2, 4):
        s.call("tl_seek", time=t); seen.append(dump(a)["physics"][path]["force"])
    assert math.dist(seen[0], seen[3]) < 1e-5 < math.dist(seen[0], seen[1]) + math.dist(seen[1], seen[2]), seen
    v = J(s.export_video("x/viento", width=320, height=180)); assert v["seconds"] == 4 and v["seam"] < 1.8, v
    s.undo(2); assert len(J(s.list_tracks())["tracks"]) == n and dump(a)["physics"] == {}


def test_kkpe_guardado(a, b):
    s.set_physics([a], "floaty"); s.fix_joints([a])
    now = dump(a); assert now["joints"]["crotch"] and now["physics"]
    s.save_scene("kkpe", ids=[a], cards={a: A})
    s.set_physics([a], "normal"); s.fix_joints([a], False, False)
    s.apply_scene("kkpe", cast={"char1": a})
    for k in ("physics", "joints"): same(dump(a)[k], now[k], 1e-4)


def link_count(id): return sum(len(l) for l in dump(id).get("links", {}).values())


def test_colisiones(a, b):
    s.set_transform(b, position=[.3, 0, 0]); time.sleep(1.5)
    s.set_wind(.5, "right", [a]); time.sleep(1.5)
    start = dump(a)["physics"]
    r = J(s.fix_clipping([a]))["characters"][str(a)]
    assert r["linked"] and r["sunk_cm"][1] <= r["sunk_cm"][0] + .3, r
    links = dump(a)["links"]
    who = {l.split("|")[0] for x in links.values() for l in x}
    assert who == {str(a), str(b)}, who
    n = link_count(a)
    s.fix_clipping([a], thicken=False); assert link_count(a) == n; s.undo()  # repetirlo no duplica
    s.undo(); assert link_count(a) == 0; same(dump(a)["physics"], start)
    s.fix_clipping([a], thicken=False); s.fix_clipping([a], reset=True); assert link_count(a) == 0


def test_colision_efecto(a, b):
    # Un cambio de radio o de colisionadores se nota aunque el pelo estuviera quieto (Performancer lo congela)
    time.sleep(2.5); rest_ = tips(a)
    s.set_physics([a], radius=.08, parts=["hair"]); time.sleep(1)
    now = tips(a); assert max(math.dist(now[p], rest_[p]) for p in rest_) > .01


def test_colisiones_guardado(a, b):
    s.set_transform(b, position=[.3, 0, 0]); time.sleep(1)
    s.fix_clipping([a], thicken=False); want = dump(a)["links"]
    assert want
    s.save_scene("choques", cards={a: A, b: B})
    s.undo(); assert link_count(a) == 0
    s.apply_scene("choques", cast={"char1": a, "char2": b})
    order = lambda links: {p: sorted(l) for p, l in links.items()}
    same(order(dump(a)["links"]), order(want))
    f = Path(J(s.save_studio_scene())["file"])  # y en la escena propia de CharaStudio
    try:
        s.open_studio_scene(f.name, backup=False); time.sleep(2)
        same(order(dump(a)["links"]), order(want))
    finally: f.unlink()


def test_kkpe_item(a, b):
    """Mover, animar, deshacer y guardar piezas de un ítem."""
    found, id = None, None
    for q in ("Fan", "Door", "Book", "Box", "Chest", "Umbrella", "Clock"):
        for it in J(s.find_items(q))["results"][:3]:
            id = s.call("add_item", group=it["group"], category=it["category"], no=it["no"])["id"]
            try: found = next((x["name"] for x in J(s.get_kkpe_rig(id))["bones"]), None)
            except s.ToolError: found = None
            if found: break
            s.undo(1)
        if found: break
    assert found, "ningún ítem con piezas"
    s.set_kkpe_rig(id, bones=[s.BoneChange(bone=found, move=[0, 50, 0], scale=[1.5, 1.5, 1.5])])
    edits = dump(id)["bone_edits"]; path = next(iter(edits)); assert abs(edits[path]["position"][1]) + abs(edits[path]["position"][0]) + abs(edits[path]["position"][2]) > 0
    s.save_scene("pieza", ids=[id], cards={}); s.undo(1); assert not dump(id)["bone_edits"]
    r = J(s.apply_scene("pieza"))
    again = [o for o in s.call("dump")["objects"] if o["kind"] == "item" and o["id"] != id][-1]; same(again["bone_edits"], edits, .001)
    s.animate_kkpe_rig(id, [s.RigKey(time=0, bones=[s.BoneChange(bone=found)]), s.RigKey(time=1, bones=[s.BoneChange(bone=found, turn=[0, 90, 0])])], duration=2)
    s.call("tl_seek", time=1); assert dump(id)["bone_edits"], "la pista no gira la pieza"
    s.call("tl_seek", time=0)
    s.animate_kkpe_rig(a, [s.RigKey(time=0, shapes=[s.ShapeValue(mesh="cf_O_face", name=n, weight=0) for n in ("kuti_face.f00_egao_op", "kuti_face.f00_def_op")]),
                           s.RigKey(time=1, shapes=[s.ShapeValue(mesh="cf_O_face", name=n, weight=60) for n in ("kuti_face.f00_egao_op", "kuti_face.f00_def_op")])], duration=2)
    s.call("tl_seek", time=1); assert abs(dump(a)["shapes"]["cf_O_face"]["kuti_face.f00_egao_op"] - 60) < 1 and len(J(s.list_tracks())["tracks"]) >= 3
    fails(s.set_kkpe_rig, a, [], [s.BoneChange(bone="cf_j_ana", scale=[2, 2, 2])])


def test_captura_nativa(a, b):
    name = f"mcp_prueba_{int(time.time())}"
    img, text = s.screenshot(name)
    f = Path(J(text)["file"])
    try:
        assert f.stem == name and f.is_file() and J(text)["size"][0] >= 640 and len(img.data) > 5000, text
        fails(s.screenshot, name); fails(s.screenshot, "../fuera")
    finally: f.unlink()


def map_state():
    d = s.call("dump")
    return {"map_edits": d["map_edits"], "map_copies": sorted(d["map_copies"], key=lambda c: c["position"]),
            "sizes": sorted(p["size"] for p in s.call("map_parts") if p["kind"] == "copy")}


def test_piezas_mapa(a, b):
    fails(s.find_map_parts)  # sin mapa
    s.set_map(40)
    parts = lambda: {p["id"]: p for p in s.call("map_parts")}
    first = parts()
    tree = next(p for p in first.values() if p["name"] == "o_kouen_ki_00_09")
    leaves = next(p for p in first.values() if p.get("parent") == tree["id"])
    assert any(r["name"].startswith("o_kouen_ki") and r["count"] == 13 for r in J(s.find_map_parts())["results"])
    assert J(s.find_map_parts("o_kouen_isu"))["total"] == 12
    assert tree["id"] in [p["id"] for p in J(s.find_map_parts(near=tree["base"], radius=1))["results"]]
    # Señalar: el árbol en el centro de la imagen, y la vista numerada
    s.set_camera(target=[tree["base"][0], 5, tree["base"][2]], rotation=[85, 0, 0], distance=9, fov=30)
    hit = J(s.pick_map_parts([[.5, .5]]))[0][0]
    assert hit["id"] == tree["id"] or hit["id"] == leaves["id"] and math.dist(hit["point"], [tree["base"][0], 5, tree["base"][2]]) < 6, hit
    assert len(s.find_map_parts(in_view=True)) == 2
    # Mover, escalar (con sus hojas), ocultar
    s.edit_map_parts([tree["id"]], move=[-3, 0, 1], size=.5, turn=90)
    now = parts()
    assert math.dist(now[tree["id"]]["base"], [tree["base"][0] - 3, 0, tree["base"][2] + 1]) < .02
    assert abs(now[leaves["id"]]["size"][1] / leaves["size"][1] - .5) < .01
    s.undo(1); same(parts(), first)
    s.edit_map_parts([tree["id"]], visible=False)
    assert all(h["id"] != hit["id"] for h in J(s.pick_map_parts([[.5, .5]]))[0])
    # Copias de una pieza oculta: se ven, se apoyan en el suelo y se deshacen de una vez
    new = J(s.copy_map_part(tree["id"], [s.Spot(position=[0, 0, 0], size=.5), s.Spot(position=[-4, 0, 3], turn=40)]))
    assert all(c["ground"] and abs(c["base"][1]) < .1 for c in new) and abs(new[0]["size"][1] / tree["size"][1] - .5) < .01, new
    s.edit_map_parts([new[0]["id"]], move=[1, 0, 0]); assert abs(parts()[new[0]["id"]]["base"][0] - 1) < .02
    fails(s.edit_map_parts, [a], move=[1, 0, 0]); fails(s.edit_map_parts, [tree["id"]])
    s.undo(3); same(parts(), first)


def test_piezas_guardado(a, b):
    s.set_map(40)
    parts = lambda: {p["id"]: p for p in s.call("map_parts")}
    first = parts()
    tree = next(p for p in first.values() if p["name"] == "o_kouen_ki_00_09")
    s.edit_map_parts([tree["id"]], visible=False)
    s.copy_map_part(tree["id"], [s.Spot(position=[0, 0, 0], size=.5), s.Spot(position=[-4, 0, 3], turn=40)])
    want = map_state()
    assert len(want["map_edits"]) == 1 and len(want["map_copies"]) == 2
    s.set_map(20); s.undo(1)  # al volver al mapa, sus cambios siguen
    same(map_state(), want)
    s.save_scene("mapa_prueba", cards={a: A, b: B})
    s.undo(2); same(parts(), first)
    s.apply_scene("mapa_prueba", cast={"char1": a, "char2": b}); same(map_state(), want)
    s.remove_object(s.call("map_parts")[-1]["id"]); assert len(s.call("dump")["map_copies"]) == 1
    # Escena propia de CharaStudio: ObjectMap devuelve las piezas y el plugin rellena las copias
    s.edit_map_parts([tree["id"]], move=[1, 0, 0])
    want = map_state()
    f = Path(J(s.save_studio_scene())["file"])
    try:
        s.open_studio_scene(f.name, backup=False)
        same(map_state(), want)
    finally: f.unlink()


if __name__ == "__main__":
    bad = 0
    for name, f in [(k, v) for k, v in list(globals().items()) if k.startswith("test_") and (len(sys.argv) < 2 or any(n in k for n in sys.argv[1:]))]:
        t = time.time()
        ids = setup()
        try: f(*ids); print("ok   ", name, round(time.time() - t, 1), "s", flush=True)
        except Exception as e: bad += 1; print("FALLA", name, type(e).__name__, str(e)[:500], *[f"línea {x.lineno}: {x.line}" for x in traceback.extract_tb(e.__traceback__)[1:3]], sep=" | ", flush=True)
    sys.exit(bad)
