import os,json,requests,html,time
from flask import Flask,request,jsonify
app=Flask(__name__)
BOT=os.environ.get("BOT_TOKEN","");AID=os.environ.get("ADMIN_ID","");UURL=os.environ.get("UPSTASH_REDIS_REST_URL","");UTOK=os.environ.get("UPSTASH_REDIS_REST_TOKEN","")
API="https://api."+"tele"+"gram"+".org/bot"+BOT+"/";SUP="@hamedanany";VOD="01001399284";ETS="01116335907"
MEM={};RATE={};DOWN=False
try:
 from upstash_redis import Redis
 redis=Redis(url=UURL,token=UTOK) if UURL and UTOK else None
except: redis=None
def is_admin(u): return str(AID)!="" and str(u)==str(AID)
def db_get(k,d=None):
 global DOWN
 if DOWN or not redis: return MEM.get(k,d)
 try:
  v=redis.get(k)
  if v is None: return d
  if isinstance(v,bytes): v=v.decode()
  if isinstance(v,str):
   try: return json.loads(v)
   except: return v
  return v
 except: DOWN=True;return MEM.get(k,d)
def db_set(k,v):
 global DOWN;MEM[k]=v
 if DOWN or not redis: return
 try: redis.set(k,json.dumps(v,ensure_ascii=False))
 except: DOWN=True
def esc(s): return html.escape(str(s),quote=False) if s is not None else ""
def rate(u):
 n=time.time()
 if n-RATE.get(str(u),0)<0.7: return False
 RATE[str(u)]=n;return True
def amt(x):
 try:
  v=float(x);return v if v>0 else None
 except: return None
def clean(s):
 if not isinstance(s,str): return s
 s=s.strip();e="ent"+"ity-"
 if e in s:
  try:
   a=s.split(e,1)[1]
   for sep in ["]","¦","】",")"," ","[","<"]:
    if sep in a: a=a.split(sep)[0]
   if a: return a.strip()
  except: pass
 return s
# --- MODS ---
PERMS={"orders":"📦 الطلبات","topups":"💰 الشحن","services":"🛠 الخدمات","cats":"📂 المنصات","users":"👥 البحث والمستخدمين"}
def get_mods():
 v=db_get("topreach:mods",[]); out=[]
 for x in v if isinstance(v,list) else []:
  if isinstance(x,dict) and "id" in x: out.append({"id":str(x["id"]),"perms":x.get("perms",[]),"name":x.get("name","")})
  elif isinstance(x,(str,int)): out.append({"id":str(x),"perms":["orders","topups","users"],"name":""})
 return out
def save_mods(v): db_set("topreach:mods",v)
def get_mod(uid):
 for m in get_mods():
  if str(m["id"])==str(uid): return m
 return None
def is_mod(u): return get_mod(u) is not None
def is_staff(u): return is_admin(u) or is_mod(u)
def can(u,p): return is_admin(u) or (is_mod(u) and p in get_mod(u).get("perms",[]))
def wipe_all():
 for k in ["topreach:services","topreach:orders","topreach:topups","topreach:all_orders","topreach:all_topups","topreach:deleted","topreach:hidden","topreach:custom","topreach:hidden_subs","topreach:counter"]:
  db_set(k,[] if "counter" not in k else 0)
 db_set("topreach:counter",0)

PLAT_EMOJI={"Insta"+"gram":"📸","Tik"+"Tok":"🎶","Face"+"book":"📘","You"+"Tube":"▶️","Tele"+"gram":"✈️","Twit"+"ter":"🐦","Snap"+"chat":"👻","Kwai":"🎬"}
def get_services():
 v=db_get("topreach:services",[]); out=[]
 for s in v if isinstance(v,list) else []:
  if not isinstance(s,dict): continue
  s=dict(s); s["platform"]=clean(s.get("platform","")); s["sub"]=clean(s.get("sub","") or "عام"); s["name"]=clean(s.get("name",""))
  out.append(s)
 return out
def save_services(v): db_set("topreach:services",v)
def get_hidden(): return db_get("topreach:hidden",[]) or []
def save_hidden(v): db_set("topreach:hidden",v)
def get_custom(): return db_get("topreach:custom",[]) or []
def save_custom(v): db_set("topreach:custom",v)
def get_deleted(): return db_get("topreach:deleted",[]) or []
def save_deleted(v): db_set("topreach:deleted",v)
def get_hidden_subs(): return db_get("topreach:hidden_subs",[]) or []
def save_hidden_subs(v): db_set("topreach:hidden_subs",v)
def is_sub_hidden(pl,sub): return f"{pl}|{sub}" in get_hidden_subs()
def toggle_sub(pl,sub):
 l=get_hidden_subs();k=f"{pl}|{sub}"
 if k in l: l.remove(k)
 else: l.append(k)
 save_hidden_subs(l);return k in l
def get_all_plats():
 base=list(PLAT_EMOJI.keys()); cust=[clean(x.get("name","")) for x in get_custom() if x.get("name")]
 dels=get_deleted(); hid=get_hidden()
 out=[]
 for p in base+cust:
  if p and p not in dels and p not in out: out.append(p)
 return out
def find_plat(txt):
 t=clean(txt).lower().replace(" ","").replace("_","")
 mp={"insta"+"gram":"Insta"+"gram","tik"+"tok":"Tik"+"Tok","تيكتوك":"Tik"+"Tok","facebook":"Face"+"book","فيسبوك":"Face"+"book","you"+"tube":"You"+"Tube","يوتيوب":"You"+"Tube","tele"+"gram":"Tele"+"gram","تليجرام":"Tele"+"gram","twitter":"Twit"+"ter","تويتر":"Twit"+"ter","snapchat":"Snap"+"chat","سناب":"Snap"+"chat","kwai":"Kwai","كواي":"Kwai"}
 if t in mp: return mp[t]
 for p in get_all_plats():
  if p.lower().replace(" ","")==t: return p
 return None
