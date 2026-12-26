"""合并渠道记录，按优先级生成待办并测试飞书同步。"""
from io_case import *
import feishu_ops as f
import datetime as dt,copy
from unittest.mock import patch
channels=['抖音','视频号','小红书']
schemas=['场次 主题 运营 排期 进度 消耗分 表单 有效表单 预算','直播编号 选题 店长 日期 阶段 金额元 留资数 净线索 预算','笔记编号 标题 发布人 上线日期 状态 花费元 咨询数 有效咨询 预算']
formats=['%Y-%m-%d','%Y/%m/%d','%Y%m%d']
def fixtures():
    for i,ch in enumerate(channels):
        rows=[]
        for k in range(120):
            day=k%30-25
            state=['已发布','已发布','待审','已审','草稿'][k%5]
            cost,lead=(200+((k+3*i)*127)%950,3+(k*5+i)%23) if state=='已发布' else (0,0)
            rows.append([str(k+1).zfill(3),['冬季续航','试驾问答','充电路线','置换核算'][k%4],['运营一组','运营二组','运营三组'][(i+k)%3],f'D{day:+d}',state,cost*(100 if i==0 else 1),lead,(k+2*i)%(lead+1),900])
        rows.extend(copy.deepcopy(rows[:5]))
        bad=rows[6].copy();bad[-2]=99;bad[0]='BAD';rows.append(bad)
        conflict=rows[10].copy();conflict[-3]+=5;rows.append(conflict)
        if (DATA/(ch+'.csv')).exists():raise FileExistsError(ch)
        save(ch,schemas[i],rows,DATA)

def triage(task):
    # 每条任务只分配一次，保留所有问题。
    tags=set(task['预警'].split(' / '))
    for key,level,action in [
        ('日期异常','紧急','核对发布时间'),
        ('核实发布状态','紧急','核实投放记录与发布状态'),
        ('已花费但无有效线索','紧急','检查表单和无效线索原因'),
        ('超预算','紧急','核对预算审批'),
        ('获客成本高','优先','按渠道比较获客成本'),
        ('逾期','优先','确认责任人和补发时间'),
        ('今日到期','优先','确认素材、审核状态和排期'),
        ('分配负责人','优先','补全责任人'),
        ('待回填','常规','补录渠道数据'),
        ('催审','常规','按计划日期提醒审核人')]:
        if key in tags:return [level,action]
    raise ValueError('未定义处理方式 '+task['预警'])

def pipeline(day=None,limit=150):
    day=day or dt.date.today()
    valid={};log=[];groups=defaultdict(list)
    for i,ch in enumerate(channels):
        with (DATA/(ch+'.csv')).open(encoding='utf-8-sig') as file:
            reader=csv.DictReader(file)
            if sorted(reader.fieldnames)!=sorted(schemas[i].split()):raise ValueError('表头变动 '+ch)
            for no,r in enumerate(reader,2):
                try:
                    key,title,user,date,state,c,l,g,b=[r[k].strip() for k in schemas[i].split()]
                    if not key:raise ValueError('缺少任务编号')
                    if any(x.startswith(('=','+','-','@')) for x in (title,user)):raise ValueError('检查文本首字符')
                    date=(day+dt.timedelta(days=int(date[1:])) if date.startswith('D') else dt.datetime.strptime(date,formats[i]).date()).isoformat()
                    vals=[ch+'-'+key,ch,title,user,date,state,round(float(c)/(100 if i==0 else 1),2),int(l),int(g),float(b)]
                    item=dict(zip(f.HEAD,vals));f.scan([item],day,limit)
                    groups[vals[0]].append((ch,no,item))
                except (ValueError,TypeError,AttributeError) as ex:log.append([ch,no,'无效',str(ex)])
    for key,items in groups.items():
        if any(row!=items[0][2] for _,_,row in items):
            log.extend([ch,no,'同编号内容不同',key] for ch,no,_ in items);continue
        valid[key]=items[0][2]
        log.extend([ch,no,'重复记录',key] for ch,no,_ in items[1:])
    enriched=f.scan(valid.values(),day,limit)
    def display(row):
        fields=list(row.values())
        fields[4]=(dt.date.fromisoformat(fields[4])-day).days
        if len(fields)>10:fields[10]=row['预算']-row['消耗']
        return fields
    columns=f.HEAD.copy()
    columns[4]='距今天数'
    output=columns+['剩余预算','预警','线索成本']
    save('04_导入任务',' '.join(columns),[display(r) for r in valid.values()])
    save('04_未导入记录','渠道 源行号 原因 备注',log)
    save('04_跟进清单',' '.join(output),[display(r) for r in enriched.values() if r['预警']!='正常'])
    todo=[[*display(r),*triage(r)] for r in enriched.values() if r['预警']!='正常']
    todo.sort(key=lambda r:(['紧急','优先','常规'].index(r[-2]),r[4],-r[6],r[0]))
    assert len({r[0] for r in todo})==len(todo)
    save('04_待办分组',' '.join(output+['优先级','处理建议']),todo)
    roll=[]
    for ch in channels:
        rows=[r for r in enriched.values() if r['渠道']==ch and r['状态']=='已发布' and r['计划日期']<=str(day)]
        c,l,k=[sum(x[h] for x in rows) for h in ('消耗','留资','有效')]
        roll.append([ch,len(rows),round(c,2),int(l),int(k),round(c/k,2) if k else '—'])
    save('04_渠道表现','渠道 已发数 消耗 留资 有效 有效线索成本',roll)
    return enriched,log

def run():
    now,log=pipeline()
    assert len(now)==357 and Counter(x[2] for x in log)=={'无效':3,'同编号内容不同':6,'重复记录':15}
    db=[];calls=[];fault=[True];rounds=[]
    def mock(path,data=None):
        if data is None:
            start=int(path.split('page_token=')[-1]) if 'page_token=' in path else 0
            return {'items':copy.deepcopy(db[start:start+100]),'has_more':start+100<len(db),'page_token':str(start+100)}
        records=data['records'];assert 0<len(records)<=100
        calls.append(len(records))
        for row in records:
            if 'record_id' not in row:db.append({'record_id':str(len(db)),'fields':copy.deepcopy(row['fields'])})
            else:db[int(row['record_id'])]=copy.deepcopy(row)
        if fault[0] and len(db)==200:
            fault[0]=False
            raise TimeoutError('模拟写入成功但响应超时')
        return {}
    def sync(label):
        add,update,old=f.diff(now,f.listing('target'))
        f.batch('target','create',add);f.batch('target','update',update)
        rounds.append([label,len(add),len(update),len(old),len(db)])
        return len(add),len(update),len(old)
    with patch.object(f,'api',mock),patch.object(f,'prefix','offline',create=True):
        try:sync('异常注入')
        except TimeoutError:rounds.append(['写入后响应超时',len(db),0,0,len(db)])
        assert len(db)==200
        assert sync('重新读取并补齐')==(157,0,0)
        assert sync('原数据再次同步')==(0,0,0)
        for k in list(now)[:12]:now[k]['负责人']='审核组'
        assert sync('修改12条')==(0,12,0) and sync('再次同步')==(0,0,0)
        assert len(db)==len(set(x['fields']['任务ID'] for x in db))==357 and calls==[100,100,100,57,12]
    save('04_同步测试','轮次 新增 更新 历史保留 目标记录数',rounds)
    return [len(now),len(log),sum(x['预警']!='正常' for x in now.values()),len(db)]
if __name__=='__main__':print(run())
