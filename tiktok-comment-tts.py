"""
Peyx AI - karakter streamer yang membacakan komentar LIVE TikTok dengan Edge TTS.

Pemakaian (saat LIVE):
    python tiktok-comment-tts.py "@username_anda"      # kutip: @argumen ditelan PowerShell

Opsi environment:
    TTS_VOICE = id-ID-ArdiNeural (pria) / id-ID-GadisNeural (wanita)   [default: Ardi]
    TTS_RATE  = override kecepatan, mis. "+10%" (default: dinamis per kalimat)
    WELCOME / FOLLOW / GIFT = 1/0 untuk menyalakan-mematikan reaksi
    IDLE_CHAT = 1/0 untuk ngobrol sendiri saat sepi                     [default: 1]
"""
import asyncio
import collections
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request

import edge_tts
from TikTokLive import TikTokLiveClient
from TikTokLive.events import (
    CommentEvent, ConnectEvent, DisconnectEvent,
    FollowEvent, GiftEvent, JoinEvent, LikeEvent, ShareEvent,
)

VOICE = os.environ.get("TTS_VOICE", "id-ID-ArdiNeural")
RATE_OVERRIDE = os.environ.get("TTS_RATE")
WELCOME = os.environ.get("WELCOME", "1") == "1"
WELCOME_WINDOW = int(os.environ.get("WELCOME_WINDOW", "3600"))   # jangan sapa ulang orang yang sama selama 1 jam
FOLLOW = os.environ.get("FOLLOW", "1") == "1"
GIFT = os.environ.get("GIFT", "1") == "1"
IDLE_CHAT = os.environ.get("IDLE_CHAT", "0") == "1"   # default: diam saat sepi
BOT_NAME = os.environ.get("BOT_NAME", "Peyx AI")

PLAY_CMD = "ffplay"
TTS_GAIN = os.environ.get("TTS_GAIN", "3")   # 3 = +9,5 dB, cukup mengalahkan suara game
TTS_VOLUME = os.environ.get("TTS_VOLUME", "+40%")   # volume dari Edge TTS sendiri
AUDIO_FILTER = os.environ.get("TTS_FILTER", f"volume={TTS_GAIN},alimiter=limit=0.95")


def clean_text(text: str, max_len: int = 200) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "."
    return text


def is_question(t: str) -> bool:
    """Pertanyaan walau tanpa '?' dan walau kata tanya tidak di awal
    (mis. 'pangkat apa bang')."""
    low = t.lower()
    if t.rstrip().endswith("?"):
        return True
    pattern = (r"\b(apa|apaan|gimana|bagaimana|kok|kenapa|mengapa|ngapain|berapa|dimana|di mana|"
               r"kapan|siapa|bisa|bisakah|boleh|maksudnya|emang|memang|iya kah|iya nih)\b")
    return bool(re.search(pattern, low))


