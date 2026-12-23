"""Muestras de la fase 7. Uso: python tests/scenes7.py mesa|pared|retrato [carpeta] [alto]"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server as s

J, T = json.loads, time.time()
which, out, high = sys.argv[1], (sys.argv[2:] or ["fase7"])[0], int((sys.argv[3:] or [1080])[0])
size = dict(width=high * 16 // 9, height=high)


def say(*a): print(f"{time.time() - T:.0f}s", *a, flush=True)


s.open_studio_scene(backup=False)
ids = J(s.apply_scene(f"final_{which}"))["ids"]
if which == "mesa":
    a, b = ids["char1"], ids["char2"]
    s.add_idle([a], "happy", 7, seed=11); s.add_idle([b], "calm", seed=12)
    say(s.export_video(f"{out}/mesa_bucle", **size))
    say(s.add_gesture(a, "drink", 2.0, 4.6, target_id=ids["item1"]))
    say(s.add_speech(b, "¿Qué tal está el café?", time=.3)); say(s.add_gesture(b, "nod", 4.9))
    say(s.check_motion())
    say(s.export_video(f"{out}/mesa_cafe", loop=False, after=f"{out}/mesa_bucle", before=f"{out}/mesa_bucle", **size))
if which == "pared":
    a, b = ids["char1"], ids["char2"]
    s.add_idle([a], "shy", 7, seed=11); s.add_idle([b], "calm", seed=12)
    say(s.export_video(f"{out}/pared_bucle", **size))
    say(s.animate_face(b, [s.FaceKey(time=.6, expression="smile")])); say(s.animate_face(a, [s.FaceKey(time=2.6, expression="happy")]))
    say(s.add_speech(b, "¡Hola, Emma! ¿Vienes a comer?", time=.8)); say(s.add_gesture(b, "wave", .4))
    say(s.add_gesture(a, "nod", 3.6)); say(s.add_speech(a, "¡Claro, vamos!", time=4.0))
    say(s.check_motion())
    say(s.export_video(f"{out}/pared_saludo", loop=False, after=f"{out}/pared_bucle", before=f"{out}/pared_bucle", **size))
if which == "retrato":
    a = ids["char1"]
    s.add_idle([a], "happy", 5, seed=11); s.mark_posture(a, "antes")
    say(s.export_video(f"{out}/retrato_bucle", **size))
    s.clear_tracks()
    s.load_pose(a, s.poses.search(posture="de pie", gesture="brazos cruzados")[0]["path"])
    s.set_expression(a, "pouting" if "pouting" in s.EXPRESSIONS else "angry")
    cam = s.call("scene")["camera"]  # sigue mirando a cámara, ahora con mala cara
    eye = s.ge.add(cam["target"], s.ge.turn(s.an.quaternion(cam["rotation"]), [0, 0, -cam["distance"]]))
    s.look_at(a, point=eye, tilt=6)
    s.add_idle([a], "angry", 5, seed=12); s.mark_posture(a, "despues")
    say(s.export_video(f"{out}/retrato_brazos", **size))
    s.clear_tracks()
    say(s.transition(a, "antes", "despues", 1.5)); say(s.check_motion())
    say(s.export_video(f"{out}/retrato_cambio", loop=False, after=f"{out}/retrato_bucle", before=f"{out}/retrato_brazos", **size))
