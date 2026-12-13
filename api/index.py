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
  sv=dg("b:sv",[])
  if isinstance(sv,list):
   ns=[]
   for s in sv:
    if not isinstance(s,dict): continue
    cat=str(s.get("cat",""))
    if "entity" in cat or "【" in cat or "¦" in cat: continue
    s["cat"]=cc(cat);s["subcat"]=cs(s.get("subcat"));ns.append(s)
   ds("b:sv",ns)
  cu=dg("b:cc",{})
  if isinstance(cu,dict): ds("b:cc",{cc(k):v for k,v in cu.items() if "entity" not in str(k) and "【" not in str(k)})
  sb=dg("b:sb",{})
  if isinstance(sb,dict): ds("b:sb",{cc(k):v for k,v in sb.items() if "entity" not in str(k) and "【" not in str(k)})
  for key in ["b:hd","b:dl"]:
   lst=dg(key,[])
   if isinstance(lst,list): ds(key,[cc(x) for x in lst if "entity" not in str(x) and "【" not in str(x) and cc(x)])
 except Exception as e: print("fix",e)

def tg(m,d):
 try: requests.post(f"{API}/{m}",json=d,timeout=10)
 except: pass
def ans(cb,text=""):
 try: requests.post(f"{API}/answerCallbackQuery",json={"callback_query_id":cb,"text":text,"show_alert":False},timeout=5)
 except: pass
BT={"keyboard":[[{"text":"🏠 القائمة"},{"text":"🚀 خدمات التزويد"},{"text":"📋 طلباتي"}],[{"text":"💰 شحن رصيد"},{"text":"👤 حسابي"}],[{"text":"🆘 الدعم"}]],"resize_keyboard":True,"is_persistent":True}
def send(cid,t,kb=None,bt=False):
 d={"chat_id":cid,"text":t,"parse_mode":"HTML"}
 # FIX: inline wins - BT was overwriting inline keyboards and made 'اختر المنصة' empty
 # bottom keyboard is persistent, it stays even when we send inline only
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 elif bt: d["reply_markup"]=BT
 tg("sendMessage",d)
def edit(cid,mid,t,kb=None):
 d={"chat_id":cid,"message_id":mid,"text":t,"parse_mode":"HTML"}
 if kb: d["reply_markup"]={"inline_keyboard":kb}
 try: requests.post(f"{API}/editMessageText",json=d,timeout=10)
 except: send(cid,t,kb)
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
 for idx,c in enumerate(cats):
  cnt=len([x for x in ps if cc(x["cat"])==c])
  row.append({"text":f"{cem(c)} {c} ({cnt})","callback_data":f"c{idx}"})
  if len(row)==2: kb.append(row);row=[]
 if row: kb.append(row)
 kb.append([{"text":"🏠 القائمة","callback_data":"home"}])
 return kb
def skb(cat):
 cat=cc(cat);ps=[x for x in gsv() if cc(x["cat"])==cat and x.get("active",True)];kb=[]
 subs=[s for s in gsub(cat) if not s.get("hidden")]
 for i,s in enumerate(subs):
  cnt=len([x for x in ps if (x.get("subcat") or "عام")==s["name"]])
  kb.append([{"text":f"📌 {s['name']} ({cnt})","callback_data":f"s{KN.index(cat) if cat in KN else 99}:{i}"}])
 kb.append([{"text":"⬅ المنصات","callback_data":"shop"}]);return kb
def vkb(cat,sub):
 cat=cc(cat);kb=[]
 lst=[x for x in gsv() if cc(x["cat"])==cat and (x.get("subcat") or "عام")==sub and x.get("active",True)]
 for p in lst:
  kb.append([{"text":f"{cem(cat)} {es(p['name'])} - {es(p['price'])} ج / 1000","callback_data":f"p{p['id']}"}])
 kb.append([{"text":"⬅ الاقسام الفرعية","callback_data":f"c{KN.index(cat) if cat in KN else 99}"}]);return kb
def card(p,ad=False):
 st="🟢 شغالة" if p.get("active",True) else "🔴 واقفة"
 ai=f"\n🆔 {es(p['id'])}" if ad else ""
 return f"<b>{es(cem(p['cat']))} {es(p['name'])}</b>\n\n💰 السعر لكل 1000: {es(p['price'])} ج\n📦 اقل: {es(p['min'])} | اكبر: {es(p['max'])}\n📂 المنصة: {es(p['cat'])} | {st}{ai}\n📁 القسم: {es(p.get('subcat') or 'عام')}\n\n📝 {es(p.get('desc',''))}\n\n⚠ التنفيذ يدوي خلال 24 ساعة بعد تأكيد الدفع."
def takb(): return [[{"text":"50 ج","callback_data":"ta50"},{"text":"100 ج","callback_data":"ta100"}],[{"text":"200 ج","callback_data":"ta200"},{"text":"500 ج","callback_data":"ta500"}],[{"text":"1000 ج","callback_data":"ta1000"},{"text":"✏ مبلغ تاني","callback_data":"tcu"}],[{"text":"❌ الغاء","callback_data":"tcx"}]]
def tpkb(): return [[{"text":"🟣 فودافون كاش","callback_data":"tpv"}],[{"text":"🟢 اتصالات كاش","callback_data":"tpe"}],[{"text":"⬅ رجوع","callback_data":"tst"}]]
def apanel(cid,mid=None):
 ords=god();tops=gtp();sv=gsv();us=gus()
 pend=len([o for o in ords if o.get("status") in ["pending","waiting","in_progress"]])
 pend_t=len([t for t in tops if t.get("status")=="pending"])
 txt=f"🛠 <b>لوحة الادمن</b>\n\n📦 طلبات شراء معلقة: {pend}\n⏳ بيع معلق: 0\n💰 شحن معلق: {pend_t}\n🏧 سحب معلق: 0\n📦 إجمالي المنتجات: {len(sv)}\n👥 المستخدمين: {len(us)}"
 kb=[[{"text":f"📦 طلبات الشراء ({pend})","callback_data":"ao"}],[{"text":"📂 إدارة الأقسام","callback_data":"ac"}],[{"text":"📦 إدارة المنتجات","callback_data":"am"}],[{"text":f"💰 شحن معلق ({pend_t})","callback_data":"at"}],[{"text":"➕ إضافة خدمة","callback_data":"add"}],[{"text":"🔍 بحث ب ID مستخدم","callback_data":"ase"}],[{"text":"👥 المستخدمين","callback_data":"au"}],[{"text":"🧹 تنظيف","callback_data":"acl"}],[{"text":"🗑 مسح كل حاجة","callback_data":"aw"}]]
 if mid: edit(cid,mid,txt,kb)
 else: send(cid,txt,kb)