class Persona:
    """Karakter streamer: pilih kalimat sesuai maksud komentar, tanpa ulangan beruntun."""

    GREET = ("Halo guys, {n}!", "Hai guys, {n} datang!", "Yo {n}, halo guys!")
    WELCOME = (
        "Selamat datang {n}!",
        "Halo {n}, selamat datang!",
        "Hai {n}, selamat datang ya!",
        "Selamat datang {n}, santai aja di sini.",
        "Halo {n}, welkom!",
        "Eh ada {n}, selamat datang!",
        "Salam hangat buat {n}, selamat datang!",
        "Hai {n}, selamat datang. Tap tap dulu ya guys.",
        "Selamat datang {n}! Jangan lupa tap tap ya guys.",
        "Nah {n} ikut nimbrung, selamat datang!",
        "Welcome {n}! Semoga betah di live ini.",
    )
    THANKS = ("Sama-sama guys!", "Siap kak {n}, makasih!", "Makasih balik ya {n}!")
    PRAISE = ("Wah makasih guys!", "Mantap {n}, makasih!", "Asik, makasih ya {n}!")
    QUESTION = (
        "Hmm, {q} Pertanyaan bagus nih guys.",
        "Oke guys, dari {n}: {q} Saya jawab sebisa mungkin ya.",
        "{q} Wah, {n} nanya yang menarik nih guys.",
    )
    GENERIC = (
        "Hai guys, {n} {t}",
        "Oke {n}, {t}",
        "Wah {n}, {t}",
        "{t} Siap {n}!",
        "{t} Wkwk guys, {n}.",
    )
    LAUGH = ("Wkwk {n}.", "Hahaha {n}, lucu guys.", "Wkwk parah, {n}.")
    FOLLOW = (
        "Makasih ya {n} sudah follow!",
        "Wah {n} follow, makasih banyak!",
        "Thanks {n} udah follow, mantap!",
        "Follow dari {n}, makasih banget!",
        "Sip {n}, makasih sudah follow ya!",
        "Ditunggu terus ya {n}, makasih follow-nya!",
    )
    RETURN = (
        "Eh {n} balik lagi, selamat datang kembali!",
        "Welkom bek {n}, selamat datang kembali!",
        "{n} datang lagi, selamat datang kembali!",
        "Hai {n}, balik lagi ya, selamat datang kembali!",
        "Selamat datang kembali {n}! Gas lagi ya.",
        "Kembali lagi {n}, siap siap tap tap!",
        "Nah {n} nongol lagi, selamat datang kembali!",
        "Semangat {n}, selamat datang kembali!",
    )
    GIFT = ("Makasih {n} untuk {g}!", "Wih {n}, makasih {g}-nya!", "{g} dari {n}, makasih guys!")
    SHARE = ("Makasih {n} sudah share live ini!", "Wah {n} share, makasih ya!")
    LIKE = (
        "Makasih like-nya {n}!",
        "Wah {n} like, makasih ya!",
        "Like dari {n}, makasih banyak!",
        "Thanks like-nya {n}, mantap!",
        "Makasih {n} sudah like live-nya!",
    )
    IDLE = (
        "Eh, hari ini panas banget ya. Saya sampai kipas-kipas terus.",
        "Tadi saya makan mie ayam, enak banget. Pedasnya pas.",
        "Hmm, jadi penasaran, kopi atau teh nih yang paling enak buat begadang? Saya kopi hitam sih.",
        "Kadang saya suka mikir sendiri: kalau bisa libur sehari, enaknya ngapain ya? Tidur seharian kayaknya enak.",
        "Eh, cerita dikit, tadi pagi saya bangun kesiangan, buru-buru nyalain PC, haha.",
        "Saya suka banget hujan. Kalau hujan, tidur jadi enak banget kan.",
        "Jadi tadi sore saya lihat kucing liar di depan rumah, lucu banget, tidur di kursi.",
        "Eh ngomong-ngomong, kalian pernah nggak sih makan indomie tengah malam lalu nyesel? Haha.",
        "Hari ini santai banget ya. Kadang enak juga live tanpa tujuan, cuma ngobrol.",
        "Saya jadi ingat waktu kecil dulu suka main layangan, sekarang jarang banget kelihatan.",
    )

    def __init__(self):
        self.bags = {}
        self.last = {}
        self.count = 0
        self.last_activity = time.monotonic()
        self.likes = 0
        self.last_like_thanks = 0.0

    def touch(self):
        self.last_activity = time.monotonic()

    def _choose(self, pool, kind, **kw):
        # tas acak: semua kalimat terpakai dulu sebelum mulai dari awal lagi
        bag = self.bags.setdefault(kind, [])
        if not bag:
            bag.extend(pool)
            random.shuffle(bag)
            if len(bag) > 1 and bag[-1] == self.last.get(kind):
                bag[0], bag[-1] = bag[-1], bag[0]
        line = bag.pop()
        self.last[kind] = line
        return line.format(**kw)

    def welcome(self, n):
        self.touch()
        return self._choose(self.WELCOME, "welcome", n=n)

    def returning(self, n):
        """Sapaan untuk penonton yang pernah masuk sebelumnya."""
        self.touch()
        return self._choose(self.RETURN, "return", n=n)

    def follow(self, n):
        self.touch()
        return self._choose(self.FOLLOW, "follow", n=n)

    def gift(self, n, g):
        self.touch()
        return self._choose(self.GIFT, "gift", n=n, g=g)

    def share(self, n):
        self.touch()
        return self._choose(self.SHARE, "share", n=n)

    def like(self, count, n="kak"):
        """Ucapan terima kasih like, menyebut nama, maksimal sekali per 5 detik."""
        self.likes += count
        now = time.monotonic()
        if now - self.last_like_thanks > 5:
            self.likes = 0
            self.last_like_thanks = now
            self.touch()
            return self._choose(self.LIKE, "like", n=n)
        return None

    def comment(self, n, t):
        self.count += 1
        self.touch()
        low = t.lower()
        if re.fullmatch(r"(halo|hai|hi|hello|p|assalamualaikum|permisi)[\s!.?]*", low):
            return self._choose(self.GREET, "greet", n=n)
        if re.search(r"(makasih|terima kasih|thanks|thx)", low):
            return self._choose(self.THANKS, "thanks", n=n)
        if re.search(r"(keren|bagus|mantap|pro|hebat|nice)", low):
            return self._choose(self.PRAISE, "praise", n=n)
        if re.fullmatch(r"(wkwk+|wkwkwk+|haha+|hehe+|lol)[\s!.]*", low):
            return self._choose(self.LAUGH, "laugh", n=n)
        if is_question(t):
            return self._choose(self.QUESTION, "question", n=n, q=t)
        return self._choose(self.GENERIC, "generic", n=n, t=t)

    def idle(self):
        if time.monotonic() - self.last_activity < 18:   # jangan menyela saat baru ada aktivitas
            return None
        return self._choose(self.IDLE, "idle")


