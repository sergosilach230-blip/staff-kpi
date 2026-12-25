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


def load(month, staff=None):
    out = {c: {} for c in COLS}
    for c, i, b in q("SELECT col,id,body FROM docs WHERE col IN('staff','rules','conf','pages','traffic') OR month IN(?,'*')", month):
        out[c][i] = json.loads(b)
    if staff:  # сотруднику отдаём только его задачи, отметки, штрафы и бонусы; правила и трафик видны всем, оклады никому
        mine = {c: {i: d for i, d in out[c].items() if d.get("staff") == staff} for c in ("tasks", "done", "events")}
        out = {c: out[c] if c in ("pages", "traffic", "rules", "conf") else mine.get(c, {}) for c in COLS}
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
            return self.tick(d) if p == "/api/put" else self.send(403, {"e": "no"})
        if not self.who():
            return self.send(401, {"e": "login"})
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

    def tick(self, d):
        """Сотрудник может только поставить или снять свою отметку, и только за сегодня."""
        s, i = self.employee(), str(d.get("id", ""))
        if not s:
            return self.send(401, {"e": "link"})
        day, tid = today(), i[:-11]
        t = get("tasks", tid) if d.get("col") == "done" and i.endswith("_" + day) else None
        if not t or t.get("staff") != s:
            return self.send(400, {"e": "bad"})
        v = d.get("data")
        if v is None:
            put("done", i, None)
            return self.send(200, {})
        a, z = (str(v.get(k, "")) for k in ("from", "to")) if isinstance(v, dict) else ("", "")
        hm = r"([01]\d|2[0-3]):[0-5]\d"
        doc = {"task": tid, "staff": s, "date": day, "month": day[:7], "from": a}
        if not re.fullmatch(hm, a):
            return self.send(400, {"e": "time"})
        if v.get("go"):
            doc["go"] = True
        elif re.fullmatch(hm, z) and z >= a:
            doc.update(to=z, at=int(time.time() * 1000))
        else:
            return self.send(400, {"e": "time"})
        put("done", i, doc)
        self.send(200, {})


if __name__ == "__main__":
    seed()
    threading.Thread(target=backups, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8000))), H).serve_forever()
