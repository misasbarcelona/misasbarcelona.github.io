"""Vigilante: comprueba varias veces al día que todo lo automático está bien y, si algo falla, lo arregla
solo cuando puede (vuelve a lanzar la acción que toca) y avisa a Guillem con un aviso («issue») en GitHub.

Qué mira:
  - Palabra del día: de ayer a dentro de 3 días, en castellano y catalán, con evangelio, citas, sin letras
    raras ni marcas sueltas (la misma regla que usa palabra.py: palabra.problemas).
  - Horarios: que la web enseñe lo que dice el Excel de revisión, que la lectura semanal no tenga más de 8 días
    y que los horarios publicados tengan horas válidas.
  - Tareas de GitHub: cómo terminó la última vez cada acción.
  - Web publicada: que GitHub Pages sirva lo mismo que hay en main.

Escribe data/estado/salud.json (lo lee el panel del proyecto). Lo lanza la acción «vigilante».
    GITHUB_TOKEN=… GITHUB_REPOSITORY=misasbarcelona/misasbarcelona.github.io python scripts/vigilante.py
"""
import datetime as dt, hashlib, json, os, pathlib, re, subprocess, sys, urllib.request
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import palabra  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY", "misasbarcelona/misasbarcelona.github.io")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
WEB = "https://misasbarcelona.github.io/"
SALIDA = ROOT / "data" / "estado" / "salud.json"
TITULO_AVISO = "Aviso automático: algo falla en Misas Barcelona"
ACCIONES = ["contenido", "horarios", "revision", "estadisticas", "comprobar", "pages build and deployment"]

ahora = dt.datetime.now(dt.timezone.utc)
hoy = ahora.astimezone(ZoneInfo("Europe/Madrid")).date()
checks, arreglos = [], []


def check(area, nombre, estado, detalle="", enlace=None):
    checks.append({"area": area, "nombre": nombre, "estado": estado, "detalle": detalle, "enlace": enlace})


def api(path, method="GET", data=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}", method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json", "Content-Type": "application/json",
                                          "User-Agent": "misas-barcelona-vigilante"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
        return json.loads(body) if body else {}


def lanzar(accion, motivo):
    """Vuelve a lanzar una acción (workflow_dispatch) para que se arregle sola."""
    try:
        api(f"actions/workflows/{accion}.yml/dispatches", "POST", {"ref": "main"})
        arreglos.append(f"Relanzada «{accion}»: {motivo}")
    except Exception as e:
        arreglos.append(f"No se pudo relanzar «{accion}» ({e}): {motivo}")


def leer_js(texto):
    return json.loads(texto[texto.index("{"):texto.rindex("}") + 1])


# ---------- Palabra del día ----------
palabra_dias, relanzar_palabra = [], False
for d in range(-1, 4):
    dia = hoy + dt.timedelta(days=d)
    f = ROOT / "data" / "palabra" / f"{dia:%Y-%m-%d}.json"
    fila = {"fecha": f"{dia:%Y-%m-%d}"}
    x = json.loads(f.read_text()) if f.exists() else {}
    for lang in ("es", "ca"):
        pr = palabra.problemas(x.get(lang), lang)
        fila[lang] = "ok" if not pr else "; ".join(pr)
        fila[f"fuente_{lang}"] = (x.get(lang) or {}).get("source", "")
        fila[f"papas_{lang}"] = bool((x.get(lang) or {}).get("reflection"))
    palabra_dias.append(fila)
    malos = [l for l in ("es", "ca") if fila[l] != "ok"]
    if malos:
        grave = d in (0, 1)
        relanzar_palabra = True
        check("Palabra", f"Palabra del {dia:%d/%m}", "fallo" if grave else "aviso",
              " · ".join(f"{l}: {fila[l]}" for l in malos))
if not any(c["area"] == "Palabra" for c in checks):
    check("Palabra", "Palabra de ayer a dentro de 3 días", "ok", "Completa en castellano y catalán")
