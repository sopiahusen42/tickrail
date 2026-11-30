# Tickrail — Technical Specification

*HSK Chain Horizon Hackathon · Seoul — Track 2: Agent Payments & A2A Settlement*
*Built on HSP Agentic Payment (MCP, `hsp-agentic-payment`), rev guide 2026-10-30.*

## 1. Problem

Autonomous agents increasingly buy from each other. Current rails (x402, AP2 carts, HSP
orders) settle **per-request or per-invoice** and make the payee depend on the gateway's
self-report: *"did the payer actually authorize this specific micro-payment, and was it
already spent?"* — answered by trusting the gateway. For **reusable mandates** (one cart
mandate → many payments: rentals, feeds, subscriptions) that trust is misplaced: a leaked
or replayed authorization, an overspend against a budget, or a gateway bug becomes
invisible until it is too late.

## 2. Thesis

**HSP broadcasts; the chain guarantees.** Tickrail keeps HSP as the execution gateway
(unchanged, official) and adds a verifier/ledger smart contract on HSK Chain that
independently re-derives every tick's EIP-712 authorization, recovers the payer's
signature, and enforces the economic invariants the payer intended. Both sides settle
against the chain, not against each other's word.

## 3. Architecture

```
┌──────────────┐   A2A: GET /terms        ┌──────────────┐
│  Buyer agent │ ───────────────────────▶ │ Seller agent │
│ (TickSession)│ ◀─── 402 + terms ────────│(SellerAgent) │
└──────┬───────┘                          └──────▲───────┘
       │ 1 createMeter(cap,payee,token)          │ 4 read chain: getTick/getMeter
       ▼                                         │
┌────────────────────────────────────────────────┴───┐
│        MeteredSettlementRegistry  (HSK Chain)      │
│  verifyTick: digest re-derive + ecrecover          │
│  invariants: cap · replay · window · low-S         │
│  recordSettlement: anchor flow_id/pr_id/tx_hash    │
└──────────────▲─────────────────────────▲───────────┘
       2 per-tick EIP-712 sig            3 payment-finalized
       │            ┌───────────────────┴──────────┐
       └──────────▶ │   HSP Agentic Payment (MCP)  │
                    │ prepare→finalize→submit→query│
                    └──────────────────────────────┘
```

### Lifecycle (one engagement)

1. **Negotiate** — buyer fetches seller terms (price/tick, cap, interval, payee).
2. **Open meter** — `createMeter(payer, payee, token, tokenChainId, name, version,
   kind, cap, expiry)` → `meterId`. The meter is the on-chain twin of HSP's reusable
   cart mandate: same payer↔payee, same token domain, hard cap.
3. **Open HSP order** — `create_order(merchant_name, pay_to, cart_mandate)` once;
   retain `flow_id` + `payment_request_id` for the whole engagement (guide §6).
