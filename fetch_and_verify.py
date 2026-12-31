#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re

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
    sz = os.path.getsize(dest) if os.path.exists(dest) else -1
    ok = (r.returncode == 0 and sz > 10000)
    log("curl_dl", url, "-> ok=", ok, "size=", sz)
    return ok

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()

android_home = os.environ.get("ANDROID_HOME", "/usr/local/lib/android/sdk")
aapt_list = sorted(glob.glob(android_home + "/build-tools/*/aapt"))
apksigner_list = sorted(glob.glob(android_home + "/build-tools/*/apksigner"))
AAPT = aapt_list[-1] if aapt_list else shutil.which("aapt")
APKSIGNER = apksigner_list[-1] if apksigner_list else shutil.which("apksigner")
log("AAPT=", AAPT, "APKSIGNER=", APKSIGNER)

def is_apk(p):
    try:
        return zipfile.is_zipfile(p) and "AndroidManifest.xml" in zipfile.ZipFile(p).namelist()
    except Exception:
        return False

def check_apk(p):
    if not is_apk(p):
        log("非独立APK(或XAPK容器):", p)
        return None
    h = sha256_file(p)
    info = {"path": p, "size": os.path.getsize(p), "sha256": h}
    if h == APKPURE_101_SHA256:
        info["exact_match_apkpure_sha256"] = True
    if AAPT:
        r = run([AAPT, "dump", "badging", p])
        m = re.search(r"package: name=\x27([^\x27]+)\x27 versionCode=\x27([^\x27]+)\x27 versionName=\x27([^\x27]+)\x27", r.stdout)
        info["pkg"] = m.group(1) if m else None
        info["versionCode"] = int(m.group(2)) if m and m.group(2).isdigit() else 0
        info["versionName"] = m.group(3) if m else "unknown"
        m_sdk = re.search(r"sdkVersion:\x27([^\x27]+)\x27", r.stdout)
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
def save_and_exit():
    if not found:
        return False
    found.sort(key=lambda x: (x.get("versionCode", 0), 1 if x.get("exact_match_apkpure_sha256") else 0), reverse=True)
    best = found[0]
    dst = "out/Hermes-Agent-" + str(best["versionName"]) + "-" + str(best["versionCode"]) + "-official.apk"
    shutil.copy2(best["path"], dst)
    with open("out/report.json", "w") as f:
        json.dump({"selected": dst, "verified_apks": found}, f, indent=2, ensure_ascii=False)
    log("SUCCESS ->", dst)
    return True

# ---- 1) apkeep Google Play ----
log("=== Stage 1: apkeep ===")
if curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu", "work/apkeep", timeout=40):
    os.chmod("work/apkeep", 0o755)
    r = run(["./work/apkeep", "-a", PKG, "work/gp1"], timeout=150)
    log("apkeep stdout:", r.stdout[-1500:])
    log("apkeep stderr:", r.stderr[-1500:])
    for p in glob.glob("work/gp1/**/*.apk", recursive=True):
        info = check_apk(p)
        if info:
            sibs = [x for x in glob.glob(os.path.dirname(p) + "/*.apk") if os.path.abspath(x) != os.path.abspath(p)]
            if not sibs:
                found.append(info)
                log("apkeep 产出独立单 APK!")
                break
            else:
                log("apkeep 产出包含多个 split apk: 同目录其它=", [os.path.basename(x) for x in sibs])
    if save_and_exit():
        sys.exit(0)

# ---- 2) APKPure ----
log("=== Stage 2: APKPure ===")
for tag, u in [("apk", "https://d.apkpure.com/b/APK/" + PKG + "?version=latest"), ("xapk", "https://d.apkpure.com/b/XAPK/" + PKG + "?version=latest")]:
    p = "work/pure_" + tag + ".bin"
    if curl_dl(u, p, extra=["-e", "https://apkpure.com/"]):
        info = check_apk(p)
        if info:
            found.append(info)
            if save_and_exit():
                sys.exit(0)
        if zipfile.is_zipfile(p):
            exdir = "work/pure_ex_" + tag
            os.makedirs(exdir, exist_ok=True)
            with zipfile.ZipFile(p) as z:
                z.extractall(exdir)
            all_apks = glob.glob(exdir + "/**/*.apk", recursive=True)
            log("APKPure 容器内 apk 总数:", len(all_apks), [os.path.basename(x) for x in all_apks])
            if len(all_apks) == 1:
                info = check_apk(all_apks[0])
                if info:
                    found.append(info)
                    if save_and_exit():
                        sys.exit(0)

