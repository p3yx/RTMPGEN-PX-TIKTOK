# RTMPGEN PX TIKTOK

**TOOLS LIVE** — aplikasi Windows untuk live TikTok: generator RTMP lokal di PC,
pembaca komentar LIVE dengan suara AI (Edge TTS), login TikTok langsung dari aplikasi,
dan konfigurasi Server AI 9router langsung di aplikasi. Semua setup RTMP berjalan di PC,
tidak perlu STB.

## Fitur

- **Satu tombol ▶ LIVE / ■ End Live** — tekan LIVE: stream key TikTok di-generate otomatis
  di PC (`generate_rtmp.py`, tanpa GUI, murni Python standard library), URL lengkap tampil
  di kolom **Hasil RTMP** dan tersalin ke clipboard (tempel di OBS → Settings → Stream →
  Server, Stream Key dikosongkan), lalu pantauan komentar mulai bila belum jalan.
  Tekan ■ End Live: pantauan/TTS dan RTMP berhenti semua — unpublish RTMP secara rapi
  (ffmpeg 2 detik), tutup room lewat API, arsipkan `last_stream.json` lama.
- **Kamera/Mic HP via ADB** — tombol **Kamera HP** membuka panel setup langsung di aplikasi:
  unduh ADB+scrcpy resmi ke folder `rtmp-pc\tools` (instance aplikasi sendiri), pilih
  perangkat ADB (USB/WiFi debugging), atur Video/Kamera/ID kamera/Kualitas
  (480p/720p/1080p/Otomatis)/FPS/bitrate video/zoom/senter/mode cepat/rasio +
  Sumber audio (Mic HP, Mic + Kurangi Noise berbasis voice-communication Android,
  Mic Voice Recognition, Mic Camcorder, Suara HP, Tanpa suara), codec/bitrate/buffer
  audio, dan putar-tidak audio di PC (semua tersimpan otomatis), lalu Mulai/Stop.
  Field IP:Port HP + tombol Hubungkan/Cari Otomatis menemukan endpoint WiFi-ADB
  terbaru via mDNS (port berubah tiap restart HP/wireless dimatikan) dan menyimpannya;
  tombol Refresh juga auto-connect ke endpoint terbaru.
  Area setting panel bisa discroll (mouse wheel/scrollbar) dan tombol
  Mulai/Stop/Unduh/Tutup selalu terlihat di bawah.
  AWB/fokus/exposure tetap otomatis dari Android karena scrcpy tidak membuka kontrol
  manualnya; tombol Daftar menampilkan kamera & ukuran valid dari HP ke LOG.
  HP dijaga tetap bangun selama kamera jalan (`--stay-awake`, layar HP mati tidak
  menghentikan kamera); bila patah-patah, pakai USB atau turunkan Kualitas/bitrate
  video. Dropdown **Cerah** di jendela kamera memasang filter color correction
  pada Window Capture di OBS (Normal/Cerah/Sangat cerah) supaya gambar lebih cerah.
