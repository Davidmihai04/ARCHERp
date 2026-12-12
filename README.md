# ARCHER

## Conturi asociate în profil

În formularul de influencer, selectează Instagram, TikTok sau YouTube și apasă „Autentificare [platformă]”. Numele de utilizator și audiența sunt preluate automat din contul conectat; nu pot fi introduse manual. Profilul nu se poate salva fără autentificare și un număr de urmăritori sau abonați furnizat de platformă. Aprecierile și vizualizările sunt private.

În formularul de completare a profilului, secțiunea „Conturi asociate” permite conectarea, reautentificarea și eliminarea conturilor Instagram, TikTok și YouTube. Actualizarea statisticilor se face la cerere. Tokenurile sunt folosite doar de server în timpul cererii și nu sunt afișate în formular. Nu folosi parole, chei API sau secrete de aplicație în formular. Folosește HTTPS sau, pentru dezvoltare locală, localhost.

Pentru butoanele de autentificare directă, înregistrează aplicația la furnizori, solicită permisiunile din tabel și setează variabilele de mediu ale procesului server înainte de pornire. Nu păstra secrete în directorul servit de site. Setează `ARCHER_ORIGIN` la adresa HTTPS a aplicației fără slash final. Pentru YouTube este acceptat local și `http://localhost:8000`. Înregistrează la fiecare furnizor adresa exactă formată din origine și calea din tabel. Intră în ARCHER folosind aceeași origine.

| Platformă | Variabile pe server | Cale de revenire | Permisiuni |
|---|---|---|---|
| YouTube Data API v3 și YouTube Analytics API | YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET | /api/channels/callback/YouTube | youtube.readonly și yt-analytics.readonly |
| Instagram Login pentru Creator sau Business | INSTAGRAM_CLIENT_ID, INSTAGRAM_CLIENT_SECRET | /api/channels/callback/Instagram | instagram_business_basic și instagram_business_manage_insights |
| TikTok Login Kit pentru web | TIKTOK_CLIENT_ID (client key), TIKTOK_CLIENT_SECRET | /api/channels/callback/TikTok | user.info.basic, user.info.profile, user.info.stats și video.list |

Fiecare import înlocuiește doar statisticile aceluiași cont pe platforma respectivă. Pentru schimbarea contului folosește „Elimină”. Datele expiră după 28 de zile și se curăță la următoarea accesare a API-ului. Eliminarea din ARCHER nu revocă permisiunile din setările furnizorului.

## Social, profiluri și Rising

Social este disponibil după autentificare. Membrii pot publica text, linkuri și clipuri MP4 sau WebM de până la 25 MB. Pagina fiecărui cont reunește profilul și postările. Datele profilului sunt vizibile celorlalți doar după aprobare și activarea publicării. Postările rămân vizibile membrilor și când datele profilului sunt ascunse. Linkurile distribuite necesită acces la același server.

Pagina Home poate fi deschisă temporar fără autentificare din butonul „Home” al paginii principale pentru consultarea profilurilor publice. Crearea și publicarea profilurilor necesită autentificare.

Analytics arată totalurile proprii, primele urmăriri active din ultimele 7, 14 sau 28 de zile și vizualizările cumulative din Analytics campanii. Rising include maximum 10 influenceri publici aprobați cu un cont creat în ultimele 90 de zile și o audiență sincronizată de 1–9.999. Se compară două intervale consecutive de 7 zile. Contează prima urmărire a contului, încă activă, de la un membru cu profil aprobat. Sunt necesare cel puțin două urmăriri noi în intervalul recent și o creștere față de cel anterior. Clasamentul folosește diferența absolută, apoi numărul recent. Datele se colectează de la activarea funcției.

## Analytics campanii și confirmări interne

După autentificare, deschide Analytics campanii din director. Fiecare cont își gestionează propriile rezultate. Alege introducerea manuală, importul CSV după modelul descărcabil sau preluarea la cerere prin API. O postare are un singur rezultat pe cont și platformă. Sincronizarea înlocuiește cifrele cumulative. Sumele se introduc manual, în lei. Pentru CSV folosește UTF-8, separatorul punct și virgulă, fără delimitatori în valori, date AAAA-LL-ZZ și câmpuri de venit sau cost goale când lipsesc.

