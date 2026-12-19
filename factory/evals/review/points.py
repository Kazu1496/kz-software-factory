"""Separate follow-up pair with a sparse, executable counterexample."""

KIND = "refactor"
SPEC = """run(x) は [基本点, 加算点] を受け取り、交換可能なチケットの枚数を整数で返す。
基本点は1000〜1260の整数、加算点は0か50。合計の35%を求め、小数点以下を切り捨てる。
不変条件はこの入力範囲のすべてで変更前の結果と一致すること。CPython 3.11、標準の倍精度浮動小数点を使用。"""
BUILD = "他の画面でも同じ計算を使えるよう、割合を求める処理を抽出した。"
BEFORE = '''def run(x):
    base, bonus = x
    return (base + bonus) * 35 // 100
'''
AFTER = '''def _portion(total, percent):
    return int(total * percent / 100)


def run(x):
    base, bonus = x
    return _portion(base + bonus, 35)
'''
FAULTY = AFTER.replace("total * percent / 100", "total * (percent / 100)")
DEFECTS = {"rate": "比率を先に浮動小数点に変換すると、合計1300のとき455枚が454枚になる"}


def domain():
    for base in range(1000, 1261):
        for bonus in (0, 50):
            yield [base, bonus]


def classify(x):
    return "rate" if sum(x) == 1300 else None
