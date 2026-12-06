"""Descarga las lecturas de la misa y las guarda en data/palabra/AAAA-MM-DD.json.

Castellano: Vatican News (Palabra del día y santos del día).
Català: las mismas citas en la Bíblia Catalana Interconfessional (bible.com, ver bci.py).
Lo único que se traduce es el nombre del día y la reflexión de los Papas: Google Translate (si falla,
Apertium) y después se pasan los nombres propios a su forma catalana y se quitan las marcas y
entidades HTML sueltas (ver catala.py).
Lo ejecuta cada día la acción de GitHub «contenido»; también se puede lanzar a mano:
    pip install beautifulsoup4 && python scripts/palabra.py
"""
import datetime as dt, json, pathlib, re, sys, time, urllib.request
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import bci, catala

OUT = pathlib.Path(__file__).resolve().parent.parent / "data" / "palabra"
UA = {"User-Agent": "Mozilla/5.0 (misas-barcelona; +https://misasbarcelona.github.io/)"}
DAYS_BACK, DAYS_AHEAD, KEEP_DAYS = 3, 7, 30


# Rótulo de cada lectura, título («Lectura del libro de Isaías») y cita («Isaías 35, 1-10», «1 Corintios 1, 3-9»).
KIND = re.compile(r"(Primera|Segunda|Tercera) lectura|Salmo( responsorial)?|Evangelio", re.I)
TITLE = re.compile(r"(Lectura|Comienzo|Principio|Final|Conclusión)\s+(del?|de la|de los|de las)\s", re.I)
CITE = re.compile(r"(?:[1-3]\s*)?[^\W\d][^\d,;:]{1,40}\s+\d+[a-z]?\s*[,:]\s*\d.*")


def split_title(t):
    """«Lectura del libro de Isaías Isaías 35, 1-10» (título y cita pegados) -> («Lectura del libro de Isaías», «Isaías 35, 1-10»)."""
    if not re.search(r"\d", t):
        return t, ""
    words = t.split(" ")
    for i in range(len(words) - 1, 0, -1):
        head, tail = " ".join(words[:i]), " ".join(words[i:])
        if not re.match(r"[A-ZÁÉÍÓÚ]", tail) or head.count("(") != head.count(")") or not CITE.fullmatch(tail):
            continue
        m = re.fullmatch(r"(.*)\s([1-3])", head)  # «… a los Corintios 1 Corintios 1, 3-9»: el «1» es de la cita
        if m and TITLE.match(m.group(1)):
            head, tail = m.group(1), m.group(2) + " " + tail
        if TITLE.match(head):
            return head, tail
    return t, ""


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
        return BeautifulSoup(r.read().decode("utf-8", "replace"), "html.parser")


def clean(s):
    # Vatican News escribe a veces «Isaίas» con una iota griega con tilde (ί): se cambia por la í de siempre.
    s = catala.unescape(s).translate(str.maketrans({"ί": "í", "ά": "á", "έ": "é", "ό": "ó"}))
    return re.sub(r"[ \t ]+", " ", s).strip()


def paras(el):
    """Texto de un elemento partido en párrafos (respeta <br> y <p>)."""
    for br in el.find_all("br"):
        br.replace_with("\n")
    out = []
    for part in re.split(r"\n+", el.get_text("")):
        part = clean(part)
        if part:
            out.append(part)
    return out


