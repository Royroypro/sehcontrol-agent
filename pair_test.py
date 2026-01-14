import hashlib
import hmac
import json
import os
import requests

BASE_URL = os.environ.get("SEH_BASE_URL", "https://sehcontrol.sehuacho.com/api/v2")
SECRET   = os.environ.get("SEH_AGENT_SECRET", "")  # el mismo secret que está en config('sehcontrol.agent_secret')

if not SECRET:
    raise SystemExit("Falta SEH_AGENT_SECRET en el entorno")

url = f"{BASE_URL}/client/pair"

payload = {
    "pair_code": "PAIR-6HI0TG",
    "device_uid": "TEST-UID-123",
}

# IMPORTANTE: body RAW
raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

# Laravel: hash_hmac('sha256', $raw, $secret) => HEX
sign_hex = hmac.new(SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()

headers = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "X-SEH-SIGN": sign_hex,
}

r = requests.post(url, data=raw, headers=headers, timeout=20)
print("STATUS:", r.status_code)
print("BODY:", r.text)
