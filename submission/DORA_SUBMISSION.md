# DoraHacks submission — Tickrail

**Event:** HSK Chain Horizon Hackathon · Seoul (`https://dorahacks.io/hackathon/hskchainseoul`)
**Track:** Track 2 — Agent Payments & A2A Settlement (uses the official HSP Agentic Payment MCP)
**Deadline:** 2026-12-03 13:00 KST

---

## Project name

**Tickrail**

## Tagline (≤ 1 line)

Metered, cryptographically-verifiable agent-to-agent settlement on HSK Chain: HSP broadcasts, the chain guarantees.

## Description (paste into DoraHacks)

Agents don't consume invoices — they consume streams: price ticks, API lookups, rented GPU
minutes, feed updates. Existing payment rails (including x402-style one-shot flows) settle
per request and make the payee depend on the gateway's self-report. For reusable mandates —
one cart mandate authorizing many payments — "was this specific micro-payment really
authorized by the payer, and was it already spent?" is answered by trusting the gateway.

**Tickrail keeps HSP as the official execution gateway and adds a trust-but-verify
settlement layer on HSK Chain.** Every tick follows the prescribed HSP sequence
(`prepare_payment` → wallet EIP-712 signature → `finalize_payment` → `submit_payment` →
poll `query_payment` to `payment-finalized`), and then a registry contract
independently re-derives the Circle-canonical `TransferWithAuthorization` EIP-712 digest,
recovers the payer's signature with `ecrecover`, and enforces the payer's economic
intent as chain-level invariants:

- **Signer authenticity** — the recovered signer must equal the meter's registered payer
  (a forged or spoofed tick reverts).
- **Cumulative cap** — `spent + value ≤ cap` across the whole reusable mandate
  (overspend reverts, no matter who submits).
- **Replay protection** — each authorization hash (`authHash`) is consumable once.
- **Signature canonicality** — low-S, v ∈ {27,28}; malleated copies of a valid
  signature are rejected, so receipts are unique.
- **Validity window** — `fromTimestamp ≤ now < toTimestamp`, plus meter expiry.
- **Cross-chain exactness** — the EIP-712 domain pins the *token* chain and token
  contract, so one registry can audit USDC on Sepolia today and on HSK Chain / Base /
  Arbitrum / BSC after migration, without changing the contract.

The seller agent serves a resource **only after reading the settled tick from the chain**
(never from the buyer's message), consumes each `authHash` once on its side, and can
reconcile delivered-resources against on-chain ticks and token balances at any time.
`recordSettlement` anchors the HSP evidence — `flow_id`, `payment_request_id`, and the
gateway transaction hash (`payment.tx_signature`) — to the verified tick, giving both
agents and the platform a tamper-evident audit trail per engagement.

**Demo (recorded, reproducible):** `agent/e2e.py` boots anvil, deploys the registry and an
EIP-3009 token stand-in, negotiates terms A2A (402 before payment), runs three ticks
through the full HSP tool sequence with the guide's approval gates and balance checks,
then executes an attack suite — over-cap, verbatim replay, wrong-signer forgery, and
seller receipt-replay — all four rejected, and a three-way audit (chain events ==
registry ledger == token balances) reconciles exactly. 16 Foundry unit tests cover the
same invariants plus Permit2 and permission cases.

**HSP integration status (honest):** all 8 mandatory tools are implemented client-side and
faithfully mocked (exact wire shapes from the Agentic Payment Guide rev 2026-10-30,
including `quote_expires_at` RFC3339, the `payment-safe` vs `payment-finalized`
distinction, `30043` re-quote rule, `expected_merchant_name`/`attribution_verified`, and
the never-self-constructed JWT). Live QA calls to `mcp-qa.hashkeymerchant.com` currently
return a Cloudflare 403 because the guide requires the team's egress IP to be allowlisted
by HSP Operations first (our IPv4: 85.190.124.85). Switching from mock to live is a single
env var (`TICKRAIL_HSP_MODE=real`); no gateway response has been fabricated anywhere.

**Deployment:** the registry deploys to HSK Chain Testnet (133) with `script/deploy_hsk.sh`
(preflight checks chain id + gas); pending 1 HSK faucet gas (reCAPTCHA-gated). Per the
organizer rules, mainnet (177) deployment follows for prize claim; the contract is
chain-agnostic by design.

## Tech stack

Solidity 0.8.30 (Foundry, via-ir), Python 3.14 (web3.py), HSP Agentic Payment MCP
(streamable-HTTP JSON-RPC), EIP-3009 / EIP-712 / Permit2, anvil, Circle USDC (Sepolia
during the hackathon, HSK Chain after).

## Links

- Repo: `<GITHUB_REPO_URL>`  ← fill after push
- SPEC: `docs/SPEC.md` in repo
- Recorded demo transcript: `docs/DEMO_TRANSCRIPT.txt` in repo
- Demo video/GIF: `<YOUTUBE_OR_GIF_LINK>`

## Field-by-field cheatsheet for the DoraHacks form

| Field | Value |
|---|---|
| Hackathon | HSK Chain Horizon Hackathon · Seoul |
| Track | 2 — Agent Payments & A2A Settlement |
| Project name | Tickrail |
| Short description | Metered A2A settlement on HSK Chain: reusable HSP mandates with per-tick on-chain cryptographic verification. |
| Keywords/tags | HSP, A2A, x402, EIP-712, EIP-3009, metering, DeFi, AI agents |
| Is this your first time? | (answer per account) |
| Repo URL | GitHub link (public) |
| Demo | transcript + GIF/video link |
| Mainnet plan | HSK Chain 177 via same registry; token domain already chain-pinned |
