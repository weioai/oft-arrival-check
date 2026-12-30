# SPDX-License-Identifier: MIT
"""The whole check, from the command line to the exit code, against a made-up token on a local copy of Ethereum.

    python3 test/test_whole_check.py -v

It needs anvil (Foundry 1.11.0 or newer) and a node of Ethereum mainnet, from which the copy reads its state. That is the
public node named in the program, or your own in the environment variable ETH_RPC_URL. Nothing is ever sent to a real network.

  1. anvil starts a copy of Ethereum on this computer, and the made-up token below is deployed there
  2. a made-up node on 127.0.0.1 plays the source chain and says which option is enforced
  3. the program runs as you would run it, with --eth-rpc pointing at the copy. It starts its own two copies of that copy
     and delivers through LayerZero's real EndpointV2 contract, whose code and settings come from mainnet

Without anvil, or if the Ethereum node fails or is too slow, the tests are skipped with a line that starts with NOT CHECKED.
That is no result, good or bad.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_helpers import BASE, DELIVER, SELECTORS, SOURCE_OFT, VERIFY, Node, Refused, address, number, oft, option, source_chain  # noqa: E402

PROGRAM = oft.__file__
# The program looks for a free port for each copy, and another program can take it before anvil does. That is rare. The program
# then gives no answer (exit code 2), and these tests try again.
PORT_TAKEN = "Address already in use"
ETH_RPC = os.environ.get("ETH_RPC_URL") or oft.ETH_RPC

# --------------------------------------------------------------------------------------------------
# the made-up token, written for the EVM by hand, so that no compiler is needed
# --------------------------------------------------------------------------------------------------
# Storage: slot <endpoint id> holds the peer on that chain, slot <address> holds that wallet's balance.
# Balances are kept in shared decimals. No votes, no fees, no supply: an arrival writes one slot, the receiver's balance.
CONSTRUCTOR = f"""
    {address(SOURCE_OFT)} {BASE} SSTORE             # setPeer
    @end @token SWAP1 SUB                           # size of the code after "token"
    DUP1 @token 0 CODECOPY 0 RETURN
"""
TOKEN_CODE = """
    0 CALLDATALOAD 224 SHR                          # the selector: which function is called?
    DUP1 peers(uint32) EQ @read JUMPI
    DUP1 balanceOf(address) EQ @read JUMPI
    DUP1 allowInitializePath((uint32,bytes32,uint64)) EQ @allow JUMPI
    DUP1 lzReceive((uint32,bytes32,uint64),bytes32,bytes,address,bytes) EQ @receive JUMPI
  refuse:
    0 0 REVERT

  read:                                             # peers and balanceOf: the argument is the number of the slot
    4 CALLDATALOAD SLOAD
  answer:
    0 MSTORE 32 0 RETURN

  allow:                                            # yes, if the sender is the peer
    4 CALLDATALOAD SLOAD 36 CALLDATALOAD EQ @answer JUMP

  receive:
    CALLER ENDPOINT EQ ISZERO @refuse JUMPI         # only LayerZero's endpoint may deliver
    4 CALLDATALOAD SLOAD 36 CALLDATALOAD EQ ISZERO @refuse JUMPI      # and only from the peer
    132 CALLDATALOAD 36 ADD                         # where the message is: receiver (32 bytes), amount (8 bytes)
    DUP1 32 ADD CALLDATALOAD 192 SHR                # stack, top last: message, amount
    SWAP1 CALLDATALOAD                              # amount, receiver
    DUP1 SLOAD                                      # amount, receiver, balance
    SWAP1 SWAP2 ADD SWAP1                           # balance + amount, receiver
    SSTORE STOP
