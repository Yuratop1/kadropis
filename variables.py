"""Extract mathematical notation from timed transcript text."""

import re
from itertools import chain

_TOKEN = re.compile(r"[^\W\d]\w*|\d+(?:[.,]\d+)?|[=≠<>≤≥+−*/×·÷^°()-]")
_CLAUSE = re.compile(r"[!?;…\n]+|(?<!\d)[.]|[.](?!\d)")
_ASCII = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GREEK = "αβγδεζηθικλμνξοπρστυφχψω"
_INDEX = r"(?:_?[0-9]+|[₀-₉]+)?"
_WRITTEN = re.compile(f"[{_ASCII}{_GREEK}{_GREEK.upper()}]{_INDEX}")
_LOOKALIKES = str.maketrans("ахусеокмртАХУСЕОКМРТ", "axyceokmptAXYCEOKMPT")
_CYRILLIC = re.compile(f"[ахусеокмртАХУСЕОКМРТ]{_INDEX}")
_OPERATORS = frozenset("=≠<>≤≥+−-*/×·÷^")
_UNIT = re.compile(r"(?:[mkcMµμ]?(?:g|m|s|A|V|W|N|Pa|J|Hz|Ohm|Ω|F|H)|[hдч])")
_NON_MATH = re.compile(
    r"\b(?:витамин\w*|команд\w*|логотип\w*|компани\w*|фирм\w*|верс(?:ия|ии|ию|ией|ию)|"
    r"бренд\w*|модел(?:ь|и) телефона|план|пункт|вариант|сериал\w*|поколен\w*|класс\w*|"
    r"маршрут\w*|назван\w*|групп\w*|рендер\w*|альфа тест\w*|игрок\w*)\s*$"
)

# Letter names that coincide with frequent Russian function words (а, в, и, о, у, я)
# are intentionally absent. Written forms still work, including Cyrillic lookalikes.
_ALIASES: dict[str, str] = {}
for _symbol, _forms in {
    "x": "икс икса иксу иксом иксе иксы иксов",
    "y": "игрек игрека игреку игреком игреке игреки игреков",
    "z": "зет зета зету зетом зеде зэд зэда зэт зэта",
    "b": "бэ", "c": "цэ си", "d": "дэ ди", "e": "э",
    "f": "эф эфа эфом", "g": "джи", "h": "аш эйч аша ашем", "i": "ай",
    "j": "джей", "k": "ка кэй", "l": "эль эля элем", "m": "эм эма эмом",
    "n": "эн эна эном", "p": "пэ", "q": "ку кью", "r": "эр эра эром",
    "s": "эс эса эсом", "t": "тэ ти", "u": "ю уу", "v": "вэ ви", "w": "даблъю",
    "α": "альфа альфу альфой альфы", "β": "бета бету беты бетой",
    "γ": "гамма гамму гаммы гаммой", "δ": "дельта дельту дельты дельтой",
    "ε": "эпсилон эпсилона", "ζ": "дзета дзету", "θ": "тета тету теты тетой",
    "λ": "лямбда лямбду лямбды лямбдой", "μ": "мю мью", "ν": "ню", "ξ": "кси",
    "π": "пи", "ρ": "ро", "σ": "сигма сигму сигмы сигмой", "τ": "тау", "φ": "фи",
    "χ": "хи", "ψ": "пси", "ω": "омега омегу омеги омегой",
}.items():
    _ALIASES.update((word, _symbol) for word in _forms.split())

