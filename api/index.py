import os, json, requests, html, time, hmac
from flask import Flask, request, jsonify
app = Flask(__name__)
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = os.environ.get("ADMIN_ID", "")
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "")
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
SUPPORT = "@hamedanany"
API = "https://api." + "tele" + "gram" + ".org/bot" + BOT_TOKEN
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
def clean_text(s):
    if not isinstance(s, str): return s
    s = s.strip()
    if "entity-" in s:
        try:
            after = s.split("entity-", 1)[1]
            for sep in ["]", "¦", "】", ")", " ", "[", "【"]:
                if sep in after:
                    after = after.split(sep)[0]
            s = after.strip()
        except:
            pass
    s = s.replace("[","").replace("]","").replace("【","").replace("】","").replace("¦","").replace("entity-","")
    return s.strip()

def db_get(k, d=None):
    global REDIS_DOWN
    if REDIS_DOWN or not redis:
        return MEM.get(k, d)
    try:
        v = redis.get(k)
        if v is None: return d
        if isinstance(v, bytes): v = v.decode()
        if isinstance(v, str):
            try: return json.loads(v)
            except: return v
        return v
    except:
        REDIS_DOWN = True
        return MEM.get(k, d)
def db_set(k, v):
    global REDIS_DOWN
    MEM[k] = v
    if REDIS_DOWN or not redis: return
    try: redis.set(k, json.dumps(v, ensure_ascii=False))
    except:
        REDIS_DOWN = True

def wipe_all():
    db_set("topreach:services", [])
    db_set("topreach:custom_plats", {})
    db_set("topreach:hidden_plats", [])
    db_set("topreach:deleted_plats", [])
    db_set("topreach:pending_orders", [])
    db_set("topreach:pending_topup", [])
    db_set("topreach:pending_withdraw", [])

PLATFORM_EMOJI = {"Insta"+"gram": "📸", "Tik"+"Tok": "🎶", "Face"+"book": "👥", "You"+"Tube": "▶", "Tele"+"gram": "✈", "Twit"+"ter": "🐦", "Kw"+"ai": "🧡", "Thre"+"ads": "🧵"}
PREVIEW_IDS = {"1","2","3","4","5","6","7","8"}

def get_services():
    p = db_get("topreach:services", None)
    if not isinstance(p, list) or not p:
        return []
    filtered = [x for x in p if str(x.get("id")) not in PREVIEW_IDS]
    cleaned = []
    changed = False
    for x in filtered:
        if not isinstance(x, dict): continue
        orig = str(x.get("platform",""))
        newp = clean_text(orig)
        if newp != orig: changed = True
        x["platform"] = newp
        if isinstance(x.get("sub"), str): x["sub"] = clean_text(x["sub"])
        if isinstance(x.get("name"), str): x["name"] = clean_text(x["name"])
        if x.get("platform") and x.get("name"): cleaned.append(x)
    if changed:
        save_services(cleaned)
    return cleaned
def save_services(p): db_set("topreach:services", p)
def get_hidden():
    v = db_get("topreach:hidden_plats", [])
    if not isinstance(v, list): return []
    return [clean_text(x) for x in v]
def save_hidden(v): db_set("topreach:hidden_plats", v)
def get_custom():
    v = db_get("topreach:custom_plats", {})
    if not isinstance(v, dict): return {}
    out = {}
    for k, val in v.items():
        out[clean_text(k)] = val
    return out
def save_custom(v): db_set("topreach:custom_plats", v)
def get_deleted():
    v = db_get("topreach:deleted_plats", [])
    if not isinstance(v, list): return []
    return [clean_text(x) for x in v]
def save_deleted(v): db_set("topreach:deleted_plats", v)
def plat_emoji(p):
    cc = get_custom()
    if p in cc: return cc[p]
    return PLATFORM_EMOJI.get(p, "📦")
def get_all_platforms():
    plats = []
    for c in PLATFORM_EMOJI.keys():
        if c not in plats: plats.append(c)
    for s in get_services():
        if s["platform"] not in plats: plats.append(s["platform"])
    for c in get_custom():
        if c not in plats: plats.append(c)
    dele = get_deleted()
    plats = [c for c in plats if c not in dele]
    return plats
def find_platform(raw, include_hidden=False):
    if not raw: return None
    t = str(raw).strip()
    low = t.lower()
    mapping = {
        "tik"+"tok": "Tik"+"Tok", "tik tok": "Tik"+"Tok", "تيك توك": "Tik"+"Tok", "تك توك": "Tik"+"Tok",
        "insta"+"gram": "Insta"+"gram", "انستا": "Insta"+"gram", "انستجرام": "Insta"+"gram", "insta": "Insta"+"gram",
        "face"+"book": "Face"+"book", "فيسبوك": "Face"+"book",
        "you"+"tube": "You"+"Tube", "يوتيوب": "You"+"Tube",
        "tele"+"gram": "Tele"+"gram", "تليجرام": "Tele"+"gram",
        "twit"+"ter": "Twit"+"ter", "تويتر": "Twit"+"ter", "x": "Twit"+"ter",
        "kw"+"ai": "Kw"+"ai", "كواي": "Kw"+"ai",
        "thre"+"ads": "Thre"+"ads", "ثريدز": "Thre"+"ads",
    }
    canonical = mapping.get(low, t)
    hidden = get_hidden() if not include_hidden else []
    for c in get_all_platforms():
        if c in hidden: continue
        if c.lower() == low: return c
        if c.lower() == canonical.lower(): return c
    return None