- **Buka saat sudah live** — bila OBS sedang streaming, aplikasi otomatis melanjutkan
  pantau komentar dengan key lama; tombol LIVE tidak membuat key baru. End Live tetap
  menutup room. Hasil pengecekan dicatat di `rtmp-pc\resume.log` (berguna bila resume
  tidak terjadi: mis. OBS tidak terbaca atau username kosong).
  Tanpa scrcpy/ADB terpasang pun aplikasi tetap berjalan normal (TTS/RTMP/AI) —
  panel Kamera HP tinggal klik Unduh Tools untuk memasang salinan aplikasi sendiri.
  Jendela instance aplikasi berjudul `RTMPGEN Kamera HP` untuk dipilih di OBS
  Window Capture. Stop hanya mematikan proses milik aplikasi — scrcpy lain yang sedang
  jalan tidak disentuh. Proses scrcpy anak terikat job object Windows (kill-on-close)
  sehingga ikut mati saat aplikasi ditutup, termasuk bila ditutup paksa; scrcpy yatim
  dari instance lama dibersihkan otomatis saat aplikasi dibuka.
  Output scrcpy direkam ke `rtmp-pc\scrcpy-app-*.log` dan
  kegagalan awal dilaporkan ke LOG; khusus "Camera configuration error", video
  otomatis dicoba ulang tanpa mode kecepatan tinggi. Video tampil di jendela
  preview khusus aplikasi (bukan jendela scrcpy lepas) dengan toolbar sendiri:
  Ganti Kamera, Cermin, Mute Mic, Zoom ±, Senter, Snapshot, Layar Penuh, Stop.
  Proses scrcpy diluncurkan tersembunyi (tanpa console) dan hanya muncul setelah
  dibenamkan ke jendela aplikasi; menutup jendela kamera ikut menghentikan kamera/mic.
  Agar capture OBS bersih (tanpa tombol), tekan **Sembunyikan Toolbar** / F9 /
  klik dua kali video — tersimpan otomatis; F9 menampilkan toolbar lagi.
  Tombol **Filter Mic OBS** memasang rantai filter bersih suara di OBS lewat
  obs-websocket: Noise Suppress (RNNoise) → Noise Gate → Compressor (4:1, -20 dB)
  → Limiter, pada source mic HP. Suara luar tertahan di gate, level dirapikan
  kompresor; atur volume akhir di mixer OBS dan pakai headset.
  Dropdown **Sensitivitas mic** menyesuaikan ambang gate + gain: `Normal`,
  `Sensitif (jauh)` (bicara dari jarak jauh tetap terbaca), `Bersih maksimal (dekat)`.
  **Gain mic** (0/+6/+12/+18 dB) untuk suara bicara yang pelan dan **EQ anti-rumble**
  (potong gemuruh angin + hiss). Buffer audio "Otomatis" kini 100 ms agar suara tidak
  pecah/statis seperti radio tanpa sinyal.
  Satu proses scrcpy saja untuk video+audio — pisahkan di OBS lewat Window Capture
  (gambar) + Application Audio Capture (mic); dua proses pada HP yang sama bentrok
  di server scrcpy dan membuat jendela dobel.
- **Login TikTok** — tombol login membuka browser Edge/Chrome ke halaman login TikTok
  dengan profil khusus. Setelah login berhasil (termasuk 2FA bila diminta), cookies
  ditangkap otomatis lewat CDP dan disimpan ke `rtmp-pc\cookies.txt`. Tidak perlu
  mencari/menempel cookie secara manual (kolom paste cookie tetap ada sebagai cadangan).
- **⚙ Menu RTMP** — semua pengaturan generator dalam satu jendela: judul, region,
  topik, dropdown game TikTok (1500 game, dengan kotak **Cari game** untuk menyaring
  berdasarkan nama/potongan id — Enter memilih hasil pertama), replay/close-room/age-restricted,
  file cookies + status login, nama output, tes koneksi, toggle LIVE/End Live, reset.
- **Pembaca komentar LIVE** — komentar/gift/follow/join tampil real time berwarna per
  kategori, dibacakan dengan Edge TTS; komentar yang sudah dibaca tidak diulang
  (dedupe per user+teks), ada sapaan penonton, auto-jawab AI, dan terjemahan otomatis.
- **Server AI (9router)** — field URL + API key + model langsung di aplikasi.
  Jawaban AI dan terjemahan memakai endpoint ini (default yang dipakai:
  `http://192.168.0.157:20128/v1` ke 9router di STB).

## Cara pasang (pakai langsung, tanpa build)

1. Unduh `RTMPGEN PX TIKTOK.exe` dari halaman **Releases** repo ini
   (atau build sendiri, lihat bagian di bawah).
2. Prasyarat di PC:
   - Windows 10/11.
   - `ffmpeg` dan `ffplay` di PATH, misalnya: `winget install Gyan.FFmpeg`
   - Browser **Chrome atau Edge** (dipakai untuk jendela login TikTok).
   - **OBS Studio** untuk menayangkan live.
3. Jalankan EXE. Folder data `rtmp-pc` dibuat di samping EXE saat pertama tersimpan
   (atau arahkan dengan env `PEYX_RTMP_DIR`; folder `D:\tools\tts\rtmp-pc` dipakai
   otomatis bila ada).
4. Klik **Login TikTok** (baris RTMP di jendela utama, atau di Menu RTMP bagian
   Cookies). Di jendela browser yang terbuka, login ke akun TikTok sampai selesai.
   Aplikasi mendeteksi session login, memvalidasi cookies ke server TikTok, lalu
   menyimpannya ke `rtmp-pc\cookies.txt`. Status Cookies di Menu RTMP berubah menjadi
   `OK (... char, session=ya)`. Menutup browser = batal; cookies lama tidak diubah.
5. Buka **⚙ Menu RTMP**, atur judul live, region, topik, dan game. Semua perubahan
   langsung tersimpan ke `rtmp-pc\config.json`.