def start_msg(uid):
 bal=gbal(uid)
 return f"👋 أهلاً بيك في TopReach\n\n🚀 خدمات تزويد لكل المنصات\n💰 رصيدك: {bal} ج\n💳 الدفع فودافون كاش و اتصالات كاش\n⚡ التنفيذ يدوي بعد تأكيد الدفع"
def notify_admin_order(o):
 if not A: return
 txt=f"🔔 <b>طلب جديد!</b>\n\n🆔 #{o['id']}\n👤 العميل: {es(o.get('user_name',''))} ({o['user']})\n📦 الخدمة: {es(o.get('service_name',''))}\n🔗 الرابط: {es(o.get('link',''))}\n📦 الكمية: {es(o.get('qty',''))}\n💰 الاجمالي: {es(o.get('total',''))} ج\n💳 الدفع: {es(o.get('pay_method',''))}"
 kb=[[{"text":"✅ قبول","callback_data":f"ok{o['id']}"},{"text":"❌ رفض","callback_data":f"no{o['id']}"}],[{"text":"✅ تم التنفيذ","callback_data":f"dn{o['id']}"}]]
 send(A,txt,kb)
def notify_admin_topup(t):
 if not A: return
 txt=f"🔔 <b>طلب شحن جديد!</b>\n\n🆔 #{t['id']}\n👤 العميل: {es(t.get('user_name',''))} ({t['user']})\n💰 المبلغ: {es(t['amount'])} ج\n💳 الطريقة: {es(t.get('method',''))}\n🧾 الاثبات: {es(t.get('proof',''))}"
 kb=[[{"text":"✅ قبول الشحن","callback_data":f"tk{t['id']}"},{"text":"❌ رفض","callback_data":f"tn{t['id']}"}]]
 send(A,txt,kb)
