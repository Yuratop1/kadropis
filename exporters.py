"""Offline lesson exports. Section selection and the slide budget belong to the caller."""

from __future__ import annotations

import re
import sys
from base64 import b64encode
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from io import BytesIO
from math import isfinite
from pathlib import Path, PureWindowsPath
from textwrap import shorten
from typing import cast
from unicodedata import east_asian_width
from urllib.parse import urlsplit

from PIL import Image, ImageFont, ImageOps

if sys.version_info >= (3, 13):
    from ntpath import isreserved as _reserved_path
else:

    def _reserved_path(name: str) -> bool:
        return any(
            PureWindowsPath(part).is_reserved() for part in PureWindowsPath(name).parts
        )


@dataclass(frozen=True)
class _Frame:
    data: bytes
    mime: str
    width: int
    height: int
    caption: str


@dataclass(frozen=True)
class _Extra:
    text: str
    source: str


@dataclass(frozen=True)
class _Section:
    title: str
    interval: str
    bullets: tuple[str, ...]
    frame: _Frame | None
    extras: tuple[_Extra, ...]


_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _text(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("Ожидалась строка текста.")
    return _INVALID_XML.sub("\ufffd", value.replace("\r\n", "\n").replace("\r", "\n"))


def _seconds(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
        or value < 0
    ):
        raise ValueError("Время должно быть конечным неотрицательным числом секунд.")
    return value


def _stamp(seconds: float) -> str:
    hours, remainder = divmod(int(seconds), 3600)
    minutes, seconds_part = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds_part:02d}"
    return f"{minutes:02d}:{seconds_part:02d}"


def _url(source: str) -> str | None:
    value = source.strip()
    if "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in ("https", "http") and parts.hostname:
            return value
    except ValueError:
        pass
    return None


def _read_frame(raw: dict, root: Path, bullets: tuple[str, ...]) -> _Frame:
    name = raw["path"]
    if not isinstance(name, (str, Path)) or not name:
        raise ValueError("Кадру требуется относительный путь.")
    relative = PureWindowsPath(name)
    if relative.anchor or any(part == ".." or ":" in part for part in relative.parts):
        raise ValueError("Путь к кадру должен находиться внутри папки урока.")
    # Windows device names also need to be rejected when preparing exports on Unix.
    if _reserved_path(str(relative)):
        raise ValueError("Недопустимое имя файла кадра.")
    try:
        path = root.joinpath(*relative.parts).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Путь к кадру выходит за пределы папки урока.")
        # Only raster decoders are needed for lesson snapshots.
        data = path.read_bytes()
        with Image.open(
            BytesIO(data), formats=("PNG", "JPEG", "WEBP", "BMP", "GIF")
        ) as original:
            original.load()
            fmt = original.format
            if fmt in ("PNG", "JPEG") and original.getexif().get(274, 1) == 1:
                width, height = original.size
                mime = "image/png" if fmt == "PNG" else "image/jpeg"
            else:
                oriented = ImageOps.exif_transpose(original).convert("RGBA")
                width, height = oriented.size
                encoded = BytesIO()
                oriented.save(encoded, format="PNG")
                data, mime = encoded.getvalue(), "image/png"
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Не удалось прочитать кадр {name}.") from exc
    caption = f"Кадр урока · {_stamp(_seconds(raw['time']))}"
    # Section titles can originate from OCR too. Ground the caption in the lesson's
    # selected speech without claiming that a transcript describes what is visible.
    thesis = next((bullet for bullet in bullets if bullet.strip()), "")
    excerpt = shorten(thesis, width=120, placeholder="…")
    if excerpt and excerpt != "…":
        caption += f" · Из объяснения: «{excerpt}»"
    return _Frame(data, mime, width, height, caption)


