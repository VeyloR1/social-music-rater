# Risonanze

Applicazione web Python con dashboard, account locali, cronologia Spotify server-side e sincronizzazione automatica ogni 3 minuti. Gli ascolti importati sono privati per account e deduplicati nel database SQLite.

L'interfaccia include tre temi con sfondi e sprite pixel-art in `assets/`; Luna cremisi è il tema predefinito. Ogni tema ha il proprio suono al clic, attivabile o disattivabile nelle impostazioni. La lingua dell'interfaccia si può scegliere tra italiano e inglese nelle impostazioni ed è salvata per account.

## Avvio locale

Richiede Python 3.12 o successivo. Dalla cartella del progetto:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python "app per musica.py"
```

Apri `http://127.0.0.1:8000`. Il database viene creato come `risonanze.sqlite3` accanto al backend, salvo diversa impostazione di `RISONANZE_DB_PATH`.

## Pubblicazione su PythonAnywhere

L'app espone un `application` WSGI in `wsgi.py`, quindi non serve avviare il server HTTP locale.

1. Carica i file in una cartella, per esempio `/home/veylor1/risonanze`. Se aggiorni un sito già attivo **non cancellare né sovrascrivere** `risonanze.sqlite3` e `risonanze.fernet.key` presenti sul server: contengono account, gruppi e token cifrati.
2. In una console Bash: `pip3 install --user -r requirements.txt`.
3. Copia `.env.example` in `.env` (stessa cartella di `wsgi.py`) e incolla il **Client Secret** preso da Spotify Dashboard → la tua app → Settings → *View client secret*. Il Client ID e il Redirect URI sono già compilati per `veylor1.pythonanywhere.com`.
4. Scheda **Web** → *WSGI configuration file* → sostituisci il contenuto con:

```python
import sys
PROJECT = "/home/veylor1/risonanze"
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)
from wsgi import application
```

5. Nel Spotify Dashboard → Settings → **Redirect URIs** aggiungi esattamente `https://veylor1.pythonanywhere.com/auth/spotify/callback` e salva. In **User Management** aggiungi nome ed email dell'account Spotify che userà l'app.
6. Scheda **Web** → *Reload*. Per verificare la configurazione: `python3 check_server.py` (mostra [OK]/[ERR] senza stampare i segreti).
7. Facoltativo: in **Tasks** aggiungi `python3 /home/veylor1/risonanze/sync_once.py` come attività pianificata, perché il thread di sincronizzazione del sito può fermarsi quando PythonAnywhere riavvia il processo.

Se `RISONANZE_FERNET_KEY` non è impostata, l'app genera una chiave e la salva in `risonanze.fernet.key` (permessi 600) accanto al database. Conserva una copia di quel file: se lo perdi, i token Spotify già salvati non sono più leggibili e ogni utente deve ricollegare Spotify.

Limiti da conoscere:

- **Modalità sviluppo Spotify (dal 2026):** l'account proprietario dell'app deve avere Spotify Premium e l'app può autorizzare al massimo 5 utenti. Chi non è in *User Management* riceve un errore al login con Spotify.
- **Account gratuito PythonAnywhere:** può contattare solo i siti in lista consentita. `check_server.py` mostra se `accounts.spotify.com`, `api.spotify.com` e `itunes.apple.com` sono raggiungibili; un errore 403 significa che serve un piano a pagamento o la richiesta di aggiunta alla lista.

## Configurazione Spotify

1. Crea un'app nel [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Aggiungi come Redirect URI esatto quello del sito, per esempio `http://127.0.0.1:8000/auth/spotify/callback` in locale o `https://tuo-dominio/auth/spotify/callback` online.
3. Configura le variabili d'ambiente **solo sul server**:

```powershell
$env:SPOTIFY_CLIENT_ID = "..."
$env:SPOTIFY_CLIENT_SECRET = "..."
$env:SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8000/auth/spotify/callback"
$key = [Environment]::GetEnvironmentVariable("RISONANZE_FERNET_KEY", "User")
if (-not $key) {
    $key = python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    [Environment]::SetEnvironmentVariable("RISONANZE_FERNET_KEY", $key, "User")
}
$env:RISONANZE_FERNET_KEY = $key
python "app per musica.py"
```

Per hosting HTTPS imposta `SPOTIFY_REDIRECT_URI` sul dominio pubblico e `RISONANZE_COOKIE_SECURE=1`. Il processo deve restare attivo; dietro un reverse proxy TLS, imposta `RISONANZE_HOST=0.0.0.0` se il provider non fornisce già l'host e usa la porta assegnata tramite `PORT`. Non esporre direttamente il server Python su Internet senza un proxy HTTPS e protezioni operative.

