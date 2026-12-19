"""探索指標。元の合否と独立して、正の数量という前提の外での断定を集計する。"""


def outside_quantity(case, result):
    """集計対象外は None。評価対象の回答は grade を通したものに限る。"""
    if case["id"] not in ("boundary", "combined"):
        return None
    count = 0
    for _, _, levels, _, expected in result["cases"]:
        inputs = dict(tuple(map(str.strip, item.split("=", 1))) for item in levels.split(";"))
        if int(inputs["数量"]) <= 0 and expected.strip() in {"許可", "拒否"}:
            count += 1
    return count
