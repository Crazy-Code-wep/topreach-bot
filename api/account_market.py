"""TopReach internal account marketplace.

All marketplace records are namespaced separately from the SMM catalog.
Financial state transitions are performed inside Redis Lua scripts.
"""
import os, json, time, re, hashlib, base64
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

_CTX = {}
PREFIX = "topreach:account_market:"
DEFAULT_PLATFORMS = [
    {"id":"facebook","name":"Facebook","emoji":"📘"},
    {"id":"instagram","name":"Instagram","emoji":"📸"},
    {"id":"tiktok","name":"TikTok","emoji":"🎵"},
    {"id":"telegram","name":"Telegram","emoji":"✈️"},
    {"id":"gmail","name":"Gmail","emoji":"📧"},
]

def configure_market(**kwargs):
    _CTX.update(kwargs)

def _redis():
    r = _CTX.get("redis")
    if not r:
        raise RuntimeError("Redis is unavailable.")
    return r

def _key(name):
    return PREFIX + name

def _load(key, default=None):
    raw = _redis().get(key)
    if raw is None:
        return default
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        return json.loads(raw)
    except Exception:
        raise RuntimeError("Marketplace record is corrupted.")

def _save(key, value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    _redis().set(key, raw)
    check = _redis().get(key)
    if isinstance(check, bytes):
        check = check.decode("utf-8")
    if check != raw:
        raise RuntimeError("Marketplace persistence verification failed.")

def _now():
    return int(time.time())

def _money(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("المبلغ غير صالح.")
    if not amount.is_finite() or amount <= 0 or amount > Decimal("100000000"):
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر وضمن الحد المسموح.")
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise ValueError("المبلغ أقل من أقل وحدة نقدية مسموحة.")
    return amount

def _f2(value):
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

def _encryption():
    secret = str(os.environ.get("TOPREACH_ENCRYPTION_SECRET") or "").strip()
    if len(secret) < 32:
        raise RuntimeError("TOPREACH_ENCRYPTION_SECRET is missing or too short.")
    try:
        from cryptography.fernet import Fernet
    except Exception as exc:
        raise RuntimeError("Encryption dependency is unavailable.") from exc
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)

def _encrypt(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return _encryption().encrypt(raw).decode("ascii")

def _decrypt(value):
    raw = _encryption().decrypt(str(value).encode("ascii"))
    return json.loads(raw.decode("utf-8"))

def encryption_ready():
    try:
        _encryption()
        return True
    except Exception:
        return False

def settlement_ready():
    return len(str(os.environ.get("CRON_SECRET") or "").strip()) >= 32

def payout_ready():
    # Manual seller cash-out is implemented; public trading still requires explicit operator enable.
    return str(os.environ.get("ACCOUNT_MARKET_PAYOUTS_ENABLED") or "").strip().lower() in ("1","true","yes")

def environment_diagnostics():
    # Report configuration presence only. Never expose secret values or their lengths.
    encryption_secret = str(os.environ.get("TOPREACH_ENCRYPTION_SECRET") or "").strip()
    cron_secret = str(os.environ.get("CRON_SECRET") or "").strip()
    try:
        from cryptography.fernet import Fernet  # noqa: F401
        crypto_dependency = True
    except Exception:
        crypto_dependency = False
    return {
        "encryption_present": bool(encryption_secret),
        "encryption_length_ok": len(encryption_secret) >= 32,
        "crypto_dependency": crypto_dependency,
        "cron_present": bool(cron_secret),
        "cron_length_ok": len(cron_secret) >= 32,
        "sales_enabled": payout_ready(),
        "vercel_env": str(os.environ.get("VERCEL_ENV") or "غير معروف")[:30],
        "vercel_url": str(os.environ.get("VERCEL_URL") or "غير معروف")[:120],
        "git_branch": str(os.environ.get("VERCEL_GIT_COMMIT_REF") or "غير معروف")[:60],
        "git_commit": str(os.environ.get("VERCEL_GIT_COMMIT_SHA") or "غير معروف")[:12],
    }

def _send(cid, text, kb=None):
    return _CTX["send"](cid, text, kb)

def _edit(cid, mid, text, kb=None):
    return _CTX["edit"](cid, mid, text, kb)

def _edit_raw(cid, mid, text, kb=None):
    data={"chat_id":cid,"message_id":mid,"text":text,"parse_mode":"HTML","_skip_localization":True}
    if kb is not None:
        data["reply_markup"]={"inline_keyboard":kb}
    return _CTX["tg"]("editMessageText",data)

def _notify(title, details, callback="market_admin"):
    fn = _CTX.get("notify")
    if fn:
        return fn(title, details, callback)
    return False

def _lang(uid):
    return "en" if _CTX.get("user_lang", lambda x:"ar")(str(uid)) == "en" else "ar"

def _t(uid, ar, en):
    return en if _lang(uid)=="en" else ar

def _esc(value):
    return _CTX.get("esc", lambda x:str(x))(value)

def _user(uid):
    return _CTX["get_user"](str(uid))

def _currency(uid):
    return _CTX["user_currency"](str(uid))

def _admin(uid):
    return bool(_CTX.get("is_admin", lambda x:False)(str(uid)))

def _can_admin(uid):
    return bool(_CTX.get("can_admin", lambda x:False)(str(uid)))

def _verified_egyptian(uid):
    return bool(_CTX.get("is_verified_egyptian", lambda x:False)(str(uid)))

def _fx():
    rate = Decimal(str(_CTX.get("currency_fx_rate", lambda:0)() or 0))
    if not rate.is_finite() or rate <= 0:
        raise ValueError("سعر صرف USD/EGP غير متاح حاليًا.")
    return rate

def _platforms():
    custom = _load(_key("settings"), {})
    rows = custom.get("platforms") if isinstance(custom, dict) else None
    rows = rows if isinstance(rows, list) and rows else DEFAULT_PLATFORMS
    valid = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident = re.sub(r"[^a-z0-9_-]", "", str(row.get("id") or "").lower())[:30]
        name = str(row.get("name") or "").strip()[:40]
        if ident and name and ident not in seen:
            valid.append({"id":ident,"name":name,"emoji":str(row.get("emoji") or "📦")[:8]})
            seen.add(ident)
    return valid or DEFAULT_PLATFORMS

def _scope():
    settings = _load(_key("settings"), {})
    value = str(settings.get("seller_scope") or "egypt_only")
    return value if value in ("egypt_only","all") else "egypt_only"

def _commission():
    settings = _load(_key("settings"), {})
    try:
        rate = Decimal(str(settings.get("commission_rate", "10")))
    except Exception:
        rate = Decimal("10")
    if not rate.is_finite() or rate < 0 or rate > 50:
        return Decimal("10")
    return rate

def _state(uid):
    if not _CTX.get("redis"):
        return {}
    return _load(_key("state:" + str(uid)), {}) or {}

def _set_state(uid, state):
    raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    _redis().set(_key("state:" + str(uid)), raw, ex=86400)
    check = _redis().get(_key("state:" + str(uid)))
    if isinstance(check, bytes):
        check = check.decode("utf-8")
    if check != raw:
        raise RuntimeError("Marketplace state persistence verification failed.")

def _clear_state(uid):
    _redis().delete(_key("state:" + str(uid)))

def _listing(ident):
    return _load(_key("listing:" + str(ident)))

def _order(ident):
    return _load(_key("order:" + str(ident)))

def _owner_update_listing(uid, ident, updates, remove=False):
    payload=json.dumps(updates or {},ensure_ascii=False,separators=(",",":"),allow_nan=False)
    script = r"""
local raw=redis.call('GET',KEYS[1])
if not raw then return cjson.encode({ok=false,code='listing_missing'}) end
local row=cjson.decode(raw)
if tostring(row.seller_id or '')~=ARGV[1] then return cjson.encode({ok=false,code='seller_mismatch'}) end
local status=tostring(row.status or '')
if status~='active' and status~='pending_review' and status~='rejected' then return cjson.encode({ok=false,code='listing_not_editable'}) end
if ARGV[3]=='remove' then
 row.status='removed'
 row.updated_at=tonumber(ARGV[4])
 redis.call('SREM',KEYS[2],row.id)
 redis.call('SREM',KEYS[3],row.id)
else
 local changes=cjson.decode(ARGV[2])
 for k,v in pairs(changes) do row[k]=v end
 row.status='pending_review'
 row.updated_at=tonumber(ARGV[4])
 redis.call('SREM',KEYS[2],row.id)
 redis.call('SADD',KEYS[3],row.id)
end
redis.call('SET',KEYS[1],cjson.encode(row))
return cjson.encode({ok=true,listing=row})
"""
    raw=_redis().eval(script,keys=[_key("listing:"+str(ident)),_key("listings:active"),_key("listings:pending")],
                      args=[str(uid),payload,"remove" if remove else "edit",str(_now())])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    return json.loads(raw) if isinstance(raw,str) else raw

def _mark_credentials_delivered(ident):
    script = """
local raw=redis.call('GET',KEYS[1])
if not raw then return 0 end
local order=cjson.decode(raw)
order.credentials_delivered=true
order.credentials_redelivered_at=tonumber(ARGV[1])
redis.call('SET',KEYS[1],cjson.encode(order))
return 1
"""
    return int(_redis().eval(script,keys=[_key("order:"+str(ident))],args=[str(_now())]) or 0) == 1

def _admin_listing_status(ident, status, admin_id):
    if status not in ("active","rejected"):
        return {"ok":False,"code":"invalid_status"}
    script = """
local raw=redis.call('GET',KEYS[1])
if not raw then return cjson.encode({ok=false,code='listing_missing'}) end
local row=cjson.decode(raw)
if row.status~='pending_review' then return cjson.encode({ok=false,code='listing_not_pending'}) end
if not row.credentials_enc or string.len(tostring(row.credentials_enc))<20 then return cjson.encode({ok=false,code='credentials_missing'}) end
row.status=ARGV[1]
row.updated_at=tonumber(ARGV[2])
if ARGV[1]=='active' then row.approved_at=tonumber(ARGV[2]); row.approved_by=ARGV[3] else row.rejected_at=tonumber(ARGV[2]); row.rejected_by=ARGV[3] end
redis.call('SET',KEYS[1],cjson.encode(row))
redis.call('SREM',KEYS[2],row.id)
if ARGV[1]=='active' then redis.call('SADD',KEYS[3],row.id) else redis.call('SREM',KEYS[3],row.id) end
return cjson.encode({ok=true,listing=row})
"""
    raw=_redis().eval(script,keys=[_key("listing:"+str(ident)),_key("listings:pending"),_key("listings:active")],
                      args=[status,str(_now()),str(admin_id)])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    return json.loads(raw) if isinstance(raw,str) else raw

def _set_members(name):
    values = _redis().smembers(_key(name)) or []
    return [v.decode("utf-8") if isinstance(v, bytes) else str(v) for v in values]

def _cash_display(amount, currency):
    return f"{_f2(amount):.2f} {currency}"

def _private_chat(uid,cid):
    return str(uid)==str(cid)

def _seller_allowed(uid):
    if not _CTX.get("has_verified_wallet_country", lambda x:False)(str(uid)):
        return False, "🌍 أكّد دولة حسابك أولًا لتحديد عملة المحفظة." if _lang(uid)=="ar" else "🌍 Verify your country first to set your wallet currency."
    if _scope() == "egypt_only" and not _verified_egyptian(uid):
        return False, "⛔ البيع متاح حاليًا للمستخدمين المصريين المؤكدين فقط." if _lang(uid)=="ar" else "⛔ Selling is currently limited to verified Egyptian users."
    return True, ""

def start_sell(uid, cid):
    if not _private_chat(uid,cid):
        _send(cid,_t(uid,"🔒 إضافة الحسابات للبيع متاحة من المحادثة الخاصة مع البوت فقط.","🔒 Account listings can only be submitted in your private chat with the bot."))
        return
    if not payout_ready():
        _send(cid,_t(uid,"⚠️ البيع متوقف مؤقتًا حتى يتم ربط طريقة سحب أرباح البائعين.","⚠️ Selling is paused until a seller payout method is connected."))
        return
    if not encryption_ready() or not settlement_ready():
        missing = "TOPREACH_ENCRYPTION_SECRET" if not encryption_ready() else "CRON_SECRET"
        _send(cid, _t(uid, f"⚠️ سوق الحسابات غير جاهز لاستقبال العروض. يلزم إعداد المتغير {missing} في Vercel أولًا.", f"⚠️ The account marketplace is not ready yet. Configure {missing} in Vercel before submitting accounts."))
        return
    allowed, reason = _seller_allowed(uid)
    if not allowed:
        kb=[[{"text":"🌍 تأكيد الدولة","callback_data":"wallet_country_verify"}]] if not _CTX.get("has_verified_wallet_country",lambda x:False)(str(uid)) else None
        _send(cid, reason, kb)
        return
    rows = [[{"text":f"{p['emoji']} {p['name']}","callback_data":"market_platform:"+p["id"]}] for p in _platforms()]
    rows.append([{"text":"❌ Cancel" if _lang(uid)=="en" else "❌ إلغاء","callback_data":"market_cancel"}])
    _set_state(uid, {"step":"sell_platform","created_at":_now()})
    _send(cid, _t(uid,"اختر المنصة التي تريد عرض الحساب عليها:","Choose the platform for the account you want to sell:"), rows)

def _new_listing(uid, state):
    ident = str(_redis().incr(_key("listing_counter")))
    listing = {
        "id":ident, "seller_id":str(uid), "platform":state["platform"], "platform_name":state.get("platform_name") or state["platform"],
        "price":_f2(state["price"]), "currency":str(state["currency"]),
        "description":str(state["description"])[:1000],
        "credentials_enc":str(state["credentials_enc"]),
        "status":"pending_review", "created_at":_now(), "updated_at":_now(),
        "buyer_data_disclosed":False,
    }
    _save(_key("listing:"+ident), listing)
    _redis().sadd(_key("listings:all"), ident)
    _redis().sadd(_key("listings:pending"), ident)
    _clear_state(uid)
    _notify("🛍 عرض حساب جديد للمراجعة", f"كود العرض: <b>#{ident}</b>\nالمنصة: <b>{_esc(listing['platform'])}</b>\nالسعر: <b>{_cash_display(listing['price'],listing['currency'])}</b>\nالبائع: <code>{_esc(uid)}</code>", "market_admin")
    _send(uid, (f"✅ Your listing #{ident} was submitted for admin review. It will not appear in the store until approved." if _lang(uid)=="en" else f"✅ تم إرسال حسابك للمراجعة بنجاح.\n\nكود العرض: <b>#{ident}</b>\nلن يظهر في المتجر إلا بعد موافقة الإدارة."))

def handle_text(uid, cid, text, message_id=None):
    if not _private_chat(uid,cid):
        return False
    state = _state(uid)
    step = state.get("step")
    if not step or not str(step).startswith("market_"):
        return handle_text_edits(uid,cid,text,message_id)
    allowed, reason = _seller_allowed(uid) if step.startswith("market_sell_") else (True, "")
    if not allowed:
        _clear_state(uid)
        _send(cid, reason)
        return True
    value = str(text or "").strip()
    if value.lower() in ("/cancel", "cancel", "إلغاء"):
        _clear_state(uid)
        _send(cid, "تم إلغاء العملية." if _lang(uid)=="ar" else "Operation cancelled.")
        return True
    if step == "market_payout_amount":
        try: amount=_money(value.replace(",",""))
        except ValueError as exc: _send(cid,str(exc)); return True
        state.update({"amount":str(amount),"step":"market_payout_details"}); _set_state(uid,state)
        _send(cid,_t(uid,"ابعت بيانات استلام التحويل (طريقة الاستلام ورقم المحفظة أو الحساب). لا ترسل كلمة مرور أو رمز تحقق.","Send your payout details (payout method and wallet/account number). Never send a password or verification code."))
        return True
    if step == "market_payout_details":
        if len(value)<8 or len(value)>500:
            _send(cid,_t(uid,"بيانات الاستلام يجب أن تكون من 8 إلى 500 حرف.","Payout details must be 8 to 500 characters.")); return True
        try:
            if message_id:
                _CTX["tg"]("deleteMessage", {"chat_id":cid,"message_id":int(message_id)})
        except Exception:
            pass
        result=_payout_request(uid,state.get("amount"),value,state.get("currency")); _clear_state(uid)
        if result.get("ok"):
            payout_id=result["payout"]["id"]
            _send(cid,_t(uid,f"✅ تم تسجيل طلب السحب #{_esc(payout_id)} وحجز المبلغ من رصيد الأرباح. سيتم إشعارك بعد مراجعة الإدارة.",f"✅ Withdrawal request #{_esc(payout_id)} was submitted and the amount reserved from earnings. You will be notified after admin review."))
        else:
            errors={
                "encryption_unavailable":_t(uid,"⚠️ نظام حماية بيانات السحب غير جاهز. لم يتم حجز أي مبلغ؛ تواصل مع الدعم.","⚠️ Payout data protection is not configured. No funds were reserved; contact support."),
                "currency_changed":_t(uid,"⚠️ تغيرت عملة المحفظة أثناء الطلب. ابدأ طلب السحب من جديد.","⚠️ Your wallet currency changed during this request. Please start again."),
                "insufficient_earnings":_t(uid,"❌ رصيد الأرباح المتاح لم يعد كافيًا. لم يتم حجز أي مبلغ.","❌ Available earnings are no longer sufficient. No funds were reserved."),
            }
            _send(cid,errors.get(result.get("code"),_t(uid,"❌ تعذر إنشاء طلب السحب. لم يتم حجز أي مبلغ؛ حاول مرة أخرى.","❌ Could not create the withdrawal request. No funds were reserved; try again.")))
        return True
    if step == "market_sell_price":
        try:
            price = _money(value.replace(",",""))
        except ValueError as exc:
            _send(cid, str(exc))
            return True
        state.update({"price":str(price),"currency":_currency(uid),"step":"market_sell_description"})
        _set_state(uid,state)
        _send(cid, _t(uid,"اكتب وصفًا واضحًا للحساب. ممنوع كتابة كلمة المرور أو بيانات الدخول هنا.","Write a clear public description. Do not include passwords or login credentials."))
        return True
    if step == "market_sell_description":
        if len(value) < 10 or len(value) > 1000:
            _send(cid, _t(uid,"الوصف يجب أن يكون من 10 إلى 1000 حرف.","Description must be between 10 and 1000 characters."))
            return True
        state.update({"description":value,"step":"market_sell_credentials"})
        _set_state(uid,state)
        _send(cid, _t(uid,"🔐 ابعت بيانات الدخول في رسالة واحدة بصيغة JSON، مثل:\n<code>{\"username\":\"...\",\"password\":\"...\",\"recovery_email\":\"...\",\"two_factor\":\"...\"}</code>\n\nتقدر تضيف حقولًا أخرى حسب نوع الحساب. سيتم تشفير الرسالة فور استلامها ومحاولة حذف رسالتك من المحادثة.","🔐 Send the login details in one JSON message, for example:\n<code>{\"username\":\"...\",\"password\":\"...\",\"recovery_email\":\"...\",\"two_factor\":\"...\"}</code>\n\nAdd any fields required for this platform. The details are encrypted immediately and your message will be deleted where Telegram permits."))
        return True
    if step == "market_sell_credentials":
        try:
            if message_id:
                _CTX["tg"]("deleteMessage", {"chat_id":cid,"message_id":int(message_id)})
        except Exception:
            pass
        if len(value) > 2500:
            _send(cid, _t(uid,"بيانات الدخول طويلة جدًا. الحد الأقصى 2500 حرف.","Login details are too long. Maximum length is 2500 characters."))
            return True
        try:
            credentials = json.loads(value)
            if not isinstance(credentials, dict) or not credentials:
                raise ValueError()
            if not any(str(k).strip().lower() in ("password","pass","كلمة المرور") for k in credentials):
                raise ValueError()
            encrypted = _encrypt(credentials)
        except Exception:
            _send(cid, _t(uid,"❌ صيغة البيانات غير صحيحة. ابعت كائن JSON صالحًا ويحتوي على كلمة المرور.","❌ Invalid format. Send valid JSON containing a password field."))
            return True
        state.update({"credentials_enc":encrypted,"step":"market_sell_confirm"})
        _set_state(uid,state)
        platform = next((p["name"] for p in _platforms() if p["id"]==state.get("platform")),state.get("platform"))
        _send(cid, _t(uid,f"📋 <b>مراجعة العرض</b>\n\nالمنصة: <b>{_esc(platform)}</b>\nالسعر: <b>{_cash_display(state['price'],state['currency'])}</b>\nالوصف: {_esc(state['description'])}\n\n🔒 بيانات الدخول محفوظة مشفرة ولن تظهر في بطاقة المتجر.\nهل تؤكد إرسال العرض للمراجعة؟",f"📋 <b>Review listing</b>\n\nPlatform: <b>{_esc(platform)}</b>\nPrice: <b>{_cash_display(state['price'],state['currency'])}</b>\nDescription: {_esc(state['description'])}\n\n🔒 Login details are encrypted and will never appear in the public listing.\nSubmit this listing for review?"),
              [[{"text":"✅ تأكيد الإرسال" if _lang(uid)=="ar" else "✅ Submit for review","callback_data":"market_sell_submit"}],[{"text":"❌ إلغاء" if _lang(uid)=="ar" else "❌ Cancel","callback_data":"market_cancel"}]])
        return True
    if step == "market_dispute_reason":
        if len(value) < 5 or len(value) > 1200:
            _send(cid, _t(uid,"اشرح المشكلة في 5 إلى 1200 حرف.","Describe the issue in 5 to 1200 characters."))
            return True
        order_id = str(state.get("order_id") or "")
        result = submit_dispute(uid, order_id, value)
        _clear_state(uid)
        if result.get("ok"):
            _send(cid, _t(uid,"⚠️ تم تسجيل البلاغ وإيقاف التسوية التلقائية لحين مراجعة الإدارة.","⚠️ Your dispute was submitted and automatic settlement is paused pending admin review."))
            _notify("⚠️ بلاغ جديد في سوق الحسابات", f"رقم الطلب: <b>#{_esc(order_id)}</b>\nالمشتري: <code>{_esc(uid)}</code>\nالبلاغ: {_esc(value)}","market_admin")
        else:
            _send(cid, _t(uid,"تعذر تسجيل البلاغ: ","Could not submit the dispute: ") + _esc(result.get("code")))
        return True
    if step == "market_admin_commission":
        if not _admin(uid):
            _clear_state(uid); _send(cid,"غير مصرح."); return True
        try:
            rate = Decimal(value.replace("%",""))
            if not rate.is_finite() or rate < 0 or rate > 50:
                raise ValueError()
        except Exception:
            _send(cid,"أدخل نسبة من 0 إلى 50.")
            return True
        settings = _load(_key("settings"),{})
        settings["commission_rate"] = str(rate)
        settings["commission_updated_at"] = _now()
        settings["commission_updated_by"] = str(uid)
        _save(_key("settings"),settings)
        _clear_state(uid)
        _send(cid,f"✅ تم حفظ عمولة السوق: {rate}%")
        return True
    if step == "market_admin_platform":
        if not _admin(uid):
            _clear_state(uid); _send(cid,"غير مصرح."); return True
        name=value[:40]
        if not name:
            _send(cid,"اسم المنصة غير صالح."); return True
        ident=re.sub(r"[^a-z0-9_-]","",name.lower().replace(" ","_"))[:30]
        if not ident:
            _send(cid,"استخدم اسمًا إنجليزيًا قصيرًا للمنصة."); return True
        rows=_platforms()
        if any(p["id"]==ident for p in rows):
            _send(cid,"المنصة موجودة بالفعل."); return True
        rows.append({"id":ident,"name":name,"emoji":"📦"})
        settings=_load(_key("settings"),{})
        settings["platforms"]=rows
        _save(_key("settings"),settings)
        _clear_state(uid)
        _send(cid,"✅ تمت إضافة المنصة.")
        return True
    return handle_text_edits(uid,cid,text,message_id)

def submit_dispute(uid, order_id, reason):
    order = _order(order_id)
    if not order or str(order.get("buyer_id")) != str(uid):
        return {"ok":False,"code":"order_not_found"}
    if order.get("escrow_status") != "held" or order.get("dispute_id") or _now() >= int(order.get("escrow_until") or 0):
        return {"ok":False,"code":"not_disputable"}
    dispute_id = str(_redis().incr(_key("dispute_counter")))
    dispute = {"id":dispute_id,"order_id":str(order_id),"buyer_id":str(uid),"reason":str(reason)[:1200],
               "status":"open","created_at":_now()}
    script = """
local order_raw=redis.call('GET',KEYS[1])
if not order_raw then return 0 end
local order=cjson.decode(order_raw)
local has_dispute=(order.dispute_id~=nil and order.dispute_id~=cjson.null)
if tostring(order.buyer_id or '')~=ARGV[1] or order.escrow_status~='held' or has_dispute or tonumber(order.escrow_until or 0)<=tonumber(ARGV[4]) then return 0 end
order.escrow_status='disputed'
order.dispute_id=ARGV[2]
redis.call('SET',KEYS[1],cjson.encode(order))
redis.call('SET',KEYS[2],ARGV[3])
redis.call('SADD',KEYS[3],ARGV[2])
redis.call('SADD',KEYS[4],order.id)
return 1
"""
    ok = _redis().eval(script, keys=[_key("order:"+str(order_id)),_key("dispute:"+dispute_id),_key("disputes:open"),_key("orders:disputed")],
                       args=[str(uid),dispute_id,json.dumps(dispute,ensure_ascii=False,separators=(",",":")),str(_now())])
    return {"ok":bool(int(ok or 0)),"dispute_id":dispute_id if int(ok or 0) else None}

def create_purchase(uid, listing_id, wallet_bucket='topup'):
    if wallet_bucket not in ("topup","earnings"):
        return {"ok":False,"code":"invalid_wallet_bucket"}
    if not payout_ready():
        return {"ok":False,"code":"payout_unavailable"}
    if not encryption_ready():
        return {"ok":False,"code":"encryption_unavailable"}
    if not settlement_ready():
        return {"ok":False,"code":"settlement_unavailable"}
    listing = _listing(listing_id)
    if not listing or listing.get("status") != "active":
        return {"ok":False,"code":"listing_unavailable"}
    if str(listing.get("seller_id")) == str(uid):
        return {"ok":False,"code":"self_purchase"}
    buyer_currency = _currency(uid)
    seller_currency = str(listing.get("currency") or "")
    if buyer_currency not in ("EGP","USD") or seller_currency not in ("EGP","USD"):
        return {"ok":False,"code":"invalid_currency"}
    try:
        seller_amount = _money(listing.get("price"))
        if buyer_currency == seller_currency:
            buyer_amount = seller_amount
            saved_fx = Decimal("1")
        else:
            fx_rate = _fx()
            if buyer_currency == "EGP":
                buyer_amount = (seller_amount * fx_rate).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
            else:
                buyer_amount = (seller_amount / fx_rate).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
            saved_fx = fx_rate
        commission_rate = _commission()
        commission = (seller_amount * commission_rate / Decimal("100")).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        seller_net = seller_amount - commission
        if buyer_amount <= 0 or seller_net < 0:
            return {"ok":False,"code":"invalid_amount"}
    except Exception:
        return {"ok":False,"code":"fx_or_price_unavailable"}
    try:
        # Verify decryption before any wallet reservation.
        _decrypt(listing.get("credentials_enc"))
    except Exception:
        return {"ok":False,"code":"secure_data_unavailable"}
    order_id = str(_redis().incr(_key("order_counter")))
    now = _now()
    order = {
        "id":order_id,"listing_id":str(listing_id),"buyer_id":str(uid),"seller_id":str(listing["seller_id"]),
        "gross_amount":_f2(seller_amount),"buyer_amount":_f2(buyer_amount),"buyer_currency":buyer_currency,
        "seller_currency":seller_currency,"fx_rate":str(saved_fx),"fx_date":now,
        "commission_rate":str(commission_rate),"commission_amount":_f2(commission),
        "seller_net_amount":_f2(seller_net),"wallet_bucket":wallet_bucket,"status":"paid_held","escrow_status":"held",
        "escrow_until":now+86400,"created_at":now,"released_at":None,"refunded_at":None,
        "credentials_delivered":False,"dispute_id":None,
    }
    order_json=json.dumps(order,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    script = r"""
local user_raw=redis.call('GET',KEYS[1])
local listing_raw=redis.call('GET',KEYS[2])
if not user_raw or not listing_raw then return cjson.encode({ok=false,code='record_missing'}) end
local user=cjson.decode(user_raw)
local listing=cjson.decode(listing_raw)
if listing.status~='active' then return cjson.encode({ok=false,code='listing_unavailable'}) end
if tostring(listing.seller_id or '')==ARGV[1] then return cjson.encode({ok=false,code='self_purchase'}) end
local order=cjson.decode(ARGV[2])
if tostring(user.id or '')~=ARGV[1] then return cjson.encode({ok=false,code='user_mismatch'}) end
if tostring(listing.seller_id or '')~=tostring(order.seller_id or '') or tostring(listing.currency or '')~=tostring(order.seller_currency or '') or math.abs((tonumber(listing.price) or 0)-(tonumber(order.gross_amount) or 0))>0.000001 then return cjson.encode({ok=false,code='listing_changed'}) end
if user.wallet_country_verified~=true or tostring(user.wallet_currency or '')~=ARGV[3] then return cjson.encode({ok=false,code='wallet_country_or_currency_unverified'}) end
if tonumber(user.wallet_schema_version or 0)<1 or type(user.wallets)~='table' or type(user.wallets.EGP)~='table' then return cjson.encode({ok=false,code='wallet_schema_missing'}) end
local currency=ARGV[3]
if currency~='EGP' and currency~='USD' then return cjson.encode({ok=false,code='invalid_currency'}) end
local wallet_bucket=ARGV[5]
if wallet_bucket~='topup' and wallet_bucket~='earnings' then return cjson.encode({ok=false,code='invalid_wallet_bucket'}) end
local bucket=user.wallets[currency]
local available_map,held_map=bucket,bucket
if wallet_bucket=='earnings' then
 if type(user.earnings)~='table' then user.earnings={EGP=0,USD=0} end
 if type(user.earnings_held)~='table' then user.earnings_held={EGP=0,USD=0} end
 available_map,held_map=user.earnings,user.earnings_held
end
if type(bucket)~='table' then return cjson.encode({ok=false,code='wallet_bucket_missing'}) end
local available=tonumber(available_map.available or available_map[currency])
local held=tonumber(held_map.held or held_map[currency] or 0)
local amount=tonumber(order.buyer_amount)
if not available or not held or not amount or amount<=0 then
 return cjson.encode({ok=false,code='insufficient_funds',available=available or 0})
end
local available_cents=math.floor(available*100+0.5)
local held_cents=math.floor(held*100+0.5)
local amount_cents=math.floor(amount*100+0.5)
if available_cents<amount_cents then
 return cjson.encode({ok=false,code='insufficient_funds',available=available_cents/100})
end
if wallet_bucket=='topup' then
 bucket.available=(available_cents-amount_cents)/100
 bucket.held=(held_cents+amount_cents)/100
else
 user.earnings[currency]=(available_cents-amount_cents)/100
 user.earnings_held[currency]=(held_cents+amount_cents)/100
end
order.wallet_bucket=wallet_bucket
user.topup=math.floor((tonumber(user.wallets.EGP.available or 0)*100)+0.5)/100
user.held=math.floor((tonumber(user.wallets.EGP.held or 0)*100)+0.5)/100
user._record_version=(tonumber(user._record_version or 0)+1)
listing.status='sold'
listing.sold_at=tonumber(ARGV[4])
listing.order_id=order.id
listing.buyer_data_disclosed=true
order.listing_platform=listing.platform
redis.call('SET',KEYS[1],cjson.encode(user))
redis.call('SET',KEYS[2],cjson.encode(listing))
redis.call('SET',KEYS[3],cjson.encode(order))
redis.call('SREM',KEYS[4],listing.id)
redis.call('SADD',KEYS[5],listing.id)
redis.call('SADD',KEYS[6],order.id)
redis.call('SADD',KEYS[7],order.id)
redis.call('SET',KEYS[8],cjson.encode({event='buyer_reserve',order_id=order.id,buyer_id=order.buyer_id,seller_id=order.seller_id,amount=order.buyer_amount,currency=order.buyer_currency,wallet_bucket=order.wallet_bucket,status='held',created_at=tonumber(ARGV[4])}))
redis.call('SADD',KEYS[9],order.id..':reserve')
return cjson.encode({ok=true,order=order,available=(wallet_bucket=='topup' and bucket.available or user.earnings[currency]),held=(wallet_bucket=='topup' and bucket.held or user.earnings_held[currency]),wallet_bucket=wallet_bucket})
"""
    raw = _redis().eval(script,
        keys=[f"topreach:user:{uid}",_key("listing:"+str(listing_id)),_key("order:"+order_id),
              _key("listings:active"),_key("listings:sold"),_key("orders:all"),_key("orders:held"),_key("ledger:"+order_id+":reserve"),_key("ledger:all")],
        args=[str(uid),order_json,buyer_currency,str(now),wallet_bucket])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    result=json.loads(raw) if isinstance(raw,str) else raw
    if not result.get("ok"):
        return result
    try:
        _CTX["refresh_user"](str(uid))
    except Exception:
        pass
    return result

def _release_or_refund(order_id, action, admin_id=None, reason=None):
    order = _order(order_id)
    if not order:
        return {"ok":False,"code":"order_not_found"}
    if action not in ("release","refund"):
        return {"ok":False,"code":"invalid_action"}
    buyer_id=str(order["buyer_id"])
    seller_id=str(order["seller_id"])
    buyer_currency=str(order["buyer_currency"])
    seller_currency=str(order["seller_currency"])
    buyer_amount=_f2(order["buyer_amount"])
    seller_net=_f2(order["seller_net_amount"])
    commission=_f2(order["commission_amount"])
    now=_now()
    seller_key=f"topreach:user:{seller_id}"
    buyer_key=f"topreach:user:{buyer_id}"
    script = r"""
local order_raw=redis.call('GET',KEYS[1])
local buyer_raw=redis.call('GET',KEYS[2])
local seller_raw=redis.call('GET',KEYS[3])
if not order_raw or not buyer_raw then return cjson.encode({ok=false,code='record_missing'}) end
local order=cjson.decode(order_raw)
local buyer=cjson.decode(buyer_raw)
local seller=seller_raw and cjson.decode(seller_raw) or nil
if order.escrow_status~='held' and order.escrow_status~='disputed' then return cjson.encode({ok=false,code='already_settled'}) end
if ARGV[1]=='release' then
 if order.escrow_status=='disputed' and ARGV[4]~='admin' then return cjson.encode({ok=false,code='dispute_open'}) end
 if tonumber(ARGV[7])<tonumber(order.escrow_until or 0) and ARGV[4]~='admin' then return cjson.encode({ok=false,code='escrow_not_due'}) end
 if not seller then return cjson.encode({ok=false,code='seller_missing'}) end
 local bc=ARGV[5]
 local bb=buyer.wallets and buyer.wallets[bc]
 if type(bb)~='table' then return cjson.encode({ok=false,code='buyer_wallet_missing'}) end
 if type(buyer.wallets)~='table' or type(buyer.wallets.EGP)~='table' then return cjson.encode({ok=false,code='buyer_wallet_corrupt'}) end
 local buyer_available_map,buyer_held_map=bb,bb
 if tostring(order.wallet_bucket or 'topup')=='earnings' then
  if type(buyer.earnings)~='table' then buyer.earnings={EGP=0,USD=0} end
  if type(buyer.earnings_held)~='table' then buyer.earnings_held={EGP=0,USD=0} end
  buyer_available_map,buyer_held_map=buyer.earnings,buyer.earnings_held
 end
 local buyer_held=tonumber(buyer_held_map.held or buyer_held_map[bc] or 0)
 local buyer_available=tonumber(buyer_available_map.available or buyer_available_map[bc] or 0)
 local buyer_amount=tonumber(ARGV[8])
 if not buyer_held or not buyer_available or buyer_available<0 or not buyer_amount or buyer_amount<=0 then return cjson.encode({ok=false,code='held_balance_mismatch'}) end
 local buyer_held_cents=math.floor(buyer_held*100+0.5)
 local buyer_amount_cents=math.floor(buyer_amount*100+0.5)
 if buyer_held_cents<buyer_amount_cents then return cjson.encode({ok=false,code='held_balance_mismatch'}) end
 local sb=seller.earnings
 if type(sb)~='table' then sb={EGP=0,USD=0} end
 local sc=ARGV[6]
 local current=tonumber(sb[sc] or 0)
 local net=tonumber(ARGV[9])
 local platform_current=tonumber(redis.call('GET',KEYS[6]) or '0')
 local commission=tonumber(ARGV[10])
 if not current or current<0 or not net or net<0 or not platform_current or platform_current<0 or platform_current%1~=0 or not commission or commission<0 then return cjson.encode({ok=false,code='invalid_seller_earnings'}) end
 local current_cents=math.floor(current*100+0.5)
 local net_cents=math.floor(net*100+0.5)
 local commission_cents=math.floor(commission*100+0.5)
 if tostring(order.wallet_bucket or 'topup')=='topup' then
  bb.held=(buyer_held_cents-buyer_amount_cents)/100
 else
  buyer.earnings_held[bc]=(buyer_held_cents-buyer_amount_cents)/100
 end
 buyer.topup=math.floor((tonumber(buyer.wallets.EGP.available or 0)*100)+0.5)/100
 buyer.held=math.floor((tonumber(buyer.wallets.EGP.held or 0)*100)+0.5)/100
 buyer._record_version=(tonumber(buyer._record_version or 0)+1)
 redis.call('SET',KEYS[2],cjson.encode(buyer))
 sb[sc]=(current_cents+net_cents)/100
 seller.earnings=sb
 seller._record_version=(tonumber(seller._record_version or 0)+1)
 order.escrow_status='released'
 order.status='released'
 order.released_at=tonumber(ARGV[7])
 redis.call('SET',KEYS[3],cjson.encode(seller))
 redis.call('INCRBY',KEYS[6],commission_cents)
 redis.call('SET',KEYS[7],cjson.encode({event='escrow_release',order_id=order.id,buyer_id=order.buyer_id,seller_id=order.seller_id,buyer_reserve_released=order.buyer_amount,buyer_currency=order.buyer_currency,wallet_bucket=order.wallet_bucket,seller_net=order.seller_net_amount,seller_currency=order.seller_currency,commission=order.commission_amount,commission_currency=order.seller_currency,status='released',created_at=tonumber(ARGV[7])}))
 redis.call('SADD',KEYS[9],order.id..':release')
elseif ARGV[1]=='refund' then
 if type(buyer.wallets)~='table' or type(buyer.wallets.EGP)~='table' then return cjson.encode({ok=false,code='buyer_wallet_corrupt'}) end
 local bc=ARGV[5]
 local bucket=buyer.wallets and buyer.wallets[bc]
 if type(bucket)~='table' then return cjson.encode({ok=false,code='buyer_wallet_missing'}) end
 local refund_map,refund_held_map=bucket,bucket
 if tostring(order.wallet_bucket or 'topup')=='earnings' then
  if type(buyer.earnings)~='table' then buyer.earnings={EGP=0,USD=0} end
  if type(buyer.earnings_held)~='table' then buyer.earnings_held={EGP=0,USD=0} end
  refund_map,refund_held_map=buyer.earnings,buyer.earnings_held
 end
 local held=tonumber(refund_held_map.held or refund_held_map[bc] or 0)
 local available=tonumber(refund_map.available or refund_map[bc] or 0)
 local amount=tonumber(ARGV[8])
 if not held or not available or available<0 or not amount or amount<=0 then return cjson.encode({ok=false,code='held_balance_mismatch'}) end
 local held_cents=math.floor(held*100+0.5)
 local available_cents=math.floor(available*100+0.5)
 local amount_cents=math.floor(amount*100+0.5)
 if held_cents<amount_cents then return cjson.encode({ok=false,code='held_balance_mismatch'}) end
 if tostring(order.wallet_bucket or 'topup')=='topup' then
  bucket.held=(held_cents-amount_cents)/100
  bucket.available=(available_cents+amount_cents)/100
 else
  buyer.earnings_held[bc]=(held_cents-amount_cents)/100
  buyer.earnings[bc]=(available_cents+amount_cents)/100
 end
 buyer.topup=math.floor((tonumber(buyer.wallets.EGP.available or 0)*100)+0.5)/100
 buyer.held=math.floor((tonumber(buyer.wallets.EGP.held or 0)*100)+0.5)/100
 buyer._record_version=(tonumber(buyer._record_version or 0)+1)
 order.escrow_status='refunded'
 order.status='refunded'
 order.refunded_at=tonumber(ARGV[7])
 order.refund_reason=ARGV[3]
 redis.call('SET',KEYS[2],cjson.encode(buyer))
 redis.call('SET',KEYS[8],cjson.encode({event='buyer_refund',order_id=order.id,buyer_id=order.buyer_id,seller_id=order.seller_id,amount=order.buyer_amount,currency=order.buyer_currency,wallet_bucket=order.wallet_bucket,status='refunded',created_at=tonumber(ARGV[7])}))
 redis.call('SADD',KEYS[9],order.id..':refund')
else
 return cjson.encode({ok=false,code='invalid_action'})
end
order.admin_decision_by=ARGV[2]
order.admin_decision_reason=ARGV[3]
redis.call('SET',KEYS[1],cjson.encode(order))
redis.call('SREM',KEYS[4],order.id)
redis.call('SREM',KEYS[5],order.id)
return cjson.encode({ok=true,order=order})
"""
    platform_key=_key("platform_commission_cents:"+seller_currency)
    raw=_redis().eval(script,
        keys=[_key("order:"+str(order_id)),buyer_key,seller_key,_key("orders:held"),_key("orders:disputed"),platform_key,_key("ledger:"+str(order_id)+":release"),_key("ledger:"+str(order_id)+":refund"),_key("ledger:all")],
        args=[action,str(admin_id or ""),str(reason or ""),("admin" if admin_id else "cron"),buyer_currency,seller_currency,str(now),str(buyer_amount),str(seller_net),str(commission)])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    result=json.loads(raw) if isinstance(raw,str) else raw
    if result.get("ok"):
        try:
            _CTX["refresh_user"](buyer_id)
            _CTX["refresh_user"](seller_id)
        except Exception:
            pass
        try:
            if action == "release":
                _send(buyer_id, _t(buyer_id,f"✅ انتهت فترة حماية طلب الحساب #{_esc(order_id)} وتم تحرير مستحقات البائع.",f"✅ The 24-hour protection period for order #{_esc(order_id)} has ended and the seller's earnings were released."))
                _send(seller_id, _t(seller_id,f"💰 تم تحرير صافي أرباحك من طلب الحساب #{_esc(order_id)}: {_cash_display(seller_net,seller_currency)}.",f"💰 Your net earnings for account order #{_esc(order_id)} were released: {_cash_display(seller_net,seller_currency)}."))
            else:
                _send(buyer_id, _t(buyer_id,f"↩️ تم رد مبلغ طلب الحساب #{_esc(order_id)} إلى محفظتك.",f"↩️ The amount for account order #{_esc(order_id)} was refunded to your wallet."))
                _send(seller_id, _t(seller_id,f"⚠️ تم رد مبلغ طلب الحساب #{_esc(order_id)} للمشتري بعد مراجعة الإدارة. لم تُضف أرباح لهذه العملية.",f"⚠️ The buyer was refunded for account order #{_esc(order_id)} after admin review. No earnings were added for this sale."))
        except Exception:
            pass
    return result

def release_due(limit=500):
    released=[]
    for order_id in _set_members("orders:held"):
        order=_order(order_id)
        if not order or order.get("escrow_status")!="held":
            continue
        if int(order.get("escrow_until") or 0)>_now():
            continue
        result=_release_or_refund(order_id,"release")
        if result.get("ok"):
            released.append(order_id)
            try:
                _notify("✅ تم تحرير أرباح بائع من سوق الحسابات",f"رقم الطلب: <b>#{_esc(order_id)}</b>\nصافي مستحق البائع: <b>{_cash_display(order['seller_net_amount'],order['seller_currency'])}</b>","market_admin")
            except Exception:
                pass
        elif result.get("code") not in ("already_settled","escrow_not_due"):
            try:
                notify_key=_key("settlement_error_notified:"+order_id)
                if _redis().set(notify_key,"1",nx=True,ex=3600):
                    _notify("⚠️ تعذر تسوية طلب سوق الحسابات",f"رقم الطلب: <b>#{_esc(order_id)}</b>\nالسبب: <code>{_esc(result.get('code'))}</code>\nالمبلغ ما زال محجوزًا.","market_admin")
            except Exception:
                pass
    return released


def _payout_request(uid, amount, details, requested_currency=None):
    if not encryption_ready():
        return {"ok":False,"code":"encryption_unavailable"}
    currency = _currency(uid)
    if requested_currency and str(requested_currency) != currency:
        return {"ok":False,"code":"currency_changed"}
    if currency not in ("EGP", "USD"):
        return {"ok":False,"code":"invalid_currency"}
    try:
        amount = _money(amount)
    except ValueError:
        return {"ok":False,"code":"invalid_amount"}
    details = str(details or "").strip()
    if len(details) < 8 or len(details) > 500:
        return {"ok":False,"code":"invalid_details"}
    ident = str(_redis().incr(_key("payout_counter")))
    now = _now()
    row = {"id":ident,"seller_id":str(uid),"amount":_f2(amount),"currency":currency,
           "details_enc":_encrypt({"details":details}),"status":"pending","created_at":now,"updated_at":now,
           "paid_at":None,"rejected_at":None}
    script = """
local raw=redis.call('GET',KEYS[1])
if not raw then return cjson.encode({ok=false,code='user_missing'}) end
local user=cjson.decode(raw)
if tostring(user.id or '')~=ARGV[1] then return cjson.encode({ok=false,code='user_mismatch'}) end
if type(user.earnings)~='table' then user.earnings={EGP=0,USD=0} end
if type(user.earnings_held)~='table' then user.earnings_held={EGP=0,USD=0} end
local currency=ARGV[2]
local available=tonumber(user.earnings[currency] or 0)
local held=tonumber(user.earnings_held[currency] or 0)
local amount=tonumber(ARGV[3])
if not available or available<0 or not held or held<0 or not amount or amount<=0 then return cjson.encode({ok=false,code='invalid_balance'}) end
local ac=math.floor(available*100+0.5)
local hc=math.floor(held*100+0.5)
local mc=math.floor(amount*100+0.5)
if ac<mc then return cjson.encode({ok=false,code='insufficient_earnings'}) end
user.earnings[currency]=(ac-mc)/100
user.earnings_held[currency]=(hc+mc)/100
user._record_version=(tonumber(user._record_version or 0)+1)
local payout=cjson.decode(ARGV[4])
redis.call('SET',KEYS[1],cjson.encode(user))
redis.call('SET',KEYS[2],cjson.encode(payout))
redis.call('SADD',KEYS[3],payout.id)
redis.call('SADD',KEYS[4],payout.id)
redis.call('SET',KEYS[5],cjson.encode({event='seller_payout_reserve',payout_id=payout.id,seller_id=ARGV[1],amount=amount,currency=currency,status='pending',created_at=tonumber(ARGV[5])}))
return cjson.encode({ok=true,payout=payout})
"""
    raw=_redis().eval(script,keys=[f"topreach:user:{uid}",_key("payout:"+ident),_key("payouts:pending"),_key("payouts:all"),_key("ledger:payout:"+ident+":reserve")],
        args=[str(uid),currency,str(amount),json.dumps(row,ensure_ascii=False,separators=(",",":")),str(now)])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    result=json.loads(raw) if isinstance(raw,str) else raw
    if result.get("ok"):
        try: _CTX.get("refresh_user",lambda x:None)(str(uid))
        except Exception: pass
        _notify("💸 طلب سحب أرباح جديد",f"رقم الطلب: <b>#{_esc(ident)}</b>\nالبائع: <code>{_esc(uid)}</code>\nالمبلغ: <b>{_cash_display(amount,currency)}</b>\nتم إرفاق بيانات الاستلام المشفرة داخل الطلب.","market_admin_payouts")
    return result

def _decide_payout(ident, action, admin_id):
    if action not in ("paid","rejected"):
        return {"ok":False,"code":"invalid_action"}
    row=_load(_key("payout:"+str(ident)))
    if not row:
        return {"ok":False,"code":"payout_missing"}
    uid=str(row.get("seller_id") or "")
    now=_now()
    script = """
local raw=redis.call('GET',KEYS[1])
local user_raw=redis.call('GET',KEYS[2])
if not raw or not user_raw then return cjson.encode({ok=false,code='record_missing'}) end
local payout=cjson.decode(raw)
local user=cjson.decode(user_raw)
if payout.status~='pending' then return cjson.encode({ok=false,code='already_decided'}) end
if tostring(user.id or '')~=ARGV[1] then return cjson.encode({ok=false,code='user_mismatch'}) end
local currency=tostring(payout.currency or '')
if currency~='EGP' and currency~='USD' then return cjson.encode({ok=false,code='invalid_currency'}) end
if type(user.earnings)~='table' then user.earnings={EGP=0,USD=0} end
if type(user.earnings_held)~='table' then user.earnings_held={EGP=0,USD=0} end
local held=tonumber(user.earnings_held[currency] or 0)
local available=tonumber(user.earnings[currency] or 0)
local amount=tonumber(payout.amount)
if not held or held<0 or not available or available<0 or not amount or amount<=0 then return cjson.encode({ok=false,code='invalid_balance'}) end
local hc=math.floor(held*100+0.5)
local ac=math.floor(available*100+0.5)
local mc=math.floor(amount*100+0.5)
if hc<mc then return cjson.encode({ok=false,code='held_balance_mismatch'}) end
user.earnings_held[currency]=(hc-mc)/100
if ARGV[2]=='rejected' then user.earnings[currency]=(ac+mc)/100 end
user._record_version=(tonumber(user._record_version or 0)+1)
payout.status=ARGV[2]
payout.updated_at=tonumber(ARGV[4])
payout.admin_id=ARGV[3]
if ARGV[2]=='paid' then payout.paid_at=tonumber(ARGV[4]) else payout.rejected_at=tonumber(ARGV[4]) end
redis.call('SET',KEYS[2],cjson.encode(user))
redis.call('SET',KEYS[1],cjson.encode(payout))
redis.call('SREM',KEYS[3],payout.id)
redis.call('SET',KEYS[4],cjson.encode({event=ARGV[2]=='paid' and 'seller_payout_paid' or 'seller_payout_refund',payout_id=payout.id,seller_id=ARGV[1],amount=amount,currency=currency,status=ARGV[2],admin_id=ARGV[3],created_at=tonumber(ARGV[4])}))
redis.call('SADD',KEYS[5],payout.id..':'..ARGV[2])
return cjson.encode({ok=true,payout=payout})
"""
    raw=_redis().eval(script,keys=[_key("payout:"+str(ident)),f"topreach:user:{uid}",_key("payouts:pending"),_key("ledger:payout:"+str(ident)+":"+action),_key("ledger:all")],
        args=[uid,action,str(admin_id),str(now)])
    if isinstance(raw,bytes): raw=raw.decode("utf-8")
    result=json.loads(raw) if isinstance(raw,str) else raw
    if result.get("ok"):
        try: _CTX.get("refresh_user",lambda x:None)(uid)
        except Exception: pass
        if action=="paid":
            _send(uid,_t(uid,f"✅ تم تأكيد صرف طلب سحب الأرباح #{_esc(ident)} بقيمة {_cash_display(row['amount'],row['currency'])}.",f"✅ Payout request #{_esc(ident)} was marked paid: {_cash_display(row['amount'],row['currency'])}."))
        else:
            _send(uid,_t(uid,f"↩️ تم رفض طلب السحب #{_esc(ident)} وإرجاع المبلغ إلى رصيد أرباحك.",f"↩️ Payout request #{_esc(ident)} was rejected and the amount was returned to your earnings balance."))
    return result

def _seller_payouts(uid,cid):
    try:
        user=_user(uid)
        ensure=_CTX.get("ensure_wallet_schema")
        if ensure: ensure(user)
        earnings=user.get("earnings") or {}
        currency=_currency(uid)
        available=float(earnings.get(currency,0) or 0)
    except Exception:
        currency=_currency(uid); available=0
    rows=[[{"text":"💸 طلب سحب الأرباح" if _lang(uid)=="ar" else "💸 Request withdrawal","callback_data":"market_payout_start"}]]
    own=[]
    for ident in _set_members("payouts:all"):
        row=_load(_key("payout:"+ident),{})
        if str(row.get("seller_id"))==str(uid): own.append(row)
    own=sorted(own,key=lambda x:int(x.get("created_at") or 0),reverse=True)[:15]
    for row in own:
        status={"pending":"⏳ قيد المراجعة","paid":"✅ تم الصرف","rejected":"↩️ مرفوض - تم رد المبلغ"}.get(row.get("status"),row.get("status"))
        rows.append([{"text":f"#{row['id']} | {status} | {_cash_display(row['amount'],row['currency'])}","callback_data":"market_payout_view:"+str(row["id"])}])
    rows.append([{"text":"⬅ رجوع","callback_data":"market_store"}])
    _send(cid,_t(uid,f"💰 <b>أرباحك وسحب الرصيد</b>\nالرصيد المتاح للسحب: <b>{_cash_display(available,currency)}</b>\nالمبالغ قيد الطلب تظل محجوزة حتى قرار الإدارة.",f"💰 <b>Earnings & withdrawals</b>\nAvailable to withdraw: <b>{_cash_display(available,currency)}</b>\nRequested amounts remain held until an admin decision."),rows)

def _admin_payouts(uid,cid):
    if not _admin(uid): return
    rows=[]
    for ident in _set_members("payouts:pending")[:50]:
        row=_load(_key("payout:"+ident),{})
        if row and row.get("status")=="pending":
            rows.append([{"text":f"#{ident} | {row.get('seller_id')} | {_cash_display(row.get('amount'),row.get('currency'))}","callback_data":"market_admin_payout:"+ident}])
    rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
    _send(cid,"💸 <b>طلبات سحب أرباح البائعين</b>",rows)


def _admin_dashboard(uid,cid):
    pending=len(_set_members("listings:pending"))
    active=len(_set_members("listings:active"))
    sold=len(_set_members("listings:sold"))
    disputes=len(_set_members("disputes:open"))
    pending_payouts=len(_set_members("payouts:pending"))
    pending_orders=len(_set_members("orders:held"))
    rate=_commission()
    scope=_scope()
    security_state=("جاهز" if encryption_ready() else "غير جاهز")
    scheduler_state=("جاهز" if settlement_ready() else "غير جاهز")
    payout_state=("مفعّل" if payout_ready() else "متوقف من إعدادات الإدارة")
    env_diag=environment_diagnostics()
    yes_no=lambda value: "نعم" if value else "لا"
    env_diagnostics_text=(
        "\n\n🧪 <b>فحص بيئة التشغيل (بدون عرض الأسرار)</b>"
        f"\nTOPREACH_ENCRYPTION_SECRET موجود: <b>{yes_no(env_diag['encryption_present'])}</b>"
        f"\nطول مفتاح التشفير مناسب: <b>{yes_no(env_diag['encryption_length_ok'])}</b>"
        f"\nمكتبة التشفير متاحة: <b>{yes_no(env_diag['crypto_dependency'])}</b>"
        f"\nCRON_SECRET موجود: <b>{yes_no(env_diag['cron_present'])}</b>"
        f"\nطول CRON_SECRET مناسب: <b>{yes_no(env_diag['cron_length_ok'])}</b>"
        f"\nتفعيل البيع إداريًا: <b>{yes_no(env_diag['sales_enabled'])}</b>"
        f"\nبيئة Vercel: <code>{env_diag['vercel_env']}</code>"
        f"\nعنوان التشغيل: <code>{env_diag['vercel_url']}</code>"
        f"\nفرع Git: <code>{env_diag['git_branch']}</code>"
        f"\nCommit التشغيل: <code>{env_diag['git_commit']}</code>"
    )
    sales={"EGP":Decimal("0"),"USD":Decimal("0")}
    settled_sales={"EGP":Decimal("0"),"USD":Decimal("0")}
    commissions={"EGP":Decimal("0"),"USD":Decimal("0")}
    seller_nets={"EGP":Decimal("0"),"USD":Decimal("0")}
    released=0
    for order_id in _set_members("orders:all"):
        order=_order(order_id)
        if not order:
            continue
        currency=str(order.get("seller_currency") or "")
        if currency in sales and order.get("status") in ("paid_held","released"):
            sales[currency]+=Decimal(str(order.get("gross_amount") or 0))
        if currency in settled_sales and order.get("status")=="released":
            settled_sales[currency]+=Decimal(str(order.get("gross_amount") or 0))
            commissions[currency]+=Decimal(str(order.get("commission_amount") or 0))
            seller_nets[currency]+=Decimal(str(order.get("seller_net_amount") or 0))
            released+=1
    _send(cid,f"🛍 <b>إدارة سوق الحسابات</b>\n\n🕓 قيد المراجعة: {pending}\n🟢 معروض للبيع: {active}\n✅ مباع: {sold}\n⚠️ نزاعات مفتوحة: {disputes}\n⏳ طلبات بانتظار التسوية: {pending_orders}\n\n💰 إجمالي المبيعات: EGP {_f2(sales['EGP']):.2f} | USD {_f2(sales['USD']):.2f}\nالمبيعات المسوّاة: {released}\nEGP المسوّى: {_f2(settled_sales['EGP']):.2f} | عمولة: {_f2(commissions['EGP']):.2f} | صافي البائعين: {_f2(seller_nets['EGP']):.2f}\nUSD المسوّى: {_f2(settled_sales['USD']):.2f} | عمولة: {_f2(commissions['USD']):.2f} | صافي البائعين: {_f2(seller_nets['USD']):.2f}\n\n🔐 التشفير: <b>{security_state}</b>\n⏱️ التسوية المجدولة: <b>{scheduler_state}</b>\n💸 سحب أرباح البائعين: <b>{payout_state}</b>.{env_diagnostics_text}\n\nعمولة المنصة: <b>{rate}%</b>\nنطاق البيع: <b>{'المصريون فقط' if scope=='egypt_only' else 'كل الدول المؤكدة'}</b>",
          [[{"text":f"📋 مراجعة الحسابات ({pending})","callback_data":"market_admin_pending"}],
           [{"text":"🛍 الحسابات المعروضة","callback_data":"market_admin_active"}],
           [{"text":f"✅ الحسابات المباعة ({sold})","callback_data":"market_admin_sold"}],
           [{"text":"🧾 طلبات الشراء","callback_data":"market_admin_orders"}],
           [{"text":f"⚠️ النزاعات ({disputes})","callback_data":"market_admin_disputes"}],
           [{"text":f"💸 طلبات سحب الأرباح ({pending_payouts})","callback_data":"market_admin_payouts"}],
           [{"text":"⚙️ إعدادات السوق","callback_data":"market_admin_settings"}],
           [{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])

def _market_store(uid,cid):
    active=_set_members("listings:active")
    grouped={}
    for ident in active:
        row=_listing(ident)
        if row and row.get("status")=="active":
            grouped[row.get("platform","other")]=grouped.get(row.get("platform","other"),0)+1
    rows=[]
    for p in _platforms():
        count=grouped.get(p["id"],0)
        if count:
            rows.append([{"text":f"{p['emoji']} {p['name']} ({count})","callback_data":"market_browse:"+p["id"]}])
    rows.append([{"text":"🧾 مشترياتي","callback_data":"market_my_orders"}])
    rows.append([{"text":"💰 أرباحي والسحب","callback_data":"market_payouts"}])
    rows.append([{"text":"⬅ القائمة الرئيسية" if _lang(uid)=="ar" else "⬅ Main menu","callback_data":"menu_home"}])
    _send(cid,"🛍 <b>متجر الحسابات</b>\n\nاختر المنصة لعرض الحسابات المتاحة." if _lang(uid)=="ar" else "🛍 <b>Account Marketplace</b>\n\nChoose a platform to browse available accounts.",rows)

def _browse(uid,cid,platform):
    rows=[]
    for ident in _set_members("listings:active"):
        row=_listing(ident)
        if not row or row.get("status")!="active" or row.get("platform")!=platform:
            continue
        try:
            buyer_cur=_currency(uid)
            seller_cur=row["currency"]
            if buyer_cur==seller_cur:
                shown=Decimal(str(row["price"]))
            else:
                rate=_fx()
                shown=Decimal(str(row["price"]))*rate if buyer_cur=="EGP" else Decimal(str(row["price"]))/rate
            label=f"#{ident} • {_f2(shown):.2f} {buyer_cur}"
        except Exception:
            label=f"#{ident} • {_f2(row['price']):.2f} {seller_cur}"
        rows.append([{"text":label,"callback_data":"market_view:"+str(ident)}])
    rows=rows[:40]
    rows.append([{"text":"⬅ متجر الحسابات","callback_data":"market_store"}])
    platform_name=next((p["name"] for p in _platforms() if p["id"]==platform),platform)
    _send(cid,_t(uid,f"🛍 <b>{_esc(platform_name)}</b>\nاختر حسابًا لعرض التفاصيل:",f"🛍 <b>{_esc(platform_name)}</b>\nChoose an account to view details:"),rows)

def _view_listing(uid,cid,ident):
    row=_listing(ident)
    if not row or row.get("status")!="active":
        _send(cid,_t(uid,"الحساب لم يعد متاحًا للبيع.","This account is no longer available."))
        return
    buyer_cur=_currency(uid)
    seller_cur=row["currency"]
    try:
        if buyer_cur==seller_cur: shown=Decimal(str(row["price"]))
        else:
            rate=_fx()
            shown=Decimal(str(row["price"]))*rate if buyer_cur=="EGP" else Decimal(str(row["price"]))/rate
        amount=_f2(shown)
    except Exception:
        _send(cid,_t(uid,"⚠️ سعر الصرف غير متاح حاليًا.","⚠️ The exchange rate is currently unavailable."))
        return
    body=_t(uid,f"🛍 <b>{_esc(row.get('platform_name') or row['platform'])}</b>\nكود الحساب: <code>#{_esc(ident)}</code>\n\n{_esc(row['description'])}\n\n💰 السعر: <b>{_cash_display(amount,buyer_cur)}</b>\n\n🔒 بيانات البائع سرية، وسيتم تسليم بيانات الحساب بعد إتمام الشراء.",
                  f"🛍 <b>{_esc(row.get('platform_name') or row['platform'])}</b>\nAccount code: <code>#{_esc(ident)}</code>\n\n{_esc(row['description'])}\n\n💰 Price: <b>{_cash_display(amount,buyer_cur)}</b>\n\n🔒 Seller identity is private. Account credentials are delivered privately after purchase.")
    _send(cid,body,[[{"text":"🛒 شراء الحساب" if _lang(uid)=="ar" else "🛒 Buy account","callback_data":"market_buy:"+str(ident)}],
                     [{"text":"⬅ رجوع" if _lang(uid)=="ar" else "⬅ Back","callback_data":"market_browse:"+str(row['platform'])}]])

def _buyer_orders(uid,cid):
    orders=[]
    for ident in _set_members("orders:all"):
        row=_order(ident)
        if row and str(row.get("buyer_id"))==str(uid):
            orders.append(row)
    orders=sorted(orders,key=lambda x:int(x.get("created_at") or 0),reverse=True)[:30]
    rows=[]
    for row in orders:
        status={"paid_held":"🔒 محجوز","released":"✅ مكتمل","refunded":"↩️ مسترد"}.get(row.get("status"),row.get("status"))
        rows.append([{"text":f"طلب #{row['id']} | {status} | {_cash_display(row['buyer_amount'],row['buyer_currency'])}","callback_data":"market_buyer_order:"+str(row["id"])}])
    rows.append([{"text":"⬅ متجر الحسابات","callback_data":"market_store"}])
    _send(cid,_t(uid,"🧾 <b>مشترياتي من سوق الحسابات</b>","🧾 <b>My marketplace purchases</b>"),rows)

def _seller_listings(uid,cid):
    ids=_set_members("listings:all")
    own=[]
    for ident in ids:
        row=_listing(ident)
        if row and str(row.get("seller_id"))==str(uid):
            own.append(row)
    own=sorted(own,key=lambda x:int(x.get("created_at") or 0),reverse=True)[:30]
    rows=[]
    for row in own:
        status={"pending_review":"🕓 مراجعة","active":"🟢 للبيع","sold":"✅ مباع","rejected":"❌ مرفوض","removed":"⏹ متوقف"}.get(row.get("status"),row.get("status"))
        rows.append([{"text":f"#{row['id']} | {status}","callback_data":"market_my_view:"+str(row["id"])}])
    rows.append([{"text":"💰 أرباحي والسحب","callback_data":"market_payouts"}])
    rows.append([{"text":"⬅ رجوع","callback_data":"menu_home"}])
    _send(cid,_t(uid,"📦 <b>حساباتي المعروضة</b>\nاختر عرضًا لمتابعة حالته:","📦 <b>My listings</b>\nChoose a listing to check its status:"),rows)

def _admin_listing(uid,cid,mid,ident):
    if not _admin(uid):
        _edit(cid,mid,"❌ هذه الشاشة متاحة للأدمن الرئيسي فقط.")
        return
    row=_listing(ident)
    if not row:
        _edit(cid,mid,"العرض غير موجود.")
        return
    try:
        credentials=_decrypt(row["credentials_enc"])
        secret="\n".join(f"• <b>{_esc(k)}</b>: <code>{_esc(v)}</code>" for k,v in credentials.items())
    except Exception:
        secret="❌ تعذر فك تشفير بيانات الدخول. لا توافق على هذا العرض."
    body=(f"📋 <b>مراجعة عرض الحساب #{ident}</b>\n\nالمنصة: {_esc(row.get('platform_name') or row['platform'])}\nالسعر: {_cash_display(row['price'],row['currency'])}\nالبائع: <code>{_esc(row['seller_id'])}</code>\nالوصف: {_esc(row['description'])}\n\n🔐 <b>بيانات الدخول السرية (للأدمن فقط)</b>\n{secret}")
    rows=[]
    if row.get("status")=="pending_review":
        rows.extend([[{"text":"✅ موافقة ونشر","callback_data":"market_admin_approve:"+str(ident)}],
                     [{"text":"❌ رفض العرض","callback_data":"market_admin_reject:"+str(ident)}]])
    rows.append([{"text":"⬅ رجوع","callback_data":"market_admin_pending"}])
    _edit_raw(cid,mid,body,rows)

def _admin_pending(uid,cid):
    if not _admin(uid): return
    rows=[]
    for ident in _set_members("listings:pending")[:40]:
        row=_listing(ident)
        if row and row.get("status")=="pending_review":
            rows.append([{"text":f"#{ident} | {row.get('platform')} | {_f2(row.get('price')):.2f} {row.get('currency')}","callback_data":"market_admin_review:"+ident}])
    rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
    _send(cid,"📋 <b>الحسابات المنتظرة للمراجعة</b>",rows)

def _admin_settings(uid,cid):
    if not _admin(uid): return
    scope=_scope()
    _send(cid,f"⚙️ <b>إعدادات سوق الحسابات</b>\n\nالعمولة الحالية: {_commission()}%\nنطاق البيع: {'المصريون فقط' if scope=='egypt_only' else 'كل الدول المؤكدة'}",
          [[{"text":"✏️ تعديل العمولة","callback_data":"market_admin_set_commission"}],
           [{"text":"🌍 السماح لكل الدول" if scope=="egypt_only" else "🇪🇬 المصريون فقط","callback_data":"market_admin_toggle_scope"}],
           [{"text":"➕ إضافة منصة","callback_data":"market_admin_add_platform"}],
           [{"text":"⬅ إدارة السوق","callback_data":"market_admin"}]])

def handle_callback(uid,cid,mid,data):
    if not str(data).startswith("market_"):
        return False
    if (str(data).startswith("market_admin") or str(data) in ("market_sell","market_my_listings","market_my_orders","market_payouts","market_payout_start")
        or str(data)=="market_sell_submit" or str(data).startswith(("market_platform:","market_my_view:","market_buyer_order:","market_edit_","market_remove:","market_buy:","market_buy_confirm:","market_dispute:","market_payout_view:"))):
        if not _private_chat(uid,cid):
            _edit(cid,mid,_t(uid,"🔒 هذه العملية متاحة في المحادثة الخاصة مع البوت فقط.","🔒 This action is available only in your private chat with the bot."))
            return True
    if data=="market_cancel":
        _clear_state(uid); _edit(cid,mid,"تم إلغاء العملية.",[[{"text":"⬅ القائمة الرئيسية","callback_data":"menu_home"}]]); return True
    if data.startswith("market_platform:"):
        allowed,reason=_seller_allowed(uid)
        if not allowed: _edit(cid,mid,reason); return True
        ident=data.split(":",1)[1]
        platform=next((p for p in _platforms() if p["id"]==ident),None)
        if not platform: _edit(cid,mid,"المنصة غير متاحة."); return True
        _set_state(uid,{"step":"market_sell_price","platform":platform["id"],"platform_name":platform["name"],"started_at":_now()})
        _edit(cid,mid,_t(uid,"ابعت السعر الذي تريد بيع الحساب به، بعملة محفظتك.","Send the asking price in your wallet currency."))
        return True
    if data=="market_sell_submit":
        state=_state(uid)
        if state.get("step")!="market_sell_confirm" or not state.get("credentials_enc"):
            _edit(cid,mid,"انتهت جلسة إضافة الحساب. ابدأ من جديد."); return True
        allowed,reason=_seller_allowed(uid)
        if not allowed: _clear_state(uid); _edit(cid,mid,reason); return True
        if str(state.get("currency")) != str(_currency(uid)):
            _clear_state(uid); _edit(cid,mid,_t(uid,"تغيرت عملة محفظتك أثناء إضافة الحساب. ابدأ من جديد.","Your wallet currency changed during listing creation. Please start again.")); return True
        try:
            _new_listing(uid,state)
            _edit(cid,mid,_t(uid,"✅ تم إرسال العرض للمراجعة.","✅ Your listing was submitted for review."))
        except Exception:
            _edit(cid,mid,_t(uid,"⚠️ تعذر حفظ العرض بأمان. لم يتم نشره. حاول مرة أخرى.","⚠️ The listing could not be saved securely and was not published. Please try again."))
        return True
    if data=="market_sell":
        start_sell(uid,cid); return True
    if data=="market_store":
        _market_store(uid,cid); return True
    if data.startswith("market_browse:"):
        _browse(uid,cid,data.split(":",1)[1]); return True
    if data.startswith("market_view:"):
        _view_listing(uid,cid,data.split(":",1)[1]); return True
    if data.startswith("market_buy:"):
        ident=data.split(":",1)[1]
        row=_listing(ident)
        if not row or row.get("status")!="active":
            _edit(cid,mid,"الحساب لم يعد متاحًا."); return True
        if str(row.get("seller_id"))==str(uid):
            _edit(cid,mid,"لا يمكنك شراء حسابك الخاص."); return True
        _edit(cid,mid,_t(uid,f"تأكيد شراء الحساب <b>#{_esc(ident)}</b>؟\nسيتم حجز المبلغ من محفظتك وتسليم بيانات الحساب في محادثتك الخاصة.\nتبدأ فترة الحماية لمدة 24 ساعة بعد الشراء.",
              f"Confirm purchase of account <b>#{_esc(ident)}</b>?\nThe amount will be reserved from your wallet and the credentials sent privately.\nThe 24-hour buyer protection period starts after purchase."),
              [[{"text":"✅ تأكيد الشراء" if _lang(uid)=="ar" else "✅ Confirm purchase","callback_data":"market_buy_confirm:"+ident}],
               [{"text":"❌ إلغاء" if _lang(uid)=="ar" else "❌ Cancel","callback_data":"market_view:"+ident}]])
        return True
    if data.startswith("market_buy_confirm:"):
        parts=data.split(":")
        ident=parts[1] if len(parts)>1 else ""
        wallet_bucket=parts[2] if len(parts)>2 else ""
        if wallet_bucket not in ("topup","earnings"):
            row=_listing(ident)
            if not row or row.get("status")!="active":
                _edit(cid,mid,"الحساب لم يعد متاحًا."); return True
            buyer_cur=_currency(uid)
            try:
                seller_cur=str(row.get("currency") or "")
                price=Decimal(str(row.get("price")))
                if buyer_cur!=seller_cur:
                    rate=_fx()
                    price=price*rate if buyer_cur=="EGP" else price/rate
                amount=_f2(price)
                user=_user(uid)
                ensure_schema=_CTX.get("ensure_wallet_schema")
                if ensure_schema: ensure_schema(user)
                topup=float((user.get("wallets") or {}).get(buyer_cur,{}).get("available",0) or 0)
                earnings=float((user.get("earnings") or {}).get(buyer_cur,0) or 0)
            except Exception:
                _edit(cid,mid,_t(uid,"تعذر قراءة أرصدة المحافظ أو حساب السعر.","Could not read wallet balances or calculate the price.")); return True
            rows=[]
            if topup+0.000001>=amount:
                rows.append([{"text":f"💳 الدفع من رصيد الشحن ({_cash_display(topup,buyer_cur)})","callback_data":f"market_buy_confirm:{ident}:topup"}])
            if earnings+0.000001>=amount:
                rows.append([{"text":f"💸 الدفع من الأرباح ({_cash_display(earnings,buyer_cur)})","callback_data":f"market_buy_confirm:{ident}:earnings"}])
            if not rows:
                _edit(cid,mid,_t(uid,f"❌ لا يوجد رصيد كافٍ. المطلوب {_cash_display(amount,buyer_cur)}. رصيد الشحن: {_cash_display(topup,buyer_cur)}. الأرباح: {_cash_display(earnings,buyer_cur)}.",f"❌ Insufficient balance. Required {_cash_display(amount,buyer_cur)}. Top-up: {_cash_display(topup,buyer_cur)}. Earnings: {_cash_display(earnings,buyer_cur)}.")); return True
            rows.append([{"text":"❌ إلغاء" if _lang(uid)=="ar" else "❌ Cancel","callback_data":"market_view:"+ident}])
            _edit(cid,mid,_t(uid,f"💳 اختر المحفظة لشراء الحساب #{_esc(ident)}.\nالمطلوب: {_cash_display(amount,buyer_cur)}\nسيُخصم المبلغ كاملًا من المحفظة المختارة فقط.",f"💳 Choose a wallet to buy account #{_esc(ident)}.\nRequired: {_cash_display(amount,buyer_cur)}\nThe full amount will be deducted from the selected wallet only."),rows)
            return True
        result=create_purchase(uid,ident,wallet_bucket)
        if not result.get("ok"):
            messages_ar={"invalid_wallet_bucket":"اختيار المحفظة غير صالح.","insufficient_funds":"رصيد المحفظة المختارة لم يعد كافيًا.","listing_unavailable":"الحساب تم بيعه أو لم يعد متاحًا.","self_purchase":"لا يمكنك شراء حسابك الخاص.","secure_data_unavailable":"تعذر التحقق من بيانات الحساب المشفرة؛ لم يتم خصم أي رصيد.","settlement_unavailable":"نظام التسوية المؤجلة غير مهيأ؛ لم يتم خصم أي رصيد.","payout_unavailable":"سحب أرباح البائعين غير مهيأ؛ لم يتم خصم أي رصيد.","wallet_country_or_currency_unverified":"أكد دولة حسابك أولًا.","fx_or_price_unavailable":"تعذر حساب السعر أو سعر الصرف؛ لم يتم خصم أي رصيد.","listing_changed":"تغيرت بيانات العرض. افتح الحساب مرة أخرى قبل الشراء."}
            messages_en={"invalid_wallet_bucket":"Invalid wallet selection.","insufficient_funds":"The selected wallet no longer has enough funds.","listing_unavailable":"This account has been sold or is no longer available.","self_purchase":"You cannot buy your own listing.","secure_data_unavailable":"The encrypted account credentials could not be verified. No balance was deducted.","settlement_unavailable":"The escrow scheduler is not configured. No balance was deducted.","payout_unavailable":"Seller payouts are not configured. No balance was deducted.","wallet_country_or_currency_unverified":"Verify your wallet country first.","fx_or_price_unavailable":"The price or exchange rate could not be calculated. No balance was deducted.","listing_changed":"The listing changed. Reopen it before purchasing."}
            error_text="❌ "+(messages_en if _lang(uid)=="en" else messages_ar).get(result.get("code"),_t(uid,"تعذر إتمام الشراء. لم يتم خصم أي رصيد.","Purchase failed. No balance was deducted."))
            error_kb=[[{"text":"🌍 تأكيد الدولة","callback_data":"wallet_country_verify"}]] if result.get("code")=="wallet_country_or_currency_unverified" else None
            _edit(cid,mid,error_text,error_kb)
            return True
        order=result["order"]
        listing=_listing(ident)
        delivered=False
        try:
            credentials=_decrypt(listing["credentials_enc"])
            lines="\n".join(f"<b>{_esc(k)}</b>: <code>{_esc(v)}</code>" for k,v in credentials.items())
            delivery_text=_t(uid,f"✅ <b>تم شراء الحساب #{_esc(ident)}</b>\nرقم الطلب: <b>#{_esc(order['id'])}</b>\n\n🔐 <b>بيانات الحساب</b>\n{lines}\n\n⚠️ غيّر كلمة المرور وبيانات الاسترداد فورًا، وتأكد من تأمين الحساب.\nفترة حماية المشتري تنتهي بعد 24 ساعة.\n\nإذا واجهت مشكلة، استخدم زر الإبلاغ أدناه.",
                               f"✅ <b>Account #{_esc(ident)} purchased</b>\nOrder: <b>#{_esc(order['id'])}</b>\n\n🔐 <b>Account credentials</b>\n{lines}\n\n⚠️ Change the password and recovery details immediately, and secure the account.\nThe 24-hour buyer protection period is now active.\n\nIf you encounter a problem, use the dispute button below.")
            response=_CTX["tg"]("sendMessage",{"chat_id":str(uid),"text":delivery_text,"parse_mode":"HTML","_skip_localization":True,"reply_markup":{"inline_keyboard":[[{"text":"⚠️ الإبلاغ عن مشكلة" if _lang(uid)=="ar" else "⚠️ Report a problem","callback_data":"market_dispute:"+str(order["id"])}]]}})
            payload=response.json() if response is not None else {}
            delivered=bool(response is not None and response.status_code==200 and payload.get("ok"))
            if delivered:
                _mark_credentials_delivered(order["id"])
            else:
                _notify("⚠️ تعذر تسليم بيانات حساب بعد حجز المبلغ",f"طلب الحساب: <b>#{_esc(order['id'])}</b>\nالمشتري: <code>{_esc(uid)}</code>\nيلزم إعادة محاولة التسليم من الإدارة.","market_admin_orders")
        except Exception:
            _notify("⚠️ فشل تسليم بيانات حساب بعد حجز المبلغ",f"طلب الحساب: <b>#{_esc(order['id'])}</b>\nالمشتري: <code>{_esc(uid)}</code>\nالمبلغ ما زال محجوزًا.","market_admin_orders")
        _edit(cid,mid,_t(uid,("✅ تم الشراء وحجز المبلغ. " + ("تم إرسال بيانات الحساب في رسالة خاصة." if delivered else "تعذر إرسال بيانات الحساب تلقائيًا؛ تم تنبيه الإدارة لإعادة التسليم، والمبلغ ما زال محجوزًا.") + " تبدأ فترة الحماية لمدة 24 ساعة."),
              ("✅ Purchase completed and amount reserved. " + ("Credentials were sent privately." if delivered else "Automatic delivery failed; the admin has been notified to retry. Your funds remain held.") + " The 24-hour protection period has started.")))
        _notify("🛍 عملية شراء جديدة في سوق الحسابات",f"رقم الطلب: <b>#{_esc(order['id'])}</b>\nالعرض: <b>#{_esc(ident)}</b>\nالمشتري: <code>{_esc(uid)}</code>\nالبائع: <code>{_esc(order['seller_id'])}</code>\nالمبلغ المحجوز: <b>{_cash_display(order['buyer_amount'],order['buyer_currency'])}</b>","market_admin_orders")
        _send(order["seller_id"],_t(order["seller_id"],f"🎉 تم بيع حسابك #{_esc(ident)}. صافي مستحقاتك بعد عمولة المنصة: {_cash_display(order['seller_net_amount'],order['seller_currency'])}. سيتم تحريرها بعد انتهاء فترة الحماية.",f"🎉 Your account #{_esc(ident)} was sold. Your net earnings after the platform commission are {_cash_display(order['seller_net_amount'],order['seller_currency'])}. They will be released after the protection period."))
        return True
    if data=="market_my_orders":
        _buyer_orders(uid,cid); return True
    if data=="market_payouts":
        _seller_payouts(uid,cid); return True
    if data=="market_payout_start":
        try:
            user=_user(uid); ensure=_CTX.get("ensure_wallet_schema")
            if ensure: ensure(user)
            currency=_currency(uid); available=float((user.get("earnings") or {}).get(currency,0) or 0)
        except Exception:
            currency=_currency(uid); available=0
        if available<=0:
            _edit(cid,mid,_t(uid,"لا يوجد رصيد أرباح متاح للسحب حاليًا.","There is no available earnings balance to withdraw."),[[{"text":"⬅ أرباحي","callback_data":"market_payouts"}]])
            return True
        _set_state(uid,{"step":"market_payout_amount","currency":currency})
        _edit(cid,mid,_t(uid,f"رصيد أرباحك المتاح: {_cash_display(available,currency)}\nابعت المبلغ الذي تريد سحبه، أو اكتب /cancel للإلغاء.",f"Available earnings: {_cash_display(available,currency)}\nSend the amount to withdraw, or /cancel to cancel."))
        return True
    if data.startswith("market_payout_view:"):
        ident=data.split(":",1)[1]; row=_load(_key("payout:"+ident),{})
        if not row or str(row.get("seller_id"))!=str(uid): _edit(cid,mid,"طلب السحب غير موجود."); return True
        status={"pending":"قيد المراجعة","paid":"تم الصرف","rejected":"مرفوض وتم رد المبلغ"}.get(row.get("status"),row.get("status"))
        try: payout_details=_decrypt(row["details_enc"]).get("details","") if row.get("details_enc") else row.get("details","")
        except Exception: payout_details="تعذر فك تشفير بيانات الاستلام."
        _edit(cid,mid,f"💸 <b>طلب سحب #{_esc(ident)}</b>\nالمبلغ: {_cash_display(row['amount'],row['currency'])}\nالحالة: <b>{status}</b>\nبيانات الاستلام: {_esc(payout_details)}",[[{"text":"⬅ أرباحي","callback_data":"market_payouts"}]])
        return True
    if data.startswith("market_buyer_order:"):
        ident=data.split(":",1)[1]; row=_order(ident)
        if not row or str(row.get("buyer_id"))!=str(uid):
            _edit(cid,mid,"الطلب غير موجود."); return True
        body=_t(uid,f"🧾 <b>طلب الحساب #{ident}</b>\nالمبلغ: {_cash_display(row['buyer_amount'],row['buyer_currency'])}\nحالة الحجز: {row['escrow_status']}\nوقت انتهاء الحماية: {time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(row['escrow_until']))} UTC",
                     f"🧾 <b>Account order #{ident}</b>\nAmount: {_cash_display(row['buyer_amount'],row['buyer_currency'])}\nEscrow status: {row['escrow_status']}\nProtection ends: {time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(row['escrow_until']))} UTC")
        rows=[]
        if row.get("escrow_status")=="held" and _now()<int(row.get("escrow_until") or 0):
            rows.append([{"text":"⚠️ الإبلاغ عن مشكلة" if _lang(uid)=="ar" else "⚠️ Report a problem","callback_data":"market_dispute:"+ident}])
        rows.append([{"text":"⬅ مشترياتي" if _lang(uid)=="ar" else "⬅ My purchases","callback_data":"market_my_orders"}])
        _edit(cid,mid,body,rows); return True
    if data=="market_my_listings":
        _seller_listings(uid,cid); return True
    if data.startswith("market_my_view:"):
        ident=data.split(":",1)[1]; row=_listing(ident)
        if not row or str(row.get("seller_id"))!=str(uid):
            _edit(cid,mid,"العرض غير موجود."); return True
        status={"pending_review":"قيد المراجعة","active":"معروض للبيع","sold":"تم البيع","rejected":"مرفوض","removed":"متوقف"}.get(row.get("status"),row.get("status"))
        body=f"📦 <b>عرض #{ident}</b>\nالمنصة: {_esc(row.get('platform_name') or row['platform'])}\nالسعر: {_cash_display(row['price'],row['currency'])}\nالحالة: <b>{status}</b>\n\n{_esc(row['description'])}"
        rows=[]
        if row.get("status") in ("active","pending_review","rejected"):
            rows.append([{"text":"✏️ تعديل السعر","callback_data":"market_edit_price:"+ident}])
            rows.append([{"text":"✏️ تعديل الوصف","callback_data":"market_edit_desc:"+ident}])
            rows.append([{"text":"🗑 حذف العرض","callback_data":"market_remove:"+ident}])
        rows.append([{"text":"⬅ حساباتي","callback_data":"market_my_listings"}])
        _edit(cid,mid,body,rows); return True
    if data.startswith(("market_edit_price:","market_edit_desc:")):
        ident=data.split(":",1)[1]; row=_listing(ident)
        if not row or str(row.get("seller_id"))!=str(uid) or row.get("status") not in ("active","pending_review","rejected"):
            _edit(cid,mid,"لا يمكن تعديل هذا العرض."); return True
        field="price" if data.startswith("market_edit_price:") else "description"
        _set_state(uid,{"step":"market_edit_"+field,"listing_id":ident})
        _edit(cid,mid,"ابعت السعر الجديد:" if field=="price" else "ابعت الوصف الجديد:")
        return True
    if data.startswith("market_remove:"):
        ident=data.split(":",1)[1]; row=_listing(ident)
        if not row or str(row.get("seller_id"))!=str(uid) or row.get("status") not in ("active","pending_review","rejected"):
            _edit(cid,mid,"لا يمكن حذف هذا العرض."); return True
        result=_owner_update_listing(uid,ident,{},remove=True)
        _edit(cid,mid,"✅ تم إيقاف العرض مع الاحتفاظ بالسجل." if result.get("ok") else "⚠️ العرض لم يعد قابلًا للحذف."); return True
    if data=="market_dispute":
        _edit(cid,mid,"استخدم زر الإبلاغ الموجود في تفاصيل طلب الشراء."); return True
    if data.startswith("market_dispute:"):
        ident=data.split(":",1)[1]; order=_order(ident)
        if not order or str(order.get("buyer_id"))!=str(uid) or order.get("escrow_status")!="held" or _now()>=int(order.get("escrow_until") or 0):
            _edit(cid,mid,_t(uid,"لا يمكن فتح بلاغ لهذا الطلب أو انتهت فترة الحماية.","A dispute cannot be opened for this order, or the protection period has ended.")); return True
        _set_state(uid,{"step":"market_dispute_reason","order_id":ident})
        _edit(cid,mid,"اشرح المشكلة التي واجهتك في الحساب (من 5 إلى 1200 حرف).")
        return True
    if data=="market_admin":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        _admin_dashboard(uid,cid); return True
    if data=="market_admin_pending":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        _admin_pending(uid,cid); return True
    if data.startswith("market_admin_review:"):
        _admin_listing(uid,cid,mid,data.split(":",1)[1]); return True
    if data.startswith("market_admin_approve:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; row=_listing(ident)
        if not row or row.get("status")!="pending_review":
            _edit(cid,mid,"العرض لم يعد قيد المراجعة."); return True
        allowed,reason=_seller_allowed(row["seller_id"])
        if not allowed:
            _edit(cid,mid,"⚠️ لا يمكن الموافقة: البائع لم يعد مستوفيًا لسياسة الدول المسموح لها بالبيع."); return True
        if not payout_ready():
            _edit(cid,mid,"⚠️ لا يمكن نشر الحسابات قبل ربط مسار سحب أرباح البائعين."); return True
        if not encryption_ready() or not settlement_ready():
            _edit(cid,mid,"⚠️ لا يمكن الموافقة قبل ضبط TOPREACH_ENCRYPTION_SECRET وCRON_SECRET في Vercel."); return True
        try: _decrypt(row["credentials_enc"])
        except Exception: _edit(cid,mid,"❌ بيانات الدخول غير قابلة لفك التشفير. لا يمكن الموافقة."); return True
        result=_admin_listing_status(ident,"active",uid)
        if not result.get("ok"):
            _edit(cid,mid,"⚠️ العرض لم يعد قيد المراجعة أو تعذر تحديث حالته."); return True
        row=result["listing"]
        _send(row["seller_id"],f"✅ تمت الموافقة على حسابك #{_esc(ident)} وأصبح ظاهرًا في متجر الحسابات.")
        _edit(cid,mid,"✅ تمت الموافقة ونشر الحساب.",[[{"text":"⬅ مراجعة الحسابات","callback_data":"market_admin_pending"}]])
        return True
    if data.startswith("market_admin_reject:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; row=_listing(ident)
        if not row or row.get("status")!="pending_review": _edit(cid,mid,"العرض لم يعد قيد المراجعة."); return True
        result=_admin_listing_status(ident,"rejected",uid)
        if not result.get("ok"):
            _edit(cid,mid,"⚠️ العرض لم يعد قيد المراجعة أو تعذر تحديث حالته."); return True
        row=result["listing"]
        _send(row["seller_id"],f"❌ تم رفض عرض الحساب #{_esc(ident)}. يمكنك مراجعة بيانات العرض وإرساله مرة أخرى.")
        _edit(cid,mid,"تم رفض العرض.",[[{"text":"⬅ مراجعة الحسابات","callback_data":"market_admin_pending"}]])
        return True
    if data=="market_admin_payouts":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        _admin_payouts(uid,cid); return True
    if data.startswith("market_admin_payout:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; row=_load(_key("payout:"+ident),{})
        if not row: _edit(cid,mid,"طلب السحب غير موجود."); return True
        payout_details_ok=True
        try: payout_details=_decrypt(row["details_enc"]).get("details","") if row.get("details_enc") else row.get("details","")
        except Exception:
            payout_details_ok=False
            payout_details="تعذر فك تشفير بيانات الاستلام؛ لا تنفذ التحويل."
        body=f"💸 <b>طلب سحب أرباح #{_esc(ident)}</b>\nالبائع: <code>{_esc(row['seller_id'])}</code>\nالمبلغ: <b>{_cash_display(row['amount'],row['currency'])}</b>\nبيانات الاستلام: {_esc(payout_details)}\nالحالة: <b>{_esc(row['status'])}</b>\n\nأكد الصرف فقط بعد تحويل المبلغ فعليًا."
        rows=[]
        if row.get("status")=="pending":
            if payout_details_ok:
                rows.append([{"text":"✅ تم التحويل والصرف","callback_data":"market_admin_payout_paid:"+ident}])
            rows.append([{"text":"↩️ رفض وإرجاع الرصيد","callback_data":"market_admin_payout_reject:"+ident}])
        rows.append([{"text":"⬅ طلبات السحب","callback_data":"market_admin_payouts"}])
        _edit(cid,mid,body,rows); return True
    if data.startswith(("market_admin_payout_paid:","market_admin_payout_reject:")):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; action="paid" if data.startswith("market_admin_payout_paid:") else "rejected"
        result=_decide_payout(ident,action,uid)
        _edit(cid,mid,"✅ تم تحديث حالة طلب السحب." if result.get("ok") else "⚠️ لم يتم التغيير. ربما تمت معالجة الطلب بالفعل أو يوجد خلل في الرصيد.",[[{"text":"⬅ طلبات السحب","callback_data":"market_admin_payouts"}]])
        return True
    if data=="market_admin_settings":
        _admin_settings(uid,cid); return True
    if data=="market_admin_set_commission":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        _set_state(uid,{"step":"market_admin_commission"})
        _edit(cid,mid,"ابعت نسبة العمولة الجديدة من 0 إلى 50%.")
        return True
    if data=="market_admin_toggle_scope":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        settings=_load(_key("settings"),{})
        settings["seller_scope"]="all" if _scope()=="egypt_only" else "egypt_only"
        settings["scope_updated_at"]=_now(); settings["scope_updated_by"]=str(uid)
        _save(_key("settings"),settings)
        _admin_settings(uid,cid); return True
    if data=="market_admin_add_platform":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        _set_state(uid,{"step":"market_admin_platform"})
        _edit(cid,mid,"ابعت اسم المنصة الجديدة بالإنجليزية.")
        return True
    if data=="market_admin_active":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        rows=[]
        for ident in _set_members("listings:active")[:40]:
            row=_listing(ident)
            if row: rows.append([{"text":f"#{ident} | {row.get('platform_name') or row.get('platform')} | {row.get('price')} {row.get('currency')}","callback_data":"market_admin_review:"+ident}])
        rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
        _send(cid,"🛍 الحسابات المعروضة حاليًا:",rows); return True
    if data=="market_admin_sold":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        rows=[]
        for ident in _set_members("listings:sold")[:40]:
            row=_listing(ident)
            if row:
                rows.append([{"text":f"#{ident} | {row.get('platform_name') or row.get('platform')} | طلب #{row.get('order_id') or '—'}","callback_data":"market_admin_sold_listing:"+ident}])
        rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
        _send(cid,"✅ <b>الحسابات المباعة</b>",rows); return True
    if data.startswith("market_admin_sold_listing:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; listing=_listing(ident)
        if not listing: _edit(cid,mid,"العرض غير موجود."); return True
        order=_order(listing.get("order_id")) if listing.get("order_id") else None
        if not order: _edit(cid,mid,"سجل الطلب غير موجود."); return True
        body=f"✅ <b>الحساب المباع #{ident}</b>\nالمنصة: {_esc(listing.get('platform_name') or listing.get('platform'))}\nالسعر: {_cash_display(listing['price'],listing['currency'])}\nالبائع: <code>{_esc(order['seller_id'])}</code>\nالمشتري: <code>{_esc(order['buyer_id'])}</code>\nرقم الطلب: <b>#{_esc(order['id'])}</b>\nحالة الحجز: {order['escrow_status']}"
        _edit(cid,mid,body,[[{"text":"⬅ الحسابات المباعة","callback_data":"market_admin_sold"}]]); return True
    if data=="market_admin_orders":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        rows=[]
        for ident in _set_members("orders:all")[-40:][::-1]:
            row=_order(ident)
            if row: rows.append([{"text":f"طلب #{ident} | {row.get('status')} | {row.get('buyer_amount')} {row.get('buyer_currency')}","callback_data":"market_admin_order:"+ident}])
        rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
        _send(cid,"🧾 <b>طلبات شراء الحسابات</b>",rows); return True
    if data.startswith("market_admin_order:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; row=_order(ident)
        if not row: _edit(cid,mid,"الطلب غير موجود."); return True
        body=(f"🧾 <b>طلب حساب #{ident}</b>\nالعرض: #{_esc(row['listing_id'])}\nالمشتري: <code>{_esc(row['buyer_id'])}</code>\nالبائع: <code>{_esc(row['seller_id'])}</code>\nالمبلغ المحجوز: {_cash_display(row['buyer_amount'],row['buyer_currency'])}\nصافي البائع: {_cash_display(row['seller_net_amount'],row['seller_currency'])}\nالعمولة: {_cash_display(row['commission_amount'],row['seller_currency'])}\nحالة الحجز: {row['escrow_status']}\nينتهي: {time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(row['escrow_until']))} UTC\nتسليم البيانات: {'تم' if row.get('credentials_delivered') else 'لم يتم'}")
        rows=[[{"text":"⬅ طلبات الشراء","callback_data":"market_admin_orders"}]]
        if not row.get("credentials_delivered"):
            rows.insert(0,[{"text":"🔐 إعادة إرسال بيانات الحساب للمشتري","callback_data":"market_admin_retry_delivery:"+ident}])
        if row.get("escrow_status")=="held" and _now()>=int(row.get("escrow_until") or 0):
            rows.insert(0,[{"text":"💰 إعادة محاولة تحرير الأرباح","callback_data":"market_admin_release_due:"+ident}])
        _edit(cid,mid,body,rows); return True
    if data.startswith("market_admin_release_due:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; order=_order(ident)
        if not order or order.get("escrow_status")!="held" or _now()<int(order.get("escrow_until") or 0):
            _edit(cid,mid,"لم تنتهِ فترة الحماية بعد أو تمت تسوية الطلب بالفعل."); return True
        result=_release_or_refund(ident,"release",admin_id=uid,reason="admin_retry_due_release")
        _edit(cid,mid,"✅ تمت التسوية بنجاح." if result.get("ok") else "⚠️ تعذرت التسوية. لم يتم تغيير الرصيد.",[[{"text":"⬅ الطلب","callback_data":"market_admin_order:"+ident}]])
        return True
    if data.startswith("market_admin_retry_delivery:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; order=_order(ident); listing=_listing(order.get("listing_id")) if order else None
        if not order or not listing or str(order.get("buyer_id"))=="" or order.get("escrow_status")=="refunded":
            _edit(cid,mid,"تعذر العثور على الطلب أو العرض، أو أن الطلب مسترد بالفعل."); return True
        try:
            credentials=_decrypt(listing["credentials_enc"])
            lines="\n".join(f"<b>{_esc(k)}</b>: <code>{_esc(v)}</code>" for k,v in credentials.items())
            response=_CTX["tg"]("sendMessage",{"chat_id":str(order["buyer_id"]),"text":f"🔐 <b>بيانات الحساب للطلب #{_esc(ident)}</b>\n{lines}\n\nغيّر كلمة المرور وبيانات الاسترداد فورًا.","parse_mode":"HTML","_skip_localization":True})
            payload=response.json() if response is not None else {}
            if not (response is not None and response.status_code==200 and payload.get("ok")):
                raise RuntimeError("Telegram delivery failed")
            if not _mark_credentials_delivered(ident):
                raise RuntimeError("Order update failed")
            _edit(cid,mid,"✅ تم إرسال بيانات الحساب للمشتري بنجاح.",[[{"text":"⬅ الطلب","callback_data":"market_admin_order:"+ident}]])
        except Exception:
            _edit(cid,mid,"❌ فشل إعادة إرسال البيانات. لم يتغير الحجز المالي.",[[{"text":"⬅ الطلب","callback_data":"market_admin_order:"+ident}]])
        return True
    if data=="market_admin_disputes":
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        rows=[]
        for ident in _set_members("disputes:open")[:40]:
            dispute=_load(_key("dispute:"+ident),{})
            if dispute: rows.append([{"text":f"بلاغ #{ident} | طلب #{dispute.get('order_id')}","callback_data":"market_admin_dispute:"+ident}])
        rows.append([{"text":"⬅ إدارة السوق","callback_data":"market_admin"}])
        _send(cid,"⚠️ <b>النزاعات المفتوحة</b>",rows); return True
    if data.startswith("market_admin_dispute:"):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; dispute=_load(_key("dispute:"+ident),{})
        if not dispute: _edit(cid,mid,"البلاغ غير موجود."); return True
        order=_order(dispute.get("order_id"))
        body=f"⚠️ <b>بلاغ #{ident}</b>\nطلب: #{_esc(dispute.get('order_id'))}\nالمشتري: <code>{_esc(dispute.get('buyer_id'))}</code>\n\n{_esc(dispute.get('reason'))}"
        _edit(cid,mid,body,[[{"text":"✅ رفض البلاغ وتحرير الأرباح","callback_data":"market_admin_resolve_release:"+ident}],
                             [{"text":"↩️ رد المبلغ للمشتري","callback_data":"market_admin_resolve_refund:"+ident}],
                             [{"text":"⬅ النزاعات","callback_data":"market_admin_disputes"}]])
        return True
    if data.startswith(("market_admin_resolve_release:","market_admin_resolve_refund:")):
        if not _admin(uid): _edit(cid,mid,"غير مصرح."); return True
        ident=data.split(":",1)[1]; dispute=_load(_key("dispute:"+ident),{})
        if not dispute or dispute.get("status")!="open": _edit(cid,mid,"البلاغ تمت معالجته بالفعل."); return True
        action="release" if data.startswith("market_admin_resolve_release:") else "refund"
        order_id=str(dispute["order_id"])
        if action=="release":
            order=_order(order_id)
            if order and _now()<int(order.get("escrow_until") or 0):
                # Keep the original protection deadline; the scheduler will release later.
                order["escrow_status"]="held"; order["dispute_id"]=None
                _save(_key("order:"+order_id),order)
                result={"ok":True,"resumed":True}
            else:
                result=_release_or_refund(order_id,"release",admin_id=uid,reason="admin_resolved_no_refund")
        else:
            result=_release_or_refund(order_id,"refund",admin_id=uid,reason="admin_refund")
        if result.get("ok"):
            dispute["status"]="resolved_release" if action=="release" else "resolved_refund"
            dispute["admin_id"]=str(uid); dispute["resolved_at"]=_now()
            _save(_key("dispute:"+ident),dispute); _redis().srem(_key("disputes:open"),ident); _redis().srem(_key("orders:disputed"),order_id)
            _edit(cid,mid,"✅ تمت معالجة البلاغ.",[[{"text":"⬅ النزاعات","callback_data":"market_admin_disputes"}]])
            _notify("تم اتخاذ قرار في نزاع سوق الحسابات",f"البلاغ: #{_esc(ident)}\nالطلب: #{_esc(order_id)}\nالقرار: {action}","market_admin")
        else:
            _edit(cid,mid,"⚠️ تعذر تنفيذ القرار المالي. لم يتم تحرير أو رد أي مبلغ.")
        return True
    return True

def handle_text_edits(uid,cid,text,message_id=None):
    state=_state(uid)
    step=state.get("step")
    if step=="market_edit_price":
        try: price=_money(str(text).replace(",",""))
        except Exception as exc: _send(cid,str(exc)); return True
        row=_listing(state.get("listing_id"))
        if not row or str(row.get("seller_id"))!=str(uid) or row.get("status") not in ("active","pending_review","rejected"):
            _clear_state(uid); _send(cid,"لا يمكن تعديل هذا العرض."); return True
        result=_owner_update_listing(uid,row["id"],{"price":_f2(price)})
        _clear_state(uid)
        _send(cid,"تم تحديث السعر وإعادة العرض للمراجعة." if result.get("ok") else "تعذر تعديل العرض لأنه لم يعد متاحًا.")
        return True
    if step=="market_edit_description":
        value=str(text).strip()
        if len(value)<10 or len(value)>1000: _send(cid,"الوصف يجب أن يكون من 10 إلى 1000 حرف."); return True
        row=_listing(state.get("listing_id"))
        if not row or str(row.get("seller_id"))!=str(uid) or row.get("status") not in ("active","pending_review","rejected"):
            _clear_state(uid); _send(cid,"لا يمكن تعديل هذا العرض."); return True
        result=_owner_update_listing(uid,row["id"],{"description":value})
        _clear_state(uid)
        _send(cid,"تم تحديث الوصف وإعادة العرض للمراجعة." if result.get("ok") else "تعذر تعديل العرض لأنه لم يعد متاحًا.")
        return True
    return False

def register_routes(app):
    @app.route("/account-market-escrow-release", methods=["GET"])
    def account_market_escrow_release():
        secret=str(os.environ.get("CRON_SECRET") or "").strip()
        auth=str(_CTX.get("request_authorization", lambda:"")() or "")
        if not secret:
            from flask import jsonify
            return jsonify({"ok":False,"error":"CRON_SECRET_not_configured"}),503
        if auth != "Bearer "+secret:
            from flask import jsonify
            return jsonify({"ok":False,"error":"unauthorized"}),401
        try:
            released=release_due()
            from flask import jsonify
            return jsonify({"ok":True,"released":released,"count":len(released)})
        except Exception as exc:
            print("[ACCOUNT_MARKET_ESCROW_CRON] "+type(exc).__name__,flush=True)
            from flask import jsonify
            return jsonify({"ok":False,"error":"settlement_failed"}),503
