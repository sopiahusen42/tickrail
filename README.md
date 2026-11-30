# Tickrail — metered, verifiable agent-to-agent settlement on HSK Chain

[![ci](https://github.com/sopiahusen42/tickrail/actions/workflows/ci.yml/badge.svg)](https://github.com/sopiahusen42/tickrail/actions/workflows/ci.yml)

> **Track 2 · Agent Payments & A2A Settlement** · built on the official **HSP Agentic Payment** MCP.
> *HSP broadcasts. The chain guarantees.*
>
> **Status: LIVE on HSK Chain Mainnet (chainId 177) + Testnet (133).** Mainnet registry
> `0xe8731741d653c2DD340B0e330356F79a499a397e` (deploy tx `0xc5b337bc…91e0af`, gasUsed
> 1,737,643 = identical to testnet) → `docs/MAINNET.md`. Testnet registry
> `0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501`, demo token `0xaf50eFc707E40458929D58a67F708B2bC717dD05` —
> both **verified with public source** on the explorer. Three ticks settled on-chain, three attacks
> rejected by the chain itself, three-way audit reconciled → `docs/TESTNET_TRANSCRIPT.txt`.
>
> **Repo:** https://github.com/sopiahusen42/tickrail · **Demo GIF:** `docs/tickrail_demo.gif`

Agents today pay each other one invoice at a time. But agents don't consume invoices — they
consume **streams of micro-services**: a price tick, a scraped page, a rented GPU minute, a
lookup against a knowledge base. Tickrail turns any HSP engagement into a **metered rail**:
one reusable mandate, many small ticks, and — critically — **every tick re-verified
cryptographically on-chain**, independent of the gateway that executed it.

```
 Buyer agent ──terms──▶ Seller agent            (A2A negotiation, no money yet)
     │
     ├─ createMeter(payer, payee, token, cap)    ▶ on-chain METER (the spending contract)
     ├─ HSP create_order(reusable cart)          ▶ one flow_id for the whole engagement
     │
     └─ per tick:  prepare_payment ─sign EIP-712─ finalize ─ submit ─ poll to finalized
                   │
                   └─ registry.verifyTick(authHash)   ◀ re-derives the digest, recovers the
                      registry.recordSettlement(...)     payer signature, enforces cap+replay
                   │
                   └─ seller serves resource ONLY after chain says settled
```

## Why this exists

The HSP gateway is authoritative about *execution* — but a payment rail between autonomous
agents should not require the payee to trust the gateway's word, and should not require the
payer to trust that the payee delivered. Tickrail adds a **trust-but-verify audit layer**
directly on HSK Chain:

| Property | Enforced where | Mechanism |
|---|---|---|
| Payer really authorized this exact tick | on-chain | EIP-712 digest re-derivation + `ecrecover` in `verifyTick` |
| Spend can never exceed the budget | on-chain | cumulative `cap` check against `spent + value` |
| A signature can never be spent twice | on-chain | `authUsed[authHash]` replay guard |
| Signature malleability (high-S / bad v) rejected | on-chain | `_assertSigCanonical`, low-S only |
| Funds are on the right chain & token | on-chain | domain separator pins `tokenChainId` + `token` |
| Delivery is proportional to payment | seller | once-per-`authHash` delivery + `reconcile()` vs chain ticks |
| Gateway evidence is anchored to the tick | on-chain | `recordSettlement(hspFlowId, paymentRequestId, gatewayTxHash)` |

This is the **reusable-order** capability from the HashKey Merchant API
(one `cart_mandate_id` → many payments: device rental, vending, subscriptions) pushed to its
logical end: the mandate becomes an on-chain meter with per-tick cryptographic proof.

## What's in the repo

```
contracts/
  src/MeteredSettlementRegistry.sol   the on-chain meter + tick verifier (16 forge tests)
  src/test/MockUSDC.sol               EIP-3009 token stand-in (Circle-accurate digest+event)
  test/MeteredSettlementRegistry.t.sol
agent/
  hsp_client.py                       HSP MCP client (streamable-HTTP JSON-RPC) + faithful MockHsp
  signer.py                           payer-side EIP-712 signing, low-S enforced
  meter_loop.py                       TickSession: the per-tick lifecycle, guide-compliant
  seller.py                           SellerAgent: 402 gate, on-chain verification, reconcile
  e2e.py                              full proof on anvil: 3 ticks, audit, 4 attacks
docs/
  SPEC.md                             architecture, threat model, HSP mapping, wire shapes
  DEMO_TRANSCRIPT.txt                 real recorded E2E run (this repo, this code)
submission/
  DORA_SUBMISSION.md                  ready-to-paste DoraHacks entry text
```

## Run it

```bash
# 1. contracts + unit tests
cd contracts && forge test -vv        # 16 passing

# 2. full E2E (boots its own anvil, mock HSP, both agents, attack suite)
cd .. && .venv/bin/python agent/e2e.py
# → 3 ticks settled, 3-way audit reconciled (events == registry == balances),
#   4 attacks blocked: over-cap, replay, wrong-signer, seller-claim-replay

# 3. against the REAL HSP QA gateway (needs IP allowlisting first, see docs/SPEC.md §7)
export TICKRAIL_HSP_MODE=real
.venv/bin/python agent/e2e.py
```

## HSP compliance (Agentic Payment Guide, rev 2026-10-30)

- uses all 8 mandatory tools: `get_chain_config, create_order, get_order, prepare_payment,
  finalize_payment, estimate_fee, submit_payment, query_payment`
- never self-constructs the JWT; `finalize_payment` server-side produces it
- polls `query_payment` to a terminal state; treats `payment-safe`/`finalized` distinctly
- explicit approval gates before **sign** and before **submit**
- balance checked against `token_total_raw` **before** signing
- amounts reported with verified decimals, raw amounts never rewritten for signing
- authorization amounts are labelled *authorized*, not *received*
- `merchant_name` passed identically at create and query (team attribution)
- if a mandatory tool is missing at handshake → hard stop (see `hsp_client.py`)

## Deployment status

- **E2E + unit tests**: this repo, reproducible (`agent/e2e.py`, `forge test`), green on
  every push via GitHub Actions.
- **HSK Chain Testnet (133)**: **DEPLOYED & VERIFIED** — registry
  `0xAD4a75ac13FD1bff4cd54aE1F168E4Dc25ae1501`, token `0xaf50eFc707E40458929D58a67F708B2bC717dD05`;
  live E2E settled 3 ticks on-chain and blocked 3 attacks (`docs/TESTNET_TRANSCRIPT.txt`).
  `script/deploy_hsk.sh` reproduces the deploy.
- **HSK Chain Mainnet (177)**: **DEPLOYED 2026-11-30** — registry
  `0xe8731741d653c2DD340B0e330356F79a499a397e`, deploy tx
  `0xc5b337bcb5cb5ebff3176d9218c5a9513d8dc0d9dedc3477ae6745760a91e0af` (status 0x1,
  gasUsed 1,737,643 @ 500 gwei = 0.8693 HSK ≈ $0.07 (execution 0.8688 + 0.0005 L1 DA fee).
  Same bytecode as testnet; source verification on `hsk.blockscout.com` (recipe in `docs/MAINNET.md`).
  The contract is chain-agnostic — it pins the *token* domain
  (`tokenChainId`) separately from the registry's own chain, so the same registry
  audits USDC on Sepolia, HSK Chain, Base, Arbitrum or BSC. Settlement token on
  mainnet: bridged USDT `0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029` (6 decimals).

## Security note

The registry never holds funds. It is a verifier + ledger. Funds move only through the
standard EIP-3009 `transferWithAuthorization` path executed by the HSP gateway against the
real Circle token contract. A compromised gateway can at worst replay a *used* nonce
(rejected), overspend a *cap* (rejected), or forge a payer signature (secp256k1). A
compromised seller can at best serve without payment — never take funds. A compromised
buyer can at best sign a smaller tick — never spend beyond cap.
