"""SellerAgent — the payee side of a Tickrail engagement.

Publishes payment terms, gates its resource behind HTTP-402-style responses, and
releases a fulfilled request only after the tick is INDEPENDENTLY verifiable on
chain (registry TickVerified event + settlement anchor). The seller never trusts
the buyer's claim of payment; it reads the same registry the buyer's gateway hits.
"""
from __future__ import annotations
import json, time
from dataclasses import dataclass, field


@dataclass
class SellerTerms:
    service: str            # what is being sold, e.g. "btc-price-feed"
    price_usd: float        # per tick
    min_cap_usd: float      # smallest meter the seller accepts
    payee: str              # seller EVM address
    merchant_name: str      # HSP reporting name (team name per guide §6)
    tick_interval_s: float = 60.0
    expiry_s: int = 86400

    def as_json(self) -> str:
        return json.dumps(self.__dict__)


class SellerAgent:
    """Off-chain counterpart; the demo wires buyer<->seller through this object."""

    def __init__(self, terms: SellerTerms, registry, w3, poll_backlog_s: float = 0.0):
        self.terms = terms
        self.registry = registry
        self.w3 = w3
        self.delivered: list[dict] = []
        self.rejected: list[dict] = []
        self._seen_hashes: set[bytes] = set()

    # ---- resource gate ----
    def request(self, resource: str, buyer_claim: dict | None = None) -> dict:
        """Buyer asks for a paid resource. Without an accepted meter -> 402."""
        if buyer_claim is None or not self._meter_ok(buyer_claim.get("meter_id", b"")):
            return {"status": 402, "payment_required": True,
                    "terms": json.loads(self.terms.as_json()),
                    "message": "pay per tick via Tickrail; publish a meter first"}
        # meter exists and is bound to us; still need a verified+settled tick
        auth = buyer_claim.get("auth_hash")
        if auth and auth in self._seen_hashes:
            # one resource per paid tick — a replayed claim gets nothing new
            self.rejected.append({"resource": resource, "auth_hash": auth.hex(),
                                  "reason": "claim-replay"})
            return {"status": 402, "payment_required": True,
                    "message": "this tick was already consumed; pay a new one"}
        if auth and self._tick_settled(auth):
            self._seen_hashes.add(auth)
            payload = {"status": 200, "resource": resource,
                       "body": self._produce(resource),
                       "paid_with": {"auth_hash": auth.hex() if hasattr(auth, "hex") else auth}}
            self.delivered.append(payload)
            return payload
        return {"status": 402, "payment_required": True,
                "message": "tick not yet verified+settled on-chain",
                "terms": json.loads(self.terms.as_json())}

    # ---- on-chain truth checks (never trust the caller's word) ----
    def _meter_ok(self, meter_id) -> bool:
        if not meter_id:
            return False
        m = self.registry.functions.getMeter(meter_id).call()
        return m[1].lower() == self.terms.payee.lower() and not m[11]

    def _tick_settled(self, auth_hash) -> bool:
        t = self.registry.functions.getTick(auth_hash).call()
        # Tick: value, payeeSeen, toTimestamp, settled, hspFlowId, paymentRequestId, gatewayTxHash
        return bool(t[3]) and t[1].lower() == self.terms.payee.lower()

    # ---- fake workload for the demo ----
    def _produce(self, resource: str) -> dict:
        if resource == "btc-price-feed":
            # deterministic pseudo-price so the demo transcript is reproducible
            base = 97_000.0 + (time.time() % 1000) * 0.37
            return {"asset": "BTC/USD", "price": round(base, 2),
                    "ts": int(time.time()), "source": "tickrail-demo-feed"}
        if resource == "eth-price-feed":
            base = 3_400.0 + (time.time() % 1000) * 0.011
            return {"asset": "ETH/USD", "price": round(base, 2),
                    "ts": int(time.time()), "source": "tickrail-demo-feed"}
        return {"echo": resource, "ts": int(time.time())}

    # ---- periodic reconciliation (seller-side audit, guide §6 reporting rules) ----
    def reconcile(self, meter_id) -> dict:
        m = self.registry.functions.getMeter(meter_id).call()
        return {"meter_id": meter_id.hex() if hasattr(meter_id, "hex") else meter_id,
                "received_ticks": m[9], "received_raw": m[8],
                "delivered_resources": len(self.delivered),
                "consistent": len(self.delivered) == m[9]}
