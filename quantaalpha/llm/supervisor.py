"""Independent OpenAI-compatible supervisor. Credentials never enter research config or logs."""
import json
import os
from pathlib import Path
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx


_TARGET = "FuturesQuant/Supervisor"
_ENV = ("FQ_SUPERVISOR_BASE_URL", "FQ_SUPERVISOR_MODEL", "FQ_SUPERVISOR_API_KEY", "FQ_SUPERVISOR_PROTOCOL")
# FQ_SUPERVISOR_PROTOCOL=agent hands every supervisor request to the local Antigravity agent
# through quantaalpha.llm.agent_inbox instead of an HTTP model. No key is needed.
AGENT = "agent"
AGENT_ENDPOINT_URL = "agent://antigravity"


@dataclass(frozen=True)
class Endpoint:
    base_url: str
    model: str
    key: str = field(repr=False)
    protocol: str = "chat"

    def validate(self):
        if self.protocol == AGENT:
            if self.base_url != AGENT_ENDPOINT_URL or self.key:
                raise ValueError("本机 Agent 模式不使用接口地址和密钥")
            return self
        try:
            url = urlsplit(self.base_url)
            port = url.port
        except ValueError:
            raise ValueError("请检查主模型接口地址") from None
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (not url.hostname or (url.scheme != "https" and not (url.scheme == "http" and local))
                or url.username is not None or url.query or url.fragment or "\\" in self.base_url
                or any(c.isspace() for c in self.base_url) or len(self.base_url) > 500):
            raise ValueError("请使用 HTTPS 基础地址或本机 HTTP 地址，地址不能包含密钥或查询参数")
        if local and port == 7864:
            raise ValueError("主 Agent 使用独立接口，不能填写 WorkBuddy 网关")
        if self.base_url.rstrip("/").endswith(("/chat/completions", "/responses")):
            raise ValueError("请输入基础地址，例如 https://example.com/v1")
        if not self.model or len(self.model) > 160 or self.protocol not in ("chat", "responses"):
            raise ValueError("请检查主模型名称和接口协议")
        if not self.key or not self.key.isascii() or not self.key.isprintable() or len(self.key) > 1024:
            raise ValueError("请填写主模型的独立 API 密钥")
        if self.key.startswith("wbk_"):
            raise ValueError("请勿将 WorkBuddy 密钥用于主模型")
        return self


def _read_local():
    if os.name != "nt":
        return None
    import pywintypes
    import win32cred
    try:
        raw = win32cred.CredRead(_TARGET, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"]
    except pywintypes.error as err:
        if err.winerror == 1168:
            return None
        raise ValueError("无法读取主模型 Windows 凭据") from None
    try:
        return Endpoint(**json.loads(raw.decode("utf-8"))).validate()
    except (UnicodeError, ValueError, TypeError):
        raise ValueError("请重新保存主模型设置") from None


def _environment():
    from dotenv import dotenv_values
    values = dotenv_values(Path(__file__).resolve().parents[2] / ".env", interpolate=False)
    return [(os.environ.get(k, values.get(k)) or "").strip() for k in _ENV]


def agent_endpoint(model=""):
    return Endpoint(AGENT_ENDPOINT_URL, model or "antigravity", "", AGENT)


def resolve():
    base, model, key, protocol = _environment()
    if protocol.lower() == AGENT:
        return agent_endpoint(model)
    if base or model or key:
        return Endpoint(base.rstrip("/"), model, key, protocol or "chat").validate()
    endpoint = _read_local()
    if not endpoint:
        raise ValueError("请先配置接口、模型和密钥")
    return endpoint


def public_settings():
    values = _environment()
    env = any(values[:3]) or values[3].lower() == AGENT
    try:
        endpoint = resolve()
    except ValueError as error:
        return {"ready": False, "environment": env, "message": str(error)}
    return {"ready": True, "environment": env, "baseUrl": endpoint.base_url,
            "model": endpoint.model, "protocol": endpoint.protocol}


def save_agent_model(model: str):
    """Update the displayed & logged Antigravity strong model label in .env when running in agent mode."""
    values = _environment()
    if values[3].lower() != AGENT:
        raise ValueError("仅本机 Antigravity 文件交接模式支持更新标注模型名")
    clean = str(model or "").strip()
    if not clean or len(clean) > 120 or "\n" in clean or "\r" in clean:
        raise ValueError("请填写有效的强模型名称")
    env_path = Path(__file__).resolve().parents[2] / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
    updated = False
    out: list[str] = []
    for line in lines:
        if line.strip().startswith("FQ_SUPERVISOR_MODEL="):
            out.append(f"FQ_SUPERVISOR_MODEL={clean}")
            updated = True
        else:
            out.append(line)
    if not updated:
        out.append(f"FQ_SUPERVISOR_MODEL={clean}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.environ["FQ_SUPERVISOR_MODEL"] = clean
    return public_settings()


def save_local(base, model, key, protocol):
    values = _environment()
    if os.name != "nt" or any(values[:3]) or values[3].lower() == AGENT:
        raise ValueError("当前使用环境变量，请在启动环境中配置主模型")
    import win32cred
    import pywintypes
    base = base.strip().rstrip("/")
    if not key.strip():
        old = _read_local()
        if not old or base != old.base_url:
            raise ValueError("首次配置或更换地址时，请填写该接口的独立密钥")
        key = old.key
    endpoint = Endpoint(base, model.strip(), key.strip(), protocol).validate()
    blob = json.dumps(vars(endpoint), ensure_ascii=False).encode("utf-8")
    try:
        win32cred.CredWrite({"TargetName": _TARGET, "Type": win32cred.CRED_TYPE_GENERIC,
                             "CredentialBlob": blob, "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                             "UserName": "FuturesQuant"}, 0)
    except pywintypes.error:
        raise ValueError("无法保存主模型 Windows 凭据") from None
    return public_settings()


def complete(endpoint, system, prompt, *, usage, max_tokens):
    if endpoint.protocol == AGENT:
        raise ValueError("本机 Agent 模式请通过研究记录的文件交接调用")
    responses = endpoint.protocol == "responses"
    route = "/responses" if responses else "/chat/completions"
    payload = {"model": endpoint.model, "stream": False}
    if responses:
        payload.update(instructions=system, input=prompt, max_output_tokens=max_tokens, store=False)
    else:
        payload.update(messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                       max_tokens=max_tokens)
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=180) as client:
            response = client.post(endpoint.base_url + route, json=payload,
                                   headers={"Authorization": "Bearer " + endpoint.key})
        if response.status_code != 200:
            raise ValueError(f"主模型接口返回 HTTP {response.status_code}，请检查地址、协议、密钥和额度")
    except httpx.HTTPError:
        raise ValueError("主模型连接失败，请检查本机网络和接口地址") from None
    try:
        data = response.json()
        usage["total_tokens"] = (data.get("usage") or {}).get("total_tokens")
        if responses:
            if data.get("status") != "completed":
                raise ValueError
            content = "".join(item["text"] for block in data["output"] if block.get("type") == "message"
                              for item in block["content"] if item["type"] == "output_text")
        else:
            choice = data["choices"][0]
            if choice.get("finish_reason") not in ("stop", None):
                raise ValueError
            content = choice["message"]["content"]
        if isinstance(content, str) and content.strip():
            return content
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        pass
    raise ValueError("主模型输出缺失或被截断，请检查模型及返回格式")
