import os,json,requests,html,time,hmac
from flask import Flask,request,jsonify
app=Flask(__name__)
BOT_TOKEN=os.environ.get("BOT_TOKEN","");ADMIN_ID=os.environ.get("ADMIN_ID","");UPSTASH_URL=os.environ.get("UPSTASH_REDIS_REST_URL","");UPSTASH_TOKEN=os.environ.get("UPSTASH_REDIS_REST_TOKEN","");WEBHOOK_SECRET=os.environ.get("WEBHOOK_SECRET","")
SUPPORT="@hamedanany";API="https://api."+"tele"+"gram"+".org/bot"+BOT_TOKEN;VOD="01001399284";ETS="01116335907"
MEM={};RATE={};REDIS_DOWN=False
try:
 from upstash_redis import Redis
 redis=Redis(url=UPSTASH_URL,token=UPSTASH_TOKEN) if UPSTASH_URL and UPSTASH_TOKEN else None
except: redis=None
def is_admin(u): return str(ADMIN_ID)!="" and str(u)==str(ADMIN_ID)
def db_get(k,d=None):
 global REDIS_DOWN
 if REDIS_DOWN or not redis: return MEM.get(k,d)
 try:
  v=redis.get(k)
  if v is None: return d
  if isinstance(v,bytes): v=v.decode()
  if isinstance(v,str):
   try: return json.loads(v)
   except: return v
  return v
 except: REDIS_DOWN=True; return MEM.get(k,d)
def db_set(k,v):
 global REDIS_DOWN
 MEM[k]=v
 if REDIS_DOWN or not redis: return
 try: redis.set(k,json.dumps(v,ensure_ascii=False))
 except: REDIS_DOWN=True
def esc(s): return html.escape(str(s),quote=False) if s is not None else ""
def check_rate(u):
 n=time.time()
 if n-RATE.get(str(u),0)<0.7: return False
 RATE[str(u)]=n; return True
def valid_amount(x):
 try:
  v=float(x); return v if v>0 else None
 except: return None
def clean_text(s):
 if not isinstance(s,str): return s
 s=s.strip(); e="ent"+"ity-"
 if e in s:
  try:
   a=s.split(e,1)[1]
   for sep in ["]","¦","】",")"," ","[","【"]:
    if sep in a: a=a.split(sep)[0]
   s=a.strip()
  except: pass
 return s.replace("[","").replace("]","").replace("【","").replace("】","").replace("¦","").replace(e,"").strip()
def wipe_all():
 db_set("topreach:services",[]);db_set("topreach:custom_plats",{});db_set("topreach:hidden_plats",[]);db_set("topreach:deleted_plats",[]);db_set("topreach:pending_orders",[]);db_set("topreach:pending_topup",[]);db_set("topreach:all_orders",[]);db_set("topreach:all_topups",[]);db_set("topreach:counter",0);db_set("topreach:hidden_subs",[])
# --- المشرفين ---
PERMS={"orders":"📦 الطلبات","topups":"💰 الشحن","services":"🛠 الخدمات","cats":"📂 المنصات","users":"👥 المستخدمين والبحث"}
def get_mods():
 v=db_get("topreach:mods",[])
 if not isinstance(v,list): return []
 out=[]
 for x in v:
  if isinstance(x,str): out.append({"id":str(x),"perms":list(PERMS.keys())})
  elif isinstance(x,dict) and x.get("id"): out.append({"id":str(x["id"]),"perms":x.get("perms",[]),"name":x.get("name","")})
 return out
def save_mods(v): db_set("topreach:mods",v)
def get_mod(uid):
 for m in get_mods():
  if str(m["id"])==str(uid): return m
 return None
def is_mod(u): return get_mod(u) is not None
def is_staff(u): return is_admin(u) or is_mod(u)
def has_perm(uid,perm):
 if is_admin(uid): return True
 m=get_mod(uid)
 if not m: return False
 return perm in m.get("perms",[])
def get_services():
 p=db_get("topreach:services",None)
 if not isinstance(p,list) or not p: return []
 out=[];ch=False
 for x in p:
  if not isinstance(x,dict): continue
  o1=x.get("platform","");x["platform"]=clean_text(x.get("platform",""));x["sub"]=clean_text(x.get("sub",""));x["name"]=clean_text(x.get("name",""))
  if x["platform"]!=o1: ch=True
  if x.get("platform") and x.get("name"): out.append(x)
 if ch: save_services(out)
 return out
def save_services(p): db_set("topreach:services",p)
def get_hidden():
 v=db_get("topreach:hidden_plats",[]); return [clean_text(x) for x in v] if isinstance(v,list) else []
def save_hidden(v): db_set("topreach:hidden_plats",v)
def get_custom():
 v=db_get("topreach:custom_plats",{})
 if not isinstance(v,dict): return {}
 return {clean_text(k):val for k,val in v.items()}
def save_custom(v): db_set("topreach:custom_plats",v)
def get_deleted():
 v=db_get("topreach:deleted_plats",[]); return [clean_text(x) for x in v] if isinstance(v,list) else []
def save_deleted(v): db_set("topreach:deleted_plats",v)
def get_hidden_subs():
 v=db_get("topreach:hidden_subs",[]); return v if isinstance(v,list) else []
def save_hidden_subs(v): db_set("topreach:hidden_subs",v)
def is_sub_hidden(pl,sub): return f"{pl}|{sub}" in get_hidden_subs()
def toggle_sub_hidden(pl,sub):
 l=get_hidden_subs();k=f"{pl}|{sub}"
 if k in l: l.remove(k); r=False
 else: l.append(k); r=True
 save_hidden_subs(l); return r
def toggle_svc_hidden(sid):
 s=get_services()
 for x in s:
  if str(x.get("id"))==str(sid):
   x["hidden"]=not x.get("hidden",False); save_services(s); return x["hidden"]
 return False
PLAT_EMOJI={"Insta"+"gram":"📸","Tik"+"Tok":"🎶","Face"+"book":"👥","You"+"Tube":"▶","Tele"+"gram":"✈","Twit"+"ter":"🐦","Kw"+"ai":"🧡","Thre"+"ads":"🧵"}
def plat_emoji(p):
 cc=get_custom(); return cc.get(p,PLAT_EMOJI.get(p,"📦"))
def get_all_plats():
 pls=[]
 for c in PLAT_EMOJI.keys():
  if c not in pls: pls.append(c)
 for s in get_services():
  if s["platform"] not in pls: pls.append(s["platform"])
 for c in get_custom():
  if c not in pls: pls.append(c)
 dele=get_deleted(); return [c for c in pls if c not in dele]
