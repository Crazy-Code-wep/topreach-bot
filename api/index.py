import os,json,requests,html,time,hmac
from flask import Flask,request,jsonify
app=Flask(__name__)
T=os.environ.get("BOT_TOKEN","")
A=os.environ.get("ADMIN_ID","")
U=os.environ.get("UPSTASH_REDIS_REST_URL","")
K=os.environ.get("UPSTASH_REDIS_REST_TOKEN","")
WS=os.environ.get("WEBHOOK_SECRET","")
API="https://api.tele"+"gram.org/bot"+T
VOD="01001399284";ETS="01116335907";SUP="@hamedanany"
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
 s=str(r).strip() if r is not None else ""
 return s if s else "عام"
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
def wipe(): ds("b:sv",[]);ds("b:cc",{});ds("b:hd",[]);ds("b:dl",[]);ds("b:od",[]);ds("b:tp",[]);ds("b:us",{});ds("b:sb",{})
def gsv():
 p=dg("b:sv",[])
 if not isinstance(p,list): return []
 o=[]
 for x in p:
  if not isinstance(x,dict): continue
  if x.get("cat") and x.get("name"):
   c=cc(x.get("cat"))
   if not c: continue
   x["cat"]=c;x["subcat"]=cs(x.get("subcat"));x.setdefault("active",True);x.setdefault("min",100);x.setdefault("max",10000);o.append(x)
 return o
def ssv(p): ds("b:sv",p)
def ghd():
 v=dg("b:hd",[])
 if not isinstance(v,list): return []
 return [cc(x) for x in v if cc(x) and "entity" not in str(x)]
def shd(v): ds("b:hd",v)
def gcu():
 v=dg("b:cc",{})
 if not isinstance(v,dict): return {}
 o={}
 for k,val in v.items():
  if "entity" in str(k) or "【" in str(k): continue
  ck=cc(k)
  if ck: o[ck]=val
 return o
def scu(v): ds("b:cc",v)
def gdl():
 v=dg("b:dl",[])
 if not isinstance(v,list): return []
 return [cc(x) for x in v if cc(x)]
def sdl(v): ds("b:dl",v)
def cem(c):
 c=cc(c)
 if c in gcu(): return gcu()[c]
 return EM[KN.index(c)] if c in KN else "📦"
def gall():
 cats=[]
 for c in KN:
  if c not in cats: cats.append(c)
 for p in gsv():
  x=cc(p["cat"])
  if x not in cats: cats.append(x)
 for c in gcu():
  x=cc(c)
  if x not in cats: cats.append(x)
 d=gdl();return [c for c in cats if c not in d and "entity" not in c]
def fcat(raw,inc=False):
 if not raw: return None
 t=str(raw).strip();lo=t.lower()
 mp={"انستا":0,"انستجرام":0,"فيسبوك":2,"فيس":2,"يوتيوب":3,"تيليجرام":4,"تليجرام":4,"واتساب":5,"تويتر":6,"سبوتيفاي":7,"كواي":8,"سناب":9,"ثريدز":10}
 if lo in mp: return KN[mp[lo]]
 hid=[] if inc else ghd()
 for c in gall():
  if c in hid: continue
  if c.lower()==lo: return c
 return None
def gsd():
 v=dg("b:sb",{})
 if not isinstance(v,dict): return {}
 o={}
 for k,val in v.items():
  if "entity" in str(k) or "【" in str(k): continue
  ck=cc(k)
  if ck: o[ck]=val
 return o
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
 v=dg(f"b:bal:{u}",0)
 try: return float(v)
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
  ns=[]
  for s in dg("b:sv",[]):
   if not isinstance(s,dict): continue
   cat=str(s.get("cat",""))
   if "entity" in cat or "【" in cat or "¦" in cat: continue
   s["cat"]=cc(cat);s["subcat"]=cs(s.get("subcat"));ns.append(s)
  ds("b:sv",ns)
  cu=dg("b:cc",{})
  if isinstance(cu,dict):
   nc={}
   for k,v in cu.items():
    if "entity" in str(k) or "【" in str(k): continue
    nc[cc(k)]=v
   ds("b:cc",nc)
  sb=dg("b:sb",{})
  if isinstance(sb,dict):
   nsb={}
   for k,v in sb.items():
    if "entity" in str(k) or "【" in str(k): continue
    nsb[cc(k)]=v
   ds("b:sb",nsb)
  for key in ["b:hd","b:dl"]:
   lst=dg(key,[])
   if isinstance(lst,list):
    nl=[]
    for x in lst:
     if "entity" in str(x) or "【" in str(x): continue
     cx=cc(x)
     if cx not in nl: nl.append(cx)
    ds(key,nl)
 except Exception as e: print("fix",e)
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
  cnt=len([x for x in ps if cc(x["cat"])==c])
  row.append({"text":f"{cem(c)} {c} ({cnt})","callback_data":f"cat:{c}"})
  if len(row)==2: kb.append(row);row=[]
 if row: kb.append(row)
 return kb
