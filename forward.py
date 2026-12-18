import os, json, time, requests
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# تلاش مجدد برای قطعی‌های لحظه‌ای هنگام گرفتن پست‌ها و فایل‌ها
S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(
    total=5, backoff_factor=2, status_forcelist=[502, 503, 504])))
_get = S.get

def rget(url, **kw):
    kw.setdefault("timeout", 60)
    return _get(url, **kw)

requests.get = rget

TG = os.environ["TG_TOKEN"]
BT = os.environ["BALE_TOKEN"]
RT = os.environ.get("RUBIKA_TOKEN", "")
tg = f"https://api.telegram.org/bot{TG}"
bale = f"https://tapi.bale.ai/bot{BT}"
rub = f"https://botapi.rubika.ir/v3/{RT}"
MAX_WAIT = 900  # حداکثر صبر برای ویرایش پست‌یار (عکس و ویدیو)
SETTLE = 60     # صبر برای کامل شدن آلبوم‌های بدون ویرایش

# مسیر هر کانال تلگرام (آیدی کانال تلگرام با حروف کوچک)
ROUTES = {
    "veyma_collection": {
        "prefix": "",
        "bale": os.environ["BALE_CHAT"],
        "rubika": os.environ.get("RUBIKA_CHAT", ""),
        "bale_fix": {"@iman_tavakoli": "@iman_tavakolii"},
        "rubika_fix": {"@vahid_abasiii": "@vahiid_abasii",
                       "@iman_tavakoli": "@iman_tavakolii"},
    },
}

def fix(t, table):
    for a, b in table.items():
        t = t.replace(a, b)
    return t

KINDS = [("photo", "sendPhoto", "Image"), ("video", "sendVideo", "Video"),
         ("document", "sendDocument", "File"), ("audio", "sendAudio", "Music"),
         ("voice", "sendVoice", "Voice"), ("animation", "sendAnimation", "Gif")]
MAP_FILE = "map.json"

try:
    with open(MAP_FILE) as f:
        MAP = json.load(f)
except Exception:
    MAP = {}

def mk(route, p):
    return route["prefix"] + str(p["message_id"])

def route_of(p):
    c = p["chat"]
    return (ROUTES.get((c.get("username") or "").lower())
            or ROUTES.get(str(c["id"])))

def bale_send(chat, key, method, text, name, data, reply):
    last = None
    for attempt in range(3):
        payload = {"chat_id": chat}
        if reply:
            payload["reply_to_message_id"] = reply
        try:
            if key is None:
                payload["text"] = text
                r = requests.post(f"{bale}/sendMessage", json=payload,
                                  timeout=120)
            else:
                payload["caption"] = text
                r = requests.post(f"{bale}/{method}", data=payload,
                                  files={key: (name, data)}, timeout=120)
            print("bale", chat, r.status_code, r.text[:300])
            j = r.json()
            if j.get("ok"):
                return j["result"]["message_id"]
            last = j
        except Exception as e:
            print("bale exception:", e)
            last = e
        time.sleep(3 * (attempt + 1))
    raise Exception(last)

def bale_album(chat, items, caption, reply):
    media, files = [], {}
    for i, (p, d) in enumerate(items):
        key, method, rtype, name, data = d
        att = f"f{i}"
        m = {"type": "photo" if key == "photo" else "video",
             "media": f"attach://{att}"}
        if i == 0 and caption:
            m["caption"] = caption
        media.append(m)
        files[att] = (name, data)
    payload = {"chat_id": chat, "media": json.dumps(media)}
    if reply:
        payload["reply_to_message_id"] = reply
    r = requests.post(f"{bale}/sendMediaGroup", data=payload, files=files,
                      timeout=180)
    print("bale album", chat, r.status_code, r.text[:300])
    j = r.json()
    if not j.get("ok"):
        raise Exception(j)
    return [m["message_id"] for m in j["result"]]

# سرور آپلود روبیکا از GitHub بسته است؛ پروکسی‌های ایرانی رایگان
# فقط برای آپلود فایل استفاده می‌شوند (ترافیک HTTPS رمزنگاری‌شده می‌ماند)
PROXY_SRC = ("https://raw.githubusercontent.com/proxifly/free-proxy-list/"
             "main/proxies/countries/IR/data.txt")
