# SPDX-License-Identifier: MIT
"""Tests that need no network and no anvil. They take about 20 seconds.

    python3 test/test_offline.py -v

Every token, wallet, node and key in here is made up. The nodes are small web servers on 127.0.0.1 (see test_helpers.py).
"""
import contextlib
import io
import json
import os
import random
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_helpers import (ARBITRUM, BASE, DELIVER, SELECTORS, SOLANA, SOURCE_OFT, TOKEN, VERIFY, Node, Refused, REVERT, address,  # noqa: E402
                     calls, ethereum, local_copy, number, oft, option, source_chain)


class TestWithNodes(unittest.TestCase):
    def setUp(self):
        oft.HIDE.clear()                                    # what an earlier test hid must not help this one
        sleep, ask = oft.time.sleep, urllib.request.urlopen
        self.outside = []

        def only_this_computer(request, *rest, **more):
            if not request.full_url.startswith("http://127.0.0.1:"):
                self.outside.append(request.full_url)
                raise OSError("no network in these tests")
            return ask(request, *rest, **more)
        for module, name, instead in ((oft.time, "sleep", lambda seconds: sleep(min(seconds, 0.05))),      # shorter waits
                                      (urllib.request, "urlopen", only_this_computer)):
            patch = mock.patch.object(module, name, instead)
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.assertEqual(self.outside, [], "the program asked a node outside this computer")

    def node(self, answer):
        node = Node(answer)
        self.addCleanup(node.close)
        return node

    def anvil(self, script=""):
        """a made-up anvil: a shell script that says its version and then does what the script says"""
        if os.name == "nt":
            self.skipTest("the made-up anvil is a shell script")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "anvil")
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\n[ "$1" = "--version" ] && echo "anvil Version: ${{VERSION:-1.11.0}}" && exit 0\n{script}\n')
        os.chmod(path, stat.S_IRWXU)
        try:
            subprocess.run([path, "--version"], stdout=subprocess.DEVNULL, check=True)
        except PermissionError:
            self.skipTest("programs may not run from the temporary folder here")
        return path


# --------------------------------------------------------------------------------------------------
# the parts that a wrong number could come from
# --------------------------------------------------------------------------------------------------
class Keccak(unittest.TestCase):
    def test_known_hashes(self):
        for text, expected in (
                (b"", "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"),
                (b"abc", "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"),
                (b"Transfer(address,address,uint256)", "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef")):
            self.assertEqual(oft.keccak(text).hex(), expected, text)

    def test_lengths_around_the_block_size(self):
        # keccak-256 works in blocks of 136 bytes. These are the 135, 136 and 137 byte messages from the known answers that
        # the authors of Keccak published (ShortMsgKAT_256)
        for text, expected in (
                ("b771d5cef5d1a41a93d15643d7181d2a2ef0a8e84d91812f20ed21f147bef732bf3a60ef4067c3734b85bc8cd471780f10dc9e8291b58339a677b960"
                 "218f71e793f2797aea349406512829065d37bb55ea796fa4f56fd8896b49b2cd19b43215ad967c712b24e5032d065232e02c127409d2ed4146b9d75d"
                 "763d52db98d949d3b0fed6a8052fbb", "bd6f5492582a7c1b116304de28314df9fffe95b0da11af52fe9440a717a34859"),
                ("b32d95b0b9aad2a8816de6d06d1f86008505bd8c14124f6e9a163b5a2ade55f835d0ec3880ef50700d3b25e42cc0af050ccd1be5e555b23087e04d7b"
                 "f9813622780c7313a1954f8740b6ee2d3f71f768dd417f520482bd3a08d4f222b4ee9dbd015447b33507dd50f3ab4247c5de9a8abd62a8decea01e3b"
                 "87c8b927f5b08beb37674c6f8e380c04", "e717a7769448abbe5fef8187954a88ac56ded1d22e63940ab80d029585a21921"),
                ("04410e31082a47584b406f051398a6abe74e4da59bb6f85e6b49e8a1f7f2ca00dfba5462c2cd2bfde8b64fb21d70c083f11318b56a52d03b81cac5ee"
                 "c29eb31bd0078b6156786da3d6d8c33098c5c47bb67ac64db14165af65b44544d806dde5f487d5373c7f9792c299e9686b7e5821e7c8e2458315b996"
                 "b5677d926dac57b3f22da873c601016a0d", "a95d50b50b4545f0947441df74a1e9d74622eb3baa49c1bbfc3a0cce6619c1aa")):
            self.assertEqual(oft.keccak(bytes.fromhex(text)).hex(), expected, f"{len(text) // 2} bytes")

    def test_known_selectors(self):
        for function, expected in SELECTORS.items():
            self.assertEqual(oft.selector(function), expected, function)


