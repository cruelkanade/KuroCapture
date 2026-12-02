"""Measure row accuracy, working time, and peak RSS on deterministic pages."""

import argparse
import json
import resource

import numpy as np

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
        gap = stitcher.feed(source[top+2*viewport:top+3*viewport])
        back = stitcher.feed(source[top:top+viewport])
        recovery += gap.state is ScrollState.GAP and back.state is ScrollState.RECOVERED
        from time import perf_counter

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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.height, args.runs), ensure_ascii=False))
