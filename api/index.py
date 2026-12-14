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
VOD = "01001399284"
ETS = "01116335907"
MEM = {}
RATE = {}
REDIS_DOWN = False
try:
    from upstash_redis import Redis
    redis = Redis(url=UPSTASH_URL, token=UPSTASH_TOKEN) if UPSTASH_URL and UPSTASH_TOKEN else None
except: redis = None
def is_admin(u): return str(ADMIN_ID) != "" and str(u) == str(ADMIN_ID)
# --- المشرفين - إضافة فقط ---
def get_mods():
    v = db_get("topreach:mods", {})
    return v if isinstance(v, dict) else {}
def save_mods(v): db_set("topreach:mods", v)
def is_mod(u): return str(u) in get_mods()
def has_perm(u, perm):
    if is_admin(u): return True
    m = get_mods().get(str(u))
    if not m: return False
    return perm in m.get("perms", [])
def can_admin(u): return is_admin(u) or is_mod(u)
MOD_PERMS = [("orders","📦 طلبات"),("topup","💰 شحن"),("products","📦 منتجات"),("cats","📂 منصات"),("users","👥 مستخدمين"),("search","🔍 بحث")]
def esc(s): return html.escape(str(s), quote=False) if s is not None else ""
def check_rate(u):
    n = time.time()
    if n - RATE.get(str(u), 0) < 0.7: return False
    RATE[str(u)] = n
    return True
