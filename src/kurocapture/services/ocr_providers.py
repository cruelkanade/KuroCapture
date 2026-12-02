"""Asynchronous OCR providers and bounded, cancellable worker transport."""

from base64 import b64encode
import json
from math import isfinite
from pathlib import Path
import sys
from threading import Event, Lock
from time import perf_counter

import cv2

from ..config import read_regular_text
from ..geometry import PixelRect
from ..i18n import tr
from .ocr import (AsyncOcrEngine, OcrCancelled, OcrError, OcrResult, OcrTimeout, OcrWord,
                  TesseractEngine, _validate_image, communicate_ocr)
from .ocr_config import OcrConfig, absolute_path

WORKER = Path(__file__).with_name("ocr_worker.py")
ERRORS = {
    "auth": "认证失败，请检查 API Key。", "tls": "TLS 证书验证失败。",
    "network": "无法连接识别服务。", "redirect": "接口返回重定向，请检查服务地址。",
    "http-error": "识别接口返回 HTTP 错误。", "image-or-model": "接口拒绝请求，请检查模型和图像输入支持。",
    "image-limit": "图像超过接口限制。", "response-limit": "识别响应超过容量上限。",
    "response": "识别响应格式无效。", "rate-limit": "接口请求已限流。",
    "incomplete": "模型返回的识别结果不完整。", "worker": "识别进程异常退出。",
    "rapid-missing": "指定环境缺少 RapidOCR 或 ONNX Runtime。",
    "rapid-version": "RapidOCR 适配器需要 3.4.x。",
    "gpu": "CUDA 推理设备不可用。", "model-format": "ONNX 模型或输入输出结构不兼容。",
    "dictionary": "字符字典与识别模型不匹配。", "inference": "模型推理失败，请检查运行环境和资源。",
    "memory": "识别进程内存不足。", "keyring": "系统密钥环不可用。",
    "unavailable": "请先配置所选 OCR 引擎。", "files": "模型或推理程序不存在、不可执行或格式无效。",
}


def run_worker(command, request, deadline, stop):
    """Exchange one bounded JSON document and reap the entire worker group."""
    try:
        payload = memoryview(json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode())
        code, output, _ = communicate_ocr(command, payload, deadline, stop)
    except OSError:
        raise OcrError(tr(ERRORS["files"])) from None
    except (ValueError, RecursionError):
        raise OcrError(tr(ERRORS["response"])) from None
    if code:
        raise OcrError(tr(ERRORS["worker"]))
    try:
        reply = json.loads(output)
        if reply["ok"] is not True:
            code = reply.get("code")
            if code == "timeout":
                raise OcrTimeout(tr("OCR 请求超时"))
            raise OcrError(tr(ERRORS.get(code, ERRORS["worker"])))
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise OcrError(tr(ERRORS["response"])) from None
    return reply


class SecretVault:
    """Prefer Secret Service. Keep unavailable or explicitly session-only keys in RAM."""

    def __init__(self):
        self._session = {}
        self._lock = Lock()
        self._revoked = set()

    def _call(self, action, profile, key="", *, stop=None, deadline=None):
        return run_worker([sys.executable, "-I", str(WORKER), "keyring"],
                          {"action": action, "id": profile.credential_id, "key": key},
                          min(deadline or float("inf"), perf_counter()+3), stop or Event())

    def get(self, profile, stop, deadline):
        identity = profile.credential_id
        with self._lock:
            if identity in self._revoked:
                return ""
            if identity in self._session:
                return self._session[identity]
        try:
            key = self._call("get", profile, stop=stop, deadline=deadline)["key"]
        except OcrCancelled:
            raise
        except OcrError:
            return ""
        return safe_key(key)

    def set(self, profile, key, *, persistent=True):
        key = safe_key(key)
        identity = profile.credential_id
        try:
            self._call("set" if key and persistent else "clear", profile, key)
            stored = bool(key) and persistent
        except OcrError:
            stored = False
        with self._lock:
            self._revoked.discard(identity)
            if stored:
                self._session.pop(identity, None)
            else:
                self._session[identity] = key
        return stored

    def delete(self, profile):
        with self._lock:
            self._session.pop(profile.credential_id, None)
            self._revoked.add(profile.credential_id)
        self._call("clear", profile)


def safe_key(key):
    if not isinstance(key, str) or len(key) > 4096 or any(not 33 <= ord(char) <= 126 for char in key):
        raise ValueError("invalid-secret")
    return key


def png_payload(image):
    _validate_image(image)
    try:
        ok, png = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    except cv2.error:
        ok = False
    if not ok:
        raise OcrError(tr("OCR 图像编码失败"))
    return b64encode(png).decode("ascii")