class GasInTheOption(unittest.TestCase):
    def test_example_from_the_readme(self):
        self.assertEqual(oft.option_gas("00030100110100000000000000000000000000013880"), 80_000)

    def test_several_entries_add_up(self):
        self.assertEqual(oft.option_gas("0003" + option(80_000) + option(45_000)), 125_000)

    def test_other_entries_do_not_count(self):
        others = ("01003102" + f"{1_000_000:032x}" + address(TOKEN)     # native drop: amount, receiver
                  + "01001303" + "0000" + f"{2_000_000:032x}"           # compose: index, gas
                  + "01002303" + "0001" + f"{2_000_000:032x}{5:032x}"   # compose: index, gas, native coin
                  + "01000104"                                          # ordered execution, has no content
                  + "0200020701")                                       # for verifier 7, not the executor
        self.assertEqual(oft.option_gas("0003" + others + option(80_000)), 80_000)
        self.assertEqual(oft.option_gas("0003" + option(80_000) + others), 80_000)
        self.assertIsNone(oft.option_gas("0003" + others))

    def test_nothing_enforced(self):
        self.assertIsNone(oft.option_gas(""))
        self.assertIsNone(oft.option_gas("0003"))

    def test_native_coin_gives_no_answer(self):
        self.assertEqual(oft.option_gas("0003" + option(80_000, value=0)), 80_000)
        with self.assertRaisesRegex(oft.NoAnswer, "native coin"):
            oft.option_gas("0003" + option(80_000, value=1))

    def test_old_formats_give_no_answer(self):
        type_1 = "0001" + number(200_000)                               # gas
        type_2 = "0002" + number(200_000) + number(1) + address(TOKEN)  # gas, native coin, its receiver
        for options in (type_1, type_2):
            with self.assertRaisesRegex(oft.NoAnswer, "old format"):
                oft.option_gas(options)

    def test_damaged_option_gives_no_answer(self):
        # LayerZero's UlnOptions, DVNOptions, ExecutorOptions and ExecutorFeeLib refuse each of these
        good, gas = option(80_000), f"{200_000:032x}"
        damaged = {"00": "half a format number", "ffff": "a format that doesn't exist", "0000" + good: "format 0",
                   "0003" + "01002101" + gas: "says 32 bytes of content, holds 16",
                   "0003" + "01000901" + gas[16:]: "a gas number of 8 bytes instead of 16",
                   "0003" + "01001901" + gas + "00" * 8: "gas and 8 more bytes",
                   "0003" + "01000101": "lzReceive without a gas number",
                   "0003" + good[:-2]: "the last byte is missing",
                   "0003" + good + "01": "one byte too many", "0003" + good + "0100": "two", "0003" + good + "010011": "three",
                   "0003" + "010000" + good: "a size of 0",
                   "0003" + "00" + good[2:]: "worker 0", "0003" + "03" + good[2:]: "worker 3",
                   "0003" + good + "03" + good[2:]: "worker 3 after a good part",
                   "0003" + good + "01001102" + gas: "native drop without a receiver",
                   "0003" + good + "01001103" + gas: "compose without an index",
                   "0003" + good + "01001105" + gas: "type 5 for the executor", "0003" + good + "01000100": "type 0",
                   "0003" + good + "02000100": "a verifier's part of 1 byte",
                   "0003" + good + "020002ff01": "verifier 255"}
        for options, what in damaged.items():
            with self.assertRaisesRegex(oft.NoAnswer, "is damaged", msg=what):
                oft.option_gas(options)


class GasOnArrival(unittest.TestCase):
    def test_example_from_the_readme(self):
        self.assertEqual(oft.executor_gas(80_000), 100_269)             # option * 64/63 + 19,000
        self.assertEqual(oft.executor_gas(63_000), 64_000 + 19_000)

    def test_way_back_gives_the_smallest_option(self):
        numbers = random.Random(1)                                      # the same numbers in every run
        for gas in [19_001, 19_064, 100_269, 192_000] + [numbers.randrange(19_001, 3_000_000) for _ in range(2_000)]:
            smallest = oft.least_option(gas)
            self.assertGreaterEqual(oft.executor_gas(smallest), gas)
            self.assertLess(oft.executor_gas(smallest - 1), gas)


class SearchForTheLeastGas(unittest.TestCase):
    def search(self, threshold):
        """searches with a made-up delivery that works from this much gas on"""
        def delivery(url, data, gas):
            return gas >= threshold, "0x08c379a0" + number(32) + number(6) + b"paused".hex().ljust(64, "0")
        with mock.patch.object(oft, "try_delivery", delivery):
            return oft.least_gas("no node", "no data")

    def test_finds_a_known_threshold_to_within_50_gas(self):
        for threshold in (20_001, 61_000, 78_000, 91_000, 192_000, 1_234_567, 2_999_999, 3_000_000):
            found, _ = self.search(threshold)
            self.assertGreaterEqual(found, threshold)               # never too low
            self.assertLessEqual(found, threshold + 50)

    def test_gives_no_number_if_nothing_works(self):
        self.assertEqual(self.search(3_000_001), (None, '"paused"'))    # and passes on the contract's own words


# --------------------------------------------------------------------------------------------------
# questions to nodes and to anvil
# --------------------------------------------------------------------------------------------------
class AskingNodes(TestWithNodes):
    def test_never_sends_anything_to_a_real_network(self):
        node = self.node(source_chain())
        for method in ("eth_sendTransaction", "eth_sendRawTransaction", "anvil_setBalance"):
            with self.assertRaises(AssertionError):
                oft.remote(node.url, method, [])
        self.assertEqual(node.asked, [])

    def test_a_contracts_refusal_is_not_taken_for_trouble_with_the_node(self):
        for code, text, from_contract in (
                (3, "call failed", True), (-32000, "execution reverted", True), (-32000, "VM Exception while processing", True),
                (-32005, "limit exceeded", False), (-32000, "missing trie node", False)):
            self.assertIs(oft.NodeError({"code": code, "message": text}).from_contract, from_contract, text)

    def test_local_copies_are_not_asked_through_a_web_proxy(self):
        away = {name: "http://127.0.0.1:9" for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}
        with mock.patch.dict(os.environ, away), mock.patch.object(urllib.request, "_opener", None):      # Python remembers the old one
            self.assertEqual(oft.post(self.node(ethereum()).url, "eth_chainId", []), "0x1")