def skb(cat):
 cat=cc(cat);ps=[x for x in gsv() if cc(x["cat"])==cat and x.get("active",True)];kb=[]
 for s in gsub(cat):
  if s.get("hidden"): continue
  cnt=len([x for x in ps if (x.get("subcat") or "عام")==s["name"]])
  kb.append([{"text":f"📌 {s['name']} ({cnt})","callback_data":f"sub:{cat}|{s['name']}"}])
 kb.append([{"text":"⬅ المنصات","callback_data":"menu_shop"}]);return kb
def vkb(cat,sub):
 cat=cc(cat);kb=[]
 for p in [x for x in gsv() if cc(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active",True)]:
  kb.append([{"text":f"{cem(cat)} {es(p['name'])} - {es(p['price'])} ج / 1000","callback_data":f"prod:{p['id']}"}])
 kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"cat:{cat}"}]);return kb
def card(p,ad=False):
 st="🟢 شغالة" if p.get("active",True) else "🔴 واقفة"
 ai=f"\n🆔 {es(p['id'])}" if ad else ""
 return f"<b>{es(cem(p['cat']))} {es(p['name'])}</b>\n\n💰 السعر لكل 1000: {es(p['price'])} ج\n📦 اقل: {es(p['min'])} | اكبر: {es(p['max'])}\n📂 المنصة: {es(p['cat'])} | {st}{ai}\n📁 القسم: {es(p.get('subcat') or 'عام')}\n\n📝 {es(p.get('desc',''))}\n\n⚠ التنفيذ يدوي خلال 24 ساعة بعد تأكيد الدفع."
def takb(): return [[{"text":"50 ج","callback_data":"tamt:50"},{"text":"100 ج","callback_data":"tamt:100"}],[{"text":"200 ج","callback_data":"tamt:200"},{"text":"500 ج","callback_data":"tamt:500"}],[{"text":"1000 ج","callback_data":"tamt:1000"},{"text":"✏ مبلغ تاني","callback_data":"tcustom"}],[{"text":"❌ الغاء","callback_data":"tcancel"}]]
def tpkb(): return [[{"text":"🟣 فودافون كاش","callback_data":"tpay_vod"}],[{"text":"🟢 اتصالات كاش","callback_data":"tpay_ets"}],[{"text":"⬅ رجوع","callback_data":"tstart"}]]
def apanel(cid,mid=None):
 txt="<b>🛠 لوحة الادمن</b>"
 kb=[[{"text":"📂 المنصات","callback_data":"acats"}],[{"text":"📦 ادارة الخدمات","callback_data":"amanage"}],[{"text":"📋 الطلبات","callback_data":"aorders"}],[{"text":"💰 طلبات الشحن","callback_data":"atops"}],[{"text":"👥 المستخدمين","callback_data":"ausers"}],[{"text":"🧹 تنظيف","callback_data":"aclean"}],[{"text":"🗑 مسح كل حاجة","callback_data":"awipe"}]]
 if mid: edit(cid,mid,txt,kb)
 else: send(cid,txt,kb)
