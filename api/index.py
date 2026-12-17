import os, json, requests, html, time, hmac, re, unicodedata, functools, traceback, io, base64
from flask import Flask, request, jsonify
app = Flask(__name__)
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = os.environ.get("ADMIN_ID", "")
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "")
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
SUPPORT = "@TopReachSupport"
SUPPORT_URL = "https://t.me/" + SUPPORT.lstrip("@")
def support_link(): return f'<a href="{SUPPORT_URL}">الدعم</a>'
API = "https://api." + "tele" + "gram" + ".org/bot" + BOT_TOKEN
VOD = "01001399284"
ETS = "01116335907"
MEM = {}
MEM_TS = {}
DB_CACHE_TTL = 3.0
# Keep the normalized service catalog warm between menu requests.
# db_set() refreshes this cache immediately when services are changed locally.
SERVICES_CACHE_TTL = 30.0
SERVICES_MEM = None
SERVICES_MEM_TS = 0.0
RATE = {}
REDIS_DOWN = False

def log_slow(label):
    """Log only slow stages; never include user data, message text, or secrets."""
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed_ms = (time.perf_counter() - started) * 1000
                if elapsed_ms >= 100:
                    print(f"[PERF] {label} took {elapsed_ms:.1f}ms", flush=True)
        return wrapped
    return decorate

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
def check_rate(u, interval=0.7):
    n = time.time()
    if n - RATE.get(str(u), 0) < interval: return False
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
# Database access is kept behind this small adapter boundary.
# To move away from Upstash later, implement the same get/set/scan methods
# for the new provider; bot features continue using db_get/db_set unchanged.
DB_BACKEND = "upstash-redis"
DB_SCHEMA_VERSION = 1

def _db_backend_get(key):
    if DB_BACKEND == "upstash-redis":
        return redis.get(key) if redis else None
    raise RuntimeError("Unsupported database backend: " + DB_BACKEND)

def _db_backend_set(key, value):
    if DB_BACKEND == "upstash-redis":
        if not redis:
            raise RuntimeError("Upstash Redis is not configured.")
        redis.set(key, value)
        return
    raise RuntimeError("Unsupported database backend: " + DB_BACKEND)

def _db_backend_get_many(keys):
    if DB_BACKEND == "upstash-redis":
        if not redis:
            raise RuntimeError("Upstash Redis is not configured.")
        return redis.mget(*keys)
    raise RuntimeError("Bulk read is not implemented for database backend: " + DB_BACKEND)

def _db_backend_scan(cursor=0, count=100):
    if DB_BACKEND == "upstash-redis":
        if not redis:
            raise RuntimeError("Upstash Redis is not configured.")
        return redis.scan(cursor=cursor, match="topreach:*", count=count)
    raise RuntimeError("Bulk scan is not implemented for database backend: " + DB_BACKEND)

def db_export_all():
    """Return portable JSON-compatible application data, not a provider-specific dump."""
    if not redis or REDIS_DOWN:
        raise RuntimeError("Database connection is unavailable.")
    exported = {}
    cursor = 0
    while True:
        cursor, keys = _db_backend_scan(cursor=cursor, count=100)
        if keys:
            normalized = [k.decode("utf-8") if isinstance(k, bytes) else str(k) for k in keys]
            values = _db_backend_get_many(normalized)
            for key, value in zip(normalized, values):
                if isinstance(value, bytes):
                    value = value.decode("utf-8")
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except (TypeError, ValueError):
                        pass
                if key == "topreach:restore_draft":
                    continue
                exported[key] = value
                if len(exported) > 20000:
                    raise ValueError("Too many database keys for safe export.")
        if int(cursor) == 0:
            break
    return exported


RESTORE_MAX_BYTES = 8 * 1024 * 1024
RESTORE_MAX_KEYS = 5000

def _restore_scan_keys():
    cursor = 0
    found = []
    while True:
        cursor, keys = _db_backend_scan(cursor=cursor, count=100)
        for key in keys or []:
            key = key.decode("utf-8") if isinstance(key, bytes) else str(key)
            if key != "topreach:restore_draft":
                found.append(key)
                if len(found) > 20000:
                    raise ValueError("Current database contains too many keys.")
        if int(cursor) == 0:
            break
    return found

