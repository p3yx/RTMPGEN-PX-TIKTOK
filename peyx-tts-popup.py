"""RTMPGEN PX TIKTOK - popup pembaca komentar LIVE TikTok (Edge TTS), real time.

Versi jendela dari tiktok-comment-tts.py:
- Komentar penonton tampil real time di panel chat (berwarna per jenis event)
- Kalimat yang diucapkan tampil di panel log suara
- Suara dibacakan lewat Edge TTS + ffplay

Butuh: edge-tts, TikTokLive, ffplay di PATH.
Build EXE: lihat README-popup.md.
"""
import asyncio
import base64
import hashlib
import importlib.util
import json
import logging
import os
import queue
import glob
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import types
import urllib.parse
import urllib.request
import zipfile
from tkinter import messagebox, scrolledtext, ttk

from TikTokLive import TikTokLiveClient
from TikTokLive.events import (
    CommentEvent, ConnectEvent, DisconnectEvent,
    FollowEvent, GiftEvent, JoinEvent, LikeEvent, RoomUserSeqEvent, ShareEvent,
    WebsocketResponseEvent,
)

CORE_NAME = "tiktok-comment-tts.py"


def resource_path(name):
    """Cari file di folder script (dev) atau folder ekstraksi (EXE onefile)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


CORE_PATH = resource_path(CORE_NAME)
APP_TITLE = "RTMPGEN PX TIKTOK - TOOLS LIVE"
SPEAK_INBOX = r"D:\tools\tts\speak-inbox"
RTMP_GEN_NAME = "generate_rtmp.py"        # generator RTMP lokal di PC (bundled di EXE)
RTMP_PC_DIR_NAME = "rtmp-pc"              # folder config/cookies/output RTMP di PC

# Default & pilihan menu sama persis dengan menu.py (dulu di STB, kini di PC).
RTMP_DEFAULT_CFG = {
    "title": "Live dari PC",
    "region": "id",             # "" = Auto
    "replay": False,
    "close_room": True,
    "mature": False,
    "topic": "chat_interview",
    "game_tag": "0",
    "cookies": "cookies.txt",
    "output": "last_stream.json",
}
RTMP_REGIONS = ["", "id", "us", "sg", "tw", "th", "vn", "ph", "my", "jp", "kr"]
RTMP_TOPICS = ["chat_interview", "gaming", "music", "dance", "beauty",
               "fashion", "food", "sports", "travel", "education"]


def _rtmp_pc_candidates():
    """Kandidat folder rtmp-pc: env, di samping script/EXE, lalu D:\\tools\\tts."""
    cands = []
    env = os.environ.get("PEYX_RTMP_DIR")
    if env:
        cands.append(env)
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    cands.append(os.path.join(base, RTMP_PC_DIR_NAME))
    cands.append(os.path.join(r"D:\tools\tts", RTMP_PC_DIR_NAME))
    out = []
    for cand in cands:
        norm = os.path.normpath(cand)
        if norm not in out:
            out.append(norm)
    return out


_RTMP_PC_DIR = None


def rtmp_pc_dir():
    """Folder RTMP PC yang dipakai (yang pertama berisi cookies/config)."""
    global _RTMP_PC_DIR
    if _RTMP_PC_DIR:
        return _RTMP_PC_DIR
    cands = _rtmp_pc_candidates()
    for cand in cands:
        if (os.path.isfile(os.path.join(cand, "cookies.txt"))
                or os.path.isfile(os.path.join(cand, "config.json"))):
            _RTMP_PC_DIR = cand
            return cand
    _RTMP_PC_DIR = cands[0]
    return _RTMP_PC_DIR


def rtmp_cfg_path():
    return os.path.join(rtmp_pc_dir(), "config.json")


def rtmp_file(name):
    """Path aman satu file di folder rtmp-pc (nama saja, tanpa subfolder)."""
    return os.path.join(rtmp_pc_dir(), os.path.basename(str(name)))


PHONE_TOOLS_DIRNAME = "tools"  # subfolder rtmp-pc: instalasi ADB/scrcpy milik aplikasi sendiri

_KILL_JOB = None


def _ensure_kill_job():
    """Job object Windows 'kill on close' agar proses scrcpy ikut mati bila
    aplikasi ditutup (termasuk saat di-kill paksa). None di non-Windows."""
    global _KILL_JOB
    if os.name != "nt":
        return None
    if _KILL_JOB is not None:
        return _KILL_JOB
    try:
        import ctypes

        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [("ReadOperationCount", ctypes.c_uint64),
                        ("WriteOperationCount", ctypes.c_uint64),
                        ("OtherOperationCount", ctypes.c_uint64),
                        ("ReadTransferCount", ctypes.c_uint64),
                        ("WriteTransferCount", ctypes.c_uint64),
                        ("OtherTransferCount", ctypes.c_uint64)]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimit),
                        ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(ctypes.c_void_p(job), 9,
                                         ctypes.byref(info), ctypes.sizeof(info))
        _KILL_JOB = job
        return job
    except Exception:
        return None


def _assign_to_kill_job(proc):
    """Masukkan proses anak ke job kill-on-close (best-effort)."""
    if os.name != "nt" or proc is None:
        return False
    try:
        import ctypes
        job = _ensure_kill_job()
        if not job:
            return False
        handle = int(proc._handle)
        return bool(ctypes.windll.kernel32.AssignProcessToJobObject(
            ctypes.c_void_p(job), ctypes.c_void_p(handle)))
    except Exception:
        return False


def sweep_orphan_scrcpy():
    """Matikan scrcpy milik aplikasi yang induknya sudah mati (sisa instance lama).

    Hanya proses dengan judul jendela RTMPGEN dan induk yang sudah tidak ada;
    scrcpy manual atau milik aplikasi yang masih berjalan tidak disentuh.
    Mengembalikan daftar PID yang dimatikan.
    """
    killed = []
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='scrcpy.exe'\" | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.ParentProcessId)|$($_.CommandLine)\" }")
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                              capture_output=True, text=True, timeout=20,
                              **_hidden_kwargs())
        for line in (proc.stdout or "").splitlines():
            parts = line.split("|", 2)
            if len(parts) != 3 or not parts[0].strip().isdigit():
                continue
            scrcpy_pid, parent_pid, cmdline = (int(parts[0].strip()), parts[1].strip(),
                                              parts[2])
            if "--window-title=RTMPGEN Kamera HP" not in cmdline:
                continue
            if parent_pid.isdigit() and parent_pid != "0" and \
                    GetProcessAliveCheck(int(parent_pid)):
                continue
            subprocess.run(["taskkill", "/PID", str(scrcpy_pid), "/F"],
                           capture_output=True, timeout=15, **_hidden_kwargs())
            killed.append(scrcpy_pid)
    except Exception:
        pass
    return killed


def GetProcessAliveCheck(pid):
    """True bila proses dengan pid itu masih hidup (Windows)."""
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong(0)
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def phone_tools_dir():
    """Folder tools aplikasi sendiri (terpisah dari scrcpy manual pengguna)."""
    return os.path.join(rtmp_pc_dir(), PHONE_TOOLS_DIRNAME)


def _existing_file(candidates):
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def find_adb_exe():
    """Cari adb.exe: utamakan salinan aplikasi sendiri, lalu instalasi pengguna."""
    local = os.environ.get("LOCALAPPDATA", "")
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(phone_tools_dir(), "platform-tools", "adb.exe"),
        shutil.which("adb"),
        os.path.join(os.environ.get("ANDROID_HOME", ""), "platform-tools", "adb.exe")
        if os.environ.get("ANDROID_HOME") else "",
        os.path.join(local, r"Android\Sdk\platform-tools\adb.exe") if local else "",
        r"C:\platform-tools\adb.exe",
    ]
    found = _existing_file(candidates)
    if found:
        return found
    for hit in sorted(glob.glob(os.path.join(home, "Downloads", "scrcpy-win64-*", "adb.exe")),
                      reverse=True):
        return hit
    return None


def find_scrcpy_exe():
    """Cari scrcpy.exe: utamakan instalasi aplikasi sendiri, lalu milik pengguna."""
    home = os.path.expanduser("~")
    candidates = [os.path.join(phone_tools_dir(), "scrcpy.exe")]
    candidates += sorted(
        glob.glob(os.path.join(phone_tools_dir(), "scrcpy-win64-*", "scrcpy.exe")),
        reverse=True)
    found = _existing_file(candidates)
    if found:
        return found
    candidates = [shutil.which("scrcpy")]
    candidates += sorted(
        glob.glob(os.path.join(home, "Downloads", "scrcpy-win64-*", "scrcpy.exe")),
        reverse=True)
    candidates += [
        os.path.join(home, "scoop", "apps", "scrcpy", "current", "scrcpy.exe"),
        r"C:\Program Files\scrcpy\scrcpy.exe",
    ]
    return _existing_file(candidates)


def adb_devices(adb):
    """[(serial, state, model)] dari `adb devices -l`; [] bila tidak ada/gagal."""
    if not adb:
        return []
    try:
        proc = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True,
                              timeout=15, **_hidden_kwargs())
    except Exception:
        return []
    rows = []
    for line in (proc.stdout or "").splitlines()[1:]:
        match = re.match(r"(.+?)\s+(device|unauthorized|offline)\b", line.strip())
        if not match:
            continue
        serial, state = match.group(1).strip(), match.group(2)
        model_match = re.search(r"\bmodel:(\S+)", line)
        model = model_match.group(1).replace("_", " ") if model_match else "?"
        rows.append((serial, state, model))
    # Entri mDNS duplikat untuk HP yang sama: pertahankan yang pertama
    # (biasanya serial IP WiFi-ADB) supaya daftar tidak dobel.
    seen, out = set(), []
    for serial, state, model in rows:
        key = (state, model)
        if key in seen:
            continue
        seen.add(key)
        out.append((serial, state, model))
    return out


def _format_endpoint(host, port):
    """Format host:port untuk `adb connect` (IPv6 dibungkus siku)."""
    host = str(host or "").strip().strip("[]")
    port = str(port or "").strip()
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def adb_mdns_services(adb):
    """[(nama layanan, host, port)] WiFi-ADB dari `adb mdns services`.

    Port wireless debugging berubah tiap restart/HP dimatikan, tetapi nama
    layanannya tetap diumumkan via mDNS — dari sinilah endpoint terbaru
    ditemukan otomatis tanpa menghapal port.
    """
    if not adb:
        return []
    try:
        proc = subprocess.run([adb, "mdns", "services"], capture_output=True, text=True,
                              timeout=15, **_hidden_kwargs())
    except Exception:
        return []
    out, seen = [], set()
    for line in (proc.stdout or "").splitlines():
        if "_adb-tls-connect" not in line:
            continue
        parts = line.split()
        if not parts:
            continue
        name = parts[0]
        token = parts[-1]
        if token.startswith("[") and "]:" in token:
            host = token[1:token.rfind("]")]
            port = token[token.rfind("]") + 2:]
        elif ":" in token:
            host, port = token.rsplit(":", 1)
        else:
            continue
        if host and port.isdigit() and (host, port) not in seen:
            seen.add((host, port))
            out.append((name, host, port))
    return out


def adb_connect(adb, endpoint):
    """`adb connect <ip:port>`; True bila tersambung (termasuk sudah terhubung)."""
    if not adb or not endpoint:
        return False
    try:
        proc = subprocess.run([adb, "connect", endpoint], capture_output=True, text=True,
                              timeout=12, **_hidden_kwargs())
    except Exception:
        return False
    out = ((proc.stdout or "") + (proc.stderr or "")).lower()
    return "connected to" in out and "failed" not in out and "cannot" not in out


def running_scrcpy_serials():
    """{serial: pid} proses scrcpy yang SUDAH jalan (read-only via CIM).

    Hanya untuk peringatan di panel (HP sedang dipakai instance lain).
    Proses-proses itu tidak pernah dimatikan oleh aplikasi.
    """
    found = {}
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='scrcpy.exe'\" | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                              capture_output=True, text=True, timeout=20,
                              **_hidden_kwargs())
        for line in (proc.stdout or "").splitlines():
            if "|" not in line:
                continue
            pid_text, cmdline = line.split("|", 1)
            match = (re.search(r"--serial=([^\s\"]+)", cmdline)
                     or re.search(r"(?:^|\s)-s\s+([^\s\"]+)", cmdline))
            if match and pid_text.strip().isdigit():
                found[match.group(1)] = int(pid_text.strip())
    except Exception:
        pass
    return found


_SCRCPY_HELP_CACHE = {}


def scrcpy_help_text(scrcpy):
    """Teks `scrcpy --help` (di-cache) untuk mendeteksi dukungan flag."""
    if scrcpy in _SCRCPY_HELP_CACHE:
        return _SCRCPY_HELP_CACHE[scrcpy]
    text = ""
    try:
        proc = subprocess.run([scrcpy, "--help"], capture_output=True, text=True,
                              timeout=20, **_hidden_kwargs())
        text = (proc.stdout or "") + (proc.stderr or "")
    except Exception:
        text = ""
    _SCRCPY_HELP_CACHE[scrcpy] = text
    return text


PHONE_QUALITIES = {"Otomatis": None, "480p": "640x480", "720p": "1280x720", "1080p": "1920x1080"}
PHONE_SETTING_DEFAULTS = {"video": "Kamera", "facing": "Belakang", "camera_id": "Otomatis",
                          "quality": "720p", "fps": "30", "video_bitrate": "8M",
                          "camera_zoom": "1.0", "camera_torch": "Mati",
                          "camera_high_speed": "Mati", "camera_ar": "Otomatis",
                          "audio_source": "Mic HP", "audio_codec": "Otomatis",
                          "audio_bitrate": "128K", "audio_buffer": "Otomatis",
                          "audio_playback": "Ya", "split_av": "Tidak", "phone_preview": "Ya",
                          "preview_toolbar": "Ya", "mic_sensitivity": "Normal", "mic_gate": "Tidak",
                          "mic_gain": "+6 dB", "mic_eq": "Ya",
                          "camera_brightness": "Cerah",
                          "wireless_ip": "", "wireless_port": ""}


def build_scrcpy_args(scrcpy, serial, video, facing, quality="720p", fps="30",
                      video_bitrate="8M", audio_source="Mic HP", audio_bitrate="128K",
                      camera_id="Otomatis", camera_ar="Otomatis", camera_zoom="1.0",
                      camera_torch="Mati", camera_high_speed="Mati",
                      audio_codec="Otomatis", audio_buffer="Otomatis",
                      audio_playback="Ya", flip=False, title="RTMPGEN Kamera HP",
                      help_text=None):
    """Argumen instance scrcpy MILIK aplikasi (judul jendela khusus).

    Judul 'RTMPGEN Kamera HP' membuat instance aplikasi tampil sebagai sumber
    terpisah di OBS Window Capture dari scrcpy manual pengguna.
    video: 'Kamera' | 'Tanpa video'. Nilai mode lama ('Kamera + Mic',
    'Kamera saja', 'Mic saja') tetap diterima dan dipetakan.
    audio_source: 'Mic HP' | 'Mic + Kurangi Noise' (mic-voice-communication:
    memanfaatkan echo cancellation/AGC bawaan Android) | 'Mic Voice
    Recognition' | 'Mic Camcorder' | 'Suara HP' | 'Tanpa suara'.
    AWB/fokus/exposure tidak punya flag di scrcpy: tetap otomatis dari Android.
    Flag yang tidak didukung versi scrcpy dilewati diam-diam.
    """
    if video == "Kamera + Mic":
        video = "Kamera"
    elif video == "Kamera saja":
        video, audio_source = "Kamera", "Tanpa suara"
    elif video == "Mic saja":
        video = "Tanpa video"
    if help_text is None:
        help_text = scrcpy_help_text(scrcpy)
    args = [scrcpy]
    if serial:
        args.append(f"--serial={serial}")
    # HP tetap bangun selama scrcpy jalan: layar HP mati/sleep tidak menghentikan kamera.
    if "--stay-awake" in help_text:
        args.append("--stay-awake")
    if "--window-title" in help_text:
        args.append(f"--window-title={title}")
    if video == "Kamera":
        if "--video-source" in help_text:
            args += ["--video-source=camera"]
        elif "--camera" in help_text:
            args.append("--camera")
        if camera_id and camera_id != "Otomatis" and "--camera-id" in help_text:
            args.append(f"--camera-id={camera_id}")
        if "--camera-facing" in help_text:
            args.append(f"--camera-facing={'front' if facing == 'Depan' else 'back'}")
        size = PHONE_QUALITIES.get(quality)
        if size and "--camera-size" in help_text:
            args.append(f"--camera-size={size}")
        if camera_ar and camera_ar != "Otomatis" and "--camera-ar" in help_text:
            args.append(f"--camera-ar={str(camera_ar).lower()}")
        if fps and fps != "Otomatis" and "--camera-fps" in help_text:
            args.append(f"--camera-fps={fps}")
        if camera_zoom and str(camera_zoom) != "1.0" and "--camera-zoom" in help_text:
            args.append(f"--camera-zoom={camera_zoom}")
        if camera_torch == "Nyala" and "--camera-torch" in help_text:
            args.append("--camera-torch")
        if camera_high_speed == "Nyala" and "--camera-high-speed" in help_text:
            args.append("--camera-high-speed")
        if flip and "--capture-orientation" in help_text:
            args.append("--capture-orientation=flip0")
        if video_bitrate:
            if "--video-bit-rate" in help_text:
                args.append(f"--video-bit-rate={video_bitrate}")
            elif "-b" in help_text:
                args += ["-b", video_bitrate]

    elif "--no-video" in help_text:
        args.append("--no-video")
    if audio_source == "Tanpa suara":
        if "--no-audio" in help_text:
            args.append("--no-audio")
    elif audio_source:
        sources = {"Mic HP": "mic",
                   "Mic + Kurangi Noise": "mic-voice-communication",
                   "Mic Voice Recognition": "mic-voice-recognition",
                   "Mic Camcorder": "mic-camcorder",
                   "Suara HP": "playback"}
        source = sources.get(audio_source)
        if source and "--audio-source" in help_text:
            args.append(f"--audio-source={source}")
        if audio_codec and audio_codec != "Otomatis" and "--audio-codec" in help_text:
            args.append(f"--audio-codec={str(audio_codec).lower()}")
        if audio_bitrate:
            if "--audio-bit-rate" in help_text:
                args.append(f"--audio-bit-rate={audio_bitrate}")
            elif "--audio-bitrate" in help_text:
                args.append(f"--audio-bitrate={audio_bitrate}")
        # "Otomatis" = 100 ms: cukup aman terhadap underrun (suara pecah/statis
        # seperti radio tanpa sinyal) tanpa menambah delay berlebihan.
        buffer_ms = re.sub(r"[^\d]", "", str(audio_buffer or ""))
        if not buffer_ms and str(audio_buffer or "") in ("", "Otomatis"):
            buffer_ms = "100"
        if buffer_ms and buffer_ms != "0" and "--audio-buffer" in help_text:
            args.append(f"--audio-buffer={buffer_ms}")
        if audio_playback == "Tidak" and "--no-audio-playback" in help_text:
            args.append("--no-audio-playback")
    return args


def phone_settings_path():
    return rtmp_file("phone_adb.json")


def load_phone_settings():
    """Setting panel Kamera HP (tersimpan otomatis); gabung default."""
    cfg = dict(PHONE_SETTING_DEFAULTS)
    try:
        with open(phone_settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for key in cfg:
                if data.get(key) is not None:
                    cfg[key] = str(data[key])
    except Exception:
        pass
    return cfg


def save_phone_settings(settings):
    os.makedirs(rtmp_pc_dir(), exist_ok=True)
    data = {key: str(settings.get(key, default))
            for key, default in PHONE_SETTING_DEFAULTS.items()}
    with open(phone_settings_path(), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    return data


def app_icon_path():
    """File .ico aplikasi: bundel EXE saat frozen, folder script saat dev."""
    return _existing_file([
        resource_path("rtmpgen.ico"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "rtmpgen.ico"),
        r"D:\tools\tts\rtmpgen.ico",
    ])


def apply_app_icon(window):
    """Pasang ikon aplikasi sendiri pada jendela Tk. Best-effort.

    `iconbitmap` Tk tidak selalu memasang ikon kelas jendela di Windows,
    jadi ditambah jalur Win32 (WM_SETICON + class icon) yang sama dengan
    yang dipakai untuk jendela scrcpy instance aplikasi.
    """
    path = app_icon_path()
    if not path:
        return
    try:
        window.iconbitmap(path)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            hwnd = int(window.wm_frame(), 16)
            _set_window_title_icon(hwnd, path)
        except Exception:
            pass


def _set_window_title_icon(hwnd, icon_path):
    """Ganti ikon jendela proses lain (instance scrcpy aplikasi) via WM_SETICON.

    Best-effort khusus Windows; kegagalan apa pun hanya mengembalikan False.
    """
    if not hwnd or sys.platform != "win32" or not icon_path:
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_uint]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
        user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                            ctypes.c_void_p]
        ok = False
        for size, msg_const, gclp in [(32, 0, -34), (48, 1, -14)]:
            hicon = user32.LoadImageW(None, icon_path, 14, size, size, 0x10)
            if not hicon:
                continue
            user32.SendMessageTimeoutW(hwnd, 0x80, msg_const, hicon, 0, 1000, None)
            user32.SetClassLongPtrW(hwnd, gclp, ctypes.c_void_p(hicon))
            ok = True
        return ok
    except Exception:
        return False


def _embed_child_window(hwnd, parent_hwnd, width, height):
    """Benamkan jendela scrcpy sebagai child window di frame preview aplikasi (Windows).

    Mengubah gaya jendela popup scrcpy menjadi WS_CHILD lalu memasangnya ke
    HWND frame preview, supaya yang terlihat pengguna adalah jendela aplikasi
    sendiri (dengan toolbar) — bukan jendela scrcpy lepas. Best-effort.
    """
    if not hwnd or not parent_hwnd or sys.platform != "win32":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.restype = ctypes.c_void_p
        user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                             ctypes.c_void_p]
        style = int(user32.GetWindowLongPtrW(hwnd, -16) or 0)  # GWL_STYLE
        # Lepas WS_POPUP|WS_CAPTION|WS_BORDER|WS_THICKFRAME, pasang WS_CHILD|WS_VISIBLE.
        new_style = (style & ~(0x80000000 | 0x00C00000 | 0x00080000 | 0x00040000)) \
            | 0x40000000 | 0x10000000
        user32.SetWindowLongPtrW(hwnd, -16, ctypes.c_void_p(new_style))
        user32.SetParent(hwnd, parent_hwnd)
        user32.SetWindowPos(hwnd, None, 0, 0, int(width), int(height), 0x20)
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        return user32.GetParent(hwnd) == parent_hwnd
    except Exception:
        return False


def find_window_for_pid(pid, title=None):
    """HWND milik proses pid dengan judul persis (atau judul pertama bila titleNone).

    Mencari berdasarkan PID, bukan judul saja: judul jendela preview aplikasi
    dan jendela scrcpy bisa sama, sehingga FindWindow-by-title sering
    mengembalikan jendela aplikasi sendiri.
    """
    if not pid or sys.platform != "win32":
        return 0
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                    ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        found = []

        def _cb(hwnd, _lp):
            wpid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value != pid:
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if title is None or buf.value == title:
                if buf.value:
                    found.append(hwnd)
                    return False  # berhenti di kecocokan pertama
            return True

        user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p,
                                              ctypes.c_void_p)(_cb), 0)
        return found[0] if found else 0
    except Exception:
        return 0


OBS_WS_PORT = 4455
# Rantai filter mic OBS untuk suara jernih tanpa suara luar:
# buang noise -> tutup saat diam (gate) -> ratakan level (compressor) -> pengaman (limiter).
MIC_FILTER_CHAIN = [
    ("RTMPGEN Noise Suppress", "noise_suppress_filter_v2", {"method": "rnnoise"}),
    ("RTMPGEN Noise Gate", "noise_gate_filter",
     {"close_threshold": -45.0, "open_threshold": -35.0, "attack_time": 10,
      "hold_time": 200, "release_time": 150}),
    ("RTMPGEN Compressor", "compressor_filter",
     {"ratio": 4.0, "threshold": -20.0, "attack_time": 6, "release_time": 60,
      "output_gain": 5.0, "sidechain_source": "none"}),
    ("RTMPGEN Limiter", "limiter_filter", {"threshold": -3.0, "release_time": 60}),
]
# Sensitivitas mic: dari jauh level suara kecil sehingga Noise Gate menutup
# (terasa "harus dekat"). Preset "Sensitif (jauh)" menurunkan ambang gate dan
# menambah gain, "Bersih maksimal" untuk bicara dekat.
MIC_SENSITIVITY = {
    "Normal": {"gate": {"close_threshold": -45.0, "open_threshold": -35.0,
                        "attack_time": 10, "hold_time": 200, "release_time": 150},
               "gain": 5.0},
    "Sensitif (jauh)": {"gate": {"close_threshold": -60.0, "open_threshold": -50.0,
                                 "attack_time": 5, "hold_time": 350, "release_time": 250},
                        "gain": 14.0},
    "Bersih maksimal (dekat)": {"gate": {"close_threshold": -38.0, "open_threshold": -28.0,
                                        "attack_time": 10, "hold_time": 150,
                                        "release_time": 120},
                               "gain": 3.0},
}


MIC_GAIN_CHOICES = ["0 dB", "+6 dB", "+12 dB", "+18 dB"]
# EQ anti-rumble: potong bass (gemuruh angin/handling) dan sedikit treble (hiss).
MIC_EQ_SETTINGS = {"low_freq": 120.0, "low_gain": -25.0,
                   "mid_freq": 1000.0, "mid_gain": 0.0, "mid_width": 1.0,
                   "high_freq": 8000.0, "high_gain": -6.0}


def mic_filter_chain(sensitivity="Normal", use_gate=True, gain_db=0.0, use_eq=True):
    """Rantai filter mic sesuai sensitivitas (lihat MIC_SENSITIVITY).

    use_gate=False: Noise Gate dilewati supaya suara dari jauh (level kecil)
    tidak terpotong; Noise Suppress + Compressor + Limiter tetap jalan.
    gain_db: penguatan awal untuk suara bicara yang terlalu pelan.
    use_eq=True: potong gemuruh angin (bass) dan hiss (treble).
    """
    preset = MIC_SENSITIVITY.get(sensitivity, MIC_SENSITIVITY["Normal"])
    chain = []
    if gain_db:
        chain.append(("RTMPGEN Gain", "gain_filter", {"gain": float(gain_db)}))
    if use_eq:
        chain.append(("RTMPGEN EQ Anti-Rumble", "basic_eq_filter",
                      dict(MIC_EQ_SETTINGS)))
    for name, kind, settings in MIC_FILTER_CHAIN:
        if name == "RTMPGEN Noise Gate" and not use_gate:
            continue
        settings = dict(settings)
        if name == "RTMPGEN Noise Gate":
            settings.update(preset["gate"])
        elif name == "RTMPGEN Compressor":
            settings["output_gain"] = preset["gain"]
        chain.append((name, kind, settings))
    return chain


def obs_ws_password():
    """Kata sandi obs-websocket dari konfigurasi OBS (kosong bila tidak diset)."""
    try:
        path = os.path.join(os.environ.get("APPDATA", ""), "obs-studio",
                            "plugin_config", "obs-websocket", "config.json")
        with open(path, encoding="utf-8") as fh:
            return str(json.load(fh).get("server_password") or "")
    except Exception:
        return ""


def obs_ws_call(requests, timeout=20):
    """Kirim request obs-websocket v5 dari PC: [(tipe, data|None), ...].

    Mengembalikan list respons (`d` dari pesan op 7) berurutan.
    """
    from websockets.sync.client import connect
    password = obs_ws_password()
    results = []
    with connect(f"ws://127.0.0.1:{OBS_WS_PORT}", open_timeout=timeout,
                 max_size=None) as ws:
        hello = json.loads(ws.recv())
        data = hello.get("d") or {}
        ident = {"op": 1, "d": {"rpcVersion": 1, "eventSubscriptions": 0}}
        auth = data.get("authentication")
        if auth:
            secret = base64.b64encode(
                hashlib.sha256((password + auth["salt"]).encode()).digest()).decode()
            ident["d"]["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        ws.send(json.dumps(ident))
        json.loads(ws.recv())  # Identified (op 2)
        for index, req in enumerate(requests):
            req_type, req_data = req[0], (req[1] if len(req) > 1 else None)
            request_id = str(index + 1)
            msg = {"op": 6, "d": {"requestType": req_type, "requestId": request_id}}
            if req_data is not None:
                msg["d"]["requestData"] = req_data
            ws.send(json.dumps(msg))
            while True:
                answer = json.loads(ws.recv())
                if (answer.get("op") == 7
                        and (answer.get("d") or {}).get("requestId") == request_id):
                    results.append(answer["d"])
                    break
    return results


def _obs_pick_audio_source(inputs):
    """Pilih source audio mic HP: utamakan nama 'Mic HP', lalu RTMPGEN/scrcpy.

    game/window/browser capture juga punya bit audio, jadi tidak dipilih
    sebagai mic kecuali sudah bernama jelas.
    """
    audio = [i for i in inputs or [] if int(i.get("inputKindCaps") or 0) & 2]
    for needle in ("mic hp", "rtmpgen", "scrcpy"):
        for item in audio:
            if needle in str(item.get("inputName", "")).lower():
                return item["inputName"]
    capture = [i for i in audio
               if not any(word in str(i.get("inputKind", "")).lower()
                          for word in ("game", "window", "browser", "monitor"))]
    for item in capture:
        if item.get("inputKind") == "wasapi_process_output_capture":
            return item["inputName"]
    return capture[0]["inputName"] if capture else None


def setup_obs_mic_filters(source_name=None, sensitivity="Normal", use_gate=True,
                          gain_db=0.0, use_eq=True):
    """Pasang/perbarui rantai filter mic di OBS lewat obs-websocket.

    sensitivity: kunci MIC_SENSITIVITY (Normal / Sensitif (jauh) / Bersih maksimal).
    use_gate=False juga MENGHAPUS Noise Gate yang pernah dipasang, supaya suara
    dari jauh tidak terpotong.
    gain_db: penguatan suara bicara; use_eq: potong gemuruh angin + hiss.
    Mengembalikan daftar baris log untuk panel LOG aplikasi.
    """
    answer = obs_ws_call([("GetInputList", None)])[0]
    if not (answer.get("requestStatus") or {}).get("result"):
        raise RuntimeError("OBS menolak GetInputList")
    inputs = (answer.get("responseData") or {}).get("inputs") or []
    source = source_name or _obs_pick_audio_source(inputs)
    if not source:
        raise RuntimeError("tidak ada sumber audio di OBS - tambahkan Application "
                           "Audio Capture 'Mic HP' dulu")
    existing = obs_ws_call([("GetSourceFilterList", {"sourceName": source})])[0]
    names = {f.get("filterName") for f in
             ((existing.get("responseData") or {}).get("filters") or [])}
    requests, planned = [], []
    for filter_name, reason, should_remove in (
        ("RTMPGEN Noise Gate", "gate nonaktif", not use_gate),
        ("RTMPGEN Gain", "gain 0 dB", not gain_db),
        ("RTMPGEN EQ Anti-Rumble", "EQ nonaktif", not use_eq),
    ):
        if should_remove and filter_name in names:
            requests.append(("RemoveSourceFilter",
                             {"sourceName": source, "filterName": filter_name}))
            planned.append((filter_name, f"dihapus ({reason})"))
            names.discard(filter_name)
    chain = mic_filter_chain(sensitivity, use_gate, gain_db, use_eq)
    for name, kind, settings in chain:
        if name in names:
            requests.append(("SetSourceFilterSettings",
                             {"sourceName": source, "filterName": name,
                              "filterSettings": settings}))
            planned.append((name, "diperbarui"))
        else:
            requests.append(("CreateSourceFilter",
                             {"sourceName": source, "filterName": name,
                              "filterKind": kind, "filterSettings": settings}))
            planned.append((name, "ditambahkan"))
            names.add(name)
    # Pastikan urutan filter benar (gate yang ditambahkan ulang tidak jatuh di akhir).
    for index, (name, _kind, _settings) in enumerate(chain):
        if name in names:
            requests.append(("SetSourceFilterIndex",
                             {"sourceName": source, "filterName": name,
                              "filterIndex": index}))
    results = obs_ws_call(requests)
    lines = [f"[obs] filter mic pada source '{source}':"]
    for (name, action), res in zip(planned, results):
        ok = (res.get("requestStatus") or {}).get("result")
        lines.append(f"[obs]   {name}: {action} {'OK' if ok else 'GAGAL'}")
    gate_note = "Noise Gate aktif" if use_gate else "Noise Gate NONAKTIF (suara jauh tidak terpotong)"
    lines.append(f"[obs] Sensitivitas mic: {sensitivity} ({gate_note}), gain {gain_db:+.0f} dB, "
                 f"EQ anti-rumble {'aktif' if use_eq else 'nonaktif'}. "
                 "Atur volume di mixer OBS, dan pakai headset agar tidak feedback.")
    return lines


CAMERA_COLOR_FILTER = "RTMPGEN Kamera Cerah"
# Koreksi warna di OBS untuk menaikkan kecerahan seperti tampilan browser/Ninja.
# VDO.Ninja sendiri mengatur kecerahan lewat track.applyConstraints({brightness...})
# pada kamera browser; scrcpy tidak membuka constraint itu, jadi padanannya
# diterapkan di OBS dengan beberapa tingkat.
CAMERA_BRIGHTNESS_LEVELS = {
    "Normal": {"brightness": 0.0, "contrast": 1.0, "gamma": 0.0,
               "saturation": 1.0, "hue_shift": 0.0, "opacity": 1.0,
               "color_multiply": 0xFFFFFFFF, "color_add": 0},
    "Cerah": {"brightness": 0.06, "contrast": 1.05, "gamma": 0.20,
              "saturation": 1.08, "hue_shift": 0.0, "opacity": 1.0,
              "color_multiply": 0xFFFFFFFF, "color_add": 0},
    "Sangat cerah": {"brightness": 0.12, "contrast": 1.08, "gamma": 0.35,
                     "saturation": 1.12, "hue_shift": 0.0, "opacity": 1.0,
                     "color_multiply": 0xFFFFFFFF, "color_add": 30},
}
CAMERA_COLOR_SETTINGS = CAMERA_BRIGHTNESS_LEVELS["Cerah"]
CAMERA_BRIGHTNESS_CHOICES = list(CAMERA_BRIGHTNESS_LEVELS.keys())


def _obs_pick_camera_source(inputs, settings_map):
    """Pilih Window Capture yang menangkap jendela RTMPGEN Kamera HP."""
    for item in inputs or []:
        if item.get("inputKind") != "window_capture":
            continue
        raw = json.dumps(settings_map.get(item.get("inputName"), {})).lower()
        if "rtmpgen" in raw:
            return item["inputName"]
    return None


def setup_obs_camera_filter(source_name=None, level="Cerah"):
    """Pasang/perbarui filter koreksi warna (lebih cerah) pada Window Capture kamera.

    level: kunci CAMERA_BRIGHTNESS_LEVELS (Normal / Cerah / Sangat cerah).
    Mengembalikan daftar baris log untuk panel LOG aplikasi.
    """
    color_settings = dict(CAMERA_BRIGHTNESS_LEVELS.get(
        level, CAMERA_BRIGHTNESS_LEVELS["Cerah"]))
    inputs = (obs_ws_call([("GetInputList", None)])[0].get("responseData") or {}).get("inputs") or []
    source = source_name
    if not source:
        windows = [i for i in inputs if i.get("inputKind") == "window_capture"]
        settings_map = {}
        if windows:
            results = obs_ws_call([("GetInputSettings", {"inputName": i["inputName"]})
                                   for i in windows])
            for item, res in zip(windows, results):
                settings_map[item["inputName"]] = (
                    (res.get("responseData") or {}).get("inputSettings") or {})
        source = _obs_pick_camera_source(inputs, settings_map)
    if not source:
        raise RuntimeError("Window Capture 'RTMPGEN Kamera HP' belum ada di OBS - "
                           "tambahkan source itu dulu")
    existing = obs_ws_call([("GetSourceFilterList", {"sourceName": source})])[0]
    names = {f.get("filterName") for f in
             ((existing.get("responseData") or {}).get("filters") or [])}
    if CAMERA_COLOR_FILTER in names:
        request = ("SetSourceFilterSettings",
                   {"sourceName": source, "filterName": CAMERA_COLOR_FILTER,
                    "filterSettings": color_settings})
        action = "diperbarui"
    else:
        request = ("CreateSourceFilter",
                   {"sourceName": source, "filterName": CAMERA_COLOR_FILTER,
                    "filterKind": "color_filter_v2",
                    "filterSettings": color_settings})
        action = "ditambahkan"
    result = obs_ws_call([request])[0]
    ok = (result.get("requestStatus") or {}).get("result")
    return [f"[obs] filter kamera '{CAMERA_COLOR_FILTER}' ({level}) pada '{source}': "
            f"{action} {'OK' if ok else 'GAGAL'}",
            "[obs] Koreksi warna ini padanan &brightness/&contrast VDO.Ninja "
            "(scrcpy tidak membuka constraint kamera). "
            "Atur lebih jauh di OBS: klik kanan source -> Filters."]


def _download_file(url, dest, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": "RTMPGEN-PX-TIKTOK"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh, length=1024 * 256)


def _extract_zip(zip_path, dest):
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)


def download_phone_tools():
    """Unduh ADB (platform-tools resmi) + scrcpy resmi ke folder tools aplikasi.

    Instalasi aplikasi sendiri di rtmp-pc/tools, terpisah dari scrcpy manual
    pengguna di Downloads/PATH. Mengembalikan (adb, scrcpy).
    """
    dest = phone_tools_dir()
    os.makedirs(dest, exist_ok=True)
    adb = find_adb_exe()
    if not adb:
        zip_path = os.path.join(dest, "platform-tools-latest-windows.zip")
        _download_file("https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
                       zip_path)
        _extract_zip(zip_path, dest)
        adb = find_adb_exe()
    scr = find_scrcpy_exe()
    # Pakai salinan aplikasi sendiri bila sudah ada di tools; unduh scrcpy resmi
    # hanya bila belum ada salinan aplikasi (exe milik pengguna di Downloads
    # tetap bisa dipakai sebagai fallback oleh find_scrcpy_exe).
    own = _existing_file([os.path.join(dest, "scrcpy.exe")] + sorted(
        glob.glob(os.path.join(dest, "scrcpy-win64-*", "scrcpy.exe")), reverse=True))
    if not own:
        req = urllib.request.Request(
            "https://api.github.com/repos/Genymobile/scrcpy/releases/latest",
            headers={"User-Agent": "RTMPGEN-PX-TIKTOK",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            release = json.loads(resp.read().decode("utf-8", "replace"))
        asset = next((a for a in release.get("assets", [])
                      if str(a.get("name", "")).startswith("scrcpy-win64-")
                      and str(a.get("name", "")).endswith(".zip")), None)
        if not asset:
            if not scr:
                raise RuntimeError("aset scrcpy win64 tidak ditemukan di rilis terbaru")
        else:
            try:
                zip_path = os.path.join(dest, asset["name"])
                _download_file(asset["browser_download_url"], zip_path)
                _extract_zip(zip_path, dest)
                scr = find_scrcpy_exe()
            except Exception:
                if not scr:
                    raise
    if not adb:
        raise RuntimeError("unduhan selesai tetapi adb.exe belum ditemukan")
    if not scr:
        raise RuntimeError("unduhan selesai tetapi scrcpy.exe belum ditemukan")
    return adb, scr

BG = "#0e1116"
FG = "#e8e8ee"
MUTED = "#8a90a0"
ACCENT = "#fe2c55"
CYAN = "#25f4ee"
CARD = "#161a22"
PANEL = "#0b0e14"
BORDER = "#262c3a"
FIELD = "#1b2029"
TEXT_FONT = ("Segoe UI", 9)
MONO_FONT = ("Consolas", 9)

CHAT_TAGS = {
    "comment": FG,
    "question": "#ffd166",
    "host": "#ffb347",
    "gift": "#ffd166",
    "follow": CYAN,
    "join": MUTED,
    "share": "#b48cff",
    "like": "#ff7aa8",
    "system": MUTED,
    "error": "#ff6b6b",
}
LOG_TAGS = {"say": "#7ee787", "info": MUTED, "error": "#ff6b6b"}


def load_core():
    spec = importlib.util.spec_from_file_location("tts_core", CORE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


core = load_core()


def load_rtmpgen():
    """Muat generate_rtmp.py lokal (stdlib murni) sebagai modul `rtmpgen`."""
    try:
        spec = importlib.util.spec_from_file_location(
            "peyx_rtmpgen", resource_path(RTMP_GEN_NAME))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


rtmpgen = load_rtmpgen()

TIKTOK_LOGIN_URL = "https://www.tiktok.com/login"
LOGIN_TIMEOUT_SEC = 600          # batas tunggu login di browser (dapat dipersingkat saat tes)


def _find_chromium_browser():
    """Cari Edge/Chrome untuk jendela login TikTok (CDP). None kalau tidak ada."""
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [shutil.which("msedge"), shutil.which("chrome"),
                  shutil.which("chromium")]
    candidates += [
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(local, r"Google\Chrome\Application\chrome.exe") if local else "",
        os.path.join(local, r"Microsoft\Edge\Application\msedge.exe") if local else "",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _free_local_port():
    import socket
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _kill_login_browser(port):
    """Matikan browser login berdasarkan port debuggingnya.

    Proses launcher Chrome sering keluar lebih dulu (browser aslinya proses
    anak), jadi Popen.poll()/terminate() saja tidak cukup.
    """
    if not port:
        return
    try:
        ps = ("Get-CimInstance Win32_Process | "
              f"Where-Object {{ $_.CommandLine -like '*--remote-debugging-port={int(port)}*' }} | "
              "ForEach-Object { $_.ProcessId }")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=20,
                             **_hidden_kwargs())
        for token in (out.stdout or "").split():
            if token.strip().isdigit():
                subprocess.run(["taskkill", "/PID", token.strip(), "/F"],
                               capture_output=True, timeout=15, **_hidden_kwargs())
    except Exception:
        pass


def ai_config_path():
    """File konfigurasi Server AI lokal (folder rtmp-pc di PC)."""
    return os.path.join(rtmp_pc_dir(), "ai_server.json")


def load_ai_file():
    """Baca ai_server.json; {} kalau belum ada/rusak."""
    try:
        with open(ai_config_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_ai_file(base, key, model):
    """Simpan Server AI ke ai_server.json di folder rtmp-pc."""
    os.makedirs(rtmp_pc_dir(), exist_ok=True)
    data = {"baseURL": (base or "").strip(), "apiKey": (key or "").strip(),
            "model": (model or "").strip() or "combo"}
    with open(ai_config_path(), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    return data


def load_ai_settings():
    """Endpoint AI dari env, ai_server.json lokal, atau config OpenCode (stb9r).

    Urutan: ai_server.json (diisi dari aplikasi) > env PEYX_AI_* / STB_API_KEY
    > opencode.jsonc. Mengembalikan (base, key, model_default, daftar dropdown).
    """
    file_cfg = load_ai_file()
    base = file_cfg.get("baseURL") or os.environ.get("PEYX_AI_BASE")
    key = file_cfg.get("apiKey") or os.environ.get("STB_API_KEY")
    if key and isinstance(key, str) and key.startswith("{env:") and key.endswith("}"):
        key = os.environ.get(key[5:-1])
    model = (file_cfg.get("model")
             or os.environ.get("PEYX_AI_MODEL") or "combo")
    available = []
    try:
        cfg_path = os.path.join(os.path.expanduser("~"), ".config", "opencode", "opencode.jsonc")
        raw = open(cfg_path, encoding="utf-8").read()
        raw = re.sub(r"(?s)/\*.*?\*/", "", raw)
        raw = re.sub(r"(?m)^\s*//.*$", "", raw)
        cfg = json.loads(raw)
        provider = (cfg.get("providers") or {}).get("stb9r") or {}
        settings = provider.get("settings") or {}
        base = base or settings.get("baseURL")
        key = key or settings.get("apiKey")
        if key and key.startswith("{env:") and key.endswith("}"):
            key = os.environ.get(key[5:-1])
        available = list((provider.get("models") or {}).keys())
    except Exception:
        pass
    if not key:
        # cadangan: baca langsung dari environment User di registry
        # (proses lama tidak selalu mewarisi variabel yang baru diset)
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                key = winreg.QueryValueEx(reg, "STB_API_KEY")[0]
        except Exception:
            pass
    # Kurasi dropdown: 622 model terlalu banyak, dan sebagian tidak menjawab
    # (dites 2026-12-17: hanya combo/combo2/combo3 yang berfungsi).
    curated = ["combo", "combo2", "combo3"]
    models = [m for m in curated if not available or m in available]
    if model not in models:
        models.insert(0, model)
    return base, key, model, models


AI_BASE, AI_KEY, AI_MODEL, AI_MODELS = load_ai_settings()


def apply_ai_settings(base, key, model):
    """Terapkan Server AI baru ke global yang dipakai ai_answer/translate_to_id."""
    global AI_BASE, AI_KEY, AI_MODEL, AI_MODELS
    AI_BASE = (base or "").strip()
    AI_KEY = (key or "").strip()
    AI_MODEL = (model or "").strip() or "combo"
    if AI_MODEL not in AI_MODELS:
        AI_MODELS = [AI_MODEL] + list(AI_MODELS)
    return AI_BASE, AI_KEY, AI_MODEL
GAME_OVERRIDE = ""  # diisi dari dropdown Game; kosong = deteksi otomatis


def detect_game():
    """Game yang sedang berjalan di PC ini (untuk konteks jawaban AI)."""
    try:
        out = subprocess.check_output(
            ["tasklist"], creationflags=subprocess.CREATE_NO_WINDOW
        ).decode("utf-8", "replace").lower()
    except Exception:
        return ""
    if "pointblank" in out:
        return "Point Blank"
    if "speed.exe" in out or "nfs" in out:
        return "Need for Speed: Most Wanted"
    return ""


def build_system_prompt(game):
    now_playing = f" Sedang memainkan: {game}." if game else ""
    return (
        "Kamu RTMPGEN PX TIKTOK, host live streaming TikTok (@pxaff) yang sedang main game "
        "dan ngobrol dengan penonton di chat." + now_playing + " "
        "Aturan: "
        "1) Selalu jawab sebagai host live: ramah, santai, fokus ke live dan penonton. "
        "2) Kalau disapa (hai, halo, bang), sapa balik singkat saja. "
        "3) Hanya bahas game yang sedang dimainkan. Jangan menyebut game lain. "
        "4) Jangan membahas topik di luar live/game/penonton (misalnya affiliate, bisnis, "
        "program TikTok, politik) kecuali penonton bertanya langsung soal itu. "
        "5) Jangan mengarang fakta atau angka (pangkat, harga, statistik); kalau tidak tahu, "
        "bilang tidak tahu secara santai. "
        "6) Jawab 1-2 kalimat pendek, bahasa Indonesia santai, maksimal 200 karakter, tanpa emoji. "
        "7) Langsung tulis jawaban yang akan diucapkan. Jangan pernah menulis proses berpikir, "
        "analisis, atau catatan dalam bahasa Inggris. "
        "8) Jangan bertanya balik dan jangan menambah basa-basi yang tidak diminta - jawab hanya "
        "sesuai pertanyaan/komentar penonton. Kalau butuh konteks, sebut asumsimu saja tanpa bertanya. "
        "9) Gaya bicara: seperti streamer manusia biasa - santai, humoris, boleh bercanda ringan "
        "atau nyeletuk lucu, pakai bahasa gaul Indonesia (nggak, banget, gas, wkwk, anjay). "
        "Jangan kaku atau formal seperti robot/berita. Jangan pernah mengucapkan kata 'kangen', "
        "walau penonton memakainya - ganti dengan 'rindu' atau candaan lain."
    )


def clean_ai_text(text):
    """Buang sisa teks berpikir model kalau ada."""
    text = (text or "").split("||||")[0].strip()
    for marker in ("We need", "Need as host", "The user says", "User says"):
        idx = text.find(marker)
        if idx > 0:
            text = text[:idx].strip()
    return text[:200].strip()


def ai_answer(question, user, model=None):
    """Jawab pertanyaan penonton dengan model AI. None kalau gagal semua."""
    model = model or AI_MODEL
    text = _ai_try(question, user, model)
    if text is None and model != "combo":
        text = _ai_try(question, user, "combo")  # fallback ke model default
    return text


def _ai_try(question, user, model):
    base, key = AI_BASE, AI_KEY
    if not base or not key:
        return None
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": build_system_prompt(GAME_OVERRIDE or detect_game())},
            {"role": "user", "content": f"{user} bertanya: {question}"},
        ],
        "max_tokens": 120,
        "temperature": 0.7,
    }
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        text = (data["choices"][0]["message"]["content"] or "").strip()
        return clean_ai_text(text) or None
    except Exception:
        return None


_NON_LATIN = re.compile(
    r"[\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
)
_EN_COMMON = {
    "the", "what", "how", "why", "who", "where", "when", "this", "that", "with",
    "from", "have", "your", "you", "are", "is", "my", "me", "hi", "hello",
    "thanks", "thank", "bro", "nice", "good", "cool", "please", "can", "do",
    "does", "not", "yes", "no", "whats", "im", "its", "dont",
}


def needs_translation(text):
    """Kira-kira perlu diterjemahkan ke Indonesia? (aksara asing / banyak kata Inggris)."""
    if not text:
        return False
    if _NON_LATIN.search(text):
        return True
    words = re.findall(r"[a-zA-Z']+", text.lower())
    if not words:
        return False
    hits = sum(1 for w in words if w in _EN_COMMON)
    return hits >= 2 and hits / len(words) >= 0.5


def translate_to_id(text, model=None):
    """Terjemahkan teks ke Indonesia lewat endpoint AI; None kalau gagal."""
    base, key = AI_BASE, AI_KEY
    if not base or not key:
        return None
    body = {
        "model": model or AI_MODEL,
        "messages": [
            {"role": "system", "content": "Terjemahkan teks pengguna ke bahasa Indonesia yang "
             "natural dan santai. Balas HANYA hasil terjemahannya, maksimal 200 karakter, "
             "tanpa penjelasan."},
            {"role": "user", "content": text},
        ],
        "max_tokens": 120,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        out = clean_ai_text((data["choices"][0]["message"]["content"] or "").strip())
        return out or None
    except Exception:
        return None


def fetch_live_stats(username, timeout=10):
    """Ambil jumlah penonton live dari API web TikTok (tanpa cookie).

    Dipakai untuk polling karena RoomUserSeqEvent (WebcastRoomUserSeqMessage)
    jarang/tidak dikirim TikTok di websocket. Hasil: dict current/total atau None.
    """
    user = str(username or "").strip().lstrip("@")
    if not user:
        return None
    url = ("https://www.tiktok.com/api-live/user/room/?aid=1988&sourceType=54"
           "&uniqueId=" + urllib.parse.quote(user))
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://www.tiktok.com/@{user}/live",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if data.get("statusCode") != 0:
        return None
    payload = data.get("data") or {}
    user_info = payload.get("user") or {}
    room = payload.get("liveRoom") or {}
    # status 2 = sedang live; 4 = sudah selesai (liveRoom masih berisi data basi)
    if not (user_info.get("status") == 2 or room.get("status") == 2):
        return None
    stats = room.get("liveRoomStats") or {}
    if not stats or ("userCount" not in stats and "enterCount" not in stats):
        return None
    return {
        "current": int(stats.get("userCount") or 0),
        "total": int(stats.get("enterCount") or 0),
    }


def get_live_start_epoch(username):
    """Waktu mulai live (epoch detik) dari API room TikTok, None kalau gagal."""
    try:
        hdr = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        api = ("https://www.tiktok.com/api-live/user/room/?aid=1988&sourceType=54"
               f"&uniqueId={username}&appType=tiktok_web&region=ID")
        info = json.loads(urllib.request.urlopen(
            urllib.request.Request(api, headers=hdr), timeout=15).read().decode("utf-8", "replace"))
        room_id = ((info.get("data") or {}).get("user") or {}).get("roomId")
        if not room_id:
            return None
        room = json.loads(urllib.request.urlopen(
            urllib.request.Request(
                f"https://webcast16-normal-c-useast2a.tiktokv.com/webcast/room/info/?aid=1988&room_id={room_id}",
                headers=hdr), timeout=15).read().decode("utf-8", "replace"))
        start = int((room.get("data") or {}).get("create_time") or 0)
        return start or None
    except Exception:
        return None


def _hidden_kwargs():
    """Subprocess tanpa jendela console (mode --noconsole)."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return dict(creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=si)


