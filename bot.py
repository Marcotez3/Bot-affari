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
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CARTELLA = Path(__file__).resolve().parent
FILE_RICERCHE = CARTELLA / "ricerche.json"
FILE_VISTI = CARTELLA / "visti.json"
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
    righe.append(annuncio.get("itemWebUrl", ""))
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

    cid = os.environ["EBAY_CLIENT_ID"].strip()
    sec = os.environ["EBAY_CLIENT_SECRET"].strip()
    print(f"Controllo chiavi: Client ID inizia con '{cid[:9]}', contiene PRD: {'-PRD-' in cid}, lunghezza {len(cid)}; "
          f"Client Secret inizia con PRD: {sec.startswith('PRD-')}, lunghezza {len(sec)}")
    try:
        token = token_ebay(os.environ["EBAY_CLIENT_ID"].strip(), os.environ["EBAY_CLIENT_SECRET"].strip())
    except RuntimeError as errore:
        sys.exit(f"eBay non accetta le chiavi (controlla EBAY_CLIENT_ID e EBAY_CLIENT_SECRET): {errore}")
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

    if primo_giro:
        # Al primo avvio segna come visti gli annunci gia' online, senza avvisare.
        invia_telegram(os.environ["TELEGRAM_TOKEN"].strip(), os.environ["TELEGRAM_CHAT_ID"].strip(),
                       f"Bot affari eBay attivo: controllo {len(ricerche)} ricerche. "
                       f"Ti avviso da ora per gli annunci nuovi.")
    else:
        for a, ricerca in nuovi[:20]:
            invia_telegram(os.environ["TELEGRAM_TOKEN"].strip(), os.environ["TELEGRAM_CHAT_ID"].strip(), messaggio(a, ricerca))
        if len(nuovi) > 20:
            invia_telegram(os.environ["TELEGRAM_TOKEN"].strip(), os.environ["TELEGRAM_CHAT_ID"].strip(),
                           f"Altri {len(nuovi) - 20} annunci non inviati: alza i filtri in ricerche.json.")

    salva_visti(visti)
    print(f"Ricerche: {len(ricerche)}, annunci nuovi: {len(nuovi)}, primo giro: {primo_giro}")


if __name__ == "__main__":
    main()
