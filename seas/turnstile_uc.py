import os, time
from seleniumbase import SB
SITEKEY="0x4AAAAAAG0pXjVBxARmvM4d"
with SB(uc=True, headed=True, user_data_dir="/tmp/seas-uc-profile2") as sb:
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
    for i in range(16):
        sb.sleep(3)
        st=sb.execute_script("return {token:window.__tsToken,err:window.__tsErr}")
        print("poll",i,"err=",st.get("err"),"token=",bool(st.get("token")),flush=True)
        if st.get("token"): token=st["token"]; break
        if i in (1,4,7,10):
            try:
                sb.uc_gui_click_captcha()
                print("uc_gui_click_captcha done",flush=True)
            except Exception as e:
                print("uc_gui_click err",str(e)[:200],flush=True)
    if token:
        open("token.txt","w").write(token); print("TOKEN_OK len="+str(len(token)))
    else:
        print("TOKEN_FAIL")