_MATH = re.compile(
    r"\b(?:переменн|уравнен|неравенств|формул|функци|аргумент|коэффициент|интеграл|полином|"
    r"многочлен|пропорци|выражени|производн|модул|координат|корен|уг[ол]|квадрат|куб|"
    r"ускорени|скорост|температур|давлени|плотност|длин|высот|масс|времени|"
    r"сопротивлени|напряжени|частот|сечени|об[ъь]ем|амплитуд|энерги)\w*"
)
_CUE = re.compile(
    r"\b(?:обознач(?:им|аем|или|ается|ить|ени\w*)|назов[её]м|введ[её]м|положим|"
    r"пусть|выразим|выражаем|подставим|сократим|приравняем|заменим|найд[её]м|"
    r"брать|возьм[её]м|букв[ауеой]+|индекс\w*|переменн\w*|икс\w*|игрек\w*)\b"
)
_RELATION = re.compile(
    r"^(?:рав[неы]\w*|будет рав\w*|плюс|минус|умнож\w*|делить|на квадрат|в квадрат\w*|в куб\w*|"
    r"в степени|больше|меньше|пополам|возвед\w*|стремится|деленн\w*|крест|штрих)(?: |$)"
)
_LEFT_RELATION = re.compile(
    r"(?:\b(?:рав[неы]\w*|плюс|минус|умнож\w* на|деленное на|делим на|через|от|квадрат\w*|"
    r"корень из|произведение|сумма|разность))$"
)
_PHYSICAL_CASE = {
    "f": ("F", r"сил[ауыеой]+|гравитаци\w*|тяжест\w*"),
    "v": ("V", r"об[ъь][её]м\w*"),
    "p": ("P", r"мощност\w*|периметр\w*|вес"),
    "u": ("U", r"напряжени\w*"),
    "i": ("I", r"ток\w*"),
    "e": ("E", r"энерги\w*|напряж[её]нност\w*"),
    "r": ("R", r"сопротивлени\w*|газов\w* постоянн\w*"),
    "t": ("T", r"температур\w*|период\w*"),
    "s": ("S", r"площад\w*|путь"),
    "q": ("Q", r"теплот\w*"),
    "n": ("N", r"реакци\w* опор\w*"),
}
_PHYSICAL_PATTERNS = {
    symbol: (upper, re.compile(pattern)) for symbol, (upper, pattern) in _PHYSICAL_CASE.items()
}
_EXPLICIT = re.compile(r"\b(?:букв[ауыей]+|переменн\w*|обознач(?:им|аем|им через)|символ\w*)$")
_UPPERCASE = re.compile(r"(?:больш|прописн|заглавн)(?:ая|ое|ой|ую|ий|ым)")
_LOWERCASE = re.compile(r"(?:маленьк|строчн)(?:ая|ое|ой|ую|ий|им)")
_DESIGNATION = re.compile(
    r"(?:букв|символ|переменн|коэффициент|параметр|аргумент|ось|оси|угол|угла|углу|углом)\w*"
)
_NAMING_VALUE = re.compile(r"(?:числ|значени)\w*")
_EQUALITY = re.compile(r"(?:рав[неы]\w*|будет рав\w*) (?:минус )?(\S+)")
_NUMBER_WORD = re.compile(
    r"(?:\d[\d.,]*|нул\w*|нол\w*|единиц\w*|один|одн\w*|дв[аоуе]\w*|тр[ие]\w*|"
    r"четыр\w*|пят\w*|шест\w*|сем\w*|вос\w*|дев\w*|десят\w*)"
)
_NUMERIC_PI = re.compile(r"(?:число пи\b|пи (?:радиан\w*|деленн\w* на|пополам)\b)")
_DESCRIBES_CHANGE = re.compile(r"(?:увеличива|уменьша|возраста|убыва|стремится|изменя)\w*")
_PRODUCT = re.compile(r"([abckmnxyz])([xyz](?:_?[0-9]+|[₀-₉]+)?)|([ab])([abc])")
_SUPERSCRIPT_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_EXPRESSION_SIGN = frozenset("=≠<>≤≥+−*/×·÷^")
_COEFFICIENTS = re.compile(r"(?:коэффициент|параметр|обозначени|переменн|букв)\w*")
_POINT_LABEL = re.compile(r"(?:точ(?:ка|ке|ку|ки|ек|ках)|вершин\w*|пункт(?:а|у|е|ом|ы|ов|ам|ами|ах)?)")
_DESIGNATION_LINK = re.compile(r"(?:через|букв\w*|обознач\w*|назовем)")
_DEFINITION_TERM = re.compile(r"(?:путь|время|расстояни\w*|площад\w*|глубин\w*|периметр\w*)")
_LIST_ALIASES = {"а": "a", "б": "b", "бы": "b", "бе": "b", "с": "c", "це": "c", "ц": "c", "к": "k"}
_CONDITIONAL_PAST = re.compile(
    r"(?:показыва|задава|обознача|характеризова|означа|меня|изменя|определя|увеличива|уменьша|помога|"
    r"станови|оста|повлия|сдвига|выража|описыва|находи|име|бы)(?:л|ла|ло|ли|лся|лась|лось|лись)"
)
_PREPOSITION_COMPLEMENT = re.compile(r"(?:точност|погрешност|помощ|учет|точк|начал)\w*|квадрата")
_SPOKEN_CYRILLIC_PAIR = re.compile(
    r"(?<![\w«\"])([аб])\s+(?:плюс|минус)\s+([аб]|бэ|бы|бе)(?![\w»\"])",
    re.IGNORECASE,
)
_SPOKEN_SUBSTITUTION = re.compile(
    r"(?<!\w)вместо\s+([аб])\s+и\s+([аб])\s+(?:надо\s+|можно\s+)?подстав\w*",
    re.IGNORECASE,
)
_LETTER_PRODUCTS = {"аикс": ("a", "x"), "аэкс": ("a", "x"), "бэикс": ("b", "x")}
_PRODUCT_CUE = re.compile(r"(?:квадрат|куб|в (?:квадрат|куб|степен)|плюс|минус|равн)\w*\b")
_SPOKEN_PAIR_END = re.compile(
    r"(?:\s*\)?\s*$|[\s,)]*(?:в\s+квадрат|в\s+куб|умнож|дел[её]н|равн|плюс|минус))",
    re.IGNORECASE,
)
_SPOKEN_COEFFICIENT = r"(?:[aаbсcхx]|бэ|бе|б)"
_SPOKEN_FACTOR = r"(?:[aаbбkк][xх]|икс|[xх])"
_SPOKEN_POLYNOMIAL = re.compile(
    rf"(?<!\w)(?P<factor>{_SPOKEN_FACTOR})\s+(?:плюс|минус)\s+(?P<constant>{_SPOKEN_COEFFICIENT})(?!\w)",
    re.IGNORECASE,
)
_SPOKEN_QUOTIENT = re.compile(
    rf"(?<!\w)(?:делим\s+(?:минус\s+|[-−]\s*)?(?P<dividend>{_SPOKEN_COEFFICIENT})\s+на"
    rf"|(?:минус\s+|[-−]\s*)?(?P<numerator>{_SPOKEN_COEFFICIENT}),?\s+дел[её]нн\w*\s+на)"
    rf"\s+(?P<denominator>{_SPOKEN_COEFFICIENT})(?!\w)",
    re.IGNORECASE,
)


