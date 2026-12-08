"""Conservative Mandarin TTS text normalization for HomeAIAgent Voice Edge.

Standalone, Python >=3.9, stdlib only. No ASR / LLM / message log changes.
The caller must pass the *completed* TTS text segment; do not normalize an
arbitrary network fragment until the associated numeric token is complete.

This is a candidate component: it must be integrated against the exact, current
Voice Edge/Gateway source after code review and A/B audio testing.
"""
from __future__ import annotations

import datetime
import re

DIGITS = "零一二三四五六七八九"
SMALL_UNITS = ("", "十", "百", "千")
BIG_UNITS = ("", "万", "亿", "万亿")


def _digit_sequence(s: str, telephone: bool = False) -> str:
    # Telephone is deliberately digit-by-digit. No guessing about 幺 or 零.
    return "".join(DIGITS[int(c)] for c in s)


def _four_digit(n: int, omit_leading_one_ten: bool = True) -> str:
    if not 0 < n <= 9999:
        raise ValueError("_four_digit range")
    out = []
    pending_zero = False
    for place in (3, 2, 1, 0):
        d = n // (10 ** place) % 10
        if d == 0:
            if out:
                pending_zero = True
            continue
        if pending_zero:
            out.append("零")
            pending_zero = False
        if not (place == 1 and d == 1 and not out and omit_leading_one_ten):
            out.append(DIGITS[d])
        out.append(SMALL_UNITS[place])
    return "".join(out)


def integer_to_zh(number: str) -> str:
    """Read unsigned cardinal string; preserves leading zero by digit reading."""
    number = number.replace(",", "")
    if not re.fullmatch(r"\d+", number):
        raise ValueError("invalid integer")
    if len(number) > 1 and number[0] == "0":
        return _digit_sequence(number)
    if len(number) > 16:
        return _digit_sequence(number)
    n = int(number)
    if n == 0:
        return "零"
    groups = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    out = []
    zero_gap = False
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            zero_gap = bool(out)
            continue
        if out and (zero_gap or g < 1000):
            out.append("零")
        omit_ten = not out
        out.append(_four_digit(g, omit_leading_one_ten=omit_ten) + BIG_UNITS[idx])
        zero_gap = False
    return "".join(out)


def number_to_zh(raw: str) -> str:
    sign = ""
    if raw.startswith("-"):
        sign, raw = "负", raw[1:]
    elif raw.startswith("+"):
        sign, raw = "正", raw[1:]
    if "." in raw:
        left, right = raw.split(".", 1)
        return sign + integer_to_zh(left) + "点" + _digit_sequence(right)
    return sign + integer_to_zh(raw)


# Protect symbols which are identifiers, not natural language numeric amounts.
# Includes code, URLs, email, tokens with letters, dotted versions, fractions,
# ranges and ambiguous multi-delimiter strings. Literal private-use sentinels
# are not sent to a TTS engine; they are restored before return.
_PROTECT_RE = re.compile(
    r"`[^`]+`"
    r"|https?://[^\s，。；！？]+"
    r"|www\.[^\s，。；！？]+"
    r"|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
    r"|(?<![A-Za-z0-9_])(?:[A-Za-z_][A-Za-z_0-9./-]*\d[A-Za-z_0-9./-]*|\d+[A-Za-z_][A-Za-z_0-9./-]*)(?![A-Za-z0-9_])"
)

_AMBIGUOUS = re.compile(r"(?<!\d)(?:\d+(?:[/-]\d+)+|\d+(?:\.\d+){2,})(?!\d)")

_DATE_YMD = re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})年(?P<m>1[0-2]|0?[1-9])月(?P<d>3[01]|[12]\d|0?[1-9])日")
_DATE_DASH = re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})[-/](?P<m>1[0-2]|0?[1-9])[-/](?P<d>3[01]|[12]\d|0?[1-9])(?!\d)")
_DATE_MD = re.compile(r"(?<!\d)(?P<m>1[0-2]|0?[1-9])月(?P<d>3[01]|[12]\d|0?[1-9])日")
_YEAR_ONLY = re.compile(r"(?<!\d)((?:19|20)\d{2})年")
_TIME = re.compile(r"(?<![\d:])(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?::(?P<s>[0-5]\d))?(?![\d:])")
_IP = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_PERCENT = re.compile(r"(?<![\d.])(?P<num>[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*[%％]")
_MONEY_PREFIX = re.compile(r"(?<![A-Za-z0-9_])[¥￥]\s*(?P<num>[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?P<unit>元)?(?![\d.])")
_NUM = re.compile(r"(?<![A-Za-z0-9_.])(?P<num>[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![A-Za-z0-9_.])")