def _section(raw: dict, root: Path) -> _Section:
    start, end = _seconds(raw["start"]), _seconds(raw["end"])
    if end < start:
        raise ValueError("Конец раздела предшествует началу.")
    bullets = raw.get("bullets", [])
    extras = raw.get("extras", [])
    if not isinstance(bullets, list) or not isinstance(extras, list):
        raise TypeError("Тезисы и пояснения должны быть списками.")
    selected_bullets = tuple(_text(b) for b in bullets)
    frame = raw.get("frame")
    notes = tuple(_Extra(_text(e["text"]), _text(e["source"])) for e in extras)
    if any(not e.source.strip() for e in notes):
        raise ValueError("Для каждого пояснения требуется источник.")
    return _Section(
        _text(raw["title"]),
        f"{_stamp(start)} – {_stamp(end)}",
        selected_bullets,
        _read_frame(frame, root, selected_bullets) if frame is not None else None,
        notes,
    )


_CSS = """
:root { color-scheme: light; font: 1.05rem/1.6 Georgia, serif; color: #182c38; background: #f6f4ee; }
* { box-sizing: border-box; }
body { margin: 0; padding: 2rem 1rem; }
main { max-width: 54rem; margin: auto; padding: clamp(1.2rem, 5vw, 4rem); background: #fff; overflow-wrap: anywhere; }
header { border-bottom: 3px solid #237569; padding-bottom: 1rem; }
h1, h2, h3, .time, figcaption, .source { font-family: Arial, sans-serif; }
h1, h2, h3 { line-height: 1.2; margin: 0; }
h1 { font-size: clamp(1.8rem, 4vw, 2.8rem); }
h2 { font-size: 1.55rem; white-space: pre-wrap; }
h3 { font-size: 1rem; color: #205c55; }
section { padding: 2rem 0; border-bottom: 1px solid #cddbd7; }
.time, figcaption, .source { font-size: .88rem; color: #405861; }
.time { margin: .5rem 0 1rem; }
ul { padding-left: 1.4rem; }
li, .note, .source { white-space: pre-wrap; }
li + li { margin-top: .55rem; }
figure { margin: 1.5rem 0; }
img { display: block; width: auto; height: auto; max-width: 100%; max-height: 70vh; margin: 0 auto .6rem; object-fit: contain; }
aside { margin-top: 1.5rem; border-left: .24rem solid #48867b; padding: 1rem 1.25rem; background: #eff6f3; }
.note { margin: 1rem 0 .15rem; }
.source { margin: 0; }
a { color: #125c78; }
@media print {
  :root, main { background: white; }
  body, main { margin: 0; padding: 0; max-width: none; }
  h2, h3, .time { break-after: avoid; }
  img { max-height: 16cm; break-after: avoid; }
  section { padding: 1rem 0; }
}
"""


def _html(sections: list[_Section]) -> bytes:
    parts = [
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        (
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            "img-src data:; style-src 'unsafe-inline'\">"
        ),
        f"<title>Конспект видеоурока</title><style>{_CSS}</style></head>",
        "<body><main><header><h1>Конспект видеоурока</h1></header>",
    ]
    for section in sections:
        parts.extend(
            (
                "<section><h2>",
                escape(section.title),
                "</h2>",
                f'<p class="time">{escape(section.interval)}</p>',
            )
        )
        if section.bullets:
            parts.append("<ul>")
            parts.extend(f"<li>{escape(bullet)}</li>" for bullet in section.bullets)
            parts.append("</ul>")
        if frame := section.frame:
            uri = f"data:{frame.mime};base64,{b64encode(frame.data).decode('ascii')}"
            caption = escape(frame.caption)
            parts.append(
                f'<figure><img src="{uri}" alt="{caption}">'
                f"<figcaption>{caption}</figcaption></figure>"
            )
        if section.extras:
            parts.append("<aside><h3>Дополнительные пояснения</h3>")
            for extra in section.extras:
                source = escape(extra.source)
                if href := _url(extra.source):
                    source = f'<a href="{escape(href)}" rel="noreferrer">{source}</a>'
                parts.append(
                    f'<p class="note">{escape(extra.text)}</p>'
                    f'<p class="source">Источник: {source}</p>'
                )
            parts.append("</aside>")
        parts.append("</section>")
    parts.append("</main></body></html>")
    return "".join(parts).encode("utf-8")


