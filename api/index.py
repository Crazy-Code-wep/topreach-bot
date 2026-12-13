import os, json, requests, html, time
from flask import Flask, request, jsonify
app = Flask(__name__)
BOT = os.environ.get("BOT_TOKEN", "")
ADMIN = os.environ.get("ADMIN_ID", "")
UURL = os.environ.get("UPSTASH_REDIS_REST_URL", "")
UTOK = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
SUP = "@hamedanany"
API = "https://api." + "tele" + "gram" + ".org/bot" + BOT
VOD = "01001399284"
ETS = "01116335907"
MEM = {}
try:
    from upstash_redis import Redis
    redis = Redis(url=UURL, token=UTOK) if UURL and UTOK else None
except:
    redis = None

def esc(s):
    return html.escape(str(s), quote=False) if s is not None else ""
def is_admin(u):
    return str(ADMIN) != "" and str(u) == str(ADMIN)
def load():
    global MEM
    if not MEM:
        MEM = {"users": {}, "cats": [{"name": "انستجرام", "emoji": "📸", "hidden": False}, {"name": "تيك توك", "emoji": "🎵", "hidden": False}, {"name": "فيسبوك", "emoji": "📘", "hidden": False}, {"name": "يوتيوب", "emoji": "▶️", "hidden": False}, {"name": "تليجرام", "emoji": "✈️", "hidden": False}, {"name": "تويتر", "emoji": "𝕏", "hidden": False}, {"name": "كواي", "emoji": "🎬", "hidden": False}, {"name": "ثريدز", "emoji": "🧵", "hidden": False}], "services": [], "orders": [], "topups": [], "counter": 0, "states": {}}
    if redis:
        try:
            d = redis.get("topreach_db")
            if d:
                j = json.loads(d if isinstance(d, str) else d.decode())
                if j:
                    MEM = j
        except:
            pass
    if "counter" not in MEM:
        MEM["counter"] = 0
    # اصلاح الطلبات القديمة اللي رقمها 0
    fixed = False
    for lst in [MEM.get("orders", []), MEM.get("topups", [])]:
        for x in lst:
            if not x.get("no"):
                MEM["counter"] += 1
                x["no"] = MEM["counter"]
                fixed = True
    if fixed:
        save()
    return MEM
def save():
    if redis:
        try:
            redis.set("topreach_db", json.dumps(MEM))
        except:
            pass
def user(uid):
    db = load()
    u = str(uid)
    if u not in db["users"]:
        db["users"][u] = {"balance": 0.0, "held": 0.0}
    return db["users"][u]
def next_no():
    db = load()
    db["counter"] = int(db.get("counter", 0)) + 1
    if db["counter"] <= 0:
        db["counter"] = 1
    save()
    return db["counter"]
def send(cid, txt, kb=None, ikb=None):
    try:
        p = {"chat_id": cid, "text": txt, "parse_mode": "HTML"}
        if kb:
            p["reply_markup"] = {"keyboard": kb, "resize_keyboard": True}
        if ikb:
            p["reply_markup"] = {"inline_keyboard": ikb}
        requests.post(API + "/sendMessage", json=p, timeout=10)
    except:
        pass
def main_kb():
    return [[{"text": "📋 طلباتي"}, {"text": "🚀 خدمات التزويد"}, {"text": "🏠 القائمة"}], [{"text": "💰 شحن رصيد"}, {"text": "👤 حسابي"}], [{"text": "🆘 الدعم"}]]
def admin_kb():
    return [[{"text": "📦 الطلبات المعلقة"}, {"text": "💰 شحنات معلقة"}], [{"text": "🔍 بحث برقم الطلب"}, {"text": "➕ إضافة خدمة"}], [{"text": "🗂️ إدارة الخدمات"}, {"text": "🗂️ إدارة المنصات"}], [{"text": "👥 البحث بالمستخدم"}, {"text": "🏠 القائمة"}]]
def fmt_order(o):
    return f"📦 <b>طلب #{o.get('no')}</b>\n🛒 {esc(o.get('name'))}\n📂 {esc(o.get('platform'))} - {esc(o.get('sub'))}\n🔗 {esc(o.get('link'))}\n📊 الكمية: {esc(o.get('qty'))}\n💰 السعر: {esc(o.get('price'))} ج\n🆔 العميل: <code>{o.get('uid')}</code>\n📌 الحالة: {esc(o.get('status'))}\n🕐 التاريخ: {esc(o.get('date'))}"
