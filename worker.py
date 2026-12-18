"""Ultra Tech worker: runs the 'uptime' and 'notify' bots that members queue on the site.
Standard library only. Run: python3 worker.py
Environment variables (never put the service key in the web page):
  SUPABASE_URL          e.g. https://abcd1234.supabase.co
  SUPABASE_SERVICE_KEY  the service_role key from Supabase (keep it secret)
  TELEGRAM_TOKEN        optional, from @BotFather
  TELEGRAM_CHAT_ID      optional, your own chat id (alerts are only ever sent here)
"""
import ipaddress, json, os, socket, sys, time, urllib.error, urllib.parse, urllib.request

SB = os.environ.get("SUPABASE_URL", "").strip().strip('"\'').rstrip("/")
KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip().strip('"\'')
TG_TOKEN = "".join(os.environ.get("TELEGRAM_TOKEN", "").split()).strip('"\'')
TG_CHAT = "".join(os.environ.get("TELEGRAM_CHAT_ID", "").split()).strip('"\'')
notify_times = {}          # user_id -> recent alert timestamps (max 5 per hour)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None
OPENER = urllib.request.build_opener(NoRedirect)

def auth_headers():
    h = {"apikey": KEY, "Content-Type": "application/json", "Prefer": "return=minimal",
         "User-Agent": "UltraTech-Worker/1.0", "Accept": "application/json"}
    if not KEY.startswith("sb_"):      # legacy JWT keys also go in Authorization; sb_secret_ keys must not
        h["Authorization"] = f"Bearer {KEY}"
    return h

def rest(method, path, body=None):
    req = urllib.request.Request(f"{SB}/rest/v1/{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=auth_headers())
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else None

def safe_url(url):
    """Allow only public http(s) addresses so members cannot probe private networks."""
    p = urllib.parse.urlparse(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Enter a full address starting with http:// or https://")
    for info in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80)):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("That address is not allowed.")
    return url.strip()

def do_uptime(text):
    try:
        url = safe_url(text)
    except Exception as e:
        return "error", str(e)
    start = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "UltraTech-Worker/1.0"})
        with OPENER.open(req, timeout=10) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:
        return "done", f"DOWN: {url}\nReason: {str(e)[:120]}"
    ms = int((time.time() - start) * 1000)
    return "done", f"{'UP' if code < 400 else 'DOWN'}: {url}\nStatus: {code}\nResponse time: {ms} ms"

def do_notify(user_id, text):
    if not (TG_TOKEN and TG_CHAT):
        return "error", "Telegram is not configured on the worker."
    recent = [t for t in notify_times.get(user_id, []) if t > time.time() - 3600]
    if len(recent) >= 5:
        return "error", "Limit reached: 5 alerts per hour."
    data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": f"Ultra Tech alert: {text[:300]}"}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data), timeout=15)
    except Exception as e:
        return "error", f"Telegram failed: {str(e)[:100]}"
    notify_times[user_id] = recent + [time.time()]
    return "done", "Alert sent."

def handle(row):
    text = (row.get("input") or {}).get("text", "")
    if row["bot"] == "uptime":
        return do_uptime(text)
    if row["bot"] == "notify":
        return do_notify(row["user_id"], text)
    return "error", "Unknown bot."

def main():
    if not (SB and KEY):
        sys.exit("Set SUPABASE_URL and SUPABASE_SERVICE_KEY first. See SETUP.md.")
    duration = int(sys.argv[sys.argv.index("--duration") + 1]) if "--duration" in sys.argv else 0
    stop_at = time.time() + duration if duration else None
    print("worker started", flush=True)
    kind = "secret key (sb_secret_)" if KEY.startswith("sb_secret_") else "PUBLISHABLE key (wrong one!)" if KEY.startswith("sb_publishable_") else "legacy JWT" if KEY.startswith("eyJ") else "UNKNOWN format"
    print(f"check: url host={urllib.parse.urlparse(SB).hostname} key type={kind} key length={len(KEY)}", flush=True)
    last_err = None
    while stop_at is None or time.time() < stop_at:
        try:
            rows = rest("GET", "dispatches?status=eq.pending&order=id.asc&limit=10") or []
            for row in rows:
                status, result = handle(row)
                rest("PATCH", f"dispatches?id=eq.{row['id']}", {"status": status, "result": result})
                print(f"{row['bot']} #{row['id']} -> {status}", flush=True)
            last_err = None
        except Exception as e:
            msg = str(e)
            if isinstance(e, urllib.error.HTTPError):
                try:
                    msg += " | " + e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
            if msg != last_err:          # log each new error once, not every 4 seconds
                print("poll failed:", msg, flush=True)
                last_err = msg
            time.sleep(10)
        time.sleep(4)
    print("worker finished", flush=True)

if __name__ == "__main__":
    main()


