"""Single-request chat client and reverse-proxy model sync for local WorkBuddy Manager."""

import hashlib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

import openai


BASE_URL = "http://127.0.0.1:7864/v1"
CREDENTIAL_TARGET = "FuturesQuant/WorkBuddy/127.0.0.1:7864"
_MEDIA_ONLY_TAGS = frozenset({"text-to-video", "image-to-video", "image-to-image", "text-to-image"})
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


def _manager_dir() -> Path | None:
    env_dir = os.getenv("WORKBUDDY_MANAGER_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser().resolve()
        if p.is_dir():
            return p
    # Sibling folder next to FuturesQuant repo root
    repo_root = Path(__file__).resolve().parents[2]
    sibling = repo_root.parent / "workbuddy-manager"
    if sibling.is_dir():
        return sibling
    return None


def _manager_db_path() -> Path | None:
    env_db = os.getenv("WORKBUDDY_MANAGER_DB", "").strip()
    if env_db:
        p = Path(env_db).expanduser().resolve()
        return p if p.is_file() else None
    mgr = _manager_dir()
    if mgr is None:
        return None
    candidate = mgr / "data" / "manager.db"
    return candidate if candidate.is_file() else None


def _upstream_config() -> tuple[str, str]:
    """Return (base_url, api_key) for local wb2api upstream when available."""
    mgr = _manager_dir()
    if mgr is None:
        return "", ""
    cfg_path = mgr / "upstream" / "config.json"
    if not cfg_path.is_file():
        return "", ""
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "", ""
    listen = str(raw.get("listen") or "127.0.0.1:7863").strip()
    if not listen.startswith(("http://", "https://")):
        listen = f"http://{listen}"
    return listen.rstrip("/"), str(raw.get("api_key") or "").strip()


def normalize_model_id(model_id: str) -> str:
    """Normalize WorkBuddy model ID to the reverse proxy's canonical form.

    CN models strip the optional ``cn:`` prefix (e.g. ``cn:deepseek-v4.1-flash`` ->
    ``deepseek-v4.1-flash``), while ``global:`` prefixes are preserved.
    """
    text = str(model_id or "").strip()
    if not text or not _MODEL_ID_RE.fullmatch(text):
        raise ValueError("模型名称格式无效")
    if text.lower().startswith("cn:"):
        text = text[3:].strip()
    if not text:
        raise ValueError("模型名称不能为空")
    return text


def _fetch_models_json(url: str, bearer: str, timeout: float = 4.0) -> list[dict]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    items = payload.get("data") if isinstance(payload, dict) else None
    return items if isinstance(items, list) else []


def list_available_models() -> list[dict]:
    """Fetch live chat-capable models from local WorkBuddy reverse proxy / upstream."""
    raw_items: list[dict] = []
    up_base, up_key = _upstream_config()
    if up_base and up_key:
        try:
            raw_items = _fetch_models_json(f"{up_base}/v1/models", up_key)
        except (OSError, ValueError, urllib.error.URLError):
            raw_items = []
    if not raw_items:
        try:
            key = _gateway_key()
            raw_items = _fetch_models_json(f"{BASE_URL}/models", key)
        except (OSError, ValueError, urllib.error.URLError):
            raw_items = []

    seen: set[str] = set()
    models: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        tags = {str(t).lower() for t in (item.get("tags") or [])}
        if tags & _MEDIA_ONLY_TAGS:
            continue
        raw_id = str(item.get("id") or "").strip()
        if not raw_id:
            continue
        realm = "global" if raw_id.lower().startswith("global:") else "cn"
        try:
            norm_id = normalize_model_id(raw_id)
        except ValueError:
            continue
        if norm_id in seen:
            continue
        seen.add(norm_id)
        models.append({
            "id": norm_id,
            "raw_id": raw_id,
            "name": str(item.get("name") or norm_id).strip(),
            "credits": str(item.get("credits") or "").strip(),
            "context_length": item.get("context_length"),
            "description": str(item.get("description") or "").strip(),
            "realm": realm,
        })
    return models


def get_proxy_key_state(*, db_path: Path | None = None, gateway_key: str | None = None) -> dict:
    """Inspect the WorkBuddy Manager reverse-proxy API key bound to FuturesQuant."""
    try:
        key = gateway_key if gateway_key is not None else _gateway_key()
    except ValueError as err:
        return {"connected": False, "reason": str(err), "allowed_models": []}
    path = db_path or _manager_db_path()
    if path is None or not path.is_file():
        return {"connected": False, "reason": "未找到本地 workbuddy-manager 数据库", "allowed_models": []}
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            row = conn.execute(
                "SELECT id, name, prefix, enabled, models, realm FROM api_keys WHERE key_hash = ?",
                (key_hash,),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as err:
        return {"connected": False, "reason": f"读取反代数据库失败：{err}", "allowed_models": []}
    if not row:
        return {"connected": False, "reason": "未在反代中找到与当前凭据匹配的 API 密钥", "allowed_models": []}
    try:
        allowed = json.loads(row[4]) if row[4] else []
        if not isinstance(allowed, list):
            allowed = []
    except ValueError:
        allowed = []
    return {
        "connected": True,
        "key_id": int(row[0]),
        "key_name": str(row[1] or ""),
        "key_prefix": str(row[2] or ""),
        "enabled": bool(row[3]),
        "allowed_models": [str(m) for m in allowed if str(m).strip()],
        "realm": str(row[5] or ""),
    }


def sync_worker_model_to_proxy(
    model_id: str,
    *,
    db_path: Path | None = None,
    gateway_key: str | None = None,
) -> dict:
    """Sync the selected weak model into the matched WorkBuddy Manager API key whitelist."""
    normalized = normalize_model_id(model_id)
    key = gateway_key if gateway_key is not None else _gateway_key()
    path = db_path or _manager_db_path()
    if path is None or not path.is_file():
        raise ValueError("未找到本地 workbuddy-manager/data/manager.db，无法同步反代白名单")
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    conn = sqlite3.connect(str(path), timeout=10.0)
    try:
        row = conn.execute(
            "SELECT id, name, prefix, enabled, models, realm FROM api_keys WHERE key_hash = ?",
            (key_hash,),
        ).fetchone()
        if not row:
            raise ValueError("未在 WorkBuddy 反代中找到当前凭据对应的 API 密钥，无法同步")
        new_models = [normalized]
        # Keep realm aligned if switching between CN and global models and key had a conflicting realm lock.
        current_realm = str(row[5] or "").strip().lower()
        target_realm = "global" if normalized.lower().startswith("global:") else "cn"
        next_realm = current_realm
        if current_realm and current_realm != target_realm:
            next_realm = ""
        with conn:
            conn.execute(
                "UPDATE api_keys SET models = ?, realm = ? WHERE id = ?",
                (json.dumps(new_models, ensure_ascii=False), next_realm, int(row[0])),
            )
    finally:
        conn.close()
    return {
        "connected": True,
        "synced": True,
        "key_id": int(row[0]),
        "key_name": str(row[1] or ""),
        "key_prefix": str(row[2] or ""),
        "enabled": bool(row[3]),
        "allowed_models": [normalized],
        "realm": next_realm,
    }


def _gateway_key():
    key = os.getenv("FUTURESQUANT_WORKBUDDY_KEY", "").strip()
    if key:
        return key
    if os.name == "nt":
        import pywintypes
        import win32cred

        try:
            entry = win32cred.CredRead(CREDENTIAL_TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error:
            pass
        else:
            blob = entry["CredentialBlob"]
            key = blob.decode("utf-16-le") if isinstance(blob, bytes) else blob
            if key:
                return key
    raise ValueError("WorkBuddy gateway key missing. Configure the Windows credential or FUTURESQUANT_WORKBUDDY_KEY.")


def complete(model, system, prompt, *, usage=None, max_tokens=2048):
    """Send one JSON request. Never retry, follow redirects or inherit proxy settings."""
    key = _gateway_key()
    try:
        with openai.OpenAI(
            api_key=key, base_url=BASE_URL, max_retries=0, timeout=90,
            http_client=openai.DefaultHttpxClient(trust_env=False, follow_redirects=False),
        ) as client:
            response = client.chat.completions.create(
                model=model, stream=False, max_tokens=max_tokens, reasoning_effort="low",
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
    except openai.APIStatusError as error:
        raise ValueError(f"WorkBuddy gateway returned HTTP {error.status_code}. Check the key, model and quota.") from None
    except openai.OpenAIError:
        raise ValueError("WorkBuddy request failed. Check the local gateway on port 7864.") from None
    if usage is not None and getattr(response, "usage", None):
        usage["total_tokens"] = response.usage.total_tokens
    if not response.choices or response.choices[0].finish_reason == "length":
        raise ValueError("WorkBuddy returned an empty or truncated response. Reduce candidates_per_round.")
    return response.choices[0].message.content or ""
