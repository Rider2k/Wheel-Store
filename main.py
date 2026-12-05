import os, json, threading, time, hashlib, hmac
from urllib.parse import parse_qsl
from pathlib import Path
import requests
from flask import Flask, jsonify, request
ROOT=Path(__file__).parent
app=Flask(__name__,static_folder='static',static_url_path='/static')
@app.get('/')
def home():
 response=app.send_static_file('index.html'); response.headers['Cache-Control']='no-store'; return response
@app.get('/catalog')
def catalog(): return jsonify(json.loads((ROOT/'catalog.json').read_text(encoding='utf-8')))
TOKEN=os.getenv('BOT_TOKEN',''); URL=os.getenv('PUBLIC_URL','').rstrip('/'); ADMIN=os.getenv('ADMIN_ID','')
def api(method,**data):
 r=requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',json=data,timeout=40); r.raise_for_status(); result=r.json(); return result['result']
def send(chat,text,**kw): return api('sendMessage',chat_id=chat,text=text,**kw)
def verified_user(raw):
 if not TOKEN or not isinstance(raw,str) or len(raw)>16000: raise ValueError('auth')
 pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True)
 fields=dict(pairs)
 if len(fields)!=len(pairs): raise ValueError('auth')
 received=fields.pop('hash','')
 secret=hmac.new(b'WebAppData',TOKEN.encode(),hashlib.sha256).digest()
 check='\n'.join(k+'='+v for k,v in sorted(fields.items()))
 expected=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
 if not hmac.compare_digest(received,expected): raise ValueError('auth')
 age=time.time()-int(fields['auth_date'])
 if not -60<=age<=3600: raise ValueError('auth')
 user=json.loads(fields['user'])
 if not isinstance(user.get('id'),int): raise ValueError('auth')
 return user
def order_message(d,user):
 if not isinstance(d,dict): raise ValueError('order')
 item=next(x for x in json.loads((ROOT/'catalog.json').read_text(encoding='utf-8')) if x['id']==d.get('id'))
 car=str(d.get('car','')).strip()[:150]
 if not car: raise ValueError('car')
 name=user.get('username')
 return f"{'ТЕСТОВАЯ ' if item.get('demo') else ''}Заявка: {item['name']} / R{item['diameter']} / {item['pcd']} / {item['price']} руб. за комплект\nАвто: {car}\nКлиент: {user['id']} {'@'+name if name else ''}"
@app.post('/order')
def order():
 if request.content_length is None or request.content_length>20000: return jsonify(ok=False,error='Некорректный запрос'),400
 d=request.get_json(silent=True)
 if not isinstance(d,dict): return jsonify(ok=False,error='Некорректный запрос'),400
 try: user=verified_user(d.get('initData'))
 except (ValueError,TypeError,KeyError,AttributeError): return jsonify(ok=False,error='Откройте каталог заново в Telegram'),401
 if not ADMIN: return jsonify(ok=False,error='Менеджер ещё не настроил приём заявок'),503
 try: msg=order_message(d,user)
 except (ValueError,KeyError,StopIteration,TypeError): return jsonify(ok=False,error='Проверьте модель и автомобиль'),400
 try: send(int(ADMIN),msg)
 except Exception as e:
  print('Ошибка отправки заявки:',type(e).__name__,flush=True)
  return jsonify(ok=False,error='Не удалось доставить заявку. Проверьте настройки бота или попробуйте позже.'),502
 return jsonify(ok=True)
def poll():
 offset=0
 while True:
  try:
   for u in api('getUpdates',offset=offset,timeout=25,allowed_updates=['message']):
    offset=u['update_id']+1; m=u.get('message',{}); chat=m.get('chat',{}).get('id'); txt=m.get('text','')
    if not chat or m.get('chat',{}).get('type')!='private': continue
    if txt.startswith('/start'):
     send(chat,'Магазин дисков. Выберите модель в каталоге.',reply_markup={'keyboard':[[{'text':'Открыть каталог','web_app':{'url':URL+'/'} }]],'resize_keyboard':True})
    elif txt=='/id': send(chat,str(chat))
    elif 'web_app_data' in m:
     try:
      d=json.loads(m['web_app_data']['data']); msg=order_message(d,m['from'])
      if not ADMIN: send(chat,'Приём заявок ещё не настроен.'); continue
      try: send(int(ADMIN),msg)
      except Exception as e:
       print('Ошибка отправки заявки:',type(e).__name__,flush=True)
       send(chat,'Не удалось доставить заявку. Проверьте настройки бота или попробуйте позже.'); continue
      send(chat,'Заявка отправлена. Если товар тестовый, заказ не оформляется.')
     except (ValueError,KeyError,StopIteration,TypeError): send(chat,'Проверьте модель и автомобиль. Откройте каталог заново.')
  except Exception as e:
   print('Ошибка Telegram:',type(e).__name__,flush=True); time.sleep(5)
if __name__=='__main__':
 if TOKEN and URL.startswith('https://'): threading.Thread(target=poll,daemon=True).start()
 else: print('Режим предпросмотра: задайте BOT_TOKEN и PUBLIC_URL для Telegram.',flush=True)
 app.run(host='0.0.0.0',port=int(os.getenv('PORT','8080')))