def _spoken_operands(clause: str) -> dict[int, tuple[str, ...]]:
    operands = {}
    for pattern in (_SPOKEN_POLYNOMIAL, _SPOKEN_QUOTIENT):
        for expression in pattern.finditer(clause):
            for name, value in expression.groupdict().items():
                if not value:
                    continue
                folded = value.casefold()
                normalized = {"бэ": "b", "бе": "b", "икс": "x"}.get(folded)
                if normalized is None:
                    normalized = folded.translate(_LOOKALIKES).replace("б", "b")
                operands[expression.start(name)] = tuple(normalized)
    return operands

# Reproducible with python -m tools.train_variables. Feature order is the order in _features.
_WEIGHTS = (-0.50263107, 0.96016375, 0.96016375, 1.05832896, 1.14518658, 0.2937607, -1.54285483, 0.12949126, 0.45108997, 0.41924154, 0.2852824, -0.56370882, 0.5954438, -0.80200744)


def _features(left: list[str], right: list[str], symbol: str) -> tuple[bool, ...]:
    near_left = " ".join(left[-4:])
    near_right = " ".join(right[:4])
    near = f"{near_left} {near_right}"
    return (
        bool(_MATH.search(near)),
        bool(_MATH.search(" ".join(chain(left, right)))),
        bool(_CUE.search(near_left)),
        bool(_RELATION.match(near_right)),
        bool(_LEFT_RELATION.search(near_left)),
        bool(_NON_MATH.search(near_left)),
        bool(left and left[-1] in _OPERATORS or right and right[0] in _OPERATORS),
        bool(_EXPLICIT.search(near_left)),
        any(word in _ALIASES and _ALIASES[word] != symbol for word in chain(left[-4:], right[:4])),
        symbol in {"x", "y", "z"},
        bool(right and right[0] in {"версия", "версию", "релиз", "вышел", "вышла", "тест", "канал"}),
        bool(_MATH.match(left[-1]) if left else False),
        bool(left and left[-1].isdigit()),
    )


def _tokens(text: str) -> list[str]:
    return [match[0].lower().replace("ё", "е") for match in _TOKEN.finditer(text)]


