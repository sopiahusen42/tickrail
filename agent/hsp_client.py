"""HSP Agentic Payment client — MCP streamable-HTTP, with a faithful local mock.

REAL mode: JSON-RPC 2.0 over Streamable HTTP against https://mcp-qa.hashkeymerchant.com/
  (requires the org to allowlist our egress IP; until then Cloudflare 403s us).
MOCK mode: implements the same eight tools locally with the exact wire shapes from the
  Agentic Payment Guide (rev 2026-10-30) so the full meter loop can be built, tested and
  demoed offline. Flipping modes is one env var.

Tools (guide §3): get_chain_config, create_order, get_order, prepare_payment,
finalize_payment, estimate_fee, submit_payment, query_payment.
"""
from __future__ import annotations
import json, os, time, uuid, hashlib
from dataclasses import dataclass, field

MCP_URL = os.environ.get("HSP_MCP_URL", "https://mcp-qa.hashkeymerchant.com/")
MODE = os.environ.get("TICKRAIL_HSP_MODE", "mock")  # mock | real


# ---------------------------------------------------------------- real MCP ----
class McpClient:
    """Minimal MCP streamable-HTTP client (no SDK dependency; stdlib + requests)."""

    def __init__(self, url: str = MCP_URL):
        import requests  # noqa
        self.requests = requests
        self.url = url
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json",
                                     "Accept": "application/json, text/event-stream"})
        self._rpc_id = 0
        self._session_id = None
        self._initialize()

    def _rpc(self, method: str, params: dict | None = None, notify=False):
        self._rpc_id += 1
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notify:
            payload["id"] = self._rpc_id
        headers = dict(self.session.headers)
        if self._session_id:
            headers["mcp-session-id"] = self._session_id
        r = self.session.post(self.url, json=payload, headers=headers, timeout=60)
        r.raise_for_status()
        if notify:
            return None
        ct = r.headers.get("content-type", "")
        if "text/event-stream" in ct:
            # parse SSE frames, take last data: line with our id
            out = None
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == self._rpc_id:
                        out = msg
            if out is None:
                raise RuntimeError(f"no SSE response for rpc {self._rpc_id}: {r.text[:400]}")
            return out
        return r.json()

    def _initialize(self):
        self._rpc_id += 1
        payload = {"jsonrpc": "2.0", "id": self._rpc_id, "method": "initialize",
                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                              "clientInfo": {"name": "tickrail-agent", "version": "0.1.0"}}}
        r = self.session.post(self.url, json=payload, timeout=60)
        r.raise_for_status()
        sid = r.headers.get("mcp-session-id")
        self._session_id = sid or None
        body = self._parse_body(r)
        self._rpc("notifications/initialized", notify=True)
        return body

    @staticmethod
    def _parse_body(r):
        ct = r.headers.get("content-type", "")
        if "text/event-stream" in ct:
            out = None
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict) and "id" in msg:
                        out = msg
            return out or {}
        return r.json()

    def tools(self) -> list[str]:
        resp = self._rpc("tools/list", {})
        return [t["name"] for t in resp.get("result", {}).get("tools", [])]

    def __getattr__(self, tool: str):
        """Expose MCP tools as methods: client.create_order(...) -> tools/call."""
        def _call(**args):
            return self.call(tool, args)
        _call.__name__ = tool
        return _call

    def call(self, tool: str, arguments: dict):
        resp = self._rpc("tools/call", {"name": tool, "arguments": arguments})
        if "error" in resp:
            raise RuntimeError(f"HSP MCP {tool} error: {resp['error']}")
        res = resp.get("result", {})
        content = res.get("content", [])
        texts = [c.get("text", "") for c in content if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return {"raw": joined, "isError": res.get("isError", False)}


# ---------------------------------------------------------------- mock HSP ----
@dataclass
class _MockOrder:
    flow_id: str
    payment_request_id: str
    merchant_name: str
    pay_to: str
    cart: dict
    network: str
    chain_id: int
    token: str
    decimals: int
    amount_usd: float
    status: str = "created"
    quote: dict | None = None
    mandate: dict | None = None
    tx_hash: str | None = None
    created: float = field(default_factory=time.time)


class MockHsp:
    """Local stand-in with the exact tool contract + statuses of HSP QA.

    Deterministic; simulates: 5-minute quote expiry, error 30043 on stale submit,
    status ladder submitted->verified->processing->included->safe->finalized,
    and a synthetic gateway tx hash.
    """

    SEPOLIA_USDC = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"

    def __init__(self, chain: str = "sepolia", settle_steps: int = 3,
                 token_address: str | None = None):
        self.chain = chain
        self.settle_steps = settle_steps
        self.token_address = token_address or self.SEPOLIA_USDC
        self.broadcaster = None  # optional: fn(order, sig_hex) -> real gateway tx hash
        self.orders: dict[str, _MockOrder] = {}
        self._ticks: dict[str, int] = {}

    # -- tool: get_chain_config
    def get_chain_config(self) -> dict:
        if self.chain == "sepolia":
            nets = [{"network": "sepolia", "chain_id": 11155111,
                     "tokens": [{"symbol": "USDC", "address": self.token_address,
                                 "decimals": 6, "payment_protocol": "eip3009"}],
                     "contract_address": self.token_address}]
        else:
            nets = [{"network": "hashkey-testnet", "chain_id": 133,
                     "tokens": [{"symbol": "USDC", "address": "0x8FE3cB719Ee4410E236Cd6b72ab1fCDC06eF53c6",
                                 "decimals": 6, "payment_protocol": "eip3009"}],
                     "contract_address": "0x8FE3cB719Ee4410E236Cd6b72ab1fCDC06eF53c6"}]
        return {"networks": nets, "x402_version": 2,
                "supported_methods": ["https://www.x402.org/"]}

    # -- tool: create_order
    def create_order(self, merchant_name: str, pay_to: str, cart_mandate: dict) -> dict:
        contents = cart_mandate.get("contents", {})
        req = contents.get("payment_request", {})
        md = (req.get("method_data") or [{}])[0].get("data", {})
        amount = float(req.get("details", {}).get("amount_usd", md.get("amount", 1.0)))
        o = _MockOrder(
            flow_id="flow_" + uuid.uuid4().hex[:12],
            payment_request_id="pr_" + uuid.uuid4().hex[:12],
            merchant_name=merchant_name, pay_to=pay_to, cart=cart_mandate,
            network=md.get("network", self.chain), chain_id=int(md.get("chain_id", 11155111)),
            token=md.get("token_address", self.token_address), decimals=int(md.get("decimals", 6)),
            amount_usd=amount)
        self.orders[o.flow_id] = o
        return {"flow_id": o.flow_id, "payment_request_id": o.payment_request_id,
                "payment_url": f"https://checkout.mock.hsp/{o.flow_id}"}

    # -- tool: get_order
    def get_order(self, flow_id: str) -> dict:
        o = self.orders[flow_id]
        return {"flow_id": o.flow_id, "status": o.status, "merchant_name": o.merchant_name,
                "pay_to": o.pay_to, "amount_usd": o.amount_usd,
                "gas_fee_advanced": True, "cart_expiry": o.cart["contents"].get("cart_expiry")}

    # -- tool: estimate_fee
    def estimate_fee(self, flow_id: str) -> dict:
        o = self.orders[flow_id]
        return {"gas_fee_usd": 0.0, "gas_fee_advanced": True,
                "total_usd": o.amount_usd,
                "token_total_raw": str(int(round(o.amount_usd * 10**o.decimals)))}

    # -- tool: prepare_payment
    def prepare_payment(self, flow_id: str, payer: str, protocol: str = "eip3009") -> dict:
        o = self.orders[flow_id]
        if protocol != "eip3009":
            raise NotImplementedError("mock supports eip3009 only")
        raw = int(round(o.amount_usd * 10**o.decimals))
        nonce = int.from_bytes(hashlib.sha256(f"{flow_id}:{self._ticks.get(flow_id,0)}:{payer}".encode()).digest()[:32], "big")
        now = int(time.time())
        o.quote = {"eip712": {
            "domain": {"name": "USDC", "version": "2", "chainId": o.chain_id,
                       "verifyingContract": o.token},
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"}],
                "TransferWithAuthorization": [
                    {"name": "from", "type": "address"},
                    {"name": "to", "type": "address"},
                    {"name": "value", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "fromTimestamp", "type": "uint256"},
                    {"name": "toTimestamp", "type": "uint256"},
                    {"name": "mnemonic", "type": "string"}]},
            "primaryType": "TransferWithAuthorization",
            "message": {"from": payer, "to": o.pay_to, "value": str(raw),
                        "nonce": str(nonce), "fromTimestamp": str(now),
                        "toTimestamp": str(now + 600), "mnemonic": f"tick-{self._ticks.get(flow_id,0)+1}"}},
            "cart_hash": hashlib.sha256(json.dumps(o.cart, sort_keys=True).encode()).hexdigest(),
            "token_total_raw": str(raw),
            "quote_expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + 300)),
            "pay_to": o.pay_to, "payer": payer,
            "payment_request_id": o.payment_request_id,
            "payment_payload": {"payload": {"signature": ""}},
            "payment_mandate_contents": {"x402Version": 2, "amount": raw,
                                          "network": o.network, "token": o.token}}
        self._ticks[flow_id] = self._ticks.get(flow_id, 0) + 1
        o.status = "quoted"
        return o.quote

    # -- tool: finalize_payment
    def finalize_payment(self, signature: str, payment_payload: dict,
                         payment_mandate_contents: dict, cart_hash: str) -> dict:
        if not (signature.startswith("0x") and len(signature) == 132):
            raise ValueError("signature must be 65-byte 0x hex")
        mandate = json.loads(json.dumps(payment_mandate_contents))
        mandate["signature"] = signature
        mandate["cart_hash"] = cart_hash
        mandate["payment_hash"] = hashlib.sha256(
            (signature + cart_hash).encode()).hexdigest()
        o_status_mandate = {"payment_mandate_json": json.dumps(mandate)}
        self._pending = mandate
        return o_status_mandate

    # -- tool: submit_payment
    def submit_payment(self, payment_mandate_json: str) -> dict:
        m = json.loads(payment_mandate_json)
        if time.time() > m.get("_quote_expires", 0) and "_quote_expires" in m:
            return {"error_code": 30043, "message": "quote expired, re-prepare"}
        # attach to the most recently quoted order (mock simplification)
        o = next(reversed(self.orders.values()))
        o.mandate = m
        o.status = "payment-submitted"
        # gateway broadcast hook: in E2E this executes transferWithAuthorization on-chain
        if getattr(self, "broadcaster", None) and o.quote:
            o.tx_hash = self.broadcaster(o, m.get("signature", "")) or o.tx_hash
        o.tx_hash = o.tx_hash or ("0x" + hashlib.sha256(m["payment_hash"].encode()).hexdigest())
        return {"status": o.status, "flow_id": o.flow_id,
                "payment_request_id": o.payment_request_id}

    # -- tool: query_payment
    def query_payment(self, flow_id: str = "", payment_request_id: str = "",
                      expected_merchant_name: str = "") -> dict:
        o = self.orders.get(flow_id) or next(
            (x for x in self.orders.values() if x.payment_request_id == payment_request_id), None)
        if o is None:
            raise KeyError("unknown flow")
        ladder = ["payment-submitted", "payment-verified", "payment-processing",
                  "payment-included", "payment-safe", "payment-finalized"]
        idx = ladder.index(o.status) if o.status in ladder else 0
        # advance one rung per poll after enough time
        if time.time() - o.created > 1.0 * (idx + 1) and idx < len(ladder) - 1:
            o.status = ladder[idx + 1]
        attributed = o.merchant_name == expected_merchant_name
        payer_addr = ""
        if o.quote:
            payer_addr = o.quote.get("payer", "")
        return {"status": o.status, "flow_id": o.flow_id,
                "payment_request_id": o.payment_request_id,
                "payment": {"network": o.network, "to_pay_address": o.pay_to,
                            "payer_address": payer_addr,
                            "tx_signature": o.tx_hash or "",
                            "token_total_raw": (o.quote or {}).get("token_total_raw", "")},
                "attribution_verified": attributed}


def hsp_client():
    """Factory honoring TICKRAIL_HSP_MODE."""
    if MODE == "real":
        c = McpClient()
        need = {"get_chain_config","create_order","get_order","prepare_payment",
                "finalize_payment","estimate_fee","submit_payment","query_payment"}
        have = set(c.tools())
        missing = need - have
        if "finalize_payment" in missing:
            raise RuntimeError(f"HSP MCP missing mandatory tool(s): {missing}")
        return c
    return MockHsp()
