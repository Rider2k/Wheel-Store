import csv, io, json, os, re, threading, math, hashlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlparse
from openpyxl import load_workbook
from zipfile import ZipFile

ROOT = Path(__file__).parent
DATA = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
FILE = DATA / "wheel_catalog.json"
PHOTOS = DATA / "photos"
PHOTO_PATTERN = r"[a-f0-9]{64}\.jpg"
LOCK = threading.RLock()
FIELDS = ["id","name","diameter","pcd","width","et","dia","cost_set","image","cars","stock_sets","supplier"]

def items():
    with LOCK:
        source = FILE if FILE.exists() else ROOT / "catalog.json"
        return json.loads(source.read_text(encoding="utf-8"))

def public_items():
    return [{k:v for k,v in x.items() if k not in ("cost_set","supplier","markup")} for x in items()]

def save(rows):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
    os.replace(tmp, FILE)

def decimal(v, lo, hi, label):
    try:
        n = Decimal(str(v).strip().replace(" ","").replace(",","."))
        if not n.is_finite() or not Decimal(str(lo)) <= n <= Decimal(str(hi)):
            raise ValueError()
        return n
    except (InvalidOperation,ValueError,TypeError):
        raise ValueError("Некорректное поле: "+label)

def clean(v, maxlen):
    return str(v if v is not None else "").strip()[:maxlen]

def normalize(row, markup):
    key = clean(row.get("id"),64)
    name = clean(row.get("name"),100)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",key) or not name:
        raise ValueError("Нужны id (латиница, цифры) и название")
    diameter = decimal(row.get("diameter"),12,30,"диаметр")
    if diameter != int(diameter): raise ValueError("Диаметр должен быть целым")
    pcd = clean(row.get("pcd"),24).lower().replace(" ","").replace("×","x").replace("*","x").replace(",",".").replace("х","x")
    if not re.fullmatch(r"[3-8]x[0-9]{2,3}(\.[0-9]+)?",pcd) and pcd != "8x100/114.3":
        raise ValueError("Крепёж в формате 5x114.3")
    width = clean(row.get("width"),16)
    et = clean(row.get("et"),16)
    dia = clean(row.get("dia"),16)
    cost = decimal(row.get("cost_set"),1,10000000,"закупка за комплект")
    rate = decimal(markup,0,500,"наценка")
    price = int((cost*(1+rate/100)).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    image = clean(row.get("image"),1500)
    if image and not re.fullmatch(r"/photos/"+PHOTO_PATTERN,image):
        p = urlparse(image)
        if p.scheme != "https" or not p.hostname or p.username or p.password:
            raise ValueError("Фото: нужна публичная HTTPS-ссылка")
    stock = row.get("stock_sets")
    if stock is None or str(stock).strip()=="": stock = None
    else:
        n = decimal(stock,0,100000,"остаток комплектов")
        if n!=int(n): raise ValueError("Остаток должен быть целым")
        stock=int(n)
    return dict(id=key,name=name,diameter=int(diameter),pcd=pcd,width=width,et=et,dia=dia,
                cost_set=float(cost),markup=float(rate),price=price,image=image,
                cars=clean(row.get("cars"),300),stock_sets=stock,supplier=clean(row.get("supplier"),100),demo=False)

def parse_pricefile(raw, filename):
    if not raw or len(raw)>2_000_000: raise ValueError("Файл до 2 МБ")
    if filename.lower().endswith(".xlsx"):
        with ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>25_000_000:
                raise ValueError("Слишком большой XLSX")
        wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
        try:
            source=wb.active.iter_rows(values_only=True)
            heads=[clean(v,80).lower() for v in next(source,())]
            return collect(heads,source)
        finally: wb.close()
    if not filename.lower().endswith(".csv"): raise ValueError("Поддерживаются CSV и XLSX")
    try: content=raw.decode("utf-8-sig")
    except UnicodeDecodeError: content=raw.decode("cp1251")
    try: dialect=csv.Sniffer().sniff(content[:4096],delimiters=";,\t")
    except csv.Error: dialect=csv.excel
    reader=csv.reader(io.StringIO(content),dialect)
    heads=[v.strip().lower() for v in next(reader,[])]
    return collect(heads,reader)

def collect(heads, source):
    if not {"id","name","diameter","pcd","cost_set"}.issubset(heads):
        raise ValueError("Заголовки: id,name,diameter,pcd,cost_set обязательны")
    if len(heads)>100 or len(set(h for h in heads if h))!=len([h for h in heads if h]):
        raise ValueError("Проверьте заголовки таблицы")
    result=[]
    for i, values in enumerate(source,2):
        if i>1001: raise ValueError("Максимум 1000 строк за импорт")
        if not any(v is not None and str(v).strip() for v in values): continue
        result.append((i,dict(zip(heads,values))))
    if not result: raise ValueError("В таблице нет товаров")
    return result

def validate_rows(rows, markup):
    result=[]; errors=[]; seen=set()
    for i,row in rows:
        try:
            x=normalize(row,markup)
            if x["id"] in seen: raise ValueError("Повтор id")
            seen.add(x["id"]); result.append(x)
        except (ValueError,TypeError) as e:
            errors.append("Строка "+str(i)+": "+str(e))
    if errors: raise ValueError("; ".join(errors[:8]))
    return result

def upsert(rows):
    with LOCK:
        old={x["id"]:x for x in items()}
        old.update({x["id"]:x for x in rows})
        save(list(old.values()))

def remove(key):
    with LOCK:
        save([x for x in items() if x["id"]!=key])

def parse_bundle(raw):
    if not raw or len(raw)>2_000_000: raise ValueError("Файл до 2 МБ")
    with ZipFile(io.BytesIO(raw)) as z:
        entries=z.infolist()
        if len(entries)>1001 or sum(i.file_size for i in entries)>15_000_000:
            raise ValueError("Слишком большой архив")
        names=[i.filename for i in entries]
        if len(set(names))!=len(names) or "catalog.csv" not in names:
            raise ValueError("Некорректный архив каталога")
        if any(n!="catalog.csv" and not re.fullmatch(r"photos/"+PHOTO_PATTERN,n) for n in names):
            raise ValueError("Архив содержит неподдерживаемые файлы")
        rows=parse_pricefile(z.read("catalog.csv"),"catalog.csv")
        images={}
        for _, row in rows:
            image=clean(row.get("image"),1500)
            if not image: continue
            if not re.fullmatch(r"/photos/"+PHOTO_PATTERN,image):
                raise ValueError("В архиве ожидаются локальные JPEG-фото")
            name=image.rsplit("/",1)[1]
            if name in images: continue
            if "photos/"+name not in names: raise ValueError("В архиве отсутствует фото")
            data=z.read("photos/"+name)
            if len(data)>500_000 or not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
                raise ValueError("Некорректное JPEG-фото")
            if hashlib.sha256(data).hexdigest()+".jpg"!=name: raise ValueError("Нарушена целостность фото")
            images[name]=data
        return rows,images

def apply_bundle(rows,images):
    with LOCK:
        PHOTOS.mkdir(parents=True,exist_ok=True)
        for name,data in images.items():
            dest=PHOTOS/name
            tmp=dest.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp,dest)
        old={x["id"]:x for x in items() if not x.get("demo")}
        old.update({x["id"]:x for x in rows})
        save(list(old.values()))