def get_subs(platform):
    subs = []
    for s in get_services():
        if s["platform"] == platform and s.get("sub") and s["sub"] not in subs:
            subs.append(s["sub"])
    return subs
def get_user(uid):
    u = db_get(f"topreach:user:{uid}", None)
    if not isinstance(u, dict):
        u = {"id":str(uid),"topup":0,"earnings":0,"held":0,"orders":[]}
        db_set(f"topreach:user:{uid}", u)
        users = db_get("topreach:users", [])
        if str(uid) not in users:
            users.append(str(uid)); db_set("topreach:users", users)
        return u
    if "held" not in u: u["held"] = 0
    if "topup" not in u: u["topup"] = 0
    if "earnings" not in u: u["earnings"] = 0
    if "orders" not in u: u["orders"] = []
    return u
def save_user(u): db_set(f"topreach:user:{u['id']}", u)
def get_state(uid):
    s = db_get(f"topreach:state:{uid}", {})
    return s if isinstance(s, dict) else {}
def save_state(uid, s): db_set(f"topreach:state:{uid}", s)
def clear_state(uid): db_set(f"topreach:state:{uid}", {})
def get_list(k):
    v = db_get(k, [])
    return v if isinstance(v, list) else []
def save_list(k, v): db_set(k, v)

def tg(m, d):
    try: requests.post(f"{API}/{m}", json=d, timeout=10)
    except: pass
BOTTOM_KB = {"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}
BOTTOM_TEXTS = {"🏠 القائمة","القائمة","🚀 خدمات التزويد","خدمات التزويد","📋 طلباتي","طلباتي","💰 شحن رصيد","شحن رصيد","👤 حسابي","حسابي","🆘 الدعم","الدعم"}
def send(chat_id, text, kb=None, bottom=False):
    d = {"chat_id":chat_id,"text":text,"parse_mode":"HTML"}
    if kb: d["reply_markup"] = {"inline_keyboard":kb}
    if bottom: d["reply_markup"] = BOTTOM_KB
    tg("sendMessage", d)
def edit(chat_id, msg_id, text, kb=None):
    d = {"chat_id":chat_id,"message_id":msg_id,"text":text,"parse_mode":"HTML"}
    if kb: d["reply_markup"] = {"inline_keyboard":kb}
    tg("editMessageText", d)
def service_card(s):
    return f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(s['name'])}</b>\n━━━━━━━━━━━━━━\n\n📱 <b>المنصة:</b> {esc(s['platform'])}\n📂 <b>القسم:</b> {esc(s.get('sub',''))}\n💰 <b>السعر لكل 1000:</b> {esc(s['price'])} ج\n📊 <b>الحد:</b> من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}\n\n📝 <b>الوصف:</b>\n{esc(s.get('desc',''))}\n\n⚠ تأكد من اللينك قبل الطلب، والاستلام عن طريق الدعم {SUPPORT}"
def plats_kb(prefix="plat:"):
    plats = [p for p in get_all_platforms() if p not in get_hidden()]
    kb = []; row = []
    for p in plats:
        cnt = len([x for x in get_services() if x["platform"] == p])
        row.append({"text":f"{plat_emoji(p)} {p} ({cnt})","callback_data":f"{prefix}{p}"})
        if len(row) == 2: kb.append(row); row = []
    if row: kb.append(row)
    return kb