class ReadingTheSourceChain(TestWithNodes):
    def read(self, answer):
        self.source, self.notes = self.node(answer), []
        return oft.read_source(self.source.url, SOURCE_OFT, TOKEN, BASE, self.notes)

    def test_enforced_option(self):
        self.assertEqual(self.read(source_chain()), 80_000)
        self.assertEqual(self.notes, [])
        self.assertEqual(set(self.source.asked), {"eth_call"})          # it only looked

    def test_nothing_enforced(self):
        self.assertIsNone(self.read(source_chain(enforced="")))

    def test_contract_without_enforced_options(self):
        with self.assertRaisesRegex(oft.NoAnswer, "no enforcedOptions"):
            self.read(source_chain(enforced=None))

    def test_contract_that_is_no_layerzero_app(self):
        with self.assertRaisesRegex(oft.NoAnswer, "doesn't answer like a LayerZero v2 app"):
            self.read(lambda method, params: "0x")

    def test_closed_route(self):
        elsewhere = "0x" + "99" * 20
        for why, answer in (("has no peer on Ethereum", source_chain(peer="0x00")),
                            (f"sends to {elsewhere} on Ethereum", source_chain(peer=elsewhere)),
                            ("blocked send library", source_chain(library_version=(2**64 - 1, 255, 2)))):
            with self.assertRaisesRegex(oft.NoAnswer, f"CLOSED ROUTE: .*{why}"):
                self.read(answer)

    def test_node_of_another_chain(self):
        with self.assertRaisesRegex(oft.NoAnswer, f"another chain .*{ARBITRUM}, you asked for {BASE}"):
            self.read(source_chain(eid=ARBITRUM))

    def test_node_with_an_error(self):
        def busy(method, params):
            raise Refused(-32005, "too many requests")
        with self.assertRaisesRegex(oft.NoAnswer, "no usable answer .*too many requests"):
            self.read(busy)
        self.assertEqual(len(self.source.asked), 3)                     # three tries

    def test_own_executor_is_named(self):
        own = "0x" + "77" * 20
        self.assertEqual(self.read(source_chain(executor=own)), 80_000)
        self.assertIn(own, self.notes[0])


class RecognisingVotes(TestWithNodes):
    BEHIND_THE_ADAPTER, ZERO = "0x" + "f6" * 20, "0x" + "00" * 20

    def look(self, *known):
        """known: contract, function, answer. Everything else is refused"""
        answers = {(to, SELECTORS[function]): "0x" + answer for to, function, answer in known}

        def answer(method, params):
            question = params[0]["to"], params[0]["data"][2:10]
            if question not in answers:
                raise REVERT
            return answers[question]
        return oft.votes_token(self.node(answer).url, TOKEN)

    def test_by_every_name_that_the_program_knows(self):
        for function in ("delegates(address)", "delegatee(address)", "votingDelegates(address)", "getDelegateeByType(address,uint8)"):
            self.assertEqual(self.look((TOKEN, function, number(0))), (True, TOKEN), function)
        for function in ("getVotes(address)", "getCurrentVotes(address)", "getPowerCurrent(address,uint8)"):
            self.assertEqual(self.look((TOKEN, function, number(0))), (None, TOKEN), function)       # votes, but it can't delegate them
        self.assertEqual(self.look(), (False, TOKEN))

    def test_adapter_is_judged_by_its_token(self):
        token = self.BEHIND_THE_ADAPTER
        self.assertEqual(self.look((TOKEN, "token()", address(token)), (token, "delegates(address)", number(0))), (True, token))

    def test_adapter_for_eth_has_no_votes(self):
        # its token is address zero, and whatever would answer there doesn't count
        self.assertEqual(self.look((TOKEN, "token()", number(0)), (self.ZERO, "delegates(address)", number(0))), (False, self.ZERO))


