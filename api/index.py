import os, json, requests, html, time, hmac
from flask import Flask, request, jsonify
app = Flask(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = os.environ.get("ADMIN_ID", "")
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "")
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
SUPPORT = "@hamedanany"
API = f"https://api.telegram.org/bot{BOT_TOKEN}"
VOD_NUMBER = "01001399284"
ETS_NUMBER = "01116335907"

MEM = {}
RATE = {}
REDIS_DOWN = False
try:
    from upstash_redis import Redis
    redis = Redis(url=UPSTASH_URL, token=UPSTASH_TOKEN) if UPSTASH_URL and UPSTASH_TOKEN else None
except:
    redis = None

KNOWN_PLATFORMS = ["Instagram","TikTok","【entity-Facebook¦canonical_name=Facebook】","YouTube","Telegram","WhatsApp","X","【entity-Spotify¦canonical_name=Spotify】","Kwai","Snapchat","Threads"]

def clean_cat_name(raw):
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return s
    # لو الاسم فيه تنسيق بايظ من النسخ القديم، رجع الاسم الصح
    if "entity" in s or "【" in s or "】" in s or "¦" in s:
        low = s.lower()
        for known in KNOWN_PLATFORMS:
            if known.lower() in low:
                return known
        # لو مش منصة معروفة، شيل الرموز
        s = s.replace("【","").replace("】","").replace("¦"," ").replace("entity-","").replace("canonical_name=","").strip()
        return s
    # شيل المسافة اللي في الاول والاخر
    s = s.strip()
    # طابق مع المنصات المعروفة من غير حساسية لحالة الحروف
    for known in KNOWN_PLATFORMS:
        if s.lower() == known.lower():
            return known
    return s

def clean_sub_name(raw):
    if raw is None:
        return "عام"
    s = str(raw).strip()
    if not s:
        return "عام"
    if "entity" in s or "【" in s:
        s = s.replace("【","").replace("】","").replace("¦"," ").strip()
    return s

def clean_callback_data(data):
    if not data:
        return data
    if "entity" in data or "【" in data:
        # مثال: cat:اسم بايظ -> cat:【entity-Facebook¦canonical_name=Facebook】
        if ":" not in data:
            return data
        prefix, rest = data.split(":",1)
        sub_part = ""
        if "|" in rest:
            cat_part, sub_part = rest.split("|",1)
        else:
            cat_part = rest
        cat_clean = clean_cat_name(cat_part)
        # لو لسه بايظ، دور على منصة معروفة جواه
        if cat_clean != cat_part:
            pass
        if sub_part:
            return f"{prefix}:{cat_clean}|{clean_sub_name(sub_part)}"
        return f"{prefix}:{cat_clean}"
    return data

def is_admin(uid):
    return str(ADMIN_ID) != "" and str(uid) == str(ADMIN_ID)

def esc(s):
    return html.escape(str(s), quote=False) if s is not None else ""

def check_rate(uid):
    now = time.time()
    last = RATE.get(str(uid), 0)
    if now - last < 0.7:
        return False
    RATE[str(uid)] = now
    return True

