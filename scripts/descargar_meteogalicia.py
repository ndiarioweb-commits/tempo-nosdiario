#!/usr/bin/env python3
"""
Descarga a predición de MeteoGalicia para os 313 concellos de Galiza
e garda un único ficheiro JSON (docs/tempo-galiza.json) que le o widget.

Servizo: https://servizos.meteogalicia.gal/mgrss/predicion/jsonPredConcellos.action?idConc=XXXXX
Documentación: https://meteogalicia.gal/datosred/infoweb/meteo/docs/rss/JSON_Pred_Concello_gl.pdf

Só usa a biblioteca estándar de Python (3.9 ou superior).
"""
import ftplib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
try:
    from zoneinfo import ZoneInfo
    FUSO = ZoneInfo("Europe/Madrid")
except Exception:  # Windows sen o paquete tzdata: úsase a hora do propio ordenador
    FUSO = None

URL = "https://servizos.meteogalicia.gal/mgrss/predicion/jsonPredConcellos.action?idConc={}&request_locale=gl"
SAIDA = Path(__file__).resolve().parent.parent / "docs" / "tempo-galiza.json"
COORDS = Path(__file__).resolve().parent / "coordenadas-concellos.json"   # caché: só se xeolocaliza unha vez
# Nominatim pide un contacto: pódese poñer nunha variable de contorno CONTACTO_NOMINATIM.
UA = "NosDiario-widget-tempo/1.0" + (f" ({os.environ['CONTACTO_NOMINATIM']})" if os.environ.get("CONTACTO_NOMINATIM") else "")
PROVINCIAS = {"15": "A Coruña", "27": "Lugo", "32": "Ourense", "36": "Pontevedra"}

# Nomes oficiais segundo o Nomenclátor de Galicia 2026 (Xunta, 30-3-2026), por se MeteoGalicia aínda usa os vellos.
# Clave = nome vello normalizado (sen artigo, acentos nin signos).
RENOMEAR = {
    "caniza": "A Caniza", "ribeiradepiquin": "A Ribeira de Piquín", "alfoz": "Alfoz do Castrodouro",
    "campolameiro": "O Campo Lameiro", "cangas": "Cangas de Morrazo", "castrocaldelas": "O Castro de Caldelas",
    "portodoson": "O Porto do Son", "rios": "O Riós", "pastoriza": "Pastoriza",
    "cerdedocotobade": "Cerdedo Cotobade", "mondarizbalneario": "Mondariz Balneario", "ozacesuras": "Oza Cesuras",
    "manzaneda": "Maceda de Trives",  # escolla editorial de Nós Diario (o nome oficial segue a ser Manzaneda)
    # Formas que MeteoGalicia dá incompletas
    "decangas": "Cangas de Morrazo", "pontes": "As Pontes de García Rodríguez", "pobradetrives": "A Pobra de Trives",
    "pobradebrollon": "A Pobra do Brollón", "pereirodeaguiar": "O Pereiro de Aguiar",
}

# Identificadores dos 313 concellos segundo o anexo I da documentación de MeteoGalicia (códigos INE).
IDS = (
    [i for i in range(15001, 15094) if i not in (15026, 15063)] + [15901, 15902] +   # A Coruña (93)
    [i for i in range(27001, 27067) if i != 27036] + [27901, 27902] +                 # Lugo (67)
    list(range(32001, 32093)) +                                                       # Ourense (92)
    [i for i in range(36001, 36062) if i not in (36011, 36012)] + [36901, 36902]      # Pontevedra (61)
)


def limpar(v):
    """MeteoGalicia usa -9999 cando un dato non está dispoñíbel; os tramos veñen como {manha, tarde, noite}."""
    if isinstance(v, dict):
        return [limpar(v.get(k)) for k in ("manha", "tarde", "noite")]
    if isinstance(v, list):
        return [limpar(x) for x in v]
    return None if v in (-9999, -9999.0, None) else v


def nome_bonito(n):
    """«Coruña, A» ou «Coruña (A)» -> «A Coruña»."""
    n = (n or "").strip()
    m = re.match(r"^(.*?),\s*(A|O|As|Os)$", n, re.I) or re.match(r"^(.*?)\s*\((A|O|As|Os)\)$", n, re.I)
    return f"{m.group(2).capitalize()} {m.group(1)}" if m else n


