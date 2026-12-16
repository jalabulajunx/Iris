from unittest import mock

from mopidy.models import Album, Track, TlTrack

from mopidy_iris import Extension
from mopidy_iris import frontend as frontend_lib
from mopidy_iris.core import IrisCore
from mopidy_iris.mem import iris


def test_config_has_play_history():
    ext = Extension()
    assert "play_history = true" in ext.get_default_config()
    assert "play_history" in ext.get_config_schema()


def _tl_track():
    return TlTrack(
        tlid=1,
        track=Track(
            uri="local:track:a", length=1000, album=Album(uri="local:album:1")
        ),
    )


def test_frontend_forwards_playback_events():
    tracker = mock.Mock()
    with mock.patch.object(iris, "tracker", tracker), mock.patch.object(
        iris, "ioloop", None
    ):
        fe = frontend_lib.IrisFrontend.__new__(frontend_lib.IrisFrontend)
        tl = _tl_track()
        fe.track_playback_started(tl)
        fe.track_playback_paused(tl, 10)
        fe.track_playback_resumed(tl, 10)
        fe.track_playback_ended(tl, 900)
    tracker.started.assert_called_once_with(tl.track)
    tracker.paused.assert_called_once_with()
    tracker.resumed.assert_called_once_with()
    tracker.ended.assert_called_once_with(tl.track, 900)


def test_frontend_survives_tracker_error():
    tracker = mock.Mock()
    tracker.ended.side_effect = RuntimeError("disk full")
    with mock.patch.object(iris, "tracker", tracker), mock.patch.object(
        iris, "ioloop", None
    ):
        fe = frontend_lib.IrisFrontend.__new__(frontend_lib.IrisFrontend)
        fe.track_playback_ended(_tl_track(), 900)  # must not raise


def _core(tmp_path, enabled):
    core = IrisCore()
    core.config = {
        "iris": {"play_history": enabled, "data_dir": str(tmp_path)},
        "core": {"data_dir": str(tmp_path)},
    }
    return core


def test_start_history_opens_db(tmp_path):
    core = _core(tmp_path, True)
    with mock.patch.object(Extension, "get_data_dir", return_value=tmp_path):
        core.start_history()
    assert core.history is not None and core.tracker is not None
    assert (tmp_path / "history.sqlite3").exists()
    core.history.close()


def test_start_history_disabled(tmp_path):
    core = _core(tmp_path, False)
    with mock.patch.object(Extension, "get_data_dir", return_value=tmp_path):
        core.start_history()
    assert core.history is None and core.tracker is None
    assert not (tmp_path / "history.sqlite3").exists()
