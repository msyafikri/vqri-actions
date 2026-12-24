#!/usr/bin/env python3
# Turnstile token via SeleniumBase UC mode in Simular Box (route that passed
# Turnstile for megaseek signup). Native widget config mimicked exactly.
import os, time
os.environ.setdefault("DISPLAY", ":0")
os.environ.setdefault("XAUTHORITY", "/run/cocoonbox-x/Xauthority")
from seleniumbase import SB

SITEKEY = "0x4AAAAAAG0pXjVBxARmvM4d"
PROFILE = "/tmp/seas-uc-profile"

with SB(uc=True, headed=True, user_data_dir=PROFILE) as sb:
    sb.uc_open_with_reconnect("https://os.seasonsprotocol.com/", 6)
    sb.sleep(5)
    print("page:", sb.get_title(), sb.get_current_url(), flush=True)
    sb.execute_script("""
      window.__tsToken = null; window.__tsErr = null; window.__tsInteractive = false;
      const render = () => {
        const div = document.createElement('div'); div.id = 'ts-box';
        div.style.cssText = 'position:fixed;top:220px;left:420px;z-index:999999;background:#fff;padding:10px';
        document.body.appendChild(div);
        window.turnstile.render(div, {
          sitekey: '%s', action: 'checkin', theme: 'dark',
          appearance: 'interaction-only', execution: 'execute', 'refresh-expired': 'never',
          callback: (t) => { window.__tsToken = t; },
          'error-callback': (e) => { window.__tsErr = String(e); return true; },
          'before-interactive-callback': () => { window.__tsInteractive = true; },
          'after-interactive-callback': () => { window.__tsInteractive = false; }
        });
        window.turnstile.execute(div);
      };
      if (window.turnstile) render();
      else { const s = document.createElement('script');
        s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
        s.onload = render; document.head.appendChild(s); }
    """ % SITEKEY)
    token = None
    clicks = 0
    last_click = -99
    for i in range(40):
        sb.sleep(2.5)
        state = sb.execute_script(
            "return {token: window.__tsToken, err: window.__tsErr, interactive: !!window.__tsInteractive}")
        print("poll", i, "err=", state.get("err"), "interactive=", state.get("interactive"),
              "token=", bool(state.get("token")), flush=True)
        if state.get("token"):
            token = state["token"]; break
        if state.get("interactive") and clicks < 3 and i - last_click >= 8:
            clicks += 1
            last_click = i
            # CDP mouse click on checkbox (widget at top:220 left:420, pad 10)
            try:
                rect = sb.execute_script(
                    "const box=document.querySelector('#ts-box');"
                    "const el=box?box.querySelector('iframe'):null;"
                    "const target=el||box; if(!target) return null;"
                    "const r=target.getBoundingClientRect();"
                    "return {x:r.x,y:r.y,w:r.width,h:r.height,iw:innerWidth,ih:innerHeight,"
                    "html:box?box.innerHTML.slice(0,200):null}")
                print("iframe rect", rect, "DISPLAY=", os.environ.get("DISPLAY"), flush=True)
                if rect:
                    x, y = rect["x"] + 28, rect["y"] + 32
                    for s in range(11):
                        sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",
                            {"type": "mouseMoved", "x": 200 + (x - 200) * s / 10, "y": 150 + (y - 150) * s / 10})
                        time.sleep(0.07)
                    time.sleep(0.4)
                    sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",
                        {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
                    time.sleep(0.11)
                    sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent",
                        {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
                    print("cdp click done #", clicks, x, y, flush=True)
            except Exception as e:
                print("cdp click err:", str(e)[:300], flush=True)
    if token:
        open("token.txt","w").write(token)
        print("TOKEN_OK len=" + str(len(token)))
    else:
        print("TOKEN_FAIL")
