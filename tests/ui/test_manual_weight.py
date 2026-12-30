"""Entering a weight by hand -- FR-514 to FR-519, and defect D33.

Six MUST requirements described this feature, the database had a column and
a CHECK constraint for it, the slip printed a mark for it, the reports
counted it, and the weight boxes were created read-only with a comment
saying they were "unlocked only by that flow". There was no flow.
``set_manual_entry_allowed(True)`` was never called from anywhere,
``manual_weights()`` was never read, and ``manual_weight_authorised_by`` was
only ever assigned ``None``.

That is the same shape of defect as D31: every part present and correct, and
nothing joining them. So the first test here is the join -- is the thing
reachable at all -- and the rest only matter once it is.
"""

from __future__ import annotations

import pytest
from pytestqt.qtbot import QtBot

from technowb.core.permissions import Capability, Role, capabilities_of
from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import ConnectionState, IndicatorReading
from technowb.services.weighment_service import WeighmentService
from technowb.ui.weighment_screen import WeighmentScreen


def _ui_source() -> str:
    """Every UI module's source, as one string.

    Crude on purpose. A finer check -- "is this capability passed to
    ``require`` or ``can``" -- is what the code already failed to do; a
    search for the name at least cannot be satisfied by a capability that
    appears nowhere at all.
    """
    import inspect
    import pkgutil

    from technowb import ui

    sources = []
    for info in pkgutil.iter_modules(ui.__path__):
        module = __import__(f"technowb.ui.{info.name}", fromlist=["_"])
        sources.append(inspect.getsource(module))
    return "\n".join(sources)


class StubIndicator:
    """The same stub the rest of the screen's tests use."""

    def __init__(self, state: ConnectionState = ConnectionState.CONNECTED) -> None:
        self.state = state
        self._listeners: list[object] = []

    def subscribe(self, listener: object) -> None:
        self._listeners.append(listener)

    def settle(self, kilograms: float, *, until: float = 3.0) -> None:
        moment = 0.0
        while moment <= until:
            reading = IndicatorReading(
                kilograms=kilograms,
                stability=IndicatorStability.UNKNOWN,
                at_seconds=moment,
            )
            for listener in self._listeners:
                listener(reading)  # type: ignore[operator]
            moment += 0.1

    def start(self) -> None: ...
    def stop(self, *, timeout: float = 2.0) -> None: ...


@pytest.fixture
def clock() -> list[float]:
    return [0.0]


@pytest.fixture
def screen(qtbot: QtBot, clock: list[float]):  # type: ignore[no-untyped-def]
    indicator = StubIndicator()
    service = WeighmentService(indicator=indicator)
    widget = WeighmentScreen(service, clock=lambda: clock[0])
    qtbot.addWidget(widget)
    yield widget, service
    widget.stop()


