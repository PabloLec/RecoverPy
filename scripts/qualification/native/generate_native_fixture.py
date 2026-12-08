"""Generate synthetic disk fixtures. Existing paths are never overwritten."""
from pathlib import Path
import struct as S, uuid, zlib, hashlib, shutil, tempfile, json
from binascii import crc32
MIB=2**20
SIZE=64*MIB
DATA_GUID=uuid.UUID('EBD0A0A2-B9E5-4433-87C0-68B6B72699C7')
RAW_GUID=uuid.UUID('A33BCD22-1BBE-4532-959E-14309D13CB89')
NS=uuid.UUID('b9d1cda8-2535-4e27-9ded-fad14c66e503')
def gid(name):return uuid.uuid5(NS,name)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def create_gpt(path,B=512):
    assert B in (512,4096)
    N=SIZE//B; k=16384//B
    parts=[(MIB//B,49*MIB//B-1,DATA_GUID,'fixture-data'),(50*MIB//B,60*MIB//B-1,RAW_GUID,'fixture-raw')]
    mbr=bytearray(B); S.pack_into('<B3sB3sII',mbr,446,0,b'\x00\x02\x00',0xee,b'\xff'*3,1,N-1);mbr[510:512]=b'\x55\xaa'
    entries=bytearray(16384)
    for i,(start,end,typ,name) in enumerate(parts):
        S.pack_into('<16s16sQQQ72s',entries,128*i,typ.bytes_le,gid(f'{B}-{name}').bytes_le,start,end,0,name.encode('utf-16le'))
    def header(me,other,table):
        h=bytearray(B)
        S.pack_into('<8sIIIIQQQQ16sQIII',h,0,b'EFI PART',0x10000,92,0,0,me,other,2+k,N-k-2,gid(str(B)).bytes_le,table,128,128,crc32(entries))
        S.pack_into('<I',h,16,crc32(h[:92]))
        return h
    marks={b'RECOVERPY-MARKER-BOUNDARY-7E21':56*MIB-7,
           b'RECOVERPY-MARKER-FIRST-RAW':50*MIB,
           b'RECOVERPY-MARKER-LAST-RAW':60*MIB-len(b'RECOVERPY-MARKER-LAST-RAW')}
    with path.open('xb') as f:
        f.truncate(SIZE)
        def put(o,d):f.seek(o);f.write(d)
        put(0,mbr);put(B,header(1,N-1,2));put(2*B,entries)
        put((N-1-k)*B,entries);put((N-1)*B,header(N-1,1,N-1-k))
        for marker,offset in marks.items():put(offset,marker)
        if B==512:
            # FAT16 fixture: partition [1 MiB,49 MiB), 98304 sectors
            start=parts[0][0]*B; T=48*MIB//B; spc=4; rootsec=32; fatsec=1
            while fatsec*B<(2+(T-1-2*fatsec-rootsec)//spc)*2:fatsec+=1
            clusters=(T-1-2*fatsec-rootsec)//spc
            assert 4085<=clusters<65525
            boot=bytearray(B); boot[:3]=b'\xeb\x3c\x90';boot[3:11]=b'MSDOS5.0'
            S.pack_into('<HBHBHHBHHHII',boot,11,B,spc,1,2,512,0,0xf8,fatsec,63,255,parts[0][0],T)
            boot[36]=0x80;boot[38]=0x29;S.pack_into('<I',boot,39,0x52A1F017)
            boot[43:54]=b'RECOVERPY  ';boot[54:62]=b'FAT16   ';boot[510:512]=b'\x55\xaa';put(start,boot)
            fat=bytearray(fatsec*B);S.pack_into('<HHH',fat,0,0xfff8,0xffff,0xffff) # cluster 2 active, 3 free
            put(start+B,fat);put(start+(1+fatsec)*B,fat)
            root=start+(1+2*fatsec)*B; data=root+rootsec*B
            live=b'RECOVERPY-LIVE-FAT16-84D56'
            deleted=b'RECOVERPY-DELETED-FAT16-A37B6'
            def entry(name,cluster,length):
                d=bytearray(32); d[:11]=name;d[11]=0x20;S.pack_into('<HHHI',d,22,0,0x5821,cluster,length);return d
            put(root,entry(b'LIVE    TXT',2,len(live))+entry(b'\xe5ELETED TXT',3,len(deleted)))
            put(data,live);put(data+spc*B,deleted)
            marks[live]=data;marks[deleted]=data+spc*B
    return marks,parts

def fixed_vhd(raw,dest):
    size=raw.stat().st_size; sectors=size//512
    assert sectors==131072
    # VHD spec CHS branch for this 64 MiB image
    spt=17;cth=sectors//spt;heads=max(4,(cth+1023)//1024);cyl=cth//heads
    assert heads<=16 and cyl<65536
    footer=bytearray(512)
    S.pack_into('>8sIIQI4sI4sQQHBBII16sB',footer,0,b'conectix',2,0x10000,0xffffffffffffffff,0,b'RCPY',0x10000,b'Wi2k',size,size,cyl,heads,spt,2,0,gid('vhd').bytes,0)
    S.pack_into('>I',footer,64,(~sum(footer))&0xffffffff)
    with raw.open('rb') as src,dest.open('xb') as out:shutil.copyfileobj(src,out);out.write(footer)
    return footer
def check_gpt(p,B,parts):
    N=SIZE//B
    with p.open('rb') as f:
        for i in [1,N-1]:
            f.seek(i*B); h=bytearray(f.read(B)); assert h[:8]==b'EFI PART'
            checksum=int.from_bytes(h[16:20],'little');h[16:20]=b'\0'*4;assert crc32(h[:92])==checksum
            f.seek(int.from_bytes(h[72:80],'little')*B);entries=f.read(16384)
            assert crc32(entries)==int.from_bytes(h[88:92],'little')
            for j,(start,end,*_) in enumerate(parts):
                assert tuple(S.unpack_from('<QQ',entries,j*128+32))==(start,end)
if __name__=='__main__':
    import sys
    d=Path(sys.argv[1]);d.mkdir()
    allmeta={}
    for B in (512,4096):
        p=d/f'gpt-{B}.img';marks,parts=create_gpt(p,B);check_gpt(p,B,parts)
        allmeta[p.name]={'bytes':SIZE,'block_size':B,'sha256':digest(p),'markers':{m.decode():o for m,o in marks.items()},'parts':[[a,b] for a,b,*_ in parts]}
    v=d/'gpt-512.vhd';footer=fixed_vhd(d/'gpt-512.img',v)
    check=bytearray(footer);expected=int.from_bytes(check[64:68],'big');check[64:68]=b'\0'*4;assert (~sum(check))&0xffffffff==expected
    allmeta[v.name]={'bytes':v.stat().st_size,'sha256':digest(v)}
    print(json.dumps(allmeta,indent=2))