_good = {}

def good_proxies(host_url):
    if host_url in _good:
        return _good[host_url]
    _good[host_url] = []
    try:
        txt = requests.request("GET", PROXY_SRC, timeout=30).text
    except Exception as e:
        print("proxy list error:", str(e)[:100])
        return []
    cands = []
    for l in txt.splitlines():
        l = l.strip()
        if not l:
            continue
        if "://" not in l:
            l = "http://" + l
        if l.startswith("http"):
            cands.append(l)

    def t(p):
        try:
            requests.request("GET", host_url,
                             proxies={"http": p, "https": p}, timeout=10)
            return p
        except Exception:
            return None

    with ThreadPoolExecutor(30) as ex:
        _good[host_url] = [p for p in ex.map(t, cands) if p]
    print("good proxies:", len(_good[host_url]), "of", len(cands))
    return _good[host_url]

def rubika_upload(url, name, data):
    try:
        return requests.post(url, files={"file": (name, data)},
                             timeout=(5, 300)).json()
    except Exception as e:
        print("direct upload failed:", str(e)[:80])
    host = "/".join(url.split("/")[:3]) + "/"
    last = None
    for p in good_proxies(host):
        try:
            r = requests.post(url, files={"file": (name, data)},
                              proxies={"http": p, "https": p},
                              timeout=(10, 300))
            j = r.json()
            print("uploaded via proxy", p)
            return j
        except Exception as e:
            print("proxy upload failed", p, str(e)[:60])
            last = e
    raise Exception(last or "no working proxy")

def rubika_send(chat, rtype, text, name, data, reply):
    if not (RT and chat):
        return None
    last = None
    for attempt in range(4):
        try:
            if rtype is None:
                body = {"chat_id": chat, "text": text}
                if reply:
                    body["reply_to_message_id"] = reply
                r = requests.post(f"{rub}/sendMessage", json=body,
                                  timeout=(15, 120))
            else:
                # هر تلاش یک آدرس آپلود تازه می‌گیرد
                u = requests.post(f"{rub}/requestSendFile",
                                  json={"type": rtype},
                                  timeout=(15, 60)).json()
                print("rubika upload host:", u["data"]["upload_url"][:40])
                up = rubika_upload(u["data"]["upload_url"], name, data)
                body = {"chat_id": chat, "file_id": up["data"]["file_id"],
                        "text": text}
                if reply:
                    body["reply_to_message_id"] = reply
                r = requests.post(f"{rub}/sendFile", json=body,
                                  timeout=(15, 120))
            print("rubika", r.status_code, r.text[:200])
            j = r.json()
            if j.get("status") == "OK":
                return j["data"].get("message_id")
            last = j
        except Exception as e:
            print("rubika exception:", str(e)[:200])
            last = e
        time.sleep(5)
    raise Exception(last)

def run(fn, *a):
    reply = a[-1]
    try:
        return fn(*a)
    except Exception as e:
        print(fn.__name__, "error:", e)
        if reply:
            try:
                return fn(*a[:-1], None)
            except Exception as e2:
                print(fn.__name__, "retry error:", e2)
    return None

def download(p):
    for k, m, t in KINDS:
        if k in p:
            obj = p[k][-1] if k == "photo" else p[k]
            info = requests.get(f"{tg}/getFile",
                                params={"file_id": obj["file_id"]}).json()
            if not info.get("ok"):
                print("file error", info.get("description"))
                return None
            path = info["result"]["file_path"]
            data = requests.get(
                f"https://api.telegram.org/file/bot{TG}/{path}").content
            return k, m, t, os.path.basename(path), data
    return None

def handle(p, route):
    text = p.get("text") or p.get("caption") or ""
    rt = p.get("reply_to_message")
    prev = MAP.get(route["prefix"] + str(rt["message_id"]), {}) if rt else {}
    d = download(p)
    if d is None:
        if not p.get("text"):
            print("unsupported or download failed")
            return
        key = method = rtype = name = data = None
    else:
        key, method, rtype, name, data = d
    b = run(bale_send, route["bale"], key, method,
            fix(text, route["bale_fix"]), name, data, prev.get("bale"))
    r = run(rubika_send, route["rubika"], rtype,
            fix(text, route["rubika_fix"]), name, data, prev.get("rubika"))
    MAP[mk(route, p)] = {"bale": b, "rubika": r}

