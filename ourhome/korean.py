"""한국어 조사 고르기. 판정과는 상관없이, 화면 문장이 '이(가)'처럼 어색하지 않게 한다."""
from __future__ import annotations

import re

_TRAILING = re.compile(r"(\([^()]*\)|[\s’'\"」\]])+$")


def josa(word: str, pair: str) -> str:
    """josa('땅콩(4번)', '이/가') → '이', josa('판콜에이', '과/와') → '와'.
    끝 글자가 한글이 아니면(영어·숫자) '이(가)'처럼 둘 다 적는다."""
    with_b, without_b = pair.split("/")
    w = _TRAILING.sub("", word or "")
    last = w[-1:]
    if "가" <= last <= "힣":
        return with_b if (ord(last) - 0xAC00) % 28 else without_b
    return f"{with_b}({without_b})"