def chave(n):
    s = unicodedata.normalize("NFD", nome_bonito(n).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"^(a|o|as|os) ", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def nome_oficial(n):
    return RENOMEAR.get(chave(n), nome_bonito(n))


def xeolocalizar(nomes, prov):
    """Coordenadas aproximadas do concello con Nominatim (OpenStreetMap). Só se usa unha vez por concello."""
    for nome in nomes:
        for params in ({"city": nome, "county": prov, "state": "Galicia", "country": "España"},
                       {"q": f"{nome}, {prov}, Galicia, España"}):
            q = urllib.parse.urlencode({**params, "format": "jsonv2", "limit": 1})
            try:
                req = urllib.request.Request("https://nominatim.openstreetmap.org/search?" + q, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=20) as r:
                    res = json.loads(r.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                res = []
            time.sleep(1.1)  # norma de uso de Nominatim: como moito unha petición por segundo
            if res:
                lat, lon = float(res[0]["lat"]), float(res[0]["lon"])
                if 41.7 < lat < 43.9 and -9.4 < lon < -6.6:   # dentro de Galiza
                    return [round(lat, 4), round(lon, 4)]
    return None


def engadir_coordenadas(concellos):
    cache = json.loads(COORDS.read_text(encoding="utf-8")) if COORDS.exists() else {}
    novas = 0
    for c in concellos:
        k = str(c["id"])
        if k not in cache:
            orixinal = nome_bonito(c["nome_mg"])
            cache[k] = xeolocalizar(list(dict.fromkeys([c["nome"], orixinal])), PROVINCIAS[k[:2]])
            novas += 1
            print(f"Coordenadas de {c['nome']}: {cache[k]}")
        if cache.get(k):
            c["lat"], c["lon"] = cache[k]
    if novas:
        COORDS.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")


def descargar(idc, intentos=3):
    for n in range(intentos):
        try:
            req = urllib.request.Request(URL.format(idc), headers={"User-Agent": "NosDiario-widget-tempo/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                datos = json.loads(r.read().decode("utf-8"))
            pred = datos.get("predConcello") or datos
            dias = pred.get("listaPredDiaConcello") or []
            if not dias:
                raise ValueError("sen predición")
            return {
                "id": idc,
                "nome": nome_oficial(pred.get("nome") or str(idc)),
                "nome_mg": pred.get("nome") or str(idc),
                "dias": [{
                    "ceoDia": limpar(d.get("ceoDia")),
                    "ceo": limpar(d.get("ceo")),          # [mañá, tarde, noite]
                    "pchoiva": limpar(d.get("pchoiva")),  # % [mañá, tarde, noite]
                    "tMax": limpar(d.get("tMax")),
                    "tMin": limpar(d.get("tMin")),
                    "uvMax": limpar(d.get("uvMax")),
                } for d in dias],
            }
        except Exception as e:  # noqa: BLE001
            erro = e
            time.sleep(2 * (n + 1))
    print(f"Aviso: non se puido descargar o concello {idc}: {erro}", file=sys.stderr)
    return None


def main():
    agora = datetime.now(FUSO) if FUSO else datetime.now().astimezone()
    with ThreadPoolExecutor(max_workers=6) as ex:   # poucas conexións á vez, para non cargar o servidor
        concellos = [c for c in ex.map(descargar, IDS) if c]

    if len(concellos) < 250:
        # Se falla moito, non se sobrescribe o ficheiro bo anterior.
        sys.exit(f"Só se descargaron {len(concellos)} concellos; non se actualiza o JSON.")

    engadir_coordenadas(concellos)
    for c in concellos:
        c.pop("nome_mg", None)

    ndias = max(len(c["dias"]) for c in concellos)
    saida = {
        "xerado": agora.isoformat(timespec="minutes"),
        "datas": [(agora.date() + timedelta(days=i)).isoformat() for i in range(ndias)],
        "fonte": "MeteoGalicia",
        "concellos": sorted(concellos, key=lambda c: c["id"]),
    }
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    SAIDA.write_text(json.dumps(saida, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(concellos)} concellos gardados en {SAIDA}")
    subir_ftp(SAIDA)


def subir_ftp(ruta):
    """Igual ca no recolector do escrutinio: se están definidas FTP_HOST, FTP_USER,
    FTP_PASS e (opcional) FTP_DIR, sobe o JSON por FTPS (FTP con TLS).
    Sóbese primeiro como .tmp e logo renoméase, para que o widget nunca lea un ficheiro a medias."""
    host = os.environ.get("FTP_HOST")
    if not host:
        print("Sen FTP_HOST: non se sobe nada (só se garda o ficheiro local).")
        return
    nome = os.path.basename(str(ruta))
    try:
        ftp = ftplib.FTP_TLS(host, timeout=30)
        ftp.login(os.environ.get("FTP_USER", ""), os.environ.get("FTP_PASS", ""))
        ftp.prot_p()
        if os.environ.get("FTP_DIR"):
            ftp.cwd(os.environ["FTP_DIR"])
        with open(ruta, "rb") as f:
            ftp.storbinary(f"STOR {nome}.tmp", f)
        try:
            ftp.delete(nome)
        except ftplib.error_perm:
            pass
        ftp.rename(nome + ".tmp", nome)
        ftp.quit()
        print(f"Subido por FTP a {host}/{os.environ.get('FTP_DIR', '').strip('/')}/{nome}")
    except Exception as e:  # unha subida fallida non borra nada
        sys.exit(f"Erro ao subir por FTP: {e}")


def bucle(minutos):
    """Execución continua, coma o recolector do escrutinio: unha volta cada X minutos."""
    while True:
        try:
            main()
        except SystemExit as e:      # un fallo nunha volta non para o bucle
            print(e)
        except Exception as e:  # noqa: BLE001
            print("Erro:", repr(e))
        print(f"[{time.strftime('%H:%M')}] Próxima actualización en {minutos} min. (Ctrl+C para parar)")
        time.sleep(minutos * 60)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--cada", type=int, default=0,
                    help="minutos entre actualizacións (execución continua); 0 = unha soa vez")
    a = ap.parse_args()
    bucle(max(a.cada, 15)) if a.cada else main()
