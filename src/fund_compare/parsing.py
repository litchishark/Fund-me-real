import re


TOKEN_SPLIT = re.compile(r"[\s,，;；]+")


def parse_fund_codes(raw: str) -> tuple[list[str], list[str]]:
    tokens = [item for item in TOKEN_SPLIT.split(raw.strip()) if item]
    valid, invalid = [], []
    for token in tokens:
        target = valid if re.fullmatch(r"[0-9]{6}", token) else invalid
        if token not in target:
            target.append(token)
    return valid, invalid