def rapid_manifest(config):
    config.validate("rapidocr")
    try:
        directory = Path(config.directory).resolve(strict=True)
        manifest_path = Path(config.manifest).resolve(strict=True)
        manifest = json.loads(read_regular_text(manifest_path, 16384, owned=False))
        paths = {}
        for role, suffix in (("det", ".onnx"), ("rec", ".onnx"), ("cls", ".onnx"), ("dictionary", ".txt")):
            path = (directory / manifest[role]).resolve(strict=True)
            if not path.is_relative_to(directory) or path.suffix.lower() != suffix or not path.is_file() or not path.stat().st_size:
                raise ValueError
            paths[role] = str(path)
        shape = manifest.get("rec_shape", [3, 48, 320])
        cls = manifest.get("use_cls", True)
        if (not isinstance(shape, list) or len(shape) != 3 or shape[0] != 3 or type(cls) is not bool
                or any(type(n) is not int or not 1 <= n <= 2048 for n in shape)):
            raise ValueError
        return {**paths, "rec_shape": shape, "use_cls": cls, "device": config.device}
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        raise OcrError(tr(ERRORS["files"])) from None


def normalize(reply, size, started, provider):
    try:
        text = reply["text"]
        rows = reply.get("words", [])
        if not isinstance(text, str) or not isinstance(rows, list) or len(rows) > 20000:
            raise ValueError
        text.encode("utf-8")
        words = []
        height, width = size
        for row in rows:
            left, top, right, bottom = row["bounds"]
            if any(type(value) is not int for value in (left, top, right, bottom)):
                raise ValueError
            rect = PixelRect(max(0, left), max(0, top), min(width, right), min(height, bottom))
            score = float(row["confidence"])
            if not isinstance(row["text"], str) or not isfinite(score) or not 0 <= score <= 100:
                raise ValueError
            row["text"].encode("utf-8")
            words.append(OcrWord(row["text"], rect, score))
        load = reply.get("load_ms")
        if load is not None and (type(load) not in (float, int) or not isfinite(load) or load < 0):
            raise ValueError
        confidence = sum(w.confidence for w in words)/len(words) if words else None
        return OcrResult(text, tuple(words), confidence, (perf_counter()-started)*1000, load, provider)
    except (KeyError, ValueError, TypeError, OverflowError):
        raise OcrError(tr(ERRORS["response"])) from None


class ProviderEngine(AsyncOcrEngine):
    def __init__(self, provider, config, vault, timeout):
        self.provider, self.config, self.vault = provider, config, vault
        super().__init__(timeout)

    def recognize(self, image, *, languages=(), mode="fast", psm=3):
        _validate_image(image)
        return self._submit(self._recognize, tuple(languages), mode, psm, image=image)

    def probe(self):
        return self._submit(self._request, "probe", {})

    def available_languages(self):
        return self._submit(frozenset)

    def _recognize(self, image, languages, mode, psm):
        started = perf_counter()
        request = {"image": png_payload(image), "languages": languages, "mode": mode, "psm": psm}
        return normalize(self._request("recognize", request, started+self._timeout), image.shape[:2],
                         started, self.provider)

    def _request(self, action, request, deadline=None):
        deadline = deadline or (perf_counter()+self._timeout)
        body = {"schema": 1, "action": action, **request}
        if self.provider in ("local", "remote"):
            profile = self.config.validate()
            command = [sys.executable, "-I", str(WORKER), "vision"]
            key = self.vault.get(profile, self._stop, deadline)
            body.update(url=profile.base_url, model=profile.model, timeout=profile.timeout, key=key)
        elif self.provider == "rapidocr":
            command = [self.config.python or sys.executable, "-I", str(WORKER), "rapidocr"]
            body["config"] = rapid_manifest(self.config)
        else:
            config = self.config.validate("external")
            program = absolute_path(config.program)
            command = [config.python, program] if config.python else [program]
            body["parameters"] = json.loads(config.parameters)
        try:
            return run_worker(command, body, deadline, self._stop)
        except ValueError:
            raise OcrError(tr(ERRORS["files"])) from None


def make_engine(provider, preferences, config=None, vault=None, profile=None):
    if provider == "tesseract":
        return TesseractEngine(timeout=preferences.ocr_timeout)
    config = config or OcrConfig()
    if provider in ("local", "remote"):
        selected = config.api(provider, profile)
        if not selected:
            raise OcrError(tr(ERRORS["unavailable"]))
        return ProviderEngine(provider, selected, vault or SecretVault(), selected.timeout)
    if provider in ("external", "rapidocr"):
        local = getattr(config, provider)
        if not (local.program if provider == "external" else local.manifest):
            raise OcrError(tr(ERRORS["unavailable"]))
        return ProviderEngine(provider, local, vault, preferences.ocr_timeout)
    raise OcrError(tr(ERRORS["unavailable"]))