def find_plat(raw,inc_hidden=False):
 if not raw: return None
 t=str(raw).strip();low=t.lower()
 mp={"tik"+"tok":"Tik"+"Tok","tik tok":"Tik"+"Tok","تيك توك":"Tik"+"Tok","تك توك":"Tik"+"Tok","insta"+"gram":"Insta"+"gram","انستا":"Insta"+"gram","انستجرام":"Insta"+"gram","insta":"Insta"+"gram","face"+"book":"Face"+"book","فيسبوك":"Face"+"book","you"+"tube":"You"+"Tube","يوتيوب":"You"+"Tube","tele"+"gram":"Tele"+"gram","تليجرام":"Tele"+"gram","twit"+"ter":"Twit"+"ter","تويتر":"Twit"+"ter","x":"Twit"+"ter","kw"+"ai":"Kw"+"ai","كواي":"Kw"+"ai","thre"+"ads":"Thre"+"ads","ثريدز":"Thre"+"ads"}
 can=mp.get(low,t);hid=get_hidden() if not inc_hidden else []
 for c in get_all_plats():
  if c in hid: continue
  if c.lower()==low or c.lower()==can.lower(): return c
 return None
def get_subs(pl):
 subs=[]
 for s in get_services():
  if s["platform"]==pl and s.get("sub") and s["sub"] not in subs: subs.append(s["sub"])
 return subs
def get_user(uid):
 u=db_get(f"topreach:user:{uid}",None)
 if not isinstance(u,dict):
  u={"id":str(uid),"topup":0,"held":0,"orders":[]};db_set(f"topreach:user:{uid}",u);us=db_get("topreach:users",[])
  if str(uid) not in us: us.append(str(uid));db_set("topreach:users",us)
  return u
 if "held" not in u: u["held"]=0
 if "topup" not in u: u["topup"]=0
 if "orders" not in u: u["orders"]=[]
 return u
def save_user(u): db_set(f"topreach:user:{u['id']}",u)
def get_state(uid):
 s=db_get(f"topreach:state:{uid}",{}); return s if isinstance(s,dict) else {}
def save_state(uid,s): db_set(f"topreach:state:{uid}",s)
def clear_state(uid): db_set(f"topreach:state:{uid}",{})
def get_list(k):
 v=db_get(k,[]); return v if isinstance(v,list) else []
def save_list(k,v): db_set(k,v)
def next_no():
 c=db_get("topreach:counter",0)
 try: c=int(c)
 except: c=0
 c+=1
 if c<=0: c=1
 db_set("topreach:counter",c); return c
def ensure_numbers():
 for key in ["topreach:pending_orders","topreach:pending_topup","topreach:all_orders","topreach:all_topups"]:
  lst=get_list(key);ch=False
  for x in lst:
   if isinstance(x,dict) and not x.get("no"): x["no"]=next_no();ch=True
  if ch: save_list(key,lst)
def save_all_order(o):
 lst=get_list("topreach:all_orders")
 if not any(int(x.get("no",-1))==int(o.get("no",-1)) for x in lst): lst.append(o);save_list("topreach:all_orders",lst)
def save_all_topup(t):
 lst=get_list("topreach:all_topups")
 if not any(int(x.get("no",-1))==int(t.get("no",-1)) for x in lst): lst.append(t);save_list("topreach:all_topups",lst)
def update_all_order(no,st):
 lst=get_list("topreach:all_orders")
 for x in lst:
  if int(x.get("no",-1))==int(no): x["status"]=st
 save_list("topreach:all_orders",lst)
def update_all_topup(no,st):
 lst=get_list("topreach:all_topups")
 for x in lst:
  if int(x.get("no",-1))==int(no): x["status"]=st
 save_list("topreach:all_topups",lst)
def fmt_full_order(x): return f"📦 <b>طلب #{x.get('no')}</b>\n🛒 {esc(x.get('name'))}\n🔗 {esc(x.get('link'))}\n📊 الكمية: {esc(x.get('qty'))}\n💰 الإجمالي: {esc(x.get('total'))} ج\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n📌 الحالة: {esc(x.get('status'))}"
def fmt_full_topup(x): return f"💳 <b>شحن #{x.get('no')}</b>\n🆔 العميل: <code>{esc(x.get('uid'))}</code>\n💰 المبلغ: {esc(x.get('amount'))} ج\n💳 الطريقة: {esc(x.get('method'))}\n🔑 إثبات: {esc(x.get('proof'))}\n📌 الحالة: {esc(x.get('status'))}"
def tg(m,d):
 try: requests.post(f"{API}/{m}",json=d,timeout=10)
 except: pass