6. Tekan **▶ LIVE**. URL lengkap (server + stream key) tampil di kolom **Hasil RTMP**
   dan otomatis tersalin ke clipboard (bisa disalin ulang dengan tombol **Salin**).
   Di OBS: Settings → Stream → Server = tempel URL tersebut, Stream Key
   **kosongkan**, lalu Start Streaming. Bila live ditolak karena key kedaluwarsa,
   akhiri dengan End Live lalu tekan LIVE lagi untuk key baru.
7. (Opsional) Server AI: isi **URL** dan **Key** pada baris “SERVER AI (9router STB)”
   di kartu kontrol, pilih model di dropdown **Agent**, klik **Simpan AI**, lalu
   **Tes** untuk memastikan endpoint menjawab. Tersimpan ke `rtmp-pc\ai_server.json`
   dan langsung berlaku tanpa restart.
8. Username TikTok diisi di kartu atas. Menekan **LIVE** sudah termasuk mulai pantau
   (generate RTMP + pantauan komentar/TTS dalam satu tombol); tidak ada tombol pantau terpisah.
9. Selesai live: Stop Streaming di OBS, lalu tombol yang sama (**■ End Live**) di aplikasi —
   pantauan/TTS dan RTMP langsung berhenti semua.

## Cara pasang dari source (developer)

Prasyarat: Python 3.11+ (teruji di 3.15), `ffmpeg`/`ffplay` di PATH, Chrome/Edge.

```powershell
git clone https://github.com/p3yx/RTMPGEN-PX-TIKTOK.git
cd RTMPGEN-PX-TIKTOK
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python peyx-tts-popup.py
```

### Build EXE sendiri

```powershell
build.bat
```

Hasilnya di `dist\RTMPGEN PX TIKTOK.exe` (inti build-nya perintah PyInstaller di
`build.bat`). Salin EXE ke folder mana pun; data runtime (`rtmp-pc`) dibuat di
samping EXE.

## Konfigurasi

| File / env | Isi |
| --- | --- |
| `rtmp-pc\config.json` | title, region (`id`, `us`, … atau kosong = Auto), replay, close_room, mature, topic, game_tag, cookies, output. Contoh: `rtmp-pc.example\config.json` |
| `rtmp-pc\cookies.txt` | cookies TikTok (string `nama=nilai; …`), diisi otomatis oleh tombol **Login TikTok** atau paste manual |
| `rtmp-pc\ai_server.json` | baseURL, apiKey, model Server AI 9router |
| `rtmp-pc\last_stream.json` | hasil generate terakhir (streamKey + URL lengkap) — dibuat oleh aplikasi |
| `PEYX_AI_BASE`, `STB_API_KEY`, `PEYX_AI_MODEL` | override Server AI dari environment (prioritas di bawah `ai_server.json`) |
| `PEYX_RTMP_DIR` | paksa lokasi folder `rtmp-pc` |

Prioritas Server AI saat aplikasi dibuka: `ai_server.json` > env > config OpenCode
(provider `stb9r`).

## Struktur project

| File | Fungsi |
| --- | --- |
| `peyx-tts-popup.py` | aplikasi utama (GUI, antrean TTS, toggle LIVE/End Live, Menu RTMP, Login TikTok, Kamera HP ADB, Server AI) |
| `tiktok-comment-tts.py` | inti TTS: persona, sapaan, antrean suara, pembersihan teks |
| `generate_rtmp.py` | generator RTMP headless (tanpa dependensi pihak ketiga): create room, end room, renew cookies |
| `build.bat` | build EXE satu file dengan PyInstaller |
| `rtmp-pc.example\config.json` | contoh konfigurasi generator |
| `.env.example` | contoh variabel environment AI |

## Keamanan

Jangan pernah commit file berikut (sudah masuk `.gitignore`):

- `rtmp-pc\cookies.txt` — kredensial sesi TikTok
- `rtmp-pc\ai_server.json` — API key Server AI
- `rtmp-pc\last_stream.json` / `old-last_stream.json.*` — stream key TikTok
- token GitHub atau secret lain dalam bentuk apa pun

## Catatan

- EXE satu file butuh beberapa detik saat pertama dibuka (ekstrak ke folder temp).
- Batas tunggu login di browser 10 menit; login dua faktor (2FA/kode) diselesaikan
  di jendela browser seperti biasa.
- OBS adalah aplikasi terpisah; aplikasi ini hanya menyiapkan URL RTMP-nya.