def prosody():
    """Variasi kecepatan & nada supaya tidak terdengar robot."""
    if RATE_OVERRIDE:
        return RATE_OVERRIDE, "+0Hz"
    rate = random.choice(("+0%", "+5%", "+10%", "+10%", "+15%"))
    pitch = random.choice(("-5Hz", "+0Hz", "+0Hz", "+5Hz", "+10Hz"))
    return rate, pitch


class TTSQueue:
    """Antrian dengan prioritas: sambutan dan reaksi didahulukan dari komentar."""

    def __init__(self):
        self.high = collections.deque()
        self.low = collections.deque()
        self.event = asyncio.Event()

    async def put(self, item, high: bool = False):
        (self.high if high else self.low).append(item)
        self.event.set()

    async def get(self):
        while True:
            if self.high:
                return self.high.popleft()
            if self.low:
                return self.low.popleft()
            self.event.clear()
            await self.event.wait()

    def task_done(self):
        pass

    def empty(self) -> bool:
        return not self.high and not self.low


_STYLISH = str.maketrans({})


_ROMAN_SUFFIX = {
    "ii", "iii", "iv", "vi", "vii", "viii", "ix", "xi", "xii", "xiii", "xiv", "xv",
    "xvi", "xvii", "xviii", "xix", "xx", "xxi", "xxii",
}


def _spell_roman(match):
    word = match.group(0)
    return " ".join(word) if word.lower() in _ROMAN_SUFFIX else word


try:
    from unidecode import unidecode as _unidecode
except ImportError:
    _unidecode = None


