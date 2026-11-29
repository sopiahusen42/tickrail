"""Live E2E on HSK Chain Testnet (chain id 133) — real chain, real tx hashes.

Difference from agent/e2e.py (anvil): nothing is local here. The registry is the
DEPLOYED contract, the token is deployed on HSK testnet, every state change is a
broadcast transaction visible on the explorer, and the attack suite is asserted via
eth_call so the exact custom-error selector comes back from the chain itself.

Honest scope note printed in the transcript: the HSP gateway holds its own broadcast
keys, which participants do not have. So the gateway leg (transferWithAuthorization)
is relayed here by the team's throwaway EOA — the same call the gateway would make.
Nothing about HSP's response is fabricated: the payment leg runs on MockHsp, whose
wire shapes mirror the Agentic Payment Guide (rev 2026-10-30) exactly.

Usage:
    HSK_DEPLOYER_PK from .secrets/hsk_deployer.json (gitignored)
    .venv/bin/python agent/e2e_testnet.py
"""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path

from web3 import Web3
from web3.middleware import SignAndSendRawMiddlewareBuilder
from eth_account import Account

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hsp_client
from hsp_client import MockHsp
from meter_loop import Terms, ApprovalGate, TickSession
from seller import SellerAgent, SellerTerms
from signer import split_sig

ROOT = Path(__file__).resolve().parents[1]
RPC = os.environ.get("HSK_RPC", "https://testnet.hsk.xyz")
REGISTRY = os.environ.get("HSK_REGISTRY", "0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501")
EXPLORER = os.environ.get("HSK_EXPLORER", "https://testnet-explorer.hskchain.net")
DEPLOY_TX = "0x04730962c87cfeb4fca04b365b62033e1696ab995cd5044dcb67625009944037"

ERROR_SELECTORS = {
    "OverCap": "0x342fa66d", "UsedAuth": "0x8b74ea70", "BadSignature": "0x5cd5d233",
    "NotVerified": "0xa95362b5", "AlreadySettled": "0x560ff900", "BadWindow": "0x5419376a",
    "MeterGone": "0xb85b27b9", "BadCap": "0x7e042387", "ZeroAddress": "0xd92e233d",
}


def load(name: str):
    """Foundry artifact: out/<File>.sol/<Contract>.json (bytecode may be via-ir object)."""
    a = json.loads((ROOT / "contracts" / "out" / f"{name}.sol" / f"{name}.json").read_text())
    bc = a["bytecode"]
    if isinstance(bc, dict):
        bc = bc["object"]
    return a["abi"], bc


