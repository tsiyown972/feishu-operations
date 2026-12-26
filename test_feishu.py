from feishu_ops import *
with (BASE/'任务示例.csv').open(encoding='utf-8-sig') as f:
    rows=list(csv.DictReader(f))
day=dt.date.today()
now=scan(rows,day,150)
assert len(now)==6 and now['T02']['预警']=='获客成本高 / 超预算'
assert now['T03']['预警']=='逾期 / 催审'
assert now['T06']['预警']=='已花费但无有效线索'
a,b,c=diff(now,[])
assert (len(a),len(b),len(c))==(6,0,0)
old=[dict(record_id=str(i),fields=x['fields'].copy()) for i,x in enumerate(a)]
assert diff(now,old)==([],[],set())
old[1]['fields']['预算']=450
assert len(diff(now,old)[1])==1
for bad in (rows+[rows[0]],[dict(rows[0],有效=10000)]):
    try:scan(bad,day,150)
    except ValueError:pass
    else:raise AssertionError()
print('PASS: Feishu offline flags, deduplication, updates, invalid data')

