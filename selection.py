"""Select extractive, time-aligned lesson sections using the Python standard library."""

import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import pairwise
from math import isfinite, sqrt

_WORD = re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*")
_STOP = frozenset(
    """
a an and are as at be been but by can could did do does for from had has have here how i
i'll i'm if in is it it's its just me my now of ok okay on or our out so that that's the
their them then there these they this those to up was we we're well were what what's which
will with would yeah you your а в во для до же за и из или к как ко мы на но о об от по при
с со у что эти это этот
""".split()  # noqa: SIM905 -- compact vocabulary
)


def _tokens(text):
    words = _WORD.findall(text.casefold().replace("ё", "е"))
    return [word for word in words if word not in _STOP]


def _is_russian_transcript(sentences):
    text = " ".join(sentence["text"] for sentence in sentences).casefold()
    russian_letters = len(re.findall(r"[а-яё]", text))
    return russian_letters > 0 and russian_letters >= 2 * len(re.findall(r"[a-z]", text))


def _vectors(texts, *, tokenize=_tokens):
    counts = [Counter(tokenize(text)) for text in texts]
    frequencies = Counter(term for row in counts for term in row)
    idf = {
        term: 1 + math.log((1 + len(texts)) / (1 + count))
        for term, count in frequencies.items()
    }
    vectors = []
    for row in counts:
        weights = {
            term: (1 + math.log(count)) * idf[term] for term, count in row.items()
        }
        norm = sqrt(sum(value * value for value in weights.values()))
        vectors.append({term: value / norm for term, value in weights.items()})
    return vectors


def _cosine(left, right):
    if len(right) < len(left):
        left, right = right, left
    return min(1.0, sum(weight * right.get(term, 0.0) for term, weight in left.items()))


def _number(value, name):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
    ):
        raise ValueError(f"{name} must be a finite number")
    return value


def _normalize(lesson):
    duration = _number(lesson["duration"], "duration")
    if duration < 0:
        raise ValueError("duration must be nonnegative")

    def time(value):
        if not 0 <= _number(value, "timestamp") <= duration:
            raise ValueError("timestamp outside the lesson")
        return value

    def speech(items):
        rows = []
        for item in items:
            start, end = time(item["start"]), time(item["end"])
            if start >= end:
                raise ValueError("speech end must be after its start")
            if not isinstance(item["text"], str) or not item["text"].strip():
                raise ValueError("each speech segment requires text")
            row = {"start": start, "end": end, "text": item["text"]}
            variables = item.get("speech_variables")
            if isinstance(variables, list) and all(isinstance(value, str) for value in variables):
                row["speech_variables"] = variables.copy()
            rows.append(row)
        return sorted(rows, key=lambda item: item["start"])
    frames = []
    for item in lesson.get("frames", []):
        if not isinstance(item["path"], str) or not isinstance(
            item.get("ocr", ""), str
        ):
            raise TypeError("frame path and OCR must be strings")
        frames.append(
            {
                "time": time(item["time"]),
                "path": item["path"],
                "ocr": item.get("ocr", ""),
            }
        )
    return {
        "duration": duration,
        "sentences": speech(lesson["sentences"]),
        "cues": speech(lesson.get("cues", [])),
        "transcript_source": lesson.get("transcript_source"),
        "frames": sorted(frames, key=lambda item: item["time"]),
        "pauses": sorted(time(value) for value in lesson.get("pauses", [])),
    }


DEFAULT_THRESHOLD = 0.70
_TOPIC_WINDOW = 5
_MAX_MIN_SEGMENT_SECONDS = 30.0
_PAUSE_MARGIN_SECONDS = 1.5
_FRAME_MARGIN_SECONDS = 2.5


def _uniform_cuts(duration: float, count: int) -> list[float]:
    return (
        [duration * (index / count) for index in range(1, count)]
        if duration > 0
        else []
    )


def _window_vector(vectors: list[dict[str, float]]) -> dict[str, float]:
    total = Counter()
    for vector in vectors:
        total.update(vector)
    norm = sqrt(sum(weight * weight for weight in total.values()))
    return {term: weight / norm for term, weight in total.items()} if norm else {}


def _event_in_range(times: list[float], low: float, high: float) -> bool:
    index = bisect_left(times, low)
    return index < len(times) and times[index] <= high


def _frame_change_times(frames: list[dict]) -> list[float]:
    # The upstream stage supplies change frames after visual deduplication.
    # OCR can still identify shots that display nearly identical text.
    changes = []
    for previous, current in pairwise(frames):
        before = set(_tokens(previous["ocr"]))
        after = set(_tokens(current["ocr"]))
        if before and after:
            changed = len(before & after) / len(before | after) < 0.7
        else:
            changed = current["path"] != previous["path"] or before != after
        if changed:
            changes.append(current["time"])
    return changes


def _topic_cut_scores(lesson: dict) -> list[tuple[float, float]]:
    sentences = lesson["sentences"]
    if len(sentences) < 2:
        return []
    vectors = _vectors([sentence["text"] for sentence in sentences])
    changes = _frame_change_times(lesson["frames"])
    pauses = lesson["pauses"]

    scores = []
    previous_end = sentences[0]["end"]
    for index in range(1, len(sentences)):
        sentence = sentences[index]
        time = sentence["start"]
        if 0 < time < lesson["duration"] and previous_end <= time:
            left = _window_vector(vectors[max(0, index - _TOPIC_WINDOW) : index])
            right = _window_vector(vectors[index : index + _TOPIC_WINDOW])
            novelty = 1.0 - _cosine(left, right) if left and right else 0.0
            pause = _event_in_range(
                pauses,
                previous_end - _PAUSE_MARGIN_SECONDS,
                time + _PAUSE_MARGIN_SECONDS,
            )
            pause_strength = 1.0 if pause else min((time - previous_end) / 3.0, 1.0)
            frame_change = _event_in_range(
                changes,
                previous_end - _FRAME_MARGIN_SECONDS,
                time + _FRAME_MARGIN_SECONDS,
            )
            score = 0.76 * novelty + 0.14 * pause_strength + 0.10 * frame_change
            scores.append((time, score))
        previous_end = max(previous_end, sentence["end"])
    return scores


def _spaced_cuts(
    duration: float, scores: list[tuple[float, float]], threshold: float
) -> list[float]:
    if duration <= 0:
        return []
    minimum = min(_MAX_MIN_SEGMENT_SECONDS, duration / 5)
    candidates = [
        (time, score)
        for time, score in scores
        if score > threshold and minimum <= time <= duration - minimum
    ]
    if minimum == 0:
        return sorted({time for time, _ in candidates})
    # Nearby cuts would create a short section. Keep the stronger cut first.
    # A distance violation can only occur in this bucket or a neighboring one.
    buckets = {}
    for time, _ in sorted(candidates, key=lambda item: (-item[1], item[0])):
        bucket = int(time / minimum)
        neighbors = (bucket - 1, bucket, bucket + 1)
        if all(
            index not in buckets or abs(time - buckets[index]) >= minimum
            for index in neighbors
        ):
            buckets[bucket] = time
    return sorted(buckets.values())


