import os,json,requests,html,time,hmac
from flask import Flask,request,jsonify
app=Flask(__name__)
BOT_TOKEN=os.environ.get("BOT_TOKEN","")
ADMIN_ID=os.environ.get("ADMIN_ID","")
UPSTASH_URL=os.environ.get("UPSTASH_REDIS_REST_URL","")
UPSTASH_TOKEN=os.environ.get("UPSTASH_REDIS_REST_TOKEN","")
WEBHOOK_SECRET=os.environ.get("WEBHOOK_SECRET","")
SUPPORT="@hamedanany"
API="https://api.tele"+"gram.org/bot"+BOT_TOKEN
VOD="01001399284"
ETS="01116335907"
MEM={};RATE={};DOWN=False
try:
 from upstash_redis import Redis
 redis=Redis(url=UPSTASH_URL,token=UPSTASH_TOKEN) if UPSTASH_URL and UPSTASH_TOKEN else None
except: redis=None
KNOWN=["Insta"+"gram","Tik"+"Tok","Face"+"book","You"+"Tube","Tele"+"gram","Whats"+"App","X","Spot"+"ify","Kw"+"ai","Snap"+"chat","Thre"+"ads"]
def clean_cat(r):
 if r is None: return ""
 s=str(r).strip()
 if not s: return s
 if "entity" in s or "【" in s or "¦" in s:
  lo=s.lower()
  for k in KNOWN:
   if k.lower() in lo: return k
  return s.replace("¦"," ").replace("entity-","").strip()
 for k in KNOWN:
  if s.lower()==k.lower(): return k
 return s
def clean_sub(r):
 s=str(r).strip() if r is not None else ""
 return s if s else "عام"
def is_admin(u): return str(ADMIN_ID)!="" and str(u)==str(ADMIN_ID)
def esc(s): return html.escape(str(s),quote=False) if s is not None else ""
def v_amt(x):
 try:
  v=float(x);return v if v>0 else None
 except: return None
def v_int(x):
 try:
  v=int(float(x));return v if v>0 else None
 except: return None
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
def wipe():
 db_set("boost:services",[]);db_set("boost:custom_cats",{});db_set("boost:hidden_cats",[]);db_set("boost:deleted_cats",[]);db_set("boost:orders",[]);db_set("boost:topups",[]);db_set("boost:users",{});db_set("boost:subcats",{})
EMO={"Insta"+"gram":"📸","Tik"+"Tok":"🎶","Face"+"book":"👥","You"+"Tube":"▶","Tele"+"gram":"✈","Whats"+"App":"💬","X":"𝕏","Spot"+"ify":"🎵","Kw"+"ai":"🎬","Snap"+"chat":"👻","Thre"+"ads":"🧵"}
DEF={"Face"+"book":["زيادة متابعين","زيادة لايكات","زيادة ريأكت","زيادة مشاهدات","زيادة تعليقات","زيادة مشاركات"],"Insta"+"gram":["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات","زيادة حفظ"],"Tik"+"Tok":["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات"],"You"+"Tube":["زيادة مشتركين","زيادة مشاهدات","زيادة لايكات","زيادة تعليقات"],"Tele"+"gram":["زيادة اعضاء","زيادة مشاهدات","زيادة ريأكت"],"Whats"+"App":["زيادة اعضاء قناة","زيادة مشاهدات"],"X":["زيادة متابعين","زيادة لايكات","زيادة ريتويت"],"Spot"+"ify":["زيادة مستمعين","زيادة متابعين","زيادة تشغيل"],"Kw"+"ai":["زيادة متابعين","زيادة لايكات","زيادة مشاهدات"],"Snap"+"chat":["زيادة متابعين","زيادة مشاهدات"],"Thre"+"ads":["زيادة متابعين","زيادة لايكات","زيادة ردود"]}
def get_services():
 p=db_get("boost:services",[])
 if not isinstance(p,list): return []
 o=[]
 for x in p:
  if not isinstance(x,dict): continue
  if x.get("cat") and x.get("name"):
   c=clean_cat(x.get("cat"))
   if not c: continue
   x["cat"]=c;x["subcat"]=clean_sub(x.get("subcat"))
   if "active" not in x: x["active"]=True
   if "min" not in x: x["min"]=100
   if "max" not in x: x["max"]=10000
   o.append(x)
 return o
def save_services(p): db_set("boost:services",p)
def get_hidden():
 v=db_get("boost:hidden_cats",[])
 if not isinstance(v,list): return []
 o=[]
 for x in v:
  c=clean_cat(x)
  if c and c not in o and "entity" not in str(x): o.append(c)
 return o
def save_hidden(v): db_set("boost:hidden_cats",v)
def get_custom():
 v=db_get("boost:custom_cats",{})
 if not isinstance(v,dict): return {}
 o={}
 for k,val in v.items():
  if "entity" in str(k) or "【" in str(k): continue
  ck=clean_cat(k)
  if ck: o[ck]=val
 return o
def save_custom(v): db_set("boost:custom_cats",v)
def get_deleted():
 v=db_get("boost:deleted_cats",[])
 if not isinstance(v,list): return []
 o=[]
 for x in v:
  c=clean_cat(x)
  if c and c not in o: o.append(c)
 return o
def save_deleted(v): db_set("boost:deleted_cats",v)
def cat_emoji(c):
 cc=get_custom();c=clean_cat(c)
 return cc.get(c,EMO.get(c,"📦"))
def get_all_cats():
 cats=[]
 for c in EMO.keys():
  cc=clean_cat(c)
  if cc not in cats: cats.append(cc)
 for p in get_services():
  cc=clean_cat(p["cat"])
  if cc not in cats: cats.append(cc)
 for c in get_custom():
  cc=clean_cat(c)
  if cc not in cats: cats.append(cc)
 d=get_deleted()
 return [c for c in cats if c not in d and "entity" not in c and "【" not in c]
def find_cat(raw,inc=False):
 if not raw: return None
 t=str(raw).strip();lo=t.lower()
 mp={"tik"+"tok":"Tik"+"Tok","insta"+"gram":"Insta"+"gram","face"+"book":"Face"+"book","you"+"tube":"You"+"Tube","tele"+"gram":"Tele"+"gram","whats"+"app":"Whats"+"App","spot"+"ify":"Spot"+"ify","kw"+"ai":"Kw"+"ai","snap"+"chat":"Snap"+"chat","thre"+"ads":"Thre"+"ads","x":"X","انستا":"Insta"+"gram","انستجرام":"Insta"+"gram","فيسبوك":"Face"+"book","فيس":"Face"+"book","يوتيوب":"You"+"Tube","تيليجرام":"Tele"+"gram","تليجرام":"Tele"+"gram","واتساب":"Whats"+"App","تويتر":"X","سبوتيفاي":"Spot"+"ify","كواي":"Kw"+"ai","سناب":"Snap"+"chat","ثريدز":"Thre"+"ads"}
 can=mp.get(lo,t);hid=[] if inc else get_hidden()
 for c in get_all_cats():
  if c in hid: continue
  if c.lower()==lo or c.lower()==can.lower(): return c
 return None
def get_subs_data():
 v=db_get("boost:subcats",{})
 if not isinstance(v,dict): return {}
 o={}
 for k,val in v.items():
  if "entity" in str(k) or "【" in str(k): continue
  ck=clean_cat(k)
  if ck: o[ck]=val
 return o
