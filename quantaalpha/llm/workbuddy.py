"""Single-request chat client for the local WorkBuddy Manager gateway."""

import os

import openai


BASE_URL = "http://127.0.0.1:7864/v1"
CREDENTIAL_TARGET = "FuturesQuant/WorkBuddy/127.0.0.1:7864"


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
