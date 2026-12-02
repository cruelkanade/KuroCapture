"""Non-secret OCR configuration, independently stored from capture settings."""

import ipaddress
import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from ..config import atomic_text, read_regular_text

PROVIDERS = {"tesseract": "Tesseract", "rapidocr": "RapidOCR", "external": "外部本地 OCR",
             "local": "本地模型 API", "remote": "云端模型 API"}
CONFIG_BYTES = 131072


def absolute_path(value):
    path = Path(value).expanduser()
    if not value or not path.is_absolute() or any(ord(char) < 32 for char in value):
        raise ValueError("absolute-path")
    return str(path)


def api_base(value, kind):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("invalid-url")
    url = urlsplit(value.strip())
    host = url.hostname
    if (kind not in ("local", "remote") or not host or url.username is not None
            or url.password is not None or url.query or url.fragment or not url.netloc.isascii()
            or any(ord(char) <= 32 for char in value.strip()) or "\\" in value):
        raise ValueError("invalid-url")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host.lower() == "localhost"
    if url.scheme != "https" and not (kind == "local" and url.scheme == "http" and loopback):
        raise ValueError("https-required")
    port = url.port
    if port == 0:
        raise ValueError("invalid-url")
    return urlunsplit((url.scheme, url.netloc.lower(), url.path.rstrip("/"), "", ""))


@dataclass(frozen=True)
class ApiProfile:
    name: str
    kind: str
    base_url: str
    model: str
    timeout: int = 20
    uid: str = field(default_factory=lambda: uuid4().hex)

    def validate(self):
        if (not self.name.strip() or len(self.name) > 100 or not self.model.strip() or len(self.model) > 200
                or type(self.timeout) is not int or not 1 <= self.timeout <= 60 or UUID(self.uid).hex != self.uid
                or any(ord(char) < 32 for char in self.name+self.model)):
            raise ValueError("invalid-profile")
        return ApiProfile(self.name.strip(), self.kind, api_base(self.base_url, self.kind),
                          self.model.strip(), self.timeout, self.uid)

    @property
    def credential_id(self):
        from hashlib import sha256

        # Include the complete service base path for hosts shared by several services.
        return sha256(f"{self.uid}\0{self.kind}\0{self.base_url}".encode()).hexdigest()


@dataclass(frozen=True)
class LocalOcrConfig:
    program: str = ""
    python: str = ""
    directory: str = ""
    manifest: str = ""
    parameters: str = "{}"
    device: str = "auto"

    def validate(self, provider):
        if self.python:
            absolute_path(self.python)
        if provider == "external":
            absolute_path(self.program)
            try:
                valid_parameters = (len(self.parameters.encode()) <= 16384
                                    and isinstance(json.loads(self.parameters), dict))
            except RecursionError:
                valid_parameters = False
            if not valid_parameters:
                raise ValueError("invalid-parameters")
        else:
            absolute_path(self.directory)
            absolute_path(self.manifest)
            if self.device not in ("auto", "cpu", "gpu"):
                raise ValueError("invalid-device")
        return self


@dataclass(frozen=True)
class OcrConfig:
    profiles: tuple[ApiProfile, ...] = ()
    local_profile: str = ""
    remote_profile: str = ""
    rapidocr: LocalOcrConfig = LocalOcrConfig()
    external: LocalOcrConfig = LocalOcrConfig()

    def api(self, kind, uid=None):
        wanted = uid if uid is not None else getattr(self, f"{kind}_profile")
        return next((profile for profile in self.profiles if profile.uid == wanted and profile.kind == kind), None)


class OcrConfigStore:
    def __init__(self, path):
        self.path = Path(path)
        self.current = OcrConfig()
        self.damaged = False
        try:
            data = json.loads(read_regular_text(self.path, CONFIG_BYTES))
            if data.pop("schema") != 1:
                raise ValueError("invalid-schema")
            config = OcrConfig(profiles=tuple(ApiProfile(**item).validate() for item in data.pop("profiles")),
                               rapidocr=LocalOcrConfig(**data.pop("rapidocr")),
                               external=LocalOcrConfig(**data.pop("external")), **data)
            self._validate(config)
            self.current = config
        except FileNotFoundError:
            pass
        except (AttributeError, KeyError, TypeError, OSError, ValueError, RecursionError):
            self.damaged = True

    @staticmethod
    def _validate(config):
        if len(config.profiles) > 24 or len({p.uid for p in config.profiles}) != len(config.profiles):
            raise ValueError("profile-limit")
        for profile in config.profiles:
            profile.validate()
        for kind in ("local", "remote"):
            if getattr(config, f"{kind}_profile") and config.api(kind) is None:
                raise ValueError("invalid-profile")
        if config.external.program:
            config.external.validate("external")
        if config.rapidocr.manifest or config.rapidocr.directory:
            config.rapidocr.validate("rapidocr")

    def save(self, config):
        config = replace(config, profiles=tuple(profile.validate() for profile in config.profiles))
        self._validate(config)
        serialized = json.dumps({"schema": 1, **asdict(config)}, ensure_ascii=False, indent=2)+"\n"
        if len(serialized.encode("utf-8")) > CONFIG_BYTES:
            raise ValueError("configuration-too-large")
        atomic_text(self.path, serialized)
        self.current = config
        self.damaged = False
