"""Modelo de pantallas (Screen) independiente del formato de envío.

Una `Screen` se describe una sola vez (bloques + botones) y se puede dibujar de tres formas:

1. Rich Message con botones incrustados en el mensaje   (Bot API 10.3, el aspecto principal)
2. Rich Message + teclado inline clásico                (si los botones incrustados fallan)
3. Mensaje HTML clásico + teclado inline                (si el cliente/servidor no soporta Rich)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

from aiogram.types import (
    CopyTextButton,
    DisabledButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichBlockBlockQuotation,
    InputRichBlockButtons,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockExpandableBlockQuotation,
    InputRichBlockFooter,
    InputRichBlockList,
    InputRichBlockListItem,
    InputRichBlockParagraph,
    InputRichBlockPreformatted,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
    RichMessageButton,
    RichTextBold,
    RichTextCode,
    RichTextItalic,
    RichTextUrl,
)

from ..util import esc

# ----------------------------------------------------------------- texto en línea
Inline = Union[str, "B", "I", "Code", "Link", list, tuple]


@dataclass(frozen=True)
class B:
    t: object


@dataclass(frozen=True)
class I:  # noqa: E742
    t: object


@dataclass(frozen=True)
class Code:
    t: object


@dataclass(frozen=True)
class Link:
    t: object
    url: str


def b(*parts) -> B:
    return B(list(parts) if len(parts) != 1 else parts[0])


def i(*parts) -> I:
    return I(list(parts) if len(parts) != 1 else parts[0])


def code(*parts) -> Code:
    return Code(list(parts) if len(parts) != 1 else parts[0])


def link(text, url: str) -> Link:
    return Link(text, url)


def to_rich_text(x):
    if isinstance(x, str):
        return x
    if isinstance(x, (list, tuple)):
        return [to_rich_text(p) for p in x] or ""
    if isinstance(x, B):
        return RichTextBold(text=to_rich_text(x.t))
    if isinstance(x, I):
        return RichTextItalic(text=to_rich_text(x.t))
    if isinstance(x, Code):
        return RichTextCode(text=to_rich_text(x.t))
    if isinstance(x, Link):
        return RichTextUrl(text=to_rich_text(x.t), url=x.url)
    return str(x)


def to_html(x) -> str:
    if isinstance(x, str):
        return esc(x)
    if isinstance(x, (list, tuple)):
        return "".join(to_html(p) for p in x)
    if isinstance(x, B):
        return f"<b>{to_html(x.t)}</b>"
    if isinstance(x, I):
        return f"<i>{to_html(x.t)}</i>"
    if isinstance(x, Code):
        return f"<code>{to_html(x.t)}</code>"
    if isinstance(x, Link):
        return f'<a href="{esc(x.url).replace(chr(34), "&quot;")}">{to_html(x.t)}</a>'
    return esc(x)


def unbold(x):
    """Quita negritas anidadas (para usar dentro de un texto que ya va en negrita)."""
    if isinstance(x, B):
        return unbold(x.t)
    if isinstance(x, (list, tuple)):
        return [unbold(p) for p in x]
    if isinstance(x, (I, Code)):
        return type(x)(unbold(x.t))
    if isinstance(x, Link):
        return Link(unbold(x.t), x.url)
    return x


def to_plain(x) -> str:
    if isinstance(x, str):
        return x
    if isinstance(x, (list, tuple)):
        return "".join(to_plain(p) for p in x)
    if isinstance(x, (B, I, Code, Link)):
        return to_plain(x.t)
    return str(x)


# --------------------------------------------------------------------- bloques
@dataclass
class H:
    text: Inline
    size: int = 2


@dataclass
class P:
    text: Inline


@dataclass
class Bullets:
    items: list


@dataclass
class NumList:
    items: list  # [(titulo, meta|None)]
    start: int = 1


@dataclass
class KV:
    rows: list  # [(clave, valor)]


@dataclass
class Table:
    header: list
    rows: list
    caption: Optional[str] = None


@dataclass
class Quote:
    text: Inline
    expandable: bool = False


@dataclass
class Details:
    summary: Inline
    lines: list
    open: bool = False


@dataclass
class Rule:
    pass


@dataclass
class Footer:
    text: Inline


@dataclass
class Pre:
    text: str


@dataclass
class Btn:
    text: str
    cb: Optional[str] = None
    url: Optional[str] = None
    style: Optional[str] = None  # primary | success | danger
    copy: Optional[str] = None
    disabled: bool = False


@dataclass
class Screen:
    blocks: list = field(default_factory=list)
    keyboard: list = field(default_factory=list)  # list[list[Btn]]
    skip_entities: bool = True


# ----------------------------------------------------------- Rich Message (bloques)
def _para(x) -> InputRichBlockParagraph:
    return InputRichBlockParagraph(text=to_rich_text(x))


def _cell(x, header: bool = False, align: str = "left") -> RichBlockTableCell:
    return RichBlockTableCell(align=align, valign="middle", text=to_rich_text(x), is_header=True if header else None)


def _rich_block(blk):
    if isinstance(blk, H):
        return InputRichBlockSectionHeading(text=to_rich_text(blk.text), size=blk.size)
    if isinstance(blk, P):
        return _para(blk.text)
    if isinstance(blk, Bullets):
        return InputRichBlockList(items=[InputRichBlockListItem(blocks=[_para(it)]) for it in blk.items])
    if isinstance(blk, NumList):
        items = []
        for n, (title, meta) in enumerate(blk.items, start=blk.start):
            blocks = [_para(title)] + ([_para(meta)] if meta else [])
            items.append(InputRichBlockListItem(blocks=blocks, value=n, type="1"))
        return InputRichBlockList(items=items)
    if isinstance(blk, KV):
        cells = [[_cell(B(k)), _cell(v)] for k, v in blk.rows]
        return InputRichBlockTable(cells=cells, is_compact=True, is_bordered=False, is_striped=False)
    if isinstance(blk, Table):
        cells = [[_cell(B(h), header=True) for h in blk.header]] + [[_cell(c) for c in row] for row in blk.rows]
        return InputRichBlockTable(cells=cells, is_compact=True, is_bordered=True, is_striped=True, caption=blk.caption)
    if isinstance(blk, Quote):
        if blk.expandable:
            return InputRichBlockExpandableBlockQuotation(text=to_rich_text(blk.text))
        return InputRichBlockBlockQuotation(blocks=[_para(blk.text)])
    if isinstance(blk, Details):
        return InputRichBlockDetails(summary=to_rich_text(B(blk.summary)), blocks=[_para(line) for line in blk.lines] or [_para("—")], is_open=blk.open or None)
    if isinstance(blk, Rule):
        return InputRichBlockDivider()
    if isinstance(blk, Footer):
        return InputRichBlockFooter(text=to_rich_text(blk.text))
    if isinstance(blk, Pre):
        return InputRichBlockPreformatted(text=blk.text)
    raise TypeError(f"Bloque desconocido: {blk!r}")


def _rich_button(btn: Btn) -> RichMessageButton:
    kw: dict = {"text": btn.text}
    if btn.style:
        kw["style"] = btn.style
    if btn.disabled:
        kw["disabled"] = DisabledButton()
    elif btn.url:
        kw["url"] = btn.url
    elif btn.copy:
        kw["copy_text"] = CopyTextButton(text=btn.copy[:256])
    else:
        kw["callback_data"] = btn.cb or "noop"
    return RichMessageButton(**kw)


def _rows(keyboard: list) -> list[list[Btn]]:
    rows = []
    for row in keyboard:
        row = [bt for bt in row if bt is not None]
        for k in range(0, len(row), 8):
            rows.append(row[k : k + 8])
    return [r for r in rows if r]


def to_rich(screen: Screen, embed_buttons: bool = True) -> InputRichMessage:
    blocks = [_rich_block(blk) for blk in screen.blocks]
    if embed_buttons:
        for row in _rows(screen.keyboard):
            blocks.append(InputRichBlockButtons(buttons=[_rich_button(bt) for bt in row], align="center"))
    return InputRichMessage(blocks=blocks, skip_entity_detection=screen.skip_entities or None)


# ------------------------------------------------------------------ HTML clásico
def _html_block(blk) -> str:
    if isinstance(blk, H):
        return f"<b>{to_html(unbold(blk.text))}</b>"
    if isinstance(blk, P):
        return to_html(blk.text)
    if isinstance(blk, Bullets):
        return "\n".join(f"• {to_html(it)}" for it in blk.items)
    if isinstance(blk, NumList):
        out = []
        for n, (title, meta) in enumerate(blk.items, start=blk.start):
            out.append(f"<b>{n}.</b> {to_html(title)}" + (f"\n      {to_html(meta)}" if meta else ""))
        return "\n".join(out)
    if isinstance(blk, KV):
        return "\n".join(f"<b>{esc(k)}:</b> {to_html(v)}" for k, v in blk.rows)
    if isinstance(blk, Table):
        lines = [" · ".join(f"<b>{esc(h)}</b>" for h in blk.header)] + [" · ".join(to_html(c) for c in row) for row in blk.rows]
        return "\n".join(lines)
    if isinstance(blk, Quote):
        return f"<blockquote{' expandable' if blk.expandable else ''}>{to_html(blk.text)}</blockquote>"
    if isinstance(blk, Details):
        return "<blockquote expandable><b>" + to_html(unbold(blk.summary)) + "</b>\n" + "\n".join(to_html(x) for x in blk.lines) + "</blockquote>"
    if isinstance(blk, Rule):
        return "──────────"
    if isinstance(blk, Footer):
        return f"<i>{to_html(blk.text)}</i>"
    if isinstance(blk, Pre):
        return f"<pre>{esc(blk.text)}</pre>"
    return ""


def to_html_message(screen: Screen) -> str:
    text = "\n\n".join(h for h in (_html_block(b_) for b_ in screen.blocks) if h)
    return text[:4000] if text else "…"


# ----------------------------------------------------------- teclado inline clásico
_BTN_STYLE_OK = "style" in InlineKeyboardButton.model_fields


def to_markup(screen: Screen) -> Optional[InlineKeyboardMarkup]:
    rows = []
    for row in _rows(screen.keyboard):
        out = []
        for bt in row:
            kw: dict = {"text": bt.text}
            if bt.url and not bt.disabled:
                kw["url"] = bt.url
            elif bt.copy and not bt.disabled:
                kw["copy_text"] = CopyTextButton(text=bt.copy[:256])
            else:
                kw["callback_data"] = "noop" if bt.disabled else (bt.cb or "noop")
            if bt.style and _BTN_STYLE_OK:
                kw["style"] = bt.style
            out.append(InlineKeyboardButton(**kw))
        rows.append(out)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
