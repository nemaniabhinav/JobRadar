import os, json, hashlib, re, time, smtplib, threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
import requests, psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from apscheduler.schedulers.background import BackgroundScheduler
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
IST=ZoneInfo('Asia/Kolkata')
REPORTS = Path(os.getenv('REPORT_DIR', '/tmp/reports' if os.getenv('VERCEL') else '/reports'))
REPORTS.mkdir(parents=True, exist_ok=True)
LOCK=threading.Lock()
TECH=re.compile(r'engineer|developer|software|data|machine learning|artificial intelligence|\bai\b|devops|security|cloud|technical|qa\b|product|research|analyst|intern|frontend|backend|full.stack',re.I)
def db(): return psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row)
def init():
    for i in range(30):
        try:
            with db() as c:
                c.execute('''CREATE TABLE IF NOT EXISTS jobs(id text primary key, company text, title text, location text, url text, source text, posted text, first_seen timestamptz default now(), last_seen timestamptz default now(), status text, reported date); CREATE TABLE IF NOT EXISTS health(source text primary key, status text, checked timestamptz default now()); CREATE TABLE IF NOT EXISTS reports(day date primary key, path text, delivered boolean default false)''')
            return
        except psycopg.OperationalError: time.sleep(2)
    raise RuntimeError('Database unavailable')
def norm(s): return re.sub(r'[^a-z0-9]+',' ',s.lower()).strip()
def get(url):
    for attempt in range(3):
        try:
            r=requests.get(url,timeout=(5,20),headers={'User-Agent':'JobRadar/1.0 (public job feed reader)'})
            r.raise_for_status(); return r.json()
        except requests.HTTPError as e:
            if e.response.status_code not in (429,500,502,503,504) or attempt==2: raise
            time.sleep(2**attempt)
        except (requests.Timeout,requests.ConnectionError):
            if attempt==2: raise
            time.sleep(2**attempt)
def sources():
    for kind, env in [('greenhouse','GREENHOUSE_BOARDS'),('lever','LEVER_BOARDS'),('ashby','ASHBY_BOARDS')]:
        for board in filter(None,os.getenv(env,'').split(',')): yield kind,board.strip()
    for config in json.loads(os.getenv('SELENIUM_SOURCES','[]')): yield 'selenium',config

def collect(kind,b):
    if kind=='greenhouse':
        for j in get(f'https://boards-api.greenhouse.io/v1/boards/{b}/jobs')['jobs']:
            yield b,j['title'],j['location']['name'],j['absolute_url'],'', 'Listed in official feed'
    elif kind=='lever':
        for j in get(f'https://api.lever.co/v0/postings/{b}?mode=json'):
            yield b,j['text'],j.get('categories',{}).get('location',''),j['hostedUrl'],'','Listed in official feed'
    elif kind=='ashby':
        for j in get(f'https://api.ashbyhq.com/posting-api/job-board/{b}')['jobs']:
            yield b,j['title'],j.get('location',''),j['jobUrl'],j.get('publishedAt',''),'Listed in official feed'
    else:
        if not b.get('permission_confirmed'): raise ValueError('Permission required')
        opts=webdriver.ChromeOptions(); opts.binary_location='/usr/bin/chromium'; opts.add_argument('--headless=new'); opts.add_argument('--no-sandbox'); opts.add_argument('--disable-dev-shm-usage')
        driver=webdriver.Chrome(service=Service('/usr/bin/chromedriver'),options=opts)
        try:
            driver.set_page_load_timeout(35); driver.get(b['url'])
            WebDriverWait(driver,15).until(lambda d:d.find_elements(By.CSS_SELECTOR,b['card']))
            for card in driver.find_elements(By.CSS_SELECTOR,b['card']):
                link=card.find_element(By.CSS_SELECTOR,b['link']).get_attribute('href')
                yield b['company'],card.find_element(By.CSS_SELECTOR,b['title']).text,card.find_element(By.CSS_SELECTOR,b['location']).text,link,'','Needs review'
        finally: driver.quit()
def scan_source(item):
    kind,b=item
    name=kind+':'+(b if isinstance(b,str) else b['company'])
    try:
        rows=list(collect(kind,b))
        with db() as c:
            batch=[]
            for company,title,loc,url,posted,status in rows:
                if not title.strip(): continue
                if not posted: status='Needs review'
                if urlsplit(url).scheme!='https': continue
                key=hashlib.sha256('|'.join(map(norm,[company,title,loc])).encode()).hexdigest()
                batch.append((key,company,title,loc,url,name,posted,status))
            with c.cursor() as cur:
                cur.executemany('''INSERT INTO jobs(id,company,title,location,url,source,posted,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET last_seen=now(),url=excluded.url,status=excluded.status,posted=excluded.posted''',batch)
            c.execute('INSERT INTO health(source,status) VALUES(%s,%s) ON CONFLICT(source) DO UPDATE SET status=excluded.status,checked=now()',(name,f'OK: {len(rows)} listings'))
    except Exception as e:
        with db() as c: c.execute('INSERT INTO health(source,status) VALUES(%s,%s) ON CONFLICT(source) DO UPDATE SET status=excluded.status,checked=now()',(name,'ERROR: '+type(e).__name__+(' '+str(e.response.status_code) if isinstance(e,requests.HTTPError) and e.response is not None else '')))