if relanzar_palabra:
    lanzar("contenido", "a la Palabra le falta algo")

# ---------- Horarios ----------
app_js = ROOT / "data" / "horarios" / "horarios_app.js"
publicado = leer_js(app_js.read_text("utf-8"))
meta = publicado["meta"]
templos = publicado["templos"]
cuenta = {}
for t in templos.values():
    k = t["horario"].get("revision") or t["horario"].get("estado")
    cuenta[k] = cuenta.get(k, 0) + 1
verdes = cuenta.get("fiable", 0) + cuenta.get("fiable_de", 0)
horas_malas = [t["bcn_id"] for t in templos.values() for m in (t.get("masses") or []) + (t.get("confessions") or [])
               if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(m.get("start", "00:00")))]
check("Horarios", "Horas válidas en la web", "ok" if not horas_malas else "fallo",
      "Todas las horas son correctas" if not horas_malas else "Horas imposibles en: " + ", ".join(sorted(set(horas_malas))[:10]))
if len(templos) < 400:
    check("Horarios", "Número de templos", "fallo", f"Solo {len(templos)} templos en la web (deberían ser unos 459)")

ver = meta.get("verificado")
edad = (hoy - dt.date.fromisoformat(ver)).days if ver else None
check("Horarios", "Lectura semanal de las fuentes", "ok" if edad is not None and edad <= 8 else "fallo",
      f"Última: {ver} (hace {edad} días)" if ver else "No consta ninguna lectura completa")

# ¿La web enseña lo que dice el Excel? Se regenera con la misma fecha de temporada y se compara.
web_al_dia = None
try:
    original = app_js.read_bytes()
    subprocess.run([sys.executable, str(ROOT / "scripts" / "horarios_app.py"), "--fecha", meta["fecha_temporada"]],
                   check=True, capture_output=True)
    nuevo = leer_js(app_js.read_text("utf-8"))
    app_js.write_bytes(original)
    web_al_dia = nuevo["templos"] == templos
    check("Horarios", "La web enseña el último Excel", "ok" if web_al_dia else "fallo",
          "Coinciden" if web_al_dia else "La web no enseña la última revisión: se relanza «revision»")
    if not web_al_dia:
        lanzar("revision", "la web no enseña el último Excel")
except Exception as e:
    check("Horarios", "La web enseña el último Excel", "aviso", f"No se pudo comprobar: {e}")

# ---------- Tareas de GitHub ----------
tareas = []
if TOKEN:
    try:
        runs = api("actions/runs?branch=main&per_page=100")["workflow_runs"]
        for nombre in ACCIONES:
            r = next((r for r in runs if r["name"] == nombre and r["status"] == "completed"
                      and r["conclusion"] not in ("skipped", "cancelled")), None)
            if not r:
                continue
            tareas.append({"accion": nombre, "fecha": r["updated_at"], "resultado": r["conclusion"], "enlace": r["html_url"]})
            if r["conclusion"] != "success":
                check("Tareas", f"Acción «{nombre}»", "fallo", f"La última vez terminó en «{r['conclusion']}»", r["html_url"])
        ult = next((t for t in tareas if t["accion"] == "contenido"), None)
        if ult and (ahora - dt.datetime.fromisoformat(ult["fecha"].replace("Z", "+00:00"))).total_seconds() > 30 * 3600:
            check("Tareas", "Acción «contenido»", "fallo", "Lleva más de 30 horas sin terminar ninguna vez", ult["enlace"])
            lanzar("contenido", "lleva más de 30 horas sin ejecutarse")
        if not any(c["area"] == "Tareas" for c in checks):
            check("Tareas", "Acciones de GitHub", "ok", "La última ejecución de cada una salió bien")
    except Exception as e:
        check("Tareas", "Acciones de GitHub", "aviso", f"No se pudo consultar GitHub: {e}")