def _score(features: tuple[bool, ...]) -> float:
    return _WEIGHTS[0] + sum(weight for enabled, weight in zip(features, _WEIGHTS[1:]) if enabled)


def _written_equation(matches: list[re.Match[str]], index: int, text: str) -> bool | None:
    """Return None if adjacent notation indicates a unit or language name."""
    match = matches[index]
    previous = matches[index - 1] if index else None
    following = matches[index + 1] if index + 1 < len(matches) else None
    if text.startswith("++", match.end()) or previous and previous[0] == "°":
        return None
    if _UNIT.fullmatch(match[0]) and previous:
        if previous[0][0].isdigit() and (match.start() > previous.end() or following and following[0] == "/"):
            return None
        if previous[0] == "/" and index >= 3 and (
            _UNIT.fullmatch(matches[index - 2][0]) and matches[index - 3][0][0].isdigit()
        ):
            return None
    return bool(
        _operator_at(matches, index - 1, index - 2)
        or _operator_at(matches, index + 1, index + 2)
        or following and following[0] == "(" and following.start() == match.end()
        or previous and previous[0] == "(" and previous.start() > 0 and text[previous.start() - 1] in _ASCII
        or previous and previous[0].isdigit() and previous.end() == match.start()
    )


def _operator_at(matches: list[re.Match[str]], operator: int, other_operand: int) -> bool:
    if not 0 <= operator < len(matches):
        return False
    sign = matches[operator][0]
    if sign != "-":
        return sign in _OPERATORS
    if not 0 <= other_operand < len(matches):
        return False
    operand = matches[other_operand][0]
    return bool(operand[0].isdigit() or _WRITTEN.fullmatch(operand) or _CYRILLIC.fullmatch(operand))


def _spoken_symbol(symbol: str, left: list[str]) -> str:
    if not left:
        return symbol
    if _UPPERCASE.fullmatch(left[-1]):
        return symbol.upper()
    if _LOWERCASE.fullmatch(left[-1]):
        return symbol
    convention = _PHYSICAL_PATTERNS.get(symbol)
    if convention:
        for word in reversed(left[-4:]):
            if convention[1].fullmatch(word):
                return convention[0]
            if not _DESIGNATION_LINK.fullmatch(word):
                break
    return symbol


def _designated(left: list[str]) -> bool:
    if left and (_UPPERCASE.fullmatch(left[-1]) or _LOWERCASE.fullmatch(left[-1])):
        left = left[:-1]
    return bool(left and _DESIGNATION.fullmatch(left[-1]))


def _asr_recovery(word: str, left: list[str], right: list[str]) -> str | None:
    if word == "с" and left and left[-1] in {"прик", "ик"} and right and right[0].startswith(("равн", "раве")):
        # A word boundary can split «при икс равном» into «прик с равном».
        return "x"
    if word in {"а", "б", "бе"} and left and left[-1] in {"сначала", "затем", "потом", "будете", "будем"} and (
        len(right) >= 3 and right[0].startswith(("умнож", "дел")) and right[1] == "на"
    ):
        return "a" if word == "а" else "b"
    if word not in {"бы", "б", "бе", "це"}:
        return None
    symbol = "c" if word == "це" else "b"
    before = left[-1] if left else ""
    after = " ".join(right[:4])
    if before in {"как", "хотя", "будто", "якобы", "дабы", "я", "мы", "вы", "он", "она", "они"}:
        return None
    equality = _EQUALITY.match(after)
    if _designated(left) or before.startswith(("квадрат", "куб")) or after.startswith(("в квадрате", "квадрат", "=")):
        return symbol
    if _NAMING_VALUE.fullmatch(before) and after.startswith(("показыва", "обознача", "определя", "задает")):
        return symbol
    if equality and _NUMBER_WORD.fullmatch(equality[1]):
        return symbol
    if (
        word in {"б", "бе"} and before == "минус"
        and len(right) >= 2 and right[0] == "на"
        and any(w.startswith("скобк") for w in right[1:4])
        and any(w.startswith("умнож") for w in left[-3:-1])
    ):
        return "b"
    # Keep operand recovery local so conditional prose does not acquire a symbol
    # just because it occurs near a mathematical term elsewhere in the lesson.
    if before in {"+", "−", "×", "плюс", "минус"} and len(left) > 1:
        operand = left[-2]
        if word in {"бы", "б", "бе"} and after.startswith(("деленное на", "деленная на", "в кубе", "в степени")):
            return "b"
        if word == "бы" and operand == "а" and before in {"плюс", "минус"}:
            return None  # The paired rule also requires the expression to end or continue mathematically.
        if _WRITTEN.fullmatch(operand) or _CYRILLIC.fullmatch(operand) or _NUMBER_WORD.fullmatch(operand):
            return symbol
        if _ALIASES.get(operand) in {"x", "y", "z", "a", "c"}:
            return symbol
    return None