def valid_amount(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except: return None
def clean_text(s):
    if not isinstance(s, str): return s
    s = s.strip()
    if "entity-" in s:
        try:
            a = s.split("entity-", 1)[1]
            for sep in ["]", "¦", "】", ")", " ", "[", "【"]:
                if sep in a: a = a.split(sep)[0]
            s = a.strip()
        except: pass
    return s.replace("[", "").replace("]", "").replace("【", "").replace("】", "").replace("¦", "").replace("entity-", "").strip()
def db_get(k, d=None):
    global REDIS_DOWN
    if REDIS_DOWN or not redis: return MEM.get(k, d)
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
    except: REDIS_DOWN = True
def wipe_all():
    db_set("topreach:services", [])
    db_set("topreach:custom_plats", {})
    db_set("topreach:hidden_plats", [])
    db_set("topreach:hidden_subs", [])
    db_set("topreach:deleted_plats", [])
    db_set("topreach:pending_orders", [])
    db_set("topreach:pending_topup", [])
    db_set("topreach:all_orders", [])
    db_set("topreach:all_topups", [])
    db_set("topreach:counter", 0)
PLAT_EMOJI = {"Insta" + "gram": "📸", "Tik" + "Tok": "🎶", "Face" + "book": "👥", "You" + "Tube": "▶", "Tele" + "gram": "✈", "Twit" + "ter": "🐦", "Kw" + "ai": "🧡", "Thre" + "ads": "🧵"}
def get_services():
    p = db_get("topreach:services", None)
    if not isinstance(p, list) or not p: return []
    out = []
    changed = False
    for x in p:
        if not isinstance(x, dict): continue
        o1 = x.get("platform", "")
        x["platform"] = clean_text(x.get("platform", ""))
        x["sub"] = clean_text(x.get("sub", ""))
        x["name"] = clean_text(x.get("name", ""))
        if "hidden" not in x: x["hidden"] = False
        if x["platform"] != o1: changed = True
        if x.get("platform") and x.get("name"): out.append(x)
    if changed: save_services(out)
    return out
def save_services(p): db_set("topreach:services", p)
def get_hidden():
    v = db_get("topreach:hidden_plats", [])
    return [clean_text(x) for x in v] if isinstance(v, list) else []
def save_hidden(v): db_set("topreach:hidden_plats", v)
def get_hidden_subs():
    v = db_get("topreach:hidden_subs", [])
    return v if isinstance(v, list) else []
def save_hidden_subs(v): db_set("topreach:hidden_subs", v)
def is_sub_hidden(pl, sub): return f"{pl}|{sub}" in get_hidden_subs()
def toggle_sub_hidden(pl, sub):
    lst = get_hidden_subs()
    key = f"{pl}|{sub}"
    if key in lst: lst.remove(key)
    else: lst.append(key)
    save_hidden_subs(lst)
    return key in lst
def toggle_svc_hidden(sid):
    servs = get_services()
    for s in servs:
        if str(s.get("id")) == str(sid):
            s["hidden"] = not s.get("hidden", False)
            save_services(servs)
            return s.get("hidden")
    return False
def get_custom():
    v = db_get("topreach:custom_plats", {})
    if not isinstance(v, dict): return {}
    return {clean_text(k): val for k, val in v.items()}
def save_custom(v): db_set("topreach:custom_plats", v)
def get_deleted():
    v = db_get("topreach:deleted_plats", [])
    return [clean_text(x) for x in v] if isinstance(v, list) else []
def save_deleted(v): db_set("topreach:deleted_plats", v)
def plat_emoji(p):
    cc = get_custom()
    return cc.get(p, PLAT_EMOJI.get(p, "📦"))
def get_all_plats():
    pls = []
    for c in PLAT_EMOJI.keys():
        if c not in pls: pls.append(c)
    for s in get_services():
        if s["platform"] not in pls: pls.append(s["platform"])
    for c in get_custom():
        if c not in pls: pls.append(c)
    dele = get_deleted()
    return [c for c in pls if c not in dele]
def find_plat(raw, inc_hidden=False):
    if not raw: return None
    t = str(raw).strip()
    low = t.lower()
    mp = {"tik" + "tok": "Tik" + "Tok", "tik tok": "Tik" + "Tok", "تيك توك": "Tik" + "Tok", "تك توك": "Tik" + "Tok", "insta" + "gram": "Insta" + "gram", "انستا": "Insta" + "gram", "انستجرام": "Insta" + "gram", "insta": "Insta" + "gram", "face" + "book": "Face" + "book", "فيسبوك": "Face" + "book", "you" + "tube": "You" + "Tube", "يوتيوب": "You" + "Tube", "tele" + "gram": "Tele" + "gram", "تليجرام": "Tele" + "gram", "twit" + "ter": "Twit" + "ter", "تويتر": "Twit" + "ter", "x": "Twit" + "ter", "kw" + "ai": "Kw" + "ai", "كواي": "Kw" + "ai", "thre" + "ads": "Thre" + "ads", "ثريدز": "Thre" + "ads"}
    can = mp.get(low, t)
    hid = get_hidden() if not inc_hidden else []
    for c in get_all_plats():
        if c in hid: continue
        if c.lower() == low or c.lower() == can.lower(): return c
    return None
def get_subs(pl):
    subs = []
    for s in get_services():
        if s["platform"] == pl and s.get("sub") and s["sub"] not in subs: subs.append(s["sub"])
    return subs
def get_user(uid):
    u = db_get(f"topreach:user:{uid}", None)
    if not isinstance(u, dict):
        u = {"id": str(uid), "topup": 0, "held": 0, "orders": []}
        db_set(f"topreach:user:{uid}", u)
        us = db_get("topreach:users", [])
        if str(uid) not in us: us.append(str(uid)); db_set("topreach:users", us)
        return u
    if "held" not in u: u["held"] = 0
    if "topup" not in u: u["topup"] = 0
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
def next_no():
    c = db_get("topreach:counter", 0)
    try: c = int(c)
    except: c = 0
    c += 1
    if c <= 0: c = 1
    db_set("topreach:counter", c)
    return c
def ensure_numbers():
    changed = False
    for key in ["topreach:pending_orders", "topreach:pending_topup", "topreach:all_orders", "topreach:all_topups"]:
        lst = get_list(key)
        for x in lst:
            if isinstance(x, dict) and not x.get("no"):
                x["no"] = next_no()
                changed = True
        if changed:
            save_list(key, lst)
    return changed
def save_all_order(o):
    lst = get_list("topreach:all_orders")
    if not any(int(x.get("no", -1)) == int(o.get("no", -1)) for x in lst):
        lst.append(o)
        save_list("topreach:all_orders", lst)
def save_all_topup(t):
    lst = get_list("topreach:all_topups")
    if not any(int(x.get("no", -1)) == int(t.get("no", -1)) for x in lst):
        lst.append(t)
        save_list("topreach:all_topups", lst)
def update_all_order(no, status):
    lst = get_list("topreach:all_orders")
    for x in lst:
        if int(x.get("no", -1)) == int(no):
            x["status"] = status
    save_list("topreach:all_orders", lst)
def update_all_topup(no, status):
    lst = get_list("topreach:all_topups")
    for x in lst:
        if int(x.get("no", -1)) == int(no):
            x["status"] = status
    save_list("topreach:all_topups", lst)
def fmt_full_order(x):
    return f"📦 <b>طلب #{x.get('no')}</b>\n🛒 {esc(x.get('name'))}\n🔗 {esc(x.get('link'))}\n📊 الكمية: {esc(x.get('qty'))}\n💰 سعر العميل: {esc(x.get('total'))} ج\n💸 تكلفة المورد: {esc(x.get('actual_cost', x.get('supplier_cost', 0)))} ج\n🧾 رقم طلب المورد: {esc(x.get('supplier_order_id', '—'))}\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n📌 الحالة: {esc(x.get('status'))}\n📈 الربح المحقق: {esc(x.get('profit', 'لم يُحسب بعد'))} ج"
def fmt_full_topup(x):
    return f"💳 <b>شحن #{x.get('no')}</b>\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} ج\n💳 الطريقة: {esc(x.get('method'))}\n🔑 إثبات: {esc(x.get('proof'))}\n📌 الحالة: {esc(x.get('status'))}"
def tg(m, d):
    try: requests.post(f"{API}/{m}", json=d, timeout=10)
    except: pass
BOTTOM_KB = {"keyboard": [[{"text": "🏠 القائمة"}, {"text": "🚀 خدمات التزويد"}, {"text": "📋 طلباتي"}], [{"text": "💰 شحن رصيد"}, {"text": "👤 حسابي"}], [{"text": "🆘 الدعم"}]], "resize_keyboard": True, "is_persistent": True}
BOTTOM_TEXTS = {"🏠 القائمة", "القائمة", "🚀 خدمات التزويد", "خدمات التزويد", "📋 طلباتي", "طلباتي", "💰 شحن رصيد", "شحن رصيد", "👤 حسابي", "حسابي", "🆘 الدعم", "الدعم"}
def send(cid, text, kb=None, bottom=False):
    d = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if kb: d["reply_markup"] = {"inline_keyboard": kb}
    if bottom: d["reply_markup"] = BOTTOM_KB
    tg("sendMessage", d)
def edit(cid, mid, text, kb=None):
    d = {"chat_id": cid, "message_id": mid, "text": text, "parse_mode": "HTML"}
    if kb: d["reply_markup"] = {"inline_keyboard": kb}
    tg("editMessageText", d)
def service_card(s): return f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(s['name'])}</b>\n━━━━━━━━━━━━━━\n\n📱 <b>المنصة:</b> {esc(s['platform'])}\n📂 <b>القسم:</b> {esc(s.get('sub', ''))}\n💰 <b>السعر لكل 1000:</b> {esc(s['price'])} ج\n📊 <b>الحد:</b> من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}\n\n📝 <b>الوصف:</b>\n{esc(s.get('desc', ''))}\n\n⚠ تأكد من اللينك قبل الطلب، والاستلام عن طريق الدعم {SUPPORT}"
def plats_kb(prefix="plat:"):
    kb = []; row = []
    for p in [x for x in get_all_plats() if x not in get_hidden()]:
        cnt = len([x for x in get_services() if x["platform"] == p and not x.get("hidden") and not is_sub_hidden(p, x.get("sub", ""))])
        row.append({"text": f"{plat_emoji(p)} {p} ({cnt})", "callback_data": f"{prefix}{p}"})
        if len(row) == 2: kb.append(row); row = []
    if row: kb.append(row)
    return kb