def fmt_topup(t):
    return f"💳 <b>شحن #{t.get('no')}</b>\n🆔 العميل: <code>{t.get('uid')}</code>\n💳 الطريقة: {esc(t.get('method'))}\n💰 المبلغ: {esc(t.get('amount'))} ج\n🔑 كود التحويل: <code>{esc(t.get('code'))}</code>\n📌 الحالة: {esc(t.get('status'))}\n🕐 التاريخ: {esc(t.get('date'))}"
def clear_state(uid):
    db = load()
    db["states"].pop(str(uid), None)
    save()
def set_state(uid, d):
    db = load()
    db["states"][str(uid)] = d
    save()
def get_state(uid):
    return load()["states"].get(str(uid))
def norm(s):
    s = str(s).strip().lower().replace(" ", "").replace("_", "")
    m = {"tiktok": "تيك توك", "تيكتوك": "تيك توك", "instagram": "انستجرام", "انستجرام": "انستجرام", "facebook": "فيسبوك", "فيسبوك": "فيسبوك", "youtube": "يوتيوب", "يوتيوب": "يوتيوب", "telegram": "تليجرام", "تليجرام": "تليجرام", "twitter": "تويتر", "تويتر": "تويتر", "x": "تويتر", "kwai": "كواي", "كواي": "كواي", "threads": "ثريدز", "ثريدز": "ثريدز"}
    return m.get(s, str(s).strip())

