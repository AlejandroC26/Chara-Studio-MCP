# CharaStudio MCP

Controla la escena abierta en CharaStudio (Koikatsu) desde un agente de IA: Claude, Codex, Cursor, VS Code, Gemini,
Antigravity o cualquier otro cliente [MCP](https://modelcontextprotocol.io) que admita servidores locales (stdio).

    Agente <-stdio-> server.py <-TCP 127.0.0.1-> CharaStudioMcp.cs (dentro de CharaStudio)

[Instalación](#instalación) · [Conectar tu agente](#conectar-tu-agente) · [Herramientas](#herramientas) · [Recetas](#recetas)

## Instalación

Necesitas:

- Windows y Koikatsu con CharaStudio y BepInEx, con los plugins **ScriptLoader** (carga el puente), **Timeline** (animación) y **KKPE** (expresiones detalladas, viento, física y piezas de ítems).
- Python (probado con 3.14).
- `ffmpeg` en el PATH, para exportar vídeo y leer audio.

El agente debe ejecutarse en el mismo PC que CharaStudio.

1. Descarga el proyecto e instala las dependencias:

   ```powershell
   git clone https://github.com/AlejandroC26/Chara-Studio-MCP.git
   cd Chara-Studio-MCP
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

2. Copia `plugin/CharaStudioMcp.cs` a `<Koikatsu>/scripts/`. Si CharaStudio está abierto, se recarga solo al cambiar el archivo.
3. [Conecta tu agente](#conectar-tu-agente).
4. Abre CharaStudio y pide: «Lista los objetos de la escena». Debe usar `list_scene`.

ScriptLoader solo lo carga en CharaStudio (`#proc_filter`): el juego principal se lo salta.
Para desinstalarlo, borra `<Koikatsu>/scripts/CharaStudioMcp.cs` y quita el servidor de tu agente.

### Variables de entorno

| Variable | Para qué | Si no la defines |
|---|---|---|
| `KOIKATSU_DIR` | Carpeta de Koikatsu | `D:\Juegos\Koikatsu` |
| `EXPORT_DIR` | Destino de `export_image` | Una carpeta del PC del autor: **defínela** |
| `VIDEO_DIR` | Destino de `export_video` con `to_game=True` | Una carpeta del PC del autor: **defínela** |
| `DRAFTS_DIR` | Vídeos de borrador | `videos/` en este proyecto |
| `SCENES_DIR` | Escenas de `save_scene` | `scenes/` en este proyecto |

## Conectar tu agente

En todos los casos se registra lo mismo: el Python del entorno virtual, `server.py` y las variables. Cambia `C:\ruta\a\...` por
tus rutas, siempre absolutas. En JSON las barras van dobles (`\\`). Después, reinicia el agente.

### Configuración común (`mcpServers`)

La usan Claude Code, Claude Desktop, Cursor, Gemini CLI y Cline. También está en [.mcp.json.example](.mcp.json.example).

```json
{
  "mcpServers": {
    "charastudio": {
      "command": "C:\\ruta\\a\\Chara-Studio-MCP\\.venv\\Scripts\\python.exe",
      "args": ["C:\\ruta\\a\\Chara-Studio-MCP\\server.py"],
      "env": {
        "KOIKATSU_DIR": "C:\\ruta\\a\\Koikatsu",
        "EXPORT_DIR": "C:\\ruta\\a\\exportados\\imagenes",
        "VIDEO_DIR": "C:\\ruta\\a\\exportados\\video"
      }
    }
  }
}
```

Si el archivo ya tiene otros servidores, agrega solo la entrada `charastudio` dentro de `mcpServers`.

| Agente | Dónde ponerla |
|---|---|
| Claude Code | `.mcp.json` en la carpeta del proyecto, o el comando de abajo |
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` (Configuración → Desarrollador → Editar configuración) |
| Cursor | `.cursor/mcp.json` en el proyecto, o `~/.cursor/mcp.json` para todos |
| Gemini CLI | `.gemini/settings.json` en el proyecto, o `~/.gemini/settings.json` para todos |
| Cline | Botón «Configure MCP Servers» de la extensión |

`~` es tu carpeta de usuario (`%USERPROFILE%`).

### Claude Code

Para tenerlo en todos tus proyectos:

```powershell
claude mcp add --scope user --env KOIKATSU_DIR=C:\ruta\a\Koikatsu --env EXPORT_DIR=C:\ruta\a\exportados\imagenes --env VIDEO_DIR=C:\ruta\a\exportados\video --transport stdio charastudio -- C:\ruta\a\Chara-Studio-MCP\.venv\Scripts\python.exe C:\ruta\a\Chara-Studio-MCP\server.py
```

Solo para esta carpeta: copia `.mcp.json.example` como `.mcp.json` y pon tus rutas (git lo ignora). Comprueba la conexión con `/mcp`.

### VS Code (GitHub Copilot)

Paleta de comandos → `MCP: Add Server`, o crea `.vscode/mcp.json`. Aquí la clave es `servers`:

```json
{
  "servers": {
    "charastudio": {
      "type": "stdio",
      "command": "C:\\ruta\\a\\Chara-Studio-MCP\\.venv\\Scripts\\python.exe",
      "args": ["C:\\ruta\\a\\Chara-Studio-MCP\\server.py"],
      "env": {
        "KOIKATSU_DIR": "C:\\ruta\\a\\Koikatsu",
        "EXPORT_DIR": "C:\\ruta\\a\\exportados\\imagenes",
        "VIDEO_DIR": "C:\\ruta\\a\\exportados\\video"
      }
    }
  }
}
```

Las versiones recientes prefieren un `.mcp.json` en la raíz, con la configuración común. Úsalo en el modo agente.

### OpenAI Codex

En `~/.codex/config.toml`. Las comillas simples evitan duplicar las barras:

```toml
[mcp_servers.charastudio]
command = 'C:\ruta\a\Chara-Studio-MCP\.venv\Scripts\python.exe'
args = ['C:\ruta\a\Chara-Studio-MCP\server.py']
startup_timeout_sec = 30
tool_timeout_sec = 600

[mcp_servers.charastudio.env]
KOIKATSU_DIR = 'C:\ruta\a\Koikatsu'
EXPORT_DIR = 'C:\ruta\a\exportados\imagenes'
VIDEO_DIR = 'C:\ruta\a\exportados\video'
```

No quites `tool_timeout_sec`: por defecto Codex corta a los 60 segundos y exportar un vídeo puede tardar más.

### Google Antigravity

En `~/.gemini/config/mcp_config.json` (todos los proyectos). En Antigravity IDE también se abre desde el panel del agente:
**… → MCP Servers → Manage MCP Servers → View raw config**. Es la configuración común más `timeoutSeconds`:

```json
{
  "mcpServers": {
    "charastudio": {
      "command": "C:\\ruta\\a\\Chara-Studio-MCP\\.venv\\Scripts\\python.exe",
      "args": ["C:\\ruta\\a\\Chara-Studio-MCP\\server.py"],
      "env": {
        "KOIKATSU_DIR": "C:\\ruta\\a\\Koikatsu",
        "EXPORT_DIR": "C:\\ruta\\a\\exportados\\imagenes",
        "VIDEO_DIR": "C:\\ruta\\a\\exportados\\video"
      },
      "timeoutSeconds": 600
    }
  }
}
```

Sin `timeoutSeconds`, Antigravity corta cada herramienta a los 3 minutos. Más detalles en
[su documentación](https://antigravity.google/docs/mcp).

### OpenCode

En `opencode.json`. El comando es una sola lista y las variables van en `environment`:

```json
{
  "mcp": {
    "servers": {
      "charastudio": {
        "type": "local",
        "command": ["C:\\ruta\\a\\Chara-Studio-MCP\\.venv\\Scripts\\python.exe", "C:\\ruta\\a\\Chara-Studio-MCP\\server.py"],
        "environment": {
          "KOIKATSU_DIR": "C:\\ruta\\a\\Koikatsu",
          "EXPORT_DIR": "C:\\ruta\\a\\exportados\\imagenes",
          "VIDEO_DIR": "C:\\ruta\\a\\exportados\\video"
        }
      }
    }
  }
}
```

Es el formato de la versión 2; si usas una anterior, mira [su documentación](https://opencode.ai/docs/mcp-servers/).

### Otros agentes

Sirve cualquiera que admita servidores MCP por **stdio**: indica el mismo comando, argumento y variables. Los que solo aceptan
servidores remotos por URL no pueden conectarse directamente.

El agente necesita ver imágenes para revisar las capturas. Con uno que solo lea texto podrás mover cosas, pero no comprobar el resultado.

Conecta un solo agente a la vez: si dos trabajan al mismo tiempo, ambos modifican la misma escena abierta.

### Si no conecta

| Síntoma | Qué revisar |
|---|---|
| El agente no muestra el servidor | Rutas absolutas, barras dobles en JSON y reiniciar el agente |
| `ModuleNotFoundError` | `command` debe apuntar al Python de `.venv`, no al del sistema |
| «CharaStudio no está abierto o el plugin no cargó» | CharaStudio abierto, el `.cs` en `<Koikatsu>/scripts/` y `KOIKATSU_DIR` correcto |
| «Falta ffmpeg en el PATH» | Instalar ffmpeg y reiniciar el agente |
| Se corta al exportar vídeo | Subir el límite de tiempo por herramienta del agente, o probar a 960x540 |
| Avisa de demasiadas herramientas | Son 77: desactiva otros servidores MCP |

## Herramientas

| Herramienta | Uso |
|---|---|
| `list_scene`, `new_scene` | Objetos y cámara; empezar de cero guardando copia de lo que haya |
| `find_files`, `add_character` | Buscar y agregar personajes (`/female/`, `/male/`) |
| `find_items`, `add_item` | Buscar y agregar ítems, incluidos los de mods |
| `set_transform`, `remove_object` | Mover, rotar, escalar; quitar lo que agregó el MCP |
| `find_poses`, `blend_pose` | Buscar en el catálogo con miniaturas; combinar piernas, torso y brazos de varias poses |
| `compare_reference` | Referencia y captura con la misma cuadrícula y ficha medida; con `marks`, nota de parecido y qué hueso mover |
| `align_to_image` | Mover personajes hasta que su cara, pecho o cadera caiga en un punto del encuadre |
| `drape_skirt` | Colocar la falda de alguien sentado sobre sus muslos, midiendo que no la atraviesen ni se vea ropa interior |
| `relax_pose` | Actitud, peso en una pierna y dedos en reposo |
| `load_pose`, `get_rig`, `set_ik`, `set_fk` | Cargar una pose y ajustarla |
| `place_relative`, `sit_on` | Colocar a un personaje respecto a otro o en un asiento |
| `reach` | Llevar una mano o pie a otro personaje, un ítem o un punto; la mano se cierra hasta tocar la piel o la ropa |
| `rest_cheek` | Apoyar la mejilla en la propia mano, midiendo la piel para tocar sin atravesar |
| `look_at` | Dirigir la mirada, repartida entre ojos, cabeza y torso |
| `set_expression` | Expresión completa o por partes: cejas, ojos, boca, rubor, lágrimas |
| `detail_face` | Expresiones detalladas con KKPE: mezcla varias a la vez y afina cejas, párpados, iris y labios, cada lado por separado |
| `get_kkpe_rig`, `set_kkpe_rig` | Modo avanzado de KKPE: ver y cambiar cualquier hueso o blend shape de la cara, el pelo, la ropa, los accesorios o un ítem |
| `animate_kkpe_rig` | Animar esos huesos y blend shapes: una tapa que se abre, una cola, una mueca concreta |
| `set_wind` | Viento constante o con ráfagas en bucle sobre el pelo, los colgantes y la ropa suelta |
| `list_physics`, `set_physics` | Cómo se mueven: ligeros, suaves, mojados, rígidos o congelados, y ajuste fino por mechón |
| `fix_clipping` | Que el pelo, los colgantes y la ropa suelta no atraviesen manos, brazos, cuerpo ni a otros personajes |
| `fix_joints` | Corrección de caderas y tobillos de KKPE |
| `set_hand` | Pose de los dedos: puño, señalar, agarrar... |
| `attach`, `detach` | Sujetar un objeto a la mano, la espalda, otro ítem... |
| `add_light`, `set_light` | Luces direccionales, puntuales y focos |
| `find_maps`, `set_map` | Escenarios |
| `find_map_parts`, `pick_map_parts` | Piezas del mapa: listarlas, numerarlas sobre la vista o saber qué hay en un punto de la imagen |
| `edit_map_parts`, `copy_map_part` | Mover, girar, escalar, ocultar o devolver a su sitio piezas del mapa; duplicarlas |
| `refresh_contacts` | Repetir los contactos de `reach` después de mover algo |
| `check_scene` | Medir en la piel choques, manos, asiento y suelas; avisar de contactos perdidos, articulaciones forzadas, tronco volcado, ropa interior visible y pies sin apoyo; dice adónde mira cada uno |
| `save_scene`, `find_scenes`, `apply_scene` | Escenas y poses de grupo reutilizables, con otro reparto si se quiere |
| `save_studio_scene` | Guardar la escena como archivo propio de CharaStudio, con su cámara original en la cámara 1 (`set_camera` con `slot=1` vuelve a ella) |
| `screenshot` | La captura de F11: tamaño completo en `UserData/cap`, con los ajustes de Screencap |
| `export_image` | Exportar a WebP en `EXPORT_DIR`, con fondo o transparente |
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

Pídelas con tus palabras; entre paréntesis, lo que el agente usa por debajo.

1. **Imagen fija.** «Asmon sentado a la mesa de la cafetería, cansado, mirando a Emma; plano medio, luz de tarde.»
   (`find_poses` → `load_pose` → `sit_on` → `relax_pose` → `look_at` → `set_expression` → `frame_shot` → `apply_look` → `check_scene` → `export_image`)
   **Copiar una referencia.** «Recrea esta imagen: C:\ruta\referencia.png.» Da la ruta del archivo: una imagen pegada en el chat no se puede medir.
   (ficha por personaje → cámara → `align_to_image` → `find_poses` con `legs` → `reach` → `look_at` → `drape_skirt` → `compare_reference` con `marks` tras cada paso)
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
- Sideloader cambia los números de ítems y mapas de mods en cada arranque. `save_scene` guarda la identidad del mod (`guid` y `slot`)
  y `apply_scene` busca su número actual; si falta un mod, dice cuál. No anotes números mayores de 100000000 para otra sesión.
- `list_scene` ignora las piezas de mapa que agrega ObjectMap, cuelguen de donde cuelguen; para ellas está `find_map_parts`.
- `export_image` nunca sobrescribe. La carpeta se cambia con `EXPORT_DIR`.
- `remove_object` olvida lo que agregó si el plugin se recarga.
- FK e IK funcionan a la vez (requiere el plugin KK_FKIK). CharaStudio aplica el FK del cuerpo
  después del IK y lo pisa, así que el plugin escribe esas rotaciones justo antes del IK. Al hacerlo deja en
  Timeline una pista desactivada, `mcp:torso`, que se guarda con la escena y reactiva el ajuste al abrirla.
  Sin este plugin, esas escenas se ven con el torso y los brazos cambiados.
- `load_pose` congela la animación de base: si no, cadera y piernas derivan varios centímetros.
- Los contactos no se actualizan solos: si mueves a un personaje, usa `refresh_contacts`.
- `reach` no evita que un brazo atraviese un cuerpo o un mueble; `check_scene` lo avisa.
- `check_scene` busca choques con cápsulas y luego los mide en la piel (`contact.py`): los que solo se rozan no salen. Los cruces con
  ítems siguen usando el eje de cada hueso. No ve pelo ni falda suelta. Tarda unos ocho segundos con cinco personajes.
- `reach` con una mano tarda de cinco a ocho segundos por el ajuste a la superficie; `fit=False` lo omite. Si después cambia la postura de
  quien recibe la mano, `refresh_contacts` la devuelve a su sitio pero no la reajusta: repite `reach` si `check_scene` avisa.
- La nota de `compare_reference` compara articulaciones en la imagen: no juzga profundidad, dedos ni expresión, y depende de lo bien puestas que estén las marcas.
- El historial de `undo` y los contactos se pierden al recargar el plugin o cerrar CharaStudio.
- `load_pose` suelta la falda para que caiga con su física, en vez de los valores fijos de la pose.
- `list_scene` omite las piezas del mapa (ObjectMap las agrega como objetos); `check_scene` sí las revisa.
- Los nombres de expresiones y manos salen de tablas en `server.py`: CharaStudio solo usa números.
- El compilador de ScriptLoader falla con `foreach` sobre `Dictionary.Values`; recorre los pares.
- `dev.sh` comprueba que el plugin compila, lo instala y espera la recarga (cambia antes las rutas de su tercera línea).
- Los cambios del MCP a posiciones y huesos no entran en el Ctrl+Z de CharaStudio: usa `undo`.

## Poses

Orden recomendado: `find_poses` → `load_pose` o `blend_pose` → `sit_on` → `relax_pose` → `reach` → `look_at` →
`set_expression` → `check_scene` y mirar la captura.

`catalog/poses.json` tiene las poses revisadas a la vista, sin las sexuales. Para agregar otras, inclúyelas en
`catalog_build.py` (captura y mide; se puede interrumpir y seguir), anótalas en `catalog_tag.py` y ejecuta ambos.
`needs: pared` marca las que se caerían sin apoyo. Las actitudes y los dedos en reposo están en `poses.py`.

`legs` (qué pierna cruza, hacia dónde van las rodillas) se calcula en `catalog_tag.py`; solo se etiquetan las poses sentadas claras, así que
sin etiqueta no significa sin cruzar. `drape_skirt` prueba colocaciones con forma de falda y mide cada una
en la malla: doblar cada tira por libre, empujar la tela o dejarla caer con gravedad la arrugaba o destapaba.
En las cortas, los lados caen después tramo a tramo por la cadera hasta apoyarse en el muslo o el asiento.
Una larga se apoya en los muslos, dobla en la rodilla y cuelga; se recoge hacia las piernas y abre cada costado solo si hace falta para tapar.
Una falda ceñida o un pantalón van pegados al cuerpo y no se pueden colocar. Con las piernas cruzadas puede asomar un trozo de rodilla. La ropa interior visible se mide desde la cámara actual, pintándola de blanco y de negro.

## Piezas del mapa

Necesitan el plugin ObjectMap (`KK_ObjectMap.dll`), que separa el mapa en piezas; ignora los mapas con más de 3000 (`Object Limit` en su configuración).
`find_map_parts` las lista o las numera sobre la vista, `pick_map_parts` dice qué hay en un punto de la imagen, `edit_map_parts` las mueve,
gira, escala u oculta y `copy_map_part` las duplica. Todavía no cambian de color.

- Qué se puede tocar depende del mapa: si los árboles vienen en una sola malla, se mueven u ocultan todos juntos. Las piezas no se borran, se ocultan.
- Los cambios se guardan con la escena del Studio (lo hace ObjectMap) y con `save_scene`.
- Una copia es una carpeta `mcp:copia <ruta de la pieza>` que este plugin rellena al abrir la escena. Sin el plugin, o con otro mapa, queda vacía.
- El identificador de una pieza sale de su ruta en el mapa: es el mismo cada vez que se carga ese mapa.
- Para saber qué hay en cada píxel se pinta cada pieza de un color y se lee la imagen: las hojas cuentan como láminas enteras, sin sus huecos.
- `set_map` descarga el mapa anterior antes de cargar otro. Cambiarlo directamente en CharaStudio puede hacer que KKPE falle al guardar la escena y
  pierda sus datos (un choque entre ObjectMap y KKPE); si lo cambias a mano, pasa antes por «ninguno».
- CharaStudio impone a cada pieza su escala total, así que `edit_map_parts` escala también las que lleva dentro.

## Luz y encuadre

Encuadra primero (`frame_shot`) y aplica el estilo después (`apply_look`): las luces dependen de la cámara. Los estilos,
los encuadres y los conjuntos de objetos están en `looks.py`; sus valores base salen de escenas reales del usuario
(sin bloom, línea marcada, sombra nítida).

Las luces del Studio no afectan a los mapas, así que la tarde y la noche se logran corrigiendo el color de toda la imagen
(`grade`), encima del filtro activo. Se guarda en la escena como una carpeta llamada `mcp:color ...`: bórrala para quitarla.
Sin este plugin la escena abre igual, pero sin esa corrección.

El aviso de cara tapada no ve el pelo, y el de fondo vacío es una estimación: mira siempre la captura.

### Viento, física y piezas (KKPE)

`set_wind(0.4, "right")` despeina hacia la derecha de la imagen; con `animate=True` crea ráfagas en Timeline que cierran con el bucle de
`add_idle` y cruzan la escena de un personaje a otro. `set_physics(feel="floaty")` cambia el carácter del movimiento; los valores están en `physics.py`.

- Las faldas que coloca `drape_skirt` o el FK tienen la física apagada y no se mueven: salen como `still`.
- La física del propio cuerpo no se toca ni se lista.
- KKPE deja apagado su editor en los ítems hasta que se usa; el MCP lo enciende al cambiar uno.
- `fix_joints` se nota sobre todo en posturas extremas; en una sentada normal apenas cambia nada.
- Pendiente: pesos de IK (soltar y agarrar con suavidad).
  Las transformaciones de ropa tampoco están. Mientras tanto, se usan desde la ventana de KKPE.

**Atravesar el cuerpo.** De fábrica, el pelo no choca con las propias manos y brazos, ni con otros personajes. `fix_clipping()` conecta esos
colisionadores con los mechones que los tienen al alcance y engrosa los que sigan hundidos. Mide antes y después (`sunk_cm`) y deja como estaba lo
que empeora. Las conexiones se guardan con la escena, también en la de CharaStudio.

- Úsalo con la postura puesta: solo conecta lo que está al alcance en ese momento. Si cambias mucho la postura o mueves a alguien, repítelo.
- `touch=["self", "others", "floor"]` añade el suelo, para melenas que llegan abajo. No hay choque con muebles ni con el mapa.
- Solo chocan las articulaciones de cada mechón: una mano fina puede pasar entre dos. Y se mide en ellas, no en toda la malla del pelo: mira la captura.
- Las faldas colocadas con FK no tienen física: para ellas está `drape_skirt`.
- El plugin Performancer congela el pelo quieto; el MCP lo despierta al cambiar su física.

### Expresiones detalladas (KKPE)

`detail_face(id, nuance="bittersweet")` pone un matiz ya hecho; están en `faces.py` (`NUANCES`), junto a los controles.
A mano: `eyebrows={"sad": .6, "angry": .3}` mezcla expresiones (lo que falte hasta 1 es neutral) y
`adjust={"mouth_corner_left": .8, "brow_inner": .4}` mueve huesos de la cara; de ±0.3 a 0.6 queda natural.

- Los cambios aparecen en la ventana de KKPE, se deshacen con `undo` y se guardan con la escena y con `save_scene`.
- Unos ojos mezclados no parpadean, porque KKPE fija sus pesos. `live=True` los deja vivos, pero la mezcla se pierde al reabrir.
  `add_idle` y `add_speech` sueltan la mezcla solos para poder parpadear y hablar.
- `animate_face` anima los controles con `adjust` en cada clave (pistas `mcp:cara ...` de KKPE), pero no las mezclas.
- `set_expression` con una expresión completa quita los matices. Los blend shapes fijados a mano se quitan con `set_kkpe_rig(reset=True)`.
- `set_kkpe_rig` suma el blend shape a los que ya estén activos: para sustituir uno, pon el activo a 0.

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

`export_video(overwrite=True)` rehace una toma de `videos/`; en el juego nunca se sobrescribe. Por defecto graba en `videos/` y solo con `to_game=True` en `game/video`. Los transparentes llevan la máscara al lado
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

`.venv\Scripts\python tests/run.py [nombre ...]` con CharaStudio abierto (unos diez minutos; ejecuta una por nombre para ir más rápido). Trabajan en una escena
nueva; la que tengas abierta se guarda antes en `UserData/studio/scene/_mcp_copias`.
`tests/baseline.py` monta las tres escenas de comparación; `tests/before/` guarda cómo se veían antes de mejorar.
`tests/improved.py` las monta con las herramientas de naturalidad.
`tests/finished.py` les da luz y encuadre.
`references.json` lista las capturas que marcan la calidad buscada.
