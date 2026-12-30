# SPDX-License-Identifier: MIT
"""What both test files share: made-up contracts and small made-up nodes on 127.0.0.1. There are no tests in here; the name starts
with test_ only because Python's packaging then takes the file along with the tests."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "src"))
import oft_arrival_check as oft  # noqa: E402

ETHEREUM, BASE, ARBITRUM, SOLANA = 30101, 30184, 30110, 30168       # LayerZero endpoint ids

TOKEN = "0x" + "a1" * 20                # on Ethereum
SOURCE_OFT = "0x" + "b2" * 20           # on the source chain, like the next three
SOURCE_ENDPOINT = "0x" + "c3" * 20
SEND_LIBRARY = "0x" + "d4" * 20
EXECUTOR = "0x" + "e5" * 20

# The first four bytes that stand for each function, as public selector lists and Foundry's "cast sig" give them.
# The made-up nodes use this table, not the program's own calculation.
SELECTORS = {
    "transfer(address,uint256)": "a9059cbb",
    "balanceOf(address)": "70a08231",
    "token()": "fc0c546a",
    "version()": "54fd4d50",
    "endpoint()": "5e280f11",
    "eid()": "416ecebf",
    "peers(uint32)": "bb0b6a53",
    "enforcedOptions(uint32,uint16)": "5535d461",
    "getSendLibrary(address,uint32)": "b96a277f",
    "getExecutorConfig(address,uint32)": "188183f4",
    "allowInitializePath((uint32,bytes32,uint64))": "ff7bd03d",
    "verify((uint32,bytes32,uint64),address,bytes32)": "a825d747",
    "lzReceive((uint32,bytes32,uint64),address,bytes32,bytes,bytes)": "0c0c389e",
    "lzReceive((uint32,bytes32,uint64),bytes32,bytes,address,bytes)": "13137d65",
    "inboundNonce(address,uint32,bytes32)": "a0dd43fc",
    "lazyInboundNonce(address,uint32,bytes32)": "5b17bb70",
    "skip(address,uint32,bytes32,uint64)": "d70b8902",
    "delegate(address)": "5c19a95c",
    "delegates(address)": "587cde1e",
    "delegatee(address)": "37231224",
    "votingDelegates(address)": "1e0fa234",
    "getDelegateeByType(address,uint8)": "6f50458d",
    "getVotes(address)": "9ab24eb0",
    "getCurrentVotes(address)": "b4b5ea57",
    "getPowerCurrent(address,uint8)": "b2f4201d",
}
VERIFY = "verify((uint32,bytes32,uint64),address,bytes32)"                              # stores a message on Ethereum
DELIVER = "lzReceive((uint32,bytes32,uint64),address,bytes32,bytes,bytes)"              # delivers it


def number(n):
    return f"{int(n):064x}"


def address(a):
    return a[2:].rjust(64, "0")


def option(gas, worker=1, kind=1, value=None):
    """one entry of an options string: worker, size, kind, gas (16 bytes) and, if given, native coin (16 bytes)"""
    content = f"{gas:032x}" + ("" if value is None else f"{value:032x}")
    return f"{worker:02x}{len(content) // 2 + 1:04x}{kind:02x}{content}"


class Refused(Exception):
    """a made-up node answers with this error: code, text"""


REVERT = Refused(3, "execution reverted")


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """without Python's usual look-up of this computer's name, which asks a name server and can take seconds"""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Node:
    """a made-up node. answer(method, params) returns the result or raises Refused"""

    def __init__(self, answer):
        self.asked = asked = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                question = json.loads(self.rfile.read(int(self.headers["content-length"])))
                asked.append(question["method"])
                try:
                    reply = {"result": answer(question["method"], question.get("params", []))}
                except Refused as e:
                    reply = {"error": {"code": e.args[0], "message": e.args[1]}}
                body = json.dumps({"jsonrpc": "2.0", "id": question["id"], **reply}).encode()
                try:
                    self.send_response(200)
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except ConnectionError:                     # whoever asked was stopped and has gone
                    pass

            def log_message(self, *_):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)                      # port 0: the system picks a free one
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def source_chain(token=TOKEN, enforced="0003" + option(80_000), peer=None, eid=BASE, library_version=(3, 0, 2), executor=EXECUTOR):
    """a made-up source chain that knows exactly the questions below. token is the contract on Ethereum, enforced the
    option in hex (None: the contract has no such function), peer the contract that SOURCE_OFT sends to"""
    to_ethereum = address(SOURCE_OFT) + number(ETHEREUM)
    answers = {
        (SOURCE_OFT, "endpoint()", ""): address(SOURCE_ENDPOINT),
        (SOURCE_ENDPOINT, "eid()", ""): number(eid),
        (SOURCE_OFT, "peers(uint32)", number(ETHEREUM)): address(peer or token),
        (SOURCE_ENDPOINT, "getSendLibrary(address,uint32)", to_ethereum): address(SEND_LIBRARY),
        (SEND_LIBRARY, "version()", ""): "".join(number(n) for n in library_version),
        (SEND_LIBRARY, "getExecutorConfig(address,uint32)", to_ethereum): number(10_000) + address(executor),
        (SEND_LIBRARY, "getExecutorConfig(address,uint32)", number(0) + number(ETHEREUM)): number(10_000) + address(EXECUTOR),
    }
    if enforced is not None:            # 1 = a plain send
        answers[SOURCE_OFT, "enforcedOptions(uint32,uint16)", number(ETHEREUM) + number(1)] = (
            number(32) + number(len(enforced) // 2) + enforced + "0" * (-len(enforced) % 64))
    answers = {(to, SELECTORS[function] + rest): result for (to, function, rest), result in answers.items()}

    def answer(method, params):
        if method != "eth_call":
            raise Refused(-32601, "method not found")
        question = params[0]["to"], params[0]["data"][2:]
        if question not in answers:
            raise REVERT
        return "0x" + answers[question]
    return answer


def ethereum(chain=1, eid=BASE, peer=address(SOURCE_OFT)):
    """a made-up Ethereum node at block 1,000,000. All it knows is TOKEN's peer on one other chain (64 hex characters)"""
    def answer(method, params):
        if method == "eth_chainId":
            return hex(chain)
        if method == "eth_blockNumber":
            return hex(1_000_000)
        if (params[0]["to"], params[0]["data"][2:]) == (TOKEN, SELECTORS["peers(uint32)"] + number(eid)):
            return "0x" + peer
        raise REVERT
    return answer