def handle_msg(m):
    cid = m["chat"]["id"]
    uid = m["from"]["id"]
    txt = str(m.get("text", "") or "").strip()
    if not txt:
        return
    if txt in ["/start", "🏠 القائمة"]:
        clear_state(uid)
        send(cid, "أهلاً بيك في <b>TopReach</b> 🚀\nاختار من القائمة:", kb=main_kb())
        return
    if txt == "/admin":
        clear_state(uid)
        if is_admin(uid):
            send(cid, "🛡️ <b>لوحة الأدمن</b>", kb=admin_kb())
        else:
            send(cid, "مش مسموح ليك.", kb=main_kb())
        return
    st = get_state(uid)
    if st and st.get("step") == "admin_search" and is_admin(uid):
        clear_state(uid)
        try:
            num = int(txt.replace("#", "").strip())
        except:
            send(cid, "اكتب رقم صحيح.", kb=admin_kb())
            return
        db = load()
        o = next((x for x in db["orders"] if int(x.get("no", -1)) == num), None)
        t = next((x for x in db["topups"] if int(x.get("no", -1)) == num), None)
        if o:
            send(cid, fmt_order(o), kb=admin_kb())
        elif t:
            send(cid, fmt_topup(t), kb=admin_kb())
        else:
            send(cid, f"❌ مفيش طلب أو شحنة برقم #{num}", kb=admin_kb())
        return
    if st and st.get("step") == "admin_search_user" and is_admin(uid):
        clear_state(uid)
        db = load()
        oo = [x for x in db["orders"] if str(x.get("uid")) == txt.strip()]
        tt = [x for x in db["topups"] if str(x.get("uid")) == txt.strip()]
        s = f"👤 طلبات {txt.strip()}:\n"
        for x in oo[-10:]:
            s += f"\n📦 #{x.get('no')} - {x.get('name')} - {x.get('status')}"
        for x in tt[-10:]:
            s += f"\n💳 #{x.get('no')} - {x.get('amount')}ج - {x.get('status')}"
        send(cid, s, kb=admin_kb())
        return
    if st and st.get("step") == "add_cat" and is_admin(uid):
        clear_state(uid)
        db = load()
        db["cats"].append({"name": txt, "emoji": "📂", "hidden": False})
        save()
        send(cid, f"✅ اتضافت منصة {txt}", kb=admin_kb())
        return
    if st and st.get("step") in ["add_svc_plat", "add_svc_sub", "add_svc_name", "add_svc_price", "add_svc_minmax", "add_svc_desc"] and is_admin(uid):
        db = load()
        if st["step"] == "add_svc_plat":
            st["platform"] = norm(txt)
            st["step"] = "add_svc_sub"
            set_state(uid, st)
            send(cid, "اكتب القسم (متابعين / لايكات / مشاهدات / تعليقات):", kb=admin_kb())
            return
        if st["step"] == "add_svc_sub":
            st["sub"] = txt
            st["step"] = "add_svc_name"
            set_state(uid, st)
            send(cid, "اكتب اسم الخدمة:", kb=admin_kb())
            return
        if st["step"] == "add_svc_name":
            st["name"] = txt
            st["step"] = "add_svc_price"
            set_state(uid, st)
            send(cid, "اكتب سعر الـ 1000:", kb=admin_kb())
            return
        if st["step"] == "add_svc_price":
            try:
                st["price"] = float(txt)
            except:
                send(cid, "اكتب رقم صحيح.", kb=admin_kb())
                return
            st["step"] = "add_svc_minmax"
            set_state(uid, st)
            send(cid, "اكتب أقل وأعلى كمية كدا: 100 10000", kb=admin_kb())
            return
        if st["step"] == "add_svc_minmax":
            try:
                a, b = txt.replace(",", " ").split()
                st["min"] = int(a)
                st["max"] = int(b)
            except:
                send(cid, "اكتب كدا: 100 10000", kb=admin_kb())
                return
            st["step"] = "add_svc_desc"
            set_state(uid, st)
            send(cid, "اكتب وصف الخدمة:", kb=admin_kb())
            return
        if st["step"] == "add_svc_desc":
            nid = max([x["id"] for x in db["services"]], default=0) + 1
            db["services"].append({"id": nid, "platform": st["platform"], "sub": st["sub"], "name": st["name"], "price": st["price"], "min": st["min"], "max": st["max"], "desc": txt})
            save()
            clear_state(uid)
            send(cid, f"✅ اتضافت الخدمة #{nid}", kb=admin_kb())
            return
    if st and st.get("step") in ["ord_link", "ord_qty"]:
        db = load()
        if st["step"] == "ord_link":
            if not (txt.startswith("http") or txt.startswith("www.")):
                send(cid, "❌ ابعت لينك صحيح يبدأ بـ https://", kb=main_kb())
                return
            st["link"] = txt
            st["step"] = "ord_qty"
            set_state(uid, st)
            svc = next((x for x in db["services"] if x["id"] == st["svc"]), None)
            send(cid, f"اكتب الكمية (من {svc['min']} لـ {svc['max']}):", kb=main_kb())
            return
        if st["step"] == "ord_qty":
            try:
                q = int(txt)
            except:
                send(cid, "اكتب رقم صحيح.", kb=main_kb())
                return
            svc = next((x for x in db["services"] if x["id"] == st["svc"]), None)
            if q < svc["min"] or q > svc["max"]:
                send(cid, f"الكمية لازم من {svc['min']} لـ {svc['max']}", kb=main_kb())
                return
            price = round(svc["price"] * q / 1000, 2)
            u = user(uid)
            if u["balance"] < price:
                clear_state(uid)
                send(cid, f"❌ رصيدك مش كافي. محتاج {price} ج", kb=main_kb())
                return
            st["qty"] = q
            st["price"] = price
            st["step"] = "ord_confirm"
            set_state(uid, st)
            send(cid, f"📦 <b>تأكيد الطلب</b>\n🛒 {esc(svc['name'])}\n🔗 {esc(st['link'])}\n📊 الكمية: {q}\n💰 السعر: {price} ج", ikb=[[{"text": "✅ تأكيد", "callback_data": f"ord_do:{svc['id']}"}, {"text": "❌ إلغاء", "callback_data": "cancel"}]])
            return
    if st and st.get("step") in ["top_method", "top_amount", "top_code"]:
        if st["step"] == "top_method":
            if "فودافون" in txt or "010" in txt:
                mm = "فودافون كاش"
            elif "اتصالات" in txt or "011" in txt:
                mm = "اتصالات كاش"
            else:
                send(cid, "اختار فودافون كاش أو اتصالات كاش", kb=main_kb())
                return
            num = VOD if mm == "فودافون كاش" else ETS
            st["method"] = mm
            st["step"] = "top_amount"
            set_state(uid, st)
            send(cid, f"حول على الرقم ده:\n<code>{num}</code>\n\nاكتب المبلغ:", kb=main_kb())
            return
        if st["step"] == "top_amount":
            try:
                amt = float(txt)
            except:
                send(cid, "اكتب مبلغ صحيح.", kb=main_kb())
                return
            st["amount"] = amt
            st["step"] = "top_code"
            set_state(uid, st)
            send(cid, "اكتب كود التحويل:", kb=main_kb())
            return
        if st["step"] == "top_code":
            db = load()
            no = next_no()
            t = {"no": no, "uid": str(uid), "method": st["method"], "amount": st["amount"], "code": txt, "status": "pending", "date": time.strftime("%Y-%m-%d %H:%M")}
            db["topups"].append(t)
            save()
            clear_state(uid)
            send(cid, f"✅ تم استلام طلب الشحن <b>#{no}</b>\n💰 المبلغ: {st['amount']} ج\nتم إرساله للأدمن في انتظار التأكيد، ولو مستعجل كلم الدعم: {SUP}", kb=main_kb())
            if ADMIN:
                send(ADMIN, fmt_topup(t), ikb=[[{"text": "✅ تأكيد", "callback_data": f"top_ok:{no}"}, {"text": "❌ رفض", "callback_data": f"top_no:{no}"}]])
            return
    if txt == "📋 طلباتي":
        clear_state(uid)
        db = load()
        oo = [x for x in db["orders"] if str(x.get("uid")) == str(uid)][-10:]
        if not oo:
            send(cid, "لسه معملتش أي طلب.", kb=main_kb())
            return
        s = "📋 <b>طلباتي:</b>\n"
        for x in oo:
            s += f"\n📦 #{x.get('no')} - {x.get('name')} - {x.get('status')}"
        send(cid, s, kb=main_kb())
        return
    if txt == "🚀 خدمات التزويد":
        clear_state(uid)
        db = load()
        vis = [c for c in db["cats"] if not c.get("hidden")]
        rows = []
        for i in range(0, len(vis), 2):
            r = []
            for c in vis[i:i+2]:
                cnt = len([x for x in db["services"] if x["platform"] == c["name"]])
                r.append({"text": f"{c['emoji']} {c['name']} ({cnt})", "callback_data": f"plat:{c['name']}"})
            rows.append(r)
        send(cid, "🚀 اختار المنصة:", ikb=rows)
        return
    if txt == "💰 شحن رصيد":
        clear_state(uid)
        set_state(uid, {"step": "top_method"})
        send(cid, "اختار طريقة الشحن:", kb=[[{"text": "🟣 فودافون كاش"}, {"text": "🟢 اتصالات كاش"}], [{"text": "🏠 القائمة"}]])
        return
    if txt == "👤 حسابي":
        clear_state(uid)
        u = user(uid)
        send(cid, f"👤 <b>حسابي</b>\n🆔 ID: <code>{uid}</code>\n💰 الرصيد: {u['balance']} ج", kb=main_kb())
        return
    if txt == "🆘 الدعم":
        clear_state(uid)
        send(cid, f"للاستفسار كلم الدعم: {SUP}", kb=main_kb())
        return
    if txt == "📦 الطلبات المعلقة" and is_admin(uid):
        db = load()
        po = [x for x in db["orders"] if x["status"] == "pending"]
        if not po:
            send(cid, "مفيش طلبات معلقة.", kb=admin_kb())
            return
        for x in po:
            send(cid, fmt_order(x), ikb=[[{"text": "✅ تأكيد", "callback_data": f"ao_ok:{x['no']}"}, {"text": "❌ رفض", "callback_data": f"ao_no:{x['no']}"}]])
        return
    if txt == "💰 شحنات معلقة" and is_admin(uid):
        db = load()
        pt = [x for x in db["topups"] if x["status"] == "pending"]
        if not pt:
            send(cid, "مفيش شحنات معلقة.", kb=admin_kb())
            return
        for x in pt:
            send(cid, fmt_topup(x), ikb=[[{"text": "✅ تأكيد", "callback_data": f"top_ok:{x['no']}"}, {"text": "❌ رفض", "callback_data": f"top_no:{x['no']}"}]])
        return
    if txt == "🔍 بحث برقم الطلب" and is_admin(uid):
        set_state(uid, {"step": "admin_search"})
        send(cid, "اكتب رقم الطلب (مثال: 5):", kb=admin_kb())
        return
    if txt == "➕ إضافة خدمة" and is_admin(uid):
        set_state(uid, {"step": "add_svc_plat"})
        send(cid, "اكتب اسم المنصة:", kb=admin_kb())
        return
    if txt == "🗂️ إدارة الخدمات" and is_admin(uid):
        db = load()
        for s in db["services"]:
            send(cid, f"🛒 #{s['id']} - {s['name']}", ikb=[[{"text": "🗑️ حذف", "callback_data": f"del_svc:{s['id']}"}]])
        return
    if txt == "🗂️ إدارة المنصات" and is_admin(uid):
        db = load()
        for c in db["cats"]:
            send(cid, f"{c['emoji']} {c['name']}", ikb=[[{"text": "👁️ إخفاء/إظهار", "callback_data": f"tog_cat:{c['name']}"}, {"text": "🗑️ حذف", "callback_data": f"del_cat:{c['name']}"}]])
        set_state(uid, {"step": "add_cat"})
        send(cid, "لإضافة منصة اكتب اسمها:", kb=admin_kb())
        return
    if txt == "👥 البحث بالمستخدم" and is_admin(uid):
        set_state(uid, {"step": "admin_search_user"})
        send(cid, "اكتب ID المستخدم:", kb=admin_kb())
        return
    p = norm(txt)
    db = load()
    if any(c["name"] == p for c in db["cats"]):
        sv = [x for x in db["services"] if x["platform"] == p]
        if not sv:
            send(cid, f"مفيش خدمات في {p} دلوقتي.", kb=main_kb())
            return
        rows = [[{"text": f"{x['name']} - {x['price']}ج", "callback_data": f"svc:{x['id']}"}] for x in sv]
        send(cid, f"🛒 خدمات {p}:", ikb=rows)
        return
    send(cid, "❌ مفيش منصة بالاسم ده.", kb=main_kb())