# ---------- Web publicada ----------
web_publicada = None
try:
    with urllib.request.urlopen(urllib.request.Request(WEB + "data/horarios/horarios_app.js?v=" + str(ahora.timestamp()),
                                                       headers={"User-Agent": "misas-barcelona-vigilante"}), timeout=30) as r:
        web_publicada = hashlib.sha256(r.read()).hexdigest() == hashlib.sha256(app_js.read_bytes()).hexdigest()
    hace = int(subprocess.run(["git", "log", "-1", "--format=%ct", "--", str(app_js)], capture_output=True, text=True,
                              cwd=ROOT).stdout.strip() or 0)
    reciente = ahora.timestamp() - hace < 40 * 60
    check("Web", "La web publicada está al día", "ok" if web_publicada or reciente else "aviso",
          "Igual que en el repositorio" if web_publicada else
          ("Acaba de cambiar: GitHub Pages tarda unos minutos" if reciente else "GitHub Pages sirve una versión antigua"))
    with urllib.request.urlopen(urllib.request.Request(f"{WEB}data/palabra/{hoy:%Y-%m-%d}.json",
                                                       headers={"User-Agent": "misas-barcelona-vigilante"}), timeout=30) as r:
        check("Web", "La Palabra de hoy se descarga desde la web", "ok" if r.status == 200 else "fallo", f"HTTP {r.status}")
except Exception as e:
    check("Web", "Web publicada", "fallo", f"No responde bien: {e}")

# ---------- Resumen ----------
peor = "fallo" if any(c["estado"] == "fallo" for c in checks) else "aviso" if any(c["estado"] == "aviso" for c in checks) else "ok"
salud = {
    "generado": ahora.isoformat(timespec="minutes"),
    "estado": peor,
    "problemas": sum(c["estado"] != "ok" for c in checks),
    "comprobaciones": checks,
    "arreglos": arreglos,
    "palabra": palabra_dias,
    "horarios": {"verificado": ver, "templos": len(templos), "verdes": verdes,
                 "rojos": cuenta.get("no_coinciden", 0), "sin_horario": cuenta.get("sin_horario", 0),
                 "por_estado": cuenta, "web_al_dia": web_al_dia},
    "tareas": tareas,
    "web_publicada_al_dia": web_publicada,
}
SALIDA.parent.mkdir(parents=True, exist_ok=True)
SALIDA.write_text(json.dumps(salud, ensure_ascii=False, indent=1) + "\n", "utf-8")
for c in checks:
    print(f"[{c['estado']:5}] {c['area']}: {c['nombre']} — {c['detalle']}")
for a in arreglos:
    print("Arreglo:", a)

# ---------- Aviso en GitHub (issue): se abre si hay fallos y se cierra solo cuando todo vuelve a estar bien ----------
if TOKEN:
    try:
        abiertos = [i for i in api("issues?state=open&per_page=100") if i["title"] == TITULO_AVISO]
        if peor == "fallo":
            cuerpo = ("El vigilante ha encontrado algo que no está bien.\n\n" +
                      "\n".join(f"- **{c['area']} · {c['nombre']}**: {c['detalle']}" for c in checks if c["estado"] != "ok") +
                      ("\n\nLo que ha intentado arreglar solo:\n" + "\n".join(f"- {a}" for a in arreglos) if arreglos else "") +
                      f"\n\nRevisado: {ahora.astimezone(ZoneInfo('Europe/Madrid')):%d/%m/%Y %H:%M}. "
                      "Este aviso se cierra solo cuando todo vuelva a estar bien.")
            if abiertos:
                api(f"issues/{abiertos[0]['number']}/comments", "POST", {"body": cuerpo})
            else:
                api("issues", "POST", {"title": TITULO_AVISO, "body": cuerpo})
        elif abiertos:
            for i in abiertos:
                api(f"issues/{i['number']}/comments", "POST", {"body": "Todo vuelve a estar bien. Se cierra el aviso."})
                api(f"issues/{i['number']}", "PATCH", {"state": "closed"})
    except Exception as e:
        print("No se pudo abrir o cerrar el aviso en GitHub:", e)
