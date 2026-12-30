"""The main window -- menus, identity, and shutdown.

Nothing else constructs ``MainWindow``, so a wiring error in the menus would
reach a packaged build unnoticed: the dialogs each have their own tests, but
an action connected to the wrong slot, or enabled for the wrong role, is
invisible until somebody clicks it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.services.auth import Session
from technowb.ui import main_window
from technowb.ui.main_window import MainWindow

OWNER_PASSWORD = "owner-pass-1"


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password=OWNER_PASSWORD)
        yield ctx


#: Button labels the last captured message box offered.
_BUTTONS: list[str] = []


def _capture_message_box(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record what a QMessageBox said instead of showing it.

    Patches ``exec`` rather than the ``information`` class method: the
    diagnostics dialog builds an instance so it can carry an extra button,
    and a patch on the class method would silently match nothing.
    """
    from PySide6.QtWidgets import QMessageBox

    shown: list[str] = []
    _BUTTONS.clear()

    def record(box: QMessageBox) -> int:
        shown.append(box.text())
        _BUTTONS.extend(button.text() for button in box.buttons())
        return int(QMessageBox.StandardButton.Ok)

    monkeypatch.setattr(QMessageBox, "exec", record)
    return shown


def _session(role: Role, name: str = "Site Owner") -> Session:
    from datetime import datetime

    return Session(
        username=name.split()[0].lower(),
        full_name=name,
        role=role,
        signed_in_at=datetime.now(),
        user_id=1,
    )


@pytest.fixture
def window(qtbot: QtBot, context: AppContext) -> Iterator[MainWindow]:
    win = MainWindow(context, _session(Role.ADMIN), simulated=True)
    qtbot.addWidget(win)
    yield win
    win.close()


def test_the_window_opens_with_the_weighment_screen(window: MainWindow) -> None:
    """In a demonstration the camera tiles sit beside it, so the weighment
    screen is inside a container rather than being the central widget
    itself."""
    assert window.weighment.isAncestorOf(window.weighment.form)
    assert window.weighment.parentWidget() is window.centralWidget()


def test_a_demonstration_gets_simulated_cameras(window: MainWindow) -> None:
    """FR-527's reason applied to cameras: a prospect being shown the cabin
    screen must not be looking at two black rectangles. Every frame they
    produce says SIMULATED, so a demonstration image can never be mistaken
    for evidence."""
    assert [camera.number for camera in window.cameras.cameras] == [1, 2]
    assert all("simulated" in camera.description for camera in window.cameras.cameras)


def test_closing_releases_the_cameras(qtbot: QtBot, context: AppContext) -> None:
    """NFR-200: a camera thread left running holds a socket and a decoder
    for the life of the process."""
    win = MainWindow(context, _session(Role.ADMIN), simulated=True)
    qtbot.addWidget(win)
    cameras = list(win.cameras.cameras)
    win.close()
    assert all(camera.is_open is False for camera in cameras)


def test_the_signed_in_user_is_always_visible(window: MainWindow) -> None:
    """An operator who cannot see whose name goes on the ticket has no way to
    notice that the previous shift never signed out.

    Read from the permanent widget rather than `currentMessage()`: transient
    messages share one slot, and this previously used it -- so the overdue
    backup warning replaced the identity and it never came back.
    """
    shown = window.identity_label.text()
    assert "Site Owner" in shown
    assert "ADMIN" in shown


def test_a_transient_message_does_not_hide_the_identity(window: MainWindow) -> None:
    """The regression that made the test above necessary."""
    window.statusBar().showMessage("Ticket TSW/26-27/000001 completed.", 5000)
    assert "Site Owner" in window.identity_label.text()


def test_the_title_names_the_user(window: MainWindow) -> None:
    assert "Site Owner" in window.windowTitle()


def test_an_admin_reaches_settings_and_users(window: MainWindow) -> None:
    assert window.action_settings.isEnabled() is True
    assert window.action_users.isEnabled() is True


@pytest.mark.parametrize(
    ("role", "settings", "users"),
    [
        (Role.ADMIN, True, True),
        (Role.SUPERVISOR, False, False),
        (Role.OPERATOR, False, False),
        (Role.VIEWER, False, False),
    ],
)
def test_the_admin_menu_follows_the_permission_matrix(
    qtbot: QtBot, context: AppContext, role: Role, settings: bool, users: bool
) -> None:
    """§3.2: CHANGE_SETTINGS and MANAGE_USERS are Admin-only.

    This is the presentation half of FR-302. The dialogs refuse as well, which
    is the half that holds when a second route to them is added later.
    """
    win = MainWindow(context, _session(role), simulated=True)
    qtbot.addWidget(win)
    try:
        assert win.action_settings.isEnabled() is settings
        assert win.action_users.isEnabled() is users
    finally:
        win.close()


