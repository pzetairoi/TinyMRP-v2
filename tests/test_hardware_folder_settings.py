"""Issue #138: exact folder matching and live shared configuration."""
from flask import Flask
import pytest

from app.services.app_settings import (
    active_hardware_folders,
    get_app_settings,
    with_hardware_folder_snapshot,
)
from app.services.import_zip import _is_hardware_by_folder
from app.services.insights import is_hardware


@pytest.mark.parametrize(
    "attrs, expected",
    [
        ({"partnumber": "PRB-00013", "file": "PRB-00013.sldprt"}, False),
        ({"path": "C:/Parts/PRB-00130.sldprt"}, False),
        ({"path": "C:/Parts/13.sldprt"}, False),
        ({"file": "13"}, False),
        ({"folder": "13"}, True),
        ({"path": "C:/Library/13/Bolt.sldprt"}, True),
        ({"path": "C:/Library/130/Bolt.sldprt"}, False),
        ({"folder": "C:/Library/13 - Hardware"}, True),
        ({"folder": "C:/Library/13 - Machining"}, False),
        ({"path": "C:/Parts/NutsSupport.sldprt"}, False),
        ({"path": "C:/Library/nuts/M12/Bolt.sldprt"}, True),
        ({"filepath": r"C:\Library\NUTS\M12\Bolt.sldprt"}, True),
        ({"nativepath": r"\\server\share\NUTS\Bolt.sldprt"}, True),
        ({"file_path": "/library/nuts/bolt.sldprt"}, True),
        ({"FILEPATH": "/library/nuts/bolt.sldprt"}, True),
        ({"folder": "/library/lead screws"}, False),
        ({"folder": "/library/fastenerlib"}, False),
        ({"folder": "/library/nuts/../parts"}, False),
        ({"path": "/library/nuts"}, False),
        ({"folder": "/library/nuts/"}, True),
    ],
)
def test_matches_exact_directory_names_only(app, attrs, expected):
    app.config["HARDWARE_FOLDERS"] = ["13", "13 - Hardware", "nuts", "screws", "fasteners"]
    with app.app_context():
        assert _is_hardware_by_folder(attrs) is expected


def _save_folders(folders):
    settings = get_app_settings()
    settings.hardware_folders = folders
    settings.hardware_folders_configured = True
    settings.save()


def test_changes_are_visible_to_independent_workers_and_empty_stays_disabled(app):
    other_worker = Flask("hardware-worker")
    other_worker.config["HARDWARE_FOLDERS"] = ["13", "toolbox"]
    attrs = {"path": "C:/Library/13/bolt.sldprt"}

    with app.test_request_context():
        _save_folders(["13"])
    with other_worker.test_request_context():
        assert _is_hardware_by_folder(attrs)

    with app.test_request_context():
        _save_folders(["nuts"])
    with other_worker.test_request_context():
        assert not _is_hardware_by_folder(attrs)
        assert _is_hardware_by_folder({"folder": "C:/Library/Nuts"})

    with app.test_request_context():
        _save_folders([])
    # A fresh process has the original startup defaults, but the saved empty
    # list must win over those defaults.
    restarted = Flask("hardware-restarted")
    restarted.config["HARDWARE_FOLDERS"] = ["13", "toolbox"]
    with restarted.test_request_context():
        assert active_hardware_folders() == ()
        assert not _is_hardware_by_folder({"folder": "C:/Toolbox"})
        assert is_hardware({"process": "fasteners"}, [], {}) is True


def test_legacy_settings_keep_their_existing_meaning(app):
    app.config["HARDWARE_FOLDERS"] = ["toolbox"]
    with app.app_context():
        settings = get_app_settings()
        settings.hardware_folders = []
        settings.hardware_folders_configured = False
        settings.save()
        assert active_hardware_folders() == ("toolbox",)
        settings.hardware_folders = ["13 - Hardware"]
        settings.save()
        assert active_hardware_folders() == ("13 - hardware",)


def test_bulk_operation_resolves_folders_once(app, monkeypatch):
    from app.services import app_settings

    real_get_settings = app_settings.get_app_settings
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return real_get_settings(*args, **kwargs)

    monkeypatch.setattr(app_settings, "get_app_settings", counted)
    app.config["HARDWARE_FOLDERS"] = ["nuts"]

    @with_hardware_folder_snapshot
    def bulk():
        for i in range(100):
            assert not _is_hardware_by_folder({"path": f"/parts/PRB-{i:05d}.sldprt"})
        assert _is_hardware_by_folder({"folder": "/library/nuts"})

    with app.app_context():
        bulk()
        assert len(calls) == 1
        app.config["HARDWARE_FOLDERS"] = []
        assert not _is_hardware_by_folder({"folder": "/library/nuts"})
