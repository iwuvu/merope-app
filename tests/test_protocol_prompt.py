from merope import protocol


def test_prompt_prefers_2d_and_has_tour():
    for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
        assert "2D FIRST" in s and "ONLY when depth really helps" in s
        assert "GUIDED TOUR" in s and '"n":1' in s


def test_overlay_windows_are_click_through():
    from merope import fx
    from PySide6.QtCore import Qt
    assert fx.overlay_window(True) & Qt.WindowTransparentForInput
    assert not fx.overlay_window(False) & Qt.WindowTransparentForInput