def _docx(sections: list[_Section]) -> bytes:
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Emu, Inches, Mm, Pt, RGBColor
    from docx.styles.style import CharacterStyle, ParagraphStyle

    document = Document()
    document.core_properties.title = "Конспект видеоурока"
    page = document.sections[0]
    page_width, side_margin = Mm(210), Mm(21)
    page.page_width, page.page_height = page_width, Mm(297)
    page.left_margin = page.right_margin = side_margin
    page.top_margin = page.bottom_margin = Mm(20)
    content_width = page_width - 2 * side_margin

    styles = document.styles
    normal = cast(ParagraphStyle, styles["Normal"])
    normal.font.name = "Calibri"
    normal.font.size = Pt(11.5)
    normal.font.color.rgb = RGBColor.from_string("23364A")
    normal.paragraph_format.line_spacing = 1.2
    normal.paragraph_format.space_after = Pt(6)

    title = cast(ParagraphStyle, styles["Title"])
    title.font.name = normal.font.name
    title.font.size = Pt(28)
    title.font.color.rgb = RGBColor.from_string("000000")

    heading = cast(ParagraphStyle, styles["Heading 1"])
    heading.font.name = normal.font.name
    heading.font.size = Pt(19)
    heading.font.color.rgb = RGBColor.from_string("123F51")
    heading.paragraph_format.keep_together = False
    heading.paragraph_format.space_before = Pt(17)
    heading.paragraph_format.space_after = Pt(3)

    bullets = cast(ParagraphStyle, styles["List Bullet"])
    bullets.paragraph_format.space_after = Pt(5)
    bullets.paragraph_format.keep_together = False

    metadata = cast(ParagraphStyle, styles.add_style("Lesson Metadata", WD_STYLE_TYPE.PARAGRAPH))
    metadata.base_style = normal
    metadata.font.size = Pt(10)
    metadata.font.color.rgb = RGBColor.from_string("435B6B")

    extra_heading = cast(ParagraphStyle, styles["Heading 2"])
    extra_heading.font.name = normal.font.name
    extra_heading.font.size = Pt(13)
    extra_heading.font.color.rgb = RGBColor.from_string("14635D")
    extra_heading.paragraph_format.space_before = Pt(9)
    extra_heading.paragraph_format.space_after = Pt(4)

    extra_body = cast(ParagraphStyle, styles.add_style("Lesson Supplement", WD_STYLE_TYPE.PARAGRAPH))
    extra_body.base_style = normal
    extra_body.paragraph_format.left_indent = Mm(5)
    extra_body.paragraph_format.keep_with_next = True

    source_style = cast(ParagraphStyle, styles.add_style("Lesson Source", WD_STYLE_TYPE.PARAGRAPH))
    source_style.base_style = metadata
    source_style.paragraph_format.left_indent = Mm(5)
    source_style.paragraph_format.space_after = Pt(9)

    link_style = cast(CharacterStyle, styles.add_style("Lesson Link", WD_STYLE_TYPE.CHARACTER))
    link_style.font.color.rgb = RGBColor.from_string("075B88")
    link_style.font.underline = True

    document.add_paragraph("Конспект видеоурока", style=title)
    for section in sections:
        document.add_heading(section.title, level=1)
        interval = document.add_paragraph(section.interval, style=metadata)
        interval.paragraph_format.keep_with_next = True
        for bullet in section.bullets:
            document.add_paragraph(bullet, style=bullets)

        frame = section.frame
        if frame is not None:
            # Use the same scale on both axes, independently of the image DPI.
            scale = min(content_width / frame.width, Inches(4.5) / frame.height)
            figure = document.add_paragraph()
            figure.alignment = WD_ALIGN_PARAGRAPH.CENTER
            figure.paragraph_format.keep_with_next = True
            picture = figure.add_run().add_picture(
                BytesIO(frame.data),
                width=Emu(max(1, round(frame.width * scale))),
                height=Emu(max(1, round(frame.height * scale))),
            )
            picture._inline.docPr.set("descr", frame.caption)
            caption = document.add_paragraph(frame.caption, style=metadata)
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER

        if section.extras:
            document.add_heading("Дополнительные пояснения", level=2)
            for extra in section.extras:
                document.add_paragraph(extra.text, style=extra_body)
                source = document.add_paragraph("Источник · ", style=source_style)
                url = _url(extra.source)
                if url is None:
                    source.add_run(extra.source)
                    continue
                hyperlink = OxmlElement("w:hyperlink")
                hyperlink.set(
                    qn("r:id"),
                    source.part.relate_to(
                        url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True
                    ),
                )
                run = source.add_run(extra.source, style=link_style)
                hyperlink.append(run._element)
                source._p.append(hyperlink)

    output = BytesIO()
    document.save(output)
    return output.getvalue()


