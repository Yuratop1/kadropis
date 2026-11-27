import unittest
from base64 import b64decode
from copy import deepcopy
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from docx import Document
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from exporters import render

OCR_NOISE = "OCR_NOISE_SENTINEL 0lI ?! ///"


class ArticleParser(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.text = []
        self.captions = []
        self.caption = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "figcaption":
            self.caption = []

    def handle_endtag(self, tag):
        if tag == "figcaption" and self.caption is not None:
            self.captions.append("".join(self.caption))
            self.caption = None

    def handle_data(self, data):
        self.text.append(data)
        if self.caption is not None:
            self.caption.append(data)


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "lesson"
        (self.root / "frames").mkdir(parents=True)
        self.frame_path = self.root / "frames" / "кадр.png"
        Image.new("RGB", (24, 72), "teal").save(self.frame_path)
        self.sections = [
            {
                "title": "Координаты",
                "start": 65,
                "end": 86,
                "bullets": ["Начало отсчёта — точка O."],
                "frame": {"time": 68, "path": "frames/кадр.png", "ocr": OCR_NOISE},
                "extras": [
                    {"text": "Рассмотрим пример.", "source": "Учебник геометрии"}
                ],
            },
            {
                "title": "Шкала",
                "start": 86,
                "end": 110,
                "bullets": ["Разметим шкалу."],
                "frame": None,
                "extras": [],
            },
        ]

    def assert_lesson_contents(self, text):
        for expected in (
            "Координаты",
            "Начало отсчёта — точка O.",
            "Рассмотрим пример.",
            "Учебник геометрии",
            "Шкала",
            "Разметим шкалу.",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        for second in (5, 8, 26):
            self.assertRegex(text, rf"(?<!\d)0?1:{second:02d}(?!\d)")

    def assert_embedded_office_frame(self, data, folder, main_part):
        with ZipFile(BytesIO(data)) as package:
            self.assertIsNone(package.testzip())
            self.assertIn(main_part, package.namelist())
            media = [
                path
                for path in package.namelist()
                if path.startswith(f"{folder}/media/")
            ]
            self.assertEqual(len(media), 1)
            with Image.open(BytesIO(package.read(media[0]))) as image:
                self.assertAlmostEqual(image.width / image.height, 1 / 3, places=2)
                image.verify()
            for path in package.namelist():
                if path.endswith(".rels"):
                    for relation in ElementTree.fromstring(package.read(path)):
                        if relation.get("TargetMode") == "External":
                            self.assertTrue(
                                relation.get("Type", "").endswith("/hyperlink")
                            )

    def assert_frame_caption(self, candidates):
        bullet = self.sections[0]["bullets"][0]
        captions = [" ".join(text.split()) for text in candidates]
        matching = [text for text in captions if bullet in text]
        self.assertTrue(matching, "Frame caption omits the original lesson bullet")
        self.assertRegex("\n".join(matching), r"(?<!\d)0?1:08(?!\d)")

    def assert_clean_office_caption(self, data, part, property_tag, candidates):
        with ZipFile(BytesIO(data)) as package:
            for path in package.namelist():
                if path.endswith(".xml"):
                    self.assertFalse(b"OCR_NOISE_SENTINEL" in package.read(path), path)
            xml = ElementTree.fromstring(package.read(part))
        descriptions = [
            element.attrib["descr"]
            for element in xml.findall(f".//{{*}}{property_tag}")
            if "descr" in element.attrib
        ]
        self.assert_frame_caption(descriptions)
        self.assert_frame_caption(candidates)

    def test_docx_reopens_with_lesson_contents_and_embedded_frame(self):
        data = render("docx", self.sections, self.root)
        self.assert_embedded_office_frame(data, "word", "word/document.xml")
        document = Document(BytesIO(data))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        self.assert_lesson_contents("\n".join(paragraphs))
        self.assert_clean_office_caption(data, "word/document.xml", "docPr", paragraphs)
        self.assertEqual(len(document.inline_shapes), 1)
        frame = document.inline_shapes[0]
        self.assertAlmostEqual(frame.width / frame.height, 1 / 3, places=2)
        page = document.sections[0]
        self.assertLessEqual(
            frame.width, page.page_width - page.left_margin - page.right_margin
        )

    def test_pptx_reopens_with_one_slide_per_section_and_unclipped_frame(self):
        data = render("pptx", self.sections, self.root)
        self.assert_embedded_office_frame(data, "ppt", "ppt/presentation.xml")
        deck = Presentation(BytesIO(data))
        self.assertEqual(len(deck.slides), len(self.sections))
        visible = []
        contents = []
        for slide in deck.slides:
            text = "\n".join(
                shape.text for shape in slide.shapes if shape.has_text_frame
            )
            visible.append(text)
            contents.append(text)
            if slide.has_notes_slide:
                contents.append(slide.notes_slide.notes_text_frame.text)
        self.assert_lesson_contents("\n".join(contents))
        self.assert_clean_office_caption(
            data,
            "ppt/slides/slide1.xml",
            "cNvPr",
            [shape.text for shape in deck.slides[0].shapes if shape.has_text_frame],
        )
        self.assertIn("Координаты", visible[0])
        self.assertIn("Шкала", visible[1])
        pictures = [
            shape
            for shape in deck.slides[0].shapes
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
        ]
        self.assertEqual(len(pictures), 1)
        picture = pictures[0]
        self.assertAlmostEqual(picture.width / picture.height, 1 / 3, places=2)
        for side in (
            picture.crop_top,
            picture.crop_bottom,
            picture.crop_left,
            picture.crop_right,
        ):
            self.assertEqual(side, 0)
        self.assertGreaterEqual(picture.left, 0)
        self.assertGreaterEqual(picture.top, 0)
        self.assertLessEqual(picture.left + picture.width, deck.slide_width)
        self.assertLessEqual(picture.top + picture.height, deck.slide_height)

    def test_pptx_preserves_long_content_in_notes_with_no_additional_slides(self):
        text = " ".join(f"Подробность-{index:04d}" for index in range(500))
        extra = " ".join(f"Пояснение-{index:04d}" for index in range(500))
        self.sections[0]["bullets"].append(text)
        self.sections[0]["extras"].append({"text": extra, "source": "Справочник"})
        deck = Presentation(BytesIO(render("pptx", self.sections, self.root)))
        self.assertEqual(len(deck.slides), len(self.sections))
        slide = deck.slides[0]
        visible = "\n".join(
            shape.text for shape in slide.shapes if shape.has_text_frame
        )
        self.assertRegex(visible.lower(), r"заметк[а-я]+")
        self.assertNotIn(text, visible)
        notes = " ".join(slide.notes_slide.notes_text_frame.text.split())
        for expected in (text, extra, "Справочник"):
            self.assertIn(expected, notes)

    def test_html_preserves_contents_and_embeds_the_frame_as_data(self):
        html = render("html", self.sections, self.root).decode("utf-8")
        article = ArticleParser(html)
        self.assert_lesson_contents("\n".join(article.text))
        self.assertFalse("OCR_NOISE_SENTINEL" in html)
        self.assert_frame_caption(article.captions)
        images = [attrs for tag, attrs in article.tags if tag == "img"]
        self.assertEqual(len(images), 1)
        self.assert_frame_caption([images[0].get("alt", "")])
        header, content = images[0]["src"].split(",", 1)
        self.assertRegex(header, r"^data:image/(png|jpeg);base64$")
        with Image.open(BytesIO(b64decode(content, validate=True))) as image:
            self.assertAlmostEqual(image.width / image.height, 1 / 3, places=2)
        for tag, attrs in article.tags:
            self.assertNotIn(tag, {"script", "link", "iframe", "object", "embed"})
            if tag != "img":
                self.assertNotIn("src", attrs)

    def test_html_treats_markup_in_sections_as_text(self):
        markup = '<script>alert("lesson")</script> & текст'
        self.sections[0]["title"] = markup
        self.sections[0]["bullets"] = [markup]
        self.sections[0]["extras"] = [{"text": markup, "source": "javascript:alert(1)"}]
        article = ArticleParser(
            render("html", self.sections, self.root).decode("utf-8")
        )
        self.assertGreaterEqual("\n".join(article.text).count(markup), 3)
        image = next(attrs for tag, attrs in article.tags if tag == "img")
        self.assertIn(markup, image["alt"])
        for tag, attrs in article.tags:
            self.assertNotEqual(tag, "script")
            self.assertFalse(attrs.get("href", "").lower().startswith("javascript:"))

    def test_articles_keep_all_text_across_multiple_pages_of_content(self):
        text = " ".join(f"Подробность-{index:04d}" for index in range(700))
        self.sections[0]["bullets"] = [text]
        document = Document(BytesIO(render("docx", self.sections, self.root)))
        html = ArticleParser(render("html", self.sections, self.root).decode("utf-8"))
        self.assertIn(
            text, " ".join(" ".join(p.text for p in document.paragraphs).split())
        )
        self.assertIn(text, " ".join(" ".join(html.text).split()))

    def test_http_source_is_a_clickable_link_in_all_formats(self):
        first_url = "https://example.org/lesson?topic=axes&chapter=1"
        second_url = "http://example.org/lesson?topic=scales"
        self.sections[0]["extras"][0]["source"] = first_url
        self.sections[0]["extras"].append(
            {"text": "Деления шкалы.", "source": second_url}
        )

        article = ArticleParser(
            render("html", self.sections, self.root).decode("utf-8")
        )
        links = [attrs.get("href") for tag, attrs in article.tags if tag == "a"]
        self.assertEqual(links, [first_url, second_url])

        document = Document(BytesIO(render("docx", self.sections, self.root)))
        links = [
            link.url
            for paragraph in document.paragraphs
            for link in paragraph.hyperlinks
        ]
        self.assertEqual(links, [first_url, second_url])

        deck = Presentation(BytesIO(render("pptx", self.sections, self.root)))
        slide = deck.slides[0]
        links = [shape.click_action.hyperlink.address for shape in slide.shapes]
        for shape in slide.shapes:
            if shape.has_text_frame:
                links.extend(
                    run.hyperlink.address
                    for p in shape.text_frame.paragraphs
                    for run in p.runs
                )
        self.assertIn(first_url, links)
        notes = slide.notes_slide.notes_text_frame
        links = [
            run.hyperlink.address
            for paragraph in notes.paragraphs
            for run in paragraph.runs
        ]
        self.assertIn(second_url, links)

    def test_rejects_unsupported_formats_and_empty_sections(self):
        with self.assertRaises(ValueError):
            render("pdf", self.sections, self.root)
        for format in ("docx", "pptx", "html"):
            with self.subTest(format=format), self.assertRaises(ValueError):
                render(format, [], self.root)

    def test_rejects_frame_paths_outside_the_root_and_absolute_paths(self):
        outside = self.directory / "outside.png"
        outside.write_bytes(self.frame_path.read_bytes())
        for path in ("../outside.png", str(self.frame_path)):
            sections = deepcopy(self.sections)
            sections[0]["frame"]["path"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                render("html", sections, self.root)


if __name__ == "__main__":
    unittest.main()
