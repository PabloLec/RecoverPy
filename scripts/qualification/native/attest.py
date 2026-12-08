"""Pure checks on trusted attacher transcripts. These do not independently
authenticate untrusted JSON/plist; caller must invoke trusted OS tools itself.
"""
from pathlib import Path
import os
import re
import random

class AttachmentError(ValueError): pass
def check(ok, msg):
    if not ok: raise AttachmentError(msg)
def path_match(value, expected):
    if not isinstance(value,str) or not value or "\0" in value: return False
    try:
        # Windows normalize only on native Windows. Both paths must exist.
        return os.path.normcase(str(Path(value).resolve(strict=True))) == os.path.normcase(str(Path(expected).resolve(strict=True)))
    except (OSError,ValueError,RuntimeError):
        return False

def whole_disks(entry):
    check(isinstance(entry,dict),"bad attachment record")
    entities=entry.get("system-entities")
    check(isinstance(entities,list) and len(entities)<=256,"bad entities")
    result=[]
    for e in entities:
        check(isinstance(e,dict),"bad entity")
        dev=e.get("dev-entry")
        if dev is None:continue
        check(isinstance(dev,str) and re.fullmatch(r"/dev/disk[0-9]+(?:s[0-9]+)*",dev),"bad BSD node")
        if re.fullmatch(r"/dev/disk[0-9]+",dev):result.append(dev)
    check(len(result)==1,"one whole disk required for this fixture")
    root=result[0]
    check(all(e.get("dev-entry") is None or
              e["dev-entry"]==root or
              re.fullmatch(re.escape(root)+r"(?:s[0-9]+)+",e["dev-entry"])
              for e in entities),"unrelated partition node")
    return root

def mac_attestation(attach, info, fixture):
    root=whole_disks(attach)
    check(isinstance(info,dict),"bad hdiutil info")
    entries=info.get("images")
    check(isinstance(entries,list) and len(entries)<=1024,"bad images")
    matches=[e for e in entries if isinstance(e,dict) and path_match(e.get("image-path"),fixture)]
    check(len(matches)==1,"fixture backing association ambiguous")
    check(whole_disks(matches[0])==root,"changed device association")
    # Read-only and identity checks on actual fd are still mandatory.
    return root

def win_attestation(report, fixture, size):
    check(isinstance(report,dict),"bad report")
    check(path_match(report.get("image_path"),fixture),"wrong VHD backing path")
    check(report.get("attached") is True,"not attached")
    check(report.get("is_boot") is False and report.get("is_system") is False
          and report.get("is_read_only") is True,"unsafe disk flags")
    check(type(report.get("size")) is int and report["size"]==size,"wrong virtual size")
    n=report.get("disk_number")
    check(type(n) is int and 0<=n<0xffffffff,"bad disk number")
    check(report.get("partition_style")=="GPT","GPT fixture not recognized")
    return n

def selftest(fixture):
    import copy
    fixture=str(Path(fixture).resolve(strict=True))
    a={"system-entities":[{"dev-entry":"/dev/disk27"},{"dev-entry":"/dev/disk27s1"}]}
    i={"images":[{"image-path":fixture,**a}]}
    assert mac_attestation(a,i,fixture)=="/dev/disk27"
    w={"image_path":fixture,"attached":True,"is_boot":False,"is_system":False,
       "is_read_only":True,"size":67108864,"disk_number":27,"partition_style":"GPT"}
    assert win_attestation(w,fixture,67108864)==27
    def reject(f):
        try:f()
        except AttachmentError:pass
        else:raise AssertionError("unsafe attestation accepted")
    for field in ("image_path","attached","is_boot","is_system","is_read_only","size","disk_number","partition_style"):
        for bad in (None,[],{},"false","true","27",-1,1<<64):
            d=dict(w);d[field]=bad
            reject(lambda:win_attestation(d,fixture,67108864))
    for k in ("attached","is_boot","is_system","is_read_only","size","disk_number"):
        d=dict(w);d[k]=not d[k];reject(lambda:win_attestation(d,fixture,67108864))
    bad_mac=[
      {"system-entities":[]},
      {"system-entities":[{"dev-entry":"/dev/disk27"},{"dev-entry":"/dev/disk28"}]},
      {"system-entities":[{"dev-entry":"/dev/disk27"},{"dev-entry":"/dev/disk28s1"}]},
      {"system-entities":[{"dev-entry":"/dev/rdisk27"}]},
      {"system-entities":[{"dev-entry":"/dev/disk27/../disk0"}]},
    ]
    for b in bad_mac:reject(lambda:mac_attestation(b,i,fixture))
    reject(lambda:mac_attestation(a,{"images":i["images"]*2},fixture))
    reject(lambda:mac_attestation(a,{"images":[]},fixture))
    wrong=copy.deepcopy(i);wrong["images"][0]["system-entities"]=[{"dev-entry":"/dev/disk28"}]
    reject(lambda:mac_attestation(a,wrong,fixture))
    print("78 malformed/ambiguous attachment cases rejected")
if __name__=="__main__":
    import sys
    selftest(sys.argv[1])