class StartingAnvil(TestWithNodes):
    def test_what_anvil_is_asked_for(self):
        anvil = self.anvil('echo "$*" > "$0.words"; exit 1')
        for rules in ("osaka", "amsterdam"):
            with self.assertRaises(oft.NoAnswer):
                oft.start_copy(anvil, "http://127.0.0.1:9/x", 999_998, rules)
            with open(anvil + ".words") as f:
                words = f.read()
            for expected in ("--fork-url http://127.0.0.1:9/x ", "--fork-block-number 999998 ", f"--hardfork {rules} ",
                             "--host 127.0.0.1 ", "--no-mining ", "--no-cors ", "--no-storage-caching"):
                self.assertIn(expected, words)

    def test_too_old_anvil(self):
        anvil = self.anvil()
        for version in ("0.2.0", "1.5.1", "1.10.9", "unknown"):
            with mock.patch.dict(os.environ, VERSION=version), self.assertRaisesRegex(oft.NoAnswer, "older than 1.11.0", msg=version):
                oft.check_version(anvil)
        for version in ("1.11.0", "1.12.1-nightly", "2.0.0"):
            with mock.patch.dict(os.environ, VERSION=version):
                oft.check_version(anvil)

    def start(self, anvil):
        """starts the program itself, as you would"""
        program = subprocess.Popen(
            [sys.executable, "-I", "-B", oft.__file__, TOKEN, "base", "--anvil", anvil, "--eth-rpc", self.node(ethereum()).url,
             "--source-rpc", self.node(source_chain()).url], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(program.communicate)
        self.addCleanup(program.kill)
        return program

    def first_copy(self, anvil):
        """the process number that the first made-up anvil has written down"""
        for _ in range(400):
            with contextlib.suppress(OSError), open(anvil + ".pid") as f:
                text = f.read()
                if text.endswith("\n"):
                    return int(text.split()[0])
            time.sleep(0.05)
        self.fail("the made-up anvil wasn't started")

    def assert_ends(self, pid):
        for _ in range(100):
            try:
                os.kill(pid, 0)                                         # sends nothing, only asks whether it exists
                with contextlib.suppress(FileNotFoundError), open(f"/proc/{pid}/stat") as f:
                    if f.read().rsplit(")", 1)[1].split()[0] == "Z":    # it has ended, only nobody has cleared it away
                        return
            except ProcessLookupError:
                return
            time.sleep(0.05)
        os.kill(pid, signal.SIGKILL)
        self.fail("the copy is still running")

    def test_kill_ends_the_copies_and_is_not_taken_for_short(self):
        anvil = self.anvil('echo $$ >> "$0.pid"; exec sleep 60')
        program = self.start(anvil)
        copy = self.first_copy(anvil)
        program.terminate()
        _, err = program.communicate(timeout=30)
        self.assertEqual(program.returncode, 2)
        self.assertIn("Stopped. No answer.", err)
        self.assert_ends(copy)

    def test_no_copy_is_left_after_an_error(self):
        # the first copy starts and answers, the second one stops at once
        anvil = self.anvil('case "$*" in *amsterdam*) echo no >&2; exit 1;; esac\n'
                           f'echo $$ >> "$0.pid"; exec "{sys.executable}" "$0.py" "$@"')
        with open(anvil + ".py", "w") as f:
            f.write("import http.server, sys\n"
                    "class Answer(http.server.BaseHTTPRequestHandler):\n"
                    "    def do_POST(self):\n"
                    "        self.send_response(200)\n"
                    "        self.end_headers()\n"
                    "        self.wfile.write(b'{\"result\": \"0x1\"}')\n"
                    "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
                    "http.server.HTTPServer(('127.0.0.1', port), Answer).serve_forever()\n")
        program = self.start(anvil)
        _, err = program.communicate(timeout=60)
        self.assertEqual(program.returncode, 2)
        self.assertIn("anvil stopped at the start: no", err)
        self.assert_ends(self.first_copy(anvil))


# --------------------------------------------------------------------------------------------------
# the program from the command line to the exit code
# --------------------------------------------------------------------------------------------------
class TestFromTheCommandLine(TestWithNodes):
    """Only the two anvil copies are replaced, by made-up ones on which the least gas is known"""
    TODAY = {"empty": 78_000, "holder": 61_000, "empty_delegated": 150_000, "holder_delegated": 100_000}
    NEW = {"empty": 192_000, "holder": 91_000, "empty_delegated": 480_000, "holder_delegated": 280_000}

    def start(self, *words):
        """returns the exit code, the output and the error output"""
        oft.HIDE.clear()                                                # what an earlier run hid must not help this one
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["oft-arrival-check", *words]), mock.patch.object(oft.signal, "signal"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = oft.main()
            except SystemExit as e:                                     # a mistake in the command line
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def check(self, *words, source=None, eth=None, chain="base", votes="none", new=None, instead=None, eth_path="", source_path=""):
        """source and eth: what the two real networks answer. votes, new (the least gas under the new rules) and instead: what
        the copies answer, see local_copy(). Afterwards self.sent holds the transactions on each copy, self.blocks their blocks"""
        self.sent, self.blocks = {"osaka": [], "amsterdam": []}, []
        copies = {rules: self.node(local_copy(needs, votes, instead, self.sent[rules])).url
                  for rules, needs in (("osaka", self.TODAY), ("amsterdam", new or self.NEW))}

        def start_copy(anvil, eth_rpc, block, rules):
            self.blocks.append(block)
            return copies[rules]
        with mock.patch.object(oft, "start_copy", start_copy), mock.patch.object(oft, "check_version"):
            return self.start(TOKEN, chain, "--anvil", __file__, "--eth-rpc", self.node(eth or ethereum()).url + eth_path,
                              "--source-rpc", self.node(source or source_chain()).url + source_path, *words)

    def check_json(self, *words, **settings):
        code, out, _ = self.check("--json", *words, **settings)
        return code, json.loads(out)


def enforced(gas):
    return source_chain(enforced="0003" + option(gas))


class OutputAndExitCode(TestFromTheCommandLine):
    def test_fine(self):
        code, out, _ = self.check(source=enforced(200_000))
        self.assertEqual(code, 0)
        self.assertIn("  FINE: every arrival above still works", out)
        self.assertIn("The script found no sign that this token records votes.", out)
        self.assertNotIn("SHORT", out)
        code, result = self.check_json(source=enforced(200_000))
        self.assertEqual((code, result["verdict"]), (0, "FINE"))

    def test_short(self):
        code, out, _ = self.check()                                     # 80,000, as in the README
        self.assertEqual(code, 1)
        self.assertIn("  SHORT: an arrival at a wallet with a zero balance runs out of gas under the new rules", out)
        self.assertIn("To a holder it still works.", out)
        self.assertRegex(out, r"With a reserve +200,000 +\(tried on the local copy: arrives\)")
        for wrong in ("FINE", "already too little", "keep it"):
            self.assertNotIn(wrong, out)

    def test_short_as_json(self):
        code, result = self.check_json()
        self.assertEqual((code, result["verdict"]), (1, "SHORT"))
        self.assertEqual((result["option_today"], result["passed_today"]), (80_000, 100_269))
        for rules, needs in (("today", self.TODAY), ("new", self.NEW)):
            for case in ("empty", "holder"):
                self.assertTrue(needs[case] <= result[f"{case}_{rules}"] <= needs[case] + 50, f"{case}_{rules}")
        self.assertEqual(result["works_today"], {"empty": True, "holder": True})
        self.assertEqual(result["works_new"], {"empty": False, "holder": True})
        self.assertEqual(result["least_option"], oft.least_option(result["empty_new"]))
        self.assertEqual((result["suggested_option"], result["suggested_works"]), (200_000, True))

    def test_every_number_stands_in_its_place(self):
        _, out, _ = self.check()
        for line in (r"Enforced option today +80,000\n", r"Gas passed on arrival +100,269\n",
                     r"today +after upgrade\n +wallet with zero balance +78,0\d\d +192,0\d\d\n +wallet that holds it +61,0\d\d +91,0\d\d\n",
                     r"Smallest option that works +170,[34]\d\d "):
            self.assertRegex(out, line)

    def test_short_only_for_holders(self):
        code, out, _ = self.check(source=enforced(200_000), new={"empty": 91_000, "holder": 400_000})
        self.assertEqual(code, 1)
        self.assertIn("  SHORT: an arrival at a wallet that already holds some of it runs out of gas", out)

    def test_short_only_for_delegated_votes(self):
        code, out, _ = self.check(source=enforced(200_000), votes="delegates")
        self.assertEqual(code, 1)
        self.assertIn("  SHORT FOR DELEGATED VOTES: ", out)

    def test_numbers_for_delegated_votes(self):
        code, result = self.check_json(source=enforced(200_000), votes="delegates")
        self.assertEqual((code, result["verdict"]), (1, "SHORT FOR DELEGATED VOTES"))
        for rules, needs in (("today", self.TODAY), ("new", self.NEW)):
            for case, need in needs.items():
                self.assertTrue(need <= result[f"{case}_{rules}"] <= need + 50, f"{case}_{rules}: {result[f'{case}_{rules}']}")
        self.assertEqual(result["least_option"], oft.least_option(result["empty_delegated_new"]))
        self.assertEqual(result["least_option_without_votes"], oft.least_option(result["empty_new"]))
        self.assertEqual(result["spare_gas"], result["passed_today"] - result["empty_delegated_new"])

    def test_votes_that_show_only_when_somebody_delegates(self):
        def instead(method, params):                                    # no vote function that the program knows, but delegate() works
            if method == "eth_call" and calls(params, "delegate(address)"):
                return "0x"
        code, result = self.check_json(source=enforced(200_000), instead=instead)
        self.assertEqual((code, result["verdict"], result["records_votes"]), (1, "SHORT FOR DELEGATED VOTES", True))

    def test_votes_that_cannot_be_tested_give_no_verdict(self):
        code, out, _ = self.check(source=enforced(200_000), votes="unknown")
        self.assertEqual(code, 2)
        self.assertIn("  VOTES NOT TESTED: ", out)
        self.assertNotIn("  FINE", out)
        code, result = self.check_json(source=enforced(200_000), votes="unknown")
        self.assertEqual((code, result["verdict"]), (2, "VOTES NOT TESTED"))

    def test_no_enforced_gas_gives_no_verdict(self):
        for words in ((), ("--option-gas", "0")):
            code, out, _ = self.check(*words, source=source_chain(enforced=""))
            self.assertEqual(code, 2, words)
            self.assertIn("  NO ENFORCED GAS: ", out)

    def test_closed_route_gives_no_verdict(self):
        closed = source_chain(peer="0x00")
        code, out, err = self.check(source=closed)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("No answer: CLOSED ROUTE: ", err)
        code, result = self.check_json(source=closed)
        self.assertEqual((code, result["verdict"]), (2, None))
        self.assertIn("CLOSED ROUTE", result["error"])

    def test_closed_route_with_a_given_option_gives_numbers_but_no_verdict(self):
        closed = source_chain(peer="0x00")
        code, out, _ = self.check("--option-gas", "200000", source=closed)
        self.assertEqual(code, 2)
        self.assertIn("  CLOSED ROUTE, so no verdict: ", out)
        self.assertNotIn("  FINE", out)
        code, result = self.check_json("--option-gas", "200000", source=closed)
        self.assertEqual((code, result["verdict"], result["works_new"]["empty"]), (2, None, True))

    def test_says_when_it_is_close(self):
        _, out, _ = self.check(source=enforced(180_000))
        self.assertRegex(out, r"BUT IT'S CLOSE: only 9,\d\d\d gas to spare")

    def test_says_when_it_is_already_too_little_today(self):
        _, out, _ = self.check(source=enforced(30_000))
        self.assertIn("It is already too little under today's rules.", out)

    def test_says_when_yours_is_already_higher(self):
        _, out, _ = self.check(source=enforced(250_000))
        self.assertIn("Yours is already higher than that: keep it.", out)
        self.assertNotIn("CLOSE", out)

    def test_suggested_option_is_tried(self):
        def instead(method, params):                                    # fails with exactly the gas that 200,000 gives
            if method == "eth_call" and params[0]["to"] == oft.CALLER and int(params[0]["data"][66:130], 16) == oft.executor_gas(200_000):
                return "0x" + number(0) + number(0)
        _, out, _ = self.check(instead=instead)
        self.assertRegex(out, r"With a reserve +200,000 +\(tried: FAILS\)")

    def test_contract_that_pays_out_eth(self):
        def instead(method, params):
            if method == "eth_call" and calls(params, "token()"):
                return "0x" + number(0)
        code, out, _ = self.check(source=enforced(200_000), instead=instead)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"no ETH and never sent a tx +78,0\d\d +192,0\d\d\n")
        self.assertIn("Note: this contract pays out ETH.", out)

    def test_nobody_reads_the_output(self):
        # the exit code must not look like SHORT then. A wrong address ends the program before it asks anybody
        read, write = os.pipe()
        os.close(read)
        self.addCleanup(os.close, write)
        program = [sys.executable, "-I", "-B", oft.__file__, "0x12", "base", "--json"]
        self.assertEqual(subprocess.run(program, stdout=write, stderr=subprocess.DEVNULL).returncode, 2)
        if os.name != "nt":
            closed = ["sh", "-c", 'exec "$0" "$@" >&-', *program]
            self.assertEqual(subprocess.run(closed, stderr=subprocess.DEVNULL).returncode, 2)


