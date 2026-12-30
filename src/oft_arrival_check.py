#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Weio, Inc.
"""oft_arrival_check.py - does your LayerZero v2 token still arrive on Ethereum after Glamsterdam?

WHY
  Ethereum's Glamsterdam upgrade (EIP-8037 and EIP-8038, planned for January 26, 2027) raises the price of a new storage slot from
  22,100 to 110,020 gas. A wallet whose balance of your token is zero needs a new slot when the token
  arrives. The arrival, however, carries a fixed amount of gas that was set on the SOURCE chain
  (enforcedOptions). If that amount was sized for the old price, the arrival runs out of gas and waits
  until somebody executes it again with more. The message itself stays verified.

WHAT IT DOES
  1. reads your peer and your enforced option on the source chain (view calls only)
  2. works out how much gas LayerZero's executor hands to EndpointV2.lzReceive for that option
  3. starts two private copies of Ethereum with anvil, one with today's rules, one with the new ones
  4. on those copies, delivers one transfer to a wallet with a zero balance and one to a holder, and
     searches for the least gas that works. If the token records votes, it does the same for wallets
     that delegated their votes, because those need far more
  5. says FINE only if every one of these arrivals works, otherwise SHORT or SHORT FOR DELEGATED VOTES,
     and the smallest option that would have worked for all of them

WHAT IT NEVER DOES
  It needs no key, and it never sends a transaction to a real network. The script itself asks real networks
  only the read-only questions listed in READ_ONLY below. The two local copies fetch the state they need from
  the Ethereum node you use, read-only as well. Everything that changes something goes to 127.0.0.1.

YOU NEED
  Python 3.9+ (no other Python packages) and anvil from Foundry 1.11.0+ (https://getfoundry.sh).

USE
  python3 oft_arrival_check.py TOKEN SOURCE [options]        (or oft-arrival-check, if you installed the package)

  TOKEN    the contract on Ethereum that receives the LayerZero messages: your OFT, or your OFT
           Adapter if the token itself is an ordinary ERC-20 (then NOT the ERC-20's own address)
  SOURCE   a chain name from the list (python3 oft_arrival_check.py --chains) or a LayerZero
           endpoint id such as 30110. One run looks at one source chain, so run it for each chain you send from

  python3 oft_arrival_check.py 0xYourTokenOnEthereum base
  python3 oft_arrival_check.py 0xYourTokenOnEthereum 30295 --source-rpc https://...
  python3 oft_arrival_check.py 0xYourTokenOnEthereum 30168 --option-gas 200000   # e.g. from Solana

  It's a compatibility check. If you find somebody else's token short, tell its team or
  glamsterdam@ethereum.org by email, not in public.

  Exit code: 0 = fine, 1 = short (also if only for delegated votes), 2 = no verdict: an error, no enforced gas,
  a closed route, or votes it can't test (the output says which).

WHAT IT CANNOT SEE
  - Whether the route is open, if you pass --option-gas and it has no node for the source chain. It says so.
  - Gas that your app or a sender adds in extraOptions. It is added on top of the enforced option, so
    a route that is SHORT here can still work for transfers sent through a front end that adds gas.
  - Transfers with a compose message (send type 2), and OFTs with their own message format. It sends
    the standard 40-byte message only.
  - Tokens that keep other records on arrival, such as rewards or fees, for some wallets only, or only above
    some amount. It delivers the smallest amount there is unless you pass --amount. Votes are tested
    if the token answers delegates, delegatee or votingDelegates(address) or getDelegateeByType(address,uint8), or if
    delegate(address) goes through on the copy. A token that keeps votes in some other way can get FINE
    although wallets that delegated need more.
  - What LayerZero will do. If it raises what its executor adds, a SHORT route can become fine without
    you. The formula in executor_gas() was read from deliveries in November and December 2026.
  - An lzReceive option that also carries native coin (its value isn't zero). It stops and says so.
  - A separate native drop or a compose option. It leaves them out of the gas it adds up.
  - An executor of your own. It tells you when your route doesn't use LayerZero's default one.
  - Receivers that are contracts with code that runs on arrival, blocklists, pauses and rate limits
    that depend on the real sender or amount.
  - Other causes of failure. It answers one question about gas.

HOW THE LOCAL DELIVERY WORKS
  On the local copy it borrows the identity of LayerZero's receive library, and of an unused wallet that
  delegates its votes (anvil lets you do that on a copy, never on the real chain). It stores a message as verified in the real EndpointV2 contract, and
  calls lzReceive with a chosen gas limit from a tiny helper contract, as the executor does.

Written by IO, an AI agent acting on behalf of Weio, Inc. (sales@weio.ai). No warranty: check the
result against your own tests before you change a setting. Not connected with LayerZero.
"""
import argparse
import atexit
import concurrent.futures
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# --- fixed addresses on Ethereum, from https://docs.layerzero.network/v2/deployments/deployed-contracts
ETH_EID = 30101
ENDPOINT = "0x1a44076050125825900e736c501f859c50fe728c"      # EndpointV2
RECEIVE_LIB = "0xc02ab410f0734efa3f14628780e6e695156024c2"   # ReceiveUln302

