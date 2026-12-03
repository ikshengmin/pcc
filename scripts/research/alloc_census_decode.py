"""Strict host decoder for whole-only diagnostic export and exact sibling PC map."""
import bisect,hashlib,json,struct,sys,stat
from pathlib import Path
DENSE=65536;SPARSE=2048;SITE=8192;SNAP=32+DENSE*40+SPARSE*48;ARITY=66;STRING_BYTES=2*SITE*24;MASK=(1<<32)-1
MAGIC=0x314c4f48454c4f57;TERM=0x3154454c504d4f43
sha=lambda b:hashlib.sha256(b).hexdigest()
def require(x,msg):
    if not x:raise ValueError(msg)
def read(p,cap):
    p=Path(p);s=p.lstat();require(stat.S_ISREG(s.st_mode)and 0<s.st_size<=cap,'bounded regular file');d=p.read_bytes();require(len(d)==s.st_size,'size change');return d

def map_sites(image_path,map_path,sites,string_planes=None):
    image=read(image_path,1024*1024*1024);lines=read(map_path,128*1024*1024).splitlines();head=json.loads(lines[0]);require(head['schema']=='pcc.owned-elf-function-map.v1' and head['image_sha256']==sha(image) and head['image_bytes']==len(image),'map/image identity');rows=[json.loads(x)for x in lines[1:]];require(len(rows)==head['function_count'],'function count');starts=[x['start']for x in rows];require(all(x['start']<x['end'] and 0<=x['file_offset']<=len(image)-(x['end']-x['start']) for x in rows),'ranges');require(all(rows[i-1]['end']<=rows[i]['start']for i in range(1,len(rows))),'sorted nonoverlap')
    def target(name):
        found=[x for x in rows if x['name']==name];require(len(found)==1,'exact target symbol '+name);return found[0]['start']
    def owner(pc,dest):
        i=bisect.bisect_right(starts,pc-5)-1
        if i>=0:
            r=rows[i]
            if r['start']<=pc-5 and pc-1<r['end']:
                off=r['file_offset']+(pc-5-r['start']);code=image[off:off+5]
                if len(code)==5 and code[0]==0xE8 and pc+struct.unpack('<i',code[1:])[0]==dest:return r['name']
        return 'UNKNOWN'
    dest=target('py_tuple_new');resolved=[]
    for pc,n,fail,sum_n,nbytes,n2 in sites:
        resolved.append(dict(return_pc=pc,caller=owner(pc,dest),success=n,failure=fail,sum_arity=sum_n,requested_bytes=nbytes,arity2=n2))
    strings=[]
    if string_planes is not None:
        for name,plane in zip(('pcc_gc_alloc','py_str_new'),string_planes,strict=True):
            dest=target(name);strings.append([dict(return_pc=pc,caller=owner(pc,dest),success=n,requested_bytes=b) for pc,n,b in plane])
    return resolved,head,strings

