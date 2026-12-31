"""Query only Logitech HID++ identity and battery status; no settings changed."""
import ctypes as c
from ctypes import wintypes as w
import queue
import threading
import time
import json

k = c.WinDLL('kernel32', use_last_error=True)
s = c.WinDLL('setupapi', use_last_error=True)
hid = c.WinDLL('hid')
class GUID(c.Structure):
    _fields_ = [('a', w.DWORD), ('b', w.WORD), ('d', w.WORD), ('e', c.c_ubyte*8)]
class IFACE(c.Structure):
    _fields_ = [('size', w.DWORD), ('guid', GUID), ('flags', w.DWORD), ('reserved', c.c_void_p)]
hid.HidD_GetHidGuid.argtypes = [c.POINTER(GUID)]
s.SetupDiGetClassDevsW.argtypes = [c.POINTER(GUID), w.LPCWSTR, w.HWND, w.DWORD]
s.SetupDiGetClassDevsW.restype = c.c_void_p
s.SetupDiEnumDeviceInterfaces.argtypes = [c.c_void_p,c.c_void_p,c.POINTER(GUID),w.DWORD,c.POINTER(IFACE)]
s.SetupDiGetDeviceInterfaceDetailW.argtypes = [c.c_void_p,c.POINTER(IFACE),c.c_void_p,w.DWORD,c.POINTER(w.DWORD),c.c_void_p]
s.SetupDiDestroyDeviceInfoList.argtypes = [c.c_void_p]
k.CreateFileW.argtypes = [w.LPCWSTR,w.DWORD,w.DWORD,c.c_void_p,w.DWORD,w.DWORD,c.c_void_p]
k.CreateFileW.restype = c.c_void_p
k.ReadFile.argtypes = [c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(w.DWORD),c.c_void_p]
k.WriteFile.argtypes = [c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(w.DWORD),c.c_void_p]
k.CloseHandle.argtypes = [c.c_void_p]
k.CancelIoEx.argtypes = [c.c_void_p,c.c_void_p]
k.CreateEventW.argtypes = [c.c_void_p,w.BOOL,w.BOOL,w.LPCWSTR]
k.CreateEventW.restype = c.c_void_p
k.WaitForSingleObject.argtypes = [c.c_void_p,w.DWORD]
k.GetOverlappedResult.argtypes = [c.c_void_p,c.c_void_p,c.POINTER(w.DWORD),w.BOOL]
class OVERLAPPED(c.Structure):
    _fields_=[('internal',c.c_size_t),('high',c.c_size_t),('offset',w.DWORD),('offsethigh',w.DWORD),('event',c.c_void_p)]

def io(h,fn,b,timeout):
    ov=OVERLAPPED();ov.event=k.CreateEventW(None,True,False,None);n=w.DWORD()
    try:
        ok=fn(h,b,len(b),c.byref(n),c.byref(ov))
        if not ok:
            if c.get_last_error()!=997: return None
            if k.WaitForSingleObject(ov.event,timeout)!=0:
                k.CancelIoEx(h,c.byref(ov))
                k.GetOverlappedResult(h,c.byref(ov),c.byref(n),True)
                return None
            if not k.GetOverlappedResult(h,c.byref(ov),c.byref(n),False): return None
        return n.value
    finally: k.CloseHandle(ov.event)

def paths():
    g=GUID(); hid.HidD_GetHidGuid(c.byref(g))
    devs=s.SetupDiGetClassDevsW(c.byref(g),None,None,18)
    try:
        n=0
        while True:
            f=IFACE(); f.size=c.sizeof(f)
            if not s.SetupDiEnumDeviceInterfaces(devs,None,c.byref(g),n,c.byref(f)): break
            n+=1; size=w.DWORD()
            s.SetupDiGetDeviceInterfaceDetailW(devs,c.byref(f),None,0,c.byref(size),None)
            b=c.create_string_buffer(size.value); c.cast(b,c.POINTER(w.DWORD))[0]=8 if c.sizeof(c.c_void_p)==8 else 6
            if s.SetupDiGetDeviceInterfaceDetailW(devs,c.byref(f),b,size,None,None):
                p=c.wstring_at(c.addressof(b)+4)
                if 'vid_046d&pid_c52b' in p.lower() and ('col02' in p.lower() or 'col01' in p.lower()) and 'mi_02' in p.lower(): yield p
    finally: s.SetupDiDestroyDeviceInfoList(devs)

def run(path,shortpath):
    h=k.CreateFileW(path,0xC0000000,3,None,3,0x40000000,None)
    if h==c.c_void_p(-1).value: print(json.dumps({'open_error':c.get_last_error()})); return
    q=queue.Queue()
    stopped=threading.Event()
    def reader(handle,size):
        while not stopped.is_set():
            b=c.create_string_buffer(size)
            n=io(handle,k.ReadFile,b,500)
            if n: q.put(b.raw[:n])
    sh=k.CreateFileW(shortpath,0xC0000000,3,None,3,0x40000000,None)
    t=threading.Thread(target=reader,args=(h,20),daemon=True);t.start()
    st=threading.Thread(target=reader,args=(sh,7),daemon=True);st.start()
    def request(slot,feat,func=0,params=b''):
        while not q.empty(): q.get_nowait()
        packet=bytes([0x10,slot,feat,func|0xE])+params
        packet=packet.ljust(7,b'\0')
        if io(sh,k.WriteFile,c.create_string_buffer(packet,7),1000) is None:
            raise OSError(c.get_last_error(),'HID query write failed')
        until=time.monotonic()+1
        while time.monotonic()<until:
            try: r=q.get(timeout=max(.01,until-time.monotonic()))
            except queue.Empty: break
            if len(r)>=7 and r[1]==slot and r[2:4]==packet[2:4]: return r[4:]
            if len(r)>=7 and r[1]==slot and r[2] in (0x8f,0xff):
                print(json.dumps({'slot':slot,'error_response':r.hex()}),flush=True); return None
        return None
    try:
        print(json.dumps({'receiver':path}),flush=True)
        for slot in range(1,7):
            f=request(slot,0,params=bytes.fromhex('1000'))
            if not f or not f[0]: continue
            name=''; nf=request(slot,0,params=bytes.fromhex('0005'))
            if nf and nf[0]:
                length=request(slot,nf[0])
                if length:
                    raw=b''
                    while len(raw)<length[0]:
                        chunk=request(slot,nf[0],0x10,bytes([len(raw)]))
                        if not chunk: break
                        raw+=chunk
                    name=raw[:length[0]].decode('utf-8',errors='replace')
            battery=request(slot,f[0]); cap=request(slot,f[0],0x10)
            print(json.dumps({'slot':slot,'name':name,'feature':f[0],'battery_raw':battery.hex() if battery else None,'level_percent':battery[0] if battery and battery[0] else None,'next_level':battery[1] if battery else None,'status':battery[2] if battery else None,'capabilities':cap.hex() if cap else None}),flush=True)
    finally:
        stopped.set();k.CancelIoEx(h,None);k.CancelIoEx(sh,None);t.join(timeout=1);st.join(timeout=1);k.CloseHandle(h);k.CloseHandle(sh)

found=list(paths())
if not found: print('No Unifying long-report HID interface found')
for path in found:
    if 'col02' in path.lower():
        short=next((p for p in found if 'col01' in p.lower()),None)
        if short: run(path,short)
