# Recovery Files

Recuperează fișiere șterse de pe discurile acestui PC (Windows 10/11, Python 3.12+, PyQt5).
Nu face copii preventive: folosește doar ce a rămas pe disc după ștergere.

## Pornire

    pip install -r requirements.txt

Apoi dublu clic pe `Porneste.bat`. Windows poate cere permisiunea de administrator: fără ea se vede doar Coșul.

## Folosire

1. Clic pe un disc. Lista apare în 15-45 de secunde, cu ultimele șterse sus.
2. Caută după nume sau folder; filtrează după disc, tip, data ștergerii și stare.
3. Alege fișierele (Ctrl+clic, Shift+clic) și apasă **Recuperează**. Revin în folderul lor.
   **Salvează în alt folder…** le pune unde vrei tu.
4. La final vezi rezultatul pentru fiecare fișier și SHA-256. Un fișier existent nu e niciodată înlocuit.

**Dacă ai șters ceva din greșeală, nu mai scrie nimic pe acel disc până nu îl recuperezi.**

**Selectează tot** alege rândurile afișate (folosește întâi filtrele), iar **Șterge definitiv** face două lucruri,
după confirmare: ce e „În Coș” se șterge de pe disc, iar celelalte rânduri dispar din listă și de la scanările
viitoare. Ele nu ocupă loc, dar conținutul lor nu e suprascris. Clic dreapta, **Arată iar urmele scoase din
listă**, le aduce înapoi.

**Golește Coșul** șterge definitiv Coșul discului ales, după ce arată câte elemente și cât spațiu sunt și cere
confirmarea. Doar fișierele „În Coș” ocupă loc; restul listei sunt urme în spațiul deja liber.

## De ce nu îi trebuie spațiu

- **Din Coș:** fișierul e doar redenumit la loc.
- **Șters definitiv, pe HDD cu NTFS:** e refăcut pe loc. Un fișier nou primește exact clusterele celui șters,
  fără să fie copiate datele. Merge și pe un disc plin.
- **Altfel** (parțial, comprimat NTFS, FAT32/exFAT, copie shadow, SSD): se copiază pe bucăți, fără fișiere
  intermediare, după verificarea spațiului. Pe același disc NTFS, fișierele de peste 64 KB ocolesc clusterele
  altor fișiere șterse. De pe FAT32/exFAT trebuie ales alt disc.
- **Pe SSD cu TRIM** nu se reface pe loc. Un fișier șters de peste 256 MB se salvează doar pe alt disc.

## Stări

| Stare | Înseamnă |
|---|---|
| În Coș | Întreg, în Coșul de reciclare |
| Recuperabil | Clustere libere și început verificat, sau date păstrate în MFT ori într-o copie shadow |
| Nesigur | Clusterele sunt libere, dar conținutul nu s-a putut verifica; la fișiere vechi e adesea deja suprascris |
| Parțial | O parte a fost refolosită; lipsurile sunt înlocuite cu zerouri |
| Suprascris | Nu se mai poate recupera |

„Început verificat” nu garantează restul fișierului. Deschide-l după recuperare.

## Unde caută

Coșul, înregistrările șterse din MFT, jurnalul USN (data ștergerii, nume), copiile shadow existente, FAT32/exFAT.
**Căutare după conținut** citește tot spațiul liber și recunoaște PDF, JPG, PNG, ZIP, DOCX, XLSX, PPTX, EPUB,
MP4, AVI, WAV, WEBP și 7Z. Pe un disc mare durează ore; numele nu se mai știe și găsește doar fișiere nefragmentate.

## De ce un fișier nu ajunge în Coș

Butonul **De ce nu e în Coș?** arată setarea Coșului și ce spune jurnalul discului. Nu trec prin Coș:
Shift+Delete (în Total Commander și Shift+F8), ștergerile făcute de programe și scripturi, fișierele înlocuite
sau mutate pe alt disc, cele peste limita Coșului și cele de pe stick-uri.

## Limite

- **SSD cu TRIM:** ce a fost șters definitiv e de obicei golit în scurt timp. Aplicația nu poate ocoli asta.
- Un fișier creat și șters imediat poate să nu fi ajuns niciodată pe disc.
- Nu se refac permisiunile speciale și fluxurile alternative (ADS). Fișierele criptate EFS nu se pot recupera.
- Pe FAT32/exFAT fișierul e presupus nefragmentat, iar cele din foldere șterse se găsesc doar după conținut.
- Orice fișier nou, chiar și unul recuperat, poate lua înregistrarea MFT a altuia șters. De aceea aplicația ține
  minte în `urme/` numele și pozițiile pe disc găsite la scanare, fără conținut. Folderul se poate șterge oricând.

## Structură

`core/` motorul, `ui/` interfața, `tests/` teste (`python -m pytest`), `scripturi/` probele folosite la dezvoltare.
