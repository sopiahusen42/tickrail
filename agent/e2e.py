"""E2E proof: anvil (chainId 133) + MockUSDC + registry + mock HSP, full meter loop,
attack suite, and a three-way audit reconciliation.

Run:  cd ~/hsk-hackathon && .venv/bin/python agent/e2e.py
Exits non-zero on any assertion failure; prints a machine-readable summary line.
"""
from __future__ import annotations
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from web3 import Web3
from eth_account import Account

from hsp_client import MockHsp
import hsp_client
from signer import split_sig
from meter_loop import TickSession, Terms, ApprovalGate

ANVIL_RPC = "http://127.0.0.1:8545"
CHAIN_ID = 133

def load(name):
    a = json.load(open(os.path.join(ROOT, "contracts", "out", f"{name}.sol", f"{name}.json")))
    bc = a["bytecode"]
    if isinstance(bc, dict):
        bc = bc["object"]
    return a["abi"], bc

def main():
    # boot anvil
    anvil = subprocess.Popen(["anvil", "--chain-id", str(CHAIN_ID), "--port", "8545",
                              "--silent"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)
    w3 = Web3(Web3.HTTPProvider(ANVIL_RPC))
    assert w3.is_connected(), "anvil not up"
    acct = w3.eth.accounts[0]
    deployer = Account.from_key(os.environ.get("ANVIL_KEY0",
        "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"))

    abi_usdc, bc_usdc = load("MockUSDC")
    abi_reg, bc_reg = load("MeteredSettlementRegistry")
    # token simulates Circle USDC on Sepolia: authorization domain pins chainId 11155111
    usdc_tx = w3.eth.contract(abi=abi_usdc, bytecode=bc_usdc).constructor(11155111).transact({"from": acct})
    usdc_rcpt = w3.eth.wait_for_transaction_receipt(usdc_tx)
    usdc = w3.eth.contract(address=usdc_rcpt.contractAddress, abi=abi_usdc)
    reg_tx = w3.eth.contract(abi=abi_reg, bytecode=bc_reg).constructor().transact({"from": acct})
    reg_rcpt = w3.eth.wait_for_transaction_receipt(reg_tx)
    registry = w3.eth.contract(address=reg_rcpt.contractAddress, abi=abi_reg)

    # payer wallet (guide §4 pattern: a distinct wallet from the deployer/relayer).
    # Deterministic anvil accounts 1 & 2 (public test mnemonic — not real credentials),
    # so `from=` transactions are node-signed and the accounts hold test ETH.
    ANVIL_MNEMONIC = "test test test test test test test test test test test junk"
    Account.enable_unaudited_hdwallet_features()
    payer = Account.from_mnemonic(ANVIL_MNEMONIC, account_path="m/44'/60'/0'/0/1")
    seller = Account.from_mnemonic(ANVIL_MNEMONIC, account_path="m/44'/60'/0'/0/2")

    # fund payer: 5 USDC raw
    mint_tx = usdc.functions.mint(payer.address, 5_000_000).transact({"from": acct})
    w3.eth.wait_for_transaction_receipt(mint_tx)

    # force mock mode + inject our deterministic mock so TickSession and attacks share it
    os.environ["TICKRAIL_HSP_MODE"] = "mock"
    hsp_client.MODE = "mock"

    terms = Terms(price_usd=0.10, cap_usd=0.35, tick_interval_s=1,
                  payee=seller.address, merchant_name="Tickrail", expiry_s=3600)
    # mock HSP whose chain config advertises OUR deployed MockUSDC (domain must match)
    mock_hsp = hsp_client.MockHsp(token_address=usdc.address)
    sess = TickSession(payer, registry, registry.address, terms, w3,
                       approvals=ApprovalGate(auto=True), poll_s=0.2,
                       fast_mock=True, hsp=mock_hsp)
    sess.token = usdc   # guide §5: real balance check before signing

    # gateway broadcast: mock 'submit' really executes transferWithAuthorization
    def broadcaster(o, sig_hex):
        msg = o.quote["eip712"]["message"]
        v, r, s = split_sig(sig_hex)
        tx = usdc.functions.transferWithAuthorization(
            msg["from"], msg["to"], int(msg["value"]), int(msg["nonce"]),
            int(msg["fromTimestamp"]), int(msg["toTimestamp"]), msg["mnemonic"],
            v, bytes.fromhex(r), bytes.fromhex(s)).transact({"from": acct})
        w3.eth.wait_for_transaction_receipt(tx)
        return tx.hex() if hasattr(tx, "hex") else str(tx)
    sess.hsp.broadcaster = broadcaster

    info = sess.open()
    print("OPEN:", info)

    from seller import SellerAgent, SellerTerms
    seller_agent = SellerAgent(SellerTerms(service="btc-price-feed", price_usd=0.10,
                               min_cap_usd=0.35, payee=seller.address,
                               merchant_name="Tickrail"), registry, w3)

    # buyer asks for the resource BEFORE paying -> gated with 402 + terms
    pre = seller_agent.request("btc-price-feed")
    print("PRE-PAY REQUEST:", pre["status"], pre.get("message"))
    assert pre["status"] == 402, "seller must gate unpaid requests"

    results = []
    for i in range(3):
        r = sess.tick()
        results.append(r)
        print(f"TICK {i+1}:", r)
        assert r["status"] == "settled", f"tick {i+1} failed: {r}"
        # buyer retries with the settled tick -> seller verifies on-chain, then serves
        got = seller_agent.request("btc-price-feed",
                                   {"meter_id": sess.meter_id, "auth_hash": bytes.fromhex(r["auth_hash"])})
        print(f"PAID REQUEST {i+1}: status={got['status']} body={got.get('body')}")
        assert got["status"] == 200, f"seller refused verified tick {i+1}: {got}"
        time.sleep(0.3)

    # ---- audit reconciliation: events == registry == balances ----
    m = registry.functions.getMeter(sess.meter_id).call()
    spent = m[8]  # Meter: 0 payer,1 payee,2 token,3 chainId,4 nameHash,5 versionHash,6 kind,7 cap,8 spent,9 ticks,10 expiry,11 closed
    assert spent == 300_000, f"registry spent {spent} != 3 ticks x 0.10 USDC"
    payer_bal = usdc.functions.balanceOf(payer.address).call()
    seller_bal = usdc.functions.balanceOf(seller.address).call()
    assert payer_bal == 5_000_000 - spent and seller_bal == spent, "balance reconciliation failed"
    print(f"AUDIT: spent={spent} payer_bal={payer_bal} seller_bal={seller_bal} OK")

    # ---- attack suite ----
    from signer import sign_eip712

    # (a) cap stop: 4th tick would exceed 0.35 cap -> verifyTick must revert OverCap
    q = sess.hsp.prepare_payment(sess.flow_id, payer.address, protocol="eip3009")
    sig = sign_eip712(payer, q["eip712"])
    v, r_, s_ = split_sig(sig)
    msg = q["eip712"]["message"]
    try:
        tx = registry.functions.verifyTick(
            sess.meter_id, int(msg["value"]), int(msg["nonce"]),
            int(msg["fromTimestamp"]), int(msg["toTimestamp"]), msg["mnemonic"],
            v, bytes.fromhex(r_), bytes.fromhex(s_)).transact({"from": acct})
        w3.eth.wait_for_transaction_receipt(tx)
        print("ATTACK cap: NOT REVERTED — FAIL"); sys.exit(1)
    except Exception as e:
        print("ATTACK cap rejected:", str(e)[:120])

    # (b) replay: re-submit tick-3's exact signature+params -> UsedAuth
    last = sess.last
    lm, ls = last["msg"], last["sig"]
    v2, r2, s2 = split_sig(ls)
    try:
        tx = registry.functions.verifyTick(
            sess.meter_id, int(lm["value"]), int(lm["nonce"]),
            int(lm["fromTimestamp"]), int(lm["toTimestamp"]), lm["mnemonic"],
            v2, bytes.fromhex(r2), bytes.fromhex(s2)).transact({"from": acct})
        w3.eth.wait_for_transaction_receipt(tx)
        print("ATTACK replay: NOT REVERTED — FAIL"); sys.exit(1)
    except Exception as e:
        print("ATTACK replay rejected:", str(e)[:120])

    # (c) wrong-signer: attacker signs a tick with THEIR key
    q3 = sess.hsp.prepare_payment(sess.flow_id, payer.address, protocol="eip3009")
    sig_evil = sign_eip712(seller, q3["eip712"])  # wrong key
    v3, r3, s3 = split_sig(sig_evil)
    msg3 = q3["eip712"]["message"]
    try:
        tx = registry.functions.verifyTick(
            sess.meter_id, int(msg3["value"]), int(msg3["nonce"]),
            int(msg3["fromTimestamp"]), int(msg3["toTimestamp"]), msg3["mnemonic"],
            v3, bytes.fromhex(r3), bytes.fromhex(s3)).transact({"from": acct})
        w3.eth.wait_for_transaction_receipt(tx)
        print("ATTACK wrong-signer: NOT REVERTED — FAIL"); sys.exit(1)
    except Exception as e:
        print("ATTACK wrong-signer rejected:", str(e)[:120])

    # (d) seller-side claim replay: buyer re-presents tick-3's receipt -> 402, no new resource
    replay_claim = {"meter_id": sess.meter_id,
                    "auth_hash": bytes.fromhex(results[-1]["auth_hash"])}
    dup = seller_agent.request("btc-price-feed", replay_claim)
    print("SELLER replay claim:", dup["status"], dup.get("message"))
    assert dup["status"] == 402, "seller must refuse replayed tick claims"

    rec = seller_agent.reconcile(sess.meter_id)
    print("SELLER RECONCILE:", rec)
    assert rec["consistent"], f"seller delivery != chain ticks: {rec}"

    print("E2E SUMMARY:", json.dumps({
        "ticks_settled": 3, "spent_raw": spent, "cap_raw": m[7],
        "attacks_blocked": ["over-cap", "replay", "wrong-signer", "seller-claim-replay"],
        "seller_delivered": len(seller_agent.delivered),
        "registry": registry.address, "usdc": usdc.address,
        "audit_ok": True}))
    anvil.terminate()
    return 0

def _wait_last(w3):
    # helper: wait for the most recent mined tx (used only in the first deploy path)
    blk = w3.eth.get_block("latest")
    if blk["transactions"]:
        return w3.eth.wait_for_transaction_receipt(blk["transactions"][-1])
    raise RuntimeError("no txs")

if __name__ == "__main__":
    sys.exit(main())
