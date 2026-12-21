#!/usr/bin/env python3
"""Headless version of fskhri/TiktokGenerateRTMP's TikTokService.

Port of lib/services/tiktok_service.dart. Same endpoints, headers, query params
and form body. No GUI, no third-party packages (Python 3 standard library only).

Usage:
    python3 generate_rtmp.py --cookies cookies.txt --title "Judul live"
    python3 generate_rtmp.py --cookies cookies.json --title "Judul live" \
        --replay --close-room --region id
    python3 generate_rtmp.py --cookies cookies.txt --end
    python3 generate_rtmp.py --cookies cookies.txt --check-login
"""

import argparse
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# Semua file default ikut folder script, tidak bergantung pada direktori kerja SSH.
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_COOKIES = os.path.join(HERE, "cookies.txt")
DEFAULT_OUTPUT = os.path.join(HERE, "last_stream.json")

# --- Sama seperti konstanta di tiktok_service.dart -------------------------
DOMAINS_URL = "https://tnc16-platform-useast1a.tiktokv.com/get_domains/v4/"
DOMAINS_QUERY = {
    "aid": "8311",
    "ttwebview_version": "1130022001",
    "device_platform": "win",
}
UPDATE_URL = "https://tron-sg.bytelemon.com/api/sdk/check_update"
UPDATE_QUERY = {
    "pid": "7393277106664249610",
    "uid": "7464643088460875280",
    "branch": "studio/release/stable",
    "buildId": "0",
}
FALLBACK_BASE = "https://webcast16-normal-c-useast2a.tiktokv.com/"
FALLBACK_VERSION = "0.99.0"

# Hardcoded di Dart: browser_version memakai 0.69.2, bukan versi hasil check_update.
BROWSER_VERSION = (
    "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "TikTokLIVEStudio/0.69.2 Chrome/108.0.5359.215 Electron/22.3.18-tt.8.release.main.44 "
    "TTElectron/22.3.18-tt.8.release.main.44 Safari/537.36"
)

TOPIC_HASHTAG = {
    "chat_interview": "42",
    "gaming": "5",
    "music": "6",
    "dance": "3",
    "beauty": "9",
    "fashion": "9",
    "food": "4",
    "sports": "13",
    "travel": "",
    "education": "45",
}


def log(msg, verbose=True):
    if verbose:
        print(msg, file=sys.stderr)


