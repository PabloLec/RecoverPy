"""Screen displaying recovered block content."""

from __future__ import annotations

from typing import ClassVar, cast

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import Button, Footer, Header, Label, RichLog

from recoverpy.lib.saver import Saver
from recoverpy.lib.storage.byte_range_reader import BlockExtractionError, read_block
from recoverpy.lib.text.text_processing import decode_result, get_printable
from recoverpy.log.logger import error_tag, log
from recoverpy.ui import motion
from recoverpy.ui.screens.screen_save import SaveScreen

_COUNT_TWEEN_SECONDS = 0.3
_COUNT_TWEEN_MAX_STEPS = 8
_GAUGE_CELLS = 8


def _block_count_text(count: int) -> str:
    return f"{count} block{'s' if count > 1 else ''} selected"


class ResultScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        # Priority: the focusable RichLog would otherwise swallow left/right
        # (horizontal scroll, useless with wrapped text).
        Binding("left", "previous", "Previous", priority=True),
        Binding("right", "next", "Next", priority=True),
        Binding("a", "add_block", "Add block"),
        Binding("s", "save", "Save"),
        Binding("b", "go_back", "Go back"),
    ]

    def __init__(self, *args, **kwargs) -> None:  # type: ignore
        super().__init__(*args, **kwargs)
        self._saver = Saver()
        self._partition = ""
        self._block_size = 0
        self._inode = 0
        self._selected_inodes: set[int] = set()
        self._inode_label = Label("", id="inode-label")
        # Partition names come from the system: never interpret them as markup.
        self._meta_label = Label("", id="result-meta", classes="muted", markup=False)
        self._block_count_label = Label(
            _block_count_text(0), id="block-count", classes="badge -primary"
        )
        # Recovered data is untrusted: markup must stay disabled.
        self._block_content = RichLog(markup=False, wrap=True, id="block-content")
        self._block_card = Vertical(self._block_content, id="block-card", classes="card")
        self._block_card.border_title = "Block content"
        self._raw_block_content: str | None = None
        self._save_button = Button(
            label="Save", id="save-button", disabled=True, variant="success"
        )
        self._add_block_button = Button(
            "+ Add block", id="add-block-button", variant="primary"
        )
        self._previous_button = Button(
            "◀ Previous", id="previous-button", variant="default"
        )
        self._next_button = Button("Next ▶", id="next-button", variant="default")
        self._text_gauge = Label("", id="text-gauge")
        self._text_gauge.tooltip = "Share of printable text in this block"
        self._displayed_count = 0
        self._count_timer: Timer | None = None
        self._loading_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        yield Header(icon="◆")
        yield HorizontalGroup(
            self._inode_label,
            self._meta_label,
            Label("", id="result-info-spacer"),
            self._text_gauge,
            self._block_count_label,
            id="result-info",
        )
        yield self._block_card
        yield Horizontal(
            HorizontalGroup(
                Button("Go back", id="go-back-button", variant="default"),
                id="result-actions-left",
            ),
            HorizontalGroup(
                self._previous_button,
                self._add_block_button,
                self._next_button,
                id="block-buttons-container",
            ),
            HorizontalGroup(self._save_button, id="result-actions-right"),
            id="result-actions",
            classes="action-bar",
        )
        yield Footer()
        log.debug("result - Result screen composed")

    def set(self, partition: str, block_size: int, inode: int) -> None:
        self._saver.reset_results()
        self._selected_inodes.clear()
        self._save_button.disabled = True
        self._partition = partition
        self._block_size = block_size
        self._inode = inode
        self._update_ui()
        self._set_block_count(0, animate=False)
        self._refresh_count_badge()
        self._refresh_actions()
        self.set_focus(self._add_block_button)
        self._cascade_in()

    def on_screen_resume(self) -> None:
        # Results are cleared by the saver once written to disk: keep the UI in sync.
        if self._saver.get_blocks_to_save_count() == 0 and self._selected_inodes:
            self._selected_inodes.clear()
            self._set_block_count(0)
            self._save_button.disabled = True
            self._refresh_count_badge()
            self._refresh_selection_state()
            self._refresh_actions()

    def _update_ui(self) -> None:
        self._update_inode_label()
        self._update_block_content()
        self._refresh_selection_state()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        self._previous_button.disabled = self._inode <= 0
        self._add_block_button.disabled = not self._raw_block_content
        if self.is_mounted:
            focused = self.focused
            if focused is None or focused.disabled:
                # Never leave keyboard focus on a button that just got disabled.
                self.set_focus(
                    self._next_button
                    if self._add_block_button.disabled
                    else self._add_block_button
                )
            # Footer keys follow check_action (e.g. "s Save" once a block is added).
            self.refresh_bindings()

    def _update_text_gauge(self) -> None:
        raw = self._raw_block_content
        gauge = self._text_gauge
        for level in ("-high", "-mid", "-low"):
            gauge.remove_class(level)
        if not raw:
            gauge.update("")
            return
        printable = sum(1 for char in raw if char.isprintable() or char in "\n\t")
        ratio = printable / len(raw)
        filled = round(ratio * _GAUGE_CELLS)
        bar = "▰" * filled + "▱" * (_GAUGE_CELLS - filled)
        gauge.update(f"{bar} {ratio:4.0%} text")
        gauge.add_class("-high" if ratio >= 0.8 else "-mid" if ratio >= 0.4 else "-low")

    def _update_inode_label(self) -> None:
        self._inode_label.update(f"Inode {self._inode}")
        self._meta_label.update(
            f"{self._partition} · {self._block_size:,} B blocks"
            if self._partition
            else ""
        )

    def _update_block_content(self) -> None:
        self._block_content.clear()
        try:
            self._raw_block_content = decode_result(
                read_block(self._partition, self._block_size, self._inode)
            )
            self._block_content.write(get_printable(self._raw_block_content))
            self._block_card.remove_class("-error")
            log.info("Block content updated")
        except BlockExtractionError as error:
            self._raw_block_content = None
            log.error("result - Cannot read block %d: %s", self._inode, error_tag(error))
            self._block_content.write(f"Cannot read block {self._inode}")
            self._block_card.add_class("-error")
            self.notify(error.user_message, severity="error")
        self._update_text_gauge()
        self._fade_in_content()

    def _refresh_selection_state(self) -> None:
        card = self._block_card
        in_selection = self._inode in self._selected_inodes
        card.set_class(in_selection, "-selected")
        if card.has_class("-error"):
            card.border_subtitle = f"✖ unreadable · inode {self._inode}"
        elif in_selection:
            card.border_subtitle = "✓ in selection"
        elif self._block_size:
            card.border_subtitle = f"inode {self._inode} · {self._block_size:,} bytes"
        else:
            card.border_subtitle = f"inode {self._inode}"

    def _refresh_count_badge(self) -> None:
        has_blocks = bool(self._selected_inodes)
        self._block_count_label.set_class(has_blocks, "-success")
        self._block_count_label.set_class(not has_blocks, "-primary")

    # ------------------------------------------------------------------ motion

    def _animations_enabled(self) -> bool:
        return self.is_mounted and motion.enabled(self)

    def _fade_in_content(self) -> None:
        """The new block's text fades in. The read is synchronous and instant,
        so there is no artificial loading delay: browsing with arrows stays fast."""
        self._stop_loading()
        if not self._animations_enabled():
            return
        motion.fade_in(self._block_content, duration=motion.FAST)

    def _stop_loading(self) -> None:
        if self._loading_timer is not None:
            self._loading_timer.stop()
            self._loading_timer = None
        if self._block_content.loading:
            self._block_content.loading = False

    def _set_block_count(self, count: int, *, animate: bool = True) -> None:
        """Update the counter badge; larger jumps tick through the numbers."""
        self._stop_count_tween()
        start = self._displayed_count
        self._displayed_count = count
        if not animate or abs(count - start) <= 1 or not self._animations_enabled():
            self._block_count_label.update(_block_count_text(count))
            return
        steps = list(range(start, count, 1 if count > start else -1))[1:] + [count]
        steps = steps[-_COUNT_TWEEN_MAX_STEPS:]
        interval = _COUNT_TWEEN_SECONDS / len(steps)
        self._block_count_label.update(_block_count_text(steps.pop(0)))

        def tick() -> None:
            if not steps:
                self._stop_count_tween()
                return
            self._block_count_label.update(_block_count_text(steps.pop(0)))

        self._count_timer = self.set_interval(interval, tick)

    def _stop_count_tween(self) -> None:
        if self._count_timer is not None:
            self._count_timer.stop()
            self._count_timer = None
            self._block_count_label.update(_block_count_text(self._displayed_count))

    def _flash_count_badge(self) -> None:
        if self._animations_enabled():
            motion.flash(self._block_count_label, self.app.current_theme.success or "green")

    def _cascade_in(self) -> None:
        if self._animations_enabled():
            motion.stagger_in(
                self.query("#result-info, #block-card, #result-actions").results(),
                step=0.07,
                duration=motion.BASE,
            )

    def on_screen_suspend(self) -> None:
        # Never leave timers running on a hidden screen.
        self._stop_loading()
        self._stop_count_tween()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        actions = {
            "go-back-button": self._handle_go_back,
            "previous-button": self._handle_previous,
            "add-block-button": self._handle_add_block,
            "next-button": self._handle_next,
            "save-button": self._handle_save,
        }

        if button_id in actions:
            await actions[button_id]()

    async def _handle_go_back(self) -> None:
        log.info("Go back button pressed")
        self.app.pop_screen()

    async def _handle_previous(self) -> None:
        if self._inode > 0:
            log.info("Previous button pressed")
            self._inode -= 1
            self._update_ui()

    async def _handle_add_block(self) -> None:
        if self._raw_block_content:
            log.info("Add block button pressed")
            already_selected = self._inode in self._selected_inodes
            self._saver.add_result(self._inode, self._raw_block_content)
            self._selected_inodes.add(self._inode)
            self._set_block_count(self._saver.get_blocks_to_save_count())
            self._save_button.disabled = False
            self._refresh_count_badge()
            self._refresh_selection_state()
            self._refresh_actions()
            if not already_selected:
                self._flash_count_badge()
                self.notify(
                    f"Block {self._inode} added to selection",
                    title="✓ Added",
                    timeout=2.5,
                    markup=False,
                )

    async def _handle_next(self) -> None:
        log.info("Next button pressed")
        self._inode += 1
        self._update_ui()

    async def _handle_save(self) -> None:
        log.info("Save button pressed")
        cast(SaveScreen, self.app.get_screen("save")).set_saver(self._saver)
        await self.app.push_screen("save")

    async def action_go_back(self) -> None:
        await self._handle_go_back()

    async def action_previous(self) -> None:
        await self._handle_previous()

    async def action_add_block(self) -> None:
        await self._handle_add_block()

    async def action_next(self) -> None:
        await self._handle_next()

    async def action_save(self) -> None:
        await self._handle_save()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "previous" and self._inode <= 0:
            return None
        if action == "save" and self._save_button.disabled:
            return None
        if action == "add_block" and not self._raw_block_content:
            return None
        return True