@lru_cache(maxsize=2)
def _slide_font(bold: bool):
    names = (
        ("arialbd.ttf", "LiberationSans-Bold.ttf")
        if bold
        else ("arial.ttf", "LiberationSans-Regular.ttf")
    )
    for name in names:
        try:
            return ImageFont.truetype(name, size=64)
        except OSError:
            continue
    return ImageFont.load_default(size=64)


@lru_cache(maxsize=4096)
def _glyph_width(char: str, bold: bool) -> float:
    advance = _slide_font(bold).getlength(char) / 64
    # Office may substitute a CJK font even if the local measurement font has no glyph.
    return max(1.0, advance) if east_asian_width(char) in ("W", "F") else advance


def _slide_preview(
    text: str, width: float, size: int, rows: int, *, bold: bool = False
) -> tuple[list[str], bool]:
    # Measure in ems, leaving some room for Office's font substitutions and kerning.
    capacity = width * 72 / size * 0.92
    limit = int(capacity * rows * 8) + 64
    pending = " ".join(text[:limit].split())
    lines = []
    while pending and len(lines) < rows:
        used = 0.0
        split_at = len(pending)
        for index, char in enumerate(pending):
            used += _glyph_width(char, bold)
            if used > capacity:
                space = pending.rfind(" ", 0, index + 1)
                split_at = space if space > 0 else max(1, index)
                break
        lines.append(pending[:split_at])
        pending = pending[split_at:].lstrip()
    shortened = bool(pending) or len(text) > limit
    if shortened and lines:
        last = lines[-1].rstrip()
        while last and sum(_glyph_width(c, bold) for c in last + "…") > capacity:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines or [""], shortened