def _spoken_slot(left: list[str], right: list[str], *, cyrillic: bool) -> bool:
    if not right or not left:
        return False
    equality = _EQUALITY.match(" ".join(right[:4]))
    if equality:
        operand = equality[1]
        # A real conjunction or preposition can be followed by "равно" as an adverb.
        return not cyrillic or bool(
            _NUMBER_WORD.fullmatch(operand) or _WRITTEN.fullmatch(operand) or operand in _ALIASES
        )
    if not cyrillic:
        return left[-1] in {"разность", "сумма", "отношение", "произведение"} or (
            left[-1] in {"и", "или"} and len(left) > 1 and bool(_WRITTEN.fullmatch(left[-2]))
            and bool(_MATH.search(" ".join(left[:-2] + right)))
        )
    return False


def _enumerated_designations(words: list[str]) -> set[int]:
    # A list announced as coefficients or variables gives evidence for an otherwise
    # ambiguous Cyrillic single letter. Require at least two consecutive entries.
    positions = set()
    for i, word in enumerate(words):
        if not _COEFFICIENTS.fullmatch(word):
            continue
        indices = []
        seen = set()
        for j in range(i + 1, min(i + 8, len(words))):
            if words[j] in {"и", "или"}:
                continue
            if words[j] == "с" and j + 1 < len(words) and _PREPOSITION_COMPLEMENT.fullmatch(words[j + 1]):
                break
            symbol = _LIST_ALIASES.get(words[j], _ALIASES.get(words[j]))
            if not symbol and _WRITTEN.fullmatch(words[j]):
                symbol = words[j]
            if not symbol or symbol in seen:
                break
            indices.append(j)
            seen.add(symbol)
        if len(indices) >= 2:
            positions.update(indices)
    return positions


def _written_factors(token: str, left: list[str], right: list[str]) -> tuple[str, ...]:
    if not _EXPRESSION_SIGN.intersection(left[-2:] + right[:1]) and not (
        left and _LEFT_RELATION.search(" ".join(left[-2:]))
    ) and not (
        len(left) > 0 and left[-1].isdigit()
        and _RELATION.match(" ".join(right[2:] if right[:2] in (["у", "нас"], ["у", "меня"]) else right))
    ):
        return ()
    token = token.translate(_LOOKALIKES)
    base = token.rstrip(_SUPERSCRIPT_DIGITS)
    product = _PRODUCT.fullmatch(base)
    if product:
        return tuple(filter(None, product.groups()))
    if base != token and _WRITTEN.fullmatch(base):
        return (base,)
    return ()