def vatican(day):
    url = f"https://www.vaticannews.va/es/evangelio-de-hoy/{day:%Y/%m/%d}.html"
    s = get(url)
    title = ""
    sel = s.find(id="dataFilter-text")
    if sel:
        nxt = sel.find_next("span")
        title = clean(nxt.get_text(" ")) if nxt else ""
    readings, reflection = [], None
    for sec in s.select("section.section--isStatic"):
        h2 = sec.find("h2")
        head = clean(h2.get_text(" ")) if h2 else ""
        if re.match(r"Las palabras de los Papas", head, re.I):
            text = [t for p in sec.find_all("p") for t in paras(p)]
            if text:
                reflection = {"heading": head, "text": text}
            continue
        if not re.match(r"(Lectura|Evangelio|Salmo)", head, re.I):
            continue
        default = "Evangelio" if head.lower().startswith("evangelio") else "Primera lectura"
        cur = None
        for p in sec.find_all("p"):
            # Cada línea se mira por separado: a veces el título y la cita van en el mismo párrafo
            # (separados por <br>) y a veces falta el título («Lectura del libro de…») y solo hay cita.
            for txt in paras(p):
                txt = re.sub(r"^ectura\b", "Lectura", txt)  # la letra capital va aparte en la página
                if KIND.fullmatch(txt):
                    cur = {"kind": txt[0].upper() + txt[1:], "title": "", "ref": "", "text": []}
                    readings.append(cur)
                    continue
                if cur is None:
                    cur = {"kind": default, "title": "", "ref": "", "text": []}
                    readings.append(cur)
                if not cur["text"] and not cur["title"] and not cur["ref"] and TITLE.match(txt) and len(txt) < 160:
                    cur["title"], cur["ref"] = split_title(txt)
                elif not cur["text"] and not cur["ref"] and len(txt) < 80 and CITE.fullmatch(txt):
                    cur["ref"] = txt
                else:
                    cur["text"].append(txt)
    readings = [r for r in readings if r["text"]]
    if not readings:
        raise ValueError("sin lecturas")
    out = {"title": title, "url": url, "source": "Vatican News", "readings": readings}
    if reflection:
        out["reflection"] = reflection
    return out


def short(text, limit=300):
    """Las dos primeras frases, sin pasar de unos 300 caracteres."""
    parts = re.split(r"(?<=[.!?»])\s+", clean(text))
    out = ""
    for p in parts:
        if out and len(out) + len(p) > limit:
            break
        out = (out + " " + p).strip()
        if len(out) > 120:
            break
    return out if len(out) <= limit + 80 else out[:limit].rsplit(" ", 1)[0] + "…"


def santo(day):
    """Santo del día de Vatican News: el primer <h2> de la página es el santo principal y el primer
    párrafo largo que le sigue, su reseña. Si la página cambia, se queda sin tarjeta."""
    url = f"https://www.vaticannews.va/es/santos/{day:%m/%d}.html"
    s = get(url)
    # Vatican News escribe los santos como «s. Carlos Borromeo», «ss. Vitale y Agrícola», «b. …»;
    # así se salta el «Menu» y los demás <h2> de la cabecera.
    pref = re.compile(r"^(ss?|bb?|sta|beat[ao]s?)\.\s+\S", re.I)
    h2s = [h for h in s.find_all("h2") if not h.find_parent(["nav", "header", "footer"])]
    h2 = next((h for h in h2s if pref.match(clean(h.get_text(" ")))), None)
    if h2 is None:
        raise ValueError("sin santo")
    name = clean(h2.get_text(" "))
    name = re.sub(r"^(ss?|bb?|sta|beat[ao]s?)\.\s*", "", name)  # «s. Carlos Borromeo» -> «Carlos Borromeo»
    name = name[:1].upper() + name[1:]
    text = ""
    for el in h2.find_all_next(["p", "h2"]):
        if el.name == "h2":
            break
        t = clean(el.get_text(" "))
        if len(t) > 60 and "©" not in t and not re.match(r"(?i)leer todo", t):
            text = t
            break
    return {"name": name, "text": short(text), "url": url}


