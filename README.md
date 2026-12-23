# CharaStudio MCP

Controla la escena abierta en CharaStudio (Koikatsu) desde Claude.

    Claude <-stdio-> server.py <-TCP 127.0.0.1-> CharaStudioMcp.cs (dentro de CharaStudio)

## Instalación

1. Copia `plugin/CharaStudioMcp.cs` a `<Koikatsu>/scripts/` (requiere BepInEx ScriptLoader).
   Si CharaStudio está abierto, se recarga solo al cambiar el archivo.
2. `python -m venv .venv` y `.venv\Scripts\python -m pip install -r requirements.txt`
3. Abre Claude Code en esta carpeta: `.mcp.json` ya registra el servidor.

ScriptLoader solo lo carga en CharaStudio (`#proc_filter`): el juego principal se lo salta.

Para desinstalarlo, borra `<Koikatsu>/scripts/CharaStudioMcp.cs`.

## Herramientas

| Herramienta | Uso |
|---|---|
| `list_scene`, `new_scene` | Objetos y cámara; empezar de cero guardando copia de lo que haya |
| `find_files`, `add_character` | Buscar y agregar personajes (`/female/`, `/male/`) |
| `find_items`, `add_item` | Buscar y agregar ítems, incluidos los de mods |
| `set_transform`, `remove_object` | Mover, rotar, escalar; quitar lo que agregó el MCP |
| `find_poses`, `blend_pose` | Buscar en el catálogo con miniaturas; combinar piernas, torso y brazos de varias poses |
| `relax_pose` | Actitud, peso en una pierna y dedos en reposo |
| `load_pose`, `get_rig`, `set_ik`, `set_fk` | Cargar una pose y ajustarla |
| `place_relative`, `sit_on` | Colocar a un personaje respecto a otro o en un asiento |
| `reach` | Llevar una mano o pie a otro personaje, un ítem o un punto |
| `look_at` | Dirigir la mirada, repartida entre ojos, cabeza y torso |
| `set_expression` | Expresión completa o por partes: cejas, ojos, boca, rubor, lágrimas |
| `set_hand` | Pose de los dedos: puño, señalar, agarrar... |
| `attach`, `detach` | Sujetar un objeto a la mano, la espalda, otro ítem... |
| `add_light`, `set_light` | Luces direccionales, puntuales y focos |
| `find_maps`, `set_map` | Escenarios |
| `refresh_contacts` | Repetir los contactos de `reach` después de mover algo |
| `check_scene` | Avisar de choques, contactos perdidos, articulaciones forzadas y pies sin apoyo |
| `save_scene`, `find_scenes`, `apply_scene` | Escenas y poses de grupo reutilizables, con otro reparto si se quiere |
| `save_studio_scene` | Guardar la escena como archivo propio de CharaStudio |
| `export_image` | Exportar a WebP en la carpeta de imágenes de Wired Dreams, con fondo o transparente |
| `add_keys` | Animar huesos, manos, pies, cuerpo, ojos, boca o cámara con claves de Timeline |
| `bake_contacts` | Hacer que manos y pies sigan a su apoyo durante el movimiento |
| `add_idle` | Bucle vivo: respiración, balanceo, parpadeo, mirada, cabeza y dedos, según el ánimo |
| `add_gesture` | Asentir, negar, encogerse de hombros, reír, saludar, señalar, tocar, explicar, pensar, beber... encima del bucle |
| `animate_face`, `add_speech` | Cambios de expresión graduales y boca que sigue un texto o una voz grabada |
| `mark_posture`, `transition` | Pasar de una postura a otra, con pasos si cambian los pies |
| `export_video` | WebM VP8 a 30 fps como los del juego, con costura limpia; también transparente |
| `list_tracks`, `clear_tracks`, `preview` | Ver y quitar pistas del MCP; reproducir |
| `capture_motion`, `check_motion` | Hoja de instantes; tirones, pies que patinan, contactos que resbalan y cierre del bucle |
| `undo` | Deshacer hasta 30 cambios del MCP |
| `frame_shot` | Encuadre calculado: primer plano, medio, entero, dos personajes, sobre el hombro, primera persona. `options` devuelve seis tomas para elegir |
| `apply_look` | Estilo de luz completo según personaje y cámara; con `dust`, motas de luz |
| `set_effects`, `list_filters` | Efectos sueltos: corrección de color, línea, sombras, bloom, niebla, desenfoque... |
| `add_props`, `drop_item` | Vestir una mesa con objetos; apoyar un ítem en lo que tenga debajo |
| `set_clothes` | Conjunto, calzado y accesorios |
| `set_camera`, `capture` | Encuadrar y ver el resultado |
| `capture_views` | Frente, lado, atrás y arriba en una sola imagen |

