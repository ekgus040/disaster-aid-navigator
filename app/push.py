"""웹 푸시 알림 — 문자(SENS) 발신번호 등록 전에도 선포 확대·기한 연장 알림이 실제로 가도록 하는 예비 수단 (11.11.)

- 휴대전화 번호 없이 '이 기기' 알림 주소만 저장(개인정보 최소화). 보관 기한은 문자 알림과 같음(마지막 신청 기한 + 90일).
- VAPID 키: .env의 VAPID_PRIVATE_KEY_FILE이 있으면 쓰고, 없으면 data/vapid_private.pem을 처음 한 번 만들어 계속 씀(배포해도 유지).
- 안드로이드 크롬·PC 브라우저는 바로, 아이폰은 '홈 화면에 추가'한 뒤 알림을 켤 수 있음(iOS 16.4+).
"""
from __future__ import annotations

import base64
import json
from urllib.parse import urlsplit
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_DEFAULT = ROOT / "data" / "vapid_private.pem"
CONTACT = "https://disaster-navi.duckdns.org"   # VAPID 연락처(푸시 서비스가 문제 시 연락) — 개인 메일 대신 서비스 주소


def available() -> bool:
    try:
        import pywebpush  # noqa: F401
        return True
    except ImportError:
        return False


def _key_path() -> Path:
    p = Path(os.environ.get("VAPID_PRIVATE_KEY_FILE") or KEY_DEFAULT)
    if not p.exists():
        from py_vapid import Vapid01
        v = Vapid01()
        v.generate_keys()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(v.private_pem())
        os.chmod(p, 0o600)
    return p


def public_key() -> str:
    """브라우저 pushManager.subscribe의 applicationServerKey(base64url, 압축 안 한 P-256 공개키)."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid01
    v = Vapid01.from_file(str(_key_path()))
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


PUSH_HOSTS = {"fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com"}
PUSH_SUFFIXES = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")


def valid_subscription(sub: dict) -> bool:
    keys = (sub or {}).get("keys") or {}
    ep = str((sub or {}).get("endpoint", ""))
    host = urlsplit(ep).hostname or "" if ep.startswith("https://") else ""
    # 11.13. 아무 https 주소나 받으면 서버가 그 주소로 요청을 보내게 됨 → 브라우저 푸시 서비스 주소만
    ok_host = host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES)
    return ok_host and len(ep) < 1000 and bool(keys.get("p256dh")) and bool(keys.get("auth"))


def send(sub: dict, title: str, body: str, url: str = "/", dry_run: bool = False) -> dict:
    """한 기기에 알림 1건. gone=True면 구독이 만료·해지된 것이라 지워야 함."""
    if dry_run:
        return {"type": "PUSH", "dry_run": True}
    if not available():
        return {"type": "PUSH", "dry_run": True, "error": "웹 푸시 모듈 없음(pywebpush) — 보내지 않음"}
    from pywebpush import WebPushException, webpush
    try:
        webpush(subscription_info=sub, data=json.dumps({"title": title, "body": body, "url": url}, ensure_ascii=False),
                vapid_private_key=str(_key_path()), vapid_claims={"sub": CONTACT}, ttl=86400, timeout=10)
        return {"type": "PUSH", "dry_run": False}
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        return {"type": "PUSH", "dry_run": False, "error": f"푸시 실패({code})", "gone": code in (404, 410)}
    except Exception as e:   # 네트워크 등 — 다음 실행 때 다시 시도
        return {"type": "PUSH", "dry_run": False, "error": f"푸시 실패({type(e).__name__})"}
