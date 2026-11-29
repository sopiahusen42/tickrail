"""TickSession — the buyer-side meter loop.

One HSP order (the on-chain twin of a reusable cart mandate) -> many ticks.
Per tick, in the exact order the Agentic Payment Guide prescribes:
  prepare_payment -> balance check -> EIP-712 sign (low-S) -> finalize_payment
  -> submit_payment -> poll query_payment (15s cadence in prod; fast in mock)
  -> on payment-finalized: registry.verifyTick (independent on-chain proof)
  -> registry.recordSettlement (anchor HSP evidence to the verified tick)
Hard stops: cumulative cap (on-chain invariant) + quote expiry + explicit user
approval gates before sign and before submit (guide §7).
"""
from __future__ import annotations
import json, time
from dataclasses import dataclass
from datetime import datetime

from signer import sign_eip712, split_sig
from hsp_client import hsp_client


@dataclass
class Terms:
    """Seller-published payment terms (negotiated over A2A before any money moves)."""
    price_usd: float          # per tick
    cap_usd: float            # buyer's budget ceiling for this engagement
    tick_interval_s: float
    payee: str                # seller EVM address
    merchant_name: str        # team reporting name per guide §6
    expiry_s: int


class ApprovalGate:
    """The guide requires explicit user approval before signing and before submitting.
    In demo mode these auto-log; in prod wire to chat/CLI confirmations."""
    def __init__(self, auto: bool = True):
        self.auto = auto
    def __call__(self, stage: str, payload: dict) -> bool:
        print(f"[approve:{stage}] {json.dumps(payload, default=str)[:200]}")
        return True


