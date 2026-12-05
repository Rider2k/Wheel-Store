import os, json, threading, time
from pathlib import Path
import requests
from flask import Flask, jsonify
ROOT=Path(__file__).parent
app=Flask(__name__,static_folder='static',static_url_path='/static')
@app.get('/')
def home(): return app.send_static_file('index.html')
@app.get('/catalog')
def catalog(): return jsonify(json.loads((ROOT/'catalog.json').read_text(encoding='utf-8')))
TOKEN=os.getenv('BOT_TOKEN',''); URL=os.getenv('PUBLIC_URL','').rstrip('/'); ADMIN=os.getenv('ADMIN_ID','')
def api(method,**data):
 r=requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',json=data,timeout=40); r.raise_for_status(); result=r.json(); return result['result']
def send(chat,text,**kw): return api('sendMessage',chat_id=chat,text=text,**kw)
def poll():
 offset=0
 while True:
  try:
   for u in api('getUpdates',offset=offset,timeout=25,allowed_updates=['message']):
    offset=u['update_id']+1; m=u.get('message',{}); chat=m.get('chat',{}).get('id'); txt=m.get('text','')
    if not chat: continue
    if txt.startswith('/start'):
     send(chat,'Магазин дисков. Выберите модель в каталоге.',reply_markup={'keyboard':[[{'text':'Открыть каталог','web_app':{'url':URL+'/'} }]],'resize_keyboard':True})
    elif txt=='/id': send(chat,str(chat))
    elif 'web_app_data' in m:
     try:
      d=json.loads(m['web_app_data']['data']); item=next(x for x in json.loads((ROOT/'catalog.json').read_text(encoding='utf-8')) if x['id']==d['id']); car=str(d.get('car',''))[:150]; name=m.get('from',{}).get('username'); msg=f"{'ТЕСТОВАЯ ' if item.get('demo') else ''}Заявка: {item['name']} / R{item['diameter']} / {item['pcd']} / {item['price']} руб. за комплект\nАвто: {car}\nКлиент: {chat} {'@'+name if name else ''}"
      if not ADMIN: send(chat,'Приём заявок ещё не настроен.'); continue
      send(int(ADMIN),msg); send(chat,'Тестовая заявка отправлена.' if item.get('demo') else 'Заявка отправлена. Менеджер уточнит наличие и совместимость.')
     except (ValueError,KeyError,StopIteration,TypeError): send(chat,'Позиция не найдена. Откройте каталог заново.')
  except Exception as e:
   print('Ошибка Telegram:',type(e).__name__,flush=True); time.sleep(5)
if __name__=='__main__':
 if TOKEN and URL.startswith('https://'): threading.Thread(target=poll,daemon=True).start()
 else: print('Режим предпросмотра: задайте BOT_TOKEN и PUBLIC_URL для Telegram.',flush=True)
 app.run(host='0.0.0.0',port=int(os.getenv('PORT','8080')))