4. **Per tick** —
   a. `prepare_payment(flow_id, payer, protocol)` → locked quote: `eip712`,
      `cart_hash`, `token_total_raw`, `quote_expires_at` (RFC3339, 5 min),
      `payment_payload`, `payment_mandate_contents`.
   b. **Balance check before signing** (guide §5): payer's token balance ≥
      `token_total_raw`, else refuse to sign and ask for funding.
   c. **Human approval gate #1** (guide §7): show pay_to, payer, token_total_raw.
   d. Sign the returned `eip712` verbatim (EIP-712, 65-byte 0x sig, low-S enforced).
   e. `finalize_payment(signature, payment_payload, payment_mandate_contents,
      cart_hash)` → server inserts signature, computes `payment_hash`, generates the
      JWT, returns `payment_mandate_json`. **The client never constructs the JWT.**
   f. **Human approval gate #2**: same triple shown again.
   g. `submit_payment(payment_mandate_json)` — sole input, unchanged.
      `30043`/expiry → re-prepare with a fresh signature (never reuse old sig).
   h. Poll `query_payment(flow_id|payment_request_id, expected_merchant_name)` every
      15 s; `submitted/verified/processing/included` keep polling; `payment-timeout`
      is recoverable (keep polling, never duplicate the order); `payment-safe` =
      half-confirmations (report distinctly); `payment-finalized` = irreversible;
      `payment-failed` = report `status_reason`. 10 min without terminal state →
      report "Pending confirmation" + retain ids.
   i. `verifyTick(meterId, value, nonce, fromTs, toTs, mnemonic, v, r, s)` — the
      registry re-derives the Circle-canonical `TransferWithAuthorization` digest
      (domain pins `tokenChainId` + `token`, includes the `mnemonic` field),
      `ecrecover`s, and enforces: signer == meter.payer, `!authUsed`,
      `spent + value ≤ cap`, validity window, canonical low-S.
   j. `recordSettlement(meterId, authHash, hspFlowId, paymentRequestId,
      gatewayTxHash)` — anchors the HSP evidence (incl. `payment.tx_signature`) to
      the verified tick; only verified ticks can be settled; double-settle reverts.
