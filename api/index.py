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
    db_set("boost:services", [])
    db_set("boost:custom_cats", {})
    db_set("boost:hidden_cats", [])
    db_set("boost:deleted_cats", [])
    db_set("boost:orders", [])

CAT_EMOJI = {"【entity-Instagram¦canonical_name=Instagram】":"📸","TikTok":"🎶","【entity-Facebook¦canonical_name=Facebook】":"👥","YouTube":"▶","Telegram":"✈","WhatsApp":"💬","X":"𝕏","Spotify":"🎵","Kwai":"🎬","Snapchat":"👻","Threads":"🧵"}

def get_services():
    p = db_get("boost:services", [])
    if not isinstance(p, list):
        return []
    cleaned = []
    for x in p:
        if not isinstance(x, dict):
            continue
        if x.get("cat") and x.get("name"):
            if "active" not in x:
                x["active"] = True
            if "min" not in x:
                x["min"] = 100
            if "max" not in x:
                x["max"] = 10000
            cleaned.append(x)
    return cleaned

def save_services(p):
    db_set("boost:services", p)

def get_hidden_cats():
    v = db_get("boost:hidden_cats", [])
    return v if isinstance(v, list) else []

def save_hidden_cats(v):
    db_set("boost:hidden_cats", v)

def get_custom_cats():
    v = db_get("boost:custom_cats", {})
    return v if isinstance(v, dict) else {}

def save_custom_cats(v):
    db_set("boost:custom_cats", v)

def get_deleted_cats():
    v = db_get("boost:deleted_cats", [])
    return v if isinstance(v, list) else []

def save_deleted_cats(v):
    db_set("boost:deleted_cats", v)

def cat_emoji(c):
    cc = get_custom_cats()
    if c in cc:
        return cc[c]
    return CAT_EMOJI.get(c, '📦')

def get_all_cats():
    cats = []
    for c in CAT_EMOJI.keys():
        if c not in cats:
            cats.append(c)
    for p in get_services():
        if p["cat"] not in cats:
            cats.append(p["cat"])
    for c in get_custom_cats():
        if c not in cats:
            cats.append(c)
    deleted = get_deleted_cats()
    cats = [c for c in cats if c not in deleted]
    return cats

