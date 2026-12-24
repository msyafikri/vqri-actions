import os, time
os.environ.setdefault("DISPLAY", ":0")
os.environ.setdefault("XAUTHORITY", "/run/cocoonbox-x/Xauthority")
from seleniumbase import SB
SITEKEY="0x4AAAAAAG0pXjVBxARmvM4d"
PROFILE=os.environ.get("SEAS_PROFILE", os.path.expanduser("~/seas-uc-profile-fresh2"))
with SB(uc=True, headed=True, user_data_dir=PROFILE) as sb:
    sb.uc_open_with_reconnect("https://os.seasonsprotocol.com/", 8)
    sb.sleep(6)
    print("page:", sb.get_title(), flush=True)
    sb.execute_script("""
      window.__tsToken=null; window.__tsErr=null;
      const div=document.createElement('div'); div.id='ts-box';
      div.style.cssText='position:fixed;top:220px;left:420px;z-index:999999;background:#fff;padding:10px';
      document.body.appendChild(div);
      const render=()=>{ window.turnstile.render(div,{sitekey:'%s',action:'checkin',theme:'dark',appearance:'always',
        callback:t=>{window.__tsToken=t;},'error-callback':e=>{window.__tsErr=String(e);return true;}}); };
      if(window.turnstile) render();
      else {const s=document.createElement('script');s.src='https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';s.onload=render;document.head.appendChild(s);}
    """ % SITEKEY)
    token=None
    for i in range(24):
        sb.sleep(3)
        st=sb.execute_script("return {token:window.__tsToken,err:window.__tsErr}")
        print("poll",i,"err=",st.get("err"),"token=",bool(st.get("token")),flush=True)
        if st.get("token"): token=st["token"]; break
        if i in (3,8,13,18):
            try:
                rect=sb.execute_script("const b=document.querySelector('#ts-box');const el=b?b.querySelector('iframe'):null;const t=el||b;if(!t)return null;const r=t.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}")
                print("rect",rect,flush=True)
                if rect:
                    x,y=rect["x"]+28,rect["y"]+32
                    for s in range(11):
                        sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",{"type":"mouseMoved","x":200+(x-200)*s/10,"y":150+(y-150)*s/10}); time.sleep(0.07)
                    time.sleep(0.4)
                    sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",{"type":"mousePressed","x":x,"y":y,"button":"left","clickCount":1}); time.sleep(0.11)
                    sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",{"type":"mouseReleased","x":x,"y":y,"button":"left","clickCount":1})
                    print("cdp click done",flush=True)
            except BaseException as e:
                print("click err",str(e)[:200],flush=True)
    if token:
        open("token.txt","w").write(token); print("TOKEN_OK len="+str(len(token))); print("TOKEN="+token)
    else:
        print("TOKEN_FAIL")