def _send_database_backup(database, caption):
    backup = {
        "format": "topreach-database-json",
        "schema_version": DB_SCHEMA_VERSION,
        "created_at": int(time.time()),
        "source_backend": DB_BACKEND,
        "database": database,
    }
    payload = json.dumps(backup, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > 10 * 1024 * 1024:
        raise ValueError("Backup exceeds the safe Telegram document size limit.")
    filename = "TopReach-Backup-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + ".json"
    response = TG_SESSION.post(
        API + "/sendDocument",
        data={"chat_id": str(ADMIN_ID), "caption": caption},
        files={"document": (filename, io.BytesIO(payload), "application/json")},
        timeout=(5, 25),
    )
    result = response.json() if response is not None else {}
    if not response or not response.ok or not result.get("ok"):
        raise RuntimeError("Telegram document delivery failed.")
    return len(payload), len(database)

def handle_restore_upload(uid, cid, document):
    if not is_admin(uid):
        send(cid, "❌ استعادة قاعدة البيانات متاحة للأدمن الرئيسي فقط.")
        return
    if not redis or REDIS_DOWN:
        send(cid, "⚠️ اتصال قاعدة البيانات غير متاح. لم يتم استلام النسخة.")
        return
    filename = str(document.get("file_name") or "")
    mime = str(document.get("mime_type") or "").lower()
    file_size = int(document.get("file_size") or 0)
    if not filename.lower().endswith(".json") or (mime and mime not in ("application/json", "text/json", "application/octet-stream")):
        send(cid, "❌ ابعت ملف النسخة الاحتياطية بصيغة JSON فقط.")
        return
    if file_size <= 0 or file_size > RESTORE_MAX_BYTES:
        send(cid, "❌ حجم الملف غير مقبول. الحد الأقصى للاستيراد 8 MB.")
        return
    try:
        meta_response = TG_SESSION.get(API + "/getFile", params={"file_id": document.get("file_id")}, timeout=(5, 15))
        meta = meta_response.json() if meta_response is not None else {}
        if not meta_response.ok or not meta.get("ok"):
            raise ValueError("تعذر الحصول على ملف Telegram.")
        file_path = str(meta.get("result", {}).get("file_path") or "")
        if not file_path or ".." in file_path:
            raise ValueError("مسار الملف غير صالح.")
        download_url = API.replace("/bot" + BOT_TOKEN, "/file/bot" + BOT_TOKEN, 1) + "/" + file_path
        file_response = TG_SESSION.get(download_url, timeout=(5, 25))
        if not file_response.ok:
            raise ValueError("تعذر تنزيل الملف.")
        raw = file_response.content
        if len(raw) > RESTORE_MAX_BYTES:
            raise ValueError("حجم الملف أكبر من الحد المسموح.")
        backup = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(backup, dict) or backup.get("format") != "topreach-database-json":
            raise ValueError("صيغة النسخة غير معروفة.")
        if backup.get("schema_version") != DB_SCHEMA_VERSION:
            raise ValueError("إصدار بنية النسخة غير متوافق مع إصدار البوت الحالي.")
        database = backup.get("database")
        if not isinstance(database, dict) or not database:
            raise ValueError("قسم database فارغ أو غير صالح.")
        if len(database) > RESTORE_MAX_KEYS:
            raise ValueError("عدد مفاتيح البيانات أكبر من الحد المسموح.")
        for key, value in database.items():
            if not isinstance(key, str) or not key.startswith("topreach:") or key == "topreach:restore_draft":
                raise ValueError("الملف يحتوي على مفتاح غير مسموح.")
            # Ensure every value can be safely serialized back to the database.
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        staged = {
            "database": database,
            "uploaded_at": int(time.time()),
            "filename": filename[:120],
            "created_at": backup.get("created_at"),
            "source_backend": str(backup.get("source_backend") or "unknown")[:40],
        }
        staged_json = json.dumps(staged, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(staged_json.encode("utf-8")) > RESTORE_MAX_BYTES:
            raise ValueError("البيانات بعد التحقق أكبر من الحد المسموح.")
        redis.set("topreach:restore_draft", staged_json)
        verify = redis.get("topreach:restore_draft")
        if isinstance(verify, bytes):
            verify = verify.decode("utf-8")
        if not verify:
            raise RuntimeError("تعذر حفظ النسخة المؤقتة.")
        db_set("topreach:restore_draft", staged)
        send(cid,
             "🔎 <b>تم فحص ملف النسخة الاحتياطية</b>\n\n"
             f"📄 الملف: {esc(filename)}\n"
             f"🗂 عدد مفاتيح البيانات: {len(database)}\n"
             f"🧩 إصدار البيانات: {DB_SCHEMA_VERSION}\n\n"
             "⚠️ عند التأكيد سيتم استبدال بيانات قاعدة البيانات الحالية ببيانات الملف. "
             "سيتم إرسال نسخة أمان من البيانات الحالية إليك أولًا.\n\n"
             "هل تريد المتابعة؟",
             [[{"text":"✅ تأكيد الاستعادة","callback_data":"db_restore_confirm"}],
              [{"text":"❌ إلغاء","callback_data":"db_restore_cancel"}]])
    except Exception as exc:
        print("[RESTORE_UPLOAD_ERROR] " + type(exc).__name__, flush=True)
        try:
            redis.delete("topreach:restore_draft")
            MEM.pop("topreach:restore_draft", None)
            MEM_TS.pop("topreach:restore_draft", None)
        except Exception:
            pass
        send(cid, "❌ لم أتمكن من اعتماد الملف. تأكد أنه ملف نسخة TopReach أصلي وسليم ومتوافق. لم يتم استبدال بيانات قاعدة البيانات.")

def execute_database_restore(uid, cid, mid):
    global REDIS_DOWN, SERVICES_MEM, SERVICES_MEM_TS
    if not is_admin(uid):
        edit(cid, mid, "❌ الاستعادة متاحة للأدمن الرئيسي فقط.")
        return
    try:
        staged = db_get("topreach:restore_draft", {})
        if not isinstance(staged, dict) or not isinstance(staged.get("database"), dict):
            edit(cid, mid, "❌ لا توجد نسخة مفحوصة جاهزة للاستعادة. ارفع الملف من جديد.")
            return
        incoming = staged["database"]
        # Revalidate the staged data immediately before any write.
        if not incoming or len(incoming) > RESTORE_MAX_KEYS:
            raise ValueError("Invalid staged key count.")
        for key, value in incoming.items():
            if not isinstance(key, str) or not key.startswith("topreach:") or key == "topreach:restore_draft":
                raise ValueError("Invalid staged key.")
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        current = db_export_all()
        # Deliver a full safety copy before modifying the live database.
        _send_database_backup(current, "🛟 نسخة أمان تلقائية قبل استعادة نسخة أخرى من قاعدة بيانات TopReach. احتفظ بها بسرية.")
        old_keys = _restore_scan_keys()
        try:
            if old_keys:
                redis.delete(*old_keys)
            for key, value in incoming.items():
                _db_backend_set(key, json.dumps(value, ensure_ascii=False, allow_nan=False))
            # Read-after-write check for representative records and key count.
            check_keys = list(incoming.keys())[:10]
            if check_keys:
                checked = _db_backend_get_many(check_keys)
                if len(checked) != len(check_keys) or any(v is None for v in checked):
                    raise RuntimeError("Restore verification failed.")
            cursor = 0
            restored_keys = set()
            while True:
                cursor, keys = _db_backend_scan(cursor=cursor, count=100)
                for key in keys or []:
                    key = key.decode("utf-8") if isinstance(key, bytes) else str(key)
                    if key != "topreach:restore_draft":
                        restored_keys.add(key)
                if int(cursor) == 0:
                    break
            if restored_keys != set(incoming.keys()):
                raise RuntimeError("Restored key set does not match.")
            redis.delete("topreach:restore_draft")
        except Exception:
            # Best-effort rollback from the in-memory snapshot captured before the write.
            try:
                partial_keys = _restore_scan_keys()
                if partial_keys:
                    redis.delete(*partial_keys)
                for key, value in current.items():
                    _db_backend_set(key, json.dumps(value, ensure_ascii=False, allow_nan=False))
            except Exception:
                REDIS_DOWN = True
                print("[RESTORE_ROLLBACK_ERROR] rollback failed", flush=True)
            raise
        MEM.clear()
        MEM_TS.clear()
        SERVICES_MEM = None
        SERVICES_MEM_TS = 0.0
        REDIS_DOWN = False
        edit(cid, mid,
             "✅ <b>اكتملت استعادة قاعدة البيانات</b>\n\n"
             f"🗂 عدد المفاتيح المستعادة: {len(incoming)}\n"
             "🛟 تم إرسال نسخة الأمان السابقة إليك قبل الاستعادة.\n\n"
             "قد تحتاج إلى إعادة فتح لوحة الأدمن لتحديث البيانات المعروضة.",
             [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
    except Exception as exc:
        print("[RESTORE_ERROR] " + type(exc).__name__, flush=True)
        edit(cid, mid, "❌ فشلت الاستعادة. حاول النظام إعادة البيانات السابقة تلقائيًا إن حدث خطأ أثناء الكتابة. راجع سجلات Vercel قبل أي محاولة جديدة.")

@log_slow("db_get")
def db_get(k, d=None):
    global REDIS_DOWN
    now = time.monotonic()
    if k in MEM and now - MEM_TS.get(k, 0) < DB_CACHE_TTL:
        return MEM[k]
    if REDIS_DOWN or not redis: return MEM.get(k, d)
    try:
        v = _db_backend_get(k)
        if v is None:
            MEM[k] = d
            MEM_TS[k] = now
            return d
        if isinstance(v, bytes): v = v.decode()
        if isinstance(v, str):
            try: v = json.loads(v)
            except: pass
        MEM[k] = v
        MEM_TS[k] = now
        return v
    except:
        REDIS_DOWN = True
        return MEM.get(k, d)
def db_set(k, v):
    global REDIS_DOWN, SERVICES_MEM, SERVICES_MEM_TS
    now = time.monotonic()
    MEM[k] = v
    MEM_TS[k] = now
    if k == "topreach:services":
        SERVICES_MEM = v if isinstance(v, list) else []
        SERVICES_MEM_TS = now
    if REDIS_DOWN or not redis: return
    try: _db_backend_set(k, json.dumps(v, ensure_ascii=False))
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
PLAT_EMOJI = {"Instagram":"📸","TikTok":"🎶","Facebook":"👥","YouTube":"▶","Telegram":"✈","WhatsApp":"💬","Twitter":"𝕏","Kwai":"🧡","Threads":"🧵","Spotify":"🎧","SoundCloud":"☁️","Snapchat":"👻","Twitch":"🟣","Discord":"🎮","Pinterest":"📌","LinkedIn":"💼","Reddit":"👽","Kick":"🎥","Shopee":"🛍️","Roblox":"🎮","VK":"💙","GitHub":"🐙","Audiomack":"🎵","Google Maps":"📍","Google":"🔎","Canva":"🎨","Microsoft":"🪟","Apple":"🍎","Amazon":"📦","Netflix":"🎬","Android App":"📱","Website Traffic":"🌐"}
PLAT_AR = {"Instagram":"إنستجرام","TikTok":"تيك توك","Facebook":"فيسبوك","YouTube":"يوتيوب","Telegram":"تليجرام","WhatsApp":"واتساب","Twitter":"إكس","Kwai":"كواي","Threads":"ثريدز","Spotify":"سبوتيفاي","SoundCloud":"ساوند كلاود","Snapchat":"سناب شات","Twitch":"تويتش","Discord":"ديسكورد","Pinterest":"بينتريست","LinkedIn":"لينكد إن","Reddit":"ريديت","Kick":"Kick","Shopee":"Shopee","Roblox":"Roblox","VK":"VK","GitHub":"GitHub","Audiomack":"Audiomack","Google Maps":"خرائط جوجل","Google":"جوجل","Canva":"Canva","Microsoft":"Microsoft","Apple":"Apple","Amazon":"Amazon","Netflix":"Netflix","Android App":"تطبيقات أندرويد","Website Traffic":"زيارات المواقع"}
PLAT_ALIASES = {"instagram":"Instagram","tik tok":"TikTok","tiktok":"TikTok","facebook":"Facebook","youtube":"YouTube","telegram":"Telegram","whatsapp":"WhatsApp","whats app":"WhatsApp","whats-app":"WhatsApp","واتساب":"WhatsApp","واتس اب":"WhatsApp","twitter":"Twitter","x":"Twitter","x (twitter)":"Twitter","kwai":"Kwai","threads":"Threads","spotify":"Spotify","soundcloud":"SoundCloud","snapchat":"Snapchat","twitch":"Twitch","discord":"Discord","pinterest":"Pinterest","linkedin":"LinkedIn","reddit":"Reddit","kick.com":"Kick","kick":"Kick","shopee":"Shopee","roblox":"Roblox","vk":"VK","vkontakte":"VK","vk.com":"VK","github":"GitHub","audiomack":"Audiomack","audio mack":"Audiomack","google maps":"Google Maps","google map":"Google Maps","canva":"Canva","google":"Google","microsoft":"Microsoft","office 365":"Microsoft","microsoft 365":"Microsoft","apple":"Apple","app store":"Apple","itunes":"Apple","amazon":"Amazon","amazon music":"Amazon","netflix":"Netflix","android app":"Android App","android":"Android App","google play":"Android App","play store":"Android App","website traffic":"Website Traffic","website":"Website Traffic"}
# Precompute alias order once; avoid sorting it for every imported service.
PLAT_ALIASES_SORTED = tuple(sorted(PLAT_ALIASES, key=len, reverse=True))
def canonical_platform(value):
    raw = unicodedata.normalize("NFKC", str(value or "")).strip()
    return PLAT_ALIASES.get(raw.lower(), raw)
def split_supplier_category(category, fallback_type="خدمات"):
    raw = unicodedata.normalize("NFKC", str(category or "")).strip()
    # First use explicit provider separators, then recognize platform prefixes.
    head = re.split(r"\s*[|]\s*", raw, maxsplit=1)[0].strip()
    for sep in (" - ", " – ", " — ", ":"):
        if sep in head:
            left, right = head.split(sep, 1)
            platform = canonical_platform(left)
            if platform in PLAT_EMOJI:
                return platform, right.strip() or fallback_type
    low = head.lower()
    for alias in PLAT_ALIASES_SORTED:
        if low == alias:
            return PLAT_ALIASES[alias], str(fallback_type or "خدمات")
        if low.startswith(alias + " "):
            return PLAT_ALIASES[alias], head[len(alias):].strip(" -:|") or fallback_type
    # Handle Arabic platform names in supplier category strings.
    arabic = {"فيسبوك":"Facebook","إنستجرام":"Instagram","انستجرام":"Instagram","تيك توك":"TikTok","يوتيوب":"YouTube","تليجرام":"Telegram","واتساب":"WhatsApp","واتس اب":"WhatsApp","إكس":"Twitter","كواي":"Kwai","ثريدز":"Threads"}
    for label, platform in arabic.items():
        if head == label or head.startswith(label + " "):
            return platform, head[len(label):].strip(" -:|") or fallback_type
    parts = [z.strip() for z in re.split(r"\s*[|]\s*", raw) if z.strip()]
    return None, (parts[1] if len(parts) > 1 else fallback_type)
def ar_platform(value):
    canonical = canonical_platform(value)
    return PLAT_AR.get(canonical, ar_service_text(canonical) if "ar_service_text" in globals() else canonical or "منصات أخرى")
# Keep the exact replacement order, but compile each case-insensitive pattern only once.
_AR_SERVICE_SWAPS = (
    ("WhatsApp","واتساب"),("TikTok","تيك توك"),("Instagram","إنستجرام"),("Facebook","فيسبوك"),("YouTube","يوتيوب"),("Telegram","تليجرام"),("Spotify","سبوتيفاي"),("SoundCloud","ساوند كلاود"),("Snapchat","سناب شات"),("X (Twitter)","إكس"),
    ("Playlist Followers","متابعين قوائم التشغيل"),("Playlist Plays","تشغيلات قوائم التشغيل"),("Premium Playlist","قوائم تشغيل مميزة"),("Free Plays","تشغيلات مجانية"),("Fast Plays","تشغيلات سريعة"),("Real Audio","استماعات حقيقية"),("Device Targeting","استهداف الأجهزة"),
    ("Playlist","قائمة تشغيل"),("Plays","تشغيلات"),("Play","تشغيل"),("Followers","متابعين"),("Follower","متابع"),("Subscribers","مشتركين"),("Subscriber","مشترك"),
    ("Likes","إعجابات"),("Like","إعجاب"),("Views","مشاهدات"),("View","مشاهدة"),
    ("Members","أعضاء"),("Member","عضو"),("Comments","تعليقات"),("Comment","تعليق"),
    ("Shares","مشاركات"),("Share","مشاركة"),("Bot Account","حسابات آلية"),("Real","حقيقيين"),
    ("Premium","مميز"),("Cheapest","الأقل سعرًا"),("Cheap","اقتصادي"),("Fast","سريع"),
    ("No Refill","بدون تعويض"),("No Drop","بدون نقص"),("No تعويض","بدون تعويض"),("Hidden","مخفي"),("Instant","فوري"),("Refill","تعويض"),("Non Drop","بدون نقص"),
    ("Daily","يوميًا"),("Max","الحد الأقصى"),("Min","الحد الأدنى"),("Days","أيام"),("Day","يوم"),
    ("Public","عام"),("Private","خاص"),("Worldwide","عالمي"),("High Quality","جودة عالية"),
    ("Default","افتراضي"),("NEW","جديد"),("New","جديد"),("100K","100 ألف"),("1M","مليون")
)
_AR_SERVICE_PATTERNS = tuple(
    (re.compile(re.escape(old), re.IGNORECASE), new)
    for old, new in _AR_SERVICE_SWAPS
)
_AR_SERVICE_HAS_LATIN = re.compile(r"[A-Za-z]")
def ar_service_text(value):
    text = unicodedata.normalize("NFKC", str(value or ""))
    # Already-Arabic catalog entries need no English replacement passes.
    if _AR_SERVICE_HAS_LATIN.search(text):
        for pattern, new in _AR_SERVICE_PATTERNS:
            text = pattern.sub(new, text)
        text = re.sub(r"(\d+)\s*D\b", r"\1 أيام", text, flags=re.IGNORECASE)
    text = text.replace("|", " • ").replace("_", " ")
    text = text.replace(" - ", " • ")
    text = re.sub(" +", " ", text).strip(" •-")
    return text or "خدمة تزويد"
@log_slow("get_services")
def get_services():
    global SERVICES_MEM, SERVICES_MEM_TS
    now = time.monotonic()
    pricing_cfg = db_get("topreach:supplier:smmxserver", {})
    pricing_migration_needed = isinstance(pricing_cfg, dict) and not pricing_cfg.get("fixed_profit_pricing_v1")
    retail_profit_migration_needed = isinstance(pricing_cfg, dict) and not pricing_cfg.get("retail_profit_3_egp_v1")
    if not pricing_migration_needed and not retail_profit_migration_needed and SERVICES_MEM is not None and now - SERVICES_MEM_TS < SERVICES_CACHE_TTL:
        return SERVICES_MEM
    p = db_get("topreach:services", None)
    if not isinstance(p, list) or not p:
        SERVICES_MEM = []
        SERVICES_MEM_TS = now
        return SERVICES_MEM
    out = []
    changed = False
    migrated_prices = 0
    for x in p:
        if not isinstance(x, dict): continue
        if pricing_migration_needed and x.get("supplier") == "smmxserver":
            try:
                cost_value = float(x.get("cost", 0) or 0)
                if cost_value > 0:
                    x["price"] = round(cost_value + 3.0, 2)
                    x["supplier_price_mode"] = "auto"
                    changed = True
                    migrated_prices += 1
            except (TypeError, ValueError):
                pass
        # One-time update of existing automatically priced supplier services.
        # Manually overridden prices are intentionally preserved.
        if retail_profit_migration_needed and x.get("supplier") == "smmxserver" and x.get("supplier_price_mode") != "manual":
            try:
                cost_value = float(x.get("cost", 0) or 0)
                if cost_value > 0:
                    x["price"] = round(cost_value + 3.0, 2)
                    x["supplier_price_mode"] = "auto"
                    changed = True
            except (TypeError, ValueError):
                pass
        old_platform = x.get("platform", "")
        old_sub = x.get("sub", "")
        old_name = x.get("name", "")
        platform = clean_text(old_platform)
        sub = clean_text(old_sub)
        name = clean_text(old_name)
        hidden_was_missing = "hidden" not in x
        if x.get("supplier") == "smmxserver":
            name = ar_service_text(name)
            sub = ar_service_text(sub)
            # Rebuild the customer-facing platform/section from the saved
            # supplier category AND service title. This also repairs legacy
            # imports that were previously stored as fake platforms.
            normalized_platform, normalized_sub = _provider_platform_guess({
                "category": platform,
                "name": name,
                "type": sub,
            })
            if not normalized_platform:
                normalized_platform = "خدمات أخرى"
            platform = normalized_platform
            sub = ar_service_text(normalized_sub or sub or "خدمات متنوعة")[:40]
        if platform != old_platform:
            x["platform"] = platform
            changed = True
        if sub != old_sub:
            x["sub"] = sub
            changed = True
        if name != old_name:
            x["name"] = name
            changed = True
        if hidden_was_missing:
            x["hidden"] = False
            changed = True
        if platform and name:
            out.append(x)
    if changed:
        save_services(out)
        SERVICES_MEM = out
        SERVICES_MEM_TS = time.monotonic()
    else:
        SERVICES_MEM = out
        SERVICES_MEM_TS = time.monotonic()
    if pricing_migration_needed:
        pricing_cfg["fixed_profit_pricing_v1"] = True
        pricing_cfg["fixed_profit_migrated_services"] = migrated_prices
        pricing_cfg["fixed_profit_migrated_at"] = int(time.time())
    if retail_profit_migration_needed:
        pricing_cfg["retail_profit_3_egp_v1"] = True
        pricing_cfg["retail_profit_migrated_at"] = int(time.time())
    if pricing_migration_needed or retail_profit_migration_needed:
        db_set("topreach:supplier:smmxserver", pricing_cfg)
    return SERVICES_MEM
def save_services(p):
    global SERVICES_MEM, SERVICES_MEM_TS
    db_set("topreach:services", p)
    # Keep the in-process cache in sync with the persisted product catalog.
    SERVICES_MEM = p if isinstance(p, list) else []
    SERVICES_MEM_TS = time.monotonic()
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
    mp = {k:v for k,v in PLAT_ALIASES.items()}
    can = mp.get(low, canonical_platform(t))
    hid = get_hidden() if not inc_hidden else []
    for c in get_all_plats():
        if c in hid: continue
        if c.lower() == low or c.lower() == can.lower(): return c
    return None
def get_subs(pl):
    # Ignore malformed catalog entries instead of letting one bad row break
    # the entire platform menu (e.g. Facebook with a large imported catalog).
    subs = []
    for service in get_services():
        if not isinstance(service, dict):
            continue
        sub = service.get("sub")
        if str(service.get("platform", "")) == str(pl) and sub and sub not in subs:
            subs.append(sub)
    return subs

def sub_toggle_key(platform, sub):
    # Telegram callback_data is limited to 64 bytes. Use a compact stable key
    # instead of embedding potentially long supplier category names.
    raw = str(platform) + "\\0" + str(sub)
    return __import__("hashlib").sha1(raw.encode("utf-8")).hexdigest()[:16]

def find_sub_by_toggle_key(key):
    for service in get_services():
        if not isinstance(service, dict):
            continue
        platform = service.get("platform", "")
        sub = service.get("sub", "")
        if platform and sub and sub_toggle_key(platform, sub) == str(key):
            return str(platform), str(sub)
    return None, None

def admin_service_key(service_id):
    return __import__("hashlib").sha1(str(service_id).encode("utf-8")).hexdigest()[:16]

def find_admin_service(key):
    for service in get_services():
        if isinstance(service, dict) and service.get("id") is not None:
            if admin_service_key(service.get("id")) == str(key):
                return service
    return None
def user_currency(uid):
    user = get_user(str(uid))
    # Currency is controlled by verified country onboarding, never by a user-selected display toggle.
    if user.get("wallet_country_verified") and user.get("wallet_currency") in ("EGP", "USD"):
        return user["wallet_currency"]
    return "EGP"

def is_verified_egyptian(uid):
    user = get_user(str(uid))
    return bool(user.get("wallet_country_verified") and str(user.get("wallet_country") or "").upper() == "EG" and user.get("wallet_currency") == "EGP")

def egypt_topup_unavailable_text():
    return "وسائل Vodafone Cash وEtisalat Cash متاحة للحسابات المصرية بعد التحقق من الدولة. افتح إعداد الدولة أولًا؛ لن نعرض وسائل دفع محلية لحساب غير موثّق."
def currency_fx_rate():
    cfg = supplier_cfg()
    # Customer currency conversion uses the unmarked market rate.
    # Supplier USD costs continue using usd_egp (market rate + EGP 2).
    key = "usd_egp_market_rate" if cfg.get("usd_egp_auto") else "usd_egp"
    try: rate = float(cfg.get(key, 0) or 0)
    except (TypeError, ValueError): rate = 0.0
    return rate if rate > 0 else 0.0
def amount_from_egp(amount, currency):
    amount = float(amount or 0)
    if currency == "USD":
        rate = currency_fx_rate()
        if rate <= 0: raise ValueError("USD exchange rate is unavailable.")
        return amount / rate
    return amount
def money(amount_egp, currency):
    value = amount_from_egp(amount_egp, currency)
    return f"{value:.2f} {'USD' if currency == 'USD' else 'EGP'}"
def currency_menu_text(uid):
    cur = user_currency(uid)
    rate = currency_fx_rate()
    rate_line = f"\nسعر التحويل الحالي: 1 USD = {rate:.2f} EGP" if rate > 0 else "\nسعر الدولار غير متاح حاليًا."
    return f"💱 <b>عملة حسابك</b>\nالعملة الحالية: <b>{cur}</b>\n\nاختر العملة التي تريد عرض رصيدك وأسعار الخدمات بها.{rate_line}"
def currency_menu_kb(uid):
    cur = user_currency(uid)
    return [[{"text": ("✅ " if cur == "EGP" else "") + "🇪🇬 الجنيه المصري (EGP)", "callback_data":"currency_set:EGP"}],
            [{"text": ("✅ " if cur == "USD" else "") + "🇺🇸 الدولار الأمريكي (USD)", "callback_data":"currency_set:USD"}],
            [{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]
def ensure_wallet_schema(user):
    """Create isolated EGP/USD ledgers while preserving legacy balances as EGP."""
    if not isinstance(user, dict):
        raise ValueError("Invalid user record")
    if int(user.get("wallet_schema_version", 0) or 0) >= 1 and isinstance(user.get("wallets"), dict):
        return False
    try:
        legacy_available = max(0.0, float(user.get("topup", 0) or 0))
        legacy_held = max(0.0, float(user.get("held", 0) or 0))
    except (TypeError, ValueError):
        legacy_available, legacy_held = 0.0, 0.0
    # Historical bot accounting is EGP even when the user selected USD for display.
    user["wallets"] = {
        "EGP": {"available": round(legacy_available, 2), "held": round(legacy_held, 2)},
        "USD": {"available": 0.0, "held": 0.0},
    }
    user["wallet_schema_version"] = 1
    user["wallet_currency"] = "EGP"
    user["wallet_country_verified"] = False
    return True

def wallet_balance(user, currency="EGP", bucket="available"):
    if currency not in ("EGP", "USD") or bucket not in ("available", "held"):
        raise ValueError("Unsupported wallet currency or bucket")
    ensure_wallet_schema(user)
    return round(float(user["wallets"][currency][bucket] or 0), 2)

def wallet_sync_legacy_fields(user):
    # Compatibility fields are a read-only mirror of the EGP ledger.
    ensure_wallet_schema(user)
    user["topup"] = wallet_balance(user, "EGP", "available")
    user["held"] = wallet_balance(user, "EGP", "held")

def wallet_credit(user, amount, currency):
    if currency not in ("EGP", "USD"):
        raise ValueError("Unsupported wallet currency")
    amount = round(float(amount), 2)
    if amount <= 0:
        raise ValueError("Credit amount must be positive")
    ensure_wallet_schema(user)
    user["wallets"][currency]["available"] = round(wallet_balance(user, currency) + amount, 2)
    wallet_sync_legacy_fields(user)

def wallet_reserve(user, amount, currency):
    if currency not in ("EGP", "USD"):
        raise ValueError("Unsupported wallet currency")
    amount = round(float(amount), 2)
    if amount <= 0 or wallet_balance(user, currency) < amount:
        return False
    user["wallets"][currency]["available"] = round(wallet_balance(user, currency) - amount, 2)
    user["wallets"][currency]["held"] = round(wallet_balance(user, currency, "held") + amount, 2)
    wallet_sync_legacy_fields(user)
    return True

def wallet_release(user, amount, currency, refund=False):
    if currency not in ("EGP", "USD"):
        raise ValueError("Unsupported wallet currency")
    amount = round(float(amount), 2)
    if amount <= 0:
        raise ValueError("Release amount must be positive")
    ensure_wallet_schema(user)
    held = wallet_balance(user, currency, "held")
    if held + 0.00001 < amount:
        raise ValueError("Held wallet balance is insufficient")
    user["wallets"][currency]["held"] = round(max(0.0, held - amount), 2)
    if refund:
        wallet_credit(user, amount, currency)
    else:
        wallet_sync_legacy_fields(user)

def get_user(uid):
    u = db_get(f"topreach:user:{uid}", None)
    changed = False
    if not isinstance(u, dict):
        u = {"id": str(uid), "topup": 0, "held": 0, "orders": []}
        changed = True
        us = db_get("topreach:users", [])
        if str(uid) not in us: us.append(str(uid)); db_set("topreach:users", us)
    if "held" not in u: u["held"] = 0; changed = True
    if "topup" not in u: u["topup"] = 0; changed = True
    if "orders" not in u: u["orders"] = []; changed = True
    if ensure_wallet_schema(u): changed = True
    if changed:
        db_set(f"topreach:user:{uid}", u)
    return u
def save_user(u): db_set(f"topreach:user:{u['id']}", u)
def get_state(uid):
    s = db_get(f"topreach:state:{uid}", {})
    return s if isinstance(s, dict) else {}
def save_state(uid, s): db_set(f"topreach:state:{uid}", s)
@log_slow("clear_state")
def clear_state(uid):
    # Avoid an unnecessary Redis write when there is no active user state.
    if get_state(uid):
        db_set(f"topreach:state:{uid}", {})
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
        list_changed = False
        for x in lst:
            if isinstance(x, dict) and not x.get("no"):
                x["no"] = next_no()
                changed = True
                list_changed = True
        if list_changed:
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
    comments = str(x.get("comments") or "").strip()
    comments_line = f"\n💬 التعليقات المخصصة:\n{esc(comments[:3000])}" if comments else ""
    return f"📦 <b>طلب #{x.get('no')}</b>\n🛒 {esc(x.get('name'))}\n🔗 {esc(x.get('link'))}\n📊 الكمية: {esc(x.get('qty'))}{comments_line}\n💰 سعر العميل: {esc(x.get('total'))} ج\n🔑 كود الخدمة لدى المزود: <code>{esc(x.get('supplier_service_id') or 'غير مربوط')}</code>\n💸 تكلفة المورد: {esc(x.get('actual_cost', x.get('supplier_cost', 0)))} ج\n🧾 رقم طلب المورد: {esc(x.get('supplier_order_id', '—'))}\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n📌 الحالة: {esc(x.get('status'))}\n📈 الربح المحقق: {esc(x.get('profit', 'لم يُحسب بعد'))} ج"
def fmt_full_topup(x):
    cur=x.get("currency","EGP")
    extra=f"\n🌐 الشبكة: {esc(x.get('network'))}\n🧾 Transaction ID: <code>{esc(x.get('transaction_id'))}</code>" if x.get("method")=="Binance" else f"\n🔑 إثبات: {esc(x.get('proof'))}"
    return f"💳 <b>شحن #{x.get('no')}</b>\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} {cur}\n💳 الطريقة: {esc(x.get('method'))}{extra}\n📌 الحالة: {esc(x.get('status'))}"
TG_SESSION = requests.Session()

# User-supplied Binance Pay QR image (cropped to the scannable QR area).
BINANCE_QR_B64 = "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Nz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1urD+KFRjGipIDalkGDc7pFByNMn9zWc2119ya3smtJ/ztHhg8xqNK7n5hffDS1hDoWTemPu+32w2oScX/vpQjWmoIDWkkmGML7zzfpfcYn6//fbbt/NBof2cp8UDG7qfW7z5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pr5gaFEqafkMvWAliyK8D9rQ5U2OeXWEe4x58HrN7KrKwkUJyeu1zC4bHbwxs5JFyd51s9ms8IfX0E8n0+n06I9N3UihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8kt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vAQzu2EwoxUxr7gz1IoYGnNI3t7IO1aVtKlWMua8q6CSkyK8OdrvVJJaEfPaVBeLRQ0lmKkNg0mtiHlCrYh5Y87bG5Ucqxavgugwkq6CSk5KE3znDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3ACC8AUB4AwDCGwAocXLFJKEmx7w6wuiYk4o7K2kYDC1KSF6vZWrZaNJyt7golRSkhszn84zHpr5gaFEqafkMvWAliyK8D9rQ5U2OeXWEe4x58HrN7KrKwkUJyeu1zC4bHbwxs5JFyd51s9ms8IfX0E8n0+n06I9N3UihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAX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hReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1urD+KFRjGipIDalkGDc7pFByNMn9zWc2119ya3smtJ/ztHhg8xqNK7n5hffDS1hDoWTemPu+32w2oScX/vpQjWmoIDWkkmGML7zzfpfcYn6//fbbt/NBof2cp8UDG7qfW7z5hffD2VZDoWTemKNP7vu+sOUzVGMaKkiN5mINw7jZm2++Kbmbzu9b2zOVtAO3eGBD93OLN/9QfOcNkvu2PwUQ3iC55TcIb+BUk1t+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grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1urD+KFRjGipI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q6CSk5KE3znDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3ACC8AUB4AwDCGwAocXLFJKEmx7w6wuiYk4o7K2kYDC1KSF6vZWrZaNJyt7golRSkhszn84zHpr5gaFEqafkMvWAliyK8D9rQ5U2OeXWEe4x58HrN7KrKwkUJyeu1zC4bHbwxs5JFyd51s9ms8IfX0E8n0+n06I9N3UihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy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o48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1urD+KFRjGipIDalkGDc7pFByNMn9zWc2119ya3smtJ/ztHhg8xqNK7n5hffDS1hDoWTemPu+32w2oScX/vpQjWmoIDWkkmGML7zzfpfcYn6//fbbt/NBof2cp8UDG7qfW7z5hffD2VZDoWTemKNP7vu+sOUzVGMaKkiN5mINw7jZm2++Kbmbzu9b2zOVtAO3eGBD93OLN/9QfOcNkvu2PwUQ3iC55TcIb+BUk1t+g/AGWs1R+Q3CG2gvQeU3CG+gveyU3yC8gdtOzfPHnpHfILyBZpL7O0+8/N0f/Od3nnhZfoPwBtpI7m8/8fJkMvn2Ey/LbxDeQDPJvSO/QXgDLSW3/AbhDbSX3PIbRqbSYpLpdDqbza6vr0t+caifLq+LM/Tk6GyUN9+FZiOv6DBvGKMsDbyF5H6Q35PJ5E+/f+3w0TbXH3rI3pjP50m7KLSfWzyweVOXlymVjLnV8L68vJxOpyW/ONRPl9fFGXryHrOR0daXV3SYN4z1er1arcrDu3zqRp/c8vvv98ZsNiv56bzrusLraI/wLi/BbPHA5k1dXqZUMuYmw7vruq7rCrve8mryQl2cqbOR1NaXV3SYN4yzs7PdfXf0qTuF5JbfD+2NxWJR+EdrSUIlmC0e2BYzpQm+84Yh/fm/37/l5H6Q30f5/vvLw34CAIQ3tOfwEN0juQf/aEB4w+nm94HxOeBHA8IbTjG/jxKfA340ILzhtPL7iPE54EcDwhtOJb+PHp8DfjQgvGH8+Z0UnwN+NCC8Ycz5nRqfA340ILyhLl9/HvuPuf9ZiO4RnwN+NCC8oeHk/uLDH0X/MZO/D9E94vPL37827EdbfRDe0GpyTyaTP/3+tUNCdL/43P0DqEN9tP4xyHNuCiA7uXd2URoKwge/eO/kHvaj//rvn//HZHJmP4Dw/huhrrc8eVWVeZ2neS8YKg0cZR3hP/x95yEhundyD/vRX3/+/hcf/v+k/pKHtkFoi+4KfyeTSUkxSejAVnJSKunDDc1GXmVzNFPqrxIeSXiXd73lyauqzOs8jR7CpO7C8dUR3vAnxnuE6OHJPexH5/WPPf3/883ufwVDh72w2u7y8LA/v1Wq1Xq9LfkeRd1JCY04N7/J7I6+yOaSSqRt/eFfS9ZZXVZnXeRqS1104sjrCf/ldb16I3pDcw3500p+fP7QNQmcwVPh7fX29+4G7/KQsl8uS8M47KaExV3JvRJ+cVNlcydTdzF9Yg1tN7gchevQyzX+Z3MN+9O7Pz+0QEN7QZHJnhGhhcg/70f7+OQhvaDi5jxuioeQe9qPlNwhvaDi5jxWieyT3sB8tv0F4Q8PJfXiI7p3cw360/AbhDQM7PId2/x7ZHhH4p4P/6Huoj/768/eP/vfmQHgDpQ7/L5i/88TL5489E/1/nT/2zHcO/o++hvro88ee0XQCwhsGc/7YM4fk9yGFXSUl3BV+9IEzBghvGDK/D6/a3DtEh/poyQ3CGxrO72OVZO8RokN9tOQG4Q0N5/ex4nOPEB3qoyU3CG9oOL+PG5+hEB3qo88fe+a7P/gPOwSOc9WM4B1ClXMhecVwoTK7UGlgSKgxM1S9WsmTb94bGVP6IL9v+O/HMuLzQYhO/to+UtVHV/h77tDp3mM/TyaTki1dSR9u6AzmjTnv5s9bbuF90BKWV86F5BXDhcrsQqWBIaHGzFD1aiVPvnlvJIX3zfmdF5//MkSH+ug6/7R8t+tms1nJz9B5+7mSPtxKxhyS18I8VJXwyYV3XuVcXjFcqMyukhLMvOrVvCffvDfefPPNxKP1j/J7j/j8Ml7i+Q9DdKiPrvZPy3e1vIvFovAPwJL2cyV9uC2OOa+FuQnnE+BW8nu/+HwQhIeE6FAf7W+ogfCGhvP7wPj80wG/CR7qo7/+7/clNwhvaDW//+//+2P0//X3tR/7hei//fsz0X/99Fgf/W1rD2n8p2JQnX9W2LVHCdjhyb33RwPCG049uW8hRAf8aEB4wziTOzVEB/xoQHjDmJM7KUQH/GhAeMP4k/voITrgRwPCG04luY8YogN+NCC84bSS+yghOuBHA8IbTjG5DwzRo3z015+/bxFBeMNp+bd/f+bwh+yR34cn92QyOX8s/C/AAEdR6b+wFup6u7q6Ku8DDRXD5TXfhV4w1B+aV2Oat4Ihlbzg0U7gv+oPLc/vSfE/gnas5B78Xz996GyGroLdsZpMJiUnK2/X5XVx5tljno/e/pI6jCYumXrDu7zls+/7wm7NSbAYLq/5LlRmF+oPzasxzVvBkEpesN38Hk1yTyaTt99+e++roJJjldfFmSdvnisZRhOXTKXhndfyGSqGy2u+C5XZhfpD82pMK1nBSl6w0fweU3JPJpNDNlglxyqvi7Oey7x8nisZRhOXjO+8oaL8Pvw5N3z/PbLkhlMmvOEk8ltyg/AGWspvyQ3CG2gpvyU3CG+gpfz+4sMfSW4Q3kBL+X34v4AmuUF4Ay2lpuQG4Q20lJ2SG4Q30FKCSm4Q3kBLOSq5QXgDLaWp5AbhDbSUqZIb2rgQ6hxWqCYvJNSpl1c5F+oPzXvB6KKU1+SFVjCvIDW0gq3k9+H9JZK7UXkXY+gM5jVm5lUJC+/b26PlNXkhoU69vMq5UH9o3guGhGryQiuYV5AaWsETz2/J3UR4J12MoTMYKlbOG4bwrlGoJi8kr1MvVDkX6g+t5AVDNXmhFcwrSB3noU3Ib8ndhLyLMXQGQ8XKecM4cb7zhlbzW3KD8AZOMb8lNwhvoKX8ltwgvIGW8ltyg/AGWspvyQ3CG2gpvyU3CG+gpfyW3CC8gZbyW3KD8AZaym/JDcIbaCm/JTcIb6Cl/JbcILyBlvJbcsMIz7gpuEFe8918Pi9/bKgmL1SCGXrBvLLRvDHL7y//6zXJfbhQEW3eJZPXmBkqKQ5dX9HZSKoSFt4nF95JzXdd15X3+u1qdjJqTEMvmFc2mjdm+X3+mOQ+TniXF9GGhJp2Q1dBSKikOHR97XHlZlQJC+/Tktd8F822pJbP0AvmlY22uCiclLwi2lDTbt5VkFdSHD3dSVXC4+M7bwAQ3gCA8AYAhDcACG8AQHgDAMIbAIQ3ACC8AQDhDQDCG2BQX331lUlAeAO05NNPPzUJnKwxFJOEiuFCzXehEsy8ar/QmENPDhUd5g0jr5lUf+iIffTRR7d2BitpB85rzAxdBS3Os/CuNLzLa/JCzXehEsy8ar/QmENeaGiw7xh5DWThhaFtqzX60M20m6LbjabkiyspB04rzEzdBXk3XUO7GmFd6gmL9R8FyrBzKv2C405VJMXKjrMG0ZeM2loUWjIZ5999t577x2ykXZbtDBUKimizWvMDF0FeXedA1vOd95Ae955550PPvjAPCC8Adrw8ccfv/HGG+YB4Q3Qhq+//vr+/fvvvvuuqUB4A7SR3D//+c9ff/11U8GJOzcFsPPHP/7xe9/7nnmo1scff3z//n3JDcIb/tdvf/vbP//5z9///vfv3LljNqry2WefvfPOO2+88YY/LQfhDX/j008/ffvttz/55JO7d+/OZrOnnnrq8ccff+SRR8zMgD755JNf//rXr7/+ur9bDt/kO2/4Gx988MEvfvGLn/zkJ9Pp9Fvf+tbZP3Hv3r3C/3S1Hsvl8qc//elZgrzZ+M1vfvOrX/1KcoPwBgDhDQAIbwBAeAPASPjb5jcJFfCFqirzmkmvrq4Ke4QmwQK+vO7CvBcMFR2Gnsze85xX+7hfxW3JLq2kiDZUr1nJVXALK3j0qRPeYwjv8gK+UFVlXjNp3/eFvX6TYNFhXndh3guGig5DT2bvec6rfdyj4nY2m5VExR5FtNPptDCEoi/Y1lWQvYIZJcXCu3mhAr5QVWVeM2n0BZOKDvOmLiRUdMjtzHNe7eMeFbeLxaIkYvcoos0o/w7Va1ZyFWSvYEZJcRN85w0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgCENwAgvAFAeAMAwhsAKFFpMUle812LQvWaIZUUHdYzz5W0IpZv/tCYQxupkgrFvM1/CxW3JZUneSvY4lVQSUlx3uk+ifBOar5rNFTK6zVD9ig6HHd419OKmLEooY1USYVi3ubfrWB5B3m04na9XpdERd4KtngVVFJSnHe6xx/efd+v1+vCHwMnk0nGj6L12O2kjIbB5XIZmuekJsd65nk2my0Wi8Jff/S25v02f/miRDdSDRWKeZs/tIKhYTw4VoX3Ut4KNncV5J3B6NQlne7xh/cuj8cdyUm3TPSx5fN8CstxdnZWw6HNW5Tyt6vn8qpkJKGpu/6rAVew0asg7wzWn8ch/sIaAAhvAEB4AwDCGwCENwAgvAEA4Q0AwhsAEN4AgPAGAOENAAzkfATvEGqRa7EEM6+cse/7i4uLwhqAvKnLKzqspNcyup9r6C6spD8078n1nO71el1eblY+5kqKlfdrU20oU4T3QRNd3iLXYglmqCMy5OLiorxpJ2/q8ooOK+m13GM/D95dWEl/aN7m323R8lbQ1NNdWGocOlaVFCvv0aaasdx77A3hna7ruvl8fu/evZJfvFwur66u3nrrrZJffH19XUMJZt/35WMOWSwWNUxd13Vd12XM89nZWQ29ltH9nDQbecPIm+e8zb/bokllo6EX7Pu+cOpCxypv6vI2UuiSyVPJzX8z33kDQGOENwAIbwBAeAMAwhsAhDcAILwBAOENAMIbABDeAIDwBgDhDQAM5NwU3CDU1ldJp16oBzD0gqH+0FBVZSWdp5WMOa/2MU/e5s+burzlfrDrSs5sJQc25Bam7uhPztsbwrvS8C5v66ukUy9Uzhh6wVB/aKiqspLO00rGnFf7mCdv+9xUkLLXRiEoXne7brZbFby8EoObEjeSQmNOTR1e+wN4d2w3ZVUfjMW/uZ4v6NSfgjLyxlDL7hYLGazWfkP8uU1yX3fr9fr5XJ59KlrccwPLprBhxGStPmjJ6WG5X6w60I/GQx+YEOyp+7od13e3hDelarhSgrtpOieK3/B6+vrs7OzpD19fX2dMdWNjrmGYTSqhuV+sOtKRtLogc2euoy7rpLZOBZ/YQ0AhDcAILwBAOENAMIbABDeAIDwBgDhDQAIbwBAeAOA8AYABnJy/7Z5Xr1mqHKu67rtdpvRJ5HXAxgac2g2oitYwzxXUoKZN3V5KulbDJ3uFpc71B+aJ3QjhQ5s3pMrOSnC++FVSarXDFXObbfbUF9ZubwewNCYQ72We6zg4PNcSQlm3tTlqaRvcVdItV6vS36Ub3G5Q/2heUI3UujA5j057/oS3gddHF3XFfYtnp2dhSrn5vP5vXv3Sn7xcrm8urp66623jv6Ci8WifBghoTFfX1+X91pGV7CGeW508yftjRb1fX91dbVcLsfaydb3fd/3hddXntCNFDqweU/Ou76OyHfeANAY4Q0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgCENwAgvAFAeAMAA6m0mCRU3JnXMJg3jNCTQ0LDCLUitljtF3pyaDaiG6m8YbDFxsy82YiOubwEM6/lczeMyWRSMpLQMCqpqkzdG+UXY95VUMkZbDW8y4s78xoG84YRenJIaBi7zrTBC/gqeXKoAXaPjVQ4jKoaMzPaVPP6FkMlmLuWz4wfoPcYRsZGypN9Ugr3f95VUMkZbDK8Q8WdLQ6jkhfctSIOXsBXyZNDDbDR5W6uizO0N0Ly+hYrKcHMG0YlGyn1pJRfjHlXQRN85w0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgCENwAgvAFAeAMAwhsAKFFpMUle5dzohUoDK6leTd1ISR2ReS2feT2tea21lXREVnJvhPZG3phDT66kp3X0wziJ8E6qIxy9UN9iJdWr2Rtp8HLGSnpa81prK+mIzBvGHmOezWYlUZE35tBGqqSndfTDGH9459URjl6ob7GSZtLUjdRcOWNeT2v0Bcv3RiUdkXnD2GNvLBaLkvDOG3NoI1XS0zr6YRyR77wBoDHCGwCENwAgvAEA4Q0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgAGcj6Cd2iivu0QLRakVlI2mrc3UsdcPnVd12232+VyefTZyGsmDY05JK/UNeTBC5YUk4TGPPoz2GJrrfA+aHOUlzO2qJKiwz0WZfCy0by9kT3mwodvt9vNZpNR+5jXTBoac8gepa6FxZ0huxdcr9cluRIa8+jPYIuttcL7oGs0qRWxEpUUHUYXpYay0Rb3RmjqlstlUu1jXjNpaMzZe6OwuDNk94LL5bLwN4XO4C28YIu36M185w0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgCENwAgvAFAeAMAwhsAKHF+ai9cSTFcJTWmodnIG3Ml7ZOj75aNbtFxl7qGijtD8lo+d2VlRx9wVS9Yw40kvCsN7/KiwzyhcsZKZiNvzJW0T1ayKPWE97hLXUPFnSG7ls+MSrHdSUmqEI2+4IhvJOFdo1DRYZ5QOWMls5E35kraJytZlEqMvlCykuLO6Enp+35MvZZ13khN8J03AAhvAEB4AwDCGwCENwAgvAEA4Q0AwhsAEN4AgPAGAOENAAhvAKDEuSmgUF4dYajlM699MvSCoTpCRYcPvWBS2WhonkO9li0uSiX1x6FjlXcVVFJxK7wZ5hAm1RGGWj7z2idDLxiqI1R0+NA1mlQ2GprnUHFnXjNpnvV6vVqtagjv8mOVdxVUUnErvBlAXh1hqOWzkhcM1REqOnzoZkwqG80r/M1rJs1zdna2C86GjlXeVVBJxe0R+c4bAIQ3ACC8AQDhDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3AFBCMQkpQhWKXddtt9vlcnn0YYQaBkMViqGiw1D7ZN6TQ1qsMQ3VPuYtdyXyNn9eH65aXuHN8OFdXqG43W43m01hk2NIqGEwVKEYKjrctU+Wp2bSk6Ph3VyNaaj2cbfcha2geX24efI2f+h05x2rE6/lFd6kCFUoLpfLpCbHUMNgqEIxryA178nRYTRXYxqqfdwtd3n5dw2LUsnmD53uvGN14rW8vvMGgMYIbwAQ3gCA8AYAhDcACG8AQHgDAMIbAIQ3ACC8AQDhDQDCGwAYyMkVk4RKA/PM5/MaKmvyZiPU8hnqtcwrG80bRp4Wa0yjWzSp9vFBY2Zhq1j5k1MPbA2bP7TcoWbSFm9R4X17u7+8NDBP13WDjyF1NkItn6Fey7yy0bxh5GmxxjQkr/Zx15g5m81KQig0z9kHdvDNH1ruUDNpi7eo8L691CwvDTQbe8tr+aykbDQ0jDyjrzHNq33cNWYuFouS8A7Nc+qBrWHzh5Y71ExKOd95A4DwBgCENwAgvAFAeAMAwhsAEN4AILwBAOENAAhvABDeAIDwBgBKjKGYJK+OsBKhtr4WVVJ02OKuC/Ut5vVa5hV3RodRXnGbVyiZVxdbyeZv8aSM7xYdSXgn1RFWItTW12h411B02OKuC/Ut5vVahlYwexiFNZG7QsmkDvLLy8vCstGQSjZ/iydlfLfoGMI7r46Q21FJ0WGLuy7Ut5jXaxlawdRh1FD4u5uNwrLRkEo2v/u5Br7zBgDhDQAIbwBAeAOA8AYAhDcAILwBQHgDAMIbABDeACC8AQDhDQCUqLSYJFQamCevJi86jPJCybyqyrwCvkpeMNQfWsneyNvPqctdPoxKSl2j11fS1IWMvnc4NIwWV7DV8C4vDcyTV5MXvezKCyXzqipD7ZMtvmCoP7SSvbHHPBeWM2YvdyWlrhm/Q9hdX7PZbNim8NH3DoeGEZK3+ccf3pV0F+bV5IXkFUqGnhxqn2zxBUP9oZXsjehslJczpi53c6Wu0etrPp8vFothw3v0vcN5y523+Y/Id94A0BjhDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3ACC8AUB4AwADqbSYJK+7MPTkvPbJ0JMr6aebz+c11OzkzUbeC+Zt0bxdV89VUMOxymuAraSnNbqfyyubQ8WdeS8YenIld12r4Z3UXRh6cl77ZOjJu36bjE69kK7rBi9pTZ2NvBcMjTlUNpq366q6CvKOVWFxZ14DbCU9rXvs58LDEiruzHvB0Bms5K5rMrzzugtDT46OOanXctcwmNGp16IWZyM05lDZaN6uq+cqSD1WhcWdeQ2wlfS0RqeuvLI5VNyZ94Lju0V95w0AwhsAEN4AgPAGAOENAAhvAEB4A4DwBgCENwAgvAFAeAMAwhsAKHFuCuoXakUMyWtF7Pv+4uJisVgc/cmh2UhtGExqRcwr7gzNRmjMIXl7Y49jNZlMSvZSJW2qlTTA5l0FlZwU4c3Rjkp5K2JIXpvqxcXFdDodvAQzu2EwoxUxr7gz1IoYGnNI3t7IO1aVtKlWMua8q6CSkyK8OdrvVJJaEfPaVBeLRQ0lmKkNg0mtiHlCrYh5Y87bG5Ucqxavgugwkq6CSk5KE3znDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3ACC8AUB4AwDCGwAocXLFJKEmx7w6wuiYk4o7K2kYDC1KSF6vZWrZaNJyt7golRSkhszn84zHpr5gaFEqafkMvWAliyK8D9rQ5U2OeXWEe4x58HrN7KrKwkUJyeu1zC4bHbwxs5JFyd51s9ms8IfX0E8n0+n06I9N3UihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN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JIXpvqxcXFdDodvAQzu2EwoxUxr7gz1IoYGnNI3t7IO1aVtKlWMua8q6CSkyK8OdrvVJJaEfPaVBeLRQ0lmKkNg0mtiHlCrYh5Y87bG5Ucqxavgugwkq6CSk5KE3znDQDCGwAQ3gCA8AYA4Q0ACG8AQHgDgPAGAIQ3ACC8AUB4AwDCGwAocXLFJKEmx7w6wuiYk4o7K2kYDC1KSF6vZWrZaNJyt7golRSkhszn84zHpr5gaFEqafkMvWAliyK8D9rQ5U2OeXWEe4x58HrN7KrKwkUJyeu1zC4bHbwxs5JFyd51s9ms8IfX0E8n0+n06I9N3UihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRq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Dc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1urD+KFRjGipIDalkGDc7pFByNMn9zWc2119ya3smtJ/ztHhg8xqNK7n5hffDS1hDoWTemPu+32w2oScX/vpQjWmoIDWkkmGML7zzfpfcYn6//fbbt/NBof2cp8UDG7qfW7z5hffD2VZDoWTemKNP7vu+sOUzVGMaKkiN5mINw7jZm2++Kbmbzu9b2zOVtAO3eGBD93OLN/9QfOcNkvu2PwUQ3iC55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ihRamk5TP0grtFEd4NCzU55tURRsdcQ71mJYsSktcwmFo2WkNjZouLssc8LxaLwVO2hnsjtCiVtHyGXnB8fOcNAMIbABDeAIDwBgDhDQAIbwBAeEPAo48+ahJMPlTo3BTANz399NN3796dzWZPPfXU448//sgjjxz+zMVisVgs3nzzzaOPNu/JeQrH/NVXX3366acfffTRer1+7733PvjgA5sThDc87Nlnn33hhReee+65O3fumI3BPfLIIxcXFxcXFz/+8Y8/++yzd95554033nj33XfNDAhv+IsXX3zxpZdeevLJJ01Fhe7cufOzn/3shz/84f37919//XUTAr7zhskrr7xy//59yV25J5988v79+6+88oqpAOGN33O/+Oqrr56f+1OoBpyfn7/66qsvvviiqeDUz8II3iHUa9lik2NecefoWxH/pWefffall16S3G3l90svvfS73/3uNr//zqtezes8bVFey2doBfMuRuH98KqU91q22OSYV9wZGnNIKwV8L7zwgj8tb86TTz75wgsv3HJ4r1arjG7ZvM7TRsM7qeUztIJ5MSG8H9795b2WLTY55hV3nnin3tNPP/3cc8+5MVv03HPP/fKXv7y1/36s7/saakxHL+9GCq1gXkwcke+8OV137971X4U16s6dO3fv3jUPnCzhzemazWYmwfKB8IaWPPXUUybB8oHwhmY8+uijjz/+uHlol+VDeMPJ+cMf/nCUf7ecoVg+hDcAILwBAOENAAhvABDeAIDwBgCENwA0rNJikul0OpvNrq+vj/7kruu22+1yuSz5xX3fX1xcLBaLkl+cV4KZVzaap5ICvryNRA0Kz+YtH9jUizGpMbOSy7zFRRHeD6/35eVlRqfkdrvdbDaFxXAXFxfT6TSjn26P2cgoG00N7xoK+PI2UhO+/vz9L//rte/+4D/H+oLPP//8IT/HT6fTs7OztsI7qTGzksu8lSph4X3TEnZdl9HItlwuy4vhFotFDY2ZeWWjeSop4MvbSE0k9xcf/mgymXzx4Y/Gmt+n1mbbYofvKZ/BVL7zhjEn90P/GxDeQO3JLb9BeAPtJbf8BuENtJfc8huEN9BecstvEN5Ae8ktv0F4A+0lt/wG4Q20l9zyG4Q30F5yy28Q3kB7yS2/QXgD7SW3/AbhDbSX3PIbGlVpMUklhZJ5Y766uiov/tpsNuv1ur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"
def send_binance_qr(chat_id, cfg, currency):
    try:
        image_bytes = base64.b64decode(BINANCE_QR_B64, validate=True)
        caption = ("🟡 <b>Binance Pay</b>\\n"
                   "امسح الكود من تطبيق Binance لإتمام الدفع.\\n"
                   "👤 الحساب: <code>HAMED_ANANY</code>\\n"
                   f"🔑 UID: <code>{esc(cfg.get('binance_uid') or '443417596')}</code>\\n"
                   f"💱 عملة محفظتك: <b>{esc(currency)}</b>\\n\\n"
                   "تأكد من بيانات الدفع والمبلغ داخل تطبيق Binance قبل التأكيد.")
        response = TG_SESSION.post(
            API + "/sendPhoto",
            data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
            files={"photo": ("binance-payment-qr.png", image_bytes, "image/png")},
            timeout=(5, 20),
        )
        result = response.json() if response is not None else {}
        return bool(response and response.ok and result.get("ok"))
    except Exception as exc:
        print("[BINANCE_QR_ERROR] " + type(exc).__name__, flush=True)
        return False

@log_slow("telegram_api")
def tg(m, d):
    try:
        return TG_SESSION.post(f"{API}/{m}", json=d, timeout=(2, 5))
    except requests.exceptions.RequestException:
        return None

# --- SMMXServer API integration (manual by default) ---
SMMXServer_URL = "https://smmxserver.com/api/v2"

# Payment configuration is kept separate from provider credentials and is editable by the main admin.
def payment_cfg():
    cfg = db_get("topreach:payments:config", {})
    if not isinstance(cfg, dict):
        cfg = {}
    if "binance_uid" not in cfg:
        cfg["binance_uid"] = "443417596"
        db_set("topreach:payments:config", cfg)
    return cfg

def save_payment_cfg(cfg):
    if not isinstance(cfg, dict):
        raise ValueError("Invalid payment configuration")
    db_set("topreach:payments:config", cfg)
def supplier_cfg():
    v = db_get("topreach:supplier:smmxserver", None)
    if isinstance(v, dict):
        return v
    # One-time provider switch: preserve exchange-rate preferences only.
    # Never reuse the old API key or old service catalog.
    old = db_get("topreach:supplier:pdsmmpanel", {})
    migrated = {}
    if isinstance(old, dict):
        for field in ("usd_egp", "usd_egp_auto", "usd_egp_market_rate",
                      "usd_egp_updated_at", "usd_egp_next_update", "usd_egp_source"):
            if field in old:
                migrated[field] = old[field]
        old.pop("api_key", None)
        old["disabled"] = True
        db_set("topreach:supplier:pdsmmpanel", old)
    db_set("topreach:supplier:smmxserver", migrated)
    marker = "topreach:migrations:disable_pdsmmpanel_products_v1"
    if not db_get(marker, False):
        products = db_get("topreach:services", [])
        changed = False
        if isinstance(products, list):
            for item in products:
                if isinstance(item, dict) and item.get("supplier") == "pdsmmpanel":
                    item["hidden"] = True
                    item["api_enabled"] = False
                    item["needs_review"] = True
                    item["supplier_disabled"] = True
                    changed = True
            if changed:
                save_services(products)
        db_set(marker, True)
    return migrated
def save_supplier_cfg(v): db_set("topreach:supplier:smmxserver", v)

def purge_legacy_supplier_data():
    """One-time removal of legacy JTSMMPANEL data; preserve customers and wallet balances."""
    marker = "topreach:migrations:smmxserver_only_v1"
    if db_get(marker, False):
        return {"orders": 0, "refunded": 0, "services": 0}
    all_orders = get_list("topreach:all_orders")
    pending = get_list("topreach:pending_orders")
    legacy_orders = [x for x in all_orders + pending if isinstance(x, dict) and str(x.get("supplier", "")).strip().lower() == "jtsmmpanel"]
    unique_orders = {}
    for order in legacy_orders:
        unique_orders[str(order.get("no") or id(order))] = order
    legacy_orders = list(unique_orders.values())
    legacy_nos = {str(x.get("no")) for x in legacy_orders if x.get("no") is not None}
    refunded_count = 0
    for order in legacy_orders:
        uid = str(order.get("uid", "")).strip()
        if not uid:
            continue
        try:
            user = get_user(uid)
            status = str(order.get("status", "")).strip().lower()
            if status not in ("completed", "refunded"):
                amount = max(0.0, float(order.get("total", 0) or 0))
                held = max(0.0, float(user.get("held", 0) or 0))
                if amount > 0:
                    try:
                        wallet_release(user, amount, order.get("wallet_currency", "EGP"), refund=True)
                    except ValueError:
                        continue
                    refunded_count += 1
            rows = user.get("orders", [])
            if isinstance(rows, list):
                user["orders"] = [row for row in rows if not (isinstance(row, dict) and str(row.get("no")) in legacy_nos)]
            save_user(user)
        except (TypeError, ValueError):
            continue
    save_list("topreach:all_orders", [x for x in all_orders if not (isinstance(x, dict) and str(x.get("supplier", "")).strip().lower() == "jtsmmpanel")])
    save_list("topreach:pending_orders", [x for x in pending if not (isinstance(x, dict) and (str(x.get("supplier", "")).strip().lower() == "jtsmmpanel" or str(x.get("no")) in legacy_nos))])
    services = get_services()
    retained = [x for x in services if isinstance(x, dict) and x.get("supplier") == "smmxserver"]
    removed_services = len(services) - len(retained)
    save_services(retained)
    for key in ("topreach:supplier:jtsmmpanel", "topreach:supplier:jtsmmpanel:services", "topreach:jtsmmpanel:services"):
        db_set(key, None)
    db_set(marker, True)
    return {"orders": len(legacy_orders), "refunded": refunded_count, "services": removed_services}
def supplier_service_description(row):
    """Read provider description fields without inventing customer-facing text."""
    if not isinstance(row, dict):
        return ""
    keys = (
        "description", "Description", "desc", "details", "Details",
        "service_description", "serviceDescription", "description_en",
        "description_ar", "desc_en", "desc_ar", "info", "Info"
    )
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:1500]
        if isinstance(value, dict):
            for nested_key in ("text", "value", "content", "description", "desc"):
                nested = value.get(nested_key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()[:1500]
    for container_key in ("data", "service", "details"):
        nested_row = row.get(container_key)
        if isinstance(nested_row, dict) and nested_row is not row:
            value = supplier_service_description(nested_row)
            if value:
                return value
    return ""

def supplier_description_diagnostics(rows):
    """Return field-name-only diagnostics; never include provider values or credentials."""
    import re
    paths = set()
    described = 0
    inspected = 0

    def walk(value, prefix="", depth=0):
        found = []
        if depth > 4:
            return found
        if isinstance(value, dict):
            for key, child in value.items():
                key_text = str(key)
                path = f"{prefix}.{key_text}" if prefix else key_text
                if re.search(r"description|desc|details?|info|about|summary|tooltip", key_text, re.I):
                    if isinstance(child, str) and child.strip():
                        paths.add(path)
                        found.append(path)
                    elif isinstance(child, dict):
                        for nested_key, nested_value in child.items():
                            if isinstance(nested_value, str) and nested_value.strip():
                                nested_path = f"{path}.{nested_key}"
                                paths.add(nested_path)
                                found.append(nested_path)
                if isinstance(child, (dict, list)):
                    found.extend(walk(child, path, depth + 1))
        elif isinstance(value, list):
            for index, child in enumerate(value[:5]):
                found.extend(walk(child, f"{prefix}[{index}]", depth + 1))
        return found

    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        inspected += 1
        if supplier_service_description(row):
            described += 1
        walk(row)
    first = next((x for x in rows if isinstance(x, dict)), {}) if isinstance(rows, list) else {}
    return {"inspected": inspected, "described": described,
            "paths": sorted(paths)[:15],
            "sample_keys": sorted(str(key) for key in first.keys())[:25]}

def supplier_catalog_index():
    """Exact provider service IDs from the latest successfully fetched catalog."""
    catalog = db_get("topreach:supplier:smmxserver:services", [])
    if not isinstance(catalog, list):
        return {}
    return {str(row.get("service")).strip(): row for row in catalog
            if isinstance(row, dict) and str(row.get("service") or "").strip()}

def supplier_service_is_current(service_id):
    sid = str(service_id or "").strip()
    cfg = supplier_cfg()
    fetched_at = int(cfg.get("services_fetched_at", 0) or 0)
    # Do not treat an old cached catalog as proof that a provider ID is still valid.
    if not fetched_at or time.time() - fetched_at > 86400:
        return False
    return bool(sid and sid in supplier_catalog_index())

def supplier_request(action, **params):
    cfg = supplier_cfg()
    key = str(cfg.get("api_key", "")).strip()
    if not key: raise ValueError("مفتاح API غير محفوظ. أضفه من إعدادات المورد أولاً.")
    payload = {"key": key, "action": action}
    payload.update(params)
    try:
        headers = {
            "User-Agent": "curl/8",
            "Accept": "application/json, */*",
        }
        r = requests.post(SMMXServer_URL, data=payload, headers=headers, timeout=25)
    except requests.exceptions.Timeout:
        raise ValueError("انتهت مهلة الاتصال بمورد SMMXServer قبل وصول رد. لم نعد إرسال الطلب تلقائيًا لتجنب التكرار.")
    except requests.exceptions.RequestException as e:
        # Do not include request payload or API key in diagnostic messages.
        raise ValueError(f"تعذر الاتصال بمورد SMMXServer: {type(e).__name__}")
    if not r.ok:
        # Preserve a short, sanitized response preview to distinguish API rejection
        # from a CDN/WAF/hosting block. Never expose the configured API key.
        preview = (r.text or "").replace(key, "[REDACTED]").strip()[:450]
        content_type = r.headers.get("Content-Type", "غير محدد")
        if not preview:
            preview = "لا يوجد نص في رد السيرفر"
        raise ValueError(
            f"SMMXServer رفض الطلب: HTTP {r.status_code}. "
            f"Content-Type: {content_type}. تفاصيل الرد: {preview}"
        )
    try: data = r.json()
    except Exception:
        preview = (r.text or "").replace(key, "[REDACTED]").strip()[:300]
        raise ValueError("المورد رجّع استجابة غير مفهومة (ليست JSON): " + (preview or "رد فارغ"))
    if isinstance(data, dict) and data.get("error"):
        raise ValueError(str(data.get("error"))[:300])
    return data
def refresh_usd_egp(force=False):
    """Refresh the cached USD/EGP reference rate at most once per provider update."""
    cfg = supplier_cfg()
    now = int(time.time())
    next_update = int(cfg.get("usd_egp_next_update", 0) or 0)
    if not force and cfg.get("usd_egp_auto") and cfg.get("usd_egp") and now < next_update:
        # Even when today's FX rate is still fresh, repair any supplier costs
        # left stale by an earlier run that skipped catalog repricing.
        # usd_egp is the rate shown in supplier settings and is the single
        # canonical value used for all automatic supplier conversions.
        cached_rate = float(cfg.get("usd_egp") or cfg.get("usd_egp_market_rate") or 0)
        if cached_rate > 0:
            recalculate_smmxserver_service_costs(cached_rate)
        return True, None
    try:
        response = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("result") != "success" or data.get("base_code") != "USD":
            raise ValueError("مصدر أسعار الصرف لم يرجع بيانات صالحة.")
        market_rate = float((data.get("rates") or {}).get("EGP", 0) or 0)
        if market_rate <= 0 or market_rate > 1000:
            raise ValueError("قيمة USD/EGP غير صالحة.")
        # Use the market USD/EGP conversion rate; retail/API profit is added separately.
        rate = market_rate
        cfg["usd_egp_market_rate"] = market_rate
        cfg["usd_egp_markup"] = 0.0
        cfg["usd_egp"] = rate
        cfg["usd_egp_auto"] = True
        cfg["usd_egp_updated_at"] = int(data.get("time_last_update_unix") or now)
        cfg["usd_egp_next_update"] = int(data.get("time_next_update_unix") or (now + 86400))
        cfg["usd_egp_source"] = "ExchangeRate-API"
        save_supplier_cfg(cfg)
        # Recalculate every linked service using the newly saved market rate.
        recalculate_smmxserver_service_costs(rate)
        return True, None
    except Exception as e:
        return False, str(e)[:180]
def recalculate_smmxserver_service_costs(rate=None):
    """Repair stored SMMXServer costs from their original USD rates."""
    cfg = supplier_cfg()
    if rate is None:
        rate = cfg.get("usd_egp") or cfg.get("usd_egp_market_rate")
    try:
        fx = float(rate or 0)
    except (TypeError, ValueError):
        fx = 0.0
    if fx <= 0:
        return 0
    services = get_services()
    changed = False
    updated = 0
    for item in services:
        if not isinstance(item, dict) or item.get("supplier") != "smmxserver":
            continue
        # Do not overwrite products that have no original USD rate recorded.
        if "supplier_rate_usd" not in item:
            continue
        try:
            rate_usd = float(item.get("supplier_rate_usd") or 0)
            if rate_usd <= 0:
                continue
            old_cost = float(item.get("cost", 0) or 0)
            old_price = float(item.get("price", 0) or 0)
            cost = round(rate_usd * fx, 4)
            if abs(old_cost - cost) > 0.00001:
                item["cost"] = cost
                changed = True
            # Preserve genuinely manual prices. If the stored price still
            # equals the old automatic cost + 3 EGP, it was never a distinct
            # manual override; move it with the recalculated supplier cost.
            old_auto_price = round(old_cost + 3.0, 2)
            is_auto_price = (
                item.get("supplier_price_mode") != "manual"
                or abs(old_price - old_auto_price) < 0.011
            )
            if is_auto_price:
                price = supplier_sale_price(cost, minimum_profit=3.0)
                if abs(old_price - price) > 0.00001:
                    item["price"] = price
                    changed = True
                item["supplier_price_mode"] = "auto"
            updated += 1
        except (TypeError, ValueError, OverflowError):
            continue
    if changed:
        save_services(services)
    return updated

def supplier_rate_egp(rate):
    cfg = supplier_cfg()
    fx_value = cfg.get("usd_egp") or cfg.get("usd_egp_market_rate")
    try:
        fx = float(fx_value or cfg.get("usd_egp", 0) or 0)
        supplier_usd_rate = float(rate or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(supplier_usd_rate * fx, 4) if fx > 0 else 0.0
def supplier_sale_price(cost, margin=None, minimum_profit=None):
    """Retail price per 1,000: supplier cost plus a fixed EGP 3."""
    cost = max(0.0, float(cost or 0))
    profit = 3.0 if minimum_profit is None else max(0.0, float(minimum_profit))
    return round(cost + profit, 2)

def api_reseller_unit_price(item):
    """API wholesale rate per 1,000; never changes the retail price."""
    try:
        cost = float(item.get("cost", 0) or 0)
    except (TypeError, ValueError):
        cost = 0.0
    if cost > 0:
        return supplier_sale_price(cost, minimum_profit=2.0)
    # Without a recorded supplier cost, do not discount an unknown-cost service.
    return round(float(item.get("price", 0) or 0), 2)
def _service_match_key(value):
    value = ar_service_text(value).lower()
    value = re.sub(r"[^\w\u0600-\u06ff]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value

def _service_intent(value):
    """Return a narrow service family so Arabic and English provider names can match."""
    text = _service_match_key(value)
    groups = (
        ("followers", ("followers", "follower", "متابعين", "متابع", "مشتركين", "مشترك", "subscribers", "subscriber")),
        ("likes", ("likes", "like", "إعجابات", "اعجابات", "إعجاب", "لايكات", "لايك")),
        ("views", ("views", "view", "مشاهدات", "مشاهدة", "مشاهد")),
        ("comments", ("comments", "comment", "تعليقات", "تعليق")),
        ("shares", ("shares", "share", "مشاركات", "مشاركة", "شير")),
        ("members", ("members", "member", "أعضاء", "اعضاء", "عضو")),
        ("reactions", ("reaction", "reactions", "تفاعلات", "تفاعل")),
        ("story_views", ("story", "stories", "ستوري", "ستوريز", "قصة", "قصص")),
        ("watch_time", ("watchtime", "watch time", "وقت مشاهدة", "ساعات مشاهدة")),
    )
    found = [key for key, words in groups if any(word in text for word in words)]
    # Avoid treating generic "likes" and "reactions" as interchangeable.
    return found[0] if len(found) == 1 else None

def _service_match_score(local_item, provider_name, provider_sub, provider_type):
    local_text = " ".join(str(local_item.get(k, "") or "") for k in ("name", "sub", "desc"))
    provider_text = " ".join(str(v or "") for v in (provider_name, provider_sub, provider_type))
    local_intent = _service_intent(local_text)
    provider_intent = _service_intent(provider_text)
    if not local_intent or local_intent != provider_intent:
        return 0.0
    local_key = set(_service_match_key(local_text).split())
    provider_key = set(_service_match_key(provider_text).split())
    stop = {"زيادة", "خدمة", "خدمات", "حقيقيين", "حقيقي", "سريع", "فوري", "بدون", "تعويض", "متابعين", "متابع", "مشاهدات", "مشاهدة", "اعجابات", "إعجابات", "لايكات"}
    local_key -= stop
    provider_key -= stop
    overlap = len(local_key & provider_key) / max(1, len(local_key | provider_key))
    return 0.82 + min(0.18, overlap * 0.9)


def _provider_service_section(item, fallback=""):
    """Infer a useful customer-facing section from provider category and service title."""
    name = str(item.get("name") or "")
    category = str(item.get("category") or "")
    service_type = str(item.get("type") or "")
    hay = unicodedata.normalize("NFKC", " ".join((name, category, service_type))).lower()
    rules = (
        (("followers", "follower", "subscribers", "subscriber", "متابع", "مشترك"), "متابعين"),
        (("likes", "like", "reactions", "reaction", "إعجاب", "اعجابات", "تفاعل"), "إعجابات وتفاعلات"),
        (("views", "view", "مشاهد", "مشاهدة"), "مشاهدات"),
        (("comments", "comment", "تعليق"), "تعليقات"),
        (("shares", "share", "مشاركة"), "مشاركات"),
        (("members", "member", "أعضاء", "عضو"), "أعضاء"),
        (("live stream", "livestream", "live viewers", "بث مباشر"), "بث مباشر"),
        (("website traffic", "web traffic", "site traffic", "زيارات الموقع", "ترافيك الموقع"), "زيارات الموقع"),
        (("reviews", "review", "تقييم", "مراجعات"), "تقييمات ومراجعات"),
        (("downloads", "download", "تنزيل", "تحميل"), "تحميلات"),
        (("watch time", "ساعات مشاهدة", "وقت مشاهدة"), "ساعات المشاهدة"),
        (("stories", "story", "ستوري", "قصص"), "مشاهدات القصص"),
        (("saves", "save", "حفظ"), "حفظ"),
        (("votes", "vote", "تصويت"), "تصويت"),
        (("traffic", "زيارات", "زيارة"), "زيارات الموقع"),
        (("prime video", "amazon video"), "Prime Video"),
        (("amazon music", "music unlimited"), "Amazon Music"),
        (("kindle", "ebooks", "e-books"), "Kindle"),
        (("audible", "audiobooks", "audio books"), "Audible"),
        (("gift card", "gift cards", "بطاقات هدايا"), "بطاقات هدايا"),
        (("product review", "product reviews", "تقييمات المنتجات"), "تقييمات المنتجات"),
        (("wishlist", "wish list", "قائمة الأمنيات"), "قوائم الأمنيات"),
        (("app install", "app installs", "install app", "تثبيت التطبيقات"), "تثبيت التطبيقات"),
        (("app rating", "app ratings", "تقييم التطبيق"), "تقييمات التطبيقات"),
        (("app review", "app reviews", "مراجعات التطبيق"), "مراجعات التطبيقات"),
    )
    for words, section in rules:
        for word in words:
            if re.fullmatch(r"[a-z ]+", word):
                if re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", hay):
                    return section
            elif word in hay:
                return section
    fallback = ar_service_text(fallback or "")
    generic = {"", "خدمات", "خدمات أخرى", "default", "other", "others", "services", "egypt services", "usa services"}
    if fallback.lower() not in generic and not re.fullmatch(r"(?:خدمات\s*)?(?:أخرى|عام|افتراضي)", fallback):
        return fallback[:40]
    return "خدمات متنوعة"


def _provider_platform_guess(item):
    category = str(item.get("category") or "")
    service_name = str(item.get("name") or "")
    service_type = str(item.get("type") or "خدمات")
    platform, sub = split_supplier_category(category, service_type)
    inferred_sub = _provider_service_section(item, sub)
    if platform and platform in PLAT_EMOJI:
        if platform == "Website Traffic":
            return platform, "زيارات الموقع"
        return platform, inferred_sub
    hay = " ".join((category, service_name, service_type)).lower()
    for alias in PLAT_ALIASES_SORTED:
        if re.search(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])", hay):
            canonical = PLAT_ALIASES[alias]
            if canonical == "Website Traffic":
                return canonical, "زيارات الموقع"
            return canonical, inferred_sub
    arabic = (("فيسبوك","Facebook"),("انستجرام","Instagram"),("إنستجرام","Instagram"),("تيك توك","TikTok"),("يوتيوب","YouTube"),("تليجرام","Telegram"),("إكس","Twitter"),("واتساب","WhatsApp"))
    for label, canonical in arabic:
        if label in hay:
            return canonical, (sub or service_type or "خدمات")
    return None, inferred_sub

def _provider_follower_candidate(provider):
    """Broad fallback for provider follower services with different wording."""
    hay = _service_match_key(" ".join(str(provider.get(k) or "") for k in ("name", "category", "type")))
    strong = ("followers", "follower", "subscriber", "subscribers", "متابع", "مشترك")
    if any(word in hay for word in strong):
        return True
    generic = ("profile", "page", "account", "حساب", "صفحة", "بروفايل")
    facebook = ("facebook", "fb", "فيسبوك")
    return any(word in hay for word in generic) and any(word in hay for word in facebook)

def unmatched_service_matches(local_item, limit=10):
    catalog = db_get("topreach:supplier:smmxserver:services", [])
    cfg = supplier_cfg()
    try: fx = float(cfg.get("usd_egp", 0) or 0)
    except (TypeError, ValueError): fx = 0
    used = {str(z.get("supplier_service_id") or "") for z in get_services() if z.get("supplier") == "smmxserver"}
    local_platform = canonical_platform(local_item.get("platform", "")).lower()
    local_text = " ".join(str(local_item.get(k, "") or "") for k in ("name", "sub", "desc"))
    local_intent = _service_intent(local_text)
    ranked = []
    for provider in catalog if isinstance(catalog, list) else []:
        if not isinstance(provider, dict): continue
        sid = str(provider.get("service") or "").strip()
        if not sid or sid in used: continue
        platform, sub = _provider_platform_guess(provider)
        provider_platform = canonical_platform(platform).lower() if platform else ""
        if provider_platform and local_platform and provider_platform != local_platform: continue
        try:
            rate = float(provider.get("rate", 0) or 0)
            if rate <= 0: continue
            cost = round(rate * fx, 4) if fx > 0 else 0
            minimum = max(1, int(float(provider.get("min", 1) or 1)))
            maximum = max(minimum, int(float(provider.get("max", 100000) or 100000)))
        except (TypeError, ValueError):
            continue
        name = ar_service_text(provider.get("name") or "")
        raw_category = str(provider.get("category") or "")
        raw_type = str(provider.get("type") or "")
        score = _service_match_score(local_item, name, raw_category, raw_type or sub)
        broad = False
        if score <= 0 and local_intent == "followers" and _provider_follower_candidate(provider):
            score = 0.70
            broad = True
        if score <= 0: continue
        adjusted = score + (0.12 if provider_platform and provider_platform == local_platform else 0.0)
        ranked.append((adjusted, provider, platform, sub, rate, cost, minimum, maximum, broad))
    ranked.sort(key=lambda z: z[0], reverse=True)
    result = []
    for score, provider, platform, sub, rate, cost, minimum, maximum, broad in ranked[:limit]:
        if broad:
            provider = dict(provider)
            provider["_broad_match"] = True
        result.append((score, provider, platform, sub, rate, cost, minimum, maximum))
    return result
def unmatched_service_match_diagnostics(local_item):
    catalog = db_get("topreach:supplier:smmxserver:services", [])
    services = get_services()
    used = {str(z.get("supplier_service_id") or "") for z in services if z.get("supplier") == "smmxserver"}
    local_platform = canonical_platform(local_item.get("platform", "")).lower()
    counts = {"total": len(catalog) if isinstance(catalog, list) else 0, "unused": 0, "same_or_unknown_platform": 0, "follower_candidates": 0, "positive_rate": 0}
    samples = []
    for provider in catalog if isinstance(catalog, list) else []:
        if not isinstance(provider, dict):
            continue
        sid = str(provider.get("service") or "").strip()
        if not sid or sid in used:
            continue
        counts["unused"] += 1
        platform, _ = _provider_platform_guess(provider)
        provider_platform = canonical_platform(platform).lower() if platform else ""
        if not provider_platform or not local_platform or provider_platform == local_platform:
            counts["same_or_unknown_platform"] += 1
        if _provider_follower_candidate(provider):
            counts["follower_candidates"] += 1
            if len(samples) < 8:
                samples.append("- {} | {} | ID {}".format(str(provider.get("name") or "")[:90], str(provider.get("category") or "")[:60], sid))
        try:
            if float(provider.get("rate", 0) or 0) > 0:
                counts["positive_rate"] += 1
        except (TypeError, ValueError):
            pass
    return counts, samples

def unmatched_local_services():
    # Only unlinked local service records are candidates for explicit SMMXServer matching.
    return [
        z for z in get_services()
        if z.get("supplier") != "smmxserver"
        and not str(z.get("supplier_service_id") or "").strip()
    ]

def refund_pending_orders_for_removed_services(removed_service_ids):
    """Refund queued orders whose SMMXServer service disappeared; never refund submitted orders."""
    removed_ids = {str(x).strip() for x in removed_service_ids if str(x).strip()}
    if not removed_ids:
        return 0
    pending = get_list("topreach:pending_orders")
    all_orders = get_list("topreach:all_orders")
    all_by_no = {str(x.get("no")): x for x in all_orders if isinstance(x, dict) and x.get("no") is not None}
    refunded = 0
    refunded_nos = set()
    notifications = []
    for queued in pending:
        if not isinstance(queued, dict):
            continue
        no = str(queued.get("no") or "").strip()
        order = all_by_no.get(no, queued)
        sid = str(order.get("supplier_service_id") or queued.get("supplier_service_id") or "").strip()
        status = str(order.get("status") or queued.get("status") or "").strip().lower()
        # Only untouched queue entries are safe to refund. Submitted/processing
        # orders may still be running at the supplier, even if their product vanished.
        if (not no or sid not in removed_ids
                or order.get("supplier") != "smmxserver"
                or status != "pending"
                or str(order.get("supplier_order_id") or "").strip()):
            continue
        uid = str(order.get("uid") or queued.get("uid") or "").strip()
        if not uid:
            raise RuntimeError("تعذر استرداد الطلب #{}: لا يوجد معرف عميل محفوظ؛ أوقفنا حذف الخدمات لحماية الرصيد.".format(no))
        try:
            amount = round(max(0.0, float(order.get("total", queued.get("total", 0)) or 0)), 2)
        except (TypeError, ValueError):
            amount = 0.0
        if amount <= 0:
            raise RuntimeError("تعذر استرداد الطلب #{}: مبلغ الطلب غير صالح؛ أوقفنا حذف الخدمات لحماية الرصيد.".format(no))
        user = get_user(uid)
        refund_ids = user.get("service_removed_refunds", [])
        if not isinstance(refund_ids, list):
            refund_ids = []
        if no not in {str(x) for x in refund_ids}:
            try:
                wallet_release(user, float(order.get("wallet_total", amount) or amount), order.get("wallet_currency", "EGP"), refund=True)
            except ValueError as exc:
                raise RuntimeError("تعذر استرداد الطلب #{} من المحفظة المحجوزة: {}".format(no, exc))
            refund_ids.append(no)
            user["service_removed_refunds"] = refund_ids[-5000:]
            rows = user.get("orders", [])
            if not isinstance(rows, list):
                rows = []
            summary = next((x for x in rows if isinstance(x, dict) and str(x.get("no")) == no), None)
            if summary:
                summary.update({"status": "refunded", "refund_reason": "supplier_service_removed"})
            else:
                rows.append({
                    "no": order.get("no"), "name": order.get("name", "خدمة محذوفة"),
                    "total": amount, "status": "refunded",
                    "currency": order.get("currency", "EGP"),
                    "refund_reason": "supplier_service_removed"
                })
            user["orders"] = rows
            save_user(user)
        for row in all_orders:
            if isinstance(row, dict) and str(row.get("no")) == no:
                row["status"] = "refunded_service_removed"
                row["profit"] = 0
                row["refund_reason"] = "supplier_service_removed"
                row["refunded_at"] = int(time.time())
        refunded_nos.add(no)
        refunded += 1
        notifications.append((uid, no, amount, str(order.get("currency") or "EGP")))
    if refunded_nos:
        save_list("topreach:all_orders", all_orders)
        save_list("topreach:pending_orders", [
            x for x in pending
            if not (isinstance(x, dict) and str(x.get("no") or "") in refunded_nos)
        ])
        for uid, no, amount, currency in notifications:
            try:
                send(uid,
                     "⚠️ تم إلغاء طلبك #{} لأن الخدمة حُذفت من المورد.\n"
                     "↩️ تم فك حجز المبلغ وإرجاع {} إلى رصيدك في TopReach.".format(
                         no, money(amount, currency)))
            except Exception as exc:
                print("[SERVICE_REMOVED_REFUND_NOTIFY_ERROR] {} {}".format(no, type(exc).__name__), flush=True)
    return refunded

def import_all_supplier_services(replace_all=False):
    """Synchronize provider products; optionally rebuild the entire store from scratch."""
    global REDIS_DOWN
    cfg = supplier_cfg()
    fetched_at = int(cfg.get("services_fetched_at", 0) or 0)
    if not fetched_at or time.time() - fetched_at > 86400:
        raise ValueError("قائمة المورد غير محدثة. اضغط «جلب خدمات المورد» أولًا، ثم أعد الاستيراد.")

    catalog = db_get("topreach:supplier:smmxserver:services", [])
    if not isinstance(catalog, list) or not catalog:
        raise ValueError("قائمة خدمات المورد فارغة. لم يتم حذف أو استبدال أي منتج.")

    # Never report a successful rebuild when Redis is unavailable: db_set()
    # intentionally keeps a local fallback cache for normal bot operation.
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ أوقفنا الاستيراد حتى لا تظهر المنتجات وكأنها حُفظت وهي غير محفوظة.")

    # A full rebuild intentionally discards every existing product, including
    # manually-created products. Normal sync retains manual products, removes
    # provider products absent from the verified live catalog, and refunds only
    # untouched queued orders tied to those removed provider service IDs.
    catalog_by_id = supplier_catalog_index()
    existing_services = get_services()
    services = [] if replace_all else list(existing_services)
    live_service_ids = set(catalog_by_id.keys())
    removed_service_ids = {
        str(item.get("supplier_service_id") or "").strip()
        for item in existing_services
        if isinstance(item, dict) and item.get("supplier") == "smmxserver"
        and str(item.get("supplier_service_id") or "").strip()
        and str(item.get("supplier_service_id") or "").strip() not in live_service_ids
    }
    removed_service_count = len(removed_service_ids)
    refunded_removed_orders = 0
    if not replace_all and removed_service_ids:
        refunded_removed_orders = refund_pending_orders_for_removed_services(removed_service_ids)
        services = [
            item for item in services
            if not (isinstance(item, dict) and item.get("supplier") == "smmxserver"
                    and str(item.get("supplier_service_id") or "").strip() in removed_service_ids)
        ]
    fx = float(cfg.get("usd_egp", 0) or 0)
    minimum_profit = 3.0
    activated = 0
    price_updated = 0
    auto_linked = 0
    added = 0
    skipped = 0
    custom = get_custom()
    custom_changed = False
    catalog_by_id = supplier_catalog_index()

    # An old or unknown supplier ID must never remain orderable.
    for item in services:
        if item.get("supplier") != "smmxserver":
            continue
        linked_id = str(item.get("supplier_service_id") or "").strip()
        if not linked_id or linked_id not in catalog_by_id:
            item["hidden"] = True
            item["needs_review"] = True
            item["api_enabled"] = False
            item["supplier_id_unverified"] = True

    next_id = max([int(z.get("id", 999)) for z in services
                   if str(z.get("id", "")).isdigit()] + [999]) + 1

    for provider in catalog:
        if not isinstance(provider, dict):
            skipped += 1
            continue
        sid = str(provider.get("service") or "").strip()
        if not sid:
            skipped += 1
            continue

        # Only exact ID equality can identify an existing linked product.
        linked = next((z for z in services
                       if z.get("supplier") == "smmxserver"
                       and str(z.get("supplier_service_id") or "").strip() == sid), None)

        try:
            rate_usd = float(provider.get("rate"))
            if rate_usd <= 0 or fx <= 0:
                raise ValueError("Invalid provider rate or exchange rate")
            cost_egp = round(rate_usd * fx, 4)
            min_num = float(provider.get("min"))
            max_num = float(provider.get("max"))
            if (not min_num.is_integer() or not max_num.is_integer()
                    or min_num < 1 or max_num < min_num):
                raise ValueError("Invalid provider limits")
            minimum, maximum = int(min_num), int(max_num)
        except (TypeError, ValueError, OverflowError):
            skipped += 1
            if linked:
                linked["hidden"] = True
                linked["needs_review"] = True
                linked["api_enabled"] = False
            continue

        raw_name = str(provider.get("name") or f"Provider service {sid}").strip()
        raw_category = str(provider.get("category") or "").strip()
        raw_type = str(provider.get("type") or "Default").strip()
        name = ar_service_text(raw_name)[:80]
        platform, raw_sub = _provider_platform_guess(provider)
        if not platform:
            platform = "خدمات أخرى"
            raw_sub = ar_service_text(raw_category or raw_type or "خدمات")
        if platform not in PLAT_EMOJI and platform not in custom:
            custom[platform] = "📦"
            custom_changed = True
        sub = ar_service_text(raw_sub)[:40]
        average_time = str(provider.get("average_time") or "").strip()
        service_kind = "custom_comments" if raw_type.strip().lower() in ("custom comments", "custom comment", "comments", "comment") else ("default" if raw_type.strip().lower() == "default" else "unsupported")
        supported_default = service_kind in ("default", "custom_comments")

        if linked:
            # Preserve deliberate admin hiding; clear only import/review hiding
            # after a verified, supported provider record is restored.
            was_review_hidden = bool(linked.get("needs_review") or linked.get("supplier_id_unverified"))
            was_hidden = bool(linked.get("hidden"))
            linked.update({
                "name": name,
                "platform": platform,
                "sub": sub,
                "supplier_provider_name": raw_name,
                "supplier_provider_category": raw_category,
                "supplier_rate_usd": rate_usd,
                "cost": cost_egp,
                "min": minimum,
                "max": maximum,
                "desc": supplier_service_description(provider),
                "supplier_provider_description": supplier_service_description(provider),
                "provider_type": raw_type,
                "refill": bool(provider.get("refill", False)),
                "cancel": bool(provider.get("cancel", False)),
                "api_enabled": supported_default,
                "supplier_catalog_verified_at": fetched_at,
            })
            linked.pop("supplier_id_unverified", None)
            if average_time:
                linked["average_time"] = average_time
            else:
                linked.pop("average_time", None)
            if linked.get("supplier_price_mode") != "manual":
                linked["price"] = supplier_sale_price(cost_egp, minimum_profit=minimum_profit)
                linked["supplier_price_mode"] = "auto"
                price_updated += 1
            if supported_default:
                linked["needs_review"] = False
                linked["hidden"] = False if was_review_hidden else was_hidden
                if was_review_hidden:
                    activated += 1
            else:
                linked["hidden"] = True
                linked["needs_review"] = True
            continue

        sale_price = supplier_sale_price(cost_egp, minimum_profit=minimum_profit)
        new_service = {
            "id": str(next_id),
            "name": name,
            "platform": platform,
            "sub": sub,
            "price": sale_price,
            "cost": cost_egp,
            "supplier_rate_usd": rate_usd,
            "min": minimum,
            "max": maximum,
            "desc": supplier_service_description(provider),
            "supplier_provider_description": supplier_service_description(provider),
            "hidden": not supported_default,
            "supplier": "smmxserver",
            "supplier_service_id": sid,
            "supplier_provider_name": raw_name,
            "supplier_provider_category": raw_category,
            "supplier_price_mode": "auto",
            "provider_type": raw_type,
            "refill": bool(provider.get("refill", False)),
            "cancel": bool(provider.get("cancel", False)),
            "api_enabled": supported_default,
            "needs_review": not supported_default,
            "supplier_catalog_verified_at": fetched_at,
        }
        if average_time:
            new_service["average_time"] = average_time
        services.append(new_service)
        next_id += 1
        added += 1

    if custom_changed:
        save_custom(custom)
    save_services(services)

    # A clean catalog rebuild must not inherit old hidden/deleted category flags,
    # otherwise freshly imported services can remain invisible to customers.
    if replace_all:
        save_hidden([])
        save_hidden_subs([])
        save_deleted([])

    if REDIS_DOWN or not redis:
        raise RuntimeError("تعذر حفظ كتالوج المنتجات في قاعدة البيانات. لم يتم تأكيد نجاح الاستيراد.")

    # Verify the persisted product list, not only the in-process cache.
    try:
        stored = _db_backend_get("topreach:services")
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8")
        if isinstance(stored, str):
            stored = json.loads(stored)
        expected_ids = [str(x.get("supplier_service_id") or "") for x in services]
        actual_ids = [str(x.get("supplier_service_id") or "") for x in stored] if isinstance(stored, list) else []
        if not isinstance(stored, list) or len(stored) != len(services) or actual_ids != expected_ids:
            raise RuntimeError("Persisted product catalog does not match the imported catalog.")

        # Verify saved limits and provider descriptions for every linked service.
        expected_by_id = {
            str(row.get("service") or "").strip(): row
            for row in catalog
            if isinstance(row, dict) and str(row.get("service") or "").strip()
        }
        for saved in stored:
            sid = str(saved.get("supplier_service_id") or "").strip()
            provider = expected_by_id.get(sid)
            if not provider:
                continue
            try:
                saved_min, saved_max = int(saved.get("min")), int(saved.get("max"))
                provider_min, provider_max = int(provider.get("min")), int(provider.get("max"))
            except (TypeError, ValueError, OverflowError):
                raise RuntimeError("Invalid saved/provider limits for service " + sid)
            if saved_min != provider_min or saved_max != provider_max:
                raise RuntimeError("Saved limits differ from live provider limits for service " + sid)
            provider_desc = supplier_service_description(provider)
            saved_desc = str(saved.get("supplier_provider_description") or "").strip()[:1500]
            if saved_desc != provider_desc:
                raise RuntimeError("Saved description differs from live provider description for service " + sid)
    except Exception as exc:
        REDIS_DOWN = True
        raise RuntimeError("فشل التحقق من حفظ المنتجات فعليًا في قاعدة البيانات؛ لم نعلن اكتمال الاستيراد. " + type(exc).__name__)

    cfg["default_margin_pct"] = 0.0
    cfg["minimum_profit_per_1000"] = 3.0
    cfg["api_minimum_profit_per_1000"] = 2.0
    cfg["bulk_imported_at"] = int(time.time())
    save_supplier_cfg(cfg)
    if REDIS_DOWN:
        raise RuntimeError("تم حفظ المنتجات لكن تعذر حفظ إعدادات المزامنة؛ راجع اتصال قاعدة البيانات.")
    return added, skipped, 0, activated, len(catalog), price_updated, auto_linked, removed_service_count, refunded_removed_orders

def api_settings_text():
    cfg = supplier_cfg(); mode = cfg.get("mode", "manual")
    key_state = "✅ محفوظ" if cfg.get("api_key") else "❌ غير مضاف"
    tested = "✅ تم الاختبار" if cfg.get("tested_at") else "لم يتم الاختبار بعد"
    bal = cfg.get("balance")
    bal_txt = f"\n💳 رصيد المورد: {esc(bal)} {esc(cfg.get('currency','USD'))}" if bal is not None else ""
    fx = cfg.get("usd_egp", 0)
    fx_mode = "تلقائي يومي (سعر السوق)" if cfg.get("usd_egp_auto") else "يدوي"
    fx_updated = int(cfg.get("usd_egp_updated_at", 0) or 0)
    fx_time = time.strftime("%Y-%m-%d", time.gmtime(fx_updated)) if fx_updated else "غير متاح"
    return ("🔌 <b>إدارة المورد - SMMXServer</b>\n\n"
            f"🔑 API Key: {key_state}\n🌐 API URL: <code>{SMMXServer_URL}</code>\n"
            f"💱 سعر الدولار بالجنيه: {esc(fx) if fx else 'غير محدد'} ({fx_mode})\n"
            f"🗓 آخر تحديث لسعر الصرف: {fx_time}\n"
            f"🧾 المصدر: <a href='https://www.exchangerate-api.com'>ExchangeRate-API</a>\n"
            f"🧪 حالة الاتصال: {tested}{bal_txt}\n"
            f"📈 تسعير البوت: تكلفة المورد + 3 ج / 1000 | API: تكلفة المورد + 2 ج / 1000\n"
            f"⚙️ وضع التشغيل الحالي: {'🤖 تلقائي' if mode == 'automatic' else '🖐 يدوي'}\n\n"
            "ملحوظة: اختبار الاتصال وجلب الخدمات لا يرسلان أي طلبات شراء. خدمات المورد غير Default تظل مخفية لحين دعم حقول إدخالها بشكل صحيح.")
def api_settings_kb():
    cfg=supplier_cfg(); mode=cfg.get("mode","manual")
    return [[{"text":"🔑 إضافة / تغيير API Key","callback_data":"api_set_key"}],
            [{"text":"🧪 اختبار الاتصال والرصيد","callback_data":"api_test"},{"text":"📥 جلب خدمات المورد","callback_data":"api_fetch"}],
            [{"text":"⚡ استيراد كل الخدمات تلقائيًا","callback_data":"api_import_all"}],
            [{"text":"🧭 تقرير مطابقة الخدمات غير المربوطة","callback_data":"match_report:0"}],
            [{"text":"🔄 تفعيل / تحديث سعر الدولار تلقائيًا","callback_data":"api_auto_fx"}],
            [{"text":"💱 تحديد سعر الدولار يدويًا","callback_data":"api_set_fx"}],
            [{"text":"🖐 تشغيل يدوي" + (" ✅" if mode=="manual" else ""),"callback_data":"api_mode:manual"},{"text":"🤖 تشغيل تلقائي" + (" ✅" if mode=="automatic" else ""),"callback_data":"api_mode:automatic"}],
            [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]]
def api_services_page(page=0):
    catalog=db_get("topreach:supplier:smmxserver:services", [])
    if not isinstance(catalog,list): catalog=[]
    size=12; start=page*size; chunk=catalog[start:start+size]
    kb=[]
    for x in chunk:
        sid=str(x.get("service","")); name=ar_service_text(x.get("name","خدمة"))[:36]
        kb.append([{"text":f"#{sid} {name}","callback_data":f"api_svc:{sid}"}])
    nav=[]
    if page>0: nav.append({"text":"⬅ السابق","callback_data":f"api_page:{page-1}"})
    if start+size<len(catalog): nav.append({"text":"التالي ➡","callback_data":f"api_page:{page+1}"})
    if nav: kb.append(nav)
    kb.append([{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}])
    return kb, f"📥 <b>خدمات SMMXServer</b>\nإجمالي الخدمات المحفوظة: {len(catalog)}\nاختر خدمة لعرض تفاصيلها وربطها بمتجرك.\nالصفحة: {page+1}"
def main_menu_kb():
    return [
        [{"text": "🚀 خدمات التزويد", "callback_data": "menu_services"}],
        [{"text": "💰 شحن رصيد", "callback_data": "menu_topup"}, {"text": "👤 حسابي", "callback_data": "account_back"}],
        [{"text": "📋 طلباتي", "callback_data": "menu_orders"}, {"text": "🔌 قسم API", "callback_data": "menu_api"}],
        [{"text": "💱 العملة", "callback_data": "currency_menu"}],
        [{"text": "✈️ قناة Telegram الرسمية", "url": "https://t.me/TopReachPanel"}, {"text": "📘 صفحة Facebook الرسمية", "url": "https://www.facebook.com/TopReachPanel"}],
        [{"text": "🆘 الدعم", "url": SUPPORT_URL}],
    ]
BOTTOM_KB = {"keyboard": [[{"text": "🏠 القائمة"}, {"text": "💰 شحن رصيد"}, {"text": "📋 طلباتي"}], [{"text": "👤 حسابي"}, {"text": "🌐 تابعنا"}], [{"text": "🔌 قسم API"}, {"text": "🆘 الدعم"}]], "resize_keyboard": True, "is_persistent": True}
BOTTOM_TEXTS = {"🏠 القائمة", "القائمة", "🚀 خدمات التزويد", "خدمات التزويد", "📋 طلباتي", "طلباتي", "💰 شحن رصيد", "شحن رصيد", "👤 حسابي", "حسابي", "🌐 تابعنا", "تابعنا", "🔌 قسم API", "قسم API", "API", "🆘 الدعم", "الدعم", "🏠 Menu", "Menu", "💰 Add Funds", "Add Funds", "📋 My Orders", "My Orders", "👤 My Account", "My Account", "🌐 Follow us", "Follow us", "🔌 API", "🆘 Support", "Support", "🌐 Language", "🌐 اللغة / Language", "💱 Currency", "💱 العملة"}
def _full_width_inline_keyboard(kb):
    # Telegram inline buttons size themselves from their labels. Apply the
    # same balanced spacing centrally to every inline menu in the bot.
    if not kb:
        return kb
    result = []
    for row in kb:
        new_row = []
        for button in row:
            if not isinstance(button, dict):
                new_row.append(button)
                continue
            item = dict(button)
            if "text" in item and isinstance(item["text"], str):
                label = item["text"].strip()
                # Isolate RTL/LTR text so Arabic labels stay visually centered
                # inside Telegram buttons; use only light symmetric padding to
                # avoid pushing long section/product names outside the button.
                item["text"] = f"\u2002\u2068{label}\u2069\u2002"
            new_row.append(item)
        result.append(new_row)
    return result

def send(cid, text, kb=None, bottom=False):
    lang = user_lang(str(cid))
    text = tr_text(text, lang)
    kb = _full_width_inline_keyboard(tr_keyboard(kb, lang))
    d = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if kb: d["reply_markup"] = {"inline_keyboard": kb}
    if bottom: d["reply_markup"] = customer_bottom_keyboard(str(cid))
    response = tg("sendMessage", d)
    try:
        if response is None:
            print("[TG_SEND_ERROR] no_http_response", flush=True)
            return
        try:
            payload = response.json()
        except Exception:
            payload = {}
        if response.status_code != 200 or not isinstance(payload, dict) or not payload.get("ok"):
            description = str(payload.get("description", "non_json_response"))[:300] if isinstance(payload, dict) else "invalid_response"
            print(f"[TG_SEND_ERROR] status={response.status_code} ok={payload.get('ok') if isinstance(payload, dict) else 'unknown'} description={description}", flush=True)
    except Exception as exc:
        print("[TG_SEND_ERROR] response_check_failed=" + type(exc).__name__, flush=True)
def edit(cid, mid, text, kb=None):
    # Move every new screen to the end of the chat instead of editing an
    # old message in place. This keeps the active menu visible without
    # scrolling through newer/older conversation messages.
    lang = user_lang(str(cid))
    text = tr_text(text, lang)
    kb = _full_width_inline_keyboard(tr_keyboard(kb, lang))
    d = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if kb is not None: d["reply_markup"] = {"inline_keyboard": kb}
    sent = tg("sendMessage", d)
    try:
        if not sent or sent.status_code != 200 or not sent.json().get("ok"):
            fallback = {"chat_id": cid, "message_id": mid, "text": text, "parse_mode": "HTML"}
            if kb is not None: fallback["reply_markup"] = {"inline_keyboard": kb}
            return tg("editMessageText", fallback)
    except Exception:
        fallback = {"chat_id": cid, "message_id": mid, "text": text, "parse_mode": "HTML"}
        if kb is not None: fallback["reply_markup"] = {"inline_keyboard": kb}
        return tg("editMessageText", fallback)
    tg("deleteMessage", {"chat_id": cid, "message_id": mid})
    return sent

# --- Customer language support (Arabic / English) ---
def user_lang(uid):
    # Respect the saved language for every account, including admins/moderators.
    # Accounts without a preference continue to use Arabic by default.
    return "en" if get_user(str(uid)).get("language") == "en" else "ar"

def tr_text(value, lang):
    if lang != "en" or not isinstance(value, str):
        return value
    replacements = [
        ("🏠 <b>القائمة - اختر المنصة:</b>", "🏠 <b>Menu - Choose a platform:</b>"),
        ("🚀 <b>خدمات التزويد - اختر المنصة:</b>", "🚀 <b>Services - Choose a platform:</b>"),
        ("🛒 <b>المتجر فاضي</b>", "🛒 <b>The store is currently empty.</b>"),
        ("💰 <b>شحن رصيد</b>", "💰 <b>Add Funds</b>"),
        ("اختار وسيلة الشحن:", "Choose a payment method:"),
        ("👤 <b>حسابك</b>", "👤 <b>Your Account</b>"),
        ("💰 <b>رصيدك:</b>", "💰 <b>Balance:</b>"),
        ("🔒 الرصيد المحجوز:", "🔒 Held balance:"),
        ("تقدر تشتري بيه أي خدمة من خدمات التزويد", "You can use your balance to purchase any service."),
        ("⏳ <b>طلبات معلقة:</b>", "⏳ <b>Pending orders:</b>"),
        ("✅ <b>طلبات مكتملة:</b>", "✅ <b>Completed orders:</b>"),
        ("📦 مفيش طلبات.", "📦 You have no orders yet."),
        ("⬅ القائمة الرئيسية", "⬅ Main menu"),
        ("⬅ المنصات", "⬅ Platforms"),
        ("⬅ السابق", "⬅ Previous"),
        ("التالي ➡", "Next ➡"),
        ("🌐 تابع TopReach على منصاتنا الرسمية:", "🌐 Follow TopReach on our official channels:"),
        ("اختر المنصة لفتح صفحتنا الرسمية.", "Choose a platform to visit our official page."),
        ("✈️ قناة Telegram الرسمية", "✈️ Official Telegram Channel"),
        ("📘 صفحة Facebook الرسمية", "📘 Official Facebook Page"),
        ("🆘 للتواصل مع", "🆘 Contact "),
        ("استخدم القائمة بالأسفل.", "Use the menu below."),
        ("👋 أهلاً بيك في <b>TopReach</b>", "👋 Welcome to <b>TopReach</b>"),
        ("تم استلام بيانات عملية الدفع بنجاح!", "Your payment details have been received!"),
        ("جاري مراجعة التحويل والتأكد من استلام المبلغ.", "Your transfer is being reviewed and verified."),
        ("سيتم تنفيذ طلبك بعد تأكيد الدفع من فريق TopReach.", "Your order will be processed after TopReach confirms the payment."),
        ("شكراً لثقتك بنا", "Thank you for choosing us"),
        ("ابعت الرابط المطلوب للخدمة", "Send the link required for this service"),
        ("اكتب الكمية", "Enter the quantity"),
        ("📋 <b>تأكيد الطلب</b>", "📋 <b>Confirm Order</b>"),
        ("📊 الكمية:", "📊 Quantity:"),
        ("💰 الإجمالي:", "💰 Total:"),
        ("✅ تأكيد", "✅ Confirm"),
        ("❌ إلغاء", "❌ Cancel"),
        ("🟣 فودافون كاش", "🟣 Vodafone Cash"),
        ("🟢 اتصالات كاش", "🟢 Etisalat Cash"),
        ("💰 شحن رصيد", "💰 Add Funds"),
        ("👤 حسابي", "👤 My Account"),
        ("📋 طلباتي", "📋 My Orders"),
        ("🏠 القائمة", "🏠 Menu"),
        ("🌐 اللغة / Language", "🌐 Language"),
        ("🔌 قسم API", "🔌 API"),
        ("🆘 الدعم", "🆘 Support"),
        ("منصات أخرى", "Other Platforms"),
        ("خدمة تزويد", "Growth Service"),
        ("اختر القسم", "Choose a category"),
        ("اختار القسم", "Choose a category"),
        ("اختر الخدمة", "Choose a service"),
        ("اختار الخدمة", "Choose a service"),
        ("اختر المنصة", "Choose a platform"),
        ("اختار المنصة", "Choose a platform"),
        ("لا توجد خدمات", "No services available"),
        ("لا توجد أقسام", "No categories available"),
        ("لا توجد منتجات", "No products available"),
        ("لم يتم العثور على خدمات", "No services were found"),
        ("لم يتم العثور على منتجات", "No products were found"),
        ("تفاصيل الخدمة", "Service Details"),
        ("تفاصيل الطلب", "Order Details"),
        ("كود الخدمة", "Service ID"),
        ("اسم الخدمة", "Service Name"),
        ("المنصة", "Platform"),
        ("القسم", "Category"),
        ("السعر", "Price"),
        ("سعر الخدمة", "Service Price"),
        ("الكمية", "Quantity"),
        ("الرصيد", "Balance"),
        ("الحالة", "Status"),
        ("رابط الخدمة", "Service Link"),
        ("الرابط", "Link"),
        ("الحد الأدنى", "Minimum"),
        ("الحد الأقصى", "Maximum"),
        ("الحد الادنى", "Minimum"),
        ("الحد الاقصى", "Maximum"),
        ("أرسل", "Send"),
        ("ابعت", "Send"),
        ("من فضلك", "Please"),
        ("برجاء", "Please"),
        ("يرجى", "Please"),
        ("تم بنجاح", "Successfully completed"),
        ("تم الحفظ", "Saved"),
        ("تم الإلغاء", "Cancelled"),
        ("تم حذف", "Deleted"),
        ("تم إضافة", "Added"),
        ("تم تحديث", "Updated"),
        ("حدث خطأ", "An error occurred"),
        ("خطأ", "Error"),
        ("غير متاح", "Unavailable"),
        ("غير موجود", "Not found"),
        ("جاري التحميل", "Loading"),
        ("جاري التنفيذ", "Processing"),
        ("قيد التنفيذ", "In progress"),
        ("مكتمل", "Completed"),
        ("ملغي", "Cancelled"),
        ("معلق", "Pending"),
        ("انتظر", "Please wait"),
        ("ثواني", "seconds"),
        ("دقيقة", "minute"),
        ("دقائق", "minutes"),
        ("ساعة", "hour"),
        ("ساعات", "hours"),
        ("يوم", "day"),
        ("أيام", "days"),
        ("اختر طريقة الدفع", "Choose a payment method"),
        ("وسيلة الدفع", "Payment method"),
        ("رقم الطلب", "Order ID"),
        ("رقم العملية", "Transaction ID"),
        ("إضافة رصيد", "Add balance"),
        ("شحن المحفظة", "Wallet top-up"),
        ("المبلغ", "Amount"),
        ("إجمالي السعر", "Total price"),
        ("تأكيد الطلب", "Confirm order"),
        ("هل أنت متأكد", "Are you sure"),
        ("العودة", "Back"),
        ("رجوع", "Back"),
        ("الرئيسية", "Home"),
        ("إدارة المنتجات", "Product Management"),
        ("إدارة الخدمات", "Service Management"),
        ("إدارة الطلبات", "Order Management"),
        ("إدارة المستخدمين", "User Management"),
        ("لوحة التحكم", "Dashboard"),
        ("إضافة خدمة", "Add Service"),
        ("تعديل الخدمة", "Edit Service"),
        ("حذف الخدمة", "Delete Service"),
        ("إخفاء الخدمة", "Hide Service"),
        ("إظهار الخدمة", "Show Service"),
        ("تحديث الخدمات", "Refresh Services"),
        ("تحديث الأسعار", "Update Prices"),
        ("تابعنا", "Follow us"),
        ("الدعم الفني", "Technical Support"),
        ("تواصل معنا", "Contact us"),
    ]
    out = value
    # Complete English rendering for the customer-facing service card.
    # These are applied only for English accounts; Arabic output stays untouched.
    card_phrases = [
        ("💰 <b>السعر لكل 1000:</b>", "💰 <b>Price per 1,000:</b>"),
        ("📊 <b>الحد:</b>", "📊 <b>Quantity limits:</b>"),
        ("⏱ <b>متوسط وقت التنفيذ:</b>", "⏱ <b>Average completion time:</b>"),
        ("📝 <b>الوصف:</b>", "📝 <b>Description:</b>"),
        ("📌 <b>ملاحظات هامة:</b>", "📌 <b>Important notes:</b>"),
        ("🆔 <b>كود الخدمة:</b>", "🆔 <b>Service ID:</b>"),
        ("📱 <b>المنصة:</b>", "📱 <b>Platform:</b>"),
        ("📂 <b>القسم:</b>", "📂 <b>Category:</b>"),
        ("⚠ تأكد من صحة الرابط قبل الطلب.", "⚠ Make sure the link is correct before placing an order."),
        ("لا تقم بتقديم طلب آخر على نفس الرابط حتى يتم إكمال الطلب الحالي بالكامل.", "Do not place another order for the same link until the current order has been fully completed."),
        ("إذا واجهت أي مشاكل، يرجى الاتصال بفريق الدعم لدينا للحصول على المساعدة.", "If you encounter any issues, please contact our support team for assistance."),
        ("لا تطلب محتوىً لحسابات خاصة أو روابط خاصة. لن تتم معالجة طلبات المحتوى الخاص، وقد لا تكون مؤهلة للاسترداد.", "Do not order content for private accounts or private links. Private-content orders will not be processed and may not be eligible for a refund."),
        ("لأي استفسار، يُرجى التواصل مع ", "For any inquiries, please contact "),
        ("خدمة تزويد متاحة عبر TopReach.", "Growth service available through TopReach."),
        ("السعر لكل 1000", "Price per 1,000"),
        ("متوسط وقت التنفيذ", "Average completion time"),
        ("الدعم", "Support"),
        (" جنيه", " EGP"),
        (" ج", " EGP"),
        (" ساعة", " hour"),
        (" ساعات", " hours"),
        (" دقيقة", " minute"),
        (" أيام", " days"),
        (" ألف", " thousand"),
        (" يوم", " day"),
    ]
    for old, new in card_phrases:
        out = out.replace(old, new)
    out = re.sub(r"من\s+(\d+)\s+لـ\s+(\d+)", r"\1 to \2", out)
    out = out.replace(" و", " and ")
    out = re.sub(r"(?<!\d)1 minute\b", "1 minute", out)
    out = re.sub(r"(?<!\d)([2-9]\d*|0) minute\b", r"\1 minutes", out)
    for old, new in replacements:
        out = out.replace(old, new)
    # Translate known platform names without changing supplier IDs or catalog data.
    for ar, en in [("إنستجرام","Instagram"),("تيك توك","TikTok"),("فيسبوك","Facebook"),("يوتيوب","YouTube"),("تليجرام","Telegram"),("إكس","X"),("كواي","Kwai"),("ثريدز","Threads"),("سبوتيفاي","Spotify"),("ساوند كلاود","SoundCloud"),("سناب شات","Snapchat"),("ديسكورد","Discord"),("بينتريست","Pinterest"),("لينكد إن","LinkedIn"),("ريديت","Reddit")]:
        out = out.replace(ar, en)
    # Reverse common Arabic service labels for English-speaking customers.
    for ar, en in [("متابعين","Followers"),("متابع","Follower"),("مشتركين","Subscribers"),("مشترك","Subscriber"),("إعجابات","Likes"),("إعجاب","Like"),("مشاهدات","Views"),("مشاهدة","View"),("تعليقات","Comments"),("تعليق","Comment"),("مشاركات","Shares"),("مشاركة","Share"),("أعضاء","Members"),("عضو","Member"),("بدون تعويض","No Refill"),("بدون نقص","No Drop"),("الحد الأقصى","Max"),("الحد الأدنى","Min"),("جودة عالية","High Quality"),("عالمي","Worldwide"),("فوري","Instant"),("مخفي","Hidden"),("أيام","Days"),("يوميًا","Daily"),("سريع","Fast"),("اقتصادي","Cheap"),("مميز","Premium"),("قائمة تشغيل","Playlist"),("تشغيلات","Plays"),("تشغيل","Play"),("جديد","New"),("حقيقيين","Real"),("افتراضي","Default")]:
        out = out.replace(ar, en)
    return out

def tr_keyboard(kb, lang):
    if not kb or lang != "en":
        return kb
    result = []
    for row in kb:
        new_row = []
        for button in row:
            if not isinstance(button, dict):
                new_row.append(button)
                continue
            item = dict(button)
            if "text" in item:
                item["text"] = tr_text(item["text"], lang)
            new_row.append(item)
        result.append(new_row)
    return result

def customer_bottom_keyboard(uid):
    if user_lang(uid) == "en":
        rows = [[{"text":"🏠 Menu"},{"text":"💰 Add Funds"},{"text":"📋 My Orders"}],
                [{"text":"🔎 Search Services"},{"text":"👤 My Account"}],
                [{"text":"🌐 Follow us"}],
                [{"text":"💱 Currency"}],
                [{"text":"🌐 Language"}],
                [{"text":"🔌 API"},{"text":"🆘 Support"}]]
    else:
        rows = [[{"text":"🏠 القائمة"},{"text":"💰 شحن رصيد"},{"text":"📋 طلباتي"}],
                [{"text":"🔎 بحث عن خدمة"},{"text":"👤 حسابي"}],
                [{"text":"🌐 تابعنا"}],
                [{"text":"💱 العملة"}],
                [{"text":"🌐 اللغة / Language"}],
                [{"text":"🔌 قسم API"},{"text":"🆘 الدعم"}]]
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}

def language_menu(cid):
    send(cid, "🌐 <b>اختر لغة البوت / Choose your language</b>",
         [[{"text":"🇪🇬 العربية","callback_data":"lang_set:ar"},
           {"text":"🇬🇧 English","callback_data":"lang_set:en"}],
          [{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]])

def service_provider_kind(s):
    raw = str(s.get("provider_type", s.get("api_type", "Default")) or "Default").strip().lower()
    if raw in ("custom comments", "custom comment", "comments", "comment"):
        return "custom_comments"
    return "default" if raw == "default" else "unsupported"

def service_input_type(s):
    return "username" if str(s.get("input_type", "link")).lower() in ("username", "id", "user", "identifier") else "link"

def normalize_custom_comments(value):
    if not isinstance(value, str):
        return []
    return [line.strip() for line in value.splitlines() if line.strip()]

def service_input_prompt(s):
    pl = canonical_platform(s.get("platform", ""))
    if service_input_type(s) == "username":
        return "🆔 ابعت المعرف أو اسم المستخدم المطلوب للخدمة (بدون رابط).\nمثال: @username أو 123456789"
    examples = {
        "Facebook": "https://www.facebook.com/username",
        "Instagram": "https://www.instagram.com/username/",
        "TikTok": "https://www.tiktok.com/@username",
        "YouTube": "https://www.youtube.com/@channel",
        "Telegram": "https://t.me/username",
        "Twitter": "https://x.com/username",
        "Kwai": "https://www.kwai.com/@username",
        "Threads": "https://www.threads.net/@username",
        "Spotify": "https://open.spotify.com/artist/ID",
        "SoundCloud": "https://soundcloud.com/username",
        "Snapchat": "https://www.snapchat.com/add/username",
        "Twitch": "https://www.twitch.tv/username",
        "Discord": "https://discord.gg/invite",
        "Pinterest": "https://www.pinterest.com/username/",
        "LinkedIn": "https://www.linkedin.com/in/username/",
        "Reddit": "https://www.reddit.com/user/username/"
    }
    example = examples.get(pl, "https://www.example.com/username")
    return f"🔗 ابعت رابط {esc(ar_platform(pl))} صحيح يبدأ بـ https://\n\nمثال:\n{example}"
def format_average_time(value):
    """Format supplier average-time values for Arabic display; numeric values are minutes."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    import re
    # Supplier APIs commonly return a plain minute count (for example, 539).
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        total_minutes = int(float(raw))
    else:
        text_value = raw.lower()
        units = {
            "day": 1440, "days": 1440, "d": 1440,
            "hour": 60, "hours": 60, "hr": 60, "hrs": 60, "h": 60,
            "minute": 1, "minutes": 1, "min": 1, "mins": 1, "m": 1,
        }
        matches = re.findall(r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m)\b", text_value)
        if not matches:
            return raw
        total_minutes = sum(int(float(amount) * units[unit]) for amount, unit in matches)
    if total_minutes <= 0:
        return raw
    days, remainder = divmod(total_minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days} يوم" if days == 1 else f"{days} أيام")
    if hours:
        parts.append(f"{hours} ساعة" if hours == 1 else f"{hours} ساعات")
    if minutes:
        parts.append(f"{minutes} دقيقة" if minutes == 1 else f"{minutes} دقيقة")
    return " و".join(parts) if parts else "أقل من دقيقة"
def service_card(s, uid=None):
    currency = user_currency(uid) if uid is not None else "EGP"
    shown_price = money(s.get("price", 0), currency)
    # For SMMXServer, use the supplier's description when present.
    # The TopReach sentence is only a display fallback when the supplier has no description.
    internal_markers = ("خدمة مستوردة", "smmxserver", "زيادة سعر افتراضية", "معرف المورد")
    admin_desc = str(s.get("admin_description") or "").strip()
    if admin_desc:
        desc = admin_desc
    elif s.get("supplier") == "smmxserver":
        provider_desc = str(s.get("supplier_provider_description") or "").strip()
        local_desc = str(s.get("desc") or "").strip()
        if not provider_desc and local_desc and not any(marker.lower() in local_desc.lower() for marker in internal_markers):
            provider_desc = local_desc
        desc = provider_desc
    else:
        desc = str(s.get("desc") or "").strip()
        if any(marker.lower() in desc.lower() for marker in internal_markers):
            desc = ""
    # Only expose a provider code when this exact ID exists in a freshly fetched
    # SMMXServer catalog. Legacy/local IDs must never be presented as supplier IDs.
    service_code = str(s.get("supplier_service_id") or "").strip()
    verified_provider_code = (
        s.get("supplier") == "smmxserver"
        and not s.get("supplier_id_unverified")
        and service_code
        and supplier_service_is_current(service_code)
    )
    code_line = f"🆔 <b>كود الخدمة:</b> <code>{esc(service_code)}</code>\n" if verified_provider_code else ""
    average_time = format_average_time(s.get("average_time"))
    average_time_line = f"⏱ <b>متوسط وقت التنفيذ:</b> {esc(average_time)}\n" if average_time else ""
    return f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(s['name'])}</b>\n━━━━━━━━━━━━━━\n\n{code_line}📱 <b>المنصة:</b> {esc(ar_platform(s['platform']))}\n📂 <b>القسم:</b> {esc(s.get('sub', ''))}\n💰 <b>السعر لكل 1000:</b> {esc(shown_price)}\n📊 <b>الحد:</b> من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}\n{average_time_line}\n📝 <b>الوصف:</b>\n{esc(desc or "خدمة تزويد متاحة عبر TopReach.")}\n\n⚠ تأكد من صحة الرابط قبل الطلب.\n\n📌 <b>ملاحظات هامة:</b>\n• لا تقم بتقديم طلب آخر على نفس الرابط حتى يتم إكمال الطلب الحالي بالكامل.\n• إذا واجهت أي مشاكل، يرجى الاتصال بفريق الدعم لدينا للحصول على المساعدة.\n• لا تطلب محتوىً لحسابات خاصة أو روابط خاصة. لن تتم معالجة طلبات المحتوى الخاص، وقد لا تكون مؤهلة للاسترداد.\n\nلأي استفسار، يُرجى التواصل مع {support_link()}."
@log_slow("platform_menu_build")
def plats_kb(prefix="plat:"):
    kb = []; row = []
    services = get_services()
    counts = {}
    visible_counts = {}
    set_hidden_subs = set(get_hidden_subs())
    platforms = list(PLAT_EMOJI.keys())
    platform_set = set(platforms)
    for item in services:
        p = item.get("platform", "")
        if not p: continue
        counts[p] = counts.get(p, 0) + 1
        if p not in platform_set:
            platforms.append(p)
            platform_set.add(p)
        if not item.get("hidden") and f"{p}|{item.get('sub', '')}" not in set_hidden_subs:
            visible_counts[p] = visible_counts.get(p, 0) + 1
    hidden_plats = set(get_hidden())
    custom_plats = get_custom()
    for p in custom_plats:
        if p not in platform_set:
            platforms.append(p)
            platform_set.add(p)
    deleted = set(get_deleted())
    for p in platforms:
        if p in hidden_plats or p in deleted: continue
        all_count = counts.get(p, 0)
        if prefix == "plat:":
            cnt = visible_counts.get(p, 0)
            if cnt == 0: continue
        else:
            cnt = all_count
        # Telegram sizes inline buttons from their text; add balanced
        # em-space padding so the two-column grid uses more of the message width.
        button_label = f"{plat_emoji(p)} {ar_platform(p)} ({cnt})"
        row.append({"text": button_label, "callback_data": f"{prefix}{p}"})
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    return kb

def admin_products_page(page=0):
    # Paginate platform buttons in the admin product manager, two platforms per row.
    all_rows = plats_kb("mplat:")
    per_page = 8
    total_pages = max(1, (len(all_rows) + per_page - 1) // per_page)
    page = max(0, min(int(page), total_pages - 1))
    kb = all_rows[page * per_page:(page + 1) * per_page]
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "⬅ السابق", "callback_data": f"admin_products_page:{page - 1}"})
        nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": "admin_products_page:0"})
        if page < total_pages - 1:
            nav.append({"text": "التالي ➡", "callback_data": f"admin_products_page:{page + 1}"})
        kb.append(nav)
    kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
    return kb

def customer_plats_page(page=0):
    # Keep the customer platform menu short enough to fit on a phone screen.
    all_rows = plats_kb()
    per_page = 8
    total_pages = max(1, (len(all_rows) + per_page - 1) // per_page)
    page = max(0, min(int(page), total_pages - 1))
    kb = all_rows[page * per_page:(page + 1) * per_page]
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "⬅ السابق", "callback_data": f"plats_page:{page - 1}"})
        nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": "plats_page:0"})
        if page < total_pages - 1:
            nav.append({"text": "التالي ➡", "callback_data": f"plats_page:{page + 1}"})
        kb.append(nav)
    return kb


def normalize_service_search(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    value = re.sub(r"[\u064b-\u065f\u0670]", "", value)
    value = value.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    value = re.sub(r"[^\w\u0600-\u06ff]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()

_SERVICE_SEARCH_ALIASES = (
    ("followers", "متابعين"), ("follower", "متابع"), ("likes", "لايكات"),
    ("like", "لايك"), ("views", "مشاهدات"), ("view", "مشاهدة"),
    ("comments", "تعليقات"), ("comment", "تعليق"), ("shares", "مشاركات"),
    ("share", "مشاركة"), ("subscribers", "مشتركين"), ("subscriber", "مشترك"),
    ("members", "اعضاء"), ("member", "عضو"), ("instagram", "انستجرام"),
    ("tiktok", "تيك توك"), ("facebook", "فيسبوك"), ("youtube", "يوتيوب"),
    ("telegram", "تليجرام"), ("whatsapp", "واتساب"), ("twitter", "اكس"),
    ("ريلز", "reels"), ("ستوري", "story"), ("قناه", "channel"),
)

def service_search_matches(query, service):
    q = normalize_service_search(query)
    if not q:
        return False
    local_id = str(service.get("id", "")).strip()
    supplier_id = str(service.get("supplier_service_id", "")).strip()
    if q.lstrip("#") in (normalize_service_search(local_id), normalize_service_search(supplier_id)):
        return True
    fields = [
        service.get("name", ""), service.get("platform", ""), ar_platform(service.get("platform", "")),
        service.get("sub", ""), service.get("desc", ""), service.get("admin_description", ""),
        service.get("supplier_provider_description", ""), service.get("provider_type", ""),
    ]
    haystack = normalize_service_search(" ".join(str(x or "") for x in fields))
    if q in haystack:
        return True
    # Expand individual English/Arabic keywords so mixed searches such as
    # "Instagram followers" also match catalog names stored in Arabic.
    variants = {q}
    for english, arabic in _SERVICE_SEARCH_ALIASES:
        en = normalize_service_search(english)
        ar = normalize_service_search(arabic)
        for variant in list(variants):
            if en in variant.split():
                variants.add(variant.replace(en, ar))
            if ar in variant.split():
                variants.add(variant.replace(ar, en))
    if any(variant and variant in haystack for variant in variants):
        return True
    return False

def customer_service_search_page(uid, cid, query, page=0, edit_mid=None):
    services = [
        x for x in get_services()
        if isinstance(x, dict) and not x.get("hidden")
        and not is_sub_hidden(x.get("platform", ""), x.get("sub", ""))
        and x.get("platform") not in set(get_hidden())
        and x.get("platform") not in set(get_deleted())
        and service_search_matches(query, x)
    ]
    services.sort(key=lambda x: (
        0 if normalize_service_search(query).lstrip("#") in (
            normalize_service_search(x.get("id", "")),
            normalize_service_search(x.get("supplier_service_id", "")),
        ) else 1,
        str(x.get("name", "")).lower()
    ))
    page_size = 8
    total_pages = max(1, (len(services) + page_size - 1) // page_size)
    page = max(0, min(int(page), total_pages - 1))
    save_state(uid, {"step": "service_search_results", "query": str(query)[:100], "page": page})
    kb = []
    for item in services[page * page_size:(page + 1) * page_size]:
        shown_price = money(item.get("price", 0), user_currency(uid))
        kb.append([{"text": f"{plat_emoji(item.get('platform', ''))} {str(item.get('name', 'خدمة'))[:45]} - {shown_price}/1000",
                   "callback_data": f"usrsearch_serv:{item.get('id')}"}])
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "⬅ السابق" if user_lang(uid) != "en" else "⬅ Previous", "callback_data": f"usrsearch_page:{page-1}"})
        nav.append({"text": f"{page+1}/{total_pages}", "callback_data": f"usrsearch_page:{page}"})
        if page < total_pages - 1:
            nav.append({"text": "التالي ➡" if user_lang(uid) != "en" else "Next ➡", "callback_data": f"usrsearch_page:{page+1}"})
        kb.append(nav)
    kb.append([{"text": "🔎 بحث جديد" if user_lang(uid) != "en" else "🔎 New search", "callback_data": "usrsearch_start"}])
    kb.append([{"text": "⬅ القائمة الرئيسية" if user_lang(uid) != "en" else "⬅ Main menu", "callback_data": "menu_home"}])
    if services:
        body = f"🔎 <b>نتائج البحث عن:</b> {esc(query)}\\nعدد النتائج: {len(services)}\\nالصفحة: {page+1}/{total_pages}" if user_lang(uid) != "en" else f"🔎 <b>Search results for:</b> {esc(query)}\\nResults: {len(services)}\\nPage: {page+1}/{total_pages}"
    else:
        body = f"❌ مفيش خدمات مطابقة لـ <b>{esc(query)}</b>." if user_lang(uid) != "en" else f"❌ No services matched <b>{esc(query)}</b>."
    if edit_mid is None:
        send(cid, body, kb)
    else:
        edit(cid, edit_mid, body, kb)

def customer_subs_page(pl, page=0):
    """Paginate a platform's customer-facing subcategories."""
    counts = {}
    hidden_subs = set(get_hidden_subs())
    for item in get_services():
        if item.get("platform") == pl and not item.get("hidden"):
            sub_name = item.get("sub", "")
            if sub_name and f"{pl}|{sub_name}" not in hidden_subs:
                counts[sub_name] = counts.get(sub_name, 0) + 1

    items = list(counts.items())
    per_page = 8
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    page = max(0, min(int(page), total_pages - 1))
    kb = []
    for sub, cnt in items[page * per_page:(page + 1) * per_page]:
        key = __import__("hashlib").sha1((str(pl) + "\0" + str(sub)).encode("utf-8")).hexdigest()[:12]
        kb.append([{"text": f"📂 {esc(sub)} ({cnt})", "callback_data": f"subk:{key}"}])

    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "⬅ السابق", "callback_data": f"platp:{pl}:{page - 1}"})
        nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": f"platp:{pl}:0"})
        if page < total_pages - 1:
            nav.append({"text": "التالي ➡", "callback_data": f"platp:{pl}:{page + 1}"})
        kb.append(nav)
    kb.append([{"text": "⬅ المنصات", "callback_data": "menu_services"}])
    return kb, page, total_pages, len(items)



# --- TopReach customer API: each user owns one API key and one shared wallet ---
import hashlib, secrets

API_KEY_PREFIX = "tr_live_"

def api_key_hash(raw):
    return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()

def api_user_by_key(raw):
    if not raw or not str(raw).startswith(API_KEY_PREFIX):
        return None
    digest = api_key_hash(raw)
    for uid in db_get("topreach:users", []):
        user = get_user(str(uid))
        saved = str(user.get("api_key_hash", ""))
        if saved and hmac.compare_digest(saved, digest):
            if user.get("api_enabled", True):
                return str(uid), user
            return None
    return None

def user_api_text(uid, show_key=False):
    user = get_user(uid)
    has_key = bool(user.get("api_key_hash"))
    saved_key = str(user.get("api_key", "") or "")
    key_line = ""
    if has_key and not saved_key:
        key_line = "\n\n⚠️ المفتاح الحالي أُنشئ قبل تحديث النظام ولا يمكن استرجاعه. أنشئ مفتاحًا جديدًا مرة واحدة."
    elif saved_key and show_key:
        key_line = "\n\n🔑 <b>مفتاح API الخاص بك:</b>\n<code>" + esc(saved_key) + "</code>"
    elif saved_key:
        key_line = "\n\n🔐 مفتاحك محفوظ داخل حسابك. اضغط «إظهار المفتاح» لعرضه أو «نسخ المفتاح» لنسخه."
    return (
        "🔌 <b>TopReach API</b>\n\n"
        f"الحالة: {'🟢 مفعّل' if has_key and user.get('api_enabled', True) else '⚪ غير مفعّل'}\n"
        f"💰 رصيد API: <b>{esc(money(user.get('topup', 0), user_currency(uid)))}</b>\n"
        "يتم استخدام نفس رصيد حسابك العادي؛ أي طلب من موقعك يُخصم من محفظتك هنا.\n\n"
        f"🔗 API URL:\n<code>{esc(request.host_url.rstrip('/') + '/api/v2')}</code>\n"
        "🔐 المصادقة: <code>key</code> أو <code>Authorization: Bearer</code>"
        + key_line
        + ("\n\n⚠️ إنشاء مفتاح جديد يلغي المفتاح القديم فورًا." if has_key else "\n\nلم تنشئ مفتاح API بعد.")
        + "\n\n💎 <b>ميزة مستخدمي API:</b> أسعار أقل لأصحاب المواقع والمنصات عند تنفيذ الطلبات عبر API."
    )

def user_api_kb(uid, show_key=False):
    user = get_user(uid)
    rows = []
    if user.get("api_key_hash"):
        if user.get("api_key"):
            rows.append([{"text":"🙈 إخفاء المفتاح" if show_key else "👁 إظهار المفتاح","callback_data":"api_hide" if show_key else "api_show"}])
            rows.append([{"text":"📋 نسخ المفتاح","copy_text":{"text":str(user.get("api_key"))}}])
        rows.append([{"text":"🔄 تغيير المفتاح (إلغاء القديم)","callback_data":"api_rotate_confirm"}])
    else:
        rows.append([{"text":"🔑 توليد مفتاح API الخاص بي","callback_data":"api_generate"}])
    rows.append([{"text":"🔄 تحديث الحالة والرصيد","callback_data":"api_status"}])
    rows.append([{"text":"⬅ حسابي","callback_data":"account_back"}])
    return rows

def api_json_error(message, code=400):
    return jsonify({"error": str(message)}), code

def api_order_for_user(uid, order_no):
    for order in get_list("topreach:all_orders"):
        if str(order.get("no")) == str(order_no) and str(order.get("uid")) == str(uid) and order.get("api_source"):
            return order
    return None

@app.route("/api/v2", methods=["GET", "POST"])
@app.route("/api/v2/", methods=["GET", "POST"])
def customer_smm_api():
    if request.method == "GET":
        return jsonify({"ok": True, "service": "TopReach API", "version": "2.0"})
    auth = request.headers.get("Authorization", "")
    raw_key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload or {}
    if not raw_key:
        raw_key = str(payload.get("key", "")).strip()
    found = api_user_by_key(raw_key)
    if not found:
        return api_json_error("Invalid or inactive API key", 401)
    uid, user = found
    action = str(payload.get("action", "")).strip().lower()
    services = get_services()

    if action == "services":
        result = []
        for item in services:
            if item.get("hidden"):
                continue
            try:
                rate = round(amount_from_egp(api_reseller_unit_price(item), user_currency(uid)), 4)
                minimum, maximum = int(item.get("min", 1)), int(item.get("max", 100000))
            except (TypeError, ValueError):
                continue
            if rate <= 0 or minimum <= 0 or maximum < minimum:
                continue
            result.append({
                "service": str(item.get("id")), "name": str(item.get("name", "")),
                "type": str(item.get("provider_type", item.get("api_type", "Default"))),
                "category": f"{item.get('platform','')} - {item.get('sub','')}",
                "description": str(item.get("desc") or item.get("supplier_provider_description") or ""),
                "rate": rate, "min": minimum, "max": maximum,
                **({"average_time": str(item.get("average_time")).strip()} if str(item.get("average_time") or "").strip() else {}),
                "refill": bool(item.get("refill", False)),
                "cancel": bool(item.get("cancel", False))
            })
        return jsonify(result)

    if action == "balance":
        cur = user_currency(uid)
        return jsonify({"balance": wallet_balance(user, cur, "available"), "currency": cur})

    if action == "add":
        sid = str(payload.get("service", "")).strip()
        link = str(payload.get("link", payload.get("url", ""))).strip()
        is_custom_comments = False
        if not sid or not link:
            return api_json_error("service and link are required")
        item = next((x for x in services if str(x.get("id")) == sid and not x.get("hidden")), None)
        if not item:
            return api_json_error("Service not found or not available", 404)
        is_custom_comments = service_provider_kind(item) == "custom_comments"
        comments = normalize_custom_comments(str(payload.get("comments") or "")) if is_custom_comments else []
        try:
            qty_num = float(payload.get("quantity", len(comments) if is_custom_comments else 0))
            qty = int(qty_num)
        except (TypeError, ValueError):
            return api_json_error("Invalid quantity")
        if qty <= 0 or qty_num != qty:
            return api_json_error("A whole-number quantity is required")
        if is_custom_comments and (not comments or len(comments) != qty):
            return api_json_error("For Custom Comments, send one comment per line and quantity must equal the number of comments")
        try:
            minimum, maximum = int(item.get("min", 1)), int(item.get("max", 100000))
            unit_price = api_reseller_unit_price(item)
        except (TypeError, ValueError):
            return api_json_error("Service configuration is invalid", 409)
        if qty < minimum or qty > maximum:
            return api_json_error(f"Quantity must be between {minimum} and {maximum}")
        if service_input_type(item) == "link":
            if len(link) > 1000 or not re.match(r"^https://[^\s/]+(?:/[^\s]*)?$", link, re.IGNORECASE):
                return api_json_error("A valid https URL is required")
        elif len(link) > 200 or "://" in link or any(ch.isspace() for ch in link):
            return api_json_error("Send a username or ID without spaces or URL scheme")
        client_ref = str(payload.get("client_order_id", "")).strip()[:100]
        if client_ref:
            old = next((x for x in get_list("topreach:all_orders")
                        if str(x.get("uid")) == uid and x.get("api_source")
                        and str(x.get("api_client_order_id", "")) == client_ref), None)
            if old:
                return jsonify({"order": old.get("no"), "status": old.get("status"), "duplicate": True})
        total = round(unit_price * qty / 1000, 2)
        wallet_cur = user_currency(uid)
        total_currency = round(amount_from_egp(total, wallet_cur), 2)
        if total <= 0:
            return api_json_error("Order amount is invalid", 409)
        current = get_user(uid)
        if not wallet_reserve(current, total_currency, wallet_cur):
            return api_json_error("Not enough balance", 402)
        save_user(current)
        no = next_no()
        order = {
            "no": no, "uid": uid, "sid": sid, "name": item.get("name", ""),
            "link": link, "qty": qty, "total": total,
            **({"comments": "\n".join(comments)} if is_custom_comments else {}),
            "estimated_cost": round(float(item.get("cost", 0) or 0) * qty / 1000, 2),
            "actual_cost": None, "profit": None, "supplier": item.get("supplier", "manual"),
            "supplier_service_id": item.get("supplier_service_id", ""),
            "api_enabled": False, "supplier_order_id": "", "status": "pending",
            "api_source": True, "api_client_order_id": client_ref,
            "api_unit_price_per_1000": unit_price, "currency": wallet_cur, "wallet_currency": wallet_cur,
            "wallet_total": total_currency, "api_total_currency": total_currency, "pricing_tier": "reseller_25pct_min_1_5"
        }
        pending = get_list("topreach:pending_orders")
        pending.append(order)
        save_list("topreach:pending_orders", pending)
        save_all_order(dict(order))

        cfg = supplier_cfg()
        if cfg.get("mode") == "automatic" and item.get("supplier") == "smmxserver" and item.get("api_enabled") and item.get("supplier_service_id") and service_provider_kind(item) in ("default", "custom_comments"):
            try:
                if not supplier_service_is_current(item.get("supplier_service_id")):
                    raise ValueError("معرف خدمة المورد غير موجود في أحدث قائمة SMMXServer. تم إيقاف الإرسال لحماية الطلب.")
                add_params = {"service": str(item.get("supplier_service_id")), "link": link}
                if service_provider_kind(item) == "custom_comments":
                    comments = normalize_custom_comments(str(payload.get("comments") or ""))
                    if len(comments) != qty:
                        raise ValueError("Custom comments count must match quantity")
                    add_params["comments"] = "\n".join(comments)
                else:
                    add_params["quantity"] = qty
                result = supplier_request("add", **add_params)
                if not isinstance(result, dict) or not result.get("order"):
                    raise ValueError(str(result.get("error", "Supplier did not return an order ID")) if isinstance(result, dict) else "Unexpected supplier response")
                all_orders = get_list("topreach:all_orders")
                for row in all_orders:
                    if int(row.get("no", -1)) == int(no):
                        row["supplier_order_id"] = str(result.get("order"))
                        row["status"] = "processing"
                        row["api_submitted_at"] = int(time.time())
                        charge = result.get("charge")
                        if charge is not None:
                            try:
                                row["actual_cost"] = round(float(charge) * float(cfg.get("usd_egp", 0)), 2)
                            except (TypeError, ValueError):
                                pass
                save_list("topreach:all_orders", all_orders)
                pending = get_list("topreach:pending_orders")
                for row in pending:
                    if int(row.get("no", -1)) == int(no):
                        row["status"] = "processing"
                save_list("topreach:pending_orders", pending)
            except Exception as exc:
                all_orders = get_list("topreach:all_orders")
                for row in all_orders:
                    if int(row.get("no", -1)) == int(no):
                        row["status"] = "waiting_supplier"
                        row["api_error"] = str(exc)[:300]
                save_list("topreach:all_orders", all_orders)
        send(ADMIN_ID, f"🌐 <b>طلب API جديد #{no}</b>\nالمستخدم: <code>{esc(uid)}</code>\nالخدمة: {esc(item.get('name'))}\nالكمية: {qty}\nالإجمالي: {total:.2f} ج")
        return jsonify({"order": no, "charge": total_currency, "currency": user_currency(uid)}), 200

    if action == "refill_status":
        refill_id = str(payload.get("refill", "")).strip()
        if not refill_id:
            return api_json_error("refill is required")
        refill_rows = get_list("topreach:api_refills")
        owned_refill = next((x for x in refill_rows if str(x.get("refill_id")) == refill_id and str(x.get("uid")) == str(uid)), None)
        if not owned_refill:
            return api_json_error("Refill not found", 404)
        try:
            result = supplier_request("refill_status", refill=refill_id)
            return jsonify(result if isinstance(result, (dict, list)) else {"result": result})
        except Exception as exc:
            return api_json_error(str(exc)[:300], 502)

    if action in ("status", "refill", "cancel"):
        order_no = str(payload.get("order", "")).strip()
        order = api_order_for_user(uid, order_no)
        if not order:
            return api_json_error("Order not found", 404)
        if action == "status":
            # When the order was accepted by SMMXServer, return its live status
            # instead of only echoing the last locally saved state.
            supplier_id = str(order.get("supplier_order_id", "")).strip()
            if supplier_id and order.get("supplier") == "smmxserver":
                try:
                    provider_result = supplier_request("status", order=supplier_id)
                    if not isinstance(provider_result, dict):
                        raise ValueError("Supplier returned an unexpected status response.")
                    info = provider_result
                    if "status" not in info and supplier_id in provider_result:
                        info = provider_result.get(supplier_id, {})
                    if not isinstance(info, dict) or info.get("error") or "status" not in info:
                        raise ValueError(str(info.get("error", "Supplier status response is incomplete.")) if isinstance(info, dict) else "Supplier status response is incomplete.")
                    return jsonify({
                        "charge": str(order.get("api_total_currency", amount_from_egp(order.get("total", 0), order.get("currency", "EGP")))),
                        "currency": order.get("currency", "EGP"),
                        "start_count": str(info.get("start_count", order.get("start_count", ""))),
                        "status": str(info.get("status", "Unknown")),
                        "remains": str(info.get("remains", order.get("remains", 0)))
                    })
                except Exception as exc:
                    return api_json_error(str(exc)[:300], 502)

            status_map = {
                "pending": "Pending", "waiting_supplier": "Pending",
                "processing": "In progress", "completed": "Completed",
                "refunded": "Canceled", "cancelled": "Canceled",
                "canceled": "Canceled", "rejected": "Canceled", "failed": "Canceled"
            }
            status = status_map.get(str(order.get("status", "")).lower(), str(order.get("status", "Pending")))
            return jsonify({
                "charge": str(order.get("api_total_currency", amount_from_egp(order.get("total", 0), order.get("currency", "EGP")))),
                "currency": order.get("currency", "EGP"),
                "start_count": str(order.get("start_count", "")),
                "status": status,
                "remains": str(order.get("remains", 0))
            })
        supplier_id = str(order.get("supplier_order_id", "")).strip()
        if not supplier_id or order.get("supplier") != "smmxserver":
            return api_json_error("This order does not support this action", 409)
        service = next((x for x in services if str(x.get("id")) == str(order.get("sid"))), {})
        if action == "refill" and not service.get("refill", False):
            return api_json_error("Refill is not available for this service", 409)
        if action == "cancel" and not service.get("cancel", False):
            return api_json_error("Cancel is not available for this service", 409)
        try:
            if action == "cancel":
                result = supplier_request("cancel", orders=supplier_id)
            else:
                result = supplier_request(action, order=supplier_id)
                if action == "refill" and isinstance(result, dict) and result.get("refill") is not None:
                    refill_id = str(result.get("refill"))
                    refill_rows = get_list("topreach:api_refills")
                    refill_rows.append({"uid": str(uid), "order_no": str(order_no), "refill_id": refill_id, "created_at": int(time.time())})
                    save_list("topreach:api_refills", refill_rows[-5000:])
            return jsonify(result if isinstance(result, (dict, list)) else {"result": result})
        except Exception as exc:
            return api_json_error(str(exc)[:300], 502)

    return api_json_error("Unknown action")
@app.route("/telegram-status", methods=["GET"])
def telegram_status():
    # Read-only diagnostics: never return or log the bot token or webhook URL.
    result = {
        "token_configured": bool(BOT_TOKEN.strip()),
        "telegram_api_reachable": False,
        "telegram_token_valid": False,
        "bot_username": None,
        "webhook_configured": False,
        "pending_update_count": None,
        "last_webhook_error": None,
    }
    if not BOT_TOKEN.strip():
        return jsonify(result), 503
    try:
        me_response = TG_SESSION.get(f"{API}/getMe", timeout=(2, 5))
        me_data = me_response.json() if me_response.headers.get("content-type", "").lower().startswith("application/json") else {}
        result["telegram_api_reachable"] = True
        result["telegram_token_valid"] = bool(me_response.ok and isinstance(me_data, dict) and me_data.get("ok"))
        if result["telegram_token_valid"]:
            result["bot_username"] = me_data.get("result", {}).get("username")
        else:
            result["telegram_error"] = str(me_data.get("description", "Telegram getMe failed"))[:180]
    except requests.exceptions.RequestException as exc:
        result["telegram_error"] = type(exc).__name__
    except Exception as exc:
        result["telegram_error"] = type(exc).__name__
    if result["telegram_token_valid"]:
        try:
            wh_response = TG_SESSION.get(f"{API}/getWebhookInfo", timeout=(2, 5))
            wh_data = wh_response.json() if wh_response.headers.get("content-type", "").lower().startswith("application/json") else {}
            if wh_response.ok and isinstance(wh_data, dict) and wh_data.get("ok"):
                info = wh_data.get("result", {})
                result["webhook_configured"] = bool(info.get("url"))
                result["pending_update_count"] = info.get("pending_update_count")
                result["last_webhook_error"] = str(info.get("last_error_message", ""))[:220] or None
            else:
                result["webhook_error"] = str(wh_data.get("description", "Telegram getWebhookInfo failed"))[:180]
        except requests.exceptions.RequestException as exc:
            result["webhook_error"] = type(exc).__name__
        except Exception as exc:
            result["webhook_error"] = type(exc).__name__
    return jsonify(result)

@app.route("/", methods=["GET", "POST"])
@app.route("/webhook", methods=["GET", "POST"])
@app.route("/api/index", methods=["GET", "POST"])
@log_slow("webhook_total")
def webhook():
    if request.method == "GET": return jsonify({"ok": True})
    # Vercel's catch-all rewrite sends /api/v2 requests to /api/index.
    # Dispatch SMM API payloads here before treating the request as a Telegram update.
    api_payload = request.get_json(silent=True) if request.is_json else request.form
    auth_header = request.headers.get("Authorization", "")
    if (
        api_payload
        and str(api_payload.get("action", "")).strip()
        and (
            str(api_payload.get("key", "")).strip()
            or auth_header.lower().startswith("bearer ")
        )
    ):
        return customer_smm_api()
    if WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(got, WEBHOOK_SECRET): return jsonify({"ok": False}), 403
    upd = request.get_json(force=True, silent=True) or {}
    try:
        handle(upd)
    except Exception:
        # Keep the webhook response safe, but preserve the traceback in Vercel
        # Runtime Logs so callback failures can be diagnosed instead of hidden.
        print("[WEBHOOK_ERROR] Telegram update processing failed", flush=True)
        traceback.print_exc()
        try:
            if "message" in upd:
                send(upd["message"]["chat"]["id"], "حصلت مشكلة أثناء تنفيذ الطلب. حاول مرة تانية.")
            if "callback_query" in upd:
                send(upd["callback_query"]["message"]["chat"]["id"], "تعذر فتح القائمة بسبب خطأ مؤقت. حاول مرة تانية.")
        except Exception:
            print("[WEBHOOK_ERROR] Failed to send the user-facing error message", flush=True)
            traceback.print_exc()
    return jsonify({"ok": True})
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    if request.method == "GET": return jsonify({"ok": True})
    return webhook()
def handle(upd):
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data", ""); cid = q["message"]["chat"]["id"]; mid = q["message"]["message_id"]
        if not check_rate(uid, 0.15):
            tg("answerCallbackQuery", {"callback_query_id": q["id"], "text": "لحظة واحدة وجرب تاني", "show_alert": False})
            return
        tg("answerCallbackQuery", {"callback_query_id": q["id"]})
        handle_cb(uid, cid, mid, data); return
    if "message" in upd:
        m = upd["message"]; uid = str(m["from"]["id"]); cid = m["chat"]["id"]; text = m.get("text", "") or ""
        if not check_rate(uid): return
        if m.get("document"):
            handle_restore_upload(uid, cid, m["document"])
            return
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
    if has_perm(uid, "products"): kb.append([{"text": "🔎 بحث بكود الخدمة", "callback_data": "admin_search_service"}])
    if has_perm(uid, "search"): kb.append([{"text": "🔍 بحث ب ID مستخدم", "callback_data": "admin_search"}])
    if has_perm(uid, "search"): kb.append([{"text": "🔍 بحث برقم الطلب", "callback_data": "admin_search_order"}])
    if has_perm(uid, "users"): kb.append([{"text": "👥 المستخدمين", "callback_data": "admin_users"}])
    if has_perm(uid, "cats"): kb.append([{"text": "📂 إدارة المنصات", "callback_data": "admin_cats"}])
    if has_perm(uid, "orders"): kb.append([{"text": f"📦 إدارة الطلبات ({len(po)})", "callback_data": "admin_orders"}])
    if is_admin(uid):
        kb.append([{"text": "🔌 إدارة المورد و API", "callback_data": "admin_api"}])
        kb.append([{"text": "💳 إعدادات الدفع", "callback_data": "admin_payments"}])
        kb.append([{"text": "🔑 مستخدمو API", "callback_data": "admin_api_users"}])
        kb.append([{"text": "📊 الأرباح والتقارير", "callback_data": "admin_profit"}])
    if is_admin(uid):
        kb.append([{"text": "📢 رسالة جماعية", "callback_data": "broadcast_start"}])
        kb.append([{"text": "💾 نسخة احتياطية لقاعدة البيانات", "callback_data": "db_backup"}])
        kb.append([{"text": "♻️ استعادة نسخة احتياطية", "callback_data": "db_restore_start"}])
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
def broadcast_send_batch(cid, campaign):
    """Send a small batch per admin action to stay within serverless execution limits."""
    users = campaign.get("users", [])
    start = int(campaign.get("index", 0) or 0)
    end = min(start + 8, len(users))
    sent_count = int(campaign.get("sent", 0) or 0)
    failed_count = int(campaign.get("failed", 0) or 0)
    for target in users[start:end]:
        message_text = campaign.get("text", "")
        branded_text = "📢 رسالة من إدارة TopReach\n━━━━━━━━━━━━━━\n\n" + message_text + "\n\n━━━━━━━━━━━━━━\nمع تحيات إدارة TopReach ❤️"
        response = tg("sendMessage", {"chat_id": str(target), "text": branded_text})
        try:
            ok = bool(response and response.status_code == 200 and response.json().get("ok"))
        except Exception:
            ok = False
        if ok: sent_count += 1
        else: failed_count += 1
    campaign["index"] = end
    campaign["sent"] = sent_count
    campaign["failed"] = failed_count
    db_set("topreach:broadcast_active", campaign)
    remaining = max(0, len(users) - end)
    if remaining:
        send(cid, f"📢 <b>جاري إرسال الرسالة الجماعية</b>\n\n✅ تم الإرسال: {sent_count}\n⚠️ تعذّر الإرسال: {failed_count}\n⏳ المتبقي: {remaining}", [[{"text":"▶️ متابعة الإرسال","callback_data":"broadcast_next"}], [{"text":"⏹ إيقاف الحملة","callback_data":"broadcast_cancel"}]])
    else:
        db_set("topreach:broadcast_active", {})
        send(cid, f"✅ <b>انتهى إرسال الرسالة الجماعية</b>\n\n👥 إجمالي المستخدمين: {len(users)}\n✅ تم الإرسال بنجاح: {sent_count}\n⚠️ تعذّر الإرسال: {failed_count}", [[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])

def handle_cb(uid, cid, mid, data):
    if data == "ai_support_end":
        clear_state(uid)
        edit(cid, mid, "✅ تم إنهاء محادثة الدعم الذكي. لو احتجت مساعدة تقدر تفتح الدعم مرة أخرى.", [[{"text":"🏠 القائمة الرئيسية","callback_data":"menu_home"}]])
        return
    if data.startswith("broadcast_"):
        if not is_admin(uid):
            edit(cid, mid, "❌ الخاصية دي متاحة للأدمن الرئيسي فقط.")
            return
        if data == "broadcast_start":
            active = db_get("topreach:broadcast_active", {})
            if isinstance(active, dict) and active.get("users") and int(active.get("index", 0) or 0) < len(active.get("users", [])):
                edit(cid, mid, "⚠️ فيه حملة إرسال قائمة بالفعل. كمّلها أو أوقفها أولاً.", [[{"text":"▶️ متابعة الإرسال","callback_data":"broadcast_next"}], [{"text":"⏹ إيقاف الحملة","callback_data":"broadcast_cancel"}]])
                return
            clear_state(uid)
            save_state(uid, {"step":"broadcast_text"})
            edit(cid, mid, "📢 <b>رسالة جماعية</b>\n\nابعت نص الرسالة اللي عايز توصل لكل مستخدمي البوت. تقدر تضيف إيموجي وروابط.")
            return
        if data == "broadcast_confirm":
            campaign = db_get("topreach:broadcast_draft", {})
            if not isinstance(campaign, dict) or not campaign.get("text"):
                edit(cid, mid, "❌ مفيش رسالة جاهزة للإرسال. ابدأ من جديد من لوحة الأدمن.")
                return
            users = db_get("topreach:users", [])
            users = list(dict.fromkeys(str(x) for x in users if str(x).strip()))
            if not users:
                edit(cid, mid, "⚠️ مفيش مستخدمين مسجلين في البوت.")
                return
            campaign.update({"users":users, "index":0, "sent":0, "failed":0, "started_at":int(time.time())})
            db_set("topreach:broadcast_active", campaign)
            db_set("topreach:broadcast_draft", {})
            broadcast_send_batch(cid, campaign)
            return
        if data == "broadcast_next":
            campaign = db_get("topreach:broadcast_active", {})
            if not isinstance(campaign, dict) or not campaign.get("users"):
                edit(cid, mid, "مفيش حملة إرسال متوقفة أو معلقة.")
                return
            broadcast_send_batch(cid, campaign)
            return
        if data == "broadcast_cancel":
            campaign = db_get("topreach:broadcast_active", {})
            db_set("topreach:broadcast_active", {})
            db_set("topreach:broadcast_draft", {})
            sent_count = int(campaign.get("sent", 0) or 0) if isinstance(campaign, dict) else 0
            remaining = max(0, len(campaign.get("users", [])) - int(campaign.get("index", 0) or 0)) if isinstance(campaign, dict) else 0
            if isinstance(campaign, dict) and campaign.get("users"):
                edit(cid, mid, f"⏹ تم إيقاف الحملة.\nتم إرسالها إلى: {sent_count}\nلم يتم إرسالها إلى: {remaining}")
            else:
                edit(cid, mid, "❌ تم إلغاء الرسالة الجماعية قبل إرسالها.")
            return
    if data == "admin_payments":
        if not is_admin(uid):
            edit(cid, mid, "❌ إعدادات الدفع متاحة للأدمن الرئيسي فقط."); return
        cfg = payment_cfg()
        edit(cid, mid,
             "💳 <b>إعدادات وسائل الدفع</b>\\n\\n"
             f"🟡 Binance UID الحالي: <code>{esc(cfg.get('binance_uid') or 'غير محدد')}</code>\\n\\n"
             "معرّف الاستقبال محفوظ في إعدادات الدفع ويمكن تغييره لاحقًا. اعتماد أي شحن سيظل يدويًا بعد التحقق من وصول الأموال.",
             [[{"text":"✏️ تغيير Binance UID","callback_data":"payment_set_binance_uid"}],
              [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return
    if data == "payment_set_binance_uid":
        if not is_admin(uid):
            edit(cid, mid, "❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        save_state(uid, {"step":"payment_binance_uid"})
        edit(cid, mid, "ابعت Binance UID الجديد (أرقام فقط). لن يتم تفعيله كوسيلة شحن تلقائي قبل استكمال نظام المحافظ والتحقق من الدفع.")
        return
    if data == "currency_menu":
        edit(cid, mid, currency_menu_text(uid), currency_menu_kb(uid)); return
    if data.startswith("currency_set:"):
        edit(cid, mid,
             "🔒 العملة لا يمكن تغييرها يدويًا. سيتم تحديدها تلقائيًا حسب دولة الحساب بعد التحقق من الموقع.",
             [[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]])
        return
    if data == "lang_menu":
        language_menu(cid); return
    if data.startswith("lang_set:"):
        chosen = data.split(":", 1)[1]
        if chosen not in ("ar", "en"):
            return
        account = get_user(uid)
        account["language"] = chosen
        save_user(account)
        edit(cid, mid,
             "✅ تم تغيير اللغة إلى العربية." if chosen == "ar" else "✅ Language changed to English.",
             [[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]])
        # Refresh the persistent reply keyboard in the selected language.
        send(cid, "🌐 اللغة / Language", bottom=True)
        return
    adm = ("admin_", "ao_filter:", "cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "ao_ok:", "ao_no:", "mplat:", "mserv:", "mdel:", "medit_", "at_ok:", "at_no:", "del:", "sub_toggle:", "svc_toggle:", "svc_input:", "mod_", "admin_mods", "ao_view:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "ao_api_status:", "admin_profit", "admin_api", "api_", "admin_api_users", "admin_payments", "payment_set_binance_uid", "api_user_toggle:", "db_backup", "db_restore_start", "db_restore_confirm", "db_restore_cancel")
    if data.startswith(adm) and data not in ("api_status", "api_generate"):
        if data.startswith(("mod_", "admin_mods", "admin_wipe", "admin_cleanup", "admin_profit", "admin_api", "admin_payments", "payment_set_binance_uid", "api_user_toggle:", "db_backup", "db_restore_start", "db_restore_confirm", "db_restore_cancel")) and not is_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
        if data.startswith(("ao_ok:", "ao_no:", "ao_view:", "ao_filter:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "ao_api_status:", "admin_orders")) and not has_perm(uid, "orders"):
            edit(cid, mid, "❌ ماعندكش صلاحية الطلبات."); return
        if data.startswith(("at_ok:", "at_no:", "admin_topup")) and not has_perm(uid, "topup"):
            edit(cid, mid, "❌ ماعندكش صلاحية الشحن."); return
        if data.startswith(("admin_products", "admin_products_page:", "mplat:", "mserv:", "mdel:", "medit_", "sub_toggle:", "svc_toggle:", "svc_input:", "admin_add", "admin_search_service")) and not has_perm(uid, "products"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنتجات."); return
        if data.startswith(("cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "admin_cats")) and not has_perm(uid, "cats"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنصات."); return
        if data.startswith(("admin_users",)) and not has_perm(uid, "users"):
            edit(cid, mid, "❌ ماعندكش صلاحية المستخدمين."); return
        if data.startswith(("admin_search", "admin_search_order")) and not has_perm(uid, "search"):
            edit(cid, mid, "❌ ماعندكش صلاحية البحث."); return
        if data == "admin_back" and not can_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
    if data == "db_restore_start":
        if not is_admin(uid):
            edit(cid, mid, "❌ الاستعادة متاحة للأدمن الرئيسي فقط.")
            return
        edit(cid, mid, "♻️ <b>استعادة نسخة قاعدة البيانات</b>\n\nابعت ملف النسخة الاحتياطية الأصلي بصيغة JSON هنا في المحادثة.\n\n🔒 سيتم فحص الملف أولًا، ولن تتغير أي بيانات قبل تأكيدك.")
        return
    if data == "db_restore_cancel":
        if not is_admin(uid):
            edit(cid, mid, "❌ الإلغاء متاح للأدمن الرئيسي فقط.")
            return
        try:
            redis.delete("topreach:restore_draft")
        except Exception:
            pass
        MEM.pop("topreach:restore_draft", None)
        MEM_TS.pop("topreach:restore_draft", None)
        edit(cid, mid, "❌ تم إلغاء الاستعادة. قاعدة البيانات الحالية لم تتغير.")
        return
    if data == "db_restore_confirm":
        execute_database_restore(uid, cid, mid)
        return
    if data == "db_backup":
        if not is_admin(uid):
            edit(cid, mid, "❌ النسخ الاحتياطي متاح للأدمن الرئيسي فقط.")
            return
        if not redis or REDIS_DOWN:
            edit(cid, mid, "⚠️ اتصال قاعدة البيانات غير متاح حاليًا. لم يتم إنشاء نسخة احتياطية.")
            return
        try:
            size_bytes, key_count = _send_database_backup(db_export_all(), "💾 نسخة احتياطية من قاعدة بيانات TopReach\nاحتفظ بالملف في مكان آمن ولا تشاركه.")
            edit(cid, mid, f"✅ <b>تم إنشاء النسخة الاحتياطية وإرسالها إليك</b>\n\n🔑 عدد مفاتيح البيانات: {key_count}\n📦 حجم الملف: {size_bytes / 1024:.1f} KB\n\n⚠️ يحتوي الملف على بيانات تشغيل حساسة، فاحتفظ به في مكان خاص ولا ترسله لأي شخص.")
        except Exception as exc:
            print("[BACKUP_ERROR] " + type(exc).__name__, flush=True)
            edit(cid, mid, "❌ تعذر إنشاء النسخة الاحتياطية أو إرسالها. لم يتم تغيير أي بيانات. راجع سجلات Vercel.")
        return
    if data == "admin_api_users":
        users = db_get("topreach:users", [])
        rows = []
        for user_id in users[-40:][::-1]:
            account = get_user(str(user_id))
            if account.get("api_key_hash"):
                rows.append([{"text":f"{'🟢' if account.get('api_enabled', True) else '🔴'} {user_id} — رصيد {float(account.get('topup',0) or 0):.2f} ج","callback_data":f"api_user_toggle:{user_id}"}])
        rows.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
        edit(cid,mid,"🔑 <b>مستخدمو API</b>\nاضغط على المستخدم لتفعيل أو إيقاف مفتاحه.",rows); return
    if data.startswith("api_user_toggle:"):
        target = data.split(":",1)[1]
        account = get_user(target)
        if not account.get("api_key_hash"):
            edit(cid,mid,"المستخدم لم ينشئ مفتاح API بعد.",[[{"text":"⬅ المستخدمون","callback_data":"admin_api_users"}]]); return
        account["api_enabled"] = not account.get("api_enabled", True)
        account["api_admin_disabled"] = not account["api_enabled"]
        save_user(account)
        edit(cid,mid,f"تم {'تفعيل' if account['api_enabled'] else 'إيقاف'} API للمستخدم <code>{esc(target)}</code>.",[[{"text":"⬅ مستخدمو API","callback_data":"admin_api_users"}]]); return
    if data in ("menu_api", "api_status", "api_generate", "api_show", "api_hide", "api_rotate_confirm", "api_rotate_yes", "api_rotate_no"):
        account = get_user(uid)
        if data == "api_generate" and account.get("api_key_hash"):
            if account.get("api_key"):
                edit(cid,mid,"⚠️ لديك مفتاح API بالفعل. لتغييره يجب تأكيد إلغاء المفتاح الحالي أولًا.",[[{"text":"🔄 نعم، أريد تغيير المفتاح","callback_data":"api_rotate_confirm"}],[{"text":"⬅ رجوع","callback_data":"menu_api"}]]); return
            edit(cid,mid,"⚠️ المفتاح القديم غير قابل للاسترجاع لأنه أُنشئ قبل تحديث النظام. يمكنك إنشاء مفتاح بديل؛ المفتاح القديم سيتوقف بعد التأكيد.",[[{"text":"🔄 إنشاء مفتاح بديل","callback_data":"api_rotate_confirm"}],[{"text":"⬅ رجوع","callback_data":"menu_api"}]]); return
        if data == "api_rotate_confirm":
            edit(cid,mid,"⚠️ <b>تأكيد تغيير مفتاح API</b>\n\nسيتم إلغاء المفتاح الحالي فورًا، وأي موقع يستخدمه سيفقد الاتصال حتى تضع المفتاح الجديد. هل تريد المتابعة؟",[[{"text":"✅ نعم، غيّر المفتاح","callback_data":"api_rotate_yes"}],[{"text":"❌ لا، احتفظ بالمفتاح الحالي","callback_data":"api_rotate_no"}]]); return
        if data == "api_rotate_no":
            edit(cid,mid,user_api_text(uid),user_api_kb(uid)); return
        if data in ("api_generate", "api_rotate_yes"):
            if account.get("api_admin_disabled"):
                edit(cid,mid,"⛔ تم إيقاف API لحسابك من الإدارة. تواصل مع الدعم لإعادة تفعيله.",user_api_kb(uid)); return
            raw = API_KEY_PREFIX + secrets.token_urlsafe(32)
            account["api_key"] = raw
            account["api_key_hash"] = api_key_hash(raw)
            account["api_enabled"] = True
            account["api_key_created_at"] = int(time.time())
            save_user(account)
            edit(cid,mid,"✅ <b>تم حفظ مفتاح API في حسابك.</b> يمكنك الرجوع للقسم في أي وقت لعرضه أو نسخه.\n\n"+user_api_text(uid, True),user_api_kb(uid, True)); return
        if data == "api_show":
            edit(cid,mid,user_api_text(uid, True),user_api_kb(uid, True)); return
        if data == "api_hide":
            edit(cid,mid,user_api_text(uid, False),user_api_kb(uid, False)); return
        edit(cid,mid,user_api_text(uid),user_api_kb(uid)); return
    if data == "menu_home":
        kb = customer_plats_page(0)
        if not kb: edit(cid, mid, "🛒 <b>المتجر فاضي</b>"); return
        edit(cid, mid, "🏠 <b>القائمة - اختر المنصة:</b>", kb); return
    if data == "menu_topup":
        rows = [[{"text":"🟡 Binance (متاح للجميع)","callback_data":"binance_deposit"}]]
        if is_verified_egyptian(uid): rows.append([{"text":"🟣 Vodafone Cash","callback_data":"topup_vod"},{"text":"🟢 Etisalat Cash","callback_data":"topup_ets"}])
        else: rows.append([{"text":"ℹ️ وسائل الدفع المحلية للمصريين فقط","callback_data":"topup_local_info"}])
        rows.append([{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}])
        edit(cid, mid, "💰 <b>شحن رصيد</b>\nاختار وسيلة الشحن:", rows); return
    if data == "topup_local_info":
        edit(cid, mid, egypt_topup_unavailable_text(), [[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
    if data == "binance_deposit":
        user=get_user(uid)
        if not user.get("wallet_country_verified") or user.get("wallet_currency") not in ("EGP","USD"):
            edit(cid,mid,"🟡 <b>شحن عبر Binance</b>\nBinance متاح للمصريين وغير المصريين، لكن لازم نتحقق من دولة حسابك أولًا لتحديد عملة المحفظة الصحيحة وحماية رصيدك. أكمل التحقق من الدولة ثم ارجع للشحن.",[[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
        cfg=payment_cfg(); cur=user_currency(uid); save_state(uid,{"step":"binance_amount","currency":cur})
        edit(cid,mid,f"🟡 <b>شحن عبر Binance</b>\nعملة محفظتك: <b>{cur}</b>\n\n📷 أرسلت لك صورة QR الخاصة بالدفع بالأسفل. امسحها من تطبيق Binance وتأكد من ظهور الحساب HAMED_ANANY قبل التحويل.\n\nابعت مبلغ الإيداع بعملة {cur} بعد مراجعة تفاصيل الدفع داخل التطبيق.",[[{"text":"⬅ إلغاء","callback_data":"menu_topup"}]])
        if not send_binance_qr(cid,cfg,cur): send(cid,"⚠️ تعذر إرسال صورة QR الآن. لم يتم بدء التحويل؛ حاول مرة أخرى لاحقًا.")
        return
    if data == "menu_orders":
        account = get_user(uid)
        pending = [x for x in get_list("topreach:pending_orders") if str(x.get("uid")) == str(uid)]
        txt = ""
        if pending:
            txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- #{esc(x.get('no'))} {esc(x.get('name','خدمة'))} - {esc(money(x.get('total',0), x.get('currency','EGP')))} (محجوز)" for x in pending]) + "\n\n"
        if not account.get("orders") and not pending:
            txt = "📦 مفيش طلبات."
        elif account.get("orders"):
            txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- #{esc(o.get('no'))} {esc(o.get('name','خدمة'))} - {esc(money(o.get('total',0), o.get('currency','EGP')))}" for o in account.get("orders", [])])
        edit(cid, mid, txt, [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
    if data == "account_back":
        account = get_user(uid)
        cur = user_currency(uid)
        edit(cid,mid,f"👤 <b>حسابك</b>\n🆔 <code>{esc(uid)}</code>\n💱 العملة: {cur}\n💰 <b>رصيدك:</b> {esc(money(account.get('topup',0), cur))}\n🔒 الرصيد المحجوز: {esc(money(account.get('held',0), cur))}",[[{"text":"🔌 قسم API","callback_data":"menu_api"}],[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]); return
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
    elif data == "admin_search_service": save_state(uid, {"step": "search_service_code"}); edit(cid, mid, "🔎 ابعت كود الخدمة في المتجر أو كودها لدى المورد:")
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
    elif data == "admin_products" or data.startswith("admin_products_page:"):
        try:
            page = max(0, int(data.split(":", 1)[1])) if ":" in data else 0
        except:
            page = 0
        kb = admin_products_page(page)
        if not get_services():
            edit(cid, mid, "🛠 <b>مفيش خدمات خالص</b>", kb); return
        total_platform_rows = len(plats_kb("mplat:"))
        total_pages = max(1, (total_platform_rows + 7) // 8)
        page = min(page, total_pages - 1)
        edit(cid, mid, f"🛠 <b>إدارة المنتجات - اختر المنصة:</b>\nالصفحة: {page + 1}/{total_pages}", kb)
    elif data.startswith("mplat:"):
        rest = data[6:].rsplit("|", 1)
        pl = rest[0]
        try: page = max(0, int(rest[1])) if len(rest) > 1 else 0
        except: page = 0
        servs = [
            x for x in get_services()
            if isinstance(x, dict)
            and str(x.get("platform", "")) == str(pl)
            and x.get("id") is not None
        ]
        kb = []
        # Keep this screen focused on individual services. Category visibility
        # is managed separately; long category labels must not break Telegram markup.
        size = 12
        start = page * size
        for service in servs[start:start + size]:
            service_name = str(service.get("name") or "خدمة بدون اسم").strip()
            if len(service_name) > 52:
                service_name = service_name[:49] + "..."
            service_price = service.get("price", 0)
            service_id = str(service.get("id"))
            hidden_label = " 🙈" if service.get("hidden") else ""
            button_text = f"{plat_emoji(pl)} {service_name} - {service_price} ج{hidden_label}"
            kb.append([{"text": button_text, "callback_data": f"mserv:{admin_service_key(service_id)}"}])
        nav = []
        if page > 0: nav.append({"text": "⬅ السابق", "callback_data": f"mplat:{pl}|{page-1}"})
        if start + size < len(servs): nav.append({"text": "التالي ➡", "callback_data": f"mplat:{pl}|{page+1}"})
        if nav: kb.append(nav)
        kb.append([{"text": "⬅ المنصات", "callback_data": "admin_products"}])
        edit(cid, mid, f"📂 <b>{esc(ar_platform(pl))}</b> - {len(servs)} خدمة\nالصفحة: {page+1} من {max(1, (len(servs)+size-1)//size)}\n\nاختر الخدمة لعرض تفاصيلها وإعداداتها", kb)
        return
    elif data.startswith("sub_toggle:"):
        pl, sub = find_sub_by_toggle_key(data[11:])
        if not pl or not sub:
            edit(cid, mid, "❌ القسم لم يعد موجودًا. افتح المنصة من جديد.", [[{"text": "⬅ المنصات", "callback_data": "admin_products"}]])
            return
        now_hidden = toggle_sub_hidden(pl, sub)
        edit(cid, mid, f"✅ تم {'إخفاء' if now_hidden else 'إظهار'} قسم {esc(sub)} في {esc(pl)}", [[{"text": "⬅ رجوع للمنصة", "callback_data": f"mplat:{pl}"}]])
    elif data.startswith("mserv:"):
        s = find_admin_service(data[6:])
        if not s: edit(cid, mid, "الخدمة مش موجودة."); return
        sid = str(s.get("id"))
        hid_txt = "🙈 مخفي" if s.get("hidden") else "👁 ظاهر"
        input_label = "معرف / اسم مستخدم" if service_input_type(s) == "username" else "رابط"
        edit(cid, mid, service_card(s) + f"\n💸 <b>تكلفة المورد لكل 1000:</b> {esc(s.get('cost', 0))} ج\n🧾 <b>بيانات الطلب:</b> {input_label}\n\n📌 الحالة: {hid_txt}", [[{"text": "👁 إظهار" if s.get("hidden") else "🙈 إخفاء", "callback_data": f"svc_toggle:{sid}"}], [{"text": "🗑 حذف", "callback_data": f"mdel:{sid}"}], [{"text": "💰 سعر البيع", "callback_data": f"medit_price:{sid}"}, {"text": "💸 تكلفة المورد", "callback_data": f"medit_cost:{sid}"}, {"text": "📝 وصف الإدارة", "callback_data": f"medit_desc:{sid}"}], [{"text": "🔄 نوع بيانات الطلب: " + input_label, "callback_data": f"svc_input:{sid}"}], [{"text": "⬅ رجوع", "callback_data": f"mplat:{s['platform']}"}]])
    elif data.startswith("svc_input:"):
        sid = data[10:]; servs = get_services()
        for item in servs:
            if str(item.get("id")) == sid:
                item["input_type"] = "username" if service_input_type(item) == "link" else "link"
                break
        save_services(servs)
        item = next((x for x in servs if str(x.get("id")) == sid), None)
        if not item: edit(cid, mid, "الخدمة مش موجودة."); return
        edit(cid, mid, f"✅ تم تغيير بيانات الطلب إلى: {'معرف / اسم مستخدم' if service_input_type(item) == 'username' else 'رابط'}", [[{"text": "⬅ رجوع للخدمة", "callback_data": f"mserv:{sid}"}]])
    elif data.startswith("svc_toggle:"):
        sid = data[11:]; now_hidden = toggle_svc_hidden(sid)
        s = next((x for x in get_services() if str(x.get("id")) == str(sid)), None)
        if not s: edit(cid, mid, "الخدمة مش موجودة."); return
        edit(cid, mid, f"✅ تم {'إخفاء' if now_hidden else 'إظهار'} الخدمة: {esc(s['name'])}", [[{"text": "⬅ رجوع للخدمة", "callback_data": f"mserv:{sid}"}]])
    elif data.startswith("mdel:"): save_services([x for x in get_services() if x["id"] != data[5:]]); edit(cid, mid, "✅ اتحذفت.")
    elif data.startswith("medit_price:"): save_state(uid, {"step": "edit_price", "sid": data[12:]}); edit(cid, mid, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_cost:"): save_state(uid, {"step": "edit_cost", "sid": data[11:]}); edit(cid, mid, "💸 ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو غير محددة):")
    elif data.startswith("medit_desc:"): save_state(uid, {"step": "edit_desc", "sid": data[11:]}); edit(cid, mid, "📝 ابعت وصف الإدارة الذي تريد عرضه للعملاء (حد أقصى 500 حرف).\nلمسح وصف الإدارة والعودة لوصف المورد/النص البديل، ابعت علامة - فقط:")
    elif data == "admin_orders":
        lst = get_list("topreach:all_orders")
        if not lst: edit(cid, mid, "مفيش طلبات مسجلة."); return
        counts = {
            "pending": sum(1 for x in lst if x.get("status") in ("pending", "waiting_supplier")),
            "processing": sum(1 for x in lst if x.get("status") == "processing"),
            "completed": sum(1 for x in lst if x.get("status") == "completed"),
            "refunded": sum(1 for x in lst if x.get("status") in ("refunded", "cancelled", "canceled", "rejected", "failed")),
        }
        kb = [
            [{"text": f"⏳ قيد الانتظار ({counts['pending']})", "callback_data": "ao_filter:pending"}],
            [{"text": f"🔄 قيد التنفيذ ({counts['processing']})", "callback_data": "ao_filter:processing"}],
            [{"text": f"✅ مكتملة ({counts['completed']})", "callback_data": "ao_filter:completed"}],
            [{"text": f"❌ ملغاة / مرفوضة ({counts['refunded']})", "callback_data": "ao_filter:refunded"}],
            [{"text": f"📋 كل الطلبات ({len(lst)})", "callback_data": "ao_filter:all"}],
            [{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}],
        ]
        edit(cid, mid, f"📦 <b>إدارة الطلبات</b>\n\n⏳ انتظار: {counts['pending']}  |  🔄 تنفيذ: {counts['processing']}\n✅ مكتملة: {counts['completed']}  |  ❌ ملغاة/مرفوضة: {counts['refunded']}\n\nاختر الحالة لعرض طلباتها:", kb)
    elif data.startswith("ao_filter:"):
        flt = data.split(":", 1)[1]
        lst = get_list("topreach:all_orders")
        labels = {
            "all": ("📋 كل الطلبات", lambda x: True),
            "pending": ("⏳ الطلبات قيد الانتظار", lambda x: x.get("status") in ("pending", "waiting_supplier")),
            "processing": ("🔄 الطلبات قيد التنفيذ", lambda x: x.get("status") == "processing"),
            "completed": ("✅ الطلبات المكتملة", lambda x: x.get("status") == "completed"),
            "refunded": ("❌ الطلبات الملغاة / المرفوضة", lambda x: x.get("status") in ("refunded", "cancelled", "canceled", "rejected", "failed")),
        }
        if flt not in labels:
            edit(cid, mid, "حالة غير معروفة.", [[{"text": "⬅ إدارة الطلبات", "callback_data": "admin_orders"}]]); return
        label, matches = labels[flt]
        selected = [x for x in lst if matches(x)][-20:][::-1]
        kb = []
        status_labels = {
            "pending": "⏳ انتظار", "waiting_supplier": "⏳ انتظار",
            "processing": "🔄 تنفيذ", "completed": "✅ مكتمل",
            "refunded": "↩️ مسترد", "cancelled": "❌ ملغى",
            "canceled": "❌ ملغى", "rejected": "❌ مرفوض", "failed": "❌ فشل",
        }
        for x in selected:
            st = str(x.get("status", "pending"))
            status_text = status_labels.get(st, "❔ " + st)
            kb.append([{"text": f"{status_text} | #{x.get('no')} | {str(x.get('name',''))[:18]}", "callback_data": f"ao_view:{x.get('no')}"}])
        kb.append([{"text": "⬅ إدارة الطلبات", "callback_data": "admin_orders"}])
        edit(cid, mid, f"{label}\nعدد الطلبات: <b>{sum(1 for x in lst if matches(x))}</b>\nاختر طلبًا لعرض تفاصيله:", kb if selected else [[{"text": "⬅ إدارة الطلبات", "callback_data": "admin_orders"}]])
    elif data.startswith("ao_view:"):
        no = data[8:]; x = next((z for z in get_list("topreach:all_orders") if str(z.get('no')) == no), None)
        if not x: edit(cid, mid, "الطلب غير موجود."); return
        kb = []
        if x.get("status") in ("pending", "waiting_supplier"):
            kb.append([{"text":"📨 تم إرسال الطلب للمورد / قيد التنفيذ", "callback_data":f"ao_proc:{no}"}])
            kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
        elif x.get("status") == "processing":
            is_supplier_order=x.get("supplier") == "smmxserver" and x.get("supplier_order_id")
            if is_supplier_order:
                kb.append([{"text":"🔄 استعلام حالة الطلب من المورد","callback_data":f"ao_api_status:{no}"}])
                if str(x.get("supplier_status","")).strip().lower() in ("canceled","cancelled","refunded","failed"):
                    kb.append([{"text":"↩️ رد رصيد العميل بعد إلغاء المورد","callback_data":f"ao_refund:{no}"}])
            else:
                # Manual fulfillment does not require a supplier order ID.
                kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
            kb.append([{"text":"✅ اكتمل التنفيذ وتسجيل التكلفة", "callback_data":f"ao_done:{no}"}])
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
        send(str(x["uid"]),f"🔄 طلبك #{no} قيد التنفيذ الآن.")
        edit(cid,mid,"✅ تم تحديث الطلب إلى قيد التنفيذ.",[[{"text":"⬅ الطلب", "callback_data":f"ao_view:{no}"}]])
    elif data.startswith("ao_api_status:"):
        no=data.split(":",1)[1]; orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x or x.get("status")!="processing" or not x.get("supplier_order_id"):
            edit(cid,mid,"لا يوجد طلب API قيد التنفيذ برقم مورد صالح."); return
        if x.get("supplier") != "smmxserver":
            edit(cid,mid,"⚠️ هذا الطلب تابع للمورد السابق. لن نرسل رقمه إلى SMMXServer؛ راجع الطلب من لوحة المورد القديم."); return
        try:
            result=supplier_request("status",order=str(x.get("supplier_order_id")))
            info = result if isinstance(result, dict) and "status" in result else (result.get(str(x.get("supplier_order_id")), {}) if isinstance(result, dict) else {})
            if not isinstance(info,dict) or info.get("error"): raise ValueError(info.get("error","استجابة حالة غير مفهومة") if isinstance(info,dict) else "استجابة غير مفهومة")
            supplier_status=str(info.get("status","Unknown")); x["supplier_status"]=supplier_status
            try:
                usd=float(info.get("charge",0) or 0); fx=float(supplier_cfg().get("usd_egp",0) or 0)
                if usd>=0 and fx>0: x["actual_cost"]=round(usd*fx,2)
            except: pass
            if supplier_status.strip().lower() in ("completed","complete"):
                actual=float(x.get("actual_cost") or 0); x["profit"]=round(float(x.get("total",0))-actual,2); x["status"]="completed"; x["completed_at"]=int(time.time())
                pend=get_list("topreach:pending_orders"); save_list("topreach:pending_orders",[z for z in pend if str(z.get("no"))!=no])
                u=get_user(str(x["uid"]))
                wallet_release(u, float(x.get("wallet_total", x.get("total", 0)) or 0), x.get("wallet_currency", "EGP"), refund=False)
                u.setdefault("orders",[]).append({"name":x["name"],"total":float(x.get("wallet_total", x.get("total",0)) or 0),"status":"completed","no":x.get("no"),"profit":x["profit"],"currency":x.get("wallet_currency","EGP")})
                save_user(u)
                save_list("topreach:all_orders",orders)
                send(str(x["uid"]),f"✅ اكتمل طلبك #{no} بنجاح! شكرًا لثقتك في TopReach.")
                edit(cid,mid,f"✅ اكتمل الطلب #{no} بنجاح.\nحالة التنفيذ: {esc(supplier_status)}\nتكلفة المورد: {actual:.2f} ج\nالربح: {x['profit']:.2f} ج",[[{"text":"⬅ سجل الطلبات","callback_data":"admin_orders"}]])
                return
            if supplier_status.strip().lower() == "partial" and not x.get("partial_notice_sent"):
                send(str(x["uid"]),f"⚠️ تم تنفيذ جزء من طلبك #{no}. جارٍ مراجعة الكمية المنفذة وتسوية الرصيد المتبقي.")
                x["partial_notice_sent"] = True
            save_list("topreach:all_orders",orders)
            edit(cid,mid,fmt_full_order(x)+f"\n\n🔄 حالة التنفيذ الحالية: <b>{esc(supplier_status)}</b>\nالمتبقي: {esc(info.get('remains','غير متاح'))}",[[{"text":"🔄 إعادة الاستعلام","callback_data":f"ao_api_status:{no}"}],[{"text":"⬅ الطلب","callback_data":f"ao_view:{no}"}]])
        except Exception as e:
            edit(cid,mid,f"❌ تعذر الاستعلام عن حالة الطلب: {esc(str(e)[:250])}",[[{"text":"⬅ الطلب","callback_data":f"ao_view:{no}"}]])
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
        if x.get("supplier") == "smmxserver" and x.get("supplier_order_id") and str(x.get("supplier_status","")).strip().lower() not in ("canceled","cancelled","refunded","failed"):
            edit(cid,mid,"⚠️ لا يمكن رد رصيد العميل الآن: طلب المورد ما زال قائمًا، والتوثيق الذي أرسلته لا يحتوي على عملية إلغاء للطلب. استعلم عن الحالة أولًا أو راجع المورد يدويًا."); return
        u=get_user(str(x["uid"]))
        wallet_cur=x.get("wallet_currency","EGP")
        wallet_amount=float(x.get("wallet_total",x.get("total",0)) or 0)
        try:
            wallet_release(u, wallet_amount, wallet_cur, refund=True)
        except ValueError as exc:
            edit(cid,mid,f"⚠️ تعذر الاسترداد لحماية الرصيد: {esc(str(exc))}")
            return
        save_user(u)
        amount=float(x.get("total",0))
        x["status"]="refunded"; x["profit"]=0; x["refunded_at"]=int(time.time()); save_list("topreach:all_orders",orders)
        pend=get_list("topreach:pending_orders"); pend=[z for z in pend if str(z.get('no'))!=no]; save_list("topreach:pending_orders",pend)
        send(str(x["uid"]),f"↩️ تم إلغاء طلبك #{no} وإرجاع {amount:.2f} جنيه إلى رصيدك.")
        edit(cid,mid,"✅ تم الإلغاء وإرجاع الرصيد.",[[{"text":"⬅ سجل الطلبات", "callback_data":"admin_orders"}]])
    elif data == "admin_api":
        fx_note = ""
        cfg = supplier_cfg()
        if cfg.get("usd_egp_auto"):
            ok, err = refresh_usd_egp()
            if not ok: fx_note = f"\n\n⚠️ تعذر تحديث سعر الصرف الآن، وسيظل آخر سعر محفوظ مستخدمًا: {esc(err)}"
        edit(cid,mid,api_settings_text()+fx_note,api_settings_kb())
    elif data == "api_set_key":
        save_state(uid,{"step":"api_key"}); edit(cid,mid,"🔑 ابعت API Key الخاص بـ SMMXServer هنا.\n\nالمفتاح هيتخزن في قاعدة بيانات البوت، ومش هيظهر في الرسائل بعد الحفظ.")
    elif data == "api_set_fx":
        save_state(uid,{"step":"api_fx"}); edit(cid,mid,"💱 ابعت سعر تحويل 1 دولار أمريكي إلى الجنيه المصري.\nمثال: 50.00\n\nسيتم إيقاف التحديث التلقائي والاعتماد على السعر الذي تدخله.")
    elif data == "api_auto_fx":
        cfg = supplier_cfg()
        cfg["usd_egp_auto"] = True
        save_supplier_cfg(cfg)
        ok, err = refresh_usd_egp(force=True)
        if ok:
            edit(cid,mid,api_settings_text()+"\n\n✅ تم تفعيل تحديث سعر الدولار تلقائيًا.",api_settings_kb())
        else:
            edit(cid,mid,api_settings_text()+f"\n\n⚠️ لم ينجح جلب السعر الآن: {esc(err)}\nسيتم الاحتفاظ بآخر سعر محفوظ والمحاولة مرة أخرى عند فتح الإعدادات.",api_settings_kb())
    elif data == "api_test":
        try:
            result=supplier_request("balance")
            if not isinstance(result,dict) or "balance" not in result: raise ValueError("استجابة الرصيد لا تحتوي على balance.")
            cfg=supplier_cfg(); cfg["balance"]=result.get("balance"); cfg["currency"]=result.get("currency","USD"); cfg["tested_at"]=int(time.time()); cfg["test_ok"]=True; save_supplier_cfg(cfg)
            edit(cid,mid,api_settings_text()+"\n\n✅ <b>الاتصال ناجح.</b>",api_settings_kb())
        except Exception as e:
            cfg=supplier_cfg(); cfg["test_ok"]=False; save_supplier_cfg(cfg)
            edit(cid,mid,api_settings_text()+f"\n\n❌ <b>فشل الاختبار:</b> {esc(str(e)[:300])}",api_settings_kb())
    elif data == "api_fetch":
        try:
            result=supplier_request("services")
            if not isinstance(result,list): raise ValueError("استجابة الخدمات ليست قائمة بالشكل المتوقع.")
            clean=[]
            invalid_limits=0
            invalid_rows=0
            seen_service_ids=set()
            for x in result:
                if not isinstance(x,dict) or not x.get("service"):
                    invalid_rows += 1
                    continue
                provider_id=str(x.get("service")).strip()
                if not provider_id or provider_id in seen_service_ids:
                    invalid_rows += 1
                    continue
                seen_service_ids.add(provider_id)
                # Never invent provider limits; reject missing or malformed min/max.
                try:
                    min_num=float(x.get("min"))
                    max_num=float(x.get("max"))
                    if not min_num.is_integer() or not max_num.is_integer():
                        raise ValueError("Non-integer provider limits")
                    minimum=int(min_num)
                    maximum=int(max_num)
                    if minimum < 1 or maximum < minimum:
                        raise ValueError("Invalid provider limits")
                except (TypeError, ValueError, OverflowError):
                    invalid_limits += 1
                    continue
                entry = {"service":str(x.get("service")),"name":str(x.get("name","")),"type":str(x.get("type","")),"category":str(x.get("category","")),"description":supplier_service_description(x),"rate":str(x.get("rate","0")),"min":minimum,"max":maximum,"refill":bool(x.get("refill",False)),"cancel":bool(x.get("cancel",False))}
                average_time = str(x.get("average_time") or "").strip()
                if average_time:
                    entry["average_time"] = average_time
                clean.append(entry)
            if not clean:
                raise ValueError("المورد لم يرجع خدمات بحدود min/max صحيحة؛ لم يتم استبدال القائمة القديمة.")
            if invalid_limits or invalid_rows:
                raise ValueError(
                    "قائمة المورد غير مكتملة أو تحتوي بيانات غير صالحة "
                    "({} حدود غير صحيحة، {} صفوف غير صالحة/مكررة). "
                    "لم نحذف أو نحدّث أي منتج لحماية المتجر.".format(invalid_limits, invalid_rows)
                )
            description_diag = supplier_description_diagnostics(result)
            db_set("topreach:supplier:smmxserver:services",clean)
            cfg=supplier_cfg()
            cfg["services_fetched_at"]=int(time.time())
            cfg["services_invalid_limits"]=invalid_limits
            save_supplier_cfg(cfg)

            # Fetching a fresh provider catalog must also synchronize the live
            # customer catalog; otherwise the bot keeps displaying stale saved
            # product names, rates and limits until a separate manual import.
            sync_report = None
            if float(cfg.get("usd_egp", 0) or 0) > 0:
                sync_report = import_all_supplier_services()

            kb,msg=api_services_page(0)
            sync_line = ""
            if sync_report:
                added, skipped, _margin, activated, _total, price_updated, _linked, removed_count, refunded_count = sync_report
                sync_line = (
                    f"\n\n🔄 <b>تم تحديث المتجر تلقائيًا:</b>"
                    f"\n🆕 خدمات جديدة: {added}"
                    f"\n♻️ خدمات تم تحديث بياناتها/تفعيلها: {activated}"
                    f"\n💰 أسعار تم تحديثها: {price_updated}"
                    f"\n🗑 خدمات حذفها المورد وتم حذفها من المتجر: {removed_count}"
                    f"\n↩️ طلبات معلقة أُلغيت واستُردت: {refunded_count}"
                    f"\n⏭ خدمات مستبعدة لبيانات غير صالحة: {skipped}"
                )
            else:
                sync_line = "\n\n⚠️ تم حفظ القائمة، لكن لم تتم مزامنة الأسعار والمنتجات لأن سعر الدولار غير مضبوط."
            diag_paths = ", ".join(description_diag["paths"]) if description_diag["paths"] else "لم يتم العثور على حقول وصف نصية في عينة الاستجابة"
            diag_sample = ", ".join(description_diag["sample_keys"]) if description_diag["sample_keys"] else "لا توجد مفاتيح ظاهرة"
            diag_line = (
                f"\n\n🔎 <b>تشخيص وصف المورد (أسماء الحقول فقط):</b>"
                f"\n📋 الخدمات المفحوصة: {description_diag['inspected']}"
                f"\n📝 خدمات بها وصف قابل للقراءة: {description_diag['described']}"
                f"\n🔑 مسارات حقول الوصف المكتشفة: <code>{esc(diag_paths[:500])}</code>"
                f"\n🧩 مفاتيح أول خدمة: <code>{esc(diag_sample[:500])}</code>"
            )
            edit(cid,mid,f"✅ تم جلب {len(clean)} خدمة بحدود صحيحة من المورد.\n⚠️ خدمات مستبعدة لغياب/خطأ الحدود: {invalid_limits}{sync_line}{diag_line}\n\n"+msg,kb)
        except Exception as e:
            edit(cid,mid,f"❌ تعذر جلب الخدمات: {esc(str(e)[:300])}",[[{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}]])
    elif data == "api_import_all":
        if not supplier_cfg().get("usd_egp"):
            edit(cid,mid,"⚠️ حدّث سعر الدولار أولًا حتى تُحسب تكلفة وسعر بيع الخدمات بالجنيه بشكل صحيح.",[[{"text":"🔄 تحديث سعر الدولار","callback_data":"api_auto_fx"}],[{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}]])
            return
        edit(cid,mid,"⏳ جاري جلب قائمة SMMXServer الحية ومطابقة أكوادها قبل إعادة بناء المتجر...\nمن فضلك انتظر حتى تظهر نتيجة العملية.")
        try:
            # Never rebuild from a previously cached list: request the provider's
            # current API catalog immediately before replacing the local products.
            live_result = supplier_request("services")
            if not isinstance(live_result, list) or not live_result:
                raise ValueError("المورد لم يرجع قائمة خدمات حية صالحة.")
            fresh_catalog = []
            seen_provider_ids = set()
            invalid_rows = 0
            for row in live_result:
                if not isinstance(row, dict):
                    invalid_rows += 1
                    continue
                provider_id = str(row.get("service") or "").strip()
                if not provider_id or provider_id in seen_provider_ids:
                    invalid_rows += 1
                    continue
                try:
                    minimum_f = float(row.get("min"))
                    maximum_f = float(row.get("max"))
                    rate_f = float(row.get("rate"))
                    if (not minimum_f.is_integer() or not maximum_f.is_integer()
                            or minimum_f < 1 or maximum_f < minimum_f or rate_f <= 0):
                        raise ValueError("Invalid provider fields")
                except (TypeError, ValueError, OverflowError):
                    invalid_rows += 1
                    continue
                seen_provider_ids.add(provider_id)
                entry = {
                    "service": provider_id,
                    "name": str(row.get("name") or ""),
                    "type": str(row.get("type") or ""),
                    "category": str(row.get("category") or ""),
                    "description": supplier_service_description(row),
                    "rate": str(row.get("rate")),
                    "min": int(minimum_f),
                    "max": int(maximum_f),
                    "refill": bool(row.get("refill", False)),
                    "cancel": bool(row.get("cancel", False)),
                }
                average_time = str(row.get("average_time") or "").strip()
                if average_time:
                    entry["average_time"] = average_time
                fresh_catalog.append(entry)
            if not fresh_catalog:
                raise ValueError("كل سجلات المورد بها أكواد أو أسعار أو حدود غير صالحة؛ لم يتم تغيير المتجر.")
            db_set("topreach:supplier:smmxserver:services", fresh_catalog)
            fresh_cfg = supplier_cfg()
            fresh_cfg["services_fetched_at"] = int(time.time())
            fresh_cfg["services_invalid_limits"] = invalid_rows
            save_supplier_cfg(fresh_cfg)
            catalog = fresh_catalog
            edit(cid,mid,f"⏳ تم جلب {len(catalog)} خدمة مباشرة من المورد. جاري إعادة بناء المتجر باستخدام أكواد المورد الأصلية فقط...")
            added, skipped, margin, activated, catalog_total, price_updated, auto_linked, _removed, _refunded = import_all_supplier_services(replace_all=True)
            current_services = [x for x in get_services() if x.get("supplier") == "smmxserver"]
            current_total = len(current_services)
            imported_provider_ids = {str(x.get("supplier_service_id") or "").strip() for x in current_services}
            live_provider_ids = {str(x.get("service") or "").strip() for x in fresh_catalog}
            mismatch_count = sum(1 for x in current_services if str(x.get("supplier_service_id") or "").strip() not in live_provider_ids)
            if mismatch_count:
                raise RuntimeError("اكتشف النظام أكوادًا غير مطابقة للقائمة الحية؛ تم إيقاف تأكيد الاستيراد.")
            edit(cid,mid,f"✅ <b>تم بناء المتجر من قائمة المورد الحية</b>\n\n🔄 تم جلب القائمة من SMMXServer مباشرة قبل الاستيراد.\n📥 خدمات المورد الصالحة: {len(fresh_catalog)}\n🆕 منتجات جديدة: {added}\n⏭ خدمات مستبعدة لبيانات غير صالحة: {skipped + invalid_rows}\n🔎 أكواد المنتجات المستوردة المطابقة للقائمة الحية: {current_total}\n❌ أكواد غير مطابقة: 0\n\n💰 التسعير: العميل العادي = تكلفة المورد + 3 ج / 1000، وموزع API = تكلفة المورد + 2 ج / 1000.\n👁 الأنواع غير المدعومة تظل مخفية.\n\n🔒 لم يتم المساس بحسابات العملاء أو الأرصدة أو الطلبات السابقة.",[[{"text":"🛍 إدارة الخدمات","callback_data":"admin_products"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
        except Exception as e:
            edit(cid,mid,"❌ فشل الاستيراد من القائمة الحية: "+esc(str(e)[:350])+"\n\nلم يتم تأكيد اكتمال العملية. لم يتم اعتماد أكواد غير متطابقة.",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}],[{"text":"📥 جلب خدمات المورد","callback_data":"api_fetch"}]])
    elif data.startswith("match_report:"):
        if not is_admin(uid): edit(cid,mid,"❌ غير مسموح."); return
        try: page=max(0,int(data.split(":",1)[1]))
        except: page=0
        locals_unlinked=unmatched_local_services()
        size=8; start=page*size; chunk=locals_unlinked[start:start+size]
        kb=[]
        for local in chunk:
            matches=unmatched_service_matches(local,1)
            hint=f" ← مرشح #{matches[0][1].get('service')}" if matches else " ← لا يوجد مرشح واضح"
            kb.append([{"text":f"#{local.get('id')} {str(local.get('name','خدمة'))[:28]}{hint}","callback_data":f"match_local:{local.get('id')}:0"}])
        nav=[]
        if page>0: nav.append({"text":"⬅ السابق","callback_data":f"match_report:{page-1}"})
        if start+size<len(locals_unlinked): nav.append({"text":"التالي ➡","callback_data":f"match_report:{page+1}"})
        if nav: kb.append(nav)
        kb.append([{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}])
        edit(cid,mid,f"🧭 <b>تقرير مطابقة الخدمات</b>\n\nالخدمات المحلية غير المربوطة: {len(locals_unlinked)}\nاختر خدمة لعرض أفضل 3 مرشحين من المورد. لا يتم أي ربط تلقائي من هذه الشاشة.",kb)
    elif data.startswith("match_local:"):
        if not is_admin(uid): edit(cid,mid,"❌ غير مسموح."); return
        parts=data.split(":"); local_id=parts[1] if len(parts)>1 else ""
        try: page=max(0,int(parts[2])) if len(parts)>2 else 0
        except: page=0
        local=next((z for z in get_services() if str(z.get("id"))==local_id),None)
        if not local or local.get("supplier") == "smmxserver":
            edit(cid,mid,"الخدمة المحلية غير موجودة أو مرتبطة بالفعل بالمورد الجديد.",[[{"text":"⬅ التقرير","callback_data":"match_report:0"}]]); return
        matches=unmatched_service_matches(local,10)
        kb=[]
        for score,p,platform,sub,rate,cost,minimum,maximum in matches:
            sid=str(p.get("service"))
            kb.append([{"text":f"🔗 #{sid} | {rate:g}$ | {cost:.3f}ج","callback_data":f"match_pick:{local_id}:{sid}"}])
        kb.append([{"text":"⬅ خدمات غير مربوطة","callback_data":"match_report:0"}])
        details=f"🛍 <b>الخدمة المحلية #{esc(local_id)}</b>\n{esc(local.get('name'))}\nالمنصة: {esc(ar_platform(local.get('platform')))} | القسم: {esc(local.get('sub',''))}\nسعر العميل الحالي: {float(local.get('price',0) or 0):.2f} ج / 1000\n"
        if not matches:
            diag, samples = unmatched_service_match_diagnostics(local)
            details += (
                "\n⚠️ لم تظهر مرشحات مطابقة في كتالوج المورد."
                f"\n\n📊 فحص الكتالوج:"
                f"\n• إجمالي خدمات المورد: {diag['total']}"
                f"\n• خدمات غير مرتبطة: {diag['unused']}"
                f"\n• خدمات على فيسبوك أو منصتها غير محددة: {diag['same_or_unknown_platform']}"
                f"\n• مرشحات تبدو خاصة بالمتابعين: {diag['follower_candidates']}"
                f"\n• خدمات لها سعر صالح: {diag['positive_rate']}"
            )
            if samples:
                details += "\n\n🔎 أمثلة من كتالوج المورد:\n" + "\n".join(esc(x) for x in samples)
            details += "\n\nحدّث قائمة خدمات المورد من إعداداته، ثم أعد فتح التقرير."
        for i,(score,p,platform,sub,rate,cost,minimum,maximum) in enumerate(matches,1):
            shown_platform = ar_platform(platform) if platform else "غير محددة"
            details+=(
                f"\n\n<b>المرشح {i}</b>\n"
                f"{esc(ar_service_text(p.get('name')))}\n"
                f"ID المورد: <code>{esc(p.get('service'))}</code>\n"
                f"المنصة: {esc(shown_platform)} | القسم: {esc(ar_service_text(sub))}\n"
                f"تصنيف المورد الأصلي: {esc(p.get('category') or 'غير محدد')}\n"
                f"النوع الأصلي: {esc(p.get('type') or 'غير محدد')}\n"
                f"سعر المورد: {rate:g} USD | التكلفة: {cost:.4f} ج / 1000\n"
                f"الحدود: {minimum} - {maximum}"
            )
        edit(cid,mid,details,kb)
    elif data.startswith("match_pick:"):
        if not is_admin(uid): edit(cid,mid,"❌ غير مسموح."); return
        parts=data.split(":"); local_id=parts[1] if len(parts)>1 else ""; sid=parts[2] if len(parts)>2 else ""
        local=next((z for z in get_services() if str(z.get("id"))==local_id),None)
        catalog=db_get("topreach:supplier:smmxserver:services",[])
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not local or not provider or local.get("supplier") == "smmxserver":
            edit(cid,mid,"تعذر العثور على الخدمة أو أنها مرتبطة بالفعل بالمورد الجديد."); return
        matches=unmatched_service_matches(local,100)
        chosen=next((z for z in matches if str(z[1].get("service"))==sid),None)
        if not chosen:
            edit(cid,mid,"المرشح لم يعد متاحًا أو لا يطابق المنصة. أعد فتح التقرير."); return
        score,p,platform,sub,rate,cost,minimum,maximum=chosen
        if cost<=0:
            edit(cid,mid,"⚠️ حدد سعر الدولار من إعدادات المورد أولًا.",[[{"text":"إعدادات المورد","callback_data":"admin_api"}]]); return
        edit(cid,mid,f"⚠️ <b>تأكيد ربط الخدمة</b>\n\nالمحلية: {esc(local.get('name'))} (#{esc(local_id)})\nالمورد: {esc(ar_service_text(provider.get('name')))}\nمعرف المورد: <code>{esc(sid)}</code>\nالتكلفة: {cost:.4f} ج / 1000\nسعر العميل بعد الربط: {supplier_sale_price(cost, minimum_profit=3.0):.2f} ج / 1000\n\nهل تؤكد الربط؟",[[{"text":"✅ تأكيد الربط","callback_data":f"match_confirm:{local_id}:{sid}"},{"text":"❌ إلغاء","callback_data":f"match_local:{local_id}:0"}]])
    elif data.startswith("match_confirm:"):
        if not is_admin(uid): edit(cid,mid,"❌ غير مسموح."); return
        parts=data.split(":"); local_id=parts[1] if len(parts)>1 else ""; sid=parts[2] if len(parts)>2 else ""
        services=get_services(); local=next((z for z in services if str(z.get("id"))==local_id),None)
        catalog=db_get("topreach:supplier:smmxserver:services",[])
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not local or not provider or local.get("supplier") == "smmxserver" or any(z is not local and z.get("supplier")=="smmxserver" and str(z.get("supplier_service_id"))==sid for z in services):
            edit(cid,mid,"⚠️ تعذر الربط: الخدمة غير متاحة أو مرتبطة بالفعل."); return
        cfg=supplier_cfg()
        try:
            rate=float(provider.get("rate",0) or 0); fx=float(cfg.get("usd_egp",0) or 0)
            if rate<=0 or fx<=0: raise ValueError()
            cost=round(rate*fx,4)
            minimum=max(1,int(float(provider.get("min",1) or 1)))
            maximum=max(minimum,int(float(provider.get("max",100000) or 100000)))
        except (TypeError,ValueError):
            edit(cid,mid,"⚠️ لا يمكن الربط قبل تحديد سعر الدولار والتأكد من بيانات المورد."); return
        provider_type=str(provider.get("type") or "Default")
        local.update({"supplier":"smmxserver","supplier_service_id":sid,"supplier_rate_usd":rate,"cost":cost,"price":supplier_sale_price(cost, minimum_profit=3.0),"min":minimum,"max":maximum,"provider_type":provider_type,"refill":bool(provider.get("refill",False)),"cancel":bool(provider.get("cancel",False)),"api_enabled":service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments"),"hidden":service_provider_kind({"provider_type": provider_type}) == "unsupported","needs_review":service_provider_kind({"provider_type": provider_type}) == "unsupported","supplier_price_mode":"auto","supplier_linked_at":int(time.time())})
        local["desc"]=(str(local.get("desc") or "")[:350]+f"\nربط SMMXServer من تقرير المطابقة: {sid}").strip()
        save_services(services)
        edit(cid,mid,f"✅ <b>تم الربط بنجاح</b>\nالخدمة: {esc(local.get('name'))} (#{esc(local_id)})\nكود المورد: <code>{esc(sid)}</code>\nتكلفة المورد: {cost:.4f} ج / 1000\nسعر العميل الجديد: {float(local.get('price',0) or 0):.2f} ج / 1000",[[{"text":"⬅ تقرير المطابقة","callback_data":"match_report:0"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
    elif data.startswith("api_page:"):
        try: page=max(0,int(data.split(":",1)[1]))
        except: page=0
        kb,msg=api_services_page(page); edit(cid,mid,msg,kb)
    elif data.startswith("api_svc:"):
        sid=data.split(":",1)[1]; catalog=db_get("topreach:supplier:smmxserver:services",[])
        x=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not x: edit(cid,mid,"الخدمة غير موجودة في القائمة المحفوظة."); return
        cfg=supplier_cfg(); fx=float(cfg.get("usd_egp",0) or 0); cost=supplier_rate_egp(x.get("rate",0))
        txt=(f"🧾 <b>{esc(ar_service_text(x.get('name')))}</b>\n\n🆔 معرف المورد: <code>{esc(sid)}</code>\n📂 التصنيف: {esc(ar_service_text(x.get('category')))}\n🔧 النوع: {esc(ar_service_text(x.get('type')))}\n💵 سعر المورد: {esc(x.get('rate'))} USD / 1000\n💱 التكلفة التقريبية: {cost:.4f} ج / 1000" if fx>0 else f"🧾 <b>{esc(ar_service_text(x.get('name')))}</b>\n\n🆔 معرف المورد: <code>{esc(sid)}</code>\n📂 التصنيف: {esc(ar_service_text(x.get('category')))}\n🔧 النوع: {esc(ar_service_text(x.get('type')))}\n💵 سعر المورد: {esc(x.get('rate'))} USD / 1000\n💱 حدد سعر الدولار أولاً لحساب التكلفة بالجنيه.")
        average_time = str(x.get("average_time") or "").strip()
        if average_time:
            txt += f"\n⏱ متوسط وقت التنفيذ: {esc(average_time)}"
        provider_description = str(x.get("description") or x.get("Description") or x.get("desc") or "").strip()
        txt += f"\n\n📝 <b>Description:</b>\n{esc(provider_description[:1500] if provider_description else 'المورد لم يرسل وصفًا لهذه الخدمة')}"
        txt+=f"\n📊 الحدود: {x.get('min')} - {x.get('max')}"
        edit(cid,mid,txt,[[{"text":"➕ استيراد كخدمة جديدة","callback_data":f"api_import:{sid}"}],[{"text":"🔗 ربط بخدمة موجودة","callback_data":f"api_link_page:{sid}:0"}],[{"text":"⬅ قائمة الخدمات","callback_data":"api_page:0"}]])
    elif data.startswith("api_link_page:"):
        parts=data.split(":")
        sid=parts[1] if len(parts)>1 else ""
        try: page=max(0,int(parts[2])) if len(parts)>2 else 0
        except: page=0
        catalog=db_get("topreach:supplier:smmxserver:services",[])
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not provider: edit(cid,mid,"خدمة المورد غير موجودة.",[[{"text":"⬅ قائمة المورد","callback_data":"api_page:0"}]]); return
        services=get_services()
        linked_ids={str(z.get("supplier_service_id")) for z in services if z.get("supplier")=="smmxserver"}
        choices=[z for z in services if z.get("supplier") != "smmxserver" and not str(z.get("supplier_service_id") or "").strip()]
        size=10; start=page*size; chunk=choices[start:start+size]
        kb=[]
        for item in chunk:
            label=f"#{item.get('id')} {str(item.get('name','خدمة'))[:30]}"
            kb.append([{"text":label,"callback_data":f"api_link:{sid}:{item.get('id')}"}])
        nav=[]
        if page>0: nav.append({"text":"⬅ السابق","callback_data":f"api_link_page:{sid}:{page-1}"})
        if start+size<len(choices): nav.append({"text":"التالي ➡","callback_data":f"api_link_page:{sid}:{page+1}"})
        if nav: kb.append(nav)
        kb.append([{"text":"⬅ تفاصيل خدمة المورد","callback_data":f"api_svc:{sid}"}])
        edit(cid,mid,f"🔗 <b>ربط خدمة موجودة</b>\n\nخدمة المورد: <b>{esc(ar_service_text(provider.get('name')))}</b>\nمعرف المورد: <code>{esc(sid)}</code>\n\nاختار الخدمة الموجودة في متجرك لربطها بها. سيتم تحديث سعرها حسب تكلفة المورد + 3 جنيه لكل 1000.\nالخدمات المتاحة: {len(choices)}\nالصفحة: {page+1}",kb)
    elif data.startswith("api_link:"):
        parts=data.split(":")
        if len(parts)<3: edit(cid,mid,"بيانات الربط غير مكتملة."); return
        sid, local_id=parts[1],parts[2]
        catalog=db_get("topreach:supplier:smmxserver:services",[])
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        services=get_services()
        target=next((z for z in services if str(z.get("id"))==local_id),None)
        if not provider or not target:
            edit(cid,mid,"تعذر العثور على خدمة المورد أو الخدمة المحلية."); return
        if target.get("supplier") == "smmxserver" and str(target.get("supplier_service_id") or ""):
            edit(cid,mid,"⚠️ الخدمة المحلية مرتبطة بالفعل بالمورد الجديد."); return
        if any(z is not target and z.get("supplier")=="smmxserver" and str(z.get("supplier_service_id"))==sid for z in services):
            edit(cid,mid,"⚠️ خدمة المورد دي مربوطة بالفعل بخدمة أخرى في متجرك."); return
        cfg=supplier_cfg()
        try:
            rate_usd=float(provider.get("rate",0) or 0)
            fx=float(cfg.get("usd_egp",0) or 0)
            if rate_usd<=0 or fx<=0: raise ValueError()
            cost=round(rate_usd*fx,4)
        except (TypeError,ValueError):
            edit(cid,mid,"⚠️ لا يمكن الربط قبل تحديد سعر الدولار والتأكد من سعر المورد."); return
        target["supplier"]="smmxserver"
        target["supplier_service_id"]=sid
        target["supplier_rate_usd"]=rate_usd
        target["cost"]=cost
        target["price"]=supplier_sale_price(cost, minimum_profit=3.0)
        provider_type=str(provider.get("type") or "Default")
        target["provider_type"]=provider_type
        target["refill"]=bool(provider.get("refill",False))
        target["cancel"]=bool(provider.get("cancel",False))
        target["api_enabled"]=service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments")
        target["hidden"]=service_provider_kind({"provider_type": provider_type}) == "unsupported"
        target["needs_review"]=service_provider_kind({"provider_type": provider_type}) == "unsupported"
        target["supplier_price_mode"]="auto"
        target["supplier_linked_at"]=int(time.time())
        target["desc"]=(str(target.get("desc") or "")[:350]+f"\nربط SMMXServer: {sid}").strip()
        save_services(services)
        edit(cid,mid,f"✅ <b>تم ربط الخدمة بنجاح</b>\n\n🛍 خدمة متجرك: {esc(target.get('name'))} (#{esc(local_id)})\n🔗 معرف المورد: <code>{esc(sid)}</code>\n💸 تكلفة المورد: {cost:.4f} ج / 1000\n💰 سعر البيع الجديد: {float(target.get('price',0) or 0):.2f} ج / 1000\n\nأصبح بإمكان API حساب سعر الموزع من تكلفة المورد، ويمكن إرسال الطلب للمورد عند تفعيل الوضع التلقائي.",[[{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}],[{"text":"🛍 إدارة الخدمات","callback_data":"admin_products"}]])
    elif data.startswith("api_import:"):
        sid=data.split(":",1)[1]; catalog=db_get("topreach:supplier:smmxserver:services",[]); x=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not x: edit(cid,mid,"الخدمة غير موجودة."); return
        save_state(uid,{"step":"api_import_price","provider_service":x}); edit(cid,mid,f"➕ استيراد الخدمة: {esc(x.get('name'))}\n\nابعت سعر البيع الذي سيظهر للعميل لكل 1000 بالجنيه المصري.")
    elif data.startswith("api_mode:"):
        mode=data.split(":",1)[1]; cfg=supplier_cfg()
        if mode=="automatic":
            if not cfg.get("api_key") or not cfg.get("test_ok") or not cfg.get("usd_egp"):
                edit(cid,mid,"⚠️ لا يمكن تفعيل التلقائي قبل إضافة المفتاح، ونجاح اختبار الاتصال، وتحديد سعر الدولار.",api_settings_kb()); return
            cfg["mode"]="automatic"; save_supplier_cfg(cfg)
            edit(cid,mid,"🤖 تم اختيار الوضع التلقائي.\n\nتنبيه: لن تُرسل إلا الخدمات التي تم استيرادها وربطها بمعرف مورد. اختبر على طلب صغير أولاً، وتأكد من وجود رصيد كافٍ لدى المورد.",api_settings_kb()); return
        cfg["mode"]="manual"; save_supplier_cfg(cfg); edit(cid,mid,"🖐 تم تفعيل الوضع اليدوي.",api_settings_kb())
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
        details=[]
        for i, x in enumerate(lst):
            cur=x.get("currency","EGP")
            if x.get("method")=="Binance":
                details.append(f"\n🟡 #{x.get('no')} | {esc(x.get('amount'))} {cur} | UID {esc(x.get('uid'))}\nNetwork: {esc(x.get('network'))}\nTxID: <code>{esc(x.get('transaction_id'))}</code>")
            kb.append([{"text": f"✅ {esc(x['amount'])} {cur} - {esc(x['uid'])} - #{x.get('no')}", "callback_data": f"at_ok:{i}"}, {"text": "❌", "callback_data": f"at_no:{i}"}])
        edit(cid, mid, "⏳ <b>شحن معلق:</b>" + "".join(details) + "\n\nتحقق من وصول التحويل فعليًا على Binance قبل الموافقة.", kb)
    elif data.startswith("at_ok:"):
        try:
            i = int(data[6:]); lst = get_list("topreach:pending_topup")
            if i < 0 or i >= len(lst): edit(cid, mid, "طلب الشحن غير موجود أو تمت معالجته."); return
            x = lst[i]; all_topups = get_list("topreach:all_topups")
            record = next((z for z in all_topups if str(z.get("no")) == str(x.get("no"))), None)
            if not record or record.get("status") != "pending":
                edit(cid, mid, "تمت معالجة طلب الشحن مسبقًا."); return
            credit_currency = x.get("currency", "EGP")
            u = get_user(str(x["uid"])); wallet_credit(u, float(x["amount"]), credit_currency); save_user(u)
            record["status"] = "done"; record["approved_at"] = int(time.time())
            save_list("topreach:all_topups", all_topups)
            save_list("topreach:pending_topup", [z for z in lst if str(z.get("no")) != str(x.get("no"))])
            update_all_topup(x.get("no"), "done")
            send(str(x["uid"]), f"✅ تم شحن {esc(x['amount'])} {credit_currency} - طلب #{x.get('no')}")
            edit(cid, mid, f"✅ تم الشحن #{x.get('no')}.")
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            edit(cid, mid, f"تعذر اعتماد الشحن: {esc(str(exc))}")
    elif data.startswith("at_no:"):
        try:
            i = int(data[6:]); lst = get_list("topreach:pending_topup")
            if i < 0 or i >= len(lst): edit(cid, mid, "طلب الشحن غير موجود أو تمت معالجته."); return
            x = lst[i]; all_topups = get_list("topreach:all_topups")
            record = next((z for z in all_topups if str(z.get("no")) == str(x.get("no"))), None)
            if not record or record.get("status") != "pending":
                edit(cid, mid, "تمت معالجة طلب الشحن مسبقًا."); return
            record["status"] = "rejected"; record["rejected_at"] = int(time.time())
            save_list("topreach:all_topups", all_topups)
            save_list("topreach:pending_topup", [z for z in lst if str(z.get("no")) != str(x.get("no"))])
            update_all_topup(x.get("no"), "rejected")
            edit(cid, mid, f"❌ تم الرفض #{x.get('no')}.")
        except (ValueError, TypeError, IndexError) as exc:
            edit(cid, mid, f"تعذر رفض الشحن: {esc(str(exc))}")
    elif data == "admin_search": save_state(uid, {"step": "search_user"}); edit(cid, mid, "🔍 ابعت ID المستخدم:")
    elif data == "admin_users":
        users = db_get("topreach:users", [])
        txt = f"👥 <b>المستخدمين: {len(users)}</b>\n\n"
        for u2 in users[:20]:
            uu = get_user(u2); txt += f"🆔 {esc(u2)} | 💰 {esc(uu['topup'])} ج\n"
        edit(cid, mid, txt, [[{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}]])
    elif data == "admin_add": save_state(uid, {"step": "add_name"}); edit(cid, mid, "➕ ابعت اسم الخدمة:")
    elif data == "usrsearch_start":
        clear_state(uid)
        save_state(uid, {"step": "service_search_query"})
        edit(cid, mid, "🔎 ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث." if user_lang(uid) != "en" else "🔎 Send the service name in Arabic or English, or enter its service code.")
    elif data.startswith("usrsearch_page:"):
        st = get_state(uid)
        if st.get("step") != "service_search_results" or not st.get("query"):
            edit(cid, mid, "ابدأ البحث من جديد." if user_lang(uid) != "en" else "Please start a new search.", [[{"text":"🔎 بحث عن خدمة" if user_lang(uid)!="en" else "🔎 Search Services","callback_data":"usrsearch_start"}]])
            return
        try: page = max(0, int(data.split(":", 1)[1]))
        except: page = 0
        customer_service_search_page(uid, cid, st["query"], page, mid)
    elif data.startswith("usrsearch_serv:"):
        sid = data.split(":", 1)[1]
        service = next((x for x in get_services() if str(x.get("id")) == sid), None)
        if not service or service.get("hidden") or is_sub_hidden(service.get("platform", ""), service.get("sub", "")):
            edit(cid, mid, "الخدمة لم تعد متاحة." if user_lang(uid)!="en" else "This service is no longer available.")
            return
        st = get_state(uid)
        back_page = int(st.get("page", 0) or 0) if st.get("step") == "service_search_results" else 0
        save_state(uid, {"step":"service_search_results","query":str(st.get("query",""))[:100],"page":back_page})
        edit(cid, mid, service_card(service, uid), [
            [{"text":"🛒 اطلب الآن" if user_lang(uid)!="en" else "🛒 Order now","callback_data":f"buy:{sid}"}],
            [{"text":"⬅ نتائج البحث" if user_lang(uid)!="en" else "⬅ Search results","callback_data":f"usrsearch_page:{back_page}"}]
        ])
    elif data in ("menu_services", "menu_shop"):
        kb = customer_plats_page(0)
        if not kb: edit(cid, mid, "🛒 <b>المتجر فاضي</b>"); return
        edit(cid, mid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("plats_page:"):
        try: page = int(data.split(":", 1)[1])
        except: page = 0
        kb = customer_plats_page(page)
        edit(cid, mid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("platp:"):
        try:
            pl, page_txt = data[len("platp:"):].rsplit(":", 1)
            page = max(0, int(page_txt))
        except:
            edit(cid, mid, "تعذر فتح صفحة الأقسام."); return
        kb, page, total_pages, total_subs = customer_subs_page(pl, page)
        if total_subs == 0:
            edit(cid, mid, "مفيش أقسام في المنصة دي.", [[{"text": "⬅ المنصات", "callback_data": "menu_services"}]])
            return
        edit(cid, mid, f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>\nالصفحة: {page + 1}/{total_pages}", kb)
    elif data.startswith("plat:"):
        pl = data[5:]
        kb, page, total_pages, total_subs = customer_subs_page(pl, 0)
        if total_subs == 0:
            edit(cid, mid, "مفيش أقسام في المنصة دي.", [[{"text": "⬅ المنصات", "callback_data": "menu_services"}]])
            return
        edit(cid, mid, f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>\nالصفحة: {page + 1}/{total_pages}", kb)
    elif data.startswith(("sub:", "sub_page:", "subk:", "subp:")):
        page = 0
        pl = sub = ""
        services = get_services()
        keyed_services = None
        if data.startswith("subk:") or data.startswith("subp:"):
            parts = data.split(":")
            key = parts[1] if len(parts) > 1 else ""
            try: page = max(0, int(parts[2])) if len(parts) > 2 else 0
            except: page = 0
            keyed_services = []
            for item in services:
                item_pl = str(item.get("platform", ""))
                item_sub = str(item.get("sub", ""))
                item_key = __import__("hashlib").sha1((item_pl + "\0" + item_sub).encode("utf-8")).hexdigest()[:12]
                if item_key == key and not item.get("hidden"):
                    pl, sub = item_pl, item_sub
                    keyed_services.append(item)
            if not pl:
                edit(cid, mid, "القسم غير موجود أو لم تعد به خدمات متاحة.", [[{"text": "⬅ المنصات", "callback_data": "menu_services"}]])
                return
        elif data.startswith("sub_page:"):
            rest = data[len("sub_page:"):]
            try: pl, sub, page_txt = rest.rsplit("|", 2); page = max(0, int(page_txt))
            except: edit(cid, mid, "تعذر فتح صفحة الخدمات."); return
        else:
            pl, sub = data[4:].split("|", 1)
        if is_sub_hidden(pl, sub): edit(cid, mid, "القسم ده مخفي."); return
        servs = keyed_services if keyed_services is not None else [x for x in services if x["platform"] == pl and x.get("sub") == sub and not x.get("hidden")]
        size = 8
        total_pages = max(1, (len(servs) + size - 1) // size)
        page = max(0, min(page, total_pages - 1))
        start = page * size
        chunk = servs[start:start + size]
        kb = []
        key = __import__("hashlib").sha1((str(pl) + "\0" + str(sub)).encode("utf-8")).hexdigest()[:12]
        for item in chunk:
            shown_price = money(item.get("price", 0), user_currency(uid))
            kb.append([{"text": f"{plat_emoji(pl)} {esc(item['name'])} - {esc(shown_price)} / 1000", "callback_data": f"servp:{item['id']}|{page}"}])

        if total_pages > 1:
            nav = []
            if page > 0:
                nav.append({"text": "⬅ السابق", "callback_data": f"subp:{key}:{page - 1}"})
            nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": f"subp:{key}:0"})
            if page < total_pages - 1:
                nav.append({"text": "التالي ➡", "callback_data": f"subp:{key}:{page + 1}"})
            kb.append(nav)

        kb.append([{"text": "⬅ الأقسام", "callback_data": f"plat:{pl}"}])
        edit(cid, mid, f"📂 <b>{esc(pl)} - {esc(sub)}</b>\nعدد الخدمات: {len(servs)}\nالصفحة: {page + 1}/{total_pages}", kb)
    elif data.startswith("servp:") or data.startswith("serv:"):
        if data.startswith("servp:"):
            try: sid, page_txt = data[6:].rsplit("|", 1); page = max(0, int(page_txt))
            except: edit(cid, mid, "تعذر فتح الخدمة."); return
        else:
            sid = data[5:]; page = 0
        s = next((x for x in get_services() if x["id"] == sid), None)
        if not s or s.get("hidden") or is_sub_hidden(s["platform"], s.get("sub", "")): return
        key = __import__("hashlib").sha1((str(s["platform"]) + "\0" + str(s.get("sub", ""))).encode("utf-8")).hexdigest()[:12]
        edit(cid, mid, service_card(s, uid), [[{"text": "🛒 اطلب الآن", "callback_data": f"buy:{sid}"}], [{"text": "⬅ رجوع", "callback_data": f"subp:{key}:{page}"}]])
    elif data.startswith("buy:"):
        sid = data[4:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s or s.get("hidden"): return
        save_state(uid, {"step": "order_link", "sid": sid})
        tg("deleteMessage", {"chat_id": cid, "message_id": mid})
        send(cid, f"🛒 <b>{esc(s['name'])}</b>\n\n{service_input_prompt(s)}")
    elif data == "menu_topup":
        rows=[[{"text":"🟡 Binance (متاح للجميع)","callback_data":"binance_deposit"}]]
        if is_verified_egyptian(uid): rows.append([{"text":"🟣 Vodafone Cash","callback_data":"topup_vod"},{"text":"🟢 Etisalat Cash","callback_data":"topup_ets"}])
        else: rows.append([{"text":"ℹ️ وسائل الدفع المحلية للمصريين فقط","callback_data":"topup_local_info"}])
        edit(cid,mid,"💰 <b>شحن رصيد</b>\nاختار وسيلة الشحن:",rows)
    elif data == "topup_local_info":
        edit(cid,mid,egypt_topup_unavailable_text(),[[{"text":"⬅ رجوع","callback_data":"menu_topup"}]])
    elif data == "binance_deposit":
        user=get_user(uid)
        if not user.get("wallet_country_verified") or user.get("wallet_currency") not in ("EGP","USD"):
            edit(cid,mid,"🟡 <b>شحن عبر Binance</b>\nBinance متاح للجميع، لكن يجب التحقق من دولة الحساب أولًا لتحديد عملة المحفظة الصحيحة.",[[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
        cfg=payment_cfg(); cur=user_currency(uid); save_state(uid,{"step":"binance_amount","currency":cur})
        edit(cid,mid,f"🟡 <b>شحن عبر Binance</b>\nعملة محفظتك: <b>{cur}</b>\n\n📷 أرسلت لك صورة QR الخاصة بالدفع بالأسفل. امسحها من تطبيق Binance وتأكد من ظهور الحساب HAMED_ANANY قبل التحويل.\n\nابعت مبلغ الإيداع بعملة {cur} بعد مراجعة تفاصيل الدفع داخل التطبيق.",[[{"text":"⬅ إلغاء","callback_data":"menu_topup"}]])
        if not send_binance_qr(cid,cfg,cur): send(cid,"⚠️ تعذر إرسال صورة QR الآن. لم يتم بدء التحويل؛ حاول مرة أخرى لاحقًا.")
        return
    elif data in ("topup_vod", "topup_ets"):
        if not is_verified_egyptian(uid):
            edit(cid, mid, "❌ " + egypt_topup_unavailable_text(), [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
        method = "فودافون كاش" if data == "topup_vod" else "اتصالات كاش"; save_state(uid, {"step": "topup_amount", "method": method}); edit(cid, mid, f"حول على الرقم ده:\n{VOD if data == 'topup_vod' else ETS}\n\nاكتب مبلغ التحويل بالجنيه المصري (EGP) بـ {method}:")
    elif data == "confirm_order":
        st = get_state(uid)
        if st.get("step") != "order_confirm": edit(cid, mid, "الطلب انتهى."); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): edit(cid, mid, "الخدمة مش موجودة."); return
        total = round(s["price"] * st["qty"] / 1000, 2); u = get_user(uid)
        cur = user_currency(uid)
        wallet_total = round(amount_from_egp(total, cur), 2)
        avail = wallet_balance(u, cur, "available")
        if not wallet_reserve(u, wallet_total, cur):
            display_available = avail if cur == "EGP" else avail * currency_fx_rate()
            edit(cid, mid, f"❌ رصيدك مش كافي.\nالمتاح: {esc(money(display_available, cur))}\nالمطلوب: {esc(money(total, cur))}"); return
        save_user(u)
        no = next_no()
        ord_obj = {"no": no, "uid": uid, "sid": st["sid"], "name": s["name"], "link": st["link"], "qty": st["qty"], "total": total,
            **({"comments": st.get("comments", "")} if service_provider_kind(s) == "custom_comments" else {}), "estimated_cost": round(float(s.get("cost", 0)) * st["qty"] / 1000, 2), "actual_cost": None, "profit": None, "supplier": s.get("supplier", "manual"), "supplier_service_id": s.get("supplier_service_id", ""), "api_enabled": False, "supplier_order_id": "", "status": "pending", "currency": cur, "wallet_currency": cur, "wallet_total": wallet_total}
        lst = get_list("topreach:pending_orders"); lst.append(ord_obj); save_list("topreach:pending_orders", lst)
        save_all_order(dict(ord_obj))
        clear_state(uid); edit(cid, mid, f"⏳ <b>تم استلام طلبك #{no} بنجاح، وجارٍ تجهيز طلبك.</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 الكمية: {esc(st['qty'])}\n💰 المبلغ المحجوز: {esc(money(total, cur))}")
        cfg=supplier_cfg()
        if cfg.get("mode")=="automatic" and s.get("supplier")=="smmxserver" and s.get("api_enabled") and s.get("supplier_service_id") and service_provider_kind(s) in ("default", "custom_comments"):
            try:
                if not supplier_service_is_current(s.get("supplier_service_id")):
                    raise ValueError("معرف خدمة المورد غير موجود في أحدث قائمة SMMXServer. تم إيقاف الإرسال لحماية الطلب.")
                add_params = {"service": str(s.get("supplier_service_id")), "link": st["link"]}
                if service_provider_kind(s) == "custom_comments":
                    add_params["comments"] = st.get("comments", "")
                else:
                    add_params["quantity"] = int(st["qty"])
                result=supplier_request("add", **add_params)
                if isinstance(result,dict) and result.get("order"):
                    orders=get_list("topreach:all_orders")
                    for z in orders:
                        if int(z.get("no",-1))==int(no):
                            z["supplier_order_id"]=str(result.get("order")); z["status"]="processing"; z["api_submitted_at"]=int(time.time())
                            charge=result.get("charge")
                            if charge is not None:
                                try: z["actual_cost"]=round(float(charge)*float(cfg.get("usd_egp",0)),2)
                                except: pass
                    save_list("topreach:all_orders",orders)
                    pend=get_list("topreach:pending_orders")
                    for z in pend:
                        if int(z.get("no",-1))==int(no): z["status"]="processing"
                    save_list("topreach:pending_orders",pend)
                    edit(cid,mid,f"🔄 <b>طلبك #{no} قيد التنفيذ الآن.</b>\n\n🛒 {esc(s['name'])}\n💰 المبلغ المحجوز: {esc(money(total, cur))}")
                    send(ADMIN_ID,f"🤖 طلب تلقائي #{no} أُرسل إلى SMMXServer.\nمعرف المورد: {esc(result.get('order'))}\nالخدمة: {esc(s['name'])}\nالكمية: {esc(st['qty'])}")
                else:
                    raise ValueError(str(result.get("error","استجابة المورد لم تتضمن رقم الطلب.")) if isinstance(result,dict) else "استجابة غير متوقعة من المورد.")
            except Exception as e:
                # Keep funds held: network timeouts can be ambiguous; admin must verify supplier orders before retrying.
                orders=get_list("topreach:all_orders")
                for z in orders:
                    if int(z.get("no",-1))==int(no): z["status"]="waiting_supplier"; z["api_error"]=str(e)[:300]
                save_list("topreach:all_orders",orders)
                send(cid,f"⏳ تم استلام طلبك #{no}، لكن تعذر تأكيد بدء التنفيذ حاليًا. طلبك قيد المراجعة، ورصيدك ما زال محجوزًا لحين تحديث الحالة.")
                send(ADMIN_ID,f"⚠️ تعذر تأكيد إرسال الطلب #{no} عبر API.\nالسبب: {esc(str(e)[:300])}\nراجع الطلب في لوحة الأدمن وحالة المورد قبل إعادة الإرسال.")
        else:
            if s.get("supplier") == "smmxserver" and service_provider_kind(s) == "unsupported":
                send(ADMIN_ID, f"⚠️ الخدمة #{esc(s.get('supplier_service_id'))} من نوع {esc(s.get('provider_type'))} غير مدعومة تلقائيًا ببيانات Add Order المتاحة. الطلب محفوظ للتنفيذ اليدوي.")
            send(ADMIN_ID, f"📦 <b>طلب تزويد جديد #{no}</b>\n\n🛒 {esc(s['name'])}\n🔑 كود الخدمة لدى المزود: <code>{esc(s.get('supplier_service_id') or 'غير مربوط')}</code>\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج\n🆔 {esc(uid)}")
    elif data == "cancel_order": clear_state(uid); edit(cid, mid, "❌ اتلغى الطلب.")
def ai_support_reply(uid, cid, user_text):
    """Free-tier AI support. It can explain policies but cannot change balances or orders."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        send(cid, "⚠️ خدمة الدعم الذكي غير مهيأة حاليًا. تقدر تتواصل مع الدعم البشري: " + support_link())
        return
    clean_message = str(user_text or "").strip()
    if not clean_message:
        send(cid, "اكتب سؤالك علشان أقدر أساعدك.")
        return
    if len(clean_message) > 2000:
        send(cid, "⚠️ الرسالة طويلة. اختصر سؤالك في 2000 حرف كحد أقصى.")
        return
    today = time.strftime("%Y-%m-%d", time.gmtime())
    quota_key = f"topreach:ai_support_quota:{uid}"
    quota = db_get(quota_key, {})
    if not isinstance(quota, dict) or quota.get("date") != today:
        quota = {"date": today, "count": 0}
    if int(quota.get("count", 0) or 0) >= 10:
        send(cid, "وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع " + support_link())
        return
    history_key = f"topreach:ai_support_history:{uid}"
    history = db_get(history_key, [])
    if not isinstance(history, list):
        history = []
    system_prompt = (
        "أنت موظف دعم عملاء مساعد داخل بوت TopReach لخدمات التسويق الإلكتروني. "
        "أجب بالعربية المصرية الواضحة ما لم يكتب العميل بلغة أخرى، وباختصار وهدوء. "
        "لا تدّعِ أنك موظف بشري. لا تخترع أسعارًا أو حالة طلب أو وقت تنفيذ أو سياسات غير مذكورة. "
        "يمكنك استخدام بيانات العميل الحالية التي تظهر لك في سياق النظام للإجابة عن أسئلته فقط؛ هذه البيانات للقراءة فقط ولا تستطيع تعديل الرصيد أو تنفيذ/إلغاء/استرداد طلب. "
        "لا تطلب كلمة مرور أو رمز تحقق أو API key أو بيانات دفع سرية. "
        "إذا كان السؤال عن حالة طلب بعينه، اطلب رقم الطلب ووجّه العميل إلى (طلباتي)، أو إلى الدعم البشري عند الحاجة. "
        "إذا كانت المشكلة تحتاج فحص حساب أو تنفيذ إجراء مالي، وضّح أن فريق الدعم البشري هو من يراجعها. "
        "لا تعد باسترداد أموال أو تنفيذ خدمة قبل تأكيد الإدارة. "
        "معلومات ثابتة: اسم الخدمة TopReach؛ شحن الرصيد يتم عبر وسائل الشحن المعروضة داخل البوت وبعد مراجعة الإدارة؛ "
        "أسعار الخدمات وحدودها تظهر في بطاقة الخدمة قبل تأكيد الطلب؛ "
        "الدعم البشري عبر " + SUPPORT + ". "
        "إذا لم تعرف الإجابة بوضوح، قل ذلك ووجّه العميل للدعم البشري."
    )
    # Give the model read-only facts for this customer only; never expose another user's data.
    try:
        account = get_user(str(uid))
        currency = user_currency(str(uid))
        customer_orders = [
            row for row in get_list("topreach:all_orders")
            if isinstance(row, dict) and str(row.get("uid")) == str(uid)
        ]
        pending_orders = [
            row for row in get_list("topreach:pending_orders")
            if isinstance(row, dict) and str(row.get("uid")) == str(uid)
        ]
        recent_rows = customer_orders[-6:]
        order_lines = []
        for row in recent_rows:
            order_lines.append(
                "طلب #" + str(row.get("no", "غير محدد")) +
                " | الخدمة: " + str(row.get("name", "غير محددة"))[:80] +
                " | الحالة: " + str(row.get("status", "غير محددة")) +
                " | الإجمالي: " + str(row.get("total", "غير محدد")) + " " + str(row.get("currency", currency))
            )
        for row in pending_orders:
            if not any(str(x.get("no")) == str(row.get("no")) for x in recent_rows):
                order_lines.append(
                    "طلب معلق #" + str(row.get("no", "غير محدد")) +
                    " | الخدمة: " + str(row.get("name", "غير محددة"))[:80] +
                    " | الإجمالي: " + str(row.get("total", "غير محدد")) + " " + str(row.get("currency", currency))
                )
        def display_balance(value):
            try:
                amount = float(value or 0)
                if abs(amount) < 0.01:
                    amount = 0.0
                return f"{amount:.2f}"
            except (TypeError, ValueError, OverflowError):
                return "0.00"

        customer_context = (
            "\\n\\nبيانات موثوقة للعميل الحالي فقط (للقراءة فقط):" +
            "\\nالرصيد المتاح: " + display_balance(account.get("topup", 0)) + " " + str(currency) +
            "\\nالرصيد المحجوز: " + display_balance(account.get("held", 0)) + " " + str(currency) +
            "\\nطلبات العميل الأخيرة:\\n" + ("\\n".join(order_lines) if order_lines else "لا توجد طلبات مسجلة في السجلات المتاحة.")
        )
        system_prompt += customer_context
    except Exception:
        pass
    messages = [{"role": "system", "content": system_prompt}]
    for item in history[-8:]:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str):
            messages.append({"role": item["role"], "content": item["content"][:2000]})
    messages.append({"role": "user", "content": clean_message})
    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
            json={"model": "openai/gpt-oss-20b", "messages": messages, "temperature": 0.3, "max_tokens": 500},
            timeout=(5, 18),
        )
        if response.status_code == 429:
            send(cid, "⏳ خدمة الذكاء الاصطناعي وصلت مؤقتًا لحد الاستخدام المجاني. حاول بعد قليل أو تواصل مع " + support_link())
            return
        response.raise_for_status()
        payload = response.json()
        answer = str(payload.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        if not answer:
            raise ValueError("Empty AI response")
        answer = answer[:3500]
        history.extend([{"role": "user", "content": clean_message}, {"role": "assistant", "content": answer}])
        db_set(history_key, history[-12:])
        quota["count"] = int(quota.get("count", 0) or 0) + 1
        db_set(quota_key, quota)
        send(cid, "🤖 <b>مساعد TopReach الذكي</b>\n\n" + esc(answer), [[{"text":"⏹ إنهاء المحادثة","callback_data":"ai_support_end"}]])
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        print("[AI_SUPPORT_ERROR] " + str(status or type(exc).__name__), flush=True)
        send(cid, "⚠️ مش قادر أوصل لخدمة الدعم الذكي حاليًا. حاول بعد قليل أو تواصل مع " + support_link())
    except Exception as exc:
        print("[AI_SUPPORT_ERROR] " + type(exc).__name__, flush=True)
        send(cid, "⚠️ حصلت مشكلة أثناء تجهيز الرد. تقدر تتواصل مع " + support_link())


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
    if get_state(uid).get("step") == "payment_binance_uid":
        if not is_admin(uid):
            clear_state(uid); send(cid, "❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        value = text.strip()
        if not re.fullmatch(r"[0-9]{5,20}", value):
            send(cid, "❌ Binance UID غير صالح. ابعت أرقامًا فقط (من 5 إلى 20 رقمًا)."); return
        cfg = payment_cfg()
        cfg["binance_uid"] = value
        cfg["binance_uid_updated_at"] = int(time.time())
        save_payment_cfg(cfg)
        clear_state(uid)
        send(cid, "✅ تم حفظ Binance UID في إعدادات الدفع. يظهر الآن في شاشة شحن الرصيد؛ لا تعتمد أي طلب قبل التحقق من وصول التحويل فعليًا.", [[{"text":"💳 إعدادات الدفع","callback_data":"admin_payments"}]])
        return
    if get_state(uid).get("step") == "binance_amount":
        amt=valid_amount(text)
        if amt is None: send(cid,"❌ اكتب مبلغًا صحيحًا أكبر من صفر."); return
        st=get_state(uid)
        if st.get("currency") not in ("EGP","USD"):
            clear_state(uid); send(cid,"❌ عملة المحفظة غير محددة. أعد التحقق من الدولة أولًا."); return
        st.update({"amount":round(float(amt),2),"step":"binance_network"}); save_state(uid,st)
        send(cid,f"المبلغ: {amt:.2f} {st['currency']}\nابعت اسم شبكة التحويل كما تظهر في Binance.")
        return
    if get_state(uid).get("step") == "binance_network":
        network=text.strip()
        if len(network)<2 or len(network)>40: send(cid,"❌ اكتب اسم الشبكة بشكل صحيح."); return
        st=get_state(uid); st.update({"network":network,"step":"binance_txid"}); save_state(uid,st)
        send(cid,"ابعت Transaction ID / TxID للتحويل. لا تستخدم رقمًا تجريبيًا؛ سيتم منع تكرار نفس المعاملة.")
        return
    if get_state(uid).get("step") == "binance_txid":
        txid=text.strip()
        if len(txid)<8 or len(txid)>180: send(cid,"❌ رقم المعاملة غير صالح. ابعت TxID كاملًا."); return
        all_topups=get_list("topreach:all_topups")
        if any(str(z.get("transaction_id","")).lower()==txid.lower() and str(z.get("transaction_id","")) for z in all_topups):
            send(cid,"❌ رقم المعاملة مسجل بالفعل ولا يمكن استخدامه مرة أخرى."); return
        st=get_state(uid); no=next_no()
        tobj={"no":no,"uid":uid,"amount":round(float(st["amount"]),2),"currency":st.get("currency","USD"),"method":"Binance","network":st["network"],"transaction_id":txid,"status":"pending","created_at":int(time.time())}
        pend=get_list("topreach:pending_topup"); pend.append(tobj); save_list("topreach:pending_topup",pend); save_all_topup(dict(tobj)); clear_state(uid)
        send(cid,f"⏳ تم تسجيل طلب Binance رقم #{no}.\nالمبلغ: {tobj['amount']:.2f} {tobj['currency']}\nالشبكة: {esc(tobj['network'])}\nرقم المعاملة: <code>{esc(txid)}</code>\n\nلن تتم إضافة الرصيد إلا بعد تحقق الإدارة من وصول التحويل فعليًا.")
        send(ADMIN_ID,"🟡 <b>طلب Binance جديد</b>\n"+fmt_full_topup(tobj),[[{"text":"فتح طلبات الشحن","callback_data":"admin_topup"}]])
        return
    if get_state(uid).get("step") == "ai_support":
        ai_support_reply(uid, cid, text)
        return
    if text in ("🔎 بحث عن خدمة", "بحث عن خدمة", "🔎 Search Services", "Search Services"):
        save_state(uid, {"step":"service_search_query"})
        send(cid, "🔎 ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث." if user_lang(uid)!="en" else "🔎 Send the service name in Arabic or English, or enter its service code.")
        return
    if text in ("🏠 القائمة", "القائمة", "🏠 Menu", "Menu"):
        kb = customer_plats_page(0)
        if not kb: send(cid, "🛒 <b>المتجر فاضي</b>"); return
        send(cid, "🏠 <b>القائمة - اختر المنصة:</b>", kb); return
    if text in ("🚀 خدمات التزويد", "خدمات التزويد"):
        kb = customer_plats_page(0)
        if not kb: send(cid, "🛒 <b>المتجر فاضي</b>"); return
        send(cid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("💰 شحن رصيد", "شحن رصيد", "💰 Add Funds", "Add Funds"):
        rows=[[{"text":"🟡 Binance (متاح للجميع)","callback_data":"binance_deposit"}]]
        if is_verified_egyptian(uid): rows.append([{"text":"🟣 Vodafone Cash","callback_data":"topup_vod"},{"text":"🟢 Etisalat Cash","callback_data":"topup_ets"}])
        else: rows.append([{"text":"ℹ️ وسائل الدفع المحلية للمصريين فقط","callback_data":"topup_local_info"}])
        send(cid,"💰 <b>شحن رصيد</b>\nاختار وسيلة الشحن:",rows); return
    if text in ("👤 حسابي", "حسابي", "👤 My Account", "My Account"):
        u = get_user(uid); cur = user_currency(uid); send(cid, f"👤 <b>حسابك</b>\n🆔 <code>{esc(uid)}</code>\n💱 العملة: {cur}\n💰 <b>رصيدك:</b> {esc(money(u.get('topup', 0), cur))}\n\nتقدر تشتري بيه أي خدمة من خدمات التزويد", [[{"text":"🔌 قسم API","callback_data":"menu_api"}], [{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]); return
    if text in ("📋 طلباتي", "طلباتي", "📋 My Orders", "My Orders"):
        u = get_user(uid); po = [x for x in get_list("topreach:pending_orders") if str(x.get("uid")) == str(uid)]
        txt = ""
        if po: txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- #{esc(x.get('no'))} {esc(x.get('name','خدمة'))} - {esc(money(x.get('total',0), x.get('currency','EGP')))} (محجوز)" for x in po]) + "\n\n"
        if not u.get("orders") and not po: txt = "📦 مفيش طلبات."
        elif u.get("orders"): txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- #{esc(o.get('no'))} {esc(o.get('name','خدمة'))} - {esc(money(o.get('total',0), o.get('currency','EGP')))}" for o in u.get("orders", [])])
        send(cid, txt, [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
    if text in ("🌐 تابعنا", "تابعنا", "🌐 Follow us", "Follow us"):
        send(cid, "🌐 <b>تابع TopReach على منصاتنا الرسمية:</b>\n\nاختر المنصة لفتح صفحتنا الرسمية.", [[{"text": "✈️ قناة Telegram الرسمية", "url": "https://t.me/TopReachPanel"}], [{"text": "📘 صفحة Facebook الرسمية", "url": "https://www.facebook.com/TopReachPanel"}]])
        return
    if text in ("💱 العملة", "💱 Currency", "Currency"):
        send(cid, currency_menu_text(uid), currency_menu_kb(uid)); return
    if text in ("🌐 اللغة / Language", "🌐 Language", "Language"):
        language_menu(cid); return
    if text in ("🔌 قسم API", "قسم API", "API", "🔌 API"):
        send(cid, user_api_text(uid), user_api_kb(uid)); return
    if text in ("🆘 الدعم", "الدعم", "🆘 Support", "Support"):
        save_state(uid, {"step":"ai_support"})
        send(cid, "🤖 <b>أهلًا بيك في دعم TopReach الذكي</b>\n\nاكتب سؤالك أو المشكلة اللي بتواجهك، وهحاول أساعدك. لو احتجت تدخل بشري تقدر تتواصل مع " + support_link() + ".\n\nلإنهاء المحادثة اضغط الزر بالأسفل أو اكتب /start.", [[{"text":"⏹ إنهاء المحادثة","callback_data":"ai_support_end"}]])
        return
    st = get_state(uid); step = st.get("step")
    if step == "ai_support":
        ai_support_reply(uid, cid, text)
        return
    if step == "service_search_query":
        query = text.strip()
        if len(query) < 2:
            send(cid, "❌ اكتب كلمتين على الأقل أو كود الخدمة." if user_lang(uid)!="en" else "❌ Enter at least two characters or a service code.")
            return
        if len(query) > 100:
            send(cid, "❌ البحث طويل جدًا. اختصره في 100 حرف." if user_lang(uid)!="en" else "❌ Search text is too long. Use up to 100 characters.")
            return
        customer_service_search_page(uid, cid, query, 0)
        return
    # Re-check authorization on every text step, not only when the admin menu
    # button is opened. This prevents stale moderator/admin states from being
    # used after permissions are revoked.
    step_permissions = {
        "mod_add_id": "owner",
        "cat_add_name": "cats", "cat_add_emoji": "cats",
        "cat_rename": "cats", "cat_emoji_edit": "cats",
        "edit_price": "products", "edit_cost": "products", "edit_desc": "products",
        "search_user": "search", "search_order_no": "search", "search_service_code": "products",
        "api_key": "owner", "api_fx": "owner", "api_import_price": "owner",
        "order_supplier_id": "orders", "order_actual_cost": "orders",
        "broadcast_text": "owner",
        "add_name": "products", "add_platform": "products", "add_sub": "products",
        "add_price": "products", "add_min": "products", "add_max": "products",
        "add_desc": "products", "add_cost": "products",
        
    }
    required = step_permissions.get(step)
    if required:
        allowed = is_admin(uid) if required == "owner" else has_perm(uid, required)
        if not allowed:
            clear_state(uid)
            send(cid, "❌ انتهت صلاحيتك لتنفيذ هذا الإجراء. افتح لوحة الإدارة من جديد.")
            return
    if not step: send(cid, "استخدم القائمة بالأسفل.", bottom=True); return
    if step == "broadcast_text":
        if not is_admin(uid):
            clear_state(uid)
            send(cid, "❌ الخاصية دي متاحة للأدمن الرئيسي فقط.")
            return
        message_text = text.strip()
        if not message_text:
            send(cid, "❌ الرسالة لا يمكن أن تكون فارغة. ابعت نص الرسالة.")
            return
        if len(message_text) > 4000:
            send(cid, "❌ الرسالة طويلة جدًا. الحد الأقصى 4000 حرف.")
            return
        clear_state(uid)
        db_set("topreach:broadcast_draft", {"text":message_text, "created_at":int(time.time())})
        users_count = len(list(dict.fromkeys(str(x) for x in db_get("topreach:users", []) if str(x).strip())))
        send(cid, f"👁 <b>معاينة الرسالة الجماعية</b>\n\n{esc(message_text)}\n\n👥 عدد المستخدمين المستهدفين حاليًا: {users_count}\n\nهل تؤكد بدء الإرسال؟", [[{"text":"✅ تأكيد الإرسال","callback_data":"broadcast_confirm"}], [{"text":"❌ إلغاء","callback_data":"broadcast_cancel"}]])
        return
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
    if step == "search_service_code":
        code = text.strip().lstrip("#").strip()
        if not code:
            send(cid, "❌ ابعت كود خدمة صحيح.")
            return
        matches = [x for x in get_services() if isinstance(x, dict) and (str(x.get("id", "")).strip() == code or str(x.get("supplier_service_id", "")).strip() == code)]
        clear_state(uid)
        if not matches:
            send(cid, f"❌ مفيش خدمة بالكود <code>{esc(code)}</code>.", [[{"text": "🔎 بحث بكود خدمة آخر", "callback_data": "admin_search_service"}], [{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}]])
            return
        kb = []
        for service in matches[:20]:
            sid = str(service.get("id", ""))
            kb.append([{"text": f"#{sid} | {str(service.get('name', 'خدمة'))[:35]}", "callback_data": f"mserv:{admin_service_key(sid)}"}])
        kb.append([{"text": "🔎 بحث بكود آخر", "callback_data": "admin_search_service"}])
        kb.append([{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}])
        summary = "\n".join(f"• كود المتجر: <code>{esc(x.get('id'))}</code> | كود المورد: <code>{esc(x.get('supplier_service_id') or 'غير مربوط')}</code>\n  {esc(x.get('name', 'خدمة'))}" for x in matches[:20])
        send(cid, f"🔎 <b>نتائج البحث عن {esc(code)}</b>\nعدد النتائج: {len(matches)}\n\n{summary}\n\nاختار الخدمة لفتح إعداداتها:", kb)
        return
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
            if s.get("supplier") == "smmxserver":
                s["supplier_price_mode"] = "manual"
        elif step == "edit_cost":
            try: v=float(text.strip())
            except: send(cid,"اكتب رقم صحيح."); return
            if v < 0: send(cid,"التكلفة لا يمكن أن تكون سالبة."); return
            s["cost"] = v
        else:
            manual_desc = text.strip()
            if manual_desc in ("-", "مسح الوصف", "حذف الوصف"):
                s.pop("admin_description", None)
            else:
                s["admin_description"] = manual_desc[:500]
        save_services(servs); clear_state(uid); send(cid, f"✅ اتعدلت: {esc(s['name'])}" + ("\nتم حذف وصف الإدارة والعودة لوصف المورد/النص البديل." if step == "edit_desc" and text.strip() in ("-", "مسح الوصف", "حذف الوصف") else "")); return
    if step == "search_user":
        target = text.strip(); u = get_user(target) if target.isdigit() else None; clear_state(uid)
        if u: send(cid, f"👤 <b>مستخدم {esc(target)}</b>\n💰 رصيده: {esc(u['topup'])} ج")
        else: send(cid, f"مفيش مستخدم {esc(target)}")
        return
    if step == "api_key":
        key=text.strip()
        if len(key)<8 or len(key)>500: send(cid,"❌ المفتاح يبدو غير صحيح. ابعت API Key كما نسخته من لوحة المورد."); return
        cfg=supplier_cfg(); cfg["api_key"]=key; cfg["test_ok"]=False; cfg.pop("tested_at",None); save_supplier_cfg(cfg); clear_state(uid)
        send(cid,"✅ تم حفظ API Key. المفتاح لن يظهر في المحادثة مرة أخرى. ارجع للوحة الأدمن واختبر الاتصال.",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
        return
    if step == "api_fx":
        try: fx=float(text.strip().replace(",","."))
        except: send(cid,"❌ اكتب سعرًا رقميًا مثل 50.00"); return
        if fx<=0 or fx>1000: send(cid,"❌ سعر التحويل غير منطقي. اكتب قيمة أكبر من صفر."); return
        cfg=supplier_cfg(); cfg["usd_egp"]=fx; cfg["usd_egp_auto"]=False; save_supplier_cfg(cfg); clear_state(uid)
        send(cid,f"✅ تم حفظ سعر الدولار: {fx:.4f} جنيه.",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
        return
    if step == "api_import_price":
        v=valid_amount(text)
        if v is None: send(cid,"❌ اكتب سعر بيع أكبر من صفر بالجنيه لكل 1000."); return
        x=st.get("provider_service") or {}; sid=str(x.get("service","")).strip(); servs=get_services()
        live_row=supplier_catalog_index().get(sid)
        if not live_row:
            clear_state(uid); send(cid,"❌ لم يتم استيراد الخدمة: معرفها غير موجود في أحدث قائمة خدمات جرى جلبها من SMMXServer. حدّث القائمة ثم أعد المحاولة.",[[{"text":"📥 جلب خدمات المورد","callback_data":"api_fetch"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]]); return
        x=live_row
        try:
            min_num=float(x.get("min")); max_num=float(x.get("max"))
            if not min_num.is_integer() or not max_num.is_integer() or min_num < 1 or max_num < min_num: raise ValueError()
            provider_min, provider_max = int(min_num), int(max_num)
        except (TypeError, ValueError, OverflowError):
            clear_state(uid); send(cid,"❌ حدود الخدمة في قائمة المورد غير صالحة. لم يتم استيرادها."); return
        if any(str(z.get("supplier_service_id"))==sid and z.get("supplier")=="smmxserver" for z in servs):
            clear_state(uid); send(cid,"⚠️ الخدمة دي مربوطة بالفعل بمتجرك.",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]]); return
        category=str(x.get("category") or "خدمات أخرى")
        platform,raw_sub=split_supplier_category(category,x.get("type") or "خدمات")
        if not platform:
            parts=[z.strip() for z in re.split(r"\s*[|]\s*",category) if z.strip()]
            raw_platform=parts[0] if parts else category
            platform=find_plat(raw_platform,True)
            if not platform:
                platform=canonical_platform(raw_platform)[:30] or "خدمات أخرى"
                custom=get_custom(); custom.setdefault(platform,"📦"); save_custom(custom)
        imported_sub=ar_service_text(raw_sub)[:40]
        name=ar_service_text(x.get("name") or f"خدمة المورد {sid}")[:80]
        try: provider_rate=float(x.get("rate",0) or 0)
        except: provider_rate=0
        nid=str(max([int(z.get("id",999)) for z in servs if str(z.get("id"," ")).isdigit()]+[999])+1)
        provider_type = str(x.get("type") or "Default")
        provider_description = supplier_service_description(x)
        imported_service = {"id":nid,"name":name,"platform":platform,"sub":imported_sub,"price":v,"cost":supplier_rate_egp(provider_rate),"supplier_rate_usd":provider_rate,"min":provider_min,"max":provider_max,"desc":provider_description or f"خدمة مستوردة من SMMXServer | النوع: {ar_service_text(provider_type)} | ID: {sid}","supplier_provider_description":provider_description,"hidden":True,"supplier":"smmxserver","supplier_service_id":sid,"provider_type":provider_type,"refill":bool(x.get("refill",False)),"cancel":bool(x.get("cancel",False)),"api_enabled":service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments"),"needs_review":service_provider_kind({"provider_type": provider_type}) == "unsupported"}
        average_time = str(x.get("average_time") or "").strip()
        if average_time:
            imported_service["average_time"] = average_time
        servs.append(imported_service)
        save_services(servs); clear_state(uid)
        send(cid,f"✅ تم استيراد وربط الخدمة (مخفية لحين المراجعة): {esc(name)}\nمعرف المورد: {esc(sid)}\nسعر البيع: {v:.2f} ج / 1000\nتكلفة المورد التقديرية: {supplier_rate_egp(provider_rate):.4f} ج / 1000",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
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
        u=get_user(str(x["uid"]))
        wallet_release(u, float(x.get("wallet_total",x.get("total",0)) or 0), x.get("wallet_currency","EGP"), refund=False)
        u.setdefault("orders",[]).append({"name":x["name"],"total":float(x.get("wallet_total",x.get("total",0)) or 0),"status":"completed","no":x.get("no"),"profit":x["profit"],"currency":x.get("wallet_currency","EGP")})
        save_user(u)
        clear_state(uid); send(str(x["uid"]),f"✅ اكتمل طلبك #{no} بنجاح! شكرًا لثقتك في TopReach.")
        send(cid,f"✅ اكتمل الطلب #{no}\nالمبيعات: {x['total']} ج\nتكلفة المورد: {actual:.2f} ج\nالربح: {x['profit']:.2f} ج")
        return
    if step == "topup_amount":
        if not is_verified_egyptian(uid):
            clear_state(uid); send(cid, "❌ " + egypt_topup_unavailable_text()); return
        amt = valid_amount(text)
        if amt is None: send(cid, "اكتب مبلغ أكبر من صفر"); return
        st["amount"] = amt; st["step"] = "topup_proof"; save_state(uid, st); num = VOD if st["method"] == "فودافون كاش" else ETS; send(cid, f"حول {esc(amt)} جنيه مصري (EGP) على الرقم ده:\n{num}\n\nبعد ما تحول، هتجيلك رسالة فيها رقم العملية، انسخه وابعته هنا:")
    elif step == "topup_proof":
        no = next_no()
        tobj = {"no": no, "uid": uid, "amount": st["amount"], "currency":"EGP", "method": st["method"], "proof": text[:100], "status": "pending"}
        lst = get_list("topreach:pending_topup"); lst.append(tobj); save_list("topreach:pending_topup", lst); save_all_topup(dict(tobj)); clear_state(uid); send(cid, f"⏳ تم استلام بيانات عملية الدفع بنجاح!\n\nجاري مراجعة التحويل والتأكد من استلام المبلغ.\n\nسيتم تنفيذ طلبك بعد تأكيد الدفع من فريق TopReach.\n\nشكراً لثقتك بنا 💜\nلأي استفسار، تواصل مع {support_link()}."); send(ADMIN_ID, f"💰 شحن جديد #{no}\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج\nالطريقة: {esc(st['method'])}\nإثبات: {esc(text[:100])}")
    elif step == "order_link":
        s = next((x for x in get_services() if x["id"] == st.get("sid")), None)
        if not s or s.get("hidden"): send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        value = text.strip()
        if not value: send(cid, "❌ البيانات لا يمكن أن تكون فارغة.\n\n" + service_input_prompt(s)); return
        if service_input_type(s) == "link":
            if not re.match(r"^https://[^\s/]+(?:/[^\s]*)?$", value, re.IGNORECASE):
                send(cid, "❌ الرابط غير صحيح. ابعت رابطًا يبدأ بـ https://\n\n" + service_input_prompt(s)); return
        elif len(value) > 200 or "://" in value or " " in value:
            send(cid, "❌ ابعت المعرف أو اسم المستخدم فقط، بدون رابط أو مسافات.\n\n" + service_input_prompt(s)); return
        st["link"] = value; st["input_type"] = service_input_type(s)
        if service_provider_kind(s) == "custom_comments":
            st["step"] = "order_comments"; save_state(uid, st)
            send(cid, "💬 ابعت التعليقات المطلوبة، كل تعليق في سطر منفصل.\nعدد سطور التعليقات هو عدد التعليقات المطلوب تنفيذها.")
            return
        st["step"] = "order_qty"; save_state(uid, st)
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        send(cid, f"✅ تمام.\n\nاكتب الكمية (من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}):")
    elif step == "order_comments":
        s = next((x for x in get_services() if x["id"] == st.get("sid")), None)
        if not s or s.get("hidden") or service_provider_kind(s) != "custom_comments":
            send(cid, "الخدمة مش موجودة أو لم تعد تدعم التعليقات المخصصة."); clear_state(uid); return
        comments = normalize_custom_comments(text)
        if not comments:
            send(cid, "❌ اكتب تعليقًا واحدًا على الأقل، كل تعليق في سطر منفصل."); return
        qty = len(comments)
        if qty < int(s.get("min", 1)) or qty > int(s.get("max", 100000)):
            send(cid, f"❌ عدد التعليقات لازم يكون من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}.\nعدد التعليقات الحالي: {qty}")
            return
        st["comments"] = "\n".join(comments)
        st["qty"] = qty
        st["step"] = "order_confirm"
        st["currency"] = user_currency(uid)
        save_state(uid, st)
        total = round(s["price"] * qty / 1000, 2)
        shown_total = money(total, st["currency"])
        preview = "\n".join(f"• {esc(c)}" for c in comments[:10])
        if len(comments) > 10: preview += f"\\n… وعدد {len(comments)-10} تعليقات أخرى"
        send(cid, f"📋 <b>تأكيد طلب التعليقات</b>\\n\\n🛒 {esc(s['name'])}\\n🔗 الرابط: {esc(st['link'])}\\n💬 عدد التعليقات: {qty}\\n📝 التعليقات:\\n{preview}\\n\\n💰 الإجمالي: {esc(shown_total)}", [[{"text": "✅ تأكيد", "callback_data": "confirm_order"}, {"text": "❌ إلغاء", "callback_data": "cancel_order"}]])
    elif step == "order_qty":
        try: qty = int(float(text.strip()))
        except: send(cid, "اكتب رقم صحيح للكمية"); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        if qty < s.get("min", 1) or qty > s.get("max", 100000): send(cid, f"❌ الكمية لازم تكون من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}"); return
        total = round(s["price"] * qty / 1000, 2); st["qty"] = qty; st["step"] = "order_confirm"; st["currency"] = user_currency(uid); save_state(uid, st)
        shown_total = money(total, st["currency"])
        send(cid, f"📋 <b>تأكيد الطلب</b>\n\n🛒 {esc(s['name'])}\n{'🆔 المعرف' if st.get('input_type') == 'username' else '🔗 الرابط'}: {esc(st['link'])}\n📊 الكمية: {esc(qty)}\n💰 الإجمالي: {esc(shown_total)}", [[{"text": "✅ تأكيد", "callback_data": "confirm_order"}, {"text": "❌ إلغاء", "callback_data": "cancel_order"}]])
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
