import os,json,requests,html,time,hmac
from flask import Flask,request,jsonify
app=Flask(__name__)
T=os.environ.get("BOT_TOKEN","");A=os.environ.get("ADMIN_ID","");U=os.environ.get("UPSTASH_REDIS_REST_URL","");K=os.environ.get("UPSTASH_REDIS_REST_TOKEN","");WS=os.environ.get("WEBHOOK_SECRET","")
API="https://api.tele"+"gram.org/bot"+T;VOD="01001399284";ETS="01116335907";SUP="@hamedanany"
MEM={};DOWN=False
try:
 from upstash_redis import Redis
 R=Redis(url=U,token=K) if U and K else None
except: R=None
KN=["Insta"+"gram","Tik"+"Tok","Face"+"book","You"+"Tube","Tele"+"gram","Whats"+"App","X","Spot"+"ify","Kw"+"ai","Snap"+"chat","Thre"+"ads"]
EM=["📸","🎶","👥","▶","✈","💬","𝕏","🎵","🎬","👻","🧵"]
DF=[["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات"],["زيادة متابعين","زيادة لايكات","زيادة مشاهدات","زيادة تعليقات"],["زيادة متابعين","زيادة لايكات","زيادة ريأكت","زيادة مشاهدات","زيادة تعليقات"],["زيادة مشتركين","زيادة مشاهدات","زيادة لايكات"],["زيادة اعضاء","زيادة مشاهدات","زيادة ريأكت"],["زيادة اعضاء قناة","زيادة مشاهدات"],["زيادة متابعين","زيادة لايكات","زيادة ريتويت"],["زيادة مستمعين","زيادة متابعين"],["زيادة متابعين","زيادة لايكات","زيادة مشاهدات"],["زيادة متابعين","زيادة مشاهدات"],["زيادة متابعين","زيادة لايكات"]]
def cc(r):
 if r is None: return ""
 s=str(r).strip()
 if not s: return s
 if "entity" in s or "【" in s or "¦" in s:
  lo=s.lower()
  for k in KN:
   if k.lower() in lo: return k
  return s.replace("¦"," ").replace("entity-","").strip()
 for k in KN:
  if s.lower()==k.lower(): return k
 return s
def cs(r):
 s=str(r).strip() if r is not None else "";return s if s else "عام"
def adm(u): return str(A)!="" and str(u)==str(A)
def es(s): return html.escape(str(s),quote=False) if s is not None else ""
def va(x):
 try:
  v=float(x);return v if v>0 else None
 except: return None
def vi(x):
 try:
  v=int(float(x));return v if v>0 else None
 except: return None
def dg(k,d=None):
 global DOWN
 if DOWN or not R: return MEM.get(k,d)
 try:
  v=R.get(k)
  if v is None: return d
  if isinstance(v,bytes): v=v.decode()
  if isinstance(v,str):
   try: return json.loads(v)
   except: return v
  return v
 except: DOWN=True;return MEM.get(k,d)
def ds(k,v):
 global DOWN;MEM[k]=v
 if DOWN or not R: return
 try: R.set(k,json.dumps(v,ensure_ascii=False))
 except: DOWN=True
def gsv():
 p=dg("b:sv",[])
 if not isinstance(p,list): return []
 o=[]
 for x in p:
  if isinstance(x,dict) and x.get("cat") and x.get("name"):
   c=cc(x.get("cat"))
   if not c: continue
   x["cat"]=c;x["subcat"]=cs(x.get("subcat"));x.setdefault("active",True);x.setdefault("min",100);x.setdefault("max",10000);o.append(x)
 return o
def ssv(p): ds("b:sv",p)
def ghd():
 v=dg("b:hd",[])
 return [cc(x) for x in v if isinstance(v,list) and cc(x) and "entity" not in str(x)] if isinstance(v,list) else []
def shd(v): ds("b:hd",v)
def gcu():
 v=dg("b:cc",{})
 if not isinstance(v,dict): return {}
 return {cc(k):val for k,val in v.items() if "entity" not in str(k) and "【" not in str(k) and cc(k)}
def scu(v): ds("b:cc",v)
def gdl():
 v=dg("b:dl",[]);return [cc(x) for x in v if isinstance(v,list) and cc(x)] if isinstance(v,list) else []
def sdl(v): ds("b:dl",v)
def cem(c):
 c=cc(c)
 if c in gcu(): return gcu()[c]
 return EM[KN.index(c)] if c in KN else "📦"
def gall():
 cats=list(KN)
 for p in gsv():
  x=cc(p["cat"])
  if x not in cats: cats.append(x)
 for c in gcu():
  x=cc(c)
  if x not in cats: cats.append(x)
 return [c for c in cats if c not in gdl() and "entity" not in c]