Orden recomendado: pose, colocación, contactos, miradas y revisión con `check_scene` y `capture_views`.

## Recetas

Pídelas con tus palabras; entre paréntesis, lo que Claude usa por debajo.

1. **Imagen fija.** «Asmon sentado a la mesa de la cafetería, cansado, mirando a Emma; plano medio, luz de tarde.»
   (`find_poses` → `load_pose` → `sit_on` → `relax_pose` → `look_at` → `set_expression` → `frame_shot` → `apply_look` → `check_scene` → `export_image`)
2. **Bucle vivo.** «Dale vida a esta escena en un bucle de 6 segundos.» (`add_idle` → `check_motion` → `export_video`)
3. **Gesto entre bucles.** «Que salude y diga "¡Hola!", y vuelva al bucle.»
   (`animate_face` → `add_speech` → `add_gesture` → `export_video` con `after` y `before`)
4. **Cambio de postura.** «Que se levante y se cruce de brazos, molesta.»
   (`mark_posture` en cada postura con su bucle → `clear_tracks` → `transition` → `export_video`)
5. **Repetir con otro reparto.** «Guarda esta escena y hazla con otros dos personajes.» (`save_scene` → `apply_scene` con `cast`)
6. **Retocar a mano.** Abre Timeline en CharaStudio: las pistas `mcp:` son editables. Después, `check_motion` y `export_video`.
7. **Llevarlo al juego.** Los vídeos se quedan en `videos/` hasta que lo pidas (`to_game=True`). Pega en tu `.rpy` la línea que devuelve.

Si algo falla: «undo» deshace; «No se pudo hablar con CharaStudio» significa que está cerrado o cargando. En sesiones largas guarda
de vez en cuando con `save_studio_scene`: una vez CharaStudio se cerró solo con la memoria del PC casi llena, sin causa aclarada.

## Notas

- El plugin escucha solo en 127.0.0.1, con puerto y token nuevos en cada carga
  (`BepInEx/config/CharaStudioMcp.endpoint`).
- Las escenas de `save_scene` son JSON en `scenes/` (cambia la carpeta con `SCENES_DIR`). Guardan también ropa y
  efectos, pero no carpetas ni animación de ítems; `save_studio_scene` sí guarda todo.
- CharaStudio olvida la tarjeta de cada personaje al reabrir una escena suya: pásalas a `save_scene` en `cards`.
- `export_image` nunca sobrescribe. La carpeta se cambia con `EXPORT_DIR`.
- `remove_object` olvida lo que agregó si el plugin se recarga.
- FK e IK funcionan a la vez (requiere el plugin KK_FKIK). CharaStudio aplica el FK del cuerpo
  después del IK y lo pisa, así que el plugin escribe esas rotaciones justo antes del IK. Al hacerlo deja en
  Timeline una pista desactivada, `mcp:torso`, que se guarda con la escena y reactiva el ajuste al abrirla.
  Sin este plugin, esas escenas se ven con el torso y los brazos cambiados.
- `load_pose` congela la animación de base: si no, cadera y piernas derivan varios centímetros.
- Los contactos no se actualizan solos: si mueves a un personaje, usa `refresh_contacts`.
- `reach` no evita que un brazo atraviese un cuerpo o un mueble; `check_scene` lo avisa.
- `check_scene` aproxima los cuerpos con cápsulas: no ve ropa, pelo ni dedos.
- El historial de `undo` y los contactos se pierden al recargar el plugin o cerrar CharaStudio.
- `load_pose` suelta la falda para que caiga con su física, en vez de los valores fijos de la pose.
- `list_scene` omite las piezas del mapa (ObjectMap las agrega como objetos); `check_scene` sí las revisa.
- Los nombres de expresiones y manos salen de tablas en `server.py`: CharaStudio solo usa números.
- El compilador de ScriptLoader falla con `foreach` sobre `Dictionary.Values`; recorre los pares.
- `dev.sh` comprueba que el plugin compila, lo instala y espera la recarga.
- Los cambios del MCP a posiciones y huesos no entran en el Ctrl+Z de CharaStudio: usa `undo`.

## Poses

Orden recomendado: `find_poses` → `load_pose` o `blend_pose` → `sit_on` → `relax_pose` → `reach` → `look_at` →
`set_expression` → `check_scene` y mirar la captura.

