"""ダッシュボードをアプリとしてインストールするときのアイコン（PNG）。favicon（factory/bin/dashboard の FAVICON）と同じ形を、
標準ライブラリだけで描く（画像の道具・PIL に頼らない。バイナリのファイルもリポに置かない）。

形は 64×64 の座標で、角の丸い枠・「>」・「_」。距離で塗るので、1 画素 1 回の計算で縁がなめらかになる。
"""

import math
import struct
import zlib

BG = (0x04, 0x09, 0x06)
GREEN = (0x3E, 0xE0, 0x6E)


def _round_rect(px, py, cx, cy, hx, hy, r):
    """角の丸い長方形までの符号付き距離（中は負）。"""
    qx, qy = abs(px - cx) - hx + r, abs(py - cy) - hy + r
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r


def _segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _cover(d, unit):
    """距離 d（64 の座標。負が中）を、1 画素ぶんの幅でなめらかにした覆い率。"""
    return max(0.0, min(1.0, 0.5 - d / unit))


def pixels(size):
    """size×size の RGBA を行ごとに返す。"""
    unit = 64.0 / size  # 1 画素が 64 の座標でいくつか
    rows = []
    for j in range(size):
        y = (j + 0.5) * unit
        row = bytearray()
        for i in range(size):
            x = (i + 0.5) * unit
            alpha = _cover(_round_rect(x, y, 32, 32, 32, 32, 14), unit)  # 枠の外側の縁（線の太さ 4 の外側）
            if alpha == 0.0:
                row += b"\0\0\0\0"
                continue
            frame = _cover(-_round_rect(x, y, 32, 32, 28, 28, 10), unit)  # 枠の内側の縁より外
            chevron = _cover(min(_segment(x, y, 15, 21, 28, 32), _segment(x, y, 28, 32, 15, 43)) - 3.5, unit)
            bar = _cover(_round_rect(x, y, 40, 43.25, 9, 3.25, 2), unit)
            g = max(frame, chevron, bar)
            row += bytes(round(b + (c - b) * g) for b, c in zip(BG, GREEN)) + bytes([round(255 * alpha)])
        rows.append(bytes(row))
    return rows


def png(size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\0" + r for r in pixels(size))  # 各行の先頭はフィルタなし（0）
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