def fcat(raw,inc=False):
 if not raw: return None
 lo=str(raw).strip().lower();mp={"انستا":0,"فيسبوك":2,"فيس":2,"يوتيوب":3,"تيليجرام":4,"تليجرام":4,"واتساب":5,"تويتر":6,"سبوتيفاي":7,"كواي":8,"سناب":9,"ثريدز":10}
 if lo in mp: return KN[mp[lo]]
 hid=[] if inc else ghd()
 for c in gall():
  if c not in hid and c.lower()==lo: return c
 return None
def gsd():
 v=dg("b:sb",{})
 if not isinstance(v,dict): return {}
 return {cc(k):val for k,val in v.items() if "entity" not in str(k) and "【" not in str(k) and cc(k)}
def ssd(v): ds("b:sb",v)
def gsub(cat):
 cat=cc(cat);data=gsd();lst=[]
 if cat in data and isinstance(data[cat],list) and len(data[cat])>0:
  for x in data[cat]:
   if isinstance(x,str): lst.append({"name":cs(x),"hidden":False})
   elif isinstance(x,dict) and "name" in x: x.setdefault("hidden",False);x["name"]=cs(x["name"]);lst.append(x)
 elif cat in KN: lst=[{"name":n,"hidden":False} for n in DF[KN.index(cat)]]
 else: lst=[{"name":"عام","hidden":False}]
 ns=[s["name"] for s in lst]
 for p in gsv():
  if p["cat"]==cat:
   sc=cs(p.get("subcat") or "عام")
   if sc not in ns: lst.append({"name":sc,"hidden":False});ns.append(sc)
 data[cat]=lst;ssd(data);return lst
def gst(u):
 s=dg(f"b:st:{u}",{});return s if isinstance(s,dict) else {}
def sst(u,s): ds(f"b:st:{u}",s)
def cst(u): ds(f"b:st:{u}",{})
def god():
 v=dg("b:od",[]);return v if isinstance(v,list) else []
def sod(v): ds("b:od",v)
def gbal(u):
 try: return float(dg(f"b:bal:{u}",0))
 except: return 0
def sbal(u,v): ds(f"b:bal:{u}",float(v))
def abal(u,a):
 nb=gbal(u)+float(a);sbal(u,nb);return nb
def gtp():
 v=dg("b:tp",[]);return v if isinstance(v,list) else []
def stp(v): ds("b:tp",v)
def gus():
 v=dg("b:us",{});return v if isinstance(v,dict) else {}
def sus(v): ds("b:us",v)
def reg(u,un="",fn=""):
 us=gus();u=str(u)
 if u not in us: us[u]={"username":un or "","name":fn or "","joined":time.strftime("%Y-%m-%d")};sus(us)
 elif un and us[u].get("username")!=un: us[u]["username"]=un;sus(us)
def fix():
 try:
  ds("b:sv",[{**s,"cat":cc(s.get("cat")),"subcat":cs(s.get("subcat"))} for s in dg("b:sv",[]) if isinstance(s,dict) and "entity" not in str(s.get("cat","")) and "【" not in str(s.get("cat",""))])
  ds("b:cc",{cc(k):v for k,v in dg("b:cc",{}).items() if isinstance(dg("b:cc",{}),dict) and "entity" not in str(k) and "【" not in str(k)})
  ds("b:sb",{cc(k):v for k,v in dg("b:sb",{}).items() if isinstance(dg("b:sb",{}),dict) and "entity" not in str(k) and "【" not in str(k)})
  for key in ["b:hd","b:dl"]:
   lst=dg(key,[])
   if isinstance(lst,list): ds(key,[cc(x) for x in lst if "entity" not in str(x) and "【" not in str(x) and cc(x)])
 except: pass
def tg(m,d):
 try: requests.post(f"{API}/{m}",json=d,timeout=10)
 except: pass
