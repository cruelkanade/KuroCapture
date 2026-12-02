"""Protocol and privacy checks, using a local mock server and controlled images."""

import base64
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
from threading import Event, Thread

import cv2
import numpy as np
import pytest
from PySide6.QtTest import QTest

from kurocapture.annotation.document import Annotation, Style
from kurocapture.preferences import Preferences
from kurocapture.services.ocr import OcrCancelled, OcrError, OcrTimeout
from kurocapture.services.ocr_config import ApiProfile, LocalOcrConfig, OcrConfig, OcrConfigStore, api_base
from kurocapture.services.ocr_providers import ProviderEngine, SecretVault, make_engine, rapid_manifest
from kurocapture.ui.images import bgr_from_image, image_from_bgr
from kurocapture.ui.ocr_dialog import OcrDialog
from kurocapture.ui.ocr_settings import sample_image
from test_output import redacted


@pytest.fixture
def server():
    received, entered, release = [], Event(), Event()

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self._respond()

        def do_POST(self):
            self._respond()

        def _respond(self):
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))) if self.command == "POST" else {}
            received.append((self.command, self.path, self.headers.get("Authorization"), request))
            payload = {"choices": [{"message": {"content": "first\nsecond"}, "finish_reason": "stop"}]}
            status = 200
            if "/redirect/" in self.path:
                status = 302
            elif "/invalid/" in self.path:
                payload = {"unexpected": True}
            elif "/slow/" in self.path:
                entered.set()
                release.wait(timeout=5)
            elif "/limited/" in self.path:
                status = 429
            elif self.command == "GET":
                payload = {"data": [{"id": "test-vision"}]}
            data = json.dumps(payload).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "http://127.0.0.1/other-service")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    thread = Thread(target=http.serve_forever, daemon=True)
    try:
        yield http, thread, received, entered, release
    finally:
        release.set()
        if thread.is_alive():
            http.shutdown()
            thread.join()
        http.server_close()


def make_vision(server, mode="v1", kind="local", *, timeout=4, ssl_context=None):
    http, thread, *_ = server
    if ssl_context:
        http.socket = ssl_context.wrap_socket(http.socket, server_side=True)
    thread.start()
    scheme = "https" if ssl_context else "http"
    profile = ApiProfile("Mock", kind, f"{scheme}://127.0.0.1:{http.server_port}/{mode}", "test-vision", timeout)
    vault = SecretVault()
    vault._session[profile.credential_id] = "synthetic-token"
    return ProviderEngine(kind, profile, vault, timeout)


