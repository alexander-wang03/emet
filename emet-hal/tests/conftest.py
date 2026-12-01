"""What every HAL test may assume about its surroundings.

**No device and no network.** The HAL is where the microphone and the
speaker live, so its tests are where a real stream is easiest to open by
mistake. The hardware guard every suite loads (0.5.7-D10 (a)) fails a test
that opens a sound device stream, save in `test_audio_virtual.py`, which
plays into the virtual card in the `sound` job alone, and a test that
connects off this machine. Device queries, such as listing what PortAudio
sees, pass.

**No real keyword model.** The sherpa-onnx wake engine looks for its model
in `$XDG_DATA_HOME/emet/wake` and `/etc/emet/wake`. A developer who fetched
the model would otherwise make a "no model" test find it and fail, as the
Pi's Piper voice once did to a provider test (2026-09-24); every test that
starts the plugin hands it a fake library, so none loads the model. Both
places point into each test's own folder.
"""

from __future__ import annotations

import pytest


# ------------------------------------------------------- the model guard


@pytest.fixture(autouse=True)
def no_developer_keyword_models(monkeypatch, tmp_path):
    """Both places the keyword model is looked for are inside the test's own folder."""
    from emet_hal import sherpa_onnx_wake

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "user-data"))
    monkeypatch.setattr(sherpa_onnx_wake, "SYSTEM_MODELS", tmp_path / "machine-models")


# --------------------------------------------------------- the hardware guard


def _hardware_guard():
    """Load `tools/hardware_guard.py` once by path, the first one found
    walking up from this folder, and put its wrappers in place (0.5.7-D10
    (a)). A tree without one fails the collection, naming the file."""
    import importlib.util
    import sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    for folder in (here, *here.parents):
        path = folder / "tools" / "hardware_guard.py"
        if path.is_file():
            module = sys.modules.get("emet_hardware_guard")
            if module is None:
                spec = importlib.util.spec_from_file_location("emet_hardware_guard", path)
                module = importlib.util.module_from_spec(spec)
                sys.modules["emet_hardware_guard"] = module
                spec.loader.exec_module(module)
            module.install()
            return module
    raise RuntimeError(f"no tools/hardware_guard.py in {here} or any folder above it: every suite loads the "
                       f"hardware guard (0.5.7-D10 (a)), and these tests do not run without it")


#: Autouse: no test opens a sound device stream or connects off this machine.
hardware_guard = _hardware_guard().hardware_guard
