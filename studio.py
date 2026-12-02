"""Job orchestration for the local lesson editor."""

import json
import logging
import re
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Lock
from urllib.parse import quote
from uuid import uuid4

BASE = Path(__file__).resolve().parent
VIDEO_TYPES = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".mpeg", ".mpg"}
WORDS = re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*", re.UNICODE)
STOP = {"это", "того", "этом", "этой", "есть", "если", "для", "как", "или", "что", "при", "они",
        "ещё", "так", "the", "and", "for", "with", "this", "that", "from", "are"}
EMPTY_SELECTION = "В заданный объём не поместился ни один тезис. Увеличьте лимит и повторите отбор."
STALE_SELECTION = "Отбор уже изменился. Обновите страницу и проверьте текущие разделы."


def word_count(sections):
    return sum(len(WORDS.findall(text)) for sec in sections for text in [sec["title"], *sec["bullets"]])


def validate_budget(mode, budget):
    max_budget = 100 if mode == "slides" else 20000
    if mode not in ("slides", "words") or type(budget) is not int or not 1 <= budget <= max_budget:
        raise ValueError("Задайте от 1 до 100 слайдов или от 1 до 20 000 слов.")


def _terms(text):
    result = set()
    for word in WORDS.findall(text.casefold()):
        if len(word) == 1 and word.isascii() and word.isalpha() and word not in {"a", "i"}:
            result.add(word)
        elif len(word) >= 3 and word not in STOP:
            # Match common Russian inflections such as «прямой» and «прямая».
            result.add(word[:4] if re.fullmatch("[а-яё]{5,}", word) else word)
    return result


def add_explanations(sections, material, source, allowance=None):
    # An attached URL on its own line identifies the source of following paragraphs.
    passages = []
    for number, line in enumerate(material.splitlines(), 1):
        line = line.strip()
        if re.fullmatch(r"https?://[^\s<>]+", line):
            source = line
        elif line and (len(WORDS.findall(line)) >= 8 or re.search(r"[.!?=]", line)):
            citation = source if source.startswith(("http://", "https://")) else f"{source}, строка {number}"
            passages.append((line, citation, _terms(line)))
    queries = [_terms(" ".join([sec["title"], *sec["bullets"]])) for sec in sections]
    frequency = Counter(term for query in queries for term in query)
    matches = []
    for section_index, query in enumerate(queries):
        title = _terms(sections[section_index]["title"])
        for i, (line, _, terms) in enumerate(passages):
            shared = query & terms
            if len(shared) < 2:
                continue
            lead = line.partition(".")[0]
            lead_terms = _terms(lead) if len(WORDS.findall(lead)) <= 5 else set()
            score = sum((1 + (term in title) + 2 * (term in lead_terms)) / frequency[term]
                        for term in shared) / (len(terms) * len(query)) ** 0.5
            matches.append((-score, section_index, i))
    used = set()
    for _, section_index, i in sorted(matches):
        sec = sections[section_index]
        if sec["extras"] or i in used:
            continue
        line, citation, _ = passages[i]
        cost = len(WORDS.findall(line))
        if allowance is not None and cost > allowance:
            continue
        sec["extras"] = [{"text": line, "source": citation}]
        used.add(i)
        if allowance is not None:
            allowance -= cost