# Calibrated on the prior MIT train/dev lessons. Use caption clocks for
# localization and combined sentences for the exported text.
_EXPLICIT_TRANSITION = re.compile(
    r"\b(?:an?other|new|next|one more|first|second|third|last|final|special|other|different)\s+"
    r"(?:important\s+|simple\s+|main\s+|little\s+|basic\s+)?"
    r"(?:method|topic|approach|examples?|cases?|type|idea|question|possibility|thing|problem|part|way|point|equations?)\b"
    r"|^(?:what (?:next|about)|where do we go|finally)\b"
    r"|\b(?:следующ\w*|друг\w*|нов\w*|перв\w*|втор\w*|трет\w*|последн\w*)\s+"
    r"(?:метод\w*|тем\w*|способ\w*|пример\w*|случа\w*|подход\w*|задач\w*|вопрос\w*)\b"
)
_FILLER = r"(?:(?:and|so|but|okay|ok|well)\b[, ]*){0,3}"
_TRANSITION_ACTION = re.compile(
    rf"^{_FILLER}(?:now\b|"
    r"(?:let(?:'s| us| me)|i (?:want|am going|would like) to|we (?:need|want|are going) to)\s+"
    r"(?:switch|turn|look|show|consider|talk|take|see|explain|compare|discuss|start|introduce|move|use|do|apply|try|ask|think|solve)\b"
    r"|what (?:if|is|are)\b|what's\b|how (?:do|can)\b|why (?:do|does|don't)\b|here (?:is|are)\b|then\b)"
    r"|^(?:ну |и |а |итак[, ]+)?(?:теперь|далее|рассмотрим|перейд[её]м|поговорим|давайте)\b"
)
_BOARD_ASIDE = re.compile(r"\b(?:let me (?:just )?(?:write|erase|draw|put)|can you see|bigger chalk)\b")
_ENDS_SENTENCE = (".", "!", "?")


def _transition_strength(phrase):
    text = " ".join(phrase.casefold().replace("’", "'").replace("—", " ").split()).lstrip(",-. ")
    if _BOARD_ASIDE.search(text[:65]):
        return 0.0
    prefix = re.sub(rf"^{_FILLER}", "", text)
    if _EXPLICIT_TRANSITION.search(prefix[:82]):
        return 1.0
    return 0.55 if _TRANSITION_ACTION.search(text) else 0.0


def _cue_cut_scores(lesson):
    cues = lesson["cues"]
    starts = [cue["start"] for cue in cues]
    pauses = lesson["pauses"]
    vectors = _vectors([cue["text"] for cue in cues])
    scores = []
    for i, (previous, cue) in enumerate(pairwise(cues), 1):
        time = cue["start"]
        if time <= 0 or time == previous["start"]:
            continue
        left = _window_vector(vectors[bisect_left(starts, time - 25) : i])
        right = _window_vector(vectors[i : bisect_right(starts, time + 25)])
        novelty = 1 - _cosine(left, right) if left and right else 0.0

        phrase = cue["text"]
        if i + 1 < len(cues) and cues[i + 1]["start"] - cue["end"] <= 1.2 and not phrase.rstrip().endswith(_ENDS_SENTENCE):
            phrase += " " + cues[i + 1]["text"]
        marker = _transition_strength(phrase)
        gap = time - previous["end"]
        if gap < 0.25 and not previous["text"].rstrip().endswith(_ENDS_SENTENCE):
            marker *= 0.78
        index = bisect_left(pauses, time)
        distance = min((abs(p - time) for p in pauses[max(0, index - 1) : index + 1]), default=math.inf)
        silence = max(min(max(0.0, gap) / 2.5, 1.0), max(0.0, 1 - distance / 2.5) * 0.65)
        scores.append((time, 0.35 * novelty + 0.48 * marker + 0.24 * silence))
    return scores


def _ranked_cuts(duration, scores, *, threshold, spacing, edge, seconds_per_cut):
    spacing, edge = min(spacing, duration / 5), min(edge, duration / 5)
    limit = max(2, int(duration / seconds_per_cut))
    chosen = []
    for time, score in sorted(scores, key=lambda pair: (-pair[1], pair[0])):
        if (
            score >= threshold
            and edge <= time <= duration - edge
            and all(abs(time - existing) >= spacing for existing in chosen)
        ):
            chosen.append(time)
            if len(chosen) == limit:
                break
    return sorted(chosen)


def _cue_cuts(lesson, scores):
    return _ranked_cuts(
        lesson["duration"], scores, threshold=0.57, spacing=90, edge=24, seconds_per_cut=145
    )


def _nearby_strength(events, time, horizon):
    index = bisect_left(events, time)
    distance = min(
        (abs(event - time) for event in events[max(0, index - 1) : index + 1]),
        default=math.inf,
    )
    return max(0.0, 1 - distance / horizon)


_RUSSIAN_ENDING = re.compile(
    r"(?:иями|ями|ами|ого|его|ому|ему|ыми|ими|иях|ах|ях|ой|ей|ый|ий|ая|яя|"
    r"ую|юю|ое|ее|ые|ие|ов|ев|ом|ем|ам|ям|ою|ею|[аеёиоуыэюя])$"
)
_RUSSIAN_FILLER = r"^(?:(?:ну|а|и|вот|итак|значит|okay|окей)[, ]+){0,4}"
_RUSSIAN_CHAPTER = re.compile(
    _RUSSIAN_FILLER
    + r"(?:напомню|перейдем|переходим|вернемся к|обратимся к|"
    r"(?:нам )?остал(?:ось|ся)\b.{0,27}\b(?:шаг|пример|случай)|"
    r"(?:давайте )?теперь\b.{0,22}\b(?:применим|рассмотрим|перейдем|обратимся|разберем|докажем|напишем)|"
    r"следующ(?:ий|ая|ее) (?:шаг|вопрос|тема|утверждение|задача|пример|опыт)|"
    r"что (?:произойдет|будет),? если|"
    r"(?:разберем|разберемся|поговорим),? (?:с|о|как|почему)|"
    r"(?:наконец[, ]+)?что (?:же )?такое)\b"
)
_RUSSIAN_TOPIC_CHANGE = re.compile(
    r"\b(?:для следующего|в следующем|к следующему)\s+(?:пример\w*|опыт\w*|задач\w*|"
    r"вопрос\w*|случа\w*|тем\w*)\b|^до сих пор\b.{1,150}\bно\b|"
    r"^\D{0,60}\bне только\b.{1,45}\bно и\b"
)
_RUSSIAN_STEP = re.compile(
    _RUSSIAN_FILLER
    + r"(?:рассмотрим|посмотрим|докажем|предположим|допустим|пусть|таким образом|"
    r"теперь как|требуется (?:два|три) условия)\b"
)
_RUSSIAN_GREETING = re.compile(
    r"\b(?:добрый (?:день|вечер)|здравствуйте|приветствую|спасибо за внимание|"
    r"с вами канал|подписывайтесь)\b"
)


def _russian_topic_terms(text):
    for term in _tokens(text):
        if term not in _TITLE_FILLER and len(term) >= 3:
            ending = _RUSSIAN_ENDING.search(term)
            yield term[:ending.start()] if ending and ending.start() >= 4 else term


def _russian_transition_strength(text):
    if _RUSSIAN_CHAPTER.search(text) or _RUSSIAN_TOPIC_CHANGE.search(text[:175]):
        return 1.0
    if _RUSSIAN_STEP.search(text):
        return 0.34
    return min(0.20, 0.38 * _transition_strength(text))