BT={"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}
def send(cid,t,kb=None,bt=False):
 d={"chat_id":cid,"text":t,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 if bt: d["reply_markup"]=BT
 tg("sendMessage",d)
def edit(cid,mid,t,kb=None):
 d={"chat_id":cid,"message_id":mid,"text":t,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 tg("editMessageText",d)
def nadmin(t,kb=None):
 if A: send(A,t,kb)
def nuser(uid,t,kb=None): send(uid,t,kb)
def ckb():
 ps=[x for x in gsv() if x.get("active",True)];cats=[];hid=ghd()
 for p in ps:
  c=cc(p["cat"])
  if c not in cats and c not in hid: cats.append(c)
 for c in gcu():
  c=cc(c)
  if c not in cats and c not in hid and len([x for x in ps if cc(x["cat"])==c])>0: cats.append(c)
 if not cats:
  for c in gall():
   if c not in hid: cats.append(c)
 kb=[];row=[]
 for c in cats:
  cnt=len([x for x in ps if cc(x["cat"])==c]);row.append({"text":f"{cem(c)} {c} ({cnt})","callback_data":f"cat:{c}"})
  if len(row)==2: kb.append(row);row=[]
 if row: kb.append(row)
 return kb
def skb(cat):
 cat=cc(cat);ps=[x for x in gsv() if cc(x["cat"])==cat and x.get("active",True)];kb=[]
 for s in gsub(cat):
  if s.get("hidden"): continue
  cnt=len([x for x in ps if (x.get("subcat") or "عام")==s["name"]]);kb.append([{"text":f"📌 {s['name']} ({cnt})","callback_data":f"sub:{cat}|{s['name']}"}])
 kb.append([{"text":"⬅ المنصات","callback_data":"menu_shop"}]);return kb
def vkb(cat,sub):
 cat=cc(cat);kb=[]
 for p in [x for x in gsv() if cc(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active",True)]: kb.append([{"text":f"{cem(cat)} {es(p['name'])} - {es(p['price'])} ج / 1000","callback_data":f"prod:{p['id']}"}])
 kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"cat:{cat}"}]);return kb
def card(p,ad=False):
 st="🟢 شغالة" if p.get("active",True) else "🔴 واقفة";ai=f"\n🆔 {es(p['id'])}" if ad else ""
 return f"<b>{es(cem(p['cat']))} {es(p['name'])}</b>\n\n💰 السعر لكل 1000: {es(p['price'])} ج\n📦 اقل: {es(p['min'])} | اكبر: {es(p['max'])}\n📂 المنصة: {es(p['cat'])} | {st}{ai}\n📁 القسم: {es(p.get('subcat') or 'عام')}\n\n📝 {es(p.get('desc',''))}\n\n⚠ التنفيذ يدوي خلال 24 ساعة بعد تأكيد الدفع."
def takb(): return [[{"text":"50 ج","callback_data":"tamt:50"},{"text":"100 ج","callback_data":"tamt:100"}],[{"text":"200 ج","callback_data":"tamt:200"},{"text":"500 ج","callback_data":"tamt:500"}],[{"text":"1000 ج","callback_data":"tamt:1000"},{"text":"✏ مبلغ تاني","callback_data":"tcustom"}],[{"text":"❌ الغاء","callback_data":"tcancel"}]]
def tpkb(): return [[{"text":"🟣 فودافون كاش","callback_data":"tpay_vod"}],[{"text":"🟢 اتصالات كاش","callback_data":"tpay_ets"}],[{"text":"⬅ رجوع","callback_data":"tstart"}]]
def apanel(cid,mid=None):
 ords=god();tops=gtp();pend_o=len([x for x in ords if x.get("status") in ["pending","in_progress"]]);pend_t=len([x for x in tops if x.get("status")=="pending"]);tot=len(gsv());users=len(gus())
 txt=f"🛠 <b>لوحة الادمن</b>\n\n📦 طلبات شراء معلقة: {pend_o}\n⏳ شحن معلق: {pend_t}\n📦 إجمالي المنتجات: {tot}\n👥 المستخدمين: {len(gus())}\n\nاختر:"
 kb=[[{"text":f"📦 طلبات الشراء ({pend_o})","callback_data":"aorders"}],[{"text":"📂 إدارة الأقسام","callback_data":"acats"}],[{"text":"📦 إدارة المنتجات","callback_data":"amanage"}],[{"text":f"⏳ شحن معلق ({pend_t})","callback_data":"atops"}],[{"text":"👥 بحث ب ID مستخدم","callback_data":"ausers"}],[{"text":"➕ إضافة خدمة","callback_data":"aadd"}],[{"text":"🧹 تنظيف","callback_data":"aclean"}]]
 if mid: edit(cid,mid,txt,kb)
 else: send(cid,txt,kb)
def start_msg(uid):
 bal=gbal(uid);return f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
@app.route("/",methods=["GET","POST"])
@app.route("/webhook",methods=["GET","POST"])
@app.route("/api/index",methods=["GET","POST"])
def webhook():
 if request.method=="GET": return jsonify({"ok":True})
 if WS:
  got=request.headers.get("X-Tele"+"gram-Bot-Api-Secret-Token","")
  if not hmac.compare_digest(got,WS): return jsonify({"ok":False}),403
 upd=request.get_json(force=True,silent=True) or {}
 try: handle(upd)
 except Exception as e: print("ERR",e)
 return jsonify({"ok":True})
def handle(upd):
 fix()
 if "callback_query" in upd:
  q=upd["callback_query"];uid=str(q["from"]["id"]);data=q.get("data","");cid=q["message"]["chat"]["id"];mid=q["message"]["message_id"]
  if data=="menu_shop": edit(cid,mid,"🚀 اختر المنصة:",ckb());return
  if data.startswith("cat:"):
   c=cc(data[4:]);edit(cid,mid,f"{cem(c)} <b>{es(c)}</b>\n\nاختر القسم الفرعي:",skb(c));return
  if data.startswith("sub:"):
   _,rest=data[4:].split("|",1);c=cc(rest.split("|")[0]) if False else cc(data[4:].split("|")[0]);sub=data[4:].split("|",1)[1] if "|" in data[4:] else "عام";edit(cid,mid,f"📁 <b>{es(sub)}</b> - {es(c)}\n\nاختر الخدمة:",vkb(c,sub));return
  if data.startswith("prod:"):
   pid=data[5:];p=next((x for x in gsv() if str(x.get("id"))==pid),None)
   if not p: edit(cid,mid,"الخدمة مش موجودة");return
   kb=[[{"text":"🛒 اطلب دلوقتي","callback_data":f"order:{pid}"}],[{"text":"⬅ رجوع","callback_data":f"cat:{p['cat']}"}]];edit(cid,mid,card(p),kb);return
  if data.startswith("order:"):
   pid=data[6:];p=next((x for x in gsv() if str(x.get("id"))==pid),None)
   if not p: return
   sst(uid,{"step":"ord_link","pid":pid});send(cid,f"📎 ابعت لينك الحساب / البوست لخدمة <b>{es(p['name'])}</b>\n\n📦 من {es(p['min'])} لـ {es(p['max'])}");return
  if data=="tstart": edit(cid,mid,"💰 اختر مبلغ الشحن:",takb());return
  if data.startswith("tamt:"):
   amt=data[5:];sst(uid,{"step":"top_pay","amt":amt});edit(cid,mid,f"💰 هتشحن <b>{amt} ج</b>\n\nاختر طريقة الدفع:",tpkb());return
  if data=="tcustom": sst(uid,{"step":"top_amt"});send(cid,"✏ اكتب مبلغ الشحن بالجنيه:");return
  if data=="tcancel": cst(uid);edit(cid,mid,"❌ تم الغاء الشحن");return
  if data in ["tpay_vod","tpay_ets"]:
   st=gst(uid);amt=st.get("amt","0");method="فودافون كاش" if data=="tpay_vod" else "اتصالات كاش";num=VOD if data=="tpay_vod" else ETS;sst(uid,{"step":"top_proof","amt":amt,"method":method});send(cid,f"💳 حول <b>{amt} ج</b> على {method}\n\n📱 الرقم: <code>{num}</code>\n\nوبعدين ابعت صورة التحويل او رقمه هنا:");return
  if data=="admin" or data=="apanel":
   if not adm(uid): send(cid,"مش مسموح");return
   apanel(cid,mid if False else None);return
  if data=="acats":
   if not adm(uid): return
   txt="📂 <b>المنصات</b>\n\nاضغط على المنصة لادارتها:";kb=[]
   for c in gall():
    hid="🔴" if c in ghd() else "🟢";kb.append([{"text":f"{hid} {cem(c)} {c}","callback_data":f"acat:{c}"}])
   kb.append([{"text":"➕ اضافة منصة","callback_data":"acat_add"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]);edit(cid,mid,txt,kb);return
  if data=="acat_add": sst(uid,{"step":"add_cat"});send(cid,"✏ اكتب اسم المنصة الجديدة:");return
  if data.startswith("acat:"):
   c=cc(data[5:]);subs=gsub(c);txt=f"📂 <b>{es(c)}</b>\n\nالاقسام: {', '.join([s['name'] for s in subs])}";kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"acat_tog:{c}"}],[{"text":"🗑 حذف المنصة","callback_data":f"acat_del:{c}"}],[{"text":"➕ اضافة قسم فرعي","callback_data":f"asub_add:{c}"}],[{"text":"⬅ المنصات","callback_data":"acats"}]];edit(cid,mid,txt,kb);return
  if data.startswith("acat_tog:"):
   c=cc(data[9:]);h=ghd()
   if c in h: h.remove(c)
   else: h.append(c)
   shd(h);edit(cid,mid,f"تم {'اخفاء' if c in h else 'اظهار'} {es(c)}",[[{"text":"⬅ المنصات","callback_data":"acats"}]]);return
  if data.startswith("acat_del:"):
   c=cc(data[9:]);d=gdl()
   if c not in d: d.append(c)
   sdl(d);edit(cid,mid,f"تم حذف {es(c)}",[[{"text":"⬅ المنصات","callback_data":"acats"}]]);return
  if data.startswith("asub_add:"):
   c=cc(data[9:]);sst(uid,{"step":"add_sub","cat":c});send(cid,f"✏ اكتب اسم القسم الفرعي الجديد في {es(c)}:");return
  if data=="amanage":
   if not adm(uid): return
   txt="📦 <b>إدارة المنتجات</b>";kb=[]
   for p in gsv(): kb.append([{"text":f"{'🟢' if p.get('active',True) else '🔴'} {p['name']} - {p['price']} ج","callback_data":f"mprod:{p['id']}"}])
   kb.append([{"text":"➕ إضافة خدمة","callback_data":"aadd"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]);edit(cid,mid,txt,kb);return
  if data.startswith("mprod:"):
   pid=data[6:];p=next((x for x in gsv() if str(x.get("id"))==pid),None)
   if not p: return
   kb=[[{"text":"👁 ايقاف / تشغيل","callback_data":f"mtog:{pid}"}],[{"text":"🗑 حذف","callback_data":f"mdel:{pid}"}],[{"text":"✏ تعديل السعر","callback_data":f"medit:{pid}"}],[{"text":"⬅ ادارة المنتجات","callback_data":"amanage"}]];edit(cid,mid,card(p,True),kb);return
  if data.startswith("mtog:"):
   pid=data[5:];ps=gsv()
   for x in ps:
    if str(x.get("id"))==pid: x["active"]=not x.get("active",True)
   ssv(ps);edit(cid,mid,"تم التعديل",[[{"text":"⬅ ادارة المنتجات","callback_data":"amanage"}]]);return
  if data.startswith("mdel:"):
   pid=data[5:];ssv([x for x in gsv() if str(x.get("id"))!=pid]);edit(cid,mid,"تم الحذف",[[{"text":"⬅ ادارة المنتجات","callback_data":"amanage"}]]);return
  if data.startswith("medit:"):
   pid=data[6:];sst(uid,{"step":"edit_price","pid":pid});send(cid,"✏ اكتب السعر الجديد لكل 1000:");return
  if data=="aadd": sst(uid,{"step":"add_name"});send(cid,"✏ اكتب اسم الخدمة الجديدة:");return
  if data=="aorders":
   if not adm(uid): return
   ords=[x for x in god() if x.get("status") in ["pending","in_progress"]];txt="📦 <b>طلبات الشراء</b>\n\n" or "📦 لا توجد طلبات معلقة"
   if not ords: edit(cid,mid,"📦 لا توجد طلبات معلقة",[[{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]]);return
   kb=[]
   for o in ords[-10:]: kb.append([{"text":f"#{o.get('id')} {o.get('service')} - {o.get('qty')} - {o.get('status')}","callback_data":f"aord:{o.get('id')}"}])
   kb.append([{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]);edit(cid,mid,txt,kb);return
  if data.startswith("aord:"):
   oid=data[5:];o=next((x for x in god() if str(x.get("id"))==oid),None)
   if not o: return
   txt=f"📦 طلب #{o.get('id')}\n\n👤 العميل: {es(o.get('user_name',''))} (@{es(o.get('username',''))})\n🆔 {o.get('user_id')}\n📂 {es(o.get('service'))}\n🔗 {es(o.get('link'))}\n📦 الكمية: {es(o.get('qty'))}\n💰 الاجمالي: {es(o.get('total'))} ج\n💳 الدفع: {es(o.get('pay_method'))}\n📊 الحالة: {es(o.get('status'))}"
   kb=[[{"text":"✅ قبول","callback_data":f"aok:{oid}"},{"text":"❌ رفض","callback_data":f"ano:{oid}"}],[{"text":"✅ تم التنفيذ","callback_data":f"adone:{oid}"}],[{"text":"⬅ الطلبات","callback_data":"aorders"}]];edit(cid,mid,txt,kb);return
  if data.startswith("aok:"):
   oid=data[4:];ords=god()
   for o in ords:
    if str(o.get("id"))==oid: o["status"]="in_progress";nuser(o.get("user_id"),f"✅ تم قبول طلبك #{oid}\n\n📂 {es(o.get('service'))}\n📦 الكمية: {es(o.get('qty'))}\n\nجاري التنفيذ دلوقتي ⏳")
   sod(ords);edit(cid,mid,"✅ تم قبول الطلب وتم اشعار العميل",[[{"text":"⬅ الطلبات","callback_data":"aorders"}]]);return
  if data.startswith("ano:"):
   oid=data[4:];ords=god()
   for o in ords:
    if str(o.get("id"))==oid:
     o["status"]="rejected"
     if o.get("pay_method")=="رصيد": abal(o.get("user_id"),o.get("total",0))
     nuser(o.get("user_id"),f"❌ تم رفض طلبك #{oid}\n\n📂 {es(o.get('service'))}\n\nلو دفعت من الرصيد رجعلك الرصيد، لو كاش كلم الدعم {SUP}")
   sod(ords);edit(cid,mid,"❌ تم رفض الطلب وتم اشعار العميل",[[{"text":"⬅ الطلبات","callback_data":"aorders"}]]);return
  if data.startswith("adone:"):
   oid=data[6:];ords=god()
   for o in ords:
    if str(o.get("id"))==oid: o["status"]="done";nuser(o.get("user_id"),f"🎉 تم تنفيذ طلبك #{oid} بنجاح\n\n📂 {es(o.get('service'))}\n📦 الكمية: {es(o.get('qty'))}\n\nشكراً لاستخدامك TopReach ❤️")
   sod(ords);edit(cid,mid,"✅ تم التنفيذ وتم اشعار العميل",[[{"text":"⬅ الطلبات","callback_data":"aorders"}]]);return
  if data=="atops":
   if not adm(uid): return
   tops=[x for x in gtp() if x.get("status")=="pending"]
   if not tops: edit(cid,mid,"💰 لا توجد طلبات شحن معلقة",[[{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]]);return
   kb=[]
   for t in tops[-10:]: kb.append([{"text":f"#{t.get('id')} {t.get('amt')} ج - {t.get('method')}","callback_data":f"atop:{t.get('id')}"}])
   kb.append([{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]);edit(cid,mid,"💰 <b>طلبات الشحن المعلقة</b>",kb);return
  if data.startswith("atop:"):
   tid=data[5:];t=next((x for x in gtp() if str(x.get("id"))==tid),None)
   if not t: return
   txt=f"💰 شحن #{t.get('id')}\n\n👤 {es(t.get('user_name',''))} (@{es(t.get('username',''))})\n🆔 {t.get('user_id')}\n💰 المبلغ: {es(t.get('amt'))} ج\n💳 الطريقة: {es(t.get('method'))}\n📝 الاثبات: {es(t.get('proof',''))}"
   kb=[[{"text":"✅ قبول","callback_data":f"tok:{tid}"},{"text":"❌ رفض","callback_data":f"tno:{tid}"}],[{"text":"⬅ الشحن","callback_data":"atops"}]];edit(cid,mid,txt,kb);return
  if data.startswith("tok:"):
   tid=data[4:];tops=gtp()
   for t in tops:
    if str(t.get("id"))==tid: t["status"]="approved";nb=abal(t.get("user_id"),t.get("amt",0));nuser(t.get("user_id"),f"✅ تم قبول شحنك {t.get('amt')} ج\n\n💰 رصيدك الجديد: {nb} ج\n\nتقدر تطلب دلوقتي 🚀")
   stp(tops);edit(cid,mid,"✅ تم قبول الشحن وتم اشعار العميل",[[{"text":"⬅ الشحن","callback_data":"atops"}]]);return
  if data.startswith("tno:"):
   tid=data[4:];tops=gtp()
   for t in tops:
    if str(t.get("id"))==tid: t["status"]="rejected";nuser(t.get("user_id"),f"❌ تم رفض شحنك {t.get('amt')} ج\n\nلو حولت فعلاً كلم الدعم {SUP}")
   stp(tops);edit(cid,mid,"❌ تم رفض الشحن وتم اشعار العميل",[[{"text":"⬅ الشحن","callback_data":"atops"}]]);return
  if data=="ausers": sst(uid,{"step":"search_id"});send(cid,"🔍 ابعت ID المستخدم:");return
  if data=="aclean": fix();edit(cid,mid,"🧹 تم تنظيف الاقسام البايظة",[[{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]]);return
  if data=="awipe": wipe();edit(cid,mid,"🗑 تم مسح كل حاجة",[[{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]]);return
  if data=="apanel":
   if not adm(uid): return
   apanel(cid,mid);return
  return
 if "message" in upd:
  m=upd["message"];uid=str(m["from"]["id"]);cid=m["chat"]["id"];txt=(m.get("text") or "").strip();un=m["from"].get("username","");fn=m["from"].get("first_name","");reg(uid,un,fn)
  if txt=="/start": cst(uid);send(cid,start_msg(uid),None,True);return
  if txt=="/admin":
   if not adm(uid): send(cid,"مش مسموح");return
   apanel(cid);return
  if txt=="/clean": fix();send(cid,"🧹 تم التنظيف");return
  if txt in ["🏠 القائمة","القائمة"]:
   cst(uid);send(cid,start_msg(uid),None,True);return
  if txt in ["🚀 خدمات التزويد","خدمات التزويد"]: send(cid,"🚀 اختر المنصة:",ckb());return
  if txt in ["💰 شحن رصيد","شحن رصيد"]: send(cid,"💰 اختر مبلغ الشحن:",takb());return
  if txt in ["📋 طلباتي","طلباتي"]:
   ords=[x for x in god() if str(x.get("user_id"))==uid]
   if not ords: send(cid,"📋 مفيش طلبات لسه");return
   t="📋 <b>طلباتي</b>\n\n"
   for o in ords[-5:]: t+=f"#{o.get('id')} {es(o.get('service'))} - {es(o.get('qty'))} - {es(o.get('status'))}\n"
   send(cid,t);return
  if txt in ["👤 حسابي","حسابي"]: send(cid,f"👤 <b>حسابي</b>\n\n🆔 {uid}\n👤 @{es(un)}\n💰 رصيدك: {gbal(uid)} ج");return
  if txt in ["🆘 الدعم","الدعم"]: send(cid,f"🆘 الدعم: {SUP}");return
  st=gst(uid);step=st.get("step","")
  if "photo" in m and step in ["top_proof","ord_proof"]:
   if step=="top_proof":
    tops=gtp();tid=str(int(time.time()));tops.append({"id":tid,"user_id":uid,"user_name":fn,"username":un,"amt":st.get("amt"),"method":st.get("method"),"proof":"صورة تحويل","status":"pending"});stp(tops);cst(uid);send(cid,"✅ تم استلام اثبات الشحن، في انتظار موافقة الادمن ⏳");nadmin(f"🔔 <b>طلب شحن جديد</b>\n\n👤 {es(fn)} (@{es(un)})\n🆔 {uid}\n💰 المبلغ: {st.get('amt')} ج\n💳 الطريقة: {es(st.get('method'))}\n\n📝 الاثبات: صورة تحويل",[[{"text":"✅ قبول","callback_data":f"tok:{tid}"},{"text":"❌ رفض","callback_data":f"tno:{tid}"}]]);return
   if step=="ord_proof":
    ords=god();oid=str(int(time.time()));ords.append({"id":oid,"user_id":uid,"user_name":fn,"username":un,"service":st.get("service_name"),"link":st.get("link"),"qty":st.get("qty"),"total":st.get("total"),"pay_method":st.get("pay_method"),"proof":"صورة تحويل","status":"pending"});sod(ords);cst(uid);send(cid,"✅ تم استلام طلبك، في انتظار موافقة الادمن ⏳");nadmin(f"🔔 <b>طلب جديد</b>\n\n👤 {es(fn)} (@{es(un)})\n🆔 {uid}\n📂 {es(st.get('service_name'))}\n🔗 {es(st.get('link'))}\n📦 الكمية: {st.get('qty')}\n💰 الاجمالي: {st.get('total')} ج\n💳 الدفع: {es(st.get('pay_method'))}",[[{"text":"✅ قبول","callback_data":f"aok:{oid}"},{"text":"❌ رفض","callback_data":f"ano:{oid}"}]]);return
  if step=="ord_link":
   if not txt.startswith("http"): send(cid,"❌ ابعت لينك صح يبدأ بـ http");return
   p=next((x for x in gsv() if str(x.get("id"))==str(st.get("pid"))),None)
   if not p: cst(uid);return
   sst(uid,{"step":"ord_qty","pid":st.get("pid"),"link":txt,"service_name":p["name"],"price":p["price"],"min":p["min"],"max":p["max"]});send(cid,f"📦 اكتب الكمية من {p['min']} لـ {p['max']}:");return
  if step=="ord_qty":
   q=vi(txt);p=next((x for x in gsv() if str(x.get("id"))==str(st.get("pid"))),None)
   if not q or not p or q<p["min"] or q>p["max"]: send(cid,f"❌ الكمية لازم تكون من {p['min']} لـ {p['max']}");return
   total=round(float(p["price"])*q/1000,2);sst(uid,{**st,"step":"ord_pay","qty":q,"total":total});send(cid,f"💰 الاجمالي: <b>{total} ج</b>\n\nاختر طريقة الدفع:",[[{"text":f"💰 ادفع من الرصيد ({gbal(uid)} ج)","callback_data":"opay_bal"}],[{"text":"💳 ادفع كاش (فودافون / اتصالات)","callback_data":"opay_cash"}],[{"text":"❌ الغاء","callback_data":"ocancel"}]]);return
  if txt.startswith("opay_") or txt=="opay_bal": pass
  if step=="top_amt":
   a=va(txt)
   if not a: send(cid,"❌ اكتب مبلغ صح");return
   sst(uid,{"step":"top_pay","amt":str(a)});send(cid,f"💰 هتشحن <b>{a} ج</b>\n\nاختر طريقة الدفع:",tpkb());return
  if step=="top_proof":
   tops=gtp();tid=str(int(time.time()));tops.append({"id":tid,"user_id":uid,"user_name":fn,"username":un,"amt":st.get("amt"),"method":st.get("method"),"proof":txt,"status":"pending"});stp(tops);cst(uid);send(cid,"✅ تم استلام اثبات الشحن، في انتظار موافقة الادمن ⏳");nadmin(f"🔔 <b>طلب شحن جديد</b>\n\n👤 {es(fn)} (@{es(un)})\n🆔 {uid}\n💰 المبلغ: {st.get('amt')} ج\n💳 الطريقة: {es(st.get('method'))}\n📝 الاثبات: {es(txt)}",[[{"text":"✅ قبول","callback_data":f"tok:{tid}"},{"text":"❌ رفض","callback_data":f"tno:{tid}"}]]);return
  if step=="ord_proof":
   ords=god();oid=str(int(time.time()));ords.append({"id":oid,"user_id":uid,"user_name":fn,"username":un,"service":st.get("service_name"),"link":st.get("link"),"qty":st.get("qty"),"total":st.get("total"),"pay_method":st.get("pay_method"),"proof":txt,"status":"pending"});sod(ords);cst(uid);send(cid,"✅ تم استلام طلبك، في انتظار موافقة الادمن ⏳");nadmin(f"🔔 <b>طلب جديد</b>\n\n👤 {es(fn)} (@{es(un)})\n🆔 {uid}\n📂 {es(st.get('service_name'))}\n🔗 {es(st.get('link'))}\n📦 الكمية: {st.get('qty')}\n💰 الاجمالي: {st.get('total')} ج\n💳 الدفع: {es(st.get('pay_method'))}",[[{"text":"✅ قبول","callback_data":f"aok:{oid}"},{"text":"❌ رفض","callback_data":f"ano:{oid}"}]]);return
  if step=="add_cat":
   c=fcat(txt,True)
   if not c: c=cc(txt)
   if c in gall(): send(cid,"❌ المنصة موجودة بالفعل");cst(uid);return
   cu=gcu();cu[c]="📦";scu(cu);cst(uid);send(cid,f"✅ تم اضافة منصة {es(c)}");return
  if step=="add_sub":
   cat=st.get("cat");data=gsd();lst=data.get(cat,[])
   if isinstance(lst,list): lst.append({"name":txt,"hidden":False})
   data[cat]=lst;ssd(data);cst(uid);send(cid,f"✅ تم اضافة قسم {es(txt)} في {es(cat)}");return
  if step=="add_name": sst(uid,{"step":"add_cat","name":txt});send(cid,"✏ اكتب اسم المنصة (مثال: فيسبوك):");return
  if step=="add_cat":
   if "name" in st and "cat" not in st: c=fcat(txt,True) or cc(txt);sst(uid,{**st,"step":"add_sub2","cat":c});send(cid,"✏ اكتب القسم الفرعي (مثال: زيادة متابعين):");return
  if step=="add_sub2": sst(uid,{**st,"step":"add_price","sub":txt});send(cid,"✏ اكتب السعر لكل 1000 بالجنيه:");return
  if step=="add_price":
   pr=va(txt)
   if not pr: send(cid,"❌ اكتب سعر صح");return
   sst(uid,{**st,"step":"add_min","price":pr});send(cid,"✏ اكتب اقل كمية:");return
  if step=="add_min":
   mn=vi(txt)
   if not mn: send(cid,"❌ اكتب رقم صح");return
   sst(uid,{**st,"step":"add_max","min":mn});send(cid,"✏ اكتب اكبر كمية:");return
  if step=="add_max":
   mx=vi(txt)
   if not mx: send(cid,"❌ اكتب رقم صح");return
   sst(uid,{**st,"step":"add_desc","max":mx});send(cid,"✏ اكتب وصف الخدمة:");return
  if step=="add_desc":
   ps=gsv();nid=str(int(time.time()));ps.append({"id":nid,"cat":st.get("cat"),"subcat":st.get("sub"),"name":st.get("name"),"price":st.get("price"),"min":st.get("min"),"max":st.get("max"),"desc":txt,"active":True});ssv(ps);cst(uid);send(cid,"✅ تم اضافة الخدمة بنجاح");return
  if step=="edit_price":
   pr=va(txt)
   if not pr: send(cid,"❌ اكتب سعر صح");return
   ps=gsv()
   for x in ps:
    if str(x.get("id"))==str(st.get("pid")): x["price"]=pr
   ssv(ps);cst(uid);send(cid,"✅ تم تعديل السعر");return
  if step=="search_id":
   u=txt.strip();us=gus()
   if u not in us: send(cid,"❌ المستخدم مش موجود");cst(uid);return
   info=us[u];send(cid,f"👤 <b>{es(info.get('name',''))}</b>\n\n🆔 {u}\n👤 @{es(info.get('username',''))}\n💰 الرصيد: {gbal(u)} ج\n\nاكتب المبلغ اللي عايز تضيفه (او - للمبلغ للخصم):",[[{"text":"⬅ لوحة الادمن","callback_data":"apanel"}]]);sst(uid,{"step":"add_bal","target":u});return
  if step=="add_bal":
   a=va(txt)
   if a is None:
    try: a=float(txt)
    except: send(cid,"❌ اكتب رقم");return
   nb=abal(st.get("target"),a);cst(uid);send(cid,f"✅ تم تعديل الرصيد، الرصيد الجديد: {nb} ج");nuser(st.get("target"),f"💰 تم تعديل رصيدك\n\n💰 رصيدك الجديد: {nb} ج");return
  return