@app.route("/", methods=["GET","POST"])
@app.route("/webhook", methods=["GET","POST"])
@app.route("/api/index", methods=["GET","POST"])
def webhook():
    if request.method == "GET": return jsonify({"ok":True})
    if WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(got, WEBHOOK_SECRET):
            return jsonify({"ok":False}), 403
    upd = request.get_json(force=True, silent=True) or {}
    try: handle(upd)
    except:
        try:
            if "message" in upd: send(upd["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
            if "callback_query" in upd: send(upd["callback_query"]["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
        except: pass
    return jsonify({"ok":True})

def handle(upd):
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data",""); chat_id = q["message"]["chat"]["id"]; msg_id = q["message"]["message_id"]
        if not check_rate(uid): return
        tg("answerCallbackQuery", {"callback_query_id":q["id"]})
        handle_cb(uid, chat_id, msg_id, data); return
    if "message" in upd:
        m = upd["message"]; uid = str(m["from"]["id"]); chat_id = m["chat"]["id"]; text = m.get("text","") or ""
        if not check_rate(uid): return
        if text.startswith("/start"):
            clear_state(uid)
            send(chat_id, "👋 أهلاً بيك في <b>TopReach</b>", bottom=True)
        elif text.startswith("/wipe"):
            if is_admin(uid): wipe_all(); send(chat_id, "✅ اتمسح كل حاجة - المتجر بقى فاضي.")
            else: send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/reset"):
            if is_admin(uid): wipe_all(); send(chat_id, "✅ اتمسحت كل الخدمات.")
            else: send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/admin"):
            clear_state(uid)
            if is_admin(uid): admin_panel(chat_id)
            else: send(chat_id, "❌ انت مش أدمن.")
        else: handle_text(uid, chat_id, text)

def admin_panel(chat_id):
    clear_state(chat_id)
    po = get_list("topreach:pending_orders"); pt = get_list("topreach:pending_topup"); pw = get_list("topreach:pending_withdraw")
    send(chat_id, f"🛠 <b>لوحة الأدمن - TopReach</b>\n\n📦 طلبات معلقة: {len(po)}\n⏳ شحن معلق: {len(pt)}\n⏳ سحب معلق: {len(pw)}\n📦 إجمالي الخدمات: {len(get_services())}", [
        [{"text":"📦 إدارة المنتجات","callback_data":"admin_products"}],
        [{"text":f"💰 شحن معلق ({len(pt)})","callback_data":"admin_topup"}],
        [{"text":"➕ إضافة خدمة","callback_data":"admin_add"}],
        [{"text":"🔍 بحث ب ID مستخدم","callback_data":"admin_search"}],
        [{"text":"👥 المستخدمين","callback_data":"admin_users"}],
        [{"text":"📂 إدارة المنصات","callback_data":"admin_cats"}],
        [{"text":f"📦 طلبات معلقة ({len(po)})","callback_data":"admin_orders"}],
        [{"text":"🧹 تنظيف","callback_data":"admin_cleanup"}],
        [{"text":"🗑 مسح كل حاجة","callback_data":"admin_wipe"}],
    ])

def handle_cb(uid, chat_id, msg_id, data):
    admin_prefixes = ("admin_","cat_view:","cat_toggle:","cat_del:","cat_rename:","cat_emoji:","cat_add_new","ao_ok:","ao_no:","mplat:","mserv:","mdel:","medit_","at_ok:","at_no:","aw_ok:","aw_no:","del:")
    if data.startswith(admin_prefixes) and not is_admin(uid):
        edit(chat_id, msg_id, "❌ انت مش أدمن."); return
    if data == "admin_wipe":
        wipe_all(); edit(chat_id, msg_id, "✅ اتمسح كل حاجة - المتجر بقى فاضي.")
    elif data == "admin_cleanup":
        servs = get_services(); seen = set(); out = []
        for s in servs:
            s["platform"] = clean_text(s["platform"]); s["sub"] = clean_text(s.get("sub","")); s["name"] = clean_text(s["name"])
            key = (s["platform"].lower(), s["sub"].lower(), s["name"].lower())
            if key in seen: continue
            seen.add(key); out.append(s)
        save_services(out)
        edit(chat_id, msg_id, f"✅ اتنضف. بقى {len(out)} خدمة من غير تكرار أو مسافات زيادة.", [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
    elif data == "admin_back":
        clear_state(uid); admin_panel(chat_id)
    elif data == "admin_cats":
        plats = get_all_platforms(); hidden = get_hidden(); kb = []
        for p in plats:
            kb.append([{"text":f"{plat_emoji(p)} {p} {'🙈 مخفي' if p in hidden else '👁 ظاهر'}","callback_data":f"cat_view:{p}"}])
        kb.append([{"text":"➕ إضافة منصة جديدة","callback_data":"cat_add_new"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, "📂 <b>إدارة المنصات</b>", kb)
    elif data.startswith("cat_view:"):
        p = data[9:]; hidden = get_hidden(); is_h = p in hidden
        edit(chat_id, msg_id, f"📂 <b>{plat_emoji(p)} {esc(p)}</b>\nالحالة: {'مخفي 🙈' if is_h else 'ظاهر 👁'}", [[{"text":"✏ تعديل الاسم","callback_data":f"cat_rename:{p}"}],[{"text":"🎨 تعديل الايموجي","callback_data":f"cat_emoji:{p}"}],[{"text":"🙈 إخفاء" if not is_h else "👁 إظهار","callback_data":f"cat_toggle:{p}"}],[{"text":"🗑 حذف","callback_data":f"cat_del:{p}"}],[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
    elif data.startswith("cat_toggle:"):
        p = data[11:]; hid = get_hidden()
        if p in hid: hid.remove(p)
        else: hid.append(p)
        save_hidden(hid); edit(chat_id, msg_id, f"✅ تم {'إخفاء' if p in hid else 'إظهار'} {esc(p)}", [[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
    elif data.startswith("cat_del:"):
        p = data[8:]; save_services([x for x in get_services() if x["platform"] != p])
        cc = get_custom()
        if p in cc: del cc[p]; save_custom(cc)
        hid = get_hidden()
        if p in hid: hid.remove(p); save_hidden(hid)
        dele = get_deleted()
        if p not in dele: dele.append(p); save_deleted(dele)
        edit(chat_id, msg_id, f"✅ اتحذفت منصة {esc(p)}", [[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
    elif data.startswith("cat_rename:"):
        save_state(uid, {"step":"cat_rename","old":data[11:]}); edit(chat_id, msg_id, "✏ ابعت الاسم الجديد للمنصة:")
    elif data.startswith("cat_emoji:"):
        save_state(uid, {"step":"cat_emoji_edit","plat":data[10:]}); edit(chat_id, msg_id, "🎨 ابعت الايموجي الجديد:")
    elif data == "cat_add_new":
        save_state(uid, {"step":"cat_add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم المنصة الجديدة بالانجليزي؟ مثال: " + "Tik" + "Tok")
    elif data == "admin_products":
        kb = plats_kb("mplat:")
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        if not get_services(): edit(chat_id, msg_id, "🛠 <b>مفيش خدمات خالص - المتجر فاضي</b>", kb); return
        edit(chat_id, msg_id, "🛠 <b>إدارة المنتجات - اختر المنصة:</b>", kb)
    elif data.startswith("mplat:"):
        plat = data[6:]; servs = [x for x in get_services() if x["platform"] == plat]; kb = []
        for s in servs: kb.append([{"text":f"{plat_emoji(plat)} {esc(s['name'])} - {esc(s['price'])} ج","callback_data":f"mserv:{s['id']}"}])
        kb.append([{"text":"⬅ المنصات","callback_data":"admin_products"}])
        edit(chat_id, msg_id, f"📂 <b>{esc(plat)}</b> - {len(servs)} خدمة", kb)
    elif data.startswith("mserv:"):
        sid = data[6:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s: edit(chat_id, msg_id, "الخدمة مش موجودة."); return
        edit(chat_id, msg_id, service_card(s), [[{"text":"🗑 حذف","callback_data":f"mdel:{sid}"}],[{"text":"💰 تعديل السعر","callback_data":f"medit_price:{sid}"},{"text":"📝 تعديل الوصف","callback_data":f"medit_desc:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"mplat:{s['platform']}"}]])
    elif data.startswith("mdel:"):
        sid = data[5:]; save_services([x for x in get_services() if x["id"] != sid]); edit(chat_id, msg_id, "✅ اتحذفت واتحفظت.")
    elif data.startswith("medit_price:"):
        save_state(uid, {"step":"edit_price","sid":data[12:]}); edit(chat_id, msg_id, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_desc:"):
        save_state(uid, {"step":"edit_desc","sid":data[11:]}); edit(chat_id, msg_id, "ابعت الوصف الجديد:")
    elif data == "admin_orders":
        lst = get_list("topreach:pending_orders")
        if not lst: edit(chat_id, msg_id, "مفيش طلبات معلقة."); return
        kb = []
        for i, x in enumerate(lst):
            kb.append([{"text":f"✅ تأكيد - {esc(x['name'])[:20]} - {esc(x['total'])} ج","callback_data":f"ao_ok:{i}"}])
            kb.append([{"text":f"❌ رفض - ID: {esc(x['uid'])}","callback_data":f"ao_no:{i}"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, f"📦 <b>طلبات معلقة: {len(lst)}</b>", kb)
        for i, x in enumerate(lst):
            send(ADMIN_ID, f"📦 <b>طلب #{i}</b>\n🛒 {esc(x['name'])}\n🔗 {esc(x['link'])}\n📊 الكمية: {esc(x['qty'])}\n💰 {esc(x['total'])} ج\n🆔 {esc(x['uid'])}")
    elif data.startswith("ao_ok:"):
        i = int(data[6:]); lst = get_list("topreach:pending_orders")
        if i >= len(lst): edit(chat_id, msg_id, "اتعالج خلاص."); return
        x = lst.pop(i); save_list("topreach:pending_orders", lst)
        u = get_user(str(x["uid"])); u["held"] = max(0, u.get("held",0) - x["total"]); u["orders"].append({"name":x["name"],"total":x["total"],"status":"done"}); save_user(u)
        send(str(x["uid"]), f"✅ <b>تم تنفيذ طلبك!</b>\n\n🛒 {esc(x['name'])}\n🔗 {esc(x['link'])}\n📊 {esc(x['qty'])}\n\nللاستفسار: {SUPPORT}")
        edit(chat_id, msg_id, "✅ تم التأكيد.")
    elif data.startswith("ao_no:"):
        i = int(data[6:]); lst = get_list("topreach:pending_orders")
        if i >= len(lst): edit(chat_id, msg_id, "اتعالج خلاص."); return
        x = lst.pop(i); save_list("topreach:pending_orders", lst)
        u = get_user(str(x["uid"])); u["topup"] += x.get("use_top",0); u["earnings"] += x.get("use_earn",0); u["held"] = max(0, u.get("held",0) - x["total"]); save_user(u)
        send(str(x["uid"]), f"❌ <b>تم رفض طلبك</b>\n🛒 {esc(x['name'])}\n💰 {esc(x['total'])} ج رجعت لرصيدك\nتواصل مع الدعم: {SUPPORT}")
        edit(chat_id, msg_id, "❌ تم الرفض ورجعت الفلوس.")
    elif data == "admin_topup":
        lst = get_list("topreach:pending_topup")
        if not lst: edit(chat_id, msg_id, "مفيش شحن معلق."); return
        kb = []
        for i, x in enumerate(lst): kb.append([{"text":f"✅ {esc(x['amount'])} ج - {esc(x['uid'])}","callback_data":f"at_ok:{i}"},{"text":"❌","callback_data":f"at_no:{i}"}])
        edit(chat_id, msg_id, "⏳ <b>شحن معلق:</b>", kb)
    elif data.startswith("at_ok:"):
        i = int(data[6:]); lst = get_list("topreach:pending_topup"); x = lst.pop(i); save_list("topreach:pending_topup", lst); u = get_user(str(x["uid"])); u["topup"] += x["amount"]; save_user(u); send(str(x["uid"]), f"✅ تم شحن {esc(x['amount'])} ج"); edit(chat_id, msg_id, "✅ تم الشحن.")
    elif data.startswith("at_no:"):
        i = int(data[6:]); lst = get_list("topreach:pending_topup"); lst.pop(i); save_list("topreach:pending_topup", lst); edit(chat_id, msg_id, "❌ تم الرفض.")
    elif data == "admin_withdraw":
        lst = get_list("topreach:pending_withdraw")
        if not lst: edit(chat_id, msg_id, "مفيش سحب معلق."); return
        kb = []
        for i, x in enumerate(lst): kb.append([{"text":f"✅ {esc(x['amount'])} ج - {esc(x['uid'])}","callback_data":f"aw_ok:{i}"},{"text":"❌","callback_data":f"aw_no:{i}"}])
        edit(chat_id, msg_id, "⏳ <b>سحب معلق:</b>", kb)
    elif data.startswith("aw_ok:"):
        i = int(data[6:]); lst = get_list("topreach:pending_withdraw"); x = lst.pop(i); save_list("topreach:pending_withdraw", lst); send(str(x["uid"]), f"✅ تم قبول سحب {esc(x['amount'])} ج"); edit(chat_id, msg_id, "✅ تم القبول.")
    elif data.startswith("aw_no:"):
        i = int(data[6:]); lst = get_list("topreach:pending_withdraw"); x = lst.pop(i); save_list("topreach:pending_withdraw", lst); u = get_user(str(x["uid"])); u["earnings"] += x["amount"]; save_user(u); send(str(x["uid"]), "❌ تم رفض السحب."); edit(chat_id, msg_id, "❌ تم الرفض.")
    elif data == "admin_search":
        save_state(uid, {"step":"search_user"}); edit(chat_id, msg_id, "🔍 ابعت ID المستخدم:")
    elif data == "admin_users":
        users = db_get("topreach:users", [])
        txt = f"👥 <b>المستخدمين: {len(users)}</b>\n\n"
        for uid2 in users[:20]:
            u = get_user(uid2); txt += f"🆔 {esc(uid2)} | 💰 {esc(u['topup']+u['earnings'])} ج | 🔒 {esc(u.get('held',0))} ج\n"
        edit(chat_id, msg_id, txt, [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
    elif data == "admin_add":
        save_state(uid, {"step":"add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم الخدمة:")
    elif data == "menu_services" or data == "menu_shop":
        kb = plats_kb()
        if not kb: edit(chat_id, msg_id, "🛒 <b>المتجر فاضي - مفيش خدمات خالص</b>"); return
        edit(chat_id, msg_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("plat:"):
        plat = data[5:]; subs = get_subs(plat); kb = []
        for sub in subs:
            cnt = len([x for x in get_services() if x["platform"] == plat and x.get("sub") == sub])
            kb.append([{"text":f"📂 {esc(sub)} ({cnt})","callback_data":f"sub:{plat}|{sub}"}])
        kb.append([{"text":"⬅ المنصات","callback_data":"menu_services"}])
        if not subs: edit(chat_id, msg_id, "مفيش أقسام في المنصة دي."); return
        edit(chat_id, msg_id, f"{plat_emoji(plat)} <b>{esc(plat)} - اختر القسم:</b>", kb)
    elif data.startswith("sub:"):
        rest = data[4:]; plat, sub = rest.split("|", 1); servs = [x for x in get_services() if x["platform"] == plat and x.get("sub") == sub]; kb = []
        for s in servs: kb.append([{"text":f"{plat_emoji(plat)} {esc(s['name'])} - {esc(s['price'])} ج / 1000","callback_data":f"serv:{s['id']}"}])
        kb.append([{"text":"⬅ الأقسام","callback_data":f"plat:{plat}"}])
        edit(chat_id, msg_id, f"📂 <b>{esc(plat)} - {esc(sub)}</b>", kb)
    elif data.startswith("serv:"):
        sid = data[5:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s: return
        edit(chat_id, msg_id, service_card(s), [[{"text":"🛒 اطلب الآن","callback_data":f"buy:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"sub:{s['platform']}|{s.get('sub','')}"}]])
    elif data.startswith("buy:"):
        sid = data[4:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s: return
        save_state(uid, {"step":"order_link","sid":sid}); edit(chat_id, msg_id, f"🛒 <b>{esc(s['name'])}</b>\n\nابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username")
    elif data == "menu_topup":
        edit(chat_id, msg_id, "💰 <b>شحن رصيد</b>", [[{"text":"🟣 فودافون كاش","callback_data":"topup_vod"},{"text":"🟢 اتصالات كاش","callback_data":"topup_ets"}]])
    elif data in ("topup_vod","topup_ets"):
        method = "فودافون كاش" if data == "topup_vod" else "اتصالات كاش"; save_state(uid, {"step":"topup_amount","method":method}); edit(chat_id, msg_id, f"حول على الرقم ده:\n{VOD_NUMBER if data=='topup_vod' else ETS_NUMBER}\n\nاكتب المبلغ اللي عايز تشحنه بـ {method}:")
    elif data == "confirm_order":
        st = get_state(uid)
        if st.get("step") != "order_confirm": edit(chat_id, msg_id, "الطلب انتهى."); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s: edit(chat_id, msg_id, "الخدمة مش موجودة."); return
        total = round(s["price"] * st["qty"] / 1000, 2)
        u = get_user(uid); avail = u["topup"] + u["earnings"]
        if avail < total: edit(chat_id, msg_id, f"❌ رصيدك مش كافي.\nالمتاح: {esc(avail)} ج\nالمطلوب: {esc(total)} ج"); return
        need = total; use_top = min(u["topup"], need); use_earn = need - use_top
        u["topup"] -= use_top; u["earnings"] -= use_earn; u["held"] = u.get("held",0) + total; save_user(u)
        lst = get_list("topreach:pending_orders"); lst.append({"uid":uid,"sid":st["sid"],"name":s["name"],"link":st["link"],"qty":st["qty"],"total":total,"use_top":use_top,"use_earn":use_earn}); save_list("topreach:pending_orders", lst)
        clear_state(uid); edit(chat_id, msg_id, f"⏳ <b>تم استلام طلبك وهو في انتظار تأكيد الأدمن</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج اتحجزت من رصيدك")
        send(ADMIN_ID, f"📦 <b>طلب تزويد جديد</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج\n🆔 {esc(uid)}")
    elif data == "cancel_order":
        clear_state(uid); edit(chat_id, msg_id, "❌ اتلغى الطلب.")

def handle_text(uid, chat_id, text):
    if text.startswith("/") or text in BOTTOM_TEXTS:
        clear_state(uid)
        if text.startswith("/admin"):
            if is_admin(uid): admin_panel(chat_id)
            else: send(chat_id, "❌ انت مش أدمن.")
            return
        if text.startswith("/start"):
            send(chat_id, "👋 أهلاً بيك في TopReach", bottom=True); return
        if text.startswith("/wipe") or text.startswith("/reset"):
            if is_admin(uid): wipe_all(); send(chat_id, "✅ اتمسح كل حاجة.")
            else: send(chat_id, "❌ انت مش أدمن.")
            return
    if text in ("🏠 القائمة","القائمة"):
        kb = plats_kb()
        if not kb: send(chat_id, "🛒 <b>المتجر فاضي - مفيش خدمات خالص</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("🚀 خدمات التزويد","خدمات التزويد"):
        kb = plats_kb()
        if not kb: send(chat_id, "🛒 <b>المتجر فاضي</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("💰 شحن رصيد","شحن رصيد"):
        send(chat_id, "💰 <b>شحن رصيد</b>", [[{"text":"🟣 فودافون كاش","callback_data":"topup_vod"},{"text":"🟢 اتصالات كاش","callback_data":"topup_ets"}]]); return
    if text in ("👤 حسابي","حسابي"):
        u = get_user(uid); send(chat_id, f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n🟣 شحن: {esc(u['topup'])} ج\n🟢 أرباح: {esc(u['earnings'])} ج\n🔒 محجوز: {esc(u.get('held',0))} ج\n\n🛒 المتاح تشتري بيه = شحن + أرباح\n🏧 المتاح تسحبه = {esc(u['earnings'])} ج (أرباح فقط)"); return
    if text in ("📋 طلباتي","طلباتي"):
        u = get_user(uid); po = [x for x in get_list("topreach:pending_orders") if str(x["uid"]) == str(uid)]
        txt = ""
        if po: txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- {esc(x['name'])} - {esc(x['total'])} ج (محجوز)" for x in po]) + "\n\n"
        if not u["orders"] and not po: txt = "📦 مفيش طلبات."
        elif u["orders"]: txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- {esc(o['name'])} - {esc(o['total'])} ج" for o in u["orders"]])
        send(chat_id, txt); return
    if text in ("🆘 الدعم","الدعم"): send(chat_id, f"🆘 الدعم: {SUPPORT}"); return
    st = get_state(uid); step = st.get("step")
    if not step: send(chat_id, "استخدم القائمة بالأسفل.", bottom=True); return
    if step == "cat_add_name":
        nn = text.strip()
        if find_platform(nn, include_hidden=True): send(chat_id, "❌ المنصة دي موجودة اصلا. اكتب اسم تاني:"); return
        dele = get_deleted()
        if nn in dele: dele.remove(nn); save_deleted(dele)
        st["plat_name"] = nn; st["step"] = "cat_add_emoji"; save_state(uid, st); send(chat_id, "ابعت ايموجي المنصة:"); return
    if step == "cat_add_emoji":
        cc = get_custom(); cc[st.get("plat_name","منصة")] = text.strip(); save_custom(cc); clear_state(uid); send(chat_id, f"✅ اتضافت منصة: {esc(text.strip())} {esc(st.get('plat_name'))}"); return
    if step == "cat_rename":
        old = st.get("old"); new = text.strip()
        if new.lower() != old.lower() and find_platform(new, include_hidden=True): send(chat_id, "❌ المنصة دي موجودة اصلا."); return
        servs = get_services()
        for s in servs:
            if s["platform"] == old: s["platform"] = new
        save_services(servs)
        cc = get_custom()
        if old in cc: cc[new] = cc.pop(old); save_custom(cc)
        hid = get_hidden()
        if old in hid: hid.remove(old); hid.append(new); save_hidden(hid)
        dele = get_deleted()
        if old not in dele: dele.append(old); save_deleted(dele)
        if new in dele: dele.remove(new); save_deleted(dele)
        clear_state(uid); send(chat_id, f"✅ اتعدلت من {esc(old)} لـ {esc(new)}"); return
    if step == "cat_emoji_edit":
        cc = get_custom(); cc[st.get("plat")] = text.strip(); save_custom(cc); clear_state(uid); send(chat_id, f"✅ اتعدل الايموجي لـ {esc(text.strip())}"); return
    if step in ("edit_price","edit_desc"):
        sid = st.get("sid"); servs = get_services(); s = next((x for x in servs if x["id"] == sid), None)
        if not s: send(chat_id, "الخدمة مش موجودة."); clear_state(uid); return
        if step == "edit_price":
            v = valid_amount(text)
            if v is None: send(chat_id, "اكتب رقم أكبر من صفر"); return
            s["price"] = v
        else: s["desc"] = text.strip()[:500]
        save_services(servs); clear_state(uid); send(chat_id, f"✅ اتعدلت: {esc(s['name'])}"); return
    if step == "search_user":
        target = text.strip(); servs = [x for x in get_services() if str(x.get("seller")) == target]
        u = get_user(target) if target.isdigit() else None
        clear_state(uid)
        if u: send(chat_id, f"👤 <b>مستخدم {esc(target)}</b>\n🟣 شحن: {esc(u['topup'])} ج\n🟢 أرباح: {esc(u['earnings'])} ج\n🔒 محجوز: {esc(u.get('held',0))} ج")
        if not servs: send(chat_id, f"مفيش خدمات للمستخدم {esc(target)}"); return
        for s in servs: send(chat_id, service_card(s))
        return
    if step == "topup_amount":
        amt = valid_amount(text)
        if amt is None: send(chat_id, "اكتب مبلغ أكبر من صفر"); return
        st["amount"] = amt; st["step"] = "topup_proof"; save_state(uid, st); num = VOD_NUMBER if st['method'] == "فودافون كاش" else ETS_NUMBER; send(chat_id, f"حول {esc(amt)} ج على الرقم ده:\n{num}\n\nبعد ما تحول، هتجيلك رسالة فيها رقم العملية، انسخه وابعته هنا:")
    elif step == "topup_proof":
        lst = get_list("topreach:pending_topup"); lst.append({"uid":uid,"amount":st["amount"],"method":st["method"],"proof":text[:100]}); save_list("topreach:pending_topup", lst); clear_state(uid); send(chat_id, f"⏳ اتبعت للأدمن وفي انتظار التأكيد.\n\nلو مستعجل تواصل مع الدعم: {SUPPORT}"); send(ADMIN_ID, f"💰 شحن جديد\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج\nالطريقة: {esc(st['method'])}\nإثبات: {esc(text[:100])}")
    elif step == "order_link":
        if not text.strip().startswith("https://"):
            send(chat_id, "❌ ابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username"); return
        st["link"] = text.strip(); st["step"] = "order_qty"; save_state(uid, st)
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        send(chat_id, f"✅ تمام.\n\nاكتب الكمية (من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}):")
    elif step == "order_qty":
        try: qty = int(float(text.strip()))
        except: send(chat_id, "اكتب رقم صحيح للكمية"); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s: send(chat_id, "الخدمة مش موجودة."); clear_state(uid); return
        if qty < s.get("min",1) or qty > s.get("max",100000): send(chat_id, f"❌ الكمية لازم تكون من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}"); return
        total = round(s["price"] * qty / 1000, 2)
        st["qty"] = qty; st["step"] = "order_confirm"; save_state(uid, st)
        send(chat_id, f"📋 <b>تأكيد الطلب</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 الكمية: {esc(qty)}\n💰 الإجمالي: {esc(total)} ج", [[{"text":"✅ تأكيد","callback_data":"confirm_order"},{"text":"❌ إلغاء","callback_data":"cancel_order"}]])
    elif step == "withdraw_amount":
        amt = valid_amount(text)
        if amt is None: send(chat_id, "اكتب مبلغ أكبر من صفر"); return
        u = get_user(uid)
        if amt > u["earnings"]: send(chat_id, f"❌ أرباحك المتاحة {esc(u['earnings'])} ج بس."); return
        u["earnings"] -= amt; save_user(u); st["amount"] = amt; st["step"] = "withdraw_method"; save_state(uid, st); send(chat_id, "اكتب فودافون أو اتصالات:")
    elif step == "withdraw_method": st["method"] = text.strip()[:20]; st["step"] = "withdraw_number"; save_state(uid, st); send(chat_id, "ابعت رقم الكاش:")
    elif step == "withdraw_number":
        lst = get_list("topreach:pending_withdraw"); lst.append({"uid":uid,"amount":st["amount"],"method":st["method"],"number":text.strip()[:20]}); save_list("topreach:pending_withdraw", lst); clear_state(uid); send(chat_id, "⏳ اتبعت للأدمن."); send(ADMIN_ID, f"🏧 سحب\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج\nالطريقة: {esc(st['method'])}\nالرقم: {esc(text.strip()[:20])}")
    elif step == "add_name": st["name"] = text.strip()[:80]; st["step"] = "add_platform"; save_state(uid, st); send(chat_id, "ابعت اسم المنصة بالانجليزي؟ مثال: " + "Insta" + "gram")
    elif step == "add_platform":
        found = find_platform(text, include_hidden=True)
        if not found: send(chat_id, "❌ مفيش منصة بالاسم ده. اعمل المنصة الأول من إدارة المنصات، بعدين ارجع ضيف الخدمة."); return
        st["platform"] = found; st["step"] = "add_sub"; save_state(uid, st); send(chat_id, "ابعت اسم القسم؟ مثال: متابعين / لايكات / مشاهدات")
    elif step == "add_sub": st["sub"] = clean_text(text)[:40]; st["step"] = "add_price"; save_state(uid, st); send(chat_id, "ابعت السعر لكل 1000:")
    elif step == "add_price":
        v = valid_amount(text)
        if v is None: send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["price"] = v; st["step"] = "add_min"; save_state(uid, st); send(chat_id, "ابعت أقل كمية؟ مثال: 100")
    elif step == "add_min":
        v = valid_amount(text)
        if v is None: send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["min"] = int(v); st["step"] = "add_max"; save_state(uid, st); send(chat_id, "ابعت أكبر كمية؟ مثال: 100000")
    elif step == "add_max":
        v = valid_amount(text)
        if v is None: send(chat_id, "اكتب رقم أكبر من صفر"); return
        st["max"] = int(v); st["step"] = "add_desc"; save_state(uid, st); send(chat_id, "ابعت الوصف:")
    elif step == "add_desc":
        servs = get_services(); nid = str(len(servs) + 1000); plat = find_platform(st.get("platform",""), include_hidden=True) or st.get("platform","Insta"+"gram")
        servs.append({"id":nid,"name":st["name"],"platform":plat,"sub":st["sub"],"price":st["price"],"min":st["min"],"max":st["max"],"desc":text.strip()[:500],"emoji":plat_emoji(plat)}); save_services(servs); clear_state(uid); send(chat_id, f"✅ اتحفظت: {esc(st['name'])} - {esc(st['price'])} ج / 1000 في {esc(plat)} - {esc(st['sub'])}")
