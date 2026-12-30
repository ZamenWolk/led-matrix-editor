"""Run firmware/esp32/hub75/hub75_playlist.h on the host (ESPHome / ESP-IDF stubbed) and check that the
frames it shows match the reference play order in encoding.py, including the flash save and reload.

Needs a C++17 compiler (c++ / g++ / clang++); the tests are skipped without one."""

import itertools
import shutil
import subprocess
from pathlib import Path

import pytest

from led_playlist_core import encoding

ROOT = Path(__file__).parent.parent
HEADER_DIR = ROOT / "firmware" / "esp32" / "hub75"
HARNESS = ROOT / "tests" / "firmware" / "harness.cpp"
STUBS = ROOT / "tests" / "firmware" / "stubs"
W, H = 128, 64
mk = encoding.make_flags


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    cxx = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if cxx is None:
        pytest.skip("no C++ compiler")
    exe = tmp_path_factory.mktemp("fw") / "harness"
    cmd = [cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(STUBS), "-I", str(HEADER_DIR), str(HARNESS), "-o", str(exe)]
    done = subprocess.run(cmd, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return exe


def _run(harness, tmp_path, flags, mode="play", ms=50):
    paths = []
    for i, word in enumerate(flags):
        pixel = bytes([i * 20 + 10, 0x55]) * (W * H)  # a different solid colour per frame
        enc, payload = encoding.encode_pixels(pixel)
        msg = encoding.build_message(
            encoding=enc, payload=payload, version=0xC0FFEE, index=i, count=len(flags),
            duration_ms=ms, width=W, height=H, flags=word,
        )
        path = tmp_path / f"f{i}.bin"
        path.write_bytes(msg)
        paths.append(str(path))
    done = subprocess.run([str(harness), mode, *paths], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.split()
    assert lines[0] == "ACTIVE", done.stdout
    return [int(x) for x in lines[2:]], done.stderr


def _expected(order, n):
    return list(itertools.islice(itertools.cycle(order), n))


SHEET = [mk(True, False), 0, 0, mk(False, True, 3), 0, mk(True, False), mk(False, True, 5)]


@pytest.mark.parametrize(
    "flags",
    [
        pytest.param(SHEET, id="sheet-example"),
        pytest.param([0, 0, 0], id="no-groups"),
        pytest.param([0, mk(True, True, 4), 0], id="one-frame-group"),
        pytest.param([mk(True, False), 0, mk(False, True, 2)], id="group-is-the-whole-playlist"),
        pytest.param([mk(True, False), mk(False, True, 255), 0], id="max-repeat"),
        pytest.param([0, mk(True, False), mk(False, True, 2)], id="group-at-the-end"),
        pytest.param([mk(True, False), mk(False, True, 2), mk(True, False), mk(False, True, 3)], id="back-to-back"),
    ],
)
@pytest.mark.parametrize("mode", ["play", "flash"])
def test_playback_matches_reference(harness, tmp_path, flags, mode):
    trace, _ = _run(harness, tmp_path, flags, mode)
    order = encoding.play_order(flags)
    assert len(trace) > len(order)  # more than a full pass was observed
    assert trace == _expected(order, len(trace))


@pytest.mark.parametrize(
    "flags",
    [
        [mk(True, False), 0, 0],  # never closed
        [0, mk(False, True, 3), 0],  # ends without a start
        [mk(True, False), mk(True, False), mk(False, True, 2)],  # nested
        [mk(True, False), mk(False, True, 1)],  # repeat below 2
        [0, 0x0300, 0],  # count on a frame that ends nothing
    ],
)
def test_malformed_groups_play_as_plain_frames(harness, tmp_path, flags):
    trace, log = _run(harness, tmp_path, flags)
    assert "malformed repeat groups" in log
    assert trace == _expected(list(range(len(flags))), len(trace))


def _playlist(tmp_path, name, version, count):
    """Frame files of a playlist of raw (incompressible, 16 KiB) frames."""
    paths = []
    for i in range(count):
        pixels = b"".join(((n + i) % 65536).to_bytes(2, "big") for n in range(W * H))
        msg = encoding.build_message(
            encoding=encoding.ENC_RAW, payload=pixels, version=version, index=i, count=count,
            duration_ms=50, width=W, height=H,
        )
        path = tmp_path / f"{name}{i}.bin"
        path.write_bytes(msg)
        paths.append(str(path))
    return paths


def _swap(harness, budget_frames, old, new):
    args = [str(harness), "swap", str(budget_frames * W * H * 2), str(len(old)), *old, *new]
    done = subprocess.run(args, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    return dict(item.split("=") for item in done.stdout.split()), done.stderr


def test_old_playlist_stays_while_the_new_one_fits_beside_it(harness, tmp_path):
    state, _ = _swap(harness, 6, _playlist(tmp_path, "a", 0xA, 3), _playlist(tmp_path, "b", 0xB, 3))
    assert state == {"version": "B", "frames": "3", "loading": "0", "activations": "1", "loading_redraws": "0"}


def test_old_playlist_is_dropped_when_the_new_one_does_not_fit_beside_it(harness, tmp_path):
    state, _ = _swap(harness, 4, _playlist(tmp_path, "a", 0xA, 3), _playlist(tmp_path, "b", 0xB, 3))
    assert state == {"version": "B", "frames": "3", "loading": "0", "activations": "1", "loading_redraws": "1"}


def test_saved_playlist_comes_back_when_the_new_one_is_too_big(harness, tmp_path):
    new = _playlist(tmp_path, "b", 0xB, 4)
    state, log = _swap(harness, 2, _playlist(tmp_path, "a", 0xA, 2), new)
    assert state["version"] == "A" and state["frames"] == "2" and state["loading"] == "0"
    assert log.count("does not fit") == 1  # the rest of the rejected playlist is ignored


def test_resend_of_a_rejected_playlist_is_tried_again(harness, tmp_path):
    new = _playlist(tmp_path, "b", 0xB, 3)
    state, log = _swap(harness, 2, _playlist(tmp_path, "a", 0xA, 2), new + new)
    assert state["version"] == "A"
    assert log.count("does not fit") == 2
