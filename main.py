import os, json, threading, time, hashlib, hmac
from urllib.parse import parse_qsl
import requests
from flask import Flask, jsonify, request, Response, send_from_directory, abort
import re
from waitress import serve
import store

app=Flask(__name__,static_folder='static',static_url_path='/static')
app.config['MAX_CONTENT_LENGTH']=2300000
TOKEN=os.getenv('BOT_TOKEN','')
URL=os.getenv('PUBLIC_URL','').rstrip('/')
ADMIN=os.getenv('ADMIN_ID','').strip()

@app.after_request
def no_cache(response):
    response.headers['Cache-Control']='no-store'
    response.headers['Referrer-Policy']='no-referrer'
    return response

@app.get('/')
def home(): return app.send_static_file('index.html')

@app.get('/catalog')
def catalog(): return jsonify(store.public_items())

@app.get('/photos/<name>')
def photo(name):
    if not re.fullmatch(store.PHOTO_PATTERN,name): abort(404)
    response=send_from_directory(store.PHOTOS.resolve(),name,mimetype='image/jpeg')
    response.headers['X-Content-Type-Options']='nosniff'
    return response

def api(method,**data):
    r=requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',json=data,timeout=40)
    r.raise_for_status()
    result=r.json()
    if not result.get('ok'): raise RuntimeError('telegram')
    return result['result']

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
    if not isinstance(user,dict) or not isinstance(user.get('id'),int): raise ValueError('auth')
    return user

def is_admin(user):
    return bool(ADMIN and str(user.get('id'))==ADMIN)

def admin_request():
    try: return is_admin(verified_user(request.headers.get('X-Telegram-Init-Data','')))
    except (ValueError,TypeError,KeyError,AttributeError): return False

def order_message(d,user):
    if not isinstance(d,dict): raise ValueError('order')
    ids=d.get('ids',[d.get('id')])
    if not isinstance(ids,list) or not 1<=len(ids)<=8 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('ids')
    lookup={x['id']:x for x in store.items()}
    chosen=[lookup[i] for i in ids]
    if any(x.get('stock_sets')==0 for x in chosen): raise ValueError('stock')
    if any(x.get('demo') for x in chosen) and not all(x.get('demo') for x in chosen): raise ValueError('mixed demo')
    car=str(d.get('car','')).strip()[:150]
    if not car: raise ValueError('car')
    city=str(d.get('city','')).strip()[:100]
    note=str(d.get('note','')).strip()[:300]
    lines=['ТЕСТОВАЯ заявка' if all(x.get('demo') for x in chosen) else 'Новая заявка WHEEL STORE']
    for x in chosen:
        lines.append(f"{x['name']} / R{x['diameter']} / {x['pcd']} / {x['price']} руб. за комплект (4 шт.)")
    lines += [f"Итого: {sum(x['price'] for x in chosen)} руб. без доставки",f"Авто: {car}",f"Город: {city or 'не указан'}"]
    if note: lines.append('Комментарий: '+note)
    name=user.get('username')
    lines.append(f"Клиент: {user['id']} "+('@'+name if name else ''))
    lines.append('Подтвердите наличие, совместимость и стоимость доставки.')
    return '\n'.join(lines)

@app.post('/order')
def order():
    if request.content_length is None or request.content_length>20000: return jsonify(ok=False,error='Некорректный запрос'),400
    d=request.get_json(silent=True)
    if not isinstance(d,dict): return jsonify(ok=False,error='Некорректный запрос'),400
    try: user=verified_user(d.get('initData'))
    except (ValueError,TypeError,KeyError,AttributeError): return jsonify(ok=False,error='Откройте каталог заново в Telegram'),401
    if not ADMIN: return jsonify(ok=False,error='Менеджер ещё не настроил приём заявок'),503
    try: msg=order_message(d,user)
    except (ValueError,KeyError,StopIteration,TypeError): return jsonify(ok=False,error='Проверьте наличие, выбранные товары и автомобиль'),400
    try: send(int(ADMIN),msg)
    except Exception as e:
        print('Ошибка отправки заявки:',type(e).__name__,flush=True)
        return jsonify(ok=False,error='Не удалось доставить заявку. Попробуйте позже.'),502
    return jsonify(ok=True)