BOTTOM_KB={"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}
BOTTOM_TEXTS={"🏠 القائمة","القائمة","🚀 خدمات التزويد","خدمات التزويد","📋 طلباتي","طلباتي","💰 شحن رصيد","شحن رصيد","👤 حسابي","حسابي","🆘 الدعم","الدعم"}
def send(cid,text,kb=None,bottom=False):
 d={"chat_id":cid,"text":text,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 if bottom: d["reply_markup"]=BOTTOM_KB
 tg("sendMessage",d)
def edit(cid,mid,text,kb=None):
 d={"chat_id":cid,"message_id":mid,"text":text,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 tg("editMessageText",d)
def service_card(s): return f"━━━━━━━━━━━━━━\n{plat_emoji(s['platform'])} <b>{esc(s['name'])}</b>\n━━━━━━━━━━━━━━\n\n📱 <b>المنصة:</b> {esc(s['platform'])}\n📂 <b>القسم:</b> {esc(s.get('sub',''))}\n💰 <b>السعر لكل 1000:</b> {esc(s['price'])} ج\n📊 <b>الحد:</b> من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}\n\n📝 <b>الوصف:</b>\n{esc(s.get('desc',''))}\n\n⚠ تأكد من اللينك قبل الطلب، والاستلام عن طريق الدعم {SUPPORT}"
def plats_kb(prefix="plat:"):
 kb=[];row=[]
 for p in [x for x in get_all_plats() if x not in get_hidden()]:
  cnt=len([x for x in get_services() if x["platform"]==p and not x.get("hidden") and not is_sub_hidden(p,x.get("sub",""))])
  row.append({"text":f"{plat_emoji(p)} {p} ({cnt})","callback_data":f"{prefix}{p}"})
  if len(row)==2: kb.append(row);row=[]
 if row: kb.append(row)
 return kb
@app.route("/",methods=["GET","POST"])
@app.route("/webhook",methods=["GET","POST"])
@app.route("/api/index",methods=["GET","POST"])
def webhook():
 if request.method=="GET": return jsonify({"ok":True})
 if WEBHOOK_SECRET:
  got=request.headers.get("X-Telegram-Bot-Api-Secret-Token","")
  if not hmac.compare_digest(got,WEBHOOK_SECRET): return jsonify({"ok":False}),403
 upd=request.get_json(force=True,silent=True) or {}
 try: handle(upd)
 except:
  try:
   if "message" in upd: send(upd["message"]["chat"]["id"],"حصلت مشكلة، جرب تاني")
   if "callback_query" in upd: send(upd["callback_query"]["message"]["chat"]["id"],"حصلت مشكلة، جرب تاني")
  except: pass
 return jsonify({"ok":True})
@app.route("/<path:path>",methods=["GET","POST"])
def catch_all(path):
 if request.method=="GET": return jsonify({"ok":True})
 return webhook()
def handle(upd):
 ensure_numbers()
 if "callback_query" in upd:
  q=upd["callback_query"];uid=str(q["from"]["id"]);data=q.get("data","");cid=q["message"]["chat"]["id"];mid=q["message"]["message_id"]
  if not check_rate(uid): return
  tg("answerCallbackQuery",{"callback_query_id":q["id"]});handle_cb(uid,cid,mid,data);return
 if "message" in upd:
  m=upd["message"];uid=str(m["from"]["id"]);cid=m["chat"]["id"];text=m.get("text","") or ""
  if not check_rate(uid): return
  if text.startswith("/start"): clear_state(uid);send(cid,"👋 أهلاً بيك في <b>TopReach</b>",bottom=True)
  elif text.startswith("/wipe"):
   if is_admin(uid): wipe_all();send(cid,"✅ اتمسح كل حاجة.")
   else: send(cid,"❌ انت مش أدمن.")
  elif text.startswith("/reset"):
   if is_admin(uid): wipe_all();send(cid,"✅ اتمسحت كل الخدمات.")
   else: send(cid,"❌ انت مش أدمن.")
  elif text.startswith("/admin"):
   clear_state(uid)
   if is_staff(uid): admin_panel(cid,uid)
   else: send(cid,"❌ انت مش أدمن ولا مشرف.")
  else: handle_text(uid,cid,text)
def admin_panel(cid,uid):
 clear_state(cid)
 po=get_list("topreach:pending_orders");pt=get_list("topreach:pending_topup")
 if is_admin(uid):
  kb=[[{"text":"📦 إدارة المنتجات","callback_data":"admin_products"}],[{"text":f"💰 شحن معلق ({len(pt)})","callback_data":"admin_topup"}],[{"text":"➕ إضافة خدمة","callback_data":"admin_add"}],[{"text":"🔍 بحث ب ID مستخدم","callback_data":"admin_search"}],[{"text":"🔍 بحث برقم الطلب","callback_data":"admin_search_order"}],[{"text":"👥 المستخدمين","callback_data":"admin_users"}],[{"text":"📂 إدارة المنصات","callback_data":"admin_cats"}],[{"text":f"📦 طلبات معلقة ({len(po)})","callback_data":"admin_orders"}],[{"text":"👥 المشرفين","callback_data":"admin_mods"}],[{"text":"🧹 تنظيف","callback_data":"admin_cleanup"}],[{"text":"🗑 مسح كل حاجة","callback_data":"admin_wipe"}]]
  send(cid,f"🛠 <b>لوحة الأدمن - TopReach</b>\n\n📦 طلبات معلقة: {len(po)}\n⏳ شحن معلق: {len(pt)}\n📦 إجمالي الخدمات: {len(get_services())}\n👥 المشرفين: {len(get_mods())}",kb)
 else:
  m=get_mod(uid);perms=m.get("perms",[])
  kb=[]
  if "orders" in perms: kb.append([{"text":f"📦 طلبات معلقة ({len(po)})","callback_data":"admin_orders"}])
  if "topups" in perms: kb.append([{"text":f"💰 شحن معلق ({len(pt)})","callback_data":"admin_topup"}])
  if "users" in perms: kb.append([{"text":"🔍 بحث ب ID مستخدم","callback_data":"admin_search"}]);kb.append([{"text":"🔍 بحث برقم الطلب","callback_data":"admin_search_order"}]);kb.append([{"text":"👥 المستخدمين","callback_data":"admin_users"}])
  if "services" in perms: kb.append([{"text":"📦 إدارة المنتجات","callback_data":"admin_products"}]);kb.append([{"text":"➕ إضافة خدمة","callback_data":"admin_add"}])
  if "cats" in perms: kb.append([{"text":"📂 إدارة المنصات","callback_data":"admin_cats"}])
  if not kb: kb.append([{"text":"مفيش صلاحيات","callback_data":"admin_back"}])
  send(cid,f"🛠 <b>لوحة المشرف</b>\n\n📦 طلبات معلقة: {len(po)}\n⏳ شحن معلق: {len(pt)}",kb)
def mods_kb():
 kb=[]
 for m in get_mods():
  ps="، ".join([PERMS.get(p,p) for p in m.get("perms",[])]) or "بدون صلاحيات"
  kb.append([{"text":f"👤 {m['id']} - {ps[:30]}","callback_data":f"mod_view:{m['id']}"}])
 kb.append([{"text":"➕ إضافة مشرف","callback_data":"mod_add"}]);kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
 return kb
def perms_kb(perms,save_cb,back_cb):
 kb=[]
 for k,label in PERMS.items():
  on=k in perms;kb.append([{"text":f"{'✅' if on else '❌'} {label}","callback_data":f"mod_toggle:{k}"}])
 kb.append([{"text":"✅ حفظ","callback_data":save_cb}]);kb.append([{"text":"⬅ رجوع","callback_data":back_cb}])
 return kb
def handle_cb(uid,cid,mid,data):
 # حماية المشرفين - إدارة المشرفين والمسح للأدمن بس
 if data.startswith(("admin_mods","mod_view:","mod_add","mod_toggle:","mod_save","mod_del:","admin_wipe","admin_cleanup")) and not is_admin(uid):
  edit(cid,mid,"❌ دي للأدمن بس.");return
 if data.startswith(("admin_","cat_","mplat:","mserv:","mdel:","medit_","ao_","at_","sub_toggle:","svc_toggle:")) and not is_staff(uid):
  edit(cid,mid,"❌ انت مش أدمن ولا مشرف.");return
 if data.startswith("ao_") and not has_perm(uid,"orders"): edit(cid,mid,"❌ معندكش صلاحية الطلبات.");return
 if data.startswith("at_") and not has_perm(uid,"topups"): edit(cid,mid,"❌ معندكش صلاحية الشحن.");return
 if data.startswith(("admin_products","mplat:","mserv:","mdel:","medit_","admin_add","sub_toggle:","svc_toggle:")) and not has_perm(uid,"services"): edit(cid,mid,"❌ معندكش صلاحية الخدمات.");return
 if data.startswith(("admin_cats","cat_")) and not has_perm(uid,"cats"): edit(cid,mid,"❌ معندكش صلاحية المنصات.");return
 if data in ("admin_search","admin_search_order","admin_users") and not has_perm(uid,"users"): edit(cid,mid,"❌ معندكش صلاحية البحث.");return
 if data=="admin_wipe": wipe_all();edit(cid,mid,"✅ اتمسح كل حاجة.")
 elif data=="admin_cleanup":
  seen=set();out=[]
  for s in get_services():
   s["platform"]=clean_text(s["platform"]);s["sub"]=clean_text(s.get("sub",""));s["name"]=clean_text(s["name"]);k=(s["platform"].lower(),s["sub"].lower(),s["name"].lower())
   if k in seen: continue
   seen.add(k);out.append(s)
  save_services(out);edit(cid,mid,f"✅ اتنضف. بقى {len(out)} خدمة.",[[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
 elif data=="admin_back": clear_state(uid);admin_panel(cid,uid)
 elif data=="admin_mods": edit(cid,mid,f"👥 <b>المشرفين: {len(get_mods())}</b>\n\nاضغط على مشرف للتعديل أو الحذف",mods_kb())
 elif data=="mod_add": save_state(uid,{"step":"add_mod_id"});edit(cid,mid,"👤 ابعت ID المشرف الجديد (رقم بس):")
 elif data.startswith("mod_view:"):
  mid2=data[9:];m=get_mod(mid2)
  if not m: edit(cid,mid,"المشرف مش موجود.");return
  ps="\n".join([f"• {PERMS.get(p,p)}" for p in m.get("perms",[])]) or "بدون صلاحيات"
  edit(cid,mid,f"👤 <b>مشرف {mid2}</b>\n\n{ps}",[[{"text":"✏ تعديل الصلاحيات","callback_data":f"mod_edit:{mid2}"}],[{"text":"🗑 حذف المشرف","callback_data":f"mod_del:{mid2}"}],[{"text":"⬅ المشرفين","callback_data":"admin_mods"}]])
 elif data.startswith("mod_del:"):
  did=data[8:];save_mods([x for x in get_mods() if str(x["id"])!=str(did)]);edit(cid,mid,f"✅ اتحذف المشرف {did}",mods_kb())
 elif data.startswith("mod_edit:"):
  did=data[9:];m=get_mod(did)
  if not m: edit(cid,mid,"مش موجود.");return
  save_state(uid,{"step":"edit_mod_perms","mod_id":did,"perms":list(m.get("perms",[]))});edit(cid,mid,f"✏ اختار صلاحيات المشرف {did}:",perms_kb(m.get("perms",[]),"mod_save_edit","admin_mods"))
 elif data.startswith("mod_toggle:"):
  st=get_state(uid);perms=list(st.get("perms",[]));k=data[11:]
  if k in perms: perms.remove(k)
  else: perms.append(k)
  st["perms"]=perms;save_state(uid,st)
  back="mod_save_edit" if st.get("step")=="edit_mod_perms" else "admin_mods"
  edit(cid,mid,"اختار الصلاحيات (دوس عشان تفعل / تلغي):",perms_kb(perms,"mod_save" if st.get("step")=="add_mod_perms" else "mod_save_edit",back))
 elif data=="mod_save":
  st=get_state(uid);mid2=st.get("mod_id")
  if not mid2: edit(cid,mid,"ابعت ID الأول.");return
  mods=get_mods()
  if any(str(x["id"])==str(mid2) for x in mods): edit(cid,mid,"المشرف ده موجود أصلاً.",mods_kb());return
  mods.append({"id":str(mid2),"perms":st.get("perms",[])});save_mods(mods);clear_state(uid);edit(cid,mid,f"✅ اتضاف المشرف {mid2}",mods_kb())
 elif data=="mod_save_edit":
  st=get_state(uid);mid2=st.get("mod_id");mods=get_mods()
  for x in mods:
   if str(x["id"])==str(mid2): x["perms"]=st.get("perms",[])
  save_mods(mods);clear_state(uid);edit(cid,mid,f"✅ اتعدلت صلاحيات {mid2}",mods_kb())
 elif data=="admin_search_order": save_state(uid,{"step":"search_order_no"});edit(cid,mid,"🔍 ابعت رقم الطلب أو رقم الشحن:\nمثال: 5")
 elif data=="admin_cats":
  kb=[]
  for p in get_all_plats(): kb.append([{"text":f"{plat_emoji(p)} {p} {'🙈 مخفي' if p in get_hidden() else '👁 ظاهر'}","callback_data":f"cat_view:{p}"}])
  kb.append([{"text":"➕ إضافة منصة جديدة","callback_data":"cat_add_new"}]);kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]);edit(cid,mid,"📂 <b>إدارة المنصات</b>",kb)
 elif data.startswith("cat_view:"):
  p=data[9:];h=p in get_hidden();edit(cid,mid,f"📂 <b>{plat_emoji(p)} {esc(p)}</b>\nالحالة: {'مخفي 🙈' if h else 'ظاهر 👁'}",[[{"text":"✏ تعديل الاسم","callback_data":f"cat_rename:{p}"}],[{"text":"🎨 تعديل الايموجي","callback_data":f"cat_emoji:{p}"}],[{"text":"🙈 إخفاء" if not h else "👁 إظهار","callback_data":f"cat_toggle:{p}"}],[{"text":"🗑 حذف","callback_data":f"cat_del:{p}"}],[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
 elif data.startswith("cat_toggle:"):
  p=data[11:];hid=get_hidden()
  if p in hid: hid.remove(p)
  else: hid.append(p)
  save_hidden(hid);edit(cid,mid,f"✅ تم {'إخفاء' if p in hid else 'إظهار'} {esc(p)}",[[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
 elif data.startswith("cat_del:"):
  p=data[8:];save_services([x for x in get_services() if x["platform"]!=p]);cc=get_custom()
  if p in cc: del cc[p];save_custom(cc)
  hid=get_hidden()
  if p in hid: hid.remove(p);save_hidden(hid)
  dele=get_deleted()
  if p not in dele: dele.append(p);save_deleted(dele)
  edit(cid,mid,f"✅ اتحذفت منصة {esc(p)}",[[{"text":"⬅ المنصات","callback_data":"admin_cats"}]])
 elif data.startswith("cat_rename:"): save_state(uid,{"step":"cat_rename","old":data[11:]});edit(cid,mid,"✏ ابعت الاسم الجديد للمنصة:")
 elif data.startswith("cat_emoji:"): save_state(uid,{"step":"cat_emoji_edit","plat":data[10:]});edit(cid,mid,"🎨 ابعت الايموجي الجديد:")
 elif data=="cat_add_new": save_state(uid,{"step":"cat_add_name"});edit(cid,mid,"➕ ابعت اسم المنصة الجديدة بالانجليزي؟ مثال: "+"Tik"+"Tok")
 elif data=="admin_products":
  kb=plats_kb("mplat:");kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}])
  if not get_services(): edit(cid,mid,"🛠 <b>مفيش خدمات خالص</b>",kb);return
  edit(cid,mid,"🛠 <b>إدارة المنتجات - اختر المنصة:</b>",kb)
 elif data.startswith("mplat:"):
  pl=data[6:];servs=[x for x in get_services() if x["platform"]==pl];kb=[]
  for sub in get_subs(pl):
   hid=is_sub_hidden(pl,sub);kb.append([{"text":f"📂 {esc(sub)} {'🙈 مخفي' if hid else '👁 ظاهر'}","callback_data":f"sub_toggle:{pl}|{sub}"}])
  for s in servs: kb.append([{"text":f"{plat_emoji(pl)} {esc(s['name'])} - {esc(s['price'])} ج {'🙈' if s.get('hidden') else ''}","callback_data":f"mserv:{s['id']}"}])
  kb.append([{"text":"⬅ المنصات","callback_data":"admin_products"}]);edit(cid,mid,f"📂 <b>{esc(pl)}</b> - {len(servs)} خدمة\n\nدوس على القسم عشان تخفيه / تظهره",kb)
 elif data.startswith("sub_toggle:"):
  pl,sub=data[11:].split("|",1);hid=toggle_sub_hidden(pl,sub);edit(cid,mid,f"✅ القسم {esc(sub)} بقى {'مخفي 🙈' if hid else 'ظاهر 👁'}",[[{"text":"⬅ رجوع","callback_data":f"mplat:{pl}"}]])
 elif data.startswith("mserv:"):
  sid=data[6:];s=next((x for x in get_services() if x["id"]==sid),None)
  if not s: edit(cid,mid,"الخدمة مش موجودة.");return
  hid=s.get("hidden",False);edit(cid,mid,service_card(s)+f"\n\nالحالة: {'مخفي 🙈' if hid else 'ظاهر 👁'}",[[{"text":"🙈 إخفاء" if not hid else "👁 إظهار","callback_data":f"svc_toggle:{sid}"}],[{"text":"🗑 حذف","callback_data":f"mdel:{sid}"}],[{"text":"💰 تعديل السعر","callback_data":f"medit_price:{sid}"},{"text":"📝 تعديل الوصف","callback_data":f"medit_desc:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"mplat:{s['platform']}"}]])
 elif data.startswith("svc_toggle:"):
  sid=data[11:];hid=toggle_svc_hidden(sid);s=next((x for x in get_services() if x["id"]==sid),None)
  if s: edit(cid,mid,service_card(s)+f"\n\nالحالة: {'مخفي 🙈' if hid else 'ظاهر 👁'}",[[{"text":"🙈 إخفاء" if not hid else "👁 إظهار","callback_data":f"svc_toggle:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"mplat:{s['platform']}"}]])
  else: edit(cid,mid,"تم.")
 elif data.startswith("mdel:"): save_services([x for x in get_services() if x["id"]!=data[5:]]);edit(cid,mid,"✅ اتحذفت.")
 elif data.startswith("medit_price:"): save_state(uid,{"step":"edit_price","sid":data[12:]});edit(cid,mid,"ابعت السعر الجديد لكل 1000:")
 elif data.startswith("medit_desc:"): save_state(uid,{"step":"edit_desc","sid":data[11:]});edit(cid,mid,"ابعت الوصف الجديد:")
 elif data=="admin_orders":
  lst=get_list("topreach:pending_orders")
  if not lst: edit(cid,mid,"مفيش طلبات معلقة.");return
  kb=[]
  for i,x in enumerate(lst):
   kb.append([{"text":f"✅ تأكيد - {esc(x['name'])[:20]} - {esc(x['total'])} ج","callback_data":f"ao_ok:{i}"}]);kb.append([{"text":f"❌ رفض - ID: {esc(x['uid'])}","callback_data":f"ao_no:{i}"}])
  kb.append([{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]);edit(cid,mid,f"📦 <b>طلبات معلقة: {len(lst)}</b>",kb)
  for i,x in enumerate(lst): send(ADMIN_ID,f"📦 <b>طلب #{x.get('no',i+1)}</b>\n🛒 {esc(x['name'])}\n🔗 {esc(x['link'])}\n📊 {esc(x['qty'])}\n💰 {esc(x['total'])} ج\n🆔 {esc(x['uid'])}")
 elif data.startswith("ao_ok:"):
  i=int(data[6:]);lst=get_list("topreach:pending_orders")
  if i>=len(lst): edit(cid,mid,"اتعالج خلاص.");return
  x=lst.pop(i);save_list("topreach:pending_orders",lst);update_all_order(x.get("no"),"done");u=get_user(str(x["uid"]));u["held"]=max(0,u.get("held",0)-x["total"]);u["orders"].append({"name":x["name"],"total":x["total"],"status":"done","no":x.get("no")});save_user(u)
  send(str(x["uid"]),f"✅ <b>تم استلام طلبك وبدأنا العمل عليه</b>\n\n🛒 {esc(x['name'])}\n🔗 {esc(x['link'])}\n📊 الكمية: {esc(x['qty'])}\n\n⏳ <b>حالة الطلب:</b> قيد التنفيذ\n🕐 <b>مدة التنفيذ:</b> خلال 24 ساعة كحد أقصى\n\nللاستفسار: {SUPPORT}");edit(cid,mid,f"✅ تم التأكيد طلب #{x.get('no')}.")
 elif data.startswith("ao_no:"):
  i=int(data[6:]);lst=get_list("topreach:pending_orders")
  if i>=len(lst): edit(cid,mid,"اتعالج خلاص.");return
  x=lst.pop(i);save_list("topreach:pending_orders",lst);update_all_order(x.get("no"),"rejected");u=get_user(str(x["uid"]));u["topup"]+=x["total"];u["held"]=max(0,u.get("held",0)-x["total"]);save_user(u)
  send(str(x["uid"]),f"❌ <b>تم رفض طلبك #{x.get('no')}</b>\n🛒 {esc(x['name'])}\n💰 {esc(x['total'])} ج رجعت لرصيدك\nتواصل مع الدعم: {SUPPORT}");edit(cid,mid,f"❌ تم الرفض ورجعت الفلوس طلب #{x.get('no')}.")
 elif data=="admin_topup":
  lst=get_list("topreach:pending_topup")
  if not lst: edit(cid,mid,"مفيش شحن معلق.");return
  kb=[]
  for i,x in enumerate(lst): kb.append([{"text":f"✅ {esc(x['amount'])} ج - {esc(x['uid'])} - #{x.get('no')}","callback_data":f"at_ok:{i}"},{"text":"❌","callback_data":f"at_no:{i}"}])
  edit(cid,mid,"⏳ <b>شحن معلق:</b>",kb)
 elif data.startswith("at_ok:"):
  i=int(data[6:]);lst=get_list("topreach:pending_topup");x=lst.pop(i);save_list("topreach:pending_topup",lst);update_all_topup(x.get("no"),"done");u=get_user(str(x["uid"]));u["topup"]+=x["amount"];save_user(u);send(str(x["uid"]),f"✅ تم شحن {esc(x['amount'])} ج - طلب #{x.get('no')}");edit(cid,mid,f"✅ تم الشحن #{x.get('no')}.")
 elif data.startswith("at_no:"):
  i=int(data[6:]);lst=get_list("topreach:pending_topup");x=lst.pop(i);save_list("topreach:pending_topup",lst);update_all_topup(x.get("no"),"rejected");edit(cid,mid,f"❌ تم الرفض #{x.get('no')}.")
 elif data=="admin_search": save_state(uid,{"step":"search_user"});edit(cid,mid,"🔍 ابعت ID المستخدم:")
 elif data=="admin_users":
  users=db_get("topreach:users",[]);txt=f"👥 <b>المستخدمين: {len(users)}</b>\n\n"
  for u2 in users[:20]:
   uu=get_user(u2);txt+=f"🆔 {esc(u2)} | 💰 {esc(uu['topup'])} ج\n"
  edit(cid,mid,txt,[[{"text":"⬅ لوحة الأدمن","callback_data":"admin_back"}]])
 elif data=="admin_add": save_state(uid,{"step":"add_name"});edit(cid,mid,"➕ ابعت اسم الخدمة:")
 elif data in ("menu_services","menu_shop"):
  kb=plats_kb()
  if not kb: edit(cid,mid,"🛒 <b>المتجر فاضي</b>");return
  edit(cid,mid,"🚀 <b>خدمات التزويد - اختر المنصة:</b>",kb)
 elif data.startswith("plat:"):
  pl=data[5:];subs=[s for s in get_subs(pl) if not is_sub_hidden(pl,s)];kb=[]
  for sub in subs:
   cnt=len([x for x in get_services() if x["platform"]==pl and x.get("sub")==sub and not x.get("hidden")]);kb.append([{"text":f"📂 {esc(sub)} ({cnt})","callback_data":f"sub:{pl}|{sub}"}])
  kb.append([{"text":"⬅ المنصات","callback_data":"menu_services"}])
  if not subs: edit(cid,mid,"مفيش أقسام في المنصة دي.");return
  edit(cid,mid,f"{plat_emoji(pl)} <b>{esc(pl)} - اختر القسم:</b>",kb)
 elif data.startswith("sub:"):
  pl,sub=data[4:].split("|",1)
  if is_sub_hidden(pl,sub): edit(cid,mid,"القسم ده مخفي.");return
  servs=[x for x in get_services() if x["platform"]==pl and x.get("sub")==sub and not x.get("hidden")];kb=[]
  for s in servs: kb.append([{"text":f"{plat_emoji(pl)} {esc(s['name'])} - {esc(s['price'])} ج / 1000","callback_data":f"serv:{s['id']}"}])
  kb.append([{"text":"⬅ الأقسام","callback_data":f"plat:{pl}"}]);edit(cid,mid,f"📂 <b>{esc(pl)} - {esc(sub)}</b>",kb)
 elif data.startswith("serv:"):
  sid=data[5:];s=next((x for x in get_services() if x["id"]==sid),None)
  if not s or s.get("hidden"): return
  if is_sub_hidden(s["platform"],s.get("sub","")): return
  edit(cid,mid,service_card(s),[[{"text":"🛒 اطلب الآن","callback_data":f"buy:{sid}"}],[{"text":"⬅ رجوع","callback_data":f"sub:{s['platform']}|{s.get('sub','')}"}]])
 elif data.startswith("buy:"):
  sid=data[4:];s=next((x for x in get_services() if x["id"]==sid),None)
  if not s or s.get("hidden"): return
  save_state(uid,{"step":"order_link","sid":sid});edit(cid,mid,f"🛒 <b>{esc(s['name'])}</b>\n\nابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username")
 elif data=="menu_topup": edit(cid,mid,"💰 <b>شحن رصيد</b>",[[{"text":"🟣 فودافون كاش","callback_data":"topup_vod"},{"text":"🟢 اتصالات كاش","callback_data":"topup_ets"}]])
 elif data in ("topup_vod","topup_ets"):
  method="فودافون كاش" if data=="topup_vod" else "اتصالات كاش";save_state(uid,{"step":"topup_amount","method":method});edit(cid,mid,f"حول على الرقم ده:\n{VOD if data=='topup_vod' else ETS}\n\nاكتب المبلغ اللي عايز تشحنه بـ {method}:")
 elif data=="confirm_order":
  st=get_state(uid)
  if st.get("step")!="order_confirm": edit(cid,mid,"الطلب انتهى.");return
  s=next((x for x in get_services() if x["id"]==st["sid"]),None)
  if not s or s.get("hidden"): edit(cid,mid,"الخدمة مش موجودة.");return
  total=round(s["price"]*st["qty"]/1000,2);u=get_user(uid);avail=u["topup"]
  if avail<total: edit(cid,mid,f"❌ رصيدك مش كافي.\nالمتاح: {esc(avail)} ج\nالمطلوب: {esc(total)} ج");return
  u["topup"]-=total;u["held"]=u.get("held",0)+total;save_user(u);no=next_no();ord_obj={"no":no,"uid":uid,"sid":st["sid"],"name":s["name"],"link":st["link"],"qty":st["qty"],"total":total,"status":"pending"};lst=get_list("topreach:pending_orders");lst.append(ord_obj);save_list("topreach:pending_orders",lst);save_all_order(dict(ord_obj));clear_state(uid);edit(cid,mid,f"⏳ <b>تم استلام طلبك #{no} وهو في انتظار تأكيد الأدمن</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج اتحجزت من رصيدك");send(ADMIN_ID,f"📦 <b>طلب تزويد جديد #{no}</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 {esc(st['qty'])}\n💰 {esc(total)} ج\n🆔 {esc(uid)}")
  for m in get_mods():
   if has_perm(m["id"],"orders"): send(m["id"],f"📦 <b>طلب جديد #{no}</b>\n🛒 {esc(s['name'])}\n🆔 {esc(uid)}")
 elif data=="cancel_order": clear_state(uid);edit(cid,mid,"❌ اتلغى الطلب.")
def handle_text(uid,cid,text):
 if text.startswith("/") or text in BOTTOM_TEXTS:
  clear_state(uid)
  if text.startswith("/admin"):
   if is_staff(uid): admin_panel(cid,uid)
   else: send(cid,"❌ انت مش أدمن ولا مشرف.")
   return
  if text.startswith("/start"): send(cid,"👋 أهلاً بيك في TopReach",bottom=True);return
  if text.startswith("/wipe") or text.startswith("/reset"):
   if is_admin(uid): wipe_all();send(cid,"✅ اتمسح كل حاجة.")
   else: send(cid,"❌ انت مش أدمن.")
   return
 if text in ("🏠 القائمة","القائمة","🚀 خدمات التزويد","خدمات التزويد"):
  kb=plats_kb()
  if not kb: send(cid,"🛒 <b>المتجر فاضي</b>");return
  send(cid,"🚀 <b>خدمات التزويد - اختر المنصة:</b>",kb);return
 if text in ("💰 شحن رصيد","شحن رصيد"): send(cid,"💰 <b>شحن رصيد</b>",[[{"text":"🟣 فودافون كاش","callback_data":"topup_vod"},{"text":"🟢 اتصالات كاش","callback_data":"topup_ets"}]]);return
 if text in ("👤 حسابي","حسابي"):
  u=get_user(uid);send(cid,f"👤 <b>حسابك</b>\n🆔 {esc(uid)}\n💰 <b>رصيدك:</b> {esc(u['topup'])} ج\n\nتقدر تشتري بيه أي خدمة من خدمات التزويد");return
 if text in ("📋 طلباتي","طلباتي"):
  u=get_user(uid);po=[x for x in get_list("topreach:pending_orders") if str(x["uid"])==str(uid)];txt=""
  if po: txt+="⏳ <b>طلبات معلقة:</b>\n"+"\n".join([f"- #{esc(x.get('no'))} {esc(x['name'])} - {esc(x['total'])} ج (محجوز)" for x in po])+"\n\n"
  if not u["orders"] and not po: txt="📦 مفيش طلبات."
  elif u["orders"]: txt+="✅ <b>طلبات مكتملة:</b>\n"+"\n".join([f"- #{esc(o.get('no'))} {esc(o['name'])} - {esc(o['total'])} ج" for o in u["orders"]])
  send(cid,txt);return
 if text in ("🆘 الدعم","الدعم"): send(cid,f"🆘 الدعم: {SUPPORT}");return
 st=get_state(uid);step=st.get("step")
 if not step: send(cid,"استخدم القائمة بالأسفل.",bottom=True);return
 if step=="add_mod_id":
  t=text.strip()
  if not t.isdigit(): send(cid,"ابعت ID رقم بس.");return
  if is_admin(t) or get_mod(t): send(cid,"ده موجود أصلاً كأدمن أو مشرف.");return
  st={"step":"add_mod_perms","mod_id":t,"perms":[]};save_state(uid,st);send(cid,f"👤 اختار صلاحيات المشرف {t}:\nدوس على كل صلاحية عشان تفعلها، وبعدين دوس حفظ:",[[{"text":f"{'✅' if p in [] else '❌'} {label}","callback_data":f"mod_toggle:{p}"} for p,label in PERMS.items()],[{"text":"✅ حفظ","callback_data":"mod_save"}]);return
 if step in ("add_mod_perms","edit_mod_perms"):
  send(cid,"كمل من الزراير فوق، دوس حفظ.");return
 if step=="search_order_no":
  clear_state(uid)
  try: num=int(text.replace("#","").strip())
  except: send(cid,"اكتب رقم صحيح.");return
  found=None;is_top=False
  for lst in [get_list("topreach:pending_orders"),get_list("topreach:all_orders")]:
   for x in lst:
    if int(x.get("no",-1))==num: found=x;is_top=False;break
   if found: break
  if not found:
   for lst in [get_list("topreach:pending_topup"),get_list("topreach:all_topups")]:
    for x in lst:
     if int(x.get("no",-1))==num: found=x;is_top=True;break
    if found: break
  if not found: send(cid,f"❌ مفيش طلب أو شحن برقم #{num}");return
  if is_top: send(cid,fmt_full_topup(found))
  else: send(cid,fmt_full_order(found))
  return
 if step=="cat_add_name":
  nn=text.strip()
  if find_plat(nn,True): send(cid,"❌ المنصة دي موجودة اصلا.");return
  dele=get_deleted()
  if nn in dele: dele.remove(nn);save_deleted(dele)
  st["plat_name"]=nn;st["step"]="cat_add_emoji";save_state(uid,st);send(cid,"ابعت ايموجي المنصة:");return
 if step=="cat_add_emoji":
  cc=get_custom();cc[st.get("plat_name","منصة")]=text.strip();save_custom(cc);clear_state(uid);send(cid,f"✅ اتضافت منصة: {esc(text.strip())} {esc(st.get('plat_name'))}");return
 if step=="cat_rename":
  old=st.get("old");new=text.strip()
  if new.lower()!=old.lower() and find_plat(new,True): send(cid,"❌ المنصة دي موجودة اصلا.");return
  servs=get_services()
  for s in servs:
   if s["platform"]==old: s["platform"]=new
  save_services(servs);cc=get_custom()
  if old in cc: cc[new]=cc.pop(old);save_custom(cc)
  hid=get_hidden()
  if old in hid: hid.remove(old);hid.append(new);save_hidden(hid)
  dele=get_deleted()
  if old not in dele: dele.append(old);save_deleted(dele)
  if new in dele: dele.remove(new);save_deleted(dele)
  clear_state(uid);send(cid,f"✅ اتعدلت من {esc(old)} لـ {esc(new)}");return
 if step=="cat_emoji_edit":
  cc=get_custom();cc[st.get("plat")]=text.strip();save_custom(cc);clear_state(uid);send(cid,f"✅ اتعدل الايموجي لـ {esc(text.strip())}");return
 if step in ("edit_price","edit_desc"):
  sid=st.get("sid");servs=get_services();s=next((x for x in servs if x["id"]==sid),None)
  if not s: send(cid,"الخدمة مش موجودة.");clear_state(uid);return
  if step=="edit_price":
   v=valid_amount(text)
   if v is None: send(cid,"اكتب رقم أكبر من صفر");return
   s["price"]=v
  else: s["desc"]=text.strip()[:500]
  save_services(servs);clear_state(uid);send(cid,f"✅ اتعدلت: {esc(s['name'])}");return
 if step=="search_user":
  target=text.strip();u=get_user(target) if target.isdigit() else None;clear_state(uid)
  if u: send(cid,f"👤 <b>مستخدم {esc(target)}</b>\n💰 رصيده: {esc(u['topup'])} ج")
  else: send(cid,f"مفيش مستخدم {esc(target)}")
  return
 if step=="topup_amount":
  amt=valid_amount(text)
  if amt is None: send(cid,"اكتب مبلغ أكبر من صفر");return
  st["amount"]=amt;st["step"]="topup_proof";save_state(uid,st);num=VOD if st["method"]=="فودافون كاش" else ETS;send(cid,f"حول {esc(amt)} ج على الرقم ده:\n{num}\n\nبعد ما تحول، هتجيلك رسالة فيها رقم العملية، انسخه وابعته هنا:")
 elif step=="topup_proof":
  no=next_no();tobj={"no":no,"uid":uid,"amount":st["amount"],"method":st["method"],"proof":text[:100],"status":"pending"};lst=get_list("topreach:pending_topup");lst.append(tobj);save_list("topreach:pending_topup",lst);save_all_topup(dict(tobj));clear_state(uid);send(cid,f"⏳ اتبعت للأدمن وفي انتظار التأكيد - شحن #{no}\n\nلو مستعجل تواصل مع الدعم: {SUPPORT}");send(ADMIN_ID,f"💰 شحن جديد #{no}\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج\nالطريقة: {esc(st['method'])}\nإثبات: {esc(text[:100])}")
  for m in get_mods():
   if has_perm(m["id"],"topups"): send(m["id"],f"💰 شحن جديد #{no}\nمن: {esc(uid)}\nالمبلغ: {esc(st['amount'])} ج")
 elif step=="order_link":
  if not text.strip().startswith("https://"): send(cid,"❌ ابعت لينك صح يبدأ بـ https://\n\nمثال:\nhttps://example.com/username");return
  st["link"]=text.strip();st["step"]="order_qty";save_state(uid,st);s=next((x for x in get_services() if x["id"]==st["sid"]),None);send(cid,f"✅ تمام.\n\nاكتب الكمية (من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}):")
 elif step=="order_qty":
  try: qty=int(float(text.strip()))
  except: send(cid,"اكتب رقم صحيح للكمية");return
  s=next((x for x in get_services() if x["id"]==st["sid"]),None)
  if not s: send(cid,"الخدمة مش موجودة.");clear_state(uid);return
  if qty<s.get("min",1) or qty>s.get("max",100000): send(cid,f"❌ الكمية لازم تكون من {esc(s.get('min',1))} لـ {esc(s.get('max',100000))}");return
  total=round(s["price"]*qty/1000,2);st["qty"]=qty;st["step"]="order_confirm";save_state(uid,st);send(cid,f"📋 <b>تأكيد الطلب</b>\n\n🛒 {esc(s['name'])}\n🔗 {esc(st['link'])}\n📊 الكمية: {esc(qty)}\n💰 الإجمالي: {esc(total)} ج",[[{"text":"✅ تأكيد","callback_data":"confirm_order"},{"text":"❌ إلغاء","callback_data":"cancel_order"}]])
 elif step=="add_name": st["name"]=text.strip()[:80];st["step"]="add_platform";save_state(uid,st);send(cid,"ابعت اسم المنصة بالانجليزي؟ مثال: "+"Insta"+"gram")
 elif step=="add_platform":
  found=find_plat(text,True)
  if not found: send(cid,"❌ مفيش منصة بالاسم ده. اعمل المنصة الأول من إدارة المنصات، بعدين ارجع ضيف الخدمة.");return
  st["platform"]=found;st["step"]="add_sub";save_state(uid,st);send(cid,"ابعت اسم القسم؟ مثال: متابعين / لايكات / مشاهدات")
 elif step=="add_sub": st["sub"]=clean_text(text)[:40];st["step"]="add_price";save_state(uid,st);send(cid,"ابعت السعر لكل 1000:")
 elif step=="add_price":
  v=valid_amount(text)
  if v is None: send(cid,"اكتب رقم أكبر من صفر");return
  st["price"]=v;st["step"]="add_min";save_state(uid,st);send(cid,"ابعت أقل كمية؟ مثال: 100")
 elif step=="add_min":
  v=valid_amount(text)
  if v is None: send(cid,"اكتب رقم أكبر من صفر");return
  st["min"]=int(v);st["step"]="add_max";save_state(uid,st);send(cid,"ابعت أكبر كمية؟ مثال: 100000")
 elif step=="add_max":
  v=valid_amount(text)
  if v is None: send(cid,"اكتب رقم أكبر من صفر");return
  st["max"]=int(v);st["step"]="add_desc";save_state(uid,st);send(cid,"ابعت الوصف:")
 elif step=="add_desc":
  servs=get_services();nid=str(len(servs)+1000);pl=find_plat(st.get("platform",""),True) or st.get("platform","Insta"+"gram");servs.append({"id":nid,"name":st["name"],"platform":pl,"sub":st["sub"],"price":st["price"],"min":st["min"],"max":st["max"],"desc":text.strip()[:500],"hidden":False});save_services(servs);clear_state(uid);send(cid,f"✅ اتحفظت: {esc(st['name'])} - {esc(st['price'])} ج / 1000 في {esc(pl)} - {esc(st['sub'])}")