def get_subs(pl):
 s=sorted(set(x["sub"] for x in get_services() if x["platform"]==pl))
 return s if s else ["عام"]
def get_user(uid):
 u=db_get(f"topreach:user:{uid}",None)
 if not u: u={"id":str(uid),"balance":0,"earnings":0,"held":0,"orders":[],"topups":[]}
 return u
def save_user(u): db_set(f"topreach:user:{u['id']}",u)
def get_state(uid): return db_get(f"topreach:state:{uid}",None)
def save_state(uid,s): db_set(f"topreach:state:{uid}",s)
def clear_state(uid): db_set(f"topreach:state:{uid}",None)
def get_list(k): return db_get(k,[]) or []
def save_list(k,v): db_set(k,v)
def next_no():
 n=db_get("topreach:counter",0) or 0
 try: n=int(n)
 except: n=0
 n+=1;db_set("topreach:counter",n);return n
def ensure_numbers():
 for k in ["topreach:all_orders","topreach:all_topups"]:
  lst=get_list(k); ch=False
  for o in lst:
   if not o.get("no"):
    o["no"]=next_no();ch=True
  if ch: save_list(k,lst)
def save_all_order(o):
 lst=get_list("topreach:all_orders"); lst.append(o); save_list("topreach:all_orders",lst)
def save_all_topup(o):
 lst=get_list("topreach:all_topups"); lst.append(o); save_list("topreach:all_topups",lst)
def update_all_order(no,fn):
 lst=get_list("topreach:all_orders")
 for o in lst:
  if str(o.get("no"))==str(no): fn(o)
 save_list("topreach:all_orders",lst)
def update_all_topup(no,fn):
 lst=get_list("topreach:all_topups")
 for o in lst:
  if str(o.get("no"))==str(no): fn(o)
 save_list("topreach:all_topups",lst)
def fmt_order(o):
 return f"🧾 طلب #{o.get('no','?')}\n👤 ID: {o.get('user_id')}\n📦 {o.get('service_name')} | {o.get('platform')} / {o.get('sub')}\n🔢 كمية: {o.get('qty')}\n💰 {o.get('price')} ج\n🔗 {o.get('link')}\n📌 {o.get('status')}"
def fmt_topup(o):
 return f"🧾 شحن #{o.get('no','?')}\n👤 ID: {o.get('user_id')}\n💰 {o.get('amount')} ج | {o.get('method')}\n🔢 كود: {o.get('code')}\n📌 {o.get('status')}"
def tg(m,cid,txt,kb=None,parse="HTML"):
 try:
  d={"chat_id":cid,"text":txt,"parse_mode":parse}
  if kb:
   d["reply_markup"]=kb if isinstance(kb,dict) and "inline_keyboard" in kb else {"inline_keyboard":kb}
  requests.post(API+"sendMessage",json=d,timeout=10)
 except: pass
def edit(m,cid,mid,txt,kb=None):
 try:
  d={"chat_id":cid,"message_id":mid,"text":txt,"parse_mode":"HTML"}
  if kb is not None: d["reply_markup"]=kb if isinstance(kb,dict) and "inline_keyboard" in kb else {"inline_keyboard":kb}
  requests.post(API+"editMessageText",json=d,timeout=10)
 except: pass
BOTTOM={"inline_keyboard":[[{"text":"🛒 المتجر","callback_data":"shop"},{"text":"💰 رصيدي","callback_data":"balance"}],[{"text":"📦 طلباتي","callback_data":"orders"},{"text":"👤 حسابي","callback_data":"account"}],[{"text":"💳 شحن","callback_data":"topup"},{"text":"🛠 بيع حساب","callback_data":"sell"}],[{"text":"🆘 الدعم","callback_data":"support"}]]}
def service_card(s):
 st="✅ متاح" if s.get("status","متاح")=="متاح" else "⏸ متوقف"
 hid=" 🙈 مخفي" if s.get("hidden") else ""
 return f"📦 <b>{esc(s['name'])}</b>{hid}\n🏷 {esc(s['platform'])} / {esc(s['sub'])}\n💰 السعر: {s.get('price')} ج\n📊 الحالة: {st}\n📦 المخزون: {s.get('stock','غير محدود')}\n📝 {esc(s.get('desc',''))}\n⚠️ {esc(s.get('warning','تأكد من البيانات قبل الطلب'))}"
def plats_kb():
 rows=[];cur=[]
 for p in get_all_plats():
  if p in get_hidden(): continue
  cnt=len([x for x in get_services() if x["platform"]==p and not x.get("hidden") and not is_sub_hidden(p,x.get("sub",""))])
  em=PLAT_EMOJI.get(p,"📂")
  cur.append({"text":f"{em} {p} ({cnt})","callback_data":f"plat:{p}"})
  if len(cur)==3: rows.append(cur);cur=[]
 if cur: rows.append(cur)
 rows.append([{"text":"⬅ رجوع","callback_data":"back"}]);return rows

def admin_panel(cid):
 if is_admin(cid):
  kb=[[{"text":"🛠 المنتجات","callback_data":"admin_products"},{"text":"📂 المنصات","callback_data":"admin_cats"}],[{"text":"📦 الطلبات المعلقة","callback_data":"admin_orders"},{"text":"💰 الشحن المعلق","callback_data":"admin_topup"}],[{"text":"🔍 بحث برقم الطلب","callback_data":"admin_search_order"},{"text":"🔍 بحث بـ ID","callback_data":"admin_search"}],[{"text":"👥 المستخدمين","callback_data":"admin_users"},{"text":"👥 المشرفين","callback_data":"admin_mods"}],[{"text":"🧹 تنظيف","callback_data":"admin_cleanup"},{"text":"🗑 مسح الكل","callback_data":"admin_wipe"}]]
  return ("👑 <b>لوحة الأدمن</b>\nاختر:",kb)
 if is_mod(cid):
  m=get_mod(cid); perms=m.get("perms",[]); kb=[]
  row=[]
  if "services" in perms: row.append({"text":"🛠 المنتجات","callback_data":"admin_products"})
  if "cats" in perms: row.append({"text":"📂 المنصات","callback_data":"admin_cats"})
  if row: kb.append(row);row=[]
  if "orders" in perms: row.append({"text":"📦 الطلبات المعلقة","callback_data":"admin_orders"})
  if "topups" in perms: row.append({"text":"💰 الشحن المعلق","callback_data":"admin_topup"})
  if row: kb.append(row);row=[]
  if "users" in perms:
   kb.append([{"text":"🔍 بحث برقم الطلب","callback_data":"admin_search_order"},{"text":"🔍 بحث بـ ID","callback_data":"admin_search"}])
   kb.append([{"text":"👥 المستخدمين","callback_data":"admin_users"}])
  if not kb: return ("❌ معندكش صلاحيات",[[{"text":"⬅ رجوع","callback_data":"back"}]])
  return (f"🛡 <b>لوحة المشرف</b>\nصلاحياتك: {', '.join([PERMS.get(p,p) for p in perms])}",kb)
 return (None,None)
