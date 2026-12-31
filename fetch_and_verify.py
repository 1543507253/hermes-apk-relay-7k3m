#!/usr/bin/env python3
import os, sys, glob, json, zipfile, hashlib, subprocess, shutil, re

PKG = "ai.nousresearch.hermes.mobile"
CERT_SHA1 = "7662f7d32a88c4a73698d170321d64c842ec56b4"
APKPURE_101_SHA256 = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"

os.makedirs("work", exist_ok=True)
os.makedirs("out", exist_ok=True)

def run(cmd, timeout=120):
    print("+", " ".join(cmd), flush=True)
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        print("run error:", e, flush=True)
        class R: pass
        r = R(); r.returncode = -99; r.stdout = ""; r.stderr = str(e)
        return r

def curl_dl(url, dest, extra=None, timeout=90):
    cmd = ["curl", "-fL", "--connect-timeout", "15", "--max-time", str(timeout), "--retry", "1",
           "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"]
    if extra:
        cmd += extra
    cmd += ["-o", dest, url]
    r = run(cmd, timeout + 15)
    ok = r.returncode == 0 and os.path.exists(dest) and os.path.getsize(dest) > 0
    sz = os.path.getsize(dest) if os.path.exists(dest) else -1
    print(f"curl {url} -> ok={ok}, size={sz}", flush=True)
    if not ok:
        print("curl stderr tail:", r.stderr[-400:], flush=True)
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
print(f"AAPT={AAPT}, APKSIGNER={APKSIGNER}", flush=True)

# 1) APKPure 直链尝试（APK 与 XAPK 两个入口）
if not curl_dl(f"https://d.apkpure.com/b/APK/{PKG}?version=latest", "work/apkpure_apk.bin"):
    curl_dl(f"https://d.apkpure.com/b/XAPK/{PKG}?version=latest", "work/apkpure_xapk.bin")

# 2) 若直链失败，抓 APKPure 下载页找真实链接
if not os.path.exists("work/apkpure_apk.bin") and not os.path.exists("work/apkpure_xapk.bin"):
    for slug in ["hermes-agent", "hermes-agent-by-nous-research"]:
        try:
            r = run(["curl", "-sL", "--max-time", "30", "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", f"https://apkpure.com/{slug}/{PKG}/download"])
            urls = list(dict.fromkeys(u.replace("&amp;", "&") for u in re.findall(r'https://(?:d\.apkpure\.com|data\.winudf\.com)/[^\s"\'<>\\]+', r.stdout)))
            print(f"{slug} 提取到链接:", urls[:5], flush=True)
            for i, u in enumerate(urls[:4]):
                if "/b/APK/" in u or u.endswith(".apk") or "winudf" in u:
                    if curl_dl(u, f"work/apkpure_page_{i}.bin", extra=["-e", "https://apkpure.com/"]):
                        break
        except Exception as e:
            print("下载页解析异常:", e, flush=True)

# 3) apkeep 直连 Google Play 拉官方包
curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu", "work/apkeep") or curl_dl("https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-musl", "work/apkeep")
if os.path.exists("work/apkeep"):
    os.chmod("work/apkeep", 0o755)
    r = run(["./work/apkeep", "-a", PKG, "work/gp_dl"], timeout=180)
    print("apkeep stdout:", r.stdout[-1500:], flush=True)
    print("apkeep stderr:", r.stderr[-1500:], flush=True)

# 汇总候选
raw_files = []
for pat in ["work/apkpure_apk.bin", "work/apkpure_xapk.bin"] + glob.glob("work/apkpure_page_*.bin") + glob.glob("work/gp_dl/**/*.apk", recursive=True):
    if os.path.exists(pat) and pat not in raw_files:
        raw_files.append(pat)

standalone = []
split_groups = []

def add_group(apks, label):
    valid = []
    for a in apks:
        try:
            if zipfile.is_zipfile(a) and "AndroidManifest.xml" in zipfile.ZipFile(a).namelist():
                valid.append(a)
        except Exception:
            pass
    if len(valid) == 1:
        standalone.append((label, valid[0]))
    elif len(valid) > 1:
        split_groups.append((label, valid))

for f in raw_files:
    if zipfile.is_zipfile(f):
        with zipfile.ZipFile(f) as z:
            names = z.namelist()
            if "AndroidManifest.xml" in names:
                standalone.append(("direct_apk", f))
            else:
                exdir = f + "_x"
                os.makedirs(exdir, exist_ok=True)
                inner = [n for n in names if n.endswith(".apk")]
                for n in inner:
                    z.extract(n, exdir)
                add_group(glob.glob(exdir + "/**/*.apk", recursive=True), "container:" + os.path.basename(f))

for d in set(os.path.dirname(p) for p in glob.glob("work/gp_dl/**/*.apk", recursive=True)):
    add_group(glob.glob(d + "/**/*.apk", recursive=True), "gp_dir:" + d)

print(f"单文件候选 {len(standalone)} 个，多分包组 {len(split_groups)} 个", flush=True)

verified = []
seen = set()
for label, p in standalone:
    if p in seen:
        continue
    seen.add(p)
    h = sha256_file(p)
    info = {"label": label, "path": p, "size": os.path.getsize(p), "sha256": h}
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
        info["apksigner_out"] = r.stdout[:600] + r.stderr[:300]
    else:
        info["cert_match"] = False
        info["apksigner_rc"] = -1
    print("候选结果:", json.dumps(info, ensure_ascii=False), flush=True)
    if info.get("pkg") == PKG and info.get("cert_match") and info.get("apksigner_rc") == 0:
        verified.append(info)

result = {"verified_apks": verified}
if verified:
    verified.sort(key=lambda x: (x.get("versionCode", 0), 1 if x.get("exact_match_apkpure_sha256") else 0), reverse=True)
    best = verified[0]
    dst = f"out/Hermes-Agent-{best['versionName']}-{best['versionCode']}-official.apk"
    shutil.copy2(best["path"], dst)
    result["selected"] = dst
elif split_groups:
    # 优先带 arm64 的组
    label, apks = split_groups[0]
    zp = "out/Hermes-split-apks.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for a in apks:
            z.write(a, os.path.basename(a))
    result["selected_split_zip"] = zp

with open("out/report.json", "w") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print("Selected:", result.get("selected") or result.get("selected_split_zip"), flush=True)

if "selected" not in result and "selected_split_zip" not in result:
    sys.exit(1)