def test_local_mock_receives_only_redacted_native_pixels(server, qt_app):
    context, view = redacted(qt_app, "brush")
    engine = make_vision(server)
    try:
        assert engine.probe().result(6)["model_listed"]
        final = bgr_from_image(view.composed())
        result = engine.recognize(final).result(6)
        assert result.text == "first\nsecond" and not result.words and result.confidence is None
        method, path, auth, payload = server[2][-1]
        assert (method, path, auth) == ("POST", "/v1/chat/completions", "Bearer synthetic-token")
        assert payload["model"] == "test-vision" and payload["stream"] is False
        image = payload["messages"][0]["content"][1]["image_url"]["url"]
        assert image.startswith("data:image/png;base64,")
        actual = cv2.imdecode(np.frombuffer(base64.b64decode(image.split(",", 1)[1]), np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(actual, final)
        assert tuple(actual[10, 10]) == (0, 0, 0)
    finally:
        engine.close()
        context.close()


@pytest.mark.parametrize("route", ["redirect", "invalid", "limited"])
def test_failed_http_has_no_retry_or_redirect(server, route):
    engine = make_vision(server, route)
    try:
        with pytest.raises(OcrError):
            engine.recognize(np.zeros((12, 14, 3), np.uint8)).result(6)
        assert len(server[2]) == 1
    finally:
        engine.close()


@pytest.mark.parametrize("cancel", [True, False])
def test_network_cancellation_and_timeout_reap_worker(server, cancel):
    engine = make_vision(server, "slow", timeout=1)
    try:
        future = engine.recognize(np.zeros((12, 14, 3), np.uint8))
        assert server[3].wait(2)
        if cancel:
            engine.cancel()
        with pytest.raises(OcrCancelled if cancel else OcrTimeout):
            future.result(4)
        assert len(server[2]) == 1
    finally:
        engine.close()


@pytest.mark.skipif(not shutil.which("openssl"), reason="requires OpenSSL for a temporary CA")
def test_remote_protocol_requires_valid_https(server, tmp_path, monkeypatch):
    cert, key = tmp_path/"ca.pem", tmp_path/"key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    engine = make_vision(server, kind="remote", ssl_context=context)
    try:
        image = np.zeros((12, 14, 3), np.uint8)
        with pytest.raises(OcrError):
            engine.recognize(image).result(6)
        assert not server[2]
        monkeypatch.setenv("SSL_CERT_FILE", str(cert))
        assert engine.recognize(image).result(6).provider == "remote"
        assert server[2][-1][2] == "Bearer synthetic-token"
    finally:
        engine.close()


@pytest.mark.parametrize("url,kind", [("http://nonlocal.test/v1", "local"), ("http://127.0.0.1", "remote"),
                                      ("https://user:pass@server/v1", "remote"), ("https://server/v1?q=key", "remote")])
def test_profile_disallows_unsafe_endpoint(url, kind):
    with pytest.raises(ValueError):
        api_base(url, kind)


def test_profile_store_and_session_secret_are_separate(tmp_path, monkeypatch):
    disk = tmp_path/"ocr.json"
    store = OcrConfigStore(disk)
    p = ApiProfile("First", "local", "http://127.0.0.1:8000/v1", "model-a")
    q = ApiProfile("Second", "remote", "https://example.test/v1", "model-b")
    vault = SecretVault()

    def unavailable(*_args, **_kwargs):
        raise OcrError("No desktop service")

    monkeypatch.setattr(vault, "_call", unavailable)
    assert not vault.set(p, "session-token")
    store.save(OcrConfig((p, q), p.uid, q.uid))
    assert OcrConfigStore(disk).current.api("remote") == q
    assert "session-token" not in disk.read_text()
    assert disk.stat().st_mode & 0o777 == 0o600
    from time import perf_counter
    assert vault.get(p, Event(), perf_counter()+1) == "session-token"
    moved = replace(p, base_url="http://127.0.0.1:8001/v1")
    assert vault.get(moved, Event(), perf_counter()+1) == ""
    with pytest.raises(OcrError):
        vault.delete(p)
    assert vault.get(p, Event(), perf_counter()+1) == ""


def test_keyring_preferred_and_bound_to_base_url(monkeypatch):
    vault = SecretVault()
    keys = {}

    def service(action, profile, key="", **_kwargs):
        if action == "set":
            keys[profile.credential_id] = key
        elif action == "clear":
            keys.pop(profile.credential_id, None)
        return {"key": keys.get(profile.credential_id, "")}

    monkeypatch.setattr(vault, "_call", service)
    profile = ApiProfile("Local", "local", "http://localhost:9000/v1", "some-model")
    assert vault.set(profile, "fake-key")
    assert not vault._session
    vault.delete(profile)
    assert not keys


def test_external_adapter_uses_private_environment_and_preserves_input(tmp_path):
    program = tmp_path/"adapter path.py"
    program.write_text("""
import sys, json, base64
request=json.load(sys.stdin)
assert request["schema"] == 1 and request["parameters"] == {"language":"english"}
if request["action"] == "recognize":
    assert base64.b64decode(request["image"]).startswith(bytes([137])+b"PNG")
print(json.dumps({"ok": True, "text": "test row", "words": [
    {"text": "test", "bounds": [2, 1, 12, 8], "confidence": 80}]}))
""")
    config = OcrConfig(external=LocalOcrConfig(program=str(program), python=sys.executable,
                                              parameters='{"language":"english"}'))
    engine = make_engine("external", Preferences(), config)
    try:
        assert engine.probe().result(5)["ok"]
        image = np.full((20, 32, 3), 140, np.uint8)
        result = engine.recognize(image).result(5)
        assert result.text == "test row" and result.confidence == 80
        assert np.all(image == 140)
    finally:
        engine.close()


def test_rapid_manifest_checks_paths_and_optional_environment(tmp_path):
    with pytest.raises(OcrError):
        make_engine("rapidocr", Preferences())
    root = tmp_path/"models"
    root.mkdir()
    manifest = root/"manifest.json"
    files = {"det": "det.onnx", "rec": "rec.onnx", "cls": "cls.onnx", "dictionary": "characters.txt"}
    manifest.write_text(json.dumps(files))
    cfg = LocalOcrConfig(directory=str(root), manifest=str(manifest), python=sys.executable)
    with pytest.raises(OcrError):
        rapid_manifest(cfg)
    for name in files.values():
        (root/name).write_text("only-a-test")
    assert rapid_manifest(cfg)["rec"].endswith("rec.onnx")
    engine = make_engine("rapidocr", Preferences(), OcrConfig(rapidocr=cfg))
    try:
        with pytest.raises(OcrError):
            engine.probe().result(8)
    finally:
        engine.close()
    manifest.write_text(json.dumps({**files, "det": "../det.onnx"}))
    (tmp_path/"det.onnx").write_text("test")
    with pytest.raises(OcrError):
        rapid_manifest(cfg)


def test_dialog_does_not_send_without_consent_and_can_cancel(server, qt_app, monkeypatch):
    http, thread, received, entered, _release = server
    thread.start()
    p = ApiProfile("Test local", "local", f"http://127.0.0.1:{http.server_port}/slow", "test-vision")
    no = []
    dialog = OcrDialog(qt_app, image_from_bgr(sample_image()), replace(Preferences(), ocr_provider="local"),
                       OcrConfig((p,), p.uid), SecretVault())
    try:
        monkeypatch.setattr("kurocapture.ui.ocr_dialog.approved_network", lambda *_args, **_kw: no.append(True) and True)
        dialog._start()
        assert no == [True] and not received
        monkeypatch.setattr("kurocapture.ui.ocr_dialog.approved_network", lambda *_args, **_kw: True)
        qt_app_temp_vault = dialog.vault
        qt_app_temp_vault._session[p.credential_id] = ""
        dialog._start()
        assert dialog._pending and entered.wait(1.5)
        dialog._cancel()
        for _ in range(50):
            QTest.qWait(20)
            if not dialog._pending:
                break
        assert not dialog._pending and dialog.recognize.isEnabled()
    finally:
        dialog.shutdown()


def test_rapid_cpu_initialization_uses_explicit_models_and_normalizes_output(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from time import perf_counter

    from kurocapture.services import ocr_worker
    from kurocapture.services.ocr_providers import normalize, png_payload

    dictionary = tmp_path/"dictionary.txt"
    dictionary.write_text("A\n")
    config = {"det": "model-det.onnx", "rec": "model-rec.onnx", "cls": "model-cls.onnx",
              "dictionary": str(dictionary), "rec_shape": [3, 48, 320], "use_cls": True, "device": "auto"}
    loaded = []
    telemetry_disabled = []

    class Session:
        def __init__(self, path, sess_options, providers):
            assert sess_options.intra_op_num_threads == 2 and providers == ["CPUExecutionProvider"]
            self.stage = path[6:9]
            loaded.append(self.stage)

        def get_inputs(self):
            return [SimpleNamespace(type="tensor(float)", shape=[1, 3, None, None])]

        def get_outputs(self):
            return [SimpleNamespace(shape={"det": [1, 1, None, None], "rec": [1, 20, 3], "cls": [1, 2]}[self.stage])]

    class Model:
        def __init__(self, params):
            assert params["Rec.rec_keys_path"] == str(dictionary)
            assert params["Cls.model_path"] == config["cls"]
            assert params["EngineConfig.onnxruntime.use_cuda"] is False

        def __call__(self, image, *, use_cls):
            assert image.shape == (10, 15, 3) and use_cls
            return SimpleNamespace(boxes=[[(1, 2), (7, 2), (7, 6), (1, 6)]], txts=["A"], scores=[.92])

    monkeypatch.setattr(ocr_worker, "version", lambda _name: "3.4.5")
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        SessionOptions=SimpleNamespace, InferenceSession=Session, get_available_providers=lambda: ["CPUExecutionProvider"],
        disable_telemetry_events=lambda: telemetry_disabled.append(True)))
    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(
        EngineType=SimpleNamespace(ONNXRUNTIME="ort"), RapidOCR=Model))
    image = np.zeros((10, 15, 3), np.uint8)
    started = perf_counter()
    reply = ocr_worker.rapidocr({"action": "recognize", "config": config, "image": png_payload(image)})
    result = normalize(reply, image.shape[:2], started, "rapidocr")
    assert loaded == ["det", "rec", "cls"]
    assert telemetry_disabled == [True]
    assert result.text == "A" and result.confidence == 92 and result.load_ms is not None
    with pytest.raises(ocr_worker.WorkerError, match="gpu"):
        ocr_worker.rapidocr({"action": "probe", "config": {**config, "device": "gpu"}})


def test_external_adapter_cancellation_kills_running_group(tmp_path):
    import os
    from time import sleep

    marker = tmp_path/"worker-pid"
    program = tmp_path/"wait.py"
    program.write_text("""
import json, os, sys, time
args = json.load(sys.stdin)["parameters"]
with open(args["marker"], "w", encoding="utf-8") as file:
    file.write(str(os.getpid()))
time.sleep(30)
""")
    config = OcrConfig(external=LocalOcrConfig(program=str(program), python=sys.executable,
                                              parameters=json.dumps({"marker": str(marker)})))
    engine = make_engine("external", Preferences(), config)
    try:
        job = engine.recognize(np.zeros((12, 14, 3), np.uint8))
        for _ in range(50):
            if marker.exists() and marker.stat().st_size:
                break
            sleep(.02)
        pid = int(marker.read_text())
        engine.cancel()
        with pytest.raises(OcrCancelled):
            job.result(4)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    finally:
        engine.close()