def notify_user(uid,txt): send(uid,txt)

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
  q=upd["callback_query"];uid=str(q["from"]["id"]);data=q.get("data","") or "";cid=q["message"]["chat"]["id"];mid=q["message"]["message_id"];cbid=q.get("id","")
  ans(cbid)
  if "entity" in data or "【" in data: edit(cid,mid,"الزرار ده بايظ، جرب /start من جديد",[[{"text":"🏠 القائمة","callback_data":"home"}]]);return
  reg(uid,q["from"].get("username",""),q["from"].get("first_name",""))
  # home / shop
  if data=="home":
   edit(cid,mid,start_msg(uid),[[{"text":"🚀 خدمات التزويد","callback_data":"shop"}],[{"text":"💰 شحن رصيد","callback_data":"tst"},{"text":"👤 حسابي","callback_data":"acc"}],[{"text":"📋 طلباتي","callback_data":"my"}]]);return
  if data=="shop": edit(cid,mid,"🚀 <b>اختر المنصة:</b>",ckb());return
  if data.startswith("c") and data[1:].isdigit():
   idx=int(data[1:]);cats=gall()
   if idx<0 or idx>=len(cats): edit(cid,mid,"المنصة مش موجودة",ckb());return
   cat=cats[idx];edit(cid,mid,f"{cem(cat)} <b>{es(cat)}</b>\n\nاختر القسم الفرعي:",skb(cat));return
  if data.startswith("s") and ":" in data:
   try:
    ci=int(data[1:].split(":")[0]);si=int(data.split(":")[1])
   except: return
   cats=gall()
   if ci>=len(cats): return
   cat=cats[ci];subs=gsub(cat)
   if si>=len(subs): return
   sub=subs[si]["name"];edit(cid,mid,f"📁 <b>{es(sub)}</b> في {es(cat)}\n\nاختر الخدمة:",vkb(cat,sub));return
  if data.startswith("p") and data[1:].isdigit():
   pid=data[1:];p=None
   for x in gsv():
    if str(x["id"])==pid: p=x;break
   if not p: edit(cid,mid,"الخدمة مش موجودة",ckb());return
   sst(uid,{"step":"ord_link","pid":pid})
   edit(cid,mid,card(p)+"\n\n🔗 <b>ابعت لينك البوست / الحساب لخدمة التزويد</b>\nلازم يبدأ بـ https://",[[{"text":"❌ الغاء","callback_data":"cx"}]]);return
  if data=="cx": cst(uid);edit(cid,mid,start_msg(uid),[[{"text":"🚀 خدمات التزويد","callback_data":"shop"}]]);return
  # order pay buttons - THE FIXED ONES
  if data=="opb":
   st=gst(uid)
   if st.get("step")!="ord_pay": edit(cid,mid,"الطلب انتهى، ابدأ من جديد",ckb());return
   pid=st.get("pid");p=None
   for x in gsv():
    if str(x["id"])==str(pid): p=x;break
   if not p: cst(uid);edit(cid,mid,"الخدمة مش موجودة");return
   total=float(st.get("total",0));bal=gbal(uid)
   if bal<total: edit(cid,mid,f"❌ رصيدك مش كفاية\nرصيدك: {bal} ج\nالمطلوب: {total} ج\nاشحن رصيد الأول",[[{"text":"💰 شحن رصيد","callback_data":"tst"}]]);return
   sbal(uid,bal-total)
   ords=god();oid=str(int(time.time())%1000000)
   o={"id":oid,"user":uid,"user_name":q["from"].get("username","") or q["from"].get("first_name",""),"service_name":p["name"],"service_id":pid,"link":st.get("link",""),"qty":st.get("qty",0),"total":total,"pay_method":"رصيد","status":"pending","time":time.strftime("%Y-%m-%d %H:%M")}
   ords.append(o);sod(ords);cst(uid)
   edit(cid,mid,f"✅ <b>تم استلام طلبك!</b>\n\n🆔 #{oid}\n📦 {es(p['name'])}\n📦 الكمية: {es(st.get('qty'))}\n💰 تم خصم {total} ج من رصيدك\n💰 رصيدك الحالي: {gbal(uid)} ج\n\nحالة الطلب: قيد المراجعة ⏳")
   notify_admin_order(o);return
  if data=="opc":
   st=gst(uid)
   if st.get("step")!="ord_pay": edit(cid,mid,"الطلب انتهى، ابدأ من جديد",ckb());return
   sst(uid,{**st,"step":"ord_pay_cash","pay_choice":"cash"})
   edit(cid,mid,"💳 <b>اختر طريقة الدفع كاش:</b>",[[{"text":"🟣 فودافون كاش","callback_data":"opv"}],[{"text":"🟢 اتصالات كاش","callback_data":"ope"}],[{"text":"⬅ رجوع","callback_data":"opback"}]]);return
  if data=="opback":
   st=gst(uid);total=st.get("total",0);bal=gbal(uid)
   edit(cid,mid,f"💰 <b>الاجمالي: {total} ج</b>\n\nاختر طريقة الدفع:",[[{"text":f"💰 ادفع من الرصيد ({bal} ج)","callback_data":"opb"}],[{"text":"💳 ادفع كاش (فودافون / اتصالات)","callback_data":"opc"}],[{"text":"❌ الغاء","callback_data":"cx"}]]);return
  if data in ["opv","ope"]:
   st=gst(uid)
   if st.get("step") not in ["ord_pay","ord_pay_cash"]: edit(cid,mid,"الطلب انتهى",ckb());return
   method="فودافون كاش" if data=="opv" else "اتصالات كاش";num=VOD if data=="opv" else ETS
   sst(uid,{**st,"step":"ord_proof","method":method})
   edit(cid,mid,f"💳 <b>الدفع عبر {method}</b>\n\n💰 المبلغ: {st.get('total')} ج\n📱 حول على الرقم:\n<code>{num}</code>\n\nبعد التحويل ابعت صورة الاثبات او رقم العملية هنا.")
   return
  # topup
  if data=="tst": edit(cid,mid,"💰 <b>شحن رصيد</b>\n\nاختر المبلغ:",takb());return
  if data.startswith("ta") and data[2:].isdigit():
   amt=data[2:];sst(uid,{"step":"top_pay","amount":float(amt)});edit(cid,mid,f"💰 المبلغ: {amt} ج\n\nاختر طريقة الشحن:",tpkb());return
  if data=="tcu": sst(uid,{"step":"top_amt"});edit(cid,mid,"✏ اكتب مبلغ الشحن بالجنيه:");return
  if data=="tcx": cst(uid);edit(cid,mid,start_msg(uid),[[{"text":"🚀 خدمات التزويد","callback_data":"shop"}]]);return
  if data in ["tpv","tpe"]:
   st=gst(uid)
   if st.get("step")!="top_pay": edit(cid,mid,"ابدأ الشحن من جديد",takb());return
   method="فودافون كاش" if data=="tpv" else "اتصالات كاش";num=VOD if data=="tpv" else ETS
   sst(uid,{**st,"step":"top_proof","method":method})
   edit(cid,mid,f"💳 <b>الشحن عبر {method}</b>\n\n💰 المبلغ: {st.get('amount')} ج\n📱 حول على الرقم:\n<code>{num}</code>\n\nبعد التحويل ابعت صورة الاثبات او رقم العملية هنا.");return
  # my orders / account
  if data=="my":
   ords=[o for o in god() if str(o.get("user"))==uid]
   if not ords: edit(cid,mid,"📋 ماعندكش طلبات لسه",[[{"text":"🚀 اطلب دلوقتي","callback_data":"shop"}]]);return
   txt="📋 <b>طلباتي:</b>\n\n"
   for o in ords[-10:]:
    stmap={"pending":"⏳ معلق","waiting":"⏳ معلق","in_progress":"⚡ جاري التنفيذ","done":"✅ تم","rejected":"❌ مرفوض","cancelled":"❌ ملغي"}
    txt+=f"🆔 #{o['id']} | {es(o.get('service_name',''))} | {es(o.get('qty',''))} | {es(o.get('total',''))} ج | {stmap.get(o.get('status'),'⏳')}\n"
   edit(cid,mid,txt,[[{"text":"🏠 القائمة","callback_data":"home"}]]);return
  if data=="acc":
   bal=gbal(uid);ords=[o for o in god() if str(o.get("user"))==uid]
   edit(cid,mid,f"👤 <b>حسابي</b>\n\n🆔 ID: <code>{uid}</code>\n💰 الرصيد: {bal} ج\n📋 عدد طلباتي: {len(ords)}\n\nللدعم: {SUP}",[[{"text":"💰 شحن رصيد","callback_data":"tst"},{"text":"📋 طلباتي","callback_data":"my"}]]);return
  # admin callbacks - part 2 handled in next chunk via fallback
  if adm(uid):
   if handle_admin_cb(uid,cid,mid,data,q): return
  edit(cid,mid,"الزرار ده مش شغال دلوقتي، جرب /start",[[{"text":"🏠 القائمة","callback_data":"home"}]]);return

