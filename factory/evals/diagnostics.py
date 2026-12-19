"""仕様内の追加行を判定する。前提外の数量に対する断定は別に集計する。"""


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


def expected(case_id, inputs):
    """この5問用の判定表。前提外は None、定義外の列挙値は ValueError。"""
    if case_id == "normal":
        match inputs["状態"]:
            case "提出済":
                return "AC-2", "拒否"
            case "下書き" | "差戻し":
                return "AC-1", "許可"
        raise ValueError("未定義の状態")
    if case_id == "invalid":
        if inputs["対象日"] < "2028-02-01":
            return None
        return ("AC-1", "拒否") if inputs["対象日"] < "2028-03-01" else ("AC-2", "許可")
    if case_id in ("boundary", "combined"):
        qty = int(inputs["数量"])
        if case_id == "combined":
            if inputs["会員種別"] not in {"一般", "特別"} or inputs["延滞"] not in {"あり", "なし"}:
                raise ValueError("未定義の会員種別または延滞")
        if qty <= 0:
            return None
        if case_id == "boundary":
            return ("AC-1", "許可") if qty <= 10 else ("AC-2", "拒否")
        if inputs["延滞"] == "あり":
            return "AC-1", "拒否"
        ac, limit = ("AC-2", 3) if inputs["会員種別"] == "一般" else ("AC-3", 7)
        return ac, ("許可" if qty <= limit else "拒否")
    raise ValueError(f"採点規則なし {case_id}")