# ---- 3) evozi 真实浏览器 ----
log("=== Stage 3: evozi browser ===")
run(["pip", "install", "-q", "--break-system-packages", "playwright"], timeout=120)
r = run(["python3", "evozi_pw.py"], timeout=180)
log("evozi_pw rc=", r.returncode)
if os.path.exists("work/evozi_dl.apk"):
    info = check_apk("work/evozi_dl.apk")
    if info:
        found.append(info)
        if save_and_exit():
            sys.exit(0)
# evozi 只拿到链接的话，curl 拉
evh = "work/evozi_hrefs.txt"
if os.path.exists(evh):
    for i, u in enumerate(open(evh).read().splitlines()[:6]):
        u = u.strip()
        if u.startswith("http"):
            p = "work/evozi_href_" + str(i) + ".apk"
            if curl_dl(u, p, extra=["-e", "https://apps.evozi.com/apk-downloader/"], timeout=120):
                info = check_apk(p)
                if info:
                    found.append(info)
                    if save_and_exit():
                        sys.exit(0)

# ---- 4) APKCombo 页面解析 ----
log("=== Stage 4: APKCombo ===")
for u in ["https://apkcombo.com/search/" + PKG, "https://apkcombo.com/search/hermes-agent"]:
    r = run(["curl", "-sL", "--max-time", "25", "-A", UA, u])
    links = re.findall(r"href=\"([^\"]+)\"", r.stdout)
    detail = None
    for x in links:
        if "apkcombo.com" in x and PKG in x and "download" not in x:
            detail = x; break
        if x.startswith("/") and PKG in x and "download" not in x:
            detail = "https://apkcombo.com" + x; break
    log("apkcombo 详情页:", detail)
    if detail:
        if not detail.endswith("/"): detail += "/"
        dl_page = detail + "download/"
        r2 = run(["curl", "-sL", "--max-time", "25", "-A", UA, dl_page])
        links2 = re.findall(r"href=\"([^\"]+)\"", r2.stdout)
        dls = [x for x in links2 if ".apk" in x or "r2?" in x or "apkcombo.com/r" in x]
        log("下载页提取链接:", dls[:10])
        for i, du in enumerate(dls[:4]):
            p = "work/combo_" + str(i) + ".apk"
            if curl_dl(du, p, extra=["-e", dl_page], timeout=120):
                info = check_apk(p)
                if info:
                    found.append(info)
                    if save_and_exit():
                        sys.exit(0)

# ---- 兜底 split 打包 ----
log("=== 无独立纯 APK，检查 split 兜底 ===")
gp_all = glob.glob("work/gp1/**/*.apk", recursive=True)
if not gp_all:
    for exdir in glob.glob("work/pure_ex_*"):
        gp_all.extend(glob.glob(exdir + "/**/*.apk", recursive=True))
if gp_all:
    zp = "out/Hermes-need-SAI-or-adb.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for a in gp_all:
            z.write(a, os.path.basename(a))
    with open("out/report.json", "w") as f:
        json.dump({"mode": "split_apks_need_installer", "count": len(gp_all), "files": [os.path.basename(a) for a in gp_all]}, f, indent=2, ensure_ascii=False)
    log("已输出 split zip，内含:", [os.path.basename(a) for a in gp_all])
    sys.exit(0)

with open("out/report.json", "w") as f:
    json.dump({"error": "No package obtained from all channels"}, f, indent=2)
log("FAIL_ALL")
sys.exit(1)