def start_msg(uid):
 bal=gbal(uid)
 return f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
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
  if "entity" in data or "【" in data:
   edit(cid,mid,"الزرار ده بايظ، اعمل /clean وبعدين /start");return
  if data=="menu_shop":
   edit(cid,mid,"🚀 اختر المنصة:",ckb());return
  if data.startswith("cat:"):
   c=cc(data[4:])
   if not c: edit(cid,mid,"المنصة مش موجودة");return
   edit(cid,mid,f"{cem(c)} {c}\nاختر القسم:",skb(c));return
  if data.startswith("sub:"):
   _,rest=data[4:].split("|",1);c=cc(rest.split("|")[0] if False else data[4:].split("|")[0]);sub=data[4:].split("|",1)[1] if "|" in data[4:] else "عام"
   edit(cid,mid,f"{cem(c)} {c} - {sub}\nاختر الخدمة:",vkb(c,sub));return
  if data.startswith("prod:"):
   pid=data[5:];p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: edit(cid,mid,"الخدمة مش موجودة");return
   kb=[[{"text":"🛒 اطلب دلوقتي","callback_data":f"order:{pid}"}],[{"text":"⬅ رجوع","callback_data":f"sub:{p['cat']}|{p.get('subcat') or 'عام'}"}]]
   edit(cid,mid,card(p),kb);return
  if data.startswith("order:"):
   pid=data[6:];p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: return
   sst(uid,{"step":"order_link","pid":pid});send(cid,"ابعت لينك الحساب / البوست:");return
  if data.startswith("opay_"):
   st=gst(uid);pid=st.get("pid");p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: return
   mode="balance" if data=="opay_bal" else "cash"
   st["pay"]=mode;cst(uid)
   if mode=="balance":
    qty=st.get("qty",p["min"]);total=p["price"]*qty/1000
    if gbal(uid)<total: send(cid,f"رصيدك مش كافي. محتاج {total} ج ورصيدك {gbal(uid)} ج. اشحن الاول.");return
    sbal(uid,gbal(uid)-total);ods=god();oid=len(ods)+1;ods.append({"id":oid,"uid":uid,"user":q["from"].get("username",""),"service":p["name"],"cat":p["cat"],"link":st.get("link",""),"qty":qty,"total":total,"pay":"balance","status":"pending","time":time.strftime("%Y-%m-%d %H:%M")});sod(ods);send(cid,f"✅ طلبك اتسجل #{oid}\n{es(p['name'])}\nالكمية: {qty}\nاتخصم {total} ج من رصيدك. رصيدك دلوقتي {gbal(uid)} ج");send(A,f"📋 طلب جديد #{oid}\nمن: @{q['from'].get('username','')}\n{p['name']}\nاللينك: {st.get('link','')}\nالكمية: {qty}\nالدفع: رصيد");return
   else:
    sst(uid,{"step":"order_pay_method","pid":pid,"link":st.get("link"),"qty":st.get("qty")});edit(cid,mid,"اختر طريقة الدفع:",[[{"text":"🟣 فودافون كاش","callback_data":"pay_vod"}],[{"text":"🟢 اتصالات كاش","callback_data":"pay_ets"}]]);return
  if data in ["pay_vod","pay_ets"]:
   st=gst(uid);pid=st.get("pid");p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: return
   m="فودافون كاش" if data=="pay_vod" else "اتصالات كاش";num=VOD if data=="pay_vod" else ETS;qty=st.get("qty",p["min"]);total=p["price"]*qty/1000;st["pay"]=m;st["total"]=total;sst(uid,{"step":"order_proof","pid":pid,"link":st.get("link"),"qty":qty,"pay":m,"total":total});send(cid,f"حول {total} ج على {m}\nالرقم: {num}\nوبعدين ابعت صورة التحويل هنا:");return
  if data=="tstart": edit(cid,mid,"💰 اختر مبلغ الشحن:",takb());return
  if data.startswith("tamt:"):
   amt=va(data[5:])
   if not amt: return
   sst(uid,{"step":"tpay","amt":amt});edit(cid,mid,f"هتشحن {amt} ج. اختر طريقة الدفع:",tpkb());return
  if data=="tcustom": sst(uid,{"step":"tcustom"});send(cid,"اكتب مبلغ الشحن:");return
  if data=="tcancel": cst(uid);edit(cid,mid,"اتلغى الشحن");return
  if data in ["tpay_vod","tpay_ets"]:
   st=gst(uid);amt=st.get("amt")
   if not amt: return
   m="فودافون كاش" if data=="tpay_vod" else "اتصالات كاش";num=VOD if data=="tpay_vod" else ETS;sst(uid,{"step":"tproof","amt":amt,"pay":m});send(cid,f"حول {amt} ج على {m}\nالرقم: {num}\nوبعدين ابعت صورة التحويل هنا:");return
  if data=="aclean": fix();edit(cid,mid,"✅ اتنضف. اعمل /start");return
  if data=="awipe":
   if not adm(uid): return
   wipe();edit(cid,mid,"✅ اتمسح كل حاجة");return
  if data=="acats":
   if not adm(uid): return
   kb=[]
   for c in gall():
    hid="🔴 مخفي" if c in ghd() else "🟢 ظاهر"
    kb.append([{"text":f"{cem(c)} {c} - {hid}","callback_data":f"acat:{c}"}])
   kb.append([{"text":"➕ اضافة منصة","callback_data":"addcat"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"aback"}]);edit(cid,mid,"📂 المنصات:",kb);return
  if data.startswith("acat:"):
   if not adm(uid): return
   c=cc(data[5:]);kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"ctog:{c}"}],[{"text":"🗑 حذف","callback_data":f"cdel:{c}"}],[{"text":"📁 الاقسام الفرعية","callback_data":f"asubs:{c}"}],[{"text":"⬅ المنصات","callback_data":"acats"}]];edit(cid,mid,f"{cem(c)} {c}",kb);return
  if data.startswith("ctog:"):
   if not adm(uid): return
   c=cc(data[5:]);h=ghd()
   if c in h: h.remove(c)
   else: h.append(c)
   shd(h);edit(cid,mid,f"✅ اتغيرت حالة {c}");return
  if data.startswith("cdel:"):
   if not adm(uid): return
   c=cc(data[5:]);d=gdl()
   if c not in d: d.append(c)
   sdl(d);h=ghd()
   if c in h: h.remove(c);shd(h)
   edit(cid,mid,f"✅ اتحذفت {c}");return
  if data=="addcat": sst(uid,{"step":"addcat"});send(cid,"اكتب اسم المنصة الجديدة:");return
  if data.startswith("asubs:"):
   if not adm(uid): return
   c=cc(data[6:]);kb=[]
   for s in gsub(c): kb.append([{"text":f"{s['name']} {'🔴' if s.get('hidden') else '🟢'}","callback_data":f"stog:{c}|{s['name']}"}])
   kb.append([{"text":"➕ اضافة قسم","callback_data":f"addsub:{c}"}]);kb.append([{"text":"⬅ المنصات","callback_data":"acats"}]);edit(cid,mid,f"📁 اقسام {c}:",kb);return
  if data.startswith("addsub:"):
   c=cc(data[7:]);sst(uid,{"step":"addsub","cat":c});send(cid,f"اكتب اسم القسم الجديد في {c}:");return
  if data.startswith("stog:"):
   _,rest=data[5:].split("|",1);c=cc(rest.split("|")[0]);name=rest.split("|",1)[1] if "|" in rest else rest
   d=gsd();lst=d.get(c,[])
   for s in lst:
    if isinstance(s,dict) and s.get("name")==name: s["hidden"]=not s.get("hidden",False)
   d[c]=lst;ssd(d);edit(cid,mid,"✅ اتغيرت حالة القسم");return
  if data=="amanage":
   if not adm(uid): return
   kb=[]
   for p in gsv(): kb.append([{"text":f"{cem(p['cat'])} {p['name']} - {'🟢' if p.get('active',True) else '🔴'}","callback_data":f"mprod:{p['id']}"}])
   kb.append([{"text":"➕ اضافة خدمة","callback_data":"addsvc"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"aback"}]);edit(cid,mid,"📦 الخدمات:",kb);return
  if data.startswith("mprod:"):
   if not adm(uid): return
   pid=data[6:];p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: return
   kb=[[{"text":"👁 اخفاء / اظهار","callback_data":f"mtog:{pid}"}],[{"text":"🗑 حذف","callback_data":f"mdel:{pid}"}],[{"text":"💰 تعديل السعر","callback_data":f"medit_price:{pid}"}],[{"text":"⬅ الخدمات","callback_data":"amanage"}]];edit(cid,mid,card(p,True),kb);return
  if data.startswith("mtog:"):
   pid=data[5:];ps=gsv()
   for p in ps:
    if str(p["id"])==pid: p["active"]=not p.get("active",True)
   ssv(ps);edit(cid,mid,"✅ اتغيرت حالة الخدمة");return
  if data.startswith("mdel:"):
   pid=data[5:];ssv([x for x in gsv() if str(x["id"])!=pid]);edit(cid,mid,"✅ اتحذفت الخدمة");return
  if data.startswith("medit_price:"):
   pid=data[12:];sst(uid,{"step":"edit_price","pid":pid});send(cid,"اكتب السعر الجديد لكل 1000:");return
  if data=="addsvc": sst(uid,{"step":"addsvc_name"});send(cid,"اكتب اسم الخدمة:");return
  if data=="aorders":
   if not adm(uid): return
   ods=[x for x in god() if x.get("status")=="pending"];txt="📋 الطلبات المعلقة:\n\n" if ods else "مفيش طلبات معلقة"
   kb=[]
   for o in ods[-10:]:
    txt+=f"#{o['id']} - {o.get('service','')} - {o.get('qty','')} - {o.get('total','')} ج - @{o.get('user','')}\n"
    kb.append([{"text":f"✅ قبول #{o['id']}","callback_data":f"aok:{o['id']}"},{"text":f"❌ رفض #{o['id']}","callback_data":f"ano:{o['id']}"}])
   kb.append([{"text":"⬅ لوحة الادمن","callback_data":"aback"}]);edit(cid,mid,txt,kb);return
  if data.startswith("aok:"):
   oid=int(data[4:]);ods=god()
   for o in ods:
    if o["id"]==oid: o["status"]="done"
   sod(ods);edit(cid,mid,f"✅ اتقبل الطلب #{oid}");send(str(ods[0]["uid"]) if ods else uid,"طلبك اتقبل وبيتنفذ");return
  if data.startswith("ano:"):
   oid=int(data[4:]);ods=god()
   for o in ods:
    if o["id"]==oid: o["status"]="rejected"
   sod(ods);edit(cid,mid,f"❌ اترفض الطلب #{oid}");return
  if data=="atops":
   if not adm(uid): return
   tps=[x for x in gtp() if x.get("status")=="pending"];txt="💰 طلبات الشحن:\n\n" if tps else "مفيش طلبات شحن"
   kb=[]
   for t in tps[-10:]:
    txt+=f"#{t['id']} - {t.get('amt','')} ج - {t.get('pay','')} - @{t.get('user','')}\n"
    kb.append([{"text":f"✅ قبول #{t['id']}","callback_data":f"tok:{t['id']}"},{"text":f"❌ رفض #{t['id']}","callback_data":f"tno:{t['id']}"}])
   kb.append([{"text":"⬅ لوحة الادمن","callback_data":"aback"}]);edit(cid,mid,txt,kb);return
  if data.startswith("tok:"):
   tid=int(data[4:]);tps=gtp()
   for t in tps:
    if t["id"]==tid: t["status"]="done";abal(t["uid"],t["amt"])
   stp(tps);edit(cid,mid,f"✅ اتشحن {tid}");return
  if data.startswith("tno:"):
   tid=int(data[4:]);tps=gtp()
   for t in tps:
    if t["id"]==tid: t["status"]="rejected"
   stp(tps);edit(cid,mid,f"❌ اترفض الشحن {tid}");return
  if data=="ausers":
   if not adm(uid): return
   us=gus();txt="👥 المستخدمين:\n\n"
   kb=[]
   for uid2,info in list(us.items())[-10:]:
    txt+=f"{info.get('name','')} @{info.get('username','')} - رصيد {gbal(uid2)} ج\n"
    kb.append([{"text":f"➕ شحن @{info.get('username','') or uid2}","callback_data":f"uadd:{uid2}"}])
   kb.append([{"text":"⬅ لوحة الادمن","callback_data":"aback"}]);edit(cid,mid,txt,kb);return
  if data.startswith("uadd:"):
   uid2=data[5:];sst(uid,{"step":"uadd","target":uid2});send(cid,"اكتب المبلغ اللي عايز تضيفه:");return
  if data=="aback": apanel(cid,mid);return
  return
 if "message" in upd:
  m=upd["message"];uid=str(m["from"]["id"]);cid=m["chat"]["id"];txt=(m.get("text") or "").strip();un=m["from"].get("username","");fn=m["from"].get("first_name","")
  reg(uid,un,fn)
  if txt=="/start":
   cst(uid);send(cid,start_msg(uid),bt=True);return
  if txt=="/admin":
   if not adm(uid): send(cid,"مش مسموح");return
   apanel(cid);return
  if txt=="/clean": fix();send(cid,"✅ اتنضف. اعمل /start");return
  if txt in ["🏠 القائمة","القائمة"]:
   cst(uid);send(cid,start_msg(uid),bt=True);return
  if txt in ["🚀 خدمات التزويد"]:
   send(cid,"🚀 اختر المنصة:",ckb());return
  if txt in ["📋 طلباتي"]:
   ods=[x for x in god() if str(x.get("uid"))==uid]
   if not ods: send(cid,"مفيش طلبات لسه");return
   t="📋 طلباتك:\n\n"
   for o in ods[-10:]: t+=f"#{o['id']} - {o.get('service','')} - {o.get('qty','')} - {o.get('total','')} ج - {o.get('status','')}\n"
   send(cid,t);return
  if txt in ["💰 شحن رصيد"]:
   send(cid,f"💰 رصيدك: {gbal(uid)} ج\nاختر مبلغ الشحن:",takb());return
  if txt in ["👤 حسابي"]:
   send(cid,f"👤 حسابك\n\nالاسم: {fn}\nاليوزر: @{un}\n💰 رصيدك: {gbal(uid)} ج\n🆔 {uid}");return
  if txt in ["🆘 الدعم"]: send(cid,f"🆘 الدعم: {SUP}");return
  st=gst(uid);step=st.get("step")
  if "photo" in m:
   if step in ["order_proof","tproof"]:
    if step=="order_proof":
     ods=god();oid=len(ods)+1;ods.append({"id":oid,"uid":uid,"user":un,"service":next((x["name"] for x in gsv() if str(x["id"])==str(st.get("pid"))),"لينك"),"cat":"","link":st.get("link",""),"qty":st.get("qty"),"total":st.get("total"),"pay":st.get("pay"),"status":"pending","time":time.strftime("%Y-%m-%d %H:%M")});sod(ods);cst(uid);send(cid,f"✅ طلبك اتسجل #{oid} وهيتراجع");send(A,f"📋 طلب جديد #{oid}\nمن: @{un}\n{st.get('link')}\nالكمية: {st.get('qty')}\nالدفع: {st.get('pay')} - {st.get('total')} ج\nاطلب صورة التحويل من العميل");return
    if step=="tproof":
     tps=gtp();tid=len(tps)+1;tps.append({"id":tid,"uid":uid,"user":un,"amt":st.get("amt"),"pay":st.get("pay"),"status":"pending","time":time.strftime("%Y-%m-%d %H:%M")});stp(tps);cst(uid);send(cid,f"✅ طلب الشحن اتسجل #{tid} وهيتراجع");send(A,f"💰 طلب شحن #{tid}\nمن: @{un}\nالمبلغ: {st.get('amt')} ج\nالطريقة: {st.get('pay')}");return
   send(cid,"ابعت صورة التحويل بعد ما تختار الخدمة / الشحن");return
  if not txt: return
  if step=="order_link":
   pid=st.get("pid");p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p: cst(uid);return
   sst(uid,{"step":"order_qty","pid":pid,"link":txt});send(cid,f"اكتب الكمية (من {p['min']} لـ {p['max']}):");return
  if step=="order_qty":
   q=vi(txt);pid=st.get("pid");p=next((x for x in gsv() if str(x["id"])==pid),None)
   if not p or not q or q<p["min"] or q>p["max"]: send(cid,f"اكتب كمية صح من {p['min']} لـ {p['max']}");return
   total=p["price"]*q/1000;sst(uid,{"step":"order_pay","pid":pid,"link":st.get("link"),"qty":q,"total":total});send(cid,f"الاجمالي: {total} ج\nاختر طريقة الدفع:",[[{"text":f"💰 رصيدي ({gbal(uid)} ج)","callback_data":"opay_bal"}],[{"text":"💳 كاش","callback_data":"opay_cash"}],[{"text":"❌ الغاء","callback_data":"tcancel"}]]);return
  if step=="tcustom":
   amt=va(txt)
   if not amt: send(cid,"اكتب رقم صح");return
   sst(uid,{"step":"tpay","amt":amt});send(cid,f"هتشحن {amt} ج. اختر طريقة الدفع:",tpkb());return
  if step=="addcat":
   c=fcat(txt,True) or txt.strip();cu=gcu()
   if c not in KN and c not in cu: cu[c]="📦";scu(cu)
   d=gdl()
   if c in d: d.remove(c);sdl(d)
   h=ghd()
   if c in h: h.remove(c);shd(h)
   cst(uid);send(cid,f"✅ اتضافت المنصة {c}");return
  if step=="addsub":
   c=cc(st.get("cat"));name=txt.strip();d=gsd();lst=d.get(c,[])
   if name not in [s.get("name") if isinstance(s,dict) else s for s in lst]: lst.append({"name":name,"hidden":False});d[c]=lst;ssd(d)
   cst(uid);send(cid,f"✅ اتضاف القسم {name} في {c}");return
  if step=="edit_price":
   pr=va(txt);pid=st.get("pid");ps=gsv()
   if not pr: send(cid,"اكتب سعر صح");return
   for p in ps:
    if str(p["id"])==str(pid): p["price"]=pr
   ssv(ps);cst(uid);send(cid,"✅ اتعدل السعر");return
  if step=="uadd":
   amt=va(txt);target=st.get("target")
   if not amt or not target: send(cid,"اكتب رقم صح");return
   nb=abal(target,amt);cst(uid);send(cid,f"✅ اتضاف {amt} ج. رصيد العميل بقى {nb} ج");send(target,f"✅ اتضاف لرصيدك {amt} ج. رصيدك دلوقتي {nb} ج");return
  if step=="addsvc_name": sst(uid,{"step":"addsvc_cat","name":txt});send(cid,"اكتب اسم المنصة:");return
  if step=="addsvc_cat":
   c=fcat(txt,True) or txt.strip();sst(uid,{"step":"addsvc_sub","name":st.get("name"),"cat":c});send(cid,"اكتب اسم القسم الفرعي:");return
  if step=="addsvc_sub": sst(uid,{"step":"addsvc_price","name":st.get("name"),"cat":st.get("cat"),"sub":txt});send(cid,"اكتب السعر لكل 1000:");return
  if step=="addsvc_price":
   pr=va(txt)
   if not pr: send(cid,"اكتب سعر صح");return
   sst(uid,{"step":"addsvc_min","name":st.get("name"),"cat":st.get("cat"),"sub":st.get("sub"),"price":pr});send(cid,"اكتب اقل كمية:");return
  if step=="addsvc_min":
   mn=vi(txt)
   if not mn: send(cid,"اكتب رقم صح");return
   sst(uid,{"step":"addsvc_max","name":st.get("name"),"cat":st.get("cat"),"sub":st.get("sub"),"price":st.get("price"),"min":mn});send(cid,"اكتب اكبر كمية:");return
  if step=="addsvc_max":
   mx=vi(txt)
   if not mx: send(cid,"اكتب رقم صح");return
   sst(uid,{"step":"addsvc_desc","name":st.get("name"),"cat":st.get("cat"),"sub":st.get("sub"),"price":st.get("price"),"min":st.get("min"),"max":mx});send(cid,"اكتب وصف الخدمة:");return
  if step=="addsvc_desc":
   ps=gsv();nid=str(int(time.time())%1000000);ps.append({"id":nid,"name":st.get("name"),"cat":cc(st.get("cat")),"subcat":cs(st.get("sub")),"price":st.get("price"),"min":st.get("min"),"max":st.get("max"),"desc":txt,"active":True});ssv(ps);cst(uid);send(cid,f"✅ اتضافت الخدمة {st.get('name')}");return
  send(cid,"اعمل /start عشان تشوف القايمة",bt=True);return
