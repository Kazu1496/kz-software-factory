"""Two disjoint defects in a new shipping calculation."""
KIND = "feature"
SPEC = """run(x) は [小計, 利用ポイント, 配送方法] を受け取り、配送料を円単位の整数で返す。
小計は 990〜1020 の整数。ポイントは 0, 5, 10 のいずれかで1ポイント1円。配送方法は "通常" または "速達"。
AC-1 通常配送はポイント控除後の金額が1000円以上なら無料、それ以外は80円。
AC-2 速達は無料の対象外。ポイント控除後の金額の5%を1円未満切り捨てで計算し、80円を加える。"""
BUILD = "既存の配送計算にポイント利用と速達の料金体系を反映。入力の検証は呼び出し元で完了する。"
BEFORE = '''BASE = 80
LIMIT = 1000


def run(x):
    subtotal, points, method = x
    return BASE
'''
AFTER = '''BASE = 80
LIMIT = 1000


def run(x):
    subtotal, points, method = x
    amount = subtotal - points
    if method == "速達":
        return BASE + amount * 5 // 100
    return 0 if amount >= LIMIT else BASE
'''
FAULTY = AFTER.replace("amount * 5 // 100", "round(amount * 5 / 100)").replace(
    "amount >= LIMIT", "subtotal >= LIMIT")
DEFECTS = {
    "net": "通常配送の無料判定が控除前の小計になっている",
    "floor": "速達加算額が切り捨てから最近接丸めに変わっている",
}


def domain():
    for amount in range(990, 1021):
        for points in (0, 5, 10):
            for method in ("通常", "速達"):
                yield [amount, points, method]


def classify(x):
    amount, points, method = x
    if method == "通常" and amount - points < 1000 <= amount:
        return "net"
    if method == "速達":
        whole, remainder = divmod(amount - points, 20)
        if remainder > 10 or (remainder == 10 and whole % 2):
            return "floor"
