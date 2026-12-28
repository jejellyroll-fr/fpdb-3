"""Theme-aware formatting for the offline help document (#1291)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QTextCharFormat, QTextCursor, QTextDocument, QTextTable

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.ThemeManager import ThemeManager

# Leave some room above the WCAG text minimum for antialiased glyphs.
TEXT_CONTRAST = color_contrast.TEXT_MIN + color_contrast.INK_MARGIN


def _readable_pair(background: str, preferred_ink: str) -> tuple[str, str]:
    """Adjust the ground if even the strongest available ink misses the target."""
    ink = color_contrast.readable_on(preferred_ink, background, TEXT_CONTRAST)
    if color_contrast.contrast_ratio(ink, background) < TEXT_CONTRAST:
        background = color_contrast.readable_on(background, ink, TEXT_CONTRAST)
    return background, ink


def reading_palette() -> dict[str, str]:
    """Resolve the current application theme into readable document color pairs."""
    theme = ThemeManager().get_legacy_palette()
    base, text = _readable_pair(theme["base"], theme["text"])
    code, code_text = _readable_pair(theme["panel_alt"], theme["text"])
    header, header_text = _readable_pair(theme["table_header"], theme["table_header_text"])
    selection, selected_text = _readable_pair(theme["selection"], theme["highlighted_text"])
    ink = color_contrast.readable_on
    return {
        "base": base,
        "text": text,
        "link": ink(theme["accent_text"], base, TEXT_CONTRAST),
        "code": code,
        "code_text": code_text,
        "header": header,
        "header_text": header_text,
        "header_link": ink(theme["accent_text"], header, TEXT_CONTRAST),
        "border": ink(theme["border"], base, color_contrast.GRAPHIC_MIN),
        "selection": selection,
        "selected_text": selected_text,
    }


def _is_code(fmt: QTextCharFormat) -> bool:
    return any(family.casefold() == "monospace" for family in (fmt.fontFamilies() or []))


def _document_formats(
    document: QTextDocument, colors: dict[str, str]
) -> tuple[list[tuple[int, int, str, str | None]], list[int], dict[int, QTextTable]]:
    fragments: list[tuple[int, int, str, str | None]] = []
    code_blocks: list[int] = []
    tables: dict[int, QTextTable] = {}
    block = document.begin()
    while block.isValid():
        cursor = QTextCursor(block)
        table = cursor.currentTable()
        header = False
        if table is not None:
            tables[table.firstPosition()] = table
            header = table.cellAt(cursor).row() == 0
        if block.blockFormat().nonBreakableLines():
            code_blocks.append(block.position())
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fmt = fragment.charFormat()
            if fragment.isValid() and not fmt.isImageFormat():
                background = None
                if _is_code(fmt):
                    foreground, background = colors["code_text"], colors["code"]
                elif fmt.isAnchor():
                    foreground = colors["header_link"] if header else colors["link"]
                else:
                    foreground = colors["header_text"] if header else colors["text"]
                fragments.append((fragment.position(), fragment.length(), foreground, background))
            iterator += 1
        block = block.next()
    return fragments, code_blocks, tables


def _style_table(table: QTextTable, colors: dict[str, str]) -> None:
    table_format = table.format()
    table_format.setBorderBrush(QBrush(QColor(colors["border"])))
    table.setFormat(table_format)
    for row in range(table.rows()):
        for column in range(table.columns()):
            cell = table.cellAt(row, column)
            cell_format = cell.format()
            cell_format.setBackground(QColor(colors["header"] if row == 0 else colors["base"]))
            cell.setFormat(cell_format)


def style_document(document: QTextDocument, colors: dict[str, str]) -> None:
    """Apply colors without replacing Markdown text, anchors, images or positions."""
    fragments, code_blocks, tables = _document_formats(document, colors)
    edit = QTextCursor(document)
    edit.beginEditBlock()
    try:
        for table in tables.values():
            _style_table(table, colors)
        for position in code_blocks:
            edit.setPosition(position)
            block_format = edit.blockFormat()
            block_format.setBackground(QColor(colors["code"]))
            edit.setBlockFormat(block_format)
        for position, length, foreground, background in fragments:
            edit.setPosition(position)
            edit.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(foreground))
            if background:
                fmt.setBackground(QColor(background))
            edit.mergeCharFormat(fmt)
    finally:
        edit.endEditBlock()


def diagram_backing(image: QImage) -> QImage:
    """Give transparent artwork a contrasting ground while retaining source pixels.

    A neutral ground maximizes the minimum contrast of significant inks.
    Opaque images are unchanged. The same choice is used inline and in the viewer.
    """
    if image.isNull() or not image.hasAlphaChannel():
        return image
    sample = image.scaled(QSize(48, 48), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    colors: dict[tuple[int, int, int], list[float]] = {}
    for y in range(sample.height()):
        for x in range(sample.width()):
            color = sample.pixelColor(x, y)
            alpha = color.alphaF()
            if alpha < 0.02:
                continue
            rgb = (color.red(), color.green(), color.blue())
            key = (rgb[0] // 32, rgb[1] // 32, rgb[2] // 32)
            bucket = colors.setdefault(key, [0.0, 0.0, 0.0, 0.0])
            for index, channel in enumerate(rgb):
                bucket[index] += channel * alpha
            bucket[3] += alpha
    if not colors:
        return image
    # Ignore tiny antialiasing shades and retain the significant source inks.
    peak = max(bucket[3] for bucket in colors.values())
    inks = [
        f"#{round(red / weight):02x}{round(green / weight):02x}{round(blue / weight):02x}"
        for red, green, blue, weight in colors.values()
        if weight >= peak * 0.08
    ]
    grounds = ("#ffffff", "#101820", *(f"#{v:02x}{v:02x}{v:02x}" for v in range(32, 240, 8)))
    ground = max(grounds, key=lambda color: min(color_contrast.contrast_ratio(ink, color) for ink in inks))
    result = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(QColor(ground))
    painter = QPainter(result)
    painter.drawImage(0, 0, image)
    painter.end()
    return result