def handle_group(posts, route):
    posts = sorted(posts, key=lambda x: x["message_id"])
    caption = ""
    for p in posts:
        if p.get("caption"):
            caption = p["caption"]
    rt = next((p["reply_to_message"] for p in posts
               if p.get("reply_to_message")), None)
    prev = MAP.get(route["prefix"] + str(rt["message_id"]), {}) if rt else {}
    items = []
    for p in posts:
        d = download(p)
        if d:
            items.append((p, d))
    if not items:
        print("group: nothing to send")
        return
    n = len(items)
    bale_ids = [None] * n
    rubika_ids = [None] * n

    cap_b = fix(caption, route["bale_fix"])
    done = False
    if n >= 2 and all(d[0] in ("photo", "video") for _, d in items):
        try:
            ids = bale_album(route["bale"], items, cap_b, prev.get("bale"))
            bale_ids = (ids + [None] * n)[:n]
            done = True
        except Exception as e:
            print("bale album failed, sending one by one:", e)
    if not done:
        for i, (p, d) in enumerate(items):
            key, method, rtype, name, data = d
            text = cap_b if i == n - 1 else ""
            bale_ids[i] = run(bale_send, route["bale"], key, method, text,
                              name, data,
                              prev.get("bale") if i == 0 else None)

    cap_r = fix(caption, route["rubika_fix"])
    for i, (p, d) in enumerate(items):
        key, method, rtype, name, data = d
        text = cap_r if i == n - 1 else ""
        rubika_ids[i] = run(rubika_send, route["rubika"], rtype, text,
                            name, data,
                            prev.get("rubika") if i == 0 else None)

    for i, (p, d) in enumerate(items):
        MAP[mk(route, p)] = {"bale": bale_ids[i], "rubika": rubika_ids[i]}

def needs_edit(p):
    return bool(p.get("photo") or p.get("video"))

allowed = '["channel_post","edited_channel_post"]'
ups = requests.get(f"{tg}/getUpdates",
                   params={"allowed_updates": allowed}).json().get("result", [])

latest, first_uid, edited = {}, {}, set()
for u in ups:
    p = u.get("channel_post") or u.get("edited_channel_post")
    if not p:
        continue
    uid = f"{p['chat']['id']}:{p['message_id']}"
    latest[uid] = p
    if u.get("edited_channel_post"):
        edited.add(uid)
    first_uid.setdefault(uid, u["update_id"])

groups, singles = {}, []
for uid, p in latest.items():
    if route_of(p) is None:
        continue
    gid = p.get("media_group_id")
    if gid:
        groups.setdefault((p["chat"]["id"], gid), []).append(p)
    else:
        singles.append((uid, p))

now = time.time()
pending = []

for uid, p in singles:
    route = route_of(p)
    if mk(route, p) in MAP:
        continue
    if uid not in edited and needs_edit(p) and now - p["date"] < MAX_WAIT:
        pending.append(first_uid[uid])
        continue
    handle(p, route)

for (cid, gid), posts in groups.items():
    route = route_of(posts[0])
    uids = [f"{cid}:{p['message_id']}" for p in posts]
    if all(mk(route, p) in MAP for p in posts):
        continue
    newest = max(p["date"] for p in posts)
    if not any(u in edited for u in uids):
        wait = MAX_WAIT if any(needs_edit(p) for p in posts) else SETTLE
        if now - newest < wait:
            pending.extend(first_uid[u] for u in uids)
            continue
    handle_group([p for p in posts if mk(route, p) not in MAP], route)

if ups:
    offset = min(pending) if pending else ups[-1]["update_id"] + 1
    requests.get(f"{tg}/getUpdates",
                 params={"offset": offset, "allowed_updates": allowed})

keys = list(MAP)[-500:]
with open(MAP_FILE, "w") as f:
    json.dump({k: MAP[k] for k in keys}, f)