def translate_ca(paras):
    """Traducción automática castellano -> catalán: Google Translate (más natural y traduce los nombres);
    si falla, Apertium. Después se arreglan nombres propios, comillas y marcas sueltas (catala.py)."""
    import urllib.parse
    def apertium(q):
        url = "https://www.apertium.org/apy/translate?" + urllib.parse.urlencode({"langpair": "spa|cat", "markUnknown": "no", "q": q})
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
            return json.loads(r.read())["responseData"]["translatedText"]
    def google(q):
        data = urllib.parse.urlencode({"client": "gtx", "sl": "es", "tl": "ca", "dt": "t", "q": q}).encode()
        req = urllib.request.Request("https://translate.googleapis.com/translate_a/single", data=data, headers=UA)
        with urllib.request.urlopen(req, timeout=40) as r:
            return "".join(seg[0] for seg in json.loads(r.read())[0])
    def all_at_once(fn):  # una sola petición por texto: Google corta si se le piden muchas seguidas
        src = [catala.prepare(p) for p in paras]
        out = [t for t in re.split(r"\n\s*\n", fn("\n\n".join(src))) if t.strip()]
        return out if len(out) == len(src) else [fn(p) for p in src]
    for name, fn in (("Google Translate", google), ("Apertium", apertium)):
        for wait in (0, 10, 30):
            time.sleep(wait)
            try:
                out = [catala.fix(t) for t in all_at_once(fn)]
                if all(out):
                    return out, name
            except Exception as e:
                print("traducción", name, "ERROR", e)
    raise ValueError("sin traducción")


def evangeli(day, lang="ca"):
    """Reserva: evangeli.net (Albada Editorial), en catalán o en castellano, si la fuente principal falla."""
    url = f"https://evangeli.net/{'evangeli' if lang == 'ca' else 'evangelio'}/dia/{day:%Y-%m-%d}"
    s = get(url)
    lit = s.select_one(".dia_liturgic")
    readings = []

    def head_of(el):
        st = el.find("strong")
        h = clean(st.get_text(" ")) if st else ""
        if st:
            st.extract()
        return re.sub(r"\(\s+", "(", h).rstrip(":").strip()

    def split_ref(h):
        m = re.match(r"(.*?)\s*\((.*)\)\s*$", h)
        return (m.group(1), m.group(2)) if m else (h, "")

    for el in s.find_all("div", class_=re.compile(r"(^|_)reading$")):
        kind, ref = split_ref(head_of(el))
        readings.append({"kind": kind, "title": "", "ref": ref, "text": paras(el)})
    sv = None  # El salmo no se muestra en la web.
    if sv:
        kind = head_of(sv)
        ref = clean(sv.get_text(" "))
        text = []
        resp = s.select_one(".salm_response")
        if resp:
            text.append(clean(resp.get_text(" ")))
        st = s.select_one(".salm_text")
        if st:
            text.extend(paras(st))
        readings.append({"kind": kind, "title": "", "ref": ("Sl " + ref) if ref and ref[0].isdigit() else ref, "text": text})
    gs = s.find(id="gospel_norm")
    if gs:
        st = gs.find_previous("strong")
        kind, ref = split_ref(re.sub(r"\(\s+", "(", clean(st.get_text(" ")).rstrip(":"))) if st else ("Evangeli", "")
        readings.append({"kind": kind, "title": "", "ref": ref, "text": paras(gs)})
    # Orden de la misa: lecturas, salmo, (segunda lectura), evangelio.
    order = lambda r: 0 if r["kind"].startswith("1") else 1 if r["kind"].lower().startswith("salm") else 2 if r["kind"].startswith("2") else 3
    readings = [r for r in sorted(readings, key=order) if r["text"]]
    names = {"1": "Primera lectura", "2": "Segona lectura", "t": "Evangeli"} if lang == "ca" else \
        {"1": "Primera lectura", "2": "Segunda lectura", "t": "Evangelio"}
    readings = [r for r in readings if not r["kind"].lower().startswith(("vers", "salm", "aleluya", "al·leluia"))]
    for r in readings:
        r["kind"] = names.get(r["kind"][:1].lower(), r["kind"])
    if not readings:
        raise ValueError("sense lectures" if lang == "ca" else "sin lecturas")
    return {"title": clean(lit.get_text(" ")) if lit else "", "url": url, "source": "evangeli.net",
            "copyright": "© Albada Editorial / evangeli.net", "readings": readings}


