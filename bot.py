"""Bot affari eBay.

Cerca su eBay Italia:
- gli annunci usati nuovi delle ricerche in ricerche.json, sotto il prezzo massimo;
- le aste delle stesse ricerche che finiscono entro un'ora con un prezzo ancora basso;
- in generale, gli annunci tech nuovi molto sotto il prezzo tipico (scoperta.json).
Scarta venditori poco affidabili e annunci con parole sospette, conta la spedizione
nel prezzo e la sera manda un riepilogo dei 5 affari migliori del giorno.
Usa solo l'accesso ufficiale di eBay (Browse API).

Variabili d'ambiente richieste:
  EBAY_CLIENT_ID, EBAY_CLIENT_SECRET   chiavi "Production" da developer.ebay.com
  TELEGRAM_TOKEN, TELEGRAM_CHAT_ID     dal bot creato con @BotFather
Facoltative:
  DURATA_MINUTI (0 = un solo controllo), INTERVALLO_MINUTI (default 10)
"""

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CARTELLA = Path(__file__).resolve().parent
FILE_RICERCHE = CARTELLA / "ricerche.json"
FILE_SCOPERTA = CARTELLA / "scoperta.json"
FILE_IMPOSTAZIONI = CARTELLA / "impostazioni.json"
FILE_VISTI = CARTELLA / "visti.json"
FILE_STATO = CARTELLA / "stato.json"
MAX_VISTI = 8000
FUSO = ZoneInfo("Europe/Rome")

EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"

IMPOSTAZIONI_BASE = {
    "feedback_minimi": 10,
    "percentuale_feedback_minima": 97,
    "parole_sospette": ["leggi bene", "leggere bene", "leggere attentamente", "leggi la descrizione",
                        "leggere descrizione", "no reso", "nessun reso", "non si accettano resi",
                        "ricambi", "bloccato", "bloccata", "icloud", "account google", "frp",
                        "senza garanzia di funzionamento", "venduto così", "venduto cosi", "as is"],
    "aste": True,
    "aste_ogni_giri": 3,
    "aste_minuti_alla_fine": 60,
    "riepilogo_ora": 21,
}


# ---------------------------------------------------------------- utilita'

def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as risposta:
            return json.loads(risposta.read().decode("utf-8"))
    except urllib.error.HTTPError as errore:
        dettagli = errore.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{errore.code} da {url.split('?')[0]}: {dettagli}") from None


def leggi_json(file, base):
    if file.exists():
        return json.loads(file.read_text(encoding="utf-8"))
    return base


def scrivi_json(file, dati):
    file.write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")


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


def cerca_browse(token, parametri):
    url = EBAY_SEARCH_URL + "?" + urllib.parse.urlencode(parametri)
    risposta = http(url, headers={
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_IT",
        "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DIT",
        "Accept-Language": "it-IT",
    })
    return risposta.get("itemSummaries", [])