class WhatIsDelivered(TestFromTheCommandLine):
    def delivered(self):
        """compares each delivery on the copies with the message that was stored before it. Returns receivers and amounts"""
        messages = set()
        for sent in self.sent.values():
            stored = {}
            for transaction in sent:
                data = transaction["data"][10:]
                self.assertEqual(len(data) % 64, 0)
                word = [data[i:i + 64] for i in range(0, len(data), 64)]
                route = word[:2] + word[3:4]                                # source chain, sender, receiving contract
                if calls([transaction], VERIFY):
                    stored[word[2]] = route + word[4:5]                     # by the message's number: route, hash
                if calls([transaction], DELIVER):
                    self.assertEqual((transaction["from"], transaction["to"]), (oft.RECEIVE_LIB, oft.ENDPOINT))
                    message, extra = (data[2 * int(word[i], 16):] for i in (5, 6))
                    self.assertEqual((int(message[:64], 16), int(extra[:64], 16)), (40, 0))         # their sizes
                    message = message[64:64 + 80]
                    self.assertEqual(route, [number(BASE), address(SOURCE_OFT), address(TOKEN)])
                    self.assertEqual(int(word[2], 16), 2)                   # the made-up counter stands at 1
                    self.assertEqual(stored[word[2]], route + [oft.keccak(bytes.fromhex(word[4] + message)).hex()])
                    messages.add(("0x" + message[24:64], int(message[64:], 16)))
        return messages

    def test_receiver_and_amount(self):
        for amount in (1, 5_000_000):
            looked_at = set()

            def instead(method, params):
                if method == "eth_call" and calls(params, "balanceOf(address)"):
                    looked_at.add("0x" + params[0]["data"][-40:])
            self.check("--amount", str(amount), instead=instead)
            self.assertEqual(self.delivered(), {(receiver, amount) for receiver in looked_at})
            self.assertEqual(len(looked_at), 1)

    def test_new_wallet_in_every_run(self):
        self.check()
        first = self.delivered()
        self.check()
        self.assertFalse(first & self.delivered())

    def test_both_copies_start_two_blocks_back(self):
        self.check()
        self.assertEqual(self.blocks, [999_998, 999_998])

    def test_waiting_messages_are_stepped_over_and_named(self):
        def instead(method, params):                                        # 7 messages verified, 5 of them delivered
            if method == "eth_call" and calls(params, "inboundNonce(address,uint32,bytes32)"):
                return "0x" + number(7)
            if method == "eth_call" and calls(params, "lazyInboundNonce(address,uint32,bytes32)"):
                return "0x" + number(5)
        _, result = self.check_json(instead=instead)
        self.assertIn("2 earlier messages are waiting on this route. They are left out", result["notes"][0])
        for sent in self.sent.values():
            skipped = [(t["from"], t["data"][10:]) for t in sent if calls([t], "skip(address,uint32,bytes32,uint64)")]
            self.assertEqual(skipped, [(TOKEN, address(TOKEN) + number(BASE) + address(SOURCE_OFT) + number(8))])


