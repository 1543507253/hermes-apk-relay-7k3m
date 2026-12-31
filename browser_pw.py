import asyncio, os, json, re
from playwright.async_api import async_playwright

PKG = "ai.nousresearch.hermes.mobile"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

captured_urls = []

async def try_pw_download(context, url, referer, tag):
    try:
        print(f"[{tag}] API request download via context: {url[:140]}", flush=True)
        resp = await context.request.get(url, headers={"Referer": referer, "User-Agent": UA}, timeout=90000)
        print(f"[{tag}] status={resp.status} len_hdr={resp.headers.get('content-length')}", flush=True)
        if resp.status == 200:
            body = await resp.body()
            if len(body) > 10000 and body[:2] == b"PK":
                p = f"work/browser_dl/{tag}_{len(body)}.bin"
                os.makedirs("work/browser_dl", exist_ok=True)
                with open(p, "wb") as f:
                    f.write(body)
                print(f"[{tag}] SAVED_PK {p} size={len(body)}", flush=True)
                return True
    except Exception as e:
        print(f"[{tag}] context.request err: {str(e)[:150]}", flush=True)
    return False

async def evozi_flow(browser):
    ctx = await browser.new_context(user_agent=UA, accept_downloads=True)
    page = await ctx.new_page()

    async def on_response(resp):
        u = resp.url
        if "evozi.com" in u and ("api-" in u or "/download" in u or "generate" in u):
            try:
                txt = await resp.text()
                print(f"[evozi-resp] {resp.status} {u[:120]} body={txt[:600]}", flush=True)
                m = re.search(r'"url"\s*:\s*"([^"]+)"', txt)
                if m:
                    link = m.group(1).replace("\\/", "/")
                    if link.startswith("//"):
                        link = "https:" + link
                    elif link.startswith("/"):
                        link = "https://api-apk.evozi.com" + link
                    captured_urls.append(link)
                    print("[evozi-URL-CAPTURED]", link[:180], flush=True)
                    with open("work/browser_urls.txt", "a") as f:
                        f.write(link + "\n")
            except Exception:
                pass

    page.on("response", on_response)

    try:
        await page.goto(f"https://apps.evozi.com/apk-downloader/?id={PKG}", timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        print("[evozi] title:", await page.title(), flush=True)
        btns = await page.evaluate("""() => Array.from(document.querySelectorAll('button, input[type=submit], a.btn, a.button')).map(e => ({tag:e.tagName, text:(e.innerText||e.value||'').trim(), id:e.id, cls:e.className})).slice(0,25)""")
        print("[evozi] buttons:", json.dumps(btns, ensure_ascii=False), flush=True)

        inputs = page.locator("input[type=text], input:not([type])")
        cnt = await inputs.count()
        for i in range(cnt):
            try:
                v = await inputs.nth(i).input_value()
                if not v or PKG in v:
                    await inputs.nth(i).fill(PKG)
            except Exception:
                pass

        for kw in ["Generate", "Download APK", "Download"]:
            loc = page.locator(f"button:has-text('{kw}'), a.btn:has-text('{kw}'), input[value*='{kw}']").first
            if await loc.count() > 0:
                try:
                    await loc.click(timeout=5000, force=True)
                    print(f"[evozi] clicked kw={kw}", flush=True)
                    break
                except Exception as e:
                    print(f"[evozi] click fail {kw}: {str(e)[:80]}", flush=True)

        for _ in range(20):
            if captured_urls:
                break
            await page.wait_for_timeout(2000)

        if captured_urls:
            for idx, u in enumerate(list(dict.fromkeys(captured_urls))[:3]):
                if await try_pw_download(ctx, u, "https://apps.evozi.com/apk-downloader/", f"evozi_ctx_{idx}"):
                    break
        try:
            links = await page.evaluate("""() => Array.from(document.querySelectorAll('a')).map(a=>a.href).filter(h => h && (h.includes('.apk') || h.includes('evozi')))""")
            print("[evozi] all dl-ish links:", links[:15], flush=True)
        except Exception:
            pass
    except Exception as e:
        print("[evozi] err:", str(e)[:200], flush=True)
    await ctx.close()

async def apkpure_pw_flow(browser):
    ctx = await browser.new_context(user_agent=UA, accept_downloads=True)
    page = await ctx.new_page()
    found_href = []

    def on_req(req):
        u = req.url
        if (".apk" in u or "d.apkpure" in u or "winudf" in u or "download" in u) and not u.endswith(".js"):
            if "apkpure" in u or "winudf" in u:
                found_href.append(u)

    page.on("request", on_req)
    urls = [
        f"https://apkpure.com/hermes-agent/{PKG}/download",
        f"https://apkpure.com/search?q={PKG}",
        f"https://apkpure.net/hermes-agent/{PKG}/download",
    ]
    try:
        for u in urls:
            try:
                r = await page.goto(u, timeout=30000, wait_until="domcontentloaded")
                print(f"[apkpure-pw] goto {u} status={r.status if r else None} title={await page.title()}", flush=True)
                await page.wait_for_timeout(4000)
                if r and r.status == 200 and "Attention" not in (await page.title()):
                    hrefs = await page.evaluate("""() => Array.from(document.querySelectorAll('a')).map(a=>({href:a.href, text:(a.innerText||'').trim()})).filter(x => x.href && (x.href.includes('download') || x.href.includes('d.apkpure') || x.text.includes('Download APK')))""")
                    print("[apkpure-pw] candidate links:", json.dumps(hrefs[:15], ensure_ascii=False), flush=True)
                    for h in hrefs:
                        if h["href"]:
                            captured_urls.append(h["href"])
                            with open("work/browser_urls.txt", "a") as f:
                                f.write(h["href"] + "\n")
                    for txt in ["Download APK", "Download", "APK ("]:
                        loc = page.locator(f"a:has-text('{txt}')").first
                        if await loc.count() > 0:
                            try:
                                async with page.expect_download(timeout=25000) as di:
                                    await loc.click(timeout=8000, force=True)
                                dl = await di.value
                                p = f"work/browser_dl/apkpure_pw_{txt[:4]}.apk"
                                os.makedirs("work/browser_dl", exist_ok=True)
                                await dl.save_as(p)
                                print("[apkpure-pw] SAVED download:", p, flush=True)
                                await ctx.close()
                                return
                            except Exception as e:
                                print(f"[apkpure-pw] click {txt} download err:", str(e)[:120], flush=True)
            except Exception as e:
                print(f"[apkpure-pw] url {u} err:", str(e)[:120], flush=True)
    finally:
        if found_href:
            with open("work/browser_urls.txt", "a") as f:
                for h in found_href:
                    f.write(h + "\n")
        await ctx.close()

async def apkcombo_flow(browser):
    ctx = await browser.new_context(user_agent=UA, accept_downloads=True)
    page = await ctx.new_page()
    slugs = ["hermes-agent", "hermes"]
    try:
        for s in slugs:
            u = f"https://apkcombo.com/{s}/{PKG}/"
            try:
                r = await page.goto(u, timeout=25000, wait_until="domcontentloaded")
                print(f"[apkcombo] {u} status={r.status if r else None} title={await page.title()}", flush=True)
                if r and r.status == 200:
                    dl_url = u + "download/"
                    r2 = await page.goto(dl_url, timeout=25000, wait_until="domcontentloaded")
                    await page.wait_for_timeout(3000)
                    hrefs = await page.evaluate("""() => Array.from(document.querySelectorAll('a')).map(a=>({href:a.href, text:(a.innerText||'').trim()})).filter(x => x.href && (x.href.includes('.apk') || x.text.includes('APK') || x.href.includes('download')))""")
                    print("[apkcombo] dl page links:", json.dumps(hrefs[:20], ensure_ascii=False), flush=True)
                    for h in hrefs:
                        if ".apk" in h["href"] or "r2?" in h["href"]:
                            captured_urls.append(h["href"])
                            with open("work/browser_urls.txt", "a") as f:
                                f.write(h["href"] + "\n")
                    for txt in ["APK", "Download"]:
                        loc = page.locator(f"a:has-text('{txt}')").first
                        if await loc.count() > 0:
                            try:
                                async with page.expect_download(timeout=20000) as di:
                                    await loc.click(timeout=6000, force=True)
                                dl = await di.value
                                p = f"work/browser_dl/combo_{s}_{txt}.bin"
                                await dl.save_as(p)
                                print("[apkcombo] SAVED:", p, flush=True)
                                return
                            except Exception as e:
                                print("[apkcombo] click err:", str(e)[:100], flush=True)
            except Exception as e:
                print(f"[apkcombo] {u} err:", str(e)[:100], flush=True)
    finally:
        await ctx.close()

async def main():
    os.makedirs("work/browser_dl", exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        await evozi_flow(browser)
        import zipfile
        has_pk = any(os.path.isfile("work/browser_dl/" + f) and zipfile.is_zipfile("work/browser_dl/" + f) for f in os.listdir("work/browser_dl"))
        if not has_pk:
            await apkpure_pw_flow(browser)
        has_pk2 = any(os.path.isfile("work/browser_dl/" + f) and zipfile.is_zipfile("work/browser_dl/" + f) for f in os.listdir("work/browser_dl"))
        if not has_pk2:
            await apkcombo_flow(browser)
        await browser.close()

asyncio.run(main())
