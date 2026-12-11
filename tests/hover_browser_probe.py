"""Measure scrolling and Hover on controlled or public pages in an isolated GNOME/X11 session."""

import argparse
from functools import partial
import importlib.util
import json
from pathlib import Path
from socket import socket
import subprocess
import sys
import tempfile
from time import perf_counter
from urllib.request import Request, urlopen

import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.stitch import ScrollState, VerticalStitcher, _agreement, estimate_shift
from kurocapture.geometry import PixelRect
from gnome_probe import Keys, assert_isolated
from scroll_probe import wait_for


def browser_request(port, route, method="GET", data=None):
    body = None if data is None else json.dumps(data).encode()
    request = Request(f"http://127.0.0.1:{port}{route}", data=body, method=method,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as result:
        return json.load(result)["value"]


def synthetic_page(path):
    definitions = """
        html { background: #101822; font-family: sans-serif; color: #dce5ef; }
        main { margin: 20px; width: min(940px, 90vw); height: 420px; overflow-y: scroll;
               scrollbar-width: none; background: #101822; }
        article { box-sizing: border-box; height: 84px; border-bottom: 1px solid #354050;
                  padding: 8px 26px; position: relative; }
        article:hover { background: #303b48; }
        article::after { content: ''; position: absolute; left: 50%; bottom: 5px;
                         width: 18px; height: 5px; background: #b0704d; }
        b { color: #8dbffc; font-size: 15px; }
        p { margin: 5px 0; font-size: 13px; }
        small { color: #a7b2c2; }
        aside { position: absolute; right: 24px; top: 16px; border: 1px solid #536275; border-radius: 6px;
                padding: 5px 18px; font-size: 13px; }
    """
    rows = (f"<article><b>demo/repository-{(1297 + 1373*i) % 9919:04}</b>"
            "<p>Synthetic package for rendering tests</p>"
            "<small>● TypeScript · MIT license · Updated recently</small><aside>☆ Star</aside></article>"
            for i in range(52))
    path.write_text('<meta charset="utf-8"><title>KuroCapture controlled Hover probe</title>'
                    f'<style>{definitions}</style><main>{"".join(rows)}</main>', encoding="utf-8")


def leave_overview():
    keys = Keys()
    try:
        # A fresh GNOME session may display the browser as a scaled overview thumbnail.
        keys.press("Escape")
        QTest.qWait(550)
    finally:
        keys.close()


def public_list(sampler, script, hover, settle, baseline):
    position = """
        const list = document.querySelector('[data-listview-component="items-list"]');
        if (!list) return null;
        let scroller = list.parentElement;
        while (scroller && !(scroller.scrollHeight > scroller.clientHeight + 20 &&
                             ['auto', 'scroll'].includes(getComputedStyle(scroller).overflowY))) {
            scroller = scroller.parentElement;
        }
        scroller ??= document.scrollingElement;
    """
    assert script(position + "return true;"), "Public repository list did not load"
    script(position + "scroller.scrollTop += list.getBoundingClientRect().top - 100;")
    settle()
    x, y, width, height, dpr, inner_x, inner_y, origin = script(position + """
        const rect = list.getBoundingClientRect();
        const y = Math.max(100, Math.ceil(rect.top));
        return [Math.ceil(rect.left)+3, y, Math.floor(rect.width)-6, Math.min(390, innerHeight-y-20),
                devicePixelRatio, mozInnerScreenX, mozInnerScreenY, scroller.scrollTop];
    """)
    assert width > 200 and height > 200
    left, top = round((inner_x+x)*dpr), round((inner_y+y)*dpr)
    area = PixelRect(left, top, left+round(width*dpr), top+round(height*dpr))
    hover(4, 4)
    settle()
    initial = sampler.grab_region(area).pixels
    trace = []
    builder = VerticalStitcher(initial, diagnostics=trace.append)
    old_previous = initial
    before = 0
    steps = []
    expected = [initial]
    for offset, pointer_y in ((0, 40), (0, 152), (1, 152), (3, 152), (26, 152), (71, 152),
                              (119, 152), (178, 152), (241, 252), (770, 252), (241, 252)):
        actual = script(position + "scroller.scrollTop = arguments[0]; return scroller.scrollTop;", origin+offset) - origin
        hover(x+width//2, y+pointer_y)
        settle()
        QTest.qWait(140)
        frame = sampler.grab_region(area).pixels
        trace.clear()
        started = perf_counter()
        result = builder.feed(frame)
        duration = (perf_counter()-started)*1000
        old = None if baseline is None else baseline.estimate_shift(old_previous, frame)
        candidates = sorted(trace, key=lambda item: item.get("score") or item.get("pixels") or 0, reverse=True)[:4]
        steps.append({"scroll": actual, "pair_delta": round((actual-before)*dpr), "state": result.state.name,
                      "shift": result.match.shift, "reason": result.match.reason, "height": result.height,
                      "prior_shift": None if old is None else old.shift,
                      "prior_reason": None if old is None else old.reason, "ms": round(duration, 2),
                      "candidates": [{key: round(value, 4) if type(value) is float else value
                                      for key, value in item.items()} for item in candidates]})
        if offset == 770:
            states = [result.state.name, builder.feed(frame).state.name, builder.feed(frame).state.name]
            steps[-1]["retries"] = states
            assert states == ["CHECKING", "CHECKING", "GAP"], steps[-1]
        elif before == 770:
            assert (result.state, result.match.shift) == (ScrollState.RECOVERED, 0), steps[-1]
        else:
            delta = round((actual-before)*dpr)
            wanted = ScrollState.APPENDED if delta else ScrollState.WAITING
            assert (result.state, result.match.shift) == (wanted, delta), steps[-1]
            if delta:
                expected.append(frame[-delta:])
        before, old_previous = actual, frame
    assert np.array_equal(builder.finish(), np.concatenate(expected)), "Result did not preserve the original accepted rows"
    return {"fixture": "public GitHub repository list", "size_px": [area.width, area.height],
            "accepted_height": builder.height, "exact_accepted_rows": True, "steps": steps}


def run(sampler, browser, directory, baseline, browser_request, github=False):
    prefs = {"general.smoothScroll": False, "browser.shell.checkDefaultBrowser": False,
             "layout.css.devPixelsPerPx": "1.0", "layout.css.prefers-color-scheme.content-override": 0}
    if not github:
        prefs.update({"network.proxy.type": 1, "network.proxy.http": "127.0.0.1", "network.proxy.http_port": 9,
                      "network.proxy.ssl": "127.0.0.1", "network.proxy.ssl_port": 9})
    session = browser_request("/session", "POST", {"capabilities": {"alwaysMatch": {
        "browserName": "firefox", "moz:firefoxOptions": {"binary": str(browser), "prefs": prefs}}}})["sessionId"]
    route = f"/session/{session}"

    def script(code, *args):
        return browser_request(route+"/execute/sync", "POST", {"script": code, "args": args})

    def hover(x, y):
        browser_request(route+"/actions", "POST", {"actions": [
            {"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"},
             "actions": [{"type": "pointerMove", "duration": 0, "x": x, "y": y, "origin": "viewport"}]}]})

    def scroll(offset):
        return script("const view = document.querySelector('main'); view.scrollTop = arguments[0]; return view.scrollTop;",
                      offset)

    def settle():
        browser_request(route+"/execute/async", "POST", {"script":
            "const done = arguments[arguments.length - 1]; requestAnimationFrame(() => requestAnimationFrame(done));",
            "args": []})

    try:
        browser_request(route+"/window/rect", "POST", {"x": 70, "y": 65, "width": 1140, "height": 680})
        if github:
            browser_request(route+"/url", "POST", {"url": "https://github.com/orgs/psf/repositories"})
            leave_overview()
            wait_for(lambda: script("return Boolean(document.querySelector('[data-listview-component=items-list]'));"),
                     seconds=8)
            return public_list(sampler, script, hover, settle, baseline)
        page = directory / "hover.html"
        synthetic_page(page)
        browser_request(route+"/url", "POST", {"url": page.as_uri()})
        leave_overview()
        left, top, width, height, dpr, inner_x, inner_y = script("""
            const r = document.querySelector('main').getBoundingClientRect();
            return [r.left, r.top, r.width, r.height, devicePixelRatio, mozInnerScreenX, mozInnerScreenY];
        """)
        x, y = round((inner_x+left)*dpr), round((inner_y+top)*dpr)
        area = PixelRect(x, y, x+round(width*dpr), y+round(height*dpr))
        marker_pattern = None
        marker_x = None

        def markers(pixels):
            blue, green, red = np.moveaxis(pixels, -1, 0).astype(np.int16)
            return (red > 122) & (red-green > 34) & (green-blue > 18)

        def capture(bg, offset=0):
            settle()
            current = None
            sample_y = 20 if bg is None else bg
            color = (34, 24, 16) if bg is None else (72, 59, 48)
            expected_markers = None if marker_pattern is None else np.roll(marker_pattern, -round(offset*dpr))

            def painted():
                nonlocal current
                current = sampler.grab_region(area).pixels
                # The fixed-shape marker proves the compositor has presented the new offset.
                return (np.array_equal(current[sample_y, area.width//2], color) and
                        (expected_markers is None or np.array_equal(markers(current[:, marker_x]), expected_markers)))

            try:
                wait_for(painted)
            except AssertionError as error:
                pixel = current[sample_y, area.width//2].tolist()
                seen = None if marker_x is None else np.flatnonzero(markers(current[:, marker_x])).tolist()
                expected = None if expected_markers is None else np.flatnonzero(expected_markers).tolist()
                dom_offset = script("return document.querySelector('main').scrollTop;")
                raise AssertionError(f"Browser position {area}, DPR {dpr}, sample {pixel}, expected {color}, "
                                     f"scroll offset {offset}, DOM {dom_offset}, marker rows {seen}, expected {expected}") from error
            return current

        hover(6, 6)
        first = capture(None)
        marks = markers(first)
        marker_x = int(np.argmax(marks.sum(axis=0)))
        marker_pattern = marks[:, marker_x]
        assert np.count_nonzero(marker_pattern) >= 10
        assert np.array_equal(marker_pattern, np.roll(marker_pattern, round(84*dpr))), "Browser must be unscaled"
        hover(round(left+40), round(top+26))
        hovered = capture(round(26*dpr))
        first_match = VerticalStitcher(first).feed(hovered)
        reverse = VerticalStitcher(hovered).feed(first)
        report = {"browser": "Firefox", "size_px": [area.width, area.height], "dpr": dpr,
                  "hover_changed_px": int(np.count_nonzero(np.any(first != hovered, axis=2))),
                  "first_agreement": _agreement(first, hovered),
                  "on_entry": [first_match.state.name, first_match.match.reason],
                  "exit_hover": [reverse.state.name, reverse.match.reason]}
        if baseline is not None:
            old_entry = baseline.VerticalStitcher(first).feed(hovered)
            old_exit = baseline.VerticalStitcher(hovered).feed(first)
            report.update(baseline_entry=[old_entry.state.name, old_entry.match.reason],
                          baseline_exit=[old_exit.state.name, old_exit.match.reason])

        builder = VerticalStitcher(hovered)
        timings = []
        before = 0
        hover_row = 0
        expected = [hovered]
        for offset, row in ((0, 1), (0, 3), (0, 0), (0, 0), (1, 0), (3, 0), (46, 0), (93, 1), (151, 2)):
            actual = scroll(offset)
            if row != hover_row:
                hover(round(left+40), round(top+26+row*84))
                hover_row = row
            current = capture(round((26+row*84)*dpr), actual)
            started = perf_counter()
            update = builder.feed(current)
            timings.append((perf_counter()-started)*1000)
            expected_shift = round((actual-before)*dpr)
            expected_state = ScrollState.APPENDED if expected_shift else ScrollState.WAITING
            assert (update.state, update.match.shift) == (expected_state, expected_shift), (offset, row, update.match)
            if expected_shift:
                assert np.array_equal(update.added, current[-expected_shift:])
                expected.append(current[-expected_shift:])
            before = actual
        jump = scroll(812)
        assert jump == 812
        current = capture(round((26+2*84)*dpr), jump)
        for _ in range(3):
            rejected = builder.feed(current)
        assert rejected.state is ScrollState.GAP
        assert np.array_equal(builder.finish(partial=True), np.concatenate(expected))
        report.update(first_correct=first_match.state is ScrollState.WAITING,
                      reverse_correct=reverse.state is ScrollState.WAITING, verified_steps=len(timings),
                      wrong_offsets=0, jump_reason=rejected.match.reason, final_height=builder.height,
                      mean_ms=round(float(np.mean(timings)), 2), p95_ms=round(float(np.percentile(timings, 95)), 2))
        assert report["first_correct"] and report["reverse_correct"]
        return report
    finally:
        browser_request(route, "DELETE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser-bin-dir", required=True, type=Path)
    parser.add_argument("--baseline-stitch", type=Path)
    parser.add_argument("--github", action="store_true", help="Use the public PSF repository list")
    args = parser.parse_args()
    assert_isolated()
    app = QApplication(["kurocapture-hover-probe", "-platform", "xcb"])
    baseline = None
    if args.baseline_stitch is not None:
        spec = importlib.util.spec_from_file_location("kurocapture.capture._previous_stitch", args.baseline_stitch)
        baseline = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = baseline
        spec.loader.exec_module(baseline)
    with tempfile.TemporaryDirectory() as work, CaptureSession() as sampler:
        with socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        request = partial(browser_request, port)
        with subprocess.Popen([str(args.browser_bin_dir / "geckodriver"), "--host", "127.0.0.1", "--port", str(port)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as driver:
            try:
                def ready():
                    assert driver.poll() is None, "The isolated WebDriver process exited"
                    try:
                        return request("/status")["ready"]
                    except OSError:
                        return False

                wait_for(ready)
                print(json.dumps(run(sampler, args.browser_bin_dir / "firefox", Path(work), baseline, request, args.github),
                                 ensure_ascii=False))
            finally:
                driver.terminate()
