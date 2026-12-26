"""Сайт «Штрафы и КПД»: вход по паролю, личные ссылки сотрудников, база SQLite. Без внешних библиотек."""
import datetime, hashlib, hmac, json, os, re, secrets, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", "/data")
SECRET = os.environ["SECRET"].encode()
USERS = {"owner": os.environ["OWNER_PASSWORD"], "boss": os.environ["BOSS_PASSWORD"]}
TZ = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Tashkent"))
SECURE = os.environ.get("INSECURE") != "1"
COLS = ("staff", "rules", "conf", "events", "months", "tasks", "done", "pages", "traffic")
ID = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
LIFE = 30 * 86400
lock = threading.Lock()
os.makedirs(DATA, exist_ok=True)
db = sqlite3.connect(os.path.join(DATA, "kpi.db"), check_same_thread=False, isolation_level=None)
db.execute("PRAGMA journal_mode=WAL")
db.execute("CREATE TABLE IF NOT EXISTS docs(col TEXT, id TEXT, month TEXT, body TEXT, PRIMARY KEY(col,id))")
db.execute("CREATE TABLE IF NOT EXISTS links(staff TEXT PRIMARY KEY, token TEXT UNIQUE)")
db.execute("CREATE TABLE IF NOT EXISTS pins(staff TEXT PRIMARY KEY, salt TEXT, hash TEXT)")
fails = {}
actlock = threading.Lock()
with open(os.path.join(HERE, "index.html"), "rb") as _f:
    VERSION = hashlib.sha256(_f.read()).hexdigest()[:12]


def q(sql, *a):
    with lock:
        return db.execute(sql, a).fetchall()


def today():
    return datetime.datetime.now(TZ).date().isoformat()


def get(col, i):
    r = q("SELECT body FROM docs WHERE col=? AND id=?", col, i)
    return json.loads(r[0][0]) if r else None


def put(col, i, v):
    if v is None:
        q("DELETE FROM docs WHERE col=? AND id=?", col, i)
    else:
        q("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", col, i, str(v.get("month", "")), json.dumps(v, ensure_ascii=False))


def prev(month):
    y, m = int(month[:4]), int(month[5:])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def load(month, staff=None):
    out = {c: {} for c in COLS}
    for c, i, b in q("SELECT col,id,body FROM docs WHERE col IN('staff','rules','conf','pages','traffic') OR month=? OR month='*' OR (col IN('tasks','done') AND month=?)", month, prev(month)):
        out[c][i] = json.loads(b)
    if staff:  # сотруднику отдаём только его задачи, отметки, штрафы и бонусы; правила и трафик видны всем, оклады никому
        mine = {c: {i: d for i, d in out[c].items() if d.get("staff") == staff} for c in ("tasks", "done", "events")}
        out = {c: out[c] if c in ("pages", "traffic", "rules", "conf") else mine.get(c, {}) for c in COLS}
    out["v"] = VERSION
    return out


def norm(s):
    return " ".join(str(s).lower().replace("ё", "е").split())


def pin_hash(code, salt):
    return hashlib.pbkdf2_hmac("sha256", code.encode(), SECRET + salt.encode(), 200000).hex()


def team_ok(t):
    x = (get("conf", "team") or {}).get("token")
    return isinstance(x, str) and len(x) >= 20 and hmac.compare_digest(x.encode(), str(t).encode())


def tries(key, limit, add=False):
    """Сколько раз ошиблись за 15 минут: True, если лимит исчерпан."""
    now = time.time()
    with lock:
        f = [t for t in fails.get(key, []) if t > now - 900]
        if add:
            f.append(now)
        if f:
            fails[key] = f
        return len(f) >= limit


def sign(s):
    return hmac.new(SECRET, s.encode(), hashlib.sha256).hexdigest()


def seed():
    names = [n.strip() for n in os.environ.get("STAFF", "").split(",") if n.strip()]
    if names and not q("SELECT 1 FROM docs WHERE col='staff' LIMIT 1"):
        for n in names:
            put("staff", "s" + secrets.token_hex(5), {"name": n[:80], "role": "", "salary": 0, "kpiPay": 0, "goals": [], "active": True, "since": today()[:7], "until": "", "left": ""})


def backups():
    d = os.path.join(DATA, "backup")
    os.makedirs(d, exist_ok=True)
    while True:
        p = os.path.join(d, f"kpi-{today()}.db")
        try:
            if not os.path.exists(p):
                b = sqlite3.connect(p)
                with lock:
                    db.backup(b)
                b.close()
                for f in sorted(os.listdir(d))[:-14]:
                    os.remove(os.path.join(d, f))
        except Exception as e:
            print("backup:", e, flush=True)
        time.sleep(3600)


