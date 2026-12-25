"""Qoder CN constants, RSA key, and COSY/body obfuscation."""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from urllib.parse import urlparse

from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

GATEWAY = "https://gateway.qoder.com.cn"
OPENAPI = "https://openapi.qoder.com.cn"
AUTH_BASE_CLI = "https://qoder.cn"
OAUTH_CLIENT_ID = "ecaf4a7a-5e5b-4659-9a95-7a1570012a41"
LOGIN = f"{AUTH_BASE_CLI}/device/selectAccounts"
CHAT_SIG_PATH = "/api/v2/service/pro/sse/agent_chat_generation"
CHAT_URL = f"{GATEWAY}/algo{CHAT_SIG_PATH}?FetchKeys=llm_model_result&AgentId=agent_common&Encode=1"
MODEL_LIST_URL = f"{GATEWAY}/api/v2/model/list"
MODEL_LIST_ALGO_URL = f"{GATEWAY}/algo/api/v2/model/list"
QUOTA_URL = f"{OPENAPI}/api/v2/quota/usage"
USERINFO_URL = f"{OPENAPI}/api/v1/userinfo"
DEVICE_POLL = f"{OPENAPI}/api/v1/deviceToken/poll"
DEVICE_REFRESH = f"{OPENAPI}/api/v1/deviceToken/refresh"
JOB_TOKEN_EXCHANGE = f"{OPENAPI}/api/v1/jobToken/exchange"
JOB_TOKEN_REFRESH = f"{OPENAPI}/api/v1/jobToken/refresh"
CAMPAIGNS_URL = f"{OPENAPI}/sash/api/v1/me/campaigns?clientType=10"
CAMPAIGN_CLAIM_URL_TEMPLATE = f"{OPENAPI}/sash/api/v1/me/campaigns/{{campaign_id}}/claim"

RSA_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDA8iMH5c02LilrsERw9t6Pv5Nc
4k6Pz1EaDicBMpdpxKduSZu5OANqUq8er4GM95omAGIOPOh+Nx0spthYA2BqGz+l
6HRkPJ7S236FZz73In/KVuLnwI8JJ2CbuJap8kvheCCZpmAWpb/cPx/3Vr/J6I17
XcW+ML9FoCI6AOvOzwIDAQAB
-----END PUBLIC KEY-----"""

COSY_VERSION = "1.0.0"
CLIENT_TYPE = "5"
MACHINE_OS = "x86_64_windows"
MACHINE_TYPE = "5"
DATA_POLICY = "disagree"
LOGIN_VERSION = "v2"

STD_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
CUSTOM_ALPHABET = "_doRTgHZBKcGVjlvpC,@aFSx#DPuNJme&i*MzLOEn)sUrthbf%Y^w.(kIQyXqWA!"
_TRANS_TABLE = str.maketrans(STD_ALPHABET + "=", CUSTOM_ALPHABET + "$")

PAT_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "qodercli/1.0.0",
    "Cosy-Version": "1.0.0",
    "Cosy-ClientType": "5",
}

OAUTH_REFRESH_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "Go-http-client/2.0",
}

_PUB_KEY_CACHE = serialization.load_pem_public_key(RSA_PUBLIC_KEY.encode("utf-8"))


def qoder_encode_body(body_bytes: bytes) -> str:
    """Obfuscate UTF-8 JSON bytes for `Encode=1` Qoder gateway endpoints."""
    b64_str = base64.b64encode(body_bytes).decode("latin1")
    n = len(b64_str)
    a = n // 3
    rearranged = b64_str[n - a :] + b64_str[a : n - a] + b64_str[:a]
    return rearranged.translate(_TRANS_TABLE)


def _encrypt_aes_128_cbc(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    return enc.update(padded) + enc.finalize()


def build_cosy_headers(
    body: bytes,
    request_url: str,
    creds: dict[str, str],
    *,
    aes_key: str | None = None,
    timestamp: str | None = None,
    request_id: str | None = None,
) -> dict[str, str]:
    if aes_key is None:
        aes_key = str(uuid.uuid4())[:16]
    if timestamp is None:
        timestamp = str(int(time.time()))
    if request_id is None:
        request_id = str(uuid.uuid4())

    aes_key_bytes = aes_key.encode("utf-8")
    user_info = {
        "uid": creds.get("user_id", ""),
        "security_oauth_token": creds.get("access_token", ""),
        "name": creds.get("name", ""),
        "aid": "",
        "email": creds.get("email", ""),
    }
    aes_encrypted = _encrypt_aes_128_cbc(
        aes_key_bytes, aes_key_bytes, json.dumps(user_info, separators=(",", ":")).encode("utf-8")
    )
    info_b64 = base64.b64encode(aes_encrypted).decode("latin1")
    cosy_key = base64.b64encode(
        _PUB_KEY_CACHE.encrypt(aes_key_bytes, padding.PKCS1v15())
    ).decode("latin1")
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "version": "v1",
                "requestId": request_id,
                "info": info_b64,
                "cosyVersion": COSY_VERSION,
                "ideVersion": "",
            },
            separators=(",", ":"),
        ).encode("utf-8")
    ).decode("latin1")

    sig_path = urlparse(request_url).path
    if sig_path.startswith("/algo"):
        sig_path = sig_path[len("/algo") :]

    sig_input = f"{payload_b64}\n{cosy_key}\n{timestamp}\n{body.decode('latin1')}\n{sig_path}"
    sig = hashlib.md5(sig_input.encode("latin1")).hexdigest()
    machine_id = creds.get("machine_id") or str(uuid.uuid4())

    return {
        "Authorization": f"Bearer COSY.{payload_b64}.{sig}",
        "Cosy-Key": cosy_key,
        "Cosy-User": creds.get("user_id", ""),
        "Cosy-Date": timestamp,
        "Cosy-Version": COSY_VERSION,
        "Cosy-Machineid": machine_id,
        "Cosy-Machinetoken": machine_id,
        "Cosy-Machinetype": MACHINE_TYPE,
        "Cosy-Machineos": MACHINE_OS,
        "Cosy-Clienttype": CLIENT_TYPE,
        "Cosy-Clientip": "127.0.0.1",
        "Cosy-Bodyhash": hashlib.md5(body).hexdigest(),
        "Cosy-Bodylength": str(len(body)),
        "Cosy-Sigpath": sig_path,
        "Cosy-Data-Policy": DATA_POLICY,
        "Cosy-Organization-Id": "",
        "Cosy-Organization-Tags": "",
        "Login-Version": LOGIN_VERSION,
        "X-Request-Id": request_id,
    }