def scan():
    with LOCK, ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(scan_source, sources()))
def safe(v):
    s=str(v or ''); return "'"+s if s.startswith(('=','+','-','@','\t','\r')) else s
def sheet(w,name,rows,cols):
    s=w.create_sheet(name); s.append(cols)
    for r in rows: s.append([safe(r.get(k)) for k in cols])
    for cell in s[1]: cell.font=Font(bold=True,color='FFFFFF'); cell.fill=PatternFill('solid',fgColor='17365D')
    s.freeze_panes='A2'; s.auto_filter.ref=s.dimensions
    for col in s.columns: s.column_dimensions[col[0].column_letter].width=min(65,max(15,max(len(str(x.value or '')) for x in col)+2))
def posted_in_window(r,cutoff):
    try:
        d=datetime.fromisoformat(r['posted'].replace('Z','+00:00'))
        return d.tzinfo is not None and cutoff-timedelta(hours=24)<=d<cutoff and r['status']!='Needs review'
    except (ValueError,TypeError,AttributeError): return False

def report(send=True):
    now=datetime.now(IST); cutoff=now.replace(hour=18,minute=0,second=0,microsecond=0)
    if now<cutoff: cutoff=now
    day=cutoff.date(); path=REPORTS/f'JobRadar_{day}.xlsx'
    with LOCK, db() as c:
        rows=c.execute("SELECT * FROM jobs WHERE reported=%s OR (reported IS NULL AND last_seen > now()-interval '24 hours') ORDER BY first_seen DESC",(day,)).fetchall()
        health=c.execute('SELECT * FROM health ORDER BY source').fetchall()
        w=Workbook(); w.remove(w.active)
        cols=['company','title','location','url','source','posted','first_seen','status']
        fresh=[r for r in rows if posted_in_window(r,cutoff)]
        review=[r for r in rows if not posted_in_window(r,cutoff)]
        sheet(w,'New Jobs',fresh,cols)
        sheet(w,'Needs Review',review,cols)
        sheet(w,'Source Health',health,['source','status','checked'])
        w.save(path)
        with c.cursor() as cur:
            cur.executemany('UPDATE jobs SET reported=%s WHERE id=%s AND reported IS NULL',[(day,r['id']) for r in fresh])
        c.execute('INSERT INTO reports(day,path) VALUES(%s,%s) ON CONFLICT(day) DO UPDATE SET path=excluded.path',(day,str(path)))
    if send: deliver(day,path)
    return path
def deliver(day,path):
    if not os.getenv('SMTP_HOST'): return
    with db() as c:
        if c.execute('SELECT delivered FROM reports WHERE day=%s',(day,)).fetchone()['delivered']: return
        m=EmailMessage(); m['Subject']=f'JobRadar daily report {day}'; m['From']=os.environ['SMTP_USER']; m['To']=os.environ['REPORT_TO']; m.set_content('Daily job report attached. Check Source Health for collection failures.'); m.add_attachment(path.read_bytes(),maintype='application',subtype='vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename=path.name)
        with smtplib.SMTP_SSL(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','465')),timeout=30) as s: s.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']); s.send_message(m)
        c.execute('UPDATE reports SET delivered=true WHERE day=%s',(day,))
@asynccontextmanager
async def lifespan(app):
    init(); scheduler=BackgroundScheduler(timezone=IST)
    scheduler.add_job(scan,'cron',hour='6,10,13,16',minute=0,max_instances=1,coalesce=True)
    scheduler.add_job(scan,'cron',hour=17,minute=15,max_instances=1)
    scheduler.add_job(report,'cron',hour=18,minute=0,misfire_grace_time=3600)
    scheduler.start(); yield; scheduler.shutdown(wait=False)
app=FastAPI(lifespan=lifespan)
@app.get('/jobs')
def jobs():
    with db() as c: return c.execute('SELECT * FROM jobs ORDER BY first_seen DESC LIMIT 500').fetchall()
@app.get('/health')
def health():
    with db() as c: return c.execute('SELECT * FROM health ORDER BY source').fetchall()
@app.get('/reports')
def reports():
    with db() as c: return c.execute('SELECT day,delivered FROM reports ORDER BY day DESC').fetchall()
@app.get('/reports/{day}')
def download(day:str):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day): raise HTTPException(400)
    p=REPORTS/f'JobRadar_{day}.xlsx'
    if not p.is_file(): raise HTTPException(404)
    return FileResponse(p,filename=p.name)
@app.post('/scan')
def run_scan(): threading.Thread(target=scan,daemon=True).start(); return {'queued':True}