def speakable(text):
    """Normalisasi ke ASCII supaya emoji/karakter aneh tidak ikut dibaca."""
    text = (text or "").translate(_STYLISH)
    # 1) normalisasi Unicode dulu: huruf gaya (math, fullwidth, circled) dipetakan tepat
    text = unicodedata.normalize("NFKD", text)
    # 2) sisa aksara non-Latin (Thai, Arab, Hindi, CJK) baru ditebak ke Latin
    if _unidecode:
        out = []
        for ch in text:
            if ord(ch) < 128 or unicodedata.combining(ch):
                out.append(ch)
            else:
                out.append(_unidecode(ch))
        text = "".join(out)
    text = text.encode("ascii", "ignore").decode("ascii")
    # "vii"/"xii" dst. jangan dibaca sebagai angka Romawi - eja per huruf
    text = re.sub(r"\b[IVXLCDMivxlcdm]{2,}\b", _spell_roman, text)
    # simbol yang dilewati TTS -> ganti kata
    text = text.replace("&", " dan ")
    # nama brand & kata Inggris diganti DULU, sebelum filter emoticon: filter
    # xD/xP bisa mengira "xp" di "maxpower" sebagai emoticon lalu menghapusnya
    # (dulu "maxpower" -> "ma ower" -> terbaca "ma wer").
    text = re.sub(r"\bPeyxDev\b", "Peiks Dev", text, flags=re.I)
    text = re.sub(r"(?<![A-Za-z0-9])max\s*power(?![A-Za-z])", "maks pawer", text, flags=re.I)
    text = re.sub(r"\bwelcome\b", "welkom", text, flags=re.I)
    text = re.sub(r"\bthanks\b", "makasih", text, flags=re.I)
    text = re.sub(r"\bback\b", "bek", text, flags=re.I)
    # emoticon teks (;), :D, :P, xD, dll.) jangan dibaca jadi "wink"/"kedip".
    # Hanya emoticon yang berdiri sendiri; "xp" di dalam kata (expert, maxpower123)
    # tidak boleh ikut terhapus.
    text = re.sub(r"(?<![A-Za-z0-9])[:;=8xX]-?[)(\]\[DPpOo/\\|*]+(?![A-Za-z0-9])", " ", text)
    # garis bawah di nickname (maxpower_07) dibaca "underscore" -> jadi spasi
    text = text.replace("_", " ")
    # beri jeda setelah tanda baca supaya kalimat tidak menempel
    text = re.sub(r"([.!?,])(?=\S)", r"\1 ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


async def synth_edge(text, path):
    rate, pitch = prosody()
    await edge_tts.Communicate(
        text, VOICE, rate=rate, pitch=pitch, volume=TTS_VOLUME).save(path)


def _hidden_kwargs():
    """Argumen subprocess agar tidak muncul jendela console."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return dict(creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=si)


async def speaker(queue: "TTSQueue") -> None:
    tmp_file = os.path.join(tempfile.gettempdir(), "tts_comment.mp3")
    while True:
        text, tag = await queue.get()
        text = speakable(text) or "oke guys"
        try:
            # Coba beberapa kali dengan timeout; kalau tetap gagal, lewati item
            # supaya satu kalimat bermasalah tidak memacetkan antrean komentar.
            ok = False
            for attempt in range(1, 5):
                try:
                    await asyncio.wait_for(synth_edge(text, tmp_file), timeout=20)
                    ok = True
                    break
                except Exception as exc:
                    delay = min(2 * attempt, 8)
                    short = str(exc).split("(")[0].strip()[:120] or type(exc).__name__
                    print(f"[tts retry {attempt}] {short}; ulang dalam {delay} detik", flush=True)
                    await asyncio.sleep(delay)
            if not ok:
                print(f"[tts gagal] lewati: {text[:80]}", flush=True)
                continue
            print(f"  >> [{tag}] {text}", flush=True)
            play_args = [
                PLAY_CMD, "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-af", AUDIO_FILTER, tmp_file,
            ]
            kwargs = dict(
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            if os.name == "nt":
                # jendela cmd ikut muncul kalau tidak disembunyikan dua lapis
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = subprocess.SW_HIDE
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                kwargs["startupinfo"] = si
            proc = await asyncio.create_subprocess_exec(*play_args, **kwargs)
            await proc.wait()
        except Exception as exc:
            print(f"[tts error] {exc}", flush=True)
        finally:
            queue.task_done()


async def idle_talker(queue: "TTSQueue", persona: Persona) -> None:
    while IDLE_CHAT:
        await asyncio.sleep(random.randint(20, 45))
        line = persona.idle() if queue.empty() else None
        if line:
            await queue.put((line, "idle"))


async def main() -> None:
    if len(sys.argv) < 2:
        print('Pemakaian: python tiktok-comment-tts.py "@username"', flush=True)
        sys.exit(1)

    username = sys.argv[1]
    persona = Persona()

    # memori komentar antar-restart: jangan baca ulang riwayat yang diputar TikTok saat reconnect
    memory_file = os.path.join(tempfile.gettempdir(), "peyx_tts_seen.json")
    try:
        with open(memory_file, encoding="utf-8") as f:
            keep_for = max(1800, WELCOME_WINDOW)
            recent_comments = {tuple(k.split("\x1f", 1)): v for k, v in json.load(f).items()
                               if time.time() - v < keep_for}
    except Exception:
        recent_comments = {}

    def remember(key):
        recent_comments[key] = time.time()
        try:
            with open(memory_file, "w", encoding="utf-8") as f:
                json.dump({"\x1f".join(k): v for k, v in recent_comments.items()}, f)
        except Exception:
            pass
    queue = TTSQueue()
    tts_task = asyncio.create_task(speaker(queue))
    idle_task = asyncio.create_task(idle_talker(queue, persona))

    client = TikTokLiveClient(unique_id=username)

    @client.on(ConnectEvent)
    async def on_connect(_: ConnectEvent) -> None:
        print(f"[ok] {BOT_NAME} tersambung ke LIVE {username}", flush=True)

    @client.on(DisconnectEvent)
    async def on_disconnect(_: DisconnectEvent) -> None:
        print("[info] terputus dari LIVE", flush=True)

    @client.on(JoinEvent)
    async def on_join(event: JoinEvent) -> None:
        if not WELCOME:
            return
        n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
        uid = getattr(event.user, "unique_id", n)
        key = ("join", uid)
        if time.time() - recent_comments.get(key, 0) < WELCOME_WINDOW:
            print(f"[skip sapa ulang] {n}", flush=True)
            return
        remember(key)
        print(f"[join] {n}", flush=True)
        await queue.put((persona.welcome(n), "join"), high=True)

    @client.on(FollowEvent)
    async def on_follow(event: FollowEvent) -> None:
        if not FOLLOW:
            return
        n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
        print(f"[follow] {n}", flush=True)
        await queue.put((persona.follow(n), "follow"), high=True)

    @client.on(GiftEvent)
    async def on_gift(event: GiftEvent) -> None:
        if not GIFT:
            return
        n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
        g = getattr(getattr(event, "gift", None), "name", None)
        if g and not getattr(event, "streaking", False):
            print(f"[gift] {n} -> {g}", flush=True)
            await queue.put((persona.gift(n, g), "gift"), high=True)

    @client.on(ShareEvent)
    async def on_share(event: ShareEvent) -> None:
        n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
        print(f"[share] {n}", flush=True)
        await queue.put((persona.share(n), "share"), high=True)

    @client.on(LikeEvent)
    async def on_like(event: LikeEvent) -> None:
        line = persona.like(int(getattr(event, "count", 1) or 1))
        if line:
            await queue.put((line, "like"), high=True)

    @client.on(CommentEvent)
    async def on_comment(event: CommentEvent) -> None:
        n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
        t = clean_text(str(getattr(event, "comment", "")))
        if not t:
            return
        key = (getattr(event.user, "unique_id", n), t.lower())
        if time.time() - recent_comments.get(key, 0) < 1800:   # 30 menit: termasuk riwayat saat reconnect
            print(f"[skip duplikat] {n}: {t}", flush=True)
            return
        remember(key)
        print(f"{n}: {t}", flush=True)
        await queue.put((persona.comment(n, t), "comment"))

    delay = 20
    try:
        while True:   # tahan sementara saat TikTok membatasi (mis. DEVICE_BLOCKED)
            try:
                await client.connect()
                break
            except Exception as exc:
                print(f"[retry] gagal tersambung ({exc}); coba lagi {delay} detik", flush=True)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)   # maksimal 1 menit agar cepat tersambung saat mulai live
    finally:
        tts_task.cancel()
        idle_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

