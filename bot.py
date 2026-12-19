"""Bot affari eBay.

Cerca su eBay Italia gli annunci usati nuovi sotto il prezzo massimo scelto
in ricerche.json e manda un messaggio su Telegram per ognuno.
Usa solo l'accesso ufficiale di eBay (Browse API).

Variabili d'ambiente richieste:
  EBAY_CLIENT_ID, EBAY_CLIENT_SECRET   chiavi "Production" da developer.ebay.com
  TELEGRAM_TOKEN, TELEGRAM_CHAT_ID     dal bot creato con @BotFather
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CARTELLA = Path(__file__).resolve().parent
FILE_RICERCHE = CARTELLA / "ricerche.json"
FILE_VISTI = CARTELLA / "visti.json"
FILE_SCOPERTA = CARTELLA / "scoperta.json"
MAX_VISTI = 5000

EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"


def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as risposta:
            return json.loads(risposta.read().decode("utf-8"))
    except urllib.error.HTTPError as errore:
        dettagli = errore.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{errore.code} da {url.split('?')[0]}: {dettagli}") from None


def token_ebay(client_id, client_secret):
    credenziali = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    dati = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "scope": "https://api.ebay.com/oauth/api_scope",
    }).encode()
    risposta = http(EBAY_TOKEN_URL, data=dati, headers={
        "Authorization": f"Basic {credenziali}",
        "Content-Type": "application/x-www-form-urlencoded",
    })
    return risposta["access_token"]


def cerca(token, ricerca):
    filtri = [
        f"price:[..{ricerca['prezzo_max']}]",
        "priceCurrency:EUR",
        "itemLocationCountry:IT",
        "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
    ]
    condizioni = ricerca.get("condizioni", "USED|UNSPECIFIED")
    if condizioni:
        filtri.append("conditions:{" + condizioni + "}")
    parametri = {
        "q": ricerca["parole"],
        "filter": ",".join(filtri),
        "sort": "newlyListed",
        "limit": "50",
    }
    url = EBAY_SEARCH_URL + "?" + urllib.parse.urlencode(parametri)
    risposta = http(url, headers={
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_IT",
        "Accept-Language": "it-IT",
    })
    return risposta.get("itemSummaries", [])


def link_venduti(parole):
    """Ricerca eBay Italia filtrata su "Oggetti venduti" per vedere i prezzi reali di vendita."""
    return "https://www.ebay.it/sch/i.html?" + urllib.parse.urlencode(
        {"_nkw": parole, "LH_Sold": "1", "LH_Complete": "1", "LH_ItemCondition": "3000"})


def cerca_browse(token, parametri):
    url = EBAY_SEARCH_URL + "?" + urllib.parse.urlencode(parametri)
    risposta = http(url, headers={
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_IT",
        "Accept-Language": "it-IT",
    })
    return risposta.get("itemSummaries", [])


# ---------- Modalita' scoperta: annunci nuovi molto sotto il prezzo medio ----------

PAROLE_VUOTE = {
    "usato", "usata", "ottimo", "ottima", "ottime", "stato", "condizioni", "perfetto", "perfetta",
    "perfettamente", "funzionante", "funzionanti", "come", "nuovo", "nuova", "con", "e", "di", "da",
    "il", "la", "lo", "in", "per", "garanzia", "originale", "originali", "vendo", "bellissimo",
    "pari", "a", "the", "and", "with", "nero", "nera", "bianco", "bianca", "blu", "rosso", "verde", "grigio",
    "argento", "oro", "mezzanotte", "galassia", "viola", "rosa", "black", "white", "silver", "gold", "space",
    "gray", "grey", "midnight", "starlight", "colore", "+", "-", "|", "/", "spedizione", "gratis", "gratuita",
}
cache_mercato = {}


def chiave(titolo):
    parole = []
    for p in titolo.lower().replace(",", " ").replace("(", " ").replace(")", " ").split():
        p = p.strip(".!*:;'\"")
        if p and p not in PAROLE_VUOTE:
            parole.append(p)
    return " ".join(parole[:5])


def prezzo(a):
    try:
        return float(a["price"]["value"])
    except (KeyError, ValueError, TypeError):
        return None


def ha_parole(titolo, escludi):
    t = titolo.lower() + " "
    return any(p in t for p in escludi)


def prezzo_mercato(token, k, categoria, escludi, item_id):
    """Mediana dei prezzi degli annunci usati simili in Italia, o None se sono troppo pochi."""
    if k in cache_mercato:
        return cache_mercato[k]
    annunci = cerca_browse(token, {
        "q": k,
        "category_ids": categoria,
        "filter": "priceCurrency:EUR,itemLocationCountry:IT,conditions:{USED},buyingOptions:{FIXED_PRICE|BEST_OFFER}",
        "limit": "50",
    })
    prezzi = sorted(p for a in annunci
                    if a.get("itemId") != item_id and not ha_parole(a.get("title", ""), escludi)
                    and (p := prezzo(a)))
    if len(prezzi) < 8:
        cache_mercato[k] = None
        return None
    taglio = len(prezzi) // 10
    prezzi = prezzi[taglio:len(prezzi) - taglio]
    mediana = prezzi[len(prezzi) // 2]
    cache_mercato[k] = mediana
    return mediana


def scoperta(token, config, gia_visti, visti):
    """Ritorna una lista di (annuncio, testo) per gli affari trovati."""
    escludi = [p.lower() for p in config.get("escludi", [])]
    sconto = float(config.get("sconto_minimo", 0.35))
    candidati = []
    for cat in config.get("categorie", []):
        try:
            annunci = cerca_browse(token, {
                "category_ids": cat["categoria"],
                "filter": f"price:[{cat['prezzo_min']}..{cat['prezzo_max']}],priceCurrency:EUR,"
                          "itemLocationCountry:IT,conditions:{USED},buyingOptions:{FIXED_PRICE|BEST_OFFER}",
                "sort": "newlyListed",
                "limit": "50",
            })
        except Exception as errore:
            print(f"Errore nella categoria '{cat['nome']}': {errore}")
            continue
        for a in annunci:
            if a["itemId"] in gia_visti:
                continue
            gia_visti.add(a["itemId"])
            visti.append(a["itemId"])
            if not ha_parole(a.get("title", ""), escludi) and prezzo(a):
                candidati.append((a, cat))

    affari = []
    confronti = con_prezzo = 0
    for a, cat in candidati[:int(config.get("confronti_per_giro", 15))]:
        k = chiave(a.get("title", ""))
        if len(k.split()) < 2:
            continue
        try:
            mercato = prezzo_mercato(token, k, cat["categoria"], escludi, a["itemId"])
        except Exception as errore:
            print(f"Errore nel confronto '{k}': {errore}")
            continue
        confronti += 1
        con_prezzo += bool(mercato)
        p = prezzo(a)
        if mercato and p <= mercato * (1 - sconto):
            risparmio = round((1 - p / mercato) * 100)
            luogo = a.get("itemLocation", {})
            dove = luogo.get("city") or luogo.get("stateOrProvince") or luogo.get("postalCode") or ""
            righe = [
                f"Possibile affare ({cat['nome']}): -{risparmio}% rispetto al mercato",
                a.get("title", ""),
                f"Prezzo: {p:.2f} EUR, di solito circa {mercato:.0f} EUR",
            ]
            if dove:
                righe.append(f"Zona: {dove}")
            righe.append("Controlla bene foto e descrizione: potrebbe mancare qualcosa.")
            righe.append(f"Annuncio: {a.get('itemWebUrl', '')}")
            righe.append(f"A quanto si vende davvero: {link_venduti(k)}")
            affari.append((a, "\n".join(righe)))
    print(f"Scoperta: {len(candidati)} annunci nuovi, {confronti} confrontati, "
          f"{con_prezzo} con prezzo tipico, {len(affari)} affari")
    return affari


def filtra(annunci, ricerca):
    escludi = [p.lower() for p in ricerca.get("escludi", [])]
    minimo = ricerca.get("prezzo_min", 0)
    buoni = []
    for a in annunci:
        titolo = a.get("title", "").lower()
        if any(p in titolo for p in escludi):
            continue
        try:
            prezzo = float(a["price"]["value"])
        except (KeyError, ValueError):
            continue
        if prezzo < minimo or prezzo > ricerca["prezzo_max"]:
            continue
        buoni.append(a)
    return buoni


def messaggio(annuncio, ricerca):
    prezzo = float(annuncio["price"]["value"])
    luogo = annuncio.get("itemLocation", {})
    dove = luogo.get("city") or luogo.get("stateOrProvince") or luogo.get("postalCode") or ""
    righe = [
        f"Affare: {ricerca['nome']}",
        annuncio.get("title", ""),
        f"Prezzo: {prezzo:.2f} EUR (massimo {ricerca['prezzo_max']})",
    ]
    if annuncio.get("condition"):
        righe.append(f"Condizione: {annuncio['condition']}")
    if dove:
        righe.append(f"Zona: {dove}")
    righe.append(f"Annuncio: {annuncio.get('itemWebUrl', '')}")
    righe.append(f"A quanto si vende davvero: {link_venduti(ricerca['parole'])}")
    return "\n".join(righe)


def invia_telegram(token, chat_id, testo):
    dati = urllib.parse.urlencode({"chat_id": chat_id, "text": testo}).encode()
    http(f"https://api.telegram.org/bot{token}/sendMessage", data=dati)


def carica_visti():
    if FILE_VISTI.exists():
        return json.loads(FILE_VISTI.read_text(encoding="utf-8"))
    return None


def salva_visti(visti):
    FILE_VISTI.write_text(json.dumps(visti[-MAX_VISTI:]), encoding="utf-8")


def giro(ricerche, visti, gia_visti, primo_giro):
    """Un controllo di tutte le ricerche. Ritorna quanti annunci nuovi ha trovato."""
    tg_token = os.environ["TELEGRAM_TOKEN"].strip()
    tg_chat = os.environ["TELEGRAM_CHAT_ID"].strip()
    token = token_ebay(os.environ["EBAY_CLIENT_ID"].strip(), os.environ["EBAY_CLIENT_SECRET"].strip())
    nuovi = []
    for ricerca in ricerche:
        try:
            annunci = filtra(cerca(token, ricerca), ricerca)
        except Exception as errore:  # una ricerca sbagliata non ferma le altre
            print(f"Errore nella ricerca '{ricerca['nome']}': {errore}")
            continue
        for a in annunci:
            if a["itemId"] not in gia_visti:
                gia_visti.add(a["itemId"])
                visti.append(a["itemId"])
                nuovi.append((a, ricerca))

    affari = []
    config = json.loads(FILE_SCOPERTA.read_text(encoding="utf-8")) if FILE_SCOPERTA.exists() else {}
    if config.get("attiva"):
        try:
            affari = scoperta(token, config, gia_visti, visti)
        except Exception as errore:
            print(f"Errore nella modalita' scoperta: {errore}")

    if primo_giro:
        # Al primo avvio segna come visti gli annunci gia' online, senza avvisare.
        invia_telegram(tg_token, tg_chat, f"Bot affari eBay attivo: controllo {len(ricerche)} ricerche. "
                                          f"Ti avviso da ora per gli annunci nuovi.")
    else:
        for a, ricerca in nuovi[:20]:
            invia_telegram(tg_token, tg_chat, messaggio(a, ricerca))
        for a, testo in affari[:10]:
            invia_telegram(tg_token, tg_chat, testo)
        if len(nuovi) > 20:
            invia_telegram(tg_token, tg_chat,
                           f"Altri {len(nuovi) - 20} annunci non inviati: alza i filtri in ricerche.json.")
    salva_visti(visti)
    return len(nuovi) + len(affari)


def main():
    for nome in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.environ.get(nome):
            print(f"Manca la chiave {nome}: aggiungila nei Secrets del repository. Per ora non faccio nulla.")
            return

    ricerche = [r for r in json.loads(FILE_RICERCHE.read_text(encoding="utf-8")) if r.get("attiva", True)]
    visti = carica_visti()
    primo_giro = visti is None
    visti = visti or []
    gia_visti = set(visti)

    # DURATA_MINUTI > 0: il bot resta acceso e ripete il controllo ogni INTERVALLO_MINUTI.
    durata = float(os.environ.get("DURATA_MINUTI", "0") or 0) * 60
    intervallo = float(os.environ.get("INTERVALLO_MINUTI", "10") or 10) * 60
    fine = time.monotonic() + durata
    errori_di_fila = 0
    while True:
        try:
            n = giro(ricerche, visti, gia_visti, primo_giro)
            print(f"{time.strftime('%H:%M')} ricerche: {len(ricerche)}, annunci nuovi: {n}, primo giro: {primo_giro}")
            primo_giro = False
            errori_di_fila = 0
        except RuntimeError as errore:
            errori_di_fila += 1
            print(f"Errore nel controllo: {errore}")
            if "oauth2/token" in str(errore) and errori_di_fila >= 3:
                sys.exit("eBay non accetta le chiavi (controlla EBAY_CLIENT_ID e EBAY_CLIENT_SECRET).")
        if time.monotonic() + intervallo > fine:
            break
        time.sleep(intervallo)


if __name__ == "__main__":
    main()