def recognize_variables(text: str, *, from_speech: bool = False) -> list[str]:
    """Return unique symbols in first-mention order, preserving written case."""
    variables: dict[str, None] = {}
    for clause in _CLAUSE.split(text):
        matches = list(_TOKEN.finditer(clause))
        words = [match[0].lower().replace("ё", "е") for match in matches]
        designations = _enumerated_designations(words) if from_speech else set()
        spoken_operands = _spoken_operands(clause) if from_speech else {}
        # Sentence capitalization in ASR can turn spoken operands into А and Б.
        cyrillic_operands = set()
        if from_speech:
            for pair in _SPOKEN_CYRILLIC_PAIR.finditer(clause):
                if pair[2].casefold() == "бы" and not _SPOKEN_PAIR_END.match(clause, pair.end()):
                    continue
                cyrillic_operands.update((pair.start(1), pair.start(2)))
            for pair in _SPOKEN_SUBSTITUTION.finditer(clause):
                if pair[1].casefold() != pair[2].casefold():
                    cyrillic_operands.update((pair.start(1), pair.start(2)))
        for i, match in enumerate(matches):
            token = match[0]
            word = words[i]
            if not token[0].isalpha():
                continue
            left, right = words[max(0, i - 10):i], words[i + 1:i + 11]
            if from_speech:
                # Speech recognizers often choose arbitrary capitalization for a
                # recorded letter. Apply the algebra convention in explicit syntax.
                if operands := spoken_operands.get(match.start()):
                    for operand in operands:
                        variables.setdefault(_spoken_symbol(operand, left), None)
                    continue
                # Names pronounced adjacent to «икс» occasionally become a single word.
                if word in _LETTER_PRODUCTS and (
                    _PRODUCT_CUE.match(" ".join(right[:2]))
                    or left and left[-1] in {"плюс", "минус", "+", "−"}
                ):
                    for factor in _LETTER_PRODUCTS[word]:
                        variables.setdefault(factor, None)
                    continue
                if word == "бы" and right:
                    following = next((w for w in right[:3] if w not in {"и", "не", "еще", "тоже"}), "")
                    if _CONDITIONAL_PAST.fullmatch(following):
                        continue
                if word == "с" and right and _PREPOSITION_COMPLEMENT.fullmatch(right[0]):
                    continue
                recovered = _asr_recovery(word, left, right)
                if match.start() in cyrillic_operands:
                    recovered = "a" if word == "а" else "b"
                if i in designations:
                    recovered = recovered or _LIST_ALIASES.get(word, _ALIASES.get(word))
                if recovered:
                    variables.setdefault(_spoken_symbol(recovered, left), None)
                    continue
                if word in {"пи", "π"} and (
                    left and _NUMBER_WORD.fullmatch(left[-1])
                    or _NUMERIC_PI.match(" ".join([word, *right]))
                    or left and left[-1] == "число"
                ):
                    continue
                factors = _written_factors(token, left, right)
                if factors:
                    for factor in factors:
                        variables.setdefault(factor, None)
                    continue
                if (_WRITTEN.fullmatch(token) or _CYRILLIC.fullmatch(token)) and (
                    left and _POINT_LABEL.fullmatch(left[-1])
                ):
                    continue
                if word in {"энбольшое", "энбольшая", "и"} and left and (
                    _DESIGNATION_LINK.fullmatch(left[-1]) and any(_DESIGNATION_LINK.fullmatch(w) for w in left[-4:-1])
                ):
                    if word.startswith("эн"):
                        variables.setdefault("N", None)
                        continue
                    if right and _LOWERCASE.fullmatch(right[0]):
                        variables.setdefault("i", None)
                        continue
            cyrillic = bool(_CYRILLIC.fullmatch(token))
            if _WRITTEN.fullmatch(token) or cyrillic:
                symbol = token.translate(_LOOKALIKES)
                if from_speech and symbol == "d" and any(w.startswith("дискриминант") for w in chain(left, right)):
                    symbol = _spoken_symbol("D", left) if not (left and _LOWERCASE.fullmatch(left[-1])) else "d"
                equation = _written_equation(matches, i, clause)
                if equation or (equation is False and not cyrillic and (
                    len(words) == 1 or _score(_features(left, right, symbol)) >= 0
                )) or (equation is not None and from_speech and (
                    i in designations or _designated(left)
                    or (not cyrillic and right[:2] == ["-", "это"] and any(
                        _DEFINITION_TERM.fullmatch(w) or _MATH.fullmatch(w) for w in right[2:6]
                    ))
                    or ((not cyrillic or word in {"а", "х", "у", "с"}) and _spoken_slot(left, right, cyrillic=cyrillic))
                    or (word == "а" and right and right[0] in {"малое", "маленькое", "строчное"}
                        and left and _DESIGNATION_LINK.fullmatch(left[-1]))
                )):
                    variables.setdefault(symbol, None)
            elif (
                word in _ALIASES
                and not (clause[match.end():match.end() + 1] == "-"
                         and clause[match.end() + 1:match.end() + 2].isalpha())
                and (
                    _score(_features(left, right, _ALIASES[word])) >= 0
                    or from_speech and (
                        _designated(left)
                        or _ALIASES[word] in {"x", "y", "z"} and right and _DESCRIBES_CHANGE.fullmatch(right[0])
                        or left and (_UPPERCASE.fullmatch(left[-1]) or _LOWERCASE.fullmatch(left[-1]))
                        or _ALIASES[word] in {"α", "β", "γ", "δ", "θ"} and left and _NUMBER_WORD.fullmatch(left[-1])
                        and _MATH.search(" ".join(left[:-1]))
                    )
                )
            ):
                variables.setdefault(_spoken_symbol(_ALIASES[word], left), None)
    return list(variables)