def mods_kb():
 kb=[]
 for m in get_mods():
  kb.append([{"text":f"👤 {m['id']} | {', '.join([PERMS.get(p,p) for p in m.get('perms',[])]) or 'بدون صلاحيات'}","callback_data":f"mod_view:{m['id']}"}])
 kb.append([{"text":"➕ إضافة مشرف","callback_data":"mod_add"}])
 kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin"}])
 return kb
def perms_kb(perms,cb_prefix):
 kb=[]
 for k,label in PERMS.items():
  mark="✅" if k in perms else "⬜"
  kb.append([{"text":f"{mark} {label}","callback_data":f"{cb_prefix}:{k}"}])
 return kb
def handle_cb(uid,cid,mid,data):
 if data=="back": tg(None,cid,"🏠 القائمة الرئيسية",BOTTOM);return
 if data=="shop": edit(None,cid,mid,"🛒 <b>المتجر</b>\nاختر منصة:",plats_kb());return
 if data=="balance":
  u=get_user(uid); edit(None,cid,mid,f"💰 <b>رصيدي</b>\n💳 شحن متاح: {u.get('balance',0)} ج\n💵 أرباح: {u.get('earnings',0)} ج\n🔒 محجوز: {u.get('held',0)} ج\n✅ متاح للشراء: {u.get('balance',0)+u.get('earnings',0)} ج\n💸 متاح للسحب: {u.get('earnings',0)} ج",[[{"text":"💳 شحن","callback_data":"topup"},{"text":"⬅ رجوع","callback_data":"back"}]]);return
 if data=="account":
  u=get_user(uid); edit(None,cid,mid,f"👤 <b>حسابي</b>\n🆔 {uid}\n💰 الرصيد: {u.get('balance',0)+u.get('earnings',0)} ج",[[{"text":"⬅ رجوع","callback_data":"back"}]]);return
 if data=="orders":
  u=get_user(uid); os_=u.get("orders",[])
  if not os_: edit(None,cid,mid,"📦 مفيش طلبات لسه",[[{"text":"⬅ رجوع","callback_data":"back"}]]);return
  txt="📦 <b>طلباتي</b>\n\n"+"\n\n".join([fmt_order(o) for o in os_[-10:]])
  edit(None,cid,mid,txt,[[{"text":"⬅ رجوع","callback_data":"back"}]]);return
 if data=="topup":
  edit(None,cid,mid,f"💳 <b>شحن الرصيد</b>\nاختر طريقة:\n📱 فودافون كاش: {VOD}\n📱 اتصالات كاش: {ETS}\nابعت كود التحويل من الرسالة",[[{"text":"📱 فودافون كاش","callback_data":"topup_choice:vod"},{"text":"📱 اتصالات كاش","callback_data":"topup_choice:ets"}],[{"text":"⬅ رجوع","callback_data":"back"}]]);return
 if data.startswith("topup_choice:"):
  m="Vodafone Cash" if data.split(":")[1]=="vod" else "Etisalat Cash"
  save_state(uid,{"step":"topup_amount","method":m}); edit(None,cid,mid,f"💳 شحن عبر {m}\nابعت المبلغ (رقم بس):",[[{"text":"❌ إلغاء","callback_data":"back"}]]);return
 if data=="support": edit(None,cid,mid,f"🆘 <b>الدعم</b>\nكلم: {SUP}",[[{"text":"⬅ رجوع","callback_data":"back"}]]);return
 if data=="sell": save_state(uid,{"step":"sell_1"}); edit(None,cid,mid,"🛠 <b>بيع حساب</b>\n1/6 ابعت اسم المنصة بالإنجليزي (مثال: TikTok):",[[{"text":"❌ إلغاء","callback_data":"back"}]]);return
 if data.startswith("plat:"):
  pl=data[5:]; subs=[s for s in get_subs(pl) if not is_sub_hidden(pl,s)]
  if not subs: edit(None,cid,mid,"❌ مفيش أقسام متاحة",[[{"text":"⬅ المتجر","callback_data":"shop"}]]);return
  kb=[[ {"text":f"📂 {s}","callback_data":f"sub:{pl}|{s}"}] for s in subs]
  kb.append([{"text":"⬅ المتجر","callback_data":"shop"}]); edit(None,cid,mid,f"📂 <b>{esc(pl)}</b>\nاختر قسم:",kb);return
 if data.startswith("sub:"):
  pl,sub=data[4:].split("|",1)
  if is_sub_hidden(pl,sub): edit(None,cid,mid,"❌ القسم مخفي",[[{"text":"⬅ رجوع","callback_data":f"plat:{pl}"}]]);return
  servs=[x for x in get_services() if x["platform"]==pl and x["sub"]==sub and not x.get("hidden")]
  if not servs: edit(None,cid,mid,"❌ مفيش خدمات",[[{"text":"⬅ رجوع","callback_data":f"plat:{pl}"}]]);return
  kb=[[ {"text":f"{x['name']} - {x['price']} ج","callback_data":f"serv:{x['id']}"}] for x in servs]
  kb.append([{"text":"⬅ رجوع","callback_data":f"plat:{pl}"}]); edit(None,cid,mid,f"📂 {esc(pl)} / {esc(sub)}",kb);return
 if data.startswith("serv:"):
  sid=data[5:]; s=next((x for x in get_services() if str(x.get("id"))==sid),None)
  if not s or s.get("hidden"): edit(None,cid,mid,"❌ الخدمة مش موجودة",[[{"text":"⬅ المتجر","callback_data":"shop"}]]);return
  edit(None,cid,mid,service_card(s),[[{"text":"🛒 شراء","callback_data":f"buy:{sid}"},{"text":"⬅ رجوع","callback_data":f"sub:{s['platform']}|{s['sub']}"}]]);return
 if data.startswith("buy:"):
  sid=data[4:]; s=next((x for x in get_services() if str(x.get("id"))==sid),None)
  if not s: return
  save_state(uid,{"step":"buy_qty","service_id":sid}); edit(None,cid,mid,f"🛒 شراء: {esc(s['name'])}\n💰 السعر: {s['price']} ج\nابعت الكمية (رقم):",[[{"text":"❌ إلغاء","callback_data":f"serv:{sid}"}]]);return
 if data=="confirm_order":
  st=get_state(uid)
  if not st or st.get("step")!="confirm": return
  s=next((x for x in get_services() if str(x.get("id"))==str(st["service_id"])),None)
  if not s: return
  u=get_user(uid); total=float(st["price"])*int(st["qty"]); avail=float(u.get("balance",0))+float(u.get("earnings",0))
  if avail<total: edit(None,cid,mid,"❌ رصيدك مش كافي، اشحن الأول",[[{"text":"💳 شحن","callback_data":"topup"}]]);return
  # deduct topup first then earnings
  rem=total; bu=float(u.get("balance",0)); ea=float(u.get("earnings",0))
  use_b=min(bu,rem); bu-=use_b; rem-=use_b; ea-=rem; u["balance"]=bu; u["earnings"]=ea; u["held"]=float(u.get("held",0))+total
  no=next_no(); o={"no":no,"user_id":str(uid),"service_id":str(s["id"]),"service_name":s["name"],"platform":s["platform"],"sub":s["sub"],"qty":st["qty"],"price":total,"link":st["link"],"status":"قيد المراجعة"}
  u["orders"].append(o); save_user(u); save_all_order(o); clear_state(uid)
  edit(None,cid,mid,f"✅ تم استلام طلبك #{no}\nبدأنا الشغل عليه وهياخد لحد 24 ساعة",[[{"text":"📦 طلباتي","callback_data":"orders"}]])
  for adm in [AID]+[m["id"] for m in get_mods() if "orders" in m.get("perms",[])]:
   if adm: tg(None,adm,f"🆕 طلب جديد\n{fmt_order(o)}",[[{"text":"✅ قبول","callback_data":f"ao_ok:{no}"},{"text":"❌ رفض","callback_data":f"ao_no:{no}"}]])
  return
 if data=="cancel_order": clear_state(uid); edit(None,cid,mid,"❌ تم إلغاء الطلب",[[{"text":"⬅ المتجر","callback_data":"shop"}]]);return

 # --- ADMIN / MODS ---
 if data=="admin":
  txt,kb=admin_panel(uid)
  if not txt: edit(None,cid,mid,"❌ معندكش صلاحية",[[{"text":"⬅ رجوع","callback_data":"back"}]]);return
  edit(None,cid,mid,txt,kb);return
 if data=="admin_mods":
  if not is_admin(uid): edit(None,cid,mid,"❌ الأدمن بس",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  edit(None,cid,mid,"👥 <b>المشرفين</b>\nاختار مشرف للتعديل أو ضيف جديد:",mods_kb());return
 if data=="mod_add":
  if not is_admin(uid): return
  save_state(uid,{"step":"add_mod_id"}); edit(None,cid,mid,"➕ <b>إضافة مشرف</b>\nابعت ID المشرف (رقم):",[[{"text":"❌ إلغاء","callback_data":"admin_mods"}]]);return
 if data.startswith("mod_view:"):
  if not is_admin(uid): return
  mid_=data[9:]; m=get_mod(mid_)
  if not m: edit(None,cid,mid,"❌ مش موجود",[[{"text":"⬅ المشرفين","callback_data":"admin_mods"}]]);return
  kb=perms_kb(m.get("perms",[]),f"mod_toggle:{mid_}")
  kb.append([{"text":"✅ حفظ","callback_data":f"mod_save:{mid_}"}])
  kb.append([{"text":"🗑 حذف المشرف","callback_data":f"mod_del:{mid_}"}])
  kb.append([{"text":"⬅ المشرفين","callback_data":"admin_mods"}])
  edit(None,cid,mid,f"👤 مشرف: {mid_}\nعدل صلاحياته ودوس حفظ:",kb);return
 if data.startswith("mod_toggle:"):
  if not is_admin(uid): return
  parts=data.split(":"); mid_=parts[1]; perm=parts[2]
  st=get_state(uid)
  if not st or st.get("mod_id")!=mid_: 
   m=get_mod(mid_); st={"step":"edit_mod","mod_id":mid_,"perms":list(m.get("perms",[])) if m else []}; save_state(uid,st)
  perms=st.get("perms",[])
  if perm in perms: perms.remove(perm)
  else: perms.append(perm)
  st["perms"]=perms; save_state(uid,st)
  kb=perms_kb(perms,f"mod_toggle:{mid_}")
  kb.append([{"text":"✅ حفظ","callback_data":f"mod_save:{mid_}"}])
  kb.append([{"text":"⬅ المشرفين","callback_data":"admin_mods"}])
  edit(None,cid,mid,f"👤 مشرف: {mid_}\nعدل صلاحياته:",kb);return
 if data.startswith("mod_save:"):
  if not is_admin(uid): return
  mid_=data[9:]; st=get_state(uid); perms=st.get("perms",[]) if st and st.get("mod_id")==mid_ else (get_mod(mid_).get("perms",[]) if get_mod(mid_) else [])
  mods=get_mods(); found=False
  for m in mods:
   if m["id"]==mid_: m["perms"]=perms; found=True
  if not found: mods.append({"id":mid_,"perms":perms,"name":""})
  save_mods(mods); clear_state(uid); edit(None,cid,mid,f"✅ تم حفظ صلاحيات {mid_}",mods_kb());return
 if data.startswith("mod_del:"):
  if not is_admin(uid): return
  mid_=data[8:]; save_mods([m for m in get_mods() if m["id"]!=mid_]); edit(None,cid,mid,"✅ تم حذف المشرف",mods_kb());return
 if data.startswith("mod_toggle_new:"):
  if not is_admin(uid): return
  perm=data.split(":")[1]; st=get_state(uid)
  if not st or st.get("step")!="add_mod_perms": return
  perms=st.get("perms",[])
  if perm in perms: perms.remove(perm)
  else: perms.append(perm)
  st["perms"]=perms; save_state(uid,st)
  kb=perms_kb(perms,"mod_toggle_new"); kb.append([{"text":"✅ حفظ المشرف","callback_data":"mod_save_new"}]); kb.append([{"text":"⬅ المشرفين","callback_data":"admin_mods"}])
  edit(None,cid,mid,f"➕ مشرف جديد: {st.get('mod_id')}\nاختار صلاحياته:",kb);return
 if data=="mod_save_new":
  if not is_admin(uid): return
  st=get_state(uid)
  if not st or st.get("step")!="add_mod_perms": return
  mods=get_mods()
  if not any(m["id"]==str(st["mod_id"]) for m in mods): mods.append({"id":str(st["mod_id"]),"perms":st.get("perms",[]),"name":""})
  else:
   for m in mods:
    if m["id"]==str(st["mod_id"]): m["perms"]=st.get("perms",[])
  save_mods(mods); clear_state(uid); edit(None,cid,mid,"✅ تم إضافة المشرف",mods_kb());return
 # --- ADMIN PANEL ACTIONS ---
 if data=="admin_products":
  if not can(uid,"services"): edit(None,cid,mid,"❌ معندكش صلاحية",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  pls=get_all_plats(); kb=[[ {"text":f"{PLAT_EMOJI.get(p,'📂')} {p}","callback_data":f"mplat:{p}"}] for p in pls]
  kb.append([{"text":"➕ إضافة خدمة","callback_data":"admin_add"}]); kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin"}])
  edit(None,cid,mid,"🛠 <b>المنتجات</b>\nاختر منصة:",kb);return
 if data.startswith("mplat:"):
  if not can(uid,"services"): return
  pl=data[6:]; servs=[x for x in get_services() if x["platform"]==pl]; subs=get_subs(pl); kb=[]
  for sub in subs:
   hid=is_sub_hidden(pl,sub); kb.append([{"text":f"📂 {sub} {'🙈 مخفي' if hid else '👁 ظاهر'}","callback_data":f"sub_toggle:{pl}|{sub}"}])
  for s in servs:
   kb.append([{"text":f"{s['name']} - {s['price']} ج {'🙈' if s.get('hidden') else ''}","callback_data":f"mserv:{s['id']}"}])
  kb.append([{"text":"⬅ المنتجات","callback_data":"admin_products"}]); edit(None,cid,mid,f"🛠 {esc(pl)}\nالأقسام فوق - دوس عليها للإخفاء/الإظهار:",kb);return
 if data.startswith("sub_toggle:"):
  if not can(uid,"services"): return
  pl,sub=data[11:].split("|",1); hid=toggle_sub(pl,sub)
  edit(None,cid,mid,f"{'🙈 تم إخفاء' if hid else '👁 تم إظهار'} القسم {esc(sub)}",[[{"text":"⬅ رجوع","callback_data":f"mplat:{pl}"}]]);return
 if data.startswith("mserv:"):
  if not can(uid,"services"): return
  sid=data[6:]; s=next((x for x in get_services() if str(x.get("id"))==sid),None)
  if not s: return
  kb=[[{"text":"🙈 إخفاء" if not s.get("hidden") else "👁 إظهار","callback_data":f"svc_toggle:{sid}"},{"text":"✏️ تعديل السعر","callback_data":f"medit_price:{sid}"}],[{"text":"✏️ تعديل الوصف","callback_data":f"medit_desc:{sid}"},{"text":"🗑 حذف","callback_data":f"mdel:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"mplat:{s['platform']}"}]]
  edit(None,cid,mid,service_card(s),kb);return
 if data.startswith("svc_toggle:"):
  if not can(uid,"services"): return
  sid=data[11:]; servs=get_services()
  for s in servs:
   if str(s.get("id"))==sid: s["hidden"]=not s.get("hidden",False)
  save_services(servs); s=next((x for x in servs if str(x.get("id"))==sid),None)
  edit(None,cid,mid,service_card(s) if s else "تم",[[{"text":"⬅ رجوع","callback_data":f"mplat:{s['platform']}"}]] if s else [[{"text":"⬅ رجوع","callback_data":"admin_products"}]]);return
 if data.startswith("mdel:"):
  if not can(uid,"services"): return
  sid=data[5:]; save_services([x for x in get_services() if str(x.get("id"))!=sid]); edit(None,cid,mid,"✅ تم الحذف",[[{"text":"⬅ المنتجات","callback_data":"admin_products"}]]);return
 if data.startswith("medit_price:"):
  if not can(uid,"services"): return
  save_state(uid,{"step":"edit_price","service_id":data[12:]}); edit(None,cid,mid,"ابعت السعر الجديد:",[[{"text":"❌ إلغاء","callback_data":"admin_products"}]]);return
 if data.startswith("medit_desc:"):
  if not can(uid,"services"): return
  save_state(uid,{"step":"edit_desc","service_id":data[11:]}); edit(None,cid,mid,"ابعت الوصف الجديد:",[[{"text":"❌ إلغاء","callback_data":"admin_products"}]]);return
 if data=="admin_add":
  if not can(uid,"services"): return
  save_state(uid,{"step":"add_plat"}); edit(None,cid,mid,"➕ إضافة خدمة\nابعت اسم المنصة:",[[{"text":"❌ إلغاء","callback_data":"admin_products"}]]);return
 if data=="admin_cats":
  if not can(uid,"cats"): edit(None,cid,mid,"❌ معندكش صلاحية",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  kb=[]
  for p in get_all_plats():
   kb.append([{"text":f"{PLAT_EMOJI.get(p,'📂')} {p} {'🙈 مخفي' if p in get_hidden() else ''}","callback_data":f"cat_view:{p}"}])
  kb.append([{"text":"➕ إضافة منصة","callback_data":"cat_add"}]); kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin"}])
  edit(None,cid,mid,"📂 <b>المنصات</b>:",kb);return
 if data.startswith("cat_view:"):
  if not can(uid,"cats"): return
  pl=data[9:]; kb=[[{"text":"🙈 إخفاء" if pl not in get_hidden() else "👁 إظهار","callback_data":f"cat_hide:{pl}"},{"text":"🗑 حذف","callback_data":f"cat_del:{pl}"}],[{"text":"⬅ المنصات","callback_data":"admin_cats"}]]
  edit(None,cid,mid,f"📂 {esc(pl)}",kb);return
 if data.startswith("cat_hide:"):
  if not can(uid,"cats"): return
  pl=data[9:]; h=get_hidden()
  if pl in h: h.remove(pl)
  else: h.append(pl)
  save_hidden(h); edit(None,cid,mid,"✅ تم",[[{"text":"⬅ المنصات","callback_data":"admin_cats"}]]);return
 if data.startswith("cat_del:"):
  if not can(uid,"cats"): return
  pl=data[8:]; save_deleted(get_deleted()+[pl]); edit(None,cid,mid,"✅ تم حذف المنصة",[[{"text":"⬅ المنصات","callback_data":"admin_cats"}]]);return
 if data=="cat_add":
  if not can(uid,"cats"): return
  save_state(uid,{"step":"add_cat"}); edit(None,cid,mid,"ابعت اسم المنصة الجديدة:",[[{"text":"❌ إلغاء","callback_data":"admin_cats"}]]);return
 if data=="admin_orders":
  if not can(uid,"orders"): edit(None,cid,mid,"❌ معندكش صلاحية",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  pend=[o for o in get_list("topreach:all_orders") if o.get("status")=="قيد المراجعة"]
  if not pend: edit(None,cid,mid,"✅ مفيش طلبات معلقة",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  txt="📦 <b>طلبات معلقة</b>\n\n"+"\n\n".join([fmt_order(o) for o in pend[-5:]])
  kb=[]
  for o in pend[-5:]: kb.append([{"text":f"✅ #{o.get('no')} قبول","callback_data":f"ao_ok:{o.get('no')}"},{"text":f"❌ #{o.get('no')} رفض","callback_data":f"ao_no:{o.get('no')}"}])
  kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]); edit(None,cid,mid,txt,kb);return
 if data.startswith("ao_ok:"):
  if not can(uid,"orders"): return
  no=data[6:]
  def _ok(o):
   o["status"]="تم القبول"
   u=get_user(o.get("user_id")); u["held"]=max(0,float(u.get("held",0))-float(o.get("price",0)))
   for oo in u.get("orders",[]):
    if str(oo.get("no"))==str(no): oo["status"]="تم القبول"
   save_user(u); tg(None,o.get("user_id"),f"✅ تم قبول طلبك #{no}\nبدأنا الشغل عليه وهياخد لحد 24 ساعة")
  update_all_order(no,_ok); edit(None,cid,mid,f"✅ تم قبول طلب #{no}",[[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]);return
 if data.startswith("ao_no:"):
  if not can(uid,"orders"): return
  no=data[6:]
  def _no(o):
   o["status"]="مرفوض"
   u=get_user(o.get("user_id")); tot=float(o.get("price",0)); u["held"]=max(0,float(u.get("held",0))-tot); u["balance"]=float(u.get("balance",0))+tot
   for oo in u.get("orders",[]):
    if str(oo.get("no"))==str(no): oo["status"]="مرفوض"
   save_user(u); tg(None,o.get("user_id"),f"❌ تم رفض طلبك #{no} وتم رجوع {tot} ج لرصيدك")
  update_all_order(no,_no); edit(None,cid,mid,f"❌ تم رفض طلب #{no}",[[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]);return
 if data=="admin_topup":
  if not can(uid,"topups"): edit(None,cid,mid,"❌ معندكش صلاحية",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  pend=[o for o in get_list("topreach:all_topups") if o.get("status")=="قيد المراجعة"]
  if not pend: edit(None,cid,mid,"✅ مفيش شحن معلق",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  txt="💰 <b>شحن معلق</b>\n\n"+"\n\n".join([fmt_topup(o) for o in pend[-5:]])
  kb=[]
  for o in pend[-5:]: kb.append([{"text":f"✅ #{o.get('no')} قبول","callback_data":f"at_ok:{o.get('no')}"},{"text":f"❌ #{o.get('no')} رفض","callback_data":f"at_no:{o.get('no')}"}])
  kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]); edit(None,cid,mid,txt,kb);return
 if data.startswith("at_ok:"):
  if not can(uid,"topups"): return
  no=data[6:]
  def _tok(o):
   o["status"]="تم القبول"; u=get_user(o.get("user_id")); u["balance"]=float(u.get("balance",0))+float(o.get("amount",0))
   for oo in u.get("topups",[]):
    if str(oo.get("no"))==str(no): oo["status"]="تم القبول"
   save_user(u); tg(None,o.get("user_id"),f"✅ تم قبول شحنك #{no} بمبلغ {o.get('amount')} ج")
  update_all_topup(no,_tok); edit(None,cid,mid,f"✅ تم قبول شحن #{no}",[[{"text":"⬅ الشحن","callback_data":"admin_topup"}]]);return
 if data.startswith("at_no:"):
  if not can(uid,"topups"): return
  no=data[6:]
  def _tno(o):
   o["status"]="مرفوض"; tg(None,o.get("user_id"),f"❌ تم رفض شحنك #{no}")
  update_all_topup(no,_tno); edit(None,cid,mid,f"❌ تم رفض شحن #{no}",[[{"text":"⬅ الشحن","callback_data":"admin_topup"}]]);return
 if data=="admin_search_order":
  if not can(uid,"users"): return
  save_state(uid,{"step":"search_order"}); edit(None,cid,mid,"🔍 ابعت رقم الطلب:",[[{"text":"❌ إلغاء","callback_data":"admin"}]]);return
 if data=="admin_search":
  if not can(uid,"users"): return
  save_state(uid,{"step":"search_user"}); edit(None,cid,mid,"🔍 ابعت ID المستخدم:",[[{"text":"❌ إلغاء","callback_data":"admin"}]]);return
 if data=="admin_users":
  if not can(uid,"users"): return
  edit(None,cid,mid,"👥 ابعت ID المستخدم للبحث:",[[{"text":"🔍 بحث بـ ID","callback_data":"admin_search"},{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
 if data=="admin_cleanup":
  if not is_admin(uid): edit(None,cid,mid,"❌ الأدمن بس",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  ensure_numbers(); edit(None,cid,mid,"✅ تم التنظيف",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
 if data=="admin_wipe":
  if not is_admin(uid): edit(None,cid,mid,"❌ الأدمن بس",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin"}]]);return
  save_state(uid,{"step":"confirm_wipe"}); edit(None,cid,mid,"⚠️ متأكد تمسح كل المنتجات والطلبات؟ ابعت YES",[[{"text":"❌ إلغاء","callback_data":"admin"}]]);return

def handle_text(uid,cid,txt):
 st=get_state(uid)
 if txt=="/start":
  clear_state(uid); tg(None,cid,"👋 أهلاً بيك في <b>TopReach</b>\n🛒 متجر خدمات السوشيال ميديا",BOTTOM);return
 if txt=="/admin":
  t,kb=admin_panel(uid)
  if not t: tg(None,cid,"❌ معندكش صلاحية",BOTTOM);return
  tg(None,cid,t,kb);return
 if not st:
  if txt in ["🛒 المتجر","المتجر"]: tg(None,cid,"🛒 المتجر",plats_kb());return
  tg(None,cid,"🏠 القائمة الرئيسية",BOTTOM);return
 step=st.get("step")
 if step=="topup_amount":
  v=amt(txt)
  if not v: tg(None,cid,"❌ ابعت رقم صحيح");return
  st["amount"]=v; st["step"]="topup_code"; save_state(uid,st); tg(None,cid,"ابعت كود التحويل من رسالة SMS:");return
 if step=="topup_code":
  no=next_no(); o={"no":no,"user_id":str(uid),"amount":st.get("amount"),"method":st.get("method"),"code":txt,"status":"قيد المراجعة"}
  u=get_user(uid); u["topups"].append(o); save_user(u); save_all_topup(o); clear_state(uid)
  tg(None,cid,f"✅ تم إرسال طلب الشحن #{no} للأدمن\nفي انتظار التأكيد، لو مستعجل كلم الدعم {SUP}")
  for adm in [AID]+[m["id"] for m in get_mods() if "topups" in m.get("perms",[])]:
   if adm: tg(None,adm,f"🆕 شحن جديد\n{fmt_topup(o)}",[[{"text":"✅ قبول","callback_data":f"at_ok:{no}"},{"text":"❌ رفض","callback_data":f"at_no:{no}"}]])
  return
 if step=="buy_qty":
  try: q=int(txt)
  except: tg(None,cid,"❌ ابعت رقم");return
  s=next((x for x in get_services() if str(x.get("id"))==str(st["service_id"])),None)
  if not s: return
  st["qty"]=q; st["step"]="buy_link"; save_state(uid,st); tg(None,cid,"ابعت لينك الحساب / المنشور:");return
 if step=="buy_link":
  st["link"]=txt; st["step"]="confirm"; save_state(uid,st)
  s=next((x for x in get_services() if str(x.get("id"))==str(st["service_id"])),None)
  tot=float(s.get("price",0))*int(st.get("qty",1)); st["price"]=float(s.get("price",0)); save_state(uid,st)
  tg(None,cid,f"🧾 تأكيد الطلب\n📦 {s['name']}\n🔢 {st['qty']}\n💰 الإجمالي: {tot} ج\n🔗 {txt}",[[{"text":"✅ تأكيد","callback_data":"confirm_order"},{"text":"❌ إلغاء","callback_data":"cancel_order"}]]);return
 if step=="sell_1":
  pl=find_plat(txt)
  if not pl: tg(None,cid,"❌ مفيش منصة بالاسم ده، ابعت اسم صحيح (TikTok)");return
  st["platform"]=pl; st["step"]="sell_2"; save_state(uid,st); tg(None,cid,"2/6 ابعت اسم الحساب / اليوزر:");return
 if step=="sell_2": st["username"]=txt; st["step"]="sell_3"; save_state(uid,st); tg(None,cid,"3/6 ابعت المتابعين:");return
 if step=="sell_3": st["followers"]=txt; st["step"]="sell_4"; save_state(uid,st); tg(None,cid,"4/6 ابعت السعر:");return
 if step=="sell_4": st["price"]=txt; st["step"]="sell_5"; save_state(uid,st); tg(None,cid,"5/6 ابعت الإيميل:");return
 if step=="sell_5": st["email"]=txt; st["step"]="sell_6"; save_state(uid,st); tg(None,cid,"6/6 ابعت الباسورد:");return
 if step=="sell_6":
  clear_state(uid); tg(None,cid,"✅ تم إرسال حسابك للمراجعة، الأدمن هيرد عليك")
  tg(None,AID,f"🆕 حساب للبيع\n👤 {uid}\n📂 {st.get('platform')} | {st.get('username')}\n👥 {st.get('followers')}\n💰 {st.get('price')}\n📧 {st.get('email')}\n🔑 {txt}");return
 if step=="add_mod_id":
  if not is_admin(uid): return
  if not txt.isdigit(): tg(None,cid,"❌ ابعت ID رقم");return
  if get_mod(txt): tg(None,cid,"❌ المشرف ده موجود بالفعل",mods_kb()); clear_state(uid);return
  save_state(uid,{"step":"add_mod_perms","mod_id":txt,"perms":["orders","topups","users"]})
  kb=perms_kb(["orders","topups","users"],"mod_toggle_new"); kb.append([{"text":"✅ حفظ المشرف","callback_data":"mod_save_new"}]); kb.append([{"text":"⬅ المشرفين","callback_data":"admin_mods"}])
  tg(None,cid,f"➕ مشرف جديد: {txt}\nاختار صلاحياته:",kb);return
 if step=="edit_price":
  v=amt(txt)
  if not v: tg(None,cid,"❌ ابعت رقم");return
  servs=get_services()
  for s in servs:
   if str(s.get("id"))==str(st["service_id"]): s["price"]=v
  save_services(servs); clear_state(uid); tg(None,cid,"✅ تم تعديل السعر");return
 if step=="edit_desc":
  servs=get_services()
  for s in servs:
   if str(s.get("id"))==str(st["service_id"]): s["desc"]=txt
  save_services(servs); clear_state(uid); tg(None,cid,"✅ تم تعديل الوصف");return
 if step=="add_plat":
  pl=find_plat(txt) or clean(txt); st["platform"]=pl; st["step"]="add_sub"; save_state(uid,st); tg(None,cid,"ابعت اسم القسم (مثال: متابعين):");return
 if step=="add_sub": st["sub"]=clean(txt); st["step"]="add_name"; save_state(uid,st); tg(None,cid,"ابعت اسم الخدمة:");return
 if step=="add_name": st["name"]=clean(txt); st["step"]="add_price"; save_state(uid,st); tg(None,cid,"ابعت السعر:");return
 if step=="add_price":
  v=amt(txt)
  if not v: tg(None,cid,"❌ ابعت رقم");return
  st["price"]=v; st["step"]="add_desc"; save_state(uid,st); tg(None,cid,"ابعت الوصف:");return
 if step=="add_desc":
  import random
  sid=str(int(time.time()*1000)%100000000)
  servs=get_services(); servs.append({"id":sid,"platform":st.get("platform"),"sub":st.get("sub","عام"),"name":st.get("name"),"price":st.get("price"),"desc":txt,"status":"متاح","stock":"غير محدود","warning":"تأكد من البيانات قبل الطلب","hidden":False})
  save_services(servs); clear_state(uid); tg(None,cid,"✅ تم إضافة الخدمة");return
 if step=="add_cat":
  if not can(uid,"cats"): return
  name=clean(txt); cust=get_custom()
  if not any(x.get("name")==name for x in cust): cust.append({"name":name})
  save_custom(cust); clear_state(uid); tg(None,cid,f"✅ تم إضافة منصة {name}");return
 if step=="search_order":
  no=txt.strip().lstrip("#")
  o=next((x for x in get_list("topreach:all_orders") if str(x.get("no"))==no),None)
  if o: tg(None,cid,fmt_order(o))
  else:
   o2=next((x for x in get_list("topreach:all_topups") if str(x.get("no"))==no),None)
   tg(None,cid,fmt_topup(o2) if o2 else "❌ مفيش طلب بالرقم ده")
  clear_state(uid);return
 if step=="search_user":
  u=get_user(txt.strip()); tg(None,cid,f"👤 ID: {u['id']}\n💰 رصيد: {u.get('balance',0)} + أرباح {u.get('earnings',0)}\n🔒 محجوز: {u.get('held',0)}\n📦 طلبات: {len(u.get('orders',[]))}\n💳 شحن: {len(u.get('topups',[]))}"); clear_state(uid);return
 if step=="confirm_wipe":
  if txt.strip().upper()=="YES": wipe_all(); tg(None,cid,"✅ تم المسح"); clear_state(uid)
  else: tg(None,cid,"❌ اتلغى"); clear_state(uid)
  return
 tg(None,cid,"🏠 القائمة الرئيسية",BOTTOM)
@app.route("/webhook",methods=["POST"])
def webhook():
 try:
  d=request.get_json(force=True,silent=True) or {}
  m=d.get("message",{}) or {}; cb=d.get("callback_query",{}) or {}
  if m and "text" in m:
   uid=str(m["from"]["id"]); cid=m["chat"]["id"]; txt=m["text"].strip()
   if not rate(uid): return jsonify({"ok":True})
   handle_text(uid,cid,txt)
  elif cb:
   uid=str(cb["from"]["id"]); cid=cb["message"]["chat"]["id"]; mid=cb["message"]["message_id"]; data=cb.get("data","")
   try: requests.post(API+"answerCallbackQuery",json={"callback_query_id":cb["id"]},timeout=5)
   except: pass
   if not rate(uid): return jsonify({"ok":True})
   handle_cb(uid,cid,mid,data)
  return jsonify({"ok":True})
 except Exception as e: return jsonify({"ok":True})
@app.route("/",methods=["GET","POST"])
def home():
 if request.method=="POST": return webhook()
 return "OK"
@app.route("/api/index",methods=["GET","POST"])
def api_index():
 if request.method=="POST": return webhook()
 return "OK"
@app.route("/<path:path>",methods=["GET","POST"])
def catch_all(path):
 if request.method=="POST": return webhook()
 return "OK"
if __name__=="__main__": app.run()
