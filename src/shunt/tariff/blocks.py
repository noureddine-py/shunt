"""Block (tiered) pricing.

A block tariff prices the first N kWh at one rate, the next M at another, and
everything above at a third.  The algebra is simple and the mistakes are
famous: charging the *whole* consumption at the top block's rate, or scaling
the thresholds by the wrong number of days on a short bill.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from shunt.core.errors import TariffError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.tariff import Block

__all__ = [
    "BlockShare",
    "split_into_blocks",
    "block_amounts",
    "effective_rate",
    "quantity_in_block",
]


@dataclass(frozen=True, slots=True)
class BlockShare:
    """How much consumption fell into one block, and at what price."""

    index: int
    lower: Decimal
    upper: Decimal | None
    quantity: Decimal
    rate: Rate

    @property
    def is_final(self) -> bool:
        return self.upper is None

    @property
    def width(self) -> Decimal | None:
        return None if self.upper is None else self.upper - self.lower

    @property
    def is_full(self) -> bool:
        """Whether the block was filled to its ceiling."""

        return self.upper is not None and self.quantity >= self.upper - self.lower

    def amount(self) -> Money:
        return self.rate.apply(self.quantity)

    def describe(self) -> str:
        ceiling = "and above" if self.upper is None else f"to {self.upper}"
        return f"block {self.index} ({self.lower} {ceiling}): {self.quantity} at {self.rate.format()}"


def split_into_blocks(
    total: object,
    blocks: Sequence[Block],
    threshold_scale: object = 1,
) -> tuple[BlockShare, ...]:
    """Divide ``total`` across ``blocks``, scaling the thresholds first.

    ``threshold_scale`` is how a daily-basis block tariff stays fair over
    periods of different lengths: a 500 kWh/day first block over 28 days is a
    14,000 kWh first block for that bill.  Blocks that take no energy are
    still returned, with a zero quantity, so a bill can show the structure.
    """

    if not blocks:
        raise TariffError("no blocks to split across")
    scale = to_decimal(threshold_scale)
    if scale <= 0:
        raise TariffError("block threshold scale must be positive", value=str(scale))
    remaining = to_decimal(total)
    if remaining < 0:
        raise TariffError("cannot split a negative quantity across blocks", value=str(remaining))

    shares: list[BlockShare] = []
    lower = Decimal(0)
    for index, block in enumerate(blocks):
        if block.upper_kwh is None:
            shares.append(BlockShare(index, lower, None, remaining, block.rate))
            remaining = Decimal(0)
            continue
        ceiling = block.upper_kwh * scale
        if ceiling <= lower:
            raise TariffError(
                "scaled block thresholds are not increasing",
                index=index,
                lower=str(lower),
                upper=str(ceiling),
            )
        width = ceiling - lower
        taken = remaining if remaining < width else width
        shares.append(BlockShare(index, lower, ceiling, taken, block.rate))
        remaining -= taken
        lower = ceiling
    if remaining > 0:  # pragma: no cover - guarded by the final unbounded block
        raise TariffError("block structure did not absorb the whole quantity", left=str(remaining))
    return tuple(shares)


def block_amounts(
    total: object,
    blocks: Sequence[Block],
    threshold_scale: object = 1,
) -> tuple[tuple[BlockShare, Money], ...]:
    """The shares paired with the money each one costs."""

    return tuple((share, share.amount()) for share in split_into_blocks(total, blocks, threshold_scale))


def effective_rate(
    total: object,
    blocks: Sequence[Block],
    threshold_scale: object = 1,
    currency: str = "USD",
) -> Rate:
    """The single rate that would produce the same bill as the block structure."""

    quantity = to_decimal(total)
    if quantity == 0:
        return Rate.zero(currency)
    charged = Money.zero(currency)
    for share in split_into_blocks(quantity, blocks, threshold_scale):
        charged = charged + share.amount()
    return Rate(charged.amount / quantity, currency, Unit.KWH)


def quantity_in_block(shares: Sequence[BlockShare], index: int) -> Quantity:
    for share in shares:
        if share.index == index:
            return Quantity(share.quantity, Unit.KWH)
    raise TariffError("no such block", index=index)
