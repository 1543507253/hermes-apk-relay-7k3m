import asyncio, os, json, re
from playwright.async_api import async_playwright

PKG = "ai.nousresearch.hermes.mobile"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

async def main():
    os.makedirs("work/browser_dl", exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path="/usr/bin/google-chrome", headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"]
        )
        ctx = await browser.new_context(user_agent=UA, accept_downloads=True)
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = await ctx.new_page()

        page.on("request", lambda req: print(f"[REQ] {req.method} {req.url[:140]} post={str(req.post_data)[:200]}", flush=True) if ("evozi" in req.url and not any(x in req.url for x in [".css", ".js", ".png", ".woff", "fonts", "analytics", "gtag", "googletagmanager"])) else None)

        async def on_resp(resp):
            if "evozi" in resp.url and not any(x in resp.url for x in [".css", ".js", ".png", ".woff", "fonts"]):
                try:
                    body = await resp.text()
                    print(f"[RESP] {resp.status} {resp.url[:140]} -> {body[:500]}", flush=True)
                    m = re.search(r'"url"\s*:\s*"([^"]+)"', body)
                    if m and (".apk" in m.group(1) or "download" in m.group(1) or "file" in m.group(1)):
                        u = m.group(1).replace("\\/", "/").replace("\\", "")
                        if u.startswith("//"): u = "https:" + u
                        print("[FOUND_DL_URL]", u, flush=True)
                        try:
                            async with page.expect_download(timeout=20000) as di:
                                await page.evaluate("(u) => { const a = document.createElement('a'); a.href = u; a.download = 'app.apk'; document.body.appendChild(a); a.click(); }", u)
                            dl = await di.value
                            await dl.save_as("work/browser_dl/evozi_pw_found.apk")
                            print("[SAVED_EVOLI_URL]", flush=True)
                        except Exception as e:
                            print("[dl via a.click failed]", str(e)[:100], flush=True)
                except Exception:
                    pass

        page.on("response", on_resp)

        try:
            await page.goto(f"https://apps.evozi.com/apk-downloader/?id={PKG}", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(5000)
            top_a = await page.evaluate("""() => Array.from(document.querySelectorAll('a.btn-primary')).map(a => a.href)""")
            print("[evozi] top btn-primary hrefs:", top_a, flush=True)

            if await page.locator("#generate_apk").count() > 0:
                await page.locator("#generate_apk").click(force=True, timeout=8000)
                print("[evozi] clicked #generate_apk", flush=True)
                await page.wait_for_timeout(15000)
                txt = await page.evaluate("""() => document.body.innerText.slice(0, 3000)""")
                print("[evozi] body text snippet:", txt[:1500].replace("\n", " | "), flush=True)

            for f in os.listdir("work/browser_dl"):
                if f.endswith(".apk"):
                    print("[evozi] already saved:", f, flush=True)
                    await browser.close()
                    return

            if top_a:
                href = top_a[0]
                print("[evozi] visiting top_a href:", href, flush=True)
                r = await page.goto(href, timeout=30000, wait_until="domcontentloaded")
                print("[evozi] after goto top_a status=", r.status if r else None, "url=", page.url, "title=", await page.title(), flush=True)
                await page.wait_for_timeout(4000)
                for sel in ["#generate_apk", "button.btn-info", "a.btn-success", "button:has-text('Generate')"]:
                    if await page.locator(sel).count() > 0:
                        try:
                            await page.locator(sel).first.click(force=True, timeout=6000)
                            print("[evozi] clicked on page2:", sel, flush=True)
                            await page.wait_for_timeout(15000)
                            break
                        except Exception:
                            pass
        except Exception as e:
            print("[evozi] top err:", str(e)[:200], flush=True)
        await browser.close()

asyncio.run(main())