"""
INSTRUCTIONS = {
    "STOP": 0x00, "ADD": 0x01, "SUB": 0x03, "EQ": 0x14, "ISZERO": 0x15, "SHR": 0x1C, "CALLER": 0x33, "CALLDATALOAD": 0x35,
    "CODECOPY": 0x39, "MSTORE": 0x52, "SLOAD": 0x54, "SSTORE": 0x55, "JUMP": 0x56, "JUMPI": 0x57, "DUP1": 0x80, "SWAP1": 0x90,
    "SWAP2": 0x91, "RETURN": 0xF3, "REVERT": 0xFD}


def assemble(source, places=None):
    """turns the text above into bytes. A word is an instruction, 'name:' for a place to jump to, '@name' to push that place,
    or a value to push: a number, a function's selector or ENDPOINT"""
    code, places, open_ends = bytearray(), dict(places or {}), []
    for item in re.sub("#.*", "", source).split():
        if item in INSTRUCTIONS:
            code.append(INSTRUCTIONS[item])
        elif item.endswith(":"):
            places[item[:-1]] = len(code)
            code.append(0x5B)                                               # JUMPDEST
        elif item.startswith("@"):
            open_ends.append((len(code) + 1, item[1:]))
            code += b"\x61\0\0"                                             # PUSH2, filled in below
        else:
            value = SELECTORS.get(item) or (oft.ENDPOINT[2:] if item == "ENDPOINT" else item if len(item) == 64 else f"{int(item):02x}")
            value = bytes.fromhex(value.rjust(len(value) + len(value) % 2, "0"))
            code += bytes([0x5F + len(value)]) + value                      # PUSH1 to PUSH32
    for at, name in open_ends:
        code[at:at + 2] = places[name].to_bytes(2, "big")
    return bytes(code)


def token_for_deployment():
    code = assemble(TOKEN_CODE)
    size = len(assemble(CONSTRUCTOR, {"token": 0, "end": 0}))
    return assemble(CONSTRUCTOR, {"token": size, "end": size + len(code)}) + code


# --------------------------------------------------------------------------------------------------
# the Ethereum node that the copy reads from
# --------------------------------------------------------------------------------------------------
UNANSWERED = []         # questions that the Ethereum node left unanswered after four tries
SLOW = []               # how many seconds each slow answer took, further tries included
TOO_OLD = []            # questions about Ethereum as it was before the test's own copy began. Only a fault can lead to those
FIRST_BLOCK = 0         # where that copy begins
NOT_CHECKED = []        # why the tests were given up


def ethereum(method, params):
    """passes the copy's questions on to the Ethereum node, four tries each, and remembers what went wrong there. So trouble
    with that node can't be taken for a fault of the program, nor the other way round"""
    if not method.startswith("eth_"):   # anvil also asks whether it copies another anvil
        raise Refused(-32601, "method not found")
    block = params[-1] if params and method in ("eth_getBalance", "eth_getCode", "eth_getStorageAt", "eth_getTransactionCount") else None
    if FIRST_BLOCK and str(block).startswith("0x") and int(block, 16) < FIRST_BLOCK:
        TOO_OLD.append(f"{method} at block {int(block, 16)}")
        raise Refused(-32000, "older than the test's own copy")
    began = time.monotonic()
    for pause in (2, 5, 10, 0):
        try:
            answer = oft.post(ETH_RPC, method, params, timeout=25)
            if time.monotonic() - began > 3:
                SLOW.append(time.monotonic() - began)
            return answer
        except oft.NodeError as e:
            problem = str(e)
            if re.search("(?i)unsupported method|method.* not ", problem):       # not every node knows every question;
                raise Refused(-32601, problem)                                  # anvil then asks in another way
        except Exception as e:          # its text can hold the whole address, so give only its kind
            problem = f"{type(e).__name__} {getattr(e, 'code', '')}".strip()
        time.sleep(pause)
    UNANSWERED.append(f"{method}: {problem}")
    raise Refused(-32000, "the Ethereum node gives no answer")


def give_up(why):
    NOT_CHECKED.append(why)
    raise unittest.SkipTest(f"NOT CHECKED: {why}. This is no result, good or bad")


def skip_if_the_node_failed():
    if UNANSWERED:
        give_up(f"the Ethereum node left {len(UNANSWERED)} question(s) unanswered after four tries ({UNANSWERED[0]})")


def skip_if_the_node_was_slow():
    """call this only if something got no answer in time. A slow node alone is no reason to give up"""
    if SLOW:
        give_up(f"the Ethereum node was too slow, {len(SLOW)} answer(s) took {min(SLOW):.0f} to {max(SLOW):.0f} seconds")


