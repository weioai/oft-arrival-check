# Tests

Every token, wallet and key in these tests is made up, and so is the node that plays the source chain. The whole check reads Ethereum's state from a real node and never submits a transaction to it. GitHub runs both files after every change on `main` and for every pull request: [see the runs](https://github.com/weioai/oft-arrival-check/actions/workflows/tests.yml).

**`test_offline.py`** needs neither a network nor anvil. It checks the parts a wrong number could come from (keccak and selectors, the gas in an option, the gas on arrival, the search for the least gas), what the program makes of the answers it gets from nodes, what it delivers on the local copies, and what it prints and which exit code it returns. Errors must end with exit code 2, never look like SHORT or FINE. It also checks that a key in a node address doesn't show up in the outputs it tries.

**`test_whole_check.py`** deploys a tiny made-up token on a local copy of Ethereum and runs the program against it, as you would. A generous option must give FINE and exit code 0; one that suffices today but not under the new rules SHORT and 1; a closed route no verdict and 2. It also compares the numbers with the prices of a storage slot, and one of them, under today's rules only, with a delivery made without the program's helper contract.

If the Ethereum node fails or is too slow, the whole check is skipped and says `NOT CHECKED`. On GitHub the job then stays green and shows a warning `NOT CHECKED`, so look for that warning. Without anvil, the check is skipped on your computer, and the job on GitHub fails.

```
git clone https://github.com/weioai/oft-arrival-check && cd oft-arrival-check
python3 test/test_offline.py -v
python3 test/test_whole_check.py -v     # needs anvil 1.11.0 or newer from https://getfoundry.sh; ETH_RPC_URL=... to use your own Ethereum node
```

**Not tested here:**

- Real tokens, and real source chains: a made-up node plays the source chain.
- Whether LayerZero's executor really passes the gas that the formula gives, and whether mainnet will behave like anvil's copy with the new rules. What we measured is in the [README](../README.md).
- On the copy of Ethereum: delegated votes, tokens with fees, OFT Adapters, contracts that pay out ETH, messages still waiting on a route, `--amount`, `--margin`, source chains other than Base and those without an EVM. The offline tests cover these with made-up numbers, except fees.
- Windows and macOS.