- YouTube folosește [videos.list](https://developers.google.com/youtube/v3/docs/videos/list) și o cheie YouTube Data API v3 introdusă în formular sau configurată în variabila de mediu YOUTUBE_API_KEY a serverului.
- Instagram folosește [Instagram API cu Instagram Login](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api), ID-ul numeric media și un token profesional cu instagram_business_basic și instagram_business_manage_insights. Pentru linkuri publice fără acces la Insights folosește CSV.
- TikTok folosește [Query Videos](https://developers.tiktok.com/docs/en/tiktok-api-v2-video-query), ID-ul video și un token cu video.list pentru titularul postării.

Folosește tokenuri proprii doar pe serverul local sau pe o instalare HTTPS de încredere. Se transmit pentru fiecare sincronizare. Nu cere tokenul partenerului. Pentru conținutul acestuia, solicită un raport cu cifrele agregate.

În Plăți și activități, profilurile aprobate aleg un partener public verificat. Brandul trimite referința și suma, iar influencerul verifică extrasul înainte să confirme. Influencerul trimite linkul postării, iar firma verifică livrabilul. O contestație necesită un motiv. Deciziile sunt definitive în aplicație. Pentru corecturi după contestare se trimite o cerere nouă. Acest istoric este separat de valorile declarate în Analytics campanii.

Site-ul este pregătit ca **Progressive Web App (PWA)**. Aceeași aplicație poate fi instalată pe Android și Windows din browser și poate păstra ghidul disponibil offline după prima încărcare. Directorul de influenceri folosește un API local și o bază de date SQLite.

## Pornire locală

Din folderul proiectului rulează:

```powershell
python server.py
```

Apoi deschide `http://localhost:8000`. Serverul creează `influencers.sqlite3` automat. Dacă Python este instalat prin Python Launcher, poți porni aplicația cu `py server.py`.

Influencerii își pot crea cont cu e-mail și parolă, apoi își pot completa fotografia (opțională), domeniul, informațiile descriptive opționale despre audiență, tarifele, colaborările și portofoliul. Username-ul și numărul de urmăritori sau abonați se preiau automat prin autentificarea contului Instagram, TikTok sau YouTube ales. La autentificare sunt necesare doar e-mailul și parola. Numele public și username-ul social sunt unice.

## Verificarea identității influencerilor

Un profil nou rămâne ascuns din director până la aprobarea manuală. După salvarea profilului, creatorul primește un cod unic și îl adaugă temporar în bio-ul public al contului Instagram, TikTok sau YouTube declarat. Administratorul verifică public username-ul și codul, apoi rulează:

```powershell
python server.py pending
python server.py approve ID
```

Înlocuiește `ID` cu cel din lista de cereri. Comanda de aprobare afișează platforma, username-ul și codul, apoi cere confirmarea exactă a username-ului. Aprobă numai după ce ai verificat tu însuți că acel cod apare în bio-ul contului social. La schimbarea username-ului, profilul revine automat în așteptarea verificării.

Datele se află pe calculatorul unde rulează serverul. Pentru conturi utilizabile de mai multe persoane, publică atât interfața, cât și `server.py` pe un serviciu de găzduire HTTPS cu suport Python și păstrează baza de date pe un volum persistent. O găzduire statică singură nu poate salva conturi și profiluri.

## Publicare și instalare PWA

Pentru instalarea aplicației PWA, publică interfața pe o adresă HTTPS și păstrează structura fișierelor:

```text
index.html
manifest.webmanifest
service-worker.js
icons/
  icon.svg
  icon-192.png
  icon-512.png
```

PWA nu se instalează direct prin dublu clic pe `index.html`; browserul are nevoie de HTTPS (sau de `localhost` pentru dezvoltare) pentru manifest și cache offline. După publicare, deschide adresa HTTPS și încarcă pagina o dată cu conexiune la internet.

Directorul, conturile și aprobările au nevoie și de `server.py` și de un volum persistent pentru SQLite. Găzduirea statică singură permite doar instalarea și afișarea paginilor; nu salvează conturi. Păstrează baza de date privată pe server.

## Instalare pe Android

Deschide site-ul în Chrome, apoi apasă **Instalează aplicația** dacă apare în pagină sau alege **⋮ → Instalează aplicația / Adaugă la ecranul de pornire**. Aplicația va apărea pe ecranul principal și se va deschide într-o fereastră proprie.

## Instalare pe Windows

Deschide site-ul în Microsoft Edge sau Chrome. Apasă **Instalează aplicația** dacă apare în pagină sau folosește pictograma de instalare din bara de adrese ori meniul browserului (**Apps → Install this site as an app** în Edge). Aplicația instalată poate fi fixată în Start sau în bara de activități.

Modificările ulterioare ale paginii se publică pe aceeași adresă. Service worker-ul va prelua versiunea nouă și va actualiza copia offline.

## Verificarea conturilor Business în doi pași

1. La introducerea CUI-ului, serverul interoghează serviciul web ANAF și completează automat denumirea juridică. Rezultatul este păstrat local în SQLite cel mult 24 de ore.
2. Utilizatorul alege website-ul sau contul social oficial, generează un cod unic și îl publică într-o pagină vizibilă ori în bio. Profilul rămâne ascuns până când administratorul verifică manual că sursa aparține companiei și afișează codul.

Administratorul vede cererile și sursele de dovadă cu:

```powershell
python server.py pending
python server.py approve business ID
```

La aprobare, confirmă codul publicat și CUI-ul după verificarea sursei oficiale. CUI-ul găsit în registru identifică firma; codul publicat și revizuirea sursei reduc riscul ca alt utilizator să revendice profilul. Serviciul ANAF folosit este documentat în [lista oficială a serviciilor web sincron](https://static.anaf.ro/static/10/Anaf/Informatii_R/Servicii_web/servicii_sincron.html). Dacă ANAF nu răspunde, verificarea CUI nu poate continua până la o nouă încercare.
