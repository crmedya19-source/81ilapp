#!/usr/bin/env python3
"""App Store Connect API ile dağıtım sertifikası ve App Store profili üretir, anahtar zincirine kurar."""
import os, sys, json, time, base64, subprocess, tempfile, uuid, urllib.request, urllib.error
import jwt  # PyJWT

KID = os.environ["ASC_KEY_ID"]; ISS = os.environ["ASC_ISSUER_ID"]; P8 = open(os.environ["ASC_KEY_PATH"]).read()
BUNDLE = os.environ["BUNDLE_ID"]; PNAME = os.environ.get("PROFILE_NAME_IN","BilgiSavasi AppStore CI")
API = "https://api.appstoreconnect.apple.com"

def token():
    return jwt.encode({"iss": ISS, "exp": int(time.time()) + 900, "aud": "appstoreconnect-v1"}, P8, algorithm="ES256", headers={"kid": KID, "typ": "JWT"})

def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            t = r.read().decode(); return json.loads(t) if t else {}
    except urllib.error.HTTPError as e:
        print("API HATASI", method, path, e.code, e.read().decode()[:800]); raise

def sh(*a, **k): return subprocess.run(a, check=True, **k)

# 1) bundle id
b = call("GET", "/v1/bundleIds?filter[identifier]=" + BUNDLE + "&limit=10")["data"]
b = [x for x in b if x["attributes"]["identifier"] == BUNDLE]
if not b:
    print("Bundle ID yok, oluşturuluyor:", BUNDLE)
    nb = call("POST", "/v1/bundleIds", {"data": {"type": "bundleIds", "attributes": {"identifier": BUNDLE, "name": os.environ.get("BUNDLE_NAME", BUNDLE), "platform": "IOS"}}})["data"]
    bundle_id = nb["id"]
else:
    bundle_id = b[0]["id"]
print("bundle", bundle_id)

# 2) eski dağıtım sertifikalarını ve aynı adlı profilleri temizle (bu hesapta sadece bu akış kullanıyor)
for c in call("GET", "/v1/certificates?filter[certificateType]=IOS_DISTRIBUTION&limit=50")["data"]:
    print("eski sertifika siliniyor", c["id"]); call("DELETE", "/v1/certificates/" + c["id"])
for p in call("GET", "/v1/profiles?limit=200")["data"]:
    if p["attributes"]["name"] == PNAME:
        print("eski profil siliniyor", p["id"]); call("DELETE", "/v1/profiles/" + p["id"])

# 3) anahtar + CSR + sertifika
d = tempfile.mkdtemp(); key = d + "/dist.key"; csr = d + "/dist.csr"
sh("openssl", "genrsa", "-out", key, "2048")
sh("openssl", "req", "-new", "-key", key, "-out", csr, "-subj", "/CN=BilgiSavasi Distribution/O=CRM Medya/C=TR")
cert = call("POST", "/v1/certificates", {"data": {"type": "certificates", "attributes": {"certificateType": "IOS_DISTRIBUTION", "csrContent": open(csr).read()}}})["data"]
cid = cert["id"]; der = base64.b64decode(cert["attributes"]["certificateContent"]); open(d + "/dist.cer", "wb").write(der)
sh("openssl", "x509", "-inform", "der", "-in", d + "/dist.cer", "-out", d + "/dist.pem")
pw = uuid.uuid4().hex
try:
    sh("/usr/bin/openssl", "pkcs12", "-export", "-inkey", key, "-in", d + "/dist.pem", "-out", d + "/dist.p12", "-passout", "pass:" + pw)
except Exception:
    sh("openssl", "pkcs12", "-export", "-legacy", "-inkey", key, "-in", d + "/dist.pem", "-out", d + "/dist.p12", "-passout", "pass:" + pw)

# 4) anahtar zinciri
kc = os.path.expanduser("~/Library/Keychains/ci.keychain-db"); kpw = uuid.uuid4().hex
sh("security", "create-keychain", "-p", kpw, kc)
sh("security", "set-keychain-settings", "-lut", "21600", kc)
sh("security", "unlock-keychain", "-p", kpw, kc)
sh("security", "import", d + "/dist.p12", "-k", kc, "-P", pw, "-T", "/usr/bin/codesign", "-T", "/usr/bin/security")
sh("security", "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:", "-s", "-k", kpw, kc)
cur = subprocess.run(["security", "list-keychains", "-d", "user"], capture_output=True, text=True).stdout.replace('"', "").split()
sh("security", "list-keychains", "-d", "user", "-s", kc, *cur)
idn = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning", kc], capture_output=True, text=True).stdout
print(idn)

# 5) profil
prof = call("POST", "/v1/profiles", {"data": {"type": "profiles", "attributes": {"name": PNAME, "profileType": "IOS_APP_STORE"},
    "relationships": {"bundleId": {"data": {"type": "bundleIds", "id": bundle_id}}, "certificates": {"data": [{"type": "certificates", "id": cid}]}}}})["data"]
raw = base64.b64decode(prof["attributes"]["profileContent"]); puuid = prof["attributes"]["uuid"]
pd = os.path.expanduser("~/Library/MobileDevice/Provisioning Profiles"); os.makedirs(pd, exist_ok=True)
open(pd + "/" + puuid + ".mobileprovision", "wb").write(raw)
print("profil", PNAME, puuid)
out = os.environ.get("GITHUB_ENV")
if out:
    with open(out, "a") as f: f.write("PROFILE_NAME=%s\nPROFILE_UUID=%s\n" % (PNAME, puuid))