@app.get('/admin/items')
def admin_items():
    if not admin_request(): return jsonify(error='Нет доступа. Откройте /admin в Telegram.'),403
    return jsonify(store.items())

@app.post('/admin/item')
def admin_item():
    if not admin_request(): return jsonify(error='Нет доступа'),403
    d=request.get_json(silent=True)
    try:
        if not isinstance(d,dict): raise ValueError('Некорректный запрос')
        x=store.normalize(d,d.get('markup',0))
        store.upsert([x])
        return jsonify(ok=True,item=x)
    except ValueError as e: return jsonify(error=str(e)),400

@app.post('/admin/delete')
def admin_delete():
    if not admin_request(): return jsonify(error='Нет доступа'),403
    d=request.get_json(silent=True)
    if not isinstance(d,dict) or not isinstance(d.get('id'),str): return jsonify(error='Некорректный запрос'),400
    store.remove(d['id'])
    return jsonify(ok=True)

@app.post('/admin/import')
def admin_import():
    if not admin_request(): return jsonify(error='Нет доступа'),403
    f=request.files.get('file')
    if f is None: return jsonify(error='Выберите файл'),400
    try:
        raw=f.read()
        bundle=(f.filename or '').lower().endswith('.zip')
        if bundle: rows,images=store.parse_bundle(raw)
        else: rows=store.parse_pricefile(raw,f.filename or '')
        normalized=store.validate_rows(rows,request.form.get('markup','0'))
        applied=request.form.get('apply')=='1'
        if applied:
            if bundle: store.apply_bundle(normalized,images)
            else: store.upsert(normalized)
        return jsonify(ok=True,count=len(normalized),applied=applied,preview=normalized[:10])
    except ValueError as e: return jsonify(error=str(e)),400
    except Exception as e:
        print('Ошибка чтения прайса:',type(e).__name__,flush=True)
        return jsonify(error='Не удалось прочитать файл. Проверьте формат CSV/XLSX/ZIP.'),400

@app.get('/template.csv')
def template():
    return Response('\ufeff'+ ';'.join(store.FIELDS)+'\n',mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=wheelstore-template.csv'})

def poll():
    offset=0
    while True:
        try:
            for u in api('getUpdates',offset=offset,timeout=25,allowed_updates=['message']):
                offset=u['update_id']+1
                m=u.get('message',{}); chat=m.get('chat',{}).get('id'); txt=m.get('text','')
                if not chat or m.get('chat',{}).get('type')!='private': continue
                if txt.startswith('/start'):
                    send(chat,'Магазин дисков. Выберите модель в каталоге.',reply_markup={'keyboard':[[{'text':'Открыть каталог','web_app':{'url':URL+'/'} }]],'resize_keyboard':True})
                    if is_admin(m.get('from',{})): send(chat,'Управление магазином: /admin')
                elif txt=='/id': send(chat,str(chat))
                elif txt=='/admin':
                    if is_admin(m.get('from',{})):
                        send(chat,'Управление каталогом',reply_markup={'inline_keyboard':[[{'text':'Открыть админку','web_app':{'url':URL+'/?admin=1'}}]]})
                    else: send(chat,'Нет доступа.')
                elif 'web_app_data' in m:
                    try:
                        d=json.loads(m['web_app_data']['data']); msg=order_message(d,m['from'])
                        if not ADMIN: send(chat,'Приём заявок ещё не настроен.'); continue
                        try: send(int(ADMIN),msg)
                        except Exception as e:
                            print('Ошибка отправки заявки:',type(e).__name__,flush=True)
                            send(chat,'Не удалось доставить заявку. Попробуйте позже.'); continue
                        send(chat,'Заявка отправлена. Если товар тестовый, заказ не оформляется.')
                    except (ValueError,KeyError,StopIteration,TypeError): send(chat,'Проверьте наличие, выбранные товары и автомобиль.')
        except Exception as e:
            print('Ошибка Telegram:',type(e).__name__,flush=True); time.sleep(5)

if __name__=='__main__':
    if TOKEN and URL.startswith('https://'): threading.Thread(target=poll,daemon=True).start()
    else: print('Режим предпросмотра: задайте BOT_TOKEN и PUBLIC_URL.',flush=True)
    serve(app,host='0.0.0.0',port=int(os.getenv('PORT','3000')),threads=4)
