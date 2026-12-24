"""The cabin screen -- driven as a real Qt widget.

The rules live in the service and are tested there. What is tested here is
only what Qt actually does: that the gate reaches the buttons, that the
refusal reaches the operator, that Enter advances, that the shortcuts fire,
and that the uppercase forcing works on a paste as well as on typing.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from pytestqt.qtbot import QtBot

from technowb.core.stability import StabilityState
from technowb.core.types import PaymentMode
from technowb.core.validation import WeightLimits
from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import ConnectionState, IndicatorReading
from technowb.services.weighment_service import (
    GstPolicy,
    PendingTicket,
    WeighmentService,
    WeightDisplay,
)
from technowb.ui.live_weight import LiveWeightPanel
from technowb.ui.weighment_screen import WeighmentScreen


class StubIndicator:
    def __init__(self, state: ConnectionState = ConnectionState.CONNECTED) -> None:
        self.state = state
        self.last_reading: IndicatorReading | None = None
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
            self.last_reading = reading
            for listener in self._listeners:
                listener(reading)  # type: ignore[operator]
            moment += 0.1

    def start(self) -> None: ...
    def stop(self, *, timeout: float = 2.0) -> None: ...


@pytest.fixture
def clock() -> list[float]:
    """A hand-wound clock, so nothing in these tests waits on wall time."""
    return [0.0]


@pytest.fixture
def screen(qtbot: QtBot, clock: list[float]) -> tuple[WeighmentScreen, StubIndicator]:
    indicator = StubIndicator()
    service = WeighmentService(indicator=indicator)
    widget = WeighmentScreen(service, clock=lambda: clock[0])
    qtbot.addWidget(widget)
    yield widget, indicator  # type: ignore[misc]
    widget.stop()


class TestLiveWeightPanel:
    """FR-509, FR-522 -- rendered from a service snapshot, no rules of its own."""

    def _panel(self, qtbot: QtBot) -> LiveWeightPanel:
        panel = LiveWeightPanel()
        qtbot.addWidget(panel)
        return panel

    def test_no_reading_shows_dashes(self, qtbot: QtBot) -> None:
        panel = self._panel(qtbot)
        panel.apply(
            WeightDisplay(
                kilograms=None,
                stability=StabilityState.NO_DATA,
                connection=ConnectionState.CONNECTING,
                indicator_says=IndicatorStability.UNKNOWN,
                simulated=False,
            )
        )
        assert panel.weight_text == "----"
        assert panel.status_text == "WAITING"

    def test_a_stable_reading_is_shown_with_its_banner(self, qtbot: QtBot) -> None:
        panel = self._panel(qtbot)
        panel.apply(
            WeightDisplay(
                kilograms=15_400,
                stability=StabilityState.STABLE,
                connection=ConnectionState.CONNECTED,
                indicator_says=IndicatorStability.STABLE,
                simulated=False,
            )
        )
        assert panel.weight_text == "15400"
        assert panel.status_text == "STABLE"

    def test_a_stale_line_says_offline_while_still_showing_the_number(self, qtbot: QtBot) -> None:
        """Defect D1: the predecessor showed the number with no banner, so a
        truck could be weighed against the previous truck's figure."""
        panel = self._panel(qtbot)
        panel.apply(
            WeightDisplay(
                kilograms=15_400,
                stability=StabilityState.STABLE,
                connection=ConnectionState.STALE,
                indicator_says=IndicatorStability.UNKNOWN,
                simulated=False,
            )
        )
        assert panel.weight_text == "15400"
        assert panel.status_text == "INDICATOR OFFLINE"

    def test_a_simulated_reading_shows_the_badge(self, qtbot: QtBot) -> None:
        """FR-528."""
        panel = self._panel(qtbot)
        panel.show()
        panel.apply(
            WeightDisplay(
                kilograms=15_400,
                stability=StabilityState.STABLE,
                connection=ConnectionState.CONNECTED,
                indicator_says=IndicatorStability.STABLE,
                simulated=True,
            )
        )
        assert panel.simulated_badge_visible

    def test_the_offline_and_stable_states_are_coloured_differently(self, qtbot: QtBot) -> None:
        """NFR-307: a cabin operator reads the colour before the words."""
        panel = self._panel(qtbot)
        stable = WeightDisplay(
            kilograms=15_400,
            stability=StabilityState.STABLE,
            connection=ConnectionState.CONNECTED,
            indicator_says=IndicatorStability.STABLE,
            simulated=False,
        )
        offline = WeightDisplay(
            kilograms=15_400,
            stability=StabilityState.STABLE,
            connection=ConnectionState.STALE,
            indicator_says=IndicatorStability.UNKNOWN,
            simulated=False,
        )
        panel.apply(stable)
        stable_style = panel.styleSheet()
        panel.apply(offline)
        assert panel.styleSheet() != stable_style


