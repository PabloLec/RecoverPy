"""Search result item model mapped to Textual list rows."""

from textual.content import Content
from textual.widgets import Label, ListItem

from recoverpy.lib.text.text_processing import get_inode, get_printable
from recoverpy.log.logger import error_tag, log

_HIGHLIGHT_STYLE = "bold $accent"
_ELLIPSIS = "…"


class SearchResult:
    def __init__(self, line: str, inode: int | None = None):
        self.inode = inode if inode is not None else get_inode(line)
        self.line = get_printable(line)
        self.list_item: ListItem | None = None
        self.label: Label | None = None
        self.inode_label: Label | None = None
        self.css_class = "search-result"

    def create_list_item(self) -> None:
        try:
            # Recovered data is untrusted: markup stays disabled on every label.
            self.inode_label = Label(
                str(self.inode), markup=False, classes="search-inode"
            )
            self.label = Label(str(self.line), markup=False, classes="search-line")
            self.list_item = ListItem(
                self.inode_label,
                self.label,
                classes=self.css_class,
                id=f"search-result-{self.inode}",
            )
        except RuntimeError as e:
            log.error("search_result - Error creating list item: %s", error_tag(e))
            return

    def render_preview(self, max_width: int, highlight: str = "") -> Content:
        """Return the preview line fitted to `max_width` cells.

        The window is shifted so that the first occurrence of `highlight` is
        visible, and every visible occurrence is styled with the accent color.
        Text is wrapped in `Content` verbatim, so it is never parsed as markup.
        """
        line = self.line
        match = line.find(highlight) if highlight else -1
        start = 0
        context = max(1, max_width // 4)
        prefix = ""
        if max_width > 0 and match > context:
            # Keep roughly a quarter of the row as leading context so the match
            # and what follows it (often the interesting part) stay visible.
            start = match - context
            prefix = _ELLIPSIS
        # Matches near the start are shown as-is: padding them into the
        # KWIC column left a large empty gap after the inode.
        visible = prefix + line[start:]
        content = Content(visible)
        if highlight:
            offset = visible.find(highlight)
            while offset >= 0:
                end = offset + len(highlight)
                content = content.stylize(_HIGHLIGHT_STYLE, offset, end)
                offset = visible.find(highlight, end)
        if max_width > 0:
            content = content.truncate(max_width, ellipsis=True)
        return content
