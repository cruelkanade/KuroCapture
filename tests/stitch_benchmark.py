"""Measure row accuracy, working time, and peak RSS on deterministic pages."""

import argparse
import json
import resource
from time import perf_counter

import numpy as np

from dark_scroll_fixture import dark_list
from kurocapture.capture.stitch import ScrollState, VerticalStitcher
from selection_probe import _stats


def benchmark(height, runs):
    width, viewport = 560, 320
    measures = {"match": [], "append": [], "merge": []}
    expected_moves = appended = erroneous = missing = repeated = channel_errors = 0
    recovery = 0
    seed = np.random.default_rng(42)
    for run in range(runs):
        source = seed.integers(0, 256, (height+viewport*3, width, 3), dtype=np.uint8)
        stitcher = VerticalStitcher(source[:viewport], measured=lambda key, ms: measures[key].append(ms))
        end = height-viewport
        top = 0
        step_sizes = (3, 21, 100, 185, 225)
        while top < end:
            shift = min(end-top, step_sizes[expected_moves % len(step_sizes)])
            old_end = stitcher.height
            top += shift
            update = stitcher.feed(source[top:top+viewport])
            expected_moves += 1
            if update.state is ScrollState.APPENDED:
                appended += 1
                erroneous += update.match.shift != shift
                missing += max(0, shift - (update.height-old_end))
                repeated += max(0, update.height-old_end-shift)
        for _ in range(3):
            gap = stitcher.feed(source[top+2*viewport:top+3*viewport])
        back = stitcher.feed(source[top:top+viewport])
        recovery += gap.state is ScrollState.GAP and back.state is ScrollState.RECOVERED
        start = perf_counter()
        result = stitcher.finish()
        measures["merge"].append((perf_counter()-start)*1000)
        channel_errors += int(np.count_nonzero(result != source[:len(result)]))
        missing += max(0, height-len(result))
        repeated += max(0, len(result)-height)
        del stitcher, result, source
    return {"size": [width, height], "runs": runs, "moves": expected_moves, "appended": appended,
            "erroneous": erroneous, "recovery": recovery, "missing_rows": missing, "repeated_rows": repeated,
            "channel_errors": channel_errors, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "timings_ms": {key: _stats(values) for key, values in measures.items()}}


def benchmark_dark():
    categories = ("static", "local_motion", "no_overlap")
    summary = {category: {"correct": 0, "wrong_offsets": 0, "ms": []} for category in categories}
    for width, dense in ((760, True), (1120, False), (1920, False)):
        source = dark_list(width=width, dense=dense)
        rng = np.random.default_rng(16)
        for category in categories:
            trial = summary[category]
            jump = category == "no_overlap"
            for _ in range(45):
                top = int(rng.integers(30, 1700))
                shift = int(rng.integers(420, 650) if jump else rng.integers(9, 240))
                current = source[top+shift:top+shift+420].copy()
                if category == "local_motion":
                    current[70:119, 72:116] = (66, 112, 171)
                stitcher = VerticalStitcher(source[top:top+420])
                start = perf_counter()
                update = stitcher.feed(current)
                trial["ms"].append((perf_counter() - start)*1000)
                trial["correct"] += update.match.shift == (None if jump else shift)
                trial["wrong_offsets"] += update.match.shift is not None and (jump or update.match.shift != shift)
    for trial in summary.values():
        trial["ms"] = _stats(trial["ms"])
    return {"scenarios": summary, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def benchmark_hover():
    scenarios = {"hover_only": (0, 0), "fine_scroll": (1, 4), "scroll": (20, 84), "jump": (420, 570)}
    summary = {name: {"correct": 0, "wrong_offsets": 0, "ms": []} for name in scenarios}
    for width in (760, 1120, 1920):
        pages = [dark_list(width=width, rows=20, hovered=row) for row in range(20)]
        rng = np.random.default_rng(216)
        for name, (least, most) in scenarios.items():
            trial = summary[name]
            for attempt in range(25):
                top = int(rng.integers(30, 500))
                shift = int(rng.integers(least, most+1))
                initial = pages[top//84+1][top:top+420]
                current = pages[(top+shift)//84+2+attempt % 2][top+shift:top+shift+420]
                builder = VerticalStitcher(initial)
                begin = perf_counter()
                result = builder.feed(current)
                trial["ms"].append((perf_counter()-begin)*1000)
                expected = None if name == "jump" else shift
                trial["correct"] += result.match.shift == expected
                trial["wrong_offsets"] += result.match.shift not in (expected, None)
    for trial in summary.values():
        trial["ms"] = _stats(trial["ms"])
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--height", type=int)
    group.add_argument("--dark-list", action="store_true")
    group.add_argument("--hover-list", action="store_true")
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.hover_list:
        report = benchmark_hover()
    elif args.dark_list:
        report = benchmark_dark()
    else:
        report = benchmark(args.height, args.runs)
    print(json.dumps(report, ensure_ascii=False))