def set_clipboard_text(text):
    """Salin teks ke clipboard Windows via clip.exe (tetap ada walau aplikasi ditutup)."""
    try:
        proc = subprocess.run(
            [shutil.which("clip") or "clip.exe"], input=text, text=True,
            encoding="utf-8", errors="replace", timeout=5, **_hidden_kwargs(),
        )
        return proc.returncode == 0
    except Exception:
        return False


# ---------- RTMP generator lokal di PC (generate_rtmp.py, tanpa STB) ----------
RTMP_GAMES_URL = "https://webcast16-normal-c-useast2a.tiktokv.com/webcast/room/hashtag/list/"


def rtmp_load_cfg():
    """Baca config.json RTMP di PC (folder rtmp-pc), gabung default."""
    cfg = dict(RTMP_DEFAULT_CFG)
    try:
        with open(rtmp_cfg_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            cfg.update(data)
    except Exception:
        pass
    return cfg


def rtmp_save_cfg_file(cfg):
    os.makedirs(rtmp_pc_dir(), exist_ok=True)
    with open(rtmp_cfg_path(), "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)


def rtmp_cookie_status(cfg):
    """Status file cookies yang dipilih (seperti menu.cookie_status dulu di STB)."""
    path = rtmp_file(cfg.get("cookies", "cookies.txt"))
    if not os.path.isfile(path):
        return "TIDAK ADA (%s)" % os.path.basename(path)
    try:
        if rtmpgen is None:
            return "ERROR: modul generate_rtmp tidak termuat"
        raw = rtmpgen.load_cookies(path)
        ok = "sessionid" in raw or "sid_tt" in raw
        return "OK (%d char, session=%s)" % (len(raw), "ya" if ok else "TIDAK")
    except Exception as exc:
        return "ERROR: %s" % exc


def rtmp_get_state():
    """Baca config.json + status cookies + daftar file cookies di folder rtmp-pc PC."""
    cfg = rtmp_load_cfg()
    try:
        files = sorted(
            f for f in os.listdir(rtmp_pc_dir())
            if f.endswith((".txt", ".json")) and "cookie" in f.lower() and ".example" not in f
        )
    except Exception:
        files = []
    return {"cfg": cfg, "cookie_status": rtmp_cookie_status(cfg), "files": files}


def rtmp_patch_cfg(patch):
    """Gabungkan `patch` ke config.json RTMP di PC (seperti menu.save dulu)."""
    cfg = rtmp_load_cfg()
    cfg.update(patch)
    rtmp_save_cfg_file(cfg)
    return rtmp_get_state()


def rtmp_write_cookies(raw):
    """Item menu 9: simpan cookie string ke cookies.txt PC dan pakai file itu."""
    os.makedirs(rtmp_pc_dir(), exist_ok=True)
    with open(rtmp_file("cookies.txt"), "w", encoding="utf-8") as fh:
        fh.write(raw)
    cfg = rtmp_load_cfg()
    cfg["cookies"] = "cookies.txt"
    rtmp_save_cfg_file(cfg)
    return rtmp_get_state()


def rtmp_test_conn():
    """Item menu 11: tes server + versi + status cookies (di PC)."""
    if rtmpgen is None:
        raise RuntimeError("modul generate_rtmp.py tidak termuat")
    out = {"cookie": rtmp_cookie_status(rtmp_load_cfg())}
    try:
        out["server"] = rtmpgen.get_server_url(True)
    except Exception as exc:
        out["server"] = "ERROR: %s" % exc
    try:
        out["version"] = rtmpgen.get_live_studio_version(True)
    except Exception as exc:
        out["version"] = "ERROR: %s" % exc
    return out


def rtmp_reset_cfg():
    """Item menu 13: reset config.json RTMP PC ke default."""
    rtmp_save_cfg_file(dict(RTMP_DEFAULT_CFG))
    return rtmp_get_state()


def rtmp_game_list(timeout=30):
    """Ambil seluruh daftar game tag TikTok dari internet (menu.fetch_games)."""
    games = []
    try:
        with urllib.request.urlopen(RTMP_GAMES_URL, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        for item in data.get("data", {}).get("game_tag_list", []):
            gid = str(item.get("id") or "")
            name = str(item.get("show_name") or "")
            if gid and name:
                games.append([gid, name])
    except Exception as exc:
        raise RuntimeError(str(exc))
    return {"total": len(games), "games": games}


def rtmp_load_cookies_fresh():
    """Muat cookies dari config PC + renew ke www.tiktok.com (file ikut diperbarui)."""
    if rtmpgen is None:
        raise RuntimeError("modul generate_rtmp.py tidak termuat")
    cfg = rtmp_load_cfg()
    path = rtmp_file(cfg.get("cookies", "cookies.txt"))
    cookies = rtmpgen.load_cookies(path)
    cookies = rtmpgen.renew_cookies(cookies, path, False)
    return cfg, path, cookies


class QueueWriter:
    """Ganti sys.stdout supaya print dari core masuk ke panel log GUI."""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s and s.strip():
            self.q.put(("log", "say", s.rstrip()))

    def flush(self):
        pass


class QueueLogHandler(logging.Handler):
    """Teruskan error TikTokLive (mis. payload gagal di-parse) ke panel LOG."""

    def __init__(self, ui_q):
        super().__init__(logging.ERROR)
        self.q = ui_q
        self._last = ("", 0.0)

    def emit(self, record):
        try:
            msg = record.getMessage().strip()
            if not msg:
                return
            now = time.monotonic()
            if msg == self._last[0] and now - self._last[1] < 5:
                return
            self._last = (msg, now)
            self.q.put(("log", "error", "[tiktok] " + msg[:300]))
        except Exception:
            pass


def resolve_tiktok_live(url):
    """Resolve link live TikTok -> URL stream HLS/FLV tanpa yt-dlp.

    1. link (termasuk vt.tiktok.com) diikuti redirect-nya, ambil @username
    2. api-live/user/room -> roomId + status
    3. webcast/room/info -> hls_pull_url / flv_pull_url
    """
    m = re.search(r"@([\w.\-]+)", url)
    if "vt.tiktok.com" in url or not m:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            url = resp.geturl()
        m = re.search(r"@([\w.\-]+)", url)
    if not m:
        raise RuntimeError("username tidak ditemukan di link")
    user = m.group(1)
    api = ("https://www.tiktok.com/api-live/user/room/?aid=1988&sourceType=54"
           f"&uniqueId={user}&appType=tiktok_web&region=ID")
    req = urllib.request.Request(api, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        info = json.loads(resp.read().decode("utf-8", "replace"))
    data = (info.get("data") or {}).get("user") or {}
    room_id = data.get("roomId")
    status = data.get("status")
    if not room_id or status != 2:
        raise RuntimeError(f"@{user} tidak sedang live (status {status})")
    base = "https://webcast16-normal-c-useast2a.tiktokv.com/"
    req = urllib.request.Request(
        base + f"webcast/room/info/?aid=1988&room_id={room_id}",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        room = json.loads(resp.read().decode("utf-8", "replace"))
    stream = ((room.get("data") or {}).get("stream_url")) or {}
    for key in ("hls_pull_url", "flv_pull_url"):
        value = stream.get(key)
        if isinstance(value, dict):
            value = value.get("hd") or next(iter(value.values()), None)
        if value:
            return value
    raise RuntimeError("URL stream tidak ditemukan di room info")


class VideoPreview:
    """Preview video LIVE tanpa browser: yt-dlp ambil URL stream, ffmpeg
    mengirim frame PNG, Tkinter menampilkannya di canvas."""

    W, H, FPS = 170, 302, 10

    def __init__(self, ui_q, canvas):
        self.ui_q = ui_q
        self.canvas = canvas
        self.proc = None
        self.reader = None
        self.stopped = False
        self.video_item = canvas.create_image(0, 0, anchor="nw")

    def start(self, url):
        self.stop()
        self.stopped = False
        self.reader = threading.Thread(target=self._run, args=(url,), daemon=True)
        self.reader.start()

    def stop(self):
        self.stopped = True
        if self.proc:
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None

    def _resolve(self, url):
        if "tiktok.com" in url:
            try:
                return resolve_tiktok_live(url)
            except Exception as live_exc:
                self.ui_q.put(("log", "info", f"[video] resolver lokal gagal ({live_exc}), coba yt-dlp..."))
        if "tiktok.com" not in url:
            return url  # sudah URL media langsung (m3u8/flv/mp4)
        try:
            import yt_dlp
        except ImportError:
            raise RuntimeError("yt-dlp tidak terpasang")
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
        for cookie_file in (
            os.path.join(os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)), "cookies-ytdlp.txt"),
            r"D:\tools\tts\cookies-ytdlp.txt",
        ):
            if os.path.exists(cookie_file):
                opts["cookiefile"] = cookie_file
                break
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            raise RuntimeError("link tidak bisa dibaca")
        if info.get("url"):
            return info["url"]
        formats = info.get("formats") or []
        if formats:
            return formats[-1].get("url")
        raise RuntimeError("stream URL tidak ditemukan (user mungkin tidak sedang live)")

    def _run(self, url):
        """Putar stream; kalau berhenti sendiri, ambil URL baru dan sambung ulang."""
        err_path = os.path.join(tempfile.gettempdir(), "peyx_video_err.txt")
        for attempt in range(1, 6):
            if self.stopped:
                break
            try:
                self.ui_q.put(("log", "info", "[video] mencari stream live..."))
                stream = self._resolve(url)
                self.ui_q.put(("log", "info", "[video] stream ditemukan, memutar..."))
                cmd = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-i", stream,
                    "-an", "-vf", f"scale={self.W}:{self.H}:flags=fast_bilinear",
                    "-r", str(self.FPS),
                    "-f", "image2pipe", "-vcodec", "png", "-",
                ]
                kwargs = {}
                if os.name == "nt":
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = subprocess.SW_HIDE
                    kwargs = dict(creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=si)
                with open(err_path, "wb") as errf:
                    self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                                stderr=errf, **kwargs)
                    out = self.proc.stdout
                    frames = 0
                    while not self.stopped:
                        sig = out.read(8)
                        if not sig or not sig.startswith(b"\x89PNG"):
                            break
                        data = bytearray(sig)
                        while True:
                            chunk = out.read(8)
                            if len(chunk) < 8:
                                break
                            length = int.from_bytes(chunk[:4], "big")
                            data += chunk + out.read(length + 4)
                            if chunk[4:8] == b"IEND":
                                break
                        self.ui_q.put(("video", base64.b64encode(bytes(data)).decode(), ""))
                        frames += 1
                self.ui_q.put(("log", "info", f"[video] berhenti setelah {frames} frame"))
                try:
                    err_tail = open(err_path, encoding="utf-8", errors="replace").read().strip().splitlines()[-2:]
                except Exception:
                    err_tail = []
                if err_tail and not self.stopped:
                    self.ui_q.put(("log", "info", "[video] " + " | ".join(err_tail)))
            except Exception as exc:
                self.ui_q.put(("log", "error", f"[video] gagal: {exc}"))
            finally:
                if self.proc:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                    self.proc = None
            if self.stopped:
                break
            if attempt < 5:
                self.ui_q.put(("log", "info", f"[video] menyambung ulang ({attempt}/5)..."))
                time.sleep(3)
        if not self.stopped:
            self.ui_q.put(("log", "info", "[video] berhenti permanen setelah 5 percobaan"))


def set_dark_titlebar(root):
    """Buat title bar jendela jadi gelap (DWM, Windows 10 2004+)."""
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):  # 20 = Win10 2004+, 19 = versi lama
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if sh > sw:
            # monitor potret: pakai tinggi layar supaya kotak komentar ikut besar
            root.geometry(f"{min(720, sw - 40)}x{max(660, sh - 80)}+20+10")
        else:
            root.geometry("690x720")
        root.minsize(600, 600)
        root.configure(bg=BG)
        self._chat_count = 0
        # warna dropdown Combobox (listbox popup tidak ikut style ttk)
        root.option_add("*TCombobox*Listbox.background", "#1b1e26")
        root.option_add("*TCombobox*Listbox.foreground", FG)
        root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.ui_q = queue.Queue()
        self.worker = None
        self.stop_event = None
        self.session_loop = None
        self.tts_queue = None
        self.live_start = None
        self._rtmp_busy = False
        self._rtmp_live_active = False
        self._pending_monitor = False
        self.rtmp_url_var = tk.StringVar(value="")
        self._rtmp_menu = None
        self._phone_media_win = None
        self._phone_proc = None
        self._phone_audio_proc = None
        self._phone_log_handles = []
        self._phone_stopping = False
        self._phone_generation = 0
        self._phone_preview_win = None
        self._phone_current = {}
        self._phone_mic_muted = False
        self._login_proc = None
        self._login_port = None
        self._tiktok_log = QueueLogHandler(self.ui_q)
        logging.getLogger("TikTokLive").addHandler(self._tiktok_log)
        # Bila dibuka saat live sudah berjalan: lanjut pantau, jangan generate key baru.
        self.root.after(1500, lambda: threading.Thread(
            target=self._resume_after_startup, daemon=True).start())
        # Bersihkan scrcpy yatim dari instance aplikasi lama (induk sudah mati).
        self.root.after(2500, lambda: threading.Thread(
            target=self._sweep_orphans, daemon=True).start())
        threading.Thread(target=self._watch_inbox, daemon=True).start()
        self._styles()
        self._build()
        apply_app_icon(root)
        set_dark_titlebar(self.root)
        self.root.after(1000, self._tick_live_timer)
        self.root.after(100, self._drain)

    # ---------- tema ----------
    def _styles(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=CARD, foreground=FG, fieldbackground=FIELD)
        st.configure("TFrame", background=CARD)
        st.configure("TLabel", background=CARD, foreground=FG)
        st.configure("Muted.TLabel", background=CARD, foreground=MUTED)
        st.configure("TButton", background="#242a36", foreground=FG, borderwidth=0,
                     padding=(12, 6), font=TEXT_FONT)
        st.map("TButton", background=[("active", "#323a4c"), ("disabled", "#1a1f2a")],
               foreground=[("disabled", "#5b6273")])
        st.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                     borderwidth=0, padding=(14, 6), font=("Segoe UI", 9, "bold"))
        st.map("Accent.TButton", background=[("active", "#ff4f70"), ("disabled", "#7a1f31")])
        st.configure("Small.TButton", background="#242a36", foreground=FG, borderwidth=0,
                     padding=(10, 3), font=("Segoe UI", 8))
        st.map("Small.TButton", background=[("active", "#323a4c"), ("disabled", "#1a1f2a")],
               foreground=[("disabled", "#5b6273")])
        st.configure("TCheckbutton", background=CARD, foreground=FG, font=TEXT_FONT)
        st.map("TCheckbutton", background=[("active", CARD)], foreground=[("active", FG)])
        st.configure("TEntry", fieldbackground=FIELD, foreground=FG, insertcolor=FG,
                     bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, padding=5)
        st.configure("TCombobox", fieldbackground=FIELD, foreground=FG,
                     background=FIELD, arrowcolor=MUTED, bordercolor=BORDER,
                     lightcolor=BORDER, darkcolor=BORDER, padding=4)
        st.map("TCombobox",
               fieldbackground=[("readonly", FIELD), ("active", FIELD)],
               foreground=[("readonly", FG), ("active", FG)],
               selectbackground=[("readonly", FIELD)],
               selectforeground=[("readonly", FG)],
               bordercolor=[("focus", ACCENT)])

    # ---------- UI ----------
    def _card(self, parent, expand=False):
        outer = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 4))
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="both", expand=True, padx=12, pady=6)
        return inner

    def _text_panel(self, parent, height):
        box = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        txt = tk.Text(
            box, height=height, font=MONO_FONT, bg=PANEL, fg=FG,
            insertbackground=FG, relief="flat", borderwidth=0, padx=10, pady=8,
            wrap="word", state="disabled", selectbackground="#2a3142",
            selectforeground="#ffffff",
        )
        sb = tk.Scrollbar(
            box, command=txt.yview, width=10, bg="#1b2029", troughcolor=PANEL,
            activebackground="#3a4356", highlightthickness=0, bd=0, relief="flat",
        )
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return box, txt

    def _card_head(self, parent, title):
        head = tk.Frame(parent, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text=title, bg=CARD, fg=FG,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        return head

    def _add_clear(self, head, target):
        clear = tk.Label(head, text="Bersihkan", bg=CARD, fg=MUTED,
                         font=("Segoe UI", 8), cursor="hand2")
        clear.pack(side="right")
        clear.bind("<Button-1>", lambda _e: self._clear_text(target))
        clear.bind("<Enter>", lambda _e: clear.configure(fg=FG))
        clear.bind("<Leave>", lambda _e: clear.configure(fg=MUTED))

    def _build(self):
        frm = tk.Frame(self.root, bg=BG)
        frm.pack(fill="both", expand=True, padx=12, pady=6)

        # ---- header ----
        top = tk.Frame(frm, bg=BG)
        top.pack(fill="x", pady=(0, 4))
        title_box = tk.Frame(top, bg=BG)
        title_box.pack(side="left")
        tk.Label(title_box, text="RTMPGEN PX TIKTOK", bg=BG, fg=FG,
                 font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(title_box, text="TOOLS LIVE", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w")

        pill = tk.Frame(top, bg="#171b24", highlightthickness=1, highlightbackground=BORDER)
        pill.pack(side="right", anchor="n")
        self.dot = tk.Canvas(pill, width=16, height=16, bg="#171b24", highlightthickness=0)
        self.dot.pack(side="left", padx=(8, 4), pady=5)
        self._dot_item = self.dot.create_oval(4, 4, 12, 12, fill="#6b7280", outline="")
        self.signal = tk.StringVar(value="OFFLINE - belum menyambung")
        tk.Label(pill, textvariable=self.signal, bg="#171b24", fg=FG,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        self.timer_var = tk.StringVar(value="")
        tk.Label(pill, textvariable=self.timer_var, bg="#171b24", fg=MUTED,
                 font=("Consolas", 9)).pack(side="left", padx=(8, 8))

        # ---- kartu kontrol ----
        card = self._card(frm)
        tk.Label(card, text="USERNAME TIKTOK", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.user_var = tk.StringVar(value="@pxaff")
        ttk.Entry(card, textvariable=self.user_var, font=("Segoe UI", 10)).pack(
            fill="x", pady=(2, 8))

        grid = tk.Frame(card, bg=CARD)
        grid.pack(fill="x", pady=(0, 6))
        grid.columnconfigure(1, weight=1)

        def field(row_index, label, var, values, readonly=False):
            tk.Label(grid, text=label, bg=CARD, fg=MUTED, width=7, anchor="w",
                     font=("Segoe UI", 9)).grid(row=row_index, column=0, sticky="w", pady=2)
            ttk.Combobox(grid, textvariable=var, values=values, font=("Segoe UI", 9),
                         state="readonly" if readonly else "normal").grid(
                row=row_index, column=1, sticky="ew", pady=2, padx=(4, 0))

        self.agent_var = tk.StringVar(value=AI_MODEL)
        field(0, "Agent", self.agent_var, AI_MODELS)
        self.game_var = tk.StringVar(value="Auto")
        field(1, "Game", self.game_var,
              ["Auto", "Point Blank", "Need for Speed: Most Wanted", "Mobile Legends", "Naruto"])
        self.voice_var = tk.StringVar(value="id-ID-ArdiNeural")
        field(2, "Suara", self.voice_var, ["id-ID-ArdiNeural", "id-ID-GadisNeural"], readonly=True)

        self.welcome_var = tk.BooleanVar(value=True)
        self.follow_var = tk.BooleanVar(value=True)
        self.gift_var = tk.BooleanVar(value=True)
        self.idle_var = tk.BooleanVar(value=False)
        self.ai_auto_var = tk.BooleanVar(value=True)
        self.video_var = tk.BooleanVar(value=False)
        checks = tk.Frame(card, bg=CARD)
        checks.pack(fill="x", pady=(4, 8))
        for i, (text, var) in enumerate((
            ("Sapa penonton", self.welcome_var),
            ("Follow", self.follow_var),
            ("Gift", self.gift_var),
            ("AI auto jawab", self.ai_auto_var),
            ("Video", self.video_var),
            ("Ngomong saat sepi", self.idle_var),
        )):
            ttk.Checkbutton(checks, text=text, variable=var).grid(
                row=i // 3, column=i % 3, sticky="w", padx=(0, 10), pady=1)

        # Status pantauan saja: mulai/berhenti memakai satu tombol LIVE/End Live
        # di baris RTMP bawah (sudah termasuk pantau + generate).
        btns = tk.Frame(card, bg=CARD)
        btns.pack(fill="x")
        self.status = tk.StringVar(value="Siap.")
        tk.Label(btns, textvariable=self.status, bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8), anchor="e").pack(side="right")

        # ---- RTMP PC (generate lokal, pengganti cmd: stblive / stblive end) ----
        rtmp_row = tk.Frame(card, bg=CARD)
        rtmp_row.pack(fill="x", pady=(6, 0))
        tk.Label(rtmp_row, text="RTMP PC", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.live_toggle_btn = ttk.Button(rtmp_row, text="\u25b6 LIVE", style="Accent.TButton",
                                          command=self.toggle_live)
        self.live_toggle_btn.pack(side="left", padx=(8, 0))
        self.menu_btn = ttk.Button(rtmp_row, text="\u2699 Menu RTMP", style="Small.TButton",
                                   command=self.open_rtmp_menu)
        self.menu_btn.pack(side="left", padx=(6, 0))
        self.login_btn = ttk.Button(rtmp_row, text="Login TikTok", style="Small.TButton",
                                    command=self.start_tiktok_login)
        self.login_btn.pack(side="left", padx=(6, 0))
        self.rtmp_status_var = tk.StringVar(value="")
        self.rtmp_status_label = tk.Label(
            rtmp_row, textvariable=self.rtmp_status_var, bg=CARD, fg=MUTED,
            font=("Segoe UI", 8), anchor="e",
        )
        self.rtmp_status_label.pack(side="right", fill="x", expand=True, padx=(8, 0))

        # ---- hasil generate RTMP + tombol salin ----
        hasil_row = tk.Frame(card, bg=CARD)
        hasil_row.pack(fill="x", pady=(4, 0))
        tk.Label(hasil_row, text="Hasil RTMP", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.rtmp_url_entry = tk.Entry(hasil_row, textvariable=self.rtmp_url_var,
                                       state="readonly", bg=FIELD, fg=FG,
                                       insertbackground=FG, readonlybackground=FIELD,
                                       relief="flat", highlightthickness=0)
        self.rtmp_url_entry.pack(side="left", fill="x", expand=True, padx=(8, 6))
        ttk.Button(hasil_row, text="Salin", style="Small.TButton",
                   command=self._copy_rtmp_url).pack(side="left")
        ttk.Button(hasil_row, text="Kamera HP", style="Small.TButton",
                   command=self.open_phone_media).pack(side="left", padx=(6, 0))

        # ---- Server AI 9router (STB) - konfigurasi langsung di aplikasi ----
        ai_head = tk.Frame(card, bg=CARD)
        ai_head.pack(fill="x", pady=(8, 0))
        tk.Label(ai_head, text="SERVER AI (9router STB)", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.ai_status_var = tk.StringVar(
            value=f"URL aktif: {AI_BASE}" if AI_BASE else "URL AI belum diset")
        tk.Label(ai_head, textvariable=self.ai_status_var, bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8), anchor="e").pack(side="right")
        ai_row = tk.Frame(card, bg=CARD)
        ai_row.pack(fill="x", pady=(2, 0))
        tk.Label(ai_row, text="URL", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.ai_base_var = tk.StringVar(value=AI_BASE or "")
        ai_base_entry = ttk.Entry(ai_row, textvariable=self.ai_base_var)
        ai_base_entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        ai_base_entry.bind("<Return>", lambda _e: self._save_ai_server())
        tk.Label(ai_row, text="Key", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.ai_key_var = tk.StringVar(value=AI_KEY or "")
        ai_key_entry = ttk.Entry(ai_row, textvariable=self.ai_key_var, width=18, show="*")
        ai_key_entry.pack(side="left", padx=(4, 6))
        ai_key_entry.bind("<Return>", lambda _e: self._save_ai_server())
        ttk.Button(ai_row, text="Simpan AI", style="Small.TButton",
                   command=self._save_ai_server).pack(side="left")
        ttk.Button(ai_row, text="Tes", style="Small.TButton",
                   command=self._test_ai_server).pack(side="left", padx=(6, 0))

        # ---- ranking penonton ----
        rank = self._card(frm)
        self.top_gift_var = tk.StringVar(value="Top Gift: -")
        self.top_like_var = tk.StringVar(value="Top Like: -")
        tk.Label(rank, textvariable=self.top_gift_var, bg=CARD, fg="#ffd166",
                 anchor="w", font=MONO_FONT).pack(fill="x")
        tk.Label(rank, textvariable=self.top_like_var, bg=CARD, fg="#ff7aa8",
                 anchor="w", font=MONO_FONT).pack(fill="x")

        # ---- container komentar (atas) ----
        chat_card = tk.Frame(frm, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        chat_card.pack(fill="both", expand=True, pady=(0, 4))
        cinner = tk.Frame(chat_card, bg=CARD)
        cinner.pack(fill="both", expand=True, padx=12, pady=6)
        chat_head = self._card_head(cinner, "KOMENTAR LIVE")
        self.chat_count_var = tk.StringVar(value="")
        tk.Label(chat_head, textvariable=self.chat_count_var, bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left", padx=6)
        # jumlah & total penonton di kanan judul KOMENTAR LIVE
        self.viewers = tk.StringVar(value="")
        self.viewers_label = tk.Label(chat_head, textvariable=self.viewers, bg=CARD,
                                      fg="#c7ccd8", font=("Segoe UI", 8, "bold"))
        self.viewers_label.pack(side="left", padx=(8, 0))
        chat_box, self.chat = self._text_panel(cinner, height=6)
        chat_box.pack(fill="both", expand=True, pady=(6, 0))
        self._add_clear(chat_head, self.chat)
        for tag, color in CHAT_TAGS.items():
            self.chat.tag_configure(tag, foreground=color)
        self.chat.tag_configure("ts", foreground="#5b6273")

        # alert besar yang muncul sebentar di atas panel komentar
        self.top_gift = ""
        self.top_like = ""
        self._alert_seq = 0
        self.alert_var = tk.StringVar(value="")
        self.alert_label = tk.Label(
            cinner, textvariable=self.alert_var, bg=ACCENT, fg="#ffffff",
            font=("Segoe UI", 12, "bold"), padx=12, pady=4,
        )

        # link live otomatis dari username (tanpa kolom input)
        self.link_var = tk.StringVar()
        self.user_var.trace_add("write", lambda *_: self._sync_link())
        self._sync_link()

        self.video_holder = tk.Frame(frm, bg=BG)
        self.video_canvas = tk.Canvas(
            self.video_holder, width=VideoPreview.W, height=VideoPreview.H, bg="#000000",
            highlightthickness=1, highlightbackground=BORDER,
        )
        self.video_canvas.pack()
        self.video = VideoPreview(self.ui_q, self.video_canvas)
        self.video_img = None
        self.video_var.trace_add("write", lambda *_: self._toggle_video_area())
        self._toggle_video_area()

        # ---- container log (bawah) ----
        self.log_card = tk.Frame(frm, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        self.log_card.pack(fill="both", expand=True)
        linner = tk.Frame(self.log_card, bg=CARD)
        linner.pack(fill="both", expand=True, padx=12, pady=6)
        log_head = self._card_head(linner, "LOG")
        log_box, self.log = self._text_panel(linner, height=4)
        log_box.pack(fill="both", expand=True, pady=(6, 0))
        self._add_clear(log_head, self.log)
        for tag, color in LOG_TAGS.items():
            self.log.tag_configure(tag, foreground=color)

    def _clear_text(self, widget):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.configure(state="disabled")
        if widget is self.chat:
            self._chat_count = 0
            self.chat_count_var.set("")

    def _set_signal(self, color, text):
        self.dot.itemconfigure(self._dot_item, fill=color)
        self.signal.set(text)


    def _sync_link(self):
        user = self.user_var.get().strip().lstrip("@")
        if user:
            self.link_var.set(f"https://www.tiktok.com/@{user}/live")

    def play_preview(self):
        if not self.link_var.get().startswith("http"):
            self._sync_link()
        url = self.link_var.get().strip()
        if not url.startswith("http"):
            messagebox.showerror(APP_TITLE, "Isi username TikTok dulu.")
            return
        self.video.start(url)

    def stop_preview(self):
        self.video.stop()

    def _toggle_video_area(self):
        """Tampilkan kanvas video hanya kalau checkbox Video aktif."""
        if self.video_var.get():
            self.video_holder.pack(pady=(0, 6), before=self.log_card)
        else:
            self.video_holder.pack_forget()
            self.video.stop()

    def _show_alert(self, text):
        """Tampilkan alert besar 3 detik di atas panel komentar."""
        self._alert_seq += 1
        seq = self._alert_seq
        self.alert_var.set(text)
        self.alert_label.place(in_=self.chat, relx=0.5, y=6, anchor="n")
        self.root.after(
            3000,
            lambda: self.alert_label.place_forget() if seq == self._alert_seq else None,
        )

    def _tick_live_timer(self):
        """Durasi live nyata (dari create_time room TikTok)."""
        try:
            if self.live_start:
                elapsed = max(0, int(time.time()) - self.live_start)
                h, rem = divmod(elapsed, 3600)
                mn, s = divmod(rem, 60)
                self.timer_var.set(f"LIVE {h:02d}:{mn:02d}:{s:02d}")
            else:
                self.timer_var.set("")
        finally:
            self.root.after(1000, self._tick_live_timer)

    def _watch_inbox(self):
        """Folder pesan masuk (dari peyx-speak/agent) -> dibacakan TTS.

        Tanpa server web: agent hanya menulis file .txt ke folder ini.
        """
        inbox = SPEAK_INBOX
        done = os.path.join(inbox, "done")
        try:
            os.makedirs(done, exist_ok=True)
        except Exception:
            return
        while True:
            try:
                for name in sorted(os.listdir(inbox)):
                    path = os.path.join(inbox, name)
                    if not name.endswith(".txt") or not os.path.isfile(path):
                        continue
                    try:
                        with open(path, encoding="utf-8", errors="replace") as fh:
                            text = fh.read().strip()
                        os.replace(path, os.path.join(done, name))
                    except Exception:
                        continue
                    if text:
                        self.ui_q.put(("speak", "", text))
            except Exception:
                pass
            time.sleep(0.5)

    def _append(self, widget, tag, text):
        widget.configure(state="normal")
        widget.insert("end", text.rstrip() + "\n", tag)
        widget.see("end")
        widget.configure(state="disabled")

    def _handle_ui(self, kind, tag, text):
        if kind == "stop":
            self.status.set("Berhenti.")
            self._set_signal("#6b7280", "OFFLINE - belum menyambung")
            self.viewers.set("")
            self.live_start = None
            self.top_gift = ""
            self.top_like = ""
            self.top_gift_var.set("Top Gift: -")
            self.top_like_var.set("Top Like: -")
        elif kind == "signal":
            self._set_signal(tag, text)
        elif kind == "viewers":
            self.viewers.set(text)
        elif kind == "status":
            self.status.set(text)
        elif kind == "leaders":
            if tag == "gift":
                self.top_gift = text
                self.top_gift_var.set(text)
            else:
                self.top_like = text
                self.top_like_var.set(text)
        elif kind == "alert":
            self._show_alert(text)
        elif kind == "live_start":
            self.live_start = int(tag) if tag else None
        elif kind == "speak":
            loop = getattr(self, "session_loop", None)
            tq = getattr(self, "tts_queue", None)
            if loop and tq:
                asyncio.run_coroutine_threadsafe(tq.put((text, "inbox"), high=True), loop)
                self._append(self.log, "say", f"[inbox] {text}")
            else:
                self._append(self.log, "error", f"[inbox] belum tersambung ke live: {text}")
        elif kind == "video":
            try:
                self.video_img = tk.PhotoImage(data=tag)
                self.video_canvas.itemconfigure(self.video.video_item, image=self.video_img)
            except Exception:
                pass
        elif kind == "chat":
            stamp = time.strftime("%H:%M:%S")
            self.chat.configure(state="normal")
            self.chat.insert("end", f"{stamp}  ", "ts")
            self.chat.insert("end", text.rstrip() + "\n", tag)
            self.chat.see("end")
            self.chat.configure(state="disabled")
            self._chat_count += 1
            self.chat_count_var.set(f"{self._chat_count} masuk")
        elif kind == "log":
            self._append(self.log, tag, text)
        elif kind == "clipboard":
            if tag:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(tag)
                    self.root.update_idletasks()
                except Exception:
                    pass
            if text:
                self._append(self.log, "info", text)
        elif kind == "rtmp_status":
            self.rtmp_status_var.set(text)
            color = {"ok": "#7ee787", "err": "#ff6b6b"}.get(tag, MUTED)
            self.rtmp_status_label.configure(fg=color)
            dlg = self._rtmp_menu
            if dlg is not None:
                try:
                    if dlg.winfo_exists():
                        dlg._set_status(text, "ok" if tag == "ok" else "err")
                except Exception:
                    pass
        elif kind == "phone_endpoint":
            dlg = getattr(self, "_phone_media_win", None)
            if dlg is not None:
                try:
                    if dlg.winfo_exists():
                        dlg.wireless_ip_var.set(tag)
                        dlg.wireless_port_var.set(text)
                        dlg._save_current()
                except Exception:
                    pass
        elif kind == "phone_refresh":
            dlg = getattr(self, "_phone_media_win", None)
            if dlg is not None:
                try:
                    if dlg.winfo_exists():
                        dlg._refresh_devices()
                except Exception:
                    pass
        elif kind == "phone_status":
            dlg = getattr(self, "_phone_media_win", None)
            if dlg is not None:
                try:
                    if dlg.winfo_exists():
                        dlg.status_var.set(text)
                        dlg._sync_buttons()
                except Exception:
                    pass
        elif kind == "rtmp_resume":
            self._rtmp_live_active = True
            if tag:
                self.rtmp_url_var.set(tag)
            self._update_live_toggle()
            if text:
                self._append(self.log, "info", text)
            if not self._monitoring_active():
                self.start()
        elif kind == "rtmp_url":
            self.rtmp_url_var.set(tag)
        elif kind == "login_done":
            self._rtmp_busy = False
            self._update_live_toggle()
            self.login_btn.config(state="normal")
            self.rtmp_status_var.set(text)
            self.rtmp_status_label.configure(
                fg={"ok": "#7ee787", "err": "#ff6b6b"}.get(tag, MUTED))
            dlg = self._rtmp_menu
            if dlg is not None:
                try:
                    if dlg.winfo_exists():
                        dlg.login_btn.config(state="normal")
                        dlg._set_status(text, "ok" if tag == "ok" else "err")
                        if tag == "ok":
                            dlg._apply_state(rtmp_get_state())
                except Exception:
                    pass
        elif kind == "ai_status":
            self.ai_status_var.set(text)
        elif kind == "rtmp_done":
            self._rtmp_busy = False
            if tag == "ok":
                self._rtmp_live_active = True
                if text:
                    self.rtmp_url_var.set(text)
            elif tag == "off":
                self._rtmp_live_active = False
                self.rtmp_url_var.set("")
            self._update_live_toggle()
            if tag == "ok" and self._pending_monitor:
                self._pending_monitor = False
                if not self._monitoring_active():
                    self.start()
            elif tag == "":
                self._pending_monitor = False

    def _drain(self):
        try:
            while True:
                kind, tag, text = self.ui_q.get_nowait()
                try:
                    self._handle_ui(kind, tag, text)
                except Exception as exc:
                    # satu item rusak tidak boleh membuat antrean UI macet
                    try:
                        self._append(self.log, "error", f"[ui] {kind}: {exc}")
                    except Exception:
                        pass
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self._drain)

    # ---------- kontrol ----------
    def start(self):
        user = self.user_var.get().strip().lstrip("@")
        if not user:
            messagebox.showerror(APP_TITLE, "Isi username TikTok dulu.")
            return
        self.link_var.set(f"https://www.tiktok.com/@{user}/live")
        if self.video_var.get():
            self.play_preview()
        core.VOICE = self.voice_var.get()
        core.WELCOME = self.welcome_var.get()
        core.FOLLOW = self.follow_var.get()
        core.GIFT = self.gift_var.get()
        core.IDLE_CHAT = self.idle_var.get()
        # Simpan opsi UI untuk dipakai worker (widget Tk tidak boleh dibaca dari thread lain)
        self.host_user = user.lower()
        self.ai_auto = bool(self.ai_auto_var.get())
        self.agent_model = self.agent_var.get()
        self.game_choice = self.game_var.get()
        self.stop_event = threading.Event()
        self.status.set(f"Menyambung ke LIVE @{user} ...")
        self.ui_q.put(("signal", "#eab308", "menyambung..."))
        self.worker = threading.Thread(target=self._run, args=(user,), daemon=True)
        self.worker.start()

    def stop(self):
        if self.stop_event:
            self.stop_event.set()
            self.status.set("Menghentikan...")

    # ---------- RTMP lokal di PC (generate_rtmp.py, pengganti stblive / stblive end) ----------
    def rtmp_live_start(self, start_monitor=False):
        """Generate stream key baru di PC + salin URL lengkap.

        start_monitor=True (tombol LIVE): pantauan komentar/TTS dimulai
        otomatis setelah generate berhasil.
        """
        if self._rtmp_busy:
            return
        self._rtmp_busy = True
        self._pending_monitor = bool(start_monitor and not self._monitoring_active())
        self._update_live_toggle()
        self.rtmp_status_var.set("membuat RTMP di PC ...")
        self.rtmp_status_label.configure(fg=MUTED)
        threading.Thread(target=self._rtmp_live_start_worker, daemon=True).start()

    def rtmp_live_end(self):
        """Tombol End Live: unpublish RTMP, tutup room lewat API, arsipkan key."""
        if self._rtmp_busy:
            return
        self._rtmp_busy = True
        self._update_live_toggle()
        self.rtmp_status_var.set("menutup live ...")
        self.rtmp_status_label.configure(fg=MUTED)
        threading.Thread(target=self._rtmp_live_end_worker, daemon=True).start()

    def _monitoring_active(self):
        worker = getattr(self, "worker", None)
        return bool(worker is not None and worker.is_alive())

    def _detect_streaming(self, timeout=4):
        """True bila OBS sedang streaming (dibaca dari obs-websocket)."""
        try:
            res = obs_ws_call([("GetStreamStatus", None)], timeout=timeout)[0]
            return bool((res.get("responseData") or {}).get("outputActive"))
        except Exception:
            return False

    def load_last_stream_url(self):
        try:
            with open(rtmp_file("last_stream.json"), encoding="utf-8") as fh:
                return str(json.load(fh).get("fullRtmpUrl") or "")
        except Exception:
            return ""

    def _sweep_orphans(self):
        killed = sweep_orphan_scrcpy()
        if killed:
            self.ui_q.put(("log", "info",
                           f"[hp] Membersihkan {len(killed)} proses scrcpy yatim dari "
                           f"instance lama (PID {', '.join(map(str, killed))})."))

    def _log_resume(self, message):
        """Catat hasil cek resume ke LOG panel dan rtmp-pc\\resume.log (diagnosa)."""
        try:
            with open(rtmp_file("resume.log"), "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
        except Exception:
            pass
        self.ui_q.put(("log", "info" if "gagal" not in message else "error",
                       "[resume] " + message))

    def _resume_after_startup(self):
        """Dibuka saat live berjalan: cukup pantau, key lama tetap dipakai.

        Hasil pengecekan dicatat ke rtmp-pc\\resume.log supaya kegagalan
        terlihat (mis. websockets tidak termuat atau OBS tidak terbaca).
        """
        user = ""
        streaming = False
        for attempt in range(3):
            try:
                user = self.user_var.get().strip()
            except Exception as exc:
                self._log_resume(f"gagal membaca username: {type(exc).__name__}: {exc}")
                return
            try:
                res = obs_ws_call([("GetStreamStatus", None)], timeout=6)[0]
                streaming = bool((res.get("responseData") or {}).get("outputActive"))
            except Exception as exc:
                self._log_resume(f"cek OBS gagal (attempt {attempt + 1}): "
                                 f"{type(exc).__name__}: {exc}")
                streaming = False
            if streaming:
                break
            time.sleep(2)
        if not streaming:
            self._log_resume("OBS tidak sedang streaming - tidak ada live yang dilanjutkan.")
            return
        if not user:
            self._log_resume("Live berjalan, tapi username TikTok kosong - isi username lalu "
                             "tekan LIVE untuk lanjut pantau.")
            return
        self._log_resume("Live berjalan - melanjutkan pantau dengan key lama.")
        self.ui_q.put(("rtmp_resume", self.load_last_stream_url(),
                       "Live sedang berjalan - melanjutkan pantau dengan key lama "
                       "(tidak generate key baru)."))

    def _update_live_toggle(self):
        """Selaraskan satu tombol LIVE/End Live di jendela utama dan Menu RTMP."""
        text = "\u25a0 End Live" if self._rtmp_live_active else "\u25b6 LIVE"
        state = "disabled" if self._rtmp_busy else "normal"
        btn = getattr(self, "live_toggle_btn", None)
        if btn is not None:
            try:
                btn.config(text=text, state=state)
            except Exception:
                pass
        dlg = getattr(self, "_rtmp_menu", None)
        if dlg is not None:
            try:
                if dlg.winfo_exists() and getattr(dlg, "live_toggle_btn", None) is not None:
                    dlg.live_toggle_btn.config(text=text, state=state)
            except Exception:
                pass

    def toggle_live(self):
        """Satu tombol LIVE/End Live: tekan LIVE = auto-generate key (+ mulai
        pantau bila belum jalan); tekan End Live = stop semuanya."""
        if self._rtmp_busy:
            return
        if self._rtmp_live_active:
            self.end_live_all()
            return
        if not self.user_var.get().strip():
            messagebox.showerror(APP_TITLE, "Isi username TikTok dulu.")
            return
        if self._detect_streaming():
            # Live sudah jalan (mis. aplikasi dibuka ulang): lanjut key lama.
            self._rtmp_live_active = True
            url = self.load_last_stream_url()
            if url:
                self.rtmp_url_var.set(url)
            self._update_live_toggle()
            self.ui_q.put(("log", "info",
                           "Live sudah berjalan - melanjutkan pantau dengan key lama "
                           "(tidak generate key baru)."))
            if not self._monitoring_active():
                self.start()
            return
        self.rtmp_live_start(start_monitor=True)

    def end_live_all(self):
        """Stop semua: hentikan pantauan/TTS lalu akhiri room RTMP."""
        if self._monitoring_active():
            self.stop()
        self.rtmp_live_end()

    def _copy_rtmp_url(self):
        """Salin URL hasil generate dari kolom Hasil RTMP ke clipboard."""
        url = self.rtmp_url_var.get().strip()
        if not url:
            self.rtmp_status_var.set("Belum ada URL RTMP - tekan LIVE dulu")
            self.rtmp_status_label.configure(fg=MUTED)
            return
        if set_clipboard_text(url):
            pesan = "[rtmp] URL RTMP disalin dari kolom Hasil RTMP."
        else:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(url)
                self.root.update_idletasks()
            except Exception:
                pass
            pesan = "[rtmp] URL RTMP disalin lewat clipboard aplikasi."
        self.ui_q.put(("log", "info", pesan))
        self.rtmp_status_var.set("URL RTMP disalin ke clipboard")
        self.rtmp_status_label.configure(fg="#7ee787")

    def open_rtmp_menu(self):
        """Buka jendela Menu RTMP (pengaturan generator di PC, pengganti menu CLI)."""
        win = self._rtmp_menu
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_set()
                    return
            except Exception:
                pass
        self._rtmp_menu = RtmpMenu(self)

    def open_phone_media(self):
        """Buka panel Kamera/Mic HP via ADB (instance scrcpy aplikasi sendiri)."""
        win = getattr(self, "_phone_media_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_set()
                    return
            except Exception:
                pass
        self._phone_media_win = PhoneMediaWindow(self)

    def phone_devices(self):
        """Daftar perangkat ADB saat ini: [(serial, state, model)]."""
        adb = find_adb_exe()
        return adb_devices(adb) if adb else []

    def _launch_phone_proc(self, args, label, retried=False):
        """Luncurkan satu proses scrcpy aplikasi dengan output tersimpan ke log file.

        Log per label di rtmp_pc_dir (scrcpy-app-video.log / -mic.log / .log)
        supaya kegagalan awal terlihat di LOG utama lewat watcher, bukan hilang.
        """
        self.ui_q.put(("log", "info",
                       f"[hp] memulai scrcpy {label}: " + " ".join(args[1:])))
        log_name = {"video": "scrcpy-app-video.log",
                    "mic": "scrcpy-app-mic.log"}.get(label, "scrcpy-app.log")
        log_path = os.path.join(rtmp_pc_dir(), log_name)
        fh = None
        try:
            fh = open(log_path, "wb")
        except Exception:
            fh = None
        try:
            # Tersembunyi sejak lahir: jendela scrcpy baru ditampilkan setelah
            # berhasil dibenamkan ke jendela preview aplikasi (tidak ada jendela
            # dobel/console kosong di taskbar).
            proc = subprocess.Popen(
                args, stdin=subprocess.DEVNULL,
                stdout=fh if fh else subprocess.DEVNULL,
                stderr=subprocess.STDOUT if fh else subprocess.DEVNULL,
                **_hidden_kwargs())
        except Exception as exc:
            if fh:
                fh.close()
            self.ui_q.put(("log", "error", f"[hp] Gagal memulai scrcpy {label}: {exc}"))
            return None
        if fh:
            self._phone_log_handles.append(fh)
        _assign_to_kill_job(proc)
        if sys.platform == "win32":
            title = next((a.split("=", 1)[1] for a in args
                          if a.startswith("--window-title=")),
                         "RTMPGEN Kamera HP")
            threading.Thread(target=self._apply_icon_to_scrcpy_window,
                             args=(proc, 15, title), daemon=True).start()
            # Embed jendela scrcpy dilakukan polling dari thread Tk utama
            # oleh PhonePreviewWindow (akses Tk dari thread lain tidak aman).
        threading.Thread(target=self._phone_exit_watcher,
                         args=(proc, label, args, log_path, time.time(), retried,
                               getattr(self, "_phone_generation", 0)),
                         daemon=True).start()
        return proc

    def _phone_exit_watcher(self, proc, label, args, log_path, started_at,
                            retried=False, generation=0):
        """Laporkan kegagalan awal scrcpy; retry video tanpa mode kecepatan tinggi bila ditolak."""
        try:
            code = proc.wait()
        except Exception:
            return
        if getattr(self, "_phone_stopping", False):
            return
        if generation != getattr(self, "_phone_generation", 0):
            return
        if time.time() - started_at > 20:
            return
        tail = ""
        try:
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
            tail = " | ".join(lines[-3:])
        except Exception:
            pass
        self.ui_q.put(("log", "error",
                       f"[hp] Scrcpy {label} keluar cepat (kode {code}). {tail[:300]}"))
        self.ui_q.put(("phone_status", "err",
                       f"Scrcpy {label} gagal jalan - detail di LOG utama "
                       f"({os.path.basename(log_path)})"))
        if (label == "video" and not retried
                and "Camera configuration error" in tail
                and "--camera-high-speed" in args):
            retry_args = [a for a in args if a != "--camera-high-speed"]
            self.ui_q.put(("log", "info",
                           "[hp] Konfigurasi kamera ditolak perangkat - mencoba ulang "
                           "tanpa mode kecepatan tinggi ..."))
            new_proc = self._launch_phone_proc(retry_args, label, retried=True)
            if new_proc is not None:
                self._phone_proc = new_proc
                self.ui_q.put(("phone_status", "ok",
                               "Scrcpy video jalan (tanpa mode kecepatan tinggi) - lihat LOG"))

    def start_phone_media(self, serial, video, facing, quality="720p", fps="30",
                          video_bitrate="8M", audio_source="Mic HP", audio_bitrate="128K",
                          camera_id="Otomatis", camera_ar="Otomatis", camera_zoom="1.0",
                          camera_torch="Mati", camera_high_speed="Mati",
                          audio_codec="Otomatis", audio_buffer="Otomatis",
                          audio_playback="Ya", split_av=True):
        """Mulai instance scrcpy MILIK aplikasi (proses manual user tidak disentuh).

        Mengembalikan True bila proses aplikasi berhasil diluncurkan.

        split_av=True dan video+audio dua-duanya aktif: diluncurkan DUA proses
        terpisah seperti VDO.Ninja — video saja (judul '... Video', tanpa
        audio) dan mic saja (judul '... Mic', tanpa video) — supaya di OBS
        keduanya source terpisah yang bisa diatur sendiri-sendiri.
        """
        if video == "Kamera + Mic":
            video = "Kamera"
        elif video == "Kamera saja":
            video, audio_source = "Kamera", "Tanpa suara"
        elif video == "Mic saja":
            video = "Tanpa video"
        adb = find_adb_exe()
        scr = find_scrcpy_exe()
        if not adb or not scr:
            self.ui_q.put(("phone_status", "err",
                           "ADB/scrcpy belum ada - klik Unduh Tools di panel ini"))
            self.ui_q.put(("log", "error",
                           "[hp] ADB/scrcpy tidak ditemukan. Klik Unduh Tools "
                           "(unduh resmi ke folder tools aplikasi), atau pasang "
                           "scrcpy lalu Refresh perangkat."))
            return False
        if self.phone_running():
            self.ui_q.put(("phone_status", "err",
                           "Scrcpy aplikasi sudah jalan - Stop dulu untuk ganti mode"))
            return False
        running = running_scrcpy_serials()
        if serial and serial in running:
            self.ui_q.put(("log", "info",
                           f"[hp] Perhatian: HP ini sedang dipakai scrcpy lain "
                           f"(PID {running[serial]}). Instance aplikasi tetap "
                           "dijalankan terpisah; scrcpy lain TIDAK dimatikan. "
                           "Bila tampilan HP dobel/berbenturan, hentikan yang "
                           "manual dulu secara manual."))
            self.ui_q.put(("phone_status", "err",
                           f"HP sedang dipakai scrcpy lain (PID {running[serial]}) - "
                           "instance aplikasi tetap terpisah"))
        self._phone_stopping = False
        self._phone_generation = getattr(self, "_phone_generation", 0) + 1
        common = dict(quality=quality, fps=fps, video_bitrate=video_bitrate,
                      camera_id=camera_id, camera_ar=camera_ar,
                      camera_zoom=camera_zoom, camera_torch=camera_torch,
                      camera_high_speed=camera_high_speed)

        def _launch(args, label):
            return self._launch_phone_proc(args, label)

        if split_av and video == "Kamera" and audio_source != "Tanpa suara":
            # Dua proses scrcpy pada HP yang sama saling bentrok di server
            # perangkat (proses kedua mematikan yang pertama, jendela dobel).
            # Satu proses saja: pisahkan di OBS lewat Window Capture (video)
            # + Application Audio Capture (mic) pada proses yang sama.
            self.ui_q.put(("log", "info",
                           "[hp] Mode 2 proses pada HP yang sama dimatikan "
                           "(server scrcpy bentrok, jendela dobel); memakai "
                           "1 proses - pisahkan di OBS: Window Capture + "
                           "Application Audio Capture."))

        args = build_scrcpy_args(
            scr, serial, video, facing, audio_source=audio_source,
            audio_bitrate=audio_bitrate, audio_codec=audio_codec,
            audio_buffer=audio_buffer, audio_playback=audio_playback, **common)
        self._phone_proc = _launch(args, "aplikasi")
        if self._phone_proc is None:
            self.ui_q.put(("phone_status", "err",
                           "Gagal memulai scrcpy (lihat LOG) - coba lagi"))
            return False
        self._phone_current = dict(
            serial=serial, video=video, facing=facing, quality=quality, fps=fps,
            video_bitrate=video_bitrate, audio_source=audio_source,
            audio_bitrate=audio_bitrate, camera_id=camera_id, camera_ar=camera_ar,
            camera_zoom=camera_zoom, camera_torch=camera_torch,
            camera_high_speed=camera_high_speed, audio_codec=audio_codec,
            audio_buffer=audio_buffer, audio_playback=audio_playback,
            split_av=False, flip=False)
        self._phone_mic_muted = False
        self.ui_q.put(("phone_status", "ok",
                       "Scrcpy aplikasi jalan - di OBS pilih jendela "
                       "'RTMPGEN Kamera HP — Preview' pada Window Capture"))
        self.ui_q.put(("log", "say",
                       "[hp] Scrcpy aplikasi jalan (judul RTMPGEN Kamera HP). "
                       "Di OBS: Window Capture -> pilih jendela itu."))
        return True

    def phone_running(self):
        """True bila ada proses scrcpy milik aplikasi yang masih hidup."""
        for attr in ("_phone_proc", "_phone_audio_proc"):
            proc = getattr(self, attr, None)
            try:
                if proc is not None and proc.poll() is None:
                    return True
            except Exception:
                pass
        return False

    def _stop_own_phone_procs(self):
        """Hentikan proses scrcpy milik aplikasi saja (berdasarkan PID sendiri)."""
        self._phone_stopping = True
        count = 0
        for attr in ("_phone_proc", "_phone_audio_proc"):
            proc = getattr(self, attr, None)
            setattr(self, attr, None)
            if proc is None:
                continue
            count += 1
            self._terminate_own_proc(proc)
        for fh in list(getattr(self, "_phone_log_handles", [])):
            try:
                fh.close()
            except Exception:
                pass
        self._phone_log_handles = []
        return count

    def stop_phone_media(self):
        """Matikan HANYA proses scrcpy yang diluncurkan aplikasi (PID sendiri)."""
        self._close_phone_preview()
        if not self._stop_own_phone_procs():
            self.ui_q.put(("phone_status", "err", "Scrcpy aplikasi tidak sedang jalan"))
            return
        self.ui_q.put(("phone_status", "ok", "Scrcpy aplikasi berhenti"))
        self.ui_q.put(("log", "info",
                       "[hp] Scrcpy aplikasi dihentikan. "
                       "Proses scrcpy lain (manual) tidak disentuh."))

    def _close_phone_preview(self):
        """Tutup jendela preview kamera bila ada (tanpa memanggil stop lagi)."""
        win = getattr(self, "_phone_preview_win", None)
        self._phone_preview_win = None
        if win is None:
            return
        try:
            if win.winfo_exists():
                win._closing = True
                win.destroy()
        except Exception:
            pass

    def _apply_icon_to_scrcpy_window(self, proc, timeout_sec=15, title="RTMPGEN Kamera HP"):
        """Thread daemon: cari jendela scrcpy instance aplikasi lalu pasang ikon aplikasi.

        Ikon bawaan jendela scrcpy adalah ikon exe scrcpy; di sini diganti ke
        ikon aplikasi sendiri lewat WM_SETICON. Best-effort, khusus Windows.
        """
        if sys.platform != "win32":
            return
        icon = app_icon_path()
        if not icon:
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        except Exception:
            return
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            if proc is not None and proc.poll() is not None:
                return
            try:
                hwnd = find_window_for_pid(proc.pid if proc is not None else 0, title)
            except Exception:
                return
            if hwnd:
                _set_window_title_icon(hwnd, icon)
                return
            time.sleep(0.1)

    @staticmethod
    def _terminate_own_proc(proc):
        """Hentikan satu proses milik aplikasi (PID sendiri saja)."""
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=15, **_hidden_kwargs())
        except Exception:
            pass

    def open_phone_preview(self):
        """Buka jendela preview khusus aplikasi (video HP + toolbar sendiri)."""
        win = getattr(self, "_phone_preview_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_set()
                    win.begin_embed_poll()
                    return
            except Exception:
                pass
        # Embed dilakukan polling dari thread Tk utama oleh PhonePreviewWindow.
        self._phone_preview_win = PhonePreviewWindow(self)

    def restart_phone_video(self, facing=None, zoom=None, torch=None, flip=None,
                            audio_source_override=None):
        """Mulai ulang proses video aplikasi dengan setting tertentu (tombol preview)."""
        cur = self._phone_current
        if not cur:
            self.ui_q.put(("log", "error",
                           "[hp] Kamera belum jalan - klik Mulai di panel dulu."))
            return False
        if facing:
            cur["facing"] = facing
        if zoom is not None:
            cur["camera_zoom"] = str(zoom)
        if torch:
            cur["camera_torch"] = torch
        if flip is not None:
            cur["flip"] = bool(flip)
        self._phone_generation = getattr(self, "_phone_generation", 0) + 1
        old = self._phone_proc
        self._phone_proc = None
        self._terminate_own_proc(old)
        if old is not None:
            for _ in range(50):
                if old.poll() is not None:
                    break
                time.sleep(0.1)
            if old.poll() is None:
                self.ui_q.put(("phone_status", "err",
                               "Proses kamera lama belum mati - klik Stop di panel lalu Mulai lagi"))
                self.ui_q.put(("log", "error",
                               "[hp] Mulai ulang dibatalkan: proses video lama "
                               "(PID sendiri) masih hidup, cegah jendela dobel."))
                return False
        scr = find_scrcpy_exe()
        if not scr:
            self.ui_q.put(("phone_status", "err",
                           "Scrcpy tidak ditemukan - klik Unduh Tools di panel"))
            return False
        split = bool(cur.get("split_av"))
        audio_src = audio_source_override if audio_source_override is not None \
            else cur.get("audio_source", "Mic HP")
        args = build_scrcpy_args(
            scr, cur.get("serial", ""), "Kamera", cur.get("facing", "Belakang"),
            quality=cur.get("quality", "720p"), fps=cur.get("fps", "30"),
            video_bitrate=cur.get("video_bitrate", "8M"),
            audio_source=("Tanpa suara" if split else audio_src),
            audio_bitrate=cur.get("audio_bitrate", "128K"),
            camera_id=cur.get("camera_id", "Otomatis"),
            camera_ar=cur.get("camera_ar", "Otomatis"),
            camera_zoom=cur.get("camera_zoom", "1.0"),
            camera_torch=cur.get("camera_torch", "Mati"),
            camera_high_speed=cur.get("camera_high_speed", "Mati"),
            audio_codec=cur.get("audio_codec", "Otomatis"),
            audio_buffer=cur.get("audio_buffer", "Otomatis"),
            audio_playback=cur.get("audio_playback", "Ya"),
            flip=bool(cur.get("flip", False)),
            title=("RTMPGEN Kamera HP Video" if split else "RTMPGEN Kamera HP"))
        proc = self._launch_phone_proc(args, "video" if split else "aplikasi")
        if proc is None:
            self.ui_q.put(("phone_status", "err",
                           "Gagal memulai ulang kamera (lihat LOG)"))
            return False
        self._phone_proc = proc
        try:
            merged = load_phone_settings()
            for key in PHONE_SETTING_DEFAULTS:
                if key in cur:
                    merged[key] = cur[key]
            save_phone_settings(merged)
        except Exception:
            pass
        self.ui_q.put(("log", "say", "[hp] Kamera aplikasi dimulai ulang dengan setting baru."))
        return True

    def toggle_phone_mic_mute(self):
        """Mute/unmute mic: mode pisah mematikan/menyalakan proses mic saja;
        mode tunggal memulai ulang proses dengan audio mati/nyala."""
        cur = self._phone_current
        if not cur:
            self.ui_q.put(("log", "error", "[hp] Kamera belum jalan - klik Mulai di panel dulu."))
            return self._phone_mic_muted
        if bool(cur.get("split_av")):
            if not self._phone_mic_muted:
                self._phone_generation = getattr(self, "_phone_generation", 0) + 1
                self._terminate_own_proc(self._phone_audio_proc)
                self._phone_audio_proc = None
                self._phone_mic_muted = True
                self.ui_q.put(("log", "info", "[hp] Mic dimatikan (proses mic aplikasi berhenti)."))
            else:
                scr = find_scrcpy_exe()
                if not scr:
                    self.ui_q.put(("phone_status", "err",
                                   "Scrcpy tidak ditemukan - klik Unduh Tools di panel"))
                    return self._phone_mic_muted
                args = build_scrcpy_args(
                    scr, cur.get("serial", ""), "Tanpa video", cur.get("facing", "Belakang"),
                    quality=cur.get("quality", "720p"), fps=cur.get("fps", "30"),
                    video_bitrate=cur.get("video_bitrate", "8M"),
                    audio_source=cur.get("audio_source", "Mic HP"),
                    audio_bitrate=cur.get("audio_bitrate", "128K"),
                    camera_id=cur.get("camera_id", "Otomatis"),
                    camera_ar=cur.get("camera_ar", "Otomatis"),
                    camera_zoom=cur.get("camera_zoom", "1.0"),
                    camera_torch=cur.get("camera_torch", "Mati"),
                    camera_high_speed=cur.get("camera_high_speed", "Mati"),
                    audio_codec=cur.get("audio_codec", "Otomatis"),
                    audio_buffer=cur.get("audio_buffer", "Otomatis"),
                    audio_playback=cur.get("audio_playback", "Ya"),
                    title="RTMPGEN Kamera HP Mic")
                proc = self._launch_phone_proc(args, "mic")
                if proc is None:
                    self.ui_q.put(("phone_status", "err",
                                   "Gagal menyalakan mic (lihat LOG)"))
                    return self._phone_mic_muted
                self._phone_audio_proc = proc
                self._phone_mic_muted = False
                self.ui_q.put(("log", "say", "[hp] Mic dinyalakan lagi."))
            return self._phone_mic_muted
        target = "Tanpa suara" if not self._phone_mic_muted \
            else cur.get("audio_source", "Mic HP")
        if self.restart_phone_video(audio_source_override=target):
            self._phone_mic_muted = not self._phone_mic_muted
        return self._phone_mic_muted

    def setup_obs_camera_brightness(self, level="Cerah"):
        """Thread: pasang filter koreksi warna (cerah) pada Window Capture kamera di OBS."""
        threading.Thread(target=self._obs_camera_worker, args=(level,),
                         daemon=True).start()

    def _obs_camera_worker(self, level="Cerah"):
        try:
            lines = setup_obs_camera_filter(level=level)
            for line in lines:
                self.ui_q.put(("log", "say" if line.endswith("OK") else "info", line))
            self.ui_q.put(("phone_status", "ok", "Filter kamera OBS (cerah) siap"))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[obs] filter kamera gagal: {exc}"))
            self.ui_q.put(("phone_status", "err", "Filter kamera OBS gagal - lihat LOG"))

    def setup_obs_mic_filters(self, sensitivity="Normal", use_gate=True,
                              gain_db=0.0, use_eq=True):
        """Thread: pasang rantai filter mic OBS untuk suara jernih tanpa suara luar."""
        threading.Thread(target=self._obs_filters_worker,
                         args=(sensitivity, use_gate, gain_db, use_eq),
                         daemon=True).start()

    def _obs_filters_worker(self, sensitivity="Normal", use_gate=True,
                            gain_db=0.0, use_eq=True):
        try:
            lines = setup_obs_mic_filters(sensitivity=sensitivity, use_gate=use_gate,
                                          gain_db=gain_db, use_eq=use_eq)
            for line in lines:
                self.ui_q.put(("log", "say" if line.endswith("OK") else "info", line))
            self.ui_q.put(("phone_status", "ok",
                           "Filter mic OBS siap (Noise Suppress > Gate > Compressor > Limiter)"))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[obs] setup filter mic gagal: {exc}"))
            self.ui_q.put(("phone_status", "err", "Filter mic OBS gagal - lihat LOG"))

    def _save_ai_server(self):
        """Simpan Server AI (URL 9router + key + model Agent) ke ai_server.json."""
        base = self.ai_base_var.get().strip()
        key = self.ai_key_var.get().strip()
        model = self.agent_var.get().strip() or AI_MODEL
        if not base:
            self.ai_status_var.set("URL AI tidak boleh kosong")
            return
        try:
            save_ai_file(base, key, model)
            apply_ai_settings(base, key, model)
        except Exception as exc:
            self.ai_status_var.set(f"Gagal simpan AI: {exc}")
            self.ui_q.put(("log", "error", f"[ai] gagal simpan server AI: {exc}"))
            return
        self.agent_var.set(model)
        self.ai_status_var.set(f"URL aktif: {base}" if key
                               else "tersimpan tanpa API key - AI nonaktif")
        self.ui_q.put(("log", "info",
                       f"[ai] Server AI disimpan: {base} (model {model}) "
                       f"-> {ai_config_path()}"))

    def _test_ai_server(self):
        """Tes endpoint 9router (GET /models) di thread terpisah."""
        base = self.ai_base_var.get().strip()
        key = self.ai_key_var.get().strip()
        if not base:
            self.ai_status_var.set("isi URL AI dulu")
            return
        self.ai_status_var.set("mengetes 9router ...")
        threading.Thread(target=self._test_ai_worker, args=(base, key),
                         daemon=True).start()

    def _test_ai_worker(self, base, key):
        try:
            req = urllib.request.Request(
                base.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {key}",
                         "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            count = len(data.get("data") or []) if isinstance(data, dict) else 0
            self.ui_q.put(("ai_status", "ok", f"Tes OK: {count} model di {base}"))
            self.ui_q.put(("log", "info", f"[ai] Tes 9router OK: {count} model ({base})"))
        except Exception as exc:
            self.ui_q.put(("ai_status", "err", f"Tes gagal: {exc}"))
            self.ui_q.put(("log", "error", f"[ai] Tes 9router gagal: {exc}"))

    def start_tiktok_login(self):
        """Tombol Login TikTok: buka browser login, tangkap cookies otomatis."""
        if self._rtmp_busy:
            self.ui_q.put(("log", "info", "[login] RTMP/login lain masih diproses."))
            return
        self._rtmp_busy = True
        self._update_live_toggle()
        self.login_btn.config(state="disabled")
        dlg = self._rtmp_menu
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.login_btn.config(state="disabled")
                    dlg._set_status("membuka browser login TikTok ...", "busy")
            except Exception:
                pass
        self.rtmp_status_var.set("membuka browser login TikTok ...")
        self.rtmp_status_label.configure(fg=MUTED)
        threading.Thread(target=self._tiktok_login_worker, daemon=True).start()

    def _tiktok_login_worker(self):
        """Buka Chrome/Edge profil khusus ke halaman login TikTok, tunggu
        sessionid/sid_tt lewat CDP, lalu simpan sebagai cookies.txt PC."""
        proc = None
        port = None
        try:
            exe = _find_chromium_browser()
            if not exe:
                raise RuntimeError("browser Edge/Chrome tidak ditemukan untuk login TikTok")
            if rtmpgen is None:
                raise RuntimeError("modul generate_rtmp.py tidak termuat")
            try:
                from websockets.sync.client import connect as ws_connect
            except Exception as exc:
                raise RuntimeError(f"websockets sync tidak tersedia: {exc}")
            port = _free_local_port()
            profile = os.path.join(tempfile.gettempdir(), "rtmpgen-tiktok-login")
            os.makedirs(profile, exist_ok=True)
            self.ui_q.put(("log", "info",
                           "[login] membuka browser login TikTok - silakan login di jendela browser ..."))
            proc = subprocess.Popen(
                [exe, f"--remote-debugging-port={port}",
                 "--remote-debugging-address=127.0.0.1",
                 f"--user-data-dir={profile}", "--no-first-run",
                 "--no-default-browser-check", "--start-maximized",
                 TIKTOK_LOGIN_URL],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            self._login_proc = proc
            self._login_port = port
            ws_url = None
            deadline = time.time() + 60
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/json/list", timeout=3) as resp:
                        targets = json.loads(resp.read().decode("utf-8", "replace"))
                    for target in targets or []:
                        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                            ws_url = target["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
                except Exception:
                    pass
                time.sleep(1)
            if not ws_url:
                raise RuntimeError("gagal terhubung ke browser (CDP tidak merespons)")

            cookies_str = ""
            closed_by_user = False
            deadline = time.time() + LOGIN_TIMEOUT_SEC
            call_id = 0
            try:
                with ws_connect(ws_url, max_size=16 * 1024 * 1024) as ws:
                    def call(method):
                        nonlocal call_id
                        call_id += 1
                        my_id = call_id
                        ws.send(json.dumps({"id": my_id, "method": method}))
                        while True:
                            msg = json.loads(ws.recv())
                            if msg.get("id") == my_id:
                                return msg.get("result") or {}

                    try:
                        call("Network.enable")
                    except Exception:
                        pass
                    while time.time() < deadline:
                        try:
                            result = call("Network.getAllCookies")
                            jar_cookies = result.get("cookies")
                            if jar_cookies is None:
                                jar_cookies = (call("Storage.getCookies") or {}).get("cookies") or []
                        except Exception:
                            closed_by_user = True
                            break
                        jar = {}
                        for cookie in jar_cookies or []:
                            domain = str(cookie.get("domain") or "")
                            if "tiktok.com" in domain and cookie.get("name"):
                                jar[str(cookie["name"])] = str(cookie.get("value") or "")
                        if any(jar.get(name) for name in ("sessionid", "sessionid_ss", "sid_tt")):
                            cookies_str = "; ".join(f"{name}={value}" for name, value in jar.items())
                            break
                        time.sleep(2)
            except Exception as exc:
                if not cookies_str:
                    raise RuntimeError(f"CDP terputus: {exc}")

            if not cookies_str:
                if closed_by_user:
                    self.ui_q.put(("log", "info",
                                   "[login] Browser ditutup - login dibatalkan. "
                                   "Cookie lama tidak diubah."))
                    self.ui_q.put(("login_done", "err", "Login TikTok dibatalkan"))
                else:
                    wait = (f"{LOGIN_TIMEOUT_SEC // 60} menit" if LOGIN_TIMEOUT_SEC >= 60
                            else f"{LOGIN_TIMEOUT_SEC} detik")
                    self.ui_q.put(("log", "error",
                                   f"[login] Waktu tunggu login habis ({wait}). Coba lagi."))
                    self.ui_q.put(("login_done", "err", "Login TikTok timeout"))
                return

            self.ui_q.put(("log", "info",
                           "[login] Session TikTok terdeteksi, memvalidasi cookies ..."))
            path = rtmp_file("cookies.txt")
            try:
                fresh = rtmpgen.renew_cookies(cookies_str, path, False)
            except Exception as exc:
                raise RuntimeError(f"cookies dari browser belum valid: {exc}")
            final_cookies = fresh or cookies_str
            os.makedirs(rtmp_pc_dir(), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(final_cookies)
            cfg = rtmp_load_cfg()
            cfg["cookies"] = "cookies.txt"
            rtmp_save_cfg_file(cfg)
            self.ui_q.put(("log", "say",
                           f"[login] Login TikTok OK - cookies tersimpan ke {path} "
                           f"({len(final_cookies)} char)."))
            self.ui_q.put(("login_done", "ok",
                           f"Login TikTok OK ({len(final_cookies)} char)"))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[login] Login TikTok gagal: {exc}"))
            self.ui_q.put(("login_done", "err", "Login TikTok gagal"))
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            _kill_login_browser(port)
            self._login_proc = None
            self._login_port = None

    def _rtmp_live_start_worker(self):
        done_tag = ""
        try:
            self.ui_q.put(("log", "info", "[rtmp] membaca config.json PC ..."))
            if rtmpgen is None:
                raise RuntimeError("modul generate_rtmp.py tidak termuat")
            cfg, _cookies_path, cookies = rtmp_load_cookies_fresh()
            output_path = rtmp_file(cfg.get("output", "last_stream.json"))
            gen_args = types.SimpleNamespace(
                server=None,
                region=str(cfg.get("region", "")),
                title=str(cfg.get("title", "")),
                topic=str(cfg.get("topic", "chat_interview")),
                hashtag=None,
                game_tag=str(cfg.get("game_tag", "0")),
                replay=bool(cfg.get("replay")),
                close_room=bool(cfg.get("close_room")),
                mature=bool(cfg.get("mature")),
            )
            self.ui_q.put(("log", "info", "[rtmp] generate stream key di PC ..."))
            result = rtmpgen.create_stream(gen_args, cookies, False)
            if not result.get("streamKey") or not result.get("fullRtmpUrl"):
                raise RuntimeError("hasil generate tidak berisi streamKey/fullRtmpUrl")
            try:
                os.makedirs(rtmp_pc_dir(), exist_ok=True)
                with open(output_path, "w", encoding="utf-8") as fh:
                    json.dump(result, fh, indent=2, ensure_ascii=False)
            except Exception as exc:
                self.ui_q.put(("log", "info", f"[rtmp] gagal simpan hasil: {exc}"))
            url = str(result.get("fullRtmpUrl") or "")
            self.ui_q.put(("rtmp_url", url, ""))
            if set_clipboard_text(url):
                self.ui_q.put(("clipboard", "", "[rtmp] URL lengkap sudah disalin ke clipboard."))
            else:
                self.ui_q.put(("clipboard", url,
                               "[rtmp] clip.exe gagal; URL disalin lewat clipboard aplikasi."))
            self.ui_q.put(("log", "say", f"[rtmp] SERVER: {result.get('baseUrl', '')}"))
            self.ui_q.put(("log", "info",
                           "[rtmp] Tempel URL lengkap di OBS -> Settings -> Stream -> Server; "
                           "Stream Key KOSONGKAN."))
            if result.get("shareUrl"):
                self.ui_q.put(("log", "info", f"[rtmp] Share: {result['shareUrl']}"))
            done_tag = "ok"
            self.ui_q.put(("rtmp_status", "ok", "RTMP siap - URL disalin ke clipboard"))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[rtmp] Generate RTMP gagal: {exc}"))
            self.ui_q.put(("rtmp_status", "err", "Gagal generate RTMP"))
        finally:
            self.ui_q.put(("rtmp_done", done_tag, ""))

    def _rtmp_live_end_worker(self):
        done_tag = ""
        try:
            try:
                chk = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH"],
                    capture_output=True, text=True, timeout=10, **_hidden_kwargs(),
                )
                if "obs64.exe" in (chk.stdout or "").lower():
                    self.ui_q.put(("log", "info",
                                   "[rtmp] OBS masih terbuka - pastikan sudah Stop Streaming."))
            except Exception:
                pass
            last = None
            last_path = rtmp_file("last_stream.json")
            try:
                with open(last_path, encoding="utf-8") as fh:
                    last = json.load(fh)
            except Exception:
                last = None
            url = str((last or {}).get("fullRtmpUrl") or "")
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg and url:
                self.ui_q.put(("log", "info", "[rtmp] mengirim unpublish RTMP ..."))
                cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                       "-i", "color=c=black:size=360x640:rate=15", "-c:v", "libx264",
                       "-preset", "ultrafast", "-b:v", "300k", "-pix_fmt", "yuv420p",
                       "-g", "15", "-an", "-t", "2", "-f", "flv", url]
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                                       **_hidden_kwargs())
                    if r.returncode == 0:
                        self.ui_q.put(("log", "info", "[rtmp] Unpublish RTMP OK."))
                    else:
                        self.ui_q.put(("log", "info",
                                       f"[rtmp] Unpublish RTMP ditolak server (exit {r.returncode}), "
                                       "lanjut finish API."))
                except subprocess.TimeoutExpired:
                    self.ui_q.put(("log", "info", "[rtmp] Unpublish RTMP timeout, lanjut finish API."))
            self.ui_q.put(("log", "info", "[rtmp] menutup room di TikTok lewat API ..."))
            finish_ok = False
            if rtmpgen is None:
                self.ui_q.put(("log", "info",
                               "[rtmp] modul generate_rtmp tidak termuat, finish API dilewati."))
            else:
                cookies = None
                try:
                    _cfg, _path, cookies = rtmp_load_cookies_fresh()
                except Exception as exc:
                    self.ui_q.put(("log", "info",
                                   f"[rtmp] renew cookies gagal ({exc}), pakai cookies lama."))
                    try:
                        cookies = rtmpgen.load_cookies(
                            rtmp_file(rtmp_load_cfg().get("cookies", "cookies.txt")))
                    except Exception:
                        cookies = None
                if cookies:
                    room_id = ""
                    match = re.search(r"/share/live/(\d+)", (last or {}).get("shareUrl") or "")
                    if match:
                        room_id = match.group(1)
                    try:
                        finish_ok = bool(rtmpgen.end_stream(cookies, False, room_id or None))
                    except Exception as exc:
                        self.ui_q.put(("log", "info", f"[rtmp] finish API error: {exc}"))
                    self.ui_q.put(("log", "info",
                                   f"[rtmp] finish room: {'OK' if finish_ok else 'GAGAL'}"))
                else:
                    self.ui_q.put(("log", "info", "[rtmp] cookies tidak tersedia, finish dilewati."))
            stamp = time.strftime("%Y%m%d-%H%M%S")
            try:
                if os.path.isfile(last_path):
                    os.replace(last_path, rtmp_file(f"old-last_stream.json.{stamp}"))
            except Exception:
                pass
            set_clipboard_text("")
            self.ui_q.put(("clipboard", "", "[rtmp] Key lama dinonaktifkan dan clipboard dikosongkan."))
            self.ui_q.put(("log", "info", "[rtmp] Ingat: kosongkan juga Server/Stream Key di OBS."))
            done_tag = "off"
            self.ui_q.put(("rtmp_status", "ok" if finish_ok else "err",
                           "Live berakhir - key lama nonaktif" if finish_ok
                           else "End live selesai dengan peringatan"))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[rtmp] End Live gagal: {exc}"))
            self.ui_q.put(("rtmp_status", "err", "Gagal end live"))
        finally:
            self.ui_q.put(("rtmp_done", done_tag, ""))

    def on_close(self):
        self.stop()
        try:
            self.stop_phone_media()
        except Exception:
            pass
        self.video.stop()
        self.root.destroy()

    # ---------- worker ----------
    def _run(self, user):
        old_stdout = sys.stdout
        sys.stdout = QueueWriter(self.ui_q)
        try:
            asyncio.run(self._session(user))
        except Exception as exc:
            self.ui_q.put(("log", "error", f"[error] {exc}"))
        finally:
            sys.stdout = old_stdout
            self.ui_q.put(("stop", "", ""))

    async def _session(self, username):
        persona = core.Persona()

        memory_file = os.path.join(tempfile.gettempdir(), "peyx_tts_seen.json")
        keep_for = max(86400, core.WELCOME_WINDOW)  # 24 jam: untuk "welcome back"
        comment_ttl = 900  # 15 menit: komentar sama (user+teks) tidak dibaca ulang
        now = time.time()
        try:
            with open(memory_file, encoding="utf-8") as fh:
                recent = {tuple(k.split("\x1f")): v for k, v in json.load(fh).items()
                          if now - v < keep_for}
        except Exception:
            recent = {}

        def remember(key):
            stamp = time.time()
            recent[key] = stamp
            # Simpan join (24 jam) + komentar yang belum kedaluwarsa (15 menit),
            # supaya replay saat reconnect / restart app tidak membacakan komentar lama.
            try:
                if len(recent) > 800:
                    for old in [k for k, v in recent.items()
                                if k and k[0] == "comment" and stamp - v >= comment_ttl]:
                        recent.pop(old, None)
                persistent = {
                    k: v for k, v in recent.items()
                    if k and (k[0] == "join" or (k[0] == "comment" and stamp - v < comment_ttl))
                }
                with open(memory_file, "w", encoding="utf-8") as fh:
                    json.dump({"\x1f".join(k): v for k, v in persistent.items()}, fh)
            except Exception:
                pass

        like_scores = {}
        gift_scores = {}
        gift_top = []
        like_top = []

        q = core.TTSQueue()
        self.tts_queue = q
        self.session_loop = asyncio.get_running_loop()
        tts_task = asyncio.create_task(core.speaker(q))
        idle_task = asyncio.create_task(core.idle_talker(q, persona))
        client = TikTokLiveClient(unique_id=username)

        # status sambungan dipakai watchdog + loop reconnect
        state = {"connected": False, "ever_connected": False,
                 "last_packet": time.monotonic()}

        @client.on(ConnectEvent)
        async def on_connect(_: ConnectEvent) -> None:
            state["connected"] = True
            state["ever_connected"] = True
            state["last_packet"] = time.monotonic()
            self.ui_q.put(("signal", "#22c55e", "LIVE ONLINE - tersambung"))
            self.ui_q.put(("status", "", f"Tersambung ke LIVE @{username}"))
            start = await asyncio.to_thread(get_live_start_epoch, username)
            self.ui_q.put(("live_start", str(start or int(time.time())), ""))
            try:
                stats = await asyncio.to_thread(fetch_live_stats, username)
                if stats:
                    self.ui_q.put(("viewers", "",
                        f"Nonton: {stats['current']} | Total masuk: {stats['total']}"))
            except Exception:
                pass

        @client.on(DisconnectEvent)
        async def on_disconnect(_: DisconnectEvent) -> None:
            state["connected"] = False
            self.ui_q.put(("signal", "#ef4444", "TERPUTUS - menyambung ulang..."))
            self.ui_q.put(("status", "", "Terputus dari LIVE, menyambung ulang..."))

        @client.on(JoinEvent)
        async def on_join(event: JoinEvent) -> None:
            if not core.WELCOME:
                return
            n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
            uid = getattr(event.user, "unique_id", n)
            key = ("join", uid)
            last = recent.get(key, 0)
            if time.time() - last < 60:
                self.ui_q.put(("log", "info", f"[lewat] {n}: baru saja disapa"))
                return  # baru saja disapa, jangan ulang
            remember(key)
            if last:
                self.ui_q.put(("log", "say", f"[kembali] {n}"))
                await q.put((persona.returning(n), "join"), high=True)
            else:
                self.ui_q.put(("log", "say", f"[join] {n}"))
                await q.put((persona.welcome(n), "join"), high=True)

        @client.on(FollowEvent)
        async def on_follow(event: FollowEvent) -> None:
            if not core.FOLLOW:
                return
            n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
            self.ui_q.put(("chat", "follow", f"+ {n} follow"))
            self.ui_q.put(("alert", "", f"{n} follow!"))
            await q.put((persona.follow(n), "follow"), high=True)

        @client.on(GiftEvent)
        async def on_gift(event: GiftEvent) -> None:
            if not core.GIFT:
                return
            n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
            g = getattr(getattr(event, "gift", None), "name", None)
            if g and not getattr(event, "streaking", False):
                self.ui_q.put(("chat", "gift", f"* {n} kirim {g}"))
                self.ui_q.put(("alert", "", f"{n} kirim {g}!"))
                diamonds = int(getattr(event, "diamond_count", 0) or
                               getattr(getattr(event, "gift", None), "diamond_count", 0) or 0)
                diamonds = max(diamonds, 1) * int(getattr(event, "repeat_count", 1) or 1)
                gift_scores[n] = gift_scores.get(n, 0) + diamonds
                best_gift = sorted(gift_scores.items(), key=lambda kv: -kv[1])[:3]
                gift_top = [{"rank": i + 1, "name": k, "score": v}
                            for i, (k, v) in enumerate(best_gift)]
                self.ui_q.put(("leaders", "gift", "Top Gift: " + " · ".join(
                    f"{x['rank']}. {x['name']} {x['score']}" for x in gift_top)))
                await q.put((persona.gift(n, g), "gift"), high=True)

        @client.on(ShareEvent)
        async def on_share(event: ShareEvent) -> None:
            n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
            self.ui_q.put(("chat", "share", f">> {n} share live"))
            await q.put((persona.share(n), "share"), high=True)

        @client.on(RoomUserSeqEvent)
        async def on_viewers(event: RoomUserSeqEvent) -> None:
            nonlocal gift_top
            # total = penonton saat ini, total_user = kumulatif yang pernah masuk
            current = getattr(event, "total", 0)
            cumulative = getattr(event, "total_user", 0)
            self.ui_q.put(("log", "info",
                f"[seq] total={current} total_user={cumulative} "
                f"popularity={getattr(event, 'popularity', 0)} anonymous={getattr(event, 'anonymous', 0)}"))
            self.ui_q.put(("viewers", "", f"Nonton: {current} | Total masuk: {cumulative}"))


        @client.on(LikeEvent)
        async def on_like(event: LikeEvent) -> None:
            nonlocal like_top
            count = int(getattr(event, "count", 1) or 1)
            u = getattr(event, "user", None)
            nm = getattr(u, "nickname", None) or getattr(u, "unique_id", "") if u else ""
            self.ui_q.put(("chat", "like", f"<3 {nm} +{count} like" if nm else f"<3 +{count} like"))
            if nm:
                like_scores[nm] = like_scores.get(nm, 0) + count
                best = sorted(like_scores.items(), key=lambda kv: -kv[1])[:3]
                self.ui_q.put(("leaders", "like", "Top Like: " + " · ".join(
                    f"{i + 1}. {k} {v}" for i, (k, v) in enumerate(best))))
                like_top = [{"name": k, "score": v} for k, v in best]
            line = persona.like(count, nm or "kak")
            if line:
                await q.put((line, "like"), high=True)

        @client.on(CommentEvent)
        async def on_comment(event: CommentEvent) -> None:
            global GAME_OVERRIDE
            try:
                n = getattr(event.user, "nickname", None) or getattr(event.user, "unique_id", "kak")
                uid = str(getattr(event.user, "unique_id", n) or n)
                raw = str(getattr(event, "content", None) or getattr(event, "comment", "") or "")
                t = core.clean_text(raw)
                if not t:
                    # komentar tanpa teks bersih (mis. hanya emoji/tautan) tetap ditampilkan
                    if raw.strip():
                        self.ui_q.put(("chat", "comment", f"{n}: {raw.strip()}"))
                    return
                key = ("comment", uid, t.lower())
                if time.time() - recent.get(key, 0) < comment_ttl:
                    self.ui_q.put(("log", "info", f"[lewat] {n}: komentar sudah dibaca"))
                    return
                remember(key)
                if self.host_user and uid.lower() == self.host_user:
                    # balasan manual host (diketik dari HP / LIVE Studio) -> dibacakan
                    self.ui_q.put(("chat", "host", f"(kamu) {t}"))
                    await q.put((t, "host"), high=True)
                    return
                # Tampilkan dan bacakan dulu: jangan biarkan terjemahan/AI menahan komentar.
                self.ui_q.put(("chat", "comment", f"{n}: {t}"))
                await q.put((f"{n}: {t}", "komen"), high=True)
                text_for_ai = t
                if needs_translation(t):
                    tr = await asyncio.to_thread(translate_to_id, t, self.agent_model)
                    if tr:
                        self.ui_q.put(("chat", "system", f"(terjemahan) {n}: {tr}"))
                        text_for_ai = tr
                if not self.ai_auto:
                    return
                if core.is_question(text_for_ai):
                    self.ui_q.put(("chat", "question", f"? {n}: {text_for_ai}"))
                    return
                GAME_OVERRIDE = "" if self.game_choice == "Auto" else self.game_choice
                answer = await asyncio.to_thread(ai_answer, text_for_ai, n, self.agent_model)
                if answer:
                    await q.put((answer, "ai"))
            except Exception as exc:
                self.ui_q.put(("log", "error", f"[komentar gagal] {exc}"))

        @client.on(WebsocketResponseEvent)
        async def on_packet(_: WebsocketResponseEvent) -> None:
            # Tandai bahwa socket masih hidup (dipakai watchdog).
            state["last_packet"] = time.monotonic()

        async def viewer_stats_loop():
            """Polling jumlah & total penonton dari API web TikTok.

            RoomUserSeqEvent jarang dikirim TikTok lewat websocket, jadi angka
            penonton diambil berkala (awal ~langsung, lalu tiap 10 detik).
            """
            last_text = None
            while not self.stop_event.is_set():
                try:
                    stats = await asyncio.to_thread(fetch_live_stats, username)
                except Exception:
                    stats = None
                if stats and not self.stop_event.is_set():
                    text = f"Nonton: {stats['current']} | Total masuk: {stats['total']}"
                    if text != last_text:
                        last_text = text
                        self.ui_q.put(("viewers", "", text))
                elif not stats and last_text is not None and not self.stop_event.is_set():
                    last_text = None
                    self.ui_q.put(("viewers", "", ""))
                for _ in range(20):  # ~10 detik, tetap cepat berhenti
                    if self.stop_event.is_set():
                        break
                    await asyncio.sleep(0.5)

        async def watchdog():
            idle_limit = 120  # detik tanpa satu pun paket dari TikTok -> anggap sambungan mati
            while not self.stop_event.is_set():
                await asyncio.sleep(0.5)
                if not state["connected"]:
                    continue
                transport_down = not getattr(client, "connected", True)
                idle_for = time.monotonic() - state["last_packet"]
                if transport_down or idle_for > idle_limit:
                    why = ("koneksi transport putus" if transport_down
                           else f"tidak ada data dari TikTok {int(idle_for)} detik")
                    self.ui_q.put(("log", "info", f"[watchdog] {why}, menyambung ulang..."))
                    state["connected"] = False
                    state["last_packet"] = time.monotonic()
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
            # Tombol Berhenti ditekan: putus berulang supaya connect() yang
            # sedang berjalan (fetch room / handshake) ikut berhenti.
            while True:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                await asyncio.sleep(0.5)

        watch_task = asyncio.create_task(watchdog())
        stats_task = asyncio.create_task(viewer_stats_loop())
        try:
            # Selalu sambung ulang: termasuk saat connect() selesai dengan normal
            # (TikTok menutup websocket / live jeda sebentar / live dimulai lagi).
            delay = 5
            failures = 0
            while not self.stop_event.is_set():
                state["connected"] = False
                state["ever_connected"] = False
                state["last_packet"] = time.monotonic()
                try:
                    if failures == 0:
                        self.ui_q.put(("signal", "#eab308", "menyambung..."))
                        self.ui_q.put(("status", "", f"Menyambung ke LIVE @{username} ..."))
                    else:
                        self.ui_q.put(("signal", "#eab308", "menyambung ulang..."))
                    await client.connect()
                    if self.stop_event.is_set():
                        break
                    # connect() selesai tanpa error = websocket ditutup TikTok
                    self.ui_q.put(("log", "info", "[koneksi] sambungan ditutup, menyambung ulang..."))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failures += 1
                    short = (str(exc).splitlines()[0] if str(exc) else type(exc).__name__)[:200]
                    if failures == 1 or failures % 5 == 0:
                        self.ui_q.put(("log", "info",
                                       f"[retry {failures}] gagal tersambung ({short})"))
                    self.ui_q.put(("signal", "#eab308", "menyambung ulang..."))
                    self.ui_q.put(("status", "", "Gagal tersambung, mencoba lagi..."))
                finally:
                    state["connected"] = False
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                if self.stop_event.is_set():
                    break
                if state["ever_connected"]:
                    failures = 0
                    delay = 5
                    wait = 3
                else:
                    wait = delay
                    delay = min(delay * 2, 30)
                end = time.monotonic() + wait
                while not self.stop_event.is_set() and time.monotonic() < end:
                    await asyncio.sleep(0.25)
        finally:
            for task in (tts_task, idle_task, watch_task, stats_task):
                task.cancel()


class RtmpMenu(tk.Toplevel):
    """Menu RTMP: pengaturan generator RTMP di PC (pengganti menu CLI `rtmpgen`).

    Server & proses generate berjalan lokal di PC (generate_rtmp.py); jendela
    ini membaca/menulis config.json di folder rtmp-pc tanpa lewat STB.
    """

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("Menu RTMP - RTMP Generator (PC)")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(650, sw - 50), min(700, sh - 90)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(12, (sh - h) // 2)}")
        self.minsize(560, 580)
        self.configure(bg=BG)
        set_dark_titlebar(self)
        apply_app_icon(self)
        self.q = queue.Queue()
        self.cfg = dict(RTMP_DEFAULT_CFG)
        self.cookie_files = []
        self.games = []            # [(gid, name), ...] dari internet (menu.fetch_games)
        self.game_choices = []     # [(gid, label), ...] seluruh pilihan dropdown
        self.game_visible = []     # [(gid, label), ...] yang sedang tampil (hasil saringan)
        self._games_loading = False
        self.loading = True
        self._closing = False
        self._build()
        self.app._rtmp_menu = self
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(80, self._pump)
        self.after(30, self._load_state)

    def _build(self):
        frm = tk.Frame(self, bg=BG)
        frm.pack(fill="both", expand=True, padx=12, pady=8)

        head = tk.Frame(frm, bg=BG)
        head.pack(fill="x", pady=(0, 2))
        tk.Label(head, text="Menu RTMP", bg=BG, fg=FG,
                 font=("Segoe UI", 14, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="memuat konfigurasi ...")
        self.status_label = tk.Label(head, textvariable=self.status_var, bg=BG,
                                     fg=MUTED, font=("Segoe UI", 8), anchor="e")
        self.status_label.pack(side="right")
        tk.Label(frm, text="Generator RTMP berjalan di PC ini (tanpa STB) - config di folder rtmp-pc.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w").pack(fill="x")

        card = tk.Frame(frm, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="x", pady=(6, 4))
        body = tk.Frame(card, bg=CARD)
        body.pack(fill="x", padx=12, pady=8)
        body.columnconfigure(1, weight=1)

        def lbl(row, text):
            tk.Label(body, text=text, bg=CARD, fg=MUTED, font=("Segoe UI", 8),
                     anchor="w").grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)

        lbl(0, "Judul")
        self.title_var = tk.StringVar(value="")
        title_entry = ttk.Entry(body, textvariable=self.title_var)
        title_entry.grid(row=0, column=1, sticky="ew", pady=2)
        title_entry.bind("<Return>", lambda _e: self._save_title())
        ttk.Button(body, text="Simpan", style="Small.TButton",
                   command=self._save_title).grid(row=0, column=2, padx=(6, 0), pady=2)

        lbl(1, "Region")
        self.region_var = tk.StringVar()
        self.region_box = ttk.Combobox(
            body, state="readonly", textvariable=self.region_var,
            values=["Auto (kosong)"] + RTMP_REGIONS[1:])
        self.region_box.grid(row=1, column=1, sticky="ew", pady=2)
        self.region_box.bind("<<ComboboxSelected>>", self._on_region)
        self.region_hint = tk.Label(body, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 8))
        self.region_hint.grid(row=1, column=2, sticky="w", padx=(6, 0))

        lbl(2, "Topik")
        self.topic_var = tk.StringVar()
        self.topic_box = ttk.Combobox(
            body, state="readonly", textvariable=self.topic_var, values=RTMP_TOPICS)
        self.topic_box.grid(row=2, column=1, sticky="ew", pady=2)
        self.topic_box.bind("<<ComboboxSelected>>", self._on_topic)

        lbl(3, "Cari game")
        self.game_search_var = tk.StringVar()
        self.game_search_entry = ttk.Entry(body, textvariable=self.game_search_var)
        self.game_search_entry.grid(row=3, column=1, sticky="ew", pady=2)
        self.game_search_entry.bind("<KeyRelease>", lambda _e: self._on_game_search())
        self.game_search_entry.bind("<Return>", lambda _e: self._pick_first_game())
        search_side = tk.Frame(body, bg=CARD)
        search_side.grid(row=3, column=2, sticky="w", padx=(6, 0), pady=2)
        self.game_search_hint = tk.StringVar(value="")
        tk.Label(search_side, textvariable=self.game_search_hint, bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left")
        ttk.Button(search_side, text="\u00d7", style="Small.TButton",
                   command=self._clear_game_search).pack(side="left", padx=(4, 0))

        lbl(4, "Game")
        self.game_var = tk.StringVar()
        self.game_box = ttk.Combobox(body, state="readonly",
                                     textvariable=self.game_var, values=[])
        self.game_box.grid(row=4, column=1, sticky="ew", pady=2)
        self.game_box.bind("<<ComboboxSelected>>", self._on_game)
        self.game_reload_btn = ttk.Button(
            body, text="\u21bb Muat game", style="Small.TButton",
            command=lambda: self._load_games(force=True))
        self.game_reload_btn.grid(row=4, column=2, sticky="w", padx=(6, 0), pady=2)

        flags = tk.Frame(body, bg=CARD)
        flags.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 2))
        self.replay_var = tk.BooleanVar(value=False)
        self.close_var = tk.BooleanVar(value=True)
        self.mature_var = tk.BooleanVar(value=False)
        for text, var, key in (
            ("Replay", self.replay_var, "replay"),
            ("Close room", self.close_var, "close_room"),
            ("Age restricted", self.mature_var, "mature"),
        ):
            ttk.Checkbutton(flags, text=text, variable=var,
                            command=lambda k=key, v=var: self._save_flag(k, v.get())
                            ).pack(side="left", padx=(0, 12))

        lbl(6, "Cookies")
        self.cookie_var = tk.StringVar()
        self.cookie_box = ttk.Combobox(body, state="readonly",
                                       textvariable=self.cookie_var, values=[])
        self.cookie_box.grid(row=6, column=1, sticky="ew", pady=2)
        self.cookie_box.bind("<<ComboboxSelected>>", self._on_cookie)
        self.cookie_status_var = tk.StringVar(value="")
        self.cookie_status_label = tk.Label(
            body, textvariable=self.cookie_status_var, bg=CARD, fg=MUTED,
            font=("Segoe UI", 8), anchor="w", justify="left")
        self.cookie_status_label.grid(row=7, column=1, columnspan=2, sticky="w")

        lbl(8, "Cookie baru")
        self.cookie_text_var = tk.StringVar()
        self.cookie_entry = ttk.Entry(body, textvariable=self.cookie_text_var)
        self.cookie_entry.grid(row=8, column=1, sticky="ew", pady=2)
        cbtns = tk.Frame(body, bg=CARD)
        cbtns.grid(row=8, column=2, sticky="w", padx=(6, 0), pady=2)
        ttk.Button(cbtns, text="Paste", style="Small.TButton",
                   command=self._paste_cookie).pack(side="left")
        ttk.Button(cbtns, text="Simpan", style="Small.TButton",
                   command=self._save_cookie_text).pack(side="left", padx=(4, 0))
        self.login_btn = ttk.Button(cbtns, text="Login TikTok", style="Small.TButton",
                                    command=self._login_tiktok)
        self.login_btn.pack(side="left", padx=(4, 0))

        lbl(9, "Output")
        self.output_var = tk.StringVar()
        out_entry = ttk.Entry(body, textvariable=self.output_var)
        out_entry.grid(row=9, column=1, sticky="ew", pady=2)
        out_entry.bind("<Return>", lambda _e: self._save_output())
        ttk.Button(body, text="Simpan", style="Small.TButton",
                   command=self._save_output).grid(row=9, column=2, padx=(6, 0), pady=2)

        acts = tk.Frame(frm, bg=BG)
        acts.pack(fill="x", pady=(2, 4))
        self.live_toggle_btn = ttk.Button(acts, text="\u25b6 LIVE", style="Accent.TButton",
                                          command=self._toggle_live)
        self.live_toggle_btn.pack(side="left")
        ttk.Button(acts, text="Kamera HP", style="Small.TButton",
                   command=self.app.open_phone_media).pack(side="left", padx=(6, 0))
        self.test_btn = ttk.Button(acts, text="Tes koneksi", style="Small.TButton",
                                   command=self._test_conn)
        self.test_btn.pack(side="left", padx=(6, 0))
        self.reset_btn = ttk.Button(acts, text="\u21ba Reset default", style="Small.TButton",
                                    command=self._reset_default)
        self.reset_btn.pack(side="left", padx=(6, 0))
        ttk.Button(acts, text="Tutup", style="Small.TButton",
                   command=self._close).pack(side="right")

        hasil_row = tk.Frame(frm, bg=BG)
        hasil_row.pack(fill="x", pady=(0, 4))
        tk.Label(hasil_row, text="Hasil RTMP", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        tk.Entry(hasil_row, textvariable=self.app.rtmp_url_var,
                 state="readonly", bg=FIELD, fg=FG, insertbackground=FG,
                 readonlybackground=FIELD, relief="flat", highlightthickness=0).pack(
                     side="left", fill="x", expand=True, padx=(8, 6))
        ttk.Button(hasil_row, text="Salin", style="Small.TButton",
                   command=self._copy_rtmp_url).pack(side="left")

        log_card = tk.Frame(frm, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        log_card.pack(fill="both", expand=True)
        linner = tk.Frame(log_card, bg=CARD)
        linner.pack(fill="both", expand=True, padx=10, pady=6)
        tk.Label(linner, text="HASIL / OUTPUT PC", bg=CARD, fg=MUTED,
                 font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        box = tk.Frame(linner, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True, pady=(4, 0))
        self.out = tk.Text(
            box, height=8, font=MONO_FONT, bg=PANEL, fg=FG, insertbackground=FG,
            relief="flat", borderwidth=0, padx=8, pady=6, wrap="word",
            state="disabled", selectbackground="#2a3142", selectforeground="#ffffff",
        )
        sb = tk.Scrollbar(box, command=self.out.yview, width=10, bg="#1b2029",
                          troughcolor=PANEL, activebackground="#3a4356",
                          highlightthickness=0, bd=0, relief="flat")
        self.out.configure(yscrollcommand=sb.set)
        self.out.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.out.tag_configure("say", foreground="#7ee787")
        self.out.tag_configure("err", foreground="#ff6b6b")
        self.out.tag_configure("info", foreground=MUTED)

    # ---------- thread -> UI ----------
    def _spawn(self, work, done):
        def runner():
            try:
                res = work()
            except Exception as exc:
                res = exc
            self.q.put((done, res))
        threading.Thread(target=runner, daemon=True).start()

    def _pump(self):
        if self._closing:
            return
        try:
            while True:
                done, res = self.q.get_nowait()
                try:
                    done(res)
                except Exception as exc:
                    self._log(f"[ui] {exc}", "err")
        except queue.Empty:
            pass
        finally:
            if not self._closing:
                self.after(100, self._pump)

    def _log(self, text, tag="info"):
        try:
            self.out.configure(state="normal")
            self.out.insert("end", str(text).rstrip() + "\n", tag)
            self.out.see("end")
            self.out.configure(state="disabled")
        except Exception:
            pass

    def _set_status(self, text, kind="ok"):
        self.status_var.set(text)
        self.status_label.configure(
            fg={"ok": "#7ee787", "err": "#ff6b6b", "busy": MUTED}.get(kind, MUTED))

    # ---------- state ----------
    def _load_state(self):
        self._set_status("memuat konfigurasi PC ...", "busy")
        self._spawn(rtmp_get_state, self._on_state)

    def _on_state(self, res):
        if isinstance(res, Exception):
            self._set_status("gagal membaca config PC", "err")
            self._log(f"[rtmp] gagal memuat config: {res}", "err")
            return
        self._apply_state(res)
        self._set_status("config PC termuat", "ok")
        self._load_games()

    def _apply_state(self, state):
        self.loading = True
        try:
            cfg = dict(RTMP_DEFAULT_CFG)
            cfg.update(state.get("cfg") or {})
            self.cfg = cfg
            files = list(state.get("files") or self.cookie_files or [])
            self.cookie_files = files
            self.title_var.set(str(cfg.get("title", "")))
            region = str(cfg.get("region", ""))
            region = region if region in RTMP_REGIONS else ""
            self.region_box.current(RTMP_REGIONS.index(region))
            self.region_hint.configure(text="Auto" if region == "" else region)
            self.replay_var.set(bool(cfg.get("replay")))
            self.close_var.set(bool(cfg.get("close_room")))
            self.mature_var.set(bool(cfg.get("mature")))
            topic = str(cfg.get("topic", ""))
            if topic in RTMP_TOPICS:
                self.topic_box.current(RTMP_TOPICS.index(topic))
            else:
                self.topic_var.set(topic)
            self._render_games(str(cfg.get("game_tag", "0")))
            cur = str(cfg.get("cookies", "cookies.txt"))
            show = list(files)
            if cur and cur not in show:
                show.append(cur)
            self.cookie_box["values"] = tuple(show)
            if cur in show:
                self.cookie_box.current(show.index(cur))
            status = str(state.get("cookie_status", ""))
            self.cookie_status_var.set("Cookies: " + (status or "-"))
            self.cookie_status_label.configure(
                fg="#7ee787" if status.startswith("OK") else "#ffb347")
            self.output_var.set(str(cfg.get("output", "last_stream.json")))
        finally:
            self.loading = False

    def _save(self, patch, what):
        if self.loading:
            return
        self._set_status(f"menyimpan {what} ...", "busy")
        self._spawn(lambda: rtmp_patch_cfg(patch),
                    lambda res: self._on_saved(what, res))

    def _on_saved(self, what, res):
        if isinstance(res, Exception):
            self._set_status(f"gagal simpan {what}", "err")
            self._log(f"[rtmp] gagal simpan {what}: {res}", "err")
            self._load_state()
            return
        self._apply_state(res)
        self._log(f"[rtmp] {what} -> config.json PC", "say")
        self._set_status(f"{what} disimpan", "ok")

    # ---------- field handlers ----------
    def _save_title(self):
        title = self.title_var.get().strip()
        if not title:
            self._set_status("judul tidak boleh kosong", "err")
            return
        self._save({"title": title}, f"Judul = {title}")

    def _on_region(self, _event=None):
        idx = self.region_box.current()
        region = RTMP_REGIONS[idx] if 0 <= idx < len(RTMP_REGIONS) else ""
        self.region_hint.configure(text="Auto" if region == "" else region)
        self._save({"region": region}, f"Region = {region or 'Auto'}")

    def _save_flag(self, key, value):
        label = {"replay": "Replay", "close_room": "Close room",
                 "mature": "Age restricted"}.get(key, key)
        self._save({key: bool(value)}, f"{label} = {'ON' if value else 'OFF'}")

    def _on_topic(self, _event=None):
        idx = self.topic_box.current()
        topic = RTMP_TOPICS[idx] if 0 <= idx < len(RTMP_TOPICS) else self.topic_var.get()
        if topic == "gaming":
            # menu.py: topik gaming -> pilih game dari dropdown
            self._save({"topic": topic}, "Topik = gaming")
            if not self.games:
                self._load_games()
        else:
            # menu.py: topik selain gaming -> game tag default "0"
            self.game_var.set("Tanpa game (0)")
            self._save({"topic": topic, "game_tag": "0"}, f"Topik = {topic}, game tag = 0")

    # ---------- dropdown game ----------
    def _render_games(self, current_gid=None):
        """Isi dropdown game; pertahankan pilihan sekarang walau belum ada di daftar."""
        if current_gid is None:
            current_gid = str(self.cfg.get("game_tag", "0") or "0")
        current_gid = str(current_gid)
        choices = [("0", "Tanpa game (0)")]
        seen = {"0"}
        for gid, name in self.games:
            if gid in seen:
                continue
            seen.add(gid)
            choices.append((gid, f"{name}  [id={gid}]"))
        if current_gid not in seen:
            choices.insert(1, (current_gid, f"ID {current_gid} (sekarang)"))
        self.game_choices = choices
        self._apply_game_filter(current_gid)

    def _apply_game_filter(self, current_gid=None):
        """Terapkan teks Cari game ke dropdown: tampilkan hanya yang cocok.

        Pencocokan per kata (semua kata harus ada di nama label, termasuk
        potongan id seperti '173'). Pilihan tersimpan tidak berubah hanya
        karena menyaring; yang berubah hanya isi daftar yang tampil.
        """
        if current_gid is None:
            current_gid = str(self.cfg.get("game_tag", "0") or "0")
        current_gid = str(current_gid)
        query = ""
        try:
            query = self.game_search_var.get().strip().lower()
        except Exception:
            query = ""
        if query:
            tokens = query.split()
            visible = [(gid, label) for gid, label in self.game_choices
                       if all(tok in label.lower() for tok in tokens)]
        else:
            visible = list(self.game_choices)
        self.game_visible = visible
        self.game_box["values"] = tuple(label for _gid, label in visible)
        try:
            self.game_search_hint.set(f"{len(visible)} cocok" if query else "")
        except Exception:
            pass
        if not visible:
            self.game_var.set(f"Tidak ada game cocok: {query}")
            return
        idx = next((i for i, (gid, _l) in enumerate(visible) if gid == current_gid), None)
        if idx is None:
            # Game terpilih tidak ikut tersaring: tampilkan namanya apa adanya.
            full_label = next((label for gid, label in self.game_choices
                               if gid == current_gid), visible[0][1])
            self.game_var.set(full_label)
            return
        self.game_box.current(idx)
        self.game_var.set(visible[idx][1])

    def _on_game_search(self, _event=None):
        """Saring dropdown Game setiap ketikan di kotak Cari game."""
        if self.loading:
            return
        self._apply_game_filter()

    def _clear_game_search(self):
        """Kosongkan pencarian dan tampilkan seluruh daftar game lagi."""
        self.game_search_var.set("")
        self._apply_game_filter()
        try:
            self.game_search_entry.focus_set()
        except Exception:
            pass

    def _pick_first_game(self):
        """Enter di kotak Cari game: pilih hasil pertama yang sedang tampil."""
        if self.loading or not self.game_visible:
            return
        self.game_box.current(0)
        self.game_var.set(self.game_visible[0][1])
        self._on_game()

    def _on_game(self, _event=None):
        if self.loading:
            return
        idx = self.game_box.current()
        visible = self.game_visible or self.game_choices
        if not (0 <= idx < len(visible)):
            return
        gid, label = visible[idx]
        if gid == "0":
            what = "Game = Tanpa game (0)"
        else:
            name = label.split("  [id=")[0]
            what = f"Game = {name} ({gid})"
        self._save({"game_tag": gid}, what)

    def _load_games(self, force=False):
        """Ambil daftar game TikTok dari internet di PC (latar belakang)."""
        if self._games_loading or (self.games and not force):
            return
        self._games_loading = True
        self.game_reload_btn.config(state="disabled")
        self._spawn(rtmp_game_list, self._on_games_loaded)

    def _on_games_loaded(self, res):
        self._games_loading = False
        try:
            self.game_reload_btn.config(state="normal")
        except Exception:
            pass
        if isinstance(res, Exception):
            self._log(f"[rtmp] gagal memuat daftar game: {res}", "err")
            self._set_status("daftar game gagal dimuat", "err")
            return
        games = []
        for item in res.get("games") or []:
            try:
                gid, name = item[0], item[1]
            except Exception:
                continue
            if gid is not None and name:
                games.append((str(gid), str(name)))
        self.games = games
        self._render_games()
        self._log(f"[rtmp] daftar game dimuat: {len(games)} game", "info")
        if res.get("total"):
            self._set_status(f"{len(games)} game tersedia di dropdown", "ok")

    def _on_cookie(self, _event=None):
        idx = self.cookie_box.current()
        values = self.cookie_box["values"]
        if 0 <= idx < len(values):
            name = str(values[idx])
            self._save({"cookies": name}, f"Cookies = {name}")

    def _paste_cookie(self):
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        if text:
            self.cookie_text_var.set(text.strip())

    def _login_tiktok(self):
        """Login TikTok via browser: cookies ditangkap otomatis ke cookies.txt."""
        if self.app._rtmp_busy:
            self._set_status("RTMP/login masih diproses ...", "busy")
            return
        self._set_status("membuka browser login TikTok ...", "busy")
        self._log("[login] Browser login TikTok dibuka - selesaikan login "
                  "(termasuk 2FA bila diminta) di jendela browser.", "info")
        self.app.start_tiktok_login()

    def _save_cookie_text(self):
        raw = self.cookie_text_var.get().strip()
        if not raw:
            self._set_status("tempel cookie string dulu", "err")
            return
        self._set_status("menyimpan cookies.txt di PC ...", "busy")
        self._spawn(lambda: rtmp_write_cookies(raw),
                    lambda res: self._on_cookie_written(res))

    def _on_cookie_written(self, res):
        if isinstance(res, Exception):
            self._set_status("gagal simpan cookie", "err")
            self._log(f"[rtmp] gagal simpan cookie: {res}", "err")
            return
        self.cookie_text_var.set("")
        self._apply_state(res)
        self._log("[rtmp] Cookie baru tersimpan ke cookies.txt (PC)", "say")
        self._set_status("cookies.txt disimpan", "ok")

    def _save_output(self):
        name = self.output_var.get().strip()
        if not name:
            self._set_status("nama file output tidak boleh kosong", "err")
            return
        self._save({"output": name}, f"Output = {name}")

    # ---------- action handlers ----------
    def _toggle_live(self):
        """Satu tombol LIVE/End Live (sama dengan tombol di jendela utama)."""
        if self.app._rtmp_busy:
            self._set_status("RTMP/login masih diproses ...", "busy")
            return
        self._set_status("memproses LIVE/End Live ...", "busy")
        self._log("[rtmp] Tombol LIVE/End Live ditekan (detail di panel LOG utama).", "say")
        self.app.toggle_live()

    def _copy_rtmp_url(self):
        self.app._copy_rtmp_url()

    def _test_conn(self):
        self._set_status("tes koneksi server TikTok ...", "busy")
        self._spawn(rtmp_test_conn, self._on_test_conn)

    def _on_test_conn(self, res):
        if isinstance(res, Exception):
            self._set_status("tes koneksi gagal", "err")
            self._log(f"[rtmp] tes koneksi gagal: {res}", "err")
            return
        self._log("Server : " + str(res.get("server", "")), "say")
        self._log("Versi  : " + str(res.get("version", "")), "say")
        self._log("Cookie : " + str(res.get("cookie", "")), "say")
        self._set_status("tes koneksi selesai", "ok")

    def _reset_default(self):
        if not messagebox.askyesno("Menu RTMP", "Reset config.json di PC ke default?",
                                   parent=self):
            return
        self._set_status("reset config.json ...", "busy")
        self._spawn(rtmp_reset_cfg, self._on_reset)

    def _on_reset(self, res):
        if isinstance(res, Exception):
            self._set_status("reset gagal", "err")
            self._log(f"[rtmp] reset gagal: {res}", "err")
            return
        self._apply_state(res)
        self._log("[rtmp] Config direset ke default.", "say")
        self._set_status("config direset", "ok")

    def _close(self):
        self._closing = True
        try:
            self.app._rtmp_menu = None
        except Exception:
            pass
        self.destroy()


class PhoneMediaWindow(tk.Toplevel):
    """Panel Kamera/Mic HP via ADB untuk OBS (instance scrcpy aplikasi sendiri).

    Setup langsung di aplikasi: unduh tools (folder aplikasi sendiri), pilih
    perangkat, mode kamera/mic, Mulai/Stop. Scrcpy manual pengguna yang sedang
    jalan tidak pernah dimatikan; Stop hanya mematikan proses milik aplikasi.
    """

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("Kamera/Mic HP via ADB (OBS)")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(640, sw - 50), min(720, sh - 90)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(12, (sh - h) // 2)}")
        self.minsize(560, 540)
        self.configure(bg=BG)
        set_dark_titlebar(self)
        apply_app_icon(self)
        self._downloading = False
        self._device_serials = []
        self._device_states = []

        saved = load_phone_settings()
        self.video_var = tk.StringVar(value=saved["video"])
        self.facing_var = tk.StringVar(value=saved["facing"])
        self.camera_id_var = tk.StringVar(value=saved["camera_id"])
        self.quality_var = tk.StringVar(value=saved["quality"])
        self.fps_var = tk.StringVar(value=saved["fps"])
        self.vbitrate_var = tk.StringVar(value=saved["video_bitrate"])
        self.zoom_var = tk.StringVar(value=saved["camera_zoom"])
        self.torch_var = tk.StringVar(value=saved["camera_torch"])
        self.high_speed_var = tk.StringVar(value=saved["camera_high_speed"])
        self.ar_var = tk.StringVar(value=saved["camera_ar"])
        self.audio_source_var = tk.StringVar(value=saved["audio_source"])
        self.audio_codec_var = tk.StringVar(value=saved["audio_codec"])
        self.abitrate_var = tk.StringVar(value=saved["audio_bitrate"])
        self.audio_buffer_var = tk.StringVar(value=saved["audio_buffer"])
        self.audio_playback_var = tk.StringVar(value=saved["audio_playback"])
        self.preview_var = tk.BooleanVar(value=(saved.get("phone_preview", "Ya") == "Ya"))
        self.wireless_ip_var = tk.StringVar(value=saved.get("wireless_ip", ""))
        self.wireless_port_var = tk.StringVar(value=saved.get("wireless_port", ""))
        self.sens_var = tk.StringVar(value=saved.get("mic_sensitivity", "Normal"))
        self.gate_var = tk.BooleanVar(value=(saved.get("mic_gate", "Tidak") == "Ya"))
        self.gain_var = tk.StringVar(value=saved.get("mic_gain", "+6 dB"))
        self.eq_var = tk.BooleanVar(value=(saved.get("mic_eq", "Ya") == "Ya"))
        self.device_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="")

        frm = tk.Frame(self, bg=BG)
        frm.pack(fill="both", expand=True, padx=12, pady=8)
        tk.Label(frm, text="Kamera / Mic HP via ADB", bg=BG, fg=FG,
                 font=("Segoe UI", 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(frm, textvariable=self.status_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 8), anchor="w", justify="left", wraplength=600).pack(fill="x", pady=(2, 6))

        # Area setting bisa discroll; baris tombol di bawah selalu terlihat.
        scroll_frame = tk.Frame(frm, bg=BG)
        scroll_frame.pack(fill="both", expand=True, pady=(0, 6))
        self._canvas = tk.Canvas(scroll_frame, bg=BG, highlightthickness=0)
        self._canvas.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(scroll_frame, orient="vertical",
                                  command=self._canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=scrollbar.set)
        inner = tk.Frame(self._canvas, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER)
        self._canvas_window = self._canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>",
                          lambda e: self._canvas.itemconfig(self._canvas_window, width=e.width))
        self._canvas.bind("<Enter>",
                          lambda _e: self._canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self._canvas.bind("<Leave>",
                          lambda _e: self._canvas.unbind_all("<MouseWheel>"))
        body = tk.Frame(inner, bg=CARD)
        body.pack(fill="x", padx=12, pady=8)
        body.columnconfigure(1, weight=1)

        def lbl(row, text):
            tk.Label(body, text=text, bg=CARD, fg=MUTED, font=("Segoe UI", 8),
                     anchor="w").grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)

        def combo(row, var, values):
            ttk.Combobox(body, state="readonly", textvariable=var,
                         values=values).grid(row=row, column=1, sticky="ew", pady=2)

        lbl(0, "Video")
        combo(0, self.video_var, ["Kamera", "Tanpa video (mic saja)"])
        lbl(1, "Kamera")
        combo(1, self.facing_var, ["Belakang", "Depan"])
        lbl(2, "ID Kamera")
        combo(2, self.camera_id_var, ["Otomatis", "0", "1", "2", "3"])
        ttk.Button(body, text="Daftar", style="Small.TButton",
                   command=self._list_cameras).grid(row=2, column=2, padx=(6, 0), pady=2)
        lbl(3, "Kualitas")
        combo(3, self.quality_var, ["Otomatis", "480p", "720p", "1080p"])
        lbl(4, "FPS kamera")
        combo(4, self.fps_var, ["Otomatis", "30", "60"])
        lbl(5, "Bitrate video")
        combo(5, self.vbitrate_var, ["4M", "8M", "16M"])
        lbl(6, "Zoom kamera")
        combo(6, self.zoom_var, ["1.0", "1.5", "2.0", "3.0"])
        lbl(7, "Senter")
        combo(7, self.torch_var, ["Mati", "Nyala"])
        lbl(8, "Mode cepat kamera")
        combo(8, self.high_speed_var, ["Mati", "Nyala"])
        lbl(9, "Rasio kamera")
        combo(9, self.ar_var, ["Otomatis", "Sensor", "4:3", "16:9", "1.6"])
        lbl(10, "Sumber audio")
        combo(10, self.audio_source_var,
              ["Mic HP", "Mic + Kurangi Noise", "Mic Voice Recognition",
               "Mic Camcorder", "Suara HP", "Tanpa suara"])
        lbl(11, "Codec audio")
        combo(11, self.audio_codec_var, ["Otomatis", "Opus", "AAC", "FLAC", "Raw"])
        lbl(12, "Bitrate audio")
        combo(12, self.abitrate_var, ["64K", "128K", "192K"])
        lbl(13, "Buffer audio")
        combo(13, self.audio_buffer_var, ["Otomatis", "50 ms", "100 ms", "200 ms"])
        lbl(14, "Putar audio di PC")
        combo(14, self.audio_playback_var, ["Ya", "Tidak"])
        lbl(15, "Jendela preview")
        ttk.Checkbutton(body, text="Tampilkan jendela aplikasi khusus (bukan jendela scrcpy)",
                        variable=self.preview_var).grid(row=15, column=1, sticky="w", pady=2)
        lbl(16, "Perangkat")
        self.device_box = ttk.Combobox(body, state="readonly", textvariable=self.device_var,
                                       values=[])
        self.device_box.grid(row=16, column=1, sticky="ew", pady=2)
        ttk.Button(body, text="Refresh", style="Small.TButton",
                   command=lambda: self._refresh_devices(auto_connect=True)).grid(
                       row=16, column=2, padx=(6, 0), pady=2)
        lbl(17, "IP:Port HP")
        wireless_row = tk.Frame(body, bg=CARD)
        wireless_row.grid(row=17, column=1, sticky="ew", pady=2)
        ttk.Entry(wireless_row, textvariable=self.wireless_ip_var).pack(
            side="left", fill="x", expand=True)
        tk.Label(wireless_row, text=":", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 0))
        ttk.Entry(wireless_row, textvariable=self.wireless_port_var, width=9).pack(
            side="left", padx=(4, 0))
        wireless_btns = tk.Frame(body, bg=CARD)
        wireless_btns.grid(row=17, column=2, sticky="w", padx=(6, 0), pady=2)
        ttk.Button(wireless_btns, text="Hubungkan", style="Small.TButton",
                   command=self._connect_wireless).pack(side="left")
        ttk.Button(wireless_btns, text="Cari Otomatis", style="Small.TButton",
                   command=self._find_wireless_auto).pack(side="left", padx=(4, 0))
        lbl(19, "Sensitivitas mic")
        combo(19, self.sens_var, list(MIC_SENSITIVITY.keys()))
        ttk.Checkbutton(body, text="Noise Gate (potong suara luar saat diam)",
                        variable=self.gate_var).grid(row=20, column=1, sticky="w", pady=2)
        lbl(21, "Gain mic")
        combo(21, self.gain_var, MIC_GAIN_CHOICES)
        ttk.Checkbutton(body, text="EQ anti-rumble (potong gemuruh angin + hiss)",
                        variable=self.eq_var).grid(row=22, column=1, sticky="w", pady=2)
        tk.Label(body, text="Gate mati: bicara dari jauh tetap terbaca. Gain untuk suara "
                            "bicara yang pelan; EQ untuk gemuruh angin/desis.",
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w").grid(
                     row=23, column=1, sticky="w", pady=(0, 2))

        tk.Label(inner,
                 text="Cara pakai: 1) Aktifkan USB/WiFi debugging di HP (USB disarankan). "
                      "2) Hubungkan HP, klik Refresh, pilih perangkat. "
                      "3) Atur Video/Kamera/Kualitas/FPS/bitrate dan Sumber audio di atas "
                      "(Mic + Kurangi Noise memakai voice-communication bawaan Android), "
                      "lalu klik Mulai. Di OBS tambahkan Window Capture lalu pilih jendela "
                      "'RTMPGEN Kamera HP — Preview'; untuk mic HP tangkap audio instance ini di OBS "
                      "(Application Audio Capture: scrcpy) dan pakai headset agar tidak feedback. "
                      "Video & mic adalah satu proses scrcpy; pisahkan di OBS lewat "
                      "Window Capture (gambar) + Application Audio Capture (mic) — "
                      "keduanya bisa dimute/diatur sendiri di mixer OBS. "
                      "AWB/fokus/exposure tetap otomatis dari Android (scrcpy tidak membuka "
                      "kontrol manual AWB); tombol Daftar menampilkan kamera & ukuran valid "
                      "dari HP ke LOG utama. Aplikasi tetap berjalan normal walau belum ada "
                      "scrcpy/ADB di PC — klik Unduh Tools untuk memasangnya ke folder aplikasi. "
                      "Stop hanya mematikan instance aplikasi; scrcpy manual lain tidak disentuh. "
                      "Bila kamera tidak muncul, error scrcpy tampil di LOG utama dan "
                      "tersimpan di rtmp-pc\\scrcpy-app-*.log; coba Kualitas Otomatis "
                      "dan Mode cepat kamera Mati. Patah-patah biasanya dari WiFi-ADB: "
                      "pakai USB bila bisa, atau turunkan Kualitas/bitrate video.",
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w", justify="left",
                 wraplength=580).pack(fill="x", padx=12, pady=(0, 8))

        btns = tk.Frame(frm, bg=BG)
        btns.pack(fill="x")
        self.start_btn = ttk.Button(btns, text="Mulai", style="Accent.TButton",
                                    command=self._start_phone)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", style="Small.TButton",
                                   command=self._stop_phone)
        self.stop_btn.pack(side="left", padx=(6, 0))
        self.dl_btn = ttk.Button(btns, text="Unduh Tools", style="Small.TButton",
                                 command=self._download_tools)
        self.dl_btn.pack(side="left", padx=(6, 0))
        self.obs_filter_btn = ttk.Button(btns, text="Filter Mic OBS", style="Small.TButton",
                                         command=self._setup_obs_filters)
        self.obs_filter_btn.pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="Tutup", style="Small.TButton",
                   command=self._close).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._close)
        self._refresh_devices()

    def _on_mousewheel(self, event):
        try:
            self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        except Exception:
            pass

    # ---------- perangkat & tools ----------
    def _save_current(self):
        try:
            save_phone_settings(self._current_settings())
        except Exception:
            pass

    def _auto_connect_wireless(self, adb):
        """Hubungkan endpoint WiFi-ADB yang ditemukan (mDNS/IP tersimpan).

        Port wireless debugging berubah tiap restart HP/wireless dimatikan;
        nama layanan mDNS-nya tetap, jadi endpoint terbaru ditemukan dari
        `adb mdns services` tanpa perlu menghapal port baru.
        """
        try:
            current = {serial for serial, _st, _m in adb_devices(adb)}
        except Exception:
            current = set()
        candidates = [(host, str(port)) for _n, host, port in adb_mdns_services(adb)]
        ip = self.wireless_ip_var.get().strip()
        port = self.wireless_port_var.get().strip()
        if ip and port.isdigit():
            candidates.append((ip, port))
        seen = set()
        for host, port in candidates:
            if (host, port) in seen:
                continue
            seen.add((host, port))
            endpoint = _format_endpoint(host, port)
            if endpoint in current:
                self.wireless_ip_var.set(host)
                self.wireless_port_var.set(port)
                return
            if adb_connect(adb, endpoint):
                self.wireless_ip_var.set(host)
                self.wireless_port_var.set(port)
                self._save_current()
                return

    def _connect_wireless(self):
        """Hubungkan manual ke IP:Port yang diketik di panel."""
        ip = self.wireless_ip_var.get().strip()
        port = self.wireless_port_var.get().strip()
        if not ip or not port.isdigit() or not (1 <= int(port) <= 65535):
            self.status_var.set("Isi IP HP dan Port yang benar dulu "
                                "(mis. 192.168.1.10 : 37123)")
            return
        adb = find_adb_exe()
        if not adb:
            self.status_var.set("ADB belum ada - klik Unduh Tools dulu")
            return
        endpoint = _format_endpoint(ip, port)
        self.status_var.set(f"Menghubungkan ke {endpoint} ...")
        self.update_idletasks()
        connected = adb_connect(adb, endpoint)
        if connected:
            self._save_current()
        self._refresh_devices()
        if connected:
            self.status_var.set(f"Terhubung ke {endpoint}")
        else:
            self.status_var.set(f"Gagal terhubung ke {endpoint} - cek IP/port, "
                                "wireless debugging aktif & LAN yang sama")

    def _find_wireless_auto(self):
        """Cari otomatis endpoint WiFi-ADB via mDNS lalu hubungkan (thread)."""
        adb = find_adb_exe()
        if not adb:
            self.status_var.set("ADB belum ada - klik Unduh Tools dulu")
            return
        self.status_var.set("Mencari perangkat WiFi-ADB (mDNS) ...")
        threading.Thread(target=self._find_wireless_worker, args=(adb,),
                         daemon=True).start()

    def _find_wireless_worker(self, adb):
        for _name, host, port in adb_mdns_services(adb):
            endpoint = _format_endpoint(host, port)
            if adb_connect(adb, endpoint):
                self.app.ui_q.put(("phone_endpoint", host, str(port)))
                self.app.ui_q.put(("phone_status", "ok", f"Terhubung ke {endpoint}"))
                self.app.ui_q.put(("phone_refresh", "", ""))
                return
        self.app.ui_q.put(
            ("phone_status", "err",
             "Tidak ada perangkat WiFi-ADB ditemukan via mDNS - aktifkan "
             "Wireless debugging & LAN yang sama, atau isi IP:Port manual"))

    def _refresh_devices(self, auto_connect=False):
        adb = find_adb_exe()
        scr = find_scrcpy_exe()
        if adb and auto_connect:
            self._auto_connect_wireless(adb)
        devices = adb_devices(adb) if adb else []
        running = running_scrcpy_serials()
        self._device_serials = []
        self._device_states = []
        labels = []
        for serial, state, model in devices:
            self._device_serials.append(serial)
            self._device_states.append(state)
            label = f"{model} — {serial}"
            if state != "device":
                label += f" ({state})"
            if serial in running:
                label += f" [dipakai scrcpy lain PID {running[serial]}]"
            labels.append(label)
        self.device_box["values"] = tuple(labels) if labels else ("(tidak ada perangkat terhubung)",)
        first_ok = next((i for i, s in enumerate(self._device_states) if s == "device"), None)
        pick = first_ok if first_ok is not None else 0
        if labels:
            self.device_box.current(pick)
            self.device_var.set(labels[pick])
        else:
            self.device_var.set("(tidak ada perangkat terhubung)")
        if not adb or not scr:
            self.status_var.set(
                f"Tools belum lengkap (ADB: {'ada' if adb else 'tidak ditemukan'}, "
                f"scrcpy: {'ada' if scr else 'tidak ditemukan'}) - klik Unduh Tools "
                f"(tanpanya aplikasi tetap bisa dipakai normal: TTS/RTMP/AI jalan terus)")
        elif not devices:
            self.status_var.set("ADB siap - hubungkan HP (USB debugging), lalu Refresh")
        elif first_ok is None:
            self.status_var.set("Perangkat terdeteksi tapi belum terotorisasi - "
                                "izinkan debugging di layar HP, lalu Refresh")
        else:
            self.status_var.set(f"{len(devices)} perangkat terdeteksi via ADB")
        self._sync_buttons()

    def _selected_serial(self):
        idx = self.device_box.current()
        if 0 <= idx < len(self._device_serials) and self._device_states[idx] == "device":
            return self._device_serials[idx]
        return ""

    def _sync_buttons(self):
        try:
            running = bool(self.app.phone_running())
        except Exception:
            running = False
        try:
            self.start_btn.config(state="disabled" if (running or self._downloading) else "normal")
            self.stop_btn.config(state="normal" if running else "disabled")
            self.dl_btn.config(state="disabled" if self._downloading else "normal")
        except Exception:
            pass

    # ---------- aksi ----------
    def _current_settings(self):
        return {"video": self.video_var.get(), "facing": self.facing_var.get(),
                "camera_id": self.camera_id_var.get(),
                "quality": self.quality_var.get(), "fps": self.fps_var.get(),
                "video_bitrate": self.vbitrate_var.get(),
                "camera_zoom": self.zoom_var.get(), "camera_torch": self.torch_var.get(),
                "camera_high_speed": self.high_speed_var.get(),
                "camera_ar": self.ar_var.get(),
                "audio_source": self.audio_source_var.get(),
                "audio_codec": self.audio_codec_var.get(),
                "audio_bitrate": self.abitrate_var.get(),
                "audio_buffer": self.audio_buffer_var.get(),
                "audio_playback": self.audio_playback_var.get(),
                "mic_sensitivity": self.sens_var.get(),
                "mic_gate": "Ya" if self.gate_var.get() else "Tidak",
                "mic_gain": self.gain_var.get(),
                "mic_eq": "Ya" if self.eq_var.get() else "Tidak",
                "split_av": "Tidak",
                "phone_preview": "Ya" if self.preview_var.get() else "Tidak",
                "wireless_ip": self.wireless_ip_var.get().strip(),
                "wireless_port": self.wireless_port_var.get().strip()}

    def _start_phone(self):
        serial = self._selected_serial()
        if not serial:
            self.status_var.set("Pilih perangkat yang sudah terotorisasi (Refresh dulu)")
            return
        settings = self._current_settings()
        try:
            save_phone_settings(settings)
        except Exception:
            pass
        video = "Tanpa video" if settings["video"].startswith("Tanpa") else "Kamera"
        started = self.app.start_phone_media(
            serial, video, settings["facing"], quality=settings["quality"],
            fps=settings["fps"], video_bitrate=settings["video_bitrate"],
            audio_source=settings["audio_source"], audio_bitrate=settings["audio_bitrate"],
            camera_id=settings["camera_id"], camera_ar=settings["camera_ar"],
            camera_zoom=settings["camera_zoom"], camera_torch=settings["camera_torch"],
            camera_high_speed=settings["camera_high_speed"],
            audio_codec=settings["audio_codec"], audio_buffer=settings["audio_buffer"],
            audio_playback=settings["audio_playback"],
            split_av=settings["split_av"] == "Ya")
        if started and settings.get("phone_preview") == "Ya":
            self.app.open_phone_preview()
        self._sync_buttons()

    def _list_cameras(self):
        scr = find_scrcpy_exe()
        if not scr:
            self.status_var.set("Scrcpy belum ada - klik Unduh Tools dulu")
            return
        serial = self._selected_serial()
        camera_id = self.camera_id_var.get()
        self.status_var.set("Mengambil daftar kamera HP ...")
        threading.Thread(target=self._list_cameras_worker,
                         args=(scr, serial, camera_id), daemon=True).start()

    def _list_cameras_worker(self, scr, serial, camera_id):
        def run(extra, title):
            cmd = [scr]
            if serial:
                cmd.append(f"--serial={serial}")
            cmd += extra
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                                      **_hidden_kwargs())
                lines = ((proc.stdout or "") + (proc.stderr or "")).splitlines()
            except Exception as exc:
                lines = [f"error: {exc}"]
            self.app.ui_q.put(("log", "info", f"[hp-kamera] {title}"))
            for line in lines:
                if line.strip():
                    self.app.ui_q.put(("log", "info",
                                       "[hp-kamera] " + line.strip()[:300]))

        run(["--list-cameras"], "Daftar kamera:")
        extra = ["--list-camera-sizes"]
        if camera_id and camera_id != "Otomatis":
            extra.append(f"--camera-id={camera_id}")
        run(extra, "Ukuran kamera valid:")
        self.app.ui_q.put(("phone_status", "ok",
                           "Daftar kamera/ukuran ada di panel LOG utama"))

    def _stop_phone(self):
        self.app.stop_phone_media()
        self._sync_buttons()

    def _setup_obs_filters(self):
        """Pasang filter mic OBS (Noise Suppress/Gate/Compressor/Limiter)."""
        self.status_var.set("memasang filter mic di OBS ...")
        gain_db = float(self.gain_var.get().replace("dB", "").replace("+", "").strip() or 0)
        self.app.setup_obs_mic_filters(self.sens_var.get(), self.gate_var.get(),
                                       gain_db, self.eq_var.get())

    def _download_tools(self):
        if self._downloading:
            return
        self._downloading = True
        self.status_var.set("Mengunduh ADB + scrcpy resmi ke folder tools aplikasi ...")
        self._sync_buttons()
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _download_worker(self):
        try:
            adb, scr = download_phone_tools()
            self.app.ui_q.put(("log", "say",
                               f"[hp] Tools siap di folder aplikasi: adb={adb} | scrcpy={scr}"))
            self.app.ui_q.put(("phone_status", "ok",
                               "Tools siap - klik Refresh perangkat"))
            self.app.ui_q.put(("phone_refresh", "", ""))
        except Exception as exc:
            self.app.ui_q.put(("log", "error", f"[hp] Unduh tools gagal: {exc}"))
            self.app.ui_q.put(("phone_status", "err", f"Unduh gagal: {exc}"))
        finally:
            self._downloading = False

    def _close(self):
        try:
            self.app._phone_media_win = None
        except Exception:
            pass
        self.destroy()


class PhonePreviewWindow(tk.Toplevel):
    """Jendela preview khusus aplikasi: video HP + toolbar kontrol sendiri.

    Jendela scrcpy instance aplikasi dibenamkan (embed) ke frame video di
    jendela ini, sehingga yang tampil ke pengguna adalah jendela RTMPGEN —
    bukan jendela scrcpy lepas. Tombol: ganti kamera, cermin, mute mic,
    zoom, senter, snapshot, layar penuh, stop. Menutup jendela ini
    menghentikan kamera/mic aplikasi.
    """

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("RTMPGEN Kamera HP — Preview")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(860, sw - 40), min(600, sh - 90)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(12, (sh - h) // 2)}")
        self.minsize(480, 400)
        self.configure(bg=BG)
        set_dark_titlebar(self)
        apply_app_icon(self)
        self._closing = False
        self._embedded_hwnd = 0
        self._embed_started_at = time.time()
        self._embed_poll_active = False
        self._embed_candidate_hwnd = 0
        self._embed_first_seen_at = 0
        self._video_size = None

        cur = dict(getattr(app, "_phone_current", {}) or {})
        self._facing = cur.get("facing", "Belakang")
        self._zoom = str(cur.get("camera_zoom", "1.0"))
        self._torch = cur.get("camera_torch", "Mati")
        self._flip = bool(cur.get("flip", False))
        self.status_var = tk.StringVar(value="")
        self.zoom_var = tk.StringVar(value=f"Zoom {self._zoom}x")

        bar1 = tk.Frame(self, bg=BG)
        bar1.pack(fill="x", padx=8, pady=(8, 0))
        self.btn_flipcam = ttk.Button(bar1, text="Ganti Kamera", style="Small.TButton",
                                      command=self._flip_camera)
        self.btn_flipcam.pack(side="left")
        self.btn_mirror = ttk.Button(bar1, text="Cermin", style="Small.TButton",
                                     command=self._toggle_mirror)
        self.btn_mirror.pack(side="left", padx=(6, 0))
        self.btn_mute = ttk.Button(bar1, text="Mute Mic", style="Small.TButton",
                                   command=self._toggle_mute)
        self.btn_mute.pack(side="left", padx=(6, 0))
        self.btn_torch = ttk.Button(bar1, text="Senter", style="Small.TButton",
                                    command=self._toggle_torch)
        self.btn_torch.pack(side="left", padx=(6, 0))
        ttk.Button(bar1, text="Snapshot", style="Small.TButton",
                   command=self._snapshot).pack(side="left", padx=(6, 0))

        bar2 = tk.Frame(self, bg=BG)
        bar2.pack(fill="x", padx=8, pady=(4, 0))
        ttk.Button(bar2, text="Zoom −", style="Small.TButton",
                   command=lambda: self._step_zoom(-1)).pack(side="left")
        tk.Label(bar2, textvariable=self.zoom_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(6, 6))
        ttk.Button(bar2, text="Zoom +", style="Small.TButton",
                   command=lambda: self._step_zoom(1)).pack(side="left")
        ttk.Button(bar2, text="Layar Penuh", style="Small.TButton",
                   command=self._toggle_fullscreen).pack(side="left", padx=(12, 0))
        tk.Label(bar2, text="Cerah:", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(12, 2))
        self.bright_var = tk.StringVar(
            value=load_phone_settings().get("camera_brightness", "Cerah"))
        bright_box = ttk.Combobox(bar2, state="readonly", width=12,
                                  textvariable=self.bright_var,
                                  values=CAMERA_BRIGHTNESS_CHOICES)
        bright_box.pack(side="left")
        bright_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_brightness())
        self.toolbar_btn = ttk.Button(bar2, text="Sembunyikan Toolbar",
                                      style="Small.TButton",
                                      command=self._toggle_toolbar)
        self.toolbar_btn.pack(side="left", padx=(6, 0))
        ttk.Button(bar2, text="Stop", style="Accent.TButton",
                   command=self._close).pack(side="right")

        self._status_label = tk.Label(self, textvariable=self.status_var, bg=BG, fg=MUTED,
                                      font=("Segoe UI", 8), anchor="w")
        self._status_label.pack(fill="x", padx=8, pady=(4, 0))
        self._toolbar_frames = (bar1, bar2, self._status_label)
        self._toolbar_visible = True

        # Tanpa bingkai/padding: jendela scrcpy diisi penuh ke tepi jendela
        # supaya capture OBS tidak menyisakan pinggir abu.
        self.video_frame = tk.Frame(self, bg="black", highlightthickness=0, bd=0)
        self.video_frame.pack(fill="both", expand=True, padx=0, pady=0)
        self._waiting = tk.Label(
            self.video_frame,
            text="Menunggu gambar kamera HP...\n"
                 "Klik Mulai di panel Kamera HP bila belum jalan.",
            bg="black", fg=MUTED, font=("Segoe UI", 11), justify="center")
        self._waiting.place(relx=0.5, rely=0.5, anchor="center")
        self.video_frame.bind("<Configure>",
                              lambda e: self._resize_embedded(e.width, e.height))
        self.bind("<Escape>", lambda _e: self.attributes("-fullscreen", False))
        self.bind("<F9>", lambda _e: self._toggle_toolbar())
        self.video_frame.bind("<Double-Button-1>", lambda _e: self._toggle_toolbar())
        self.protocol("WM_DELETE_WINDOW", self._close)

        scr = find_scrcpy_exe()
        if not scr or "--capture-orientation" not in scrcpy_help_text(scr):
            self.btn_mirror.config(state="disabled")
        self._sync_toolbar()
        if load_phone_settings().get("preview_toolbar", "Ya") != "Ya":
            self._set_toolbar_visible(False, save=False)
        self.begin_embed_poll()

    # ---------- embed & toolbar ----------
    def _set_toolbar_visible(self, visible, save=True):
        """Tampilkan/sembunyikan toolbar preview supaya capture OBS bersih.

        Hanya area video yang tersisa di jendela; F9 atau klik dua kali video
        menampilkan toolbar lagi.
        """
        self._toolbar_visible = bool(visible)
        if visible:
            self._toolbar_frames[0].pack(fill="x", padx=8, pady=(8, 0),
                                        before=self.video_frame)
            self._toolbar_frames[1].pack(fill="x", padx=8, pady=(4, 0),
                                        before=self.video_frame)
            self._toolbar_frames[2].pack(fill="x", padx=8, pady=(4, 0),
                                        before=self.video_frame)
        else:
            for widget in self._toolbar_frames:
                widget.pack_forget()
        try:
            self.toolbar_btn.config(
                text="Sembunyikan Toolbar" if visible else "Tampilkan Toolbar (F9)")
        except Exception:
            pass
        if save:
            try:
                merged = load_phone_settings()
                merged["preview_toolbar"] = "Ya" if visible else "Tidak"
                save_phone_settings(merged)
            except Exception:
                pass

    def _toggle_toolbar(self):
        self._set_toolbar_visible(not self._toolbar_visible)
    def begin_embed_poll(self):
        """Mulai polling embed dari thread utama (idempotent)."""
        self._embed_started_at = time.time()
        if getattr(self, "_embed_poll_active", False):
            return
        self._embed_poll_active = True
        try:
            self.after(150, self._poll_embed)
        except Exception:
            self._embed_poll_active = False

    def _poll_embed(self):
        """Polling main-thread: benamkan jendela scrcpy ke frame preview dan
        jaga agar tetap menempel (SDL kadang memasang ulang dirinya jadi
        top-level sesaat setelah dibuat — parent diverifikasi tiap poll)."""
        try:
            if self._closing or not self.winfo_exists():
                self._embed_poll_active = False
                return
        except Exception:
            self._embed_poll_active = False
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.GetParent.argtypes = [ctypes.c_void_p]
        except Exception:
            self._embed_poll_active = False
            return
        frame_hwnd = int(self.video_frame.winfo_id())
        if self._embedded_hwnd:
            try:
                parent = user32.GetParent(self._embedded_hwnd)
            except Exception:
                parent = None
            if parent == frame_hwnd:
                self.after(500, self._poll_embed)
                return
            self._embedded_hwnd = 0
            self._show_waiting()
        if time.time() - self._embed_started_at > 25:
            self._embed_poll_active = False
            return
        title = ("RTMPGEN Kamera HP Video"
                 if self.app._phone_current.get("split_av")
                 else "RTMPGEN Kamera HP")
        proc = getattr(self.app, "_phone_proc", None)
        if proc is not None and proc.poll() is not None and not self._embedded_hwnd:
            self._embed_poll_active = False
            return
        # Cari berdasarkan PID proses scrcpy: judul saja bisa kena jendela
        # preview aplikasi ini sendiri yang judulnya mirip.
        hwnd = find_window_for_pid(proc.pid if proc is not None else 0, title)
        if hwnd:
            # Tunggu jendela stabil ~1 detik sebelum dibenamkan: SDL yang baru
            # dibuat kadang memasang ulang dirinya jadi top-level sesaat
            # setelah embed terlalu dini (tampak seperti jendela dobel).
            now = time.time()
            if getattr(self, "_embed_candidate_hwnd", 0) != hwnd:
                self._embed_candidate_hwnd = hwnd
                self._embed_first_seen_at = now
            elif now - getattr(self, "_embed_first_seen_at", now) >= 1.0:
                frame = self.video_frame
                if _embed_child_window(hwnd, frame_hwnd,
                                       max(frame.winfo_width(), 16),
                                       max(frame.winfo_height(), 16)):
                    try:
                        user32.ShowWindow(hwnd, 5)  # SW_SHOW: tampil sebagai child
                    except Exception:
                        pass
                    self._embedded_hwnd = hwnd
                    self._video_size = self._detect_video_size()
                    self._hide_waiting()
                    self.status_var.set("Kamera HP tampil di jendela aplikasi.")
                    self._resize_embedded(self.video_frame.winfo_width(),
                                          self.video_frame.winfo_height())
                    self.after(500, self._poll_embed)
                    return
        try:
            self.after(150, self._poll_embed)
        except Exception:
            self._embed_poll_active = False
    def _hide_waiting(self):
        try:
            self._waiting.place_forget()
        except Exception:
            pass

    def _show_waiting(self):
        try:
            self._waiting.place(relx=0.5, rely=0.5, anchor="center")
        except Exception:
            pass

    def _detect_video_size(self):
        """Ukuran video scrcpy dari baris log 'Texture: WxH' (None bila belum ada)."""
        found = None
        for name in ("scrcpy-app.log", "scrcpy-app-video.log"):
            try:
                with open(os.path.join(rtmp_pc_dir(), name), encoding="utf-8",
                          errors="replace") as fh:
                    for line in fh:
                        match = re.search(r"Texture:\s*(\d+)x(\d+)", line)
                        if match:
                            found = (int(match.group(1)), int(match.group(2)))
            except Exception:
                continue
        return found

    def _resize_embedded(self, width, height):
        """Isi area video dengan rasio asli gambar, di tengah.

        Bingkai scrcpy mewarnai sisa ruang abu-abu; dengan menyamakan rasio
        child window ke ukuran video, sisa ruang menjadi latar hitam aplikasi.
        """
        if not self._embedded_hwnd:
            return
        try:
            import ctypes
            x = y = 0
            w, h = int(width), int(height)
            if self._video_size and w > 0 and h > 0:
                vw, vh = self._video_size
                scale = min(w / vw, h / vh)
                w, h = max(1, int(vw * scale)), max(1, int(vh * scale))
                x, y = (int(width) - w) // 2, (int(height) - h) // 2
            ctypes.windll.user32.MoveWindow(self._embedded_hwnd, x, y, w, h, True)
        except Exception:
            pass

    def _sync_toolbar(self):
        try:
            self.zoom_var.set(f"Zoom {self._zoom}x")
            self.btn_mirror.config(text=f"Cermin {'ON' if self._flip else 'OFF'}")
            self.btn_torch.config(text=f"Senter {'ON' if self._torch == 'Nyala' else 'OFF'}")
            muted = bool(getattr(self.app, "_phone_mic_muted", False))
            self.btn_mute.config(text="Unmute Mic" if muted else "Mute Mic")
        except Exception:
            pass

    def _restart_done(self, ok):
        if ok:
            self._embedded_hwnd = 0
            self._video_size = None
            self._embed_started_at = time.time()
            self._show_waiting()
            self.status_var.set("Memulai ulang kamera ...")
            self.begin_embed_poll()
        self._sync_toolbar()
        return ok

    def _flip_camera(self):
        new = "Depan" if self._facing == "Belakang" else "Belakang"
        if self.app.restart_phone_video(facing=new):
            self._facing = new
            self._restart_done(True)

    def _toggle_mirror(self):
        new = not self._flip
        if self.app.restart_phone_video(flip=new):
            self._flip = new
            self._restart_done(True)

    def _toggle_torch(self):
        new = "Mati" if self._torch == "Nyala" else "Nyala"
        if self.app.restart_phone_video(torch=new):
            self._torch = new
            self._restart_done(True)

    def _step_zoom(self, delta):
        steps = ["1.0", "1.5", "2.0", "3.0"]
        try:
            idx = steps.index(self._zoom)
        except ValueError:
            idx = 0
        idx = max(0, min(len(steps) - 1, idx + delta))
        if steps[idx] == self._zoom:
            return
        if self.app.restart_phone_video(zoom=steps[idx]):
            self._zoom = steps[idx]
            self._restart_done(True)

    def _toggle_mute(self):
        self.app.toggle_phone_mic_mute()
        self._sync_toolbar()

    def _apply_brightness(self):
        """Terapkan koreksi warna kamera OBS (padanan &brightness VDO.Ninja)."""
        level = self.bright_var.get()
        try:
            merged = load_phone_settings()
            merged["camera_brightness"] = level
            save_phone_settings(merged)
        except Exception:
            pass
        self.app.setup_obs_camera_brightness(level)
        self.status_var.set(f"Kecerahan kamera OBS: {level}")

    def _snapshot(self):
        try:
            from PIL import ImageGrab
        except Exception as exc:
            self.status_var.set(f"Snapshot tidak tersedia (Pillow): {exc}")
            return
        frame = self.video_frame
        if frame.winfo_width() <= 1 or frame.winfo_height() <= 1:
            self.status_var.set("Jendela belum tampil - snapshot dilewati")
            return
        folder = os.path.join(rtmp_pc_dir(), "snapshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "phone-" + time.strftime("%Y%m%d-%H%M%S") + ".png")
        try:
            img = ImageGrab.grab(bbox=(frame.winfo_rootx(), frame.winfo_rooty(),
                                       frame.winfo_rootx() + frame.winfo_width(),
                                       frame.winfo_rooty() + frame.winfo_height()))
            img.save(path)
        except Exception as exc:
            self.status_var.set(f"Snapshot gagal: {exc}")
            return
        self.status_var.set(f"Snapshot tersimpan: {path}")
        self.app.ui_q.put(("log", "say", f"[hp] Snapshot tersimpan: {path}"))

    def _toggle_fullscreen(self):
        try:
            cur = bool(self.attributes("-fullscreen"))
            self.attributes("-fullscreen", not cur)
        except Exception:
            pass

    def _close(self):
        # Menutup jendela kamera = kamera/mic aplikasi ikut berhenti.
        self._closing = True
        try:
            self.app._phone_preview_win = None
        except Exception:
            pass
        try:
            self.app.stop_phone_media()
        except Exception:
            pass
        self.destroy()


def main():
    root = tk.Tk()
    app = App(root)
    if "--selftest" in sys.argv:
        root.update_idletasks()
        print("ukuran dibutuhkan: %dx%d" % (root.winfo_reqwidth(), root.winfo_reqheight()))
        print("layar           : %dx%d" % (root.winfo_screenwidth(), root.winfo_screenheight()))
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