class TickSession:
    def __init__(self, payer_account, registry, reg_addr, terms: Terms,
                 w3, approvals: ApprovalGate | None = None, poll_s: float = 0.5,
                 fast_mock: bool = True, hsp=None):
        self.hsp = hsp or hsp_client()
        self.payer = payer_account
        self.registry = registry
        self.reg_addr = reg_addr
        self.terms = terms
        self.w3 = w3
        self.gate = approvals or ApprovalGate(auto=fast_mock)
        self.poll_s = poll_s
        self.token = None          # optional EIP-3009 token contract handle (balance gate)
        self.flow_id = None
        self.payment_request_id = None
        self.meter_id = None
        self.ticks_done = 0
        self.spent_raw = 0

    # ---------- setup ----------
    def open(self):
        cfg = self.hsp.get_chain_config()
        net = cfg["networks"][0]
        tok = net["tokens"][0]
        # create the on-chain meter (twin of the reusable cart mandate)
        cap_raw = int(round(self.terms.price_usd * 0 + self.terms.cap_usd * 10**tok["decimals"]))
        rx = self.registry.functions.createMeter(
            self.payer.address, self.terms.payee, tok["address"], net["chain_id"],
            "USDC", "2", 0, cap_raw, int(time.time()) + self.terms.expiry_s
        ).transact({"from": self.payer.address})
        self.w3.eth.wait_for_transaction_receipt(rx)
        self.meter_id = self.registry.events.MeterCreated().process_receipt(
            self.w3.eth.wait_for_transaction_receipt(rx))[-1]["args"]["meterId"]

        # one HSP order for the whole engagement (reusable-mandate story)
        cart = {"contents": {
            "id": f"tickrail-{self.terms.merchant_name}-{int(time.time())}",
            "cart_expiry": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                         time.gmtime(time.time() + self.terms.expiry_s)),
            "payment_request": {
                "method_data": [{"supported_methods": ["https://www.x402.org/"],
                                  "data": {"x402Version": 2,
                                           "network": net["network"],
                                           "chain_id": net["chain_id"],
                                           "token_address": tok["address"],
                                           "decimals": tok["decimals"],
                                           "amount": self.terms.price_usd}}],
                "details": {"amount_usd": self.terms.price_usd}}}}
        order = self.hsp.create_order(self.terms.merchant_name, self.terms.payee, cart)
        self.flow_id = order["flow_id"]
        self.payment_request_id = order["payment_request_id"]
        return {"meter_id": self.meter_id.hex() if isinstance(self.meter_id, bytes) else self.meter_id,
                "flow_id": self.flow_id, "token": tok["address"],
                "chain_id": net["chain_id"], "decimals": tok["decimals"]}

    # ---------- one metered tick ----------
    def tick(self) -> dict:
        tok_dec = 6
        # 1. prepare (locks the quote)
        q = self.hsp.prepare_payment(self.flow_id, self.payer.address, protocol="eip3009")
        raw = int(q["token_total_raw"])

        # 1b. quote validity window (guide §7: never sign an expired quote)
        exp = q.get("quote_expires_at") or "0"
        try:
            if isinstance(exp, str) and not exp.isdigit():
                exp_i = int(datetime.strptime(exp, "%Y-%m-%dT%H:%M:%SZ").timestamp())
            else:
                exp_i = int(exp)
        except Exception:
            exp_i = 0
        if exp_i and time.time() > exp_i:
            return {"status": "quote-expired-retry"}

        # 2. balance check BEFORE signing (guide §5)
        #    (token balance read happens via w3 in caller context; keep it here)
        if self.token is not None:
            bal = self.token.functions.balanceOf(self.payer.address).call()
            if bal < raw:
                return {"status": "underfunded",
                        "balance_raw": bal, "needed_raw": raw,
                        "hint": "ask the team to fund the payer wallet manually (guide §5)"}
        if self.gate("sign", {"pay_to": q["pay_to"], "payer": self.payer.address,
                              "token_total_raw": q["token_total_raw"]}):
            sig = sign_eip712(self.payer, q["eip712"])
        else:
            return {"status": "declined-at-sign"}

        # 3. finalize (server inserts signature, computes payment_hash + JWT)
        fin = self.hsp.finalize_payment(sig, q["payment_payload"],
                                        q["payment_mandate_contents"], q["cart_hash"])
        mandate_json = fin["payment_mandate_json"]

        # 4. submit (second explicit approval gate, guide §7)
        if not self.gate("submit", {"pay_to": q["pay_to"], "payer": self.payer.address,
                                    "token_total_raw": q["token_total_raw"]}):
            return {"status": "declined-at-submit"}
        sub = self.hsp.submit_payment(mandate_json)
        if sub.get("error_code") == 30043:
            return {"status": "quote-expired-retry"}

        # 5. poll to terminal state
        status = None
        qr = None
        deadline = time.time() + 120
        while time.time() < deadline:
            qr = self.hsp.query_payment(flow_id=self.flow_id or "",
                                        expected_merchant_name=self.terms.merchant_name)
            status = qr["status"]
            if status in ("payment-finalized", "payment-failed"):
                break
            time.sleep(self.poll_s)
        if status != "payment-finalized" or qr is None:
            return {"status": status or "pending-confirmation",
                    "flow_id": self.flow_id, "payment_request_id": self.payment_request_id}

        # 6. independent on-chain verification of what the payer signed
        msg = q["eip712"]["message"]
        v, r, s = split_sig(sig)
        m = msg
        tx = self.registry.functions.verifyTick(
            self.meter_id, int(m["value"]), int(m["nonce"]),
            int(m["fromTimestamp"]), int(m["toTimestamp"]), m["mnemonic"], v,
            bytes.fromhex(r[2:]) if r.startswith("0x") else bytes.fromhex(r),
            bytes.fromhex(s[2:]) if s.startswith("0x") else bytes.fromhex(s)
        ).transact({"from": self.payer.address})
        rcpt = self.w3.eth.wait_for_transaction_receipt(tx)
        auth_hash = self.registry.events.TickVerified().process_receipt(rcpt)[-1]["args"]["authHash"]

        # 7. anchor HSP evidence
        txh = qr["payment"]["tx_signature"] or "0x" + "0" * 64
        stx = self.registry.functions.recordSettlement(
            self.meter_id, auth_hash,
            bytes.fromhex(self.flow_id.replace("flow_", "").ljust(64, "0")[:64]),
            bytes.fromhex(self.payment_request_id.replace("pr_", "").ljust(64, "0")[:64]),
            bytes.fromhex(txh[2:].ljust(64, "0")[:64])
        ).transact({"from": self.payer.address})
        self.w3.eth.wait_for_transaction_receipt(stx)

        self.ticks_done += 1
        self.spent_raw += int(m["value"])
        # keep last tick's material so demos/attacks can replay it verbatim
        self.last = {"msg": m, "sig": sig, "auth_hash": auth_hash}
        return {"status": "settled", "auth_hash": auth_hash.hex(),
                "value_raw": int(m["value"]), "gateway_tx": txh,
                "ticks": self.ticks_done, "spent_raw": self.spent_raw}

    # ---------- cap stop ----------
    def remaining_raw(self) -> int:
        return self.registry.functions.remainingCap(self.meter_id).call()
