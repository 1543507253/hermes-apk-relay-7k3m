#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re, time

PKG = "ai.nousresearch.hermes.mobile"
CERT_SHA1 = "7662f7d32a88c4a73698d170321d64c842ec56b4"
APKPURE_101_SHA256 = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

os.makedirs("work", exist_ok=True)
os.makedirs("out", exist_ok=True)

def log(*a):
    print(*a, flush=True)

def run(cmd, timeout=120):
    log("+", " ".join(str(x) for x in cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            log("  rc=", r.returncode, "stderr=", r.stderr[-400:])
        return r
    except Exception as e:
        log("run exception:", str(e)[:200])
        class R: pass
        rr = R(); rr.returncode = -99; rr.stdout = ""; rr.stderr = str(e)
        return rr

def curl_dl(url, dest, extra=None, timeout=90):
    cmd = ["curl", "-fL", "--connect-timeout", "12", "--max-time", str(timeout), "--retry", "0", "-A", UA]
    if extra:
        cmd += extra
    cmd += ["-o", dest, url]
    r = run(cmd, timeout + 15)
    ok = r.returncode == 0 and os.path.exists(dest) and os.path.getsize(dest) > 10000
    log(f"curl_dl {url} -> ok={ok} size={(os.path.getsize(dest) if os.path.exists(dest) else -1)}")
    return ok

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()

android_home = os.environ.get("ANDROID_HOME", "/usr/local/lib/android/sdk")
aapt_list = sorted(glob.glob(f"{android_home}/build-tools/*/aapt"))
apksigner_list = sorted(glob.glob(f"{android_home}/build-tools/*/apksigner"))
AAPT = aapt_list[-1] if aapt_list else shutil.which("aapt")
APKSIGNER = apksigner_list[-1] if apksigner_list else shutil.which("apksigner")
log(f"AAPT={AAPT}, APKSIGNER={APKSIGNER}")

def is_apk(p):
    try:
        return zipfile.is_zipfile(p) and "AndroidManifest.xml" in zipfile.ZipFile(p).namelist()
    except Exception:
        return False

def check_apk(p):
    if not is_apk(p):
        return None
    h = sha256_file(p)
    info = {"path": p, "size": os.path.getsize(p), "sha256": h}
    if h == APKPURE_101_SHA256:
        info["exact_match_apkpure_sha256"] = True
    if AAPT:
        r = run([AAPT, "dump", "badging", p])
        m = re.search(r"package: name='([^']+)' versionCode='([^']+)' versionName='([^']+)'", r.stdout)
        info["pkg"] = m.group(1) if m else None
        info["versionCode"] = int(m.group(2)) if m and m.group(2).isdigit() else 0
        info["versionName"] = m.group(3) if m else "unknown"
        m_sdk = re.search(r"sdkVersion:'([^']+)'", r.stdout)
        info["min_sdk"] = m_sdk.group(1) if m_sdk else None
        info["native_codes"] = re.findall(r"native-code: (.*)", r.stdout)
    if APKSIGNER:
        r = run([APKSIGNER, "verify", "--print-certs", p])
        info["apksigner_rc"] = r.returncode
        mc = re.search(r"certificate SHA-1 digest:\s*([0-9a-fA-F:]+)", r.stdout)
        cert1 = mc.group(1).replace(":", "").lower() if mc else None
        info["cert_sha1"] = cert1
        info["cert_match"] = (cert1 == CERT_SHA1)
    else:
        info["cert_match"] = False
        info["apksigner_rc"] = -1
    log("CHECK:", json.dumps(info, ensure_ascii=False))
    if info.get("pkg") == PKG and info.get("cert_match") and info.get("apksigner_rc") == 0:
        return info
    return None

found = []
def scan_dir_for_standalone(d):
    # 先找独立纯 APK；再处理容器
    for p in glob.glob(d + "/**/*", recursive=True):
        if os.path.isfile(p) and not p.endswith(".py"):
            if is_apk(p):
                info = check_apk(p)
                if info:
                    found.append(info)
            elif zipfile.is_zipfile(p):
                ex = p + "_ex"
                os.makedirs(ex, exist_ok=True)
                try:
                    with zipfile.ZipFile(p) as z:
                        apks = [n for n in z.namelist() if n.endswith(".apk")]
                        if len(apks) == 1:
                            z.extract(apks[0], ex)
                            fp = glob.glob(ex + "/**/*.apk", recursive=True)[0]
                            info = check_apk(fp)
                            if info:
                                found.append(info)
                except Exception as e:
                    log("container check err:", e)

def finalize_and_save():
    result = {"verified_apks": found}
    if found:
        found.sort(key=lambda x: (x.get("versionCode", 0), 1 if x.get("exact_match_apkpure_sha256") else 0), reverse=True)
        best = found[0]
        dst = f"out/Hermes-Agent-{best['versionName']}-{best['versionCode']}-official.apk"
        shutil.copy2(best["path"], dst)
        result["selected"] = dst
        with open("out/report.json", "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        log("SUCCESS ->", dst)
        sys.exit(0)

# ---- 通道 1: apkeep (Google Play 官方接口) ----
log("=== Stage 1: apkeep Google Play ===")
if curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu", "work/apkeep", timeout=30) or curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-musl", "work/apkeep", timeout=30):
    os.chmod("work/apkeep", 0o755)
    r = run(["./work/apkeep", "-a", PKG, "work/gp1"], timeout=150)
    log("apkeep out:", r.stdout[-1500:], r.stderr[-1500:])
    # 检查 gp_dl 目录里的 apk 数量，若是单个则 scan_dir 会收
    scan_dir_for_standalone("work/gp1")
    if found:
        finalize_and_save()

# ---- 通道 2: APKPure 直链与下载页 ----
log("=== Stage 2: APKPure ===")
for tag, u in [("apk", f"https://d.apkpure.com/b/APK/{PKG}?version=latest"), ("xapk", f"https://d.apkpure.com/b/XAPK/{PKG}?version=latest")]:
    if curl_dl(u, f"work/pure_{tag}.bin", extra=["-e", "https://apkpure.com/"]):
        p = f"work/pure_{tag}.bin"
        if is_apk(p):
            info = check_apk(p)
            if info: found.append(info)
        elif zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                apks = [n for n in z.namelist() if n.endswith(".apk")]
                log(f"APKPure 容器内包含 {len(apks)} 个 apk")
                os.makedirs("work/pure_ex", exist_ok=True)
                z.extractall("work/pure_ex")
            # 检查目录里是否恰好只有 1 个独立可装 apk（不含 split_config）
            all_ex = glob.glob("work/pure_ex/**/*.apk", recursive=True)
            bases = [x for x in all_ex if "split" not in os.path.basename(x).lower() and "config" not in os.path.basename(x).lower()]
            for b in bases:
                info = check_apk(b)
                if info:
                    info["from_container"] = p
                    info["container_total_apks"] = len(all_ex)
                    log("容器内单包提示（若有 split 需一并装）: container_total=", len(all_ex))
                    # 只有容器里总共 1 个 apk 时才收为纯 APK
                    if len(all_ex) == 1:
                        found.append(info)
if found:
    finalize_and_save()

# 抓 APKPure 下载页 HTML 找直链
for slug in ["hermes-agent", "hermes-agent-by-nous-research"]:
    r = run(["curl", "-sL", "--max-time", "25", "-A", UA, f"https://apkpure.com/{slug}/{PKG}/download"])
    urls = list(dict.fromkeys(x.replace("&amp;", "&") for x in re.findall(r'https://(?:d\.apkpure\.com|data\.winudf\.com)/[^\s"\'<>\\]+', r.stdout)))
    log(f"APKPure 页面({slug}) HTML 长度 {len(r.stdout)}, 提取链接:", urls[:6])
    for i, u in enumerate(urls[:3]):
        p = f"work/pure_html_{i}.bin"
        if curl_dl(u, p, extra=["-e", f"https://apkpure.com/{slug}/{PKG}/download"]):
            if is_apk(p):
                info = check_apk(p)
                if info:
                    found.append(info)
    if found:
        finalize_and_save()

# ---- 通道 3: evozi 纯接口 ----
log("=== Stage 3: evozi HTTP API ===")
try:
    r = run(["curl", "-sL", "--max-time", "25", "-A", UA, "-c", "work/evozi.cookie", "https://apps.evozi.com/apk-downloader/?id=" + PKG])
    html = r.stdout
    log("evozi 首页 HTML 长度:", len(html))
    # 找 JS 中的 token 字典
    m_blk = re.search(r"(\$\('#forceRefetch'\)[^\n]+)", html)
    log("evozi forceRefetch 行:", m_blk.group(1)[:300] if m_blk else "(未匹配到)")
    # 通用匹配 evozi JS 里的 data 对象 { t: '...', ... }
    # 参考 get_evozi_token 逻辑做宽松匹配
    m_obj = re.findall(r"(?:var\s+)?data\s*=\s*(\{[^\n]{10,300}\})", html)
    log("evozi data 对象候选:", m_obj[:5])
    import urllib.request, urllib.parse, http.cookiejar
    cj = http.cookiejar.MozillaCookieJar("work/evozi.cookie")
    try: cj.load(ignore_discard=True, ignore_expires=True)
    except Exception: pass
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", UA), ("Referer", "https://apps.evozi.com/apk-downloader/?id=" + PKG)]
    # 直接解析 forceRefetch 那行的键值
    data_dict = {}
    id_key = None
    if m_blk:
        line = m_blk.group(1)
        parts = line.split(":")
        if len(parts) >= 3:
            try:
                seg0 = parts[0]
                k0 = seg0[seg0.rfind("{")+1:].strip()
                v0 = parts[1].split(",")[0].strip()
                k1 = parts[1].split(",")[1].strip()
                k2 = parts[2].split(",")[1].strip()
                k3 = parts[3].split(",")[0].strip() if len(parts) > 3 else "t"
                mt = re.findall(r"["' ]" + re.escape(k3) + r"[' ]?\s*=\s*'([^']+)'", html)
                if not mt:
                    mt = re.findall(r"\b" + re.escape(k3) + r"\s*=\s*'([^']+)'", html)
                if mt:
                    data_dict = {k0: v0, k1: PKG, k2: mt[0]}
                    log("evozi 构造 data 成功（键名已隐藏，仅数量）:", len(data_dict))
            except Exception as e:
                log("evozi token 解析异常:", e)
    if data_dict:
        body = urllib.parse.urlencode(data_dict).encode()
        req = urllib.request.Request("https://api-apk.evozi.com/download", data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://apps.evozi.com"})
        resp = opener.open(req, timeout=30).read().decode("utf-8", "ignore")
        log("evozi API 响应:", resp[:600])
        j = json.loads(resp)
        if j.get("url"):
            dl_url = "https:" + j["url"].replace("\\", "") if not j["url"].startswith("http") else j["url"]
            if curl_dl(dl_url, "work/evozi_http.apk", extra=["-b", "work/evozi.cookie"], timeout=120):
                info = check_apk("work/evozi_http.apk")
                if info: found.append(info)
except Exception as e:
    log("evozi HTTP 异常:", e)
if found:
    finalize_and_save()

# ---- 通道 4: evozi 真实浏览器（Playwright + 系统 Chrome）----
log("=== Stage 4: evozi Playwright Chromium ===")
run(["pip", "install", "-q", "playwright"], timeout=90)
pw_script = r'''
import asyncio, os
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"])
        ctx = await browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        page = await ctx.new_page()
        try:
            await page.goto("https://apps.evozi.com/apk-downloader/?id=ai.nousresearch.hermes.mobile", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(5000)
            print("evozi title:", await page.title(), flush=True)
            # 打印按钮文字辅助定位
            btns = await page.locator("button, a.btn, input[type=button], input[type=submit]").all_inner_texts()
            print("evozi 按钮:", btns[:20], flush=True)
            # 尝试点击生成/下载按钮
            for sel in ["#dl_link", "button:has-text('Generate')", "button:has-text('Download')", "button:has-text('APK')", "button[type=submit]"]:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    try:
                        await loc.click(timeout=5000)
                        print("已点击:", sel, flush=True)
                        break
                    except Exception as e:
                        print("点击失败:", sel, str(e)[:80], flush=True)
            # 等待下载链接出现
            for _ in range(30):
                await page.wait_for_timeout(3000)
                hrefs = await page.locator("a").evaluate_all("els => els.map(e => e.href).filter(h => h.includes('.apk') || h.includes('download') || h.includes('evozi'))")
                good = [h for h in hrefs if h.startswith("http") and (".apk" in h or "api-apk.evozi.com" in h or "dl" in h)]
                if good:
                    print("EVOZI_LINKS:", list(dict.fromkeys(good))[:10], flush=True)
                    with open("work/evozi_links.txt", "w") as f:
                        f.write("\n".join(list(dict.fromkeys(good))))
                    break
            # 也尝试监听下载事件点击最终链接
            try:
                async with page.expect_download(timeout=45000) as dl_info:
                    links = page.locator("a:has-text('Download')")
                    if await links.count() > 0:
                        await links.last.click()
                dl = await dl_info.value
                await dl.save_as("work/evozi_pw.apk")
                print("evozi 直接下载完成 work/evozi_pw.apk", flush=True)
            except Exception as e:
                print("evozi expect_download 未触发:", str(e)[:120], flush=True)
        except Exception as e:
            print("evozi pw 异常:", str(e)[:200], flush=True)
        await browser.close()

asyncio.run(main())
'''
with open("work/evozi_pw.py", "w") as f:
    f.write(pw_script)
run(["python3", "work/evozi_pw.py"], timeout=150)
if os.path.exists("work/evozi_pw.apk") and is_apk("work/evozi_pw.apk"):
    info = check_apk("work/evozi_pw.apk")
    if info: found.append(info)
if os.path.exists("work/evozi_links.txt"):
    for i, u in enumerate(open("work/evozi_links.txt").read().splitlines()[:5]):
        u = u.strip()
        if u.startswith("http") and (".apk" in u or "evozi" in u):
            p = f"work/evozi_link_{i}.apk"
            if curl_dl(u, p, timeout=120) and is_apk(p):
                info = check_apk(p)
                if info: found.append(info)
finalize_and_save()

# ---- 通道 5: 检查是否只有 split 包可交付 ----
log("=== 没有拿到单文件纯 APK，检查 split 包 ===")
all_apks = glob.glob("work/gp1/**/*.apk", recursive=True)
if all_apks:
    zp = "out/Hermes-split-apks.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for a in all_apks:
            z.write(a, os.path.basename(a))
    with open("out/report.json", "w") as f:
        json.dump({"mode": "split_zip", "count": len(all_apks), "files": [os.path.basename(a) for a in all_apks]}, f, indent=2)
    log("已打包 split 组:", all_apks)
    sys.exit(0)

with open("out/report.json", "w") as f:
    json.dump({"error": "No verified APK found from all channels"}, f, indent=2)
log("所有通道均未拿到包，见 run_log.txt")
sys.exit(1)