5. **Serve** — seller releases the resource only after reading the settled tick from
   the chain (never from the buyer's message), and consumes each `authHash` once.
6. **Reconcile** — seller-side `reconcile()`: delivered count == on-chain ticks,
   received raw == Σ values == Σ `AuthorizationUsed` events == Δbalances.

## 4. Invariants & threat model

| # | Threat | Mitigation (layer) | Test |
|---|---|---|---|
| T1 | Leaked payer signature replayed by anyone | `authUsed[authHash]` once-only (chain) | `test_replay_rejected`, E2E attack (b) |
| T2 | Gateway/agent overspend beyond budget | cumulative `spent + value ≤ cap` (chain) | `test_over_cap*`, E2E attack (a) |
| T3 | Attacker forges tick with own key | digest re-derivation + `ecrecover == payer` (chain) | `test_wrong_signer`, E2E attack (c) |
| T4 | Signature malleability breaks receipts | low-S + v∈{27,28} + r∈(0,n) canonical check (chain) | `test_high_s_rejected`, `test_bad_v_rejected` |
| T5 | Payee spoofing (funds diverted) | `to` bound to `meter.payee` in digest (chain) | `test_payee_spoof` |
| T6 | Stale/expired authorization reused | window `fromTs ≤ now < toTs` + meter expiry (chain) | `test_*_window*` |
| T7 | Cross-chain domain confusion (token on Sepolia, registry on HSK) | domain separator pins `tokenChainId` (chain) | `test_crosschain_domain_is_exact` |
| T8 | Seller serves without payment | seller reads chain before serving (seller) | E2E 402-before-pay |
| T9 | Buyer re-claims one receipt for many resources | once-per-authHash delivery (seller) | E2E attack (d) |
| T10 | Quote expiry race (submit after 5 min) | `30043` → re-prepare, fresh sig (client) | mock ladder + retry path |
| T11 | Gateway lies about finality | `payment-finalized` required before verify+record; safe≠finalized (client policy) | ladder in `hsp_client.MockHsp` |
| T12 | Registry itself censors/steals | registry holds **no funds**; funds only via standard EIP-3009 on the real token (design) | — |

## 5. Wire fidelity (mock ↔ real)

`agent/hsp_client.py::MockHsp` implements the eight mandatory tools with the exact
response shapes of guide §5–§8 (`flow_id`, `payment_request_id`, `payment_url`;
quote fields `eip712/cart_hash/token_total_raw/quote_expires_at/pay_to/payer/
payment_payload/payment_mandate_contents`; mandate flow through
`finalize_payment` → `payment_mandate_json` → `submit_payment`; status ladder with
distinct `payment-safe` vs `payment-finalized`; `attribution_verified` keyed on
`expected_merchant_name`; `payment.tx_signature` empty before broadcast).

Mode switch: `TICKRAIL_HSP_MODE=real` activates `McpClient` (streamable-HTTP
JSON-RPC 2.0, `initialize` → `mcp-session-id` capture → `notifications/initialized`
→ `tools/call`, SSE `data:` parsing). Handshake enforces the guide's hard rule: if
any of the 8 tools — especially `finalize_payment` — is missing, **stop and report**.

**Live-schema caveat (documented, honest):** the exact input parameter names of the
real tools are only observable after IP allowlisting (§7). `McpClient.__getattr__`
passes kwargs straight to `tools/call`; before first live run, inspect the real
schemas via `tools/list` and adapt the four call sites in `meter_loop.py`. The mock
guarantees the *sequence and semantics*; the live gateway defines *parameter spelling*.

## 6. Contract notes

- Solidity 0.8.30, optimizer(200 runs), **plain codegen — no `via-ir`**. `forge test`: **16/16**.
  The registry is deliberately written so the 16-slot stack limit is respected without an IR
  pipeline (`_recordVerifiedTick` takes the struct-write and the event-emit out of
  `verifyTick`'s frame). This matters: the HSK testnet explorer (Blockscout) rejects
  standard-json submissions from a `via-ir` build, and only a flattened plain build verifies.
- Circle-canonical type hash *including* `mnemonic`:
  `TransferWithAuthorization(address from,address to,uint256 value,uint256 nonce,uint256 fromTimestamp,uint256 toTimestamp,string mnemonic)`
- Permit2 (`PermitTransferFrom` + `TokenPermissions`) digest implemented for the
  `permit2` protocol branch of `get_chain_config` (kind=1), tested.
- `meterId = keccak256(payer,payee,token,tokenChainId,cap,expiry,++nonce)` —
  collision-free per deployer.
- Anyone may call `verifyTick`/`recordSettlement` (it is an *audit* action);
  only payer/payee may `closeMeter` (freezes further verification).

## 7. Prerequisites & honest status

1. **HSP QA IP allowlisting** — the guide requires the team's public egress IP to be
   allowlisted by HSP Operations before `mcp-qa.hashkeymerchant.com` answers. Our
   current egress: `85.190.124.85` (IPv6 `2001:880:a:340::1dd`). Until confirmed,
   all development and the recorded demo run against `MockHsp`; switching to `real`
   is one env var. **No HSP response has been fabricated** — the 403 block is
   reported as-is.
2. **HSK testnet gas** — ~~faucet reCAPTCHA-gated~~ **DONE**: the team claimed 1 HSK from
   `faucet.hskchain.net` for the throwaway relayer `0xC5F6277689b56d9fe0d76Dd7eBFBec95DF54873C`.
   `script/deploy_hsk.sh` deployed the registry to chain 133 and both contracts were verified
   on `testnet-explorer.hskchain.net` (flattened submission; see §6). Remaining gas after the
   full live E2E run: ~0.0885 HSK.
3. **Circle Sepolia USDC** for live payer funding — `faucet.circle.com`, same
   one-time human step.
4. Deployment target during the hackathon: Ethereum Sepolia is explicitly allowed by
   the organizer's faucet page. **Resolved 2026-11-30: the registry is also deployed on
   HSK Chain mainnet (177)** — `0xe8731741d653c2DD340B0e330356F79a499a397e`, source
   verified on `hsk.blockscout.com`, same bytecode as testnet (`docs/MAINNET.md`), which
   satisfies the rule that projects without a mainnet deployment lose demo-selection
   eligibility. The registry is chain-agnostic by design (§6, T7).

## 8. Demo assets

- `docs/DEMO_TRANSCRIPT.txt` — recorded full E2E run (this repo, real output).
- `agent/e2e.py` — reproducible: boots anvil, deploys registry + MockUSDC, runs
  buyer+seller agents over MockHsp, executes the 4-attack suite, prints the
  three-way audit. Exit code 0 = all invariants held.
