import os, json, requests, html, time, hmac, hashlib, re, unicodedata, functools, traceback, io, base64, ipaddress, zlib
from urllib.parse import parse_qsl, quote, urlparse
from flask import Flask, request, jsonify
from api import account_market
app = Flask(__name__)
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = os.environ.get("ADMIN_ID", "")
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "")
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
CRON_SECRET = os.environ.get("CRON_SECRET", "")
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
DB_LAST_ERROR = ""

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

@log_slow("redis_get")
def _db_backend_get(key):
    if DB_BACKEND == "upstash-redis":
        return redis.get(key) if redis else None
    raise RuntimeError("Unsupported database backend: " + DB_BACKEND)

@log_slow("redis_set")
def _db_backend_set(key, value):
    if DB_BACKEND == "upstash-redis":
        if not redis:
            raise RuntimeError("Upstash Redis is not configured.")
        redis.set(key, value)
        return
    raise RuntimeError("Unsupported database backend: " + DB_BACKEND)

@log_slow("redis_mget")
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
                if key == "topreach:restore_draft" or key.startswith("topreach:secret:"):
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
            if key != "topreach:restore_draft" and not key.startswith("topreach:secret:"):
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
def recover_database_connection():
    """Clear a stale per-process outage flag only after Redis answers a live ping."""
    global REDIS_DOWN, SERVICES_MEM, SERVICES_MEM_TS
    if not redis:
        return False
    if not REDIS_DOWN:
        return True
    try:
        if not redis.ping():
            return False
        # Cached records may have been populated while Redis was unavailable.
        MEM.clear()
        MEM_TS.clear()
        SERVICES_MEM = None
        SERVICES_MEM_TS = 0.0
        REDIS_DOWN = False
        print("[DB_RECOVERY] Redis ping succeeded; stale outage state cleared.", flush=True)
        return True
    except Exception as exc:
        print("[DB_RECOVERY] Redis ping failed: " + type(exc).__name__, flush=True)
        return False

def db_get(k, d=None):
    global REDIS_DOWN, DB_LAST_ERROR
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
    except Exception as exc:
        REDIS_DOWN = True
        DB_LAST_ERROR = f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"
        print("[DB_GET_ERROR] " + DB_LAST_ERROR, flush=True)
        return MEM.get(k, d)
def db_set(k, v):
    global REDIS_DOWN, SERVICES_MEM, SERVICES_MEM_TS, DB_LAST_ERROR
    now = time.monotonic()
    MEM[k] = v
    MEM_TS[k] = now
    if k == "topreach:services":
        SERVICES_MEM = v if isinstance(v, list) else []
        SERVICES_MEM_TS = now
    if REDIS_DOWN or not redis: return
    try:
        _db_backend_set(k, json.dumps(v, ensure_ascii=False))
    except Exception as exc:
        REDIS_DOWN = True
        DB_LAST_ERROR = f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"
        print("[DB_SET_ERROR] " + DB_LAST_ERROR, flush=True)

def db_set_strict(k, v):
    """Persist critical records or fail; never report success from memory cache alone."""
    global REDIS_DOWN, DB_LAST_ERROR
    if not redis or REDIS_DOWN:
        raise RuntimeError("Database connection is unavailable; financial write refused.")
    raw = json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    try:
        _db_backend_set(k, raw)
        stored = _db_backend_get(k)
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8")
        if stored != raw:
            raise RuntimeError("Database read-after-write verification failed.")
        MEM[k] = v
        MEM_TS[k] = time.monotonic()
    except Exception as exc:
        REDIS_DOWN = True
        DB_LAST_ERROR = f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"
        print("[DB_STRICT_SET_ERROR] " + DB_LAST_ERROR, flush=True)
        raise
def wipe_all():
    """Clear the storefront only; never erase customer balances or financial history."""
    global SERVICES_MEM, SERVICES_MEM_TS
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم مسح أي بيانات.")

    def read_fresh_list(key):
        raw = _db_backend_get(key)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        value = json.loads(raw) if raw else []
        if not isinstance(value, list):
            raise RuntimeError("تعذر التحقق من سجل {}؛ أوقفنا المسح لحماية الطلبات.".format(key))
        return value

    pending_orders = read_fresh_list("topreach:pending_orders")
    all_orders = read_fresh_list("topreach:all_orders")
    open_statuses = {"pending", "waiting_supplier", "processing"}
    if pending_orders or any(
        isinstance(item, dict) and str(item.get("status") or "").lower() in open_statuses
        for item in all_orders
    ):
        raise RuntimeError("لا يمكن مسح المتجر أثناء وجود طلبات معلقة أو قيد التنفيذ. عالج الطلبات أولًا.")

    # Keep wallets, top-ups, order history, and the global counter intact.
    # Only storefront/catalog presentation data is cleared.
    values = (
        ("topreach:services", []),
        ("topreach:custom_plats", {}),
        ("topreach:hidden_plats", []),
        ("topreach:hidden_subs", []),
        ("topreach:deleted_plats", []),
    )
    for key, value in values:
        db_set_strict(key, value)
    SERVICES_MEM = []
    SERVICES_MEM_TS = time.monotonic()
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
    ("Google Maps Reviews","تقييمات خرائط جوجل"),("Google Maps Review","تقييم خرائط جوجل"),
    ("Maps Reviews","تقييمات خرائط جوجل"),("Maps Review","تقييم خرائط جوجل"),
    ("Google Reviews","تقييمات جوجل"),("Google Review","تقييم جوجل"),
    ("Reviews","تقييمات ومراجعات"),("Review","تقييم ومراجعة"),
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
def load_services_storage(default=None):
    """Load either legacy list storage or a verified chunked catalog."""
    value = db_get("topreach:services", default)
    if isinstance(value, dict) and value.get("__topreach_chunked_services_v1__") is True:
        count = int(value.get("chunks", 0) or 0)
        if count < 1 or count > 1000:
            raise RuntimeError("بيانات تقسيم كتالوج المنتجات غير صالحة.")
        parts = []
        for index in range(count):
            part = _db_backend_get(f"topreach:services:chunk:{value.get('version')}:{index}")
            if isinstance(part, bytes):
                part = part.decode("utf-8")
            if isinstance(part, str):
                try:
                    part = json.loads(part)
                except (TypeError, ValueError):
                    pass
            if not isinstance(part, str):
                raise RuntimeError("جزء مفقود من كتالوج المنتجات المحفوظ.")
            parts.append(base64.b64decode(part))
        raw = b"".join(parts)
        if hashlib.sha256(raw).hexdigest() != str(value.get("sha256") or ""):
            raise RuntimeError("فشل التحقق من سلامة أجزاء كتالوج المنتجات.")
        decoded = json.loads(raw.decode("utf-8"))
        if not isinstance(decoded, list) or len(decoded) != int(value.get("items", -1)):
            raise RuntimeError("عدد المنتجات المحفوظة لا يطابق بيان الكتالوج.")
        return decoded
    return value

def get_services():
    global SERVICES_MEM, SERVICES_MEM_TS
    now = time.monotonic()
    pricing_cfg = db_get("topreach:supplier:smmkk", {})
    pricing_migration_needed = isinstance(pricing_cfg, dict) and not pricing_cfg.get("fixed_profit_pricing_v1")
    retail_profit_migration_needed = isinstance(pricing_cfg, dict) and not pricing_cfg.get("retail_profit_3_egp_v1")
    google_reviews_profit_migration_needed = isinstance(pricing_cfg, dict) and not pricing_cfg.get("google_reviews_profit_50_40_v1")
    if not pricing_migration_needed and not retail_profit_migration_needed and not google_reviews_profit_migration_needed and SERVICES_MEM is not None and now - SERVICES_MEM_TS < SERVICES_CACHE_TTL:
        return SERVICES_MEM
    p = load_services_storage(None)
    if not isinstance(p, list) or not p:
        SERVICES_MEM = []
        SERVICES_MEM_TS = now
        return SERVICES_MEM
    out = []
    changed = False
    migrated_prices = 0
    for x in p:
        if not isinstance(x, dict):
            continue
        # Never expose products belonging to retired suppliers in the live
        # storefront, even if a previous one-time migration did not run.
        supplier_name = str(x.get("supplier") or "").strip().lower()
        if supplier_name in {"smmxserver", "pdsmmpanel", "jtsmmpanel"}:
            if not x.get("hidden") or x.get("api_enabled", True) or not x.get("supplier_disabled"):
                x["hidden"] = True
                x["api_enabled"] = False
                x["needs_review"] = True
                x["supplier_disabled"] = True
                changed = True
            continue
        if pricing_migration_needed and x.get("supplier") == "smmkk":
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
        if retail_profit_migration_needed and x.get("supplier") == "smmkk" and x.get("supplier_price_mode") != "manual":
            try:
                cost_value = float(x.get("cost", 0) or 0)
                if cost_value > 0:
                    x["price"] = round(cost_value + 3.0, 2)
                    x["supplier_price_mode"] = "auto"
                    changed = True
            except (TypeError, ValueError):
                pass
        # One-time migration: update existing automatically priced Google review services.
        # Keep any admin-entered manual price unchanged.
        if google_reviews_profit_migration_needed and x.get("supplier") == "smmkk" and x.get("supplier_price_mode") != "manual" and is_google_reviews_service(x):
            try:
                cost_value = float(x.get("cost", 0) or 0)
                if cost_value > 0:
                    x["price"] = round(cost_value * 1.50, 2)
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
        if x.get("supplier") == "smmkk":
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
    if google_reviews_profit_migration_needed:
        pricing_cfg["google_reviews_profit_50_40_v1"] = True
        pricing_cfg["google_reviews_profit_migrated_at"] = int(time.time())
    if pricing_migration_needed or retail_profit_migration_needed or google_reviews_profit_migration_needed:
        db_set("topreach:supplier:smmkk", pricing_cfg)
    return SERVICES_MEM
def save_services(p):
    global SERVICES_MEM, SERVICES_MEM_TS
    if not isinstance(p, list):
        raise ValueError("Invalid services catalog.")
    raw = json.dumps(p, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    # Keep each Upstash REST request comfortably below its 10 MB request limit.
    chunk_size = 700 * 1024
    if len(raw) > chunk_size:
        if not redis or REDIS_DOWN:
            raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم حفظ كتالوج المنتجات المقسم.")
        digest = hashlib.sha256(raw).hexdigest()
        version = digest[:24]
        chunks = [raw[i:i + chunk_size] for i in range(0, len(raw), chunk_size)]
        for index, chunk in enumerate(chunks):
            db_set_strict(f"topreach:services:chunk:{version}:{index}", base64.b64encode(chunk).decode("ascii"))
        manifest = {
            "__topreach_chunked_services_v1__": True,
            "version": version,
            "chunks": len(chunks),
            "items": len(p),
            "sha256": digest,
            "bytes": len(raw),
        }
        # Publish the manifest last: readers see either the previous complete
        # catalog or this fully-written, verified catalog, never partial chunks.
        db_set_strict("topreach:services", manifest)
        loaded = load_services_storage(None)
        if not isinstance(loaded, list) or len(loaded) != len(p):
            raise RuntimeError("فشل التحقق النهائي من كتالوج المنتجات المقسم.")
    else:
        db_set("topreach:services", p)
    SERVICES_MEM = p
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
def get_custom_subs():
    value = db_get("topreach:custom_subs", {})
    return value if isinstance(value, dict) else {}

def save_custom_subs(value):
    db_set("topreach:custom_subs", value)

def get_deleted_subs():
    value = db_get("topreach:deleted_subs", {})
    return value if isinstance(value, dict) else {}

def save_deleted_subs(value):
    db_set("topreach:deleted_subs", value)

def get_subs(pl):
    # Include explicitly-created empty categories and retain them across supplier syncs.
    subs = []
    for service in get_services():
        if not isinstance(service, dict):
            continue
        sub = str(service.get("sub") or "").strip()
        if str(service.get("platform", "")) == str(pl) and sub and sub not in subs:
            subs.append(sub)
    custom = get_custom_subs().get(str(pl), [])
    if isinstance(custom, list):
        for sub in custom:
            sub = str(sub or "").strip()
            if sub and sub not in subs:
                subs.append(sub)
    deleted = get_deleted_subs().get(str(pl), [])
    deleted = set(str(x) for x in deleted) if isinstance(deleted, list) else set()
    return [sub for sub in subs if sub not in deleted]

def category_platform_key(platform):
    return __import__("hashlib").sha1(str(platform).encode("utf-8")).hexdigest()[:12]

def find_category_platform(key):
    return next((p for p in get_all_plats() if category_platform_key(p) == str(key)), None)

def category_sub_key(platform, sub):
    raw = str(platform) + "\\0" + str(sub)
    return __import__("hashlib").sha1(raw.encode("utf-8")).hexdigest()[:12]

def find_category_sub(platform, key):
    return next((sub for sub in get_subs(platform) if category_sub_key(platform, sub) == str(key)), None)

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
    # Country confirmation is no longer a user-facing prerequisite.
    return user.get("wallet_currency") if user.get("wallet_currency") in ("EGP", "USD") else "EGP"

def is_verified_egyptian(uid):
    user = get_user(str(uid))
    # Legacy accounts without country metadata continue on the default EGP wallet.
    country = str(user.get("wallet_country") or "EG").upper()
    return bool(country == "EG" and user_currency(uid) == "EGP")

def has_verified_wallet_country(uid):
    # Compatibility helper: no country-confirmation gate remains.
    return user_currency(uid) in ("EGP", "USD")

def egypt_topup_unavailable_text():
    return "وسائل Vodafone Cash وEtisalat Cash متاحة للحسابات المصرية بعد التحقق من الدولة. افتح إعداد الدولة أولًا؛ لن نعرض وسائل دفع محلية لحساب غير موثّق."
def currency_fx_rate():
    cfg = supplier_cfg()
    # Use the source exchange rate as-is, without an added EGP buffer.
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
def wallet_money(amount, currency):
    value = round(float(amount or 0), 2)
    return f"{value:.2f} {'USD' if currency == 'USD' else 'EGP'}"

def currency_menu_text(uid):
    user = get_user(str(uid))
    cur = user_currency(uid)
    country = str(user.get("wallet_country") or ("EG" if cur == "EGP" else ""))
    return f"💱 <b>عملة حسابك</b>\nالدولة: <b>{esc(country)}</b>\nعملة المحفظة: <b>{cur}</b>\n\n🔒 العملة مرتبطة بإعدادات المحفظة."
def currency_menu_kb(uid):
    return [[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]
def ensure_wallet_schema(user):
    """Create isolated EGP/USD ledgers while preserving legacy balances as EGP."""
    if not isinstance(user, dict):
        raise ValueError("Invalid user record")
    if int(user.get("wallet_schema_version", 0) or 0) >= 1 and isinstance(user.get("wallets"), dict):
        changed = False
        for currency in ("EGP", "USD"):
            bucket = user["wallets"].get(currency)
            if bucket is None:
                user["wallets"][currency] = {"available": 0.0, "held": 0.0}
                changed = True
                continue
            if not isinstance(bucket, dict):
                raise ValueError("Wallet currency bucket is corrupted.")
            for field in ("available", "held"):
                if field not in bucket:
                    bucket[field] = 0.0
                    changed = True
                    continue
                try:
                    value = float(bucket[field] or 0)
                except (TypeError, ValueError):
                    raise ValueError("Wallet balance is not numeric.")
                if value < 0 or value != value or value in (float("inf"), float("-inf")):
                    raise ValueError("Wallet balance is invalid; financial operation refused.")
                normalized = round(value, 2)
                if bucket[field] != normalized:
                    bucket[field] = normalized
                    changed = True
        for field in ("earnings", "earnings_held"):
            balances = user.get(field)
            if not isinstance(balances, dict):
                user[field] = {"EGP": 0.0, "USD": 0.0}
                changed = True
                continue
            for currency in ("EGP", "USD"):
                try: value = float(balances.get(currency, 0) or 0)
                except (TypeError, ValueError): raise ValueError("Earnings balance is not numeric.")
                if value < 0 or value != value or value in (float("inf"), float("-inf")):
                    raise ValueError("Earnings balance is invalid; financial operation refused.")
                if balances.get(currency) != round(value, 2):
                    balances[currency] = round(value, 2)
                    changed = True
        return changed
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
    # Preserve existing marketplace earnings during wallet schema migration.
    for field in ("earnings", "earnings_held"):
        balances = user.get(field)
        if not isinstance(balances, dict):
            balances = {}
        normalized = {}
        for currency in ("EGP", "USD"):
            try: value = float(balances.get(currency, 0) or 0)
            except (TypeError, ValueError): raise ValueError("Earnings balance is not numeric.")
            if value < 0 or value != value or value in (float("inf"), float("-inf")):
                raise ValueError("Earnings balance is invalid; financial operation refused.")
            normalized[currency] = round(value, 2)
        user[field] = normalized
    user["wallet_schema_version"] = 1
    # Wallet schema migration must never erase a previously completed country
    # verification. Legacy balances remain in the EGP ledger, while the
    # verified country/currency identity is preserved independently.
    country_verified = bool(user.get("wallet_country_verified"))
    country = str(user.get("wallet_country") or "").strip().upper()
    currency = str(user.get("wallet_currency") or "").strip().upper()
    if country_verified and country and currency in ("EGP", "USD"):
        user["wallet_country_verified"] = True
        user["wallet_country"] = country
        user["wallet_currency"] = currency
    else:
        user["wallet_country_verified"] = False
        user["wallet_currency"] = "EGP"
    return True

def wallet_balance(user, currency="EGP", bucket="available"):
    if currency not in ("EGP", "USD") or bucket not in ("available", "held"):
        raise ValueError("Unsupported wallet currency or bucket")
    ensure_wallet_schema(user)
    return round(float(user["wallets"][currency][bucket] or 0), 2)

def earnings_balance(user, currency="EGP", bucket="available"):
    if currency not in ("EGP", "USD") or bucket not in ("available", "held"):
        raise ValueError("Unsupported earnings currency or bucket")
    ensure_wallet_schema(user)
    field = "earnings" if bucket == "available" else "earnings_held"
    return round(float(user[field].get(currency, 0) or 0), 2)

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
    key = f"topreach:user:{uid}"
    for _attempt in range(3):
        u = db_get(key, None)
        changed = False
        if not isinstance(u, dict):
            us = db_get("topreach:users", [])
            is_new_registration = str(uid) not in us
            u = {"id": str(uid), "topup": 0, "held": 0, "orders": []}
            if is_new_registration:
                u["created_at"] = int(time.time())
            changed = True
            if is_new_registration:
                us.append(str(uid))
                db_set("topreach:users", us)
        if "held" not in u:
            u["held"] = 0
            changed = True
        if "topup" not in u:
            u["topup"] = 0
            changed = True
        if "orders" not in u:
            u["orders"] = []
            changed = True
        if ensure_wallet_schema(u):
            changed = True
        if not changed:
            return u

        # Legacy schema migration is a user-record write: use the same CAS
        # protection as normal wallet saves so a stale read cannot overwrite
        # a concurrent top-up, order reservation, or language update.
        if not redis or REDIS_DOWN:
            MEM[key] = u
            MEM_TS[key] = time.monotonic()
            return u
        try:
            save_user(u)
            return u
        except ValueError:
            # Another request updated this account after our read. Drop the
            # cached snapshot and rebuild the migration from the latest row.
            MEM.pop(key, None)
            MEM_TS.pop(key, None)
            continue
        except RuntimeError:
            if not redis or REDIS_DOWN:
                MEM[key] = u
                MEM_TS[key] = time.monotonic()
                return u
            raise
    raise RuntimeError("تعذر تحديث بيانات الحساب بسبب تغييرات متزامنة. حاول مرة أخرى.")
def save_user(u):
    """Compare-and-set user records to reject stale concurrent wallet writes."""
    global REDIS_DOWN
    if not isinstance(u, dict) or not u.get("id"):
        raise ValueError("Invalid user record")
    if not redis or REDIS_DOWN:
        raise RuntimeError("Database connection is unavailable; user write refused.")
    key = f"topreach:user:{u['id']}"
    expected = int(u.get("_record_version", 0) or 0)
    updated = dict(u)
    updated["_record_version"] = expected + 1
    raw = json.dumps(updated, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    script = """
local raw = redis.call('GET', KEYS[1])
local current = 0
if raw then
  local ok, obj = pcall(cjson.decode, raw)
  if not ok then return -1 end
  current = tonumber(obj._record_version or 0) or 0
end
if current ~= tonumber(ARGV[1]) then return 0 end
redis.call('SET', KEYS[1], ARGV[2])
return 1
"""
    try:
        result = redis.eval(script, keys=[key], args=[str(expected), raw])
        if int(result) == 0:
            # A CAS conflict means another valid write won; it is not a Redis outage.
            # Keep the caller's stale object rejected, but allow fresh reads/retries.
            raise ValueError("User record changed concurrently; reload before retrying.")
        if int(result) != 1:
            raise RuntimeError("User record compare-and-set failed.")
        stored = _db_backend_get(key)
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8")
        if stored != raw:
            raise RuntimeError("User record verification failed after save.")
        u["_record_version"] = expected + 1
        MEM[key] = u
        MEM_TS[key] = time.monotonic()
    except ValueError:
        raise
    except Exception:
        REDIS_DOWN = True
        raise


def create_order_atomic(uid, order_data, idempotency_key):
    """Create a pending order and reserve wallet funds in one Redis transaction."""
    global REDIS_DOWN
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم إنشاء الطلب أو حجز الرصيد.")
    uid = str(uid)
    idem_key = "topreach:order_confirm:" + uid + ":" + str(idempotency_key)
    payload = json.dumps(order_data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    script = r'''
local uid = tostring(ARGV[2])
local previous = redis.call('GET', KEYS[5])
if previous then
  local decoded = cjson.decode(previous)
  local prior = decoded.order or {}
  local requested = cjson.decode(ARGV[1])
  if tostring(prior.uid or '') ~= tostring(requested.uid or '')
     or tostring(prior.sid or '') ~= tostring(requested.sid or '')
     or tostring(prior.link or '') ~= tostring(requested.link or '')
     or tostring(prior.qty or '') ~= tostring(requested.qty or '')
     or tostring(prior.wallet_currency or '') ~= tostring(requested.wallet_currency or '')
     or tostring(prior.wallet_bucket or 'topup') ~= tostring(requested.wallet_bucket or 'topup')
     or math.abs((tonumber(prior.wallet_total) or 0) - (tonumber(requested.wallet_total) or 0)) > 0.000001
     or tostring(prior.comments or '') ~= tostring(requested.comments or '') then
    return cjson.encode({ok=false, code='idempotency_conflict'})
  end
  decoded.duplicate = true
  return cjson.encode(decoded)
end
local user_raw = redis.call('GET', KEYS[1])
if not user_raw then return cjson.encode({ok=false, code='user_missing'}) end
local ok_user, user = pcall(cjson.decode, user_raw)
if not ok_user or type(user) ~= 'table' then return cjson.encode({ok=false, code='invalid_user'}) end
if tostring(user.id or uid) ~= uid then return cjson.encode({ok=false, code='user_mismatch'}) end
local order = cjson.decode(ARGV[1])
if tostring(order.uid or '') ~= uid then return cjson.encode({ok=false, code='order_user_mismatch'}) end
local currency = tostring(order.wallet_currency or '')
local amount = tonumber(order.wallet_total)
if (currency ~= 'EGP' and currency ~= 'USD') or not amount or amount <= 0 then
  return cjson.encode({ok=false, code='invalid_amount_or_currency'})
end
local rounded_amount = math.floor(amount * 100 + 0.5) / 100
if math.abs(amount - rounded_amount) > 0.000001 then
  return cjson.encode({ok=false, code='wallet_amount_precision'})
end
if tostring(user.wallet_currency or 'EGP') ~= currency then
  return cjson.encode({ok=false, code='wallet_country_or_currency_unverified'})
end
amount = rounded_amount
if tonumber(user.wallet_schema_version or 0) < 1 or type(user.wallets) ~= 'table' then
  local old_available = math.max(0, tonumber(user.topup or 0) or 0)
  local old_held = math.max(0, tonumber(user.held or 0) or 0)
  user.wallets = {EGP={available=old_available,held=old_held},USD={available=0,held=0}}
  user.wallet_schema_version = 1
  user.wallet_currency = 'EGP'
  user.wallet_country_verified = true
  user.wallet_country = 'EG'
  user.wallet_country_source = 'legacy_default'
  user._record_version = (tonumber(user._record_version or 0) or 0) + 1
  user.topup = user.wallets.EGP.available
  user.held = user.wallets.EGP.held
  redis.call('SET', KEYS[1], cjson.encode(user))
  return cjson.encode({ok=false, code='wallet_schema_migrated_reverify_country'})
end
if type(user.wallets.EGP) ~= 'table' then user.wallets.EGP = {available=0,held=0} end
if type(user.wallets.USD) ~= 'table' then user.wallets.USD = {available=0,held=0} end
local wallet_bucket = tostring(order.wallet_bucket or 'topup')
if wallet_bucket ~= 'topup' and wallet_bucket ~= 'earnings' then return cjson.encode({ok=false,code='invalid_wallet_bucket'}) end
local available_map, held_map = user.wallets[currency], user.wallets[currency]
if wallet_bucket == 'earnings' then
  if type(user.earnings) ~= 'table' then user.earnings={EGP=0,USD=0} end
  if type(user.earnings_held) ~= 'table' then user.earnings_held={EGP=0,USD=0} end
  available_map, held_map = user.earnings, user.earnings_held
end
local available = tonumber(available_map.available or available_map[currency])
local held = tonumber(held_map.held or held_map[currency] or 0)
if not available or not held or available < 0 or held < 0 or available ~= available or held ~= held then
  return cjson.encode({ok=false, code='invalid_wallet_balance'})
end
if available + 0.000001 < amount then
  return cjson.encode({ok=false, code='insufficient_funds', available=available, wallet_bucket=wallet_bucket})
end
local pending_raw = redis.call('GET', KEYS[2])
local all_raw = redis.call('GET', KEYS[3])
local pending = pending_raw and cjson.decode(pending_raw) or {}
local all = all_raw and cjson.decode(all_raw) or {}
if type(pending) ~= 'table' or type(all) ~= 'table' then return cjson.encode({ok=false, code='invalid_order_lists'}) end
local no = redis.call('INCR', KEYS[4])
order.no = no
order.wallet_bucket = wallet_bucket
if wallet_bucket == 'topup' then
  user.wallets[currency].available = math.floor((available - amount) * 100 + 0.5) / 100
  user.wallets[currency].held = math.floor((held + amount) * 100 + 0.5) / 100
else
  user.earnings[currency] = math.floor((available - amount) * 100 + 0.5) / 100
  user.earnings_held[currency] = math.floor((held + amount) * 100 + 0.5) / 100
end
user.topup = math.floor((tonumber(user.wallets.EGP.available or 0) or 0) * 100 + 0.5) / 100
user.held = math.floor((tonumber(user.wallets.EGP.held or 0) or 0) * 100 + 0.5) / 100
user._record_version = (tonumber(user._record_version or 0) or 0) + 1
table.insert(pending, order)
table.insert(all, order)
redis.call('SET', KEYS[1], cjson.encode(user))
redis.call('SET', KEYS[2], cjson.encode(pending))
redis.call('SET', KEYS[3], cjson.encode(all))
local result = {ok=true, order=order, available=available_map[currency] or available_map.available, held=held_map[currency] or held_map.held, wallet_bucket=wallet_bucket}
redis.call('SET', KEYS[5], cjson.encode(result))
return cjson.encode(result)
'''
    try:
        raw = redis.eval(script, keys=[f"topreach:user:{uid}", "topreach:pending_orders", "topreach:all_orders", "topreach:counter", idem_key], args=[payload, uid])
        if isinstance(raw, bytes): raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(result, dict) or not result.get("ok"):
            return result if isinstance(result, dict) else {"ok": False, "code": "invalid_response"}
        user_raw = _db_backend_get(f"topreach:user:{uid}")
        if isinstance(user_raw, bytes): user_raw = user_raw.decode("utf-8")
        MEM[f"topreach:user:{uid}"] = json.loads(user_raw)
        MEM_TS[f"topreach:user:{uid}"] = time.monotonic()
        for key in ("topreach:pending_orders", "topreach:all_orders"):
            value = _db_backend_get(key)
            if isinstance(value, bytes): value = value.decode("utf-8")
            MEM[key] = json.loads(value) if value else []
            MEM_TS[key] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise

def settle_order_atomic(no, action, actual_cost=None, reason=None):
    """Complete or refund one order exactly once with its wallet ledger."""
    global REDIS_DOWN
    if action not in ("completed", "refunded", "refunded_service_removed"):
        raise ValueError("Unsupported order settlement action")
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ تم إيقاف التسوية المالية.")
    all_raw = _db_backend_get("topreach:all_orders")
    if isinstance(all_raw, bytes): all_raw = all_raw.decode("utf-8")
    snapshot = json.loads(all_raw) if all_raw else []
    row = next((x for x in snapshot if isinstance(x, dict) and str(x.get("no")) == str(no)), None)
    if not row or not row.get("uid"): return {"ok": False, "code": "order_missing"}
    uid = str(row["uid"])
    actual = "" if actual_cost is None else str(round(float(actual_cost), 2))
    script = r'''
local user_raw = redis.call('GET', KEYS[1])
local all_raw = redis.call('GET', KEYS[2])
local pending_raw = redis.call('GET', KEYS[3])
if not user_raw or not all_raw then return cjson.encode({ok=false,code='record_missing'}) end
local user = cjson.decode(user_raw)
if tostring(user.id or ARGV[2]) ~= ARGV[2] then return cjson.encode({ok=false,code='user_mismatch'}) end
local all = cjson.decode(all_raw)
local pending = pending_raw and cjson.decode(pending_raw) or {}
local target = nil
for _, item in ipairs(all) do if tostring(item.no) == ARGV[1] then target = item; break end end
if not target or tostring(target.uid or '') ~= ARGV[2] then return cjson.encode({ok=false,code='order_missing'}) end
if target.status == 'completed' or target.status == 'refunded' or target.status == 'refunded_service_removed' then
  return cjson.encode({ok=false,code='already_settled',order=target})
end
-- The active order must also exist in the pending queue with matching financial identity.
-- Refuse settlement on split-brain records instead of releasing/returning funds from stale data.
local pending_target = nil
for _, item in ipairs(pending) do
  if tostring(item.no) == ARGV[1] then pending_target = item; break end
end
if not pending_target or tostring(pending_target.uid or '') ~= ARGV[2]
   or tostring(pending_target.wallet_currency or 'EGP') ~= tostring(target.wallet_currency or 'EGP')
   or tostring(pending_target.wallet_bucket or 'topup') ~= tostring(target.wallet_bucket or 'topup')
   or math.abs((tonumber(pending_target.wallet_total or pending_target.total) or 0) - (tonumber(target.wallet_total or target.total) or 0)) > 0.000001
   or tostring(pending_target.status or '') ~= tostring(target.status or '') then
  return cjson.encode({ok=false,code='order_records_mismatch'})
end
local action = ARGV[3]
if action == 'completed' and target.status ~= 'processing' then return cjson.encode({ok=false,code='not_processing'}) end
-- Provider orders may only be financially completed after SMMKK confirms completion.
if action == 'completed' and tostring(target.supplier or '') == 'smmkk' then
  local supplier_id = tostring(target.supplier_order_id or '')
  local supplier_status = string.lower(tostring(target.supplier_status or ''))
  if supplier_id == '' or (supplier_status ~= 'completed' and supplier_status ~= 'complete') then
    return cjson.encode({ok=false,code='supplier_completion_unconfirmed'})
  end
end
if action == 'refunded_service_removed' and target.status ~= 'pending' then return cjson.encode({ok=false,code='not_untouched_pending'}) end
if action == 'refunded' and tostring(target.supplier or '') == 'smmkk' then
  local supplier_id = tostring(target.supplier_order_id or '')
  local status = string.lower(tostring(target.supplier_status or ''))
  if (target.status == 'waiting_supplier' or target.status == 'processing') and supplier_id == '' then
    return cjson.encode({ok=false,code='supplier_submission_ambiguous'})
  end
  if supplier_id ~= '' and status ~= 'canceled' and status ~= 'cancelled'
     and status ~= 'refunded' and status ~= 'failed' then
    return cjson.encode({ok=false,code='supplier_order_not_cancelled'})
  end
end
local currency = tostring(target.wallet_currency or 'EGP')
local amount = tonumber(target.wallet_total or target.total or 0)
if (currency ~= 'EGP' and currency ~= 'USD') or not amount or amount <= 0 then return cjson.encode({ok=false,code='invalid_wallet_amount'}) end
if tonumber(user.wallet_schema_version or 0) < 1 or type(user.wallets) ~= 'table' then
  local old_available = math.max(0, tonumber(user.topup or 0) or 0)
  local old_held = math.max(0, tonumber(user.held or 0) or 0)
  user.wallets = {EGP={available=old_available,held=old_held},USD={available=0,held=0}}
  user.wallet_schema_version = 1
end
if type(user.wallets.EGP) ~= 'table' then user.wallets.EGP = {available=0,held=0} end
if type(user.wallets.USD) ~= 'table' then user.wallets.USD = {available=0,held=0} end
local wallet_bucket = tostring(target.wallet_bucket or 'topup')
if wallet_bucket ~= 'topup' and wallet_bucket ~= 'earnings' then return cjson.encode({ok=false,code='invalid_wallet_bucket'}) end
local available_map, held_map = user.wallets[currency], user.wallets[currency]
if wallet_bucket == 'earnings' then
  if type(user.earnings) ~= 'table' then user.earnings={EGP=0,USD=0} end
  if type(user.earnings_held) ~= 'table' then user.earnings_held={EGP=0,USD=0} end
  available_map, held_map = user.earnings, user.earnings_held
end
local held = tonumber(held_map.held or held_map[currency] or 0)
local available = tonumber(available_map.available or available_map[currency] or 0)
if not held or not available or held < 0 or available < 0 or held ~= held or available ~= available then
  return cjson.encode({ok=false,code='invalid_wallet_balance'})
end
if held + 0.000001 < amount then return cjson.encode({ok=false,code='insufficient_held_balance',held=held,required=amount}) end
if wallet_bucket == 'topup' then
  user.wallets[currency].held = math.floor(math.max(0, held - amount) * 100 + 0.5) / 100
else
  user.earnings_held[currency] = math.floor(math.max(0, held - amount) * 100 + 0.5) / 100
end
if action ~= 'completed' then
  if wallet_bucket == 'topup' then
    user.wallets[currency].available = math.floor((available + amount) * 100 + 0.5) / 100
  else
    user.earnings[currency] = math.floor((available + amount) * 100 + 0.5) / 100
  end
  target.profit = 0
  target.refunded_at = tonumber(ARGV[4])
  target.refund_reason = ARGV[5]
  if type(user.orders) ~= 'table' then user.orders = {} end
  local found = false
  for _, summary in ipairs(user.orders) do
    if tostring(summary.no) == ARGV[1] then summary.status='refunded'; summary.refund_reason=ARGV[5]; found=true; break end
  end
  if not found then table.insert(user.orders, {name=target.name,total=amount,status='refunded',no=target.no,currency=currency,wallet_bucket=wallet_bucket,refund_reason=ARGV[5]}) end
else
  local cost = tonumber(ARGV[6])
  if not cost or cost < 0 then return cjson.encode({ok=false,code='invalid_actual_cost'}) end
  target.actual_cost = cost
  target.profit = math.floor((tonumber(target.total or 0) - cost) * 100 + 0.5) / 100
  target.completed_at = tonumber(ARGV[4])
  if type(user.orders) ~= 'table' then user.orders = {} end
  local found = false
  for _, summary in ipairs(user.orders) do
    if tostring(summary.no) == ARGV[1] then summary.status='completed'; summary.profit=target.profit; found=true; break end
  end
  if not found then table.insert(user.orders, {name=target.name,total=amount,status='completed',no=target.no,profit=target.profit,currency=currency}) end
end
target.status = action
user.topup = math.floor((tonumber(user.wallets.EGP.available or 0) or 0) * 100 + 0.5) / 100
user.held = math.floor((tonumber(user.wallets.EGP.held or 0) or 0) * 100 + 0.5) / 100
user._record_version = (tonumber(user._record_version or 0) or 0) + 1
local new_pending = {}
for _, item in ipairs(pending) do if tostring(item.no) ~= ARGV[1] then table.insert(new_pending, item) end end
local pending_json = (#new_pending == 0) and '[]' or cjson.encode(new_pending)
redis.call('SET', KEYS[1], cjson.encode(user))
redis.call('SET', KEYS[2], cjson.encode(all))
redis.call('SET', KEYS[3], pending_json)
return cjson.encode({ok=true,order=target,uid=ARGV[2],wallet_currency=currency,wallet_total=amount})
'''
    try:
        raw = redis.eval(script, keys=[f"topreach:user:{uid}", "topreach:all_orders", "topreach:pending_orders"], args=[str(no), uid, action, str(int(time.time())), str(reason or action), actual])
        if isinstance(raw, bytes): raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(result, dict) or not result.get("ok"):
            return result if isinstance(result, dict) else {"ok": False, "code": "invalid_response"}
        user_raw = _db_backend_get(f"topreach:user:{uid}")
        if isinstance(user_raw, bytes): user_raw = user_raw.decode("utf-8")
        MEM[f"topreach:user:{uid}"] = json.loads(user_raw)
        MEM_TS[f"topreach:user:{uid}"] = time.monotonic()
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            value = _db_backend_get(key)
            if isinstance(value, bytes): value = value.decode("utf-8")
            MEM[key] = json.loads(value) if value else []
            MEM_TS[key] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise



def update_supplier_status_atomic(no, uid, supplier_status, actual_cost=None, remains=None, partial_notice_sent=None, actual_cost_source=None):
    """Persist supplier status and optional cost to both order queues atomically."""
    global REDIS_DOWN
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم تحديث حالة المورد.")
    status = str(supplier_status or "Unknown")[:80]
    cost = ""
    if actual_cost is not None:
        value = float(actual_cost)
        if value < 0 or value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Invalid supplier actual cost.")
        cost = str(round(value, 2))
    remains_value = "" if remains is None else str(remains)[:100]
    notice = "" if partial_notice_sent is None else ("1" if partial_notice_sent else "0")
    cost_source = str(actual_cost_source or "")[:30]
    script = r'''
local all_raw = redis.call('GET', KEYS[1])
local pending_raw = redis.call('GET', KEYS[2])
if not all_raw then return cjson.encode({ok=false,code='order_list_missing'}) end
local all = cjson.decode(all_raw)
local pending = pending_raw and cjson.decode(pending_raw) or {}
local target = nil
for _, item in ipairs(all) do
  if tostring(item.no) == ARGV[1] then target = item; break end
end
if not target or tostring(target.uid or '') ~= ARGV[2] then
  return cjson.encode({ok=false,code='order_missing'})
end
if tostring(target.supplier or '') ~= 'smmkk' or tostring(target.supplier_order_id or '') == '' then
  return cjson.encode({ok=false,code='supplier_order_missing'})
end
target.supplier_status = ARGV[3]
if ARGV[4] ~= '' then target.actual_cost = tonumber(ARGV[4]) end
if ARGV[5] ~= '' then target.supplier_remains = ARGV[5] end
if ARGV[6] ~= '' then target.partial_notice_sent = (ARGV[6] == '1') end
if ARGV[7] ~= '' then target.actual_cost_source = ARGV[7] end
for _, item in ipairs(pending) do
  if tostring(item.no) == ARGV[1] and tostring(item.uid or '') == ARGV[2] then
    item.supplier_status = ARGV[3]
    if ARGV[4] ~= '' then item.actual_cost = tonumber(ARGV[4]) end
    if ARGV[5] ~= '' then item.supplier_remains = ARGV[5] end
    if ARGV[6] ~= '' then item.partial_notice_sent = (ARGV[6] == '1') end
    if ARGV[7] ~= '' then item.actual_cost_source = ARGV[7] end
  end
end
redis.call('SET', KEYS[1], cjson.encode(all))
redis.call('SET', KEYS[2], (#pending == 0) and '[]' or cjson.encode(pending))
return cjson.encode({ok=true,order=target})
'''
    try:
        raw = redis.eval(script, keys=["topreach:all_orders", "topreach:pending_orders"],
                         args=[str(no), str(uid), status, cost, remains_value, notice, cost_source])
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(result, dict) or not result.get("ok"):
            return result if isinstance(result, dict) else {"ok": False, "code": "invalid_response"}
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            value = _db_backend_get(key)
            if isinstance(value, bytes):
                value = value.decode("utf-8")
            MEM[key] = json.loads(value) if value else []
            MEM_TS[key] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise

def run_smmkk_status_sync():
    """Poll active SMMKK orders and settle only supplier-confirmed outcomes."""
    if not redis or REDIS_DOWN:
        raise RuntimeError("Database unavailable; supplier status sync refused.")
    lock_key = "topreach:locks:smmkk_status_sync"
    lock_token = str(time.time_ns())
    acquired = redis.set(lock_key, lock_token, ex=240, nx=True)
    if not acquired:
        return {"ok": True, "skipped": "already_running", "checked": 0, "completed": 0, "refunded": 0, "errors": 0}
    stats = {"ok": True, "checked": 0, "completed": 0, "refunded": 0, "partial_notices": 0, "errors": 0, "skipped": 0}
    try:
        raw = _db_backend_get("topreach:pending_orders")
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        pending = json.loads(raw) if raw else []
        if not isinstance(pending, list):
            raise RuntimeError("Pending order queue is invalid.")
        candidates = [
            dict(x) for x in pending
            if isinstance(x, dict)
            and str(x.get("status") or "").lower() == "processing"
            and str(x.get("supplier") or "").lower() == "smmkk"
            and str(x.get("supplier_order_id") or "").strip()
        ]
        # Rotate the queue so a long-running order cannot starve later orders.
        cursor_raw = redis.get("topreach:supplier_sync:last_order_no")
        if isinstance(cursor_raw, bytes):
            cursor_raw = cursor_raw.decode("utf-8")
        if cursor_raw:
            cursor_index = next((i for i, item in enumerate(candidates) if str(item.get("no")) == str(cursor_raw)), -1)
            if cursor_index >= 0:
                candidates = candidates[cursor_index + 1:] + candidates[:cursor_index + 1]
        candidates = candidates[:8]
        if candidates:
            redis.set("topreach:supplier_sync:last_order_no", str(candidates[-1].get("no")))
        for order in candidates:
            no = str(order.get("no") or "")
            uid = str(order.get("uid") or "")
            supplier_id = str(order.get("supplier_order_id") or "").strip()
            if not no or not uid:
                stats["skipped"] += 1
                continue
            try:
                response = supplier_request("status", order=supplier_id)
                info = response if isinstance(response, dict) and "status" in response else (
                    response.get(supplier_id, {}) if isinstance(response, dict) else {}
                )
                if not isinstance(info, dict) or info.get("error") or not info.get("status"):
                    raise ValueError("Unrecognized supplier status response")
                supplier_status = str(info.get("status") or "Unknown").strip()
                normalized = supplier_status.lower()
                reported_cost = None
                if info.get("charge") is not None:
                    try:
                        charge_usd = float(info.get("charge"))
                        fx = float(supplier_cfg().get("usd_egp", 0) or 0)
                        if charge_usd >= 0 and fx > 0:
                            reported_cost = round(charge_usd * fx, 2)
                    except (TypeError, ValueError, OverflowError):
                        reported_cost = None
                partial_first_notice = normalized == "partial" and not order.get("partial_notice_sent")
                status_update = update_supplier_status_atomic(
                    no, uid, supplier_status,
                    actual_cost=reported_cost,
                    remains=info.get("remains"),
                    partial_notice_sent=True if partial_first_notice else None,
                    actual_cost_source="supplier_charge" if reported_cost is not None else None,
                )
                if not status_update.get("ok"):
                    stats["errors"] += 1
                    print("[SUPPLIER_SYNC] order status save rejected: " + str(status_update.get("code", "unknown")), flush=True)
                    continue
                current = status_update["order"]
                previous_supplier_status = str(order.get("supplier_status") or "").strip().lower()
                if normalized and normalized != previous_supplier_status and normalized not in ("completed", "complete", "canceled", "cancelled", "refunded", "failed", "partial"):
                    if user_lang(uid) == "ar":
                        status_label = {
                            "pending": "قيد الانتظار",
                            "in progress": "قيد التنفيذ",
                            "processing": "قيد التنفيذ",
                            "inprogress": "قيد التنفيذ",
                        }.get(normalized, "قيد التنفيذ")
                        send(uid, f"📌 تحديث طلبك #{no}: {esc(status_label)}.")
                    else:
                        status_label = {
                            "pending": "Pending",
                            "in progress": "In progress",
                            "processing": "In progress",
                            "inprogress": "In progress",
                        }.get(normalized, "In progress")
                        send(uid, f"📌 Update for order #{no}: {esc(status_label)}.")
                if normalized in ("completed", "complete"):
                    actual_cost = current.get("actual_cost")
                    cost_source = current.get("actual_cost_source")
                    if actual_cost is None:
                        estimate = current.get("estimated_cost")
                        try:
                            estimate = float(estimate)
                            if estimate < 0 or estimate != estimate or estimate in (float("inf"), float("-inf")):
                                estimate = None
                        except (TypeError, ValueError, OverflowError):
                            estimate = None
                        if estimate is not None:
                            saved = update_supplier_status_atomic(
                                no, uid, supplier_status, actual_cost=estimate,
                                remains=info.get("remains"), actual_cost_source="estimated",
                            )
                            if saved.get("ok"):
                                current = saved["order"]
                                actual_cost = current.get("actual_cost")
                                cost_source = current.get("actual_cost_source")
                    if actual_cost is None:
                        stats["errors"] += 1
                        print("[SUPPLIER_SYNC] completion confirmed but no safe cost is available for order " + no, flush=True)
                        continue
                    settled = settle_order_atomic(no, "completed", actual_cost=float(actual_cost))
                    if settled.get("ok"):
                        send(uid, f"✅ اكتمل طلبك #{no} بنجاح! شكرًا لثقتك في TopReach." if user_lang(uid) == "ar" else f"✅ Your order #{no} has been completed successfully. Thank you for choosing TopReach.")
                        stats["completed"] += 1
                        print("[SUPPLIER_SYNC] completed order " + no + " cost_source=" + str(cost_source or "existing"), flush=True)
                    elif settled.get("code") != "already_settled":
                        stats["errors"] += 1
                        print("[SUPPLIER_SYNC] completion settlement refused for order " + no + ": " + str(settled.get("code", "unknown")), flush=True)
                elif normalized in ("canceled", "cancelled", "refunded", "failed"):
                    reason = "Supplier confirmed " + supplier_status
                    settled = settle_order_atomic(no, "refunded", reason=reason)
                    if settled.get("ok"):
                        send(uid, f"⚠️ تم إلغاء طلبك #{no} وإرجاع المبلغ المحجوز إلى رصيدك." if user_lang(uid) == "ar" else f"⚠️ Your order #{no} was canceled and the reserved amount has been returned to your wallet.")
                        stats["refunded"] += 1
                    elif settled.get("code") != "already_settled":
                        stats["errors"] += 1
                        print("[SUPPLIER_SYNC] refund settlement refused for order " + no + ": " + str(settled.get("code", "unknown")), flush=True)
                elif normalized == "partial" and partial_first_notice:
                    send(uid, f"⚠️ تم تنفيذ جزء من طلبك #{no}. جارٍ مراجعة الكمية المنفذة وتسوية الرصيد." if user_lang(uid) == "ar" else f"⚠️ Part of your order #{no} has been delivered. The remaining quantity and wallet settlement are being reviewed.")
                    stats["partial_notices"] += 1
                stats["checked"] += 1
            except Exception as exc:
                stats["errors"] += 1
                print("[SUPPLIER_SYNC] order " + no + " check failed: " + type(exc).__name__, flush=True)
        print("[SUPPLIER_SYNC] summary " + json.dumps(stats, ensure_ascii=False, sort_keys=True), flush=True)
        return stats
    finally:
        try:
            redis.eval(
                "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
                keys=[lock_key], args=[lock_token],
            )
        except Exception:
            print("[SUPPLIER_SYNC] lock release failed", flush=True)



def mark_order_processing_atomic(no, uid):
    """Move a manually handled or recoverable supplier order to processing atomically."""
    global REDIS_DOWN
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم تغيير حالة الطلب.")
    script = r'''
local all_raw = redis.call('GET', KEYS[1])
local pending_raw = redis.call('GET', KEYS[2])
if not all_raw then return cjson.encode({ok=false,code='order_list_missing'}) end
local all = cjson.decode(all_raw)
local pending = pending_raw and cjson.decode(pending_raw) or {}
local target = nil
for _, item in ipairs(all) do
  if tostring(item.no) == ARGV[1] then target = item; break end
end
if not target or tostring(target.uid or '') ~= ARGV[2] then
  return cjson.encode({ok=false,code='order_missing'})
end
if target.status ~= 'pending' and target.status ~= 'waiting_supplier' then
  return cjson.encode({ok=false,code='invalid_order_status'})
end
local supplier = tostring(target.supplier or '')
local supplier_id = tostring(target.supplier_order_id or '')
if supplier == 'smmkk' and supplier_id == '' then
  return cjson.encode({ok=false,code='supplier_submission_unconfirmed'})
end
if target.status == 'pending' and supplier ~= '' and supplier ~= 'manual' then
  return cjson.encode({ok=false,code='supplier_submission_unconfirmed'})
end
target.status = 'processing'
target.sent_to_supplier_at = tonumber(ARGV[3])
for _, item in ipairs(pending) do
  if tostring(item.no) == ARGV[1] and tostring(item.uid or '') == ARGV[2] then
    item.status = 'processing'
    item.sent_to_supplier_at = tonumber(ARGV[3])
  end
end
redis.call('SET', KEYS[1], cjson.encode(all))
redis.call('SET', KEYS[2], (#pending == 0) and '[]' or cjson.encode(pending))
return cjson.encode({ok=true,order=target})
'''
    try:
        raw = redis.eval(
            script,
            keys=["topreach:all_orders", "topreach:pending_orders"],
            args=[str(no), str(uid), str(int(time.time()))],
        )
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(result, dict) or not result.get("ok"):
            return result if isinstance(result, dict) else {"ok": False, "code": "invalid_response"}
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            value = _db_backend_get(key)
            if isinstance(value, bytes):
                value = value.decode("utf-8")
            MEM[key] = json.loads(value) if value else []
            MEM_TS[key] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise


def update_supplier_submission_atomic(no, uid, outcome, supplier_order_id="", actual_cost=None, error=None):
    """Atomically attach a supplier order ID or mark an ambiguous submission."""
    global REDIS_DOWN
    if outcome not in ("attached", "uncertain"):
        raise ValueError("Unsupported supplier submission outcome")
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ حالة إرسال المورد لم تُحدّث.")
    supplier_order_id = str(supplier_order_id or "").strip()[:120]
    if outcome == "attached" and not supplier_order_id:
        raise ValueError("Supplier order ID is required.")
    actual = ""
    if actual_cost is not None:
        actual_value = float(actual_cost)
        if actual_value < 0 or actual_value != actual_value or actual_value in (float("inf"), float("-inf")):
            raise ValueError("Invalid supplier actual cost.")
        actual = str(round(actual_value, 2))
    script = r'''
local all_raw = redis.call('GET', KEYS[1])
local pending_raw = redis.call('GET', KEYS[2])
if not all_raw then return cjson.encode({ok=false,code='order_list_missing'}) end
local all = cjson.decode(all_raw)
local pending = pending_raw and cjson.decode(pending_raw) or {}
local target = nil
for _, item in ipairs(all) do
  if tostring(item.no) == ARGV[1] then target = item; break end
end
if not target or tostring(target.uid or '') ~= ARGV[2] then
  return cjson.encode({ok=false,code='order_missing'})
end
if tostring(target.supplier or '') ~= 'smmkk' then
  return cjson.encode({ok=false,code='not_smmkk_order'})
end
local existing_id = tostring(target.supplier_order_id or '')
if ARGV[3] == 'attached' then
  if existing_id ~= '' then
    if existing_id == ARGV[4] then return cjson.encode({ok=true,duplicate=true,order=target}) end
    return cjson.encode({ok=false,code='supplier_id_conflict'})
  end
  if target.status ~= 'pending' and target.status ~= 'waiting_supplier' and target.status ~= 'processing' then
    return cjson.encode({ok=false,code='invalid_order_status'})
  end
  target.supplier_order_id = ARGV[4]
  target.status = 'processing'
  target.api_submitted_at = tonumber(ARGV[6])
  if ARGV[5] ~= '' then target.actual_cost = tonumber(ARGV[5]) end
  for _, item in ipairs(pending) do
    if tostring(item.no) == ARGV[1] and tostring(item.uid or '') == ARGV[2] then
      item.supplier_order_id = ARGV[4]
      item.status = 'processing'
      item.api_submitted_at = tonumber(ARGV[6])
      if ARGV[5] ~= '' then item.actual_cost = tonumber(ARGV[5]) end
    end
  end
else
  if existing_id ~= '' then
    return cjson.encode({ok=true,attached=true,order=target})
  end
  if target.status ~= 'pending' and target.status ~= 'waiting_supplier' then
    return cjson.encode({ok=false,code='invalid_order_status'})
  end
  target.status = 'waiting_supplier'
  target.api_error = ARGV[7]
  for _, item in ipairs(pending) do
    if tostring(item.no) == ARGV[1] and tostring(item.uid or '') == ARGV[2] then
      item.status = 'waiting_supplier'
      item.api_error = ARGV[7]
    end
  end
end
local pending_json = (#pending == 0) and '[]' or cjson.encode(pending)
redis.call('SET', KEYS[1], cjson.encode(all))
redis.call('SET', KEYS[2], pending_json)
return cjson.encode({ok=true,order=target})
'''
    try:
        raw = redis.eval(
            script,
            keys=["topreach:all_orders", "topreach:pending_orders"],
            args=[str(no), str(uid), outcome, supplier_order_id, actual, str(int(time.time())), str(error or "")[:300]],
        )
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(result, dict) or not result.get("ok"):
            return result if isinstance(result, dict) else {"ok": False, "code": "invalid_response"}
        for key in ("topreach:all_orders", "topreach:pending_orders"):
            value = _db_backend_get(key)
            if isinstance(value, bytes):
                value = value.decode("utf-8")
            MEM[key] = json.loads(value) if value else []
            MEM_TS[key] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise


def create_topup_atomic(topup_data, idempotency_key, unique_reference=None):
    """Create one pending top-up and reserve its reference atomically."""
    global REDIS_DOWN
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يتم تسجيل طلب الشحن.")
    payload = json.dumps(topup_data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    idem_key = "topreach:topup_idem:" + str(idempotency_key)
    unique_key = "topreach:topup_reference:" + str(unique_reference) if unique_reference else idem_key
    script = r'''
local previous = redis.call('GET', KEYS[4])
if previous then
  local decoded = cjson.decode(previous)
  local prior = decoded and decoded.topup
  local requested = cjson.decode(ARGV[1])
  if type(prior) ~= 'table' or type(requested) ~= 'table' then
    return cjson.encode({ok=false,code='idempotency_conflict'})
  end
  for key, value in pairs(requested) do
    if key ~= 'no' and key ~= 'created_at' and prior[key] ~= value then
      return cjson.encode({ok=false,code='idempotency_conflict'})
    end
  end
  decoded.duplicate = true
  return cjson.encode(decoded)
end
if KEYS[5] ~= KEYS[4] and redis.call('GET', KEYS[5]) then
  return cjson.encode({ok=false,code='duplicate_reference'})
end
local pending_raw = redis.call('GET', KEYS[1])
local all_raw = redis.call('GET', KEYS[2])
local pending = pending_raw and cjson.decode(pending_raw) or {}
local all = all_raw and cjson.decode(all_raw) or {}
if type(pending) ~= 'table' or type(all) ~= 'table' then return cjson.encode({ok=false,code='invalid_topup_lists'}) end
local item = cjson.decode(ARGV[1])
local amount = tonumber(item.amount)
local currency = tostring(item.currency or '')
if not amount or amount <= 0 or (currency ~= 'EGP' and currency ~= 'USD') then return cjson.encode({ok=false,code='invalid_amount_or_currency'}) end
local rounded_amount = math.floor(amount * 100 + 0.5) / 100
if math.abs(amount - rounded_amount) > 0.000001 or rounded_amount <= 0 then
  return cjson.encode({ok=false,code='invalid_amount_precision'})
end
item.amount = rounded_amount
item.no = redis.call('INCR', KEYS[3])
item.status = 'pending'
table.insert(pending, item)
table.insert(all, item)
redis.call('SET', KEYS[1], cjson.encode(pending))
redis.call('SET', KEYS[2], cjson.encode(all))
local result = {ok=true,topup=item}
redis.call('SET', KEYS[4], cjson.encode(result), 'EX', 86400)
if KEYS[5] ~= KEYS[4] then redis.call('SET', KEYS[5], tostring(item.no)) end
return cjson.encode(result)
'''
    try:
        raw = redis.eval(script, keys=["topreach:pending_topup", "topreach:all_topups", "topreach:counter", idem_key, unique_key], args=[payload])
        if isinstance(raw, bytes): raw = raw.decode("utf-8")
        result = json.loads(raw) if isinstance(raw, str) else raw
        if result.get("ok"):
            for key in ("topreach:pending_topup", "topreach:all_topups"):
                value = _db_backend_get(key)
                if isinstance(value, bytes): value = value.decode("utf-8")
                MEM[key] = json.loads(value) if value else []
                MEM_TS[key] = time.monotonic()
            counter = _db_backend_get("topreach:counter")
            if isinstance(counter, bytes): counter = counter.decode("utf-8")
            try: MEM["topreach:counter"] = int(counter)
            except (TypeError, ValueError): pass
            MEM_TS["topreach:counter"] = time.monotonic()
        return result
    except Exception:
        REDIS_DOWN = True
        raise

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
def save_list(k, v):
    # Financial queues must never report success when Redis persistence failed.
    if k in ("topreach:pending_orders", "topreach:pending_topup",
             "topreach:all_orders", "topreach:all_topups"):
        db_set_strict(k, v)
    else:
        db_set(k, v)

def next_no():
    # Redis INCR is atomic across concurrent webhook/server instances.
    global REDIS_DOWN
    if not redis or REDIS_DOWN:
        raise RuntimeError("Database connection is unavailable; order numbering refused.")
    try:
        number = int(redis.incr("topreach:counter"))
        if number <= 0:
            raise RuntimeError("Invalid order counter.")
        MEM["topreach:counter"] = number
        MEM_TS["topreach:counter"] = time.monotonic()
        return number
    except Exception:
        REDIS_DOWN = True
        raise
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
def process_topup_admin(no, action):
    """Atomically approve/reject one top-up, including wallet credit and list updates."""
    if action not in ("done", "rejected"):
        raise ValueError("Unsupported top-up action")
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ تم إيقاف العملية لحماية الرصيد.")
    pending_raw = _db_backend_get("topreach:pending_topup")
    if isinstance(pending_raw, bytes):
        pending_raw = pending_raw.decode("utf-8")
    pending_snapshot = json.loads(pending_raw) if pending_raw else []
    if not isinstance(pending_snapshot, list):
        pending_snapshot = []
    request_row = next((row for row in pending_snapshot if isinstance(row, dict) and str(row.get("no")) == str(no)), None)
    if not isinstance(request_row, dict) or not request_row.get("uid"):
        return {"ok": False, "code": "pending_record_missing"}
    uid = str(request_row["uid"])
    script = r'''
local pending = cjson.decode(redis.call('GET', KEYS[2]) or '[]')
local all = cjson.decode(redis.call('GET', KEYS[3]) or '[]')
local target = nil
local uid = nil
for _, item in ipairs(all) do
  if tostring(item.no) == ARGV[1] then target = item; break end
end
if not target or target.status ~= 'pending' then
  return cjson.encode({ok=false, code='already_processed'})
end
local pending_target = nil
for _, item in ipairs(pending) do
  if tostring(item.no) == ARGV[1] then pending_target = item; uid = tostring(item.uid or ''); break end
end
if not pending_target or uid == nil or uid == '' or uid ~= tostring(target.uid or '') then
  return cjson.encode({ok=false, code='pending_record_missing'})
end
if math.abs((tonumber(pending_target.amount) or 0) - (tonumber(target.amount) or 0)) > 0.000001
   or tostring(pending_target.currency or 'EGP') ~= tostring(target.currency or 'EGP')
   or tostring(pending_target.uid or '') ~= tostring(target.uid or '')
   or tostring(pending_target.method or '') ~= tostring(target.method or '')
   or tostring(pending_target.network or '') ~= tostring(target.network or '')
   or tostring(pending_target.transaction_id or '') ~= tostring(target.transaction_id or '')
   or tostring(pending_target.proof or '') ~= tostring(target.proof or '')
   or tostring(pending_target.proof_file_id or '') ~= tostring(target.proof_file_id or '')
   or tostring(pending_target.proof_caption or '') ~= tostring(target.proof_caption or '') then
  return cjson.encode({ok=false, code='topup_records_mismatch'})
end
local user_raw = redis.call('GET', KEYS[1])
if not user_raw then return cjson.encode({ok=false,code='user_missing'}) end
local user = cjson.decode(user_raw)
if tostring(user.id or uid) ~= uid then
  return cjson.encode({ok=false, code='user_mismatch'})
end
if ARGV[2] == 'done' then
  local amount = tonumber(target.amount)
  local currency = tostring(target.currency or 'EGP')
  if not amount or amount <= 0 or (currency ~= 'EGP' and currency ~= 'USD') then
    return cjson.encode({ok=false, code='invalid_amount_or_currency'})
  end
  local method = tostring(target.method or '')
  if method == 'Binance' then
    local proof_text = tostring(target.proof or '')
    local proof_photo = tostring(target.proof_file_id or '')
    local auto_verified = tostring(target.order_id or '') ~= ''
      and tostring(target.transaction_id or '') ~= ''
      and (tonumber(target.binance_amount_usdt) or 0) > 0
    local legacy_manual_proof = (#proof_text >= 5 and #proof_text <= 300) or #proof_photo >= 10
    -- New Binance deposits require signed Binance history verification; legacy proofs
    -- remain reviewable by the admin.
    if not auto_verified and not legacy_manual_proof then
      return cjson.encode({ok=false,code='invalid_binance_proof'})
    end
  elseif method == 'فودافون كاش' or method == 'اتصالات كاش' then
    if currency ~= 'EGP' or #tostring(target.proof or '') < 5 or #tostring(target.proof or '') > 100 then
      return cjson.encode({ok=false,code='invalid_local_payment_reference'})
    end
  else
    return cjson.encode({ok=false,code='unsupported_topup_method'})
  end
  if tonumber(user.wallet_schema_version or 0) < 1 or type(user.wallets) ~= 'table' then
    local old_available = math.max(0, tonumber(user.topup or 0) or 0)
    local old_held = math.max(0, tonumber(user.held or 0) or 0)
    user.wallets = {EGP={available=old_available, held=old_held}, USD={available=0, held=0}}
    user.wallet_schema_version = 1
    user.wallet_currency = 'EGP'
    user.wallet_country_verified = true
    user.wallet_country = user.wallet_country or 'EG'
    user.wallet_country_source = user.wallet_country_source or 'legacy_default'
  end
  if type(user.wallets.EGP) ~= 'table' then user.wallets.EGP = {available=0, held=0} end
  if type(user.wallets.USD) ~= 'table' then user.wallets.USD = {available=0, held=0} end
  if tostring(user.wallet_currency or 'EGP') ~= currency then
    return cjson.encode({ok=false,code='wallet_country_or_currency_unverified'})
  end
  local current = tonumber(user.wallets[currency].available)
  if not current or current < 0 or current ~= current then
    return cjson.encode({ok=false,code='invalid_wallet_balance'})
  end
  user.wallets[currency].available = math.floor((current + amount) * 100 + 0.5) / 100
  user.topup = math.floor((tonumber(user.wallets.EGP.available or 0) or 0) * 100 + 0.5) / 100
  user._record_version = (tonumber(user._record_version or 0) or 0) + 1
  user.held = math.floor((tonumber(user.wallets.EGP.held or 0) or 0) * 100 + 0.5) / 100
  target.status = 'done'
  target.approved_at = tonumber(ARGV[3])
else
  target.status = 'rejected'
  target.rejected_at = tonumber(ARGV[3])
end
local updated_pending = {}
for _, item in ipairs(pending) do
  if tostring(item.no) ~= ARGV[1] then table.insert(updated_pending, item) end
end
local pending_json = (#updated_pending == 0) and '[]' or cjson.encode(updated_pending)
redis.call('SET', KEYS[2], pending_json)
redis.call('SET', KEYS[3], cjson.encode(all))
if ARGV[2] == 'done' then redis.call('SET', KEYS[1], cjson.encode(user)) end
return cjson.encode({ok=true, topup=target, uid=uid})
'''
    raw = redis.eval(
        script,
        keys=[f"topreach:user:{uid}", "topreach:pending_topup", "topreach:all_topups"],
        args=[str(no), action, str(int(time.time()))],
    )
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    result = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(result, dict) or not result.get("ok"):
        code = result.get("code", "unknown") if isinstance(result, dict) else "invalid_response"
        return {"ok": False, "code": code}
    topup = result.get("topup") or {}
    result_uid = str(result.get("uid") or "")
    if not result_uid:
        raise RuntimeError("Atomic top-up result did not include the user ID.")
    if action == "done":
        user_raw = _db_backend_get(f"topreach:user:{result_uid}")
        if isinstance(user_raw, bytes):
            user_raw = user_raw.decode("utf-8")
        if not user_raw:
            raise RuntimeError("Approved wallet record could not be reloaded.")
        MEM[f"topreach:user:{result_uid}"] = json.loads(user_raw)
        MEM_TS[f"topreach:user:{result_uid}"] = time.monotonic()
    for key in ("topreach:pending_topup", "topreach:all_topups"):
        value = _db_backend_get(key)
        if isinstance(value, bytes):
            value = value.decode("utf-8")
        MEM[key] = json.loads(value) if value else []
        MEM_TS[key] = time.monotonic()
    return {"ok": True, "topup": topup, "uid": result_uid}


def fmt_full_order(x):
    comments = str(x.get("comments") or "").strip()
    comments_line = f"\n💬 التعليقات المخصصة:\n{esc(comments[:3000])}" if comments else ""
    currency = x.get("wallet_currency", x.get("currency", "EGP"))
    customer_total = wallet_money(x.get("wallet_total", x.get("total", 0)), currency)

    # Order totals are stored in EGP for accounting, even when the customer
    # paid from a USD wallet. Supplier costs are also normalized to EGP.
    def safe_money(value):
        try:
            amount = float(value)
            if amount < 0 or amount != amount or amount in (float("inf"), float("-inf")):
                return None
            return round(amount, 2)
        except (TypeError, ValueError, OverflowError):
            return None

    estimated_cost = safe_money(x.get("estimated_cost"))
    actual_cost = safe_money(x.get("actual_cost"))
    current_cost = actual_cost if actual_cost is not None else estimated_cost
    cost_source = str(x.get("actual_cost_source") or "")
    if current_cost is None:
        cost_line = "💸 تكلفة المورد: غير متاحة"
        expected_profit_line = "📊 الربح المتوقع: غير متاح"
    else:
        cost_label = "فعلية" if actual_cost is not None and cost_source == "supplier_charge" else "تقديرية"
        cost_line = f"💸 تكلفة المورد ({cost_label}): {current_cost:.2f} EGP"
        customer_total_egp = safe_money(x.get("total"))
        if customer_total_egp is None:
            expected_profit_line = "📊 الربح المتوقع: غير متاح"
        else:
            expected_profit = round(customer_total_egp - current_cost, 2)
            expected_profit_line = f"📊 الربح المتوقع: {expected_profit:.2f} EGP"

    realized_profit = safe_money(x.get("profit"))
    realized_profit_text = f"{realized_profit:.2f} EGP" if realized_profit is not None else "لم يُحسب بعد"

    # Keep TopReach's internal order lifecycle separate from the live supplier state.
    top_status = str(x.get("status") or "unknown").strip()
    top_status_labels = {
        "pending": "بانتظار موافقة الأدمن",
        "waiting_supplier": "بانتظار تأكيد الإرسال",
        "processing": "تمت الموافقة / قيد المعالجة",
        "completed": "مكتمل",
        "partial": "مكتمل جزئيًا",
        "refunded": "مسترد",
        "cancelled": "ملغي",
        "canceled": "ملغي",
        "failed": "فشل",
    }
    top_status_text = top_status_labels.get(top_status.lower(), top_status)

    supplier_status = str(x.get("supplier_status") or "").strip()
    supplier_status_labels = {
        "pending": "قيد الانتظار (Pending)",
        "in progress": "قيد التنفيذ (In progress)",
        "processing": "قيد التنفيذ (Processing)",
        "completed": "مكتمل (Completed)",
        "partial": "مكتمل جزئيًا (Partial)",
        "canceled": "ملغي (Canceled)",
        "cancelled": "ملغي (Cancelled)",
        "refunded": "مسترد (Refunded)",
        "failed": "فشل (Failed)",
    }
    supplier_status_text = (
        supplier_status_labels.get(supplier_status.lower(), supplier_status)
        if supplier_status else "لم تصل حالة بعد"
    )
    return (
        f"📦 <b>طلب #{x.get('no')}</b>\n🛒 {esc(x.get('name'))}\n🔗 {esc(x.get('link'))}"
        f"\n📊 الكمية: {esc(x.get('qty'))}{comments_line}\n💰 سعر العميل: {esc(customer_total)}"
        f"\n🔑 كود الخدمة لدى المزود: <code>{esc(x.get('supplier_service_id') or 'غير مربوط')}</code>"
        f"\n{cost_line}\n{expected_profit_line}"
        f"\n🧾 رقم طلب المورد: {esc(x.get('supplier_order_id', '—'))}"
        f"\n🆔 العميل: <code>{esc(x.get('uid'))}</code>"
        f"\n📌 حالة TopReach: {esc(top_status_text)}"
        f"\n🔄 حالة SMMKK: {esc(supplier_status_text)}"
        f"\n📈 الربح المحقق: {realized_profit_text}"
    )

def fmt_full_topup(x):
    cur=x.get("currency","EGP")
    if x.get("method") == "Binance":
        proof = "📷 صورة إثبات مرفقة" if x.get("proof_file_id") else f"🧾 إثبات: {esc(x.get('proof') or 'غير مرفق')}"
        extra = "\n" + proof
    else:
        extra = f"\n🔑 إثبات: {esc(x.get('proof'))}"
    return f"💳 <b>شحن #{x.get('no')}</b>\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} {cur}\n💳 الطريقة: {esc(x.get('method'))}{extra}\n📌 الحالة: {esc(x.get('status'))}"
TG_SESSION = requests.Session()

# User-supplied Binance Pay QR image (cropped to the scannable QR area).
BINANCE_QR_B64 = "iVBORw0KGgoAAAANSUhEUgAAAK8AAACvAQAAAACj6bPYAAABjklEQVR42u2XMXLjMAxFHyLP0B1zA/okkvdYO6OMlHjvFTMnoW8gdvSMrL+FXGyRYhuyCjr8BgTx+fFp4pvQC9/GD/zfMNoAei/R06nsWOWTeKnAwwr+fmKQUv3m3w3yJbmPfLghO7S67z/YL62h3YhtAXfNLrWhj5dKTye3MYYySKk6fbLZET/f8tm7SDQ71e7yGXPQBmFPKncpm292povAeOMrm9Wf5YyTpGJSIykA7ud84Eg+cMQ3kIKs5D4Yb0WvD3NbfqtPn2VK2K4CU3LSGupeLNr8JUm6pNLTpdJXnyXaIAAjmC7JxaWrLwVMUXEhuE9byWd/P9Wmj8kGewsu0vM4+SuE+it6xG1ewpZOBcbqs5RWiknSlSkp6pJalHRXplR6CC5qbcDYKTFoDfQ7MjXoUtJGl7Q912dq8C5h0Lxbg9LT1S+5uwKC0/JM60vBuwFT5IsRe2kg65ufKcPSCdMaXKzufQ7/FI823lyfX1ETh+efm4RhGWnj8Pg9HGHEfb7W1lj7+V/Wgf8CjXEbM4L8OKgAAAAASUVORK5CYII="
BINANCE_QR_UID = "443417596"

def send_binance_qr(chat_id, cfg, currency, lang="ar"):
    try:
        configured_uid = str(cfg.get("binance_uid") or BINANCE_QR_UID).strip()
        if configured_uid != BINANCE_QR_UID:
            print("[BINANCE_QR_CONFIG] configured UID does not match the embedded QR", flush=True)
            return False
        image_bytes = base64.b64decode(BINANCE_QR_B64, validate=True)
        if lang == "en":
            caption = ("🟡 <b>Binance Pay</b>\n"
                       "Scan the QR code in the Binance app to complete your payment.\n"
                       "👤 Account: <code>HAMED_ANANY</code>\n"
                       "Or send the payment to\n"
                       f"🔑 UID: <code>{esc(cfg.get('binance_uid') or '443417596')}</code>\n"
                       f"💱 Wallet currency: <b>{esc(currency)}</b>\n\n"
                       "Verify the payment details and amount in the Binance app before confirming.")
        else:
            caption = ("🟡 <b>Binance Pay</b>\n"
                       "امسح الكود من تطبيق Binance لإتمام الدفع.\n"
                       "👤 الحساب: <code>HAMED_ANANY</code>\n"
                       "أو إرسال على\n"
                       f"🔑 UID: <code>{esc(cfg.get('binance_uid') or '443417596')}</code>\n"
                       f"💱 عملة محفظتك: <b>{esc(currency)}</b>\n\n"
                       "تأكد من بيانات الدفع والمبلغ داخل تطبيق Binance قبل التأكيد.")
        response = TG_SESSION.post(
            API + "/sendPhoto",
            data={"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
            files={"photo": ("binance-payment-qr.png", image_bytes, "image/png")},
            timeout=(5, 20),
        )
        result = response.json() if response is not None else {}
        if not (response and response.ok and result.get("ok")):
            # Log only Telegram delivery diagnostics; never log secrets or payment data.
            description = str(result.get("description") or "no Telegram description")[:220]
            status_code = getattr(response, "status_code", "no_response")
            print(f"[BINANCE_QR_TELEGRAM_ERROR] HTTP {status_code}: {description}", flush=True)
            return False
        return True
    except Exception as exc:
        print("[BINANCE_QR_ERROR] " + type(exc).__name__, flush=True)
        return False

@log_slow("telegram_api")
def tg(m, d):
    # Last-mile localization guard for Telegram API calls that bypass send()/edit().
    # Preserve user-authored broadcast content; only localize known bot UI payloads.
    try:
        if isinstance(d, dict) and not d.get("_skip_localization") and m in ("sendMessage", "editMessageText", "sendPhoto", "answerCallbackQuery"):

            chat_id = d.get("chat_id")
            if chat_id is None and m == "answerCallbackQuery":
                chat_id = None
            lang = user_lang(str(chat_id)) if chat_id is not None and "user_lang" in globals() else "en"
            if "text" in d and isinstance(d["text"], str):
                d = dict(d)
                d["text"] = tr_text(d["text"], lang) if "tr_text" in globals() else d["text"]
            if "caption" in d and isinstance(d["caption"], str):
                d = dict(d)
                d["caption"] = tr_text(d["caption"], lang) if "tr_text" in globals() else d["caption"]
            markup = d.get("reply_markup")
            if isinstance(markup, dict) and isinstance(markup.get("inline_keyboard"), list) and "tr_keyboard" in globals():
                d = dict(d)
                d["reply_markup"] = dict(markup)
                d["reply_markup"]["inline_keyboard"] = tr_keyboard(markup["inline_keyboard"], lang)
        if isinstance(d, dict) and "_skip_localization" in d:
            d = dict(d)
            d.pop("_skip_localization", None)
        return TG_SESSION.post(f"{API}/{m}", json=d, timeout=(2, 5))
    except requests.exceptions.RequestException:
        return None

# --- SMMKK API integration (manual by default) ---
SMMKK_URL = "https://smmkk.com/api/v2"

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


# --- Sha7nawy Gate v2 wallet top-ups ---
SHA7NAWY_API_BASE = "https://gate.sha7nawy.com/api/v2"

def sha7nawy_credentials():
    return (str(db_get("topreach:secret:sha7nawy_public_key", "") or "").strip(),
            str(db_get("topreach:secret:sha7nawy_secret_key", "") or "").strip())

def sha7nawy_create_payment(order_id, number, amount, method, uid):
    public_key, _ = sha7nawy_credentials()
    if not public_key:
        raise RuntimeError("بوابة شحناوي غير مهيأة؛ أضف Public Key من لوحة الأدمن.")
    payload = {"order_id":str(order_id),"number":str(number),"amount":int(amount),
               "method":str(method),"description":"TopReach wallet top-up",
               "webhook_url":request.url_root.rstrip("/")+"/api/webhooks/sha7nawy",
               "metadata":{"user_id":str(uid),"platform":"TopReach"}}
    response = requests.post(SHA7NAWY_API_BASE+"/payment/create",
        headers={"Authorization":public_key,"Accept":"application/json",
                 "Content-Type":"application/json; charset=utf-8","X-App-Name":"TopReach"},
        json=payload,timeout=(5,20))
    try: body=response.json()
    except Exception: raise RuntimeError("استجابة غير مفهومة من بوابة شحناوي.")
    if not response.ok or not body.get("success") or not isinstance(body.get("data"),dict):
        raise RuntimeError(str(body.get("code") or response.status_code)+": "+str(body.get("message") or "تعذر إنشاء عملية الدفع")[:220])
    return body["data"]

@app.route("/api/webhooks/sha7nawy", methods=["POST"])
def sha7nawy_webhook():
    _, secret_key = sha7nawy_credentials()
    if not secret_key: return jsonify({"ok":False,"error":"webhook_not_configured"}),503
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),dict):
        return jsonify({"ok":False,"error":"invalid_payload"}),400
    txn=payload["data"]
    event=str(payload.get("event") or "")
    header_event=str(request.headers.get("X-Sha7nawy-Event") or "")
    if not event or header_event != event:
        return jsonify({"ok":False,"error":"event_mismatch"}),400
    status=str(txn.get("status") or "")
    reference=str(txn.get("reference") or "")
    number=str(txn.get("number") or "")
    method=str(txn.get("method") or "")
    order_id=str(txn.get("order_id") or "")
    try:
        amount=float(txn.get("amount"))
        if not amount.is_integer(): return jsonify({"ok":False,"error":"invalid_amount"}),400
        amount_text=format(amount,"g")
    except (TypeError,ValueError,OverflowError):
        return jsonify({"ok":False,"error":"invalid_amount"}),400
    timestamp=str(request.headers.get("X-Sha7nawy-Timestamp") or "")
    try:
        import datetime as _datetime
        sent_at=_datetime.datetime.fromisoformat(timestamp.replace("Z","+00:00")).timestamp()
        if abs(time.time()-sent_at)>900: return jsonify({"ok":False,"error":"stale_webhook"}),401
    except Exception: return jsonify({"ok":False,"error":"invalid_timestamp"}),401
    signed="|".join((reference,number,amount_text,method,status))
    expected=hmac.new(secret_key.encode("utf-8"),signed.encode("utf-8"),hashlib.sha256).hexdigest()
    received=str(request.headers.get("X-Sha7nawy-Signature-256") or "").strip().lower()
    if not received or not hmac.compare_digest(expected,received):
        return jsonify({"ok":False,"error":"invalid_signature"}),401
    delivery=str(request.headers.get("X-Sha7nawy-Delivery") or "").strip()
    if not delivery or not reference or not order_id or method not in ("vf_cash","et_cash"):
        return jsonify({"ok":False,"error":"invalid_transaction"}),400
    if str(txn.get("currency") or "").upper()!="EGP":
        return jsonify({"ok":False,"error":"invalid_currency"}),400
    rows_raw=_db_backend_get("topreach:all_topups")
    if isinstance(rows_raw,bytes): rows_raw=rows_raw.decode("utf-8")
    try: rows=json.loads(rows_raw) if rows_raw else []
    except Exception: return jsonify({"ok":False,"error":"topup_database_unavailable"}),503
    if not isinstance(rows,list): return jsonify({"ok":False,"error":"topup_database_unavailable"}),503
    row=next((x for x in rows if isinstance(x,dict) and str(x.get("order_id") or "")==order_id
              and str(x.get("reference") or "")==reference),None)
    if not row: return jsonify({"ok":False,"error":"topup_not_found"}),404
    expected_method="فودافون كاش" if method=="vf_cash" else "اتصالات كاش"
    metadata=txn.get("metadata") if isinstance(txn.get("metadata"),dict) else {}
    if (str(row.get("payment_gateway") or "")!="sha7nawy"
        or (metadata.get("user_id") is not None and str(metadata.get("user_id"))!=str(row.get("uid") or ""))
        or str(row.get("network") or "")!=method or str(row.get("method") or "")!=expected_method
        or abs(float(row.get("gateway_amount",row.get("amount",0)) or 0)-amount)>0.000001
        or str(row.get("phone") or "")!=number):
        return jsonify({"ok":False,"error":"transaction_mismatch"}),409
    if event=="transaction.completed" and status=="completed":
        # Gateway retries must be idempotent after a successful credit.
        if str(row.get("status") or "").lower() in ("done", "completed"):
            return jsonify({"ok":True,"status":"already_processed"}),200
        try: result=process_topup_admin(row.get("no"),"done")
        except Exception:
            print("[SHA7NAWY_WEBHOOK] credit processing failed",flush=True)
            return jsonify({"ok":False,"error":"credit_processing_failed"}),503
        if result.get("ok"):
            lang=user_lang(str(row["uid"]))
            msg=(f"✅ تم شحن محفظتك بمبلغ {amount:.0f} جنيه بنجاح."
                 if lang!="en" else f"✅ Your wallet has been credited with EGP {amount:.0f}.")
            send(str(row["uid"]),msg)
            return jsonify({"ok":True,"status":"credited"}),200
        if result.get("code")=="already_processed": return jsonify({"ok":True,"status":"already_processed"}),200
        return jsonify({"ok":False,"error":str(result.get("code") or "credit_failed")}),503
    if event=="transaction.rejected" and status=="rejected":
        # The first rejection removes the item from the pending queue.
        # A repeated webhook for the same rejected top-up is still successful.
        if str(row.get("status") or "").lower() in ("rejected", "declined", "cancelled"):
            return jsonify({"ok":True,"status":"already_processed"}),200
        try: result=process_topup_admin(row.get("no"),"rejected")
        except Exception: return jsonify({"ok":False,"error":"rejection_processing_failed"}),503
        if result.get("ok"):
            reason=str(txn.get("reason") or txn.get("failure_reason") or txn.get("rejection_reason") or txn.get("message") or "").strip()
            if not reason: reason="لم يكتمل تأكيد عملية الدفع خلال المهلة المحددة."
            reason=reason[:220]; lang=user_lang(str(row["uid"]))
            if lang=="en":
                rejection=f"❌ The payment could not be confirmed. No balance was added.\n\n📌 Reason: {reason}\n\nReference: <code>{esc(reference)}</code>\nContact support if you are sure you completed the payment."
            else:
                rejection=f"❌ تعذر تأكيد عملية الدفع. لم يتم إضافة أي رصيد.\n\n📌 سبب الرفض: {esc(reason)}\n\nتواصل مع الدعم لو أنت متأكد إنك دفعت.\nالمرجع: <code>{esc(reference)}</code>"
            send(str(row["uid"]),rejection)
            return jsonify({"ok":True,"status":"rejected"}),200
        if result.get("code")=="already_processed": return jsonify({"ok":True,"status":"already_processed"}),200
        return jsonify({"ok":False,"error":str(result.get("code") or "rejection_failed")}),503
    return jsonify({"ok":False,"error":"unsupported_event_status"}),400

def binance_api_credentials():
    api_key = str(db_get("topreach:secret:binance_api_key", "") or "").strip() or os.environ.get("BINANCE_API_KEY", "").strip()
    api_secret = str(db_get("topreach:secret:binance_api_secret", "") or "").strip() or os.environ.get("BINANCE_API_SECRET", "").strip()
    return api_key, api_secret

def binance_api_credentials_status():
    api_key, api_secret = binance_api_credentials()
    return bool(api_key), bool(api_secret)

def binance_pay_signed_history():
    api_key, api_secret = binance_api_credentials()
    missing = [name for name, value in (("API Key", api_key), ("Secret Key", api_secret)) if not value]
    if missing:
        raise RuntimeError("Missing Binance credential(s): " + ", ".join(missing) + ".")
    params = {"timestamp": int(time.time() * 1000), "recvWindow": 60000, "limit": 100}
    query = requests.compat.urlencode(params)
    signature = hmac.new(api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    # Sign and send the exact same query string; do not let requests re-encode it.
    url = "https://api.binance.com/sapi/v1/pay/transactions?" + query + "&signature=" + signature
    response = requests.get(url, headers={"X-MBX-APIKEY": api_key}, timeout=(8, 20))
    try:
        payload = response.json()
    except Exception:
        payload = None
    if not response.ok:
        code = payload.get("code") if isinstance(payload, dict) else response.status_code
        message = payload.get("msg") or payload.get("message") if isinstance(payload, dict) else (response.text or "")[:180]
        raise RuntimeError("Binance HTTP {} code {}: {}".format(response.status_code, code, str(message)[:180]))
    if not isinstance(payload, dict):
        raise RuntimeError("Binance returned a non-JSON response (HTTP {}).".format(response.status_code))
    if payload.get("success") is not True or str(payload.get("code")) != "000000" or not isinstance(payload.get("data"), list):
        raise RuntimeError("Binance API code {}: {}".format(payload.get("code"), str(payload.get("message") or payload.get("msg") or "invalid response")[:180]))
    return payload["data"]

def verify_binance_pay_order(order_id, expected_usdt, receiver_uid):
    order_id = str(order_id or "").strip()
    if not re.fullmatch(r"[0-9]{8,30}", order_id):
        return {"ok": False, "code": "invalid_order_id"}
    try:
        rows = binance_pay_signed_history()
    except Exception as exc:
        detail = "{}: {}".format(type(exc).__name__, str(exc)[:240])
        print("[BINANCE_PAY_VERIFY_ERROR] " + detail, flush=True)
        return {"ok": False, "code": "binance_unavailable", "detail": detail}
    matches = [x for x in rows if isinstance(x, dict) and str(x.get("orderId") or "") == order_id]
    if len(matches) != 1:
        return {"ok": False, "code": "order_not_found" if not matches else "ambiguous_order"}
    row = matches[0]
    try:
        amount, expected = float(row.get("amount")), float(expected_usdt)
    except (TypeError, ValueError):
        return {"ok": False, "code": "invalid_amount"}
    receiver = row.get("receiverInfo") if isinstance(row.get("receiverInfo"), dict) else {}
    if str(row.get("orderType") or "").upper() not in ("C2C", "PAY"):
        return {"ok": False, "code": "unsupported_order_type"}
    if amount <= 0 or str(row.get("currency") or "").upper() != "USDT":
        return {"ok": False, "code": "not_incoming_usdt"}
    if str(receiver.get("binanceId") or "") != str(receiver_uid):
        return {"ok": False, "code": "wrong_receiver"}
    if abs(amount - expected) > 0.00000001:
        return {"ok": False, "code": "amount_mismatch"}
    if not row.get("transactionId"):
        return {"ok": False, "code": "missing_transaction_id"}
    return {"ok": True, "order": row, "transaction_id": str(row["transactionId"]), "amount_usdt": amount}

def supplier_cfg():
    # One-time switch from SMMXServer to SMMKK. Never reuse the previous
    # provider API key or catalog because service IDs and credentials differ.
    migration_key = "topreach:migrations:smmkk_provider_switch_v1"
    v = db_get("topreach:supplier:smmkk", None)
    if isinstance(v, dict):
        if not db_get(migration_key, False):
            v = dict(v)
            v.pop("api_key", None)
            v.pop("services_fetched_at", None)
            db_set("topreach:supplier:smmkk:services", [])
            db_set("topreach:supplier:smmkk", v)
            db_set(migration_key, True)

        # Hide products left over from retired providers. Keep their records
        # for order/history integrity, but never expose them for new purchases.
        legacy_products_marker = "topreach:migrations:hide_retired_provider_products_v1"
        if not db_get(legacy_products_marker, False):
            products = load_services_storage([])
            changed = False
            retired_suppliers = {"smmxserver", "pdsmmpanel", "jtsmmpanel"}
            if isinstance(products, list):
                for item in products:
                    if not isinstance(item, dict):
                        continue
                    old_supplier = str(item.get("supplier") or "").strip().lower()
                    if old_supplier in retired_suppliers:
                        item["hidden"] = True
                        item["api_enabled"] = False
                        item["needs_review"] = True
                        item["supplier_disabled"] = True
                        changed = True
                if changed:
                    save_services(products)
            db_set(legacy_products_marker, True)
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
    db_set("topreach:supplier:smmkk", migrated)
    marker = "topreach:migrations:disable_pdsmmpanel_products_v1"
    if not db_get(marker, False):
        products = load_services_storage([])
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
def save_supplier_cfg(v): db_set("topreach:supplier:smmkk", v)

def save_supplier_cfg_durable(v):
    """Persist supplier settings with a fresh Redis write/read check.
    Retry the backend even when REDIS_DOWN is stale from a transient failure.
    """
    global REDIS_DOWN
    key = "topreach:supplier:smmkk"
    raw = json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if not redis:
        raise RuntimeError("Upstash Redis is not configured.")
    try:
        _db_backend_set(key, raw)
        stored = _db_backend_get(key)
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8")
        if stored != raw:
            raise RuntimeError("Supplier settings read-after-write verification failed.")
        now = time.monotonic()
        MEM[key] = v
        MEM_TS[key] = now
        REDIS_DOWN = False
    except Exception:
        REDIS_DOWN = True
        raise

def purge_legacy_supplier_data():
    """One-time removal of legacy JTSMMPANEL data; preserve customers and wallet balances."""
    marker = "topreach:migrations:smmkk_only_v1"
    if db_get(marker, False):
        return {"orders": 0, "refunded": 0, "services": 0}
    all_orders = get_list("topreach:all_orders")
    pending = get_list("topreach:pending_orders")
    legacy_orders = [x for x in all_orders + pending if isinstance(x, dict) and str(x.get("supplier", "")).strip().lower() == "jtsmmpanel"]
    unique_orders = {}
    for order in legacy_orders:
        no = str(order.get("no", "")).strip()
        if no:
            unique_orders[no] = order
    legacy_nos = set(unique_orders)
    refunded_count = 0
    for no, order in unique_orders.items():
        uid = str(order.get("uid", "")).strip()
        status = str(order.get("status", "")).strip().lower()
        if not uid:
            raise RuntimeError("تعذر تنظيف الطلب القديم #{}: لا يوجد معرف عميل محفوظ؛ أوقفنا العملية لحماية الأرصدة.".format(no))
        if status in ("completed", "refunded", "refunded_service_removed"):
            continue
        settled = settle_order_atomic(no, "refunded", reason="legacy_supplier_removed")
        if not settled.get("ok"):
            raise RuntimeError("تعذر استرداد الطلب القديم #{} ذريًا: {}. أوقفنا تنظيف بيانات المورد لحماية الأرصدة.".format(no, settled.get("code", "unknown")))
        refunded_count += 1
    save_list("topreach:all_orders", [x for x in all_orders if not (isinstance(x, dict) and str(x.get("supplier", "")).strip().lower() == "jtsmmpanel")])
    save_list("topreach:pending_orders", [x for x in pending if not (isinstance(x, dict) and (str(x.get("supplier", "")).strip().lower() == "jtsmmpanel" or str(x.get("no")) in legacy_nos))])
    services = get_services()
    retained = [x for x in services if isinstance(x, dict) and x.get("supplier") == "smmkk"]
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

def supplier_catalog():
    """Read the SMMKK catalog, supporting compact storage for large catalogs."""
    raw = db_get("topreach:supplier:smmkk:services", [])
    if isinstance(raw, str) and raw.startswith("zlib64:"):
        try:
            decoded = zlib.decompress(base64.b64decode(raw[7:])).decode("utf-8")
            value = json.loads(decoded)
            return value if isinstance(value, list) else []
        except Exception as exc:
            raise RuntimeError("تعذر فك بيانات كتالوج SMMKK المحفوظة: " + type(exc).__name__)
    return raw if isinstance(raw, list) else []

def save_supplier_catalog(catalog):
    """Compress the supplier catalog before writing to Redis and verify the write."""
    raw = json.dumps(catalog, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    packed = "zlib64:" + base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
    db_set_strict("topreach:supplier:smmkk:services", packed)
    # Verify both storage integrity and decoded row count before proceeding.
    saved = supplier_catalog()
    if len(saved) != len(catalog):
        raise RuntimeError("فشل التحقق من عدد خدمات كتالوج SMMKK بعد الحفظ.")
    return len(packed)

def supplier_catalog_index():
    """Exact provider service IDs from the latest successfully fetched catalog."""
    catalog = supplier_catalog()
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
        r = requests.post(SMMKK_URL, data=payload, headers=headers, timeout=25)
    except requests.exceptions.Timeout:
        raise ValueError("انتهت مهلة الاتصال بمورد SMMKK قبل وصول رد. لم نعد إرسال الطلب تلقائيًا لتجنب التكرار.")
    except requests.exceptions.RequestException as e:
        # Do not include request payload or API key in diagnostic messages.
        raise ValueError(f"تعذر الاتصال بمورد SMMKK: {type(e).__name__}")
    if not r.ok:
        # Preserve a short, sanitized response preview to distinguish API rejection
        # from a CDN/WAF/hosting block. Never expose the configured API key.
        preview = (r.text or "").replace(key, "[REDACTED]").strip()[:450]
        content_type = r.headers.get("Content-Type", "غير محدد")
        if not preview:
            preview = "لا يوجد نص في رد السيرفر"
        raise ValueError(
            f"SMMKK رفض الطلب: HTTP {r.status_code}. "
            f"Content-Type: {content_type}. تفاصيل الرد: {preview}"
        )
    try: data = r.json()
    except Exception:
        preview = (r.text or "").replace(key, "[REDACTED]").strip()[:300]
        raise ValueError("المورد رجّع استجابة غير مفهومة (ليست JSON): " + (preview or "رد فارغ"))
    if isinstance(data, dict) and data.get("error"):
        raise ValueError(str(data.get("error"))[:300])
    return data


def submit_smmkk_order_after_approval(order):
    """Submit one admin-approved SMMKK order exactly once."""
    if not isinstance(order, dict):
        return {"ok": False, "code": "order_missing"}
    no = str(order.get("no") or "").strip()
    uid = str(order.get("uid") or "").strip()
    if not no or not uid:
        return {"ok": False, "code": "order_missing"}
    if str(order.get("supplier") or "").lower() != "smmkk":
        return {"ok": False, "code": "not_smmkk_order"}
    if str(order.get("supplier_order_id") or "").strip():
        return {"ok": True, "duplicate": True, "order": order}
    if str(order.get("status") or "").lower() != "pending":
        return {"ok": False, "code": "invalid_order_status"}
    service = next((x for x in get_services() if str(x.get("id")) == str(order.get("sid"))), None)
    if not service or service.get("hidden"):
        return {"ok": False, "code": "service_unavailable"}
    if str(service.get("supplier") or "").lower() != "smmkk":
        return {"ok": False, "code": "service_supplier_mismatch"}
    service_id = str(order.get("supplier_service_id") or service.get("supplier_service_id") or "").strip()
    if not service_id or service_id != str(service.get("supplier_service_id") or "").strip():
        return {"ok": False, "code": "supplier_service_unlinked"}
    if not service.get("api_enabled"):
        return {"ok": False, "code": "service_api_disabled"}
    provider_kind = service_provider_kind(service)
    if provider_kind not in ("default", "custom_comments"):
        return {"ok": False, "code": "unsupported_service_type"}
    if not supplier_service_is_current(service_id):
        return {"ok": False, "code": "supplier_service_not_current"}
    cfg = supplier_cfg()
    add_params = {"service": service_id, "link": str(order.get("link") or "")}
    if provider_kind == "custom_comments":
        comments = normalize_custom_comments(str(order.get("comments") or ""))
        try:
            quantity = int(order.get("qty") or 0)
        except (TypeError, ValueError):
            quantity = 0
        if not comments or len(comments) != quantity:
            return {"ok": False, "code": "invalid_custom_comments"}
        add_params["comments"] = "\n".join(comments)
    else:
        try:
            quantity = int(order.get("qty") or 0)
        except (TypeError, ValueError):
            quantity = 0
        if quantity <= 0:
            return {"ok": False, "code": "invalid_quantity"}
        add_params["quantity"] = quantity

    # A permanent per-order claim prevents duplicate supplier orders if the
    # request times out or the server crashes after SMMKK accepted it.
    claim_key = "topreach:supplier_submission_claim:" + no
    if not redis or REDIS_DOWN:
        return {"ok": False, "code": "database_unavailable"}
    try:
        claimed = redis.set(claim_key, str(int(time.time())), nx=True)
    except Exception:
        return {"ok": False, "code": "database_unavailable"}
    if not claimed:
        fresh = next((x for x in get_list("topreach:all_orders") if str(x.get("no")) == no), {})
        if fresh.get("supplier_order_id"):
            return {"ok": True, "duplicate": True, "order": fresh}
        return {"ok": False, "code": "submission_already_attempted"}

    try:
        result = supplier_request("add", **add_params)
        if not isinstance(result, dict) or not result.get("order"):
            raise ValueError(str(result.get("error", "لم يرجع المورد رقم الطلب.")) if isinstance(result, dict) else "استجابة غير متوقعة من المورد.")
        charge_egp = None
        if result.get("charge") is not None:
            try:
                fx = float(cfg.get("usd_egp", 0) or 0)
                if fx > 0:
                    charge_egp = round(float(result.get("charge")) * fx, 2)
            except (TypeError, ValueError, OverflowError):
                charge_egp = None
        attached = update_supplier_submission_atomic(
            no, uid, "attached", supplier_order_id=result.get("order"), actual_cost=charge_egp
        )
        if not attached.get("ok"):
            raise RuntimeError("Supplier accepted the order but TopReach could not save the supplier order ID: " + str(attached.get("code", "unknown")))
        return {"ok": True, "order": attached.get("order"), "supplier_order_id": str(result.get("order"))}
    except Exception as exc:
        try:
            uncertain = update_supplier_submission_atomic(no, uid, "uncertain", error=str(exc))
            if uncertain.get("attached"):
                return {"ok": True, "duplicate": True, "order": uncertain.get("order")}
        except Exception as update_exc:
            print("[SUPPLIER_SUBMISSION_STATE_ERROR] {} {}".format(no, type(update_exc).__name__), flush=True)
        print("[SUPPLIER_APPROVAL_SUBMISSION_UNCERTAIN] {} {}".format(no, type(exc).__name__), flush=True)
        notify_admin_event(
            "⚠️ تعذر تأكيد إرسال طلب التزويد للمزود",
            f"رقم الطلب: <b>#{esc(no)}</b>\nالعميل: <code>{esc(uid)}</code>\nالخدمة: {esc(order.get('name') or '')}\nالسبب: <code>{esc(str(exc)[:300])}</code>\nالرصيد ما زال محجوزًا؛ راجع حالة الطلب قبل إعادة المحاولة.",
            "admin_orders",
        )
        return {"ok": False, "code": "submission_uncertain", "error": str(exc)[:240]}


def refresh_usd_egp(force=False, recalculate=True):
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
        if cached_rate > 0 and recalculate:
            recalculate_smmkk_service_costs(cached_rate)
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
        # Callers performing a full catalog import can defer repricing until
        # the freshly fetched supplier catalog has passed validation.
        if recalculate:
            recalculate_smmkk_service_costs(rate)
        return True, None
    except Exception as e:
        return False, str(e)[:180]
def recalculate_smmkk_service_costs(rate=None):
    """Repair stored SMMKK costs from their original USD rates."""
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
        if not isinstance(item, dict) or item.get("supplier") != "smmkk":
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
                price = supplier_sale_price(cost, minimum_profit=3.0, item=item)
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
def is_google_reviews_service(item):
    """True only for Google/Google Maps review and rating services."""
    if not isinstance(item, dict):
        return False
    name = unicodedata.normalize("NFKC", " ".join(str(item.get(k) or "") for k in (
        "name", "category", "sub", "platform", "supplier_provider_name",
        "supplier_provider_category",
    ))).lower()
    google = any(term in name for term in ("google", "خرائط جوجل", "خرائط قوقل", "جوجل"))
    review = any(term in name for term in (
        "review", "reviews", "rating", "ratings", "تقييم", "تقييمات", "مراجعة", "مراجعات"
    ))
    return google and review


def supplier_sale_price(cost, margin=None, minimum_profit=None, item=None):
    """Retail price per 1,000; Google review services use a 50% cost markup."""
    cost = max(0.0, float(cost or 0))
    if is_google_reviews_service(item):
        return round(cost * 1.50, 2)
    profit = 3.0 if minimum_profit is None else max(0.0, float(minimum_profit))
    return round(cost + profit, 2)

def service_unit_price(item, currency="EGP", api=False):
    """Return the per-1,000 price in the customer's wallet currency."""
    if currency not in ("EGP", "USD"):
        raise ValueError("Unsupported customer currency")
    try:
        cost_egp = max(0.0, float(item.get("cost", 0) or 0))
    except (TypeError, ValueError):
        cost_egp = 0.0
    try:
        supplier_usd = max(0.0, float(item.get("supplier_rate_usd", 0) or 0))
    except (TypeError, ValueError):
        supplier_usd = 0.0
    fx = currency_fx_rate()
    if supplier_usd > 0:
        # Preserve the provider's native USD rate for international customers.
        if cost_egp <= 0:
            cost_egp = supplier_rate_egp(supplier_usd)
        if cost_egp <= 0:
            raise ValueError("EGP supplier conversion is unavailable.")
        cost_usd = supplier_usd
    elif cost_egp > 0:
        if fx <= 0:
            raise ValueError("USD exchange rate is unavailable.")
        cost_usd = cost_egp / fx
    else:
        # Services without a known supplier cost retain their configured sale price.
        configured_egp = max(0.0, float(item.get("price", 0) or 0))
        if currency == "USD":
            if fx <= 0:
                raise ValueError("USD exchange rate is unavailable.")
            return configured_egp / fx
        return round(configured_egp, 2)
    if is_google_reviews_service(item):
        # Google review category: 50% retail markup, 40% API reseller markup.
        multiplier = 1.40 if api else 1.50
        return round((cost_usd if currency == "USD" else cost_egp) * multiplier, 4 if currency == "USD" else 2)
    if currency == "USD":
        return cost_usd + (0.05 if api else 0.08)
    return cost_egp + (2.0 if api else 3.0)

def service_catalog_sort_key(item, currency="EGP"):
    """Sort customer catalog entries by the displayed retail unit price, low to high."""
    try:
        price = round(float(service_unit_price(item, currency, api=False)), 2)
    except (TypeError, ValueError, OverflowError):
        price = float("inf")
    return (price, str(item.get("name", "")).casefold(), str(item.get("id", "")))

def api_reseller_unit_price(item, currency="EGP"):
    """API wholesale rate per 1,000: EGP +2 or USD +0.05."""
    return service_unit_price(item, currency, api=True)

def order_amounts(item, quantity, currency="EGP", api=False):
    """Calculate final wallet debit and EGP reporting value without FX double-markup."""
    unit_price = service_unit_price(item, currency, api=api)
    wallet_total = round(unit_price * float(quantity) / 1000.0, 2)
    if currency == "USD":
        fx = currency_fx_rate()
        # For SMMX USD-priced services, use the same supplier FX as actual-cost
        # accounting. Manual EGP-cost services use the unmarked market FX.
        if float(item.get("supplier_rate_usd", 0) or 0) > 0:
            try:
                accounting_fx = float(supplier_cfg().get("usd_egp", 0) or fx)
            except (TypeError, ValueError):
                accounting_fx = fx
        else:
            accounting_fx = fx
        if accounting_fx <= 0:
            raise ValueError("Accounting exchange rate is unavailable.")
        total_egp = round(wallet_total * accounting_fx, 2)
    else:
        total_egp = wallet_total
    return total_egp, wallet_total, unit_price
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
        (("google maps reviews", "google maps review", "maps reviews", "maps review"), "تقييمات خرائط جوجل"),
        (("google reviews", "google review"), "تقييمات جوجل"),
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
    catalog = supplier_catalog()
    cfg = supplier_cfg()
    try: fx = float(cfg.get("usd_egp", 0) or 0)
    except (TypeError, ValueError): fx = 0
    used = {str(z.get("supplier_service_id") or "") for z in get_services() if z.get("supplier") == "smmkk"}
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
    catalog = supplier_catalog()
    services = get_services()
    used = {str(z.get("supplier_service_id") or "") for z in services if z.get("supplier") == "smmkk"}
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
    # Only unlinked local service records are candidates for explicit SMMKK matching.
    return [
        z for z in get_services()
        if z.get("supplier") != "smmkk"
        and not str(z.get("supplier_service_id") or "").strip()
    ]

def refund_pending_orders_before_service_removal(service_records):
    """Refund untouched SMMKK orders before their service records disappear."""
    removed_provider_ids = {
        str(item.get("supplier_service_id") or "").strip()
        for item in service_records
        if isinstance(item, dict)
        and str(item.get("supplier") or "").strip().lower() == "smmkk"
        and str(item.get("supplier_service_id") or "").strip()
    }
    if not removed_provider_ids:
        return 0
    return refund_pending_orders_for_removed_services(removed_provider_ids)

def refund_pending_orders_for_removed_services(removed_service_ids):
    """Atomically refund only untouched pending orders for removed provider services."""
    removed_ids = {str(x).strip() for x in removed_service_ids if str(x).strip()}
    if not removed_ids:
        return 0
    pending = get_list("topreach:pending_orders")
    all_orders = get_list("topreach:all_orders")
    all_by_no = {str(x.get("no")): x for x in all_orders if isinstance(x, dict) and x.get("no") is not None}
    refunded = 0
    for queued in pending:
        if not isinstance(queued, dict):
            continue
        no = str(queued.get("no") or "").strip()
        order = all_by_no.get(no, queued)
        order_sid = str(order.get("supplier_service_id") or "").strip()
        queued_sid = str(queued.get("supplier_service_id") or "").strip()
        order_supplier = str(order.get("supplier") or "").strip().lower()
        queued_supplier = str(queued.get("supplier") or "").strip().lower()
        order_status = str(order.get("status") or "").strip().lower()
        queued_status = str(queued.get("status") or "").strip().lower()
        # Both persisted order copies must agree that this is an untouched
        # provider order. A supplier ID in either copy means it may have
        # reached the provider and must never be auto-refunded here.
        has_supplier_order_id = bool(
            str(order.get("supplier_order_id") or "").strip()
            or str(queued.get("supplier_order_id") or "").strip()
        )
        if (not no or not order_sid or order_sid not in removed_ids
                or queued_sid != order_sid
                or order_supplier != "smmkk" or queued_supplier != "smmkk"
                or order_status != "pending" or queued_status != "pending"
                or has_supplier_order_id):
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
        settled = settle_order_atomic(no, "refunded_service_removed", reason="supplier_service_removed")
        if not settled.get("ok"):
            raise RuntimeError("تعذر استرداد الطلب #{} ذريًا: {}. أوقفنا حذف الخدمات لحماية الرصيد.".format(no, settled.get("code", "unknown")))
        wallet_amount = float(settled.get("wallet_total", order.get("wallet_total", amount)) or amount)
        wallet_currency = str(settled.get("wallet_currency", order.get("wallet_currency", "EGP")))
        refunded += 1
        try:
            send(uid, "⚠️ تم إلغاء طلبك #{} لأن الخدمة لم تعد متاحة.\n↩️ تم فك حجز المبلغ وإرجاع {} إلى رصيدك في TopReach.".format(no, wallet_money(wallet_amount, wallet_currency)))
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

    catalog = supplier_catalog()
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
    # A full rebuild is a true replacement: do not carry any old product
    # descriptions, category overrides, local rows, or legacy supplier data.
    # Order records and customer wallets are stored separately and are untouched.
    admin_descriptions_by_supplier_id = {}
    if not replace_all:
        for existing in existing_services:
            if not isinstance(existing, dict) or str(existing.get("supplier") or "").lower() != "smmkk":
                continue
            provider_id = str(existing.get("supplier_service_id") or "").strip()
            if not provider_id:
                continue
            admin_ar = str(existing.get("admin_description") or "").strip()
            admin_en = str(existing.get("admin_description_en") or "").strip()
            preserved = {}
            if admin_ar or admin_en:
                preserved.update({"admin_description": admin_ar, "admin_description_en": admin_en})
            if existing.get("admin_category_override"):
                preserved.update({
                    "admin_category_override": True,
                    "admin_platform": str(existing.get("admin_platform") or existing.get("platform") or ""),
                    "admin_sub": str(existing.get("admin_sub") or existing.get("sub") or ""),
                })
            if preserved:
                admin_descriptions_by_supplier_id[provider_id] = preserved
    services = [] if replace_all else list(existing_services)
    live_service_ids = set(catalog_by_id.keys())
    removed_service_ids = {
        str(item.get("supplier_service_id") or "").strip()
        for item in existing_services
        if isinstance(item, dict) and item.get("supplier") == "smmkk"
        and str(item.get("supplier_service_id") or "").strip()
        and str(item.get("supplier_service_id") or "").strip() not in live_service_ids
    }
    removed_service_count = len(removed_service_ids)
    refunded_removed_orders = 0
    if not replace_all and removed_service_ids:
        refunded_removed_orders = refund_pending_orders_for_removed_services(removed_service_ids)
        services = [
            item for item in services
            if not (isinstance(item, dict) and item.get("supplier") == "smmkk"
                    and str(item.get("supplier_service_id") or "").strip() in removed_service_ids)
        ]
    fx = float(cfg.get("usd_egp", 0) or 0)
    minimum_profit = 3.0
    activated = 0
    price_updated = 0
    auto_linked = 0
    added = 0
    skipped = 0
    # Drop legacy custom platform labels on a full replacement as well.
    custom = {} if replace_all else get_custom()
    custom_changed = bool(replace_all)
    catalog_by_id = supplier_catalog_index()

    # An old or unknown supplier ID must never remain orderable.
    for item in services:
        if item.get("supplier") != "smmkk":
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
                       if z.get("supplier") == "smmkk"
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
            # Refresh every local row linked to this supplier ID. Legacy
            # duplicate rows otherwise retain stale limits and fail verification.
            for duplicate_link in services:
                if (isinstance(duplicate_link, dict)
                        and str(duplicate_link.get("supplier") or "").strip().lower() == "smmkk"
                        and str(duplicate_link.get("supplier_service_id") or "").strip() == sid):
                    duplicate_link["min"] = minimum
                    duplicate_link["max"] = maximum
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
        name = raw_name[:80]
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
            provider_description = supplier_service_description(provider)
            old_provider_description = str(linked.get("supplier_provider_description") or "").strip()
            current_description = str(linked.get("desc") or "").strip()
            # Preserve the last known provider description if the provider omits it,
            # and never overwrite a custom description written by the admin.
            if provider_description:
                if not current_description or current_description == old_provider_description:
                    linked["desc"] = provider_description
                linked["supplier_provider_description"] = provider_description
            elif not old_provider_description and current_description:
                linked["supplier_provider_description"] = current_description
            # Admin-selected category always wins over supplier categorization.
            if linked.get("admin_category_override"):
                platform = str(linked.get("admin_platform") or linked.get("platform") or platform)
                sub = str(linked.get("admin_sub") or linked.get("sub") or sub)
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
                linked["price"] = supplier_sale_price(cost_egp, minimum_profit=minimum_profit, item=linked)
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

        sale_price = supplier_sale_price(cost_egp, minimum_profit=minimum_profit, item={"name": name, "platform": platform, "sub": sub, "category": raw_category})
        new_service = {
            "id": sid if replace_all else str(next_id),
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
            "supplier": "smmkk",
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
        # Restore the admin-written description only for the exact same
        # supplier service code; never match by name, position, or local ID.
        saved_admin_description = admin_descriptions_by_supplier_id.get(sid)
        if saved_admin_description:
            new_service.update(saved_admin_description)
            if new_service.get("admin_category_override"):
                new_service["platform"] = str(new_service.get("admin_platform") or new_service.get("platform") or platform)
                new_service["sub"] = str(new_service.get("admin_sub") or new_service.get("sub") or sub)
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
        detail = DB_LAST_ERROR or ("Redis client is not configured." if not redis else "Redis was marked unavailable before catalog verification.")
        raise RuntimeError("تعذر حفظ كتالوج المنتجات في قاعدة البيانات. السبب التقني: " + detail + ". لم يتم تأكيد نجاح الاستيراد.")

    # Verify the persisted product list, not only the in-process cache.
    try:
        stored = load_services_storage([])
    except Exception as exc:
        REDIS_DOWN = True
        raise RuntimeError("تعذرت قراءة كتالوج المنتجات من قاعدة البيانات للتحقق من الحفظ: " + type(exc).__name__)

    expected_ids = [str(x.get("supplier_service_id") or "") for x in services]
    actual_ids = [str(x.get("supplier_service_id") or "") for x in stored] if isinstance(stored, list) else []
    if not isinstance(stored, list) or len(stored) != len(services) or actual_ids != expected_ids:
        raise RuntimeError("فشل التحقق من عدد المنتجات أو ترتيب أكوادها بعد الحفظ؛ لم نعلن اكتمال الاستيراد.")

    # Verify saved limits and descriptions when the live catalog actually
    # supplies a description. If it omits one, preserve the last known saved
    # description instead of incorrectly treating that preservation as a mismatch.
    expected_by_id = {
        str(row.get("service") or "").strip(): row
        for row in catalog
        if isinstance(row, dict) and str(row.get("service") or "").strip()
    }
    for saved in stored:
        if not isinstance(saved, dict):
            raise RuntimeError("تم العثور على سجل منتج غير صالح بعد الحفظ.")
        # Only SMMKK-linked products are governed by this live supplier
        # catalog. A manually-created or other-provider product may carry an
        # unrelated supplier_service_id and must not block this sync.
        if str(saved.get("supplier") or "").strip().lower() != "smmkk":
            continue
        sid = str(saved.get("supplier_service_id") or "").strip()
        provider = expected_by_id.get(sid)
        if not provider:
            continue
        try:
            saved_min, saved_max = int(saved.get("min")), int(saved.get("max"))
            provider_min, provider_max = int(provider.get("min")), int(provider.get("max"))
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("بيانات الحدود المحفوظة غير صالحة للخدمة " + sid)
        if saved_min != provider_min or saved_max != provider_max:
            raise RuntimeError("حدود الخدمة المحفوظة لا تطابق القائمة الحية للخدمة " + sid)
        provider_desc = supplier_service_description(provider)
        saved_desc = str(saved.get("supplier_provider_description") or "").strip()[:1500]
        if provider_desc and saved_desc != provider_desc:
            raise RuntimeError("وصف الخدمة المحفوظ لا يطابق الوصف الحي للخدمة " + sid)

    cfg["default_margin_pct"] = 0.0
    cfg["minimum_profit_per_1000"] = 3.0
    cfg["api_minimum_profit_per_1000"] = 2.0
    cfg["bulk_imported_at"] = int(time.time())
    save_supplier_cfg(cfg)
    if REDIS_DOWN:
        raise RuntimeError("تم حفظ المنتجات لكن تعذر حفظ إعدادات المزامنة؛ راجع اتصال قاعدة البيانات.")
    return added, skipped, 0, activated, len(catalog), price_updated, auto_linked, removed_service_count, refunded_removed_orders

def api_settings_text(balance_override=None, currency_override=None):
    cfg = supplier_cfg(); mode = cfg.get("mode", "manual")
    last_refresh = db_get("topreach:supplier:catalog_refresh:last_success", {})
    if not isinstance(last_refresh, dict):
        last_refresh = {}
    refresh_time = str(last_refresh.get("last_success_at_utc") or "لم يتم تسجيل تحديث ناجح بعد")
    refresh_rate = last_refresh.get("usd_egp")
    refresh_count = last_refresh.get("services_fetched")
    last_auth_failure = db_get("topreach:supplier:catalog_refresh:last_auth_failure", {})
    if not isinstance(last_auth_failure, dict):
        last_auth_failure = {}
    auth_failure_time = str(last_auth_failure.get("failed_at_utc") or "لا يوجد رفض توقيع مسجل")
    last_attempt = db_get("topreach:supplier:catalog_refresh:last_attempt", {})
    if not isinstance(last_attempt, dict):
        last_attempt = {}
    attempt_time = str(last_attempt.get("started_at_utc") or "لا توجد محاولة مسجلة")
    attempt_status = str(last_attempt.get("status") or "unknown")
    attempt_label = {"running": "⏳ قيد التنفيذ", "success": "✅ اكتملت", "failed": "❌ فشلت"}.get(attempt_status, "غير متاح")
    attempt_error = str(last_attempt.get("error") or "")[:220]
    attempt_notice = last_attempt.get("notification_sent")
    attempt_extra = ("\n📨 إشعار تيليجرام: " + ("✅ تم الإرسال" if attempt_notice else "❌ لم يصل")) if attempt_status == "success" else ""
    if attempt_error:
        attempt_extra += "\n⚠️ سبب الفشل: " + esc(attempt_error)
    key_state = "✅ محفوظ" if cfg.get("api_key") else "❌ غير مضاف"
    tested = "✅ تم الاختبار" if cfg.get("tested_at") else "لم يتم الاختبار بعد"
    bal = balance_override if balance_override is not None else cfg.get("balance")
    bal_currency = currency_override or cfg.get("currency", "USD")
    bal_txt = f"\n💳 رصيد المورد: {esc(bal)} {esc(bal_currency)}" if bal is not None else ""
    fx = cfg.get("usd_egp", 0)
    fx_mode = "تلقائي كل 6 ساعات عبر QStash (سعر السوق)" if cfg.get("usd_egp_auto") else "يدوي"
    fx_updated = int(cfg.get("usd_egp_updated_at", 0) or 0)
    fx_time = time.strftime("%Y-%m-%d", time.gmtime(fx_updated)) if fx_updated else "غير متاح"
    return ("🔌 <b>إدارة المورد - SMMKK</b>\n\n"
            f"🔑 API Key: {key_state}\n🌐 API URL: <code>{SMMKK_URL}</code>\n"
            f"💱 سعر الدولار بالجنيه: {esc(fx) if fx else 'غير محدد'} ({fx_mode})\n"
            f"🗓 آخر تحديث لسعر الصرف: {fx_time}\n"
             f"🕒 آخر مزامنة ناجحة: {esc(refresh_time)}\n"
             f"🛰 آخر محاولة تلقائية عبر QStash: {esc(attempt_time)}\n"
             f"📍 حالة آخر محاولة: {attempt_label}{attempt_extra}\n"
             f"🔐 آخر رفض توقيع QStash: {esc(auth_failure_time)}\n"
             f"📦 عدد الخدمات في آخر مزامنة: {esc(refresh_count) if refresh_count is not None else 'غير متاح'}\n"
             f"💱 سعر الدولار وقت آخر مزامنة: {esc(refresh_rate) if refresh_rate is not None else 'غير متاح'} EGP\n"
            f"🧾 المصدر: <a href='https://www.exchangerate-api.com'>ExchangeRate-API</a>\n"
            f"🧪 حالة الاتصال: {tested}{bal_txt}\n"
            f"📈 تسعير البوت: تكلفة المورد + 3 ج / 1000 | API: تكلفة المورد + 2 ج / 1000\n"
            f"⚙️ وضع التشغيل الحالي: {'🤖 تلقائي' if mode == 'automatic' else '🖐 يدوي'}\n\n"
            "ملحوظة: اختبار الاتصال وجلب الخدمات لا يرسلان أي طلبات شراء. خدمات المورد غير Default تظل مخفية لحين دعم حقول إدخالها بشكل صحيح.")
def api_settings_kb():
    cfg=supplier_cfg(); mode=cfg.get("mode","manual")
    return [[{"text":"🔑 إضافة / تغيير API Key","callback_data":"api_set_key"}],
            [{"text":"🧪 اختبار الاتصال والرصيد","callback_data":"api_test"},{"text":"🔄 مزامنة الخدمات + سعر الدولار الآن","callback_data":"api_fetch"}],
            [{"text":"📅 إعداد / فحص جدولة QStash","callback_data":"api_qstash_setup"}],
            [{"text":"🧪 اختبار تشغيل QStash الآن","callback_data":"api_qstash_test"}],
            [{"text":"⚡ استيراد كل الخدمات تلقائيًا","callback_data":"api_import_all"}],
            [{"text":"🧭 تقرير مطابقة الخدمات غير المربوطة","callback_data":"match_report:0"}],
            [{"text":"🔄 تفعيل / تحديث سعر الدولار تلقائيًا","callback_data":"api_auto_fx"}],
            [{"text":"💱 تحديد سعر الدولار يدويًا","callback_data":"api_set_fx"}],
            [{"text":"🖐 تشغيل يدوي" + (" ✅" if mode=="manual" else ""),"callback_data":"api_mode:manual"},{"text":"🤖 تشغيل تلقائي" + (" ✅" if mode=="automatic" else ""),"callback_data":"api_mode:automatic"}],
            [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]]
def api_services_page(page=0, uid=None):
    lang = user_lang(str(uid)) if uid is not None else "ar"
    catalog=supplier_catalog()
    if not isinstance(catalog,list): catalog=[]
    size=12; start=page*size; chunk=catalog[start:start+size]
    kb=[]
    for x in chunk:
        sid=str(x.get("service",""))
        raw_name = str(x.get("name") or "Service")
        name = localized_catalog_text(raw_name, lang, f"Service #{sid}" if lang == "en" else f"خدمة رقم {sid}")[:36]
        kb.append([{"text":f"#{sid} {name}","callback_data":f"api_svc:{sid}"}])
    nav=[]
    if page>0: nav.append({"text":"⬅ السابق","callback_data":f"api_page:{page-1}"})
    if start+size<len(catalog): nav.append({"text":"التالي ➡","callback_data":f"api_page:{page+1}"})
    if nav: kb.append(nav)
    kb.append([{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}])
    body = (f"📥 <b>SMMKK Services</b>\nSaved services: {len(catalog)}\nChoose a service to view its details and link it to your store.\nPage: {page+1}" if lang == "en" else f"📥 <b>خدمات SMMKK</b>\nإجمالي الخدمات المحفوظة: {len(catalog)}\nاختر خدمة لعرض تفاصيلها وربطها بمتجرك.\nالصفحة: {page+1}")
    return kb, body
def main_menu_kb(uid=None):
    en = user_lang(str(uid)) == "en" if uid is not None else False
    return [
        [{"text": "🚀 Services" if en else "🚀 خدمات التزويد", "callback_data": "menu_services"}],
        [{"text": "💰 Wallet" if en else "💰 الرصيد", "callback_data": "menu_topup"}, {"text": "👤 My Account" if en else "👤 حسابي", "callback_data": "account_back"}],
        [{"text": "📋 My Orders" if en else "📋 طلباتي", "callback_data": "menu_orders"}, {"text": "🔌 API" if en else "🔌 قسم API", "callback_data": "menu_api"}],
        [{"text": "🛍 Account Marketplace" if en else "🛍 متجر الحسابات", "callback_data": "market_store"}],
        [{"text": "➕ Sell an account" if en else "➕ بيع حساب", "callback_data": "market_sell"}, {"text": "📦 My listings" if en else "📦 حساباتي المعروضة", "callback_data": "market_my_listings"}],
        [{"text": "✈️ Official Telegram Channel" if en else "✈️ قناة Telegram الرسمية", "url": "https://t.me/TopReachPanel"}, {"text": "📘 Official Facebook Page" if en else "📘 صفحة Facebook الرسمية", "url": "https://www.facebook.com/TopReachPanel"}],
        [{"text": "🆘 Support" if en else "🆘 الدعم", "url": SUPPORT_URL}],
    ]
BOTTOM_KB = {"keyboard": [[{"text": "🏠 القائمة"}, {"text": "💰 الرصيد"}, {"text": "📋 طلباتي"}], [{"text": "👤 حسابي"}, {"text": "🌐 تابعنا"}], [{"text": "🔌 قسم API"}, {"text": "🆘 الدعم"}]], "resize_keyboard": True, "is_persistent": True}
BOTTOM_TEXTS = {"🏠 القائمة", "القائمة", "🚀 خدمات التزويد", "خدمات التزويد", "🔎 بحث عن خدمة", "بحث عن خدمة", "🔎 Search Services", "Search Services", "📋 طلباتي", "طلباتي", "💰 شحن رصيد", "شحن رصيد", "💰 الرصيد", "الرصيد", "👤 حسابي", "حسابي", "🌐 تابعنا", "تابعنا", "🌐 اللغة", "اللغة", "🔌 قسم API", "قسم API", "API", "🆘 الدعم", "الدعم", "🏠 Menu", "Menu", "💰 Add Funds", "Add Funds", "📋 My Orders", "My Orders", "👤 My Account", "My Account", "🌐 Follow us", "Follow us", "🔌 API", "🆘 Support", "Support", "🌐 Language", "🌐 اللغة / Language", "💱 Currency", "💱 العملة",
    "🛍 متجر الحسابات", "➕ بيع حساب", "📦 حساباتي المعروضة", "💸 أرباحي والسحب", "🛍 Account Market", "➕ Sell Account", "📦 My Listings", "💸 Earnings & withdrawals"}
def wallet_topup_screen(uid):
    user=get_user(uid); cur=user_currency(uid); en=user_lang(uid)=="en"
    bot_balance=wallet_balance(user,cur,"available"); api_balance=wallet_balance(user,cur,"available")
    points=int(user.get("api_points",0) or 0)
    if en:
        body=f"💰 <b>Your Wallet</b>\n\n💳 Bot Balance: <b>{esc(wallet_money(bot_balance,cur))}</b>\n🔌 API Balance: <b>{esc(wallet_money(api_balance,cur))}</b>\n⭐ API Points: <b>{points}</b>"
        kb=[[{"text":"➕ Add Funds","callback_data":"wallet_add_funds","style":"success"}],[{"text":"🧾 Top-up History","callback_data":"wallet_topup_history","style":"primary"}],[{"text":"⬅ Main Menu","callback_data":"menu_home","style":"primary"}]]
    else:
        body=f"💰 <b>رصيدك الحالي</b>\n\n💳 رصيد البوت: <b>{esc(wallet_money(bot_balance,cur))}</b>\n🔌 رصيد API: <b>{esc(wallet_money(api_balance,cur))}</b>\n⭐ نقاط API: <b>{points}</b>"
        kb=[[{"text":"➕ طلب شحن رصيد","callback_data":"wallet_add_funds","style":"success"}],[{"text":"🧾 سجل الشحن","callback_data":"wallet_topup_history","style":"primary"}],[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home","style":"primary"}]]
    return body,kb
def wallet_topup_methods(uid):
    en=user_lang(uid)=="en"
    rows=[[{"text":"🟡 Binance","callback_data":"binance_deposit","style":"primary"}]]
    if is_verified_egyptian(uid):
        rows.append([{"text":"💳 Electronic Wallet" if en else "💳 محفظة إلكترونية","callback_data":"sha7nawy_start","style":"primary"}])
    rows.append([{"text":"❌ Cancel" if en else "❌ إلغاء","callback_data":"wallet_cancel_flow","style":"danger"}])
    return rows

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

def _style_navigation_buttons(kb):
    """Use the same primary-blue style for pagination and back/navigation buttons."""
    if not isinstance(kb, list):
        return kb
    nav_words = (
        "السابق", "التالي", "رجوع", "العودة", "القائمة الرئيسية", "المنصات",
        "الأقسام", "نتائج البحث", "بحث جديد", "لوحة الأدمن", "لوحة الادمن",
        "إعدادات المورد", "اعدادات المورد", "تفاصيل خدمة المورد", "التقرير",
        "back", "previous", "next", "platforms", "categories", "main menu",
        "search results", "new search", "admin panel", "supplier settings",
    )
    for row in kb:
        if not isinstance(row, list):
            continue
        for button in row:
            if not isinstance(button, dict) or "text" not in button:
                continue
            label = str(button.get("text", "")).strip().lower()
            callback = str(button.get("callback_data", "")).lower()
            is_page_counter = bool(re.fullmatch(r"\d+\s*/\s*\d+", label))
            is_navigation = any(word in label for word in nav_words) or is_page_counter
            is_pagination_callback = any(token in callback for token in (
                "_page:", "page:", "platp:", "subp:", "api_page:", "api_link_page:",
                "usrsearch_page:", "match_report:", "admin_products_page:",
            ))
            if is_navigation or is_pagination_callback:
                button["style"] = "primary"
    return kb

def send(cid, text, kb=None, bottom=False):
    lang = user_lang(str(cid))
    text = tr_text(text, lang)
    kb = _style_navigation_buttons(_full_width_inline_keyboard(tr_keyboard(kb, lang)))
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
def notify_admin_event(title, details, callback_data="admin_back", max_attempts=3, timeout=10):
    """Deliver admin alerts over an isolated HTTP request and verify Telegram's result."""
    admin_chat = str(ADMIN_ID or "").strip()
    if not re.fullmatch(r"-?\d+", admin_chat):
        print("[ADMIN_EVENT_NOTIFY_FAILED] ADMIN_ID is missing or invalid", flush=True)
        return False
    message = "🔔 <b>تنبيه إداري جديد - TopReach</b>\n\n" + str(title or "حدث جديد") + "\n" + str(details or "")
    keyboard = [[{"text":"📂 فتح لوحة الإدارة","callback_data":str(callback_data or "admin_back")}]]
    data = {
        "chat_id": admin_chat,
        "text": message,
        "parse_mode": "HTML",
        "reply_markup": {"inline_keyboard": keyboard},
    }
    last_status = "no_response"
    last_description = ""
    attempts_limit = max(1, min(3, int(max_attempts or 1)))
    for attempt in range(1, attempts_limit + 1):
        try:
            # Keep operational notifications independent from the shared bot HTTP session.
            response = requests.post(API + "/sendMessage", json=data, timeout=timeout)
            try:
                payload = response.json()
            except Exception:
                payload = {}
            if response.ok and isinstance(payload, dict) and payload.get("ok") is True:
                return True
            last_status = str(response.status_code)
            last_description = str(payload.get("description") or "Telegram rejected the message")[:240]
            # Retry rate limits and temporary Telegram/server failures only.
            if response.status_code not in (429, 500, 502, 503, 504):
                break
        except Exception as exc:
            last_status = type(exc).__name__
            last_description = "Telegram notification request raised an exception"
        if attempt < attempts_limit:
            time.sleep(attempt)
    print("[ADMIN_EVENT_NOTIFY_FAILED] status={} attempts={} description={}".format(
        last_status, attempt, last_description), flush=True)
    return False

def edit(cid, mid, text, kb=None):
    # Update the active Telegram message in place: one API request per screen
    # transition instead of sendMessage + deleteMessage.
    lang = user_lang(str(cid))
    text = tr_text(text, lang)
    kb = _style_navigation_buttons(_full_width_inline_keyboard(tr_keyboard(kb, lang)))
    d = {"chat_id": cid, "message_id": mid, "text": text, "parse_mode": "HTML"}
    if kb is not None:
        d["reply_markup"] = {"inline_keyboard": kb}
    response = tg("editMessageText", d)
    try:
        payload = response.json() if response is not None else {}
        if response is not None and response.status_code == 200 and isinstance(payload, dict) and payload.get("ok"):
            return response
        description = str(payload.get("description", "")) if isinstance(payload, dict) else ""
        # Telegram returns this when the user taps the already-open page.
        if "message is not modified" in description.lower():
            return response
    except Exception:
        pass

    # Fallback only when Telegram cannot edit the original message.
    fallback = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
    if kb is not None:
        fallback["reply_markup"] = {"inline_keyboard": kb}
    sent = tg("sendMessage", fallback)
    try:
        payload = sent.json() if sent is not None else {}
        if sent is not None and sent.status_code == 200 and isinstance(payload, dict) and payload.get("ok"):
            tg("deleteMessage", {"chat_id": cid, "message_id": mid})
            return sent
    except Exception:
        pass
    return response

# --- Customer language support (Arabic / English) ---
def telegram_default_language(language_code):
    code = str(language_code or "").strip().lower().replace("_", "-")
    return "ar" if code == "ar" or code.startswith("ar-") else "en"

def apply_telegram_default_language(user, language_code):
    """Follow Telegram's UI language unless the user explicitly chose a bot language."""
    if not isinstance(user, dict):
        return False
    # Preserve explicit choices and legacy saved languages whose source predates this field.
    if user.get("language_source") == "user":
        return False
    if user.get("language") in ("ar", "en") and "language_source" not in user:
        return False
    desired = telegram_default_language(language_code)
    changed = user.get("language") != desired or user.get("language_source") != "telegram"
    user["language"] = desired
    user["language_source"] = "telegram"
    return changed

def user_lang(uid):
    user = get_user(str(uid))
    chosen = user.get("language")
    return chosen if chosen in ("ar", "en") else "en"

def tr_text(value, lang):
    if lang != "en" or not isinstance(value, str):
        return value
    # Normalize the top-up prompt before applying phrase translations. This also
    # repairs malformed mixed-language text produced by older deployments.
    value = value.replace("اختار وسيلة الشحن:", "Choose a payment method:")
    value = value.replace("اختار and سيلة الشحن:", "Choose a payment method:")
    value = value.replace("اختار and وسيلة الشحن:", "Choose a payment method:")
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
        ("🌐 تابعنا", "🌐 Follow us"),
        ("🌐 اللغة", "🌐 Language"),
        ("🚀 خدمات التزويد", "🚀 Services"),
        ("🔎 بحث عن خدمة", "🔎 Search Services"),
        ("بحث عن خدمة", "Search Services"),
        ("اختر لغة البوت / Choose your language", "Choose your language"),
        ("🔌 قسم API", "🔌 API"),
        ("اختار وسيلة الشحن:", "Choose a payment method:"),
        ("عملة محفظتك:", "Wallet currency:"),
        ("ابعت مبلغ الإيداع بعملة", "Enter the deposit amount in"),
        ("بعد مراجعة تفاصيل الدفع داخل التطبيق.", "after reviewing the payment details in the app."),
        ("🟡 <b>شحن عبر Binance</b>", "🟡 <b>Pay with Binance</b>"),
        ("🌍 تحقق من دولة الحساب", "🌍 Verify account country"),
        ("🌍 تحقق من الدولة", "🌍 Verify country"),
        ("⬅ إلغاء", "⬅ Cancel"),
        ("⏳ <b>طلبات معلقة:</b>", "⏳ <b>Pending orders:</b>"),
        ("(محجوز)", "(Held)"),
        ("مفيش طلبات.", "You have no orders yet."),
        ("✅ <b>طلبات مكتملة:</b>", "✅ <b>Completed orders:</b>"),
        ("👤 <b>حسابك</b>", "👤 <b>Your Account</b>"),
        ("💱 العملة:", "💱 Currency:"),
        ("🔒 الرصيد المحجوز:", "🔒 Held balance:"),
        ("الأدمن فقط يقدر يضيف ويحذف مشرفين.", "Only administrators can add or remove moderators."),
        ("حصلت مشكلة أثناء تنفيذ الطلب. حاول مرة تانية.", "Something went wrong while processing your request. Please try again."),
        ("تعذر فتح القائمة بسبب خطأ مؤقت. حاول مرة تانية.", "The menu could not be opened due to a temporary error. Please try again."),
        ("وصلت الصورة. لرفع إثبات Binance، ابدأ طلب الشحن أولًا من زر شحن الرصيد.", "Image received. To submit Binance payment proof, start a top-up request using Add Funds first."),
        ("تعذر فتح نافذة تأكيد الدولة حاليًا. حاول مرة أخرى.", "The country confirmation window is currently unavailable. Please try again."),
        ("🌍 <b>تأكيد الدولة مطلوب مرة واحدة</b>", "🌍 <b>One-time country confirmation required</b>"),
        ("اضغط الزر لفتح نافذة التأكيد. بعد النجاح هنكمل طلبك تلقائيًا.", "Tap the button to open the confirmation window. Your request will continue automatically after confirmation."),
        ("🌍 اضغط لفتح التحقق التلقائي، وسيتم تحديد الدولة بمجرد فتح الصفحة.", "🌍 Tap to open automatic verification. Your country will be detected when the page opens."),
        ("اضغط الزر لفتح صفحة التحقق الآمنة.", "Tap the button to open the secure verification page."),
        ("افتح التحقق الآمن مرة واحدة لتحديد دولة حسابك وعملة المحفظة تلقائيًا.", "Complete secure verification once to automatically set your account country and wallet currency."),
        ("تم إنهاء محادثة الدعم الذكي. لو احتجت مساعدة تقدر تفتح الدعم مرة أخرى.", "The AI support conversation has ended. You can open Support again whenever you need help."),
        ("🆘 الدعم", "🆘 Support"),
        ("منصات أخرى", "Other Platforms"),
        ("خدمة تزويد", "Growth Service"),
        # Customer-facing catalog sections (supplier categories are stored in Arabic).
        ("إعجابات وتفاعلات", "Likes & Reactions"),
        ("متابعين", "Followers"),
        ("متابعون", "Followers"),
        ("مشاهدات", "Views"),
        ("مشاهدة", "Views"),
        ("تعليقات", "Comments"),
        ("مشاركات", "Shares"),
        ("إعجابات", "Likes"),
        ("لايكات", "Likes"),
        ("أعضاء", "Members"),
        ("عضويات", "Members"),
        ("بث مباشر", "Live Streams"),
        ("زيارات الموقع", "Website Visits"),
        ("زيارات", "Visits"),
        ("تحميلات", "Downloads"),
        ("تقييمات", "Reviews"),
        ("حفظ", "Saves"),
        ("إعادة نشر", "Reposts"),
        ("تصويتات", "Votes"),
        ("استماعات", "Plays"),
        ("تشغيلات", "Plays"),
        ("مشاهدات الريلز", "Reels Views"),
        ("مشاهدات الفيديو", "Video Views"),
        ("خدمات متنوعة", "Other Services"),
        ("خدمات أخرى", "Other Services"),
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
        ("🔎 <b>بحث عن خدمة</b>", "🔎 <b>Search Services</b>"),
        ("اكتب اسم الخدمة أو كودها للبحث", "Enter the service name or ID to search"),
        ("أرسل كلمة البحث", "Send your search term"),
        ("لم يتم العثور على نتائج", "No results found"),
        ("اختر المنصة لعرض الخدمات المتاحة", "Choose a platform to view available services"),
        ("اختر القسم لعرض الخدمات", "Choose a category to view services"),
        ("اختر الخدمة لعرض التفاصيل", "Choose a service to view its details"),
        ("لا توجد خدمات متاحة حاليًا", "No services are currently available"),
        ("الخدمة غير متاحة حاليًا", "This service is currently unavailable"),
        ("الكمية المطلوبة", "Requested quantity"),
        ("الكمية خارج الحدود المسموح بها", "The quantity is outside the allowed limits"),
        ("الحد الأدنى للطلب", "Minimum order quantity"),
        ("الحد الأقصى للطلب", "Maximum order quantity"),
        ("الرابط غير صحيح", "The link is invalid"),
        ("الرابط مطلوب", "A link is required"),
        ("المعرف مطلوب", "An ID is required"),
        ("أرسل رابط الخدمة", "Send the service link"),
        ("أرسل الرابط أو اسم المستخدم", "Send the link or username"),
        ("راجع بيانات الطلب قبل التأكيد", "Review your order details before confirming"),
        ("هل تريد تأكيد الطلب؟", "Do you want to confirm this order?"),
        ("تم إرسال طلبك بنجاح", "Your order was submitted successfully"),
        ("تم استلام طلبك", "Your order has been received"),
        ("حالة الطلب", "Order status"),
        ("الطلبات النشطة", "Active orders"),
        ("الطلبات السابقة", "Previous orders"),
        ("تعذر جلب الطلبات", "Could not retrieve orders"),
        ("الرصيد غير كافٍ", "Insufficient balance"),
        ("رصيدك الحالي", "Your current balance"),
        ("المبلغ المطلوب", "Required amount"),
        ("اختر طريقة الشحن", "Choose a top-up method"),
        ("أرسل المبلغ الذي تريد شحنه", "Enter the amount you want to add"),
        ("أرسل صورة التحويل أو بيانات العملية", "Send a transfer screenshot or transaction details"),
        ("تم استلام إثبات الدفع", "Payment proof received"),
        ("سيتم مراجعة طلب الشحن يدويًا", "Your top-up request will be reviewed manually"),
        ("لم يتم تأكيد الدفع بعد", "Payment has not been confirmed yet"),
        ("تمت إضافة الرصيد إلى محفظتك", "Funds have been added to your wallet"),
        ("تعذر تسجيل عملية الدفع", "Could not register the payment"),
        ("تواصل مع الدعم إذا كنت بحاجة إلى مساعدة", "Contact support if you need assistance"),
        ("وصف الخدمة", "Service description"),
        ("ملاحظات الخدمة", "Service notes"),
        ("وقت البدء", "Start time"),
        ("سرعة التنفيذ", "Delivery speed"),
        ("لا يوجد تعويض", "No refill"),
        ("نسبة النقص", "Drop rate"),
        ("جودة الخدمة", "Service quality"),
        ("الموقع الجغرافي", "Location"),
        ("عالمي", "Worldwide"),
        ("الرجاء المحاولة مرة أخرى", "Please try again"),
        ("حاول مرة أخرى لاحقًا", "Please try again later"),
        ("حدث خطأ أثناء تنفيذ العملية", "An error occurred while processing the operation"),
        ("تم تحديث البيانات بنجاح", "Data updated successfully"),
        ("تم حفظ التغييرات بنجاح", "Changes saved successfully"),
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
        ("وسائل Vodafone Cash وEtisalat Cash متاحة للحسابات المصرية بعد التحقق من الدولة. افتح إعداد الدولة أولًا؛ لن نعرض وسائل دفع محلية لحساب غير موثّق.", "Vodafone Cash and Etisalat Cash are available to verified Egyptian accounts only. Verify your country first; local payment methods will not be shown for unverified accounts."),
        ("💱 <b>عملة حسابك</b>", "💱 <b>Your Account Currency</b>"),
        ("الدولة المثبتة:", "Verified country:"),
        ("عملة المحفظة:", "Wallet currency:"),
        ("🔒 العملة مرتبطة بدولة الحساب ولا يمكن تغييرها يدويًا.", "🔒 Your currency is linked to your account country and cannot be changed manually."),
        ("💱 <b>تحديد عملة الحساب</b>", "💱 <b>Set Account Currency</b>"),
        ("لم يتم التحقق من دولة حسابك بعد. اضغط الزر لتحديد الدولة تلقائيًا من اتصالك وتثبيت عملة المحفظة.", "Your account country has not been verified yet. Tap the button to detect your country and set your wallet currency automatically."),
        ("🌍 تحديد الدولة تلقائيًا", "🌍 Detect Country Automatically"),
        ("🟡 <b>شحن عبر Binance</b>", "🟡 <b>Top Up with Binance</b>"),
        ("Binance متاح للجميع، لكن يجب التحقق من دولة الحساب أولًا لتحديد عملة المحفظة الصحيحة.", "Binance is available worldwide, but verify your account country first to set the correct wallet currency."),
        ("عملة محفظتك:", "Wallet currency:"),
        ("أرسلت لك صورة QR الخاصة بالدفع بالأسفل. امسحها من تطبيق Binance وتأكد من ظهور الحساب HAMED_ANANY قبل التحويل.", "The Binance payment QR code is attached below. Scan it in the Binance app and make sure the account HAMED_ANANY is displayed before transferring."),
        ("ابعت مبلغ الإيداع بعملة", "Enter the deposit amount in"),
        ("بعد مراجعة تفاصيل الدفع داخل التطبيق.", "after reviewing the payment details in the app."),
        ("حول على الرقم ده:", "Transfer to this number:"),
        ("اكتب مبلغ التحويل بالجنيه المصري (EGP) بـ", "Enter the transfer amount in Egyptian pounds (EGP) using"),
        ("🔎 ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث.", "🔎 Send the service name in Arabic or English, or enter its service ID to search."),
        ("👋 أهلاً بيك في TopReach", "👋 Welcome to TopReach"),
        ("❌ اكتب مبلغًا صحيحًا أكبر من صفر.", "❌ Enter a valid amount greater than zero."),
        ("❌ Binance UID غير صالح. ابعت أرقامًا فقط (من 5 إلى 20 رقمًا).", "❌ Invalid Binance UID. Enter 5 to 20 digits only."),
        ("بعد التحويل ابعت صورة إيصال Binance أو اكتب إثبات العملية هنا. الإدارة هتراجع الإثبات وتوافق أو ترفض يدويًا.", "After transferring, send a Binance receipt screenshot or enter the transaction proof here. The team will review it and approve or reject it manually."),
        ("تم إرسال الإثبات للمراجعة اليدوية، ولن يضاف الرصيد قبل موافقة الإدارة.", "Your proof has been submitted for manual review. Funds will not be added until an administrator approves it."),
        ("المبلغ المحجوز:", "Amount held:"),
        ("المتاح:", "Available:"),
        ("المطلوب:", "Required:"),
        ("عدد الخدمات:", "Services:"),
        ("الصفحة:", "Page:"),
        ("عدد النتائج:", "Results:"),
        ("خدمة غير موجودة", "Service not found"),
        ("تم استلام طلبك بالفعل", "Your order has already been received"),
        ("لم يتم خصم الرصيد مرة أخرى.", "No additional funds were deducted."),
        ("تم إلغاء طلبك", "Your order has been cancelled"),
        ("وإرجاع", "and"),
        ("إلى رصيدك.", "to your balance."),
        ("جاري تجهيز طلبك.", "Your order is being prepared."),
        ("تم استلام طلبك بنجاح، وجارٍ تجهيز طلبك.", "Your order has been received successfully and is being prepared."),
        ("رصيدك مش كافي.", "You have insufficient balance."),
        ("تعذر فتح الخدمة.", "Could not open the service."),
        ("تعذر فتح صفحة الخدمات.", "Could not open the services page."),
        ("تعذر فتح صفحة الأقسام.", "Could not open the categories page."),
        ("القسم ده مخفي.", "This category is hidden."),
        ("مفيش أقسام في المنصة دي.", "No categories are available for this platform."),
        ("الخدمة مش موجودة أو لم تعد تدعم التعليقات المخصصة.", "This service is unavailable or no longer supports custom comments."),
        ("الخدمة مش موجودة.", "This service is unavailable."),
        ("الطلب انتهى.", "This order session has expired."),
        ("ابعت التعليقات المطلوبة، كل تعليق في سطر منفصل.", "Send the requested comments, one comment per line."),
        ("عدد سطور التعليقات هو عدد التعليقات المطلوب تنفيذها.", "The number of comment lines determines the number of comments to submit."),
        ("اكتب الكمية", "Enter the quantity"),
        ("عدد التعليقات الحالي:", "Current comment count:"),
        ("تأكيد طلب التعليقات", "Confirm Comment Order"),
        ("تأكيد الطلب", "Confirm Order"),
        ("ابعت رابطًا يبدأ بـ https://", "Send a link starting with https://"),
        ("ابعت المعرف أو اسم المستخدم فقط، بدون رابط أو مسافات.", "Send only the ID or username, without a link or spaces."),
        ("❌ البيانات لا يمكن أن تكون فارغة.", "❌ This field cannot be empty."),
        ("❌ اكتب تعليقًا واحدًا على الأقل، كل تعليق في سطر منفصل.", "❌ Enter at least one comment, with each comment on a separate line."),
        ("❌ اكتب رقم صحيح للكمية", "❌ Enter a valid quantity."),
        ("❌ الكمية لازم تكون من", "❌ Quantity must be between"),
        ("تمام.", "All set."),
        ("المنصة دي موجودة اصلا.", "This platform already exists."),
        ("ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث.", "Send a service name in Arabic or English, or enter its service ID to search."),
        ("استخدم القائمة بالأسفل.", "Use the menu below."),
        ("حصلت مشكلة أثناء تنفيذ الطلب. حاول مرة تانية.", "Something went wrong while processing your request. Please try again."),
        ("تعذر فتح القائمة بسبب خطأ مؤقت. حاول مرة تانية.", "The menu could not be opened due to a temporary error. Please try again."),
        ("وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع", "You have reached the daily free AI support limit (10 messages). Try again tomorrow or contact"),
        ("تعذر إرسال صورة QR المطابقة لإعدادات Binance. تم إيقاف طلب الشحن؛ لم يتم تسجيل أي عملية. راجع إعدادات UID وصورة QR.", "The Binance QR code does not match the configured UID. The top-up was stopped and no transaction was registered. Check the UID and QR settings."),
        ("تم إنهاء محادثة الدعم الذكي. لو احتجت مساعدة تقدر تفتح الدعم مرة أخرى.", "The AI support conversation has ended. You can open Support again whenever you need help."),
        ("الدعم الفني", "Technical Support"),
        ("🌍 لازم نتحقق من دولة حسابك الأول قبل عرض الخدمات أو الرصيد أو استخدام API، علشان نحدد العملة الصحيحة.", "🌍 Please verify your account country first so we can set the correct currency before showing services, balance, or API access."),
        ("🌍 لازم نتحقق من دولة حسابك الأول علشان نحدد عملة المحفظة والسعر الصحيح.", "🌍 Please verify your account country first to set your wallet currency and correct prices."),
        ("🌍 تحقق من دولة الحساب", "🌍 Verify account country"),
        ("ℹ️ وسائل الدفع المحلية للمصريين فقط", "ℹ️ Local payment methods are available to Egyptian users only"),
        ("اختار وسيلة الشحن:", "Choose a top-up method:"),
        ("🛒 <b>المتجر فاضي</b>", "🛒 <b>The store is empty</b>"),
        ("🚀 <b>خدمات التزويد - اختر المنصة:</b>", "🚀 <b>Services - Choose a platform:</b>"),
        ("🏠 <b>القائمة - اختر المنصة:</b>", "🏠 <b>Menu - Choose a platform:</b>"),
        ("🔎 ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث.", "🔎 Send a service name in Arabic or English, or enter the service ID to search."),
        ("💱 العملة:", "💱 Currency:"),
        ("تقدر تشتري بيه أي خدمة من خدمات التزويد", "You can use your balance to purchase any available service."),
        ("⏳ <b>طلبات معلقة:</b>", "⏳ <b>Pending orders:</b>"),
        ("(محجوز)", "(Held)"),
        ("📦 مفيش طلبات.", "📦 You have no orders yet."),
        ("✅ <b>طلبات مكتملة:</b>", "✅ <b>Completed orders:</b>"),
        ("🌐 <b>تابع TopReach على منصاتنا الرسمية:</b>", "🌐 <b>Follow TopReach on our official channels:</b>"),
        ("اختر المنصة لفتح صفحتنا الرسمية.", "Choose a platform to visit our official page."),
        ("✈️ قناة Telegram الرسمية", "✈️ Official Telegram Channel"),
        ("📘 صفحة Facebook الرسمية", "📘 Official Facebook Page"),
        ("🤖 <b>أهلًا بيك في دعم TopReach الذكي</b>", "🤖 <b>Welcome to TopReach AI Support</b>"),
        ("اكتب سؤالك أو المشكلة اللي بتواجهك، وهحاول أساعدك.", "Describe your question or issue and I will do my best to help."),
        ("لو احتجت تدخل بشري تقدر تتواصل مع", "If you need human assistance, contact"),
        ("لإنهاء المحادثة اضغط الزر بالأسفل أو اكتب /start.", "To end this conversation, tap the button below or type /start."),
        ("⏹ إنهاء المحادثة", "⏹ End Conversation"),
        ("وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع", "You have reached the daily free AI support limit (10 messages). Try again tomorrow or contact"),
        ("⚠️ خدمة الدعم الذكي غير مهيأة حاليًا. تقدر تتواصل مع الدعم البشري:", "⚠️ AI support is not configured right now. You can contact human support:"),
        ("⚠️ مش قادر أوصل لخدمة الدعم الذكي حاليًا. حاول بعد قليل أو تواصل مع", "⚠️ AI support is temporarily unavailable. Please try again later or contact"),
        ("⚠️ حصلت مشكلة أثناء تجهيز الرد. تقدر تتواصل مع", "⚠️ An error occurred while preparing the reply. You can contact"),
        ("وصلت للحد المجاني اليومي للدعم الذكي", "You have reached the daily free AI support limit"),
        ("🌍 <b>التحقق من دولة الحساب</b>", "🌍 <b>Account country verification</b>"),
        ("اضغط الزر لفتح صفحة التحقق الآمنة.", "Tap the button to open the secure verification page."),
        ("فتح التحقق", "Open Verification"),
        ("⬅ رجوع", "⬅ Back"),
        ("⬅ القائمة الرئيسية", "⬅ Main Menu"),
        ("⬅ المنصات", "⬅ Platforms"),
        ("⬅ الأقسام", "⬅ Categories"),
        ("مفيش أقسام في المنصة دي.", "No categories are available for this platform."),
        ("القسم غير موجود أو لم تعد به خدمات متاحة.", "This category does not exist or no longer has available services."),
        ("تعذر فتح صفحة الأقسام.", "Could not open the categories page."),
        ("تعذر فتح صفحة الخدمات.", "Could not open the services page."),
        ("تعذر فتح الخدمة.", "Could not open the service."),
        ("القسم ده مخفي.", "This category is hidden."),
        ("الخدمة لم تعد متاحة.", "This service is no longer available."),
        ("الخدمة مش موجودة.", "This service is not available."),
        ("الطلب انتهى.", "This order session has expired."),
        ("رصيدك مش كافي.", "You have insufficient balance."),
        ("المتاح:", "Available:"),
        ("المطلوب:", "Required:"),
        ("لم يتم إنشاء الطلب أو حجز الرصيد. قاعدة البيانات رفضت العملية لحماية رصيدك. حاول مرة أخرى.", "The order was not created and no funds were held. The database rejected the operation to protect your balance. Please try again."),
        ("تم استلام طلبك بالفعل، ولم يتم خصم الرصيد مرة أخرى.", "Your order has already been received. No additional funds were deducted."),
        ("تم استلام طلبك", "Your order has been received"),
        ("وجارٍ تجهيز طلبك.", "and is being prepared."),
        ("المبلغ المحجوز:", "Amount held:"),
        ("قيد التنفيذ الآن.", "is now processing."),
        ("تعذر تأكيد بدء التنفيذ حاليًا. طلبك قيد المراجعة، ورصيدك ما زال محجوزًا لحين تحديث الحالة.", "We could not confirm processing yet. Your order is under review and the funds remain held until its status is updated."),
        ("اتلغى الطلب.", "The order was cancelled."),
        ("اكتب سؤالك علشان أقدر أساعدك.", "Please enter your question so I can help."),
        ("وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع", "You have reached the daily free AI support limit (10 messages). Try again tomorrow or contact"),
        ("حصلت مشكلة أثناء تنفيذ الطلب. حاول مرة تانية.", "Something went wrong while processing your request. Please try again."),
        ("تعذر فتح القائمة بسبب خطأ مؤقت. حاول مرة تانية.", "The menu could not be opened due to a temporary error. Please try again."),
        ("استخدم القائمة بالأسفل.", "Use the menu below."),
        ("المبلغ:", "Amount:"),
        ("بعد التحويل ابعت صورة إيصال Binance أو اكتب إثبات العملية هنا. الإدارة هتراجع الإثبات وتوافق أو ترفض يدويًا.", "After transferring, send a Binance receipt screenshot or enter the transaction proof here. The team will review it and approve or reject it manually."),
        ("تم إرسال الإثبات للمراجعة اليدوية، ولن يضاف الرصيد قبل موافقة الإدارة.", "Your proof has been submitted for manual review. Funds will not be added until an administrator approves it."),
        ("طلب الشحن مسجل بالفعل.", "Your top-up request has already been registered."),
        ("الإثبات مسجل بالفعل أو تعذر تسجيل الطلب. لم يتم إنشاء طلب مكرر.", "This proof has already been submitted or the request could not be registered. No duplicate request was created."),
        ("الإثبات قصير أو طويل جدًا. ابعت صورة التحويل أو إثباتًا مكتوبًا من 5 إلى 300 حرف.", "The proof is too short or too long. Send a transfer screenshot or written proof between 5 and 300 characters."),
        ("تحقق الدولة غير صالح أو انتهت صلاحيته. أعد التحقق قبل الشحن.", "Your country verification is invalid or expired. Please verify again before adding funds."),
        ("تحقق الدولة غير صالح. أعد التحقق قبل الشحن.", "Your country verification is invalid. Please verify again before adding funds."),
        ("تعذر إرسال صورة QR الآن. لم يتم بدء التحويل؛ حاول مرة أخرى لاحقًا.", "The QR image could not be sent. No transfer was started. Please try again later."),
        ("حول على الرقم ده:", "Transfer to this number:"),
        ("اكتب مبلغ التحويل بالجنيه المصري (EGP) بـ", "Enter the transfer amount in Egyptian pounds (EGP) using"),
        ("الطلب انتهى.", "This order session has expired."),
        ("البيانات لا يمكن أن تكون فارغة.", "The input cannot be empty."),
        ("الرابط غير صحيح. ابعت رابطًا يبدأ بـ https://", "The link is invalid. Send a link starting with https://"),
        ("ابعت المعرف أو اسم المستخدم فقط، بدون رابط أو مسافات.", "Send only the ID or username, without a link or spaces."),
        ("ابعت التعليقات المطلوبة، كل تعليق في سطر منفصل.", "Send the requested comments, one comment per line."),
        ("عدد سطور التعليقات هو عدد التعليقات المطلوب تنفيذها.", "The number of comment lines determines how many comments will be submitted."),
        ("تمام.", "All set."),
        ("اكتب الكمية", "Enter the quantity"),
        ("عدد التعليقات لازم يكون من", "The number of comments must be between"),
        ("عدد التعليقات الحالي:", "Current comment count:"),
        ("تأكيد طلب التعليقات", "Confirm Comment Order"),
        ("تأكيد الطلب", "Confirm Order"),
        ("الرابط:", "Link:"),
        ("الكمية:", "Quantity:"),
        ("الإجمالي:", "Total:"),
        ("تأكيد", "Confirm"),
        ("إلغاء", "Cancel"),
        ("اكتب رقم صحيح للكمية", "Enter a valid quantity."),
        ("الكمية لازم تكون من", "Quantity must be between"),
        ("المعرف", "ID"),
        ("ابعت مبلغ أكبر من صفر", "Enter an amount greater than zero"),
        ("اكتب مبلغًا صحيحًا أكبر من صفر.", "Enter a valid amount greater than zero."),
        ("طلب الشحن", "Top-up request"),
        ("تم استلام بيانات عملية الدفع بنجاح!", "Your payment details have been received successfully!"),
        ("جاري مراجعة التحويل والتأكد من استلام المبلغ.", "Your transfer is being reviewed and receipt of funds is being verified."),
        ("سيتم تنفيذ طلبك بعد تأكيد الدفع من فريق TopReach.", "Your request will be processed after TopReach confirms the payment."),
        ("شكراً لثقتك بنا", "Thank you for choosing TopReach"),
        ("لأي استفسار، تواصل مع", "For any questions, contact"),
        ("أرسل", "Send"),
        ("ابعت", "Send"),
        ("اكتب", "Enter"),
        ("الصفحة:", "Page:"),
        ("عدد الخدمات:", "Services:"),
        ("عدد النتائج:", "Results:"),
        ("السابق", "Previous"),
        ("التالي", "Next"),
        ("منصة أخرى", "Other Platforms"),
        ("منصات أخرى", "Other Platforms"),
        ("خدمات متنوعة", "Other Services"),
        ("متابعين", "Followers"),
        ("مشاهدات", "Views"),
        ("لايكات", "Likes"),
        ("إعجابات", "Likes"),
        ("تعليقات", "Comments"),
        ("مشاركات", "Shares"),
        ("أعضاء", "Members"),
        ("بث مباشر", "Live Streaming"),
        ("مشاهدات الريلز", "Reels Views"),
        ("خدمات أخرى", "Other Services"),
        ("قيد الانتظار", "Pending"),
        ("قيد التنفيذ", "Processing"),
        ("مكتملة", "Completed"),
        ("ملغاة", "Cancelled"),
        ("مرفوضة", "Rejected"),
        ("مسترد", "Refunded"),
        ("غير متاح", "Unavailable"),
        ("غير محدد", "Not specified"),
        ("مفيش", "No"),
        ("مش موجود", "Not found"),
        ("مش متاح", "Unavailable"),
        ("حاول مرة تانية", "Please try again"),
        ("حاول لاحقًا", "Please try again later"),
        ("إدارة الشحن", "Top-up management"),
        ("إدارة الطلبات", "Order management"),
        ("إدارة المنتجات", "Product management"),
        ("إدارة المنصات", "Platform management"),
        ("لوحة الأدمن", "Admin panel"),
        ("لوحة الإدارة", "Admin panel"),
        ("المورد", "Supplier"),
        ("إعدادات المورد", "Supplier settings"),
        ("جاري", "Processing"),
        ("تم بنجاح", "Successfully completed"),
        ("تم حفظ", "Saved"),
        ("تم تحديث", "Updated"),
        ("تم استلام", "Received"),
        ("تم إلغاء", "Cancelled"),
        ("تم حذف", "Deleted"),
        ("خطأ", "Error"),
        ("الطلب غير موجود", "Order not found"),
        ("المنصة دي موجودة اصلا.", "This platform already exists."),
        ("الخدمة مش موجودة أو لم تعد تدعم التعليقات المخصصة.", "This service is unavailable or no longer supports custom comments."),
        ("الخدمة غير موجودة.", "Service not found."),
        ("المفتاح هيتخزن في قاعدة بيانات البوت، ومش هيظهر في الرسائل بعد الحفظ.", "The key will be stored in the bot database and will not be displayed in messages after saving."),
        ("سعر التحويل غير منطقي. اكتب قيمة أكبر من صفر.", "The exchange rate is invalid. Enter a value greater than zero."),
        ("التكلفة لا يمكن أن تكون سالبة.", "Cost cannot be negative."),
        ("اكتب رقم صحيح.", "Enter a valid number."),
        ("اكتب رقم أكبر من صفر", "Enter a number greater than zero"),
        ("العملية مسجلة بالفعل", "This transaction is already registered"),
        ("تعذر تسجيل", "Could not register"),
        ("تم حفظ التغييرات بنجاح", "Changes saved successfully"),
        ("تم إنهاء محادثة الدعم الذكي. لو احتجت مساعدة تقدر تفتح الدعم مرة أخرى.", "The AI support conversation has ended. You can open Support again whenever you need help."),
        ("تواصل معنا", "Contact us"),
        ("لحظة واحدة وجرب تاني", "One moment, please try again."),
        ("أكد الدولة مرة واحدة للمتابعة", "Confirm your country once to continue."),
        ("تأكيد الدولة والمتابعة", "Confirm country and continue"),
        ("فتح التحقق", "Open verification"),
        ("فتح طلبات الشحن", "Open top-up requests"),
        ("غير مسموح. إدارة الشحن متاحة للمشرفين المصرح لهم فقط.", "Not allowed. Top-up management is restricted to authorized moderators."),
        ("غير مسموح. إدارة الطلبات متاحة للمشرفين المصرح لهم فقط.", "Not allowed. Order management is restricted to authorized moderators."),
        ("صفحة تحديد الدولة غير متاحة حاليًا. حاول لاحقًا.", "The country selection page is currently unavailable. Please try again later."),
        ("جاري فتح صفحة تحديد الدولة...", "Opening the country selection page..."),
        ("التحقق التلقائي لم يُفعّل بعد. يلزم ضبط رابط Mini App الآمن في إعدادات النشر.", "Automatic verification is not enabled yet. Configure the secure Mini App URL in deployment settings."),
        ("التحقق من دولة الحساب", "Account country verification"),
        ("افتح التحقق الآمن مرة واحدة لتحديد دولة حسابك وعملة المحفظة تلقائيًا.", "Complete secure verification once to automatically set your account country and wallet currency."),
        ("تم إنهاء محادثة الدعم الذكي. لو احتجت مساعدة تقدر تفتح الدعم مرة أخرى.", "The AI support conversation has ended. You can open Support again whenever you need help."),
        ("الخاصية دي متاحة للأدمن الرئيسي فقط.", "This feature is available to the primary administrator only."),
        ("فيه حملة إرسال قائمة بالفعل. كمّلها أو أوقفها أولاً.", "A broadcast campaign is already active. Resume it or stop it first."),
        ("رسالة جماعية", "Broadcast message"),
        ("ابعت نص الرسالة اللي عايز توصل لكل مستخدمي البوت. تقدر تضيف إيموجي وروابط.", "Send the message you want delivered to all bot users. You can include emojis and links."),
        ("مفيش رسالة جاهزة للإرسال. ابدأ من جديد من لوحة الأدمن.", "There is no message ready to send. Start again from the admin panel."),
        ("مفيش مستخدمين مسجلين في البوت.", "There are no registered bot users."),
        ("مفيش حملة إرسال متوقفة أو معلقة.", "There is no paused or pending broadcast campaign."),
        ("تم إيقاف الحملة.", "The campaign has been stopped."),
        ("تم إرسالها إلى:", "Sent to:"),
        ("لم يتم إرسالها إلى:", "Not sent to:"),
        ("تم إلغاء الرسالة الجماعية قبل إرسالها.", "The broadcast was canceled before sending."),
        ("إعدادات الدفع متاحة للأدمن الرئيسي فقط.", "Payment settings are available to the primary administrator only."),
        ("إعدادات وسائل الدفع", "Payment method settings"),
        ("Binance UID الحالي:", "Current Binance UID:"),
        ("غير محدد", "Not set"),
        ("معرّف الاستقبال محفوظ في إعدادات الدفع ويمكن تغييره لاحقًا. اعتماد أي شحن سيظل يدويًا بعد التحقق من وصول الأموال.", "The receiving ID is saved in payment settings and can be changed later. All top-ups will continue to require manual approval after funds are verified."),
        ("تغيير Binance UID", "Change Binance UID"),
        ("ابعت Binance UID الجديد (أرقام فقط). تنبيه: صورة QR الحالية مرتبطة بالـ UID 443417596؛ تغيير UID سيوقف إرسال QR إلى أن تُحدّث الصورة المطابقة.", "Send the new Binance UID (numbers only). Note: the current QR image is linked to UID 443417596. Changing the UID will stop QR delivery until the matching image is updated."),
        ("العملة لا يمكن تغييرها يدويًا. سيتم تحديدها تلقائيًا حسب دولة الحساب بعد التحقق من الموقع.", "Currency cannot be changed manually. It is set automatically based on your account country after location verification."),
        ("تم تغيير اللغة إلى العربية.", "Language changed to Arabic."),
        ("إعدادات المورد متاحة لمالك البوت فقط.", "Supplier settings are available to the bot owner only."),
        ("انت مش أدمن.", "You are not an administrator."),
        ("ما عندكش صلاحية الطلبات.", "You do not have permission to manage orders."),
        ("ما عندكش صلاحية الشحن.", "You do not have permission to manage top-ups."),
        ("ما عندكش صلاحية المنتجات.", "You do not have permission to manage services."),
        ("ما عندكش صلاحية المنصات.", "You do not have permission to manage platforms."),
        ("ما عندكش صلاحية المستخدمين.", "You do not have permission to manage users."),
        ("ما عندكش صلاحية البحث.", "You do not have permission to search."),
        ("الاستعادة متاحة للأدمن الرئيسي فقط.", "Database restore is available to the primary administrator only."),
        ("استعادة نسخة قاعدة البيانات", "Restore database backup"),
        ("ابعت ملف النسخة الاحتياطية الأصلي بصيغة JSON هنا في المحادثة.", "Send the original JSON backup file in this chat."),
        ("سيتم فحص الملف أولًا، ولن تتغير أي بيانات قبل تأكيدك.", "The file will be validated first. No data will change until you confirm."),
        ("تم إلغاء الاستعادة. قاعدة البيانات الحالية لم تتغير.", "Restore canceled. The current database has not been changed."),
        ("النسخ الاحتياطي متاح للأدمن الرئيسي فقط.", "Backups are available to the primary administrator only."),
        ("اتصال قاعدة البيانات غير متاح حاليًا. لم يتم إنشاء نسخة احتياطية.", "The database connection is currently unavailable. No backup was created."),
        ("عدد مفاتيح البيانات:", "Data keys:"),
        ("حجم الملف:", "File size:"),
        ("يحتوي الملف على بيانات تشغيل حساسة، فاحتفظ به في مكان خاص ولا ترسله لأي شخص.", "This file contains sensitive operational data. Keep it private and do not share it."),
        ("تعذر إنشاء النسخة الاحتياطية أو إرسالها. لم يتم تغيير أي بيانات. راجع سجلات Vercel.", "Could not create or send the backup. No data was changed. Check the Vercel logs."),
        ("مستخدمو API", "API users"),
        ("اضغط على المستخدم لتفعيل أو إيقاف مفتاحه.", "Select a user to enable or disable their API key."),
        ("المستخدم لم ينشئ مفتاح API بعد.", "The user has not created an API key yet."),
        ("تم تفعيل", "Enabled"),
        ("تم إيقاف", "Disabled"),
        ("لديك مفتاح API بالفعل. لتغييره يجب تأكيد إلغاء المفتاح الحالي أولًا.", "You already have an API key. To change it, first confirm revoking the current key."),
        ("المفتاح القديم غير قابل للاسترجاع لأنه أُنشئ قبل تحديث النظام. يمكنك إنشاء مفتاح بديل؛ المفتاح القديم سيتوقف بعد التأكيد.", "The old key cannot be recovered because it was created before the system update. You can create a replacement; the old key will stop working after confirmation."),
        ("تأكيد تغيير مفتاح API", "Confirm API key rotation"),
        ("سيتم إلغاء المفتاح الحالي فورًا، وأي موقع يستخدمه سيفقد الاتصال حتى تضع المفتاح الجديد. هل تريد المتابعة؟", "The current key will be revoked immediately. Any website using it will lose access until you install the new key. Continue?"),
        ("نعم، غيّر المفتاح", "Yes, change the key"),
        ("لا، احتفظ بالمفتاح الحالي", "No, keep the current key"),
        ("تم إيقاف API لحسابك من الإدارة. تواصل مع الدعم لإعادة تفعيله.", "API access has been disabled by an administrator. Contact Support to have it re-enabled."),
        ("تم حفظ مفتاح API في حسابك. يمكنك الرجوع للقسم في أي وقت لعرضه أو نسخه.", "Your API key has been saved. Return to this section at any time to view or copy it."),
        ("وسائل الدفع المحلية للمصريين فقط", "Local payment methods are available to Egyptian users only"),
        ("المتجر فاضي", "The store is empty"),
        ("العملة:", "Currency:"),
        ("تقدر تشتري بيه أي خدمة من خدمات التزويد", "You can use your balance to purchase any available service."),
        ("المشرفين:", "Moderators:"),
        ("الأدمن فقط يقدر يضيف ويحذف مشرفين.", "Only the administrator can add or remove moderators."),
        ("ابعت ID المشرف الجديد:", "Send the new moderator's Telegram ID:"),
        ("جيبه من @userinfobot", "You can get it from @userinfobot"),
        ("المشرف مش موجود.", "Moderator not found."),
        ("الصلاحيات:", "Permissions:"),
        ("حذف المشرف", "Remove moderator"),
        ("اختار صلاحيات المشرف", "Choose moderator permissions for"),
        ("دوس على الصلاحية عشان تفعلها أو تلغيها، وبعدين دوس حفظ.", "Tap a permission to enable or disable it, then tap Save."),
        ("حصلت مشكلة، ابدأ من جديد.", "Something went wrong. Please start again."),
        ("تم مسح بيانات المتجر فقط. أرصدة العملاء وسجل الطلبات والشحنات محفوظة.", "Only the store data was cleared. Customer balances, orders, and top-ups were preserved."),
        ("إدارة المنصات", "Platform management"),
        ("إدارة المنتجات - اختر المنصة:", "Service management - choose a platform:"),
        ("اختر الخدمة لعرض تفاصيلها وإعداداتها", "Choose a service to view its details and settings"),
        ("القسم لم يعد موجودًا. افتح المنصة من جديد.", "This category no longer exists. Reopen the platform."),
        ("رجوع للمنصة", "Back to platform"),
        ("الخدمة مش موجودة.", "Service not found."),
        ("تكلفة المورد لكل 1000:", "Supplier cost per 1,000:"),
        ("بيانات الطلب:", "Order input:"),
        ("معرف / اسم مستخدم", "ID / Username"),
        ("رابط", "Link"),
        ("الحالة:", "Status:"),
        ("تم تغيير بيانات الطلب إلى:", "Order input changed to:"),
        ("تم إخفاء", "Hidden"),
        ("تم إظهار", "Shown"),
        ("تم حذف", "Deleted"),
        ("ابعت السعر الجديد لكل 1000:", "Send the new price per 1,000:"),
        ("ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو غير محددة):", "Send the supplier cost per 1,000 in EGP (enter 0 if unknown):"),
        ("ابعت وصف الإدارة الذي تريد عرضه للعملاء (حد أقصى 500 حرف).", "Send the admin description to display to customers (maximum 500 characters)."),
        ("لمسح وصف الإدارة والعودة لوصف المورد/النص البديل، ابعت علامة - فقط:", "To clear the admin description and return to the supplier description or fallback, send a single hyphen (-):"),
        ("مفيش طلبات مسجلة.", "No orders have been recorded."),
        ("إدارة الطلبات", "Order management"),
        ("اختر الحالة لعرض طلباتها:", "Choose a status to view its orders:"),
        ("حالة غير معروفة.", "Unknown status."),
        ("عدد الطلبات:", "Number of orders:"),
        ("اختر طلبًا لعرض تفاصيله:", "Choose an order to view its details:"),
        ("الطلب غير موجود.", "Order not found."),
        ("تم إرسال الطلب للمورد / قيد التنفيذ", "Submitted to supplier / processing"),
        ("إلغاء + رد الرصيد", "Cancel + refund balance"),
        ("تأكيد بدء التنفيذ", "Confirm processing start"),
        ("استعلام حالة الطلب من المورد", "Check order status with supplier"),
        ("رد رصيد العميل بعد إلغاء المورد", "Refund customer after supplier cancellation"),
        ("اكتمل التنفيذ وتسجيل التكلفة", "Mark completed and record cost"),
        ("نتيجة إرسال الطلب للمورد غير مؤكدة. راجع لوحة SMMKK قبل تغيير الحالة أو رد الرصيد؛ المبلغ سيظل محجوزًا.", "Supplier submission is unconfirmed. Check the SMMKK panel before changing the status or issuing a refund; funds will remain on hold."),
        ("تعذر تحديث حالة الطلب بسبب مشكلة في قاعدة البيانات. لم يتم تأكيد التغيير.", "Could not update the order status due to a database error. The change was not confirmed."),
        ("لا يمكن تأكيد التنفيذ قبل التأكد من تسجيل الطلب لدى المورد.", "Processing cannot be confirmed until the supplier confirms that the order was registered."),
        ("لا يمكن تغيير حالة الطلب؛ ربما تمت معالجته بالفعل.", "The order status cannot be changed; it may already have been processed."),
        ("الطلب غير موجود أو لم يعد متاحًا.", "Order not found or no longer available."),
        ("تعذر تحديث حالة الطلب.", "Could not update the order status."),
        ("طلبك", "Your order"),
        ("قيد التنفيذ الآن.", "is now processing."),
        ("تم تحديث الطلب إلى قيد التنفيذ.", "Order status updated to processing."),
        ("لا يوجد طلب API قيد التنفيذ برقم مورد صالح.", "There is no processing API order with a valid supplier order ID."),
        ("هذا الطلب تابع للمورد السابق. لن نرسل رقمه إلى SMMKK؛ راجع الطلب من لوحة المورد القديم.", "This order belongs to the previous supplier. Its ID will not be sent to SMMKK; check it in the previous supplier's panel."),
        ("تعذر حفظ حالة المورد في قاعدة البيانات. لم يتم تغيير التسوية المالية.", "Could not save the supplier status to the database. No wallet settlement was changed."),
        ("المورد أكد اكتمال الطلب، لكن لم يرسل تكلفة فعلية ولا توجد تكلفة تقديرية محفوظة. ابعت التكلفة الفعلية بالجنيه لتسوية الطلب بأمان.", "The supplier marked the order complete but provided no actual cost, and no estimated cost is saved. Send the actual cost in EGP to settle the order safely."),
        ("المورد أفاد باكتمال التنفيذ، لكن تسوية المحفظة لم تتم. الطلب لم يُغلق ماليًا؛ راجع السجل قبل أي إجراء.", "The supplier reported completion, but wallet settlement failed. The order is not financially closed; review the ledger before taking action."),
        ("جارٍ مراجعة الكمية المنفذة وتسوية الرصيد المتبقي.", "The delivered quantity and remaining balance are being reviewed."),
        ("إعادة الاستعلام", "Refresh status"),
        ("الطلب ليس قيد التنفيذ.", "The order is not processing."),
        ("ابعت رقم الطلب الذي أعطاه لك المورد للطلب", "Send the supplier's order ID for order"),
        ("ابعت التكلفة الفعلية التي دفعتها للمورد للطلب", "Send the actual amount paid to the supplier for order"),
        ("اكتب 0 إذا لم تدفع تكلفة.", "Enter 0 if you did not pay a cost."),
        ("الطلب غير قابل للاسترداد أو تمت معالجته.", "This order cannot be refunded or has already been processed."),
        ("لا يمكن رد الرصيد الآن؛ نتيجة الإرسال للمورد غير مؤكدة وقد يكون الطلب وصل بالفعل. راجع سجل SMMKK أولًا وسجّل نتيجة مؤكدة قبل أي استرداد.", "A refund cannot be issued yet because supplier submission is unconfirmed and the order may have been received. Check SMMKK and confirm the outcome before refunding."),
        ("لا يمكن رد رصيد العميل الآن: طلب المورد ما زال قائمًا، والتوثيق الذي أرسلته لا يحتوي على عملية إلغاء للطلب. استعلم عن الحالة أولًا أو راجع المورد يدويًا.", "The customer cannot be refunded yet: the supplier order is still active, and the evidence provided does not show a cancellation. Check the status or contact the supplier first."),
        ("لم يتم الاسترداد. العملية لم تُنفذ لحماية الرصيد", "No refund was issued. The operation was blocked to protect the balance"),
        ("تم الإلغاء وإرجاع الرصيد.", "Order canceled and balance refunded."),
        ("ابعت API Key الخاص بـ SMMKK هنا.", "Send your SMMKK API key here."),
        ("المفتاح هيتخزن في قاعدة بيانات البوت، ومش هيظهر في الرسائل بعد الحفظ.", "The key will be stored in the bot database and will not be shown in messages after saving."),
        ("ابعت سعر تحويل 1 دولار أمريكي إلى الجنيه المصري.", "Send the USD-to-EGP exchange rate."),
        ("سيتم إيقاف التحديث التلقائي والاعتماد على السعر الذي تدخله.", "Automatic updates will be disabled and the rate you enter will be used."),
        ("تم تفعيل تحديث سعر الدولار تلقائيًا.", "Automatic USD exchange-rate updates enabled."),
        ("لم ينجح جلب السعر الآن:", "Could not retrieve the rate right now:"),
        ("سيتم الاحتفاظ بآخر سعر محفوظ والمحاولة مرة أخرى عند فتح الإعدادات.", "The last saved rate will be kept and another attempt will be made when settings are opened."),
        ("الاتصال ناجح.", "Connection successful."),
        ("فشل الاختبار:", "Test failed:"),
        ("استجابة الخدمات ليست قائمة بالشكل المتوقع.", "The services response is not in the expected list format."),
        ("المورد لم يرجع خدمات بحدود min/max صحيحة؛ لم يتم استبدال القائمة القديمة.", "The supplier did not return services with valid min/max limits; the existing list was not replaced."),
        ("لم نحذف أو نحدّث أي منتج لحماية المتجر.", "No services were deleted or updated to protect the store."),
        ("تم تحديث المتجر تلقائيًا:", "Store updated automatically:"),
        ("خدمات جديدة:", "New services:"),
        ("خدمات تم تحديث بياناتها/تفعيلها:", "Services updated/reactivated:"),
        ("أسعار تم تحديثها:", "Prices updated:"),
        ("خدمات حذفها المورد وتم حذفها من المتجر:", "Supplier-removed services deleted from the store:"),
        ("طلبات معلقة أُلغيت واستُردت:", "Pending orders canceled and refunded:"),
        ("خدمات مستبعدة لبيانات غير صالحة:", "Services skipped due to invalid data:"),
        ("تم حفظ القائمة، لكن لم تتم مزامنة الأسعار والمنتجات لأن سعر الدولار غير مضبوط.", "The list was saved, but prices and services were not synchronized because the USD exchange rate is not configured."),
        ("لم يتم العثور على حقول وصف نصية في عينة الاستجابة", "No text description fields were found in the response sample"),
        ("لا توجد مفاتيح ظاهرة", "No visible keys"),
        ("تشخيص وصف المورد (أسماء الحقول فقط):", "Supplier description diagnostics (field names only):"),
        ("الخدمات المفحوصة:", "Services inspected:"),
        ("خدمات بها وصف قابل للقراءة:", "Services with readable descriptions:"),
        ("مسارات حقول الوصف المكتشفة:", "Detected description field paths:"),
        ("مفاتيح أول خدمة:", "First service keys:"),
        ("تعذر جلب الخدمات:", "Could not fetch services:"),
        ("حدّث سعر الدولار أولًا حتى تُحسب تكلفة وسعر بيع الخدمات بالجنيه بشكل صحيح.", "Update the USD exchange rate first so supplier costs and EGP selling prices can be calculated correctly."),
        ("جاري جلب قائمة SMMKK الحية ومطابقة أكوادها قبل إعادة بناء المتجر...", "Fetching the live SMMKK catalog and validating service IDs before rebuilding the store..."),
        ("من فضلك انتظر حتى تظهر نتيجة العملية.", "Please wait for the operation to finish."),
        ("تم جلب", "Fetched"),
        ("خدمة مباشرة من المورد.", "live services from the supplier."),
        ("جاري إعادة بناء المتجر باستخدام أكواد المورد الأصلية فقط...", "Rebuilding the store using only original supplier service IDs..."),
        ("تم بناء المتجر من قائمة المورد الحية", "Store rebuilt from the live supplier catalog"),
        ("تم جلب القائمة من SMMKK مباشرة قبل الاستيراد.", "The catalog was fetched directly from SMMKK before import."),
        ("خدمات المورد الصالحة:", "Valid supplier services:"),
        ("منتجات جديدة:", "New services:"),
        ("أكواد المنتجات المستوردة المطابقة للقائمة الحية:", "Imported service IDs matching the live catalog:"),
        ("أكواد غير مطابقة:", "Mismatched IDs:"),
        ("التسعير:", "Pricing:"),
        ("العميل العادي =", "Regular customer ="),
        ("موزع API =", "API reseller ="),
        ("الأنواع غير المدعومة تظل مخفية.", "Unsupported service types remain hidden."),
        ("لم يتم المساس بحسابات العملاء أو الأرصدة أو الطلبات السابقة.", "Customer accounts, balances, and previous orders were not changed."),
        ("فشل الاستيراد من القائمة الحية:", "Live catalog import failed:"),
        ("لم يتم تأكيد اكتمال العملية. لم يتم اعتماد أكواد غير متطابقة.", "The operation was not confirmed as complete. No mismatched IDs were accepted."),
        ("غير مسموح.", "Not allowed."),
        ("تقرير مطابقة الخدمات", "Service matching report"),
        ("الخدمات المحلية غير المربوطة:", "Unlinked local services:"),
        ("اختر خدمة لعرض أفضل 3 مرشحين من المورد. لا يتم أي ربط تلقائي من هذه الشاشة.", "Choose a service to view the top 3 supplier matches. No automatic linking is performed from this screen."),
        ("الخدمة المحلية غير موجودة أو مرتبطة بالفعل بالمورد الجديد.", "The local service was not found or is already linked to the new supplier."),
        ("لم تظهر مرشحات مطابقة في كتالوج المورد.", "No matching candidates were found in the supplier catalog."),
        ("إجمالي خدمات المورد:", "Total supplier services:"),
        ("خدمات غير مرتبطة:", "Unlinked services:"),
        ("خدمات على فيسبوك أو منصتها غير محددة:", "Facebook services or services with an unknown platform:"),
        ("مرشحات تبدو خاصة بالمتابعين:", "Potential follower-service matches:"),
        ("خدمات لها سعر صالح:", "Services with a valid price:"),
        ("أمثلة من كتالوج المورد:", "Examples from the supplier catalog:"),
        ("حدّث قائمة خدمات المورد من إعداداته، ثم أعد فتح التقرير.", "Refresh the supplier catalog in settings, then reopen this report."),
        ("غير محددة", "Not specified"),
        ("تأكيد ربط الخدمة", "Confirm service linking"),
        ("المحلية:", "Local service:"),
        ("المورد:", "Supplier:"),
        ("معرف المورد:", "Supplier ID:"),
        ("التكلفة:", "Cost:"),
        ("سعر العميل بعد الربط:", "Customer price after linking:"),
        ("هل تؤكد الربط؟", "Confirm this link?"),
        ("تعذر العثور على الخدمة أو أنها مرتبطة بالفعل بالمورد الجديد.", "The service could not be found or is already linked to the new supplier."),
        ("المرشح لم يعد متاحًا أو لا يطابق المنصة. أعد فتح التقرير.", "The candidate is no longer available or does not match the platform. Reopen the report."),
        ("حدد سعر الدولار من إعدادات المورد أولًا.", "Set the USD exchange rate in supplier settings first."),
        ("تعذر الربط: الخدمة غير متاحة أو مرتبطة بالفعل.", "Could not link: the service is unavailable or already linked."),
        ("لا يمكن الربط قبل تحديد سعر الدولار والتأكد من بيانات المورد.", "Linking is unavailable until the USD rate is set and supplier data is verified."),
        ("تم الربط بنجاح", "Successfully linked"),
        ("تم الربط بنجاح", "Successfully linked"),
        ("الخدمة غير موجودة في القائمة المحفوظة.", "Service not found in the saved catalog."),
        ("التصنيف:", "Category:"),
        ("النوع:", "Type:"),
        ("سعر المورد:", "Supplier price:"),
        ("التكلفة التقريبية:", "Estimated cost:"),
        ("حدد سعر الدولار أولاً لحساب التكلفة بالجنيه.", "Set the USD rate first to calculate the cost in EGP."),
        ("المورد لم يرسل وصفًا لهذه الخدمة", "The supplier did not provide a description for this service"),
        ("الحدود:", "Limits:"),
        ("خدمة المورد غير موجودة.", "Supplier service not found."),
        ("ربط خدمة موجودة", "Link an existing service"),
        ("خدمة المورد:", "Supplier service:"),
        ("اختار الخدمة الموجودة في متجرك لربطها بها. سيتم تحديث سعرها حسب تكلفة المورد + 3 جنيه لكل 1000.", "Choose the existing store service to link. Its price will be updated to supplier cost + 3 EGP per 1,000."),
        ("الخدمات المتاحة:", "Available services:"),
        ("بيانات الربط غير مكتملة.", "Linking data is incomplete."),
        ("تعذر العثور على خدمة المورد أو الخدمة المحلية.", "Could not find the supplier service or local service."),
        ("الخدمة المحلية مرتبطة بالفعل بالمورد الجديد.", "The local service is already linked to the new supplier."),
        ("خدمة المورد دي مربوطة بالفعل بخدمة أخرى في متجرك.", "This supplier service is already linked to another service in your store."),
        ("تم ربط الخدمة بنجاح", "Service linked successfully"),
        ("خدمة متجرك:", "Your store service:"),
        ("سعر البيع الجديد:", "New selling price:"),
        ("أصبح بإمكان API حساب سعر الموزع من تكلفة المورد، ويمكن إرسال الطلب للمورد عند تفعيل الوضع التلقائي.", "The API can now calculate reseller pricing from supplier cost and submit orders to the supplier when automatic mode is enabled."),
        ("استيراد الخدمة:", "Import service:"),
        ("ابعت سعر البيع الذي سيظهر للعميل لكل 1000 بالجنيه المصري.", "Enter the customer selling price per 1,000 in EGP."),
        ("لا يمكن تفعيل التلقائي قبل إضافة المفتاح، ونجاح اختبار الاتصال، وتحديد سعر الدولار.", "Automatic mode requires an API key, a successful connection test, and a configured USD exchange rate."),
        ("تم اختيار الوضع التلقائي.", "Automatic mode selected."),
        ("تنبيه: لن تُرسل إلا الخدمات التي تم استيرادها وربطها بمعرف مورد. اختبر على طلب صغير أولاً، وتأكد من وجود رصيد كافٍ لدى المورد.", "Note: only imported services linked to a supplier ID will be submitted. Test with a small order first and ensure the supplier has sufficient balance."),
        ("تم تفعيل الوضع اليدوي.", "Manual mode enabled."),
        ("تقارير TopReach", "TopReach Reports"),
        ("الطلبات المكتملة:", "Completed orders:"),
        ("المبيعات:", "Sales:"),
        ("ما يعادلها بالجنيه وقت تسجيل الطلبات:", "EGP equivalent at the time orders were placed:"),
        ("تكاليف الموردين:", "Supplier costs:"),
        ("الربح المحقق:", "Realized profit:"),
        ("المحجوز:", "Held:"),
        ("ما يعادله بالجنيه:", "EGP equivalent:"),
        ("المسترد:", "Refunded:"),
        ("الأرباح قبل رسوم الدفع والتشغيل.", "Profit is shown before payment and operating fees."),
        ("مفيش شحن معلق.", "There are no pending top-ups."),
        ("صورة إثبات مرفقة", "Proof image attached"),
        ("إثبات:", "Proof:"),
        ("غير مرفق", "Not attached"),
        ("تعليق العميل:", "Customer note:"),
        ("إثبات تحويل Binance لطلب", "Binance transfer proof for request"),
        ("راجع بيانات التحويل وتأكد من استلام المبلغ فعليًا قبل الاعتماد:", "Review the transfer details and verify that the funds were received before approving:"),
        ("رقم طلب الشحن غير صالح.", "Invalid top-up request ID."),
        ("تمت معالجة طلب الشحن مسبقًا أو تعذر العثور عليه. لم يتم إضافة أي رصيد.", "This top-up was already processed or could not be found. No balance was added."),
        ("تمت معالجة طلب الشحن مسبقًا أو تعذر العثور عليه.", "This top-up was already processed or could not be found."),
        ("تعذر اعتماد الشحن بسبب مشكلة في قاعدة البيانات. لم يتم تأكيد العملية؛ راجع الطلب قبل إعادة المحاولة.", "Could not approve the top-up due to a database error. The operation was not confirmed; review the request before retrying."),
        ("تعذر رفض الطلب بسبب مشكلة في قاعدة البيانات. حاول مرة أخرى بعد فحص حالة الطلب.", "Could not reject the request due to a database error. Check its status before trying again."),
        ("ابعت ID المستخدم:", "Send the user ID:"),
        ("ابعت اسم الخدمة:", "Send the service name:"),
        ("ابدأ البحث من جديد.", "Start a new search."),
        ("الخدمة لم تعد متاحة.", "This service is no longer available."),
        ("تعذر فتح صفحة الأقسام.", "Could not open the categories page."),
        ("مفيش أقسام في المنصة دي.", "There are no categories on this platform."),
        ("القسم غير موجود أو لم تعد به خدمات متاحة.", "This category was not found or no longer has available services."),
        ("تعذر فتح صفحة الخدمات.", "Could not open the services page."),
        ("القسم ده مخفي.", "This category is hidden."),
        ("تعذر فتح الخدمة.", "Could not open the service."),
        ("لازم نتحقق من دولة حسابك الأول علشان نحدد عملة المحفظة والسعر الصحيح.", "Verify your account country first to determine the correct wallet currency and pricing."),
        ("رصيدك مش كافي.", "Insufficient balance."),
        ("المتاح:", "Available:"),
        ("المطلوب:", "Required:"),
        ("لم يتم إنشاء الطلب أو حجز الرصيد. قاعدة البيانات رفضت العملية لحماية رصيدك. حاول مرة أخرى.", "The order was not created and no funds were reserved. The database rejected the operation to protect your balance. Please try again."),
        ("تم استلامه بالفعل، ولم يتم خصم الرصيد مرة أخرى.", "has already been received; no additional balance was deducted."),
        ("تم استلام طلبك", "Your order has been received"),
        ("بنجاح، وجارٍ تجهيز طلبك.", "successfully and is being prepared."),
        ("المبلغ المحجوز:", "Amount held:"),
        ("معرف خدمة المورد غير موجود في أحدث قائمة SMMKK. تم إيقاف الإرسال لحماية الطلب.", "The supplier service ID is missing from the latest SMMKK catalog. Submission was stopped to protect your order."),
        ("استجابة المورد لم تتضمن رقم الطلب.", "The supplier response did not include an order ID."),
        ("استجابة غير متوقعة من المورد.", "Unexpected response from supplier."),
        ("تعذر تأكيد بدء التنفيذ حاليًا. طلبك قيد المراجعة، ورصيدك ما زال محجوزًا لحين تحديث الحالة.", "We could not confirm processing yet. Your order is under review and your funds remain on hold until the status is updated."),
        ("اتلغى الطلب.", "Order canceled."),
        ("استخدم القائمة بالأسفل.", "Use the menu below."),
        ("الرسالة لا يمكن أن تكون فارغة. ابعت نص الرسالة.", "The message cannot be empty. Send the message text."),
        ("الرسالة طويلة جدًا. الحد الأقصى 4000 حرف.", "The message is too long. Maximum length is 4,000 characters."),
        ("معاينة الرسالة الجماعية", "Broadcast preview"),
        ("عدد المستخدمين المستهدفين حاليًا:", "Current target users:"),
        ("هل تؤكد بدء الإرسال؟", "Confirm starting the broadcast?"),
        ("ابعت ID أرقام بس.", "Send a numeric ID only."),
        ("ده ID الأدمن نفسه.", "That is the administrator's own ID."),
        ("ابعت كود خدمة صحيح.", "Send a valid service ID."),
        ("مفيش خدمة بالكود", "No service found with ID"),
        ("بحث بكود خدمة آخر", "Search another service ID"),
        ("بحث بكود آخر", "Search another ID"),
        ("كود المتجر:", "Store ID:"),
        ("كود المورد:", "Supplier ID:"),
        ("غير مربوط", "Not linked"),
        ("نتائج البحث عن", "Search results for"),
        ("اختار الخدمة لفتح إعداداتها:", "Choose a service to open its settings:"),
        ("اكتب رقم صحيح.", "Enter a valid number."),
        ("مفيش طلب أو شحن برقم", "No order or top-up found with ID"),
        ("المنصة دي موجودة اصلا.", "This platform already exists."),
        ("ابعت ايموجي المنصة:", "Send the platform emoji:"),
        ("اتضافت منصة:", "Platform added:"),
        ("اتعدلت من", "Changed from"),
        ("لـ", "to"),
        ("اتعدل الايموجي لـ", "Platform emoji changed to"),
        ("اكتب رقم أكبر من صفر", "Enter a number greater than zero"),
        ("التكلفة لا يمكن أن تكون سالبة.", "Cost cannot be negative."),
        ("تم حذف وصف الإدارة والعودة لوصف المورد/النص البديل.", "Admin description cleared. The supplier description or fallback will be used."),
        ("مفيش مستخدم", "User not found"),
        ("المفتاح يبدو غير صحيح. ابعت API Key كما نسخته من لوحة المورد.", "The key appears invalid. Send the API key exactly as copied from the supplier panel."),
        ("تم حفظ API Key. المفتاح لن يظهر في المحادثة مرة أخرى. ارجع للوحة الأدمن واختبر الاتصال.", "API key saved. It will not be shown in this chat again. Return to the admin panel and test the connection."),
        ("اكتب سعرًا رقميًا مثل 50.00", "Enter a numeric rate, e.g. 50.00"),
        ("سعر التحويل غير منطقي. اكتب قيمة أكبر من صفر.", "Invalid exchange rate. Enter a value greater than zero."),
        ("تم حفظ سعر الدولار:", "USD exchange rate saved:"),
        ("اكتب سعر بيع أكبر من صفر بالجنيه لكل 1000.", "Enter a selling price greater than zero in EGP per 1,000."),
        ("لم يتم استيراد الخدمة: معرفها غير موجود في أحدث قائمة خدمات جرى جلبها من SMMKK. حدّث القائمة ثم أعد المحاولة.", "Service not imported: its ID is missing from the latest SMMKK catalog. Refresh the catalog and try again."),
        ("حدود الخدمة في قائمة المورد غير صالحة. لم يتم استيرادها.", "The service has invalid limits in the supplier catalog and was not imported."),
        ("الخدمة دي مربوطة بالفعل بمتجرك.", "This service is already linked to your store."),
        ("تم استيراد وربط الخدمة (مخفية لحين المراجعة):", "Service imported and linked (hidden pending review):"),
        ("سعر البيع:", "Selling price:"),
        ("تكلفة المورد التقديرية:", "Estimated supplier cost:"),
        ("الطلب غير موجود أو تمت معالجته.", "Order not found or already processed."),
        ("رقم طلب المورد غير صحيح.", "Invalid supplier order ID."),
        ("تعذر حفظ رقم المورد في قاعدة البيانات. لم يتم تأكيد التحديث.", "Could not save the supplier order ID to the database. The update was not confirmed."),
        ("لم يتم حفظ رقم المورد", "Supplier order ID was not saved"),
        ("تم حفظ رقم طلب المورد للطلب", "Supplier order ID saved for order"),
        ("اكتب تكلفة صحيحة بالجنيه.", "Enter a valid cost in EGP."),
        ("لم يتم إكمال التسوية المالية. لم يتم تغيير حالة الطلب أو فك الحجز", "Financial settlement was not completed. The order status and held balance were not changed"),
        ("اكتب مبلغ أكبر من صفر", "Enter an amount greater than zero"),
        ("حول", "Transfer"),
        ("جنيه مصري", "Egyptian pounds"),
        ("على الرقم ده:", "to this number:"),
        ("بعد ما تحول، هتجيلك رسالة فيها رقم العملية، انسخه وابعته هنا:", "After transferring, you will receive a transaction reference. Copy it and send it here:"),
        ("ابعت رقم العملية بشكل صحيح (من 5 إلى 100 حرف).", "Send a valid transaction reference (5 to 100 characters)."),
        ("رقم العملية مسجل بالفعل أو تعذر تسجيل طلب الشحن. لم يتم إنشاء طلب مكرر.", "This transaction reference is already registered or the top-up could not be recorded. No duplicate request was created."),
        ("طلب الشحن", "Top-up request"),
        ("مسجل بالفعل ولم يتم إنشاء طلب جديد.", "is already registered; no new request was created."),
        ("تم استلام بيانات عملية الدفع بنجاح!", "Your payment details have been received!"),
        ("جاري مراجعة التحويل والتأكد من استلام المبلغ.", "Your transfer is being reviewed and verified."),
        ("سيتم تنفيذ طلبك بعد تأكيد الدفع من فريق TopReach.", "Your order will be processed after TopReach confirms the payment."),
        ("شكراً لثقتك بنا", "Thank you for choosing us"),
        ("لأي استفسار، تواصل مع ", "For any inquiries, contact "),
        ("البيانات لا يمكن أن تكون فارغة.", "The input cannot be empty."),
        ("الرابط غير صحيح. ابعت رابطًا يبدأ بـ https://", "Invalid link. Send a URL starting with https://"),
        ("ابعت المعرف أو اسم المستخدم فقط، بدون رابط أو مسافات.", "Send only the ID or username, without a link or spaces."),
        ("ابعت التعليقات المطلوبة، كل تعليق في سطر منفصل.", "Send the requested comments, one comment per line."),
        ("عدد سطور التعليقات هو عدد التعليقات المطلوب تنفيذها.", "The number of lines equals the number of comments to be submitted."),
        ("اكتب الكمية", "Enter the quantity"),
        ("عدد التعليقات لازم يكون من", "The number of comments must be between"),
        ("عدد التعليقات الحالي:", "Current number of comments:"),
        ("تأكيد طلب التعليقات", "Confirm comments order"),
        ("التعليقات:", "Comments:"),
        ("اكتب رقم صحيح للكمية", "Enter a valid quantity"),
        ("الكمية لازم تكون من", "Quantity must be between"),
        ("المعرف", "ID"),
        ("اتضافت منصة جديدة", "New platform added"),
        ("ابعت اسم المنصة بالانجليزي؟ مثال:", "Send the platform name in English. Example:"),
        ("ابعت اسم القسم؟ مثال: متابعين / لايكات / مشاهدات", "Send the category name. Example: Followers / Likes / Views"),
        ("ابعت السعر لكل 1000:", "Send the price per 1,000:"),
        ("ابعت أقل كمية؟ مثال:", "Send the minimum quantity. Example:"),
        ("ابعت أكبر كمية؟ مثال:", "Send the maximum quantity. Example:"),
        ("ابعت الوصف:", "Send the description:"),
        ("ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو لسه مش عارف):", "Send supplier cost per 1,000 in EGP (enter 0 if unknown):"),
        ("المورد: يدوي", "Supplier: Manual"),
        ("الطلب انتهى.", "The order has expired."),
        ("الخدمة مش موجودة أو لم تعد تدعم التعليقات المخصصة.", "The service was not found or no longer supports custom comments."),
        ("اكتب تعليقًا واحدًا على الأقل، كل تعليق في سطر منفصل.", "Enter at least one comment, with each comment on a separate line."),
        ("تمام.", "Great."),
        ("تأكيد الطلب", "Confirm order"),
        ("كمية:", "Quantity:"),
        ("اتحفظت الخدمة", "Service saved"),
        ("تمت إضافة", "Added"),
        ("تم رفض طلب شحنك", "Your top-up request was rejected"),
        ("إدارة المورد - SMMKK", "Supplier Management - SMMKK"),
        ("محفوظ", "Saved"),
        ("غير مضاف", "Not added"),
        ("تم الاختبار", "Tested"),
        ("لم يتم الاختبار بعد", "Not tested yet"),
        ("رصيد المورد:", "Supplier balance:"),
        ("تلقائي يومي (سعر السوق)", "Daily automatic (market rate)"),
        ("يدوي", "Manual"),
        ("غير متاح", "Unavailable"),
        ("سعر الدولار بالجنيه:", "USD exchange rate in EGP:"),
        ("غير محدد", "Not set"),
        ("آخر تحديث لسعر الصرف:", "Last exchange-rate update:"),
        ("المصدر:", "Source:"),
        ("حالة الاتصال:", "Connection status:"),
        ("تسعير البوت:", "Bot pricing:"),
        ("تكلفة المورد + 3 ج / 1000", "Supplier cost + 3 EGP / 1,000"),
        ("تكلفة المورد + 2 ج / 1000", "Supplier cost + 2 EGP / 1,000"),
        ("وضع التشغيل الحالي:", "Current operating mode:"),
        ("تلقائي", "Automatic"),
        ("ملحوظة: اختبار الاتصال وجلب الخدمات لا يرسلان أي طلبات شراء. خدمات المورد غير Default تظل مخفية لحين دعم حقول إدخالها بشكل صحيح.", "Note: connection tests and service imports do not place orders. Non-Default supplier services remain hidden until their input fields are supported."),
        ("إضافة / تغيير API Key", "Add / Change API Key"),
        ("اختبار الاتصال والرصيد", "Test Connection & Balance"),
        ("جلب خدمات المورد", "Fetch Supplier Services"),
        ("استيراد كل الخدمات تلقائيًا", "Import All Services Automatically"),
        ("تقرير مطابقة الخدمات غير المربوطة", "Unlinked Service Matching Report"),
        ("تفعيل / تحديث سعر الدولار تلقائيًا", "Enable / Refresh Automatic USD Rate"),
        ("تحديد سعر الدولار يدويًا", "Set USD Rate Manually"),
        ("تشغيل يدوي", "Manual Mode"),
        ("تشغيل تلقائي", "Automatic Mode"),
        ("إعدادات المورد", "Supplier Settings"),
        ("إجمالي الخدمات المحفوظة:", "Saved services:"),
        ("اختر خدمة لعرض تفاصيلها وربطها بمتجرك.", "Choose a service to view its details and link it to your store."),
        ("لوحة الأدمن", "Admin Panel"),
        ("إدارة المستخدمين", "User Management"),
        ("المستخدمين:", "Users:"),
        ("طلبات معلقة:", "Pending orders:"),
        ("شحن معلق:", "Pending top-ups:"),
        ("إجمالي الخدمات:", "Total services:"),
        ("لوحة الإدارة", "Admin Dashboard"),
        ("إدارة المشرفين", "Moderator Management"),
        ("إضافة مشرف", "Add Moderator"),
        ("حفظ المشرف", "Save Moderator"),
        ("إلغاء", "Cancel"),
        ("إخفاء", "Hide"),
        ("إظهار", "Show"),
        ("السابق", "Previous"),
        ("التالي", "Next"),
        ("المنصات", "Platforms"),
        ("الأقسام", "Categories"),
        ("بحث جديد", "New Search"),
        ("نتائج البحث", "Search Results"),
        ("رجوع", "Back"),
        ("تفاصيل خدمة المورد", "Supplier Service Details"),
        ("قائمة الخدمات", "Services List"),
        ("قائمة المورد", "Supplier List"),
        ("إجمالي السعر", "Total Price"),
        ("سعر البيع", "Selling Price"),
        ("تكلفة المورد", "Supplier Cost"),
        ("إعدادات الدفع", "Payment Settings"),
        ("إدارة الشحن", "Top-up Management"),
        ("إدارة الطلبات", "Order Management"),
        ("إدارة المنتجات", "Service Management"),
        ("إدارة المنصات", "Platform Management"),
        ("حالة الطلب", "Order Status"),
        ("قيد الانتظار", "Pending"),
        ("قيد التنفيذ", "Processing"),
        ("مكتملة", "Completed"),
        ("ملغاة / مرفوضة", "Canceled / Rejected"),
        ("كل الطلبات", "All Orders"),
        ("طلبات قيد الانتظار", "Pending Orders"),
        ("الطلبات قيد التنفيذ", "Processing Orders"),
        ("الطلبات المكتملة", "Completed Orders"),
        ("الطلبات الملغاة / المرفوضة", "Canceled / Rejected Orders"),
        ("انتظار", "Waiting"),
        ("تنفيذ", "Processing"),
        ("مكتمل", "Completed"),
        ("مسترد", "Refunded"),
        ("مسترد لحذف الخدمة", "Refunded because service was removed"),
        ("ملغى", "Canceled"),
        ("مرفوض", "Rejected"),
        ("فشل", "Failed"),
        ("لا توجد أقسام", "No categories"),
        ("لا توجد خدمات", "No services"),
        ("عدد الخدمات:", "Number of services:"),
        ("عدد المستخدمين:", "Number of users:"),
        ("لا توجد طلبات مسجلة في السجلات المتاحة.", "No orders are recorded in the available history."),
        ("بيانات موثوقة للعميل الحالي فقط (للقراءة فقط):", "Verified information for the current customer only (read-only):"),
        ("الرصيد المتاح:", "Available balance:"),
        ("الرصيد المحجوز:", "Held balance:"),
        ("طلبات العميل الأخيرة:", "Recent customer orders:"),
        ("طلب معلق #", "Pending order #"),
        ("الخدمة:", "Service:"),
        ("الإجمالي:", "Total:"),
        ("الحالة:", "Status:"),
        ("غير محددة", "Not specified"),
        ("غير محدد", "Not specified"),
        ("مساعد TopReach الذكي", "TopReach AI Assistant"),
        ("خدمة الدعم الذكي غير مهيأة حاليًا. تقدر تتواصل مع الدعم البشري:", "AI support is not configured right now. You can contact human support:"),
        ("اكتب سؤالك علشان أقدر أساعدك.", "Please enter your question so I can help."),
        ("الرسالة طويلة. اختصر سؤالك في 2000 حرف كحد أقصى.", "Your message is too long. Keep it under 2,000 characters."),
        ("وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع ", "You have reached the daily free AI support limit (10 messages). Try again tomorrow or contact "),
        ("خدمة الذكاء الاصطناعي وصلت مؤقتًا لحد الاستخدام المجاني. حاول بعد قليل أو تواصل مع ", "The AI service has temporarily reached its free usage limit. Try again shortly or contact "),
        ("مش قادر أوصل لخدمة الدعم الذكي حاليًا. حاول بعد قليل أو تواصل مع ", "I cannot reach AI support right now. Please try again shortly or contact "),
        ("حصلت مشكلة أثناء تجهيز الرد. تقدر تتواصل مع ", "An error occurred while preparing the reply. You can contact "),
        ("إنهاء المحادثة", "End Conversation"),
        ("إنهاء محادثة الدعم", "End Support Conversation"),
        ("تأكيد الدولة مطلوب مرة واحدة", "One-time country confirmation required"),
        ("العملة الصحيحة", "the correct currency"),
        ("التحقق الآمن", "secure verification"),
        ("تحديد الدولة تلقائيًا", "Detect country automatically"),
        ("عملة المحفظة", "wallet currency"),
        ("تواصل مع الدعم", "Contact Support"),
        ("الدعم البشري", "human support"),
        ("الطلب غير موجود أو تمت معالجته.", "Order not found or already processed."),
        ("تم تحديث الطلب إلى قيد التنفيذ.", "Order updated to processing."),
        ("تكلفة المورد لكل 1000:", "Supplier cost per 1,000:"),
        ("سعر العميل الجديد:", "New customer price:"),
        ("سعر البيع الجديد:", "New selling price:"),
        ("الحد:", "Limits:"),
        ("الكمية:", "Quantity:"),
        ("الرابط:", "Link:"),
        ("ملاحظات هامة:", "Important Notes:"),
        ("وصف الخدمة:", "Service Description:"),
        ("نوع بيانات الطلب:", "Order input type:"),
        ("تعليق العميل:", "Customer note:"),
        ("طريقة الدفع:", "Payment method:"),
        ("كود العملية:", "Transaction reference:"),
        ("رقم طلب الشحن:", "Top-up request ID:"),
        ("المبلغ:", "Amount:"),
        ("من:", "From:"),
        ("العميل:", "Customer:"),
        ("الطريقة:", "Method:"),
        ("افتح طلبات الشحن للمراجعة", "Open top-ups for review"),
        ("فتح طلبات الشحن للمراجعة", "Open top-ups for review"),
        ("طلب تزويد جديد", "New service order"),
        ("طلب تلقائي", "Automatic order"),
        ("أُرسل إلى SMMKK.", "was submitted to SMMKK."),
        ("سبب:", "Reason:"),
        ("راجع الطلب في لوحة الأدمن وحالة المورد قبل إعادة الإرسال.", "Review the order in the admin panel and check the supplier status before resubmitting."),
        ("الخدمة غير مدعومة تلقائيًا", "This service is not supported for automatic processing"),
        ("الطلب محفوظ للتنفيذ اليدوي.", "The order has been saved for manual processing."),
        ("لم تتم إضافة أي رصيد. لو شايف إن فيه خطأ، تواصل مع الدعم.", "No balance was added. If you believe this is an error, contact Support."),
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
                [{"text":"🛍 Account Market"},{"text":"➕ Sell Account"}],
                [{"text":"📦 My Listings"},{"text":"💸 Earnings & withdrawals"}],
                [{"text":"🔎 Search Services"},{"text":"👤 My Account"},{"text":"🌐 Follow us"}],
                [{"text":"🌐 Language"},{"text":"🔌 API"},{"text":"🆘 Support"}]]
    else:
        rows = [[{"text":"🏠 القائمة"},{"text":"💰 شحن رصيد"},{"text":"📋 طلباتي"}],
                [{"text":"🛍 متجر الحسابات"},{"text":"➕ بيع حساب"}],
                [{"text":"📦 حساباتي المعروضة"},{"text":"💸 أرباحي والسحب"}],
                [{"text":"🔎 بحث عن خدمة"},{"text":"👤 حسابي"},{"text":"🌐 تابعنا"}],
                [{"text":"🌐 اللغة"},{"text":"🔌 قسم API"},{"text":"🆘 الدعم"}]]
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}

def language_menu(cid):
    en = user_lang(str(cid)) == "en"
    title = "🌐 <b>Choose your language</b>" if en else "🌐 <b>اختر لغة البوت</b>"
    rows = [[{"text":"🇪🇬 Arabic" if en else "🇪🇬 العربية","callback_data":"lang_set:ar"},
             {"text":"🇬🇧 English" if en else "🇬🇧 الإنجليزية","callback_data":"lang_set:en"}],
            [{"text":"⬅ Main menu" if en else "⬅ القائمة الرئيسية","callback_data":"menu_home"}]]
    send(cid, title, rows)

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

def service_input_examples(pl):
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
    return examples.get(pl, "https://www.example.com/username")

def service_input_prompt(s, uid=None):
    pl = canonical_platform(s.get("platform", ""))
    if user_lang(uid) == "en":
        if service_input_type(s) == "username":
            return "🆔 Send the required ID or username (without a link).\nExample: @username or 123456789"
        return f"🔗 Send a valid {tr_text(ar_platform(pl), 'en')} link starting with https://\n\nExample:\n{service_input_examples(pl)}"
    if service_input_type(s) == "username":
        return "🆔 ابعت المعرف أو اسم المستخدم المطلوب للخدمة (بدون رابط).\nمثال: @username أو 123456789"
    example = service_input_examples(pl)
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
def translate_admin_description_to_english(value):
    """Translate an admin-written Arabic service description and reject untranslated Arabic."""
    source = str(value or "").strip()
    if not source or not re.search(r"[\u0600-\u06FF]", source):
        return source
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": source},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        translated = "".join(
            str(part[0]) for part in (payload[0] if isinstance(payload, list) and payload else [])
            if isinstance(part, list) and part and part[0]
        ).strip()
        if not translated or re.search(r"[\u0600-\u06FF]", translated):
            return ""
        return translated[:1500]
    except Exception:
        return ""


def generated_service_description(service, lang="ar"):
    """Build a factual fallback from catalog fields; never invent guarantees or speed."""
    if not isinstance(service, dict):
        return "Service details are based on the available catalog data." if lang == "en" else "تفاصيل الخدمة مبنية على البيانات المتاحة في الكتالوج."
    name = str(service.get("name") or service.get("supplier_provider_name") or "").strip()
    platform = str(service.get("platform") or "").strip()
    category = str(service.get("sub") or "").strip()
    minimum = service.get("min", 1)
    maximum = service.get("max", 100000)
    refill = bool(service.get("refill", False))
    cancel = bool(service.get("cancel", False))
    if lang == "en":
        parts = []
        if name:
            parts.append(f"This service provides: {name}.")
        else:
            parts.append("This is a social media growth service.")
        if platform:
            parts.append(f"Platform: {platform}.")
        if category:
            parts.append(f"Category: {category}.")
        parts.append(f"Allowed order quantity: {minimum} to {maximum}.")
        parts.append("Refill: Available." if refill else "Refill: Not available.")
        parts.append("Cancellation: Available." if cancel else "Cancellation: Not available.")
        parts.append("Results and completion time may vary depending on the service and current platform conditions. Please check the link and quantity before ordering.")
        return " ".join(parts)
    parts = []
    if name:
        parts.append(f"هذه الخدمة مخصصة لتنفيذ: {name}.")
    else:
        parts.append("هذه خدمة من خدمات التفاعل والنمو على منصات التواصل.")
    if platform:
        parts.append(f"المنصة: {platform}.")
    if category:
        parts.append(f"القسم: {category}.")
    parts.append(f"الكمية المسموح بطلبها: من {minimum} إلى {maximum}.")
    parts.append("التعويض متاح وفق إعدادات الخدمة." if refill else "لا يتوفر تعويض لهذه الخدمة.")
    parts.append("إلغاء الطلب متاح وفق إعدادات الخدمة." if cancel else "إلغاء الطلب غير متاح لهذه الخدمة.")
    parts.append("قد تختلف النتائج ومدة التنفيذ حسب طبيعة الخدمة وظروف المنصة. يرجى التأكد من صحة الرابط والكمية قبل تأكيد الطلب.")
    return " ".join(parts)




def clean_smmkk_service_description(value):
    """Convert supplier HTML to readable plain text and remove conflicting start-time lines."""
    source = str(value or "").strip()
    if not source:
        return ""
    # Remove non-visible HTML content first.
    source = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", "", source)
    # Preserve visual separation before stripping the remaining tags.
    source = re.sub(r"(?i)<br\s*/?>", "\n", source)
    source = re.sub(r"(?i)</(?:p|div|li|tr|h[1-6]|blockquote)\s*>", "\n", source)
    source = re.sub(r"(?i)<li\b[^>]*>", "• ", source)
    source = re.sub(r"<[^>]+>", "", source)
    source = html.unescape(source)
    source = source.replace("\r", "")
    # Normalize whitespace without collapsing meaningful line breaks.
    lines = []
    for line in source.split("\n"):
        line = re.sub(r"[\t\f\v ]+", " ", line).strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if re.search(r"(?i)^\s*[-•]?\s*(?:start\s*time|starting\s*time|start|وقت\s*البدء|البدء)\s*[:：]", line):
            continue
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines).strip()


def translate_supplier_description_to_arabic(value):
    """Translate supplier text for Arabic customers while retaining the original source."""
    source = clean_smmkk_service_description(value)
    if not source or re.search(r"[\u0600-\u06FF]", source):
        return source
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "ar", "dt": "t", "q": source},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        translated = "".join(
            str(part[0]) for part in (payload[0] if isinstance(payload, list) and payload else [])
            if isinstance(part, list) and part and part[0]
        ).strip()
        if not translated or not re.search(r"[\u0600-\u06FF]", translated):
            return ""
        return clean_smmkk_service_description(translated)[:1500]
    except Exception:
        return ""


def fetch_smmkk_service_description(service_id):
    """Fetch the original public description for one SMMKK service on demand."""
    sid = str(service_id or "").strip()
    if not sid.isdigit():
        return ""
    url = f"https://smmkk.com/services/get-service-description/{sid}"
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://smmkk.com/",
    }
    try:
        response = requests.get(url, headers=headers, timeout=(3, 7))
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError, TypeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    description = payload.get("description")
    return clean_smmkk_service_description(description)[:1500] if isinstance(description, str) else ""


def ensure_smmkk_service_description(service):
    """Populate only a missing provider description; preserve every admin-written description."""
    if not isinstance(service, dict) or service.get("supplier") != "smmkk":
        return False
    if str(service.get("admin_description") or "").strip() or str(service.get("admin_description_en") or "").strip():
        return False
    existing_provider_description = clean_smmkk_service_description(service.get("supplier_provider_description") or "")
    if existing_provider_description:
        if not str(service.get("supplier_provider_description_ar") or "").strip():
            translated_existing = translate_supplier_description_to_arabic(existing_provider_description)
            if translated_existing:
                service["supplier_provider_description_ar"] = translated_existing
                services = get_services()
                target = next((
                    item for item in services
                    if isinstance(item, dict)
                    and str(item.get("id")) == str(service.get("id"))
                    and item.get("supplier") == "smmkk"
                    and str(item.get("supplier_service_id") or "").strip() == str(service.get("supplier_service_id") or "").strip()
                ), None)
                if target is not None and not str(target.get("admin_description") or "").strip():
                    target["supplier_provider_description_ar"] = translated_existing
                    target["supplier_provider_description"] = existing_provider_description
                    save_services(services)
                    service.update(target)
        return False
    current_description = str(service.get("desc") or "").strip()
    if current_description and not current_description.startswith("خدمة مستوردة من SMMKK"):
        # A legacy/custom description in the main field is treated as admin-owned.
        return False
    provider_id = str(service.get("supplier_service_id") or "").strip()
    if not provider_id or service.get("supplier_id_unverified"):
        return False
    description = fetch_smmkk_service_description(provider_id)
    if not description:
        return False
    services = get_services()
    target = next((
        item for item in services
        if isinstance(item, dict)
        and str(item.get("id")) == str(service.get("id"))
        and item.get("supplier") == "smmkk"
        and str(item.get("supplier_service_id") or "").strip() == provider_id
    ), None)
    if target is None:
        return False
    if str(target.get("admin_description") or "").strip() or str(target.get("supplier_provider_description") or "").strip():
        return False
    old_provider_description = str(target.get("supplier_provider_description") or "").strip()
    current_description = str(target.get("desc") or "").strip()
    internal_fallback = (
        not current_description
        or current_description == old_provider_description
        or current_description.startswith("خدمة مستوردة من SMMKK")
    )
    target["supplier_provider_description"] = description
    translated_description = translate_supplier_description_to_arabic(description)
    if translated_description:
        target["supplier_provider_description_ar"] = translated_description
    if internal_fallback:
        target["desc"] = description
    save_services(services)
    service.update(target)
    return True

def service_card(s, uid=None):
    currency = user_currency(uid) if uid is not None else "EGP"
    lang = user_lang(uid) if uid is not None else "ar"
    shown_price = wallet_money(service_unit_price(s, currency), currency)
    # For SMMKK, use the supplier's description when present.
    # The TopReach sentence is only a display fallback when the supplier has no description.
    internal_markers = ("خدمة مستوردة", "smmkk", "زيادة سعر افتراضية", "معرف المورد")
    admin_desc = str(s.get("admin_description") or "").strip()
    if admin_desc:
        if lang == "en":
            admin_desc_en = str(s.get("admin_description_en") or "").strip()
            desc = admin_desc_en or (admin_desc if not re.search(r"[\u0600-\u06FF]", admin_desc) else "")
        else:
            desc = admin_desc
    elif s.get("supplier") == "smmkk":
        provider_desc = str(s.get("supplier_provider_description") or "").strip()
        local_desc = str(s.get("desc") or "").strip()
        if not provider_desc and local_desc and not any(marker.lower() in local_desc.lower() for marker in internal_markers):
            provider_desc = local_desc
        provider_desc = clean_smmkk_service_description(provider_desc)
        if lang == "ar" and provider_desc:
            desc = str(s.get("supplier_provider_description_ar") or "").strip()
            if not desc:
                desc = translate_supplier_description_to_arabic(provider_desc) or provider_desc
                if re.search(r"[\u0600-\u06FF]", desc):
                    s["supplier_provider_description_ar"] = desc
                    try:
                        save_services(get_services())
                    except Exception:
                        pass
        else:
            desc = provider_desc
    else:
        desc = str(s.get("desc") or "").strip()
        if any(marker.lower() in desc.lower() for marker in internal_markers):
            desc = ""
    # Only expose a provider code when this exact ID exists in a freshly fetched
    # SMMKK catalog. Legacy/local IDs must never be presented as supplier IDs.
    service_code = str(s.get("supplier_service_id") or "").strip()
    verified_provider_code = (
        s.get("supplier") == "smmkk"
        and not s.get("supplier_id_unverified")
        and service_code
        and supplier_service_is_current(service_code)
    )
    # Supplier service IDs are internal; never expose them in customer service cards.
    code_line = ""
    average_time = format_average_time(s.get("average_time"))
    average_time_line = f"⏱ <b>متوسط وقت التنفيذ:</b> {esc(average_time)}\n" if average_time else ""
    queue_note = ("⏳ <b>Estimated completion time:</b> 24–72 hours, depending on order volume and your position in the queue." if user_lang(uid) == "en" else "⏳ <b>مدة تنفيذ الطلب:</b> قد تستغرق عملية التنفيذ من 24 إلى 72 ساعة حتى الاكتمال، وذلك حسب ضغط الطلبات وموقع طلبك في قائمة الانتظار.")
    display_name = provider_display_name(s, lang)
    display_sub = customer_safe_catalog_text(provider_display_sub(s, lang), "Other Services" if lang == "en" else "خدمات متنوعة")
    # Preserve the supplier's original description verbatim in either language.
    # Do not replace a real provider description with a generic fallback merely
    # because it is written in the other language.
    # Generate a factual description automatically when neither the admin nor provider
    # supplied one. This is rendered dynamically for the whole catalog, so no 6,000
    # per-service manual edits or bulk writes are required.
    display_desc = clean_smmkk_service_description(desc) if desc else generated_service_description(s, lang)
    display_desc = customer_safe_catalog_text(display_desc, generated_service_description(s, lang))
    display_platform = tr_text(ar_platform(s["platform"]), lang)
    if lang == "en" and re.search(r"[\u0600-\u06FF]", display_platform):
        display_platform = canonical_platform(s["platform"]) if re.search(r"[A-Za-z]", str(s.get("platform") or "")) else "Other Platforms"
    if lang == "ar" and re.search(r"[A-Za-z]", display_platform):
        display_platform = ar_service_text(display_platform)
        if re.search(r"[A-Za-z]", display_platform):
            display_platform = "منصات أخرى"
    if lang == "en":
        en_code = ""
        en_avg = f"⏱ <b>Average completion time:</b> {esc(tr_text(average_time, 'en'))}\n" if average_time else ""
        return (f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(display_name)}</b>\n━━━━━━━━━━━━━━\n\n"
                f"{en_code}📱 <b>Platform:</b> {esc(tr_text(ar_platform(s['platform']), lang))}\n"
                f"📂 <b>Category:</b> {esc(display_sub)}\n💰 <b>Price per 1,000:</b> {esc(shown_price)}\n"
                f"📊 <b>Quantity limits:</b> {s.get('min', 1)} to {s.get('max', 100000)}\n{en_avg}\n"
                "⏳ <b>Estimated completion time:</b> 24–72 hours, depending on order volume and queue position.\n\n"
                f"📝 <b>Description:</b>\n{esc(display_desc)}\n\n"
                "⚠ Make sure the link is correct before placing an order.\n\n"
                "📌 <b>Important notes:</b>\n"
                "• Do not place another order for the same link until the current order is completed.\n"
                "• If you encounter any issues, contact our support team for assistance.\n"
                "• Do not order content for private accounts or links. Such orders will not be processed and may not be eligible for a refund.\n\n"
                f"For any inquiries, please contact {support_link()}.")
    return f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(display_name)}</b>\n━━━━━━━━━━━━━━\n\n{code_line}📱 <b>المنصة:</b> {esc(display_platform)}\n📂 <b>القسم:</b> {esc(display_sub)}\n💰 <b>السعر لكل 1000:</b> {esc(shown_price)}\n📊 <b>الحد:</b> من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}\n{average_time_line}\n\n{queue_note}\n\n📝 <b>الوصف:</b>\n{esc(display_desc)}\n\n⚠ تأكد من صحة الرابط قبل الطلب.\n\n📌 <b>ملاحظات هامة:</b>\n• لا تقم بتقديم طلب آخر على نفس الرابط حتى يتم إكمال الطلب الحالي بالكامل.\n• إذا واجهت أي مشاكل، يرجى الاتصال بفريق الدعم لدينا للحصول على المساعدة.\n• لا تطلب محتوىً لحسابات خاصة أو روابط خاصة. لن تتم معالجة طلبات المحتوى الخاص، وقد لا تكون مؤهلة للاسترداد.\n\nلأي استفسار، يُرجى التواصل مع {support_link()}."
def localized_platform_label(platform, lang="ar"):
    canonical = canonical_platform(platform)
    if lang == "en":
        if canonical in PLAT_EMOJI:
            return canonical
        translated = tr_text(ar_platform(platform), "en")
        return translated if not re.search(r"[\u0600-\u06FF]", translated) else "Other Platforms"
    label = ar_platform(platform)
    if re.search(r"[A-Za-z]", label):
        label = ar_service_text(label)
    return label if not re.search(r"[A-Za-z]", label) else "منصات أخرى"

@log_slow("platform_menu_build")
def plats_kb(prefix="plat:", lang="ar"):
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
        button_label = f"{plat_emoji(p)} {localized_platform_label(p, lang)} ({cnt})"
        row.append({"text": button_label, "callback_data": f"{prefix}{p}"})
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    return kb

def admin_products_page(page=0, uid=None):
    # Paginate platform buttons in the admin product manager, two platforms per row.
    lang = user_lang(str(uid)) if uid is not None else "ar"
    all_rows = plats_kb("mplat:", lang)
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

def customer_plats_page(page=0, uid=None):
    # Keep the customer platform menu short enough to fit on a phone screen.
    lang = user_lang(str(uid)) if uid is not None else "ar"
    all_rows = plats_kb(lang=lang)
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
        shown_price = wallet_money(service_unit_price(item, user_currency(uid)), user_currency(uid))
        kb.append([{"text": f"{plat_emoji(item.get('platform', ''))} {provider_display_name(item, user_lang(uid))[:45]} - {shown_price}/1000",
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
        body = f"🔎 <b>نتائج البحث عن:</b> {esc(query)}\nعدد النتائج: {len(services)}\nالصفحة: {page+1}/{total_pages}" if user_lang(uid) != "en" else f"🔎 <b>Search results for:</b> {esc(query)}\nResults: {len(services)}\nPage: {page+1}/{total_pages}"
    else:
        body = f"❌ مفيش خدمات مطابقة لـ <b>{esc(query)}</b>." if user_lang(uid) != "en" else f"❌ No services matched <b>{esc(query)}</b>."
    if edit_mid is None:
        send(cid, body, kb)
    else:
        edit(cid, edit_mid, body, kb)

def localized_catalog_text(value, lang="ar", fallback=None):
    raw = str(value or "").strip()
    if lang == "en":
        shown = tr_text(raw, "en")
        if re.search(r"[\u0600-\u06FF]", shown):
            return fallback or "Other Services"
        return shown or (fallback or "Other Services")
    shown = ar_service_text(raw) if re.search(r"[A-Za-z]", raw) else raw
    if re.search(r"[A-Za-z]", shown):
        return fallback or "خدمات متنوعة"
    return shown or (fallback or "خدمات متنوعة")

def provider_display_sub(item, lang="ar"):
    """Return a localized label without changing stored category/callback keys."""
    if item.get("supplier") == "smmkk":
        raw_name = str(item.get("supplier_provider_name") or item.get("name") or "")
        raw_category = str(item.get("supplier_provider_category") or "")
        raw_sub = str(item.get("sub") or "")
        hay = unicodedata.normalize("NFKC", " ".join((raw_name, raw_category, raw_sub))).lower()
        # Google Maps reviews must never be classified as views: "reviews"
        # contains the substring "views", which can trigger broad view matching.
        if any(term in hay for term in ("google maps reviews", "google maps review", "maps reviews", "maps review", "تقييمات خرائط جوجل", "تقييم خرائط جوجل", "مشاهدات خرائط جوجل")):
            return "Google Maps Reviews" if lang == "en" else "تقييمات خرائط جوجل"
        if any(term in hay for term in ("google reviews", "google review", "تقييمات جوجل", "تقييم جوجل")):
            return "Google Reviews" if lang == "en" else "تقييمات جوجل"
    if lang != "en":
        raw_sub = str(item.get("sub") or "خدمات متنوعة")
        localized = ar_service_text(raw_sub) if re.search(r"[A-Za-z]", raw_sub) else raw_sub
        return "خدمات متنوعة" if re.search(r"[A-Za-z]", localized) else localized
    if item.get("supplier") != "smmkk":
        localized = tr_text(str(item.get("sub") or "Other Services"), "en")
        return "Other Services" if re.search(r"[\u0600-\u06FF]", localized) else localized
    raw_name = str(item.get("supplier_provider_name") or item.get("name") or "")
    raw_category = str(item.get("supplier_provider_category") or "")
    raw_type = str(item.get("provider_type") or "")
    hay = unicodedata.normalize("NFKC", " ".join((raw_name, raw_category, raw_type))).lower()
    labels = (
        (("google maps reviews", "google maps review", "maps reviews", "maps review"), "Google Maps Reviews"),
        (("google reviews", "google review"), "Google Reviews"),
        (("followers", "follower", "subscribers", "subscriber"), "Followers"),
        (("likes", "like", "reactions", "reaction"), "Likes & Reactions"),
        (("reviews", "review"), "Reviews"),
        (("views", "view"), "Views"),
        (("comments", "comment"), "Comments"),
        (("shares", "share"), "Shares"),
        (("members", "member"), "Members"),
        (("live stream", "livestream", "live viewers"), "Live Streaming"),
        (("website traffic", "web traffic", "site traffic"), "Website Traffic"),
        (("reviews", "review"), "Reviews"),
        (("downloads", "download"), "Downloads"),
        (("watch time",), "Watch Time"),
        (("stories", "story"), "Story Views"),
        (("saves", "save"), "Saves"),
        (("votes", "vote"), "Votes"),
    )
    for words, label in labels:
        if any(word in hay for word in words):
            return label
    candidate = raw_category
    if "|" in candidate:
        candidate = candidate.split("|", 1)[1].strip()
    if not candidate or candidate.lower() in ("default", "services", "other", "others"):
        candidate = raw_type if raw_type and raw_type.lower() != "default" else ""
    if re.search(r"[\u0600-\u06FF]", candidate):
        candidate = tr_text(candidate, "en")
    return candidate[:40] if candidate and not re.search(r"[\u0600-\u06FF]", candidate) else "Other Services"


def customer_safe_catalog_text(value, fallback=""):
    """Keep supplier identities and internal routing details out of customer-visible catalog text."""
    source = str(value or "")
    blocked = re.compile(
        r"(?i)smmkk|\bsupplier\b|\bprovider\b|\bvendor\b|"
        r"المورّد|المورد|المزوّد|المزود|مزود الخدمة|مقدم الخدمة|smmkk\.com"
    )
    kept = [line.strip() for line in source.splitlines() if line.strip() and not blocked.search(line)]
    cleaned = "\n".join(kept).strip()
    return cleaned[:1500] if cleaned else str(fallback or "")


def provider_display_name(item, lang="ar"):
    raw = str(item.get("supplier_provider_name") or item.get("name") or "Service") if item.get("supplier") == "smmkk" else str(item.get("name") or "")
    fallback = (f"Service #{str(item.get('id') or '').strip()}" if lang == "en" else f"خدمة رقم {str(item.get('id') or '').strip()}") if item.get("id") else ("Service" if lang == "en" else "خدمة")
    safe_raw = customer_safe_catalog_text(raw, fallback)
    if safe_raw == fallback and raw.strip() != fallback:
        return fallback
    if lang == "en":
        shown = tr_text(safe_raw, "en")
        return fallback if re.search(r"[\u0600-\u06FF]", shown) else (shown or fallback)
    shown = ar_service_text(safe_raw) if re.search(r"[A-Za-z]", safe_raw) else safe_raw
    return fallback if re.search(r"[A-Za-z]", shown) else (shown or fallback)

def customer_subs_page(pl, page=0, uid=None):
    """Paginated localized subcategories; callback keys remain based on stored values."""
    lang = user_lang(uid) if uid is not None else "ar"
    counts = {}
    labels = {}
    hidden_subs = set(get_hidden_subs())
    for item in get_services():
        if item.get("platform") == pl and not item.get("hidden"):
            sub_name = item.get("sub", "")
            if sub_name and f"{pl}|{sub_name}" not in hidden_subs:
                counts[sub_name] = counts.get(sub_name, 0) + 1
                labels[sub_name] = provider_display_sub(item, lang)
    items = list(counts.items())
    per_page = 8
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    page = max(0, min(int(page), total_pages - 1))
    kb = []
    for sub, cnt in items[page * per_page:(page + 1) * per_page]:
        key = __import__("hashlib").sha1((str(pl) + "\0" + str(sub)).encode("utf-8")).hexdigest()[:12]
        kb.append([{"text": f"📂 {esc(labels.get(sub, sub))} ({cnt})", "callback_data": f"subk:{key}"}])
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "⬅ Previous" if lang == "en" else "⬅ السابق", "callback_data": f"platp:{pl}:{page - 1}"})
        nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": f"platp:{pl}:0"})
        if page < total_pages - 1:
            nav.append({"text": "Next ➡" if lang == "en" else "التالي ➡", "callback_data": f"platp:{pl}:{page + 1}"})
        kb.append(nav)
    kb.append([{"text": "⬅ Platforms" if lang == "en" else "⬅ المنصات", "callback_data": "menu_services"}])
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
    en = user_lang(uid) == "en"
    key_line = ""
    if has_key and not saved_key:
        key_line = ("\n\n⚠️ Your current key was created before the system update and cannot be recovered. Generate a new key once."
                    if en else "\n\n⚠️ المفتاح الحالي أُنشئ قبل تحديث النظام ولا يمكن استرجاعه. أنشئ مفتاحًا جديدًا مرة واحدة.")
    elif saved_key and show_key:
        key_line = ("\n\n🔑 <b>Your API key:</b>\n<code>" + esc(saved_key) + "</code>" if en else
                    "\n\n🔑 <b>مفتاح API الخاص بك:</b>\n<code>" + esc(saved_key) + "</code>")
    elif saved_key:
        key_line = ("\n\n🔐 Your key is saved. Tap “Show Key” or “Copy Key” to view or copy it." if en else
                    "\n\n🔐 مفتاحك محفوظ داخل حسابك. اضغط «إظهار المفتاح» لعرضه أو «نسخ المفتاح» لنسخه.")
    status = ("🟢 Enabled" if user.get("api_enabled", True) else "⚪ Disabled") if en else ("🟢 مفعّل" if user.get("api_enabled", True) else "⚪ غير مفعّل")
    return (
        "🔌 <b>TopReach API</b>\n\n"
        + (f"Status: {status}\n💰 API Balance: <b>{esc(wallet_money(wallet_balance(user, user_currency(uid), 'available'), user_currency(uid)))}</b>\n"
           "Your API uses the same balance as your regular account. Orders placed from your website are deducted from this wallet.\n\n" if en else
           f"الحالة: {status}\n💰 رصيد API: <b>{esc(wallet_money(wallet_balance(user, user_currency(uid), 'available'), user_currency(uid)))}</b>\n"
           "يتم استخدام نفس رصيد حسابك العادي؛ أي طلب من موقعك يُخصم من محفظتك هنا.\n\n")
        + f"🔗 API URL:\n<code>{esc(request.host_url.rstrip('/') + '/api/v2')}</code>\n"
        + ("🔐 Authentication: <code>key</code> or <code>Authorization: Bearer</code>" if en else
           "🔐 المصادقة: <code>key</code> أو <code>Authorization: Bearer</code>")
        + key_line
        + (("\n\n⚠️ Generating a new key immediately invalidates the old one." if en else "\n\n⚠️ إنشاء مفتاح جديد يلغي المفتاح القديم فورًا.")
           if has_key else ("\n\nYou have not created an API key yet." if en else "\n\nلم تنشئ مفتاح API بعد."))
        + ("\n\n💎 <b>API user benefit:</b> Lower prices for website and platform owners placing orders through the API."
           if en else "\n\n💎 <b>ميزة مستخدمي API:</b> أسعار أقل لأصحاب المواقع والمنصات عند تنفيذ الطلبات عبر API.")
    )

def user_api_kb(uid, show_key=False):
    user = get_user(uid)
    en = user_lang(uid) == "en"
    rows = []
    if user.get("api_key_hash"):
        if user.get("api_key"):
            rows.append([{"text":("🙈 Hide Key" if show_key else "👁 Show Key") if en else ("🙈 إخفاء المفتاح" if show_key else "👁 إظهار المفتاح"),"callback_data":"api_hide" if show_key else "api_show"}])
            rows.append([{"text":"📋 Copy Key" if en else "📋 نسخ المفتاح","copy_text":{"text":str(user.get("api_key"))}}])
        rows.append([{"text":"🔄 Change API Key (revoke old)" if en else "🔄 تغيير المفتاح (إلغاء القديم)","callback_data":"api_rotate_confirm"}])
    else:
        rows.append([{"text":"🔑 Generate My API Key" if en else "🔑 توليد مفتاح API الخاص بي","callback_data":"api_generate"}])
    rows.append([{"text":"🔄 Refresh Status & Balance" if en else "🔄 تحديث الحالة والرصيد","callback_data":"api_status"}])
    rows.append([{"text":"⬅ My Account" if en else "⬅ حسابي","callback_data":"account_back"}])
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
    if action in ("services", "balance", "add") and not has_verified_wallet_country(uid):
        return api_json_error("Verify your country in the TopReach Telegram bot before using wallet or order API actions", 403)

    if action == "services":
        result = []
        for item in services:
            if item.get("hidden"):
                continue
            try:
                rate = round(api_reseller_unit_price(item, user_currency(uid)), 4)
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
        wallet_cur = user_currency(uid)
        try:
            minimum, maximum = int(item.get("min", 1)), int(item.get("max", 100000))
            unit_price = api_reseller_unit_price(item, wallet_cur)
        except (TypeError, ValueError):
            return api_json_error("Service configuration or exchange rate is invalid", 409)
        if qty < minimum or qty > maximum:
            return api_json_error(f"Quantity must be between {minimum} and {maximum}")
        if service_input_type(item) == "link":
            if len(link) > 1000 or not re.match(r"^https://[^\s/]+(?:/[^\s]*)?$", link, re.IGNORECASE):
                return api_json_error("A valid https URL is required")
        elif len(link) > 200 or "://" in link or any(ch.isspace() for ch in link):
            return api_json_error("Send a username or ID without spaces or URL scheme")
        payload_client_ref = str(payload.get("client_order_id", "")).strip()
        header_client_ref = str(request.headers.get("Idempotency-Key", "")).strip()
        if len(payload_client_ref) > 100 or len(header_client_ref) > 100:
            return api_json_error("client_order_id / Idempotency-Key must be at most 100 characters")
        if payload_client_ref and header_client_ref and payload_client_ref != header_client_ref:
            return api_json_error("client_order_id and Idempotency-Key must match when both are supplied")
        client_ref = payload_client_ref or header_client_ref
        if client_ref and not re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", client_ref):
            return api_json_error("client_order_id / Idempotency-Key contains unsupported characters")
        total, total_currency, unit_price = order_amounts(item, qty, wallet_cur, api=True)
        if total_currency <= 0:
            return api_json_error("Order amount is invalid", 409)
        order = {
            "uid": uid, "sid": sid, "name": item.get("name", ""),
            "link": link, "qty": qty, "total": total,
            **({"comments": "\n".join(comments)} if is_custom_comments else {}),
            "estimated_cost": round(float(item.get("cost", 0) or 0) * qty / 1000, 2),
            "actual_cost": None, "profit": None, "supplier": item.get("supplier", "manual"),
            "supplier_service_id": item.get("supplier_service_id", ""),
            "api_enabled": False, "supplier_order_id": "", "status": "pending",
            "api_source": True, "api_client_order_id": client_ref,
            "api_unit_price_per_1000": unit_price, "currency": wallet_cur, "wallet_currency": wallet_cur,
            "wallet_total": total_currency, "api_total_currency": total_currency, "pricing_tier": "api_fixed_markup_usd_0_05" if wallet_cur == "USD" else "api_fixed_markup_egp_2"
        }
        # A caller-supplied idempotency reference makes network retries safe.
        # Without one, preserve the legacy behavior and treat each call as a new request.
        idem = "api:" + client_ref if client_ref else "api-call:" + str(time.time_ns())
        created = create_order_atomic(uid, order, idem)
        if not created.get("ok"):
            if created.get("code") == "insufficient_funds":
                return api_json_error("Not enough balance", 402)
            return api_json_error("Could not safely create order; no balance was reserved", 503)
        if created.get("duplicate"):
            existing = created.get("order", {})
            return jsonify({"order": existing.get("no"), "status": existing.get("status"), "duplicate": True}), 200
        order = created["order"]
        no = order["no"]
        notify_admin_event(
            "📦 طلب API جديد",
            f"رقم الطلب: <b>#{esc(no)}</b>\nالعميل: <code>{esc(uid)}</code>\nالخدمة: {esc(order.get('name'))}\nالكمية: {esc(order.get('qty'))}\nالمبلغ: {esc(order.get('wallet_total'))} {esc(order.get('wallet_currency', wallet_cur))}\nالمصدر: API",
            "admin_orders",
        )

        cfg = supplier_cfg()
        if cfg.get("mode") == "automatic" and item.get("supplier") == "smmkk" and item.get("api_enabled") and item.get("supplier_service_id") and service_provider_kind(item) in ("default", "custom_comments"):
            try:
                if not supplier_service_is_current(item.get("supplier_service_id")):
                    raise ValueError("معرف خدمة المورد غير موجود في أحدث قائمة SMMKK. تم إيقاف الإرسال لحماية الطلب.")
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
                charge_egp = None
                if result.get("charge") is not None:
                    try:
                        fx = float(cfg.get("usd_egp", 0) or 0)
                        if fx > 0:
                            charge_egp = round(float(result.get("charge")) * fx, 2)
                    except (TypeError, ValueError, OverflowError):
                        charge_egp = None
                attached = update_supplier_submission_atomic(
                    no, uid, "attached", supplier_order_id=result.get("order"), actual_cost=charge_egp
                )
                if not attached.get("ok"):
                    raise RuntimeError("Supplier accepted the order but TopReach could not atomically save its supplier ID: " + str(attached.get("code", "unknown")))
            except Exception as exc:
                try:
                    uncertain = update_supplier_submission_atomic(no, uid, "uncertain", error=str(exc))
                    if uncertain.get("attached"):
                        print("[SUPPLIER_ORDER_ALREADY_ATTACHED] " + str(no), flush=True)
                except Exception as update_exc:
                    print("[SUPPLIER_SUBMISSION_STATE_ERROR] {} {}".format(no, type(update_exc).__name__), flush=True)
        # Centralized notify_admin_event() above sends the actionable API order alert.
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
            # When the order was accepted by SMMKK, return its live status
            # instead of only echoing the last locally saved state.
            supplier_id = str(order.get("supplier_order_id", "")).strip()
            if supplier_id and order.get("supplier") == "smmkk":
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
        if not supplier_id or order.get("supplier") != "smmkk":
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

# --- Secure Telegram Mini App country verification ---
WALLET_COUNTRY_APP_URL = os.environ.get("WALLET_COUNTRY_APP_URL", "").strip() or "https://topreach-bot.vercel.app/wallet-country"

def verify_telegram_webapp_init_data(init_data, max_age=600):
    if not BOT_TOKEN or not isinstance(init_data, str) or len(init_data) > 8192:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        supplied_hash = pairs.pop("hash", "")
        if not re.fullmatch(r"[0-9a-f]{64}", supplied_hash):
            return None
        auth_date = int(pairs.get("auth_date", "0"))
        now = int(time.time())
        if auth_date <= 0 or auth_date > now + 30 or now - auth_date > max_age:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), digestmod="sha256").digest()
        expected_hash = hmac.new(secret_key, check_string.encode("utf-8"), digestmod="sha256").hexdigest()
        if not hmac.compare_digest(expected_hash, supplied_hash):
            return None
        user_data = json.loads(pairs.get("user", "{}"))
        uid = str(user_data.get("id", ""))
        return {"uid": uid, "auth_date": auth_date, "language_code": str(user_data.get("language_code") or "")} if uid.isdigit() else None
    except Exception:
        return None

def vercel_client_country():
    # Vercel injects this country code from the visitor IP at its edge.
    # Never accept a country code sent by the Mini App client.
    country = request.headers.get("x-vercel-ip-country", "").strip().upper()
    return country if re.fullmatch(r"[A-Z]{2}", country) else None

def lookup_ip_country(country):
    # Kept as a small validator for the platform-provided ISO country code.
    return country if isinstance(country, str) and re.fullmatch(r"[A-Z]{2}", country) else None

WALLET_COUNTRY_MINI_APP_HTML = """<!doctype html><html lang="en" dir="ltr"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>TopReach - Country confirmation</title><script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box}
html,body{margin:0;min-height:100%;font-family:Arial,sans-serif;background:#111827;color:#f9fafb}
body{min-height:100vh}
#app{min-height:100vh;display:grid;place-items:center;padding:24px;text-align:center}
#app h2{color:#fbbf24}
#countryModal{position:fixed;inset:0;z-index:999999;background:rgba(3,7,18,.97);display:flex;align-items:center;justify-content:center;padding:22px;padding-top:calc(22px + env(safe-area-inset-top));padding-bottom:calc(22px + env(safe-area-inset-bottom))}
.modal-card{width:min(100%,440px);background:#1f2937;border:1px solid #475569;border-radius:24px;padding:30px 24px;box-shadow:0 24px 80px rgba(0,0,0,.55);text-align:center}
.globe{font-size:48px;margin-bottom:12px}
h1{font-size:24px;margin:8px 0 12px;color:#fff}
p{font-size:16px;line-height:1.9;color:#d1d5db;margin:0 0 22px}
button{width:100%;border:0;border-radius:14px;padding:16px 18px;background:#fbbf24;color:#111827;font-size:17px;font-weight:700;cursor:pointer}
button:disabled{opacity:.65;cursor:wait}
#status{min-height:24px;margin-top:16px;font-size:14px;line-height:1.7;color:#fca5a5;white-space:pre-wrap}
</style></head>
<body>
<div id="app"><div><h2>TopReach</h2><p id="tagline">Your services in one place</p></div></div>
<div id="countryModal" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
 <div class="modal-card">
  <div class="globe">🌍</div>
  <h1 id="modalTitle">Confirm your account country</h1>
  <p id="modalDescription">Tap the button to automatically confirm your country and set your wallet currency before viewing services and payment methods.</p>
  <button id="confirmBtn" type="button">Confirm and continue</button>
  <div id="status" aria-live="polite"></div>
 </div>
</div>
<script>
(()=> {
 const tg=window.Telegram&&window.Telegram.WebApp;
 const modal=document.getElementById('countryModal');
 const btn=document.getElementById('confirmBtn');
 const status=document.getElementById('status');
 const telegramLanguage=String(tg&&tg.initDataUnsafe&&tg.initDataUnsafe.user&&tg.initDataUnsafe.user.language_code||'en').toLowerCase();
 const isArabic=telegramLanguage==='ar'||telegramLanguage.startsWith('ar-');
 const t=isArabic?{
  title:'تأكيد دولة حسابك',
  description:'اضغط على الزر لتأكيد الدولة تلقائيًا وتحديد عملة محفظتك الصحيحة قبل عرض الخدمات ووسائل الدفع.',
  confirm:'تأكيد ومتابعة',loading:'جارٍ التحقق...',
  checking:'يتم الآن تحديد الدولة وعملة المحفظة بأمان...',
  success:'تم تأكيد الدولة بنجاح. عملة المحفظة: ',
  done:'تم التأكيد',retry:'إعادة المحاولة',
  open:'افتح الصفحة من داخل Telegram عبر زر TopReach.',
  invalid:'بيانات Telegram غير صالحة أو انتهت صلاحيتها. افتح الصفحة من البوت مرة أخرى.',
  unavailable:'تعذر تحديد الدولة من اتصال موثوق. لم يتم تغيير عملة محفظتك؛ حاول مرة أخرى.',
  failed:'تعذر إكمال التحقق. حاول مرة أخرى.',
  unexpected:'خطأ غير متوقع'
 }:{
  title:'Confirm your account country',
  description:'Tap the button to automatically confirm your country and set your wallet currency before viewing services and payment methods.',
  confirm:'Confirm and continue',loading:'Verifying...',
  checking:'Securely detecting your country and wallet currency...',
  success:'Country confirmed successfully. Wallet currency: ',
  done:'Confirmed',retry:'Try again',
  open:'Please open this page inside Telegram using the TopReach button.',
  invalid:'Your Telegram session is invalid or expired. Please reopen this page from the bot.',
  unavailable:'We could not determine your country from a trusted connection. Your wallet currency was not changed. Please try again.',
  failed:'Verification could not be completed. Please try again.',
  unexpected:'Unexpected error'
 };
 document.documentElement.lang=isArabic?'ar':'en';
 document.documentElement.dir=isArabic?'rtl':'ltr';
 document.title=isArabic?'TopReach - تأكيد الدولة':'TopReach - Country confirmation';
 document.getElementById('tagline').textContent=isArabic?'خدماتك في مكان واحد':'Your services in one place';
 document.getElementById('modalTitle').textContent=t.title;
 document.getElementById('modalDescription').textContent=t.description;
 btn.textContent=t.confirm;
 if(tg){tg.ready();tg.expand();}
 function translatedError(message){
  const m=String(message||'');
  if(/بيانات Telegram غير صالحة|انتهت صلاحيتها/.test(m))return t.invalid;
  if(/تعذر تحديد الدولة من اتصال موثوق/.test(m))return t.unavailable;
  return t.failed;
 }
 async function verify(){
  if(!tg||!tg.initData){status.textContent=t.open;return;}
  btn.disabled=true;
  btn.textContent=t.loading;
  status.style.color='#fcd34d';
  status.textContent=t.checking;
  try{
   const response=await fetch('/wallet-country',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({initData:tg.initData})});
   const data=await response.json();
   if(!response.ok||!data.ok)throw new Error(data.message||'verification_failed');
   status.style.color='#86efac';
   status.textContent=t.success+data.currency;
   btn.textContent=t.done;
   setTimeout(()=>{modal.style.display='none';if(tg&&typeof tg.close==='function')tg.close();},850);
  }catch(error){
   status.style.color='#fca5a5';
   status.textContent=isArabic?'تعذر إكمال التحقق: '+(error.message||t.unexpected)+' — اضغط لإعادة المحاولة.':translatedError(error.message);
   btn.disabled=false;
   btn.textContent=t.retry;
  }
 }
 btn.addEventListener('click',verify);
})();
</script></body></html>"""

def resume_wallet_country_pending_action(uid, user):
    pending = user.pop("wallet_country_pending_action", None)
    if not isinstance(pending, dict):
        return
    save_user(user)
    try:
        cid = int(pending.get("cid", uid))
        if pending.get("type") == "callback":
            handle_cb(str(uid), cid, int(pending.get("mid", 0)), str(pending.get("data", "")))
        elif pending.get("type") == "text":
            handle_text(str(uid), cid, str(pending.get("text", "")))
    except Exception:
        print("[WALLET_COUNTRY_RESUME] unable_to_resume_pending_action", flush=True)
        traceback.print_exc()

@app.route("/wallet-country", methods=["GET", "POST"])
def wallet_country_mini_app():
    if request.method == "GET":
        return WALLET_COUNTRY_MINI_APP_HTML, 200, {"Content-Type":"text/html; charset=utf-8", "Cache-Control":"no-store"}
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok":False,"message":"بيانات الطلب غير صالحة."}), 400
    verified = verify_telegram_webapp_init_data(payload.get("initData", ""))
    if not verified:
        return jsonify({"ok":False,"message":"بيانات Telegram غير صالحة أو انتهت صلاحيتها. افتح الصفحة من البوت مرة أخرى."}), 401
    uid = verified["uid"]
    user = get_user(uid)
    if user.get("wallet_country_verified") and user.get("wallet_country") and user.get("wallet_currency") in ("EGP","USD"):
        if apply_telegram_default_language(user, verified.get("language_code")):
            save_user(user)
        resume_wallet_country_pending_action(uid, user)
        return jsonify({"ok":True,"country":user["wallet_country"],"currency":user["wallet_currency"],"already_verified":True})
    country = lookup_ip_country(vercel_client_country())
    if not country:
        return jsonify({"ok":False,"message":"تعذر تحديد الدولة من اتصال موثوق. لم يتم تغيير عملة محفظتك؛ حاول مرة أخرى."}), 503
    currency = "EGP" if country == "EG" else "USD"
    user["wallet_country"] = country
    user["wallet_country_verified"] = True
    user["wallet_currency"] = currency
    # Bot language follows Telegram's UI language, independently of country/currency.
    apply_telegram_default_language(user, verified.get("language_code"))
    user["wallet_country_verified_at"] = int(time.time())
    user["wallet_country_source"] = "vercel_ip_geoip"
    save_user(user)
    # Notify the primary admin once, only after a first successful country verification.
    try:
        if not user.get("wallet_country_admin_notified") and ADMIN_ID:
            username = str(verified.get("username") or "").strip()
            username_line = ("\n👤 Username: @" + esc(username)) if username else ""
            verified_at = int(user.get("wallet_country_verified_at") or time.time())
            verified_time = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(verified_at))
            notice = (
                "🆕 <b>مستخدم جديد أكد الدولة في TopReach</b>\n\n"
                + "🆔 Telegram ID: <code>" + esc(uid) + "</code>"
                + username_line + "\n"
                + "🌍 الدولة: <b>" + esc(country) + "</b>\n"
                + "💱 عملة المحفظة: <b>" + esc(currency) + "</b>\n"
                + "🕒 وقت التأكيد: <code>" + esc(verified_time) + "</code>\n"
                + '<a href="tg://user?id=' + esc(uid) + '">فتح حساب المستخدم</a>'
            )
            notify_response = tg("sendMessage", {
                "chat_id": str(ADMIN_ID), "text": notice, "parse_mode": "HTML",
                "disable_web_page_preview": True
            })
            notify_payload = notify_response.json() if notify_response is not None else {}
            if notify_response is not None and notify_response.status_code == 200 and notify_payload.get("ok"):
                user["wallet_country_admin_notified"] = True
                save_user(user)
            else:
                print("[COUNTRY_ADMIN_NOTIFY] Telegram delivery failed", flush=True)
    except Exception as notify_exc:
        print("[COUNTRY_ADMIN_NOTIFY] " + type(notify_exc).__name__, flush=True)
    resume_wallet_country_pending_action(uid, user)
    return jsonify({"ok":True,"country":country,"currency":currency})

ADMIN_NOTIFICATION_PREFIX = "topreach:admin:notification:event:"
# Keep retrying indefinitely, capped at one attempt per day after repeated failures.
ADMIN_NOTIFICATION_RETRY_DELAYS = (900, 1800, 3600, 7200, 14400, 28800, 43200, 86400)


def _load_admin_notification(key):
    raw = redis.get(key) if redis else None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if not raw:
        return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _save_admin_notification(key, record):
    if not redis or REDIS_DOWN:
        raise RuntimeError("Redis is unavailable; notification state cannot be persisted.")
    redis.set(key, json.dumps(record, ensure_ascii=False, separators=(",", ":")), ex=90 * 86400)


def _deliver_admin_notification(key):
    """Deliver one durable admin notification without coupling it to the business job."""
    if not redis or REDIS_DOWN:
        print("[ADMIN_NOTIFICATION_RETRY_UNAVAILABLE] redis_unavailable", flush=True)
        return False
    lock_key = key + ":lock"
    lock_token = str(time.time_ns())
    try:
        if not redis.set(lock_key, lock_token, nx=True, ex=90):
            print("[ADMIN_NOTIFICATION_ALREADY_DELIVERING]", flush=True)
            return False
        record = _load_admin_notification(key)
        if not record:
            print("[ADMIN_NOTIFICATION_RECORD_INVALID]", flush=True)
            return False
        if record.get("state") == "sent":
            return True
        now = int(time.time())
        if int(record.get("next_retry_at") or 0) > now:
            return False
        attempts = int(record.get("attempts") or 0) + 1
        record.update({"state": "sending", "attempts": attempts, "last_attempt_at": now})
        _save_admin_notification(key, record)
        print("[TELEGRAM_SEND_STARTED] notification_id=" + str(record.get("id", ""))[:16] + " attempt=" + str(attempts), flush=True)
        delivered = notify_admin_event(
            record.get("title", "TopReach notification"),
            record.get("details", ""),
            record.get("callback_data", "admin_api"),
            max_attempts=1,
            timeout=(2, 4),
        )
        if delivered:
            record.update({"state": "sent", "sent_at": int(time.time()), "next_retry_at": 0, "last_error": ""})
            _save_admin_notification(key, record)
            print("[TELEGRAM_SEND_SUCCESS] notification_id=" + str(record.get("id", ""))[:16] + " attempt=" + str(attempts), flush=True)
            return True
        delay = ADMIN_NOTIFICATION_RETRY_DELAYS[min(attempts - 1, len(ADMIN_NOTIFICATION_RETRY_DELAYS) - 1)]
        record.update({
            "state": "failed",
            "last_error": "Telegram sendMessage did not return ok=true",
            "next_retry_at": int(time.time()) + delay,
            "failed_at": int(time.time()),
        })
        _save_admin_notification(key, record)
        print("[NOTIFICATION_RETRY_SCHEDULED] notification_id={} attempt={} delay_seconds={}".format(str(record.get("id", ""))[:16], attempts, delay), flush=True)
        return False
    except Exception as exc:
        print("[ADMIN_NOTIFICATION_DELIVERY_ERROR] " + type(exc).__name__, flush=True)
        return False
    finally:
        try:
            current = redis.get(lock_key) if redis else None
            if isinstance(current, bytes):
                current = current.decode("utf-8", errors="replace")
            if str(current or "") == lock_token:
                redis.delete(lock_key)
        except Exception as exc:
            print("[ADMIN_NOTIFICATION_LOCK_RELEASE_FAILED] " + type(exc).__name__, flush=True)


def enqueue_admin_notification(operation_id, title, details, callback_data="admin_api"):
    """Persist an idempotent notification before attempting Telegram delivery."""
    operation_id = str(operation_id or "").strip()
    if not operation_id:
        print("[ADMIN_NOTIFICATION_QUEUE_FAILED] missing_operation_id", flush=True)
        return False
    if not redis or REDIS_DOWN:
        print("[ADMIN_NOTIFICATION_QUEUE_FAILED] redis_unavailable", flush=True)
        return False
    digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
    key = ADMIN_NOTIFICATION_PREFIX + digest
    record = {
        "id": digest,
        "state": "pending",
        "title": str(title or "TopReach notification"),
        "details": str(details or ""),
        "callback_data": str(callback_data or "admin_api"),
        "attempts": 0,
        "created_at": int(time.time()),
        "next_retry_at": int(time.time()),
        "last_error": "",
    }
    try:
        created = redis.set(key, json.dumps(record, ensure_ascii=False, separators=(",", ":")), nx=True, ex=90 * 86400)
        if not created:
            existing = _load_admin_notification(key)
            if existing and existing.get("state") == "sent":
                print("[ADMIN_NOTIFICATION_DUPLICATE_SUPPRESSED] notification_id=" + digest[:16], flush=True)
                return True
            if not existing:
                raise RuntimeError("Existing notification record is unreadable.")
        else:
            print("[ADMIN_NOTIFICATION_QUEUED] notification_id=" + digest[:16], flush=True)
        return _deliver_admin_notification(key)
    except Exception as exc:
        print("[ADMIN_NOTIFICATION_QUEUE_FAILED] " + type(exc).__name__, flush=True)
        return False


def process_pending_admin_notifications(limit=20):
    """Retry persisted failed notifications independently of catalog refresh execution."""
    if not redis or REDIS_DOWN:
        print("[ADMIN_NOTIFICATION_RETRY_UNAVAILABLE] redis_unavailable", flush=True)
        return {"checked": 0, "sent": 0, "pending": 0}
    cursor = 0
    checked = sent = pending = 0
    try:
        while checked < max(1, int(limit)):
            cursor, keys = redis.scan(cursor=cursor, match=ADMIN_NOTIFICATION_PREFIX + "*", count=100)
            for raw_key in keys or []:
                key = raw_key.decode("utf-8") if isinstance(raw_key, bytes) else str(raw_key)
                if key.endswith(":lock"):
                    continue
                record = _load_admin_notification(key)
                if not record or record.get("state") == "sent":
                    continue
                if int(record.get("next_retry_at") or 0) > int(time.time()):
                    pending += 1
                    continue
                checked += 1
                if _deliver_admin_notification(key):
                    sent += 1
                else:
                    pending += 1
                if checked >= max(1, int(limit)):
                    break
            if int(cursor) == 0:
                break
        print("[ADMIN_NOTIFICATION_RETRY_SCAN] checked={} sent={} pending={}".format(checked, sent, pending), flush=True)
        return {"checked": checked, "sent": sent, "pending": pending}
    except Exception as exc:
        print("[ADMIN_NOTIFICATION_RETRY_SCAN_FAILED] " + type(exc).__name__, flush=True)
        return {"checked": checked, "sent": sent, "pending": pending, "error": type(exc).__name__}


def admin_notification_is_persisted(operation_id):
    """Distinguish a queued-but-undelivered alert from a failure to persist it."""
    operation_id = str(operation_id or "").strip()
    if not operation_id or not redis or REDIS_DOWN:
        return False
    digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
    record = _load_admin_notification(ADMIN_NOTIFICATION_PREFIX + digest)
    return bool(record and record.get("state") in ("pending", "sending", "failed", "sent"))


def send_supplier_refresh_alert(operation_id, title, details):
    """Queue the refresh result durably, then attempt immediate Telegram delivery."""
    return enqueue_admin_notification(operation_id, title, details, "admin_api")


def run_supplier_catalog_refresh(operation_id=None, source='manual'):
    """Refresh USD/EGP and the live SMMKK catalog as one verified operation."""
    recover_database_connection()
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة؛ لم يبدأ التحديث.")
    # Validate the live supplier response before changing FX settings or any
    # locally stored service prices. A provider outage must not partially refresh FX.
    result = supplier_request("services")
    if not isinstance(result, list) or not result:
        raise ValueError("استجابة قائمة الخدمات فارغة أو غير صالحة.")
    clean, seen_ids = [], set()
    invalid_limits = invalid_rows = 0
    for row in result:
        if not isinstance(row, dict) or not row.get("service"):
            invalid_rows += 1
            continue
        sid = str(row.get("service") or "").strip()
        if not sid or sid in seen_ids:
            invalid_rows += 1
            continue
        seen_ids.add(sid)
        try:
            minimum_f, maximum_f, rate_f = float(row.get("min")), float(row.get("max")), float(row.get("rate"))
            if not minimum_f.is_integer() or not maximum_f.is_integer() or minimum_f < 1 or maximum_f < minimum_f or rate_f <= 0:
                raise ValueError("Invalid supplier service fields")
        except (TypeError, ValueError, OverflowError):
            invalid_limits += 1
            continue
        entry = {
            "service": sid, "name": str(row.get("name") or ""),
            "type": str(row.get("type") or ""), "category": str(row.get("category") or ""),
            "description": supplier_service_description(row), "rate": str(row.get("rate")),
            "min": int(minimum_f), "max": int(maximum_f),
            "refill": bool(row.get("refill", False)), "cancel": bool(row.get("cancel", False)),
        }
        average_time = str(row.get("average_time") or "").strip()
        if average_time:
            entry["average_time"] = average_time
        clean.append(entry)
    if not clean or invalid_limits or invalid_rows:
        raise ValueError("قائمة المورد غير مكتملة أو تحتوي بيانات غير صالحة ({} حدود/أسعار غير صحيحة، {} صفوف غير صالحة أو مكررة). لم يتم استبدال قائمة الخدمات المحفوظة.".format(invalid_limits, invalid_rows))
    fx_ok, fx_error = refresh_usd_egp(force=True, recalculate=False)
    if not fx_ok:
        raise RuntimeError("تعذر تحديث سعر USD/EGP: " + str(fx_error or "مصدر الصرف غير متاح"))
    cfg = supplier_cfg()
    fx_rate = float(cfg.get("usd_egp", 0) or 0)
    if fx_rate <= 0:
        raise RuntimeError("لا يوجد سعر USD/EGP صالح؛ تعذر استيراد الخدمات بأمان.")
    save_supplier_catalog(clean)
    cfg = supplier_cfg()
    cfg["services_fetched_at"] = int(time.time())
    cfg["services_invalid_limits"] = 0
    save_supplier_cfg(cfg)
    if REDIS_DOWN:
        raise RuntimeError("تعذر حفظ بيانات الكتالوج الجديدة في قاعدة البيانات.")
    sync_report = import_all_supplier_services()
    added, skipped, _margin, activated, _total, price_updated, _linked, removed_count, refunded_count = sync_report
    finished_at = int(time.time())
    report = {
        "last_success_at": finished_at,
        "last_success_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(finished_at)),
        "usd_egp": fx_rate, "services_fetched": len(clean), "added": added,
        "updated_or_activated": activated, "price_updated": price_updated,
        "removed": removed_count, "refunded": refunded_count, "skipped": skipped,
    }
    db_set_strict("topreach:supplier:catalog_refresh:last_success", report)
    details = (
        "🕒 وقت التنفيذ: <code>{}</code>\n"
        "💱 سعر الدولار: <b>{:.4f} EGP</b>\n"
        "📥 خدمات تم جلبها: <b>{}</b>\n"
        "🆕 خدمات جديدة: <b>{}</b>\n"
        "♻️ خدمات تم تحديثها/تفعيلها: <b>{}</b>\n"
        "💰 أسعار بيع تم تحديثها: <b>{}</b>\n"
        "🗑 خدمات لم تعد موجودة: <b>{}</b>\n"
        "↩️ طلبات معلقة تم استردادها: <b>{}</b>\n"
        "⏭ خدمات مستبعدة: <b>{}</b>"
    ).format(report["last_success_at_utc"], fx_rate, len(clean), added, activated, price_updated, removed_count, refunded_count, skipped)
    report["notification_sent"] = bool(send_supplier_refresh_alert(
        operation_id,
        "✅ اكتمل تحديث الخدمات وسعر الدولار ({})".format("تلقائي عبر QStash" if source == "qstash" else "يدوي"),
        "حالة التحديث: <b>ناجح</b>\n" + details
    ))
    db_set_strict("topreach:supplier:catalog_refresh:last_success", report)
    return report


def run_supplier_catalog_refresh_locked(source="qstash", operation_id=None):
    """Serialize scheduled and manual refreshes with a Redis lease."""
    if not redis or REDIS_DOWN:
        raise RuntimeError("قاعدة البيانات غير متاحة.")
    lock_key = "topreach:locks:supplier_catalog_refresh"
    lock_token = str(time.time_ns())
    acquired = redis.set(lock_key, lock_token, ex=1800, nx=True)
    if not acquired:
        raise RuntimeError("يوجد تحديث آخر قيد التنفيذ؛ أعد المحاولة بعد انتهائه.")
    try:
        if not operation_id:
            operation_id = "{}:{}".format(source, time.time_ns())
        report = run_supplier_catalog_refresh(operation_id=operation_id, source=source)
        report["source"] = source
        return report
    finally:
        try:
            current = redis.get(lock_key)
            if isinstance(current, bytes):
                current = current.decode("utf-8")
            if str(current or "") == lock_token:
                redis.delete(lock_key)
        except Exception:
            print("[SUPPLIER_CATALOG_REFRESH_LOCK_RELEASE] failed", flush=True)


def qstash_api_base():
    """Use the regional QStash API URL configured by Upstash when present."""
    value = os.environ.get("QSTASH_URL", "https://qstash.upstash.io").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise RuntimeError("QSTASH_URL يجب أن يكون رابط HTTPS صالحًا.")
    return value


def qstash_worker_url():
    value = os.environ.get("QSTASH_WORKER_URL", "").strip()
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise RuntimeError("QSTASH_WORKER_URL يجب أن يكون رابط HTTPS كاملًا لنقطة /qstash-supplier-refresh.")
    if not parsed.path.rstrip("/").endswith("/qstash-supplier-refresh"):
        raise RuntimeError("QSTASH_WORKER_URL يجب أن ينتهي بالمسار /qstash-supplier-refresh.")
    return value.rstrip("/")


def qstash_destination(path):
    base = urlparse(qstash_worker_url())
    return base.scheme + "://" + base.netloc + "/" + str(path).strip("/")


def verify_qstash_request(path):
    current_key = os.environ.get("QSTASH_CURRENT_SIGNING_KEY", "").strip()
    next_key = os.environ.get("QSTASH_NEXT_SIGNING_KEY", "").strip()
    signature = request.headers.get("Upstash-Signature", "").strip()
    if not current_key or not next_key or not signature:
        print("[QSTASH_SIGNATURE_VERIFY] missing_credentials_or_header current_key={} next_key={} signature={}".format(
            bool(current_key), bool(next_key), bool(signature)), flush=True)
        return False
    try:
        from qstash import Receiver
        receiver = Receiver(current_signing_key=current_key, next_signing_key=next_key)
        raw_body = request.get_data(cache=True, as_text=True)

        # QStash signs the exact destination URL in the JWT "sub" claim.
        # Prefer the configured schedule URL, but also check the actual public
        # request URLs so a previously configured Vercel alias remains verifiable.
        candidates = []
        try:
            candidates.append(qstash_destination(path))
        except Exception as url_exc:
            print("[QSTASH_SIGNATURE_URL_CONFIG_ERROR] " + type(url_exc).__name__, flush=True)
        for candidate in (request.url, request.base_url):
            if candidate and candidate not in candidates:
                candidates.append(candidate)

        failure_types = []
        for candidate in candidates:
            try:
                receiver.verify(body=raw_body, signature=signature, url=candidate)
                print("[QSTASH_SIGNATURE_VERIFIED] url_source={}".format(
                    "configured" if candidate == candidates[0] else "incoming_request"), flush=True)
                return True
            except Exception as verify_exc:
                failure_types.append(type(verify_exc).__name__)

        print("[QSTASH_SIGNATURE_REJECTED] checked_url_candidates={} failure_types={} request_host={} request_path={}".format(
            len(candidates), ",".join(sorted(set(failure_types)))[:160], request.host[:120], request.path[:160]), flush=True)
        return False
    except Exception as exc:
        print("[QSTASH_SIGNATURE_VERIFY] " + type(exc).__name__, flush=True)
        return False


def publish_qstash_test():
    """Publish a one-off signed QStash delivery to test the real catalog worker path."""
    token = os.environ.get("QSTASH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("متغير QSTASH_TOKEN غير محفوظ في Production.")
    destination = qstash_worker_url()
    response = requests.post(
        qstash_api_base() + "/v2/publish/" + quote(destination, safe=":/"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "Upstash-Retries": "5"},
        json={"job": "topreach_supplier_catalog_and_fx_refresh", "test": True},
        timeout=(5, 20),
    )
    if not response.ok:
        raise RuntimeError("QStash رفض إرسال الاختبار: HTTP {}".format(response.status_code))
    payload = response.json()
    message_id = str(payload.get("messageId") or payload.get("message_id") or "").strip()
    if not message_id:
        raise RuntimeError("QStash لم يرجع Message ID للاختبار.")
    return message_id


def ensure_qstash_schedule():
    """Create/update and verify all recurring TopReach jobs on QStash."""
    token = os.environ.get("QSTASH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("متغير QSTASH_TOKEN غير محفوظ في Production.")
    jobs = [
        ("topreach-supplier-fx-refresh-v1", "0 */6 * * *", qstash_destination("/qstash-supplier-refresh"), "topreach_supplier_catalog_and_fx_refresh"),
        ("topreach-supplier-status-sync-v1", "*/15 * * * *", qstash_destination("/qstash-supplier-status-sync"), "topreach_supplier_status_sync"),
        ("topreach-account-market-escrow-release-v1", "*/15 * * * *", qstash_destination("/qstash-account-market-escrow-release"), "topreach_account_market_escrow_release"),
    ]
    api = qstash_api_base()
    for schedule_id, cron, destination, job_name in jobs:
        response = requests.post(
            api + "/v2/schedules/" + quote(destination, safe=":/"),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                     "Upstash-Cron": cron, "Upstash-Schedule-Id": schedule_id, "Upstash-Retries": "5"},
            json={"job": job_name}, timeout=(5, 20),
        )
        if not response.ok:
            raise RuntimeError("QStash رفض إعداد {}: HTTP {}".format(schedule_id, response.status_code))
    verify = requests.get(api + "/v2/schedules", headers={"Authorization": "Bearer " + token}, timeout=(5, 20))
    if not verify.ok:
        raise RuntimeError("تعذر التحقق من الجداول داخل QStash: HTTP {}".format(verify.status_code))
    payload = verify.json()
    schedules = payload if isinstance(payload, list) else payload.get("schedules", []) if isinstance(payload, dict) else []
    for schedule_id, cron, destination, _job_name in jobs:
        matched = next((item for item in schedules if isinstance(item, dict)
            and str(item.get("scheduleId") or item.get("schedule_id") or "") == schedule_id), None)
        if not matched:
            raise RuntimeError("لم تظهر الجدولة {} في قائمة QStash.".format(schedule_id))
        if str(matched.get("cron") or "").strip() != cron:
            raise RuntimeError("توقيت الجدولة {} لا يطابق المطلوب.".format(schedule_id))
        if str(matched.get("destination") or "").rstrip("/") != destination:
            raise RuntimeError("وجهة الجدولة {} غير صحيحة.".format(schedule_id))
        if matched.get("isPaused") is True:
            raise RuntimeError("الجدولة {} متوقفة مؤقتًا.".format(schedule_id))
    return {"schedule_id": "3 QStash schedules verified",
            "cron": "FX/catalog: 0 */6 * * * | Status/escrow: */15 * * * *",
            "destination": "3 signed TopReach worker endpoints"}


@app.route("/qstash-supplier-refresh", methods=["POST"])
def qstash_supplier_refresh_endpoint():
    if not verify_qstash_request("/qstash-supplier-refresh"):
        auth_failure = {
            "source": "qstash",
            "status": "signature_rejected",
            "failed_at": int(time.time()),
            "failed_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        }
        try:
            db_set_strict("topreach:supplier:catalog_refresh:last_auth_failure", auth_failure)
        except Exception as status_exc:
            print("[QSTASH_SUPPLIER_REFRESH_AUTH_STATUS_WRITE_FAILED] " + type(status_exc).__name__, flush=True)
        print("[QSTASH_SUPPLIER_REFRESH_AUTH_FAILED] invalid signature", flush=True)
        return jsonify({"ok": False, "error": "invalid_qstash_signature"}), 401
    attempt_key = "topreach:supplier:catalog_refresh:last_attempt"
    qstash_message_id = str(request.headers.get("Upstash-Message-Id") or request.headers.get("Upstash-Message-ID") or "").strip()
    if not qstash_message_id:
        qstash_message_id = "qstash-fallback:" + hashlib.sha256(request.get_data(cache=True)).hexdigest()
    operation_id = "qstash:" + qstash_message_id
    started_at = int(time.time())
    attempt = {"source": "qstash", "operation_id_hash": hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:16], "status": "running", "started_at": started_at,
               "started_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(started_at))}
    try:
        db_set_strict(attempt_key, attempt)
        report = run_supplier_catalog_refresh_locked("qstash", operation_id=operation_id)
        # Telegram delivery failures are retried independently. Only retry the
        # catalog job if Redis could not durably queue the notification at all.
        if not admin_notification_is_persisted(operation_id):
            raise RuntimeError("تعذر حفظ إشعار التحديث في قائمة إعادة المحاولة؛ سيعيد QStash المحاولة.")
        finished_at = int(time.time())
        attempt.update({"status": "success", "finished_at": finished_at,
                        "finished_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(finished_at)),
                        "services_fetched": int(report.get("services_fetched", 0) or 0),
                        "notification_sent": bool(report.get("notification_sent", False))})
        db_set_strict(attempt_key, attempt)
        print("[QSTASH_SUPPLIER_REFRESH_SUCCESS] services={} notification_queued_or_sent={}".format(
            attempt["services_fetched"], attempt["notification_sent"]), flush=True)
        return jsonify({"ok": True, **report}), 200
    except Exception as exc:
        failed_at = int(time.time())
        attempt.update({"status": "failed", "finished_at": failed_at,
                        "finished_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(failed_at)),
                        "error_type": type(exc).__name__, "error": str(exc)[:350]})
        try:
            db_set_strict(attempt_key, attempt)
        except Exception as status_exc:
            print("[QSTASH_SUPPLIER_REFRESH_STATUS_WRITE_FAILED] " + type(status_exc).__name__, flush=True)
        print("[QSTASH_SUPPLIER_REFRESH_FAILED] {}: {}".format(type(exc).__name__, str(exc)[:350]), flush=True)
        try:
            send_supplier_refresh_alert(
                operation_id + ":failure",
                "❌ فشل تحديث الخدمات وسعر الدولار عبر QStash",
                "حالة التحديث: <b>فشل</b>\nالجزء المتعذر: تحديث سعر الصرف أو مزامنة الخدمات.\nالسبب: <code>{}</code>".format(esc(str(exc)[:250]))
            )
        except Exception as notify_exc:
            print("[QSTASH_SUPPLIER_REFRESH_FAILURE_ALERT_FAILED] " + type(notify_exc).__name__, flush=True)
        return jsonify({"ok": False, "error": type(exc).__name__}), 503

@app.route("/qstash-supplier-status-sync", methods=["POST"])
def qstash_supplier_status_sync_endpoint():
    if not verify_qstash_request("/qstash-supplier-status-sync"):
        return jsonify({"ok": False, "error": "invalid_qstash_signature"}), 401
    notification_retry = process_pending_admin_notifications(limit=3)
    try:
        result = run_smmkk_status_sync()
        if not isinstance(result, dict) or result.get("ok") is False:
            raise RuntimeError("Supplier status synchronization did not complete.")
        return jsonify({"ok": True, "notification_retry": notification_retry, **result}), 200
    except Exception as exc:
        print("[QSTASH_SUPPLIER_STATUS_SYNC_FAILED] " + type(exc).__name__, flush=True)
        try:
            notify_admin_event("❌ فشلت مزامنة حالات الطلبات عبر QStash",
                "سيعيد QStash المحاولة تلقائيًا.\nالسبب: <code>{}</code>".format(esc(str(exc)[:250])),
                "admin_orders")
        except Exception:
            pass
        return jsonify({"ok": False, "error": type(exc).__name__}), 503


@app.route("/qstash-account-market-escrow-release", methods=["POST"])
def qstash_account_market_escrow_release_endpoint():
    if not verify_qstash_request("/qstash-account-market-escrow-release"):
        return jsonify({"ok": False, "error": "invalid_qstash_signature"}), 401
    if not redis or REDIS_DOWN:
        return jsonify({"ok": False, "error": "database_unavailable"}), 503
    lock_key = "topreach:locks:account_market_escrow_release"
    lock_token = str(time.time_ns())
    try:
        if not redis.set(lock_key, lock_token, ex=300, nx=True):
            return jsonify({"ok": False, "error": "escrow_release_already_running"}), 503
        released = account_market.release_due()
        return jsonify({"ok": True, "released": released, "count": len(released)}), 200
    except Exception as exc:
        print("[QSTASH_ACCOUNT_MARKET_ESCROW_FAILED] " + type(exc).__name__, flush=True)
        try:
            notify_admin_event("❌ فشلت تسوية مستحقات سوق الحسابات عبر QStash",
                "سيعيد QStash المحاولة تلقائيًا.\nالسبب: <code>{}</code>".format(esc(str(exc)[:250])),
                "market_admin")
        except Exception:
            pass
        return jsonify({"ok": False, "error": type(exc).__name__}), 503
    finally:
        try:
            current = redis.get(lock_key)
            if isinstance(current, bytes):
                current = current.decode("utf-8")
            if str(current or "") == lock_token:
                redis.delete(lock_key)
        except Exception:
            print("[QSTASH_ESCROW_LOCK_RELEASE] failed", flush=True)


@app.route("/supplier-status-sync", methods=["GET"])
def supplier_status_sync_endpoint():
    expected = CRON_SECRET.strip()
    supplied = request.headers.get("Authorization", "")
    if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        result = run_smmkk_status_sync()
        return jsonify(result), 200
    except Exception as exc:
        print("[SUPPLIER_SYNC_FATAL] " + type(exc).__name__, flush=True)
        return jsonify({"ok": False, "error": "sync_failed"}), 503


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
                # Use the stable production alias, not a one-off deployment hostname.
                # Only the production deployment built from main may change Telegram's webhook.
                registered_webhook = str(info.get("url", "")).strip().lower()
                target_host = "topreach-bot-pied.vercel.app"  # Verified current Production domain for this Vercel project.
                is_production_main = (
                    os.environ.get("VERCEL_ENV", "").strip().lower() == "production"
                    and os.environ.get("VERCEL_GIT_COMMIT_REF", "").strip() == "main"
                )
                result["webhook_points_to_this_deployment"] = bool(
                    registered_webhook.startswith("https://" + target_host + "/")
                )
                if (
                    not result["webhook_points_to_this_deployment"]
                    and is_production_main
                    and WEBHOOK_SECRET
                    and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", WEBHOOK_SECRET)
                ):
                    try:
                        hook_response = TG_SESSION.post(
                            f"{API}/setWebhook",
                            data={
                                "url": f"https://{target_host}/webhook",
                                "secret_token": WEBHOOK_SECRET,
                            },
                            timeout=(3, 10),
                        )
                        hook_data = hook_response.json() if hook_response.headers.get("content-type", "").lower().startswith("application/json") else {}
                        result["webhook_activation_attempted"] = True
                        result["webhook_activation_ok"] = bool(hook_response.ok and hook_data.get("ok"))
                        if result["webhook_activation_ok"]:
                            result["webhook_points_to_this_deployment"] = True
                    except Exception:
                        result["webhook_activation_attempted"] = True
                        result["webhook_activation_ok"] = False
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
    recover_database_connection()
    try:
        handle(upd)
    except Exception as exc:
        # Keep the customer response generic; send a secret-safe diagnostic to the admin.
        print("[WEBHOOK_ERROR] Telegram update processing failed", flush=True)
        traceback.print_exc()
        try:
            update_kind = "callback_query" if "callback_query" in upd else "message" if "message" in upd else "unknown"
            source = upd.get(update_kind) if update_kind != "unknown" else {}
            source = source if isinstance(source, dict) else {}
            actor = source.get("from") if isinstance(source.get("from"), dict) else {}
            uid = str(actor.get("id") or "unknown")
            frames = traceback.extract_tb(exc.__traceback__)
            locations = " -> ".join(
                f"{frame.name}:{frame.lineno}" for frame in frames[-6:]
            ) or "unavailable"
            error_detail = str(exc) or "(no exception message)"
            for secret in (BOT_TOKEN, UPSTASH_TOKEN, WEBHOOK_SECRET, UPSTASH_URL):
                if secret:
                    error_detail = error_detail.replace(secret, "[REDACTED]")
            error_detail = " ".join(error_detail.split())[:700]
            diagnostic = (
                "🚨 <b>TopReach runtime error</b>\\n"
                f"Type: <code>{esc(type(exc).__name__)}</code>\\n"
                f"Update: <code>{esc(update_kind)}</code>\\n"
                f"User ID: <code>{esc(uid)}</code>\\n"
                f"Location: <code>{esc(locations)[:900]}</code>\\n"
                f"Error: <code>{esc(error_detail)}</code>"
            )
            if ADMIN_ID:
                send(str(ADMIN_ID), diagnostic)
        except Exception:
            print("[WEBHOOK_ERROR] Failed to send admin diagnostic", flush=True)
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
@log_slow("webhook_update_total")
def handle(upd):
    # Telegram language is the default for every new/returning user; preserve manual bot-language choices.
    telegram_user = (upd.get("callback_query") or {}).get("from") or (upd.get("message") or {}).get("from") or {}
    telegram_uid = str(telegram_user.get("id") or "")
    if telegram_uid.isdigit():
        language_user = get_user(telegram_uid)
        received_language = telegram_user.get("language_code")
        language_changed = apply_telegram_default_language(language_user, received_language)
        language_user["last_telegram_language_code"] = str(received_language or "missing")
        language_user["last_telegram_language_seen_at"] = int(time.time())
        # Telegram language telemetry is non-critical. Never block menu/callback
        # handling when Redis is already unavailable; keep the in-process snapshot.
        user_key = f"topreach:user:{telegram_uid}"
        if redis and not REDIS_DOWN:
            save_user(language_user)
        else:
            MEM[user_key] = language_user
            MEM_TS[user_key] = time.monotonic()
            print("[TG_LANGUAGE] persistence skipped: database unavailable", flush=True)
        print(
            "[TG_LANGUAGE] "
            + "telegram_language=" + str(received_language or "missing")
            + " resolved=" + str(language_user.get("language") or "unset")
            + " source=" + str(language_user.get("language_source") or "unset")
            + " manual_override=" + str(language_user.get("language_source") == "user"),
            flush=True,
        )
    if "web_app_data" in upd.get("message", {}):
        m = upd["message"]; uid = str(m["from"]["id"]); cid = m["chat"]["id"]
        user = get_user(uid)
        prompt_mid = user.pop("wallet_country_prompt_message_id", None)
        save_user(user)
        if prompt_mid:
            tg("deleteMessage", {"chat_id":cid,"message_id":int(prompt_mid)})
        return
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
        if m.get("photo"):
            photos = m.get("photo") or []
            photo_id = str(photos[-1].get("file_id") or "") if photos else ""
            st = get_state(uid)
            if st.get("step") == "binance_proof":
                if not photo_id:
                    send(cid,"❌ لم أتمكن من قراءة الصورة. ابعتها مرة تانية.")
                    return
                if not has_verified_wallet_country(uid) or st.get("currency") != user_currency(uid):
                    clear_state(uid); send(cid,"❌ تحقق الدولة غير صالح. أعد التحقق قبل الشحن.")
                    return
                proof_key=__import__("hashlib").sha256(photo_id.encode("utf-8")).hexdigest()
                tobj={"uid":uid,"amount":round(float(st["amount"]),2),"currency":st["currency"],"method":"Binance","proof_file_id":photo_id,"proof_caption":str(m.get("caption") or "")[:300],"status":"pending","created_at":int(time.time())}
                created=create_topup_atomic(tobj,"binance:"+uid+":"+proof_key,unique_reference="binance:"+proof_key)
                if not created.get("ok"):
                    send(cid,"❌ الصورة مسجلة بالفعل أو تعذر تسجيل الطلب. لم يتم إنشاء طلب مكرر.")
                    return
                tobj=created["topup"]
                if created.get("duplicate"):
                    send(cid,f"✅ طلب الشحن #{tobj['no']} مسجل بالفعل.")
                    return
                clear_state(uid)
                send(cid,f"⏳ تم استلام صورة إثبات Binance للطلب #{tobj['no']} بقيمة {tobj['amount']:.2f} {tobj['currency']}. سيتم مراجعتها يدويًا قبل إضافة الرصيد.")
                notify_admin_event(
                    "🟡 طلب شحن Binance جديد بانتظار المراجعة",
                    f"رقم الشحن: <b>#{esc(tobj.get('no'))}</b>\nالعميل: <code>{esc(uid)}</code>\nالمبلغ: <b>{esc(tobj.get('amount'))} {esc(tobj.get('currency'))}</b>\nإثبات التحويل مرفق في رسالة الشحن.",
                    "admin_topup",
                )
                tg("sendPhoto",{"chat_id":str(ADMIN_ID),"photo":photo_id,"caption":f"🟡 طلب Binance #{tobj['no']}\nالعميل: {uid}\nالمبلغ: {tobj['amount']:.2f} {tobj['currency']}\nراجع الصورة ثم وافق أو ارفض من طلبات الشحن.","reply_markup":{"inline_keyboard":[[{"text":"فتح طلبات الشحن","callback_data":"admin_topup"}]]}})
            else:
                send(cid,"وصلت الصورة. لرفع إثبات Binance، ابدأ طلب الشحن أولًا من زر شحن الرصيد.")
            return
        if text.strip() == "/marketcheck":
            if not is_admin(uid):
                send(cid, "❌ الأمر ده متاح للأدمن الرئيسي فقط.")
            else:
                # Admin-only marketplace diagnostics. Never expose secret values.
                encryption_secret = str(os.environ.get("TOPREACH_ENCRYPTION_SECRET") or "").strip()
                cron_secret = str(os.environ.get("CRON_SECRET") or "").strip()
                payouts_value = str(os.environ.get("ACCOUNT_MARKET_PAYOUTS_ENABLED") or "").strip().lower()
                try:
                    import importlib.util
                    cryptography_available = importlib.util.find_spec("cryptography") is not None
                except Exception:
                    cryptography_available = False
                diag = (
                    "🔎 <b>TopReach Account Market Diagnostics</b>\n\n"
                    + "Encryption secret present: <code>" + ("YES" if encryption_secret else "NO") + "</code>\n"
                    + "Encryption secret length: <code>" + str(len(encryption_secret)) + "</code>\n"
                    + "Cryptography package available: <code>" + ("YES" if cryptography_available else "NO") + "</code>\n"
                    + "Encryption check: <code>" + ("READY" if account_market.encryption_ready() else "NOT READY") + "</code>\n"
                    + "CRON_SECRET present: <code>" + ("YES" if cron_secret else "NO") + "</code>\n"
                    + "Settlement check: <code>" + ("READY" if account_market.settlement_ready() else "NOT READY") + "</code>\n"
                    + "Payout setting recognized: <code>" + ("YES" if payouts_value in ("1", "true", "yes") else "NO") + "</code>\n"
                    + "Payout check: <code>" + ("READY" if account_market.payout_ready() else "NOT READY") + "</code>\n\n"
                    + "VERCEL_ENV: <code>" + esc(os.environ.get("VERCEL_ENV") or "unset") + "</code>\n"
                    + "VERCEL_URL: <code>" + esc(os.environ.get("VERCEL_URL") or "unset") + "</code>\n"
                    + "GIT_COMMIT: <code>" + esc((os.environ.get("VERCEL_GIT_COMMIT_SHA") or "unset")[:12]) + "</code>\n"
                    + "GIT_BRANCH: <code>" + esc(os.environ.get("VERCEL_GIT_COMMIT_REF") or "unset") + "</code>\n\n"
                    + "لم يتم عرض أي قيمة سرية أو تعديل أي إعداد."
                )
                send(cid, diag)
            return
        if text.strip() == "/netcheck":
            if not is_admin(uid):
                send(cid, "❌ الأمر ده متاح للأدمن الرئيسي فقط.")
            else:
                # Network-only diagnostics: no Binance request and no credential access.
                region = os.environ.get("VERCEL_REGION") or "not exposed"
                deployment = os.environ.get("VERCEL_URL") or "unset"
                try:
                    ip_response = requests.get("https://api.ipify.org?format=json", timeout=(4, 8))
                    ip_response.raise_for_status()
                    egress_ip = str(ip_response.json().get("ip") or "")
                    if not re.fullmatch(r"[0-9a-fA-F:.]{3,45}", egress_ip):
                        raise RuntimeError("Unexpected public-IP response")
                    geo = None
                    geo_source = "unavailable"
                    geo_errors = []
                    geo_providers = [
                        ("ipwho.is", "https://ipwho.is/" + egress_ip),
                        ("ip-api.com", "http://ip-api.com/json/" + egress_ip + "?fields=status,country,countryCode,city,isp,org,as"),
                        ("ipapi.co", "https://ipapi.co/" + egress_ip + "/json/"),
                    ]
                    for provider_name, provider_url in geo_providers:
                        try:
                            geo_response = requests.get(provider_url, timeout=(3, 6))
                            geo_response.raise_for_status()
                            candidate = geo_response.json()
                            if provider_name == "ipwho.is":
                                if candidate.get("success") is False:
                                    raise RuntimeError(str(candidate.get("message") or "lookup failed"))
                                geo = {
                                    "country_name": candidate.get("country"),
                                    "country_code": candidate.get("country_code"),
                                    "city": candidate.get("city"),
                                    "org": (candidate.get("connection") or {}).get("isp") or (candidate.get("connection") or {}).get("org"),
                                }
                            elif provider_name == "ip-api.com":
                                if candidate.get("status") != "success":
                                    raise RuntimeError(str(candidate.get("message") or "lookup failed"))
                                geo = {
                                    "country_name": candidate.get("country"),
                                    "country_code": candidate.get("countryCode"),
                                    "city": candidate.get("city"),
                                    "org": candidate.get("isp") or candidate.get("org") or candidate.get("as"),
                                }
                            else:
                                if candidate.get("error"):
                                    raise RuntimeError(str(candidate.get("reason") or "lookup failed"))
                                geo = {
                                    "country_name": candidate.get("country_name"),
                                    "country_code": candidate.get("country_code"),
                                    "city": candidate.get("city"),
                                    "org": candidate.get("org"),
                                }
                            geo_source = provider_name
                            break
                        except Exception as geo_exc:
                            geo_errors.append(provider_name + ": " + type(geo_exc).__name__)
                    country = str((geo or {}).get("country_name") or "unknown")
                    country_code = str((geo or {}).get("country_code") or "unknown")
                    city = str((geo or {}).get("city") or "unknown")
                    org = str((geo or {}).get("org") or "unknown")
                    send(cid,
                        "🌐 <b>TopReach Server Network Diagnostics</b>\n"
                        + "VERCEL_ENV: <code>" + esc(os.environ.get("VERCEL_ENV") or "unset") + "</code>\n"
                        + "VERCEL_REGION: <code>" + esc(region) + "</code>\n"
                        + "VERCEL_URL: <code>" + esc(deployment) + "</code>\n"
                        + "Outbound public IP: <code>" + esc(egress_ip) + "</code>\n"
                        + "Detected country: <code>" + esc(country) + " (" + esc(country_code) + ")</code>\n"
                        + "Detected city: <code>" + esc(city) + "</code>\n"
                        + "Network/ISP: <code>" + esc(org)[:120] + "</code>\n"
                        + "Geo lookup source: <code>" + esc(geo_source) + "</code>\n"
                        + ("Geo lookup note: <code>" + esc(", ".join(geo_errors)) + "</code>\n" if geo_errors else "")
                        + "ده فحص شبكة فقط؛ لم يتم الاتصال بـ Binance ولم يتم الوصول للمفاتيح أو تعديلها."
                    )
                except Exception as exc:
                    send(cid,
                        "❌ تعذر استخراج بيانات شبكة السيرفر.\n"
                        + "VERCEL_REGION: <code>" + esc(region) + "</code>\n"
                        + "VERCEL_URL: <code>" + esc(deployment) + "</code>\n"
                        + "Error: <code>" + esc(type(exc).__name__ + ": " + str(exc)[:160]) + "</code>"
                    )
            return
        if text.strip() == "/binancecheck":
            if not is_admin(uid):
                send(cid, "❌ الأمر ده متاح للأدمن الرئيسي فقط.")
            else:
                # Safe runtime diagnostics: never print or return credential values.
                key_present, secret_present = binance_api_credentials_status()
                diag = (
                    "🔎 <b>Binance Runtime Diagnostics</b>\n"
                    + "VERCEL_ENV: <code>" + esc(os.environ.get("VERCEL_ENV") or "unset") + "</code>\n"
                    + "VERCEL_URL: <code>" + esc(os.environ.get("VERCEL_URL") or "unset") + "</code>\n"
                    + "GIT_COMMIT: <code>" + esc((os.environ.get("VERCEL_GIT_COMMIT_SHA") or "unset")[:12]) + "</code>\n"
                    + "Binance API Key present: <code>" + ("YES" if key_present else "NO") + "</code>\n"
                    + "Binance Secret Key present: <code>" + ("YES" if secret_present else "NO") + "</code>\n\n"
                )
                try:
                    history = binance_pay_signed_history()
                    send(cid, diag
                        + "✅ <b>Binance API connection: OK</b>\n"
                        + "تم الاتصال بسجل Binance Pay بنجاح.\n"
                        + "عدد السجلات المسترجعة: <code>" + str(len(history)) + "</code>\n"
                        + "لم يتم فحص Order ID ولم يتم إضافة أي رصيد."
                    )
                except Exception as exc:
                    detail = "{}: {}".format(type(exc).__name__, str(exc)[:240])
                    print("[BINANCE_PAY_DIAGNOSTIC] " + detail, flush=True)
                    send(cid, diag
                        + "❌ <b>Binance API connection: FAILED</b>\n"
                        + "<code>" + esc(detail) + "</code>\n"
                        + "لم يتم إجراء أي تحويل أو إضافة أي رصيد."
                    )
        elif text.startswith("/langdebug"):
            if not can_admin(uid):
                send(cid, "❌ الأمر ده متاح للأدمن والمشرفين فقط.")
            else:
                parts = text.strip().split()
                target_uid = parts[1] if len(parts) > 1 else uid
                if not target_uid.isdigit():
                    send(cid, "استخدم الأمر بالشكل ده: /langdebug USER_ID")
                else:
                    target_user = get_user(target_uid)
                    send(cid,
                        "🔎 <b>تشخيص لغة Telegram</b>\n"
                        + "User ID: <code>" + esc(target_uid) + "</code>\n"
                        + "آخر language_code وصل من Telegram: <code>" + esc(target_user.get("last_telegram_language_code") or "لا توجد بيانات") + "</code>\n"
                        + "لغة البوت الحالية: <code>" + esc(target_user.get("language") or "غير محددة") + "</code>\n"
                        + "مصدر اللغة: <code>" + esc(target_user.get("language_source") or "غير محدد") + "</code>\n"
                        + "آخر تحديث: <code>" + esc(str(target_user.get("last_telegram_language_seen_at") or "لا يوجد")) + "</code>"
                    )
        elif text.startswith("/start"):
            clear_state(uid)
            send(cid, "👋 أهلاً بيك في <b>TopReach</b>", bottom=True)
        elif text.startswith("/wipe"):
            if is_admin(uid):
                try:
                    wipe_all()
                    send(cid, "✅ تم مسح بيانات المتجر فقط. أرصدة العملاء وسجل الطلبات والشحنات محفوظة.")
                except Exception as exc:
                    send(cid, "⚠️ لم يتم مسح المتجر: " + esc(str(exc)))
            else: send(cid, "❌ انت مش أدمن.")
        elif text.startswith("/reset"):
            if is_admin(uid):
                try:
                    wipe_all()
                    send(cid, "✅ تم مسح بيانات المتجر فقط. أرصدة العملاء وسجل الطلبات والشحنات محفوظة.")
                except Exception as exc:
                    send(cid, "⚠️ لم يتم مسح المتجر: " + esc(str(exc)))
            else:
                send(cid, "❌ انت مش أدمن.")
        elif text.startswith("/admin"):
            clear_state(uid)
            if can_admin(uid): admin_panel(cid)
            else: send(cid, "❌ انت مش أدمن.")
        else: handle_text(uid, cid, text, m.get("message_id"))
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
        kb.append([{"text": "💳 تعديل أرصدة المستخدمين", "callback_data": "admin_balance_start"}])
        kb.append([{"text": "🛍 سوق الحسابات", "callback_data": "market_admin"}])
        kb.append([{"text": "👥 إحصائيات المستخدمين", "callback_data": "admin_user_stats"}])
        kb.append([{"text": "🔌 إدارة المورد و API", "callback_data": "admin_api"}])
        kb.append([{"text": "💳 إعدادات الدفع", "callback_data": "admin_payments"}])
        kb.append([{"text": "⚡ إعدادات شحناوي", "callback_data": "admin_sha7nawy"}])
        kb.append([{"text": "🟡 إعدادات Binance API", "callback_data": "admin_binance_credentials"}])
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
        response = tg("sendMessage", {"chat_id": str(target), "text": branded_text, "_skip_localization": True})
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

@log_slow("callback_screen")
def handle_cb(uid, cid, mid, data):
    # Enforce permissions at the callback handler, not only by hiding admin buttons.
    # Telegram callback_data can be forged or replayed by any user.
    if data == "admin_topup" or data.startswith(("at_ok:", "at_no:")):
        if not has_perm(uid, "topup"):
            edit(cid, mid, "❌ غير مسموح. إدارة الشحن متاحة للمشرفين المصرح لهم فقط.")
            return
    if data == "admin_orders" or data.startswith("ao_"):
        if not has_perm(uid, "orders"):
            edit(cid, mid, "❌ غير مسموح. إدارة الطلبات متاحة للمشرفين المصرح لهم فقط.")
            return
    if data == "wallet_country_start":
        if not WALLET_COUNTRY_APP_URL.startswith("https://"):
            edit(cid, mid, "⚠️ صفحة تحديد الدولة غير متاحة حاليًا. حاول لاحقًا.")
            return
        edit(cid, mid, "✅ جاري فتح صفحة تحديد الدولة...")
        tg("sendMessage", {"chat_id":cid,"text":"🌍 اضغط لفتح التحقق التلقائي، وسيتم تحديد الدولة بمجرد فتح الصفحة.","reply_markup":{"inline_keyboard":[[{"text":"فتح التحقق","web_app":{"url":WALLET_COUNTRY_APP_URL}}]]}})
        return
    if data == "wallet_country_verify":
        # Retain compatibility with old inline keyboards without reopening verification.
        body, keyboard = wallet_topup_screen(uid)
        edit(cid, mid, body, wallet_topup_methods(uid))
        return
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
    if account_market.handle_callback(uid, cid, mid, data):
        return
    if data == "admin_user_stats":
        if not is_admin(uid):
            edit(cid, mid, "❌ إحصائيات المستخدمين متاحة للأدمن الرئيسي فقط.")
            return
        raw_users = db_get("topreach:users", [])
        user_ids = list(dict.fromkeys(str(x).strip() for x in (raw_users or []) if str(x).strip().isdigit()))
        total = len(user_ids)
        egyptian = 0
        foreign = 0
        unknown = 0
        today = 0
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime, timezone, timedelta
            cairo_tz = ZoneInfo("Africa/Cairo")
        except Exception:
            from datetime import datetime, timezone, timedelta
            cairo_tz = timezone(timedelta(hours=2))
        egypt_today = datetime.now(cairo_tz).date()
        for target_uid in user_ids:
            record = db_get("topreach:user:" + target_uid, {})
            if not isinstance(record, dict):
                record = {}
            country = str(record.get("wallet_country") or "").strip().upper()
            verified = bool(record.get("wallet_country_verified"))
            if verified and country == "EG":
                egyptian += 1
            elif verified and country and country not in ("UNKNOWN", "UN"):
                foreign += 1
            else:
                unknown += 1
            try:
                created = int(record.get("created_at") or 0)
                if created > 0:
                    if datetime.fromtimestamp(created, cairo_tz).date() == egypt_today:
                        today += 1
            except Exception:
                pass
        report = (
            "👥 <b>إحصائيات مستخدمي TopReach</b>\n\n"
            + f"📊 إجمالي المستخدمين المسجلين: <b>{total}</b>\n"
            + f"🇪🇬 المستخدمون المصريون: <b>{egyptian}</b>\n"
            + f"🌍 المستخدمون الأجانب: <b>{foreign}</b>\n"
            + f"🆕 المستخدمون الجدد اليوم: <b>{today}</b>\n\n"
            + f"❔ لم يتم التحقق من دولتهم: <b>{unknown}</b>\n"
            + "ملاحظة: لا يمكن تحديد تاريخ انضمام الحسابات القديمة التي لا تحتوي على تاريخ تسجيل؛ إحصائية اليوم تعتمد على تاريخ التسجيل المحفوظ للحساب."
        )
        edit(cid, mid, report, [[{"text":"🔄 تحديث الإحصائيات","callback_data":"admin_user_stats"}], [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return
    if data == "admin_binance_credentials":
        if not is_admin(uid):
            edit(cid, mid, "❌ إعدادات Binance API متاحة للأدمن الرئيسي فقط."); return
        key_ok, secret_ok = binance_api_credentials_status()
        edit(cid, mid, "🟡 <b>إعدادات Binance API</b>\n\n"
             + "API Key: " + ("✅ محفوظ" if key_ok else "❌ غير محفوظ") + "\n"
             + "Secret Key: " + ("✅ محفوظ" if secret_ok else "❌ غير محفوظ") + "\n\n"
             + "🔒 المفاتيح لا تظهر بعد حفظها، ولا تدخل في النسخ الاحتياطية. استخدم صلاحية القراءة فقط ولا تفعّل السحب.",
             [[{"text":"✏️ إدخال / تغيير API Key","callback_data":"binance_cred_key"}],
              [{"text":"✏️ إدخال / تغيير Secret Key","callback_data":"binance_cred_secret"}],
              [{"text":"🧪 اختبار الاتصال","callback_data":"binance_cred_test"}],
              [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return
    if data in ("binance_cred_key", "binance_cred_secret"):
        if not is_admin(uid):
            edit(cid, mid, "❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        field = "key" if data == "binance_cred_key" else "secret"
        save_state(uid, {"step":"binance_credential_input", "field":field})
        edit(cid, mid, "ابعت " + ("API Key" if field == "key" else "Secret Key") + " في رسالة خاصة هنا.\nلن أعرض المفتاح بعد الحفظ.")
        return
    if data == "binance_cred_test":
        if not is_admin(uid):
            edit(cid, mid, "❌ الاختبار متاح للأدمن الرئيسي فقط."); return
        try:
            rows = binance_pay_signed_history()
            edit(cid, mid, "✅ اتصال Binance API ناجح. عدد السجلات: <code>" + str(len(rows)) + "</code>. لم يتم فحص طلب أو إضافة رصيد.",
                 [[{"text":"⬅ إعدادات Binance API","callback_data":"admin_binance_credentials"}]])
        except Exception as exc:
            # Surface only Binance's sanitized error code/message; never log credentials or signatures.
            detail = str(exc).replace("\n", " ").replace("\\r", " ")[:220]
            print("[BINANCE_ADMIN_TEST] " + type(exc).__name__ + ": " + detail, flush=True)
            edit(cid, mid, "❌ فشل الاتصال بـ Binance API.\n\n"
                 + "تفاصيل الخطأ: <code>" + esc(detail) + "</code>\n\n"
                 + "لم يتم فحص أي طلب ولم تتم إضافة أي رصيد.",
                 [[{"text":"🔁 إعادة الاختبار","callback_data":"binance_cred_test"}],
                  [{"text":"⬅ إعدادات Binance API","callback_data":"admin_binance_credentials"}]])
        return
    if data == "admin_sha7nawy":
        if not is_admin(uid):
            edit(cid,mid,"❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        public_key,secret_key=sha7nawy_credentials()
        edit(cid,mid,"⚡ <b>إعدادات بوابة شحناوي</b>\n\n"
             +"Public Key: "+("✅ محفوظ" if public_key else "❌ غير محفوظ")+"\n"
             +"Secret Key: "+("✅ محفوظ" if secret_key else "❌ غير محفوظ")
             +"\n\nالمفتاحان محفوظان سرًا ولا يتم عرض قيمتهما.",
             [[{"text":"✏️ إدخال / تغيير Public Key","callback_data":"sha7nawy_cred_public"}],
              [{"text":"✏️ إدخال / تغيير Secret Key","callback_data":"sha7nawy_cred_secret"}],
              [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return
    if data in ("sha7nawy_cred_public","sha7nawy_cred_secret"):
        if not is_admin(uid):
            edit(cid,mid,"❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        field="public" if data.endswith("public") else "secret"
        save_state(uid,{"step":"sha7nawy_credential_input","field":field})
        edit(cid,mid,"ابعت "+("Public Key" if field=="public" else "Secret Key")+" في رسالة خاصة. سيتم إخفاؤه بعد الحفظ.")
        return
    if data == "admin_payments":
        if not is_admin(uid):
            edit(cid, mid, "❌ إعدادات الدفع متاحة للأدمن الرئيسي فقط."); return
        cfg = payment_cfg()
        edit(cid, mid,
             "💳 <b>إعدادات وسائل الدفع</b>\n\n"
             f"🟡 Binance UID الحالي: <code>{esc(cfg.get('binance_uid') or 'غير محدد')}</code>\n\n"
             "معرّف الاستقبال محفوظ في إعدادات الدفع ويمكن تغييره لاحقًا. اعتماد أي شحن سيظل يدويًا بعد التحقق من وصول الأموال.",
             [[{"text":"✏️ تغيير Binance UID","callback_data":"payment_set_binance_uid"}],
              [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
        return
    if data == "payment_set_binance_uid":
        if not is_admin(uid):
            edit(cid, mid, "❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        save_state(uid, {"step":"payment_binance_uid"})
        edit(cid, mid, "ابعت Binance UID الجديد (أرقام فقط). تنبيه: صورة QR الحالية مرتبطة بالـ UID 443417596؛ تغيير UID سيوقف إرسال QR إلى أن تُحدّث الصورة المطابقة.")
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
        account["language_source"] = "user"
        save_user(account)
        edit(cid, mid,
             "✅ تم تغيير اللغة إلى العربية." if chosen == "ar" else "✅ Language changed to English.",
             [[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]])
        # Refresh the persistent reply keyboard in the selected language.
        send(cid, "🌐 اللغة / Language", bottom=True)
        return
    adm = ("admin_", "ao_filter:", "cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "cat_sections:", "cat_section_open:", "cat_sub_add:", "cat_sub_edit:", "cat_sub_del:", "ao_ok:", "ao_no:", "mplat:", "mserv:", "mdel:", "medit_", "at_ok:", "at_no:", "del:", "sub_toggle:", "svc_toggle:", "svc_input:", "medit_category:", "move_plat:", "move_sub:", "mod_", "admin_mods", "ao_view:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "ao_api_status:", "admin_profit", "admin_api", "api_", "admin_api_users", "admin_payments", "admin_binance_credentials", "binance_cred_key", "binance_cred_secret", "binance_cred_test", "payment_set_binance_uid", "api_user_toggle:", "db_backup", "db_restore_start", "db_restore_confirm", "db_restore_cancel")
    if data.startswith(adm) and data not in ("api_status", "api_generate"):
        # Supplier API credentials, FX settings, imports, and provider mode are owner-only.
        # Keep customer-facing API key callbacks available to the account owner.
        customer_api_callbacks = ("api_show", "api_hide", "api_rotate_confirm", "api_rotate_yes", "api_rotate_no")
        if data.startswith("api_") and data not in customer_api_callbacks and not is_admin(uid):
            edit(cid, mid, "❌ إعدادات المورد متاحة لمالك البوت فقط."); return
        if data.startswith(("mod_", "admin_mods", "admin_wipe", "admin_cleanup", "admin_profit", "admin_api", "admin_payments", "admin_binance_credentials", "admin_balance_", "binance_cred_key", "binance_cred_secret", "binance_cred_test", "payment_set_binance_uid", "api_user_toggle:", "db_backup", "db_restore_start", "db_restore_confirm", "db_restore_cancel")) and not is_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
        if data.startswith(("ao_ok:", "ao_no:", "ao_view:", "ao_filter:", "ao_proc:", "ao_done:", "ao_refund:", "ao_supplierid:", "ao_api_status:", "admin_orders")) and not has_perm(uid, "orders"):
            edit(cid, mid, "❌ ماعندكش صلاحية الطلبات."); return
        if data.startswith(("at_ok:", "at_no:", "admin_topup")) and not has_perm(uid, "topup"):
            edit(cid, mid, "❌ ماعندكش صلاحية الشحن."); return
        if data.startswith(("admin_products", "admin_products_page:", "mplat:", "mserv:", "mdel:", "medit_", "sub_toggle:", "svc_toggle:", "svc_input:", "admin_add", "admin_search_service", "move_plat:", "move_sub:")) and not has_perm(uid, "products"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنتجات."); return
        if data.startswith(("cat_view:", "cat_toggle:", "cat_del:", "cat_rename:", "cat_emoji:", "cat_add_new", "admin_cats", "cat_sections:", "cat_section_open:", "cat_sub_add:", "cat_sub_edit:", "cat_sub_del:")) and not has_perm(uid, "cats"):
            edit(cid, mid, "❌ ماعندكش صلاحية المنصات."); return
        if data.startswith(("admin_users",)) and not has_perm(uid, "users"):
            edit(cid, mid, "❌ ماعندكش صلاحية المستخدمين."); return
        if data.startswith(("admin_search", "admin_search_order")) and not has_perm(uid, "search"):
            edit(cid, mid, "❌ ماعندكش صلاحية البحث."); return
        if data == "admin_back" and not can_admin(uid):
            edit(cid, mid, "❌ انت مش أدمن."); return
    if data == "admin_balance_start":
        if not is_admin(uid):
            edit(cid, mid, "❌ تعديل الأرصدة متاح للأدمن الرئيسي فقط."); return
        save_state(uid, {"step": "admin_balance_user"})
        edit(cid, mid, "💳 <b>إدارة أرصدة المستخدمين</b>\n\nابعت Telegram ID للمستخدم اللي عايز تعدّل رصيده.")
        return
    if data.startswith("admin_balance_wallet:"):
        if not is_admin(uid):
            edit(cid, mid, "❌ غير مصرح."); return
        parts = data.split(":")
        if len(parts) != 2 or parts[1] not in ("topup", "earnings"):
            edit(cid, mid, "❌ اختيار المحفظة غير صالح."); return
        st = get_state(uid)
        target = str(st.get("target_uid") or "")
        if not target:
            edit(cid, mid, "❌ انتهت جلسة تعديل الرصيد. ابدأ من جديد."); return
        user = get_user(target)
        bucket = parts[1]
        label = "رصيد الشحن" if bucket == "topup" else "رصيد الأرباح"
        if bucket == "topup":
            egp, usd = wallet_balance(user, "EGP"), wallet_balance(user, "USD")
        else:
            egp, usd = earnings_balance(user, "EGP"), earnings_balance(user, "USD")
        edit(cid, mid,
             f"👤 المستخدم: <code>{esc(target)}</code>\n💳 {label}\n\n🇪🇬 EGP: <b>{egp:.2f}</b>\n🇺🇸 USD: <b>{usd:.2f}</b>\n\nاختار العملة:",
             [[{"text": "🇪🇬 EGP", "callback_data": f"admin_balance_currency:{bucket}:EGP"}, {"text": "🇺🇸 USD", "callback_data": f"admin_balance_currency:{bucket}:USD"}],
              [{"text": "⬅ رجوع لاختيار المحفظة", "callback_data": "admin_balance_start"}]])
        return
    if data.startswith("admin_balance_currency:"):
        if not is_admin(uid):
            edit(cid, mid, "❌ غير مصرح."); return
        parts = data.split(":")
        if len(parts) != 3 or parts[1] not in ("topup", "earnings") or parts[2] not in ("EGP", "USD"):
            edit(cid, mid, "❌ اختيار العملة غير صالح."); return
        st = get_state(uid)
        target = str(st.get("target_uid") or "")
        if not target:
            edit(cid, mid, "❌ انتهت جلسة تعديل الرصيد. ابدأ من جديد."); return
        st.update({"step": "admin_balance_select_op", "bucket": parts[1], "currency": parts[2]})
        save_state(uid, st)
        edit(cid, mid,
             f"👤 المستخدم: <code>{esc(target)}</code>\nالمحفظة: <b>{'رصيد الشحن' if parts[1] == 'topup' else 'رصيد الأرباح'}</b>\nالعملة: <b>{parts[2]}</b>\n\nاختار نوع العملية:",
             [[{"text": "➕ إضافة رصيد", "callback_data": "admin_balance_op:add"}, {"text": "➖ خصم رصيد", "callback_data": "admin_balance_op:deduct"}],
              [{"text": "⬅ تغيير المحفظة", "callback_data": "admin_balance_start"}]])
        return
    if data.startswith("admin_balance_op:"):
        if not is_admin(uid):
            edit(cid, mid, "❌ غير مصرح."); return
        operation = data.split(":", 1)[1]
        if operation not in ("add", "deduct"):
            edit(cid, mid, "❌ نوع العملية غير صالح."); return
        st = get_state(uid)
        if not st.get("target_uid") or st.get("bucket") not in ("topup", "earnings") or st.get("currency") not in ("EGP", "USD"):
            edit(cid, mid, "❌ انتهت جلسة تعديل الرصيد. ابدأ من جديد."); return
        st.update({"step": "admin_balance_amount", "operation": operation})
        save_state(uid, st)
        edit(cid, mid,
             f"{'➕ إضافة' if operation == 'add' else '➖ خصم'} رصيد للمستخدم <code>{esc(st.get('target_uid'))}</code>\n"
             f"المحفظة: <b>{'رصيد الشحن' if st.get('bucket') == 'topup' else 'رصيد الأرباح'}</b> | العملة: <b>{esc(st.get('currency'))}</b>\n\n"
             "ابعت المبلغ بالأرقام، مثال: <code>50</code> أو <code>25.50</code>.")
        return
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
                rows.append([{"text":f"{'🟢' if account.get('api_enabled', True) else '🔴'} {user_id} — EGP {wallet_balance(account, 'EGP'):.2f} / USD {wallet_balance(account, 'USD'):.2f}","callback_data":f"api_user_toggle:{user_id}"}])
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
        kb = customer_plats_page(0, uid)
        if not kb: edit(cid, mid, "🛒 <b>المتجر فاضي</b>"); return
        edit(cid, mid, "🏠 <b>القائمة - اختر المنصة:</b>", kb); return
    if data == "menu_topup":
        body,kb=wallet_topup_screen(uid); edit(cid,mid,body,kb); return
    elif data == "wallet_add_funds":
        edit(cid,mid,"💳 <b>اختر طريقة شحن الرصيد</b>" if user_lang(uid)!="en" else "💳 <b>Choose a top-up method</b>",wallet_topup_methods(uid)); return
    elif data == "wallet_cancel_flow":
        clear_state(uid)
        body,kb=wallet_topup_screen(uid)
        edit(cid,mid,body,kb); return
    elif data == "wallet_topup_history":
        rows=[x for x in get_list("topreach:all_topups") if str(x.get("uid"))==str(uid)]
        rows=sorted(rows,key=lambda x:int(x.get("created_at",0) or 0),reverse=True)[:10]
        if not rows: history_text="🧾 لا توجد عمليات شحن سابقة." if user_lang(uid)!="en" else "🧾 No top-up history yet."
        else: history_text="🧾 <b>سجل الشحن</b>\n\n"+"\n".join(f"• {esc(x.get('reference') or x.get('proof') or ('#'+str(x.get('no'))))} — {esc(x.get('amount'))} {esc(x.get('currency','EGP'))} — {esc(x.get('status'))}" for x in rows)
        edit(cid,mid,history_text,[[{"text":"⬅ رجوع" if user_lang(uid)!="en" else "⬅ Back","callback_data":"menu_topup","style":"primary"}]]); return
    elif data == "topup_local_info":
        edit(cid, mid, egypt_topup_unavailable_text(), [[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
    if data == "binance_deposit":
        user=get_user(uid)
        if not has_verified_wallet_country(uid):
            edit(cid,mid,"🟡 <b>شحن عبر Binance</b>\nBinance متاح للمصريين وغير المصريين، لكن لازم نتحقق من دولة حسابك أولًا لتحديد عملة المحفظة الصحيحة وحماية رصيدك. أكمل التحقق من الدولة ثم ارجع للشحن.",[[{"text":"🌍 تحقق من الدولة","callback_data":"wallet_country_verify"}],[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
        cur=user_currency(uid); save_state(uid,{"step":"binance_amount","currency":cur})
        prompt = (f"🟡 <b>Binance Pay</b>\nWallet currency: <b>{cur}</b>\n\nEnter the amount you want to add to your wallet in {cur}." if user_lang(uid) == "en" else f"🟡 <b>شحن عبر Binance</b>\nعملة محفظتك: <b>{cur}</b>\n\nاكتب المبلغ اللي عايز تشحنه في محفظتك بعملة {cur}.")
        edit(cid,mid,prompt,[[{"text":"⬅ Cancel" if user_lang(uid) == "en" else "⬅ إلغاء","callback_data":"menu_topup"}]])
        return
    if data == "menu_orders":
        account = get_user(uid)
        pending = [x for x in get_list("topreach:pending_orders") if str(x.get("uid")) == str(uid)]
        txt = ""
        if pending:
            txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- #{esc(x.get('no'))} {esc(localized_catalog_text(x.get('name','خدمة'), user_lang(uid), 'Service' if user_lang(uid) == 'en' else 'خدمة'))} - {esc(wallet_money(x.get('wallet_total', x.get('total',0)), x.get('wallet_currency', x.get('currency','EGP'))))} (محجوز)" for x in pending]) + "\n\n"
        if not account.get("orders") and not pending:
            txt = "📦 مفيش طلبات."
        elif account.get("orders"):
            txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- #{esc(o.get('no'))} {esc(localized_catalog_text(o.get('name','خدمة'), user_lang(uid), 'Service' if user_lang(uid) == 'en' else 'خدمة'))} - {esc(wallet_money(o.get('total',0), o.get('currency','EGP')))}" for o in account.get("orders", [])])
        edit(cid, mid, txt, [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
    if data == "account_back":
        account = get_user(uid)
        cur = user_currency(uid)
        edit(cid,mid,f"👤 <b>حسابك</b>\n🆔 <code>{esc(uid)}</code>\n💱 العملة: {cur}\n💰 <b>رصيدك:</b> {esc(wallet_money(wallet_balance(account, cur, 'available'), cur))}\n🔒 الرصيد المحجوز: {esc(wallet_money(wallet_balance(account, cur, 'held'), cur))}",[[{"text":"🔌 قسم API","callback_data":"menu_api"}],[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]); return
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
    if data == "admin_wipe":
        try:
            wipe_all()
        except Exception as exc:
            edit(cid, mid, "⚠️ لم يتم مسح المتجر: " + esc(str(exc)))
            return
        edit(cid, mid, "✅ تم مسح بيانات المتجر فقط. أرصدة العملاء وسجل الطلبات والشحنات محفوظة.")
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
        edit(cid, mid, f"📂 <b>{plat_emoji(p)} {esc(p)}</b>\nالحالة: {'مخفي 🙈' if h else 'ظاهر 👁'}", [[{"text": "📁 إدارة الأقسام الداخلية", "callback_data": f"cat_sections:{category_platform_key(p)}"}], [{"text": "✏ تعديل الاسم", "callback_data": f"cat_rename:{p}"}], [{"text": "🎨 تعديل الايموجي", "callback_data": f"cat_emoji:{p}"}], [{"text": "🙈 إخفاء" if not h else "👁 إظهار", "callback_data": f"cat_toggle:{p}"}], [{"text": "🗑 حذف", "callback_data": f"cat_del:{p}"}], [{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
    elif data.startswith("cat_sections:"):
        platform = find_category_platform(data.split(":", 1)[1])
        if not platform:
            edit(cid, mid, "❌ المنصة غير موجودة.", [[{"text": "⬅ إدارة المنصات", "callback_data": "admin_cats"}]])
            return
        subs = get_subs(platform)
        kb = [[{"text": "📁 " + str(sub)[:48], "callback_data": f"cat_section_open:{category_platform_key(platform)}:{category_sub_key(platform, sub)}"}] for sub in subs]
        kb.append([{"text": "➕ إنشاء قسم داخلي", "callback_data": f"cat_sub_add:{category_platform_key(platform)}"}])
        kb.append([{"text": "⬅ رجوع للمنصة", "callback_data": f"cat_view:{platform}"}])
        edit(cid, mid, f"📁 <b>أقسام {esc(platform)}</b>\nاختر قسمًا لإدارته أو أنشئ قسمًا جديدًا.", kb)
    elif data.startswith("cat_section_open:"):
        parts = data.split(":")
        platform = find_category_platform(parts[1]) if len(parts) == 3 else None
        sub = find_category_sub(platform, parts[2]) if platform else None
        if not sub:
            edit(cid, mid, "❌ القسم غير موجود.", [[{"text": "⬅ الأقسام", "callback_data": f"cat_sections:{parts[1] if len(parts)>1 else ''}"}]])
            return
        edit(cid, mid, f"📁 <b>{esc(platform)} / {esc(sub)}</b>", [[{"text": "✏ تعديل اسم القسم", "callback_data": f"cat_sub_edit:{category_platform_key(platform)}:{category_sub_key(platform, sub)}"}], [{"text": "🗑 حذف القسم", "callback_data": f"cat_sub_del:{category_platform_key(platform)}:{category_sub_key(platform, sub)}"}], [{"text": "⬅ الأقسام", "callback_data": f"cat_sections:{category_platform_key(platform)}"}]])
    elif data.startswith("cat_sub_add:"):
        platform = find_category_platform(data.split(":", 1)[1])
        if not platform:
            edit(cid, mid, "❌ المنصة غير موجودة."); return
        save_state(uid, {"step": "cat_sub_add", "platform": platform})
        edit(cid, mid, f"➕ اكتب اسم القسم الداخلي الجديد في {esc(platform)}:")
    elif data.startswith("cat_sub_edit:"):
        parts = data.split(":")
        platform = find_category_platform(parts[1]) if len(parts) == 3 else None
        sub = find_category_sub(platform, parts[2]) if platform else None
        if not sub:
            edit(cid, mid, "❌ القسم غير موجود."); return
        save_state(uid, {"step": "cat_sub_edit", "platform": platform, "old_sub": sub})
        edit(cid, mid, f"✏ اكتب الاسم الجديد للقسم الداخلي «{esc(sub)}»:")
    elif data.startswith("cat_sub_del:"):
        parts = data.split(":")
        platform = find_category_platform(parts[1]) if len(parts) == 3 else None
        sub = find_category_sub(platform, parts[2]) if platform else None
        if not sub:
            edit(cid, mid, "❌ القسم غير موجود."); return
        in_use = [x for x in get_services() if str(x.get("platform")) == platform and str(x.get("sub")) == sub]
        if in_use:
            edit(cid, mid, f"⚠️ لا يمكن حذف القسم الآن؛ يوجد بداخله {len(in_use)} منتج. انقل المنتجات أولًا حتى لا نفقد أي بيانات.", [[{"text": "📁 عرض الأقسام", "callback_data": f"cat_sections:{category_platform_key(platform)}"}]])
            return
        deleted = get_deleted_subs()
        values = deleted.get(platform, [])
        if not isinstance(values, list): values = []
        if sub not in values: values.append(sub)
        deleted[platform] = values
        save_deleted_subs(deleted)
        custom = get_custom_subs()
        custom[platform] = [x for x in custom.get(platform, []) if str(x) != sub]
        save_custom_subs(custom)
        edit(cid, mid, f"✅ تم حذف القسم الداخلي {esc(sub)} من {esc(platform)}.", [[{"text": "⬅ الأقسام", "callback_data": f"cat_sections:{category_platform_key(platform)}"}]])
    elif data.startswith("cat_toggle:"):
        p = data[11:]; hid = get_hidden()
        if p in hid: hid.remove(p)
        else: hid.append(p)
        save_hidden(hid); edit(cid, mid, f"✅ تم {'إخفاء' if p in hid else 'إظهار'} {esc(p)}", [[{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
    elif data.startswith("cat_del:"):
        p = data[8:]
        current_services = get_services()
        removed_services = [x for x in current_services if x.get("platform") == p]
        if removed_services:
            edit(cid, mid, f"⚠️ لا يمكن حذف المنصة {esc(p)}؛ يوجد بداخلها {len(removed_services)} منتج. انقل المنتجات أو احذفها أولًا حتى لا تضيع بياناتها.", [[{"text": "⬅ المنصات", "callback_data": "admin_cats"}]])
            return
        try:
            refund_pending_orders_before_service_removal(removed_services)
        except Exception as exc:
            print("[CATEGORY_SERVICE_REFUND_BLOCKED] {} {}".format(p, type(exc).__name__), flush=True)
            edit(cid, mid, "⚠️ لم يتم حذف المنصة؛ تعذر إتمام مراجعة/استرداد الطلبات المعلقة بأمان.")
            return
        save_services([x for x in current_services if x.get("platform") != p])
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
        kb = admin_products_page(page, uid)
        if not get_services():
            edit(cid, mid, "🛠 <b>مفيش خدمات خالص</b>", kb); return
        total_platform_rows = len(plats_kb("mplat:"))
        total_pages = max(1, (total_platform_rows + 7) // 8)
        page = min(page, total_pages - 1)
        edit(cid, mid, f"🛠 <b>إدارة المنتجات - اختر المنصة:</b>\nالصفحة: {page + 1}/{total_pages}", kb)
    elif data.startswith("medit_category:"):
        sid = data.split(":", 1)[1]
        target = next((x for x in get_services() if str(x.get("id")) == sid), None)
        if not target:
            edit(cid, mid, "❌ المنتج غير موجود."); return
        platforms = get_all_plats()
        kb = [[{"text": f"{plat_emoji(p)} {p}", "callback_data": f"move_plat:{sid}:{category_platform_key(p)}"}] for p in platforms]
        kb.append([{"text": "⬅ رجوع للمنتج", "callback_data": f"mserv:{admin_service_key(sid)}"}])
        edit(cid, mid, "📂 <b>نقل المنتج</b>\nاختر المنصة الجديدة:", kb)
    elif data.startswith("move_plat:"):
        parts = data.split(":")
        sid = parts[1] if len(parts) == 3 else ""
        platform = find_category_platform(parts[2]) if len(parts) == 3 else None
        target = next((x for x in get_services() if str(x.get("id")) == sid), None)
        if not target or not platform:
            edit(cid, mid, "❌ المنتج أو المنصة غير موجود."); return
        subs = get_subs(platform)
        kb = [[{"text": "📁 " + str(sub)[:48], "callback_data": f"move_sub:{sid}:{category_platform_key(platform)}:{category_sub_key(platform, sub)}"}] for sub in subs]
        kb.append([{"text": "➕ إنشاء قسم داخلي", "callback_data": f"cat_sub_add:{category_platform_key(platform)}"}])
        kb.append([{"text": "⬅ اختيار منصة أخرى", "callback_data": f"medit_category:{sid}"}])
        edit(cid, mid, f"📂 <b>{esc(platform)}</b>\nاختر القسم التابع للمنصة:", kb)
    elif data.startswith("move_sub:"):
        parts = data.split(":")
        sid = parts[1] if len(parts) == 4 else ""
        platform = find_category_platform(parts[2]) if len(parts) == 4 else None
        sub = find_category_sub(platform, parts[3]) if platform else None
        servs = get_services()
        service = next((x for x in servs if str(x.get("id")) == sid), None)
        if not service or not sub:
            edit(cid, mid, "❌ المنتج أو القسم غير موجود."); return
        service["platform"] = platform
        service["sub"] = sub
        if service.get("supplier_service_id"):
            service["admin_category_override"] = True
            service["admin_platform"] = platform
            service["admin_sub"] = sub
        save_services(servs)
        edit(cid, mid, f"✅ تم نقل المنتج إلى:\n📂 {esc(platform)} / {esc(sub)}\n🔒 تم تثبيت القسم عند مزامنة المورد.", [[{"text": "⬅ رجوع للمنتج", "callback_data": f"mserv:{admin_service_key(sid)}"}], [{"text": "⬅ إدارة المنتجات", "callback_data": "admin_products"}]])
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
        edit(cid, mid, service_card(s, uid) + f"\n💸 <b>تكلفة المورد لكل 1000:</b> {esc(s.get('cost', 0))} ج\n🧾 <b>بيانات الطلب:</b> {input_label}\n\n📌 الحالة: {hid_txt}\n📂 القسم: {esc(s.get('platform',''))} / {esc(s.get('sub',''))}", [[{"text": "👁 إظهار" if s.get("hidden") else "🙈 إخفاء", "callback_data": f"svc_toggle:{sid}"}], [{"text": "🗑 حذف", "callback_data": f"mdel:{sid}"}], [{"text": "💰 سعر البيع", "callback_data": f"medit_price:{sid}"}, {"text": "💸 تكلفة المورد", "callback_data": f"medit_cost:{sid}"}, {"text": "📝 وصف الإدارة", "callback_data": f"medit_desc:{sid}"}], [{"text": "📂 نقل المنتج", "callback_data": f"medit_category:{sid}"}], [{"text": "🔄 نوع بيانات الطلب: " + input_label, "callback_data": f"svc_input:{sid}"}], [{"text": "⬅ رجوع", "callback_data": f"mplat:{s['platform']}"}]])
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
        edit(cid, mid, f"✅ تم {'إخفاء' if now_hidden else 'إظهار'} الخدمة: {esc(provider_display_name(s, user_lang(uid)))}", [[{"text": "⬅ رجوع للخدمة", "callback_data": f"mserv:{sid}"}]])
    elif data.startswith("mdel:"):
        sid = data[5:]
        current_services = get_services()
        target_service = next((x for x in current_services if str(x.get("id")) == sid), None)
        if not target_service:
            edit(cid, mid, "الخدمة مش موجودة.")
            return
        try:
            refund_pending_orders_before_service_removal([target_service])
        except Exception as exc:
            print("[SERVICE_REFUND_BLOCKED] {} {}".format(sid, type(exc).__name__), flush=True)
            edit(cid, mid, "⚠️ لم يتم حذف الخدمة؛ تعذر إتمام مراجعة/استرداد الطلبات المعلقة بأمان.")
            return
        save_services([x for x in current_services if str(x.get("id")) != sid])
        edit(cid, mid, "✅ اتحذفت.")
    elif data.startswith("medit_price:"): save_state(uid, {"step": "edit_price", "sid": data[12:]}); edit(cid, mid, "ابعت السعر الجديد لكل 1000:")
    elif data.startswith("medit_cost:"): save_state(uid, {"step": "edit_cost", "sid": data[11:]}); edit(cid, mid, "💸 ابعت تكلفة المورد لكل 1000 بالجنيه (اكتب 0 لو غير محددة):")
    elif data.startswith("medit_desc:"): save_state(uid, {"step": "edit_desc", "sid": data[11:]}); edit(cid, mid, "📝 ابعت وصف الإدارة الذي تريد عرضه للعملاء (حد أقصى 500 حرف).\nاكتب بالعربي وسيتم إنشاء نسخة إنجليزية تلقائيًا للمستخدمين أصحاب لغة تيليجرام الإنجليزية.\nلمسح وصف الإدارة والعودة لوصف المورد/النص البديل، ابعت علامة - فقط:")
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
            "refunded": "↩️ مسترد", "refunded_service_removed": "↩️ مسترد لحذف الخدمة", "cancelled": "❌ ملغى",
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
        if x.get("status") == "pending":
            if str(x.get("supplier") or "").lower() == "smmkk" and not x.get("supplier_order_id"):
                service = next((z for z in get_services() if str(z.get("id")) == str(x.get("sid"))), {})
                if service.get("api_enabled") and service_provider_kind(service) in ("default", "custom_comments"):
                    kb.append([{"text":"✅ موافقة وإرسال للمزود تلقائيًا", "callback_data":f"ao_submit:{no}"}])
                else:
                    kb.append([{"text":"⚠️ الخدمة غير مهيأة للإرسال الآلي", "callback_data":f"ao_view:{no}"}])
            else:
                kb.append([{"text":"📨 تم إرسال الطلب للمورد / قيد التنفيذ", "callback_data":f"ao_proc:{no}"}])
            kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
        elif x.get("status") == "waiting_supplier":
            if not (x.get("supplier") == "smmkk" and not x.get("supplier_order_id")):
                kb.append([{"text":"📨 تأكيد بدء التنفيذ", "callback_data":f"ao_proc:{no}"}])
                kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
        elif x.get("status") == "processing":
            is_supplier_order=x.get("supplier") == "smmkk" and x.get("supplier_order_id")
            if is_supplier_order:
                kb.append([{"text":"🔄 استعلام حالة الطلب من المورد","callback_data":f"ao_api_status:{no}"}])
                if str(x.get("supplier_status","")).strip().lower() in ("canceled","cancelled","refunded","failed"):
                    kb.append([{"text":"↩️ رد رصيد العميل بعد إلغاء المورد","callback_data":f"ao_refund:{no}"}])
            else:
                # Manual fulfillment does not require a supplier order ID.
                kb.append([{"text":"❌ إلغاء + رد الرصيد", "callback_data":f"ao_refund:{no}"}])
            kb.append([{"text":"✅ اكتمل التنفيذ وتسجيل التكلفة", "callback_data":f"ao_done:{no}"}])
        kb.append([{"text":"⬅ سجل الطلبات", "callback_data":"admin_orders"}])
        order_text = fmt_full_order(x)
        if x.get("status") == "waiting_supplier" and x.get("supplier") == "smmkk" and not x.get("supplier_order_id"):
            order_text += "\n\n⚠️ نتيجة إرسال الطلب للمورد غير مؤكدة. راجع لوحة SMMKK قبل تغيير الحالة أو رد الرصيد؛ المبلغ سيظل محجوزًا."
        edit(cid, mid, order_text, kb)
    elif data.startswith("ao_submit:"):
        no = data.split(":", 1)[1]
        orders = get_list("topreach:all_orders")
        order = next((z for z in orders if str(z.get("no")) == no), None)
        if not order:
            edit(cid, mid, "الطلب غير موجود.")
            return
        if str(order.get("status") or "").lower() != "pending":
            edit(cid, mid, "⚠️ الطلب لم يعد في حالة انتظار الموافقة. افتح تفاصيله للتأكد من حالته.", [[{"text":"⬅ الطلب","callback_data":f"ao_view:{no}"}]])
            return
        if str(order.get("supplier") or "").lower() != "smmkk":
            edit(cid, mid, "⚠️ الطلب ليس تابعًا لـ SMMKK.")
            return
        if order.get("supplier_order_id"):
            edit(cid, mid, "✅ الطلب مسجل بالفعل لدى المزود.", [[{"text":"⬅ الطلب","callback_data":f"ao_view:{no}"}]])
            return
        result = submit_smmkk_order_after_approval(order)
        if result.get("ok"):
            updated = result.get("order") or order
            if not result.get("duplicate"):
                customer_uid = str(order.get("uid"))
                customer_message = (
                    f"✅ تمت الموافقة على طلبك #{no} بنجاح، وجارٍ تنفيذ طلبك.\n"
                    "🔄 سنرسل لك تحديثات الحالة تلقائيًا."
                    if user_lang(customer_uid) == "ar"
                    else f"✅ Your order #{no} has been approved and is now being processed.\n🔄 We will send status updates automatically."
                )
                send(customer_uid, customer_message)
                send(ADMIN_ID, f"🤖 تمت الموافقة على الطلب #{no} وإرساله تلقائيًا إلى SMMKK.\nرقم طلب المزود: <code>{esc(result.get('supplier_order_id') or updated.get('supplier_order_id'))}</code>")
            edit(cid, mid, "✅ تمت الموافقة وإرسال الطلب للمزود بنجاح.", [[{"text":"⬅ تفاصيل الطلب","callback_data":f"ao_view:{no}"}], [{"text":"⬅ سجل الطلبات","callback_data":"admin_orders"}]])
            return
        messages = {
            "service_unavailable": "الخدمة غير موجودة أو مخفية.",
            "service_supplier_mismatch": "بيانات الخدمة لا تطابق المزود المسجل في الطلب.",
            "supplier_service_unlinked": "كود خدمة المزود غير مربوط بشكل صحيح.",
            "service_api_disabled": "API غير مفعّل لهذه الخدمة.",
            "unsupported_service_type": "نوع الخدمة غير مدعوم في الإرسال الآلي.",
            "supplier_service_not_current": "كود الخدمة غير موجود في أحدث قائمة مزود؛ حدّث قائمة الخدمات قبل الموافقة.",
            "invalid_custom_comments": "تعذر التحقق من عدد التعليقات المخصصة.",
            "invalid_quantity": "كمية الطلب غير صحيحة.",
            "database_unavailable": "قاعدة البيانات غير متاحة؛ لم يتم إرسال الطلب.",
            "submission_already_attempted": "⚠️ سبق بدء محاولة إرسال لهذا الطلب ونتيجتها غير محسومة. راجع سجل SMMKK قبل أي إجراء لتجنب تكرار الطلب.",
            "submission_uncertain": "⚠️ لم نتمكن من تأكيد نتيجة الإرسال. الطلب تحت المراجعة ورصيد العميل ما زال محجوزًا. راجع سجل SMMKK قبل إعادة أي محاولة.",
            "invalid_order_status": "حالة الطلب لا تسمح بالإرسال.",
        }
        detail = messages.get(result.get("code"), "تعذر إرسال الطلب للمزود.")
        if result.get("error") and result.get("code") == "submission_uncertain":
            detail += "\n" + esc(result.get("error"))
        edit(cid, mid, "❌ " + detail, [[{"text":"⬅ تفاصيل الطلب","callback_data":f"ao_view:{no}"}]])
        return
    elif data.startswith("ao_proc:"):
        no=data[8:]
        orders=get_list("topreach:all_orders")
        x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x:
            edit(cid,mid,"الطلب غير موجود."); return
        try:
            changed=mark_order_processing_atomic(no, x.get("uid"))
        except Exception:
            edit(cid,mid,"⚠️ تعذر تحديث حالة الطلب بسبب مشكلة في قاعدة البيانات. لم يتم تأكيد التغيير."); return
        if not changed.get("ok"):
            messages = {
                "supplier_submission_unconfirmed": "⚠️ لا يمكن تأكيد التنفيذ قبل التأكد من تسجيل الطلب لدى المورد.",
                "invalid_order_status": "لا يمكن تغيير حالة الطلب؛ ربما تمت معالجته بالفعل.",
                "order_missing": "الطلب غير موجود أو لم يعد متاحًا.",
            }
            edit(cid,mid,messages.get(changed.get("code"),"تعذر تحديث حالة الطلب.")); return
        order=changed["order"]
        send(str(order["uid"]),f"🔄 طلبك #{no} قيد التنفيذ الآن.")
        edit(cid,mid,"✅ تم تحديث الطلب إلى قيد التنفيذ.",[[{"text":"⬅ الطلب", "callback_data":f"ao_view:{no}"}]])
    elif data.startswith("ao_api_status:"):
        no=data.split(":",1)[1]; orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x or x.get("status")!="processing" or not x.get("supplier_order_id"):
            edit(cid,mid,"لا يوجد طلب API قيد التنفيذ برقم مورد صالح."); return
        if x.get("supplier") != "smmkk":
            edit(cid,mid,"⚠️ هذا الطلب تابع للمورد السابق. لن نرسل رقمه إلى SMMKK؛ راجع الطلب من لوحة المورد القديم."); return
        try:
            result=supplier_request("status",order=str(x.get("supplier_order_id")))
            info = result if isinstance(result, dict) and "status" in result else (result.get(str(x.get("supplier_order_id")), {}) if isinstance(result, dict) else {})
            if not isinstance(info,dict) or info.get("error"): raise ValueError(info.get("error","استجابة حالة غير مفهومة") if isinstance(info,dict) else "استجابة غير مفهومة")
            supplier_status=str(info.get("status","Unknown"))
            reported_cost = None
            if isinstance(info, dict) and info.get("charge") is not None:
                try:
                    supplier_charge_usd = float(info.get("charge"))
                    fx = float(supplier_cfg().get("usd_egp",0) or 0)
                    if supplier_charge_usd >= 0 and fx > 0:
                        reported_cost = round(supplier_charge_usd * fx, 2)
                except (TypeError, ValueError, OverflowError):
                    reported_cost = None
            # If SMMKK omits "charge", use the order's stored estimate.
            # A reported charge of 0 is valid and must not be replaced by an estimate.
            cost_source = "supplier_charge" if reported_cost is not None else None
            if reported_cost is None and supplier_status.strip().lower() in ("completed", "complete"):
                try:
                    estimate = float(x.get("estimated_cost"))
                    if estimate >= 0 and estimate == estimate and estimate not in (float("inf"), float("-inf")):
                        reported_cost = round(estimate, 2)
                        cost_source = "estimated"
                except (TypeError, ValueError, OverflowError):
                    reported_cost = None
            notice_flag = True if supplier_status.strip().lower() == "partial" and not x.get("partial_notice_sent") else None
            status_update = update_supplier_status_atomic(
                no, x["uid"], supplier_status, actual_cost=reported_cost,
                remains=info.get("remains"), partial_notice_sent=notice_flag,
                actual_cost_source=cost_source
            )
            if not status_update.get("ok"):
                edit(cid,mid,"⚠️ تعذر حفظ حالة المورد في قاعدة البيانات. لم يتم تغيير التسوية المالية.")
                return
            x = status_update["order"]
            if supplier_status.strip().lower() in ("completed","complete"):
                # Match the scheduled sync behavior: if charge is omitted, settle
                # using the estimate stored when the order was placed. A real 0 charge remains valid.
                if x.get("actual_cost") is None:
                    try:
                        estimate = float(x.get("estimated_cost"))
                        if estimate >= 0 and estimate == estimate and estimate not in (float("inf"), float("-inf")):
                            saved = update_supplier_status_atomic(
                                no, x["uid"], supplier_status, actual_cost=round(estimate, 2),
                                remains=info.get("remains"), actual_cost_source="estimated"
                            )
                            if saved.get("ok"):
                                x = saved["order"]
                    except (TypeError, ValueError, OverflowError):
                        pass
                if x.get("actual_cost") is None:
                    save_state(uid, {"step":"order_actual_cost","order_no":no})
                    edit(cid,mid,"⚠️ المورد أكد اكتمال الطلب، لكن لم يرسل تكلفة فعلية ولا توجد تكلفة تقديرية محفوظة. ابعت التكلفة الفعلية بالجنيه لتسوية الطلب بأمان.")
                    return
                actual=float(x["actual_cost"])
                settled = settle_order_atomic(no, "completed", actual_cost=actual)
                if not settled.get("ok"):
                    edit(cid,mid,"⚠️ المورد أفاد باكتمال التنفيذ، لكن تسوية المحفظة لم تتم. الطلب لم يُغلق ماليًا؛ راجع السجل قبل أي إجراء.")
                    return
                settled_order = settled["order"]
                send(str(x["uid"]),f"✅ اكتمل طلبك #{no} بنجاح! شكرًا لثقتك في TopReach.")
                edit(cid,mid,f"✅ اكتمل الطلب #{no} بنجاح.\nحالة التنفيذ: {esc(supplier_status)}\nتكلفة المورد: {actual:.2f}\nالربح: {float(settled_order.get('profit',0)):.2f}",[[{"text":"⬅ سجل الطلبات","callback_data":"admin_orders"}]])
                return
            if supplier_status.strip().lower() == "partial" and notice_flag:
                send(str(x["uid"]),f"⚠️ تم تنفيذ جزء من طلبك #{no}. جارٍ مراجعة الكمية المنفذة وتسوية الرصيد المتبقي.")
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
        if not x or x.get("status") in ("completed", "refunded", "refunded_service_removed"):
            edit(cid,mid,"الطلب غير قابل للاسترداد أو تمت معالجته."); return
        if x.get("supplier") == "smmkk" and x.get("status") == "waiting_supplier" and not x.get("supplier_order_id"):
            edit(cid,mid,"⚠️ لا يمكن رد الرصيد الآن؛ نتيجة الإرسال للمورد غير مؤكدة وقد يكون الطلب وصل بالفعل. راجع سجل SMMKK أولًا وسجّل نتيجة مؤكدة قبل أي استرداد."); return
        if x.get("supplier") == "smmkk" and x.get("supplier_order_id") and str(x.get("supplier_status","")).strip().lower() not in ("canceled","cancelled","refunded","failed"):
            edit(cid,mid,"⚠️ لا يمكن رد رصيد العميل الآن: طلب المورد ما زال قائمًا، والتوثيق الذي أرسلته لا يحتوي على عملية إلغاء للطلب. استعلم عن الحالة أولًا أو راجع المورد يدويًا."); return
        amount=float(x.get("total",0))
        settled = settle_order_atomic(no, "refunded", reason="admin_cancel")
        if not settled.get("ok"):
            edit(cid,mid,"⚠️ لم يتم الاسترداد. العملية لم تُنفذ لحماية الرصيد (" + esc(settled.get("code","error")) + ").")
            return
        refund_value = float(settled.get("wallet_total", x.get("wallet_total", amount)) or amount)
        refund_currency = str(settled.get("wallet_currency", x.get("wallet_currency", "EGP")))
        send(str(x["uid"]),f"↩️ تم إلغاء طلبك #{no} وإرجاع {wallet_money(refund_value, refund_currency)} إلى رصيدك.")
        edit(cid,mid,"✅ تم الإلغاء وإرجاع الرصيد.",[[{"text":"⬅ سجل الطلبات", "callback_data":"admin_orders"}]])
    elif data == "admin_api":
        fx_note = ""
        cfg = supplier_cfg()
        if cfg.get("usd_egp_auto"):
            ok, err = refresh_usd_egp()
            if not ok: fx_note = f"\n\n⚠️ تعذر تحديث سعر الصرف الآن، وسيظل آخر سعر محفوظ مستخدمًا: {esc(err)}"
        edit(cid,mid,api_settings_text()+fx_note,api_settings_kb())
    elif data == "api_qstash_setup":
        if not is_admin(uid):
            edit(cid,mid,"❌ إعداد جدولة QStash متاح للأدمن الرئيسي فقط.")
            return
        edit(cid,mid,"⏳ جاري إنشاء / تحديث الجدولة والتحقق منها داخل QStash...")
        try:
            schedule = ensure_qstash_schedule()
            edit(cid,mid,
                "✅ <b>تم التحقق من جداول QStash الثلاثة</b>\n\n"
                "🆔 <code>{}</code>\n"
                "⏱ الجدول: <code>{}</code>\n"
                "🔗 <code>{}</code>\n\n"
                "تحديث الدولار والخدمات كل 6 ساعات، ومزامنة الطلبات وتسوية سوق الحسابات كل 15 دقيقة. جميع نقاط التنفيذ تتحقق من توقيع QStash.".format(
                    esc(schedule["schedule_id"]), esc(schedule["cron"]), esc(schedule["destination"])),
                api_settings_kb())
        except Exception as exc:
            edit(cid,mid,"❌ لم يتم تأكيد إنشاء الجدولة داخل QStash.\nالسبب: "+esc(str(exc)[:300]),api_settings_kb())
    elif data == "api_qstash_test":
        if not is_admin(uid):
            edit(cid,mid,"❌ اختبار QStash متاح للأدمن الرئيسي فقط.")
            return
        edit(cid,mid,"⏳ جاري إرسال اختبار حقيقي عبر QStash إلى نقطة التنفيذ...")
        try:
            message_id = publish_qstash_test()
            edit(cid,mid,
                "✅ تم قبول رسالة الاختبار بواسطة QStash.\n\n"
                "🆔 Message ID: <code>{}</code>\n"
                "⏳ انتظر إشعار TopReach في رسائل الأدمن لتأكيد وصول الطلب وتنفيذ تحديث سعر الدولار والكتالوج بنجاح.\n"
                "إذا فشل التنفيذ، سيعيد QStash المحاولة تلقائيًا.".format(esc(message_id)),
                api_settings_kb())
        except Exception as exc:
            edit(cid,mid,"❌ تعذر إرسال اختبار QStash.\nالسبب: "+esc(str(exc)[:300]),api_settings_kb())
    elif data == "api_set_key":
        save_state(uid,{"step":"api_key"}); edit(cid,mid,"🔑 ابعت API Key الخاص بـ SMMKK هنا.\n\nالمفتاح هيتخزن في قاعدة بيانات البوت، ومش هيظهر في الرسائل بعد الحفظ.")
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
            edit(cid,mid,api_settings_text(result.get("balance"), result.get("currency", "USD"))+"\n\n✅ <b>الاتصال ناجح.</b>",api_settings_kb())
        except Exception as e:
            cfg=supplier_cfg(); cfg["test_ok"]=False; save_supplier_cfg(cfg)
            edit(cid,mid,api_settings_text()+f"\n\n❌ <b>فشل الاختبار:</b> {esc(str(e)[:300])}",api_settings_kb())
    elif data == "api_fetch":
        edit(cid,mid,"⏳ جاري تحديث سعر الدولار وجلب الخدمات ومزامنة المتجر. لن يتم تعديل بيانات الطلبات السابقة أو هوامش الربح.")
        try:
            manual_operation_id = "manual:" + str(time.time_ns())
            report = run_supplier_catalog_refresh_locked("manual", operation_id=manual_operation_id)
            edit(cid,mid,
                "✅ <b>اكتملت المزامنة اليدوية</b>\n\n"
                "💱 سعر الدولار: <b>{:.4f} EGP</b>\n"
                "📥 الخدمات التي تم جلبها: <b>{}</b>\n"
                "🆕 خدمات جديدة: <b>{}</b>\n"
                "♻️ خدمات تم تحديثها/تفعيلها: <b>{}</b>\n"
                "💰 أسعار بيع تم تحديثها: <b>{}</b>\n"
                "🗑 خدمات لم تعد موجودة: <b>{}</b>\n"
                "↩️ طلبات معلقة تم استردادها: <b>{}</b>\n"
                "⏭ خدمات مستبعدة: <b>{}</b>\n"
                "🕒 آخر تحديث ناجح: <code>{}</code>".format(
                    report["usd_egp"], report["services_fetched"], report["added"],
                    report["updated_or_activated"], report["price_updated"], report["removed"],
                    report["refunded"], report["skipped"], report["last_success_at_utc"]),
                api_settings_kb())
        except Exception as exc:
            try:
                send_supplier_refresh_alert(
                    (manual_operation_id if "manual_operation_id" in locals() else "manual-failure:" + str(time.time_ns())) + ":failure",
                    "❌ فشل التحديث اليدوي للخدمات وسعر الدولار",
                    "حالة التحديث: <b>فشل</b>\nالجزء المتعذر: تحديث سعر الصرف أو مزامنة الخدمات.\nالسبب: <code>{}</code>".format(esc(str(exc)[:250]))
                )
            except Exception as notify_exc:
                print("[SUPPLIER_REFRESH_MANUAL_FAILURE_ALERT_ERROR] " + type(notify_exc).__name__, flush=True)
            edit(cid,mid,"❌ فشلت المزامنة. لم يتم تسجيل تحديث ناجح.\nالسبب: "+esc(str(exc)[:300]),api_settings_kb())
    elif data == "api_import_all":
        if not supplier_cfg().get("usd_egp"):
            edit(cid,mid,"⚠️ حدّث سعر الدولار أولًا حتى تُحسب تكلفة وسعر بيع الخدمات بالجنيه بشكل صحيح.",[[{"text":"🔄 تحديث سعر الدولار","callback_data":"api_auto_fx"}],[{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}]])
            return
        edit(cid,mid,"⏳ جاري جلب قائمة SMMKK الحية ومطابقة أكوادها قبل إعادة بناء المتجر...\nمن فضلك انتظر حتى تظهر نتيجة العملية.")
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
            save_supplier_catalog(fresh_catalog)
            fresh_cfg = supplier_cfg()
            fresh_cfg["services_fetched_at"] = int(time.time())
            fresh_cfg["services_invalid_limits"] = invalid_rows
            save_supplier_cfg(fresh_cfg)
            catalog = fresh_catalog
            edit(cid,mid,f"⏳ تم جلب {len(catalog)} خدمة مباشرة من المورد. جاري إعادة بناء المتجر باستخدام أكواد المورد الأصلية فقط...")
            added, skipped, margin, activated, catalog_total, price_updated, auto_linked, _removed, _refunded = import_all_supplier_services(replace_all=True)
            current_services = [x for x in get_services() if x.get("supplier") == "smmkk"]
            current_total = len(current_services)
            imported_provider_ids = {str(x.get("supplier_service_id") or "").strip() for x in current_services}
            live_provider_ids = {str(x.get("service") or "").strip() for x in fresh_catalog}
            mismatch_count = sum(1 for x in current_services if str(x.get("supplier_service_id") or "").strip() not in live_provider_ids)
            if mismatch_count:
                raise RuntimeError("اكتشف النظام أكوادًا غير مطابقة للقائمة الحية؛ تم إيقاف تأكيد الاستيراد.")
            edit(cid,mid,f"✅ <b>تم بناء المتجر من قائمة المورد الحية</b>\n\n🔄 تم جلب القائمة من SMMKK مباشرة قبل الاستيراد.\n📥 خدمات المورد الصالحة: {len(fresh_catalog)}\n🆕 منتجات جديدة: {added}\n⏭ خدمات مستبعدة لبيانات غير صالحة: {skipped + invalid_rows}\n🔎 أكواد المنتجات المستوردة المطابقة للقائمة الحية: {current_total}\n❌ أكواد غير مطابقة: 0\n\n💰 التسعير: العميل العادي = تكلفة المورد + 3 ج / 1000، وموزع API = تكلفة المورد + 2 ج / 1000.\n👁 الأنواع غير المدعومة تظل مخفية.\n\n🔒 لم يتم المساس بحسابات العملاء أو الأرصدة أو الطلبات السابقة.",[[{"text":"🛍 إدارة الخدمات","callback_data":"admin_products"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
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
        if not local or local.get("supplier") == "smmkk":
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
        catalog=supplier_catalog()
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not local or not provider or local.get("supplier") == "smmkk":
            edit(cid,mid,"تعذر العثور على الخدمة أو أنها مرتبطة بالفعل بالمورد الجديد."); return
        matches=unmatched_service_matches(local,100)
        chosen=next((z for z in matches if str(z[1].get("service"))==sid),None)
        if not chosen:
            edit(cid,mid,"المرشح لم يعد متاحًا أو لا يطابق المنصة. أعد فتح التقرير."); return
        score,p,platform,sub,rate,cost,minimum,maximum=chosen
        if cost<=0:
            edit(cid,mid,"⚠️ حدد سعر الدولار من إعدادات المورد أولًا.",[[{"text":"إعدادات المورد","callback_data":"admin_api"}]]); return
        edit(cid,mid,f"⚠️ <b>تأكيد ربط الخدمة</b>\n\nالمحلية: {esc(local.get('name'))} (#{esc(local_id)})\nالمورد: {esc(ar_service_text(provider.get('name')))}\nمعرف المورد: <code>{esc(sid)}</code>\nالتكلفة: {cost:.4f} ج / 1000\nسعر العميل بعد الربط: {supplier_sale_price(cost, minimum_profit=3.0, item={**local, "name": provider.get("name", local.get("name")), "category": provider.get("category", "")}):.2f} ج / 1000\n\nهل تؤكد الربط؟",[[{"text":"✅ تأكيد الربط","callback_data":f"match_confirm:{local_id}:{sid}"},{"text":"❌ إلغاء","callback_data":f"match_local:{local_id}:0"}]])
    elif data.startswith("match_confirm:"):
        if not is_admin(uid): edit(cid,mid,"❌ غير مسموح."); return
        parts=data.split(":"); local_id=parts[1] if len(parts)>1 else ""; sid=parts[2] if len(parts)>2 else ""
        services=get_services(); local=next((z for z in services if str(z.get("id"))==local_id),None)
        catalog=supplier_catalog()
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not local or not provider or local.get("supplier") == "smmkk" or any(z is not local and z.get("supplier")=="smmkk" and str(z.get("supplier_service_id"))==sid for z in services):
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
        local.update({"supplier":"smmkk","supplier_service_id":sid,"supplier_rate_usd":rate,"cost":cost,"price":supplier_sale_price(cost, minimum_profit=3.0, item={**local, "name": provider.get("name", local.get("name")), "category": provider.get("category", "")}),"min":minimum,"max":maximum,"provider_type":provider_type,"refill":bool(provider.get("refill",False)),"cancel":bool(provider.get("cancel",False)),"api_enabled":service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments"),"hidden":service_provider_kind({"provider_type": provider_type}) == "unsupported","needs_review":service_provider_kind({"provider_type": provider_type}) == "unsupported","supplier_price_mode":"auto","supplier_linked_at":int(time.time())})
        local["desc"]=(str(local.get("desc") or "")[:350]+f"\nربط SMMKK من تقرير المطابقة: {sid}").strip()
        save_services(services)
        edit(cid,mid,f"✅ <b>تم الربط بنجاح</b>\nالخدمة: {esc(local.get('name'))} (#{esc(local_id)})\nكود المورد: <code>{esc(sid)}</code>\nتكلفة المورد: {cost:.4f} ج / 1000\nسعر العميل الجديد: {float(local.get('price',0) or 0):.2f} ج / 1000",[[{"text":"⬅ تقرير المطابقة","callback_data":"match_report:0"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
    elif data.startswith("api_page:"):
        try: page=max(0,int(data.split(":",1)[1]))
        except: page=0
        kb,msg=api_services_page(page, uid); edit(cid,mid,msg,kb)
    elif data.startswith("api_svc:"):
        sid=data.split(":",1)[1]; catalog=supplier_catalog()
        x=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not x: edit(cid,mid,"الخدمة غير موجودة في القائمة المحفوظة."); return
        cfg=supplier_cfg(); fx=float(cfg.get("usd_egp",0) or 0); cost=supplier_rate_egp(x.get("rate",0))
        en = user_lang(uid) == "en"
        provider_name = localized_catalog_text(x.get("name"), "en" if en else "ar", f"Service #{sid}" if en else f"خدمة رقم {sid}")
        provider_category = localized_catalog_text(x.get("category"), "en" if en else "ar")
        provider_type = localized_catalog_text(x.get("type"), "en" if en else "ar")
        if en:
            txt = (f"🧾 <b>{esc(provider_name)}</b>\n\n🆔 Supplier ID: <code>{esc(sid)}</code>\n📂 Category: {esc(provider_category)}\n🔧 Type: {esc(provider_type)}\n💵 Supplier price: {esc(x.get('rate'))} USD / 1,000\n💱 Estimated cost: {cost:.4f} EGP / 1,000" if fx>0 else f"🧾 <b>{esc(provider_name)}</b>\n\n🆔 Supplier ID: <code>{esc(sid)}</code>\n📂 Category: {esc(provider_category)}\n🔧 Type: {esc(provider_type)}\n💵 Supplier price: {esc(x.get('rate'))} USD / 1,000\n💱 Set the USD exchange rate first to calculate the EGP cost.")
        else:
            txt = (f"🧾 <b>{esc(provider_name)}</b>\n\n🆔 معرف المورد: <code>{esc(sid)}</code>\n📂 التصنيف: {esc(provider_category)}\n🔧 النوع: {esc(provider_type)}\n💵 سعر المورد: {esc(x.get('rate'))} دولار / 1000\n💱 التكلفة التقريبية: {cost:.4f} جنيه / 1000" if fx>0 else f"🧾 <b>{esc(provider_name)}</b>\n\n🆔 معرف المورد: <code>{esc(sid)}</code>\n📂 التصنيف: {esc(provider_category)}\n🔧 النوع: {esc(provider_type)}\n💵 سعر المورد: {esc(x.get('rate'))} دولار / 1000\n💱 حدد سعر الدولار أولاً لحساب التكلفة بالجنيه.")
        average_time = str(x.get("average_time") or "").strip()
        if average_time:
            txt += (f"\n⏱ Average completion time: {esc(average_time)}" if en else f"\n⏱ متوسط وقت التنفيذ: {esc(format_average_time(average_time))}")
        provider_description = supplier_service_description(x)
        if en:
            description_text = provider_description or "No description was provided by the supplier."
            txt += f"\n\n📝 <b>Supplier description (original language):</b>\n{esc(description_text[:1500])}"
            txt += f"\n📊 Limits: {x.get('min')} - {x.get('max')}"
        else:
            description_text = provider_description or "لم يرسل المورد وصفًا لهذه الخدمة"
            txt += f"\n\n📝 <b>وصف المورد (باللغة الأصلية):</b>\n{esc(description_text[:1500])}"
            txt += f"\n📊 الحدود: {x.get('min')} - {x.get('max')}"
        edit(cid,mid,txt,[[{"text":"➕ استيراد كخدمة جديدة","callback_data":f"api_import:{sid}"}],[{"text":"🔗 ربط بخدمة موجودة","callback_data":f"api_link_page:{sid}:0"}],[{"text":"⬅ قائمة الخدمات","callback_data":"api_page:0"}]])
    elif data.startswith("api_link_page:"):
        parts=data.split(":")
        sid=parts[1] if len(parts)>1 else ""
        try: page=max(0,int(parts[2])) if len(parts)>2 else 0
        except: page=0
        catalog=supplier_catalog()
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        if not provider: edit(cid,mid,"خدمة المورد غير موجودة.",[[{"text":"⬅ قائمة المورد","callback_data":"api_page:0"}]]); return
        services=get_services()
        linked_ids={str(z.get("supplier_service_id")) for z in services if z.get("supplier")=="smmkk"}
        choices=[z for z in services if z.get("supplier") != "smmkk" and not str(z.get("supplier_service_id") or "").strip()]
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
        catalog=supplier_catalog()
        provider=next((z for z in catalog if str(z.get("service"))==sid),None)
        services=get_services()
        target=next((z for z in services if str(z.get("id"))==local_id),None)
        if not provider or not target:
            edit(cid,mid,"تعذر العثور على خدمة المورد أو الخدمة المحلية."); return
        if target.get("supplier") == "smmkk" and str(target.get("supplier_service_id") or ""):
            edit(cid,mid,"⚠️ الخدمة المحلية مرتبطة بالفعل بالمورد الجديد."); return
        if any(z is not target and z.get("supplier")=="smmkk" and str(z.get("supplier_service_id"))==sid for z in services):
            edit(cid,mid,"⚠️ خدمة المورد دي مربوطة بالفعل بخدمة أخرى في متجرك."); return
        cfg=supplier_cfg()
        try:
            rate_usd=float(provider.get("rate",0) or 0)
            fx=float(cfg.get("usd_egp",0) or 0)
            if rate_usd<=0 or fx<=0: raise ValueError()
            cost=round(rate_usd*fx,4)
        except (TypeError,ValueError):
            edit(cid,mid,"⚠️ لا يمكن الربط قبل تحديد سعر الدولار والتأكد من سعر المورد."); return
        target["supplier"]="smmkk"
        target["supplier_service_id"]=sid
        target["supplier_rate_usd"]=rate_usd
        target["cost"]=cost
        target["price"]=supplier_sale_price(cost, minimum_profit=3.0, item={**target, "name": provider.get("name", target.get("name")), "category": provider.get("category", "")})
        provider_type=str(provider.get("type") or "Default")
        target["provider_type"]=provider_type
        target["refill"]=bool(provider.get("refill",False))
        target["cancel"]=bool(provider.get("cancel",False))
        target["api_enabled"]=service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments")
        target["hidden"]=service_provider_kind({"provider_type": provider_type}) == "unsupported"
        target["needs_review"]=service_provider_kind({"provider_type": provider_type}) == "unsupported"
        target["supplier_price_mode"]="auto"
        target["supplier_linked_at"]=int(time.time())
        target["desc"]=(str(target.get("desc") or "")[:350]+f"\nربط SMMKK: {sid}").strip()
        save_services(services)
        edit(cid,mid,f"✅ <b>تم ربط الخدمة بنجاح</b>\n\n🛍 خدمة متجرك: {esc(target.get('name'))} (#{esc(local_id)})\n🔗 معرف المورد: <code>{esc(sid)}</code>\n💸 تكلفة المورد: {cost:.4f} ج / 1000\n💰 سعر البيع الجديد: {float(target.get('price',0) or 0):.2f} ج / 1000\n\nأصبح بإمكان API حساب سعر الموزع من تكلفة المورد، ويمكن إرسال الطلب للمورد عند تفعيل الوضع التلقائي.",[[{"text":"⬅ إعدادات المورد","callback_data":"admin_api"}],[{"text":"🛍 إدارة الخدمات","callback_data":"admin_products"}]])
    elif data.startswith("api_import:"):
        sid=data.split(":",1)[1]; catalog=supplier_catalog(); x=next((z for z in catalog if str(z.get("service"))==sid),None)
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
        open_orders=[x for x in orders if x.get("status") in ("pending","waiting_supplier","processing")]
        refunded_orders=[x for x in orders if x.get("status") in ("refunded", "refunded_service_removed")]
        def wallet_sum(rows, currency):
            return sum(float(x.get("wallet_total", x.get("total", 0)) or 0) for x in rows
                       if str(x.get("wallet_currency", x.get("currency", "EGP"))).upper() == currency)
        sales_egp=wallet_sum(done,"EGP"); sales_usd=wallet_sum(done,"USD")
        reserved_egp=wallet_sum(open_orders,"EGP"); reserved_usd=wallet_sum(open_orders,"USD")
        refunded_egp=wallet_sum(refunded_orders,"EGP"); refunded_usd=wallet_sum(refunded_orders,"USD")
        sales_egp_equiv=sum(float(x.get("total",0) or 0) for x in done)
        reserved_egp_equiv=sum(float(x.get("total",0) or 0) for x in open_orders)
        refunded_egp_equiv=sum(float(x.get("total",0) or 0) for x in refunded_orders)
        costs=sum(float(x.get("actual_cost",0) or 0) for x in done)
        profit=sum(float(x.get("profit",0) or 0) for x in done)
        edit(cid,mid,f"📊 <b>تقارير TopReach</b>\n\n✅ الطلبات المكتملة: {len(done)}\n💰 المبيعات: {sales_egp:.2f} EGP + {sales_usd:.2f} USD\n↔️ ما يعادلها بالجنيه وقت تسجيل الطلبات: {sales_egp_equiv:.2f} EGP\n💸 تكاليف الموردين: {costs:.2f} EGP\n📈 الربح المحقق: {profit:.2f} EGP\n\n🔒 المحجوز: {reserved_egp:.2f} EGP + {reserved_usd:.2f} USD\n↔️ ما يعادله بالجنيه: {reserved_egp_equiv:.2f} EGP\n↩️ المسترد: {refunded_egp:.2f} EGP + {refunded_usd:.2f} USD\n↔️ ما يعادله بالجنيه: {refunded_egp_equiv:.2f} EGP\n\n⚠️ الأرباح قبل رسوم الدفع والتشغيل.",[[{"text":"⬅ لوحة الأدمن", "callback_data":"admin_back"}]])
    elif data == "admin_topup":
        lst = get_list("topreach:pending_topup")
        if not lst: edit(cid, mid, "مفيش شحن معلق."); return
        kb = []
        details=[]
        for i, x in enumerate(lst):
            cur=x.get("currency","EGP")
            method=str(x.get("method") or "غير محدد")
            if method == "Binance":
                proof_label = "📷 صورة إثبات مرفقة" if x.get("proof_file_id") else f"🧾 إثبات: {esc(x.get('proof') or 'غير مرفق')}"
                proof_caption = str(x.get("proof_caption") or "").strip()
                caption_line = f"\n📝 تعليق العميل: {esc(proof_caption)}" if proof_caption else ""
                details.append(f"\n🟡 <b>Binance | شحن #{x.get('no')}</b>\n👤 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} {cur}\n{proof_label}{caption_line}")
                if x.get("proof_file_id"):
                    photo_caption = f"إثبات تحويل Binance لطلب #{x.get('no')} | العميل {x.get('uid')} | {x.get('amount')} {cur}"
                    if proof_caption:
                        photo_caption += "\nتعليق العميل: " + proof_caption[:250]
                    tg("sendPhoto",{"chat_id":str(cid),"photo":x.get("proof_file_id"),"caption":photo_caption})
            else:
                details.append(f"\n📱 <b>{esc(method)} | شحن #{x.get('no')}</b>\n👤 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} {cur}\n🔑 كود العملية: <code>{esc(x.get('proof'))}</code>")
            kb.append([{"text": f"✅ اعتماد #{x.get('no')} - {esc(x.get('amount'))} {cur}", "callback_data": f"at_ok:{x.get('no')}"}, {"text": f"❌ رفض #{x.get('no')}", "callback_data": f"at_no:{x.get('no')}"}])
        edit(cid, mid, "⏳ <b>طلبات الشحن المعلقة</b>\nراجع بيانات التحويل وتأكد من استلام المبلغ فعليًا قبل الاعتماد:" + "".join(details), kb)
    elif data.startswith("at_ok:"):
        try:
            no = data.split(":", 1)[1].strip()
            if not no.isdigit(): edit(cid, mid, "رقم طلب الشحن غير صالح."); return
            result = process_topup_admin(no, "done")
            if not result.get("ok"):
                edit(cid, mid, "تمت معالجة طلب الشحن مسبقًا أو تعذر العثور عليه. لم يتم إضافة أي رصيد."); return
            x = result["topup"]
            currency = x.get("currency", "EGP")
            send(result["uid"], f"✅ تم شحن {esc(x.get('amount'))} {currency} - طلب #{x.get('no')}")
            edit(cid, mid, f"✅ تم الشحن #{x.get('no')}.")
        except Exception as exc:
            print("[TOPUP_APPROVAL_ERROR] " + type(exc).__name__, flush=True)
            edit(cid, mid, "تعذر اعتماد الشحن بسبب مشكلة في قاعدة البيانات. لم يتم تأكيد العملية؛ راجع الطلب قبل إعادة المحاولة.")
    elif data.startswith("at_no:"):
        try:
            no = data.split(":", 1)[1].strip()
            if not no.isdigit(): edit(cid, mid, "رقم طلب الشحن غير صالح."); return
            result = process_topup_admin(no, "rejected")
            if not result.get("ok"):
                edit(cid, mid, "تمت معالجة طلب الشحن مسبقًا أو تعذر العثور عليه."); return
            rejected_topup = result["topup"]
            send(result["uid"], f"❌ تم رفض طلب شحنك رقم #{rejected_topup.get('no')} بقيمة {esc(rejected_topup.get('amount'))} {esc(rejected_topup.get('currency','EGP'))}. لم تتم إضافة أي رصيد. لو شايف إن فيه خطأ، تواصل مع الدعم.")
            edit(cid, mid, f"❌ تم رفض طلب الشحن #{rejected_topup.get('no')} وإبلاغ العميل.")
        except Exception as exc:
            print("[TOPUP_REJECTION_ERROR] " + type(exc).__name__, flush=True)
            edit(cid, mid, "تعذر رفض الطلب بسبب مشكلة في قاعدة البيانات. حاول مرة أخرى بعد فحص حالة الطلب.")
    elif data == "admin_search": save_state(uid, {"step": "search_user"}); edit(cid, mid, "🔍 ابعت ID المستخدم:")
    elif data == "admin_users":
        users = db_get("topreach:users", [])
        txt = f"👥 <b>المستخدمين: {len(users)}</b>\n\n"
        for u2 in users[:20]:
            uu = get_user(u2); txt += f"🆔 {esc(u2)} | EGP {wallet_balance(uu, 'EGP'):.2f} | USD {wallet_balance(uu, 'USD'):.2f}\n"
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
        shown_price = wallet_money(service_unit_price(service, user_currency(uid)), user_currency(uid))
        buy_label = f"🛒 اطلب الآن • {shown_price}" if user_lang(uid) != "en" else f"🛒 Order now • {shown_price}"
        back_label = "⬅ نتائج البحث" if user_lang(uid) != "en" else "⬅ Search results"
        edit(cid, mid, service_card(service, uid), [
            [{"text":buy_label,"style":"success","callback_data":f"buy:{sid}"}],
            [{"text":back_label,"style":"primary","callback_data":f"usrsearch_page:{back_page}"}]
        ])
    elif data in ("menu_services", "menu_shop"):
        kb = customer_plats_page(0, uid)
        if not kb: edit(cid, mid, "🛒 <b>المتجر فاضي</b>"); return
        edit(cid, mid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("plats_page:"):
        try: page = int(data.split(":", 1)[1])
        except: page = 0
        kb = customer_plats_page(page, uid)
        edit(cid, mid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb)
    elif data.startswith("platp:"):
        try:
            pl, page_txt = data[len("platp:"):].rsplit(":", 1)
            page = max(0, int(page_txt))
        except:
            edit(cid, mid, "تعذر فتح صفحة الأقسام."); return
        kb, page, total_pages, total_subs = customer_subs_page(pl, page, uid)
        if total_subs == 0:
            edit(cid, mid, "مفيش أقسام في المنصة دي.", [[{"text": "⬅ المنصات", "callback_data": "menu_services"}]])
            return
        edit(cid, mid, (f"{plat_emoji(pl)} <b>{esc(pl)} - Choose a category:</b>\nPage: {page + 1}/{total_pages}" if user_lang(uid) == "en" else f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>\nالصفحة: {page + 1}/{total_pages}"), kb)
    elif data.startswith("plat:"):
        pl = data[5:]
        kb, page, total_pages, total_subs = customer_subs_page(pl, 0, uid)
        if total_subs == 0:
            edit(cid, mid, "مفيش أقسام في المنصة دي.", [[{"text": "⬅ المنصات", "callback_data": "menu_services"}]])
            return
        edit(cid, mid, (f"{plat_emoji(pl)} <b>{esc(pl)} - Choose a category:</b>\nPage: {page + 1}/{total_pages}" if user_lang(uid) == "en" else f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>\nالصفحة: {page + 1}/{total_pages}"), kb)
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
        # Each subsection is ordered by the actual retail price shown to this
        # customer (EGP or USD), never by provider cost or insertion order.
        catalog_currency = user_currency(uid)
        servs = sorted(servs, key=lambda item: service_catalog_sort_key(item, catalog_currency))
        size = 8
        total_pages = max(1, (len(servs) + size - 1) // size)
        page = max(0, min(page, total_pages - 1))
        start = page * size
        chunk = servs[start:start + size]
        kb = []
        key = __import__("hashlib").sha1((str(pl) + "\0" + str(sub)).encode("utf-8")).hexdigest()[:12]
        for item in chunk:
            shown_price = wallet_money(service_unit_price(item, user_currency(uid)), user_currency(uid))
            shown_name = provider_display_name(item, user_lang(uid))
            kb.append([{"text": f"{plat_emoji(pl)} {esc(shown_name)} - {esc(shown_price)} / 1000", "callback_data": f"servp:{item['id']}|{page}"}])

        if total_pages > 1:
            nav = []
            if page > 0:
                nav.append({"text": "⬅ السابق", "callback_data": f"subp:{key}:{page - 1}"})
            nav.append({"text": f"{page + 1}/{total_pages}", "callback_data": f"subp:{key}:0"})
            if page < total_pages - 1:
                nav.append({"text": "التالي ➡", "callback_data": f"subp:{key}:{page + 1}"})
            kb.append(nav)

        kb.append([{"text": "⬅ Categories" if user_lang(uid) == "en" else "⬅ الأقسام", "callback_data": f"plat:{pl}"}])
        representative = next((x for x in servs if str(x.get("sub", "")) == str(sub)), {})
        shown_sub = customer_safe_catalog_text(provider_display_sub(representative, user_lang(uid)), "Other Services" if user_lang(uid) == "en" else "خدمات متنوعة") if representative else tr_text(sub, user_lang(uid))
        if user_lang(uid) == "en":
            section_body = f"📂 <b>{esc(tr_text(ar_platform(pl), 'en'))} - {esc(shown_sub)}</b>\nServices: {len(servs)}\nPage: {page + 1}/{total_pages}"
        else:
            section_body = f"📂 <b>{esc(ar_platform(pl))} - {esc(shown_sub)}</b>\nعدد الخدمات: {len(servs)}\nالصفحة: {page + 1}/{total_pages}"
        edit(cid, mid, section_body, kb)
    elif data.startswith("servp:") or data.startswith("serv:"):
        if data.startswith("servp:"):
            try: sid, page_txt = data[6:].rsplit("|", 1); page = max(0, int(page_txt))
            except: edit(cid, mid, "تعذر فتح الخدمة."); return
        else:
            sid = data[5:]; page = 0
        services = get_services()
        s = next((x for x in services if str(x.get("id")) == str(sid)), None)
        if not s or s.get("hidden") or is_sub_hidden(s["platform"], s.get("sub", "")): return
        # Fetch the supplier's original description only when this service is opened.
        # A description entered by the TopReach admin always takes precedence.
        try:
            ensure_smmkk_service_description(s)
        except Exception:
            pass
        key = __import__("hashlib").sha1((str(s["platform"]) + "\0" + str(s.get("sub", ""))).encode("utf-8")).hexdigest()[:12]
        shown_price = wallet_money(service_unit_price(s, user_currency(uid)), user_currency(uid))
        buy_label = f"🛒 اطلب الآن • {shown_price}" if user_lang(uid) != "en" else f"🛒 Order now • {shown_price}"
        back_label = "⬅ رجوع" if user_lang(uid) != "en" else "⬅ Back"
        edit(cid, mid, service_card(s, uid), [
            [{"text": buy_label, "style": "success", "callback_data": f"buy:{sid}"}],
            [{"text": back_label, "style": "primary", "callback_data": f"subp:{key}:{page}"}]
        ])
    elif data.startswith("buy:"):
        sid = data[4:]; s = next((x for x in get_services() if x["id"] == sid), None)
        if not s or s.get("hidden"): return
        save_state(uid, {"step": "order_link", "sid": sid})
        tg("deleteMessage", {"chat_id": cid, "message_id": mid})
        send(cid, f"🛒 <b>{esc(provider_display_name(s, user_lang(uid)))}</b>\n\n{service_input_prompt(s, uid)}")
    if data == "menu_topup":
        body,kb=wallet_topup_screen(uid); edit(cid,mid,body,kb); return
    elif data == "wallet_add_funds":
        edit(cid,mid,"💳 <b>اختر طريقة شحن الرصيد</b>" if user_lang(uid)!="en" else "💳 <b>Choose a top-up method</b>",wallet_topup_methods(uid)); return
    elif data == "wallet_cancel_flow":
        clear_state(uid)
        body,kb=wallet_topup_screen(uid)
        edit(cid,mid,body,kb); return
    elif data == "wallet_topup_history":
        rows=[x for x in get_list("topreach:all_topups") if str(x.get("uid"))==str(uid)]
        rows=sorted(rows,key=lambda x:int(x.get("created_at",0) or 0),reverse=True)[:10]
        if not rows: history_text="🧾 لا توجد عمليات شحن سابقة." if user_lang(uid)!="en" else "🧾 No top-up history yet."
        else: history_text="🧾 <b>سجل الشحن</b>\n\n"+"\n".join(f"• {esc(x.get('reference') or x.get('proof') or ('#'+str(x.get('no'))))} — {esc(x.get('amount'))} {esc(x.get('currency','EGP'))} — {esc(x.get('status'))}" for x in rows)
        edit(cid,mid,history_text,[[{"text":"⬅ رجوع" if user_lang(uid)!="en" else "⬅ Back","callback_data":"menu_topup","style":"primary"}]]); return
    elif data == "topup_local_info":
        edit(cid,mid,egypt_topup_unavailable_text(),[[{"text":"⬅ رجوع","callback_data":"menu_topup"}]])
    elif data == "binance_deposit":
        user=get_user(uid)
        if not has_verified_wallet_country(uid):
            edit(cid,mid,"🟡 <b>شحن عبر Binance</b>\nBinance متاح للجميع، لكن يجب التحقق من دولة الحساب أولًا لتحديد عملة المحفظة الصحيحة.",[[{"text":"🌍 تحقق من الدولة","callback_data":"wallet_country_verify"}],[{"text":"⬅ رجوع","callback_data":"menu_topup"}]]); return
        cfg=payment_cfg(); cur=user_currency(uid); save_state(uid,{"step":"binance_amount","currency":cur})
        edit(cid,mid,f"🟡 <b>شحن عبر Binance</b>\nعملة محفظتك: <b>{cur}</b>\n\n📷 أرسلت لك صورة QR الخاصة بالدفع بالأسفل. امسحها من تطبيق Binance وتأكد من ظهور الحساب HAMED_ANANY قبل التحويل.\n\nابعت مبلغ الإيداع بعملة {cur} بعد مراجعة تفاصيل الدفع داخل التطبيق.",[[{"text":"❌ إلغاء","callback_data":"wallet_cancel_flow","style":"danger"}]])
        if not send_binance_qr(cid,cfg,cur,user_lang(uid)): send(cid,"⚠️ QR delivery failed. No transfer was started; please try again later." if user_lang(uid) == "en" else "⚠️ تعذر إرسال صورة QR الآن. لم يتم بدء التحويل؛ حاول مرة أخرى لاحقًا.")
        return
    elif data == "sha7nawy_start":
        if not is_verified_egyptian(uid):
            edit(cid,mid,"❌ بوابة المحافظ المصرية متاحة للحسابات المصرية بعد تأكيد الدولة.",[[{"text":"🌍 تحقق من الدولة","callback_data":"wallet_country_verify","style":"primary"}],[{"text":"❌ إلغاء","callback_data":"menu_topup","style":"danger"}]]); return
        edit(cid,mid,"اختار المحفظة الإلكترونية:",[[{"text":"📱 Vodafone Cash","callback_data":"sha7nawy_method:vf_cash","style":"danger"}],[{"text":"📱 Etisalat Cash","callback_data":"sha7nawy_method:et_cash","style":"success"}],[{"text":"❌ إلغاء","callback_data":"wallet_cancel_flow","style":"danger"}]])
    elif data.startswith("sha7nawy_method:"):
        if not is_verified_egyptian(uid):
            edit(cid,mid,"❌ الخدمة متاحة للحسابات المصرية فقط."); return
        method=data.split(":",1)[1]
        if method not in ("vf_cash","et_cash"): return
        label="فودافون كاش" if method=="vf_cash" else "اتصالات كاش"
        save_state(uid,{"step":"sha7nawy_amount","method":method,"method_label":label})
        prompt=(f"Enter the amount to add in EGP via {label} (5–10,000)." if user_lang(uid)=="en" else f"اكتب قيمة الرصيد اللي عاوز تضيفه بالجنيه، مثال: 500\n\nاكتب cancel للإلغاء.")
        edit(cid,mid,prompt,[[{"text":"❌ Cancel" if user_lang(uid)=="en" else "❌ إلغاء","callback_data":"wallet_cancel_flow","style":"danger"}]])
    elif data in ("topup_vod", "topup_ets"):
        if not is_verified_egyptian(uid):
            edit(cid, mid, "❌ " + egypt_topup_unavailable_text(), [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
        method = "vf_cash" if data == "topup_vod" else "et_cash"
        label = "فودافون كاش" if method == "vf_cash" else "اتصالات كاش"
        save_state(uid, {"step": "sha7nawy_amount", "method": method, "method_label": label})
        edit(cid, mid, f"اكتب مبلغ الشحن بالجنيه المصري (من 5 إلى 10,000 جنيه) عبر {label}.\nالمبلغ لازم يكون رقمًا صحيحًا بدون كسور.", [[{"text": "❌ إلغاء", "callback_data": "wallet_cancel_flow","style":"danger"}]])
    elif data == "confirm_order":
        st = get_state(uid)
        if st.get("step") not in ("order_confirm", "order_payment_source"): edit(cid, mid, "الطلب انتهى."); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): edit(cid, mid, "الخدمة مش موجودة."); return
        if not has_verified_wallet_country(uid):
            edit(cid, mid, "🌍 لازم نتحقق من دولة حسابك الأول علشان نحدد عملة المحفظة والسعر الصحيح.", [[{"text":"🌍 تحقق من الدولة","callback_data":"wallet_country_verify"}]])
            return
        cur = user_currency(uid)
        total, wallet_total, _unit_price = order_amounts(s, st["qty"], cur, api=False)
        user = get_user(uid)
        ensure_wallet_schema(user)
        topup_available = wallet_balance(user, cur, "available")
        earnings_available = earnings_balance(user, cur, "available")
        rows = []
        if topup_available + 0.000001 >= wallet_total:
            rows.append([{"text":f"💳 الدفع من رصيد الشحن — {wallet_money(topup_available, cur)}","callback_data":"confirm_order_wallet:topup"}])
        if earnings_available + 0.000001 >= wallet_total:
            rows.append([{"text":f"💸 الدفع من الأرباح — {wallet_money(earnings_available, cur)}","callback_data":"confirm_order_wallet:earnings"}])
        if not rows:
            edit(cid, mid, f"❌ لا يوجد رصيد كافٍ في أي من المحفظتين.\nالمطلوب: {wallet_money(wallet_total, cur)}\nرصيد الشحن: {wallet_money(topup_available, cur)}\nرصيد الأرباح: {wallet_money(earnings_available, cur)}")
            return
        rows.append([{"text":"❌ إلغاء","callback_data":"cancel_order"}])
        save_state(uid, {**st, "step":"order_payment_source"})
        edit(cid, mid, f"💳 <b>اختر المحفظة للدفع</b>\n\nالخدمة: {esc(s.get('name'))}\nالمبلغ المطلوب: <b>{esc(wallet_money(wallet_total, cur))}</b>\n\nسيتم الخصم من المحفظة المختارة فقط.", rows)
        return
    elif data.startswith("confirm_order_wallet:"):
        st = get_state(uid)
        if st.get("step") != "order_payment_source": edit(cid, mid, "انتهت جلسة اختيار المحفظة. افتح الطلب مرة أخرى."); return
        wallet_bucket = data.split(":",1)[1]
        if wallet_bucket not in ("topup","earnings"): edit(cid,mid,"اختيار محفظة غير صالح."); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): edit(cid, mid, "الخدمة مش موجودة."); return
        if not has_verified_wallet_country(uid):
            edit(cid, mid, "🌍 لازم نتحقق من دولة حسابك الأول علشان نحدد عملة المحفظة والسعر الصحيح.", [[{"text":"🌍 تحقق من الدولة","callback_data":"wallet_country_verify"}]])
            return
        cur = user_currency(uid)
        total, wallet_total, _unit_price = order_amounts(s, st["qty"], cur, api=False)
        ord_obj = {"uid": uid, "sid": st["sid"], "name": s["name"], "link": st["link"], "qty": st["qty"], "total": total,
            **({"comments": st.get("comments", "")} if service_provider_kind(s) == "custom_comments" else {}), "estimated_cost": round(float(s.get("cost", 0)) * st["qty"] / 1000, 2), "actual_cost": None, "profit": None, "supplier": s.get("supplier", "manual"), "supplier_service_id": s.get("supplier_service_id", ""), "api_enabled": False, "supplier_order_id": "", "status": "pending", "currency": cur, "wallet_currency": cur, "wallet_total": wallet_total, "wallet_bucket": wallet_bucket}
        created = create_order_atomic(uid, ord_obj, mid)
        if not created.get("ok"):
            if created.get("code") == "insufficient_funds":
                avail = float(created.get("available", 0) or 0)
                display_available = avail if cur == "EGP" else avail * currency_fx_rate()
                edit(cid, mid, f"❌ رصيدك مش كافي.\nالمتاح: {esc(wallet_money(avail, cur))}\nالمطلوب: {esc(wallet_money(wallet_total, cur))}"); return
            edit(cid, mid, "⚠️ لم يتم إنشاء الطلب أو حجز الرصيد. قاعدة البيانات رفضت العملية لحماية رصيدك. حاول مرة أخرى.")
            return
        if created.get("duplicate"):
            edit(cid, mid, f"✅ طلبك #{created['order'].get('no')} تم استلامه بالفعل، ولم يتم خصم الرصيد مرة أخرى.")
            return
        ord_obj = created["order"]
        no = ord_obj["no"]
        cfg = supplier_cfg()
        approval_required = (
            cfg.get("mode") != "automatic"
            and str(s.get("supplier") or "").lower() == "smmkk"
            and bool(s.get("api_enabled"))
            and service_provider_kind(s) in ("default", "custom_comments")
        )
        notify_admin_event(
            "📦 طلب جديد بانتظار المراجعة" if approval_required else "📦 طلب جديد",
            f"رقم الطلب: <b>#{esc(no)}</b>\nالعميل: <code>{esc(uid)}</code>\nالخدمة: {esc(ord_obj.get('name'))}\nالكمية: {esc(ord_obj.get('qty'))}\nالمبلغ المحجوز: {esc(wallet_money(wallet_total, cur))}\nالحالة: " + ("بانتظار موافقتك ثم الإرسال للمزود" if approval_required else "طلب جديد"),
            "admin_orders",
        )
        if approval_required:
            intro = (
                f"⏳ <b>تم استلام طلبك #{no} بنجاح، وهو الآن بانتظار مراجعة الإدارة.</b>\nسيتم إرساله للتنفيذ تلقائيًا بعد الموافقة."
                if user_lang(uid) == "ar"
                else f"⏳ Your order #{no} has been received and is awaiting admin approval.\nIt will be submitted automatically once approved."
            )
        else:
            intro = (
                f"⏳ <b>تم استلام طلبك #{no} بنجاح، وجارٍ تجهيز طلبك.</b>"
                if user_lang(uid) == "ar"
                else f"⏳ Your order #{no} has been received and is being prepared."
            )
        clear_state(uid)
        edit(cid, mid, intro + f"\n\n🛒 {esc(provider_display_name(s, user_lang(uid)))}\n🔗 {esc(st['link'])}\n📊 الكمية: {esc(st['qty'])}\n💰 المبلغ المحجوز: {esc(wallet_money(wallet_total, cur))}")

        if cfg.get("mode")=="automatic" and s.get("supplier")=="smmkk" and s.get("api_enabled") and s.get("supplier_service_id") and service_provider_kind(s) in ("default", "custom_comments"):
            try:
                if not supplier_service_is_current(s.get("supplier_service_id")):
                    raise ValueError("معرف خدمة المورد غير موجود في أحدث قائمة SMMKK. تم إيقاف الإرسال لحماية الطلب.")
                add_params = {"service": str(s.get("supplier_service_id")), "link": st["link"]}
                if service_provider_kind(s) == "custom_comments":
                    add_params["comments"] = st.get("comments", "")
                else:
                    add_params["quantity"] = int(st["qty"])
                result=supplier_request("add", **add_params)
                if isinstance(result,dict) and result.get("order"):
                    charge_egp = None
                    if result.get("charge") is not None:
                        try:
                            fx = float(cfg.get("usd_egp", 0) or 0)
                            if fx > 0:
                                charge_egp = round(float(result.get("charge")) * fx, 2)
                        except (TypeError, ValueError, OverflowError):
                            charge_egp = None
                    attached = update_supplier_submission_atomic(
                        no, uid, "attached", supplier_order_id=result.get("order"), actual_cost=charge_egp
                    )
                    if not attached.get("ok"):
                        raise RuntimeError("المورد قبل الطلب لكن تعذر حفظ رقم المورد ذريًا: " + str(attached.get("code", "unknown")))
                    edit(cid,mid,f"🔄 <b>طلبك #{no} قيد التنفيذ الآن.</b>\n\n🛒 {esc(provider_display_name(s, user_lang(uid)))}\n💰 المبلغ المحجوز: {esc(wallet_money(wallet_total, cur))}")
                    send(ADMIN_ID,f"🤖 طلب تلقائي #{no} أُرسل إلى SMMKK.\nمعرف المورد: {esc(result.get('order'))}\nالخدمة: {esc(provider_display_name(s, user_lang(uid)))}\nالكمية: {esc(st['qty'])}")
                else:
                    raise ValueError(str(result.get("error","استجابة المورد لم تتضمن رقم الطلب.")) if isinstance(result,dict) else "استجابة غير متوقعة من المورد.")
            except Exception as e:
                # Keep funds held: network timeouts can be ambiguous; admin must verify supplier orders before retrying.
                try:
                    uncertain = update_supplier_submission_atomic(no, uid, "uncertain", error=str(e))
                    if uncertain.get("attached"):
                        print("[SUPPLIER_ORDER_ALREADY_ATTACHED] " + str(no), flush=True)
                except Exception as update_exc:
                    print("[SUPPLIER_SUBMISSION_STATE_ERROR] {} {}".format(no, type(update_exc).__name__), flush=True)
                send(cid,f"⏳ تم استلام طلبك #{no}، لكن تعذر تأكيد بدء التنفيذ حاليًا. طلبك قيد المراجعة، ورصيدك ما زال محجوزًا لحين تحديث الحالة.")
                notify_admin_event(
                    "⚠️ تعذر تأكيد إرسال طلب التزويد للمزود",
                    f"رقم الطلب: <b>#{esc(no)}</b>\nالعميل: <code>{esc(uid)}</code>\nالخدمة: {esc(provider_display_name(s, user_lang(uid)))}\nالكمية: {esc(st.get('qty'))}\nالسبب: <code>{esc(str(e)[:300])}</code>\nالرصيد ما زال محجوزًا؛ تحقق من حالة الطلب لدى المزود قبل إعادة الإرسال.",
                    "admin_orders",
                )
        else:
            if s.get("supplier") == "smmkk" and service_provider_kind(s) == "unsupported":
                notify_admin_event(
                    "⚠️ طلب تزويد يحتاج تنفيذًا يدويًا",
                    f"رقم الطلب: <b>#{esc(no)}</b>\nالعميل: <code>{esc(uid)}</code>\nالخدمة: {esc(provider_display_name(s, user_lang(uid)))}\nكود خدمة المورد: <code>{esc(s.get('supplier_service_id'))}</code>\nنوع الخدمة: <code>{esc(s.get('provider_type'))}</code>",
                    "admin_orders",
                )
            # Centralized notify_admin_event() above sends the actionable new-order alert.
    elif data == "cancel_order": clear_state(uid); edit(cid, mid, "❌ اتلغى الطلب.")
def ai_support_reply(uid, cid, user_text):
    """Free-tier AI support. It can explain policies but cannot change balances or orders."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        if user_lang(uid) == "en":
            send(cid, "⚠️ AI support is not configured right now. You can contact human support: " + support_link())
        else:
            send(cid, "⚠️ خدمة الدعم الذكي غير مهيأة حاليًا. تقدر تتواصل مع الدعم البشري: " + support_link())
        return
    clean_message = str(user_text or "").strip()
    if not clean_message:
        send(cid, "Please enter your question so I can help." if user_lang(uid) == "en" else "اكتب سؤالك علشان أقدر أساعدك.")
        return
    if len(clean_message) > 2000:
        send(cid, "⚠️ Your message is too long. Keep it under 2,000 characters." if user_lang(uid) == "en" else "⚠️ الرسالة طويلة. اختصر سؤالك في 2000 حرف كحد أقصى.")
        return
    today = time.strftime("%Y-%m-%d", time.gmtime())
    quota_key = f"topreach:ai_support_quota:{uid}"
    quota = db_get(quota_key, {})
    if not isinstance(quota, dict) or quota.get("date") != today:
        quota = {"date": today, "count": 0}
    if int(quota.get("count", 0) or 0) >= 10:
        if user_lang(uid) == "en":
            send(cid, "You've reached the daily free AI support limit (10 messages). Try again tomorrow or contact " + support_link())
        else:
            send(cid, "وصلت للحد المجاني اليومي للدعم الذكي (10 رسائل). جرّب مرة أخرى غدًا أو تواصل مع " + support_link())
        return
    history_key = f"topreach:ai_support_history:{uid}"
    history = db_get(history_key, [])
    if not isinstance(history, list):
        history = []
    if user_lang(uid) == "en":
        system_prompt = (
            "You are a customer-support assistant inside the TopReach digital marketing services bot. "
            "Always reply in clear English only. Never use Arabic characters or Arabic words. Be concise and calm. "
            "Do not claim to be human. Never invent prices, order statuses, delivery times, or policies. "
            "You may use only the current customer's read-only account facts provided in this prompt; you cannot change balances or create, cancel, or refund orders. "
            "Never ask for passwords, verification codes, API keys, or confidential payment data. "
            "For an order-status question, ask for the order number and direct the customer to My Orders or human support. "
            "For account checks or financial actions, explain that human support must review the case. "
            "Do not promise refunds or service delivery before administrator confirmation. "
            "TopReach is the service name. Wallet top-ups use the methods shown in the bot and require administrator review. "
            "Service prices and limits appear on each service card before order confirmation. "
            "Human support: " + SUPPORT + ". If you do not know the answer, say so and direct the customer to human support."
        )
    else:
        system_prompt = (
            "أنت موظف دعم عملاء مساعد داخل بوت TopReach لخدمات التسويق الإلكتروني. "
            "أجب بالعربية المصرية فقط، ولا تستخدم أي كلمات أو حروف إنجليزية في ردك إلا أسماء الخدمات والعلامات التجارية والروابط والأكواد الضرورية. أجب باختصار وهدوء. "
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
                " | الإجمالي: " + str(row.get("wallet_total", row.get("total", "غير محدد"))) + " " + str(row.get("wallet_currency", row.get("currency", currency)))
            )
        for row in pending_orders:
            if not any(str(x.get("no")) == str(row.get("no")) for x in recent_rows):
                order_lines.append(
                    "طلب معلق #" + str(row.get("no", "غير محدد")) +
                    " | الخدمة: " + str(row.get("name", "غير محددة"))[:80] +
                    " | الإجمالي: " + str(row.get("wallet_total", row.get("total", "غير محدد"))) + " " + str(row.get("wallet_currency", row.get("currency", currency)))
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
            "\n\nبيانات موثوقة للعميل الحالي فقط (للقراءة فقط):" +
            "\nالرصيد المتاح: " + display_balance(wallet_balance(account, currency, "available")) + " " + str(currency) +
            "\nالرصيد المحجوز: " + display_balance(wallet_balance(account, currency, "held")) + " " + str(currency) +
            "\nطلبات العميل الأخيرة:\n" + ("\n".join(order_lines) if order_lines else "لا توجد طلبات مسجلة في السجلات المتاحة.")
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


def handle_text(uid, cid, text, message_id=None):
    restricted_wallet_menus = (
        "🔎 بحث عن خدمة", "بحث عن خدمة", "🔎 Search Services", "Search Services",
        "🏠 القائمة", "القائمة", "🏠 Menu", "Menu",
        "🚀 خدمات التزويد", "خدمات التزويد",
        "👤 حسابي", "حسابي", "👤 My Account", "My Account",
        "🔌 قسم API", "قسم API", "API", "🔌 API",
        "🛍 متجر الحسابات", "➕ بيع حساب", "📦 حساباتي المعروضة", "💸 أرباحي والسحب",
        "🛍 Account Market", "➕ Sell Account", "📦 My Listings", "💸 Earnings & withdrawals",
    )
    if text.startswith("/") or text in BOTTOM_TEXTS:
        clear_state(uid)
        # Marketplace keeps its own Redis conversation state; clear it too before routing navigation buttons.
        account_market._clear_state(uid)
        if text.startswith("/admin"):
            if can_admin(uid): admin_panel(cid)
            else: send(cid, "❌ انت مش أدمن.")
            return
        if text.startswith("/start"): send(cid, "👋 أهلاً بيك في TopReach", bottom=True); return
        if text.startswith("/wipe") or text.startswith("/reset"):
            if is_admin(uid):
                try:
                    wipe_all()
                    send(cid, "✅ تم مسح بيانات المتجر فقط. أرصدة العملاء وسجل الطلبات والشحنات محفوظة.")
                except Exception as exc:
                    send(cid, "⚠️ لم يتم مسح المتجر: " + esc(str(exc)))
            else:
                send(cid, "❌ انت مش أدمن.")
            return
    if account_market.handle_text(uid, cid, text, message_id):
        return
    if text in ("🛍 متجر الحسابات", "🛍 Account Market"):
        account_market.handle_callback(uid, cid, message_id or 0, "market_store")
        return
    if text in ("➕ بيع حساب", "➕ Sell Account"):
        account_market.start_sell(uid, cid)
        return
    if text in ("📦 حساباتي المعروضة", "📦 My Listings"):
        account_market.handle_callback(uid, cid, message_id or 0, "market_my_listings")
        return
    if text in ("💸 أرباحي والسحب", "💸 Earnings & withdrawals"):
        account_market.handle_callback(uid, cid, message_id or 0, "market_payouts")
        return
    if get_state(uid).get("step") == "binance_credential_input":
        if not is_admin(uid):
            clear_state(uid); send(cid, "❌ الإعداد متاح للأدمن الرئيسي فقط."); return
        st = get_state(uid)
        value = text.strip()
        field = st.get("field")
        if not value or len(value) > 512 or any(ord(ch) < 32 for ch in value):
            send(cid, "❌ القيمة غير صالحة. ابعت المفتاح مرة تانية."); return
        db_key = "topreach:secret:binance_api_key" if field == "key" else "topreach:secret:binance_api_secret" if field == "secret" else None
        if not db_key:
            clear_state(uid); send(cid, "❌ انتهت جلسة الإعداد. ابدأ من لوحة الأدمن."); return
        try:
            db_set_strict(db_key, value)
            stored = str(db_get(db_key, "") or "")
            if not hmac.compare_digest(stored, value):
                raise RuntimeError("Credential persistence verification failed.")
            clear_state(uid)
            key_ok, secret_ok = binance_api_credentials_status()
            send(cid, "✅ تم حفظ المفتاح والتحقق من تخزينه.\n"
                 + "API Key: " + ("محفوظ" if key_ok else "غير محفوظ") + "\n"
                 + "Secret Key: " + ("محفوظ" if secret_ok else "غير محفوظ")
                 + "\nبعد إدخال المفتاحين اضغط «اختبار الاتصال».",
                 [[{"text":"🟡 إعدادات Binance API","callback_data":"admin_binance_credentials"}]])
        except Exception as exc:
            print("[BINANCE_CREDENTIAL_SAVE] " + type(exc).__name__, flush=True)
            send(cid, "❌ تعذر حفظ المفتاح في قاعدة البيانات. تأكد من اتصال Redis وحاول مرة أخرى.")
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
    if get_state(uid).get("step") in ("sha7nawy_amount","sha7nawy_phone") and text.strip().lower()=="cancel":
        clear_state(uid); send(cid,"❌ تم إلغاء طلب الشحن." if user_lang(uid)!="en" else "❌ Top-up cancelled."); return
    if get_state(uid).get("step") == "binance_amount":
        amt=valid_amount(text)
        if amt is None or amt > 1000000: send(cid,"❌ اكتب مبلغًا صحيحًا أكبر من صفر وبحد أقصى 1,000,000."); return
        st=get_state(uid)
        if not has_verified_wallet_country(uid) or st.get("currency") != user_currency(uid):
            clear_state(uid); send(cid,"❌ تحقق الدولة غير صالح أو انتهت صلاحيته. أعد التحقق قبل الشحن."); return
        wallet_amount=round(float(amt),2)
        if st["currency"] == "USD":
            expected_usdt, fx_rate = wallet_amount, 1.0
        else:
            fx_rate=currency_fx_rate()
            if fx_rate <= 0:
                send(cid,"⚠️ سعر الصرف غير متاح حاليًا. لم يتم إنشاء طلب شحن؛ حاول لاحقًا."); return
            expected_usdt=round(wallet_amount/fx_rate,8)
        if expected_usdt <= 0:
            send(cid,"❌ المبلغ صغير جدًا بعد تحويل العملة."); return
        st.update({"amount":wallet_amount,"expected_usdt":expected_usdt,"fx_rate":fx_rate,"step":"binance_order_id"}); save_state(uid,st)
        if not send_binance_qr(cid,payment_cfg(),st["currency"],user_lang(uid)):
            clear_state(uid)
            send(cid,"⚠️ تعذر إرسال صورة QR المطابقة لإعدادات Binance. تم إيقاف طلب الشحن؛ لم يتم تسجيل أي عملية. راجع إعدادات UID وصورة QR.")
            return
        if user_lang(uid) == "en":
            send(cid,f"Transfer exactly <b>{expected_usdt:.8f} USDT</b> to the Binance account shown in the QR/details above.\n\nAfter the transfer is completed, send the <b>Order ID</b> shown in Binance payment details. The bot will verify it automatically.")
        else:
            send(cid,f"حوّل مبلغ <b>{expected_usdt:.8f} USDT</b> بالضبط إلى حساب Binance الظاهر في صورة QR وتفاصيل الدفع بالأعلى.\n\nبعد اكتمال التحويل، ابعت <b>Order ID</b> الظاهر في تفاصيل العملية داخل Binance، والبوت هيتحقق منه تلقائيًا.")
        return
    if get_state(uid).get("step") == "binance_order_id":
        order_id=text.strip()
        st=get_state(uid)
        if not has_verified_wallet_country(uid) or st.get("currency") != user_currency(uid):
            clear_state(uid); send(cid,"❌ تحقق الدولة غير صالح. أعد التحقق قبل الشحن."); return
        if not re.fullmatch(r"[0-9]{8,30}", order_id):
            send(cid,"❌ رقم Order ID غير صالح. ابعت الرقم كما يظهر في تفاصيل Binance."); return
        verified=verify_binance_pay_order(order_id,st.get("expected_usdt"),payment_cfg().get("binance_uid"))
        if not verified.get("ok"):
            messages={"binance_unavailable":"⚠️ تعذر الاتصال بـ Binance حاليًا. لم يتم إضافة أي رصيد. حاول لاحقًا.","order_not_found":"❌ لم نعثر على Order ID في سجل Binance Pay. تأكد من الرقم وأن التحويل مكتمل.","wrong_receiver":"❌ التحويل ليس واردًا إلى حساب TopReach.","not_incoming_usdt":"❌ العملية ليست تحويل USDT واردًا.","amount_mismatch":"❌ مبلغ التحويل لا يطابق المبلغ المطلوب.","unsupported_order_type":"❌ نوع العملية غير مدعوم للشحن التلقائي.","missing_transaction_id":"⚠️ بيانات العملية غير مكتملة؛ لم تتم إضافة الرصيد."}
            if verified.get("code") == "binance_unavailable":
                diagnostic = str(verified.get("detail") or "No diagnostic detail")[:300]
                try: send(ADMIN_ID, "⚠️ <b>Binance API connection diagnostic</b>\n<code>" + esc(diagnostic) + "</code>\nلم يتم إضافة أي رصيد.")
                except Exception: pass
            send(cid,messages.get(verified.get("code"),"❌ تعذر التحقق من العملية. لم يتم إضافة أي رصيد.")); return
        txid=verified["transaction_id"]
        tobj={"uid":uid,"amount":round(float(st["amount"]),2),"currency":st["currency"],"method":"Binance","proof":order_id,"order_id":order_id,"transaction_id":txid,"binance_amount_usdt":verified["amount_usdt"],"fx_rate":st.get("fx_rate"),"status":"pending","created_at":int(time.time())}
        created=create_topup_atomic(tobj,"binance:"+uid+":"+order_id,unique_reference="binance_tx:"+txid)
        if not created.get("ok"):
            send(cid,"❌ رقم العملية مسجل بالفعل أو تعذر تسجيله. لم تتم إضافة أي رصيد."); return
        tobj=created["topup"]
        if created.get("duplicate"):
            send(cid,"✅ رقم العملية مسجل بالفعل. لم تتم إضافة رصيد مرة أخرى."); clear_state(uid); return
        try:
            processed=process_topup_admin(tobj["no"],"done")
        except Exception as exc:
            print("[BINANCE_AUTO_CREDIT_ERROR] "+type(exc).__name__,flush=True); processed={"ok":False}
        clear_state(uid)
        if processed.get("ok"):
            send(cid,f"✅ تم التحقق من تحويل Binance وإضافة {tobj['amount']:.2f} {tobj['currency']} إلى محفظتك.\nرقم الشحن: #{tobj['no']}")
        else:
            send(cid,"⏳ تم التحقق من التحويل وتسجيله، لكن تعذر تحديث المحفظة تلقائيًا. لم نكرر العملية؛ تم إرسالها للمراجعة الإدارية.")
            notify_admin_event(
                "⚠️ تم التحقق من تحويل Binance لكن تعذر إضافة الرصيد تلقائيًا",
                fmt_full_topup(tobj) + "\nلم يتم تكرار الإضافة؛ يلزم مراجعة الطلب يدويًا.",
                "admin_topup",
            )
        return
    if get_state(uid).get("step") == "ai_support":
        ai_support_reply(uid, cid, text)
        return
    if text in ("🔎 بحث عن خدمة", "بحث عن خدمة", "🔎 Search Services", "Search Services"):
        save_state(uid, {"step":"service_search_query"})
        send(cid, "🔎 ابعت اسم الخدمة بالعربي أو بالإنجليزي أو كود الخدمة للبحث." if user_lang(uid)!="en" else "🔎 Send the service name in Arabic or English, or enter its service code.")
        return
    if text in ("🏠 القائمة", "القائمة", "🏠 Menu", "Menu"):
        kb = customer_plats_page(0, uid)
        if not kb: send(cid, "🛒 <b>المتجر فاضي</b>"); return
        send(cid, "🏠 <b>القائمة - اختر المنصة:</b>", kb); return
    if text in ("🚀 خدمات التزويد", "خدمات التزويد"):
        kb = customer_plats_page(0, uid)
        if not kb: send(cid, "🛒 <b>المتجر فاضي</b>"); return
        send(cid, "🚀 <b>خدمات التزويد - اختر المنصة:</b>", kb); return
    if text in ("💰 شحن رصيد","شحن رصيد","💰 الرصيد","الرصيد","💰 Add Funds","Add Funds"):
        body,kb=wallet_topup_screen(uid); send(cid,body,kb); return
    if text in ("💳 طلب شحن رصيد","طلب شحن رصيد","➕ طلب شحن رصيد"):
        send(cid,"💳 <b>اختر طريقة شحن الرصيد</b>",wallet_topup_methods(uid)); return
    if text in ("👤 حسابي", "حسابي", "👤 My Account", "My Account"):
        u = get_user(uid); cur = user_currency(uid)
        market_earnings = u.get("earnings", {}) if isinstance(u.get("earnings"), dict) else {}
        earnings_line = wallet_money(float(market_earnings.get(cur, 0) or 0), cur)
        topup_line = wallet_money(wallet_balance(u, cur, 'available'), cur)
        send(cid, f"👤 <b>حسابك</b>\n🆔 <code>{esc(uid)}</code>\n💱 العملة: {cur}\n\n💳 <b>رصيد الشحن:</b> {esc(topup_line)}\n💸 <b>رصيد الأرباح:</b> {esc(earnings_line)}\n\nاختر المحفظة المناسبة عند شراء خدمة أو حساب.", [[{"text":"💸 Earnings & withdrawals" if user_lang(uid)=="en" else "💸 أرباحي والسحب","callback_data":"market_payouts"}], [{"text":"🔌 قسم API","callback_data":"menu_api"}], [{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]); return
    if text in ("📋 طلباتي", "طلباتي", "📋 My Orders", "My Orders"):
        u = get_user(uid); po = [x for x in get_list("topreach:pending_orders") if str(x.get("uid")) == str(uid)]
        txt = ""
        if po: txt += "⏳ <b>طلبات معلقة:</b>\n" + "\n".join([f"- #{esc(x.get('no'))} {esc(localized_catalog_text(x.get('name','خدمة'), user_lang(uid), 'Service' if user_lang(uid) == 'en' else 'خدمة'))} - {esc(wallet_money(x.get('wallet_total', x.get('total',0)), x.get('wallet_currency', x.get('currency','EGP'))))} (محجوز)" for x in po]) + "\n\n"
        if not u.get("orders") and not po: txt = "📦 مفيش طلبات."
        elif u.get("orders"): txt += "✅ <b>طلبات مكتملة:</b>\n" + "\n".join([f"- #{esc(o.get('no'))} {esc(localized_catalog_text(o.get('name','خدمة'), user_lang(uid), 'Service' if user_lang(uid) == 'en' else 'خدمة'))} - {esc(wallet_money(o.get('total',0), o.get('currency','EGP')))}" for o in u.get("orders", [])])
        send(cid, txt, [[{"text": "⬅ القائمة الرئيسية", "callback_data": "menu_home"}]]); return
    if text in ("🌐 تابعنا", "تابعنا", "🌐 Follow us", "Follow us"):
        send(cid, "🌐 <b>تابع TopReach على منصاتنا الرسمية:</b>\n\nاختر المنصة لفتح صفحتنا الرسمية.", [[{"text": "✈️ قناة Telegram الرسمية", "url": "https://t.me/TopReachPanel"}], [{"text": "📘 صفحة Facebook الرسمية", "url": "https://www.facebook.com/TopReachPanel"}]])
        return
    if text in ("💱 العملة", "💱 Currency", "Currency"):
        send(cid, currency_menu_text(uid), currency_menu_kb(uid)); return
    if text in ("🌐 اللغة", "🌐 اللغة / Language", "🌐 Language", "Language"):
        language_menu(cid); return
    if text in ("🔌 قسم API", "قسم API", "API", "🔌 API"):
        send(cid, user_api_text(uid), user_api_kb(uid)); return
    if text in ("🆘 الدعم", "الدعم", "🆘 Support", "Support"):
        save_state(uid, {"step":"ai_support"})
        if user_lang(uid) == "en":
            support_text = "🤖 <b>Welcome to TopReach AI Support</b>\n\nType your question or describe the issue you're experiencing, and I'll do my best to help. If you need human assistance, contact " + support_link() + ".\n\nTo end the conversation, press the button below or type /start."
            support_button = "⏹ End conversation"
        else:
            support_text = "🤖 <b>مرحبًا بك في مركز دعم TopReach</b>\n\nيسعدنا وجودك معنا! 👋\n\nإذا كان لديك استفسار أو واجهتك أي مشكلة أثناء استخدام TopReach، اكتب رسالتك بالتفصيل، وسنعمل على مساعدتك وإرشادك إلى الحل المناسب.\n\n💬 تحتاج إلى مساعدة مباشرة؟\nيمكنك التواصل مع فريق الدعم عبر التواصل مع " + support_link() + ".\n\n💡 كلما وضّحت تفاصيل استفسارك، استطعنا مساعدتك بشكل أسرع.\n\nلإنهاء المحادثة، اضغط على الزر بالأسفل أو أرسل الأمر /start."
            support_button = "⏹ إنهاء المحادثة"
        send(cid, support_text, [[{"text":support_button,"callback_data":"ai_support_end"}]])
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
        "admin_balance_user": "owner", "admin_balance_select_wallet": "owner",
        "admin_balance_select_op": "owner", "admin_balance_amount": "owner",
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
    if step == "cat_sub_add":
        platform = str(st.get("platform") or "")
        name = clean_text(text)[:60]
        if not platform or not name:
            send(cid, "❌ اسم القسم غير صالح."); return
        existing = get_subs(platform)
        if name in existing:
            send(cid, "❌ القسم موجود بالفعل في هذه المنصة."); return
        custom = get_custom_subs()
        values = custom.get(platform, [])
        if not isinstance(values, list): values = []
        values.append(name)
        custom[platform] = values
        save_custom_subs(custom)
        deleted = get_deleted_subs()
        deleted[platform] = [x for x in deleted.get(platform, []) if str(x) != name]
        save_deleted_subs(deleted)
        clear_state(uid)
        send(cid, f"✅ تم إنشاء القسم الداخلي {esc(name)} داخل {esc(platform)}.", [[{"text": "📁 إدارة الأقسام", "callback_data": f"cat_sections:{category_platform_key(platform)}"}]])
        return
    if step == "cat_sub_edit":
        platform = str(st.get("platform") or "")
        old = str(st.get("old_sub") or "")
        new = clean_text(text)[:60]
        if not platform or not old or not new:
            send(cid, "❌ اسم القسم غير صالح."); return
        if new != old and new in get_subs(platform):
            send(cid, "❌ يوجد قسم آخر بنفس الاسم."); return
        services = get_services()
        for item in services:
            if str(item.get("platform")) == platform and str(item.get("sub")) == old:
                item["sub"] = new
                if item.get("supplier_service_id"):
                    item["admin_category_override"] = True
                    item["admin_platform"] = platform
                    item["admin_sub"] = new
        save_services(services)
        custom = get_custom_subs()
        values = custom.get(platform, [])
        if isinstance(values, list):
            custom[platform] = [new if str(x) == old else x for x in values]
        save_custom_subs(custom)
        deleted = get_deleted_subs()
        deleted[platform] = [x for x in deleted.get(platform, []) if str(x) != new]
        save_deleted_subs(deleted)
        clear_state(uid)
        send(cid, f"✅ تم تعديل اسم القسم من {esc(old)} إلى {esc(new)}.", [[{"text": "📁 إدارة الأقسام", "callback_data": f"cat_sections:{category_platform_key(platform)}"}]])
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
            if s.get("supplier") == "smmkk":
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
                s.pop("admin_description_en", None)
            else:
                manual_desc = manual_desc[:500]
                translated_desc = translate_admin_description_to_english(manual_desc)
                if re.search(r"[\u0600-\u06FF]", manual_desc) and not translated_desc:
                    send(cid, "⚠️ تعذرت ترجمة الوصف تلقائيًا الآن. لم يتم حفظ التعديل حتى لا يظهر الوصف العربي للمستخدمين الأجانب. حاول مرة أخرى بعد قليل.")
                    return
                s["admin_description"] = manual_desc
                s["admin_description_en"] = translated_desc or manual_desc
        save_services(servs); clear_state(uid); send(cid, f"✅ اتعدلت: {esc(provider_display_name(s, user_lang(uid)))}" + ("\nتم حذف وصف الإدارة والعودة لوصف المورد/النص البديل." if step == "edit_desc" and text.strip() in ("-", "مسح الوصف", "حذف الوصف") else "")); return
    if step == "admin_balance_user":
        if not is_admin(uid):
            clear_state(uid); send(cid, "❌ غير مصرح."); return
        target = text.strip()
        if not target.isdigit() or len(target) > 24:
            send(cid, "❌ ابعت Telegram ID صحيحًا بالأرقام فقط."); return
        known_users = db_get("topreach:users", [])
        stored_user = db_get(f"topreach:user:{target}", None)
        if target not in [str(x) for x in known_users if x is not None] and not isinstance(stored_user, dict):
            clear_state(uid); send(cid, f"❌ المستخدم {esc(target)} غير موجود."); return
        user = get_user(target)
        if not isinstance(user, dict) or str(user.get("id")) != target:
            clear_state(uid); send(cid, f"❌ المستخدم {esc(target)} غير موجود."); return
        st = {"step": "admin_balance_select_wallet", "target_uid": target}
        save_state(uid, st)
        edit_text = (
            f"👤 <b>المستخدم {esc(target)}</b>\n\n"
            f"💳 رصيد الشحن: EGP {wallet_balance(user, 'EGP'):.2f} | USD {wallet_balance(user, 'USD'):.2f}\n"
            f"💸 رصيد الأرباح: EGP {earnings_balance(user, 'EGP'):.2f} | USD {earnings_balance(user, 'USD'):.2f}\n\n"
            "اختار المحفظة اللي عايز تعدّلها:"
        )
        send(cid, edit_text, [[{"text": "💳 رصيد الشحن", "callback_data": "admin_balance_wallet:topup"}],
                              [{"text": "💸 رصيد الأرباح", "callback_data": "admin_balance_wallet:earnings"}],
                              [{"text": "❌ إلغاء", "callback_data": "admin_back"}]])
        return
    if step == "admin_balance_amount":
        if not is_admin(uid):
            clear_state(uid); send(cid, "❌ غير مصرح."); return
        amount = valid_amount(text.strip().replace(",", "."))
        if amount is None or amount > 1000000000:
            send(cid, "❌ اكتب مبلغًا أكبر من صفر ولا يتجاوز مليارًا."); return
        amount = round(float(amount), 2)
        target = str(st.get("target_uid") or "")
        bucket = st.get("bucket")
        currency = st.get("currency")
        operation = st.get("operation")
        if not target.isdigit() or bucket not in ("topup", "earnings") or currency not in ("EGP", "USD") or operation not in ("add", "deduct"):
            clear_state(uid); send(cid, "❌ بيانات العملية غير مكتملة. ابدأ من جديد."); return
        try:
            user = get_user(target)
            ensure_wallet_schema(user)
            if bucket == "topup":
                before = wallet_balance(user, currency)
                if operation == "add":
                    wallet_credit(user, amount, currency)
                else:
                    if before + 0.000001 < amount:
                        send(cid, f"❌ الرصيد المتاح غير كافٍ للخصم. الرصيد الحالي: {before:.2f} {currency}."); return
                    user["wallets"][currency]["available"] = round(before - amount, 2)
                    wallet_sync_legacy_fields(user)
                after = wallet_balance(user, currency)
                wallet_name = "رصيد الشحن"
            else:
                before = earnings_balance(user, currency)
                if operation == "add":
                    user["earnings"][currency] = round(before + amount, 2)
                else:
                    if before + 0.000001 < amount:
                        send(cid, f"❌ رصيد الأرباح المتاح غير كافٍ للخصم. الرصيد الحالي: {before:.2f} {currency}."); return
                    user["earnings"][currency] = round(before - amount, 2)
                after = earnings_balance(user, currency)
                wallet_name = "رصيد الأرباح"
            history = user.get("admin_balance_adjustments")
            if not isinstance(history, list):
                history = []
            history.append({
                "admin_id": str(uid), "operation": operation, "wallet": bucket,
                "currency": currency, "amount": amount, "before": before,
                "after": after, "created_at": int(time.time())
            })
            user["admin_balance_adjustments"] = history[-100:]
            save_user(user)
            clear_state(uid)
            action_label = "إضافة" if operation == "add" else "خصم"
            try:
                send(target,
                     f"🔔 <b>تحديث رصيد حسابك في TopReach</b>\n\n"
                     f"العملية: <b>{action_label}</b>\nالمحفظة: <b>{wallet_name}</b>\n"
                     f"المبلغ: <b>{amount:.2f} {currency}</b>\n"
                     f"الرصيد السابق: {before:.2f} {currency}\n"
                     f"الرصيد الحالي: <b>{after:.2f} {currency}</b>")
            except Exception:
                pass
            send(cid,
                 f"✅ <b>تم تعديل الرصيد بنجاح</b>\n\nالمستخدم: <code>{esc(target)}</code>\n"
                 f"العملية: {action_label}\nالمحفظة: {wallet_name}\nالعملة: {currency}\n"
                 f"المبلغ: <b>{amount:.2f}</b>\nالرصيد السابق: {before:.2f}\nالرصيد الحالي: <b>{after:.2f}</b>",
                 [[{"text": "💳 تعديل مستخدم آخر", "callback_data": "admin_balance_start"}],
                  [{"text": "⬅ لوحة الأدمن", "callback_data": "admin_back"}]])
        except ValueError:
            send(cid, "⚠️ الحساب اتغير في نفس اللحظة بسبب عملية أخرى. لم يتم اعتماد التعديل؛ ارجع وابحث عن المستخدم من جديد.")
        except Exception as exc:
            print("[ADMIN_BALANCE_ADJUST_ERROR] " + type(exc).__name__, flush=True)
            send(cid, "❌ تعذر حفظ تعديل الرصيد بشكل مؤكد. لم يتم إظهار نجاح العملية؛ افحص قاعدة البيانات قبل إعادة المحاولة.")
        return
    if step == "search_user":
        target = text.strip(); u = get_user(target) if target.isdigit() else None; clear_state(uid)
        if u: send(cid, f"👤 <b>مستخدم {esc(target)}</b>\n💰 EGP: {esc(wallet_money(wallet_balance(u, 'EGP'), 'EGP'))}\n💵 USD: {esc(wallet_money(wallet_balance(u, 'USD'), 'USD'))}")
        else: send(cid, f"مفيش مستخدم {esc(target)}")
        return
    if step == "api_key":
        key=text.strip()
        if len(key)<8 or len(key)>500: send(cid,"❌ المفتاح يبدو غير صحيح. ابعت API Key كما نسخته من لوحة المورد."); return
        cfg=supplier_cfg()
        cfg["api_key"]=key
        cfg["test_ok"]=False
        cfg.pop("tested_at",None)
        try:
            # Retry Redis even if REDIS_DOWN is stale; confirm only after read-back.
            save_supplier_cfg_durable(cfg)
        except Exception:
            send(cid,"❌ تعذر حفظ API Key بشكل دائم في قاعدة البيانات. لم يتم تأكيد الحفظ؛ تأكد من اتصال قاعدة البيانات ثم أعد المحاولة.")
            return
        clear_state(uid)
        send(cid,"✅ تم حفظ API Key بشكل دائم. المفتاح لن يظهر في المحادثة مرة أخرى. ارجع للوحة الأدمن واختبر الاتصال.",[[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]])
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
            clear_state(uid); send(cid,"❌ لم يتم استيراد الخدمة: معرفها غير موجود في أحدث قائمة خدمات جرى جلبها من SMMKK. حدّث القائمة ثم أعد المحاولة.",[[{"text":"📥 جلب خدمات المورد","callback_data":"api_fetch"}],[{"text":"🔌 إعدادات المورد","callback_data":"admin_api"}]]); return
        x=live_row
        try:
            min_num=float(x.get("min")); max_num=float(x.get("max"))
            if not min_num.is_integer() or not max_num.is_integer() or min_num < 1 or max_num < min_num: raise ValueError()
            provider_min, provider_max = int(min_num), int(max_num)
        except (TypeError, ValueError, OverflowError):
            clear_state(uid); send(cid,"❌ حدود الخدمة في قائمة المورد غير صالحة. لم يتم استيرادها."); return
        if any(str(z.get("supplier_service_id"))==sid and z.get("supplier")=="smmkk" for z in servs):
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
        raw_provider_name=str(x.get("name") or f"Provider service {sid}").strip(); name=raw_provider_name[:80]
        try: provider_rate=float(x.get("rate",0) or 0)
        except: provider_rate=0
        nid=str(max([int(z.get("id",999)) for z in servs if str(z.get("id"," ")).isdigit()]+[999])+1)
        provider_type = str(x.get("type") or "Default")
        provider_description = supplier_service_description(x)
        imported_service = {"id":nid,"name":name,"platform":platform,"sub":imported_sub,"price":v,"cost":supplier_rate_egp(provider_rate),"supplier_rate_usd":provider_rate,"min":provider_min,"max":provider_max,"desc":provider_description or f"خدمة مستوردة من SMMKK | النوع: {ar_service_text(provider_type)} | ID: {sid}","supplier_provider_description":provider_description,"hidden":True,"supplier":"smmkk","supplier_service_id":sid,"supplier_provider_name":raw_provider_name,"provider_type":provider_type,"refill":bool(x.get("refill",False)),"cancel":bool(x.get("cancel",False)),"api_enabled":service_provider_kind({"provider_type": provider_type}) in ("default", "custom_comments"),"needs_review":service_provider_kind({"provider_type": provider_type}) == "unsupported"}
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
        supplier_id = text.strip()
        if not supplier_id or len(supplier_id) > 120:
            send(cid, "❌ رقم طلب المورد غير صحيح."); return
        try:
            attached = update_supplier_submission_atomic(no, x.get("uid"), "attached", supplier_order_id=supplier_id)
        except Exception:
            send(cid, "⚠️ تعذر حفظ رقم المورد في قاعدة البيانات. لم يتم تأكيد التحديث."); return
        if not attached.get("ok"):
            send(cid, "⚠️ لم يتم حفظ رقم المورد (" + esc(attached.get("code", "error")) + ")."); return
        clear_state(uid); send(cid,f"✅ تم حفظ رقم طلب المورد للطلب #{no} وتحديث سجل الطلبات."); return
    if step == "order_actual_cost":
        try: actual=float(text.strip())
        except: send(cid,"اكتب تكلفة صحيحة بالجنيه."); return
        if actual < 0: send(cid,"التكلفة لا يمكن أن تكون سالبة."); return
        no=str(st.get("order_no")); orders=get_list("topreach:all_orders"); x=next((z for z in orders if str(z.get("no"))==no),None)
        if not x or x.get("status") != "processing": clear_state(uid); send(cid,"الطلب غير موجود أو تمت معالجته."); return
        settled = settle_order_atomic(no, "completed", actual_cost=actual)
        if not settled.get("ok"):
            clear_state(uid); send(cid,"⚠️ لم يتم إكمال التسوية المالية. لم يتم تغيير حالة الطلب أو فك الحجز (" + esc(settled.get("code","error")) + ")."); return
        settled_order = settled["order"]
        clear_state(uid); send(str(x["uid"]),f"✅ اكتمل طلبك #{no} بنجاح! شكرًا لثقتك في TopReach.")
        send(cid,f"✅ اكتمل الطلب #{no}\nالمبيعات: {x['total']}\nتكلفة المورد: {actual:.2f}\nالربح: {float(settled_order.get('profit',0)):.2f}")
        return
    if step == "sha7nawy_credential_input":
        if not is_admin(uid):
            clear_state(uid); send(cid,"❌ غير مصرح."); return
        value=text.strip()
        if len(value)<8 or len(value)>500:
            send(cid,"❌ المفتاح غير صالح. ابعت القيمة الصحيحة."); return
        field=st.get("field")
        key="topreach:secret:sha7nawy_public_key" if field=="public" else "topreach:secret:sha7nawy_secret_key" if field=="secret" else ""
        if not key:
            clear_state(uid); send(cid,"❌ إعداد غير صالح."); return
        try:
            db_set_strict(key,value)
            tg("deleteMessage",{"chat_id":cid,"message_id":message_id})
            clear_state(uid)
            send(cid,"✅ تم حفظ المفتاح بأمان. لن يتم عرضه مرة أخرى.",[[{"text":"⚡ إعدادات شحناوي","callback_data":"admin_sha7nawy"}]])
        except Exception:
            send(cid,"❌ تعذر حفظ المفتاح في قاعدة البيانات. لم يتم تأكيد الحفظ.")
        return
    if step == "sha7nawy_amount":
        if not is_verified_egyptian(uid):
            clear_state(uid); send(cid,"❌ الخدمة متاحة للحسابات المصرية فقط."); return
        raw_amount=text.strip().replace(",","")
        if not raw_amount.isdigit():
            send(cid,"❌ اكتب مبلغًا صحيحًا بدون كسور."); return
        amount=int(raw_amount)
        if amount<5 or amount>10000:
            send(cid,"❌ الحد الأدنى 5 جنيه والحد الأقصى 10,000 جنيه."); return
        fee=round(amount*0.01,2); total_before_rounding=round(amount*1.01,2); gateway_amount=(amount*102+99)//100
        st.update({"amount":amount,"fee":fee,"total_before_rounding":total_before_rounding,"gateway_amount":gateway_amount,"step":"sha7nawy_phone"})
        save_state(uid,st)
        label="Vodafone Cash" if st.get("method")=="vf_cash" else "Etisalat Cash"
        if user_lang(uid)=="en":
            review=(f"💳 <b>Review Electronic Wallet Top-up</b>\n\n💰 Top-up amount: <b>{amount} EGP</b>\n💵 Top-up value: {amount} EGP\n➕ Top-up fee (1%): {fee:.2f} EGP\n🧾 Total before rounding: {total_before_rounding:.2f} EGP\n\n➡️ <b>Final transfer amount: {gateway_amount} EGP</b>\n📱 Wallet: <b>{label}</b>\n\nApprove the wallet withdrawal notification within 60 seconds.\nTransfer the exact amount shown above.\n\nEnter the mobile wallet number you will pay from.")
        else:
            review=(f"💳 <b>مراجعة شحن المحفظة الإلكترونية</b>\n\n💰 قيمة الشحن: <b>{amount} ج.م</b>\n🧮 قيمة الشحن بالجنيه: {amount} EGP\n➕ رسوم الشحن: {fee:.2f} EGP (1.00%)\n🧾 الإجمالي قبل التقريب: {total_before_rounding:.2f} EGP\n\n➡️ <b>المبلغ النهائي للتحويل: {gateway_amount} EGP</b>\n📱 المحفظة: <b>{label}</b>\n\n⏱️ افتح إشعار المحفظة ووافق فورًا خلال دقيقة واحدة من وصول الإشعار. بعد انتهاء المهلة ممكن الطلب يترفض.\n\n⚠️ حوّل المبلغ الظاهر فوق بالضبط. أي مبلغ مختلف ممكن يتطلب مراجعة يدوية.\n\n📱 اكتب رقم المحفظة اللي هتحوّل منها:")
        send(cid,review,[[{"text":"❌ Cancel" if user_lang(uid)=="en" else "❌ إلغاء","callback_data":"wallet_cancel_flow","style":"danger"}]])
        return
    if step == "sha7nawy_phone":
        if not is_verified_egyptian(uid):
            clear_state(uid); send(cid,"❌ الخدمة متاحة للحسابات المصرية فقط."); return
        phone=re.sub(r"\D","",text.strip())
        if not re.fullmatch(r"01[0125]\d{8}",phone):
            send(cid,"❌ رقم المحفظة غير صحيح. ابعت رقمًا يبدأ بـ 010 أو 011 أو 012 أو 015."); return
        method=str(st.get("method") or ""); amount=int(st.get("amount") or 0)
        if method not in ("vf_cash","et_cash") or amount<5 or amount>10000:
            clear_state(uid); send(cid,"❌ انتهت جلسة الدفع. ابدأ طلب شحن جديد."); return
        order_id=str(st.get("order_id") or ("TR"+str(uid)+str(time.time_ns())))
        st.update({"order_id":order_id,"phone":phone}); save_state(uid,st)
        try:
            gateway_amount=int(st.get("gateway_amount") or amount)
            data=sha7nawy_create_payment(order_id,phone,gateway_amount,method,uid)
            reference=str(data.get("reference") or "")
            if not reference or str(data.get("order_id") or order_id)!=order_id:
                raise RuntimeError("استجابة بوابة الدفع لا تحتوي على Reference صالح.")
            label="فودافون كاش" if method=="vf_cash" else "اتصالات كاش"
            topup={"uid":uid,"amount":amount,"gateway_amount":gateway_amount,"fee":float(st.get("fee") or 0),"currency":"EGP","method":label,"network":method,
                   "phone":phone,"proof":reference,"reference":reference,"order_id":order_id,
                   "status":"pending","payment_gateway":"sha7nawy"}
            created=create_topup_atomic(topup,"sha7nawy:"+order_id,unique_reference="sha7nawy:"+reference)
            if not created.get("ok"):
                raise RuntimeError("تعذر تسجيل عملية الدفع بأمان في قاعدة البيانات.")
            clear_state(uid)
            notify_admin_event(
                "💳 طلب شحن محفظة إلكترونية جديد",
                f"رقم الشحن: <b>#{esc(created.get('topup', {}).get('no'))}</b>\nالعميل: <code>{esc(uid)}</code>\nالمبلغ: <b>{esc(gateway_amount)} EGP</b>\nالمحفظة: {esc(label)}\nرقم المحفظة المحوِّلة: <code>{esc(phone)}</code>\nمرجع العملية: <code>{esc(reference)}</code>\nالحالة: بانتظار تأكيد الدفع من العميل/البوابة.",
                "admin_topup",
            )
            instruction=("اطلب *9*1# على هاتفك وأكمل تأكيد السحب من محفظة فودافون كاش."
                         if method=="vf_cash" else "اطلب *777*11# أو وافق من تطبيق e& Money لإتمام السحب.")
            send(cid,f"✅ <b>تم إنشاء طلب شحن محفظة إلكترونية</b>\n\nالمرجع: <code>{esc(reference)}</code>\nالمحفظة: <b>{label}</b>\nالمبلغ المطلوب بالضبط: <b>{gateway_amount} EGP</b>\n\nحوّل المبلغ من رقم المحفظة اللي كتبته. البوت بيتابع العملية تلقائيًا وهيضيف الرصيد بعد التأكيد. متحوّلش مرة تانية بنفس الطلب.")
        except Exception as exc:
            detail=str(exc)[:220]
            print("[SHA7NAWY_CREATE] "+type(exc).__name__+": "+detail,flush=True)
            send(cid,"❌ تعذر بدء الدفع حاليًا. لم يتم إضافة أي رصيد. راجع رقم المحفظة والمبلغ وحاول مرة أخرى.")
        return
    if step in ("topup_amount", "topup_proof"):
        clear_state(uid)
        send(cid, "طريقة الشحن اليدوية لم تعد متاحة. اختار فودافون كاش أو اتصالات كاش من قائمة شحن الرصيد.")
        return
    elif step == "order_link":
        s = next((x for x in get_services() if x["id"] == st.get("sid")), None)
        if not s or s.get("hidden"): send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        value = text.strip()
        if not value: send(cid, "❌ البيانات لا يمكن أن تكون فارغة.\n\n" + service_input_prompt(s, uid)); return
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
        total, wallet_total, _unit_price = order_amounts(s, qty, st["currency"], api=False)
        shown_total = wallet_money(wallet_total, st["currency"])
        preview = "\n".join(f"• {esc(c)}" for c in comments[:10])
        if len(comments) > 10: preview += f"\n… وعدد {len(comments)-10} تعليقات أخرى"
        send(cid, f"📋 <b>تأكيد طلب التعليقات</b>\n\n🛒 {esc(provider_display_name(s, user_lang(uid)))}\n🔗 الرابط: {esc(st['link'])}\n💬 عدد التعليقات: {qty}\n📝 التعليقات:\n{preview}\n\n💰 الإجمالي: {esc(shown_total)}", [[{"text": "✅ تأكيد", "callback_data": "confirm_order"}, {"text": "❌ إلغاء", "callback_data": "cancel_order"}]])
    elif step == "order_qty":
        try: qty = int(float(text.strip()))
        except: send(cid, "اكتب رقم صحيح للكمية"); return
        s = next((x for x in get_services() if x["id"] == st["sid"]), None)
        if not s or s.get("hidden"): send(cid, "الخدمة مش موجودة."); clear_state(uid); return
        if qty < s.get("min", 1) or qty > s.get("max", 100000): send(cid, f"❌ الكمية لازم تكون من {esc(s.get('min', 1))} لـ {esc(s.get('max', 100000))}"); return
        st["qty"] = qty; st["step"] = "order_confirm"; st["currency"] = user_currency(uid); save_state(uid, st)
        total, wallet_total, _unit_price = order_amounts(s, qty, st["currency"], api=False)
        shown_total = wallet_money(wallet_total, st["currency"])
        send(cid, f"📋 <b>تأكيد الطلب</b>\n\n🛒 {esc(provider_display_name(s, user_lang(uid)))}\n{'🆔 المعرف' if st.get('input_type') == 'username' else '🔗 الرابط'}: {esc(st['link'])}\n📊 الكمية: {esc(qty)}\n💰 الإجمالي: {esc(shown_total)}", [[{"text": "✅ تأكيد", "callback_data": "confirm_order"}, {"text": "❌ إلغاء", "callback_data": "cancel_order"}]])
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

# --- Independent account marketplace integration ---
def _refresh_market_user(uid):
    key = f"topreach:user:{uid}"
    MEM.pop(key, None)
    MEM_TS.pop(key, None)
    return get_user(uid)

account_market.configure_market(
    redis=redis,
    send=send,
    edit=edit,
    tg=tg,
    notify=notify_admin_event,
    is_admin=is_admin,
    can_admin=can_admin,
    user_lang=user_lang,
    esc=esc,
    get_user=get_user,
    user_currency=user_currency,
    has_verified_wallet_country=has_verified_wallet_country,
    is_verified_egyptian=is_verified_egyptian,
    currency_fx_rate=currency_fx_rate,
    refresh_user=_refresh_market_user,
    request_authorization=lambda: request.headers.get("Authorization", ""),
)
account_market.register_routes(app)