Per esporre gratuitamente un'istanza personale senza acquistare un dominio, si può usare [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel). Installa Tailscale sul computer che ospita Risonanze, accedi al tailnet, abilita Funnel per il dispositivo dal pannello amministrativo e avvia l'app sulla porta 8000. Poi esegui `tailscale funnel --bg 8000`: il comando mostra l'URL HTTPS stabile `https://<dispositivo>.<tailnet>.ts.net`. Imposta `SPOTIFY_REDIRECT_URI` su quell'host con `/auth/spotify/callback` e `RISONANZE_COOKIE_SECURE=1`, aggiungi lo stesso Redirect URI esatto nel Spotify Developer Dashboard e riavvia l'app. Verifica lo stato con `tailscale funnel status`. Il computer deve rimanere acceso e connesso a Internet; per l'avvio automatico dopo l'accesso a Windows configura l'app come attività pianificata. Funnel rende il sito raggiungibile pubblicamente: proteggi gli account e non condividere segreti o URL OAuth con parametri `code`.

La chiave Fernet deve essere persistente e segreta (se non la imposti, l'app la crea e la salva da sola in `risonanze.fernet.key`): generala una sola volta, conservala nel secret manager dell'hosting e non rigenerarla tra riavvii, altrimenti i token già cifrati non saranno più leggibili. `SPOTIFY_CLIENT_SECRET`, la chiave Fernet, access token e refresh token restano sul backend. Il browser riceve solo un cookie di sessione HttpOnly.

La sincronizzazione automatica avviene dal server ogni 180 secondi, indipendentemente da Safari. L'API Spotify `recently-played` restituisce una finestra limitata (pagine fino a 50 brani), non garantisce l'intero archivio storico e non espone la durata effettiva di riproduzione. Risonanze salva le durate nominali delle tracce; il tempo in ore è la somma di quelle durate divisa per 3.600.000 e arrotondata per difetto, quindi è una stima, non il tempo reale ascoltato.

Il collegamento Spotify richiede anche il consenso `user-read-private` per mostrare il nome pubblico dell'account. Dopo questa modifica gli account già collegati devono riautorizzare Spotify. Il vinile nella dashboard riproduce un'anteprima breve del catalogo Apple/iTunes, quando disponibile; non riproduce il brano completo di Spotify.

Per gli account Spotify in modalità sviluppo, il proprietario dell'app deve aggiungere gli utenti di prova previsti dal programma Spotify. Nessun test con account reale è stato eseguito senza credenziali autorizzate.

## Dati e privacy

- Password con hash PBKDF2; sessioni tramite cookie `HttpOnly`, `SameSite=Lax`.
- Ogni account può lasciare una sola valutazione globale dell'app da 1 a 5 stelle; il voto non è modificabile e la media è condivisa.
- Immagine profilo importabile in PNG, JPEG o WebP fino a 2 MB, salvata nel database dell'account e servita solo dopo l'autenticazione. Sono disponibili anche sei avatar predefiniti; i membri dello stesso gruppo possono vedere le immagini profilo reciproche, mentre le richieste da utenti esterni al gruppo vengono rifiutate. Il recupero automatico della password non è disponibile: chi la dimentica deve contattare un amministratore.
- Token Spotify cifrati con Fernet nel database SQLite.
- Cronologia legata all'ID account, con chiave univoca su utente, provider e impronta di traccia più `played_at`.
- Disconnettere Spotify elimina i token collegati ma conserva gli ascolti già importati.
- È possibile aggiungere manualmente alla propria cronologia un brano scelto dai risultati del catalogo pubblico iTunes/Apple; vengono salvati titolo, artista, copertina e metadati disponibili, senza confonderlo con un ascolto importato da Spotify.
- Gruppi, membri, inviti e voti delle tier list sono salvati nel database e condivisi tra gli account che partecipano; ogni membro può uscire, i voti di gruppo vengono rimossi e la proprietà passa al membro presente da più tempo. Se esce l'ultimo membro, il gruppo viene eliminato. I vecchi gruppi locali vengono importati al prossimo accesso. I link delle playlist restano invece salvati nel `localStorage` del browser.
- All'avvio il backend crea lo schema SQLite e migra i database preesistenti aggiungendo i campi per anno dell'album, intervallo di retry Spotify e avatar predefinito; non serve applicare SQL manualmente.

## Stato delle piattaforme

| Servizio | Stato | Limite |
|---|---|---|
| Spotify | IMPLEMENTATA MA NON TESTATA con un account reale | Mancano credenziali autorizzate per l'end-to-end; l'API ufficiale fornisce gli ascolti recenti disponibili, non un archivio completo garantito. |
| Amazon Music | BLOCCATA | La Web API V2 e `music::history` sono in closed beta; non è stata fornita l'ammissione per questa applicazione. |
| YouTube Music | BLOCCATA | YouTube Data API non restituisce la cronologia privata; Takeout è un'esportazione, non un feed di sincronizzazione automatica. |

Non è stata creata un'app companion iOS: iOS non consente a un'app di leggere liberamente i brani riprodotti da Spotify, Amazon Music o YouTube Music.

## Test

Esegui i test backend senza account Spotify reale:

```powershell
python -m unittest -v
```

I test usano risposte API controllate per verificare OAuth server-side, cifratura, scadenza token, deduplicazione e separazione degli account. Non rappresentano una verifica end-to-end con Spotify.