def test_every_role_can_change_its_own_password(qtbot: QtBot, context: AppContext) -> None:
    """FR-1403. Requiring MANAGE_USERS for this would mean only the Admin
    could ever change a password -- including their own operators'."""
    for role in Role:
        win = MainWindow(context, _session(role), simulated=True)
        qtbot.addWidget(win)
        try:
            assert win.action_change_password.isEnabled() is True
            assert win.action_sign_out.isEnabled() is True
        finally:
            win.close()


def test_closing_stops_the_indicator_and_the_timers(qtbot: QtBot, context: AppContext) -> None:
    """NFR-200 wants a 30-day unattended run, and defect D1 was a reader that
    was never reaped -- so shutdown is explicit, not left to the collector."""
    win = MainWindow(context, _session(Role.ADMIN), simulated=True)
    qtbot.addWidget(win)
    win.close()
    assert win._indicator.state.name in {"DISCONNECTED", "CONNECTED"}
    # The gate timer must not still be firing against a stopped indicator.
    assert win.weighment._gate_timer.isActive() is False


def test_a_fresh_window_has_not_signed_out(window: MainWindow) -> None:
    """`run` loops back to the login dialog on this flag, so a stale True
    would put the operator back at the login screen for no reason."""
    assert window.signed_out is False


class TestDiagnostics:
    """NFR-700, through the menu the operator actually uses."""

    def test_the_action_is_available_to_everyone(self, window: MainWindow) -> None:
        """The person on the phone to support at seven in the morning is the
        operator, not the owner -- and the bundle carries no secret and no
        ticket data, so there is nothing to gate."""
        assert window.action_diagnostics.isEnabled() is True

    def test_it_writes_a_bundle_and_says_where(
        self, qtbot: QtBot, context: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shown = _capture_message_box(monkeypatch)
        win = MainWindow(context, _session(Role.OPERATOR), simulated=True)
        qtbot.addWidget(win)
        try:
            win._create_diagnostics()
        finally:
            win.close()

        assert shown, "the operator was not told anything"
        assert "technowb-diagnostics-" in shown[0]
        assert "not your tickets" in shown[0]
        assert "Diagnostics bundle" in win.statusBar().currentMessage()

    def test_it_warns_that_the_folder_is_hidden(
        self, qtbot: QtBot, context: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The bundle lands under %PROGRAMDATA%, which Explorer hides. An
        owner went looking, found no such folder, and concluded the feature
        had not worked -- so the dialog now says so and offers to open it."""
        shown = _capture_message_box(monkeypatch)
        win = MainWindow(context, _session(Role.OPERATOR), simulated=True)
        qtbot.addWidget(win)
        try:
            win._create_diagnostics()
        finally:
            win.close()

        assert "hidden by Windows" in shown[0]

    def test_it_offers_to_open_the_folder(
        self, qtbot: QtBot, context: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _capture_message_box(monkeypatch)
        win = MainWindow(context, _session(Role.OPERATOR), simulated=True)
        qtbot.addWidget(win)
        try:
            win._create_diagnostics()
        finally:
            win.close()

        assert _BUTTONS and any("folder" in text for text in _BUTTONS)

    def test_revealing_selects_the_file_rather_than_just_the_folder(
        self, qtbot: QtBot, context: AppContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The difference between "here is a folder" and "here is the file
        to attach to your email"."""
        launched: list[list[str]] = []
        monkeypatch.setattr(
            main_window.subprocess, "Popen", lambda argv, *a, **k: launched.append(list(argv))
        )
        monkeypatch.setattr(main_window.sys, "platform", "win32")
        win = MainWindow(context, _session(Role.OPERATOR), simulated=True)
        qtbot.addWidget(win)
        target = tmp_path / "technowb-diagnostics-20261230-090000.zip"
        try:
            win._reveal(target)
        finally:
            win.close()

        assert launched == [["explorer", f"/select,{target}"]]

    def test_a_folder_that_will_not_open_is_not_an_error_dialog(
        self, qtbot: QtBot, context: AppContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The path is already on screen and in the status bar. A second
        dialog about Explorer helps nobody holding a support call."""

        def refuse(*args: object, **kwargs: object) -> None:
            raise OSError("no shell")

        monkeypatch.setattr(main_window.subprocess, "Popen", refuse)
        monkeypatch.setattr(main_window.sys, "platform", "win32")
        win = MainWindow(context, _session(Role.OPERATOR), simulated=True)
        qtbot.addWidget(win)
        try:
            win._reveal(tmp_path / "bundle.zip")
        finally:
            win.close()
