"""Entry point for the Textual TUI front end (biometeo-front-tui)."""

from textual import work
from textual.app import App, SystemCommand
from textual.binding import Binding

from biometeo_frontend import updater
from biometeo_frontend.core import bm_import_error
from biometeo_frontend.tui.screens import MainScreen
from biometeo_frontend.tui.widgets.update_dialog import UpdateDialog


class BiometeoTUIApp(App):
    TITLE = "Biometeo TUI"
    BINDINGS = [Binding("f5", "check_updates", "Check for updates")]

    def __init__(self, check_updates_on_start: bool = False) -> None:
        super().__init__()
        self._check_updates_on_start = check_updates_on_start
        self._update_busy = False

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand(
            "Check for updates", "Look for a newer version of biometeo", self.action_check_updates
        )

    def on_mount(self) -> None:
        self.push_screen(MainScreen())
        if bm_import_error is not None:
            self.notify(f"Failed to import biometeo: {bm_import_error}", severity="error", timeout=10)
        if updater.load_warning:
            self.notify(updater.load_warning, severity="warning", timeout=10, markup=False)
        if self._check_updates_on_start:
            self._start_update_check(manual=False)

    # ------- biometeo updates -------
    def action_check_updates(self) -> None:
        self._start_update_check(manual=True)

    def _start_update_check(self, manual: bool) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        if manual:
            self.notify("Checking for updates…")
        self._check_worker(manual)

    @work(thread=True)
    def _check_worker(self, manual: bool) -> None:
        try:
            status = updater.check_for_update()
        except Exception as e:
            self.call_from_thread(self._on_update_checked, None, e, manual)
        else:
            self.call_from_thread(self._on_update_checked, status, None, manual)

    def _on_update_checked(self, status, error, manual: bool) -> None:
        """The automatic check at startup stays silent unless there is an update."""
        self._update_busy = False
        if error is not None:
            if manual:
                self.notify(str(error), title="Check for updates", severity="error", markup=False)
            return
        release = status.available
        if release is None:
            if manual:
                self.notify(status.describe(), title="Check for updates", timeout=10, markup=False)
            return

        def on_answer(confirmed) -> None:
            if confirmed:
                self._update_busy = True
                self.notify(f"Downloading biometeo {release.version}…")
                self._install_worker(release)

        self.push_screen(UpdateDialog(str(status.current), str(release.version)), on_answer)

    @work(thread=True)
    def _install_worker(self, release) -> None:
        try:
            updater.install(release)
        except Exception as e:
            self.call_from_thread(self._on_update_installed, release, e)
        else:
            self.call_from_thread(self._on_update_installed, release, None)

    def _on_update_installed(self, release, error) -> None:
        self._update_busy = False
        if error is not None:
            self.notify(str(error), title="Update failed", severity="error", timeout=10, markup=False)
            return
        self.notify(
            f"biometeo {release.version} has been installed. Restart the app to use it.",
            title="Update installed",
            timeout=15,
        )


def main() -> None:
    BiometeoTUIApp(check_updates_on_start=True).run()


if __name__ == "__main__":
    main()
