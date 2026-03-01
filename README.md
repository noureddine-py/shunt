# shunt

A metering, tariff and settlement engine for an electricity distributor, in
pure Python with no third-party runtime dependencies.

Early days: the arithmetic that everything else will stand on — units,
quantities, money, rates and a time-zone model that does not need a database.

## Conventions

* **Half-open ranges** everywhere: `[start, end)`.
* **Decimal, never float.** Values enter through `to_decimal`, which converts
  floats via `str` so a rate of `0.1` is `0.1`.
* **Round once**, at the point a product becomes a charge line.

## Development

```sh
python -m pytest -q
```