def request_json(url, params=None, data=None, headers=None, timeout=25):
    """GET/POST + parse JSON. Returns dict or None."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = None
    hdrs = {"User-Agent": "Mozilla/5.0"}
    if headers:
        hdrs.update(headers)
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:
        log("request_json error: %s" % exc)
        return None


def get_server_url(verbose=False):
    """Same discovery logic as TikTokService.getServerUrl()."""
    data = request_json(DOMAINS_URL, DOMAINS_QUERY)
    if data:
        try:
            actions = data["data"]["ttnet_dispatch_actions"]
            for action in actions:
                info = (action.get("param") or {}).get("strategy_info")
                if info and "webcast-normal.tiktokv.com" in str(info):
                    server = info["webcast-normal.tiktokv.com"]
                    for action2 in actions:
                        info2 = (action2.get("param") or {}).get("strategy_info")
                        if info2 and server in info2:
                            return "https://%s/" % info2[server]
                    return "https://%s/" % server
        except Exception as exc:
            log("get_server_url parse error: %s; using fallback" % exc, verbose)
    return FALLBACK_BASE


def get_live_studio_version(verbose=False):
    """Same as TikTokService.getLiveStudioVersion()."""
    data = request_json(UPDATE_URL, UPDATE_QUERY)
    if data:
        try:
            return data["data"]["manifest"]["win32"]["version"] or FALLBACK_VERSION
        except Exception:
            pass
    return FALLBACK_VERSION


def user_agent(version):
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "TikTokLIVEStudio/%s Chrome/108.0.5359.215 Electron/22.3.18-tt.8.release.main.44 "
        "TTElectron/22.3.18-tt.8.release.main.44 Safari/537.36" % version
    )


def load_cookies(path):
    """Accept either a raw 'a=1; b=2' string or a Puppeteer-style cookie JSON."""
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read().strip()
    if not text:
        raise ValueError("File cookies kosong: %s" % path)

    try:
        parsed = json.loads(text)
    except ValueError:
        return text  # raw cookie string from adb logcat / SharedPreferences

    pairs = []
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict) and "name" in item and "value" in item:
                pairs.append("%s=%s" % (item["name"], item["value"]))
    elif isinstance(parsed, dict):
        if isinstance(parsed.get("cookies"), list):
            for item in parsed["cookies"]:
                if isinstance(item, dict) and "name" in item and "value" in item:
                    pairs.append("%s=%s" % (item["name"], item["value"]))
        else:
            for key, value in parsed.items():
                pairs.append("%s=%s" % (key, value))
    if not pairs:
        raise ValueError("Format cookies tidak dikenali: %s" % path)
    return "; ".join(pairs)


def renew_cookies(cookies, path, verbose=False):
    """Tiru renewCookies() aplikasi repo: buka tiktok.com dengan cookies,
    validasi sesi, lalu simpan cookies yang diperbarui oleh server."""
    jar = http.cookiejar.CookieJar()
    for pair in cookies.split(";"):
        if "=" not in pair:
            continue
        name, value = pair.split("=", 1)
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=name.strip(), value=value.strip(), port=None,
            port_specified=False, domain=".tiktok.com", domain_specified=True,
            domain_initial_dot=True, path="/", path_specified=True,
            secure=True, expires=None, discard=True, comment=None,
            comment_url=None, rest={}, rfc2109=False))
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        with opener.open("https://www.tiktok.com/foryou", timeout=25) as resp:
            final = resp.geturl()
            resp.read()
    except Exception as exc:
        log("renewCookies gagal: %s (lanjut dengan cookies lama)" % exc, verbose)
        return cookies
    if "login" in final:
        raise RuntimeError("Cookies tidak valid / expired. Klik Login TikTok di aplikasi (Menu RTMP) untuk login ulang.")
    new = "; ".join("%s=%s" % (c.name, c.value) for c in jar)
    if new and new != cookies:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            log("Cookies diperbarui dari server TikTok.", verbose)
        except Exception as exc:
            log("Gagal menyimpan cookies: %s" % exc, verbose)
    else:
        log("Cookies valid, tidak ada perubahan.", verbose)
    return new or cookies


def base_params(version, region):
    # webcast_sdk_version: version.replaceAll('.', '').replaceAll('0', '')
    sdk = version.replace(".", "").replace("0", "")
    return {
        "aid": "8311",
        "app_name": "tiktok_live_studio",
        "channel": "studio",
        "device_platform": "windows",
        "priority_region": region or "",
        "live_mode": "6",
        "version_code": version,
        "webcast_sdk_version": sdk,
        "webcast_language": "en",
        "app_language": "en",
        "language": "en",
        "browser_version": BROWSER_VERSION,
        "browser_name": "Mozilla",
        "browser_platform": "Win32",
        "browser_language": "en-US",
        "screen_height": "1080",
        "screen_width": "1920",
        "timezone_name": "Asia/Jakarta",
        "device_id": "7378193331631310352",
        "install_id": "7378196538524927745",
    }


def create_body(args):
    hashtag = args.hashtag
    if hashtag is None:
        hashtag = TOPIC_HASHTAG.get(args.topic or "", "42")
    body = {
        "title": args.title,
        "live_studio": "1",
        "gen_replay": str(args.replay).lower(),
        "chat_auth": "1",
        "cover_uri": "",
        "close_room_when_close_stream": str(args.close_room).lower(),
        "hashtag_id": hashtag or "",
        "game_tag_id": args.game_tag or "0",
        "screenshot_cover_status": "1",
        "live_sub_only": "0",
        "chat_sub_only_auth": "2",
        "multi_stream_scene": "0",
        "gift_auth": "1",
        "chat_l2": "1",
        "star_comment_switch": "true",
        "multi_stream_source": "1",
    }
    if args.mature:
        body["age_restricted"] = "4"
    return body


def check_response(data, verbose):
    if not isinstance(data, dict):
        raise RuntimeError("Response bukan JSON: %r" % (data,))
    prompts = (data.get("data") or {}).get("prompts")
    if prompts:
        raise RuntimeError("TikTok: %s" % prompts)
    code = data.get("status_code")
    if code is not None and code != 0:
        raise RuntimeError("status_code=%s: %s" % (code, data.get("status_msg", "")))
    return data


def create_stream(args, cookies, verbose=False):
    base = args.server or get_server_url(verbose)
    if base and not base.endswith("/"):
        base += "/"
    version = get_live_studio_version(verbose)
    log("server : %s" % base, verbose)
    log("version: %s" % version, verbose)

    headers = {"User-Agent": user_agent(version), "Cookie": cookies}
    data = check_response(
        request_json(
            base + "webcast/room/create/",
            params=base_params(version, args.region),
            data=create_body(args),
            headers=headers,
        ),
        verbose,
    )
    try:
        stream = data["data"]["stream_url"]
        rtmp = stream["rtmp_push_url"]
        share = data["data"]["share_url"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError("Field stream_url/share_url tidak ada: %s" % exc)

    split = rtmp.rfind("/")
    return {
        "success": True,
        "fullRtmpUrl": rtmp,
        "baseUrl": rtmp[: split + 1],
        "streamKey": rtmp[split + 1 :],
        "shareUrl": share,
        "server": base,
        "version": version,
    }


def end_stream(cookies, verbose=False, room_id=None):
    base = get_server_url(verbose)
    version = get_live_studio_version(verbose)
    headers = {"User-Agent": user_agent(version), "Cookie": cookies}
    params = {
        "aid": "8311",
        "app_name": "tiktok_live_studio",
        "channel": "studio",
        "device_platform": "windows",
        "live_mode": "6",
    }
    if room_id:
        params["room_id"] = str(room_id)
    # Tutup room dengan dua endpoint: abnormal (kalau stream putus) dan
    # finish normal (kalau room masih dianggap live oleh TikTok).
    results = []
    for endpoint in ("webcast/room/finish_abnormal/", "webcast/room/finish/"):
        data = request_json(base + endpoint, params=params, headers=headers)
        ok = data is not None and not bool((data.get("data") or {}).get("prompts"))
        results.append("%s=%s" % (endpoint.split("/")[-2], "OK" if ok else "GAGAL"))
    log(" ".join(results), verbose)
    return all(r.endswith("=OK") for r in results)


def check_login(cookies):
    data = request_json(
        "https://studio.tiktok.com/api/live/studio/check_login/",
        headers={"Cookie": cookies},
    )
    return bool(data and data.get("status_code") == 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Headless TikTok RTMP generator (no GUI)")
    parser.add_argument("--cookies", default=DEFAULT_COOKIES,
                        help="file cookies.txt (string) atau cookies.json (export browser)")
    parser.add_argument("--title", help="judul live (wajib kecuali --end/--check-login)")
    parser.add_argument("--region", default="", help="priority_region, kosong = auto")
    parser.add_argument("--replay", action="store_true", help="gen_replay=true")
    parser.add_argument("--close-room", action="store_true",
                        help="close_room_when_close_stream=true")
    parser.add_argument("--mature", action="store_true", help="age_restricted=4")
    parser.add_argument("--topic", default="chat_interview",
                        help="chat_interview|gaming|music|dance|beauty|fashion|food|sports|travel|education")
    parser.add_argument("--hashtag", help="override hashtag_id (default dari topic, aka 42)")
    parser.add_argument("--game-tag", default="0", help="game_tag_id")
    parser.add_argument("--end", action="store_true", help="akhiri room (finish_abnormal)")
    parser.add_argument("--check-login", action="store_true", help="cek status login saja")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="file hasil JSON")
    parser.add_argument("--server", help="paksa base URL webcast, mis. https://webcast16-normal-c-useast2a.tiktokv.com/")
    parser.add_argument("--no-renew", action="store_true", help="jangan validasi/perbarui cookies ke tiktok.com")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    try:
        cookies = load_cookies(args.cookies)
    except Exception as exc:
        print("ERROR cookies: %s" % exc, file=sys.stderr)
        return 2

    if not args.no_renew:
        try:
            cookies = renew_cookies(cookies, args.cookies, args.verbose)
        except Exception as exc:
            print("ERROR: %s" % exc, file=sys.stderr)
            return 2

    if "sessionid" not in cookies and "sid_tt" not in cookies:
        log("WARNING: tidak ada sessionid/sid_tt di cookies", args.verbose)

    try:
        if args.check_login:
            ok = check_login(cookies)
            print("LOGIN: %s" % ("OK" if ok else "GAGAL / expired"))
            return 0 if ok else 1

        if args.end:
            # Ambil room_id dari hasil generate terakhir supaya finish
            # benar-benar menunjuk room yang masih dianggap live.
            room_id = ""
            try:
                with open(args.output, "r", encoding="utf-8") as fh:
                    prev = json.load(fh)
                match = re.search(r"/share/live/(\d+)", prev.get("shareUrl") or "")
                room_id = match.group(1) if match else ""
            except Exception:
                pass
            if room_id:
                log("room_id: %s" % room_id, args.verbose)
            ok = end_stream(cookies, args.verbose, room_id)
            print("END ROOM: %s" % ("OK" if ok else "GAGAL"))
            return 0 if ok else 1

        if not args.title:
            print("ERROR: --title wajib diisi", file=sys.stderr)
            return 2

        result = create_stream(args, cookies, args.verbose)
    except Exception as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1

    print("RTMP URL : %s" % result["fullRtmpUrl"])
    print("Base URL : %s" % result["baseUrl"])
    print("Stream key: %s" % result["streamKey"])
    print("Share URL: %s" % result["shareUrl"])

    try:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
        print("Tersimpan: %s" % args.output)
    except Exception as exc:
        log("Gagal simpan output: %s" % exc, args.verbose)
    return 0


if __name__ == "__main__":
    sys.exit(main())