`catalog/poses.json` tiene las poses revisadas a la vista, sin las sexuales. Para agregar otras, inclúyelas en
`catalog_build.py` (captura y mide; se puede interrumpir y seguir), anótalas en `catalog_tag.py` y ejecuta ambos.
`needs: pared` marca las que se caerían sin apoyo. Las actitudes y los dedos en reposo están en `poses.py`.

## Luz y encuadre

Encuadra primero (`frame_shot`) y aplica el estilo después (`apply_look`): las luces dependen de la cámara. Los estilos,
los encuadres y los conjuntos de objetos están en `looks.py`; sus valores base salen de escenas reales del usuario
(sin bloom, línea marcada, sombra nítida).

Las luces del Studio no afectan a los mapas, así que la tarde y la noche se logran corrigiendo el color de toda la imagen
(`grade`), encima del filtro activo. Se guarda en la escena como una carpeta llamada `mcp:color ...`: bórrala para quitarla.
Sin este plugin la escena abre igual, pero sin esa corrección.

El aviso de cara tapada no ve el pelo, y el de fondo vacío es una estimación: mira siempre la captura.

## Animación

Orden: escena lista → `add_keys` (con `loop=True` para un bucle) → `bake_contacts` → `check_motion` y `capture_motion`.

- Son pistas normales de Timeline, con alias `mcp:...`, que puedes editar. Las tuyas nunca se tocan: si ya tienes una en el
  mismo hueso, `add_keys` avisa en vez de reemplazarla.
- Al mover el torso se crean pistas `mcp:sigue ...`: los objetivos IK de hombros y muslos lo clavarían. Si cambias a mano
  claves del torso o del contacto en Timeline, repite `bake_contacts` para recalcularlas.
- Los valores son relativos a la postura de partida. Si reinicias el servidor, la partida pasa a ser la primera clave.
- `ease="flow"` crea una clave cada 0,1 s; es suave, pero más incómodo de editar a mano.
- `undo` incluye las pistas del MCP. `clear_tracks` vuelve antes al instante 0.
- `animation.py` escribe el XML. El comando interno `record` graba cuadro a cuadro con reloj fijo y `ffmpeg` lo convierte a WebM.

### Bucles vivos

`add_idle` (en `idle.py`) da a cada componente sus propios huesos y pocas claves, para retocarlo por separado: el pecho en
`cf_j_spine02` y hombros, el balanceo en `body` y `cf_j_spine01`, la cabeza en `cf_j_head`. Las manos que ya descansan sobre
el propio cuerpo quedan fijadas a él. Apaga el parpadeo automático, que al ser aleatorio rompería el bucle.

`export_video` graba en `videos/` y solo con `to_game=True` en `game/video`. Los transparentes llevan la máscara al lado
(`side_mask=True` en Ren'Py); ambos tipos están comprobados en Ren'Py 8.5.2. `tests/loops.py` genera los tres de muestra.
La animación no se guarda con `save_scene`: usa `save_studio_scene`.

### Gestos, habla y cambios de postura

Orden para una conversación: `add_idle` en cada personaje → `export_video` (el bucle) → `animate_face` → `add_speech` y `add_gesture` →
`export_video(loop=False, after=bucle, before=bucle)`. Como los gestos se suman al bucle y vuelven a él, el clip empieza y acaba en el
mismo cuadro. La salida incluye la imagen de Ren'Py que reproduce el gesto y sigue con el bucle.

Para cambiar de postura: con cada una y su `add_idle`, `mark_posture` y exportar su bucle; `clear_tracks(id)` y `transition(id, "a", "b")`.
Los gestos están en `gestures.py`: `BODY` son giros por fracción del gesto y `ARMS`, posturas de la muñeca que se resuelven con el brazo real.
Límites: no camina (máximo 1,2 m de cadera), y ni el rubor ni las lágrimas se animan. `tests/scenes7.py` genera las muestras.

La línea `Movie(...)` lleva `group=` con el nombre de la carpeta: sin él, Ren'Py muestra un cuadro negro al pasar de un
vídeo a otro. Guarda en la misma carpeta los vídeos que se encadenan.

## Pruebas

`.venv\Scripts\python tests/run.py [nombre]` con CharaStudio abierto (unos diez minutos; ejecuta una por nombre para ir más rápido). Trabajan en una escena
nueva; la que tengas abierta se guarda antes en `UserData/studio/scene/_mcp_copias`.
`tests/baseline.py` monta las tres escenas de comparación; `tests/before/` guarda cómo se veían antes de mejorar.
`tests/improved.py` las monta con las herramientas de naturalidad.
`tests/finished.py` les da luz y encuadre.
`references.json` lista las capturas que marcan la calidad buscada.