class TroubleGivesNoVerdict(TestFromTheCommandLine):
    """Whatever goes wrong must end with exit code 2, never look like SHORT (1) or FINE (0)"""
    def assert_no_verdict(self, words, *more, **settings):
        code, out, err = self.check(*more, source=enforced(200_000), **settings)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(words, err)

    def test_error_of_a_node(self):
        def broken(method, params):
            raise Refused(-32000, "internal error")
        code, out, err = self.check(source=broken)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("No answer: the node 127.0.0.1 gives no usable answer (internal error)", err)
        code, result = self.check_json(source=broken)
        self.assertEqual((code, result["verdict"]), (2, None))
        self.assertIn("internal error", result["error"])

    def test_nonsense_from_a_node(self):
        self.assert_no_verdict("unexpected ValueError", eth=lambda method, params: "hello")

    def test_error_of_the_copy_is_not_read_as_no_votes(self):
        for function in ("delegates(address)", "delegate(address)"):
            def instead(method, params):
                if method == "eth_call" and calls(params, function):
                    raise Refused(-32603, "too many requests")
            self.assert_no_verdict("couldn't read the token (too many requests)", instead=instead)

    def test_arrival_fails_with_any_gas(self):
        self.assert_no_verdict("so gas isn't the cause", new={"empty": 9_000_000, "holder": 9_000_000})

    def test_contracts_own_error_is_shown(self):
        def instead(method, params):
            if method == "eth_call" and params[0]["to"] == oft.CALLER:
                return "0x" + number(0) + number(0) + "1234abcd"
        self.assert_no_verdict("The contract answered 0x1234abcd", instead=instead)

    def test_wallet_gets_nothing(self):
        def instead(method, params):
            if method == "eth_call" and calls(params, "balanceOf(address)"):
                return "0x" + number(0)
        self.assert_no_verdict("the wallet gets no token", instead=instead)

    def test_transaction_on_the_copy_fails(self):
        for function, words in ((VERIFY, "EndpointV2 didn't take the message"), (DELIVER, "works as a test but not as a transaction"),
                                ("delegate(address)", "delegating them on the local copy failed")):
            def instead(method, params):
                if method == "eth_sendTransaction" and calls(params, function):
                    return "0x02"
                if method == "eth_getTransactionReceipt" and params == ["0x02"]:
                    return {"status": "0x0"}
            self.assert_no_verdict(words, votes="delegates", instead=instead)

    def test_ethereum_node_of_another_network(self):
        self.assert_no_verdict("is a node of chain 8453", eth=ethereum(chain=8453))

    def test_contract_without_a_usable_peer(self):
        for peer, words in (("", "has no peers() on Ethereum"), (number(0), "has no peer on base"), ("77" * 32, "isn't an address on that chain")):
            self.assert_no_verdict(words, eth=ethereum(peer=peer))