class TestTheOverrideIsReachable:
    """The join test. Every assertion here failed before D33 was fixed."""

    def test_the_screen_has_a_way_to_start_it(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-514. There was no button, so the authority nobody could
        exercise might as well not have existed."""
        widget, _service = screen

        assert widget.manual_entry.isEnabled()
        assert "Hand" in widget.manual_entry.text()

    def test_it_has_a_keyboard_shortcut_like_every_other_action(self, screen) -> None:  # type: ignore[no-untyped-def]
        """NFR-303. The predecessor's actions were mouse-only."""
        widget, _service = screen

        assert "[F6]" in widget.manual_entry.text()

    def test_the_window_connects_it_to_something(self) -> None:
        """A signal nothing listens to is the defect wearing a button."""
        import inspect

        from technowb.ui import main_window

        source = inspect.getsource(main_window)
        assert "manual_weight_requested.connect" in source
        assert "authorise_manual_weight" in source

    @pytest.mark.parametrize(
        "capability",
        [
            Capability.MANUAL_WEIGHT_OVERRIDE,
            Capability.CANCEL_TICKET,
            Capability.VOID_PENDING_TICKET,
            Capability.SET_STORED_TARE,
            pytest.param(
                Capability.CHANGE_RATE,
                marks=pytest.mark.xfail(
                    strict=True,
                    reason=(
                        "D34: declared, granted, checked nowhere. The rate box on "
                        "the weighment form is editable by every role, so an "
                        "Operator can set what the customer is charged."
                    ),
                ),
            ),
            pytest.param(
                Capability.OVERRIDE_CREDIT_LIMIT,
                marks=pytest.mark.xfail(
                    strict=True,
                    reason=(
                        "D35: the rule exists in validation.py and says "
                        "'Supervisor authorisation required', but both callers of "
                        "validate() pass no party ledger, so it can never fire."
                    ),
                ),
            ),
        ],
        ids=lambda capability: capability.name.lower(),
    )
    def test_each_supervisor_approvable_capability_is_asked_about_somewhere(
        self, capability: Capability
    ) -> None:
        """The generalisation of this defect, one capability at a time.

        FR-303 lists what an Operator may do with a Supervisor standing over
        the keyboard. A capability that no code ever checks is a promise in
        a matrix: granted on paper, unreachable in the cabin, and -- worse
        for the two marked above -- unenforced, so the restriction it names
        does not exist either.

        ``strict=True`` on the known gaps deliberately: when one is fixed,
        this test fails until the mark comes off, so the fix cannot be made
        and then quietly forgotten.
        """
        assert capability.name in _ui_source(), f"no UI asks about {capability.name}"

    def test_the_capability_is_granted_to_supervisors_and_not_operators(self) -> None:
        assert Capability.MANUAL_WEIGHT_OVERRIDE in capabilities_of(Role.SUPERVISOR)
        assert Capability.MANUAL_WEIGHT_OVERRIDE not in capabilities_of(Role.OPERATOR)


class TestTheWeightBoxes:
    def test_they_start_read_only(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-514. A typed weight is an exception, not the default way in."""
        widget, _service = screen

        assert widget.form.first_weight.isReadOnly()
        assert widget.form.second_weight.isReadOnly()

    def test_authorising_unlocks_them(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        assert not widget.form.first_weight.isReadOnly()
        assert not widget.form.second_weight.isReadOnly()

    def test_net_stays_read_only_regardless(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-411. Net is derived; it is never typed, by anybody."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        assert widget.form.net_weight.isReadOnly()

    def test_a_typed_weight_reaches_the_draft(self, screen) -> None:  # type: ignore[no-untyped-def]
        """Which is what makes FR-518 true for free: validation reads the
        draft and cannot tell how a weight got there."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.form.first_weight.setText("32500")

        assert service.draft.first_weight == 32500

    def test_a_typed_weight_is_rounded_like_a_captured_one(self, screen) -> None:  # type: ignore[no-untyped-def]
        """BR-415. The predecessor truncated, biasing every ticket."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.form.first_weight.setText("32500.6")

        assert service.draft.first_weight == 32501

    def test_the_net_follows_a_typed_pair(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.form.first_weight.setText("32500")
        widget.form.second_weight.setText("12000")

        assert widget.form.net_weight.text() == "20500"

    def test_half_typed_is_not_an_error(self, screen) -> None:  # type: ignore[no-untyped-def]
        """The operator is still typing. A complaint per keystroke is how
        an operator learns to ignore the banner."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.form.first_weight.setText("3")

        assert service.draft.first_weight == 3

    def test_a_box_that_is_not_a_number_leaves_the_draft_empty(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.form.first_weight.setText("abc")

        assert service.draft.first_weight is None

    def test_an_unauthorised_form_does_not_push_weights(self, screen) -> None:  # type: ignore[no-untyped-def]
        """The boxes are read-only, so this cannot happen by typing -- but a
        captured reading must not be overwritten by whatever the widget
        happens to hold either."""
        widget, service = screen
        service.draft.first_weight = 32500
        widget.form.show_weights()

        widget.form.party.setText("Somebody")

        assert service.draft.first_weight == 32500

    def test_capturing_still_works_after_authorisation(self, screen, clock) -> None:  # type: ignore[no-untyped-def]
        """One weight typed and the other captured is the normal case: the
        indicator died between the two visits."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()
        widget._service.indicator.settle(32500)  # type: ignore[union-attr]
        clock[0] = 3.0

        widget._capture(second=False)

        assert service.draft.first_weight == 32500
        assert widget.form.first_weight.text() == "32500"


class TestWhatTheOperatorIsTold:
    def test_the_banner_names_the_authoriser(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-517. The operator should not be able to forget which kind of
        ticket they are on -- it is marked on the customer's slip."""
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        assert "Meena" in widget.status_text
        assert "by hand" in widget.status_text

    def test_the_button_cannot_be_pressed_twice(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        assert not widget.manual_entry.isEnabled()


class TestItLastsOneTicket:
    """FR-519, which the predecessor got right and is worth keeping."""

    def test_reset_locks_the_boxes_again(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.reset()

        assert widget.form.first_weight.isReadOnly()
        assert widget.manual_entry.isEnabled()
        assert not service.manual_weight_authorised

    def test_reset_clears_the_banner(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen
        service.authorise_manual_weight(approved_by="Meena", reason="Indicator not responding")
        widget.apply_manual_authorisation()

        widget.reset()

        assert "by hand" not in widget.status_text


class TestTheServiceRefuses:
    def test_an_authorisation_with_no_reason(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-515. A blank reason is the audit entry that explains nothing,
        which is what the predecessor wrote (D24)."""
        _widget, service = screen

        with pytest.raises(ValueError, match="reason"):
            service.authorise_manual_weight(approved_by="Meena", reason="   ")

    def test_an_authorisation_with_nobody_named(self, screen) -> None:  # type: ignore[no-untyped-def]
        """FR-516. 'Somebody said it was fine' is not an audit trail."""
        _widget, service = screen

        with pytest.raises(ValueError, match="authorised it"):
            service.authorise_manual_weight(approved_by="", reason="Indicator not responding")

    def test_a_refused_authorisation_leaves_the_boxes_locked(self, screen) -> None:  # type: ignore[no-untyped-def]
        widget, service = screen

        with pytest.raises(ValueError):
            service.authorise_manual_weight(approved_by="Meena", reason="")
        widget.apply_manual_authorisation()

        assert widget.form.first_weight.isReadOnly()