class Jobs:
    def __init__(self, storage, model=None):
        self.storage = Path(storage)
        self.model = model
        self.records = {}
        self.prepared = {}
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lesson")

    def snapshot(self, key):
        with self.lock:
            return deepcopy(self.records[key])

    def update(self, key, **values):
        with self.lock:
            self.records[key].update(values)

    def submit(self, fields):
        def field(name, fallback):
            return fields[name].text() if name in fields else fallback

        demo = field("demo", "") == "1"
        mode = field("mode", "slides")
        budget = int(field("budget", "3" if mode == "slides" else "300"))
        validate_budget(mode, budget)
        language = field("language", "ru")
        if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z]{2,8})?", language):
            raise ValueError("Проверьте код языка.")
        key = uuid4().hex
        root = self.storage / key
        root.mkdir()
        video = subs = None
        source = material = ""
        try:
            if not demo:
                upload = fields.get("video")
                suffix = Path(upload.filename or "").suffix.lower() if upload else ""
                if suffix not in VIDEO_TYPES:
                    raise ValueError("Выберите видео MP4, WebM, MOV, MKV, AVI или MPEG.")
                video = root / ("video" + suffix)
                upload.save(video)
                sub = fields.get("subtitles")
                if sub and sub.size:
                    suffix = Path(sub.filename or "").suffix.lower()
                    if suffix not in {".srt", ".vtt"}:
                        raise ValueError("Поддерживаются субтитры SRT и VTT.")
                    subs = root / ("transcript" + suffix)
                    sub.save(subs, 8 * 1024 * 1024)
            doc = fields.get("material")
            if doc and doc.size:
                material = doc.text(256 * 1024)
                source = Path(doc.filename or "Учебный материал").name
            with self.lock:
                self.records[key] = {
                    "id": key, "status": "queued", "progress": 0, "mode": mode, "budget": budget,
                    "sections": [], "warnings": [], "video_url": None, "message": "В очереди",
                }
            self.pool.submit(self._run, key, demo, video, subs, language, material, source)
        except Exception:
            shutil.rmtree(root)
            with self.lock:
                self.records.pop(key, None)
            raise
        return key

    def _run(self, key, demo, video, subs, language, material, source):
        from time import monotonic
        began = monotonic()
        root = self.storage / key
        state = self.snapshot(key)
        try:
            self.update(key, status="running", progress=3, message="Подготовка урока")
            if demo:
                example = BASE / "examples" / "demo"
                shutil.copytree(example, root, dirs_exist_ok=True)
                lesson = json.loads((root / "lesson.json").read_text(encoding="utf-8-sig"))
                video = root / "video.mp4"
                if not material and (root / "material.txt").is_file():
                    source = "material.txt"
                    material = (root / source).read_text(encoding="utf-8-sig")
            else:
                from media_pipeline import extract
                def report(percent, message):
                    self.update(key, progress=int(4 + .72 * min(100, max(0, percent))), message=message)
                lesson = extract(video, root, language, subtitles=subs, progress=report)

            def selection_progress(percent, message):
                self.update(key, progress=percent, message=message)

            prepared = (lesson, material, source)
            result = self._select(key, prepared, state["mode"], state["budget"], selection_progress)
            with self.lock:
                self.prepared[key] = prepared
            self.update(key, status="ready", progress=100, message="Можно редактировать",
                        selection_revision=1, **result,
                        video_url=f"/api/jobs/{key}/asset/{video.name}" if video.is_file() else None,
                        elapsed_seconds=round(monotonic() - began, 2))
        except Exception as exc:
            logger = logging.getLogger(__name__)
            logger.exception("Lesson processing failed (%s)", key)
            try:
                shutil.rmtree(root)
            except FileNotFoundError:
                pass
            except OSError:
                logger.exception("Failed to remove temporary files (%s)", key)
            self.update(key, status="error", message=str(exc) or "Ошибка обработки урока.")

    def _select(self, key, prepared, mode, budget, progress=None):
        from selection import select
        from variables import recognize_variables

        lesson, material, source = prepared
        if progress:
            progress(80, "Поиск границ тем и отбор тезисов")
        result = select(lesson, mode, budget, model=self.model)
        sections = result["sections"]
        warnings = list(lesson.get("warnings", [])) + list(result.get("warnings", []))
        if not sections:
            warnings.append(EMPTY_SELECTION)
            return {**result, "warnings": warnings}
        if progress:
            progress(93, "Привязка кадров и учебных материалов")
        root = (self.storage / key).resolve()
        from_speech = lesson.get("transcript_source") == "whisper"
        for sec in sections:
            sec["extras"] = []
            for source_bullet in sec.get("bullet_sources", []):
                variables = recognize_variables(source_bullet["text"], from_speech=from_speech)
                additions = source_bullet.pop("speech_variables", [])
                if from_speech and additions:
                    variables = list(dict.fromkeys([*variables, *additions]))
                if variables:
                    source_bullet["variables"] = variables
            frame = sec.get("frame")
            if frame:
                path = (root / frame["path"]).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    raise ValueError("Не найден кадр выбранного раздела.")
                sec["frame"] = {**frame, "url": f"/api/jobs/{key}/asset/" + quote(path.relative_to(root).as_posix())}
        if material:
            room = budget - word_count(sections) if mode == "words" else None
            add_explanations(sections, material, source, room)
            if not any(sec["extras"] for sec in sections):
                warnings.append("В разрешённом материале не нашлось подходящего пояснения в пределах объёма.")
        return {**result, "warnings": warnings}

    def reselect(self, key, request):
        mode, budget = request.get("mode"), request.get("budget")
        validate_budget(mode, budget)
        revision = request.get("selection_revision")
        with self.lock:
            state = self.records[key]
            if state["status"] != "ready":
                raise ValueError("Дождитесь готовности урока.")
            current = state["selection_revision"]
            if type(revision) is not int or not 1 <= revision <= current:
                raise ValueError(STALE_SELECTION)
            if revision >= current - 1 and (mode, budget) == (state["mode"], state["budget"]):
                return deepcopy(state)
            if revision != current:
                raise ValueError(STALE_SELECTION)
            prepared = self.prepared[key]

        result = self._select(key, prepared, mode, budget)
        if not result["sections"]:
            raise ValueError(EMPTY_SELECTION)
        with self.lock:
            if revision != state["selection_revision"]:
                raise ValueError(STALE_SELECTION)
            state.update(mode=mode, budget=budget, selection_revision=revision + 1, **result)
            return deepcopy(state)

    def asset(self, key, name):
        state = self.snapshot(key)
        allowed = {sec["frame"]["path"] for sec in state["sections"] if sec.get("frame")}
        if state["video_url"]:
            allowed.add(state["video_url"].rsplit("/", 1)[1])
        if name not in {Path(p).as_posix() for p in allowed}:
            raise KeyError(name)
        return self.storage / key / name

    def export(self, key, request):
        from exporters import render
        state = self.snapshot(key)
        if state["status"] != "ready":
            raise ValueError("Дождитесь готовности урока.")
        revision = request.get("selection_revision", 1)
        if type(revision) is not int or revision != state["selection_revision"]:
            raise ValueError(STALE_SELECTION)
        sections = state["sections"]
        if not sections:
            raise ValueError(EMPTY_SELECTION)
        edits = request.get("sections")
        if not isinstance(edits, list) or len(edits) != len(sections):
            raise ValueError("Число разделов изменилось. Обновите редактор.")
        for sec, edit in zip(sections, edits):
            if not isinstance(edit, dict):
                raise ValueError("Ожидался раздел с заголовком и тезисами.")  # noqa: TRY004 -- invalid HTTP payload
            title, bullets = edit.get("title"), edit.get("bullets")
            if not isinstance(title, str) or not title.strip() or not isinstance(bullets, list) or not bullets:
                raise ValueError("Заполните заголовок и хотя бы один тезис каждого раздела.")
            if any(not isinstance(b, str) or not b.strip() for b in bullets):
                raise ValueError("Обнаружен пустой тезис.")
            sec.update(title=title.strip(), bullets=[b.strip() for b in bullets])
        if state["mode"] == "words":
            extra = sum(len(WORDS.findall(x["text"])) for sec in sections for x in sec["extras"])
            if word_count(sections) + extra > state["budget"]:
                raise ValueError("Текст превышает заданный объём статьи.")
        fmt = request.get("format")
        if fmt not in {"pptx", "docx", "html"}:
            raise ValueError("Выберите формат PPTX, DOCX или HTML.")
        return fmt, render(fmt, sections, self.storage / key)
