#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re

PKG = "ai.nousresearch.hermes.mobile"
CERT_SHA1 = "7662f7d32a88c4a73698d170321d64c842ec56b4"
APKPURE_101_SHA256 = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"

os.makedirs("out", exist_ok=True)
for d in ["ap_out_default", "ap_out_arm64"]:
    os.makedirs(d, exist_ok=True)

def log(*a):
    print(*a, flush=True)

def run(cmd, timeout=120):
    log("EXEC:", " ".join(str(x) for x in cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log("rc=", r.returncode, "stdout=", r.stdout[-2000:], "stderr=", r.stderr[-1500:])
    return r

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
        m_split = re.search(r"split:\x27([^\x27]+)\x27", r.stdout)
        info["split_name"] = m_split.group(1) if m_split else None
    else:
        info["pkg"] = None
        info["split_name"] = None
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
    log("APK_CHECK", p, "pkg=", info.get("pkg"), "ver=", info.get("versionName"), info.get("versionCode"),
        "split=", info.get("split_name"), "cert_ok=", info.get("cert_match"), "size=", info.get("size"), "sha256=", h[:16])
    if info.get("pkg") == PKG and info.get("cert_match") and info.get("apksigner_rc") == 0:
        return info
    return None

def snapshot():
    s = {}
    for root, dirs, files in os.walk("."):
        if "/.git" in root or root.startswith("./.git") or "/out" in root or root.startswith("./out"):
            continue
        for f in files:
            p = os.path.join(root, f)
            if p.endswith("apkeep_bin"):
                continue
            try:
                s[os.path.abspath(p)] = os.path.getsize(p)
            except Exception:
                pass
    return s

run(["curl", "-sSL", "--max-time", "45", "-o", "apkeep_bin", "https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu"])
os.chmod("apkeep_bin", 0o755)

before = snapshot()
log("BEFORE_FILE_COUNT=", len(before))

run(["./apkeep_bin", "-a", PKG, "-d", "apk-pure", "-o", "acknowledge_dangers=true", "ap_out_default"], timeout=120)

after1 = snapshot()
new1 = sorted([p for p in after1 if p not in before or after1[p] != before.get(p)], key=lambda p: after1[p])
log("SNAPSHOT_NEW_FILES after default:", json.dumps([(p, after1[p]) for p in new1], ensure_ascii=False))
ls_out = subprocess.run(["find", ".", "-path", "./.git", "-prune", "-o", "-type", "f", "-print"], capture_output=True, text=True).stdout
log("ALL_FILES_IN_WORKSPACE:\n" + ls_out)

verified_singles = []
verified_split_groups = []
container_files = []

def analyze_files(file_list):
    for p in file_list:
        if not os.path.isfile(p):
            continue
        sz = os.path.getsize(p)
        if sz < 50000:
            continue
        with open(p, "rb") as fh:
            head = fh.read(4)
        log("ANALYZE_FILE:", p, "size=", sz, "head=", head)
        info = check_apk(p)
        if info:
            d = os.path.dirname(p)
            siblings = [f for f in os.listdir(d) if os.path.join(d, f) != p and os.path.isfile(os.path.join(d, f))]
            log("   siblings of apk:", siblings[:20])
            if info.get("split_name") is None and info["size"] > 10 * 1024 * 1024:
                verified_singles.append(info)
            else:
                verified_split_groups.append(info)
            continue
        if zipfile.is_zipfile(p):
            exdir = p + "_extracted"
            os.makedirs(exdir, exist_ok=True)
            try:
                with zipfile.ZipFile(p) as z:
                    z.extractall(exdir)
                    inner = [os.path.join(exdir, n) for n in z.namelist() if n.lower().endswith(".apk")]
                log("XAPK_CONTAINER", p, "inner_apks=", [(os.path.basename(x), os.path.getsize(x)) for x in inner])
                container_files.append((p, inner))
            except Exception as e:
                log("zip extract err:", str(e)[:100])

analyze_files(new1)

if verified_singles:
    verified_singles.sort(key=lambda x: (1 if x.get("exact_match_apkpure_sha256") else 0, x.get("versionCode", 0)), reverse=True)
    best = verified_singles[0]
    dst = "out/Hermes-Agent-" + str(best["versionName"]) + "-" + str(best["versionCode"]) + "-official.apk"
    shutil.copy2(best["path"], dst)
    with open("out/report.json", "w") as f:
        json.dump({"mode": "standalone_apk", "selected": dst, "apk_info": best, "all_candidates": verified_singles + verified_split_groups}, f, indent=2, ensure_ascii=False)
    log("DONE_STANDALONE ->", dst)
    sys.exit(0)

for cp, inner in container_files:
    if len(inner) == 1:
        info = check_apk(inner[0])
        if info:
            dst = "out/Hermes-Agent-" + str(info["versionName"]) + "-" + str(info["versionCode"]) + "-official.apk"
            shutil.copy2(info["path"], dst)
            with open("out/report.json", "w") as f:
                json.dump({"mode": "single_apk_extracted_from_container", "container": cp, "selected": dst, "apk_info": info}, f, indent=2, ensure_ascii=False)
            log("DONE_SINGLE_FROM_CONTAINER ->", dst)
            sys.exit(0)

if container_files:
    cp, inner = sorted(container_files, key=lambda t: len(t[1]))[0]
    all_info = [check_apk(x) for x in inner]
    all_info = [x for x in all_info if x]
    xapk_dst = "out/Hermes-Agent-1.0.1-official.xapk"
    if cp.endswith(".xapk") or zipfile.is_zipfile(cp):
        shutil.copy2(cp, xapk_dst)
    zp = "out/Hermes-Agent-1.0.1-splits.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for x in inner:
            z.write(x, os.path.basename(x))
    with open("out/report.json", "w") as f:
        json.dump({"mode": "xapk_or_splits", "xapk_file": xapk_dst if os.path.exists(xapk_dst) else None, "zip_file": zp, "inner_verified": all_info}, f, indent=2, ensure_ascii=False)
    log("DONE_XAPK_OR_SPLITS files_count=", len(inner))
    sys.exit(0)

run(["./apkeep_bin", "-a", PKG, "-d", "apk-pure", "-o", "acknowledge_dangers=true,arch=arm64-v8a", "ap_out_arm64"], timeout=120)
after2 = snapshot()
new2 = sorted([p for p in after2 if p not in after1 or after2[p] != after1.get(p)], key=lambda p: after2[p])
log("SNAPSHOT_NEW_FILES after arm64:", json.dumps([(p, after2[p]) for p in new2], ensure_ascii=False))
analyze_files(new2)
if verified_singles:
    best = verified_singles[0]
    dst = "out/Hermes-Agent-" + str(best["versionName"]) + "-" + str(best["versionCode"]) + "-official.apk"
    shutil.copy2(best["path"], dst)
    with open("out/report.json", "w") as f:
        json.dump({"mode": "standalone_apk_arm64_run", "selected": dst, "apk_info": best}, f, indent=2, ensure_ascii=False)
    sys.exit(0)

with open("out/report.json", "w") as f:
    json.dump({"error": "apkeep reported success but no verified files found"}, f, indent=2)
log("NO_VERIFIED_FILES")
sys.exit(1)