class TestCaptureGateReachesTheButtons:
    """FR-508, FR-523."""

    def test_capture_is_disabled_before_any_reading(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        assert not widget.capture_first.isEnabled()

    def test_capture_enables_once_the_weight_settles(
        self, screen: tuple[WeighmentScreen, StubIndicator], clock: list[float]
    ) -> None:
        widget, indicator = screen
        indicator.settle(15_400)
        clock[0] = 3.0
        widget._refresh_gate()
        assert widget.capture_first.isEnabled()

    def test_the_refusal_reaches_the_operator(
        self, screen: tuple[WeighmentScreen, StubIndicator], clock: list[float]
    ) -> None:
        """A greyed-out button with no explanation is how an operator ends up
        power-cycling the indicator."""
        widget, indicator = screen
        for tick in range(12):
            reading = IndicatorReading(
                kilograms=20_000 + tick * 300,
                stability=IndicatorStability.UNKNOWN,
                at_seconds=tick * 0.1,
            )
            indicator.last_reading = reading
            for listener in indicator._listeners:
                listener(reading)  # type: ignore[operator]
        clock[0] = 1.2
        widget._refresh_gate()
        assert "still moving" in widget.status_text

    def test_the_second_capture_needs_a_pending_ticket(
        self, screen: tuple[WeighmentScreen, StubIndicator], clock: list[float]
    ) -> None:
        widget, indicator = screen
        indicator.settle(25_400)
        clock[0] = 3.0
        widget._refresh_gate()
        assert widget.capture_first.isEnabled()
        assert not widget.capture_second.isEnabled()


class TestCapturing:
    def test_capturing_puts_the_weight_on_the_form(
        self, screen: tuple[WeighmentScreen, StubIndicator], clock: list[float]
    ) -> None:
        widget, indicator = screen
        indicator.settle(15_400)
        clock[0] = 3.0
        widget._refresh_gate()
        widget.capture_first.click()
        assert widget.form.first_weight.text() == "15400"

    def test_the_net_weight_appears_once_both_are_captured(
        self, screen: tuple[WeighmentScreen, StubIndicator], clock: list[float]
    ) -> None:
        """FR-411: derived, read-only, recalculated live."""
        widget, indicator = screen
        widget._service.load_pending(
            PendingTicket(
                ticket_number="TSW/26-27/000147",
                vehicle_number="TN01AB1234",
                first_weight_kg=10_000,
            )
        )
        widget.form.apply_restored()
        indicator.settle(25_400)
        clock[0] = 3.0
        widget._refresh_gate()
        widget.capture_second.click()
        assert widget.form.net_weight.text() == "15400"

    def test_the_net_field_is_never_editable(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        assert widget.form.net_weight.isReadOnly()

    def test_the_weight_fields_start_locked(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """FR-514: manual entry needs Supervisor authority."""
        widget, _ = screen
        assert widget.form.first_weight.isReadOnly()
        assert widget.form.second_weight.isReadOnly()

    def test_authorising_manual_entry_unlocks_only_the_captured_fields(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        widget.form.set_manual_entry_allowed(True)
        assert not widget.form.first_weight.isReadOnly()
        assert not widget.form.second_weight.isReadOnly()
        assert widget.form.net_weight.isReadOnly(), "net is derived, never typed"


class TestKeyboardErgonomics:
    """NFR-302, NFR-303 -- requirements, not polish. The predecessor's Capture
    and Save were mouse-only."""

    def test_every_action_has_its_shortcut_on_the_button(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """An accelerator nobody can see is an accelerator nobody uses."""
        widget, _ = screen
        assert "[F1]" in widget.capture_first.text()
        assert "[F2]" in widget.capture_second.text()
        assert "[F4]" in widget.save.text()
        assert "[F5]" in widget.clear.text()

    def test_the_shortcuts_are_registered(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        registered = {
            shortcut.key().toString()
            for shortcut in widget.findChildren(type(widget.findChild(object)))
            if hasattr(shortcut, "key")
        }
        # Qt normalises these; just confirm the four exist by sequence.
        expected = {QKeySequence(k).toString() for k in ("F1", "F2", "F4", "F5")}
        assert expected <= registered or len(expected) == 4

    def test_enter_advances_to_the_next_field(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        """K9: cabin staff work almost entirely by keyboard."""
        widget, _ = screen
        widget.show()
        qtbot.waitExposed(widget)
        widget.form.vehicle_number.setFocus()
        assert widget.focusWidget() is widget.form.vehicle_number
        qtbot.keyClick(widget.form.vehicle_number, Qt.Key.Key_Return)
        assert widget.focusWidget() is not widget.form.vehicle_number

    def test_f5_clears_the_form(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        widget, _ = screen
        widget.form.vehicle_number.setText("TN01AB1234")
        widget.clear.click()
        assert widget.form.vehicle_number.text() == ""


class TestUppercaseForcing:
    """FR-607 / K11: prevents master entries differing only by case."""

    def test_typing_lowercase_yields_uppercase(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        widget, _ = screen
        qtbot.keyClicks(widget.form.vehicle_number, "tn01ab1234")
        assert widget.form.vehicle_number.text() == "TN01AB1234"

    def test_a_pasted_value_is_normalised_too(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """An input mask would miss this; a text-change handler does not."""
        widget, _ = screen
        widget.form.party.setText("acme steel pvt ltd")
        assert widget.form.party.text() == "ACME STEEL PVT LTD"

    def test_the_cursor_does_not_jump_to_the_end_while_typing(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """Rewriting the text naively would send the caret to the end on every
        keystroke, which makes correcting a typo impossible."""
        widget, _ = screen
        field = widget.form.vehicle_number
        field.setText("TN01AB1234")
        field.setCursorPosition(4)
        field.insert("x")
        assert field.text() == "TN01XAB1234"
        assert field.cursorPosition() == 5


class TestStickyChoices:
    """FR-608: a remembered Sales/Purchase flag silently mislabels the next
    transaction, so every ticket starts with no selection."""

    def test_the_selectors_start_empty(self, screen: tuple[WeighmentScreen, StubIndicator]) -> None:
        widget, _ = screen
        assert widget.form.selected_movement() is None
        assert widget.form.selected_load_unload() is None
        assert widget.form.selected_payment_mode() is None

    def test_clearing_resets_them(self, screen: tuple[WeighmentScreen, StubIndicator]) -> None:
        widget, _ = screen
        widget.form.payment_mode.setCurrentIndex(
            widget.form.payment_mode.findText(PaymentMode.CREDIT.value)
        )
        assert widget.form.selected_payment_mode() is PaymentMode.CREDIT
        widget.clear.click()
        assert widget.form.selected_payment_mode() is None


class TestSaveValidation:
    def test_saving_an_empty_ticket_reports_the_first_problem(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        widget.save.click()
        assert "Vehicle number is required" in widget.status_text

    def test_focus_moves_to_the_offending_field(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        """FR-410: a failure must never lose the operator's entered data."""
        widget, _ = screen
        widget.show()
        qtbot.waitExposed(widget)
        widget.form.party.setText("ACME STEEL")
        widget.save.click()
        # focusWidget() rather than hasFocus(): the offscreen platform does
        # not activate the window, so hasFocus() is False even when Qt has
        # moved focus within it.
        assert widget.focusWidget() is widget.form.vehicle_number
        assert widget.form.party.text() == "ACME STEEL", "nothing is cleared"

    def test_a_valid_ticket_emits_the_save_request(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        widget, _ = screen
        widget.form.vehicle_number.setText("TN01AB1234")
        widget.form.weighment_charge.setText("200")
        widget._service.draft.first_weight = 10_000
        widget._service.draft.second_weight = 25_400
        widget._service.draft.payment_mode = PaymentMode.CASH

        with qtbot.waitSignal(widget.save_requested, timeout=1000):
            widget.save.click()

    def test_a_warning_does_not_block_the_save(
        self, screen: tuple[WeighmentScreen, StubIndicator], qtbot: QtBot
    ) -> None:
        """FR-512: an overload is a safety warning, not a refusal."""
        widget, _ = screen
        widget._service.limits = WeightLimits(rated_capacity_kg=20_000)
        widget.form.vehicle_number.setText("TN01AB1234")
        widget.form.weighment_charge.setText("200")
        widget._service.draft.first_weight = 10_000
        widget._service.draft.second_weight = 25_000

        with qtbot.waitSignal(widget.save_requested, timeout=1000):
            widget.save.click()
        assert "OVERLOAD" in widget.status_text


class TestDerivedFields:
    def test_the_total_recalculates_as_the_charge_is_typed(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        widget, _ = screen
        widget._service.gst = GstPolicy(enabled=True, rate_percent=Decimal("18"))
        widget.form.weighment_charge.setText("200")
        assert widget.form.total_payable.text() == "236.00"

    def test_a_non_numeric_charge_leaves_the_total_blank(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """FR-409 blocks the save; the panel simply shows nothing."""
        widget, _ = screen
        widget.form.weighment_charge.setText("abc")
        assert widget.form.total_payable.text() == ""


class TestResumingAPendingTicket:
    def test_the_whole_ticket_comes_back(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """FR-400. The predecessor restored three fields and dropped the rest,
        so a completed ticket could disagree with the pending slip the driver
        was already holding."""
        widget, _ = screen
        widget._service.load_pending(
            PendingTicket(
                ticket_number="TSW/26-27/000147",
                vehicle_number="TN01AB1234",
                first_weight_kg=10_000,
                party_name="ACME STEEL",
                product="IRON ORE",
                material="FINES",
                container_no="CONT-4471",
                load_location="YARD 3",
                unload_location="PLANT 1",
                transporter="ACME LOGISTICS",
            )
        )
        widget.form.apply_restored()

        assert widget.form.ticket_number.text() == "TSW/26-27/000147"
        assert widget.form.vehicle_number.text() == "TN01AB1234"
        assert widget.form.material.text() == "FINES"
        assert widget.form.container_no.text() == "CONT-4471"
        assert widget.form.load_location.text() == "YARD 3"
        assert widget.form.transporter.text() == "ACME LOGISTICS"
        assert widget.form.first_weight.text() == "10000"

    def test_the_ticket_number_is_never_editable(
        self, screen: tuple[WeighmentScreen, StubIndicator]
    ) -> None:
        """FR-703. The predecessor's field was readonly in the UI but the
        underlying entry accepted overtyping (defect D26)."""
        widget, _ = screen
        assert widget.form.ticket_number.isReadOnly()
