import asyncio, os
from playwright.async_api import async_playwright

async def main():
    os.makedirs("work", exist_ok=True)
    async with async_playwright() as p:
        chrome_path = "/usr/bin/google-chrome"
        browser = await p.chromium.launch(executable_path=chrome_path, headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            accept_downloads=True
        )
        page = await ctx.new_page()
        try:
            await page.goto("https://apps.evozi.com/apk-downloader/?id=ai.nousresearch.hermes.mobile", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(5000)
            print("evozi title:", await page.title(), flush=True)
            for sel in ["input[type=text]", "input[name=app_id]", "#app_id"]:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    try:
                        v = await loc.input_value()
                        if not v:
                            await loc.fill("ai.nousresearch.hermes.mobile")
                    except Exception:
                        pass
            clicked = False
            for sel in ["#dl_link", "button:has-text('Generate')", "button:has-text('Download')", "button[type=submit]", "a:has-text('Generate')"]:
                loc = page.locator(sel).first
                try:
                    if await loc.count() > 0 and await loc.is_visible():
                        await loc.click(timeout=6000)
                        print("clicked:", sel, flush=True)
                        clicked = True
                        break
                except Exception as e:
                    print("click skip:", sel, str(e)[:80], flush=True)
            if not clicked:
                print("no button clicked", flush=True)

            for _ in range(25):
                await page.wait_for_timeout(3000)
                hrefs = await page.evaluate("() => Array.from(document.querySelectorAll('a')).map(a => a.href).filter(Boolean)")
                cand = [h for h in hrefs if h and (".apk" in h or ("evozi" in h and ("token" in h or "file" in h)))]
                cand = [h for h in cand if "apk-downloader" not in h and "play.google" not in h]
                if cand:
                    cand = list(dict.fromkeys(cand))
                    print("EVOZI_HREFS:", cand[:10], flush=True)
                    with open("work/evozi_hrefs.txt", "w") as f:
                        f.write("\n".join(cand[:10]))
                    try:
                        async with page.expect_download(timeout=20000) as di:
                            await page.evaluate("() => { const a = Array.from(document.querySelectorAll('a')).find(x => x.href && (x.href.includes('.apk') || x.href.includes('token='))); if (a) a.click(); }")
                        dl = await di.value
                        await dl.save_as("work/evozi_dl.apk")
                        print("SAVED via browser download", flush=True)
                        break
                    except Exception as e:
                        print("click dl link no download event:", str(e)[:100], flush=True)
                        break
        except Exception as e:
            print("evozi error:", str(e)[:200], flush=True)
        await browser.close()

asyncio.run(main())