def handle_admin_cb(uid,cid,mid,data,q):
 # robust toggle: handle old/new formats: mt189885, mt:189885, toggle:189885, tog189885, تشغيل...
 import re as _re
 _m=_re.search(r'(\d{4,})', data or "")
 _low=(data or "").lower()
 if ("toggle" in _low or "tog" in _low or _low.startswith("mt") or _low.startswith("t:") or "تشغيل" in data) and _m and not data.startswith("tk") and not data.startswith("tn") and not data.startswith("tv"):
  pid=_m.group(1);sv=gsv()
  for pp in sv:
   if str(pp["id"])==pid:
    pp["active"]=not pp.get("active",True);ssv(sv)
    edit(cid,mid,f"تم {'تشغيل' if pp['active'] else 'ايقاف'} {pp['name']}")
    # show card again
    return handle_admin_cb(uid,cid,mid,f"mv{pid}",q)
  edit(cid,mid,"الخدمة مش موجودة");return True
 # robust delete/edit old formats
 if ("delete" in _low or "del" in _low or "حذف" in data) and _m and not data.startswith("md"):
  pid=_m.group(1);sv=[x for x in gsv() if str(x["id"])!=pid];ssv(sv);edit(cid,mid,"🗑 تم حذف الخدمة");return handle_admin_cb(uid,cid,mid,"am",q)

 if data=="ao":
  ords=[o for o in god() if o.get("status") in ["pending","waiting","in_progress"]]
  if not ords: edit(cid,mid,"📦 مفيش طلبات معلقة",[[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
  edit(cid,mid,f"📦 <b>طلبات الشراء ({len(ords)})</b>\n\nاختر طلب:",[[{"text":f"#{o['id']} | {o.get('service_name','')[:20]} | {o.get('total','')} ج","callback_data":f"av{o['id']}"}] for o in ords[-10:]]+[[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
 if data.startswith("av") and data[2:].isdigit():
  oid=data[2:];o=None
  for x in god():
   if str(x["id"])==oid: o=x;break
  if not o: edit(cid,mid,"الطلب مش موجود");return True
  txt=f"📦 <b>طلب #{oid}</b>\n\n👤 العميل: {es(o.get('user_name',''))} ({o['user']})\n📦 الخدمة: {es(o.get('service_name',''))}\n🔗 الرابط: {es(o.get('link',''))}\n📦 الكمية: {es(o.get('qty',''))}\n💰 الاجمالي: {es(o.get('total',''))} ج\n💳 الدفع: {es(o.get('pay_method',''))}\n📌 الحالة: {es(o.get('status',''))}"
  kb=[[{"text":"✅ قبول","callback_data":f"ok{oid}"},{"text":"❌ رفض","callback_data":f"no{oid}"}],[{"text":"✅ تم التنفيذ","callback_data":f"dn{oid}"}],[{"text":"⬅ الطلبات","callback_data":"ao"}]]
  edit(cid,mid,txt,kb);return True
 if data.startswith("ok") and data[2:].isdigit():
  oid=data[2:];ords=god()
  for o in ords:
   if str(o["id"])==oid:
    o["status"]="in_progress";sod(ords);edit(cid,mid,f"✅ تم قبول الطلب #{oid} وجاري التنفيذ");notify_user(o["user"],f"✅ <b>تم قبول طلبك #{oid}</b>\n\n📦 {es(o.get('service_name',''))}\n📦 الكمية: {es(o.get('qty',''))}\n⚡ جاري التنفيذ دلوقتي");return True
  edit(cid,mid,"الطلب مش موجود");return True
 if data.startswith("no") and data[2:].isdigit():
  oid=data[2:];ords=god()
  for o in ords:
   if str(o["id"])==oid:
    o["status"]="rejected";sod(ords)
    if o.get("pay_method")=="رصيد": abal(o["user"],float(o.get("total",0)))
    edit(cid,mid,f"❌ تم رفض الطلب #{oid} وتم ارجاع الرصيد لو كان مدفوع بالرصيد");notify_user(o["user"],f"❌ <b>تم رفض طلبك #{oid}</b>\n\n📦 {es(o.get('service_name',''))}\n💰 لو دفعت بالرصيد تم ارجاع {es(o.get('total',''))} ج لرصيدك");return True
  edit(cid,mid,"الطلب مش موجود");return True
 if data.startswith("dn") and data[2:].isdigit():
  oid=data[2:];ords=god()
  for o in ords:
   if str(o["id"])==oid: o["status"]="done";sod(ords);edit(cid,mid,f"✅ تم انهاء الطلب #{oid}");notify_user(o["user"],f"✅ <b>تم تنفيذ طلبك #{oid} بنجاح!</b>\n\n📦 {es(o.get('service_name',''))}\nشكراً لاستخدامك TopReach 🚀");return True
  edit(cid,mid,"الطلب مش موجود");return True
 if data=="at":
  tops=[t for t in gtp() if t.get("status")=="pending"]
  if not tops: edit(cid,mid,"💰 مفيش طلبات شحن معلقة",[[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
  edit(cid,mid,f"💰 <b>شحن معلق ({len(tops)})</b>",[[{"text":f"#{t['id']} | {t.get('amount','')} ج | {t.get('user_name','')}","callback_data":f"tv{t['id']}"}] for t in tops[-10:]]+[[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
 if data.startswith("tv") and data[2:].isdigit():
  tid=data[2:];t=None
  for x in gtp():
   if str(x["id"])==tid: t=x;break
  if not t: edit(cid,mid,"طلب الشحن مش موجود");return True
  edit(cid,mid,f"💰 <b>شحن #{tid}</b>\n\n👤 {es(t.get('user_name',''))} ({t['user']})\n💰 المبلغ: {es(t.get('amount'))} ج\n💳 الطريقة: {es(t.get('method',''))}\n🧾 الاثبات: {es(t.get('proof',''))}",[[{"text":"✅ قبول","callback_data":f"tk{tid}"},{"text":"❌ رفض","callback_data":f"tn{tid}"}],[{"text":"⬅ الشحن","callback_data":"at"}]]);return True
 if data.startswith("tk") and data[2:].isdigit():
  tid=data[2:];tops=gtp()
  for t in tops:
   if str(t["id"])==tid: t["status"]="approved";stp(tops);nb=abal(t["user"],float(t.get("amount",0)));edit(cid,mid,f"✅ تم قبول شحن #{tid}\nرصيد العميل الجديد: {nb} ج");notify_user(t["user"],f"✅ <b>تم قبول شحنك!</b>\n\n💰 المبلغ: {es(t.get('amount'))} ج\n💰 رصيدك الحالي: {nb} ج\nتقدر تطلب دلوقتي 🚀");return True
  edit(cid,mid,"طلب الشحن مش موجود");return True
 if data.startswith("tn") and data[2:].isdigit():
  tid=data[2:];tops=gtp()
  for t in tops:
   if str(t["id"])==tid: t["status"]="rejected";stp(tops);edit(cid,mid,f"❌ تم رفض شحن #{tid}");notify_user(t["user"],f"❌ <b>تم رفض طلب الشحن #{tid}</b>\n\n💰 المبلغ: {es(t.get('amount'))} ج\nتواصل مع الدعم: {SUP}");return True
  edit(cid,mid,"طلب الشحن مش موجود");return True
 if data=="ac":
  cats=gall();hid=ghd()
  txt="📂 <b>إدارة الأقسام / المنصات</b>\n\n"
  for c in cats: txt+=f"{cem(c)} {c} {'🔴 مخفي' if c in hid else '🟢 ظاهر'}\n"
  kb=[]
  for i,c in enumerate(cats): kb.append([{"text":f"{cem(c)} {c} {'👁' if c in hid else '🙈'}","callback_data":f"ct{i}"},{"text":"🗑","callback_data":f"cd{i}"}])
  kb.append([{"text":"➕ إضافة منصة","callback_data":"acadd"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"ap"}])
  edit(cid,mid,txt,kb);return True
 if data.startswith("ct") and data[2:].isdigit():
  i=int(data[2:]);cats=gall()
  if i>=len(cats): return True
  c=cats[i];hid=ghd()
  if c in hid: hid.remove(c)
  else: hid.append(c)
  shd(hid);return handle_admin_cb(uid,cid,mid,"ac",q)
 if data.startswith("cd") and data[2:].isdigit():
  i=int(data[2:]);cats=gall()
  if i>=len(cats): return True
  c=cats[i];dl=gdl();dl.append(c);sdl(dl);edit(cid,mid,f"🗑 تم حذف {c}");return handle_admin_cb(uid,cid,mid,"ac",q)
 if data=="acadd": sst(uid,{"step":"add_cat"});edit(cid,mid,"✏ اكتب اسم المنصة الجديدة:");return True
 if data=="am":
  sv=gsv()
  if not sv: edit(cid,mid,"📦 مفيش خدمات لسه",[[{"text":"➕ إضافة خدمة","callback_data":"add"}],[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
  kb=[]
  for p in sv[-10:]: kb.append([{"text":f"{'🟢' if p.get('active',True) else '🔴'} {p['name'][:25]} - {p['price']} ج","callback_data":f"mv{p['id']}"}])
  kb.append([{"text":"➕ إضافة خدمة","callback_data":"add"}]);kb.append([{"text":"⬅ لوحة الادمن","callback_data":"ap"}])
  edit(cid,mid,f"📦 <b>إدارة المنتجات ({len(sv)})</b>\n\nاختر خدمة للتعديل:",kb);return True
 if data.startswith("mv") and data[2:].isdigit():
  pid=data[2:];p=None
  for x in gsv():
   if str(x["id"])==pid: p=x;break
  if not p: edit(cid,mid,"الخدمة مش موجودة");return True
  sst(uid,{"step":"admin_view_service","pid":pid})
  edit(cid,mid,card(p,True),[[{"text":"🔄 تشغيل / ايقاف","callback_data":f"mt{pid}"},{"text":"🗑 حذف","callback_data":f"md{pid}"}],[{"text":"✏ تعديل السعر","callback_data":f"me{pid}"}],[{"text":"⬅ المنتجات","callback_data":"am"}]]);return True
 if data.startswith("mt") and data[2:].isdigit():
  pid=data[2:];sv=gsv()
  for p in sv:
   if str(p["id"])==pid: p["active"]=not p.get("active",True);ssv(sv);edit(cid,mid,f"تم {'تشغيل' if p['active'] else 'ايقاف'} {p['name']}");return handle_admin_cb(uid,cid,mid,f"mv{pid}",q)
  return True
 if data.startswith("md") and data[2:].isdigit():
  pid=data[2:];sv=[x for x in gsv() if str(x["id"])!=pid];ssv(sv);edit(cid,mid,"🗑 تم حذف الخدمة");return handle_admin_cb(uid,cid,mid,"am",q)
 if data.startswith("me") and data[2:].isdigit():
  pid=data[2:];sst(uid,{"step":"edit_price","pid":pid});edit(cid,mid,"✏ اكتب السعر الجديد لكل 1000:");return True
 if data=="add": sst(uid,{"step":"add_name"});edit(cid,mid,"➕ <b>إضافة خدمة جديدة</b>\n\n1️⃣ اكتب اسم الخدمة:");return True
 if data=="au":
  us=gus()
  if not us: edit(cid,mid,"👥 مفيش مستخدمين لسه",[[{"text":"⬅ لوحة الادمن","callback_data":"ap"}]]);return True
  txt="👥 <b>المستخدمين</b>\n\n"
  kb=[]
  for uid2,info in list(us.items())[-10:]:
   bal=gbal(uid2);txt+=f"👤 {info.get('username','')} ({uid2}) - رصيد {bal} ج\n";kb.append([{"text":f"👤 {info.get('username','') or uid2} - {bal} ج","callback_data":f"uv{uid2}"}])
  kb.append([{"text":"⬅ لوحة الادمن","callback_data":"ap"}]);edit(cid,mid,txt,kb);return True
 if data.startswith("uv") and data[2:]:
  tuid=data[2:];bal=gbal(tuid);info=gus().get(tuid,{})
  edit(cid,mid,f"👤 <b>مستخدم {tuid}</b>\n\nاسم: {es(info.get('name',''))}\nيوزر: @{es(info.get('username',''))}\n💰 الرصيد: {bal} ج",[[{"text":"➕ إضافة رصيد","callback_data":f"ub{tuid}"},{"text":"➖ خصم رصيد","callback_data":f"ud{tuid}"}],[{"text":"⬅ المستخدمين","callback_data":"au"}]]);return True
 if data.startswith("ub") and data[2:]:
  tuid=data[2:];sst(uid,{"step":"add_bal","tuid":tuid});edit(cid,mid,"✏ اكتب مبلغ الإضافة:");return True
 if data.startswith("ud") and data[2:]:
  tuid=data[2:];sst(uid,{"step":"ded_bal","tuid":tuid});edit(cid,mid,"✏ اكتب مبلغ الخصم:");return True
 if data=="ase": sst(uid,{"step":"search_id"});edit(cid,mid,"🔍 اكتب ID المستخدم للبحث:");return True
 if data=="acl": fix();edit(cid,mid,"🧹 تم تنظيف الأقسام البايظة");return handle_admin_cb(uid,cid,mid,"ap",q)
 if data=="aw":
  edit(cid,mid,"⚠ متأكد تمسح كل حاجة؟",[[{"text":"✅ نعم امسح","callback_data":"awyes"},{"text":"❌ لا","callback_data":"ap"}]]);return True
 if data=="awyes":
  from copy import deepcopy
  wipe();edit(cid,mid,"🗑 تم مسح كل حاجة");return True
 if data=="ap": apanel(cid,mid);return True
 return False

_old_handle=handle
def handle(upd):
 if "callback_query" in upd: return _old_handle(upd)
 if "message" not in upd: return
 m=upd["message"];uid=str(m["from"]["id"]);cid=m["chat"]["id"];text=(m.get("text") or "").strip();photo=m.get("photo")
 reg(uid,m["from"].get("username",""),m["from"].get("first_name",""))
 # photo proof handling
 if photo:
  st=gst(uid)
  if st.get("step")=="ord_proof":
   pid=st.get("pid");p=None
   for x in gsv():
    if str(x["id"])==str(pid): p=x;break
   if not p: cst(uid);send(cid,"الخدمة مش موجودة");return
   ords=god();oid=str(int(time.time())%1000000)
   o={"id":oid,"user":uid,"user_name":m["from"].get("username","") or m["from"].get("first_name",""),"service_name":p["name"],"service_id":pid,"link":st.get("link",""),"qty":st.get("qty",0),"total":st.get("total",0),"pay_method":st.get("method","كاش"),"status":"pending","proof":"صورة","time":time.strftime("%Y-%m-%d %H:%M")}
   ords.append(o);sod(ords);cst(uid)
   send(cid,f"✅ <b>تم استلام طلبك واثبات الدفع!</b>\n\n🆔 #{oid}\n📦 {es(p['name'])}\n💰 {es(st.get('total'))} ج\n⏳ قيد المراجعة، هنبلغك أول ما يتقبل",bt=True)
   notify_admin_order(o);return
  if st.get("step")=="top_proof":
   tops=gtp();tid=str(int(time.time())%1000000)
   t={"id":tid,"user":uid,"user_name":m["from"].get("username","") or m["from"].get("first_name",""),"amount":st.get("amount",0),"method":st.get("method",""),"proof":"صورة","status":"pending","time":time.strftime("%Y-%m-%d %H:%M")}
   tops.append(t);stp(tops);cst(uid)
   send(cid,f"✅ <b>تم استلام طلب الشحن!</b>\n\n🆔 #{tid}\n💰 {es(st.get('amount'))} ج\n⏳ قيد المراجعة، هنبلغك أول ما يتقبل",bt=True)
   notify_admin_topup(t);return
  send(cid,"ابعت الصورة وانت في خطوة الدفع");return
 if not text: return
 if text=="/start":
  cst(uid);send(cid,start_msg(uid),kb=[[{"text":"🚀 خدمات التزويد","callback_data":"shop"}],[{"text":"💰 شحن رصيد","callback_data":"tst"},{"text":"👤 حسابي","callback_data":"acc"}],[{"text":"📋 طلباتي","callback_data":"my"}]],bt=True);return
 if text=="/admin":
  if adm(uid): apanel(cid)
  else: send(cid,"❌ مش مسموح ليك تدخل لوحة الادمن");return
 if text=="/clean":
  if adm(uid): fix();send(cid,"🧹 تم التنظيف")
  return
 # bottom keyboard
 if text in ["🏠 القائمة","القائمة"]:
  send(cid,start_msg(uid),kb=[[{"text":"🚀 خدمات التزويد","callback_data":"shop"}],[{"text":"💰 شحن رصيد","callback_data":"tst"},{"text":"👤 حسابي","callback_data":"acc"}]],bt=True);return
 if text in ["🚀 خدمات التزويد","خدمات التزويد"]: send(cid,"🚀 <b>اختر المنصة:</b>",ckb(),bt=True);return
 if text in ["📋 طلباتي","طلباتي"]:
  ords=[o for o in god() if str(o.get("user"))==uid]
  if not ords: send(cid,"📋 ماعندكش طلبات لسه",bt=True);return
  txt="📋 <b>طلباتي:</b>\n\n"
  for o in ords[-10:]:
   mp={"pending":"⏳ معلق","in_progress":"⚡ جاري","done":"✅ تم","rejected":"❌ مرفوض"}
   txt+=f"🆔 #{o['id']} | {es(o.get('service_name',''))} | {es(o.get('qty',''))} | {es(o.get('total',''))} ج | {mp.get(o.get('status'),'⏳')}\n"
  send(cid,txt,bt=True);return
 if text in ["💰 شحن رصيد","شحن رصيد"]: send(cid,"💰 <b>شحن رصيد</b>\n\nاختر المبلغ:",takb(),bt=True);return
 if text in ["👤 حسابي","حسابي"]:
  bal=gbal(uid);ords=[o for o in god() if str(o.get("user"))==uid]
  send(cid,f"👤 <b>حسابي</b>\n\n🆔 ID: <code>{uid}</code>\n💰 الرصيد: {bal} ج\n📋 عدد طلباتي: {len(ords)}\n\nللدعم: {SUP}",bt=True);return
 if text in ["🆘 الدعم","الدعم"]: send(cid,f"🆘 <b>الدعم</b>\n\nكلم الادمن: {SUP}\nهنرد عليك في أسرع وقت",bt=True);return
 # state machine
 st=gst(uid);step=st.get("step","")
 if step=="ord_link":
  if not (text.startswith("https://") or text.startswith("http://")):
   send(cid,"❌ <b>ابعت لينك صح يبدأ بـ https://</b>\n\nمثال:\n<code>https://instagram.com/username</code>");return
  pid=st.get("pid");p=None
  for x in gsv():
   if str(x["id"])==str(pid): p=x;break
  if not p: cst(uid);send(cid,"الخدمة مش موجودة");return
  sst(uid,{**st,"step":"ord_qty","link":text})
  send(cid,f"📦 <b>اكتب الكمية من {p['min']} لـ {p['max']}:</b>");return
 if step=="ord_qty":
  q=vi(text);pid=st.get("pid");p=None
  for x in gsv():
   if str(x["id"])==str(pid): p=x;break
  if not p: cst(uid);send(cid,"الخدمة مش موجودة");return
  if q is None or q<int(p["min"]) or q>int(p["max"]): send(cid,f"❌ اكتب الكمية من {p['min']} لـ {p['max']}");return
  total=round(float(p["price"])*q/1000,2)
  sst(uid,{**st,"step":"ord_pay","qty":q,"total":total})
  bal=gbal(uid)
  send(cid,f"💰 <b>الاجمالي: {total} ج</b>\n\nاختر طريقة الدفع:",kb=[[{"text":f"💰 ادفع من الرصيد ({bal} ج)","callback_data":"opb"}],[{"text":"💳 ادفع كاش (فودافون / اتصالات)","callback_data":"opc"}],[{"text":"❌ الغاء","callback_data":"cx"}]]);return
 if step=="ord_proof":
  if len(text)<3: send(cid,"ابعت رقم العملية او صورة الاثبات");return
  pid=st.get("pid");p=None
  for x in gsv():
   if str(x["id"])==str(pid): p=x;break
  if not p: cst(uid);send(cid,"الخدمة مش موجودة");return
  ords=god();oid=str(int(time.time())%1000000)
  o={"id":oid,"user":uid,"user_name":m["from"].get("username","") or m["from"].get("first_name",""),"service_name":p["name"],"service_id":pid,"link":st.get("link",""),"qty":st.get("qty",0),"total":st.get("total",0),"pay_method":st.get("method","كاش"),"status":"pending","proof":text,"time":time.strftime("%Y-%m-%d %H:%M")}
  ords.append(o);sod(ords);cst(uid)
  send(cid,f"✅ <b>تم استلام طلبك واثبات الدفع!</b>\n\n🆔 #{oid}\n📦 {es(p['name'])}\n💰 {es(st.get('total'))} ج\n⏳ قيد المراجعة",bt=True)
  notify_admin_order(o);return
 if step=="top_amt":
  a=va(text)
  if a is None: send(cid,"❌ اكتب مبلغ صح");return
  sst(uid,{"step":"top_pay","amount":a});send(cid,f"💰 المبلغ: {a} ج\n\nاختر طريقة الشحن:",tpkb());return
 if step=="top_proof":
  if len(text)<3: send(cid,"ابعت رقم العملية او صورة الاثبات");return
  tops=gtp();tid=str(int(time.time())%1000000)
  t={"id":tid,"user":uid,"user_name":m["from"].get("username","") or m["from"].get("first_name",""),"amount":st.get("amount",0),"method":st.get("method",""),"proof":text,"status":"pending","time":time.strftime("%Y-%m-%d %H:%M")}
  tops.append(t);stp(tops);cst(uid)
  send(cid,f"✅ <b>تم استلام طلب الشحن!</b>\n\n🆔 #{tid}\n💰 {es(st.get('amount'))} ج\n⏳ قيد المراجعة",bt=True)
  notify_admin_topup(t);return
 # admin add service flow
 if adm(uid):
  if step=="add_name": sst(uid,{**st,"step":"add_cat","name":text});send(cid,"2️⃣ اكتب اسم المنصة (مثال: فيسبوك / انستجرام):");return
  if step=="add_cat":
   cat=fcat(text,True)
   if not cat: cat=cc(text)
   sst(uid,{**st,"step":"add_sub","cat":cat});send(cid,"3️⃣ اكتب اسم القسم الفرعي (مثال: زيادة متابعين):");return
  if step=="add_sub": sst(uid,{**st,"step":"add_price","sub":text});send(cid,"4️⃣ اكتب السعر لكل 1000 بالجنيه:");return
  if step=="add_price":
   pr=va(text)
   if pr is None: send(cid,"❌ اكتب سعر صح");return
   sst(uid,{**st,"step":"add_min","price":pr});send(cid,"5️⃣ اكتب اقل كمية:");return
  if step=="add_min":
   mn=vi(text)
   if mn is None: send(cid,"❌ اكتب رقم صح");return
   sst(uid,{**st,"step":"add_max","min":mn});send(cid,"6️⃣ اكتب اكبر كمية:");return
  if step=="add_max":
   mx=vi(text)
   if mx is None: send(cid,"❌ اكتب رقم صح");return
   sst(uid,{**st,"step":"add_desc","max":mx});send(cid,"7️⃣ اكتب وصف الخدمة:");return
  if step=="add_desc":
   sv=gsv();nid=str(int(time.time())%1000000)
   sv.append({"id":nid,"name":st.get("name",""),"cat":st.get("cat",""),"subcat":st.get("sub","عام"),"price":st.get("price",0),"min":st.get("min",100),"max":st.get("max",10000),"desc":text,"active":True})
   ssv(sv);cst(uid);send(cid,f"✅ <b>تم إضافة الخدمة!</b>\n\n📦 {es(st.get('name'))}\n📂 {es(st.get('cat'))} - {es(st.get('sub'))}\n💰 {es(st.get('price'))} ج / 1000");return
  if step=="add_cat":
   pass
  if step=="edit_price":
   pr=va(text)
   if pr is None: send(cid,"❌ اكتب سعر صح");return
   pid=st.get("pid");sv=gsv()
   for p in sv:
    if str(p["id"])==str(pid): p["price"]=pr;ssv(sv);cst(uid);send(cid,f"✅ تم تعديل السعر لـ {pr} ج");return
   cst(uid);send(cid,"الخدمة مش موجودة");return
  if step=="add_bal":
   a=va(text)
   if a is None: send(cid,"❌ اكتب مبلغ صح");return
   tuid=st.get("tuid");nb=abal(tuid,a);cst(uid);send(cid,f"✅ تم إضافة {a} ج للمستخدم {tuid}\nرصيده الجديد: {nb} ج");notify_user(tuid,f"💰 <b>تم شحن رصيدك!</b>\n\n💰 المبلغ: {a} ج\n💰 رصيدك الحالي: {nb} ج");return
  if step=="ded_bal":
   a=va(text)
   if a is None: send(cid,"❌ اكتب مبلغ صح");return
   tuid=st.get("tuid");nb=gbal(tuid)-a;sbal(tuid,nb);cst(uid);send(cid,f"✅ تم خصم {a} ج من {tuid}\nرصيده الجديد: {nb} ج");notify_user(tuid,f"⚠ <b>تم خصم {a} ج من رصيدك</b>\n\n💰 رصيدك الحالي: {nb} ج");return
  if step=="search_id":
   tuid=text.strip();info=gus().get(tuid)
   if not info: send(cid,"❌ المستخدم مش موجود");cst(uid);return
   bal=gbal(tuid);send(cid,f"👤 <b>مستخدم {tuid}</b>\n\nاسم: {es(info.get('name',''))}\nيوزر: @{es(info.get('username',''))}\n💰 الرصيد: {bal} ج",kb=[[{"text":"➕ إضافة رصيد","callback_data":f"ub{tuid}"},{"text":"➖ خصم","callback_data":f"ud{tuid}"}]]);cst(uid);return
 # text fallback for old keyboard buttons: تشغيل/ايقاف - حذف - تعديل السعر
 if "تشغيل" in text or "ايقاف" in text or text.strip() in ["🔄 تشغيل / ايقاف","تشغيل / ايقاف"]:
  st2=gst(uid);pid2=st2.get("pid")
  if pid2:
   sv2=gsv()
   for pp in sv2:
    if str(pp["id"])==str(pid2): pp["active"]=not pp.get("active",True);ssv(sv2);send(cid,f"تم {'تشغيل' if pp['active'] else 'ايقاف'} {pp['name']} ✅",bt=True);return
  send(cid,"افتح الخدمة من إدارة المنتجات الأول وبعدين دوس تشغيل / ايقاف",bt=True);return
 if "حذف" in text and gst(uid).get("pid"):
  pid2=gst(uid).get("pid");sv2=[x for x in gsv() if str(x["id"])!=str(pid2)];ssv(sv2);cst(uid);send(cid,"🗑 تم حذف الخدمة",bt=True);return
 if "تعديل السعر" in text and gst(uid).get("pid"):
  sst(uid,{"step":"edit_price","pid":gst(uid).get("pid")});send(cid,"✏ اكتب السعر الجديد لكل 1000:",bt=True);return
 if "المنتجات" in text and adm(uid):
  apanel(cid);return
 send(cid,"مش فاهم الرسالة دي، دوس /start",bt=True)