def valid_amount(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except:
        return None

def valid_int(x):
    try:
        v = int(float(x))
        return v if v > 0 else None
    except:
        return None

def db_get(k, d=None):
    global REDIS_DOWN
    if REDIS_DOWN or not redis:
        return MEM.get(k, d)
    try:
        v = redis.get(k)
        if v is None:
            return d
        if isinstance(v, bytes):
            v = v.decode()
        if isinstance(v, str):
            try:
                return json.loads(v)
            except:
                return v
        return v
    except:
        REDIS_DOWN = True
        return MEM.get(k, d)

def db_set(k, v):
    global REDIS_DOWN
    MEM[k] = v
    if REDIS_DOWN or not redis:
        return
    try:
        redis.set(k, json.dumps(v, ensure_ascii=False))
    except:
        REDIS_DOWN = True

def wipe_all():
    users = get_users()
    for uid in list(users.keys()):
        db_set(f"boost:bal:{uid}", 0)
    db_set("boost:services", [])
    db_set("boost:custom_cats", {})
    db_set("boost:hidden_cats", [])
    db_set("boost:deleted_cats", [])
    db_set("boost:orders", [])
    db_set("boost:topups", [])
    db_set("boost:users", {})
    db_set("boost:subcats", {})

# اسماء نضيفة من غير مسافات ولا تنسيق
CAT_EMOJI = {"Instagram":"📸","TikTok":"🎶","【entity-Facebook¦canonical_name=Facebook】":"👥","YouTube":"▶","Telegram":"✈","WhatsApp":"💬","X":"𝕏","【entity-Spotify¦canonical_name=Spotify】":"🎵","Kwai":"🎬","Snapchat":"👻","Threads":"🧵"}

DEFAULT_SUBCATS = {
    "【entity-Facebook¦canonical_name=Facebook】": ["زيادة متابعين","زيادة لايكات","زيادة ريأكت","زيادة مشاهدات","زيادة تعليقات","زيادة مشاركات"],
    "Instagram": ["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات","زيادة حفظ","زيادة مشاهدات ريلز"],
    "TikTok": ["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات","زيادة مشاركات"],
    "YouTube": ["زيادة مشتركين","زيادة مشاهدات","زيادة لايكات","زيادة تعليقات"],
    "Telegram": ["زيادة اعضاء","زيادة مشاهدات","زيادة ريأكت","زيادة تفاعل"],
    "WhatsApp": ["زيادة اعضاء قناة","زيادة مشاهدات"],
    "X": ["زيادة متابعين","زيادة لايكات","زيادة ريتويت","زيادة مشاهدات"],
    "【entity-Spotify¦canonical_name=Spotify】": ["زيادة مستمعين","زيادة متابعين","زيادة تشغيل"],
    "Kwai": ["زيادة متابعين","زيادة لايكات","زيادة مشاهدات"],
    "Snapchat": ["زيادة متابعين","زيادة مشاهدات"],
    "Threads": ["زيادة متابعين","زيادة لايكات","زيادة ردود"],
}

def get_services():
    p = db_get("boost:services", [])
    if not isinstance(p, list):
        return []
    cleaned = []
    changed = False
    for x in p:
        if not isinstance(x, dict):
            continue
        if x.get("cat") and x.get("name"):
            orig_cat = x.get("cat")
            new_cat = clean_cat_name(orig_cat)
            if new_cat != orig_cat:
                x["cat"] = new_cat
                changed = True
            if "active" not in x:
                x["active"] = True
            if "min" not in x:
                x["min"] = 100
            if "max" not in x:
                x["max"] = 10000
            if not x.get("subcat"):
                x["subcat"] = "عام"
            else:
                nc = clean_sub_name(x.get("subcat"))
                if nc != x.get("subcat"):
                    x["subcat"] = nc
                    changed = True
            cleaned.append(x)
    if changed:
        db_set("boost:services", cleaned)
    return cleaned

def save_services(p):
    db_set("boost:services", p)

def get_hidden_cats():
    v = db_get("boost:hidden_cats", [])
    if not isinstance(v, list):
        return []
    return [clean_cat_name(x) for x in v]

def save_hidden_cats(v):
    db_set("boost:hidden_cats", [clean_cat_name(x) for x in v])

def get_custom_cats():
    v = db_get("boost:custom_cats", {})
    if not isinstance(v, dict):
        return {}
    out = {}
    for k, val in v.items():
        ck = clean_cat_name(k)
        if ck and ck not in out:
            out[ck] = val
    return out

def save_custom_cats(v):
    out = {}
    for k, val in v.items():
        ck = clean_cat_name(k)
        if ck:
            out[ck] = val
    db_set("boost:custom_cats", out)

def get_deleted_cats():
    v = db_get("boost:deleted_cats", [])
    if not isinstance(v, list):
        return []
    return [clean_cat_name(x) for x in v]

def save_deleted_cats(v):
    db_set("boost:deleted_cats", [clean_cat_name(x) for x in v])

def cat_emoji(c):
    c = clean_cat_name(c)
    cc = get_custom_cats()
    if c in cc:
        return cc[c]
    return CAT_EMOJI.get(c, '📦')

def get_all_cats():
    cats = []
    for c in CAT_EMOJI.keys():
        cc = clean_cat_name(c)
        if cc not in cats:
            cats.append(cc)
    for p in get_services():
        cc = clean_cat_name(p["cat"])
        if cc not in cats:
            cats.append(cc)
    for c in get_custom_cats():
        cc = clean_cat_name(c)
        if cc not in cats:
            cats.append(cc)
    deleted = get_deleted_cats()
    cats = [c for c in cats if c not in deleted and c != ""]
    return cats

def find_cat(raw, include_hidden=False):
    if not raw:
        return None
    t = clean_cat_name(raw)
    low = t.lower()
    mapping = {
        "tiktok":"TikTok","tik tok":"TikTok","تيك توك":"TikTok","تك توك":"TikTok",
        "instagram":"Instagram","انستا":"Instagram","انستجرام":"Instagram","insta":"Instagram",
        "facebook":"Facebook","فيسبوك":"Facebook","فيس":"Facebook",
        "youtube":"YouTube","يوتيوب":"YouTube",
        "telegram":"Telegram","تيليجرام":"Telegram","تليجرام":"Telegram",
        "whatsapp":"WhatsApp","واتساب":"WhatsApp",
        "x":"X","تويتر":"X",
        "spotify":"Spotify","سبوتيفاي":"Spotify",
        "kwai":"Kwai","كواي":"Kwai",
        "snapchat":"Snapchat","سناب":"Snapchat",
        "threads":"Threads","ثريدز":"Threads",
    }
    canonical = mapping.get(low, t)
    hidden = get_hidden_cats() if not include_hidden else []
    for c in get_all_cats():
        if c in hidden:
            continue
        if c.lower() == low:
            return c
        if c.lower() == canonical.lower():
            return c
    return None

def get_subcats_data():
    v = db_get("boost:subcats", {})
    if not isinstance(v, dict):
        return {}
    out = {}
    for k, lst in v.items():
        ck = clean_cat_name(k)
        if not ck:
            continue
        if ck not in out:
            out[ck] = lst
        else:
            # دمج لو فيه مفتاحين اتنضفوا لنفس الاسم
            if isinstance(lst, list) and isinstance(out[ck], list):
                out[ck] = out[ck] + lst
    return out

def save_subcats_data(v):
    out = {}
    for k, lst in v.items():
        ck = clean_cat_name(k)
        if ck:
            out[ck] = lst
    db_set("boost:subcats", out)

def get_subcats(cat):
    cat = clean_cat_name(cat)
    data = get_subcats_data()
    lst = []
    if cat in data and isinstance(data[cat], list) and len(data[cat]) > 0:
        for x in data[cat]:
            if isinstance(x, str):
                lst.append({"name": clean_sub_name(x), "emoji": "", "hidden": False})
            elif isinstance(x, dict) and "name" in x:
                if "hidden" not in x:
                    x["hidden"] = False
                if "emoji" not in x:
                    x["emoji"] = ""
                x["name"] = clean_sub_name(x["name"])
                lst.append(x)
    elif cat in DEFAULT_SUBCATS:
        lst = [{"name": n, "emoji": "", "hidden": False} for n in DEFAULT_SUBCATS[cat]]
    else:
        lst = [{"name": "عام", "emoji": "", "hidden": False}]
    # دمج اقسام من الخدمات لو مش موجودة
    names = [s["name"] for s in lst]
    for p in get_services():
        if p["cat"] == cat:
            sc = p.get("subcat") or "عام"
            sc = clean_sub_name(sc)
            if sc not in names:
                lst.append({"name": sc, "emoji": "", "hidden": False})
                names.append(sc)
    # شيل التكرار في الاقسام الفرعية نفسها
    seen = set()
    uniq = []
    for s in lst:
        if s["name"] not in seen:
            seen.add(s["name"])
            uniq.append(s)
    data[cat] = uniq
    save_subcats_data(data)
    return uniq

def subcat_emoji(cat, subname):
    for s in get_subcats(cat):
        if s["name"] == subname:
            return s.get("emoji") or "📌"
    return "📌"

def find_subcat(cat, name):
    if not name:
        return None
    cat = clean_cat_name(cat)
    low = clean_sub_name(name).lower()
    for s in get_subcats(cat):
        if s["name"].lower() == low:
            return s["name"]
    return None

def fix_all_cats():
    fixed = 0
    # خدمات
    services = db_get("boost:services", [])
    if isinstance(services, list):
        for x in services:
            if isinstance(x, dict) and x.get("cat"):
                nc = clean_cat_name(x["cat"])
                if nc != x["cat"]:
                    x["cat"] = nc
                    fixed += 1
                if x.get("subcat"):
                    ns = clean_sub_name(x["subcat"])
                    if ns != x["subcat"]:
                        x["subcat"] = ns
                        fixed += 1
        db_set("boost:services", services)
    # اقسام مخصصة
    cc = db_get("boost:custom_cats", {})
    if isinstance(cc, dict):
        new_cc = {}
        for k, v in cc.items():
            nk = clean_cat_name(k)
            if nk != k:
                fixed += 1
            if nk and nk not in new_cc:
                new_cc[nk] = v
        db_set("boost:custom_cats", new_cc)
    # مخفي ومحذوف
    for key in ["boost:hidden_cats","boost:deleted_cats"]:
        v = db_get(key, [])
        if isinstance(v, list):
            nv = []
            for x in v:
                nx = clean_cat_name(x)
                if nx != x:
                    fixed += 1
                if nx and nx not in nv:
                    nv.append(nx)
            db_set(key, nv)
    # اقسام فرعية
    subdata = db_get("boost:subcats", {})
    if isinstance(subdata, dict):
        new_sub = {}
        for k, lst in subdata.items():
            nk = clean_cat_name(k)
            if nk != k:
                fixed += 1
            if not nk:
                continue
            if nk not in new_sub:
                new_sub[nk] = []
            if isinstance(lst, list):
                for item in lst:
                    if isinstance(item, str):
                        nm = clean_sub_name(item)
                        if nm not in [s.get("name") for s in new_sub[nk] if isinstance(s, dict)]:
                            new_sub[nk].append({"name": nm, "emoji": "", "hidden": False})
                    elif isinstance(item, dict) and "name" in item:
                        nm = clean_sub_name(item["name"])
                        if nm not in [s.get("name") for s in new_sub[nk] if isinstance(s, dict)]:
                            item["name"] = nm
                            new_sub[nk].append(item)
        db_set("boost:subcats", new_sub)
    return fixed

def get_state(uid):
    s = db_get(f"boost:state:{uid}", {})
    return s if isinstance(s, dict) else {}

def save_state(uid, s):
    db_set(f"boost:state:{uid}", s)

def clear_state(uid):
    db_set(f"boost:state:{uid}", {})

def get_orders():
    v = db_get("boost:orders", [])
    return v if isinstance(v, list) else []

def save_orders(v):
    db_set("boost:orders", v)

def get_balance(uid):
    v = db_get(f"boost:bal:{uid}", 0)
    try:
        return float(v)
    except:
        return 0

def set_balance(uid, v):
    db_set(f"boost:bal:{uid}", float(v))

def add_balance(uid, amount):
    nb = get_balance(uid) + float(amount)
    set_balance(uid, nb)
    return nb

def get_topups():
    v = db_get("boost:topups", [])
    return v if isinstance(v, list) else []

def save_topups(v):
    db_set("boost:topups", v)

def get_users():
    v = db_get("boost:users", {})
    return v if isinstance(v, dict) else {}

def save_users(v):
    db_set("boost:users", v)

def register_user(uid, username="", first_name=""):
    users = get_users()
    uid = str(uid)
    if uid not in users:
        users[uid] = {"username": username or "", "name": first_name or "", "joined": time.strftime("%Y-%m-%d")}
        save_users(users)
    else:
        if username and users[uid].get("username") != username:
            users[uid]["username"] = username
            save_users(users)

def tg(m, d):
    try:
        requests.post(f"{API}/{m}", json=d, timeout=10)
    except:
        pass

BOTTOM_KB = {"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}

def send(chat_id, text, kb=None, bottom=False):
    d = {"chat_id":chat_id,"text":text,"parse_mode":"HTML"}
    if kb:
        d["reply_markup"] = {"inline_keyboard":kb}
    if bottom:
        d["reply_markup"] = BOTTOM_KB
    tg("sendMessage", d)

def edit(chat_id, msg_id, text, kb=None):
    d = {"chat_id":chat_id,"message_id":msg_id,"text":text,"parse_mode":"HTML"}
    if kb:
        d["reply_markup"] = {"inline_keyboard":kb}
    tg("editMessageText", d)

def cats_kb():
    prods = [x for x in get_services() if x.get("active", True)]
    cats = []
    hidden = get_hidden_cats()
    for p in prods:
        cc = clean_cat_name(p["cat"])
        if cc not in cats and cc not in hidden:
            cats.append(cc)
    for c in get_custom_cats():
        cc = clean_cat_name(c)
        if cc not in cats and cc not in hidden:
            if len([x for x in prods if clean_cat_name(x["cat"])==cc])>0:
                cats.append(cc)
    if not cats:
        for c in get_all_cats():
            cc = clean_cat_name(c)
            if cc not in hidden and cc not in cats:
                cats.append(cc)
    kb = []
    row = []
    for c in cats:
        cnt = len([x for x in prods if clean_cat_name(x["cat"])==c])
        row.append({"text":f"{cat_emoji(c)} {c} ({cnt})","callback_data":f"cat:{c}"})
        if len(row)==2:
            kb.append(row); row=[]
    if row:
        kb.append(row)
    return kb

def user_subcats_kb(cat):
    cat = clean_cat_name(cat)
    prods = [x for x in get_services() if clean_cat_name(x["cat"])==cat and x.get("active", True)]
    subs = get_subcats(cat)
    kb = []
    for s in subs:
        if s.get("hidden"):
            continue
        cnt = len([x for x in prods if (x.get("subcat") or "عام")==s["name"]])
        emoji = s.get("emoji") or "📌"
        kb.append([{"text":f"{emoji} {s['name']} ({cnt})","callback_data":f"sub:{cat}|{s['name']}"}])
    kb.append([{"text":"⬅ المنصات","callback_data":"menu_shop"}])
    return kb

def services_kb(cat, sub):
    cat = clean_cat_name(cat)
    sub = clean_sub_name(sub)
    kb = []
    for p in [x for x in get_services() if clean_cat_name(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active", True)]:
        kb.append([{"text":f"{cat_emoji(cat)} {esc(p['name'])} - {esc(p['price'])} ج / 1000","callback_data":f"prod:{p['id']}"}])
    kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"cat:{cat}"}])
    return kb

def service_card(p, show_admin=False):
    status = "🟢 شغالة" if p.get("active", True) else "🔴 واقفة"
    admin_info = f"\n🆔 <b>ID:</b> {esc(p['id'])}" if show_admin else ""
    return f"━━━━━━━━━━━━━━\n{esc(cat_emoji(p['cat']))} <b>{esc(p['name'])}</b>\n━━━━━━━━━━━━━━\n\n💰 <b>السعر لكل 1000:</b> {esc(p['price'])} ج\n📦 <b>اقل كمية:</b> {esc(p['min'])}  |  <b>اكبر كمية:</b> {esc(p['max'])}\n📂 <b>المنصة:</b> {esc(clean_cat_name(p['cat']))}  |  {status}{admin_info}\n📁 <b>القسم الفرعي:</b> {esc(p.get('subcat') or 'عام')}\n\n📝 <b>الوصف:</b>\n{esc(p.get('desc',''))}\n\n⚠ <b>تنبيه:</b>\nالتنفيذ يدوي، بيتم خلال 24 ساعة بعد تأكيد الدفع."

def topup_amounts_kb():
    return [
        [{"text":"50 ج","callback_data":"topup_amt:50"},{"text":"100 ج","callback_data":"topup_amt:100"}],
        [{"text":"200 ج","callback_data":"topup_amt:200"},{"text":"500 ج","callback_data":"topup_amt:500"}],
        [{"text":"1000 ج","callback_data":"topup_amt:1000"},{"text":"✏ مبلغ تاني","callback_data":"topup_custom"}],
        [{"text":"❌ الغاء","callback_data":"topup_cancel"}],
    ]

def topup_pay_kb(amount):
    return [
        [{"text":"🟣 فودافون كاش","callback_data":"topup_pay_vod"}],
        [{"text":"🟢 اتصالات كاش","callback_data":"topup_pay_ets"}],
        [{"text":"⬅ رجوع","callback_data":"topup_start"}],
    ]

@app.route("/", methods=["GET","POST"])
@app.route("/webhook", methods=["GET","POST"])
@app.route("/api/index", methods=["GET","POST"])
def webhook():
    if request.method=="GET":
        return jsonify({"ok":True})
    if WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(got, WEBHOOK_SECRET):
            return jsonify({"ok":False}), 403
    upd = request.get_json(force=True, silent=True) or {}
    try:
        handle(upd)
    except Exception as e:
        print("HANDLE ERROR", e)
        try:
            if "message" in upd:
                send(upd["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
            if "callback_query" in upd:
                send(upd["callback_query"]["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
        except:
            pass
    return jsonify({"ok":True})

def handle(upd):
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data",""); chat_id = q["message"]["chat"]["id"]; msg_id = q["message"]["message_id"]
        if not check_rate(uid):
            return
        tg("answerCallbackQuery", {"callback_query_id":q["id"]})
        register_user(uid, q["from"].get("username",""), q["from"].get("first_name",""))
        data = clean_callback_data(data)
        handle_cb(uid, chat_id, msg_id, data)
        return
    if "message" in upd:
        m = upd["message"]; uid = str(m["from"]["id"]); chat_id = m["chat"]["id"]
        text = m.get("text","") or m.get("caption","") or ""
        has_photo = "photo" in m
        if not check_rate(uid):
            return
        register_user(uid, m["from"].get("username",""), m["from"].get("first_name",""))
        if text.startswith("/start"):
            bal = get_balance(uid)
            send(chat_id, f"👋 أهلاً بيك في <b>TopReach</b>\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع", bottom=True)
            clear_state(uid)
        elif text.startswith("/wipe"):
            if is_admin(uid):
                wipe_all(); send(chat_id, "✅ اتمسح كل حاجة - البوت بقى فاضي.")
            else:
                send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/clean"):
            if is_admin(uid):
                n = fix_all_cats()
                send(chat_id, f"✅ اتنضف {n} اسم بايظ / مكرر.\nدلوقتي الاقسام كلها نضيفة ومفيش دوبليكيت.")
            else:
                send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/admin"):
            if is_admin(uid):
                fix_all_cats()
                admin_panel(chat_id)
            else:
                send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/balance"):
            send(chat_id, f"💰 رصيدك: {get_balance(uid)} ج")
        else:
            handle_text(uid, chat_id, text, has_photo)

def admin_panel(chat_id):
    orders = get_orders()
    pending = [x for x in orders if x["status"]=="pending_admin"]
    inprog = [x for x in orders if x["status"]=="in_progress"]
    topups = get_topups()
    pending_top = [x for x in topups if x["status"]=="pending"]
    users = get_users()
    send(chat_id, f"🛠 <b>لوحة الأدمن - TopReach</b>\n\n⏳ طلبات بانتظار تأكيد الدفع: {len(pending)}\n🔄 طلبات قيد التنفيذ: {len(inprog)}\n💰 طلبات شحن معلقة: {len(pending_top)}\n👥 عدد المستخدمين: {len(users)}\n📦 إجمالي الخدمات: {len(get_services())}\n📋 إجمالي الاوردرات: {len(orders)}", [
        [{"text":f"⏳ طلبات الدفع ({len(pending)})","callback_data":"admin_orders"}],
        [{"text":f"🔄 قيد التنفيذ ({len(inprog)})","callback_data":"admin_inprog"}],
        [{"text":f"💰 طلبات الشحن ({len(pending_top)})","callback_data":"admin_topups"}],
        [{"text":"👥 المستخدمين","callback_data":"admin_users"}],
        [{"text":"📂 إدارة المنصات","callback_data":"admin_cats"}],
        [{"text":"🛠 إدارة الخدمات","callback_data":"admin_manage"}],
        [{"text":"➕ إضافة خدمة","callback_data":"admin_add"}],
        [{"text":"🧹 تنظيف الاقسام المكررة","callback_data":"admin_clean"}],
        [{"text":"🔍 بحث ب ID اوردر","callback_data":"admin_search"}],
        [{"text":"🗑 مسح كل الخدمات","callback_data":"admin_wipe"}],
    ])

def handle_cb(uid, chat_id, msg_id, data):
    data = clean_callback_data(data)
    admin_prefixes = ("admin_","cat_view:","cat_toggle:","cat_del:","cat_rename:","cat_emoji:","cat_add_new","ao_ok:","ao_no:","ao_done:","mcat:","msub:","mprod:","mdel:","medit_","mtoggle:","del:","topup_ok:","topup_no:","user_view:","user_add:","user_deduct:","subcats_manage:","subcat_view:","subcat_add:","subcat_rename:","subcat_toggle:","subcat_del:","subcat_emoji:","addcat:","addsub:","addsub_new:")
    if data.startswith(admin_prefixes) and not is_admin(uid):
        edit(chat_id, msg_id, "❌ انت مش أدمن.")
        return

    if data=="admin_clean":
        n = fix_all_cats()
        edit(chat_id, msg_id, f"✅ اتنضف {n} اسم بايظ / مكرر.\n\nدلوقتي مفيش Facebook مرتين ولا اي اسم فيه entity.\nارجع لإدارة الخدمات هتلاقي كل منصة مرة واحدة بس.", [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return

    if data=="topup_start":
        bal = get_balance(uid)
        edit(chat_id, msg_id, f"💰 <b>شحن رصيد</b>\n\nرصيدك الحالي: {bal} ج\n\nاختار المبلغ اللي عايز تشحنو:", topup_amounts_kb())
        return
    if data.startswith("topup_amt:"):
        try:
            amt = float(data.split(":",1)[1])
        except:
            return
        save_state(uid, {"step":"topup_choose_pay","topup_amount":amt})
        edit(chat_id, msg_id, f"💰 هتشحن <b>{amt} ج</b>\n\nاختار طريقة الدفع:", topup_pay_kb(amt))
        return
    if data=="topup_custom":
        save_state(uid, {"step":"topup_custom_amount"})
        edit(chat_id, msg_id, "✏ اكتب المبلغ اللي عايز تشحنو بالجنيه:")
        return
    if data in ("topup_pay_vod","topup_pay_ets"):
        st = get_state(uid)
        if not st.get("topup_amount"):
            edit(chat_id, msg_id, "ابدأ الشحن من الاول."); return
        method = "فودافون كاش" if data=="topup_pay_vod" else "اتصالات كاش"
        num = VOD_NUMBER if data=="topup_pay_vod" else ETS_NUMBER
        st["pay_method"] = method
        st["step"] = "topup_proof"
        save_state(uid, st)
        edit(chat_id, msg_id, f"حول {esc(st.get('topup_amount'))} ج على الرقم ده:\n{num}\n\nبعد ما تحول، ابعت هنا رقم العملية او صورة التحويل / رسالة التأكيد:")
        return
    if data=="topup_cancel":
        clear_state(uid); edit(chat_id, msg_id, "❌ اتلغى الشحن.")
        return
    if data=="my_topups":
        tops = [x for x in get_topups() if str(x["uid"])==str(uid)]
        if not tops:
            edit(chat_id, msg_id, "💰 مفيش طلبات شحن لسه."); return
        mp = {"pending":"⏳ معلق","approved":"✅ تم","rejected":"❌ مرفوض"}
        txt = "💰 <b>سجل الشحن:</b>\n\n"
        for t in tops[-10:]:
            txt += f"━━━━━━━━━━━━━━\n💰 {esc(t['amount'])} ج - {mp.get(t['status'], t['status'])}\n💳 {esc(t.get('pay_method',''))}\n🆔 {esc(t['tid'])}\n"
        edit(chat_id, msg_id, txt, [[{"text":"⬅ حسابي","callback_data":"my_account"}]])
        return
    if data=="my_account":
        orders = [x for x in get_orders() if str(x["uid"])==str(uid)]
        tops = [x for x in get_topups() if str(x["uid"])==str(uid) and x["status"]=="approved"]
        spent = sum([float(o.get("total",0)) for o in orders if o["status"]!="rejected"])
        total_top = sum([float(t.get("amount",0)) for t in tops])
        edit(chat_id, msg_id, f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n💰 رصيدك: {get_balance(uid)} ج\n📦 عدد طلباتك: {len(orders)}\n💸 اجمالي صرفك: {spent} ج\n💰 اجمالي شحنك: {total_top} ج", [[{"text":"💰 شحن رصيد","callback_data":"topup_start"},{"text":"📋 سجل الشحن","callback_data":"my_topups"}]])
        return

    if data=="admin_topups":
        tops = [x for x in get_topups() if x["status"]=="pending"]
        if not tops:
            edit(chat_id, msg_id, "مفيش طلبات شحن معلقة.", [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]]); return
        kb = []
        for t in tops:
            kb.append([{"text":f"✅ قبول {esc(t['amount'])} ج - {esc(t['tid'])}","callback_data":f"topup_ok:{t['tid']}"}])
            kb.append([{"text":f"❌ رفض - {esc(t['tid'])}","callback_data":f"topup_no:{t['tid']}"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, f"💰 <b>طلبات شحن معلقة: {len(tops)}</b>\n\nدوس قبول بعد ما تتأكد من التحويل.", kb)
        for t in tops:
            send(ADMIN_ID, f"💰 <b>طلب شحن {esc(t['tid'])}</b>\n\n💰 المبلغ: {esc(t['amount'])} ج\n💳 الدفع: {esc(t.get('pay_method',''))}\n🧾 الاثبات: {esc(t.get('proof',''))}\n🆔 العميل: {esc(t['uid'])}")
        return
    if data.startswith("topup_ok:"):
        tid = data.split(":",1)[1]
        tops = get_topups()
        x = next((o for o in tops if o["tid"]==tid), None)
        if not x:
            edit(chat_id, msg_id, "طلب الشحن مش موجود."); return
        x["status"] = "approved"; save_topups(tops)
        nb = add_balance(x["uid"], x["amount"])
        send(str(x["uid"]), f"✅ <b>تم شحن رصيدك!</b>\n\n💰 المبلغ: {esc(x['amount'])} ج\n💰 رصيدك الجديد: {nb} ج\n\nدلوقتي تقدر تطلب بالرصيد.")
        edit(chat_id, msg_id, f"✅ تم قبول شحن {esc(tid)} - {esc(x['amount'])} ج للعميل {esc(x['uid'])}")
        return
    if data.startswith("topup_no:"):
        tid = data.split(":",1)[1]
        tops = get_topups()
        x = next((o for o in tops if o["tid"]==tid), None)
        if not x:
            edit(chat_id, msg_id, "طلب الشحن مش موجود."); return
        x["status"] = "rejected"; save_topups(tops)
        send(str(x["uid"]), f"❌ <b>تم رفض طلب الشحن {esc(tid)}</b>\n\nتواصل مع الدعم: {SUPPORT}")
        edit(chat_id, msg_id, f"❌ تم رفض شحن {esc(tid)}")
        return

    if data=="admin_users":
        users = get_users()
        if not users:
            edit(chat_id, msg_id, "مفيش مستخدمين لسه.", [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]]); return
        kb = []
        for u, info in list(users.items())[-10:]:
            kb.append([{"text":f"👤 {esc(info.get('name') or info.get('username') or u)} - {get_balance(u)} ج","callback_data":f"user_view:{u}"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, f"👥 <b>اخر {len(kb)-1} مستخدمين:</b>\n\nدوس على اي مستخدم عشان تعدل رصيده:", kb)
        return
    if data.startswith("user_view:"):
        target = data.split(":",1)[1]
        users = get_users()
        info = users.get(target, {})
        orders = [x for x in get_orders() if str(x["uid"])==str(target)]
        edit(chat_id, msg_id, f"👤 <b>مستخدم {esc(target)}</b>\n\nالاسم: {esc(info.get('name',''))}\nاليوزر: @{esc(info.get('username',''))}\n💰 الرصيد: {get_balance(target)} ج\n📦 طلباته: {len(orders)}", [
            [{"text":"➕ اضافة رصيد","callback_data":f"user_add:{target}"}],
            [{"text":"➖ خصم رصيد","callback_data":f"user_deduct:{target}"}],
            [{"text":"⬅ المستخدمين","callback_data":"admin_users"}],
        ])
        return
    if data.startswith("user_add:"):
        target = data.split(":",1)[1]; save_state(uid, {"step":"admin_add_bal","target":target}); edit(chat_id, msg_id, f"اكتب المبلغ اللي عايز تضيفو لرصيد {esc(target)}:")
        return
    if data.startswith("user_deduct:"):
        target = data.split(":",1)[1]; save_state(uid, {"step":"admin_deduct_bal","target":target}); edit(chat_id, msg_id, f"اكتب المبلغ اللي عايز تخصمو من رصيد {esc(target)}:")
        return

    if data=="admin_wipe":
        wipe_all(); edit(chat_id, msg_id, "✅ اتمسح كل حاجة.")
    elif data=="admin_orders":
        orders = get_orders()
        lst = [x for x in orders if x["status"]=="pending_admin"]
        if not lst:
            edit(chat_id, msg_id, "مفيش طلبات بانتظار الدفع."); return
        kb = []
        for x in lst:
            kb.append([{"text":f"✅ تأكيد - {esc(x['service_name'])[:20]} - {esc(x['total'])} ج","callback_data":f"ao_ok:{x['oid']}"}])
            kb.append([{"text":f"❌ رفض - {esc(x['oid'])}","callback_data":f"ao_no:{x['oid']}"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, f"⏳ <b>طلبات بانتظار تأكيد الدفع: {len(lst)}</b>\n\nدوس تأكيد بعد ما تتأكد من التحويل، وبعدين روح اطلب من المنصة بايدك.", kb)
        for x in lst:
            send(ADMIN_ID, f"📦 <b>اوردر {esc(x['oid'])}</b>\n\n🚀 <b>الخدمة:</b> {esc(x['service_name'])}\n📂 <b>المنصة:</b> {esc(clean_cat_name(x['cat']))}\n📁 <b>القسم الفرعي:</b> {esc(x.get('subcat') or 'عام')}\n🔗 <b>اللينك:</b> {esc(x['link'])}\n📦 <b>الكمية:</b> {esc(x['qty'])}\n💰 <b>السعر:</b> {esc(x['total'])} ج\n💳 <b>الدفع:</b> {esc(x['pay_method'])}\n🧾 <b>الاثبات:</b> {esc(x['proof'])}\n🆔 <b>العميل:</b> {esc(x['uid'])}")
    elif data=="admin_inprog":
        orders = get_orders()
        lst = [x for x in orders if x["status"]=="in_progress"]
        if not lst:
            edit(chat_id, msg_id, "مفيش طلبات قيد التنفيذ."); return
        kb = []
        for x in lst:
            kb.append([{"text":f"✅ تم - {esc(x['service_name'])[:20]} - {esc(x['oid'])}","callback_data":f"ao_done:{x['oid']}"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, f"🔄 <b>قيد التنفيذ: {len(lst)}</b>\n\nدوس تم لما المنصة تخلص الاوردر.", kb)
        for x in lst:
            send(ADMIN_ID, f"🔄 <b>اوردر قيد التنفيذ {esc(x['oid'])}</b>\n\n🚀 {esc(x['service_name'])}\n🔗 {esc(x['link'])}\n📦 {esc(x['qty'])}\n🆔 {esc(x['uid'])}")
    elif data.startswith("ao_ok:"):
        oid = data.split(":",1)[1]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "in_progress"; save_orders(orders)
        send(str(x["uid"]), f"✅ <b>تم تأكيد دفعك!</b>\n\n🚀 {esc(x['service_name'])}\n📦 الكمية: {esc(x['qty'])}\n🔗 {esc(x['link'])}\n\nالاوردر دلوقتي قيد التنفيذ، وهبعتلك لما يخلص.")
        edit(chat_id, msg_id, f"✅ تم تأكيد اوردر {esc(oid)}\n\nروح اطلب دلوقتي من المنصة:\n🔗 {esc(x['link'])}\n📦 {esc(x['qty'])}")
    elif data.startswith("ao_no:"):
        oid = data.split(":",1)[1]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "rejected"; save_orders(orders)
        send(str(x["uid"]), f"❌ <b>تم رفض اوردرك {esc(oid)}</b>\n\nتواصل مع الدعم لمعرفة السبب: {SUPPORT}")
        edit(chat_id, msg_id, f"❌ تم رفض اوردر {esc(oid)}")
    elif data.startswith("ao_done:"):
        oid = data.split(":",1)[1]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "done"; save_orders(orders)
        send(str(x["uid"]), f"🎉 <b>تم تنفيذ اوردرك!</b>\n\n🚀 {esc(x['service_name'])}\n📦 {esc(x['qty'])}\n🔗 {esc(x['link'])}\n\nشكراً لاستخدامك TopReach ❤")
        edit(chat_id, msg_id, f"✅ تم انهاء اوردر {esc(oid)}")
    elif data=="admin_back":
        admin_panel(chat_id)
    elif data=="admin_cats":
        cats = get_all_cats()
        hidden = get_hidden_cats()
        kb = []
        for c in cats:
            kb.append([{"text":f"{cat_emoji(c)} {c} {'🙈 مخفي' if c in hidden else '👁 ظاهر'}","callback_data":f"cat_view:{c}"}])
        kb.append([{"text":"➕ إضافة منصة جديدة","callback_data":"cat_add_new"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, "📂 <b>إدارة المنصات</b>\n\nدوس على أي منصة عشان تعدلها وتدير اقسامها الفرعية:", kb)
    elif data.startswith("cat_view:"):
        cname = clean_cat_name(data.split(":",1)[1])
        hidden = get_hidden_cats()
        is_hidden = cname in hidden
        subs = get_subcats(cname)
        edit(chat_id, msg_id, f"📂 <b>{cat_emoji(cname)} {esc(cname)}</b>\n\nالحالة: {'مخفي 🙈' if is_hidden else 'ظاهر 👁'}\n📁 الاقسام الفرعية: {len(subs)}", [
            [{"text":"📁 إدارة الاقسام الفرعية","callback_data":f"subcats_manage:{cname}"}],
            [{"text":"➕ إضافة قسم فرعي","callback_data":f"subcat_add:{cname}"}],
            [{"text":"✏ تعديل الاسم","callback_data":f"cat_rename:{cname}"}],
            [{"text":"🎨 تعديل الايموجي","callback_data":f"cat_emoji:{cname}"}],
            [{"text":"🙈 إخفاء" if not is_hidden else "👁 إظهار","callback_data":f"cat_toggle:{cname}"}],
            [{"text":"🗑 حذف المنصة","callback_data":f"cat_del:{cname}"}],
            [{"text":"⬅ المنصات","callback_data":"admin_cats"}],
        ])
    elif data.startswith("cat_toggle:"):
        cname = clean_cat_name(data.split(":",1)[1])
        hid = get_hidden_cats()
        if cname in hid:
            hid.remove(cname)
        else:
            hid.append(cname)
        save_hidden_cats(hid)
        edit(chat_id, msg_id, f"✅ تم {'إخفاء' if cname in hid else 'إظهار'} المنصة {esc(cname)}", [[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
    elif data.startswith("cat_del:"):
        cname = clean_cat_name(data.split(":",1)[1])
        prods = [x for x in get_services() if clean_cat_name(x["cat"])!=cname]; save_services(prods)
        cc = get_custom_cats()
        if cname in cc:
            del cc[cname]; save_custom_cats(cc)
        hid = get_hidden_cats()
        if cname in hid:
            hid.remove(cname); save_hidden_cats(hid)
        dele = get_deleted_cats()
        if cname not in dele:
            dele.append(cname); save_deleted_cats(dele)
        subdata = get_subcats_data()
        if cname in subdata:
            del subdata[cname]; save_subcats_data(subdata)
        edit(chat_id, msg_id, f"✅ اتحذفت المنصة {esc(cname)} والاقسام الفرعية والخدمات اللي فيها.", [[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
    elif data.startswith("cat_rename:"):
        cname = clean_cat_name(data.split(":",1)[1]); save_state(uid, {"step":"cat_rename","old_cat":cname}); edit(chat_id, msg_id, "✏ ابعت الاسم الجديد للمنصة:")
    elif data.startswith("cat_emoji:"):
        cname = clean_cat_name(data.split(":",1)[1]); save_state(uid, {"step":"cat_emoji_edit","cat":cname}); edit(chat_id, msg_id, f"🎨 ابعت الايموجي الجديد لمنصة {esc(cname)}:")
    elif data=="cat_add_new":
        save_state(uid, {"step":"cat_add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم المنصة الجديدة بالانجليزي؟ مثال: TikTok")
    elif data.startswith("subcats_manage:"):
        cname = clean_cat_name(data.split(":",1)[1])
        subs = get_subcats(cname)
        kb = []
        for s in subs:
            kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']} {'🙈 مخفي' if s.get('hidden') else '👁 ظاهر'}","callback_data":f"subcat_view:{cname}|{s['name']}"}])
        kb.append([{"text":"➕ إضافة قسم فرعي","callback_data":f"subcat_add:{cname}"}])
        kb.append([{"text":"⬅ المنصة","callback_data":f"cat_view:{cname}"}])
        edit(chat_id, msg_id, f"📁 <b>الاقسام الفرعية - {esc(cname)}</b>\n\nدوس على أي قسم فرعي عشان تعدله:", kb)
    elif data.startswith("subcat_view:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cname, subname = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        subs = get_subcats(cname)
        s = next((x for x in subs if x["name"]==subname), None)
        if not s:
            edit(chat_id, msg_id, "القسم الفرعي مش موجود."); return
        cnt = len([x for x in get_services() if clean_cat_name(x["cat"])==cname and (x.get("subcat") or "عام")==subname])
        edit(chat_id, msg_id, f"📁 <b>{s.get('emoji') or '📌'} {esc(subname)}</b>\n\nالمنصة: {esc(cname)}\nالحالة: {'مخفي 🙈' if s.get('hidden') else 'ظاهر 👁'}\n📦 الخدمات فيه: {cnt}", [
            [{"text":"✏ تعديل الاسم","callback_data":f"subcat_rename:{cname}|{subname}"}],
            [{"text":"🎨 تعديل الايموجي","callback_data":f"subcat_emoji:{cname}|{subname}"}],
            [{"text":"🙈 إخفاء" if not s.get('hidden') else "👁 إظهار","callback_data":f"subcat_toggle:{cname}|{subname}"}],
            [{"text":"🗑 حذف القسم الفرعي","callback_data":f"subcat_del:{cname}|{subname}"}],
            [{"text":"⬅ الاقسام الفرعية","callback_data":f"subcats_manage:{cname}"}],
        ])
    elif data.startswith("subcat_add:"):
        cname = clean_cat_name(data.split(":",1)[1])
        save_state(uid, {"step":"subcat_add_name","cat":cname}); edit(chat_id, msg_id, f"➕ ابعت اسم القسم الفرعي الجديد لمنصة {esc(cname)}:\nمثال: زيادة متابعين")
    elif data.startswith("subcat_rename:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        save_state(uid, {"step":"subcat_rename","cat":clean_cat_name(parts[0]),"old_sub":clean_sub_name(parts[1])}); edit(chat_id, msg_id, "✏ ابعت الاسم الجديد للقسم الفرعي:")
    elif data.startswith("subcat_emoji:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        save_state(uid, {"step":"subcat_emoji_edit","cat":clean_cat_name(parts[0]),"sub":clean_sub_name(parts[1])}); edit(chat_id, msg_id, f"🎨 ابعت الايموجي الجديد لقسم {esc(parts[1])}:")
    elif data.startswith("subcat_toggle:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cname, subname = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        subdata = get_subcats_data()
        lst = get_subcats(cname)
        for s in lst:
            if s["name"]==subname:
                s["hidden"] = not s.get("hidden", False)
        subdata[cname] = lst; save_subcats_data(subdata)
        edit(chat_id, msg_id, f"✅ اتعدلت حالة القسم الفرعي {esc(subname)}", [[{"text":"⬅ الاقسام الفرعية","callback_data":f"subcats_manage:{cname}"}]])
    elif data.startswith("subcat_del:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cname, subname = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        prods = [x for x in get_services() if not (clean_cat_name(x["cat"])==cname and (x.get("subcat") or "عام")==subname)]; save_services(prods)
        subdata = get_subcats_data()
        lst = [s for s in get_subcats(cname) if s["name"]!=subname]
        subdata[cname] = lst; save_subcats_data(subdata)
        edit(chat_id, msg_id, f"✅ اتحذف القسم الفرعي {esc(subname)} والخدمات اللي فيه.", [[{"text":"⬅ الاقسام الفرعية","callback_data":f"subcats_manage:{cname}"}]])
    elif data=="admin_manage":
        prods = get_services(); cats = []
        for p in prods:
            cc = clean_cat_name(p["cat"])
            if cc not in cats:
                cats.append(cc)
        if not cats:
            cats = get_all_cats()
        kb = []; row = []
        for c in cats:
            cnt = len([x for x in prods if clean_cat_name(x["cat"])==c])
            row.append({"text":f"{cat_emoji(c)} {c} ({cnt})","callback_data":f"mcat:{c}"})
            if len(row)==2:
                kb.append(row); row=[]
        if row:
            kb.append(row)
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, "🛠 <b>إدارة الخدمات - اختر المنصة:</b>", kb)
    elif data.startswith("mcat:"):
        cat = clean_cat_name(data.split(":",1)[1])
        subs = get_subcats(cat)
        kb = []
        for s in subs:
            cnt = len([x for x in get_services() if clean_cat_name(x["cat"])==cat and (x.get("subcat") or "عام")==s["name"]])
            kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']} ({cnt})","callback_data":f"msub:{cat}|{s['name']}"}])
        kb.append([{"text":"⬅ المنصات","callback_data":"admin_manage"}])
        edit(chat_id, msg_id, f"📁 <b>{esc(cat)} - اختر القسم الفرعي:</b>", kb)
    elif data.startswith("msub:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cat, sub = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        prods = [x for x in get_services() if clean_cat_name(x["cat"])==cat and (x.get("subcat") or "عام")==sub]
        kb = []
        for p in prods:
            st = "🟢" if p.get("active", True) else "🔴"
            kb.append([{"text":f"{st} {esc(p['name'])} - {esc(p['price'])} ج / 1000","callback_data":f"mprod:{p['id']}"}])
        kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"mcat:{cat}"}])
        if not prods:
            edit(chat_id, msg_id, f"📁 <b>{esc(cat)} / {esc(sub)}</b>\n\nمفيش خدمات هنا لسه.", kb); return
        edit(chat_id, msg_id, f"📁 <b>{esc(cat)} / {esc(sub)}</b> - {len(prods)} خدمة", kb)
    elif data.startswith("mprod:"):
        pid = data.split(":",1)[1]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            edit(chat_id, msg_id, "الخدمة مش موجودة."); return
        edit(chat_id, msg_id, service_card(p, show_admin=True), [
            [{"text":"🗑 حذف","callback_data":f"mdel:{pid}"},{"text":"⏸ تشغيل / ايقاف","callback_data":f"mtoggle:{pid}"}],
            [{"text":"💰 تعديل السعر / 1000","callback_data":f"medit_price:{pid}"}],
            [{"text":"📦 تعديل اقل كمية","callback_data":f"medit_min:{pid}"},{"text":"📦 تعديل اكبر كمية","callback_data":f"medit_max:{pid}"}],
            [{"text":"✏ تعديل الاسم","callback_data":f"medit_name:{pid}"},{"text":"📝 تعديل الوصف","callback_data":f"medit_desc:{pid}"}],
            [{"text":"📁 تعديل القسم الفرعي","callback_data":f"medit_sub:{pid}"}],
            [{"text":"⬅ رجوع","callback_data":f"msub:{clean_cat_name(p['cat'])}|{p.get('subcat') or 'عام'}"}],
        ])
    elif data.startswith("mdel:"):
        pid = data.split(":",1)[1]; prods = [x for x in get_services() if x["id"]!=pid]; save_services(prods); edit(chat_id, msg_id, "✅ اتحذفت.")
    elif data.startswith("mtoggle:"):
        pid = data.split(":",1)[1]; prods = get_services()
        for p in prods:
            if p["id"]==pid:
                p["active"] = not p.get("active", True)
        save_services(prods); edit(chat_id, msg_id, "✅ اتعدلت الحالة.")
    elif data.startswith("medit_price:"):
        pid = data.split(":",1)[1]; save_state(uid, {"step":"edit_price","pid":pid}); edit(chat_id, msg_id, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_min:"):
        pid = data.split(":",1)[1]; save_state(uid, {"step":"edit_min","pid":pid}); edit(chat_id, msg_id, "ابعت اقل كمية جديدة:")
    elif data.startswith("medit_max:"):
        pid = data.split(":",1)[1]; save_state(uid, {"step":"edit_max","pid":pid}); edit(chat_id, msg_id, "ابعت اكبر كمية جديدة:")
    elif data.startswith("medit_name:"):
        pid = data.split(":",1)[1]; save_state(uid, {"step":"edit_name","pid":pid}); edit(chat_id, msg_id, "ابعت الاسم الجديد:")
    elif data.startswith("medit_desc:"):
        pid = data.split(":",1)[1]; save_state(uid, {"step":"edit_desc","pid":pid}); edit(chat_id, msg_id, "ابعت الوصف الجديد:")
    elif data.startswith("medit_sub:"):
        pid = data.split(":",1)[1]
        p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            return
        subs = get_subcats(p["cat"])
        kb = []
        for s in subs:
            kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']}","callback_data":f"medit_sub_set:{pid}|{s['name']}"}])
        kb.append([{"text":"⬅ رجوع","callback_data":f"mprod:{pid}"}])
        edit(chat_id, msg_id, f"📁 اختار القسم الفرعي الجديد لخدمة {esc(p['name'])}:", kb)
    elif data.startswith("medit_sub_set:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        pid, new_sub = parts[0], clean_sub_name(parts[1])
        prods = get_services()
        for p in prods:
            if p["id"]==pid:
                p["subcat"] = new_sub
        save_services(prods)
        edit(chat_id, msg_id, f"✅ اتنقلت الخدمة لقسم {esc(new_sub)}", [[{"text":"⬅ الخدمة","callback_data":f"mprod:{pid}"}]])
    elif data=="admin_search":
        save_state(uid, {"step":"search_order"}); edit(chat_id, msg_id, "🔍 ابعت ID الاوردر اللي عايز تشوفه:")
    elif data=="admin_add":
        save_state(uid, {"step":"add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم الخدمة:\nمثال: متابعين فيسبوك عربي")
    elif data.startswith("addcat:"):
        cat = clean_cat_name(data.split(":",1)[1])
        st = get_state(uid)
        st["cat"] = cat; st["step"] = "add_sub"; save_state(uid, st)
        subs = get_subcats(cat)
        kb = []
        for s in subs:
            kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']}","callback_data":f"addsub:{cat}|{s['name']}"}])
        kb.append([{"text":"➕ قسم فرعي جديد","callback_data":f"addsub_new:{cat}"}])
        edit(chat_id, msg_id, f"📁 اختار القسم الفرعي لخدمة {esc(st.get('name',''))} في {esc(cat)}:", kb)
    elif data.startswith("addsub_new:"):
        cat = clean_cat_name(data.split(":",1)[1])
        st = get_state(uid)
        st["cat"] = cat; st["step"] = "add_sub_new"; save_state(uid, st)
        edit(chat_id, msg_id, f"✏ ابعت اسم القسم الفرعي الجديد في {esc(cat)}:")
    elif data.startswith("addsub:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cat, sub = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        st = get_state(uid)
        st["cat"] = cat; st["subcat"] = sub; st["step"] = "add_price"; save_state(uid, st)
        edit(chat_id, msg_id, "ابعت السعر لكل 1000 بالجنيه:")
    elif data=="menu_shop":
        kb = cats_kb()
        if not kb:
            edit(chat_id, msg_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        edit(chat_id, msg_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("cat:"):
        cat = clean_cat_name(data.split(":",1)[1])
        kb = user_subcats_kb(cat)
        edit(chat_id, msg_id, f"📂 <b>{cat_emoji(cat)} {esc(cat)}</b>\n\nاختار القسم الفرعي:", kb)
    elif data.startswith("sub:"):
        rest = data.split(":",1)[1]
        parts = rest.split("|",1)
        if len(parts) < 2:
            return
        cat, sub = clean_cat_name(parts[0]), clean_sub_name(parts[1])
        prods = [x for x in get_services() if clean_cat_name(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active", True)]
        if not prods:
            edit(chat_id, msg_id, f"📁 <b>{esc(cat)} / {esc(sub)}</b>\n\nمفيش خدمات هنا لسه.", [[{"text":"⬅ الاقسام الفرعية","callback_data":f"cat:{cat}"}]]); return
        kb = services_kb(cat, sub)
        edit(chat_id, msg_id, f"📁 <b>{esc(cat)} / {esc(sub)}</b>\n\nاختار الخدمة:", kb)
    elif data.startswith("prod:"):
        pid = data.split(":",1)[1]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            return
        edit(chat_id, msg_id, service_card(p), [[{"text":"🛒 اطلب الآن","callback_data":f"order:{pid}"}],[{"text":"⬅ رجوع","callback_data":f"sub:{clean_cat_name(p['cat'])}|{p.get('subcat') or 'عام'}"}]])
    elif data.startswith("order:"):
        pid = data.split(":",1)[1]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            return
        save_state(uid, {"step":"order_link","service_id":pid})
        edit(chat_id, msg_id, f"🔗 <b>ابعت لينك الحساب او البوست</b>\n\n🚀 الخدمة: {esc(p['name'])}\n📁 القسم: {esc(clean_cat_name(p['cat']))} / {esc(p.get('subcat') or 'عام')}\n📦 اقل كمية: {esc(p['min'])} - اكبر كمية: {esc(p['max'])}\n\nتأكد ان اللينك صح وان الحساب عام مش خاص.")
    elif data.startswith("order_confirm:") or data=="order_pay_cash":
        st = get_state(uid)
        if not st.get("service_id"):
            edit(chat_id, msg_id, "الطلب اتلغى، ابدأ من الاول."); return
        edit(chat_id, msg_id, f"💳 <b>اختر طريقة الدفع:</b>\n\nحول {esc(st.get('total'))} ج على الرقم اللي هتختاره، وبعدين ابعت اثبات التحويل.", [
            [{"text":"🟣 فودافون كاش","callback_data":"pay_vod"}],
            [{"text":"🟢 اتصالات كاش","callback_data":"pay_ets"}],
            [{"text":"❌ الغاء","callback_data":"order_cancel"}],
        ])
    elif data=="order_pay_balance":
        st = get_state(uid)
        if not st.get("service_id"):
            edit(chat_id, msg_id, "الطلب اتلغى، ابدأ من الاول."); return
        prods = get_services(); p = next((x for x in prods if x["id"]==st["service_id"]), None)
        if not p:
            edit(chat_id, msg_id, "الخدمة مش موجودة."); return
        bal = get_balance(uid)
        total = st.get("total", 0)
        if bal < total:
            edit(chat_id, msg_id, f"❌ رصيدك غير كافي!\n\n💰 رصيدك: {bal} ج\n💰 المطلوب: {total} ج\n\nاشحن الاول.", [[{"text":"💰 شحن رصيد","callback_data":"topup_start"}]])
            return
        set_balance(uid, bal - total)
        orders = get_orders()
        oid = "B" + str(len(orders)+1000)
        new_order = {"oid":oid,"uid":uid,"service_id":st["service_id"],"service_name":p["name"],"cat":clean_cat_name(p["cat"]),"subcat":p.get("subcat") or "عام","link":st["link"],"qty":st["qty"],"total":total,"pay_method":"الرصيد","proof":"مدفوع بالرصيد","status":"in_progress"}
        orders.append(new_order); save_orders(orders); clear_state(uid)
        edit(chat_id, msg_id, f"✅ <b>تم الطلب بالرصيد!</b>\n\n🆔 الاوردر: {esc(oid)}\n🚀 {esc(p['name'])}\n📦 {esc(st['qty'])}\n💰 اتخصم: {esc(total)} ج\n💰 رصيدك الجديد: {get_balance(uid)} ج\n\nالاوردر قيد التنفيذ.")
        send(ADMIN_ID, f"📦 <b>اوردر جديد بالرصيد {esc(oid)}</b>\n\n🚀 {esc(p['name'])}\n🔗 {esc(st['link'])}\n📦 {esc(st['qty'])}\n💰 {esc(total)} ج - مدفوع بالرصيد\n🆔 {esc(uid)}\n\nروح اطلب من المنصة بايدك.")
    elif data in ("pay_vod","pay_ets"):
        st = get_state(uid)
        method = "فودافون كاش" if data=="pay_vod" else "اتصالات كاش"
        num = VOD_NUMBER if data=="pay_vod" else ETS_NUMBER
        st["pay_method"] = method
        st["step"] = "order_proof"
        save_state(uid, st)
        edit(chat_id, msg_id, f"حول {esc(st.get('total'))} ج على الرقم ده:\n{num}\n\nبعد ما تحول، ابعت هنا رقم العملية او صورة التحويل / رسالة التأكيد:")
    elif data=="order_cancel":
        clear_state(uid); edit(chat_id, msg_id, "❌ اتلغى الطلب.")

def handle_text(uid, chat_id, text, has_photo=False):
    if text in ("🏠 القائمة","القائمة"):
        kb = cats_kb()
        if not kb:
            send(chat_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("🚀 خدمات التزويد","خدمات التزويد"):
        kb = cats_kb()
        if not kb:
            send(chat_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("💰 شحن رصيد","شحن رصيد"):
        bal = get_balance(uid)
        send(chat_id, f"💰 <b>شحن رصيد</b>\n\nرصيدك الحالي: {bal} ج\n\nاختار المبلغ:", topup_amounts_kb()); return
    if text in ("📋 طلباتي","طلباتي"):
        orders = [x for x in get_orders() if str(x["uid"])==str(uid)]
        if not orders:
            send(chat_id, "📦 مفيش طلبات لسه."); return
        status_map = {"pending_admin":"⏳ بانتظار تأكيد الدفع","in_progress":"🔄 قيد التنفيذ","done":"✅ مكتمل","rejected":"❌ مرفوض"}
        txt = "📋 <b>طلباتك:</b>\n\n"
        for o in orders[-10:]:
            txt += f"━━━━━━━━━━━━━━\n🚀 {esc(o['service_name'])}\n📁 {esc(clean_cat_name(o.get('cat','')))} / {esc(o.get('subcat') or 'عام')}\n📦 {esc(o['qty'])} - 💰 {esc(o['total'])} ج\n🔗 {esc(o['link'])}\n📌 {status_map.get(o['status'], o['status'])}\n🆔 {esc(o['oid'])}\n"
        send(chat_id, txt); return
    if text in ("👤 حسابي","حسابي"):
        orders = [x for x in get_orders() if str(x["uid"])==str(uid)]
        tops = [x for x in get_topups() if str(x["uid"])==str(uid) and x["status"]=="approved"]
        spent = sum([float(o.get("total",0)) for o in orders if o["status"]!="rejected"])
        total_top = sum([float(t.get("amount",0)) for t in tops])
        send(chat_id, f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n💰 رصيدك: {get_balance(uid)} ج\n📦 عدد طلباتك: {len(orders)}\n💸 اجمالي صرفك: {spent} ج\n💰 اجمالي شحنك: {total_top} ج", [[{"text":"💰 شحن رصيد","callback_data":"topup_start"},{"text":"📋 سجل الشحن","callback_data":"my_topups"}]]); return
    if text in ("🆘 الدعم","الدعم"):
        send(chat_id, f"🆘 الدعم: {SUPPORT}"); return

    st = get_state(uid); step = st.get("step")
    if not step:
        if has_photo:
            return
        send(chat_id, "استخدم القائمة بالأسفل."); return

    if step=="topup_custom_amount":
        v = valid_amount(text)
        if v is None:
            send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["topup_amount"] = v; st["step"] = "topup_choose_pay"; save_state(uid, st)
        send(chat_id, f"💰 هتشحن <b>{v} ج</b>\n\nاختار طريقة الدفع:", topup_pay_kb(v)); return
    if step=="topup_proof":
        proof = text.strip() if text.strip() else "صورة اثبات"
        if has_photo and not text.strip():
            proof = "صورة اثبات التحويل"
        if len(proof) < 2:
            send(chat_id, "ابعت اثبات صح - رقم العملية او صورة التحويل."); return
        tops = get_topups()
        tid = "T" + str(len(tops)+1000)
        new_top = {"tid":tid,"uid":uid,"amount":st.get("topup_amount"),"pay_method":st.get("pay_method",""),"proof":proof[:300],"status":"pending"}
        tops.append(new_top); save_topups(tops); clear_state(uid)
        send(chat_id, f"⏳ <b>تم استلام طلب الشحن!</b>\n\n🆔 {esc(tid)}\n💰 {esc(new_top['amount'])} ج\n\nفي انتظار تأكيد الادمن، وهبعتلك لما يضاف الرصيد.")
        send(ADMIN_ID, f"💰 <b>طلب شحن جديد {esc(tid)}</b>\n\n💰 {esc(new_top['amount'])} ج\n💳 {esc(new_top['pay_method'])}\n🧾 {esc(proof)}\n🆔 {esc(uid)}")
        return
    if step in ("admin_add_bal","admin_deduct_bal"):
        if not is_admin(uid):
            clear_state(uid); return
        v = valid_amount(text)
        if v is None:
            send(chat_id, "اكتب رقم أكبر من صفر"); return
        target = st.get("target")
        if step=="admin_add_bal":
            nb = add_balance(target, v)
            send(chat_id, f"✅ اتضاف {v} ج لرصيد {target}\nرصيده الجديد: {nb} ج")
            send(str(target), f"✅ تم اضافة {v} ج لرصيدك\n💰 رصيدك الجديد: {nb} ج")
        else:
            nb = get_balance(target) - v
            if nb < 0:
                nb = 0
            set_balance(target, nb)
            send(chat_id, f"✅ اتخصم {v} ج من رصيد {target}\nرصيده الجديد: {nb} ج")
            send(str(target), f"➖ تم خصم {v} ج من رصيدك\n💰 رصيدك الجديد: {nb} ج")
        clear_state(uid); return

    if step=="cat_add_name":
        new_name = clean_cat_name(text)
        if find_cat(new_name, include_hidden=True):
            send(chat_id, "❌ المنصة دي موجودة اصلا. اكتب اسم تاني:"); return
        dele = get_deleted_cats()
        if new_name in dele:
            dele.remove(new_name); save_deleted_cats(dele)
        st["cat_name"] = new_name; st["step"]="cat_add_emoji"; save_state(uid, st); send(chat_id, "ابعت ايموجي المنصة:"); return
    if step=="cat_add_emoji":
        cc = get_custom_cats(); cc[st.get("cat_name","منصة")] = text.strip(); save_custom_cats(cc); clear_state(uid); send(chat_id, f"✅ اتضافت منصة: {esc(text.strip())} {esc(st.get('cat_name'))}"); return
    if step=="cat_rename":
        old = clean_cat_name(st.get("old_cat")); new = clean_cat_name(text)
        if new.lower()!=old.lower() and find_cat(new, include_hidden=True):
            send(chat_id, "❌ المنصة دي موجودة اصلا. اكتب اسم تاني:"); return
        prods = get_services()
        for p in prods:
            if clean_cat_name(p["cat"])==old:
                p["cat"]=new
        save_services(prods)
        cc = get_custom_cats()
        if old in cc:
            cc[new]=cc.pop(old); save_custom_cats(cc)
        hid = get_hidden_cats()
        if old in hid:
            hid.remove(old); hid.append(new); save_hidden_cats(hid)
        dele = get_deleted_cats()
        if old not in dele:
            dele.append(old); save_deleted_cats(dele)
        if new in dele:
            dele.remove(new); save_deleted_cats(dele)
        subdata = get_subcats_data()
        if old in subdata:
            subdata[new] = subdata.pop(old); save_subcats_data(subdata)
        clear_state(uid); send(chat_id, f"✅ اتعدلت المنصة من {esc(old)} لـ {esc(new)}"); return
    if step=="cat_emoji_edit":
        cname = clean_cat_name(st.get("cat"))
        cc = get_custom_cats(); cc[cname]=text.strip(); save_custom_cats(cc)
        clear_state(uid); send(chat_id, f"✅ اتعدل الايموجي بتاع منصة {esc(cname)} لـ {esc(text.strip())}"); return

    if step=="subcat_add_name":
        cname = clean_cat_name(st.get("cat")); new_name = clean_sub_name(text)
        if find_subcat(cname, new_name):
            send(chat_id, "❌ القسم الفرعي ده موجود اصلا. اكتب اسم تاني:"); return
        subdata = get_subcats_data()
        lst = get_subcats(cname)
        lst.append({"name": new_name, "emoji": "", "hidden": False})
        subdata[cname] = lst; save_subcats_data(subdata)
        clear_state(uid); send(chat_id, f"✅ اتضاف قسم فرعي: {esc(new_name)} في {esc(cname)}"); return
    if step=="subcat_rename":
        cname = clean_cat_name(st.get("cat")); old_sub = clean_sub_name(st.get("old_sub")); new_name = clean_sub_name(text)
        if new_name.lower()!=old_sub.lower() and find_subcat(cname, new_name):
            send(chat_id, "❌ القسم الفرعي ده موجود اصلا. اكتب اسم تاني:"); return
        subdata = get_subcats_data()
        lst = get_subcats(cname)
        for s in lst:
            if s["name"]==old_sub:
                s["name"] = new_name
        subdata[cname] = lst; save_subcats_data(subdata)
        prods = get_services()
        for p in prods:
            if clean_cat_name(p["cat"])==cname and (p.get("subcat") or "عام")==old_sub:
                p["subcat"] = new_name
        save_services(prods)
        clear_state(uid); send(chat_id, f"✅ اتعدل القسم الفرعي من {esc(old_sub)} لـ {esc(new_name)}"); return
    if step=="subcat_emoji_edit":
        cname = clean_cat_name(st.get("cat")); subname = clean_sub_name(st.get("sub"))
        subdata = get_subcats_data()
        lst = get_subcats(cname)
        for s in lst:
            if s["name"]==subname:
                s["emoji"] = text.strip()
        subdata[cname] = lst; save_subcats_data(subdata)
        clear_state(uid); send(chat_id, f"✅ اتعدل الايموجي بتاع قسم {esc(subname)} لـ {esc(text.strip())}"); return

    if step in ("edit_price","edit_min","edit_max","edit_name","edit_desc"):
        pid = st.get("pid"); prods = get_services(); p = next((x for x in prods if x["id"]==pid), None)
        if not p:
            send(chat_id, "الخدمة مش موجودة."); clear_state(uid); return
        if step=="edit_price":
            v = valid_amount(text)
            if v is None:
                send(chat_id, "اكتب رقم أكبر من صفر"); return
            p["price"]=v
        elif step=="edit_min":
            v = valid_int(text)
            if v is None:
                send(chat_id, "اكتب رقم أكبر من صفر"); return
            p["min"]=v
        elif step=="edit_max":
            v = valid_int(text)
            if v is None:
                send(chat_id, "اكتب رقم أكبر من صفر"); return
            p["max"]=v
        elif step=="edit_name":
            p["name"]=text.strip()[:80]
        elif step=="edit_desc":
            p["desc"]=text.strip()[:500]
        save_services(prods); clear_state(uid); send(chat_id, f"✅ اتعدل واتحفظ: {esc(p['name'])}")
        return
    if step=="search_order":
        oid = text.strip(); orders = get_orders(); x = next((o for o in orders if o["oid"]==oid), None)
        clear_state(uid)
        if not x:
            send(chat_id, f"مفيش اوردر بالـ ID ده: {esc(oid)}"); return
        send(chat_id, f"📦 <b>اوردر {esc(x['oid'])}</b>\n\n🚀 {esc(x['service_name'])}\n📂 {esc(clean_cat_name(x.get('cat','')))} / {esc(x.get('subcat') or 'عام')}\n🔗 {esc(x['link'])}\n📦 {esc(x['qty'])}\n💰 {esc(x['total'])} ج\n📌 {esc(x['status'])}\n💳 {esc(x['pay_method'])}\n🧾 {esc(x['proof'])}\n🆔 {esc(x['uid'])}")
        return

    if step=="add_name":
        st["name"]=text.strip()[:80]; st["step"]="add_cat"; save_state(uid, st)
        cats = get_all_cats()
        kb = []
        row = []
        for c in cats:
            row.append({"text":f"{cat_emoji(c)} {c}","callback_data":f"addcat:{c}"})
            if len(row)==2:
                kb.append(row); row=[]
        if row:
            kb.append(row)
        send(chat_id, "📂 اختار المنصة للخدمة:", kb); return
    if step=="add_cat":
        found = find_cat(text, include_hidden=True)
        if not found:
            send(chat_id, "❌ مفيش منصة اسمها كدا. اختار من الزرار اللي فوق."); return
        st["cat"]=found; st["step"]="add_sub"; save_state(uid, st)
        subs = get_subcats(found)
        kb = []
        for s in subs:
            kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']}","callback_data":f"addsub:{found}|{s['name']}"}])
        kb.append([{"text":"➕ قسم فرعي جديد","callback_data":f"addsub_new:{found}"}])
        send(chat_id, "📁 اختار القسم الفرعي:", kb); return
    if step=="add_sub":
        cat = clean_cat_name(st.get("cat"))
        found = find_subcat(cat, text)
        if not found:
            send(chat_id, "❌ مفيش قسم فرعي اسمه كدا. اختار من الزرار."); return
        st["subcat"]=found; st["step"]="add_price"; save_state(uid, st); send(chat_id, "ابعت السعر لكل 1000 بالجنيه:")
        return
    if step=="add_sub_new":
        cat = clean_cat_name(st.get("cat")); new_name = clean_sub_name(text)
        subdata = get_subcats_data()
        lst = get_subcats(cat)
        if not find_subcat(cat, new_name):
            lst.append({"name": new_name, "emoji": "", "hidden": False})
            subdata[cat] = lst; save_subcats_data(subdata)
        st["subcat"]=new_name; st["step"]="add_price"; save_state(uid, st); send(chat_id, "ابعت السعر لكل 1000 بالجنيه:")
        return
    if step=="add_price":
        v = valid_amount(text)
        if v is None:
            send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["price"]=v; st["step"]="add_min"; save_state(uid, st); send(chat_id, "ابعت اقل كمية:")
        return
    if step=="add_min":
        v = valid_int(text)
        if v is None:
            send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["min"]=v; st["step"]="add_max"; save_state(uid, st); send(chat_id, "ابعت اكبر كمية:")
        return
    if step=="add_max":
        v = valid_int(text)
        if v is None:
            send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["max"]=v; st["step"]="add_desc"; save_state(uid, st); send(chat_id, "ابعت الوصف:")
        return
    if step=="add_desc":
        prods = get_services(); nid = str(len(prods)+1000); cat = find_cat(st.get("cat",""), include_hidden=True) or clean_cat_name(st.get("cat","TikTok"))
        sub = clean_sub_name(st.get("subcat") or "عام")
        prods.append({"id":nid,"name":st["name"],"cat":cat,"subcat":sub,"price":st["price"],"min":st["min"],"max":st["max"],"desc":text.strip()[:500],"active":True}); save_services(prods); clear_state(uid); send(chat_id, f"✅ اتحفظت: {esc(st['name'])} - {esc(st['price'])} ج / 1000 في {esc(cat)} / {esc(sub)}")
        return

    if step=="order_link":
        link = text.strip()
        if len(link) < 5:
            send(chat_id, "ابعت لينك صح."); return
        st["link"]=link; st["step"]="order_qty"; save_state(uid, st)
        prods = get_services(); p = next((x for x in prods if x["id"]==st["service_id"]), None)
        send(chat_id, f"📦 <b>اكتب الكمية</b>\n\nاقل كمية: {esc(p['min'])} - اكبر كمية: {esc(p['max'])}\nالسعر لكل 1000: {esc(p['price'])} ج")
        return
    if step=="order_qty":
        qty = valid_int(text)
        prods = get_services(); p = next((x for x in prods if x["id"]==st["service_id"]), None)
        if not p:
            send(chat_id, "الخدمة مش موجودة."); clear_state(uid); return
        if qty is None:
            send(chat_id, "اكتب رقم صح."); return
        if qty < p["min"] or qty > p["max"]:
            send(chat_id, f"الكمية لازم تبقا بين {esc(p['min'])} و {esc(p['max'])}"); return
        total = round(p["price"] * qty / 1000, 2)
        st["qty"]=qty; st["total"]=total; st["step"]="order_confirm"; save_state(uid, st)
        bal = get_balance(uid)
        kb = []
        if bal >= total:
            kb.append([{"text":f"✅ اطلب بالرصيد - {total} ج (رصيدك {bal} ج)","callback_data":"order_pay_balance"}])
        kb.append([{"text":"💳 دفع كاش للاوردر ده","callback_data":"order_pay_cash"}])
        kb.append([{"text":"💰 شحن رصيد","callback_data":"topup_start"}])
        kb.append([{"text":"❌ الغاء","callback_data":"order_cancel"}])
        send(chat_id, f"🧾 <b>تأكيد الطلب</b>\n\n🚀 {esc(p['name'])}\n🔗 {esc(st['link'])}\n📦 الكمية: {esc(qty)}\n💰 <b>السعر النهائي: {esc(total)} ج</b>\n💰 <b>رصيدك: {esc(bal)} ج</b>\n\nاختار طريقة الدفع:", kb)
        return
    if step=="order_proof":
        proof = text.strip() if text.strip() else "صورة اثبات"
        if has_photo and not text.strip():
            proof = "صورة اثبات التحويل"
        orders = get_orders()
        oid = "B" + str(len(orders)+1000)
        prods = get_services(); p = next((x for x in prods if x["id"]==st["service_id"]), None)
        new_order = {"oid":oid,"uid":uid,"service_id":st["service_id"],"service_name":p["name"] if p else "خدمة","cat":clean_cat_name(p["cat"]) if p else "","subcat":p.get("subcat") if p else "عام","link":st["link"],"qty":st["qty"],"total":st["total"],"pay_method":st.get("pay_method",""),"proof":proof[:300],"status":"pending_admin"}
        orders.append(new_order); save_orders(orders); clear_state(uid)
        send(chat_id, f"⏳ <b>تم استلام طلبك!</b>\n\n🆔 الاوردر: {esc(oid)}\n🚀 {esc(new_order['service_name'])}\n💰 {esc(new_order['total'])} ج\n\nفي انتظار تأكيد الادمن للدفع، وهبعتلك لما يبدأ التنفيذ.")
        send(ADMIN_ID, f"📦 <b>اوردر جديد {esc(oid)}</b>\n\n🚀 {esc(new_order['service_name'])}\n🔗 {esc(new_order['link'])}\n📦 {esc(new_order['qty'])}\n💰 {esc(new_order['total'])} ج\n💳 {esc(new_order['pay_method'])}\n🧾 {esc(new_order['proof'])}\n🆔 {esc(uid)}")
        return