class H(BaseHTTPRequestHandler):
    server_version = "kpi"
    sys_version = ""
    timeout = 30

    def log_message(self, *a):  # ссылки сотрудников не должны попадать в журнал
        pass

    def send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                     ("X-Robots-Tag", "noindex, nofollow"), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def page(self, name):
        with open(os.path.join(HERE, name), "rb") as f:
            self.send(200, f.read(), "text/html; charset=utf-8")

    def who(self):
        m = re.search(r"(?:^|;\s*)kpi=([a-z]+)\.(\d+)\.([0-9a-f]{64})", self.headers.get("Cookie", ""))
        if m and m[1] in USERS and int(m[2]) > time.time() and hmac.compare_digest(sign(f"{m[1]}.{m[2]}.{USERS[m[1]]}"), m[3]):
            return m[1]

    def employee(self):
        t = self.headers.get("X-Link", "")
        r = q("SELECT staff FROM links WHERE token=?", t) if t else []
        s = get("staff", r[0][0]) if r else None
        if s and s.get("active") is not False:
            return r[0][0]

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self.page("index.html" if self.who() else "login.html")
        if re.fullmatch(r"/t/[A-Za-z0-9_-]{20,60}", u.path):
            return self.page("index.html")
        if u.path.startswith("/k/"):
            return self.page("join.html") if team_ok(u.path[3:]) else self.send(404, "Ссылка не работает. Попросите у руководителя новую.".encode(), "text/plain; charset=utf-8")
        if u.path == "/api/all":
            m = parse_qs(u.query).get("month", [""])[0]
            if not re.fullmatch(r"\d{4}-\d\d", m):
                return self.send(400, {"e": "month"})
            if self.headers.get("X-Link"):
                s = self.employee()
                return self.send(200, load(m, s)) if s else self.send(401, {"e": "link"})
            return self.send(200, load(m)) if self.who() else self.send(401, {"e": "login"})
        self.send(404, {"e": "not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 262144:
                return self.send(413, {"e": "size"})
            d = json.loads(self.rfile.read(n))
            assert isinstance(d, dict)
        except Exception:
            return self.send(400, {"e": "json"})
        # заголовок нельзя отправить с чужого сайта: защита от подделки запросов
        if self.headers.get("X-App") != "kpi":
            return self.send(403, {"e": "app"})
        p = urlparse(self.path).path
        if p == "/api/login":
            return self.login(str(d.get("password", "")))
        if p == "/api/join":
            return self.join(d)
        if p == "/api/logout":
            return self.send(200, {}, extra=[("Set-Cookie", "kpi=; Path=/; Max-Age=0")])
        if self.headers.get("X-Link"):
            return self.act(d) if p == "/api/act" else self.send(403, {"e": "no"})
        if not self.who():
            return self.send(401, {"e": "login"})
        if p == "/api/act":
            return self.act(d, admin=True)
        if p == "/api/put":
            c, i, v = d.get("col"), str(d.get("id", "")), d.get("data")
            if c not in COLS or not ID.match(i) or not (v is None or isinstance(v, dict)):
                return self.send(400, {"e": "bad"})
            put(c, i, v)
            return self.send(200, {})
        if p == "/api/link":
            s = str(d.get("staff", ""))
            if not get("staff", s):
                return self.send(400, {"e": "staff"})
            if d.get("reset"):
                q("DELETE FROM links WHERE staff=?", s)
                q("DELETE FROM pins WHERE staff=?", s)
            q("INSERT OR IGNORE INTO links VALUES(?,?)", s, secrets.token_urlsafe(24))
            return self.send(200, {"token": q("SELECT token FROM links WHERE staff=?", s)[0][0]})
        self.send(404, {"e": "not found"})

    def login(self, pw):
        ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[-1].strip()
        now = time.time()
        with lock:
            for k in [k for k, v in fails.items() if v[-1] < now - 900]:
                del fails[k]
            f = [t for t in fails.get(ip, []) if t > now - 900]
        if len(f) >= 10:
            return self.send(429, {"e": "wait"})
        u = next((u for u, x in USERS.items() if hmac.compare_digest(x.encode(), pw.strip().encode())), None)
        if not u:
            with lock:
                fails[ip] = f + [now]
            return self.send(401, {"e": "password"})
        exp = int(now) + LIFE
        c = f"kpi={u}.{exp}.{sign(f'{u}.{exp}.{USERS[u]}')}; Path=/; Max-Age={LIFE}; HttpOnly; SameSite=Lax" + ("; Secure" if SECURE else "")
        self.send(200, {}, extra=[("Set-Cookie", c)])

    def join(self, d):
        """Вход по общей ссылке: имя и код из 4 цифр. В первый раз сотрудник придумывает код сам."""
        ip = "ip:" + (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[-1].strip()
        name, code = norm(d.get("name", "")), str(d.get("code", ""))
        if not team_ok(d.get("token", "")):
            return self.send(403, {"e": "link"})
        if tries(ip, 40):
            return self.send(429, {"e": "wait"})
        ids = [i for i, b in q("SELECT id,body FROM docs WHERE col='staff'") for v in [json.loads(b)] if v.get("active") is not False and norm(v.get("name", "")) == name]
        if len(ids) != 1:
            tries(ip, 40, True)
            return self.send(404, {"e": "name"})
        s = ids[0]
        pin = q("SELECT salt,hash FROM pins WHERE staff=?", s)
        if not code:
            return self.send(200, {"known": bool(pin)})
        if not re.fullmatch(r"[0-9]{4}", code):
            return self.send(400, {"e": "code"})
        if not pin:
            salt = secrets.token_hex(8)
            q("INSERT OR IGNORE INTO pins VALUES(?,?,?)", s, salt, pin_hash(code, salt))
            pin = q("SELECT salt,hash FROM pins WHERE staff=?", s)
        if tries("pin:" + s, 6):
            return self.send(429, {"e": "wait"})
        if not hmac.compare_digest(pin_hash(code, pin[0][0]), pin[0][1]):
            tries("pin:" + s, 6, True)
            return self.send(401, {"e": "code"})
        q("INSERT OR IGNORE INTO links VALUES(?,?)", s, secrets.token_urlsafe(24))
        self.send(200, {"token": q("SELECT token FROM links WHERE staff=?", s)[0][0]})

    def act(self, d, admin=False):
        """Начать, пауза, готово, снять отметку. Время всегда ставит сервер, сотрудник его не вводит."""
        staff = None if admin else self.employee()
        if not admin and not staff:
            return self.send(401, {"e": "link"})
        m, a = re.fullmatch(r"([A-Za-z0-9_-]{1,100})_(\d{4}-\d\d-\d\d)", str(d.get("id", ""))), d.get("act")
        t = get("tasks", m[1]) if m else None
        if not t or a not in ("start", "pause", "done", "undo") or (staff and t.get("staff") != staff):
            return self.send(400, {"e": "bad"})
        key, tid, day, now = m[0], m[1], m[2], int(time.time() * 1000)
        with actlock:
            x = get("done", key)
            fits = t.get("date", "") <= day <= today() if t.get("rep") else day == t.get("date") and day <= today()
            # повторяющуюся задачу прошлого дня сотрудник может только закончить, но не начать заново
            if not x and (a in ("pause", "undo") or not fits or (staff and t.get("rep") and day != today())):
                return self.send(400, {"e": "day"})
            x = x or {"task": tid, "staff": t["staff"], "date": day, "month": day[:7], "go": True, "seg": []}
            if "seg" not in x:  # отметки старого вида, где время вписывали руками
                ms = lambda h: int(datetime.datetime.fromisoformat(f"{day}T{h}").replace(tzinfo=TZ).timestamp() * 1000)
                x["seg"] = [[ms(x["from"]), None if x.get("go") else ms(x["to"])]] if x.get("from") else []
                x.pop("from", None)
                x.pop("to", None)
            run = next((s for s in x["seg"] if s[1] is None), None)
            if a == "undo":
                at = x.get("at")
                if x.get("go") or (staff and (not at or datetime.datetime.fromtimestamp(at / 1000, TZ).date().isoformat() != today())):
                    return self.send(400, {"e": "undo"})
                x["go"] = True
                x.pop("at", None)
                x.pop("fix", None)
                put("done", key, x if x["seg"] else None)
                return self.send(200, {})
            if not x.get("go"):
                return self.send(400, {"e": "finished"})
            if a == "start" and not run:
                x["seg"].append([now, None])
            if a != "start" and run:
                run[1] = max(now, run[0])
            if a == "done":
                x.pop("go")
                x["at"] = now
            put("done", key, x)
        self.send(200, {})


if __name__ == "__main__":
    seed()
    threading.Thread(target=backups, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8000))), H).serve_forever()