def _whisper_cut_scores(lesson, *, russian=False):
    """Rank sentence onsets from ASR with context measured in seconds."""
    sentences = lesson["sentences"]
    starts = [sentence["start"] for sentence in sentences]
    contexts = [sentence["text"] for sentence in sentences]
    vectors = _vectors(contexts, tokenize=_russian_topic_terms if russian else _tokens)
    windows = (24, 60) if russian else (40, 75)
    changes = _frame_change_times(lesson["frames"])
    scores = []
    previous_end = 0.0
    for i, sentence in enumerate(sentences):
        time = sentence["start"]
        end = previous_end
        previous_end = max(end, sentence["end"])
        if i == 0 or time <= 0 or time < end:
            continue

        text = sentence["text"]
        if russian:
            text = text.casefold().replace("ё", "е").lstrip()
            if _RUSSIAN_GREETING.search(text[:100]) or len(_tokens(text)) < 3:
                continue

        novelty = []
        for width in windows:
            left = _window_vector(vectors[bisect_left(starts, time - width) : i])
            right = _window_vector(vectors[i : bisect_right(starts, time + width)])
            novelty.append(1 - _cosine(left, right) if left and right else 0.0)
        pause = max(min(1.0, (time - end) / 2.5), 0.7 * _nearby_strength(lesson["pauses"], time, 3))
        frame = _nearby_strength(changes, time, 4)
        if russian:
            lexical = 0.45 * novelty[0] + 0.55 * novelty[1]
            score = 0.47 * lexical + 0.11 * pause + 0.10 * frame
            scores.append((time, score + 0.31 * _russian_transition_strength(text)))
            continue
        marker = _transition_strength(text)
        if i + 1 < len(sentences) and starts[i + 1] <= time + 2.5:
            marker = max(marker, 0.55 * _transition_strength(sentences[i + 1]["text"]))
        scores.append((time, 0.18 * novelty[0] + 0.42 * novelty[1] + 0.18 * pause + 0.05 * frame + 0.17 * marker))
    return scores


def _safe_sentence_starts(sentences):
    starts = []
    end = sentences[0]["end"]
    for sentence in sentences[1:]:
        if sentence["start"] >= end:
            starts.append(sentence["start"])
        end = max(end, sentence["end"])
    return starts


def _sentence_safe_cuts(sentences, cuts):
    if not cuts or not sentences:
        return []
    # Keep exact cue times in the diagnostic boundaries.
    starts = _safe_sentence_starts(sentences)
    return sorted({min(starts, key=lambda start: abs(start - cut)) for cut in cuts}) if starts else []


def _slide_cuts(duration, cuts, strengths, budget):
    """Merge adjacent sections until each remaining chapter can have a slide.

    A cut between two substantial chapters survives longer than a less distinct
    cut near its neighbor. This preserves both topic evidence and time coverage.
    """
    edges = [0, *cuts, duration]
    while len(edges) > budget + 1:

        def merge_cost(i):
            left = edges[i] - edges[i - 1]
            right = edges[i + 1] - edges[i]
            return strengths[edges[i]] * (2 * left * right / (left + right))

        del edges[min(range(1, len(edges) - 1), key=merge_cost)]
    return edges[1:-1]


def _boundary_matches(
    predicted: list[float], expected: list[float], tolerance: float
) -> int:
    # Sorted inputs allow a maximum one-to-one matching in a single scan.
    actual = reference = matched = 0
    while actual < len(predicted) and reference < len(expected):
        error = predicted[actual] - expected[reference]
        if abs(error) <= tolerance:
            matched += 1
            actual += 1
            reference += 1
        elif error < 0:
            actual += 1
        else:
            reference += 1
    return matched


def tune_threshold(examples, *, tolerance: float = 5.0) -> float:
    """Fit a boundary threshold to (lesson, reference internal times) pairs."""
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be a finite nonnegative number")

    prepared = []
    for lesson, boundaries in examples:
        normalized = _normalize(lesson)
        duration = normalized["duration"]
        expected = sorted(set(boundaries))
        if any(not isfinite(time) or not 0 < time < duration for time in expected):
            raise ValueError(
                "reference boundaries must be finite internal lesson times"
            )
        prepared.append((duration, _topic_cut_scores(normalized), expected))
    if not prepared:
        raise ValueError("at least one annotated lesson is required")

    best_threshold = DEFAULT_THRESHOLD
    best_key = (-1.0, 0.0, 0.0)
    for step in range(21):
        threshold = step / 20
        matches = predicted_count = expected_count = 0
        for duration, scores, expected in prepared:
            predicted = _spaced_cuts(duration, scores, threshold)
            matches += _boundary_matches(predicted, expected, tolerance)
            predicted_count += len(predicted)
            expected_count += len(expected)
        total = predicted_count + expected_count
        f1 = 2 * matches / total if total else 1.0
        key = (f1, -abs(threshold - DEFAULT_THRESHOLD), threshold)
        if key > best_key:
            best_threshold, best_key = threshold, key
    return best_threshold


_IMPORTANCE_WEIGHTS = (0.34, 0.39, 0.13, 0.14)
_DEFINITION_RE = re.compile(
    r"\b(?:это|называ(?:ется|ются|ют|ем)|означает|определяется как|"
    r"понимают под|(?:is|are) (?:defined as|called)|refers to|means)\b"
    r"|^\s*(?:[\w-]+\s+){1,6}[—–]\s+\w"
    r"|^\s*(?:a|an|the)\s+(?:[\w-]+\s+){1,5}is\s+(?:a|an|the)\b",
    re.IGNORECASE,
)
_EXAMPLE_RE = re.compile(
    r"\b(?:например|на примере|примером|допустим|для примера|"
    r"for example|for instance|such as|suppose)\b|^\s*(?:пример|example)\s*[:\d]",
    re.IGNORECASE,
)