def _pptx(sections: list[_Section]) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_AUTO_SIZE, MSO_VERTICAL_ANCHOR
    from pptx.util import Inches, Pt

    ink = RGBColor.from_string("202B3D")
    accent = RGBColor.from_string("1A615D")
    muted = RGBColor.from_string("485875")
    background = RGBColor.from_string("F9FAF7")
    panel = RGBColor.from_string("EAF4F1")

    deck = Presentation()
    deck.slide_width = Inches(13 + 1 / 3)
    deck.slide_height = Inches(7.5)
    deck.core_properties.title = "Материалы видеоурока"
    deck.core_properties.subject = "Тезисы и ключевые кадры видеоурока"

    def text_box(slide, lines, x, y, width, size, color=ink, bold=False, url=None):
        leading = size * 1.28
        height = (leading * len(lines) + 4) / 72
        shape = slide.shapes.add_textbox(
            Inches(x), Inches(y), Inches(width), Inches(height)
        )
        box = shape.text_frame
        box.margin_top = box.margin_bottom = box.margin_left = box.margin_right = Pt(0)
        box.auto_size = MSO_AUTO_SIZE.NONE
        box.word_wrap = False
        box.vertical_anchor = MSO_VERTICAL_ANCHOR.TOP
        for index, line in enumerate(lines):
            paragraph = box.add_paragraph() if index else box.paragraphs[0]
            paragraph.text = line
            paragraph.space_before = paragraph.space_after = Pt(0)
            paragraph.line_spacing = Pt(leading)
            paragraph.font.name = "Arial"
            paragraph.font.size = Pt(size)
            paragraph.font.bold = bold
            paragraph.font.color.rgb = color
            if url:
                for run in paragraph.runs:
                    run.hyperlink.address = url
        return height

    for section in sections:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = background
        full_width = 12.13
        left = 0.60
        width = 6.24 if section.frame else full_width
        text_box(slide, [section.interval], left, 0.36, full_width, 13, accent, True)
        title, overflow = _slide_preview(section.title, full_width, 29, 2, bold=True)
        text_box(slide, title, left, 0.69, full_width, 29, ink, True)

        y = 1.92
        body_end = 5.02 if section.extras else 6.86
        for index, bullet in enumerate(section.bullets):
            rows_left = int((body_end - y - 0.13) * 72 / (17 * 1.28))
            remaining = len(section.bullets) - index
            available_rows = min(rows_left, max(3, rows_left // remaining))
            if available_rows < 1:
                overflow = True
                break
            lines, shortened = _slide_preview(bullet, width - 0.36, 17, available_rows)
            text_box(slide, ["•"], left, y, 0.30, 16, accent)
            y += text_box(slide, lines, left + 0.36, y, width - 0.36, 17) + 0.07
            overflow |= shortened

        notes = [section.title, section.interval]
        notes.extend(f"• {bullet}" for bullet in section.bullets)
        if section.frame:
            frame = section.frame
            frame_x, frame_y, frame_w, frame_h = 7.26, 1.92, 5.47, 3.91
            scale = min(frame_w / frame.width, frame_h / frame.height)
            image_w, image_h = frame.width * scale, frame.height * scale
            picture = slide.shapes.add_picture(
                BytesIO(frame.data),
                Inches(frame_x + (frame_w - image_w) / 2),
                Inches(frame_y + (frame_h - image_h) / 2),
                Inches(image_w),
                Inches(image_h),
            )
            properties = picture.element.xpath("./p:nvPicPr/p:cNvPr")
            if properties:
                properties[0].set("descr", frame.caption)
            lines, shortened = _slide_preview(frame.caption, frame_w, 12, 4)
            text_box(slide, lines, frame_x, 6.02, frame_w, 12, muted)
            notes.append(frame.caption)
            overflow |= shortened

        if section.extras:
            heading = "Дополнительные пояснения"
            card = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE,
                Inches(left),
                Inches(5.20),
                Inches(width),
                Inches(1.61),
            )
            card.fill.solid()
            card.fill.fore_color.rgb = panel
            card.line.fill.background()
            text_box(
                slide, [heading], left + 0.20, 5.32, width - 0.40, 12, accent, True
            )
            extra = section.extras[0]
            lines, shortened = _slide_preview(extra.text, width - 0.40, 15, 2)
            text_box(slide, lines, left + 0.20, 5.61, width - 0.40, 15)
            source, shortened_source = _slide_preview(
                f"Источник · {extra.source}", width - 0.40, 12, 2
            )
            text_box(
                slide,
                source,
                left + 0.20,
                6.22,
                width - 0.40,
                12,
                muted,
                url=_url(extra.source),
            )
            overflow |= shortened or shortened_source or len(section.extras) > 1
            notes.append(heading)

        if overflow:
            text_box(
                slide,
                ["Полный текст в заметках к слайду"],
                left,
                7.03,
                full_width,
                12,
                muted,
            )
        notes_frame = slide.notes_slide.notes_text_frame
        if notes_frame is None:
            raise RuntimeError("В шаблоне презентации отсутствует поле заметок к слайду.")
        notes_frame.text = "\n".join(notes)
        for extra in section.extras:
            notes_frame.add_paragraph().text = extra.text
            paragraph = notes_frame.add_paragraph()
            paragraph.text = "Источник · "
            source_run = paragraph.add_run()
            source_run.text = extra.source
            if url := _url(extra.source):
                source_run.hyperlink.address = url

    stream = BytesIO()
    deck.save(stream)
    return stream.getvalue()


def render(format: str, sections: list[dict], root: Path) -> bytes:
    """Export selected sections in order. Frame paths are relative to the lesson root."""
    formats = {"html": _html, "pptx": _pptx, "docx": _docx}
    exporter = formats.get(format.lower()) if isinstance(format, str) else None
    if exporter is None:
        raise ValueError("Формат должен быть pptx, docx или html.")
    if not isinstance(sections, list) or not sections:
        raise ValueError("Нужен хотя бы один раздел урока.")
    base = Path(root).resolve()
    prepared = []
    for index, section in enumerate(sections, start=1):
        try:
            prepared.append(_section(section, base))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Раздел {index}: {exc}") from exc
    return exporter(prepared)
