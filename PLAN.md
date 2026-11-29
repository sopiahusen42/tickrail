# Tickrail — Metered A2A Settlement on HSP rails
HSK Chain Horizon Hackathon · Seoul — Track 2 (Agent Payments & A2A Settlement)
Deadline: 2026-12-03 13:00 KST (04:00 UTC). Today: Nov 29. ~4 days.

## One-liner
Agents rent services from each other by the tick: every increment is an EIP-3009
authorization signed by the payer, settled through the HashKey Settlement Platform,
and independently verified on-chain by a registry that enforces the signer, a
cumulative spend cap, and a replay guard — HSP broadcasts, the chain guarantees.

## Why this wins the room
- Track 2 landscape (checked Nov 29, 87 builds): negotiation (SettleBoard), escrow/dispute
  (SettleSmith), allowances (HSP Agent Allowance), receipts (abogobo-ai, HSP PM Verifier),
  anti-impersonation (Wardpay), proof-of-delivery (ProofThenPay). NONE covers metered/
  reusable-mandate settlement with cryptographic per-tick verification.
- HSP docs explicitly advertise reusable orders ("device rental, vending, subscription
  charges — one cart_mandate_id → many payments") — no one is building that story.
- Bonus points rule: "using officially recommended products/frameworks earns bonus".
  We use: HSP MCP (all 8 tools), AP2-aligned Cart/Payment Mandates, x402 method,
  EIP-3009/Permit2, HSK testnet registry contract.
- Judgeable in 3 minutes: live meter ticking, dollars accumulating, cap hard-stop,
  and an "audit" button that re-verifies every tick's signature on-chain.

## Architecture
agent/seller.py      — publishes payment terms (price/tick, cap, expiry), serves an API
                       (e.g. live price feed / compute task), emits usage ticks.
agent/buyer.py       — consumes, negotiates, drives the HSP flow per tick.
agent/hsp_client.py  — MCP streamable-HTTP client for https://mcp-qa.hashkeymerchant.com/
                       tools: get_chain_config, create_order, get_order, prepare_payment,
                       finalize_payment, estimate_fee, submit_payment, query_payment.
                       MOCK MODE implements the same tool contract locally (exact wire
                       shapes from Agentic Payment Guide) so dev never blocks on allowlist.
agent/signer.py      — payer keypair, EIP-712 signTypedData (TransferWithAuthorization /
                       PermitTransferFrom), low-S normalization, never signs without
                       balance >= token_total_raw check.
contracts/src/MeteredSettlementRegistry.sol
  - meters: meterId => {payer, payee, token, cap, spent, closed}
  - verifyAuth(meterId, auth params + sig): ecrecover over EIP-3009 struct hash,
    require signer==payer, value<=remaining cap, authHash unused (replay guard),
    deadline not passed, s <= secp256k1n/2 (malleability guard), v in {27,28}
  - recordSettlement(...): after HSP payment-finalized, store {authHash, amount,
    hspFlowId, paymentRequestId, gateway tx hash} → event SettlementRecorded
  - owner/payer can close meter; closing emits final spend for reconciliation
docs/audit.py        — off-chain auditor: pulls TransferWithAuthorization events from the
                       token contract (Sepolia Circle USDC emits them), cross-checks
                       against registry records + HSP query_payment receipts. Proves HSP
                       didn't over- or under-transfer vs what the payer signed.

## Chains & endpoints (verified Nov 29)
- HSP MCP QA: https://mcp-qa.hashkeymerchant.com/ (Cloudflare-gated; allowlist egress IPs:
  85.190.124.85 IPv4 + 2001:880:a:340::1dd IPv6)
- HSK testnet: chainId 133, RPC https://testnet.hsk.xyz, explorer testnet-explorer.hskchain.net
  faucet https://faucet.hsk.xyz ; testnet USDC 0x8FE3cB719Ee4410E236Cd6b72ab1fCDC06eF53c6
- HSK mainnet: chainId 177, explorer.hsk.xyz (deploy only if demo-selected, per detail page)
- Sepolia: Circle USDC 0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238, faucet.circle.com
- HSP docs: https://hashkey-merchant.github.io/en/index.html#/
- Support TG: https://t.me/+o8jNDBE_cf44NWFl
- Payment gas: gateway broadcasts; if gas_fee_advanced=true platform advances fee (payer
  needs only token balance, no native gas). Authoritative values come from get_chain_config.

## Flow per tick (mirrors official guide exactly)
create_order (cart mandate, x402 method, USD currency) → prepare_payment(payer, protocol)
→ show pay_to/payer/token_total_raw, user-visible approval → sign eip712 (65B, low-S)
→ finalize_payment(signature + payment_payload + payment_mandate_contents + cart_hash)
→ submit_payment(payment_mandate_json) → query_payment every 15s until payment-safe/
finalized/failed; keep flow_id + payment_request_id for recovery; 5-min quote expiry,
error 30043 → re-prepare, never reuse old signature. Registry.verifyAuth on every tick;
recordSettlement only after payment-finalized.

## Milestones
D0 (today): scaffold, registry contract + tests green on anvil, mock HSP client,
            user sends allowlist request + registers DoraHacks.
D1: seller/buyer agents live, meter loop on mock, real get_chain_config if allowlisted,
    fund payer wallet (Circle Sepolia faucet = user 1 min), first real $1 tick E2E.
D2: audit CLI + dashboard (positions/spend/cap live, plain-language controls), README,
    demo video script, deploy registry to HSK 133 + Sepolia.
D3 morning: polish, submit BUIDL before 04:00 UTC Dec 3 (repo + video + contract links).
Post-Dec-4: if demo-selected → mainnet 177 deploy (needs ~3-5 HSK; user buys or ask gas
            support in TG group — 3 teams already asked, organizers may sponsor).

## User-only steps (cannot be automated by agent)
1. Post allowlist request (draft ready) in DoraHacks Q&A + TG support group, with BOTH IPs.
2. Register/login DoraHacks (Google OAuth) — needed to submit + post Q&A.
3. Circle faucet USDC to payer addr (captcha) — 1 minute, once.
4. (later) faucet.hsk.xyz HSK for registry deploy gas — captcha, once.
