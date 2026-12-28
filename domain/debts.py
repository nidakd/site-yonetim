"""Dairenin net borcunun borç kalemlerine dağılımı.

Net borç defterden gelir ve değişmez; kalemler yalnızca bu tutarın neden oluştuğunu gösterir. Kalemlerin
toplamı netten büyükse fark avanstır ve tahsilat kuralıyla (önce en eski borç) kalemlerden düşülür.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence

from .allocation import OpenItem, allocate


def split_net(net: int, items: Sequence[OpenItem]) -> tuple[dict[Hashable, int], int]:
    """(kalem → avans düşüldükten sonra kalan, kaleme bağlanamayan tutar). İkisinin toplamı her zaman nettir.

    Net sıfır ya da negatifse (avanslı daire) borç yoktur."""
    if net <= 0:
        return {}, 0
    left = {item.id: item.remaining for item in items}
    advance = sum(left.values()) - net
    if advance <= 0:
        return left, -advance
    for item_id, amount in allocate(advance, items).lines:
        left[item_id] -= amount
    return {k: v for k, v in left.items() if v}, 0
