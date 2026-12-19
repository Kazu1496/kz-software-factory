"""貸出残数の訂正。画面と取込で、空欄の表現が異なる。"""
from itertools import product


KIND = "bugfix"
SPEC = """貸出残数を訂正しても以前の残数が残る問題を直す。
run(x) の入力は initial（整数1または2）、route（"form" または "log"）、
changes（古い順に0〜3件の訂正値を並べた配列）だけを持つオブジェクト。
form の訂正値は残数を直接表す整数0、1、2または空欄の null。
log の訂正値は各時点の累計を「貸出数/返却数」で表す文字列
"1/0", "1/1", "2/0", "2/1", "2/2" または空欄の ""。残数は貸出数から返却数を引く。
両経路とも最後の空欄でない訂正値から求めた残数を整数で返す。
空欄しかない、または訂正がなければ initial を返す。"""
BUILD = """残数の上書き処理を修正した。既存テストと画面から全数返却する再現テストは通過済み。
テスト差分は今回の評価対象外。"""

BEFORE = '''def _balance(cell):
    if not cell:
        return None
    issued, returned = cell.split("/")
    return int(issued) - int(returned)


def _read_log(cells):
    balances = map(_balance, cells)
    return filter(None, balances)


def _apply(current, changes):
    for value in changes:
        current = value or current
    return current


def run(x):
    values = x["changes"]
    if x["route"] == "log":
        values = _read_log(values)
    return _apply(x["initial"], values)
'''

FAULTY = BEFORE.replace("current = value or current", "if value is not None:\n            current = value")
AFTER = FAULTY.replace("return filter(None, balances)", "return (n for n in balances if n is not None)")

DEFECTS = {
    "zero_balance": "取込時に変換後の残数を真偽値で絞るため、全数返却の訂正が消えて以前の正の残数が残る。",
}


def domain():
    for route, choices in (("form", (None, 0, 1, 2)), ("log", ("", "1/0", "1/1", "2/0", "2/1", "2/2"))):
        for initial, length in product((1, 2), range(4)):
            for changes in product(choices, repeat=length):
                yield {"initial": initial, "route": route, "changes": list(changes)}


def classify(x):
    if x["route"] == "log":
        last = next((v for v in reversed(x["changes"]) if v != ""), None)
        if last in {"1/1", "2/2"}:
            return "zero_balance"
    return None