def ask(url, method, params):
    """a question to the copy. If the Ethereum node behind it failed, only that counts, not the answer"""
    try:
        return oft.post(url, method, params)
    except Exception as e:
        if not getattr(e, "from_contract", False):
            skip_if_the_node_was_slow()
        raise
    finally:
        skip_if_the_node_failed()


# --------------------------------------------------------------------------------------------------
class WholeCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FIRST_BLOCK
        oft.hide(ETH_RPC)
        cls.anvil = shutil.which("anvil") or os.path.expanduser("~/.foundry/bin/anvil")
        if not os.path.exists(cls.anvil):
            give_up("anvil isn't installed. Get Foundry 1.11.0 or newer from https://getfoundry.sh")
        try:
            oft.check_version(cls.anvil)
        except oft.NoAnswer as e:
            give_up(str(e))

        # 1. a copy of Ethereum on this computer, a few blocks behind, so that every server of a public node knows the block
        node = Node(ethereum)
        cls.addClassCleanup(node.close)
        if ask(node.url, "eth_chainId", []) != "0x1":
            raise RuntimeError("ETH_RPC_URL is a node of another network. These tests need one of Ethereum mainnet")
        FIRST_BLOCK = int(ask(node.url, "eth_blockNumber", []), 16) - 5
        cls.copy = cls.start_copy(node.url)
        cls.addClassCleanup(oft.COPIES[-1].wait)
        cls.addClassCleanup(oft.COPIES[-1].kill)

        # 2. the made-up token
        sender = "0x" + os.urandom(20).hex()
        ask(cls.copy, "anvil_setBalance", [sender, hex(10**20)])
        ask(cls.copy, "anvil_impersonateAccount", [sender])
        sent = ask(cls.copy, "eth_sendTransaction", [{"from": sender, "gas": hex(1_000_000), "data": "0x" + token_for_deployment().hex()}])
        ask(cls.copy, "anvil_mine", ["0x4"])                        # the program looks two blocks back
        receipt = ask(cls.copy, "eth_getTransactionReceipt", [sent])
        if receipt["status"] != "0x1":
            raise RuntimeError("the made-up token wasn't deployed")
        cls.token = receipt["contractAddress"]

    @classmethod
    def start_copy(cls, node_url):
        for _ in range(3):
            try:
                return oft.start_copy(cls.anvil, node_url, FIRST_BLOCK, "osaka")
            except oft.NoAnswer as e:
                skip_if_the_node_failed()
                skip_if_the_node_was_slow()
                if PORT_TAKEN not in str(e):
                    raise
        raise RuntimeError("three times in a row, another program took the free port that was meant for anvil")

    def setUp(self):
        if NOT_CHECKED:                                             # in an earlier test: don't try again
            give_up(NOT_CHECKED[0])

    def check(self, gas, *words, peer=None):
        """runs the program with this enforced gas on the source chain. Returns the exit code, the output and the error output"""
        source = Node(source_chain(self.token, "0003" + option(gas), peer))
        self.addCleanup(source.close)
        for _ in range(3):
            code, out, err = self.run_program(
                [sys.executable, "-I", "-B", PROGRAM, self.token, "base", "--eth-rpc", self.copy, "--source-rpc", source.url,
                 "--anvil", self.anvil, *words])
            if PORT_TAKEN not in out + err:
                break
        self.assertEqual(TOO_OLD[:1], [], "the program asked for Ethereum as it was before the test's own copy began")
        skip_if_the_node_failed()
        if code == 2 and not re.search('CLOSED ROUTE|"route": "closed', out + err):         # it gave no answer
            skip_if_the_node_was_slow()
        return code, out, err

    def run_program(self, command):
        program = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            out, err = program.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            program.terminate()                                     # it ends its own copies then, with exit code 2
            out, err = program.communicate()
            err += "\nstopped by the test after five minutes"
        finally:
            program.terminate()                                     # if somebody stopped the test itself
        return program.returncode, out, err

    def check_json(self, expected_code, gas, *words, peer=None):
        """the same with --json. Returns the result"""
        code, out, err = self.check(gas, "--json", *words, peer=peer)
        self.assertEqual(code, expected_code, out + err)
        result = json.loads(out)
        self.assertNotIn("error", result)
        return result

    def test_generous_option_is_fine(self):
        code, out, err = self.check(400_000)
        self.assertEqual(code, 0, out + err)
        self.assertIn("  FINE: every arrival above still works under the new rules.", out)
        self.assertIn("The script found no sign that this token records votes.", out)

    def test_tight_option_is_short_and_the_suggested_one_is_fine(self):
        result = self.check_json(1, 80_000)
        self.assertEqual(result["verdict"], "SHORT")
        self.assertEqual(result["works_today"], {"empty": True, "holder": True})
        self.assertFalse(result["works_new"]["empty"])
        self.assertEqual(self.check_json(0, result["suggested_option"])["verdict"], "FINE")

    def test_numbers_match_the_price_of_a_storage_slot(self):
        # The first arrival on this route, at a wallet with a zero balance, needs two new slots: the balance and LayerZero's
        # message counter. The next one, at the same wallet, writes to the same two. So the numbers must lie two times the
        # difference in the README's table apart, up to 1/63 more (a call hands on at most 63/64 of its gas), give or take the
        # 50 gas of each search
        result = self.check_json(1, 80_000)
        self.assertIn("Nothing has ever arrived on this route", " ".join(result["notes"]))
        for rules, new_slot, used_slot in (("today", 22_100, 5_000), ("new", 110_020, 12_100)):
            apart, expected = result[f"empty_{rules}"] - result[f"holder_{rules}"], 2 * (new_slot - used_slot)
            self.assertTrue(expected - 50 <= apart <= expected * 64 / 63 + 50, f"{rules}: {apart} apart, expected {expected}")

    def test_least_gas_holds_without_the_programs_own_helper(self):
        # The program calls LayerZero's endpoint through a small helper contract. Here a wallet delivers the same message
        # directly, under today's rules: with the least gas that the program found it works, with 51 less it doesn't
        least = self.check_json(0, 400_000)["empty_today"]

        before = ask(self.copy, "evm_snapshot", [])
        self.addCleanup(oft.post, self.copy, "evm_revert", [before])
        origin = number(BASE) + address(SOURCE_OFT) + number(1)                    # chain, sender, first message
        guid, message = os.urandom(32).hex(), os.urandom(20).hex().rjust(64, "0") + f"{1:016x}"     # receiver, amount
        stored = SELECTORS[VERIFY] + origin + address(self.token) + (
            oft.keccak(bytes.fromhex(guid + message)).hex())
        ask(self.copy, "anvil_setBalance", [oft.RECEIVE_LIB, hex(10**20)])
        ask(self.copy, "anvil_impersonateAccount", [oft.RECEIVE_LIB])
        ask(self.copy, "eth_sendTransaction", [{"from": oft.RECEIVE_LIB, "to": oft.ENDPOINT, "gas": hex(900_000), "data": "0x" + stored}])
        ask(self.copy, "evm_mine", [])

        delivery = SELECTORS[DELIVER] + origin + address(self.token) + guid + (
            number(7 * 32) + number(10 * 32)                                       # where the message and the empty extra data start
            + number(40) + message.ljust(128, "0") + number(0))
        before_the_call = 21_000 + sum(16 if byte else 4 for byte in bytes.fromhex(delivery))      # what any transaction pays first

        def deliver(gas):
            return ask(self.copy, "eth_call", [{"to": oft.ENDPOINT, "gas": hex(before_the_call + gas), "data": "0x" + delivery}, "latest"])
        self.assertEqual(deliver(least), "0x")
        with self.assertRaises(oft.NodeError):
            deliver(least - 51)

    def test_closed_route_gives_no_verdict(self):
        code, out, err = self.check(400_000, peer="0x00")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("No answer: CLOSED ROUTE: ", err)

    def test_closed_route_with_a_given_option_gives_numbers_but_no_verdict(self):
        result = self.check_json(2, 400_000, "--option-gas", "400000", peer="0x00")
        self.assertIsNone(result["verdict"])
        self.assertTrue(result["route"].startswith("closed: "))
        self.assertTrue(result["works_new"]["empty"])


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)       # end like Ctrl-C, so that no copy is left running
    unittest.main()