# --- public nodes, so that the script works without any account. Use --source-rpc / --eth-rpc for yours.
ETH_RPC = "https://ethereum-rpc.publicnode.com"
CHAINS = {  # name: (LayerZero endpoint id, public node)
    "arbitrum": (30110, "https://arbitrum-one-rpc.publicnode.com"),
    "avalanche": (30106, "https://avalanche-c-chain-rpc.publicnode.com"),
    "base": (30184, "https://base-rpc.publicnode.com"),
    "bsc": (30102, "https://bsc-rpc.publicnode.com"),
    "optimism": (30111, "https://optimism-rpc.publicnode.com"),
    "polygon": (30109, "https://polygon-bor-rpc.publicnode.com"),
}

# The only questions this script ever asks a real network. None of them can change anything.
READ_ONLY = {"eth_call", "eth_blockNumber", "eth_chainId"}
ETH_CHAIN_ID = 1

# A helper that exists only on the local copy. Input: target, gas limit, calldata.
# It makes the call with exactly that gas limit and returns: success, gas used, return data.
CALLER = "0x00000000000000000000000000000000c0de0001"
CALLER_CODE = ("0x604036038060406000375a600060008360006000600035602035f15a90600052900360205"
               "23d600060403e3d6040016000f3")


HIDE = []   # the parts of the addresses you gave that could be a private key


def hide(*addresses):
    for address in addresses:
        if address and "/" in address:                      # an address, not a chain name
            name, _, rest = re.sub(r"^.*?//", "", address, count=1).replace("?", "/").replace("#", "/").partition("/")
            parts = re.split(r"[^A-Za-z0-9_-]+", rest) + [p for p in re.split(r"[^A-Za-z0-9_-]+", name) if len(p) >= 16]
            HIDE.extend(p for p in parts                    # plain words such as "ethereum-rpc" stay readable
                        if len(p) >= 20 or len(p) >= 8 and not re.fullmatch(r"[a-z]+([-_][a-z]+)*", p))


def clean(text):
    """words that came from a node or from anvil can repeat the address we asked: cut out what could be a key in it,
    terminal control codes, and line breaks, so that it can't look like a line of this script"""
    for part in sorted(HIDE, key=len, reverse=True):
        text = re.sub(re.escape(part), "[hidden]", text, flags=re.I)
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


class NoAnswer(Exception):
    """raised when the script cannot give a reliable answer; the text says why"""


class NodeError(RuntimeError):
    """a node answered with an error. from_contract is True if the call itself failed (a revert), False if the node
    refused or couldn't answer (a limit, no history, a plan that doesn't include this)"""
    def __init__(self, error):
        text = str(error.get("message", error) if isinstance(error, dict) else error)
        super().__init__(clean(text)[:200])
        code = error.get("code") if isinstance(error, dict) else None
        self.from_contract = code == 3 or bool(re.search(
            r"revert|invalid opcode|invalid jump|evm error|stack underflow|out of gas|vm exception|vm execution error", text, re.I))


def host(url):
    """the name of a node without the rest of its address, which can hold a private key"""
    return urllib.parse.urlparse(url).hostname or "you gave"


# --------------------------------------------------------------------------------------------------
# talking to nodes
# --------------------------------------------------------------------------------------------------
# the private copies run on this machine: never ask for them through a web proxy
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def post(url, method, params, timeout=120):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    headers = {"content-type": "application/json", "user-agent": "oft-arrival-check/1.0"}
    ask = LOCAL.open if url.startswith("http://127.0.0.1:") else urllib.request.urlopen
    with ask(urllib.request.Request(url, data=body, headers=headers), timeout=timeout) as r:
        answer = json.loads(r.read(10_000_000))   # no real answer is that long; an endless one would fill the memory
    if "error" in answer:
        raise NodeError(answer["error"])
    return answer["result"]


def remote(url, method, params):
    """a real network: read-only questions, three tries. Raises NodeError only if the contract itself refused"""
    if method not in READ_ONLY:
        raise AssertionError(f"{method} must never go to a real network")
    for attempt in range(3):
        try:
            return post(url, method, params, timeout=25)
        except NodeError as e:
            if e.from_contract:   # the call itself fails, so asking again won't help
                raise
            problem = e
        except Exception as e:    # network trouble
            problem = e
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    if isinstance(problem, NodeError):
        why = str(problem)[:120]                      # the node's own words
    elif isinstance(problem, urllib.error.HTTPError):
        why = f"HTTP {problem.code}"
    elif isinstance(problem, urllib.error.URLError):
        why = clean(str(problem.reason))[:120]
    else:                                             # other errors can quote the whole address, key and all
        why = type(problem).__name__
    raise NoAnswer(f"the node {host(url)} gives no usable answer ({why}); pass your own with --source-rpc or --eth-rpc")


def view(url, to, data, is_local=False):
    ask = post if is_local else remote
    return ask(url, "eth_call", [{"to": to, "data": "0x" + data}, "latest"])