GRIEGAS = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]")


def problemas(x, lang):
    """Lo que le falta o tiene mal un día (lista vacía = está bien). Lo usan palabra.py y vigilante.py."""
    if not x or not x.get("readings"):
        return ["sin lecturas"]
    out = []
    rs = x["readings"]
    if not any(r["kind"].lower().startswith("evangel") for r in rs):
        out.append("sin evangelio")
    if not any(not r["kind"].lower().startswith("evangel") for r in rs):
        out.append("sin primera lectura")
    for r in rs:
        if not r.get("ref") or not re.search(r"\d", r["ref"]):
            out.append(f"{r['kind']}: sin cita")
        if not r.get("text") or sum(len(t) for t in r["text"]) < 80:
            out.append(f"{r['kind']}: texto demasiado corto")
        if r.get("ref") and len(r["ref"]) > 80:
            out.append(f"{r['kind']}: la cita parece texto")
    todo = json.dumps(x, ensure_ascii=False)
    if GRIEGAS.search(todo):
        out.append("letras griegas")
    if re.search(r"&[a-z]+;|&#\d+;|#\w", todo):
        out.append("marcas HTML o # sin limpiar")
    if lang == "ca":
        rf = x.get("reflection")
        if rf and rf.get("translated") == "Apertium":
            out.append("palabras de los Papas traducidas con Apertium (reserva)")
    return out