@app.route("/", methods=["GET", "POST"])
@app.route("/webhook", methods=["GET", "POST"])
@app.route("/api/index", methods=["GET", "POST"])
def webhook():
    if request.method == "GET": return jsonify({"ok": True})
    if WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(got, WEBHOOK_SECRET): return jsonify({"ok": False}), 403
    upd = request.get_json(force=True, silent=True) or {}
    try: handle(upd)
    except:
        try:
            if "message" in upd: send(upd["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
            if "callback_query" in upd: send(upd["callback_query"]["message"]["chat"]["id"], "حصلت مشكلة، جرب تاني")
        except: pass
    return jsonify({"ok": True})
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    if request.method == "GET": return jsonify({"ok": True})
    return webhook()
def handle(upd):
    ensure_numbers()
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data", ""); cid = q["message"]["chat"]["id"]; mid = q["message"]["message_id"]
        if not check_rate(uid): return
        tg("answerCallbackQuery", {"callback_query_id": q["id"]})
        handle_cb(uid, cid, mid, data); return
    if "message" in upd:
        m = upd["message"]; uid = str(m["from"]["id"]); cid = m["chat"]["id"]; text = m.get("text", "") or ""
        if not check_rate(uid): return
        if text.startswith("/start"):
            clear_state(uid); send(cid, "👋 أهلاً بيك في <b>TopReach</b>", bottom=True)
        elif text.startswith("/wipe"):
            if is_admin(uid): wipe_all(); send(cid, "✅ اتمسح كل حاجة.")
            else: send(cid, "❌ انت مش أدمن.")
        elif text.startswith("/reset"):
            if is_admin(uid): wipe_all(); send(cid, "✅ اتمسحت كل الخدمات.")
            else: send(cid, "❌ انت مش أدمن.")
        elif text.startswith("/admin"):
            clear_state(uid)
            if can_admin(uid): admin_panel(cid)
            else: send(cid, "❌ انت مش أدمن.")
        else: handle_text(uid, cid, text)
def admin_panel(cid):
    clear_state(cid)
    po = get_list("topreach:pending_orders"); pt = get_list("topreach:pending_topup")
    uid = str(cid)
    kb = []
    if has_perm(uid, "products"): kb.append([{"text": "📦 إدارة المنتجات", "callback_data": "admin_products"}])
    if has_perm(uid, "topup"): kb.append([{"text": f"💰 شحن معلق ({len(pt)})", "callback_data": "admin_topup"}])
    if has_perm(uid, "products"): kb.append([{"text": "➕ إضافة خدمة", "callback_data": "admin_add"}])
    if has_perm(uid, "search"): kb.append([{"text": "🔍 بحث ب ID مستخدم", "callback_data": "admin_search"}])
    if has_perm(uid, "search"): kb.append([{"text": "🔍 بحث برقم الطلب", "callback_data": "admin_search_order"}])
    if has_perm(uid, "users"): kb.append([{"text": "👥 المستخدمين", "callback_data": "admin_users"}])
    if has_perm(uid, "cats"): kb.append([{"text": "📂 إدارة المنصات", "callback_data": "admin_cats"}])
    if has_perm(uid, "orders"): kb.append([{"text": f"📦 إدارة الطلبات ({len(po)})", "callback_data": "admin_orders"}])
    if is_admin(uid): kb.append([{"text": "📊 الأرباح والتقارير", "callback_data": "admin_profit"}])
    if is_admin(uid):
        kb.append([{"text": "👥 المشرفين", "callback_data": "admin_mods"}])
        kb.append([{"text": "🧹 تنظيف", "callback_data": "admin_cleanup"}])
        kb.append([{"text": "🗑 مسح كل حاجة", "callback_data": "admin_wipe"}])
    send(cid, f"🛠 <b>لوحة الأدمن - TopReach</b>\n\n📦 طلبات معلقة: {len(po)}\n⏳ شحن معلق: {len(pt)}\n📦 إجمالي الخدمات: {len(get_services())}", kb)
def mods_kb():
    kb = []
    mods = get_mods()
    for mid, m in mods.items():
        perms = ",".join([p for p,_ in MOD_PERMS if p in m.get("perms", [])])
        kb.append([{"text": f"👤 {mid} - {perms}", "callback_data": f"mod_view:{mid}"}])
    kb.append([{"text": "➕ إضافة مشرف", "callback_data": "mod_add"}])
    kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
    return kb
def handle_cb(uid, cid, mid, data):
    adm = ("admin_", "cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "ao_ok:", "ao_no:", "mplat:", "mserv:", "mdel:", "medit_", "at_ok:", "at_no:", "del:", "sub_toggle:", "svc_toggle:", "mod_", "admin_mods", "ao_view:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "admin_profit")
    if data.startswith(adm):
        if data.startswith(("mod_", "admin_mods", "admin_wipe", "admin_cleanup", "admin_profit")) and not is_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
        if data.startswith(("ao_ok:", "ao_no:", "ao_view:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "admin_orders")) and not has_perm(uid, "orders"):
            edit(cid, mid, "❌ ماعندكش صلاحية الطلبات."); return
        if data.startswith(("at_ok:", "at_no:", "admin_topup")) and not has_perm(uid, "topup"):
            edit(cid, mid, "❌ ماعندكش صلاحية الشحن."); return
        if data.startswith(("admin_products", "mplat:", "mserv:", "mdel:", "medit_", "sub_toggle:", "svc_toggle:", "admin_add")) and not has_perm(uid, "products"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنتجات."); return
        if data.startswith(("cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "admin_cats")) and not has_perm(uid, "cats"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنصات."); return
        if data.startswith(("admin_users",)) and not has_perm(uid, "users"):
            edit(cid, mid, "❌ ماعندكش صلاحية المستخدمين."); return
        if data.startswith(("admin_search", "admin_search_order")) and not has_perm(uid, "search"):
            edit(cid, mid, "❌ ماعندكش صلاحية البحث."); return
        if data == "admin_back" and not can_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
    if data == "admin_mods":
        edit(cid, mid, f"👥 <b>المشرفين: {len(get_mods())}</b>\n\nالأدمن فقط يقدر يضيف ويحذف مشرفين.", mods_kb()); return
    if data == "mod_add":
        save_state(uid, {"step": "mod_add_id"}); edit(cid, mid, "👥 ابعت ID المشرف الجديد:\n(جيبه من @userinfobot)"); return
    if data.startswith("mod_view:"):
        mid2 = data[9:]; m = get_mods().get(mid2)
        if not m: edit(cid, mid, "المشرف مش موجود."); return
        txt = f"👤 <b>مشرف {esc(mid2)}</b>\n\nالصلاحيات:\n"
        for p, label in MOD_PERMS:
            txt += f"{'✅' if p in m.get('perms', []) else '❌'} {label}\n"
        edit(cid, mid, txt, [[{"text": "🗑 حذف المشرف", "callback_data": f"mod_del:{mid2}"}], [{"text": "⬅ المشرفين", "callback_data": "admin_mods"}]]); return
    if data.startswith("mod_del:"):
        mid2 = data[8:]; mods = get_mods()
        if mid2 in mods: del mods[mid2]; save_mods(mods)
        edit(cid, mid, f"✅ اتحذف المشرف {esc(mid2)}", mods_kb()); return
    if data.startswith("mod_perm:"):
        st = get_state(uid); perms = st.get("perms", [])
        pp = data[9:]
        if pp in perms: perms.remove(pp)
        else: perms.append(pp)
        st["perms"] = perms; save_state(uid, st)
        kb = []
        for p, label in MOD_PERMS:
            kb.append([{"text": f"{'✅' if p in perms else '❌'} {label}", "callback_data": f"mod_perm:{p}"}])
        kb.append([{"text": "✅ حفظ المشرف", "callback_data": "mod_save"}])
        kb.append([{"text": "❌ إلغاء", "callback_data": "admin_mods"}])
        edit(cid, mid, f"👥 اختار صلاحيات المشرف {esc(st.get('mod_id'))}:\nدوس على الصلاحية عشان تفعلها أو تلغيها، وبعدين دوس حفظ.", kb); return
    if data == "mod_save":
        st = get_state(uid); mid2 = st.get("mod_id"); perms = st.get("perms", ["orders", "topup"])
        if not mid2: edit(cid, mid, "حصلت مشكلة، ابدأ من جديد."); return
        mods = get_mods(); mods[str(mid2)] = {"perms": perms}; save_mods(mods); clear_state(uid)
        edit(cid, mid, f"✅ اتضاف المشرف {esc(mid2)}", mods_kb()); return
    if data == "admin_wipe": wipe_all(); edit(cid, mid, "✅ اتمسح كل حاجة.")
    elif data == "admin_cleanup":
        seen = set(); out = []
        for s in get_services():
            s["platform"] = clean_text(s["platform"]); s["sub"] = clean_text(s.get("sub", "")); s["name"] = clean_text(s["name"])
            k = (s["platform"].lower(), s["sub"].lower(), s["name"].lower())
            if k in seen: continue
            seen.add(k); out.append(s)
        save_services(out); edit(cid, mid, f"✅ اتنضف. بقى {len(out)} خدمة.", [[{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}]])
    elif data == "admin_back": clear_state(uid); admin_panel(cid)
    elif data == "admin_search_order": save_state(uid, {"step": "search_order_no"}); edit(cid, mid, "🔍 ابعت رقم الطلب أو رقم الشحن:\nمثال: 5")
    elif data == "admin_cats":
        kb = []
        for p in get_all_plats():
            kb.append([{"text": f"{plat_emoji(p)} {p} {'🙈 مخفي' if p in get_hidden() else '👁 ظاهر'}", "callback_data": f"cat_view:{p}"}])
        kb.append([{"text": "➕ إضافة منصة جديدة", "callback_data": "cat_add_new"}]); kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
        edit(cid, mid, "📂 <b>إدارة المنصات</b>", kb)
    elif data.startswith("cat_view:"):
        p = data[9:]; h = p in get_hidden()
        edit(cid, mid, f"📂 <b>{plat_emoji(p)} {esc(p)}</b>\nالحالة: {'مخفي 🙈' if h else 'ظاهر 👁'}", [[{"text": "✏ تعديل الاسم", "callback_data": f"cat_rename:{p}"}], [{"text": "🎨 تعديل الايموجي", "callback_data": f"cat_emoji:{p}"}], [{"text": "🙈 إخفاء" if not h else "👁 إظهار", "callback_data": f"cat_toggle:{p}"}], [{"text": "🗑 حذف", "callback_data": f"cat_del:{p}"}], [{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
    elif data.startswith("cat_toggle:"):
        p = data[11:]; hid = get_hidden()
        if p in hid: hid.remove(p)
        else: hid.append(p)
        save_hidden(hid); edit(cid, mid, f"✅ تم {'إخفاء' if p in hid else 'إظهار'} {esc(p)}", [[{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
    elif data.startswith("cat_del:"):
        p = data[8:]; save_services([x for x in get_services() if x["platform"] != p])
        cc = get_custom()
        if p in cc: del cc[p]; save_custom(cc)
        hid = get_hidden()
        if p in hid: hid.remove(p); save_hidden(hid)
        dele = get_deleted()
        if p not in dele: dele.append(p); save_deleted(dele)
        edit(cid, mid, f"✅ اتحذفت منصة {esc(p)}", [[{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
    elif data.startswith("cat_rename:"): save_state(uid, {"step": "cat_rename", "old": data[11:]}); edit(cid, mid, "✏ ابعت الاسم الجديد للمنصة:")
    elif data.startswith("cat_emoji:"): save_state(uid, {"step": "cat_emoji_edit", "plat": data[10:]}); edit(cid, mid, "🎨 ابعت الايموجي الجديد:")
    elif data == "cat_add_new": save_state(uid, {"step": "cat_add_name"}); edit(cid, mid, "➕ ابعت اسم المنصة الجديدة بالانجليزي؟ مثال: " + "Tik" + "Tok")
    elif data == "admin_products":
        kb = plats_kb("mplat:"); kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
        if not get_services(): edit(cid, mid, "🛠 <b>مفيش خدمات خالص</b>", kb); return
        edit(cid, mid, "🛠 <b>إدارة المنتجات - اختر المنصة:</b>", kb)
    elif data.startswith("mplat:"):
        pl = data[6:]; servs = [x for x in get_services() if x["platform"] == pl]; subs = get_subs(pl); kb = []
        for sub in subs:
            hid = is_sub_hidden(pl, sub)
            kb.append([{"text": f"📂 {esc(sub)} {'🙈 مخفي' if hid else '👁 ظاهر'} - اضغط للإخفاء/إظهار", "callback_data": f"sub_toggle:{pl}|{sub}"}])
        for s in servs: kb.append([{"text": f"{plat_emoji(pl)} {esc(s['name'])} - {esc(s['price'])} ج {'🙈 مخفي' if s.get('hidden') else ''}", "callback_data": f"mserv:{s['id']}"}])
        kb.append([{"text": "⬅ المنصات", "callback_data": "admin_products"}]); edit(cid, mid, f"📂 <b>{esc(pl)}</b> - {len(servs)} خدمة\n\nالأقسام فوق: دوس على القسم عشان تخفيه أو تظهره", kb)
    elif data.startswith("sub_toggle:"):
        rest = data[11:]; pl, sub = rest.split("|", 1); now_hidden = toggle_sub_hidden(pl, sub)
        edit(cid, mid, f"✅ تم {'إخفاء' if now_hidden else 'إظهار'} قسم {esc(sub)} في {esc(pl)}", [[{"text": "⬅ رجوع للمنصة", "callback_data": f"mplat:{pl}"}]])
    elif data.startswith("mserv:"):
        sid = data[6:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s: edit(cid, mid, "الخدمة مش موجودة."); return
        hid_txt = "🙈 مخفي" if s.get("hidden") else "👁 ظاهر"
        edit(cid, mid, service_card(s) + f"\n💸 <b>تكلفة المورد لكل 1000:</b> {esc(s.get('cost', 0))} ج\n\n📌 الحالة: {hid_txt}", [[{"text": "👁 إظهار" if s.get("hidden") else "🙈 إخفاء", "callback_data": f"svc_toggle:{sid}"}], [{"text": "🗑 حذف", "callback_data": f"mdel:{sid}"}], [{"text": "💰 سعر البيع", "callback_data": f"medit_price:{sid}"}, {"text": "💸 تكلفة المورد", "callback_data": f"medit_cost:{sid}"}, {"text": "📝 الوصف", "callback_data": f"medit_desc:{sid}"}], [{"text": "⬅ رجوع", "callback_data": f"mplat:{s['platform']}"}]])
    elif data.startswith("svc_toggle:"):
        sid = data[11:]; now_hidden = toggle_svc_hidden(sid)
        s = next((x for x in get_services() if str(x.get("id")) == str(sid)), None)
        if not s: edit(cid, mid, "الخدمة مش موجودة."); return
        edit(cid, mid, f"✅ تم {'إخفاء' if now_hidden else 'إظهار'} الخدمة: {esc(s['name'])}", [[{"text": "⬅ رجوع للخدمة", "callback_data": f"mserv:{sid}"}]])
    elif data.startswith("mdel:"): save_services([x for x in get_services() if x["id"] != data[5:]]); edit(cid, mid, "✅ اتحذفت.")
    elif data.startswith("medit_price:"): save_state(uid, {"step": "edit_price", "sid": data[12:]}); edit(cid, mid, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_cost:"): save_state(uid, {"step": "edit_cost", "sid": data[11:]}); edit(cid, mid, "💸 ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو غير محددة):")
    elif data.startswith("medit_desc:"): save_state(uid, {"step": "edit_desc", "sid": data[11:]}); edit(cid, mid, "ابعت الوصف الجديد:")
    elif data == "admin_orders":
        lst = get_list("topreach:all_orders")
        if not lst: edit(cid, mid, "مفيش طلبات مسجلة."); return
        kb = []
        for x in lst[-20:][::-1]:
            kb.append([{"text": f"#{x.get('no')} | {str(x.get('name',''))[:18]} | {x.get('status','pending')}", "callback_data": f"ao_view:{x.get('no')}"}])
        kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
        edit(cid, mid, f"📦 <b>سجل الطلبات: {len(lst)}</b>\nاختر طلبًا لإدارته:", kb)
    elif data.startswith("ao_view:"):
        no = data[8:]; x = next((z for z in get_list("topreach:all_orders") if str(z.get('no')) == no), None)
        if not x: edit(cid, mid, "الطلب غير موجود."); return
        kb = []
        if x.get("status") in ("pending", "waiting_supplier"):
            kb.append([{"text":"📨 تم إرسال الطلب للمورد / قيد التنفيذ", "callback_data":f"ao_proc:{no}"}])
            kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
        elif x.get("status") == "processing":
            kb.append([{"text":"🧾 تسجيل رقم طلب المورد", "callback_data":f"ao_supplierid:{no}"}])
            kb.append([{"text":"✅ اكتمل التنفيذ وتسجيل التكلفة", "callback_data":f"ao_done:{no}"}])
            kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
        kb.append([{"text":"⬅ سجل الطلبات", "callback_data":"admin_orders"}])
        edit(cid, mid, fmt_full_order(x), kb)
    elif data.startswith("ao_proc:"):
        no=data[8:]; orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get('no'))==no),None)
        if not x or x.get("status") not in ("pending", "waiting_supplier"):
            edit(cid,mid,"لا يمكن تغيير حالة الطلب."); return
        x["status"]="processing"; x["sent_to_supplier_at"]=int(time.time()); save_list("topreach:all_orders",orders)
        pend=get_list("topreach:pending_orders")
        for po in pend:
            if str(po.get("no"))==no: po["status"]="processing"
        save_list("topreach:pending_orders",pend)
        send(str(x["uid"]),f"📨 تم تجهيز طلبك #{no} وإرساله للتنفيذ اليدوي. سنحدثك عند اكتماله.")
        edit(cid,mid,"✅ تم تحديث الطلب إلى قيد التنفيذ.",[[{"text":"⬅ الطلب", "callback_data":f"ao_view:{no}"}]])
    elif data.startswith("ao_supplierid:"):
        no=data[14:]; x=next((z for z in get_list("topreach:all_orders") if str(z.get("no"))==no),None)
        if not x or x.get("status") != "processing": edit(cid,mid,"الطلب ليس قيد التنفيذ."); return
        save_state(uid,{"step":"order_supplier_id","order_no":no}); edit(cid,mid,f"🧾 ابعت رقم الطلب الذي أعطاه لك المورد للطلب #{no}.")
    elif data.startswith("ao_done:"):
        no=data[8:]; x=next((z for z in get_list("topreach:all_orders") if str(z.get('no'))==no),None)
        if not x or x.get("status") != "processing": edit(cid,mid,"الطلب ليس قيد التنفيذ."); return
        save_state(uid,{"step":"order_actual_cost","order_no":no}); edit(cid,mid,f"💸 ابعت التكلفة الفعلية التي دفعتها للمورد للطلب #{no} بالجنيه.\nاكتب 0 إذا لم تدفع تكلفة.")
    elif data.startswith("ao_refund:"):
        no=data[10:]; orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get('no'))==no),None)
        if not x or x.get("status") in ("completed", "refunded"):
            edit(cid,mid,"الطلب غير قابل للاسترداد أو تمت معالجته."); return
        u=get_user(str(x["uid"])); amount=float(x.get("total",0)); held=float(u.get("held",0))
        u["held"]=max(0,held-amount); u["topup"]=float(u.get("topup",0))+amount; save_user(u)
        x["status"]="refunded"; x["profit"]=0; x["refunded_at"]=int(time.time()); save_list("topreach:all_orders",orders)
        pend=get_list("topreach:pending_orders"); pend=[z for z in pend if str(z.get('no'))!=no]; save_list("topreach:pending_orders",pend)
        send(str(x["uid"]),f"↩️ تم إلغاء طلبك #{no} وإرجاع {amount:.2f} جنيه إلى رصيدك.")
        edit(cid,mid,"✅ تم الإلغاء وإرجاع الرصيد.",[[{"text":"⬅ سجل الطلبات", "callback_data":"admin_orders"}]])
    elif data == "admin_profit":
        orders=get_list("topreach:all_orders")
        done=[x for x in orders if x.get("status")=="completed"]
        sales=sum(float(x.get("total",0)) for x in done); costs=sum(float(x.get("actual_cost",0)) for x in done); profit=sum(float(x.get("profit",0)) for x in done)
        reserved=sum(float(x.get("total",0)) for x in orders if x.get("status") in ("pending","waiting_supplier","processing"))
        refunded=sum(float(x.get("total",0)) for x in orders if x.get("status")=="refunded")
        edit(cid,mid,f"📊 <b>تقارير TopReach</b>\n\n✅ الطلبات المكتملة: {len(done)}\n💰 إجمالي المبيعات المكتملة: {sales:.2f} ج\n💸 إجمالي تكاليف الموردين: {costs:.2f} ج\n📈 الربح الإجمالي المحقق: {profit:.2f} ج\n🔒 مبالغ محجوزة لطلبات مفتوحة: {reserved:.2f} ج\n↩️ مبالغ مستردة: {refunded:.2f} ج\n\n⚠️ الأرباح قبل رسوم الدفع والتشغيل.",[[{"text":"⬅ لوحة الأدمن", "callback_data":"admin_back"}]])
    elif data == "admin_topup":
        lst = get_list("topreach:pending_topup")
        if not lst: edit(cid, mid, "مفيش شحن معلق."); return
        kb = []
        for i, x in enumerate(lst): kb.append([{"text": f"✅ {esc(x['amount'])} ج - {esc(x['uid'])} - #{x.get('no')}", "callback_data": f"at_ok:{i}"}, {"text": "❌", "callback_data": f"at_no:{i}"}])
        edit(cid, mid, "⏳ <b>شحن معلق:</b>", kb)
    elif data.startswith("at_ok:"):
        i = int(data[6:]); lst = get_list("topreach:pending_topup"); x = lst.pop(i); save_list("topreach:pending_topup", lst); update_all_topup(x.get("no"), "done"); u = get_user(str(x["uid"])); u["topup"] += x["amount"]; save_user(u); send(str(x["uid"]), f"✅ تم شحن {esc(x['amount'])} ج - طلب #{x.get('no')}"); edit(cid, mid, f"✅ تم الشحن #{x.get('no')}.")
    elif data.startswith("at_no:"):
        i = int(data[6:]); lst = get_list("topreach:pending_topup"); x = lst.pop(i); save_list("topreach:pending_topup", lst); update_all_topup(x.get("no"), "rejected"); edit(cid, mid, f"❌ تم الرفض #{x.get('no')}.")
    elif data == "admin_search": save_state(uid, {"step": "search_user"}); edit(cid, mid, "🔍 ابعت ID المستخدم:")
    elif data == "admin_users":
        users = db_get("topreach:users", [])
        txt = f"👥 <b>المستخدمين: {len(users)}</b>\n\n"
        for u2 in users[:20]:
            uu = get_user(u2); txt += f"🆔 {esc(u2)} | 💰 {esc(uu['topup'])} ج\n"
        edit(cid, mid, txt, [[{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}]])
    elif data == "admin_add": save_state(uid, {"step": "add_name"}); edit(cid, mid, "➕ ابعت اسم الخدمة:")
    elif data in ("menu_services", "menu_shop"):
        kb = plats_kb()
        if not kb: edit(cid, mid, "🛒 <b>المتجر فاضي</b>"); return
        edit(cid, mid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("plat:"):
        pl = data[5:]; subs = [s for s in get_subs(pl) if not is_sub_hidden(pl, s)]; kb = []
        for sub in subs:
            cnt = len([x for x in get_services() if x["platform"] == pl and x.get("sub") == sub and not x.get("hidden")])
            if cnt == 0: continue
            kb.append([{"text": f"📂 {esc(sub)} ({cnt})", "callback_data": f"sub:{pl}|{sub}"}])
        kb.append([{"text": "⬅ المنصات", "callback_data": "menu_services"}])
        if not kb or len(kb) == 1: edit(cid, mid, "مفيش أقسام في المنصة دي."); return
        edit(cid, mid, f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>", kb)
    elif data.startswith("sub:"):
        pl, sub = data[4:].split("|", 1)
        if is_sub_hidden(pl, sub): edit(cid, mid, "القسم ده مخفي."); return
        servs = [x for x in get_services() if x["platform"] == pl and x.get("sub") == sub and not x.get("hidden")]; kb = []
        for s in servs: kb.append([{"text": f"{plat_emoji(pl)} {esc(s['name'])} - {esc(s['price'])} ج / 1000", "callback_data": f"serv:{s['id']}"}])
        kb.append([{"text": "⬅ الأقسام", "callback_data": f"plat:{pl}"}]); edit(cid, mid, f"📂 <b>{esc(pl)} - {esc(sub)}</b>", kb)
    elif data.startswith("serv:"):
        sid = data[5:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s or s.get("hidden") or is_sub_hidden(s["platform"], s.get("sub", "")): return
        edit(cid, mid, service_card(s), [[{"text": "🛒 اطلب الآن", "callback_data": f"buy:{sid}"}], [{"text": "⬅ رجوع", "callback_data": f"sub:{s['platform']}|{s.get('sub', '')}"}]])
    elif data.startswith("buy:"):
        sid = data[4:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s or s.get("hidden"): return
        save_state(uid, {"step": "order_link", "sid": sid}); edit(cid, mid, f"🛒 <b>{esc(s['name'])}</b>\n\nابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username")
    elif data == "menu_topup": edit(cid, mid, "💰 <b>شحن رصيد</b>", [[{"text": "🟣 فودافون كاش", "callback_data": "topup_vod"}, {"text": "🟢 اتصالات كاش", "callback_data": "topup_ets"}]])
    elif data in ("topup_vod", "topup_ets"):
        method = "فودافون كاش" if data == "topup_vod" else "اتصالات كاش"; save_state(uid, {"step": "topup_amount", "method": method}); edit(cid, mid, f"حول على الرقم ده:\n{VOD if data == 'topup_vod' else ETS}\n\nاكتب المبلغ اللي عايز تشحنه بـ {method}:")
    elif data == "confirm_order":
        st = get_state(uid)
        if st.get("step") != "order_confirm": edit(cid, mid, "الطلب انتهى."); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): edit(cid, mid, "الخدمة مش موجودة."); return
        total = round(s["price"] * st["qty"] / 1000, 2); u = get_user(uid); avail = u["topup"]
        if avail < total: edit(cid, mid, f"❌ رصيدك مش كافي.\nالمتاح: {esc(avail)} ج\nالمطلوب: {esc(total)} ج"); return
        u["topup"] -= total; u["held"] = u.get("held", 0) + total; save_user(u)
        no = next_no()
        ord_obj = {"no": no, "uid": uid, "sid": st["sid"], "name": s["name"], "link": st["link"], "qty": st["qty"], "total": total, "estimated_cost": round(float(s.get("cost", 0)) * st["qty"] / 1000, 2), "actual_cost": None, "profit": None, "supplier": s.get("supplier", "manual"), "supplier_service_id": s.get("supplier_service_id", ""), "api_enabled": False, "supplier_order_id": "", "status": "pending"}
        lst = get_list("topreach:pending_orders"); lst.append(ord_obj); save_list("topreach:pending_orders", lst)
        save_all_order(dict(ord_obj))
        clear_state(uid); edit(cid, mid, f"⏳ <b>تم استلام طلبك #{no} وهو في انتظار تأكيد الأدمن</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج اتحجزت من رصيدك")
        send(ADMIN_ID, f"📦 <b>طلب تزويد جديد #{no}</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج\n🆔 {esc(uid)}")
    elif data == "cancel_order": clear_state(uid); edit(cid, mid, "❌ اتلغى الطلب.")
def handle_text(uid, cid, text):
    if text.startswith("/") or text in BOTTOM_TEXTS:
        clear_state(uid)
        if text.startswith("/admin"):
            if can_admin(uid): admin_panel(cid)
            else: send(cid, "❌ انت مش أدمن.")
            return
        if text.startswith("/start"): send(cid, "👋 أهلاً بيك في TopReach", bottom=True); return
        if text.startswith("/wipe") or text.startswith("/reset"):
            if is_admin(uid): wipe_all(); send(cid, "✅ اتمسح كل حاجة.")
            else: send(cid, "❌ انت مش أدمن.")
            return
    if text in ("🏠 القائمة", "القائمة", "🚀 خدمات التزويد", "خدمات التزويد"):
        kb = plats_kb()
        if not kb: send(cid, "🛒 <b>المتجر فاضي</b>"); return
        send(cid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("💰 شحن رصيد", "شحن رصيد"): send(cid, "💰 <b>شحن رصيد</b>", [[{"text": "🟣 فودافون كاش", "callback_data": "topup_vod"}, {"text": "🟢 اتصالات كاش", "callback_data": "topup_ets"}]]); return
    if text in ("👤 حسابي", "حسابي"):
        u = get_user(uid); send(cid, f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n💰 <b>رصيدك:</b> {esc(u['topup'])} ج\n\nتقدر تشتري بيه أي خدمة من خدمات التزويد"); return
    if text in ("📋 طلباتي", "طلباتي"):
        u = get_user(uid); po = [x for x in get_list("topreach:pending_orders") if str(x["uid"]) == str(uid)]
        txt = ""
        if po: txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- #{esc(x.get('no'))} {esc(x['name'])} - {esc(x['total'])} ج (محجوز)" for x in po]) + "\n\n"
        if not u["orders"] and not po: txt = "📦 مفيش طلبات."
        elif u["orders"]: txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- #{esc(o.get('no'))} {esc(o['name'])} - {esc(o['total'])} ج" for o in u["orders"]])
        send(cid, txt); return
    if text in ("🆘 الدعم", "الدعم"): send(cid, f"🆘 الدعم: {SUPPORT}"); return
    st = get_state(uid); step = st.get("step")
    if not step: send(cid, "استخدم القائمة بالأسفل.", bottom=True); return
    if step == "mod_add_id":
        if not text.strip().isdigit(): send(cid, "❌ ابعت ID أرقام بس."); return
        if text.strip() == str(ADMIN_ID): send(cid, "❌ ده ID الأدمن نفسه."); return
        st["mod_id"] = text.strip(); st["step"] = "mod_add_perms"; st["perms"] = ["orders", "topup"]; save_state(uid, st)
        kb = []
        for p, label in MOD_PERMS:
            kb.append([{"text": f"{'✅' if p in st['perms'] else '❌'} {label}", "callback_data": f"mod_perm:{p}"}])
        kb.append([{"text": "✅ حفظ المشرف", "callback_data": "mod_save"}])
        kb.append([{"text": "❌ إلغاء", "callback_data": "admin_mods"}])
        send(cid, f"👥 اختار صلاحيات المشرف {esc(st['mod_id'])}:\nدوس على الصلاحية عشان تفعلها أو تلغيها، وبعدين دوس حفظ.", kb); return
    if step == "search_order_no":
        clear_state(uid)
        try: num = int(text.replace("#", "").strip())
        except: send(cid, "اكتب رقم صحيح."); return
        found = None; is_top = False
        for lst in [get_list("topreach:pending_orders"), get_list("topreach:all_orders")]:
            for x in lst:
                if int(x.get("no", -1)) == num:
                    found = x; is_top = False; break
            if found: break
        if not found:
            for lst in [get_list("topreach:pending_topup"), get_list("topreach:all_topups")]:
                for x in lst:
                    if int(x.get("no", -1)) == num:
                        found = x; is_top = True; break
                if found: break
        if not found: send(cid, f"❌ مفيش طلب أو شحن برقم #{num}"); return
        if is_top: send(cid, fmt_full_topup(found))
        else: send(cid, fmt_full_order(found))
        return
    if step == "cat_add_name":
        nn = text.strip()
        if find_plat(nn, True): send(cid, "❌ المنصة دي موجودة اصلا."); return
        dele = get_deleted()
        if nn in dele: dele.remove(nn); save_deleted(dele)
        st["plat_name"] = nn; st["step"] = "cat_add_emoji"; save_state(uid, st); send(cid, "ابعت ايموجي المنصة:"); return
    if step == "cat_add_emoji":
        cc = get_custom(); cc[st.get("plat_name", "منصة")] = text.strip(); save_custom(cc); clear_state(uid); send(cid, f"✅ اتضافت منصة: {esc(text.strip())} {esc(st.get('plat_name'))}"); return
    if step == "cat_rename":
        old = st.get("old"); new = text.strip()
        if new.lower() != old.lower() and find_plat(new, True): send(cid, "❌ المنصة دي موجودة اصلا."); return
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
        clear_state(uid); send(cid, f"✅ اتعدلت من {esc(old)} لـ {esc(new)}"); return
    if step == "cat_emoji_edit":
        cc = get_custom(); cc[st.get("plat")] = text.strip(); save_custom(cc); clear_state(uid); send(cid, f"✅ اتعدل الايموجي لـ {esc(text.strip())}"); return
    if step in ("edit_price", "edit_cost", "edit_desc"):
        sid = st.get("sid"); servs = get_services(); s = next((x for x in servs if x["id"] == sid), None)
        if not s: send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        if step == "edit_price":
            v = valid_amount(text)
            if v is None: send(cid, "اكتب رقم أكبر من صفر"); return
            s["price"] = v
        elif step == "edit_cost":
            try: v=float(text.strip())
            except: send(cid,"اكتب رقم صحيح."); return
            if v < 0: send(cid,"التكلفة لا يمكن أن تكون سالبة."); return
            s["cost"] = v
        else: s["desc"] = text.strip()[:500]
        save_services(servs); clear_state(uid); send(cid, f"✅ اتعدلت: {esc(s['name'])}"); return
    if step == "search_user":
        target = text.strip(); u = get_user(target) if target.isdigit() else None; clear_state(uid)
        if u: send(cid, f"👤 <b>مستخدم {esc(target)}</b>\n💰 رصيده: {esc(u['topup'])} ج")
        else: send(cid, f"مفيش مستخدم {esc(target)}")
        return
    if step == "order_supplier_id":
        no=str(st.get("order_no")); orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x or x.get("status") != "processing": clear_state(uid); send(cid,"الطلب غير موجود أو تمت معالجته."); return
        x["supplier_order_id"]=text.strip()[:100]; save_list("topreach:all_orders",orders); clear_state(uid); send(cid,f"✅ تم حفظ رقم طلب المورد للطلب #{no}."); return
    if step == "order_actual_cost":
        try: actual=float(text.strip())
        except: send(cid,"اكتب تكلفة صحيحة بالجنيه."); return
        if actual < 0: send(cid,"التكلفة لا يمكن أن تكون سالبة."); return
        no=str(st.get("order_no")); orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x or x.get("status") != "processing": clear_state(uid); send(cid,"الطلب غير موجود أو تمت معالجته."); return
        x["actual_cost"]=round(actual,2); x["profit"]=round(float(x.get("total",0))-actual,2); x["status"]="completed"; x["completed_at"]=int(time.time()); save_list("topreach:all_orders",orders)
        pend=get_list("topreach:pending_orders"); pend=[z for z in pend if str(z.get("no"))!=no]; save_list("topreach:pending_orders",pend)
        u=get_user(str(x["uid"])); u["held"]=max(0,float(u.get("held",0))-float(x.get("total",0))); u.setdefault("orders",[]).append({"name":x["name"],"total":x["total"],"status":"completed","no":x.get("no"),"profit":x["profit"]}); save_user(u)
        clear_state(uid); send(str(x["uid"]),f"✅ اكتمل طلبك #{no}. شكرًا لثقتك في TopReach.")
        send(cid,f"✅ اكتمل الطلب #{no}\nالمبيعات: {x['total']} ج\nتكلفة المورد: {actual:.2f} ج\nالربح: {x['profit']:.2f} ج")
        return
    if step == "topup_amount":
        amt = valid_amount(text)
        if amt is None: send(cid, "اكتب مبلغ أكبر من صفر"); return
        st["amount"] = amt; st["step"] = "topup_proof"; save_state(uid, st); num = VOD if st["method"] == "فودافون كاش" else ETS; send(cid, f"حول {esc(amt)} ج على الرقم ده:\n{num}\n\nبعد ما تحول، هتجيلك رسالة فيها رقم العملية، انسخه وابعته هنا:")
    elif step == "topup_proof":
        no = next_no()
        tobj = {"no": no, "uid": uid, "amount": st["amount"], "method": st["method"], "proof": text[:100], "status": "pending"}
        lst = get_list("topreach:pending_topup"); lst.append(tobj); save_list("topreach:pending_topup", lst); save_all_topup(dict(tobj)); clear_state(uid); send(cid, f"⏳ اتبعت للأدمن وفي انتظار التأكيد - شحن #{no}\n\nلو مستعجل تواصل مع الدعم: {SUPPORT}"); send(ADMIN_ID, f"💰 شحن جديد #{no}\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج\nالطريقة: {esc(st['method'])}\nإثبات: {esc(text[:100])}")
    elif step == "order_link":
        if not text.strip().startswith("https://"): send(cid, "❌ ابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username"); return
        st["link"] = text.strip(); st["step"] = "order_qty"; save_state(uid, st)
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        send(cid, f"✅ تمام.\n\nاكتب الكمية (من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}):")
    elif step == "order_qty":
        try: qty = int(float(text.strip()))
        except: send(cid, "اكتب رقم صحيح للكمية"); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        if qty < s.get("min", 1) or qty > s.get("max", 100000): send(cid, f"❌ الكمية لازم تكون من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}"); return
        total = round(s["price"] * qty / 1000, 2); st["qty"] = qty; st["step"] = "order_confirm"; save_state(uid, st)
        send(cid, f"📋 <b>تأكيد الطلب</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 الكمية: {esc(qty)}\n💰 الإجمالي: {esc(total)} ج", [[{"text": "✅ تأكيد", "callback_data": "confirm_order"}, {"text": "❌ إلغاء", "callback_data": "cancel_order"}]])
    elif step == "add_name": st["name"] = text.strip()[:80]; st["step"] = "add_platform"; save_state(uid, st); send(cid, "ابعت اسم المنصة بالانجليزي؟ مثال: " + "Insta" + "gram")
    elif step == "add_platform":
        found = find_plat(text, True)
        if not found: send(cid, "❌ مفيش منصة بالاسم ده. اعمل المنصة الأول من إدارة المنصات، بعدين ارجع ضيف الخدمة."); return
        st["platform"] = found; st["step"] = "add_sub"; save_state(uid, st); send(cid, "ابعت اسم القسم؟ مثال: متابعين / لايكات / مشاهدات")
    elif step == "add_sub": st["sub"] = clean_text(text)[:40]; st["step"] = "add_price"; save_state(uid, st); send(cid, "ابعت السعر لكل 1000:")
    elif step == "add_price":
        v = valid_amount(text)
        if v is None: send(cid, "اكتب رقم أكبر من صفر"); return
        st["price"] = v; st["step"] = "add_min"; save_state(uid, st); send(cid, "ابعت أقل كمية؟ مثال: 100")
    elif step == "add_min":
        v = valid_amount(text)
        if v is None: send(cid, "اكتب رقم أكبر من صفر"); return
        st["min"] = int(v); st["step"] = "add_max"; save_state(uid, st); send(cid, "ابعت أكبر كمية؟ مثال: 100000")
    elif step == "add_max":
        v = valid_amount(text)
        if v is None: send(cid, "اكتب رقم أكبر من صفر"); return
        st["max"] = int(v); st["step"] = "add_desc"; save_state(uid, st); send(cid, "ابعت الوصف:")
    elif step == "add_desc": st["desc"] = text.strip()[:500]; st["step"] = "add_cost"; save_state(uid, st); send(cid, "💸 ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو لسه مش عارف):")
    elif step == "add_cost":
        try: cost=float(text.strip())
        except: send(cid,"اكتب رقم صحيح."); return
        if cost < 0: send(cid,"التكلفة لا يمكن أن تكون سالبة."); return
        servs=get_services(); nid=str(max([int(x.get("id",999)) for x in servs if str(x.get("id","")).isdigit()] + [999])+1); pl=find_plat(st.get("platform", ""), True) or st.get("platform", "Instagram")
        servs.append({"id":nid,"name":st["name"],"platform":pl,"sub":st["sub"],"price":st["price"],"cost":cost,"min":st["min"],"max":st["max"],"desc":st.get("desc",""),"hidden":False,"supplier":"manual","supplier_service_id":"","api_enabled":False}); save_services(servs); clear_state(uid); send(cid,f"✅ اتحفظت الخدمة {esc(st['name'])}\nسعر البيع: {st['price']} ج / 1000\nتكلفة المورد: {cost} ج / 1000\nالمورد: يدوي")
