"""Load and query providers.yaml (model-provider registry).

    from providers.registry import load_registry
    reg = load_registry()
    ep = reg.endpoint("deepseek", "anthropic")          # Endpoint(base_url=..., protocol="anthropic", ...)
    reg.key_status("deepseek")                          # {"DEEPSEEK_API_KEY": False}   (never the value)
    reg.resolve_model("gpt-6-sol")                       # ("openai", "gpt-6.1-sol")

Keys are read only from the environment variables a provider lists in `key_env`; this module never returns or
logs a key value except through `api_key()`, which callers pass straight into an HTTP header.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

REGISTRY_FILE = Path(__file__).resolve().parent / "providers.yaml"
PROTOCOLS = ("openai-chat", "openai-responses", "anthropic")
REQUIRED_PROVIDER_FIELDS = ("display", "key_env", "endpoints", "models", "sources")
REQUIRED_MODEL_FIELDS = ("context", "tools")
SECRET_KEY_NAMES = re.compile(r"^(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|token|secret|secret[_-]?key|"
                              r"client[_-]?secret|password|passwd|authorization|bearer|cookie|session[_-]?key)$", re.I)
SECRET_VALUE_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),                 # OpenAI / DeepSeek / Moonshot style
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"),             # Anthropic
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT (GLM API keys are id.secret / JWT)
    re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9]{8,}\b"),        # GLM "<32 hex>.<secret>"
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.]{12,}"),
    re.compile(r"\b[A-Fa-f0-9]{40,}\b"),                    # long hex blob
    re.compile(r"(?<![A-Za-z0-9+/])(?=[A-Za-z0-9+/]*[0-9])(?=[A-Za-z0-9+/]*[A-Za-z])[A-Za-z0-9+/]{40,}={0,2}"),  # base64 blob
]


def find_secrets(obj, path: str = "") -> list[str]:
    """Paths of fields that look like a key: a secret-named field with a value, or a value matching a common key
    pattern.  Variable *names* (key_env, base_url_env) are allowed; values are never echoed."""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if SECRET_KEY_NAMES.match(str(k)) and v not in (None, "", [], {}):
                hits.append(f"{p} (field name)")
            hits += find_secrets(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += find_secrets(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        if any(rx.search(obj) for rx in SECRET_VALUE_PATTERNS):
            hits.append(f"{path} (value pattern)")
    return hits


@dataclass
class Endpoint:
    provider: str
    protocol: str
    base_url: str
    overridden_by: str | None = None   # env var name when a gateway override is active (value not kept here)


@dataclass
class Registry:
    data: dict
    path: Path
    providers: dict = field(init=False)

    def __post_init__(self):
        self.providers = self.data.get("providers", {})

    # ------------------------------------------------------------------ lookup
    def provider(self, name: str) -> dict:
        if name not in self.providers:
            raise KeyError(f"unknown provider {name!r} (known: {', '.join(sorted(self.providers))})")
        return self.providers[name]

    def models(self, name: str) -> dict:
        return self.provider(name).get("models", {})

    def resolve_model(self, model: str, provider: str | None = None) -> tuple[str, str]:
        """(provider, canonical model id) for a model id or alias; `provider/model` is accepted too."""
        if "/" in model and provider is None:
            provider, model = model.split("/", 1)
        names = [provider] if provider else sorted(self.providers)
        for p in names:
            for mid, m in self.models(p).items():
                if model == mid or model in (m.get("aliases") or []):
                    return p, mid
        raise KeyError(f"model {model!r} not in the registry" + (f" for provider {provider}" if provider else ""))

    def codex_candidates(self, provider: str = "openai") -> list:
        """Codex CLI model ids to try, in order, for `agent.model: auto` ($AI4R_CODEX_MODEL replaces the list)."""
        env = os.environ.get("AI4R_CODEX_MODEL", "").strip()
        return [env] if env else list(self.provider(provider).get("codex_candidates") or [])

    def endpoint(self, name: str, protocol: str) -> Endpoint:
        prov = self.provider(name)
        eps = prov.get("endpoints", {})
        if protocol not in eps:
            raise KeyError(f"provider {name} has no {protocol} endpoint (has: {', '.join(eps)})")
        base = eps[protocol]["base_url"]
        override = None
        for var in (f"AI4R_{name.upper()}_BASE_URL", prov.get("base_url_env")):
            if var and os.environ.get(var):
                base, override = os.environ[var], var
                break
        return Endpoint(name, protocol, base.rstrip("/"), override)

    # ------------------------------------------------------------------ keys (names only)
    def key_status(self, name: str) -> dict:
        return {v: bool(os.environ.get(v)) for v in self.provider(name).get("key_env", [])}

    def key_env_set(self, name: str) -> str | None:
        """Name of the first key variable that is set, or None."""
        return next((v for v, ok in self.key_status(name).items() if ok), None)

    def api_key(self, name: str) -> str | None:
        var = self.key_env_set(name)
        return os.environ.get(var) if var else None

    # ------------------------------------------------------------------ validation
    def validate(self) -> list[str]:
        errs = []
        if self.data.get("schema") != "ai4r-providers/1":
            errs.append(f"schema is {self.data.get('schema')!r}, expected 'ai4r-providers/1'")
        if not self.data.get("snapshot_date"):
            errs.append("snapshot_date missing")
        aliases = {}
        for name, p in self.providers.items():
            for f in REQUIRED_PROVIDER_FIELDS:
                if f not in p:
                    errs.append(f"{name}: missing {f}")
            for proto, ep in p.get("endpoints", {}).items():
                if proto not in PROTOCOLS:
                    errs.append(f"{name}: unknown protocol {proto}")
                if not str(ep.get("base_url", "")).startswith("https://"):
                    errs.append(f"{name}.{proto}: base_url must be https")
            if not p.get("price_source"):
                errs.append(f"{name}: price_source missing (state where the price snapshot came from)")
            for mid, m in p.get("models", {}).items():
                for f in REQUIRED_MODEL_FIELDS:
                    if f not in m:
                        errs.append(f"{name}/{mid}: missing {f}")
                for a in [mid, *(m.get("aliases") or [])]:
                    if a in aliases and aliases[a] != name:
                        errs.append(f"model id/alias {a} is ambiguous ({aliases[a]}, {name})")
                    aliases[a] = name
            for cm in p.get("codex_candidates", []):
                if cm not in p.get("models", {}):
                    errs.append(f"{name}: codex candidate {cm} is not a registered model of this provider")
            for fb in p.get("fallback", []):
                fp, _, fm = fb.partition("/")
                if fp not in self.providers or fm not in self.providers[fp].get("models", {}):
                    errs.append(f"{name}: fallback {fb} is not a registered provider/model")
            for hit in find_secrets(p, name):
                errs.append(f"{hit}: looks like a key or key field was written into the registry")
        for hit in find_secrets({k: v for k, v in self.data.items() if k != "providers"}):
            errs.append(f"{hit}: looks like a key or key field was written into the registry")
        return errs


def load_registry(path=None) -> Registry:
    import yaml
    path = Path(path) if path else REGISTRY_FILE
    return Registry(yaml.safe_load(path.read_text(encoding="utf-8")), path)