def find_cat(raw, include_hidden=False):
    if not raw:
        return None
    t = str(raw).strip()
    low = t.lower()
    mapping = {
        "tiktok":"TikTok","tik tok":"TikTok","تيك توك":"TikTok","تك توك":"TikTok",
        "instagram":"Instagram","انستا":"Instagram","انستجرام":"Instagram","insta":"Instagram",
        "【entity-facebook¦canonical_name=Facebook】":"【entity-Facebook¦canonical_name=Facebook】","فيسبوك":"【entity-Facebook¦canonical_name=Facebook】","فيس":"【entity-Facebook¦canonical_name=Facebook】",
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

def tg(m, d):
    try:
        requests.post(f"{API}/{m}", json=d, timeout=10)
    except:
        pass

BOTTOM_KB = {"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"👤 حسابي"},{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}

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
        if p["cat"] not in cats and p["cat"] not in hidden:
            cats.append(p["cat"])
    for c in get_custom_cats():
        if c not in cats and c not in hidden:
            if len([x for x in prods if x["cat"]==c])>0:
                cats.append(c)
    kb = []
    row = []
    for c in cats:
        cnt = len([x for x in prods if x["cat"]==c])
        row.append({"text":f"{cat_emoji(c)} {c} ({cnt})","callback_data":f"cat:{c}"})
        if len(row)==2:
            kb.append(row); row=[]
    if row:
        kb.append(row)
    return kb

def service_card(p, show_admin=False):
    status = "🟢 شغالة" if p.get("active", True) else "🔴 واقفة"
    admin_info = f"\n🆔 <b>ID:</b> {esc(p['id'])}" if show_admin else ""
    return f"━━━━━━━━━━━━━━\n{esc(cat_emoji(p['cat']))} <b>{esc(p['name'])}</b>\n━━━━━━━━━━━━━━\n\n💰 <b>السعر لكل 1000:</b> {esc(p['price'])} ج\n📦 <b>اقل كمية:</b> {esc(p['min'])}  |  <b>اكبر كمية:</b> {esc(p['max'])}\n📂 <b>القسم:</b> {esc(p['cat'])}  |  {status}{admin_info}\n\n📝 <b>الوصف:</b>\n{esc(p.get('desc',''))}\n\n⚠ <b>تنبيه:</b>\nالتنفيذ يدوي، بيتم خلال 24 ساعة بعد تأكيد الدفع."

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
        handle_cb(uid, chat_id, msg_id, data)
        return
    if "message" in upd:
        m = upd["message"]; uid = str(m["from"]["id"]); chat_id = m["chat"]["id"]; text = m.get("text","") or ""
        if not check_rate(uid):
            return
        if text.startswith("/start"):
            send(chat_id, "👋 أهلاً بيك في <b>Hoot Boost</b>\n\n🚀 خدمات تزويد لكل المنصات\n💰 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع", bottom=True)
            clear_state(uid)
        elif text.startswith("/wipe"):
            if is_admin(uid):
                wipe_all(); send(chat_id, "✅ اتمسح كل حاجة - البوت بقى فاضي.")
            else:
                send(chat_id, "❌ انت مش أدمن.")
        elif text.startswith("/admin"):
            if is_admin(uid):
                admin_panel(chat_id)
            else:
                send(chat_id, "❌ انت مش أدمن.")
        else:
            handle_text(uid, chat_id, text)

def admin_panel(chat_id):
    orders = get_orders()
    pending = [x for x in orders if x["status"]=="pending_admin"]
    inprog = [x for x in orders if x["status"]=="in_progress"]
    send(chat_id, f"🛠 <b>لوحة الأدمن - Hoot Boost</b>\n\n⏳ طلبات بانتظار تأكيد الدفع: {len(pending)}\n🔄 طلبات قيد التنفيذ: {len(inprog)}\n📦 إجمالي الخدمات: {len(get_services())}\n📋 إجمالي الاوردرات: {len(orders)}", [
        [{"text":f"⏳ طلبات الدفع ({len(pending)})","callback_data":"admin_orders"}],
        [{"text":f"🔄 قيد التنفيذ ({len(inprog)})","callback_data":"admin_inprog"}],
        [{"text":"📂 إدارة الأقسام","callback_data":"admin_cats"}],
        [{"text":"🛠 إدارة الخدمات","callback_data":"admin_manage"}],
        [{"text":"➕ إضافة خدمة","callback_data":"admin_add"}],
        [{"text":"🔍 بحث ب ID اوردر","callback_data":"admin_search"}],
        [{"text":"🗑 مسح كل الخدمات","callback_data":"admin_wipe"}],
    ])

def handle_cb(uid, chat_id, msg_id, data):
    admin_prefixes = ("admin_","cat_view:","cat_toggle:","cat_del:","cat_rename:","cat_emoji:","cat_add_new","ao_ok:","ao_no:","ao_done:","mcat:","mprod:","mdel:","medit_","mtoggle:","del:")
    if data.startswith(admin_prefixes) and not is_admin(uid):
        edit(chat_id, msg_id, "❌ انت مش أدمن.")
        return

    # --- ادمن: اوردرات ---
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
            send(ADMIN_ID, f"📦 <b>اوردر {esc(x['oid'])}</b>\n\n🚀 <b>الخدمة:</b> {esc(x['service_name'])}\n📂 <b>القسم:</b> {esc(x['cat'])}\n🔗 <b>اللينك:</b> {esc(x['link'])}\n📦 <b>الكمية:</b> {esc(x['qty'])}\n💰 <b>السعر:</b> {esc(x['total'])} ج\n💳 <b>الدفع:</b> {esc(x['pay_method'])}\n🧾 <b>الاثبات:</b> {esc(x['proof'])}\n🆔 <b>العميل:</b> {esc(x['uid'])}")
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
        oid = data[6:]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "in_progress"; save_orders(orders)
        send(str(x["uid"]), f"✅ <b>تم تأكيد دفعك!</b>\n\n🚀 {esc(x['service_name'])}\n📦 الكمية: {esc(x['qty'])}\n🔗 {esc(x['link'])}\n\nالاوردر دلوقتي قيد التنفيذ، وهبعتلك لما يخلص.")
        edit(chat_id, msg_id, f"✅ تم تأكيد اوردر {esc(oid)}\n\nروح اطلب دلوقتي من المنصة:\n🔗 {esc(x['link'])}\n📦 {esc(x['qty'])}")
    elif data.startswith("ao_no:"):
        oid = data[6:]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "rejected"; save_orders(orders)
        send(str(x["uid"]), f"❌ <b>تم رفض اوردرك {esc(oid)}</b>\n\nتواصل مع الدعم لمعرفة السبب: {SUPPORT}")
        edit(chat_id, msg_id, f"❌ تم رفض اوردر {esc(oid)}")
    elif data.startswith("ao_done:"):
        oid = data[8:]
        orders = get_orders()
        x = next((o for o in orders if o["oid"]==oid), None)
        if not x:
            edit(chat_id, msg_id, "الاوردر مش موجود."); return
        x["status"] = "done"; save_orders(orders)
        send(str(x["uid"]), f"🎉 <b>تم تنفيذ اوردرك!</b>\n\n🚀 {esc(x['service_name'])}\n📦 {esc(x['qty'])}\n🔗 {esc(x['link'])}\n\nشكراً لاستخدامك Hoot Boost ❤")
        edit(chat_id, msg_id, f"✅ تم انهاء اوردر {esc(oid)}")
    elif data=="admin_back":
        admin_panel(chat_id)
    # --- ادمن: اقسام ---
    elif data=="admin_cats":
        cats = get_all_cats()
        hidden = get_hidden_cats()
        kb = []
        for c in cats:
            kb.append([{"text":f"{cat_emoji(c)} {c} {'🙈 مخفي' if c in hidden else '👁 ظاهر'}","callback_data":f"cat_view:{c}"}])
        kb.append([{"text":"➕ إضافة قسم جديد","callback_data":"cat_add_new"}])
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(chat_id, msg_id, "📂 <b>إدارة الأقسام</b>\n\nدوس على أي قسم عشان تعدله:", kb)
    elif data.startswith("cat_view:"):
        cname = data[9:]
        hidden = get_hidden_cats()
        is_hidden = cname in hidden
        edit(chat_id, msg_id, f"📂 <b>{cat_emoji(cname)} {esc(cname)}</b>\n\nالحالة: {'مخفي 🙈' if is_hidden else 'ظاهر 👁'}", [
            [{"text":"✏ تعديل الاسم","callback_data":f"cat_rename:{cname}"}],
            [{"text":"🎨 تعديل الايموجي","callback_data":f"cat_emoji:{cname}"}],
            [{"text":"🙈 إخفاء" if not is_hidden else "👁 إظهار","callback_data":f"cat_toggle:{cname}"}],
            [{"text":"🗑 حذف القسم","callback_data":f"cat_del:{cname}"}],
            [{"text":"⬅ الأقسام","callback_data":"admin_cats"}],
        ])
    elif data.startswith("cat_toggle:"):
        cname = data[11:]
        hid = get_hidden_cats()
        if cname in hid:
            hid.remove(cname)
        else:
            hid.append(cname)
        save_hidden_cats(hid)
        edit(chat_id, msg_id, f"✅ تم {'إخفاء' if cname in hid else 'إظهار'} القسم {esc(cname)}", [[{"text":"⬅ الأقسام","callback_data":"admin_cats"}]])
    elif data.startswith("cat_del:"):
        cname = data[8:]
        prods = [x for x in get_services() if x["cat"]!=cname]; save_services(prods)
        cc = get_custom_cats()
        if cname in cc:
            del cc[cname]; save_custom_cats(cc)
        hid = get_hidden_cats()
        if cname in hid:
            hid.remove(cname); save_hidden_cats(hid)
        dele = get_deleted_cats()
        if cname not in dele:
            dele.append(cname); save_deleted_cats(dele)
        edit(chat_id, msg_id, f"✅ اتحذف القسم {esc(cname)} والخدمات اللي فيه.", [[{"text":"⬅ الأقسام","callback_data":"admin_cats"}]])
    elif data.startswith("cat_rename:"):
        cname = data[11:]; save_state(uid, {"step":"cat_rename","old_cat":cname}); edit(chat_id, msg_id, "✏ ابعت الاسم الجديد للقسم:")
    elif data.startswith("cat_emoji:"):
        cname = data[10:]; save_state(uid, {"step":"cat_emoji_edit","cat":cname}); edit(chat_id, msg_id, f"🎨 ابعت الايموجي الجديد لقسم {esc(cname)}:")
    elif data=="cat_add_new":
        save_state(uid, {"step":"cat_add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم القسم الجديد بالانجليزي؟ مثال: TikTok")
    # --- ادمن: خدمات ---
    elif data=="admin_manage":
        prods = get_services(); cats = []
        for p in prods:
            if p["cat"] not in cats:
                cats.append(p["cat"])
        kb = []; row = []
        for c in cats:
            cnt = len([x for x in prods if x["cat"]==c])
            row.append({"text":f"{cat_emoji(c)} {c} ({cnt})","callback_data":f"mcat:{c}"})
            if len(row)==2:
                kb.append(row); row=[]
        if row:
            kb.append(row)
        kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        if not prods:
            edit(chat_id, msg_id, "🛠 <b>مفيش خدمات خالص - البوت فاضي</b>", kb); return
        edit(chat_id, msg_id, "🛠 <b>إدارة الخدمات - اختر القسم:</b>", kb)
    elif data.startswith("mcat:"):
        cat = data[5:]; prods = [x for x in get_services() if x["cat"]==cat]; kb = []
        for p in prods:
            st = "🟢" if p.get("active", True) else "🔴"
            kb.append([{"text":f"{st} {esc(p['name'])} - {esc(p['price'])} ج / 1000","callback_data":f"mprod:{p['id']}"}])
        kb.append([{"text":"⬅ الأقسام","callback_data":"admin_manage"}])
        edit(chat_id, msg_id, f"📂 <b>{esc(cat)}</b> - {len(prods)} خدمة", kb)
    elif data.startswith("mprod:"):
        pid = data[6:]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            edit(chat_id, msg_id, "الخدمة مش موجودة."); return
        edit(chat_id, msg_id, service_card(p, show_admin=True), [
            [{"text":"🗑 حذف","callback_data":f"mdel:{pid}"},{"text":"⏸ تشغيل / ايقاف","callback_data":f"mtoggle:{pid}"}],
            [{"text":"💰 تعديل السعر / 1000","callback_data":f"medit_price:{pid}"}],
            [{"text":"📦 تعديل اقل كمية","callback_data":f"medit_min:{pid}"},{"text":"📦 تعديل اكبر كمية","callback_data":f"medit_max:{pid}"}],
            [{"text":"✏ تعديل الاسم","callback_data":f"medit_name:{pid}"},{"text":"📝 تعديل الوصف","callback_data":f"medit_desc:{pid}"}],
            [{"text":"⬅ رجوع","callback_data":f"mcat:{p['cat']}"}],
        ])
    elif data.startswith("mdel:"):
        pid = data[5:]; prods = [x for x in get_services() if x["id"]!=pid]; save_services(prods); edit(chat_id, msg_id, "✅ اتحذفت.")
    elif data.startswith("mtoggle:"):
        pid = data[8:]; prods = get_services()
        for p in prods:
            if p["id"]==pid:
                p["active"] = not p.get("active", True)
        save_services(prods); edit(chat_id, msg_id, "✅ اتعدلت الحالة.")
    elif data.startswith("medit_price:"):
        pid = data[12:]; save_state(uid, {"step":"edit_price","pid":pid}); edit(chat_id, msg_id, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_min:"):
        pid = data[10:]; save_state(uid, {"step":"edit_min","pid":pid}); edit(chat_id, msg_id, "ابعت اقل كمية جديدة:")
    elif data.startswith("medit_max:"):
        pid = data[10:]; save_state(uid, {"step":"edit_max","pid":pid}); edit(chat_id, msg_id, "ابعت اكبر كمية جديدة:")
    elif data.startswith("medit_name:"):
        pid = data[11:]; save_state(uid, {"step":"edit_name","pid":pid}); edit(chat_id, msg_id, "ابعت الاسم الجديد:")
    elif data.startswith("medit_desc:"):
        pid = data[11:]; save_state(uid, {"step":"edit_desc","pid":pid}); edit(chat_id, msg_id, "ابعت الوصف الجديد:")
    elif data=="admin_search":
        save_state(uid, {"step":"search_order"}); edit(chat_id, msg_id, "🔍 ابعت ID الاوردر اللي عايز تشوفه:")
    elif data=="admin_add":
        save_state(uid, {"step":"add_name"}); edit(chat_id, msg_id, "➕ ابعت اسم الخدمة:\nمثال: متابعين انستجرام")
    # --- مستخدم: تصفح ---
    elif data=="menu_shop":
        kb = cats_kb()
        if not kb:
            edit(chat_id, msg_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        edit(chat_id, msg_id, "🚀 <b>خدمات التزويد - اختر قسم:</b>", kb)
    elif data.startswith("cat:"):
        cat = data[4:]; kb = []
        for p in [x for x in get_services() if x["cat"]==cat and x.get("active", True)]:
            kb.append([{"text":f"{cat_emoji(cat)} {esc(p['name'])} - {esc(p['price'])} ج / 1000","callback_data":f"prod:{p['id']}"}])
        kb.append([{"text":"⬅ الأقسام","callback_data":"menu_shop"}])
        edit(chat_id, msg_id, f"📂 <b>{cat_emoji(cat)} {esc(cat)}</b>", kb)
    elif data.startswith("prod:"):
        pid = data[5:]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            return
        edit(chat_id, msg_id, service_card(p), [[{"text":"🛒 اطلب الآن","callback_data":f"order:{pid}"}],[{"text":"⬅ رجوع","callback_data":f"cat:{p['cat']}"}]])
    elif data.startswith("order:"):
        pid = data[6:]; p = next((x for x in get_services() if x["id"]==pid), None)
        if not p:
            return
        save_state(uid, {"step":"order_link","service_id":pid})
        edit(chat_id, msg_id, f"🔗 <b>ابعت لينك الحساب او البوست</b>\n\n🚀 الخدمة: {esc(p['name'])}\n📦 اقل كمية: {esc(p['min'])} - اكبر كمية: {esc(p['max'])}\n\nتأكد ان اللينك صح وان الحساب عام مش خاص.")
    elif data.startswith("order_confirm:"):
        st = get_state(uid)
        if not st.get("service_id"):
            edit(chat_id, msg_id, "الطلب اتلغى، ابدأ من الاول."); return
        edit(chat_id, msg_id, f"💳 <b>اختر طريقة الدفع:</b>\n\nحول {esc(st.get('total'))} ج على الرقم اللي هتختاره، وبعدين ابعت اثبات التحويل.", [
            [{"text":"🟣 فودافون كاش","callback_data":"pay_vod"}],
            [{"text":"🟢 اتصالات كاش","callback_data":"pay_ets"}],
            [{"text":"❌ الغاء","callback_data":"order_cancel"}],
        ])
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

def handle_text(uid, chat_id, text):
    if text in ("🏠 القائمة","القائمة"):
        kb = cats_kb()
        if not kb:
            send(chat_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر قسم:</b>", kb); return
    if text in ("🚀 خدمات التزويد","خدمات التزويد"):
        kb = cats_kb()
        if not kb:
            send(chat_id, "🛒 <b>مفيش خدمات خالص لسه</b>"); return
        send(chat_id, "🚀 <b>خدمات التزويد - اختر قسم:</b>", kb); return
    if text in ("📋 طلباتي","طلباتي"):
        orders = [x for x in get_orders() if str(x["uid"])==str(uid)]
        if not orders:
            send(chat_id, "📦 مفيش طلبات لسه."); return
        status_map = {"pending_admin":"⏳ بانتظار تأكيد الدفع","in_progress":"🔄 قيد التنفيذ","done":"✅ مكتمل","rejected":"❌ مرفوض"}
        txt = "📋 <b>طلباتك:</b>\n\n"
        for o in orders[-10:]:
            txt += f"━━━━━━━━━━━━━━\n🚀 {esc(o['service_name'])}\n📦 {esc(o['qty'])} - 💰 {esc(o['total'])} ج\n🔗 {esc(o['link'])}\n📌 {status_map.get(o['status'], o['status'])}\n🆔 {esc(o['oid'])}\n"
        send(chat_id, txt); return
    if text in ("👤 حسابي","حسابي"):
        orders = [x for x in get_orders() if str(x["uid"])==str(uid)]
        send(chat_id, f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n📦 عدد طلباتك: {len(orders)}"); return
    if text in ("🆘 الدعم","الدعم"):
        send(chat_id, f"🆘 الدعم: {SUPPORT}"); return

    st = get_state(uid); step = st.get("step")
    if not step:
        send(chat_id, "استخدم القائمة بالأسفل."); return

    # --- اقسام ---
    if step=="cat_add_name":
        new_name = text.strip()
        if find_cat(new_name, include_hidden=True):
            send(chat_id, "❌ القسم ده موجود اصلا. اكتب اسم تاني:"); return
        dele = get_deleted_cats()
        if new_name in dele:
            dele.remove(new_name); save_deleted_cats(dele)
        st["cat_name"] = new_name; st["step"]="cat_add_emoji"; save_state(uid, st); send(chat_id, "ابعت ايموجي القسم:"); return
    if step=="cat_add_emoji":
        cc = get_custom_cats(); cc[st.get("cat_name","قسم")] = text.strip(); save_custom_cats(cc); clear_state(uid); send(chat_id, f"✅ اتضاف قسم: {esc(text.strip())} {esc(st.get('cat_name'))}"); return
    if step=="cat_rename":
        old = st.get("old_cat"); new = text.strip()
        if new.lower()!=old.lower() and find_cat(new, include_hidden=True):
            send(chat_id, "❌ القسم ده موجود اصلا. اكتب اسم تاني:"); return
        prods = get_services()
        for p in prods:
            if p["cat"]==old:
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
        clear_state(uid); send(chat_id, f"✅ اتعدل القسم من {esc(old)} لـ {esc(new)}"); return
    if step=="cat_emoji_edit":
        cname = st.get("cat")
        cc = get_custom_cats(); cc[cname]=text.strip(); save_custom_cats(cc)
        clear_state(uid); send(chat_id, f"✅ اتعدل الايموجي بتاع قسم {esc(cname)} لـ {esc(text.strip())}"); return

    # --- تعديل خدمة ---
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
        send(chat_id, f"📦 <b>اوردر {esc(x['oid'])}</b>\n\n🚀 {esc(x['service_name'])}\n🔗 {esc(x['link'])}\n📦 {esc(x['qty'])}\n💰 {esc(x['total'])} ج\n📌 {esc(x['status'])}\n💳 {esc(x['pay_method'])}\n🧾 {esc(x['proof'])}\n🆔 {esc(x['uid'])}")
        return

    # --- اضافة خدمة ---
    if step=="add_name":
        st["name"]=text.strip()[:80]; st["step"]="add_cat"; save_state(uid, st); send(chat_id, "ابعت اسم القسم بالانجليزي؟ مثال: TikTok"); return
    if step=="add_cat":
        found = find_cat(text, include_hidden=True)
        if not found:
            send(chat_id, "❌ مفيش قسم اسمه كدا. اعمل القسم الاول من إدارة الأقسام، بعدين ارجع ضيف الخدمة."); return
        st["cat"]=found; st["step"]="add_price"; save_state(uid, st); send(chat_id, "ابعت السعر لكل 1000 بالجنيه:")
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
        prods = get_services(); nid = str(len(prods)+1000); cat = find_cat(st.get("cat",""), include_hidden=True) or st.get("cat","TikTok")
        prods.append({"id":nid,"name":st["name"],"cat":cat,"price":st["price"],"min":st["min"],"max":st["max"],"desc":text.strip()[:500],"active":True}); save_services(prods); clear_state(uid); send(chat_id, f"✅ اتحفظت: {esc(st['name'])} - {esc(st['price'])} ج / 1000 في قسم {esc(cat)}")
        return

    # --- اوردر ---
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
        send(chat_id, f"🧾 <b>تأكيد الطلب</b>\n\n🚀 {esc(p['name'])}\n🔗 {esc(st['link'])}\n📦 الكمية: {esc(qty)}\n💰 <b>السعر النهائي: {esc(total)} ج</b>\n\nلو تمام دوس تأكيد واختار طريقة الدفع.", [[{"text":"✅ تأكيد واختيار الدفع","callback_data":"order_confirm:ok"}],[{"text":"❌ الغاء","callback_data":"order_cancel"}]])
        return
    if step=="order_proof":
        orders = get_orders()
        oid = "B" + str(len(orders)+1000)
        prods = get_services(); p = next((x for x in prods if x["id"]==st["service_id"]), None)
        new_order = {"oid":oid,"uid":uid,"service_id":st["service_id"],"service_name":p["name"] if p else "خدمة","cat":p["cat"] if p else "","link":st["link"],"qty":st["qty"],"total":st["total"],"pay_method":st.get("pay_method",""),"proof":text[:300],"status":"pending_admin"}
        orders.append(new_order); save_orders(orders); clear_state(uid)
        send(chat_id, f"⏳ <b>تم استلام طلبك!</b>\n\n🆔 الاوردر: {esc(oid)}\n🚀 {esc(new_order['service_name'])}\n💰 {esc(new_order['total'])} ج\n\nفي انتظار تأكيد الادمن للدفع، وهبعتلك لما يبدأ التنفيذ.")
        send(ADMIN_ID, f"📦 <b>اوردر جديد {esc(oid)}</b>\n\n🚀 {esc(new_order['service_name'])}\n🔗 {esc(new_order['link'])}\n📦 {esc(new_order['qty'])}\n💰 {esc(new_order['total'])} ج\n💳 {esc(new_order['pay_method'])}\n🧾 {esc(new_order['proof'])}\n🆔 {esc(uid)}")
        return
