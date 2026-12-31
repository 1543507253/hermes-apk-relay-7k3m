#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re

PKG = "ai.nousresearch.hermes.mobile"
CERT_SHA1 = "7662f7d32a88c4a73698d170321d64c842ec56b4"
APKPURE_101_SHA256 = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

for d in ["work", "work/gp_play", "work/gp_pure", "out"]:
    os.makedirs(d, exist_ok=True)

def log(*a):
    print(*a, flush=True)

def run(cmd, timeout=120, env=None):
    log("EXEC:", " ".join(str(x) for x in cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        if r.stdout:
            log("STDOUT:", r.stdout[-4000:])
        if r.stderr:
            log("STDERR:", r.stderr[-2000:])
        return r
    except Exception as e:
        log("run exception:", str(e)[:200])
        class R: pass
        rr = R(); rr.returncode = -99; rr.stdout = ""; rr.stderr = str(e)
        return rr

def curl_dl(url, dest, extra=None, timeout=90):
    cmd = ["curl", "-sSL", "--connect-timeout", "12", "--max-time", str(timeout), "--retry", "0", "-A", UA]
    if extra:
        cmd += extra
    cmd += ["-w", "%{http_code}", "-o", dest, url]
    r = run(cmd, timeout + 15)
    sz = os.path.getsize(dest) if os.path.exists(dest) else -1
    code = (r.stdout or "").strip()[-3:]
    ok = (code.startswith("2") and sz > 10000)
    log("DL_RESULT", url, "http=", code, "ok=", ok, "size=", sz)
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

def is_apk(p):
    try:
        return zipfile.is_zipfile(p) and "AndroidManifest.xml" in zipfile.ZipFile(p).namelist()
    except Exception:
        return False

found = []
split_sets = []

def check_apk(p):
    if not is_apk(p):
        return None
    h = sha256_file(p)
    info = {"path": p, "size": os.path.getsize(p), "sha256": h}
    if h == APKPURE_101_SHA256:
        info["exact_match_apkpure_sha256"] = True
    if AAPT:
        r = subprocess.run([AAPT, "dump", "badging", p], capture_output=True, text=True)
        m = re.search(r"package: name=\x27([^\x27]+)\x27 versionCode=\x27([^\x27]+)\x27 versionName=\x27([^\x27]+)\x27", r.stdout)
        info["pkg"] = m.group(1) if m else None
        info["versionCode"] = int(m.group(2)) if m and m.group(2).isdigit() else 0
        info["versionName"] = m.group(3) if m else "unknown"
        m_sdk = re.search(r"sdkVersion:\x27([^\x27]+)\x27", r.stdout)
        info["min_sdk"] = m_sdk.group(1) if m_sdk else None
    else:
        info["pkg"] = None
    if APKSIGNER:
        r = subprocess.run([APKSIGNER, "verify", "--print-certs", p], capture_output=True, text=True)
        info["apksigner_rc"] = r.returncode
        mc = re.search(r"certificate SHA-1 digest:\s*([0-9a-fA-F:]+)", r.stdout)
        cert1 = mc.group(1).replace(":", "").lower() if mc else None
        info["cert_sha1"] = cert1
        info["cert_match"] = (cert1 == CERT_SHA1)
    else:
        info["cert_match"] = False
        info["apksigner_rc"] = -1
    log("APK_CHECK", p, "pkg=", info.get("pkg"), "ver=", info.get("versionName"), info.get("versionCode"), "cert_ok=", info.get("cert_match"), "sha256=", h[:16])
    if info.get("pkg") == PKG and info.get("cert_match") and info.get("apksigner_rc") == 0:
        return info
    return None

def scan_dir_for_packages(rootdir, tag):
    all_apks = sorted(glob.glob(rootdir + "/**/*.apk", recursive=True), key=os.path.getmtime)
    log("SCAN_DIR", tag, "apk_count=", len(all_apks), [os.path.basename(x) for x in all_apks])
    i = 0
    groups = []
    while i < len(all_apks):
        t0 = os.path.getmtime(all_apks[i])
        grp = [all_apks[i]]
        j = i + 1
        while j < len(all_apks) and os.path.getmtime(all_apks[j]) - t0 < 120:
            grp = [g for g in grp if os.path.basename(g) != os.path.basename(all_apks[j])]
            grp.append(all_apks[j])
            j += 1
        groups.append(grp)
        i = j
    for grp in groups:
        valid = [x for x in grp if check_apk(x) is not None]
        if not valid:
            continue
        names = [os.path.basename(x) for x in valid]
        if len(valid) == 1 and ("split_config" not in names[0].lower()):
            found.append(check_apk(valid[0]))
        else:
            split_sets.append((tag, grp))
            non_split = [x for x in valid if "split_" not in os.path.basename(x).lower()]
            if len(non_split) == 1 and non_split[0] not in [found[k]["path"] for k in range(len(found))]:
                found.append(check_apk(non_split[0]))

def save_and_exit():
    if not found:
        return False
    found.sort(key=lambda x: (1 if x.get("exact_match_apkpure_sha256") else 0, x.get("versionCode", 0)), reverse=True)
    best = found[0]
    dst = "out/Hermes-Agent-" + str(best["versionName"]) + "-" + str(best["versionCode"]) + "-official.apk"
    shutil.copy2(best["path"], dst)
    with open("out/report.json", "w") as f:
        json.dump({"mode": "standalone_apk", "selected": dst, "verified_apks": found}, f, indent=2, ensure_ascii=False)
    log("SUCCESS_STANDALONE ->", dst)
    return True

# ---- 0) download apkeep ----
log("=== Stage 0: download apkeep ===")
curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu", "work/apkeep", timeout=60)
if os.path.exists("work/apkeep"):
    os.chmod("work/apkeep", 0o755)
    run(["./work/apkeep", "--help"], timeout=20)

# ---- 1) apkeep google-play ----
log("=== Stage 1a: apkeep google-play ===")
run(["./work/apkeep", "-d", "google-play", "-a", PKG, "work/gp_play/"], timeout=180)
scan_dir_for_packages("work/gp_play", "gp_play")
if save_and_exit():
    sys.exit(0)

# ---- 2) apkeep apkpure ----
log("=== Stage 1b: apkeep apkpure ===")
run(["./work/apkeep", "-d", "apkpure", "-a", PKG, "work/gp_pure/"], timeout=180)
scan_dir_for_packages("work/gp_pure", "gp_pure")
if save_and_exit():
    sys.exit(0)

# ---- 3) browser ----
log("=== Stage 2: browser_pw.py ===")
run(["pip", "install", "-q", "--break-system-packages", "playwright"], timeout=120)
run(["python3", "-u", "browser_pw.py"], timeout=300)

for p in sorted(glob.glob("work/browser_dl/**/*", recursive=True)):
    if not os.path.isfile(p):
        continue
    log("BROWSER_FILE:", p, os.path.getsize(p))
    info = check_apk(p)
    if info:
        sibs = [x for x in glob.glob(os.path.dirname(p) + "/*.apk") if os.path.abspath(x) != os.path.abspath(p)]
        if not sibs or ("split_" not in os.path.basename(p).lower()):
            found.append(info)
            if save_and_exit():
                sys.exit(0)
    if zipfile.is_zipfile(p) and not is_apk(p):
        exdir = p + "_ex"
        os.makedirs(exdir, exist_ok=True)
        with zipfile.ZipFile(p) as z:
            z.extractall(exdir)
        ex_apks = glob.glob(exdir + "/**/*.apk", recursive=True)
        log("BROWSER_XAPK files:", [os.path.basename(x) for x in ex_apks])
        valid_ex = [x for x in ex_apks if check_apk(x)]
        if len(valid_ex) == 1:
            info = check_apk(valid_ex[0])
            if info:
                found.append(info)
                if save_and_exit():
                    sys.exit(0)
        if ex_apks:
            split_sets.append(("browser_xapk", ex_apks))
if save_and_exit():
    sys.exit(0)

cf = "work/browser_urls.txt"
if os.path.exists(cf):
    for i, u in enumerate(dict.fromkeys(open(cf).read().splitlines())):
        u = u.strip()
        if not u.startswith("http"):
            continue
        if i >= 12:
            break
        dest = "work/curl_extra_" + str(i) + ".bin"
        if curl_dl(u, dest, extra=["-e", "https://apps.evozi.com/"], timeout=120):
            info = check_apk(dest)
            if info:
                found.append(info)
                if save_and_exit():
                    sys.exit(0)

# ---- 4) split fallback ----
log("=== Stage 3: split fallback ===")
best_grp = None
if split_sets:
    best_grp = split_sets[-1][1]
if not best_grp:
    allp = glob.glob("work/gp_play/**/*.apk", recursive=True)
    if allp:
        best_grp = allp
if best_grp:
    zp = "out/Hermes-Agent-split-bundle.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for a in best_grp:
            z.write(a, os.path.basename(a))
    with open("out/report.json", "w") as f:
        json.dump({"mode": "split_apks_zip", "files": [os.path.basename(a) for a in best_grp], "note": "Install via SAI or adb install-multiple"}, f, indent=2, ensure_ascii=False)
    log("OUTPUT_SPLIT_ZIP ->", zp, "count=", len(best_grp))
    sys.exit(0)

with open("out/report.json", "w") as f:
    json.dump({"error": "all channels exhausted"}, f, indent=2)
log("ALL_CHANNELS_FAILED")
sys.exit(1)
