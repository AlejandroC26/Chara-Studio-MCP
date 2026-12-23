#!/bin/bash
# Compila para detectar errores, instala el script y espera la recarga.
cd "$(dirname "$0")"; K=/d/Juegos/Koikatsu; M='D:\Juegos\Koikatsu\CharaStudio_Data\Managed'; E=$K/BepInEx/config/CharaStudioMcp.endpoint
MSYS_NO_PATHCONV=1 /c/Windows/Microsoft.NET/Framework64/v3.5/csc.exe /nologo /target:library /out:check.dll "/r:$M\\Assembly-CSharp.dll" "/r:$M\\Assembly-CSharp-firstpass.dll" "/r:$M\\UnityEngine.dll" "/r:$M\\UnityEngine.UI.dll" plugin\\CharaStudioMcp.cs || exit 1
rm check.dll
cmp -s plugin/CharaStudioMcp.cs $K/scripts/CharaStudioMcp.cs && echo "sin cambios" && exit
old=$(cat $E 2>/dev/null); cp plugin/CharaStudioMcp.cs $K/scripts/
for i in $(seq 20); do n=$(cat $E 2>/dev/null); [ -n "$n" ] && [ "$n" != "$old" ] && echo recargado && exit; sleep 0.5; done
echo "sin recarga (¿CharaStudio cerrado?)"; tail -40 $K/output_log.txt
