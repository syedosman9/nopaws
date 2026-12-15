import logging

from nopaws import catwin
from nopaws.catwin import CatModel, anchor, bubble_text


def test_bubble_text_with_camera_is_the_exact_two_lines():
    assert bubble_text(True) == "Hey! Paws off!\n📸 Smile, you're on camera."


def test_bubble_text_without_camera():
    assert bubble_text(False) == "Hey! Paws off!"


def test_anchor_is_top_right_of_workarea():
    assert anchor((0, 0, 1920, 1050), 420, 320) == (1476, 0)


def test_anchor_respects_workarea_offset():
    # second monitor to the right, top panel 32 px
    assert anchor((1920, 32, 2560, 1408), 420, 320, margin=10) == (1920 + 2560 - 420 - 10, 32)


def test_model_sequence():
    m = CatModel()
    poses = [m.apply({"state": s}) for s in ("frozen", "touched", "quiet", "unfrozen")]
    assert poses == ["peek", "jump", "peek", "hidden"]


def test_model_starts_hidden_and_remembers_camera():
    m = CatModel()
    assert m.pose == "hidden"
    assert m.camera is False
    m.apply({"state": "frozen", "camera": True})
    assert m.camera is True
    m.apply({"state": "frozen", "camera": False})
    assert m.camera is False


def test_model_touched_while_hidden_jumps_and_takes_camera():
    # a cat that connects mid-lock only sees the last line
    m = CatModel()
    assert m.apply({"state": "touched", "camera": True}) == "jump"
    assert m.camera is True


def test_model_quiet_while_hidden_peeks_and_takes_camera():
    m = CatModel()
    assert m.apply({"state": "quiet", "camera": True}) == "peek"
    assert m.camera is True
    m.apply({"state": "touched", "camera": False})
    assert m.camera is False


def test_model_keeps_camera_when_payload_has_none():
    m = CatModel()
    m.apply({"state": "frozen", "camera": True})
    m.apply({"state": "touched"})
    assert m.camera is True


def test_model_ignores_unknown_and_malformed_events():
    m = CatModel()
    m.apply({"state": "frozen"})
    assert m.apply({"state": "dancing"}) == "peek"
    assert m.apply({}) == "peek"
    assert m.apply({"state": "frozen", "camera": "yes"}) == "peek"
    assert m.camera is False  # only a real bool counts


def test_main_exits_1_and_names_missing_frames(tmp_path, caplog):
    (tmp_path / "watch.webp").write_bytes(b"x")
    with caplog.at_level(logging.ERROR, logger="nopaws.catwin"):
        assert catwin.main(str(tmp_path / "events.sock"), art_dir=tmp_path) == 1
    text = caplog.text
    assert "duck.webp" in text and "blink.webp" in text
    assert "watch.webp" not in text


def test_frames_are_the_nine_poses():
    assert catwin.FRAMES == (
        "watch", "blink", "alert", "hiss", "point", "camera", "smug", "bye", "duck",
    )


def test_tween_reaches_target_and_stops():
    t = catwin.Tween(0.0)
    t.to(10.0, 1.0, catwin.ease_out_cubic, now=100.0)
    assert t.step(100.5) is True
    assert 0.0 < t.value < 10.0
    assert t.step(101.0) is False
    assert t.value == 10.0
    assert t.step(102.0) is False


def test_jump_overshoots_slightly_then_settles():
    peak = max(catwin.ease_out_back(i / 100) for i in range(101))
    assert 1.02 < peak < 1.15
    assert catwin.ease_out_back(1.0) == 1.0


def test_peek_shows_about_60_percent_from_the_right_edge_near_the_top():
    s = catwin.CAT * catwin.PEEK_SCALE
    cx, cy = catwin.peek_center()
    left = cx - s / 2
    assert abs((catwin.WIN_W - left) / s - 0.6) < 0.01
    assert cy - s / 2 < 40


def test_jumped_cat_fits_in_the_window_even_at_overshoot():
    peak = max(catwin.ease_out_back(i / 100) for i in range(101))
    half = catwin.CAT * peak / 2
    cx, cy = catwin.jump_center()
    assert cx + half <= catwin.WIN_W and cy + half <= catwin.WIN_H


def test_out_position_is_fully_outside_the_window():
    s = catwin.CAT * catwin.PEEK_SCALE
    cx, _ = catwin.out_center()
    assert cx - s / 2 >= catwin.WIN_W


def test_model_touched_again_while_jumping_updates_camera():
    m = CatModel()
    m.apply({"state": "frozen", "camera": True})
    m.apply({"state": "touched", "camera": False})
    assert m.camera is False
    assert m.apply({"state": "touched", "camera": True}) == "jump"
    assert m.camera is True
