# Siphon

**Self-Hosted Music Ingestor για Navidrome & Amperfy (iOS)**

Το **Siphon** σου επιτρέπει να αποθηκεύεις τραγούδια ή ολόκληρες λίστες από το **YouTube** και το **YouTube Music** με **1 κλικ** κατευθείαν στη δική σου βιβλιοθήκη στο **Navidrome**, έτοιμα για streaming και offline λήψη στο **Amperfy**.

---

## Τι κάνει αυτόματα το Siphon

1. **1-Click Browser Extension (Manifest V3):** Προσθέτει κουμπί `Save to Library` / `Save Playlist` σε YouTube & YouTube Music με μη-δεσμευτικό Toast 5 δευτερολέπτων (`Edit` / `Undo`).
2. **Βέλτιστος Ήχος για iOS/Amperfy:** Κατεβάζει `.m4a` (AAC), κόβει μη-μουσικά intros/outros μέσω **SponsorBlock** και εφαρμόζει **ReplayGain** (`rsgain`) για ομοιόμορφη ένταση.
3. **Καθαρά Metadata & Εξώφυλλα:** Καθαρίζει τον θόρυβο (`Official Video`, `Lyrics`, `4K` κ.λπ.), βρίσκει επίσημο Άλμπουμ/Έτος/Εξώφυλλο από το **MusicBrainz**, ή κόβει το YouTube thumbnail σε **1:1 τετράγωνο JPEG** μέσω `ffmpeg`, και ενσωματώνει όλα τα atoms (`ARTIST`, `ALBUMARTIST`, `TITLE`, `ALBUM`, `DATE`, `covr`) με `mutagen`.
4. **Λίστες & Άμεσο Scan στο Navidrome:** Οργανώνει τα αρχεία σε `/music/{Artist}/{Album}/{Title}.m4a`, ενημερώνει `.m3u` λίστες, δημιουργεί την έξυπνη λίστα `Siphon — Recently Added` (`.nsp`) και καλεί αυτόματα το Subsonic `startScan`.
5. **Web Dashboard (`/`):** Ελαφρύ UI για παρακολούθηση της ουράς, προσθήκη links από κινητό, retry και διόρθωση (`re-tag`) κομματιών `needs_review` χωρίς επανάληψη λήψης.

---

## 1. Εγκατάσταση στον Server (Docker Compose)

1. Κλωνοποίησε το αποθετήριο στον server όπου τρέχει το Navidrome:
   ```bash
   git clone https://github.com/Kontses/Siphon.git
   cd Siphon
   ```

2. Δημιούργησε το αρχείο `.env` από το πρότυπο:
   ```bash
   cp .env.example .env
   ```
   Άνοιξε το `.env` και όρισε:
   - `API_KEY`: Ένα δικό σου ισχυρό μυστικό κλειδί.
   - `NAVIDROME_USER` & `NAVIDROME_PASSWORD`: Τα στοιχεία του χρήστη σου στο Navidrome (ώστε το Siphon να ενεργοποιεί άμεσα `startScan`).

3. Έλεγξε στο `docker-compose.yml` ότι το volume μουσικής του `siphon` δείχνει **στον ίδιο φάκελο** με το `navidrome` (π.χ. `"C:/Users/Βασίλης/Desktop:/music"` — στο Navidrome ως `:ro`, στο Siphon χωρίς `:ro` ώστε να γράφει τα αρχεία).

4. Εκκίνησε τα containers:
   ```bash
   docker compose up -d --build
   ```

5. Άνοιξε στον browser το Dashboard του Siphon:
   - Τοπικά: `http://localhost:8000`
   - Μέσω Tailscale: `http://100.89.209.78:8000`

---

## 2. Εγκατάσταση του Browser Extension (Chrome / Brave / Edge)

1. Άνοιξε στον browser τη σελίδα επεκτάσεων:
   - Chrome: `chrome://extensions`
   - Brave: `brave://extensions`
   - Edge: `edge://extensions`
2. Ενεργοποίησε πάνω δεξιά το **Developer mode** (*Λειτουργία προγραμματιστή*).
3. Πάτησε **Load unpacked** (*Φόρτωση αποσυμπιεσμένης*) και επίλεξε τον φάκελο **`extension`** μέσα από το project `Siphon`.
4. Κάνε κλικ στο εικονίδιο του **Siphon** στη γραμμή εργαλείων:
   - Βάλε το **Backend URL** (π.χ. `http://100.89.209.78:8000`).
   - Βάλε το **`API_KEY`** που όρισες στο `.env`.
   - Πάτησε **Αποθήκευση & Δοκιμή Σύνδεσης**.

Πλέον, σε κάθε βίντεο ή λίστα στο `youtube.com` και `music.youtube.com`, εμφανίζεται το κουμπί **Save to Library**!

---

## 3. Αυτόματος Offline Συγχρονισμός στο iPhone (Amperfy)

1. Άνοιξε το **Amperfy** στο iOS (συνδεδεμένο στο Navidrome σου μέσω Tailscale).
2. Πήγαινε στην καρτέλα **Playlists**.
3. Θα βρεις τόσο τις `.m3u` λίστες σου όσο και την αυτόματη έξυπνη λίστα **`Siphon — Recently Added`**.
4. Άνοιξε τη λίστα και πάτα το εικονίδιο **Download** για να αποθηκεύονται τα κομμάτια τοπικά στη συσκευή σου!

> **Tip για προσθήκη από iPhone:** Μπορείς ανά πάσα στιγμή να ανοίξεις το `http://100.89.209.78:8000` από τον Safari στο iPhone και να κάνεις επικόλληση οποιοδήποτε YouTube link!

---

## 4. Προαιρετικό: `cookies.txt` (για Age-Restricted κομμάτια)

Αν κάποιο βίντεο απαιτεί σύνδεση ηλικίας ή το YouTube εμφανίσει rate-limit, εξήγαγε ένα `cookies.txt` (Netscape format) και τοποθέτησέ το στον φάκελο δεδομένων του Siphon (`G:/Epektasi_Xeriou/siphon/data/cookies.txt`). Το Siphon το εντοπίζει και το χρησιμοποιεί αυτόματα.