def invia_telegram(testo):
    dati = urllib.parse.urlencode({
        "chat_id": os.environ["TELEGRAM_CHAT_ID"].strip(),
        "text": testo,
        "disable_web_page_preview": "true",
    }).encode()
    http(f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN'].strip()}/sendMessage", data=dati)


def link_venduti(parole):
    """Ricerca eBay Italia filtrata su "Oggetti venduti" per vedere i prezzi reali di vendita."""
    return "https://www.ebay.it/sch/i.html?" + urllib.parse.urlencode(
        {"_nkw": parole, "LH_Sold": "1", "LH_Complete": "1", "LH_ItemCondition": "3000"})


# ------------------------------------------------- prezzo, spedizione, venditore

def prezzo(a):
    """Prezzo dell'oggetto: per le aste l'offerta attuale."""
    for campo in ("currentBidPrice", "price"):
        try:
            return float(a[campo]["value"])
        except (KeyError, ValueError, TypeError):
            continue
    return None


def spedizione(a):
    """Costo di spedizione piu' basso, 0 se gratis, None se l'annuncio non lo dice."""
    costi = []
    for opzione in a.get("shippingOptions") or []:
        try:
            costi.append(float(opzione["shippingCost"]["value"]))
        except (KeyError, ValueError, TypeError):
            continue
    return min(costi) if costi else None


def totale(a):
    p = prezzo(a)
    if p is None:
        return None
    return p + (spedizione(a) or 0)


def venditore_affidabile(a, imp):
    s = a.get("seller") or {}
    try:
        punti = int(s.get("feedbackScore", 0))
        percentuale = float(s.get("feedbackPercentage", 0))
    except (ValueError, TypeError):
        return False
    return punti >= imp["feedback_minimi"] and percentuale >= imp["percentuale_feedback_minima"]


def testo_annuncio(a):
    return (a.get("title", "") + " " + a.get("shortDescription", "")).lower() + " "


def ha_parole(a, parole):
    t = testo_annuncio(a)
    return any(p in t for p in parole)


def righe_prezzo(a):
    p = prezzo(a)
    sped = spedizione(a)
    if sped is None:
        return [f"Prezzo: {p:.2f} EUR (spedizione non indicata: controlla o ritiro a mano)"]
    if sped == 0:
        return [f"Prezzo: {p:.2f} EUR, spedizione gratis"]
    return [f"Prezzo: {p:.2f} EUR + {sped:.2f} spedizione = {p + sped:.2f} EUR"]


def righe_venditore(a):
    s = a.get("seller") or {}
    righe = []
    if s:
        righe.append(f"Venditore: {s.get('feedbackScore', '?')} feedback, {s.get('feedbackPercentage', '?')}% positivi")
    luogo = a.get("itemLocation", {})
    dove = luogo.get("city") or luogo.get("stateOrProvince") or luogo.get("postalCode") or ""
    if dove:
        righe.append(f"Zona: {dove}")
    return righe


# ------------------------------------------------------------ ricerche fisse

def filtri_base(ricerca, opzioni_acquisto):
    filtri = [
        f"price:[..{ricerca['prezzo_max']}]",
        "priceCurrency:EUR",
        "itemLocationCountry:IT",
        f"buyingOptions:{{{opzioni_acquisto}}}",
    ]
    condizioni = ricerca.get("condizioni", "USED|UNSPECIFIED")
    if condizioni:
        filtri.append("conditions:{" + condizioni + "}")
    return ",".join(filtri)


def adatto(a, ricerca, imp):
    escludi = [p.lower() for p in ricerca.get("escludi", [])] + [p.lower() for p in imp["parole_sospette"]]
    t = totale(a)
    if t is None or ha_parole(a, escludi) or not venditore_affidabile(a, imp):
        return False
    return ricerca.get("prezzo_min", 0) <= prezzo(a) and t <= ricerca["prezzo_max"]


def ricerche_fisse(token, ricerche, imp, nuovo):
    trovati = []
    for ricerca in ricerche:
        try:
            annunci = cerca_browse(token, {
                "q": ricerca["parole"],
                "filter": filtri_base(ricerca, "FIXED_PRICE|BEST_OFFER"),
                "sort": "newlyListed",
                "limit": "50",
            })
        except Exception as errore:  # una ricerca sbagliata non ferma le altre
            print(f"Errore nella ricerca '{ricerca['nome']}': {errore}")
            continue
        for a in annunci:
            if nuovo(a["itemId"]) and adatto(a, ricerca, imp):
                risparmio = 1 - totale(a) / ricerca["prezzo_max"]
                righe = [f"Affare: {ricerca['nome']}", a.get("title", "")]
                righe += righe_prezzo(a)
                righe.append(f"Il tuo massimo: {ricerca['prezzo_max']} EUR")
                if a.get("condition"):
                    righe.append(f"Condizione: {a['condition']}")
                righe += righe_venditore(a)
                righe.append(f"Annuncio: {a.get('itemWebUrl', '')}")
                righe.append(f"A quanto si vende davvero: {link_venduti(ricerca['parole'])}")
                trovati.append(affare(a, ricerca["nome"], risparmio, "\n".join(righe)))
    return trovati


def aste_in_scadenza(token, ricerche, imp, nuovo):
    trovati = []
    limite = datetime.now(timezone.utc) + timedelta(minutes=imp["aste_minuti_alla_fine"])
    for ricerca in ricerche:
        try:
            annunci = cerca_browse(token, {
                "q": ricerca["parole"],
                "filter": filtri_base(ricerca, "AUCTION"),
                "sort": "endingSoonest",
                "limit": "20",
            })
        except Exception as errore:
            print(f"Errore nelle aste '{ricerca['nome']}': {errore}")
            continue
        for a in annunci:
            try:
                fine = datetime.fromisoformat(a["itemEndDate"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if fine > limite:
                break  # ordinate per scadenza: le altre finiscono piu' tardi
            if not nuovo("asta:" + a["itemId"]) or not adatto(a, ricerca, imp):
                continue
            minuti = max(0, int((fine - datetime.now(timezone.utc)).total_seconds() // 60))
            risparmio = 1 - totale(a) / ricerca["prezzo_max"]
            righe = [f"Asta in scadenza tra {minuti} minuti: {ricerca['nome']}", a.get("title", "")]
            righe += righe_prezzo(a)
            righe.append(f"Offerte finora: {a.get('bidCount', 0)}. Il tuo massimo: {ricerca['prezzo_max']} EUR (spedizione inclusa)")
            righe += righe_venditore(a)
            righe.append(f"Annuncio: {a.get('itemWebUrl', '')}")
            righe.append(f"A quanto si vende davvero: {link_venduti(ricerca['parole'])}")
            trovati.append(affare(a, f"Asta {ricerca['nome']}", risparmio, "\n".join(righe)))
    return trovati


# ------------------------------------- modalita' scoperta: offerte tech in generale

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


def prezzo_mercato(token, k, categoria, escludi, item_id):
    """Mediana del prezzo con spedizione degli annunci usati simili in Italia, o None se sono pochi."""
    if k in cache_mercato:
        return cache_mercato[k]
    annunci = cerca_browse(token, {
        "q": k,
        "category_ids": categoria,
        "filter": "priceCurrency:EUR,itemLocationCountry:IT,conditions:{USED},buyingOptions:{FIXED_PRICE|BEST_OFFER}",
        "limit": "50",
    })
    prezzi = sorted(t for a in annunci
                    if a.get("itemId") != item_id and not ha_parole(a, escludi)
                    and (t := totale(a)))
    if len(prezzi) < 8:
        cache_mercato[k] = None
        return None
    taglio = len(prezzi) // 10
    prezzi = prezzi[taglio:len(prezzi) - taglio]
    mediana = prezzi[len(prezzi) // 2]
    cache_mercato[k] = mediana
    return mediana


def scoperta(token, config, imp, nuovo):
    escludi = [p.lower() for p in config.get("escludi", [])] + [p.lower() for p in imp["parole_sospette"]]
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
            if nuovo(a["itemId"]) and not ha_parole(a, escludi) and totale(a) \
                    and venditore_affidabile(a, imp):
                candidati.append((a, cat))

    trovati = []
    confronti = con_prezzo = 0
    for a, cat in candidati[:int(config.get("confronti_per_giro", 12))]:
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
        t = totale(a)
        if mercato and t <= mercato * (1 - sconto):
            risparmio = 1 - t / mercato
            righe = [f"Possibile affare ({cat['nome']}): -{round(risparmio * 100)}% rispetto al mercato",
                     a.get("title", "")]
            righe += righe_prezzo(a)
            righe.append(f"Di solito circa {mercato:.0f} EUR spedizione inclusa")
            righe += righe_venditore(a)
            righe.append("Controlla bene foto e descrizione: potrebbe mancare qualcosa.")
            righe.append(f"Annuncio: {a.get('itemWebUrl', '')}")
            righe.append(f"A quanto si vende davvero: {link_venduti(k)}")
            trovati.append(affare(a, cat["nome"], risparmio, "\n".join(righe)))
    print(f"Scoperta: {len(candidati)} annunci nuovi adatti, {confronti} confrontati, "
          f"{con_prezzo} con prezzo tipico, {len(trovati)} affari")
    return trovati


# ------------------------------------------------------- affari e riepilogo

def affare(a, gruppo, risparmio, testo):
    return {
        "titolo": a.get("title", "")[:90],
        "gruppo": gruppo,
        "totale": round(totale(a), 2),
        "risparmio": round(risparmio, 3),
        "url": a.get("itemWebUrl", ""),
        "testo": testo,
    }


def riepilogo_serale(stato, imp, ora):
    oggi = ora.date().isoformat()
    if ora.hour < imp["riepilogo_ora"] or stato.get("riepilogo_inviato") == oggi:
        return
    migliori = sorted(stato.get("affari", []), key=lambda x: x["risparmio"], reverse=True)[:5]
    if migliori:
        righe = [f"Riepilogo di oggi: i {len(migliori)} affari migliori"]
        for i, x in enumerate(migliori, 1):
            righe.append(f"\n{i}. {x['titolo']}\n{x['totale']:.2f} EUR con spedizione, "
                         f"{round(x['risparmio'] * 100)}% sotto il riferimento ({x['gruppo']})\n{x['url']}")
        invia_telegram("\n".join(righe))
    else:
        invia_telegram("Riepilogo di oggi: nessun affare trovato. Domani si riprova.")
    stato["riepilogo_inviato"] = oggi


# ------------------------------------------------------------------- giro

def giro(n_giro, ricerche, config, imp, visti, gia_visti, primo_giro, stato):
    token = token_ebay(os.environ["EBAY_CLIENT_ID"].strip(), os.environ["EBAY_CLIENT_SECRET"].strip())

    def nuovo(item_id):
        if item_id in gia_visti:
            return False
        gia_visti.add(item_id)
        visti.append(item_id)
        return True

    trovati = ricerche_fisse(token, ricerche, imp, nuovo)
    if imp.get("aste") and n_giro % max(1, int(imp.get("aste_ogni_giri", 3))) == 0:
        trovati += aste_in_scadenza(token, ricerche, imp, nuovo)
    if config.get("attiva"):
        try:
            trovati += scoperta(token, config, imp, nuovo)
        except Exception as errore:
            print(f"Errore nella modalita' scoperta: {errore}")

    ora = datetime.now(FUSO)
    oggi = ora.date().isoformat()
    if stato.get("data") != oggi:
        stato["data"] = oggi
        stato["affari"] = []

    if primo_giro:
        # Al primo avvio segna come visti gli annunci gia' online, senza avvisare.
        invia_telegram(f"Bot affari eBay attivo: controllo {len(ricerche)} ricerche. "
                       f"Ti avviso da ora per gli annunci nuovi.")
    else:
        for x in trovati[:25]:
            invia_telegram(x["testo"])
        if len(trovati) > 25:
            invia_telegram(f"Altri {len(trovati) - 25} annunci non inviati: abbassa i prezzi massimi.")
        stato["affari"] += [{k: v for k, v in x.items() if k != "testo"} for x in trovati]

    riepilogo_serale(stato, imp, ora)
    FILE_VISTI.write_text(json.dumps(visti[-MAX_VISTI:]), encoding="utf-8")
    scrivi_json(FILE_STATO, stato)
    return len(trovati)


def main():
    for nome in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.environ.get(nome):
            print(f"Manca la chiave {nome}: aggiungila nei Secrets del repository. Per ora non faccio nulla.")
            return

    ricerche = [r for r in leggi_json(FILE_RICERCHE, []) if r.get("attiva", True)]
    config = leggi_json(FILE_SCOPERTA, {})
    imp = {**IMPOSTAZIONI_BASE, **leggi_json(FILE_IMPOSTAZIONI, {})}
    visti = leggi_json(FILE_VISTI, None)
    primo_giro = visti is None
    visti = visti or []
    gia_visti = set(visti)
    stato = leggi_json(FILE_STATO, {})

    # DURATA_MINUTI > 0: il bot resta acceso e ripete il controllo ogni INTERVALLO_MINUTI.
    durata = float(os.environ.get("DURATA_MINUTI", "0") or 0) * 60
    intervallo = float(os.environ.get("INTERVALLO_MINUTI", "10") or 10) * 60
    fine = time.monotonic() + durata
    errori_di_fila = 0
    n_giro = 0
    while True:
        try:
            n = giro(n_giro, ricerche, config, imp, visti, gia_visti, primo_giro, stato)
            print(f"{datetime.now(FUSO):%H:%M} giro {n_giro}: affari trovati {n}, primo giro: {primo_giro}")
            primo_giro = False
            errori_di_fila = 0
        except RuntimeError as errore:
            errori_di_fila += 1
            print(f"Errore nel controllo: {errore}")
            if "oauth2/token" in str(errore) and errori_di_fila >= 3:
                sys.exit("eBay non accetta le chiavi (controlla EBAY_CLIENT_ID e EBAY_CLIENT_SECRET).")
        n_giro += 1
        if time.monotonic() + intervallo > fine:
            break
        time.sleep(intervallo)


if __name__ == "__main__":
    main()