class Arguments(TestFromTheCommandLine):
    def test_mistakes_are_named_and_nobody_is_asked(self):                  # tearDown() checks the second half
        for words, answer in (
                ((), "TOKEN and SOURCE are needed"), ((TOKEN,), "TOKEN and SOURCE are needed"), ((TOKEN, "nochain"), "I don't know the chain 'nochain'"),
                (("0x12", "base"), "TOKEN must be an address"), ((TOKEN, "base", "--amount", "x"), "invalid int value"),
                ((TOKEN, "base", "--amount", "0"), "--amount must be"), ((TOKEN, "base", "--amount", str(2**64)), "--amount must be"),
                ((TOKEN, "base", "--margin", "-1"), "--margin must be"), ((TOKEN, "base", "--option-gas", "-1"), "--option-gas must be"),
                ((TOKEN, "base", "--source-rpc", "node.example/x"), "must start with http"),
                ((TOKEN, "base", "--eth-rpc", "ftp://node.example/x"), "must start with http")):
            code, out, err = self.start(*words)
            self.assertEqual((code, out), (2, ""), words)
            self.assertIn(answer, err)

    def test_list_of_chains(self):
        # the ids are LayerZero's, from https://docs.layerzero.network/v2/deployments/deployed-contracts
        code, out, _ = self.start("--chains")
        self.assertEqual((code, dict(line.split() for line in out.splitlines())), (0, {
            "arbitrum": "30110", "avalanche": "30106", "base": "30184", "bsc": "30102", "optimism": "30111", "polygon": "30109"}))

    def test_endpoint_id_instead_of_a_name(self):
        code, result = self.check_json(chain=str(BASE))
        self.assertEqual((code, result["source"], result["eid"]), (1, "base", BASE))

    def test_given_option_counts_instead_of_the_enforced_one(self):
        code, out, _ = self.check("--option-gas", "200000")                 # the made-up chain says 80,000
        self.assertEqual(code, 0)
        self.assertRegex(out, r"Option you passed +200,000")
        self.assertNotIn("Enforced option today", out)

    def test_source_chain_without_an_evm(self):
        solana = ethereum(eid=SOLANA, peer="77" * 32)
        code, _, err = self.check(chain=str(SOLANA), eth=solana)
        self.assertEqual(code, 2)
        self.assertIn("isn't an EVM chain", err)
        code, result = self.check_json("--option-gas", "200000", chain=str(SOLANA), eth=solana)         # as the README shows
        self.assertEqual((code, result["verdict"], result["route"]), (0, "FINE", "not checked"))
        self.assertIn("I didn't check on the source chain whether this route is open", result["notes"][0])

    def test_margin(self):
        for margin, suggested in ((0, 175_000), (100, 345_000)):            # the smallest option that works is about 170,400
            self.assertEqual(self.check_json("--margin", str(margin))[1]["suggested_option"], suggested)