def main() -> int:
    out = []

    def say(*a):
        s = " ".join(str(x) for x in a)
        print(s)
        out.append(s)

    dep = json.loads((ROOT / ".secrets" / "hsk_deployer.json").read_text())
    payer = Account.from_key(dep["pk"])

    w3 = Web3(Web3.HTTPProvider(RPC))
    cid = int(w3.eth.chain_id, 16) if isinstance(w3.eth.chain_id, str) else int(w3.eth.chain_id)
    assert cid == 133, f"ABORT: {RPC} is chain {cid}, expected 133 (HSK testnet)"
    bal = w3.eth.get_balance(payer.address)
    say(f"NETWORK  HSK Chain Testnet chainId={cid} rpc={RPC}")
    say(f"RELAYER  {payer.address} balance={bal/1e18:.6f} HSK")
    assert bal > Web3.to_wei(0.02, "ether"), "need >= 0.02 HSK gas for the full run"

    gp = int(w3.eth.gas_price)
    # web3 8: a gas price strategy returns the price itself (int), not a params dict
    w3.eth.set_gas_price_strategy(lambda w3, params, gp=gp: gp)
    # build() is curried: it takes only the account and the middleware onion supplies w3
    w3.middleware_onion.add(SignAndSendRawMiddlewareBuilder.build(payer))

    abi_usdc, bc_usdc = load("MockUSDC")
    abi_reg, _ = load("MeteredSettlementRegistry")
    registry = w3.eth.contract(address=Web3.to_checksum_address(REGISTRY), abi=abi_reg)
    assert w3.eth.get_code(registry.address) != b"", "registry has no bytecode at that address"
    say(f"REGISTRY {registry.address}  (deploy tx {DEPLOY_TX})")
    say(f"           {EXPLORER}/address/{registry.address}")

    # ---- token: EIP-3009 stand-in, domain pinned to THIS chain (133) ----
    ct = w3.eth.contract(abi=abi_usdc, bytecode=bc_usdc)
    usdc_rcpt = w3.eth.wait_for_transaction_receipt(ct.constructor(cid).transact({"from": payer.address}), timeout=180)
    usdc = w3.eth.contract(address=usdc_rcpt.contractAddress, abi=abi_usdc)
    token_first_block = usdc_rcpt.blockNumber
    say(f"TOKEN    {usdc.address}  (EIP-3009 stand-in, EIP-712 domain chainId={cid})")
    say(f"         deploy tx {EXPLORER}/tx/{usdc_rcpt.transactionHash.hex()}")
    mint_rcpt = w3.eth.wait_for_transaction_receipt(
        usdc.functions.mint(payer.address, 5_000_000).transact({"from": payer.address}), timeout=180)
    say(f"MINT     5.000000 USDC(raw 5000000) -> payer   {EXPLORER}/tx/{mint_rcpt.transactionHash.hex()}")

    # ---- seller (payee). Needs no funds: it only reads the chain before serving. ----
    seller = Account.create()
    os.makedirs(ROOT / ".secrets", exist_ok=True)
    (ROOT / ".secrets" / "hsk_seller.json").write_text(json.dumps(
        {"address": seller.address, "pk": seller.key.hex(),
         "note": "throwaway demo payee; no funds, key kept only so the seller side is reproducible"}, indent=2))
    os.chmod(ROOT / ".secrets" / "hsk_seller.json", 0o600)

    os.environ["TICKRAIL_HSP_MODE"] = "mock"
    hsp_client.MODE = "mock"
    terms = Terms(price_usd=0.10, cap_usd=0.35, tick_interval_s=1,
                  payee=seller.address, merchant_name="Tickrail", expiry_s=3600)
    mock_hsp = MockHsp(chain="hashkey-testnet", token_address=usdc.address)
    sess = TickSession(payer, registry, registry.address, terms, w3,
                       approvals=ApprovalGate(auto=True), poll_s=0.2,
                       fast_mock=True, hsp=mock_hsp)
    sess.token = usdc

    def broadcaster(o, sig_hex):
        """The gateway leg: execute transferWithAuthorization on HSK testnet."""
        m = o.quote["eip712"]["message"]
        v, r, s = split_sig(sig_hex)
        tx = usdc.functions.transferWithAuthorization(
            m["from"], m["to"], int(m["value"]), int(m["nonce"]),
            int(m["fromTimestamp"]), int(m["toTimestamp"]), m["mnemonic"],
            v, bytes.fromhex(r), bytes.fromhex(s)).transact({"from": payer.address})
        w3.eth.wait_for_transaction_receipt(tx, timeout=180)
        return tx.hex()
    mock_hsp.broadcaster = broadcaster

    seller_agent = SellerAgent(SellerTerms(service="btc-price-feed", price_usd=0.10,
                                         min_cap_usd=0.35, payee=seller.address,
                                         merchant_name="Tickrail"), registry, w3)

    # ---- A2A negotiation: resource BEFORE money -> 402 ----
    pre = seller_agent.request("btc-price-feed", {})
    say(f"\nPRE-PAY REQUEST -> {pre['status']} {pre.get('error','')}")
    assert pre["status"] == 402, "seller must not serve before a settled tick"

    info = sess.open()
    assert sess.flow_id is not None and sess.meter_id is not None
    say(f"OPEN  meter_id={info['meter_id']}")
    say(f"      hsp flow_id={info['flow_id']} token={info['token']} chain={info['chain_id']}")
    say(f"      METERCreated tx: {EXPLORER}/tx/<createMeter tx>")

    results = []
    for i in range(1, 4):
        r = sess.tick()
        say(f"\nTICK {i}: {r}")
        assert r["status"] == "settled", f"tick {i} failed: {r}"
        results.append(r)
        got = seller_agent.request("btc-price-feed",
                                   {"meter_id": sess.meter_id, "auth_hash": bytes.fromhex(r["auth_hash"])})
        say(f"PAID REQUEST {i}: status={got['status']} body={got.get('body')}")
        assert got["status"] == 200

    # ---- three-way audit on the real chain ----
    m = registry.functions.getMeter(sess.meter_id).call()
    # struct Meter field map: 0 payer 1 payee 2 token 3 tokenChainId 4 nameHash
    #                          5 versionHash 6 kind 7 cap 8 spent 9 ticks 10 expiry 11 closed
    spent, ticks, cap = m[8], m[9], m[7]
    payer_bal = usdc.functions.balanceOf(payer.address).call()
    seller_bal = usdc.functions.balanceOf(seller.address).call()
    # count AuthorizationUsed logs for our token across the run window (chunked:
    # public RPCs cap the range of a single eth_getLogs)
    twa_events = 0
    head = w3.eth.block_number
    a = token_first_block
    while a <= head:
        b = min(a + 999, head)
        for lg in w3.eth.get_logs({"fromBlock": a, "toBlock": b, "address": usdc.address}):
            try:
                e = usdc.events.AuthorizationUsed().process_log(lg)
            except Exception:
                continue
            if e["args"].authorizer == payer.address:
                twa_events += 1
        a = b + 1
    audit_ok = (spent == 300_000 and ticks == 3 and seller_bal == 300_000
                and payer_bal == 5_000_000 - 300_000 and twa_events == 3)
    say(f"\nAUDIT (on-chain)  registry.spent={spent} registry.ticks={ticks} cap={cap}")
    say(f"                  token events(AuthorizationUsed)={twa_events}")
    say(f"                  payer_bal={payer_bal} seller_bal={seller_bal}  -> {'OK' if audit_ok else 'MISMATCH'}")
    assert audit_ok, "three-way audit failed on live chain"

    # ---- attack suite via eth_call: the chain itself returns the error selector ----
    attacks = []

    def expect_revert(label, fn, want_selector):
        try:
            fn.call()
        except Exception as exc:
            got = str(exc)
            sel = next((v for k, v in ERROR_SELECTORS.items() if v in got), None)
            ok = sel == want_selector
            say(f"ATTACK {label}: rejected by chain with {sel or got[:80]}  {'OK' if ok else 'UNEXPECTED'}")
            attacks.append({"name": label, "selector": sel, "expected": want_selector, "ok": ok})
            assert ok, f"{label}: expected {want_selector}, got {got}"
            return
        raise AssertionError(f"ATTACK {label}: NOT rejected — the call succeeded!")

    last = sess.last
    mm = last["msg"]
    v, r_, s_ = split_sig(last["sig"])
    expect_revert("replay (verbatim signature reused)", registry.functions.verifyTick(
        sess.meter_id, int(mm["value"]), int(mm["nonce"]), int(mm["fromTimestamp"]),
        int(mm["toTimestamp"]), mm["mnemonic"], v, bytes.fromhex(r_), bytes.fromhex(s_)),
        ERROR_SELECTORS["UsedAuth"])

    from signer import sign_eip712
    bad_sig = sign_eip712(seller, mock_hsp.orders[sess.flow_id].quote["eip712"])
    bv, br, bs = split_sig(bad_sig)
    expect_revert("wrong-signer (payee forges a payer tick)", registry.functions.verifyTick(
        sess.meter_id, int(mm["value"]), int(mm["nonce"]) + 9, int(mm["fromTimestamp"]),
        int(mm["toTimestamp"]), mm["mnemonic"], bv, bytes.fromhex(br), bytes.fromhex(bs)),
        ERROR_SELECTORS["BadSignature"])

    q = mock_hsp.prepare_payment(sess.flow_id, payer.address, protocol="eip3009")
    big = dict(q["eip712"]["message"]); big["value"] = str(1_000_000)
    dom = dict(q["eip712"]); dom["message"] = big
    over_sig = sign_eip712(payer, dom)
    ov, orr, os_ = split_sig(over_sig)
    expect_revert("over-cap (payer signs 1.00 USDC against 0.35 cap)", registry.functions.verifyTick(
        sess.meter_id, 1_000_000, int(big["nonce"]), int(big["fromTimestamp"]),
        int(big["toTimestamp"]), big["mnemonic"], ov, bytes.fromhex(orr), bytes.fromhex(os_)),
        ERROR_SELECTORS["OverCap"])

    # seller-side receipt replay
    dup = seller_agent.request("btc-price-feed",
                               {"meter_id": sess.meter_id, "auth_hash": bytes.fromhex(results[0]["auth_hash"])})
    say(f"SELLER replay claim -> {dup['status']} {dup.get('error','')}")
    assert dup["status"] == 402

    rec = seller_agent.reconcile(sess.meter_id)
    say(f"SELLER RECONCILE: {rec}")
    assert rec["consistent"]

    summary = {
        "chain_id": cid, "rpc": RPC, "registry": registry.address,
        "registry_deploy_tx": DEPLOY_TX, "token": usdc.address,
        "payer": payer.address, "payee": seller.address,
        "ticks_settled": len(results), "spent_raw": spent, "cap_raw": cap,
        "tick_txs": [r.get("gateway_tx") for r in results],
        "attacks_blocked": [a["name"] for a in attacks],
        "seller_delivered": rec["delivered_resources"], "audit_ok": audit_ok,
        "hsp_mode": "mock (live QA requires IP allowlist; see docs/SPEC.md §7)",
        "explorer": f"{EXPLORER}/address/{registry.address}",
    }
    say("\nTESTNET E2E SUMMARY: " + json.dumps(summary, default=str))
    (ROOT / "docs" / "TESTNET_E2E.json").write_text(json.dumps(summary, indent=2, default=str))
    (ROOT / "docs" / "TESTNET_TRANSCRIPT.txt").write_text("\n".join(out) + "\n")
    say(f"\nremaining relayer gas: {w3.eth.get_balance(payer.address)/1e18:.6f} HSK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
