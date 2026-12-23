"""Las tres escenas de comparación con el acabado de la fase 4 (guardadas como final_*).
Uso: python tests/finished.py <carpeta> [retrato,mesa,pared]   Parte de las mejor_* de improved.py."""
import base64, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server as s

out, which = sys.argv[1], sys.argv[2].split(",") if len(sys.argv) > 2 else ["retrato", "mesa", "pared"]
J = json.loads


def done(n):
    time.sleep(1.5)  # que el polvo llegue a repartirse
    open(f"{out}/final_{n}.png", "wb").write(base64.b64decode(s.call("render", width=1280, height=720)))
    s.save_scene(f"final_{n}", "Escena de comparación con luz y encuadre", ["fase4"], overwrite=True)
    print(n, J(s.check_scene())["framing"], flush=True)


for n in which:
    s.open_studio_scene(backup=False)
    ids = J(s.apply_scene(f"mejor_{n}"))["ids"]
    a, b = ids["char1"], ids.get("char2")
    if n == "retrato":
        s.frame_shot("medio", a, angle=8, tightness=1.08, blur_background=True); s.apply_look("interior_dia", a)
    if n == "mesa":
        s.add_props("cafe_para_dos", [.55, .9, -.12])
        s.frame_shot("dos_personajes", a, b, angle=0, pitch=7, tightness=1.08); s.apply_look("atardecer", a)
    if n == "pared":
        s.frame_shot("dos_personajes", a, b, angle=20, pitch=4, tightness=1.2, blur_background=True); s.apply_look("noche_lampara", a, dust=True)
    done(n)