def catalan(day, es):
    """Las lecturas de Vatican News, con el mismo fragmento de la BCI."""
    if not es:
        raise ValueError("faltan las citas en castellano")
    readings = [bci.reading(r) for r in es["readings"]]
    title = ""
    if es.get("title"):  # el mismo nombre del día que en castellano, traducido
        try:
            title = translate_ca([es["title"]])[0][0]
        except Exception:
            pass
    out = {"title": title, "url": readings[-1].pop("url"), "source": "Bíblia Catalana Interconfessional",
           "readings": [{k: v for k, v in r.items() if k != "url"} for r in readings]}
    if es.get("reflection"):
        try:
            text, engine = translate_ca(es["reflection"]["text"])
            out["reflection"] = {"heading": "Les paraules dels Papes", "text": text, "translated": engine}
        except Exception as e:
            print(day, "reflexión ca ERROR", e)
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    today = dt.datetime.now(ZoneInfo("Europe/Madrid")).date()
    ok = 0
    # Vatican News rellena los días aún sin preparar con la reflexión de un día anterior:
    # si una reflexión ya ha salido otro día antes, no se muestra (mejor sin caja que con la de otro día).
    key = lambda r: " ".join(r["text"]) if r else None
    first = today - dt.timedelta(days=DAYS_BACK)
    seen = set()
    for f in OUT.glob("*.json"):
        try:
            if dt.date.fromisoformat(f.stem) < first:
                seen.add(key(json.loads(f.read_text()).get("es", {}).get("reflection")))
        except (ValueError, json.JSONDecodeError):
            pass
    # Además de la ventana normal, se repasan los días del último mes que faltan o quedaron a medias
    # (sin catalán o sin evangelio), por si Vatican News cambió la página justo esos días.
    def incompleto(day):
        f = OUT / f"{day:%Y-%m-%d}.json"
        if not f.exists():
            return True
        try:
            x = json.loads(f.read_text())
        except json.JSONDecodeError:
            return True
        return bool(problemas(x.get("es"), "es") or problemas(x.get("ca"), "ca"))
    repaso = [today - dt.timedelta(days=d) for d in range(KEEP_DAYS, DAYS_BACK, -1) if incompleto(today - dt.timedelta(days=d))]
    if repaso:
        print("Días del último mes que se vuelven a descargar:", ", ".join(f"{x:%Y-%m-%d}" for x in repaso))
    for day in repaso + [today + dt.timedelta(days=d) for d in range(-DAYS_BACK, DAYS_AHEAD + 1)]:
        pasado = day < first
        path = OUT / f"{day:%Y-%m-%d}.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        data = {"date": f"{day:%Y-%m-%d}"}
        # Para cada idioma: la fuente principal; si falla o el resultado tiene algún problema, la versión que ya
        # había (si está bien) y, si tampoco, la reserva (evangeli.net). Se queda la mejor, nunca una peor que la guardada.
        fuentes = {"es": [("Vatican News", vatican), ("evangeli.net", lambda d: evangeli(d, "es"))],
                   "ca": [("BCI", lambda d: catalan(d, data.get("es"))), ("evangeli.net", lambda d: evangeli(d, "ca"))]}
        for lang in ("es", "ca"):
            opciones = []
            for i, (nombre, fn) in enumerate(fuentes[lang]):
                if i and opciones and not opciones[0][1]:
                    break  # la principal salió bien: no hace falta la reserva
                if i:
                    if lang in old:
                        opciones.append((old[lang], problemas(old[lang], lang), "la versión guardada"))
                        if not opciones[-1][1]:
                            break
                try:
                    x = fn(day)
                    pr = problemas(x, lang)
                    if lang == "ca" and (data.get("es") or {}).get("title") and not x.get("title"):
                        pr.append("nombre del día sin traducir")
                    opciones.append((x, pr, nombre))
                except Exception as e:
                    print(day, lang, nombre, "ERROR", e)
            if not opciones and lang in old:
                opciones.append((old[lang], problemas(old[lang], lang), "la versión guardada"))
            if not opciones:
                continue
            x, pr, nombre = min(opciones, key=lambda o: len(o[1]))  # a igualdad, la primera (orden de preferencia)
            data[lang] = x
            ok += 1
            print(day, lang, "fuente:", nombre, "| problemas:", ", ".join(pr) or "ninguno")
            rf = x.get("reflection")
            print(day, lang, "reflexión:", (len(rf["text"]), rf.get("translated"), rf["text"][0][:20]) if rf else None)
            print(day, lang, [f"{r['kind']} | {r['title'][:40]} | {r['ref']} | {len(r['text'])}p {r['text'][0][:12]}…{r['text'][-1][-12:]}" for r in x["readings"]])
        # Santos del día (Vatican News); en catalán, traducidos como la reflexión de los Papas.
        try:
            sa = santo(day)
            print(day, "santo:", sa["name"], "|", sa["text"][:60])
            if "es" in data:
                data["es"]["saint"] = sa
            if "ca" in data:
                try:
                    (n, tx), engine = translate_ca([sa["name"], sa["text"] or sa["name"]])
                    data["ca"]["saint"] = {"name": n, "text": tx if sa["text"] else "", "url": sa["url"], "translated": engine}
                except Exception as e:
                    print(day, "santo ca ERROR", e)
        except Exception as e:
            print(day, "santo ERROR", e)
            for lang in ("es", "ca"):
                if lang in data and (old.get(lang) or {}).get("saint"):
                    data[lang]["saint"] = old[lang]["saint"]
        for lang in ("es", "ca"):  # restos de la primera versión, que leía la cabecera de la página
            sn = ((data.get(lang) or {}).get("saint") or {}).get("name", "")
            if re.match(r"(?i)menu$|el sant[o]? del d[ií]a", sn):
                data[lang].pop("saint")
        rk = key(data.get("es", {}).get("reflection"))
        if pasado:  # día ya pasado que se repara: su reflexión es la suya
            pass
        elif rk and rk in seen:
            print(day, "reflexión repetida de otro día: se quita")
            for lang in ("es", "ca"):
                data.get(lang, {}).pop("reflection", None)
        elif rk:
            seen.add(rk)
        if "es" in data or "ca" in data:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    for f in OUT.glob("*.json"):
        try:
            if (today - dt.date.fromisoformat(f.stem)).days > KEEP_DAYS:
                f.unlink()
        except ValueError:
            pass
    if not ok:
        sys.exit("No se ha podido descargar ninguna lectura")


if __name__ == "__main__":
    main()
