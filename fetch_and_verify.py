#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re
import urllib.request, urllib.parse, http.cookiejar, ssl

PKG = "ai.nousresearch.hermes.mobile"
CERT_SHA1 = "7662f7d32a88c4a73698d170321d64c842ec56b4"
APKPURE_101_SHA256 = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

for d in ["work", "work/gp_play", "work/gp_pure", "work/gp_pure64", "out"]:
    os.makedirs(d, exist_ok=True)

def log(*a):
    print(*a, flush=True)

def run(cmd, timeout=120):
    log("EXEC:", " ".join(str(x) for x in cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.stdout:
            log("STDOUT:", r.stdout[-3000:])
        if r.stderr:
            log("STDERR:", r.stderr[-2000:])
        return r
    except Exception as e:
        log("run exception:", str(e)[:200])
        class R: pass
        rr = R(); rr.returncode = -99; rr.stdout = ""; rr.stderr = str(e)
        return rr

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
checked_set = set()

def check_apk(p):
    ap = os.path.abspath(p)
    if ap in checked_set and not is_apk(p):
        return None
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
    checked_set.add(ap)
    log("APK_CHECK", os.path.basename(p), "pkg=", info.get("pkg"), "ver=", info.get("versionName"), info.get("versionCode"), "cert_ok=", info.get("cert_match"), "sha256=", h[:16])
    if info.get("pkg") == PKG and info.get("cert_match") and info.get("apksigner_rc") == 0:
        return info
    return None

def collect_from_dir(d, tag):
    all_apks = sorted(glob.glob(d + "/**/*.apk", recursive=True), key=os.path.getmtime)
    log("COLLECT", tag, "total_apks=", len(all_apks), [os.path.basename(x) for x in all_apks])
    bydir = {}
    for a in all_apks:
        bydir.setdefault(os.path.dirname(a), []).append(a)
    for dname, files in bydir.items():
        files.sort(key=os.path.getmtime)
        batches = []
        for f in files:
            if not batches or os.path.getmtime(f) - os.path.getmtime(batches[-1][-1]) > 60:
                batches.append([f])
            else:
                batches[-1] = [g for g in batches[-1] if os.path.basename(g) != os.path.basename(f)]
                batches[-1].append(f)
        for b in batches:
            valid = []
            for x in b:
                info = check_apk(x)
                if info:
                    valid.append((x, info))
            if not valid:
                continue
            non_split = [(x, info) for x, info in valid if "split_" not in os.path.basename(x).lower()]
            if len(valid) == 1 and non_split:
                found.append(non_split[0][1])
            else:
                split_sets.append((tag, [x for x, _ in valid]))

def try_collect_single_file(p, tag):
    info = check_apk(p)
    if info:
        found.append(info)
        log("SINGLE_CANDIDATE_OK:", tag, p)
        return True
    return False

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

log("=== Stage 0: apkeep download ===")
subprocess.run(["curl", "-sSL", "--max-time", "45", "-o", "work/apkeep", "https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu"])
if os.path.exists("work/apkeep"):
    os.chmod("work/apkeep", 0o755)

log("=== Stage 1a: apkeep -d apk-pure (default arch) ===")
run(["./work/apkeep", "-a", PKG, "-d", "apk-pure", "-o", "acknowledge_dangers=true", "work/gp_pure/"], timeout=180)
collect_from_dir("work/gp_pure", "gp_pure_default")
if save_and_exit():
    sys.exit(0)

log("=== Stage 1b: apkeep -d apk-pure (arm64-v8a) ===")
run(["./work/apkeep", "-a", PKG, "-d", "apk-pure", "-o", "acknowledge_dangers=true,arch=arm64-v8a", "work/gp_pure64/"], timeout=180)
collect_from_dir("work/gp_pure64", "gp_pure_arm64")
if save_and_exit():
    sys.exit(0)

run(["./work/apkeep", "-l", "-a", PKG, "-d", "apk-pure"], timeout=30)

log("=== Stage 2: evozi HTTP API ===")
try:
    cj = http.cookiejar.CookieJar()
    ctx_ssl = ssl._create_unverified_context()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj), urllib.request.HTTPSHandler(context=ctx_ssl))
    opener.addheaders = [("User-Agent", UA), ("Accept-Language", "en-US,en;q=0.9")]
    html = opener.open("https://apps.evozi.com/apk-downloader/?id=" + PKG, timeout=30).read().decode("utf-8", "ignore")
    log("evozi page html len=", len(html))
    key_lines = [ln.strip() for ln in html.splitlines() if ("forceRefetch" in ln or "token" in ln.lower()) and len(ln) < 1500]
    log("evozi key js lines:", json.dumps(key_lines[:15], ensure_ascii=False)[:3500])

    posts_tried = []
    for line in html.split("\n"):
        if "$('#forceRefetch').is(':checked')}" in line:
            try:
                parts = line.split(":")
                epoch_key = parts[0].replace(" ", "").split("{")[1]
                epoch = parts[1].replace(" ", "").split(",")[0]
                id_key = parts[1].replace(" ", "").split(",")[1]
                token_key = parts[2].replace(" ", "").split(",")[1]
                token_var = parts[3].replace(" ", "").split(",")[0]
                m = re.findall(re.escape(token_var) + r"\s*=\s*'([^']+)'", html)
                if m:
                    posts_tried.append(("modeA", {epoch_key: epoch, id_key: PKG, token_key: m[0]}))
            except Exception as e:
                log("modeA parse err:", str(e)[:120])

    if not posts_tried:
        m_obj = re.findall(r"data\s*:\s*\{([^}]{5,300})\}", html)
        log("data objects found:", m_obj[:8])
        tok_candidates = re.findall(r"['\"]([0-9a-f]{32,64})['\"]", html)
        log("hex token candidates count:", len(tok_candidates))
        m_ts = re.findall(r"(\w+)\s*:\s*Math\.floor\(Date\.now\(\)\s*/\s*1000\)", html)
        log("m_ts keys:", m_ts[:10])
        idx = html.find("forceRefetch")
        if idx >= 0:
            snippet = html[max(0, idx-1500):idx+500]
            log("forceRefetch snippet:", snippet[-1200:])
            for ts_k in (m_ts or ["t", "time"]):
                for tk in tok_candidates[:3]:
                    for idk in ["id", "app_id", "package"]:
                        for tokk in ["token", "tk", "t"]:
                            if tokk != ts_k and idk != ts_k and tokk != idk:
                                posts_tried.append(("modeB", {ts_k: str(int(__import__("time").time())), idk: PKG, tokk: tk}))

    got_url = None
    for mode_tag, data in posts_tried[:15]:
        try:
            body = urllib.parse.urlencode(data).encode("utf-8")
            req = urllib.request.Request("https://api-apk.evozi.com/download", data=body, method="POST")
            req.add_header("User-Agent", UA)
            req.add_header("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
            req.add_header("Origin", "https://apps.evozi.com")
            req.add_header("Referer", "https://apps.evozi.com/apk-downloader/?id=" + PKG)
            req.add_header("X-Requested-With", "XMLHttpRequest")
            resp = opener.open(req, timeout=25)
            txt = resp.read().decode("utf-8", "ignore")
            log("evozi POST", mode_tag, "status=", resp.status, "resp=", txt[:500])
            j = json.loads(txt)
            if isinstance(j, dict) and j.get("url"):
                u = j["url"].replace("\\", "")
                if u.startswith("//"):
                    u = "https:" + u
                elif not u.startswith("http"):
                    u = "https://api-apk.evozi.com" + u if u.startswith("/") else u
                got_url = u
                log("EVOZI_GOT_URL ->", got_url)
                break
        except Exception as e:
            log("evozi POST err", mode_tag, str(e)[:150])

    if got_url:
        dest = "work/evozi_http_dl.apk"
        run(["curl", "-fL", "--max-time", "120", "-A", UA, "-e", "https://apps.evozi.com/apk-downloader/", "-o", dest, got_url], timeout=130)
        if os.path.exists(dest) and os.path.getsize(dest) > 10000:
            try_collect_single_file(dest, "evozi_http")
            if save_and_exit():
                sys.exit(0)
            if zipfile.is_zipfile(dest):
                exdir = "work/evozi_http_ex"
                os.makedirs(exdir, exist_ok=True)
                with zipfile.ZipFile(dest) as z:
                    z.extractall(exdir)
                collect_from_dir(exdir, "evozi_http_zip")
                if save_and_exit():
                    sys.exit(0)
except Exception as e:
    log("evozi http stage err:", str(e)[:200])

log("=== Stage 3: browser flow 2 ===")
run(["pip", "install", "-q", "--break-system-packages", "playwright"], timeout=120)
run(["python3", "-u", "browser_pw.py"], timeout=240)
for p in sorted(glob.glob("work/browser_dl/**/*", recursive=True)):
    if os.path.isfile(p):
        try_collect_single_file(p, "browser_dl")
        if not is_apk(p) and zipfile.is_zipfile(p):
            exdir = p + "_ex"
            os.makedirs(exdir, exist_ok=True)
            with zipfile.ZipFile(p) as z:
                z.extractall(exdir)
            collect_from_dir(exdir, "browser_ex")
if save_and_exit():
    sys.exit(0)

log("=== Stage 4: split fallback ===")
if split_sets:
    best_grp = split_sets[0][1]
    zp = "out/Hermes-Agent-split-bundle.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for a in best_grp:
            z.write(a, os.path.basename(a))
    with open("out/report.json", "w") as f:
        json.dump({"mode": "split_apks_zip", "source_group": split_sets[0][0], "files": [os.path.basename(a) for a in best_grp]}, f, indent=2, ensure_ascii=False)
    log("OUTPUT_SPLIT_ZIP ->", zp, "files=", [os.path.basename(a) for a in best_grp])
    sys.exit(0)

with open("out/report.json", "w") as f:
    json.dump({"error": "all channels exhausted v4"}, f, indent=2)
log("ALL_CHANNELS_FAILED")
sys.exit(1)