def save_subs_data(v): db_set("boost:subcats",v)
def get_subs(cat):
 cat=clean_cat(cat);data=get_subs_data();lst=[]
 if cat in data and isinstance(data[cat],list) and len(data[cat])>0:
  for x in data[cat]:
   if isinstance(x,str): lst.append({"name":clean_sub(x),"emoji":"","hidden":False})
   elif isinstance(x,dict) and "name" in x:
    x.setdefault("hidden",False);x.setdefault("emoji","");x["name"]=clean_sub(x["name"]);lst.append(x)
 elif cat in DEF: lst=[{"name":n,"emoji":"","hidden":False} for n in DEF[cat]]
 else: lst=[{"name":"عام","emoji":"","hidden":False}]
 names=[s["name"] for s in lst]
 for p in get_services():
  if p["cat"]==cat:
   sc=clean_sub(p.get("subcat") or "عام")
   if sc not in names: lst.append({"name":sc,"emoji":"","hidden":False});names.append(sc)
 data[cat]=lst;save_subs_data(data);return lst
def find_sub(cat,name):
 if not name: return None
 lo=str(name).strip().lower()
 for s in get_subs(cat):
  if s["name"].lower()==lo: return s["name"]
 return None
def get_state(u):
 s=db_get(f"boost:state:{u}",{});return s if isinstance(s,dict) else {}
def save_state(u,s): db_set(f"boost:state:{u}",s)
def clear_state(u): db_set(f"boost:state:{u}",{})
def get_orders():
 v=db_get("boost:orders",[]);return v if isinstance(v,list) else []
def save_orders(v): db_set("boost:orders",v)
def get_bal(u):
 v=db_get(f"boost:bal:{u}",0)
 try: return float(v)
 except: return 0
def set_bal(u,v): db_set(f"boost:bal:{u}",float(v))
def add_bal(u,a):
 nb=get_bal(u)+float(a);set_bal(u,nb);return nb
def get_tops():
 v=db_get("boost:topups",[]);return v if isinstance(v,list) else []
def save_tops(v): db_set("boost:topups",v)
def get_users():
 v=db_get("boost:users",{});return v if isinstance(v,dict) else {}
def save_users(v): db_set("boost:users",v)
def reg(u,un="",fn=""):
 users=get_users();u=str(u)
 if u not in users: users[u]={"username":un or "","name":fn or "","joined":time.strftime("%Y-%m-%d")};save_users(users)
 elif un and users[u].get("username")!=un: users[u]["username"]=un;save_users(users)
def fix_corrupted():
 try:
  sv=db_get("boost:services",[]);ns=[]
  for s in sv:
   if not isinstance(s,dict): continue
   cat=str(s.get("cat",""))
   if "entity" in cat or "【" in cat or "¦" in cat: continue
   s["cat"]=clean_cat(cat);s["subcat"]=clean_sub(s.get("subcat"));ns.append(s)
  db_set("boost:services",ns)
  cu=db_get("boost:custom_cats",{})
  if isinstance(cu,dict):
   nc={}
   for k,v in cu.items():
    if "entity" in str(k) or "【" in str(k): continue
    nc[clean_cat(k)]=v
   db_set("boost:custom_cats",nc)
  sb=db_get("boost:subcats",{})
  if isinstance(sb,dict):
   nsub={}
   for k,v in sb.items():
    if "entity" in str(k) or "【" in str(k): continue
    nsub[clean_cat(k)]=v
   db_set("boost:subcats",nsub)
  for key in ["boost:hidden_cats","boost:deleted_cats"]:
   lst=db_get(key,[])
   if isinstance(lst,list):
    nl=[]
    for x in lst:
     if "entity" in str(x) or "【" in str(x): continue
     cx=clean_cat(x)
     if cx not in nl: nl.append(cx)
    db_set(key,nl)
 except Exception as e: print("fix",e)
def tg(m,d):
 try: requests.post(f"{API}/{m}",json=d,timeout=10)
 except: pass