def handle_cb(c):
    cid = c["message"]["chat"]["id"]
    uid = c["from"]["id"]
    d = c.get("data", "")
    try:
        requests.post(API + "/answerCallbackQuery", json={"callback_query_id": c["id"]}, timeout=5)
    except:
        pass
    db = load()
    if d == "cancel":
        clear_state(uid)
        send(cid, "تم الإلغاء.", kb=main_kb())
        return
    if d.startswith("plat:"):
        p = d[5:]
        sv = [x for x in db["services"] if x["platform"] == p]
        if not sv:
            send(cid, f"مفيش خدمات في {p} دلوقتي.", kb=main_kb())
            return
        rows = [[{"text": f"{x['name']} - {x['price']}ج", "callback_data": f"svc:{x['id']}"}] for x in sv]
        send(cid, f"🛒 خدمات {p}:", ikb=rows)
        return
    if d.startswith("svc:"):
        sid = int(d[4:])
        svc = next((x for x in db["services"] if x["id"] == sid), None)
        if not svc:
            return
        set_state(uid, {"step": "ord_link", "svc": sid})
        send(cid, f"🛒 <b>{esc(svc['name'])}</b>\n💰 السعر: {svc['price']}ج / 1000\nابعت اللينك:", kb=main_kb())
        return
    if d.startswith("ord_do:"):
        st = get_state(uid)
        if not st or st.get("step") != "ord_confirm":
            return
        svc = next((x for x in db["services"] if x["id"] == st["svc"]), None)
        u = user(uid)
        price = st["price"]
        if u["balance"] < price:
            clear_state(uid)
            send(cid, "رصيدك مش كافي.", kb=main_kb())
            return
        u["balance"] -= price
        u["held"] = u.get("held", 0) + price
        no = next_no()
        o = {"no": no, "uid": str(uid), "name": svc["name"], "platform": svc["platform"], "sub": svc["sub"], "link": st["link"], "qty": st["qty"], "price": price, "status": "pending", "date": time.strftime("%Y-%m-%d %H:%M")}
        db["orders"].append(o)
        save()
        clear_state(uid)
        send(cid, f"⏳ تم استلام طلبك <b>#{no}</b> وهو في انتظار تأكيد الأدمن", kb=main_kb())
        if ADMIN:
            send(ADMIN, fmt_order(o), ikb=[[{"text": "✅ تأكيد", "callback_data": f"ao_ok:{no}"}, {"text": "❌ رفض", "callback_data": f"ao_no:{no}"}]])
        return
    if d.startswith("ao_ok:"):
        if not is_admin(uid):
            return
        no = int(d[6:])
        o = next((x for x in db["orders"] if int(x.get("no", -1)) == no), None)
        if not o or o["status"] != "pending":
            return
        o["status"] = "done"
        u = user(o["uid"])
        u["held"] = max(0, u.get("held", 0) - o["price"])
        save()
        send(cid, f"✅ تم تأكيد الطلب #{no}", kb=admin_kb())
        send(o["uid"], f"✅ <b>تم استلام طلبك وبدأنا العمل عليه</b>\n📦 طلب <b>#{no}</b>\n🛒 {esc(o['name'])}\n🔗 {esc(o['link'])}\n📊 الكمية: {esc(o['qty'])}\n\n⏳ <b>حالة الطلب:</b> قيد التنفيذ\n🕐 <b>مدة التنفيذ:</b> خلال 24 ساعة كحد أقصى\n\nهنبلغك أول ما يتم الانتهاء.\nللاستفسار: {SUP}")
        return
    if d.startswith("ao_no:"):
        if not is_admin(uid):
            return
        no = int(d[6:])
        o = next((x for x in db["orders"] if int(x.get("no", -1)) == no), None)
        if not o:
            return
        o["status"] = "rejected"
        u = user(o["uid"])
        u["held"] = max(0, u.get("held", 0) - o["price"])
        u["balance"] += o["price"]
        save()
        send(cid, f"❌ تم رفض الطلب #{no}", kb=admin_kb())
        send(o["uid"], f"❌ تم رفض طلبك <b>#{no}</b> ورجعنا {o['price']} ج.")
        return
    if d.startswith("top_ok:"):
        if not is_admin(uid):
            return
        no = int(d[7:])
        t = next((x for x in db["topups"] if int(x.get("no", -1)) == no), None)
        if not t:
            return
        t["status"] = "done"
        u = user(t["uid"])
        u["balance"] += t["amount"]
        save()
        send(cid, f"✅ تم تأكيد الشحن #{no}", kb=admin_kb())
        send(t["uid"], f"✅ تم تأكيد شحنك <b>#{no}</b> اتضاف {t['amount']} ج.")
        return
    if d.startswith("top_no:"):
        if not is_admin(uid):
            return
        no = int(d[7:])
        t = next((x for x in db["topups"] if int(x.get("no", -1)) == no), None)
        if not t:
            return
        t["status"] = "rejected"
        save()
        send(cid, f"❌ تم رفض الشحن #{no}", kb=admin_kb())
        send(t["uid"], f"❌ تم رفض شحنك <b>#{no}</b>.")
        return
    if d.startswith("del_svc:"):
        if not is_admin(uid):
            return
        sid = int(d[8:])
        db["services"] = [x for x in db["services"] if x["id"] != sid]
        save()
        send(cid, f"تم حذف الخدمة #{sid}", kb=admin_kb())
        return
    if d.startswith("tog_cat:"):
        if not is_admin(uid):
            return
        n = d[8:]
        for cc in db["cats"]:
            if cc["name"] == n:
                cc["hidden"] = not cc.get("hidden", False)
        save()
        send(cid, f"تم تعديل {n}", kb=admin_kb())
        return
    if d.startswith("del_cat:"):
        if not is_admin(uid):
            return
        n = d[8:]
        db["cats"] = [x for x in db["cats"] if x["name"] != n]
        save()
        send(cid, f"تم حذف {n}", kb=admin_kb())
        return

@app.route("/", methods=["GET"])
def home():
    return jsonify({"ok": True})

@app.route("/webhook", methods=["POST"])
def hook():
    try:
        u = request.get_json(force=True)
        if "message" in u and "text" in u["message"]:
            handle_msg(u["message"])
        elif "callback_query" in u:
            handle_cb(u["callback_query"])
    except Exception as e:
        print(e)
    return jsonify({"ok": True})
