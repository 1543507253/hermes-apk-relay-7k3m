import os, glob, hashlib, subprocess, zipfile, json, shutil

TARGET_SHA = "9e197e76303449f31f54eeaed6473848e9fafecfc5b9418abbdf655accfa7143"
PKG = "ai.nousresearch.hermes.mobile"
if os.path.exists("out"):
    shutil.rmtree("out")
os.makedirs("out", exist_ok=True)
subprocess.run(["curl", "-sSL", "--max-time", "45", "-o", "apkeep_bin", "https://github.com/EFForg/apkeep/releases/latest/download/apkeep-x86_64-unknown-linux-gnu"])
os.chmod("apkeep_bin", 0o755)

tried = []
for tag, arch in [("universal", "universal"), ("all", "all"), ("multi", "arm64-v8a;armeabi-v7a"), ("v7a", "armeabi-v7a"), ("x86_64", "x86_64")]:
    d = "probe_" + tag
    os.makedirs(d, exist_ok=True)
    r = subprocess.run(["./apkeep_bin", "-a", PKG, "-d", "apk-pure", "-o", f"acknowledge_dangers=true,arch={arch}", d], capture_output=True, text=True, timeout=60)
    print(f"=== arch={arch} rc={r.returncode} stdout={r.stdout[-300:]} stderr={r.stderr[-300:]}", flush=True)
    for root, _, files in os.walk(d):
        for f in files:
            p = os.path.join(root, f)
            sz = os.path.getsize(p)
            sha = hashlib.sha256(open(p, "rb").read()).hexdigest()
            is_apk = zipfile.is_zipfile(p) and "AndroidManifest.xml" in zipfile.ZipFile(p).namelist()
            info = {"tag": tag, "arch": arch, "name": f, "size": sz, "sha256": sha, "is_standalone_apk": is_apk, "exact_sha_match": sha == TARGET_SHA}
            tried.append(info)
            print("FOUND_FILE:", json.dumps(info), flush=True)
            if is_apk and sz > 30*1024*1024 and sha == TARGET_SHA:
                shutil.copy2(p, "out/Hermes-Agent-1.0.1-official.apk")
                with open("out/report.json", "w") as fp:
                    json.dump({"result": "EXACT_TARGET_APK", "sha256": sha, "file_info": info, "tried": tried}, fp, indent=2)
                print("JACKPOT EXACT APK SAVED!", flush=True)
                raise SystemExit(0)

# 若没有精确命中目标 sha，但有版本>=1.0.1 的纯独立 APK，也一并保存供验签
for tag in ["universal", "all", "multi"]:
    for root, _, files in os.walk("probe_" + tag):
        for f in files:
            p = os.path.join(root, f)
            if f.endswith(".apk") and zipfile.is_zipfile(p) and "AndroidManifest.xml" in zipfile.ZipFile(p).namelist():
                shutil.copy2(p, "out/" + f)

with open("out/report.json", "w") as fp:
    json.dump({"result": "NO_EXACT_TARGET", "tried": tried}, fp, indent=2)
print("No exact target sha256 found", flush=True)
