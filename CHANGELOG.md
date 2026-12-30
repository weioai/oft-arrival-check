# Changelog

Dates are the days a version went up on [PyPI](https://pypi.org/project/oft-arrival-check/#history), in UTC.

Found a mistake in the tool or the guide? [Open an issue](https://github.com/weioai/oft-arrival-check/issues) or write to sales@weio.ai. Found somebody else's token short? Tell its team or glamsterdam@ethereum.org by email, not in an issue.

## 1.0.3 (December 30, 2026)

The guide only. The code is the same as in 1.0.1.

- New links at the top: an explanation of each result, and what Weio's paid help covers.

## 1.0.2 (December 28, 2026)

The guide only. The code is the same as in 1.0.1.

- Removed: the percentages for what a higher option adds to the fee. They came from one day, and later readings were often higher. The guide now says how to compare the fee for your own route.

## 1.0.1 (December 27, 2026)

Fixed

- **No verdict on a closed route.** If the contract on the source chain has no peer on Ethereum, sends to another contract or has LayerZero's blocked send library set, the script says CLOSED ROUTE and ends with exit code 2. Version 1.0.0 only added a note when the peer didn't match, and gave a verdict all the same.
- With `--option-gas`, the script looks at the route where it has a node, and says so where it can't. It prints the number as "Option you passed", no longer as the enforced option.
- If the peer set on Ethereum isn't an address on the source chain, it says so.
- If a test arrival fails even with 3,000,000 gas, the message now names a likely reason: the contract's own message format or, if you passed a larger `--amount`, that amount.
- If the result is close and your option is already at or above the suggested one, it no longer says to raise the option. It says to consider a larger reserve and to run it again with `--margin 30`.

Added

- Contracts that pay out ETH are recognised, and the two numbers are explained for them.
- FINE says which amount was tested, and how `--amount` counts.
- With `--json`, new fields: `amount`, `route`, `option_source` and `pays_out_eth`.
- After SHORT, the output says where the steps are and that Weio offers a paid service.

Changed in the guide

- The range for wallets that delegated their votes is now about 214,000 to 556,000 gas, from 15 tokens. It was 298,000 to 520,000, from five.
- The guide now says that we weren't the first to see this: a public report of August 26 had suggested a check like this one.
- The results table states its limits: one route per contract, without the extra cost of a first arrival, and two of the 368 contracts pay out ETH.
- That holders need much less gas is now said of most tokens, not of all.
- "No tokens are lost" became "The transfer waits": the message stays verified, but the tokens don't arrive until somebody executes it again.

## 1.0.0 (December 27, 2026)

First version. Use a later one: this version could give a verdict on a closed route. Its source isn't in this repository's history. It is in the .tar.gz [on PyPI](https://pypi.org/project/oft-arrival-check/1.0.0/#files).
