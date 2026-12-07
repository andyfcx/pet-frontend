"""Yes/no dialog asking whether to install a newer biometeo."""

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label


class UpdateDialog(ModalScreen[bool]):
    DEFAULT_CSS = """
    UpdateDialog {
        align: center middle;
    }
    #update-dialog {
        width: 64;
        height: auto;
        border: round $primary;
        background: $surface;
        padding: 1 2;
    }
    #update-dialog Horizontal {
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }
    #update-dialog Button {
        margin-left: 1;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Not now")]

    def __init__(self, current: str, latest: str) -> None:
        super().__init__()
        self._message = (
            f"biometeo {latest} is available (you are using {current}).\n\n"
            "Download and install it now?"
        )

    def compose(self) -> ComposeResult:
        with Vertical(id="update-dialog"):
            yield Label(self._message, id="update-message")
            with Horizontal():
                yield Button("Not now", id="update-no-btn")
                yield Button("Update", id="update-yes-btn", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "update-yes-btn")

    def action_cancel(self) -> None:
        self.dismiss(False)