def _features(lesson: dict) -> list[tuple[float, float, float, float]]:
    sentences = lesson["sentences"]
    if not sentences:
        return []
    frames = lesson["frames"]
    texts = [sentence["text"] for sentence in sentences]
    titles = [
        next((line.strip() for line in frame["ocr"].splitlines() if line.strip()), "")
        for frame in frames
    ]

    vectors = _vectors(texts + titles)
    term_weights = {}
    frequencies = Counter(term for row in vectors[: len(sentences)] for term in row)
    for vector in vectors[: len(sentences)]:
        for term, weight in vector.items():
            term_weights[term] = term_weights.get(term, 0.0) + weight
    ranked_terms = sorted(
        term_weights,
        key=lambda term: (-term_weights[term] * math.log1p(frequencies[term]), term),
    )
    key_terms = set(ranked_terms[: (len(ranked_terms) + 3) // 4])

    features = []
    frame_index = -1
    for index, sentence in enumerate(sentences):
        # Sentence starts are sorted even when ASR spans overlap.
        while (
            frame_index + 1 < len(frames)
            and frames[frame_index + 1]["time"] <= sentence["start"]
        ):
            frame_index += 1
        title_vector = vectors[len(sentences) + frame_index] if frame_index >= 0 else {}
        terms = _tokens(sentence["text"])
        # A single interjection otherwise gets full credit for one frequent word.
        key_fraction = sum(term in key_terms for term in terms) / max(4, len(terms))
        features.append(
            (
                key_fraction,
                float(bool(_DEFINITION_RE.search(sentence["text"]))),
                float(bool(_EXAMPLE_RE.search(sentence["text"]))),
                min(1.0, _cosine(vectors[index], title_vector)),
            )
        )
    return features


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponential = math.exp(value)
    return exponential / (1.0 + exponential)


def _score(features: tuple[float, float, float, float], model: dict | None) -> float:
    if model is None:
        return sum(
            weight * value for weight, value in zip(_IMPORTANCE_WEIGHTS, features)
        )
    try:
        weights, bias = model["weights"], model["bias"]
        if len(weights) != len(_IMPORTANCE_WEIGHTS) or not all(
            isinstance(value, (int, float)) and math.isfinite(value)
            for value in (*weights, bias)
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise ValueError(
            "model must contain four finite weights and a finite bias"
        ) from error
    return _sigmoid(
        bias + sum(weight * value for weight, value in zip(weights, features))
    )


def train_model(examples) -> dict:
    """Fit a JSON-serializable logistic model from (lesson, binary labels) pairs.

    Each label corresponds to one sentence in the lesson's original input order.
    A 1 marks a sentence worth including, and a 0 marks a sentence to skip.
    """
    labels_and_features = []
    for lesson, labels in examples:
        normalized = _normalize(lesson)
        labels = list(labels)
        if len(labels) != len(normalized["sentences"]) or any(
            label not in (0, 1) for label in labels
        ):
            raise ValueError("provide one binary label (0 or 1) per sentence")
        # Match _normalize's stable sort so labels follow sentences.
        order = sorted(
            range(len(labels)),
            key=lambda index: float(lesson["sentences"][index]["start"]),
        )
        labels_and_features.extend(
            zip((labels[index] for index in order), _features(normalized))
        )
    if not labels_and_features:
        raise ValueError("at least one labeled sentence is required")

    size = len(labels_and_features)
    weights = [0.0] * len(_IMPORTANCE_WEIGHTS)
    bias = 0.0
    # Full-batch gradient descent on binary cross-entropy with an L2 penalty.
    for _ in range(250):
        gradients = [0.0] * len(weights)
        bias_gradient = 0.0
        for label, features in labels_and_features:
            prediction = _sigmoid(
                bias + sum(weight * value for weight, value in zip(weights, features))
            )
            error = prediction - label
            bias_gradient += error
            for index, value in enumerate(features):
                gradients[index] += error * value
        for index, gradient in enumerate(gradients):
            weights[index] -= 0.5 * (gradient / size + 0.04 * weights[index])
        bias -= 0.5 * bias_gradient / size
    return {"weights": weights, "bias": bias}


@dataclass
class _Topic:
    start: float
    end: float
    members: list[int]
    frames: list[dict]
    title: str = ""


_TITLE_FILLER = frozenset(
    """
about actually add almost also always another because been before best but call called can
change could did do does doing example favorite first from get go going good got had has
have here here's how i'll i'm i've if into it's just know last let let's like little look
make makes meanwhile might more much must need new notice now ok okay one only other our out
really right said same say see should so some still take tell than that's then there there's
they thing think time to too use used very want was way we well were what what's when where
which who why will with won't would yes you your будем было быть вам ведь вот все вы где да
даже далее еще зачем здесь значит или итак конечно ладно ли мне можно надо наконец нам
например наш ну обладает он она они опять очень пока потом поэтому правильно просто снова
теперь тогда тоже тут уже хотя чтобы
""".split()  # noqa: SIM905 -- compact vocabulary
)
_TITLE_CONNECTORS = frozenset(
    """
and for in of on to with в для и из к на о по при с у
""".split()  # noqa: SIM905 -- compact vocabulary
)
_TITLE_PUNCTUATION = re.compile(r"""[\s.,:()«»"'’/—–&-]*""")
_TITLE_INTRO = re.compile(
    r"\b(?:called|known as|referred to as|называется|называют)\s+(?:(?:a|an|the)\s+)?$",
    re.IGNORECASE,
)


def _title_term(word):
    return word.casefold().replace("ё", "е")


def _title_content(word):
    term = _title_term(word)
    letters = sum(character.isalpha() for character in word)
    return (
        term not in _STOP
        and term not in _TITLE_FILLER
        and term not in {"not", "never", "no", "ни", "не"}
        and (letters >= 3 or word.isupper() and letters >= 2)
    )


def _grounded_heading(heading, terms):
    words = _WORD.findall(heading)
    if not 1 <= len(words) <= 8 or len(heading) > 100:
        return False
    if not _TITLE_PUNCTUATION.fullmatch(_WORD.sub("", heading)):
        return False
    if heading.count("(") != heading.count(")") or heading.startswith(")"):
        return False
    content = [_title_term(word) for word in words if _title_content(word)]
    if not content:
        return False
    for word in words:
        term = _title_term(word)
        if (
            len(word) <= 2
            and word.isalpha()
            and term not in terms
            and term not in _STOP
            and term not in _TITLE_FILLER
        ):
            return False

    def matches(term):
        if term in terms:
            return True
        # Allow short inflectional suffixes in the spoken form.
        prefix = term[: max(5, len(term) - 2)]
        return len(term) >= 5 and any(
            word.startswith(prefix) and len(word) <= len(prefix) + 2 for word in terms
        )

    return all(matches(term) for term in content)


def _title_for_topic(topic, sentences, vectors, *, max_words=3, source_members=None):
    weights = Counter()
    for index in topic.members:
        weights.update(vectors[index])
    terms = set(weights)
    for frame in topic.frames:
        heading = next(
            (line.strip() for line in frame["ocr"].splitlines() if line.strip()), ""
        )
        if _grounded_heading(heading, terms):
            return heading

    best = ""
    best_score = 0.0
    for index in topic.members if source_members is None else source_members:
        text = re.sub(
            r"^[A-ZА-ЯЁ][A-ZА-ЯЁ .'-]{2,40}:\s*", "", sentences[index]["text"]
        )
        matches = list(_WORD.finditer(text))
        for start, first in enumerate(matches):
            if not _title_content(first[0]):
                continue
            prefix = text[max(0, first.start() - 35) : first.start()]
            named = _TITLE_INTRO.search(prefix)
            after_article = re.search(r"\b(?:an?|the)\s+$", prefix, re.IGNORECASE)
            for end in range(start, min(start + max_words, len(matches))):
                last = matches[end]
                if end > start:
                    if not text[matches[end - 1].end() : last.start()].isspace():
                        break
                    if not _title_content(last[0]):
                        if _title_term(last[0]) in _TITLE_CONNECTORS:
                            continue
                        break
                words = [_title_term(match[0]) for match in matches[start : end + 1]]
                content = [word for word in words if word not in _TITLE_CONNECTORS]
                if not content or len(content) != len(set(content)):
                    continue
                # Dampen repeated isolated words in favor of complete topical phrases.
                strengths = [math.log1p(weights[word]) for word in content]
                score = sum(strengths) / (len(strengths) ** 0.25)
                before_definition = re.match(
                    r"\s*(?:[—–]\s+|(?:это|is defined as|означает)\b)",
                    text[last.end() :],
                    re.IGNORECASE,
                )
                if named or before_definition:
                    score *= 2.0
                if after_article:
                    # In English a determiner often introduces a noun phrase.
                    score *= 1.5 if len(content) == 1 else 2.0
                if score > best_score:
                    best_score = score
                    best = text[first.start() : last.end()]
    if best:
        return best[0].upper() + best[1:]
    return "Раздел"


def _topics(lesson, cuts, vectors, uniform, max_title_words):
    edges = [0, *cuts, lesson["duration"]]
    topics = [_Topic(a, b, [], []) for a, b in pairwise(edges)]
    topic_ids = []
    for i, sentence in enumerate(lesson["sentences"]):
        when = (
            (sentence["start"] + sentence["end"]) / 2 if uniform else sentence["start"]
        )
        topic = bisect_right(cuts, when)
        if topic_ids:
            topic = max(
                topic, topic_ids[-1]
            )  # Keep overlapping ASR cues in source order.
        topic_ids.append(topic)
        topics[topic].members.append(i)
    for frame in lesson["frames"]:
        topics[bisect_right(cuts, frame["time"])].frames.append(frame)
    for topic in topics:
        topic.title = _title_for_topic(
            topic, lesson["sentences"], vectors, max_words=max_title_words
        )
    return topics, topic_ids


def _similarities(sentences, vectors):
    """Sparse edges for duplicate constraints (1) and pairwise redundancy costs (<1)."""
    terms = [
        _WORD.findall(item["text"].casefold().replace("ё", "е")) for item in sentences
    ]
    # Preserve changes to equations, numerical values and negations when matching repeats.
    modifiers = [
        re.findall(r"\d+|[-+−*/=<>≠≤≥]|\b(?:не|ни|not|no)\b", item["text"].casefold())
        for item in sentences
    ]
    postings = defaultdict(list)
    neighbors = [{} for _ in sentences]
    for i, words in enumerate(terms):
        overlap = Counter()
        for term, weight in vectors[i].items():
            for j, other_weight in postings[term]:
                overlap[j] += weight * other_weight
            postings[term].append((i, weight))
        # Function-word-only sentences still have a surface identity.
        if not vectors[i]:
            key = tuple(words)
            overlap.update({j: 1.0 for j, _ in postings[key]})
            postings[key].append((i, 1.0))
        for j, cosine in overlap.items():
            if cosine < 0.40:
                continue
            duplicate = modifiers[i] == modifiers[j] and (
                words == terms[j]
                or (
                    cosine >= 0.82
                    and len(words) >= 5
                    and SequenceMatcher(None, words, terms[j]).ratio() >= 0.90
                )
            )
            cost = 1.0 if duplicate else 0.60 * (min(cosine, 1.0) - 0.40)
            neighbors[i][j] = neighbors[j][i] = cost
    return neighbors


class _Choice:
    """Maintain exact marginal costs while adding, removing or replacing a sentence."""

    def __init__(self, lesson, topics, topic_ids, scores, neighbors, mode, budget: int, excluded=(), coverage_ids=None,
                 priorities=None):
        self.ids = topic_ids
        self.coverage_ids = topic_ids if coverage_ids is None else coverage_ids
        self.scores = scores
        self.neighbors = neighbors
        self.mode = mode
        self.budget = budget
        self.excluded = excluded
        self.priorities = [0] * len(scores) if priorities is None else priorities
        self.prefer_standalone = priorities is not None
        self.words = [len(_WORD.findall(s["text"])) for s in lesson["sentences"]]
        self.titles = [len(_WORD.findall(topic.title)) for topic in topics]
        self.counts = [0] * len(topics)
        self.coverage_counts = [0] * (1 + max(self.coverage_ids, default=-1))
        self.penalty = [0.0] * len(scores)
        self.duplicates = [0] * len(scores)
        self.selected = set()
        self.spent = 0

    def cost(self, i):
        new_topic = not self.counts[self.ids[i]]
        if self.mode == "slides":
            return int(new_topic)
        return self.words[i] + (self.titles[self.ids[i]] if new_topic else 0)

    def allows(self, i):
        return (
            i not in self.selected
            and i not in self.excluded
            and self.words[i] > 0
            and not self.duplicates[i]
            and self.spent + self.cost(i) <= self.budget
            and (self.mode == "words" or self.counts[self.ids[i]] < 3)
        )

    def change(self, i, direction):
        topic = self.ids[i]
        self.coverage_counts[self.coverage_ids[i]] += direction
        if direction == 1:
            self.spent += self.cost(i)
            self.counts[topic] += 1
            self.selected.add(i)
        else:
            self.counts[topic] -= 1
            self.spent -= self.cost(i)
            self.selected.remove(i)
        for j, cost in self.neighbors[i].items():
            self.penalty[j] += direction * cost
            self.duplicates[j] += direction * (cost == 1.0)

    def gain(self, i):
        return self.scores[i] - self.penalty[i]

    def fill(self):
        """Represent new topics first, then maximize marginal value per budget unit."""
        while True:
            # Reserve a representative and its heading for each remaining topic
            # before spending spare words on details.
            minima: dict[int, int] = {}
            if self.mode == "words":
                for i, topic in enumerate(self.ids):
                    group = self.coverage_ids[i] if self.prefer_standalone else topic
                    if not self.coverage_counts[group] and self.allows(i) and (
                        not self.prefer_standalone or self.priorities[i] > 0
                    ):
                        minima[group] = min(minima.get(group, self.budget), self.cost(i))
            spare = self.budget - self.spent - sum(minima.values())
            best = None
            best_key = None
            for i in range(len(self.ids)):
                if not self.allows(i):
                    continue
                if self.prefer_standalone and self.priorities[i] == 0 and self.selected:
                    continue
                uncovered = not self.counts[self.ids[i]]
                group = self.coverage_ids[i] if self.prefer_standalone else self.ids[i]
                new_content = not self.coverage_counts[group]
                gain = self.gain(i)
                if not uncovered and gain <= 1e-10:
                    continue
                cost = self.cost(i)
                if (
                    new_content
                    and spare >= 0
                    and group in minima
                    and cost - minima[group] > spare
                ):
                    continue
                # With too few words for all topics, first fit as many as possible.
                if self.prefer_standalone:
                    priority = self.priorities[i]
                    # Scarce words should buy complete representatives of more topics.
                    rank = -cost if new_content and spare < 0 else priority
                    key = (priority > 0, uncovered, new_content, rank, gain, -cost)
                else:
                    value = -cost if uncovered and spare < 0 else gain / max(1, cost)
                    key = (0, uncovered, not self.coverage_counts[self.coverage_ids[i]], value, gain)
                if best_key is None or key > best_key:
                    best, best_key = i, key
            if best is None:
                return
            self.change(best, 1)

    def improve(self):
        """Find improving one-for-one exchanges under the same hard constraints."""
        while True:
            best_swap = None
            best_key = (0, 0, 0, 0, 0, 1e-9) if self.prefer_standalone else (0, 0, 0, 1e-9)
            remaining = sorted(set(range(len(self.ids))) - self.selected)
            for old in sorted(self.selected):
                self.change(old, -1)
                lost_topic = not self.counts[self.ids[old]]
                lost_content = not self.coverage_counts[self.coverage_ids[old]]
                old_gain = self.gain(old)
                for new in remaining:
                    if self.allows(new):
                        coverage = int(not self.counts[self.ids[new]]) - int(lost_topic)
                        content = int(not self.coverage_counts[self.coverage_ids[new]]) - int(lost_content)
                        priority = self.priorities[new] - self.priorities[old]
                        gain = self.gain(new) - old_gain
                        if self.prefer_standalone:
                            standalone = int(self.priorities[new] > 0) - int(self.priorities[old] > 0)
                            explains = int(self.priorities[new] == 3) - int(self.priorities[old] == 3)
                            key = (standalone, coverage, explains, content, priority, gain)
                        else:
                            key = (priority, coverage, content, gain)
                        if key > best_key:
                            best_swap, best_key = (old, new), key
                self.change(old, 1)
            if best_swap is None:
                return
            old, new = best_swap
            self.change(old, -1)
            self.change(new, 1)
            self.fill()


def _uniform_pick(lesson, topics, choice):
    # Round-robin over intervals, sampling the sentence closest to each midpoint first.
    rounds = defaultdict(list)
    for topic in topics:

        def distance(i, center_sum=topic.start + topic.end):
            sentence = lesson["sentences"][i]
            return abs(sentence["start"] + sentence["end"] - center_sum)

        for rank, i in enumerate(sorted(topic.members, key=distance)):
            rounds[rank].append(i)
    for rank in sorted(rounds):
        for i in rounds[rank]:
            if choice.allows(i):
                choice.change(i, 1)


def _choose_frame(frames, sentences):
    if not frames:
        return None
    vectors = _vectors([s["text"] for s in sentences] + [f["ocr"] for f in frames])
    text = _window_vector(vectors[: len(sentences)])

    def relevance(index):
        time = frames[index]["time"]
        distance = min(max(s["start"] - time, time - s["end"], 0) for s in sentences)
        return _cosine(text, vectors[len(sentences) + index]) + 0.25 / (1 + distance)

    return frames[max(range(len(frames)), key=relevance)].copy()


_DEPENDENT_OPENING = re.compile(
    r"^(?:(?:and|but|so|и|но|а)\s+)?(?:"
    r"this|that|these|those|it|they|in (?:this|that) case|for this reason|"
    r"он|она|оно|они|это|этот|эта|эти|такой|такая|такие|"
    r"при этом|в этом случае|из этого|для этого)\b",
)
_IMPERSONAL_OPENING = re.compile(
    r"^(?:(?:and|but|so|и|но|а)\s+)?(?:it is|it's|это)\s+"
    r"(?:possible|important|necessary|hard|easy|clear|obvious|likely|unlikely|"
    r"важно|возможно|необходимо|сложно|легко|ясно|очевидно)\b",
)


_RU_CHATTER = re.compile(
    r"^\s*(?:добрый (?:день|вечер)|здравствуйте|всем привет|с вами канал|"
    r"(?:и )?сегодня мы (?:поговорим|посмотрим|разберем)|"
    r"сейчас (?:сделаем паузу|посмотрим)|спасибо за (?:внимание|просмотр|урок))\b"
    r"|\b(?:подписывайтесь на канал|ставьте лайки)\b"
)
_RU_VISUAL_REFERENCE = re.compile(
    r"\b(?:вот (?:все )?(?:эт\w+|тут|так|сюда)|перед вами|"
    r"здесь (?:нарисован\w*|показан\w*)|на этом (?:рисунке|слайде))\b"
)
_RU_CONCLUSION = re.compile(
    r"\b(?:рав(?:ен|на|но|ны)|составляет|определяется|называется|"
    r"эквивалентн\w+|пропорциональн\w+|следует,? что|можно выразить)\b"
)
_RU_FRAGMENT = re.compile(r"^(?:котор\w*|чем|где|из которых|для которых)\b|(?:\.\.\.|…)$")
_RU_RESTART = re.compile(r"\b(\w{3,}\s+\w{3,})\b\s*[,;–—]?\s+\1\b")
_RU_DANGLING_END = re.compile(
    r"\b(?:и|или|но|если|чтобы|про|который|которая|которые|мы можем)[,;:…\s]*$"
)
_RU_DETACHED_RESULT = re.compile(
    r"^(?:(?:и|а|но)\s+)?(?:рав(?:ен|на|но|ны)\s+(?:это|этот|эта|эти|полученное)\b"
    r"|(?:в итоге|отсюда|тогда)\s+(?:мы\s+)?получ(?:аем|им)\s+\d)"
)
_RU_ARTICLE_META = re.compile(
    r"^(?:(?:и|а|ну)\s+)?(?:(?:теперь|дальше|далее|давайте)\s+)*"
    r"(?:рассмотрим|перейдем|посмотрим|поговорим|разберем|вернемся|поехали)\b"
    r"|^более подробно\b"
    r"|^допустим,? (?:пока |будем )*(?:так|считать так)\b"
    r"|^(?:(?:да|ну)[,\s]+)?короче[,\s]+(?:вы поняли|это как(?:ой|ая|ое|ие)-то)\b"
    r"|^(?:и )?в следующем (?:уроке|модуле|видео) (?:я|мы)\s+\w+"
    r"|^давайте\b[^.!?:]{0,80}\b(?:рассмотрим|разберем|проверим это|поговорим)\b"
)
_RU_OPEN_CLAUSE = re.compile(r"(?:[,;:]|\b(?:по отношению|к|от|из|для|потому что))\s*$")
_RU_ARTICLE_BARE_RESULT = re.compile(
    r"^(?:(?:и|а|но|также|тоже|тогда)\s+)*(?:рав(?:ен|на|но|ны)|получается)\s"
)
_RU_NAMED_DEFINITION = re.compile(
    r"^(?!(?:если|как|тут|здесь|там|это|то есть|вот|ну)\b)"
    r"(?:[\w-]+\s+){0,6}[\w-]+\s*[-—–]\s*это\s+[\w-]+"
)
_RU_ARTICLE_FACT = re.compile(
    r"\b(?:потому что|поэтому|вследствие|приводит к|при условии|зависит от|"
    r"отличается от|состоит из|делится на|превращается в|уменьшается при|увеличивается при)\b"
    r"|\bчтобы\s+\w+.+,\s*(?:нужно|надо|следует|достаточно|\w+(?:ите|йте))\b"
)
_RU_ARTICLE_LOGISTICS = re.compile(
    r"^(?:(?:и|но|а|итак|значит|соответственно|поэтому|ну|теперь)[,\s]+)*"
    r"(?:начн[её]м\s+с|цел[ьи]\s+(?:урока|занятия)|давайте\s+(?:попробуем|попытаемся|осмотрим)|"
    r"можно\s+заметить\s+\w+\s+следств|"
    r"(?:мы\s+)?(?:тоже\s+)?(?:выпишем|изобразим|осмотрим)\b|"
    r"это\s+мы\s+\w+\s+с\s+помощью|"
    r"может\s+быть\s+кому-то\s+известно|"
    r"(?:я\s+надеюсь|мы\s+же\s+знаем),?\s+(?:вы\s+помните|чем\s+равно)|"
    r"так\s+это\s+было\s+\w+\s+действие|"
    r"\w+\s+хорошо\s+видн\w*\s+в\s+следующем)"
)
_RU_ARTICLE_REFERENT = re.compile(
    r"^(?:(?:и|но|а|значит|соответственно|поэтому|ну)[,\s]+)*"
    r"(?:он[аио]?|они|его|ее|их|(?:такое|это|этот|эти|такой)\s+(?:же\s+)?"
    r"(?:давление|произведение|уравнение|число|значение|результат|слово|правило|свойство))\b"
)
_RU_ARTICLE_RELATION = re.compile(
    r"\b(?:рав(?:ен|на|но|ны)|завис\w*\s+от|состо\w*\s+из|меньше\s+чем|"
    r"больше\s+чем|пропорциональн\w+|приводит\s+к|характеризу\w*|"
    r"защища\w*\s+от|выража\w*|отлича\w*\s+от|направлен\w*\s+(?:вверх|вниз)|"
    r"уменьша\w*|увеличива\w*|раст[её]т|пада\w*|возраста\w*|снижа\w*|"
    r"образу(?:ет|ют|ется|ются)|вызыва\w*|"
    r"мож(?:но|ем)\s+убрать|смысл\w*\s+(?:не\s+)?меня\w*)\b"
)
_RU_ARTICLE_CONSTRAINT = re.compile(
    r"\b(?:не\s+всегда\s+можно|(?:необходимо|нужно)\s+проверить|"
    r"(?:работает|выполняется|верно)\s+только\s+(?:если|при)|"
    r"можно\s+только\s+(?:если|при))\s+(?:[\w-]+\s+){2}[\w-]+",
    re.IGNORECASE,
)
_RU_ARTICLE_OPERATION_RESULT = re.compile(
    r"\b(?:получа(?:ем|ется)|найдем|вычисл\w*)\s+(?:[-–−(]?\d|[a-z][_^=+*/])"
)
_RU_ARTICLE_REPORT = re.compile(
    r"\b(?:мож(?:но|ем)\s+(?:отсюда\s+)?(?:сказать|заметить|сделать\s+(?:и\s+)?вывод)|"
    r"(?:в\s+итоге\s+)?(?:мы\s+)?получаем)\s*,\s*что\s+",
    re.IGNORECASE,
)
_RU_ARTICLE_TASK_ASIDE = re.compile(
    r",\s*(?:давайте\s+(?:его|ее|их)\s+выпишем|поэтому\s+посмотрим|"
    r"сейчас\s+посмотрим)\.?$",
    re.IGNORECASE,
)


def _russian_thesis_quality(text):
    """Score surface cues for a useful, self-contained extract from noisy ASR."""
    normalized = text.casefold().replace("ё", "е").lstrip(" \t—–-«\"'")
    word_count = len(_WORD.findall(normalized))
    visual_reference = _RU_VISUAL_REFERENCE.search(normalized)
    if (
        _RU_CHATTER.search(normalized)
        or _RU_DANGLING_END.search(normalized)
        or (word_count < 6 and visual_reference)
        or (normalized.rstrip().endswith("?") and normalized.count("?") == 1
            and not re.search(r"[.!]\s+\w", normalized))
        or (_RU_RESTART.search(normalized) and _RU_FRAGMENT.search(normalized))
    ):
        return -1.0
    dependent = _RU_DETACHED_RESULT.match(normalized) or (
        _DEPENDENT_OPENING.match(normalized) and not _IMPERSONAL_OPENING.match(normalized)
    )
    if visual_reference or dependent:
        return -0.28
    if (
        word_count < 4
        or (word_count == 4 and len(_tokens(normalized)) < 3)
        or _RU_FRAGMENT.search(normalized)
        or _RU_RESTART.search(normalized)
    ):
        return -0.20
    if _RU_CONCLUSION.search(normalized) or re.search(r"\b\w\s*=\s*\w", normalized):
        return 0.20
    return 0.08


def _article_priority(text, quality):
    """Prefer definitions, rules and causal explanations over cues to the speaker."""
    normalized = text.casefold().replace("ё", "е").lstrip(" \t—–-«\"'")
    words = _WORD.findall(normalized)
    repeat_counts = Counter(
        phrase for phrase in pairwise(words) if any(len(word) > 2 and word not in _STOP for word in phrase)
    )
    if (quality == -1.0 or _RU_FRAGMENT.search(normalized) or _RU_OPEN_CLAUSE.search(normalized)
            or _RU_ARTICLE_BARE_RESULT.match(normalized) or _RU_ARTICLE_LOGISTICS.match(normalized)
            or max(repeat_counts.values(), default=0) >= 3):
        return -1
    if _RU_ARTICLE_CONSTRAINT.search(normalized):
        return 3
    if quality == -0.28 or _RU_ARTICLE_REFERENT.match(normalized):
        return 0
    fact = quality == 0.20 or _RU_ARTICLE_FACT.search(normalized)
    if _RU_ARTICLE_META.search(normalized) and not re.search(r"[:—]\s*\S", normalized):
        return -1
    if _RU_NAMED_DEFINITION.search(normalized):
        return 3
    # A worked step earns weight when the result follows an explicit operation.
    operation = _RU_ARTICLE_OPERATION_RESULT.search(normalized)
    if operation and re.search(r"\b(?:корень|подкорн\w*|умнож\w*|деленн\w*|вычита\w*)\b",
                               normalized[:operation.start()]):
        return 3
    if len(words) >= 5 and _RU_ARTICLE_RELATION.search(normalized):
        return 3
    if fact:
        return 2
    return 1 if quality > 0 else 0


_ARTICLE_SENTENCE_BREAK = re.compile(
    r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])"
    r"|[,;]\s+(?i:(?:пойд[её]м|ид[её]м|двигаемся)\s+дальше)[,;]\s+",
)


def _article_extracts(sentences):
    """Keep distinct standalone sentences with the clock of their source utterance."""
    extracts = []
    sources = []
    for i, sentence in enumerate(sentences):
        text = sentence["text"]
        parts = _ARTICLE_SENTENCE_BREAK.split(text) if len(_WORD.findall(text)) > 12 else [text]
        if len(parts) > 1:
            parts = [
                part for part in parts
                if _article_priority(part, _russian_thesis_quality(part)) > 0
            ]
        for part in parts or [text]:
            extract = _RU_ARTICLE_TASK_ASIDE.split(part)[0]
            if _article_priority(extract, _russian_thesis_quality(extract)) < 2:
                extract = part
            for lead in _RU_ARTICLE_REPORT.finditer(extract):
                claim = extract[lead.end():].strip()
                if len(_WORD.findall(claim)) >= 5 and _article_priority(claim, _russian_thesis_quality(claim)) >= 2:
                    extract = claim
                    break
            # A useful condition or operation can follow a verbal aside in the same ASR sentence.
            constraint = _RU_ARTICLE_CONSTRAINT.search(extract)
            if (constraint and constraint[0].casefold().startswith("не всегда можно")
                    and re.search(r"[,;:]\s*$", extract[:constraint.start()])):
                extract = extract[constraint.start():]
            extracts.append(dict(sentence, text=extract))
            sources.append(i)
    return extracts, sources


def _expanded_slide_cuts(sentences, cuts, budget, neighbors, quality):
    """Split chapters at sentence starts that expose distinct, standalone details."""
    starts = [sentence["start"] for sentence in sentences]
    split_points = set(_safe_sentence_starts(sentences))
    anchors = set()
    partitions = [[] for _ in range(len(cuts) + 1)]
    for i, start in enumerate(starts):
        if quality[i] > 0 and not any(
            cost == 1.0 and duplicate in anchors for duplicate, cost in neighbors[i].items()
        ):
            anchors.add(i)
            partitions[bisect_right(cuts, start)].append(start)

    cuts = list(cuts)
    while len(cuts) + 1 < budget:
        best = None
        for chapter, times in enumerate(partitions):
            for index in range(1, len(times)):
                time = times[index]
                if time in split_points and time not in cuts and times[index - 1] < time:
                    # Keep sets of related details together as long as space permits.
                    key = (len(times), min(index, len(times) - index), -time)
                    if best is None or key > best[0]:
                        best = (key, chapter, index)
        if best is None:
            break
        _, chapter, index = best
        times = partitions[chapter]
        cuts.append(times[index])
        partitions[chapter:chapter + 1] = [times[:index], times[index:]]
    return sorted(cuts)


def _add_bullet_context(lesson, choice):
    sentences = lesson["sentences"]
    texts = [
        sentence["text"].casefold().replace("’", "'").lstrip(" \t—–-«\"'")
        for sentence in sentences
    ]
    dependent = [
        bool(_RU_DETACHED_RESULT.match(text) or (
            _DEPENDENT_OPENING.match(text) and not _IMPERSONAL_OPENING.match(text)
        ))
        for text in texts
    ]
    shot_changes = _frame_change_times(lesson["frames"])
    pairs = {}
    protected = set()
    # Follow only the local discourse. A different shot, topic, long gap, or
    # another dependent utterance makes the nearest referent too uncertain.
    for index in sorted(choice.selected):
        if not dependent[index]:
            continue
        current = sentences[index]
        for prior in range(index - 1, max(-1, index - 3), -1):
            previous = sentences[prior]
            if (
                choice.ids[prior] != choice.ids[index]
                or choice.coverage_ids[prior] != choice.coverage_ids[index]
                or current["start"] - previous["end"] > 6
                or previous["end"] > current["end"]
                or _event_in_range(shot_changes, previous["end"], current["start"])
                or dependent[prior]
            ):
                break
            if sum(_title_content(word) for word in _WORD.findall(previous["text"])) >= 2:
                pairs[index] = prior
                if prior in choice.selected:
                    protected.update((prior, index))
                break

    for index in sorted(pairs, key=lambda i: (-choice.gain(i), i)):
        if index not in choice.selected:
            continue
        prior = pairs[index]
        if prior not in choice.selected:
            if not choice.allows(prior):
                # A contextual pair can displace a weaker bullet from the same section.
                victims = [
                    i
                    for i in choice.selected - protected - {index}
                    if choice.ids[i] == choice.ids[index]
                    and choice.coverage_ids[i] == choice.coverage_ids[index]
                    and choice.gain(i) <= choice.gain(index)
                ]
                for victim in sorted(victims, key=lambda i: (choice.gain(i), -i)):
                    choice.change(victim, -1)
                    if choice.allows(prior):
                        break
                    choice.change(victim, 1)
            if not choice.allows(prior):
                # For a tight budget, keep the standalone source if it fits by itself.
                choice.change(index, -1)
                if choice.allows(prior):
                    choice.change(prior, 1)
                    protected.add(prior)
                else:
                    choice.change(index, 1)
                continue
            choice.change(prior, 1)
        protected.update((prior, index))


def _select(lesson, mode, budget, model, uniform, include_context):
    if mode not in ("slides", "words") or type(budget) is not int or budget < 0:
        raise ValueError(
            "use mode 'slides' or 'words' and a nonnegative integer budget"
        )
    lesson = _normalize(lesson)
    threshold = DEFAULT_THRESHOLD
    explicit_threshold = False
    if model is not None:
        if not isinstance(model, dict):
            raise ValueError("model must be a dictionary")
        model = model.copy()
        explicit_threshold = "threshold" in model
        threshold = _number(model.pop("threshold", DEFAULT_THRESHOLD), "threshold")
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be between zero and one")
        model = model or None
        _score((0, 0, 0, 0), model)
    sentences = lesson["sentences"]
    use_cues = not uniform and not explicit_threshold and len(lesson["cues"]) > 1
    use_whisper = not uniform and not explicit_threshold and lesson["transcript_source"] == "whisper"
    russian_text = not uniform and _is_russian_transcript(sentences)
    russian = russian_text and lesson["transcript_source"] == "whisper"
    russian_article = russian_text and mode == "words" and lesson["transcript_source"] in ("whisper", "subtitles")
    strengths = {}
    if uniform and mode == "slides":
        cuts = _uniform_cuts(lesson["duration"], min(len(sentences), budget))
    elif use_cues:
        candidates = _cue_cut_scores(lesson)
        strengths = dict(candidates)
        cuts = _cue_cuts(lesson, candidates)
    elif use_whisper:
        candidates = _whisper_cut_scores(lesson, russian=russian)
        strengths = dict(candidates)
        if russian:
            cuts = _ranked_cuts(
                lesson["duration"], candidates, threshold=0.57, spacing=30, edge=24, seconds_per_cut=95
            )
        else:
            cuts = _ranked_cuts(
                lesson["duration"], candidates, threshold=0.635, spacing=38, edge=30, seconds_per_cut=110
            )
    else:
        candidates = _topic_cut_scores(lesson)
        strengths = dict(candidates)
        cuts = _spaced_cuts(lesson["duration"], candidates, threshold)
        if uniform:
            cuts = _uniform_cuts(lesson["duration"], len(cuts) + 1)
    result = {"sections": [], "boundaries": cuts, "warnings": []}
    if not sentences or not budget:
        result["warnings"].append(
            "В уроке нет предложений." if not sentences else "Задан нулевой лимит."
        )
        return result
    sources = sentences
    source_ids = range(len(sources))
    use_extracts = russian_article and lesson["transcript_source"] == "whisper"
    if use_extracts:
        sentences, source_ids = _article_extracts(sources)
    vectors = _vectors([s["text"] for s in sentences])
    neighbors = _similarities(sentences, vectors)
    quality = [_russian_thesis_quality(sentence["text"]) for sentence in sentences] if russian_text else []
    section_cuts = cuts
    coverage_ids = None
    if not uniform and mode == "slides":
        if len(cuts) >= budget:
            section_cuts = _slide_cuts(lesson["duration"], cuts, strengths, budget)
            if russian_text:
                coverage_ids = [bisect_right(cuts, sentence["start"]) for sentence in sentences]
        elif russian_text and len(cuts) + 1 < budget:
            section_cuts = _expanded_slide_cuts(sentences, cuts, budget, neighbors, quality)
    if use_cues:
        section_cuts = _sentence_safe_cuts(sentences, section_cuts)
    if russian_article and use_whisper:
        # A long detected topic can contain multiple concepts worth keeping in an
        # article. Use weaker transitions to spread its extracts within the section.
        subtopic_threshold = 0.55 if budget < 100 else 0.51
        article_cuts = _ranked_cuts(
            lesson["duration"], candidates, threshold=subtopic_threshold,
            spacing=24, edge=20, seconds_per_cut=70,
        )
        coverage_cuts = sorted(set(section_cuts) | set(article_cuts))
        max_span, max_parts = (50, 2) if budget < 100 else (30, 3)
        additional_cuts = []
        for left, right in pairwise([0, *coverage_cuts, lesson["duration"]]):
            length = right - left
            parts = min(max_parts, math.ceil(length / max_span))
            additional_cuts.extend(left + length * i / parts for i in range(1, parts))
        coverage_cuts = sorted([*coverage_cuts, *additional_cuts])
        coverage_ids = [bisect_right(coverage_cuts, sentence["start"]) for sentence in sentences]
    max_title_words = (
        1 if mode == "words" and budget < 8 * (len(section_cuts) + 1) else 3
    )
    scores = [0.0] * len(sentences) if uniform else [_score(f, model) for f in _features(lesson)]
    if use_extracts:
        scores = [scores[i] for i in source_ids]
        lesson = dict(lesson, sentences=sentences)
    topics, ids = _topics(lesson, section_cuts, vectors, uniform, max_title_words)
    excluded = set()
    if russian or russian_article:
        scores = [score + adjustment for score, adjustment in zip(scores, quality)]
        if any(adjustment >= 0 for adjustment in quality):
            excluded = {i for i, adjustment in enumerate(quality) if adjustment == -1.0}
    priorities = None
    if russian_article:
        priorities = [_article_priority(s["text"], q) for s, q in zip(sentences, quality)]
        excluded.update(i for i, priority in enumerate(priorities) if priority < 0)
    if coverage_ids is not None:
        groups = defaultdict(list)
        for i, group in enumerate(coverage_ids):
            if quality[i] > 0:
                groups[group].append(vectors[i])
        centers = {group: _window_vector(member_vectors) for group, member_vectors in groups.items()}
        for i, group in enumerate(coverage_ids):
            if group in centers:
                scores[i] += 0.25 * _cosine(vectors[i], centers[group])
    choice = _Choice(
        lesson, topics, ids, scores, neighbors, mode, budget, excluded, coverage_ids, priorities,
    )
    if uniform:
        _uniform_pick(lesson, topics, choice)
    else:
        choice.fill()
        choice.improve()
        if include_context:
            _add_bullet_context(lesson, choice)
    for topic in topics:
        members = [i for i in topic.members if i in choice.selected]
        if members:
            selected = [sentences[i] for i in members]
            limit = (
                min(max_title_words, len(_WORD.findall(topic.title)))
                if mode == "words"
                else max_title_words
            )
            title = _title_for_topic(
                topic, sentences, vectors, max_words=limit, source_members=members
            )
            result["sections"].append(
                {
                    "start": min(topic.start, min(s["start"] for s in selected)),
                    "end": max(topic.end, max(s["end"] for s in selected)),
                    "title": title,
                    "bullets": [s["text"] for s in selected],
                    "bullet_sources": [sources[source_ids[i]].copy() for i in members],
                    "frame": _choose_frame(topic.frames, selected),
                }
            )
    if not choice.selected:
        result["warnings"].append(
            "В пределах лимита не удалось выбрать целое предложение с заголовком."
        )
    elif russian_text and mode == "slides" and len(result["sections"]) < budget:
        result["warnings"].append(
            f"Получилось {len(result['sections'])} из {budget} слайдов. Для большего числа не хватило отдельных тезисов."
        )
    elif len(result["sections"]) < sum(bool(topic.members) for topic in topics):
        result["warnings"].append(
            "Некоторые разделы пропущены с учётом лимита и повторов."
        )
    return result


def select(
    lesson: dict, mode: str, budget: int, model=None, *, include_context=True
) -> dict:
    """Select chronological sections under a slide or visible-word budget.

    Pass train_model's JSON-compatible result for learned scores. An optional
    threshold key selects the legacy sentence-based segmenter and threshold.
    Set include_context=False to compare the same selection without local context.
    """
    return _select(
        lesson, mode, budget, model, uniform=False, include_context=include_context
    )


def select_baseline(
    lesson: dict, mode: str, budget: int, strategy: str = "uniform"
) -> dict:
    """Run the equal-time baseline or the fixed-weight semantic baseline."""
    if strategy not in ("uniform", "weighted", "rules"):
        raise ValueError("strategy must be 'uniform', 'weighted' or 'rules'")
    return _select(
        lesson, mode, budget, None, uniform=strategy == "uniform", include_context=False
    )