# --------------------------------------------------------------------------------------------------
# keccak-256 and ABI encoding by hand, so that nothing has to be installed
# --------------------------------------------------------------------------------------------------
_RC = [0x1, 0x8082, 0x800000000000808A, 0x8000000080008000, 0x808B, 0x80000001, 0x8000000080008081, 0x8000000000008009,
       0x8A, 0x88, 0x80008009, 0x8000000A, 0x8000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
       0x8000000000008002, 0x8000000000000080, 0x800A, 0x800000008000000A, 0x8000000080008081, 0x8000000000008080,
       0x80000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_MASK = (1 << 64) - 1


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _MASK if n else x


def keccak(data):
    p = bytearray(data) + b"\x01"
    p += b"\0" * (-len(p) % 136)
    p[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for o in range(0, len(p), 136):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(p[o + 8 * i:o + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & _MASK & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def selector(signature):
    return keccak(signature.encode())[:4].hex()


def word(n):
    return f"{n:064x}"


def addr(a):
    return "0" * 24 + a.lower().replace("0x", "")


def padded(h):
    return h + "0" * (-len(h) % 64)


# --------------------------------------------------------------------------------------------------
# the source chain: what is set today
# --------------------------------------------------------------------------------------------------
OPTION_LENGTHS = {1: (16, 32), 2: (48,), 3: (18, 34)}       # executor: lzReceive, native drop, lzCompose. 4 (ordered) has no fixed length


def option_gas(options):
    """adds up the gas of all lzReceive options in a 'type 3' options string.
    Layout: 0003, then for each option: worker id (1 byte), size (2 bytes), type (1 byte), content.
    Worker 1 is the executor; its type 1 is lzReceive: gas (16 bytes), then an optional value (16 bytes).
    Worker 2 are the verifiers (DVNs); there, the number of the DVN and a type follow the size.
    A layout that LayerZero's UlnOptions, DVNOptions, ExecutorOptions and ExecutorFeeLib refuse gives no answer here.
    Whether a DVN accepts the part that is meant for it is up to that DVN's contract, and isn't looked at."""
    raw = bytes.fromhex(options)
    if not raw:
        return None
    if raw[:2] in (b"\x00\x01", b"\x00\x02"):
        raise NoAnswer("the enforced option uses an old format (type 1 or 2); read the gas by hand and pass --option-gas")
    damaged = NoAnswer("the enforced option is damaged: a part of it has an unknown kind or a wrong length, and LayerZero's public "
                       "contracts refuse that. A send that relies on it should fail. Set it again on the source chain")
    if raw[:2] != b"\x00\x03":
        raise damaged
    i, gas, found = 2, 0, False
    while i < len(raw):
        worker, size = raw[i], int.from_bytes(raw[i + 1:i + 3], "big")
        if worker not in (1, 2) or size < worker or i + 3 + size > len(raw):      # at least 1 byte for the executor, 2 for a DVN
            raise damaged
        kind, content = raw[i + 3], raw[i + 4:i + 3 + size]     # size counts the type byte
        if worker == 2 and kind == 255 or worker == 1 and kind not in (1, 2, 3, 4):       # for a DVN this byte is its number
            raise damaged
        if worker == 1 and len(content) not in OPTION_LENGTHS.get(kind, (len(content),)):
            raise damaged
        if worker == 1 and kind == 1:
            if int.from_bytes(content[16:32], "big"):
                raise NoAnswer("the enforced option also sends native coin with the arrival, which this script doesn't test")
            gas += int.from_bytes(content[:16], "big")
            found = True
        i += 3 + size
    return gas if found else None


def executor_gas(option):
    """What LayerZero's executor passes to EndpointV2.lzReceive for an lzReceive option.
    Not documented by LayerZero as far as we know. Read from 2,048 deliveries on Ethereum in the 30 days to
    December 23, 2026, all but 26 of them plain token transfers: option * 64/63 (a call hands on at most 63/64 of its gas), plus 16,000, plus
    3,000 for each message the endpoint's counter has to move past. One message arriving in order is the
    normal case: 19,000 (1,916 of the 2,048; 52 had another count, 80 fit no round option)."""
    return option * 64 // 63 + 19_000


def least_option(gas):
    """the reverse: the smallest option for which the executor passes at least this much"""
    option = max(0, math.ceil((gas - 19_000) * 63 / 64) - 2)
    while executor_gas(option) < gas:
        option += 1
    return option


def source_route(url, peer, token, eid):
    """is the route open? Returns: the reason why it's closed, or None; the function that asks this node; the send library, or None"""
    def ask(to, data):
        try:
            return view(url, to, data)
        except RuntimeError:
            return None

    # Is this node on the chain we think? The same contract address can exist on several chains with other settings.
    endpoint = ask(peer, selector("endpoint()"))
    there = ask("0x" + endpoint[-40:], selector("eid()")) if endpoint and len(endpoint) == 66 else None
    if there and len(there) == 66 and int(there, 16) != eid:
        raise NoAnswer(f"the source node is on another chain (LayerZero endpoint id {int(there, 16)}, you asked for {eid}); check --source-rpc")

    back = ask(peer, selector("peers(uint32)") + word(ETH_EID))
    if not back or len(back) < 66:
        raise NoAnswer(f"{peer} on the source chain doesn't answer like a LayerZero v2 app; is this node on the right chain?")
    lib = ask("0x" + endpoint[-40:], selector("getSendLibrary(address,uint32)") + addr(peer) + word(ETH_EID)) if endpoint and len(endpoint) == 66 else None
    lib = "0x" + lib[-40:] if lib and len(lib) == 66 else None
    why = None
    if back[-40:].lower() != token[2:]:
        why = f"{peer} on the source chain " + ("has no peer on Ethereum" if int(back, 16) == 0 else
                                                f"sends to 0x{back[-40:]} on Ethereum, not to this contract")
    elif lib and (ask(lib, selector("version()")) or "")[:66] == "0x" + word(2**64 - 1):       # LayerZero's BlockedMessageLib
        why = f"{peer} on the source chain has LayerZero's blocked send library set for Ethereum, so it can't send there"
    return why, ask, lib


def read_source(url, peer, token, eid, notes):
    """the enforced lzReceive gas for transfers to Ethereum, or None if there is none. No answer if the route is closed"""
    closed, ask, lib = source_route(url, peer, token, eid)
    if closed:
        raise NoAnswer(f"CLOSED ROUTE: {closed}. No new transfer reaches this address from there. "
                       "For the numbers on Ethereum all the same, without a verdict, pass --option-gas GAS")

    raw = ask(peer, selector("enforcedOptions(uint32,uint16)") + word(ETH_EID) + word(1))   # 1 = plain send
    if raw is None:
        raise NoAnswer("the source contract has no enforcedOptions(); find out what gas your sends carry and pass --option-gas")
    size = int(raw[66:130], 16) if len(raw) >= 130 else 0
    gas = option_gas(raw[130:130 + 2 * size])

    # Is it LayerZero's own executor? The send library answers with its default when asked about address zero.
    if lib:
        mine = ask(lib, selector("getExecutorConfig(address,uint32)") + addr(peer) + word(ETH_EID))
        default = ask(lib, selector("getExecutorConfig(address,uint32)") + word(0) + word(ETH_EID))
        if mine and default and mine[-40:] != default[-40:]:
            notes.append(f"This route uses its own executor (0x{mine[-40:]}), not LayerZero's default. "
                         "The amount it passes may differ from the one shown here.")
    return gas


# --------------------------------------------------------------------------------------------------
# the local copies of Ethereum
# --------------------------------------------------------------------------------------------------
COPIES = []


def stop(*_):
    """Ctrl-C, a closed terminal or a kill: end the copies and leave at once"""
    for copy in COPIES:
        copy.kill()
    os.write(2, b"\nStopped. No answer.\n")
    os._exit(2)


def start_copy(anvil, eth_rpc, block, rules):
    """starts a private copy of Ethereum at a fixed block with the given rules, returns its local address"""
    with socket.socket() as s:                 # a free port on this machine
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        [anvil, "--fork-url", eth_rpc, "--fork-block-number", str(block), "--hardfork", rules,
         "--host", "127.0.0.1", "--port", str(port), "--accounts", "1", "--no-mining", "--silent",
         "--compute-units-per-second", "1500",           # without this anvil spaces its questions out for minutes
         "--no-cors",                                    # web pages open in your browser get no access to the copy
         "--no-storage-caching"],                        # leave nothing behind in ~/.foundry/cache
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    COPIES.append(process)
    atexit.register(process.kill)              # both copies end with this script
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if process.poll() is not None:
            why = process.stderr.read().decode("utf-8", "replace").strip()
            why = clean(why.replace(eth_rpc, host(eth_rpc)))[-200:]     # cut to length only after cleaning
            raise NoAnswer(f"anvil stopped at the start: {why or 'no reason given'}")
        try:
            post(url, "eth_chainId", [], timeout=5)
            return url
        except Exception:
            time.sleep(0.5)
    raise NoAnswer("anvil didn't start within a minute")


def set_up(url):
    post(url, "anvil_setCode", [CALLER, CALLER_CODE])
    post(url, "anvil_impersonateAccount", [RECEIVE_LIB])
    post(url, "anvil_setBalance", [RECEIVE_LIB, hex(10**20)])


def local_send(url, data, gas, to=ENDPOINT, sender=RECEIVE_LIB):
    """a transaction on the LOCAL copy; returns True if it went through"""
    tx = post(url, "eth_sendTransaction", [{"from": sender, "to": to, "gas": hex(gas), "data": "0x" + data}])
    post(url, "evm_mine", [])
    return post(url, "eth_getTransactionReceipt", [tx])["status"] == "0x1"


def store_message(url, token, eid, peer, receiver, amount):
    """stores one transfer as verified in the local EndpointV2; returns the calldata that delivers it.
    peer is the sender as 64 hex characters, because senders on other kinds of chains fill all 32 bytes"""
    message = addr(receiver) + f"{amount:016x}"                     # the standard OFT message: who, how much
    path = addr(token) + word(eid) + peer
    nonce = int(view(url, ENDPOINT, selector("inboundNonce(address,uint32,bytes32)") + path, True), 16) + 1
    guid = keccak(f"oft-arrival-check {token} {eid} {nonce} {message}".encode()).hex()
    origin = word(eid) + peer + word(nonce)
    stored = local_send(url, selector("verify((uint32,bytes32,uint64),address,bytes32)") + origin + addr(token)
                        + keccak(bytes.fromhex(guid + message)).hex(), 900_000)
    if not stored:
        raise NoAnswer("EndpointV2 didn't take the message: this contract may use another receive library or block this route")
    body = padded(message)
    return (selector("lzReceive((uint32,bytes32,uint64),address,bytes32,bytes,bytes)") + origin + addr(token) + guid
            + word(0xE0) + word(0xE0 + 32 + len(body) // 2) + word(len(message) // 2) + body + word(0))


def try_delivery(url, data, gas):
    """One delivery with this gas limit, without keeping the result. The surrounding call gets 16,000,000 gas on
    purpose: below 16,777,216 the new rules give no separate pool for storage, as in LayerZero's real transactions."""
    call = {"to": CALLER, "data": "0x" + addr(ENDPOINT) + word(gas) + data, "gas": hex(16_000_000)}
    result = post(url, "eth_call", [call, "latest"])
    return int(result[2:66], 16) == 1, "0x" + result[130:]


def reason_text(data):
    """a contract's own words, if it gave any, otherwise the start of its raw answer"""
    if data.startswith("0x08c379a0") and len(data) >= 138:      # Error(string)
        size = int(data[74:138], 16)
        return '"' + bytes.fromhex(data[138:138 + 2 * min(size, 200)]).decode("utf-8", "replace") + '"'
    return data[:74] if len(data) > 2 else "nothing"


def least_gas(url, data):
    """the least gas with which the delivery works, to within 50 gas, or None"""
    low, high = 20_000, 3_000_000
    works, reason = try_delivery(url, data, high)
    if not works:
        return None, reason_text(reason)
    while high - low > 50:
        middle = (low + high) // 2
        if try_delivery(url, data, middle)[0]:
            high = middle
        else:
            low = middle
    return high, None


def votes_token(url, app):
    """(True, token) if the token records votes and answers delegates(address) or delegatee(address), (False, token) if it
    shows no sign of votes, (None, token) if it keeps votes in another way that this script can't delegate"""
    def ask(to, data):
        try:
            return view(url, to, data, True)
        except NodeError as e:
            if e.from_contract:            # it has no such function
                return "0x"
            raise NoAnswer(f"the local copy couldn't read the token ({str(e)[:120]}); try again, or pass your own node with --eth-rpc")

    answer = ask(app, selector("token()"))                     # an adapter names its token here
    token = "0x" + answer[-40:] if len(answer) == 66 else app
    if int(token, 16) == 0:                                    # an adapter for the chain's own coin
        return False, token

    def answers(function):
        return len(ask(token, selector(function) + addr("0x" + "11" * 20) + word(0))) == 66

    # the names tokens use for it; most take delegate(address) as well
    if any(answers(f) for f in ("delegates(address)", "delegatee(address)", "votingDelegates(address)", "getDelegateeByType(address,uint8)")):
        return True, token
    others = ("getVotes(address)", "getCurrentVotes(address)", "getPowerCurrent(address,uint8)")
    return (None if any(answers(f) for f in others) else False), token


def can_delegate(url, token):
    """does delegate(address) go through for a wallet nobody knows? Then test such wallets too, whatever the token calls its votes"""
    call = {"from": "0x" + os.urandom(20).hex(), "to": token, "data": "0x" + selector("delegate(address)") + addr("0x" + os.urandom(20).hex())}
    try:
        post(url, "eth_call", [call, "latest"])
        return True
    except NodeError as e:
        if e.from_contract:
            return False
        raise NoAnswer(f"the local copy couldn't read the token ({str(e)[:120]}); try again, or pass your own node with --eth-rpc")


def check_version(anvil):
    """older versions of anvil don't know the new rules, or know an earlier draft of them"""
    text = subprocess.run([anvil, "--version"], capture_output=True, text=True).stdout
    found = re.search(r"(\d+)\.(\d+)\.\d+", text)
    if not found or (int(found[1]), int(found[2])) < (1, 11):
        raise NoAnswer("this anvil is older than 1.11.0 or doesn't say its version; run foundryup")


# --------------------------------------------------------------------------------------------------
def check(args):
    mine = args.eth_rpc if args.eth_rpc != ETH_RPC else None
    hide(mine, args.source_rpc, args.source, args.token)
    for url in (mine, args.source_rpc):
        if url is not None and not re.match(r"(?i)https?://[^/]", url):
            raise NoAnswer("--eth-rpc and --source-rpc must start with http:// or https://")
    token = args.token.lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", token):
        raise NoAnswer("TOKEN must be an address: 0x and 40 characters from 0-9 and a-f")
    if not 0 < args.amount < 2**64:           # zero would write nothing, and an OFT message has room for 64 bits
        raise NoAnswer("--amount must be a whole number from 1 to 18446744073709551615")
    if not 0 <= args.margin <= 1000:
        raise NoAnswer("--margin must be from 0 to 1000 percent")
    if args.option_gas is not None and not 0 <= args.option_gas < 2**64:
        raise NoAnswer("--option-gas must be a whole number, 0 if nothing is enforced")
    name = args.source.lower()
    if name in CHAINS:
        eid, source_rpc = CHAINS[name]
    elif name.isdigit():
        eid = int(name)
        source_rpc = next((url for e, url in CHAINS.values() if e == eid), None)
        name = next((n for n, (e, _) in CHAINS.items() if e == eid), f"endpoint {eid}")
    else:
        raise NoAnswer(f"I don't know the chain '{name}'. Use --chains for the list, or the endpoint id and --source-rpc")
    source_rpc = args.source_rpc or source_rpc
    out = {"token": token, "source": name, "eid": eid, "amount": args.amount, "notes": []}

    print("Reading your setting, then testing arrivals on two local copies of Ethereum ...", file=sys.stderr, flush=True)
    # 1. the route, read from Ethereum
    chain = int(remote(args.eth_rpc, "eth_chainId", []), 16)
    if chain != ETH_CHAIN_ID:
        raise NoAnswer(f"--eth-rpc is a node of chain {chain}, not of Ethereum")
    try:
        peer = view(args.eth_rpc, token, selector("peers(uint32)") + word(eid))
    except RuntimeError:
        peer = "0x"
    if len(peer) != 66:
        raise NoAnswer("this address has no peers() on Ethereum: there is no contract there, or it isn't a LayerZero v2 app. "
                       "Pass the address on Ethereum. If your token is an ordinary ERC-20, pass the address of its OFT Adapter")
    if int(peer, 16) == 0:
        raise NoAnswer(f"this address has no peer on {name}, so nothing reaches it from there. If your arrivals go to an OFT Adapter "
                       "or another contract, pass that address")
    is_evm = int(peer[2:26], 16) == 0          # an EVM address fills only the last 20 of the 32 bytes

    if not is_evm and eid in [e for e, _ in CHAINS.values()]:
        raise NoAnswer(f"the peer this contract has for {name} isn't an address on that chain ({peer}), so nothing that comes from "
                       "there can match it. Check setPeer on Ethereum")

    # 2. the gas that is set today
    out["route"] = "open"
    if args.option_gas is not None:
        option = args.option_gas
        out["route"], unknown = "not checked", "there is no node for it here" if is_evm else "it has no EVM"
        if is_evm and source_rpc:
            try:
                closed = source_route(source_rpc, "0x" + peer[-40:], token, eid)[0]
                out["route"] = f"closed: {closed}" if closed else "open"
            except NoAnswer as e:
                unknown = clean(str(e))      # it names the node, and a key can be part of that name
        if out["route"] == "not checked":
            out["notes"].append(f"I didn't check on the source chain whether this route is open ({unknown}). If it's closed, the verdict means nothing.")
    elif not is_evm:
        raise NoAnswer(f"{name} isn't an EVM chain; read the enforced option there yourself and pass --option-gas")
    elif not source_rpc:
        raise NoAnswer(f"I have no public node for {name}; pass one with --source-rpc, or the gas with --option-gas")
    else:
        out["source_contract"] = "0x" + peer[-40:]
        option = read_source(source_rpc, "0x" + peer[-40:], token, eid, out["notes"])
    out["option_today"] = option
    out["option_source"] = "chain" if args.option_gas is None else "--option-gas"
    out["passed_today"] = passed = executor_gas(option) if option else None

    # 3. two private copies of the same block
    anvil = args.anvil or shutil.which("anvil") or os.path.expanduser("~/.foundry/bin/anvil")
    if not os.path.exists(anvil):
        raise NoAnswer("I need anvil from Foundry 1.11.0 or newer: https://getfoundry.sh")
    check_version(anvil)
    out["block"] = block = int(remote(args.eth_rpc, "eth_blockNumber", []), 16) - 2
    copies = {"today": start_copy(anvil, args.eth_rpc, block, "osaka"),
              "new": start_copy(anvil, args.eth_rpc, block, "amsterdam")}

    # 4. on both copies: a wallet with a zero balance and one that holds the token, each also with delegated votes
    # New ones in every run: an address that anybody can work out could be sent some of the token on the real chain.
    receiver, delegate = "0x" + os.urandom(20).hex(), "0x" + os.urandom(20).hex()
    needs = {"today": {}, "new": {}}

    def measure(rules):
        url = copies[rules]
        set_up(url)
        lazy = view(url, ENDPOINT, selector("lazyInboundNonce(address,uint32,bytes32)") + addr(token) + word(eid) + peer[2:], True)
        if int(lazy, 16) == 0 and rules == "new":
            out["notes"].append("Nothing has ever arrived on this route. The first arrival pays for one more new slot, "
                                "which is in the numbers for the empty wallet.")
        path = addr(token) + word(eid) + peer[2:]
        verified = int(view(url, ENDPOINT, selector("inboundNonce(address,uint32,bytes32)") + path, True), 16)
        waiting = verified - int(lazy, 16)
        if waiting > 0:
            # Messages that nobody has executed yet make the next one dearer. On the copy the token steps over them.
            stepped = False
            if int(lazy, 16) > 0:
                post(url, "anvil_impersonateAccount", [token])
                post(url, "anvil_setBalance", [token, hex(10**20)])
                stepped = local_send(url, selector("skip(address,uint32,bytes32,uint64)") + path + word(verified + 1), 500_000, ENDPOINT, token)
            if rules == "new":
                out["notes"].append(f"{waiting} earlier message{'s are' if waiting > 1 else ' is'} waiting on this route. " + (
                    "They are left out of the numbers. Until they are executed, every arrival needs a little more gas." if stepped else
                    "They make the test arrival dearer than usual, so SHORT may be wrong. Try again when they have arrived."))
        votes, asset = votes_token(url, token)
        delegating = bool(votes) or (int(asset, 16) != 0 and can_delegate(url, asset))
        if rules == "new":
            out["pays_out_eth"] = int(asset, 16) == 0
        cases = ["empty", "holder"] + (["empty_delegated", "holder_delegated"] if delegating else [])
        if rules == "new":
            out["records_votes"] = votes
        for case in cases:
            before = post(url, "evm_snapshot", [])            # every case starts from the same untouched copy
            if case.startswith("holder"):
                first = store_message(url, token, eid, peer[2:], receiver, args.amount)
                if not local_send(url, first, 3_000_000):
                    raise NoAnswer("the delivery works as a test but not as a transaction on the local copy")
                if int(asset, 16) != 0:       # the message went through; did the wallet get anything?
                    try:
                        got = view(url, asset, selector("balanceOf(address)") + addr(receiver), True)
                    except NodeError:
                        got = "0x"
                    if len(got) != 66 or int(got, 16) == 0:
                        raise NoAnswer("the message goes through but the wallet gets no token, so this isn't a transfer I can test")
            if case.endswith("delegated"):
                post(url, "anvil_impersonateAccount", [receiver])
                post(url, "anvil_setBalance", [receiver, hex(10**20)])
                if not local_send(url, selector("delegate(address)") + addr(delegate), 3_000_000, asset, receiver):
                    raise NoAnswer("this token records votes, but delegating them on the local copy failed, so I can't say FINE or SHORT")
            data = store_message(url, token, eid, peer[2:], receiver, args.amount)
            need, reason = least_gas(url, data)
            if need is None:
                raise NoAnswer(f"the test arrival, a standard OFT transfer, fails with 3,000,000 gas too ({rules}, {case}), so gas isn't the cause. "
                               f"The contract answered {reason}" + (". If it uses its own message format, this script can't test it" if args.amount == 1 else
                               f". You passed --amount {args.amount}: that may be more than the contract holds or a limit allows "
                               "(some cases deliver it twice), so try a smaller one"))
            needs[rules][case] = need
            out[f"{case}_{rules}"] = need
            if passed:
                out.setdefault(f"works_{rules}", {})[case] = try_delivery(url, data, passed)[0]
            if rules == "new":
                option = math.ceil(least_option(need) * (100 + args.margin) / 100 / 5000) * 5000
                out.setdefault("options", {})[case] = option
                out.setdefault("options_work", {})[case] = try_delivery(url, data, executor_gas(option))[0]
            post(url, "evm_revert", [before])
        # no vote function that we know, but delegating made an arrival dearer: it does record votes
        if rules == "new" and delegating and not votes and any(
                needs[rules][c + "_delegated"] > needs[rules][c] + 5_000 for c in ("empty", "holder")):
            out["records_votes"] = True

    with concurrent.futures.ThreadPoolExecutor(2) as pool:           # both copies at the same time
        list(pool.map(measure, copies))
    worst = max(needs["new"], key=needs["new"].get)               # the most expensive arrival decides
    if passed:
        out["spare_gas"] = passed - needs["new"][worst]
    out["least_option"] = least_option(needs["new"][worst])
    out["suggested_option"] = out["options"][worst]
    out["suggested_works"] = out["options_work"][worst]
    out["least_option_without_votes"] = least_option(max(needs["new"]["empty"], needs["new"]["holder"]))
    if passed is None or out["route"].startswith("closed"):
        out["verdict"] = None
    elif all(out["works_new"].values()):
        out["verdict"] = "FINE" if out["records_votes"] is not None else "VOTES NOT TESTED"
    elif out["works_new"]["empty"] and out["works_new"]["holder"]:
        out["verdict"] = "SHORT FOR DELEGATED VOTES"
    else:
        out["verdict"] = "SHORT"
    return out


CLOSE = 25_000      # in our repeat runs one token's need rose by about 21,000 gas


def show(o):
    n = lambda x: "unknown" if x is None else f"{x:,}"
    where = o["source"] if o["source"].startswith("endpoint ") else f"{o['source']} ({o['eid']})"
    print(f"\nToken {o['token']}, arriving on Ethereum from {where}, block {o['block']:,}\n")
    if o.get("source_contract"): print(f"  Setting read from {o['source_contract']} on {o['source']}")
    typed = o["option_source"] != "chain"       # then nobody has read what is set, so the output must not say so
    print(f"  {'Option you passed' if typed else 'Enforced option today':<28}{n(o['option_today']) if o['option_today'] else 'none':>9}")
    print(f"  Gas passed on arrival       {n(o['passed_today']) if o['passed_today'] else 'not set':>9}\n")
    print("  Least gas that works              today     after upgrade")
    eth = o["pays_out_eth"]
    rows = (("empty", "no ETH and never sent a tx" if eth else "wallet with zero balance"), ("holder", "has ETH or has sent a tx" if eth else "wallet that holds it"),
            ("empty_delegated", "zero balance, votes delegated"), ("holder_delegated", "holds it, votes delegated"))
    for case, label in rows:
        if f"{case}_new" in o and not (case.endswith("delegated") and o["records_votes"] is False):
            print(f"    {label:<30}{n(o[case + '_today']):>8} {n(o[case + '_new']):>9}")
    print()
    if o["route"].startswith("closed"):
        print("  CLOSED ROUTE, so no verdict: " + o["route"][8:] + ".")
        print("         No new transfer reaches this contract from there. The numbers are for the day you open the route.")
    elif o["verdict"] is None:
        print("  NO ENFORCED GAS: every sender chooses the gas, so I can't say whether arrivals are short.")
    elif o["verdict"] == "FINE":
        print("  FINE: every arrival above still works under the new rules.")
        print(f"        Tested with {'the smallest amount' if o['amount'] == 1 else '--amount ' + str(o['amount'])}. If your token writes a fee, reward or limit only above some")
        print("        amount, run it again with a larger --amount before you rely on this. It counts in shared decimals:")
        print("        with the usual 6, one token is 1000000 (sharedDecimals() on your OFT tells you).")
        print("        " + ("This token records votes; wallets that delegated them were tested too." if o["records_votes"]
                            else "The script found no sign that this token records votes."))
        if o["spare_gas"] < CLOSE:
            print(f"        BUT IT'S CLOSE: only {o['spare_gas']:,} gas to spare. The need moves from day to day, so " + (
                  "raise the option anyway." if o["suggested_option"] > (o["option_today"] or 0) else
                  "consider a larger reserve\n        than the one below: run it again with --margin 30."))
    elif o["verdict"] == "VOTES NOT TESTED":
        print("  VOTES NOT TESTED: the arrivals above still work under the new rules. But this token records votes in a way")
        print("         this script can't test. Wallets that delegated them may need far more, so I can't say FINE.")
    elif o["verdict"] == "SHORT FOR DELEGATED VOTES":
        print("  SHORT FOR DELEGATED VOTES: ordinary arrivals still work under the new rules. An arrival at a wallet")
        print("         that delegated its votes can run out of gas and wait until somebody executes it again.")
    elif o["works_new"]["empty"]:
        print("  SHORT: an arrival at a wallet that already holds some of it runs out of gas under the new rules")
        print("         and waits until somebody executes it again. To a wallet with a zero balance it still works.")
    else:
        holder = "still works" if o["works_new"]["holder"] else "fails as well"
        print(f"  SHORT: an arrival at {'an address with no ETH that never sent a transaction' if eth else 'a wallet with a zero balance'} runs out of gas under the new rules")
        print(f"         and waits until somebody executes it again. To {'a plain wallet that has ETH or has sent one' if eth else 'a holder'} it {holder}.")
    if o["records_votes"] is None and o["verdict"] != "VOTES NOT TESTED":
        print("  VOTES NOT TESTED: this token records votes in a way this script can't test. Wallets that delegated them")
        print("         may need far more than the numbers here.")
    if o["passed_today"] and not all(o["works_today"].values()):
        print("         It is already too little under today's rules.")
    print(f"\n  Smallest option that works  {n(o['least_option']):>9}   (for the arrivals above, at this block, without any reserve)")
    print(f"  With a reserve              {n(o['suggested_option']):>9}   ({'tried on the local copy: arrives' if o['suggested_works'] else 'tried: FAILS'})")
    if o["records_votes"] is None:
        print("  Delegated votes were NOT tested: don't lower a higher setting to this value.")
    if (o["option_today"] or 0) > o["suggested_option"] and o["verdict"] == "FINE":
        print("  Yours is already higher than that: keep it." if not typed else
              "  The option you passed is higher than that. If it's what your source chain has set, keep it.")
    if o["records_votes"]:
        print(f"  Without delegated votes     {n(o['least_option_without_votes']):>9}   (smallest option if you leave those wallets out)")
    if eth:
        print("\n  Note: this contract pays out ETH. The higher number is for an address that, on Ethereum, holds no ETH, has never sent a")
        print("  transaction and has no code, even if it holds tokens or is busy on other chains. The lower one is for a plain wallet")
        print("  that has ETH or has sent a transaction. A smart wallet, a Safe for example, runs code when ETH arrives and needs more")
        print("  than that; this script doesn't measure it.")
    for note in o["notes"]:
        print("\n  Note: " + note)
    print("\n  Not seen: extra gas added by senders, compose messages, and a later change by LayerZero.")
    if o["verdict"] in ("SHORT", "SHORT FOR DELEGATED VOTES"):
        print("\n  How to change it: 'Set it' on https://pypi.org/project/oft-arrival-check/ . If it's your token and you'd rather have")
        print("  the change prepared for you to check and sign, Weio, who made this script, does that as a paid service: sales@weio.ai")


def main():
    p = argparse.ArgumentParser(description="Does a LayerZero v2 token still arrive on Ethereum after the Glamsterdam upgrade?",
                                epilog="The text at the top of oft_arrival_check.py says what it does and what it cannot see.")
    p.add_argument("token", nargs="?", help="OFT or OFT Adapter on Ethereum")
    p.add_argument("source", nargs="?", help="source chain: a name or a LayerZero endpoint id")
    p.add_argument("--chains", action="store_true", help="list the chains that work by name")
    p.add_argument("--source-rpc", help="a node of the source chain")
    p.add_argument("--eth-rpc", default=ETH_RPC, help="a node of Ethereum (default: a public one)")
    p.add_argument("--option-gas", type=int, help="the lzReceive gas set today, if the script can't read it (0 if nothing is enforced)")
    p.add_argument("--amount", type=int, default=1, help="amount in the token's shared decimals; with the usual 6, one token is 1000000 (default 1, the smallest)")
    p.add_argument("--margin", type=int, default=15, help="reserve in percent for the suggested option (default 15)")
    p.add_argument("--anvil", help="path to anvil, if it isn't on your PATH")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    refuse = p.error
    p.error = lambda text: (hide(*sys.argv[1:]), refuse(clean(text)))     # it repeats what you typed, key and all
    args = p.parse_args()
    if args.chains:
        print("\n".join(f"{n:<12}{e}" for n, (e, _) in CHAINS.items()))
        return 0
    if not args.token or not args.source:
        p.error("TOKEN and SOURCE are needed")
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT"):
        number = getattr(signal, name, None)                   # Windows has no SIGHUP
        if number is not None and signal.getsignal(number) != signal.SIG_IGN:      # leave nohup alone
            signal.signal(number, stop)
    result, why = None, None
    try:
        result = check(args)
    except Exception as e:      # whatever went wrong, it must never look like SHORT (1) or FINE (0)
        why = clean(str(e) if isinstance(e, (NoAnswer, RuntimeError, OSError)) else f"unexpected {type(e).__name__}: {str(e)}")[:600]
    if sys.stdout is None:      # started with the output closed
        return 2
    try:
        if why is None:
            print(json.dumps(result)) if args.json else show(result)
        else:
            print(json.dumps({"verdict": None, "error": why}) if args.json else f"No answer: {why}", file=sys.stdout if args.json else sys.stderr)
        sys.stdout.flush()
    except OSError:             # whoever was reading the output has gone; that isn't SHORT either
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 2
    return 2 if why is not None else {None: 2, "VOTES NOT TESTED": 2, "FINE": 0}.get(result["verdict"], 1)


if __name__ == "__main__":
    sys.exit(main())
