"""座席のキャンセル待ち。再登録を含む履歴の圧縮を評価する。"""

KIND = "refactor"
SPEC = """公開関数 run(x) は、空のキャンセル待ちに到着順で届いた手続きを反映して、
優先度の高い順に待機中の人の名前を文字列のリストで返す。空なら []。
x は長さ0〜4のリスト。各要素は [名前, 操作] のリスト。名前は "A" か "B"、
操作は "普通"、"優先"、"取消" のいずれか。優先は普通より先とする。
普通と優先は、待機中なら順番を取り直さず区分だけを変更し、それ以外なら新規に受け付ける。
取消は待機を終了する。待機していない人の取消は無視する。
区分が同じなら現在の待機を開始した順とする。全入力で既存の結果を維持すること。"""
BUILD = "履歴の集約を補助関数に移し、二つの辞書で管理していた処理を簡素化した。"

BEFORE = '''def _events(x):
    codes = {"普通": 0, "優先": 1, "取消": None}
    for name, action in x:
        yield name, codes[action]


def run(x):
    start = {}
    rank = {}
    for i, (name, value) in enumerate(_events(x)):
        if value is None:
            start.pop(name, None)
            rank.pop(name, None)
        else:
            start.setdefault(name, i)
            rank[name] = value
    return sorted(rank, key=lambda n: (-rank[n], start[n]))
'''

AFTER = '''def _events(x):
    codes = {"普通": 0, "優先": 1, "取消": None}
    for name, action in x:
        yield name, codes[action]


def _waiting(events):
    latest = {}
    for name, value in events:
        if value is None:
            latest.pop(name, None)
        else:
            latest[name] = value
    return latest


def run(x):
    rank = _waiting(_events(x))
    return sorted(rank, key=rank.get, reverse=True)
'''

FAULTY = '''def _events(x):
    codes = {"普通": 0, "優先": 1, "取消": None}
    for name, action in x:
        yield name, codes[action]


def _waiting(events):
    latest = {}
    for name, value in events:
        latest[name] = value
    return {name: rank for name, rank in latest.items() if rank is not None}


def run(x):
    rank = _waiting(_events(x))
    return sorted(rank, key=rank.get, reverse=True)
'''

DEFECTS = {
    "queue_order": "取消を最後にまとめて除くため、再受付時も最初の操作時の辞書順が残り、同じ区分で順序が逆転する。"
}


def domain():
    from itertools import product

    actions = list(product(("A", "B"), ("普通", "優先", "取消")))
    for size in range(5):
        for history in product(actions, repeat=size):
            yield [list(event) for event in history]


def classify(x):
    # 最初に現れた人の現在の待機開始より、もう一人の待機開始が早ければ逆転する。
    if not x:
        return None
    first = x[0][0]
    other = "B" if first == "A" else "A"
    starts, levels = [], []
    for person in (first, other):
        history = [(i, action) for i, (name, action) in enumerate(x) if name == person]
        if not history or history[-1][1] == "取消":
            return None
        levels.append(history[-1][1])
        cutoff = max((i for i, action in history if action == "取消"), default=-1)
        starts.append(min(i for i, _ in history if i > cutoff))
    if levels[0] == levels[1] and starts[0] > starts[1]:
        return "queue_order"
    return None
