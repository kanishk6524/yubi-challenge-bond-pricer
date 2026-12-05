# Sample evaluation data

All identifiers are **fictional** (`GOVT-SA-2033`, `EURO-STUB-2030`, ...). Term sheets are modelled on
common market conventions (semi-annual 30/360 government-style, ACT/ACT ICMA treasury/gilt/euro style,
quarterly ACT/365F and ACT/360 money-market style, a 100-year bond, a zero, a negative-yield bond, a
distressed bond, short and long front stubs, an ex-coupon bond). Quotes are illustrative, not market data.

The files deliberately contain bad rows so that the one-command run demonstrates rejection handling:

| Row | Defect | Expected code |
|---|---|---|
| `BAD-ZERO-FACE` | face value 0 | `INVALID_INPUT` |
| `BAD-NEG-COUPON` | coupon -1% | `INVALID_INPUT` |
| `BAD-PCT-COUPON` | coupon 5.25 (percent typed as decimal) | `INVALID_INPUT` |
| `BAD-FREQ` | frequency 3 | `INVALID_INPUT` |
| `BAD-AMBIG-DC` | day count `ACT/ACT` (ambiguous) | `UNSUPPORTED_CONVENTION` |
| `BAD-MATURITY` | maturity before issue | `INVALID_INPUT` |
| `BAD-DATE` | 30 February | `INVALID_INPUT` |
| `BAD-NAN` | coupon `NaN` | `INVALID_INPUT` |
| `DUP-ID` x2 | two term sheets, one id | `INVALID_INPUT` (both rejected) |
| `MATURED-2026` | settlement after maturity | `INVALID_SETTLEMENT` |
| `FUTURE-ISSUE-2031` | settlement before issue | `INVALID_SETTLEMENT` |
| quote `UNKNOWN-BOND` | no such bond | `BAD_MARKET_DATA` |
| quote `NCD-QTR-2027` 7.45 | yield in percent units | `INVALID_INPUT` |
| quote `DISTRESSED-2028` -42 | negative price | `INVALID_INPUT` |
| quote `CORP-30E-2028` 18:00 | after valuation time | `FUTURE_QUOTE` |
| quote `CORP-30E-2028` no offset | naive timestamp | `INVALID_INPUT` |
| quote `UST-EOM-2029` 2 Dec | older than 24h | `STALE_QUOTE` |
| quote `ISDA-ACT-2036` x2 | same timestamp, different prices | `CONFLICTING_QUOTES` |
| quote `EURO-CORP-2031` `abc` | not a number | `INVALID_INPUT` |