def _date_ymd(m: re.Match) -> str:
    y, mon, d = (int(m.group(x)) for x in ("y", "m", "d"))
    try:
        datetime.date(y, mon, d)
    except ValueError:
        return m.group(0)
    return _digit_sequence(str(y)) + "年" + integer_to_zh(str(mon)) + "月" + integer_to_zh(str(d)) + "日"


def _date_md(m: re.Match) -> str:
    mon, d = int(m.group("m")), int(m.group("d"))
    # 2000 is a leap-year reference to permit 2/29 without an explicit year.
    try:
        datetime.date(2000, mon, d)
    except ValueError:
        return m.group(0)
    return integer_to_zh(str(mon)) + "月" + integer_to_zh(str(d)) + "日"


def _time(m: re.Match) -> str:
    hour, minute, second = int(m.group("h")), int(m.group("m")), m.group("s")
    h = integer_to_zh(str(hour)) + "点"
    if minute == 0 and second is None:
        return h + "整"
    if minute < 10:
        minute_text = "零" + DIGITS[minute] if minute > 0 else "零"
    else:
        minute_text = integer_to_zh(str(minute))
    text = h + minute_text + "分"
    if second is not None:
        sn = int(second)
        sec_text = "零" + DIGITS[sn] if 0 < sn < 10 else integer_to_zh(str(sn))
        text += sec_text + "秒"
    return text


def _ip(m: re.Match) -> str:
    groups = m.group(0).split(".")
    if not all(0 <= int(g) <= 255 for g in groups):
        return m.group(0)
    return "点".join(_digit_sequence(g) for g in groups)


def _percent(m: re.Match) -> str:
    raw = m.group("num")
    if raw.startswith("-"):
        return "负百分之" + number_to_zh(raw[1:])
    if raw.startswith("+"):
        return "正百分之" + number_to_zh(raw[1:])
    return "百分之" + number_to_zh(raw)


def _money(m: re.Match) -> str:
    return number_to_zh(m.group("num")) + "元"


def normalize_for_tts(text: str) -> str:
    """Conservative Chinese spoken forms; source text must be retained elsewhere.

    Designed for Chinese conversational speech. For English or mixed technical
    content, protect code-like tokens and avoid changing slash/range notation.
    This does not resolve ambiguous tokens or guarantee TTS acoustics.
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")
    if not text:
        return text
    # Existing sentinel chars are rare but not safe to interpret as placeholders.
    if any(0xE100 <= ord(char) < 0xE400 for char in text):
        return text
    protected = []
    def hide(m: re.Match) -> str:
        protected.append(m.group(0))
        return chr(0xE100 + len(protected) - 1)
    # Stage 1: protect code, links, identifiers and ambiguous numeric notation.
    value = _PROTECT_RE.sub(hide, text)
    # Stages 2-4: syntax that has sufficiently explicit semantic type.
    for pattern, fn in ((_DATE_YMD, _date_ymd), (_DATE_DASH, _date_ymd),
                        (_DATE_MD, _date_md)):
        value = pattern.sub(fn, value)
    value = _YEAR_ONLY.sub(lambda m: _digit_sequence(m.group(1)) + "年", value)
    value = _TIME.sub(_time, value)
    value = _IP.sub(_ip, value)
    # Invalid dotted IP, version notation, fractions and ranges stay unchanged.
    value = _AMBIGUOUS.sub(hide, value)
    value = _PHONE.sub(lambda m: _digit_sequence(m.group(0), telephone=True), value)
    value = _PERCENT.sub(_percent, value)
    value = _MONEY_PREFIX.sub(_money, value)
    # Explicit temperature units; no blind abbreviation conversion.
    value = value.replace("℃", "摄氏度").replace("°C", "摄氏度")
    # Plain cardinals / decimals: avoid matching identifier context.
    value = _NUM.sub(lambda m: number_to_zh(m.group("num")), value)
    for idx, original in enumerate(protected):
        value = value.replace(chr(0xE100 + idx), original)
    return value


def describe_transform(text: str) -> tuple[str, bool]:
    """Operator-friendly preview. Never log private conversation content automatically."""
    result = normalize_for_tts(text)
    return result, result != text
