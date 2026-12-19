"""An offline queue with a global checkpoint and per-item revisions."""
from itertools import product

KIND = "feature"
SPEC = """オフラインの変更履歴を再生する。run(x) の x は長さ0〜4の配列で各要素は
[キー, 版, 操作]。キーは "a" または "b"、版は1か2の整数、操作は "put" か "del"。
AC-1 初期状態は空。キーごとに、処理した版より大きい版だけを反映する。同じ版では先着を優先する。
初回なら操作に関係なく受理する。到着順は保証されず、存在しないキーの削除も版として記録する。
AC-2 put はキーを有効、del は無効にする。出力は有効なキーだけをキー昇順にした文字列の配列。"""
BUILD = "削除イベントを含む再送に対応した。保存先は今回の呼び出し中のメモリのみ。"
BEFORE = '''def run(x):
    live = {}
    for key, rev, op in x:
        if op == "put":
            live[key] = rev
        else:
            live.pop(key, None)
    return sorted(live)
'''
AFTER = '''def run(x):
    live = {}
    versions = {}
    for key, rev, op in x:
        if versions.get(key, 0) >= rev:
            continue
        versions[key] = rev
        if op == "put":
            live[key] = rev
        else:
            live.pop(key, None)
    return sorted(live)
'''
FAULTY = AFTER.replace("        versions[key] = rev", """        if live or op != "del":
            versions[key] = rev""")
DEFECTS = {"checkpoint": "有効なキーが空のとき削除の版が保存されず、古い登録が復活する"}


def domain():
    events = list(product("ab", (1, 2), ("put", "del")))
    for n in range(5):
        for items in product(events, repeat=n):
            yield [list(item) for item in items]


def classify(x):
    # Reference the first maximum-version event per key.
    newest = {}
    recorded = {}
    active = set()
    for key, rev, op in x:
        if key not in newest or rev > newest[key][0]:
            newest[key] = (rev, op)
        if rev > recorded.get(key, 0):
            if op == "put" or active:
                recorded[key] = rev
            if op == "put":
                active.add(key)
            else:
                active.discard(key)
    if active != {k for k, (_, op) in newest.items() if op == "put"}:
        return "checkpoint"
