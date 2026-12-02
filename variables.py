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
_ALIASES = {}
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


def _spoken_symbol(word: str, left: list[str]) -> str:
    symbol = _ALIASES[word]
    if not left:
        return symbol
    if _UPPERCASE.fullmatch(left[-1]):
        return symbol.upper()
    if _LOWERCASE.fullmatch(left[-1]):
        return symbol
    convention = _PHYSICAL_PATTERNS.get(symbol)
    if convention and convention[1].fullmatch(left[-1]):
        return convention[0]
    return symbol


def recognize_variables(text: str) -> list[str]:
    """Return unique symbols in first-mention order, preserving written case."""
    variables: dict[str, None] = {}
    for clause in _CLAUSE.split(text):
        matches = list(_TOKEN.finditer(clause))
        words = [match[0].lower().replace("ё", "е") for match in matches]
        for i, match in enumerate(matches):
            token = match[0]
            word = words[i]
            if not token[0].isalpha():
                continue
            left, right = words[max(0, i - 10):i], words[i + 1:i + 11]
            cyrillic = bool(_CYRILLIC.fullmatch(token))
            if _WRITTEN.fullmatch(token) or cyrillic:
                symbol = token.translate(_LOOKALIKES)
                equation = _written_equation(matches, i, clause)
                if equation or (equation is False and not cyrillic and (
                    len(words) == 1 or _score(_features(left, right, symbol)) >= 0
                )):
                    variables.setdefault(symbol, None)
            elif (
                word in _ALIASES
                and not (clause[match.end():match.end() + 1] == "-"
                         and clause[match.end() + 1:match.end() + 2].isalpha())
                and _score(_features(left, right, _ALIASES[word])) >= 0
            ):
                variables.setdefault(_spoken_symbol(word, left), None)
    return list(variables)
