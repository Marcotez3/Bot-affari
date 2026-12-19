# Bot affari eBay

Ogni 10 minuti, giorno e notte, il bot cerca su eBay Italia gli annunci nuovi sotto il prezzo massimo che hai scelto e ti manda un messaggio su Telegram con prezzo, condizione e link.
Usa l'accesso ufficiale di eBay, quindi il tuo account non rischia nulla. Gira gratis su GitHub, anche a computer spento.

## 1. Crea il bot Telegram (5 minuti)

1. Su Telegram cerca **@BotFather** e scrivigli `/newbot`.
2. Scegli un nome, per esempio "Affari Marco", e un nome utente che finisca in `bot`.
3. BotFather ti dà un **token** (una riga lunga tipo `123456:ABC...`). Copialo: è il `TELEGRAM_TOKEN`.
4. Apri il tuo nuovo bot e scrivigli "ciao".
5. Dal browser apri `https://api.telegram.org/bot<TOKEN>/getUpdates` mettendo il tuo token al posto di `<TOKEN>`.
   Cerca `"chat":{"id":` e copia il numero che segue: è il `TELEGRAM_CHAT_ID`.

## 2. Prendi le chiavi di eBay (15 minuti)

1. Vai su [developer.ebay.com](https://developer.ebay.com) e iscriviti con il tuo account eBay (gratis).
2. Apri **Application Keys** e crea un keyset di **Production** (non Sandbox).
3. eBay ti chiede come gestisci la cancellazione degli account ("Marketplace Account Deletion"). Scegli l'esenzione: il bot non conserva dati degli utenti eBay.
4. Copia **App ID (Client ID)**: è `EBAY_CLIENT_ID`. Copia **Cert ID (Client Secret)**: è `EBAY_CLIENT_SECRET`.

## 3. Metti il bot su GitHub (10 minuti)

1. Crea un account su [github.com](https://github.com) se non ce l'hai.
2. Crea un repository **privato**, per esempio `bot-affari`.
3. Carica `bot.py`, `ricerche.json` e il file `.github/workflows/bot.yml` (con "Add file", "Create new file", scrivendo come nome `.github/workflows/bot.yml` e incollando il contenuto).
4. Vai in **Settings, Secrets and variables, Actions** e aggiungi 4 "New repository secret": `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET`, `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`.
5. Vai in **Actions**, apri "Bot affari eBay" e premi **Run workflow**. Dopo un minuto su Telegram ti arriva "Bot affari eBay attivo". Da lì in poi ricevi solo gli annunci nuovi.

## Cambiare le ricerche

Apri `ricerche.json` su GitHub e premi la matita. Ogni ricerca ha:

- `nome`: come compare nel messaggio.
- `parole`: cosa scrivere nella ricerca di eBay.
- `prezzo_max` e `prezzo_min` (facoltativo): la fascia di prezzo in euro. Il minimo serve a scartare cover e scatole vuote.
- `escludi`: parole che, se sono nel titolo, fanno scartare l'annuncio.
- `condizioni` (facoltativo): di base cerca solo l'usato. `USED|FOR_PARTS_OR_NOT_WORKING` include anche i pezzi guasti.
- `attiva`: metti `false` per spegnere una ricerca senza cancellarla. AirPods è spenta perché ci sono molti falsi.

## Modalità scoperta (offerte tech in generale)

Oltre alle ricerche fisse, il bot guarda gli annunci usati nuovi in 7 categorie: smartphone, console, cuffie, schede video, notebook, tablet e smartwatch.
Per ognuno cerca annunci simili e calcola il prezzo tipico. Se l'annuncio costa almeno il 35% in meno, ti avvisa con "Possibile affare".
Si regola in `scoperta.json`:

- `sconto_minimo`: 0.35 vuol dire almeno il 35% sotto il prezzo tipico. Più alto = meno avvisi, ma più buoni.
- `categorie`: per ognuna la fascia di prezzo da guardare.
- `escludi`: parole che fanno scartare l'annuncio (cover, rotto, icloud...).
- `attiva`: metti `false` per spegnerla.

Questi avvisi vanno sempre controllati: un prezzo molto basso può voler dire che manca un pezzo o che c'è un difetto non scritto nel titolo.

## Impostazioni generali (`impostazioni.json`)

- `feedback_minimi` e `percentuale_feedback_minima`: scarta i venditori con meno di 10 feedback o sotto il 97% di positivi.
- `parole_sospette`: se nel titolo c'è una di queste parole ("leggi bene", "no reso", "ricambi", "bloccato"...), l'annuncio viene scartato in tutte le ricerche.
- `aste`: con `true` il bot ti avvisa anche delle aste delle tue ricerche che finiscono entro `aste_minuti_alla_fine` minuti con un prezzo (spedizione inclusa) sotto il tuo massimo. Le controlla ogni 3 giri, cioè ogni 30 minuti.
- `riepilogo_ora`: alle 21 ricevi un messaggio con i 5 affari migliori del giorno.

In tutti i confronti la spedizione è sommata al prezzo. Se un annuncio non indica la spedizione (per esempio solo ritiro a mano), il messaggio te lo dice.

## Da sapere

- Il repository è pubblico: così GitHub non mette limiti di minuti. Le 4 chiavi restano nascoste nei Secrets.
- Ogni avvio resta acceso quasi 6 ore e controlla ogni 10 minuti; GitHub prova a riavviarlo ogni ora.
- GitHub a volte ritarda i controlli di qualche minuto nelle ore di punta.
- Il bot cerca solo su eBay. Per Subito e Vinted usa le ricerche salvate con le notifiche delle loro app.
- Arrivano al massimo 20 avvisi per giro. Se sono troppi, abbassa `prezzo_max` o aggiungi parole in `escludi`.