class KeyInANodeAddress(TestFromTheCommandLine):
    """Many node addresses hold a private key. None of the outputs tried here may show it"""
    KEYS = ("0123456789abcdef0123456789abcdef", "Made-Up_Key_no1")
    IN_THE_NAME = f"https://{KEYS[0]}.node.example/"

    def assert_hidden(self, result):
        _, out, err = result
        for key in self.KEYS:
            self.assertNotIn(key.lower(), (out + err).lower())

    def outputs(self, *words, **settings):
        for mode in ((), ("--json",)):
            yield self.check(*words, *mode, eth_path="/v3/" + self.KEYS[0], source_path="/?apikey=" + self.KEYS[1], **settings)

    def test_not_shown_with_a_verdict(self):
        for gas in (80_000, 200_000):
            for result in self.outputs(source=enforced(gas)):
                self.assertIn(result[0], (0, 1))
                self.assert_hidden(result)

    def test_not_shown_with_a_closed_route(self):
        for words in ((), ("--option-gas", "200000")):
            for result in self.outputs(*words, source=source_chain(peer="0x00")):
                self.assertEqual(result[0], 2)
                self.assert_hidden(result)

    def test_not_shown_when_a_node_repeats_it(self):
        def talkative(method, params):
            raise Refused(-32000, f"key {self.KEYS[1]} has no access to https://node.example/?apikey={self.KEYS[1].upper()}")
        for words in ((), ("--option-gas", "200000")):
            for result in self.outputs(*words, source=talkative):
                self.assertIn("has no access", result[1] + result[2])
                self.assert_hidden(result)

    def test_not_shown_after_a_mistake_in_the_command_line(self):
        for url in ("https://node.example/v3/" + self.KEYS[0], "https://node.example?apikey=" + self.KEYS[1]):
            for words in ((TOKEN, "base", "--amount", url), (TOKEN, "base", "--eth-rpcs", url), (TOKEN, url), (url, "base")):
                result = self.start(*words)
                self.assertEqual(result[0], 2, words)
                self.assert_hidden(result)

    def away(self):
        return mock.patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError(f"no address for {self.IN_THE_NAME[8:-1]}"))

    def test_not_shown_when_it_is_part_of_the_name_and_the_ethereum_node_is_away(self):
        with self.away():
            for mode in ((), ("--json",)):
                result = self.start(TOKEN, "base", "--eth-rpc", self.IN_THE_NAME, *mode)
                self.assertEqual(result[0], 2)
                self.assertIn("no address for", result[1] + result[2])
                self.assert_hidden(result)

    def test_not_shown_when_it_is_part_of_the_name_and_the_source_node_is_away(self):
        with self.away():
            for mode in ((), ("--json",)):
                result = self.check("--option-gas", "200000", "--source-rpc", self.IN_THE_NAME, *mode)
                self.assertIn("I didn't check on the source chain", result[1])
                self.assert_hidden(result)

    def test_not_shown_when_python_repeats_it(self):
        url = "https://node.example/v3/" + self.KEYS[0]
        with mock.patch.object(urllib.request, "urlopen", side_effect=ValueError(f"unknown address {url}")):
            result = self.check("--option-gas", "200000", "--source-rpc", url)
        self.assertIn("gives no usable answer (ValueError)", result[1])
        self.assert_hidden(result)

    def test_not_shown_when_anvil_repeats_it(self):
        # anvil gets the whole address on its command line. This made-up one writes that line out and stops
        anvil, url = self.anvil('echo "cannot use $*" >&2; exit 1'), self.node(ethereum()).url + "/v3/" + self.KEYS[0]
        for mode in ((), ("--json",)):
            result = self.start(TOKEN, "base", "--option-gas", "80000", "--anvil", anvil, "--eth-rpc", url,
                                "--source-rpc", self.node(source_chain()).url, *mode)
            self.assertEqual(result[0], 2)
            self.assertIn("anvil stopped at the start", result[1] + result[2])
            self.assert_hidden(result)

    def test_no_half_of_it_is_left_when_long_words_are_cut(self):
        # only the last 200 characters of anvil's words are shown, and here that cut goes through the middle of the key
        url = "http://127.0.0.1:9/v3/" + self.KEYS[0]
        oft.hide(url)
        with self.assertRaises(oft.NoAnswer) as stopped:
            oft.start_copy(self.anvil(f'echo "cannot use $2 {"0" * 184}" >&2; exit 1'), url, 1, "osaka")
        self.assertNotIn(self.KEYS[0][-8:], oft.clean(str(stopped.exception)))

    def test_longer_part_is_hidden_first(self):
        oft.hide("https://node.example/abcd1234/abcd1234wxyz5678")
        self.assertEqual(oft.clean("a abcd1234wxyz5678 b"), "a [hidden] b")

    def test_a_node_cannot_write_lines_of_its_own(self):
        def eth(method, params):
            raise Refused(-32000, "sorry\x1b[2J\r\n  FINE: every arrival above still works")
        code, out, err = self.check(eth=eth)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("sorry", err)
        self.assertNotIn("\x1b", err)
        self.assertNotIn("\n  FINE", err)


if __name__ == "__main__":
    unittest.main()