def parse(path,image,map_path):
    data=read(path,16*1024*1024);require(len(data)>=136,'truncated');h=struct.unpack_from('<16Q',data);require(h[0]==MAGIC and h[1] in (1,2) and h[2:5]==(1,SNAP,DENSE*8) and h[6:8]==(SITE*48,ARITY) and h[14]==(STRING_BYTES if h[1]==2 else 0) and h[15]==0,'header');name_n=h[5];require(name_n<=1048576,'name cap');expected=128+SNAP+2*DENSE*8+name_n+SITE*48+2*ARITY*8+h[14]+8;require(len(data)==expected and struct.unpack_from('<Q',data,len(data)-8)[0]==TERM,'terminal or size');p=128;ident,r0,r1,error=struct.unpack_from('<4Q',data,p);p+=32;require(ident==0 and error==0,'snapshot invalid');tags={}
    def check(tag,values):
        a,b,c,d,e=values;require(e==0 and a==c and d<=b,'row invalid');
        if a or b or c or d:require(tag not in tags,'duplicate tag');tags[tag]=dict(success=c,bytes=d,requested=b)
    for tag in range(DENSE):check(tag,struct.unpack_from('<5Q',data,p));p+=40
    for i in range(SPARSE):
        key,*v=struct.unpack_from('<6Q',data,p);p+=48
        if not key:require(not any(v),'empty sparse value');continue
        require(1<=key<=1<<32,'sparse key');tag=(key-1)&MASK;tag=tag-(1<<32)if tag>=1<<31 else tag;require(tag<0 or tag>=DENSE,'sparse overlaps dense');check(tag,v)
    require(sum(x['success']for x in tags.values())==h[8]and sum(x['bytes']for x in tags.values())==h[9],'totals');off=struct.unpack_from('<'+str(DENSE)+'Q',data,p);p+=DENSE*8;lens=struct.unpack_from('<'+str(DENSE)+'Q',data,p);p+=DENSE*8;name_data=data[p:p+name_n];p+=name_n;labels={}
    for tag,(o,n) in enumerate(zip(off,lens,strict=True)):
        if not o:require(n==0,'missing name offset');continue
        require(104<=tag<DENSE and tag!=200 and o<=name_n and n<1024 and n<name_n-(o-1) and name_data[o-1+n]==0,'name extent');labels[tag]=name_data[o-1:o-1+n].decode('utf8','backslashreplace')
    sites=[];seen=set()
    for i in range(SITE):
        pc,n,fail,sum_n,b,n2=struct.unpack_from('<6Q',data,p);p+=48
        if not pc:require(not (n or fail or sum_n or b or n2),'empty site');continue
        require(pc not in seen and fail==0 and b==n*24+sum_n*8 and n2<=n,'site invalid');seen.add(pc);sites.append((pc,n,fail,sum_n,b,n2))
    arity=struct.unpack_from('<66Q',data,p);p+=66*8;failed=struct.unpack_from('<66Q',data,p);p+=66*8;require(not any(failed)and sum(arity)==sum(x[1]for x in sites)==h[10]and sum(x[4]for x in sites)==h[11],'canonical tuple totals');require(tags.get(7,{}).get('success',0)-h[10]==h[12]and tags.get(7,{}).get('bytes',0)-h[11]==h[13],'tag7 residual');
    string_planes=None
    if h[1]==2:
        string_planes=[];string_totals=[]
        for kind in range(2):
            plane=[];seen=set()
            for i in range(SITE):
                pc,n,b=struct.unpack_from('<3Q',data,p);p+=24
                if not pc:require(not (n or b),'empty string site');continue
                require(pc not in seen and n>0 and b>=41*n,'string site invalid');seen.add(pc);plane.append((pc,n,b))
            string_planes.append(plane);string_totals.append((sum(x[1] for x in plane),sum(x[2] for x in plane)))
        total=tags.get(4,{});require(string_totals[0]==(total.get('success',0),total.get('bytes',0)),'string allocator total');require(all(a<=b for a,b in zip(string_totals[1],string_totals[0],strict=True)),'canonical string residual');residual_n=string_totals[0][0]-string_totals[1][0];residual_bytes=string_totals[0][1]-string_totals[1][1];require(residual_bytes>=41*residual_n and (residual_n or not residual_bytes),'canonical string residual geometry')
    require(p+8==len(data),'size drift');resolved,head,strings=map_sites(image,map_path,sites,string_planes)
    report=dict(scope='whole diagnostic process-start to successful main return; caller direct E8 or UNKNOWN',export_sha256=sha(data),image_sha256=head['image_sha256'],tags=tags,class_labels=labels,total_success=h[8],total_bytes=h[9],canonical_tuple_success=h[10],canonical_tuple_bytes=h[11],tag7_residual_success=h[12],tag7_residual_bytes=h[13],arity=arity,sites=sorted(resolved,key=lambda x:-x['success']),rejected=[r0,r1],terminal_pair_available=False)
    if string_planes is not None:
        report['string_origins']={'allocated':sorted(strings[0],key=lambda x:-x['success']),'canonical_str_new':sorted(strings[1],key=lambda x:-x['success']),'canonical_success':string_totals[1][0],'canonical_bytes':string_totals[1][1],'residual_success':string_totals[0][0]-string_totals[1][0],'residual_bytes':string_totals[0][1]-string_totals[1][1]}
    return report
if __name__=='__main__':print(json.dumps(parse(*sys.argv[1:]),indent=2))