BOTTOM={"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}
def send(cid,text,kb=None,bottom=False):
 d={"chat_id":cid,"text":text,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 if bottom: d["reply_markup"]=BOTTOM
 tg("sendMessage",d)
def edit(cid,mid,text,kb=None):
 d={"chat_id":cid,"message_id":mid,"text":text,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 tg("editMessageText",d)
def cats_kb():
 prods=[x for x in get_services() if x.get("active",True)];cats=[];hid=get_hidden()
 for p in prods:
  cc=clean_cat(p["cat"])
  if cc not in cats and cc not in hid: cats.append(cc)
 for c in get_custom():
  cc=clean_cat(c)
  if cc not in cats and cc not in hid:
   if len([x for x in prods if clean_cat(x["cat"])==cc])>0: cats.append(cc)
 if not cats:
  for c in get_all_cats():
   if c not in hid: cats.append(c)
 kb=[];row=[]
 for c in cats:
  cnt=len([x for x in prods if clean_cat(x["cat"])==c])
  row.append({"text":f"{cat_emoji(c)} {c} ({cnt})","callback_data":f"cat:{c}"})
  if len(row)==2: kb.append(row);row=[]
 if row: kb.append(row)
 return kb
def subs_kb(cat):
 cat=clean_cat(cat);prods=[x for x in get_services() if clean_cat(x["cat"])==cat and x.get("active",True)];kb=[]
 for s in get_subs(cat):
  if s.get("hidden"): continue
  cnt=len([x for x in prods if (x.get("subcat") or "عام")==s["name"]])
  kb.append([{"text":f"{s.get('emoji') or '📌'} {s['name']} ({cnt})","callback_data":f"sub:{cat}|{s['name']}"}])
 kb.append([{"text":"⬅ المنصات","callback_data":"menu_shop"}]);return kb
def serv_kb(cat,sub):
 cat=clean_cat(cat);kb=[]
 for p in [x for x in get_services() if clean_cat(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active",True)]:
  kb.append([{"text":f"{cat_emoji(cat)} {esc(p['name'])} - {esc(p['price'])} ج / 1000","callback_data":f"prod:{p['id']}"}])
 kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"cat:{cat}"}]);return kb
def card(p,adm=False):
 st="🟢 شغالة" if p.get("active",True) else "🔴 واقفة"
 ai=f"\n🆔 {esc(p['id'])}" if adm else ""
 return f"━━━━━━━━━━━━━━\n{esc(cat_emoji(p['cat']))} <b>{esc(p['name'])}</b>\n━━━━━━━━━━━━━━\n\n💰 <b>السعر لكل 1000:</b> {esc(p['price'])} ج\n📦 <b>اقل كمية:</b> {esc(p['min'])} | <b>اكبر كمية:</b> {esc(p['max'])}\n📂 <b>المنصة:</b> {esc(p['cat'])} | {st}{ai}\n📁 <b>القسم الفرعي:</b> {esc(p.get('subcat') or 'عام')}\n\n📝 <b>الوصف:</b>\n{esc(p.get('desc',''))}\n\n⚠ <b>تنبيه:</b> التنفيذ يدوي خلال 24 ساعة بعد تأكيد الدفع."
def topup_amt_kb(): return [[{"text":"50 ج","callback_data":"topup_amt:50"},{"text":"100 ج","callback_data":"topup_amt:100"}],[{"text":"200 ج","callback_data":"topup_amt:200"},{"text":"500 ج","callback_data":"topup_amt:500"}],[{"text":"1000 ج","callback_data":"topup_amt:1000"},{"text":"✏ مبلغ تاني","callback_data":"topup_custom"}],[{"text":"❌ الغاء","callback_data":"topup_cancel"}]]
def topup_pay_kb(): return [[{"text":"🟣 فودافون كاش","callback_data":"topup_pay_vod"}],[{"text":"🟢 اتصالات كاش","callback_data":"topup_pay_ets"}],[{"text":"⬅ رجوع","callback_data":"topup_start"}]]
def admin_panel(cid,mid=None):
 bal=get_bal(cid) if False else 0
 txt=f"<b>🛠 لوحة الادمن</b>\n\nاختر اللي عايز تديره:"
 kb=[[{"text":"📂 المنصات","callback_data":"admin_cats"}],[{"text":"📦 ادارة الخدمات","callback_data":"admin_manage"}],[{"text":"📋 الطلبات المعلقة","callback_data":"admin_orders"}],[{"text":"💰 طلبات الشحن","callback_data":"admin_topups"}],[{"text":"👥 المستخدمين","callback_data":"admin_users"}],[{"text":"🧹 تنظيف الاقسام البايظة","callback_data":"admin_clean"}],[{"text":"🗑 مسح كل حاجة","callback_data":"admin_wipe"}]]
 if mid: edit(cid,mid,txt,kb)
 else: send(cid,txt,kb)
@app.route("/",methods=["GET","POST"])
@app.route("/webhook",methods=["GET","POST"])
@app.route("/api/index",methods=["GET","POST"])
def webhook():
 if request.method=="GET": return jsonify({"ok":True})
 if WEBHOOK_SECRET:
  got=request.headers.get("X-Tele"+"gram-Bot-Api-Secret-Token","")
  if not hmac.compare_digest(got,WEBHOOK_SECRET): return jsonify({"ok":False}),403
 upd=request.get_json(force=True,silent=True) or {}
 try: handle(upd)
 except Exception as e:
  print("ERR",e)
  try:
   if "message" in upd: send(upd["message"]["chat"]["id"],"حصلت مشكلة، جرب تاني")
   if "callback_query" in upd: send(upd["callback_query"]["message"]["chat"]["id"],"حصلت مشكلة، جرب تاني")
  except: pass
 return jsonify({"ok":True})
def handle(upd):
 fix_corrupted()
 if "callback_query" in upd:
  q=upd["callback_query"];uid=str(q["from"]["id"]);data=q.get("data","");cid=q["message"]["chat"]["id"];mid=q["message"]["message_id"]
  if "entity" in data or "【" in data:
   edit(cid,mid,"القسم ده بايظ، اتمسح. جرب تاني من القائمة.",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if not check_rate(uid) and False: pass
  if data=="menu_home":
   bal=get_bal(uid)
   txt=f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
   kb=[[{"text":"🚀 خدمات التزويد","callback_data":"menu_shop"}],[{"text":"💰 شحن رصيد","callback_data":"topup_start"}],[{"text":"📋 طلباتي","callback_data":"my_orders"}],[{"text":"👤 حسابي","callback_data":"my_account"}]]
   edit(cid,mid,txt,kb);return
  if data=="menu_shop":
   kb=cats_kb()
   if not kb: edit(cid,mid,"لسه مفيش خدمات. الادمن هيضيف قريب.",[[{"text":"⬅ القائمة","callback_data":"menu_home"}]]);return
   kb.append([{"text":"⬅ القائمة","callback_data":"menu_home"}]);edit(cid,mid,"📂 <b>اختر المنصة:</b>",kb);return
  if data.startswith("cat:"):
   cat=find_cat(data[4:],True)
   if not cat: edit(cid,mid,"المنصة دي مش موجودة.",[[{"text":"⬅ المنصات","callback_data":"menu_shop"}]]);return
   edit(cid,mid,f"📁 <b>{esc(cat)}</b>\n\nاختر القسم الفرعي:",subs_kb(cat));return
  if data.startswith("sub:"):
   parts=data[4:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: edit(cid,mid,"القسم مش موجود.",[[{"text":"⬅ المنصات","callback_data":"menu_shop"}]]);return
   kb=serv_kb(cat,sub)
   if len(kb)<=1: edit(cid,mid,f"لسه مفيش خدمات في {esc(sub)}.",[[{"text":"⬅ الاقسام","callback_data":f"cat:{cat}"}]]);return
   edit(cid,mid,f"📦 <b>{esc(cat)} - {esc(sub)}</b>\n\nاختر الخدمة:",kb);return
  if data.startswith("prod:"):
   pid=data[5:];prods=get_services();p=next((x for x in prods if str(x["id"])==pid),None)
   if not p: edit(cid,mid,"الخدمة مش موجودة.",[[{"text":"⬅ المنصات","callback_data":"menu_shop"}]]);return
   save_state(uid,{"step":"order_qty","prod":pid})
   edit(cid,mid,card(p)+"\n\n✏ <b>ابعت الكمية المطلوبة:</b>",[[{"text":"❌ الغاء","callback_data":"order_cancel"}]]);return
  if data=="order_cancel": clear_state(uid);edit(cid,mid,"اتلغى.",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if data.startswith("order_pay_"):
   st=get_state(uid)
   if st.get("step")!="order_choose_pay": return
   prod=next((x for x in get_services() if str(x["id"])==str(st.get("prod"))),None)
   if not prod: return
   qty=st.get("qty",0);total=round(float(prod["price"])*qty/1000,2)
   if data=="order_pay_balance":
    if get_bal(uid)<total: edit(cid,mid,f"رصيدك مش كافي. محتاج {total} ج ورصيدك {get_bal(uid)} ج.",[[{"text":"💰 شحن رصيد","callback_data":"topup_start"}]]);return
    set_bal(uid,get_bal(uid)-total)
    orders=get_orders();oid=len(orders)+1
    orders.append({"id":oid,"user":uid,"prod":prod["name"],"cat":prod["cat"],"subcat":prod.get("subcat"),"qty":qty,"link":st.get("link"),"total":total,"pay":"balance","status":"pending_admin","time":time.strftime("%Y-%m-%d %H:%M")});save_orders(orders);clear_state(uid)
    edit(cid,mid,f"✅ طلبك اتسجل!\n\n🆔 رقم الطلب: {oid}\n📦 {esc(prod['name'])}\n🔢 الكمية: {qty}\n💰 اتخصم من رصيدك: {total} ج\n⏳ الحالة: بانتظار تأكيد الادمن",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]])
    if ADMIN_ID: send(ADMIN_ID,f"🔔 طلب جديد #{oid}\n👤 {uid}\n📦 {esc(prod['name'])}\n🔢 {qty}\n🔗 {esc(st.get('link'))}\n💰 {total} ج - من الرصيد",[[{"text":"📋 الطلبات","callback_data":"admin_orders"}]])
    return
   if data=="order_pay_cash":
    save_state(uid,{"step":"order_cash_method","prod":st.get("prod"),"qty":qty,"link":st.get("link"),"total":total})
    edit(cid,mid,f"💳 اختر طريقة الدفع لطلب {total} ج:",[[{"text":"🟣 فودافون كاش","callback_data":"pay_vod"}],[{"text":"🟢 اتصالات كاش","callback_data":"pay_ets"}],[{"text":"❌ الغاء","callback_data":"order_cancel"}]]);return
  if data in ["pay_vod","pay_ets"]:
   st=get_state(uid)
   if st.get("step")!="order_cash_method": return
   meth="فودافون كاش" if data=="pay_vod" else "اتصالات كاش";num=VOD if data=="pay_vod" else ETS
   save_state(uid,{"step":"order_proof","prod":st.get("prod"),"qty":st.get("qty"),"link":st.get("link"),"total":st.get("total"),"method":meth})
   edit(cid,mid,f"💳 <b>الدفع عن طريق {meth}</b>\n\n📱 حول {st.get('total')} ج على:\n<code>{num}</code>\n\nبعد التحويل ابعت صورة الايصال هنا او رقم العملية.",[[{"text":"❌ الغاء","callback_data":"order_cancel"}]]);return
  if data=="my_orders":
   orders=[x for x in get_orders() if str(x.get("user"))==uid]
   if not orders: edit(cid,mid,"لسه معملتش طلبات.",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
   txt="📋 <b>طلباتك:</b>\n\n"
   for o in orders[-10:]: txt+=f"#{o.get('id')} - {esc(o.get('prod'))} - {o.get('qty')} - {o.get('status')} - {o.get('total')} ج\n"
   edit(cid,mid,txt,[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if data=="my_account":
   bal=get_bal(uid);users=get_users();u=users.get(uid,{})
   edit(cid,mid,f"👤 <b>حسابي</b>\n\n🆔 {uid}\n👤 {esc(u.get('name',''))}\n💰 رصيدك: {bal} ج",[[{"text":"💰 شحن رصيد","callback_data":"topup_start"}],[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if data=="topup_start": edit(cid,mid,"💰 <b>شحن رصيد</b>\n\nاختر المبلغ:",topup_amt_kb());return
  if data=="topup_custom": save_state(uid,{"step":"topup_custom_amount"});edit(cid,mid,"✏ ابعت المبلغ اللي عايز تشحنه (رقم بس):",[[{"text":"❌ الغاء","callback_data":"topup_cancel"}]]);return
  if data=="topup_cancel": clear_state(uid);edit(cid,mid,"اتلغى.",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if data.startswith("topup_amt:"):
   a=v_amt(data.split(":")[1])
   if not a: return
   save_state(uid,{"step":"topup_choose_pay","amount":a});edit(cid,mid,f"💰 هتشحن <b>{a} ج</b>\n\nاختر طريقة الدفع:",topup_pay_kb());return
  if data in ["topup_pay_vod","topup_pay_ets"]:
   st=get_state(uid)
   if st.get("step")!="topup_choose_pay": return
   meth="فودافون كاش" if data=="topup_pay_vod" else "اتصالات كاش";num=VOD if data=="topup_pay_vod" else ETS;a=st.get("amount")
   save_state(uid,{"step":"topup_proof","amount":a,"method":meth})
   edit(cid,mid,f"💳 <b>شحن {a} ج عن طريق {meth}</b>\n\n📱 حول على:\n<code>{num}</code>\n\nبعد التحويل ابعت صورة الايصال هنا.",[[{"text":"❌ الغاء","callback_data":"topup_cancel"}]]);return
  if data=="my_topups":
   tops=[x for x in get_tops() if str(x.get("user"))==uid]
   if not tops: edit(cid,mid,"مفيش طلبات شحن.",[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
   txt="💰 <b>طلبات الشحن:</b>\n\n"
   for t in tops[-10:]: txt+=f"#{t.get('id')} - {t.get('amount')} ج - {t.get('status')} - {t.get('method')}\n"
   edit(cid,mid,txt,[[{"text":"🏠 القائمة","callback_data":"menu_home"}]]);return
  if data=="admin_clean": fix_corrupted();edit(cid,mid,"✅ اتنضف. الاقسام البايظة اتمسحت.",[[{"text":"🛠 الادمن","callback_data":"admin_back"}]]);return
  if data=="admin_back": admin_panel(cid,mid);return
  if data=="admin_cats":
   txt="📂 <b>المنصات:</b>\n\n";kb=[]
   for c in get_all_cats():
    hid="🔴 مخفية" if c in get_hidden() else "🟢 ظاهرة"
    txt+=f"{cat_emoji(c)} {c} - {hid}\n"
    kb.append([{"text":f"{cat_emoji(c)} {c}","callback_data":f"cat_view:{c}"}])
   kb.append([{"text":"➕ اضافة منصة","callback_data":"cat_add_new"}]);kb.append([{"text":"⬅ الادمن","callback_data":"admin_back"}]);edit(cid,mid,txt,kb);return
  if data.startswith("cat_view:"):
   cat=find_cat(data[9:],True)
   if not cat: return
   hid=cat in get_hidden();txt=f"📂 <b>{esc(cat)}</b>\n\nالحالة: {'مخفية' if hid else 'ظاهرة'}\n\nالاقسام الفرعية:\n"
   for s in get_subs(cat): txt+=f"- {s['name']} {'(مخفي)' if s.get('hidden') else ''}\n"
   kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"cat_toggle:{cat}"}],[{"text":"✏ تعديل الاسم","callback_data":f"cat_rename:{cat}"}],[{"text":"🎨 تعديل الايموجي","callback_data":f"cat_emoji:{cat}"}],[{"text":"📁 ادارة الاقسام الفرعية","callback_data":f"subcats_manage:{cat}"}],[{"text":"🗑 حذف المنصة","callback_data":f"cat_del:{cat}"}],[{"text":"⬅ المنصات","callback_data":"admin_cats"}]]
   edit(cid,mid,txt,kb);return
  if data.startswith("cat_toggle:"):
   cat=find_cat(data[11:],True)
   if not cat: return
   h=get_hidden()
   if cat in h: h.remove(cat)
   else: h.append(cat)
   save_hidden(h);edit(cid,mid,f"تم. {esc(cat)} بقت {'مخفية' if cat in h else 'ظاهرة'}.",[[{"text":"⬅ المنصة","callback_data":f"cat_view:{cat}"}]]);return
  if data.startswith("cat_del:"):
   cat=find_cat(data[8:],True)
   if not cat: return
   d=get_deleted();d.append(cat);save_deleted(d)
   h=get_hidden()
   if cat in h: h.remove(cat);save_hidden(h)
   prods=[x for x in get_services() if clean_cat(x["cat"])!=cat];save_services(prods)
   edit(cid,mid,f"✅ اتمسحت {esc(cat)}.",[[{"text":"⬅ المنصات","callback_data":"admin_cats"}]]);return
  if data.startswith("cat_rename:"):
   cat=find_cat(data[11:],True)
   if not cat: return
   save_state(uid,{"step":"cat_rename","old":cat});edit(cid,mid,f"✏ ابعت الاسم الجديد لـ {esc(cat)}:",[[{"text":"❌ الغاء","callback_data":f"cat_view:{cat}"}]]);return
  if data.startswith("cat_emoji:"):
   cat=find_cat(data[10:],True)
   if not cat: return
   save_state(uid,{"step":"cat_emoji_edit","cat":cat});edit(cid,mid,f"🎨 ابعت الايموجي الجديد لـ {esc(cat)}:",[[{"text":"❌ الغاء","callback_data":f"cat_view:{cat}"}]]);return
  if data=="cat_add_new": save_state(uid,{"step":"cat_add_name"});edit(cid,mid,"✏ ابعت اسم المنصة الجديدة:",[[{"text":"❌ الغاء","callback_data":"admin_cats"}]]);return
  if data.startswith("subcats_manage:"):
   cat=find_cat(data[15:],True)
   if not cat: return
   txt=f"📁 <b>اقسام {esc(cat)}:</b>\n\n";kb=[]
   for s in get_subs(cat):
    txt+=f"- {s['name']} {'(مخفي)' if s.get('hidden') else ''}\n"
    kb.append([{"text":f"{s['name']}","callback_data":f"subcat_view:{cat}|{s['name']}"}])
   kb.append([{"text":"➕ اضافة قسم","callback_data":f"subcat_add:{cat}"}]);kb.append([{"text":"⬅ المنصة","callback_data":f"cat_view:{cat}"}]);edit(cid,mid,txt,kb);return
  if data.startswith("subcat_view:"):
   parts=data[12:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   s=next((x for x in get_subs(cat) if x["name"]==sub),{"name":sub,"hidden":False})
   kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"subcat_toggle:{cat}|{sub}"}],[{"text":"✏ تعديل الاسم","callback_data":f"subcat_rename:{cat}|{sub}"}],[{"text":"🎨 تعديل الايموجي","callback_data":f"subcat_emoji:{cat}|{sub}"}],[{"text":"🗑 حذف القسم","callback_data":f"subcat_del:{cat}|{sub}"}],[{"text":"⬅ الاقسام","callback_data":f"subcats_manage:{cat}"}]]
   edit(cid,mid,f"📁 <b>{esc(sub)}</b> في {esc(cat)}\nالحالة: {'مخفي' if s.get('hidden') else 'ظاهر'}",kb);return
  if data.startswith("subcat_toggle:"):
   parts=data[14:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   d=get_subs_data();lst=d.get(cat,[])
   for x in lst:
    if isinstance(x,dict) and x.get("name")==sub: x["hidden"]=not x.get("hidden",False)
   d[cat]=lst;save_subs_data(d);edit(cid,mid,"تم.",[[{"text":"⬅ القسم","callback_data":f"subcat_view:{cat}|{sub}"}]]);return
  if data.startswith("subcat_del:"):
   parts=data[11:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   d=get_subs_data();lst=[x for x in d.get(cat,[]) if not (isinstance(x,dict) and x.get("name")==sub) and not (isinstance(x,str) and x==sub)];d[cat]=lst;save_subs_data(d)
   prods=[x for x in get_services() if not (clean_cat(x["cat"])==cat and (x.get("subcat") or "عام")==sub)];save_services(prods)
   edit(cid,mid,"✅ اتمسح القسم.",[[{"text":"⬅ الاقسام","callback_data":f"subcats_manage:{cat}"}]]);return
  if data.startswith("subcat_rename:"):
   parts=data[14:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   save_state(uid,{"step":"subcat_rename","cat":cat,"old":sub});edit(cid,mid,f"✏ ابعت الاسم الجديد لـ {esc(sub)}:",[[{"text":"❌ الغاء","callback_data":f"subcat_view:{cat}|{sub}"}]]);return
  if data.startswith("subcat_emoji:"):
   parts=data[13:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   save_state(uid,{"step":"subcat_emoji_edit","cat":cat,"sub":sub});edit(cid,mid,"🎨 ابعت الايموجي الجديد:",[[{"text":"❌ الغاء","callback_data":f"subcat_view:{cat}|{sub}"}]]);return
  if data.startswith("subcat_add:"):
   cat=find_cat(data[11:],True)
   if not cat: return
   save_state(uid,{"step":"subcat_add_name","cat":cat});edit(cid,mid,f"✏ ابعت اسم القسم الجديد في {esc(cat)}:",[[{"text":"❌ الغاء","callback_data":f"subcats_manage:{cat}"}]]);return
  if data=="admin_manage":
   kb=[]
   for c in get_all_cats(): kb.append([{"text":f"{cat_emoji(c)} {c}","callback_data":f"mcat:{c}"}])
   kb.append([{"text":"➕ اضافة خدمة جديدة","callback_data":"admin_add"}]);kb.append([{"text":"🔍 بحث برقم الطلب / الخدمة","callback_data":"admin_search"}]);kb.append([{"text":"⬅ الادمن","callback_data":"admin_back"}]);edit(cid,mid,"📦 <b>ادارة الخدمات</b>\n\nاختر المنصة:",kb);return
  if data.startswith("mcat:"):
   cat=find_cat(data[5:],True)
   if not cat: return
   kb=[]
   for s in get_subs(cat):
    if s.get("hidden"): continue
    kb.append([{"text":f"{s['name']}","callback_data":f"msub:{cat}|{s['name']}"}])
   kb.append([{"text":"⬅ الخدمات","callback_data":"admin_manage"}]);edit(cid,mid,f"📁 <b>{esc(cat)}</b>\n\nاختر القسم:",kb);return
  if data.startswith("msub:"):
   parts=data[5:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   kb=[]
   for p in [x for x in get_services() if clean_cat(x["cat"])==cat and (x.get("subcat") or "عام")==sub]:
    kb.append([{"text":f"{'🟢' if p.get('active',True) else '🔴'} {p['name']}","callback_data":f"mprod:{p['id']}"}])
   kb.append([{"text":"➕ اضافة خدمة هنا","callback_data":f"addsub:{cat}|{sub}"}]);kb.append([{"text":"⬅ الاقسام","callback_data":f"mcat:{cat}"}]);edit(cid,mid,f"📦 <b>{esc(cat)} - {esc(sub)}</b>",kb);return
  if data.startswith("mprod:"):
   pid=data[6:];p=next((x for x in get_services() if str(x["id"])==pid),None)
   if not p: return
   kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"mtoggle:{pid}"}],[{"text":"✏ تعديل السعر","callback_data":f"medit_price:{pid}"}],[{"text":"✏ تعديل اقل كمية","callback_data":f"medit_min:{pid}"}],[{"text":"✏ تعديل اكبر كمية","callback_data":f"medit_max:{pid}"}],[{"text":"✏ تعديل الاسم","callback_data":f"medit_name:{pid}"}],[{"text":"✏ تعديل الوصف","callback_data":f"medit_desc:{pid}"}],[{"text":"✏ تعديل القسم الفرعي","callback_data":f"medit_sub:{pid}"}],[{"text":"🗑 حذف","callback_data":f"mdel:{pid}"}],[{"text":"⬅ الخدمات","callback_data":f"msub:{p['cat']}|{p.get('subcat') or 'عام'}"}]]
   edit(cid,mid,card(p,True),kb);return
  if data.startswith("mtoggle:"):
   pid=data[8:];prods=get_services()
   for x in prods:
    if str(x["id"])==pid: x["active"]=not x.get("active",True)
   save_services(prods);edit(cid,mid,"تم.",[[{"text":"⬅ الخدمة","callback_data":f"mprod:{pid}"}]]);return
  if data.startswith("mdel:"):
   pid=data[5:];prods=[x for x in get_services() if str(x["id"])!=pid];save_services(prods);edit(cid,mid,"✅ اتمسحت.",[[{"text":"⬅ الخدمات","callback_data":"admin_manage"}]]);return
  if data.startswith("medit_"):
   parts=data[6:].split(":")
   if len(parts)!=2: return
   kind, pid=parts;save_state(uid,{"step":f"edit_{kind}","pid":pid});edit(cid,mid,"✏ ابعت القيمة الجديدة:",[[{"text":"❌ الغاء","callback_data":f"mprod:{pid}"}]]);return
  if data=="admin_search": save_state(uid,{"step":"search_order"});edit(cid,mid,"🔍 ابعت رقم الطلب او اسم الخدمة:",[[{"text":"❌ الغاء","callback_data":"admin_back"}]]);return
  if data=="admin_add": save_state(uid,{"step":"add_name"});edit(cid,mid,"✏ ابعت اسم الخدمة الجديدة:",[[{"text":"❌ الغاء","callback_data":"admin_manage"}]]);return
  if data.startswith("addsub:"):
   parts=data[7:].split("|")
   if len(parts)!=2: return
   cat=find_cat(parts[0],True);sub=find_sub(cat,parts[1]) if cat else None
   if not cat or not sub: return
   save_state(uid,{"step":"add_name","cat":cat,"subcat":sub});edit(cid,mid,f"✏ ابعت اسم الخدمة الجديدة في {esc(cat)} - {esc(sub)}:",[[{"text":"❌ الغاء","callback_data":f"msub:{cat}|{sub}"}]]);return
  if data=="admin_orders":
   orders=[x for x in get_orders() if x.get("status") in ["pending_admin","in_progress"]]
   if not orders: edit(cid,mid,"مفيش طلبات معلقة.",[[{"text":"⬅ الادمن","callback_data":"admin_back"}]]);return
   txt="📋 <b>الطلبات المعلقة:</b>\n\n";kb=[]
   for o in orders[-10:]:
    txt+=f"#{o.get('id')} - {esc(o.get('prod'))} - {o.get('qty')} - {o.get('status')} - {o.get('total')} ج - {o.get('user')}\n"
    kb.append([{"text":f"طلب #{o.get('id')}","callback_data":f"ao_view:{o.get('id')}"}])
   kb.append([{"text":"⬅ الادمن","callback_data":"admin_back"}]);edit(cid,mid,txt,kb);return
  if data.startswith("ao_view:"):
   oid=data[8:]
   o=next((x for x in get_orders() if str(x.get("id"))==oid),None)
   if not o: return
   txt=f"📋 <b>طلب #{o.get('id')}</b>\n\n📦 {esc(o.get('prod'))}\n🔢 الكمية: {o.get('qty')}\n🔗 {esc(o.get('link'))}\n💰 {o.get('total')} ج - {o.get('pay')}\n👤 {o.get('user')}\n⏳ {o.get('status')}"
   kb=[[{"text":"✅ قبول / بدء التنفيذ","callback_data":f"ao_ok:{oid}"}],[{"text":"✅ تم التنفيذ","callback_data":f"ao_done:{oid}"}],[{"text":"❌ رفض","callback_data":f"ao_no:{oid}"}],[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]
   edit(cid,mid,txt,kb);return
  if data.startswith("ao_ok:"):
   oid=data[6:];orders=get_orders()
   for o in orders:
    if str(o.get("id"))==oid: o["status"]="in_progress"
   save_orders(orders);edit(cid,mid,"✅ اتقبل وبدأ التنفيذ.",[[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]);return
  if data.startswith("ao_done:"):
   oid=data[8:];orders=get_orders()
   for o in orders:
    if str(o.get("id"))==oid: o["status"]="done"
   save_orders(orders);edit(cid,mid,"✅ اتنفذ.",[[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]);return
  if data.startswith("ao_no:"):
   oid=data[6:];orders=get_orders()
   for o in orders:
    if str(o.get("id"))==oid:
     o["status"]="rejected"
     if o.get("pay")=="balance": add_bal(o.get("user"),o.get("total",0))
   save_orders(orders);edit(cid,mid,"❌ اترفض ورجع الرصيد لو كان من الرصيد.",[[{"text":"⬅ الطلبات","callback_data":"admin_orders"}]]);return
  if data=="admin_topups":
   tops=[x for x in get_tops() if x.get("status")=="pending"]
   if not tops: edit(cid,mid,"مفيش طلبات شحن معلقة.",[[{"text":"⬅ الادمن","callback_data":"admin_back"}]]);return
   txt="💰 <b>طلبات الشحن:</b>\n\n";kb=[]
   for t in tops:
    txt+=f"#{t.get('id')} - {t.get('user')} - {t.get('amount')} ج - {t.get('method')}\n"
    kb.append([{"text":f"شحن #{t.get('id')}","callback_data":f"top_view:{t.get('id')}"}])
   kb.append([{"text":"⬅ الادمن","callback_data":"admin_back"}]);edit(cid,mid,txt,kb);return
  if data.startswith("top_view:"):
   tid=data[9:];t=next((x for x in get_tops() if str(x.get("id"))==tid),None)
   if not t: return
   txt=f"💰 <b>شحن #{t.get('id')}</b>\n\n👤 {t.get('user')}\n💰 {t.get('amount')} ج\n💳 {t.get('method')}\n📝 {esc(t.get('proof',''))}"
   kb=[[{"text":"✅ قبول","callback_data":f"top_ok:{tid}"}],[{"text":"❌ رفض","callback_data":f"top_no:{tid}"}],[{"text":"⬅ الشحن","callback_data":"admin_topups"}]]
   edit(cid,mid,txt,kb);return
  if data.startswith("top_ok:"):
   tid=data[7:];tops=get_tops()
   for t in tops:
    if str(t.get("id"))==tid:
     t["status"]="approved";add_bal(t.get("user"),t.get("amount",0))
     send(t.get("user"),f"✅ شحنك اتقبل! اتضاف {t.get('amount')} ج لرصيدك. رصيدك دلوقتي {get_bal(t.get('user'))} ج.")
   save_tops(tops);edit(cid,mid,"✅ اتقبل واتضاف الرصيد.",[[{"text":"⬅ الشحن","callback_data":"admin_topups"}]]);return
  if data.startswith("top_no:"):
   tid=data[7:];tops=get_tops()
   for t in tops:
    if str(t.get("id"))==tid: t["status"]="rejected"
   save_tops(tops);edit(cid,mid,"❌ اترفض.",[[{"text":"⬅ الشحن","callback_data":"admin_topups"}]]);return
  if data=="admin_users":
   users=get_users()
   if not users: edit(cid,mid,"مفيش مستخدمين.",[[{"text":"⬅ الادمن","callback_data":"admin_back"}]]);return
   txt="👥 <b>المستخدمين:</b>\n\n";kb=[]
   for uid2,info in list(users.items())[-10:]:
    txt+=f"{uid2} - @{info.get('username','')} - رصيد {get_bal(uid2)} ج\n"
    kb.append([{"text":f"{uid2}","callback_data":f"user_view:{uid2}"}])
   kb.append([{"text":"⬅ الادمن","callback_data":"admin_back"}]);edit(cid,mid,txt,kb);return
  if data.startswith("user_view:"):
   uid2=data[10:];users=get_users();info=users.get(uid2,{})
   txt=f"👤 <b>{uid2}</b>\n\n@{esc(info.get('username',''))}\nرصيد: {get_bal(uid2)} ج"
   kb=[[{"text":"➕ اضافة رصيد","callback_data":f"user_add:{uid2}"}],[{"text":"➖ خصم رصيد","callback_data":f"user_deduct:{uid2}"}],[{"text":"⬅ المستخدمين","callback_data":"admin_users"}]]
   edit(cid,mid,txt,kb);return
  if data.startswith("user_add:"):
   uid2=data[9:];save_state(uid,{"step":"admin_add_bal","target":uid2});edit(cid,mid,"✏ ابعت المبلغ اللي عايز تضيفه:",[[{"text":"❌ الغاء","callback_data":f"user_view:{uid2}"}]]);return
  if data.startswith("user_deduct:"):
   uid2=data[12:];save_state(uid,{"step":"admin_deduct_bal","target":uid2});edit(cid,mid,"✏ ابعت المبلغ اللي عايز تخصمه:",[[{"text":"❌ الغاء","callback_data":f"user_view:{uid2}"}]]);return
  if data=="admin_wipe": wipe();edit(cid,mid,"✅ اتمسح كل حاجة.",[[{"text":"⬅ الادمن","callback_data":"admin_back"}]]);return
  return
 if "message" in upd:
  m=upd["message"];uid=str(m["from"]["id"]);cid=m["chat"]["id"];text=(m.get("text") or "").strip()
  photo=m.get("photo")
  reg(uid,m["from"].get("username",""),m["from"].get("first_name",""))
  if not check_rate(uid) and False: pass
  if text=="/start" or text.startswith("/start"):
   bal=get_bal(uid)
   txt=f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
   send(cid,txt,[[{"text":"🚀 خدمات التزويد","callback_data":"menu_shop"}],[{"text":"💰 شحن رصيد","callback_data":"topup_start"}],[{"text":"📋 طلباتي","callback_data":"my_orders"}],[{"text":"👤 حسابي","callback_data":"my_account"}]],bottom=True);clear_state(uid);return
  if text=="/admin" or text=="/clean":
   if text=="/clean": fix_corrupted();send(cid,"✅ اتنضف.",bottom=True);return
   if not is_admin(uid): send(cid,"مش مسموح.",bottom=True);return
   admin_panel(cid);return
  if text=="🏠 القائمة":
   bal=get_bal(uid)
   txt=f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
   send(cid,txt,[[{"text":"🚀 خدمات التزويد","callback_data":"menu_shop"}],[{"text":"💰 شحن رصيد","callback_data":"topup_start"}],[{"text":"📋 طلباتي","callback_data":"my_orders"}],[{"text":"👤 حسابي","callback_data":"my_account"}]],bottom=True);return
  if text=="🚀 خدمات التزويد":
   kb=cats_kb()
   if not kb: send(cid,"لسه مفيش خدمات.",bottom=True);return
   kb.append([{"text":"⬅ القائمة","callback_data":"menu_home"}]);send(cid,"📂 <b>اختر المنصة:</b>",kb,bottom=True);return
  if text=="💰 شحن رصيد": send(cid,"💰 <b>شحن رصيد</b>\n\nاختر المبلغ:",topup_amt_kb(),bottom=True);return
  if text=="📋 طلباتي":
   orders=[x for x in get_orders() if str(x.get("user"))==uid]
   if not orders: send(cid,"لسه معملتش طلبات.",bottom=True);return
   txt="📋 <b>طلباتك:</b>\n\n"
   for o in orders[-10:]: txt+=f"#{o.get('id')} - {esc(o.get('prod'))} - {o.get('qty')} - {o.get('status')} - {o.get('total')} ج\n"
   send(cid,txt,bottom=True);return
  if text=="👤 حسابي":
   bal=get_bal(uid);send(cid,f"👤 <b>حسابي</b>\n\n💰 رصيدك: {bal} ج",[[{"text":"💰 شحن رصيد","callback_data":"topup_start"}]],bottom=True);return
  if text=="🆘 الدعم": send(cid,f"🆘 <b>الدعم</b>\n\nكلم الادمن: {SUPPORT}",bottom=True);return
  st=get_state(uid);step=st.get("step","")
  if photo:
   if step=="topup_proof":
    tops=get_tops();tid=len(tops)+1;tops.append({"id":tid,"user":uid,"amount":st.get("amount"),"method":st.get("method"),"proof":"صورة ايصال","status":"pending","time":time.strftime("%Y-%m-%d %H:%M")});save_tops(tops);clear_state(uid);send(cid,f"✅ طلب الشحن اتسجل! رقم {tid}\n\nبانتظار تأكيد الادمن.",bottom=True)
    if ADMIN_ID: send(ADMIN_ID,f"🔔 طلب شحن جديد #{tid}\n👤 {uid}\n💰 {st.get('amount')} ج - {st.get('method')}",[[{"text":"📋 الشحن","callback_data":"admin_topups"}]])
    return
   if step=="order_proof":
    orders=get_orders();oid=len(orders)+1;prods=get_services();prod=next((x for x in prods if str(x["id"])==str(st.get("prod"))),None)
    if prod:
     orders.append({"id":oid,"user":uid,"prod":prod["name"],"cat":prod["cat"],"subcat":prod.get("subcat"),"qty":st.get("qty"),"link":st.get("link"),"total":st.get("total"),"pay":st.get("method"),"status":"pending_admin","time":time.strftime("%Y-%m-%d %H:%M")});save_orders(orders)
     send(cid,f"✅ طلبك اتسجل! رقم {oid}\n\nبانتظار تأكيد الادمن بعد مراجعة الايصال.",bottom=True)
     if ADMIN_ID: send(ADMIN_ID,f"🔔 طلب جديد #{oid}\n👤 {uid}\n📦 {prod['name']}\n🔢 {st.get('qty')}\n🔗 {st.get('link')}\n💰 {st.get('total')} ج - {st.get('method')}",[[{"text":"📋 الطلبات","callback_data":"admin_orders"}]])
    clear_state(uid);return
   send(cid,"ابعت الصورة وانت في خطوة شحن او طلب.",bottom=True);return
  if not text: return
  if step=="topup_custom_amount":
   a=v_amt(text)
   if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
   save_state(uid,{"step":"topup_choose_pay","amount":a});send(cid,f"💰 هتشحن <b>{a} ج</b>\n\nاختر طريقة الدفع:",topup_pay_kb(),bottom=True);return
  if step=="topup_proof":
   tops=get_tops();tid=len(tops)+1;tops.append({"id":tid,"user":uid,"amount":st.get("amount"),"method":st.get("method"),"proof":text,"status":"pending","time":time.strftime("%Y-%m-%d %H:%M")});save_tops(tops);clear_state(uid);send(cid,f"✅ طلب الشحن اتسجل! رقم {tid}\n\nبانتظار تأكيد الادمن.",bottom=True)
   if ADMIN_ID: send(ADMIN_ID,f"🔔 طلب شحن جديد #{tid}\n👤 {uid}\n💰 {st.get('amount')} ج - {st.get('method')}\n📝 {esc(text)}",[[{"text":"📋 الشحن","callback_data":"admin_topups"}]])
   return
  if step=="order_qty":
   q=v_int(text)
   if not q: send(cid,"ابعت كمية صحيحة (رقم).",bottom=True);return
   prod=next((x for x in get_services() if str(x["id"])==str(st.get("prod"))),None)
   if not prod: clear_state(uid);return
   if q<prod.get("min",100) or q>prod.get("max",10000): send(cid,f"الكمية لازم تكون بين {prod.get('min')} و {prod.get('max')}.",bottom=True);return
   save_state(uid,{"step":"order_link","prod":st.get("prod"),"qty":q});send(cid,"🔗 ابعت لينك البوست / الحساب:",bottom=True);return
  if step=="order_link":
   if "http" not in text and "." not in text: send(cid,"ابعت لينك صحيح.",bottom=True);return
   prod=next((x for x in get_services() if str(x["id"])==str(st.get("prod"))),None)
   if not prod: clear_state(uid);return
   qty=st.get("qty",0);total=round(float(prod["price"])*qty/1000,2)
   save_state(uid,{"step":"order_choose_pay","prod":st.get("prod"),"qty":qty,"link":text,"total":total})
   send(cid,f"📦 <b>{esc(prod['name'])}</b>\n🔢 الكمية: {qty}\n🔗 {esc(text)}\n💰 الاجمالي: {total} ج\n\n💰 رصيدك: {get_bal(uid)} ج\n\nاختر طريقة الدفع:",[[{"text":"💰 الدفع من الرصيد","callback_data":"order_pay_balance"}],[{"text":"💳 الدفع كاش","callback_data":"order_pay_cash"}],[{"text":"❌ الغاء","callback_data":"order_cancel"}]],bottom=True);return
  if step=="order_proof":
   orders=get_orders();oid=len(orders)+1;prod=next((x for x in get_services() if str(x["id"])==str(st.get("prod"))),None)
   if prod:
    orders.append({"id":oid,"user":uid,"prod":prod["name"],"cat":prod["cat"],"subcat":prod.get("subcat"),"qty":st.get("qty"),"link":st.get("link"),"total":st.get("total"),"pay":st.get("method"),"status":"pending_admin","time":time.strftime("%Y-%m-%d %H:%M")});save_orders(orders)
    send(cid,f"✅ طلبك اتسجل! رقم {oid}\n\nبانتظار تأكيد الادمن.",bottom=True)
    if ADMIN_ID: send(ADMIN_ID,f"🔔 طلب جديد #{oid}\n👤 {uid}\n📦 {prod['name']}\n🔢 {st.get('qty')}\n🔗 {st.get('link')}\n💰 {st.get('total')} ج - {st.get('method')}\n📝 {esc(text)}",[[{"text":"📋 الطلبات","callback_data":"admin_orders"}]])
   clear_state(uid);return
  if step=="admin_add_bal":
   a=v_amt(text)
   if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
   nb=add_bal(st.get("target"),a);clear_state(uid);send(cid,f"✅ اتضاف {a} ج. الرصيد الجديد: {nb} ج",bottom=True);return
  if step=="admin_deduct_bal":
   a=v_amt(text)
   if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
   nb=get_bal(st.get("target"))-a;set_bal(st.get("target"),nb);clear_state(uid);send(cid,f"✅ اتخصم {a} ج. الرصيد الجديد: {nb} ج",bottom=True);return
  if step=="cat_add_name":
   cat=clean_cat(text)
   if not cat: send(cid,"ابعت اسم صحيح.",bottom=True);return
   if find_cat(cat,True): send(cid,"المنصة دي موجودة اصلا.",bottom=True);clear_state(uid);return
   cu=get_custom();cu[cat]="📦";save_custom(cu);save_state(uid,{"step":"cat_add_emoji","cat":cat});send(cid,f"✅ اتضافت {esc(cat)}.\n\n🎨 ابعت الايموجي بتاعها:",bottom=True);return
  if step=="cat_add_emoji":
   cu=get_custom();cu[st.get("cat")]=text.strip()[:2] or "📦";save_custom(cu);clear_state(uid);send(cid,"✅ اتحفظ الايموجي.",bottom=True);return
  if step=="cat_rename":
   old=st.get("old");new=clean_cat(text)
   if not new: send(cid,"ابعت اسم صحيح.",bottom=True);return
   prods=get_services()
   for x in prods:
    if clean_cat(x["cat"])==old: x["cat"]=new
   save_services(prods);cu=get_custom()
   if old in cu: cu[new]=cu.pop(old);save_custom(cu)
   d=get_subs_data()
   if old in d: d[new]=d.pop(old);save_subs_data(d)
   h=get_hidden()
   if old in h: h.remove(old);h.append(new);save_hidden(h)
   clear_state(uid);send(cid,f"✅ اتغير الاسم لـ {esc(new)}.",bottom=True);return
  if step=="cat_emoji_edit":
   cu=get_custom();cu[st.get("cat")]=text.strip()[:2] or "📦";save_custom(cu);clear_state(uid);send(cid,"✅ اتحفظ الايموجي.",bottom=True);return
  if step=="subcat_add_name":
   cat=st.get("cat");name=clean_sub(text)
   d=get_subs_data();lst=d.get(cat,[])
   if any((x.get("name") if isinstance(x,dict) else x)==name for x in lst): send(cid,"القسم ده موجود اصلا.",bottom=True);clear_state(uid);return
   lst.append({"name":name,"emoji":"","hidden":False});d[cat]=lst;save_subs_data(d);clear_state(uid);send(cid,f"✅ اتضاف قسم {esc(name)}.",bottom=True);return
  if step=="subcat_rename":
   cat=st.get("cat");old=st.get("old");new=clean_sub(text)
   d=get_subs_data();lst=d.get(cat,[])
   for x in lst:
    if isinstance(x,dict) and x.get("name")==old: x["name"]=new
   d[cat]=lst;save_subs_data(d)
   prods=get_services()
   for x in prods:
    if clean_cat(x["cat"])==cat and (x.get("subcat") or "عام")==old: x["subcat"]=new
   save_services(prods);clear_state(uid);send(cid,"✅ اتغير اسم القسم.",bottom=True);return
  if step=="subcat_emoji_edit":
   cat=st.get("cat");sub=st.get("sub");d=get_subs_data();lst=d.get(cat,[])
   for x in lst:
    if isinstance(x,dict) and x.get("name")==sub: x["emoji"]=text.strip()[:2]
   d[cat]=lst;save_subs_data(d);clear_state(uid);send(cid,"✅ اتحفظ الايموجي.",bottom=True);return
  if step.startswith("edit_"):
   kind=step[5:];pid=st.get("pid");prods=get_services();p=next((x for x in prods if str(x["id"])==pid),None)
   if not p: clear_state(uid);return
   if kind=="price":
    a=v_amt(text)
    if not a: send(cid,"ابعت سعر صحيح.",bottom=True);return
    p["price"]=a
   elif kind in ["min","max"]:
    a=v_int(text)
    if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
    p[kind]=a
   elif kind=="name": p["name"]=text.strip()
   elif kind=="desc": p["desc"]=text.strip()
   elif kind=="sub":
    sub=find_sub(p["cat"],text)
    if not sub: send(cid,"القسم ده مش موجود في المنصة دي.",bottom=True);return
    p["subcat"]=sub
   save_services(prods);clear_state(uid);send(cid,"✅ اتعدلت.",bottom=True);return
  if step=="search_order":
   q=text.strip().lower();found=None
   for o in get_orders():
    if str(o.get("id"))==q or str(o.get("prod","")).lower()==q: found=o;break
   if not found: send(cid,"مش لاقي طلب بالرقم ده.",bottom=True);clear_state(uid);return
   send(cid,f"📋 طلب #{found.get('id')}\n📦 {esc(found.get('prod'))}\n🔢 {found.get('qty')}\n🔗 {esc(found.get('link'))}\n💰 {found.get('total')} ج\n⏳ {found.get('status')}",bottom=True);clear_state(uid);return
  if step=="add_name":
   save_state(uid,{"step":"add_cat","name":text.strip(),"cat":st.get("cat"),"subcat":st.get("subcat")})
   kb=[]
   for c in get_all_cats(): kb.append([{"text":f"{cat_emoji(c)} {c}","callback_data":f"addcat:{c}"}])
   if st.get("cat"): send(cid,f"الاسم: {esc(text)}\n\nالمنصة: {esc(st.get('cat'))} - {esc(st.get('subcat') or '')}\n\nابعت السعر لكل 1000:",bottom=True);save_state(uid,{"step":"add_price","name":text.strip(),"cat":st.get("cat"),"subcat":st.get("subcat")})
   else: send(cid,"اختر المنصة:",kb,bottom=True)
   return
  if step=="add_cat":
   cat=find_cat(text,True)
   if not cat: send(cid,"المنصة مش موجودة. اختر من الازرار.",bottom=True);return
   save_state(uid,{"step":"add_sub","name":st.get("name"),"cat":cat});send(cid,f"المنصة: {esc(cat)}\n\nابعت اسم القسم الفرعي (مثال: زيادة متابعين):",bottom=True);return
  if step=="add_sub":
   sub=find_sub(st.get("cat"),text)
   if not sub: send(cid,"القسم ده مش موجود. جرب اسم من الاقسام الموجودة.",bottom=True);return
   save_state(uid,{"step":"add_price","name":st.get("name"),"cat":st.get("cat"),"subcat":sub});send(cid,"💰 ابعت السعر لكل 1000 (رقم بس):",bottom=True);return
  if step=="add_price":
   a=v_amt(text)
   if not a: send(cid,"ابعت سعر صحيح.",bottom=True);return
   save_state(uid,{"step":"add_min","name":st.get("name"),"cat":st.get("cat"),"subcat":st.get("subcat"),"price":a});send(cid,"📦 ابعت اقل كمية:",bottom=True);return
  if step=="add_min":
   a=v_int(text)
   if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
   save_state(uid,{"step":"add_max","name":st.get("name"),"cat":st.get("cat"),"subcat":st.get("subcat"),"price":st.get("price"),"min":a});send(cid,"📦 ابعت اكبر كمية:",bottom=True);return
  if step=="add_max":
   a=v_int(text)
   if not a: send(cid,"ابعت رقم صحيح.",bottom=True);return
   save_state(uid,{"step":"add_desc","name":st.get("name"),"cat":st.get("cat"),"subcat":st.get("subcat"),"price":st.get("price"),"min":st.get("min"),"max":a});send(cid,"📝 ابعت وصف الخدمة:",bottom=True);return
  if step=="add_desc":
   prods=get_services();nid=str(int(time.time())%100000000)
   prods.append({"id":nid,"name":st.get("name"),"cat":st.get("cat"),"subcat":st.get("subcat") or "عام","price":st.get("price"),"min":st.get("min"),"max":st.get("max"),"desc":text.strip(),"active":True});save_services(prods);clear_state(uid);send(cid,f"✅ اتضافت الخدمة {esc(st.get('name'))}.",bottom=True);return
  if text.startswith("/"): return
  send(cid,"استخدم الازرار اللي تحت 👇",bottom=True);return
