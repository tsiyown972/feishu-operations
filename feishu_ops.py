"""飞书任务检查。默认仅离线，显式 init 创建两表，sync 读取任务、更新预警，不改任务。"""
import argparse, csv, json, os, urllib.request, urllib.parse, datetime as dt, math, re
from pathlib import Path
BASE=Path(__file__).resolve().parent
HEAD='任务ID 渠道 内容 负责人 计划日期 状态 消耗 留资 有效 预算'.split()
EXTRA=['检查日期','预警','线索成本']
HOST='https://open.feishu.cn/open-apis/'
def normalize(v):
    if isinstance(v,list): return ''.join(str(t.get('text','')) for t in v)
    return '' if v is None else str(v).strip()
def scan(rows,day,limit):
    out={}
    for row in rows:
        if not any(row.values()): continue
        row=dict(row)
        if '计划日期' not in row and '距今天数' in row:
            row['计划日期']=(day+dt.timedelta(days=int(row['距今天数']))).isoformat()
        x={k:normalize(row[k]) for k in HEAD}
        if re.fullmatch(r'D[+-]\d+',x['计划日期']):
            x['计划日期']=(day+dt.timedelta(days=int(x['计划日期'][1:]))).isoformat()
        key=x['任务ID']
        if not key or key in out or not x['负责人'] or not x['内容']: raise ValueError('请检查编号、内容和负责人 '+key)
        st=x['状态']
        if st not in ('草稿','待审','已审','已发布'): raise ValueError('状态错误 '+key)
        d=dt.date.fromisoformat(x['计划日期'])
        c,n,k,b=[float(x[i]) for i in HEAD[6:]]
        if not all(math.isfinite(v) and v>=0 for v in (c,n,k,b)) or k>n or not k.is_integer() or not n.is_integer():raise ValueError('金额或线索数无效 '+key)
        x.update(dict(zip(HEAD[6:],(c,n,k,b))))
        a=[]
        if x['负责人']=='待指派':a.append('分配负责人')
        if st!='已发布':
            if d<day:a.append('逾期')
            if d==day:a.append('今日到期')
            if st=='待审':a.append('催审')
            if c+n>0:a.append('核实发布状态')
        else:
            if d>day:a.append('日期异常')
            if c and not k:a.append('已花费但无有效线索')
            if k and c/k>limit:a.append('获客成本高')
            if not c and not n:a.append('待回填')
        if c>b:a.append('超预算')
        x.update({'检查日期':str(day),'预警':' / '.join(a) or '正常','线索成本':f'{c/k:.2f}' if k else '—'})
        out[key]=x
    return out

def api(path,data=None):
    headers={'Content-Type':'application/json; charset=utf-8'}
    if token:headers['Authorization']='Bearer '+token
    req=urllib.request.Request(HOST+path,None if data is None else json.dumps(data).encode(),headers)
    with urllib.request.urlopen(req,timeout=25) as resp: result=json.load(resp)
    if result.get('code')!=0:raise RuntimeError((result.get('code'),result.get('msg')))
    return result.get('data',result)

def create(name,cols):
    fields=[{'field_name':k,'type':2 if k in HEAD[6:] else 1} for k in cols]
    return api(prefix,{'table':{'name':name,'default_view_name':'全量','fields':fields}})['table_id']
def listing(table):
    page=''
    while True:
        data=api(prefix+'/'+table+'/records?page_size=100'+page)
        for row in data.get('items') or []:yield row
        if not data.get('has_more'): break
        page='&page_token='+urllib.parse.quote(data['page_token'],safe='')
def batch(table,action,records):
    for i in range(0,len(records),100):
        api(prefix+'/'+table+'/records/batch_'+action,{'records':records[i:i+100]})
def diff(now,previous):
    lookup={}
    for row in previous:
        key=normalize(row['fields'].get('任务ID'))
        if not key:continue
        if key in lookup: raise ValueError('预警表主键重复 '+key)
        lookup[key]=row
    add=[];change=[]
    for k,x in now.items():
        old=lookup.get(k)
        if not old: add.append({'fields':x})
        elif any((float(old['fields'].get(j) or 0)!=x[j] if j in HEAD[6:] else normalize(old['fields'].get(j))!=x[j]) for j in x):
            change.append({'record_id':old['record_id'],'fields':x})
    return add,change,set(lookup)-set(now)
token=''
def main():
    global prefix,token
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['demo','init','sync'],default='demo',nargs='?')
    p.add_argument('--csv',type=Path,default=BASE/'任务示例.csv')
    p.add_argument('--date',type=dt.date.fromisoformat)
    p.add_argument('--limit',type=float,default=150)
    p.add_argument('--apply',action='store_true')
    a=p.parse_args()
    if not math.isfinite(a.limit) or a.limit<0:raise ValueError('预警阈值无效')
    day=a.date or dt.date.today()
    config=BASE/'tables.local.json'
    if a.mode!='sync':
        with a.csv.open(encoding='utf-8-sig',newline='') as f:now=scan(csv.DictReader(f),day,a.limit)
        if not now:raise ValueError('没有可导入任务')
        if a.mode=='demo' or not a.apply:
            for k,x in now.items():print(k,x['预警'],x['线索成本'])
            print('本次未写入飞书');return
        if config.exists():raise FileExistsError('已经初始化或有未完成的建表操作，请核查 tables.local.json')
    app=os.environ['FEISHU_BASE_TOKEN']
    if not re.fullmatch('[A-Za-z0-9_-]+',app):raise ValueError('使用多维表格 app_token，不要填写完整 URL')
    prefix='bitable/v1/apps/'+app+'/tables'
    token=api('auth/v3/tenant_access_token/internal',{'app_id':os.environ['FEISHU_APP_ID'],'app_secret':os.environ['FEISHU_APP_SECRET']})['tenant_access_token']
    if a.mode=='init':
        ids={}
        config.write_text('{}')
        for key,name,cols in [('src','运营任务',HEAD),('dst','复盘预警',HEAD+EXTRA)]:
            ids[key]=create(name,cols)
            config.write_text(json.dumps(ids))
        batch(ids['src'],'create',[{'fields':{j:x[j] for j in HEAD}} for x in now.values()])
        print('任务已导入。运行 sync 预览，再执行 sync --apply 写入预警。')
    else:
        ids=json.loads(config.read_text())
        if not ids.get('src') or not ids.get('dst') or ids['src']==ids['dst']:raise ValueError('请核对两张表 ID')
        now=scan((z['fields'] for z in listing(ids['src'])),day,a.limit)
        add,change,stale=diff(now,listing(ids['dst']))
        print('新增',len(add),'更新',len(change),'保留未匹配历史记录',len(stale))
        if a.apply:
            batch(ids['dst'],'create',add)
            batch(ids['dst'],'update',change)
        else:print('预览模式，未写入')
if __name__=='__main__':main()