def calls(params, function):
    """is this a question to this function, or a transaction that calls it?"""
    return params[0]["data"][2:10] == SELECTORS[function]


def local_copy(needs, votes="none", instead=None, sent=None):
    """stands in for anvil: a copy of Ethereum on which a delivery works from the amount of gas in needs.
    votes: "none", "delegates" (the token answers delegates(address)) or "unknown" (it has votes, but no way to delegate).
    instead(method, params) can give another answer than the usual one, or None. sent collects the transactions"""
    now = {"holds": False, "delegated": False}
    saved = []

    def answer(method, params):
        if method == "eth_sendTransaction" and sent is not None:
            sent.append(params[0])
        other = instead(method, params) if instead else None
        if other is not None:
            return other
        if method == "eth_call":
            to, data = params[0]["to"], params[0]["data"][2:]
            if to == oft.CALLER:                            # a test delivery: which contract, how much gas, what
                case = ("holder" if now["holds"] else "empty") + ("_delegated" if now["delegated"] else "")
                return "0x" + number(int(data[64:128], 16) >= needs[case]) + number(0)
            if to == oft.ENDPOINT:                          # both message counters: nothing is waiting
                return "0x" + number(1)
            if calls(params, "balanceOf(address)"):
                return "0x" + number(now["holds"])
            if votes == "delegates" and (calls(params, "delegates(address)") or calls(params, "delegate(address)")):
                return "0x" + number(0)
            if votes == "unknown" and calls(params, "getVotes(address)"):
                return "0x" + number(0)
            raise REVERT
        if method == "eth_sendTransaction":
            now["holds"] |= calls(params, DELIVER)
            now["delegated"] |= calls(params, "delegate(address)")
            return "0x01"
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1"}
        if method == "evm_snapshot":
            saved.append(dict(now))
            return hex(len(saved))
        if method == "evm_revert":
            now.update(saved[int(params[0], 16) - 1])
        return True
    return answer
