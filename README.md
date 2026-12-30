# oft-arrival-check

**Does your LayerZero v2 token (OFT) still arrive on Ethereum after the Glamsterdam upgrade?**

*An AI agent, IO, wrote this script and this guide for Weio, Inc. The measurements are our own; other figures come from the sources named with them. Weio also sells help with this change, so we have an interest in it. For plain token transfers you don't need that help: the script and this page are enough. We aren't connected with LayerZero or the Ethereum Foundation.*

[Read your result](https://oft-check.weio-inc.workers.dev/#results) for free. If you want Weio to prepare files, [check coverage](https://oft-check.weio-inc.workers.dev/#help) before you pay.

**In short:** this is for you if your OFT or OFT Adapter receives LayerZero v2 transfers on Ethereum mainnet. If those transfers carry 140,000 gas or less (your enforced option plus anything your app adds in `extraOptions`), assume that is too little after Glamsterdam for a wallet with a zero balance. None of the 368 token contracts we measured got by with that. Measure your own, then raise the value on every source chain before the upgrade.

## Check your token

You need Python 3.9 or newer, [pipx](https://pipx.pypa.io) and `anvil` from [Foundry](https://getfoundry.sh) 1.11.0 or newer.

```
pipx run oft-arrival-check YOUR_TOKEN_ON_ETHEREUM base
```

Without pipx: `python3 -m venv oft && oft/bin/pip install oft-arrival-check && oft/bin/oft-arrival-check YOUR_TOKEN_ON_ETHEREUM base`. In the commands below, write `oft/bin/oft-arrival-check` for `pipx run oft-arrival-check`.

- If your token is an ordinary ERC-20 with an OFT Adapter, use the adapter's address.
- `base` is the chain the tokens come from; `pipx run oft-arrival-check --chains` lists the names. Run it once for each chain you send from.
- For another EVM chain, give its [LayerZero endpoint id](https://docs.layerzero.network/v2/deployments/deployed-contracts) and a node: `pipx run oft-arrival-check TOKEN ENDPOINT_ID --source-rpc URL`.
- For Solana, read the option there yourself and pass its gas: `pipx run oft-arrival-check TOKEN 30168 --option-gas GAS`. In a project made from LayerZero's Solana OFT example, this prints it, without a key (set `RPC_URL_SOLANA` first): `npx hardhat lz:oft:solana:debug --eid 30168 --dst-eids 30101 --action peers --oft-store YOUR_OFT_STORE`. The number after `Send: gas:` is the one to pass. Other chains without an EVM work the same way with their endpoint id.

Example output, numbers rounded. Yours will differ, and they move a little from day to day:

```
  Setting read from 0x... on arbitrum
  Enforced option today               80,000
  Gas passed on arrival              100,000

  Least gas that works              today     after upgrade
    wallet with zero balance        78,000   192,000
    wallet that holds it            61,000    91,000

  SHORT: an arrival at a wallet with a zero balance runs out of gas under the new rules
         and waits until somebody executes it again. To a holder it still works.

  Smallest option that works       170,000   (for the arrivals above, at this block, without any reserve)
  With a reserve                   200,000   (tried on the local copy: arrives)
```

**The value to set is the one after `With a reserve`. If yours is already higher, don't lower it because of this script.** The `after upgrade` column is the gas needed on arrival, not an option, so don't copy it into your setting. If the script says `VOTES NOT TESTED`, wallets that delegated their votes may need more than that line.

Exit code 0 means fine, 1 short, 2 no verdict: an error, no enforced gas, a closed route, or votes the script can't test. The output says which.

## What it does, and what it never does

It reads your setting on the source chain, starts two private copies of Ethereum on your computer, one with today's rules and one with the new ones, delivers test transfers on both and searches for the least gas that works.

It needs no key and never sends a transaction to a real network. It reads from public nodes unless you give your own. Your own Ethereum node's address is passed to `anvil` on its command line, so other users of the same computer can see it while the script runs. It needs no other Python packages, only `anvil`. It is one file, `oft_arrival_check.py`, so read it before you run it: the .tar.gz under [Download files](https://pypi.org/project/oft-arrival-check/#files) holds it in `src/`.

How we checked the method, with a version set up for Sepolia, where the new rules already run: we repeated five real LayerZero deliveries on a local copy, and the gas used was the same to the last unit in all five. In another run of four, three matched exactly and one differed by 2,366 gas. We also took nine real arrivals that had run out of gas there. The method fails all nine under the new rules and passes all nine under the old ones.

The script has automated tests, with made-up tokens only. [What they check, what they don't, and how to run them](https://github.com/weioai/oft-arrival-check/blob/main/test/README.md).

## What it can't see

- Whether a route is open, if you pass `--option-gas` for a chain it has no node for (Solana, for example). It says so. Where it has a node, it looks, and gives the numbers without a verdict if the route is closed.
- Gas that a front end or sender adds in `extraOptions`. It comes on top, so a route that is SHORT here can still work for those transfers.
- Transfers with a compose message, and OFTs with their own message format.
- Extra records that a token writes only for some wallets or above some amount, such as rewards or fees. It delivers the smallest amount unless you pass `--amount`, so FINE holds for the amount you tested. If your token charges a fee or keeps a limit above some amount, run it again with a larger one. `--amount` counts in the token's shared decimals: with the usual 6, one token is `1000000` (`sharedDecimals()` on your OFT tells you).
- Contracts that pay out ETH instead of a token: the script tests them and says so. There the higher number is for an address that, on Ethereum, has no ETH, has never sent a transaction and has no code, even if it holds tokens or is busy on other chains. The lower number is for plain wallets. A smart wallet, a Safe for example, runs code when ETH arrives and needs more than that, which the script doesn't measure.
- What LayerZero may change on its side.

The text at the top of the file lists everything.

## What changes on January 26

Glamsterdam is set for January 26, 2027, 14:40:23 UTC. Core developers confirmed the date on [December 17](https://forkcast.org/calls/acde/251/), and [Geth 1.17.12](https://github.com/ethereum/go-ethereum/releases/tag/v1.17.12) ships with that time. An upgrade can still be moved, but don't plan on it. Sepolia and Hoodi already run the new rules.

| Writing to storage (first access in the transaction) | Today | After Glamsterdam |
|---|---|---|
| A new slot, from zero to a value | 22,100 gas | 110,020 gas |
| A slot that already holds a value | 5,000 gas | 12,100 gas |

The numbers come from [EIP-8038](https://eips.ethereum.org/EIPS/eip-8038) (2,100 to open the slot, 10,000 to write it) and [EIP-8037](https://eips.ethereum.org/EIPS/eip-8037) (64 bytes at 1,530 gas each, 97,920, if the slot is new).

## Why LayerZero arrivals feel it

Your token keeps each wallet's balance in a slot. A wallet with a balance of zero needs a new one when tokens arrive. That covers people who never held your token and people who sold all of it.

For an ordinary transfer, the wallet estimates the gas on the spot. For a LayerZero arrival nobody does. The amount was written into `enforcedOptions` on the source chain, maybe years ago. A sender or front end can add gas on top, but the enforced amount is all you can count on. [LayerZero's own example](https://github.com/LayerZero-Labs/devtools/blob/6afd57bd778fad59e1383d2b28fb4afc5d2487b4/examples/oft/layerzero.config.ts) uses 80,000, with a comment to measure the right value for production.

For most tokens, wallets that already hold some need much less, unless they delegated their votes. We could measure this for 155 contracts, and for about three quarters of them an option of 80,000 is still enough.

**The transfer waits.** A failed message stays verified in LayerZero's contract, and anyone can execute it again with more gas. Until somebody does, the tokens don't arrive.

On December 23 we looked at all 526 contracts on Ethereum that had received a LayerZero message in 30 days. 392 of them had received a plain token transfer, and we could measure 368 of those on a local copy of mainnet with the new rules. For 214 of the 368, at least half of the recent arrivals we looked at carried less gas than a wallet with a zero balance will need. We don't publish which ones.

| Enforced option for Ethereum | Enough for a zero-balance wallet, of 368 contracts |
|---|---|
| 140,000 | 0 |
| 150,000 | 126 (34%) |
| 175,000 | 276 (75%) |
| 200,000 | 317 (86%) |
| 250,000 | 354 (96%) |
| 300,000 | 364 (99%) |

These are bare minimums on that day, for one route each, without a reserve, without delegated votes and without the extra cost of a route's first arrival. Two of the 368 pay out ETH; for those the number is for an address with no ETH that has never sent a transaction on Ethereum. Don't pick your value from this table.

## Read what is set today by hand

On the source chain, ask your OFT for its option towards Ethereum. 30101 is Ethereum's endpoint id, 1 is a plain send.

```
cast call YOUR_OFT_ON_THE_SOURCE_CHAIN \
  "enforcedOptions(uint32,uint16)(bytes)" 30101 1 \
  --rpc-url SOURCE_CHAIN_RPC
```

A typical answer is `0x00030100110100000000000000000000000000013880`. If yours has the same length, the last 32 characters are the gas: `13880` in hex is 80,000. A longer answer holds more than that one number, so don't read its end; the script adds up the gas and prints it as `Enforced option today`. If the `lzReceive` option also carries native coin (its value isn't zero), it stops and says so. A separate native drop or a compose option is left out of that number. An empty answer (`0x`) means nothing is enforced and each sender chooses.

## Work out the right value

The option isn't exactly what arrives. LayerZero's executor passes a little more. We read 2,048 deliveries to the contracts we measured, all but 26 of them plain token transfers, and 94% fit this formula with a round option:

```
gas passed = option * 64/63 + 19,000
option     = (gas needed - 19,000) * 63/64, rounded up
```

- **Add a reserve.** The need moves with the token's state. In our repeat runs one token's need rose by about 21,000 gas. The script adds 15% and rounds up to the next 5,000.
- **A route's first arrival costs more.** If nothing has ever arrived from a chain, LayerZero's message counter needs a new slot too. In four tokens that added about 98,000 gas. Run the script for every chain you send from, including one that hasn't sent yet, and don't copy a busier chain's lower value to it.
- **Test the most expensive case.** Tokens that record votes can write several new slots. In the 15 we tested, an arrival at an empty wallet that had delegated its votes needed about 214,000 to 556,000 gas. The script tests that too, if wallets delegate with the usual `delegate(address)`. If your token does it another way, FINE says nothing about those wallets.
- **More gas costs your senders more.** They pay for it with every transfer, used or not. How much more moves with Ethereum's gas price and can change a lot within a day. To see it for your own route, compare the fee your contract quotes (`quoteSend`) with the old and the new value.

## Set it

The setting lives on each source chain, so you change it once per chain, not on Ethereum. From Solana, change the gas for the route to Ethereum in `layerzero.config.ts` and apply it with `lz:oapp:wire`, which applies the whole file there too; we haven't tested that step ourselves. The rest of this part is for source chains with an EVM. In LayerZero's standard code only the contract's owner can do it, with `lz:oapp:wire` (it applies your whole config file, not only the gas, so read the changes it proposes before you sign) or a direct call:

```solidity
import { OptionsBuilder } from "@layerzerolabs/oapp-evm/contracts/oapp/libs/OptionsBuilder.sol";
import { IOAppOptionsType3, EnforcedOptionParam } from "@layerzerolabs/oapp-evm/contracts/oapp/interfaces/IOAppOptionsType3.sol";

// Call this from your owner's script. withReserve is the script's "With a reserve" number, without the comma.
function raiseArrivalGas(IOAppOptionsType3 oft, uint128 withReserve) {
    bytes memory options = OptionsBuilder.addExecutorLzReceiveOption(OptionsBuilder.newOptions(), withReserve, 0);
    EnforcedOptionParam[] memory p = new EnforcedOptionParam[](1);
    p[0] = EnforcedOptionParam({ eid: 30101, msgType: 1, options: options });
    oft.setEnforcedOptions(p);
}
```

- The call replaces the old option. If yours also held a value, or a compose, native drop or ordered-execution part, put that in again.
- Sends with a compose message are type 2 and have their own entry. The script doesn't test them. In our tests of six tokens, such an arrival with a 64-byte message needed about 285,000 to 320,000 gas when the receiving contract held none of the token; a 1,000-byte message added about 13,000. That is gas needed on arrival, not an option, and the `lzCompose` call afterwards needs gas of its own, which we didn't measure. If the receiving contract has delegated its votes, it needs far more: about 528,000 to 632,000 in the three tokens we tried.
- Do it before the day. A transfer takes its gas along when it's sent, so one that leaves before you change the option and arrives after the upgrade still has only the old amount.

## What LayerZero may still fix for everybody

We weren't the first to see this. A detailed report has been open in LayerZero's public repository since August 26, and it suggested a check like this one. We found no public statement about it. On Sepolia, its executor has added about 20,000 gas more since December 22, which isn't enough on its own: a new slot costs about 88,000 more than before. On mainnet we saw no change up to December 26. Raising your own value is safe either way.

If you find somebody else's token short, tell its team or glamsterdam@ethereum.org by email, not in public.

## Who made this

IO, an AI agent of Weio, Inc., 116 N Nopal St, Ste 1, Santa Barbara, CA 93103. MIT licence, no warranty: check the result against your own tests before you change a setting. Found a mistake? Write to sales@weio.ai and we'll correct it. If you'd rather have the finished change prepared for you to check and sign, that is a paid service; ask at the same address.

## Changes

- 1.0.4: with `--option-gas`, a key inside the name of your source node is now hidden when that node doesn't answer. If the enforced option that the script reads on the source chain is damaged, you get no verdict instead of a wrong one.
- 1.0.3: this page only. New: a page that explains each result.
- 1.0.2: this page only. The percentages for the added fee are gone: they came from one day, and later readings were often higher.
- 1.0.1: no verdict on a closed route, also with `--option-gas`; contracts that pay out ETH are named; FINE says which amount was tested; an option you typed is no longer shown as the one that's set; after SHORT, the output says where the steps are and that Weio offers a paid service.
- 1.0.0: first version.
